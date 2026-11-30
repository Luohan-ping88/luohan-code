#!/usr/bin/env python3
"""
test_shadow_track_phase3.py — Phase 3 接线端到端回归
================================================================
验证：
  (A) Outcome 接线：reconcile 阶段通过 shadow_record_outcome_hit 写入命中后，
      影子赛道能正常累积观测并触发裁决（PROMOTE / DEMOTE）。
  (B) 窗口重置：结构性变点触发 shadow_reset_windows 后，活跃赛道转为 RESET，
      下一条 shadow_propose 能重新开干净窗口。
  (C) 默认 OFF 安全：无任何 site 启用时，outcome/reset 调用零副作用、不创建注册表文件。

隔离：注册表落到临时文件，绝不触碰生产 models/shadow_tracks.json。
"""
from __future__ import annotations

import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from src.core.analysis import shadow_track_adapters as sta  # noqa: E402
from src.core.analysis.shadow_gate_registry import disable_site, enable_site  # noqa: E402
from src.core.analysis.shadow_track import (  # noqa: E402
    STATUS_ACTIVE,
    STATUS_DEMOTED,
    STATUS_PROMOTED,
    STATUS_RESET,
)
from src.core.analysis.shadow_track_registry import ShadowTrackRegistry  # noqa: E402

_TMP = tempfile.mkdtemp(prefix="shadow_phase3_")


def _fresh_reg():
    # 每个测试独立的临时注册表文件，避免 track 跨用例残留
    import uuid
    path = os.path.join(_TMP, f"shadow_{uuid.uuid4().hex[:8]}.json")
    sta._REG = ShadowTrackRegistry(path)
    return sta._REG


def test_outcome_promote():
    reg = _fresh_reg()
    enable_site("signal_gate", persist=False)
    tid = sta.shadow_propose("signal_gate", hypothesis="test promote")
    assert tid, "propose 应返回 track_id"
    assert reg.count_active() == 1
    # 前 3 期命中，后 7 期未命中 → 第 10 期 Look 临界值 3 → PROMOTE
    for i in range(1, 11):
        sta.shadow_record_outcome_hit("signal_gate", hit_bool=(i <= 3), period=1000 + i)
    t = reg.get(tid)
    assert t.status == STATUS_PROMOTED, f"期望 PROMOTE，实际 {t.status} (hits={sum(1 for _,h in t.observations if h)})"
    print(f"  [PASS] Outcome→PROMOTE: track={tid} hits=3/10 @look10")


def test_outcome_demote():
    reg = _fresh_reg()
    enable_site("signal_gate", persist=False)
    tid = sta.shadow_propose("signal_gate", hypothesis="test demote")
    # 30 期全未命中 → 末 Look(30) 临界值 5 远未达 → DEMOTE
    for i in range(1, 31):
        sta.shadow_record_outcome_hit("signal_gate", hit_bool=False, period=2000 + i)
    t = reg.get(tid)
    assert t.status == STATUS_DEMOTED, f"期望 DEMOTE，实际 {t.status}"
    print(f"  [PASS] Outcome→DEMOTE: track={tid} hits=0/30 @look30")


def test_window_reset():
    reg = _fresh_reg()
    enable_site("signal_gate", persist=False)
    tid = sta.shadow_propose("signal_gate", hypothesis="test reset")
    for i in range(1, 6):
        sta.shadow_record_outcome_hit("signal_gate", hit_bool=True, period=3000 + i)
    assert reg.count_active() == 1
    n = sta.shadow_reset_windows(reason="structural_break", token="tok-xyz")
    assert n == 1, f"应重置 1 条，实际 {n}"
    t = reg.get(tid)
    assert t.status == STATUS_RESET, f"期望 RESET，实际 {t.status}"
    assert reg.count_active() == 0, "重置后无活跃赛道"
    # 下一个 propose 重新开干净窗口
    tid2 = sta.shadow_propose("signal_gate", hypothesis="post-break")
    assert reg.count_active() == 1
    assert reg.get(tid2).status == STATUS_ACTIVE
    print(f"  [PASS] 窗口重置: 旧={tid}→RESET, 新={tid2}→ACTIVE (token 已记入 note: {reg.get(tid).note})")


def test_default_off_safe():
    # 全 OFF：不创建注册表、不写盘、调用零副作用
    for s in ("direction_arbiter_d2", "regime_exploiter_d5", "signal_gate", "experiment_runner"):
        disable_site(s, persist=False)
    sta._REG = None  # 强制还原，使 _registry() 重新惰性创建（但应被闸门拦截）
    r1 = sta.shadow_record_outcome_hit("signal_gate", True, period=9999)
    r2 = sta.shadow_reset_windows(reason="x")
    assert r1 is None and r2 == 0, "OFF 时应为零副作用"
    # 全 OFF 时 _registry() 不应被惰性创建（被闸门拦截），故默认生产路径不应出现
    _prod_path = os.path.join(ROOT, "models", "shadow_tracks.json")
    assert not os.path.exists(_prod_path), "OFF 时不应创建生产注册表文件"
    print(f"  [PASS] 默认 OFF 安全: outcome/reset 零副作用，未创建 {_prod_path}")


if __name__ == "__main__":
    print("== Phase 3 影子赛道接线回归 ==")
    test_default_off_safe()
    test_outcome_promote()
    test_outcome_demote()
    test_window_reset()
    print("== ALL PHASE3 TESTS PASS ==")
