# -*- coding: utf-8 -*-
"""signal_gate 纯函数单测（真实签名，无训练、无 IO）。

覆盖：_entropy / _concentration / conviction_from_signal / selective_sharpen /
position_signal / detect_signal。数值断言基于函数真实定义，非编造。
"""

import math
import numpy as np
import pytest

from src.core.adaptive import signal_gate as sg


def _dist(peak):
    """构造长度 10 的分布：peak 处 0.9，其余均匀分散。"""
    d = np.full(10, 0.1 / 9)
    d[peak] = 0.9
    return d


def test_entropy_uniform():
    p = np.full(10, 0.1)
    assert sg._entropy(p) == pytest.approx(math.log(10.0), rel=1e-6)


def test_entropy_peak():
    p = _dist(3)
    # 尖分布熵接近 -0.9*log(0.9) - 9*0.1/9*log(0.1/9)
    h = sg._entropy(p)
    assert 0.0 <= h < math.log(10.0)


def test_entropy_zero_guard():
    p = np.zeros(10)
    # 退化输入：sum=0 -> 归一化后全 0 -> 无正项 -> 熵 0.0（真实行为，非 log(10)）
    assert sg._entropy(p) == pytest.approx(0.0, abs=1e-9)


def test_concentration_uniform_zero():
    p = np.full(10, 0.1)
    assert sg._concentration(p) == pytest.approx(0.0, abs=1e-9)


def test_concentration_peak_near_one():
    p = _dist(0)
    # 峰值 0.9 分布：集中度实测 0.763（1 - H/log(10)，H≈0.545）
    assert sg._concentration(p) > 0.7
    assert sg._concentration(p) > sg._concentration(np.full(10, 0.1))  # 比均匀更尖


def test_convolution_from_signal_thresholds():
    assert sg.conviction_from_signal(0.70) == "high"
    assert sg.conviction_from_signal(0.65) == "high"  # 边界 >= high
    assert sg.conviction_from_signal(0.55) == "low"
    assert sg.conviction_from_signal(0.50) == "low"  # 边界 >= low
    assert sg.conviction_from_signal(0.30) == "none"
    assert sg.conviction_from_signal(0.0) == "none"


def test_conviction_custom_thresholds():
    assert sg.conviction_from_signal(0.40, high_threshold=0.9, low_threshold=0.8) == "none"
    assert sg.conviction_from_signal(0.85, high_threshold=0.9, low_threshold=0.8) == "low"


def test_selective_sharpen_preserves_sum():
    pr = {"probabilities": [0.05, 0.1, 0.2, 0.3, 0.2, 0.1, 0.05, 0.0, 0.0, 0.0]}
    out = sg.selective_sharpen(pr, gamma=1.5)
    assert out["signal_sharpened"] is True
    s = sum(out["probabilities"])
    assert s == pytest.approx(1.0, abs=1e-6)
    # gamma>1 应使分布更尖（max 增大）
    assert max(out["probabilities"]) > max(pr["probabilities"])


def test_selective_sharpen_empty_returns_unchanged():
    pr = {"probabilities": []}
    out = sg.selective_sharpen(pr)
    assert out is pr  # 空分布直接返回原对象


def test_position_signal_needs_two_dists():
    # 仅 1 个有效分布 -> 0.0
    md = {"stacking": _dist(2)}
    assert sg.position_signal(md) == 0.0


def test_position_signal_range_and_monotone():
    # 一致且自信 -> 高信号；分散 -> 低信号
    sharp = {k: _dist(i) for i, k in enumerate(sg.MODEL_KEYS[:3])}
    flat = {k: np.full(10, 0.1) for k in sg.MODEL_KEYS[:3]}
    s_sharp = sg.position_signal(sharp)
    s_flat = sg.position_signal(flat)
    assert 0.0 <= s_sharp <= 1.0
    assert s_sharp > s_flat


def test_detect_signal_per_position():
    md = {k: _dist(i) for i, k in enumerate(sg.MODEL_KEYS[:4])}
    by_pos = {"wan": md, "qian": md}
    out = sg.detect_signal(by_pos, positions=["wan", "qian"])
    assert set(out.keys()) == {"wan", "qian"}
    assert all(0.0 <= v <= 1.0 for v in out.values())
