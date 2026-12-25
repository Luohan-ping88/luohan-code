"""任务图单一真源测试（2026-12-25）。

锁死「一份注册表派生全部结构」：主链顺序、编排器状态子集、排序键、依赖图。
任何新增任务只登记 ``TASK_REGISTRY``，漏登记/悬挂依赖必须在启动期硬失败。
"""

from __future__ import annotations

import pytest

from src.app import _task_graph as tg
from src.app._task_graph import (
    MAIN_CHAIN_KEYS,
    REGISTRY_BY_KEY,
    TASK_DEPS,
    TASK_REGISTRY,
    TaskGraphError,
    build_dependencies,
    build_expected_order,
    orchestrator_state_tasks,
    validate_task_graph,
)

# 独立契约锁：主链 16 步（不经由被测模块自身的常量推导）。
CORE_CHAIN = [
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
    "send_report",
]


class TestRegistry:
    def test_registry_keys_are_unique(self):
        keys = [spec.key for spec in TASK_REGISTRY]
        assert len(keys) == len(set(keys))

    def test_every_chain_task_is_registered(self):
        assert [k for k in CORE_CHAIN if k not in REGISTRY_BY_KEY] == []

    def test_main_chain_is_exactly_core_16_in_order(self):
        assert list(MAIN_CHAIN_KEYS) == CORE_CHAIN

    def test_registry_handlers_are_distinct_method_names(self):
        handlers = [spec.handler for spec in TASK_REGISTRY]
        assert len(handlers) == len(set(handlers))
        assert all(h.startswith("task_") for h in handlers)


class TestDependencyGraph:
    def test_every_dep_key_and_target_is_registered(self):
        unknown = [k for k in TASK_DEPS if k not in REGISTRY_BY_KEY]
        dangling = [(k, d) for k, ds in TASK_DEPS.items() for d in ds if d not in REGISTRY_BY_KEY]
        assert unknown == []
        assert dangling == []

    def test_dependencies_filter_inactive_tasks(self):
        deps = build_dependencies(["data_fetch", "reconcile_archive"])
        assert deps == {"data_fetch": [], "reconcile_archive": ["data_fetch"]}

    def test_every_registered_task_has_dependency_entry(self):
        # 漏写依赖会退化为「根任务」被提前执行 → 必须显式登记（可为空）。
        assert [s.key for s in TASK_REGISTRY if s.key not in TASK_DEPS] == []


class TestExpectedOrder:
    def test_review_after_data_goes_second(self):
        order = build_expected_order(review_first=True)
        assert order[0] == "data_fetch"
        assert order[1] == "continuous_review"

    def test_review_legacy_position_is_before_send_report(self):
        order = build_expected_order(review_first=False)
        assert order[-1] == "send_report"
        assert order[-2] == "continuous_review"

    def test_order_covers_whole_core_chain(self):
        order = build_expected_order(review_first=True)
        assert [t for t in order if t != "continuous_review"] == CORE_CHAIN

    def test_env_switch_drives_position(self, monkeypatch):
        monkeypatch.setenv("PL5_REVIEW_AFTER_DATA", "0")
        assert build_expected_order()[-2] == "continuous_review"
        monkeypatch.setenv("PL5_REVIEW_AFTER_DATA", "1")
        assert build_expected_order()[1] == "continuous_review"


class TestOrchestratorStateSubset:
    def test_excludes_externally_scheduled_tasks(self):
        subset = orchestrator_state_tasks()
        assert subset == [
            t
            for t in CORE_CHAIN
            if t not in {"data_fetch", "evaluation", "optimization", "training", "send_report"}
        ]
        assert len(subset) == 11


class TestSelfCheck:
    def test_clean_graph_passes(self):
        validate_task_graph(CORE_CHAIN)

    def test_unregistered_active_task_is_rejected(self):
        with pytest.raises(TaskGraphError, match="运行时主链任务未登记: ghost_task"):
            validate_task_graph([*CORE_CHAIN, "ghost_task"])

    def test_dangling_dependency_is_rejected(self, monkeypatch):
        monkeypatch.setitem(TASK_DEPS, "data_fetch", ("ghost_dep",))
        with pytest.raises(TaskGraphError, match="依赖目标未登记"):
            validate_task_graph()

    def test_unregistered_dep_key_is_rejected(self, monkeypatch):
        monkeypatch.setitem(TASK_DEPS, "ghost_key", ())
        with pytest.raises(TaskGraphError, match="依赖图键未登记: ghost_key"):
            validate_task_graph()

    def test_duplicate_registry_entries_are_rejected(self, monkeypatch):
        monkeypatch.setattr(tg, "TASK_REGISTRY", (*tg.TASK_REGISTRY, tg.TASK_REGISTRY[0]))
        with pytest.raises(TaskGraphError, match="注册表重复任务"):
            validate_task_graph()
