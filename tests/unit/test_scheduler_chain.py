"""Task-04 调度链回归：任务注册顺序 + 依赖门控（SDD IN-04 / Gate 3）。

覆盖：
  - AutoSchedulerV8._register_custom_tasks 主链任务顺序与 task_order 注入（X-04 运行锁区段不触碰）
  - IntelligentWorkflowOrchestrator 真实 task_order / task_dependencies 的拓扑一致性
  - 依赖门控：未满足依赖不可启动、完成后级联解锁

构造实例一律用 __new__ 跳过重型 __init__（与 test_workflow_orchestrator.py 同约定），
仅注入必要属性，_save_state 用 stub 替换，绝不触碰生产状态文件。
"""

from datetime import datetime

import pytest

from src.app.auto_scheduler_v8 import AutoSchedulerV8
from src.core.workflow.orchestrator import (
    IntelligentWorkflowOrchestrator,
    TaskStatus,
)


# 与 orchestrator.py __init__ 中真实实例属性保持一致（task_order / task_dependencies
# 为实例属性，非类属性；此处按源码锁定，避免依赖 __init__ 的磁盘 I/O）。
_REAL_TASK_ORDER = [
    "data_fetch",
    "evaluation",
    "optimization",
    "training",
    "incremental_training",
    "first_prediction_verification",
    "second_prediction_verification",
    "third_prediction_verification",
    "deep_strategy_optimization",
    "prediction_preview",
    "final_prediction",
    "final_prediction_verification",
    "pre_sale_prediction",
    "send_report",
]
_REAL_TASK_DEPS = {
    "data_fetch": [],
    "evaluation": ["data_fetch"],
    "optimization": ["evaluation"],
    "training": ["optimization"],
    "incremental_training": ["training"],
    "extra_training": ["training"],
    "first_prediction_verification": ["incremental_training"],
    "second_prediction_verification": ["first_prediction_verification"],
    "third_prediction_verification": ["second_prediction_verification"],
    "deep_strategy_optimization": ["third_prediction_verification"],
    "prediction_preview": ["deep_strategy_optimization"],
    "final_prediction": ["prediction_preview"],
    "final_prediction_verification": ["final_prediction"],
    "pre_sale_prediction": ["final_prediction_verification"],
    "send_report": ["pre_sale_prediction"],
    "hyperparameter_tune": ["training"],
    "ensemble_refine": ["training"],
    "auto_learn_task": [],
    "strategy_selection": [],
    "ga_optimizer": ["evaluation"],
    "sa_optimizer": ["evaluation"],
    "full_training": [],
}


def _bare_orchestrator():
    """不触碰状态文件的裸 IntelligentWorkflowOrchestrator。"""
    obj = IntelligentWorkflowOrchestrator.__new__(IntelligentWorkflowOrchestrator)
    obj.task_order = list(_REAL_TASK_ORDER)
    obj.task_dependencies = dict(_REAL_TASK_DEPS)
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
    """跳过重型 __init__ 的 AutoSchedulerV8 实例，仅挂载链测试所需最小属性。"""
    import json
    from pathlib import Path

    obj = AutoSchedulerV8.__new__(AutoSchedulerV8)
    obj.orchestrator = _bare_orchestrator()
    # 【2026-12-15】_register_custom_tasks 的排序基准改为 assemble_main_chain(self.config)
    # （与 run_full_pipeline 同一真源），故必须注入 config。此处读真实调度配置，
    # 保证测试覆盖生产口径（含 config 门控任务）。
    obj.config = json.loads(
        (Path(__file__).resolve().parents[2] / "config" / "scheduler_config_v8.json").read_text(
            encoding="utf-8"
        )
    )
    return obj


EXPECTED_MAIN_CHAIN = [
    "reconcile_archive",
    "self_evolve",
    "incremental_training",
    "first_prediction_verification",
    "second_prediction_verification",
    "third_prediction_verification",
    "deep_strategy_optimization",
    "prediction_preview",
    "final_prediction",
    "final_prediction_verification",
    "pre_sale_prediction",
]


class TestRegistrationOrder:
    def test_main_chain_tasks_constant(self):
        # _register_custom_tasks 反射主链定义；extra_tasks 已清空，二者相等
        sched = _bare_scheduler()
        sched._register_custom_tasks()
        assert sched._custom_tasks == EXPECTED_MAIN_CHAIN

    def test_custom_tasks_injected_into_task_order_in_order(self):
        sched = _bare_scheduler()
        sched._register_custom_tasks()
        order = sched.orchestrator.task_order
        # 主链 custom 任务按定义顺序出现在 task_order 中
        idx = [order.index(t) for t in sched._custom_tasks]
        assert idx == sorted(idx)
        # reconcile_archive / self_evolve 必须排在 incremental_training 之前
        assert order.index("reconcile_archive") < order.index("incremental_training")
        assert order.index("self_evolve") < order.index("incremental_training")

    def test_reconcile_archive_sorted_right_after_data_fetch(self):
        # expected_order 将 reconcile_archive 置于 data_fetch 之后（索引 1），
        # sort_key 据此排序；continuous_review 从未注册故不影响实际顺序
        sched = _bare_scheduler()
        sched._register_custom_tasks()
        order = sched.orchestrator.task_order
        assert order.index("reconcile_archive") == order.index("data_fetch") + 1
        assert order.index("reconcile_archive") < order.index("evaluation")


class TestDependencyTopology:
    def test_task_order_topologically_consistent(self):
        orch = _bare_orchestrator()
        order = orch.task_order
        pos = {t: i for i, t in enumerate(order)}
        for task, deps in orch.task_dependencies.items():
            if task not in pos:  # 任务未注册到 task_order（如 extra_training）→ 跳过
                continue
            for dep in deps:
                if dep in pos:  # 仅校验已注册任务的依赖顺序
                    assert pos[dep] < pos[task], f"依赖 {dep} 必须排在 {task} 之前"

    def test_unknown_dependency_skipped_without_error(self):
        # task_dependencies 含未在 task_order 的任务（extra_training / hyperparameter_tune 等）
        # 拓扑校验应跳过这些未注册任务/依赖而不报错
        orch = _bare_orchestrator()
        order = orch.task_order
        pos = {t: i for i, t in enumerate(order)}
        for task, deps in orch.task_dependencies.items():
            if task not in pos:
                continue
            for dep in deps:
                if dep in pos:
                    assert pos[dep] < pos[task]


class TestDependencyGating:
    def test_cannot_start_without_dependency(self):
        orch = _bare_orchestrator()
        assert orch.can_start_task("data_fetch") is True
        assert orch.can_start_task("evaluation") is False
        assert orch.can_start_task("incremental_training") is False
        assert orch.can_start_task("send_report") is False

    def test_deep_chain_cascade_unlock(self):
        orch = _bare_orchestrator()
        orch.complete_task("data_fetch")
        assert orch.can_start_task("evaluation") is True
        orch.complete_task("evaluation")
        orch.complete_task("optimization")
        orch.complete_task("training")
        assert orch.can_start_task("incremental_training") is True
        orch.complete_task("incremental_training")
        assert orch.can_start_task("first_prediction_verification") is True
        orch.complete_task("first_prediction_verification")
        assert orch.can_start_task("second_prediction_verification") is True


class TestChainStateSync:
    """【2026-09-18 sweep 注册时序修复】custom_tasks 补登记进编排器状态表。

    修因：research_sweep / signal_gate_sweep / horizon_drift_sweep 只在
    _build_task_map 中动态插入 custom_tasks（晚于 _register_custom_tasks），
    从未进过 orchestrator.state["tasks"]，其处理器结束时的 complete_task
    每周期固定打 3 条「任务不存在」ERROR（纯噪声）。
    """

    _CHAIN_WITH_SWEEPS = [
        "data_fetch",
        "reconcile_archive",
        "evaluation",
        "optimization",
        "training",
        "self_evolve",
        "incremental_training",
        "first_prediction_verification",
        "second_prediction_verification",
        "third_prediction_verification",
        "deep_strategy_optimization",
        "prediction_preview",
        "final_prediction",
        "final_prediction_verification",
        "pre_sale_prediction",
        "research_sweep",
        "signal_gate_sweep",
        "horizon_drift_sweep",
        "process_monitor",
        "lateral_supply",
        "send_report",
    ]

    def _sched_with_sweeps(self):
        sched = _bare_scheduler()
        sched.workflow_enabled = True
        sched.custom_tasks = list(self._CHAIN_WITH_SWEEPS)
        return sched

    def test_sync_registers_sweeps_into_state_not_task_order(self):
        sched = self._sched_with_sweeps()
        order_before = list(sched.orchestrator.task_order)
        sched._sync_chain_tasks_into_orchestrator_state()
        for t in ("research_sweep", "signal_gate_sweep", "horizon_drift_sweep"):
            assert t in sched.orchestrator.state["tasks"]
            # 关键：只入状态表，不入 task_order（否则智能依赖编排回调链会提前触发扫描）
            assert t not in sched.orchestrator.task_order
        assert sched.orchestrator.task_order == order_before

    def test_sync_is_idempotent(self):
        sched = self._sched_with_sweeps()
        sched._sync_chain_tasks_into_orchestrator_state()
        snap = {
            t: dict(v) for t, v in sched.orchestrator.state["tasks"].items()
        }
        sched._sync_chain_tasks_into_orchestrator_state()
        assert sched.orchestrator.state["tasks"] == snap

    def test_sweep_complete_no_error_and_no_premature_workflow_complete(self):
        sched = self._sched_with_sweeps()
        sched._sync_chain_tasks_into_orchestrator_state()
        orch = sched.orchestrator
        fired = []
        orch.task_completion_callback = fired.append

        # 主链核心任务完成到 pre_sale_prediction（send_report 尚未执行）
        core_done = [t for t in orch.task_order if t != "send_report"]
        for t in core_done:
            assert orch.complete_task(t)
        # 实际链路：主链在 send_report 之前执行扫描，扫描完成必须能落账（返回 True）
        fired_before = len(fired)
        assert orch.complete_task("research_sweep") is True
        assert orch.complete_task("signal_gate_sweep") is True
        assert orch.complete_task("horizon_drift_sweep") is True
        assert orch.get_task_status("research_sweep") == TaskStatus.COMPLETED.value
        # 关键行为 1：扫描完成不得把 workflow_status 提前置为 completed
        assert orch.state["workflow_status"] != TaskStatus.COMPLETED.value
        # 关键行为 2：扫描完成不得新增回调级联（pre_sale_prediction 完成时触发的
        # send_report 回调属正常级联；扫描自身完成只落账、不触发）
        assert len(fired) == fired_before
        # send_report 完成后工作流才真正完成
        assert orch.complete_task("send_report") is True
        assert orch.state["workflow_status"] == TaskStatus.COMPLETED.value

    def test_sync_noop_without_orchestrator(self):
        # _test_taskmap_selfcheck.py 的 stub 仅含 logger/config —— 必须可安全空转
        sched = AutoSchedulerV8.__new__(AutoSchedulerV8)
        sched.custom_tasks = list(self._CHAIN_WITH_SWEEPS)
        sched._sync_chain_tasks_into_orchestrator_state()  # 不抛异常即通过
