"""覆盖优化器：当"预测"没有信息可依时，换问题——优化"覆盖"而不是"猜中"。

## 为什么这是换思路，而不是继续挖特征

通道自证 35 项、假设挖掘 120 项全部不通过，说明：**在公开信息集内不存在可兑现的
条件依赖**。继续换特征、换模型、换参数，都是在同一个封闭信息通道里做等价变换。
真正能改变结果的是**换目标函数**：

* 旧目标：最大化"猜中下一期"的概率 —— 在均匀分布下不可改进；
* 新目标：给定预算，最大化"至少命中 m 位"的概率 —— 这是**组合设计问题**，
  不依赖任何新信息，完全可解、可验证。

在无信息条件下，每位数字独立且均匀，命中概率只由"该位给几个号"决定：
``p_i = k_i / 10``，总命中位数服从**泊松二项分布**。于是"覆盖"是纯数学对象，
可以精确计算、精确优化——这正是把"不可预测"变成"可运营"的地方。

## 用法

``optimize(budget_combos)``：预算以「注」为单位（组合数，单价由业务另乘），
在全部分配 ``k_i ∈ [5,10]`` 中枚举，返回覆盖最优解及前沿。
"""

from __future__ import annotations

import itertools
from typing import Sequence

import numpy as np

POSITIONS = 5
MIN_K = 5
MAX_K = 10
N_DIGITS = 10


def hit_distribution(k: Sequence[int]) -> np.ndarray:
    """5 位独立命中数分布：返回长度 6 的数组，``[j]`` = 恰好命中 j 位的概率。"""
    ks = [int(x) for x in k]
    if len(ks) != POSITIONS or any(x < 0 or x > N_DIGITS for x in ks):
        raise ValueError(f"k 必须是 {POSITIONS} 个 0–{N_DIGITS} 的整数: {k}")
    dist = np.zeros(POSITIONS + 1)
    dist[0] = 1.0
    for ki in ks:
        p = ki / N_DIGITS
        nxt = np.zeros(POSITIONS + 1)
        for j in range(POSITIONS + 1):
            if dist[j] == 0:
                continue
            nxt[j] += dist[j] * (1.0 - p)
            if j + 1 <= POSITIONS:
                nxt[j + 1] += dist[j] * p
        dist = nxt
    return dist


def combo_count(k: Sequence[int]) -> int:
    """该分配对应的投注组合数（笛卡尔积）。"""
    out = 1
    for x in k:
        out *= int(x)
    return out


def coverage_at_least(k: Sequence[int], m: int) -> float:
    """至少命中 m 位的概率。"""
    dist = hit_distribution(k)
    return float(dist[int(m) :].sum())


def describe(k: Sequence[int]) -> dict:
    """一份分配的完整画像：组合数、全中概率、至少中 4/3 位概率。"""
    ks = [int(x) for x in k]
    return {
        "k": ks,
        "combos": combo_count(ks),
        "p_all5": round(coverage_at_least(ks, 5), 6),
        "p_ge4": round(coverage_at_least(ks, 4), 6),
        "p_ge3": round(coverage_at_least(ks, 3), 6),
    }


def optimize(budget_combos: int, primary_m: int = 5) -> dict:
    """在组合数 ≤ budget 的约束下，先最大化「至少中 primary_m 位」，再比全中概率。

    枚举空间 6^5 = 7776，可精确求解；**最优解不一定均等**——这一点必须靠枚举
    验证而不是直觉（例：5 万注时 [5,10,10,10,10] 保证至少中 4 位且全中 50%，
    而均等 8 码只有 32.77% 全中）。
    """
    m = int(min(max(primary_m, 1), POSITIONS))
    budget = int(budget_combos)
    best = None
    feasible = 0
    for ks in itertools.product(range(MIN_K, MAX_K + 1), repeat=POSITIONS):
        combos = combo_count(ks)
        if combos > budget:
            continue
        feasible += 1
        p5 = coverage_at_least(ks, 5)
        p4 = coverage_at_least(ks, m)
        key = (round(p4, 12), round(p5, 12), -combos)
        if best is None or key > best[0]:
            best = (key, ks, p5, p4, combos)
    if best is None:
        return {
            "budget_combos": budget,
            "feasible_allocations": 0,
            "optimal": None,
            "note": f"预算低于最小可行组合数 {MIN_K ** POSITIONS}",
        }
    _, ks, p5, p4, combos = best
    return {
        "budget_combos": budget,
        "feasible_allocations": feasible,
        "optimal": {
            "k": list(ks),
            "combos": combos,
            "p_all5": round(float(p5), 6),
            f"p_ge{m}": round(float(p4), 6),
            "budget_used": round(combos / budget, 4),
        },
        "baseline_8s": describe([8] * POSITIONS),
        "note": (
            "无信息条件下（每位独立均匀）覆盖概率只由给号数决定；"
            "该结果不依赖任何预测模型，可直接用于预算-覆盖决策。"
        ),
    }


def frontier(
    budgets: Sequence[int] = (32768, 50000, 100000, 200000), primary_m: int = 5
) -> list[dict]:
    """预算-覆盖前沿：每个预算下的最优分配与概率。"""
    return [optimize(b, primary_m=primary_m) for b in budgets]


__all__ = [
    "combo_count",
    "coverage_at_least",
    "describe",
    "frontier",
    "hit_distribution",
    "optimize",
]
