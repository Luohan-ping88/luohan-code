# -*- coding: utf-8 -*-
"""T01/P0-1 回归锁：_save_state 不得重算 cycle_date（2026-10-25）。

背景（审计整合度报告 P0-1 + trust-but-verify 实证）：
  原 ``_save_state()`` 每次保存都用当前时刻重算 ``cycle_date``。任何调用者
  （含 --task 型进程，实测 2026-10-25T15:34:26 非主链写入 workflow_state）
  跨 23:01 保存一次，就把整份既有 completed 状态归到新周期名下；下一轮
  ``_load_state`` 的 cycle_date 相等分支判「同周期」不重置 → 全链 SKIPPED，
  却照写 last_successful_run（空跑记成功）。

本文件锁四条行为（与 docs/fix_plan/system_design_integration_fix.md T01 对齐）：
  1) 存在即保留：预置旧周期 + 冻结跨周期时钟 → 保存后 cycle_date 不变；
  2) 缺失才补：state 无 cycle_date 时补齐（兜 _init_state 之前异常路径）；
  3) 漂移告警：保留值 != 计算值时打 ``[CYCLE] 跨周期保存被拒绝``，但值不变；
  4) reload_cycle_state()：跨周期调用 → 走 _load_state 重置，tasks 全 pending。
外加反作弊 5)：_save_state 源码中对 cycle_date 的赋值只允许出现一次
（if not _kept 补齐分支），杜绝「顺手再加一行重算」。
"""

from __future__ import annotations

import inspect
import json
import logging
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from src.core.workflow import orchestrator as orch_mod
from src.core.workflow.orchestrator import (
    IntelligentWorkflowOrchestrator,
    TaskStatus,
    WorkflowStatus,
)

# 冻结时钟：23:05 —— 已跨 23:01 锚点，_get_current_cycle_date() 必算出 10-25，
# 与预置的 10-24 构成「跨周期保存」场景。
FAKE_NOW = datetime(2026, 10, 25, 23, 5, 0, tzinfo=ZoneInfo("Asia/Shanghai"))
KEPT_DATE = "2026-10-24"
NEW_DATE = "2026-10-25"


@pytest.fixture()
def orch(tmp_path):
    """隔离实例：state 落 tmp_path，config={} 不读真实调度配置。"""
    return IntelligentWorkflowOrchestrator(
        state_file_path=str(tmp_path / "wf" / "workflow_state.pkl"),
        config={},
    )


def _freeze(monkeypatch):
    monkeypatch.setattr(orch_mod, "now_utc8", lambda: FAKE_NOW)


def _on_disk_state(orch) -> dict:
    json_path = orch.state_file_path.replace(".pkl", ".json")
    with open(json_path, encoding="utf-8") as fh:
        return json.load(fh)


def _mark_cycle_completed(orch, cycle_date: str) -> None:
    """把内存 state 改成「昨夜已完成」形态（模拟 10-24 轮收尾后的落盘态）。"""
    orch.state["cycle_date"] = cycle_date
    orch.state["workflow_status"] = WorkflowStatus.COMPLETED.value
    orch.state["start_time"] = "2026-10-24T23:21:02+08:00"
    for name, entry in orch.state["tasks"].items():
        entry["status"] = TaskStatus.COMPLETED.value
        entry["end_time"] = "2026-10-25T06:53:52+08:00"


def test_save_keeps_existing_cycle_date(orch, monkeypatch):
    """① 存在即保留：跨周期保存不得改写 cycle_date，updated_at 照常刷新。"""
    _mark_cycle_completed(orch, KEPT_DATE)
    orch._save_state()  # 真实时钟（17:xx <= 21:16 → 算出 10-24），先落盘
    _freeze(monkeypatch)

    orch._save_state()  # 冻结 23:05：计算值=10-25 != 保留值

    disk = _on_disk_state(orch)
    assert disk["cycle_date"] == KEPT_DATE, "保存动作不得前移周期归属"
    assert disk["updated_at"].startswith("2026-10-25T23:05"), "updated_at 应照常刷新"


def test_save_fills_missing_cycle_date(orch, monkeypatch):
    """② 缺失才补：异常路径下兜底赋值（并留 WARNING）。"""
    orch.state.pop("cycle_date", None)
    _freeze(monkeypatch)

    orch._save_state()

    disk = _on_disk_state(orch)
    assert disk["cycle_date"] == NEW_DATE
    assert disk["updated_at"].startswith("2026-10-25T23:05")


def test_save_logs_rejection_on_drift(orch, monkeypatch, caplog):
    """③ 漂移只告警不改值：[CYCLE] 跨周期保存被拒绝 必须可见。"""
    _mark_cycle_completed(orch, KEPT_DATE)
    orch._save_state()
    _freeze(monkeypatch)

    with caplog.at_level(logging.WARNING):
        orch._save_state()

    assert "跨周期保存被拒绝" in caplog.text, "漂移不可见=静默归周期，违背 T01 设计"
    assert KEPT_DATE in caplog.text and NEW_DATE in caplog.text
    disk = _on_disk_state(orch)
    assert disk["cycle_date"] == KEPT_DATE


def test_reload_cycle_state_resets_on_new_cycle(orch, monkeypatch):
    """④ reload_cycle_state：跨周期调用 → 走 _load_state 整体重置。"""
    _mark_cycle_completed(orch, KEPT_DATE)
    orch._save_state()
    _freeze(monkeypatch)

    orch.reload_cycle_state()

    assert orch.state["cycle_date"] == NEW_DATE
    assert orch.state["workflow_status"] == WorkflowStatus.IDLE.value
    assert orch.state["current_task"] is None
    assert orch.state["tasks"], "任务表不得为空"
    assert all(
        e["status"] == TaskStatus.PENDING.value for e in orch.state["tasks"].values()
    ), "新周期任务必须全部回到 pending（全链 SKIPPED 的反命题）"


def test_save_state_has_single_cycle_date_assignment():
    """⑤ 反作弊：_save_state 源码中对 cycle_date 的赋值只允许出现一次。

    唯一允许的位置是 ``if not _kept:`` 补齐分支；若有人再往里加
    ``self.state["cycle_date"] = self._get_current_cycle_date()...``，
    本用例先红（这是 P0-1 的原始病灶，必须有结构性锁）。
    """
    src = inspect.getsource(orch_mod.IntelligentWorkflowOrchestrator._save_state)
    assert src.count('self.state["cycle_date"] =') == 1, (
        "_save_state 中出现了多处 cycle_date 赋值——保存动作不得重算周期归属"
    )
    body = src.split("def _save_state", 1)[1]
    assert "_get_current_cycle_date" in body  # 允许只读比较（漂移告警）
    # 赋值必须位于补齐守卫内：赋值行之前的最近一个 if 是 `if not _kept`
    lines = body.splitlines()
    assign_idx = next(
        i for i, l in enumerate(lines) if 'self.state["cycle_date"] =' in l
    )
    guard = next(
        l for l in reversed(lines[:assign_idx]) if l.strip().startswith("if ")
    )
    assert "not _kept" in guard, "cycle_date 赋值必须在 `if not _kept` 补齐分支内"
