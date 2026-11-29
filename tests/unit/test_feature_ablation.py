"""R3 逐特征消融单测（对照验证报告 2026-10-05 整改项 R3）。

桩预测器语义：p = one-hot(int(row[0]))——第一列携带下期真实数字时基线全中，
掩码后塌缩到均值 ⇒ 信息列 delta>0、噪声列 delta=0，可精确断言。
"""

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from src.core.features.group_ablation import (  # noqa: E402
    POSITIONS,
    run_feature_ablation,
    run_and_persist_feature_level,
    select_features_for_cycle,
)

FEATURE_COLS = ["f_info", "f_noise"]


def _make_data(n: int = 50, seed: int = 42):
    rng = np.random.default_rng(seed)
    digits = rng.integers(0, 10, n)
    df_history = pd.DataFrame({p: digits for p in POSITIONS})
    # X[i] → y[i+1]：信息列携带下期真实数字（末行补当前值）
    f_info = np.append(digits[1:], digits[-1]).astype(float)
    df_features = pd.DataFrame(
        {"f_info": f_info, "f_noise": rng.integers(0, 10, n).astype(float)}
    )
    return df_features, df_history


class _StubModel:
    def predict_proba_position(self, pos: str, row: np.ndarray) -> np.ndarray:
        d = int(np.clip(round(float(row[0])), 0, 9))
        p = np.full(10, 1e-9)
        p[d] = 1.0
        return p


class _StubPredictor:
    stacking = {p: _StubModel() for p in POSITIONS}


class _StubEngineer:
    """空组映射桩（避免真实 engineer 的重组件计算）。"""

    class _Cfg:
        @staticmethod
        def get_enabled_features():
            return []

    config = _Cfg()


class TestSelectFeaturesForCycle:
    def test_unmeasured_first(self):
        state = {"features": {"b": {"last_measured_cycle": "2026-10-01"}}}
        picked = select_features_for_cycle(["a", "b", "c"], state, 2)
        assert picked == ["a", "c"]

    def test_stale_by_cycle(self):
        state = {
            "features": {
                "a": {"last_measured_cycle": "2026-09-01"},
                "b": {"last_measured_cycle": "2026-10-05"},
            }
        }
        picked = select_features_for_cycle(["a", "b"], state, 1)
        assert picked == ["a"]


class TestRunFeatureAblation:
    def test_informative_vs_noise(self):
        df_features, df_history = _make_data()
        res = run_feature_ablation(
            _StubPredictor(), df_features, FEATURE_COLS, df_history, FEATURE_COLS
        )
        assert res.get("baseline_top8") == 1.0, "信息列未掩码时应全中"
        # top-8 平局数学：掩码后 top8 仍覆盖 8/10 数字 ⇒ 信息列 delta≈0.2 而非 0.9
        assert res["features"]["f_info"]["delta"] > 0.1, "信息列掩码应显著掉分"
        assert abs(res["features"]["f_noise"]["delta"]) < 1e-9, "噪声列掩码不应有影响"
        assert res["features"]["f_info"]["ci_low"] > 0.0

    def test_budget_skips(self):
        df_features, df_history = _make_data()
        res = run_feature_ablation(
            _StubPredictor(), df_features, FEATURE_COLS, df_history, FEATURE_COLS,
            time_budget_s=-1.0,
        )
        assert len(res["skipped"]) == len(FEATURE_COLS), "预算耗尽应全部跳过"

    def test_unknown_feature_skipped(self):
        df_features, df_history = _make_data()
        res = run_feature_ablation(
            _StubPredictor(), df_features, FEATURE_COLS, df_history, ["ghost"]
        )
        assert res["skipped"] == [{"feature": "ghost", "reason": "不在特征矩阵"}]


class TestRunAndPersist:
    def test_accumulates_state(self, tmp_path, monkeypatch):
        import src.core.features.group_ablation as ga

        monkeypatch.setattr(ga, "FEATURE_STATE_PATH", tmp_path / "feature_ablation_state.json")
        monkeypatch.setattr(ga, "_memory_ok", lambda: True)  # 内存门打桩（批跑时机器内存波动会误跳过）
        df_features, df_history = _make_data()
        res = ga.run_and_persist_feature_level(
            _StubPredictor(), _StubEngineer(), df_features, FEATURE_COLS, df_history,
            cycle="2026-10-05",
        )
        assert res.get("features"), "首轮应产出测量"
        saved = json.loads((tmp_path / "feature_ablation_state.json").read_text(encoding="utf-8"))
        assert set(saved["features"].keys()) == set(FEATURE_COLS)
        assert saved["features"]["f_info"]["n_runs"] == 1
        assert saved["features"]["f_info"]["delta_mean"] > 0.1
        assert saved["run_index"] == 1

    def test_rotation_second_run_picks_all(self, tmp_path, monkeypatch):
        import src.core.features.group_ablation as ga

        monkeypatch.setattr(ga, "FEATURE_STATE_PATH", tmp_path / "s.json")
        monkeypatch.setattr(ga, "_memory_ok", lambda: True)
        df_features, df_history = _make_data()
        ga.run_and_persist_feature_level(
            _StubPredictor(), _StubEngineer(), df_features, FEATURE_COLS, df_history,
            cycle="d1",
        )
        # 全列已测 + per_run=1 → 应选最久未测（轮转不空转）
        state = json.loads((tmp_path / "s.json").read_text(encoding="utf-8"))
        picked = ga.select_features_for_cycle(FEATURE_COLS, state, 1)
        assert len(picked) == 1 and picked[0] in FEATURE_COLS


class TestReport:
    def test_build_report(self, tmp_path, monkeypatch):
        import scripts.feature_ablation_report as rep

        state = {
            "run_index": 3,
            "last_run": {
                "cycle": "2026-10-05",
                "baseline_top8": 0.8,
                "n_periods": 60,
                "elapsed_s": 12.0,
            },
            "features": {
                "f_good": {"delta_mean": 0.02, "delta_last": 0.02, "ci_low_last": 0.005,
                            "ci_high_last": 0.04, "n_runs": 2, "group": "g1"},
                "f_bad": {"delta_mean": -0.01, "delta_last": -0.01, "ci_low_last": -0.03,
                           "ci_high_last": 0.01, "n_runs": 2, "group": "g2"},
            },
        }
        text = rep.build_report(state)
        assert "覆盖进度" in text and "贡献分排序" in text
        assert "invalid_feature_mask 候选" in text
        assert "`f_bad`" in text and "`f_good`" in text


class TestAutoMask:
    """拍板项②：invalid_feature_mask 自动置位（默认关 + 证据阈值门控）。"""

    def _state(self, deltas: list[float], feat: str = "f_bad") -> dict:
        """构造累计 n 轮测量 state（deltas 即逐轮 delta）。"""
        n = len(deltas)
        mean = float(np.mean(deltas))
        se = float(np.std(deltas, ddof=1) / np.sqrt(n)) if n > 1 else 0.0
        return {
            "run_index": n,
            "features": {
                feat: {
                    "delta_last": deltas[-1],
                    "delta_mean": round(mean, 6),
                    "ci_low_last": round(mean - 1.96 * se, 6),
                    "ci_high_last": round(mean + 1.96 * se, 6),
                    "n_runs": n,
                    "deltas": list(deltas),
                    "group": "g",
                }
            },
        }

    def test_disabled_by_default(self, tmp_path, monkeypatch):
        """开关默认关：无论证据如何，零写盘零置位。"""
        from src.core.features import auto_feature_learner as afl
        from src.core.features import group_ablation as ga

        monkeypatch.delenv("PL5_FEATURE_ABLATION_AUTO_MASK", raising=False)
        monkeypatch.setattr(afl, "INVALID_MASK_PATH", tmp_path / "m.json")
        out = ga.maybe_auto_mask_from_state(self._state([-0.5] * 5))
        assert out == []
        assert not (tmp_path / "m.json").exists()

    def test_requires_evidence_threshold(self, tmp_path, monkeypatch):
        """证据不足不置位：n_runs<min_runs，或跨轮合并 CI 上界>0。"""
        from src.core.features import auto_feature_learner as afl
        from src.core.features import group_ablation as ga

        monkeypatch.setenv("PL5_FEATURE_ABLATION_AUTO_MASK", "1")
        monkeypatch.setattr(afl, "INVALID_MASK_PATH", tmp_path / "m.json")

        # n_runs=2 < 3
        assert ga.maybe_auto_mask_from_state(self._state([-0.5, -0.5])) == []
        assert not (tmp_path / "m.json").exists()

        # 3 轮但 delta 围绕 0（噪声）：合并 CI 上界>0 → 不置位
        noisy = self._state([-0.02, 0.03, -0.01])
        assert ga.maybe_auto_mask_from_state(noisy) == []
        assert not (tmp_path / "m.json").exists()

    def test_writes_on_consistent_negative(self, tmp_path, monkeypatch):
        """开关开 + 3 轮全负 + 合并 CI 上界<=0 → 写 mask 且格式契约一致。"""
        import json as _json

        from src.core.features import auto_feature_learner as afl
        from src.core.features import group_ablation as ga

        monkeypatch.setenv("PL5_FEATURE_ABLATION_AUTO_MASK", "1")
        mp = tmp_path / "m.json"
        monkeypatch.setattr(afl, "INVALID_MASK_PATH", mp)

        out = ga.maybe_auto_mask_from_state(self._state([-0.30, -0.28, -0.31]))
        assert out == ["f_bad"]
        payload = _json.loads(mp.read_text(encoding="utf-8"))
        assert payload["version"] == "1.0"
        assert payload["invalid_features"] == ["f_bad"]
        assert "f_bad" in payload["reason"]["ablation_delta_ci_nonpositive"]
        # 幂等：再跑一次不重复置位
        assert ga.maybe_auto_mask_from_state(self._state([-0.30, -0.28, -0.31])) == []

    def test_protects_base_cols_and_merges_existing(self, tmp_path, monkeypatch):
        """基础列永不置位；已有 mask 条目 union 合并不覆盖。"""
        import json as _json

        from src.core.features import auto_feature_learner as afl
        from src.core.features import group_ablation as ga

        monkeypatch.setenv("PL5_FEATURE_ABLATION_AUTO_MASK", "1")
        mp = tmp_path / "m.json"
        mp.write_text(
            _json.dumps(
                {
                    "version": "1.0",
                    "invalid_features": ["f_other"],
                    "reason": {"low_vote_and_correlated": ["f_other"]},
                    "n_invalid": 1,
                    "created_at": "2026-10-04T00:00:00",
                }
            ),
            encoding="utf-8",
        )
        monkeypatch.setattr(afl, "INVALID_MASK_PATH", mp)

        st = self._state([-0.5] * 4)
        st["features"]["wan"] = dict(st["features"]["f_bad"])  # 基础列同证据
        out = ga.maybe_auto_mask_from_state(st)
        assert out == ["f_bad"]  # "wan" 被保护
        payload = _json.loads(mp.read_text(encoding="utf-8"))
        assert sorted(payload["invalid_features"]) == ["f_bad", "f_other"]  # union
        assert payload["reason"]["low_vote_and_correlated"] == ["f_other"]  # 原因保留
