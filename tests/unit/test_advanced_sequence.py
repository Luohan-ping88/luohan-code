"""
T-02 进阶序列模型单元测试（B 方案改造后纯逻辑验证）

覆盖 src/core/models/advanced_sequence.py 的纯逻辑：
  - inv_gamma_sample（逆 Gamma 采样：正值 / 均值 ≈ scale/(df-2) / 确定性）
  - HiddenMarkovModel._count_free_params（自由参数计数，不触发 EM 训练）
  - HiddenMarkovModel._compute_bic_aic（BIC/AIC 计算口径）

构造 HMM 一律用 __new__ 跳过 __init__ 中的 EM 拟合，仅注入 n_states /
emission_models / log_likelihood 等必要属性，做纯数值单测。
"""

import numpy as np
import pytest

from src.core.models.advanced_sequence import HiddenMarkovModel, inv_gamma_sample


# ───────────────────────────────────────────────────────────────────────────
# inv_gamma_sample（纯统计）
# ───────────────────────────────────────────────────────────────────────────
class TestInvGammaSample:
    def test_positive(self):
        rng = np.random.default_rng(42)
        samples = [inv_gamma_sample(rng, 10.0, 5.0) for _ in range(200)]
        assert all(s > 0 for s in samples)

    def test_mean_approximates_scale_over_df_minus_2(self):
        # 逆 Gamma(df/2, scale/2) 均值 = scale/(df-2)
        rng = np.random.default_rng(0)
        df, scale = 20.0, 10.0
        samples = np.array([inv_gamma_sample(rng, df, scale) for _ in range(4000)])
        expected = scale / (df - 2)
        assert abs(samples.mean() - expected) / expected < 0.1

    def test_deterministic_with_seed(self):
        rng_a = np.random.default_rng(7)
        rng_b = np.random.default_rng(7)
        s_a = inv_gamma_sample(rng_a, 8.0, 3.0)
        s_b = inv_gamma_sample(rng_b, 8.0, 3.0)
        assert s_a == s_b


# ───────────────────────────────────────────────────────────────────────────
# HiddenMarkovModel 纯数值方法
# ───────────────────────────────────────────────────────────────────────────
def _make_hmm(n_states=2, emission_models=None, log_likelihood=None):
    hmm = HiddenMarkovModel.__new__(HiddenMarkovModel)
    hmm.n_states = n_states
    hmm.emission_models = emission_models if emission_models is not None else []
    hmm.log_likelihood = log_likelihood if log_likelihood is not None else -10.0
    return hmm


class TestHMMPure:
    def test_count_free_params_no_emissions(self):
        hmm = _make_hmm(n_states=2, emission_models=[])
        # k_params = 2*1 = 2; pi_params = 1; emission = 0 -> 3
        assert hmm._count_free_params() == 3

    def test_count_free_params_three_states(self):
        hmm = _make_hmm(n_states=3, emission_models=[])
        # 3*2 + 2 = 8
        assert hmm._count_free_params() == 8

    def test_bic_aic_formula(self):
        hmm = _make_hmm(n_states=2, emission_models=[], log_likelihood=-10.0)
        obs = np.zeros(50)
        bic, aic = hmm._compute_bic_aic(obs)
        n_params = 3
        n_obs = 50
        expected_bic = -2 * (-10.0) + n_params * np.log(n_obs)  # 20 + 3*ln(50)
        expected_aic = -2 * (-10.0) + 2 * n_params  # 20 + 6
        assert abs(bic - expected_bic) < 1e-9
        assert abs(aic - expected_aic) < 1e-9
        assert bic > aic  # 样本量大时 BIC 惩罚项大于 AIC
