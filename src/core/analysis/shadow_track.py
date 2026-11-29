#!/usr/bin/env python3
"""
shadow_track.py — 影子赛道（Shadow Track）核心数据结构与生命周期
================================================================

【范式转移】
旧范式：检测器报阳性 → 硬闸门 true/false → 直接采纳/否决。
新范式：检测器报阳性但主张「伪信号」时，不预判决，而是开一条「影子赛道」
        并行做预测，与主张信号比较预测效用（命中率）；预注册假设 + 多重比较校正。
        「十期中只要有 3 次成功就是胜利」（见 results/shadow_track_design_20260909.md）。

本模块只负责**数据结构与不可变计划**，不做裁决（裁决在 shadow_track_adjudicator.py）。
预注册纪律：track 一旦创建，hypothesis/looks/crit/p0 等计划字段**冻结**，
只能追加 observations（append-only），不得事后改写计划（防 p-hacking）。

【安全】纯 stdlib；不触生产主路径；所有入口默认不被调用（见 shadow_gate_registry）。
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field

from src.core.constants import (
    SHADOW_BASELINE_P0,
    SHADOW_CRIT_A05,
    SHADOW_HIT_POSITIONS,
    SHADOW_HIT_TOP_K,
    SHADOW_LOOKS,
)

# 状态机
STATUS_QUEUED = "QUEUED"        # 并发已满，排队等待
STATUS_ACTIVE = "ACTIVE"        # 在跑，接受观测
STATUS_PROMOTED = "PROMOTED"    # 达到 Look 临界值 → 信号被验证
STATUS_DEMOTED = "DEMOTED"      # 跑完所有 Look 未达临界 → 影子丢弃
STATUS_RESET = "RESET"          # 结构性变点触发 → 旧窗口作废，保留审计、不再接受观测

PROMOTE = "PROMOTE"
DEMOTE = "DEMOTE"
CONTINUE = "CONTINUE"


@dataclass
class ShadowTrack:
    track_id: str
    site_id: str
    hypothesis: str
    created_period: int
    hit_spec: str = f"top{SHADOW_HIT_TOP_K}_{SHADOW_HIT_POSITIONS}pos"
    p0: float = SHADOW_BASELINE_P0
    looks: tuple = SHADOW_LOOKS
    alpha_tier: str = "alpha=0.050(M=1)"
    crit: tuple = SHADOW_CRIT_A05
    status: str = STATUS_ACTIVE
    observations: list = field(default_factory=list)  # [(period, hit_bool), ...]
    preregistered: bool = True
    shared_with: list = field(default_factory=list)   # 共享同一条 track 的其它 site
    created_at: float = field(default_factory=time.time)
    last_updated: float = field(default_factory=time.time)
    note: str = ""

    # ── 预注册字段白名单：这些一旦创建即冻结，禁止事后改写（防 p-hacking）──
    FROZEN_FIELDS = (
        "track_id", "site_id", "hypothesis", "created_period",
        "hit_spec", "p0", "looks", "alpha_tier", "crit", "preregistered",
    )

    def to_dict(self) -> dict:
        return {
            "track_id": self.track_id,
            "site_id": self.site_id,
            "hypothesis": self.hypothesis,
            "created_period": self.created_period,
            "hit_spec": self.hit_spec,
            "p0": self.p0,
            "looks": list(self.looks),
            "alpha_tier": self.alpha_tier,
            "crit": list(self.crit),
            "status": self.status,
            "observations": [list(o) for o in self.observations],
            "preregistered": self.preregistered,
            "shared_with": list(self.shared_with),
            "created_at": self.created_at,
            "last_updated": self.last_updated,
            "note": self.note,
        }

    @classmethod
    def from_dict(cls, d: dict) -> ShadowTrack:
        return cls(
            track_id=d["track_id"],
            site_id=d["site_id"],
            hypothesis=d["hypothesis"],
            created_period=int(d["created_period"]),
            hit_spec=d.get("hit_spec", f"top{SHADOW_HIT_TOP_K}_{SHADOW_HIT_POSITIONS}pos"),
            p0=float(d.get("p0", SHADOW_BASELINE_P0)),
            looks=tuple(d.get("looks", list(SHADOW_LOOKS))),
            alpha_tier=d.get("alpha_tier", "alpha=0.050(M=1)"),
            crit=tuple(d.get("crit", list(SHADOW_CRIT_A05))),
            status=d.get("status", STATUS_ACTIVE),
            observations=[tuple(o) for o in d.get("observations", [])],
            preregistered=bool(d.get("preregistered", True)),
            shared_with=list(d.get("shared_with", [])),
            created_at=float(d.get("created_at", time.time())),
            last_updated=float(d.get("last_updated", time.time())),
            note=d.get("note", ""),
        )


def look_index_for(n_periods: int, looks: tuple) -> int:
    """返回 n_periods 是否正好落在某个 Look 点；是则返回索引，否则 -1。"""
    try:
        return looks.index(n_periods)
    except ValueError:
        return -1


def cumulative_hits(track: ShadowTrack) -> int:
    return sum(1 for _, hit in track.observations if hit)


def n_periods(track: ShadowTrack) -> int:
    return len(track.observations)


def record_observation(track: ShadowTrack, period: int, hit: bool) -> None:
    """追加一条观测（append-only）。仅改 observations + last_updated，不动冻结字段。"""
    track.observations.append((int(period), bool(hit)))
    track.last_updated = time.time()
