"""gate_v2 结构与机制判据：四条判据各自可单独证伪。"""

from __future__ import annotations

from src.core.evaluation.gate_v2 import ClaimSpec, ClaimType, Thresholds, Track, evaluate
from src.core.evaluation.gate_v2.taxonomy import ReasonCode as R

TH = Thresholds()


def _claim(**kw):
    base = {"claim_id": "s", "claim_type": ClaimType.STRUCTURAL, "track": Track.LAND,
            "declared_effect": 0.01, "reproducible": True}
    base.update(kw)
    return ClaimSpec(**base)


def _good(**over):
    ev = {
        "discovery": {"n": 2400, "delta_sum": -30.0},
        "replication": {"n": 2400, "delta_sum": -28.0},
        "specificity": {"null_log_e_max": 1.0, "n_nulls": 200},
        "ablation": {"with": {"n": 2400, "delta_sum": -30.0},
                     "without": {"n": 2400, "delta_sum": -0.5}, "min_gap": 0.005},
        "dose_response": {"levels": [1, 2, 3, 4], "effects": [0.002, 0.005, 0.009, 0.013]},
        "evidence_artifact": True,
    }
    ev.update(over)
    return ev


def test_all_four_criteria_pass():
    d = evaluate(_claim(), _good(), TH)
    assert d.verdict == "PASS"
    assert R.OOS_REPLICATED in d.reasons
    assert R.SPECIFICITY_OK in d.reasons
    assert R.NECESSITY_OK in d.reasons


def test_specificity_break_is_failure_without_needing_delta_nll():
    d = evaluate(_claim(), _good(specificity={"null_log_e_max": 9.0, "n_nulls": 200}), TH)
    assert d.verdict == "FAIL"
    assert R.SPECIFICITY_BROKEN in d.reasons


def test_ablation_shows_mechanism_not_necessary():
    ev = _good(ablation={"with": {"n": 2400, "delta_sum": -30.0},
                         "without": {"n": 2400, "delta_sum": -29.0}, "min_gap": 0.005})
    d = evaluate(_claim(), ev, TH)
    assert d.verdict == "FAIL"
    assert R.NECESSITY_BROKEN in d.reasons


def test_missing_replication_is_inconclusive_with_required_n():
    ev = _good()
    ev.pop("replication")
    d = evaluate(_claim(), ev, TH)
    assert d.verdict == "INCONCLUSIVE"
    assert d.required_n and d.required_n > 0


def test_replication_failure_with_adequate_design_is_failure():
    ev = _good(replication={"n": 40000, "delta_sum": +2.0})
    d = evaluate(_claim(), ev, TH)
    assert d.verdict == "FAIL"
    assert R.OOS_NOT_REPLICATED in d.reasons


def test_replication_failure_without_power_stays_inconclusive():
    ev = _good(replication={"n": 200, "delta_sum": +1.0})
    d = evaluate(_claim(), ev, TH)
    assert d.verdict == "INCONCLUSIVE"
    assert R.UNDERPOWERED in d.reasons


def test_missing_artifact_never_becomes_failure():
    d = evaluate(_claim(), _good(evidence_artifact=False), TH)
    assert d.verdict == "INCONCLUSIVE"
    assert R.EVIDENCE_ARTIFACT_MISSING in d.reasons


def test_dose_response_required_only_when_declared():
    ev = _good(dose_response={"levels": [1, 2, 3, 4], "effects": [0.01, 0.004, 0.006, 0.002]})
    d_loose = evaluate(_claim(), ev, TH)
    assert d_loose.verdict == "PASS"  # 未声明要求时不因此否决
    d_strict = evaluate(_claim(payload={"require_dose_response": True}), ev, TH)
    assert d_strict.verdict == "FAIL"
    assert R.DOSE_RESPONSE_FLAT in d_strict.reasons
