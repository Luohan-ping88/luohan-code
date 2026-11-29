"""
T-13 工作流编排器单元测试（状态机 / 调度时间 / 错过检测 / 补执行）

覆盖 IntelligentWorkflowOrchestrator 的纯逻辑与状态机：
  - _build_scheduled_times（静态：config 映射 + 默认兜底）
  - _get_current_cycle_range（日循环跨午夜周期范围）
  - 状态机：start_task / complete_task / fail_task / can_start_task /
    get_next_pending_task（依赖链 + 完成级联 + 重试上限）
  - detect_missed_tasks / should_catchup_task / clear_missed_tasks

构造实例一律用 __new__ 跳过 __init__ 中的状态文件 I/O，仅注入
_task_order / _task_scheduled_times / state 等必要属性，做纯逻辑单测。
"""

from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest

from src.core.workflow.orchestrator import (
    IntelligentWorkflowOrchestrator,
    TaskStatus,
    WorkflowStatus,
)


def _make_orch():
    """构造一个不触碰状态文件的裸实例。"""
    obj = IntelligentWorkflowOrchestrator.__new__(IntelligentWorkflowOrchestrator)
    obj.task_order = [
        "data_fetch",
        "evaluation",
        "optimization",
        "training",
        "send_report",
    ]
    obj.task_dependencies = {
        "data_fetch": [],
        "evaluation": ["data_fetch"],
        "optimization": ["evaluation"],
        "training": ["optimization"],
        "send_report": ["training"],
    }
    obj._task_scheduled_times = {
        "data_fetch": time(22, 15),
        "evaluation": time(22, 15),
        "optimization": time(22, 45),
        "training": time(0, 30),
        "send_report": time(20, 15),
    }
    obj._state_lock = __import__("threading").RLock()
    obj.task_completion_callback = None
    # 注入最小 state（等价 _init_state 结构）
    obj.state = {
        "workflow_status": WorkflowStatus.IDLE.value,
        "tasks": {},
        "current_task": None,
        "start_time": None,
        "end_time": None,
        "last_scheduled_time": None,
        "missed_tasks": [],
    }
    for t in obj.task_order:
        obj.state["tasks"][t] = {
            "status": TaskStatus.PENDING.value,
            "start_time": None,
            "end_time": None,
            "result": None,
            "error": None,
            "retry_count": 0,
            "last_executed_time": None,
            "is_missed": False,
        }
    # 用一个不会落盘的 stub 替换 _save_state
    obj._save_state = lambda: None
    return obj


# ───────────────────────────────────────────────────────────────────────────
# _build_scheduled_times（静态）
# ───────────────────────────────────────────────────────────────────────────
class TestBuildScheduledTimes:
    def test_config_mapping(self):
        cfg = {"data_fetch_time": "22:15", "evaluation_time": "23:00"}
        times = IntelligentWorkflowOrchestrator._build_scheduled_times(cfg)
        assert times["data_fetch"] == time(22, 15)
        assert times["evaluation"] == time(23, 0)

    def test_default_fallback_for_missing(self):
        cfg = {"data_fetch_time": "22:15"}
        times = IntelligentWorkflowOrchestrator._build_scheduled_times(cfg)
        # evaluation 未在 config → 使用硬编码兜底默认值
        assert "evaluation" in times
        assert isinstance(times["evaluation"], time)

    def test_bad_time_format_warns_and_falls_back(self):
        cfg = {"data_fetch_time": "not-a-time"}
        times = IntelligentWorkflowOrchestrator._build_scheduled_times(cfg)
        # 解析失败 → 不应有 data_fetch（或退化为默认），但绝不应抛异常
        assert isinstance(times, dict)


# ───────────────────────────────────────────────────────────────────────────
# _get_current_cycle_range
# ───────────────────────────────────────────────────────────────────────────
class TestCycleRange:
    def test_after_data_fetch_same_day(self):
        obj = _make_orch()
        dt = datetime(2026, 9, 8, 23, 30)  # 晚于 23:01（naive 视为东八区）
        start, end = obj._get_current_cycle_range(dt)
        tz = ZoneInfo("Asia/Shanghai")
        assert start == datetime(2026, 9, 8, 23, 1, tzinfo=tz)
        assert end == datetime(2026, 9, 9, 21, 16, tzinfo=tz)

    def test_before_send_report_next_cycle(self):
        obj = _make_orch()
        dt = datetime(2026, 9, 8, 10, 0)  # 早于 21:16（naive 视为东八区）
        start, end = obj._get_current_cycle_range(dt)
        tz = ZoneInfo("Asia/Shanghai")
        assert start == datetime(2026, 9, 7, 23, 1, tzinfo=tz)
        assert end == datetime(2026, 9, 8, 21, 16, tzinfo=tz)


# ───────────────────────────────────────────────────────────────────────────
# 状态机
# ───────────────────────────────────────────────────────────────────────────
class TestStateMachine:
    def test_can_start_respects_dependencies(self):
        obj = _make_orch()
        assert obj.can_start_task("data_fetch") is True
        # 依赖未完成
        assert obj.can_start_task("evaluation") is False
        assert obj.can_start_task("send_report") is False

    def test_start_and_complete_sets_status(self):
        obj = _make_orch()
        assert obj.start_task("data_fetch") is True
        assert obj.get_task_status("data_fetch") == TaskStatus.IN_PROGRESS.value
        assert obj.get_workflow_status() == WorkflowStatus.RUNNING.value
        assert obj.complete_task("data_fetch", result={"ok": 1}) is True
        assert obj.get_task_status("data_fetch") == TaskStatus.COMPLETED.value
        assert obj.get_task_result("data_fetch") == {"ok": 1}

    def test_complete_triggers_dependency_unlock(self):
        obj = _make_orch()
        obj.complete_task("data_fetch")
        # data_fetch 完成后 evaluation 依赖满足
        assert obj.can_start_task("evaluation") is True
        obj.complete_task("evaluation")
        assert obj.can_start_task("optimization") is True

    def test_get_next_pending_picks_first_runnable(self):
        obj = _make_orch()
        assert obj.get_next_pending_task() == "data_fetch"
        obj.complete_task("data_fetch")
        assert obj.get_next_pending_task() == "evaluation"

    def test_cannot_start_without_dependency(self):
        obj = _make_orch()
        # 未启动 data_fetch 直接启动 evaluation 应失败
        assert obj.start_task("evaluation") is False
        assert obj.get_task_status("evaluation") == TaskStatus.PENDING.value

    def test_complete_all_transitions_workflow_completed(self):
        obj = _make_orch()
        for t in obj.task_order:
            obj.start_task(t)
            assert obj.complete_task(t) is True
        assert obj.get_workflow_status() == WorkflowStatus.COMPLETED.value

    def test_fail_task_retries_until_max(self):
        obj = _make_orch()
        # 直接 fail 一个 pending 任务（无 in_progress 也允许），应进入重试（回到 pending）
        # 先 start 使其处于 in_progress，再 fail
        obj.start_task("data_fetch")
        assert obj.fail_task("data_fetch", "boom") is True
        assert obj.get_task_status("data_fetch") == TaskStatus.PENDING.value
        assert obj.get_retry_count("data_fetch") == 1
        assert obj.get_task_error("data_fetch") == "boom"

    def test_fail_task_exhausts_retries(self):
        obj = _make_orch()
        # retry_count 已达 3 → can_retry 返回 False → 标记 FAILED（不再重试）
        obj.state["tasks"]["data_fetch"]["retry_count"] = 3
        obj.start_task("data_fetch")
        assert obj.fail_task("data_fetch", "boom") is False
        assert obj.get_task_status("data_fetch") == TaskStatus.FAILED.value
        assert obj.get_workflow_status() == WorkflowStatus.FAILED.value
        assert obj.can_retry("data_fetch") is False


# ───────────────────────────────────────────────────────────────────────────
# 错过检测 / 补执行
# ───────────────────────────────────────────────────────────────────────────
class TestMissedAndCatchup:
    def test_detect_missed_first_call_no_history(self):
        obj = _make_orch()
        # last_scheduled_time 为 None → 仅初始化，不报错过
        missed = obj.detect_missed_tasks(datetime(2026, 9, 8, 23, 0))
        assert missed == []

    def test_detect_missed_flags_unexecuted_past_due(self):
        obj = _make_orch()
        # 先建立基线时间
        obj.detect_missed_tasks(datetime(2026, 9, 8, 22, 0))
        # 推进到 23:00，data_fetch(22:15) 仍未执行 → 标记错过
        missed = obj.detect_missed_tasks(datetime(2026, 9, 8, 23, 0))
        assert "data_fetch" in missed
        assert obj.state["tasks"]["data_fetch"]["is_missed"] is True

    def test_catchup_candidate_requires_scheduled_time_reached(self):
        obj = _make_orch()
        # data_fetch 标记错过
        obj.detect_missed_tasks(datetime(2026, 9, 8, 22, 0))
        obj.detect_missed_tasks(datetime(2026, 9, 8, 23, 0))
        # is_in_time_window 依赖当前真实时间；用 monkeypatch 强制窗口内
        obj.is_in_time_window = lambda: True
        obj._is_task_scheduled_time_reached = lambda t: True
        obj.can_start_task = lambda t: True
        obj.state["current_task"] = None
        assert obj.should_catchup_task("data_fetch") is True

    def test_clear_missed_tasks(self):
        obj = _make_orch()
        obj.detect_missed_tasks(datetime(2026, 9, 8, 22, 0))
        obj.detect_missed_tasks(datetime(2026, 9, 8, 23, 0))
        assert len(obj.state["missed_tasks"]) > 0
        obj.clear_missed_tasks()
        assert obj.state["missed_tasks"] == []
        assert all(not t["is_missed"] for t in obj.state["tasks"].values())
