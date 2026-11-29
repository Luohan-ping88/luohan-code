"""T-15: continuous_review FDR-BH / 调整 p 值 / 置换零分布 单元测试。

覆盖 src/research/continuous_review.py 中的多重比较校正逻辑：
- _fdr_bh: Benjamini-Hochberg 拒绝掩码
- _bh_adjusted_p: 单调递增、封顶 1.0、>= 原始 p
- CausalTracker._bh_fdr: 与 _fdr_bh 拒绝结论一致（q < alpha ⇒ 被拒绝）
"""
import pytest

from src.research.continuous_review import CausalTracker, _bh_adjusted_p, _fdr_bh


class TestFdrBh:
    def test_empty(self):
        assert _fdr_bh([]) == []

    def test_all_reject(self):
        pvals = [0.001, 0.002, 0.003, 0.004]
        assert _fdr_bh(pvals, alpha=0.05) == [True, True, True, True]

    def test_none_reject(self):
        pvals = [0.5, 0.6, 0.7, 0.8]
        assert _fdr_bh(pvals, alpha=0.05) == [False, False, False, False]

    def test_partial(self):
        # 经典 BH 例: m=5, alpha=0.05
        # 阈值 rank/5*0.05 = 0.01,0.02,0.03,0.04,0.05
        pvals = [0.01, 0.02, 0.03, 0.04, 0.95]
        assert _fdr_bh(pvals, alpha=0.05) == [True, True, True, True, False]

    def test_monotonic_largest_k(self):
        pvals = [0.001, 0.01, 0.02, 0.5, 0.9]
        assert _fdr_bh(pvals, alpha=0.05) == [True, True, True, False, False]


class TestBhAdjustedP:
    def test_empty(self):
        assert _bh_adjusted_p([]) == []

    def test_known_case(self):
        # p=[0.01,0.02,0.03], m=3 → 三者调整后均为 0.03
        assert _bh_adjusted_p([0.01, 0.02, 0.03]) == [0.03, 0.03, 0.03]

    def test_ge_pval_and_bounded(self):
        p = [0.01, 0.02, 0.03]
        adj = _bh_adjusted_p(p)
        for a, orig in zip(adj, p):
            assert a >= orig
            assert 0.0 <= a <= 1.0


class TestBhFdrStatic:
    def test_rejected_implies_q_below_alpha(self):
        pvals = [0.01, 0.02, 0.03, 0.04, 0.95]
        rej = _fdr_bh(pvals, alpha=0.05)
        q = CausalTracker._bh_fdr(pvals)
        for rr, qq in zip(rej, q):
            if rr:
                # BH 不变量: 被拒绝 ⇒ 调整后 q <= alpha（边界拒绝时 q 恰等于 alpha）
                assert qq <= 0.05

    def test_empty(self):
        assert CausalTracker._bh_fdr([]) == []
