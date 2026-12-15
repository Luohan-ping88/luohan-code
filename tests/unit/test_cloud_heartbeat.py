"""云端心跳单测：A→B 交接文件的历史压缩、enabled 门控与原子写入。

``scripts/cloud/heartbeat.py`` 是方案 A（云主机常开）向方案 B（GitHub Actions 兜底）
传递运行状态的唯一通道：``logs/`` 不入库，CI 检出后只能读
``data/archive/cloud_cycle_heartbeat.json``。此前仅 ``daily_healthcheck`` 通过注入
JSON 间接覆盖读侧，写侧（``build_heartbeat`` / ``write_heartbeat``）完全没有测试。

一旦这里回归——字段缺失、把坏行算进记录、非原子写导致半截文件——Actions 会每天
误判 ``no_history`` / ``stale`` 并发出假告警，属于业务关键路径。
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

from scripts.cloud import heartbeat

TZ = timezone(timedelta(hours=8))
NOW = datetime(2026, 12, 15, 9, 0, tzinfo=TZ)

START = "2026-12-15T01:00:03+08:00"
FINISH = "2026-12-15T04:58:00+08:00"


def _records() -> list[dict]:
    return [
        {"event": "start", "started_at": START, "pid": 4242},
        {
            "event": "finish",
            "finished_at": FINISH,
            "exit_code": 0,
            "duration_sec": 14277.0,
            "error": None,
        },
    ]


def _write_history(root, lines: list[str]) -> None:
    path = root / "logs" / "cloud_daily_cycle_history.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def test_build_heartbeat_without_records():
    hb = heartbeat.build_heartbeat([], now=NOW, enabled=False)

    assert hb["schema"] == heartbeat.SCHEMA_VERSION
    assert hb["enabled"] is False
    assert hb["records"] == 0
    assert hb["updated_at"] == "2026-12-15T09:00:00+08:00"
    assert hb["last_started_at"] is None
    assert hb["last_finished_at"] is None
    assert hb["exit_code"] is None
    assert hb["duration_sec"] is None
    assert hb["host"]


def test_build_heartbeat_carries_last_run_details():
    hb = heartbeat.build_heartbeat(_records(), now=NOW, enabled=True)

    assert hb["enabled"] is True
    assert hb["records"] == 2
    assert hb["last_started_at"] == "2026-12-15T01:00:03+08:00"
    assert hb["last_finished_at"] == "2026-12-15T04:58:00+08:00"
    assert hb["exit_code"] == 0
    assert hb["duration_sec"] == 14277.0
    assert hb["error"] is None


def test_build_heartbeat_finish_without_start_keeps_exit_code():
    """被杀后只剩 finish 的场景：exit_code 仍要传给 CI，不能因缺 start 丢失。"""
    records = [
        {
            "event": "finish",
            "finished_at": FINISH,
            "exit_code": 3,
            "duration_sec": 10.0,
            "error": "publish failed",
        }
    ]

    hb = heartbeat.build_heartbeat(records, now=NOW)

    assert hb["last_started_at"] is None
    assert hb["last_finished_at"] == "2026-12-15T04:58:00+08:00"
    assert hb["exit_code"] == 3
    assert hb["error"] == "publish failed"


def test_write_heartbeat_without_history_writes_empty_heartbeat(tmp_path):
    out = heartbeat.write_heartbeat(tmp_path, now=NOW, enabled=False)

    assert out == tmp_path / heartbeat.HEARTBEAT_REL
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["records"] == 0
    assert data["enabled"] is False
    assert data["last_finished_at"] is None


def test_write_heartbeat_reads_history_and_leaves_no_tmp_file(tmp_path):
    _write_history(
        tmp_path, [json.dumps(rec, ensure_ascii=False) for rec in _records()]
    )

    out = heartbeat.write_heartbeat(tmp_path, now=NOW, enabled=True)

    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["records"] == 2
    assert data["exit_code"] == 0
    assert data["enabled"] is True
    assert not out.with_suffix(out.suffix + ".tmp").exists()


def test_write_heartbeat_skips_bad_history_lines(tmp_path):
    """空行、坏 JSON、非对象行都不计入 records，否则 CI 会看到虚高的轮数。"""
    _write_history(
        tmp_path,
        [
            "",
            "not-json",
            "[1, 2]",
            json.dumps(_records()[0], ensure_ascii=False),
            json.dumps(_records()[1], ensure_ascii=False),
        ],
    )

    out = heartbeat.write_heartbeat(tmp_path, now=NOW)

    assert json.loads(out.read_text(encoding="utf-8"))["records"] == 2


def test_write_heartbeat_respects_custom_paths(tmp_path):
    history = tmp_path / "custom" / "history.jsonl"
    history.parent.mkdir(parents=True)
    history.write_text(
        "\n".join(json.dumps(rec, ensure_ascii=False) for rec in _records()) + "\n",
        encoding="utf-8",
    )
    out_path = tmp_path / "out" / "hb.json"

    out = heartbeat.write_heartbeat(tmp_path, history_path=history, out_path=out_path, now=NOW)

    assert out == out_path
    assert json.loads(out_path.read_text(encoding="utf-8"))["records"] == 2


def test_load_heartbeat_returns_none_for_missing_or_corrupt(tmp_path):
    assert heartbeat.load_heartbeat(tmp_path / "absent.json") is None

    corrupt = tmp_path / "corrupt.json"
    corrupt.write_text("{not-json", encoding="utf-8")
    assert heartbeat.load_heartbeat(corrupt) is None

    not_object = tmp_path / "list.json"
    not_object.write_text("[1, 2, 3]", encoding="utf-8")
    assert heartbeat.load_heartbeat(not_object) is None


def test_load_heartbeat_roundtrip(tmp_path):
    _write_history(
        tmp_path, [json.dumps(rec, ensure_ascii=False) for rec in _records()]
    )
    out = heartbeat.write_heartbeat(tmp_path, now=NOW)

    assert heartbeat.load_heartbeat(out) == json.loads(out.read_text(encoding="utf-8"))
