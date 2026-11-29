"""动作仲裁器（闭环监督子系统·动作仲裁）。

把「六维监督 verdict」与「super_learning 动作建议」仲裁成唯一的下一训练动作。

设计纪律：
  - 纯函数、确定性、离线：不读写文件、不调用模型、不触发训练；
  - 白名单动作：仅允许 super_learning 既有 6 类 action；
  - 健康阻断：链路闭环 FAIL 时阻断训练（灰度 exempt_readonly 开启时豁免只读动作）；
  - 重训降级：重训类动作须同时过 auto_apply_allowed 闸门与置信度阈值，
    否则降级为 monitor_and_validate（与 training.py 既有契约一致）；
  - 影子模式（mode="shadow"）：will_execute 恒 False，只记录决策用于验证矩阵；
  - 熔断守卫（阶段 3）：guard.open_actions 命中的动作降级为 blocked，不自动执行。
"""
from __future__ import annotations

from typing import Any

# 与 super_learning.py 动作契约保持一致
ALLOWED_ACTIONS = (
    "observe",
    "collect_more_data",
    "validate_signal",
    "monitor_and_validate",
    "incremental_retrain",
    "full_retrain",
)
RETRAIN_ACTIONS = ("incremental_retrain", "full_retrain")
# apply 模式下可自动执行的非重训动作（阶段 2 才真实开放；影子模式仅标记 would_execute）
AUTO_EXECUTABLE_NON_RETRAIN = ("collect_more_data", "validate_signal")
# 只读动作：执行仅做重评估/读，不写生产权重/预测；是健康阻断豁免的候选集。
# validate_signal 真跑信号门重评估（只刷新观测态 signal_gate_state，不改预测/权重）。
READONLY_ACTIONS = ("validate_signal",)
# 决策类型
DECISIONS = ("execute", "observe", "blocked", "downgrade")

MIN_CONFIDENCE = 0.65  # 与 super_learning incremental_retrain 阈值一致


def _verdict(supervisor: dict, dim: str) -> str:
    dims = supervisor.get("dimensions") or {}
    return str((dims.get(dim) or {}).get("verdict", "UNKNOWN"))


def arbitrate(
    supervisor: dict[str, Any],
    super_state: dict[str, Any],
    mode: str = "shadow",
    guard: dict[str, Any] | None = None,
    exempt_readonly: bool = False,
    consensus: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """仲裁下一训练动作。

    参数：
      supervisor: 六维监督快照（build_supervisor_report.build_snapshot 产物）。
      super_state: models/super_learning_state.json 内容（取 last 子 dict）。
      mode: "shadow"（默认，恒不执行）或 "apply"（阶段 2+）。
      guard: 阶段 3 验证回灌的熔断守卫（``{"open_actions": [...], "reason": "..."}``）；
             命中的动作不自动执行。缺省/None 时不改变原有决策。
      exempt_readonly: 灰度开关（方案A，默认 False）。True 时，overall/closed_loop=FAIL
             的健康阻断不再拦截只读动作（READONLY_ACTIONS，如 validate_signal），使其仍可
             执行以积累验证样本；collect_more_data/重训类仍阻断。仅影响决策，不改判定来源。
      consensus: 可选耦合振子共识态（phase_coupling.consensus_state 产物，默认 None）。
             仅在显式传入且样本充足时生效，且只更严不更松（fail-safe 单调）：
             coherent_fail→全阻断、incoherent→execute 降级 observe、其余态 no_change。
             不传时行为与改动前完全一致（向后兼容）。
    返回：决策 dict（纯数据，可 JSON 序列化）。
    """
    last = (super_state or {}).get("last") or {}
    guard_obj = guard or {}
    open_actions = {str(a) for a in (guard_obj.get("open_actions") or [])}
    sl_action = last.get("action")
    auto_apply_allowed = bool(last.get("auto_apply_allowed"))
    confidence = float(last.get("confidence") or 0.0)
    gates = last.get("gates") or {}

    overall = str((supervisor or {}).get("overall", "UNKNOWN"))
    closed_loop = _verdict(supervisor, "closed_loop")
    training = _verdict(supervisor, "training_runtime")

    final = "observe"
    decision = "observe"
    would_execute = False
    requires_human_confirm = False
    reason = ""

    # 1) 白名单校验
    if sl_action not in ALLOWED_ACTIONS:
        reason = f"非法/缺失动作({sl_action!r})，回退 observe"
        sl_action = "observe"
    # 2) 健康阻断：闭环 FAIL 时阻断训练；灰度 exempt_readonly 开启时，只读动作
    #    (READONLY_ACTIONS) 豁免，落到 #4 非重训分支执行，以积累验证样本（不写生产）。
    elif (closed_loop == "FAIL" or overall == "FAIL") and not (
        exempt_readonly and sl_action in READONLY_ACTIONS
    ):
        decision = "blocked"
        reason = f"链路不健康(overall={overall}, closed_loop={closed_loop})，阻断训练"
    # 3) 重训类：须过 auto_apply_allowed 闸门 + 置信度 + 训练维非 FAIL
    elif sl_action in RETRAIN_ACTIONS:
        if auto_apply_allowed and confidence >= MIN_CONFIDENCE and training != "FAIL":
            final = sl_action
            decision = "execute"
            would_execute = True
            if sl_action == "full_retrain":
                requires_human_confirm = True  # 阶段 3 前 full_retrain 需人工二次确认
            reason = (
                f"重训闸门全过(auto_apply_allowed=True, confidence={confidence:.2f}, "
                f"training={training})"
            )
        else:
            final = "monitor_and_validate"
            decision = "downgrade"
            reason = (
                f"重训降级：auto_apply_allowed={auto_apply_allowed}, "
                f"confidence={confidence:.2f}(<{MIN_CONFIDENCE}), training={training}"
            )
    # 4) 非重训类
    elif sl_action in AUTO_EXECUTABLE_NON_RETRAIN:
        final = sl_action
        decision = "execute"
        would_execute = True  # apply 模式可自动；影子模式仍不执行
        reason = f"非重训动作({sl_action})，apply 模式可自动执行"
    else:  # observe / monitor_and_validate
        final = sl_action
        decision = "observe"
        reason = f"观察类动作({sl_action})，无需执行"

    # 阶段 3 熔断：验证连续未通过的动作即使通过决策矩阵也不自动执行
    if would_execute and final in open_actions:
        decision = "blocked"
        would_execute = False
        reason = f"熔断打开({final})：{guard_obj.get('reason') or '连续验证未通过'}"

    # 影子模式恒不执行；apply 模式且需人工确认者也不自动执行
    will_execute = bool(
        mode == "apply" and would_execute and not requires_human_confirm and decision == "execute"
    )
    # 健康阻断只读豁免是否生效（用于台账/快照可观测，不影响决策逻辑）
    health_exempted = bool(
        exempt_readonly
        and sl_action in READONLY_ACTIONS
        and (closed_loop == "FAIL" or overall == "FAIL")
    )

    result: dict[str, Any] = {
        "mode": mode,
        "super_action": last.get("action"),
        "final_action": final,
        "decision": decision,
        "would_execute": would_execute,
        "will_execute": will_execute,
        "requires_human_confirm": requires_human_confirm,
        "reason": reason,
        "confidence": confidence,
        "auto_apply_allowed": auto_apply_allowed,
        "health_exempted": health_exempted,
        "gates": gates,
        "guard": {
            "open_actions": sorted(open_actions),
            "reason": guard_obj.get("reason"),
        },
        "supervisor_overall": overall,
        "supervisor_closed_loop": closed_loop,
        "supervisor_training": training,
    }
    # 阶段 4（可选，默认关闭）：耦合振子共识门。仅在显式传入 consensus 时生效，
    # 且经 phase_coupling.gate_decision 保证只更严不更松（fail-safe 单调）。
    if isinstance(consensus, dict) and consensus:
        from src.core.supervisor.phase_coupling import gate_decision

        result = gate_decision(result, consensus)
    return result
