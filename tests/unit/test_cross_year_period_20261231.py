"""跨年重置回归锁（2026-12-31）。

期号格式 ``YYYYNNN``：每年内 seq 递增，**跨年归零为 YYYY001**。
2026-12-31 晚间产出的是 2027-01-01 开奖期的预测 ⇒ 目标期必须是 ``2027001``，
绝不能被 ``last + 1`` 算成 ``2026352``（不存在的期号）。

本文件锁定三处会因 ``+1`` 在跨年时算错的生产路径：
1. ``scripts/run_daily_core.py``：日循环核心六段执行器的预测产物期号/报告期号；
2. ``src/app/auto_scheduler_v8.py::task_param_bank``：参数库候选以目标期为键，
   算错 ⇒ 永不与真实开奖对账；
3. ``src/core/learning/counterfactual_ledger.py::_current_target_period``：
   自学习台账的 target_period JOIN 键，算错 ⇒ 样本静默丢失。
"""

from __future__ import annotations

import importlib.util
import json
import sys
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pandas as pd

from src.core.adaptive.period_calendar import compute_next_period

_REPO = Path(__file__).resolve().parents[2]
_SCRIPT = _REPO / "scripts" / "run_daily_core.py"
_POSITIONS = ["wan", "qian", "bai", "shi", "ge"]


def _load_daily_core():
    spec = importlib.util.spec_from_file_location("_run_daily_core_cross_year", _SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["_run_daily_core_cross_year"] = mod
    spec.loader.exec_module(mod)
    return mod


def test_compute_next_period_resets_at_year_boundary():
    """2026-12-31（当年最后交易日）→ 2027-01-01 开奖 ⇒ 2027001。"""
    assert date(2026, 12, 31).year == 2026
    assert compute_next_period(2026351, "2026-12-31") == "2027001"
    # 年内常规推进不受影响
    assert compute_next_period(2026348, "2026-12-28") == "2026349"


def test_run_daily_core_prediction_period_resets_to_2027001(monkeypatch, tmp_path):
    """日循环核心执行器在 2026-12-31 产出 prediction_2027001.json，而非 2026352。"""
    mod = _load_daily_core()
    import src.core.config as cfg
    import src.core.data.collector as collector_mod

    results = tmp_path / "results"
    logs = tmp_path / "logs"
    monkeypatch.setattr(cfg, "LOGS_DIR", logs)
    monkeypatch.setattr(cfg, "RESULTS_DIR", results)
    monkeypatch.setattr(mod, "ROOT", tmp_path)
    monkeypatch.setattr(
        mod, "build_features", lambda df: (df, list(_POSITIONS), {"ridealong_dropped": 0})
    )

    df = pd.DataFrame(
        {
            "period": [2026350, 2026351],
            "date": ["2026-12-30", "2026-12-31"],
            **{p: [1, 2] for p in _POSITIONS},
        }
    )

    class _Collector:
        def update_data(self):
            return df

    monkeypatch.setattr(collector_mod, "PL5DataCollector", _Collector)

    class _Predictor:
        def fit(self, *_a, **_k):
            return self

        def save_models(self, training_samples=0):
            pass

        def predict(self, _row, _recent, top_k=8, period=None):
            return {
                p: {"top_k": list(range(8)), "probabilities": [0.1] * 8}
                for p in _POSITIONS
            }

    monkeypatch.setitem(
        sys.modules,
        "src.core.models.enhanced_predictor",
        SimpleNamespace(EnhancedPL5Predictor=lambda *a, **k: _Predictor()),
    )
    monkeypatch.setattr(sys, "argv", ["run_daily_core.py", "--skip-oos", "--skip-email"])

    assert mod.main() == 0

    pred_file = results / "prediction_2027001.json"
    assert pred_file.exists(), "跨年预测期号必须重置为 2027001（不是 2026352）"
    pred = json.loads(pred_file.read_text(encoding="utf-8"))
    assert pred["period"] == "2027001"
    assert pred["based_on_period"] == "2026351"

    manifest = json.loads(next(results.glob("daily_run_*.json")).read_text(encoding="utf-8"))
    assert manifest["stages"]["predict"]["period"] == "2027001"


def test_counterfactual_target_period_resets_at_year_boundary(tmp_path, monkeypatch):
    """自学习台账 target_period 推断在跨年时必须为 2027001（JOIN 键不能错）。"""
    from src.core.learning import counterfactual_ledger as cl

    hist = tmp_path / "data" / "raw" / "pl5_history.txt"
    hist.parent.mkdir(parents=True, exist_ok=True)
    hist.write_text(
        "2026350 2026-12-30 1 2 3 4 5 0 0 0\n"
        "2026351 2026-12-31 1 2 3 4 5 0 0 0\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(cl, "_ROOT", tmp_path)
    monkeypatch.setattr(cl, "_TP_CACHE", {"date": None, "value": None})

    assert cl._current_target_period() == 2027001


def test_param_bank_target_period_passes_latest_date():
    """参数库候选目标期必须带最新开奖日期调用 compute_next_period（否则跨年 +1）。"""
    src = (_REPO / "src" / "app" / "auto_scheduler_v8.py").read_text(encoding="utf-8")
    start = src.index("def task_param_bank")
    end = src.index("def ", src.index("def task_param_bank") + 10)
    body = src[start:end]
    assert "compute_next_period(_latest, _latest_date)" in body
    assert "pl5_processed.csv" in body


# ── 2027-01-01 首发期：归档连续性闸门不可臆造跨年空洞 ──────────────────────


def _arch_with_range(start: int, end: int) -> dict:
    return {str(p): {"period": p} for p in range(start, end + 1)}


def test_archive_gap_no_phantom_internal_holes_across_year():
    """完整 2026 归档 + 首个 2027 期：不得出现 2026352…2027000 幻影空洞。"""
    import scripts.prediction_archive as pa

    arch = _arch_with_range(2026070, 2026351)
    arch["2027001"] = {"period": 2027001}
    r = pa.check_archive_gap(arch, latest_prediction_period=2027001)
    assert r["ok"] is True
    assert r["internal_missing"] == []
    assert r["new_internal_missing"] == []
    assert pa.should_fail_reconcile(
        {"gap_ok": r["ok"], "new_internal_gaps": r["new_internal_missing"]}
    ) is False


def test_archive_gap_still_detects_missing_year_end_period():
    """上一年末期 2026351 缺失，即使 2027001 已在档也必须被发现。"""
    import scripts.prediction_archive as pa

    arch = _arch_with_range(2026070, 2026350)
    arch["2027001"] = {"period": 2027001}
    r = pa.check_archive_gap(arch, latest_prediction_period=2027001)
    assert r["internal_missing"] == [2026351]


def test_archive_gap_tail_missing_across_year_is_not_650_phantom():
    import scripts.prediction_archive as pa

    arch = _arch_with_range(2026070, 2026351)
    r = pa.check_archive_gap(arch, latest_prediction_period=2027001)
    assert r["ok"] is False
    assert r["missing"] == [2027001], "尾部缺口只能报 2027001，不得臆造 2026352…2027000"


def test_archive_gap_cold_start_across_year():
    import scripts.prediction_archive as pa

    arch = _arch_with_range(2026070, 2026348)
    r = pa.check_archive_gap(arch, None, processed_max_period=2027001)
    assert r["ok"] is False
    assert r["missing"] == [2026349, 2026350, 2026351, 2027001]


def test_audit_archive_consistency_gap_report_across_year():
    from scripts import audit_archive_consistency as audit

    arch = _arch_with_range(2026070, 2026351)
    arch["2027001"] = {"period": 2027001}
    rep = audit.gap_report(arch, processed_max=2027001)
    assert rep["ok"] is True
    assert rep["internal_missing"] == []
    assert rep["tail_missing"] == []


def test_email_report_based_on_period_uses_latest_period_not_minus_one():
    """邮件「基于数据」必须是数据区间（首发期→最新期），不能 int(period)-1=2027000。"""
    from src.app.email_sender import generate_html_report

    preds = {
        p: {"top_k": list(range(8)), "probabilities": [0.1] * 8}
        for p in _POSITIONS
    }
    html = generate_html_report("2027001", preds, {}, 300, "2026351", "2004001")
    assert "第2004001期至2026351期" in html
    assert "2027000" not in html

    # 缺首期时退化为最新一期，仍不得回落到 period-1
    html_no_first = generate_html_report("2027001", preds, {}, 300, "2026351")
    assert "第2026351期" in html_no_first
    assert "2027000" not in html_no_first


def test_continuity_cli_accepts_cross_year_rollover(tmp_path, capsys):
    """台账最新 2027001 对 2026-12-31 末行属正常跨年推进，不得误报「超前」。"""
    sys.path.insert(0, str(_REPO / "scripts"))
    import check_prediction_archive_continuity as cac

    a, h = tmp_path / "a.json", tmp_path / "h.txt"
    periods = [2026350, 2026351]
    a.write_text(
        json.dumps({str(p): {"period": p} for p in periods + [2027001]}),
        encoding="utf-8",
    )
    h.write_text(
        "2026350 2026-12-30 1 2 3 4 5 0 0 0\n"
        "2026351 2026-12-31 1 2 3 4 5 0 0 0\n",
        encoding="utf-8",
    )
    assert cac.main(["--archive", str(a), "--history", str(h)]) == 0
    out = capsys.readouterr().out
    assert "[超前]" not in out


def test_process_metrics_target_period_resets_across_year(tmp_path, monkeypatch):
    import scripts.process_metrics_snapshot as pm

    csv_path = tmp_path / "pl5_processed.csv"
    csv_path.write_text(
        "period,date,wan,qian,bai,shi,ge\n"
        "2026350,2026-12-30,1,2,3,4,5\n"
        "2026351,2026-12-31,1,2,3,4,5\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(
        pm,
        "compute_process_metrics",
        lambda hist, prereg: {
            "persistence": {},
            "switch_frequency": {},
            "n_series": 0,
            "reading_notes": [],
        },
    )
    monkeypatch.setattr(
        pm,
        "_raw_source_meta",
        lambda: {
            "status": "ok",
            "last_period": "2026351",
            "last_digits": [1, 2, 3, 4, 5],
        },
    )
    snap = pm.build_snapshot(csv_path)
    assert snap["last_period"] == "2026351"
    assert snap["target_period"] == "2027001"

