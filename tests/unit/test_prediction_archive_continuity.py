# -*- coding: utf-8 -*-
"""O-25 / P0：预测台账期号连续性检查脚本的定向测试（临时文件，不碰生产数据）。"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "check_prediction_archive_continuity.py"
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))
import check_prediction_archive_continuity as cac  # noqa: E402


def _write_archive(path: Path, periods):
    payload = {str(p): {"period": str(p), "predictions": {}} for p in periods}
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def _write_history(path: Path, periods):
    lines = [f"{p} 2026-09-01 1 2 3 4 5 1000 1 100000" for p in periods]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def test_no_gap_exit_zero(tmp_path):
    a, h = tmp_path / "a.json", tmp_path / "h.txt"
    _write_archive(a, [100, 101, 102])
    _write_history(h, [100, 101, 102])
    # 台账最新 102，开奖末行 102 -> 期望最新预测 103，故为"落后"；为测纯连续，令开奖末行=101
    _write_history(h, [100, 101])
    assert cac.main(["--archive", str(a), "--history", str(h)]) == 0


def test_gap_detected_exit_one(tmp_path):
    a, h = tmp_path / "a.json", tmp_path / "h.txt"
    _write_archive(a, [100, 102, 103])
    _write_history(h, [100, 101, 102])
    rc = cac.main(["--archive", str(a), "--history", str(h)])
    assert rc == 1
    assert cac.find_gaps([100, 102, 103], [100, 101, 102])[0] == [101]


def test_missing_current_period_is_flagged(tmp_path):
    """台账最新 != 开奖末行+1 -> 视为落后（本轮预测未入库）。"""
    a, h = tmp_path / "a.json", tmp_path / "h.txt"
    _write_archive(a, [100, 101, 102])
    _write_history(h, [100, 101, 102, 103])
    assert cac.main(["--archive", str(a), "--history", str(h)]) == 1


def test_ahead_period_is_flagged_not_misreported(tmp_path, capsys):
    """台账最新 > 开奖末行+1 = 超前（交叉审查 🟡）：exit=1 且文案必须是「超前」而非「落后」。"""
    a, h = tmp_path / "a.json", tmp_path / "h.txt"
    _write_archive(a, [100, 101, 102, 103])
    _write_history(h, [100, 101])
    rc = cac.main(["--archive", str(a), "--history", str(h)])
    assert rc == 1
    out = capsys.readouterr().out
    assert "[超前]" in out, out
    assert "[落后]" not in out, out


def test_fault_exit_two(tmp_path):
    a, h = tmp_path / "missing.json", tmp_path / "h.txt"
    _write_history(h, [100])
    assert cac.main(["--archive", str(a), "--history", str(h)]) == 2


def test_read_only_no_write(tmp_path):
    """脚本必须只读：不得改动输入文件。"""
    a, h = tmp_path / "a.json", tmp_path / "h.txt"
    _write_archive(a, [100, 101])
    _write_history(h, [100])
    before_a, before_h = a.read_bytes(), h.read_bytes()
    cac.main(["--archive", str(a), "--history", str(h)])
    assert a.read_bytes() == before_a
    assert h.read_bytes() == before_h


@pytest.mark.parametrize("hist_extra", [[99], [104]])
def test_out_of_range_periods_ignored(tmp_path, hist_extra):
    """区间外的开奖期号（回填前/未产出）不算断号。"""
    a, h = tmp_path / "a.json", tmp_path / "h.txt"
    _write_archive(a, [100, 101])
    _write_history(h, hist_extra + [100])
    gaps, lo, hi = cac.find_gaps([100, 101], sorted(hist_extra + [100]))
    assert gaps == []
    assert (lo, hi) == (100, 101)
