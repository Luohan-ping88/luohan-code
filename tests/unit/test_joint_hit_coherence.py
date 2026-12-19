"""联合覆盖相干性理论（joint_hit_coherence）单元测试。

覆盖：放大律恒等式、三分解可加性、依赖项的正/负对照（有区分力）、
MEJ 指数校正的还原性质与守卫、泊松二项 PMF、RPS 边界、summarize 契约，
以及 ``calibration_matrix.refit_default`` 的接线（只写 meta，不改映射）。
"""

from __future__ import annotations

import json
import random

import numpy as np
import pytest

from src.core.models import joint_hit_coherence as jc
from src.core.models.calibration_matrix import (
    POSITIONS,
    CalibrationMatrix,
    refit_default,
)


def _indep_dataset(n: int = 4000, k: int = 5, p: float = 0.8, seed: int = 11):
    """独立同分布数据：q≡p，命中 ~ Bernoulli(p) 且位置间独立。"""
    rng = np.random.default_rng(seed)
    q = np.full((n, k), p)
    x = (rng.random((n, k)) < p).astype(int)
    return q, x


class TestCoverage:
    def test_top_k_sum_and_clamp(self):
        probs = [0.5, 0.3, 0.2] + [0.0] * 7
        assert jc.coverage_from_probs(probs, top_k=2) == pytest.approx(0.8)
        # 10 维全 0.5 ⇒ top8 和 4.0 必须 clamp 到 1.0
        assert jc.coverage_from_probs([0.5] * 10, top_k=8) == pytest.approx(1.0)

    def test_short_or_invalid_input_returns_zero(self):
        assert jc.coverage_from_probs([0.1] * 5, top_k=8) == 0.0
        assert jc.coverage_from_probs([0.1] * 10, top_k=0) == 0.0


class TestAmplificationLaw:
    def test_equal_positions_matches_k_q_pow_k_minus_1(self):
        """放大律：等偏差、等覆盖时 绝对放大因子 = k·q^(k-1)，相对放大 = k。"""
        q = 0.8
        fac = jc.amplification_factors([q] * 5)
        assert fac["abs"] == pytest.approx(5 * q**4, rel=1e-9)
        assert fac["rel"] == pytest.approx(5.0)

    def test_absolute_gap_scales_with_factor(self):
        """放大律的定量核对：联合偏差 ≈ 单位置偏差 × k·q^(k-1)（一阶近似）。

        精确式是 q^k − p^k；一阶展开 δ·k·q^(k-1)，两者相对差应 <20%。
        """
        n, k = 6000, 5
        rng = np.random.default_rng(3)
        q_true, p_true = 0.82, 0.76
        q = np.full((n, k), q_true)
        x = (rng.random((n, k)) < p_true).astype(int)
        dec = jc.amplification_decomposition(q, x)
        exact = q_true**k - p_true**k
        first_order = (q_true - p_true) * jc.amplification_factors([q_true] * k)["abs"]
        assert dec["marginal_gap"] == pytest.approx(exact, rel=0.05, abs=0.01)
        assert abs(first_order - exact) / exact < 0.20
        assert dec["marginal_gap"] > 0.10  # 6pp 单位置偏差 → >10pp 联合偏差


class TestDecomposition:
    def test_identity_additive(self):
        q, x = _indep_dataset(200)
        dec = jc.amplification_decomposition(q, x)
        assert dec["total_gap"] == pytest.approx(
            dec["marginal_gap"] + dec["dependence_gap"], abs=3e-6
        )
        assert dec["total_gap"] == pytest.approx(dec["joint_q"] - dec["joint_hit"], abs=3e-6)

    def test_independent_control_dependence_gap_near_zero(self):
        """负对照（无依赖）：依赖项必须落回 0，|z|<3。"""
        q, x = _indep_dataset(6000, p=0.8)
        dec = jc.amplification_decomposition(q, x)
        assert abs(dec["dependence_gap"]) < 0.02
        assert abs(dec["dependence_z"]) < 3.0
        assert abs(dec["marginal_gap"]) < 0.01

    def test_perfectly_dependent_hits_produce_large_negative_gap(self):
        """正对照（完全正相关）：依赖项必须显著为负（连乘高估），且 z 远离 0。"""
        n, k, p = 4000, 5, 0.5
        rng = np.random.default_rng(5)
        shared = (rng.random(n) < p).astype(int)
        q = np.full((n, k), p)
        x = np.repeat(shared[:, None], k, axis=1)
        dec = jc.amplification_decomposition(q, x)
        assert dec["dependence_gap"] == pytest.approx(p**k - p, abs=0.02)
        assert dec["dependence_z"] < -3.0

    def test_insufficient_rows_returns_empty(self):
        assert jc.amplification_decomposition(np.full((2, 5), 0.8), np.zeros((2, 5))) == {}


class TestMEJ:
    def test_identity_when_marginal_matches(self):
        s, info = jc.estimate_marginal_exponents(np.full((40, 5), 0.8), np.full((40, 5), 1))
        # p̂=1 ⇒ log(1)=0 ⇒ 退化位置，指数回落到 1
        assert np.allclose(s, 1.0)
        assert info["degenerate"] == [0, 1, 2, 3, 4]

    def test_recovers_realized_marginals(self):
        """MEJ 的还原性质：q̄→s 后联合估计 = Π p̂（无依赖时与实测边际一致）。"""
        n, k = 3000, 5
        rng = np.random.default_rng(9)
        qbar, phat = 0.85, 0.72
        q = np.full((n, k), qbar)
        x = (rng.random((n, k)) < phat).astype(int)
        s, _ = jc.estimate_marginal_exponents(q, x)
        joint = jc.joint_probability_mej(q[0], s)
        assert joint == pytest.approx(phat**k, rel=0.08)

    def test_exponent_formula_and_clip(self):
        n, k = 2000, 5
        rng = np.random.default_rng(13)
        q = np.full((n, k), 0.9)
        x = (rng.random((n, k)) < 0.6).astype(int)  # s=log0.6/log0.9≈4.85 > clip 3.0
        s, info = jc.estimate_marginal_exponents(q, x)
        assert np.allclose(s, 3.0)
        assert info["clipped"]
        s2, _ = jc.estimate_marginal_exponents(q, x, clip=(0.5, 10.0))
        assert s2[0] == pytest.approx(np.log(0.6) / np.log(0.9), rel=0.05)

    def test_zero_hit_rate_clipped_to_upper_bound(self):
        """p̂=0 ⇒ s→+∞，被裁剪到上界 3.0（最强下修），并记入 clipped。"""
        q = np.full((50, 5), 0.8)
        x = np.zeros((50, 5), dtype=int)
        s, info = jc.estimate_marginal_exponents(q, x)
        assert np.allclose(s, 3.0)
        assert sorted(info["clipped"]) == [0, 1, 2, 3, 4]

    def test_saturated_coverage_is_degenerate(self):
        """q̄≥1（覆盖饱和，无信息）⇒ 指数回落 1，不产生伪校正。"""
        q = np.ones((20, 5))
        x = (np.arange(100).reshape(20, 5) % 2).astype(int)
        s, info = jc.estimate_marginal_exponents(q, x)
        assert np.allclose(s, 1.0)
        assert len(info["degenerate"]) == 5

    def test_mej_none_matches_product(self):
        row = np.array([0.9, 0.8, 0.7, 0.6, 0.5])
        assert jc.joint_probability_mej(row) == pytest.approx(float(np.prod(row)))

    def test_length_mismatch_raises(self):
        with pytest.raises(ValueError):
            jc.joint_probability_mej([0.8] * 5, [1.0] * 3)


class TestPoissonBinomial:
    def test_pmf_sums_to_one(self):
        pmf = jc.poisson_binomial_pmf([0.8, 0.75, 0.7, 0.85, 0.8])
        assert pmf.sum() == pytest.approx(1.0)
        assert pmf.size == 6

    def test_equals_binomial_for_equal_p(self):
        from math import comb

        k, p = 5, 0.2
        pmf = jc.poisson_binomial_pmf([p] * k)
        for i in range(k + 1):
            assert pmf[i] == pytest.approx(comb(k, i) * p**i * (1 - p) ** (k - i), rel=1e-9)

    def test_degenerate_extremes(self):
        assert jc.poisson_binomial_pmf([1.0, 1.0]).tolist() == pytest.approx([0, 0, 1])
        assert jc.poisson_binomial_pmf([0.0, 0.0]).tolist() == pytest.approx([1, 0, 0])

    def test_rps_bounds_and_perfect(self):
        pmf = np.array([0.0, 0.0, 1.0])
        assert jc.ranked_probability_score(pmf, 2) == pytest.approx(0.0)
        worst = jc.ranked_probability_score(np.array([1.0, 0.0, 0.0]), 2)
        assert 0.0 < worst <= 1.0
        with pytest.raises(ValueError):
            jc.ranked_probability_score(pmf, 3)


class TestHitDependence:
    def test_independent_noise_scale(self):
        q, x = _indep_dataset(2000, p=0.8)
        dep = jc.hit_dependence(q, x)
        assert dep["max_abs_phi"] < 4 * dep["noise_scale"]

    def test_short_input_returns_empty(self):
        assert jc.hit_dependence(np.full((2, 5), 0.8), np.zeros((2, 5))) == {}


class TestSummarize:
    def test_contract_keys(self):
        q, x = _indep_dataset(120)
        out = jc.summarize(q, x)
        for key in (
            "joint_q", "joint_indep", "joint_hit", "total_gap", "marginal_gap",
            "dependence_gap", "dependence_z", "amp_abs", "amp_rel",
            "mej_exponents", "mej_joint", "k_rps_indep", "k_dist_emp", "k_dist_indep",
            "hit_phi",
        ):
            assert key in out, key
        assert 0.0 <= out["k_rps_indep"] <= 1.0

    def test_independent_control_is_coherent(self):
        q, x = _indep_dataset(6000, p=0.8)
        out = jc.summarize(q, x)
        assert abs(out["marginal_gap"]) < 0.01
        assert abs(out["dependence_gap"]) < 0.02
        assert abs(out["mej_joint"] - out["joint_indep"]) < 0.01

    def test_too_few_periods_returns_empty(self):
        assert jc.summarize(np.full((2, 5), 0.8), np.ones((2, 5))) == {}


def _archive(n_periods: int = 40, seed: int = 7) -> dict:
    rng = random.Random(seed)
    arch = {}
    for i in range(n_periods):
        preds, actual = {}, {}
        for p in POSITIONS:
            d_true = rng.randrange(10)
            fp = [0.09] * 10
            fp[d_true] = 0.13
            preds[p] = {"fused_probs": fp}
            actual[p] = d_true
        arch[str(2026200 + i)] = {
            "period": 2026200 + i,
            "reconciled": True,
            "actual": actual,
            "predictions": preds,
        }
    return arch


class TestCalibrationWiring:
    def test_refit_writes_joint_coherence_without_touching_mapping(self, tmp_path):
        arch_path = tmp_path / "arch.json"
        arch_path.write_text(json.dumps(_archive(40)), encoding="utf-8")
        out = tmp_path / "cal.json"
        res = refit_default(archive_path=arch_path, save_path=out)
        assert res["ok"] is True
        jcd = res["meta"]["joint_coherence"]
        assert jcd["n"] == 40
        assert set(jcd) >= {"marginal_gap", "dependence_gap", "mej_joint", "amp_rel"}
        # diag 键集合保持原样（新增诊断不得污染既有契约）
        assert set(res["meta"]["diag"]) == {
            "n_eval_periods", "ece_top1_cal", "joint_mean_q", "joint_hit", "joint_overconf",
        }
        # 映射未被改变：仍可正常推理
        cm = CalibrationMatrix.load(out)
        assert cm is not None and cm.is_ready()
        assert cm.period_confidence({p: [0.1] * 10 for p in POSITIONS}) is not None
        assert json.loads(out.read_text(encoding="utf-8"))["meta"]["joint_coherence"] == jcd

    def test_below_min_periods_no_joint_coherence(self, tmp_path):
        arch_path = tmp_path / "arch.json"
        arch_path.write_text(json.dumps(_archive(20)), encoding="utf-8")
        res = refit_default(archive_path=arch_path, save_path=tmp_path / "cal.json")
        assert res["ok"] is True
        assert "joint_coherence" not in res["meta"]
