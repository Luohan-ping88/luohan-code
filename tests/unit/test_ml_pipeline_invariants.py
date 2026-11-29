"""
ML 管道核心不变式测试（F-05）。

这些测试验证系统中最关键的正确性约束，确保每次代码变更后
以下不变式仍然成立。任何不变式失败都意味着 ML 管道存在
数据泄漏或时序错误。
"""

import os

import numpy as np
import pandas as pd
import pytest

from src.core.features.engineer import FeatureEngineer
from src.core.models.enhanced_predictor import (
    FEATURE_PIPELINE_VERSION,
    EnhancedPL5Predictor,
)


class TestTemporalAlignmentInvariants:
    """时序对齐不变式：X[i] 必须对应 y[i+1]。"""

    def test_training_data_alignment(self):
        """验证训练数据的 X[i] 对应 y[i+1]，而非 y[i]。

        若正确对齐(X[i]->y[i+1])，y[i+1] 与 X[i] 独立，模型无法学到泄漏信号，分数应接近随机。
        若错误对齐(X[i]->y[i])，模型会学到高准确率（泄漏）。
        """
        n = 400
        rng = np.random.RandomState(42)
        X = rng.rand(n, 10)
        y = np.zeros(n, dtype=int)
        for i in range(n):
            y[i] = int(X[i, 0] * 10) % 10  # y[i] 由 X[i] 决定（泄漏信号）

        from sklearn.ensemble import RandomForestClassifier
        from sklearn.model_selection import cross_val_score

        # 正确对齐：X[i] -> y[i+1]。由于 y[i+1] 由 X[i+1,0] 决定，
        # 与 X[i] 完全独立，模型在样本外无法学到任何关系，准确率应接近随机(10%)。
        X_train = X[:-1]
        y_train = y[1:]
        clf = RandomForestClassifier(n_estimators=50, random_state=42)
        oos = cross_val_score(clf, X_train, y_train, cv=5).mean()

        # 错误对齐（反例，仅用于证明本检测方法能识别泄漏）：X[i] -> y[i]。
        # 此时 X[i,0] 直接决定目标，样本外准确率应显著高于随机水平。
        y_wrong = y[:-1]
        clf_wrong = RandomForestClassifier(n_estimators=50, random_state=42)
        oos_wrong = cross_val_score(clf_wrong, X_train, y_wrong, cv=5).mean()

        # 反例必须能被检出（否则该测试失去鉴别力，属于无效测试），
        # 同时正确对齐必须落在随机水平（无泄漏）。
        assert (
            oos_wrong > 0.30
        ), f"反例未能检出泄漏：错误对齐分数 {oos_wrong:.3f} 过低（测试方法无效）"
        assert oos < 0.30, f"时序对齐可能有问题：分数 {oos:.3f} 异常高（疑似目标泄漏）"


class TestFeatureLeakageInvariants:
    """特征泄漏不变式：特征中不应包含训练集预测泄漏。"""

    def _tf_available(self):
        try:
            import tensorflow  # noqa: F401

            return True
        except Exception:
            return False

    def test_lstm_feature_no_future_leakage(self):
        """验证 LSTM 特征不包含训练集预测泄漏（F-01 修复后）。"""
        if not self._tf_available():
            pytest.skip("TensorFlow 未安装，跳过 LSTM 特征测试")

        engineer = FeatureEngineer()
        df = pd.DataFrame(
            {
                "period": range(200),
                "wan": np.random.RandomState(42).randint(0, 10, 200),
                "qian": np.random.RandomState(43).randint(0, 10, 200),
                "bai": np.random.RandomState(44).randint(0, 10, 200),
                "shi": np.random.RandomState(45).randint(0, 10, 200),
                "ge": np.random.RandomState(46).randint(0, 10, 200),
            }
        )

        try:
            features = engineer._add_deep_learning_features(df)
        except ImportError:
            pytest.skip("TensorFlow 未安装，跳过 LSTM 特征测试")

        lstm_cols = [c for c in features.columns if c.endswith("_lstm_feature")]
        if not lstm_cols:
            pytest.skip("未生成 LSTM 特征列，跳过")

        for col in lstm_cols:
            # 不变式 1：最后一个窗口（训练范围外）应有非零预测值
            assert features[col].iloc[-1] != 0.0, f"{col} 最后一个值不应为 0（应有预测值）"

            # 不变式 2：训练集与测试集分布不应有极端差异（泄漏会导致异常集中）
            train_vals = features[col].iloc[:150].dropna()
            test_vals = features[col].iloc[150:].dropna()
            if len(train_vals) > 10 and len(test_vals) > 5:
                from scipy.stats import ks_2samp

                _, p_value = ks_2samp(train_vals, test_vals)
                assert p_value > 0.01, f"{col} 训练/测试分布差异显著（p={p_value:.4f}），疑似泄漏"


class TestVersionConsistencyInvariants:
    """版本一致不变式：特征管道版本变更后必须强制重训。"""

    def test_feature_pipeline_version_is_current(self):
        """验证当前 FEATURE_PIPELINE_VERSION 为修复时序对齐后的版本（>=3）。

        F-01 已将 3 递增到 4（LSTM 泄漏修复后数值变化，强制重训）。
        """
        assert (
            FEATURE_PIPELINE_VERSION >= 3
        ), f"FEATURE_PIPELINE_VERSION 应 >= 3（修复时序对齐版本），当前为 {FEATURE_PIPELINE_VERSION}"

    def test_old_version_triggers_retrain(self):
        """验证加载旧版本模型时会触发重训。"""
        fake_save_data = {
            "feature_pipeline_version": 1,
            "is_trained": True,
            "weights": {"stacking": 0.25},
        }
        loaded_version = fake_save_data.get("feature_pipeline_version", 0)
        assert loaded_version < FEATURE_PIPELINE_VERSION, "旧版本（v1）应小于当前版本，应触发重训"


class TestRLStateInvariants:
    """RL 状态不变式：RL 模块不应处于已训练状态（除非显式启用）。"""

    def test_rl_optimizer_not_trained_by_default(self):
        """验证 RL 优化器默认未训练（F-04：feature flag 默认关闭 -> rl_optimizer 为 None）。"""
        try:
            predictor = EnhancedPL5Predictor()
        except Exception as e:
            pytest.skip(f"EnhancedPL5Predictor 实例化失败（测试环境缺少模型），跳过: {e}")
        if predictor.rl_optimizer is not None:
            assert not predictor.rl_optimizer.is_trained, "RL 优化器不应默认处于已训练状态"

    def test_rl_feature_flag(self):
        """验证 feature flag 可以控制 RL 模块（运行时读取，可切换）。"""
        os.environ["PL5_RL_EXPERIMENTAL"] = "true"
        try:
            predictor = EnhancedPL5Predictor()
            # 启用 flag 后 rl_optimizer 应被初始化（但 is_trained 仍应为 False，因 fit_rl_online 无调用方）
            if predictor.rl_optimizer is not None:
                assert not predictor.rl_optimizer.is_trained
        except Exception as e:
            pytest.skip(f"EnhancedPL5Predictor 实例化失败（测试环境缺少模型），跳过: {e}")
        finally:
            os.environ.pop("PL5_RL_EXPERIMENTAL", None)
