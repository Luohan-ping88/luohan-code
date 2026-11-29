"""A9 契约锁：workflow_state.json 最小产出契约 + 非阻断校验器。

为什么要有这份测试
------------------
`logs/workflow_state.json` 是「状态叙事唯一真源」，却被三处下游各自猜字段：
`cycle_invariants.py:49`、`health_aggregator.py:118`、`monitor/pl5_proc_utils.py`。
猜错的代价已经付过一次：O-111② 的「按 status 分类 pending/in_progress」在生产上
**一次都没命中过**。本测试把契约钉死，任何一方改字段或改口径即红。

两个最容易踩的坑（本测试专门覆盖）
--------------------------------
① **`tasks` 是 dict 不是 list**（生产 `len=26`，键为任务名）。任何按 list 写的
   校验会全盘误判；list 只作旧备份兼容，遇到只记 warning、不判违约。
② **`cycle_date` 是「锚点日」**：生产实测 start=2026-10-27T23:35:59+08:00、
   end=2026-10-28T01:47:18+08:00、cycle_date=2026-10-27 ⇒ 跨午夜是刻意语义，
   只能记 warning。

测试纪律：**只测纯函数，绝不写生产文件**。涉及 `build_health_snapshot` 的两条
按 `tests/unit/test_o111_health_self_reference.py` 的做法把 LOGS/MODELS/
STATE_PATH 全部重定向到 tmp_path。
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from src.core.monitoring import health_aggregator as ha
from src.core.monitoring import state_contract as sc

_TZ = timezone(timedelta(hours=8))

# 生产实测原值（2026-10-27 周期）
_START = "2026-10-27T23:35:59.838324+08:00"
_END = "2026-10-28T01:47:18.610434+08:00"
_CYCLE = "2026-10-27"


def _task(
    status: str = "completed",
    start: str | None = _START,
    end: str | None = _END,
) -> dict:
    return {"status": status, "start_time": start, "end_time": end}


def _state(**overrides) -> dict:
    """合规快照（形状照抄生产实况：tasks 是 dict，26 个任务名做键）。"""
    base = {
        "workflow_status": "completed",
        "tasks": {
            "data_fetch": _task(),
            "evaluation": _task(),
            "observability_center_sweep": _task(),
        },
        "start_time": _START,
        "end_time": _END,
        "cycle_date": _CYCLE,
        "updated_at": _END,
    }
    base.update(overrides)
    return base


def _codes(items) -> list[str]:
    return [item["code"] for item in items]


# ═══════════════════════════════════════════════════════════════
# 1. 合规快照
# ═══════════════════════════════════════════════════════════════
def test_compliant_state_has_no_violations():
    report = sc.validate_state(_state())
    assert report["available"] is True
    assert report["ok"] is True
    assert report["violations"] == []
    assert report["warnings"] == []
    assert report["truncated"] is False
    assert sc.summarize(report) == "ok=True tasks=3 violations=0 warnings=0"


# ═══════════════════════════════════════════════════════════════
# 2. 六个必需顶层键，缺任一即 MISSING_TOP_KEY（参数化）
# ═══════════════════════════════════════════════════════════════
@pytest.mark.parametrize("key", list(sc.REQUIRED_TOP_KEYS))
def test_missing_required_top_key(key):
    state = _state()
    state.pop(key)
    report = sc.validate_state(state)
    assert report["ok"] is False
    assert _codes(report["violations"]).count("MISSING_TOP_KEY") == 1
    hit = [v for v in report["violations"] if v["code"] == "MISSING_TOP_KEY"][0]
    assert hit["path"] == f"$.{key}"


# ═══════════════════════════════════════════════════════════════
# 3. tasks 为 dict（主路径）
# ═══════════════════════════════════════════════════════════════
def test_tasks_dict_is_main_path():
    state = _state()
    state["tasks"] = {f"t{i}": _task() for i in range(26)}
    report = sc.validate_state(state)
    assert report["ok"] is True
    assert report["checked_tasks"] == 26
    assert report["total_tasks"] == 26
    assert _codes(report["warnings"]) == []


# ═══════════════════════════════════════════════════════════════
# 4. tasks 为 list：不崩、不判违约、只记 TASKS_IS_LIST warning
# ═══════════════════════════════════════════════════════════════
def test_tasks_as_list_is_warning_not_violation():
    state = _state()
    state["tasks"] = [_task(), _task()]
    report = sc.validate_state(state)
    assert report["available"] is True
    assert report["ok"] is True, report["violations"]
    assert _codes(report["warnings"]) == ["TASKS_IS_LIST"]
    # 兼容路径仍逐项校验
    assert report["checked_tasks"] == 2
    assert report["total_tasks"] == 2


# ═══════════════════════════════════════════════════════════════
# 5. tasks 为 str ⇒ TASKS_NOT_DICT
# ═══════════════════════════════════════════════════════════════
def test_tasks_as_string_is_violation():
    report = sc.validate_state(_state(tasks="x"))
    assert report["ok"] is False
    assert _codes(report["violations"]) == ["TASKS_NOT_DICT"]
    assert report["checked_tasks"] == 0


# ═══════════════════════════════════════════════════════════════
# 6. 任务 status 大小写错
# ═══════════════════════════════════════════════════════════════
def test_task_status_case_mismatch():
    report = sc.validate_state(_state(tasks={"data_fetch": _task(status="Completed")}))
    assert report["ok"] is False
    assert _codes(report["violations"]) == ["UNKNOWN_TASK_STATUS"]
    assert report["violations"][0]["path"] == "$.tasks['data_fetch'].status"


# ═══════════════════════════════════════════════════════════════
# 7. 任务缺 start_time
# ═══════════════════════════════════════════════════════════════
def test_task_missing_start_time():
    task = _task()
    task.pop("start_time")
    report = sc.validate_state(_state(tasks={"data_fetch": task}))
    assert report["ok"] is False
    assert _codes(report["violations"]) == ["MISSING_TASK_KEY"]
    assert report["violations"][0]["path"] == "$.tasks['data_fetch'].start_time"


# ═══════════════════════════════════════════════════════════════
# 8. workflow_status 大小写错
# ═══════════════════════════════════════════════════════════════
def test_workflow_status_case_mismatch():
    report = sc.validate_state(_state(workflow_status="Completed"))
    assert report["ok"] is False
    assert _codes(report["violations"]) == ["UNKNOWN_WORKFLOW_STATUS"]


# ═══════════════════════════════════════════════════════════════
# 9. start_time 不可解析
# ═══════════════════════════════════════════════════════════════
def test_unparseable_start_time():
    report = sc.validate_state(_state(start_time="not-a-date"))
    assert report["ok"] is False
    assert _codes(report["violations"]) == ["BAD_TIMESTAMP"]
    assert report["violations"][0]["path"] == "$.start_time"


# ═══════════════════════════════════════════════════════════════
# 10. end_time=None + running ⇒ 合法（周期进行中就该是 None）
# ═══════════════════════════════════════════════════════════════
def test_running_without_end_time_is_legal():
    report = sc.validate_state(_state(workflow_status="running", end_time=None))
    assert report["ok"] is True, report["violations"]
    assert report["violations"] == []


# ═══════════════════════════════════════════════════════════════
# 11. end_time=None + completed ⇒ BAD_TIMESTAMP
# ═══════════════════════════════════════════════════════════════
def test_terminal_without_end_time_is_violation():
    report = sc.validate_state(_state(workflow_status="completed", end_time=None))
    assert report["ok"] is False
    assert _codes(report["violations"]) == ["BAD_TIMESTAMP"]
    assert report["violations"][0]["path"] == "$.end_time"


# ═══════════════════════════════════════════════════════════════
# 12. 非 dict 输入绝不抛异常
# ═══════════════════════════════════════════════════════════════
@pytest.mark.parametrize("bad", [None, [], 42, "x", ()])
def test_non_dict_state_never_raises(bad):
    report = sc.validate_state(bad)
    assert report["available"] is True
    assert report["ok"] is False
    assert _codes(report["violations"]) == ["BAD_TOP_TYPE"]
    assert report["violations"][0]["path"] == "$"


# ═══════════════════════════════════════════════════════════════
# 13. max_violations 截断
# ═══════════════════════════════════════════════════════════════
def test_max_violations_truncates():
    # 20 个任务全部 status 非法 ⇒ 20 条违约，限 3 条
    tasks = {f"t{i}": _task(status="nope") for i in range(20)}
    report = sc.validate_state(_state(tasks=tasks), max_violations=3)
    assert len(report["violations"]) == 3
    assert report["truncated"] is True
    assert report["ok"] is False
    assert report["total_tasks"] == 20
    # 语义说明：第 4 个任务**被检查过**（checked 计到 4），但它的违约因超限未登记。
    # 即 checked_tasks 是「真正跑过校验的项数」，不是「已登记违约的项数」。
    assert report["checked_tasks"] == 4


# ═══════════════════════════════════════════════════════════════
# 14. 口径对账（防漂移，最重要的一例）
# ═══════════════════════════════════════════════════════════════
def test_status_enums_match_orchestrator():
    """契约常量必须与写者的枚举逐值相等。

    【A9 2026-10-28】orchestrator 若新增/改名枚举值（例如加 `skipped`、
    把 `paused` 改成 `halted`），本断言立即变红 —— 这是**故意的**：
    必须回来同步 `state_contract.py` 的契约常量，否则下游会拿旧口径读新状态，
    重演「按 status 分类是假判据」。
    """
    # 延迟 import：本模块顶层刻意不碰主链重模块，测试才允许付出这个代价。
    from src.core.workflow.orchestrator import TaskStatus, WorkflowStatus

    assert sc.TASK_STATUSES == {t.value for t in TaskStatus}
    assert sc.WORKFLOW_STATUSES == {w.value for w in WorkflowStatus}
    # 防复制粘贴：两组枚举必须互不相等，否则说明某一侧写错了或复制错了。
    assert sc.TASK_STATUSES != sc.WORKFLOW_STATUSES


# ═══════════════════════════════════════════════════════════════
# 15. 自指防线：校验器炸了，快照 overall 不受影响
# ═══════════════════════════════════════════════════════════════
def _iso(dt: datetime) -> str:
    return dt.astimezone(_TZ).isoformat()


def _write(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


@pytest.fixture()
def env(tmp_path, monkeypatch):
    """把快照的输入全部重定向到 tmp，绝不读写生产状态。"""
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
            "last_run_total": 3,
            "last_run_success_count": 3,
        },
    )
    _write(logs / "data_quality.json", {"severity": "ok", "generated_at": _iso(now)})
    _write(logs / "restart_cap.json", {"restart_day": now.date().isoformat(), "count": 0})
    _write(models / "observability_center_state.json", {"built_at": _iso(now)})
    _write(models / "alert_state.json", {"alerts": {}})
    _write(
        logs / "workflow_state.json",
        {
            "workflow_status": "completed",
            "current_task": None,
            "start_time": _iso(now - timedelta(hours=6)),
            "end_time": _iso(now - timedelta(hours=1)),
            "updated_at": _iso(now - timedelta(minutes=30)),
            "cycle_date": now.date().isoformat(),
            "tasks": {"a": _task()},
        },
    )
    return {"logs": logs, "models": models, "now": now}


def test_contract_block_failure_never_affects_overall(env, monkeypatch):
    """校验器自身抛异常时：登记降级为 available=False，overall 一动不动。"""

    def _boom(*args, **kwargs):
        raise RuntimeError("contract exploded")

    monkeypatch.setattr(sc, "validate_state", _boom)
    snap = ha.build_health_snapshot()
    block = snap["state_contract"]
    assert block["available"] is False
    assert "contract exploded" in block["error"]
    assert snap["overall"] == "healthy", snap["degraded_reasons"]
    assert snap["degraded_reasons"] == []


def test_contract_block_is_registered_and_advisory(env):
    """正常路径：块被注册进快照，且**不参与** degraded_reasons 计算。"""
    snap = ha.build_health_snapshot()
    block = snap["state_contract"]
    assert block["available"] is True
    assert block["ok"] is True
    assert block["checked_tasks"] == 1
    assert block["violation_count"] == 0
    assert snap["overall"] == "healthy"

    # 反证：把 tmp 状态文件改成违约形状，overall 仍然必须是 healthy。
    # 注意：故意**不**用 `tasks="x"` —— `tasks` 不是 dict 时健康快照自身会在
    # `_tasks.items()` 处崩溃（既有实现的前置条件，不属本契约范围；见交付报告）。
    # 这里只造「契约违约但快照仍可构建」的形状：状态枚举大小写错 + 时间戳坏 + 任务状态错。
    broken = {
        "workflow_status": "Completed",  # 枚举大小写错
        "tasks": {"a": {"status": "Completed"}},  # 任务状态大小写错
        "start_time": "nope",  # 时间戳不可解析
        "end_time": None,  # 非终态（"Completed" 不在终态集）⇒ 这个不违约
        "cycle_date": "2026-10-27",
        "updated_at": "2026-10-28T01:47:18+08:00",
    }
    _write(env["logs"] / "workflow_state.json", broken)
    snap2 = ha.build_health_snapshot()
    assert snap2["state_contract"]["ok"] is False
    assert snap2["state_contract"]["violation_count"] >= 3
    # violations 最多 5 条，不得撑爆快照
    assert len(snap2["state_contract"]["violations"]) <= 5
    assert snap2["overall"] == "healthy", snap2["degraded_reasons"]
    assert snap2["degraded_reasons"] == []


# ═══════════════════════════════════════════════════════════════
# 16. 锚点日语义：cycle_date 与 start_time 不同日期 ⇒ 只警告
# ═══════════════════════════════════════════════════════════════
def test_cycle_date_crosses_midnight_is_warning_only():
    report = sc.validate_state(_state(cycle_date="2026-10-28"))
    assert report["ok"] is True, report["violations"]
    assert report["violations"] == []
    assert _codes(report["warnings"]) == ["CYCLE_DATE_CROSSES_MIDNIGHT"]
    assert "锚点日" in report["warnings"][0]["detail"]
    # 摘要里 warnings 计数为 1，violations 仍为 0
    assert sc.summarize(report) == "ok=True tasks=3 violations=0 warnings=1"


# ═══════════════════════════════════════════════════════════════
# 附加：check_file / summarize 的降级路径（纯 tmp，不碰生产）
# ═══════════════════════════════════════════════════════════════
def test_check_file_missing(tmp_path):
    report = sc.check_file(tmp_path / "nope.json")
    assert report["available"] is False
    assert "state file missing" in report["error"]
    assert sc.summarize(report).startswith("available=False")


def test_check_file_reads_valid_json(tmp_path):
    target = tmp_path / "workflow_state.json"
    _write(target, _state())
    report = sc.check_file(target)
    assert report["available"] is True
    assert report["ok"] is True
    assert report["path"] == str(target)


def test_check_file_bad_json_degrades(tmp_path):
    target = tmp_path / "workflow_state.json"
    target.write_text("{not json", encoding="utf-8")
    report = sc.check_file(target)
    assert report["available"] is False
    assert report["error"]


def test_summarize_handles_non_dict():
    assert sc.summarize("oops").startswith("available=False")


def test_summarize_uses_total_tasks_and_flags_truncation():
    """摘要里的 `tasks=` 必须是**总数**，截断单独出 —— 否则掩盖违约被丢弃。"""
    tasks = {f"t{i}": _task(status="nope") for i in range(20)}
    report = sc.validate_state(_state(tasks=tasks), max_violations=3)
    assert report["checked_tasks"] == 4
    assert report["total_tasks"] == 20
    text = sc.summarize(report)
    assert text == "ok=False tasks=20 violations=3 warnings=0 truncated=True", text
    assert "tasks=4" not in text


def test_code_domains_are_closed():
    """码域封闭：违约/警告码有明确定义，且两类不重叠。"""
    assert sc.VIOLATION_CODES.isdisjoint(sc.WARNING_CODES)
    assert {"TASKS_IS_LIST", "CYCLE_DATE_CROSSES_MIDNIGHT"} == set(sc.WARNING_CODES)


# ═══════════════════════════════════════════════════════════════
# 17. tasks 形状非法时的「crash 变降级」（A9 二次修正 · 2026-10-28）
#
# 既有缺陷：`health_aggregator.py` 原来 `_tasks = workflow.get("tasks") or {}`
# 之后直接 `.items()`。状态文件里 `tasks` 若是 str/list，快照当场 AttributeError
# ⇒ **整份 system_health.json 产不出来** ⇒ 本该登记这个形状违约的 state_contract
# 块也永远执行不到（校验器被它要检的对象杀死）。
# 修法：`_tasks` 降级为空表继续产快照，但只重绑定局部变量，原始 workflow dict
# 照旧传给校验块；同时**只追加一条** degraded reason 防假绿。
# ═══════════════════════════════════════════════════════════════
@pytest.mark.parametrize("bad_tasks", ["x", ["a", "b"], 42])
def test_snapshot_survives_invalid_tasks_shape(env, bad_tasks):
    """① 形状非法时 build_health_snapshot 不抛异常，快照仍完整产出。"""
    now = env["now"]
    _write(
        env["logs"] / "workflow_state.json",
        {
            "workflow_status": "completed",
            "current_task": None,
            "start_time": _iso(now - timedelta(hours=6)),
            "end_time": _iso(now - timedelta(hours=1)),
            "updated_at": _iso(now - timedelta(minutes=30)),
            "cycle_date": now.date().isoformat(),
            "tasks": bad_tasks,
        },
    )
    snap = ha.build_health_snapshot()  # 不得抛异常
    assert snap["overall"] in {"healthy", "degraded", "critical"}
    assert "pipeline" in snap["components"]
    # 快照确实落盘了（不是"产不出来"）
    assert (env["models"] / "system_health.json").exists()


def test_invalid_tasks_shape_is_registered_not_masked(env):
    """② 同一快照里校验块必须报 TASKS_NOT_DICT —— 校验器不能被降级动作打盲。"""
    now = env["now"]
    _write(
        env["logs"] / "workflow_state.json",
        {
            "workflow_status": "completed",
            "current_task": None,
            "start_time": _iso(now - timedelta(hours=6)),
            "end_time": _iso(now - timedelta(hours=1)),
            "updated_at": _iso(now - timedelta(minutes=30)),
            "cycle_date": now.date().isoformat(),
            "tasks": "x",
        },
    )
    snap = ha.build_health_snapshot()
    block = snap["state_contract"]
    assert block["available"] is True
    assert block["ok"] is False
    assert "TASKS_NOT_DICT" in [v["code"] for v in block["violations"]]
    assert block["violation_count"] >= 1


def test_invalid_tasks_shape_never_looks_healthy(env):
    """③ 防假绿：空表降级不得让 pipeline 看起来「一切正常」。"""
    now = env["now"]
    _write(
        env["logs"] / "workflow_state.json",
        {
            "workflow_status": "completed",
            "current_task": None,
            "start_time": _iso(now - timedelta(hours=6)),
            "end_time": _iso(now - timedelta(hours=1)),
            "updated_at": _iso(now - timedelta(minutes=30)),
            "cycle_date": now.date().isoformat(),
            "tasks": "x",
        },
    )
    snap = ha.build_health_snapshot()
    assert "workflow_tasks_shape_invalid" in snap["degraded_reasons"], snap["degraded_reasons"]
    assert snap["overall"] == "degraded"
