"""
O-24（2026-09-28）编排器「强制标记完成」可观测性单元测试

背景：complete_task() 在任务状态非 IN_PROGRESS 时会「强制标记完成」，原实现既不
校验 result 是否为空、也不补记缺失的 start_time。静默失败的任务因此仍会被计入
「N/N 成功」且无法审计耗时（2026-09-27 周期实测 20 个任务中 4 个 start_time=null）。

本轮改动仅做可观测：空产出记 WARNING + 补记缺失 start_time，不改任何判定语义。
本测试锁定「行为零变化 + 可观测性到位」两件事：

  - result=None / {} / "" 走强制标记 → 记 WARNING，但仍返回 True、status=completed
  - result 非空 → 不记 WARNING（正常路径零噪音）
  - 走 start_task 的正常路径即便 result=None 也不记 WARNING
  - 缺 start_time（键缺失 / 值为 None）→ 补记为 ISO 字符串；已有值不被覆盖

构造实例一律用 __new__ 跳过 __init__ 的状态文件 I/O，并用 stub 替换 _save_state，
日志用内存 recorder 替换模块级 logger —— 全程不写生产状态文件、不写生产日志。
"""

from datetime import datetime

import pytest

from src.core.workflow import orchestrator as orch_mod
from src.core.workflow.orchestrator import (
    IntelligentWorkflowOrchestrator,
    TaskStatus,
    WorkflowStatus,
)

# ───────────────────────────────────────────────────────────────────────────
# 测试替身
# ───────────────────────────────────────────────────────────────────────────


class _RecordingLogger:
    """内存日志 recorder：替代模块级 logger，避免测试写生产 system.log。"""

    def __init__(self):
        self.records = []  # [(level, message), ...]

    def _log(self, level, msg):
        self.records.append((level, str(msg)))

    def debug(self, msg, *a, **k):
        self._log("DEBUG", msg)

    def info(self, msg, *a, **k):
        self._log("INFO", msg)

    def warning(self, msg, *a, **k):
        self._log("WARNING", msg)

    def error(self, msg, *a, **k):
        self._log("ERROR", msg)

    def exception(self, msg, *a, **k):
        self._log("ERROR", msg)

    def warnings_text(self, needle="无产出"):
        return [m for lvl, m in self.records if lvl == "WARNING" and needle in m]


def _new_task(status=TaskStatus.PENDING.value, with_start_time=True):
    t = {
        "status": status,
        "end_time": None,
        "result": None,
        "error": None,
        "retry_count": 0,
        "last_executed_time": None,
        "is_missed": False,
    }
    if with_start_time:
        t["start_time"] = None
    return t


def _make_orch():
    """构造不触碰状态文件的裸实例（同 tests/unit/test_workflow_orchestrator.py）。"""
    obj = IntelligentWorkflowOrchestrator.__new__(IntelligentWorkflowOrchestrator)
    obj.task_order = ["data_fetch", "evaluation", "send_report"]
    obj.task_dependencies = {
        "data_fetch": [],
        "evaluation": ["data_fetch"],
        "send_report": ["evaluation"],
    }
    obj._task_scheduled_times = {}
    obj._state_lock = __import__("threading").RLock()
    obj.task_completion_callback = None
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
        obj.state["tasks"][t] = _new_task()
    # 模拟真实扫描类任务（research_sweep 等）：只入状态表、不入 task_order
    obj.state["tasks"]["research_sweep"] = _new_task(with_start_time=False)
    obj._save_state = lambda: None
    return obj


@pytest.fixture()
def rec(monkeypatch):
    r = _RecordingLogger()
    monkeypatch.setattr(orch_mod, "logger", r)
    return r


# ───────────────────────────────────────────────────────────────────────────
# ① 空产出走强制标记 → WARNING + 行为零变化
# ───────────────────────────────────────────────────────────────────────────
class TestEmptyResultWarns:
    @pytest.mark.parametrize("empty", [None, {}, ""])
    def test_empty_result_force_complete_warns_but_still_completes(self, rec, empty):
        obj = _make_orch()
        # data_fetch 处于 pending → 走「强制标记完成」分支
        assert obj.get_task_status("data_fetch") == TaskStatus.PENDING.value

        ok = obj.complete_task("data_fetch", result=empty)

        # 行为零变化：仍返回 True，仍标记 completed，result 仍原样写入
        assert ok is True
        assert obj.get_task_status("data_fetch") == TaskStatus.COMPLETED.value
        assert obj.state["tasks"]["data_fetch"]["result"] == empty

        warns = rec.warnings_text()
        assert len(warns) == 1
        msg = warns[0]
        assert "强制标记完成但无产出" in msg
        assert "成功摘要的证据强度存疑" in msg
        assert "task=data_fetch" in msg
        assert "status=pending" in msg
        assert f"result_type={type(empty).__name__}" in msg

    def test_non_empty_result_no_warning(self, rec):
        obj = _make_orch()
        assert obj.complete_task("data_fetch", result={"ok": 1}) is True
        assert obj.get_task_status("data_fetch") == TaskStatus.COMPLETED.value
        assert rec.warnings_text() == []

    @pytest.mark.parametrize("nonempty", [{"ok": 1}, "done", 0, False, [1, 2]])
    def test_various_non_empty_results_never_warn(self, rec, nonempty):
        obj = _make_orch()
        assert obj.complete_task("data_fetch", result=nonempty) is True
        assert rec.warnings_text() == []

    def test_normal_in_progress_path_with_none_result_does_not_warn(self, rec):
        """正常路径（start_task → complete_task）即便 result=None 也不告警。"""
        obj = _make_orch()
        assert obj.start_task("data_fetch") is True
        assert obj.get_task_status("data_fetch") == TaskStatus.IN_PROGRESS.value

        assert obj.complete_task("data_fetch", result=None) is True

        assert obj.get_task_status("data_fetch") == TaskStatus.COMPLETED.value
        assert rec.warnings_text() == []  # 零噪音：不污染正常路径


# ───────────────────────────────────────────────────────────────────────────
# ② 补记 start_time
# ───────────────────────────────────────────────────────────────────────────
class TestStartTimeBackfill:
    def test_missing_start_time_key_backfilled_as_iso(self, rec):
        obj = _make_orch()
        assert "start_time" not in obj.state["tasks"]["research_sweep"]

        assert obj.complete_task("research_sweep", result={"scanned": 3}) is True

        st = obj.state["tasks"]["research_sweep"]["start_time"]
        assert isinstance(st, str)
        parsed = datetime.fromisoformat(st)  # ISO 可解析
        assert parsed.tzinfo is not None  # 与 start_task 一致：UTC+8 aware
        assert any("补记 start_time" in m for _lvl, m in rec.records)

    def test_none_start_time_backfilled(self, rec):
        obj = _make_orch()
        obj.state["tasks"]["data_fetch"]["start_time"] = None

        assert obj.complete_task("data_fetch", result={"ok": 1}) is True

        st = obj.state["tasks"]["data_fetch"]["start_time"]
        assert isinstance(st, str)
        assert datetime.fromisoformat(st).tzinfo is not None

    def test_existing_start_time_not_overwritten(self, rec):
        obj = _make_orch()
        fixed = "2026-09-27T22:15:00+08:00"
        obj.state["tasks"]["data_fetch"]["start_time"] = fixed

        assert obj.complete_task("data_fetch", result={"ok": 1}) is True

        assert obj.state["tasks"]["data_fetch"]["start_time"] == fixed
        assert not any("补记 start_time" in m for _lvl, m in rec.records)

    def test_start_task_and_complete_keeps_original_start_time(self, rec):
        """正常路径：start_task 写入的 start_time 在 complete 时保持不变。"""
        obj = _make_orch()
        obj.start_task("data_fetch")
        original = obj.state["tasks"]["data_fetch"]["start_time"]

        obj.complete_task("data_fetch", result={"ok": 1})

        assert obj.state["tasks"]["data_fetch"]["start_time"] == original
        assert not any("补记 start_time" in m for _lvl, m in rec.records)


# ───────────────────────────────────────────────────────────────────────────
# ③ 端到端：扫描类任务（真实断号场景）强制标记完成
# ───────────────────────────────────────────────────────────────────────────
class TestSweepTaskForceComplete:
    def test_sweep_task_empty_result_warns_and_backfills(self, rec):
        obj = _make_orch()
        ok = obj.complete_task("research_sweep")  # result 默认 None

        assert ok is True
        task = obj.state["tasks"]["research_sweep"]
        assert task["status"] == TaskStatus.COMPLETED.value
        assert isinstance(task["start_time"], str)
        assert task["end_time"] is not None
        assert len(rec.warnings_text()) == 1

    def test_sweep_completion_does_not_cascade(self, rec):
        """扫描类任务不在 task_order → 完成时不得级联/提前置 workflow 完成。"""
        obj = _make_orch()
        obj.complete_task("research_sweep", result={"ok": 1})
        assert obj.get_workflow_status() == WorkflowStatus.IDLE.value
