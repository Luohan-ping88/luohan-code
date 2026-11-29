#!/usr/bin/env python3
"""形态耗散检测 (pattern_exhaustion)
==================================

客户盲点修复（2026-09-2x）：智能自学习 / 变化感知子系统对「数据连续值极限」存在
认知盲猜 —— 当某位置近期出现**已完成**的极端形态（对称回文 / 长连号）时，短窗结构
监测器(SWB)仍把这些「过热 digit」当成 over_digits 提权推进预测分布，导致"对称形态
已经顺完了，预测前三还是 936"这类盲猜。

本模块用纯结构性判据识别"**已经走完的极端形态**"，供 SWB 监测器 / 预测融合在提权前
先判定：该 over_digits 是否只是采样噪声堆出的"已闭合图案"，而非可持续偏差。

统计依据（系统自身已证，见 structural_break_monitor.py:30-62 与 _conditional_edge_test）：
  - over_digits 下期命中 ≈ 均匀基线（0.2555~0.2737 vs 随机 0.2629~0.2645），无偏离；
  - 偏振无记忆（块级 ACF ≤ 0.033）、无回复力（VR≈1.0, Hurst≈0.505~0.522）；
  - Layer C 高结构层 vs 平静期 OOS 命中率 Δ≈+0.002, p≈1.3 → 极弱、无可检测增益。
⇒ 把概率推向"已走完形态"的 digit 是盲猜，应抑制（回退诚实集成融合），而非反向押注
（反向押注同样是 gambler's fallacy，同样无依据）。

判据（只用截至 t 的开奖数字，绝不含未来信息 → 无泄漏）：
  1. 回文(palindrome): 尾段最后 K∈{8,6} 位正读=反读（对称形态），且 over_digits 全落
     在该回文块内 → 偏差由"已闭合对称块"解释 → 耗散。
  2. 连号耗散(run): 尾段最后 R+1 位为 [d]*R + [e]（e≠d），即连续 R 个同 digit 被末位
     打破 → 连号已走完 → 耗散（仅当 d∈over_digits）。

两类都是**无歧义的结构性终止信号**，不会误伤真实持续偏差（随机波动不会形成回文/
长连号）。后续可扩展单调序列(1234/9876)等，但 v1 仅覆盖客户点明的对称+连号两类。

复用：src.core.analysis.structural_break_monitor._load_digits（历史解析，升序时间）。
"""

from __future__ import annotations

import os
from typing import Any, Sequence

# 回文检测长度（对称形态最小尺度）—— v2 扩展至长程 {12,10}（更长=更严格=误报更低）
_PALINDROME_LENGTHS = (12, 10, 8, 6)
# 连号耗散最小连长（R 个同 digit 被打破）
_RUN_MIN_LEN = 4
# 【v2 形态族】周期重复块 (L, period)：尾段最后 L 位为 period 长度块的严格循环
_REPEAT_BLOCK_SPECS = ((8, 2), (8, 4), (6, 2), (6, 3))
# 【v2 形态族】等差序列长度（公差非零，否则归 run）
_ARITH_LENGTHS = (6, 5)
# 【v2 形态族】严格单调序列长度（间隔可为任意非零步长）
_MONO_LENGTHS = (6, 5)


def _is_repeat_block(seg: Sequence[int], period: int) -> bool:
    """严格周期重复块：seg[i] == seg[i % period]（如 ababab / abcabc）。"""
    if period <= 0 or len(seg) < 2 * period:
        return False
    return all(seg[i] == seg[i % period] for i in range(len(seg)))


def _is_arithmetic(seg: Sequence[int]) -> bool:
    """严格等差序列，公差 |Δ| >= 2：如 1,3,5,7 / 9,7,5,3 / 2,4,6,8。

    ⚠️ 公差 ±1 刻意排除：公差 1 的等差 = 连续整数序列（1,2,3,4），本质归于
    「单调/连续」族而非「等差」——否则等差族会在检测顺序上吞掉单调族，
    使形态归因失真（v2 单测已锁定该优先级）。
    """
    if len(seg) < 3:
        return False
    diffs = [seg[i + 1] - seg[i] for i in range(len(seg) - 1)]
    return abs(diffs[0]) >= 2 and all(d == diffs[0] for d in diffs)


def _is_monotonic(seg: Sequence[int]) -> bool:
    """严格单调（递增或递减，步长任意非零）：如 1,2,3,4 / 9,7,6,5。"""
    if len(seg) < 3:
        return False
    diffs = [seg[i + 1] - seg[i] for i in range(len(seg) - 1)]
    if all(d > 0 for d in diffs) or all(d < 0 for d in diffs):
        return True
    return False
# 历史数据路径（与 structural_break_monitor 同源）
_HISTORY_PATH = os.path.join("data", "raw", "pl5_history.txt")
_POSITIONS = ["wan", "qian", "bai", "shi", "ge"]


def _load_digits(path: str | None = None) -> dict[str, list[int]] | None:
    """复用 structural_break_monitor 的解析口径：返回 {pos: 升序 digit 序列}。"""
    path = path or _HISTORY_PATH
    if not os.path.exists(path):
        return None
    cols: dict[str, list[int]] = {p: [] for p in _POSITIONS}
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as fh:
            for line in fh:
                parts = line.split()
                if len(parts) < 7:
                    continue
                try:
                    digits = [int(parts[2 + i]) for i in range(5)]
                except (ValueError, IndexError):
                    continue
                for pos, d in zip(_POSITIONS, digits):
                    cols[pos].append(d)
    except Exception:
        return None
    if not cols["wan"]:
        return None
    return cols


def detect_pattern_exhaustion(
    full_seq: Sequence[int],
    over_digits: Sequence[int],
    window: int = 10,
) -> dict[str, Any]:
    """判定某位置尾窗的 over_digits 是否源于"已走完的极端形态"。

    参数:
        full_seq   该位置完整历史 digit 序列（升序时间，只用 t 及之前，无泄漏）。
        over_digits SWB 主窗(默认10期)判出的"过热 digit"集合（count > 期望+0.5）。
        window     SWB 主检测窗口（默认 10 期）。

    返回:
        {"exhausted": bool, "exhausted_digits": list[int], "kind": str|None}
        kind ∈ {"palindrome", "run", None}。
    """
    seq = [int(x) for x in full_seq]
    over = set(int(d) for d in over_digits)
    if not over or len(seq) < 2:
        return {"exhausted": False, "exhausted_digits": [], "kind": None}

    # 尾段取 max(window, 最长回文) 长度，保证回文/连号判据窗口足够
    _tail_len = max(int(window), max(_PALINDROME_LENGTHS))
    tail = seq[-_tail_len:] if len(seq) >= _tail_len else seq
    n = len(tail)

    # ── 1) 回文（对称形态）── 最后 K 位正读=反读，且 over_digits 全在该块内
    for K in _PALINDROME_LENGTHS:
        if n >= K:
            seg = tail[-K:]
            if seg == seg[::-1]:
                seg_digits = set(seg)
                if over <= seg_digits:
                    return _mk_result(True, sorted(over), "palindrome",
                                      {"palindrome_len": K})

    # ── 2) 连号耗散 ── 最后 R+1 位 = [d]*R + [e]（e≠d），即 R 连号被末位打破
    for R in (6, 5, _RUN_MIN_LEN):
        if n >= R + 1:
            e = tail[-1]
            run = tail[-(R + 1):-1]  # 末位之前的连续 R 位
            if not run:
                continue
            d = run[0]
            if d != e and d in over and all(x == d for x in run):
                return _mk_result(True, [d], "run", {"run_length": R})

    # ── 3~5) 【v2 新增形态族】周期重复块 / 等差 / 严格单调 ──
    # 统一约束（与回文同口径，用于压制随机误报）：over_digits 必须全部落在形态块内，
    # 即"过热 digit"可被该已闭合图案解释，才算耗散；否则不干预。
    _tail_len2 = max(int(window), max(_PALINDROME_LENGTHS), 8)
    tail2 = seq[-_tail_len2:] if len(seq) >= _tail_len2 else seq
    n2 = len(tail2)

    for L, period in _REPEAT_BLOCK_SPECS:
        if n2 >= L:
            seg = tail2[-L:]
            if _is_repeat_block(seg, period) and over <= set(seg):
                return _mk_result(True, sorted(over), "repeat_block",
                                  {"block_len": L, "period": period})

    for L in _ARITH_LENGTHS:
        if n2 >= L:
            seg = tail2[-L:]
            if _is_arithmetic(seg) and over <= set(seg):
                return _mk_result(True, sorted(over), "arithmetic",
                                  {"arith_len": L, "step": seg[1] - seg[0]})

    for L in _MONO_LENGTHS:
        if n2 >= L:
            seg = tail2[-L:]
            if _is_monotonic(seg) and over <= set(seg):
                return _mk_result(True, sorted(over), "monotonic", {"mono_len": L})

    return _mk_result(False, [], None, {})


def _mk_result(
    exhausted: bool,
    digits: Sequence[int],
    kind: str | None,
    evidence: dict[str, Any],
) -> dict[str, Any]:
    """统一出口：保持 v1 三字段语义向后兼容，并附加 v2 的分级/证据字段。

    v2 新增（不影响任何 v1 消费方，它们只读 exhausted/exhausted_digits/kind）：
      - kinds:       命中的形态族列表（v2 单判据仍只返回一族，预留多族扩展）
      - completeness:完成度评分 0~1（形态越长/越稀有 -> 越接近 1），供自学习推演分级
      - evidence:    形态尺度明细（回文长度/连长/块长周期/等差步长/单调长度）
    """
    return {
        "exhausted": bool(exhausted),
        "exhausted_digits": list(digits),
        "kind": kind,
        "kinds": [kind] if kind else [],
        "completeness": _completeness(kind, evidence),
        "evidence": dict(evidence),
    }


def _completeness(kind: str | None, evidence: dict[str, Any]) -> float:
    """完成度：已闭合图案的"走完程度"量化（纯结构，不引入新判定，只细化强度）。"""
    if not kind:
        return 0.0
    if kind == "palindrome":
        # K 越长越稀有 -> 完成度越高（6 -> 0.6, 12 -> 1.0）
        return min(1.0, max(0.0, (float(evidence.get("palindrome_len", 6)) - 4) / 8.0))
    if kind == "run":
        # 连长 4 -> 0.5, 6 -> 1.0
        return min(1.0, max(0.0, (float(evidence.get("run_length", 4)) - 2) / 4.0))
    if kind == "repeat_block":
        return min(1.0, max(0.0, float(evidence.get("block_len", 6)) / 8.0))
    if kind == "arithmetic":
        return min(1.0, max(0.0, float(evidence.get("arith_len", 5)) / 6.0))
    if kind == "monotonic":
        return min(1.0, max(0.0, float(evidence.get("mono_len", 5)) / 6.0))
    return 0.5


def exhaustion_for_position(
    pos: str,
    over_digits: Sequence[int],
    digits: dict[str, list[int]] | None = None,
    window: int = 10,
) -> dict[str, Any]:
    """便捷封装：直接对某位置（含历史文件加载）做耗散检测。"""
    if digits is None:
        digits = _load_digits()
    if not digits or pos not in digits:
        return {"exhausted": False, "exhausted_digits": [], "kind": None}
    return detect_pattern_exhaustion(digits[pos], over_digits, window)
