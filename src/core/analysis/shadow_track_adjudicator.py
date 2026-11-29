#!/usr/bin/env python3
"""
shadow_track_adjudicator.py — 影子赛道裁决器（组序贯 + 多重比较校正）
========================================================================

裁决逻辑（组序贯 / group-sequential）：
  累计命中数 X_n ~ Bin(n, p0)（H0）。Look 点 n_i 处若 X_{n_i} >= c_i → 停止并 PROMOTE。
  跑到最后一个 Look 仍未达临界 → DEMOTE。
  α 档位随「实际并发在跑的赛道数 M」收紧：M=1 → 0.05 (3,5,5)；M=2 → 0.025 (4,5,6)；M>=5 → 0.01 (5,6,6)。
  M>5 时赛道级启用 Benjamini-Hochberg 校正。

实际 FPR / 功效 / E[N] 由 scripts/validate_shadow_track_design.py 精确复算并断言。
本模块只实现裁决状态机 + α 档位选择 + BH。
"""
from __future__ import annotations

from collections.abc import Sequence

from src.core.analysis.shadow_track import (
    CONTINUE,
    DEMOTE,
    PROMOTE,
    STATUS_DEMOTED,
    STATUS_PROMOTED,
    STATUS_QUEUED,
    ShadowTrack,
    cumulative_hits,
    look_index_for,
    n_periods,
)
from src.core.constants import (
    SHADOW_CRIT_A01,
    SHADOW_CRIT_A025,
    SHADOW_CRIT_A05,
)

TIER_A05 = "alpha=0.050(M=1)"
TIER_A025 = "alpha=0.025(M=2)"
TIER_A01 = "alpha=0.010(M=5)"


def resolve_alpha_tier(active_count: int) -> tuple[str, tuple[int, int, int]]:
    """按实际并发在跑的赛道数 M 选 α 档位与临界值。M<1 视为 1。"""
    m = max(1, int(active_count))
    if m <= 1:
        return TIER_A05, SHADOW_CRIT_A05
    if m == 2:
        return TIER_A025, SHADOW_CRIT_A025
    return TIER_A01, SHADOW_CRIT_A01


def bh_reject_count(pvals: Sequence[float], alpha: float = 0.05) -> int:
    """Benjamini-Hochberg 拒绝数（M>5 时赛道级校正）。"""
    m = len(pvals)
    if m == 0:
        return 0
    ordered = sorted(float(x) for x in pvals)
    k_max = 0
    for i, p in enumerate(ordered, start=1):
        if p <= (i / m) * alpha:
            k_max = i
    return k_max


def apply_alpha_tier(track: ShadowTrack, active_count: int) -> None:
    """把当前 M 对应的 α 档位/临界值写回 track（仅当与现状不同，避免无谓改动）。"""
    tier, crit = resolve_alpha_tier(active_count)
    if track.alpha_tier != tier or tuple(track.crit) != tuple(crit):
        track.alpha_tier = tier
        track.crit = crit


def adjudicate(track: ShadowTrack, active_count: int) -> tuple[str, dict]:
    """对当前 track 做一步裁决。返回 (决策, 明细)。

    决策：
      CONTINUE  — 未到 Look 点，或到 Look 点但未达临界，继续观测；
      PROMOTE   — 在某 Look 点累计命中 >= 临界 → 信号被验证；
      DEMOTE    — 已越最后 Look 仍未达临界 → 影子丢弃。

    active_count：当前实际在跑（ACTIVE）的赛道数 M，用于 α 档位选择。
    注意：M 计的是「赛道数」，不是 site 数；D2/D5 共享一条赛道只算 1。
    """
    if track.status in (STATUS_PROMOTED, STATUS_DEMOTED, STATUS_QUEUED):
        return CONTINUE, {"note": f"终态/排队不裁决: {track.status}"}

    apply_alpha_tier(track, active_count)

    n = n_periods(track)
    hits = cumulative_hits(track)
    idx = look_index_for(n, track.looks)

    detail = {
        "track_id": track.track_id,
        "site_id": track.site_id,
        "n_periods": n,
        "cumulative_hits": hits,
        "looks": list(track.looks),
        "crit": list(track.crit),
        "alpha_tier": track.alpha_tier,
        "active_count": active_count,
    }

    if idx >= 0:
        c = track.crit[idx]
        if hits >= c:
            track.status = STATUS_PROMOTED
            detail["decision"] = PROMOTE
            detail["look_reached"] = n
            return PROMOTE, detail
        # 到 Look 点但未达临界：若已是最后 Look → DEMOTE，否则 CONTINUE
        if idx == len(track.looks) - 1:
            track.status = STATUS_DEMOTED
            detail["decision"] = DEMOTE
            return DEMOTE, detail

    detail["decision"] = CONTINUE
    return CONTINUE, detail
