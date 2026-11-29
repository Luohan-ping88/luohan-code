import json
import os
import threading
from datetime import datetime, time, timedelta
from enum import Enum
from typing import Any
from zoneinfo import ZoneInfo

from src.core.utils import logger
from src.core.utils.safe_pickle import safe_pickle_load  # 【C-04 2026-09-07】RCE 防护
from src.core.utils.time_utils import now_utc8, parse_iso_aware

# 日循环周期：23:01 → 第二天21:16（周期边界锚点）
# 用于判断是否在日循环周期内 / 周期归属 / 补执行窗口
# 注意：边界锚点真源 = monitor/pl5_proc_utils.CYCLE_BOUNDARY_HOUR/MINUTE（23:01），
#   与 config 的 data_fetch_time（任务**名义**时刻 23:16）**不是同一个量**：
#   任务执行由依赖链驱动，名义时刻只用于日志展示（见 _is_task_scheduled_time_reached）。
DATA_FETCH_TIME = time(23, 1)  # 周期起点（23:01 起即视为新周期；== 审计/guard 锚点）
SEND_REPORT_TIME = time(21, 16)  # 周期终点（发送报告完成）

TASK_SCHEDULED_TIMES = {
    "data_fetch": time(23, 16),
    "evaluation": time(23, 16),
    "optimization": time(23, 46),
    "training": time(1, 31),
    "incremental_training": time(9, 1),
    "first_prediction_verification": time(11, 1),
    "second_prediction_verification": time(14, 1),
    "third_prediction_verification": time(16, 1),
    "deep_strategy_optimization": time(17, 1),
    "prediction_preview": time(18, 1),
    "final_prediction": time(19, 1),
    "final_prediction_verification": time(20, 1),
    "pre_sale_prediction": time(21, 1),
    "send_report": time(21, 16),
}


class TaskStatus(Enum):
    PENDING = "pending"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    FAILED = "failed"


class WorkflowStatus(Enum):
    IDLE = "idle"
    RUNNING = "running"
    PAUSED = "paused"
    COMPLETED = "completed"
    FAILED = "failed"


def _is_empty_task_result(result: Any) -> bool:
    """判断任务产出是否为空：None / 空 dict / 空或纯空白 str。

    先 isinstance 收窄再判空，避免对 DataFrame / ndarray 等对象做 == 比较触发
    逐元素运算（返回数组并抛 ValueError）。
    """
    if result is None:
        return True
    if isinstance(result, dict):
        return not result
    if isinstance(result, str):
        return not result.strip()
    return False


class IntelligentWorkflowOrchestrator:
    # 配置键 → 任务名的映射（用于从配置文件动态构建任务时间表）
    _CONFIG_KEY_TO_TASK = {  # 类级可变默认按既有语义保留，待专项重构审查
        "data_fetch_time": "data_fetch",
        "evaluation_time": "evaluation",
        "optimization_start": "optimization",
        "training_start": "training",
        "incremental_training_morning": "incremental_training",
        "first_prediction_verification": "first_prediction_verification",
        "second_prediction_verification": "second_prediction_verification",
        "third_prediction_verification": "third_prediction_verification",
        "deep_strategy_optimization": "deep_strategy_optimization",
        "prediction_preview": "prediction_preview",
        "final_prediction_time": "final_prediction",
        "final_prediction_verification_time": "final_prediction_verification",
        "pre_sale_prediction_time": "pre_sale_prediction",
        "email_send_time": "send_report",
    }

    def __init__(
        self,
        state_file_path: str | None = None,
        config: dict[str, Any] | None = None,
        task_completion_callback=None,
    ):
        if state_file_path is None:
            state_file_path = os.path.join("logs", "workflow_state.pkl")

        self.state_file_path = state_file_path
        self.workflow_dir = os.path.dirname(state_file_path)
        # 【智能依赖编排】任务完成回调函数，用于触发下一个任务
        self.task_completion_callback = task_completion_callback
        # 【修复7】状态文件读写锁，防止并发读写导致状态损坏
        self._state_lock = threading.RLock()

        os.makedirs(self.workflow_dir, exist_ok=True)

        # 【动态时间表】从配置文件加载任务预定时间，取代硬编码常量
        # 确保与 setup_schedule() 注册的定时器时间完全一致
        self._task_scheduled_times: dict[str, time] = self._build_scheduled_times(config)
        # 【审计 H7】当前主链实际包含的任务集合；完成判定以它为准，而不是只绑定 14 项 task_order。
        self.active_tasks: list[str] | None = None

        # 基础任务顺序（与 auto_scheduler_v8._build_task_map 的 custom_tasks 保持一致，共14步）
        self.task_order = [
            "data_fetch",
            "evaluation",
            "optimization",
            "training",
            "incremental_training",
            "first_prediction_verification",
            "second_prediction_verification",
            "third_prediction_verification",
            "deep_strategy_optimization",
            "prediction_preview",
            "final_prediction",
            "final_prediction_verification",
            "pre_sale_prediction",
            "send_report",
        ]
        self.task_dependencies = {
            # 基础依赖链
            "data_fetch": [],
            "evaluation": ["data_fetch"],
            "optimization": ["evaluation"],
            "training": ["optimization"],
            # 增量训练（由 auto_scheduler_v8 注册）
            "incremental_training": ["training"],
            "extra_training": ["training"],
            # 预测佐证链
            "first_prediction_verification": ["incremental_training"],
            "second_prediction_verification": ["first_prediction_verification"],
            "third_prediction_verification": ["second_prediction_verification"],
            # 深度优化链
            "deep_strategy_optimization": ["third_prediction_verification"],
            "prediction_preview": ["deep_strategy_optimization"],
            "final_prediction": ["prediction_preview"],
            "final_prediction_verification": ["final_prediction"],
            "pre_sale_prediction": ["final_prediction_verification"],
            # 发送报告（依赖于所有预测任务）
            "send_report": ["pre_sale_prediction"],
            # 额外调优
            "hyperparameter_tune": ["training"],
            "ensemble_refine": ["training"],
            # 辅助任务（无依赖）
            "auto_learn_task": [],
            "strategy_selection": [],
            "ga_optimizer": ["evaluation"],
            "sa_optimizer": ["evaluation"],
            "full_training": [],
        }

        self._init_state()
        self._load_state()

    def _init_state(self):
        self.state = {
            "workflow_status": WorkflowStatus.IDLE.value,
            "tasks": {},
            "current_task": None,
            "start_time": None,
            "end_time": None,
            "updated_at": now_utc8().isoformat(),
            "cycle_date": self._get_current_cycle_date().isoformat(),
            "last_scheduled_time": None,
            "missed_tasks": [],
        }

        for task in self.task_order:
            self.state["tasks"][task] = {
                "status": TaskStatus.PENDING.value,
                "start_time": None,
                "end_time": None,
                "result": None,
                "error": None,
                "retry_count": 0,
                "last_executed_time": None,
                "is_missed": False,
            }

    @staticmethod
    def _build_scheduled_times(config: dict[str, Any] | None) -> dict[str, time]:
        """从配置文件动态构建任务时间表。

        优先使用传入的 config 字典；若为 None，则尝试读取 config/scheduler_config_v8.json。
        每个配置键（如 'data_fetch_time'）映射到任务名（如 'data_fetch'），
        确保与 setup_schedule() 注册的 schedule 定时器时间完全一致。
        """
        result = {}
        config_data = config

        # 若未传入配置，尝试从默认路径加载
        if config_data is None:
            config_path = os.path.join("config", "scheduler_config_v8.json")
            if os.path.exists(config_path):
                try:
                    with open(config_path, "r", encoding="utf-8") as f:
                        config_data = json.load(f)
                    logger.info(f"[WorkflowOrchestrator] 从 {config_path} 加载任务时间配置")
                except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
                    logger.warning(f"[WorkflowOrchestrator] 加载配置文件失败: {e}")

        if config_data:
            for (
                config_key,
                task_name,
            ) in IntelligentWorkflowOrchestrator._CONFIG_KEY_TO_TASK.items():
                time_str = config_data.get(config_key)
                if time_str:
                    try:
                        h, m = time_str.split(":")
                        result[task_name] = time(int(h), int(m))
                    except (ValueError, AttributeError):
                        logger.warning(
                            f"[WorkflowOrchestrator] 配置键 {config_key}={time_str} 格式错误"
                        )

        # 对未在配置中找到的任务，使用硬编码默认值作为兜底
        for task_name, default_t in TASK_SCHEDULED_TIMES.items():
            if task_name not in result:
                result[task_name] = default_t

        logger.info(f"[WorkflowOrchestrator] 任务时间表已构建: {len(result)} 个任务")
        for task, t in sorted(result.items(), key=lambda x: x[1]):
            logger.info(f"  {task}: {t}")
        return result

    def _get_current_cycle_date(self) -> datetime.date:
        now = now_utc8()
        current_time = now.time()

        if current_time >= DATA_FETCH_TIME:
            return now.date()
        elif current_time <= SEND_REPORT_TIME:
            return (now - timedelta(days=1)).date()
        else:
            return (now - timedelta(days=1)).date()

    def _load_state(self):
        with self._state_lock:
            json_path = self.state_file_path.replace(".pkl", ".json")
            loaded_state = None

            if os.path.exists(json_path):
                try:
                    with open(json_path, "r", encoding="utf-8") as f:
                        loaded_state = json.load(f)
                    logger.info(f"[WorkflowOrchestrator] 从 JSON 加载工作流状态: {json_path}")
                except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
                    logger.warning(f"[WorkflowOrchestrator] 从 JSON 加载失败，尝试 PKL: {e!s}")

            if not loaded_state and os.path.exists(self.state_file_path):
                try:
                    # 【C-04 2026-09-07】改用受限反序列化（原始 pickle.load 有 RCE 风险）
                    loaded_state = safe_pickle_load(self.state_file_path)
                    logger.info(
                        f"[WorkflowOrchestrator] 从 PKL 加载工作流状态: {self.state_file_path}"
                    )
                except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
                    logger.warning(
                        f"[WorkflowOrchestrator] 从 PKL 加载失败，使用初始状态: {e!s}"
                    )

            if not loaded_state:
                self._init_state()
                return

            current_cycle_date = self._get_current_cycle_date()

            loaded_cycle_date_str = loaded_state.get("cycle_date")
            if loaded_cycle_date_str:
                loaded_cycle_date = parse_iso_aware(loaded_cycle_date_str).date()

                if loaded_cycle_date != current_cycle_date:
                    logger.info(
                        f"[WorkflowOrchestrator] 检测到新的日循环周期（当前周期: {current_cycle_date}, 上次状态周期: {loaded_cycle_date}），自动重置工作流"
                    )
                    self._init_state()
                    return
            else:
                updated_at_str = loaded_state.get("updated_at")
                if updated_at_str:
                    updated_at = parse_iso_aware(updated_at_str)
                    updated_cycle_date = self._get_cycle_date_from_datetime(updated_at)

                    if updated_cycle_date != current_cycle_date:
                        logger.info(
                            f"[WorkflowOrchestrator] 检测到新的日循环周期（当前周期: {current_cycle_date}, 上次状态周期: {updated_cycle_date}），自动重置工作流"
                        )
                        self._init_state()
                        return

            self.state = loaded_state

    def reload_cycle_state(self) -> None:
        """【T01/P0-1 2026-10-25】进程内唯一合法的周期前移入口。

        周期间隙闸门（sleep-to-anchor，B2/T02）醒来后调用：重新走一遍
        _load_state() 的跨周期检测——若此刻已跨 23:01，旧 state 会被判为新
        周期并整体重置；若仍在同一周期则原样保留。语义与进程启动时的加载
        完全一致。_load_state 内部自带 _state_lock（RLock），此处不加锁。
        """
        self._load_state()

    def _get_cycle_date_from_datetime(self, dt: datetime) -> datetime.date:
        dt_time = dt.time()

        if dt_time >= DATA_FETCH_TIME:
            return dt.date()
        elif dt_time <= SEND_REPORT_TIME:
            return (dt - timedelta(days=1)).date()
        else:
            return (dt - timedelta(days=1)).date()

    def _get_task_scheduled_time(self, task_name: str) -> datetime | None:
        """获取任务在当前日循环中的预定执行时间（datetime对象）。

        修复：严格判断预定时间是否已到，未到时间绝不返回可执行的datetime。
        """
        scheduled_time = self._task_scheduled_times.get(task_name)
        if not scheduled_time:
            return None

        now = now_utc8()
        today_scheduled = datetime.combine(now.date(), scheduled_time, tzinfo=ZoneInfo("Asia/Shanghai"))

        # 严格判断：只有预定时间已过，才返回该时间（表示已过期，可以补执行）
        # 如果预定时间还未到，返回 None，禁止补执行
        if today_scheduled > now:
            return None  # 未到预定时间，不可补执行

        return today_scheduled  # 预定时间已过，可以补执行

    def _is_task_scheduled_time_reached(self, task_name: str) -> bool:
        """判断任务的预定执行时间是否已到。

        【V10.5修复】跳过固定预定时间检查，任务完全依赖锚点和依赖链触发。
        所有任务都认为已到达预定时间，由依赖关系控制执行顺序。
        """
        # 【V10.5修复】不再检查固定预定时间表
        # 任务执行由锚点（23:01 周期起点 / 21:16 send_report 终点）和依赖链控制
        # 预定时间表（config 各任务名义时刻）只用于日志显示，不再控制执行逻辑
        # 【2026-08-27 澄清】此处恒返回 True 是有意设计（非 bug / 非 TODO）：
        # 时间门控已由 23:01 锚点 + 任务依赖链取代。若误改为真实时间判断，
        # 会破坏依赖链触发的 16 步主链执行顺序。
        return True

    def _save_state(self):
        with self._state_lock:
            self.state["updated_at"] = now_utc8().isoformat()
            # 【T01/P0-1 2026-10-25】cycle_date 只在 _init_state()（周期重置）赋值，
            # _save_state 不再重算。原实现每次保存都用当前时刻重算周期日：任何调用者
            # （含 --task 型进程，实测 2026-10-25T15:34 非主链写入）跨 23:01 保存一次，
            # 就把整份既有 completed 状态归到新周期名下；下一轮 _load_state 的
            # cycle_date 相等分支（:282）判「同周期」不重置 → 全链 SKIPPED，
            # 却照写 last_successful_run（空跑记成功）。
            # 「存在即保留、缺失才补」；补齐只兜 _init_state 之前的异常路径。
            _kept = self.state.get("cycle_date")
            if not _kept:
                self.state["cycle_date"] = self._get_current_cycle_date().isoformat()
                logger.warning(
                    "[CYCLE] state 缺 cycle_date，补齐为 %s（正常仅 _init_state 赋值）",
                    self.state["cycle_date"],
                )
            else:
                _cur = self._get_current_cycle_date().isoformat()
                if _cur != _kept:
                    # 漂移只告警不改值：周期归属前移的唯一合法入口是 _load_state()
                    # 的跨周期重置（或显式 reload_cycle_state()）。
                    logger.warning(
                        "[CYCLE] 跨周期保存被拒绝: 保留=%s 当前=%s "
                        "(cycle_date 仅随周期重置前移, updated_at 照常刷新)",
                        _kept,
                        _cur,
                    )

            # 同时保存 PKL 和 JSON（JSON 给客户打开）
            json_path = self.state_file_path.replace(".pkl", ".json")

            try:
                # 【2026-08-27 修复】原子写：避免读者(pipeline/guard)在写中途读到半截 pkl/json
                from src.core.utils.atomic_io import (
                    atomic_write_json,
                    atomic_write_pickle,
                )

                atomic_write_pickle(self.state_file_path, self.state)
                atomic_write_json(json_path, self.state, default=str)
                logger.debug(
                    f"[WorkflowOrchestrator] 工作流状态已保存: {self.state_file_path} + {json_path}"
                )
            except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
                logger.error(f"[WorkflowOrchestrator] 保存工作流状态失败: {e!s}")

    def get_workflow_status(self) -> str:
        return self.state["workflow_status"]

    def get_current_workflow_state(self) -> dict[str, Any]:
        return self.state.copy()

    def get_task_status(self, task_name: str) -> str | None:
        if task_name in self.state["tasks"]:
            return self.state["tasks"][task_name]["status"]
        return None

    def set_active_tasks(self, tasks: list[str]) -> None:
        """【审计 H7】登记当前主链实际任务集合（完成判定唯一依据）。"""
        self.active_tasks = list(dict.fromkeys(str(t) for t in tasks))
        logger.info(
            "[WorkflowOrchestrator] active_tasks 已登记: %d 项 %s",
            len(self.active_tasks),
            self.active_tasks,
        )
        self._save_state()

    def finalize_cycle(self, results: dict[str, Any] | None = None) -> None:
        """【审计 H7】主链结束时统一裁决周期终态。

        - 所有 active_tasks completed → completed，end_time=now；
        - 任一 failed/blocked/pending → failed，end_time=now；
        - results 中 BLOCKED 的任务在状态表里落为 failed + error=blocked_by。
        """
        active = list(getattr(self, "active_tasks", None) or self.task_order)
        now_iso = now_utc8().isoformat()
        results = results or {}
        for task, result in results.items():
            if not isinstance(result, dict):
                continue
            if result.get("status") == "BLOCKED" and task in self.state["tasks"]:
                entry = self.state["tasks"][task]
                entry["status"] = TaskStatus.FAILED.value
                entry["end_time"] = now_iso
                entry["error"] = "blocked_by:" + ",".join(result.get("blocked_by") or [])
        not_completed = [
            t
            for t in active
            if self.state["tasks"].get(t, {}).get("status") != TaskStatus.COMPLETED.value
        ]
        self.state["end_time"] = now_iso
        self.state["workflow_status"] = (
            WorkflowStatus.COMPLETED.value if not not_completed else WorkflowStatus.FAILED.value
        )
        logger.info(
            "[WorkflowOrchestrator] finalize_cycle: status=%s completed=%d/%d pending_or_failed=%s",
            self.state["workflow_status"],
            len(active) - len(not_completed),
            len(active),
            not_completed,
        )
        self._save_state()

    def can_start_task(self, task_name: str) -> bool:
        if task_name not in self.task_dependencies:
            return True

        dependencies = self.task_dependencies[task_name]
        for dep in dependencies:
            if self.get_task_status(dep) != TaskStatus.COMPLETED.value:
                return False
        return True

    def get_next_pending_task(self) -> str | None:
        for task in self.task_order:
            if self.get_task_status(task) == TaskStatus.PENDING.value:
                if self.can_start_task(task):
                    return task
        return None

    def start_task(self, task_name: str) -> bool:
        if task_name not in self.state["tasks"]:
            logger.error(f"[WorkflowOrchestrator] 任务不存在: {task_name}")
            return False

        if not self.can_start_task(task_name):
            logger.warning(f"[WorkflowOrchestrator] 任务依赖未满足: {task_name}")
            return False

        if self.get_workflow_status() == WorkflowStatus.IDLE.value:
            self.state["workflow_status"] = WorkflowStatus.RUNNING.value
            self.state["start_time"] = now_utc8().isoformat()

        self.state["current_task"] = task_name
        self.state["tasks"][task_name]["status"] = TaskStatus.IN_PROGRESS.value
        self.state["tasks"][task_name]["start_time"] = now_utc8().isoformat()
        # 【O-34 2026-09-30】显式声明该 start_time 是**真实**开始时间（非补记占位）。
        # 下游按 end_time - start_time 算耗时前应先看此标记，否则补记任务会得到 ~0s
        # 的误导值（见 complete_task 的补记分支）。
        self.state["tasks"][task_name]["start_time_synthesized"] = False

        logger.info(f"[WorkflowOrchestrator] 任务已启动: {task_name}")
        self._save_state()
        return True

    def complete_task(self, task_name: str, result: Any = None) -> bool:
        if task_name not in self.state["tasks"]:
            logger.error(f"[WorkflowOrchestrator] 任务不存在: {task_name}")
            return False

        current_status = self.get_task_status(task_name)
        if current_status == TaskStatus.COMPLETED.value:
            logger.debug(f"[WorkflowOrchestrator] 任务已完成，跳过重复完成: {task_name}")
            return True

        if current_status != TaskStatus.IN_PROGRESS.value:
            logger.info(
                f"[WorkflowOrchestrator] 任务状态为 {current_status}，强制标记完成: {task_name}"
            )
            # 【O-24 2026-09-28】强制标记完成的产出可观测性（仅告警，不改判定语义）
            # 若此时 result 为空，说明该任务很可能静默失败，却仍会被计入「N/N 成功」，
            # 成功摘要的证据强度存疑 → 仅记 WARNING，不拒绝标记、不改 status 写值。
            if _is_empty_task_result(result):
                logger.warning(
                    "[WorkflowOrchestrator] 强制标记完成但无产出，"
                    f"成功摘要的证据强度存疑: task={task_name}, "
                    f"status={current_status}, result_type={type(result).__name__}, "
                    f"result={result!r}"
                )

        # 【O-24 2026-09-28】补记 start_time（标记完成前，仅补空、不覆盖既有值）
        # 未经 start_task 路径的任务在状态表里可能没有 start_time（2026-09-27 周期实测
        # 20 个任务中 4 个 start_time=null），缺该字段则无法审计任务耗时。
        # 字段名与格式严格对齐 start_task()：now_utc8().isoformat()。
        # ⚠️ 语义：此处补的是**占位时间戳**（完成时刻），不是真实开始时间——
        # 用它算 duration 会得到 ~0s 的误导值。真实耗时审计只对走过 start_task()
        # 的任务有效；占位任务请结合日志时间戳人工核对。
        if not self.state["tasks"][task_name].get("start_time"):
            self.state["tasks"][task_name]["start_time"] = now_utc8().isoformat()
            # 【O-34 2026-09-30】标记该 start_time 是**占位**（= 完成时刻），不是真实
            # 开始时间。此前状态表里真实值与占位值无法区分，任何按 end-start 做
            # 「任务卡死/超时」监控的看门狗会对这些任务恒定读到 ~0s 而漏报。
            # 纯新增字段（契约「只加勿改」）：不改 start_time 值、不改 status、
            # 不改判定语义；下游用 .get("start_time_synthesized", False) 兼容存量。
            self.state["tasks"][task_name]["start_time_synthesized"] = True
            logger.info(
                "[WorkflowOrchestrator] 补记 start_time（占位，非真实开始时间）"
                f"（该任务未经 start_task 路径）: {task_name}"
            )

        self.state["tasks"][task_name]["status"] = TaskStatus.COMPLETED.value
        self.state["tasks"][task_name]["end_time"] = now_utc8().isoformat()
        self.state["tasks"][task_name]["result"] = result
        self.state["tasks"][task_name]["last_executed_time"] = now_utc8().isoformat()

        self.reset_retry_count(task_name)

        logger.info(f"[WorkflowOrchestrator] 任务已完成: {task_name}")

        if self.state.get("current_task") == task_name:
            self.state["current_task"] = None

        # 【2026-09-18 sweep 注册时序修复】完成级联（触发下一任务 / 判定全部完成）
        # 仅对当前主链 active_tasks 生效；状态表补登记的扫描类任务完成时不得把
        # workflow_status 提前置为 completed。
        # 【审计 H7 2026-10-25】完成判定从“14 项 task_order”改为“全部 active_tasks”，
        # 避免 send_report 完成即宣告整个周期结束，而 learning_contract 等仍在运行。
        active = list(getattr(self, "active_tasks", None) or self.task_order)
        if task_name in active:
            next_task = self.get_next_pending_task()
            if next_task is None:
                all_completed = all(
                    self.state["tasks"].get(t, {}).get("status") == TaskStatus.COMPLETED.value
                    for t in active
                    if t in self.state["tasks"]
                )
                if all_completed:
                    self.state["workflow_status"] = WorkflowStatus.COMPLETED.value
                    self.state["end_time"] = now_utc8().isoformat()
                    logger.info("[WorkflowOrchestrator] 工作流已全部完成 (active_tasks 全部终态)")
            else:
                # 【智能依赖编排】任务完成后自动触发下一个任务
                logger.info(
                    f"[WorkflowOrchestrator] 任务 {task_name} 完成，触发下一个任务: {next_task}"
                )
                if self.task_completion_callback:
                    try:
                        self.task_completion_callback(next_task)
                    except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
                        logger.error(f"[WorkflowOrchestrator] 调用任务完成回调失败: {e!s}")

        self._save_state()
        return True

    def fail_task(self, task_name: str, error: str) -> bool:
        if task_name not in self.state["tasks"]:
            logger.error(f"[WorkflowOrchestrator] 任务不存在: {task_name}")
            return False

        if self.can_retry(task_name):
            self.increment_retry_count(task_name)
            retry_delay = self.get_retry_delay(task_name)
            self.state["tasks"][task_name]["status"] = TaskStatus.PENDING.value
            self.state["tasks"][task_name]["error"] = error
            self.state["current_task"] = None

            logger.warning(
                f"[WorkflowOrchestrator] 任务失败，将在 {retry_delay} 秒后重试: {task_name}, 错误: {error}, 当前重试次数: {self.get_retry_count(task_name)}"
            )
            self._save_state()
            return True
        else:
            self.state["tasks"][task_name]["status"] = TaskStatus.FAILED.value
            self.state["tasks"][task_name]["end_time"] = now_utc8().isoformat()
            self.state["tasks"][task_name]["error"] = error
            self.state["workflow_status"] = WorkflowStatus.FAILED.value
            self.state["end_time"] = now_utc8().isoformat()
            self.state["current_task"] = None

            logger.error(
                f"[WorkflowOrchestrator] 任务失败，已达最大重试次数: {task_name}, 错误: {error}"
            )
            self._save_state()
            return False

    def reset_workflow(self):
        self._init_state()
        self._save_state()
        logger.info("[WorkflowOrchestrator] 工作流已重置")

    def get_task_result(self, task_name: str) -> Any:
        if task_name in self.state["tasks"]:
            return self.state["tasks"][task_name]["result"]
        return None

    def get_task_error(self, task_name: str) -> str | None:
        if task_name in self.state["tasks"]:
            return self.state["tasks"][task_name]["error"]
        return None

    def is_in_time_window(self) -> bool:
        """判断是否在日循环周期内（23:01 → 第二天21:16）

        日循环窗口跨越午夜：属于 [23:01今天, 21:16明天] 的范围
        即：当前时间 >= 23:01 或 当前时间 <= 21:16
        """
        now = now_utc8().time()
        return now >= DATA_FETCH_TIME or now <= SEND_REPORT_TIME

    def should_execute_early(self, task_name: str) -> bool:
        if not self.is_in_time_window():
            return False

        if self.get_task_status(task_name) != TaskStatus.PENDING.value:
            return False

        if not self.can_start_task(task_name):
            return False

        current_task = self.state["current_task"]
        if current_task is None:
            return False

        current_status = self.get_task_status(current_task)
        if current_status != TaskStatus.IN_PROGRESS.value:
            return False

        return True

    def get_early_executable_tasks(self) -> list[str]:
        executable_tasks = []
        for task in self.task_order:
            if self.should_execute_early(task):
                executable_tasks.append(task)
        return executable_tasks

    def get_retry_count(self, task_name: str) -> int:
        if task_name in self.state["tasks"]:
            return self.state["tasks"][task_name]["retry_count"]
        return 0

    def increment_retry_count(self, task_name: str) -> bool:
        if task_name in self.state["tasks"]:
            self.state["tasks"][task_name]["retry_count"] += 1
            self._save_state()
            logger.info(
                f"[WorkflowOrchestrator] 任务重试次数已增加: {task_name}, 当前重试次数: {self.get_retry_count(task_name)}"
            )
            return True
        return False

    def can_retry(self, task_name: str) -> bool:
        return self.get_retry_count(task_name) < 3

    def get_retry_delay(self, task_name: str) -> int:
        retry_count = self.get_retry_count(task_name)
        if retry_count == 0:
            return 1
        elif retry_count == 1:
            return 2
        elif retry_count == 2:
            return 4
        return 4

    def reset_retry_count(self, task_name: str) -> bool:
        if task_name in self.state["tasks"]:
            self.state["tasks"][task_name]["retry_count"] = 0
            self._save_state()
            logger.info(f"[WorkflowOrchestrator] 任务重试次数已重置: {task_name}")
            return True
        return False

    def detect_missed_tasks(self, current_time: datetime) -> list[str]:
        # 【D-03】naive 输入视为东八区：统一 attach +08:00，匹配 parse_iso_aware 输出，
        # 避免与 aware 的 last_check_time 比较时抛 offset-naive/offset-aware TypeError
        if current_time.tzinfo is None:
            current_time = current_time.replace(tzinfo=ZoneInfo("Asia/Shanghai"))
        if self.state["last_scheduled_time"] is None:
            self.state["last_scheduled_time"] = current_time.isoformat()
            self._save_state()
            return []

        last_check_time = parse_iso_aware(self.state["last_scheduled_time"])

        if current_time <= last_check_time:
            return []

        missed_tasks = []

        cycle_start, cycle_end = self._get_current_cycle_range(current_time)

        for task_name in self.task_order:
            task = self.state["tasks"][task_name]
            # 【V10.4修复】使用动态时间表替代硬编码常量，与配置文件保持一致
            scheduled_time = self._task_scheduled_times.get(task_name)

            if scheduled_time is None:
                continue

            # 【修复】先检查预定时间是否已到；未到时间绝不标记为错过
            if not self._is_task_scheduled_time_reached(task_name):
                continue

            last_executed = task.get("last_executed_time")

            if last_executed is None:
                task["is_missed"] = True
                missed_tasks.append(task_name)
                logger.info(
                    f"[WorkflowOrchestrator] 检测到从未执行的任务（且已到预定时间）: {task_name}"
                )
            else:
                last_executed_dt = parse_iso_aware(last_executed)
                is_in_current_cycle = cycle_start <= last_executed_dt <= cycle_end

                if not is_in_current_cycle:
                    task["is_missed"] = True
                    missed_tasks.append(task_name)
                    logger.info(
                        f"[WorkflowOrchestrator] 检测到错过当前周期执行的任务: {task_name} (上次执行: {last_executed_dt.strftime('%Y-%m-%d %H:%M:%S')}, 当前周期: {cycle_start.strftime('%Y-%m-%d %H:%M')} → {cycle_end.strftime('%Y-%m-%d %H:%M')})"
                    )

        self.state["missed_tasks"] = missed_tasks
        self.state["last_scheduled_time"] = current_time.isoformat()
        self._save_state()

        return missed_tasks

    def _get_current_cycle_range(self, current_time: datetime) -> tuple:
        """计算当前时间所属的日循环周期范围 [cycle_start, cycle_end]"""
        tz = ZoneInfo("Asia/Shanghai")
        # 周期边界 attach +08:00，避免与 parse_iso_aware 产生的 aware 时间比较时抛 TypeError
        now_time = current_time.time().replace(tzinfo=None)
        today = current_time.date()

        if now_time >= DATA_FETCH_TIME:
            cycle_start = datetime.combine(today, DATA_FETCH_TIME, tzinfo=tz)
            cycle_end = datetime.combine(today + timedelta(days=1), SEND_REPORT_TIME, tzinfo=tz)
        else:
            cycle_start = datetime.combine(today - timedelta(days=1), DATA_FETCH_TIME, tzinfo=tz)
            cycle_end = datetime.combine(today, SEND_REPORT_TIME, tzinfo=tz)

        return cycle_start, cycle_end

    def get_missed_tasks(self) -> list[str]:
        return self.state.get("missed_tasks", [])

    def should_catchup_task(self, task_name: str) -> bool:
        if not self.is_in_time_window():
            return False

        if task_name not in self.state["tasks"]:
            return False

        task = self.state["tasks"][task_name]
        task_status = task.get("status")

        # 检查是否需要补执行：
        # 1. 标记为错过的任务
        # 2. 状态为 pending 的任务
        if not (task.get("is_missed", False) or task_status == "pending"):
            return False

        # 【关键修复】检查任务的预定执行时间是否已到（从配置文件动态加载，与schedule定时器一致）
        # 避免在凌晨补执行预定在晚间的任务（如 06:53 补执行 20:00 的 pre_sale_prediction）
        if not self._is_task_scheduled_time_reached(task_name):
            scheduled_t = self._task_scheduled_times.get(task_name)
            logger.info(
                f"[WorkflowOrchestrator] 任务 {task_name} 预定时间 {scheduled_t} 未到，跳过补执行（将按日循环日程在预定时间由schedule定时器触发）"
            )
            return False

        if not self.can_start_task(task_name):
            return False

        current_task = self.state["current_task"]
        if current_task is not None:
            current_status = self.get_task_status(current_task)
            if current_status == TaskStatus.IN_PROGRESS.value:
                return False

        return True

    def get_catchup_candidates(self) -> list[str]:
        candidates = []
        for task_name in self.task_order:
            if self.should_catchup_task(task_name):
                candidates.append(task_name)
        return candidates

    def mark_task_catchup_started(self, task_name: str) -> bool:
        if task_name in self.state["tasks"]:
            self.state["tasks"][task_name]["is_missed"] = False
            self.state["tasks"][task_name]["last_executed_time"] = now_utc8().isoformat()
            if task_name in self.state["missed_tasks"]:
                self.state["missed_tasks"].remove(task_name)
            self._save_state()
            logger.info(f"[WorkflowOrchestrator] 补执行任务已启动: {task_name}")
            return True
        return False

    def clear_missed_tasks(self):
        self.state["missed_tasks"] = []
        for task_name in self.task_order:
            self.state["tasks"][task_name]["is_missed"] = False
        self._save_state()
        logger.info("[WorkflowOrchestrator] 已清除所有错过任务标记")
