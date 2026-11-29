"""R2 特征组统计守门（src/core/features/feature_group_gate.py）单元测试。

覆盖：强关联组 PASSED / 随机组 BELOW_GATE / 可达性 fail-closed / FDR 单调、
state 往返、观测与 enforce 两模式、fg:markov 首例校准（lag1 特征随机独立 → BELOW_GATE）。
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from src.core.features import feature_group_gate as fgg


def _synth_df(n: int = 3000, seed: int = 7):
    """合成数据：strong 特征=下期 ge 的确定性函数（真关联）；noise 特征=纯随机。"""
    rng = np.random.default_rng(seed)
    digits = {p: rng.integers(0, 10, n) for p in fgg.POSITIONS}
    df = pd.DataFrame(digits)
    # 标签泄漏自检：run_gate 用 shift(-1) → strong 特征应与"下一期 ge"关联，
    # 即 strong_t = f(ge_{t+1}) —— 构造为 ge_{t+1} 的函数（提前 shift）
    ge_next = df["ge"].shift(-1)
    df["strong_feat"] = (ge_next % 5).astype(float)  # 5 桶 × 下期 ge 强关联
    df["noise_feat"] = rng.normal(0, 1, n)
    return df


class TestRunGate:
    def test_strong_group_passes_noise_below(self):
        df = _synth_df()
        gmap = {"strong": ["strong_feat"], "noise": ["noise_feat"]}
        state = fgg.run_gate(df, list(df.columns), group_map=gmap)
        s = state["group_summary"]
        # strong: 5 桶 × ge 下期 10 类 → 强卡方信号
        assert s["strong"]["group_verdict"] == fgg.VERDICT_PASSED
        # noise: 与任何下期标签独立 → BELOW_GATE
        assert s["noise"]["group_verdict"] == fgg.VERDICT_BELOW

    def test_label_is_next_period(self):
        """防泄漏自检：标签必须是下期数字（strong 与同期 ge 无关、与下期 ge 强关联）。"""
        df = _synth_df(n=4000, seed=42)
        gmap = {"strong": ["strong_feat"]}
        state = fgg.run_gate(df, ["strong_feat"], group_map=gmap)
        # strong 与下期 ge 显著（PASSED 位置含 ge）；与同期 ge 不显著
        ge_test = [t for t in state["tests"] if t["position"] == "ge"][0]
        wan_test = [t for t in state["tests"] if t["position"] == "wan"][0]
        assert ge_test["verdict"] == fgg.VERDICT_PASSED
        assert wan_test["verdict"] == fgg.VERDICT_BELOW

    def test_empty_group_skipped(self):
        df = _synth_df(n=500)
        state = fgg.run_gate(df, ["strong_feat"], group_map={"ghost": ["no_such_col"]})
        assert state["group_summary"]["ghost"]["group_verdict"] == fgg.VERDICT_SKIPPED or \
            state["group_summary"]["ghost"]["SKIPPED"] > 0

    def test_small_sample_unreachable(self):
        """Cochran 可达性：小样本/退化桶 → STRUCTURALLY_UNREACHABLE（不产生伪判定）。"""
        rng = np.random.default_rng(3)
        n = 30
        df = pd.DataFrame({p: rng.integers(0, 10, n) for p in fgg.POSITIONS})
        df["tiny_feat"] = rng.normal(0, 1, n)
        state = fgg.run_gate(df, ["tiny_feat"], group_map={"tiny": ["tiny_feat"]})
        s = state["group_summary"]["tiny"]
        assert s["group_verdict"] == fgg.VERDICT_UNREACHABLE
        assert s["STRUCTURALLY_UNREACHABLE"] == 5  # 5 位置全不可达

    def test_selection_effect_regression(self):
        """选择效应回归：多噪声特征组的组内最小 p 不得假阳性 PASSED。

        背景：修正前 volatility_range（119 特征）在生产数据上 min_p=0.0052
        假 PASSED——n 个纯噪声特征 min_p 期望仅 ~1/n。组内 Bonferroni 后
        大噪声组必须 BELOW_GATE。
        """
        rng = np.random.default_rng(99)
        n = 5000
        df = pd.DataFrame({p: rng.integers(0, 10, n) for p in fgg.POSITIONS})
        for i in range(60):  # 60 个纯噪声特征
            df[f"noise_{i}"] = rng.normal(0, 1, n)
        gmap = {"big_noise": [f"noise_{i}" for i in range(60)]}
        state = fgg.run_gate(df, list(df.columns), group_map=gmap)
        s = state["group_summary"]["big_noise"]
        assert s["group_verdict"] == fgg.VERDICT_BELOW, f"选择效应回归失败: {s}"

    def test_fdr_q_monotone(self):
        df = _synth_df(n=4000)
        state = fgg.run_gate(df, list(df.columns), group_map={"s": ["strong_feat"], "n": ["noise_feat"]})
        qs = [t["q_value"] for t in state["tests"] if "q_value" in t]
        ps = [t["min_p"] for t in state["tests"] if "q_value" in t]
        order = np.argsort(ps)
        assert all(qs[order[i]] <= qs[order[i + 1]] + 1e-9 for i in range(len(qs) - 1))


class TestStateIo:
    def test_roundtrip(self, tmp_path):
        df = _synth_df(n=1000)
        state = fgg.run_gate(df, ["noise_feat"], group_map={"n": ["noise_feat"]})
        p = tmp_path / "fg_state.json"
        assert fgg.save_state(state, p) is True
        loaded = fgg.load_state(p)
        assert loaded is not None
        assert loaded["group_summary"]["n"]["group_verdict"] == state["group_summary"]["n"]["group_verdict"]

    def test_load_missing_none(self, tmp_path):
        assert fgg.load_state(tmp_path / "nope.json") is None


class TestIsGroupEnabled:
    def test_observe_mode_always_true(self, tmp_path, monkeypatch):
        monkeypatch.delenv("PL5_FG_GATE_ENFORCE", raising=False)
        monkeypatch.setattr(fgg, "STATE_PATH", tmp_path / "s.json")
        assert fgg.is_group_enabled("anything") is True  # 无 state fail-open

    def test_enforce_blocks_below_gate(self, tmp_path, monkeypatch):
        monkeypatch.setenv("PL5_FG_GATE_ENFORCE", "1")
        df = _synth_df(n=1000)
        state = fgg.run_gate(df, ["noise_feat"], group_map={"noise": ["noise_feat"]})
        p = tmp_path / "s.json"
        fgg.save_state(state, p)
        monkeypatch.setattr(fgg, "STATE_PATH", p)
        assert fgg.is_group_enabled("noise") is False       # BELOW_GATE 拒绝
        assert fgg.is_group_enabled("unknown_group") is True  # 未检验组放行


class TestMarkovFirstCalibration:
    """fg:markov 首例校准：lag1 数字指示特征 vs 下期数字（马氏性）随机独立 → BELOW_GATE。

    对齐既有实证（tmp/matrix_structure_test_20260920.py：7727 期全量马氏性卡方
    p=0.16~0.98 独立）。守门器在合成均匀数据上应复现同一结论。
    """

    def test_lag1_features_below_gate_on_uniform(self):
        rng = np.random.default_rng(2026)
        n = 6000
        df = pd.DataFrame({p: rng.integers(0, 10, n) for p in fgg.POSITIONS})
        # lag1 指示特征（马尔可夫转移特征的载体）
        for p in fgg.POSITIONS:
            df[f"lag1_{p}"] = df[p].shift(1).fillna(0)
        gmap = {"fg:markov": [f"lag1_{p}" for p in fgg.POSITIONS]}
        state = fgg.run_gate(df, list(df.columns), group_map=gmap)
        s = state["group_summary"]["fg:markov"]
        # 均匀独立数据：lag1 与下期数字独立 → 至少 4/5 位置 BELOW_GATE（留 1 容错）
        assert s["BELOW_GATE"] >= 4, f"markov 首例校准失败: {s}"
        assert s["group_verdict"] == fgg.VERDICT_BELOW


class TestGroupColumnMap:
    def test_prefix_mapping(self):
        cols = ["wan_gv_swing_high_5", "cntrd_wan_mean_5", "swb_wan_chi10", "product_digits"]
        m = fgg.group_column_map(cols)
        assert "wan_gv_swing_high_5" in m["volatility_range"]
        assert "cntrd_wan_mean_5" in m["centroid"]
        assert "swb_wan_chi10" in m["swb_short_window"]
        assert "product_digits" in m["ungrouped"]
