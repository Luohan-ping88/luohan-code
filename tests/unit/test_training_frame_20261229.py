"""2026-12-29 闭环回归：训练帧单一真源（P0-1）、契约缺失 fail-loud（P0-2）、降级留痕（P1-2）。

覆盖：
1. ``feature_labels`` 必须排除 ``date``（修复前 ``date`` 进入特征矩阵导致
   ``ValueError: could not convert string to float``）；
2. 有契约快照：按契约列返回、缺失补齐、契约外列丢弃；
3. 无契约快照：默认抛 ``ContractMissingError``（fail-loud），显式放行时回退并记录 ride-along；
4. ``degrade`` 助手：留痕 + 计数 + ``reraise`` 语义；
5. ``main._save_models_guarded``：``expect=0`` 时默认拒绝写模型。
"""

from __future__ import annotations

import pandas as pd
import pytest

from src.core.features import training_frame as tf
from src.core.features.training_frame import (
    ContractMissingError,
    TrainingFrameMeta,
    allow_no_contract_flag,
    best_select_top,
    build_training_frame,
    feature_labels,
    resolve_contract_feature_cols,
)
from src.core.utils.degrade import degrade, degraded_snapshot, record_degraded


def _frame() -> pd.DataFrame:
    return pd.DataFrame(
        {
            "period": [2026347],
            "date": ["2026-12-27"],
            "full_number": ["75515"],
            "wan": [7],
            "qian": [5],
            "bai": [5],
            "shi": [1],
            "ge": [5],
            "feat_a": [0.1],
            "feat_b": [0.2],
        }
    )


@pytest.mark.unit
def test_feature_labels_excludes_date_and_positions():
    labels = feature_labels()
    assert "date" in labels
    assert "period" in labels
    for pos in ("wan", "qian", "bai", "shi", "ge"):
        assert pos in labels


@pytest.mark.unit
def test_contract_present_uses_contract_cols(monkeypatch):
    monkeypatch.setattr(
        tf,
        "load_contract_snapshot",
        lambda: {"feature_cols": ["feat_a", "feat_missing"], "feature_count": 2},
    )
    df = _frame()
    cols, meta = resolve_contract_feature_cols(df)
    assert cols == ["feat_a", "feat_missing"]
    assert df["feat_missing"].iloc[0] == 0.0
    assert meta.contract_used is True
    assert meta.filled_missing_contract_cols == ["feat_missing"]


@pytest.mark.unit
def test_contract_missing_fails_loud(monkeypatch):
    monkeypatch.delenv(tf.ALLOW_NO_CONTRACT_ENV, raising=False)
    monkeypatch.setattr(tf, "load_contract_snapshot", lambda: {})
    with pytest.raises(ContractMissingError):
        resolve_contract_feature_cols(_frame())


@pytest.mark.unit
def test_contract_missing_allowed_falls_back(monkeypatch):
    monkeypatch.setenv(tf.ALLOW_NO_CONTRACT_ENV, "1")
    monkeypatch.setattr(tf, "load_contract_snapshot", lambda: {})
    df = _frame()
    cols, meta = resolve_contract_feature_cols(df)
    assert meta.fallback_used is True
    assert meta.allow_no_contract is True
    assert "date" not in cols
    assert "feat_a" in cols and "feat_b" in cols
    assert isinstance(meta, TrainingFrameMeta)


@pytest.mark.unit
@pytest.mark.parametrize(("value", "expected"), [("1", True), ("yes", True), ("0", False), ("", False)])
def test_allow_no_contract_env(monkeypatch, value, expected):
    monkeypatch.setenv(tf.ALLOW_NO_CONTRACT_ENV, value)
    assert allow_no_contract_flag() is expected


@pytest.mark.unit
def test_degrade_records_and_reraises():
    before = degraded_snapshot()["count"]
    with degrade("unit.test", reason="expected"):
        raise ValueError("swallowed")
    assert degraded_snapshot()["count"] == before + 1

    with pytest.raises(RuntimeError):
        with degrade("unit.test.raise", reason="must_fail", reraise=True):
            raise RuntimeError("boom")
    snap = degraded_snapshot()
    assert snap["by_operation"].get("unit.test.raise") == 1
    assert snap["events"][-1]["error_type"] == "RuntimeError"


@pytest.mark.unit
def test_record_degraded_message_truncated():
    long_msg = "x" * 900
    event = record_degraded("unit.truncate", ValueError(long_msg))
    assert len(event.message) == 500


@pytest.mark.unit
def test_save_models_guarded_refuses_without_contract(monkeypatch):
    import src.core.config_effective as ce

    monkeypatch.setattr(ce, "snapshot_effective_config", lambda *a, **k: None)
    import main as pl5_main

    class _StubVM:
        def load_feature_version(self):
            return {}

    monkeypatch.setattr(
        "src.core.features.feature_version_manager.get_feature_version_manager",
        lambda: _StubVM(),
    )

    class _Predictor:
        saved = False

        def save_models(self):
            _Predictor.saved = True

    assert pl5_main._save_models_guarded(_Predictor(), ["a", "b"], force=False) is False
    assert _Predictor.saved is False
    assert (
        pl5_main._save_models_guarded(
            _Predictor(), ["a", "b"], force=False, allow_no_contract=True
        )
        is True
    )
    assert _Predictor.saved is True


class _StubEngineer:
    """``FeatureEngineer`` 替身：记录 extract 入参并回放预置特征帧。"""

    def __init__(self, frame: pd.DataFrame) -> None:
        self.frame = frame
        self.called = False
        self.kwargs: dict = {}

    def extract_all_features(self, df, **kwargs):
        self.called = True
        self.kwargs = dict(kwargs)
        return self.frame.copy()


@pytest.mark.unit
def test_build_training_frame_uses_best_select_top_when_none(monkeypatch):
    """``select_top=None`` 时取生产默认（best_select_top），并透传契约/选择方法。

    这是 ``main.py`` 与 ``task_train`` 共同入口——口径漂移会直接产出与契约
    不可互换的模型，故钉住透传参数。
    """
    monkeypatch.setattr(tf, "load_contract_snapshot", lambda: {"feature_cols": ["feat_a"]})
    monkeypatch.setattr(tf, "best_select_top", lambda default=171: 171)
    stub = _StubEngineer(_frame())

    df_features, cols, meta = build_training_frame(_frame(), engineer=stub)

    assert stub.kwargs["select_top"] == 171
    assert stub.kwargs["feature_selection_method"] == "rfe"
    assert stub.kwargs["honor_contract"] is True
    assert cols == ["feat_a"]
    assert meta.select_top == 171
    assert meta.feature_selection_method == "rfe"


@pytest.mark.unit
def test_build_training_frame_fails_fast_before_extraction(monkeypatch):
    """契约缺失且未放行：必须在特征工程**之前**抛错（P0-2 fail-fast，省掉分钟级白跑）。"""
    monkeypatch.delenv(tf.ALLOW_NO_CONTRACT_ENV, raising=False)
    monkeypatch.setattr(tf, "load_contract_snapshot", lambda: {})
    stub = _StubEngineer(_frame())

    with pytest.raises(ContractMissingError):
        build_training_frame(_frame(), select_top=171, engineer=stub)

    assert stub.called is False, "契约缺失时不得进入特征工程"


@pytest.mark.unit
def test_build_training_frame_allow_no_contract_falls_back(monkeypatch):
    """显式放行：无契约时回退到非标签列 + 剔除 ride-along，并在 meta 留痕。"""
    monkeypatch.setattr(tf, "load_contract_snapshot", lambda: {})
    stub = _StubEngineer(_frame())

    _, cols, meta = build_training_frame(
        _frame(), select_top=171, engineer=stub, allow_no_contract=True
    )

    assert stub.called is True
    assert meta.allow_no_contract is True
    assert meta.fallback_used is True
    assert "date" not in cols and "feat_a" in cols


@pytest.mark.unit
def test_best_select_top_reads_config_and_defaults(tmp_path, monkeypatch):
    """读 ``best_feature_config.json``；缺失或损坏时回退 171（与 R8 契约一致）。"""
    monkeypatch.setattr("src.core.config.MODELS_DIR", tmp_path)
    cfg = tmp_path / "best_feature_config.json"
    cfg.write_text('{"best_config": {"select_top": 42}}', encoding="utf-8")
    assert best_select_top() == 42

    cfg.write_text("{not json", encoding="utf-8")
    assert best_select_top() == 171

    cfg.unlink()
    assert best_select_top() == 171


@pytest.mark.unit
def test_training_frame_meta_to_dict_is_manifest_safe():
    """``to_dict`` 是运行清单的落盘口径：键集必须稳定，ride-along 列表深拷贝。"""
    drops = ["r1"]
    meta = TrainingFrameMeta(
        select_top=171,
        feature_selection_method="rfe",
        honor_contract=True,
        contract_used=True,
        contract_feature_count=171,
        fallback_used=False,
        ridealong_dropped=drops,
    )
    d = meta.to_dict()
    assert d["select_top"] == 171
    assert d["ridealong_dropped"] == ["r1"]
    drops.append("mutated")
    assert d["ridealong_dropped"] == ["r1"], "to_dict 必须深拷贝，避免后续改写污染清单"
