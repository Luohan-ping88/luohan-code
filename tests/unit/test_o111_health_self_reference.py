"""O-111 回归锁：统一健康快照的两处「自指环」。

背景（2026-10-27 实证，models/system_health.json 05:13:51 快照）：
    overall=degraded, slo.availability=50.0, composite=79.5,
    degraded_reasons=['alerts_unhealthy', "pending_tasks=['observability_center_sweep']"]

两个成因都是**结构性自指**，与系统真实健康无关：

① pending 环 —— 快照构建发生在主链最后一个任务内部
   （observability_center_sweep，result.health 就是本函数的返回值），
   此刻该任务自身 status=in_progress ⇒ 原实现把 pending 与 in_progress 合并计数
   ⇒ `pipeline.healthy` 恒 False ⇒ availability 恒 −30 ⇒ overall 恒 degraded。
   证据：logs/workflow_state.json 26 个任务**全部 completed**，
   而快照里却报 pending_tasks=['observability_center_sweep']。

② 告警环 —— monitor/cycle_sentinel.py STEP 0 把
   「system_health=degraded:<reasons>」本身写回 alert_state（source=system_health）；
   该副本又让 components.alerts.healthy=False ⇒ degraded_reasons 多出 alerts_unhealthy
   ⇒ 下一 tick 再报一次 ⇒ **overall 永远回不到 healthy，哨兵的 resolve 分支永不执行**。
   实测 3 条同级告警分别累计 193/283/118 次、跨 2 天仍 open。

本测试把两个环都钉死；任何一侧回退即红。
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from src.core.monitoring import health_aggregator as ha

_TZ = timezone(timedelta(hours=8))


def _iso(dt: datetime) -> str:
    return dt.astimezone(_TZ).isoformat()


def _write(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


@pytest.fixture()
def env(tmp_path, monkeypatch):
    """把快照的 7 个输入全部重定向到 tmp，绝不读生产状态。"""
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
    _write(logs / "data_quality.json", {"severity": "ok", "generated_at": _iso(now)})
    _write(logs / "restart_cap.json", {"restart_day": now.date().isoformat(), "count": 0})
    _write(
        models / "observability_center_state.json",
        {"built_at": _iso(now)},
    )
    _write(models / "evaluation_feedback.json", {"top8_accuracy": 0.8133})
    return {"logs": logs, "models": models, "now": now}


def _workflow(now, tasks, *, status="running", current_task="observability_center_sweep"):
    return {
        "workflow_status": status,
        "current_task": current_task,
        "start_time": _iso(now - timedelta(hours=6)),
        "end_time": None,
        "updated_at": _iso(now - timedelta(seconds=30)),
        "cycle_date": now.date().isoformat(),
        "tasks": tasks,
    }


def test_in_progress_task_is_not_pending(env):
    """① 周期末构建快照时，自身 in_progress 不得把 pipeline 判成不健康。"""
    now = env["now"]
    tasks = {f"t{i}": {"status": "completed"} for i in range(25)}
    tasks["observability_center_sweep"] = {
        "status": "in_progress",
        "start_time": _iso(now - timedelta(seconds=5)),
    }
    _write(env["logs"] / "workflow_state.json", _workflow(now, tasks))
    _write(env["models"] / "alert_state.json", {"alerts": {}})

    snap = ha.build_health_snapshot()
    pipe = snap["components"]["pipeline"]
    assert pipe["pending_tasks"] == [], pipe
    assert pipe["in_progress_tasks"] == ["observability_center_sweep"], pipe
    assert pipe["unfinished_overdue"] == [], pipe
    assert pipe["healthy"] is True, pipe
    assert snap["slo"]["availability"] == 100.0, snap["slo"]
    assert "pending_tasks" not in ",".join(snap.get("degraded_reasons") or []), snap


def test_genuinely_pending_task_still_degrades(env):
    """② 真·未开工（status=pending）必须照旧降级——不得把环修成漏报。"""
    now = env["now"]
    tasks = {"a": {"status": "completed"}}
    tasks["never_started"] = {"status": "pending"}
    _write(env["logs"] / "workflow_state.json", _workflow(now, tasks, current_task="x"))
    _write(env["models"] / "alert_state.json", {"alerts": {}})

    snap = ha.build_health_snapshot()
    assert snap["components"]["pipeline"]["pending_tasks"] == ["never_started"]
    assert snap["components"]["pipeline"]["healthy"] is False
    assert any("pending_tasks" in r for r in snap["degraded_reasons"]), snap["degraded_reasons"]


def test_stuck_in_progress_is_reported(env):
    """③ in_progress 超 3h 视为卡死，仍要降级（保留检测能力）。"""
    now = env["now"]
    tasks = {
        "training": {
            "status": "in_progress",
            "start_time": _iso(now - timedelta(hours=5)),
        }
    }
    _write(env["logs"] / "workflow_state.json", _workflow(now, tasks, current_task="training"))
    _write(env["models"] / "alert_state.json", {"alerts": {}})

    snap = ha.build_health_snapshot()
    pipe = snap["components"]["pipeline"]
    assert pipe["unfinished_overdue"] == ["training"], pipe
    assert pipe["healthy"] is False
    assert any("unfinished_overdue" in r for r in snap["degraded_reasons"]), snap["degraded_reasons"]


def test_derived_system_health_alert_does_not_feed_back(env):
    """④ 告警环：source=system_health 的派生副本不得参与 alerts.healthy 判定。"""
    now = env["now"]
    _write(env["logs"] / "workflow_state.json", _workflow(now, {"a": {"status": "completed"}}))
    _write(
        env["models"] / "alert_state.json",
        {
            "alerts": {
                "d1": {
                    "alert_id": "d1",
                    "severity": "warning",
                    "source": "system_health",
                    "message": "system_health=degraded: alerts_unhealthy",
                    "dedup_key": "overall",
                    "status": "open",
                    "last_seen": _iso(now),
                    "count": 283,
                }
            }
        },
    )

    snap = ha.build_health_snapshot()
    al = snap["components"]["alerts"]
    assert al["active"] == 0, al
    assert al["derived_system_health"] == 1, al
    assert al["all_active"] == 1, al
    assert al["healthy"] is True, al
    assert snap["overall"] == "healthy", snap
    assert "alerts_unhealthy" not in (snap.get("degraded_reasons") or []), snap


def test_primary_alert_still_counts(env):
    """⑤ 原发告警（source≠system_health）必须照旧参与判定——环修好不等于告警失效。"""
    now = env["now"]
    _write(env["logs"] / "workflow_state.json", _workflow(now, {"a": {"status": "completed"}}))
    _write(
        env["models"] / "alert_state.json",
        {
            "alerts": {
                "p1": {
                    "alert_id": "p1",
                    "severity": "warning",
                    "source": "pl5_guard",
                    "message": "free mem 900MB < 1200MB",
                    "dedup_key": "low_mem",
                    "status": "open",
                    "last_seen": _iso(now),
                    "count": 3,
                }
            }
        },
    )

    snap = ha.build_health_snapshot()
    assert snap["components"]["alerts"]["active"] == 1
    assert snap["components"]["alerts"]["healthy"] is False
    assert "alerts_unhealthy" in (snap.get("degraded_reasons") or []), snap["degraded_reasons"]


def test_in_cycle_freshness_uses_workflow_updated_at(env):
    """⑥ 周期内新鲜度锚：scheduler 状态还没写本轮收尾，不得据此判 stale。"""
    now = env["now"]
    _write(
        env["logs"] / "scheduler_v8_status.json",
        {
            "last_run_at": _iso(now - timedelta(hours=23)),
            "last_run_success": True,
            "last_run_total": 26,
            "last_run_success_count": 26,
        },
    )
    _write(env["logs"] / "workflow_state.json", _workflow(now, {"a": {"status": "completed"}}))
    _write(env["models"] / "alert_state.json", {"alerts": {}})

    snap = ha.build_health_snapshot()
    pipe = snap["components"]["pipeline"]
    assert pipe["freshness_source"] == "workflow_state.updated_at", pipe
    assert pipe["run_age_hours"] < 1.0, pipe
    assert pipe.get("note") is None, pipe
    assert snap["critical_reasons"] == [], snap


def test_out_of_cycle_keeps_scheduler_anchor(env):
    """⑦ 周期外仍用 scheduler 收尾时间；真 stale 必须报 critical。"""
    now = env["now"]
    _write(
        env["logs"] / "scheduler_v8_status.json",
        {
            "last_run_at": _iso(now - timedelta(hours=40)),
            "last_run_success": True,
            "last_run_total": 26,
            "last_run_success_count": 26,
        },
    )
    _write(
        env["logs"] / "workflow_state.json",
        _workflow(now, {"a": {"status": "completed"}}, status="completed", current_task=None),
    )
    _write(env["models"] / "alert_state.json", {"alerts": {}})

    snap = ha.build_health_snapshot()
    pipe = snap["components"]["pipeline"]
    assert pipe["freshness_source"] == "scheduler_v8_status.last_run_at", pipe
    assert str(pipe.get("note", "")).startswith("stale_run"), pipe
    assert snap["critical_reasons"] == ["stale_run:40.0h"], snap
    assert snap["overall"] == "critical"


# ═══════════════════════════════════════════════════════════════
# 【O-111② 2026-10-28 二次修正】「按 status 区分 pending/in_progress」在生产上
# **一次都没命中过**，因为 workflow_state 对正在执行的任务不写 in_progress：
# 它的 start/end 在 handler 返回之后才落盘。当日硬证据（同一周期两个时间戳）：
#     system_health.generated_at             = 01:47:18.140861
#     observability_center_sweep.start_time  = 01:47:18.292067   ← 晚 0.15s
# 于是快照时刻该任务在磁盘上仍是 pending，degraded_reasons 里照样出现
#     ["pending_tasks=['observability_center_sweep']"]
# 正确判据是**身份**（调用方自报 self_task），不是 status。以下四条锁死这一点。
# ═══════════════════════════════════════════════════════════════
def _production_shape_tasks(now, extra=None):
    """复刻生产实况：26 个任务全 completed，唯独快照构建者仍是 pending。"""
    tasks = {f"t{i}": {"status": "completed"} for i in range(25)}
    tasks["observability_center_sweep"] = {"status": "pending"}
    if extra:
        tasks.update(extra)
    return tasks


def test_self_task_pending_is_excluded(env):
    """④ 自报身份后，磁盘上仍为 pending 的自身任务不再把 pipeline 判成不健康。"""
    now = env["now"]
    _write(
        env["logs"] / "workflow_state.json",
        _workflow(now, _production_shape_tasks(now)),
    )
    _write(env["models"] / "alert_state.json", {"alerts": {}})

    snap = ha.build_health_snapshot(self_task="observability_center_sweep")
    pipe = snap["components"]["pipeline"]
    assert pipe["pending_tasks"] == [], pipe
    assert pipe["self_task_excluded"] == "observability_center_sweep", pipe
    assert pipe["healthy"] is True, pipe
    assert snap["overall"] == "healthy", snap.get("degraded_reasons")
    assert snap["slo"]["availability"] == 100.0, snap["slo"]


def test_without_self_task_the_ring_reappears(env):
    """⑤ 反证：同一份状态，不传 self_task 时环必然复现。

    这条是本修正的**因果证明**——差值只能来自 self_task 参数，
    不是别的分支顺手把它修好了。
    """
    now = env["now"]
    _write(
        env["logs"] / "workflow_state.json",
        _workflow(now, _production_shape_tasks(now)),
    )
    _write(env["models"] / "alert_state.json", {"alerts": {}})

    snap = ha.build_health_snapshot()
    pipe = snap["components"]["pipeline"]
    assert pipe["pending_tasks"] == ["observability_center_sweep"], pipe
    assert pipe["self_task_excluded"] is None, pipe
    assert pipe["healthy"] is False
    assert any("pending_tasks" in r for r in snap["degraded_reasons"])


def test_self_task_exclusion_never_masks_other_pending(env):
    """⑥ 排除只针对自报的那一个：还有别的任务真未开工 → 照样降级。"""
    now = env["now"]
    tasks = _production_shape_tasks(now, extra={"never_started": {"status": "pending"}})
    _write(env["logs"] / "workflow_state.json", _workflow(now, tasks))
    _write(env["models"] / "alert_state.json", {"alerts": {}})

    snap = ha.build_health_snapshot(self_task="observability_center_sweep")
    pipe = snap["components"]["pipeline"]
    assert pipe["pending_tasks"] == ["never_started"], pipe
    assert pipe["healthy"] is False
    assert any("pending_tasks" in r for r in snap["degraded_reasons"])


def test_self_task_excluded_field_is_none_when_already_completed(env):
    """⑦ 自身任务已完成时不留噪声字段（快照在别处构建的情形）。"""
    now = env["now"]
    tasks = {f"t{i}": {"status": "completed"} for i in range(26)}
    tasks["observability_center_sweep"] = {"status": "completed"}
    _write(env["logs"] / "workflow_state.json", _workflow(now, tasks))
    _write(env["models"] / "alert_state.json", {"alerts": {}})

    snap = ha.build_health_snapshot(self_task="observability_center_sweep")
    assert snap["components"]["pipeline"]["self_task_excluded"] is None
