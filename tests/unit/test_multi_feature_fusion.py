"""T-04: multi_feature_fusion 自适应权重单元测试。

覆盖 src/core/models/multi_feature_fusion.py 的 FeatureCombination：
- get_adaptive_weight: 无历史返回 priority；全命中 > priority；全未命中 < priority
- update_performance: 命中率重算；历史滚动上限 20（M-46）
- 近期命中权重更高（指数加权）
"""
import pytest

from src.core.models.multi_feature_fusion import FeatureCombination


class TestAdaptiveWeight:
    def test_empty_returns_priority(self):
        fc = FeatureCombination("c1", ["f1"], priority=2.0)
        assert fc.get_adaptive_weight() == 2.0

    def test_all_hits_above_priority(self):
        fc = FeatureCombination("c1", ["f1"], priority=1.0)
        for i in range(5):
            fc.update_performance(True, f"20260{i:03d}")
        w = fc.get_adaptive_weight()
        assert w > 1.0
        assert abs(fc.hit_rate - 1.0) < 1e-9

    def test_all_misses_below_priority(self):
        fc = FeatureCombination("c1", ["f1"], priority=1.0)
        for i in range(5):
            fc.update_performance(False, f"20260{i:03d}")
        w = fc.get_adaptive_weight()
        assert w < 1.0
        assert abs(fc.hit_rate - 0.0) < 1e-9

    def test_recent_hit_weighted_higher(self):
        # 同 1 命中 1 未命中，但近期命中应得到更高权重
        old = FeatureCombination("a", ["f"], priority=1.0)
        old.update_performance(True, "p1")
        old.update_performance(False, "p2")
        recent = FeatureCombination("b", ["f"], priority=1.0)
        recent.update_performance(False, "p1")
        recent.update_performance(True, "p2")
        assert recent.get_adaptive_weight() > old.get_adaptive_weight()

    def test_history_cap(self):
        fc = FeatureCombination("c", ["f"], priority=1.0)
        for i in range(30):
            fc.update_performance(i % 2 == 0, f"p{i}")
        assert len(fc.performance_history) <= 20
