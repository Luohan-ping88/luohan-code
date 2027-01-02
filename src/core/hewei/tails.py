"""和尾计算与形态推进判据（SPEC §2.1 / §2.3 / §8.1）。

严格按 SPEC 实现，不做任何放宽：
- 和尾 = 参与相加的各位置数字之和对 10 取模；
- ``same``：等值；``up``：+1；``down``：−1；
- **不回绕**：递增 9→0、递减 0→9 均判不符合形态推进（SPEC §2.3）。
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence

from src.core.hewei.params import Combo

# 单点的合法数字域（SPEC §6.1 每位 0~9）
DIGIT_RANGE = range(10)


def tail(nums: Iterable[int]) -> int:
    """和的个位数：``(a + b + c) mod 10``。"""
    return sum(int(n) for n in nums) % 10


def advance_ok(shape: str, prev_tail: int, curr_tail: int) -> bool:
    """形态推进判据（SPEC §8.1，含「不回绕」硬约束）。"""
    if shape == "same":
        return curr_tail == prev_tail
    if shape == "up":
        return curr_tail == prev_tail + 1  # 9→0 不通过
    if shape == "down":
        return curr_tail == prev_tail - 1  # 0→9 不通过
    return False


def next_tail(shape: str, prev_tail: int) -> int | None:
    """按形态推进的下一个和尾；越界（9 再 +1 / 0 再 −1）返回 None。

    用于「逼近极值 → 下一期该值大概率中断 → 该值作排除」的方向推导。
    返回 None 表示该形态在该点没有合法续值（不回绕），无可排除目标。
    """
    if shape == "same":
        return prev_tail
    if shape == "up":
        return prev_tail + 1 if prev_tail + 1 <= 9 else None
    if shape == "down":
        return prev_tail - 1 if prev_tail - 1 >= 0 else None
    return None


def resolve_tail(
    issue: int,
    index: Mapping[int, Sequence[int]],
    combo: Combo,
) -> int | None:
    """按组合定义取第 ``issue`` 期的和尾。

    ``index``：期号 → 各位数字（P1..Pk 顺序）。任一被引用期缺失即返回 None，
    **不静默填补**（SPEC §7 步骤 1）。``offset=0`` 引用的正是链成员自身那一期，
    该期在判定时刻已开奖，因此不构成前视。
    """
    total = 0
    for term in combo.terms:
        digits = index.get(issue - term.offset)
        if digits is None:
            return None
        for pos in term.positions:
            total += int(digits[pos - 1])
    return total % 10
