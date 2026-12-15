"""云端定时策略单测（方案 A/B 共用判定逻辑）。

覆盖三类真实故障场景：
  1. 本机 2026-12-14 实测的"计划时刻没跑、开机后也没补跑"；
  2. 只有 start 没有 finish（进程被杀）不能算健康；
  3. 心跳文件（CI 可见）与本地历史必须给出同一结论。
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta

import pytest

from scripts.cloud import policy

TZ = policy.LOCAL_TZ


def _iso(dt: datetime) -> str:
    return dt.isoformat()


def _now() -> datetime:
    return datetime(2026, 12, 15, 9, 0, tzinfo=TZ)


def _start(at: datetime) -> dict:
    return {"event": "start", "started_at": _iso(at), "pid": 1234}


def _finish(at: datetime, code: int, duration: float = 3600.0, error=None) -> dict:
    return {
        "event": "finish",
        "finished_at": _iso(at),
        "started_at": _iso(at - timedelta(seconds=duration)),
        "exit_code": code,
        "duration_sec": duration,
        "error": error,
    }


# ── 解析 ──────────────────────────────────────────────────────────────


def test_parse_history_skips_bad_lines():
    text = "\n".join(
        [
            "",
            "not-json",
            json.dumps(_start(_now())),
            json.dumps([1, 2, 3]),
            "\ufeff" + json.dumps(_finish(_now(), 0)),
        ]
    )
    records = policy.parse_history(text)
    assert len(records) == 2
    assert [r["event"] for r in records] == ["start", "finish"]


def test_parse_ts_handles_zulu_and_naive():
    assert policy.parse_ts("2026-12-15T01:00:00Z").utcoffset() == timedelta(hours=8)
    assert policy.parse_ts("2026-12-15T01:00:00").hour == 1
    assert policy.parse_ts("") is None
    assert policy.parse_ts(None) is None
    assert policy.parse_ts("2026-13-40") is None


# ── 最近一轮健康度 ────────────────────────────────────────────────────


def test_evaluate_last_run_no_history():
    verdict = policy.evaluate_last_run([], now=_now())
    assert verdict["ok"] is False
    assert verdict["reason"] == "no_history"


def test_evaluate_last_run_missing_finish_is_not_ok():
    records = [_start(_now() - timedelta(hours=2))]
    verdict = policy.evaluate_last_run(records, now=_now())
    assert verdict["ok"] is False
    assert verdict["reason"] == "no_finish"


def test_evaluate_last_run_ok():
    records = [
        _start(_now() - timedelta(hours=8)),
        _finish(_now() - timedelta(hours=4), 0),
    ]
    verdict = policy.evaluate_last_run(records, now=_now())
    assert verdict["ok"] is True
    assert verdict["reason"] == "ok"
    assert verdict["exit_code"] == 0
    assert verdict["age_hours"] == pytest.approx(4.0)


def test_evaluate_last_run_stale():
    records = [
        _start(_now() - timedelta(hours=40)),
        _finish(_now() - timedelta(hours=30), 0),
    ]
    verdict = policy.evaluate_last_run(records, now=_now(), max_age_hours=26)
    assert verdict["ok"] is False
    assert verdict["reason"] == "stale"


def test_evaluate_last_run_failed_exit_code():
    records = [
        _start(_now() - timedelta(hours=8)),
        _finish(_now() - timedelta(hours=4), 1, error="task failed"),
    ]
    verdict = policy.evaluate_last_run(records, now=_now())
    assert verdict["ok"] is False
    assert verdict["reason"] == "failed"
    assert verdict["error"] == "task failed"


# ── 补跑判定 ──────────────────────────────────────────────────────────


def test_catch_up_before_schedule():
    records = [_start(datetime(2026, 12, 14, 1, 0, tzinfo=TZ))]
    verdict = policy.evaluate_catch_up(
        records, now=datetime(2026, 12, 15, 0, 10, tzinfo=TZ)
    )
    assert verdict["needed"] is False
    assert verdict["reason"] == "before_schedule"


def test_catch_up_missed_today():
    """复现 2026-12-14：01:00 没跑，07:56 才人工补跑。

    09:00 判定时当天仍无 start，必须要求补跑（而不是等第二天）。
    """
    records = [
        _start(datetime(2026, 12, 13, 1, 0, tzinfo=TZ)),
        _finish(datetime(2026, 12, 13, 4, 58, tzinfo=TZ), 0),
    ]
    verdict = policy.evaluate_catch_up(records, now=_now())
    assert verdict["needed"] is True
    assert verdict["reason"] == "missed_today"
    assert verdict["today_started_at"] is None


def test_catch_up_already_started_today():
    records = [_start(datetime(2026, 12, 15, 1, 0, 3, tzinfo=TZ))]
    verdict = policy.evaluate_catch_up(records, now=_now())
    assert verdict["needed"] is False
    assert verdict["reason"] == "already_started_today"


def test_catch_up_ignores_yesterday_start():
    records = [_start(datetime(2026, 12, 14, 23, 59, tzinfo=TZ))]
    verdict = policy.evaluate_catch_up(records, now=_now())
    assert verdict["needed"] is True


def test_catch_up_ignores_future_records():
    """用 --now 回放 12-14 05:00 时，07:56 的人工补跑尚未发生，必须要求补跑。

    若不按 now 过滤，会误判 already_started_today，把真实漏跑掩盖掉。
    """
    records = [
        _start(datetime(2026, 12, 14, 7, 56, 52, tzinfo=TZ)),
        _finish(datetime(2026, 12, 14, 11, 51, 41, tzinfo=TZ), 0),
    ]
    verdict = policy.evaluate_catch_up(
        records, now=datetime(2026, 12, 14, 5, 0, tzinfo=TZ)
    )
    assert verdict["needed"] is True
    assert verdict["reason"] == "missed_today"
    assert verdict["today_started_at"] is None


def test_evaluate_last_run_ignores_future_records():
    records = [
        _start(datetime(2026, 12, 15, 1, 0, tzinfo=TZ)),
        _finish(datetime(2026, 12, 15, 4, 58, tzinfo=TZ), 0),
    ]
    verdict = policy.evaluate_last_run(
        records, now=datetime(2026, 12, 14, 5, 0, tzinfo=TZ)
    )
    assert verdict["ok"] is False
    assert verdict["reason"] == "no_history"
    assert verdict["age_hours"] is None


# ── 执行决策 ──────────────────────────────────────────────────────────


def test_decide_run_force_wins():
    records = [_start(datetime(2026, 12, 15, 1, 0, tzinfo=TZ))]
    decision = policy.decide_run(records, now=_now(), force=True)
    assert decision["run"] is True
    assert decision["reason"] == "forced"


def test_decide_run_started_but_unhealthy_returns_exit_code():
    """当天开跑但失败：不自动重跑（单轮 4 小时），但要让调度器看到失败。"""
    records = [
        _start(datetime(2026, 12, 15, 1, 0, tzinfo=TZ)),
        _finish(datetime(2026, 12, 15, 2, 0, tzinfo=TZ), 1),
    ]
    decision = policy.decide_run(records, now=_now())
    assert decision["run"] is False
    assert decision["exit_code"] == 1


def test_decide_run_started_and_healthy_skips():
    records = [
        _start(datetime(2026, 12, 15, 1, 0, tzinfo=TZ)),
        _finish(datetime(2026, 12, 15, 4, 30, tzinfo=TZ), 0),
    ]
    decision = policy.decide_run(records, now=_now())
    assert decision["run"] is False
    assert decision["exit_code"] is None


# ── 心跳与历史口径一致 ────────────────────────────────────────────────


def test_heartbeat_records_match_history_verdict():
    started = datetime(2026, 12, 15, 1, 0, 3, tzinfo=TZ)
    finished = datetime(2026, 12, 15, 4, 40, tzinfo=TZ)
    history = policy.evaluate_last_run(
        [_start(started), _finish(finished, 0)], now=_now()
    )
    heartbeat = {
        "schema": 1,
        "last_started_at": _iso(started),
        "last_finished_at": _iso(finished),
        "exit_code": 0,
        "duration_sec": 13200.0,
        "error": None,
        "records": 20,
    }
    from_heartbeat = policy.evaluate_last_run(
        policy.heartbeat_records(heartbeat), now=_now()
    )
    assert from_heartbeat["ok"] is history["ok"] is True
    assert from_heartbeat["reason"] == history["reason"] == "ok"
    assert from_heartbeat["last_finished_at"] == history["last_finished_at"]


def test_heartbeat_records_empty_inputs():
    assert policy.heartbeat_records(None) == []
    assert policy.heartbeat_records({}) == []
    assert policy.heartbeat_records({"last_finished_at": "bad"}) == []
