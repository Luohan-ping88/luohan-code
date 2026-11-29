#!/usr/bin/env python3
"""
shadow_track_adapters.py — 影子赛道与各「硬闸门」检测逻辑的无侵入挂钩（DEFAULT OFF）
================================================================================

设计目标：**绝不改生产行为**。每个 gate 站点（D2 / D5 / SignalGate / experiment_runner）
在自身决策点调用本模块的挂钩函数；挂钩第一句就是总闸查询，未 enable 立即返回 None/None，
零副作用、零 I/O（除非真的在跑影子赛道）。

挂钩分两段（因「决策」与「开奖结果」在流水线的不同位置）：
  1) shadow_propose(site_id, hypothesis, period_key=None)
     —— 在 gate 判定「该信号要被否决」时调用，开/续一条影子赛道记录这个被否决的提案。
  2) shadow_record_outcome(site_id, outcome_positions, prediction_positions, period=None)
     —— 开奖后调用，按命中定义（前四位各在 Top-5）抽出 hit，追加到对应赛道并触发裁决。

命中抽取器：每个 site 可在 enable 时通过 register_hit_extractor 注册专属抽取器；
不注册则用 default_hit_extractor（前 SHADOW_HIT_POSITIONS 位 Top-K 全含开奖号）。

【安全】全部 try/except 包裹在调用方（见三个站点的挂钩代码）；本模块自身异常不向外抛。
"""
from __future__ import annotations

import time
from collections.abc import Callable, Sequence

from src.core.analysis.shadow_gate_registry import (
    SHARED_TRACK_GROUPS,
    is_shadow_enabled,
    list_sites,
)
from src.core.analysis.shadow_track_registry import ShadowTrackRegistry

_REG: ShadowTrackRegistry | None = None

# site -> 命中抽取器（可选注册；默认用 default_hit_extractor）
_HIT_EXTRACTORS: dict[str, Callable] = {}


def _registry() -> ShadowTrackRegistry:
    global _REG
    if _REG is None:
        _REG = ShadowTrackRegistry()
    return _REG


def _as_int(v) -> int:
    try:
        return int(v)
    except (TypeError, ValueError):
        return abs(hash(str(v))) % 10 ** 9


def _group_of(site_id: str) -> str | None:
    for g, members in SHARED_TRACK_GROUPS.items():
        if site_id in members:
            return g
    return None


def _active_track_in_group(reg: ShadowTrackRegistry, members: Sequence[str]):
    for t in reg.list_active():
        if t.site_id in members or any(s in members for s in t.shared_with):
            return t
    return None


def _active_tid_for_site(reg: ShadowTrackRegistry, site_id: str):
    for t in reg.list_active():
        if t.site_id == site_id:
            return t.track_id
        if site_id in t.shared_with:
            return t.track_id
    return None


# ── 命中抽取器 ──
def register_hit_extractor(site_id: str, fn: Callable) -> None:
    _HIT_EXTRACTORS[site_id] = fn


def default_hit_extractor(outcome_positions: Sequence, prediction_positions: Sequence) -> bool:
    """前 SHADOW_HIT_POSITIONS 位，每位的预测 Top-K 中含开奖号 → 命中。

    prediction_positions[i] 应为该位的 Top-K 数字集合（可迭代）；
    若不是可迭代，则退化为「相等」比较。
    """
    from src.core.constants import SHADOW_HIT_POSITIONS
    if outcome_positions is None or prediction_positions is None:
        return False
    if len(outcome_positions) < SHADOW_HIT_POSITIONS:
        return False
    for i in range(SHADOW_HIT_POSITIONS):
        pred_i = prediction_positions[i]
        try:
            iterable = iter(pred_i)
            if outcome_positions[i] not in iterable:
                return False
        except TypeError:
            if outcome_positions[i] != pred_i:
                return False
    return True


# ── 挂钩 API ──
def shadow_propose(site_id: str, hypothesis: str, period_key=None) -> str | None:
    """gate 决策点调用：开/续一条影子赛道记录被否决的提案。未 enable → 立即返回 None。"""
    if not is_shadow_enabled(site_id):
        return None
    reg = _registry()
    # 已有该 site 的活跃 track？
    tid = _active_tid_for_site(reg, site_id)
    if tid:
        return tid
    # 共享组？
    grp = _group_of(site_id)
    if grp:
        members = SHARED_TRACK_GROUPS[grp]
        t = _active_track_in_group(reg, members)
        if t is not None:
            if site_id not in t.shared_with:
                t.shared_with.append(site_id)
                reg._save()
            return t.track_id
    # 新开
    pk = period_key if period_key is not None else int(time.time())
    tid = f"{site_id}__{pk}"
    # 同秒重复调用 / 该 site 已有终态 track 同名时，追加消歧后缀避免 track_id 冲突
    _suf = 0
    while reg.get(tid) is not None:
        _suf += 1
        tid = f"{site_id}__{pk}_{_suf}"
    reg.open_track(
        tid, site_id, hypothesis,
        created_period=_as_int(pk),
        shared_with=[],
        note="auto-opened by shadow adapter",
    )
    return tid


def shadow_observe(site_id: str, hit_bool: bool, track_id: str | None = None,
                   period=None) -> None:
    """追加一条观测（已计算好 hit）。未 enable → 立即返回。"""
    if not is_shadow_enabled(site_id):
        return
    reg = _registry()
    tid = track_id or _active_tid_for_site(reg, site_id)
    if not tid:
        return
    pk = period if period is not None else int(time.time())
    reg.append_hit(tid, pk, bool(hit_bool))


def shadow_record_outcome(site_id: str, outcome_positions: Sequence,
                          prediction_positions: Sequence, period=None,
                          track_id: str | None = None) -> None:
    """开奖后调用：按命中定义抽出 hit，追加到对应赛道并触发裁决。未 enable → 立即返回。"""
    if not is_shadow_enabled(site_id):
        return
    ext = _HIT_EXTRACTORS.get(site_id, default_hit_extractor)
    try:
        hit = bool(ext(outcome_positions, prediction_positions))
    except Exception:  # 边界统一捕获全部异常（兜底）
        hit = False
    shadow_observe(site_id, hit, track_id=track_id, period=period)


def shadow_record_outcome_hit(site_id: str, hit_bool: bool, period=None,
                              track_id: str | None = None) -> None:
    """开奖后回填命中（命中已由调用方依据定义算好）。未 enable → 立即返回。

    与 shadow_record_outcome 的区别：后者从原始 Top-K 位置重新抽取 hit；
    本函数是给「调用方已经算好 hit」的场景用（如主流程 reconcile 阶段，
    _hr 已含每位置 top5_hit）。两者最终都走 shadow_observe 写入观测。
    """
    if not is_shadow_enabled(site_id):
        return
    shadow_observe(site_id, bool(hit_bool), track_id=track_id, period=period)


def shadow_reset_windows(reason: str | None = None,
                         token: str | None = None) -> int:
    """结构性变点触发时重置全部活跃影子赛道的观测窗口（默认 OFF）。

    语义：把每条 ACTIVE 赛道标记为 RESET（终态、不再接受观测、保留历史供审计），
    下一个 shadow_propose 会为同一 site 重新开一条干净窗口的赛道。
    仅当「任意 site 已启用」才生效；全 OFF 时立即返回 0，零副作用。
    """
    if not any(is_shadow_enabled(s) for s in list_sites()):
        return 0
    reg = _registry()
    return reg.reset_windows(reason=reason or "structural_break", signature_token=token)


def has_promoted_track(site_id: str) -> bool:
    """查询某 site（含共享组）是否存在 PROMOTED 终态的影子赛道。

    纯查询（无副作用、不读 observe 开关）：调用方负责用 apply 开关把关。
    仅当该 site 确有经 group-sequential 裁决 PROMOTE 的证据时才返回 True；
    这是「写回消费层」判定「是否允许提升生产决策」的依据。
    """
    reg = _registry()
    for t in reg.list_promoted():
        if t.site_id == site_id:
            return True
        if site_id in t.shared_with:
            return True
    return False
