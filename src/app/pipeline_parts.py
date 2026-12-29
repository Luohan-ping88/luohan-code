"""run_full_pipeline 的三个协作方 + 薄协调器（2026-12-29 拆分）。

背景：``AutoSchedulerV8.run_full_pipeline`` 单函数约 467 行 / 52 分支，把三类互不
相干的职责揉在同一个 for 循环里：运行锁、单任务执行（依赖门控 / 续跑跳过 / 槽位
互斥 / 异常分类 / 耗时）、状态与台账落盘。任何一处调整都要在四百行里定位，回归面
不可控。

拆分口径（**行为零变更**，逐分支对齐原实现）：

- ``RunLock``：运行锁 acquire/release。重入（同 pid）放行、并发（活 pid）拒绝。
  存储路径与时钟均可注入。生产默认后端直接复用 ``AutoSchedulerV8`` 既有的加固
  实现（OS 锁 + pid 判活 + 老化抢占 + 连续失败降级放行），避免加固逻辑二次实现
  引入漂移；``FilePidLockBackend`` 是等价的可注入 pid 文件实现（测试/替换用）。
- ``TaskRunner``：执行单个任务——前序槽位释放 → 依赖门控(BLOCKED) → 续跑跳过
  (SKIPPED) → 处理器解析 → 槽位互斥等待 → 执行 → 异常分类 → 阻断集合记账 → GC。
- ``StatusWriter``：周期开始/结束的状态键落盘（键名、文件目标与拆分前一致）、
  逐任务结果容器、``cycle_timing.json`` 台账、汇总日志。
- ``PipelineCoordinator``：薄协调器，只负责顺序、耗时、预算告警、终态裁决。

所有协作方均可注入（clock / lock_dir / 任务 callable / save 回调），便于验收测试
用假时钟、假锁目录、假任务 callable 断言可观测行为。
"""

from __future__ import annotations

import gc
import json
import os
import tempfile
from collections.abc import Callable, Iterable, MutableMapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from src.core.config import LOGS_DIR
from src.core.utils.atomic_io import atomic_write_json
from src.core.utils.degrade import degrade
from src.core.utils.errors import (
    ConfigError,
    DataError,
    ModelError,
    NetworkError,
    PL5BaseError,
    StructuredLogger,
    structured_logger,
)
from src.core.utils.logger import get_logger
from src.core.utils.time_utils import now_utc8

# 模块默认 logger：名字必须与模块路径一致（O-37 零标签漂移）；生产路径由
# PipelineCoordinator(log=调度器模块 logger) 注入 ``PL5.scheduler``，渲染标签与拆分前一致。
logger = get_logger(__name__)


# ══════════════════════════════════════════════════════════════════════
# 1) 运行锁
# ══════════════════════════════════════════════════════════════════════
def _default_pid_alive(pid: int) -> bool:
    """os.kill(pid, 0) 探测进程存活；OSError 判死，其他异常保守判活。"""

    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False
    except (ValueError, OverflowError) as _e:
        # pid 越界/非法（非 OSError 路径）：无法判定，保守判活，避免误抢占他人锁
        logger.warning(f"[_pid_alive] 进程存活探测异常, 保守判活: {_e}")
        return True


class FilePidLockBackend:
    """pid 文件锁后端（目录 / 时钟 / 存活探测全部可注入）。

    语义与拆分前一致：
      - 锁归属本进程 → 重入放行（True），不重写锁文件；
      - 锁被存活的他进程持有 → 拒绝（False）；
      - pid 已死（陈旧锁）→ 抢占重写；
      - 内容不可解析：较新则保守拒绝、已老化则按残留清理后抢占。
    """

    def __init__(
        self,
        lock_dir,
        *,
        clock: Callable[[], Any] = now_utc8,
        pid: int | None = None,
        stale_hours: float = 12.0,
        alive: Callable[[int], bool] | None = None,
        name: str = ".scheduler_run_lock",
        log: Any = None,
    ):
        self.lock_dir = Path(lock_dir)
        self.clock = clock
        self.pid = os.getpid() if pid is None else int(pid)
        self.stale_hours = float(stale_hours)
        self._alive = alive or _default_pid_alive
        self.name = name
        self.log = log or logger

    @property
    def path(self) -> Path:
        return self.lock_dir / self.name

    def read(self) -> dict:
        """读取锁内容；不存在返回 {}，不可解析返回 {"__unparsable__": True}。"""

        try:
            if not self.path.exists():
                return {}
            return json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as _e:
            # OSError：读失败；ValueError（含 JSONDecodeError）：内容不可解析
            self.log.warning(f"[RUN-LOCK] 锁文件内容不可解析: {_e!r}")
            return {"__unparsable__": True}

    def _age_hours(self) -> float:
        data = self.read()
        started = data.get("started_at")
        if not started:
            return float("inf")
        try:
            from src.core.utils.time_utils import parse_iso_aware

            return (self.clock() - parse_iso_aware(started)).total_seconds() / 3600.0
        except (ValueError, TypeError):
            # 时间戳非法或类型不符 → 无法计算年龄，按「无年龄信息」处理
            return float("inf")

    def write(self) -> None:
        """原子写锁（临时文件 + os.replace），杜绝并发读到半截 JSON。"""

        payload = json.dumps(
            {"pid": self.pid, "started_at": self.clock().isoformat()},
            ensure_ascii=False,
        )
        self.lock_dir.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(
            dir=str(self.lock_dir), prefix=f"{self.name}.", suffix=".tmp"
        )
        replaced = False
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(payload)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, self.path)
            replaced = True
        finally:
            # 用 finally 保证「任何异常都清临时文件再抛出」，与拆分前语义一致，
            # 且不需要宽泛 except（宽泛捕获会吃掉异常类型，让上层无法分类）
            if not replaced:
                try:
                    os.unlink(tmp)
                except OSError as _e:
                    self.log.warning(f"[RUN-LOCK] 锁临时文件清理失败(已忽略): {_e}")

    def acquire(self) -> bool:
        data = self.read()
        pid = data.get("pid")
        if data.get("__unparsable__"):
            if self._age_hours() <= self.stale_hours:
                self.log.warning(
                    "[RUN-LOCK] 锁内容不可解析且较新，无法证明其非运行中实例持有 → "
                    "本次中止，不删锁（优先保互斥）"
                )
                return False
            self.log.warning("[RUN-LOCK] 锁内容不可解析但已老化 → 判定为残留并抢占")
        elif pid == self.pid:
            return True  # 同一进程重入（主链内部触发的单任务模式）
        elif pid and self._alive(int(pid)):
            self.log.warning(
                f"[RUN-LOCK] 已有调度实例运行中 (pid={pid})，本次执行中止以避免重叠"
            )
            return False
        self.write()
        return True

    def release(self) -> None:
        try:
            if not self.path.exists():
                return
            data = self.read()
            if not data.get("__unparsable__") and data.get("pid") != self.pid:
                return
            if data.get("__unparsable__") and self._age_hours() <= self.stale_hours:
                self.log.warning("[RUN-LOCK] 锁内容不可解析且较新，归属无法证明 → 本次不删锁")
                return
            self.path.unlink()
        except (OSError, ValueError) as _e:
            # 释放锁失败不应打断周期收口（OSError：删除失败；ValueError：内容异常）
            self.log.warning(f"[RUN-LOCK] 释放运行锁失败(已忽略): {_e}")


class RunLock:
    """运行锁协作方：``acquire() -> bool`` / ``release()``。

    两个来源：
      - 注入 ``backend``（如 ``FilePidLockBackend``，可指定锁目录与时钟）；
      - 注入 ``acquire``/``release`` 回调（``from_scheduler`` 走这条，复用既有加固实现）。
    """

    def __init__(
        self,
        *,
        backend=None,
        acquire: Callable[[], bool] | None = None,
        release: Callable[[], None] | None = None,
        lock_dir=None,
        clock: Callable[[], Any] = now_utc8,
        log: Any = None,
    ):
        self.backend = backend
        self._acquire = acquire
        self._release = release
        self.clock = clock
        self.log = log or logger
        if self.backend is None and self._acquire is None:
            self.backend = FilePidLockBackend(lock_dir or LOGS_DIR, clock=clock, log=self.log)
        self._held = False

    @classmethod
    def from_scheduler(
        cls, scheduler, *, clock: Callable[[], Any] = now_utc8, log: Any = None
    ) -> RunLock:
        """默认接线：复用调度器既有的加固实现（行为零变更）。"""

        acquire = getattr(scheduler, "_acquire_run_lock", None)
        release = getattr(scheduler, "_release_run_lock", None)
        if callable(acquire) and callable(release):
            return cls(acquire=acquire, release=release, clock=clock, log=log)
        return cls(lock_dir=LOGS_DIR, clock=clock, log=log)

    def acquire(self) -> bool:
        ok = bool(self.backend.acquire() if self.backend is not None else self._acquire())
        self._held = ok
        return ok

    def release(self) -> None:
        if self.backend is not None:
            self.backend.release()
        elif self._release is not None:
            self._release()
        self._held = False

    @property
    def held(self) -> bool:
        return self._held


# ══════════════════════════════════════════════════════════════════════
# 2) 单任务执行
# ══════════════════════════════════════════════════════════════════════
class TaskRunner:
    """单任务执行器：依赖门控 / 续跑跳过 / 槽位互斥 / 异常分类。

    ``run_one`` 的返回值为最终状态串（SUCCESS / SUCCESS_WITH_WARNING / FAILED /
    BLOCKED / SKIPPED），同时把结果写入可观测的 ``results`` 字典——键与拆分前完全
    一致（status / reason / error_type / detail / blocked_by）。
    """

    SLOT_TIMEOUT_SEC = 21600
    SLOT_POLL_SEC = 10.0

    def __init__(
        self,
        *,
        resolve_handler: Callable[[str], Any],
        executor: Callable[..., Any],
        is_completed: Callable[[str], bool] | None = None,
        dependencies: MutableMapping[str, Iterable[str]] | None = None,
        slot_wait: Callable[..., bool] | None = None,
        slot_release: Callable[[str], None] | None = None,
        func_overrides: MutableMapping[str, Any] | None = None,
        post_hooks: MutableMapping[str, Any] | None = None,
        success_predicates: MutableMapping[str, Callable[[Any], bool]] | None = None,
        gc_collect: Callable[[], Any] | None = None,
        slot_timeout_sec: float = SLOT_TIMEOUT_SEC,
        slot_poll_sec: float = SLOT_POLL_SEC,
        log: Any = None,
    ):
        self.resolve_handler = resolve_handler
        self.executor = executor
        self.is_completed = is_completed or (lambda _t: False)
        self.dependencies = dependencies or {}
        self.slot_wait = slot_wait or (lambda _t, **_kw: True)
        self.slot_release = slot_release or (lambda _t: None)
        self.func_overrides = func_overrides or {}
        self.post_hooks = post_hooks or {}
        self.success_predicates = success_predicates or {}
        self.gc_collect = gc_collect
        self.slot_timeout_sec = slot_timeout_sec
        self.slot_poll_sec = slot_poll_sec
        self.held_slot: str | None = None
        self.log = log or logger

    @classmethod
    def from_scheduler(
        cls, scheduler, *, clock: Callable[[], Any] = now_utc8, log: Any = None
    ) -> TaskRunner:
        """默认接线：复用调度器的处理器表 / 重试执行器 / 槽位互斥。"""

        from src.app.scheduler.helpers import _is_task_success
        from src.app.scheduler.win_task import _task_slot_release, _task_slot_wait

        return cls(
            resolve_handler=scheduler._get_task_handler,
            executor=scheduler.execute_with_retry,
            is_completed=_completed_probe(scheduler),
            dependencies=getattr(scheduler, "task_dependencies", {}) or {},
            slot_wait=_task_slot_wait,
            slot_release=_task_slot_release,
            func_overrides={
                "data_fetch": getattr(scheduler, "task_fetch_data", None),
                "evaluation": getattr(scheduler, "task_evaluate", None),
                "send_report": getattr(scheduler, "task_send_report", None),
            },
            post_hooks={"data_fetch": getattr(scheduler, "task_feedback_learning", None)},
            success_predicates={"evaluation": _is_task_success},
            gc_collect=gc.collect,
            log=log,
        )

    # ── 槽位生命周期（与拆分前一致：上一任务槽位在下一任务开始前释放）──
    def release_slot(self) -> None:
        if self.held_slot is not None:
            self.slot_release(self.held_slot)
            self.held_slot = None

    def _func_for(self, task_name: str, handler):
        override = self.func_overrides.get(task_name)
        return override if override is not None else handler

    def run_one(
        self,
        task_name: str,
        *,
        chain,
        results: MutableMapping[str, dict],
        failed_or_blocked: set[str],
    ) -> str:
        # 上一任务的槽位先释放（若残留会影响本轮后续任务）
        self.release_slot()

        # ── 执行前依赖门控：上游失败/阻断 ⇒ BLOCKED，绝不静默继续 ──
        deps = [d for d in self.dependencies.get(task_name, []) if d in chain]
        blocked_by = [d for d in deps if d in failed_or_blocked]
        if blocked_by:
            self.log.error(
                f"[DEP-GATE] 任务 {task_name} 被阻断：上游未成功 {blocked_by}；"
                f"标记 BLOCKED，不再执行下游"
            )
            results[task_name] = {"status": "BLOCKED", "blocked_by": blocked_by}
            failed_or_blocked.add(task_name)
            return "BLOCKED"

        # ── 续跑：本周期已由智能依赖编排回调链完成 ⇒ 跳过（data_fetch 始终重跑）──
        if task_name != "data_fetch" and self.is_completed(task_name):
            self.log.info(
                f"[续跑] 任务 {task_name} 本周期已由智能依赖编排回调链完成，主链跳过不重跑"
            )
            results[task_name] = {
                "status": "SKIPPED",
                "reason": "already_completed_in_current_cycle",
            }
            return "SKIPPED"

        handler = self.resolve_handler(task_name)

        self.log.info(f"执行任务: {task_name}")

        # ── 进程内任务互斥：若回调链正在跑同一任务，等待其完成而非并发重跑 ──
        if not self.slot_wait(
            task_name, timeout_sec=self.slot_timeout_sec, poll_sec=self.slot_poll_sec
        ):
            self.log.error(
                f"[TASK-MUTEX] 等待任务 {task_name} 槽位超时(6h)，主链跳过以避免重复执行"
            )
            results[task_name] = {"status": "SKIPPED", "reason": "task_slot_timeout"}
            failed_or_blocked.add(task_name)
            return "SKIPPED"
        self.held_slot = task_name

        if self.is_completed(task_name):
            self.log.info(
                f"[TASK-MUTEX] 等待期间任务 {task_name} 已由另一执行体完成，主链跳过"
            )
            self.release_slot()
            results[task_name] = {
                "status": "SKIPPED",
                "reason": "completed_by_other_executor",
            }
            return "SKIPPED"

        try:
            if handler is None:
                self.log.warning(f"任务 {task_name} 无处理器，跳过")
                results[task_name] = {"status": "SKIPPED", "reason": "no handler"}
                failed_or_blocked.add(task_name)
                return "SKIPPED"

            task_func = self._func_for(task_name, handler)
            success = False
            predicate = self.success_predicates.get(task_name)
            if predicate is not None:
                # evaluation：统一成功判定（元组/dict/bool 分层）
                success = predicate(self.executor(task_func, task_name))
            else:
                success = self.executor(task_func, task_name)
                hook = self.post_hooks.get(task_name)
                if hook is not None:
                    # data_fetch 后闭环自学习（非阻断）：异常类型由调用方决定，
                    # 收敛到统一 degrade 入口（结构化留痕 + 计数），不再就地宽泛捕获
                    with degrade("pipeline.post_hook", reason="闭环调用异常(非阻断)"):
                        hook()

            results[task_name] = {"status": "SUCCESS" if success else "FAILED"}
            if not success:
                self.log.error(f"任务 {task_name} 执行失败")
        except DataError as e:
            self.log.error(f"[数据错误] 任务 {task_name}: {e.to_dict()}")
            results[task_name] = {
                "status": "FAILED",
                "error_type": "DataError",
                "detail": str(e),
            }
        except ModelError as e:
            self.log.error(f"[模型错误] 任务 {task_name}: {e.to_dict()}")
            results[task_name] = {
                "status": "FAILED",
                "error_type": "ModelError",
                "detail": str(e),
            }
        except NetworkError as e:
            self.log.error(f"[网络错误] 任务 {task_name}: {e.to_dict()}")
            results[task_name] = {
                "status": "FAILED",
                "error_type": "NetworkError",
                "detail": str(e),
            }
        except ConfigError as e:
            self.log.warning(f"[配置警告] 任务 {task_name}: {e.to_dict()}")
            results[task_name] = {
                "status": "SUCCESS_WITH_WARNING",
                "error_type": "ConfigWarning",
                "detail": str(e),
            }
        except Exception as e:
            self.log.exception(f"[未知异常] 任务 {task_name}: {e!s}")
            results[task_name] = {
                "status": "FAILED",
                "error_type": "Unknown",
                "detail": str(e),
            }

        # 真实失败写入阻断集合，供下游 DEP-GATE 判定
        if results.get(task_name, {}).get("status") in {"FAILED", "BLOCKED"}:
            failed_or_blocked.add(task_name)

        # 分批释放模型栈（内存优化）：任务局部引用已不可达
        if self.gc_collect is not None:
            self.gc_collect()

        return results[task_name]["status"]


def _completed_probe(scheduler) -> Callable[[str], bool]:
    """``workflow_enabled and orchestrator and get_task_status(t)=="completed"`` 的短路探针。"""

    def _probe(task_name: str) -> bool:
        return bool(
            getattr(scheduler, "workflow_enabled", False)
            and getattr(scheduler, "orchestrator", None)
            and scheduler.orchestrator.get_task_status(task_name) == "completed"
        )

    return _probe


# ══════════════════════════════════════════════════════════════════════
# 3) 状态 / 台账落盘
# ══════════════════════════════════════════════════════════════════════
@dataclass(frozen=True)
class CycleSummary:
    """周期收口结果（供协调器与测试断言的可观测快照）。"""

    success_count: int
    total_executed: int
    all_success: bool
    failed_tasks: list[str]
    blocked_tasks: list[str]
    timeout_tasks: list[str]
    n_executed: int
    n_reused: int
    n_failed: int
    n_blocked: int
    timeout_blocks: bool
    task_results: dict[str, str] = field(default_factory=dict)


class StatusWriter:
    """状态与台账落盘：状态键 / 文件目标与拆分前完全一致。

    ``status`` 是调度器 ``current_status`` 的**同一对象**（原地改写，语义不变）；
    ``save`` 是 ``save_current_status``（落 ``logs/scheduler_v8_status.json``）。
    """

    TIMEOUT_BLOCKS_ENV = "PL5_TASK_TIMEOUT_BLOCKS_SUCCESS"
    SKIPPED_ABNORMAL_REASONS = frozenset({"task_slot_timeout", "no handler"})
    REUSED_REASONS = ("already_completed_in_current_cycle", "completed_by_other_executor")

    def __init__(
        self,
        status: MutableMapping[str, Any],
        save: Callable[[], None],
        *,
        clock: Callable[[], Any] = now_utc8,
        logs_dir=None,
        env: MutableMapping[str, str] | None = None,
        write_json: Callable[..., None] = atomic_write_json,
        counter: Callable[[dict], tuple[int, int]] | None = None,
        log: Any = None,
    ):
        self.status = status
        self._save = save
        self.clock = clock
        self.logs_dir = Path(logs_dir) if logs_dir is not None else LOGS_DIR
        self.env = os.environ if env is None else env
        self._write_json = write_json
        # 生产注入 scheduler._count_cycle_success（O-20 口径唯一真源）；未注入时用本模块等价实现
        self._counter = counter
        self.log = log or logger
        self.results: dict[str, dict] = {}
        self.timings: dict[str, float] = {}

    @classmethod
    def from_scheduler(
        cls, scheduler, *, clock: Callable[[], Any] = now_utc8, log: Any = None
    ) -> StatusWriter:
        return cls(
            scheduler.current_status,
            scheduler.save_current_status,
            clock=clock,
            counter=getattr(scheduler, "_count_cycle_success", None),
            log=log,
        )

    # ── 周期开始 ──
    def begin_cycle(self, task_chain) -> None:
        """启动即登记本轮任务清单，避免 task_chain 在状态文件中恒为空（审计 H7）。"""

        self.status["task_chain"] = list(task_chain)
        self.status["last_run"] = self.clock().isoformat()
        self.status["last_blocked_tasks"] = []
        self._save()

    # ── 成功判定口径 ──
    def timeout_blocks_success(self) -> bool:
        raw = self.env.get(self.TIMEOUT_BLOCKS_ENV, "0").strip().lower()
        return raw in ("1", "true", "yes", "on")

    def counted_as_done(self, result: dict, timeout_blocks: bool | None = None) -> bool:
        """SUCCESS / SUCCESS_WITH_WARNING / SKIPPED(良性) 计为已完成。"""

        if timeout_blocks is None:
            timeout_blocks = self.timeout_blocks_success()
        st = result.get("status")
        if st in ("SUCCESS", "SUCCESS_WITH_WARNING"):
            return True
        if st == "SKIPPED":
            if timeout_blocks and result.get("reason") in self.SKIPPED_ABNORMAL_REASONS:
                return False
            return True
        return False

    # ── 周期收口 ──
    def finalize_cycle(self) -> CycleSummary:
        results = self.results
        timeout_blocks = self.timeout_blocks_success()
        if self._counter is not None:
            success_count, total_executed = self._counter(results)
        else:
            success_count = sum(
                1 for r in results.values() if self.counted_as_done(r, timeout_blocks)
            )
            total_executed = len(results)
        all_success = total_executed > 0 and success_count == total_executed

        self.status["last_run_at"] = self.clock().isoformat()
        self.status["last_run_success"] = bool(all_success)
        self.status["last_run_success_count"] = success_count
        self.status["last_run_total"] = total_executed
        failed = [k for k, v in results.items() if v.get("status") == "FAILED"]
        blocked = [k for k, v in results.items() if v.get("status") == "BLOCKED"]
        timeout = [k for k, v in results.items() if v.get("reason") == "task_slot_timeout"]
        self.status["last_failed_tasks"] = failed + timeout + blocked
        self.status["last_timeout_tasks"] = timeout
        self.status["last_blocked_tasks"] = blocked
        if all_success:
            self.status["last_successful_run"] = self.clock().isoformat()
        self._save()

        n_executed = sum(
            1
            for v in results.values()
            if v.get("status") in ("SUCCESS", "SUCCESS_WITH_WARNING")
        )
        n_reused = sum(1 for v in results.values() if v.get("reason") in self.REUSED_REASONS)
        n_failed = sum(1 for v in results.values() if v.get("status") == "FAILED")
        n_blocked = sum(1 for v in results.values() if v.get("status") == "BLOCKED")
        task_results = {
            k: (v["status"] if not v.get("reason") else f"{v['status']}:{v['reason']}")
            for k, v in results.items()
        }
        return CycleSummary(
            success_count=success_count,
            total_executed=total_executed,
            all_success=all_success,
            failed_tasks=failed + timeout + blocked,
            blocked_tasks=blocked,
            timeout_tasks=timeout,
            n_executed=n_executed,
            n_reused=n_reused,
            n_failed=n_failed,
            n_blocked=n_blocked,
            timeout_blocks=timeout_blocks,
            task_results=task_results,
        )

    # ── 台账 ──
    def write_cycle_timing(self, timings: MutableMapping[str, float], total_sec: float) -> None:
        """逐任务耗时落盘（非阻断）。文件目标：logs/cycle_timing.json。"""

        try:
            self._write_json(
                self.logs_dir / "cycle_timing.json",
                {
                    "cycle": self.clock().date().isoformat(),
                    "generated_at": self.clock().isoformat(),
                    "total_sec": round(total_sec, 1),
                    "tasks": dict(timings),
                },
                indent=2,
            )
        except (OSError, TypeError, ValueError) as _te:
            # 台账落盘失败不得阻断收口（OSError：写盘；TypeError/ValueError：序列化）
            self.log.warning(f"[cycle_timing] 落盘失败(非阻断): {_te!r}")

    # ── 汇总日志 ──
    def log_summary(self, summary: CycleSummary, duration_sec: float) -> None:
        self.log.info("\n" + "=" * 80)
        self.log.info(
            f"完整流程执行完毕: {summary.success_count}/{summary.total_executed} 完成, "
            f"耗时 {duration_sec:.1f}s"
            f"（主链执行 {summary.n_executed} / 复用回调链结果 {summary.n_reused} / "
            f"未执行(槽位超时) {len(summary.timeout_tasks)} / 失败 {summary.n_failed} / "
            f"依赖阻断 {summary.n_blocked}）"
        )
        if summary.timeout_blocks:
            self.log.warning(
                "[TASK-TIMEOUT] 根治开关 PL5_TASK_TIMEOUT_BLOCKS_SUCCESS=1 已启用："
                "槽位超时任务不计入成功数，可阻断 all_success（注意 guard MAX_RESTARTS 配额消耗）"
            )
        for task_name, result in self.results.items():
            reason = result.get("reason")
            status_icon = (
                "✓"
                if result.get("status") in ("SUCCESS", "SUCCESS_WITH_WARNING")
                else "↷" if result.get("status") == "SKIPPED" else "✗"
            )
            self.log.info(
                f"  {status_icon} {task_name}: {result['status']}"
                + (f" ({reason})" if reason else "")
            )
        if summary.timeout_tasks:
            self.log.error(
                f"[TASK-TIMEOUT] 本轮 {len(summary.timeout_tasks)} 个任务等待执行槽位超时(6h)未执行: "
                f"{summary.timeout_tasks}；已计入 last_failed_tasks，但按止血步仍计入成功数，"
                f"需人工确认是否重拉"
            )
        self.log.info("=" * 80)


# ══════════════════════════════════════════════════════════════════════
# 4) 薄协调器
# ══════════════════════════════════════════════════════════════════════
class PipelineCoordinator:
    """把三个协作方按原顺序编排：锁 → 周期登记 → 续跑摘要 → 逐任务 → 收口。

    只保留与「顺序 / 耗时 / 预算 / 终态」相关的编排代码，不含任务执行细节。
    """

    def __init__(
        self,
        scheduler,
        *,
        run_lock: RunLock | None = None,
        task_runner: TaskRunner | None = None,
        status_writer: StatusWriter | None = None,
        clock: Callable[[], Any] = now_utc8,
        log: Any = None,
    ):
        self.scheduler = scheduler
        self.clock = clock
        self.log = log or logger
        self.run_lock = run_lock or RunLock.from_scheduler(
            scheduler, clock=clock, log=self.log
        )
        self.writer = status_writer or StatusWriter.from_scheduler(
            scheduler, clock=clock, log=self.log
        )
        self.task_runner = task_runner or TaskRunner.from_scheduler(
            scheduler, clock=clock, log=self.log
        )

    # ── 编排 ──
    def run(self):
        sched = self.scheduler
        self.log.info("\n" + "=" * 80)
        self.log.info("开始执行完整自动化流程 (增强错误处理)")
        self.log.info("=" * 80)

        structured_logger.log_operation_start(
            StructuredLogger.OPERATION_TASK_SCHEDULE, {"action": "full_pipeline"}
        )
        start_time = self.clock()

        # 重入锁：若已有调度实例在跑任务，本次直接中止，避免重叠执行
        if not self.run_lock.acquire():
            self.log.error("[RUN-LOCK] 检测到重叠执行，退出本次流水线")
            return

        # 使用完整佐证链（与 setup_schedule 的 custom_tasks 保持一致）
        task_chain = sched.custom_tasks
        results = self.writer.results
        self.writer.begin_cycle(task_chain)

        orchestrator = getattr(sched, "orchestrator", None)
        workflow_enabled = bool(getattr(sched, "workflow_enabled", False))

        # 续跑/补执行·可观测性：若当前周期已有任务完成，打印续跑摘要
        if workflow_enabled and orchestrator:
            done = [t for t in task_chain if orchestrator.get_task_status(t) == "completed"]
            if done:
                self.log.info(
                    f"[续跑] 检测到上一轮已完成 {len(done)}/{len(task_chain)} 个任务，"
                    f"将从第一个未完成任务续跑（data_fetch 始终重跑）: {done}"
                )

        # 仅在新周期（无已完成任务）开始时清理上轮佐证文件；续跑保留既有佐证文件
        fresh_cycle = not (
            workflow_enabled
            and orchestrator
            and any(orchestrator.get_task_status(t) == "completed" for t in task_chain)
        )
        if fresh_cycle:
            sched._clear_stale_verification_files()

        try:
            failed_or_blocked: set[str] = set()
            prev_task: str | None = None
            prev_start = None
            for task_name in task_chain:
                if prev_task is not None:
                    self.writer.timings[prev_task] = round(
                        (self.clock() - prev_start).total_seconds(), 1
                    )
                prev_task, prev_start = task_name, self.clock()
                self.task_runner.run_one(
                    task_name,
                    chain=task_chain,
                    results=results,
                    failed_or_blocked=failed_or_blocked,
                )

            # 释放最后一个任务占用的互斥槽位（避免残留影响后续轮次）
            self.task_runner.release_slot()

            # 收口最后一个任务的耗时
            if prev_task is not None:
                self.writer.timings[prev_task] = round(
                    (self.clock() - prev_start).total_seconds(), 1
                )

            duration_sec = (self.clock() - start_time).total_seconds()

            self._flush_ledgers()
            self.writer.write_cycle_timing(self.writer.timings, duration_sec)
            self._enforce_budget(duration_sec)

            summary = self.writer.finalize_cycle()

            if summary.blocked_tasks:
                # 阻断是「未执行」而非「执行失败」，必须独立告警
                with degrade("pipeline.alert.blocked", reason="阻断告警发送失败(非阻断)"):
                    sched.send_alert(
                        "依赖门控",
                        "任务因上游失败被阻断: " + ", ".join(summary.blocked_tasks),
                    )

            structured_logger.log_operation_success(
                StructuredLogger.OPERATION_TASK_SCHEDULE,
                duration_sec * 1000,
                {
                    "total_tasks": len(task_chain),
                    "success_count": summary.success_count,
                    "total_executed": summary.total_executed,
                    "duration_seconds": round(duration_sec, 2),
                    "task_results": summary.task_results,
                },
            )

            self.writer.log_summary(summary, duration_sec)
            self._shutdown_loky()
            self._resolve_task_alerts(results)

            if workflow_enabled and orchestrator:
                with degrade("pipeline.finalize_cycle", reason="周期终态裁决失败(非阻断)"):
                    orchestrator.finalize_cycle(results)

            return summary.success_count == summary.total_executed

        except Exception as e:
            duration_sec = (self.clock() - start_time).total_seconds()
            structured_logger.log_operation_failure(
                StructuredLogger.OPERATION_TASK_SCHEDULE,
                PL5BaseError(f"Pipeline execution error: {e}", original_error=e),
                duration_sec * 1000,
            )
            self.log.exception(f"流程执行异常: {e!s}")
            if workflow_enabled and orchestrator:
                with degrade("pipeline.finalize_cycle.error_path",
                             reason="异常路径终态裁决失败(非阻断)"):
                    orchestrator.finalize_cycle(results)
            sched.send_alert("完整流程", str(e))
            return False

    # ── 收口辅助（全部非阻断）──
    def _flush_ledgers(self) -> None:
        with degrade("pipeline.flush_ledgers", reason="周期末刷盘失败(非阻断)"):
            from src.core.fusion.ledger import flush_all_ledgers

            flush_all_ledgers()

    def _enforce_budget(self, duration_sec: float) -> None:
        budget = int(self.scheduler.config.get("run_budget_sec", 7200))
        if duration_sec > budget:
            with degrade("pipeline.budget.alert", reason="预算告警发送失败(非阻断)"):
                from src.core.monitoring.alert_center import raise_alert

                raise_alert(
                    "warning",
                    "auto_scheduler_v8",
                    f"周期总耗时 {duration_sec:.0f}s 超预算 {budget}s；最慢任务: "
                    f"{sorted(self.writer.timings.items(), key=lambda x: -x[1])[:3]}",
                    dedup_key=f"cycle_budget:{self.clock().date().isoformat()}",
                )
        else:
            slow = {k: v for k, v in self.writer.timings.items() if v > budget * 0.25}
            if slow:
                self.log.warning(f"[BUDGET] 单任务超过预算 25%: {slow}")

    def _shutdown_loky(self) -> None:
        """主链完成后释放 joblib/loky 进程池管理线程（非 daemon，否则进程不退出）。"""

        try:
            from joblib.externals.loky import get_reusable_executor

            get_reusable_executor().shutdown(wait=False)
        except (ImportError, RuntimeError, OSError, AttributeError) as _loky_err:
            # 进程清理是尽力而为：导入失败 / 池已关闭 / 底层 IO 抖动 / 后端无该属性
            self.log.debug(f"[进程清理] loky 执行器关闭跳过(非致命): {_loky_err}")

    def _resolve_task_alerts(self, results: MutableMapping[str, dict]) -> None:
        """成功任务自动恢复同名调度告警（闭环）。"""
        with degrade("pipeline.resolve_alerts", reason="告警恢复失败(非阻断)"):
            from src.core.monitoring.alert_center import resolve_alert

            for _t, _r in results.items():
                if _r.get("status") in ("SUCCESS", "SUCCESS_WITH_WARNING"):
                    resolve_alert("scheduler", dedup_key=_t, reason="task success")
