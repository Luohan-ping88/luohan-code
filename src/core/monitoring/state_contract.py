"""workflow_state.json 产出契约 + 只读非阻断校验器（A9 · 2026-10-28）。

背景
----
`logs/workflow_state.json` 已被确认为「状态叙事唯一真源」：

  - `src/core/monitoring/cycle_invariants.py`   读它做周期不变量检查
  - `src/core/monitoring/health_aggregator.py`  读它做周期终态判定
  - `monitor/pl5_proc_utils.py`                 读它判 `last_successful_run`

但此前**没有任何契约约束它的字段**，三处各自猜字段、各自猜口径，于是反复
出现「按 status 分类是假判据」这类问题（O-111② 实证：正在执行的任务在磁盘上
仍然是 `pending`，因为 start/end 是在 handler 返回之后才落盘的）。

本模块只做两件事：

  1. 把**最小产出契约**写成常量 —— 写者（`orchestrator._save_state`）一旦改字段，
     测试立刻变红，必须同步契约；
  2. 提供**只读、非阻断**校验器 —— 任何违约只登记，绝不抛异常、绝不阻断主链。

⛔ 四条铁律
-----------
1. **`tasks` 是 dict 不是 list**。生产实测 `len=26`，键为任务名
   （`data_fetch` / `evaluation` / ... / `observability_center_sweep`）。
   任何按 list 写的校验会全盘误判 —— 这是本任务最大的坑。
   list 只可能出现在旧备份里，遇到时**不判违约**，只记 `TASKS_IS_LIST` 警告。
2. **`cycle_date` 是「锚点日」，不是 `end_time` 的日期**。生产实测
   `start_time=2026-10-27T23:35:59+08:00`、`end_time=2026-10-28T01:47:18+08:00`、
   `cycle_date=2026-10-27`：跨午夜是 T01 刻意定义的锚点语义（周期归属看开工日），
   因此日期不一致只能记 `CYCLE_DATE_CROSSES_MIDNIGHT` 警告，**不算违约**。
3. **本模块不 import 主链重模块**（尤其不在模块顶层 import `orchestrator`），
   否则校验器一坏就把主链拖下水。枚举口径对账放在**测试**里做
   （`tests/unit/test_state_contract.py`），运行时不背这个包袱。
4. **恒 `sys.exit(0)`**。这是体检工具，不是门禁：它报红只是登记，
   绝不允许让调用方的流水线因为一份状态文件格式漂移而中断。

用法
----
    python -m src.core.monitoring.state_contract
"""

from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

# 【A9 2026-10-28】契约常量：写者（orchestrator）与读者（本模块）唯一的共同语言。
# 任务级状态枚举，与 `src.core.workflow.orchestrator.TaskStatus` 逐值对齐。
TASK_STATUSES: frozenset[str] = frozenset({"pending", "in_progress", "completed", "failed"})
# 工作流级状态枚举，与 `src.core.workflow.orchestrator.WorkflowStatus` 逐值对齐。
WORKFLOW_STATUSES: frozenset[str] = frozenset({"idle", "running", "paused", "completed", "failed"})
# 顶层必备键。只取「下游真的会用」的最小集合，不追求全量镜像。
REQUIRED_TOP_KEYS: tuple[str, ...] = (
    "workflow_status",
    "tasks",
    "start_time",
    "end_time",
    "cycle_date",
    "updated_at",
)
# 单任务项必备键。`result` / `error` / `retry_count` 等是可选增强，不入契约。
REQUIRED_TASK_KEYS: tuple[str, ...] = ("status", "start_time", "end_time")

# 违约码取值域（严格限定，不得自由扩展 —— 下游按 code 归档/告警）。
VIOLATION_CODES: frozenset[str] = frozenset(
    {
        "MISSING_TOP_KEY",
        "BAD_TOP_TYPE",
        "UNKNOWN_WORKFLOW_STATUS",
        "TASKS_NOT_DICT",
        "TASK_NOT_DICT",
        "MISSING_TASK_KEY",
        "UNKNOWN_TASK_STATUS",
        "BAD_TIMESTAMP",
    }
)
# 警告码取值域（同样严格限定）。
WARNING_CODES: frozenset[str] = frozenset(
    {
        "TASKS_IS_LIST",
        "CYCLE_DATE_CROSSES_MIDNIGHT",
    }
)

# 终态：一旦进入就必须有 end_time。
_TERMINAL_WORKFLOW_STATUSES: frozenset[str] = frozenset({"completed", "failed"})

# 生产状态文件位置（`src/core/monitoring/state_contract.py` → parents[3] == 仓库根）。
# 保持为模块常量是为了让测试可以 monkeypatch 重定向，绝不读生产文件。
DEFAULT_STATE_PATH: Path = Path(__file__).resolve().parents[3] / "logs" / "workflow_state.json"

_TZ = timezone(timedelta(hours=8))


class _Collector:
    """违约/警告收集器。

    达到 `limit` 后**停止追加**并置 `truncated = True`：
    校验报告要能贴进值班快照，不能被一份烂文件撑成几万行。
    """

    __slots__ = ("_items", "_limit", "truncated")

    def __init__(self, limit: int) -> None:
        self._items: list[dict[str, str]] = []
        self._limit: int = max(1, int(limit))
        self.truncated: bool = False

    def add(self, code: str, path: str, detail: str) -> None:
        """登记一条。超限时只置 truncated，不再追加（不抛异常）。"""
        if len(self._items) >= self._limit:
            self.truncated = True
            return
        self._items.append({"code": code, "path": path, "detail": detail})

    def items(self) -> list[dict[str, str]]:
        """返回已登记条目的浅拷贝，避免调用方误改内部状态。"""
        return list(self._items)

    def count(self) -> int:
        return len(self._items)


def _parse_ts(raw: Any) -> datetime | None:
    """解析 ISO8601 时间戳；口径与 `health_aggregator._parse_ts` 完全一致。

    - 以 `Z` 结尾 ⇒ 视为 UTC（替换为 `+00:00`，兼容 Python < 3.11 的 fromisoformat）
    - 无时区信息 ⇒ 补 +08:00（本平台全部本地时间都在东八区）
    - 解析失败 ⇒ 返回 None（**不抛异常**）
    """
    if not raw:
        return None
    try:
        text = str(raw).strip()
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        dt = datetime.fromisoformat(text)
        return dt if dt.tzinfo else dt.replace(tzinfo=_TZ)
    except (ValueError, TypeError):
        return None


def _build_report(
    violations: _Collector,
    warnings: _Collector,
    *,
    checked_tasks: int,
    total_tasks: int,
    path: str | None = None,
) -> dict[str, Any]:
    """把收集器整理成对外报告 dict（形状固定，下游可直接依赖）。"""
    report: dict[str, Any] = {
        "available": True,
        "ok": violations.count() == 0,
        "violations": violations.items(),
        "warnings": warnings.items(),
        "checked_tasks": checked_tasks,
        "total_tasks": total_tasks,
        # 违约超限被截断时为 True（提醒读者：真实违约数可能更多）。
        "truncated": violations.truncated,
    }
    if path is not None:
        report["path"] = path
    return report


def _coerce_task_map(
    raw_tasks: Any, violations: _Collector, warnings: _Collector
) -> dict[Any, Any] | None:
    """把 `tasks` 统一成 dict 视图。

    - dict ⇒ 主路径，原样返回（**生产实况就是这个形状**）
    - list ⇒ 旧备份兼容：按索引转成 `{"0": item, ...}` 继续校验，只记 warning
    - 其它 ⇒ `TASKS_NOT_DICT` 违约，返回 None（无法继续逐项校验）
    """
    if isinstance(raw_tasks, dict):
        return raw_tasks
    if isinstance(raw_tasks, list):
        warnings.add(
            "TASKS_IS_LIST",
            "$.tasks",
            f"tasks 契约形状是 dict（生产实况 26 个任务名做键），实际为 list(len={len(raw_tasks)})；"
            "已按索引兼容校验，不判违约",
        )
        return {str(index): item for index, item in enumerate(raw_tasks)}
    violations.add(
        "TASKS_NOT_DICT",
        "$.tasks",
        f"tasks 必须是 dict，实际 {type(raw_tasks).__name__}",
    )
    return None


def _check_task(
    name: Any,
    item: Any,
    violations: _Collector,
) -> None:
    """校验单个任务项（键集 + status 枚举 + 时间戳可解析性）。"""
    path = f"$.tasks[{name!r}]"
    if not isinstance(item, dict):
        violations.add(
            "TASK_NOT_DICT",
            path,
            f"任务项必须是 dict，实际 {type(item).__name__}",
        )
        return

    for key in REQUIRED_TASK_KEYS:
        if key not in item:
            violations.add(
                "MISSING_TASK_KEY",
                f"{path}.{key}",
                "契约要求的任务键缺失",
            )

    if "status" in item:
        status = item.get("status")
        if not isinstance(status, str):
            # 码域只有 UNKNOWN_TASK_STATUS 承载「任务 status 不合格」，不另开新码。
            violations.add(
                "UNKNOWN_TASK_STATUS",
                f"{path}.status",
                f"status 必须是 str，实际 {type(status).__name__}",
            )
        elif status not in TASK_STATUSES:
            violations.add(
                "UNKNOWN_TASK_STATUS",
                f"{path}.status",
                f"未知取值 {status!r}（允许：{sorted(TASK_STATUSES)}）",
            )

    # 任务级时间戳允许 None（pending 任务尚未开工/收工），但只要给了就必须可解析。
    for key in ("start_time", "end_time"):
        if key in item and item[key] is not None:
            if _parse_ts(item[key]) is None:
                violations.add(
                    "BAD_TIMESTAMP",
                    f"{path}.{key}",
                    f"给了值但无法解析为 ISO8601：{item[key]!r}",
                )


def _validate(state: Any, max_violations: int) -> dict[str, Any]:
    """`validate_state` 的实际实现（外层统一兜异常）。"""
    limit = max(1, int(max_violations))
    violations = _Collector(limit)
    # 警告最多只有两类，给个宽松上限即可（不参与 truncated 语义）。
    warnings = _Collector(max(10, limit))

    # ── 顶层形状 ────────────────────────────────────────────────
    if not isinstance(state, dict):
        violations.add(
            "BAD_TOP_TYPE",
            "$",
            f"状态文件顶层必须是 dict，实际 {type(state).__name__}",
        )
        return _build_report(violations, warnings, checked_tasks=0, total_tasks=0)

    # ── 必需的顶层键（缺失即违约，顺序固定便于对账）────────────
    for key in REQUIRED_TOP_KEYS:
        if key not in state:
            violations.add("MISSING_TOP_KEY", f"$.{key}", "契约要求的顶层键缺失")

    # ── workflow_status：类型 + 枚举 ───────────────────────────
    wf_status: Any = state.get("workflow_status")
    if "workflow_status" in state:
        if not isinstance(wf_status, str):
            violations.add(
                "BAD_TOP_TYPE",
                "$.workflow_status",
                f"必须是 str，实际 {type(wf_status).__name__}",
            )
            wf_status = None
        elif wf_status not in WORKFLOW_STATUSES:
            violations.add(
                "UNKNOWN_WORKFLOW_STATUS",
                "$.workflow_status",
                f"未知取值 {wf_status!r}（允许：{sorted(WORKFLOW_STATUSES)}）",
            )

    # ── start_time：必须可解析 ─────────────────────────────────
    start_dt: datetime | None = None
    if "start_time" in state:
        raw_start: Any = state.get("start_time")
        if not isinstance(raw_start, str):
            violations.add(
                "BAD_TOP_TYPE",
                "$.start_time",
                f"必须是 str，实际 {type(raw_start).__name__}",
            )
        else:
            start_dt = _parse_ts(raw_start)
            if start_dt is None:
                violations.add(
                    "BAD_TIMESTAMP",
                    "$.start_time",
                    f"无法解析为 ISO8601：{raw_start!r}",
                )

    # ── end_time：终态必填，给了就必须可解析 ────────────────────
    if "end_time" in state:
        raw_end: Any = state.get("end_time")
        if raw_end is None:
            if wf_status in _TERMINAL_WORKFLOW_STATUSES:
                violations.add(
                    "BAD_TIMESTAMP",
                    "$.end_time",
                    f"workflow_status={wf_status} 是终态，end_time 不得为 None",
                )
            # running / idle / paused 期间 end_time 为 None 是合法形态，不违约。
        elif not isinstance(raw_end, str):
            violations.add(
                "BAD_TOP_TYPE",
                "$.end_time",
                f"必须是 str 或 None，实际 {type(raw_end).__name__}",
            )
        elif _parse_ts(raw_end) is None:
            violations.add(
                "BAD_TIMESTAMP",
                "$.end_time",
                f"无法解析为 ISO8601：{raw_end!r}",
            )

    # ── updated_at：只校验类型（不参与时间序判定）───────────────
    if "updated_at" in state and not isinstance(state.get("updated_at"), str):
        violations.add(
            "BAD_TOP_TYPE",
            "$.updated_at",
            f"必须是 str，实际 {type(state.get('updated_at')).__name__}",
        )

    # ── cycle_date：锚点日语义 ⇒ 日期不符只告警 ─────────────────
    if "cycle_date" in state:
        raw_cycle: Any = state.get("cycle_date")
        if not isinstance(raw_cycle, str):
            violations.add(
                "BAD_TOP_TYPE",
                "$.cycle_date",
                f"必须是 str，实际 {type(raw_cycle).__name__}",
            )
        elif start_dt is not None and raw_cycle != start_dt.date().isoformat():
            warnings.add(
                "CYCLE_DATE_CROSSES_MIDNIGHT",
                "$.cycle_date",
                f"cycle_date={raw_cycle} 与 start_time 日期 {start_dt.date().isoformat()} 不同"
                "（T01 锚点日语义：周期归属看开工日，跨午夜属正常，只登记不判违约）",
            )

    # ── tasks：dict 主路径 / list 兼容 / 其它违约 ───────────────
    checked_tasks = 0
    total_tasks = 0
    if "tasks" in state:
        task_map = _coerce_task_map(state.get("tasks"), violations, warnings)
        if task_map is not None:
            total_tasks = len(task_map)
            for name, item in task_map.items():
                if violations.truncated:
                    break
                checked_tasks += 1
                _check_task(name, item, violations)

    return _build_report(
        violations,
        warnings,
        checked_tasks=checked_tasks,
        total_tasks=total_tasks,
    )


def validate_state(state: Any, *, max_violations: int = 50) -> dict[str, Any]:
    """校验一个已经反序列化好的 workflow_state 对象。

    Args:
        state: 反序列化后的状态对象。正常情况下是 dict；传 None/list/int 也**不会崩**。
        max_violations: 最多登记多少条违约。默认 50，防止烂文件撑爆报告。

    Returns:
        报告 dict：
          - 正常: `{"available": True, "ok": bool, "violations": [...],
                    "warnings": [...], "checked_tasks": int, "total_tasks": int,
                    "truncated": bool}`
          - 兜底: `{"available": False, "error": repr(exc)}`

    Note:
        **永不抛异常**。这是本模块最硬的约定：校验器坏了不能把主链拖下水。
    """
    try:
        return _validate(state, max_violations=max_violations)
    except Exception as exc:  # 边界统一捕获（校验器绝不阻断调用方）
        return {"available": False, "error": repr(exc)}


def check_file(
    path: str | Path | None = None, *, max_violations: int = 50
) -> dict[str, Any]:
    """校验磁盘上的 workflow_state.json（默认生产位置）。

    Args:
        path: 目标文件；None ⇒ 用 `DEFAULT_STATE_PATH`（可被测试 monkeypatch 重定向）。
        max_violations: 透传给 `validate_state`。

    Returns:
        同 `validate_state`，额外带 `path` 键；文件缺失/读取失败一律降级为
        `{"available": False, "error": ...}`，**不抛异常**。
    """
    try:
        target = Path(path) if path is not None else DEFAULT_STATE_PATH
    except Exception as exc:  # 边界统一捕获（路径对象构造失败也不得抛）
        return {"available": False, "error": repr(exc)}

    try:
        if not target.exists():
            return {"available": False, "error": f"state file missing: {target}"}
        raw = json.loads(target.read_text(encoding="utf-8"))
    except Exception as exc:  # 边界统一捕获（缺失/权限/坏 JSON）
        return {"available": False, "error": repr(exc)}

    report = validate_state(raw, max_violations=max_violations)
    report["path"] = str(target)
    return report


def summarize(report: dict[str, Any]) -> str:
    """一行摘要，便于塞进日志/快照。

    形如 `ok=True tasks=26 violations=0 warnings=1`；
    不可用时返回 `available=False error=...`。

    ⛔ 刻意**不**输出 `checked_tasks`：截断时它只是「跑过校验的项数」
    （例如 20 项只查了 4 项），混进摘要会被误读成「已检查全部 26 项」，
    从而掩盖「违约被丢弃」这个事实。故 `tasks=` 一律取 `total_tasks`，
    `truncated` 也单独以 ` truncated=True` 追加，不折进任何数字里。
    """
    if not isinstance(report, dict):
        return f"available=False error=report is not a dict: {type(report).__name__}"
    if not report.get("available", False):
        return f"available=False error={report.get('error')}"
    violations = report.get("violations") or []
    warnings = report.get("warnings") or []
    text = (
        f"ok={bool(report.get('ok'))} "
        f"tasks={report.get('total_tasks', 0)} "
        f"violations={len(violations)} "
        f"warnings={len(warnings)}"
    )
    if report.get("truncated"):
        text += " truncated=True"
    return text


def main(argv: list[str] | None = None) -> int:
    """CLI 入口：打印 JSON 报告。**恒返回 0**（非阻断工具）。"""
    del argv  # 当前无参数；保留签名以便后续扩展（如 --path）
    report = check_file()
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    try:
        main()
    finally:
        # ⛔ 非阻断工具：无论校验结果如何，退出码恒 0，绝不把红灯带给调用方。
        sys.exit(0)
