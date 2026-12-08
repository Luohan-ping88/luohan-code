"""预测稳定性审计契约测试（2026-12-08）。

锁定用户可见异常的自动检测：
- 同一位置 Top8 集合连续 >=3 期不变（仅排序变化）必须告警；
- 同一底模完整排名连续 >=10 期不变必须告警；
- 融合概率 KL 与 Top8 边界 margin 可复现；
- 每日 reconcile_all 必须携带 stability 结果，检测失败不得阻断对账。
"""

import json
import math

import pytest

import scripts.prediction_archive as pa


def _arch(n, *, same_top8=True, same_models=True, fused=None):
    """构造 n 期归档；same_* 控制最新序列是否逐期完全相同。"""
    out = {}
    for i in range(n):
        period = 2026001 + i
        preds = {}
        for pos in pa.POSITIONS:
            top8 = [0, 1, 2, 3, 4, 5, 6, 7]
            if not same_top8:
                # 每期替换集合中的一个数字，保证集合不同而不仅是顺序不同
                top8[-1] = 7 + (i % 3)
            rankings = {}
            for m in pa.STABILITY_MODEL_NAMES:
                rankings[m] = [0, 1, 2, 3, 4, 5, 6, 7]
                if not same_models:
                    rankings[m] = [(i + j) % 10 for j in range(8)]
            preds[pos] = {
                "top_k": top8,
                "fused_probs": fused or [0.1] * 10,
                "model_top_k": rankings,
            }
        out[str(period)] = {"period": period, "predictions": preds}
    return out


def test_top8_set_repeat_alerts_at_three_periods():
    rep = pa.build_stability_audit(_arch(3), write=False)
    top8_alerts = [a for a in rep["alerts"] if a["type"] == "top8_set_repeat"]
    assert len(top8_alerts) == len(pa.POSITIONS)
    assert {a["position"] for a in top8_alerts} == set(pa.POSITIONS)
    assert all(a["streak"] == 3 for a in top8_alerts)
    assert rep["positions"]["shi"]["top8_set_streak"] == 3
    # 底模只连续 3 期，不应触发 >=10 期的恒定排名告警
    assert not [a for a in rep["alerts"] if a["type"] == "model_rank_constant"]


def test_top8_set_alert_stops_when_latest_set_changes():
    arch = _arch(4)
    latest = arch["2026004"]["predictions"]["shi"]
    latest["top_k"] = [0, 1, 2, 3, 4, 5, 6, 9]  # 7 -> 9，打破集合连续性
    rep = pa.build_stability_audit(arch, write=False)
    assert rep["positions"]["shi"]["top8_set_streak"] == 1
    assert rep["positions"]["wan"]["top8_set_streak"] == 4
    assert not [
        a for a in rep["alerts"]
        if a["type"] == "top8_set_repeat" and a["position"] == "shi"
    ]


def test_top8_order_only_change_still_alerts():
    arch = _arch(3)
    # 仅排序变化：集合完全一致，不能重置连续期数
    arch["2026003"]["predictions"]["ge"]["top_k"] = [7, 6, 5, 4, 3, 2, 1, 0]
    rep = pa.build_stability_audit(arch, write=False)
    assert rep["positions"]["ge"]["top8_set_streak"] == 3


def test_model_rank_constant_alerts_at_ten_periods():
    rep = pa.build_stability_audit(_arch(10), write=False)
    model_alerts = [a for a in rep["alerts"] if a["type"] == "model_rank_constant"]
    assert len(model_alerts) == len(pa.POSITIONS) * len(pa.STABILITY_MODEL_NAMES)
    assert {a["model"] for a in model_alerts} == set(pa.STABILITY_MODEL_NAMES)
    assert all(a["streak"] == 10 for a in model_alerts)


def test_model_rank_constant_resets_when_latest_ranking_changes():
    arch = _arch(10)
    latest = arch["2026010"]["predictions"]["wan"]["model_top_k"]
    latest["lstm"] = [1, 0, 2, 3, 4, 5, 6, 7]
    rep = pa.build_stability_audit(arch, write=False)
    assert rep["positions"]["wan"]["model_rank_streaks"]["lstm"] == 1
    assert rep["positions"]["wan"]["model_rank_streaks"]["frequency"] == 10


def test_kl_and_margin_reproducible():
    arch = _arch(2, same_top8=False, same_models=False, fused=[0.1] * 10)
    latest = arch["2026002"]["predictions"]["shi"]
    previous = arch["2026001"]["predictions"]["shi"]
    previous["fused_probs"] = [0.2] + [0.8 / 9] * 9
    latest["fused_probs"] = [0.3] + [0.7 / 9] * 9
    rep = pa.build_stability_audit(arch, write=False)
    shi = rep["positions"]["shi"]
    expected_kl = 0.3 * math.log(0.3 / 0.2) + 0.7 * math.log(0.7 / 0.8)
    assert shi["kl_vs_previous"] == pytest.approx(expected_kl, abs=1e-6)
    assert shi["top8_boundary_margin"] == pytest.approx(0.0, abs=1e-6)

    latest["fused_probs"] = [0.30, 0.20, 0.15, 0.10, 0.08, 0.06, 0.04, 0.03, 0.02, 0.02]
    rep2 = pa.build_stability_audit(arch, write=False)
    assert rep2["positions"]["shi"]["top8_boundary_margin"] == pytest.approx(0.01)


def test_reconcile_refreshes_stability_artifact_and_logs(tmp_path, monkeypatch, caplog):
    archive = _arch(3)
    archive["2026003"]["hits"] = {}
    monkeypatch.setattr(pa, "_load_archive", lambda: archive)
    monkeypatch.setattr(pa, "_save_archive", lambda _arch: None)
    monkeypatch.setattr(pa, "build_audit", lambda: {"n_periods": 0})
    monkeypatch.setattr(pa, "REPORTS_DIR", tmp_path / "reports")
    artifact = tmp_path / "artifacts" / "stability_report.json"
    csv_path = tmp_path / "history.csv"
    csv_path.write_text("period,wan,qian,bai,shi,ge\n", encoding="utf-8")

    with caplog.at_level("WARNING", logger=pa.logger.name):
        result = pa.reconcile_all(csv_path, stability_artifact=artifact)
    assert result["reconciled"] == 0
    rep = json.loads(artifact.read_text(encoding="utf-8"))
    assert rep["period"] == "2026003"
    assert rep["positions"]["wan"]["top8_set_streak"] == 3
    assert "[稳定性告警]" in caplog.text


def test_stability_detection_failure_does_not_block_reconcile(tmp_path, monkeypatch):
    archive = _arch(1)
    monkeypatch.setattr(pa, "_load_archive", lambda: archive)
    monkeypatch.setattr(pa, "_save_archive", lambda _arch: None)
    monkeypatch.setattr(pa, "build_audit", lambda: {"n_periods": 0})
    monkeypatch.setattr(pa, "REPORTS_DIR", tmp_path / "reports")
    monkeypatch.setattr(
        pa, "build_stability_audit", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom"))
    )
    csv_path = tmp_path / "history.csv"
    csv_path.write_text("period,wan,qian,bai,shi,ge\n", encoding="utf-8")
    result = pa.reconcile_all(csv_path)
    assert result["missing"] == ["2026001"]
