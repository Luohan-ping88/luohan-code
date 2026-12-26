"""gate_v2 理论判据：恒等式检查 + 可证伪预言 + 独立复现。"""

from __future__ import annotations

from src.core.evaluation.gate_v2 import ClaimSpec, ClaimType, Thresholds, Track, evaluate
from src.core.evaluation.gate_v2.taxonomy import ReasonCode as R

TH = Thresholds()


def _claim(**kw):
    base = {"claim_id": "t", "claim_type": ClaimType.THEORY, "track": Track.EXPLORE}
    base.update(kw)
    return ClaimSpec(**base)


def _good(**over):
    ev = {
        "identities": [
            {"name": "martingale_mean", "claimed": 1.0, "computed": 1.0, "tol": 1e-9},
            {"name": "prior_mass", "claimed": 1.0, "computed": 0.999995, "tol": 1e-5},
        ],
        "predictions": [
            {"name": "fpr<=alpha", "pre_registered": True, "n": 6000, "delta_sum": -40.0,
             "mme": 0.005},
        ],
        "independent_replication": [
            {"name": "median_delay", "reported": 420.0, "reproduced": 420.0000003},
        ],
    }
    ev.update(over)
    return ev


def test_theory_passes_with_identity_prediction_and_replication():
    d = evaluate(_claim(), _good(), TH)
    assert d.verdict == "PASS", d.stats.get("predictions")
    assert R.IDENTITY_VERIFIED in d.reasons
    assert R.PREDICTION_CONFIRMED in d.reasons


def test_identity_violation_is_failure():
    ev = _good(identities=[{"name": "sum_pi", "claimed": 1.0, "computed": 0.98, "tol": 1e-9}])
    d = evaluate(_claim(), ev, TH)
    assert d.verdict == "FAIL"
    assert R.IDENTITY_VIOLATED in d.reasons


def test_replication_mismatch_is_failure():
    ev = _good(independent_replication=[{"name": "delay", "reported": 420.0,
                                         "reproduced": 500.0}])
    d = evaluate(_claim(), ev, TH)
    assert d.verdict == "FAIL"
    assert R.INDEPENDENT_REPLICATION_FAILED in d.reasons


def test_refuted_prediction_needs_power():
    # 足样本 + 反向证据 → FAIL
    ev = _good(predictions=[{"name": "should_hold", "pre_registered": True, "n": 60000,
                             "delta_sum": +30.0, "mme": 0.005}])
    d = evaluate(_claim(), ev, TH)
    assert d.verdict == "FAIL"
    assert R.PREDICTION_REFUTED in d.reasons


def test_underpowered_prediction_is_inconclusive():
    ev = _good(predictions=[{"name": "tiny", "pre_registered": True, "n": 100,
                             "delta_sum": +0.2, "mme": 0.005}])
    d = evaluate(_claim(), ev, TH)
    assert d.verdict == "INCONCLUSIVE"
    assert R.UNDERPOWERED in d.reasons


def test_unregistered_prediction_does_not_count():
    ev = _good(predictions=[{"name": "post_hoc", "pre_registered": False, "n": 6000,
                             "delta_sum": -40.0, "mme": 0.005}])
    d = evaluate(_claim(), ev, TH)
    assert d.verdict == "INCONCLUSIVE"


def test_no_predictions_is_inconclusive_not_pass():
    ev = _good()
    ev.pop("predictions")
    d = evaluate(_claim(), ev, TH)
    assert d.verdict == "INCONCLUSIVE"


def test_mc_bound_holds_supports_pass():
    ev = _good(mc_bounds=[{"name": "fpr<=alpha", "observed": 0.031, "bound": 0.05,
                           "direction": "<=", "se": 0.002}])
    d = evaluate(_claim(), ev, TH)
    assert d.verdict == "PASS"
    assert d.stats["mc_bounds"][0]["status"] == "ok"


def test_mc_bound_violated_is_failure():
    ev = _good(mc_bounds=[{"name": "fpr<=alpha", "observed": 0.09, "bound": 0.05,
                           "direction": "<=", "se": 0.002}])
    d = evaluate(_claim(), ev, TH)
    assert d.verdict == "FAIL"
    assert d.stats["mc_bounds"][0]["status"] == "violated"


def test_mc_bound_within_error_is_inconclusive_not_fail():
    ev = _good(mc_bounds=[{"name": "fpr<=alpha", "observed": 0.049, "bound": 0.05,
                           "direction": "<=", "se": 0.01}])
    d = evaluate(_claim(), ev, TH)
    assert d.verdict == "INCONCLUSIVE"
