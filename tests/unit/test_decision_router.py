# -*- coding: utf-8 -*-
"""decision_router 单元测试（M2-T6，SDD Spec v2.1 §6.1 / §2.2）。

覆盖：5-way 全路径、优先序（多条件同时命中先赢）、risk=high 钳制（含 fallback
保持与 observe 保持）、历史 verdict 归一（"NO_EDGE (...)"→BELOW_GATE）。
response 专项测试已随 response.py 退役，动作档位契约由 self_learn_loop 剩余模块承接。
"""

from __future__ import annotations

from src.core.self_learn_loop.decision_router import DecisionRouter, GateInputs

ROUTER = DecisionRouter()


def test_apply_path():
    out = ROUTER.route(GateInputs(gate_verdict="EDGE_DETECTED", confidence=0.9))
    # 注意优先序：EDGE_DETECTED 先命中 gray（影子期），apply 需"全门通过且无 EDGE 标记"
    assert out.decision == "gray"
    # 真正的 apply 路径 = 门 verdict 非 EDGE 非 BELOW_GATE（如 normalize 后的中间态）
    out2 = ROUTER.route(GateInputs(gate_verdict="PASSED_ALL_GATES", confidence=0.9))
    assert out2.decision == "apply"
    assert out2.code == "SUCCESS"
    assert out2.reason_codes == []


def test_gray_shadow_path():
    out = ROUTER.route(GateInputs(gate_verdict="EDGE_DETECTED", confidence=0.7))
    assert out.decision == "gray"
    assert out.code == "SUCCESS"
    assert out.reason_codes == ["SHADOW_PERIOD"]


def test_observe_below_gate_path():
    out = ROUTER.route(GateInputs(gate_verdict="BELOW_GATE"))
    assert out.decision == "observe"
    assert out.code == "REJECTED"
    assert out.reason_codes == ["GATE_BELOW_THRESHOLD"]


def test_observe_observed_not_confirmed_path():
    out = ROUTER.route(GateInputs(gate_verdict="EDGE_DETECTED", observed_not_confirmed=True))
    # observed_not_confirmed 优先级高于 gray（§6.1 优先序 2 先于 3）
    assert out.decision == "observe"
    assert out.reason_codes == ["OBSERVED_NOT_CONFIRMED"]


def test_review_path():
    out = ROUTER.route(GateInputs(gate_verdict="PASSED_ALL_GATES", uncertainty_high=True))
    assert out.decision == "review"
    assert out.reason_codes == ["NEED_HUMAN_REVIEW"]


def test_fallback_dependency_down():
    out = ROUTER.route(GateInputs(dependency_ok=False))
    assert out.decision == "fallback"
    assert out.code == "DEGRADED"
    assert out.reason_codes == ["DEPENDENCY_DOWN"]


def test_fallback_unreachable():
    out = ROUTER.route(GateInputs(reachable=False))
    assert out.decision == "fallback"
    assert out.reason_codes == ["STRUCTURALLY_UNREACHABLE"]


def test_fallback_circuit_breaker_wins_priority():
    """多条件同时命中：熔断 > 依赖 > 可达性 > observe 条件（先命中先赢）。"""
    out = ROUTER.route(
        GateInputs(
            circuit_breaker_tripped=True,
            dependency_ok=False,
            reachable=False,
            gate_verdict="BELOW_GATE",
        )
    )
    assert out.reason_codes == ["CIRCUIT_BREAKER_TRIPPED"]
    out2 = ROUTER.route(GateInputs(dependency_ok=False, reachable=False))
    assert out2.reason_codes == ["DEPENDENCY_DOWN"]


def test_historical_verdict_normalized():
    """历史 state 的裸值/带注解值归一为 BELOW_GATE 路径（防漏判）。"""
    for legacy in ["NO_EDGE", "NO_EDGE (consistent with i.i.d.)", "BELOW_GATE (说明)"]:
        out = ROUTER.route(GateInputs(gate_verdict=legacy))
        assert out.decision == "observe", f"legacy {legacy!r} 未归一到 observe"
        assert out.reason_codes == ["GATE_BELOW_THRESHOLD"]


def test_risk_high_clamps_apply_to_observe():
    out = ROUTER.route(GateInputs(gate_verdict="PASSED_ALL_GATES", confidence=0.9, risk_level="high"))
    assert out.decision == "observe"
    assert out.code == "REJECTED"
    assert out.reason_codes == ["RISK_CLAMPED"]
    assert out.clamped is True


def test_risk_high_clamps_gray_and_review():
    gray = ROUTER.route(GateInputs(gate_verdict="EDGE_DETECTED", risk_level="high"))
    assert gray.decision == "observe"
    # SHADOW_PERIOD（gray 专属 attach，仅 SUCCESS）随钳制失效被丢弃，钳制由 RISK_CLAMPED 承载
    assert gray.reason_codes == ["RISK_CLAMPED"]
    review = ROUTER.route(GateInputs(gate_verdict="PASSED_ALL_GATES", uncertainty_high=True, risk_level="high"))
    assert review.decision == "observe"
    # NEED_HUMAN_REVIEW 为 primary REJECTED，钳制后仍合法，保留
    assert review.reason_codes == ["NEED_HUMAN_REVIEW", "RISK_CLAMPED"]


def test_risk_high_keeps_fallback_and_observe():
    fb = ROUTER.route(GateInputs(dependency_ok=False, risk_level="high"))
    assert fb.decision == "fallback"
    assert fb.clamped is False  # 本就在白名单，未触发钳制
    assert "RISK_CLAMPED" not in fb.reason_codes
    obs = ROUTER.route(GateInputs(gate_verdict="BELOW_GATE", risk_level="high"))
    assert obs.decision == "observe"
    assert obs.clamped is False


def test_risk_mid_low_no_clamp():
    out = ROUTER.route(GateInputs(gate_verdict="PASSED_ALL_GATES", confidence=0.9, risk_level="mid"))
    assert out.decision == "apply"
    assert out.clamped is False



# ---------------------------------------------------------------------------
# 【B2 τ 门】期级置信度选择性出注（默认 confidence_tau=None 完全关闭）
# ---------------------------------------------------------------------------


def test_tau_disabled_default_behavior_identical():
    """τ=None（默认）：period_confidence 不影响任何路径（逐位一致）。"""
    r = DecisionRouter()
    gates = GateInputs(gate_verdict="PASSED_ALL_GATES", confidence=0.9, period_confidence=0.1)
    assert r.route(gates).decision == "apply"
    gates2 = GateInputs(gate_verdict="PASSED_ALL_GATES", confidence=0.9, period_confidence=None)
    assert r.route(gates2).decision == "apply"


def test_tau_enabled_high_confidence_keeps_apply():
    r = DecisionRouter(confidence_tau=0.78)
    gates = GateInputs(gate_verdict="PASSED_ALL_GATES", confidence=0.9, period_confidence=0.85)
    out = r.route(gates)
    assert out.decision == "apply"
    assert out.code == "SUCCESS"


def test_tau_enabled_low_confidence_drops_to_observe():
    r = DecisionRouter(confidence_tau=0.78)
    gates = GateInputs(gate_verdict="PASSED_ALL_GATES", confidence=0.9, period_confidence=0.70)
    out = r.route(gates)
    assert out.decision == "observe"
    assert out.code == "REJECTED"
    assert out.reason_codes == ["GATE_BELOW_THRESHOLD"]


def test_tau_enabled_missing_score_treated_conservatively():
    """τ 启用但本期无分数 → 按未过门保守处理。"""
    r = DecisionRouter(confidence_tau=0.78)
    out = r.route(GateInputs(gate_verdict="PASSED_ALL_GATES", confidence=0.9, period_confidence=None))
    assert out.decision == "observe"
    assert out.reason_codes == ["GATE_BELOW_THRESHOLD"]


def test_tau_enabled_does_not_touch_non_apply_paths():
    r = DecisionRouter(confidence_tau=0.99)
    obs = r.route(GateInputs(gate_verdict="BELOW_GATE", period_confidence=0.1))
    assert obs.decision == "observe" and obs.reason_codes == ["GATE_BELOW_THRESHOLD"]
    fb = r.route(GateInputs(dependency_ok=False, period_confidence=0.1))
    assert fb.decision == "fallback" and fb.reason_codes == ["DEPENDENCY_DOWN"]


def test_tau_applies_to_gray_as_well():
    r = DecisionRouter(confidence_tau=0.78)
    low = r.route(GateInputs(gate_verdict="EDGE_DETECTED", period_confidence=0.5))
    assert low.decision == "observe"
    # SHADOW_PERIOD（gray 专属 attach，仅 SUCCESS）随降级失效被过滤，期门由 GATE_BELOW_THRESHOLD 承载
    assert low.reason_codes == ["GATE_BELOW_THRESHOLD"]
    high = r.route(GateInputs(gate_verdict="EDGE_DETECTED", period_confidence=0.9))
    assert high.decision == "gray"
