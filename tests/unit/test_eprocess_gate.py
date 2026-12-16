#!/usr/bin/env python3
"""``src/research/pl5_eprocess_gate.py`` 的单元测试（2026-12-16 创新方法 E1/E2）。

覆盖四类断言：
    1. **数值正确性**：``lgamma_vec`` 与 ``math.lgamma`` 一致；增量接口与批量接口逐位一致；
       Dirichlet 贝叶斯因子的闭式解与「对先验做蒙特卡洛积分」一致。
    2. **鞅性（Ville 有效性的前提）**：零假设下 ``E[M_1] = 1``、``E[BF_t] = 1``。
    3. **任意时刻有效性**：连续监控 300 期，E1/E2 误报率 ≤ 名义 α；
       而固定样本量 G 检验在「每期都看」时误报率显著超过 α（反例）。
    4. **功效与陷阱**：方向已知时 E1 的检出中位数 ≤ 理论上界；方向未知时 E2 仍能检出；
       用后验期数据估 q（in-sample）会破坏鞅性、误报率膨胀。

所有随机性都用显式 seed，断言留足蒙特卡洛余量（避免 flaky）。
"""

from __future__ import annotations

import math

import numpy as np
import pytest

from src.research import pl5_eprocess_gate as E

# ---------------------------------------------------------------------------
# 1. 数值正确性
# ---------------------------------------------------------------------------


def test_lgamma_vec_matches_math_lgamma():
    xs = np.array([0.05, 0.1, 0.5, 1.0, 2.7, 55.0, 1e3, 12345.0])
    got = E.lgamma_vec(xs)
    want = np.array([math.lgamma(float(x)) for x in xs])
    assert np.max(np.abs(got - want)) < 1e-9
    with pytest.raises(ValueError):
        E.lgamma_vec(np.array([0.0, 1.0]))


def test_incremental_matches_batch_mixture():
    counts = np.array([[30, 20, 10, 10, 10, 10, 5, 3, 1, 1]] * 5, dtype=float)
    alts = E.mixture_alternatives_from_counts(counts)
    draws = np.array(
        [[0, 1, 2, 3, 4], [5, 6, 7, 8, 9], [0, 0, 1, 1, 2], [9, 8, 7, 6, 5]]
    )
    batch = E.mixture_path_e_values(alts, draws)

    ep = E.MixtureEProcess(alternatives=alts, weights=np.full(alts.shape[0], 1 / alts.shape[0]))
    inc = [ep.update(row) for row in draws]
    assert np.allclose(np.asarray(inc), batch, rtol=1e-10)
    assert ep.t == len(draws)
    assert ep.verdict in (E.VERDICT_EDGE, E.VERDICT_BELOW_GATE)


def test_dirichlet_bf_closed_form_matches_prior_monte_carlo():
    """闭式 ``∫ Π p^{n} Dir(p; κm) dp`` 与对先验的蒙特卡洛积分一致。"""
    kappa = 2.0
    counts = np.array([[3, 1, 0, 0, 0, 0, 0, 0, 0, 0]], dtype=float)
    closed = math.exp(E.dirichlet_log_bf(counts, kappa=kappa)) / 10.0 ** counts.sum()
    rng = np.random.default_rng(2026)
    samples = rng.dirichlet(np.full(E.N_DIGITS, kappa / E.N_DIGITS), size=400_000)
    kern = np.prod(samples ** counts[0][None, :], axis=1)
    mc = float(kern.mean())
    assert closed == pytest.approx(mc, rel=0.05)


def test_dirichlet_bf_path_first_step_equals_scalar():
    draws = np.array([[1, 2, 3, 4, 5], [6, 7, 8, 9, 0]])
    path = E.dirichlet_log_bf_path(draws, kappas=(1.0, 10.0, 100.0))
    onehot = np.zeros((5, E.N_DIGITS))
    onehot[np.arange(5), draws[0]] = 1.0
    single = np.log(
        np.mean([math.exp(E.dirichlet_log_bf(onehot, kappa=k)) for k in (1.0, 10.0, 100.0)])
    )
    assert path[0] == pytest.approx(single, rel=1e-10)


# ---------------------------------------------------------------------------
# 2. 鞅性
# ---------------------------------------------------------------------------


def test_mixture_martingale_has_unit_mean_under_null():
    """``E_{H0}[M_1] = 1``：这是 Ville 不等式的全部前提。"""
    rng = np.random.default_rng(11)
    # 预烧窗刻意取非均匀（否则候选全等于均匀，M_t ≡ 1，检验不到东西）
    base = rng.dirichlet(np.ones(E.N_DIGITS), size=5)
    burn = np.stack([rng.multinomial(500, base[i]) for i in range(5)]).astype(float)
    alts = E.mixture_alternatives_from_counts(burn)
    w = np.full(alts.shape[0], 1.0 / alts.shape[0])

    draws = rng.integers(0, E.N_DIGITS, size=(20000, 5))
    log_q = np.log(alts * E.N_DIGITS)  # (K,P,10)
    k_idx = np.arange(alts.shape[0])[:, None, None]
    p_idx = np.arange(5)[None, :, None]
    inc = log_q[k_idx, p_idx, draws.T[None, :, :]].sum(axis=1)  # (K,N)
    m1 = np.exp(np.log(w)[:, None] + inc).sum(axis=0)  # (N,)
    assert float(m1.mean()) == pytest.approx(1.0, abs=0.05)
    assert float(np.mean(m1 > 100)) < 0.01


def test_dirichlet_bf_has_unit_mean_after_one_observation():
    """一期观测后 ``E_{x~u}[BF_1] = 1``（对任何固定 κ 与均匀先验）。"""
    for kappa in (1.0, 10.0, 100.0):
        vals = []
        for d in range(E.N_DIGITS):
            onehot = np.zeros((5, E.N_DIGITS))
            onehot[:, d] = 1.0  # 五个位置同时取数字 d（概率 10·(1/10)^5）
            vals.append(math.exp(E.dirichlet_log_bf(onehot, kappa=kappa)))
        assert float(np.mean(vals)) == pytest.approx(1.0, rel=1e-9)


# ---------------------------------------------------------------------------
# 3. 任意时刻有效 vs 窥视膨胀
# ---------------------------------------------------------------------------


def test_e_process_fpr_below_nominal():
    """连续监控 300 期，E1/E2 误报率必须 ≤ α（蒙特卡洛误差已留余量）。"""
    res = E.simulate_null_fpr(alpha=0.05, n_periods=300, trials=400, seed=20261216, burn_in=600)
    assert res["e1_fpr"] <= 0.05 + 0.02
    assert res["e2_fpr"] <= 0.05 + 0.02


def test_fixed_n_gate_single_look_is_calibrated_but_peeking_inflates():
    """单次看接近 5%，每期都看远超 5% —— 反例的量化。"""
    rng = np.random.default_rng(7)
    crit = E.chi2_quantile(E.N_DIGITS * 5, 0.05)
    hits = 0
    trials = 400
    for _ in range(trials):
        y = rng.integers(0, E.N_DIGITS, size=(400, 5))
        cum = np.cumsum(np.eye(E.N_DIGITS)[y], axis=0)[-1]  # 只看最后一眼
        n_i = cum.sum(axis=1)
        mle = cum / n_i[:, None]
        kl = np.sum(np.where(mle > 0, mle * np.log(np.maximum(mle, 1e-12) * E.N_DIGITS), 0.0), axis=1)
        hits += int(2.0 * float(np.sum(n_i * kl)) > crit)
    single_fpr = hits / trials
    peeking = E.fixed_n_gate_fpr(n_periods=1600, alpha=0.05, trials=400, seed=7)
    assert 0.02 <= single_fpr <= 0.09, single_fpr
    assert peeking["fpr"] > 0.15


def test_chi2_quantile_reasonable():
    # Wilson–Hilferty 在 0.05 尾上几乎精确；0.01 尾偏保守约 2%（df=45 真值≈71.3）
    assert E.chi2_quantile(45, 0.05) == pytest.approx(61.66, abs=0.3)
    assert 68.0 < E.chi2_quantile(45, 0.01) < 73.0
    with pytest.raises(ValueError):
        E.chi2_quantile(45, 0.5)


# ---------------------------------------------------------------------------
# 4. 功效、上界与陷阱
# ---------------------------------------------------------------------------


def _biased(strength: float = 0.25) -> np.ndarray:
    p = np.full(E.N_DIGITS, (1.0 - strength) / (E.N_DIGITS - 1))
    p[0] = strength
    return p


def test_growth_rate_identity_and_penalty():
    p = _biased(0.3)
    assert E.growth_rate(p, p) == pytest.approx(
        float(np.sum(p * np.log(p * E.N_DIGITS))), rel=1e-9
    )
    uniform_q = np.full(E.N_DIGITS, 0.1)
    assert E.growth_rate(p, uniform_q) == pytest.approx(0.0, abs=1e-12)
    mixed_q = 0.5 * p + 0.5 * uniform_q
    rate = E.growth_rate(p, mixed_q)
    assert 0.0 < rate < E.growth_rate(p, p)


def test_detection_delay_bound_brackets_median_crossing():
    p = _biased(0.25)
    probs = np.tile(np.full(E.N_DIGITS, 0.1), (5, 1))
    probs[0] = p
    rng = np.random.default_rng(31)
    thr = E.ville_threshold(0.05)
    crossings = []
    for _ in range(120):
        burn_draws = np.stack(
            [rng.choice(E.N_DIGITS, size=800, p=probs[i]) for i in range(5)], axis=1
        )
        counts = np.stack([np.bincount(burn_draws[:, i], minlength=E.N_DIGITS) for i in range(5)])
        alts = E.mixture_alternatives_from_counts(counts.astype(float))
        post = np.stack([rng.choice(E.N_DIGITS, size=150, p=probs[i]) for i in range(5)], axis=1)
        idx = E.first_crossing(E.mixture_path_e_values(alts, post), thr)
        crossings.append(idx if idx is not None else 10**6)
    median = float(np.median(crossings)) + 1
    bound = E.detection_delay_bound(E.growth_rate(p, p), alpha=0.05, n_alternatives=15)
    assert median <= bound * 1.5, (median, bound)
    assert 20.0 <= median <= 120.0, median


def test_in_sample_q_breaks_martingale():
    """用后验期数据估 q（常见错误）⇒ 误报率远超名义水平。"""
    rng = np.random.default_rng(41)
    thr = E.ville_threshold(0.05)
    hit = 0
    trials = 120
    for _ in range(trials):
        stream = rng.integers(0, E.N_DIGITS, size=(400, 5))
        counts = np.stack([np.bincount(stream[:, i], minlength=E.N_DIGITS) for i in range(5)])
        alts = E.mixture_alternatives_from_counts(counts.astype(float))
        path = E.mixture_path_e_values(alts, stream[200:])
        hit += int(np.any(path >= thr))
    assert hit / trials > 0.2


def test_always_valid_p_value_and_first_crossing():
    e = np.array([1.0, 3.0, 2.0, 40.0, 30.0])
    p = E.always_valid_p_value(e)
    assert np.all(p <= 1.0) and np.all(p > 0.0)
    assert np.all(np.diff(p) <= 1e-12)  # 单调不增
    assert E.first_crossing(e, 20.0) == 3
    assert E.first_crossing(e, 100.0) is None


def test_rejects_degenerate_inputs():
    with pytest.raises(ValueError):
        E.ville_threshold(0.0)
    with pytest.raises(ValueError):
        E.uniform_probs(0)
    with pytest.raises(ValueError):
        E.mixture_alternatives_from_counts(np.ones((5, 9)))
    with pytest.raises(ValueError):
        E.dirichlet_log_bf(np.ones((5, 10)), kappa=0.0)
    alts = E.mixture_alternatives_from_counts(np.full((5, E.N_DIGITS), 10.0))
    with pytest.raises(ValueError):
        E.MixtureEProcess(alternatives=alts, weights=np.array([1.0, 2.0]))
    with pytest.raises(ValueError):
        E.mixture_path_e_values(alts, np.array([[0, 1, 2]]))
    with pytest.raises(ValueError):
        E.mixture_path_e_values(alts, np.array([[0, 1, 2, 3, 10]]))
