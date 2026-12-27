"""特征契约单一真源回归测试（2026-12-25）。

覆盖三件事：
  1. ``resolve_contract_feature_cols`` 的版本优先 / 缓存兜底 / 异常降级语义；
  2. ``align_features_to_contract`` 与旧内联实现的**逐列等价**（顺序、补 0、>20% 拒绝）；
  3. 两个调用方（auto_scheduler_v8 / analyze_and_send）只做薄封装，不再自带判定分支。
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from src.core.features import contract as contract_mod
from src.core.features.contract import (
    BASE_COLUMNS,
    FeatureContract,
    FeatureContractError,
    align_features_to_contract,
    load_cached_feature_config,
    resolve_contract_feature_cols,
    split_feature_columns,
)


def _legacy_align(df: pd.DataFrame, expected: list[str]) -> pd.DataFrame:
    """旧 ``_ensure_feature_consistency`` 的逐列实现（作为等价性基准）。"""
    base = [c for c in BASE_COLUMNS if c in df.columns]
    out = df[base].copy()
    for col in expected:
        out[col] = df[col] if col in df.columns else 0.0
    return out


def _frame(rows: int = 12) -> pd.DataFrame:
    rng = np.random.default_rng(20261225)
    data = {c: rng.integers(0, 10, rows) for c in BASE_COLUMNS}
    for i in range(25):
        data[f"feat_{i:03d}"] = rng.normal(size=rows)
    return pd.DataFrame(data)


class TestResolveContract:
    def test_version_takes_precedence_and_purges_ridealong(self):
        version = {
            "version_id": "v1",
            "feature_cols": ["feat_a", "wan_omission_mean100", "feat_b"],
            "feature_config": {"feature_selection_method": "rfe"},
        }
        got = resolve_contract_feature_cols(version_loader=lambda: version)
        assert got.use_version is True
        assert got.select_top is None
        assert got.feature_cols == ("feat_a", "feat_b")
        assert got.removed_ridealong == ("wan_omission_mean100",)
        assert got.version_id == "v1"
        assert got.source == "feature_version"

    def test_version_loader_failure_falls_back_to_cached_config(self):
        def boom():
            raise OSError("version store unavailable")

        got = resolve_contract_feature_cols(
            version_loader=boom,
            fallback_config_loader=lambda: {"select_top": 42, "feature_selection_method": "lgbm"},
        )
        assert got.use_version is False
        assert got.select_top == 42
        assert got.feature_selection_method == "lgbm"
        assert got.source == "fallback_config"

    def test_fallback_loader_failure_uses_legacy_default(self):
        got = resolve_contract_feature_cols(
            version_loader=lambda: None,
            fallback_config_loader=lambda: (_ for _ in ()).throw(ValueError("bad json")),
            fallback_error_select_top=50,
        )
        assert got.select_top == 50
        assert got.source == "fallback_error"

    def test_no_fallback_loader_is_version_only(self):
        got = resolve_contract_feature_cols(version_loader=lambda: None, fallback_config_loader=None)
        assert got.select_top is None
        assert got.feature_cols == ()
        assert got.source == "none"

    def test_empty_feature_version_falls_through(self):
        got = resolve_contract_feature_cols(
            version_loader=lambda: {"version_id": "v0", "feature_cols": []},
            fallback_config_loader=lambda: {"select_top": 10},
        )
        assert got.use_version is False
        assert got.select_top == 10


class TestAlignEquivalence:
    def test_matches_legacy_implementation_column_by_column(self):
        df = _frame()
        expected = [f"feat_{i:03d}" for i in range(20)] + ["feat_missing_1", "feat_missing_2"]
        got = align_features_to_contract(df, expected, missing_ratio_limit=1.0)
        want = _legacy_align(df, expected)
        assert list(got.columns) == list(want.columns)
        pd.testing.assert_frame_equal(got, want)

    def test_missing_columns_filled_with_zero(self):
        df = _frame()
        got = align_features_to_contract(df, ["feat_000", "absent_col"], missing_ratio_limit=1.0)
        assert got["absent_col"].eq(0.0).all()
        np.testing.assert_allclose(got["feat_000"].to_numpy(), df["feat_000"].to_numpy())

    def test_base_column_order_is_canonical(self):
        df = _frame()
        got = align_features_to_contract(df, ["feat_001"], missing_ratio_limit=1.0)
        assert list(got.columns)[: len(BASE_COLUMNS)] == list(BASE_COLUMNS)

    def test_contract_break_raises_when_missing_ratio_exceeds_limit(self):
        df = _frame()
        # 期望 10 列、实际只有 2 列 → 80% 缺失 > 20%
        expected = ["feat_000", "feat_001"] + [f"ghost_{i}" for i in range(8)]
        with pytest.raises(FeatureContractError, match="特征契约严重不一致"):
            align_features_to_contract(df, expected)

    def test_limit_none_only_warns(self):
        df = _frame()
        expected = ["feat_000"] + [f"ghost_{i}" for i in range(9)]
        got = align_features_to_contract(df, expected, missing_ratio_limit=None)
        assert len(got.columns) == len(BASE_COLUMNS) + len(expected)

    def test_empty_expected_returns_input_unchanged(self):
        df = _frame()
        assert align_features_to_contract(df, []) is df
        assert align_features_to_contract(df, None) is df

    def test_duplicate_expected_columns_do_not_explode(self):
        df = _frame()
        got = align_features_to_contract(df, ["feat_000", "feat_000", "feat_001"], missing_ratio_limit=1.0)
        assert list(got.columns).count("feat_000") == 1

    def test_ridealong_in_explicit_contract_is_purged(self):
        df = _frame()
        df["wan_omission_cur"] = 1.0
        got = align_features_to_contract(
            df, ["feat_000", "wan_omission_cur"], missing_ratio_limit=1.0
        )
        assert "wan_omission_cur" not in got.columns


class TestSplitColumns:
    def test_split_removes_base_columns_only(self):
        cols = list(BASE_COLUMNS) + ["feat_a", "feat_b"]
        assert split_feature_columns(cols) == ["feat_a", "feat_b"]


class TestCachedConfigLoader:
    def test_reads_best_config_nested_shape(self, tmp_path):
        import json

        (tmp_path / "best_feature_config.json").write_text(
            json.dumps({"best_config": {"select_top": 30, "feature_selection_method": "rfe"}}),
            encoding="utf-8",
        )
        cfg = load_cached_feature_config([tmp_path])
        assert cfg == {"select_top": 30, "feature_selection_method": "rfe"}

    def test_missing_file_returns_none(self, tmp_path):
        assert load_cached_feature_config([tmp_path]) is None

    def test_flat_shape_is_normalized(self, tmp_path):
        """旧版缓存是扁平结构（无 best_config 包裹），必须同样归一，不得回落默认阈值。"""
        import json

        (tmp_path / "best_feature_config.json").write_text(
            json.dumps({"select_top": 12, "feature_selection_method": "lasso"}),
            encoding="utf-8",
        )
        cfg = load_cached_feature_config([tmp_path])
        assert cfg == {"select_top": 12, "feature_selection_method": "lasso"}

    def test_corrupt_file_is_skipped_for_next_dir(self, tmp_path, caplog):
        """坏 JSON 只能告警并继续找下一个目录；静默放弃会退回默认 select_top。"""
        import json

        bad = tmp_path / "bad"
        good = tmp_path / "good"
        bad.mkdir()
        good.mkdir()
        (bad / "best_feature_config.json").write_text("{not-json", encoding="utf-8")
        (good / "best_feature_config.json").write_text(
            json.dumps({"best_config": {"select_top": 20, "feature_selection_method": "rfe"}}),
            encoding="utf-8",
        )

        with caplog.at_level("WARNING"):
            cfg = load_cached_feature_config([bad, good])

        assert cfg == {"select_top": 20, "feature_selection_method": "rfe"}
        assert "失败" in caplog.text


class TestSchedulerThinWrappers:
    """auto_scheduler_v8 只做薄封装：判定全部委托给 core.features.contract。"""

    def _scheduler(self):
        from src.app.auto_scheduler_v8 import AutoSchedulerV8

        sched = AutoSchedulerV8.__new__(AutoSchedulerV8)
        sched.config = {}
        sched.orchestrator = None
        return sched

    def test_feature_setup_returns_contract_dict(self, monkeypatch):
        import src.app.auto_scheduler_v8 as sched_mod

        sentinel = FeatureContract(
            select_top=None,
            feature_selection_method="rfe",
            feature_cols=("feat_a",),
            use_version=True,
            version_id="v9",
        )
        monkeypatch.setattr(
            sched_mod, "resolve_contract_feature_cols", lambda **_: sentinel, raising=True
        )
        got = self._scheduler()._get_prediction_feature_setup()
        assert got == sentinel.as_setup_dict()

    def test_consistency_wrapper_converts_contract_error_to_model_error(self, monkeypatch):
        import src.app.auto_scheduler_v8 as sched_mod
        from src.core.utils.errors import ModelError

        monkeypatch.setattr(
            sched_mod,
            "align_features_to_contract",
            lambda *_a, **_k: (_ for _ in ()).throw(FeatureContractError("boom")),
            raising=True,
        )
        with pytest.raises(ModelError, match="boom"):
            self._scheduler()._ensure_feature_consistency(_frame(), ["feat_000"])

    def test_consistency_without_expected_cols_uses_version_contract(self, monkeypatch):
        monkeypatch.setattr(
            contract_mod,
            "_default_version_loader",
            lambda: {"version_id": "v2", "feature_cols": ["feat_000", "feat_001"]},
            raising=True,
        )
        df = _frame()
        got = self._scheduler()._ensure_feature_consistency(df)
        assert {"feat_000", "feat_001"}.issubset(got.columns)
        assert "feat_002" not in got.columns


class TestAnalyzeThinWrapper:
    def test_inference_feature_builder_uses_contract(self, monkeypatch):
        import src.app.analyze_and_send as aas

        monkeypatch.setattr(contract_mod, "_default_version_loader", lambda: None, raising=True)
        monkeypatch.setattr(aas, "load_cached_feature_config", lambda _dirs: None, raising=True)

        class _FakeEngineer:
            def __init__(self):
                self.kwargs = None

            def extract_all_features(self, df, **kwargs):
                self.kwargs = kwargs
                return df.copy()

        engineer = _FakeEngineer()
        df = _frame()
        features, cols, contract = aas._build_inference_features(df, engineer)
        assert engineer.kwargs["select_top"] is None
        assert engineer.kwargs["feature_selection_method"] == "rfe"
        assert engineer.kwargs["honor_contract"] is True
        assert set(cols) == set(features.columns) - set(BASE_COLUMNS)
        assert contract.use_version is False and contract.source == "none"

    def test_inference_feature_builder_aligns_and_warns_only(self, monkeypatch):
        import src.app.analyze_and_send as aas

        monkeypatch.setattr(
            contract_mod,
            "_default_version_loader",
            lambda: {"version_id": "v3", "feature_cols": ["feat_000", "ghost_a", "ghost_b"]},
            raising=True,
        )

        class _FakeEngineer:
            def extract_all_features(self, df, **_kwargs):
                return df.copy()

        df = _frame()
        features, cols, contract = aas._build_inference_features(df, _FakeEngineer())
        assert contract.use_version is True and contract.version_id == "v3"
        # analyze 历史语义：缺失只告警不拒绝
        assert "ghost_a" in features.columns
        assert features["ghost_a"].eq(0.0).all()
        assert cols == ["feat_000", "ghost_a", "ghost_b"]
