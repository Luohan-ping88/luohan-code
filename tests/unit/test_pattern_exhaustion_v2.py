# -*- coding: utf-8 -*-
"""形态感知 v2 定向测试：新增形态族正确性 + 防误伤 + 向后兼容 + 随机低误报。

统计纪律（2026-09-28 客户质疑后确立）：任何判据都必须给出量化验证；本文件用
固定种子断言随机 i.i.d. 下的误报率上界，避免"新族只是把噪声当形态"。
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from src.core.analysis.pattern_exhaustion import (  # noqa: E402
    _is_arithmetic,
    _is_monotonic,
    _is_repeat_block,
    detect_pattern_exhaustion,
)


def test_repeat_block_detection():
    assert _is_repeat_block([1, 2, 1, 2, 1, 2], 2) is True
    assert _is_repeat_block([1, 2, 3, 1, 2, 3], 3) is True
    assert _is_repeat_block([1, 2, 3, 4, 5, 6], 3) is False


def test_arithmetic_detection():
    assert _is_arithmetic([1, 3, 5, 7]) is True
    assert _is_arithmetic([9, 7, 5, 3]) is True
    assert _is_arithmetic([1, 1, 1, 1]) is False  # 公差为 0 -> 归 run，不算等差
    assert _is_arithmetic([1, 2, 4, 7]) is False
    # 公差 ±1 = 连续序列 -> 刻意排除，归单调族（避免等差吞掉单调）
    assert _is_arithmetic([1, 2, 3, 4]) is False
    assert _is_arithmetic([6, 5, 4, 3]) is False


def test_monotonic_detection():
    assert _is_monotonic([1, 2, 3, 4]) is True
    assert _is_monotonic([9, 7, 6, 5]) is True
    assert _is_monotonic([1, 5, 2, 8]) is False


def test_monotonic_exhaustion_when_over_inside():
    seq = [0] * 50 + [1, 2, 3, 4, 5, 6]  # 尾段严格单调
    over = [3, 4]  # 落在单调块内
    r = detect_pattern_exhaustion(seq, over, 10)
    assert r["exhausted"] is True
    assert r["kind"] == "monotonic"
    assert r["completeness"] > 0.0
    assert set(r["exhausted_digits"]) == {3, 4}


def test_no_exhaustion_when_over_outside_pattern():
    """防误伤：over_digits 不在形态块内 -> 不得判耗散（关键约束，压制随机误报）。"""
    seq = [0] * 50 + [1, 2, 3, 4, 5, 6]
    over = [7, 8]  # 不在单调块内
    r = detect_pattern_exhaustion(seq, over, 10)
    assert r["exhausted"] is False
    assert r["kind"] is None


def test_repeat_block_exhaustion():
    seq = [0] * 50 + [4, 7, 4, 7, 4, 7]
    r = detect_pattern_exhaustion(seq, [4, 7], 10)
    assert r["exhausted"] is True
    assert r["kind"] == "repeat_block"


def test_palindrome_still_works_and_reports_length():
    seg = [1, 2, 3, 3, 2, 1]  # K=6 回文
    seq = [0] * 50 + seg
    r = detect_pattern_exhaustion(seq, [1, 2], 10)
    assert r["exhausted"] is True
    assert r["kind"] == "palindrome"
    assert r["evidence"]["palindrome_len"] == 6


def test_backward_compatible_fields():
    """v1 消费方只读 exhausted/exhausted_digits/kind —— 语义与类型不得变。"""
    r = detect_pattern_exhaustion([1, 2, 3], [1], 10)
    assert isinstance(r["exhausted"], bool)
    assert isinstance(r["exhausted_digits"], list)
    assert r["kind"] is None or isinstance(r["kind"], str)
    # v2 附加字段存在
    assert "kinds" in r and "completeness" in r and "evidence" in r


def test_random_iid_false_positive_rate_is_bounded():
    """纪律断言：纯随机 i.i.d. 数字下，形态误报率必须保持极低（<2%）。"""
    rng = np.random.default_rng(20260929)
    hits = total = 0
    for _ in range(60):
        seq = rng.integers(0, 10, size=400).tolist()
        for t in range(20, 400, 4):  # 抽样以控制耗时（窗口仍重叠，属保守宽松口径）
            w = seq[t - 9 : t + 1]
            c: dict[int, int] = {}
            for d in w:
                c[d] = c.get(d, 0) + 1
            over = [d for d, n in c.items() if n >= 2]
            if not over:
                continue
            total += 1
            if detect_pattern_exhaustion(seq[: t + 1], over, 10)["exhausted"]:
                hits += 1
    assert total > 1000, f"样本不足: {total}"
    rate = hits / total
    assert rate < 0.02, f"随机误报率过高: {rate:.4%}（形态判据把噪声当成了图案）"
