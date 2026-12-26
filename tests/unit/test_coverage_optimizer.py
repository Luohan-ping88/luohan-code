"""覆盖优化器：分布精度、下尾 CVaR 与一阶随机占优的契约测试。"""

from __future__ import annotations

import itertools

import numpy as np
import pytest

from src.core.evaluation import coverage_optimizer as co


def _naive_distribution(ks) -> np.ndarray:
    """逐位卷积的朴素参考实现（不复用生产循环，用于锁死恒真分支清理的等价性）。"""
    dist = np.array([1.0] + [0.0] * co.POSITIONS)
    for ki in ks:
        p = ki / co.N_DIGITS
        nxt = np.zeros(co.POSITIONS + 1)
        for j in range(co.POSITIONS + 1):
            if dist[j] == 0:
                continue
            nxt[j] += dist[j] * (1.0 - p)
            if j < co.POSITIONS:
                nxt[j + 1] += dist[j] * p
        dist = nxt
    return dist


class TestHitDistribution:
    def test_matches_naive_reference_for_all_extreme_allocations(self):
        for ks in itertools.product((0, 5, 8, 10), repeat=co.POSITIONS):
            got = co.hit_distribution(ks)
            assert np.allclose(got, _naive_distribution(ks), atol=1e-15), ks
            assert got.sum() == pytest.approx(1.0, abs=1e-12)

    def test_all_tens_is_deterministic_five_hits(self):
        dist = co.hit_distribution([10] * co.POSITIONS)
        assert dist[5] == pytest.approx(1.0)
        assert dist[:5].sum() == pytest.approx(0.0)

    def test_rejects_out_of_range_k(self):
        with pytest.raises(ValueError):
            co.hit_distribution([5, 5, 5, 5])
        with pytest.raises(ValueError):
            co.hit_distribution([5, 5, 5, 5, 11])


class TestLowerCvar:
    def test_alpha_one_equals_expected_hits(self):
        k = [5, 8, 6, 7, 9]
        assert co.lower_cvar(k, 1.0) == pytest.approx(sum(k) / co.N_DIGITS)

    def test_guaranteed_four_hits_allocation(self):
        # [5,10,10,10,10]: H = 4 + Bernoulli(0.5)，最差 5% 尾部仍为 4。
        assert co.lower_cvar([5, 10, 10, 10, 10], 0.05) == pytest.approx(4.0)

    def test_riskier_allocation_has_lower_cvar(self):
        safe = co.lower_cvar([5, 10, 10, 10, 10], 0.05)
        riskier = co.lower_cvar([8] * co.POSITIONS, 0.05)
        assert riskier < safe

    def test_monotone_in_alpha(self):
        k = [8] * co.POSITIONS
        assert co.lower_cvar(k, 0.01) <= co.lower_cvar(k, 0.2) <= co.lower_cvar(k, 1.0)

    def test_rejects_bad_alpha(self):
        for alpha in (0.0, -0.1, 1.01):
            with pytest.raises(ValueError):
                co.lower_cvar([8] * co.POSITIONS, alpha)


class TestDominates:
    def test_guaranteed_allocation_dominates_uniform_eights(self):
        assert co.dominates([5, 10, 10, 10, 10], [8] * co.POSITIONS) is True
        assert co.dominates([8] * co.POSITIONS, [5, 10, 10, 10, 10]) is False

    def test_equal_allocation_is_not_strict_dominance(self):
        assert co.dominates([8] * co.POSITIONS, [8] * co.POSITIONS) is False

    def test_crossing_distributions_dominate_neither_way(self):
        a = [8, 8, 8, 8, 8]
        b = [6, 6, 6, 6, 10]
        assert co.dominates(a, b) is False
        assert co.dominates(b, a) is False

    def test_more_number_in_every_position_dominates(self):
        assert co.dominates([9] * co.POSITIONS, [7] * co.POSITIONS) is True


class TestOptimizeRegression:
    def test_known_optimum_at_50k_budget(self):
        # 文档字符串给出的可验证事实：5 万注下 [5,10,10,10,10] 全中 50%。
        out = co.optimize(50000)
        assert out["optimal"]["k"] == [5, 10, 10, 10, 10]
        assert out["optimal"]["p_all5"] == pytest.approx(0.5)

    def test_budget_below_minimum_returns_none(self):
        out = co.optimize(co.MIN_K**co.POSITIONS - 1)
        assert out["optimal"] is None
        assert out["feasible_allocations"] == 0
