# -*- coding: utf-8 -*-
"""双熵仪表 —— 自学习决策层"状态可分辨度"量化（T03，批次 R1）。

指标（PRD R-02，基线入档 0.826 / 0.182 / 1.021 / 3）：
- H(A)          动作熵（log₂）
- H(A)/log₂|A|  归一化动作熵
- H(A|S)        给定状态桶的动作条件熵
- H(A|S)/log₂|A| 归一化条件熵（**核心指标**：≈0 即查表，越大越"自适应"）
- MI = H(A) - H(A|S)

铁律：样本不足 → status=INFO_INSUFFICIENT 且值字段 None（fail-closed 不补零，
0.0 是合法观测值不可混同）；本模块为纯函数旁路观测，绝不入 apply。
"""
from __future__ import annotations

import math
from collections import Counter
from typing import Any

MIN_PAIRS = 30  # 条件熵最少配对样本（PRD R-03 口径：<60 期 ECE 强制缺数，熵 30）

__all__ = ["shannon_entropy", "entropy_stats", "rolling_entropy_stats"]


def shannon_entropy(values: list[Any]) -> float:
    """香农熵（log₂）；空/单值返回 0.0。"""
    n = len(values)
    if n == 0:
        return 0.0
    counts = Counter(values)
    h = 0.0
    for c in counts.values():
        p = c / n
        if p > 0:
            h -= p * math.log2(p)
    return h


def entropy_stats(actions: list[Any], states: list[Any]) -> dict[str, Any]:
    """H(A) / H(A|S) / MI 及归一化（log₂|A| 用**观测**动作基数，样本不足显式缺数）。"""
    n = len(actions)
    if n != len(states) or n == 0:
        return {"status": "INFO_INSUFFICIENT", "reason": "length_mismatch_or_empty", "n": n,
                "H_A": None, "H_A_norm": None, "H_A_given_S": None, "H_AS_norm": None,
                "MI": None, "distinct_actions": None, "distinct_states": None}
    actions = list(actions)
    states = list(states)
    h_a = shannon_entropy(actions)
    # H(A|S) = Σ_s p(s) * H(A | S=s)
    by_state: dict[Any, list[Any]] = {}
    for a, s in zip(actions, states):
        by_state.setdefault(s, []).append(a)
    h_cond = 0.0
    for s, acts in by_state.items():
        p_s = len(acts) / n
        h_cond += p_s * shannon_entropy(acts)
    n_a = len(set(actions))
    denom = math.log2(n_a) if n_a > 1 else 1.0
    mi = h_a - h_cond
    insufficient = n < MIN_PAIRS
    return {
        "status": "INFO_INSUFFICIENT" if insufficient else "OK",
        "n": n,
        "H_A": None if insufficient else round(h_a, 4),
        "H_A_norm": None if insufficient else round(h_a / denom, 4),
        "H_A_given_S": None if insufficient else round(h_cond, 4),
        "H_AS_norm": None if insufficient else round(h_cond / denom, 4),
        "MI": None if insufficient else round(mi, 4),
        "distinct_actions": n_a,
        "distinct_states": len(by_state),
    }


def rolling_entropy_stats(
    records: list[dict[str, Any]],
    action_key: str = "action",
    state_key: str = "state_bucket_id",
    window: int = 20,
) -> list[dict[str, Any]]:
    """逐窗滚动双熵（窗内样本 <MIN_PAIRS → 该窗 INFO_INSUFFICIENT 值 None）。"""
    out: list[dict[str, Any]] = []
    if window <= 0:
        window = 20
    for end in range(window, len(records) + 1, window):
        chunk = records[end - window : end]
        st = entropy_stats(
            [r.get(action_key) for r in chunk], [r.get(state_key) for r in chunk]
        )
        st["window_end_index"] = end
        out.append(st)
    return out
