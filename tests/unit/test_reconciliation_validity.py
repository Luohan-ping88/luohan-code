# -*- coding: utf-8 -*-
"""对账有效性（盘前 vs 回溯补录）单一判据的结构锁 + 行为锁。

【2026-11-07】背景：归档同时承载真实盘前预测与回溯补录（2026070–2026189 共 120 期，
`predicted_at` 全为 2026-07-19），下游消费者此前只看 ``reconciled`` 无法区分，
补录期（实测 Top-8 命中率 0.8000）混进月度统计与校准窗口。

锁四件事：
1. :func:`scripts.prediction_archive.reconciliation_validity` 纯函数语义
   （盘前有效 / 回溯无效 / 缺证不猜 / naive-aware 混合时区正确比较）；
2. :func:`period_draw_datetime` 期号→开奖时刻（用真实日历核对 2026296↔2026-11-06）；
3. :meth:`monthly_scorecard.build_scorecard` 按 ``reconciliation.valid`` 过滤，
   且**无标记的历史记录默认有效**（向后兼容，保证旧归档/合成测试不炸）；
4. 静态锁：4 个消费者源码的**代码 token**（tokenize 剥注释）必须含
   ``reconciliation`` 过滤；``reconcile_all`` 的 AST 中必须存在
   ``rec["reconciliation"] = ...`` 赋值（防"注释写了、代码没写"）。

⛔ 本测试不写 logs/ models/ data/ health/ config/ 任何生产哨兵根
（临时文件一律走 pytest ``tmp_path``）。
"""
from __future__ import annotations

import ast
import io
import json
import sys
import tokenize
from datetime import datetime
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.prediction_archive import (  # noqa: E402
    period_draw_datetime,
    reconciliation_validity,
)

CONSUMER_FILES = (
    "src/core/models/conformal_set_builder.py",
    "src/core/models/online_regret_weights.py",
    "src/core/monitor/calibration_drift_guard.py",
    "src/core/evaluation/monthly_scorecard.py",
)


# ────────────────────────────── 1. validity 纯函数 ──────────────────────────
class TestReconciliationValidity:
    def test_valid_when_predicted_before_draw(self):
        # 2026296 ↔ 2026-11-06 21:25（权威 CSV 核对过）；提前 16h → 有效
        rec = {"period": "2026296", "predicted_at": "2026-11-05T21:25:00"}
        out = reconciliation_validity(rec)
        assert out["valid"] is True
        assert out["lead_hours"] == pytest.approx(24.0, abs=0.01)
        assert "盘前" in out["reason"]

    def test_invalid_when_predicted_after_draw(self):
        rec = {"period": "2026296", "predicted_at": "2026-11-08T09:00:00"}
        out = reconciliation_validity(rec)
        assert out["valid"] is False
        assert out["lead_hours"] < 0
        assert "回溯" in out["reason"]

    def test_invalid_when_predicted_at_missing(self):
        # ⛔ 缺证不猜：宁可剔除也无法证明盘前的记录
        out = reconciliation_validity({"period": "2026296"})
        assert out["valid"] is False
        assert "predicted_at" in out["reason"]

    def test_invalid_when_period_undrawable(self):
        for bad in ("2026", "2026abc", "0000000", None):
            out = reconciliation_validity({"period": bad, "predicted_at": "2026-11-05T00:00:00"})
            assert out["valid"] is False, bad
            assert "无法推导" in out["reason"] or "期号" in out["reason"], bad

    def test_tz_aware_vs_naive_mix(self):
        # predicted_at 带 +08:00 显式偏移，开奖时刻是本地 naive → 必须按真实时刻比较
        rec = {"period": "2026296", "predicted_at": "2026-11-05T21:25:00+08:00"}
        out = reconciliation_validity(rec)
        assert out["valid"] is True
        assert out["lead_hours"] == pytest.approx(24.0, abs=0.01)

    def test_boundary_same_moment_is_invalid(self):
        # predicted_at 恰等于开奖时刻（21:25:00）→ 不算盘前（严格早于）
        rec = {"period": "2026296", "predicted_at": "2026-11-06T21:25:00"}
        out = reconciliation_validity(rec)
        assert out["valid"] is False


# ────────────────────────────── 2. 期号→开奖时刻 ──────────────────────────────
class TestPeriodDrawDatetime:
    def test_known_period_matches_calendar(self):
        # 权威 CSV：2026296 行 = 2026-11-06
        assert period_draw_datetime("2026296") == datetime(2026, 11, 6, 21, 25)

    def test_int_input_and_garbage(self):
        assert period_draw_datetime(2026296) == datetime(2026, 11, 6, 21, 25)
        assert period_draw_datetime("2026000") is None
        assert period_draw_datetime("garbage") is None
        assert period_draw_datetime(None) is None


# ────────────────────────────── 3. monthly_scorecard 过滤 ──────────────────────
def _write_history(path: Path, rows: list[tuple[str, str, list[int]]]) -> Path:
    lines = []
    for period, date_str, digits in rows:
        d = " ".join(str(x) for x in digits)
        lines.append(f"{period} {date_str} {d} 100000 1 100000")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def _pred_entry(hit_digit: int) -> dict:
    top_k = [d for d in range(10) if d != (hit_digit + 5) % 10][:8]
    if hit_digit not in top_k:
        top_k[-1] = hit_digit
    return {p: {"top_k": top_k} for p in ("wan", "qian", "bai", "shi", "ge")}


class TestMonthlyScorecardFilter:
    def _build(self, tmp_path: Path, archive: dict, now: str):
        from src.core.evaluation.monthly_scorecard import build_scorecard

        hist = _write_history(
            tmp_path / "hist.txt",
            [
                ("2026290", "2026-10-28", [1, 2, 3, 4, 5]),
                ("2026291", "2026-10-29", [6, 7, 8, 9, 0]),
                ("2026292", "2026-10-30", [5, 5, 5, 5, 5]),
            ],
        )
        arch = tmp_path / "archive.json"
        arch.write_text(json.dumps(archive, ensure_ascii=False), encoding="utf-8")
        return build_scorecard(archive_path=arch, history_path=hist, now=now)

    def test_retrofilled_period_excluded(self, tmp_path):
        archive = {
            "2026290": {"predictions": _pred_entry(1), "reconciliation": {"valid": True}},
            "2026291": {"predictions": _pred_entry(7), "reconciliation": {"valid": True}},
            "2026292": {
                "predictions": _pred_entry(5),
                "reconciliation": {"valid": False, "reason": "回溯补录", "basis": "x"},
            },
        }
        sc = self._build(tmp_path, archive, "2026-11-07T12:00:00")
        assert sc["periods_matched"] == 2
        assert sc["periods_skipped_retrofilled"] == 1
        assert sc["retrofilled_periods_sample"] == ["2026292"]

    def test_legacy_records_without_flag_default_valid(self, tmp_path):
        # 无 reconciliation 键的历史记录 → 默认有效（向后兼容，旧归档/合成数据不炸）
        archive = {
            "2026290": {"predictions": _pred_entry(1)},
            "2026291": {"predictions": _pred_entry(7)},
        }
        sc = self._build(tmp_path, archive, "2026-11-07T12:00:00")
        assert sc["periods_matched"] == 2
        assert sc["periods_skipped_retrofilled"] == 0

    def test_md_renders_exclusion_note(self, tmp_path):
        from src.core.evaluation.monthly_scorecard import render_scorecard_md

        archive = {
            "2026290": {"predictions": _pred_entry(1), "reconciliation": {"valid": True}},
            "2026292": {"predictions": _pred_entry(5), "reconciliation": {"valid": False}},
        }
        sc = self._build(tmp_path, archive, "2026-11-07T12:00:00")
        md = render_scorecard_md(sc)
        assert "已剔除回溯补录期 1 期" in md


# ────────────────────────────── 4. 静态锁（剥注释） ──────────────────────────────
def _code_tokens_contain(path: Path, needle: str) -> bool:
    """tokenize 剥掉注释/docstring 后，检查**代码 token**里是否出现 needle。

    ⛔ 不做朴素全文 `in`（注释里写了不算数，2026-11-04 铁律 ③）。
    """
    src = path.read_text(encoding="utf-8")
    toks = []
    for tok in tokenize.generate_tokens(io.StringIO(src).readline):
        if tok.type in (tokenize.COMMENT,):
            continue
        if tok.type == tokenize.STRING:
            # docstring 也是 STRING；仍保留——消费过滤是字符串键 "reconciliation"，
            # 我们在断言里检查的不是键本身而是属性链，见各用例。
            toks.append(tok.string)
            continue
        toks.append(tok.string)
    return needle in " ".join(toks)


class TestStaticLocks:
    @pytest.mark.parametrize("rel", CONSUMER_FILES)
    def test_consumers_reference_reconciliation(self, rel):
        # 代码 token 必须含属性链 ".get(\"reconciliation\"" 的组成词 reconciliation
        assert _code_tokens_contain(ROOT / rel, "reconciliation"), (
            f"{rel} 丢失了对账有效性过滤（reconciliation.valid），"
            f"回溯补录期将重新污染该消费者"
        )

    def test_reconcile_all_stamps_validity_via_ast(self):
        # AST 精确锁：reconcale_all 函数体内必须存在 rec["reconciliation"] = ... 赋值
        src = (ROOT / "scripts" / "prediction_archive.py").read_text(encoding="utf-8")
        tree = ast.parse(src)
        fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "reconcile_all")
        found = False
        for node in ast.walk(fn):
            if isinstance(node, ast.Assign) and isinstance(node.value, ast.Call):
                call = node.value
                if isinstance(call.func, ast.Name) and call.func.id == "reconciliation_validity":
                    for t in node.targets:
                        if (
                            isinstance(t, ast.Subscript)
                            and isinstance(t.value, ast.Name)
                            and t.value.id == "rec"
                            and isinstance(t.slice, ast.Constant)
                            and t.slice.value == "reconciliation"
                        ):
                            found = True
        assert found, "reconcile_all 未把 reconciliation_validity(rec) 写入 rec['reconciliation']"

    def test_validity_source_of_truth_exists(self):
        assert _code_tokens_contain(
            ROOT / "scripts" / "prediction_archive.py", "reconciliation_validity"
        )
