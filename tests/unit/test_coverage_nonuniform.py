"""覆盖优化器非均匀边际 API：精确性、随机占优与参数校验测试。"""

from __future__ import annotations

import numpy as np
import pytest

from src.core.evaluation import coverage_optimizer as co


def _uniform_pi() -> np.ndarray:
    return np.full((co.POSITIONS, co.N_DIGITS), 1.0 / co.N_DIGITS)


def _skewed_pi() -> np.ndarray:
    rng = np.random.default_rng(20261227)
    raw = rng.dirichlet(np.full(co.N_DIGITS, 0.6), size=co.POSITIONS)
    return raw


class TestUniformConsistency:
    def test_hit_distribution_matches_uniform_k(self):
        for k in (0, 1, 3, 5, 8, 10):
            design = [[(j + i) % 10 for i in range(k)] for j in range(co.POSITIONS)]
            got = co.hit_distribution_nonuniform(design, _uniform_pi())
            exp = co.hit_distribution([k] * co.POSITIONS)
            assert np.allclose(got, exp, atol=1e-15)
            assert got.sum() == pytest.approx(1.0, abs=1e-12)

    def test_expected_hits_and_cvar_match_uniform_helpers(self):
        design = [[(j + i) % 10 for i in range(7)] for j in range(co.POSITIONS)]
        pi = _uniform_pi()
        assert co.expected_hits_nonuniform(design, pi) == pytest.approx(7 * 5 / 10)
        assert co.lower_cvar_nonuniform(design, pi, 0.05) == pytest.approx(
            co.lower_cvar([7] * co.POSITIONS, 0.05)
        )

    def test_uniform_pi_dominance_matches_k_dominance(self):
        a = [[0, 1, 2, 3, 4], [0, 1, 2, 3, 4, 5, 6, 7, 8, 9], [0, 1, 2, 3, 4, 5, 6, 7, 8, 9],
             [0, 1, 2, 3, 4, 5, 6, 7, 8, 9], [0, 1, 2, 3, 4, 5, 6, 7, 8, 9]]
        b = [[0, 1, 2, 3, 4, 5, 6, 7], [0, 1, 2, 3, 4, 5, 6, 7], [0, 1, 2, 3, 4, 5, 6, 7],
             [0, 1, 2, 3, 4, 5, 6, 7], [0, 1, 2, 3, 4, 5, 6, 7]]
        pi = _uniform_pi()
        assert co.dominates_nonuniform(a, b, pi) is True
        assert co.dominates_nonuniform(b, a, pi) is False


class TestTopPiDesign:
    def test_picks_top_k_with_deterministic_tie_break(self):
        pi = np.zeros((co.POSITIONS, co.N_DIGITS))
        for j in range(co.POSITIONS):
            pi[j] = np.arange(co.N_DIGITS) / 45.0  # 数字越大概率越高
        design = co.top_pi_design(pi, 3)
        assert design == [[9, 8, 7]] * co.POSITIONS

    def test_ties_resolved_by_smaller_digit(self):
        pi = _uniform_pi()
        assert co.top_pi_design(pi, 2) == [[0, 1]] * co.POSITIONS

    def test_exhaustive_k1_dominates_every_single_digit_design(self):
        pi = _skewed_pi()
        best = co.top_pi_design(pi, 1)
        d_best = co.hit_distribution_nonuniform(best, pi)
        surv_best = 1.0 - np.cumsum(d_best)[:-1]
        # 枚举全部 10^5 个单号码设计（向量化），验证 top-π 的尾概率同时最大
        grid = np.indices((10, 10, 10, 10, 10)).reshape(5, -1)
        probs = np.stack([pi[j, grid[j]] for j in range(5)], axis=1)  # (100000, 5)
        # 泊松二项生存函数 P(H≥m)，m=1..5
        dist = np.zeros((len(probs), 6))
        dist[:, 0] = 1.0
        for j in range(5):
            p = probs[:, j : j + 1]
            nxt = dist * (1.0 - p)
            nxt[:, 1:] += dist[:, :-1] * p
            dist = nxt
        surv_all = 1.0 - np.cumsum(dist, axis=1)[:, :-1]
        assert np.all(surv_all <= surv_best[None, :] + 1e-12)
        # 至少一个非 top 设计被严格支配
        assert np.any(surv_all < surv_best[None, :] - 1e-12)

    def test_top_pi_dominates_random_designs(self):
        pi = _skewed_pi()
        rng = np.random.default_rng(7)
        for k in (2, 3, 5):
            best = co.top_pi_design(pi, k)
            for _ in range(100):
                other = [list(rng.choice(10, size=k, replace=False)) for _ in range(5)]
                if all(set(best[j]) == set(other[j]) for j in range(5)):
                    continue
                assert co.dominates_nonuniform(best, other, pi) is True


class TestValidation:
    def test_rejects_bad_pi(self):
        with pytest.raises(ValueError):
            co.top_pi_design(np.full((5, 9), 0.1), 2)
        bad_sum = _uniform_pi()
        bad_sum[0, 0] += 0.1
        with pytest.raises(ValueError):
            co.hit_distribution_nonuniform([[0]] * 5, bad_sum)
        with pytest.raises(ValueError):
            co.top_pi_design(np.full((5, 10), -0.1), 2)

    def test_rejects_bad_design(self):
        pi = _uniform_pi()
        with pytest.raises(ValueError):
            co.hit_distribution_nonuniform([[0]] * 4, pi)
        with pytest.raises(ValueError):
            co.hit_distribution_nonuniform([[0, 0]] * 5, pi)
        with pytest.raises(ValueError):
            co.hit_distribution_nonuniform([[10]] * 5, pi)

    def test_rejects_bad_k_and_alpha(self):
        pi = _uniform_pi()
        with pytest.raises(ValueError):
            co.top_pi_design(pi, 11)
        with pytest.raises(ValueError):
            co.lower_cvar_nonuniform([[0]] * 5, pi, 0.0)
        assert len(co.top_pi_design(pi, 0)) == 5
        assert all(row == [] for row in co.top_pi_design(pi, 0))
