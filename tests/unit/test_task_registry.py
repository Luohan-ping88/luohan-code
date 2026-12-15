"""主链任务注册表单测。

覆盖 2026-12-15 架构重构引入的 ``src/app/scheduler/task_registry.py``：
  * 注册表/主链/门控/依赖图之间的引用完整性（防止新增任务时漏登记 handler 或依赖）；
  * 门控严格性（``is True``）与默认值语义（历史行为必须逐项保持）；
  * 装配顺序不变量（这些顺序若被破坏会直接导致生产事故，故用测试锁死）；
  * 依赖图按「当前链」过滤（避免配置关闭的任务造成永久阻断）。

这些用例不实例化 AutoSchedulerV8（不读 runtime 状态、不建目录），毫秒级可跑。
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from src.app.scheduler.task_registry import (
    GATED_TASKS,
    MAIN_CHAIN,
    TASK_DEPENDENCY_MAP,
    TASK_REGISTRY,
    assemble_main_chain,
    gate_enabled,
    resolve_active_dependencies,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
SCHEDULER_CONFIG = REPO_ROOT / "config" / "scheduler_config_v8.json"


def _real_config() -> dict:
    return json.loads(SCHEDULER_CONFIG.read_text(encoding="utf-8"))


# ───────────────────────── 引用完整性 ─────────────────────────


def test_registry_keys_are_unique_and_handlers_named():
    keys = [k for k, _d, _h in TASK_REGISTRY]
    assert len(keys) == len(set(keys)), "任务键重复"
    assert all(h.startswith("task_") for _k, _d, h in TASK_REGISTRY)
    assert all(display.strip() for _k, display, _h in TASK_REGISTRY)


def test_main_chain_and_gates_reference_registered_tasks():
    keys = {k for k, _d, _h in TASK_REGISTRY}
    assert set(MAIN_CHAIN) <= keys, f"主链含未注册任务: {set(MAIN_CHAIN) - keys}"
    assert len(MAIN_CHAIN) == len(set(MAIN_CHAIN)), "主链骨架有重复任务"
    for gate in GATED_TASKS:
        assert gate.task in keys, f"门控任务未注册: {gate.task}"
        assert gate.task not in MAIN_CHAIN, f"门控任务不应出现在固定骨架: {gate.task}"
        if gate.placement in ("before", "after"):
            assert gate.anchor in MAIN_CHAIN, f"{gate.task} 锚点不在骨架内: {gate.anchor}"
        assert gate.placement in ("append", "before", "after")


def test_dependency_graph_only_references_registered_tasks():
    keys = {k for k, _d, _h in TASK_REGISTRY}
    for task, deps in TASK_DEPENDENCY_MAP.items():
        assert task in keys, f"依赖图含未注册任务: {task}"
        assert set(deps) <= keys, f"{task} 依赖未注册任务: {set(deps) - keys}"


# ───────────────────────── 门控语义 ─────────────────────────


def test_strict_gate_rejects_truthy_non_bool():
    """严格门控必须只认布尔 True（字符串 'true' 视为关闭，失败关闭原则）。"""
    gate = next(g for g in GATED_TASKS if g.task == "process_monitor")
    assert gate.strict is True
    assert gate_enabled(gate, {"process_monitor": {"enabled": True}}) is True
    assert gate_enabled(gate, {"process_monitor": {"enabled": "true"}}) is False
    assert gate_enabled(gate, {"process_monitor": {"enabled": 1}}) is False
    assert gate_enabled(gate, {}) is False, "缺段时应使用默认值 False"


def test_non_strict_gate_accepts_truthy_and_default():
    gate = next(g for g in GATED_TASKS if g.task == "signal_gate_sweep")
    assert gate_enabled(gate, {"signal_gate": {"enabled": "yes"}}) is True
    assert gate_enabled(gate, {}) is False


def test_defaults_true_gates_follow_missing_section():
    """learning_contract 等历史默认开启的任务，缺段时必须保持挂链。"""
    for task in (
        "learning_artifact_sweep",
        "lockbox_sweep",
        "learning_contract",
        "supervisor_sweep",
        "auto_action_sweep",
        "observability_center_sweep",
    ):
        gate = next(g for g in GATED_TASKS if g.task == task)
        assert gate.default is True, task
        assert gate_enabled(gate, {}) is True, f"{task} 缺段时应默认开启"


# ───────────────────────── 装配不变量 ─────────────────────────


def test_real_config_chain_keeps_critical_ordering():
    chain, _ = assemble_main_chain(_real_config())

    assert len(chain) == len(set(chain)), "主链出现重复任务"
    # 骨架相对次序不得被门控任务打乱
    assert [t for t in chain if t in MAIN_CHAIN] == list(MAIN_CHAIN)
    # 过程监控锚 data_fetch+1；复盘必须晚于对账（历史事故：插到对账前 → 伪报命中率崩塌）
    assert chain.index("process_monitor") == chain.index("data_fetch") + 1
    assert chain.index("continuous_review") > chain.index("reconcile_archive")
    # 交付优先：扫描/观测任务不得抢在 send_report 之前
    assert chain.index("research_sweep") < chain.index("send_report")
    assert chain.index("observability_center_sweep") == len(chain) - 1


def test_disabled_gate_is_removed_and_assembly_is_idempotent():
    cfg = _real_config()
    cfg["research_sweep"] = {"enabled": False}
    cfg["continuous_review"] = {"enabled": False}
    chain, _ = assemble_main_chain(cfg)
    assert "research_sweep" not in chain
    assert "continuous_review" not in chain
    # 重复装配（等价于历史上 else 分支 remove）结果稳定
    again, _ = assemble_main_chain(cfg)
    assert again == chain


def test_continuous_review_env_switch_restores_legacy_anchor():
    cfg = _real_config()
    cfg["continuous_review"] = {"enabled": True}

    new_chain, _ = assemble_main_chain(cfg, environ={"PL5_REVIEW_AFTER_DATA": "1"})
    legacy_chain, _ = assemble_main_chain(cfg, environ={"PL5_REVIEW_AFTER_DATA": "0"})

    assert new_chain.index("continuous_review") > new_chain.index("reconcile_archive")
    assert legacy_chain.index("continuous_review") < legacy_chain.index("send_report")
    assert "continuous_review" not in MAIN_CHAIN


def test_missing_anchor_falls_back_to_append():
    gate_kwargs = dict(
        task="signal_gate_sweep",
        config_key="signal_gate",
        default=True,
        strict=False,
        placement="after",
        anchor="not_exists_anchor",
    )
    from src.app.scheduler.task_registry import ChainGate

    chain, gates = assemble_main_chain(
        {"signal_gate": {"enabled": True}},
        base=("data_fetch",),
        gates=(ChainGate(**gate_kwargs),),
    )
    assert chain == ["data_fetch", "signal_gate_sweep"]
    assert len(gates) == 1


# ───────────────────────── 依赖过滤 ─────────────────────────


def test_resolve_active_dependencies_filters_out_of_chain():
    deps = resolve_active_dependencies(["data_fetch", "evaluation"])
    assert deps["evaluation"] == ["data_fetch"]
    assert list(deps) == ["data_fetch", "evaluation"]
    # observability 依赖 supervisor 等；若这些任务不在链内，必须被过滤掉
    only_oc = resolve_active_dependencies(["observability_center_sweep"])
    assert only_oc["observability_center_sweep"] == []


@pytest.mark.parametrize("gate", GATED_TASKS, ids=lambda g: g.task)
def test_every_gate_has_log_text(gate):
    assert gate.log_tag and gate.log_msg, f"{gate.task} 缺少挂链日志文案"
