"""gate_v2 工程判据：硬约束 + TOST 等价性。"""

from __future__ import annotations

import random

from src.core.evaluation.gate_v2 import ClaimSpec, ClaimType, Thresholds, Track, evaluate
from src.core.evaluation.gate_v2.claims.engineering import tost_log_ratio
from src.core.evaluation.gate_v2.taxonomy import ReasonCode as R

TH = Thresholds()


def _claim(**kw):
    base = {"claim_id": "e", "claim_type": ClaimType.ENGINEERING, "track": Track.EXPLORE}
    base.update(kw)
    return ClaimSpec(**base)


def _series(ratio: float, n: int = 30, sd: float = 0.01, seed: int = 3):
    rng = random.Random(seed)
    base = [1.0 + rng.gauss(0, sd) for _ in range(n)]
    return base, [b * ratio for b in base]


def test_all_good_passes():
    b, c = _series(1.02)
    ev = {"latency": {"baseline": b, "candidate": c},
          "memory": {"baseline": b, "candidate": c},
          "determinism": {"n_runs": 5, "unique_outputs": 1},
          "stability": {"cycles": 30, "failures": 0},
          "reproducibility": {"digest_match": True}}
    d = evaluate(_claim(), ev, TH)
    assert d.verdict == "PASS", d.stats


def test_nondeterminism_is_hard_failure():
    b, c = _series(1.0)
    ev = {"latency": {"baseline": b, "candidate": c},
          "determinism": {"n_runs": 5, "unique_outputs": 3}}
    d = evaluate(_claim(), ev, TH)
    assert d.verdict == "FAIL"
    assert R.NONDETERMINISTIC in d.reasons


def test_latency_regression_fails():
    b, c = _series(1.5)  # +50% 延迟，远超 10% 容差
    d = evaluate(_claim(), {"latency": {"baseline": b, "candidate": c}}, TH)
    assert d.verdict == "FAIL"
    assert R.LATENCY_REGRESSED in d.reasons


def test_tost_equivariance_and_direction():
    rng = random.Random(1)
    base = [1.0 + rng.gauss(0, 0.01) for _ in range(50)]
    same = tost_log_ratio(base, [x * 1.01 for x in base], 0.10)
    bad = tost_log_ratio(base, [x * 1.40 for x in base], 0.10)
    assert same["equivalent"] is True
    assert bad["equivalent"] is False and bad["direction"] == "regressed"


def test_underpowered_engineering_is_inconclusive():
    rng = random.Random(2)
    base = [1.0 + rng.gauss(0, 0.25) for _ in range(4)]  # 只有 4 对，方差巨大
    cand = [x * 1.01 * (1.0 + rng.gauss(0, 0.20)) for x in base]
    d = evaluate(_claim(), {"latency": {"baseline": base, "candidate": cand}}, TH)
    assert d.verdict == "INCONCLUSIVE"
    assert R.UNDERPOWERED in d.reasons


def test_missing_metrics_are_inconclusive_not_pass():
    d = evaluate(_claim(), {}, TH)
    assert d.verdict == "INCONCLUSIVE"
