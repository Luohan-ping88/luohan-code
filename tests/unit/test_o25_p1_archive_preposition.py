# -*- coding: utf-8 -*-
"""O-25 P1（2026-09-28）归档前置 + 启动期缺号告警 定向测试（全内存/tmp，不碰生产 archive）。

覆盖：
  1) archive_prediction_if_absent 幂等：同期两次调用只写一次（第一次 archived，第二次 skipped）
  2) send_report 原位置 save_prediction 语义保留：可在幂等归档后用完整信息覆盖同一条记录
  3) evaluate_continuity 两分支：存量断号(<=基线)不告警 / 新增断号或刚开奖期缺失才告警
  4) warn_if_continuity_broken：break 记 WARNING / ok 记 INFO / fault 记 WARNING，且绝不抛异常
"""

from __future__ import annotations

import json
import logging
from pathlib import Path

import pytest

import scripts.prediction_archive as pa
from src.core.data.archive_continuity import (
    KNOWN_GAP_BASELINE,
    evaluate_continuity,
    warn_if_continuity_broken,
)


def _preds():
    """构造 save_prediction 可接受的最小 predictions 结构。"""
    return {
        pos: {
            "top_k": [1, 2, 3, 4, 5, 6, 7, 8],
            "probabilities": [0.2] * 8,
            "uncertainty": 0.9,
        }
        for pos in ("wan", "qian", "bai", "shi", "ge")
    }


@pytest.fixture()
def archive_env(tmp_path, monkeypatch):
    """把 prediction_archive 的落盘路径全部指向 tmp，隔离生产 archive。"""
    adir = tmp_path / "archive"
    monkeypatch.setattr(pa, "ARCHIVE_DIR", adir)
    monkeypatch.setattr(pa, "ARCHIVE_JSON", adir / "prediction_archive.json")
    monkeypatch.setattr(pa, "REPORTS_DIR", adir / "reports")
    return adir


# ─────────────────────────────────────────────
# 1) 幂等归档
# ─────────────────────────────────────────────
class TestArchiveIfAbsentIdempotent:
    def test_first_call_archives_second_call_skips(self, archive_env):
        r1 = pa.archive_prediction_if_absent(2026999, _preds(), source="final_prediction")
        assert r1["action"] == "archived"
        arch = json.loads(pa.ARCHIVE_JSON.read_text(encoding="utf-8"))
        assert "2026999" in arch
        assert arch["2026999"]["source"] == "final_prediction"

        r2 = pa.archive_prediction_if_absent(2026999, _preds(), source="final_prediction")
        assert r2["action"] == "skipped"
        assert r2["rec"] is None

        # 只写一次：记录内容与第一次完全一致（未被第二次覆盖改写 predicted_at 等）
        arch2 = json.loads(pa.ARCHIVE_JSON.read_text(encoding="utf-8"))
        assert arch2["2026999"] == arch["2026999"]
        assert len(arch2) == 1  # 台账中只有这一条

    def test_different_periods_both_archived(self, archive_env):
        assert pa.archive_prediction_if_absent(2026901, _preds())["action"] == "archived"
        assert pa.archive_prediction_if_absent(2026902, _preds())["action"] == "archived"
        arch = json.loads(pa.ARCHIVE_JSON.read_text(encoding="utf-8"))
        assert set(arch) == {"2026901", "2026902"}

    def test_never_raises_on_bad_payload(self, archive_env):
        # payload 不可序列化 / 结构错误 → 降级 failed，不向调用方抛异常
        bad = {"wan": {"top_k": object()}}
        r = pa.archive_prediction_if_absent(2026988, bad, source="final_prediction")
        assert r["action"] in {"archived", "failed", "skipped"}  # 只断言不抛出

    def test_send_report_overwrite_semantics_preserved(self, archive_env):
        """幂等前置归档后，send_report 原位置的 save_prediction 仍可覆盖补全邮件信息。"""
        pa.archive_prediction_if_absent(2026977, _preds(), source="final_prediction")
        rec = pa.save_prediction(
            period=2026977, predictions=_preds(), email_html="<html>mail</html>",
            source="email",
        )
        arch = json.loads(pa.ARCHIVE_JSON.read_text(encoding="utf-8"))
        assert arch["2026977"]["source"] == "email"
        assert (pa.REPORTS_DIR / "email_2026977.html").read_text(encoding="utf-8") == (
            "<html>mail</html>"
        )
        assert rec["period"] == 2026977


# ─────────────────────────────────────────────
# 2) 缺号告警
# ─────────────────────────────────────────────
def _write_archive(path: Path, periods):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps({str(p): {"period": p} for p in periods}, ensure_ascii=False),
        encoding="utf-8",
    )


def _write_history(path: Path, periods):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "\n".join(f"{p} 2026-09-01 1 2 3 4 5 1000 1 100000" for p in periods) + "\n",
        encoding="utf-8",
    )


class _FakeLogger:
    def __init__(self):
        self.records = []

    def _log(self, lvl, msg):
        self.records.append((lvl, str(msg)))

    def debug(self, m, *a, **k):
        self._log("DEBUG", m)

    def info(self, m, *a, **k):
        self._log("INFO", m)

    def warning(self, m, *a, **k):
        self._log("WARNING", m)

    def error(self, m, *a, **k):
        self._log("ERROR", m)


class TestContinuityWarn:
    def _env(self, tmp_path, arch_periods, hist_periods):
        a = tmp_path / "a.json"
        h = tmp_path / "h.txt"
        _write_archive(a, arch_periods)
        _write_history(h, hist_periods)
        return a, h

    def test_within_baseline_no_warning(self, tmp_path):
        """断号数 <= 已知基线 → status=ok，不触发 WARNING（存量债务不制造噪音）。"""
        # 区间 [100,105] 缺 1 期（103，< 基线 5），且最新开奖 105 已有预测
        a, h = self._env(tmp_path, [100, 101, 102, 104, 105], list(range(100, 106)))
        log = _FakeLogger()
        res = warn_if_continuity_broken(log, a, h)
        assert res["status"] == "ok"
        assert res["n_gaps"] == 1
        assert res["new_gaps"] is False
        assert not any(lvl == "WARNING" for lvl, _ in log.records)

    def test_new_gaps_over_baseline_warns(self, tmp_path):
        """断号数 > 基线 → WARNING，且文案只点名基线之外的新增缺期。"""
        lo = 200
        arch = [p for p in range(lo, lo + 12) if p not in {202, 203, 205, 206, 208, 209}]
        hist = list(range(lo, lo + 10))
        a, h = self._env(tmp_path, arch, hist)
        log = _FakeLogger()
        res = warn_if_continuity_broken(log, a, h)
        assert res["status"] == "break"
        assert res["new_gaps"] is True
        warns = [m for lvl, m in log.records if lvl == "WARNING"]
        assert any("断号新增" in m for m in warns)
        assert any("202" in m for m in warns)

    def test_missing_last_draw_warns_even_within_baseline(self, tmp_path):
        """刚开奖期不在台账 → 即使断号总数未超基线也告警（断号已成型）。"""
        # 105 是最新开奖但不在台账（被跳号），区间内缺期 2 期（< 基线）
        a, h = self._env(tmp_path, [100, 101, 102, 103, 104], list(range(100, 106)))
        log = _FakeLogger()
        res = warn_if_continuity_broken(log, a, h)
        assert res["status"] == "break"
        assert res["missing_last_draw"] is True
        assert res["last_draw"] == 105
        warns = [m for lvl, m in log.records if lvl == "WARNING"]
        assert any("断号成型" in m and "105" in m for m in warns)

    def test_just_drawn_issue_present_is_ok(self, tmp_path):
        """data_fetch 时刻的正常状态：最新开奖期已在台账（latest_pred 可等于 last_draw）。"""
        a, h = self._env(tmp_path, [100, 101, 102, 103], list(range(100, 104)))
        log = _FakeLogger()
        res = warn_if_continuity_broken(log, a, h)
        assert res["status"] == "ok"
        assert res["missing_last_draw"] is False

    def test_fault_does_not_raise_and_warns(self, tmp_path):
        log = _FakeLogger()
        res = warn_if_continuity_broken(log, tmp_path / "missing.json", tmp_path / "h.txt")
        assert res["status"] == "fault"
        assert any(lvl == "WARNING" for lvl, _ in log.records)

    def test_pure_evaluate_is_read_only(self, tmp_path):
        a, h = self._env(tmp_path, [100, 101], [100, 101])
        before_a, before_h = a.read_bytes(), h.read_bytes()
        evaluate_continuity(a, h)
        assert a.read_bytes() == before_a
        assert h.read_bytes() == before_h

    def test_baseline_value_is_five(self):
        """已知基线 = 2026-09-28 根因核查确认的 5 期存量断号。"""
        assert KNOWN_GAP_BASELINE == 5
