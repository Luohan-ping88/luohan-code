"""日循环终态不变量检查（审计 H1/H2/H3/H7/H8 的自动验真）。

在 observability_center_sweep 末尾运行，只读以下产物并写 logs/cycle_invariants.json：
  - logs/workflow_state.json
  - logs/scheduler_v8_status.json
  - models/super_learning_state.json
  - models/system_health.json
  - models/alert_state.json
  - models/data_version.json

检查项：
  1. workflow_status 为 completed/failed，且 completed 时无 pending/in_progress 任务；
  2. scheduler last_run_success 与 failed/blocked 列表一致；
  3. super_learning 最近两条记录 cycle 不相同（同周期不得重复评估）；
  4. system_health 存在且 overall != critical；
  5. 无 active critical 告警。
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from src.core.utils.atomic_io import atomic_write_json
from src.core.utils.logger import get_logger

logger = get_logger(__name__)

ROOT = Path(__file__).resolve().parents[3]
MODELS = ROOT / "models"
LOGS = ROOT / "logs"
OUT_PATH = LOGS / "cycle_invariants.json"
_TZ = timezone(timedelta(hours=8))


def _read(path: Path) -> dict[str, Any]:
    try:
        if path.exists():
            raw = json.loads(path.read_text(encoding="utf-8"))
            return raw if isinstance(raw, dict) else {}
    except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
        logger.warning(f"[cycle_invariants] 读取失败 {path.name}: {exc!r}")
    return {}


def check_cycle_invariants(self_task: str | None = None) -> dict[str, Any]:
    """终态不变量检查。

    【O-125 2026-11-01】``self_task`` = 正在执行本检查的任务名（如
    ``observability_center_sweep``）。本检查在该任务的 handler **内部**运行，
    此刻它自己在 ``workflow_state`` 里仍是 pending（start/end 在 handler 返回
    后才落盘），且 ``workflow_status`` 仍是 ``running`` ⇒ ``workflow_terminal``
    结构性恒 False（自指假红，实测连续 5 轮：10-27 ~ 10-31）。
    同一 BUG 类的第一处已于 O-111② 在同文件调用方修过
    （``build_health_snapshot(self_task=...)``），本处是漏网的第二个消费点。

    修正口径（保留原语义，不做兜底放宽）：
      * 处于周期中（status=="running" 且 pending 含自任务）⇒ 判定
        「除自任务外无其它任务滞留非终态」—— 仍能抓出真正卡住的任务；
      * 非周期中 ⇒ 沿用原判据，行为与修复前逐位一致。
    """
    workflow = _read(LOGS / "workflow_state.json")
    scheduler = _read(LOGS / "scheduler_v8_status.json")
    super_state = _read(MODELS / "super_learning_state.json")
    health = _read(MODELS / "system_health.json")
    alerts = _read(MODELS / "alert_state.json")
    data_version = _read(MODELS / "data_version.json")

    checks: list[dict[str, Any]] = []

    def _add(name: str, passed: bool, detail: str) -> None:
        checks.append({"name": name, "passed": bool(passed), "detail": detail})

    # 1) workflow 终态一致
    status = str(workflow.get("workflow_status") or "unknown")
    tasks = workflow.get("tasks") or {}
    pending = [
        t
        for t, v in tasks.items()
        if str((v or {}).get("status")) in {"pending", "in_progress"}
    ]
    # 【O-125】自任务在 handler 返回前恒为 pending；排自后再判，避免自指假红。
    _other_pending = [t for t in pending if self_task is None or t != self_task]
    _midcycle = status == "running" and bool(self_task) and self_task in pending
    if _midcycle:
        # 周期中：只要求「除自任务外无任务滞留非终态」——卡住的任务照样被抓出。
        _terminal_passed = not _other_pending
    else:
        # 非周期中：沿用修复前判据，逐位一致。
        _terminal_passed = status in {"completed", "failed"} and (
            status != "completed" or not pending
        )
    _add(
        "workflow_terminal",
        _terminal_passed,
        f"status={status}, pending_or_in_progress={pending}, "
        f"excluded_self={self_task}, other_pending={_other_pending}",
    )

    # 2) scheduler 汇总一致
    failed = list(scheduler.get("last_failed_tasks") or [])
    blocked = list(scheduler.get("last_blocked_tasks") or [])
    last_success = bool(scheduler.get("last_run_success"))
    _add(
        "scheduler_consistency",
        (last_success and not failed and not blocked) or (not last_success),
        f"last_run_success={last_success}, failed={failed}, blocked={blocked}",
    )

    # 3) 学习契约每周期唯一
    history = super_state.get("history") or []
    last_two = [str((x or {}).get("cycle")) for x in history[-2:]]
    duplicate = len(last_two) == 2 and last_two[0] == last_two[1]
    latest_period = str(data_version.get("latest_period") or "")
    last_cycle = str((history[-1] or {}).get("cycle")) if history else ""
    _add(
        "learning_contract_single_record",
        bool(history) and not duplicate,
        f"last_two_cycles={last_two}, duplicate={duplicate}, data_latest={latest_period}, last={last_cycle}",
    )
    _add(
        "learning_contract_current_period",
        bool(last_cycle) and bool(latest_period) and last_cycle == latest_period,
        f"contract_cycle={last_cycle}, data_latest={latest_period}",
    )

    # 4) 统一健康
    _add(
        "system_health_not_critical",
        bool(health) and health.get("overall") != "critical",
        f"overall={health.get('overall')}, slo={health.get('slo', {}).get('composite')}",
    )

    # 5) 无 active critical 告警
    active = [
        a
        for a in (alerts.get("alerts") or {}).values()
        if a.get("status") in {"open", "acked"}
    ]
    critical = [a for a in active if str(a.get("severity")).lower() == "critical"]
    _add(
        "no_active_critical_alert",
        not critical,
        f"active={len(active)}, critical={len(critical)}",
    )

    passed = all(c["passed"] for c in checks)
    report = {
        "schema": "pl5.cycle_invariants/1.0",
        "generated_at": datetime.now(_TZ).isoformat(),
        "passed": passed,
        "failed_checks": [c["name"] for c in checks if not c["passed"]],
        "checks": checks,
    }
    try:
        atomic_write_json(OUT_PATH, report, indent=2)
    except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
        logger.warning(f"[cycle_invariants] 落盘失败(非阻断): {exc!r}")
    return report


def main() -> int:
    report = check_cycle_invariants()
    print(
        "[cycle_invariants] passed=%s failed=%s"
        % (report["passed"], report["failed_checks"])
    )
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
