"""O-109 回归锁：task_self_evolve 必须接 orchestrator 状态机。

背景（2026-10-26 实测）
--------------------
`task_self_evolve()` 是主链唯一未调用 `orchestrator.start_task()/complete_task()`
的任务：日志 `✓ self_evolve: SUCCESS`、`[OPERATION_SUCCESS] TASK_SCHEDULE` 均成功，
但 `workflow_state.tasks['self_evolve']` 恒为全空 pending。H7 引入的
`orchestrator.finalize_cycle()` 把 pending 计入 not_completed，于是出现
`completed=25/26 pending_or_failed=['self_evolve']` → `workflow_status=failed`
的整周期结构性假红。

本测试锁定三件事（改坏任何一条即红）：
  1. 成功路径：任务状态落 completed，且 result 非空（避免 O-24「无产出」告警）；
  2. 异常路径：不得留下「全空 pending」幽灵——必须落 error（failed 或 pending+error）；
  3. 故障隔离语义不变：无论成功/异常，函数恒返回 True。

构造实例一律用 __new__ 跳过重型 __init__（与 test_scheduler_chain.py 同约定），
`_save_state` 用 stub 替换，绝不触碰生产状态文件。
"""

from __future__ import annotations

import pytest

from src.app.auto_scheduler_v8 import AutoSchedulerV8
from src.core.workflow.orchestrator import (
    IntelligentWorkflowOrchestrator,
    TaskStatus,
)


def _bare_orchestrator():
    """不触碰状态文件的裸编排器；self_evolve 无依赖，can_start_task 恒 True。"""
    obj = IntelligentWorkflowOrchestrator.__new__(IntelligentWorkflowOrchestrator)
    obj.task_order = ["training", "self_evolve", "incremental_training"]
    obj.task_dependencies = {"incremental_training": ["training"]}
    obj._task_scheduled_times = {}
    obj._state_lock = __import__("threading").RLock()
    obj.task_completion_callback = None
    obj.state = {
        "workflow_status": "idle",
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
    obj._save_state = lambda: None
    return obj


def _bare_scheduler():
    obj = AutoSchedulerV8.__new__(AutoSchedulerV8)
    obj.orchestrator = _bare_orchestrator()
    obj.workflow_enabled = True
    obj.current_status = {}
    obj.log_status = lambda *_a, **_k: None
    obj.save_current_status = lambda: None
    return obj


@pytest.fixture
def sched(monkeypatch):
    """挂好桩的调度器：`run_self_evolution` 与知识简报均打桩，零副作用。"""
    import src.core.adaptive.integration as _integ
    import src.core.self_learning as _sl

    obj = _bare_scheduler()

    monkeypatch.setattr(
        _integ,
        "run_self_evolution",
        lambda: {
            "status": "SUCCESS",
            "report": {
                "drift_level": "stable",
                "learning_mode": "normal",
                "strategy": "rfe_features",
                "module_status": {"drift": "ok"},
            },
        },
        raising=True,
    )
    monkeypatch.setattr(
        _sl.SelfLearningSystem,
        "generate_knowledge_brief",
        lambda self: {"conclusions": [1, 2], "changepoint": {}},
        raising=True,
    )
    return obj


class TestO109SelfEvolveStateWiring:
    def test_success_path_marks_completed_with_result(self, sched):
        assert sched.task_self_evolve() is True  # 故障隔离语义：恒 True

        entry = sched.orchestrator.state["tasks"]["self_evolve"]
        assert entry["status"] == TaskStatus.COMPLETED.value
        assert entry["start_time"] is not None  # 走过 start_task，非占位置
        assert entry["start_time_synthesized"] is False
        assert entry["end_time"] is not None
        # O-24：result 为空会让「成功摘要」证据强度存疑
        assert entry["result"], "complete_task 必须带产出摘要"
        assert entry["result"]["status"] == "SUCCESS"
        assert entry["result"]["drift_level"] == "stable"

    def test_exception_path_leaves_no_ghost_pending(self, sched, monkeypatch):
        import src.core.adaptive.integration as _integ

        def _boom():
            raise RuntimeError("特征重建崩溃(测试注入)")

        monkeypatch.setattr(_integ, "run_self_evolution", _boom, raising=True)

        assert sched.task_self_evolve() is True  # 异常仍不阻断日循环

        entry = sched.orchestrator.state["tasks"]["self_evolve"]
        # 关键：不得回到「全空 pending」（status=pending 且 error=None）
        assert not (
            entry["status"] == TaskStatus.PENDING.value and entry["error"] is None
        ), "异常路径不得留下无法归因的幽灵 pending"
        assert entry["error"] is not None
        assert "非阻断" in str(entry["error"])

    def test_no_orchestrator_is_noop(self, sched):
        """编排器关闭时不得抛异常（workflow_enabled=False 的老路径）。"""
        sched.workflow_enabled = False
        assert sched.task_self_evolve() is True
