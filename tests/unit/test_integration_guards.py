"""审计修复回归锁：证据新鲜度 / 告警闭环 / 有效配置 / 学习契约幂等。"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

from src.core.adaptive.super_learning import SuperLearningCoordinator
from src.core.config_effective import build_effective_config
from src.core.evidence_guard import EvidenceGuard
from src.core.monitoring.alert_center import AlertCenter

_TZ = timezone(timedelta(hours=8))


def test_alert_center_dedup_ack_resolve(tmp_path):
    center = AlertCenter(tmp_path / "alerts.json")
    first = center.raise_alert("critical", "unit", "boom", dedup_key="k1")
    second = center.raise_alert("critical", "unit", "boom", dedup_key="k1")
    assert first.alert_id == second.alert_id
    assert center.summary()["active"] == 1
    assert center.ack(first.alert_id, "qa") is True
    assert center.active()[0]["status"] == "acked"
    assert center.resolve("unit", dedup_key="k1", reason="fixed") == 1
    assert center.summary()["active"] == 0


def test_evidence_guard_period_mismatch_and_stale(tmp_path):
    path = tmp_path / "state.json"
    path.write_text(
        json.dumps(
            {
                "period": "100",
                "updated_at": (datetime.now(_TZ) - timedelta(hours=30)).isoformat(),
            }
        ),
        encoding="utf-8",
    )
    guard = EvidenceGuard(expected_period="101")
    check = guard.check("unit", path)
    assert check.fresh is False
    assert check.reason.startswith("period_mismatch")

    guard2 = EvidenceGuard(expected_period="100", max_lag_hours=26)
    check2 = guard2.check("unit", path)
    assert check2.fresh is False
    assert check2.reason.startswith("stale")


def test_effective_config_resolves_signal_gate_conflict():
    cfg = build_effective_config()
    sg = cfg["resolved"]["signal_gate"]
    assert sg["enabled"] is True  # scheduler owns runtime switch
    assert sg["auto_apply"] is False  # model owns apply switch
    assert sg["mode"] == "observe"
    conflicts = {(c["section"], c["key"]) for c in cfg["conflicts"]}
    assert ("signal_gate", "enabled") in conflicts
    # system_config.json 为可选配置；仓库存在时必须进入有效配置快照
    assert isinstance(cfg["resolved"].get("system"), dict)
    assert cfg["resolved"]["system"], "system_config.json 存在时不应为空"


def test_super_learning_idempotent_same_cycle(tmp_path, monkeypatch):
    import src.core.adaptive.super_learning as module

    monkeypatch.setattr(module, "_STATE_PATH", tmp_path / "super.json")
    records = [{"top8_accuracy": 0.81} for _ in range(10)]
    coord = SuperLearningCoordinator()
    first = coord.evaluate(records, cycle="c1", idempotent_same_cycle=True)
    second = coord.evaluate(records, cycle="c1", idempotent_same_cycle=True)
    assert first["cycle"] == "c1"
    assert second.get("idempotent") is True
    history = json.loads((tmp_path / "super.json").read_text(encoding="utf-8"))["history"]
    assert len(history) == 1


def test_task_dependency_topology_and_callback_default():
    from src.app.auto_scheduler_v8 import AutoSchedulerV8

    scheduler = AutoSchedulerV8.__new__(AutoSchedulerV8)
    scheduler.custom_tasks = [
        "data_fetch",
        "reconcile_archive",
        "evaluation",
        "optimization",
        "training",
        "self_evolve",
        "incremental_training",
        "send_report",
        "signal_gate_sweep",
        "horizon_drift_sweep",
        "learning_contract",
        "observability_center_sweep",
    ]
    deps = scheduler._build_task_dependencies()
    assert deps["evaluation"] == ["data_fetch", "reconcile_archive"]
    assert deps["signal_gate_sweep"] == ["send_report"]
    assert deps["learning_contract"] == ["self_evolve", "evaluation"]
    assert deps["observability_center_sweep"] == ["send_report"]

    # 审计 H1：回调链默认关闭，主链是唯一执行器
    scheduler.workflow_config = {}
    assert scheduler._callback_chain_enabled() is False


def test_finalize_cycle_marks_blocked_tasks_failed():
    import threading

    from src.core.workflow.orchestrator import IntelligentWorkflowOrchestrator

    orch = IntelligentWorkflowOrchestrator.__new__(IntelligentWorkflowOrchestrator)
    orch.task_order = ["a", "b"]
    orch.active_tasks = ["a", "b"]
    orch.state = {
        "tasks": {
            "a": {"status": "completed"},
            "b": {"status": "pending"},
        },
        "workflow_status": "running",
    }
    orch._state_lock = threading.RLock()
    orch._save_state = lambda: None
    orch.finalize_cycle({"b": {"status": "BLOCKED", "blocked_by": ["a"]}})
    assert orch.state["workflow_status"] == "failed"
    assert orch.state["tasks"]["b"]["status"] == "failed"
    assert orch.state["tasks"]["b"]["error"].startswith("blocked_by")


def test_direction_arbiter_fdr_rejects_only_small_pvalues():
    from src.core.analysis.direction_arbiter import _fdr_bh

    out = _fdr_bh([0.001, 0.02, 0.5, 0.9], alpha=0.05)
    assert out == [True, True, False, False]

