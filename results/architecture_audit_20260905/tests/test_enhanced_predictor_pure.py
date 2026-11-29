# -*- coding: utf-8 -*-
"""enhanced_predictor 纯计算方法单测（不加载 pkl、不训练）。

被测对象：src/core/models/enhanced_predictor.py（4713 行）中可无状态测试的纯函数：
- _norm_cdf / _kendall_tau_significance（2026-08-27 显著性检验修正）；
- StackingEnsemble._safe_proba（维度守卫归一化）；
- EnhancedPL5Predictor._compute_temperature（2026-08-19 方向校正回归防线）；
- _top_k_voting（分层加权投票一致性加成）；
- _align_features_to_model（特征失配双保险全部 7 个状态分支）。

实例化策略：EnhancedPL5Predictor.__init__ 为重初始化（114 行），测试通过
``__new__`` 构造裸实例并仅注入被测方法所需属性 —— 不触发任何 IO/模型加载。
"""
import math

import numpy as np
import pytest

from src.core.models import enhanced_predictor as ep


class TestNormCdf:
    def test_center(self):
        assert ep._norm_cdf(0.0) == pytest.approx(0.5)

    def test_975_quantile(self):
        assert ep._norm_cdf(1.959964) == pytest.approx(0.975, abs=1e-4)


class TestKendallTauSignificance:
    def test_zero_tau_no_significant(self):
        m = np.zeros((5, 5))
        res = ep._kendall_tau_significance(m, n_obs=100)
        assert res["n_pairs"] == 20          # 5x5 去对角
        assert res["mean_abs_tau"] == 0.0
        assert res["max_tau_p"] == pytest.approx(1.0)
        assert res["n_significant_pairs"] == 0

    def test_small_n_early_return(self):
        m = np.array([[0.0, 0.5], [0.5, 0.0]])
        res = ep._kendall_tau_significance(m, n_obs=3)
        assert math.isnan(res["max_tau_p"])   # 样本不足不做检验
        assert res["n_significant_pairs"] == 0

    def test_strong_tau_significant_exact(self):
        """τ=0.3, n=200: SE=0.0475532, z≈6.31, p≈2.8e-10 -> 2 个位置对全部显著。"""
        m = np.array([[0.0, 0.3], [0.3, 0.0]])
        res = ep._kendall_tau_significance(m, n_obs=200)
        se = math.sqrt(2.0 * (2 * 200 + 5) / (9.0 * 200 * 199))
        z = 0.3 / se
        p_expected = 2.0 * (1.0 - ep._norm_cdf(z))
        assert res["mean_abs_tau"] == pytest.approx(0.3)
        assert res["max_tau_p"] == pytest.approx(p_expected)
        assert res["max_tau_p"] < 1e-8
        assert res["n_significant_pairs"] == 2


class TestSafeProba:
    def test_pad_and_normalize(self):
        out = ep.StackingEnsemble._safe_proba(np.array([2.0, 2.0]))
        assert out[0] == pytest.approx(0.5)
        assert out[2:] == pytest.approx(np.zeros(8))
        assert out.sum() == pytest.approx(1.0)

    def test_truncate_longer_input(self):
        out = ep.StackingEnsemble._safe_proba(np.arange(1, 13, dtype=float))
        assert out.shape == (10,)
        assert out.sum() == pytest.approx(1.0)
        assert out[0] == pytest.approx(1.0 / 55.0)   # 前 10 项和=55


def _bare_predictor():
    return ep.EnhancedPL5Predictor.__new__(ep.EnhancedPL5Predictor)


class TestComputeTemperature:
    """2026-08-19 方向校正回归防线：熵高→高温平滑，熵低→低温锐化。"""

    def test_uniform_max_temperature(self):
        p = np.full(10, 0.1)
        assert _bare_predictor()._compute_temperature(p) == pytest.approx(2.0)

    def test_onehot_min_temperature(self):
        p = np.zeros(10)
        p[3] = 1.0
        assert _bare_predictor()._compute_temperature(p) == pytest.approx(0.5)

    def test_monotone_in_entropy(self):
        predictor = _bare_predictor()
        peaked = np.array([0.5, 0.2, 0.1, 0.05, 0.05, 0.02, 0.02, 0.02, 0.02, 0.02])
        mild = np.array([0.25, 0.2, 0.15, 0.1, 0.08, 0.06, 0.05, 0.04, 0.04, 0.03])
        uniform = np.full(10, 0.1)
        t1 = predictor._compute_temperature(peaked)
        t2 = predictor._compute_temperature(mild)
        t3 = predictor._compute_temperature(uniform)
        assert t1 < t2 < t3


class TestTopKVoting:
    def test_consensus_dominates_and_normalizes(self):
        """两模型一致全力押 3（top_k=1 只投首位）-> 3 以压倒性概率胜出，分布归一。
        注：top_k=5 会对零概率数字也计票（分层投票设计），故共识验证用 top_k=1。"""
        p = np.zeros(10)
        p[3] = 1.0
        votes = _bare_predictor()._top_k_voting([p, p], np.array([0.5, 0.5]), top_k=1)
        assert votes.sum() == pytest.approx(1.0)
        assert (votes >= 0).all()
        assert votes[3] > 0.9
        assert np.argmax(votes) == 3

    def test_zero_vote_digits_get_floor(self):
        p = np.zeros(10)
        p[0] = 1.0
        votes = _bare_predictor()._top_k_voting([p], np.array([1.0]), top_k=5)
        # 未获票数字在归一化前被置 0.001 下限 -> 归一化后仍为正
        assert (votes > 0).all()
        assert votes[0] > 0.5

    def test_weighted_preference(self):
        """同分布不同强度：权重大的模型的首选应主导 argmax。"""
        pa = np.zeros(10); pa[1] = 0.6; pa[2] = 0.4
        pb = np.zeros(10); pb[2] = 0.6; pb[1] = 0.4
        votes = _bare_predictor()._top_k_voting([pa, pb], np.array([0.9, 0.1]), top_k=5)
        assert np.argmax(votes) == 1


class TestAlignFeaturesToModel:
    """特征失配双保险 7 个状态分支（2026-08 设计，杜绝静默错位喂特征）。"""

    @pytest.fixture
    def predictor(self):
        p = _bare_predictor()
        p.trained_feature_dim = 4
        p.feature_cols = ["a", "b", "c", "d"]
        return p

    def test_exact_dim_same_names_ok(self, predictor):
        feats = np.array([1.0, 2.0, 3.0, 4.0])
        out, status = predictor._align_features_to_model(feats, ["a", "b", "c", "d"], top_k=8)
        assert status == "ok"
        assert (out == feats).all()

    def test_same_set_different_order_aligned(self, predictor):
        feats = np.array([1.0, 2.0, 3.0, 4.0])  # 输入序: d,c,b,a
        out, status = predictor._align_features_to_model(feats, ["d", "c", "b", "a"], top_k=8)
        assert status == "aligned_by_name"
        assert out.tolist() == [4.0, 3.0, 2.0, 1.0]  # 重排到模型所训 a,b,c,d

    @pytest.fixture
    def predictor10(self):
        """10 维特征空间：0.2*dim=2，可用于验证「缺失≤2 列仍诚实补 0」的边界。"""
        p = _bare_predictor()
        p.trained_feature_dim = 10
        p.feature_cols = ["f%d" % i for i in range(10)]
        return p

    def test_missing_few_columns_honest_zero(self, predictor10):
        """缺失 2 列（= 0.2*dim 边界内，不满足 >）-> 诚实补 0 而非拒绝。"""
        feats = np.arange(8, dtype=float)  # f0..f7 有值, f8/f9 缺失
        names = ["f%d" % i for i in range(8)]
        out, status = predictor10._align_features_to_model(feats, names, top_k=8)
        assert status == "honest_missing_zero"
        assert out[:8].tolist() == list(range(8))
        assert out[8:].tolist() == [0.0, 0.0]

    def test_missing_over_20pct_refused(self, predictor):
        """4 维中缺 1 列（1 > 0.2*4=0.8）即触发拒绝 —— 阈值比直觉更严格。"""
        feats = np.array([1.0, 2.0, 3.0])  # 缺 d
        out, status = predictor._align_features_to_model(feats, ["a", "b", "c"], top_k=8)
        assert out is None
        assert status == "refused"

    def test_empty_input_invalid(self, predictor):
        out, status = predictor._align_features_to_model(None, None, top_k=8)
        assert out is None
        assert status == "invalid"

    def test_no_names_longer_input_truncate(self, predictor):
        feats = np.array([1.0, 2.0, 3.0, 4.0, 5.0, 6.0])
        out, status = predictor._align_features_to_model(feats, None, top_k=8)
        assert status == "legacy_truncate"
        assert out.tolist() == [1.0, 2.0, 3.0, 4.0]

    def test_no_names_shorter_input_pad(self, predictor):
        feats = np.array([1.0, 2.0])
        out, status = predictor._align_features_to_model(feats, None, top_k=8)
        assert status == "legacy_pad"
        assert out.tolist() == [1.0, 2.0, 0.0, 0.0]


# =====================================================================
# 第二批：模块级门控 / 模型新鲜度 / 配置注入 / 候选模型校验
# =====================================================================


class TestModuleGates:
    def test_rl_experimental_default_off(self, monkeypatch):
        monkeypatch.delenv("PL5_RL_EXPERIMENTAL", raising=False)
        assert ep.is_rl_experimental_enabled() is False

    def test_rl_experimental_env_on(self, monkeypatch):
        monkeypatch.setenv("PL5_RL_EXPERIMENTAL", "true")
        assert ep.is_rl_experimental_enabled() is True


class TestDeepModelsStale:
    def test_stale_when_version_mismatch(self):
        p = _bare_predictor()
        p._deep_model_code_version = "old-version"
        assert p.deep_models_stale is True

    def test_fresh_when_version_matches(self):
        p = _bare_predictor()
        p._deep_model_code_version = ep.DEEP_MODEL_CODE_VERSION
        assert p.deep_models_stale is False


class TestEnhancementConfig:
    def test_set_none_yields_empty_dict(self):
        p = _bare_predictor()
        p.set_enhancement_config(None)
        assert p._enhancement_cfg == {}

    def test_set_dict_stored_verbatim(self):
        p = _bare_predictor()
        cfg = {"dynamic_weights": {"enabled": True}}
        p.set_enhancement_config(cfg)
        assert p._enhancement_cfg is cfg  # 仅缓存引用，不深拷贝（真实行为）

    def test_merge_lr_noop_without_adaptive_lr(self):
        p = _bare_predictor()
        p._adaptive_lr = None
        original = {"n_estimators": 100}
        assert p._merge_lr(original, object()) is original


class TestValidateCandidateModel:
    """候选模型替换生产文件前的结构与数值安全门。"""

    def _healthy_predictor(self):
        p = _bare_predictor()
        p.is_trained = True
        p.feature_cols = ["f%d" % i for i in range(10)]
        p.trained_feature_dim = 10
        p.stacking = object()
        p.hmm_models = {"wan": object()}
        p.copula_model = object()
        p.bsts_models = {"wan": object()}
        p.weights = {m: w for m, w in zip(
            ["stacking", "hmm", "copula", "bsts", "mamba", "itransformer"],
            [0.2, 0.2, 0.15, 0.15, 0.15, 0.15],
        )}
        return p

    def test_healthy_candidate_passes(self):
        res = self._healthy_predictor().validate_candidate_model()
        assert res["passed"] is True
        assert all(res["checks"].values())

    def test_untrained_candidate_rejected(self):
        p = self._healthy_predictor()
        p.is_trained = False
        assert p.validate_candidate_model()["passed"] is False

    def test_bad_weights_rejected(self):
        for bad in (
            {m: 0.0 for m in ["a", "b", "c", "d", "e", "f"]},      # 全零(和为0)
            {m: -0.1 for m in ["a", "b", "c", "d", "e", "f"]},     # 负权重
            {"a": 0.5},                                            # 数量不足
            {m: float("nan") for m in ["a", "b", "c", "d", "e", "f"]},  # NaN
        ):
            p = self._healthy_predictor()
            p.weights = bad
            res = p.validate_candidate_model()
            assert res["checks"]["weights"] is False
            assert res["passed"] is False

    def test_missing_stacking_rejected(self):
        p = self._healthy_predictor()
        p.stacking = None
        assert p.validate_candidate_model()["passed"] is False
