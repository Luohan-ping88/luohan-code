# -*- coding: utf-8 -*-
"""5-way 决策单一裁决点（SDD Spec v2.1 §6.1，M2-T6 / Task 5-6）。

**D 是唯一写 ``decision`` 的地方**（D/E 解耦：E=执行内置信度降级，见
``response.build_response`` 的 action_profile，不参与路径决策）。

路由优先序（先命中先赢）：
1. 依赖异常/熔断/门不可达 → ``fallback``
2. 准入/信号门 BELOW_GATE / 观察类归口未确认 → ``observe``
3. 信号门 EDGE_DETECTED（影子期） → ``gray``
4. 不确定度高 → ``review``
5. 全门通过 + 低不确定度 → ``apply``

**钳制规则（全局，非优先序 tier）**：``risk_level=high`` 时最终 decision 强制
收敛到 ``{observe, fallback}``——apply/gray/review 一律降为 observe 并追加
``RISK_CLAMPED``；fallback/observe 原样保持。

历史 verdict 兼容：入口先过 ``signal_gate.normalize_verdict``（"NO_EDGE (...)"
等旧值归一为 BELOW_GATE），保证读历史 state 不漏判。

一期约束：本模块为纯函数裁决器，不直接调用真实门（门结果由调用方以
``GateInputs`` 注入）——主链接线（regime_router / super_learning.observe 收敛
为 D 的输入）属后续批次，单独评审，本提交零生产行为变更。
"""

from __future__ import annotations

from dataclasses import dataclass, field

from src.core.adaptive.signal_gate import VERDICT_BELOW_GATE, VERDICT_EDGE, normalize_verdict
from src.core.self_learn_loop.error_codes import (
    ATTACH_ALLOWED_CODES,
    REASONS,
    validate_response,
)

__all__ = ["GateInputs", "RouteOutcome", "DecisionRouter"]

_CLAMPABLE_DECISIONS = frozenset({"apply", "gray", "review"})


def _reasons_valid_for(reasons: list[str], code: str) -> list[str]:
    """过滤出在给定 code 下合法的 reasons（primary 归属匹配 / attach 允许组包含）。

    钳制改变 code 后调用：原 decision 的专属标记（如 gray 的 SHADOW_PERIOD）
    随路径失效应丢弃；钳制事实本身由 RISK_CLAMPED 承载，可观测性不受损。
    """
    kept: list[str] = []
    for r in reasons:
        entry = REASONS.get(r)
        if entry is None:
            continue
        owner, kind = entry
        if kind == "primary" and owner == code:
            kept.append(r)
        elif kind == "attach" and code in ATTACH_ALLOWED_CODES.get(r, frozenset()):
            kept.append(r)
    return kept


@dataclass
class GateInputs:
    """三道门 + 可达性 + 风险的结构化输入（route 的唯一入口形态）。"""

    dependency_ok: bool = True          # 任一依赖异常/超时 → False
    circuit_breaker_tripped: bool = False
    reachable: bool = True              # check_reachability fail-closed 结果
    gate_verdict: str = VERDICT_BELOW_GATE  # 准入/信号门 verdict（历史值自动归一）
    observed_not_confirmed: bool = False    # 观察类归口（P-4：只记 observations）
    uncertainty_high: bool = False          # bayesian_uncertainty 输出
    confidence: float = 0.0                 # E 层 action_profile 输入（0~1）
    risk_level: str = "low"                 # low | mid | high
    period_confidence: float | None = None  # 【B2 τ 门】期级置信度分数（预测时已知）；
    #                                       None = 本期无分数（τ 启用时按未过门保守处理）
    epistemic_state: str | None = None     # 【A2 不确定性矩阵】novel|familiar|alert_novel|
    #                                       warming_up|no_data；阶段一仅记账，阶段二消费（默认关）


@dataclass
class RouteOutcome:
    """裁决结果：decision/code/reasons 三元组 + 钳制标记 + E 层输入透传。"""

    decision: str
    code: str
    reason_codes: list[str] = field(default_factory=list)
    clamped: bool = False
    confidence: float = 0.0
    circuit_breaker_tripped: bool = False


class DecisionRouter:
    """唯一裁决点 D。``route()`` 无副作用，可重入。

    **B2 τ 门（期级置信度选择性出注）**：``confidence_tau`` 为 None 时规则完全
    关闭（行为与无 τ 版本逐位一致——默认关，须过门才启用）；设为浮点后，
    五路裁决结果为 ``apply``/``gray`` 且 ``period_confidence < τ``（含缺分数）
    的期次降级为 ``observe``（reason 追加 GATE_BELOW_THRESHOLD）。
    回测结论（2026-09-20 更新）：09-19 的"AUC≈0.5 曲线平坦"系旧分数口径退化
    （probabilities 为 top-8 重归一化、和恒≈1，152/159 期 prod8≥0.999，见
    docs/audit/探索_模式计算矩阵_20260920.md §8.5）；口径修复后（fused_probs
    未归一 top-8 真实概率和），29 期 AUC=0.708（原始 prod8）/0.725（A1 校准
    cal_top8_all5），存在弱区分信号但正例仅 9、曲线非单调——**本门默认不启用**，
    待有效口径积累 ≥60 期后重测工作点，由客户拍板 τ。
    """

    def __init__(self, confidence_tau: float | None = None):
        self.confidence_tau = confidence_tau

    def route(self, gates: GateInputs) -> RouteOutcome:
        verdict = normalize_verdict(gates.gate_verdict)

        # ── 1. fallback 条件（任一命中即降级） ──
        if gates.circuit_breaker_tripped:
            outcome = RouteOutcome(
                "fallback", "DEGRADED", ["CIRCUIT_BREAKER_TRIPPED"],
                confidence=gates.confidence, circuit_breaker_tripped=True,
            )
        elif not gates.dependency_ok:
            outcome = RouteOutcome(
                "fallback", "DEGRADED", ["DEPENDENCY_DOWN"],
                confidence=gates.confidence, circuit_breaker_tripped=gates.circuit_breaker_tripped,
            )
        elif not gates.reachable:
            outcome = RouteOutcome(
                "fallback", "DEGRADED", ["STRUCTURALLY_UNREACHABLE"],
                confidence=gates.confidence, circuit_breaker_tripped=gates.circuit_breaker_tripped,
            )
        # ── 2. observe 条件 ──
        elif verdict == VERDICT_BELOW_GATE:
            outcome = RouteOutcome(
                "observe", "REJECTED", ["GATE_BELOW_THRESHOLD"],
                confidence=gates.confidence, circuit_breaker_tripped=gates.circuit_breaker_tripped,
            )
        elif gates.observed_not_confirmed:
            outcome = RouteOutcome(
                "observe", "REJECTED", ["OBSERVED_NOT_CONFIRMED"],
                confidence=gates.confidence, circuit_breaker_tripped=gates.circuit_breaker_tripped,
            )
        # ── 3. gray（影子期） ──
        elif verdict == VERDICT_EDGE:
            outcome = RouteOutcome(
                "gray", "SUCCESS", ["SHADOW_PERIOD"],
                confidence=gates.confidence, circuit_breaker_tripped=gates.circuit_breaker_tripped,
            )
        # ── 4. review ──
        elif gates.uncertainty_high:
            outcome = RouteOutcome(
                "review", "REJECTED", ["NEED_HUMAN_REVIEW"],
                confidence=gates.confidence, circuit_breaker_tripped=gates.circuit_breaker_tripped,
            )
        # ── 5. apply ──
        else:
            outcome = RouteOutcome(
                "apply", "SUCCESS", [],
                confidence=gates.confidence, circuit_breaker_tripped=gates.circuit_breaker_tripped,
            )

        # ── B2 τ 门（默认关闭）：apply/gray 需期级置信度过 τ 才放行 ──
        if (
            self.confidence_tau is not None
            and outcome.decision in ("apply", "gray")
            and (
                gates.period_confidence is None
                or gates.period_confidence < self.confidence_tau
            )
        ):
            outcome.decision = "observe"
            outcome.code = "REJECTED"
            outcome.reason_codes.append("GATE_BELOW_THRESHOLD")
            # 降级改变 code 后原 attach reason 可能失配（如 gray 的 SHADOW_PERIOD），
            # 与钳制门同构过滤（复用 _reasons_valid_for）
            outcome.reason_codes = _reasons_valid_for(outcome.reason_codes, outcome.code)

        # ── 钳制规则（全局，非 tier）：high 风险强制收敛 {observe, fallback} ──
        if gates.risk_level == "high" and outcome.decision in _CLAMPABLE_DECISIONS:
            outcome.decision = "observe"
            outcome.code = "REJECTED"
            outcome.reason_codes.append("RISK_CLAMPED")
            outcome.clamped = True
            # 钳制改变 code 后，原 attach reason 可能失配（如 SHADOW_PERIOD 仅 SUCCESS）
            outcome.reason_codes = _reasons_valid_for(outcome.reason_codes, outcome.code)

        validate_response(outcome.code, outcome.decision, outcome.reason_codes)  # 出口兜底
        return outcome
