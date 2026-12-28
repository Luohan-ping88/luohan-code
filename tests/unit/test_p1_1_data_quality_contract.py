"""P1-1 回归锁：data_quality 健康分量与生产者的契约（2026-12-28）。

背景（2026-12-27 质量梳理 P1-1）：
    ``health_aggregator`` 读 ``logs/data_quality.json`` 作健康分量，但唯一生产者
    ``scripts/data_quality_gate.py`` 明确「不进主链」⇒ 2026-12-26/27 日循环全程
    文件缺失 ⇒ health 终态 degraded 常驻 ``data_quality_unhealthy``。

本文件锁定修复后的双向契约：
1. 缺失/未接入 ⇒ ``status=not_run``，**不是** unhealthy，且给出明确 reason；
2. 文件正常 ⇒ 保持 healthy；文件损坏/severity 异常 ⇒ 照旧 unhealthy（不放宽真告警）；
3. 主链钩子 ``run_data_quality_gate_hook``：成功产出 JSON；异常/超时/非零只告警，
   ``task_fetch_data`` 照旧返回 True（cycle 不中断）；
4. gate 产物 schema 与 health 分量字段的契约不漂移。

所有用例只写 pytest 的 tmp_path；唯一例外是钩子成功用例子进程读取显式传入的
临时数据源，生产 ``logs/`` 与 ``data/raw/`` 不会被读写。
"""

from __future__ import annotations

import importlib.util
import json
import logging
import subprocess
import sys
import types
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd
import pytest

from src.app import auto_scheduler_v8 as sched
from src.core.monitoring import health_aggregator as ha

_TZ = timezone(timedelta(hours=8))
ROOT = Path(__file__).resolve().parents[2]
GATE_PATH = ROOT / "scripts" / "data_quality_gate.py"


def _iso(dt: datetime) -> str:
    return dt.astimezone(_TZ).isoformat()


def _write(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def _days_ago(n: int) -> str:
    from datetime import date

    return (date.today() - timedelta(days=n)).isoformat()


def _history(path: Path) -> Path:
    rows = [
        f"2026001 {_days_ago(3)} 1 2 3 4 5 100000 3 100000",
        f"2026002 {_days_ago(2)} 2 3 4 5 6 100000 3 100000",
        f"2026003 {_days_ago(1)} 3 4 5 6 7 100000 3 100000",
    ]
    path.write_text("\n".join(rows) + "\n", encoding="utf-8")
    return path


@pytest.fixture()
def health_env(tmp_path, monkeypatch):
    """把健康快照的全部输入重定向到 tmp，构造一份「除 data_quality 外全健康」环境。"""
    logs = tmp_path / "logs"
    models = tmp_path / "models"
    logs.mkdir()
    models.mkdir()
    monkeypatch.setattr(ha, "LOGS", logs)
    monkeypatch.setattr(ha, "MODELS", models)
    monkeypatch.setattr(ha, "STATE_PATH", models / "system_health.json")

    now = datetime.now(_TZ)
    _write(
        logs / "scheduler_v8_status.json",
        {
            "last_run_at": _iso(now - timedelta(hours=6)),
            "last_run_success": True,
            "last_run_total": 26,
            "last_run_success_count": 26,
        },
    )
    _write(logs / "restart_cap.json", {"restart_day": now.date().isoformat(), "count": 0})
    _write(
        logs / "workflow_state.json",
        {
            "workflow_status": "completed",
            "current_task": None,
            "updated_at": _iso(now),
            "tasks": {"a": {"status": "completed"}},
        },
    )
    _write(models / "alert_state.json", {"alerts": {}})
    _write(models / "observability_center_state.json", {"built_at": _iso(now)})
    _write(models / "evaluation_feedback.json", {"top8_accuracy": 0.8133})
    return {"logs": logs, "models": models, "now": now}


# ─────────────────────────────────────────── (b) health_aggregator 契约
def test_missing_file_is_not_run_not_unhealthy(health_env):
    """文件缺失 = 生产者未接入/未执行，输出 not_run，不得判 unhealthy。"""
    snap = ha.build_health_snapshot()
    dq = snap["components"]["data_quality"]

    assert dq["status"] == "not_run", dq
    assert dq["healthy"] is True, dq
    assert dq["generated_at"] is None
    assert dq["age_hours"] is None
    assert dq["reason"] and "不存在" in dq["reason"], dq
    assert "data_quality_unhealthy" not in snap["degraded_reasons"], snap["degraded_reasons"]
    assert snap["overall"] == "healthy", snap["degraded_reasons"]
    # not_run 不得按「过期」扣 data_freshness（否则漏跑一次仍永久压低 SLO）
    assert snap["slo"]["data_freshness"] == 100.0, snap["slo"]


def test_existing_ok_file_stays_healthy(health_env):
    _write(
        health_env["logs"] / "data_quality.json",
        {
            "schema": "pl5.data_quality/1.0",
            "severity": "ok",
            "generated_at": _iso(health_env["now"]),
            "reasons": [],
        },
    )

    snap = ha.build_health_snapshot()
    dq = snap["components"]["data_quality"]
    assert dq["status"] == "ok", dq
    assert dq["severity"] == "ok"
    assert dq["healthy"] is True
    assert dq["reason"] is None, dq
    assert snap["overall"] == "healthy", snap["degraded_reasons"]


def test_bad_severity_still_degrades_with_gate_reasons(health_env):
    """不放宽真告警：文件在且 severity=bad ⇒ 照旧 degraded，并带出 gate 的判定依据。"""
    _write(
        health_env["logs"] / "data_quality.json",
        {
            "schema": "pl5.data_quality/1.0",
            "severity": "bad",
            "generated_at": _iso(health_env["now"]),
            "reasons": ["期号重复 1 条", "数字越界 2 处"],
        },
    )

    snap = ha.build_health_snapshot()
    dq = snap["components"]["data_quality"]
    assert dq["status"] == "bad" and dq["healthy"] is False
    assert "期号重复" in dq["reason"], dq
    assert "data_quality_unhealthy" in snap["degraded_reasons"], snap["degraded_reasons"]


def test_corrupt_file_is_invalid_not_not_run(health_env):
    """文件存在但 JSON 损坏 ≠ 从未运行：必须标记 invalid 并降级。"""
    (health_env["logs"] / "data_quality.json").write_text("{not-json", encoding="utf-8")

    snap = ha.build_health_snapshot()
    dq = snap["components"]["data_quality"]
    assert dq["status"] == "invalid", dq
    assert dq["healthy"] is False
    assert "data_quality_unhealthy" in snap["degraded_reasons"], snap["degraded_reasons"]


def test_data_quality_component_contract_shape(health_env):
    """分量字段是下游契约：字段集、类型、status/severity 的同源关系都必须稳定。"""
    _write(
        health_env["logs"] / "data_quality.json",
        {
            "schema": "pl5.data_quality/1.0",
            "severity": "warn",
            "generated_at": _iso(health_env["now"]),
            "reasons": ["断号 1 期"],
        },
    )

    dq = ha.build_health_snapshot()["components"]["data_quality"]
    assert set(dq) >= {
        "status",
        "severity",
        "schema",
        "generated_at",
        "age_hours",
        "healthy",
        "reason",
    }
    assert dq["status"] == dq["severity"] == "warn"
    assert isinstance(dq["healthy"], bool)
    assert isinstance(dq["age_hours"], float)
    assert dq["schema"] == "pl5.data_quality/1.0"


# ─────────────────────────────────────────── (a) 主链钩子
def test_gate_success_produces_json_and_health_is_healthy(health_env, tmp_path):
    """钩子成功 ⇒ 产物存在、schema 正确、健康分量随之 healthy。"""
    out = health_env["logs"] / "data_quality.json"
    result = sched.run_data_quality_gate_hook(
        gate_path=GATE_PATH,
        json_out=out,
        source=_history(tmp_path / "hist.txt"),
        html_dir=tmp_path / "html",
        timeout=120,
    )

    assert result["status"] == "ok", result
    assert out.exists(), "成功后必须产出 logs/data_quality.json"
    payload = json.loads(out.read_text(encoding="utf-8"))
    assert payload["schema"] == "pl5.data_quality/1.0"
    assert payload["severity"] == "ok", payload.get("reasons")

    snap = ha.build_health_snapshot()
    dq = snap["components"]["data_quality"]
    assert dq["status"] == "ok" and dq["healthy"] is True, dq
    assert snap["overall"] == "healthy", snap["degraded_reasons"]


def test_gate_json_contract_fields(tmp_path):
    """gate JSON 是唯一机器接口：核心字段缺失即契约断裂。"""
    spec = importlib.util.spec_from_file_location("_dq_gate_p11", GATE_PATH)
    gate = importlib.util.module_from_spec(spec)
    sys.modules["_dq_gate_p11"] = gate
    spec.loader.exec_module(gate)

    payload = gate.run(
        _history(tmp_path / "hist.txt"), tmp_path / "dq.json", tmp_path / "html"
    )
    assert {"schema", "generated_at", "source", "severity", "reasons"} <= set(payload)
    assert payload["schema"] == gate.SCHEMA
    assert payload["severity"] in {"ok", "warn", "bad", "unknown"}


@pytest.mark.parametrize(
    ("exc", "expected"),
    [
        (subprocess.TimeoutExpired(cmd="gate", timeout=1), "timeout"),
        (OSError("boom"), "failed"),
    ],
)
def test_hook_timeout_or_exception_returns_warning_result(monkeypatch, tmp_path, exc, expected):
    """超时/异常都收敛成返回值，绝不向调用方抛出。"""

    def _raise(*_args, **_kwargs):
        raise exc

    monkeypatch.setattr(subprocess, "run", _raise)
    result = sched.run_data_quality_gate_hook(json_out=tmp_path / "dq.json")
    assert result["status"] == expected, result
    assert result["error"], result


def test_hook_nonzero_exit_is_failed(monkeypatch, tmp_path):
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *_a, **_kw: types.SimpleNamespace(returncode=2, stdout="", stderr="kaboom"),
    )
    result = sched.run_data_quality_gate_hook(json_out=tmp_path / "dq.json")
    assert result["status"] == "failed"
    assert result["returncode"] == 2
    assert "kaboom" in result["error"]


def test_hook_missing_script_is_skipped(tmp_path):
    result = sched.run_data_quality_gate_hook(gate_path=tmp_path / "nope.py")
    assert result["status"] == "skipped"


def _stub_scheduler():
    class _History:
        def __init__(self):
            self.records = []

        def add_task_record(self, *args):
            self.records.append(args)

    class _Orchestrator:
        def __init__(self):
            self.completed = []

        def start_task(self, _name):
            pass

        def complete_task(self, name, info):
            self.completed.append((name, info))

        def fail_task(self, name, error):
            raise AssertionError(f"data_fetch 不应失败: {name} {error}")

    class _Stub:
        workflow_enabled = True

        def __init__(self):
            self.config = {}
            self.current_status = {}
            self.history_manager = _History()
            self.orchestrator = _Orchestrator()

        def log_status(self, *_args):
            pass

        def save_config(self):
            pass

    return _Stub()


@pytest.fixture()
def fetch_stub(monkeypatch):
    """隔离 data_fetch 的外部依赖：采集器、台账连续性检查都替换成桩。"""
    stub = _stub_scheduler()

    class _Collector:
        def get_data_for_cycle(self, force=False):
            assert force is True
            return pd.DataFrame({"period": ["2026003"]})

    monkeypatch.setattr("src.core.data.collector.PL5DataCollector", _Collector)
    monkeypatch.setattr(
        "src.core.data.archive_continuity.warn_if_continuity_broken", lambda *_a, **_kw: None
    )
    return stub


def test_data_fetch_survives_hook_exception(fetch_stub, monkeypatch, caplog):
    """钩子抛异常 ⇒ data_fetch 仍返回 True，cycle 继续（只留 warning）。"""

    def _boom(**_kwargs):
        raise RuntimeError("gate exploded")

    monkeypatch.setattr(sched, "run_data_quality_gate_hook", _boom)
    with caplog.at_level(logging.WARNING):
        assert sched.AutoSchedulerV8.task_fetch_data(fetch_stub) is True

    assert fetch_stub.orchestrator.completed, "data_fetch 必须照常完成登记"
    assert fetch_stub.history_manager.records[-1][1] == "SUCCESS"
    assert "数据面体检" in caplog.text


def test_data_fetch_survives_hook_timeout(fetch_stub, monkeypatch):
    monkeypatch.setattr(
        sched,
        "run_data_quality_gate_hook",
        lambda **_kwargs: {"status": "timeout", "error": "timeout>1s"},
    )
    assert sched.AutoSchedulerV8.task_fetch_data(fetch_stub) is True
    assert fetch_stub.orchestrator.completed


def test_data_fetch_calls_hook_once(fetch_stub, monkeypatch):
    """接线存在性：data_fetch 成功后必须触发且仅触发一次数据面体检。"""
    calls = []

    def _record(**_kwargs):
        calls.append(1)
        return {"status": "ok", "severity": "ok"}

    monkeypatch.setattr(sched, "run_data_quality_gate_hook", _record)
    assert sched.AutoSchedulerV8.task_fetch_data(fetch_stub) is True
    assert calls == [1]


def test_hook_rc0_but_missing_artifact_is_failed(tmp_path):
    """gate 退出 0 却没产出 JSON：必须判 failed，不得报 ok。

    报 ok 会让健康分量把「从未产出的数据面」当作新鲜 healthy（假绿）。
    """
    fake_gate = tmp_path / "gate_noout.py"
    fake_gate.write_text("import sys\nsys.exit(0)\n", encoding="utf-8")
    out = tmp_path / "dq.json"

    result = sched.run_data_quality_gate_hook(gate_path=fake_gate, json_out=out, timeout=30)

    assert result["status"] == "failed", result
    assert result["returncode"] == 0
    assert "json not produced" in (result["error"] or "")
    assert not out.exists()


def test_hook_unreadable_artifact_is_failed(tmp_path):
    """产物损坏（非 JSON）：必须判 failed 并带出异常，交由 health 侧标记 invalid。"""
    fake_gate = tmp_path / "gate_badjson.py"
    fake_gate.write_text(
        "import sys, pathlib\n"
        "out = pathlib.Path(sys.argv[sys.argv.index('--json-out') + 1])\n"
        "out.write_text('{not-json', encoding='utf-8')\n",
        encoding="utf-8",
    )
    out = tmp_path / "dq.json"

    result = sched.run_data_quality_gate_hook(gate_path=fake_gate, json_out=out, timeout=30)

    assert result["status"] == "failed", result
    assert result["returncode"] == 0
    assert "json unreadable" in (result["error"] or "")
