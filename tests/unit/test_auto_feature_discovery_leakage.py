"""P2-10 第十四轮（2026-12-03）缺陷②③修复回归：按位置评估 + past-only 候选。

背景：第十三轮取证发现 run_auto_feature_discovery 两个阻断缺陷——
  ② y_by_pos 池化成 5×N 与 N 行 base/候选形状不匹配 → 83/83 候选评估崩溃；
  ③ base=当期原始数字列（目标在特征中，泄漏）且滚动/差分/交互候选含当期值。
本文件锁死三件事：
  1. 泄漏守卫：扰动当期数字后全部候选必须逐值不变（任何候选不得依赖当期开奖）。
  2. 契约守卫：按位置评估时 base 参考不含任何当期数字列，结果带 pos。
  3. 门控行为：周期构造的真信号能过三门（正控制），噪声候选过不了（负控制）。
"""

import numpy as np
import pandas as pd

import src.core.features.auto_feature_learner as afl
from src.core.features.auto_feature_learner import (
    CandidateGenerator,
    CandidateResult,
    SignificanceGate,
    fdr_bh_correct,
    run_auto_feature_discovery,
)

DIGITS = ["wan", "qian", "bai", "shi", "ge"]


def _make_df(n=120, seed=0):
    rng = np.random.default_rng(seed)
    return pd.DataFrame(
        {
            "period": [str(2026001 + i) for i in range(n)],
            "wan": rng.integers(0, 10, n),
            "qian": rng.integers(0, 10, n),
            "bai": rng.integers(0, 10, n),
            "shi": rng.integers(0, 10, n),
            "ge": rng.integers(0, 10, n),
        }
    )


class TestCandidatesPastOnly:
    def test_current_row_perturbation_invariant(self):
        """泄漏守卫：仅改当期一行数字，所有候选必须逐值不变。

        若任何候选依赖当期数字（如旧版滚动含 s(t)、差分含当期），扰动当期后
        该候选最后一行必然变化 → 断言失败。
        """
        df = _make_df(n=60, seed=3)
        before = CandidateGenerator.generate_candidates(df, max_candidates=200)
        df2 = df.copy()
        df2.iloc[-1, df2.columns.get_indexer(DIGITS)] = [9, 8, 7, 6, 5]
        after = CandidateGenerator.generate_candidates(df2, max_candidates=200)
        assert len(before) == len(after)
        for a, b in zip(before, after):
            assert a.equals(b), f"候选 {a.columns[0]} 依赖了当期数字（泄漏）"

    def test_lag_rolling_diff_semantics(self):
        """语义抽查：滚动窗只含 <t 的 w 个值；差分 = t-1 与 t-2 之差。"""
        df = _make_df(n=40, seed=7)
        s = df["wan"].astype(float)
        cands = {
            c.columns[0]: c.iloc[:, 0]
            for c in CandidateGenerator.generate_candidates(df, max_candidates=200)
        }
        t = 30
        assert cands["cand_rollmean_wan_5"].iloc[t] == s.shift(1).rolling(5).mean().iloc[t]
        assert cands["cand_rollstd_wan_5"].iloc[t] == s.shift(1).rolling(5).std().iloc[t]
        assert cands["cand_diff_wan"].iloc[t] == (s.diff().shift(1)).iloc[t]
        assert cands["cand_inter_sum_wan_ge"].iloc[t] == (s + df["ge"]).shift(1).iloc[t]


class TestPerPositionEvaluation:
    def test_base_excludes_current_digits_and_pos_recorded(self, monkeypatch):
        """契约守卫：按位置评估时 base 不得含任何当期数字列；结果带 pos。"""
        df = _make_df(n=80, seed=1)
        captured = []

        def fake_evaluate(self, base_X, candidate, y, pos, k=8):
            captured.append((pos, tuple(base_X.columns), candidate.name))
            return CandidateResult(name=candidate.name, transform_type="auto", pos=pos)

        monkeypatch.setattr(afl.SignificanceGate, "evaluate", fake_evaluate)
        y_by_pos = {"wan": df["wan"].astype(int), "ge": df["ge"].astype(int)}
        results = run_auto_feature_discovery(
            df, y_by_pos=y_by_pos, base_feature_cols=list(DIGITS),
            write_discoveries=False, max_candidates=10,
        )
        assert len(results) == 2 * 10
        assert len(captured) == 2 * 10
        assert {r.pos for r in results} == {"wan", "ge"}
        for pos, base_cols, _cand in captured:
            assert pos in ("wan", "ge")
            for d in DIGITS:
                assert d not in base_cols, f"位置 {pos} 的 base 含当期数字列 {d}（泄漏）"
            assert base_cols, "base 参考不应为空"
            assert all(c.endswith(("_lag1", "_lag2", "_lag3")) for c in base_cols)

    def test_real_pipeline_shapes_ok(self):
        """缺陷②回归：真实 pipeline 小样本端到端不崩溃，结果数 = 位置数 x 候选数。"""
        df = _make_df(n=200, seed=2)
        y_by_pos = {"wan": df["wan"].astype(int), "ge": df["ge"].astype(int)}
        results = run_auto_feature_discovery(
            df, y_by_pos=y_by_pos, base_feature_cols=list(DIGITS),
            write_discoveries=False, max_candidates=8,
        )
        assert len(results) == 16
        assert all(isinstance(r, CandidateResult) for r in results)


class TestGateControls:
    def test_negative_control_noise_rejected(self):
        """负控制：与 y 无关的噪声候选必须被三门拦截。"""
        df = _make_df(n=150, seed=4)
        gate = SignificanceGate()
        base_X = pd.DataFrame(
            {f"{c}_lag{k}": df[c].shift(k) for c in ("qian", "bai") for k in (1, 2, 3)}
        )
        cand = pd.Series(np.random.default_rng(9).random(150), name="cand_noise")
        res = gate.evaluate(base_X, cand, df["wan"].astype(int), pos="wan")
        assert res.passed is False

    def test_positive_control_periodic_signal_passes(self, monkeypatch):
        """正控制：wan(t)=t%7 的周期 7 确定性信号必须能通过三门（证明修后的
        流水线不是"永远 0 通过"的死门——真信号进得来，噪声出不去）。"""
        n = 300
        rng = np.random.default_rng(5)
        df = pd.DataFrame(
            {
                "period": [str(2026001 + i) for i in range(n)],
                "wan": [i % 7 for i in range(n)],  # 周期 7 的确定性数字（真信号）
                "qian": rng.integers(0, 10, n),
                "bai": rng.integers(0, 10, n),
                "shi": rng.integers(0, 10, n),
                "ge": rng.integers(0, 10, n),
            }
        )
        # base 只用 qian/bai 滞后（无信息参考）——周期信号只能由候选捕获。
        # 用 n_perm=40 的快门（真信号 perm_p=0 对阈值不敏感），控制单测时长。
        class _FastGate(SignificanceGate):
            def __init__(self, *a, **k):
                super().__init__(*a, **k)
                self.n_perm = 40

        monkeypatch.setattr(afl, "SignificanceGate", _FastGate)
        results = run_auto_feature_discovery(
            df, y_by_pos={"wan": df["wan"].astype(int)},
            base_feature_cols=["qian", "bai"],
            write_discoveries=False, max_candidates=200,
        )
        passed = [r for r in results if r.passed]
        assert len(passed) >= 1, "周期 7 真信号未能过三门（流水线可能仍坏）"
        assert any(r.name == "cand_harm_sin_7" for r in passed)
        assert all(r.pos == "wan" for r in results)
        # 第十五轮：过门者必须带 5-fold 确认层的 SE 记录（证据完整性）
        assert all(r.oos_lift_se_pp >= 0.0 for r in passed)
        assert any("全族" in r.note for r in passed), "过门者应经历全族 FDR 校正"


class TestFullFamilyFdr:
    """第十五轮：FDR 族宽从"仅置换过门者"扩大到全部有效评估。

    上轮 4 个过门候选靠 m=4 窄族假象存活（全族 Bonferroni 视角无一存活，
    报告 7.16）。这里锁定：大族宽必须拦截小 perm_p 的过门者。
    """

    def test_large_family_intercepts_small_perm_p(self):
        # m=200 全族：perm_p=0.005 的过门者 q=0.005×200/1=1.0 → 必拦
        results = [CandidateResult(name="hi", transform_type="auto", perm_p=0.005, passed=True)]
        results += [
            CandidateResult(name=f"n{i}", transform_type="auto", perm_p=1.0, passed=False)
            for i in range(199)
        ]
        out = fdr_bh_correct(results)
        hi = next(r for r in out if r.name == "hi")
        assert hi.passed is False
        assert hi.fdr_q == 1.0
        assert "全族" in hi.note

    def test_perm_p_zero_survives_any_family(self):
        # perm_p=0（0/n_perm 次超越）在任何族宽下 q=0 → 存活（真信号语义）
        results = [
            CandidateResult(name="z1", transform_type="auto", perm_p=0.0, passed=True),
            CandidateResult(name="z2", transform_type="auto", perm_p=0.0, passed=True),
        ]
        results += [
            CandidateResult(name=f"n{i}", transform_type="auto", perm_p=1.0, passed=False)
            for i in range(400)
        ]
        out = fdr_bh_correct(results)
        z = [r for r in out if r.name in ("z1", "z2")]
        assert all(r.passed for r in z)
        assert all(r.fdr_q == 0.0 for r in z)

    def test_no_passer_early_return_unchanged(self):
        # 无过门者 → 早退不写任何字段（与既有 T-07 行为一致）
        results = [CandidateResult(name="x", transform_type="auto", perm_p=0.5, passed=False)]
        out = fdr_bh_correct(results)
        assert out == results
        assert out[0].fdr_q == 1.0

    def test_passed_and_failed_are_not_flipped_upward(self):
        # 全族 BH 只能把 passed=True 翻转为 False，绝不把未过门者翻转为 True
        results = [CandidateResult(name="a", transform_type="auto", perm_p=0.04, passed=True),
                   CandidateResult(name="b", transform_type="auto", perm_p=1.0, passed=False)]
        out = fdr_bh_correct(results)
        by_name = {r.name: r for r in out}
        assert by_name["b"].passed is False  # perm_p=1.0 永远不被提权
