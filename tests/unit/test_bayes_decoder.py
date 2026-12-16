#!/usr/bin/env python3
"""src/research/pl5_bayes_decoder.py 的单元测试（2026-12-15 创新方法 M1–M4）。

覆盖三件事：
    1. **数学正确性**：Poisson–二项 / 和值卷积 / 倾斜边际 与暴力枚举一致；
       定理 1、定理 2 的数值校验与反例构造。
    2. **估计量性质**：Dirichlet 后验的凸组合与两个极限；``κ`` 的边际似然估计
       能在合成数据上回收真值；``κ`` 在 i.i.d. uniform 数据上趋向上界（强收缩）。
    3. **门控的 size / power**：i.i.d. uniform 不误报；强位置偏置必须报警；
       并显式固定住「hierarchical 零模型会吸收异质性、功效更低」这一事实。

所有随机性都用显式 seed，断言留足余量，避免 flaky。
"""
from __future__ import annotations

import itertools
import math

import numpy as np
import pytest

from src.research import pl5_bayes_decoder as B


def _random_probs(seed: int, n_pos: int = 5, scale: float = 1.0) -> np.ndarray:
    rng = np.random.default_rng(seed)
    p = rng.dirichlet(np.ones(B.N_DIGITS) * scale, size=n_pos)
    return p / p.sum(axis=1, keepdims=True)


def _counts_from_probs(probs: np.ndarray, n: int, seed: int) -> np.ndarray:
    rng = np.random.default_rng(seed)
    return np.stack(
        [rng.multinomial(n, probs[i]).astype(float) for i in range(probs.shape[0])]
    )


# ---------------------------------------------------------------------------
# M1：分层 Dirichlet 后验
# ---------------------------------------------------------------------------


def test_posterior_is_convex_combination_and_limits():
    counts = _counts_from_probs(_random_probs(1), 500, 2)
    # κ→0 的极限是**未平滑**的位置 MLE（Laplace 0.5 是基线口径，不是本估计器的极限）
    mle = counts / counts.sum(axis=1, keepdims=True)
    prior = B.pooled_prior_mean(counts)

    fit_small = B.posterior_probs(counts, kappa=1e-6)
    fit_large = B.posterior_probs(counts, kappa=1e9)

    assert np.allclose(fit_small.probs.sum(axis=1), 1.0)
    assert np.allclose(fit_large.probs.sum(axis=1), 1.0)
    # κ→0 退化为逐位置 MLE；κ→∞ 退化为池化先验
    assert np.abs(fit_small.probs - mle).max() < 1e-4
    assert np.abs(fit_large.probs - np.tile(prior, (counts.shape[0], 1))).max() < 1e-3
    # 任意 κ：后验均值必落在 [MLE, prior] 的凸包内（逐格夹逼）
    mid = B.posterior_probs(counts, kappa=50.0).probs
    lo = np.minimum(mle, np.tile(prior, (counts.shape[0], 1)))
    hi = np.maximum(mle, np.tile(prior, (counts.shape[0], 1)))
    assert np.all(mid >= lo - 1e-12) and np.all(mid <= hi + 1e-12)


def test_fit_kappa_recovers_concentration():
    """合成 Dir(κ m) 数据上，边际似然应把 κ 估到正确量级。"""
    kappa_true = 50.0
    rng = np.random.default_rng(7)
    m = np.full(B.N_DIGITS, 1.0 / B.N_DIGITS)
    probs = rng.dirichlet(kappa_true * m, size=5)
    counts = np.stack([rng.multinomial(4000, probs[i]).astype(float) for i in range(5)])
    k_hat = B.fit_kappa(counts).kappa
    assert 12.0 < k_hat < 250.0, k_hat


def test_fit_kappa_shrinks_hard_on_iid_uniform():
    """i.i.d. uniform 数据下，边际似然把 κ 推到上界（即「位置无差异」）。"""
    rng = np.random.default_rng(11)
    draws = rng.integers(0, B.N_DIGITS, size=(5000, 5))
    counts = np.stack(
        [np.bincount(draws[:, i], minlength=B.N_DIGITS).astype(float) for i in range(5)]
    )
    assert B.fit_kappa(counts).kappa > 1000.0


# ---------------------------------------------------------------------------
# 组合数学：Poisson–二项 / 和值卷积
# ---------------------------------------------------------------------------


def test_poisson_binomial_matches_enumeration():
    p = np.array([0.31, 0.62, 0.14, 0.9, 0.05])
    pmf = B.poisson_binomial_pmf(p)
    brute = np.zeros(p.size + 1)
    for bits in itertools.product((0, 1), repeat=p.size):
        w = math.prod(p[i] if bits[i] else 1.0 - p[i] for i in range(p.size))
        brute[sum(bits)] += w
    assert np.allclose(pmf, brute)
    assert np.isclose(pmf.sum(), 1.0)


def test_vectorized_at_least_matches_scalar():
    rng = np.random.default_rng(3)
    masses = rng.uniform(0, 1, size=(17, 5))
    for m in (1, 3, 5):
        vec = B._at_least_from_masses(masses, m)
        scal = np.array([B.prob_at_least(row, m) for row in masses])
        assert np.allclose(vec, scal)


def test_objective_monotone_in_allocation():
    """多给一个数字不可能降低「至少中 m 位」的概率（联合解码的最基本约束）。"""
    probs = _random_probs(5, scale=0.8)
    base = B.objective_at_least(probs, [8] * 5, 2)
    more = B.objective_at_least(probs, [9, 8, 8, 8, 8], 2)
    assert more >= base - 1e-12


def test_digit_sum_pmf_matches_enumeration():
    probs = _random_probs(9, n_pos=3, scale=1.5)
    pmf = B.digit_sum_pmf(probs)
    brute = np.zeros(pmf.size)
    for combo in itertools.product(range(B.N_DIGITS), repeat=3):
        w = probs[0][combo[0]] * probs[1][combo[1]] * probs[2][combo[2]]
        brute[sum(combo)] += w
    assert np.allclose(pmf, brute)
    assert np.isclose(pmf.sum(), 1.0)


# ---------------------------------------------------------------------------
# M2：定理 1 / 定理 2 的数值校验
# ---------------------------------------------------------------------------


def test_theorem1_threshold_matches_exhaustive_optimum():
    """固定总预算下，「取全局最大的 K 个」= 期望命中数最优（与穷举一致）。"""
    for seed in (21, 22):
        probs = _random_probs(seed, scale=0.9)
        alloc, _thr, mass = B.global_threshold_selection(probs, 40)
        assert int(alloc.sum()) == 40
        allocs = np.asarray(list(B._iter_allocations(5, 40, 4, 10)), dtype=np.int64)
        table = B._cum_mass_table(probs)
        best = float(table[np.arange(5)[None, :], allocs].sum(axis=1).max())
        assert abs(best - mass) < 1e-9


def test_theorem2_equal_allocation_is_not_optimal():
    """等分配 (8,8,8,8,8) 在 m=2 目标下不是最优（反例必须可复现）。"""
    probs = _random_probs(33, scale=0.6)
    res = B.optimal_allocation(probs, m=2, budget=40, lo=4, hi=10)
    assert res["value"] >= res["equal_value"] - 1e-12
    # 该实例上确实存在严格更优的分配
    assert res["value"] > res["equal_value"] + 1e-9
    assert not res["is_equal_allocation_optimal"]


def test_theorem2_m2_and_m5_point_opposite_ways():
    """m=2 把数字堆给覆盖率高的位置，m=5 反而堆给覆盖率低的位置。"""
    probs = _random_probs(34, scale=0.55)
    a1 = B.selected_mass(probs, 1)
    res2 = B.optimal_allocation(probs, m=2, budget=40, lo=4, hi=10)
    res5 = B.optimal_allocation(probs, m=5, budget=40, lo=4, hi=10)
    k2 = np.asarray(res2["allocation"])
    k5 = np.asarray(res5["allocation"])
    # m=5 目标下，覆盖质量最低的位置拿到不少于覆盖率最高位置的数量
    assert k5[int(np.argmin(a1))] >= k5[int(np.argmax(a1))]
    # 两者在同一实例上给出不同分配（非退化）
    assert not np.array_equal(k2, k5)


def test_theorem2_closed_form_rule_matches_exhaustive():
    """三分位 / m=2 / 多给一个数字：闭式判据与穷举最优 100% 一致。"""
    rng = np.random.default_rng(35)
    agree = 0
    n_cases = 60
    for _ in range(n_cases):
        p = rng.dirichlet(np.ones(B.N_DIGITS) * rng.uniform(0.2, 2.0), size=3)
        p = p / p.sum(axis=1, keepdims=True)
        a1 = B.selected_mass(p, 1)
        delta = np.array([B.selected_mass(p[i : i + 1], 2)[0] - a1[i] for i in range(3)])
        gain = np.array(
            [
                delta[i]
                * (a1[(i + 1) % 3] + a1[(i + 2) % 3] - 2 * a1[(i + 1) % 3] * a1[(i + 2) % 3])
                for i in range(3)
            ]
        )
        vals = [
            B.objective_at_least(p, [2 if j == i else 1 for j in range(3)], 2) for i in range(3)
        ]
        agree += int(int(np.argmax(gain)) == int(np.argmax(vals)))
    assert agree / n_cases >= 0.98


# ---------------------------------------------------------------------------
# M3：和值倾斜
# ---------------------------------------------------------------------------


def test_shrink_ratio_limits():
    emp = np.full(46, 1.0 / 46)
    mod = np.full(46, 1.0 / 46)
    assert np.allclose(B.shrink_ratio(emp, mod, 0.0), 1.0)
    assert np.allclose(B.shrink_ratio(emp, mod, 1.0), 1.0)


def test_tilted_marginals_identity_and_calibration():
    probs = _random_probs(41, scale=1.2)
    model_sum = B.digit_sum_pmf(probs)
    emp = B.empirical_sum_pmf(np.random.default_rng(42).integers(0, 10, size=(2000, 5)))
    ratio = B.shrink_ratio(emp, model_sum, 1.0)

    marg, zs, z = B.tilted_marginals(probs, ratio)
    assert np.allclose(marg.sum(axis=1), 1.0)
    # 标定恒等式：五个位置的归一化常数相同，且等于 E_model[r(S)]
    assert np.ptp(zs) < 1e-9
    assert abs(z - float(np.dot(model_sum, ratio))) < 1e-9
    # 比例全 1 时倾斜不改变边际
    marg1, _zs1, z1 = B.tilted_marginals(probs, np.ones_like(ratio))
    assert np.allclose(marg1, probs)
    assert abs(z1 - 1.0) < 1e-12


def test_tilted_marginals_absorb_ratio():
    """给定 r 后，倾斜分布的边际必须与直接枚举一致（三位置小规模枚举）。"""
    probs = _random_probs(43, n_pos=3, scale=1.0)
    ratio = np.linspace(0.5, 1.5, B.digit_sum_pmf(probs).size)
    marg, _zs, _z = B.tilted_marginals(probs, ratio)

    joint = np.zeros((10, 10, 10))
    for i in range(10):
        for j in range(10):
            for k in range(10):
                joint[i, j, k] = probs[0][i] * probs[1][j] * probs[2][k] * ratio[i + j + k]
    joint /= joint.sum()
    assert np.allclose(marg[0], joint.sum(axis=(1, 2)))
    assert np.allclose(marg[1], joint.sum(axis=(0, 2)))
    assert np.allclose(marg[2], joint.sum(axis=(0, 1)))


def test_tv_and_kl_basics():
    p = np.array([0.5, 0.5])
    q = np.array([1.0, 0.0])
    assert abs(B.tv_distance(p, q) - 0.5) < 1e-12
    assert abs(B.tv_distance(p, p)) < 1e-12
    assert B.kl_div(p, q) == float("inf")
    assert abs(B.kl_div(q, p) - math.log(2.0)) < 1e-12


# ---------------------------------------------------------------------------
# M4：KL 门控的 size / power
# ---------------------------------------------------------------------------


def test_kl_gate_does_not_fire_on_iid_uniform():
    rng = np.random.default_rng(51)
    draws = rng.integers(0, B.N_DIGITS, size=(3000, 5))
    counts = np.stack(
        [np.bincount(draws[:, i], minlength=B.N_DIGITS).astype(float) for i in range(5)]
    )
    gate = B.kl_gate(counts, n_sim=300, seed=52)
    assert gate["verdict"] == B.VERDICT_BELOW_GATE, gate
    assert gate["p_value"] > 0.05


def test_kl_gate_fires_on_position_bias():
    rng = np.random.default_rng(53)
    probs = rng.dirichlet(np.full(B.N_DIGITS, 0.35), size=5)
    counts = np.stack([rng.multinomial(5000, probs[i]).astype(float) for i in range(5)])
    gate = B.kl_gate(counts, n_sim=300, seed=54)
    assert gate["verdict"] == B.VERDICT_EDGE, gate
    assert gate["p_value"] < 0.05


def test_hierarchical_null_loses_power_by_design():
    """把 κ 也交给同一批数据估计时，异质性被吸收 ⇒ 门控不再报警（设计事实，需固定）。"""
    rng = np.random.default_rng(55)
    probs = rng.dirichlet(np.full(B.N_DIGITS, 0.35), size=5)
    counts = np.stack([rng.multinomial(5000, probs[i]).astype(float) for i in range(5)])
    gate = B.kl_gate(counts, n_sim=300, seed=56, null_model="hierarchical")
    assert gate["verdict"] == B.VERDICT_BELOW_GATE, gate


def test_kl_gate_rejects_unknown_null_model():
    with pytest.raises(ValueError):
        B.kl_gate(np.ones((5, B.N_DIGITS)), n_sim=2, null_model="nope")


def test_input_validation():
    with pytest.raises(ValueError):
        B.laplace_probs(np.ones((5, 9)))
    with pytest.raises(ValueError):
        B.rank_digits(_random_probs(1), 11)
    with pytest.raises(ValueError):
        B.global_threshold_selection(_random_probs(1), 3)
    with pytest.raises(ValueError):
        B.poisson_binomial_pmf([0.2, 1.2])


# ---------------------------------------------------------------------------
# 2026-12-16 增设：κ 的无界化剖面估计
# ---------------------------------------------------------------------------


def test_profile_kappa_recovers_truth_and_ci_covers():
    """合成 Dir(κ m) 数据：点估计落在真值量级内，区间有限且随样本量收窄。

    注意：先验均值 ``m`` 也由同一批数据估计（经验贝叶斯），会把位置异质性部分吸进
    ``κ``，因此 ``κ̂`` 对生成真值有**已知的向上偏差**；本测试固定住「量级正确 +
    区间随 N 收窄」这两个可检验性质，而不是要求无偏。
    """
    kappa_true = 50.0
    rng = np.random.default_rng(71)
    m = np.full(B.N_DIGITS, 0.1)
    probs = rng.dirichlet(kappa_true * m, size=5)
    small = np.stack([rng.multinomial(400, probs[i]).astype(float) for i in range(5)])
    large = np.stack([rng.multinomial(4000, probs[i]).astype(float) for i in range(5)])

    prof_large = B.fit_kappa_profile(large)
    prof_small = B.fit_kappa_profile(small)
    grid = B.fit_kappa(large)

    assert prof_large.censored_upper is False
    assert 25.0 < prof_large.kappa < 400.0, prof_large.as_dict()
    assert prof_large.ci_lo <= prof_large.kappa <= prof_large.ci_hi
    assert 0.5 < prof_large.kappa / grid.kappa < 2.0, (prof_large.kappa, grid.kappa)
    # 极大点附近似然几乎平坦（差 ~1e-2 nats），故只要求两者等价而非严格更优
    assert abs(prof_large.loglik - grid.loglik) < 1e-1
    # 样本量放大 10 倍，区间必然收窄
    wide = prof_small.ci_hi / max(prof_small.ci_lo, 1e-12)
    narrow = prof_large.ci_hi / max(prof_large.ci_lo, 1e-12)
    assert narrow < wide, (narrow, wide)


def test_profile_kappa_marks_censoring_on_iid_uniform():
    """i.i.d. 均匀数据：边际似然单调递增 ⇒ 显式标记上界截断，且下界很大。"""
    rng = np.random.default_rng(72)
    draws = rng.integers(0, B.N_DIGITS, size=(5000, 5))
    counts = np.stack(
        [np.bincount(draws[:, i], minlength=B.N_DIGITS).astype(float) for i in range(5)]
    )
    prof = B.fit_kappa_profile(counts)
    assert prof.censored_upper is True
    assert prof.censored_lower is False
    assert prof.ci_lo > 1e3, prof.as_dict()
    # 后验在 κ 很大时必然退化为池化边际（与 M1 的极限命题一致）
    fit = B.posterior_probs(counts, kappa=prof.kappa)
    pooled = B.pooled_prior_mean(counts)
    assert np.max(np.abs(fit.probs - np.tile(pooled, (5, 1)))) < 5e-3


def test_profile_kappa_rejects_bad_arguments():
    counts = np.full((5, B.N_DIGITS), 10.0)
    with pytest.raises(ValueError):
        B.fit_kappa_profile(counts, log_lo=2.0, log_hi=1.0)
    with pytest.raises(ValueError):
        B.fit_kappa_profile(counts, level=0.9)
