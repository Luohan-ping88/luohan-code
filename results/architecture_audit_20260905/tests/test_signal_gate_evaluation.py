# -*- coding: utf-8 -*-
"""signal_gate 评估链单测（B 模块：FDR-BH + 置换双门控）。

覆盖（真实签名与数值，禁止编造）：
- _permutation_gate：+1 校正 p 值、空子集、完全分离的确定性下界；
- _derive_grid：分位网格派生、空输入回退；
- run_signal_gate_evaluation：NO_DATA / EDGE_DETECTED / 双门控否决（NO_EDGE）；
- _reconstruct_dist：从 top_k+probs 重建 10 维分布。

所有用例纯内存构造，不读生产数据、不写 ledger。
"""

import numpy as np
import pytest

from src.core.adaptive import signal_gate as sg


class TestPermutationGate:
    def test_empty_subset_returns_one(self):
        labels = np.array([0, 1, 0, 1])
        s_idx = np.zeros(4, dtype=bool)
        p, stats = sg._permutation_gate(0.0, labels, s_idx, n_perm=50, seed=42)
        assert p == 1.0
        assert stats.shape == (1,)

    def test_perfect_separation_plus_one_correction(self):
        """50/50 完全分离（子集全命中）：置换不可能 >= 观测，p=(1+0)/(1+n_perm)。"""
        labels = np.array([0] * 50 + [1] * 50)
        s_idx = np.array([False] * 50 + [True] * 50)
        obs = 1.0
        p, stats = sg._permutation_gate(obs, labels, s_idx, n_perm=200, seed=20260814)
        assert stats.shape == (200,)
        # +1 校正：p >= 1/(1+n_perm) 恒成立，且完全分离时精确等于下界
        assert p == pytest.approx(1.0 / 201.0)

    def test_seed_reproducible(self):
        labels = np.array([0, 1] * 30)
        s_idx = np.array([True, False] * 30)
        p1, _ = sg._permutation_gate(1.0, labels, s_idx, n_perm=100, seed=7)
        p2, _ = sg._permutation_gate(1.0, labels, s_idx, n_perm=100, seed=7)
        assert p1 == p2


class TestDeriveGrid:
    def test_empty_scores_fallback(self):
        assert sg._derive_grid(np.array([])) == [0.55]

    def test_quantile_grid_exact(self):
        scores = np.arange(10, dtype=float)  # 0..9
        grid = sg._derive_grid(scores)
        # 默认分位 (0.60,0.70,0.80,0.90,0.95) -> 5.4, 6.3, 7.2, 8.1, 8.55
        assert grid == [5.4, 6.3, 7.2, 8.1, 8.55]

    def test_sorted_and_dedup(self):
        scores = np.array([1.0] * 20)  # 全同值 -> 去重后单元素
        assert sg._derive_grid(scores) == [1.0]


def _pairs(pos, n_low, n_high, hit_low, hit_high):
    """构造 (period, s, {pos: hit}) 对：前 n_low 个 s<0.7 hit=hit_low(i)，
    后 n_high 个 s>=0.7 hit=hit_high(i)。hit_low/high 为 callable(i)->0/1。"""
    out = []
    for i in range(n_low):
        s = 0.50 + 0.003 * i  # 0.50 ~ 0.647
        out.append((2026300 + i, s, {pos: int(hit_low(i))}))
    for i in range(n_high):
        s = 0.70 + 0.005 * i  # 0.70 ~ 0.945
        out.append((2026400 + i, s, {pos: int(hit_high(i))}))
    return out


class TestRunSignalGateEvaluation:
    def test_no_data_when_pairs_empty(self):
        res = sg.run_signal_gate_evaluation([], min_n=5)
        assert res["verdict"] == "NO_DATA"
        assert res["n_cells"] == 0
        assert res["perm"]["perm_passed"] is False

    def test_edge_detected_on_perfect_conditional_effect(self):
        """s>=0.7 子集全命中 vs s<0.7 全不命中 -> FDR 过 + 置换过 -> EDGE。"""
        pos = sg.POSITIONS[0]
        pairs = _pairs(pos, n_low=50, n_high=50, hit_low=lambda i: 0, hit_high=lambda i: 1)
        res = sg.run_signal_gate_evaluation(
            pairs, baseline=0.80, threshold_grid=[0.70], alpha=0.05, min_n=50, seed=20260814
        )
        assert res["verdict"] == "EDGE_DETECTED"
        assert res["fdr_edge"] is True
        assert res["perm"]["perm_passed"] is True
        assert res["perm"]["p_perm"] == pytest.approx(1.0 / 201.0)
        bc = res["best_cell"]
        assert bc["position"] == pos
        assert bc["threshold"] == 0.70
        assert bc["n"] == 50 and bc["k"] == 50
        assert res["flagged_hit_rate"] == pytest.approx(1.0)
        assert res["coverage"] == pytest.approx(0.5)

    def test_double_gate_veto_when_no_real_effect(self):
        """子集命中率 0.5（显著低于基线 0.8，FDR 会过）但与全局无差异
        -> 置换门否决 -> NO_EDGE（双门控设计的核心保护）。"""
        pos = sg.POSITIONS[0]
        # 两个半区各 25/50 命中：全局命中率 0.5，子集也是 0.5
        pairs = _pairs(
            pos,
            n_low=50,
            n_high=50,
            hit_low=lambda i: i % 2,
            hit_high=lambda i: i % 2,
        )
        res = sg.run_signal_gate_evaluation(
            pairs, baseline=0.80, threshold_grid=[0.70], alpha=0.05, min_n=50, seed=20260814
        )
        assert res["perm"]["perm_passed"] is False
        assert res["verdict"] == "NO_EDGE"


class TestReconstructDist:
    def test_basic_fill_remainder(self):
        p = sg._reconstruct_dist([1, 2], [0.6, 0.3])
        assert p[1] == pytest.approx(0.6)
        assert p[2] == pytest.approx(0.3)
        rem_each = 0.1 / 8
        for d in [0, 3, 4, 5, 6, 7, 8, 9]:
            assert p[d] == pytest.approx(rem_each)
        assert p.sum() == pytest.approx(1.0)

    def test_invalid_digits_skipped(self):
        p = sg._reconstruct_dist([0, 10], [0.5, 0.5])  # 10 越界 -> 忽略
        assert p[0] == pytest.approx(0.5)
        assert p.sum() == pytest.approx(1.0)

    def test_empty_uniform(self):
        p = sg._reconstruct_dist([], [])
        assert p == pytest.approx([0.1] * 10)
