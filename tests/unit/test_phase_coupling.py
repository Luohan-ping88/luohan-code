"""耦合振子共识算子测试（AST 语义锁 + 阳性/阴性对照 + fail-safe 单调）。

验收口径：持续值（R / 锁定）与切换频率（ω），不用命中率 / Brier / 名次。
"""
from __future__ import annotations

import math

import pytest

from src.core.supervisor.phase_coupling import (
    VERDICT_PHASE,
    classify,
    consensus_state,
    drift_dims,
    gate_decision,
    order_parameter,
    phase_locked_dims,
    self_control,
    switch_frequencies,
    verdict_to_phase,
    wrap_angle,
)

DIMS = ["training_runtime", "logic_strategy", "learning_feedback",
        "function_application", "hyperparameter_activation", "closed_loop"]


def seq(values: list[str]) -> list[dict[str, str]]:
    return [{d: values[i % len(values)] for d in DIMS} for i in range(len(values))]


class TestVerdictPhase:
    def test_mapping(self):
        assert verdict_to_phase("PASS") == 0.0
        assert verdict_to_phase("WARN") == math.pi / 2
        assert verdict_to_phase("FAIL") == math.pi
        assert verdict_to_phase("unknown") is None
        assert verdict_to_phase(None) is None

    def test_wrap_angle(self):
        assert abs(wrap_angle(math.pi * 3) - math.pi) < 1e-9 or wrap_angle(math.pi * 3) == -math.pi
        assert abs(wrap_angle(0.1) - 0.1) < 1e-9

    def test_phase_constant_complete(self):
        assert set(VERDICT_PHASE) == {"PASS", "WARN", "FAIL"}
        assert VERDICT_PHASE["PASS"] < VERDICT_PHASE["WARN"] < VERDICT_PHASE["FAIL"]

    def test_locked_and_drift_partition(self):
        phases = {"a": 0.0, "b": 0.1, "c": math.pi}
        locked = phase_locked_dims(phases, 0.0)
        drift = drift_dims(phases, 0.0)
        assert set(locked) == {"a", "b"}
        assert drift == ["c"]
        assert set(locked).isdisjoint(drift)
        assert set(locked) | set(drift) == set(phases)


class TestOrderParameter:
    def test_all_aligned_r_one(self):
        r, psi = order_parameter({d: 0.0 for d in DIMS})
        assert r == pytest.approx(1.0, abs=1e-9)
        assert psi == pytest.approx(0.0, abs=1e-9)

    def test_antipodal_cancels(self):
        r, _ = order_parameter({"a": 0.0, "b": math.pi})
        assert r == pytest.approx(0.0, abs=1e-9)

    def test_high_omega_downweighted(self):
        phases = {"stable": 0.0, "noisy": math.pi}
        r_equal, _ = order_parameter(phases)
        r_weighted, _ = order_parameter(phases, {"noisy": 1.0})
        assert r_weighted > r_equal

    def test_empty(self):
        assert order_parameter({}) == (0.0, 0.0)


class TestSwitchFrequency:
    def test_stable_zero(self):
        w = switch_frequencies(seq(["PASS"] * 5))
        assert all(v == 0.0 for v in w.values())

    def test_alternating_one(self):
        w = switch_frequencies(seq(["PASS", "FAIL"] * 5))
        assert all(v == 1.0 for v in w.values())

    def test_short_history_empty(self):
        assert switch_frequencies([]) == {}
        assert switch_frequencies([{"a": "PASS"}]) == {}


class TestClassify:
    def test_four_states(self):
        assert classify(0.9, 0.0, 6, 10) == "coherent_ok"
        assert classify(0.9, math.pi, 6, 10) == "coherent_fail"
        assert classify(0.2, 0.0, 6, 10) == "incoherent"
        assert classify(0.9, 0.0, 6, 2) == "insufficient"
        assert classify(0.9, math.pi / 2, 6, 10) == "partial"

    def test_insufficient_no_participants(self):
        assert classify(0.99, 0.0, 1, 20) == "insufficient"


class TestGateFailSafe:
    def test_coherent_fail_blocks(self):
        c = consensus_state({d: "FAIL" for d in DIMS}, seq(["FAIL"] * 10))
        base = {"decision": "execute", "would_execute": True, "will_execute": True}
        g = gate_decision(base, c)
        assert g["decision"] == "blocked"
        assert g["would_execute"] is False
        assert g["will_execute"] is False
        assert base["decision"] == "execute"

    def test_incoherent_downgrades_execute_only(self):
        c = {"state": "incoherent", "r": 0.1, "psi_deg": 0.0}
        g = gate_decision({"decision": "execute", "would_execute": True, "will_execute": True}, c)
        assert g["decision"] == "observe" and g["will_execute"] is False
        b = gate_decision({"decision": "blocked", "would_execute": False, "will_execute": False}, c)
        assert b["decision"] == "blocked"

    def test_insufficient_and_partial_no_change(self):
        for st in ("insufficient", "partial", "coherent_ok"):
            base = {"decision": "execute", "would_execute": True, "will_execute": True}
            g = gate_decision(base, {"state": st, "r": 0.9, "psi_deg": 0.0})
            assert g["decision"] == "execute" and g["will_execute"] is True

    def test_gate_never_loosens(self):
        # 严格度序：blocked > observe > downgrade > execute。
        # gate 输出「严格度」必须 ≥ baseline（允许更严，如 observe→blocked，禁止更松）。
        strictness = {"blocked": 3, "observe": 2, "downgrade": 1, "execute": 0}
        for st in ("insufficient", "partial", "coherent_ok", "incoherent", "coherent_fail"):
            for base_dec in ("execute", "observe", "blocked", "downgrade"):
                base = {"decision": base_dec, "would_execute": base_dec == "execute",
                        "will_execute": base_dec == "execute"}
                g = gate_decision(base, {"state": st, "r": 0.9, "psi_deg": 0.0})
                assert g["decision"] in strictness
                assert strictness[g["decision"]] >= strictness[base_dec], (
                    f"gate loosened: {st} {base_dec}->{g['decision']}"
                )
                # will_execute 只能被关掉，不能被打开
                if not base.get("will_execute"):
                    assert g["will_execute"] is False


class TestRealSnapshotNoSignal:
    def test_single_snapshot_is_insufficient(self):
        verdicts = {"training_runtime": "FAIL", "logic_strategy": "PASS",
                    "learning_feedback": "PASS", "function_application": "WARN",
                    "hyperparameter_activation": "PASS", "closed_loop": "WARN"}
        c = consensus_state(verdicts, [])
        assert c["state"] == "insufficient"
        assert c["n_history"] == 0
        g = gate_decision({"decision": "execute", "would_execute": True, "will_execute": True}, c)
        assert g["phase_gate"]["effect"] == "no_change"


class TestSelfControl:
    def test_controls_have_teeth(self):
        sc = self_control()
        assert sc["coherent_ok"]["state"] == "coherent_ok"
        assert sc["coherent_fail"]["state"] == "coherent_fail"
        assert sc["high_switch"]["state"] == "incoherent"
        assert sc["insufficient"]["state"] == "insufficient"
        assert sc["gate_coherent_fail_blocks"] is True
        assert sc["gate_insufficient_no_change"] is True
