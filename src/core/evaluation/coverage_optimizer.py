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
            # 非零 dist[j] 只可能出现在 j ≤ 已完成位置数 ≤ POSITIONS-1，
            # 故 j+1 恒在数组范围内（原 `if j + 1 <= POSITIONS` 是恒真分支）。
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


def lower_cvar(k: Sequence[int], alpha: float = 0.05) -> float:
    """下尾 CVaR：最差 ``alpha`` 概率质量内的**期望命中位数**（越大越稳健）。

    定义（离散分布的标准下尾 CVaR）：令 ``H ~ hit_distribution(k)``，
    ``q = min{j : P(H ≤ j) ≥ alpha}``，尾部质量 ``w = P(H ≤ q)``，
    返回 ``E[H | H ≤ q] = Σ_{i≤q} i·P(H=i) / w``。

    为什么需要它：:func:`coverage_at_least` 只看单个阈值 m 的尾概率，
    两个分配可能在此交叉（A 的高位尾更好、B 的低位尾更好）。CVaR 用一个
    标量给出「最坏 alpha 情形下平均能中几位」，是风险层的可比较指标。

    Args:
        k: 5 个位置各给几个号（0–10）。
        alpha: 下尾概率质量，``(0, 1]``；``alpha=1`` 时退化为期望命中位数。

    Raises:
        ValueError: ``alpha`` 越界或 ``k`` 非法（由 :func:`hit_distribution` 校验）。
    """
    a = float(alpha)
    if not 0.0 < a <= 1.0:
        raise ValueError(f"alpha 必须位于 (0, 1]: {alpha}")
    dist = hit_distribution(k)
    cdf = np.cumsum(dist)
    # q = 最小的 j，使 P(H ≤ j) ≥ alpha
    q = int(np.searchsorted(cdf, a, side="left"))
    q = min(q, POSITIONS)
    tail_mass = float(cdf[q])
    if tail_mass <= 0.0:  # 理论上不可达：cdf 单调且 cdf[-1]=1
        return 0.0
    idx = np.arange(POSITIONS + 1)
    return float(np.dot(idx[: q + 1], dist[: q + 1]) / tail_mass)


def dominates(k_a: Sequence[int], k_b: Sequence[int], *, tol: float = 1e-12) -> bool:
    """一阶随机占优：分配 A 的命中位数分布**不劣于** B，且至少一处严格更优。

    等价判据：对每个阈值 ``m ∈ {1..5}``，``P(H_A ≥ m) ≥ P(H_B ≥ m)``。
    只要有一个阈值反向即返回 ``False``；所有阈值相等（分布相同）也返回
    ``False``（占优按严格语义，避免「自己占优自己」的误用）。

    Args:
        k_a: 分配 A（5 个位置的给号数）。
        k_b: 分配 B（5 个位置的给号数）。
        tol: 浮点容差，概率差在该范围内视为相等。

    Returns:
        bool: A 是否严格一阶随机占优于 B。
    """
    da = hit_distribution(k_a)
    db = hit_distribution(k_b)
    # survival[m-1] = P(H ≥ m)，m = 1..POSITIONS
    surv_a = 1.0 - np.cumsum(da)[:-1]
    surv_b = 1.0 - np.cumsum(db)[:-1]
    if np.any(surv_a < surv_b - tol):
        return False
    return bool(np.any(surv_a > surv_b + tol))



def _validate_pi(pi: Sequence[Sequence[float]]) -> np.ndarray:
    """校验 (5,10) 边际概率矩阵：有限、非负、每行归一化到 1。"""
    arr = np.asarray(pi, dtype=np.float64)
    if arr.shape != (POSITIONS, N_DIGITS):
        raise ValueError(f"pi 形状必须为 ({POSITIONS}, {N_DIGITS}): {arr.shape}")
    if not np.all(np.isfinite(arr)) or np.any(arr < 0.0):
        raise ValueError("pi 必须为有限非负数")
    row_sums = arr.sum(axis=1)
    if np.any(np.abs(row_sums - 1.0) > 1e-6):
        raise ValueError(f"pi 每行必须归一化到 1: {row_sums.tolist()}")
    return arr


def _validate_design(design: Sequence[Sequence[int]]) -> list[list[int]]:
    """校验覆盖设计：5 个位置、每位数字 0–9 且同位置不重复。"""
    if len(design) != POSITIONS:
        raise ValueError(f"design 必须是 {POSITIONS} 个位置的列表: {len(design)}")
    out: list[list[int]] = []
    for j, row in enumerate(design):
        digits = [int(d) for d in row]
        if len(set(digits)) != len(digits):
            raise ValueError(f"位置 {j} 的号码重复: {digits}")
        if any(d < 0 or d > N_DIGITS - 1 for d in digits):
            raise ValueError(f"位置 {j} 的号码越界: {digits}")
        out.append(digits)
    return out


def _hit_probs_nonuniform(design: Sequence[Sequence[int]], pi: Sequence[Sequence[float]]) -> np.ndarray:
    pi_arr = _validate_pi(pi)
    des = _validate_design(design)
    return np.array(
        [sum(float(pi_arr[j, d]) for d in des[j]) for j in range(POSITIONS)],
        dtype=np.float64,
    )


def hit_distribution_nonuniform(
    design: Sequence[Sequence[int]], pi: Sequence[Sequence[float]]
) -> np.ndarray:
    """非均匀独立边际下的命中位数分布（泊松二项）。

    位置 j 的命中概率 ``p_j = Σ_{d∈S_j} π_j(d)``；位置间独立 ⇒ 总命中位数
    ``H = Σ_j Bernoulli(p_j)``。``pi`` 为 ``(5,10)`` 概率矩阵（每行和为 1）。
    """
    dist = np.zeros(POSITIONS + 1)
    dist[0] = 1.0
    for pj in _hit_probs_nonuniform(design, pi):
        nxt = dist * (1.0 - pj)
        nxt[1:] += dist[:-1] * pj
        dist = nxt
    return dist


def expected_hits_nonuniform(
    design: Sequence[Sequence[int]], pi: Sequence[Sequence[float]]
) -> float:
    """非均匀独立边际下的期望命中位数 ``E[H] = Σ_j p_j``。"""
    return float(np.sum(_hit_probs_nonuniform(design, pi)))


def lower_cvar_nonuniform(
    design: Sequence[Sequence[int]],
    pi: Sequence[Sequence[float]],
    alpha: float = 0.05,
) -> float:
    """非均匀独立边际下的下尾 CVaR（定义同 :func:`lower_cvar`）。"""
    a = float(alpha)
    if not 0.0 < a <= 1.0:
        raise ValueError(f"alpha 必须位于 (0, 1]: {alpha}")
    dist = hit_distribution_nonuniform(design, pi)
    cdf = np.cumsum(dist)
    q = min(int(np.searchsorted(cdf, a, side="left")), POSITIONS)
    tail_mass = float(cdf[q])
    if tail_mass <= 0.0:
        return 0.0
    idx = np.arange(POSITIONS + 1)
    return float(np.dot(idx[: q + 1], dist[: q + 1]) / tail_mass)


def top_pi_design(pi: Sequence[Sequence[float]], k: int) -> list[list[int]]:
    """每位置取概率最大的 ``k`` 个数字（概率相同按数字升序，确定性）。"""
    arr = _validate_pi(pi)
    kk = int(k)
    if kk < 0 or kk > N_DIGITS:
        raise ValueError(f"k 必须位于 0–{N_DIGITS}: {k}")
    return [
        sorted(range(N_DIGITS), key=lambda d: (-float(arr[j, d]), d))[:kk]
        for j in range(POSITIONS)
    ]


def dominates_nonuniform(
    design_a: Sequence[Sequence[int]],
    design_b: Sequence[Sequence[int]],
    pi: Sequence[Sequence[float]],
    *,
    tol: float = 1e-12,
) -> bool:
    """非均匀独立边际下的一阶随机占优（严格语义，判据同 :func:`dominates`）。"""
    da = hit_distribution_nonuniform(design_a, pi)
    db = hit_distribution_nonuniform(design_b, pi)
    surv_a = 1.0 - np.cumsum(da)[:-1]
    surv_b = 1.0 - np.cumsum(db)[:-1]
    if np.any(surv_a < surv_b - tol):
        return False
    return bool(np.any(surv_a > surv_b + tol))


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
    "dominates",
    "dominates_nonuniform",
    "expected_hits_nonuniform",
    "frontier",
    "hit_distribution",
    "hit_distribution_nonuniform",
    "lower_cvar",
    "lower_cvar_nonuniform",
    "optimize",
    "top_pi_design",
]
