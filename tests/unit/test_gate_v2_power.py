"""gate_v2.power：MDE / 功效 / 所需样本量的一致性。"""

from __future__ import annotations

import math

import pytest

from src.core.evaluation.gate_v2 import power as pw

SIGMA = 0.2185


def test_mde_matches_hand_computed_value():
    # (z_0.95 + z_0.80)·σ/√n = (1.6449+0.8416)*0.2185/25 ≈ 0.02172
    got = pw.mde_fixed(625, SIGMA)
    assert abs(got - (1.6448536269514722 + 0.8416212335729143) * SIGMA / 25.0) < 1e-9
    assert 0.021 < got < 0.023


def test_mde_shrinks_as_sqrt_n():
    a, b = pw.mde_fixed(625, SIGMA), pw.mde_fixed(10000, SIGMA)
    assert abs(a / b - 4.0) < 1e-9


def test_power_fixed_matches_monte_carlo():
    """固定样本单侧 t 检验功效与蒙特卡洛一致（校对非中心参数符号）。"""
    import numpy as np

    rng = np.random.default_rng(20261225)
    n, effect, sims = 625, 0.005, 3000
    deltas = rng.normal(-effect, SIGMA, size=(sims, n))
    mean = deltas.mean(axis=1)
    se = deltas.std(axis=1, ddof=1) / math.sqrt(n)
    t = mean / se
    mc = float((t <= -1.6448536269514722).mean())
    analytic = pw.power_fixed(n, effect, SIGMA, 0.05)
    assert abs(mc - analytic) < 0.03, (mc, analytic)


def test_n_required_fixed_inverts_mde():
    n = pw.n_required_fixed(0.01, SIGMA)
    assert pw.mde_fixed(n, SIGMA) <= 0.01
    assert pw.mde_fixed(n - 1, SIGMA) > 0.01


def test_eprocess_required_n_reaches_target_power():
    effect = 0.005
    n = pw.n_required_eprocess(effect, SIGMA, alpha=0.05, power=0.8)
    p = pw.power_eprocess(n, effect, SIGMA, alpha=0.05)
    assert 0.78 <= p <= 0.85, p
    assert pw.power_eprocess(n - 1, effect, SIGMA, alpha=0.05) < 0.80


def test_eprocess_is_more_sample_efficient_than_fixed_n():
    effect = 0.005
    n_fix = pw.n_required_fixed(effect, SIGMA, alpha=0.05, power=0.8)
    n_seq = pw.n_required_eprocess(effect, SIGMA, alpha=0.05, power=0.8)
    assert n_seq < n_fix / 3.0, (n_fix, n_seq)


@pytest.mark.parametrize("effect", [0.002, 0.005, 0.01, 0.02, 0.05])
def test_power_monotone_in_effect_and_n(effect):
    assert pw.power_eprocess(5000, effect, SIGMA) <= pw.power_eprocess(5000, effect * 1.5, SIGMA)
    assert pw.power_eprocess(1000, effect, SIGMA) <= pw.power_eprocess(4000, effect, SIGMA)


def test_degenerate_inputs_are_handled():
    assert pw.mde_fixed(0, SIGMA) == math.inf
    assert pw.n_required_fixed(0.0, SIGMA) >= 10**12
    assert pw.power_eprocess(0, 0.01, SIGMA) == 0.0
    assert pw.n_required_eprocess(-1.0, SIGMA) >= 10**12


def test_effect_from_kl_calibration_points():
    # 单个数字概率 +50%（0.15 vs 其余 0.0944）→ KL ≈ 0.0122 nats
    assert abs(pw.effect_from_kl("digit_boost", 0.5) - 0.01217) < 5e-4
    # 平均分布的对数倾斜参数 0.2 → 约 0.01 nats 量级
    assert 0.005 < pw.effect_from_kl("logit_tilt", 0.2) < 0.02
    with pytest.raises(ValueError):
        pw.effect_from_kl("unknown", 1.0)


def test_sigma_from_moments_matches_sequence():
    vals = [-0.2, 0.1, 0.05, -0.3, 0.2]
    s1 = pw.sigma_from_deltas(vals)
    s2 = pw.sigma_from_moments(len(vals), sum(vals), sum(v * v for v in vals))
    assert abs(s1 - s2) < 1e-12


def test_required_n_table_shape():
    rows = pw.required_n_table([0.005, 0.02], SIGMA)
    assert len(rows) == 2
    assert rows[0]["n_fixed_alpha05"] > rows[1]["n_fixed_alpha05"]
    assert rows[0]["speedup_vs_fixed"] > 1.0
