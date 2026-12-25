"""gate_v2.evalue：任意时有效性、多重检验、RME 递推的数值校验。

纪律：全部为纯数值断言，随机部分固定种子；不写 data/ models/ logs/。
"""

from __future__ import annotations

import math

import numpy as np

from src.core.evaluation.gate_v2 import evalue as ev


def test_log_evalue_from_delta_sum_signs():
    # 无信息 ΣΔ=0 → M=1；优于均匀（ΣΔ<0）→ M>1
    assert abs(ev.log_evalue_from_delta_sum(0.0)) < 1e-12
    assert ev.evalue_from_delta_sum(-10.0) > 1.0
    assert ev.evalue_from_delta_sum(+10.0) < 1.0


def test_ville_threshold_and_crossing():
    thr = ev.log_ville_threshold(0.05)
    assert abs(thr - math.log(20.0)) < 1e-12
    assert ev.ville_crossed(thr + 1e-9, 0.05) is True
    assert ev.ville_crossed(thr - 1e-9, 0.05) is False


def test_ville_false_positive_rate_under_null():
    """任意时有效性：H0 下"任何时刻跨门槛"的比例必须 ≤ α（蒙特卡洛）。

    这里用模型 e 值的最坏情形：q 与 y 独立（q 随机），逐期查看是否跨门槛。
    """
    rng = np.random.default_rng(20261225)
    alpha = 0.10
    streams, horizon = 3000, 200
    hits = 0
    for _ in range(streams):
        log_m = 0.0
        crossed = False
        for _t in range(horizon):
            q = rng.dirichlet(np.ones(10))
            y = int(rng.integers(0, 10))
            log_m += math.log(10.0 * q[y])
            if log_m >= ev.log_ville_threshold(alpha):
                crossed = True
                break
        hits += int(crossed)
    rate = hits / streams
    # 二项抽样误差 3σ 上界（α=0.10, 3000 次 → σ≈0.0055）
    assert rate <= alpha + 0.02, f"经验误报率 {rate:.4f} 超出 Ville 界"


def test_fixed_sample_t_test_inflates_error_when_peeking():
    """对照组：固定样本 t 检验在逐期查看下误报率显著大于 α。"""
    rng = np.random.default_rng(7)
    n_sim, horizon = 800, 120
    hits = 0
    for _ in range(n_sim):
        x = rng.normal(0.0, 1.0, size=horizon)
        mean = np.cumsum(x) / np.arange(1, horizon + 1)
        se = np.array([x[:k + 1].std(ddof=1) / math.sqrt(k + 1) for k in range(horizon)])
        with np.errstate(divide="ignore", invalid="ignore"):
            t = mean / se
        hits += int(np.nanmin(t) <= -1.6448536269514722)
    assert hits / n_sim > 0.15, "逐期查看下固定样本检验应当明显膨胀（对照组校准失效）"


def test_clipped_sum_and_betting_mixture_are_monotone():
    deltas = [-0.2] * 100
    total, n = ev.clipped_sum(deltas, 0.5)
    assert n == 100 and abs(total + 20.0) < 1e-9
    lo = ev.log_evalue_betting_mixture(total, n, 0.5)
    hi = ev.log_evalue_betting_mixture(total * 2, n * 2, 0.5)
    assert hi > lo


def test_ebh_reject_controls_obvious_cases():
    # 一个极大 e 值 + 若干 1.0 → 只拒绝第一个（m/(α·1) = 4/0.05 = 80）
    assert ev.ebh_reject([100.0, 1.0, 1.0, 1.0], 0.05) == [True, False, False, False]
    # 全 1.0 → 不拒绝
    assert ev.ebh_reject([1.0] * 5, 0.05) == [False] * 5


def test_stream_alpha_sums_to_alpha_over_hypotheses():
    alpha = 0.05
    m = 10
    total = sum(ev.stream_alpha(t, m, alpha) for t in range(1, 200000))
    # 每个假设分到的是 α/m；整条流上全部 m 个假设合计 ≤ α
    assert abs(total - alpha / m) < 1e-4
    assert m * total <= alpha + 1e-6
    assert ev.stream_alpha(1, 10, alpha) > ev.stream_alpha(2, 10, alpha)


def test_rme_recurrence_matches_definition():
    """命题 R1：M_t = L_t(M_{t-1} + π_t) 与逐分量求和的定义式一致。"""
    rng = np.random.default_rng(11)
    logs = [float(rng.normal(0.02, 0.3)) for _ in range(60)]
    log_m = -math.inf
    for t, ll in enumerate(logs, start=1):
        log_m = ev.log_rme_update(log_m, ll, t)
    # 定义式：Σ_s π_s · ∏_{u=s..T} L_u（对数域 logsumexp）
    comps = []
    for s in range(1, len(logs) + 1):
        comps.append(ev.restart_prior_log(s) + sum(logs[s - 1:]))
    arr = np.array(comps)
    m = float(arr.max())
    expected = m + math.log(float(np.exp(arr - m).sum()))
    assert abs(log_m - expected) < 1e-10


def test_rme_prior_normalizes_and_augmented_starts_at_one():
    tail = sum(math.exp(ev.restart_prior_log(t)) for t in range(1, 200001))
    assert abs(tail - (1.0 - 1.0 / 200001.0)) < 1e-9
    # M_0 = 0 ⇒ M̃_0 = 1/(0+1) = 1
    assert abs(ev.log_rme_augmented(-math.inf, 0) - 0.0) < 1e-12


def test_bar_evalue_is_null_calibrated():
    """H0 边界（E[Δ]=θ0）下，"效应弱于 θ0"的 e 值不应系统性跨门槛。"""
    rng = np.random.default_rng(99)
    n, theta0, sigma, alpha = 500, 0.0, 0.2185, 0.01
    hits = 0
    for _ in range(2000):
        d = rng.normal(theta0, sigma, size=n)
        log_e = ev.log_evalue_mu_at_most(theta0, float(d.sum()), n, sigma)
        hits += int(log_e >= ev.log_ville_threshold(alpha))
    assert hits / 2000 <= alpha + 0.02


def test_harm_detection_needs_positive_sum():
    assert ev.harm_detected(-50.0, 0.05) is False
    assert ev.harm_detected(50.0, 0.05) is True
