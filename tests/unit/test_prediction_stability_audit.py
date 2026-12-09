"""预测稳定性审计契约测试（2026-12-08）。

锁定用户可见异常的自动检测：
- 同一位置 Top8 集合连续 >=3 期不变（仅排序变化）必须告警；
- 同一底模完整排名连续 >=10 期不变必须告警；
- 融合概率 KL 与 Top8 边界 margin 可复现；
- 每日 reconcile_all 必须携带 stability 结果，检测失败不得阻断对账。
"""

import json
import logging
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
    assert "shi" not in rep["summary"]["top8_repeat_positions"]
    assert "wan" in rep["summary"]["top8_repeat_positions"]


def test_model_rank_constant_alerts_only_at_ten_periods():
    rep9 = pa.build_stability_audit(_arch(9, same_top8=False), write=False)
    assert not [a for a in rep9["alerts"] if a["type"] == "model_rank_constant"]

    rep10 = pa.build_stability_audit(_arch(10, same_top8=False), write=False)
    model_alerts = [a for a in rep10["alerts"] if a["type"] == "model_rank_constant"]
    assert len(model_alerts) == len(pa.POSITIONS) * len(pa.STABILITY_MODEL_NAMES)
    assert rep10["positions"]["shi"]["models"]["bsts"]["same_rank_streak"] == 10
    assert "shi:bsts" in rep10["summary"]["constant_model_rankings"]


def test_missing_latest_values_yield_zero_streak():
    arch = _arch(3)
    for pos in pa.POSITIONS:
        arch["2026003"]["predictions"][pos]["top_k"] = []
        arch["2026003"]["predictions"][pos]["model_top_k"] = {}
    rep = pa.build_stability_audit(arch, write=False)
    assert all(v["top8_set_streak"] == 0 for v in rep["positions"].values())
    assert rep["alerts"] == []


def test_distribution_stats_exact_margin_and_kl():
    fused = [0.2] * 8 + [0.05, 0.05]
    kl, margin = pa._distribution_stats(fused)
    assert margin == pytest.approx(0.15 / 1.7)
    p = [0.2 / 1.7] * 8 + [0.05 / 1.7] * 2
    expected_kl = sum(v * math.log(v / 0.1) for v in p)
    assert kl == pytest.approx(expected_kl)

    assert pa._distribution_stats([0.1] * 9) == (None, None)
    assert pa._distribution_stats(None) == (None, None)
    assert pa._distribution_stats([0.0] * 10) == (None, None)


def test_empty_archive_is_quiet():
    rep = pa.build_stability_audit({}, write=False)
    assert rep["n_periods"] == 0
    assert rep["latest_period"] is None
    assert rep["alerts"] == []
    assert rep["summary"]["alert_count"] == 0


def test_report_write_roundtrip(monkeypatch, tmp_path):
    target = tmp_path / "stability_report.json"
    monkeypatch.setattr(pa, "ARCHIVE_DIR", tmp_path)
    monkeypatch.setattr(pa, "STABILITY_JSON", target)
    rep = pa.build_stability_audit(_arch(3), write=True)
    on_disk = json.loads(target.read_text(encoding="utf-8"))
    assert on_disk["summary"] == rep["summary"]
    assert on_disk["positions"]["shi"]["top8_set_streak"] == 3


def test_reconcile_all_returns_stability(monkeypatch, tmp_path):
    csv = tmp_path / "processed.csv"
    csv.write_text("period,wan,qian,bai,shi,ge\n", encoding="utf-8")
    sentinel = {"alerts": [], "summary": {"alert_count": 0}, "marker": True}
    monkeypatch.setattr(pa, "_load_archive", lambda: {})
    monkeypatch.setattr(pa, "_save_archive", lambda arch: True)
    monkeypatch.setattr(pa, "_run_enhancement_updates", lambda *a: None)
    monkeypatch.setattr(pa, "build_stability_audit", lambda arch: sentinel)

    summary = pa.reconcile_all(str(csv), latest_prediction_period=None)
    assert summary["stability"] is sentinel


def test_reconcile_all_survives_stability_failure(monkeypatch, tmp_path):
    csv = tmp_path / "processed.csv"
    csv.write_text("period,wan,qian,bai,shi,ge\n", encoding="utf-8")
    monkeypatch.setattr(pa, "_load_archive", lambda: {})
    monkeypatch.setattr(pa, "_save_archive", lambda arch: True)
    monkeypatch.setattr(pa, "_run_enhancement_updates", lambda *a: None)

    def _boom(arch):
        raise RuntimeError("audit failed")

    monkeypatch.setattr(pa, "build_stability_audit", _boom)
    summary = pa.reconcile_all(str(csv), latest_prediction_period=None)
    assert "audit failed" in summary["stability"]["error"]
    assert summary["reconciled"] == 0


def test_report_write_failure_is_swallowed(monkeypatch, tmp_path, caplog):
    """旁路报告写盘失败必须只告警，仍返回完整检测结果。"""
    blocker = tmp_path / "blocker"
    blocker.write_text("not a dir", encoding="utf-8")
    monkeypatch.setattr(pa, "ARCHIVE_DIR", blocker)
    monkeypatch.setattr(pa, "STABILITY_JSON", blocker / "stability_report.json")
    caplog.set_level(logging.WARNING, logger="PL5.scripts.prediction_archive")

    rep = pa.build_stability_audit(_arch(3), write=True)

    assert rep["n_periods"] == 3
    assert rep["positions"]["shi"]["top8_set_streak"] == 3
    assert rep["summary"]["alert_count"] > 0
    warnings = [r.getMessage() for r in caplog.records if "稳定性审计" in r.getMessage()]
    assert any("报告写盘失败" in m for m in warnings)


def test_write_false_does_not_touch_disk(monkeypatch, tmp_path):
    target = tmp_path / "never.json"
    monkeypatch.setattr(pa, "ARCHIVE_DIR", tmp_path / "never")
    monkeypatch.setattr(pa, "STABILITY_JSON", target)

    pa.build_stability_audit(_arch(2), write=False)

    assert not target.exists()


def test_reconcile_all_logs_alerts_and_overflow(monkeypatch, tmp_path, caplog):
    """10 期完全静止 → 5 位置 × (1 Top8 + 6 底模) = 35 条告警；前 20 条逐条 WARNING，余 15 条汇总。"""
    csv = tmp_path / "processed.csv"
    csv.write_text("period,wan,qian,bai,shi,ge\n", encoding="utf-8")
    monkeypatch.setattr(pa, "_load_archive", lambda: _arch(10))
    monkeypatch.setattr(pa, "_save_archive", lambda _a: True)
    monkeypatch.setattr(pa, "_run_enhancement_updates", lambda *_a, **_k: None)
    monkeypatch.setattr(pa, "ARCHIVE_DIR", tmp_path / "archive")
    monkeypatch.setattr(pa, "STABILITY_JSON", tmp_path / "archive" / "stability_report.json")
    caplog.set_level(logging.INFO, logger="PL5.scripts.prediction_archive")

    summary = pa.reconcile_all(str(csv), latest_prediction_period=None)

    assert summary["stability"]["summary"]["alert_count"] == 35
    messages = [r.getMessage() for r in caplog.records if "稳定性审计" in r.getMessage()]
    # 只逐条打印前 20 条：wan/qian 各 7 条 + bai 的 Top8 与 5 条底模 → 仅前 3 个位置可见 Top8 告警
    assert sum("Top8 集合已连续 10 期不变" in m for m in messages) == 3
    assert any("其余 15 条告警" in m for m in messages)
    assert summary["gap_ok"] is True
