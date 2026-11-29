"""动作仲裁器决策矩阵单测（闭环监督·阶段1影子模式）。

覆盖：白名单回退、健康阻断、重训闸门降级、full_retrain 人工确认、
非重训可执行标记、shadow 恒不执行、apply 模式执行。
"""
from src.core.supervisor.action_arbiter import (
    ALLOWED_ACTIONS,
    MIN_CONFIDENCE,
    RETRAIN_ACTIONS,
    arbitrate,
)


def _sup(overall="PASS", closed_loop="PASS", training="PASS"):
    return {
        "overall": overall,
        "dimensions": {
            "closed_loop": {"verdict": closed_loop},
            "training_runtime": {"verdict": training},
        },
    }


def _sl(action="observe", auto=False, conf=0.8):
    return {"last": {
        "action": action, "auto_apply_allowed": auto, "confidence": conf,
        "gates": {"evidence": True, "signal": True, "risk": True, "cooldown": True, "context": True},
    }}


class TestWhitelist:
    def test_allowed_actions_contract(self):
        assert set(ALLOWED_ACTIONS) == {
            "observe", "collect_more_data", "validate_signal",
            "monitor_and_validate", "incremental_retrain", "full_retrain",
        }
        assert set(RETRAIN_ACTIONS) == {"incremental_retrain", "full_retrain"}

    def test_illegal_action_falls_back_observe(self):
        d = arbitrate(_sup(), _sl(action="hack_everything"))
        assert d["final_action"] == "observe" and d["decision"] == "observe"
        assert d["will_execute"] is False and d["would_execute"] is False

    def test_missing_super_state(self):
        d = arbitrate(_sup(), {})
        assert d["final_action"] == "observe" and d["will_execute"] is False


class TestHealthBlock:
    def test_closed_loop_fail_blocks(self):
        d = arbitrate(_sup(overall="FAIL", closed_loop="FAIL"), _sl(action="incremental_retrain", auto=True))
        assert d["decision"] == "blocked" and d["final_action"] == "observe"
        assert d["will_execute"] is False

    def test_overall_fail_blocks(self):
        d = arbitrate(_sup(overall="FAIL"), _sl(action="full_retrain", auto=True))
        assert d["decision"] == "blocked" and d["will_execute"] is False


class TestRetrainGating:
    def test_incremental_all_gates_pass(self):
        d = arbitrate(_sup(), _sl(action="incremental_retrain", auto=True, conf=0.8))
        assert d["final_action"] == "incremental_retrain" and d["decision"] == "execute"
        assert d["would_execute"] is True
        assert d["will_execute"] is False  # shadow 恒不执行
        assert d["requires_human_confirm"] is False

    def test_incremental_auto_apply_false_downgrades(self):
        d = arbitrate(_sup(), _sl(action="incremental_retrain", auto=False, conf=0.8))
        assert d["final_action"] == "monitor_and_validate" and d["decision"] == "downgrade"
        assert d["would_execute"] is False and d["will_execute"] is False

    def test_incremental_low_confidence_downgrades(self):
        d = arbitrate(_sup(), _sl(action="incremental_retrain", auto=True, conf=MIN_CONFIDENCE - 0.01))
        assert d["decision"] == "downgrade" and d["final_action"] == "monitor_and_validate"

    def test_full_retrain_requires_human_confirm(self):
        d = arbitrate(_sup(), _sl(action="full_retrain", auto=True, conf=0.9))
        assert d["final_action"] == "full_retrain" and d["would_execute"] is True
        assert d["requires_human_confirm"] is True
        assert d["will_execute"] is False

    def test_full_retrain_apply_mode_still_not_auto(self):
        d = arbitrate(_sup(), _sl(action="full_retrain", auto=True, conf=0.9), mode="apply")
        assert d["will_execute"] is False and d["requires_human_confirm"] is True


class TestNonRetrain:
    def test_collect_more_data_executable_in_apply(self):
        d = arbitrate(_sup(), _sl(action="collect_more_data"))
        assert d["final_action"] == "collect_more_data" and d["decision"] == "execute"
        assert d["would_execute"] is True and d["will_execute"] is False  # shadow

    def test_validate_signal_executable_in_apply(self):
        d = arbitrate(_sup(), _sl(action="validate_signal"))
        assert d["would_execute"] is True and d["will_execute"] is False

    def test_observe_and_monitor_not_executable(self):
        for a in ("observe", "monitor_and_validate"):
            d = arbitrate(_sup(), _sl(action=a))
            assert d["decision"] == "observe" and d["would_execute"] is False


class TestApplyMode:
    def test_apply_mode_incremental_executes(self):
        d = arbitrate(_sup(), _sl(action="incremental_retrain", auto=True, conf=0.8), mode="apply")
        assert d["will_execute"] is True

    def test_apply_mode_non_retrain_executes(self):
        d = arbitrate(_sup(), _sl(action="validate_signal"), mode="apply")
        assert d["will_execute"] is True


class TestBreakerGuard:
    def test_open_action_blocked(self):
        d = arbitrate(_sup(), _sl(action="validate_signal"), mode="apply",
                      guard={"open_actions": ["validate_signal"], "reason": "连续 3 次未通过"})
        assert d["decision"] == "blocked" and d["will_execute"] is False
        assert d["would_execute"] is False
        assert "熔断" in d["reason"]
        assert d["guard"]["open_actions"] == ["validate_signal"]

    def test_other_action_unaffected(self):
        d = arbitrate(_sup(), _sl(action="validate_signal"), mode="apply",
                      guard={"open_actions": ["collect_more_data"], "reason": "x"})
        assert d["decision"] == "execute" and d["will_execute"] is True

    def test_no_guard_keeps_behavior(self):
        d = arbitrate(_sup(), _sl(action="validate_signal"), mode="apply")
        assert d["decision"] == "execute" and d["will_execute"] is True
        assert d["guard"]["open_actions"] == []


class TestHealthBlockExemption:
    """方案A：健康阻断对只读动作(validate_signal)的灰度豁免。"""

    def test_default_blocks_readonly_when_unhealthy(self):
        # 灰度未开：即使只读动作也被阻断（保持原行为，向后兼容）
        d = arbitrate(_sup(overall="FAIL"), _sl(action="validate_signal"), mode="apply")
        assert d["decision"] == "blocked" and d["will_execute"] is False
        assert d.get("health_exempted") is False

    def test_exempt_readonly_allows_validate_signal_when_unhealthy(self):
        d = arbitrate(_sup(overall="FAIL"), _sl(action="validate_signal"),
                      mode="apply", exempt_readonly=True)
        assert d["final_action"] == "validate_signal"
        assert d["decision"] == "execute" and d["will_execute"] is True
        assert d.get("health_exempted") is True

    def test_exempt_shadow_marks_would_execute_but_not_execute(self):
        d = arbitrate(_sup(overall="FAIL"), _sl(action="validate_signal"),
                      mode="shadow", exempt_readonly=True)
        assert d["decision"] == "execute" and d["would_execute"] is True
        assert d["will_execute"] is False  # 影子恒不执行

    def test_exempt_does_not_apply_to_collect_more_data(self):
        d = arbitrate(_sup(overall="FAIL"), _sl(action="collect_more_data"),
                      mode="apply", exempt_readonly=True)
        assert d["decision"] == "blocked" and d["will_execute"] is False

    def test_exempt_does_not_apply_to_retrain(self):
        d = arbitrate(_sup(overall="FAIL"),
                      _sl(action="incremental_retrain", auto=True, conf=0.9),
                      mode="apply", exempt_readonly=True)
        assert d["decision"] == "blocked" and d["will_execute"] is False

    def test_exempt_noop_when_healthy(self):
        d = arbitrate(_sup(overall="PASS"), _sl(action="validate_signal"),
                      mode="apply", exempt_readonly=True)
        assert d["decision"] == "execute" and d["will_execute"] is True
        assert d.get("health_exempted") is False  # 健康时不触发豁免标记
