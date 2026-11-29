"""过程监控单一真源回归锁（2026-10-25 审计 A1）。

背景：过程监控曾有三份实现——主链 `task_process_monitor`、`daily_check.check_process_monitor`
重算、`scripts/process_monitor_report.py` 写同名文件。同一指标三个真相。

修复：`daily_check` 优先复用主链产物，判据只有一条——产物里的 `history_last_period`
是否等于当前历史末行期号。相等即复用，不等/缺失/损坏才重算。

本锁只测"选哪条路径"的判定，不跑 MC（避免 8s×N 的慢测）。
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
DAILY_CHECK = ROOT / "scripts" / "daily_check.py"

sys.path.insert(0, str(ROOT))


@pytest.fixture(scope="module")
def dc():
    spec = importlib.util.spec_from_file_location("_dc_single_source", DAILY_CHECK)
    module = importlib.util.module_from_spec(spec)
    sys.modules["_dc_single_source"] = module
    spec.loader.exec_module(module)
    return module


def _write_result(dirpath: Path, name: str, payload: dict) -> Path:
    path = dirpath / name
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return path


def test_reuse_when_period_matches(dc, tmp_path):
    """期号一致 ⇒ 复用，且不触发重算。"""
    _write_result(tmp_path, "process_monitor_20261024.json",
                  {"process_status": "normal", "history_last_period": 2026283})
    dc.PROCESS_MONITOR_RESULTS_DIR = tmp_path
    payload, reason = dc._reuse_process_monitor(2026283)
    assert payload is not None
    assert payload["process_status"] == "normal"
    assert "复用" in reason


def test_no_reuse_when_period_differs(dc, tmp_path):
    """数据已更新（新一期开奖）⇒ 旧结论作废，必须重算。"""
    _write_result(tmp_path, "process_monitor_20261024.json",
                  {"process_status": "normal", "history_last_period": 2026283})
    dc.PROCESS_MONITOR_RESULTS_DIR = tmp_path
    payload, reason = dc._reuse_process_monitor(2026284)
    assert payload is None
    assert "期号不一致" in reason


def test_no_reuse_when_field_missing(dc, tmp_path):
    """老格式产物（无 history_last_period）⇒ 不可复用，回退重算。"""
    _write_result(tmp_path, "process_monitor_20260101.json",
                  {"process_status": "normal"})
    dc.PROCESS_MONITOR_RESULTS_DIR = tmp_path
    payload, reason = dc._reuse_process_monitor(2026283)
    assert payload is None
    assert "history_last_period" in reason


def test_no_reuse_when_corrupt(dc, tmp_path):
    (tmp_path / "process_monitor_20261025.json").write_text("{oops", encoding="utf-8")
    dc.PROCESS_MONITOR_RESULTS_DIR = tmp_path
    payload, reason = dc._reuse_process_monitor(2026283)
    assert payload is None
    assert reason == "产物不可读"


def test_no_reuse_when_empty_dir(dc, tmp_path):
    dc.PROCESS_MONITOR_RESULTS_DIR = tmp_path
    payload, reason = dc._reuse_process_monitor(2026283)
    assert payload is None
    assert reason == "无主链产物"


def test_pick_latest_result_file(dc, tmp_path):
    """多个日期文件时取最新（按文件名日期序），不得取到更旧的。"""
    _write_result(tmp_path, "process_monitor_20261023.json",
                  {"process_status": "anomaly", "history_last_period": 2026283})
    _write_result(tmp_path, "process_monitor_20261024.json",
                  {"process_status": "normal", "history_last_period": 2026283})
    dc.PROCESS_MONITOR_RESULTS_DIR = tmp_path
    payload, reason = dc._reuse_process_monitor(2026283)
    assert payload is not None
    assert payload["process_status"] == "normal", "应取最新文件"
    assert "20261024" in reason


def test_unknown_period_falls_back(dc, tmp_path):
    """历史末行期号取不到（None）⇒ 不得复用（宁重算，不猜）。"""
    _write_result(tmp_path, "process_monitor_20261024.json",
                  {"process_status": "normal", "history_last_period": 2026283})
    dc.PROCESS_MONITOR_RESULTS_DIR = tmp_path
    payload, _ = dc._reuse_process_monitor(None)
    assert payload is None


def test_cli_report_file_is_not_picked(dc, tmp_path):
    """【A1 补完·第二处】CLI 人工报告不得被当成"最新主链产物"。

    `scripts/process_monitor_report.py` 的产物是 `process_monitor_report_<date>.json`，
    它**不含** `history_last_period`；而 `glob("process_monitor_*.json")` 会命中它，
    且 `sorted()` 字典序下 `"…_report_…" > "…_20261024"`（'r' > '2'）⇒ 修复前
    `files[-1]` 恒选 CLI 报告，复用永久失效且静默。本锁即钉死该回归。
    """
    _write_result(tmp_path, "process_monitor_20261024.json",
                  {"process_status": "normal", "history_last_period": 2026283})
    _write_result(tmp_path, "process_monitor_report_20261025.json",
                  {"process_status": "normal", "params": {"window": 1000}})
    dc.PROCESS_MONITOR_RESULTS_DIR = tmp_path
    payload, reason = dc._reuse_process_monitor(2026283)
    assert payload is not None, "必须选中主链产物，不得被 CLI 报告带偏"
    assert "复用" in reason
    assert "process_monitor_20261024.json" in reason
    assert "report" not in reason


def test_only_cli_report_falls_back(dc, tmp_path):
    """目录里只有 CLI 报告、无任何主链产物 ⇒ 必须回退重算（不得去读 CLI 报告）。"""
    _write_result(tmp_path, "process_monitor_report_20261025.json",
                  {"process_status": "normal", "history_last_period": 2026283})
    dc.PROCESS_MONITOR_RESULTS_DIR = tmp_path
    payload, reason = dc._reuse_process_monitor(2026283)
    assert payload is None, "CLI 报告不是主链产物，绝不能复用"
    assert reason == "无主链产物"
