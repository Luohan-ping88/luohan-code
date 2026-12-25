"""gate_v2 预测边际判据：三态语义、功效门槛、任何不通过都不等于否。"""

from __future__ import annotations

import pytest

from src.core.evaluation.gate_v2 import ClaimSpec, ClaimType, Thresholds, Track, evaluate
from src.core.evaluation.gate_v2.claims import prediction as pred
from src.core.evaluation.gate_v2.taxonomy import ReasonCode as R

TH = Thresholds()


def _claim(track=Track.EXPLORE, **kw):
    base = {"claim_id": "p", "claim_type": ClaimType.PREDICTION, "track": track}
    base.update(kw)
    return ClaimSpec(**base)


def test_empty_evidence_is_inconclusive_not_fail():
    d = evaluate(_claim(), {"n": 0, "delta_sum": 0.0}, TH)
    assert d.verdict == "INCONCLUSIVE"
    assert R.EVIDENCE_INSUFFICIENT in d.reasons


def test_null_noise_is_never_promoted():
    # 纯噪声：ΔNLL 均值 ≈ 0（略正），n=2400
    d = evaluate(_claim(Track.LAND), {"n": 2400, "delta_sum": 0.5}, TH)
    assert d.verdict != "PASS"
    assert R.SIGNIFICANT_HARM not in d.reasons


def test_true_signal_passes_on_both_tracks():
    # 探索轨：效应 -0.006 nats/样本（比 MME 稍强），n=2900
    ev = {"n": 2900, "delta_sum": -0.006 * 2900}
    assert evaluate(_claim(Track.EXPLORE), ev, TH).verdict == "PASS"
    # 落地轨：需要证明"效应强于 MME"，效应用 0.02（4×MME）+ 2 万样本
    ev_land = {"n": 20000, "delta_sum": -0.02 * 20000}
    d_land = evaluate(_claim(Track.LAND), ev_land, TH)
    assert d_land.verdict == "PASS", (d_land.verdict, d_land.reasons, d_land.stats)


def test_harm_is_hard_failure():
    d = evaluate(_claim(), {"n": 800, "delta_sum": 60.0}, TH)
    assert d.verdict == "FAIL"
    assert R.SIGNIFICANT_HARM in d.reasons


def test_land_requires_declared_effect_size():
    # e 值足够（n 大 + 小负效应），但点估计未达 MME → 不得 PASS
    ev = {"n": 30000, "delta_sum": -0.0015 * 30000}
    d = evaluate(_claim(Track.LAND, mme=0.005), ev, TH)
    assert d.verdict != "PASS"


def test_land_fails_when_absence_is_established():
    # 效应 ≈ -0.0005，样本足够大 ⇒ 合法判定"达不到 MME"
    ev = {"n": 60000, "delta_sum": -0.0005 * 60000}
    d = evaluate(_claim(Track.LAND, mme=0.005), ev, TH)
    assert d.verdict == "FAIL"
    assert R.SIGNAL_ABSENT in d.reasons


def test_underpowered_gives_required_n_and_periods():
    d = evaluate(_claim(Track.LAND), {"n": 625, "delta_sum": -1.0}, TH)
    assert d.verdict == "INCONCLUSIVE"
    assert R.UNDERPOWERED in d.reasons
    assert d.stats["n_required_pass"] > 625
    assert d.stats["required_periods"] > 0


def test_unresolvable_effect_is_flagged_not_retried():
    # 极小 MME（1e-4）在现有数据规模内不可判定 → 标 UNRESOLVABLE
    d = evaluate(_claim(Track.LAND, mme=1e-4), {"n": 5000, "delta_sum": -1.0}, TH)
    assert d.verdict == "INCONCLUSIVE"
    assert R.UNRESOLVABLE_AT_FEASIBLE_N in d.reasons


def test_window_consistency_required_for_land():
    ev = {
        "n": 4000,
        "delta_sum": -0.006 * 4000,
        "windows": [{"n": 2000, "delta_sum": -0.006 * 2000},
                    {"n": 2000, "delta_sum": +0.001 * 2000}],
    }
    d = evaluate(_claim(Track.LAND), ev, TH)
    assert d.verdict != "PASS", "窗口方向不一致时落地轨不得 PASS"


def test_required_n_is_close_to_eprocess_theory():
    need = pred.pw.n_required_eprocess(0.005, TH.sigma_delta_nll, TH.alpha_land, 0.8)
    assert 2000 < need < 4000
    assert pred.FEASIBLE_SAMPLES >= 38970


@pytest.mark.parametrize("effect", [0.02, 0.05])
def test_power_at_declared_effect_reaches_land_pass(effect):
    n = 20000
    d = evaluate(_claim(Track.LAND, mme=0.005), {"n": n, "delta_sum": -effect * n}, TH)
    assert d.verdict == "PASS"


def test_effect_at_boundary_does_not_pass_land():
    # 真实效应恰好等于 MME：e 检验在边界上漂移为零，不得声称"强于 MME"
    ev = {"n": 20000, "delta_sum": -TH.mme_prediction * 20000}
    d = evaluate(_claim(Track.LAND, mme=TH.mme_prediction), ev, TH)
    assert d.verdict != "PASS"
