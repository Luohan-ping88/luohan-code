"""gate_v2 决策场景判据：精确验证优先，效用其次。"""

from __future__ import annotations

from src.core.evaluation.gate_v2 import ClaimSpec, ClaimType, Thresholds, Track, evaluate
from src.core.evaluation.gate_v2.claims.decision import cvar
from src.core.evaluation.gate_v2.taxonomy import ReasonCode as R

TH = Thresholds()


def _claim(**kw):
    base = {"claim_id": "d", "claim_type": ClaimType.DECISION, "track": Track.LAND}
    base.update(kw)
    return ClaimSpec(**base)


def _coverage_evidence(**over):
    ev = {
        "exact": [
            {"name": "p_all5_k8", "claimed": 0.8 ** 5, "computed": 0.8 ** 5},
            {"name": "p_all5_5_10s", "claimed": 0.5, "computed": 0.5 * 1.0 ** 4},
        ],
        "budget": {"limit": 50000, "used": 32768},
        "utility": {"baseline": [1.0] * 40, "candidate": [1.2] * 40},
        "risk": {"values": [0.6] * 40, "floor": 0.2, "alpha": 0.05},
    }
    ev.update(over)
    return ev


def test_exact_coverage_claim_passes_without_any_delta_nll():
    d = evaluate(_claim(), _coverage_evidence(), TH)
    assert d.verdict == "PASS", d.stats
    assert R.EXACT_VERIFICATION_OK in d.reasons


def test_wrong_arithmetic_is_hard_failure():
    ev = _coverage_evidence(exact=[{"name": "p_all5", "claimed": 0.40, "computed": 0.32768}])
    d = evaluate(_claim(), ev, TH)
    assert d.verdict == "FAIL"
    assert R.EXACT_VERIFICATION_FAILED in d.reasons


def test_budget_overflow_fails():
    d = evaluate(_claim(), _coverage_evidence(budget={"limit": 30000, "used": 32768}), TH)
    assert d.verdict == "FAIL"
    assert R.BUDGET_VIOLATED in d.reasons


def test_negative_utility_fails():
    ev = _coverage_evidence(utility={"baseline": [1.0] * 40, "candidate": [0.5] * 40})
    d = evaluate(_claim(), ev, TH)
    assert d.verdict == "FAIL"
    assert R.UTILITY_NEGATIVE in d.reasons


def test_cvar_breach_fails():
    ev = _coverage_evidence(risk={"values": [-3.0] + [1.0] * 39, "floor": 0.0, "alpha": 0.05})
    d = evaluate(_claim(), ev, TH)
    assert d.verdict == "FAIL"
    assert R.CVAR_BREACH in d.reasons


def test_insufficient_utility_is_inconclusive():
    ev = _coverage_evidence(utility={"baseline": [1.0, 0.9, 1.1, 1.0],
                                     "candidate": [1.0, 1.2, 0.9, 1.3]})
    d = evaluate(_claim(), ev, TH)
    assert d.verdict in {"INCONCLUSIVE", "FAIL"}


def test_cvar_definition():
    assert cvar([1, 2, 3, 4, 5, 6, 7, 8, 9, 10], 0.2) == 1.5
    assert cvar([], 0.05) is None
