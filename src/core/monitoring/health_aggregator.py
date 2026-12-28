"""统一健康快照（system_health.json）。

背景（审计 H8）：
  guard 看进程、sentinel 看周期、daily_check 看代码、OC 看状态文件，
  各自定义健康，没有单一视图。

本模块只读聚合：
  - scheduler_v8_status（周期是否成功、失败/阻断任务）
  - workflow_state（周期终态）
  - alert_state（active 告警）
  - observability_center_state（OC 是否新鲜）
  - data_quality（数据面体检；文件缺失/未接入时输出 not_run，不判 unhealthy）
  - restart_cap（当日重启次数）
输出 models/system_health.json（原子写），供 daily_check / guard / sentinel / 值班读取。
"""

from __future__ import annotations

import json
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from src.core.utils.atomic_io import atomic_write_json
from src.core.utils.logger import get_logger

logger = get_logger(__name__)

ROOT = Path(__file__).resolve().parents[3]
MODELS = ROOT / "models"
LOGS = ROOT / "logs"
STATE_PATH = MODELS / "system_health.json"
_TZ = timezone(timedelta(hours=8))
_STALE_HOURS = 26.0
# 【O-111 2026-10-27】单任务「跑太久」判定线。历史实测单任务最长 ~30min，
# 主链整轮 ~6h。取 3h = 单任务的 6 倍余量 ⇒ 只抓真卡死，不误判长任务。
_STUCK_TASK_HOURS = 3.0
# 【P1-1 2026-12-28】data_quality 的 healthy 口径：沿用 gate 的历史语义，只增不改。
_DQ_HEALTHY_SEVERITIES = {"ok", "normal", "pass", "healthy"}


def _read_json(path: Path) -> dict[str, Any]:
    try:
        if path.exists():
            raw = json.loads(path.read_text(encoding="utf-8"))
            return raw if isinstance(raw, dict) else {}
    except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
        logger.warning(f"[health] 读取失败 {path.name}: {exc!r}")
    return {}


def _model_degeneracy_block() -> dict[str, Any]:
    """【U7】模型退化登记（只读、只标注，不参与健康判定）。

    失败一律降级为 `{"available": False, ...}`：这条附加信息永远不能反过来
    影响 `overall`/`degraded_reasons`，否则又是一条自指环。
    """
    try:
        from src.core.monitoring.model_degeneracy import build_report, summarize

        report = build_report()
        if report.get("error"):
            return {"available": False, "error": report["error"]}
        return {
            "available": True,
            "summary": summarize(report),
            "window": report.get("window") or {},
            "degenerate_models": report.get("degenerate_models") or [],
            "near_frozen_models": report.get("near_frozen_models") or [],
            "models": {
                name: {
                    "verdict": info.get("verdict"),
                    "unique_ratio": info.get("unique_ratio"),
                    "ramp_ratio": info.get("ramp_ratio"),
                    "same_across_positions": info.get("same_across_positions"),
                    "top8_hit_rate": info.get("top8_hit_rate"),
                }
                for name, info in (report.get("models") or {}).items()
            },
            "annotation": report.get("annotation"),
        }
    except Exception as exc:  # 边界统一捕获（附加信息不得阻断健康快照）
        logger.warning(f"[health] 模型退化登记不可用(非阻断): {exc!r}")
        return {"available": False, "error": repr(exc)}


def _state_contract_block(state: dict[str, Any] | None = None) -> dict[str, Any]:
    """【A9 2026-10-28】workflow_state 产出契约登记（只读、只登记，不参与健康判定）。

    `logs/workflow_state.json` 是「状态叙事唯一真源」，但此前没有任何契约约束
    它的字段：`cycle_invariants` / 本模块 / `monitor/pl5_proc_utils` 各自猜字段、
    各自猜口径，于是反复出现「按 status 分类是假判据」这类问题（见 O-111②）。
    契约与校验器都在 `src/core/monitoring/state_contract.py`，这里只搬一行结论。

    Args:
        state: 已经读好的状态 dict（快照构建时传它，避免重复读同一个文件）。
            为 None 时回落到 `state_contract.check_file()`（读默认生产位置）。

    ⛔ 为什么必须由调用方把 state 传进来（别"优化"成这里自己读盘）：
        1) 同一个文件不必读两遍；
        2) 后果更严重的一条 —— 本仓的测试隔离是**靠路径重定向**实现的
           （见 `tests/unit/test_o111_health_self_reference.py` 把 `ha.LOGS`
           指向 tmp_path）。如果本函数内部自己调 `check_file()`，走的是
           `state_contract.DEFAULT_STATE_PATH` 这个**模块级绝对路径**，
           它不受 `ha.LOGS` 重定向影响 ⇒ 测试会**悄悄读真生产状态文件**，
           测试语义被污染，而表面上一切正常。这正是「有一条旁路绕过重定向」的
           经典形态，改之前先想清楚这一点。
       3) 另注：`build_health_snapshot` 会把 `tasks` 非法形状**降级为空表**
           继续产快照，但那只重绑定局部变量；此处传进来的始终是**原始** dict，
           所以形状违约永远能被登记到（校验器不会被快照自身的降级动作打盲）。

    ⛔ 这是**附加登记**，永远不能反过来影响 `overall` / `degraded` /
    `degraded_reasons`：状态文件格式漂移是「叙事层」问题，不是系统故障，
    把它算进健康判定就会造出第二条自指环（同 `_model_degeneracy_block()` 立场）。
    任何异常一律降级为 `{"available": False, ...}`，绝不阻断快照构建。
    """
    try:
        from src.core.monitoring.state_contract import (
            check_file,
            summarize,
            validate_state,
        )

        report = validate_state(state) if isinstance(state, dict) else check_file()
        if not report.get("available", False):
            return {"available": False, "error": report.get("error")}
        violations = report.get("violations") or []
        return {
            "available": True,
            "ok": bool(report.get("ok")),
            "summary": summarize(report),
            # 截断到 5 条：快照是给值班看的一页纸，不能被 50 条违约撑爆。
            "violations": violations[:5],
            "violation_count": len(violations),
            "warning_count": len(report.get("warnings") or []),
            "checked_tasks": report.get("checked_tasks", 0),
            "total_tasks": report.get("total_tasks", 0),
            # 截断单独出：`checked_tasks` 在截断时只是「跑过校验的项数」，
            # 混进摘要会被读成「已检查全部 N 项」，从而掩盖违约被丢弃的事实。
            "truncated": bool(report.get("truncated")),
        }
    except Exception as exc:  # 边界统一捕获（附加信息不得阻断健康快照）
        logger.warning(f"[health] 状态契约登记不可用(非阻断): {exc!r}")
        return {"available": False, "error": repr(exc)}


def _age_hours(path: Path) -> float | None:
    try:
        if path.exists():
            return max(0.0, (time.time() - path.stat().st_mtime) / 3600.0)
    except OSError:
        return None
    return None


def _parse_ts(raw: Any) -> datetime | None:
    if not raw:
        return None
    try:
        text = str(raw).strip()
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        dt = datetime.fromisoformat(text)
        return dt if dt.tzinfo else dt.replace(tzinfo=_TZ)
    except ValueError:
        return None


def build_health_snapshot(self_task: str | None = None) -> dict[str, Any]:
    """构建健康快照。

    Args:
        self_task: 调用方**自己**所属的任务名（可选）。见下方 O-111② 的说明：
            快照由主链最后一个任务内部构建时，该任务在磁盘 workflow_state 里
            仍然是 `pending`，必须由调用方自报身份才能把它排除，不能靠 status。
    """
    now = datetime.now(_TZ)
    scheduler = _read_json(LOGS / "scheduler_v8_status.json")
    workflow = _read_json(LOGS / "workflow_state.json")
    alerts = _read_json(MODELS / "alert_state.json")
    oc = _read_json(MODELS / "observability_center_state.json")
    dq_path = LOGS / "data_quality.json"
    dq = _read_json(dq_path)
    cap = _read_json(LOGS / "restart_cap.json")

    components: dict[str, Any] = {}

    # 1) 周期状态
    last_run_at = _parse_ts(scheduler.get("last_run_at"))
    run_age_h = (now - last_run_at).total_seconds() / 3600.0 if last_run_at else None
    failed = list(scheduler.get("last_failed_tasks") or [])
    blocked = list(scheduler.get("last_blocked_tasks") or [])
    # 【O-111 2026-10-27】原实现把 pending 与 in_progress 合为一个列表并要求二者皆空，
    # 但健康快照**是在主链最后一个任务内部**构建的（observability_center_sweep，
    # auto_scheduler_v8 收尾埋点）⇒ 快照时刻必然有 1 个 in_progress 任务
    # ⇒ `pipeline.healthy` 结构性恒 False ⇒ availability 恒 −30
    # ⇒ overall 恒 degraded（2026-10-25/26/27 三日实证同一形态）。
    # 现拆分为三态：pending(真未开工) / in_progress(正在跑，正常) / unfinished_overdue(超时)。
    #
    # ⛔【O-111② · 2026-10-28 二次修正】上面这条修正**只对了一半**，生产实测推翻了它：
    #   2026-10-28T01:47 的快照仍然 degraded，degraded_reasons=["pending_tasks=
    #   ['observability_center_sweep']"]，而 in_progress_tasks=[]。
    #   原因：workflow_state 对「正在执行的任务」**不写 in_progress**——它的
    #   start/end 是在 handler 返回之后才落盘的。硬证据（同一周期两个时间戳）：
    #       system_health.generated_at      = 01:47:18.140861
    #       observability_center_sweep.start_time = 01:47:18.292067   ← 晚 0.15s
    #   即快照时刻该任务在磁盘上仍是 `pending`。所以「按 status 区分 pending/
    #   in_progress」这条路径在本仓**永远不会命中 in_progress**，环照旧闭合。
    #   正确判据不是 status，而是**身份**：调用方必须自报「我是哪个任务」
    #   （self_task 参数），因为只有它自己知道。排除后单独记在
    #   `self_task_excluded` 里，不做静默丢弃 —— 否则又是一个不可审计的白名单。
    _self_task = str(self_task or "").strip() or None
    _tasks = workflow.get("tasks") or {}
    # 【A9 2026-10-28】类型守卫：crash 变降级。
    # 契约规定 `tasks` 是 dict（生产实况 26 个任务名做键），但状态文件是外部产物，
    # 可能是 str/list/None。原实现在这里直接 `.items()`，一旦形状坏了就
    # `AttributeError: 'str' object has no attribute 'items'` ⇒ **整份健康快照产不出来**
    # ⇒ 连本该登记这个形状违约的 `state_contract` 块也永远执行不到
    # （校验器被它要检的对象杀死）。故此处降级为空表继续产快照，
    # 形状违约由 `state_contract` 块登记，并在此处留一条 warning 日志。
    # ⛔ 注意：只重绑定局部变量 `_tasks`，**不修改 `workflow` 本身** ——
    # 下面 `_state_contract_block(workflow)` 必须拿到未降级的原始 dict。
    _tasks_shape_ok = isinstance(_tasks, dict)
    if not _tasks_shape_ok:
        logger.warning(
            f"[health] workflow_state.tasks 形状非法({type(_tasks).__name__})，按空表降级"
        )
        _tasks = {}
    pending_tasks = [
        t
        for t, v in _tasks.items()
        if str((v or {}).get("status")) == "pending" and t != _self_task
    ]
    in_progress_tasks = [
        t for t, v in _tasks.items() if str((v or {}).get("status")) == "in_progress"
    ]
    unfinished_overdue: list[str] = []
    for t in list(pending_tasks) + list(in_progress_tasks):
        v = _tasks.get(t) or {}
        started = _parse_ts(v.get("start_time") or v.get("last_executed_time"))
        if started is not None:
            age_h = (now - started).total_seconds() / 3600.0
            if age_h > _STUCK_TASK_HOURS:
                unfinished_overdue.append(t)
    components["pipeline"] = {
        "status": workflow.get("workflow_status"),
        "last_run_success": scheduler.get("last_run_success"),
        "last_run_at": scheduler.get("last_run_at"),
        "run_age_hours": round(run_age_h, 2) if run_age_h is not None else None,
        "failed_tasks": failed,
        "blocked_tasks": blocked,
        "pending_tasks": pending_tasks,
        "in_progress_tasks": in_progress_tasks,
        "unfinished_overdue": unfinished_overdue,
        # 【O-111②】被自报身份排除的任务名（仅当它在磁盘上仍是 pending 时才记）。
        # 保留这个字段的目的：让「为什么少了一个 pending」在快照里可读，
        # 而不是靠记忆解释一个空列表。
        "self_task_excluded": (
            _self_task
            if _self_task
            and _self_task in _tasks
            and str((_tasks.get(_self_task) or {}).get("status")) == "pending"
            else None
        ),
        "tasks_total": scheduler.get("last_run_total"),
        "tasks_success": scheduler.get("last_run_success_count"),
        "healthy": bool(scheduler.get("last_run_success"))
        and not failed
        and not blocked
        # 【O-111】pending = 真·未开工，必须照旧算不健康（否则环修成漏报）；
        # in_progress 不算（快照在主链最后一任务内部构建，必然存在 1 个）；
        # unfinished_overdue = pending/in_progress 超 3h，抓卡死。
        and not pending_tasks
        and not unfinished_overdue,
    }
    # 【O-111】新鲜度锚点：快照在周期内构建时，scheduler_v8_status.last_run_at 仍是
    # **上一轮**的收尾时间（本轮收尾写入晚于快照约 0.35s，2026-10-27 实测 05:13:51.879
    # vs 05:13:52.230）⇒ run_age 恒 ~22.6h，逼近 _STALE_HOURS=26h 的临界。
    # 周期内改用 workflow_state.updated_at（随任务推进刷新）作为锚，并标注来源。
    _wf_updated = _parse_ts(workflow.get("updated_at"))
    _in_cycle = bool(workflow.get("current_task")) or str(
        workflow.get("workflow_status") or ""
    ).lower() in {"running", "in_progress"}
    if _in_cycle and _wf_updated is not None and (
        last_run_at is None or _wf_updated > last_run_at
    ):
        last_run_at = _wf_updated
        run_age_h = max(0.0, (now - last_run_at).total_seconds() / 3600.0)
        components["pipeline"]["freshness_source"] = "workflow_state.updated_at"
        components["pipeline"]["run_age_hours"] = round(run_age_h, 2)
    else:
        components["pipeline"]["freshness_source"] = "scheduler_v8_status.last_run_at"
    if not last_run_at:
        components["pipeline"]["note"] = "no_run_record"
    elif run_age_h is not None and run_age_h > _STALE_HOURS:
        components["pipeline"]["note"] = f"stale_run:{run_age_h:.1f}h"

    # 2) 告警
    # 【O-111 2026-10-27】打断自指环：`monitor/cycle_sentinel.py` 的 STEP 0 会把
    # 「system_health=degraded:<reasons>」本身写成一条 source=system_health 的告警；
    # 该告警落进 alert_state 后又让 `components.alerts.healthy` 变 False
    # ⇒ degraded_reasons 多出 `alerts_unhealthy` ⇒ 下一 tick 再报一次……
    # 实测该环把 3 条同级告警累计到 193/283/118 次，且因 overall 永远回不到 healthy，
    # 哨兵的 resolve 分支永不执行 ⇒ **健康状态一旦降级就不可能自愈（硬死锁）**。
    # 现口径：source=system_health 的告警是「健康结论的派生副本」，只展示不参与判定。
    _all_active = [
        a
        for a in (alerts.get("alerts") or {}).values()
        if a.get("status") in {"open", "acked"}
    ]
    active_alerts = [a for a in _all_active if str(a.get("source")) != "system_health"]
    derived_alerts = [a for a in _all_active if str(a.get("source")) == "system_health"]
    by_sev: dict[str, int] = {}
    for a in active_alerts:
        sev = str(a.get("severity") or "unknown").lower()
        by_sev[sev] = by_sev.get(sev, 0) + 1
    components["alerts"] = {
        "active": len(active_alerts),
        "by_severity": by_sev,
        "healthy": len(active_alerts) == 0,
        "derived_system_health": len(derived_alerts),
        "all_active": len(_all_active),
    }

    # 3) OC 新鲜度
    oc_age = _age_hours(MODELS / "observability_center_state.json")
    components["observability_center"] = {
        "built_at": oc.get("built_at"),
        "age_hours": round(oc_age, 2) if oc_age is not None else None,
        "healthy": oc_age is not None and oc_age <= _STALE_HOURS,
    }

    # 4) 数据面
    # ⛔【P1-1 2026-12-28】此前唯一生产者 scripts/data_quality_gate.py「不进主链」
    # ⇒ 日循环里 logs/data_quality.json 从未产出 ⇒ 本分量恒 healthy=False
    # ⇒ degraded_reasons 常驻 data_quality_unhealthy（告警信噪比归零）。
    # 现在生产者已接入主链（auto_scheduler_v8 的 data_fetch 后只读触发），但
    # 「文件缺失」仍有两种含义，必须分开表达：
    #   * 从未产出（未接入/被禁用/从未跑过）⇒ status=not_run，**不是 unhealthy**；
    #   * 文件在但内容不合契约（缺 severity / JSON 损坏）⇒ status=invalid，照旧告警。
    # 文件正常时 healthy 口径与旧实现逐字一致，避免顺手放宽真正脏数据的告警。
    dq_sev = str(dq.get("severity") or "").strip().lower()
    dq_age = _age_hours(dq_path)
    if not dq_path.exists():
        components["data_quality"] = {
            "status": "not_run",
            "severity": "not_run",
            "schema": None,
            "generated_at": None,
            "age_hours": None,
            "healthy": True,
            "reason": (
                "logs/data_quality.json 不存在：data_quality_gate 未接入或本轮未执行，"
                "该分量按 not_run 处理，不判 unhealthy"
            ),
        }
    elif not dq_sev:
        components["data_quality"] = {
            "status": "invalid",
            "severity": "unknown",
            "schema": dq.get("schema"),
            "generated_at": dq.get("generated_at"),
            "age_hours": round(dq_age if dq_age is not None else -1, 2),
            "healthy": False,
            "reason": "logs/data_quality.json 存在但缺少 severity（损坏或非 gate 产物）",
        }
    else:
        dq_healthy = dq_sev in _DQ_HEALTHY_SEVERITIES
        dq_reason = None
        if not dq_healthy:
            dq_reason = "；".join(str(r) for r in (dq.get("reasons") or [])[:3]) or (
                f"severity={dq_sev}"
            )
        components["data_quality"] = {
            "status": dq_sev,
            "severity": dq_sev,
            "schema": dq.get("schema"),
            "generated_at": dq.get("generated_at"),
            "age_hours": round(dq_age if dq_age is not None else -1, 2),
            "healthy": dq_healthy,
            "reason": dq_reason,
        }

    # 5) 重启配额
    components["restart_cap"] = {
        "restart_day": cap.get("restart_day"),
        "count": cap.get("count", 0),
        "healthy": int(cap.get("count", 0) or 0) < 6,
    }

    # 6) 模型质量（仅供 SLO，不参与 overall 告警分级）
    eval_fb = _read_json(MODELS / "evaluation_feedback.json")
    try:
        top8 = float(eval_fb.get("top8_accuracy"))
    except (TypeError, ValueError):
        top8 = None
    if top8 is None:
        model_score = 50.0
    elif top8 >= 0.80:
        model_score = 100.0
    elif top8 >= 0.78:
        model_score = 85.0
    elif top8 >= 0.75:
        model_score = 70.0
    else:
        model_score = 50.0
    components["model_quality"] = {
        "top8_accuracy": top8,
        "baseline": 0.80,
        "score": round(model_score, 1),
        "healthy": top8 is not None and top8 >= 0.80,
    }

    # 7) 四维 SLO（审计 H8/A7：替代“恒 0 复合扣分”的单一评分）
    availability = 100.0
    if components["pipeline"].get("note") == "no_run_record" or str(
        components["pipeline"].get("note", "")
    ).startswith("stale_run"):
        availability -= 50.0
    if not components["pipeline"].get("healthy"):
        availability -= 30.0
    if pending_tasks:
        availability -= 20.0
    if workflow.get("workflow_status") == "failed":
        availability -= 20.0
    if not components["restart_cap"].get("healthy"):
        availability -= 20.0
    availability = max(0.0, min(100.0, availability))

    data_freshness = 100.0
    _dq_block = components["data_quality"]
    # 【P1-1 2026-12-28】not_run = 从未产出，无法判定新鲜度，不能按「过期」扣分；
    # 否则修好生产者接线后，任何一次漏跑仍会把 SLO 永久压低（结构性失真）。
    if not _dq_block.get("healthy"):
        data_freshness -= 40.0
    if not components["observability_center"].get("healthy"):
        data_freshness -= 30.0
    if _dq_block.get("status") != "not_run":
        _dq_age = _dq_block.get("age_hours")
        if _dq_age is None or float(_dq_age) < 0 or float(_dq_age) > _STALE_HOURS:
            data_freshness -= 30.0
    data_freshness = max(0.0, min(100.0, data_freshness))

    governance = 100.0
    governance -= 25.0 * float(by_sev.get("critical", 0))
    governance -= 10.0 * float(by_sev.get("warning", 0))
    governance -= 15.0 * float(len(blocked))
    governance -= 15.0 * float(len(failed))
    governance = max(0.0, min(100.0, governance))

    composite = round(
        0.35 * availability
        + 0.25 * data_freshness
        + 0.25 * model_score
        + 0.15 * governance,
        1,
    )
    _min_dim = min(availability, data_freshness, model_score, governance)
    slo_status = (
        "healthy"
        if composite >= 80 and _min_dim >= 60
        else ("degraded" if composite >= 60 and _min_dim >= 40 else "critical")
    )
    slo = {
        "availability": round(availability, 1),
        "data_freshness": round(data_freshness, 1),
        "model_quality": round(model_score, 1),
        "governance": round(governance, 1),
        "composite": composite,
        "min_dimension": round(_min_dim, 1),
        "weights": {
            "availability": 0.35,
            "data_freshness": 0.25,
            "model_quality": 0.25,
            "governance": 0.15,
        },
        "status": slo_status,
    }

    # 总体判定：critical > degraded > healthy
    critical_reasons: list[str] = []
    degraded_reasons: list[str] = []
    if by_sev.get("critical"):
        critical_reasons.append(f"critical_alerts={by_sev['critical']}")
    if components["pipeline"].get("note") == "no_run_record":
        critical_reasons.append("pipeline_no_run_record")
    elif components["pipeline"].get("note", "").startswith("stale_run"):
        critical_reasons.append(components["pipeline"]["note"])
    if workflow.get("workflow_status") == "failed":
        degraded_reasons.append("workflow_failed")
    for key in ("alerts", "observability_center", "data_quality"):
        if not components[key].get("healthy"):
            degraded_reasons.append(f"{key}_unhealthy")
    if blocked:
        degraded_reasons.append(f"blocked_tasks={blocked}")
    if failed:
        degraded_reasons.append(f"failed_tasks={failed}")
    if pending_tasks:
        degraded_reasons.append(f"pending_tasks={pending_tasks}")
    if unfinished_overdue:
        degraded_reasons.append(f"unfinished_overdue={unfinished_overdue}")

    # 【A9 2026-10-28】形状违约必须留痕，否则降级成假绿。
    # `_tasks` 坏形状时已降级为空表 ⇒ pending_tasks/in_progress_tasks 全空
    # ⇒ `pipeline.healthy` 会看起来是 True，等于「读不到状态 = 一切正常」。
    # 只**追加这一条** reason，不改任何既有 reason 的计算与顺序（追加点在全部
    # 既有 reason 尘埃落定之后，故既有输出逐字不变）。
    if not _tasks_shape_ok:
        degraded_reasons.append("workflow_tasks_shape_invalid")

    if critical_reasons:
        overall = "critical"
    elif degraded_reasons:
        overall = "degraded"
    else:
        overall = "healthy"

    snapshot = {
        "schema": "pl5.system_health/1.0",
        "generated_at": now.isoformat(),
        "overall": overall,
        "slo": slo,
        "critical_reasons": critical_reasons,
        "degraded_reasons": degraded_reasons,
        "components": components,
        # 【U7·2026-10-27】模型退化登记：**附加信息，不参与 overall 判定**。
        # 在已验证 i.i.d. 的数据上，近冻结模型是把融合拉回均匀分布的机制本身，
        # 不是故障；把它算进 degraded_reasons 会制造第二个假红。任何异常都不得
        # 影响健康快照主结构，故整块 try/except 兜底。
        "model_degeneracy": _model_degeneracy_block(),
        # 【A9·2026-10-28】状态文件产出契约登记：同样是**附加信息，不参与 overall**。
        # 它回答「workflow_state.json 还符合契约吗」，而不是「系统健康吗」。
        # 复用上面已经读好的 workflow dict，不重复读盘。
        "state_contract": _state_contract_block(workflow),
    }
    try:
        STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_json(STATE_PATH, snapshot, indent=2)
    except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
        logger.warning(f"[health] system_health 落盘失败(非阻断): {exc!r}")
    return snapshot


def read_health_snapshot() -> dict[str, Any]:
    return _read_json(STATE_PATH)


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(description="PL5 统一健康快照")
    parser.add_argument("--json", action="store_true", help="输出完整 JSON")
    args = parser.parse_args(argv)
    snap = build_health_snapshot()
    if args.json:
        print(json.dumps(snap, ensure_ascii=False, indent=2))
    else:
        print(
            "[health] overall=%s critical=%s degraded=%s"
            % (snap["overall"], snap["critical_reasons"], snap["degraded_reasons"])
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
