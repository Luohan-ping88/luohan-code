"""
T-01 增强预测器单元测试（纯函数 / 统计正确性）

覆盖 src/core/models/enhanced_predictor.py 的纯逻辑函数（无需加载模型权重）：
  - _norm_cdf（标准正态 CDF 解析实现，边界/对称性/已知值）
  - _kendall_tau_significance（Kendall τ 假设检验 + FDR-BH 校正）
  - is_rl_experimental_enabled（环境开关读取）

均不实例化 EnhancedPL5Predictor（其 __init__ 会加载生产模型），直接测纯函数。
"""

import math

import numpy as np
import pytest

import src.core.models.enhanced_predictor as ep


# ───────────────────────────────────────────────────────────────────────────
# _norm_cdf
# ───────────────────────────────────────────────────────────────────────────
class TestNormCdf:
    def test_known_values(self):
        # Φ(0)=0.5；Φ(1.96)≈0.975；Φ(-1.96)≈0.025
        assert abs(ep._norm_cdf(0.0) - 0.5) < 1e-9
        assert abs(ep._norm_cdf(1.96) - 0.975) < 1e-3
        assert abs(ep._norm_cdf(-1.96) - 0.025) < 1e-3

    def test_symmetry(self):
        for z in (0.5, 1.0, 2.3):
            assert abs(ep._norm_cdf(z) + ep._norm_cdf(-z) - 1.0) < 1e-9

    def test_monotonic(self):
        zs = [-2.0, -0.5, 0.0, 0.7, 2.0]
        vals = [ep._norm_cdf(z) for z in zs]
        assert vals == sorted(vals)
        assert 0.0 < vals[0] < vals[-1] < 1.0


# ───────────────────────────────────────────────────────────────────────────
# _kendall_tau_significance
# ───────────────────────────────────────────────────────────────────────────
class TestKendallTauSignificance:
    def test_zero_matrix_no_pairs(self):
        mat = np.zeros((5, 5))
        out = ep._kendall_tau_significance(mat, n_obs=100)
        # 5x5 去掉对角 = 20 个位置对；τ 全为 0 → 无显著对
        assert out["n_pairs"] == 20
        assert out["n_significant_pairs"] == 0
        assert out["max_abs_tau"] == 0.0

    def test_single_element_has_no_pairs(self):
        mat = np.zeros((1, 1))
        out = ep._kendall_tau_significance(mat, n_obs=100)
        assert out["n_pairs"] == 0

    def test_small_n_returns_early(self):
        mat = np.eye(3)
        out = ep._kendall_tau_significance(mat, n_obs=2)
        assert out["n_significant_pairs"] == 0

    def test_strong_signal_detected(self):
        # 构造一个强相关（τ≈1）的非对角结构
        mat = np.zeros((5, 5))
        mat[0, 1] = mat[1, 0] = 0.95
        out = ep._kendall_tau_significance(mat, n_obs=500)
        assert out["n_pairs"] == 20  # 5x5 去掉对角
        assert out["max_abs_tau"] == pytest.approx(0.95)
        # τ=0.95, n=500 → SE≈sqrt(2*(1005)/(9*500*499))≈0.0212; z≈44.8 → p≈0
        assert out["max_tau_p"] < 1e-6
        assert out["n_significant_pairs"] >= 1

    def test_weak_noise_not_significant(self):
        rng = np.random.default_rng(0)
        mat = rng.normal(0, 0.01, (5, 5))  # 极小 τ，噪声水平
        out = ep._kendall_tau_significance(mat, n_obs=100)
        # 噪声下不应有显著对（FDR 控制）
        assert out["n_significant_pairs"] == 0


# ───────────────────────────────────────────────────────────────────────────
# is_rl_experimental_enabled
# ───────────────────────────────────────────────────────────────────────────
class TestRlExperimentalFlag:
    def test_default_off(self, monkeypatch):
        monkeypatch.delenv("PL5_RL_EXPERIMENTAL", raising=False)
        assert ep.is_rl_experimental_enabled() is False

    def test_env_on(self, monkeypatch):
        monkeypatch.setenv("PL5_RL_EXPERIMENTAL", "true")
        assert ep.is_rl_experimental_enabled() is True
