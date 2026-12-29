"""run_full_pipeline 三协作方拆分验收（2026-12-29）。

覆盖拆分后 ``src/app/pipeline_parts.py`` 的可观测契约（全部断言行为，不断言实现）：

  a. 重入/并发：同 pid 放行、他进程存活 pid 拒绝（返回 None，且不落任何状态）；
  b. 续跑：本周期已完成任务跳过、上轮失败任务重跑、data_fetch 始终重跑；
  c. 依赖门控：上游失败 ⇒ BLOCKED，下游不执行且连带 BLOCKED；
  d. 槽位互斥：槽位被他执行体占用 ⇒ 本任务不执行；等待期释放 ⇒ 等待后执行；
  e. 异常分类：Data/Model/Network/Config/未知 五类落同一状态键；
  f. happy path：严格按 ``MAIN_CHAIN_KEYS`` 顺序执行并落盘状态与台账。

全部用假时钟 / 临时锁目录 / 假任务 callable；不构造 AutoSchedulerV8、不写生产目录。
"""

from __future__ import annotations

import json
import threading
from datetime import datetime, timedelta, timezone

import pytest

from src.app._task_graph import MAIN_CHAIN_KEYS, build_dependencies
from src.app.pipeline_parts import (
    FilePidLockBackend,
    PipelineCoordinator,
    RunLock,
    StatusWriter,
    TaskRunner,
)
from src.app.scheduler.win_task import _task_slot_acquire, _task_slot_release, _task_slot_wait
from src.core.utils.errors import ConfigError, DataError, ModelError, NetworkError

TZ = timezone(timedelta(hours=8))


# ── 假件 ────────────────────────────────────────────────────────────
class FakeClock:
    """可注入时钟：默认恒定，``advance`` 推进（isostring 由 now_utc8 兼容时区）。"""

    def __init__(self):
        self.now = datetime(2026, 12, 29, 1, 0, 0, tzinfo=TZ)

    def __call__(self):
        return self.now

    def advance(self, seconds: float) -> datetime:
        self.now += timedelta(seconds=seconds)
        return self.now


class FakeOrchestrator:
    """只提供 run_full_pipeline 依赖的两个方法。"""

    def __init__(self, completed=()):
        self.completed = set(completed)
        self.finalized = []

    def get_task_status(self, name):
        return "completed" if name in self.completed else "pending"

    def finalize_cycle(self, results):
        self.finalized.append(dict(results))


class FakeScheduler:
    """调度器替身：仅暴露协调器/协作方真正触碰的属性。"""

    def __init__(self, tasks, *, workflow_enabled=False, completed=(), config=None):
        self.custom_tasks = list(tasks)
        self.current_status = {}
        self.workflow_enabled = workflow_enabled
        self.orchestrator = FakeOrchestrator(completed) if workflow_enabled else None
        self.config = dict(config or {"run_budget_sec": 7200})
        self.alerts = []
        self.cleared = 0

    def send_alert(self, task_name, error_msg, level="ERROR"):
        self.alerts.append((task_name, error_msg, level))

    def _clear_stale_verification_files(self):
        self.cleared += 1


@pytest.fixture(autouse=True)
def _neutralize_side_effects(monkeypatch):
    """告警中心 / loky 进程池不落生产文件、不真起子进程。"""

    import src.core.monitoring.alert_center as alert_center

    monkeypatch.setattr(alert_center, "resolve_alert", lambda *a, **k: None, raising=False)
    monkeypatch.setattr(alert_center, "raise_alert", lambda *a, **k: None, raising=False)
    try:
        import joblib.externals.loky as loky
    except Exception:  # pragma: no cover - joblib 为必装依赖，此处仅防御
        return

    class _Executor:
        def shutdown(self, wait=False):
            return None

    monkeypatch.setattr(loky, "get_reusable_executor", lambda *a, **k: _Executor())


def _build(
    tmp_path,
    tasks,
    clock,
    *,
    deps=None,
    behaviors=None,
    workflow_enabled=False,
    completed=(),
    lock=None,
    slot_wait=None,
    slot_release=None,
    slot_timeout_sec=21600,
    slot_poll_sec=10.0,
):
    """组装一个可观测的协调器：假任务 callable + 临时状态文件 + 临时台账目录。"""

    calls: list[str] = []
    behaviors = behaviors or {}
    funcs = {}

    for name in tasks:
        def _make(task_name=name):
            def _run():
                calls.append(task_name)
                behavior = behaviors.get(task_name)
                return True if behavior is None else behavior()

            return _run

        funcs[name] = _make()

    sched = FakeScheduler(
        tasks, workflow_enabled=workflow_enabled, completed=completed
    )
    status_path = tmp_path / "scheduler_v8_status.json"

    def _save():
        status_path.write_text(
            json.dumps(sched.current_status, ensure_ascii=False), encoding="utf-8"
        )

    writer = StatusWriter(
        sched.current_status, _save, clock=clock, logs_dir=tmp_path, env={}
    )
    runner = TaskRunner(
        resolve_handler=lambda name: funcs.get(name),
        executor=lambda func, _name: func(),
        is_completed=(
            (lambda t: t in sched.orchestrator.completed) if workflow_enabled else None
        ),
        dependencies=deps or {},
        slot_wait=slot_wait or (lambda _t, **_kw: True),
        slot_release=slot_release or (lambda _t: None),
        func_overrides={
            k: funcs[k] for k in ("data_fetch", "evaluation", "send_report") if k in funcs
        },
        gc_collect=None,
        slot_timeout_sec=slot_timeout_sec,
        slot_poll_sec=slot_poll_sec,
    )
    lock = lock or RunLock(
        backend=FilePidLockBackend(tmp_path, clock=clock, pid=4242, alive=lambda _p: False)
    )
    coord = PipelineCoordinator(
        sched,
        run_lock=lock,
        task_runner=runner,
        status_writer=writer,
        clock=clock,
    )
    return coord, sched, calls, status_path


def _status(status_path) -> dict:
    return json.loads(status_path.read_text(encoding="utf-8"))


# ── (a) 重入 / 并发 ─────────────────────────────────────────────────
def test_concurrent_foreign_pid_is_refused_without_side_effects(tmp_path):
    """他进程持有运行锁 ⇒ 本次流水线中止：不执行任务、不落状态。"""

    clock = FakeClock()
    (tmp_path / ".scheduler_run_lock").write_text(
        json.dumps({"pid": 7777, "started_at": clock().isoformat()}), encoding="utf-8"
    )
    lock = RunLock(
        backend=FilePidLockBackend(
            tmp_path, clock=clock, pid=4242, alive=lambda p: p == 7777
        )
    )
    coord, sched, calls, status_path = _build(
        tmp_path, ["data_fetch", "evaluation"], clock, lock=lock
    )

    assert coord.run() is None
    assert calls == []
    assert status_path.exists() is False
    assert sched.alerts == []


def test_same_pid_reentrant_is_allowed(tmp_path):
    """同 pid 重入（主链内部触发的单任务模式）⇒ 放行并正常执行。"""

    clock = FakeClock()
    (tmp_path / ".scheduler_run_lock").write_text(
        json.dumps({"pid": 7777, "started_at": clock().isoformat()}), encoding="utf-8"
    )
    lock = RunLock(
        backend=FilePidLockBackend(
            tmp_path, clock=clock, pid=7777, alive=lambda p: p == 7777
        )
    )
    coord, _sched, calls, status_path = _build(
        tmp_path, ["data_fetch", "evaluation"], clock, lock=lock
    )

    assert coord.run() is True
    assert calls == ["data_fetch", "evaluation"]
    assert _status(status_path)["last_run_success"] is True


# ── (b) 续跑状态机 ──────────────────────────────────────────────────
def test_resume_skips_completed_but_reruns_failed(tmp_path):
    """已完成 ⇒ SKIPPED；上轮失败（状态非 completed）⇒ 重跑；未完成 ⇒ 照常执行。"""

    clock = FakeClock()
    tasks = ["data_fetch", "evaluation", "training", "send_report"]
    coord, sched, calls, status_path = _build(
        tmp_path,
        tasks,
        clock,
        workflow_enabled=True,
        completed={"evaluation"},  # 上轮已完成
        # training 上轮失败 ⇒ orchestrator 无 completed 记录 ⇒ 必须重跑
    )

    assert coord.run() is True
    assert calls == ["data_fetch", "training", "send_report"]
    assert coord.writer.results["evaluation"] == {
        "status": "SKIPPED",
        "reason": "already_completed_in_current_cycle",
    }
    assert coord.writer.results["training"] == {"status": "SUCCESS"}
    written = _status(status_path)
    assert written["last_run_total"] == 4
    # 续跑不清理佐证文件
    assert sched.cleared == 0


def test_resume_data_fetch_completed_is_skipped_by_mutex_recheck(tmp_path):
    """行为冻结：pre-gate 对 data_fetch 豁免，但槽位后的复查不豁免 ⇒ 仍记 SKIPPED。

    这是拆分前既有语义（源码注释「data_fetch 始终重跑」与实现不符的已知偏差），
    本次只做等价搬运，不修语义；此处锁定该行为，避免后续被"顺手修正"成漂移。
    """

    clock = FakeClock()
    coord, _sched, calls, _status_path = _build(
        tmp_path,
        ["data_fetch", "evaluation"],
        clock,
        workflow_enabled=True,
        completed={"data_fetch"},
    )

    assert coord.run() is True
    assert calls == ["evaluation"]
    assert coord.writer.results["data_fetch"] == {
        "status": "SKIPPED",
        "reason": "completed_by_other_executor",
    }


def test_resume_skips_are_persisted_with_reason(tmp_path):
    """SKIPPED 的 reason 必须进结构化汇总与状态文件（可观测性契约）。"""

    clock = FakeClock()
    coord, _sched, _calls, status_path = _build(
        tmp_path,
        ["data_fetch", "evaluation", "training"],
        clock,
        workflow_enabled=True,
        completed={"evaluation"},
    )
    coord.run()

    written = _status(status_path)
    assert written["last_run_success"] is True
    assert written["last_run_success_count"] == 3  # 良性 SKIPPED 计入分子
    assert written["last_failed_tasks"] == []


# ── (c) 依赖门控 / BLOCKED ──────────────────────────────────────────
def test_failed_dependency_blocks_downstream(tmp_path):
    """data_fetch 失败 ⇒ evaluation BLOCKED、optimization 连带 BLOCKED 且不执行。"""

    clock = FakeClock()
    tasks = ["data_fetch", "evaluation", "optimization"]
    deps = build_dependencies(tasks)
    coord, sched, calls, status_path = _build(
        tmp_path,
        tasks,
        clock,
        deps=deps,
        behaviors={"data_fetch": lambda: False},
    )

    assert coord.run() is False
    assert calls == ["data_fetch"]  # 下游一次都没跑
    written = _status(status_path)
    assert written["last_blocked_tasks"] == ["evaluation", "optimization"]
    assert written["last_failed_tasks"] == ["data_fetch", "evaluation", "optimization"]
    assert written["last_run_success"] is False
    # 阻断必须独立告警（不得静默漏交付）
    assert sched.alerts and sched.alerts[0][0] == "依赖门控"
    assert "evaluation" in sched.alerts[0][1]


def test_blocked_result_carries_blocked_by(tmp_path):
    """BLOCKED 结果键：status=BLOCKED + blocked_by 列表，且不伪装成 SKIPPED。"""

    clock = FakeClock()
    tasks = ["data_fetch", "evaluation"]
    deps = build_dependencies(tasks)
    coord, _sched, _calls, _status_path = _build(
        tmp_path, tasks, clock, deps=deps, behaviors={"data_fetch": lambda: False}
    )
    coord.run()

    assert coord.writer.results["evaluation"] == {
        "status": "BLOCKED",
        "blocked_by": ["data_fetch"],
    }


# ── (d) 槽位互斥 ────────────────────────────────────────────────────
def test_occupied_slot_prevents_overlap(tmp_path):
    """槽位被他执行体占用 ⇒ 本任务不执行，记 SKIPPED:task_slot_timeout。"""

    clock = FakeClock()
    tasks = ["data_fetch", "training"]
    deps = build_dependencies(tasks)
    assert _task_slot_acquire("training") is True
    try:
        coord, _sched, calls, status_path = _build(
            tmp_path,
            tasks,
            clock,
            deps=deps,
            slot_wait=_task_slot_wait,
            slot_release=_task_slot_release,
            slot_timeout_sec=0.05,
            slot_poll_sec=0.01,
        )
        assert coord.run() is True  # 止血口径：超时仍计入成功数
        assert calls == ["data_fetch"]  # training 绝不并发重跑
        assert coord.writer.results["training"] == {
            "status": "SKIPPED",
            "reason": "task_slot_timeout",
        }
        written = _status(status_path)
        assert written["last_timeout_tasks"] == ["training"]
    finally:
        _task_slot_release("training")


def test_slot_freed_during_wait_runs_after_holder_exits(tmp_path):
    """另一执行体在等待期内释放槽位 ⇒ 主链等其退出后才执行（无重叠）。"""

    clock = FakeClock()
    overlap = {"holder_active": False}
    assert _task_slot_acquire("training") is True
    overlap["holder_active"] = True

    def _release_later():
        overlap["holder_active"] = False
        _task_slot_release("training")

    timer = threading.Timer(0.1, _release_later)
    timer.start()
    try:
        coord, _sched, calls, _status_path = _build(
            tmp_path,
            ["data_fetch", "training"],
            clock,
            deps=build_dependencies(["data_fetch", "training"]),
            behaviors={"training": lambda: not overlap["holder_active"]},
            slot_wait=_task_slot_wait,
            slot_release=_task_slot_release,
            slot_timeout_sec=10.0,
            slot_poll_sec=0.01,
        )
        coord.run()
    finally:
        timer.cancel()
        _task_slot_release("training")

    assert calls == ["data_fetch", "training"]
    assert coord.writer.results["training"] == {"status": "SUCCESS"}


# ── (e) 异常分类 / 状态键 ───────────────────────────────────────────
@pytest.mark.parametrize(
    ("exc", "expected_status", "expected_error_type"),
    [
        (DataError("数据缺失"), "FAILED", "DataError"),
        (ModelError("模型未就绪"), "FAILED", "ModelError"),
        (NetworkError("拉取超时"), "FAILED", "NetworkError"),
        (ConfigError("配置缺键"), "SUCCESS_WITH_WARNING", "ConfigWarning"),
        (RuntimeError("未知炸裂"), "FAILED", "Unknown"),
    ],
)
def test_exception_inside_task_is_classified_and_persisted(
    tmp_path, exc, expected_status, expected_error_type
):
    """任务内异常按类型分类，状态键（status/error_type/detail）与拆分前一致。"""

    clock = FakeClock()

    def _boom():
        raise exc

    coord, _sched, calls, status_path = _build(
        tmp_path, ["evaluation"], clock, behaviors={"evaluation": _boom}
    )

    assert coord.run() is (expected_status == "SUCCESS_WITH_WARNING")
    assert calls == ["evaluation"]
    result = coord.writer.results["evaluation"]
    assert result["status"] == expected_status
    assert result["error_type"] == expected_error_type
    assert result["detail"]  # 细节必须留痕
    written = _status(status_path)
    assert written["last_run_total"] == 1
    if expected_status == "FAILED":
        assert written["last_failed_tasks"] == ["evaluation"]
        assert written["last_run_success"] is False
        assert "last_successful_run" not in written
    else:
        assert written["last_failed_tasks"] == []
        assert written["last_run_success"] is True


# ── (f) happy path / 顺序 / 台账 ────────────────────────────────────
def test_happy_path_runs_main_chain_in_canonical_order(tmp_path):
    """主链 16 步严格按 MAIN_CHAIN_KEYS 顺序执行，状态与台账全部落盘。"""

    clock = FakeClock()
    tasks = list(MAIN_CHAIN_KEYS)
    coord, sched, calls, status_path = _build(
        tmp_path, tasks, clock, deps=build_dependencies(tasks)
    )

    assert coord.run() is True
    assert calls == list(MAIN_CHAIN_KEYS)  # 顺序零漂移
    assert sched.cleared == 1  # 新周期清理上轮佐证文件

    written = _status(status_path)
    assert written["task_chain"] == list(MAIN_CHAIN_KEYS)
    assert written["last_run_success"] is True
    assert written["last_run_success_count"] == len(MAIN_CHAIN_KEYS)
    assert written["last_run_total"] == len(MAIN_CHAIN_KEYS)
    assert written["last_failed_tasks"] == []
    assert written["last_blocked_tasks"] == []
    assert written["last_timeout_tasks"] == []
    assert written["last_successful_run"] == written["last_run_at"]

    # 逐任务耗时台账（logs/cycle_timing.json 等价物，落在注入目录）
    timing = json.loads((tmp_path / "cycle_timing.json").read_text(encoding="utf-8"))
    assert timing["cycle"] == "2026-12-29"
    assert list(timing["tasks"]) == list(MAIN_CHAIN_KEYS)
    assert timing["total_sec"] == 0.0

    # 全部成功 ⇒ 每个任务都恢复同名告警（闭环）
    assert {r["status"] for r in coord.writer.results.values()} == {"SUCCESS"}


def test_timeout_can_block_success_only_when_switch_enabled(tmp_path, monkeypatch):
    """PL5_TASK_TIMEOUT_BLOCKS_SUCCESS=1 时槽位超时不计入成功分子（默认 0 不变）。"""

    clock = FakeClock()
    status = {}
    writer = StatusWriter(status, lambda: None, clock=clock, logs_dir=tmp_path, env={
        "PL5_TASK_TIMEOUT_BLOCKS_SUCCESS": "1",
    })
    writer.results["training"] = {"status": "SKIPPED", "reason": "task_slot_timeout"}
    summary = writer.finalize_cycle()
    assert summary.success_count == 0
    assert summary.all_success is False
    assert status["last_run_success"] is False
    assert status["last_timeout_tasks"] == ["training"]


# ── 默认接线：真实 AutoSchedulerV8 的薄壳仍走通全链 ──────────────────
def test_run_full_pipeline_thin_shell_wires_defaults(tmp_path, monkeypatch):
    """``AutoSchedulerV8.run_full_pipeline`` 退化为薄壳后，默认三协作方接线不变。

    ``__new__`` 跳过重型 ``__init__``；状态/台账/告警/锁全部替换为可观测桩，
    不读写任何生产文件。
    """

    from src.app import pipeline_parts as pp
    from src.app import auto_scheduler_v8 as sched_mod

    monkeypatch.setattr(pp, "LOGS_DIR", tmp_path)
    ran: list[str] = []
    sched = object.__new__(sched_mod.AutoSchedulerV8)
    sched.custom_tasks = ["data_fetch", "evaluation", "send_report"]
    sched.task_fetch_data = lambda: ran.append("data_fetch") or True
    sched.task_evaluate = lambda: ran.append("evaluation") or True
    sched.task_send_report = lambda: ran.append("send_report") or True
    sched.task_feedback_learning = lambda: None
    sched.task_map = {
        "data_fetch": ("数据获取", sched.task_fetch_data),
        "evaluation": ("评估分析", sched.task_evaluate),
        "send_report": ("发送报告", sched.task_send_report),
    }
    sched.task_dependencies = {}
    sched.current_status = {}
    sched.saves: list[dict] = []
    sched.save_current_status = lambda: sched.saves.append(dict(sched.current_status))
    sched.workflow_enabled = False
    sched.orchestrator = None
    sched.config = {"run_budget_sec": 7200}
    sched.alerts = []
    sched.send_alert = lambda *a, **k: sched.alerts.append(a)
    sched._clear_stale_verification_files = lambda: sched.alerts.append("cleared")
    sched._acquire_run_lock = lambda: True
    sched._release_run_lock = lambda: None
    sched.execute_with_retry = lambda fn, _name: fn()

    assert sched.run_full_pipeline() is True
    assert ran == ["data_fetch", "evaluation", "send_report"]
    # 状态经 scheduler.save_current_status 落盘（键名与拆分前一致）
    assert sched.current_status["task_chain"] == sched.custom_tasks
    assert sched.current_status["last_run_success"] is True
    assert sched.current_status["last_run_total"] == 3
    assert len(sched.saves) >= 2  # begin_cycle + finalize_cycle
    # 台账文件落在注入目录（生产为 logs/cycle_timing.json）
    assert (tmp_path / "cycle_timing.json").exists()


# ── O-20 口径等价锁：scheduler 真源 vs StatusWriter 内置实现 ─────────
@pytest.mark.parametrize(
    "results",
    [
        {},
        {"data_fetch": {"status": "SUCCESS"}},
        {"data_fetch": {"status": "SUCCESS"}, "training": {"status": "FAILED"}},
        {
            "data_fetch": {"status": "SUCCESS"},
            "evaluation": {"status": "SKIPPED", "reason": "already_completed_in_current_cycle"},
        },
        {
            "training": {"status": "SKIPPED", "reason": "task_slot_timeout"},
            "evaluation": {"status": "BLOCKED"},
        },
        {"send_report": {"status": "SUCCESS_WITH_WARNING"}},
    ],
)
def test_cycle_count_equivalent_between_scheduler_and_writer(tmp_path, results):
    """生产注入的 ``AutoSchedulerV8._count_cycle_success`` 与内置口径必须逐案一致。"""

    from src.app import auto_scheduler_v8 as sched_mod

    sched = object.__new__(sched_mod.AutoSchedulerV8)
    writer = StatusWriter({}, lambda: None, clock=FakeClock(), logs_dir=tmp_path, env={})

    assert sched._count_cycle_success(results) == (
        sum(1 for r in results.values() if writer.counted_as_done(r)),
        len(results),
    )
