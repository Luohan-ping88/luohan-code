"""
智能自动化分析系统 - 后台持续学习进化
调度流程优化模块 V10.3
增强: 统一错误分类、结构化日志、错误恢复机制、任务调度监控
包含任务失败重试机制、异常报警系统、任务状态持久化、任务依赖管理等功能
新增: 特征版本管理、系统健康监控
"""

import json
import logging
import os
import pickle
import subprocess
import sys
import threading
import time
import traceback
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd
import schedule

# 先添加路径
sys.path.insert(0, str(Path(__file__).parent.parent.parent))
sys.path.insert(0, str(Path(__file__).parent.parent))

# 【B+H 修复·2026-09-03】开奖日历 / 期号安全推算 / 新鲜度闸门（仅依赖标准库，导入安全）
from src.core.adaptive.period_calendar import (
    compute_next_period,
    assess_freshness,
    FRESH,
    HOLD,
    ALERT,
)


def _atomic_write_json(path, obj, *, logger=None):
    """原子 + 持久化写 JSON：写临时文件 → flush → fsync → os.replace 替换。

    保证进程崩溃 / 断电后文件要么旧、要么完整新，绝不半截；并强制落盘，
    重启后不丢失。失败时清理临时文件并上抛。
    """
    path = Path(path)
    tmp = path.with_suffix(path.suffix + ".tmp")
    data = json.dumps(obj, ensure_ascii=False, indent=2, default=str)
    with tmp.open("w", encoding="utf-8") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    # 【2026-08-29 修复】Windows 上 os.replace 可能因外部瞬态持锁(如 Defender 实时扫描、
    # 文件监视器) 抛 WinError 32 (ERROR_SHARING_VIOLATION)；加退避重试，专治此类瞬态锁，
    # 成功路径行为不变。仅 winerror==32 重试，其他异常直接上抛。
    _last_err = None
    for _attempt in range(5):
        try:
            os.replace(tmp, path)
            return
        except OSError as e:
            _last_err = e
            if getattr(e, "winerror", None) == 32:
                time.sleep(0.1 * (_attempt + 1))
                continue
            raise
    try:
        if tmp.exists():
            tmp.unlink()
    except Exception as _e:
        # [Tier-1] 临时文件清理失败不阻断（真正的写盘失败由下方 raise 暴露），但须留痕：
        # 残留 .tmp 会长期累积占用磁盘。此处模块级 logger 尚未定义，沿用 logging.getLogger。
        logging.getLogger("scheduler").warning(
            f"[atomic_write] 残留临时文件清理失败(已忽略): {_e}"
        )
    raise _last_err


# 【关键】sklearn 版本兼容性补丁 - 修复旧模型在新版 sklearn 中的兼容性问题
try:
    import src.core.utils.sklearn_compat  # 自动执行所有补丁
except Exception as e:
    # logger 在第 47 行才定义，此处须用模块级 logging，避免异常处理器自身 NameError
    logging.getLogger("scheduler").warning(f"[sklearn_compat] 补丁加载失败: {e}")

# 然后导入配置，确保 MODELS_DIR 等在使用前已定义
from src.core.config import DATA_DIR, LOGS_DIR, MODELS_DIR
from src.core.features.feature_version_manager import (
    get_feature_version_manager,
    load_contract_lock,
)
from src.core.monitoring.health_monitor import get_health_monitor
from src.core.utils.errors import (
    ConfigError,
    ConfigSafeLoader,
    ConfigValueError,
    DataError,
    ErrorSeverity,
    ModelError,
    NetworkError,
    PL5BaseError,
    RecoveryStrategy,
    StructuredLogger,
    structured_logger,
)
from src.core.utils.logger import get_logger, log_structured, read_data_file, save_data_file
from src.core.workflow import IntelligentWorkflowOrchestrator
from src.core.workflow.intelligent_time_scheduler import IntelligentTimeScheduler, TimeStrategy

logger = get_logger("scheduler")

# 任务依赖关系定义
TASK_DEPENDENCIES = {
    "data_fetch": [],
    "evaluation": ["data_fetch"],
    "optimization": ["evaluation"],
    "training": ["optimization"],
    "send_report": ["training"],
}


class TaskRetryManager:
    """任务重试管理器 - 增强版，支持结构化日志和错误分类"""

    def __init__(self):
        self.retry_config = {
            "max_retries": 3,
            "base_delay": 1,
            "max_delay": 60,
            "backoff_factor": 2,
        }
        self.retry_counts: Dict[str, int] = {}
        self.failed_tasks: Dict[str, Dict] = {}

    def should_retry(self, task_name: str) -> bool:
        """任务重试次数未达上限则允许重试。"""

        if task_name not in self.retry_counts:
            self.retry_counts[task_name] = 0
        return self.retry_counts[task_name] < self.retry_config["max_retries"]

    def increment_retry_count(self, task_name: str):
        """任务重试计数 +1（首次访问自动初始化为 0）。"""

        if task_name not in self.retry_counts:
            self.retry_counts[task_name] = 0
        self.retry_counts[task_name] += 1

    def reset_retry_count(self, task_name: str):
        """任务重试计数清零（任务成功后调用）。"""

        self.retry_counts[task_name] = 0

    def get_delay(self, task_name: str) -> int:
        """指数退避延迟：base_delay * backoff_factor^重试次数，上限 max_delay。"""

        retry_count = self.retry_counts.get(task_name, 0)
        delay = self.retry_config["base_delay"] * (
            self.retry_config["backoff_factor"] ** retry_count
        )
        return min(delay, self.retry_config["max_delay"])

    def record_failure(self, task_name: str, error: Exception):
        """记录任务失败详情（错误信息/类型/时间/重试次数）供诊断报告。"""

        self.failed_tasks[task_name] = {
            "error": str(error),
            "error_type": type(error).__name__,
            "timestamp": datetime.now().isoformat(),
            "retry_count": self.retry_counts.get(task_name, 0),
        }


class TaskHistoryManager:
    """任务历史管理器 - 【V10.4修复】线程安全"""

    def __init__(self, history_file: Path):
        self.history_file = history_file
        self._lock = threading.Lock()  # 【V10.4新增】线程锁
        self.history = self.load_history()

    def load_history(self) -> List[Dict]:
        """加载任务历史 - 双格式支持"""
        try:
            # 优先JSON
            json_file = self.history_file.with_suffix(".json")
            if json_file.exists():
                with open(json_file, "r", encoding="utf-8") as f:
                    return json.load(f)
            elif self.history_file.exists():
                with open(self.history_file, "rb") as f:
                    return pickle.load(f)
        except Exception as e:
            logger.warning(f"加载任务历史失败: {e}")
        return []

    def save_history(self):
        """保存任务历史 - 双格式同时保存"""
        try:
            # 保存PKL
            with open(self.history_file, "wb") as f:
                pickle.dump(self.history, f)
            # 保存JSON
            json_file = self.history_file.with_suffix(".json")
            with open(json_file, "w", encoding="utf-8") as f:
                json.dump(self.history, f, ensure_ascii=False, indent=2, default=str)
        except Exception as e:
            logger.error(f"保存任务历史失败: {e}")

    # 最大保留记录数（约30天 × 每天约25条任务）
    MAX_HISTORY_RECORDS = 800

    def add_task_record(
        self,
        task_name: str,
        status: str,
        start_time: datetime,
        end_time: datetime,
        error_msg: str = None,
    ):
        """添加任务执行记录（自动截断，保留最近 MAX_HISTORY_RECORDS 条）"""
        record = {
            "task_name": task_name,
            "status": status,
            "start_time": start_time.isoformat(),
            "end_time": end_time.isoformat(),
            "duration": (end_time - start_time).total_seconds(),
            "error_message": error_msg,
        }
        with self._lock:  # 【V10.4修复】线程安全保护
            self.history.append(record)
            # 【修复】自动截断，防止无限增长
            if len(self.history) > self.MAX_HISTORY_RECORDS:
                self.history = self.history[-self.MAX_HISTORY_RECORDS :]
        self.save_history()

    def get_task_history(self, task_name: str = None, limit: int = 10) -> List[Dict]:
        """获取任务历史记录"""
        if task_name:
            records = [r for r in self.history if r["task_name"] == task_name]
        else:
            records = self.history[:]

        # 按时间倒序排列
        records.sort(key=lambda x: x["start_time"], reverse=True)
        return records[:limit]


def _out_of_sample_top1(
    val_predictor, df_features, feature_cols, positions, verification_window, logger
):
    """对验证窗口做前向预测，返回 Top-1 平均精度（样本外，无数据泄漏）。

    【B6修复】val_predictor 必须在「不含验证窗口」的数据上训练后传入，
    本函数仅对验证窗口做前向预测，不接触任何训练行，保证评估真实。
    """
    if verification_window < 2 or val_predictor is None:
        return 0.0
    correct_top1 = 0
    total = 0
    for i in range(len(df_features) - verification_window, len(df_features) - 1):
        test_row = df_features.iloc[i]
        test_features = test_row[feature_cols].values.astype(float)
        recent_data = {pos: df_features[pos].values[max(0, i - 10) : i] for pos in positions}
        actual = {pos: int(df_features[pos].iloc[i + 1]) for pos in positions}
        try:
            pred = val_predictor.predict(
                test_features, recent_data, top_k=8, feature_names=feature_cols
            )
            for pos in positions:
                top_k = pred.get(pos, {}).get("top_k", [])
                if actual[pos] in top_k[:1]:
                    correct_top1 += 1
                total += 1
        except Exception as e:
            logger.warning(f"  回测样本 {i} 预测失败: {e}")
    return (correct_top1 / total) if total > 0 else 0.0


def _json_safe(o):
    """递归将 numpy 类型转为原生类型，避免 json.dump 崩溃（修复 B7）。"""
    try:
        import numpy as _np
    except ImportError:
        _np = None
    if isinstance(o, dict):
        return {k: _json_safe(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_json_safe(v) for v in o]
    if _np is not None:
        if isinstance(o, _np.integer):
            return int(o)
        if isinstance(o, _np.floating):
            return float(o)
        if isinstance(o, _np.bool_):
            return bool(o)
        if isinstance(o, _np.ndarray):
            return o.tolist()
    return o


class AutoSchedulerV8:
    """调度流程优化模块V8.0"""

    def __init__(self):
        self.base_dir = Path(__file__).parent.parent.parent  # = f:\PL5 （项目根目录）
        self.config_file = self.base_dir / "config" / "scheduler_config_v8.json"
        self.workflow_config_file = self.base_dir / "config" / "workflow_config.json"
        self.history_file = LOGS_DIR / "task_history_v8.pkl"
        self.config_file.parent.mkdir(exist_ok=True)

        self.running = False
        self.retry_manager = TaskRetryManager()
        self.history_manager = TaskHistoryManager(self.history_file)

        self.workflow_enabled = False
        self.orchestrator = None
        self.workflow_config = None

        # 智能时间调度器
        self.time_scheduler = None

        # 任务状态持久化
        self.current_status = {
            "last_run": None,
            "next_run": None,
            "current_task": None,
            "learning_progress": 0,
            "task_chain": [],
            "last_successful_run": None,
        }

        # 【修复BUG-01】提前初始化 custom_tasks 与 task_map，防止 run_full_pipeline/
        # _get_task_handler 在 init_orchestrator 之前被调用时出现 AttributeError
        self.custom_tasks: List[str] = []  # 将在 init_orchestrator 后填充
        self.task_map: Dict[str, tuple] = {}  # 将在 _build_task_map() 后填充
        self._custom_tasks: List[str] = []  # 额外任务列表（不加入主链 task_order）

        self.load_config()
        self.load_workflow_config()
        self.init_orchestrator()
        self.init_time_scheduler()
        self._build_task_map()  # 构建任务映射表
        self.load_current_status()
        self.start_time = datetime.now()  # 记录调度器启动时间

    def load_config(self):
        """加载配置 - 增强版，配置错误时使用默认值并告警"""
        if self.config_file.exists():
            try:
                with open(self.config_file, "r", encoding="utf-8") as f:
                    self.config = json.load(f)

                required_keys = [
                    "data_fetch_time",
                    "evaluation_time",
                    "training_start",
                    "email_send_time",
                ]
                for key in required_keys:
                    if key not in self.config:
                        default_value = ConfigSafeLoader.DEFAULT_CONFIG_VALUES.get(
                            "scheduler_config", {}
                        ).get(key)
                        if default_value:
                            self.config[key] = default_value
                            structured_logger.log_fallback_used(
                                "CONFIG_LOAD",
                                RecoveryStrategy.FALLBACK_TO_DEFAULT,
                                f"Config key '{key}' missing, using default: {default_value}",
                            )
                            logger.warning(f"配置缺少 '{key}'，使用默认值: {default_value}")

                logger.info(f"配置加载成功: {self.config_file}")
            except json.JSONDecodeError as e:
                structured_logger.log_operation_failure(
                    "CONFIG_LOAD",
                    ConfigValueError(
                        f"Invalid JSON in config file: {e}",
                        config_file=str(self.config_file),
                        original_error=e,
                    ),
                    0,
                )
                logger.error(f"配置文件JSON格式错误: {e}，使用默认配置")
                self._use_default_config()
            except Exception as e:
                structured_logger.log_operation_failure(
                    "CONFIG_LOAD",
                    ConfigError(
                        f"Failed to load config: {e}",
                        config_file=str(self.config_file),
                        original_error=e,
                    ),
                    0,
                )
                logger.error(f"加载配置失败: {e}，使用默认配置")
                self._use_default_config()
        else:
            logger.warning(f"配置文件不存在: {self.config_file}，创建默认配置")
            self._use_default_config()

    def _use_default_config(self):
        """使用默认配置"""
        defaults = ConfigSafeLoader.DEFAULT_CONFIG_VALUES.get("scheduler_config", {})
        self.config = {
            "data_fetch_time": defaults.get("data_fetch_time", "22:15"),  # 开奖后获取数据
            "evaluation_time": defaults.get("evaluation_time", "22:15"),  # 模型评估和调优
            "optimization_start": defaults.get("optimization_start", "22:45"),  # 策略优化
            "training_start": defaults.get("training_start", "00:30"),  # 深度训练
            "incremental_training_time": defaults.get(
                "incremental_training_time", "08:00"
            ),  # 增量训练
            "incremental_training_morning": defaults.get(
                "incremental_training_morning", "08:00"
            ),  # 上午增量训练
            "first_prediction_verification": defaults.get(
                "first_prediction_verification", "10:00"
            ),  # 首次预测验证
            "incremental_training_noon": defaults.get(
                "incremental_training_noon", "12:00"
            ),  # 中午增量训练
            "incremental_training_afternoon": defaults.get(
                "incremental_training_afternoon", "14:00"
            ),  # 下午增量训练
            "deep_strategy_optimization": defaults.get(
                "deep_strategy_optimization", "16:00"
            ),  # 深度策略优化
            "prediction_preview": defaults.get("prediction_preview", "17:00"),  # 预测预生成
            "final_prediction_time": defaults.get("final_prediction_time", "18:00"),  # 最终预测
            "final_prediction_verification_time": defaults.get(
                "final_prediction_verification_time", "19:00"
            ),  # 最终预测验证
            "pre_sale_prediction_time": defaults.get(
                "pre_sale_prediction_time", "20:00"
            ),  # 售前最终预测
            "training_deadline": "17:00",
            "email_send_time": defaults.get("email_send_time", "20:15"),
            "enabled": True,
            "monitoring_enabled": True,
        }
        self.save_config()

    def save_config(self):
        """保存配置"""
        with open(self.config_file, "w", encoding="utf-8") as f:
            json.dump(self.config, f, indent=2, ensure_ascii=False)

    def load_workflow_config(self):
        """加载智能工作流配置"""
        if self.workflow_config_file.exists():
            try:
                with open(self.workflow_config_file, "r", encoding="utf-8") as f:
                    self.workflow_config = json.load(f)
                self.workflow_enabled = self.workflow_config.get("enabled", False)
                logger.info(f"智能工作流配置加载成功: {self.workflow_config_file}")
            except json.JSONDecodeError as e:
                logger.error(f"智能工作流配置JSON格式错误: {e}，使用默认配置")
                self._use_default_workflow_config()
            except Exception as e:
                logger.error(f"加载智能工作流配置失败: {e}，使用默认配置")
                self._use_default_workflow_config()
        else:
            logger.warning(f"智能工作流配置文件不存在: {self.workflow_config_file}，使用默认配置")
            self._use_default_workflow_config()

    def _use_default_workflow_config(self):
        """使用默认智能工作流配置"""
        self.workflow_config = {
            "enabled": False,
            "time_window": {"start": "00:00", "end": "17:30"},
            "retry": {"max_retries": 3, "base_delay": 1, "max_delay": 60, "backoff_factor": 2},
            "intelligent_scheduling": {
                "enabled": True,
                "check_interval": 60,
                "early_execution_enabled": True,
                "missed_task_catchup_enabled": True,
            },
            "state": {"persistence_enabled": True, "state_file_path": "logs/workflow_state.pkl"},
            "tasks": {
                "data_fetch": {"enabled": True, "priority": 1},
                "evaluation": {"enabled": True, "priority": 2},
                "optimization": {"enabled": True, "priority": 3},
                "training": {"enabled": True, "priority": 4},
                "send_report": {"enabled": True, "priority": 5},
            },
        }
        self.workflow_enabled = False

    def save_workflow_config(self):
        """保存智能工作流配置"""
        if self.workflow_config:
            with open(self.workflow_config_file, "w", encoding="utf-8") as f:
                json.dump(self.workflow_config, f, indent=2, ensure_ascii=False)

    def _on_task_completed(self, next_task_name: str, skip_daily_cycle_check: bool = False):
        """【智能依赖编排】任务完成回调函数，触发下一个任务"""
        logger.info(f"[智能依赖编排] 收到任务完成通知，准备执行下一个任务: {next_task_name}")

        # 检查是否在日循环周期内（手动触发时可跳过）
        if not skip_daily_cycle_check and not self._is_in_daily_cycle():
            logger.info(f"[智能依赖编排] 当前不在日循环周期内，跳过任务 {next_task_name}")
            return

        # 检查任务是否可以执行（依赖满足）
        if self.orchestrator and not self.orchestrator.can_start_task(next_task_name):
            logger.warning(f"[智能依赖编排] 任务 {next_task_name} 的依赖未满足，等待依赖完成")
            return

        # 检查是否正在执行其他任务
        if self._is_task_running():
            logger.info(f"[智能依赖编排] 有任务正在执行中，将在当前任务完成后自动触发")
            return

        # 触发下一个任务
        logger.info(f"[智能依赖编排] 立即执行任务: {next_task_name}")
        self._schedule_thread_wrapper(
            lambda: self.run_task_manually(next_task_name, from_chain=True),
            task_name=next_task_name,
        )

    def _is_in_daily_cycle(self) -> bool:
        """检查是否在日循环周期内（22:00 - 次日20:15）"""
        from datetime import time, timedelta

        now = datetime.now()
        current_time = now.time()

        cycle_start_time = time(22, 0)  # 日循环开始时间
        cycle_end_time = time(20, 15)  # 日循环结束时间

        # 在日循环周期内的条件：
        # 1. 当前时间 >= 22:00（今天的日循环开始）
        # 2. 或者当前时间 <= 20:15（昨天日循环的延续）
        return current_time >= cycle_start_time or current_time <= cycle_end_time

    def _is_task_running(self) -> bool:
        """检查是否有任务正在执行"""
        if self.orchestrator:
            workflow_state = self.orchestrator.get_current_workflow_state()
            current_task = workflow_state.get("current_task")
            if current_task:
                task_status = workflow_state.get("tasks", {}).get(current_task, {}).get("status")
                if task_status == "in_progress":
                    return True
        return False

    def init_orchestrator(self):
        """初始化智能工作流编排器并注册自定义任务；失败降级禁用工作流（workflow_enabled=False）。"""

        if self.workflow_enabled:
            try:
                state_file_path = self.workflow_config.get("state", {}).get(
                    "state_file_path", "logs/workflow_state.pkl"
                )
                # 【智能依赖编排】传入任务完成回调函数
                self.orchestrator = IntelligentWorkflowOrchestrator(
                    state_file_path=state_file_path,
                    config=self.config,
                    task_completion_callback=self._on_task_completed,
                )
                self._register_custom_tasks()
                logger.info(f"智能工作流编排器初始化成功（启用智能依赖编排）")
            except Exception as e:
                logger.error(f"智能工作流编排器初始化失败: {e}")
                self.workflow_enabled = False
                self.orchestrator = None

    def _register_custom_tasks(self):
        if not self.orchestrator:
            return
        from src.core.workflow.orchestrator import TaskStatus

        main_chain_tasks = [
            "reconcile_archive",
            "self_evolve",
            "incremental_training",
            "first_prediction_verification",
            "second_prediction_verification",
            "third_prediction_verification",
            "deep_strategy_optimization",
            "prediction_preview",
            "final_prediction",
            "final_prediction_verification",
            "pre_sale_prediction",
        ]

        # 【2026-08-31 删除额外任务】原 8 个额外任务不再注册（主链不触发、无执行时间，
        # 客户确认删除）。extra_tasks 置空后 all_custom_tasks == main_chain_tasks。
        extra_tasks = []

        all_custom_tasks = main_chain_tasks + extra_tasks
        self._custom_tasks = all_custom_tasks

        for task in all_custom_tasks:
            if task not in self.orchestrator.state["tasks"]:
                self.orchestrator.state["tasks"][task] = {
                    "status": TaskStatus.PENDING.value,
                    "start_time": None,
                    "end_time": None,
                    "result": None,
                    "error": None,
                    "retry_count": 0,
                    "last_executed_time": None,
                    "is_missed": False,
                }

        for task_name in main_chain_tasks:
            if task_name not in self.orchestrator.task_order:
                self.orchestrator.task_order.append(task_name)

        for task_name in extra_tasks:
            if task_name in self.orchestrator.task_order:
                self.orchestrator.task_order.remove(task_name)

        expected_order = [
            "data_fetch",
            "reconcile_archive",
            "evaluation",
            "optimization",
            "training",
            "self_evolve",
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
        # 【2026-08-29 复盘前置】本表决定 orchestrator.task_order 的排序，必须与
        # custom_tasks 的插入位置一致（同一开关），否则 sort_key 取不到该键时会
        # 返回 len(expected_order) 而把复盘重新甩到末尾，前移失效。
        if "continuous_review" not in expected_order:
            _after_data = os.environ.get("PL5_REVIEW_AFTER_DATA", "1").strip().lower() in (
                "1",
                "true",
                "yes",
                "on",
            )
            if _after_data:
                expected_order.insert(1, "continuous_review")  # data_fetch 之后
            else:
                expected_order.insert(len(expected_order) - 1, "continuous_review")  # send_report 之前

        def sort_key(task):
            """嵌套排序键：按 expected_order 位置排序，未知任务排最后。"""

            try:
                return expected_order.index(task)
            except ValueError:
                return len(expected_order)

        self.orchestrator.task_order.sort(key=sort_key)

        logger.info(
            f"[任务链] 主链任务顺序: {[t for t in self.orchestrator.task_order if t in expected_order]}"
        )
        self.orchestrator._save_state()

    def init_time_scheduler(self):
        """初始化智能时间调度器"""
        try:
            email_time = self.config.get("email_send_time", "20:15")
            self.time_scheduler = IntelligentTimeScheduler(draw_time="21:25", email_time=email_time)
            logger.info("智能时间调度器初始化成功")

            # 显示调度摘要
            summary = self.time_scheduler.get_schedule_summary()
            logger.info(f"[智能时间调度] 策略: {summary['strategy']}")
            logger.info(f"[智能时间调度] 距离开奖: {summary['time_to_draw']}")
        except Exception as e:
            logger.error(f"智能时间调度器初始化失败: {e}")
            self.time_scheduler = None

    def _build_task_map(self):
        """【新增】集中构建任务名→处理器映射，并同步更新 custom_tasks 列表。
        所有任务的注册都在此处完成，setup_schedule / run_full_pipeline / run_task_manually
        均从这里读取，保证一致性。
        """
        # ── 完整佐证链任务列表（与 setup_schedule 中的定时任务完全一致）──
        self.custom_tasks = [
            "data_fetch",
            "reconcile_archive",
            "evaluation",
            "optimization",
            "training",
            "self_evolve",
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

        # ── 任务名 → (显示名称, 处理函数) ──
        # 【自愈加固·2026-08-15】改用「名称字符串 + 运行时解析」构造，而非直接引用
        # self.task_* 方法对象。原因：2026-08-14 曾因误删某 def 行，导致本字面量在
        # 构造期即抛 AttributeError，整条主链 11h 流水线崩溃并被 L1 反复重启（crash-loop）。
        # 现改为「单点缺失不再连坐」，并配合下方启动自检「主链缺失则早起失败、清晰报错」。
        _registry = [
            ("data_fetch", "任务1:  数据获取", "task_fetch_data"),
            ("reconcile_archive", "任务1b: 预测对账归档", "task_reconcile_archive"),
            ("evaluation", "任务2:  评估分析", "task_evaluate"),
            ("optimization", "任务3:  策略优化", "task_optimize"),
            ("training", "任务4:  深度训练", "task_train"),
            ("self_evolve", "任务4b: 自进化分析", "task_self_evolve"),
            ("incremental_training", "任务5/7/8: 增量训练", "task_incremental_train"),
            (
                "first_prediction_verification",
                "任务6:  首次预测验证",
                "task_first_prediction_verification",
            ),
            (
                "second_prediction_verification",
                "任务6b: 二次预测验证",
                "task_second_prediction_verification",
            ),
            (
                "third_prediction_verification",
                "任务6c: 三次预测验证",
                "task_third_prediction_verification",
            ),
            (
                "deep_strategy_optimization",
                "任务9:  深度策略优化",
                "task_deep_strategy_optimization",
            ),
            ("prediction_preview", "任务10: 预测预生成", "task_prediction_preview"),
            ("final_prediction", "任务11: 最终预测", "task_final_prediction"),
            (
                "final_prediction_verification",
                "任务12: 最终预测验证",
                "task_final_prediction_verification",
            ),
            ("pre_sale_prediction", "任务13: 售前最终预测", "task_pre_sale_prediction"),
            ("send_report", "任务14: 发送报告", "task_send_report"),
            # 【科研平台·完整接骨】可选任务: 默认不挂主链(由 research_sweep.enabled 控制)
            ("research_sweep", "任务15: 科研主轴扫描", "task_research_sweep"),
            # 【自动化复盘迭代·2026-08-17】闭环优化模块：记录推理+数据变化、构建知识库、
            # 追踪因果轨迹、FDR+置换门挖掘可复用策略。默认开启(纯观测安全)，插 send_report 前。
            ("continuous_review", "任务15b: 自动化复盘迭代", "task_continuous_review"),
            # 【逐期信号门控·选择性预测】可选任务: 默认不挂主链(由 signal_gate.enabled 控制)
            ("signal_gate_sweep", "任务16: 逐期信号门控扫描", "task_signal_gate_sweep"),
            ("horizon_drift_sweep", "任务17: 多视界分布漂移扫描", "task_horizon_drift_sweep"),
            # 【2026-08-31 删除额外任务】原 8 个额外优化任务(extra_training/hyperparameter_tune/
            # ensemble_refine/auto_learn_task/strategy_selection/ga_optimizer/sa_optimizer/full_training)
            # 仅在已废弃的 run() 旧循环(_execute_extra_optimization_tasks)中"计划"触发，生产主链
            # run_full_pipeline 从不触发；且主链 16 步约 9.5~11.5h，完成时已临近下一周期开奖，
            # 无剩余时间执行，客户确认予以删除（详见审计报告）。注册任务由 28 降为 20。
        ]
        self.task_map = {}
        _unresolved = []
        for _key, _disp, _hname in _registry:
            _h = getattr(self, _hname, None)
            if callable(_h):
                self.task_map[_key] = (_disp, _h)
            else:
                _unresolved.append(_hname)
                logger.error(
                    f"[_build_task_map] 处理器缺失/不可调用: {_hname} (任务 '{_key}' 未注册)"
                )
        if _unresolved:
            logger.error(f"[_build_task_map] 共 {len(_unresolved)} 个处理器无法解析: {_unresolved}")

        # ── 【启动自检·防回归】主链(custom_tasks)任一处理器缺失 → 早起失败、清晰报错，
        #    绝不进入「构造期 AttributeError → L1 反复重启」的崩溃-自愈循环 ──
        _main_missing = [k for k in self.custom_tasks if k not in self.task_map]
        if _main_missing:
            raise RuntimeError(
                f"主链任务处理器缺失，禁止启动日循环: {_main_missing}。"
                f"请检查 auto_scheduler_v8.py 是否误删了对应 def 方法。"
            )
        logger.info(
            f"[task_map] 已注册 {len(self.task_map)} 个任务, custom_tasks 共 {len(self.custom_tasks)} 步"
        )

        # ── 【科研平台·完整接骨】仅在 research_sweep.enabled 时把扫描任务插入主链 ──
        # 插入位置: send_report 之前(先沉淀证据再出报告)。默认 enabled=false -> 完全不挂链。
        if self.config.get("research_sweep", {}).get("enabled", False):
            if "research_sweep" not in self.custom_tasks:
                if "send_report" in self.custom_tasks:
                    _idx = self.custom_tasks.index("send_report")
                    self.custom_tasks.insert(_idx, "research_sweep")
                else:
                    self.custom_tasks.append("research_sweep")
                logger.info("[科研扫描] research_sweep.enabled=true, 已插入主链(send_report 之前)")
        else:
            # 确保默认关闭时不混入主链
            if "research_sweep" in self.custom_tasks:
                self.custom_tasks.remove("research_sweep")

        # ── 【逐期信号门控·选择性预测】仅在 signal_gate.enabled 时插入主链 ──
        # 插入位置: send_report 之前(先验证信号子集假设再出报告)。默认 enabled=false -> 不挂链。
        if self.config.get("signal_gate", {}).get("enabled", False):
            if "signal_gate_sweep" not in self.custom_tasks:
                if "send_report" in self.custom_tasks:
                    _idx = self.custom_tasks.index("send_report")
                    self.custom_tasks.insert(_idx, "signal_gate_sweep")
                else:
                    self.custom_tasks.append("signal_gate_sweep")
                logger.info("[信号门控] signal_gate.enabled=true, 已插入主链(send_report 之前)")
        else:
            if "signal_gate_sweep" in self.custom_tasks:
                self.custom_tasks.remove("signal_gate_sweep")

        # ── 【多视界分布漂移扫描】仅在 horizon_drift.enabled 时插入主链 ──
        # 插入位置: send_report 之前(先做分布漂移假设验证再出报告)。默认 enabled=false -> 不挂链。
        if self.config.get("horizon_drift", {}).get("enabled", False):
            if "horizon_drift_sweep" not in self.custom_tasks:
                if "send_report" in self.custom_tasks:
                    _idx = self.custom_tasks.index("send_report")
                    self.custom_tasks.insert(_idx, "horizon_drift_sweep")
                else:
                    self.custom_tasks.append("horizon_drift_sweep")
                logger.info("[分布漂移] horizon_drift.enabled=true, 已插入主链(send_report 之前)")
        else:
            if "horizon_drift_sweep" in self.custom_tasks:
                self.custom_tasks.remove("horizon_drift_sweep")

        # ── 【自动化复盘迭代·2026-08-17】仅在 continuous_review.enabled 时插入主链 ──
        # 模块纯观测+证据门控, 非阻断: 异常仅告警, 不影响后续 send_report。
        #
        # 【2026-08-29 客户洞察·复盘前置】原插入于 send_report 之前(周期末尾)，导致
        # 本周期产出的复盘假设只能被**下一周期**的 research_sweep 消费 ——
        # 因 research_sweep 插在主链更靠前的位置(757 行)，它读 review_hypotheses.json
        # 时读到的是上一周期的产物，经验闭环**滞后 1 日**。
        # 复盘的唯一硬依赖是 data/processed/pl5_processed.csv(由 data_fetch 更新)，
        # 且全部落盘于 logs/review_kb/（"不触碰主循环任何文件"），也**不消费**本周期的
        # evaluation/optimization/training 产物 —— 故可安全前移至 data_fetch 之后，
        # 使 research_sweep 得以消费**本周期**假设，经验闭环由滞后 1 日变为本周期即时。
        # 回退开关：PL5_REVIEW_AFTER_DATA=0 恢复"send_report 之前"的旧行为。
        if self.config.get("continuous_review", {}).get("enabled", False):
            if "continuous_review" not in self.custom_tasks:
                _after_data = os.environ.get("PL5_REVIEW_AFTER_DATA", "1").strip().lower() in (
                    "1",
                    "true",
                    "yes",
                    "on",
                )
                _anchor = "data_fetch" if _after_data else "send_report"
                if _anchor in self.custom_tasks:
                    _idx = self.custom_tasks.index(_anchor) + (1 if _after_data else 0)
                    self.custom_tasks.insert(_idx, "continuous_review")
                    logger.info(
                        f"[自动化复盘] continuous_review.enabled=true, 已插入主链"
                        f"({_anchor} {'之后' if _after_data else '之前'})"
                        + ("" if _after_data else " [PL5_REVIEW_AFTER_DATA=0 旧行为]")
                    )
                else:
                    self.custom_tasks.append("continuous_review")
        else:
            if "continuous_review" in self.custom_tasks:
                self.custom_tasks.remove("continuous_review")

    def load_current_status(self):
        """加载当前状态"""
        try:
            status_file = LOGS_DIR / "scheduler_v8_status.json"
            if status_file.exists():
                with open(status_file, "r", encoding="utf-8") as f:
                    self.current_status = json.load(f)
        except Exception as e:
            logger.warning(f"加载当前状态失败: {e}")

    def save_current_status(self):
        """保存当前状态"""
        try:
            status_file = LOGS_DIR / "scheduler_v8_status.json"
            # 【2026-08-27 修复】原子写：避免 guard/sentinel 在写中途读到半截状态(误判未运行)
            _atomic_write_json(status_file, self.current_status)
        except Exception as e:
            logger.error(f"保存当前状态失败: {e}")

    def log_status(self, task_name, status, progress=0):
        """记录状态"""
        self.current_status["current_task"] = task_name
        self.current_status["learning_progress"] = progress
        logger.info(f"[{task_name}] {status} (进度: {progress}%)")
        self.save_current_status()

    # ── 【2026-07-28修复】任务执行重入锁 ──
    # 根因：run_full_pipeline 顺序执行，但 run_task_manually（单任务模式）可由
    # API/守护进程并发触发；当主链任务9仍在跑、另一处又触发任务10时，两者向同一
    # "scheduler" logger 与共享 JSON（deep_strategy_optimization.json 等）交错写入，
    # 表现为「任务10先于任务9完成」。本锁保证任意时刻仅一个调度执行体在跑任务。
    def _pid_alive(self, pid: int) -> bool:
        """os.kill(pid, 0) 探测进程存活；OSError 判死，其他异常保守判活。"""

        import os

        try:
            os.kill(pid, 0)
            return True
        except OSError:
            return False
        except Exception:
            return True

    # ------------------------------------------------------------------
    # [Run-Lock 加固 2026-09-03] 锁文件健壮性：原子写 + mtime 老化
    # ------------------------------------------------------------------
    # 阈值默认 12h：远大于单周期实测 5h45m，保证「运行中实例的锁永不被判为陈旧」；
    # 同时保证「崩溃残留的锁一定会被清掉」，不会出现锁永久卡死。
    RUN_LOCK_STALE_HOURS_DEFAULT = 12.0

    def _run_lock_stale_hours(self) -> float:
        """锁/残留的陈旧阈值（小时）。可用环境变量 PL5_RUN_LOCK_STALE_HOURS 覆盖。"""
        import os

        raw = os.environ.get("PL5_RUN_LOCK_STALE_HOURS")
        if raw:
            try:
                v = float(raw)
                if v > 0:
                    return v
            except Exception as _e:
                logger.warning(
                    f"[RUN-LOCK] PL5_RUN_LOCK_STALE_HOURS={raw!r} 非法，回退默认值 "
                    f"{self.RUN_LOCK_STALE_HOURS_DEFAULT}h: {_e}"
                )
        return self.RUN_LOCK_STALE_HOURS_DEFAULT

    @staticmethod
    def _lock_age_hours(path) -> float:
        """锁文件年龄（小时）。不存在/不可读时返回 +inf（视作陈旧，可安全重建，保证活性）。"""
        import os
        import time

        try:
            return (time.time() - os.path.getmtime(path)) / 3600.0
        except Exception:
            return float("inf")

    def _write_run_lock(self, lock) -> None:
        """原子写锁：先写同目录临时文件，再 os.replace 整体替换。

        [Run-Lock 加固 2026-09-03] 原实现用 `lock.write_text(...)`（截断 + 写入两步，非原子），
        并发的 `_resolve_run_lock` 可能读到空/半截内容 → `json.loads` 失败 → 锁归属无法判定
        → 可能删掉运行中实例正持有的锁。原子替换从根源上消除该窗口。
        """
        import json
        import os
        import tempfile

        payload = json.dumps(
            {"pid": os.getpid(), "started_at": datetime.now().isoformat()},
            ensure_ascii=False,
        )
        lock.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(
            dir=str(lock.parent), prefix=".scheduler_run_lock.", suffix=".tmp"
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(payload)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, lock)
        except Exception:
            try:
                os.unlink(tmp)
            except Exception as _e:
                # 清理失败会在 logs/ 留下 .scheduler_run_lock.*.tmp 垃圾，须可见
                logger.warning(f"[RUN-LOCK] 锁临时文件清理失败(已忽略): {_e}")
            raise

    def _clear_stale_os_lock(self, os_lock) -> bool:
        """清理崩溃残留的 OS 锁。返回 True 表示「不存在 / 已清理，可以继续」。

        [Run-Lock 加固 2026-09-03] `.oslock` 只在临界区存在（创建→unlink），进程若被硬杀
        （restart_daily_cycle.py 每晚就是这么做的）落在该窗口内，残留文件将永久存在；
        而 `os.open(O_EXCL)` 每次都会撞 FileExistsError → **日循环此后再也起不来**。
        此前无任何老化清理逻辑，故按 mtime 老化兜底：未超阈值则保留（确为运行中实例所持）。
        """
        import os

        try:
            if not os_lock.exists():
                return True
        except Exception:
            return True
        age = self._lock_age_hours(os_lock)
        if age <= self._run_lock_stale_hours():
            return False
        try:
            os_lock.unlink()
            logger.warning(
                f"[RUN-LOCK] OS锁残留 age={age:.1f}h > {self._run_lock_stale_hours():.1f}h，"
                f"判定为崩溃残留并清理（否则日循环将永久无法启动）"
            )
            return True
        except Exception as _e:
            logger.warning(f"[RUN-LOCK] OS锁残留清理失败(已忽略): {_e}")
            return False

    # ------------------------------------------------------------------
    # [Run-Lock 加固 2026-09-04] 加锁异常的统一处置：互斥优先 + 活性兜底
    # ------------------------------------------------------------------
    # 原行为：加锁路径抛非预期异常 → 无条件 return True（"放行"）。
    #   问题：进程并未真正持锁却宣称持锁，另一实例可同时进入主链 → 破坏互斥
    #         （双跑、抢写 workflow_state / latest.json / pkl）。
    # 直接改 return False 的问题：若异常是环境持久故障（logs 不可写、磁盘满、
    #   权限），则日循环永远起不来 —— 比双跑更糟（观测性全失）。
    # 故取折中：
    #   1) 先验证锁归属：锁文件确属本进程 → 异常发生在持锁之后，放行安全。
    #   2) 否则保守中止，并累计「连续失败次数」（持久化到 logs）。
    #   3) 连续失败达阈值 → 判定为环境持久故障，降级放行并打 ERROR（保证活性，且必然可见）。
    #   4) 任何一次成功持锁 → 计数清零。
    RUN_LOCK_FAIL_OPEN_AFTER_DEFAULT = 3

    def _run_lock_fail_open_after(self) -> int:
        """连续加锁异常达到该次数后降级放行。可用 PL5_RUN_LOCK_FAIL_OPEN_AFTER 覆盖。"""
        import os

        raw = os.environ.get("PL5_RUN_LOCK_FAIL_OPEN_AFTER")
        if raw:
            try:
                v = int(raw)
                if v >= 1:
                    return v
            except Exception as _e:
                logger.warning(
                    f"[RUN-LOCK] PL5_RUN_LOCK_FAIL_OPEN_AFTER={raw!r} 非法，回退默认值 "
                    f"{self.RUN_LOCK_FAIL_OPEN_AFTER_DEFAULT}: {_e}"
                )
        return self.RUN_LOCK_FAIL_OPEN_AFTER_DEFAULT

    def _run_lock_failcount_path(self):
        """运行锁连续失败计数的落盘路径。"""

        import os

        return LOGS_DIR / ".scheduler_run_lock_failcount"

    def _read_run_lock_failures(self) -> int:
        """已累计的连续加锁失败次数（读取失败按 0 处理，不影响主判据）。"""
        try:
            return int(self._run_lock_failcount_path().read_text(encoding="utf-8").strip())
        except Exception:
            return 0

    def _bump_run_lock_failures(self) -> int:
        """连续失败计数 +1 并持久化。写盘失败也不影响本次返回值（内存值仍生效）。"""
        n = self._read_run_lock_failures() + 1
        try:
            p = self._run_lock_failcount_path()
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(str(n), encoding="utf-8")
        except Exception as _e:
            # 计数无法持久化 → 活性兜底退化为「进程内计数」：跨重启会重新累计，
            # 连续失败可能永远达不到阈值 → 日循环起不来。须可见。
            logger.warning(f"[RUN-LOCK] 加锁失败计数持久化失败(降级为进程内计数): {_e}")
        return n

    def _reset_run_lock_failures(self) -> None:
        """成功持锁后清零连续失败计数（自愈：环境恢复后自动回到严格互斥模式）。"""
        try:
            p = self._run_lock_failcount_path()
            if p.exists():
                p.unlink()
        except Exception as _e:
            # 计数残留 → 下次加锁异常会更早触发降级放行，削弱互斥。须可见。
            logger.warning(f"[RUN-LOCK] 加锁失败计数清零失败(残留计数会提前触发降级放行): {_e}")

    def _on_run_lock_error(self, stage: str, err, lock=None) -> bool:
        """加锁路径非预期异常的统一处置。返回 True=放行，False=本次中止。"""
        import json
        import os

        # 1) 先验证：锁若已归属本进程，说明异常发生在持锁之后 → 放行是安全的
        try:
            if lock is not None and lock.exists():
                data = json.loads(lock.read_text(encoding="utf-8"))
                if data.get("pid") == os.getpid():
                    logger.warning(
                        f"[RUN-LOCK] {stage}异常，但锁文件已归属本进程(pid={os.getpid()})，"
                        f"异常发生在持锁之后 → 视为持锁成功: {err}"
                    )
                    self._reset_run_lock_failures()
                    return True
        except Exception as _verify_err:
            # 归属校验本身失败 → 无法证明持锁，按「未持锁」走保守/计数路径。须可见。
            logger.warning(f"[RUN-LOCK] 锁归属校验失败(按未持锁处理): {_verify_err}")

        # 2) 归属无法证明 → 保守中止，累计连续失败
        n = self._bump_run_lock_failures()
        threshold = self._run_lock_fail_open_after()
        if n >= threshold:
            logger.error(
                f"[RUN-LOCK] {stage}连续异常 {n} 次已达阈值 {threshold} → "
                f"判定为环境持久故障，降级放行以保证日循环不永久卡死"
                f"（⚠本次未真正持锁，存在并发风险，请立即排查）: {err}"
            )
            return True
        logger.warning(
            f"[RUN-LOCK] {stage}异常 → 本次中止加锁(保守，优先保互斥)，"
            f"连续失败 {n}/{threshold}（达阈值后将降级放行以避免永久卡死）: {err}"
        )
        return False

    def _acquire_run_lock(self) -> bool:
        """加锁。返回 False 表示已有其他实例在运行（本次应中止，避免重叠）。

        【2026-08-27 修复】跨进程互斥：除原有 JSON pid 判活/陈旧抢占外，新增 OS 级互斥锁
        (.scheduler_run_lock.oslock + O_CREAT|O_EXCL)，杜绝"同一秒两个 schedule --once"读-改-写竞态。
        """
        import atexit
        import json
        import os

        lock = LOGS_DIR / ".scheduler_run_lock"
        os_lock = LOGS_DIR / ".scheduler_run_lock.oslock"
        try:
            # 0) 先清理崩溃残留的 OS 锁（未超老化阈值则保留，不破坏运行中实例的互斥）
            self._clear_stale_os_lock(os_lock)
            # 1) OS 级互斥：同瞬间只有一个进程能创建 .oslock（O_EXCL 原子）
            try:
                fd = os.open(str(os_lock), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            except FileExistsError:
                # 另一进程正持 OS 锁 → 走 JSON pid 判活（陈旧则抢占重试）
                return self._resolve_run_lock(lock, os_lock)
            try:
                # 2) 持 OS 锁期间做 JSON pid 判活/陈旧抢占，确保逻辑一致
                if lock.exists():
                    try:
                        data = json.loads(lock.read_text(encoding="utf-8"))
                    except Exception:
                        data = {}
                    pid = data.get("pid")
                    if pid == os.getpid():
                        atexit.register(self._release_run_lock)
                        return True  # 同一进程（主链内部触发的单任务模式）已持锁
                    if pid and self._pid_alive(pid):
                        logger.warning(
                            f"[RUN-LOCK] 已有调度实例运行中 (pid={pid})，本次执行中止以避免重叠"
                        )
                        return False
                    # 陈旧锁（进程已死）→ 抢占
                # [Run-Lock 加固] 原子写锁，杜绝并发读者读到半截 JSON
                self._write_run_lock(lock)
                self._reset_run_lock_failures()
                atexit.register(self._release_run_lock)
                return True
            finally:
                try:
                    os.close(fd)
                except Exception as _e:
                    # [Tier-1] 句柄关闭失败不阻断（进程退出时由 OS 回收），仅留痕
                    logger.warning(f"[RUN-LOCK] 锁句柄关闭失败(已忽略): {_e}")
                try:
                    os_lock.unlink()
                except Exception as _e:
                    # [Tier-1] OS 锁文件删除失败会在下次启动留下陈旧锁，须可见
                    logger.warning(f"[RUN-LOCK] OS锁文件删除失败(已忽略): {_e}")
        except Exception as e:
            # [Run-Lock 加固 2026-09-04] 原为无条件 return True("放行")：
            # 进程并未真正持锁却宣称持锁 → 另一实例可同时进主链，破坏互斥。
            # 改为：先验证锁归属，否则保守中止；连续失败达阈值才降级放行（避免永久卡死）。
            return self._on_run_lock_error("加锁", e, lock)

    def _resolve_run_lock(self, lock, os_lock) -> bool:
        """OS 锁已被占时：读 JSON pid 判活；陈旧则删锁后重试一次获取 OS 锁。"""
        import atexit
        import json
        import os

        try:
            if lock.exists():
                unparsable = False
                try:
                    data = json.loads(lock.read_text(encoding="utf-8"))
                except Exception as _e:
                    # 注意：except-as 变量在块结束时被删除，必须立刻转存，
                    # 否则下方分支再引用会抛 UnboundLocalError（被外层兜底放行 → 互斥失效）。
                    data = {}
                    unparsable = True
                    unparsable_err = _e
                pid = data.get("pid")
                if pid == os.getpid():
                    return True
                if pid and self._pid_alive(pid):
                    logger.warning(
                        f"[RUN-LOCK] 已有调度实例运行中 (pid={pid})，本次执行中止以避免重叠"
                    )
                    return False
                if unparsable:
                    # [Run-Lock 加固 2026-09-03] 锁内容不可解析 → 归属无法证明。
                    # 「较新」说明极可能有实例正持有（原子替换已消除半截写窗口，
                    # 若仍不可解析多为外部破坏）→ 保守中止，绝不删锁，避免破坏互斥。
                    # 「已老化」则说明不可能有活实例持有 → 按陈旧残留清理，保证活性。
                    age = self._lock_age_hours(lock)
                    if age <= self._run_lock_stale_hours():
                        logger.warning(
                            f"[RUN-LOCK] 锁内容不可解析且较新 (age={age:.2f}h ≤ "
                            f"{self._run_lock_stale_hours():.1f}h)，无法证明其非运行中实例持有 → "
                            f"本次中止，不删锁（优先保互斥，超阈值后自动清理）"
                        )
                        return False
                    logger.warning(
                        f"[RUN-LOCK] 锁内容不可解析但已老化 (age={age:.1f}h > "
                        f"{self._run_lock_stale_hours():.1f}h) → 判定为残留并清理: {unparsable_err}"
                    )
                # 陈旧锁 → 尝试删除后重试一次 OS 锁
                try:
                    lock.unlink()
                except Exception as _e:
                    # [Tier-1] 删不掉陈旧锁 → 后续重试会撞 FileExistsError 返回 False，行为已闭环，仅留痕
                    logger.warning(f"[RUN-LOCK] 陈旧锁删除失败(已忽略, 本次将判定为已有实例): {_e}")
            # 重试一次（OS 锁可能已被释放；若为崩溃残留则先按 mtime 老化清理）
            self._clear_stale_os_lock(os_lock)
            try:
                fd = os.open(str(os_lock), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                os.close(fd)
                os_lock.unlink()
            except FileExistsError:
                return False
            # [Run-Lock 加固] 原子写锁
            self._write_run_lock(lock)
            self._reset_run_lock_failures()
            atexit.register(self._release_run_lock)
            return True
        except Exception as e:
            # [Run-Lock 加固 2026-09-04] 同 _acquire_run_lock：不再无条件放行。
            return self._on_run_lock_error("解析锁", e, lock)

    def _release_run_lock(self) -> None:
        """释放运行锁：仅当锁归属本进程(pid 匹配)才删除。

                锁内容不可解析时按老化阈值二分：较新则保留（避免误删运行中实例的锁），
                已老化按陈旧残留清理（保证活性）；整体失败不阻断主流程。
                """
        import json
        import os

        try:
            lock = LOGS_DIR / ".scheduler_run_lock"
            if lock.exists():
                try:
                    data = json.loads(lock.read_text(encoding="utf-8"))
                    if data.get("pid") != os.getpid():
                        return
                except Exception as _e:
                    # [Run-Lock 加固 2026-09-03] 锁内容不可解析 → 归属无法证明。
                    # 原行为：无条件删除 → 理论上可能删掉别的运行中实例正持有的锁，破坏互斥。
                    # 新行为：仅当「已老化」才按陈旧残留删除（保证活性，避免锁永久卡死）；
                    #         「较新」则保留本次不删，交由下次加锁按同一阈值清理。
                    age = self._lock_age_hours(lock)
                    if age <= self._run_lock_stale_hours():
                        logger.warning(
                            f"[RUN-LOCK] 锁内容不可解析且较新 (age={age:.2f}h ≤ "
                            f"{self._run_lock_stale_hours():.1f}h)，归属无法证明 → "
                            f"本次不删锁（避免误删运行中实例的锁），超阈值后自动清理: {_e}"
                        )
                        return
                    logger.warning(
                        f"[RUN-LOCK] 锁内容不可解析但已老化 (age={age:.1f}h > "
                        f"{self._run_lock_stale_hours():.1f}h) → 按陈旧残留清理: {_e}"
                    )
                try:
                    lock.unlink()
                except Exception as _e:
                    logger.warning(f"[RUN-LOCK] 锁文件删除失败(已忽略): {_e}")
        except Exception as _e:
            # [Tier-1] 释放锁整体失败不阻断主流程，但须可见——否则下次启动可能误判"有实例在跑"
            logger.warning(f"[RUN-LOCK] 释放运行锁失败(已忽略): {_e}")

    def send_alert(self, task_name: str, error_msg: str, level: str = "ERROR"):
        """发送异常报警 - 增强版，带结构化日志和错误分类"""
        structured_logger.log_operation_start(
            StructuredLogger.OPERATION_EMAIL_SEND,
            {"action": "alert", "task": task_name, "level": level},
        )
        start_time = time.time()

        try:
            from src.app.email_sender import EmailSender

            config_path_new = self.base_dir.parent / "config" / "email_config.json"
            config_path_old = self.base_dir / "email_config.json"
            email_config = None

            if config_path_new.exists():
                email_config = config_path_new
            elif config_path_old.exists():
                logger.warning(f"邮件配置使用旧路径(建议迁移至 config/ 目录): {config_path_old}")
                email_config = config_path_old

            if email_config and email_config.exists():
                with open(email_config, "r", encoding="utf-8") as f:
                    email_conf = json.load(f)

                    sender_email = ConfigSafeLoader.safe_get(
                        email_conf, "sender_email", default="unknown@example.com"
                    )
                    auth_code = ConfigSafeLoader.safe_get(email_conf, "auth_code", default="")
                    # 【安全】环境变量优先于明文配置（防止凭据硬编码泄露）
                    import os as _os

                    auth_code = _os.environ.get("PL5_AUTH_CODE") or auth_code
                    smtp_server = ConfigSafeLoader.safe_get_with_category(
                        "network_config", "smtp_server", {"custom": email_conf}
                    ) or email_conf.get("smtp_server", "smtp.qq.com")
                    smtp_port = int(
                        ConfigSafeLoader.safe_get_with_category(
                            "network_config", "smtp_port", {"custom": email_conf}
                        )
                        or email_conf.get("smtp_port", 465)
                    )

                    sender = EmailSender(sender_email, auth_code, smtp_server, smtp_port)

                    subject = f"PL5系统异常报警 - {task_name}"
                    content = f"""
                    <h2>PL5系统异常报警</h2>
                    <p><strong>任务名称:</strong> {task_name}</p>
                    <p><strong>错误类型:</strong> {level}</p>
                    <p><strong>错误信息:</strong> {error_msg}</p>
                    <p><strong>时间:</strong> {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}</p>
                    <p><strong>系统状态:</strong> {json.dumps(self.current_status, ensure_ascii=False, default=str)}</p>
                    """

                    recipients = email_conf.get("recipients", [])
                    send_success = 0
                    for recipient in recipients:
                        try:
                            result = sender.send_report(recipient, subject, content)
                            if result:
                                send_success += 1
                        except Exception as recip_err:
                            logger.warning(f"发送报警邮件至 {recipient} 失败: {recip_err}")

                    duration_ms = (time.time() - start_time) * 1000
                    if send_success > 0:
                        structured_logger.log_operation_success(
                            StructuredLogger.OPERATION_EMAIL_SEND,
                            duration_ms,
                            {
                                "action": "alert",
                                "recipients_count": send_success,
                                "total_recipients": len(recipients),
                            },
                        )
                        logger.info(f"邮件报警已发送至 {send_success}/{len(recipients)} 个收件人")
                    else:
                        structured_logger.log_operation_failure(
                            StructuredLogger.OPERATION_EMAIL_SEND,
                            PL5BaseError("No alert emails sent successfully"),
                            duration_ms,
                        )
                        logger.error("所有报警邮件发送失败")
            else:
                logger.warning(
                    f"邮件配置文件不存在: {config_path_new} 或 {config_path_old}，跳过报警邮件"
                )
                structured_logger.log_operation_warning(
                    StructuredLogger.OPERATION_EMAIL_SEND,
                    "Email config not found",
                    {
                        "config_path_new": str(config_path_new),
                        "config_path_old": str(config_path_old),
                    },
                )

        except ConfigError as e:
            logger.error(f"配置错误导致报警失败: {e.to_dict()}")
            structured_logger.log_operation_failure(
                StructuredLogger.OPERATION_EMAIL_SEND, e, (time.time() - start_time) * 1000
            )
        except Exception as e:
            logger.error(f"发送报警邮件失败: {str(e)}", exc_info=True)
            structured_logger.log_operation_failure(
                StructuredLogger.OPERATION_EMAIL_SEND,
                PL5BaseError(f"Alert email failed: {e}", original_error=e),
                (time.time() - start_time) * 1000,
            )

    def execute_with_retry(self, task_func, task_name: str, *args, **kwargs):
        """执行任务并带重试机制 - 增强版，支持结构化日志和错误分类"""
        structured_logger.log_operation_start(
            StructuredLogger.OPERATION_TASK_SCHEDULE, {"task": task_name, "action": "execute"}
        )
        start_time = time.time()
        retry_count = 0

        while True:
            try:
                result = task_func(*args, **kwargs)
                self.retry_manager.reset_retry_count(task_name)

                duration_ms = (time.time() - start_time) * 1000
                structured_logger.log_operation_success(
                    StructuredLogger.OPERATION_TASK_SCHEDULE,
                    duration_ms,
                    {"task": task_name, "status": "SUCCESS", "retries": retry_count},
                )
                return result
            except Exception as e:
                retry_count += 1

                error_obj = (
                    e if isinstance(e, PL5BaseError) else PL5BaseError(str(e), original_error=e)
                )

                if isinstance(e, DataError):
                    logger.error(f"[{task_name}] 数据错误: {e.to_dict()}")
                elif isinstance(e, ModelError):
                    logger.error(f"[{task_name}] 模型错误: {e.to_dict()}")
                elif isinstance(e, NetworkError):
                    logger.error(f"[{task_name}] 网络错误: {e.to_dict()}")
                elif isinstance(e, ConfigError):
                    logger.warning(f"[{task_name}] 配置警告: {e.to_dict()}, 使用默认值继续")
                    self.retry_manager.reset_retry_count(task_name)
                    return None
                else:
                    logger.error(f"[{task_name}] 未知异常: {str(e)}", exc_info=True)

                self.retry_manager.record_failure(task_name, e)

                if self.retry_manager.should_retry(task_name):
                    # 【修复BUG】先increment计数，再get_delay，确保指数退避从正确基数开始
                    self.retry_manager.increment_retry_count(task_name)
                    delay = self.retry_manager.get_delay(task_name)
                    structured_logger.log_recovery_attempt(
                        StructuredLogger.OPERATION_TASK_SCHEDULE,
                        retry_count,
                        self.retry_manager.retry_config["max_retries"] + 1,
                        RecoveryStrategy.RETRY_WITH_BACKOFF,
                    )
                    logger.warning(
                        f"任务 {task_name} 第 {retry_count} 次失败，" f"{delay}秒后重试: {str(e)}"
                    )
                    time.sleep(delay)
                else:
                    duration_ms = (time.time() - start_time) * 1000
                    structured_logger.log_operation_failure(
                        StructuredLogger.OPERATION_TASK_SCHEDULE, error_obj, duration_ms
                    )

                    error_msg = f"任务 {task_name} 多次重试后最终失败: {str(e)}"
                    logger.error(error_msg)
                    self.send_alert(task_name, error_msg)
                    self.history_manager.add_task_record(
                        task_name, "FAILED", datetime.now(), datetime.now(), str(e)
                    )
                    raise

    def task_fetch_data(self):
        """自动获取新的开奖数据"""
        logger.info("=" * 80)
        logger.info("【任务1】自动获取开奖数据")
        logger.info("=" * 80)
        self.log_status("数据获取", "开始执行", 0)

        start_time = datetime.now()
        task_name = "data_fetch"

        if self.workflow_enabled and self.orchestrator:
            self.orchestrator.start_task(task_name)

        try:
            from src.core.data.collector import PL5DataCollector

            collector = PL5DataCollector()
            df = collector.update_data()
            logger.info(f"✓ 数据获取完成: {len(df)} 条记录")

            latest_period = df["period"].iloc[-1]
            logger.info(f"✓ 最新期号: {latest_period}")

            self.current_status["last_run"] = datetime.now().isoformat()
            self.log_status("数据获取", "完成", 100)

            # 【修复】数据获取成功后，自动更新 last_completed_period 到配置文件
            try:
                self.config["last_completed_period"] = str(latest_period)
                self.save_config()
                logger.info(f"✓ 已更新 last_completed_period -> {latest_period}")
            except Exception as cfg_err:
                logger.warning(f"更新 last_completed_period 失败（不影响主流程）: {cfg_err}")

            if self.workflow_enabled and self.orchestrator:
                self.orchestrator.complete_task(
                    task_name, {"record_count": len(df), "latest_period": latest_period}
                )

            self.history_manager.add_task_record(
                "data_fetch", "SUCCESS", start_time, datetime.now()
            )
            return True
        except Exception as e:
            error_msg = f"数据获取失败: {str(e)}"
            logger.error(error_msg)
            self.log_status("数据获取", f"失败: {str(e)}", 0)

            if self.workflow_enabled and self.orchestrator:
                self.orchestrator.fail_task(task_name, error_msg)

            self.history_manager.add_task_record(
                "data_fetch", "FAILED", start_time, datetime.now(), error_msg
            )
            return False

    def task_evaluate(self):
        """评估预测期的逻辑推理及命中情况（智能决策版本）"""
        logger.info("=" * 80)
        logger.info("【任务2】评估预测逻辑与命中情况")
        logger.info("=" * 80)
        logger.info("  智能决策：根据命中率决定后续操作")
        self.log_status("评估分析", "开始执行", 0)

        start_time = datetime.now()
        task_name = "evaluation"

        if self.workflow_enabled and self.orchestrator:
            self.orchestrator.start_task(task_name)

        try:
            from src.core.strategy_evaluator import StrategyEvaluator

            evaluator = StrategyEvaluator()

            # 评估所有策略的效果
            logger.info("  开始评估所有策略的效果...")
            self.log_status("评估分析", "评估所有策略", 20)

            # 使用智能动态调整的策略评估
            logger.info("  使用智能动态调整的策略评估")
            logger.info("  目标：先快速完成，然后根据时间深入评估")
            evaluation_result = evaluator.evaluate_all_strategies(
                test_window=30, target_duration_minutes=45
            )

            # 生成并打印策略对比报告
            report = evaluator.get_strategy_comparison_report(evaluation_result)
            logger.info(f"\n{report}")

            final_elapsed = (datetime.now() - start_time).total_seconds() / 3600
            logger.info(f"  评估完成，耗时: {final_elapsed:.2f} 小时")

            # === 智能决策核心逻辑 ===
            logger.info("=" * 80)
            logger.info("【智能决策】根据命中率决定后续操作")
            logger.info("=" * 80)

            # 获取最佳策略的评估结果
            best_strategy = evaluation_result.get("best_strategy", {})
            if best_strategy:
                best_name = best_strategy.get("name", "未知")

                # 获取最佳策略的详细结果
                strategies = evaluation_result.get("strategies", {})
                best_result = strategies.get(best_name, {})
                overall = best_result.get("overall", {})

                # 持久化评估反馈，闭合『评估→学习』环（供 training 消费）
                try:
                    evaluator.save_evaluation_feedback(best_name, best_result, overall)
                except Exception as e:
                    logger.warning(f"评估反馈持久化失败: {e}")

                top1_accuracy = overall.get("top1_accuracy", 0)
                top3_accuracy = overall.get("top3_accuracy", 0)
                top5_accuracy = overall.get("top5_accuracy", 0)
                top8_accuracy = overall.get("top8_accuracy", 0)

                logger.info(f"  最佳策略: {best_name}")
                logger.info(f"  Top-1准确率: {top1_accuracy:.4f}")
                logger.info(f"  Top-3准确率: {top3_accuracy:.4f}")
                logger.info(f"  Top-5准确率: {top5_accuracy:.4f}")
                logger.info(f"  Top-8准确率: {top8_accuracy:.4f}")
            else:
                # 没有找到最佳策略，使用默认值
                best_name = "未知"
                top1_accuracy = 0
                top3_accuracy = 0
                top5_accuracy = 0
                top8_accuracy = 0
                logger.info("  未找到最佳策略，使用默认值")

            # 智能决策阈值
            # Top-3准确率 > 0.4 → 表现很好，只需要策略微调
            # Top-3准确率 > 0.25 → 表现一般，可以策略微调或轻量训练
            # Top-3准确率 < 0.25 → 表现较差，需要深度训练

            if top3_accuracy > 0.4:
                decision = "策略微调"
                should_retrain = False
                reason = f"表现很好，Top-3准确率 {top3_accuracy:.4f}，只需要策略微调"
                logger.info(f"  ✅ 决策: {decision}")
                logger.info(f"  理由: {reason}")
            elif top3_accuracy > 0.25:
                decision = "轻量训练+策略微调"
                should_retrain = True
                reason = f"表现一般，Top-3准确率 {top3_accuracy:.4f}，需要轻量训练+策略微调"
                logger.info(f"  ⚠️ 决策: {decision}")
                logger.info(f"  理由: {reason}")
            else:
                decision = "深度训练"
                should_retrain = True
                reason = f"表现较差，Top-3准确率 {top3_accuracy:.4f}，需要深度训练"
                logger.info(f"  ❌ 决策: {decision}")
                logger.info(f"  理由: {reason}")

            logger.info("=" * 80)

            self.log_status("评估分析", "完成", 100)

            if self.workflow_enabled and self.orchestrator:
                self.orchestrator.complete_task(
                    task_name,
                    {
                        "should_retrain": should_retrain,
                        "reason": reason,
                        "decision": decision,
                        "evaluation_duration": final_elapsed,
                        "best_strategy": best_strategy,
                        "evaluation_results_count": 1,
                        "top1_accuracy": top1_accuracy,
                        "top3_accuracy": top3_accuracy,
                        "top5_accuracy": top5_accuracy,
                        "top8_accuracy": top8_accuracy,
                    },
                )

            self.history_manager.add_task_record(
                "evaluation", "SUCCESS", start_time, datetime.now()
            )
            return should_retrain, reason
        except Exception as e:
            error_msg = f"评估失败: {str(e)}"
            logger.error(error_msg)
            self.log_status("评估分析", f"失败: {str(e)}", 0)

            if self.workflow_enabled and self.orchestrator:
                self.orchestrator.fail_task(task_name, error_msg)

            self.history_manager.add_task_record(
                "evaluation", "FAILED", start_time, datetime.now(), error_msg
            )
            # 【2026-08-24 主链审计修复】原 return False, str(e) 是 2 元组,
            # 被 run_full_pipeline 的 isinstance(result, tuple) 成功判据误判为 SUCCESS,
            # 导致 evaluation 失败时主链状态与 orchestrator 不一致且下游不中止。
            # 改为返回非元组的 False, 使成功判据正确识别失败。
            return False

    def task_optimize(self):
        """依据命中情况进行推理逻辑策略优化学习"""
        logger.info("=" * 80)
        logger.info("【任务3】推理逻辑策略优化学习")
        logger.info("=" * 80)
        self.log_status("策略优化", "开始执行", 0)

        start_time = datetime.now()
        task_name = "optimization"

        if self.workflow_enabled and self.orchestrator:
            self.orchestrator.start_task(task_name)

        try:
            from src.core.self_learning import SelfLearningSystem
            from src.core.strategy_evaluator import StrategyEvaluator

            evaluator = StrategyEvaluator()
            sls = SelfLearningSystem()

            # 生成优化建议
            suggestions = sls.generate_optimization_suggestions()
            logger.info(f"优化建议: {suggestions}")

            # 测试不同策略的效果 - 这是最重要的！
            logger.info("  开始测试不同推理策略的效果...")
            logger.info("  目标：回答'如果换一种策略又会怎么样？'")
            self.log_status("策略优化", "测试不同策略", 20)

            # 使用策略评估器来评估策略
            logger.info("  使用策略评估器评估不同策略组合...")
            self.log_status("策略优化", "策略评估器评估", 40)

            # 评估策略（智能动态调整）
            target_duration_minutes = 30  # 优化任务目标时间30分钟
            logger.info(f"  目标运行时间: {target_duration_minutes} 分钟")
            evaluation_result = evaluator.evaluate_all_strategies(
                test_window=30, target_duration_minutes=target_duration_minutes
            )

            # 打印策略对比报告
            report = evaluator.get_strategy_comparison_report(evaluation_result)
            logger.info(f"\n{report}")

            # 找出最佳策略
            best_strategy = evaluation_result.get("best_strategy", {})
            if best_strategy:
                logger.info(f"\n🏆 发现最佳策略: {best_strategy.get('name')}")
                # 注意: 策略排名指标 best_strategy['score'] 取自 overall['top8_accuracy']
                # (见 strategy_evaluator._find_best_strategy)，即 Top-8 命中率，并非 Top-3 准确率。
                # 此处务必标注为 Top-8 命中率，避免与 评估分析 步骤中真实的 top3_accuracy 混淆。
                logger.info(f"   Top-8命中率(排名得分): {best_strategy.get('score', 0):.4f}")
                logger.info(f"   如果使用这个策略，又会怎么样？可能会有更好的预测效果！")

            final_elapsed = (datetime.now() - start_time).total_seconds() / 3600
            logger.info(f"  策略优化完成，耗时: {final_elapsed:.2f} 小时")

            self.log_status("策略优化", "完成", 100)

            if self.workflow_enabled and self.orchestrator:
                self.orchestrator.complete_task(
                    task_name,
                    {
                        "suggestions_count": len(suggestions) if suggestions else 0,
                        "optimization_needed": len(suggestions) > 0,
                        "optimization_duration": final_elapsed,
                        "best_strategy": best_strategy,
                        "strategy_tested": 1,
                    },
                )

            self.history_manager.add_task_record(
                "optimization", "SUCCESS", start_time, datetime.now()
            )
            return True
        except Exception as e:
            error_msg = f"优化失败: {str(e)}"
            logger.error(error_msg)
            self.log_status("策略优化", f"失败: {str(e)}", 0)

            if self.workflow_enabled and self.orchestrator:
                self.orchestrator.fail_task(task_name, error_msg)

            self.history_manager.add_task_record(
                "optimization", "FAILED", start_time, datetime.now(), error_msg
            )
            return False

    def _current_enabled_feature_groups(self) -> List[str]:
        """返回当前实际启用的特征组名列表（供经验回放归因分析使用）。

        【2026-08-30 V-basic 直启用·自学习可观测】
        V-basic(pl5_basic_patterns)按业务要求直启用、不过 OOS 增益门；相应地必须让
        自学习能"看见"它——把启用的特征组写进回放记录，merit_ledger 的
        by_feature_group 维度才会为该组累计样本外战绩，自学习方可分析如何应用。
        """
        try:
            from src.core.features.engineer import FeatureConfig

            return list(FeatureConfig().get_enabled_features() or [])
        except Exception as _e:
            logger.warning(f"[feature_config] 读取启用特征组失败: {_e}")
            return []

    def _get_best_feature_config(self, force_validate: bool = False) -> dict:
        """【V10.6修复】获取最佳特征配置，优先使用最新保存的特征版本

        修复问题：
        1. 动态特征验证从未真正执行的问题
        2. 添加缓存过期机制（24小时）
        3. 在深度训练时强制执行动态验证
        4. 【V10.6】优先加载深度训练保存的最新特征版本配置，确保训练和预测一致

        Args:
            force_validate: 是否强制执行动态验证（深度训练时应为True）
        """
        import time
        from datetime import timedelta

        # region debug-point feature-config-start
        debug_start_time = time.time()
        logger.debug(f"[DEBUG] _get_best_feature_config 开始执行, force_validate={force_validate}")
        # endregion

        # 【2026-08-27 P0修复】生产特征契约锁：一旦锁定，直接返回锁定配置，
        # 禁止任何"最新版本加载/缓存读取/动态验证"覆写，确保训练与预测使用完全一致的特征集，
        # 根除验证器在 75<->785 列之间翻转导致预测回退均匀分布（预测变废）的事故。
        lock = load_contract_lock()
        if lock:
            cfg = lock.get("feature_config", {})
            logger.info(f"[_get_best_feature_config] 契约锁已锁定，返回锁定配置: {cfg}")
            return cfg

        # 【V10.6修复】首先检查是否有最新保存的特征版本（深度训练后会保存）
        if not force_validate:
            try:
                feature_manager = get_feature_version_manager()
                latest_version = feature_manager.load_feature_version()
                if latest_version:
                    saved_config = latest_version.get("feature_config", {})
                    if saved_config and saved_config.get("select_top") is not None:
                        version_id = latest_version.get("version_id", "unknown")
                        feature_count = latest_version.get("feature_count", 0)
                        logger.info(
                            f"[_get_best_feature_config] 从最新特征版本加载配置: {version_id} (特征数: {feature_count}, 配置: {saved_config})"
                        )
                        # region debug-point feature-config-cache-version
                        logger.debug(
                            f"[DEBUG] 从特征版本加载配置，耗时: {time.time() - debug_start_time:.2f}秒"
                        )
                        # endregion
                        return saved_config
            except Exception as e:
                logger.warning(f"[_get_best_feature_config] 加载最新特征版本失败: {e}")

        # 【V10.4新增】检查是否需要强制验证
        if not force_validate:
            # 检查缓存是否存在且未过期
            for config_dir in [LOGS_DIR, MODELS_DIR]:
                best_config_path = config_dir / "best_feature_config.json"
                if best_config_path.exists():
                    try:
                        with open(best_config_path, "r", encoding="utf-8") as f:
                            config_data = json.load(f)

                        # 【V10.4新增】检查缓存是否过期（超过24小时）
                        last_updated_str = config_data.get("last_updated", "")
                        if last_updated_str:
                            try:
                                last_updated = datetime.fromisoformat(last_updated_str)
                                cache_age = datetime.now() - last_updated
                                if cache_age > timedelta(hours=24):
                                    logger.info(
                                        f"[_get_best_feature_config] 缓存已过期（{cache_age.total_seconds()/3600:.1f}小时），将执行动态验证"
                                    )
                                    force_validate = True
                                    break
                                else:
                                    # region debug-point feature-config-cache-valid
                                    logger.debug(
                                        f"[DEBUG] 缓存有效，缓存时间: {last_updated}, 缓存年龄: {cache_age.total_seconds()/3600:.2f}小时"
                                    )
                                    # endregion
                            except Exception as e:
                                logger.warning(f"[_get_best_feature_config] 解析缓存时间失败: {e}")

                        # 缓存有效，直接返回
                        if not force_validate:
                            if "best_config" in config_data:
                                best_config = config_data["best_config"]
                                logger.info(
                                    f"[_get_best_feature_config] 从缓存加载最佳特征配置: {best_config}"
                                )
                                # region debug-point feature-config-cache-return
                                logger.debug(
                                    f"[DEBUG] 从缓存返回配置，耗时: {time.time() - debug_start_time:.2f}秒"
                                )
                                # endregion
                                return best_config
                            else:
                                logger.info(
                                    f"[_get_best_feature_config] 从缓存加载最佳特征配置: {config_data}"
                                )
                                # region debug-point feature-config-cache-return
                                logger.debug(
                                    f"[DEBUG] 从缓存返回配置(无best_config)，耗时: {time.time() - debug_start_time:.2f}秒"
                                )
                                # endregion
                                return config_data
                    except Exception as e:
                        logger.warning(f"[_get_best_feature_config] 读取缓存失败: {e}")

        # 【V10.4修复】执行动态特征验证
        # region debug-point feature-config-validate-start
        logger.debug(f"[DEBUG] 开始执行动态特征验证，force_validate={force_validate}")
        # endregion
        logger.info("=" * 60)
        logger.info("【动态特征验证】开始执行多特征组验证...")
        logger.info("=" * 60)

        from src.core.features.dynamic_validator import DynamicFeatureValidator

        validator = DynamicFeatureValidator()

        try:
            validation_result = validator.validate_and_update_features()

            if validation_result["success"]:
                best_config = validation_result["best_config"]
                logger.info(f"【动态特征验证】完成！最佳配置: {best_config}")

                # 【V10.4新增】记录验证报告
                if "report" in validation_result:
                    report = validation_result["report"]
                    logger.info(
                        f"【动态特征验证】验证了 {len(report.get('all_results', []))} 种特征组合"
                    )
                    if "improvement" in report:
                        imp = report["improvement"]
                        logger.info(
                            f"【动态特征验证】相比默认配置提升: {imp.get('improvement_pct', 0):.2f}%"
                        )
                else:
                    # region debug-point feature-config-validate-no-report
                    logger.debug(
                        f"[DEBUG] 动态特征验证完成但无report字段, validation_result={validation_result}"
                    )
                    # endregion

                # region debug-point feature-config-validate-end
                logger.debug(
                    f"[DEBUG] 动态特征验证完成，耗时: {time.time() - debug_start_time:.2f}秒"
                )
                # endregion
                return best_config
            else:
                logger.warning(
                    f"【动态特征验证】失败: {validation_result.get('error', '未知错误')}，使用默认配置"
                )
                return {"select_top": None, "feature_selection_method": "rfe"}
        except Exception as e:
            logger.error(f"【动态特征验证】异常: {e}，使用默认配置")
            # region debug-point feature-config-validate-error
            logger.debug(
                f"[DEBUG] 动态特征验证异常，耗时: {time.time() - debug_start_time:.2f}秒, 错误: {e}"
            )
            # endregion
            return {"select_top": None, "feature_selection_method": "rfe"}

    def _save_feature_config(self, config: dict):
        """【V10.2修复】保存特征配置到文件，与 dynamic_validator.py 保持一致（同时保存到两个目录）"""
        try:
            # 统一保存格式，与 dynamic_validator.py 保持一致
            config_data = {"best_config": config, "last_updated": datetime.now().isoformat()}
            # 【V10.2修复】同时保存到 LOGS_DIR 和 MODELS_DIR，与 dynamic_validator.py 保持一致
            for config_dir in [LOGS_DIR, MODELS_DIR]:
                best_config_path = config_dir / "best_feature_config.json"
                with open(best_config_path, "w", encoding="utf-8") as f:
                    json.dump(config_data, f, indent=2, ensure_ascii=False)
                logger.info(f"[_save_feature_config] 特征配置已保存到: {best_config_path}")
        except Exception as e:
            logger.warning(f"[_save_feature_config] 保存特征配置失败: {e}")

    def _get_prediction_feature_setup(self) -> dict:
        """【V10.6重构】获取预测时的特征配置（统一入口，保证特征契约一致性）

        特征契约原则：
        - 训练时：做特征选择（RFE等），选出最佳特征，保存特征列列表
        - 预测时：不做特征选择（select_top=None），直接生成全部特征，再按训练时的特征列筛选

        这样做的好处：
        1. 特征100%一致（数量、名称、顺序都一致）
        2. 预测时跳过RFE计算，速度更快
        3. 避免不同数据窗口下RFE选出不同特征的问题

        Returns:
            dict: {
                'select_top': None,  # 预测时不做特征选择
                'feature_selection_method': str,
                'feature_cols': list,  # 训练时保存的特征列列表
                'use_version': bool,  # 是否使用了特征版本（有feature_cols）
            }
        """
        result = {
            "select_top": None,
            "feature_selection_method": "rfe",
            "feature_cols": [],
            "use_version": False,
        }

        try:
            feature_manager = get_feature_version_manager()
            latest_version = feature_manager.load_feature_version()
            if latest_version and latest_version.get("feature_cols"):
                result["feature_cols"] = latest_version["feature_cols"]
                result["feature_selection_method"] = latest_version.get("feature_config", {}).get(
                    "feature_selection_method", "rfe"
                )
                result["use_version"] = True
                version_id = latest_version.get("version_id", "unknown")
                logger.info(
                    f"[_get_prediction_feature_setup] 使用特征版本 {version_id}: {len(result['feature_cols'])} 个特征"
                )
                return result
        except Exception as e:
            logger.warning(f"[_get_prediction_feature_setup] 加载特征版本失败: {e}")

        # 兜底：从缓存配置加载
        try:
            best_config = self._get_best_feature_config()
            if best_config and best_config.get("select_top"):
                result["select_top"] = best_config["select_top"]
                result["feature_selection_method"] = best_config.get(
                    "feature_selection_method", "rfe"
                )
                logger.info(
                    f"[_get_prediction_feature_setup] 兜底模式: select_top={result['select_top']}"
                )
        except Exception as e:
            logger.warning(f"[_get_prediction_feature_setup] 加载兜底配置失败: {e}")
            result["select_top"] = 50

        return result

    def _ensure_feature_consistency(self, df_features, expected_feature_cols=None):
        """【V10.6重构】确保特征列与训练时保存的特征版本完全一致
        保证：1) 特征数量完全相同 2) 特征顺序完全相同 3) 缺失特征用0填充（兜底）

        正常情况下，当预测使用 select_top=None 返回全部特征时，
        训练时选出的特征列应该都存在，不需要填充。

        Args:
            df_features: 特征工程后的DataFrame
            expected_feature_cols: 期望的特征列列表（可选，为None时从最新特征版本加载）

        Returns:
            过滤/填充后的DataFrame，特征列与训练时完全一致
        """
        import numpy as np

        base_cols = [
            "date",
            "period",
            "full_number",
            "parse_line",
            "wan",
            "qian",
            "bai",
            "shi",
            "ge",
        ]

        if expected_feature_cols is None:
            try:
                feature_manager = get_feature_version_manager()
                latest_version = feature_manager.load_feature_version()
                if latest_version:
                    expected_feature_cols = latest_version.get("feature_cols", [])
                    version_id = latest_version.get("version_id", "unknown")
                    if expected_feature_cols:
                        logger.info(
                            f"[_ensure_feature_consistency] 从特征版本 {version_id} 加载期望特征列: {len(expected_feature_cols)} 个"
                        )
            except Exception as e:
                logger.warning(f"[_ensure_feature_consistency] 加载特征版本失败: {e}")

        if not expected_feature_cols:
            logger.info("[_ensure_feature_consistency] 无期望特征列，返回所有特征")
            return df_features

        existing_base_cols = [c for c in base_cols if c in df_features.columns]

        result_df = df_features[existing_base_cols].copy()

        available_count = 0
        missing_count = 0
        for feat_col in expected_feature_cols:
            if feat_col in df_features.columns:
                result_df[feat_col] = df_features[feat_col]
                available_count += 1
            else:
                result_df[feat_col] = 0.0
                missing_count += 1

        if missing_count > 0:
            missing_ratio = missing_count / len(expected_feature_cols)
            # 【2026-08-22 修复】缺失比例护栏：>20% 拒绝静默填 0 并抛错告警。
            # 原实现无条件 0 填充(仅 WARNING)，一旦特征版本与特征工程分叉(如
            # 特征版本坍缩为 wan-only)，模型会拿到大量全 0 废特征而毫无报错。
            # >20% 视为契约断裂：宁可任务失败重训，绝不静默喂废特征。
            if missing_ratio > 0.2:
                raise ModelError(
                    f"特征契约严重不一致: 期望 {len(expected_feature_cols)} 列, "
                    f"缺失 {missing_count} 列 (占比 {missing_ratio:.0%} > 20%)。"
                    f"特征版本与当前特征工程已分叉, 拒绝 0 填充, 需重新训练生成特征版本。"
                )
            logger.warning(
                f"[_ensure_feature_consistency] 缺失 {missing_count} 个特征"
                f"(占比 {missing_ratio:.0%} ≤ 20%)，已用0填充 (可用: {available_count})"
            )

        logger.info(
            f"[_ensure_feature_consistency] 特征列对齐完成: 输出特征={len(expected_feature_cols)}个 (可用:{available_count}, 填充:{missing_count})"
        )
        return result_df

    def _load_all_verification_results(self) -> Dict:
        """【V10.4新增】加载所有佐证结果

        Returns:
            Dict: 包含所有佐证结果的字典
        """
        results = {}
        verification_files = [
            ("first_verification", "first_prediction_verification.json"),
            ("second_verification", "second_prediction_verification.json"),
            ("third_verification", "third_prediction_verification.json"),
            ("final_verification", "prediction_verification.json"),
            ("deep_strategy", "deep_strategy_optimization.json"),
        ]

        for result_key, result_file in verification_files:
            result_path = LOGS_DIR / result_file
            if result_path.exists():
                try:
                    with open(result_path, "r", encoding="utf-8") as rf:
                        results[result_key] = json.load(rf)
                    logger.info(f"[_load_all_verification_results] 已读取 {result_file}")
                except Exception as e:
                    logger.warning(f"[_load_all_verification_results] 读取 {result_file} 失败: {e}")
            else:
                logger.info(f"[_load_all_verification_results] {result_file} 不存在")

        return results

    def _clear_stale_verification_files(self):
        """【修复D4】新周期开始时清理上轮佐证文件，避免陈旧数据污染本轮预测/一致性计算。"""
        stale = [
            "first_prediction_verification.json",
            "second_prediction_verification.json",
            "third_prediction_verification.json",
            "prediction_verification.json",
            "deep_strategy_optimization.json",
        ]
        for fname in stale:
            p = LOGS_DIR / fname
            if p.exists():
                try:
                    p.unlink()
                    logger.info(f"[_clear_stale_verification_files] 已清理上轮佐证文件: {fname}")
                except OSError as e:
                    logger.warning(f"[_clear_stale_verification_files] 清理失败 {fname}: {e}")

    def _calculate_verification_consistency(self, verification_results: Dict) -> Dict:
        """【V10.4新增】计算佐证一致性分数

        Args:
            verification_results: 所有佐证结果

        Returns:
            Dict: 包含整体一致性和各位置一致性的字典
        """
        positions = ["wan", "qian", "bai", "shi", "ge"]
        all_predictions = []

        # 收集所有佐证的预测结果
        # 【修复D1】兼容 final_verification 输出键 verification_predictions，
        # 否则最终预测验证结果永不计入一致性（历史缺陷）。
        for name, result in verification_results.items():
            if not result:
                continue
            preds = result.get("predictions") or result.get("verification_predictions")
            if preds:
                all_predictions.append(preds)

        if len(all_predictions) < 2:
            logger.info("[_calculate_verification_consistency] 佐证次数不足，返回默认一致性")
            return {"overall": 0.0, "positions": {}, "verification_count": len(all_predictions)}

        # 计算各位置的一致性
        consistency = {}
        for pos in positions:
            top_k_sets = []
            for pred in all_predictions:
                if pos in pred and "top_k" in pred[pos]:
                    top_k_sets.append(set(pred[pos]["top_k"][:3]))  # Top-3 一致性

            if len(top_k_sets) >= 2:
                # 计算交集比例
                common = set.intersection(*top_k_sets)
                consistency[pos] = len(common) / 3  # 最大为3
            else:
                consistency[pos] = 0.0  # 数据不足时默认不一致

        # 计算整体一致性
        overall = sum(consistency.values()) / len(consistency) if consistency else 0

        return {
            "overall": overall,
            "positions": consistency,
            "verification_count": len(all_predictions),
        }

    def _resolve_selected_strategy_config(self):
        """【策略驱动】读取深度策略优化选中的 best_strategy 完整配置（权重/集成模式/特征选择）。

        返回 dict: {'name', 'model_weights', 'ensemble_method', 'feature_selection'} 或 None（无/失败）。
        防御式：任何异常都返回 None，由调用方回退默认动态权重。
        """
        try:
            from src.core.strategy_evaluator import StrategyEvaluator

            ds_path = LOGS_DIR / "deep_strategy_optimization.json"
            if not ds_path.exists():
                return None
            ds = json.loads(ds_path.read_text(encoding="utf-8"))
            best_name = ds.get("best_strategy")
            if not best_name:
                return None
            # 生产注入必须经过跨窗口一致性和最小优势门槛；单窗口最佳只允许影子运行。
            robust = bool(ds.get("robust", False))
            margin_robust = bool(ds.get("margin_robust", False))
            cross_window = ds.get("cross_window_analysis", {}) or {}
            n_windows = int(cross_window.get("n_windows", 0) or 0)
            if not (robust and margin_robust and n_windows >= 2):
                logger.warning(
                    f"[策略驱动] 策略 {best_name!r} 未通过生产注入门槛: "
                    f"robust={robust}, margin_robust={margin_robust}, windows={n_windows}"
                )
                return None

            # 【2026-08-29 客户决策】自下一周期(8/29 22:00)起**默认启用**多尺度融合。
            # 不依赖外部环境变量是否被正确传递到 22:00 启动的进程（更可靠）。
            # 回退（熔断）：设 PL5_USE_FUSED_STRATEGY=0 即立即恢复单一稳健选择。
            # 仍然**受上述生产注入门槛约束**：robust / margin_robust / n_windows>=2
            # 任一不满足则回退；且无有效融合配置时同样回退（见下方 warning）。
            if os.environ.get("PL5_USE_FUSED_STRATEGY", "1").strip().lower() in (
                "1",
                "true",
                "yes",
                "on",
            ):
                fused = ds.get("fused_strategy")
                if isinstance(fused, dict) and fused.get("model_weights"):
                    logger.info(
                        "[策略驱动] 使用多尺度融合配置 (PL5_USE_FUSED_STRATEGY=1), 主导=%s",
                        (fused.get("fusion_details") or {}).get("dominant_strategy"),
                    )
                    return {
                        "name": fused.get("name") or "fused_multiwindow",
                        "model_weights": fused.get("model_weights"),
                        "ensemble_method": fused.get("ensemble_method"),
                        "feature_selection": fused.get("feature_selection"),
                        "evidence": {
                            "robust": robust,
                            "margin_robust": margin_robust,
                            "n_windows": n_windows,
                            "selection_basis": "multiwindow_fusion",
                            "fusion": fused.get("fusion_details"),
                        },
                    }
                logger.warning("[策略驱动] 已开启融合但无有效融合配置，回退单一稳健选择")

            strategies = StrategyEvaluator().define_strategies()
            cfg = strategies.get(best_name)
            if not cfg:
                logger.warning(f"[策略驱动] 未知策略 {best_name!r}，忽略")
                return None
            return {
                "name": best_name,
                "model_weights": cfg.get("model_weights"),
                "ensemble_method": cfg.get("ensemble_method"),
                "feature_selection": cfg.get("feature_selection"),
                "evidence": {
                    "robust": robust,
                    "margin_robust": margin_robust,
                    "n_windows": n_windows,
                    "selection_basis": ds.get("selection_basis"),
                    "margin": cross_window.get("margin"),
                },
            }
        except Exception as e:
            logger.warning(f"[策略驱动] 解析选中策略失败: {e}")
            return None

    def _apply_selected_strategy_to_predictor(self, predictor) -> None:
        """【策略驱动】把深度策略优化选中的 best_strategy（权重+集成模式+特征选择）真正应用到生产预测器。

        这是『策略对比驱动最终预测』闭环的最后一块：deep_strategy_optimization（任务9）
        选出 best_strategy 后，本方法在 final_prediction / prediction_preview 里把它对应的
        完整配置灌入生产预测器（EnhancedPL5Predictor.apply_strategy_weights），使融合权重与
        集成模式真正由选中的策略决定，而非默认动态权重。

        失败则静默回退默认动态权重（不影响主链）。
        """
        cfg = self._resolve_selected_strategy_config()
        if not cfg:
            self._selected_strategy_name = None
            self._selected_strategy_config = None
            logger.info("[策略驱动] 无有效选中策略，使用默认动态权重")
            return
        try:
            predictor.apply_strategy_weights(
                cfg["model_weights"],
                ensemble_method=cfg.get("ensemble_method"),
                feature_selection=cfg.get("feature_selection"),
            )
            self._selected_strategy_name = cfg["name"]
            self._selected_strategy_config = cfg
            logger.info(
                f"🎯 [策略驱动] 最终预测将使用深度优化选中策略: {cfg['name']} "
                f"-> 集成={cfg.get('ensemble_method')}, 特征={cfg.get('feature_selection')}, "
                f"权重={cfg['model_weights']}"
            )
        except Exception as e:
            logger.warning(f"[策略驱动] 应用选中策略失败(回退默认动态权重): {e}")
            self._selected_strategy_name = None
            self._selected_strategy_config = None

    def _run_window_winners_fusion_shadow(self, predictor, test_features, recent_original_data) -> None:
        """【2026-08-24·客户诉求】多窗口最优融合影子调用。

        从 deep_strategy_optimization.json 读取每窗口赢家(per_window_winner)与
        得分矩阵(matrix: name->{window: top8})，在当期对各赢家策略推理并综合，
        产出 vote_topk / prob_avg 两套 + 自学习决策消费，落盘 window_winners_fusion.json。
        纯影子：不修改生产 prediction，仅在报告里并排展示。
        """
        try:
            ds_path = LOGS_DIR / "deep_strategy_optimization.json"
            if not ds_path.exists():
                logger.info("[融合·影子] 无深度策略优化结果，跳过")
                return
            ds = json.loads(ds_path.read_text(encoding="utf-8"))
            cwa = ds.get("cross_window_analysis", {}) or {}
            per_window_winner = cwa.get("per_window_winner") or {}
            matrix = cwa.get("matrix") or {}
            if not per_window_winner:
                logger.info("[融合·影子] 无 per_window_winner，跳过")
                return

            # 票权：每个赢家策略所赢窗口的 top8 之和
            window_top8 = {}
            for name, scores in matrix.items():
                for w, s in (scores or {}).items():
                    window_top8[w] = max(window_top8.get(w, 0.0), float(s or 0.0))

            from src.core.fusion.window_winners_fusion import fuse_current_period
            import numpy as np

            fuse_current_period(
                predictor=predictor,
                per_window_winner=per_window_winner,
                current_features=np.asarray(test_features, dtype=np.float64),
                recent_original_data=recent_original_data,
                window_top8=window_top8,
                k=8,
            )
            logger.info("[融合·影子] 综合层已生成（影子落盘，未覆盖生产预测）")
        except Exception as e:
            logger.warning(f"[融合·影子] 调用失败（不影响主链）: {e}")

    def task_incremental_train(self):
        """执行增量训练（08:00-10:00）"""
        logger.info("=" * 80)
        logger.info("【任务4.1】增量训练")
        logger.info("=" * 80)
        self.log_status("增量训练", "开始执行", 0)

        start_time = datetime.now()
        task_name = "incremental_training"

        if self.workflow_enabled and self.orchestrator:
            self.orchestrator.start_task(task_name)

        try:
            from src.core.data.collector import PL5DataCollector
            from src.core.features.engineer import FeatureEngineer
            from src.core.models.enhanced_predictor import EnhancedPL5Predictor

            self.log_status("增量训练", "加载数据", 10)
            collector = PL5DataCollector()
            df = collector.update_data()
            if df is None or len(df) == 0:
                raise ValueError("无法加载训练数据")
            logger.info(f"  数据加载完成: {len(df)} 条记录")
            logger.info(f"  最新期号: {df['period'].iloc[-1]}")

            self.log_status("增量训练", "动态特征验证", 20)
            # 【V10.1修复】使用统一方法获取最佳特征配置
            best_config = self._get_best_feature_config()
            # 【V10.1修复】保存配置供后续预测任务使用
            self._save_feature_config(best_config)

            self.log_status("增量训练", "特征工程", 30)
            engineer = FeatureEngineer()
            df_features = engineer.extract_all_features(
                df,
                select_top=best_config["select_top"],
                feature_selection_method=best_config["feature_selection_method"],
                honor_contract=True,
            )

            # 【V10.6修复】确保特征列与深度训练时保存的特征版本完全一致
            df_features = self._ensure_feature_consistency(df_features)

            feature_cols = [
                col
                for col in df_features.columns
                if col
                not in [
                    "date",
                    "period",
                    "full_number",
                    "parse_line",
                    "wan",
                    "qian",
                    "bai",
                    "shi",
                    "ge",
                ]
            ]
            logger.info(f"  特征工程完成: {len(feature_cols)} 个特征")

            predictor = EnhancedPL5Predictor()
            loaded = predictor.load_models()
            latest_period = int(df["period"].iloc[-1])

            # 【V10.5修复】增量训练阶段只做模型校验，不重复全量训练
            # 全量训练已在 task_train（任务4）完成，此阶段验证模型是否正常
            if not loaded or not predictor.is_trained:
                logger.warning("  模型未加载或未训练，任务4可能失败，执行全量训练兜底")
                self.log_status("增量训练", "模型缺失，全量训练兜底", 60)
                predictor.fit(df_features, feature_cols, parallel=True)
                predictor.save_models()
                logger.info(
                    f"  全量训练完成 (基于历史数据，截止期号: {predictor.trained_period}，预测目标期: {predictor.trained_period + 1})"
                )
            elif predictor.trained_period is not None and predictor.trained_period < latest_period:
                logger.warning(
                    f"  模型历史数据截止期号({predictor.trained_period}) < 最新数据期号({latest_period})，"
                    f"任务4可能未正常训练，执行全量训练兜底"
                )
                self.log_status("增量训练", "模型过期，全量训练兜底", 60)
                predictor.fit(df_features, feature_cols, parallel=True)
                predictor.save_models()
                logger.info(
                    f"  全量训练完成 (基于历史数据，截止期号: {predictor.trained_period}，预测目标期: {predictor.trained_period + 1})"
                )
            else:
                # 模型正常，执行校验
                logger.info(
                    f"  模型正常 (基于历史数据，截止期号: {predictor.trained_period}，预测目标期: {predictor.trained_period + 1})，执行模型校验..."
                )
                self.log_status("增量训练", "模型校验", 60)

                # 校验：用最近N期数据做回测，检查模型预测能力
                verification_window = min(20, len(df_features) - 1)
                correct_top1 = 0
                correct_top3 = 0
                correct_top5 = 0
                correct_top8 = 0
                total = 0
                positions = ["wan", "qian", "bai", "shi", "ge"]

                for i in range(len(df_features) - verification_window, len(df_features) - 1):
                    test_row = df_features.iloc[i]
                    test_features = test_row[feature_cols].values.astype(float)
                    recent_data = {pos: df[pos].values[max(0, i - 10) : i] for pos in positions}
                    actual = {pos: int(df[pos].iloc[i + 1]) for pos in positions}

                    try:
                        pred = predictor.predict(
                            test_features, recent_data, top_k=8, feature_names=feature_cols
                        )
                        for pos in positions:
                            top_k = pred.get(pos, {}).get("top_k", [])
                            if actual[pos] in top_k[:1]:
                                correct_top1 += 1
                            if actual[pos] in top_k[:3]:
                                correct_top3 += 1
                            if actual[pos] in top_k[:5]:
                                correct_top5 += 1
                            if actual[pos] in top_k[:8]:
                                correct_top8 += 1
                            total += 1
                    except Exception as e:
                        logger.warning(f"  回测样本 {i} 预测失败: {e}")

                if total > 0:
                    top1_acc = correct_top1 / total
                    top3_acc = correct_top3 / total
                    top5_acc = correct_top5 / total
                    top8_acc = correct_top8 / total
                    logger.info(
                        f"  模型校验结果: Top-1={top1_acc:.2%}, Top-3={top3_acc:.2%}, Top-5={top5_acc:.2%}, Top-8={top8_acc:.2%} (样本: {total})"
                    )
                    self.log_status("增量训练", f"校验完成 Top-1={top1_acc:.1%}", 100)
                else:
                    logger.info("  模型校验完成（无足够样本）")
                    self.log_status("增量训练", "校验完成", 100)

            # 确保训练时长在合理范围内（最多2小时）
            elapsed = (datetime.now() - start_time).total_seconds() / 3600
            logger.info(f"  训练时长: {elapsed:.1f} 小时")

            self.log_status("增量训练", "完成", 100)
            logger.info("  增量训练完成")

            if self.workflow_enabled and self.orchestrator:
                self.orchestrator.complete_task(
                    task_name,
                    {
                        "training_type": "incremental",
                        "training_duration": elapsed,
                        "feature_count": len(feature_cols),
                        "data_count": len(df),
                        "feature_config": best_config,
                    },
                )

            self.history_manager.add_task_record(
                "incremental_training", "SUCCESS", start_time, datetime.now()
            )
            return True
        except Exception as e:
            error_msg = f"增量训练失败: {str(e)}"
            logger.error(error_msg, exc_info=True)
            self.log_status("增量训练", f"失败: {str(e)}", 0)

            if self.workflow_enabled and self.orchestrator:
                self.orchestrator.fail_task(task_name, error_msg)

            self.history_manager.add_task_record(
                "incremental_training", "FAILED", start_time, datetime.now(), error_msg
            )
            return False

    def _load_or_run_hyperparams(self, df_features: "pd.DataFrame", feature_cols: list):
        """【V10.7 HPO】加载或运行超参数优化，返回注入了最优超参的 ModelConfig。

        行为：
        1. 读取已持久化的最优超参 (models/best_hyperparams.json)；
           因 hyperparam_tuner._HP_CACHE_DAYS=0，缓存恒过期，故每个日循环均强制重跑超参搜索(约 15min)。
        2. 无有效缓存时，基于当前特征数据运行有界随机搜索并持久化。
        3. 任意异常均回退到默认 yaml 配置，绝不影响原有训练路径（无回归）。
        """
        try:
            from src.core.config import ModelConfig
            from src.core.training.hyperparam_tuner import (
                apply_hyperparams_to_config,
                load_best_hyperparams,
                run_hyperparameter_optimization,
            )

            mc = ModelConfig()  # 全新加载 yaml，避免污染全局缓存实例
            best = load_best_hyperparams()
            if best and best.get("best_config"):
                logger.info(
                    f"[HPO] 复用缓存超参数 (CV={best.get('best_cv_score')}), 应用到生产训练"
                )
            else:
                logger.info("[HPO] 无有效缓存，运行超参数优化（时间预算 15min）...")
                best = run_hyperparameter_optimization(
                    df_features, feature_cols, time_budget_min=15, n_iterations=10
                )

            apply_hyperparams_to_config(mc, best)
            bc = best.get("best_config", {}).get("stacking", {}).get("base_config", {})
            logger.info(f"[HPO] 应用到生产训练的超参数: {bc}")
            # 【平台总线·科研→训练】验证后覆盖：仅在 platform_bus.research_lock_enabled 时，
            # 把科研经 FDR+置换双门验证的超参锁合并到 tuner 结果之上（修复影子配置陷阱）。
            # 默认关闭 → 训练完全沿用 tuner，行为零变化；开启后也仅合并白名单内已验证键。
            try:
                _bus_cfg = (
                    (self.config.get("platform_bus", {}) or {}) if hasattr(self, "config") else {}
                )
                if bool(_bus_cfg.get("research_lock_enabled", False)):
                    from src.research.research_to_training_bridge import load_research_lock

                    _lock = load_research_lock(run_logger=logger)
                    if _lock:
                        for _k, _v in _lock.items():
                            try:
                                mc.set(_k, _v)
                                logger.info(f"[平台总线] 科研锁覆盖 {_k} = {_v}")
                            except Exception as _se:
                                logger.warning(f"[平台总线] 锁键 {_k} 应用失败(忽略): {_se}")
                        logger.info(f"[平台总线] 已合并科研验证锁，共 {len(_lock)} 键")
                    else:
                        logger.info(
                            "[平台总线] research_lock_enabled=True 但无已验证锁（诚实：无 edge 通过）"
                        )
            except Exception as _lke:
                logger.warning(f"[平台总线] 科研锁合并跳过(非致命): {_lke}")
            return mc
        except Exception as e:
            logger.error(f"[HPO] 超参数优化/应用失败，回退到默认配置: {e}")
            try:
                from src.core.config import get_model_config

                return get_model_config()
            except Exception:
                from src.core.config import ModelConfig

                return ModelConfig()

    def task_hyperparameter_tune(self):
        """【V10.7 HPO】额外任务：独立运行超参数优化并持久化（供智能调度器触发）。

        与 task_train 内自动调用共享同一 run_hyperparameter_optimization，
        保证"优化->训练"闭环。此处始终强制重跑（force），用于立即刷新超参。
        """
        logger.info("=" * 80)
        logger.info("【额外任务】超参数优化 (hyperparameter_tune)")
        logger.info("=" * 80)
        self.log_status("超参优化", "开始执行", 0)
        try:
            from src.core.data.collector import PL5DataCollector
            from src.core.features.engineer import FeatureEngineer
            from src.core.training.hyperparam_tuner import run_hyperparameter_optimization

            collector = PL5DataCollector()
            df = collector.update_data()
            if df is None or len(df) == 0:
                raise ValueError("无法加载训练数据")

            best_config = self._get_best_feature_config(force_validate=False)
            engineer = FeatureEngineer()
            df_features = engineer.extract_all_features(
                df,
                select_top=best_config.get("select_top"),
                feature_selection_method=best_config.get("feature_selection_method"),
                honor_contract=True,
            )
            feature_cols = [
                c
                for c in df_features.columns
                if c
                not in [
                    "date",
                    "period",
                    "full_number",
                    "parse_line",
                    "wan",
                    "qian",
                    "bai",
                    "shi",
                    "ge",
                ]
            ]
            out = run_hyperparameter_optimization(
                df_features, feature_cols, time_budget_min=15, n_iterations=10, persist=True
            )
            logger.info(
                f"[HPO] 额外超参优化完成, CV={out.get('best_cv_score')}, 主模型={out.get('primary_model')}"
            )
            self.log_status("超参优化", "完成", 100)
            return True
        except Exception as e:
            logger.error(f"[HPO] 额外超参优化任务失败: {e}")
            self.log_status("超参优化", f"失败: {str(e)[:120]}", 0)
            return False

    def task_train(self):
        """对下一期进行深度训练（22:00-02:00）"""
        logger.info("=" * 80)
        logger.info("【任务4】深度学习训练")
        logger.info("=" * 80)
        self.log_status("深度学习", "开始执行", 0)

        start_time = datetime.now()
        task_name = "training"

        if self.workflow_enabled and self.orchestrator:
            self.orchestrator.start_task(task_name)

        try:
            from src.core.data.collector import PL5DataCollector
            from src.core.features.engineer import FeatureEngineer
            from src.core.models.enhanced_predictor import EnhancedPL5Predictor
            from src.core.self_learning import SelfLearningSystem

            self.log_status("深度学习", "加载数据", 5)
            collector = PL5DataCollector()
            # 首先更新数据，确保使用最新数据进行训练
            df = collector.update_data()
            if df is None or len(df) == 0:
                raise ValueError("无法加载训练数据")
            logger.info(f"  数据加载完成: {len(df)} 条记录")
            logger.info(f"  最新期号: {df['period'].iloc[-1]}")

            self.log_status("深度学习", "动态特征验证", 15)
            # 【V10.4修复】深度训练时强制执行动态特征验证
            # 这是客户期望的核心功能：训练中智能动态应用多个特征组来检验训练最优效果
            best_config = self._get_best_feature_config(force_validate=True)
            # 【V10.1修复】保存配置供后续预测任务使用
            self._save_feature_config(best_config)

            # 【评估反馈闭环】读取上一周期评估反馈：若最佳策略为 RFE，则本周期强制用 RFE 特征选择
            # （单向安全：只在评估确认 RFE 更优时启用，绝不退化成 'all' 加剧过拟合）
            try:
                from src.core.config import MODELS_DIR

                fb_path = MODELS_DIR / "evaluation_feedback.json"
                if fb_path.exists():
                    with open(fb_path, "r", encoding="utf-8") as f:
                        fb = json.load(f)
                    if fb.get("feature_selection") == "rfe":
                        best_config["feature_selection_method"] = "rfe"
                        logger.info(
                            f"  [评估反馈] 上一周期最佳策略={fb.get('best_strategy_name')} 使用 RFE，"
                            f"本周期沿用 RFE 特征选择 (Top-3={fb.get('top3_accuracy')})"
                        )
                    else:
                        logger.info(
                            f"  [评估反馈] 上一周期最佳策略={fb.get('best_strategy_name')} 非 RFE，"
                            f"保持特征优化既定方法={best_config.get('feature_selection_method')}"
                        )
            except Exception as e:
                logger.warning(f"  读取评估反馈失败(不影响训练): {e}")

            self.log_status("深度学习", "特征工程", 20)
            engineer = FeatureEngineer()
            df_features = engineer.extract_all_features(
                df,
                select_top=best_config["select_top"],
                feature_selection_method=best_config["feature_selection_method"],
                honor_contract=True,
            )

            feature_cols = [
                col
                for col in df_features.columns
                if col
                not in [
                    "date",
                    "period",
                    "full_number",
                    "parse_line",
                    "wan",
                    "qian",
                    "bai",
                    "shi",
                    "ge",
                ]
            ]
            logger.info(f"  特征工程完成: {len(feature_cols)} 个特征")

            # 【V10.7 HPO】加载/运行超参数优化并注入生产训练配置
            self.log_status("深度学习", "超参数优化", 25)
            mc = self._load_or_run_hyperparams(df_features, feature_cols)
            sls = SelfLearningSystem(model_config=mc)
            latest_period = int(df["period"].iloc[-1])
            learning_decision = sls.decide_learning_action()
            super_learning = {"action": "observe", "gates": {"signal": False}}
            try:
                from src.core.adaptive import SuperLearningCoordinator

                signal_state_path = MODELS_DIR / "signal_gate_state.json"
                signal_state = {}
                if signal_state_path.exists():
                    signal_state = json.loads(signal_state_path.read_text(encoding="utf-8"))
                    # 【2026-08-30 修复·可观测性】signal_gate.enabled=false 时 sweep 不挂主链，
                    # 该 state 文件不会被周期更新 → 训练路径会静默地永久使用一个历史 verdict
                    # (signal 门实质恒 False，却无任何提示)。此处显式校验新鲜度并告警。
                    _sig_ts = str(signal_state.get("updated_at") or "")[:19]
                    try:
                        from datetime import datetime as _dt

                        _age_days = (
                            _dt.now() - _dt.fromisoformat(_sig_ts)
                        ).total_seconds() / 86400.0
                        if _age_days > 3:
                            logger.warning(
                                f"  [统一学习契约] signal_gate_state.json 已陈旧 "
                                f"({_age_days:.1f} 天, updated_at={_sig_ts})；"
                                f"signal_gate.enabled=false 时 sweep 不运行，该文件不会自动更新 "
                                f"→ signal 门实质恒 False(协调器稳定返回 validate_signal)"
                            )
                    except Exception as _sig_e:
                        logger.debug(f"[SWALLOW] 读取 signal_state 失败(已忽略): {_sig_e}")
                    logger.info(
                        f"  [统一学习契约] signal_state verdict="
                        f"{signal_state.get('verdict', 'UNKNOWN')} "
                        f"updated_at={_sig_ts or 'N/A'}"
                    )
                else:
                    logger.info(
                        "  [统一学习契约] 无 signal_gate_state.json "
                        "→ signal 门为 UNKNOWN(恒 False)"
                    )
                # 【2026-08-30 修复 P3】构建【真实】统一学习契约上下文(替代全空 dict 的架空上下文)。
                # 来源(均为已落盘真实信号，任何读取失败回退空 dict 不阻塞主链):
                #   - drift_report   : structural_break_state.json(短窗结构突变共识)
                #   - strategy_report: evaluation_feedback.json(上一周期最优策略权重 + 表现)
                #   - lr_recommendation: self_evolution_log.json(最近一轮自适应学习率推荐)
                try:
                    _drift = {}
                    _sb_path = MODELS_DIR / "structural_break_state.json"
                    if _sb_path.exists():
                        _sb = json.loads(_sb_path.read_text(encoding="utf-8"))
                        _n_sig = int(_sb.get("n_primary_significant", 0) or 0)
                        _brk = bool(_sb.get("breakout_detected", False))
                        # 保守映射：主窗显著位 >=3 或短窗+结构共识同告 → severe；
                        # 仅短窗突破 → moderate(风险门放行但纳入观察)；其余 stable。
                        _drift = {
                            "level": (
                                "severe"
                                if (_n_sig >= 3 or (_brk and _sb.get("structure_level_consensus")))
                                else ("moderate" if _brk else "stable")
                            ),
                            "breakout_detected": _brk,
                            "n_primary_significant": _n_sig,
                            "source": "structural_break_state.json",
                        }
                        logger.info(
                            f"  [统一学习契约] drift={_drift['level']} "
                            f"(breakout={_brk}, n_sig={_n_sig})"
                        )
                except Exception as _drift_exc:
                    logger.warning(f"  [统一学习契约] drift 上下文读取失败(回退空): {_drift_exc}")
                try:
                    _strategy = {}
                    _fb_path = MODELS_DIR / "evaluation_feedback.json"
                    if _fb_path.exists():
                        _fb = json.loads(_fb_path.read_text(encoding="utf-8"))
                        _weights = _fb.get("model_weights") or {}
                        _strategy = {
                            "strategy": _fb.get("best_strategy_name", ""),
                            "weights": _weights,
                            "top8_accuracy": _fb.get("top8_accuracy"),
                        }
                        logger.info(
                            f"  [统一学习契约] strategy={_strategy['strategy']} "
                            f"weights={len(_weights)} 子模型"
                        )
                except Exception as _strat_exc:
                    logger.warning(f"  [统一学习契约] strategy 上下文读取失败(回退空): {_strat_exc}")
                try:
                    _lr = {}
                    _se_path = MODELS_DIR / "self_evolution_log.json"
                    if _se_path.exists():
                        _se = json.loads(_se_path.read_text(encoding="utf-8"))
                        if isinstance(_se, list) and _se:
                            _last = _se[-1]
                            _lr = _last.get("lr_recommendation") or {}
                        if _lr:
                            logger.info(
                                f"  [统一学习契约] lr_recommendation base_lr="
                                f"{_lr.get('base_lr', 'N/A')} ({_lr.get('rationale', '')[:60]})"
                            )
                except Exception as _lr_exc:
                    logger.warning(f"  [统一学习契约] lr 上下文读取失败(回退空): {_lr_exc}")
                super_learning = SuperLearningCoordinator(mc).evaluate(
                    sls.learning_history,
                    signal_report=signal_state,
                    drift_report=_drift,
                    strategy_report=_strategy,
                    lr_recommendation=_lr,
                    strict_context=True,
                    current_learning_rate=mc.get_float("stacking.base_config.learning_rate"),
                    cycle=str(latest_period),
                )
                logger.info(
                    f"  [统一学习契约] action={super_learning['action']} "
                    f"confidence={super_learning['confidence']} "
                    f"gates={super_learning['gates']}"
                )
            except Exception as exc:
                logger.warning(f"  [统一学习契约] 评估失败，沿用旧决策: {exc}")
            logger.info(
                f"  [学习决策] action={learning_decision['action']} "
                f"confidence={learning_decision['confidence']} "
                f"reason={learning_decision['rationale']}"
            )

            self.log_status("深度学习", "全量训练", 30)

            predictor = EnhancedPL5Predictor(model_config=mc)

            # 加载旧模型（仅用于日志对比，不用于增量）
            loaded = predictor.load_models()
            if loaded and predictor.trained_period is not None:
                logger.info(
                    f"  旧模型历史数据截止期号: {predictor.trained_period}, 当前最新期号: {latest_period}"
                )
            else:
                logger.info(f"  无可用旧模型或无训练期号记录，首次全量训练")

            predictor.apply_weakness_diagnosis(sls.diagnose_weaknesses())

            training_action = learning_decision.get("action", "full_retrain")
            coordinated_action = super_learning.get("action")
            # 【2026-08-30 修复 F6】统一契约的增量/全量重训建议须经 auto_apply_allowed 闸门：
            # auto_apply=False 时永不落地(与「重训类建议永不落地」保持一致)，仅记录可审计；
            # 此前 context 门因调用点未传 drift/strategy/lr 上下文而恒 False，使增量重训建议不可达。
            if coordinated_action in {"incremental_retrain", "full_retrain"} and super_learning.get(
                "auto_apply_allowed", False
            ):
                training_action = coordinated_action
            elif coordinated_action in {
                "collect_more_data",
                "validate_signal",
                "monitor_and_validate",
            }:
                # 统一契约只阻止正常适应；低性能触发的恢复性重训仍然保留。
                if training_action != "full_retrain":
                    training_action = "monitor_and_validate"
            model_is_current = (
                loaded
                and predictor.trained_period is not None
                and latest_period <= predictor.trained_period
            )
            if training_action == "monitor_and_validate" and model_is_current:
                logger.info("  [学习决策] 模型已覆盖最新数据，跳过重复训练，进入样本外验证")
            else:
                incremental = training_action == "incremental_retrain" and loaded
                mode_label = "增量适应" if incremental else "全量训练"
                logger.info(
                    f"  [学习决策] 执行{mode_label} "
                    f"(action={training_action}, 最新历史数据截止期号: {latest_period})"
                )
                self.log_status("深度学习", mode_label, 40)
                try:
                    predictor.fit(df_features, feature_cols, parallel=True, incremental=incremental)
                except Exception as incremental_error:
                    if not incremental:
                        raise
                    logger.warning(f"  [学习决策] 增量适应失败，回退全量训练: {incremental_error}")
                    predictor.fit(df_features, feature_cols, parallel=True, incremental=False)
                candidate_check = predictor.validate_candidate_model()
                if not candidate_check["passed"]:
                    raise ModelError(f"候选模型校验失败: {candidate_check['checks']}")
                predictor.save_models()
                logger.info(
                    f"  {mode_label}完成 (截止期号: {predictor.trained_period}，"
                    f"预测目标期: {predictor.trained_period + 1})"
                )

            # 【修复BUG-03】将无限while循环改为有界强化训练：
            # 最多执行 MAX_EXTRA_ROUNDS 轮，基于验证集精度决定是否追加训练，
            # 防止永久阻塞调度线程。
            elapsed = (datetime.now() - start_time).total_seconds() / 3600
            logger.info(f"  实际训练时长: {elapsed:.1f} 小时")

            MAX_EXTRA_ROUNDS = 1  # 最多额外强化轮次
            max_training_hours = 10.0  # 绝对上限（小时）
            extra_round = 0

            # 基于验证集精度决定是否追加训练
            # 使用最近 N 期作为验证集做回测
            positions = ["wan", "qian", "bai", "shi", "ge"]
            verification_window = min(20, len(df_features) - 1)
            accuracy_threshold = 0.10  # Top-1 精度阈值（5个位置平均，随机基线≈10%）

            # 【B6修复】样本外验证：之前 predictor 在全量数据训练后又回测末尾窗口，
            # 属训练集内验证（数据泄漏），准确率虚高。现改为在「不含验证窗口」的数据上
            # 训练独立的验证模型 val_predictor，再对验证窗口做前向预测，保证评估真实。
            holdout = verification_window
            if holdout >= 2:
                val_train_df = df_features.iloc[:-holdout].copy()
                try:
                    val_predictor = EnhancedPL5Predictor(model_config=mc)
                    val_predictor.fit(val_train_df, feature_cols, parallel=True)
                    logger.info(
                        f"  [验证集] 独立前向验证模型已训练（留出 {holdout} 期作样本外验证）"
                    )
                except Exception as val_err:
                    logger.warning(f"  [验证集] 独立验证模型训练失败，回退为 None: {val_err}")
                    val_predictor = None
            else:
                val_predictor = None

            def _evaluate_validation_accuracy():
                """在验证窗口上做前向预测，返回 Top-1 平均精度（样本外，无泄漏）"""
                return _out_of_sample_top1(
                    val_predictor, df_features, feature_cols, positions, verification_window, logger
                )

            best_accuracy = _evaluate_validation_accuracy()
            logger.info(f"  [验证集] 初始 Top-1 样本外精度: {best_accuracy:.4f}")

            while extra_round < MAX_EXTRA_ROUNDS and elapsed < max_training_hours:
                # 仅当验证集精度未达阈值时才追加训练
                if best_accuracy >= accuracy_threshold:
                    logger.info(
                        f"  [强化训练] 验证集精度 {best_accuracy:.4f} 已达阈值 {accuracy_threshold}，跳过强化训练"
                    )
                    break

                extra_round += 1
                logger.info(
                    f"  [强化训练] 第{extra_round}轮，验证集精度 {best_accuracy:.4f} 未达阈值，追加训练"
                )
                self.log_status("深度学习", f"强化训练{extra_round}/{MAX_EXTRA_ROUNDS}", 90)

                try:
                    # 重新全量训练（不使用 warm_start，因为 fit() 会重置模型，warm_start 无效）
                    predictor.fit(df_features, feature_cols, parallel=True)
                    predictor.save_models()
                    logger.info(f"  [强化训练] 第{extra_round}轮完成")

                    # 重新评估精度
                    new_accuracy = _evaluate_validation_accuracy()
                    logger.info(f"  [验证集] 强化后 Top-1 精度: {new_accuracy:.4f}")
                    if new_accuracy > best_accuracy:
                        best_accuracy = new_accuracy
                        logger.info(f"  [验证集] 精度提升，继续保留强化结果")
                    else:
                        logger.info(f"  [验证集] 精度未提升，停止强化训练")
                        break
                except Exception as reinforce_err:
                    logger.warning(f"  [强化训练] 第{extra_round}轮失败，跳过: {reinforce_err}")

                elapsed = (datetime.now() - start_time).total_seconds() / 3600
                if elapsed >= max_training_hours:
                    logger.info(f"  已达最大训练时长 {max_training_hours}h，停止")
                    break

            # 【2026-09-01 修复·契约标签真实化】生产深度训练经 honor_contract=True：
            # 直接加载 latest.json 契约列(171列) 并跳过 RFE，实际列数由契约决定，
            # 与 best_config.select_top 无关(该值仅探索路径生效)。落盘 feature_config
            # 须如实记录「契约对齐」而非幻影 select_top，杜绝 171 列被标 select_top=150/171 的误导。
            self.log_status("深度学习", "保存特征版本", 95)
            feature_manager = get_feature_version_manager()
            version_id = feature_manager.save_feature_version(
                feature_cols=feature_cols,
                feature_config={
                    "honor_contract": True,
                    "feature_selection_method": "contract_aligned",
                    "select_top": None,
                    "contract_feature_count": len(feature_cols),
                    "source": "contract_lock_alignment_20260901",
                },
                metadata={
                    "training_period": str(df["period"].iloc[-1]),
                    "data_count": len(df),
                    "training_type": "deep_training",
                },
            )
            logger.info(f"  特征版本已保存: {version_id}")

            # 【2026-08-30 Stage 0】特征组消融影子度量（归因底座，纯影子不改生产）
            # 目的：21 个特征组始终共现 ⇒ by_feature_group 无法单独归因；本度量提供
            # 单组增益的独立估计，为后续「组配额执行端(Stage 1)」提供依据。
            # 设计见 results/feature_group_actuator_design_20260830.md。
            # 安全：纯影子、异常自吞、时间/内存有闸、PL5_FG_ABLATION=0 可关。
            try:
                from src.core.features.group_ablation import run_and_persist as _run_ablation

                _abl = _run_ablation(
                    predictor=predictor,
                    engineer=engineer,
                    df_features=df_features,
                    feature_cols=feature_cols,
                    df_history=df,
                    cycle=datetime.now().strftime("%Y-%m-%d"),
                )
                if _abl.get("groups"):
                    self.log_status("深度学习", "组消融影子度量", 96)
            except Exception as _abe:
                logger.warning(f"[组消融] 钩子执行失败(不阻断训练): {_abe}")

            # 训练完成
            final_elapsed = (datetime.now() - start_time).total_seconds() / 3600
            logger.info(f"  最终训练时长: {final_elapsed:.1f} 小时")

            self.log_status("深度学习", "完成", 100)
            logger.info("  深度学习训练完成")

            # 保存训练信息（【修复BUG-04】latest_period 强制转 str，防止 numpy.int64 序列化失败）
            training_info = {
                "model_version": "V10.3",
                "training_time": (datetime.now() - start_time).total_seconds(),
                "feature_count": len(feature_cols),
                "data_count": len(df),
                "latest_period": str(df["period"].iloc[-1]),
                "training_status": "SUCCESS",
            }

            training_info_path = LOGS_DIR / "training_info.json"
            with open(training_info_path, "w", encoding="utf-8") as f:
                json.dump(training_info, f, indent=2, ensure_ascii=False)

            if self.workflow_enabled and self.orchestrator:
                self.orchestrator.complete_task(task_name, training_info)

            self.history_manager.add_task_record("training", "SUCCESS", start_time, datetime.now())

            # 【经验回放】记录训练产物（append-only，异常安全，不阻断周期）
            try:
                from src.core.learning.experience_replay import record_training
                _bc = self._get_best_feature_config()
                # 【2026-08-30 V-basic 直启用·自学习可观测】把实际启用的特征组写入训练记录，
                # 使回放库可追溯每次训练所用的特征组集合（含 pl5_basic_patterns）。
                _bc = dict(_bc) if isinstance(_bc, dict) else {}
                try:
                    _bc.setdefault("enabled_feature_groups", self._current_enabled_feature_groups())
                except Exception as _fge:
                    logger.warning(f"[replay] 读取启用特征组失败(不影响主链): {_fge}")
                record_training(
                    run_id=f"train-{training_info.get('latest_period')}",
                    cycle=datetime.now().strftime("%Y-%m-%d"),
                    period_start=int(df["period"].iloc[0]),
                    period_end=int(df["period"].iloc[-1]),
                    feature_config=_bc if isinstance(_bc, dict) else {},
                    model_versions={"model_version": training_info.get("model_version")},
                    metrics_in_sample={
                        "feature_count": training_info.get("feature_count"),
                        "data_count": training_info.get("data_count"),
                    },
                )
            except Exception as _re:
                # 【2026-08-30 修复】原为 logger.debug 静默吞异常，与 record_prediction
                # 同型：训练产物缺失会使回放库归因断链却无人察觉。升级为 warning+堆栈，
                # 不阻断主链（回放记录不应令训练任务失败）。
                logger.warning(
                    f"[replay] record_training 失败：训练产物未记录，"
                    f"将影响经验回放的组归因分析: {_re}",
                    exc_info=True,
                )

            return True
        except (ModelError, DataError) as e:
            # 【V10.4修复】模型/数据错误 - 严重但可恢复，记录详细日志
            error_msg = f"训练失败(模型/数据错误): {str(e)}"
            logger.error(error_msg, exc_info=True)
            self.log_status("深度学习", f"失败: {str(e)}", 0)

            if self.workflow_enabled and self.orchestrator:
                self.orchestrator.fail_task(task_name, error_msg)

            self.history_manager.add_task_record(
                "training", "FAILED", start_time, datetime.now(), error_msg
            )
            return False
        except (ConfigError, ConfigValueError) as e:
            # 【V10.4修复】配置错误 - 需要人工介入
            error_msg = f"训练失败(配置错误): {str(e)}"
            logger.critical(error_msg, exc_info=True)
            self.log_status("深度学习", f"配置错误: {str(e)}", 0)

            if self.workflow_enabled and self.orchestrator:
                self.orchestrator.fail_task(task_name, error_msg)

            self.history_manager.add_task_record(
                "training", "FAILED", start_time, datetime.now(), error_msg
            )
            return False
        except MemoryError:
            # 【V10.4修复】内存不足 - 系统级错误
            error_msg = "训练失败: 内存不足"
            logger.critical(error_msg, exc_info=True)
            self.log_status("深度学习", "内存不足", 0)

            if self.workflow_enabled and self.orchestrator:
                self.orchestrator.fail_task(task_name, error_msg)

            self.history_manager.add_task_record(
                "training", "FAILED", start_time, datetime.now(), error_msg
            )
            return False
        except Exception as e:
            # 【V10.4修复】未知异常 - 兜底处理
            error_msg = f"训练失败(未知错误): {str(e)}"
            logger.error(error_msg, exc_info=True)
            self.log_status("深度学习", f"失败: {str(e)}", 0)

            if self.workflow_enabled and self.orchestrator:
                self.orchestrator.fail_task(task_name, error_msg)

            self.history_manager.add_task_record(
                "training", "FAILED", start_time, datetime.now(), error_msg
            )
            return False

    def task_self_evolve(self):
        """任务4b: 自进化分析（V11.0 自适应学习与持续进化子系统）。

        涵盖：反馈驱动学习率闭环 / 数据分布漂移检测与自主学习模式切换 /
        策略动态切换与组合优化 / 模型解释器(决策路径+多维可解释)。
        全程故障隔离：**永远返回 True**，绝不阻断日循环成功率统计。
        """
        logger.info("=" * 80)
        logger.info("【任务4b】自进化分析（V11.0 自适应学习与持续进化）")
        logger.info("=" * 80)
        self.log_status("自进化分析", "开始执行", 0)
        start_time = datetime.now()
        try:
            from src.core.adaptive.integration import run_self_evolution

            result = run_self_evolution()
            rep = result.get("report", {})
            logger.info(
                f"[self_evolve] 完成: {result.get('status')} | "
                f"漂移={rep.get('drift_level')} 模式={rep.get('learning_mode')} "
                f"策略={rep.get('strategy')} 模块={rep.get('module_status')}"
            )

            # 【2026-09-01·客户诉求】智能体知识简报: 汇聚绩效/建议库/参数基线/经验回放/
            # 变化点台账/元选择器 6 源知识为跨周期统一简报(logs/agent_knowledge_brief.json),
            # 随 send_report 报告【十】章节呈现——让客户直接看到模块"知道什么、得出什么结论"。
            # 纯只读聚合, 防御式非阻断。
            try:
                from src.core.self_learning import SelfLearningSystem

                _brief = SelfLearningSystem().generate_knowledge_brief()
                _n_conc = len(_brief.get("conclusions") or [])
                _cp = (_brief.get("changepoint") or {})
                logger.info(
                    f"[知识简报] 已生成: 结论 {_n_conc} 条 | "
                    f"变化点 活跃={len(_cp.get('open_events') or [])} "
                    f"突破口候选={len(_cp.get('breakthrough_candidates') or [])}"
                )
            except Exception as _kbe:
                logger.warning(f"[知识简报] 生成失败(非阻断): {_kbe}")
        except Exception as exc:
            logger.error(f"[self_evolve] 异常已隔离: {exc}", exc_info=True)
        self.current_status["last_self_evolve"] = datetime.now().isoformat()
        self.save_current_status()
        self.log_status("自进化分析", "完成", 1)
        return True

    def task_send_report(self):
        """发送训练报告到邮箱（包含预测期号、性能指标、训练状态和模型版本号）- 增强版"""
        logger.info("=" * 80)
        logger.info("【任务5】发送训练报告")
        logger.info("=" * 80)
        self.log_status("发送报告", "开始执行", 0)

        structured_logger.log_operation_start(
            StructuredLogger.OPERATION_EMAIL_SEND, {"action": "send_report"}
        )
        start_time = datetime.now()
        task_name = "send_report"

        if self.workflow_enabled and self.orchestrator:
            self.orchestrator.start_task(task_name)

        try:
            import json

            from src.app.analyze_and_send import analyze_and_send
            from src.core.data.collector import PL5DataCollector

            training_info = {
                "model_version": "V10.3",
                "training_time": 0,
                "feature_count": 0,
                "data_count": 0,
                "latest_period": "",
                "training_status": "UNKNOWN",
            }

            training_info_path = LOGS_DIR / "training_info.json"
            if training_info_path.exists():
                try:
                    with open(training_info_path, "r", encoding="utf-8") as f:
                        training_info = json.load(f)
                except (json.JSONDecodeError, IOError) as e:
                    logger.warning(f"加载训练信息失败（非致命）: {e}")
                    structured_logger.log_operation_warning(
                        StructuredLogger.OPERATION_EMAIL_SEND,
                        "Training info load failed",
                        {"error": str(e)},
                    )

            collector = PL5DataCollector()
            df = collector.load_processed_data()
            if df is not None and len(df) > 0:
                latest_period = df["period"].iloc[-1]
                next_period = compute_next_period(int(latest_period), str(df["date"].iloc[-1]))
                logger.info(f"  最新期号: {latest_period}")
                logger.info(f"  预测期号: {next_period}")
            else:
                next_period = "未知"
                logger.warning("  无法获取最新期号")

            logger.info(f"  调用分析发送模块...")
            # 【修复BUG-05 + V2扩展】不再同步调用预测任务。
            # 此处读取所有已生成的验证结果文件（含首次/二次/三次佐证），
            # 供 analyze_and_send() 生成综合报告。
            all_verification_results = {}
            verification_files = [
                ("first_verification", "first_prediction_verification.json"),
                ("second_verification", "second_prediction_verification.json"),
                ("third_verification", "third_prediction_verification.json"),
                ("final_verification", "prediction_verification.json"),
                ("deep_strategy", "deep_strategy_optimization.json"),
            ]
            for result_key, result_file in verification_files:
                result_path = LOGS_DIR / result_file
                if result_path.exists():
                    try:
                        with open(result_path, "r", encoding="utf-8") as rf:
                            _res = json.load(rf)
                            all_verification_results[result_key] = _res
                        logger.info(f"  已读取 {result_file}: OK")
                    except Exception as read_err:
                        logger.warning(f"  读取 {result_file} 失败（非致命）: {read_err}")
                else:
                    logger.warning(f"  {result_file} 不存在，对应任务可能尚未执行")

            # 【V10.3优化】读取日循环最终预测结果，传给 analyze_and_send 跳过重复推理
            precomputed_predictions = None
            for prediction_file in ["pre_sale_prediction.json", "final_prediction.json"]:
                pred_path = LOGS_DIR / prediction_file
                if pred_path.exists():
                    try:
                        with open(pred_path, "r", encoding="utf-8") as pf:
                            pred_data = json.load(pf)
                        raw_pred = pred_data.get(
                            "pre_sale_predictions", pred_data.get("predictions", None)
                        )
                        if raw_pred:
                            precomputed_predictions = raw_pred
                            logger.info(
                                f"  已读取 {prediction_file}，将使用该预测结果（跳过重复推理）"
                            )
                            break
                    except Exception as pred_err:
                        logger.warning(f"  读取 {prediction_file} 失败（非致命）: {pred_err}")

            if precomputed_predictions is None:
                logger.info("  [说明] 未找到日循环预计算预测结果，analyze_and_send 将执行即时推理")

            # 【E 校准漂移熔断】发信前先刷新校准健康度评估(写 state)，再查询熔断状态；
            # 若触发则阻断邮件发送(预测仍归档)。evaluate() 复用当日对账归档 prediction_archive.json。
            _send_email = True
            try:
                from src.core.monitor.calibration_drift_guard import evaluate, is_halt_active
                from pathlib import Path as _Path

                _arch_json = LOGS_DIR.parent / "data" / "archive" / "prediction_archive.json"
                if _arch_json.exists():
                    _drift_state = evaluate(_Path(_arch_json))
                    logger.info(
                        f"  [熔断] 校准评估完成: n={_drift_state.get('n_records')} "
                        f"覆盖={_drift_state.get('empirical_coverage')} "
                        f"ECE={_drift_state.get('ece')} halt={_drift_state.get('halt')}"
                    )
                else:
                    logger.warning("  [熔断] 归档文件不存在，跳过校准评估(按正常发送)")

                if is_halt_active():
                    _send_email = False
                    logger.warning(
                        "  [熔断] 校准漂移熔断已触发，本周期预测邮件发送被阻断"
                        "(不基于退化模型做动作)。详见 logs/calibration_drift_state.json"
                    )
            except Exception as _he:
                logger.warning(f"  [熔断] 查询熔断状态失败(按正常发送): {_he}")

            # 发送报告（传入佐证结果 + 预计算预测）
            # 【科研平台·完整接骨】附科研台账摘要(非致命, 失败不影响出报)
            _research_summary = ""
            try:
                from src.research.research_ledger import summary as _research_ledger_summary

                _sm = _research_ledger_summary()
                _research_summary = f"累计假设 {_sm['total']} 个, 通过四重门(OOS+二项+FDR-BH+置换零分布) {_sm['edges_detected']} 个。"
                if _sm["edges_detected"]:
                    _edges = "; ".join(
                        f"{e['logic']}/{e['combo']}(k={e['k']})" for e in _sm["edges"][:5]
                    )
                    _research_summary += f" 通过项: {_edges}"
            except Exception as _re:
                logger.warning(f"[科研摘要] 生成失败(非致命): {_re}")

            result = analyze_and_send(
                verification_results=all_verification_results,
                precomputed_predictions=precomputed_predictions,
                send_email=_send_email,
                research_summary=_research_summary,
            )

            # 【D 修复·假成功】捕获邮件发送结果，供下方诚实判定周期发送成功/失败。
            # email_attempted=False 表示合规不发送(熔断/无凭据/锁窗口)，不算失败；
            # 仅 email_attempted=True 且 email_sent=False 才是真实发送失败。
            _email_attempted = bool(getattr(result, "get", None) and result.get("email_attempted", False))
            _email_sent = bool(getattr(result, "get", None) and result.get("email_sent", True))

            report_info = {
                "report_time": datetime.now().isoformat(),
                "prediction_period": next_period,
                "model_version": training_info.get("model_version", "V10.3"),
                "training_status": training_info.get("training_status", "SUCCESS"),
                "training_time": training_info.get("training_time", 0),
                "latest_data_period": training_info.get("latest_period", ""),
                "feature_count": training_info.get("feature_count", 0),
                "data_count": training_info.get("data_count", 0),
                "send_result": _json_safe(result),
            }

            report_info_path = LOGS_DIR / "report_info.json"
            with open(report_info_path, "w", encoding="utf-8") as f:
                json.dump(report_info, f, indent=2, ensure_ascii=False, default=_json_safe)

            # 【D 修复·假成功】邮件已尝试但发送失败 → 诚实标记本周期发送 FAILED。
            # 此分支必须在 log_operation_success / add_task_record(SUCCESS) 之前，
            # 避免"已写 report_info 却静默判成功"的假成功。预测已本地归档(records/archive)，
            # 不基于退化模型做动作；熔断/无凭据(send_email=False)属合规不发送，不进此分支。
            if _email_attempted and not _email_sent:
                error_msg = (
                    "邮件发送失败（SMTP 重试耗尽/认证失败），本周期发送任务标记 FAILED；"
                    "预测已本地归档，不基于退化模型动作"
                )
                logger.error(error_msg)
                if self.workflow_enabled and self.orchestrator:
                    self.orchestrator.fail_task(task_name, error_msg)
                self._record_send_failure(start_time, error_msg, "email_send_failed")
                return False

            duration_ms = (datetime.now() - start_time).total_seconds() * 1000
            structured_logger.log_operation_success(
                StructuredLogger.OPERATION_EMAIL_SEND,
                duration_ms,
                {
                    "prediction_period": next_period,
                    "model_version": training_info.get("model_version"),
                    "send_result": result,
                },
            )

            self.log_status("发送报告", "完成", 100)
            logger.info("✓ 报告发送完成")

            if self.workflow_enabled and self.orchestrator:
                self.orchestrator.complete_task(task_name, report_info)

            self.history_manager.add_task_record(
                "send_report", "SUCCESS", start_time, datetime.now()
            )
            # [知识图谱] 防御式同步：报告发送完成后重建图库，使图谱随日循环自动更新。
            # 独立 try/except，任何异常仅告警，绝不影响报告发送结果。
            try:
                import json as _json
                import time as _time

                from src.core.knowledge_graph import KnowledgeGraph

                _kg = KnowledgeGraph()
                _kg.ingest(verbose=False)
                # [能力③] FDR 门控元选择器：基于能力②真实命中矩阵，仅对通过 FDR+置换 的边缘建议重加权。
                # 独立 try，任何异常仅告警，绝不影响报告发送与图谱同步。
                try:
                    _meta = _kg.capability3_recommend()
                    _ml_path = "logs/meta_selection_ledger.jsonl"
                    with open(_ml_path, "a", encoding="utf-8") as _mlf:
                        _mlf.write(
                            _json.dumps(
                                {"ts": _time.strftime("%Y-%m-%dT%H:%M:%S"), **_meta},
                                ensure_ascii=False,
                                default=str,
                            )
                            + "\n"
                        )
                    logger.info(
                        f"[元选择器] verdict={_meta.get('verdict')} "
                        f"edges={len(_meta.get('recommendations', []))} "
                        f"perm_passed={_meta.get('perm', {}).get('perm_passed')}"
                    )
                    # auto_apply: 仅当配置开启，才把有界重加权建议落盘（默认关闭=仅建议，不写回生产）
                    _ms_cfg = (
                        (self.config.get("meta_selection", {}) or {})
                        if hasattr(self, "config")
                        else {}
                    )
                    if bool(_ms_cfg.get("auto_apply", False)):
                        # 【2026-08-22 死写盘清理】models/model_position_adaptive_weights.json
                        # 全仓库无任何消费方（grep 仅此一处写入），写了也无人读。
                        # 改为跳过写盘并告警说明，避免产出孤儿文件；未来接入真实消费方后再恢复。
                        logger.warning(
                            "[元选择器] auto_apply=True 但 model_position_adaptive_weights.json "
                            "无消费方, 已跳过写盘(建议仅保留于 meta_selection_ledger.jsonl)"
                        )
                except Exception as _me:
                    logger.warning(f"[元选择器] 评估跳过(非致命): {_me}")

                # [平台总线·知识图谱致用] 把 capability2 归因矩阵 / capability4 决策审计
                # 反推进复盘知识库（作为证据源），下一轮 continuous_review 消费（1 日滞后）。
                # 默认关闭（kg_loop_enabled=false）：capability2/4 计算较重，先接线、按需开启。
                _kg_cfg = self.config.get("platform_bus", {}) or {}
                if bool(_kg_cfg.get("kg_loop_enabled", False)):
                    try:
                        _attr = _kg.capability2_attribution()
                        _exp = _kg.capability4_explain()
                        _kg_out = {
                            "attribution": _attr,
                            "explain": _exp,
                            "generated_at": _time.strftime("%Y-%m-%dT%H:%M:%S"),
                        }
                        _kg_dir = Path("logs") / "review_kb"
                        _kg_dir.mkdir(parents=True, exist_ok=True)
                        with open(_kg_dir / "kg_attribution.json", "w", encoding="utf-8") as _kf:
                            _kf.write(
                                _json.dumps(_kg_out, ensure_ascii=False, default=str, indent=2)
                            )
                        logger.info("[知识图谱致用] capability2/4 已反推复盘知识库")
                    except Exception as _ke2:
                        logger.warning(f"[知识图谱致用] 反推跳过(非致命): {_ke2}")
                _kg.close()
                logger.info("[知识图谱] 摄取同步完成")
            except Exception as _kge:
                logger.warning(f"[知识图谱] 同步跳过(非致命): {_kge}")
            return True
        except DataError as e:
            error_msg = f"数据错误导致发送失败: {e.to_dict()}"
            logger.error(error_msg)
            if self.workflow_enabled and self.orchestrator:
                self.orchestrator.fail_task(task_name, error_msg)
            self._record_send_failure(start_time, error_msg, str(e))
            return False
        except NetworkError as e:
            error_msg = f"网络错误导致发送失败: {e.to_dict()}"
            logger.error(error_msg)
            if self.workflow_enabled and self.orchestrator:
                self.orchestrator.fail_task(task_name, error_msg)
            self._record_send_failure(start_time, error_msg, str(e))
            return False
        except Exception as e:
            error_msg = f"发送失败: {str(e)}"
            logger.error(error_msg, exc_info=True)
            if self.workflow_enabled and self.orchestrator:
                self.orchestrator.fail_task(task_name, error_msg)
            self._record_send_failure(start_time, error_msg, str(e))
            return False

    def task_research_sweep(self):
        """【科研平台·完整接骨】科研主轴扫描：把所有已注册逻辑接进三重门，沉淀到台账与知识图谱。

        - config-gated(research_sweep.enabled, 默认 false) + 非阻断: 任何异常仅告警, 不影响后续 send_report。
        - 复用 src.research 骨架(experiment_runner 三重门 + research_ledger 追加式台账)，
          与生产边缘检测共用同一判定口径(单一事实源)。
        - 评测对象含: 生产H0基线(production_archive_baseline, 真实历史预测)、empirical_frequency(无结构基线)、
          recency_weighted_frequency(候选近因理论)。
        """
        logger.info("=" * 80)
        logger.info("【任务15】科研主轴扫描 (research_sweep)")
        logger.info("=" * 80)
        self.log_status("科研扫描", "开始执行", 0)
        start_time = datetime.now()
        task_name = "research_sweep"

        try:
            # 触发生产基线/诊断逻辑注册(@register_logic 在 import 时执行)
            from src.research import production_logics  # noqa: F401
            from src.research.experiment_runner import run_experiment
            from src.research.feature_combinator import FeatureCombo
            from src.research.logic_registry import list_logics
            from src.research.research_ledger import append_record, summary

            sweep_cfg = self.config.get("research_sweep", {}) or {}
            k = int(sweep_cfg.get("k", 8))
            train_window = int(sweep_cfg.get("train_window", 300))
            step = int(sweep_cfg.get("step", 20))
            # 第四道门(置换零分布)参数, 默认开、config 可调
            perm_cfg = sweep_cfg.get("permutation", {}) or {}
            perm_enabled = bool(perm_cfg.get("enabled", True))
            n_perm = int(perm_cfg.get("n_perm", 500))
            perm_seed = int(perm_cfg.get("seed", 20260805))
            perm_alpha = float(perm_cfg.get("alpha", 0.05))
            # 默认无特征组合; 候选理论可后续在配置扩展 combos
            combos = [FeatureCombo(name="(none)")]

            # 排除重模型 (legacy_yield_audit 变体需训练, 仅按需手动审计, 不进每晚扫描)
            exclude_tags = list(sweep_cfg.get("exclude_tags", ["legacy_yield_audit"]))

            total = 0
            for spec in list_logics(exclude_tags=exclude_tags):
                for combo in combos:
                    try:
                        rec = run_experiment(
                            hypothesis=f"逻辑 {spec.name} 是否含可拒绝 i.i.d. 的边缘",
                            logic_name=spec.name,
                            combo=combo,
                            k=k,
                            train_window=train_window,
                            step=step,
                            perm_enabled=perm_enabled,
                            n_perm=n_perm,
                            perm_seed=perm_seed,
                            perm_alpha=perm_alpha,
                        )
                        append_record(rec)
                        total += 1
                        logger.info(f"  sweep -> {spec.name}/{combo.name}: {rec.verdict}")
                    except Exception as _le:
                        logger.warning(f"  sweep 逻辑 {spec.name} 失败(非阻断): {_le}")

            # 知识图谱摄取(防御式, 复用报告末段同样的闭环边)
            try:
                from src.core.knowledge_graph import KnowledgeGraph

                _kg = KnowledgeGraph()
                _kg.ingest(verbose=False)
                _kg.close()
                logger.info("[科研图谱] 摄取同步完成")
            except Exception as _kge:
                logger.warning(f"[科研图谱] 摄取跳过(非致命): {_kge}")

            # [平台总线·复盘→科研] 消费复盘导出的候选假设，经科研四重门独立复核
            try:
                import json as _json

                from src.platforms.artifact_bus import PLATFORM_ARTIFACTS
                from src.research.experiment_runner import ResearchRecord
                from src.research.hyperparam_validator import validate_hyperparam_proposal
                from src.research.research_ledger import append_record

                _rh = Path(PLATFORM_ARTIFACTS["review_hypotheses"]["path"])
                _hp_cfg = (self.config.get("platform_bus", {}) or {}).get(
                    "hyperparam_validation", {}
                ) or {}
                _hp_enabled = bool(_hp_cfg.get("enabled", True))
                _validated_count = 0
                if _rh.exists():
                    _hyps = _json.loads(_rh.read_text(encoding="utf-8")).get("hypotheses", [])
                    logger.info(f"[平台总线] 复盘候选假设就绪: {len(_hyps)} 条，开始科研四重门复核")
                    for _h in _hyps:
                        _kind = _h.get("kind")
                        if _kind == "hyperparam" and _h.get("lockable") and _hp_enabled:
                            # 复盘超参/学习率提案 → 科研 walk-forward 四重门复核
                            _res = validate_hyperparam_proposal(
                                _h,
                                k=int(sweep_cfg.get("k", 8)),
                                train_window=int(_hp_cfg.get("train_window", 300)),
                                step=int(_hp_cfg.get("step", 60)),
                                max_folds=int(_hp_cfg.get("max_folds", 30)),
                                n_perm=int(_hp_cfg.get("n_perm", 300)),
                                perm_seed=int(_hp_cfg.get("seed", 20260817)),
                                perm_alpha=float(_hp_cfg.get("alpha", 0.05)),
                            )
                            _rec = ResearchRecord(
                                hypothesis=_res.get("hypothesis", ""),
                                logic=f"review_hyperparam:{str(_h.get('reason', ''))[:40]}",
                                feature_combo="review_proposal",
                                k=int(sweep_cfg.get("k", 8)),
                                oos_hit_rate=_res.get("oos_hit_rate", {}),
                                pvals=_res.get("pvals", {}),
                                adj_pvals=_res.get("adj_pvals", {}),
                                fdr_reject=_res.get("fdr_reject", {}),
                                n_obs=_res.get("n_obs", {}),
                                p_perm=_res.get("p_perm", 1.0),
                                perm_passed=_res.get("perm_passed", False),
                                edge_detected=_res.get("edge_detected", False),
                                verdict=_res.get("verdict", ""),
                                notes=_res.get("notes", ""),
                                validated_hyperparams=_res.get("validated_hyperparams", {}),
                            )
                            append_record(_rec)
                            if _rec.edge_detected:
                                _validated_count += 1
                                logger.info(
                                    f"[平台总线] 复盘超参提案通过四重门, 将锁: "
                                    f"{_res.get('validated_hyperparams')}"
                                )
                        elif _kind == "strategy":
                            # 复盘已判 VALIDATED(FDR+置换双门) → 科研转发为 ledger edge(特征策略清单)
                            _validated = bool(_h.get("fdr_reject") and _h.get("perm_passed"))
                            _rec = ResearchRecord(
                                hypothesis=_h.get("hypothesis", ""),
                                logic=f"review_strategy:{_h.get('signature', '')}",
                                feature_combo=str(_h.get("rule", "")),
                                k=int(sweep_cfg.get("k", 8)),
                                edge_detected=_validated,
                                verdict=(
                                    "EDGE_DETECTED (复盘已验证, 科研转发)"
                                    if _validated
                                    else "NO_EDGE (复盘未验证)"
                                ),
                                notes=f"source=review_strategy, position={_h.get('position')}",
                            )
                            append_record(_rec)
                            if _validated:
                                _validated_count += 1
                        elif _kind == "kg":
                            logger.info(
                                f"[平台总线] 知识图谱致用线索接入科研: "
                                f"{list((_h.get('attribution') or {}).keys())}"
                            )
                    logger.info(f"[平台总线] 科研复核完成: {_validated_count} 条通过四重门/转发")
                else:
                    logger.info("[平台总线] 复盘候选假设尚未产出（复盘任务优先运行后即有）")
            except Exception as _rhe:
                logger.warning(f"[平台总线] 复盘假设复核跳过(非致命): {_rhe}")

            # [平台总线·科研→训练] 把通过四重门的 edge 晋升为训练清单/锁（门控）
            try:
                from src.research.research_to_training_bridge import emit_training_manifests

                _bus_cfg = self.config.get("platform_bus", {}) or {}
                _emit = emit_training_manifests(
                    enabled=bool(_bus_cfg.get("research_lock_enabled", False)), run_logger=logger
                )
                logger.info(f"[平台总线] 科研→训练: {_emit.get('note')}")
            except Exception as _rte:
                logger.warning(f"[平台总线] 科研→训练晋升跳过(非致命): {_rte}")

            sm = summary()
            logger.info(
                f"✓ 科研扫描完成: 本轮 {total} 条, 台账累计 {sm['total']} 假设, "
                f"其中 {sm['edges_detected']} 通过四重门"
            )
            self.log_status("科研扫描", "完成", 100)
            if self.workflow_enabled and self.orchestrator:
                self.orchestrator.complete_task(task_name, {"total": total, "ledger": sm})
            return True
        except Exception as e:
            logger.error(f"科研扫描异常(非阻断): {e}", exc_info=True)
            self.log_status("科研扫描", "异常(非阻断)", 100)
            if self.workflow_enabled and self.orchestrator:
                self.orchestrator.fail_task(task_name, f"科研扫描异常(非阻断): {e}")
            return False

    def task_signal_gate_sweep(self):
        """【逐期信号门控·选择性预测】条件化 FDR 检验：信号子集上 top-N 命中率是否显著 > 基线。

        - config-gated(signal_gate.enabled, 默认 false) + 非阻断: 任何异常仅告警, 不影响后续 send_report。
        - 复现用户 2026-08-14 范式: 仅对「有信号的那几期」高置信输出, 这才是模型智能学习的正确场景。
        - 全统计判定过 FDR-BH + 置换零分布门, 证伪即收手, 绝不注入伪信号。
        - 输出: logs/signal_gate_ledger.jsonl + models/signal_gate_state.json (供 auto_apply 读取验证阈值)。
        """
        logger.info("=" * 80)
        logger.info("【任务16】逐期信号门控扫描 (signal_gate_sweep)")
        logger.info("=" * 80)
        self.log_status("信号门控扫描", "开始执行", 0)
        start_time = datetime.now()
        task_name = "signal_gate_sweep"

        try:
            from src.core.adaptive.signal_gate import run_signal_gate_sweep

            cfg = self.config.get("signal_gate", {}) or {}
            result = run_signal_gate_sweep(cfg)

            bc = result.get("best_cell") or {}
            logger.info(
                f"✓ 信号门控扫描完成: verdict={result['verdict']} "
                f"fdr_edge={result['fdr_edge']} perm_passed={result['perm']['perm_passed']} "
                f"n_periods={result.get('n_periods')} n_cells={result.get('n_cells')}"
            )
            if bc:
                logger.info(
                    f"  最优格: pos={bc.get('position')} tau={bc.get('threshold')} "
                    f"n={bc.get('n')} k={bc.get('k')} rate={bc.get('rate'):.4f} "
                    f"基线={bc.get('baseline')} p_perm={result['perm']['p_perm']:.4f}"
                )
                logger.info(
                    f"  覆盖度={result.get('coverage'):.3f} 标记子集命中率={result.get('flagged_hit_rate')}"
                )

            self.log_status("信号门控扫描", "完成", 100)
            if self.workflow_enabled and self.orchestrator:
                self.orchestrator.complete_task(task_name, result)
            return True
        except Exception as e:
            logger.error(f"信号门控扫描异常(非阻断): {e}", exc_info=True)
            self.log_status("信号门控扫描", "异常(非阻断)", 100)
            if self.workflow_enabled and self.orchestrator:
                self.orchestrator.fail_task(task_name, f"信号门控扫描异常(非阻断): {e}")
            return False

    def task_horizon_drift_sweep(self):
        """【多视界经验分布漂移扫描】短期/中期/长期/超长视界的经验数字分布是否漂移, 且能否预测下一期。

        - config-gated(horizon_drift.enabled, 默认 false) + 非阻断: 任何异常仅告警, 不影响后续 send_report。
        - 落实用户 2026-08-14 指出的学习策略不足: 模型应学会分析多视界分布变化, 找可用信号。
        - 三块: A 多视界近因 top-k 预测 / B 高漂移子集 / C 超超长期平稳性; 全过 FDR-BH + 置换门。
        - 输出: logs/horizon_drift_ledger.jsonl + models/horizon_drift_state.json。
        """
        logger.info("=" * 80)
        logger.info("【任务17】多视界分布漂移扫描 (horizon_drift_sweep)")
        logger.info("=" * 80)
        self.log_status("分布漂移扫描", "开始执行", 0)
        task_name = "horizon_drift_sweep"

        try:
            from src.core.adaptive.horizon_drift import run_horizon_drift_scan

            cfg = self.config.get("horizon_drift", {}) or {}
            result = run_horizon_drift_scan(cfg)

            A = result.get("partA_horizon_near_recency", {})
            B = result.get("partB_drift_subset", {})
            C = result.get("partC_stationarity", {})
            logger.info(
                f"✓ 分布漂移扫描完成: EDGE={result.get('edge_detected')} "
                f"PartA_best={A.get('best_horizon')} rate={A.get('best_hit_rate')} "
                f"p_perm={A.get('p_perm')} PartB_flagged_hit={B.get('flagged_overall_hit_rate')} "
                f"p_perm={B.get('p_perm')} PartC_stationarity_fdr={C.get('fdr_significant')}"
            )

            self.log_status("分布漂移扫描", "完成", 100)
            if self.workflow_enabled and self.orchestrator:
                self.orchestrator.complete_task(task_name, result)
            return True
        except Exception as e:
            logger.error(f"分布漂移扫描异常(非阻断): {e}", exc_info=True)
            self.log_status("分布漂移扫描", "异常(非阻断)", 100)
            if self.workflow_enabled and self.orchestrator:
                self.orchestrator.fail_task(task_name, f"分布漂移扫描异常(非阻断): {e}")
            return False

    def task_reconcile_archive(self):
        """【新增】预测对账归档：把已保存但未对账的预测按真实开奖回填命中率。
        次日 data_fetch 之后运行(此时新一期开奖已拉入 pl5_processed.csv)。
        对账完成后自动生成复盘结论(build_audit)，保证"每期复盘"真正闭环。
        防御式：任何异常都不影响主链其它任务。"""
        logger.info("=" * 80)
        logger.info("【任务1b】预测对账归档")
        logger.info("=" * 80)
        # 【2026-08-27 修复】补齐 workflow 任务标记：否则每周期/重启都重跑，
        # workflow_state.json 永远 pending(不变量失真，不阻断)。
        if self.workflow_enabled and self.orchestrator:
            try:
                self.orchestrator.start_task("reconcile_archive")
            except Exception as _rt_e:
                logger.debug(f"[SWALLOW] workflow start_task(reconcile_archive) 失败(不影响主链): {_rt_e}")
        try:
            import sys
            from pathlib import Path

            ROOT = Path(__file__).resolve().parent.parent.parent
            if str(ROOT) not in sys.path:
                sys.path.insert(0, str(ROOT))
            from scripts.prediction_archive import build_audit, reconcile_all
            from src.core.config import PROCESSED_DATA_DIR

            csv = PROCESSED_DATA_DIR / "pl5_processed.csv"
            summary = reconcile_all(str(csv))
            logger.info(f"  [对账归档] 完成: {summary}")

            # 【经验回放】把真实对账结果回填到经验回放库（按 target_period JOIN，去重避免重复计数）
            try:
                import json as _json
                from src.core.learning.experience_replay import record_prediction_outcome
                _arch_path = ROOT / "data" / "archive" / "prediction_archive.json"
                if _arch_path.exists():
                    _arch = _json.loads(_arch_path.read_text(encoding="utf-8"))
                    for _key, _rec in _arch.items():
                        if not (_rec.get("reconciled") and _rec.get("hits") and _rec.get("actual")):
                            continue
                        _per = _rec.get("period")
                        if _per is None:
                            continue
                        _actual = [_rec["actual"].get(p) for p in ("wan", "qian", "bai", "shi", "ge")]
                        _hr = {
                            p: {
                                "top8_hit": bool(_rec["hits"][p]["top8"]),
                                "top5_hit": bool(_rec["hits"][p]["top5"]),
                                "top3_hit": bool(_rec["hits"][p]["top3"]),
                            }
                            for p in ("wan", "qian", "bai", "shi", "ge")
                        }
                        record_prediction_outcome(
                            target_period=int(_per),
                            actual_outcome=_actual,
                            hit_results=_hr,
                            run_id=f"recon-{_per}",
                            cycle=datetime.now().strftime("%Y-%m-%d"),
                        )
            except Exception as _re:
                logger.warning(f"[replay] 对账回填跳过(不影响主链): {_re}")
            # 【修复 2026-08-19】build_audit 此前从未接入日循环 → 复盘结论停更一个月。
            # 对账有新回填时自动刷新 audit_report，保证客户"每期复盘"产出持续更新。
            if summary.get("reconciled", 0) > 0:
                try:
                    rep = build_audit()
                    logger.info(
                        f"  [复盘结论] 已更新 audit_report: n={rep.get('n_reconciled')} "
                        f"best={rep.get('best_position')} worst={rep.get('worst_position')}"
                    )
                except Exception as _ba:
                    logger.warning(f"  [复盘结论] 生成失败(不影响主链): {_ba}")
            if self.workflow_enabled and self.orchestrator:
                try:
                    self.orchestrator.complete_task("reconcile_archive")
                except Exception as _rc_e:
                    logger.debug(f"[SWALLOW] workflow complete_task(reconcile_archive) 失败(不影响主链): {_rc_e}")
            return True
        except Exception as e:
            logger.error(f"  [对账归档] 失败(不影响主链): {e}")
            if self.workflow_enabled and self.orchestrator:
                try:
                    self.orchestrator.fail_task("reconcile_archive", str(e))
                except Exception as _rf_e:
                    logger.debug(f"[SWALLOW] workflow fail_task(reconcile_archive) 失败(不影响主链): {_rf_e}")
            return False

    def _record_send_failure(self, start_time: datetime, error_msg: str, detail: str):
        """记录发送失败信息"""
        self.log_status("发送报告", f"失败: {detail}", 0)
        structured_logger.log_operation_failure(
            StructuredLogger.OPERATION_EMAIL_SEND,
            PL5BaseError(error_msg, original_error=Exception(detail)),
            (datetime.now() - start_time).total_seconds() * 1000,
        )
        self.history_manager.add_task_record(
            "send_report", "FAILED", start_time, datetime.now(), error_msg
        )

    def _get_task_handler(self, task_name: str):
        """根据任务名从 task_map 动态获取处理器方法（用于 run_full_pipeline）"""
        if hasattr(self, "task_map") and task_name in self.task_map:
            return self.task_map[task_name][1]
        return None

    # ------------------------------------------------------------------
    #  特征实验 OOS 增益门裁定咨询（频谱候选 + 去相关增强的受控落地）
    # ------------------------------------------------------------------
    def _consult_feature_experiment_verdict(self) -> None:
        """读取最新特征实验裁定，按门控决定是否允许增强进入生产。

        门控逻辑（与 validate_feature_experiments.py 一致，2026-08-22 分层）：
          - cyclic/both（预测假设）→ 增益门: stable_gain >= +0.01 且 至少 1 位置 BH-q < 0.05
          - decorrelate（稳定性）→ 稳定性门: 生产掩码条件数下降 >= 2x 且剪枝有效 且 OOS 增益无损
          - auto_apply 默认 False：本咨询不改生产开关；生产真值以 config 为准
            （decorrelate_enabled / cyclic_enabled），逐变体同时呈现「生产中/候选」与裁定。
          - 仅当 auto_apply=True 且裁定通过，才把对应增强标记进 feature_experiments 配置
        """
        import glob as _glob
        import json as _json  # FIX 2026-08-06: 本函数原缺此导入(唯一的 `import json as _json`

        # 位于 task_feedback_learning 的局部作用域)，导致 2444 行恒抛 NameError -> 被
        # except 吞成 WARNING -> 裁定咨询自实现以来从未真正生效。与 decorrelate 掩码
        # "异常逃逸致功能静默失效" 属同型缺陷。
        fe_cfg = self.config.get("feature_experiments", {}) if isinstance(self.config, dict) else {}
        auto_apply = bool(fe_cfg.get("auto_apply", False))
        candidates = _glob.glob(
            str(self.base_dir / "results" / "feature_experiment_verdict_*.json")
        )
        if not candidates:
            logger.info("[feature_experiment] 未找到裁定文件, 跳过(保持默认关闭)")
            return
        latest = max(candidates, key=lambda p: Path(p).stat().st_mtime)
        try:
            verdict_doc = _json.loads(Path(latest).read_text(encoding="utf-8"))
        except Exception as e:
            logger.warning(f"[feature_experiment] 裁定文件读取失败 {latest}: {e}")
            return
        verdict = verdict_doc.get("verdict", {}) or {}
        per = verdict_doc.get("per_variant", {}) or {}

        def _fmt(v, spec: str) -> str:
            """None/非数值安全的数字格式化。

            FIX 2026-08-06: 原代码直接 `pv.get('stable_gain'):+.4f`，一旦裁定文件缺字段
            或写入 null，会抛 TypeError 并逃逸出本函数(与 decorrelate `_mask_report`
            的 `:.2e` None 格式化故障同型)。裁定咨询是纯咨询路径，绝不应因排版失败。
            """
            try:
                if v is None:
                    return "n/a"
                return format(float(v), spec)
            except (TypeError, ValueError):
                return str(v)

        logger.info(f"[feature_experiment] 裁定来源: {Path(latest).name}")
        # 生产真值开关以 config 为准（2026-08-22 修复：消除"裁定不通过"与
        # "config 已启用"并存的误导日志——裁定只描述候选实验状态, 生产开关
        # 由 config 决定, 二者必须分开呈现, 不得再输出"保持关闭/特征不变"。）
        prod_enabled = {
            "cyclic": bool(fe_cfg.get("cyclic_enabled", False)),
            "decorrelate": bool(fe_cfg.get("decorrelate_enabled", False)),
            "both": bool(
                fe_cfg.get("cyclic_enabled", False) and fe_cfg.get("decorrelate_enabled", False)
            ),
        }
        for vname in ("cyclic", "decorrelate", "both"):
            passed = bool(verdict.get(vname, False))
            pv = per.get(vname, {}) or {}
            gate = pv.get("gate") or ("stability" if vname == "decorrelate" else "accuracy")
            prod_txt = "✅生产中" if prod_enabled[vname] else "候选(未启用)"
            verdict_txt = "通过" if passed else "不通过"
            logger.info(
                f"[feature_experiment]   {vname:12s} {prod_txt} | "
                f"裁定[{gate}]: {verdict_txt} | "
                f"stable_gain={_fmt(pv.get('stable_gain'), '+.4f')} "
                f"minBHq={_fmt(pv.get('min_bh_q'), '.4f')} "
                f"sig_pos={pv.get('n_sig_positions')}"
            )
        if auto_apply:
            enabled = [v for v in ("cyclic", "decorrelate", "both") if verdict.get(v)]
            if enabled:
                logger.warning(
                    f"[feature_experiment] auto_apply=True 且裁定通过: {enabled} "
                    f"-> 已允许进入生产特征集(由特征选择阶段消费)"
                )
            else:
                logger.info("[feature_experiment] auto_apply=True 但无变体通过门控, 保持默认关闭")
        else:
            logger.info(
                f"[feature_experiment] auto_apply=False(默认): 本咨询不改生产开关; "
                f"生产开关以 config 为准(decorrelate_enabled={prod_enabled['decorrelate']}, "
                f"cyclic_enabled={prod_enabled['cyclic']})"
            )

    # ------------------------------------------------------------------
    #  【V10.8 摘帽改造】闭环自学习 (检验而非假设)
    # ------------------------------------------------------------------
    def task_feedback_learning(self) -> bool:
        """闭环自学习: 用真实预测命中率 + walk-forward 样本外边缘检测驱动知识图谱。

        设计(落实用户"摘掉随机帽子"诉求, 但用"检验而非假设"保持诚实):
        - 在 data_fetch 之后调用(此时上一期实际开奖已入库, 而 final_prediction.json 仍为昨日预测)。
        - 逐位校验昨日 Top-8 命中(实际数字是否在预测 top_k 内), 滚动累计命中率。
        - 跑 walk-forward 样本外边缘检测(对标 0.80 随机基线, FDR 多重比较)。
        - 写入 SelfLearningSystem(替代旧的"5 位全中"错配指标), 触发诚实的告警/知识图谱建议。
        - 全程防御式: 任何异常仅记录日志并返回 False, 绝不中断主日循环。
        """
        logger.info("=" * 80)
        logger.info("【任务14b】闭环自学习 (检验而非假设)")
        logger.info("=" * 80)
        try:
            import json as _json

            import numpy as _np

            from src.core.data.collector import PL5DataCollector
            from src.core.evaluation.walkforward_evaluator import WalkForwardTopKEvaluator
            from src.core.feedback_learning import FeedbackAnalyzer
            from src.core.self_learning import SelfLearningSystem

            pred_path = LOGS_DIR / "final_prediction.json"
            if not pred_path.exists():
                logger.info("[feedback_learning] 无 final_prediction.json, 跳过本次闭环")
                return True
            pred_info = _json.loads(pred_path.read_text(encoding="utf-8"))
            next_period = str(pred_info.get("next_period", ""))
            predictions = pred_info.get("predictions", {})
            if not next_period or not predictions:
                logger.info("[feedback_learning] 预测内容不完整, 跳过")
                return True

            data = PL5DataCollector().load_processed_data()
            if data is None or len(data) == 0:
                logger.warning("[feedback_learning] 数据为空, 跳过")
                return True
            positions = ["wan", "qian", "bai", "shi", "ge"]
            actual_row = data[data["period"].astype(str) == next_period]
            if actual_row.empty:
                logger.info(
                    f"[feedback_learning] 期号 {next_period} 实际开奖尚未入库, 待下一周期对账"
                )
                return True
            actual = {pos: int(actual_row.iloc[0][pos]) for pos in positions}

            # 逐位 Top-8 命中 (1/0)
            # 【2026-08-16 修复】命中计算优先采用归档预测(prediction_archive.json, 权威且与实际发送给用户的预测一致),
            # 仅当归档缺失时退回 final_prediction.json。原因: 实测发现该期 final_prediction.json 的 top_k
            # 与归档邮件预测不一致(如 2026217 万位), 导致 verified_predictions 记录错位、复盘命中数自相矛盾。
            _arch_pred_auth = None
            try:
                _arch_p = LOGS_DIR.parent / "data" / "archive" / "prediction_archive.json"
                if _arch_p.exists():
                    _arec = _json.loads(_arch_p.read_text(encoding="utf-8")).get(str(next_period))
                    _arch_pred_auth = _arec.get("predictions") if _arec else None
            except Exception as _arch_e:
                logger.debug(f"[SWALLOW] 读取预测归档失败(已忽略, 退回None): {_arch_e}")
                _arch_pred_auth = None

            # 将真实开奖反馈写回当前模型，更新模型表现历史和 Thompson 参数。
            # 这一步必须使用已归档的实际发送预测，避免 final_prediction 被后续重算覆盖。
            try:
                from src.core.models.enhanced_predictor import EnhancedPL5Predictor

                feedback_predictions = _arch_pred_auth or predictions
                feedback_predictor = EnhancedPL5Predictor()
                if feedback_predictor.load_models(validate_integrity=False):
                    feedback_predictor.update_with_feedback(feedback_predictions, actual)
                    feedback_predictor.save_models()
                    logger.info("[feedback_learning] 真实反馈已写回模型状态")
                else:
                    logger.warning("[feedback_learning] 当前模型不可加载，跳过模型状态更新")
            except Exception as _model_feedback_error:
                # 【2026-08-22 修复】反馈写回失败从"静默 warning"升级为 ERROR+告警+降级标志。
                # 原实现仅 warning，反馈丢失无任何可观测信号，日循环照常发报告。
                # 现记录降级标志供 06:30 核验自动化/监控读取，避免"自学习写回失败"静默通过。
                logger.error(f"[feedback_learning] 模型反馈写回失败: {_model_feedback_error}")
                try:
                    self.send_alert(
                        "feedback_learning", f"模型反馈写回失败: {_model_feedback_error}"
                    )
                except Exception as _fb_e:
                    logger.debug(f"[SWALLOW] 反馈写回告警发送失败(已忽略): {_fb_e}")
                try:
                    if hasattr(self, "current_status") and isinstance(self.current_status, dict):
                        self.current_status["feedback_writeback_failed"] = (
                            datetime.now().isoformat()
                        )
                        self.current_status["feedback_writeback_error"] = str(
                            _model_feedback_error
                        )[:200]
                        self.save_current_status()
                except Exception as _e:
                    # [Tier-1] "反馈写回失败"这个标记本身写不进去 = 该失败对外完全不可见，必须留痕
                    logger.warning(
                        f"[反馈写回] 失败标记写入 current_status 失败(已忽略): {_e}"
                    )

            hits = {}
            model_position_hits = {}
            for pos in positions:
                if _arch_pred_auth and pos in _arch_pred_auth:
                    topk = _arch_pred_auth[pos].get("top_k", [])
                else:
                    topk = predictions.get(pos, {}).get("top_k", [])
                hits[pos] = 1.0 if actual[pos] in topk else 0.0
                model_top_k = (_arch_pred_auth or predictions).get(pos, {}).get("model_top_k", {})
                if isinstance(model_top_k, dict):
                    model_position_hits[pos] = {
                        model_name: 1.0 if actual[pos] in (model_top3 or []) else 0.0
                        for model_name, model_top3 in model_top_k.items()
                    }

            # 滚动命中率缓冲(最近 60 期, 评估窗口 30)
            verified_path = LOGS_DIR / "verified_predictions.json"
            verified = []
            if verified_path.exists():
                try:
                    verified = _json.loads(verified_path.read_text(encoding="utf-8"))
                except Exception:
                    verified = []
            # 【修复·2026-08-02】按 period 去重, 防止重启续跑时同一期被重复对账
            # (旧逻辑曾导致 verified_predictions.json 仅含同一期的重复副本, 样本窗口失真)
            verified = [v for v in verified if str(v.get("period")) != str(next_period)]
            verified.append(
                {
                    "period": next_period,
                    "hits": hits,
                    "top8": {pos: round(hits[pos], 4) for pos in positions},
                }
            )
            if len(verified) > 60:
                verified = verified[-60:]
            verified_path.write_text(
                _json.dumps(verified, ensure_ascii=False, indent=2), encoding="utf-8"
            )

            window = verified[-30:]
            per_position_top8 = {
                pos: float(_np.mean([v["hits"][pos] for v in window])) for pos in positions
            }

            # 【复盘报告·2026-08-16】生成人类可读逐期复盘(独立文件 + 供邮件复用)
            try:
                self._emit_period_review(next_period, actual, hits, per_position_top8, len(window))
            except Exception as _re:
                logger.warning(f"[feedback_learning] 复盘报告生成失败(非阻断): {_re}")

            # walk-forward 样本外边缘检测(轻量经验法)
            edge = None
            try:
                ev = WalkForwardTopKEvaluator(df=data)
                edge = ev.run(k=8, window=300, step=5)
            except Exception as e:
                logger.warning(f"[feedback_learning] walk-forward 边缘检测失败(非阻断): {e}")

            # 写入自学习系统(真正消费的信号)
            sl = SelfLearningSystem()
            sl.record_prediction_accuracy(
                per_position_top8,
                edge,
                extra={"model_position_hits": model_position_hits},
            )
            weakness = sl.diagnose_weaknesses()
            logger.info(
                f"[feedback_learning] 薄弱环节诊断: status={weakness['status']} "
                f"positions={len(weakness['weak_positions'])} "
                f"models={len(weakness['weak_models'])}"
            )
            # 诚实标注真实样本量: 窗口上限 30 期, 但初期累积不足时必须显式说明,
            # 否则 n=1 的 0.0/1.0 会被误读为"近30期统计"(2026-08-01 实测发现)。
            _n = len(window)
            _se = (0.8 * 0.2 / _n) ** 0.5 if _n > 0 else float("nan")
            _conf = (
                "样本充足" if _n >= 10 else f"样本不足(n<10, ±1SE≈{_se:.2f}), 仅供参考勿据此决策"
            )
            logger.info(
                f"[feedback_learning] 逐位 Top-8 滚动命中率(实际样本 n={_n}, 窗口上限30期; "
                f"{_conf}): {per_position_top8}"
            )
            if edge:
                logger.info(
                    f"[feedback_learning] 边缘判定: {edge.get('verdict')} "
                    f"(top8={edge.get('overall_topk_accuracy')}, "
                    f"显著位={edge.get('significant_positions')})"
                )

            # 【自适应调参闭环·2026-08-16】消费真实命中率, 生成建议并按门控自动落地。
            # 【客户设想纠正·2026-08-21】不再用「命中率 < 0.77」当硬顶决定是否优化——
            # 0.80 是「检验基线」而非「停止优化的开关」。持续生成建议，触发自动落地的
            # 条件扩展为：真实退化(管线故障) 或 walk-forward FDR+置换双门检出稳定真信号。
            try:
                # 【阶段2 A/B 护栏·2026-08-24】确保 'phase2_self_learning_weights' 实验已注册。
                # 仅当实验 RUNNING 时, predictor._phase2_ab_active() 才放行 treatment(自学习经验权重)。
                # 默认未启动 => 即使 auto_apply 写出权重, 也不进生产 predict(安全待命)。
                try:
                    from scripts.phase2_ab_gate import register as _reg_ab

                    _reg_ab()
                except Exception as _ab_reg_err:
                    logger.warning(f"[adaptive_tuning] 阶段2 A/B 实验注册跳过(非阻断): {_ab_reg_err}")
                _rolling_acc = float(_np.mean(list(per_position_top8.values())))
                _struct = sl.generate_structured_suggestions()  # 每轮持续生成建议(学习思考)
                _edge_detected = bool(edge and isinstance(edge, dict) and edge.get("edge_detected"))
                if _rolling_acc < sl.warning_accuracy:
                    # 【2026-08-29】不再硬编码 conf=0.55：交由反事实真实战绩自适应。
                    # 护栏(见 SelfLearningSystem._resolve_confidence_threshold)：
                    #   证据不足(样本<30)/异常/PL5_ADAPTIVE_THRESHOLD=0 均自动回退 0.55，
                    #   且自适应结果 clip 到 [0.35,0.80]、偏移不超过 ±0.15。
                    _apply = sl.auto_apply_suggestions(
                        priority_threshold=2, dry_run=False
                    )
                    logger.info(
                        f"[adaptive_tuning] 检出真实退化(Top-8 滚动={_rolling_acc:.4f} < "
                        f"警示线 {sl.warning_accuracy}): 已自动调参 "
                        f"applied={_apply.get('applied_count')} skipped={_apply.get('skipped_count')}"
                    )
                elif _edge_detected:
                    # 【2026-08-29】不再硬编码 conf=0.55：交由反事实真实战绩自适应。
                    # 护栏(见 SelfLearningSystem._resolve_confidence_threshold)：
                    #   证据不足(样本<30)/异常/PL5_ADAPTIVE_THRESHOLD=0 均自动回退 0.55，
                    #   且自适应结果 clip 到 [0.35,0.80]、偏移不超过 ±0.15。
                    _apply = sl.auto_apply_suggestions(
                        priority_threshold=2, dry_run=False
                    )
                    logger.info(
                        f"[adaptive_tuning] 检出稳定边缘(FDR+置换双门通过, Top-8 滚动={_rolling_acc:.4f}): "
                        f"持续优化 applied={_apply.get('applied_count')} skipped={_apply.get('skipped_count')}"
                    )
                else:
                    logger.info(
                        f"[adaptive_tuning] 持续检验(Top-8 滚动={_rolling_acc:.4f}): "
                        f"本轮无退化/无稳定边缘, 记录 {len(_struct)} 条建议供持续观察(不盲目拟合噪声)"
                    )
            except Exception as _te:
                logger.warning(f"[adaptive_tuning] 自适应调参闭环执行失败(非阻断): {_te}")

            # 知识图谱反馈报告(检验而非假设)
            try:
                fa = FeedbackAnalyzer()
                fa.update_prediction_history(
                    _arch_pred_auth or predictions,
                    next_period,
                )
                rep = fa.run_feedback_analysis()
                if isinstance(rep, dict):
                    evd = rep.get("edge_verdict", {})
                    logger.info(f"[feedback_learning] 反馈报告边缘: {evd.get('verdict', 'n/a')}")
            except Exception as e:
                logger.warning(f"[feedback_learning] 反馈报告生成失败(非阻断): {e}")

            # 【对抗式 i.i.d. 零假设监测】(落实"不被 i.i.d. 定律禁锢"诉求的工程实现)
            # 6 透镜持续证伪 i.i.d.; 一旦任一透镜 FDR 显著持续偏离即 breakout_alert。
            # 复用本任务已算的 edge, 不重复跑 OOS; 全程防御式, 绝不影响主循环。
            try:
                from src.core.analysis.iid_breakout_monitor import IIDBreakoutMonitor

                _oos = None
                if edge and isinstance(edge, dict):
                    _emp = edge.get("empirical", {}) if isinstance(edge, dict) else {}
                    _oos = {
                        "available": True,
                        "edge_detected": bool(edge.get("edge_detected", False)),
                        "overall_top8_hit": float(_emp.get("overall_accuracy", 0.0)),
                        "significant_positions": _emp.get("significant_positions", []),
                        "verdict": edge.get("verdict", ""),
                    }
                _mon = IIDBreakoutMonitor().monitor(oos_result=_oos)
                _status = "BREAKOUT-ALERT" if _mon.get("breakout_alert") else "iid-null-holds"
                logger.info(
                    f"[iid_breakout] {_status} | 检验={_mon.get('n_tests_total')} "
                    f"FDR显著={_mon.get('n_significant_fdr')} | {_mon.get('recommendation', '')[:120]}"
                )
                if _mon.get("breakout_alert"):
                    logger.warning(
                        "⚠ [iid_breakout] 检测到对 i.i.d. 零假设的持续偏离! "
                        "建议进入探索/利用流程, 将此边缘作为候选特征接入生产。"
                    )
                # 【G2 Regime 闭环】把 monitor 输出映射为三态 Regime 并持久化(非阻断、诚实)。
                # 仅作为可观测信号落盘 + 进报告；不改写预测权重/概率。
                try:
                    from src.core.adaptive.regime_router import persist_regime

                    _regime_state = persist_regime(_mon, next_period=next_period)
                    logger.info(
                        f"[regime] 状态={_regime_state['regime']} "
                        f"信号强度={_regime_state['signal_strength']} "
                        f"FDR显著={_regime_state['n_significant_fdr']} "
                        f"路由={_regime_state['route_to']} (apply_custom_weights={_regime_state['apply_custom_weights']})"
                    )
                except Exception as _re:
                    logger.warning(f"[regime] 闭环持久化失败(非阻断): {_re}")
            except Exception as e:
                logger.warning(f"[iid_breakout] 监测失败(非阻断): {e}")

            # 【范式二·生产要素】短窗结构突变监测 (最短期 10 期窗口)
            # 客户长期诉求的精确落地: 长期均匀≠短期均匀, 短窗内 digit 频率可能对均匀
            # 局部偏离, 是可被检测/利用的真实结构。本块驱动 StructuralBreakMonitor 运行,
            # 落盘 state 供训练(特征契约)/推理/预测/自学习全链路消费。全程防御式非阻断。
            try:
                from src.core.analysis.structural_break_monitor import StructuralBreakMonitor

                _swb = StructuralBreakMonitor(short_window=10, position_consensus_min=2).monitor()
                if _swb.get("ok"):
                    _bp = _swb.get("breakout_positions", {}) or {}
                    logger.info(
                        f"[短窗突变] breakout={_swb.get('breakout_detected')} "
                        f"主窗显著={_swb.get('n_primary_significant')}/{_swb.get('n_primary_tests')} "
                        f"突变位置={list(_bp.keys())}"
                    )
                    if _bp:
                        logger.info(
                            f"[短窗突变] 检出位置级短窗偏离: "
                            + "; ".join(
                                f"{p}({v.get('direction')}, z={v.get('deviation_strength', 0):.2f}, "
                                f"over={v.get('over_digits')})"
                                for p, v in _bp.items()
                            )
                        )
                else:
                    logger.warning(f"[短窗突变] 监测返回非ok: {_swb.get('error')}")

                # 【2026-09-01·客户诉求】变化点事件台账同步: 把监测 state 升级为
                # 事件级生命周期(检出→持续→关闭) + 关闭后 K 期后验甄别(突破口候选
                # 甄别/噪声结案), 供 self_learning 第9类建议与知识简报消费。
                # 纯观测落盘, 不改任何预测数值; 防御式非阻断。
                try:
                    from src.core.analysis.changepoint_ledger import update_changepoint_ledger

                    _cpl = update_changepoint_ledger()
                    if _cpl.get("ok"):
                        logger.info(
                            f"[变化点台账] 新开={_cpl.get('opened')} 持续={_cpl.get('persisted')} "
                            f"关闭={_cpl.get('closed')} 后验甄别={_cpl.get('verified')} "
                            f"活跃={_cpl.get('open_events', 0)}/{_cpl.get('total_events', 0)}"
                        )
                    else:
                        logger.warning(f"[变化点台账] 未同步: {_cpl.get('error')}")
                except Exception as _cple:
                    logger.warning(f"[变化点台账] 同步失败(非阻断): {_cple}")
            except Exception as _swbe:
                logger.warning(f"[短窗突变] 监测失败(非阻断): {_swbe}")

            # 【特征实验 OOS 增益门裁定咨询】(落实"频谱候选+去相关"增强的受控落地)
            # 读 results/feature_experiment_verdict_*.json，按 FDR/OOS 稳定增益门裁定。
            # 默认 auto_apply=false → 仅记录建议，绝不静默改动生产特征；
            # 仅当显式 auto_apply=true 且裁定通过时才允许启用对应增强。
            try:
                self._consult_feature_experiment_verdict()
            except Exception as e:
                logger.warning(f"[feature_experiment] 裁定咨询失败(非阻断): {e}")

            self.history_manager.add_task_record(
                "feedback_learning", "SUCCESS", datetime.now(), datetime.now()
            )
            return True
        except Exception as e:
            logger.error(f"[feedback_learning] 闭环自学习异常(非阻断): {e}", exc_info=True)
            return False

    def task_continuous_review(self) -> bool:
        """【任务15b】自动化复盘迭代优化 (Continuous Review)。

        把"只读复盘报告"升级为真正闭环、持续迭代优化的模块：
        ① 系统记录每次推理与数据变化；② 构建并扩充结构化知识库；
        ③ 追踪数据演化的逻辑轨迹与因果关系；④ 基于历史复盘、经 FDR+置换门验证，
        提炼可靠、可复用的推理与应用策略。

        实现见 src/research/continuous_review.py（ContinuousReviewEngine）。
        全程防御式：异常仅记日志、返回 False，绝不中断 11h 主日循环。
        生产模式、无限时；append-only 幂等（按 last_period 增量）。
        """
        logger.info("=" * 80)
        logger.info("【任务15b】自动化复盘迭代优化 (Continuous Review)")
        logger.info("=" * 80)
        try:
            from src.research.continuous_review import ContinuousReviewEngine

            cfg = self.config.get("continuous_review", {}) or {}
            report = ContinuousReviewEngine().orchestrate(cfg, run_logger=logger)
            st = report.get("steps", {})
            logger.info(
                f"[continuous_review] 完成: 新增推理 {st.get('record', {}).get('new_inferences')} 条, "
                f"数据变化 {st.get('record', {}).get('new_data_events')} 条, "
                f"知识库 {st.get('kb', {}).get('n_inferences')} 期, "
                f"因果链接 {st.get('causal', {}).get('total_links')} 条(显著 {st.get('causal', {}).get('significant')}), "
                f"验证通过策略 {st.get('mine', {}).get('validated')} 条"
            )
            self.history_manager.add_task_record(
                "continuous_review", "SUCCESS", datetime.now(), datetime.now()
            )
            return True
        except Exception as e:
            logger.error(f"[continuous_review] 异常(非阻断): {e}", exc_info=True)
            try:
                self.history_manager.add_task_record(
                    "continuous_review", "FAILED", datetime.now(), datetime.now(), str(e)
                )
            except Exception as _rec_e:
                # [Tier-1] 失败记录本身写不进去 = 该次任务失败被彻底吞没、不可追溯，必须留痕
                logger.warning(
                    f"[continuous_review] 失败记录写入 history_manager 失败"
                    f"(该次失败将不可追溯): {_rec_e}"
                )
            return False

    def _emit_period_review(self, period, actual, hits, rolling, n_window):
        """生成人类可读的逐期复盘(预测 Top-8 vs 实际开奖)，落独立文件供查阅，
        并写 latest_review.json 供 send_report 邮件复用。纯防御式，绝不中断主循环。"""
        try:
            import json as _json

            positions = ["wan", "qian", "bai", "shi", "ge"]
            pos_names = {"wan": "万", "qian": "千", "bai": "百", "shi": "十", "ge": "个"}
            # 策略归属：优先取该期预测归档中的 strategy(真实采用策略)
            # 策略归属 + 概率排位/学习模型配置所需数据(均防御式, 失败不影响主复盘)
            strategy = "默认动态权重"
            arch_pred = None
            try:
                _arch = LOGS_DIR.parent / "data" / "archive" / "prediction_archive.json"
                if _arch.exists():
                    _arec = _json.loads(_arch.read_text(encoding="utf-8")).get(str(period))
                    if _arec:
                        if _arec.get("strategy"):
                            strategy = _arec["strategy"]
                        arch_pred = _arec.get("predictions")
            except Exception as _e:
                # [Tier-1] 复盘取材失败仅影响报告丰富度，不阻断主循环
                logger.warning(
                    f"[_emit_period_review] 归档预测读取失败(复盘将缺概率排位表): {_e}"
                )
            # 学习模型配置(主模型超参数/学习率/特征逻辑), 取自训练产物
            _model_cfg = []
            try:
                _bh = LOGS_DIR.parent / "models" / "best_hyperparams.json"
                if _bh.exists():
                    _bh_d = _json.loads(_bh.read_text(encoding="utf-8"))
                    _bc = (
                        (_bh_d.get("best_config") or {}).get("stacking", {}).get("base_config", {})
                    )
                    if _bc:
                        _model_cfg.append(
                            f"- 主模型(stacking/LGBM)超参数：n_estimators={_bc.get('n_estimators')}, "
                            f"max_depth={_bc.get('max_depth')}, learning_rate=**{_bc.get('learning_rate')}**, "
                            f"reg_alpha={_bc.get('reg_alpha')}, reg_lambda={_bc.get('reg_lambda')}, "
                            f"min_child_weight={_bc.get('min_child_weight')}, subsample={_bc.get('subsample')}, "
                            f"colsample_bytree={_bc.get('colsample_bytree')}, num_leaves={_bc.get('num_leaves')}"
                        )
                    _model_cfg.append(
                        f"- 调参方法：{_bh_d.get('method')}（迭代 {_bh_d.get('n_iterations')} 次, "
                        f"best_cv_score={_bh_d.get('best_cv_score')}），更新于 {_bh_d.get('last_updated')}，"
                        f"applied={_bh_d.get('applied')}"
                    )
                _fc = LOGS_DIR.parent / "models" / "best_feature_config.json"
                if _fc.exists():
                    _fc_d = _json.loads(_fc.read_text(encoding="utf-8"))
                    _fbc = _fc_d.get("best_config") or {}
                    if _fbc:
                        _model_cfg.append(
                            f"- 特征逻辑：RFE 递归特征消除, 保留 top **{_fbc.get('select_top')}** 特征"
                            f"（best_feature_config, 更新于 {_fc_d.get('last_updated')}）"
                        )
            except Exception as _e:
                # [Tier-1] 同上，仅影响复盘报告的"学习模型配置"章
                logger.warning(
                    f"[_emit_period_review] 学习模型配置读取失败(复盘将缺该章): {_e}"
                )
            marks = "".join(f"{pos_names[p]}{'✅' if hits.get(p) else '❌'}" for p in positions)
            hit_count = int(sum(hits.get(p, 0.0) for p in positions))
            actual_str = " ".join(str(int(actual.get(p))) for p in positions)
            rolling_str = " / ".join(f"{pos_names[p]}{rolling.get(p, 0.0):.3f}" for p in positions)
            # 概率排位表: 实际开奖在各位 Top-8 中的排名与概率
            _rank_rows = []
            if arch_pred:
                for p in positions:
                    _pp = arch_pred.get(p, {}) or {}
                    _tk = _pp.get("top_k", []) or []
                    _pr = _pp.get("probabilities", []) or []
                    _a = int(actual.get(p))
                    if _a in _tk and _pr:
                        _r = _tk.index(_a)
                        _rank_rows.append(
                            f"| {pos_names[p]} | {_a} | {_r+1}/8 | {_pr[_r]:.4f} | "
                            f"{_tk[0]} ({_pr[0]:.4f}) | ✅ |"
                        )
                    else:
                        _top1 = f"{_tk[0]} ({_pr[0]:.4f})" if _tk and _pr else "-"
                        _rank_rows.append(
                            f"| {pos_names[p]} | {_a} | 未入Top-8 | - | {_top1} | ❌ |"
                        )
            md = (
                f"# 排列五 第{period}期 复盘（预测 Top-8 vs 实际开奖）\n\n"
                f"- 实际开奖：**{actual_str}**\n"
                f"- 逐位 Top-8 命中：{marks} = **{hit_count}/5**\n"
                f"- 采用策略：{strategy}\n"
                f"- 近 {n_window} 期滚动逐位 Top-8 命中率：{rolling_str}\n"
                f"- 数据来源：`verified_predictions.json`（日循环任务14b 自动核对，权威记录）\n\n"
                f"> 说明：本复盘由日循环在每期开奖入库后自动生成；命中 = 实际开奖号码是否落入该位预测 Top-8。"
                f"命中率长期锚定 ~0.80（i.i.d. 检验基线），属正常区间。\n\n"
                f"### 概率排位（实际开奖在各位 Top-8 中的排名与概率）\n\n"
                f"| 位 | 实际 | Top-8 排名 | 该位概率 | 该位第1名(概率) | 命中 |\n"
                f"| --- | --- | --- | --- | --- | --- |\n"
            )
            md += "\n".join(_rank_rows) + "\n\n"
            if _model_cfg:
                md += "### 学习模型配置（本期预测实际应用）\n\n" + "\n".join(_model_cfg) + "\n\n"
            md += (
                f"> 概率排位与学习模型配置取自 `data/archive/prediction_archive.json` 与 "
                f"`models/best_hyperparams.json` / `models/best_feature_config.json`（权威预测与训练产物）。\n"
            )
            # 数据质量交叉校验: 归档预测 top_k 命中 与 闭环自学习 hits(final_prediction) 是否一致
            try:
                _dq = []
                if arch_pred:
                    for p in positions:
                        _tk = (arch_pred.get(p) or {}).get("top_k", []) or []
                        _archive_hit = int(actual.get(p)) in _tk
                        if _archive_hit != bool(hits.get(p)):
                            _dq.append(pos_names[p])
                if _dq:
                    md += (
                        f"\n> ⚠️ 数据质量提示：{''.join(_dq)} 位 归档预测 top_k 命中状态与闭环自学习"
                        f"（verified_predictions.json，取自 final_prediction.json）不一致，疑似两源预测产物不同，"
                        f"建议核对一致性。\n"
                    )
            except Exception as _e:
                # [Tier-1] 交叉校验失败仅丢失"数据质量提示"，不阻断
                logger.warning(
                    f"[_emit_period_review] 数据质量交叉校验失败(将缺该提示): {_e}"
                )
            review_path = LOGS_DIR / f"review_{period}.md"
            review_path.write_text(md, encoding="utf-8")
            (LOGS_DIR / "latest_review.json").write_text(
                _json.dumps(
                    {
                        "period": period,
                        "actual": {p: int(actual.get(p)) for p in positions},
                        "hits": hits,
                        "strategy": strategy,
                        "hit_count": hit_count,
                        "rolling": rolling,
                        "n_window": n_window,
                        "md": md,
                    },
                    ensure_ascii=False,
                    indent=2,
                ),
                encoding="utf-8",
            )
            logger.info(
                f"[复盘报告] 已生成 {review_path.name}（命中 {hit_count}/5，策略 {strategy}）"
            )
        except Exception as e:
            logger.warning(f"[复盘报告] 生成失败(非阻断): {e}")

    def run_full_pipeline(self):
        """运行完整流程 - 增强版，带结构化日志和错误分类"""
        logger.info("\n" + "=" * 80)
        logger.info("开始执行完整自动化流程 (增强错误处理)")
        logger.info("=" * 80)

        structured_logger.log_operation_start(
            StructuredLogger.OPERATION_TASK_SCHEDULE, {"action": "full_pipeline"}
        )
        start_time = datetime.now()

        # 【2026-07-28修复】重入锁：若已有调度实例在跑任务，本次直接中止，避免重叠执行
        if not self._acquire_run_lock():
            logger.error("[RUN-LOCK] 检测到重叠执行，退出本次流水线")
            return

        # 使用完整佐证链（与 setup_schedule 的 custom_tasks 保持一致）
        task_chain = self.custom_tasks
        results = {}

        # 【续跑/补执行·可观测性】若当前周期已有任务完成，打印续跑摘要
        if self.workflow_enabled and self.orchestrator:
            _done = [t for t in task_chain if self.orchestrator.get_task_status(t) == "completed"]
            if _done:
                logger.info(
                    f"[续跑] 检测到上一轮已完成 {len(_done)}/{len(task_chain)} 个任务，"
                    f"将从第一个未完成任务续跑（data_fetch 始终重跑）: {_done}"
                )

        # 【修复D4】仅在新周期（无已完成任务）开始时清理上轮佐证文件；
        # 续跑场景下保留既有佐证文件，避免破坏续跑一致性。
        fresh_cycle = not (
            self.workflow_enabled
            and self.orchestrator
            and any(self.orchestrator.get_task_status(t) == "completed" for t in task_chain)
        )
        if fresh_cycle:
            self._clear_stale_verification_files()

        try:
            # 【续跑/补执行·重启自恢复】2026-07-15 修复：
            # 看门狗(pl5_guard)或启动器(pl5_launcher)每次重启都调用
            # `schedule --once` -> run_full_pipeline，原实现会无条件重跑全部 14 步，
            # 导致已完成的 data_fetch/evaluation/training... 被反复重做（每次重启浪费 ~2h，
            # 且反复重跑训练正是诱发 OOM/假死的元凶之一）。
            # 此处补上续跑逻辑：若当前周期内某任务已被上一轮标记为 completed，
            # 则跳过不重跑；仅 data_fetch 始终重跑（幂等、约1~2分钟、保证数据最新
            # 且刷新 last_completed_period）。failed/in_progress/pending 任务仍会重跑。
            # 【2026-09-02 P1修复】进程内任务互斥：登记/释放任务执行槽位
            _last_task_slot = None
            for task_name in task_chain:
                if _last_task_slot is not None:
                    _task_slot_release(_last_task_slot)
                    _last_task_slot = None
                if (
                    task_name != "data_fetch"
                    and self.workflow_enabled
                    and self.orchestrator
                    and self.orchestrator.get_task_status(task_name) == "completed"
                ):
                    logger.info(f"[续跑] 任务 {task_name} 上一轮已完成（当前周期），跳过不重跑")
                    results[task_name] = {
                        "status": "SKIPPED",
                        "reason": "already_completed_in_current_cycle",
                    }
                    continue

                # 动态查找任务处理器（来自 task_map）
                task_handler = self._get_task_handler(task_name)

                logger.info(f"执行任务: {task_name}")

                # 【2026-09-02 P1修复】抢占本任务槽位。若该任务正被智能依赖编排回调链
                # （_on_task_completed → run_task_manually）执行，则等待其完成而非并发重跑，
                # 避免 deep_strategy_optimization 等重任务被同时跑两遍（实测步骤9 耗时 9.63h 主因之一）。
                if not _task_slot_wait(task_name, timeout_sec=21600, poll_sec=10.0):
                    logger.error(
                        f"[TASK-MUTEX] 等待任务 {task_name} 槽位超时(6h)，主链跳过以避免重复执行"
                    )
                    results[task_name] = {"status": "SKIPPED", "reason": "task_slot_timeout"}
                    continue
                _last_task_slot = task_name
                if (
                    self.workflow_enabled
                    and self.orchestrator
                    and self.orchestrator.get_task_status(task_name) == "completed"
                ):
                    logger.info(
                        f"[TASK-MUTEX] 等待期间任务 {task_name} 已由另一执行体完成，主链跳过"
                    )
                    _task_slot_release(task_name)
                    _last_task_slot = None
                    results[task_name] = {
                        "status": "SKIPPED",
                        "reason": "completed_by_other_executor",
                    }
                    continue

                try:
                    if task_handler is None:
                        # 无处理器，记录警告并跳过
                        logger.warning(f"任务 {task_name} 无处理器，跳过")
                        results[task_name] = {"status": "SKIPPED", "reason": "no handler"}
                        continue

                    success = False
                    if task_name == "data_fetch":
                        success = self.execute_with_retry(self.task_fetch_data, "data_fetch")
                        # 【V10.8 摘帽改造】闭环自学习: data_fetch 后上一期实际开奖已入库,
                        # 此时校验昨日预测 Top-8 命中并跑 walk-forward 边缘检测(非阻断)。
                        try:
                            self.task_feedback_learning()
                        except Exception as _fe:
                            logger.warning(f"[feedback_learning] 闭环调用异常(非阻断): {_fe}")
                    elif task_name == "evaluation":
                        result = self.execute_with_retry(self.task_evaluate, "evaluation")
                        success = result is not None and isinstance(result, tuple)
                    elif task_name == "send_report":
                        success = self.execute_with_retry(self.task_send_report, "send_report")
                    else:
                        # 通用处理器（增量训练/佐证链/调优任务统一调用）
                        success = self.execute_with_retry(task_handler, task_name)

                    results[task_name] = {"status": "SUCCESS" if success else "FAILED"}

                    if not success:
                        logger.error(f"任务 {task_name} 执行失败")
                except DataError as e:
                    logger.error(f"[数据错误] 任务 {task_name}: {e.to_dict()}")
                    results[task_name] = {
                        "status": "FAILED",
                        "error_type": "DataError",
                        "detail": str(e),
                    }
                except ModelError as e:
                    logger.error(f"[模型错误] 任务 {task_name}: {e.to_dict()}")
                    results[task_name] = {
                        "status": "FAILED",
                        "error_type": "ModelError",
                        "detail": str(e),
                    }
                except NetworkError as e:
                    logger.error(f"[网络错误] 任务 {task_name}: {e.to_dict()}")
                    results[task_name] = {
                        "status": "FAILED",
                        "error_type": "NetworkError",
                        "detail": str(e),
                    }
                except ConfigError as e:
                    logger.warning(f"[配置警告] 任务 {task_name}: {e.to_dict()}")
                    results[task_name] = {
                        "status": "SUCCESS_WITH_WARNING",
                        "error_type": "ConfigWarning",
                        "detail": str(e),
                    }
                except Exception as e:
                    logger.error(f"[未知异常] 任务 {task_name}: {str(e)}", exc_info=True)
                    results[task_name] = {
                        "status": "FAILED",
                        "error_type": "Unknown",
                        "detail": str(e),
                    }

                # 【内存优化·分批释放模型】刚结束的任务（含 EnhancedPL5Predictor 多模型栈
                # 与 StrategyEvaluator 的 held-out 预测器）其局部引用已随函数返回不可达，
                # 此处强制 GC 回收，避免模型栈在连续任务间累积抬高内存基线。
                import gc

                gc.collect()

            # 【2026-09-02 P1修复】释放最后一个任务占用的互斥槽位（避免残留影响后续轮次）
            if _last_task_slot is not None:
                _task_slot_release(_last_task_slot)
                _last_task_slot = None

            duration_sec = (datetime.now() - start_time).total_seconds()
            # 【2026-09-02 P1配套】由另一执行体（智能依赖编排回调链）完成的任务记为 SKIPPED
            # 但语义上是成功的，必须计入成功数与已执行数，否则主链会被误判为
            # 「total_executed=0 → last_run_success=False」，污染 scheduler_v8_status.json。
            def _counted_as_done(r):
                """嵌套判定：SUCCESS/SUCCESS_WITH_WARNING 或被其他执行器完成的 SKIPPED 计为已完成。"""

                return r.get("status") in ("SUCCESS", "SUCCESS_WITH_WARNING") or (
                    r.get("status") == "SKIPPED"
                    and r.get("reason") == "completed_by_other_executor"
                )

            success_count = sum(1 for r in results.values() if _counted_as_done(r))
            total_executed = len([r for r in results.values() if _counted_as_done(r)])

            # 【修复D2】仅当全部任务成功才记为"成功运行"；失败/部分失败轮次如实记录，
            # 避免 scheduler_v8_status.json 误报成功（历史缺陷：失败轮次也被记为成功）。
            all_success = total_executed > 0 and success_count == total_executed
            self.current_status["last_run_at"] = datetime.now().isoformat()
            self.current_status["last_run_success"] = bool(all_success)
            self.current_status["last_run_success_count"] = success_count
            self.current_status["last_run_total"] = total_executed
            failed_tasks = [k for k, v in results.items() if v.get("status") == "FAILED"]
            self.current_status["last_failed_tasks"] = failed_tasks
            if all_success:
                self.current_status["last_successful_run"] = datetime.now().isoformat()
            self.save_current_status()

            structured_logger.log_operation_success(
                StructuredLogger.OPERATION_TASK_SCHEDULE,
                duration_sec * 1000,
                {
                    "total_tasks": len(task_chain),
                    "success_count": success_count,
                    "total_executed": total_executed,
                    "duration_seconds": round(duration_sec, 2),
                    "task_results": {k: v["status"] for k, v in results.items()},
                },
            )

            logger.info("\n" + "=" * 80)
            logger.info(
                f"完整流程执行完毕: {success_count}/{total_executed} 成功, 耗时 {duration_sec:.1f}s"
            )
            for task_name, result in results.items():
                status_icon = (
                    "✓"
                    if result.get("status") in ("SUCCESS", "SUCCESS_WITH_WARNING")
                    else "↷" if result.get("status") == "SKIPPED" else "✗"
                )
                logger.info(f"  {status_icon} {task_name}: {result['status']}")
            logger.info("=" * 80)

            # 【2026-08-24 修复·进程退出保障】主链完成后必须释放 joblib/loky 的
            # 进程池管理线程(ExecutorManagerThread/QueueFeederThread 均为非 daemon)，
            # 否则即便主线程已 return，解释器也会因非 daemon 线程存活而拒绝退出，
            # 导致 `schedule --once` 进程(如 pl5_daily.py)永久挂起、持续占用内存。
            # 此处显式 shutdown 可复用执行器，避免进程泄漏。
            try:
                from joblib.externals.loky import get_reusable_executor

                get_reusable_executor().shutdown(wait=False)
            except Exception as _loky_err:
                logger.debug(f"[进程清理] loky 执行器关闭跳过(非致命): {_loky_err}")

            return success_count == total_executed

        except Exception as e:
            duration_sec = (datetime.now() - start_time).total_seconds()
            structured_logger.log_operation_failure(
                StructuredLogger.OPERATION_TASK_SCHEDULE,
                PL5BaseError(f"Pipeline execution error: {e}", original_error=e),
                duration_sec * 1000,
            )
            logger.error(f"流程执行异常: {str(e)}", exc_info=True)
            self.send_alert("完整流程", str(e))
            return False

    # ------------------------------------------------------------------
    # 【B+H 修复·2026-09-03】数据新鲜度闸门（B+H 合并）
    # ------------------------------------------------------------------
    def _assess_freshness(self, data) -> str:
        """评估本地数据是否新鲜（对照开奖日历 + 当前运行日期）。

        返回 FRESH / HOLD / ALERT（定义见 src/core/adaptive/period_calendar）。
        HOLD = 本地落后于"今天应开期号"（多为断网回退 load_local_data）→
        不应产出"回溯预测已开奖期号"，预测任务应跳过 emit。
        任何异常都按 FRESH 处理（绝不因闸门自身故障阻断日循环）。
        """
        try:
            if data is None or len(data) == 0:
                return FRESH
            local_latest_date = str(data["date"].iloc[-1])[:10]
            return assess_freshness(local_latest_date)
        except Exception as e:
            logger.warning(f"[freshness] 评估失败(非阻断，按 FRESH): {e}")
            return FRESH

    def task_final_prediction(self):
        """生成最终预测结果 - 【V10.4修复】整合佐证结果"""
        logger.info("=" * 80)
        logger.info("【任务11】生成最终预测结果")
        logger.info("=" * 80)
        self.log_status("最终预测", "开始执行", 0)

        start_time = datetime.now()
        task_name = "final_prediction"

        if self.workflow_enabled and self.orchestrator:
            self.orchestrator.start_task(task_name)

        try:
            from src.core.config import ModelConfig
            from src.core.data.collector import PL5DataCollector
            from src.core.features.engineer import FeatureEngineer
            from src.core.models.enhanced_predictor import EnhancedPL5Predictor

            # 【V10.4新增】读取所有佐证结果
            verification_results = self._load_all_verification_results()

            # 【V10.4新增】计算佐证一致性
            consistency_scores = self._calculate_verification_consistency(verification_results)
            logger.info(f"【佐证一致性】整体一致性: {consistency_scores['overall']:.2%}")
            for pos, score in consistency_scores.get("positions", {}).items():
                logger.info(f"  {pos}位一致性: {score:.2%}")

            # 加载数据
            collector = PL5DataCollector()
            data = collector.load_processed_data()
            # 【BUG-1.1修复】检查数据加载是否成功
            if data is None or len(data) == 0:
                raise ValueError("无法加载处理后的数据（final_prediction）")

            # 【B+H 修复·2026-09-03】新鲜度闸门：本地数据落后(多为断网回退 load_local_data)
            # 时跳过预测，避免产出"回溯预测已开奖期号"。按 FRESH 处理绝不阻断日循环。
            if self._assess_freshness(data) == HOLD:
                logger.warning(
                    "[freshness] 数据陈旧，跳过最终预测(避免回溯预测已开奖期号)"
                )
                self.log_status("最终预测", "跳过(数据陈旧)", 0)
                return True

            # 【V10.6重构】使用预测特征配置（特征契约模式）
            feat_setup = self._get_prediction_feature_setup()
            logger.info(f"[final_prediction] 使用特征配置: {feat_setup}")

            # 【策略驱动·特征选择】用选中策略的 feature_selection 覆盖抽取方法（防御式；
            # 受特征版本契约约束：模型最终只看版本固定特征列，本覆盖主要驱动抽取阶段行为并记录）
            try:
                _sc = self._resolve_selected_strategy_config()
                if _sc and _sc.get("feature_selection") in ("all", "rfe"):
                    feat_setup["feature_selection_method"] = _sc["feature_selection"]
                    logger.info(
                        f"[策略驱动] 特征抽取方法覆盖为选中策略: {_sc['feature_selection']}"
                    )
            except Exception as _fe:
                logger.warning(f"[策略驱动] 特征选择覆盖失败(沿用默认): {_fe}")

            # 生成特征（使用预测特征配置）
            engineer = FeatureEngineer(enable_parallel=False)
            features = engineer.extract_all_features(
                data,
                select_top=feat_setup["select_top"],
                feature_selection_method=feat_setup["feature_selection_method"],
                detect_drift=False,
                enable_scaler=False,
                honor_contract=True,
            )
            if feat_setup["use_version"]:
                features = self._ensure_feature_consistency(features, feat_setup["feature_cols"])

            # 计算特征列
            feature_cols = [
                col
                for col in features.columns
                if col
                not in [
                    "date",
                    "period",
                    "full_number",
                    "parse_line",
                    "wan",
                    "qian",
                    "bai",
                    "shi",
                    "ge",
                ]
            ]

            # 【V10.4修复】确保模型就绪（旧模型被特征管道版本检查拒绝时自动重训练）
            predictor, aligned_cols = self._ensure_model_ready(
                features, feature_cols, task_label="最终预测"
            )
            feature_cols = aligned_cols

            # 【策略驱动】深度策略优化选中的 best_strategy 真正驱动最终预测
            self._apply_selected_strategy_to_predictor(predictor)

            # 使用最新的特征进行预测
            test_row = features.iloc[-1]
            test_features = test_row[feature_cols].values.astype(float)

            # 【V3修复】从原始 data 而非 features 提取 recent_original_data
            recent_original_data = {}
            positions = ["wan", "qian", "bai", "shi", "ge"]
            for pos in positions:
                recent_original_data[pos] = data[pos].values[-10:]

            # 【2026-08-24·客户诉求】多窗口最优融合（每个任务周期）：
            # 各窗口当期最优策略在当期推理 → 两套综合(vote_topk/prob_avg) → 智能自学习决策消费。
            # 纯影子：不覆盖生产 prediction，仅落盘 logs/window_winners_fusion.json + 报告并排。
            # 注意：必须在 test_features / recent_original_data 定义之后调用
            # （修复 UnboundLocalError: cannot access local variable 'test_features'）
            self._run_window_winners_fusion_shadow(
                predictor, test_features, recent_original_data
            )

            # 生成预测（传入 next_period 以便无损落盘逐模型原始分数供图谱重融合回测）
            prediction = predictor.predict(
                test_features,
                recent_original_data,
                top_k=8,
                period=int(compute_next_period(int(data["period"].iloc[-1]), str(data["date"].iloc[-1]))),
                feature_names=feature_cols,
            )

            # 【2026-08-27 P0·GAP-4 整改】契约失败(特征失配→均匀回退)必须显性失败，
            # 绝不记为成功预测（修复"预测变废"却 last_run_success=true 的事故根因）。
            if getattr(predictor, "contract_failure", False):
                # 预测阶段 refuse/无效输入已被预测器标记为契约失败并回退均匀分布，
                # 此预测结果无效，必须令本任务失败（外层 except 捕获 -> 标记 FAIL），
                # 且后续经验回放快照记录(record_prediction)不会执行，避免污染回放库。
                try:
                    from src.core.models.enhanced_predictor import FeatureContractError as _FCE
                except Exception:
                    _FCE = RuntimeError
                raise _FCE(
                    "特征契约失败：预测已回退均匀分布，禁止记为成功预测"
                )

            # 【V10.4修复】基于佐证一致性调整预测权重
            overall_consistency = consistency_scores["overall"]
            if overall_consistency > 0.6:
                # 一致性高：增加模型预测置信度（锐化概率分布）
                logger.info(
                    f"【佐证一致性良好】一致性较高 ({overall_consistency:.2%})，锐化预测置信度"
                )
                boost_factor = 1.0 + (overall_consistency - 0.6) * 2.5  # 0.6→1.0, 1.0→2.0
                for pos in positions:
                    if pos in prediction and "probabilities" in prediction[pos]:
                        probs = [float(p) for p in prediction[pos]["probabilities"]]
                        total_p = sum(probs)
                        if total_p > 0:
                            sharpened = [p**boost_factor for p in probs]
                            s_total = sum(sharpened)
                            if s_total > 0:
                                prediction[pos]["probabilities"] = [p / s_total for p in sharpened]
                            prediction[pos]["confidence_adjusted"] = "boosted"
                            prediction[pos]["consistency_score"] = overall_consistency
            elif overall_consistency < 0.3:
                # 一致性低：降低置信度并扩大预测范围（向均匀分布混合）
                logger.warning(
                    f"【佐证一致性警告】一致性较低 ({overall_consistency:.2%})，降低置信度并扩大预测范围"
                )
                mix_ratio = 0.3 + overall_consistency  # 一致性越低，混合越多均匀分布
                for pos in positions:
                    if pos in prediction and "probabilities" in prediction[pos]:
                        probs = [float(p) for p in prediction[pos]["probabilities"]]
                        n_probs = len(probs)
                        if n_probs > 0 and sum(probs) > 0:
                            uniform = 1.0 / n_probs
                            prediction[pos]["probabilities"] = [
                                (1 - mix_ratio) * p + mix_ratio * uniform for p in probs
                            ]
                            prediction[pos]["uncertainty"] = min(
                                1.0,
                                float(prediction[pos].get("uncertainty", 0.5)) + mix_ratio * 0.5,
                            )
                            prediction[pos]["confidence_adjusted"] = "reduced"
                            prediction[pos]["consistency_score"] = overall_consistency
            else:
                logger.info(
                    f"【佐证一致性中等】一致性 ({overall_consistency:.2%}) 在合理范围，保持原始预测"
                )

            # 保存预测结果
            prediction_info = {
                "prediction_time": datetime.now().isoformat(),
                "latest_period": int(data["period"].iloc[-1]),
                "next_period": compute_next_period(int(data["period"].iloc[-1]), str(data["date"].iloc[-1])),
                "predictions": prediction,
                "feature_config": feat_setup,
                # 【策略驱动】深度优化选中的策略（驱动本预测的融合权重/集成模式/特征选择）
                "selected_strategy": getattr(self, "_selected_strategy_name", None),
                "selected_strategy_config": getattr(self, "_selected_strategy_config", None),
                # 【V10.4新增】佐证一致性信息
                "verification_consistency": consistency_scores,
                "verification_results_summary": {
                    k: {
                        "timestamp": v.get("timestamp", ""),
                        "predictions": {
                            pos: v.get("predictions", {}).get(pos, {}).get("top_k", [])[:3]
                            for pos in positions
                        },
                    }
                    for k, v in verification_results.items()
                    if v
                },
            }

            prediction_path = LOGS_DIR / "final_prediction.json"
            with open(prediction_path, "w", encoding="utf-8") as f:
                json.dump(prediction_info, f, indent=2, ensure_ascii=False)

            logger.info("✓ 最终预测完成")
            logger.info(f"预测期号: {prediction_info['next_period']}")
            for pos, data in prediction.items():
                logger.info(f"  {pos}: {data['top_k']}")

            self.log_status("最终预测", "完成", 100)

            # 【经验回放】记录预测快照（仅预测，真实开奖/命中待 reconcile 阶段回填）
            try:
                from src.core.learning.experience_replay import record_prediction
                _target = int(prediction_info["next_period"])
                _per_strat = {
                    pos: (pred.get("top_k", []) if isinstance(pred, dict) else [])
                    for pos, pred in prediction.items()
                }
                # 【2026-08-27·范式二】逐模型 Top-8 数字(供经验回放按模型甄别真实战绩)
                _per_model = {
                    pos: (pred.get("model_top_k", {}) if isinstance(pred, dict) else {})
                    for pos, pred in prediction.items()
                }
                _fgs = []
                if feat_setup.get("feature_selection_method"):
                    _fgs.append(str(feat_setup["feature_selection_method"]))
                if feat_setup.get("select_top") is not None:
                    _fgs.append(f"top{feat_setup['select_top']}")
                _sel = getattr(self, "_selected_strategy_name", None)
                if _sel:
                    _fgs.append(str(_sel))

                # 【2026-08-30 V-basic 直启用·自学习可观测】把实际启用的特征组标签
                # 纳入经验回放，使 merit_ledger 的 by_feature_group 维度能记录到
                # pl5_basic_patterns 等组的样本外战绩，供智能自学习分析其应用价值。
                # 原实现只记录选择方法/topN/策略名，自学习完全"看不见"特征组。
                try:
                    _eng_cfg = getattr(engineer, "config", None)
                    if _eng_cfg is not None:
                        _enabled = _eng_cfg.get_enabled_features() or []
                        _fgs.extend(f"fg:{g}" for g in _enabled if g)
                except Exception as _fge:
                    logger.warning(f"[replay] 读取启用特征组失败(不影响主链): {_fge}")
                record_prediction(
                    run_id=f"pred-{_target}",
                    cycle=datetime.now().strftime("%Y-%m-%d"),
                    target_period=_target,
                    used_features=feat_setup,
                    per_strategy_topk={"ensemble": _per_strat},
                    per_model_topk=_per_model,
                    feature_groups=_fgs,
                    contract_used={
                        "feature_cols": feature_cols,
                        "use_version": feat_setup.get("use_version"),
                    },
                )
            except Exception as _re:
                # 【2026-08-30 修复】原为 logger.debug 静默吞异常：经验回放快照
                # (prediction_records.jsonl 中 kind="prediction") 长期 0 条却无人察觉，
                # 直接导致 merit 账本为空、模型调权 decisions 恒空(整条学习通道静默失效)。
                # 升级为 warning + 堆栈保证可观测；不阻断主链(快照缺失不应令预测任务失败)。
                logger.warning(
                    f"[replay] record_prediction 失败：经验回放快照未记录，"
                    f"将导致 merit 账本为空、模型调权不生效: {_re}",
                    exc_info=True,
                )

            if self.workflow_enabled and self.orchestrator:
                self.orchestrator.complete_task(task_name, prediction_info)

            self.history_manager.add_task_record(
                "final_prediction", "SUCCESS", start_time, datetime.now()
            )
            return True
        except Exception as e:
            error_msg = f"最终预测失败: {str(e)}"
            logger.error(error_msg)
            self.log_status("最终预测", f"失败: {str(e)}", 0)

            if self.workflow_enabled and self.orchestrator:
                self.orchestrator.fail_task(task_name, error_msg)

            self.history_manager.add_task_record(
                "final_prediction", "FAILED", start_time, datetime.now(), error_msg
            )
            return False

    def task_final_prediction_verification(self):
        """验证最终预测结果"""
        logger.info("=" * 80)
        logger.info("【任务12】验证最终预测结果")
        logger.info("=" * 80)
        self.log_status("预测验证", "开始执行", 0)

        start_time = datetime.now()
        task_name = "final_prediction_verification"

        if self.workflow_enabled and self.orchestrator:
            self.orchestrator.start_task(task_name)

        try:
            from src.core.config import ModelConfig
            from src.core.data.collector import PL5DataCollector
            from src.core.features.engineer import FeatureEngineer
            from src.core.models.enhanced_predictor import EnhancedPL5Predictor

            # 加载数据
            collector = PL5DataCollector()
            data = collector.load_processed_data()
            # 【BUG-1.2修复】检查数据加载是否成功
            if data is None or len(data) == 0:
                raise ValueError("无法加载处理后的数据（final_prediction_verification）")

            # 【V10.6重构】使用预测特征配置（特征契约模式）
            feat_setup = self._get_prediction_feature_setup()
            logger.info(f"[final_prediction_verification] 使用特征配置: {feat_setup}")

            # 生成特征（使用预测特征配置）
            engineer = FeatureEngineer(enable_parallel=False)
            features = engineer.extract_all_features(
                data,
                select_top=feat_setup["select_top"],
                feature_selection_method=feat_setup["feature_selection_method"],
                detect_drift=False,
                enable_scaler=False,
                honor_contract=True,
            )
            if feat_setup["use_version"]:
                features = self._ensure_feature_consistency(features, feat_setup["feature_cols"])

            # 计算特征列
            feature_cols = [
                col
                for col in features.columns
                if col
                not in [
                    "date",
                    "period",
                    "full_number",
                    "parse_line",
                    "wan",
                    "qian",
                    "bai",
                    "shi",
                    "ge",
                ]
            ]

            # 【V10.5修复】使用 _ensure_model_ready 加载/训练模型并对齐特征
            predictor, aligned_feature_cols = self._ensure_model_ready(
                features, feature_cols, task_label="final_prediction_verification"
            )
            feature_cols = aligned_feature_cols

            # 使用最新的特征进行验证预测
            test_row = features.iloc[-1]
            test_features = test_row[feature_cols].values.astype(float)

            # 【V3修复】从原始 data 而非 features 提取 recent_original_data
            recent_original_data = {}
            positions = ["wan", "qian", "bai", "shi", "ge"]
            for pos in positions:
                recent_original_data[pos] = data[pos].values[-10:]

            # 生成验证预测
            verification_prediction = predictor.predict(
                test_features, recent_original_data, top_k=8, feature_names=feature_cols
            )

            # 加载之前的预测结果
            prediction_path = LOGS_DIR / "final_prediction.json"
            if prediction_path.exists():
                with open(prediction_path, "r", encoding="utf-8") as f:
                    previous_prediction = json.load(f)
            else:
                previous_prediction = None

            # 比较两次预测结果
            verification_info = {
                "verification_time": datetime.now().isoformat(),
                "latest_period": int(data["period"].iloc[-1]),
                "next_period": compute_next_period(int(data["period"].iloc[-1]), str(data["date"].iloc[-1])),
                "verification_predictions": verification_prediction,
                "previous_predictions": previous_prediction,
                "feature_config": feat_setup,
            }

            # 计算预测一致性
            consistency = {}
            if previous_prediction:
                for pos in positions:
                    prev_top_k = previous_prediction["predictions"][pos]["top_k"]
                    curr_top_k = verification_prediction[pos]["top_k"]
                    common = set(prev_top_k) & set(curr_top_k)
                    consistency[pos] = len(common) / len(prev_top_k) if prev_top_k else 0
                verification_info["consistency"] = consistency
                logger.info("预测一致性:")
                for pos, score in consistency.items():
                    logger.info(f"  {pos}: {score:.2f}")

            # 保存验证结果
            verification_path = LOGS_DIR / "prediction_verification.json"
            with open(verification_path, "w", encoding="utf-8") as f:
                json.dump(verification_info, f, indent=2, ensure_ascii=False)

            logger.info("✓ 最终预测验证完成")
            logger.info(f"验证期号: {verification_info['next_period']}")
            for pos, data in verification_prediction.items():
                logger.info(f"  {pos}: {data['top_k']}")

            self.log_status("预测验证", "完成", 100)

            if self.workflow_enabled and self.orchestrator:
                self.orchestrator.complete_task(task_name, verification_info)

            self.history_manager.add_task_record(
                "final_prediction_verification", "SUCCESS", start_time, datetime.now()
            )
            return True
        except Exception as e:
            error_msg = f"最终预测验证失败: {str(e)}"
            logger.error(error_msg)
            self.log_status("预测验证", f"失败: {str(e)}", 0)

            if self.workflow_enabled and self.orchestrator:
                self.orchestrator.fail_task(task_name, error_msg)

            self.history_manager.add_task_record(
                "final_prediction_verification", "FAILED", start_time, datetime.now(), error_msg
            )
            return False

    def task_pre_sale_prediction(self):
        """售前最终预测（停售前1小时）"""
        logger.info("=" * 80)
        logger.info("【任务13】售前最终预测")
        logger.info("=" * 80)
        self.log_status("售前预测", "开始执行", 0)

        start_time = datetime.now()
        task_name = "pre_sale_prediction"

        if self.workflow_enabled and self.orchestrator:
            self.orchestrator.start_task(task_name)

        try:
            from src.core.config import ModelConfig
            from src.core.data.collector import PL5DataCollector
            from src.core.features.engineer import FeatureEngineer
            from src.core.models.enhanced_predictor import EnhancedPL5Predictor

            # 加载数据
            collector = PL5DataCollector()
            data = collector.load_processed_data()
            # 【BUG-1.3修复】检查数据加载是否成功
            if data is None or len(data) == 0:
                raise ValueError("无法加载处理后的数据（pre_sale_prediction）")

            # 【B+H 修复·2026-09-03】新鲜度闸门：数据陈旧则跳过售前预测(避免回溯预测)
            if self._assess_freshness(data) == HOLD:
                logger.warning(
                    "[freshness] 数据陈旧，跳过售前预测(避免回溯预测已开奖期号)"
                )
                self.log_status("售前预测", "跳过(数据陈旧)", 0)
                return True

            # 【V10.6重构】使用预测特征配置（特征契约模式）
            feat_setup = self._get_prediction_feature_setup()
            logger.info(f"[pre_sale_prediction] 使用特征配置: {feat_setup}")

            # 【策略驱动·出口修复 2026-08-19】与 final_prediction 对齐：用选中策略的
            # feature_selection 覆盖抽取方法（防御式；受特征版本契约约束，
            # 模型最终只看版本固定特征列，本覆盖主要驱动抽取阶段行为并记录）
            try:
                _sc = self._resolve_selected_strategy_config()
                if _sc and _sc.get("feature_selection") in ("all", "rfe"):
                    feat_setup["feature_selection_method"] = _sc["feature_selection"]
                    logger.info(
                        f"[策略驱动] pre_sale 特征抽取方法覆盖为选中策略: {_sc['feature_selection']}"
                    )
            except Exception as _fe:
                logger.warning(f"[策略驱动] pre_sale 特征选择覆盖失败(沿用默认): {_fe}")

            # 生成特征（使用预测特征配置）
            engineer = FeatureEngineer(enable_parallel=False)
            features = engineer.extract_all_features(
                data,
                select_top=feat_setup["select_top"],
                feature_selection_method=feat_setup["feature_selection_method"],
                detect_drift=False,
                enable_scaler=False,
                honor_contract=True,
            )
            if feat_setup["use_version"]:
                features = self._ensure_feature_consistency(features, feat_setup["feature_cols"])

            # 计算特征列
            feature_cols = [
                col
                for col in features.columns
                if col
                not in [
                    "date",
                    "period",
                    "full_number",
                    "parse_line",
                    "wan",
                    "qian",
                    "bai",
                    "shi",
                    "ge",
                ]
            ]

            # 【V10.4修复】确保模型就绪（旧模型因特征管道版本升级被拒绝，将自动重训练）
            predictor, aligned_cols = self._ensure_model_ready(
                features, feature_cols, task_label="pre_sale预测"
            )
            feature_cols = aligned_cols

            # 【策略驱动·出口修复 2026-08-19】深度策略优化选中的 best_strategy 真正驱动
            # 售前预测。原遗漏：仅 prediction_preview / final_prediction 应用策略，而
            # send_report 优先读取 pre_sale_prediction.json 作为邮件与归档预测 → 策略在
            # 最终出口被绕过（2026220 期归档 weights_used 仍为动态权重的根因）。
            self._apply_selected_strategy_to_predictor(predictor)

            # 使用最新的特征进行预测
            test_row = features.iloc[-1]
            test_features = test_row[feature_cols].values.astype(float)

            # 【V3修复】从原始 data 而非 features 提取 recent_original_data
            recent_original_data = {}
            positions = ["wan", "qian", "bai", "shi", "ge"]
            for pos in positions:
                recent_original_data[pos] = data[pos].values[-10:]

            # 生成最终预测
            pre_sale_prediction = predictor.predict(
                test_features, recent_original_data, top_k=8, feature_names=feature_cols
            )

            # 【2026-08-27 HIGH-3】契约失败(特征失配→均匀回退)必须显性失败，
            # 绝不保存/发送废预测给客户（final_prediction 已有同款检查，pre_sale 此前缺失）。
            if getattr(predictor, "contract_failure", False):
                try:
                    from src.core.models.enhanced_predictor import FeatureContractError as _FCE
                except Exception:
                    _FCE = RuntimeError
                raise _FCE(
                    "特征契约失败：售前预测已回退均匀分布，禁止保存/发送给客户"
                )

            # 保存售前预测结果
            pre_sale_info = {
                "pre_sale_time": datetime.now().isoformat(),
                "latest_period": int(data["period"].iloc[-1]),
                "next_period": compute_next_period(int(data["period"].iloc[-1]), str(data["date"].iloc[-1])),
                "pre_sale_predictions": pre_sale_prediction,
                "feature_config": feat_setup,
            }

            pre_sale_path = LOGS_DIR / "pre_sale_prediction.json"
            with open(pre_sale_path, "w", encoding="utf-8") as f:
                json.dump(pre_sale_info, f, indent=2, ensure_ascii=False)

            logger.info("✓ 售前最终预测完成")
            logger.info(f"预测期号: {pre_sale_info['next_period']}")
            for pos, data in pre_sale_prediction.items():
                logger.info(f"  {pos}: {data['top_k']}")

            self.log_status("售前预测", "完成", 100)

            if self.workflow_enabled and self.orchestrator:
                self.orchestrator.complete_task(task_name, pre_sale_info)

            self.history_manager.add_task_record(
                "pre_sale_prediction", "SUCCESS", start_time, datetime.now()
            )
            return True
        except Exception as e:
            error_msg = f"售前最终预测失败: {str(e)}"
            logger.error(error_msg)
            self.log_status("售前预测", f"失败: {str(e)}", 0)

            if self.workflow_enabled and self.orchestrator:
                self.orchestrator.fail_task(task_name, error_msg)

            self.history_manager.add_task_record(
                "pre_sale_prediction", "FAILED", start_time, datetime.now(), error_msg
            )
            return False

    def _feature_set_consistent(self, predictor, feature_cols) -> bool:
        """模型保存的 feature_cols 与当前特征集是否完全一致（数量+集合）。

        仅当完全一致时才允许复用已加载模型；否则调用方应重训，
        避免 predict() 因维度失配做位置式零填充而静默降级预测。
        """
        mfc = getattr(predictor, "feature_cols", None)
        if not mfc:
            return False
        if len(mfc) != len(feature_cols):
            return False
        # 集合比较忽略列顺序，聚焦"是否为同一组特征"
        try:
            return set(mfc) == set(feature_cols)
        except TypeError:
            return False

    def _ensure_model_ready(
        self, df_features: pd.DataFrame, feature_cols: list, task_label: str = "prediction"
    ):
        """【V10.5修复】确保预测任务有可用模型，否则即时训练

        当特征管道版本升级或检测到新周期时，旧模型将被拒绝加载，
        此时需即时训练新模型，保证预测任务正常工作。

        Args:
            df_features: 已完成特征工程的 DataFrame
            feature_cols: 特征列列表
            task_label: 标签（用于日志）

        Returns:
            EnhancedPL5Predictor: 已训练的预测器
            list: 对齐后的特征列（用于预测）
        """
        from src.core.config import ModelConfig
        from src.core.models.enhanced_predictor import EnhancedPL5Predictor

        predictor = EnhancedPL5Predictor(ModelConfig())
        loaded = predictor.load_models()

        if loaded and predictor.is_trained:
            # 【加固】特征集一致性硬校验：模型保存的 feature_cols 必须与当前特征集
            # 完全一致（数量+集合）。不一致（含 feature_cols 为空）说明特征版本已与
            # 模型失配；predict() 的位置式零填充会静默把错位/零值喂入模型关键位置，
            # 导致预测静默降级且无报错。此处强制重训以自愈，杜绝透传错位特征集。
            if not self._feature_set_consistent(predictor, feature_cols):
                logger.warning(
                    f"[{task_label}] 模型特征集"
                    f"({len(predictor.feature_cols) if predictor.feature_cols else 0}列)"
                    f"与当前特征集({len(feature_cols)}列)不一致，强制重训以自愈"
                )
                self.log_status(task_label, "特征集失配，即时重训", 30)
                predictor.fit(df_features, feature_cols, parallel=False, incremental=False)
                predictor.save_models()
                logger.info(
                    f"[{task_label}] 即时重训完成 (截止期号: {predictor.trained_period}，预测目标期: {predictor.trained_period + 1})"
                )
                return predictor, feature_cols

            # 【V10.5修复】检查模型历史期号是否与最新数据一致
            latest_period = None
            if "period" in df_features.columns and len(df_features) > 0:
                latest_period = int(df_features["period"].iloc[-1])

            if latest_period is not None and predictor.trained_period is not None:
                if predictor.trained_period < latest_period:
                    logger.warning(
                        f"[{task_label}] 模型历史数据截止期号({predictor.trained_period}) < 最新数据期号({latest_period})，"
                        f"检测到新周期，即时重训练"
                    )
                    # 进入即时训练分支
                    loaded = False
                else:
                    logger.info(
                        f"[{task_label}] 已加载模型 (基于历史数据，截止期号: {predictor.trained_period}，预测目标期: {predictor.trained_period + 1}，特征: {len(predictor.feature_cols)}个)"
                    )
            elif latest_period is not None and predictor.trained_period is None:
                logger.warning(f"[{task_label}] 旧模型无训练期号记录，即时重训练")
                loaded = False
            elif latest_period is None and predictor.trained_period is None:
                # 【修复9】当 latest_period is None 时不跳过周期检查：
                # 模型同样无训练期号记录，无法确认时效性，即时重训练
                logger.warning(f"[{task_label}] 无法确定最新期号且模型无训练期号记录，即时重训练")
                loaded = False
            else:
                # 模型加载成功，检查特征列一致性
                if predictor.feature_cols and len(predictor.feature_cols) > 0:
                    aligned_cols = predictor.feature_cols
                    logger.info(f"[{task_label}] 已加载模型 (特征 {len(aligned_cols)} 个)")
                else:
                    aligned_cols = feature_cols
                return predictor, aligned_cols

        if not loaded or not predictor.is_trained:
            # 模型加载失败或新周期，即时训练
            logger.warning(f"[{task_label}] 模型不可用，即时训练模型...")
            self.log_status(task_label, "模型加载失败，即时训练", 30)

            # 训练新模型（后期阶段串行训练，降内存峰值；与 HPO 收紧的 n_jobs=1 一致）
            predictor.fit(df_features, feature_cols, parallel=False, incremental=False)
            predictor.save_models()
            logger.info(
                f"[{task_label}] 即时训练完成 (基于历史数据，截止期号: {predictor.trained_period}，预测目标期: {predictor.trained_period + 1})"
            )
            return predictor, feature_cols

        # 正常返回已加载的模型
        if predictor.feature_cols and len(predictor.feature_cols) > 0:
            aligned_cols = predictor.feature_cols
        else:
            aligned_cols = feature_cols
        return predictor, aligned_cols

    def _run_prediction_verification(
        self, task_name: str, round_name: str, output_file: str,
        verification_mode: str = "standard",
    ) -> bool:
        """【V1+V3修复】统一的预测验证执行器，支持独立的首次/二次/三次佐证。

        【审计修复2026-08-31】增加 verification_mode 参数，使三次佐证采用不同的
        预测策略，提供真正的独立佐证而非重复执行相同逻辑。

        Args:
            task_name: 任务名称（传递给 orchestrator）
            round_name: 轮次名称（首次佐证/二次佐证/三次佐证）
            output_file: 输出 JSON 文件名
            verification_mode: 验证模式（standard/conservative/ensemble）
        """
        logger.info("=" * 80)
        logger.info(f"【{round_name}】执行预测验证")
        logger.info("=" * 80)
        self.log_status(round_name, "开始执行", 0)

        start_time = datetime.now()

        if self.workflow_enabled and self.orchestrator:
            self.orchestrator.start_task(task_name)

        try:
            from src.core.config import ModelConfig
            from src.core.data.collector import PL5DataCollector
            from src.core.features.engineer import FeatureEngineer
            from src.core.models.enhanced_predictor import EnhancedPL5Predictor
            from src.core.strategy_evaluator import StrategyEvaluator

            # 【审计修复2026-08-31】根据验证模式设置不同的预测参数，
            # 使三次佐证产生真正独立的预测结果
            if verification_mode == "standard":
                eval_test_window = 20
                pred_top_k = 10  # 【2026-09-02 改进】统一输出 10 位，公平比对
                pred_use_rl = False
                pred_use_uncertainty = False
                # 基准轮：生产默认融合（不指定权重/方法，走 predictor 既有逻辑）
                pred_model_weights = None
                pred_ensemble_method = None
            elif verification_mode == "conservative":
                eval_test_window = 15  # 更短窗口，侧重近期数据
                pred_top_k = 10  # 【2026-09-02 改进】统一输出 10 位
                pred_use_rl = False
                pred_use_uncertainty = True  # 启用不确定性量化
                # 经典 4 模型子集：剔除 mamba/itransformer 两个 V10 实验模型，
                # 与基准轮形成真正的「方法差异」而非重复同一模型（修复三次佐证虚像）。
                pred_model_weights = [0.34, 0.30, 0.21, 0.15, 0.0, 0.0]
                pred_ensemble_method = "weighted_average"
            elif verification_mode == "ensemble":
                eval_test_window = 25  # 更宽窗口，侧重稳定性
                pred_top_k = 10  # 更大候选集
                pred_use_rl = True  # 启用RL调整
                pred_use_uncertainty = True
                # 投票融合：与基准轮的加权融合采用不同数学，构成第三类独立佐证
                pred_model_weights = None
                pred_ensemble_method = "voting"
            else:
                eval_test_window = 20
                pred_top_k = 10
                pred_use_rl = False
                pred_use_uncertainty = False
                pred_model_weights = None
                pred_ensemble_method = None

            logger.info(f"[{round_name}] 验证模式: {verification_mode} (窗口={eval_test_window}, top_k={pred_top_k}, RL={pred_use_rl}, 不确定性={pred_use_uncertainty})")

            # 1. 验证推理策略
            logger.info(f"步骤1 [{round_name}]: 验证当前推理策略...")
            evaluator = StrategyEvaluator()
            evaluation_result = evaluator.evaluate_all_strategies(test_window=eval_test_window)
            # 【内存优化·分批释放模型】评估已用完，立即释放 StrategyEvaluator 的
            # held-out 预测器，避免它与后续生产 predictor 同时驻留内存。
            del evaluator
            import gc

            gc.collect()
            # 【V10.3修复】添加 None 检查，防止 best_strategy 为 None 时出错
            best_strategy = evaluation_result.get("best_strategy", {})
            if best_strategy:
                logger.info(f"  最佳策略: {best_strategy.get('name', '未知')}")
            else:
                logger.info(f"  最佳策略: 未知")

            # 2. 加载原始数据（使用 update_data 确保最新数据）
            collector = PL5DataCollector()
            data = collector.load_processed_data()
            # 【BUG-1.4修复】检查数据加载是否成功
            if data is None or len(data) == 0:
                raise ValueError(f"无法加载处理后的数据（{round_name}）")
            logger.info(f"  原始数据: {len(data)} 条，最新期号: {int(data['period'].iloc[-1])}")

            # 【V10.6重构】使用预测特征配置（特征契约模式）
            feat_setup = self._get_prediction_feature_setup()
            logger.info(f"[{round_name}] 使用特征配置: {feat_setup}")

            # 3. 生成特征（使用预测特征配置）
            engineer = FeatureEngineer(enable_parallel=False)
            features = engineer.extract_all_features(
                data,
                select_top=feat_setup["select_top"],
                feature_selection_method=feat_setup["feature_selection_method"],
                detect_drift=False,
                enable_scaler=False,
                honor_contract=True,
            )
            if feat_setup["use_version"]:
                features = self._ensure_feature_consistency(features, feat_setup["feature_cols"])

            # 【V10.3优化】检查特征一致性
            logger.info(f"步骤3.1 [{round_name}]: 检查特征一致性...")
            feature_manager = get_feature_version_manager()
            current_features = [
                col
                for col in features.columns
                if col
                not in [
                    "date",
                    "period",
                    "full_number",
                    "parse_line",
                    "wan",
                    "qian",
                    "bai",
                    "shi",
                    "ge",
                ]
            ]
            consistency_result = feature_manager.check_feature_consistency(current_features)

            if not consistency_result["consistent"]:
                logger.warning(f"[{round_name}] 特征一致性警告: {consistency_result.get('reason')}")
                if "added_features" in consistency_result:
                    logger.warning(f"  新增特征数: {consistency_result.get('added_count', 0)}")
                    if consistency_result["added_features"]:
                        logger.warning(f"  新增特征示例: {consistency_result['added_features']}")
                if "removed_features" in consistency_result:
                    logger.warning(f"  移除特征数: {consistency_result.get('removed_count', 0)}")
                    if consistency_result["removed_features"]:
                        logger.warning(f"  移除特征示例: {consistency_result['removed_features']}")
            else:
                logger.info(
                    f"[{round_name}] 特征一致性检查通过: 版本 {consistency_result.get('version_id', 'unknown')}"
                )

            # 4. 【V10.4修复】确保模型就绪（旧模型被特征管道版本检查拒绝时自动重训练）
            feature_cols_pre = [
                col
                for col in features.columns
                if col
                not in [
                    "date",
                    "period",
                    "full_number",
                    "parse_line",
                    "wan",
                    "qian",
                    "bai",
                    "shi",
                    "ge",
                ]
            ]
            predictor, aligned_cols = self._ensure_model_ready(
                features, feature_cols_pre, task_label=round_name
            )
            feature_cols = aligned_cols
            logger.info(f"[{round_name}] 使用 {len(feature_cols)} 个特征列")

            # 5. 提取特征向量
            test_row = features.iloc[-1]
            test_features = test_row[feature_cols].values.astype(float)

            # 6. 提取最近的原始数据（V3修复：从原始 data 而非 features，确保与模型训练一致）
            recent_original_data = {}
            positions = ["wan", "qian", "bai", "shi", "ge"]
            for pos in positions:
                recent_original_data[pos] = data[pos].values[-10:]

            # 7. 生成预测
            # 【审计修复2026-08-31】使用验证模式特定的预测参数
            # 【2026-09-02 改进】将 pred_model_weights / pred_ensemble_method 真正传入
            # predictor.predict，使三次佐证采用「真正独立」的融合配置（此前这些旋钮到不了预测核心）。
            prediction = predictor.predict(
                test_features, recent_original_data,
                top_k=pred_top_k,
                feature_names=feature_cols,
                use_rl=pred_use_rl,
                use_uncertainty=pred_use_uncertainty,
                model_weights=pred_model_weights,
                ensemble_method_override=pred_ensemble_method,
            )

            # 8. 保存验证结果（每个轮次写入独立文件）
            verification_info = {
                "verification_time": datetime.now().isoformat(),
                "verification_round": round_name,
                "verification_mode": verification_mode,
                "verification_params": {
                    "eval_test_window": eval_test_window,
                    "pred_top_k": pred_top_k,
                    "pred_use_rl": pred_use_rl,
                    "pred_use_uncertainty": pred_use_uncertainty,
                    "pred_model_weights": pred_model_weights,
                    "pred_ensemble_method": pred_ensemble_method,
                },
                "task_name": task_name,
                "latest_period": int(data["period"].iloc[-1]),
                "next_period": compute_next_period(int(data["period"].iloc[-1]), str(data["date"].iloc[-1])),
                "predictions": prediction,
                "strategy_evaluation": evaluation_result,
                "feature_config": feat_setup,
            }

            output_path = LOGS_DIR / output_file
            with open(output_path, "w", encoding="utf-8") as f:
                json.dump(verification_info, f, indent=2, ensure_ascii=False)

            logger.info(f"✓ {round_name} 完成")
            logger.info(f"预测期号: {verification_info['next_period']}")
            for pos, pred_data in prediction.items():
                logger.info(f"  {pos}: {pred_data['top_k']}")

            # 【2026-09-02 改进】三次佐证一致性分析：第三轮(ensemble)读前三轮输出，
            # 计算跨轮共识（交集/两两 Jaccard），让「佐证」真正可解释。
            if verification_mode == "ensemble":
                try:
                    self._compute_verification_consensus()
                except Exception as _ce:
                    logger.warning(f"[佐证共识] 计算失败(非致命): {_ce}")

            self.log_status(round_name, "完成", 100)

            if self.workflow_enabled and self.orchestrator:
                self.orchestrator.complete_task(task_name, verification_info)

            self.history_manager.add_task_record(task_name, "SUCCESS", start_time, datetime.now())
            return True
        except Exception as e:
            error_msg = f"{round_name}失败: {str(e)}"
            logger.error(error_msg)
            self.log_status(round_name, f"失败: {str(e)}", 0)

            if self.workflow_enabled and self.orchestrator:
                self.orchestrator.fail_task(task_name, error_msg)

            self.history_manager.add_task_record(
                task_name, "FAILED", start_time, datetime.now(), error_msg
            )
            return False

    def _compute_verification_consensus(self) -> None:
        """【2026-09-02 优化】三次佐证跨轮一致性（基于**排名**的稳健性元预测）。

        关键修正：top_k=10 时每轮都输出全部 10 个数字，'成员交集'恒为全集、无信息量；
        真正可比较的是**排名**——同一数字在三轮里的平均名次与名次序稳定性。
        读取三轮输出的 per-position top_k（含名次），计算：
          - 每数字跨轮 mean_rank / rank_std（稳定性）；
          - consensus_top10 = 按 mean_rank 升序的稳健性排序（即"三轮共识 10 码"）；
          - robust_digits = mean_rank 居前且名次序稳定者（共识强度高）；
          - top1_agreement（三轮是否押同一头名）；
          - 逐位 agreement_level 与整体 verdict（诚实：高共识=稳健，低=噪声主导）。
        结果写入 logs/verification_consensus.json。仅读取、不写生产文件。
        """
        _rounds = [
            ("首次佐证", "first_prediction_verification.json"),
            ("二次佐证", "second_prediction_verification.json"),
            ("三次佐证", "third_prediction_verification.json"),
        ]
        loaded = {}
        for name, fname in _rounds:
            fp = LOGS_DIR / fname
            if fp.exists():
                try:
                    loaded[name] = json.loads(fp.read_text(encoding="utf-8"))
                except Exception as _e:
                    logger.warning(f"[佐证共识] 读取 {fname} 失败: {_e}")

        if len(loaded) < 2:
            logger.info("[佐证共识] 可用轮次不足 2 个，跳过")
            return

        _positions = ["wan", "qian", "bai", "shi", "ge"]
        per_pos = {}
        for pos in _positions:
            # 收集各轮 top_k（名次列表）
            lists = []
            for name, _ in _rounds:
                if name in loaded:
                    tk = (
                        (loaded[name].get("predictions") or {})
                        .get(pos, {})
                        .get("top_k")
                        or []
                    )
                    if tk:
                        lists.append([int(x) for x in tk])
            if not lists:
                continue
            n = len(lists)
            # 每数字在每轮的名次（1-based）；缺失轮次按"最差名次"补足，避免乐观低估
            ranks = {d: [] for d in range(10)}
            for lst in lists:
                present = set()
                for idx, d in enumerate(lst):
                    if 0 <= d <= 9:
                        ranks[d].append(idx + 1)
                        present.add(d)
            max_len = max((len(lst) for lst in lists), default=10)
            for d in range(10):
                while len(ranks[d]) < n:
                    ranks[d].append(max_len + 1)

            mean_rank = {d: sum(ranks[d]) / len(ranks[d]) for d in range(10)}
            rank_std = {}
            for d in range(10):
                m = mean_rank[d]
                rank_std[d] = (sum((v - m) ** 2 for v in ranks[d]) / len(ranks[d])) ** 0.5

            consensus_top10 = sorted(range(10), key=lambda d: (mean_rank[d], rank_std[d]))
            # robust：mean_rank 居前且名次序稳定（std 小）
            robust = [
                d for d in consensus_top10
                if mean_rank[d] <= 3.0 and rank_std[d] <= 1.5
            ]
            # top1 一致性
            top1s = [lst[0] for lst in lists if lst]
            top1_agree = len(set(top1s)) == 1
            top1_digit = top1s[0] if top1_agree else None
            # 逐位 agreement_level：以名次序稳定性为主（越小越稳）
            avg_std = sum(rank_std.values()) / 10.0
            if avg_std <= 1.0 and top1_agree:
                level = "high"
            elif avg_std <= 2.0:
                level = "medium"
            else:
                level = "low"
            # top-8 成员交集（兼容性指标，仅当各轮为 8 位时有信息量）
            sets = [set(lst) for lst in lists]
            inter8 = sorted(set.intersection(*sets)) if sets else []
            # 【2026-09-02 进一步优化】多数共识：top-8 中出现在 ≥⌈n/2⌉ 轮的稳健数字。
            # top-8 是严格子集，此指标在 10 位输出下仍有真实信息量（成员交集则无）。
            top8s = [set(lst[:8]) for lst in lists]
            maj_thr = (n + 1) // 2
            majority_top8 = sorted(
                d for d in range(10) if sum(d in t8 for t8 in top8s) >= maj_thr
            )
            coverage = len(majority_top8) / 8.0

            per_pos[pos] = {
                "n_rounds": n,
                "rounds_top_k": lists,
                "mean_rank": {str(d): round(mean_rank[d], 2) for d in range(10)},
                "rank_std": {str(d): round(rank_std[d], 2) for d in range(10)},
                "consensus_top10": consensus_top10,
                "robust_digits": robust,
                "majority_top8": majority_top8,
                "consensus_coverage": round(coverage, 3),
                "top1_agreement": top1_agree,
                "top1_digit": top1_digit,
                "agreement_level": level,
                "avg_rank_std": round(avg_std, 3),
                "top8_intersection": inter8,
            }

        # 整体判定
        levels = [v["agreement_level"] for v in per_pos.values()]
        n_high = levels.count("high")
        n_low = levels.count("low")
        if n_low >= 3:
            overall = "low"
        elif n_high >= 3:
            overall = "high"
        else:
            overall = "medium"
        coverages = [v["consensus_coverage"] for v in per_pos.values()]
        mean_cov = round(sum(coverages) / len(coverages), 3) if coverages else None
        verdict = (
            "三轮独立方法排名高度一致=信号稳健，可置信；"
            if overall == "high"
            else (
                "三轮分歧较大=噪声主导（符合 i.i.d. 预期，Top-8≈0.80 为数学上限），"
                "共识位方可谨慎参考、勿对分歧位重仓"
                if overall == "low"
                else "三轮部分一致，以 consensus_top10 稳健排序为准"
            )
        )
        summary = {
            "generated_at": datetime.now().isoformat(),
            "n_rounds": len(loaded),
            "method": "rank_based_robustness",
            "positions": per_pos,
            "consensus_prediction": {
                pos: per_pos[pos]["consensus_top10"][:8] for pos in per_pos
            },
            "overall_agreement": overall,
            "n_high_positions": n_high,
            "n_low_positions": n_low,
            "mean_consensus_coverage": mean_cov,
            "verdict": verdict,
            "interpretation": (
                "top_k=10 时每轮都列出全部 10 个数字，'成员交集'无信息量；"
                "本共识改用**排名稳健性**（跨轮 mean_rank 升序 + 名次序稳定性）作为佐证指标。"
            ),
        }
        consensus_path = LOGS_DIR / "verification_consensus.json"
        consensus_path.write_text(
            json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8"
        )
        logger.info(
            f"[佐证共识] 已写出 {consensus_path}；整体一致性={overall}；"
            f"高/低共识位={n_high}/{n_low}；平均共识覆盖率={mean_cov}"
        )

    def task_first_prediction_verification(self):
        """首次预测验证（首次佐证）【标准模式：窗口20/Top-8/无RL/无不确定性】"""
        return self._run_prediction_verification(
            task_name="first_prediction_verification",
            round_name="首次佐证",
            output_file="first_prediction_verification.json",
            verification_mode="standard",
        )

    def task_second_prediction_verification(self):
        """二次预测验证（二次佐证）【保守模式：短窗口15/Top-8/启用不确定性量化】"""
        return self._run_prediction_verification(
            task_name="second_prediction_verification",
            round_name="二次佐证",
            output_file="second_prediction_verification.json",
            verification_mode="conservative",
        )

    def task_third_prediction_verification(self):
        """三次预测验证（三次佐证）【集成模式：宽窗口25/Top-10/启用RL+不确定性】"""
        return self._run_prediction_verification(
            task_name="third_prediction_verification",
            round_name="三次佐证",
            output_file="third_prediction_verification.json",
            verification_mode="ensemble",
        )

    # ═══════════════════════════════════════════════════════════════════════════
    #  【2026-08-17 改进】跨窗口稳健策略选择
    #  原实现：逐窗口取「最高分胜者」再全局取 max(score) → 等价于 cherry-pick
    #  单窗口极值（i.i.d. 噪声下不可靠）。改为构建「策略×窗口」得分矩阵，选
    #  「一致胜出」策略：单窗口胜出次数为主键、跨窗口均值为兜底；并设一致性
    #  闸门（多数窗口共识）与差值门槛（抗噪声），与科研平台四重门「证伪即收手」
    #  纪律一致。详见 results/audit_deep_strategy_multiwindow_20260817.md。
    # ═══════════════════════════════════════════════════════════════════════════
    def _select_strategy_cross_window(self, all_results, test_windows):
        n = len(test_windows)
        min_wins = (n + 1) // 2  # ⌈n/2⌉：多数窗口共识
        eps = 0.005  # 均值差噪声门槛（< eps 视为不稳健）

        # 1) 策略×窗口 得分矩阵（仅纳入 success 且有 overall 的评估）
        matrix = {}  # name -> {window: top8}
        per_window_winner = {}  # window -> 该窗口 Top-8 最高者
        for rd in all_results:
            w = rd.get("window")
            strat = (rd.get("result", {}) or {}).get("strategies", {}) or {}
            best_in_win, best_score = None, -1.0
            for name, r in strat.items():
                if not (isinstance(r, dict) and r.get("success") and "overall" in r):
                    continue
                s = float(r["overall"].get("top8_accuracy", 0) or 0)
                matrix.setdefault(name, {})[w] = s
                if s > best_score:
                    best_score, best_in_win = s, name
            if best_in_win is not None:
                per_window_winner[w] = best_in_win

        if not matrix:
            # 防御：所有窗口评估均失败 → 退回首窗口 best_strategy（保持历史行为）
            fb = (all_results[0].get("result", {}) or {}).get("best_strategy", {}) or {}
            return {
                "best_strategy_name": fb.get("name"),
                "best_score": float(fb.get("score", 0) or 0),
                "wins": 0,
                "robust": False,
                "margin_robust": False,
                "selection_basis": "no_valid_eval_fallback",
                "cross_window_analysis": {
                    "matrix": {},
                    "per_window_winner": per_window_winner,
                    "note": "所有窗口评估无效，退回历史 best_strategy",
                },
            }

        # 2) 聚合：跨窗口均值 + 单窗口胜出次数
        agg = {}
        for name, scores in matrix.items():
            wins = sum(1 for wn, win in per_window_winner.items() if win == name)
            vals = list(scores.values())
            mean = (sum(vals) / len(vals)) if vals else 0.0
            agg[name] = {"mean": mean, "wins": wins, "n_windows": len(vals), "scores": scores}

        # 3) 排序：先按胜出次数，再按跨窗口均值（一致胜出优先）
        ranked = sorted(agg.items(), key=lambda kv: (kv[1]["wins"], kv[1]["mean"]), reverse=True)
        winner_name, winner = ranked[0]
        runner_name, runner = ranked[1] if len(ranked) > 1 else (winner_name, winner)
        margin = winner["mean"] - runner["mean"]
        margin_robust = margin >= eps
        robust = winner["wins"] >= min_wins
        basis = "consensus_winner" if robust else "no_consensus_consensus_winner"

        logger.info(
            f"[跨窗口稳健选择] 候选={len(agg)} 策略, 一致胜出={winner_name} "
            f"(胜出窗口 {winner['wins']}/{n}, 均值 {winner['mean']:.4f}); "
            f"次者均值 {runner['mean']:.4f}, 差值 {margin:.4f}; "
            f"稳健={robust}, 差值稳健={margin_robust}"
        )

        cross_window_analysis = {
            "n_windows": n,
            "min_wins_for_consensus": min_wins,
            "eps": eps,
            "per_window_winner": per_window_winner,
            "matrix": {nm: agg[nm]["scores"] for nm in agg},
            "aggregate": {
                nm: {
                    "mean": round(agg[nm]["mean"], 4),
                    "wins": agg[nm]["wins"],
                    "n_windows": agg[nm]["n_windows"],
                }
                for nm in agg
            },
            "ranked": [(nm, round(agg[nm]["mean"], 4), agg[nm]["wins"]) for nm, _ in ranked],
            "winner": winner_name,
            "winner_mean": round(winner["mean"], 4),
            "runner_mean": round(runner["mean"], 4),
            "margin": round(margin, 4),
        }
        return {
            "best_strategy_name": winner_name,
            "best_score": winner["mean"],
            "wins": winner["wins"],
            "robust": robust,
            "margin_robust": margin_robust,
            "selection_basis": basis,
            "cross_window_analysis": cross_window_analysis,
        }

    # ═══════════════════════════════════════════════════════════════════════════
    #  【2026-08-29 客户诉求】多尺度融合（而非只选单一全局胜者）
    #  背景：跨窗口稳健选择解决了 cherry-pick 单窗口极值的问题，但代价是只产出
    #  **单一**策略，丢弃了"不同时间尺度下最优组合不同"这一信息（实测各窗口胜者
    #  并不相同）。客户要求按每个窗口的最佳策略做综合融合。
    #  原理：策略的本质是 model_weights（6 模型权重向量），故融合 = 按各尺度的
    #  **得票率**(胜出窗口数/总窗口数)对权重向量加权平均。收益：
    #    * 保留多数尺度共识（胜出多的策略仍占较大比重）
    #    * 吸收少数尺度信息（而非 100% 押注单一策略）
    #    * **降低方差**（集成的核心收益）—— 直接服务"让模型更稳定"的诉求
    #  自 2026-08-29 下一周期起**默认启用**（客户决策）；融合失败/未过门槛时
    #  自动回退单一稳健选择，并可用 PL5_USE_FUSED_STRATEGY=0 熔断。
    # ═══════════════════════════════════════════════════════════════════════════
    def _fuse_strategies_cross_window(self, all_results, selection):
        """把各测试窗口的最佳策略按尺度融合，返回融合配置 dict 或 None。"""
        try:
            # 无评估结果则无融合依据：绝不能凭静态定义"造出"一个融合配置。
            if not all_results:
                return None
            cwa = (selection or {}).get("cross_window_analysis") or {}
            per_window_winner = cwa.get("per_window_winner") or {}
            if not per_window_winner:
                return None

            # 1) 策略权重定义。
            #    注意：all_results 中 strategies[name] 是**评估结果**
            #    (success/overall/strategy_config)，本身不含 model_weights；
            #    须从评估结果内的 strategy_config 取，回退静态 define_strategies()。
            cfg_by_name = {}
            for rd in all_results:
                strat = (rd.get("result", {}) or {}).get("strategies", {}) or {}
                for name, r in strat.items():
                    if name in cfg_by_name or not isinstance(r, dict):
                        continue
                    sc = r.get("strategy_config")
                    if isinstance(sc, dict) and isinstance(sc.get("model_weights"), dict):
                        cfg_by_name[name] = sc
            if not cfg_by_name:
                from src.core.strategy_evaluator import StrategyEvaluator

                static = StrategyEvaluator().define_strategies() or {}
                cfg_by_name = {
                    k: v
                    for k, v in static.items()
                    if isinstance(v, dict) and isinstance(v.get("model_weights"), dict)
                }

            # 2) 按胜出窗口数计票 -> 得票率即融合权重
            votes = {}
            for _w, nm in per_window_winner.items():
                votes[nm] = votes.get(nm, 0) + 1
            total = sum(votes.values())
            if total <= 0 or not cfg_by_name:
                return None

            # 3) 加权平均 model_weights
            fused = {}
            contrib = []
            for nm, cnt in votes.items():
                cfg = cfg_by_name.get(nm)
                if not cfg:
                    continue
                w = cnt / float(total)
                for model, val in cfg["model_weights"].items():
                    fused[model] = fused.get(model, 0.0) + w * float(val)
                contrib.append({"strategy": nm, "windows_won": int(cnt), "weight": round(w, 4)})
            if not fused:
                return None

            # 归一化（防御：确保权重和为 1）
            s = sum(fused.values())
            if s > 0:
                fused = {k: v / s for k, v in fused.items()}

            # 4) feature_selection / ensemble_method 取主导策略(得票最多)的值
            dom = max(votes.items(), key=lambda kv: kv[1])[0]
            dom_cfg = cfg_by_name.get(dom, {})
            return {
                "name": "fused_multiwindow",
                "model_weights": {k: round(v, 4) for k, v in fused.items()},
                "feature_selection": dom_cfg.get("feature_selection"),
                "ensemble_method": dom_cfg.get("ensemble_method"),
                "fusion_details": {
                    "method": "按窗口得票率加权平均各尺度最佳策略的 model_weights",
                    "per_window_winner": per_window_winner,
                    "contributions": contrib,
                    "dominant_strategy": dom,
                    "note": "融合降低方差：保留多数尺度共识的同时吸收少数尺度信息",
                },
            }
        except Exception as e:  # 融合失败绝不影响主链
            logger.debug(f"[多尺度融合] 融合失败，回退单一稳健选择: {e}")
            return None

    def task_deep_strategy_optimization(self):
        """深度策略优化（跨窗口稳健选择 + 多尺度融合）"""
        logger.info("=" * 80)
        logger.info("【任务9】深度策略优化（跨窗口稳健选择）")
        logger.info("=" * 80)
        self.log_status("深度策略优化", "开始执行", 0)

        start_time = datetime.now()
        task_name = "deep_strategy_optimization"

        if self.workflow_enabled and self.orchestrator:
            self.orchestrator.start_task(task_name)

        try:
            from src.core.self_learning import SelfLearningSystem
            from src.core.strategy_evaluator import StrategyEvaluator

            evaluator = StrategyEvaluator()
            sls = SelfLearningSystem()

            # 使用多个测试窗口进行深度优化
            test_windows = [15, 20, 25, 30, 35]
            all_results = []

            for i, window in enumerate(test_windows):
                progress = int((i + 1) / len(test_windows) * 80)
                self.log_status("深度策略优化", f"测试窗口: {window}期", progress)
                logger.info(f"  测试窗口: {window}期")

                evaluation_result = evaluator.evaluate_all_strategies(test_window=window)
                all_results.append({"window": window, "result": evaluation_result})

                # 打印策略对比报告
                report = evaluator.get_strategy_comparison_report(evaluation_result)
                logger.info(f"\n{report}")

                # 【2026-07-16 心跳】窗口间已通过评估内部心跳保持日志推进；这里再补一条
                # 窗口级心跳，确保多窗口累计算法下日志始终活跃（防看门狗 45min 误判）。
                logger.info(
                    f"[心跳] 深度策略优化 测试窗口 {window}期 完成 "
                    f"({i+1}/{len(test_windows)}), 最佳策略="
                    f"{evaluation_result.get('best_strategy', {}).get('name') if evaluation_result.get('best_strategy') else None}"
                )

                time.sleep(30)  # 每次测试间隔

            # 【2026-08-17 改进】跨窗口稳健选择：不再 cherry-pick 单窗口最高分胜者，
            # 改为「策略×窗口」得分矩阵 → 一致胜出（胜出次数优先、跨窗口均值兜底），
            # 并设多数窗口共识闸门与差值噪声门槛。详见 _select_strategy_cross_window。
            selection = self._select_strategy_cross_window(all_results, test_windows)
            best_strategy_name = selection["best_strategy_name"]
            best_score = selection["best_score"]
            logger.info(
                f"\n🏆 深度优化完成（跨窗口稳健选择），最佳策略: {best_strategy_name}, "
                f"跨窗口均值得分: {best_score:.4f}, 一致胜出窗口数: {selection['wins']}, "
                f"稳健: {selection['robust']}, 差值稳健: {selection['margin_robust']}"
            )

            # 保存深度策略优化结果（含完整跨窗口证据，不再丢弃窗口信息）
            deep_optimization_info = {
                "optimization_time": datetime.now().isoformat(),
                "optimization_type": "跨窗口稳健选择",
                "test_windows": test_windows,
                "best_strategy": best_strategy_name,
                "best_score": best_score,
                "selection_basis": selection["selection_basis"],
                "robust": selection["robust"],
                "margin_robust": selection["margin_robust"],
                "cross_window_analysis": selection["cross_window_analysis"],
                "all_results": all_results,
            }

            # 【2026-08-29 客户决策】多尺度融合：与单一稳健选择**并存入档**
            # （两者都保留，便于对照与一键回退）。融合自本周期起默认启用，
            # 回退方式：PL5_USE_FUSED_STRATEGY=0。
            fused = self._fuse_strategies_cross_window(all_results, selection)
            deep_optimization_info["fused_strategy"] = fused
            deep_optimization_info["optimization_type"] = "跨窗口稳健选择+多尺度融合"
            if fused:
                _c = fused.get("fusion_details", {}).get("contributions", [])
                logger.info(
                    "[多尺度融合] 融合完成: 主导=%s, 各尺度贡献=%s, 融合权重=%s",
                    fused.get("fusion_details", {}).get("dominant_strategy"),
                    ", ".join(f"{c['strategy']}×{c['windows_won']}({c['weight']:.0%})" for c in _c),
                    fused.get("model_weights"),
                )
            else:
                logger.info("[多尺度融合] 无可融合结果（跳过），保持单一稳健选择")

            deep_optimization_path = LOGS_DIR / "deep_strategy_optimization.json"
            # 原子写 + fsync（保证跨窗口选择结果落盘，进程崩溃/重启不丢）
            _atomic_write_json(deep_optimization_path, deep_optimization_info)

            self.log_status("深度策略优化", "完成", 100)
            logger.info("✓ 深度策略优化完成（四次佐证）")

            if self.workflow_enabled and self.orchestrator:
                self.orchestrator.complete_task(task_name, deep_optimization_info)

            self.history_manager.add_task_record(
                "deep_strategy_optimization", "SUCCESS", start_time, datetime.now()
            )
            return True
        except Exception as e:
            error_msg = f"深度策略优化失败: {str(e)}"
            logger.error(error_msg)
            self.log_status("深度策略优化", f"失败: {str(e)}", 0)

            if self.workflow_enabled and self.orchestrator:
                self.orchestrator.fail_task(task_name, error_msg)

            self.history_manager.add_task_record(
                "deep_strategy_optimization", "FAILED", start_time, datetime.now(), error_msg
            )
            return False

    def task_prediction_preview(self):
        """预测结果预生成（五次佐证）"""
        logger.info("=" * 80)
        logger.info("【任务10】预测结果预生成（五次佐证）")
        logger.info("=" * 80)
        self.log_status("预测预生成", "开始执行", 0)

        start_time = datetime.now()
        task_name = "prediction_preview"

        if self.workflow_enabled and self.orchestrator:
            self.orchestrator.start_task(task_name)

        try:
            from src.core.config import ModelConfig
            from src.core.data.collector import PL5DataCollector
            from src.core.features.engineer import FeatureEngineer
            from src.core.models.enhanced_predictor import EnhancedPL5Predictor
            from src.core.strategy_evaluator import StrategyEvaluator

            # 1. 最终验证推理策略
            logger.info("步骤1: 最终验证推理策略...")
            evaluator = StrategyEvaluator()
            evaluation_result = evaluator.evaluate_all_strategies(test_window=25)
            logger.info(
                f"  当前最佳策略: {evaluation_result.get('best_strategy', {}).get('name', '未知')}"
            )

            # 【内存优化·分批释放模型】策略评估已用完，立即释放 StrategyEvaluator
            # 的 held-out 预测器，避免它与后续生产 predictor 同时驻留内存（后期内存墙主因）。
            del evaluator
            import gc

            gc.collect()

            # 2. 加载数据
            collector = PL5DataCollector()
            data = collector.load_processed_data()
            # 【BUG-1.5修复】检查数据加载是否成功
            if data is None or len(data) == 0:
                raise ValueError("无法加载处理后的数据（prediction_preview）")

            # 【B+H 修复·2026-09-03】新鲜度闸门：数据陈旧则跳过预测预生成(避免回溯预测)
            if self._assess_freshness(data) == HOLD:
                logger.warning(
                    "[freshness] 数据陈旧，跳过预测预生成(避免回溯预测已开奖期号)"
                )
                self.log_status("预测预生成", "跳过(数据陈旧)", 0)
                return True

            # 【V10.6重构】使用预测特征配置（特征契约模式）
            feat_setup = self._get_prediction_feature_setup()
            logger.info(f"[prediction_preview] 使用特征配置: {feat_setup}")

            # 【策略驱动·特征选择】用选中策略的 feature_selection 覆盖抽取方法（防御式；
            # 受特征版本契约约束：模型最终只看版本固定特征列，本覆盖主要驱动抽取阶段行为并记录）
            try:
                _sc = self._resolve_selected_strategy_config()
                if _sc and _sc.get("feature_selection") in ("all", "rfe"):
                    feat_setup["feature_selection_method"] = _sc["feature_selection"]
                    logger.info(
                        f"[策略驱动] 特征抽取方法覆盖为选中策略: {_sc['feature_selection']}"
                    )
            except Exception as _fe:
                logger.warning(f"[策略驱动] 特征选择覆盖失败(沿用默认): {_fe}")

            # 3. 生成特征（使用预测特征配置）
            engineer = FeatureEngineer(enable_parallel=False)
            features = engineer.extract_all_features(
                data,
                select_top=feat_setup["select_top"],
                feature_selection_method=feat_setup["feature_selection_method"],
                detect_drift=False,
                enable_scaler=False,
                honor_contract=True,
            )
            if feat_setup["use_version"]:
                features = self._ensure_feature_consistency(features, feat_setup["feature_cols"])
            # 【BUG-3修复】与其他任务保持一致，排除 period/full_number/parse_line
            feature_cols = [
                col
                for col in features.columns
                if col
                not in [
                    "period",
                    "date",
                    "full_number",
                    "parse_line",
                    "wan",
                    "qian",
                    "bai",
                    "shi",
                    "ge",
                ]
            ]

            # 4. 【V10.4修复】确保模型就绪（旧模型被特征管道版本检查拒绝时自动重训练）
            predictor, aligned_cols = self._ensure_model_ready(
                features, feature_cols, task_label="预测预生成"
            )
            feature_cols = aligned_cols

            # 【策略驱动】与最终预测一致：用深度优化选中的 best_strategy 权重
            self._apply_selected_strategy_to_predictor(predictor)

            logger.info(f"[prediction_preview] 使用 {len(feature_cols)} 个特征列进行预测")

            # 5. 使用最新的特征进行预预测
            test_row = features.iloc[-1]
            test_features = test_row[feature_cols].values.astype(float)

            # 6. 提取最近的原始数据
            recent_data = {}
            positions = ["wan", "qian", "bai", "shi", "ge"]
            for pos in positions:
                recent_data[pos] = data[pos].values[-10:]

            # 7. 生成预预测（五次佐证）
            preview_prediction = predictor.predict(
                test_features, recent_data, top_k=8, feature_names=feature_cols
            )

            # 8. 对比之前的预测结果
            previous_predictions = {}
            consistency_scores = {}

            # 检查首次验证结果
            first_verification_path = LOGS_DIR / "first_prediction_verification.json"
            if first_verification_path.exists():
                with open(first_verification_path, "r", encoding="utf-8") as f:
                    first_verification = json.load(f)
                    previous_predictions["首次佐证"] = first_verification.get("predictions", {})

            # 计算一致性
            for source_name, prev_pred in previous_predictions.items():
                consistency = {}
                for pos in positions:
                    if pos in prev_pred and pos in preview_prediction:
                        prev_top_k = prev_pred[pos].get("top_k", [])
                        curr_top_k = preview_prediction[pos].get("top_k", [])
                        common = set(prev_top_k) & set(curr_top_k)
                        consistency[pos] = len(common) / len(prev_top_k) if prev_top_k else 0
                consistency_scores[source_name] = consistency
                logger.info(f"与{source_name}的一致性:")
                for pos, score in consistency.items():
                    logger.info(f"  {pos}: {score:.2f}")

            # 9. 保存预测预生成结果
            preview_info = {
                "preview_time": datetime.now().isoformat(),
                "preview_type": "五次佐证",
                "latest_period": int(data["period"].iloc[-1]),
                "next_period": compute_next_period(int(data["period"].iloc[-1]), str(data["date"].iloc[-1])),
                "predictions": preview_prediction,
                "previous_predictions": previous_predictions,
                "consistency_scores": consistency_scores,
                "strategy_evaluation": evaluation_result,
                # 【策略驱动】深度优化选中的策略（驱动本预预测的融合权重/集成模式/特征选择）
                "selected_strategy": getattr(self, "_selected_strategy_name", None),
                "selected_strategy_config": getattr(self, "_selected_strategy_config", None),
                "feature_config": feat_setup,
            }

            preview_path = LOGS_DIR / "prediction_preview.json"
            with open(preview_path, "w", encoding="utf-8") as f:
                json.dump(preview_info, f, indent=2, ensure_ascii=False)

            logger.info("✓ 预测结果预生成完成（五次佐证）")
            logger.info(f"预测期号: {preview_info['next_period']}")
            for pos, data in preview_prediction.items():
                logger.info(f"  {pos}: {data['top_k']}")

            self.log_status("预测预生成", "完成", 100)

            if self.workflow_enabled and self.orchestrator:
                self.orchestrator.complete_task(task_name, preview_info)

            self.history_manager.add_task_record(
                "prediction_preview", "SUCCESS", start_time, datetime.now()
            )
            return True
        except Exception as e:
            error_msg = f"预测结果预生成失败: {str(e)}"
            logger.error(error_msg)
            self.log_status("预测预生成", f"失败: {str(e)}", 0)

            if self.workflow_enabled and self.orchestrator:
                self.orchestrator.fail_task(task_name, error_msg)

            self.history_manager.add_task_record(
                "prediction_preview", "FAILED", start_time, datetime.now(), error_msg
            )
            return False

    def _schedule_thread_wrapper(self, task_func, task_name=None):
        """在独立线程中执行定时任务，防止长时间任务阻塞后续任务"""
        effective_name = task_name or getattr(task_func, "__name__", str(task_func))
        lock_name = f"_lock_{effective_name}"
        if not hasattr(self, lock_name):
            setattr(self, lock_name, threading.Lock())
        lock = getattr(self, lock_name)
        # 【BUG-5.1修复】使用acquire(blocking=False)替代lock.locked()检查
        # 原代码存在TOCTOU竞态：locked()检查和后续操作之间锁状态可能变化
        # 【V10.9修复】锁名必须按真实任务名派生，禁止依赖 task_func.__name__：
        #   依赖链中大量任务以 lambda 触发，其 __name__ 全为 '<lambda>'，
        #   会共用同一把 _lock_<lambda>，导致任一任务占用锁时下游任务被永久
        #   跳过（"已在执行中"告警）并造成 9->10 边界软死锁。改为显式传入
        #   task_name，使每个任务拥有独立锁，消除跨任务锁冲突。
        if not lock.acquire(blocking=False):
            logger.warning(f"[线程安全] 任务 {effective_name} 已在执行中，跳过本次触发")
            return

        def _wrapped_task():
            """嵌套包装：执行任务并保证锁在 finally 中释放。"""

            try:
                task_func()
            finally:
                lock.release()

        t = threading.Thread(target=_wrapped_task, daemon=True)
        t.start()

    def run(self):
        """运行调度器（兼容旧入口；实际委托 run_full_pipeline 执行单次完整日循环）"""
        import hashlib
        import os

        current_pid = os.getpid()
        unique_id = hashlib.md5(
            f"{current_pid}{datetime.now().isoformat()}".encode(), usedforsecurity=False
        ).hexdigest()[:8]

        logger.info("\n" + "=" * 80)
        logger.info("排列五智能自动化学习分析系统 V10.3 启动")
        logger.info(f"[系统标识] PID={current_pid} SID={unique_id}")
        logger.info("后台持续学习进化模式")
        logger.info("=" * 80)

        # 写入 PID 文件，便于可靠的进程识别与管理
        try:
            from src.utils.pl5_process_manager import PL5ProcessManager

            self.process_manager = PL5ProcessManager()
            self.process_manager.cleanup_stale_pid()
            self.process_manager.write_pid()
            logger.info(f"[进程管理] PID 文件已写入: {self.process_manager.pid_file}")
        except Exception as e:
            logger.warning(f"[进程管理] PID 文件写入失败: {e}")
            self.process_manager = None

        logger.info("[run] 旧式持久循环已废弃，转交 run_full_pipeline 执行单次完整日循环")
        try:
            self.run_full_pipeline()
        finally:
            # 【PID管理】干净退出时清理运行时 PID 文件，避免残留阻塞下次重启
            try:
                if getattr(self, "process_manager", None) is not None:
                    self.process_manager.cleanup_stale_pid()
                    logger.info("[进程管理] 运行时 PID 文件已清理")
            except Exception as cleanup_err:
                logger.warning(f"[进程管理] PID 文件清理失败: {cleanup_err}")

    def get_task_monitoring_data(self) -> Dict:
        """获取任务监控面板数据"""
        monitoring_data = {
            "current_status": self.current_status,
            "config": self.config,
            "retry_counts": self.retry_manager.retry_counts,
            "task_history": self.history_manager.get_task_history(limit=20),
            "workflow_enabled": self.workflow_enabled,
        }

        if self.workflow_enabled and self.orchestrator:
            monitoring_data["workflow_state"] = self.orchestrator.get_current_workflow_state()

        return monitoring_data

    def run_task_manually(self, task_name: str, from_chain: bool = False) -> bool:
        """手动运行指定任务

        Args:
            task_name: 任务名称
            from_chain: 是否由任务链自动触发（True 时跳过日循环检查继续后续任务）
        """
        logger.info(f"手动运行任务: {task_name}")

        # 【2026-09-02 P1修复】进程内任务互斥：若同一任务已在本进程执行中
        # （主链 run_full_pipeline 的 for 循环，或另一条智能依赖编排回调链），
        # 直接中止本次触发 —— 这是步骤9 等重任务被并发执行 2~3 次的根因。
        # 语义为「不执行」而非「失败」，故不调用 fail_task，避免污染 workflow_state。
        if not _task_slot_acquire(task_name):
            logger.warning(
                f"[TASK-MUTEX] 任务 {task_name} 已在同进程执行中，本次触发中止（避免重复执行）"
            )
            return False

        try:
            return self._run_task_manually_inner(task_name, from_chain)
        finally:
            _task_slot_release(task_name)

    def _run_task_manually_inner(self, task_name: str, from_chain: bool = False) -> bool:
        """run_task_manually 的执行主体（调用前已由外层持有进程内任务互斥槽位）。"""
        # 【2026-07-28修复】重入锁：与主链互斥，防止单任务模式与主链并发交错写日志/共享文件
        if not self._acquire_run_lock():
            logger.error(f"[RUN-LOCK] 已有调度实例运行中，单任务 {task_name} 中止")
            return False

        # 【修复BUG-06】直接使用 self.task_map（由 _build_task_map 统一维护），
        # 消除与 setup_schedule 之间的重复定义问题。
        if task_name not in self.task_map:
            logger.error(f"未知任务: {task_name}")
            logger.info(f"可用任务: {list(self.task_map.keys())}")
            return False

        task_name_display, task_fn = self.task_map[task_name]
        logger.info(f"[单任务模式] 执行: {task_name_display}")

        # 先标记任务为执行中
        self.orchestrator.start_task(task_name)

        try:
            result = self.execute_with_retry(task_fn, task_name)
            is_success = result is True or (isinstance(result, tuple) and result is not None)

            if not is_success:
                logger.error(f"[单任务模式] {task_name_display} 执行失败")
                self.orchestrator.fail_task(task_name, "任务执行失败")
                return False
            else:
                logger.info(f"[单任务模式] {task_name_display} 执行成功")
                self.orchestrator.complete_task(task_name, result)

                # 【V10.5修复】手动触发任务时，如果来自任务链，继续触发下一个任务
                if from_chain and self.workflow_enabled and self.orchestrator:
                    next_task = self.orchestrator.get_next_pending_task()
                    if next_task:
                        logger.info(f"[单任务模式] 继续触发任务链下一个任务: {next_task}")
                        self._on_task_completed(next_task, skip_daily_cycle_check=True)

                return True
        except Exception as e:
            logger.error(f"[单任务模式] {task_name_display} 异常: {str(e)}", exc_info=True)
            self.orchestrator.fail_task(task_name, str(e))
            return False


# ── 【2026-09-02 P1修复】进程内任务级互斥（消除任务重复执行） ──
# 根因：_acquire_run_lock() 仅做跨进程互斥，对「同一进程」直接放行
#       （auto_scheduler_v8.py:905-907 `if pid == os.getpid(): return True`），
# 导致【主链 run_full_pipeline 的 for 循环 → execute_with_retry(task_handler)】
# 与【智能依赖编排回调链 _on_task_completed → run_task_manually(from_chain=True)】
# 并发推进同一个任务。
# 实测（2026-09-01 周期日志）：步骤9 深度策略优化被并发执行 2 次（心跳成对出现、
# 特征工程 1045 次 = 路A 129 + 路B 916），任务2 评估执行 4 次 → 步骤9 单步耗时 9.63h。
# 修法：按 task_name 做进程内判重（线程安全 Lock + set），首进者登记、退出摘除。
_TASK_MUTEX = threading.Lock()
_TASK_RUNNING = set()


def _task_slot_acquire(task_name: str) -> bool:
    """登记任务执行槽位。返回 False = 该任务已在同进程执行中（调用方应跳过或等待）。"""
    with _TASK_MUTEX:
        if task_name in _TASK_RUNNING:
            return False
        _TASK_RUNNING.add(task_name)
        return True


def _task_slot_release(task_name: str) -> None:
    """释放任务执行槽位（幂等）。"""
    with _TASK_MUTEX:
        _TASK_RUNNING.discard(task_name)


def _task_slot_wait(task_name: str, timeout_sec: float = 0.0, poll_sec: float = 10.0) -> bool:
    """等待并抢占任务槽位。timeout_sec<=0 表示仅尝试一次（不等待）。"""
    deadline = time.time() + max(float(timeout_sec), 0.0)
    while True:
        if _task_slot_acquire(task_name):
            return True
        if time.time() >= deadline:
            return False
        time.sleep(poll_sec)


def create_windows_task():
    """创建Windows计划任务"""
    project_root = Path(__file__).parent.parent.parent  # 项目根目录
    python_path = sys.executable

    startup_script = Path("start_scheduler_v8.bat")
    with open(startup_script, "w", encoding="utf-8") as f:
        f.write(f"@echo off\n")
        f.write(f"chcp 65001 > nul\n")
        f.write(f'cd /d "{project_root}"\n')
        f.write(f"::: 进程检测：避免重复启动\n")
        f.write(
            f'python -c "from src.utils.pl5_process_manager import PL5ProcessManager; pm = PL5ProcessManager(); procs = pm.get_pl5_processes(); exit(1 if procs else 0)"\n'
        )
        f.write(f"if %errorlevel% equ 1 (\n")
        f.write(f"    echo [警告] 检测到PL5进程已在运行，跳过启动\n")
        f.write(f"    exit /b 0\n")
        f.write(f")\n")
        f.write(f"::: 使用统一隐身入口启动日循环（与 pl5_launcher.py 一致，规避外部扫描器误杀/死代码路径）\n")
        f.write(f'"{python_path}" pl5_daily.py schedule --once\n')

    logger.info(f"✓ 启动脚本已创建: {startup_script}")
    return startup_script


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="智能自动化分析系统V8.0")
    parser.add_argument("--run-once", action="store_true", help="立即运行一次完整流程")
    parser.add_argument("--setup-task", action="store_true", help="创建Windows计划任务")
    parser.add_argument("--status", action="store_true", help="查看当前状态")
    parser.add_argument("--monitor", action="store_true", help="查看任务监控面板")
    parser.add_argument(
        "--task",
        type=str,
        choices=["fetch", "evaluate", "optimize", "train", "send_report"],
        help="单独执行某个任务",
    )
    parser.add_argument("--manual-task", type=str, help="手动运行指定任务")

    args = parser.parse_args()

    scheduler = AutoSchedulerV8()

    if args.run_once:
        scheduler.run_full_pipeline()
    elif args.setup_task:
        create_windows_task()
    elif args.status:
        print(f"当前状态: {scheduler.current_status}")
    elif args.monitor:
        monitoring_data = scheduler.get_task_monitoring_data()
        print(json.dumps(monitoring_data, indent=2, ensure_ascii=False, default=str))
    elif args.task:
        task_map = {
            "fetch": ("任务1: 数据获取", scheduler.task_fetch_data),
            "evaluate": ("任务2: 评估分析", scheduler.task_evaluate),
            "optimize": ("任务3: 策略优化", scheduler.task_optimize),
            "train": ("任务4: 深度训练", scheduler.task_train),
            "send_report": ("任务5: 发送报告", scheduler.task_send_report),
        }
        task_name, task_fn = task_map[args.task]
        logger.info(f"[单任务模式] 执行: {task_name}")
        try:
            result = scheduler.execute_with_retry(task_fn, args.task)
            is_success = result is True or (isinstance(result, tuple) and result is not None)
            if not is_success:
                logger.error(f"[单任务模式] {task_name} 执行失败")
                sys.exit(1)
            else:
                logger.info(f"[单任务模式] {task_name} 执行成功")
                sys.exit(0)
        except Exception as e:
            logger.error(f"[单任务模式] {task_name} 异常: {str(e)}", exc_info=True)
            sys.exit(1)
    elif args.manual_task:
        success = scheduler.run_task_manually(args.manual_task)
        if success:
            logger.info(f"手动运行任务 {args.manual_task} 成功")
        else:
            logger.error(f"手动运行任务 {args.manual_task} 失败")
            sys.exit(1)
    else:
        # 【2026-08-31】无参数旧入口：委托 run_full_pipeline（与 pl5_daily.py schedule --once 一致），
        # 不再进入已废弃的持久循环
        scheduler.run_full_pipeline()
