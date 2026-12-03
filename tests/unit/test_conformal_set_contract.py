"""P2-11 第十六轮（2026-12-03）：保形集合恒等式契约 + 均匀分布行为。

第十六轮影子转生产评估的数学核心（walk-forward 465/465 实测验证）：
  _predict_set_from_quantile 的阈值集合 ≡ 概率稳定排序前缀（同尺寸）。
  ⇒ 保形集合作为 top-k / 概率修正接入**不可能改变排序质量**，只能改变集合
  大小——这是"保持影子、不接入生产"裁决的数学依据（报告 7.18）。
"""

import numpy as np

from src.core.models.conformal_set_builder import _predict_set_from_quantile


def test_threshold_set_equals_prob_rank_prefix():
    """恒等式：集合 {p >= 1-q} == 稳定排序前 |{p >= 1-q}| 个成员（含并列）。"""
    rng = np.random.default_rng(20261203)
    for trial in range(50):
        # 构造含并列值的概率向量（离散化制造大量 tie，模拟真实 fused_probs 舍入）
        p = rng.integers(1, 50, 10).astype(float)
        p = p / p.sum()
        q = float(rng.uniform(0.85, 0.98))
        cset, _cov = _predict_set_from_quantile(p, q)
        k = len(cset)
        prefix = [int(x) for x in np.argsort(-p, kind="stable")[:k]]
        assert set(cset) == set(prefix), (
            f"trial={trial} q={q:.4f} set={sorted(cset)} prefix={sorted(prefix)}"
        )
        # 排序质量不变性：集合内按概率降序 == 全局排序前 k
        cset_sorted = sorted(cset, key=lambda i: -p[i])
        assert cset_sorted == prefix


def test_uniform_probs_full_set():
    """均匀概率（近 IID 基线态）+ 高分位数 → 集合 = 全部 10 个数字（无分辨力）。"""
    p = np.full(10, 0.1)
    cset, cov = _predict_set_from_quantile(p, 0.92)
    assert len(cset) == 10
    assert abs(cov - 1.0) < 1e-9


def test_skewed_probs_subset_keeps_order():
    """偏斜概率下集合是概率排序前缀的子集，成员相对顺序与全局排序一致。"""
    p = np.asarray([0.30, 0.20, 0.15, 0.10, 0.08, 0.06, 0.04, 0.03, 0.02, 0.02])
    # q 是非一致性分数 s=1-p 的分位数：q=0.92 → 阈值 s<=0.92 即 p>=0.08 → 5 个成员
    cset, cov = _predict_set_from_quantile(p, 0.92)
    assert cset == [0, 1, 2, 3, 4]
    assert abs(cov - (0.30 + 0.20 + 0.15 + 0.10 + 0.08)) < 1e-9
    # 清零非成员后 top-8 的前缀不变（排序质量保持）
    masked = np.where(np.isin(np.arange(10), cset), p, 0.0)
    top_after = [int(x) for x in np.argsort(-masked, kind="stable")[:5]]
    assert top_after == cset[:5]
