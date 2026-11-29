"""数据面体检闸门回归锁（2026-10-25 新增）。

锁三件事：
1. **口径**：期号重复 / 数字越界 / 字段数异常 / 行数减少 ⇒ bad；断号 / 日期回退 / 停更 ⇒ warn；
2. **可降级**：源文件缺失、pandas 异常 ⇒ severity=unknown 且 **main() 恒返回 0**（绝不阻塞）；
3. **消费契约**：`daily_check._data_quality_line()` 只读 JSON，缺失/过期/损坏一律返回 ""。

所有用例只写 pytest 的 tmp_path，不触碰 logs/ 与 reports/。
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
GATE_PATH = ROOT / "scripts" / "data_quality_gate.py"
DAILY_CHECK_PATH = ROOT / "scripts" / "daily_check.py"

sys.path.insert(0, str(ROOT))


def _load(module_name: str, path: Path):
    """按路径加载模块（避免 scripts/ 与 src/ 的包名冲突）。"""
    spec = importlib.util.spec_from_file_location(module_name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def gate():
    return _load("_dq_gate_under_test", GATE_PATH)


@pytest.fixture(scope="module")
def daily_check():
    return _load("_daily_check_under_test", DAILY_CHECK_PATH)


def _write_history(path: Path, rows: list[str]) -> Path:
    path.write_text("\n".join(rows) + "\n", encoding="utf-8")
    return path


def _row(period: str, date: str, digits: str = "1 2 3 4 5") -> str:
    return f"{period} {date} {digits} 100000 3 100000"


def _days_ago(n: int) -> str:
    """⛔ 禁止硬编码日期：否则 N 天后 stale_days 越阈，断言 ok 的用例必败。"""
    from datetime import date, timedelta
    return (date.today() - timedelta(days=n)).isoformat()


# --------------------------------------------------------------------------- 口径
def test_clean_data_is_ok(gate, tmp_path):
    src = _write_history(tmp_path / "hist.txt", [
        _row("2026001", _days_ago(3)),
        _row("2026002", _days_ago(2)),
        _row("2026003", _days_ago(1)),
    ])
    payload = gate.run(src, tmp_path / "dq.json", tmp_path)
    assert payload["severity"] == "ok", payload["reasons"]
    assert payload["rows"] == 3
    assert payload["gaps"] == 0
    assert (tmp_path / "dq.json").exists()


def test_duplicate_period_is_bad(gate, tmp_path):
    src = _write_history(tmp_path / "hist.txt", [
        _row("2026001", "2026-10-20"),
        _row("2026001", "2026-10-21"),
    ])
    payload = gate.run(src, tmp_path / "dq.json", tmp_path)
    assert payload["severity"] == "bad"
    assert any("期号重复" in r for r in payload["reasons"])


def test_digit_out_of_range_is_bad(gate, tmp_path):
    src = _write_history(tmp_path / "hist.txt", [
        _row("2026001", "2026-10-20", digits="1 2 3 4 11"),
    ])
    payload = gate.run(src, tmp_path / "dq.json", tmp_path)
    assert payload["severity"] == "bad"
    assert payload["digit_violations"] == 1


def test_bad_field_count_is_bad(gate, tmp_path):
    src = _write_history(tmp_path / "hist.txt", [
        _row("2026001", "2026-10-20"),
        "2026002 2026-10-21 1 2 3 4 5",          # 只有 8 列
    ])
    payload = gate.run(src, tmp_path / "dq.json", tmp_path)
    assert payload["severity"] == "bad"
    assert payload["bad_field_rows"] == 1


def test_gap_and_date_regression_are_warn(gate, tmp_path):
    src = _write_history(tmp_path / "hist.txt", [
        _row("2026001", "2026-10-20"),
        _row("2026003", "2026-10-19"),           # 断 2026002；且日期回退
    ])
    payload = gate.run(src, tmp_path / "dq.json", tmp_path)
    assert payload["severity"] == "warn"
    assert payload["gaps"] == 1
    assert payload["gap_periods"] == ["2026002"]
    assert payload["date_regressions"] >= 1


def test_row_count_drop_is_bad(gate, tmp_path):
    json_path = tmp_path / "dq.json"
    json_path.write_text(json.dumps({"rows": 10}), encoding="utf-8")
    src = _write_history(tmp_path / "hist.txt", [
        _row("2026001", "2026-10-20"),
        _row("2026002", "2026-10-21"),
    ])
    payload = gate.run(src, json_path, tmp_path)
    assert payload["severity"] == "bad"
    assert any("行数减少" in r for r in payload["reasons"])


def test_cross_year_jump_is_not_gap(gate, tmp_path):
    """跨年流水号必然跳变，不得误判为断号。"""
    src = _write_history(tmp_path / "hist.txt", [
        _row("2025360", "2025-12-30"),
        _row("2026001", "2026-01-01"),
    ])
    payload = gate.run(src, tmp_path / "dq.json", tmp_path)
    assert payload["gaps"] == 0, payload["gap_periods"]


# --------------------------------------------------------------------------- 降级
def test_missing_source_returns_unknown_and_exit_zero(gate, tmp_path, capsys):
    code = gate.main(["--source", str(tmp_path / "nope.txt"),
                      "--json-out", str(tmp_path / "dq.json"),
                      "--html-dir", str(tmp_path)])
    assert code == 0, "闸门必须恒返回 0（不得阻塞主链）"
    payload = json.loads((tmp_path / "dq.json").read_text(encoding="utf-8"))
    assert payload["severity"] == "unknown"
    assert "体检执行失败" in payload["reasons"][0]


def test_gate_never_writes_to_production_paths(gate, tmp_path):
    """显式传入 tmp 路径时，生产 JSON 不应被创建/修改。"""
    prod = ROOT / "logs" / "data_quality.json"
    before = prod.stat().st_mtime if prod.exists() else None
    src = _write_history(tmp_path / "hist.txt", [_row("2026001", "2026-10-20")])
    gate.run(src, tmp_path / "dq.json", tmp_path)
    after = prod.stat().st_mtime if prod.exists() else None
    assert before == after, "传入 tmp 路径时不得触碰生产产物"


def test_parallel_runs_keep_json_valid(gate, tmp_path):
    """schtasks(06:25) 与复检 automation 可能同时触发：并发写不得留下半截文件。"""
    from concurrent.futures import ThreadPoolExecutor

    src = _write_history(tmp_path / "hist.txt", [
        _row("2026001", _days_ago(2)),
        _row("2026002", _days_ago(1)),
    ])
    out = tmp_path / "dq.json"
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(lambda _: gate.run(src, out, tmp_path), range(4)))
    payload = json.loads(out.read_text(encoding="utf-8"))
    assert payload["schema"] == gate.SCHEMA, payload
    assert payload["severity"] == "ok", payload["reasons"]
    assert not list(tmp_path.glob("*.tmp")), "并发写后不得残留 .tmp"


# --------------------------------------------------------------------------- 消费契约
def test_consumer_returns_empty_when_missing(daily_check, tmp_path):
    daily_check.DATA_QUALITY_JSON = tmp_path / "nope.json"
    assert daily_check._data_quality_line() == ""


def test_consumer_warns_when_stale(daily_check, tmp_path):
    """过期不得静默：文件在但超期 ⇒ 必须留一行"未采信"，否则闸门停摆无人察觉。"""
    path = tmp_path / "stale.json"
    path.write_text(json.dumps({"generated_at": "2020-01-01T00:00:00", "severity": "ok"}),
                    encoding="utf-8")
    daily_check.DATA_QUALITY_JSON = path
    line = daily_check._data_quality_line()
    assert "已过期" in line and "未采信" in line
    assert "severity=ok" not in line, "过期数据不得被当作有效结论引用"


def test_consumer_returns_empty_when_corrupt(daily_check, tmp_path):
    path = tmp_path / "bad.json"
    path.write_text("{not-json", encoding="utf-8")
    daily_check.DATA_QUALITY_JSON = path
    assert daily_check._data_quality_line() == ""


def test_consumer_reads_fresh_payload(daily_check, tmp_path):
    from datetime import datetime
    path = tmp_path / "ok.json"
    path.write_text(json.dumps({
        "schema": "pl5.data_quality/1.0",
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "severity": "warn", "rows": 7758, "gaps": 2, "dup_periods": 0,
        "digit_violations": 0, "missing_rate": 0.0, "outlier_rows": 7,
    }, ensure_ascii=False), encoding="utf-8")
    daily_check.DATA_QUALITY_JSON = path
    line = daily_check._data_quality_line()
    assert "severity=warn" in line and "rows=7758" in line and "gaps=2" in line
