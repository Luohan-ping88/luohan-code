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


# ── 跨年枚举器 iter_canonical_periods 直接边界锁 ──────────────────────
class TestIterCanonicalPeriods:
    """``iter_canonical_periods`` 是本次跨年修复的核心枚举器。

    归档断号闸门 / 审计 / 冷启动都依赖它「按 YYYYNNN 逐年枚举、跨年从 001 起」；
    一旦退回 ``range(int)`` 或边界算错，2027 首期起每晚对账都会臆造 649 个幻影
    断号并 fail。这里直接锁它的边界语义（此前只被 check_archive_gap 间接覆盖）。
    """

    def test_invalid_or_reversed_range_yields_nothing(self):
        import scripts.prediction_archive as pa

        assert list(pa.iter_canonical_periods("x", 10)) == []
        assert list(pa.iter_canonical_periods(2027001, 2026351)) == []

    def test_same_year_is_contiguous(self):
        import scripts.prediction_archive as pa

        assert list(pa.iter_canonical_periods(2026348, 2026351)) == [
            2026348,
            2026349,
            2026350,
            2026351,
        ]

    def test_cross_year_boundary_has_no_phantom_sequence(self):
        """2026351 → 2027001：绝不得枚举出 2026352…2027000 的幻影期号。"""
        import scripts.prediction_archive as pa

        seq = list(pa.iter_canonical_periods(2026351, 2027001))
        assert seq == [2026351, 2027001]
        assert not any(2026352 <= p <= 2027000 for p in seq)

    def test_multi_year_stays_sorted_and_fills_by_calendar(self):
        import scripts.prediction_archive as pa

        seq = list(pa.iter_canonical_periods(2025350, 2027001))
        assert seq[0] == 2025350 and seq[-1] == 2027001
        assert 2026001 in seq, "中间完整年份必须从 001 起枚举"
        assert 2026352 not in seq, "2026 年内序号上限应取开奖日历总数，不臆造"
        assert seq == sorted(set(seq)), "枚举结果必须升序且无重复"

    def test_unparsable_present_entries_are_ignored(self):
        import scripts.prediction_archive as pa

        assert list(pa.iter_canonical_periods(2026350, 2026351, ["bad", object()])) == [
            2026350,
            2026351,
        ]

    def test_calendar_unavailable_falls_back_without_phantom(self, monkeypatch):
        """开奖日历不可用 ⇒ 该年按「已观测上限」处理，宁可少报也不臆造幻影期号。"""
        import scripts.prediction_archive as pa
        import src.core.adaptive.period_calendar as pc

        monkeypatch.setattr(pc, "seq_within_year", lambda _d: (_ for _ in ()).throw(RuntimeError("no cal")))
        assert pa._draw_days_in_year(2026) == 0
        # 无法得知 2026 年内上限 ⇒ 该年尾部不枚举（宁可少报 2026351，也不臆造幻影期号）
        assert list(pa.iter_canonical_periods(2026351, 2027001)) == [2027001]


# ── 连续性体检的下一期推算回退边界 ────────────────────────────────────
def _load_continuity():
    sys.path.insert(0, str(_REPO / "scripts"))
    import check_prediction_archive_continuity as cac

    return cac


class TestExpectedNextPeriod:
    """``expected_next_period``：有 7 位末行+日期走开奖日历，其余保守 +1。

    回退分支决定体检脚本在缺 history / 合成小期号 / 末行不匹配时是否误报，
    此前只有「正常跨年 rollover」这一条被 CLI 用例间接覆盖。
    """

    def test_without_history_falls_back_to_plus_one(self):
        cac = _load_continuity()
        assert cac.expected_next_period(2026351, None) == 2026352

    def test_synthetic_small_period_never_uses_calendar(self, tmp_path):
        cac = _load_continuity()
        hist = tmp_path / "july.txt"
        hist.write_text("12345 2026-12-31 1 2 3 4 5\n", encoding="utf-8")
        assert cac.expected_next_period(12345, hist) == 12346

    def test_mismatched_history_tail_falls_back(self, tmp_path):
        cac = _load_continuity()
        hist = tmp_path / "stale.txt"
        hist.write_text("2026350 2026-12-30 1 2 3 4 5\n", encoding="utf-8")
        assert cac.expected_next_period(2026351, hist) == 2026352

    def test_matching_history_tail_uses_draw_calendar(self, tmp_path):
        cac = _load_continuity()
        hist = tmp_path / "fresh.txt"
        hist.write_text(
            "2026350 2026-12-30 1 2 3 4 5\n2026351 2026-12-31 1 2 3 4 5\n",
            encoding="utf-8",
        )
        assert cac.expected_next_period(2026351, hist) == 2027001

    def test_unreadable_history_falls_back_to_plus_one(self, tmp_path):
        """history 不可读（如传了目录）时不得抛出，保守回退 +1。"""
        cac = _load_continuity()
        assert cac.expected_next_period(2026351, tmp_path) == 2026352


# ── 邮件「基于数据」单期边界 ──────────────────────────────────────────
def test_email_single_period_shows_single_not_degenerate_range():
    """首期==最新期（仅一期样本）时必须是「第X期」，不得显示「第X期至X期」。"""
    from src.app.email_sender import generate_html_report

    preds = {
        p: {"top_k": list(range(8)), "probabilities": [0.1] * 8}
        for p in _POSITIONS
    }
    html = generate_html_report("2027001", preds, {}, 300, "2027001", "2027001")
    assert "第2027001期" in html
    assert "第2027001期至2027001期" not in html

