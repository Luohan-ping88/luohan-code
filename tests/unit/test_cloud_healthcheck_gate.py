"""心跳门控单测：未启用不得告警、启用后按断档/失败判定、告警 fail-safe。

对应本次修复：
  1. 仓库预置心跳 enabled=false，避免方案 B 在方案 A 上线前每天误报 no_history；
  2. 告警在凭据缺失时返回 False 且不抛错；
  3. 告警正文可附带阶段细节（run_cycle.sh 传入各阶段退出码）。
"""

from __future__ import annotations

import json

import pytest

from scripts.cloud import daily_healthcheck as hc

NOW = "2026-12-15T09:00:00+08:00"


def _heartbeat(
    enabled: bool = True,
    started: str | None = "2026-12-15T01:00:03+08:00",
    finished: str | None = "2026-12-15T04:58:00+08:00",
    code: int | None = 0,
) -> dict:
    return {
        "schema": 1,
        "enabled": enabled,
        "updated_at": finished,
        "last_started_at": started,
        "last_finished_at": finished,
        "exit_code": code,
        "duration_sec": 14277.0,
        "error": None,
        "records": 20,
        "host": "cloud-vm",
    }


def _run(tmp_path, capsys, heartbeat: dict | None, *extra: str) -> tuple[int, dict]:
    hb_path = tmp_path / "hb.json"
    if heartbeat is not None:
        hb_path.write_text(json.dumps(heartbeat), encoding="utf-8")
    rc = hc.main(
        ["--repo", str(tmp_path), "--heartbeat", str(hb_path), "--now", NOW, *extra]
    )
    out = json.loads(capsys.readouterr().out.strip())
    return rc, out


def test_disabled_heartbeat_never_alerts(tmp_path, capsys):
    rc, out = _run(
        tmp_path,
        capsys,
        _heartbeat(enabled=False, started=None, finished=None, code=None),
    )
    assert rc == 0
    assert out["ok"] is True
    assert out["reason"] == "cloud_not_enabled"
    assert out["source"] == "heartbeat"


def test_enabled_fresh_heartbeat_ok(tmp_path, capsys):
    rc, out = _run(tmp_path, capsys, _heartbeat())
    assert rc == 0
    assert out["reason"] == "ok"
    assert out["age_hours"] == pytest.approx(4.03, abs=0.1)


def test_enabled_stale_heartbeat_alerts(tmp_path, capsys):
    rc, out = _run(tmp_path, capsys, _heartbeat(finished="2026-12-13T04:00:00+08:00"))
    assert rc == 1
    assert out["reason"] == "stale"


def test_enabled_failed_exit_code(tmp_path, capsys):
    rc, out = _run(tmp_path, capsys, _heartbeat(code=1))
    assert rc == 1
    assert out["reason"] == "failed"
    assert out["exit_code"] == 1


def test_missing_heartbeat_and_history(tmp_path, capsys):
    rc, out = _run(tmp_path, capsys, None)
    assert rc == 1
    assert out["reason"] == "no_history"
    assert out["heartbeat_path"].endswith("hb.json")


def test_alert_is_failsafe_without_credentials(tmp_path, capsys, monkeypatch):
    for key in ("PL5_EMAIL", "PL5_AUTH_CODE", "PL5_RECIPIENT"):
        monkeypatch.delenv(key, raising=False)
    rc, out = _run(
        tmp_path, capsys, _heartbeat(finished="2026-12-13T04:00:00+08:00"), "--alert"
    )
    assert rc == 1  # 仍然如实报告异常
    assert out["alert_sent"] is False  # 但没有凭据也不抛错


def test_alert_body_includes_stage_note():
    report = {
        "reason": "stale",
        "reason_text": "断档",
        "checked_at": NOW,
        "last_started_at": None,
        "last_finished_at": None,
        "age_hours": 30.0,
        "exit_code": 0,
        "error": None,
        "history_path": "x",
        "history_exists": False,
        "history_records": 0,
        "status": {"available": False},
    }
    text, html = hc._alert_body(report, note="cycle=0 publish=1 pull=0 final=3")
    assert "阶段明细: cycle=0 publish=1 pull=0 final=3" in text
    assert "publish=1" in html


def test_status_summary_rejects_corrupt_or_non_object(tmp_path):
    """状态文件是调度器旁证；损坏或非对象时必须降级为不可用，不能中断巡检。"""
    corrupt = tmp_path / "status.json"
    corrupt.write_text("{not-json", encoding="utf-8")
    assert hc._status_summary(corrupt) == {"available": False}

    corrupt.write_text("[1, 2, 3]", encoding="utf-8")
    assert hc._status_summary(corrupt) == {"available": False}

    assert hc._status_summary(tmp_path / "absent.json") == {"available": False}


def test_alert_body_includes_status_summary_when_available():
    report = {
        "reason": "failed",
        "reason_text": "最近一轮退出码非 0",
        "checked_at": NOW,
        "last_started_at": "2026-12-15T01:00:03+08:00",
        "last_finished_at": "2026-12-15T04:58:00+08:00",
        "age_hours": 4.0,
        "exit_code": 1,
        "error": "publish failed",
        "history_path": "x",
        "history_exists": True,
        "history_records": 2,
        "status": {
            "available": True,
            "last_run": "2026-12-15T04:58:00+08:00",
            "last_run_success": False,
            "failed_tasks": ["task_a"],
            "timeout_tasks": ["task_b"],
        },
    }

    text, html = hc._alert_body(report)

    assert "失败任务: ['task_a']" in text
    assert "超时任务: ['task_b']" in text
    assert "task_a" in html


def test_bad_now_returns_env_error(tmp_path, capsys):
    """--now 解析失败必须返回 2 且输出 JSON 错误，而不是带着默认时间继续巡检。"""
    rc = hc.main(
        ["--repo", str(tmp_path), "--heartbeat", str(tmp_path / "hb.json"), "--now", "not-a-time"]
    )

    assert rc == 2
    out = json.loads(capsys.readouterr().out.strip())
    assert "无法解析" in out["error"]


def test_status_summary_maps_scheduler_fields(tmp_path):
    """告警正文靠这份映射列出失败/超时任务，字段错位会让运维看到空列表。"""
    status = tmp_path / "status.json"
    status.write_text(
        json.dumps(
            {
                "last_run": "2026-12-15T04:58:00+08:00",
                "last_successful_run": "2026-12-14T05:00:00+08:00",
                "last_run_success": False,
                "last_run_success_count": 27,
                "last_run_total": 29,
                "last_failed_tasks": ["task_a"],
                "last_timeout_tasks": ["task_b"],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    summary = hc._status_summary(status)

    assert summary["available"] is True
    assert summary["success_count"] == 27
    assert summary["total"] == 29
    assert summary["failed_tasks"] == ["task_a"]
    assert summary["timeout_tasks"] == ["task_b"]


def test_build_report_crash_returns_env_error(tmp_path, capsys, monkeypatch):
    """巡检自身异常必须 exit 2（红），不能落成 0 让 unit 误判为健康。"""

    def _boom(*args, **kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(hc, "build_report", _boom)

    rc = hc.main(["--repo", str(tmp_path), "--heartbeat", str(tmp_path / "hb.json")])

    assert rc == 2
    out = json.loads(capsys.readouterr().out.strip())
    assert "RuntimeError" in out["error"]
