# -*- coding: utf-8 -*-
"""self_learning 纯数学函数单测（真实签名，无实例、无 IO）。

覆盖：_binom_cdf_le（精确二项 CDF）/ _benjamini_hochberg（BH FDR 校正）。
数值断言基于函数真实定义（对应 2026-08-30 P0 多重比较伪信号修复）。
"""

import numpy as np
import pytest

from src.core import self_learning as sl


def test_binom_cdf_le_endpoint():
    assert sl._binom_cdf_le(10, 10, 0.5) == pytest.approx(1.0, abs=1e-9)
    assert sl._binom_cdf_le(0, 10, 0.5) == pytest.approx(0.5**10, rel=1e-6)


def test_binom_cdf_le_midpoint_known():
    # P(Bin(10,0.5) <= 5) 已证 = 0.6230（含归零无效概率）
    assert sl._binom_cdf_le(5, 10, 0.5) == pytest.approx(0.6230, abs=5e-4)


def test_binom_cdf_le_monotone():
    vals = [sl._binom_cdf_le(k, 12, 0.4) for k in range(13)]
    assert all(vals[i] <= vals[i + 1] + 1e-12 for i in range(12))
    assert vals[-1] == pytest.approx(1.0, abs=1e-9)


def test_binom_cdf_le_clamp():
    assert sl._binom_cdf_le(-3, 10, 0.5) == pytest.approx(0.5**10, rel=1e-6)
    assert sl._binom_cdf_le(99, 10, 0.5) == pytest.approx(1.0, abs=1e-9)


def test_bh_empty():
    out = sl._benjamini_hochberg([])
    assert out.shape == (0,)


def test_bh_monotone_nonincreasing():
    pvals = [0.01, 0.04, 0.03, 0.02, 0.005]
    q = sl._benjamini_hochberg(pvals)
    assert len(q) == len(pvals)
    assert all(0.0 <= x <= 1.0 for x in q)
    # BH 保证：按 p 值升序排列后，校正 q 单调非减（累积 min 从末档回灌）
    order = np.argsort(pvals)
    q_sorted = q[order]
    assert all(q_sorted[i] <= q_sorted[i + 1] + 1e-12 for i in range(len(q_sorted) - 1))


def test_bh_known_linear():
    # 单调递增 pvals：[0.01,0.02,0.03,0.04] -> 每档 q=rank*p/m 经累积取 min
    pvals = [0.01, 0.02, 0.03, 0.04]
    q = sl._benjamini_hochberg(pvals)
    # 累积 min：末档 0.04*4/4=0.04；前两档 0.02*4/2=0.04 与 0.01*4/1=0.04 -> 全 0.04
    assert np.allclose(q, [0.04, 0.04, 0.04, 0.04], atol=1e-12)


def test_bh_clip_bounds():
    pvals = [0.001, 2.5]  # 含超界值
    q = sl._benjamini_hochberg(pvals)
    assert all(0.0 <= x <= 1.0 for x in q)
