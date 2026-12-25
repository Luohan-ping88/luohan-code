"""gate_v2 轨道规则与兼容层：探索合并宽松、落地严格、默认关闭。"""

from __future__ import annotations

from src.core.evaluation.gate_v2 import (
    ClaimSpec,
    ClaimType,
    Ledger,
    Thresholds,
    Track,
    adapt_proper_scoring,
    adapt_regime,
    enabled,
    evaluate,
    merge_decision,
)
from src.core.evaluation.gate_v2.evidence import EvidenceAccumulator
from src.core.evaluation.gate_v2.taxonomy import ReasonCode as R

TH = Thresholds()


def _explore_claim(**kw):
    base = {"claim_id": "x", "claim_type": ClaimType.PREDICTION, "track": Track.EXPLORE,
            "reproducible": True, "rollback_ready": True}
    base.update(kw)
    return ClaimSpec(**base)


def test_explore_merges_inconclusive_when_reproducible_non_inferior_rollbackable():
    claim = _explore_claim()
    d = evaluate(claim, {"n": 600, "delta_sum": 0.3}, TH)
    assert d.verdict == "INCONCLUSIVE"
    merged = merge_decision(claim, d, {"non_inferior": True})
    assert merged["allowed"] is True, merged


def test_explore_blocks_when_not_rollbackable():
    claim = _explore_claim(rollback_ready=False)
    d = evaluate(claim, {"n": 600, "delta_sum": 0.3}, TH)
    merged = merge_decision(claim, d)
    assert merged["allowed"] is False
    assert R.ROLLBACK_MISSING in merged["blocked_by"]


def test_explore_never_merges_failures():
    claim = _explore_claim()
    d = evaluate(claim, {"n": 800, "delta_sum": 80.0}, TH)  # 显著更差
    merged = merge_decision(claim, d, {"non_inferior": True})
    assert d.verdict == "FAIL"
    assert merged["allowed"] is False


def test_land_requires_pass_plus_regression_plus_rollback():
    claim = ClaimSpec(claim_id="l", claim_type=ClaimType.PREDICTION, track=Track.LAND,
                      mme=0.005, reproducible=True, rollback_ready=True)
    d = evaluate(claim, {"n": 20000, "delta_sum": -0.02 * 20000}, TH)
    assert d.verdict == "PASS"
    assert merge_decision(claim, d, {"regression_passed": True})["allowed"] is True
    assert merge_decision(claim, d, {"regression_passed": False})["allowed"] is False


def test_land_blocks_inconclusive():
    claim = ClaimSpec(claim_id="l2", claim_type=ClaimType.PREDICTION, track=Track.LAND,
                      mme=0.005, reproducible=True, rollback_ready=True)
    d = evaluate(claim, {"n": 600, "delta_sum": -1.0}, TH)
    merged = merge_decision(claim, d, {"regression_passed": True})
    assert merged["allowed"] is False


def test_gate_v2_is_disabled_by_default():
    assert enabled({}) is False
    assert enabled({"PL5_GATE_V2": "1"}) is True
    assert enabled({"PL5_GATE_V2": "off"}) is False


def test_legacy_hold_maps_to_inconclusive_with_required_n():
    out = adapt_proper_scoring({"verdict": "HOLD", "delta_nll": 0.0005, "n": 500}, TH)
    assert out["verdict"] == "INCONCLUSIVE"
    assert out["underpowered"] is True
    assert out["required_n"] and out["required_n"] > 500
    assert R.UNDERPOWERED in out["reasons"]


def test_legacy_accept_and_harm_mapping():
    assert adapt_proper_scoring({"verdict": "ACCEPT", "delta_nll": -0.02, "n": 500})["verdict"] \
        == "PASS"
    assert adapt_proper_scoring({"verdict": "HOLD", "delta_nll": 0.05, "n": 2000})["verdict"] \
        == "FAIL"
    assert adapt_regime("FIT") == "PASS"
    assert adapt_regime("SHED") == "FAIL"
    assert adapt_regime("COLLECT") == "INCONCLUSIVE"


def test_evidence_accumulator_and_ledger_roundtrip(tmp_path):
    acc = EvidenceAccumulator()
    acc.begin_window()
    acc.add_many([-0.2, 0.1, -0.3, None, float("nan")])
    acc.end_window()
    acc.add(-0.1)
    assert acc.n == 4
    assert abs(acc.delta_sum + 0.5) < 1e-12
    ev = acc.to_evidence(mme=0.005)
    assert ev["n"] == 4 and len(ev["windows"]) == 1

    ledger = Ledger(tmp_path / "gate_v2.jsonl")
    claim = _explore_claim()
    d = evaluate(claim, ev, TH)
    ledger.append_decision(d)
    assert ledger.latest("x")["verdict"] == d.verdict
    open_items = ledger.open_items()
    assert [r["claim_id"] for r in open_items] == ["x"]
    assert open_items[0]["required_n"]
