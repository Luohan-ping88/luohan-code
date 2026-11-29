"""T-14: signal_gate FDR / 置换检验 纯逻辑单元测试。

覆盖 src/core/adaptive/signal_gate.py 的可测纯函数：
- conviction_from_signal: 信号分 → 置信档位
- _derive_grid: 分位阈值网格（去重排序）
- _permutation_gate: 标签置换零分布门（确定性、+1 校正、p∈(0,1]）
- run_signal_gate_evaluation: 端到端产出结构化结果
"""
import numpy as np
import pytest

from src.core.adaptive import signal_gate as sg


class TestConvictionFromSignal:
    def test_high(self):
        assert sg.conviction_from_signal(0.7) == "high"

    def test_low(self):
        assert sg.conviction_from_signal(0.6) == "low"

    def test_none(self):
        assert sg.conviction_from_signal(0.4) == "none"

    def test_boundary(self):
        assert sg.conviction_from_signal(0.65) == "high"
        assert sg.conviction_from_signal(0.5) == "low"


class TestDeriveGrid:
    def test_empty(self):
        assert sg._derive_grid([]) == [0.55]

    def test_dedup_sorted(self):
        g = sg._derive_grid([0.1, 0.9, 0.5, 0.5, 0.7])
        assert g == sorted(set(g))
        assert all(0.0 <= x <= 1.0 for x in g)


class TestPermutationGate:
    def test_zero_subset(self):
        p, stats = sg._permutation_gate(
            0.5, np.array([0, 1, 0, 1]), np.array([False, False, False, False])
        )
        assert p == 1.0

    def test_deterministic(self):
        labels = np.array([1, 0, 1, 0, 1, 0, 1, 0])
        s_idx = np.array([True, True, False, False, True, False, True, False])
        obs = 0.5
        p1, _ = sg._permutation_gate(obs, labels, s_idx, n_perm=200, seed=20260814)
        p2, _ = sg._permutation_gate(obs, labels, s_idx, n_perm=200, seed=20260814)
        assert p1 == p2

    def test_p_in_range(self):
        labels = np.array([1, 0, 1, 0, 1, 0, 1, 0, 1, 0])
        s_idx = np.array([True] * 5 + [False] * 5)
        p, _ = sg._permutation_gate(1.0, labels, s_idx, n_perm=200, seed=1)
        assert 0.0 < p <= 1.0

    def test_plus_one_correction(self):
        # 观测率=1 不可被置换超越 → ge=0 → p=(1+0)/(1+n_perm) 严格 > 0
        labels = np.zeros(20, dtype=int)
        s_idx = np.array([True] * 10 + [False] * 10)
        p, _ = sg._permutation_gate(1.0, labels, s_idx, n_perm=200, seed=3)
        assert p == (1.0 + 0) / (1.0 + 200)


class TestEvaluationRuns:
    def test_structured_output(self):
        pairs = [
            (p, 0.7, {pos: (p % 2) for pos in sg.POSITIONS}) for p in range(60)
        ]
        res = sg.run_signal_gate_evaluation(
            pairs, baseline=0.8, min_n=10, n_perm=50, seed=1
        )
        assert isinstance(res, dict)
        assert "verdict" in res
        assert res["n_periods"] == 60
        assert 0.0 <= res["coverage"] <= 1.0
