"""任务图单一真源（2026-12-25 收口）。

历史问题：同一条主链在 ``auto_scheduler_v8.py`` 里存在 5 份副本：

1. ``_register_custom_tasks.main_chain_tasks``（编排器状态登记子集，11 步）
2. ``_register_custom_tasks.expected_order``（orchestrator.task_order 排序键，16 步）
3. ``_build_task_map.custom_tasks``（主链执行顺序，16 步）
4. ``_build_task_dependencies.deps``（依赖图，键与目标各自一份名单）
5. 模块级 ``TASK_DEPENDENCIES``（5 条旧依赖，**零引用**，已删除）

任一处漏登记 → ``task_handler is None → SKIPPED``，静默阻断下游。现以本模块的
``TASK_REGISTRY`` 为唯一真源派生上述结构，并在 ``_build_task_map`` 末尾做漏登记自检。

本模块只含纯数据与纯函数，不导入调度器，避免循环依赖。
"""

from __future__ import annotations

import os
from collections.abc import Iterable
from dataclasses import dataclass


class TaskGraphError(RuntimeError):
    """任务图漏登记/悬挂依赖：启动期硬失败，禁止静默跳链。"""


@dataclass(frozen=True)
class TaskSpec:
    """单个任务的注册信息。"""

    key: str
    display: str
    handler: str


# ── 唯一真源：任务名 → (显示名, 处理器方法名) ──────────────────────────────
# 顺序即「全可选任务都关闭时」的主链执行顺序（前 16 项）。
TASK_REGISTRY: tuple[TaskSpec, ...] = (
    TaskSpec("data_fetch", "任务1:  数据获取", "task_fetch_data"),
    TaskSpec("reconcile_archive", "任务1b: 预测对账归档", "task_reconcile_archive"),
    TaskSpec("learning_digest", "任务1c: 学习经验纪要(四步对账)", "task_learning_digest"),
    TaskSpec("evaluation", "任务2:  评估分析", "task_evaluate"),
    TaskSpec("optimization", "任务3:  策略优化", "task_optimize"),
    TaskSpec("training", "任务4:  深度训练", "task_train"),
    TaskSpec("self_evolve", "任务4b: 自进化分析", "task_self_evolve"),
    TaskSpec("incremental_training", "任务5/7/8: 增量训练", "task_incremental_train"),
    TaskSpec("first_prediction_verification", "任务6:  首次预测验证", "task_first_prediction_verification"),
    TaskSpec("second_prediction_verification", "任务6b: 二次预测验证", "task_second_prediction_verification"),
    TaskSpec("third_prediction_verification", "任务6c: 三次预测验证", "task_third_prediction_verification"),
    TaskSpec("deep_strategy_optimization", "任务9:  深度策略优化", "task_deep_strategy_optimization"),
    TaskSpec("prediction_preview", "任务10: 预测预生成", "task_prediction_preview"),
    TaskSpec("final_prediction", "任务11: 最终预测", "task_final_prediction"),
    TaskSpec("final_prediction_verification", "任务12: 最终预测验证", "task_final_prediction_verification"),
    TaskSpec("pre_sale_prediction", "任务13: 售前最终预测", "task_pre_sale_prediction"),
    TaskSpec("send_report", "任务14: 发送报告", "task_send_report"),
    TaskSpec("research_sweep", "任务15: 科研主轴扫描", "task_research_sweep"),
    TaskSpec("continuous_review", "任务15b: 自动化复盘迭代", "task_continuous_review"),
    TaskSpec("signal_gate_sweep", "任务16: 逐期信号门控扫描", "task_signal_gate_sweep"),
    TaskSpec("horizon_drift_sweep", "任务17: 多视界分布漂移扫描", "task_horizon_drift_sweep"),
    TaskSpec("process_monitor", "任务18: 过程监控证据产出", "task_process_monitor"),
    TaskSpec("lateral_supply", "任务19: 侧边界供给裁决(影子)", "task_lateral_supply_sweep"),
    TaskSpec("oc_decision_sweep", "任务20: OC可决策面扫描(影子)", "task_oc_decision_sweep"),
    TaskSpec("direction_admission_shadow", "任务21: 方向卡准入影子对照(M2)", "task_direction_admission_shadow"),
    TaskSpec("learning_artifact_sweep", "任务22: 学习产物观测(OC)", "task_learning_artifact_sweep"),
    TaskSpec("learning_contract", "任务23: 统一学习契约", "task_learning_contract"),
    TaskSpec("observability_center_sweep", "任务24: 可观测中心统一快照", "task_observability_center_sweep"),
    TaskSpec("lockbox_sweep", "任务27: 锁箱同步与评估", "task_lockbox_sweep"),
    TaskSpec("signal_pool", "任务25: 信号经验池(不判噪声)", "task_signal_pool"),
    TaskSpec("param_bank", "任务26: 模型参数库(MoE稀疏启用)", "task_param_bank"),
    TaskSpec("supervisor_sweep", "任务28: 六维监督子系统", "task_supervisor_sweep"),
    TaskSpec("auto_action_sweep", "任务29: 闭环监督动作仲裁与执行", "task_auto_action_sweep"),
    # 【2027-01-02 立项】和尾形态学链（专有模型·辅助信号）。默认关闭，
    # 由 config/hewei_chain.yaml 的 enabled 决定是否挂链（见 _build_task_map）。
    TaskSpec("hewei_chain", "任务30: 和尾形态学链(辅助信号)", "task_hewei_chain"),
)

REGISTRY_BY_KEY: dict[str, TaskSpec] = {spec.key: spec for spec in TASK_REGISTRY}

# 主链 16 步：无条件核心链路（run_full_pipeline 严格按此顺序执行）。
MAIN_CHAIN_KEYS: tuple[str, ...] = (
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
)

# 编排器状态表登记子集（历史语义）：data_fetch/evaluation/optimization/training/send_report
# 由时间调度驱动，不进入 orchestrator.task_order。
_EXTERNALLY_SCHEDULED = frozenset({"data_fetch", "evaluation", "optimization", "training", "send_report"})

# ── 唯一依赖图 ────────────────────────────────────────────────────────────
# 设计：核心链严格串行；扫描/观测任务挂在交付之后或作为叶子，不阻塞 send_report；
# learning_contract 依赖本周期关键证据。运行时按 custom_tasks 过滤缺失任务。
TASK_DEPS: dict[str, tuple[str, ...]] = {
    "data_fetch": (),
    "process_monitor": ("data_fetch",),
    "continuous_review": ("data_fetch",),
    "reconcile_archive": ("data_fetch",),
    "learning_digest": ("reconcile_archive",),
    "evaluation": ("data_fetch", "reconcile_archive"),
    "optimization": ("evaluation",),
    "training": ("optimization",),
    "self_evolve": ("training",),
    "incremental_training": ("self_evolve",),
    "first_prediction_verification": ("incremental_training",),
    "second_prediction_verification": ("first_prediction_verification",),
    "third_prediction_verification": ("second_prediction_verification",),
    "deep_strategy_optimization": ("third_prediction_verification",),
    "prediction_preview": ("deep_strategy_optimization",),
    "final_prediction": ("prediction_preview",),
    "final_prediction_verification": ("final_prediction",),
    "pre_sale_prediction": ("final_prediction_verification",),
    # 交付优先：扫描任务即使失败也不阻断邮件。
    "send_report": ("pre_sale_prediction",),
    "research_sweep": ("pre_sale_prediction",),
    "signal_gate_sweep": ("send_report",),
    "horizon_drift_sweep": ("signal_gate_sweep",),
    "lateral_supply": ("signal_gate_sweep",),
    "oc_decision_sweep": ("horizon_drift_sweep",),
    "direction_admission_shadow": ("oc_decision_sweep",),
    "learning_artifact_sweep": ("send_report",),
    "lockbox_sweep": ("send_report",),
    "supervisor_sweep": ("send_report",),
    "auto_action_sweep": ("supervisor_sweep",),
    "learning_contract": ("self_evolve", "evaluation"),
    # OC 须晚于两份监督任务（否则 O-111② 结构性恒 False）。
    "observability_center_sweep": ("send_report", "supervisor_sweep", "auto_action_sweep"),
    "signal_pool": ("observability_center_sweep",),
    "param_bank": ("signal_pool",),
    # 和尾形态学链：辅助信号，交付之后执行；失败不阻断邮件。
    "hewei_chain": ("send_report",),
}


def review_after_data() -> bool:
    """复盘是否前置到 reconcile_archive 之后（默认是；``PL5_REVIEW_AFTER_DATA=0`` 回退）。"""
    return os.environ.get("PL5_REVIEW_AFTER_DATA", "1").strip().lower() in (
        "1",
        "true",
        "yes",
        "on",
    )


def orchestrator_state_tasks() -> list[str]:
    """编排器状态表注册子集：主链去掉外部调度驱动的 5 步。"""
    return [k for k in MAIN_CHAIN_KEYS if k not in _EXTERNALLY_SCHEDULED]


def build_expected_order(review_first: bool | None = None) -> list[str]:
    """orchestrator.task_order 的排序键：主链 16 步 + 复盘任务。

    复盘位置必须与 ``_build_task_map`` 的插入位置一致（同一开关），否则排序键
    取不到该键会把它甩到末尾，前移失效。
    """
    if review_first is None:
        review_first = review_after_data()
    order = list(MAIN_CHAIN_KEYS)
    if "continuous_review" not in order:
        if review_first:
            order.insert(1, "continuous_review")  # data_fetch 之后
        else:
            order.insert(len(order) - 1, "continuous_review")  # send_report 之前
    return order


def build_dependencies(active_tasks: Iterable[str]) -> dict[str, list[str]]:
    """按当前主链过滤依赖图（配置关闭的任务不进入图，避免永久阻断）。"""
    active = list(active_tasks)
    active_set = set(active)
    return {task: [d for d in TASK_DEPS.get(task, ()) if d in active_set] for task in active}


def validate_task_graph(active_tasks: Iterable[str] | None = None) -> None:
    """漏登记自检：注册表唯一、主链/依赖/运行时任务全部可解析。

    Raises:
        TaskGraphError: 任一不变量被破坏（启动期硬失败，禁止静默跳链）。
    """
    problems: list[str] = []

    keys = [spec.key for spec in TASK_REGISTRY]
    duplicates = sorted({k for k in keys if keys.count(k) > 1})
    if duplicates:
        problems.append(f"注册表重复任务: {duplicates}")

    for key in MAIN_CHAIN_KEYS:
        if key not in REGISTRY_BY_KEY:
            problems.append(f"主链任务未登记: {key}")

    for key, deps in TASK_DEPS.items():
        if key not in REGISTRY_BY_KEY:
            problems.append(f"依赖图键未登记: {key}")
        for dep in deps:
            if dep not in REGISTRY_BY_KEY:
                problems.append(f"依赖目标未登记: {key} -> {dep}")

    for task in active_tasks or ():
        if task not in REGISTRY_BY_KEY:
            problems.append(f"运行时主链任务未登记: {task}")

    if problems:
        raise TaskGraphError("任务图自检失败: " + "; ".join(problems))
