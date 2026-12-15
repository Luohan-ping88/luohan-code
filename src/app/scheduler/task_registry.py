"""主链任务注册表：任务清单 / 处理器映射 / 依赖图 / config 门控插入规则的单一真源。

WHY（2026-12-15 架构重构）：
    原 ``AutoSchedulerV8._build_task_map`` 用 ~330 行「顺序 if/else + 逐块 append/insert」
    表达主链装配，任务顺序、锚点、门控键、默认值、严格布尔判定全部散落在控制流里：
      * 主链最终顺序只能靠「读代码 + 在脑中模拟插入位置」得出（29 步实测顺序对不上直觉）；
      * 新增一个扫描任务要复制一整段同构 if/else，且极易插错锚点（历史上已发生
        continuous_review 被插到对账之前，导致复盘读到未对账归档、伪报命中率崩塌）；
      * 门控严格性不统一（``is True`` 与 truthy 混用）无处可查，只能逐行肉眼比对。

    本模块把这类**声明式数据**（注册顺序、处理器名、主链、依赖、门控与锚点）从
    **执行逻辑**中剥离，装配函数只保留一套通用规则。``AutoSchedulerV8._build_task_map``
    因此退化为「解析处理器 + 调用装配 + 校验」，行为与重构前逐项等价（见
    tests/unit/test_task_registry.py 的顺序快照断言）。
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any

# ---------------------------------------------------------------------------
# 1) 任务注册表：任务键 → 显示名 → 处理器方法名
# ---------------------------------------------------------------------------
# 顺序即注册顺序（决定「同锚点后插」的相对次序），务必保持稳定。
# 处理器用「名称字符串」而非方法对象：单点缺失不再连坐整条主链构造（见 _build_task_map 自愈注释）。
TASK_REGISTRY: tuple[tuple[str, str, str], ...] = (
    ("data_fetch", "任务1:  数据获取", "task_fetch_data"),
    ("reconcile_archive", "任务1b: 预测对账归档", "task_reconcile_archive"),
    ("learning_digest", "任务1c: 学习经验纪要(四步对账)", "task_learning_digest"),
    ("evaluation", "任务2:  评估分析", "task_evaluate"),
    ("optimization", "任务3:  策略优化", "task_optimize"),
    ("training", "任务4:  深度训练", "task_train"),
    ("self_evolve", "任务4b: 自进化分析", "task_self_evolve"),
    ("incremental_training", "任务5/7/8: 增量训练", "task_incremental_train"),
    ("first_prediction_verification", "任务6:  首次预测验证", "task_first_prediction_verification"),
    ("second_prediction_verification", "任务6b: 二次预测验证", "task_second_prediction_verification"),
    ("third_prediction_verification", "任务6c: 三次预测验证", "task_third_prediction_verification"),
    ("deep_strategy_optimization", "任务9:  深度策略优化", "task_deep_strategy_optimization"),
    ("prediction_preview", "任务10: 预测预生成", "task_prediction_preview"),
    ("final_prediction", "任务11: 最终预测", "task_final_prediction"),
    ("final_prediction_verification", "任务12: 最终预测验证", "task_final_prediction_verification"),
    ("pre_sale_prediction", "任务13: 售前最终预测", "task_pre_sale_prediction"),
    ("send_report", "任务14: 发送报告", "task_send_report"),
    # 科研平台/闭环扫描等可选任务：是否挂主链由 GATED_TASKS 的门控决定
    ("research_sweep", "任务15: 科研主轴扫描", "task_research_sweep"),
    ("continuous_review", "任务15b: 自动化复盘迭代", "task_continuous_review"),
    ("signal_gate_sweep", "任务16: 逐期信号门控扫描", "task_signal_gate_sweep"),
    ("horizon_drift_sweep", "任务17: 多视界分布漂移扫描", "task_horizon_drift_sweep"),
    ("process_monitor", "任务18: 过程监控证据产出", "task_process_monitor"),
    ("lateral_supply", "任务19: 侧边界供给裁决(影子)", "task_lateral_supply_sweep"),
    ("oc_decision_sweep", "任务20: OC可决策面扫描(影子)", "task_oc_decision_sweep"),
    ("direction_admission_shadow", "任务21: 方向卡准入影子对照(M2)", "task_direction_admission_shadow"),
    ("learning_artifact_sweep", "任务22: 学习产物观测(OC)", "task_learning_artifact_sweep"),
    ("learning_contract", "任务23: 统一学习契约", "task_learning_contract"),
    ("observability_center_sweep", "任务24: 可观测中心统一快照", "task_observability_center_sweep"),
    ("lockbox_sweep", "任务27: 锁箱同步与评估", "task_lockbox_sweep"),
    ("signal_pool", "任务25: 信号经验池(不判噪声)", "task_signal_pool"),
    ("param_bank", "任务26: 模型参数库(MoE稀疏启用)", "task_param_bank"),
    ("supervisor_sweep", "任务28: 六维监督子系统", "task_supervisor_sweep"),
    ("auto_action_sweep", "任务29: 闭环监督动作仲裁与执行", "task_auto_action_sweep"),
)

HANDLER_BY_TASK: dict[str, str] = {k: h for k, _d, h in TASK_REGISTRY}

# ---------------------------------------------------------------------------
# 2) 主链骨架（固定 16 步）：不依赖任何 config，永远挂链
# ---------------------------------------------------------------------------
MAIN_CHAIN: tuple[str, ...] = (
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

# ---------------------------------------------------------------------------
# 3) 任务依赖图（唯一真源；运行时按「当前链内存在」过滤）
# ---------------------------------------------------------------------------
TASK_DEPENDENCY_MAP: dict[str, tuple[str, ...]] = {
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
    # OC 须晚于两份监督任务（否则 pipeline.healthy 结构性恒 False）
    "observability_center_sweep": ("send_report", "supervisor_sweep", "auto_action_sweep"),
    "signal_pool": ("observability_center_sweep",),
    "param_bank": ("signal_pool",),
}


@dataclass(frozen=True)
class ChainGate:
    """config 门控任务的挂链规则。

    Attributes:
        task: 任务键（须存在于 TASK_REGISTRY）。
        config_key: ``self.config`` 中的开关段名，实际读取 ``config[config_key]["enabled"]``。
        default: 段缺失/键缺失时的默认开关值（历史行为中 True/False 并存）。
        strict: True = 仅接受布尔 True（``is True``）；False = 普通真值判定。
        placement: ``"append"`` / ``"before"`` / ``"after"``。
        anchor: placement 为 before/after 时的锚点任务键。
        alternate: 环境变量翻转后的 (placement, anchor)；仅 continuous_review 使用。
        env_flag: 翻转开关的环境变量名（默认值即「采用 primary 规则」）。
        log_tag / log_msg: 挂链成功时的日志标签与文案。
    """

    task: str
    config_key: str
    default: bool
    strict: bool
    placement: str
    anchor: str | None = None
    alternate: tuple[str, str] | None = None
    env_flag: str | None = None
    log_tag: str = ""
    log_msg: str = ""


# 顺序即装配顺序（同锚点 after 插入的相对次序由本元组次序决定）。
GATED_TASKS: tuple[ChainGate, ...] = (
    ChainGate(
        "research_sweep", "research_sweep", False, False, "before", "send_report",
        log_tag="[科研扫描]", log_msg="research_sweep.enabled=true, 已插入主链(send_report 之前)",
    ),
    ChainGate(
        "signal_gate_sweep", "signal_gate", False, False, "append",
        log_tag="[信号门控]", log_msg="signal_gate.enabled=true, 已挂主链(send_report 之后)",
    ),
    ChainGate(
        "lateral_supply", "lateral_supply", False, True, "append",
        log_tag="[LBSC]", log_msg="lateral_supply.enabled=true, 已挂主链(send_report 之后, 影子裁决)",
    ),
    ChainGate(
        "horizon_drift_sweep", "horizon_drift", False, False, "append",
        log_tag="[分布漂移]", log_msg="horizon_drift.enabled=true, 已挂主链(send_report 之后)",
    ),
    ChainGate(
        "oc_decision_sweep", "oc_decision", False, True, "append",
        log_tag="[OC]", log_msg="oc_decision.enabled=true, 已挂主链(send_report 之后, 影子)",
    ),
    ChainGate(
        "direction_admission_shadow", "direction_admission_shadow", False, True, "append",
        log_tag="[M2影子]",
        log_msg="direction_admission_shadow.enabled=true, 已挂主链(send_report 之后)",
    ),
    ChainGate(
        "learning_artifact_sweep", "learning_artifact_sweep", True, True, "append",
        log_tag="[学习产物]",
        log_msg="learning_artifact_sweep.enabled=true, 已挂主链末尾(交付之后, 只读)",
    ),
    ChainGate(
        "lockbox_sweep", "prospective_lockbox", True, True, "append",
        log_tag="[锁箱]",
        log_msg="prospective_lockbox.enabled=true, 已挂主链(交付之后/OC 快照之前)",
    ),
    ChainGate(
        "learning_contract", "learning_contract", True, True, "append",
        log_tag="[学习契约]",
        log_msg="learning_contract.enabled=true, 已挂主链末尾(全部证据产出后单点评估)",
    ),
    ChainGate(
        "supervisor_sweep", "supervisory_subsystem", True, True, "append",
        log_tag="[监督]",
        log_msg="supervisory_subsystem.enabled=true, 已挂主链(learning_contract 之后/OC 快照之前)",
    ),
    ChainGate(
        "auto_action_sweep", "closed_loop_auto_action", True, True, "append",
        log_tag="[闭环监督]",
        log_msg="closed_loop_auto_action.enabled=true, 已挂主链(supervisor 之后/OC 快照之前)",
    ),
    ChainGate(
        "observability_center_sweep", "observability_center", True, True, "append",
        log_tag="[可观测中心]",
        log_msg="observability_center.enabled=true, 已挂主链末尾(OC 快照 + system_health)",
    ),
    # 复盘必须读到「已对账」的归档：锚 reconcile_archive 之后；
    # 回退开关 PL5_REVIEW_AFTER_DATA=0 恢复「send_report 之前」的历史行为。
    ChainGate(
        "continuous_review", "continuous_review", False, False, "after", "reconcile_archive",
        alternate=("before", "send_report"),
        env_flag="PL5_REVIEW_AFTER_DATA",
        log_tag="[自动化复盘]",
        log_msg="continuous_review.enabled=true",
    ),
    # 过程监控锚 data_fetch+1；严格 `is True`：非布尔真值（如字符串）一律视为关闭（失败关闭）。
    ChainGate(
        "process_monitor", "process_monitor", False, True, "after", "data_fetch",
        log_tag="[过程监控]",
        log_msg="process_monitor.enabled=true, 已插入主链(data_fetch 之后)——治理门同周期证据(M0-A)",
    ),
)


def gate_enabled(gate: ChainGate, config: dict[str, Any]) -> bool:
    """按 gate 的默认值与严格性判定开关是否打开（复刻历史判定语义）。"""
    section = config.get(gate.config_key, {})
    if not isinstance(section, dict):
        return False
    raw = section.get("enabled", gate.default)
    return (raw is True) if gate.strict else bool(raw)


def _insert(chain: list[str], task: str, placement: str, anchor: str | None) -> None:
    """按 placement 把任务插入链中；锚点缺失时退化为追加（绝不丢任务）。"""
    if placement == "append" or anchor is None:
        chain.append(task)
        return
    try:
        idx = chain.index(anchor)
    except ValueError:
        chain.append(task)
        return
    chain.insert(idx if placement == "before" else idx + 1, task)


def assemble_main_chain(
    config: dict[str, Any],
    *,
    base: tuple[str, ...] = MAIN_CHAIN,
    gates: tuple[ChainGate, ...] = GATED_TASKS,
    environ: dict[str, str] | None = None,
) -> tuple[list[str], list[ChainGate]]:
    """装配本轮主链。

    Returns:
        (任务键列表, 本轮实际挂链的 gate 列表)。关闭的 gate 任务会被移除，
        因此重复调用是幂等的（与历史实现的 else 分支 remove 语义一致）。
    """
    env = os.environ if environ is None else environ
    chain = list(base)
    enabled_gates: list[ChainGate] = []
    for gate in gates:
        if not gate_enabled(gate, config):
            while gate.task in chain:
                chain.remove(gate.task)
            continue
        placement, anchor = gate.placement, gate.anchor
        if gate.alternate and gate.env_flag:
            primary = env.get(gate.env_flag, "1").strip().lower() in ("1", "true", "yes", "on")
            if not primary:
                placement, anchor = gate.alternate
        if gate.task not in chain:
            _insert(chain, gate.task, placement, anchor)
        enabled_gates.append(gate)
    return chain, enabled_gates


def resolve_active_dependencies(active_tasks: list[str] | tuple[str, ...]) -> dict[str, list[str]]:
    """按当前链过滤依赖图：只保留链内依赖，避免「配置关闭的任务」造成永久阻断。"""
    active = set(active_tasks)
    return {
        task: [d for d in TASK_DEPENDENCY_MAP.get(task, ()) if d in active] for task in active_tasks
    }
