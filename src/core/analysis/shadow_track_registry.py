#!/usr/bin/env python3
"""
shadow_track_registry.py — 影子赛道持久化登记表（预注册 + append-only 观测）
================================================================================

职责：
  1. 预注册（pre-registration）：开赛道时登记 hypothesis/looks/crit/p0（冻结）。
  2. 观测追加（append-only）：每期开奖后追加 (period, hit_bool)。
  3. 并发管控：单 site 最多 1 条在跑；全局并发 <= SHADOW_MAX_CONCURRENT_TRACKS；溢出进队列。
  4. 持久化：落盘 models/shadow_tracks.json；加载时还原全部字段。

【预注册纪律】计划字段一旦写入不可改；观测只能追加，不能改历史。这是防 p-hacking 的物理约束。
"""
from __future__ import annotations

import json
import logging  # noqa: F401  # 保留：改动前供 logging.getLogger 使用，避免删除引入未知依赖
import os
import threading

from src.core.analysis.shadow_track import (
    STATUS_ACTIVE,
    STATUS_PROMOTED,
    STATUS_QUEUED,
    STATUS_RESET,
    ShadowTrack,
)
from src.core.analysis.shadow_track_adjudicator import adjudicate
from src.core.constants import SHADOW_MAX_CONCURRENT_TRACKS
from src.core.utils.logger import get_logger

# 【O-32 A-03 2026-09-30】迁移至 PL5 命名空间：原 __name__ logger 的 INFO
# 被 root handler（WARNING 级）静默丢弃；DetailFormatter 剥离 "PL5." 前缀后
# 渲染标签与本迁移前逐字符相同。
logger = get_logger(__name__)

# 【2026-10-19 O-8 隔离修复】原名 _DEFAULT_PATH 是混合大小写，
# tests/conftest.py 的 _is_write_path_attr 要求 name == name.upper() 才反射
# ⇒ 漏网；A3 越狱层启用 observe 后（config/shadow_gate_config.json），
# 测试触发 shadow_propose 会真实写生产 models/shadow_tracks.json
# （实测：pytest -k signal_gate 后该文件落盘）。改为全大写 + _PATH 后缀，
# 并已在 conftest ISOLATION_TARGET_MODULES 登记本模块，双保险。
SHADOW_TRACK_REGISTRY_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))),
    "models", "shadow_tracks.json",
)

_lock = threading.RLock()


class ShadowTrackRegistry:
    # 【2026-10-19 O-8 隔离修复】默认参数在**导入时**求值，monkeypatch 改模块属性
    # 也来不及 —— 必须改为调用时读取模块级常量，conftest 反射重定向才生效。
    def __init__(self, path: "str | None" = None):
        self.path = path or SHADOW_TRACK_REGISTRY_PATH
        self._tracks: dict[str, ShadowTrack] = {}
        self._queue: list[str] = []   # 排队中的 track_id（并发满）
        self._load()

    # ── 持久化 ──
    def _load(self) -> None:
        self._tracks = {}
        self._queue = []
        if not os.path.exists(self.path):
            return
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except Exception:  # 边界统一捕获全部异常（兜底）
            # 损坏则从头开始（不抛，避免阻塞生产）；原文件交运维处理
            return
        for td in data.get("tracks", []):
            t = ShadowTrack.from_dict(td)
            self._tracks[t.track_id] = t
            if t.status == STATUS_QUEUED:
                self._queue.append(t.track_id)

    def _save(self) -> None:
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        # 【2026-10-25 修复】self.path 为 Path 时 Path + ".tmp" 会抛 TypeError，
        # 导致影子赛道静默无法落盘（signal_gate 侧被 except 吞掉）。
        tmp = f"{self.path}.tmp"
        data = {
            "tracks": [t.to_dict() for t in self._tracks.values()],
            "queue": list(self._queue),
        }
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, self.path)

    # ── 并发管控 ──
    def count_active(self) -> int:
        return sum(1 for t in self._tracks.values() if t.status == STATUS_ACTIVE)

    def has_active_for_site(self, site_id: str) -> bool:
        return any(t.site_id == site_id and t.status == STATUS_ACTIVE
                   for t in self._tracks.values())

    # ── 开赛道（预注册）──
    def open_track(self, track_id: str, site_id: str, hypothesis: str,
                   created_period: int, shared_with: list | None = None,
                   note: str = "") -> ShadowTrack:
        """预注册一条赛道。若 site 已有在跑赛道 → 新赛道进队列（QUEUED）。"""
        with _lock:
            if track_id in self._tracks:
                raise ValueError(f"track_id 已存在: {track_id}")
            if self.has_active_for_site(site_id):
                status = STATUS_QUEUED
                self._queue.append(track_id)
            else:
                status = STATUS_ACTIVE
            t = ShadowTrack(
                track_id=track_id,
                site_id=site_id,
                hypothesis=hypothesis,
                created_period=int(created_period),
                status=status,
                shared_with=list(shared_with or []),
                note=note,
            )
            self._tracks[track_id] = t
            self._save()
            return t

    # ── 观测追加（append-only）──
    def append_hit(self, track_id: str, period: int, hit: bool):
        """追加一条观测并顺带裁决 + 队列升级。终态 track 不再追加。"""
        with _lock:
            t = self._tracks.get(track_id)
            if t is None:
                raise KeyError(f"未知 track_id: {track_id}")
            if t.status != STATUS_ACTIVE:
                return  # 终态不再追加
            pk = int(period)
            # 同周期观测已存在则幂等跳过（防止 reconcile 重跑重复计数）
            if any(int(o[0]) == pk for o in t.observations):
                return
            from src.core.analysis.shadow_track import record_observation
            record_observation(t, period, hit)
            adjudicate(t, self.count_active())
            self._promote_queue()
            self._save()

    # ── 窗口重置（结构性变点触发）──
    def reset_windows(self, reason: str = "structural_break",
                      signature_token=None) -> int:
        """把所有 ACTIVE 赛道转为 RESET（终态），作废当前观测窗口。

        语义：结构性变点意味着旧 regime 下的观测不再代表当前分布，
        正在累积的影子评估应作废；保留历史 observations 供审计，
        下一个 shadow_propose 会为同一 site 重新开一条干净窗口的赛道。
        返回被重置的条数（0 表示无可重置）。
        """
        with _lock:
            n = 0
            for t in self._tracks.values():
                if t.status == STATUS_ACTIVE:
                    t.status = STATUS_RESET
                    t.note = f"window reset @ {reason or 'structural_break'}"
                    if signature_token is not None:
                        try:
                            t.note += f" | token={signature_token}"
                        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
                            logger.warning("append token to track note failed: %s", e)
                    n += 1
            if n:
                self._save()
            return n

    def _promote_queue(self) -> None:
        """若有空位（活跃 < 上限），把排队最久的赛道激活。"""
        while self._queue and self.count_active() < SHADOW_MAX_CONCURRENT_TRACKS:
            tid = self._queue[0]
            t = self._tracks.get(tid)
            if t is None or t.status != STATUS_QUEUED:
                self._queue.pop(0)
                continue
            t.status = STATUS_ACTIVE
            self._queue.pop(0)

    # ── 查询 ──
    def get(self, track_id: str) -> ShadowTrack | None:
        return self._tracks.get(track_id)

    def list_active(self) -> list[ShadowTrack]:
        return [t for t in self._tracks.values() if t.status == STATUS_ACTIVE]

    def list_all(self) -> list[ShadowTrack]:
        return list(self._tracks.values())

    def list_promoted(self) -> list[ShadowTrack]:
        return [t for t in self._tracks.values() if t.status == STATUS_PROMOTED]
