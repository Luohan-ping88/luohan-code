"""
智能自动化分析系统 - 后台持续学习进化
调度流程优化模块 V10.3
增强: 统一错误分类、结构化日志、错误恢复机制、任务调度监控
包含任务失败重试机制、异常报警系统、任务状态持久化、任务依赖管理等功能
新增: 特征版本管理、系统健康监控
"""
import json
import logging  # O-32: 模块级 logging，供 L50 sklearn 兼容补丁异常处理器使用（logger 在 L75 才定义）
import os
import sys
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

import pandas as pd

from src.app.scheduler.helpers import (  # noqa: F401  兼容测试再导出
    _is_task_success,
    _json_safe,
    _out_of_sample_top1,
)
from src.app.scheduler.task_retry_mgr import TaskHistoryManager, TaskRetryManager
from src.app.scheduler.win_task import (
    _task_slot_acquire,
    _task_slot_release,
    _task_slot_wait,
    create_windows_task,
)
from src.core.utils.time_utils import now_utc8, parse_iso_aware

# 先添加路径
sys.path.insert(0, str(Path(__file__).parent.parent.parent))
sys.path.insert(0, str(Path(__file__).parent.parent))

# 【B+H 修复·2026-09-03】开奖日历 / 期号安全推算 / 新鲜度闸门（仅依赖标准库，导入安全）
from src.core.adaptive.period_calendar import (
    FRESH,
    HOLD,
    assess_freshness,
    compute_next_period,
)

# 【关键】sklearn 版本兼容性补丁 - 修复旧模型在新版 sklearn 中的兼容性问题
try:
    pass  # 自动执行所有补丁
except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
    # logger 在 L75 才定义，此处须用模块级 logging，避免异常处理器自身 NameError。
    # 【O-43】原写 get_logger(__name__)，但该名在 L71 才导入（早于导入点）-> F821/NameError。
    # ⛔ 不可写成 logging.getLogger(__name__)：那会绕过 PL5 包装，渲染标签丢掉 PL5 前缀
    #    （O-32/O-37 F6 规则）。故用与模块路径一致的显式 PL5 字面量。
    logging.getLogger("PL5.src.app.auto_scheduler_v8").warning(
        f"[sklearn_compat] 补丁加载失败: {e}"
    )

# 然后导入配置，确保 MODELS_DIR 等在使用前已定义
from src.core.config import LOGS_DIR, MODELS_DIR, RESULTS_DIR
from src.core.features.feature_version_manager import (
    get_feature_version_manager,
    load_contract_lock,
)
from src.core.utils.atomic_io import atomic_write_json
from src.core.utils.errors import (
    ConfigError,
    ConfigSafeLoader,
    ConfigValueError,
    DataError,
    ModelError,
    NetworkError,
    PL5BaseError,
    RecoveryStrategy,
    StructuredLogger,
    structured_logger,
)
from src.core.utils.logger import get_logger
from src.core.workflow import IntelligentWorkflowOrchestrator
from src.core.workflow.intelligent_time_scheduler import IntelligentTimeScheduler

logger = get_logger("scheduler")

# 任务依赖关系定义
TASK_DEPENDENCIES = {
    "data_fetch": [],
    "evaluation": ["data_fetch"],
    "optimization": ["evaluation"],
    "training": ["optimization"],
    "send_report": ["training"],
}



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
        self.custom_tasks: list[str] = []  # 将在 init_orchestrator 后填充
        self.task_map: dict[str, tuple] = {}  # 将在 _build_task_map() 后填充
        self._custom_tasks: list[str] = []  # 额外任务列表（不加入主链 task_order）
        # 【审计 H2】任务依赖图：主链执行前逐任务校验，失败/阻断不静默放行下游。
        self.task_dependencies: dict[str, list[str]] = {}

        self.load_config()
        # 【审计 H5】生成有效配置快照：显式声明 scheduler/model/workflow 的合并结果与冲突，
        # 后续新代码统一从 effective_config 读取，避免“哪个文件生效”不可审计。
        try:
            from src.core.config_effective import snapshot_effective_config

            self.effective_config = snapshot_effective_config()
            logger.info(
                "[effective_config] hash=%s conflicts=%d warnings=%d",
                self.effective_config.get("config_hash"),
                len(self.effective_config.get("conflicts") or []),
                len(self.effective_config.get("warnings") or []),
            )
        except Exception as _cfg_e:  # 边界统一捕获异常并记录（含异常对象）
            self.effective_config = {}
            logger.warning(f"[effective_config] 快照失败(非阻断): {_cfg_e!r}")
        self.load_workflow_config()
        self.init_orchestrator()
        self.init_time_scheduler()
        self._build_task_map()  # 构建任务映射表
        self.load_current_status()
        self.start_time = now_utc8()  # 记录调度器启动时间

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
            except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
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
            "data_fetch_time": defaults.get("data_fetch_time", "23:16"),  # 开奖后获取数据
            "evaluation_time": defaults.get("evaluation_time", "23:16"),  # 模型评估和调优
            "optimization_start": defaults.get("optimization_start", "23:46"),  # 策略优化
            "training_start": defaults.get("training_start", "01:31"),  # 深度训练
            "incremental_training_time": defaults.get(
                "incremental_training_time", "09:01"
            ),  # 增量训练
            "incremental_training_morning": defaults.get(
                "incremental_training_morning", "09:01"
            ),  # 上午增量训练
            "first_prediction_verification": defaults.get(
                "first_prediction_verification", "11:01"
            ),  # 首次预测验证
            "incremental_training_noon": defaults.get(
                "incremental_training_noon", "13:01"
            ),  # 中午增量训练
            "incremental_training_afternoon": defaults.get(
                "incremental_training_afternoon", "15:01"
            ),  # 下午增量训练
            "deep_strategy_optimization": defaults.get(
                "deep_strategy_optimization", "17:01"
            ),  # 深度策略优化
            "prediction_preview": defaults.get("prediction_preview", "18:01"),  # 预测预生成
            "final_prediction_time": defaults.get("final_prediction_time", "19:01"),  # 最终预测
            "final_prediction_verification_time": defaults.get(
                "final_prediction_verification_time", "20:01"
            ),  # 最终预测验证
            "pre_sale_prediction_time": defaults.get(
                "pre_sale_prediction_time", "21:01"
            ),  # 售前最终预测
            "training_deadline": "18:01",
            "email_send_time": defaults.get("email_send_time", "21:16"),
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
            except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
                logger.error(f"加载智能工作流配置失败: {e}，使用默认配置")
                self._use_default_workflow_config()
        else:
            logger.warning(f"智能工作流配置文件不存在: {self.workflow_config_file}，使用默认配置")
            self._use_default_workflow_config()

    def _use_default_workflow_config(self):
        """使用默认智能工作流配置"""
        self.workflow_config = {
            "enabled": False,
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

    def _callback_chain_enabled(self) -> bool:
        """【审计 H1】回调链自动续跑开关。

        默认 False：`run_full_pipeline` 是唯一执行器，任务按 custom_tasks + 依赖门控顺序执行。
        仅当 workflow_config.intelligent_scheduling.callback_chain_enabled=true 时，
        才回退旧的“完成即触发下一任务”线程链（用于紧急回滚）。
        """
        try:
            return bool(
                (self.workflow_config or {})
                .get("intelligent_scheduling", {})
                .get("callback_chain_enabled", False)
            )
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[智能依赖编排] 回调链开关读取失败(按关闭处理): {e!r}")
            return False

    def _on_task_completed(self, next_task_name: str, skip_daily_cycle_check: bool = False):
        """【智能依赖编排】任务完成回调函数，触发下一个任务。

        【审计 H1 2026-10-25】默认不再自动续跑：主链是唯一执行器。
        旧行为（回调链线程）保留为显式开关，避免双执行器并发导致：
          - 同一任务被两条路径推进，仅靠进程内互斥兜底；
          - 主链大量任务变成 SKIPPED，执行归属不可判定。
        """
        if not self._callback_chain_enabled():
            logger.info(
                "[智能依赖编排] 回调链已关闭(默认)：任务 %s 由主链按依赖顺序执行",
                next_task_name,
            )
            return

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
            logger.info("[智能依赖编排] 有任务正在执行中，将在当前任务完成后自动触发")
            return

        # 触发下一个任务
        logger.info(f"[智能依赖编排] 立即执行任务: {next_task_name}")
        self._schedule_thread_wrapper(
            lambda: self.run_task_manually(next_task_name, from_chain=True),
            task_name=next_task_name,
        )

    def _is_in_daily_cycle(self) -> bool:
        """检查是否在日循环周期内（23:01 - 次日21:16）"""
        from datetime import time

        now = now_utc8()
        current_time = now.time()

        cycle_start_time = time(23, 1)  # 日循环开始时间
        cycle_end_time = time(21, 16)  # 日循环结束时间

        # 在日循环周期内的条件：
        # 1. 当前时间 >= 23:01（今天的日循环开始）
        # 2. 或者当前时间 <= 21:16（昨天日循环的延续，与 cycle_end_time 同源）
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
                logger.info("智能工作流编排器初始化成功（启用智能依赖编排）")
            except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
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
                # [B-02 已评估·保持静默] 非异常：未知任务「排最后」是本排序键的设计语义，
                # 每次重排任务都会命中若干个未登记任务 → 属预期控制流，
                # 加日志会造成每周期固定噪声；故只留评估说明，不改控制流。
                return len(expected_order)

        self.orchestrator.task_order.sort(key=sort_key)

        logger.info(
            f"[任务链] 主链任务顺序: {[t for t in self.orchestrator.task_order if t in expected_order]}"
        )
        self.orchestrator._save_state()

    def init_time_scheduler(self):
        """初始化智能时间调度器"""
        try:
            email_time = self.config.get("email_send_time", "21:16")
            self.time_scheduler = IntelligentTimeScheduler(draw_time="21:25", email_time=email_time)
            logger.info("智能时间调度器初始化成功")

            # 显示调度摘要
            summary = self.time_scheduler.get_schedule_summary()
            logger.info(f"[智能时间调度] 策略: {summary['strategy']}")
            logger.info(f"[智能时间调度] 距离开奖: {summary['time_to_draw']}")
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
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
            ("learning_digest", "任务1c: 学习经验纪要(四步对账)", "task_learning_digest"),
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
            # 【LBSC M0-A·2026-10-17】过程监控证据产出: config-gated(process_monitor.enabled,
            # 代码默认 False, 真值由 config 供), 启用时插主链 data_fetch 之后(治理门同周期证据)。
            ("process_monitor", "任务18: 过程监控证据产出", "task_process_monitor"),
            # 【LBSC M2 前置·2026-10-17】侧边界供给裁决(影子): config-gated(lateral_supply.enabled,
            # 代码默认 False, 真值由 config 供), 启用时插主链 send_report 之前(影子裁决, 零落地)。
            ("lateral_supply", "任务19: 侧边界供给裁决(影子)", "task_lateral_supply_sweep"),
            # 【OC 可决策面·2026-10-19 客户授权全线接线】OC 决策 artifact + 假设池 + genome 回放:
            # config-gated(oc_decision.enabled, 代码默认 False), 启用时插 send_report 之前;
            # 产出全部落 OC 自留地(logs/oc_decisions/ + models/observability_center_decisions.json),
            # 绝不写 direction_cards/guidance 生产台账, 绝不改 gate_verdict / 权重 / pkl。
            ("oc_decision_sweep", "任务20: OC可决策面扫描(影子)", "task_oc_decision_sweep"),
            # 【M2 影子准入对照·2026-10-19 客户授权】方向卡 L0 影子裁决(空转根因纠正):
            # config-gated(direction_admission_shadow.enabled, 代码默认 False), 启用时插
            # send_report 之前; 对当日 L0 卡在内存副本上跑 walk-forward+置换影子裁决,
            # 结果只写 logs/oc_decisions/admission_shadow/, 绝不改卡/台账/gate_verdict。
            ("direction_admission_shadow", "任务21: 方向卡准入影子对照(M2)", "task_direction_admission_shadow"),
            # 【学习产物观测·2026-10-20 客户拍板 Q1/Q2/Q3/Q4】把 A 类学习产物 + B 类会话状态 +
            # 模型层演进接入 OC：产出 logs/oc_learning_artifacts.json（供 collect_learning_artifacts
            # 消费）+ 逐期 history（漂移/效果配对基线）。收敛判定只回答「稳定 / 漂移 / 结构性变化」，
            # 绝不判「变好/变坏」（命中率恒等 0.80，校准方向 <100 期不可判）。
            # 锚 send_report 之后：纯只读观测，不需要前置数据；非阻断，异常不影响交付。
            ("learning_artifact_sweep", "任务22: 学习产物观测(OC)", "task_learning_artifact_sweep"),
            # 【审计 H3/H6 2026-10-25】统一学习契约唯一评估点：所有证据产出后执行一次，
            # 训练侧只消费上一周期契约。默认启用；config.learning_contract.enabled=false 可回退。
            ("learning_contract", "任务23: 统一学习契约", "task_learning_contract"),
            # 【审计 H8 2026-10-25】OC 统一快照 + system_health：主链最后一个观测任务。
            ("observability_center_sweep", "任务24: 可观测中心统一快照", "task_observability_center_sweep"),
            # 【M1-06 2026-11-18】prospective 锁箱逐期同步 + 达标后自动评估：
            # 每周期 sync 必跑；评估仅在期数达标时跑（避免 results/ 每日堆积 NOT_READY）。
            ("lockbox_sweep", "任务27: 锁箱同步与评估", "task_lockbox_sweep"),
            ("signal_pool", "任务25: 信号经验池(不判噪声)", "task_signal_pool"),
            ("param_bank", "任务26: 模型参数库(MoE稀疏启用)", "task_param_bank"),
            # 【监督子系统 2026-11-22】六维只读监督：训练推理/逻辑策略/学习回灌/函数应用/
            # 超参激活/闭环态。每周期产出 md 报告 + json 快照，纯观测非阻断。
            ("supervisor_sweep", "任务28: 六维监督子系统", "task_supervisor_sweep"),
            # 【闭环监督 2026-11-22】动作仲裁与执行：六维 verdict × super_learning → 下一训练动作，
            # shadow 仅记录；apply 按白名单真实执行，全程非阻断。
            ("auto_action_sweep", "任务29: 闭环监督动作仲裁与执行", "task_auto_action_sweep"),
            # 【2026-08-31 删除额外任务】原 8 个额外优化任务(extra_training/hyperparameter_tune/
            # ensemble_refine/auto_learn_task/strategy_selection/ga_optimizer/sa_optimizer/full_training)
            # 仅在已废弃的 run() 旧循环(_execute_extra_optimization_tasks)中"计划"触发，生产主链
            # run_full_pipeline 从不触发；且主链 16 步约 9.5~11.5h，完成时已临近下一周期开奖，
            # 无剩余时间执行，客户确认予以删除（详见审计报告）。注册任务由 28 降为 20。
            # 【2026-10-17 LBSC M0-A/M2 前置】增补 process_monitor(任务18, 锚 data_fetch+1) 与
            # lateral_supply(任务19, 锚 send_report 之前) 两个 config-gated 任务: 注册任务 20→22;
            # 二者默认 enabled=false 不挂链, custom_tasks 主链 16 步不变, 启用时动态插入。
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
        # 【审计 H1/H7 2026-10-25】插入位置改为 send_report 之后：扫描为影子观测，
        # 不得阻塞交付；其结论供末尾 learning_contract 消费。
        if self.config.get("signal_gate", {}).get("enabled", False):
            if "signal_gate_sweep" not in self.custom_tasks:
                self.custom_tasks.append("signal_gate_sweep")
                logger.info("[信号门控] signal_gate.enabled=true, 已挂主链(send_report 之后)")
        else:
            if "signal_gate_sweep" in self.custom_tasks:
                self.custom_tasks.remove("signal_gate_sweep")

        # ── 【LBSC M2 前置·侧边界供给裁决(影子)】仅在 lateral_supply.enabled 时插入主链 ──
        # 【审计 H1/H7】send_report 之后；影子裁决不得阻塞交付。
        if self.config.get("lateral_supply", {}).get("enabled", False) is True:
            if "lateral_supply" not in self.custom_tasks:
                self.custom_tasks.append("lateral_supply")
                logger.info("[LBSC] lateral_supply.enabled=true, 已挂主链(send_report 之后, 影子裁决)")
        else:
            if "lateral_supply" in self.custom_tasks:
                self.custom_tasks.remove("lateral_supply")

        # ── 【多视界分布漂移扫描】仅在 horizon_drift.enabled 时插入主链 ──
        # 【审计 H1/H7】send_report 之后（影子扫描不阻塞交付）。
        if self.config.get("horizon_drift", {}).get("enabled", False):
            if "horizon_drift_sweep" not in self.custom_tasks:
                self.custom_tasks.append("horizon_drift_sweep")
                logger.info("[分布漂移] horizon_drift.enabled=true, 已挂主链(send_report 之后)")
        else:
            if "horizon_drift_sweep" in self.custom_tasks:
                self.custom_tasks.remove("horizon_drift_sweep")

        # ── 【OC 可决策面·2026-10-19】仅在 oc_decision.enabled 时插入主链 ──
        # 【审计 H1/H7】send_report 之后；影子决策不得阻塞交付。
        if self.config.get("oc_decision", {}).get("enabled", False) is True:
            if "oc_decision_sweep" not in self.custom_tasks:
                self.custom_tasks.append("oc_decision_sweep")
                logger.info("[OC] oc_decision.enabled=true, 已挂主链(send_report 之后, 影子)")
        else:
            if "oc_decision_sweep" in self.custom_tasks:
                self.custom_tasks.remove("oc_decision_sweep")

        # ── 【M2 影子准入对照·2026-10-19】仅在 direction_admission_shadow.enabled 时插入主链 ──
        # 【审计 H1/H7】send_report 之后；24min 级影子裁决不得延迟交付。
        if self.config.get("direction_admission_shadow", {}).get("enabled", False) is True:
            if "direction_admission_shadow" not in self.custom_tasks:
                self.custom_tasks.append("direction_admission_shadow")
                logger.info("[M2影子] direction_admission_shadow.enabled=true, 已挂主链(send_report 之后)")
        else:
            if "direction_admission_shadow" in self.custom_tasks:
                self.custom_tasks.remove("direction_admission_shadow")

        # ── 【学习产物观测·2026-10-20 客户拍板 Q4】默认启用, 插在 send_report 之后 ──
        # 纯只读观测(采集 A/B/M 三类产物 + 收敛判定 + 效果配对), 只写 logs/, 不碰预测。
        # 放在交付之后: 不影响 send_report 时点; 非阻断, 异常仅告警。
        # 关闭方式: config.learning_artifact_sweep.enabled = false。
        if self.config.get("learning_artifact_sweep", {}).get("enabled", True) is True:
            if "learning_artifact_sweep" not in self.custom_tasks:
                self.custom_tasks.append("learning_artifact_sweep")
                logger.info(
                    "[学习产物] learning_artifact_sweep.enabled=true, 已挂主链末尾(交付之后, 只读)"
                )
        else:
            if "learning_artifact_sweep" in self.custom_tasks:
                self.custom_tasks.remove("learning_artifact_sweep")

        # ── 【M1-06 2026-11-18】prospective 锁箱逐期同步 + 达标后自动评估 ──
        # 每周期必跑 sync（幂等，只追加新开奖期）；评估仅在期数达标时跑，
        # 避免每天往 results/ 落一份 NOT_READY 报告。纯观测、非阻断。
        # 必须排在 observability_center_sweep 之前, 否则 OC 快照会看到本任务 pending
        # （O-111② 同类问题），导致 pipeline.healthy 结构性恒 False。
        if self.config.get("prospective_lockbox", {}).get("enabled", True) is True:
            if "lockbox_sweep" not in self.custom_tasks:
                self.custom_tasks.append("lockbox_sweep")
                logger.info(
                    "[锁箱] prospective_lockbox.enabled=true, 已挂主链"
                    "(交付之后/OC 快照之前)"
                )
        else:
            if "lockbox_sweep" in self.custom_tasks:
                self.custom_tasks.remove("lockbox_sweep")

        # ── 【审计 H3/H6 2026-10-25】统一学习契约：主链最后一个任务 ──
        # 必须在 signal_gate / horizon_drift / self_evolve / evaluation 全部产出后执行；
        # 追加到末尾可确保不阻塞 send_report 交付，同时让契约吃到本周期最新证据。
        if self.config.get("learning_contract", {}).get("enabled", True) is True:
            if "learning_contract" not in self.custom_tasks:
                self.custom_tasks.append("learning_contract")
                logger.info(
                    "[学习契约] learning_contract.enabled=true, 已挂主链末尾"
                    "(全部证据产出后单点评估)"
                )
        else:
            if "learning_contract" in self.custom_tasks:
                self.custom_tasks.remove("learning_contract")

        # ── 【监督子系统 2026-11-22】六维只读监督：挂 learning_contract 之后、OC 之前 ──
        # 必须排在 observability_center_sweep 之前，否则 OC 快照会看到本任务 pending
        # （O-111② 同类问题），导致 pipeline.healthy 结构性恒 False。读上一周期终态文件。
        if self.config.get("supervisory_subsystem", {}).get("enabled", True) is True:
            if "supervisor_sweep" not in self.custom_tasks:
                self.custom_tasks.append("supervisor_sweep")
                logger.info(
                    "[监督] supervisory_subsystem.enabled=true, 已挂主链"
                    "(learning_contract 之后/OC 快照之前)"
                )
        else:
            if "supervisor_sweep" in self.custom_tasks:
                self.custom_tasks.remove("supervisor_sweep")

        # ── 【闭环监督 2026-11-22】动作仲裁与执行：必须排在 supervisor_sweep 之后、
        # observability_center_sweep 之前（依赖本周期六维快照，且避免 OC 快照看到本任务
        # pending → O-111② pipeline.healthy 结构性恒 False）。
        if self.config.get("closed_loop_auto_action", {}).get("enabled", True) is True:
            if "auto_action_sweep" not in self.custom_tasks:
                self.custom_tasks.append("auto_action_sweep")
                logger.info(
                    "[闭环监督] closed_loop_auto_action.enabled=true, 已挂主链"
                    "(supervisor 之后/OC 快照之前, mode 由 config 决定)"
                )
        else:
            if "auto_action_sweep" in self.custom_tasks:
                self.custom_tasks.remove("auto_action_sweep")

        # ── 【审计 H8 2026-10-25】OC 统一快照 + 统一健康视图：主链最后执行 ──
        if self.config.get("observability_center", {}).get("enabled", True) is True:
            if "observability_center_sweep" not in self.custom_tasks:
                self.custom_tasks.append("observability_center_sweep")
                logger.info(
                    "[可观测中心] observability_center_sweep.enabled=true, 已挂主链末尾"
                    "(OC 快照 + system_health)"
                )
        else:
            if "observability_center_sweep" in self.custom_tasks:
                self.custom_tasks.remove("observability_center_sweep")

        # ── 【自动化复盘迭代·2026-08-17】仅在 continuous_review.enabled 时插入主链 ──
        # 模块纯观测+证据门控, 非阻断: 异常仅告警, 不影响后续 send_report。
        #
        # 【2026-08-29 客户洞察·复盘前置】原插入于 send_report 之前(周期末尾)，导致
        # 本周期产出的复盘假设只能被**下一周期**的 research_sweep 消费 ——
        # 因 research_sweep 插在主链更靠前的位置，它读 review_hypotheses.json
        # 时读到的是上一周期的产物，经验闭环**滞后 1 日**。故前移至排产早段，
        # 使 research_sweep 得以消费**本周期**假设，经验闭环由滞后 1 日变为本周期即时。
        #
        # 【O-126a·2026-11-01 修正锚点】原锚点写死 "data_fetch"，注释断言
        # 「复盘的唯一硬依赖是 pl5_processed.csv」—— 这个断言是错的：复盘真正的数据源是
        # prediction_archive.json 的 reconciled/hits，而那是 **reconcile_archive(任务1b)**
        # 的产物，任务链里 reconcile_archive 本来就紧跟 data_fetch。
        # 锚在 data_fetch+1 会把 continuous_review 插到 reconcile_archive **之前**
        # （process_monitor 同样锚 data_fetch+1 且后插，实测顺序变成
        #  data_fetch -> process_monitor -> continuous_review -> reconcile_archive），
        # 于是复盘每轮都以「未对账」状态读取归档 -> hits 兜底填 0 -> 因果层报出
        # 「命中率 0.7733→0.2、Δ=-0.5733、p=0.0」的伪崩塌（2026-11-01 实测：
        # 23:11:56 复盘、23:12:11 才对账，KB 中 22/217 期 hits 全 0）。
        # 现锚定到 reconcile_archive 之后：既不改变「排产早段、research_sweep 可消费本周期
        # 假设」的原意（仍在 evaluation 之前），又让复盘读到已对账的事实。
        # 回退开关：PL5_REVIEW_AFTER_DATA=0 恢复"send_report 之前"的旧行为。
        if self.config.get("continuous_review", {}).get("enabled", False):
            if "continuous_review" not in self.custom_tasks:
                _after_data = os.environ.get("PL5_REVIEW_AFTER_DATA", "1").strip().lower() in (
                    "1",
                    "true",
                    "yes",
                    "on",
                )
                # 优先 reconcile_archive；退化链保证「绝不排到对账之前」。
                _anchor_pref = (
                    ("reconcile_archive", "data_fetch") if _after_data else ("send_report",)
                )
                _anchor = next((a for a in _anchor_pref if a in self.custom_tasks), None)
                if _anchor is not None:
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

        # ── 【LBSC M0-A·过程监控证据产出】仅在 process_monitor.enabled 时插入主链 ──
        # 插入位置: data_fetch 之后(锚 data_fetch+1)。
        # ⚠️ 顺序耦合已收敛(O-126a·2026-11-01): continuous_review 的锚点改为
        # reconcile_archive 之后，两块的相对次序不再依赖本块的书写位置——
        # 现固定为 data_fetch -> process_monitor(+1) -> reconcile_archive -> continuous_review。
        # 保留"本块位于 continuous_review 块之后"的书写顺序，仅为与历史 diff 对齐、降低回归风险。
        # 默认 enabled=false(代码级字面量, 真值由 config 供) -> 不挂链;
        # 严格 `is True` 判断: 非布尔真值(如字符串)一律视为关闭(失败关闭, 层2 测试锁)。
        if self.config.get("process_monitor", {}).get("enabled", False) is True:
            if "process_monitor" not in self.custom_tasks:
                if "data_fetch" in self.custom_tasks:
                    _idx = self.custom_tasks.index("data_fetch")
                    self.custom_tasks.insert(_idx + 1, "process_monitor")
                else:
                    self.custom_tasks.append("process_monitor")
                logger.info(
                    "[过程监控] process_monitor.enabled=true, 已插入主链(data_fetch 之后)"
                    "——治理门同周期证据(M0-A)"
                )
        else:
            if "process_monitor" in self.custom_tasks:
                self.custom_tasks.remove("process_monitor")

        # 主链成员至此最终定型（含 enabled 开关动态插入的扫描任务），同步进编排器状态表
        self.task_dependencies = self._build_task_dependencies()
        self._sync_chain_tasks_into_orchestrator_state()
        if self.orchestrator is not None:
            try:
                self.orchestrator.set_active_tasks(self.custom_tasks)
            except Exception as _at_e:  # 边界统一捕获异常并记录（含异常对象）
                logger.warning(f"[task_map] active_tasks 登记失败(完成判定回退 task_order): {_at_e!r}")

    def _build_task_dependencies(self) -> dict[str, list[str]]:
        """【审计 H2】单一依赖图。

        设计原则：
          - 核心链严格串行：data_fetch → reconcile → evaluation → optimization →
            training → self_evolve → incremental → 三次佐证 → deep → preview →
            final → final_verif → pre_sale → send_report；
          - 扫描/观测任务挂在交付之后或作为叶子，不阻塞 send_report；
          - learning_contract 依赖本周期全部关键证据（self_evolve/signal/horizon/evaluation）。
        运行时只保留当前 custom_tasks 中实际存在的依赖，避免“配置关闭的任务”造成永久阻断。
        """
        deps = {
            "data_fetch": [],
            "process_monitor": ["data_fetch"],
            "continuous_review": ["data_fetch"],
            "reconcile_archive": ["data_fetch"],
            "learning_digest": ["reconcile_archive"],
            "evaluation": ["data_fetch", "reconcile_archive"],
            "optimization": ["evaluation"],
            "training": ["optimization"],
            "self_evolve": ["training"],
            "incremental_training": ["self_evolve"],
            "first_prediction_verification": ["incremental_training"],
            "second_prediction_verification": ["first_prediction_verification"],
            "third_prediction_verification": ["second_prediction_verification"],
            "deep_strategy_optimization": ["third_prediction_verification"],
            "prediction_preview": ["deep_strategy_optimization"],
            "final_prediction": ["prediction_preview"],
            "final_prediction_verification": ["final_prediction"],
            "pre_sale_prediction": ["final_prediction_verification"],
            # 交付优先：扫描任务即使失败也不阻断邮件。
            "send_report": ["pre_sale_prediction"],
            "research_sweep": ["pre_sale_prediction"],
            "signal_gate_sweep": ["send_report"],
            "horizon_drift_sweep": ["signal_gate_sweep"],
            "lateral_supply": ["signal_gate_sweep"],
            "oc_decision_sweep": ["horizon_drift_sweep"],
            "direction_admission_shadow": ["oc_decision_sweep"],
            "learning_artifact_sweep": ["send_report"],
            # 【M1-06 2026-11-18】锁箱同步/评估只读 processed + 归档 + 台账，挂交付之后（非阻断）
            "lockbox_sweep": ["send_report"],
            # 【监督子系统 2026-11-22】六维只读监督，读上一周期终态文件，挂交付之后（非阻断）
            "supervisor_sweep": ["send_report"],
            # 【闭环监督 2026-11-22】影子动作仲裁依赖本周期六维快照（非阻断）
            "auto_action_sweep": ["supervisor_sweep"],
            "learning_contract": [
                "self_evolve",
                "evaluation",
            ],
            # 【P1-A 2026-11-22】OC 须晚于两份监督任务（否则 O-111② 结构性恒 False；关闭任务由 active 过滤剔除）
            "observability_center_sweep": ["send_report", "supervisor_sweep", "auto_action_sweep"],
            # 【2026-11-03】信号经验池读的是各 sweep 落盘的状态 ⇒ 挂在可观测中心之后（链尾）
            "signal_pool": ["observability_center_sweep"],
            # 【2026-11-03】参数库挂在信号池之后（两者都只读状态、链尾）
            "param_bank": ["signal_pool"],
        }
        active = set(self.custom_tasks)
        return {task: [d for d in deps.get(task, []) if d in active] for task in active}

    def _sync_chain_tasks_into_orchestrator_state(self):
        """【2026-09-18 sweep 注册时序修复】把主链(custom_tasks)实际包含、但编排器状态表
        尚未登记的任务补入 orchestrator.state["tasks"]（仅状态表，不入 task_order）。

        修因：research_sweep / signal_gate_sweep / horizon_drift_sweep / continuous_review
        由本方法所在流程按 enabled 开关动态插入主链，时点晚于 init_orchestrator →
        _register_custom_tasks，从未进过编排器状态表 —— 其处理器结束时调用
        orchestrator.complete_task(task_name) 每周期固定打 3 条
        「[WorkflowOrchestrator] 任务不存在: *_sweep」ERROR（纯噪声，实测 20260917 周期）。
        补登记后 complete_task 正常落账，且这些任务获得与主链一致的续跑语义
        （同周期重启后已完成的扫描不再重跑；新周期由 _load_state→_init_state 全量重置）。

        为什么不入 task_order：智能依赖编排回调链（get_next_pending_task →
        _on_task_completed → run_task_manually）只遍历 task_order；扫描任务只应由
        主链 run_full_pipeline 顺序执行，入 task_order 会被回调链提前触发、改变现有
        执行路径。配套地在 orchestrator.complete_task 对不在 task_order 的任务跳过
        「完成级联」，避免扫描完成时把 workflow_status 提前置为 completed。

        getattr 守卫：scripts/_test_taskmap_selfcheck.py 用仅含 logger/config 的
        stub 调 _build_task_map()，本方法此时必须可安全空转。
        """
        orchestrator = getattr(self, "orchestrator", None)
        if orchestrator is None:
            return
        from src.core.workflow.orchestrator import TaskStatus

        for task in self.custom_tasks:
            if task not in orchestrator.state["tasks"]:
                orchestrator.state["tasks"][task] = {
                    "status": TaskStatus.PENDING.value,
                    "start_time": None,
                    "end_time": None,
                    "result": None,
                    "error": None,
                    "retry_count": 0,
                    "last_executed_time": None,
                    "is_missed": False,
                }
                logger.info(f"[task_map] 已补登记主链任务到工作流状态表: {task}")

    def load_current_status(self):
        """加载当前状态"""
        try:
            status_file = LOGS_DIR / "scheduler_v8_status.json"
            if status_file.exists():
                with open(status_file, "r", encoding="utf-8") as f:
                    self.current_status = json.load(f)
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"加载当前状态失败: {e}")

    def save_current_status(self):
        """保存当前状态"""
        try:
            status_file = LOGS_DIR / "scheduler_v8_status.json"
            # 【2026-08-27 修复】原子写：避免 guard/sentinel 在写中途读到半截状态(误判未运行)
            atomic_write_json(status_file, self.current_status)
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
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
            # [B-02 已评估·保持静默] OSError(ESRCH/EPERM) = 进程不存在或无权限 ⇒ 判「死」，
            # 是本函数的核心正常返回分支（每次加锁判活都会命中）；非 OSError 的异常才是
            # 非预期，已由下方 L739 except Exception 留痕（保守判活）。两侧语义已闭环，不重复记。
            return False
        except Exception as _e:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[_pid_alive] 进程存活探测异常, 保守判活: {_e}")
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
            except Exception as _e:  # 边界统一捕获异常并记录（含异常对象）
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
        except Exception as e:  # 边界统一捕获全部异常（兜底）
            # [B-02 静默except加固] 控制流零变更：仍返回 +inf（视作陈旧，保证活性），仅补留痕。
            # FileNotFoundError = 尚无锁文件（日间常态，guard/sentinel 与加锁路径轮询），
            # 无条件 WARNING 将刷屏（噪声纪律，与 B-01 pl5_proc_utils:L396 同款策略）；
            # 其余 OSError/异常（权限、路径类型）属非预期，落盘。
            if not isinstance(e, FileNotFoundError):
                logger.warning(
                    "[auto_scheduler:L776 _lock_age_hours] 锁文件 mtime 读取失败(按陈旧 +inf 处理): %r", e
                )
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
            {"pid": os.getpid(), "started_at": now_utc8().isoformat()},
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
            except Exception as _e:  # 边界统一捕获异常并记录（含异常对象）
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

        try:
            if not os_lock.exists():
                return True
        except Exception as _probe_err:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning("[run-lock] 陈旧锁存在性探测异常，按可清理处理: %r", _probe_err)  # 【Q-06】真静默补留痕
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
        except Exception as _e:  # 边界统一捕获异常并记录（含异常对象）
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
            except Exception as _e:  # 边界统一捕获异常并记录（含异常对象）
                logger.warning(
                    f"[RUN-LOCK] PL5_RUN_LOCK_FAIL_OPEN_AFTER={raw!r} 非法，回退默认值 "
                    f"{self.RUN_LOCK_FAIL_OPEN_AFTER_DEFAULT}: {_e}"
                )
        return self.RUN_LOCK_FAIL_OPEN_AFTER_DEFAULT

    def _run_lock_failcount_path(self):
        """运行锁连续失败计数的落盘路径。"""


        return LOGS_DIR / ".scheduler_run_lock_failcount"

    def _read_run_lock_failures(self) -> int:
        """已累计的连续加锁失败次数（读取失败按 0 处理，不影响主判据）。"""
        try:
            return int(self._run_lock_failcount_path().read_text(encoding="utf-8").strip())
        except Exception as e:  # 边界统一捕获全部异常（兜底）
            # [B-02 静默except加固] 控制流零变更：仍按 0 计（不影响主判据），仅补留痕。
            # 与 B-01 pl5_proc_utils:L518 同款：FileNotFoundError = 计数尚未建立（首次/已重置）常态，
            # 仅内容损坏等真实异常落盘。
            if not isinstance(e, FileNotFoundError):
                logger.warning(
                    "[auto_scheduler:L891 _read_run_lock_failures] 失败计数读取失败(按 0 计): %r", e
                )
            return 0

    def _bump_run_lock_failures(self) -> int:
        """连续失败计数 +1 并持久化。写盘失败也不影响本次返回值（内存值仍生效）。"""
        n = self._read_run_lock_failures() + 1
        try:
            p = self._run_lock_failcount_path()
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(str(n), encoding="utf-8")
        except Exception as _e:  # 边界统一捕获异常并记录（含异常对象）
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
        except Exception as _e:  # 边界统一捕获异常并记录（含异常对象）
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
        except Exception as _verify_err:  # 边界统一捕获异常并记录（含异常对象）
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
                # [B-02 已评估·保持静默] 正常竞争分支：目标函数 _resolve_run_lock 内部
                # 对「已有实例运行 / 锁不可解析」两种结果均有 warning 留痕（L1031/L1037 附近），
                # 此处再记会造成同一事件双份日志。
                return self._resolve_run_lock(lock, os_lock)
            try:
                # 2) 持 OS 锁期间做 JSON pid 判活/陈旧抢占，确保逻辑一致
                if lock.exists():
                    try:
                        data = json.loads(lock.read_text(encoding="utf-8"))
                    except Exception as _le:  # 边界统一捕获全部异常（兜底）
                        # [B-02 静默except加固] 控制流零变更：仍按 {} 处理（pid=None → 视作陈旧锁抢占），仅补留痕。
                        # 必须可见：此处吞掉意味着「原锁内容不可解析」这一事实无从追溯，
                        # 而后续会直接抢占并重写该锁（与 _resolve_run_lock 的保守中止策略不同）。
                        # 低频（仅持 OS 锁后的判活阶段发生），warning 不构成刷屏。
                        logger.warning(
                            "[RUN-LOCK] 锁文件内容不可解析(按陈旧锁抢占处理): %r", _le
                        )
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
                except Exception as _e:  # 边界统一捕获异常并记录（含异常对象）
                    # [Tier-1] 句柄关闭失败不阻断（进程退出时由 OS 回收），仅留痕
                    logger.warning(f"[RUN-LOCK] 锁句柄关闭失败(已忽略): {_e}")
                try:
                    os_lock.unlink()
                except Exception as _e:  # 边界统一捕获异常并记录（含异常对象）
                    # [Tier-1] OS 锁文件删除失败会在下次启动留下陈旧锁，须可见
                    logger.warning(f"[RUN-LOCK] OS锁文件删除失败(已忽略): {_e}")
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            # [B-02 已评估·保持静默] 异常已转交 _on_run_lock_error：该函数内部对
            # 「归属校验失败 / 保守中止 / 达阈值降级放行」四种结果均有 warning|error 留痕（L913+），
            # 此处重复记录只会产生同義噪声。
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
                except Exception as _e:  # 边界统一捕获异常并记录（含异常对象）
                    # [B-02 已评估·保持静默] 异常对象已转存 unparsable_err，且 unparsable=True
                    # 后所有可达路径必命中 L1031/L1037 其中一条 warning 留痕（不可解析+较新 → 中止；
                    # 不可解析+已老化 → 清理）；此处再加日志即为同一事件重复记。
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
                except Exception as _e:  # 边界统一捕获异常并记录（含异常对象）
                    # [Tier-1] 删不掉陈旧锁 → 后续重试会撞 FileExistsError 返回 False，行为已闭环，仅留痕
                    logger.warning(f"[RUN-LOCK] 陈旧锁删除失败(已忽略, 本次将判定为已有实例): {_e}")
            # 重试一次（OS 锁可能已被释放；若为崩溃残留则先按 mtime 老化清理）
            self._clear_stale_os_lock(os_lock)
            try:
                fd = os.open(str(os_lock), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                os.close(fd)
                os_lock.unlink()
            except FileExistsError:
                # [B-02 静默except加固] 控制流零变更：仍返回 False（本次加锁中止），仅补留痕。
                # 语义 = 重试窗口内 OS 锁仍被他方持有；这是竞态下的预期分支，用 info 而非 warning
                # （避免把正常并发当作故障告警），每周期至多一次，不构成刷屏。
                logger.info(
                    "[RUN-LOCK] OS 锁重试仍被占用 → 本次加锁中止(已有实例持有锁)"
                )
                return False
            # [Run-Lock 加固] 原子写锁
            self._write_run_lock(lock)
            self._reset_run_lock_failures()
            atexit.register(self._release_run_lock)
            return True
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            # [B-02 已评估·保持静默] 同 _acquire_run_lock：异常已转交 _on_run_lock_error，
            # 其内部分支均有 warning|error 留痕，此处不重复记录。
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
                except Exception as _e:  # 边界统一捕获异常并记录（含异常对象）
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
                except Exception as _e:  # 边界统一捕获异常并记录（含异常对象）
                    logger.warning(f"[RUN-LOCK] 锁文件删除失败(已忽略): {_e}")
        except Exception as _e:  # 边界统一捕获异常并记录（含异常对象）
            # [Tier-1] 释放锁整体失败不阻断主流程，但须可见——否则下次启动可能误判"有实例在跑"
            logger.warning(f"[RUN-LOCK] 释放运行锁失败(已忽略): {_e}")

    def send_alert(self, task_name: str, error_msg: str, level: str = "ERROR"):
        """发送异常报警 - 增强版，带结构化日志和错误分类"""
        structured_logger.log_operation_start(
            StructuredLogger.OPERATION_EMAIL_SEND,
            {"action": "alert", "task": task_name, "level": level},
        )
        start_time = time.time()
        # 【审计 H8】统一告警状态机：先登记 active alert（去重/确认/恢复），再发邮件。
        try:
            from src.core.monitoring.alert_center import raise_alert

            raise_alert(
                severity=level,
                source="scheduler",
                message=str(error_msg),
                dedup_key=str(task_name),
                owner="scheduler",
            )
        except Exception as _ac_e:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[alert_center] 告警登记失败(非阻断): {_ac_e!r}")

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

                    # 【S-06】先加载仓库根 .env，使 PL5_AUTH_CODE 无需系统级环境变量
                    try:
                        from dotenv import load_dotenv as _load_dotenv

                        _load_dotenv(str(Path(__file__).resolve().parents[2] / ".env"))
                    except ImportError as _de:
                        # [B-02 静默except加固] 控制流零变更：仍跳过 .env 加载，仅补留痕。
                        # 可见性必要：dotenv 缺失 ⇒ PL5_AUTH_CODE 环境变量无从注入 ⇒ 回退明文配置取码，
                        # 属凭据来源降级（F-06 凭据治理面），此前完全静默。
                        logger.warning(
                            "[send_alert] python-dotenv 不可用，跳过 .env 加载"
                            "(auth_code 回退配置明文): %r", _de
                        )
                        pass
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

                    # 【M-15】报警邮件正文为 HTML，而 task_name / error_msg 常含堆栈、
                    # 路径、SQL 片段等，其中的 < > & 会被邮件客户端当作标签解析，
                    # 轻则正文错乱、重则被注入任意 HTML。统一转义后再拼接。
                    from html import escape as _html_escape

                    _esc_task = _html_escape(str(task_name), quote=True)
                    _esc_level = _html_escape(str(level), quote=True)
                    _esc_err = _html_escape(str(error_msg), quote=True)
                    _esc_state = _html_escape(
                        json.dumps(self.current_status, ensure_ascii=False, default=str),
                        quote=True,
                    )
                    subject = f"PL5系统异常报警 - {task_name}"
                    content = f"""
                    <h2>PL5系统异常报警</h2>
                    <p><strong>任务名称:</strong> {_esc_task}</p>
                    <p><strong>错误类型:</strong> {_esc_level}</p>
                    <p><strong>错误信息:</strong> {_esc_err}</p>
                    <p><strong>时间:</strong> {now_utc8().strftime('%Y-%m-%d %H:%M:%S')}</p>
                    <p><strong>系统状态:</strong> {_esc_state}</p>
                    """

                    recipients = email_conf.get("recipients", [])
                    send_success = 0
                    for recipient in recipients:
                        try:
                            result = sender.send_report(recipient, subject, content)
                            if result:
                                send_success += 1
                        except Exception as recip_err:  # 边界统一捕获异常并记录（含异常对象）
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
            logger.exception(f"发送报警邮件失败: {e!s}")
            structured_logger.log_operation_failure(
                StructuredLogger.OPERATION_EMAIL_SEND,
                PL5BaseError(f"Alert email failed: {e}", original_error=e),
                (time.time() - start_time) * 1000,
            )

    def _oc_emit_span(self, task_name, phase, start_time=None, ok=None):
        """可观测中心运行时埋点（只读、fail-open）。绝不改动控制流。

        v2 全链路轨迹：在 execute_with_retry 这一唯一 chokepoint 埋点，覆盖主链
        全部任务（含 data_fetch/evaluation/send_report 特例）及手动/CLI 调用。
        任何异常被吞掉，不影响重试/返回逻辑。
        """
        try:
            from src.core.observability.oc_runtime import emit_span
            emit_span(task_name=task_name, phase=phase, start_time=start_time, ok=ok)
        except Exception:
            pass

    def execute_with_retry(self, task_func, task_name: str, *args, **kwargs):
        """执行任务并带重试机制 - 增强版，支持结构化日志和错误分类"""
        structured_logger.log_operation_start(
            StructuredLogger.OPERATION_TASK_SCHEDULE, {"task": task_name, "action": "execute"}
        )
        start_time = time.time()
        self._oc_emit_span(task_name, "start", start_time)
        retry_count = 0

        while True:
            try:
                result = task_func(*args, **kwargs)
                # 【O-77 影子留痕 2026-10-14】历史判据「返回 False 视为成功」本轮**不改**（该判定波及
                # 全部任务，须先积累真实频次再定）；此处仅打点观测，**零行为变动**：不改返回值、
                # 不改重试判定、不改控制流。用严格 `is False`，避免把 0/''/[] 等合法返回值误计。
                if result is False:
                    logger.warning(
                        f"[O-77][TASK-RETURN-FALSE] task={task_name} 返回 False 但被判定为成功"
                        f"（纯观测留痕，判定与控制流未改动）"
                    )
                self.retry_manager.reset_retry_count(task_name)

                duration_ms = (time.time() - start_time) * 1000
                structured_logger.log_operation_success(
                    StructuredLogger.OPERATION_TASK_SCHEDULE,
                    duration_ms,
                    {"task": task_name, "status": "SUCCESS", "retries": retry_count},
                )
                self._oc_emit_span(task_name, "end", start_time, ok=True)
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
                    self._oc_emit_span(task_name, "end", start_time, ok=False)
                    return None
                else:
                    logger.exception(f"[{task_name}] 未知异常: {e!s}")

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
                        f"任务 {task_name} 第 {retry_count} 次失败，" f"{delay}秒后重试: {e!s}"
                    )
                    time.sleep(delay)
                else:
                    duration_ms = (time.time() - start_time) * 1000
                    structured_logger.log_operation_failure(
                        StructuredLogger.OPERATION_TASK_SCHEDULE, error_obj, duration_ms
                    )

                    error_msg = f"任务 {task_name} 多次重试后最终失败: {e!s}"
                    logger.error(error_msg)
                    self.send_alert(task_name, error_msg)
                    self.history_manager.add_task_record(
                        task_name, "FAILED", now_utc8(), now_utc8(), str(e)
                    )
                    self._oc_emit_span(task_name, "end", start_time, ok=False)
                    raise

    def task_fetch_data(self):
        """自动获取新的开奖数据"""
        logger.info("=" * 80)
        logger.info("【任务1】自动获取开奖数据")
        logger.info("=" * 80)
        self.log_status("数据获取", "开始执行", 0)

        start_time = now_utc8()
        task_name = "data_fetch"

        if self.workflow_enabled and self.orchestrator:
            self.orchestrator.start_task(task_name)

        try:
            from src.core.data.collector import PL5DataCollector

            collector = PL5DataCollector()
            # data_fetch 链首：强制联网重拉一次，下游任务靠周期判据读盘复用。
            df = collector.get_data_for_cycle(force=True)
            logger.info(f"✓ 数据获取完成: {len(df)} 条记录")

            latest_period = df["period"].iloc[-1]
            logger.info(f"✓ 最新期号: {latest_period}")

            self.current_status["last_run"] = now_utc8().isoformat()
            self.log_status("数据获取", "完成", 100)

            # 【修复】数据获取成功后，自动更新 last_completed_period 到配置文件
            try:
                self.config["last_completed_period"] = str(latest_period)
                self.save_config()
                logger.info(f"✓ 已更新 last_completed_period -> {latest_period}")
            except Exception as cfg_err:  # 边界统一捕获异常并记录（含异常对象）
                logger.warning(f"更新 last_completed_period 失败（不影响主流程）: {cfg_err}")

            # 【O-25 P1 2026-09-28】启动期台账连续性只读告警（不阻塞/不改期号/不补录）。
            # data_fetch 完成时刻语义明确：刚入库开奖的那期应已在前一周期被预测并归档，
            # 缺失即断号已成型（详见 src/core/data/archive_continuity.py 模块 docstring）。
            try:
                from src.core.data.archive_continuity import warn_if_continuity_broken

                warn_if_continuity_broken(logger)
            except Exception as _cont_err:  # 边界统一捕获异常并记录（含异常对象）
                logger.warning(f"[台账连续性] 检查入口异常(忽略，不影响主流程): {_cont_err}")

            if self.workflow_enabled and self.orchestrator:
                self.orchestrator.complete_task(
                    task_name, {"record_count": len(df), "latest_period": latest_period}
                )

            self.history_manager.add_task_record(
                "data_fetch", "SUCCESS", start_time, now_utc8()
            )
            return True
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            error_msg = f"数据获取失败: {e!s}"
            logger.error(error_msg)
            self.log_status("数据获取", f"失败: {e!s}", 0)

            if self.workflow_enabled and self.orchestrator:
                self.orchestrator.fail_task(task_name, error_msg)

            self.history_manager.add_task_record(
                "data_fetch", "FAILED", start_time, now_utc8(), error_msg
            )
            return False

    def task_evaluate(self):
        """评估预测期的逻辑推理及命中情况（智能决策版本）"""
        logger.info("=" * 80)
        logger.info("【任务2】评估预测逻辑与命中情况")
        logger.info("=" * 80)
        logger.info("  智能决策：根据命中率决定后续操作")
        self.log_status("评估分析", "开始执行", 0)

        start_time = now_utc8()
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

            final_elapsed = (now_utc8() - start_time).total_seconds() / 3600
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
                except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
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
                "evaluation", "SUCCESS", start_time, now_utc8()
            )
            # 【2026-09-20 T-1 修复】原 return (should_retrain, reason) 是 2 元组，
            # should_retrain=False（决策"策略微调"）时会被 _is_task_success 的
            # `result[0] is not False` 启发式误判为 FAILED（与 M-23 历史
            # (False,"错误") 兼容写法冲突），导致假 ERROR + 重复执行评估 + 周期 +42min。
            # 改为返回带显式 status 的 dict，命中 _is_task_success 的 dict 分支
            # （status="SUCCESS" -> True），should_retrain/reason/decision 一并携带，
            # 不影响 complete_task 已持久化的语义。失败路径仍返回裸 False（见下）。
            return {
                "status": "SUCCESS",
                "should_retrain": should_retrain,
                "reason": reason,
                "decision": decision,
            }
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            error_msg = f"评估失败: {e!s}"
            logger.error(error_msg)
            self.log_status("评估分析", f"失败: {e!s}", 0)

            if self.workflow_enabled and self.orchestrator:
                self.orchestrator.fail_task(task_name, error_msg)

            self.history_manager.add_task_record(
                "evaluation", "FAILED", start_time, now_utc8(), error_msg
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

        start_time = now_utc8()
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
                logger.info("   如果使用这个策略，又会怎么样？可能会有更好的预测效果！")

            final_elapsed = (now_utc8() - start_time).total_seconds() / 3600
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
                "optimization", "SUCCESS", start_time, now_utc8()
            )
            return True
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            error_msg = f"优化失败: {e!s}"
            logger.error(error_msg)
            self.log_status("策略优化", f"失败: {e!s}", 0)

            if self.workflow_enabled and self.orchestrator:
                self.orchestrator.fail_task(task_name, error_msg)

            self.history_manager.add_task_record(
                "optimization", "FAILED", start_time, now_utc8(), error_msg
            )
            return False

    def _current_enabled_feature_groups(self) -> list[str]:
        """返回当前实际启用的特征组名列表（供经验回放归因分析使用）。

        【2026-08-30 V-basic 直启用·自学习可观测】
        V-basic(pl5_basic_patterns)按业务要求直启用、不过 OOS 增益门；相应地必须让
        自学习能"看见"它——把启用的特征组写进回放记录，merit_ledger 的
        by_feature_group 维度才会为该组累计样本外战绩，自学习方可分析如何应用。
        """
        try:
            from src.core.features.engineer import FeatureConfig

            return list(FeatureConfig().get_enabled_features() or [])
        except Exception as _e:  # 边界统一捕获异常并记录（含异常对象）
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
            except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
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
                                last_updated = parse_iso_aware(last_updated_str)
                                cache_age = now_utc8() - last_updated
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
                            except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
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
                    except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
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
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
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
            config_data = {"best_config": config, "last_updated": now_utc8().isoformat()}
            # 【V10.2修复】同时保存到 LOGS_DIR 和 MODELS_DIR，与 dynamic_validator.py 保持一致
            for config_dir in [LOGS_DIR, MODELS_DIR]:
                best_config_path = config_dir / "best_feature_config.json"
                with open(best_config_path, "w", encoding="utf-8") as f:
                    json.dump(config_data, f, indent=2, ensure_ascii=False)
                logger.info(f"[_save_feature_config] 特征配置已保存到: {best_config_path}")
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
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
                # 【2026-10-06·缺口④】特征版本登记可能由污染进程写入（v20261006_002113
                # 实证 186 列含 R8 ride-along），预测配置直喂模型前强制净化，单一真源。
                from src.core.features.engineer import (
                    purge_ridealong_from_contract,
                )

                _purged, _removed = purge_ridealong_from_contract(
                    list(latest_version["feature_cols"])
                )
                if _removed:
                    logger.warning(
                        "[_get_prediction_feature_setup] 特征版本 %s 含 %d 个契约外 "
                        "ride-along 列，预测配置已净化: %d -> %d 列",
                        latest_version.get("version_id", "unknown"),
                        len(_removed),
                        len(latest_version["feature_cols"]),
                        len(_purged),
                    )
                result["feature_cols"] = _purged
                result["feature_selection_method"] = latest_version.get("feature_config", {}).get(
                    "feature_selection_method", "rfe"
                )
                result["use_version"] = True
                version_id = latest_version.get("version_id", "unknown")
                logger.info(
                    f"[_get_prediction_feature_setup] 使用特征版本 {version_id}: {len(result['feature_cols'])} 个特征"
                )
                return result
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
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
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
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
                        # 【2026-10-06·缺口②】版本文件可能由污染进程登记（10-06 00:21
                        # 实证 v20261006_002113 为 186 列含 R8 ride-along——旧代码进程
                        # 12908 内存无净化逻辑），对齐前强制净化。契约外列一律不入
                        # 模型；若 pkl 维度与净化后契约不一致，由模型加载/推理维度
                        # 校验 fail-fast，倒逼重训，绝不静默跟随旧 pkl 对齐到 186。
                        from src.core.features.engineer import (
                            purge_ridealong_from_contract,
                        )

                        _purged, _removed = purge_ridealong_from_contract(
                            list(expected_feature_cols)
                        )
                        if _removed:
                            logger.warning(
                                "[_ensure_feature_consistency] 特征版本 %s 含 %s 个契约外 "
                                "ride-along 列，对齐前已净化: %s → %s 列（剔除: %s）",
                                version_id,
                                len(_removed),
                                len(expected_feature_cols),
                                len(_purged),
                                _removed[:5],
                            )
                        expected_feature_cols = _purged
                        logger.info(
                            f"[_ensure_feature_consistency] 从特征版本 {version_id} 加载期望特征列: {len(expected_feature_cols)} 个"
                        )
            except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
                logger.warning(f"[_ensure_feature_consistency] 加载特征版本失败: {e}")

        if not expected_feature_cols:
            logger.info("[_ensure_feature_consistency] 无期望特征列，返回所有特征")
            return df_features

        # 【2026-10-06·缺口④】显式传入的期望列同样可能源自被污染进程登记的特征
        # 版本（v20261006_002113 实证 186 列），对齐前统一净化，与 None 分支同真源。
        from src.core.features.engineer import purge_ridealong_from_contract

        _in_purged, _in_removed = purge_ridealong_from_contract(
            list(expected_feature_cols)
        )
        if _in_removed:
            logger.warning(
                "[_ensure_feature_consistency] 传入期望列含 %d 个契约外 ride-along "
                "列，对齐前已净化: %d -> %d 列",
                len(_in_removed),
                len(expected_feature_cols),
                len(_in_purged),
            )
        expected_feature_cols = _in_purged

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

    def _load_all_verification_results(self) -> dict:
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
                except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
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

    def _calculate_verification_consistency(self, verification_results: dict) -> dict:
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

    # ── 【2026-09-25 告警治理·方案C】生产注入门槛判定的进程级记忆化 ──
    # 背景：_resolve_selected_strategy_config() 是**唯一判定点**，但同一周期内被
    # final_prediction / pre_sale_prediction / prediction_preview 三个任务**各调用两次**
    # （本文件 :4950/:4997、:5629/:5679、:6743/:6789）共 6 次 → 同一条门槛拒绝告警
    # 重复 6 条，淹没真正的异常。现按 (文件指纹, 融合开关) 记忆化：同周期内只做
    # 1 次判定、最多 1 条告警；文件被改写（任务9重写/下一周期）时指纹必变 → 缓存
    # 自动失效，绝不会读到陈旧决策。缓存只装**已作出的确定性判定**，异常与文件缺失不入缓存。
    # 守护进程可长驻多周期，故设上限（FIFO 淘汰），避免无界增长。
    _STRATEGY_GATE_CACHE = {}
    _STRATEGY_GATE_CACHE_MAX = 64

    @staticmethod
    def _deep_strategy_signature(ds_path):
        """deep_strategy_optimization.json 的内容指纹 = (路径, mtime_ns, size)。

        不可 stat 时返回 None（调用方据此跳过缓存，保持原来每次重读的行为）。
        """
        try:
            st = ds_path.stat()
        except OSError as e:
            logger.warning(f"[策略驱动] 深度策略优化文件 stat 失败(本次不使用缓存): {e}")
            return None
        return (str(ds_path), int(st.st_mtime_ns), int(st.st_size))

    @staticmethod
    def _to_float_or_none(value, default=None):
        """把 json 里的数值字段安全转成 float；None / 不可转换时返回 default。"""
        if value is None:
            return default
        try:
            return float(value)
        except (TypeError, ValueError) as _e:
            # [B-02 静默except加固] 控制流零变更：仍返回 default，仅补留痕。
            # 本工具被台账/裁定文件逐字段调用，不可转换值（null/脏串）属不可信输入的正常分支，
            # 用 debug 避免逐字段刷屏；如需排查，将 PL5 根 handler 调至 DEBUG 即可见。
            logger.debug(
                "[auto_scheduler:L2129 _to_float_or_none] 值 %r 转 float 失败(回退 %r): %r",
                value, default, _e,
            )
            return default

    # 【2026-11-07 学习贯通·客户令】根因（台账 logs/fusion_weight_arbitration 实证）：
    # 深度策略优化在 margin=0.0（跨窗口策略并列）时产出 fused/best 权重与
    # define_strategies()["default"] 逐位全等（0.28/0.08/0.08/0.14/0.16/0.26），
    # 经 _apply_selected_strategy_to_predictor 注入后以 strategy_override 抢占
    # _resolve_fusion_weights 的 dynamic 分支（enhanced_predictor.py :4318-4324），
    # 令 regret/experience_replay 对 self.weights 的改写在融合读点被静默丢弃
    # （2026-11-07 台账：单次最终预测丢弃 4926 条 mutation，regret Δ_L∞=0.0573）。
    # 客户令「学习产出必须喂给主链」⇒ 权重与 default 全等时不注入，放行动态学习权重。
    # D5 可回退：PL5_DEFAULT_STRATEGY_PASSTHROUGH=0 恢复旧行为（等价权重照常注入）。
    @staticmethod
    def _default_passthrough_enabled() -> bool:
        """default 等价策略放行开关：默认启用（客户令 2026-11-07），=0 回退旧注入行为。"""
        return os.environ.get("PL5_DEFAULT_STRATEGY_PASSTHROUGH", "1").strip().lower() not in (
            "0",
            "false",
            "no",
            "off",
        )

    @staticmethod
    def _cfg_weights_default_equivalent(mw) -> bool:
        """判定候选策略权重是否与 define_strategies()['default'] 逐位全等（≤1e-9）。

        全等 ⇒ 该注入在融合数值上是零操作，只会抢占动态学习权重读点。判定失败
        （含结构异常）一律按「不等价」处理，回退原注入流程（fail-safe 到旧行为）。
        """
        try:
            if not isinstance(mw, dict) or not mw:
                return False
            from src.core.strategy_evaluator import StrategyEvaluator

            base = (StrategyEvaluator().define_strategies() or {}).get("default", {}).get(
                "model_weights"
            )
            if not isinstance(base, dict) or not base:
                return False
            if set(mw.keys()) != set(base.keys()):
                return False
            return all(abs(float(mw[k]) - float(base[k])) <= 1e-9 for k in mw.keys())
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            logger.debug(f"[策略驱动] default 等价判定异常(按不等价处理): {e}")
            return False

    def _resolve_selected_strategy_config(self):
        """【策略驱动】读取深度策略优化选中的 best_strategy 完整配置（权重/集成模式/特征选择）。

        返回 dict: {'name', 'model_weights', 'ensemble_method', 'feature_selection'} 或 None（无/失败）。
        防御式：任何异常都返回 None，由调用方回退默认动态权重。

        【2026-09-25 告警治理·方案C】本方法是唯一判定点，此处做进程级记忆化：同一份
        deep_strategy_optimization.json + 同一融合开关 → 只判定一次、最多一条 WARNING。
        返回值与所有分支行为**逐位不变**（缓存命中直接返回同一份 dict）。
        """
        try:
            ds_path = LOGS_DIR / "deep_strategy_optimization.json"
            if not ds_path.exists():
                return None
            sig = self._deep_strategy_signature(ds_path)
            fuse_switch = os.environ.get("PL5_USE_FUSED_STRATEGY", "1").strip().lower()
            cache_key = (sig, fuse_switch)
            if sig is not None and cache_key in self._STRATEGY_GATE_CACHE:
                return self._STRATEGY_GATE_CACHE[cache_key]
            cfg, decided = self._compute_selected_strategy_config()
            if sig is not None and decided:
                cache = self._STRATEGY_GATE_CACHE
                while len(cache) >= self._STRATEGY_GATE_CACHE_MAX:
                    cache.pop(next(iter(cache)), None)
                cache[cache_key] = cfg
            return cfg
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[策略驱动] 解析选中策略前置检查失败: {e}")
            return None

    def _compute_selected_strategy_config(self):
        """【2026-09-25 告警治理·方案C】_resolve_selected_strategy_config 的原判定体。

        逻辑逐位未改，仅把返回值包成 (cfg|None, decided)。decided=True 表示该结果是
        基于当前文件内容作出的**确定性判定**，可安全入缓存；异常分支 decided=False
        （不入缓存，保留下一次调用重试的机会）。
        """
        try:
            from src.core.strategy_evaluator import StrategyEvaluator

            ds_path = LOGS_DIR / "deep_strategy_optimization.json"
            if not ds_path.exists():
                return None, False
            ds = json.loads(ds_path.read_text(encoding="utf-8"))
            best_name = ds.get("best_strategy")
            if not best_name:
                return None, True
            # 生产注入必须经过跨窗口一致性和最小优势门槛；单窗口最佳只允许影子运行。
            # 【2026-09-25 O-13 方案B1·客户全权授权】margin_robust 字段语义已随生成端
            # _select_strategy_cross_window 升级为 B1 判据（wins 严格胜出 ∨ wins 并列且
            # margin>=eps），落地 2026-08-29 客户「默认启用多尺度融合」决策；本门槛
            # 表达式（robust ∧ margin_robust ∧ n_windows>=2）结构保持一个字符不改。
            robust = bool(ds.get("robust", False))
            margin_robust = bool(ds.get("margin_robust", False))
            cross_window = ds.get("cross_window_analysis", {}) or {}
            n_windows = int(cross_window.get("n_windows", 0) or 0)
            if not (robust and margin_robust and n_windows >= 2):
                # 【2026-09-25 告警升级】带上可诊断字段，一眼区分「结构性拒绝(margin<0)」
                # 与「临界抖动(0<=margin<eps)」；保持 WARNING 级别便于 grep。
                margin_val = self._to_float_or_none(cross_window.get("margin"))
                margin_txt = "n/a" if margin_val is None else f"{margin_val:+.4f}"
                if not margin_robust:
                    if margin_val is not None and margin_val < 0:
                        verdict = (
                            "结构性拒绝: 胜者靠胜出次数当选但跨窗口均值低于次者"
                            "(margin<0, 现判据下 margin_robust 恒 False)"
                        )
                    else:
                        verdict = "临界抖动: 0<=margin<eps, 未达最小优势门槛"
                elif not robust:
                    verdict = "无一致胜出: 胜出窗口数 < min_wins_for_consensus"
                else:
                    verdict = "窗口数不足: n_windows<2, 单窗口结论只允许影子运行"
                logger.warning(
                    f"[策略驱动] 策略 {best_name!r} 未通过生产注入门槛: "
                    f"robust={robust}, margin_robust={margin_robust}, windows={n_windows} | "
                    f"诊断: best_strategy={best_name!r}, margin={margin_txt}, "
                    f"eps={cross_window.get('eps')}, "
                    f"winner_mean={cross_window.get('winner_mean')}, "
                    f"runner_mean={cross_window.get('runner_mean')}, "
                    f"selection_basis={ds.get('selection_basis')!r} | 判定={verdict}"
                )
                return None, True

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
                    # 【2026-11-07 学习贯通】fused 权重与 default 全等(margin=0.0 并列的
                    # 典型产物)时，注入只起 strategy_override 抢占作用、数值零增益，
                    # 会静默丢弃 regret/experience_replay 的学习改写 ⇒ 不注入。
                    if (
                        self._default_passthrough_enabled()
                        and self._cfg_weights_default_equivalent(fused.get("model_weights"))
                    ):
                        logger.info(
                            "[策略驱动][学习贯通] fused 策略权重与 default 全等"
                            "(margin=%s) → 不注入 strategy_override, 放行动态学习权重"
                            "(regret/experience_replay 经 _get_dynamic_weights 生效); "
                            "回退开关 PL5_DEFAULT_STRATEGY_PASSTHROUGH=0",
                            cross_window.get("margin"),
                        )
                        return None, True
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
                    }, True
                logger.warning("[策略驱动] 已开启融合但无有效融合配置，回退单一稳健选择")

            strategies = StrategyEvaluator().define_strategies()
            cfg = strategies.get(best_name)
            if not cfg:
                logger.warning(f"[策略驱动] 未知策略 {best_name!r}，忽略")
                return None, True
            # 【2026-11-07 学习贯通】单一策略分支同样放行 default 等价权重
            # （如 best_strategy=="default" 本身），语义：优化器未找到优于默认的策略
            # ⇒ 交还动态学习层，而非用默认权重抢占并丢弃学习改写。
            if (
                self._default_passthrough_enabled()
                and self._cfg_weights_default_equivalent(cfg.get("model_weights"))
            ):
                logger.info(
                    "[策略驱动][学习贯通] 选中策略 %r 权重与 default 全等 → 不注入, "
                    "放行动态学习权重; 回退开关 PL5_DEFAULT_STRATEGY_PASSTHROUGH=0",
                    best_name,
                )
                return None, True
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
            }, True
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[策略驱动] 解析选中策略失败: {e}")
            return None, False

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
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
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

            import numpy as np

            from src.core.fusion.window_winners_fusion import fuse_current_period

            fuse_current_period(
                predictor=predictor,
                per_window_winner=per_window_winner,
                current_features=np.asarray(test_features, dtype=np.float64),
                recent_original_data=recent_original_data,
                window_top8=window_top8,
                k=8,
            )
            logger.info("[融合·影子] 综合层已生成（影子落盘，未覆盖生产预测）")
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[融合·影子] 调用失败（不影响主链）: {e}")

    # ── 【2026-09-25 只读影子】生产注入门槛 B1 判据对照（为根治方案铺路）──
    # 根因：门槛判据用「跨窗口均值差 margin」判优势，但 winner 是按 (wins, mean)
    # 字典序选出的（本文件聚合/排序处）→ winner 靠 wins 胜出而 runner 均值更高时
    # margin<0，判据恒 False（09-24 实测 margin=-0.0127），近 19 有效周期通过率约
    # 42%，生产在「固定权重+voting」与「动态权重+weighted_average」间振荡。
    # 根治方案 B1（本次**不切生产**）：优势判据改为
    #     (winner.wins > runner.wins) or (wins 相等 and margin >= eps)
    # 本方法是**纯影子**：只读 deep_strategy_optimization.json，把「若采用 B1 本周期
    # 是否会通过门槛、会选中哪个策略」append 一行 JSON 到 logs/strategy_gate_shadow.jsonl，
    # 供后续 >=3 周期对照。
    # ⛔ 绝不触碰生产：不改 _resolve_selected_strategy_config() 返回值、不写
    # deep_strategy_optimization.json、不改 applied_strategy_weights。
    STRATEGY_GATE_SHADOW_FILENAME = "strategy_gate_shadow.jsonl"
    _STRATEGY_GATE_SHADOW_SEEN = set()
    _STRATEGY_GATE_SHADOW_LOCK = threading.Lock()

    def _run_strategy_gate_b1_shadow(self) -> None:
        """【只读影子】计算并落盘「若采用 B1 判据，本周期是否会通过生产注入门槛」。

        【2026-09-25 O-13 B1 切换生产】生产生成端 margin_robust 已切换 B1 判据，
        本影子保留三种判据对照：production_would_pass(现行=B1) / legacy_would_pass
        (旧判据 margin>=eps) / b1_would_pass(B1 独立复算)，供长期观测判据分歧频率。

        落盘 logs/strategy_gate_shadow.jsonl（append 一行 JSON）。纯影子：任何异常
        都只告警不抛出，且**不参与生产决策**（生产仍走 :_resolve_selected_strategy_config
        的现行判据）。
        """
        try:
            ds_path = LOGS_DIR / "deep_strategy_optimization.json"
            if not ds_path.exists():
                logger.info("[门槛影子·B1] 无深度策略优化结果，跳过")
                return
            ds = json.loads(ds_path.read_text(encoding="utf-8"))
            cwa = ds.get("cross_window_analysis", {}) or {}
            best_name = ds.get("best_strategy")
            robust = bool(ds.get("robust", False))
            margin_robust = bool(ds.get("margin_robust", False))
            n_windows = int(cwa.get("n_windows", 0) or 0)
            eps = self._to_float_or_none(cwa.get("eps"), default=0.0)
            margin = self._to_float_or_none(cwa.get("margin"))

            ranked = cwa.get("ranked") or []
            agg = cwa.get("aggregate") or {}
            winner_name = cwa.get("winner") or best_name
            runner_name = ranked[1][0] if len(ranked) > 1 else winner_name

            def _wins(name):
                row = agg.get(name) or {}
                return int(row.get("wins", 0) or 0)

            winner_wins = _wins(winner_name)
            runner_wins = _wins(runner_name)

            production_pass = bool(robust and margin_robust and n_windows >= 2)
            b1_advantage = bool(
                winner_wins > runner_wins
                or (winner_wins == runner_wins and margin is not None and margin >= eps)
            )
            b1_pass = bool(robust and n_windows >= 2 and b1_advantage)
            # 【2026-09-25 O-13 B1 切换生产·客户全权授权】生产已切换 B1 判据，
            # production_would_pass=现行(=B1)；legacy_would_pass 保留旧判据
            # (margin >= eps)结果，保证切换后对照链不断、可长期观测两判据分歧频率。
            legacy_pass = bool(
                robust and margin is not None and margin >= eps and n_windows >= 2
            )
            b1_selected = None
            if b1_pass:
                b1_selected = winner_name
                fused = ds.get("fused_strategy")
                fuse_on = (
                    os.environ.get("PL5_USE_FUSED_STRATEGY", "1").strip().lower()
                    in ("1", "true", "yes", "on")
                )
                if fuse_on and isinstance(fused, dict) and fused.get("model_weights"):
                    b1_selected = fused.get("name") or "fused_multiwindow"

            sig = self._deep_strategy_signature(ds_path)
            opt_time = ds.get("optimization_time")
            rec = {
                "ts": now_utc8().isoformat(),
                "date": now_utc8().strftime("%Y-%m-%d"),
                "source": "shadow_b1_readonly",
                "decision_source": "logs/deep_strategy_optimization.json",
                "optimization_time": opt_time,
                "file_signature": list(sig) if sig else None,
                "best_strategy": best_name,
                "winner": winner_name,
                "runner": runner_name,
                "winner_wins": winner_wins,
                "runner_wins": runner_wins,
                "robust": robust,
                "margin_robust": margin_robust,
                "margin": margin,
                "eps": eps,
                "n_windows": n_windows,
                "selection_basis": ds.get("selection_basis"),
                "production_would_pass": production_pass,
                "legacy_would_pass": legacy_pass,
                "b1_would_pass": b1_pass,
                "b1_advantage": b1_advantage,
                "b1_selected_strategy": b1_selected,
            }
            dedup_key = (str(opt_time), sig)
            with self._STRATEGY_GATE_SHADOW_LOCK:
                if dedup_key in self._STRATEGY_GATE_SHADOW_SEEN:
                    logger.info("[门槛影子·B1] 本周期已记录，跳过重复落盘")
                    return
                self._STRATEGY_GATE_SHADOW_SEEN.add(dedup_key)
                shadow_path = LOGS_DIR / self.STRATEGY_GATE_SHADOW_FILENAME
                with open(shadow_path, "a", encoding="utf-8") as fh:
                    fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
            logger.info(
                f"[门槛影子·B1] 已落盘(只读影子): 现行通过={production_pass}, "
                f"旧判据会通过={legacy_pass}, B1会通过={b1_pass}, margin={margin}, eps={eps}, "
                f"winner={winner_name}(wins={winner_wins}) vs "
                f"runner={runner_name}(wins={runner_wins})"
            )
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[门槛影子·B1] 影子计算失败(不影响生产决策): {e}")

    def task_incremental_train(self):
        """执行增量训练（08:00-10:00）"""
        logger.info("=" * 80)
        logger.info("【任务4.1】增量训练")
        logger.info("=" * 80)
        self.log_status("增量训练", "开始执行", 0)

        start_time = now_utc8()
        task_name = "incremental_training"

        if self.workflow_enabled and self.orchestrator:
            self.orchestrator.start_task(task_name)

        try:
            from src.core.data.collector import PL5DataCollector
            from src.core.features.engineer import FeatureEngineer
            from src.core.models.enhanced_predictor import EnhancedPL5Predictor

            self.log_status("增量训练", "加载数据", 10)
            collector = PL5DataCollector()
            # 下游任务：判据命中读盘，否则回退重拉（fail-safe）。
            df = collector.get_data_for_cycle()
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
            # 【2026-10-06 事故修复·训练侧净化(断根)】df 含 15 个 R8 契约外遗漏池
            # ride-along 列(观察用, 未经 RFE/FDR 门控)。上述推导按「全部非标签列」
            # 取列会把它们混进训练矩阵(v20261006_002113 实证: trained_feature_dim=186,
            # metadata.feature_count=186)，违反「新特征须过 FDR/样本外门控才启用」铁律。
            # 单一真源剔除后, 训练矩阵/超参/版本登记全链统一回契约 171。
            from src.core.features.engineer import purge_ridealong_from_contract

            feature_cols, _train_ridealong = purge_ridealong_from_contract(feature_cols)
            if _train_ridealong:
                logger.info(
                    "  [训练侧] 剔除 %d 个 R8 契约外遗漏池列(未经门控, 不进训练矩阵): 契约 %d 列",
                    len(_train_ridealong),
                    len(feature_cols),
                )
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
                    except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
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
            elapsed = (now_utc8() - start_time).total_seconds() / 3600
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
                "incremental_training", "SUCCESS", start_time, now_utc8()
            )
            return True
        except Exception as e:
            error_msg = f"增量训练失败: {e!s}"
            logger.exception(error_msg)
            self.log_status("增量训练", f"失败: {e!s}", 0)

            if self.workflow_enabled and self.orchestrator:
                self.orchestrator.fail_task(task_name, error_msg)

            self.history_manager.add_task_record(
                "incremental_training", "FAILED", start_time, now_utc8(), error_msg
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
                    from src.research.research_to_training_bridge import (
                        load_research_lock,
                    )

                    _lock = load_research_lock(run_logger=logger)
                    if _lock:
                        for _k, _v in _lock.items():
                            try:
                                mc.set(_k, _v)
                                logger.info(f"[平台总线] 科研锁覆盖 {_k} = {_v}")
                            except Exception as _se:  # 边界统一捕获异常并记录（含异常对象）
                                logger.warning(f"[平台总线] 锁键 {_k} 应用失败(忽略): {_se}")
                        logger.info(f"[平台总线] 已合并科研验证锁，共 {len(_lock)} 键")
                        try:
                            mc.save()
                            logger.info("[平台总线] 科研锁合并结果已持久化落盘(mc.save)")
                        except Exception as _sve:  # 边界统一捕获异常并记录（含异常对象）
                            logger.warning(f"[平台总线] mc.save 失败(非致命): {_sve}")
                    else:
                        logger.info(
                            "[平台总线] research_lock_enabled=True 但无已验证锁（诚实：无 edge 通过）"
                        )
            except Exception as _lke:  # 边界统一捕获异常并记录（含异常对象）
                logger.warning(f"[平台总线] 科研锁合并跳过(非致命): {_lke}")
            return mc
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            logger.error(f"[HPO] 超参数优化/应用失败，回退到默认配置: {e}")
            try:
                from src.core.config import get_model_config

                return get_model_config()
            except Exception as _hp_err:  # 边界统一捕获异常并记录（含异常对象）
                logger.warning("[hyperparams] 超参缓存读取失败，回退默认 ModelConfig: %r", _hp_err)  # 【Q-06】
                from src.core.config import ModelConfig

                return ModelConfig()

    def _phase2_ab_autoeval(self):
        """【P-6 生命周期】每周期 best-effort 触发 phase2 A/B 实验评估（非阻断）。

        修复背景：此前日循环只 register（~:4262）从不 evaluate，且实验无 TTL，
        导致实验自 2026-08-24 起永久卡 running。本钩子防御性 import
        scripts.phase2_ab_gate 并调用 evaluate()：
          - 实验超龄(TTL_DAYS=21)时由 evaluate 内部经 _write_exp_status 自动转 paused；
          - 达成晋级条件时仅输出建议(不自动 promote，晋级仍走人工确认路径)。
        整体 try/except 吞错只记日志，绝不抛进 11h 主日循环；不改变任何既有
        调度/参数逻辑，不加 mc.save()，不启用 research_lock。
        """
        try:
            from scripts.phase2_ab_gate import evaluate as _ab_evaluate

            _ev = _ab_evaluate() or {}
            logger.info(
                "[phase2_ab] 每周期自动评估: verdict=%s promote=%s reason=%s",
                _ev.get("verdict"),
                _ev.get("promote"),
                str(_ev.get("reason", ""))[:160],
            )
        except Exception as _ab_err:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning("[phase2_ab] 自动评估失败(非阻断, 已忽略): %s", _ab_err)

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
            from src.core.training.hyperparam_tuner import (
                run_hyperparameter_optimization,
            )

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
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            logger.error(f"[HPO] 额外超参优化任务失败: {e}")
            self.log_status("超参优化", f"失败: {str(e)[:120]}", 0)
            return False

    def task_train(self):
        """task_train（P0-3 拆分后的薄壳；实现见 src/app/tasks/training.py）。"""
        from src.app.tasks.training import run_train

        return run_train(self)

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
        # 【O-109 2026-10-26】编排器状态接线。此前本任务是主链唯一未接
        # orchestrator.start_task()/complete_task() 的任务：日志 `✓ self_evolve: SUCCESS`
        # 与 [OPERATION_SUCCESS] TASK_SCHEDULE 均成功，但
        # workflow_state.tasks['self_evolve'] 恒为全空 pending，导致
        # orchestrator.finalize_cycle() 把 pending 计入 not_completed
        # → workflow_status 被判 failed（10-26 实测：completed=25/26,
        # pending_or_failed=['self_evolve']），整周期结构性假红。
        # 纯记账接线：不触碰 run_self_evolution() 任何计算、不改返回值、
        # 不改「故障隔离、永不阻断日循环」语义（异常仍 return True）。
        task_name = "self_evolve"
        _t0 = now_utc8()
        _rep: dict = {}
        _inner_status = None
        _exc: Exception | None = None
        if self.workflow_enabled and self.orchestrator:
            self.orchestrator.start_task(task_name)
        try:
            from src.core.adaptive.integration import run_self_evolution

            result = run_self_evolution()
            rep = result.get("report", {})
            _rep = rep
            logger.info(
                f"[self_evolve] 完成: {result.get('status')} | "
                f"漂移={rep.get('drift_level')} 模式={rep.get('learning_mode')} "
                f"策略={rep.get('strategy')} 模块={rep.get('module_status')}"
            )
            # 【O-41 可观测性·2026-10-07】run_self_evolution() 内部标记 FAILED 时，
            # 本任务仍按设计 return True（绝不阻断日循环），但四段式汇总会记「失败 0」、
            # 外层 TASK_SCHEDULE 仍报 SUCCESS —— 失败若只留在 INFO 行里等于静默空转
            # （实证 2026-10-07 00:03:57 特征重建 ValueError → 自进化整轮空转，
            #  而汇总显示 20/20、失败 0）。故在此显式升级为 ERROR 并给出原因，
            # 纯留痕不改行为（返回值、任务状态、重试次数均不变）。
            _inner_status = result.get("status")
            if _inner_status == "FAILED":
                # 硬失败：自进化整轮未执行（如特征重建崩溃 → feature_cols=[]）
                logger.error(
                    f"[self_evolve][INNER-FAILED] 自进化内部标记 FAILED"
                    f"（本任务按设计不阻断日循环，仍需值班排查）: "
                    f"{result.get('warning') or '无 warning 字段'} | "
                    f"report={rep}"
                )
            elif _inner_status != "SUCCESS":
                # 降级成功：如 integration.py:141 的 SUCCESS_WITH_WARNING（异常已隔离），
                # 语义不是 FAILED，不得与上式混用同一标签（审查师 Cody 复核指出）。
                logger.warning(
                    f"[self_evolve][INNER-DEGRADED] 自进化内部标记 {_inner_status}"
                    f"（已降级执行，非硬失败）: "
                    f"{result.get('warning') or '无 warning 字段'}"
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
            except Exception as _kbe:  # 边界统一捕获异常并记录（含异常对象）
                logger.warning(f"[知识简报] 生成失败(非阻断): {_kbe}")
        except Exception as exc:
            _exc = exc
            logger.exception(f"[self_evolve] 异常已隔离: {exc}")

        # 【O-109】落终态：无异常 → completed（带产出摘要，避免 O-24
        # 「强制标记完成但无产出」的证据强度告警）；异常 → fail_task，与
        # process_monitor / continuous_review / signal_gate_sweep 等非阻断
        # 任务口径一致，不再留下无法归因的幽灵 pending。
        # ⚠️ 此处只写状态，不改变主链走向：本函数末尾仍恒 return True。
        if self.workflow_enabled and self.orchestrator:
            if _exc is None:
                self.orchestrator.complete_task(
                    task_name,
                    {
                        "status": _inner_status or "SUCCESS",
                        "drift_level": _rep.get("drift_level"),
                        "learning_mode": _rep.get("learning_mode"),
                        "strategy": _rep.get("strategy"),
                        "duration_sec": round((now_utc8() - _t0).total_seconds(), 1),
                    },
                )
            else:
                self.orchestrator.fail_task(task_name, f"自进化异常(非阻断): {_exc}")

        self.current_status["last_self_evolve"] = now_utc8().isoformat()
        self.save_current_status()
        self.log_status("自进化分析", "完成", 1)
        return True

    def task_send_report(self):
        """发送报告（P0-3 拆分后的薄壳；实现见 src/app/tasks/reporting.py）。"""
        from src.app.tasks.reporting import run_send_report

        return run_send_report(self)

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
        now_utc8()
        task_name = "research_sweep"

        try:
            # 触发生产基线/诊断逻辑注册(@register_logic 在 import 时执行)
            from src.research import production_logics  # noqa: F401  副作用 import: 注册逻辑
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
                    except Exception as _le:  # 边界统一捕获异常并记录（含异常对象）
                        logger.warning(f"  sweep 逻辑 {spec.name} 失败(非阻断): {_le}")

            # 知识图谱摄取(防御式, 复用报告末段同样的闭环边)
            try:
                from src.core.knowledge_graph import KnowledgeGraph

                _kg = KnowledgeGraph()
                _kg.ingest(verbose=False)
                _kg.close()
                logger.info("[科研图谱] 摄取同步完成")
            except Exception as _kge:  # 边界统一捕获异常并记录（含异常对象）
                logger.warning(f"[科研图谱] 摄取跳过(非致命): {_kge}")

            # [平台总线·复盘→科研] 消费复盘导出的候选假设，经科研四重门独立复核
            try:
                from src.platforms import artifact_bus as _bus
                from src.research.experiment_runner import ResearchRecord
                from src.research.hyperparam_validator import (
                    validate_hyperparam_proposal,
                )
                from src.research.research_ledger import append_record

                _rh = Path(_bus.PLATFORM_ARTIFACTS["review_hypotheses"]["path"])
                _hp_cfg = (self.config.get("platform_bus", {}) or {}).get(
                    "hyperparam_validation", {}
                ) or {}
                _hp_enabled = bool(_hp_cfg.get("enabled", True))
                _validated_count = 0
                if _rh.exists():
                    # 【O-127·2026-11-01】原实现 `json.loads(...).get("hypotheses", [])`
                    # 直接读顶层 —— 而 publish() 写的是信封
                    # {schema_version, published_at, producer, data:{hypotheses,...}}，
                    # 于是这里**永远**读到 []。后果：复盘→科研闭环自上线起从未跑过一次
                    # （实测 data.hypotheses=4 条含 2 条 lockable，顶层为 None；
                    #  research_ledger.jsonl 381 条里 review_hyperparam 复核 0 条），
                    # 而邮件正文一直宣称"由科研四重门复核"。
                    # 统一走总线 consume()（内部即 d.get("data", d)，同时兼容无信封的裸结构）。
                    _rh_payload = _bus.consume("review_hypotheses", default={}) or {}
                    if not isinstance(_rh_payload, dict):
                        _rh_payload = {}
                    _hyps = _rh_payload.get("hypotheses", []) or []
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
                                    else "BELOW_GATE (复盘未验证)"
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
            except Exception as _rhe:  # 边界统一捕获异常并记录（含异常对象）
                logger.warning(f"[平台总线] 复盘假设复核跳过(非致命): {_rhe}")

            # [平台总线·科研→训练] 把通过四重门的 edge 晋升为训练清单/锁（门控）
            try:
                from src.research.research_to_training_bridge import (
                    emit_training_manifests,
                )

                _bus_cfg = self.config.get("platform_bus", {}) or {}
                _emit = emit_training_manifests(
                    enabled=bool(_bus_cfg.get("research_lock_enabled", False)), run_logger=logger
                )
                logger.info(f"[平台总线] 科研→训练: {_emit.get('note')}")
            except Exception as _rte:  # 边界统一捕获异常并记录（含异常对象）
                logger.warning(f"[平台总线] 科研→训练晋升跳过(非致命): {_rte}")

            sm = summary()
            logger.info(
                f"✓ 科研扫描完成: 本轮 {total} 条, 台账累计 {sm['total']} 假设, "
                f"其中 {sm['edges_detected']} 通过四重门"
            )
            self.log_status("科研扫描", "完成", 100)
            if self.workflow_enabled and self.orchestrator:
                try:
                    self.orchestrator.complete_task(task_name, {"total": total, "ledger": sm})
                except Exception as _ct_e:  # 边界统一捕获异常并记录（含异常对象）
                    logger.debug(f"[SWALLOW] workflow complete_task({task_name}) 失败(不影响主链): {_ct_e}")
            return True
        except Exception as e:
            logger.exception(f"科研扫描异常(非阻断): {e}")
            self.log_status("科研扫描", "异常(非阻断)", 100)
            if self.workflow_enabled and self.orchestrator:
                self.orchestrator.fail_task(task_name, f"科研扫描异常(非阻断): {e}")
            return False

    def task_signal_gate_sweep(self):
        """【逐期信号门控·选择性预测】条件化 FDR 检验：信号子集上 top-N 命中率是否显著 > 基线。

        - config-gated(signal_gate.enabled, 默认 false) + 非阻断: 任何异常仅告警, 不影响后续 send_report。
        - 复现用户 2026-08-14 范式: 仅对「有信号的那几期」高置信输出, 这才是模型智能学习的正确场景。
        - 全统计判定过 FDR-BH + 置换零分布门（**准入闸门**）：未达准入门即不提权,
          绝不注入伪信号；"未通过" 只表示不据此提权/不纳入可信集，非定性否决。
        - 输出: logs/signal_gate_ledger.jsonl + models/signal_gate_state.json (供 auto_apply 读取验证阈值)。
        """
        logger.info("=" * 80)
        logger.info("【任务16】逐期信号门控扫描 (signal_gate_sweep)")
        logger.info("=" * 80)
        self.log_status("信号门控扫描", "开始执行", 0)
        now_utc8()
        task_name = "signal_gate_sweep"

        try:
            from src.core.adaptive.signal_gate import run_signal_gate_sweep

            cfg = self.config.get("signal_gate", {}) or {}
            result = run_signal_gate_sweep(cfg)

            bc = result.get("best_cell") or {}
            perm = result.get("perm") or {}

            def _fmt_num(v, spec: str = ".4f") -> str:
                """None/非数值安全的数字格式化（同 5498 处 `_fmt` 的既有范式）。

                FIX 2026-10-24 (本轮 signal_gate_sweep FAILED 根因)：
                `gate_mode="max"` 成为默认后，`:func:`_evaluate_max_stat`` 刻意把
                ``perm.p_perm`` 置为 ``None``（legacy 标签置换门不参与判定）；
                而此处仍把小数位格式符直接套在 ``result['perm']['p_perm']`` 上
                ⇒ ``None.__format__`` 抛 TypeError ⇒ 逃逸到外层 except
                ⇒ 任务被打成 FAILED。
                排版失败绝不该改变任务状态，故一律走安全格式化。
                """
                try:
                    if v is None:
                        return "n/a"
                    return format(float(v), spec)
                except (TypeError, ValueError):
                    return "n/a"

            logger.info(
                f"✓ 信号门控扫描完成: verdict={result['verdict']} "
                f"fdr_edge={result['fdr_edge']} perm_passed={perm.get('perm_passed')} "
                f"gate_mode={result.get('gate_mode')} p_max={_fmt_num(result.get('p_max'))} "
                f"n_periods={result.get('n_periods')} n_cells={result.get('n_cells')}"
            )
            if bc:
                logger.info(
                    f"  最优格: pos={bc.get('position')} tau={bc.get('threshold')} "
                    f"n={bc.get('n')} k={bc.get('k')} rate={_fmt_num(bc.get('rate'))} "
                    f"基线={bc.get('baseline')} p_perm={_fmt_num(perm.get('p_perm'))}"
                )
                logger.info(
                    f"  覆盖度={_fmt_num(result.get('coverage'), '.3f')} "
                    f"标记子集命中率={result.get('flagged_hit_rate')} "
                    f"max_stat={_fmt_num(result.get('max_stat'))} "
                    f"null_q95={_fmt_num(result.get('null_q95'))} "
                    f"MDE={_fmt_num(result.get('mde_pp'), '.2f')}pp"
                )

            # 【检测架构 v1 · 2026-10-23】统一检测 sweep（只读）。
            # 背景：此前每个统计量各写一个 json、各自看 p<0.05，缺三重结构：
            #   ① 无多重比较 → 10 个检验期望假阳性 0.5 个/轮；
            #   ② 无预注册 → 看到显著再回头编假设；
            #   ③ 无 MDE → 把"检不出"读成"没有"。
            # 本块由 src/core/detection/framework.py 统一：BH(仅预注册家族) + MDE + 状态机。
            # 硬边界：只写 logs/（report/ledger/state），绝不 apply、不改权重/阈值/预测。
            # 开关：PL5_DETECTION=0 可关；单路失败降级为 INSUFFICIENT，不影响主任务。
            if os.environ.get("PL5_DETECTION", "1").strip() != "0":
                try:
                    from src.core.detection.framework import run_sweep as _run_detection

                    _rep = _run_detection()
                    for _d in _rep.get("detectors", []):
                        _p = _d.get("p_value")
                        _q = _d.get("q_bh")
                        _m = _d.get("mde_pp")
                        logger.info(
                            f"  [检测] {_d.get('spec_id'):<24} n={_d.get('n'):<6} "
                            f"p={('%.4f' % _p) if _p is not None else '-':<7} "
                            f"q={('%.4f' % _q) if _q is not None else '-':<7} "
                            f"MDE={('%.2fpp' % _m) if _m else '-':<8} {_d.get('verdict')}"
                        )
                except Exception as _det_e:  # 只读层失败不得影响主任务（非静默：必留日志）
                    logger.warning(f"[检测架构] sweep 失败(只读, 不影响主任务): {_det_e}")

            self.log_status("信号门控扫描", "完成", 100)
            if self.workflow_enabled and self.orchestrator:
                try:
                    self.orchestrator.complete_task(task_name, result)
                except Exception as _ct_e:  # 边界统一捕获异常并记录（含异常对象）
                    logger.debug(f"[SWALLOW] workflow complete_task({task_name}) 失败(不影响主链): {_ct_e}")
            return True
        except Exception as e:
            logger.exception(f"信号门控扫描异常(非阻断): {e}")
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
                try:
                    self.orchestrator.complete_task(task_name, result)
                except Exception as _ct_e:  # 边界统一捕获异常并记录（含异常对象）
                    logger.debug(f"[SWALLOW] workflow complete_task({task_name}) 失败(不影响主链): {_ct_e}")
            return True
        except Exception as e:
            logger.exception(f"分布漂移扫描异常(非阻断): {e}")
            self.log_status("分布漂移扫描", "异常(非阻断)", 100)
            if self.workflow_enabled and self.orchestrator:
                self.orchestrator.fail_task(task_name, f"分布漂移扫描异常(非阻断): {e}")
            return False

    def task_process_monitor(self):
        """【LBSC M0-A·过程监控证据产出】每周期调用 run_process_monitor 产出治理门证据。

        - config-gated(process_monitor.enabled, 默认 false) + 非阻断: 计算异常仅告警
          + 告警台账留痕, 不影响主链后续任务。
        - 锚位: data_fetch 之后(insert 块位于 _build_task_map 尾部 continuous_review 块之后)。
        - cfg 节: process_monitor(n_mc.spc/kl/scan 蒙特卡洛档位)。
        - 产出: results/process_monitor_YYYYMMDD.json + 同名 .md(与 CLI
          scripts/process_monitor_report.py 同名同目录, result["writer"]="pipeline" 区分双写)。
        - ⚠️ process_status=watch/anomaly 是**正常观测结论**(判定规则先于数据固定),
          本 handler 仍 return True, 仅供人工判读 —— 绝不复用 CLI 的退出码语义;
          仅计算/写盘异常才 return False。
        """
        logger.info("=" * 80)
        logger.info("【任务18】过程监控证据产出 (process_monitor)")
        logger.info("=" * 80)
        self.log_status("过程监控", "开始执行", 0)
        task_name = "process_monitor"

        try:
            # 防御性再判 enabled(insert 块已 gate): 未启用则零落盘直接跳过
            cfg = self.config.get("process_monitor", {}) or {}
            if cfg.get("enabled", False) is not True:
                logger.info("[过程监控] process_monitor.enabled=false, handler 防御性跳过(不落盘)")
                self.log_status("过程监控", "跳过(未启用)", 100)
                return True

            from src.core.monitoring.process_monitor import load_history, run_process_monitor

            n_mc = cfg.get("n_mc", {}) or {}
            history_path = self.base_dir / "data" / "raw" / "pl5_history.txt"
            history = load_history(str(history_path))
            result = run_process_monitor(
                history,
                n_mc_spc=int(n_mc.get("spc", 150)),
                n_mc_kl=int(n_mc.get("kl", 150)),
                n_mc_scan=int(n_mc.get("scan", 300)),
            )
            result["writer"] = "pipeline"  # 区分 CLI 双写(scripts/process_monitor_report.py)
            if history:
                try:
                    result["history_last_period"] = int(history[-1]["period"])
                except Exception as _hp_e:  # 边界统一捕获异常并记录（含异常对象）
                    logger.debug(f"[SWALLOW] history_last_period 提取失败(字段省略): {_hp_e}")

            # 与 CLI 同名同目录落盘(json + 简版 md)
            date_tag = datetime.now().strftime("%Y%m%d")
            RESULTS_DIR.mkdir(parents=True, exist_ok=True)
            json_path = RESULTS_DIR / ("process_monitor_%s.json" % date_tag)
            from src.core.utils.atomic_io import atomic_write_json

            atomic_write_json(json_path, result, indent=2)
            pr = result.get("period_range") or [None, None]
            md_lines = [
                "# PL5 过程监控报告（%s, pipeline）" % date_tag,
                "",
                "- process_status: %s" % result.get("process_status"),
                "- overall_conclusion: %s" % result.get("overall_conclusion"),
                "- period_range: %s~%s（共 %s 期）" % (pr[0], pr[1], result.get("n_records")),
                "",
            ]
            md_path = RESULTS_DIR / ("process_monitor_%s.md" % date_tag)
            md_path.write_text("\n".join(md_lines), encoding="utf-8")

            # watch/anomaly = 正常观测结论, 非任务失败: 留痕供人工判读, 仍 return True
            _status = result.get("process_status")
            if _status in ("watch", "anomaly"):
                logger.info(
                    "[过程监控] 观测结论 process_status=%s(watch/anomaly 为正常观测结论, "
                    "非任务失败, 详见 %s)",
                    _status,
                    json_path.name,
                )
            logger.info(
                "✓ 过程监控证据产出完成: process_status=%s n_records=%s -> %s",
                _status,
                result.get("n_records"),
                json_path.name,
            )

            self.log_status("过程监控", "完成", 100)
            if self.workflow_enabled and self.orchestrator:
                try:
                    self.orchestrator.complete_task(
                        task_name,
                        {
                            "keys": sorted(result.keys()),
                            "process_status": _status,
                            "n_records": result.get("n_records"),
                            "output": json_path.name,
                        },
                    )
                except Exception as _ct_e:  # 边界统一捕获异常并记录（含异常对象）
                    logger.debug(f"[SWALLOW] workflow complete_task({task_name}) 失败(不影响主链): {_ct_e}")
            return True
        except Exception as e:
            logger.exception(f"过程监控异常(非阻断): {e}")
            self.log_status("过程监控", "异常(非阻断)", 100)
            # 【告警升级】追加失败台账(Rex 运维要求); 写失败再兜底 logger.error, 绝不二次抛
            try:
                alert_path = LOGS_DIR / "process_monitor_alerts.jsonl"
                alert_path.parent.mkdir(parents=True, exist_ok=True)
                with open(alert_path, "a", encoding="utf-8") as fh:
                    fh.write(
                        json.dumps(
                            {
                                "ts": now_utc8().isoformat(),
                                "cycle": getattr(self, "current_cycle", None),
                                "error": str(e)[:300],
                            },
                            ensure_ascii=False,
                        )
                        + "\n"
                    )
            except Exception as _al_e:  # 边界统一捕获异常并记录（含异常对象）
                logger.error(f"[过程监控] 告警台账写失败(已留痕, 不再抛出): {_al_e}")
            if self.workflow_enabled and self.orchestrator:
                self.orchestrator.fail_task(task_name, f"过程监控异常(非阻断): {e}")
            return False

    def task_lateral_supply_sweep(self):
        """【LBSC M2 前置·侧边界供给裁决(影子)】消费感知产物, 调 SupplyController 影子裁决。

        - config-gated(lateral_supply.enabled, 默认 false) + 非阻断: 任何异常仅告警,
          不影响后续 send_report; M1 生效模式恒 shadow, 零落地(不写模型/权重)。
        - 锚位: send_report 之前、signal_gate_sweep 之后(吃到本周期最新 verdict)。
        - 感知: models/drift_history.json 最后一条 level + models/signal_gate_state.json
          的 verdict; 产物陈旧(>3 天)或缺失/损坏 -> warning + 缺省(stable/"")继续,
          由 controller 自行留痕, handler 不吞掉不调。
        - 关键日志: enabled 却账本未落盘(supply/quota_ledger_written=False)必须
          logger.error —— 账本写失败不可静默。
        """
        logger.info("=" * 80)
        logger.info("【任务19】侧边界供给裁决·影子 (lateral_supply_sweep)")
        logger.info("=" * 80)
        self.log_status("侧边界供给裁决", "开始执行", 0)
        task_name = "lateral_supply"

        try:
            from src.core.self_learn_guidance.supply_controller import SupplyController

            # —— 感知 1: drift_level ← models/drift_history.json 最后一条 ——
            drift_level = "stable"
            try:
                dh_path = MODELS_DIR / "drift_history.json"
                if dh_path.exists():
                    dh = json.loads(dh_path.read_text(encoding="utf-8"))
                    if isinstance(dh, list) and dh:
                        _last = dh[-1] or {}
                        drift_level = str(_last.get("level") or "stable")
                        # 陈旧度告警(复用 signal_gate_state 范式): >3 天 warning, 仍继续留痕
                        _ts = str(_last.get("timestamp") or "")[:19]
                        try:
                            _age_days = (
                                now_utc8() - parse_iso_aware(_ts)
                            ).total_seconds() / 86400.0
                            if _age_days > 3:
                                logger.warning(
                                    f"[LBSC] drift_history.json 已陈旧 "
                                    f"({_age_days:.1f} 天, timestamp={_ts})；"
                                    f"lateral_supply 将基于陈旧漂移等级裁决"
                                )
                        except Exception as _ts_e:  # 边界统一捕获异常并记录（含异常对象）
                            logger.debug(f"[SWALLOW] drift_history 时间解析失败(已忽略): {_ts_e}")
                    else:
                        logger.warning(
                            "[LBSC] drift_history.json 为空/非列表, 以缺省 drift_level='stable' 继续"
                            "(由 controller 留痕)"
                        )
                else:
                    logger.warning(
                        "[LBSC] 无 models/drift_history.json, 以缺省 drift_level='stable' 继续"
                        "(由 controller 留痕)"
                    )
            except Exception as _dh_e:  # 边界统一捕获异常并记录（含异常对象）
                logger.warning(
                    f"[LBSC] 读取 drift_history.json 失败, 以缺省 drift_level='stable' 继续: {_dh_e}"
                )

            # —— 感知 2: gate_verdict ← models/signal_gate_state.json ——
            gate_verdict = ""
            try:
                sg_path = MODELS_DIR / "signal_gate_state.json"
                if sg_path.exists():
                    sg = json.loads(sg_path.read_text(encoding="utf-8"))
                    gate_verdict = str(sg.get("verdict") or "")
                    _ts = str(sg.get("updated_at") or "")[:19]
                    try:
                        _age_days = (
                            now_utc8() - parse_iso_aware(_ts)
                        ).total_seconds() / 86400.0
                        if _age_days > 3:
                            logger.warning(
                                f"[LBSC] signal_gate 证据陈旧({_age_days:.1f} 天, "
                                f"updated_at={_ts}; 可能 signal_gate.enabled=false), "
                                f"lateral_supply 将基于陈旧 verdict 裁决"
                            )
                    except Exception as _ts_e:  # 边界统一捕获异常并记录（含异常对象）
                        logger.debug(f"[SWALLOW] signal_gate_state 时间解析失败(已忽略): {_ts_e}")
                else:
                    logger.warning(
                        "[LBSC] 无 models/signal_gate_state.json, 以缺省 gate_verdict='' 继续"
                        "(由 controller 留痕)"
                    )
            except Exception as _sg_e:  # 边界统一捕获异常并记录（含异常对象）
                logger.warning(
                    f"[LBSC] 读取 signal_gate_state.json 失败, 以缺省 gate_verdict='' 继续: {_sg_e}"
                )

            summary = SupplyController().evaluate_cycle(
                {
                    "cycle": getattr(self, "current_cycle", None),
                    "trace_id": "v8-lateral-supply",
                    "gate_verdict": gate_verdict,
                    "drift_level": drift_level,
                    "evidence_ref": "models/drift_history.json+models/signal_gate_state.json",
                }
            )
            _n_contracts = len(summary.get("contracts") or [])
            logger.info(
                f"✓ 侧边界供给裁决完成(影子): ran={summary.get('ran')} "
                f"contracts={_n_contracts} reason_codes={summary.get('reason_codes')} "
                f"supply_ledger_written={summary.get('supply_ledger_written')} "
                f"quota_ledger_written={summary.get('quota_ledger_written')}"
            )
            # 【关键日志】enabled(ran=True) 却账本未落盘 -> 账本写失败不可静默
            if summary.get("ran") and not (
                summary.get("supply_ledger_written") and summary.get("quota_ledger_written")
            ):
                logger.error(
                    "[LBSC] lateral_supply.enabled 却供给/配额账本未落盘(账本写失败不可静默): "
                    "reason_codes=%s",
                    summary.get("reason_codes"),
                )

            self.log_status("侧边界供给裁决", "完成", 100)
            if self.workflow_enabled and self.orchestrator:
                try:
                    self.orchestrator.complete_task(
                        task_name,
                        {
                            "ran": summary.get("ran"),
                            "n_contracts": _n_contracts,
                            "reason_codes": summary.get("reason_codes"),
                            "drift_level": summary.get("drift_level"),
                            "gate_verdict": summary.get("gate_verdict"),
                            "supply_ledger_written": summary.get("supply_ledger_written"),
                            "quota_ledger_written": summary.get("quota_ledger_written"),
                        },
                    )
                except Exception as _ct_e:  # 边界统一捕获异常并记录（含异常对象）
                    logger.debug(f"[SWALLOW] workflow complete_task({task_name}) 失败(不影响主链): {_ct_e}")
            return True
        except Exception as e:
            logger.exception(f"侧边界供给裁决异常(非阻断): {e}")
            self.log_status("侧边界供给裁决", "异常(非阻断)", 100)
            if self.workflow_enabled and self.orchestrator:
                self.orchestrator.fail_task(task_name, f"侧边界供给裁决异常(非阻断): {e}")
            return False

    def task_learning_artifact_sweep(self):
        """【学习产物观测·2026-10-20 客户拍板】把学习产物演进接入可观测中心。

        采集三类（Q1 全做）：A 类学习产物（展开关键字段）/ B 类会话状态（只记 sha+size+mtime）
        / 模型层（pkl 体积+mtime、model_version_log）。
        产出（Q2 A+B）：logs/oc_learning_artifacts.json（审计追溯 + 变化→效果配对，仅供归因）
        + logs/oc_learning_artifacts_history.jsonl（逐期快照，漂移与配对基线）。
        收敛指标（Q3）：单期位移上限 / 漂移速率上限 / Brier 滚动 sd / Σp² 不得单调上升。

        硬边界：
        - 只读产物、只写 logs/；**不碰** models/*.json、pkl、strategy_config。
        - 只判「稳定 / 漂移 / 结构性变化」，**绝不判「变好/变坏」**（命中率恒等 0.80，
          校准方向 <100 期不可判）。
        - 写回通道由 `oc_learning_writeback` 控制（2026-11-07 客户令启用：提案每期入台账，
          写回须双门证据 + 四重门；生产产物变更仍须显式确认步骤）。
        - 非阻断：任何异常仅告警，不影响本周期已完成的交付。
        """
        logger.info("=" * 80)
        logger.info("【任务22】学习产物观测·OC (learning_artifact_sweep)")
        logger.info("=" * 80)
        self.log_status("学习产物观测", "开始执行", 0)
        task_name = "learning_artifact_sweep"

        try:
            import subprocess

            _root = Path(__file__).resolve().parent.parent.parent
            _script = _root / "scripts" / "learning_artifact_observatory.py"

            # 【P0-2 · T04】学习产物消费台账：逐产物列出读取点并在 src/ 内实搜复验。
            # 存在意义：本仓已多次出现「算出来 + 写盘 + 日志说已应用，但从未进入数值」的
            # 静默丢弃（regret/regime/ERP 被 strategy_override 遮蔽；feature_policy 零读者）。
            # 位置刻意放在脚本存在性判定**之前** —— 观测脚本缺失时台账仍应产出。
            # 只读 src/ 与 logs/，只写 logs/learning_artifact_registry.json，非阻断。
            try:
                from src.core.fusion.artifact_registry import build_registry as _build_reg

                _reg = _build_reg(_root)
                _sum = _reg.get("summary") or {}
                logger.info(
                    f"[learning_artifact_sweep] 产物台账: n={_sum.get('n')} "
                    f"consumed={_sum.get('consumed')} blocked={_sum.get('blocked')} "
                    f"shadow={_sum.get('shadow')} orphan_or_absent={_sum.get('orphan_or_absent')}"
                )
                if _sum.get("declared_mismatch"):
                    logger.warning(
                        f"[learning_artifact_sweep] 台账声明与实测读取点不一致: "
                        f"{_sum['declared_mismatch']}"
                    )
                from src.core.utils.atomic_io import atomic_write_json as _awj

                _out = _root / "logs" / "learning_artifact_registry.json"
                _awj(_out, _reg)
                logger.info(f"[learning_artifact_sweep] 产物台账已落盘: {_out}")
            except Exception as _re:  # 非阻断：台账失败不影响主链交付
                logger.warning(f"[learning_artifact_sweep] 产物台账失败(非阻断): {_re!r}")

            if not _script.exists():
                logger.warning(f"[learning_artifact_sweep] 脚本缺失, 跳过: {_script}")
                self.log_status("学习产物观测", "完成(脚本缺失跳过)", 100)
                return True

            # 子进程编码：Windows 默认 cp936，父进程若按 utf-8 解码会得到乱码
            # （2026-10-20 首跑实测：[LAO] �ɼ� A=5 ...）。强制子进程 stdout 走 utf-8。
            _env = dict(os.environ)
            _env["PYTHONIOENCODING"] = "utf-8"
            _env["PYTHONUTF8"] = "1"

            proc = subprocess.run(
                [sys.executable, str(_script)],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=300,
                cwd=str(_root),
                env=_env,
                check=False,
            )
            _rc = proc.returncode
            _tail = [ln for ln in (proc.stdout or "").strip().splitlines() if ln.strip()][-6:]
            if _rc == 0:
                for _ln in _tail:
                    logger.info(f"[learning_artifact_sweep] {_ln}")
            else:
                # 非阻断：观测失败不得影响交付，但必须可感知（不静默）
                logger.warning(
                    f"[learning_artifact_sweep] exit={_rc} (非阻断) "
                    f"stderr={(proc.stderr or '')[-300:]}"
                )

            # 【2026-11-08 客户令「全部做完善」A2】SSL 离线表征训练接线。
            # 目的：迁移层 v1 已建（artifact_export/migration/影子脚本），但
            # ssl_representation.json 从不生成（路通无车）⇒ 影子对照通道恒空转，
            # M1-M6 门也无新报告输入。本步每期跑一次默认路径 A（离线、只产
            # 表征+评估报告，产物落 .tmp/ 白名单，绝不碰生产 pkl/预测）。
            # 纪律：NOT_ADMITTED 也是 rc=0（不许用退出码伪装有提升）；失败/超时
            # 非阻断仅告警；耗时打点；不改 objective.py 评估逻辑与终态判定。
            _ssl_rc = None
            try:
                import time as _t_ssl

                _ssl_t0 = _t_ssl.monotonic()
                _ssl_script = _root / "scripts" / "run_ssl_pretrain_offline.py"
                if _ssl_script.exists():
                    _ssl_proc = subprocess.run(
                        [sys.executable, str(_ssl_script)],
                        capture_output=True,
                        text=True,
                        encoding="utf-8",
                        errors="replace",
                        timeout=600,
                        cwd=str(_root),
                        env=_env,
                        check=False,
                    )
                    _ssl_rc = _ssl_proc.returncode
                    _ssl_note = (
                        (_ssl_proc.stdout or "").strip().splitlines()[-1]
                        if (_ssl_proc.stdout or "").strip()
                        else ""
                    )
                    if _ssl_rc == 0:
                        logger.info(
                            "[learning_artifact_sweep] SSL 离线表征训练完成 (%.1fs) %s",
                            _t_ssl.monotonic() - _ssl_t0,
                            _ssl_note[-160:],
                        )
                    else:
                        logger.warning(
                            "[learning_artifact_sweep] SSL 离线表征训练 exit=%s (非阻断, "
                            "%.1fs) stderr=%s",
                            _ssl_rc,
                            _t_ssl.monotonic() - _ssl_t0,
                            (_ssl_proc.stderr or "")[-300:],
                        )
                else:
                    logger.warning(
                        f"[learning_artifact_sweep] SSL 脚本缺失, 跳过: {_ssl_script}"
                    )
            except subprocess.TimeoutExpired:
                _ssl_rc = "timeout"
                logger.warning("[learning_artifact_sweep] SSL 离线表征训练超时(非阻断, >600s)")
            except Exception as _ssl_e:  # 非阻断：SSL 影子供给失败不影响主链
                logger.warning(f"[learning_artifact_sweep] SSL 离线表征训练失败(非阻断): {_ssl_e!r}")

            if self.workflow_enabled and self.orchestrator:
                try:
                    self.orchestrator.complete_task(
                        task_name, {"exit_code": _rc, "tail": _tail, "ssl_exit_code": _ssl_rc}
                    )
                except Exception as _ct_e:  # 边界统一捕获异常并记录（含异常对象）
                    logger.debug(f"[SWALLOW] workflow complete_task({task_name}) 失败: {_ct_e}")
            self.log_status("学习产物观测", "完成", 100)
            return True

        except Exception as _e:  # 非阻断：观测异常绝不影响主链交付
            logger.warning(f"[learning_artifact_sweep] 异常(非阻断): {_e}")
            self.log_status("学习产物观测", "异常(非阻断)", 100)
            if self.workflow_enabled and self.orchestrator:
                try:
                    self.orchestrator.complete_task(task_name, {"error": str(_e)})
                except Exception as _ct_e:  # 边界统一捕获异常并记录（含异常对象）
                    logger.debug(f"[SWALLOW] complete_task({task_name}) 失败: {_ct_e}")
            return True

    def task_learning_contract(self):
        """【审计 H3/H6】统一学习契约唯一评估点。

        位置：主链末尾（send_report / learning_artifact_sweep 之后）。
        证据：signal_gate（同周期）、horizon_drift（同周期）、structural_break、
        evaluation_feedback、self_evolution_log、OC decisions。
        规则：
          - 每周期只写一条 super_learning 记录（SuperLearningCoordinator 幂等）；
          - EvidenceGuard 校验 period/age，任一必需证据陈旧 → context_fresh=False，
            action 强制 collect_more_data；
          - 训练侧（task_train）只消费上一周期契约，不再重复评估。
        """
        logger.info("=" * 80)
        logger.info("【任务23】统一学习契约 (learning_contract)")
        logger.info("=" * 80)
        self.log_status("学习契约", "开始执行", 0)
        task_name = "learning_contract"

        try:
            from src.core.adaptive.super_learning import SuperLearningCoordinator
            from src.core.config import get_model_config
            from src.core.evidence_guard import EvidenceGuard

            # 当前数据末期为“本周期证据周期”；预测目标期为 +1。
            latest_period = None
            try:
                _dv = json.loads((MODELS_DIR / "data_version.json").read_text(encoding="utf-8"))
                latest_period = str(_dv.get("latest_period") or "") or None
            except Exception as _dv_e:  # 边界统一捕获异常并记录（含异常对象）
                logger.warning(f"[学习契约] data_version 读取失败(证据周期未知): {_dv_e}")

            guard = EvidenceGuard(expected_period=latest_period)
            checks = guard.check_many(
                [
                    {
                        "source": "signal_gate_state",
                        "path": MODELS_DIR / "signal_gate_state.json",
                        "max_lag_hours": 26,
                        "expected_period": latest_period,
                    },
                    {
                        "source": "horizon_drift_state",
                        "path": MODELS_DIR / "horizon_drift_state.json",
                        "max_lag_hours": 26,
                        "expected_period": latest_period,
                    },
                    {
                        "source": "structural_break_state",
                        "path": MODELS_DIR / "structural_break_state.json",
                        "max_lag_hours": 26,
                    },
                    # 以下 5 源结构上不带 period 字段（self_evolution_log 还是 list）：
                    # 沿用构造器 expected_period 会恒判 period_missing（恒假谓词、零信息量），
                    # 故显式声明 None —— 只做 26h 时效校验（O-114）。
                    {
                        "source": "evaluation_feedback",
                        "path": MODELS_DIR / "evaluation_feedback.json",
                        "max_lag_hours": 26,
                        "expected_period": None,
                    },
                    {
                        "source": "self_evolution_log",
                        "path": MODELS_DIR / "self_evolution_log.json",
                        "max_lag_hours": 26,
                        "expected_period": None,
                    },
                    {
                        "source": "oc_decisions",
                        "path": MODELS_DIR / "observability_center_decisions.json",
                        "max_lag_hours": 26,
                        "expected_period": None,
                    },
                    {
                        "source": "adaptive_lr_state",
                        "path": MODELS_DIR / "adaptive_lr_state.json",
                        "max_lag_hours": 26,
                        "expected_period": None,
                    },
                    {
                        "source": "strategy_combo_weights",
                        "path": MODELS_DIR / "strategy_combo_weights.json",
                        "max_lag_hours": 26,
                        "expected_period": None,
                    },
                ]
            )
            by_source = {c.source: c for c in checks}
            # 必需证据 fail-closed；OC / adaptive_lr / strategy_combo 为可选回退输入。
            _required_sources = {
                "signal_gate_state",
                "horizon_drift_state",
                "structural_break_state",
                "evaluation_feedback",
                "self_evolution_log",
            }
            _required_checks = [c for c in checks if c.source in _required_sources]
            context_fresh = all(c.fresh for c in _required_checks)
            if not context_fresh:
                logger.warning(
                    "[学习契约] 必需证据不新鲜/周期不匹配: %s → 本周期 action 降级 collect_more_data",
                    [c.source for c in _required_checks if not c.fresh],
                )
            _optional_stale = [
                c.source for c in checks if c.source not in _required_sources and not c.fresh
            ]
            if _optional_stale:
                logger.warning(
                    "[学习契约] 可选证据不可用(不影响契约): %s", _optional_stale
                )

            def _read(source: str) -> dict:
                """仅当证据新鲜时读取；否则返回空 dict（fail-closed 到无证据）。"""
                check = by_source[source]
                if not check.fresh:
                    return {}
                try:
                    _p = Path(check.path)
                    if not _p.is_absolute():
                        _p = self.base_dir / _p
                    raw = json.loads(_p.read_text(encoding="utf-8"))
                    return raw if isinstance(raw, dict) else {}
                except Exception as _rd_e:  # 边界统一捕获异常并记录（含异常对象）
                    logger.warning(f"[学习契约] 读取 {source} 失败(回退空): {_rd_e}")
                    return {}

            signal_state = _read("signal_gate_state")
            _sb = _read("structural_break_state")
            drift_report = {}
            if _sb:
                _n_sig = int(_sb.get("n_primary_significant", 0) or 0)
                _brk = bool(_sb.get("breakout_detected", False))
                drift_report = {
                    "level": (
                        "severe"
                        if (_n_sig >= 3 or (_brk and _sb.get("structure_level_consensus")))
                        else ("moderate" if _brk else "stable")
                    ),
                    "breakout_detected": _brk,
                    "n_primary_significant": _n_sig,
                    "source": "structural_break_state.json",
                }

            _fb = _read("evaluation_feedback")
            strategy_report = {}
            if _fb:
                _weights = _fb.get("model_weights") or {}
                strategy_report = {
                    "strategy": _fb.get("best_strategy_name", ""),
                    "weights": _weights,
                    "top8_accuracy": _fb.get("top8_accuracy"),
                }

            if not strategy_report:
                # 【审计 H4】可选回退：strategy_adaptor 的组合权重至少进入契约的
                # concentration 风险门，不再“只写不读”。
                _sc = _read("strategy_combo_weights")
                _sw = _sc.get("weights") if isinstance(_sc, dict) else None
                if isinstance(_sw, dict) and _sw:
                    strategy_report = {
                        "strategy": "strategy_adaptor",
                        "weights": _sw,
                        "source": "strategy_combo_weights",
                    }
                    logger.info("[学习契约] strategy_report 使用 strategy_combo_weights 回退")

            lr_recommendation = {}
            try:
                _se = json.loads((MODELS_DIR / "self_evolution_log.json").read_text(encoding="utf-8"))
                if isinstance(_se, list) and _se and by_source["self_evolution_log"].fresh:
                    lr_recommendation = _se[-1].get("lr_recommendation") or {}
            except Exception as _lr_e:  # 边界统一捕获异常并记录（含异常对象）
                logger.warning(f"[学习契约] lr_recommendation 读取失败(回退空): {_lr_e}")

            if not lr_recommendation:
                # 【审计 H4】可选回退：adaptive_lr_state.best，但必须满足周期新鲜
                # （落后 1~2 周期内）；更旧则宁可不用，避免旧学习率污染契约。
                _alr = _read("adaptive_lr_state")
                _best = _alr.get("best") if isinstance(_alr, dict) else None
                if isinstance(_best, dict) and _best.get("cycle") and latest_period:
                    try:
                        _delta = int(str(latest_period)) - int(str(_best.get("cycle")))
                    except (TypeError, ValueError):
                        _delta = None
                    if _delta is not None and 1 <= _delta <= 2:
                        lr_recommendation = {
                            "base_lr": _best.get("base_lr"),
                            "schedule_type": _best.get("schedule_type"),
                            "rationale": "adaptive_lr_state.best fallback",
                        }
                        logger.info(
                            "[学习契约] lr_recommendation 使用 adaptive_lr fallback "
                            "(best_cycle=%s base_lr=%s)",
                            _best.get("cycle"),
                            _best.get("base_lr"),
                        )

            _oc = _read("oc_decisions")
            oc_evidence = {}
            if _oc:
                _decs = _oc.get("decisions") or []
                oc_evidence = {
                    "built_at": _oc.get("built_at"),
                    "n_decisions": len(_decs),
                    "decisions": [
                        {
                            "decision_id": d.get("decision_id"),
                            "knob": d.get("knob"),
                            "suggested_verdict": d.get("suggested_verdict"),
                            "confidence": d.get("confidence"),
                            "self_supervision_hint": d.get("self_supervision_hint"),
                        }
                        for d in _decs[:10]
                    ],
                }

            records: list[dict] = []
            try:
                _lh = json.loads((MODELS_DIR / "learning_history.json").read_text(encoding="utf-8"))
                records = _lh.get("evaluations", []) if isinstance(_lh, dict) else _lh
                if not isinstance(records, list):
                    records = []
            except Exception as _lh_e:  # 边界统一捕获异常并记录（含异常对象）
                logger.warning(f"[学习契约] learning_history 读取失败(按空证据处理): {_lh_e}")

            mc = get_model_config()
            result = SuperLearningCoordinator(mc).evaluate(
                records,
                drift_report=drift_report,
                signal_report=signal_state,
                strategy_report=strategy_report,
                lr_recommendation=lr_recommendation,
                current_learning_rate=mc.get_float("stacking.base_config.learning_rate"),
                strict_context=True,
                cycle=str(latest_period or "unknown"),
                oc_evidence=oc_evidence,
                context_refs={c.source: c.to_dict() for c in checks},
                context_fresh=context_fresh,
                force=False,
                idempotent_same_cycle=True,
            )
            logger.info(
                "[学习契约] action=%s confidence=%s gates=%s context_fresh=%s idempotent=%s",
                result.get("action"),
                result.get("confidence"),
                result.get("gates"),
                result.get("context_fresh"),
                result.get("idempotent", False),
            )
            self.log_status("学习契约", "完成", 100)
            if self.workflow_enabled and self.orchestrator:
                try:
                    self.orchestrator.complete_task(task_name, result)
                except Exception as _ct_e:  # 边界统一捕获异常并记录（含异常对象）
                    logger.debug(f"[SWALLOW] workflow complete_task({task_name}) 失败: {_ct_e}")
            return True

        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            logger.exception(f"[学习契约] 执行失败: {e!s}")
            self.log_status("学习契约", "异常", 100)
            if self.workflow_enabled and self.orchestrator:
                try:
                    self.orchestrator.fail_task(task_name, str(e))
                except Exception as _ct_e:  # 边界统一捕获异常并记录（含异常对象）
                    logger.debug(f"[SWALLOW] workflow fail_task({task_name}) 失败: {_ct_e}")
            return False

    def task_observability_center_sweep(self):
        """【审计 H8】OC 统一快照纳入主链 + 统一健康快照。

        - 调用 scripts/build_observability_center.py --no-rechecks，刷新
          models/observability_center_state.json + logs/oc_bus.jsonl；
        - 再生成 models/system_health.json（pipeline/alerts/OC/data_quality/restart_cap）；
        - 纯观测，失败非阻断（但如实记录 exit code）。
        """
        logger.info("=" * 80)
        logger.info("【任务24】可观测中心统一快照 (observability_center_sweep)")
        logger.info("=" * 80)
        self.log_status("可观测中心", "开始执行", 0)
        task_name = "observability_center_sweep"

        try:
            import subprocess

            _root = Path(__file__).resolve().parent.parent.parent
            _script = _root / "scripts" / "build_observability_center.py"
            _rc = None
            _tail: list[str] = []
            if _script.exists():
                _env = dict(os.environ)
                _env["PYTHONIOENCODING"] = "utf-8"
                _env["PYTHONUTF8"] = "1"
                proc = subprocess.run(
                    [sys.executable, str(_script), "--no-rechecks"],
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=300,
                    cwd=str(_root),
                    env=_env,
                    check=False,
                )
                _rc = proc.returncode
                _tail = [ln for ln in (proc.stdout or "").strip().splitlines() if ln.strip()][-8:]
                if _rc == 0:
                    for _ln in _tail:
                        logger.info(f"[observability_center_sweep] {_ln}")
                else:
                    logger.warning(
                        f"[observability_center_sweep] exit={_rc} (非阻断) "
                        f"stderr={(proc.stderr or '')[-300:]}"
                    )
            else:
                logger.warning(f"[observability_center_sweep] 脚本缺失: {_script}")

            # 统一健康快照（即使 OC 脚本失败也基于现有状态生成）
            try:
                from src.core.state_registry import check_registry

                _reg = check_registry()
                logger.info(
                    "[state_registry] total=%s missing=%s stale=%s writer_only=%s",
                    _reg.get("total"),
                    len(_reg.get("missing") or []),
                    len(_reg.get("stale") or []),
                    len(_reg.get("writer_only") or []),
                )
            except Exception as _re:  # 边界统一捕获异常并记录（含异常对象）
                logger.warning(f"[state_registry] 巡检失败(非阻断): {_re!r}")

            health = {}
            try:
                from src.core.monitoring.health_aggregator import build_health_snapshot

                # 【O-111② 2026-10-28】必须自报身份：本任务此刻在 workflow_state 里
                # 仍是 pending（start/end 在 handler 返回后才落盘，实测差 0.15s），
                # 不排除就会让 pipeline.healthy 结构性恒 False ⇒ overall 恒 degraded
                # ⇒ cycle_sentinel 每 5min 把 system_health 写成告警 ⇒ 告警计数
                # 单条累计 135 次且永不衰减（健康结论回流当自己的输入，硬死锁）。
                # 用方法名派生而不是写字面量：改了方法名也不会悄悄失配。
                _self_task = self.task_observability_center_sweep.__name__
                if _self_task.startswith("task_"):
                    _self_task = _self_task[len("task_"):]
                health = build_health_snapshot(self_task=_self_task)
                logger.info(
                    "[system_health] overall=%s critical=%s degraded=%s",
                    health.get("overall"),
                    health.get("critical_reasons"),
                    health.get("degraded_reasons"),
                )
            except Exception as _he:  # 边界统一捕获异常并记录（含异常对象）
                logger.warning(f"[system_health] 健康快照失败(非阻断): {_he!r}")

            # 日循环终态不变量（H1/H2/H3/H7/H8 自动验真）
            invariants = {}
            try:
                from src.core.monitoring.cycle_invariants import check_cycle_invariants

                # 【O-125 2026-11-01】同 O-111②：本检查在自任务 handler 内部运行，
                # 此刻自任务恒 pending 且 workflow_status 恒 running ⇒ 不排自则
                # workflow_terminal 结构性恒 False（实测连续 5 轮 10-27~10-31）。
                # 用方法名派生而不是写字面量：改了方法名也不会悄悄失配。
                _ci_self = self.task_observability_center_sweep.__name__
                if _ci_self.startswith("task_"):
                    _ci_self = _ci_self[len("task_"):]
                invariants = check_cycle_invariants(self_task=_ci_self)
                logger.info(
                    "[cycle_invariants] passed=%s failed=%s",
                    invariants.get("passed"),
                    invariants.get("failed_checks"),
                )
            except Exception as _ie:  # 边界统一捕获异常并记录（含异常对象）
                logger.warning(f"[cycle_invariants] 检查失败(非阻断): {_ie!r}")

            if self.workflow_enabled and self.orchestrator:
                try:
                    self.orchestrator.complete_task(
                        task_name,
                        {
                            "oc_exit": _rc,
                            "health": health.get("overall"),
                            "invariants_passed": invariants.get("passed"),
                        },
                    )
                except Exception as _ct_e:  # 边界统一捕获异常并记录（含异常对象）
                    logger.debug(f"[SWALLOW] complete_task({task_name}) 失败: {_ct_e}")
            self.log_status("可观测中心", "完成", 100)
            return True
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[observability_center_sweep] 异常(非阻断): {e!s}")
            self.log_status("可观测中心", "异常(非阻断)", 100)
            if self.workflow_enabled and self.orchestrator:
                try:
                    self.orchestrator.complete_task(task_name, {"error": str(e)})
                except Exception as _ct_e:  # 边界统一捕获异常并记录（含异常对象）
                    logger.debug(f"[SWALLOW] complete_task({task_name}) 失败: {_ct_e}")
            return True

    def task_lockbox_sweep(self):
        """【M1-06 2026-11-18】prospective 锁箱逐期同步 + 达标后自动评估。

        - 每周期无条件跑 ``build_prospective_lockbox.py --sync``（幂等，只追平新开奖期）；
        - 仅当「锁箱期号 ∩ 已开奖期号」>= min_periods 才跑 prospective 评估；
          台账独立期数 >= min_periods 才跑 shadow 评估 —— 避免每日往 results/
          落一份 NOT_READY 报告；
        - 纯观测、非阻断：任何异常仅告警，不影响交付；就绪度与退出码进 complete_task payload。
        """
        logger.info("=" * 80)
        logger.info("【任务27】prospective 锁箱同步与评估 (lockbox_sweep)")
        logger.info("=" * 80)
        self.log_status("锁箱同步", "开始执行", 0)
        task_name = "lockbox_sweep"
        _cfg = self.config.get("prospective_lockbox", {}) or {}
        min_periods = int(_cfg.get("min_periods", 30) or 30)
        # 锁箱路径真源在 config.prospective_lockbox.lockbox_path；与
        # build_prospective_lockbox.py 的 DEFAULT_OUT 由接线守卫静态锁死一致。
        _lb_rel = str(_cfg.get("lockbox_path") or "experiments/lockbox/prospective_20261113.json")

        sync_rc = None
        eval_rc = None
        shadow_rc = None
        n_lockbox = 0
        n_actual = 0
        n_ledger = 0
        try:
            import json as _json
            import subprocess

            from src.core.evaluation.archive_dataset import load_history
            from src.core.models.model_probs_ledger import ledger_dir

            _root = Path(__file__).resolve().parent.parent.parent
            _env = dict(os.environ)
            _env["PYTHONIOENCODING"] = "utf-8"
            _env["PYTHONUTF8"] = "1"

            def _run(_script: Path, _args: list[str], _timeout: int, _tag: str) -> int:
                """子进程统一收口：非零退出只告警（非阻断），保留日志尾巴 6 行。"""
                _p = subprocess.run(
                    [sys.executable, str(_script), *_args],
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=_timeout,
                    cwd=str(_root),
                    env=_env,
                    check=False,
                )
                for _ln in [x for x in (_p.stdout or "").strip().splitlines() if x.strip()][-6:]:
                    logger.info(f"[{_tag}] {_ln}")
                if _p.returncode != 0:
                    logger.warning(
                        f"[{_tag}] exit={_p.returncode} (非阻断) stderr={(_p.stderr or '')[-300:]}"
                    )
                return _p.returncode

            # ① 同步（幂等；--sync 只追加新开奖期，不重算历史）
            _sync = _root / "scripts" / "experiments" / "build_prospective_lockbox.py"
            if _sync.exists():
                sync_rc = _run(_sync, ["--sync"], 180, "lockbox_sync")
            else:
                logger.warning(f"[lockbox_sweep] 同步脚本缺失: {_sync}")

            # ② 就绪度：锁箱期号 vs processed 已开奖期号
            _lb_path = _root / _lb_rel
            _periods: list[int] = []
            if _lb_path.is_file():
                _lb = _json.loads(_lb_path.read_text(encoding="utf-8"))
                _periods = [int(p) for p in (_lb.get("periods") or [])]
            else:
                logger.warning(f"[lockbox_sweep] 锁箱文件缺失: {_lb_path}")
            n_lockbox = len(_periods)
            _hist_periods, _ = load_history(_root / "data" / "processed" / "pl5_processed.csv")
            _actual = {int(p) for p in _hist_periods}
            n_actual = sum(1 for p in _periods if p in _actual)

            # ③ 门控评估：prospective（production vs frequency vs uniform）
            _eval = _root / "scripts" / "experiments" / "run_prospective_lockbox_eval.py"
            if n_actual >= min_periods and _eval.exists():
                eval_rc = _run(
                    _eval,
                    ["--lockbox", str(_lb_path), "--min-periods", str(min_periods)],
                    900,
                    "lockbox_eval",
                )
            else:
                logger.info(
                    f"[lockbox_sweep] prospective 未就绪 {n_actual}/{min_periods} 期，跳过评估"
                )

            # ④ 门控评估：shadow（台账独立期数达标才跑）
            # 台账目录必须与写入端共用 ledger_dir() 解析，否则 env 重定向会读写错位。
            _led = ledger_dir()
            _led_periods: set[int] = set()
            if _led.exists():
                for _f in sorted(_led.glob("model_probs_*.jsonl")):
                    with open(_f, "r", encoding="utf-8") as _fh:
                        for _line in _fh:
                            _line = _line.strip()
                            if not _line:
                                continue
                            try:
                                _p = _json.loads(_line).get("period")
                                if _p is not None:
                                    _led_periods.add(int(_p))
                            except (ValueError, TypeError):
                                continue
            n_ledger = len(_led_periods)
            _shadow = _root / "scripts" / "experiments" / "run_model_probs_shadow.py"
            if n_ledger >= min_periods and _shadow.exists():
                shadow_rc = _run(
                    _shadow,
                    ["--ledger-dir", str(_led), "--min-periods", str(min_periods)],
                    900,
                    "model_probs_shadow",
                )
            else:
                logger.info(
                    f"[lockbox_sweep] shadow 未就绪 {n_ledger}/{min_periods} 期，跳过评估"
                )

            if self.workflow_enabled and self.orchestrator:
                try:
                    self.orchestrator.complete_task(
                        task_name,
                        {
                            "sync_rc": sync_rc,
                            "lockbox_periods": n_lockbox,
                            "actual_periods": n_actual,
                            "ledger_periods": n_ledger,
                            "eval_rc": eval_rc,
                            "shadow_rc": shadow_rc,
                            "min_periods": min_periods,
                        },
                    )
                except Exception as _ct_e:  # 边界统一捕获异常并记录（含异常对象）
                    logger.debug(f"[SWALLOW] complete_task({task_name}) 失败: {_ct_e}")
            self.log_status(
                "锁箱同步", f"完成(锁箱 {n_lockbox} 期/已开奖 {n_actual} 期/台账 {n_ledger} 期)", 100
            )
            return True
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[lockbox_sweep] 异常(非阻断): {e!s}")
            self.log_status("锁箱同步", "异常(非阻断)", 100)
            if self.workflow_enabled and self.orchestrator:
                try:
                    self.orchestrator.complete_task(task_name, {"error": str(e)})
                except Exception as _ct_e:  # 边界统一捕获异常并记录（含异常对象）
                    logger.debug(f"[SWALLOW] complete_task({task_name}) 失败: {_ct_e}")
            return True

    def task_supervisor_sweep(self):
        """【监督子系统 2026-11-22】六维只读监督：训练推理/逻辑策略/学习回灌/函数应用/超参激活/闭环态。

        - 每周期跑 ``scripts/supervisor/build_supervisor_report.py``，产出 md 报告 + json 快照；
        - 纯观测、非阻断：任何异常仅告警，不影响交付；overall 与六维 verdict 进 complete_task payload；
        - 必须排在 observability_center_sweep 之前（读上一周期终态文件），否则 OC 快照会看到
          本任务 pending，重演 O-111② pipeline.healthy 结构性恒 False。
        """
        logger.info("=" * 80)
        logger.info("【任务28】六维监督子系统 (supervisor_sweep)")
        logger.info("=" * 80)
        self.log_status("六维监督", "开始执行", 0)
        task_name = "supervisor_sweep"
        _cfg = self.config.get("supervisory_subsystem", {}) or {}
        _report_dir = str(_cfg.get("report_dir") or "deliverables/supervisory")
        _snapshot_rel = str(_cfg.get("snapshot_path") or "logs/supervisor_snapshot.json")
        rc = None
        overall = "UNKNOWN"
        verdicts: dict[str, str] = {}
        next_action = None
        try:
            import json as _json
            import subprocess

            _root = Path(__file__).resolve().parent.parent.parent
            _env = dict(os.environ)
            _env["PYTHONIOENCODING"] = "utf-8"
            _env["PYTHONUTF8"] = "1"

            _script = _root / "scripts" / "supervisor" / "build_supervisor_report.py"
            if _script.exists():
                _p = subprocess.run(
                    [
                        sys.executable, str(_script),
                        "--report-dir", str(_root / _report_dir),
                        "--snapshot-path", str(_root / _snapshot_rel),
                    ],
                    capture_output=True, text=True, encoding="utf-8", errors="replace",
                    timeout=180, cwd=str(_root), env=_env, check=False,
                )
                for _ln in [x for x in (_p.stdout or "").strip().splitlines() if x.strip()][-6:]:
                    logger.info(f"[supervisor] {_ln}")
                rc = _p.returncode
                if rc != 0:
                    logger.warning(
                        f"[supervisor] exit={rc} (非阻断) stderr={(_p.stderr or '')[-300:]}"
                    )
                # 回读快照，把六维 verdict 摘要写入 payload（供 OC/日志观测）
                _snap = _root / _snapshot_rel
                if _snap.is_file():
                    try:
                        _d = _json.loads(_snap.read_text(encoding="utf-8"))
                        overall = _d.get("overall", "UNKNOWN")
                        next_action = _d.get("next_action")
                        verdicts = {
                            k: (v or {}).get("verdict", "UNKNOWN")
                            for k, v in (_d.get("dimensions") or {}).items()
                        }
                    except Exception:
                        pass
            else:
                logger.warning(f"[supervisor] 采集脚本缺失: {_script}")

            if self.workflow_enabled and self.orchestrator:
                try:
                    self.orchestrator.complete_task(
                        task_name, {"rc": rc, "overall": overall, "verdicts": verdicts, "next_action": next_action}
                    )
                except Exception as _ct_e:  # 边界统一捕获异常并记录（含异常对象）
                    logger.debug(f"[SWALLOW] complete_task({task_name}) 失败: {_ct_e}")
            self.log_status("六维监督", f"完成(overall={overall})", 100)
            return True
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[supervisor] 异常(非阻断): {e!s}")
            self.log_status("六维监督", "异常(非阻断)", 100)
            if self.workflow_enabled and self.orchestrator:
                try:
                    self.orchestrator.complete_task(task_name, {"error": str(e)})
                except Exception as _ct_e:  # 边界统一捕获异常并记录（含异常对象）
                    logger.debug(f"[SWALLOW] complete_task({task_name}) 失败: {_ct_e}")
            return True

    def task_auto_action_sweep(self):
        """【闭环监督 2026-11-22】动作仲裁与执行：六维态势 + super_learning 建议 → 下一训练动作。

        - 每周期跑 ``scripts/supervisor/run_auto_action.py``，仲裁结果写
          models/auto_action_state.json + 追加 logs/auto_action_ledger.jsonl；
        - 生产默认 mode=apply，按白名单真实执行 validate_signal 或写指令（mode=shadow 仅记录），
          不直接触发训练、不改生产权重；
        - 阶段 3：每周期先验证上一周期执行并回灌熔断守卫（verify_state/verify_ledger）；
        - 非阻断：任何异常仅告警 return True；决策、执行、验证与熔断摘要进 complete_task payload；
        - 锚位：supervisor_sweep 之后、observability_center_sweep 之前（依赖本周期六维快照，
          且避免 OC 快照看到本任务 pending → O-111②）。
        """
        logger.info("=" * 80)
        logger.info("【任务29】闭环监督动作仲裁与执行 (auto_action_sweep)")
        logger.info("=" * 80)
        self.log_status("动作仲裁", "开始执行", 0)
        task_name = "auto_action_sweep"
        _cfg = self.config.get("closed_loop_auto_action", {}) or {}
        _mode = str(_cfg.get("mode") or "shadow")
        _state_rel = str(_cfg.get("state_path") or "models/auto_action_state.json")
        _ledger_rel = str(_cfg.get("ledger_path") or "logs/auto_action_ledger.jsonl")
        _verify_state_rel = str(
            _cfg.get("verify_state_path") or "models/auto_action_verify_state.json"
        )
        _verify_ledger_rel = str(
            _cfg.get("verify_ledger_path") or "logs/auto_action_verify_ledger.jsonl"
        )
        rc = None
        decision: dict = {}
        execution: dict = {}
        verify: dict = {}
        guard: dict = {}
        try:
            import json as _json
            import subprocess

            _root = Path(__file__).resolve().parent.parent.parent
            _env = dict(os.environ)
            _env["PYTHONIOENCODING"] = "utf-8"
            _env["PYTHONUTF8"] = "1"

            _script = _root / "scripts" / "supervisor" / "run_auto_action.py"
            if _script.exists():
                _p = subprocess.run(
                    [
                        sys.executable, str(_script),
                        "--mode", _mode,
                        "--state-path", str(_root / _state_rel),
                        "--ledger-path", str(_root / _ledger_rel),
                        "--verify-state-path", str(_root / _verify_state_rel),
                        "--verify-ledger-path", str(_root / _verify_ledger_rel),
                    ],
                    capture_output=True, text=True, encoding="utf-8", errors="replace",
                    timeout=120, cwd=str(_root), env=_env, check=False,
                )
                for _ln in [x for x in (_p.stdout or "").strip().splitlines() if x.strip()][-4:]:
                    logger.info(f"[auto_action] {_ln}")
                rc = _p.returncode
                if rc != 0:
                    logger.warning(
                        f"[auto_action] exit={rc} (非阻断) stderr={(_p.stderr or '')[-300:]}"
                    )
                # 回读最新决策，写入 payload（供 OC/日志观测）
                _st = _root / _state_rel
                if _st.is_file():
                    try:
                        _d = _json.loads(_st.read_text(encoding="utf-8"))
                        decision = _d.get("last_decision") or {}
                        execution = _d.get("last_execution") or {}
                        verify = _d.get("last_verify") or {}
                        guard = _d.get("guard") or {}
                    except Exception:
                        pass
                if verify:
                    logger.info(
                        f"[auto_action] verify={verify.get('status')} "
                        f"action={verify.get('action')} detail={verify.get('detail')}"
                    )
                if guard.get("open_actions"):
                    logger.warning(
                        f"[auto_action] 熔断打开: {guard.get('open_actions')} | {guard.get('reason')}"
                    )
            else:
                logger.warning(f"[auto_action] 仲裁脚本缺失: {_script}")

            if self.workflow_enabled and self.orchestrator:
                try:
                    self.orchestrator.complete_task(
                        task_name,
                        {
                            "rc": rc,
                            "mode": _mode,
                            "final_action": decision.get("final_action"),
                            "decision": decision.get("decision"),
                            "will_execute": decision.get("will_execute"),
                            "executed": execution.get("executed"),
                            "exec_result": execution.get("result"),
                            "verify_status": verify.get("status"),
                            "breaker_open": bool(guard.get("open_actions")),
                        },
                    )
                except Exception as _ct_e:  # 边界统一捕获异常并记录（含异常对象）
                    logger.debug(f"[SWALLOW] complete_task({task_name}) 失败: {_ct_e}")
            self.log_status("动作仲裁", f"完成({decision.get('final_action', 'observe')})", 100)
            return True
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[auto_action] 异常(非阻断): {e!s}")
            self.log_status("动作仲裁", "异常(非阻断)", 100)
            if self.workflow_enabled and self.orchestrator:
                try:
                    self.orchestrator.complete_task(task_name, {"error": str(e)})
                except Exception as _ct_e:  # 边界统一捕获异常并记录（含异常对象）
                    logger.debug(f"[SWALLOW] complete_task({task_name}) 失败: {_ct_e}")
            return True

    def task_oc_decision_sweep(self):
        """【OC 可决策面·2026-10-19 客户授权接线】OC 决策 artifact + 假设池 + genome 回放。

        - config-gated(oc_decision.enabled, 代码默认 False) + 非阻断: 任何异常仅告警,
          不影响后续 send_report。
        - 产出**全部落 OC 自留地**: logs/oc_decisions/<date>.jsonl(决策台账) +
          models/observability_center_decisions.json(latest) + hypotheses.json(假设池,
          含影子赛道终态自动转化) + genomes.json(genome 元层回放评分池) + oc_bus.jsonl(广播)。
        - 硬边界(代码级): 绝不写 direction_cards/guidance 生产台账, 绝不改 gate_verdict /
          DEFAULT_MODEL_WEIGHTS / applied 权重 / pkl, 绝不触碰 OC_APPLY_ENABLED。
        - 锚位: send_report 之前; 若 signal_gate/horizon_drift 已插入则本任务更靠近
          send_report, 吃到本周期最新 sweep state。
        """
        logger.info("=" * 80)
        logger.info("【任务20】OC可决策面扫描·影子 (oc_decision_sweep)")
        logger.info("=" * 80)
        self.log_status("OC可决策面扫描", "开始执行", 0)
        task_name = "oc_decision_sweep"

        try:
            from src.core.observability import oc_decision as od
            from src.core.observability.oc_bus import OcBus
            from src.core.observability.oc_genome_replay import load_span_stream, replay_pool
            from src.core.observability.oc_shadow_to_hypothesis import run_shadow_to_hypothesis

            # ① 通道证据聚合(只读 4 条在跑通道; oc_decision 模块自派生仓库根)
            evidence = od.collect_channel_evidence()
            n_present = sum(
                1 for v in evidence.get("channels", {}).values() if isinstance(v, dict) and v.get("present")
            )

            # ② 方向卡候选(只读台账, 绝不写回)
            cards = od.collect_direction_card_candidates()

            # ③ admission 离线对照(只读卡对象; L0 卡被 guidance_bridge:729 跳过 = fail-closed 设计,
            #    真实裁决由任务21 direction_admission_shadow 承担)
            judged = od.run_admission_offline(list(cards)) if cards else []
            n_judged = sum(1 for j in judged if j.get("admission") == "completed")

            # ④ OcDecision artifact 构造 + 落盘(OC 自留地) + 总线广播
            decisions = []
            if cards:
                judged_by_id = {
                    str(j.get("card_id")): j for j in judged if j.get("card_id")
                }
                for i, c in enumerate(cards):
                    decisions.append(
                        od.build_oc_decision(
                            decision_id=f"ocd-{od._today_str()}-{i:02d}",
                            knob=c.get("knob"),
                            direction=c.get("direction"),
                            channel_evidence=evidence,
                            card_candidate=c,
                            suggested_strength="L0_OBSERVE",
                            suggested_verdict="BELOW_GATE",
                            admission=judged_by_id.get(str(c.get("card_id"))),
                            rationale="主链 oc_decision_sweep: 卡为 L0/BELOW_GATE(诚实 fail-closed), OC 仅记录",
                        )
                    )
            else:
                decisions.append(
                    od.build_oc_decision(
                        decision_id=f"ocd-{od._today_str()}-nodata",
                        knob=None,
                        direction=None,
                        channel_evidence=evidence,
                        rationale="主链 oc_decision_sweep: 当日无方向卡候选, 仅登记通道证据",
                    )
                )
            wr = od.write_decision_artifacts(decisions)
            try:
                bus = OcBus(LOGS_DIR / "oc_bus.jsonl", mode="a")
                n_bus = od.emit_decisions_to_bus(bus, decisions)
                bus.flush()
            except Exception as _bus_e:  # 边界统一捕获异常并记录（含异常对象）
                logger.debug(f"[SWALLOW] oc_bus 广播失败(不影响主链): {_bus_e}")
                n_bus = 0

            # ⑤ 缺口②: 影子赛道终态 → 假设池(幂等, fail-closed)
            s2h = run_shadow_to_hypothesis(flush=True)

            # ⑥ 缺口③: genome 元层回放(读现有池, fail-closed; 长期实战 history 接续)
            stream = load_span_stream()
            rp = (
                replay_pool(flush=True)
                if stream.get("present")
                else {"n_replayed": 0, "reason": stream.get("reason", "")}
            )

            # ⑦【M3 拓扑影子路由·2026-10-19 客户授权】genome 拓扑在真实路由器上执行:
            #    用本周期真实门状态(GateInputs: 通道 present + signal verdict + 置信度)
            #    对池中每条 genome 跑 DecisionRouter.route() —— **零生产行为**(路由结果
            #    仅写入该 genome 的 shadow_history[-1]["route"] 供拓扑维真实数据积累),
            #    绝不按路由结果执行任何动作(D12 评审由客户「做」授权通过, 但执行权仍守 L3)。
            n_routed = 0
            try:
                from datetime import datetime as _dtm

                from src.core.self_learn_loop.decision_router import DecisionRouter, GateInputs

                _gp = LOGS_DIR / "oc_decisions" / "genomes.json"
                if _gp.exists():
                    _pool = json.loads(_gp.read_text(encoding="utf-8"))
                    _gs = _pool.get("genomes") or []
                    _sgv = "BELOW_GATE"
                    try:
                        _sgp = MODELS_DIR / "signal_gate_state.json"
                        if _sgp.exists():
                            _sgv = str(json.loads(_sgp.read_text(encoding="utf-8")).get("verdict") or "BELOW_GATE")
                    except Exception as _sgv_e:  # 边界统一捕获异常并记录（含异常对象）
                        logger.debug(f"[SWALLOW] signal verdict 读取失败(按 BELOW_GATE): {_sgv_e}")
                    _deps_ok = bool(n_present >= 3)  # OC 4 通道 ≥3 present 视为依赖健康
                    _conf = float(decisions[0].get("confidence") or 0.0) if decisions else 0.0
                    _gi = GateInputs(
                        dependency_ok=_deps_ok,
                        gate_verdict=_sgv,
                        confidence=_conf,
                        risk_level="low",
                    )
                    _router = DecisionRouter()
                    for _g in _gs:
                        try:
                            _ro = _router.route(_gi)
                            _hist = _g.get("shadow_history") or []
                            if _hist:
                                _hist[-1]["route"] = {
                                    "decision": _ro.decision,
                                    "code": _ro.code,
                                    "reason_codes": list(_ro.reason_codes or []),
                                    "clamped": _ro.clamped,
                                    "ts": _dtm.now().isoformat(),
                                }
                                _g["shadow_history"] = _hist
                                n_routed += 1
                        except Exception as _rg_e:  # 边界统一捕获异常并记录（含异常对象）
                            logger.debug(f"[SWALLOW] genome {_g.get('genome_id')} 路由失败: {_rg_e}")
                    if n_routed:
                        from src.core.observability.oc_exploration import flush_genome_pool

                        flush_genome_pool(_gs)  # 不传 repo_root → oc_exploration 自派生生产根
                        logger.info(f"  [OC] M3 拓扑影子路由: {n_routed}/{len(_gs)} genome 真实路由已记录")
            except Exception as _m3_e:  # 边界统一捕获异常并记录（含异常对象）
                logger.warning(f"  [OC] M3 拓扑影子路由失败(非阻断): {_m3_e}")

            logger.info(
                f"✓ OC可决策面扫描完成(影子): channels_present={n_present}/4 "
                f"cards={len(cards)} admission_judged={n_judged} "
                f"artifacts={wr.get('ledger_written')} bus={n_bus} "
                f"s2h(seeds={s2h.get('seeds_present')},added={s2h.get('convert', {}).get('added')}) "
                f"replay={rp.get('n_replayed')}"
            )
            if not s2h.get("seeds_present"):
                logger.info(f"  [OC] 影子种子待生效: {s2h.get('reason', '')}")
            if not stream.get("present"):
                logger.warning(f"  [OC] span 流不可用(genome 回放跳过): {stream.get('reason', '')}")

            result = {
                "channels_present": n_present,
                "n_cards": len(cards),
                "n_admission_judged": n_judged,
                "ledger_written": wr.get("ledger_written"),
                "bus_emitted": n_bus,
                "s2h_added": s2h.get("convert", {}).get("added"),
                "s2h_seeds_present": s2h.get("seeds_present"),
                "n_replayed": rp.get("n_replayed"),
            }
            # ⑥ 学习写回双门自动巡检（2026-11-08 客户令「全部做完善」A1 接线）。
            # - run_oc_apply --provider file：门一真实（轻量只读）/ 门二 fail-closed，秒级；
            # - --apply 只能叠加 env 全局开关（OC_APPLY_ENABLED 默认开，=0 一键熔断 D5）；
            # - i.i.d. 稳态诚实结论=BELOW_GATE ⇒ 零写回；真漂移 EDGE 才入晋升台账
            #   （审计台账，不直接改生产）——提案台账的 DUAL_GATE_PENDING 由此获得
            #   真实双门判定链路，不再依赖人工 CLI 点火。
            # - 失败非阻断：巡检异常仅告警，不影响主链交付（本任务位于 send_report 之后）。
            import time as _t_ap

            _apply_t0 = _t_ap.monotonic()
            _apply_rc = None
            try:
                import scripts.run_oc_apply as _oc_apply_cli

                _apply_rc = _oc_apply_cli.main(["--apply", "--provider", "file"])
                logger.info(
                    "[oc_decision_sweep] 学习写回双门巡检完成 rc=%s（%.1fs；2=零写回违约红线）",
                    _apply_rc,
                    _t_ap.monotonic() - _apply_t0,
                )
            except Exception as _apply_e:  # 边界统一捕获：巡检失败不影响主链
                logger.warning(
                    "[oc_decision_sweep] 学习写回双门巡检失败(非阻断): %r (%.1fs)",
                    _apply_e,
                    _t_ap.monotonic() - _apply_t0,
                )
            result["apply_gate_rc"] = _apply_rc
            self.log_status("OC可决策面扫描", "完成", 100)
            if self.workflow_enabled and self.orchestrator:
                try:
                    self.orchestrator.complete_task(task_name, result)
                except Exception as _ct_e:  # 边界统一捕获异常并记录（含异常对象）
                    logger.debug(f"[SWALLOW] workflow complete_task({task_name}) 失败(不影响主链): {_ct_e}")
            return True
        except Exception as e:
            logger.exception(f"OC可决策面扫描异常(非阻断): {e}")
            self.log_status("OC可决策面扫描", "异常(非阻断)", 100)
            if self.workflow_enabled and self.orchestrator:
                self.orchestrator.fail_task(task_name, f"OC可决策面扫描异常(非阻断): {e}")
            return False

    def task_direction_admission_shadow(self):
        """【M2 影子准入对照·2026-10-19 客户授权】方向卡 L0 影子裁决(空转根因纠正)。

        - config-gated(direction_admission_shadow.enabled, 代码默认 False) + 非阻断。
        - 根因(贯通审计 §2): direction_card 恒产 L0/BELOW_GATE → guidance_bridge:729 只认
          L1 → run_admission_for_cards 生产零调用 → logs/guidance/ 三台账从未创建。
          本任务对当日 **L0 卡**在**内存副本**上跑「假如是 L1」的影子裁决
          (walk-forward 配对回测 + admission_gate.adjudicate 置换/FDR 真门),
          让方向逻辑链路首次获得真实裁决数据。
        - 硬边界(代码级): 结果**只写** logs/oc_decisions/admission_shadow/<date>.jsonl
          (OC 自留地); **绝不**改卡对象/写回 direction_cards 台账/写 guidance 三台账/
          改 gate_verdict / 改权重 / 触碰 pkl。裁决是影子对照, 不是生产准入门。
        - 回测资源: df_raw=data/processed/pl5_processed.csv; feature_cols=
          models/enhanced_predictor_v10.pkl state["feature_cols"](171 列契约真源);
          任一缺失 → 显式跳过(诚实, 不编造裁决)。
        - baseline 口径: 缺省 DEFAULT_MODEL_WEIGHTS(与生产 bridge 同口径);
          config direction_admission_shadow.baseline="applied" 可切 applied 权重
          (models/applied_strategy_weights.json, 深审建议的口径修复预留通道)。
        """
        logger.info("=" * 80)
        logger.info("【任务21】方向卡准入影子对照 (direction_admission_shadow)")
        logger.info("=" * 80)
        self.log_status("方向卡准入影子", "开始执行", 0)
        task_name = "direction_admission_shadow"

        try:
            import json as _json
            import pickle
            import time as _time
            from datetime import datetime as _dt
            from types import SimpleNamespace

            import pandas as _pd

            from src.core.observability.oc_decision import (
                collect_direction_card_candidates,
            )

            cards = collect_direction_card_candidates()
            if not cards:
                logger.info("✓ 影子准入对照完成: 当日无方向卡候选(0 张, 非异常)")
                self.log_status("方向卡准入影子", "完成(无卡)", 100)
                if self.workflow_enabled and self.orchestrator:
                    try:
                        self.orchestrator.complete_task(task_name, {"n_cards": 0, "n_judged": 0})
                    except Exception as _ct_e:  # 边界统一捕获异常并记录（含异常对象）
                        logger.debug(f"[SWALLOW] workflow complete_task({task_name}) 失败: {_ct_e}")
                return True

            cfg = self.config.get("direction_admission_shadow", {}) or {}
            test_window = int(cfg.get("test_window", 20))
            seed = int(cfg.get("seed", 12345))
            test_window = max(5, min(test_window, 60))  # 夹紧防呆
            # 【M2 完整版·晋升通道（2026-10-19 客户授权「做」）】影子裁决出 EDGE 且
            # edge_promote=true（默认 false）时，以 card_ledger.write_card **追加新行**
            # （新 card_id 后缀 -sp，strength=L1_SOFT_BIAS，note 注明影子来源）——
            # 原卡/原台账行零改写；晋升卡进入台账后由既有生产执行体自动消费：
            # apply_training_guidance(:3115 训练侧) / soft_bias_for_inference(:6384/:7154 推理侧)，
            # 二者自带 k5_training_enabled/护栏/白名单门——全链 fail-closed（无 EDGE 即零行为）。
            # 【2026-10-19 解除 i.i.d. 预设】EDGE 是否存在由影子数据 + 双门检验说话，
            # 本通道只保证管道就绪，不预设「EDGE 概率≈0/永不触发」类先验结论。
            edge_promote = cfg.get("edge_promote", False) is True
            # 【2026-10-19 实测成本护栏】backtest_paired_diffs 每卡触发 _fit_heldout_predictor
            # 全量重训练（R2 防泄漏设计, 不可缓存绕过）→ 单卡实测 1658s(~27.6min, n=100,
            # test_window=20, 当日 K1 卡)。5 卡全跑 ≈2.3h 必挤压 send_report 临近开奖窗口
            # ⇒ 预算护栏: max_cards(默认 1/周期, 逐周期累积) + time_budget_s(默认 2100s,
            # 容 1 卡完成 + 拦第 2 卡; 卡内不可中断, 第一卡必跑完)。
            # 影子对照=长期积累机制, 不求一周期全跑; 降级选项 test_window=10 省~50% 但
            # n=50 贴 N_MIN 下限。
            max_cards = max(1, int(cfg.get("max_cards", 1)))
            time_budget_s = max(60, int(cfg.get("time_budget_s", 900)))

            # —— 回测资源装载(任一缺失 → 显式跳过, 不编造) ——
            csv_path = MODELS_DIR.parent / "data" / "processed" / "pl5_processed.csv"
            pkl_path = MODELS_DIR / "enhanced_predictor_v10.pkl"
            if not csv_path.exists() or not pkl_path.exists():
                logger.warning(
                    f"[M2影子] 回测资源缺失(csv={csv_path.exists()}, pkl={pkl_path.exists()}), "
                    "影子对照跳过(诚实, 不编造裁决)"
                )
                self.log_status("方向卡准入影子", "完成(资源缺失跳过)", 100)
                if self.workflow_enabled and self.orchestrator:
                    try:
                        self.orchestrator.complete_task(
                            task_name, {"n_cards": len(cards), "n_judged": 0, "skipped": "resource_missing"}
                        )
                    except Exception as _ct_e:  # 边界统一捕获异常并记录（含异常对象）
                        logger.debug(f"[SWALLOW] workflow complete_task({task_name}) 失败: {_ct_e}")
                return True
            df_raw = _pd.read_csv(csv_path)
            with open(pkl_path, "rb") as fh:
                # nosec B301 — 反序列化的 pkl 由本仓训练流程自产（models/*.pkl，
                # 仅取 feature_cols 做影子对照），**不接受任何外部/不可信输入**；
                # 且本分支为 [M2影子] 只读旁路，不写生产预测。故显式豁免并留痕。
                _state = pickle.load(fh)  # nosec B301
            feature_cols = list((_state.get("feature_cols") if isinstance(_state, dict) else None) or [])
            if not feature_cols:
                logger.warning("[M2影子] pkl 无 feature_cols, 影子对照跳过(诚实)")
                self.log_status("方向卡准入影子", "完成(特征缺失跳过)", 100)
                if self.workflow_enabled and self.orchestrator:
                    try:
                        self.orchestrator.complete_task(
                            task_name, {"n_cards": len(cards), "n_judged": 0, "skipped": "no_feature_cols"}
                        )
                    except Exception as _ct_e:  # 边界统一捕获异常并记录（含异常对象）
                        logger.debug(f"[SWALLOW] workflow complete_task({task_name}) 失败: {_ct_e}")
                return True

            from src.core.self_learn_guidance.admission_gate import adjudicate as _gate_adjudicate
            from src.core.self_learn_guidance.constants import (
                DEFAULT_MODEL_WEIGHTS,
                N_PERM_RUN,
            )
            from src.core.strategy_evaluator import StrategyEvaluator

            baseline = str(cfg.get("baseline", "default"))
            # [2026-10-19 R5 口径诚实化] baseline=config 意图值；baseline_effective=
            # 实际生效口径。applied 文件缺失/解析失败回退 default 时两者分离，
            # 台账双记录——否则影子 EDGE 的 R5 口径判据会失真（治本今日检测器盲点）。
            baseline_effective = baseline
            base_weights = dict(DEFAULT_MODEL_WEIGHTS)
            if baseline == "applied":
                _applied_path = MODELS_DIR / "applied_strategy_weights.json"
                if not _applied_path.exists():
                    logger.warning(
                        "[M2影子] baseline=applied 但权重文件缺失, 回退 default "
                        "(台账 baseline_effective=default)"
                    )
                    baseline_effective = "default"
                else:
                    try:
                        _ap = _json.loads(_applied_path.read_text(encoding="utf-8"))
                        _w = _ap.get("weights") or _ap
                        if isinstance(_w, dict) and _w:
                            base_weights = {k: float(v) for k, v in _w.items() if isinstance(v, (int, float))}
                            logger.info(f"[M2影子] baseline=applied({len(base_weights)} 键, 口径修复通道)")
                        else:
                            logger.warning("[M2影子] applied 权重文件空/无权重键, 回退 default")
                            baseline_effective = "default"
                    except Exception as _aw_e:  # 边界统一捕获异常并记录（含异常对象）
                        logger.warning(f"[M2影子] applied 权重读取失败, 回退 default: {_aw_e}")
                        baseline_effective = "default"

            evaluator = StrategyEvaluator()  # 重构造(预测器+采集器+特征工程), 影子一次性
            ledger_dir = LOGS_DIR / "oc_decisions" / "admission_shadow"
            ledger_dir.mkdir(parents=True, exist_ok=True)
            ledger_path = ledger_dir / f"{_dt.now().strftime('%Y%m%d')}.jsonl"

            n_judged = 0
            n_failed = 0
            n_skipped_budget = 0
            n_promoted = 0  # [F821 修复 2026-10-19] 晋升通道计数器缺失初始化(首跑必 NameError)
            _t_task = _time.monotonic()
            _cards_to_run = cards[:max_cards]
            with ledger_path.open("a", encoding="utf-8") as fh:
                for c in _cards_to_run:
                    # 时间预算护栏：达限即停（影子=长期积累，已完成卡已落台账）
                    if _time.monotonic() - _t_task > time_budget_s:
                        n_skipped_budget = len(_cards_to_run) - n_judged - n_failed
                        logger.warning(
                            f"[M2影子] 时间预算 {time_budget_s}s 已达, 提前停止 "
                            f"(judged={n_judged}, 预算内未跑={n_skipped_budget}; "
                            "影子对照逐周期累积)"
                        )
                        break
                    try:
                        # 内存副本包装(绝不改原卡): collect 返回 dict → SimpleNamespace
                        ns = SimpleNamespace(
                            knob=c.get("knob"),
                            direction=c.get("direction") or {},
                            strength="L1_SOFT_BIAS",  # 影子语义: 假如是 L1(仅内存副本)
                            card_id=c.get("card_id"),
                        )
                        cand = StrategyEvaluator.card_to_strategy(ns)
                        # ── 【F1·2026-10-20 fail-closed 哨兵】回退污染检测 ──
                        # 复位预测器契约失败标记；回测后若被置位或命中 fallback 段，说明
                        # 配对差来自 HIGH-4 均匀分布回退(非真实推理) ⇒ 本条裁决无效。
                        # 无效裁决写 backtest_status="invalid"，**不计入** R1 门控语料，
                        # 也不得晋升——防止"无数据"被读成"无信号"(2026-10-20 首跑实测教训)。
                        try:
                            evaluator.predictor.contract_failure = False
                        except Exception as _cf_e:  # 边界统一捕获异常并记录（含异常对象）
                            logger.debug(f"[SWALLOW] 复位 contract_failure 失败: {_cf_e}")
                        paired = evaluator.backtest_paired_diffs(
                            cand["model_weights"], base_weights, df_raw, feature_cols, test_window
                        )
                        _fb_hits = int(getattr(evaluator, "last_backtest_fallback_hits", 0) or 0)
                        _cf = bool(getattr(evaluator.predictor, "contract_failure", False))
                        # ── 【O-101·2026-10-21 fail-closed 哨兵】影子臂退化(≡基线)检测 ──
                        # card_to_strategy 恒以 DEFAULT_MODEL_WEIGHTS 为基底叠加 direction 偏置。
                        # 若卡 direction 不含 model_weights/weights 键（实测 2026-10-21 当日 5 张
                        # L0 卡全为此形态：direction 只有 category/summary/readings 语义字段），
                        # 则偏置为空 ⇒ 影子臂与基线逐键相同 ⇒ 配对差**结构性恒 0** ⇒ p_perm=1.0
                        # ⇒ 永远 BELOW_GATE。这种"无差异"必须与"无信号"区分：记 invalid
                        # （不计入 R1、不晋升）并留痕，防止伪语料把 R1 攒成"看起来在积累"。
                        _deg_gap = 0.0
                        _degenerate = True
                        try:
                            _cmw = cand.get("model_weights") if isinstance(cand, dict) else None
                            if isinstance(_cmw, dict) and isinstance(base_weights, dict):
                                _keys = set(_cmw) | set(base_weights)
                                _deg_gap = max(
                                    (
                                        abs(float(_cmw.get(k, 0.0)) - float(base_weights.get(k, 0.0)))
                                        for k in _keys
                                    ),
                                    default=0.0,
                                )
                                _degenerate = _deg_gap < 1e-12
                        except Exception as _dg_e:  # 边界统一捕获异常并记录（含异常对象）
                            logger.warning(f"[M2影子] 退化检测异常(按非退化处置): {_dg_e}")
                            _degenerate = False
                        if _degenerate:
                            logger.warning(
                                f"[M2影子] 卡 {c.get('card_id')} 影子臂≡基线 "
                                f"(max|Δw|={_deg_gap:.3e}, knob={c.get('knob')}, "
                                f"direction_keys={sorted((c.get('direction') or {}).keys())}) "
                                "⇒ 配对差恒 0 无信息量 ⇒ 标记 invalid, 不计入 R1"
                            )
                        _invalid = _fb_hits > 0 or _cf or _degenerate
                        backtest = {
                            "paired_diffs": [float(x) for x in (paired or [])],
                            "n_perm": N_PERM_RUN,
                            "seed": seed,
                            "n": len(paired or []),
                        }
                        if _invalid:
                            _why = []
                            if _fb_hits > 0:
                                _why.append(f"fallback_hits={_fb_hits}")
                            if _cf:
                                _why.append("contract_failure=True")
                            if _degenerate:
                                _why.append(f"degenerate_shadow(max|Δw|={_deg_gap:.1e})")
                            logger.error(
                                f"[M2影子] 卡 {c.get('card_id')} 裁决无效({'; '.join(_why) or 'unknown'}): "
                                "⇒ 本条裁决标记 invalid, 不计入门控语料"
                            )
                            verdict, ev = "INVALID_BACKTEST", {}
                        else:
                            verdict, ev = _gate_adjudicate(backtest)
                        fh.write(
                            _json.dumps(
                                {
                                    "schema_version": "oc.m2_admission_shadow/1.0",
                                    "ts": _dt.now().isoformat(),
                                    "card_id": c.get("card_id"),
                                    "knob": c.get("knob"),
                                    "shadow": True,
                                    "shadow_note": "L0 卡内存副本影子裁决; 绝非生产准入门",
                                    "baseline": baseline,
                                    "baseline_effective": baseline_effective,
                                    "n_paired": backtest["n"],
                                    "backtest_status": "invalid" if _invalid else "ok",
                                    "n_fallback": _fb_hits,
                                    "shadow_arm_degenerate": _degenerate,
                                    "gate_verdict_shadow": verdict,
                                    "paired_diff": ev.get("paired_diff") if isinstance(ev, dict) else None,
                                    "p_perm": ev.get("p_perm") if isinstance(ev, dict) else None,
                                    "fdr_q": ev.get("fdr_q") if isinstance(ev, dict) else None,
                                },
                                ensure_ascii=False,
                                default=str,
                            )
                            + "\n"
                        )
                        if _invalid:
                            n_failed += 1
                        else:
                            n_judged += 1
                        # 【M2 完整版·晋升通道】影子 EDGE + edge_promote=true → 追加晋升新行
                        if (
                            verdict in {"EDGE_DETECTED", "EDGE"}
                            and edge_promote
                            and isinstance(ev, dict)
                            and ev.get("fdr_q") is not None
                        ):
                            try:
                                from src.core.self_learn_guidance.card_ledger import write_card

                                _sp = dict(c)
                                _sp["card_id"] = f"{c.get('card_id')}-sp"
                                _sp["strength"] = "L1_SOFT_BIAS"
                                _sp["gate_verdict"] = "EDGE_DETECTED"
                                _sp["note"] = (
                                    f"shadow-promoted from {c.get('card_id')} "
                                    f"(p_perm={ev.get('p_perm')}, fdr_q={ev.get('fdr_q')}, "
                                    "M2 完整版晋升通道, 原卡零改写)"
                                )
                                write_card(_sp)
                                n_promoted += 1
                                logger.warning(
                                    f"[M2影子] 影子 EDGE 晋升: {_sp['card_id']} "
                                    f"(fdr_q={ev.get('fdr_q')}) → direction_cards 台账新行, "
                                    "下周期由 apply_training_guidance/soft_bias 消费"
                                )
                            except Exception as _sp_e:  # 边界统一捕获异常并记录（含异常对象）
                                logger.warning(f"[M2影子] 晋升写卡失败(非阻断): {_sp_e}")
                    except Exception as card_e:  # 边界统一捕获异常并记录（含异常对象）
                        n_failed += 1
                        logger.warning(f"[M2影子] 卡 {c.get('card_id')} 影子裁决失败(继续下一张): {card_e}")
            logger.info(
                f"✓ 影子准入对照完成: cards_total={len(cards)} attempted={len(_cards_to_run)} "
                f"judged={n_judged} failed={n_failed} promoted={n_promoted} "
                f"budget_skipped={n_skipped_budget} "
                f"baseline={baseline} test_window={test_window} → {ledger_path.name}"
            )
            if n_judged == 0 and n_failed == 0 and n_skipped_budget == 0:
                logger.info("  [M2影子] 全部卡回测样本不足(adjudicate 强制 BELOW_GATE), 属诚实结果")

            result = {
                "n_cards": len(cards),
                "n_attempted": len(_cards_to_run),
                "n_judged": n_judged,
                "n_failed": n_failed,
                "n_promoted": n_promoted,
                "n_budget_skipped": n_skipped_budget,
            }
            self.log_status("方向卡准入影子", "完成", 100)
            if self.workflow_enabled and self.orchestrator:
                try:
                    self.orchestrator.complete_task(task_name, result)
                except Exception as _ct_e:  # 边界统一捕获异常并记录（含异常对象）
                    logger.debug(f"[SWALLOW] workflow complete_task({task_name}) 失败(不影响主链): {_ct_e}")
            return True
        except Exception as e:
            logger.exception(f"方向卡准入影子对照异常(非阻断): {e}")
            self.log_status("方向卡准入影子", "异常(非阻断)", 100)
            if self.workflow_enabled and self.orchestrator:
                self.orchestrator.fail_task(task_name, f"方向卡准入影子对照异常(非阻断): {e}")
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
            except Exception as _rt_e:  # 边界统一捕获异常并记录（含异常对象）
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

                from src.core.learning.experience_replay import (
                    record_prediction,
                    record_prediction_outcome,
                )
                _arch_path = ROOT / "data" / "archive" / "prediction_archive.json"
                if _arch_path.exists():
                    _arch = _json.loads(_arch_path.read_text(encoding="utf-8"))
                    # 【F1 候选-命中同源】预读台账已有预测快照的期号集合，
                    # 供下方"无快照期用 archive 权威候选补快照"判断（避免循环内反复读 jsonl）。
                    _snap_tps: set[int] = set()
                    try:
                        _rp_path = ROOT / "logs" / "experience_replay" / "prediction_records.jsonl"
                        if _rp_path.exists():
                            for _ln in _rp_path.read_text(encoding="utf-8").splitlines():
                                try:
                                    _rj = _json.loads(_ln)
                                except Exception as _je:
                                    # [B-02 静默except加固] 控制流零变更：仍跳过该行，仅补留痕。
                                    # prediction_records.jsonl 是经验回放台账，脏行意味着
                                    # 该期快照永久缺失且无人知晓（直接削弱 F2-2 覆盖率统计），必须可见。
                                    logger.warning(
                                        "[task_reconcile_archive] 回放台账行解析失败(跳过): %r", _je
                                    )
                                    continue
                                if _rj.get("kind") == "prediction" and _rj.get("target_period") is not None:
                                    _snap_tps.add(int(_rj["target_period"]))
                    except Exception as _st:  # 边界统一捕获异常并记录（含异常对象）
                        logger.warning(f"[F1] 预读快照期号失败(则将全部补写): {_st}")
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
                        # ── 影子赛道·Outcome 接线（默认 OFF；未启用任何 site 不生效）──
                        # 开奖后把「前四位全中 Top-5」命中回填到各活跃影子赛道，驱动裁决。
                        # 复用经验回放同一份 _hr（已含每位置 top5_hit），无需额外 Top-K 列表。
                        try:
                            from src.core.analysis import shadow_track_adapters as _sta
                            _shadow_hit = all(
                                _hr[p]["top5_hit"] for p in ("wan", "qian", "bai", "shi")
                            )
                            for _sid in ("direction_arbiter_d2", "regime_exploiter_d5",
                                         "signal_gate", "experiment_runner"):
                                if _sta.is_shadow_enabled(_sid):
                                    _sta.shadow_record_outcome_hit(
                                        _sid, _shadow_hit, period=int(_per)
                                    )
                        except Exception as _se:  # 边界统一捕获异常并记录（含异常对象）
                            logger.debug(f"[shadow] outcome 回填跳过(非阻断): {_se}")
                        # 【F1 候选-命中同源】台账无快照的期，用 archive（权威命中源）候选补写
                        # 预测快照，使行内 per_strategy_topk/per_model_topk 与 hit_results 同一来源，
                        # 消除"冻结候选算不出账上命中"的历史错位。仅补无快照期，防 append 双计。
                        try:
                            if int(_per) not in _snap_tps:
                                _apreds = _rec.get("predictions") or {}
                                _ens_f1 = {
                                    p: ((_apreds.get(p) or {}).get("top_k") or [])
                                    for p in ("wan", "qian", "bai", "shi", "ge")
                                }
                                _pmod_f1 = {
                                    p: ((_apreds.get(p) or {}).get("model_top_k") or {})
                                    for p in ("wan", "qian", "bai", "shi", "ge")
                                }
                                _pc_f1 = None
                                try:
                                    # 【口径修复 2026-09-20】优先 fused_probs（未归一
                                    # top-8 真实概率和）；probabilities 为 top-8 重归一化
                                    # （和恒≈1）作分数退化无区分度。
                                    _sums_f1 = []
                                    for p in ("wan", "qian", "bai", "shi", "ge"):
                                        _fp_f1 = (_apreds.get(p) or {}).get("fused_probs") or []
                                        if len(_fp_f1) >= 10:
                                            _sums_f1.append(
                                                sum(sorted(_fp_f1, reverse=True)[:8])
                                            )
                                        elif (_apreds.get(p) or {}).get("probabilities"):
                                            _sums_f1.append(
                                                sum((_apreds.get(p) or {}).get("probabilities"))
                                            )
                                    if len(_sums_f1) == 5:
                                        _pc_f1 = {
                                            "mean8": round(sum(_sums_f1) / 5, 6),
                                            "min8": round(min(_sums_f1), 6),
                                            "prod8": round(
                                                _sums_f1[0] * _sums_f1[1] * _sums_f1[2]
                                                * _sums_f1[3] * _sums_f1[4], 6
                                            ),
                                        }
                                except Exception as _pce:
                                    # [B-02 静默except加固] 控制流零变更：仍置 _pc_f1=None（不写一致性字段），仅补留痕。
                                    # 该字段是 F4 契约的读数之一，计算失败却不留痕会让
                                    #「字段缺失」与「一致性达标」在下游无法区分。
                                    logger.warning(
                                        "[task_reconcile_archive] 期 %s 一致性字段计算失败(不写 _pc_f1): %r",
                                        _per, _pce,
                                    )
                                    _pc_f1 = None
                                record_prediction(
                                    run_id=f"backfill-{_per}",
                                    cycle=(
                                        str(_rec.get("reconciled_at", ""))[:10]
                                        or now_utc8().strftime("%Y-%m-%d")
                                    ),
                                    target_period=int(_per),
                                    used_features={"source": "archive_reconcile"},
                                    per_strategy_topk={"ensemble": _ens_f1},
                                    per_model_topk=_pmod_f1,
                                    period_confidence=_pc_f1,
                                    extra={"candidate_source": "archive_reconcile"},
                                )
                                _snap_tps.add(int(_per))
                        except Exception as _f1e:  # 边界统一捕获异常并记录（含异常对象）
                            logger.warning(f"[F1] 补快照失败(不影响 outcome 回填): {_f1e}")
                        record_prediction_outcome(
                            target_period=int(_per),
                            actual_outcome=_actual,
                            hit_results=_hr,
                            run_id=f"recon-{_per}",
                            cycle=now_utc8().strftime("%Y-%m-%d"),
                        )
            except Exception as _re:  # 边界统一捕获异常并记录（含异常对象）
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
                except Exception as _ba:  # 边界统一捕获异常并记录（含异常对象）
                    logger.warning(f"  [复盘结论] 生成失败(不影响主链): {_ba}")
            # 【F2-2 覆盖率舱门】对账回填完成后、complete_task 前执行一次（纯读控制面，
            # 不阻断主链；fail-closed 仅关闭学习/调权消费，由 merit_ledger 读取 gate）。
            try:
                from src.core.learning.replay_gate import replay_gate
                _gate = replay_gate(run_logger=logger)
                logger.info(
                    f"  [F2-2 replay_gate] verdict={_gate.get('verdict')} "
                    f"coverage={_gate.get('coverage')} missing={_gate.get('missing')}"
                )
            except Exception as _rg:
                logger.warning(f"  [F2-2 replay_gate] 执行失败(不影响主链): {_rg}")
            if self.workflow_enabled and self.orchestrator:
                try:
                    self.orchestrator.complete_task("reconcile_archive")
                except Exception as _rc_e:  # 边界统一捕获异常并记录（含异常对象）
                    logger.debug(f"[SWALLOW] workflow complete_task(reconcile_archive) 失败(不影响主链): {_rc_e}")
            return True
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            logger.error(f"  [对账归档] 失败(不影响主链): {e}")
            if self.workflow_enabled and self.orchestrator:
                try:
                    self.orchestrator.fail_task("reconcile_archive", str(e))
                except Exception as _rf_e:  # 边界统一捕获异常并记录（含异常对象）
                    logger.debug(f"[SWALLOW] workflow fail_task(reconcile_archive) 失败(不影响主链): {_rf_e}")
            return False

    def _record_send_failure(self, start_time: datetime, error_msg: str, detail: str):
        """记录发送失败信息"""
        self.log_status("发送报告", f"失败: {detail}", 0)
        structured_logger.log_operation_failure(
            StructuredLogger.OPERATION_EMAIL_SEND,
            PL5BaseError(error_msg, original_error=Exception(detail)),
            (now_utc8() - start_time).total_seconds() * 1000,
        )
        self.history_manager.add_task_record(
            "send_report", "FAILED", start_time, now_utc8(), error_msg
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
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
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
            except (TypeError, ValueError) as _fe:
                # [B-02 静默except加固] 控制流零变更：仍返回 str(v)（排版失败不逃逸），仅补留痕。
                # 纯咨询/报告路径的输入不可靠属常态（见 L4192 注释），用 debug 避免逐字段刷屏。
                logger.debug(
                    "[auto_scheduler:L4268 _consult_feature_experiment_verdict] 值 %r 按 %r 格式化失败(回退 str): %r", v, spec, _fe
                )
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
    #  【2026-11-03 学习经验纪要】四步对账链 → 期级经验累积
    # ------------------------------------------------------------------
    def task_learning_digest(self) -> bool:
        """【任务1c】学习经验纪要：按期生成「① 覆盖 → ② 排位 → ③ 参数 → ④ 经验」四步对账。

        位置：reconcile_archive 之后（本期命中已回填），早于 continuous_review。
        产物：logs/learn_digest/experience.jsonl（逐期，机器可读，长期累积）
                logs/learn_digest/DIGEST.md（累积汇总，人类可读）
        只读归档与模型状态，不写任何模型/配置；失败不阻断主链。
        """
        logger.info("=" * 80)
        logger.info("【任务1c】学习经验纪要（四步对账链）")
        logger.info("=" * 80)
        if self.workflow_enabled and self.orchestrator:
            try:
                self.orchestrator.start_task("learning_digest")
            except Exception as _rt_e:  # 边界统一捕获异常并记录（含异常对象）
                logger.debug(
                    f"[SWALLOW] workflow start_task(learning_digest) 失败(不影响主链): {_rt_e}"
                )
        try:
            from scripts.learning_experience_digest import (
                JSONL,
                MD,
                OUT_DIR,
                build_experience,
                render_md,
            )

            rows = build_experience()
            if not rows:
                logger.info("  [经验纪要] 无可对账期，跳过")
                return True

            OUT_DIR.mkdir(parents=True, exist_ok=True)
            with open(JSONL, "w", encoding="utf-8") as f:
                for r in rows:
                    f.write(json.dumps(r, ensure_ascii=False) + "\n")
            MD.write_text(render_md(rows), encoding="utf-8")

            tot = sum(r["step4_lesson"]["hit_count"] for r in rows)
            last = rows[-1]
            logger.info(
                f"  [经验纪要] 期数={len(rows)} 逐位命中率={tot / (len(rows) * 5):.4f} | "
                f"本期 {last['period']} 命中 {last['step4_lesson']['hit_count']}/5 "
                f"覆盖失败={last['step4_lesson']['coverage_fail'] or '无'}"
            )
            miss = sum(len(r["step4_lesson"]["coverage_fail"]) for r in rows)
            logger.info(
                f"  [经验纪要] 累积覆盖失败 {miss} 位次"
                f"({100 * miss / (len(rows) * 5):.2f}%) -> {MD}"
            )
            return True
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[学习经验纪要] 生成失败(不阻断主链): {e}")
            return True

    # ------------------------------------------------------------------
    #  【2026-11-03 信号经验池】未达门信号不判噪声，转入累积观察
    # ------------------------------------------------------------------
    def task_signal_pool(self) -> bool:
        """【任务25】信号经验池：所有未达门信号统一入池累积，不判噪声。

        政策来源：2026-11-03 客户拍板
          「所有的经验信号不再判定为噪声，目的是先让模型进行经验积累，有东西可学，
            在经过长期学习分析得出自主进化。」

        位置：链尾（signal_gate / horizon_drift / direction_arbiter / iid_breakout
              均已落盘状态文件之后）。
        产物：logs/learn_digest/signal_pool.jsonl（按 key 幂等，累积 n_periods）
        ⛔ 只读状态文件：不写任何 models/*.json、不改任何门控判定、不影响预测输出；
           池中信号是否「生效」仍须未来经长期重估（FDR/置换）后放行。
        """
        logger.info("=" * 80)
        logger.info("【任务25】信号经验池（不判噪声 · 累积观察）")
        logger.info("=" * 80)
        if self.workflow_enabled and self.orchestrator:
            try:
                self.orchestrator.start_task("signal_pool")
            except Exception as _rt_e:  # 边界统一捕获异常并记录（含异常对象）
                logger.debug(
                    f"[SWALLOW] workflow start_task(signal_pool) 失败(不影响主链): {_rt_e}"
                )
        try:
            from scripts.signal_pool import harvest, merge_into_pool, summarize

            _latest = None
            try:
                _dv = json.loads((MODELS_DIR / "data_version.json").read_text(encoding="utf-8"))
                _latest = str(_dv.get("latest_period") or "") or None
            except Exception as _dv_e:  # 边界统一捕获异常并记录（含异常对象）
                logger.debug(f"[信号池] data_version 读取失败(用当前日期作期号): {_dv_e}")

            items = harvest(_latest)
            stat = merge_into_pool(items)
            s = summarize()
            logger.info(
                f"  [信号池] 本次采集={len(items)} 新增={stat['added']} "
                f"更新={stat['updated']} 池总量={stat['total']}"
            )
            logger.info(
                f"  [信号池] 按来源={s['by_source']} 累积期数分布={s['n_periods_hist']}"
            )
            return True
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[信号经验池] 失败(不阻断主链): {e}")
            return True

    # ------------------------------------------------------------------
    #  【2026-11-03 模型参数库】MoE 式「按情境稀疏启用参数」
    # ------------------------------------------------------------------
    def task_param_bank(self) -> bool:
        """【任务26】模型参数库：每期把「情境签名 + 训推参数 + 开奖结果」绑成专家记录，
        并在相似情境出现时按 top-k 稀疏启用（不是每期全量调用）。

        客户诉求：像大模型参数库那样，遇到类似情况直接调用相关的一部分参数。

        位置：链尾（signal_pool 之后，各状态文件均已刷新）。
        产物：logs/param_bank/param_bank.jsonl
        ⛔ 第一阶段只入库 + 只产出「启用建议」，不自动改生产参数：
           参数快照自 2026-11-03 起才有，且实测 temperature/shrink 为保序变换
           不改变选号（0/345）⇒ 无证据前自动启用等于在无证据下改生产。
           路由需 ≥MIN_ROUTE_SAMPLES(20) 期带签名专家才会激活。
        """
        logger.info("=" * 80)
        logger.info("【任务26】模型参数库（MoE 式稀疏启用）")
        logger.info("=" * 80)
        if self.workflow_enabled and self.orchestrator:
            try:
                self.orchestrator.start_task("param_bank")
            except Exception as _rt_e:  # 边界统一捕获异常并记录（含异常对象）
                logger.debug(
                    f"[SWALLOW] workflow start_task(param_bank) 失败(不影响主链): {_rt_e}"
                )
        try:
            from scripts.param_bank import (
                activate,
                capture,
                store,
                summarize,
                verify_pending,
            )

            _latest = None
            try:
                _dv = json.loads((MODELS_DIR / "data_version.json").read_text(encoding="utf-8"))
                _latest = str(_dv.get("latest_period") or "") or None
            except Exception as _dv_e:  # 边界统一捕获异常并记录（含异常对象）
                logger.debug(f"[参数库] data_version 读取失败(用当前日期): {_dv_e}")

            # ① 先验收「已开奖」的候选（对账 → 判定 → 晋升/拒绝 + 调整提示）
            v = verify_pending()
            # ② 再采集本期新参数，仅入 candidate（未经对账不进专家库）
            #    param_id 以「本组参数服务的**目标期**」为键（= 最新已开奖期 + 1），
            #    否则下期无法用该期开奖结果对账（用训练期当键会造成参数-结果错配）。
            _target = None
            if _latest:
                try:
                    from src.core.adaptive.period_calendar import compute_next_period

                    _target = compute_next_period(_latest)
                except Exception as _cp_e:  # 边界统一捕获异常并记录（含异常对象）
                    logger.debug(f"[参数库] next_period 计算失败(用 latest 作键): {_cp_e}")
                    _target = _latest
            rec = capture(_target)
            st = store(rec)
            s = summarize()
            logger.info(
                f"  [参数库] 验收: 晋升={v['promoted']} 拒绝={v['rejected']} "
                f"待开奖={v['pending']} ⇒ verified={v['verified_total']} "
                f"rejected={v['rejected_total']} candidate={v['candidate_total']}"
            )
            logger.info(
                f"  [参数库] 本期采集 {st['param_id']}(status={st['status']}) 库总量={st['total']} "
                f"可路由={s['route_ready']}(需 verified+签名>={s['min_route_samples']}, "
                f"当前 {s['with_signature']})"
            )

            act = activate(rec.get("signature") or {})
            if act.get("active"):
                logger.info(
                    f"  [参数库] 稀疏启用 {act['n_active']}/{act['with_signature']} "
                    f"(activation_ratio={act['activation_ratio']}) "
                    f"选中={[p['param_id'] for p in act['picked']]} "
                    f"共识参数={act['consensus_params']}"
                )
            else:
                logger.info(f"  [参数库] 本期不启用: {act.get('reason')}")
            return True
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[模型参数库] 失败(不阻断主链): {e}")
            return True

    # ------------------------------------------------------------------
    #  【V10.8 摘帽改造】闭环自学习 (检验而非假设)
    # ------------------------------------------------------------------
    def task_feedback_learning(self):
        """task_feedback_learning（P0-3 拆分后的薄壳；实现见 src/app/tasks/feedback.py）。"""
        from src.app.tasks.feedback import run_feedback_learning

        return run_feedback_learning(self)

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
                "continuous_review", "SUCCESS", now_utc8(), now_utc8()
            )
            # 【2026-09-19 T-1 修复】补登记任务完成态落账：continuous_review 由
            # _sync_chain_tasks_into_orchestrator_state 补入状态表(仅状态表, 不入 task_order)，
            # 此前处理器只写 history_manager 不回写 orchestrator → workflow_state.json
            # 恒 pending(实测 20260918 周期)。现与 research/signal_gate/horizon 三个
            # sweep 处理器同一落账模式；不在 task_order → complete_task 不触发完成级联。
            if self.workflow_enabled and self.orchestrator:
                try:
                    self.orchestrator.complete_task(
                        "continuous_review",
                        {"new_inferences": st.get("record", {}).get("new_inferences")},
                    )
                except Exception as _ct_e:  # 边界统一捕获异常并记录（含异常对象）
                    logger.debug(
                        f"[SWALLOW] workflow complete_task(continuous_review) 失败(不影响主链): {_ct_e}"
                    )
            return True
        except Exception as e:
            logger.exception(f"[continuous_review] 异常(非阻断): {e}")
            if self.workflow_enabled and self.orchestrator:
                try:
                    self.orchestrator.fail_task(
                        "continuous_review", f"自动化复盘异常(非阻断): {e}"
                    )
                except Exception as _ft_e:  # 边界统一捕获异常并记录（含异常对象）
                    logger.debug(
                        f"[SWALLOW] workflow fail_task(continuous_review) 失败(不影响主链): {_ft_e}"
                    )
            try:
                self.history_manager.add_task_record(
                    "continuous_review", "FAILED", now_utc8(), now_utc8(), str(e)
                )
            except Exception as _rec_e:  # 边界统一捕获异常并记录（含异常对象）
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
            except Exception as _e:  # 边界统一捕获异常并记录（含异常对象）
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
            except Exception as _e:  # 边界统一捕获异常并记录（含异常对象）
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
                "> 概率排位与学习模型配置取自 `data/archive/prediction_archive.json` 与 "
                "`models/best_hyperparams.json` / `models/best_feature_config.json`（权威预测与训练产物）。\n"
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
            except Exception as _e:  # 边界统一捕获异常并记录（含异常对象）
                # [Tier-1] 交叉校验失败仅丢失"数据质量提示"，不阻断
                logger.warning(
                    f"[_emit_period_review] 数据质量交叉校验失败(将缺该提示): {_e}"
                )
            # 【月度成绩单·2026-11】只读统计, 只进复盘报告与日志;
            # 不触碰模型/权重/特征/预测契约(window=verified[-30:] 与 per_position_top8
            # 的下游消费者一律不动), 也不影响上面任何既有 md 章节。
            # 硬规则: 单月数值仅展示, 告警门只看最近 3 个完整月的合并结果(tests/unit/
            # test_monthly_scorecard.py 有反向用例锁死"单月极低不得触发告警")。
            try:
                from src.core.evaluation.monthly_scorecard import (
                    build_scorecard,
                    render_scorecard_md,
                )

                _scorecard = build_scorecard()
                md += render_scorecard_md(_scorecard)
                _sc_gate = _scorecard.get("gate") or {}
                logger.info(
                    "[月度成绩单] status=%s p=%.4f n=%d rate=%.4f",
                    _sc_gate.get("status"),
                    float(_sc_gate.get("p") or 0.0),
                    int(_sc_gate.get("n") or 0),
                    float(_sc_gate.get("rate") or 0.0),
                )
            except Exception as _e:  # 边界统一捕获异常并记录（含异常对象）
                # [Tier-1] 成绩单失败仅丢失该章节, 不阻断主复盘
                logger.warning(
                    f"[_emit_period_review] 月度成绩单生成失败(将缺该章节): {_e}"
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
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[复盘报告] 生成失败(非阻断): {e}")

    def run_full_pipeline(self):
        """运行完整流程 - 增强版，带结构化日志和错误分类"""
        logger.info("\n" + "=" * 80)
        logger.info("开始执行完整自动化流程 (增强错误处理)")
        logger.info("=" * 80)

        structured_logger.log_operation_start(
            StructuredLogger.OPERATION_TASK_SCHEDULE, {"action": "full_pipeline"}
        )
        start_time = now_utc8()

        # 【2026-07-28修复】重入锁：若已有调度实例在跑任务，本次直接中止，避免重叠执行
        if not self._acquire_run_lock():
            logger.error("[RUN-LOCK] 检测到重叠执行，退出本次流水线")
            return

        # 使用完整佐证链（与 setup_schedule 的 custom_tasks 保持一致）
        task_chain = self.custom_tasks
        results = {}
        # 【审计 H7】启动即登记本轮任务清单，避免 task_chain 在状态文件中恒为空。
        self.current_status["task_chain"] = list(task_chain)
        self.current_status["last_run"] = now_utc8().isoformat()
        self.current_status["last_blocked_tasks"] = []
        self.save_current_status()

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
            # 【审计 H2】失败/阻断集合：下游依赖命中即 BLOCKED，绝不静默继续。
            _failed_or_blocked: set[str] = set()
            # 【P1-8】逐任务耗时：以下一个任务的开始时刻作为上一个任务的结束时刻，
            # 可覆盖全部 continue 分支（DEP-GATE/BLOCKED/SKIPPED/no handler），
            # 无需改动循环内四百行既有逻辑。
            _timings: dict[str, float] = {}
            _prev_task: str | None = None
            _prev_start = None
            for task_name in task_chain:
                if _prev_task is not None:
                    _timings[_prev_task] = round(
                        (now_utc8() - _prev_start).total_seconds(), 1
                    )
                _prev_task, _prev_start = task_name, now_utc8()
                if _last_task_slot is not None:
                    _task_slot_release(_last_task_slot)
                    _last_task_slot = None

                # 【审计 H2 2026-10-25】执行前依赖门控。
                _deps = [d for d in self.task_dependencies.get(task_name, []) if d in task_chain]
                _blocked_by = [d for d in _deps if d in _failed_or_blocked]
                if _blocked_by:
                    logger.error(
                        f"[DEP-GATE] 任务 {task_name} 被阻断：上游未成功 {_blocked_by}；"
                        f"标记 BLOCKED，不再执行下游"
                    )
                    results[task_name] = {"status": "BLOCKED", "blocked_by": _blocked_by}
                    _failed_or_blocked.add(task_name)
                    continue
                if (
                    task_name != "data_fetch"
                    and self.workflow_enabled
                    and self.orchestrator
                    and self.orchestrator.get_task_status(task_name) == "completed"
                ):
                    # 【2026-10-05 止血·可观测性】orchestrator.get_task_status() 无周期维度
                    # （src/core/workflow/orchestrator.py 仅按 task_name 读内存 status），
                    # 故原文案「上一轮已完成（当前周期）」名不副实、且会误导值班判定为"任务缺失"。
                    # 真实语义：本周期该任务已被智能依赖编排回调链真实执行完毕。
                    logger.info(
                        f"[续跑] 任务 {task_name} 本周期已由智能依赖编排回调链完成，主链跳过不重跑"
                    )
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
                    _failed_or_blocked.add(task_name)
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
                        _failed_or_blocked.add(task_name)
                        continue

                    success = False
                    if task_name == "data_fetch":
                        success = self.execute_with_retry(self.task_fetch_data, "data_fetch")
                        # 【V10.8 摘帽改造】闭环自学习: data_fetch 后上一期实际开奖已入库,
                        # 此时校验昨日预测 Top-8 命中并跑 walk-forward 边缘检测(非阻断)。
                        try:
                            self.task_feedback_learning()
                        except Exception as _fe:  # 边界统一捕获异常并记录（含异常对象）
                            logger.warning(f"[feedback_learning] 闭环调用异常(非阻断): {_fe}")
                    elif task_name == "evaluation":
                        result = self.execute_with_retry(self.task_evaluate, "evaluation")
                        # 【M-23】改用统一成功判定（原写法把任意元组都判为成功）
                        success = _is_task_success(result)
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
                    logger.exception(f"[未知异常] 任务 {task_name}: {e!s}")
                    results[task_name] = {
                        "status": "FAILED",
                        "error_type": "Unknown",
                        "detail": str(e),
                    }

                # 【审计 H2】把真实失败写入阻断集合，供下游 DEP-GATE 判定。
                if results.get(task_name, {}).get("status") in {"FAILED", "BLOCKED"}:
                    _failed_or_blocked.add(task_name)

                # 【内存优化·分批释放模型】刚结束的任务（含 EnhancedPL5Predictor 多模型栈
                # 与 StrategyEvaluator 的 held-out 预测器）其局部引用已随函数返回不可达，
                # 此处强制 GC 回收，避免模型栈在连续任务间累积抬高内存基线。
                import gc

                gc.collect()

            # 【2026-09-02 P1修复】释放最后一个任务占用的互斥槽位（避免残留影响后续轮次）
            if _last_task_slot is not None:
                _task_slot_release(_last_task_slot)
                _last_task_slot = None

            # 【P1-8】收口最后一个任务的耗时
            if _prev_task is not None:
                _timings[_prev_task] = round((now_utc8() - _prev_start).total_seconds(), 1)

            duration_sec = (now_utc8() - start_time).total_seconds()

            # 【P1-8 + P0-2】逐任务耗时落盘、预算告警、台账缓冲收口（全部非阻断）
            try:
                from src.core.fusion.ledger import flush_all_ledgers

                flush_all_ledgers()
            except Exception as _le:
                logger.warning(f"[ledger] 周期末刷盘失败(非阻断): {_le!r}")
            try:
                atomic_write_json(
                    LOGS_DIR / "cycle_timing.json",
                    {
                        "cycle": now_utc8().date().isoformat(),
                        "generated_at": now_utc8().isoformat(),
                        "total_sec": round(duration_sec, 1),
                        "tasks": _timings,
                    },
                    indent=2,
                )
            except Exception as _te:
                logger.warning(f"[cycle_timing] 落盘失败(非阻断): {_te!r}")

            _budget_sec = int(self.config.get("run_budget_sec", 7200))
            if duration_sec > _budget_sec:
                try:
                    from src.core.monitoring.alert_center import raise_alert

                    raise_alert(
                        "warning",
                        "auto_scheduler_v8",
                        f"周期总耗时 {duration_sec:.0f}s 超预算 {_budget_sec}s；最慢任务: "
                        f"{sorted(_timings.items(), key=lambda x: -x[1])[:3]}",
                        dedup_key=f"cycle_budget:{now_utc8().date().isoformat()}",
                    )
                except Exception as _ae:
                    logger.warning(f"[BUDGET] 告警发送失败(非阻断): {_ae!r}")
            else:
                _slow = {k: v for k, v in _timings.items() if v > _budget_sec * 0.25}
                if _slow:
                    logger.warning(f"[BUDGET] 单任务超过预算 25%: {_slow}")

            # 【2026-09-02 P1配套】由另一执行体（智能依赖编排回调链）完成的任务记为 SKIPPED
            # 但语义上是成功的，必须计入成功数与已执行数，否则主链会被误判为
            # 「total_executed=0 → last_run_success=False」，污染 scheduler_v8_status.json。
            # 【O-20 修复 2026-09-26（依据 recheck_2026258 + 代码审查师独立复核）】
            # 原实现里 success_count 与 total_executed 共用**同一个谓词** _counted_as_done，
            # 二者恒等 ⇒ all_success 退化为 `total_executed > 0` 恒真：
            # 只要有任何任务完成，无论是否存在 FAILED，都会打印
            # 「N/N 成功」+「单次流程执行成功」，并把 last_run_success 写成 True。
            # 即：FAILED 任务被排除在分母之外，「本轮是否成功」的判定恒为假阳性。
            # 修正：分母改为「本轮产出结果的全部任务」len(results)；分子为其中判定完成者。
            # SKIPPED 一律视为良性跳过（TASK-MUTEX 续跑语义）计入分子；
            # FAILED 及其它异常状态计入分母但不计入分子 → 出现真实失败时如实为 False。
            # ⚠️【2026-10-05 更正】「SKIPPED 一律良性」不成立：reason=task_slot_timeout
            # 是「等待槽位 6h 未执行」的真实异常。
            # 【2026-10-05 根治 A·默认关闭】SKIPPED 的 reason 分三类：
            #   良性：already_completed_in_current_cycle / completed_by_other_executor
            #   异常：task_slot_timeout（6h 未执行）
            #   缺陷：no handler（生产不可达，启动自检 :565-570 会 raise，仅作防御）
            # 开关 PL5_TASK_TIMEOUT_BLOCKS_SUCCESS=1 时异常 reason 不再计入成功分子
            # ⇒ all_success=False ⇒ 不刷写 last_successful_run ⇒ guard/sentinel 恢复重拉。
            # ⚠️ 默认 0（行为与历史完全一致）：开启后与 pl5_guard.py:343 MAX_RESTARTS
            # 重启配额有交互——任务只是慢而非坏时会频繁重拉、白耗配额甚至撞日上限。
            # 故默认关闭，由人工评估后灰度开启。
            _SKIPPED_ABNORMAL_REASONS = frozenset({"task_slot_timeout", "no handler"})

            def _timeout_blocks_success() -> bool:
                """根治开关：异常 SKIPPED 是否阻断 all_success。默认关闭。"""

                raw = os.environ.get("PL5_TASK_TIMEOUT_BLOCKS_SUCCESS", "0").strip().lower()
                return raw in ("1", "true", "yes", "on")

            _timeout_blocks = _timeout_blocks_success()

            def _counted_as_done(r):
                """嵌套判定：SUCCESS / SUCCESS_WITH_WARNING / SKIPPED(良性跳过) 计为已完成。"""

                st = r.get("status")
                if st in ("SUCCESS", "SUCCESS_WITH_WARNING"):
                    return True
                if st == "SKIPPED":
                    if _timeout_blocks and r.get("reason") in _SKIPPED_ABNORMAL_REASONS:
                        return False
                    return True
                return False

            success_count = sum(1 for r in results.values() if _counted_as_done(r))
            total_executed = len(results)

            # 【修复D2】仅当全部任务成功才记为"成功运行"；失败/部分失败轮次如实记录，
            # 避免 scheduler_v8_status.json 误报成功（历史缺陷：失败轮次也被记为成功）。
            all_success = total_executed > 0 and success_count == total_executed
            self.current_status["last_run_at"] = now_utc8().isoformat()
            self.current_status["last_run_success"] = bool(all_success)
            self.current_status["last_run_success_count"] = success_count
            self.current_status["last_run_total"] = total_executed
            failed_tasks = [k for k, v in results.items() if v.get("status") == "FAILED"]
            blocked_tasks = [k for k, v in results.items() if v.get("status") == "BLOCKED"]
            # 【2026-10-05 止血·SEV3 缺陷A】reason=task_slot_timeout 语义是「本任务等待执行槽位
            # 6h 未获执行」，绝非良性跳过。原实现下它被 _counted_as_done 与良性 SKIPPED 一视同仁
            # 计入成功分子 → all_success 为真 → 刷写 last_successful_run →
            # L1 monitor/pl5_guard.py 与 L2 monitor/cycle_sentinel.py 经
            # pl5_proc_utils.today_cycle_done()（输入只有 last_successful_run 一个字段）
            # 判定「本周期已完成」而整晚不再重拉 ⇒ 静默失效且事后不可发现。
            # 本步仅补**可观测性**记账：并入 last_failed_tasks（触发
            # scripts/run_history_persistence_check.py 的 L1-1b 告警）+ 独立字段
            # last_timeout_tasks（便于程序化读取）。**仍计入 success_count**
            # ⇒ guard / sentinel / last_run_success 行为零变更。
            # 是否让超时阻断 all_success 属根治步（与 guard MAX_RESTARTS 配额有交互），另立。
            timeout_tasks = [
                k for k, v in results.items() if v.get("reason") == "task_slot_timeout"
            ]
            failed_tasks = failed_tasks + timeout_tasks + blocked_tasks
            self.current_status["last_failed_tasks"] = failed_tasks
            self.current_status["last_timeout_tasks"] = timeout_tasks
            self.current_status["last_blocked_tasks"] = blocked_tasks
            if all_success:
                self.current_status["last_successful_run"] = now_utc8().isoformat()
            self.save_current_status()

            if blocked_tasks:
                # 【审计 H2】阻断是“未执行”而非“执行失败”，必须独立告警，避免静默漏交付。
                try:
                    self.send_alert(
                        "依赖门控",
                        "任务因上游失败被阻断: " + ", ".join(blocked_tasks),
                    )
                except Exception as _alert_e:  # 边界统一捕获异常并记录（含异常对象）
                    logger.warning(f"[DEP-GATE] 阻断告警发送失败(非阻断): {_alert_e!r}")

            structured_logger.log_operation_success(
                StructuredLogger.OPERATION_TASK_SCHEDULE,
                duration_sec * 1000,
                {
                    "total_tasks": len(task_chain),
                    "success_count": success_count,
                    "total_executed": total_executed,
                    "duration_seconds": round(duration_sec, 2),
                    # 【2026-10-05 止血·可观测性】原实现只输出 status，reason 被丢弃 ⇒
                    # 「良性跳过 / 回调链已完成 / 槽位超时 6h 未执行」三种互斥语义在汇总里不可区分。
                    # 带 reason 落盘，格式为 "STATUS:reason"（无 reason 时仍为裸 status，
                    # 保证既有 grep 'SKIPPED' 口径不受影响）。
                    "task_results": {
                        k: (v["status"] if not v.get("reason") else f"{v['status']}:{v['reason']}")
                        for k, v in results.items()
                    },
                },
            )

            logger.info("\n" + "=" * 80)
            # 【2026-10-05 修复】原「N/N 成功」口径混淆：分母是任务总数而非成功数，
            # 且把「回调链已完成」与「真跳过」并列计入 ⇒ 值班无法从这一行判断本轮是否健康
            # （本次已实际消耗一整轮事故分诊）。改为三态显式分解。
            _n_executed = sum(
                1
                for v in results.values()
                if v.get("status") in ("SUCCESS", "SUCCESS_WITH_WARNING")
            )
            _n_reused = sum(
                1
                for v in results.values()
                if v.get("reason")
                in ("already_completed_in_current_cycle", "completed_by_other_executor")
            )
            _n_failed = sum(1 for v in results.values() if v.get("status") == "FAILED")
            _n_blocked = sum(1 for v in results.values() if v.get("status") == "BLOCKED")
            logger.info(
                f"完整流程执行完毕: {success_count}/{total_executed} 完成, 耗时 {duration_sec:.1f}s"
                f"（主链执行 {_n_executed} / 复用回调链结果 {_n_reused} / "
                f"未执行(槽位超时) {len(timeout_tasks)} / 失败 {_n_failed} / "
                f"依赖阻断 {_n_blocked}）"
            )
            if _timeout_blocks:
                logger.warning(
                    "[TASK-TIMEOUT] 根治开关 PL5_TASK_TIMEOUT_BLOCKS_SUCCESS=1 已启用："
                    "槽位超时任务不计入成功数，可阻断 all_success（注意 guard MAX_RESTARTS 配额消耗）"
                )
            for task_name, result in results.items():
                reason = result.get("reason")
                status_icon = (
                    "✓"
                    if result.get("status") in ("SUCCESS", "SUCCESS_WITH_WARNING")
                    else "↷" if result.get("status") == "SKIPPED" else "✗"
                )
                logger.info(
                    f"  {status_icon} {task_name}: {result['status']}"
                    + (f" ({reason})" if reason else "")
                )
            if timeout_tasks:
                # 超时任务不入 success_count 的阻断判定（根治步另立），但必须留 ERROR 级硬证据，
                # 否则本类故障在日志里零 ERROR、完全静默。
                logger.error(
                    f"[TASK-TIMEOUT] 本轮 {len(timeout_tasks)} 个任务等待执行槽位超时(6h)未执行: "
                    f"{timeout_tasks}；已计入 last_failed_tasks，但按止血步仍计入成功数，"
                    f"需人工确认是否重拉"
                )
            logger.info("=" * 80)

            # 【2026-08-24 修复·进程退出保障】主链完成后必须释放 joblib/loky 的
            # 进程池管理线程(ExecutorManagerThread/QueueFeederThread 均为非 daemon)，
            # 否则即便主线程已 return，解释器也会因非 daemon 线程存活而拒绝退出，
            # 导致 `schedule --once` 进程(如 pl5_daily.py)永久挂起、持续占用内存。
            # 此处显式 shutdown 可复用执行器，避免进程泄漏。
            try:
                from joblib.externals.loky import get_reusable_executor

                get_reusable_executor().shutdown(wait=False)
            except Exception as _loky_err:  # 边界统一捕获异常并记录（含异常对象）
                logger.debug(f"[进程清理] loky 执行器关闭跳过(非致命): {_loky_err}")

            # 【审计 H8】成功任务自动恢复同名调度告警（闭环）。
            try:
                from src.core.monitoring.alert_center import resolve_alert

                for _t, _r in results.items():
                    if _r.get("status") in ("SUCCESS", "SUCCESS_WITH_WARNING"):
                        resolve_alert("scheduler", dedup_key=_t, reason="task success")
            except Exception as _ar_e:  # 边界统一捕获异常并记录（含异常对象）
                logger.warning(f"[alert_center] 告警恢复失败(非阻断): {_ar_e!r}")

            # 【审计 H7】主链结束时统一裁决周期终态（completed/failed + end_time）。
            if self.workflow_enabled and self.orchestrator:
                try:
                    self.orchestrator.finalize_cycle(results)
                except Exception as _fin_e:  # 边界统一捕获异常并记录（含异常对象）
                    logger.warning(f"[finalize_cycle] 周期终态裁决失败(非阻断): {_fin_e!r}")

            return success_count == total_executed

        except Exception as e:
            duration_sec = (now_utc8() - start_time).total_seconds()
            structured_logger.log_operation_failure(
                StructuredLogger.OPERATION_TASK_SCHEDULE,
                PL5BaseError(f"Pipeline execution error: {e}", original_error=e),
                duration_sec * 1000,
            )
            logger.exception(f"流程执行异常: {e!s}")
            if self.workflow_enabled and self.orchestrator:
                try:
                    self.orchestrator.finalize_cycle(results)
                except Exception as _fin_e:  # 边界统一捕获异常并记录（含异常对象）
                    logger.warning(f"[finalize_cycle] 异常路径终态裁决失败(非阻断): {_fin_e!r}")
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
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[freshness] 评估失败(非阻断，按 FRESH): {e}")
            return FRESH

    def task_final_prediction(self):
        """task_final_prediction（P0-3 拆分后的薄壳；实现见 src/app/tasks/prediction.py）。"""
        from src.app.tasks.prediction import run_final_prediction

        return run_final_prediction(self)

    def task_final_prediction_verification(self):
        """验证最终预测结果"""
        logger.info("=" * 80)
        logger.info("【任务12】验证最终预测结果")
        logger.info("=" * 80)
        self.log_status("预测验证", "开始执行", 0)

        start_time = now_utc8()
        task_name = "final_prediction_verification"

        if self.workflow_enabled and self.orchestrator:
            self.orchestrator.start_task(task_name)

        try:
            from src.core.data.collector import PL5DataCollector
            from src.core.features.engineer import FeatureEngineer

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
                "verification_time": now_utc8().isoformat(),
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
                "final_prediction_verification", "SUCCESS", start_time, now_utc8()
            )
            return True
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            error_msg = f"最终预测验证失败: {e!s}"
            logger.error(error_msg)
            self.log_status("预测验证", f"失败: {e!s}", 0)

            if self.workflow_enabled and self.orchestrator:
                self.orchestrator.fail_task(task_name, error_msg)

            self.history_manager.add_task_record(
                "final_prediction_verification", "FAILED", start_time, now_utc8(), error_msg
            )
            return False

    def task_pre_sale_prediction(self):
        """售前最终预测（停售前1小时）"""
        logger.info("=" * 80)
        logger.info("【任务13】售前最终预测")
        logger.info("=" * 80)
        self.log_status("售前预测", "开始执行", 0)

        start_time = now_utc8()
        task_name = "pre_sale_prediction"

        if self.workflow_enabled and self.orchestrator:
            self.orchestrator.start_task(task_name)

        try:
            from src.core.data.collector import PL5DataCollector
            from src.core.features.engineer import FeatureEngineer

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
            except Exception as _fe:  # 边界统一捕获异常并记录（含异常对象）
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
            # 【T14·P1】推理侧有界软偏置：经 predict() 显式传参（默认 OFF → None，零改动）
            try:
                from src.core.self_learn_guidance.guidance_bridge import soft_bias_for_inference

                _bias_mw, _bias_em = soft_bias_for_inference()
            except Exception as _e:  # 边界统一捕获异常并记录（含异常对象）
                logger.debug(f"[guidance] 软偏置取参失败(忽略, 走基线): {_e}")
                _bias_mw, _bias_em = None, None
            pre_sale_prediction = predictor.predict(
                test_features, recent_original_data, top_k=8, feature_names=feature_cols,
                model_weights=_bias_mw, ensemble_method_override=_bias_em,
            )

            # 【2026-08-27 HIGH-3】契约失败(特征失配→均匀回退)必须显性失败，
            # 绝不保存/发送废预测给客户（final_prediction 已有同款检查，pre_sale 此前缺失）。
            if getattr(predictor, "contract_failure", False):
                try:
                    from src.core.models.enhanced_predictor import (
                        FeatureContractError as _FCE,
                    )
                except Exception as _ice:  # 边界统一捕获全部异常（兜底）
                    # [B-02 静默except加固] 控制流零变更：仍退化为 RuntimeError 上抛，仅补留痕。
                    # 同 final_prediction：售前预测的契约失败必须显性失败（禁止发送废预测），
                    # 异常类不可用属导入链损坏，必须可见。
                    logger.warning(
                        "[task_pre_sale_prediction] FeatureContractError 导入失败"
                        "(降级为 RuntimeError 上抛): %r", _ice,
                    )
                    _FCE = RuntimeError
                raise _FCE(
                    "特征契约失败：售前预测已回退均匀分布，禁止保存/发送给客户"
                )

            # 保存售前预测结果
            pre_sale_info = {
                "pre_sale_time": now_utc8().isoformat(),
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

            # 【C5 影子确定性自检】同周期 final vs pre_sale 双独立推理 top_k 比对，
            # 结果落盘 health/determinism_check.json；不一致仅 WARN，非阻断。
            self._determinism_shadow_check(pre_sale_info)

            self.log_status("售前预测", "完成", 100)

            if self.workflow_enabled and self.orchestrator:
                self.orchestrator.complete_task(task_name, pre_sale_info)

            self.history_manager.add_task_record(
                "pre_sale_prediction", "SUCCESS", start_time, now_utc8()
            )
            return True
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            error_msg = f"售前最终预测失败: {e!s}"
            logger.error(error_msg)
            self.log_status("售前预测", f"失败: {e!s}", 0)

            if self.workflow_enabled and self.orchestrator:
                self.orchestrator.fail_task(task_name, error_msg)

            self.history_manager.add_task_record(
                "pre_sale_prediction", "FAILED", start_time, now_utc8(), error_msg
            )
            return False

    def _determinism_shadow_check(self, pre_sale_info: dict) -> None:
        """【C5 影子确定性自检】final_prediction vs pre_sale_prediction 双独立推理比对。

        背景（docs/audit/计算矩阵精度与稳定性排查_20260920.md）：
        - 两份预测来自同周期两次独立 predict()（间隔数分钟），dropout 已修、融合链
          确定性，理论上必须逐位 top_k 完全一致。
        - 结果落盘 health/determinism_check.json（含 5 位置明细与历史留痕），
          不一致仅 WARN 不阻断 —— 把"静默漂移"变成"可观测告警"。
        - 永不抛异常：自检任何失败都不影响售前预测主流程。
        """
        try:
            final_path = LOGS_DIR / "final_prediction.json"
            if not final_path.exists():
                logger.debug("[C5 自检] final_prediction.json 不存在，跳过确定性比对")
                return
            final_info = json.loads(final_path.read_text(encoding="utf-8"))
            final_preds = final_info.get("predictions") or {}
            pre_preds = pre_sale_info.get("pre_sale_predictions") or {}
            positions = ("wan", "qian", "bai", "shi", "ge")
            per_pos = {}
            n_match = 0
            n_set_match = 0
            max_dp_all: float | None = None
            for pos in positions:
                tk_f = [int(x) for x in ((final_preds.get(pos) or {}).get("top_k") or [])]
                tk_p = [int(x) for x in ((pre_preds.get(pos) or {}).get("top_k") or [])]
                same = bool(tk_f) and tk_f == tk_p
                n_match += int(same)
                # 【O-42 可观测性·2026-10-07】区分「集合一致仅排序 churn」与「集合不一致」，
                # 并量化两次推理 fused_probs 的最大绝对偏差 —— 便于值班一眼判断是
                # 排序抖动(集合未变, 对 8 码交付无影响) 还是真的换了号。
                # 判定阈值**不变**（仍要求五位置有序 top_k 全等才记 match=True），
                # 仅增加证据字段，不弱化任何告警。
                set_same = bool(tk_f) and set(tk_f) == set(tk_p)
                n_set_match += int(set_same)
                max_dp = None
                pf = (final_preds.get(pos) or {}).get("fused_probs") or []
                pp = (pre_preds.get(pos) or {}).get("fused_probs") or []
                if len(pf) == len(pp) and len(pf) > 0:
                    max_dp = max(abs(float(a) - float(b)) for a, b in zip(pf, pp))
                    max_dp_all = max_dp if max_dp_all is None else max(max_dp_all, max_dp)
                per_pos[pos] = {
                    "match": same,
                    "set_match": set_same,
                    "max_abs_dp": max_dp,
                    "final": tk_f,
                    "pre_sale": tk_p,
                }
            match_all = n_match == len(positions)
            record = {
                "updated_at": now_utc8().isoformat(),
                "next_period": pre_sale_info.get("next_period"),
                "match": match_all,
                "n_matched_positions": n_match,
                "n_set_matched_positions": n_set_match,
                "max_abs_dp": max_dp_all,
                "per_position": per_pos,
                "note": (
                    "C5 影子确定性自检：同周期 final vs pre_sale 双独立推理 top_k 比对"
                    "（match=有序全等；set_match=集合相同仅排序 churn；"
                    "max_abs_dp=两次推理 fused_probs 最大绝对偏差）"
                ),
            }
            try:
                _health_dir = Path(__file__).resolve().parent.parent.parent / "health"
                _health_dir.mkdir(parents=True, exist_ok=True)
                (_health_dir / "determinism_check.json").write_text(
                    json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8"
                )
            except Exception as _he:  # 边界统一捕获异常并记录（含异常对象）
                logger.warning(f"[C5 自检] health 落盘失败(非阻断): {_he}")
            if match_all:
                logger.info(
                    f"[C5 自检] 确定性影子比对通过: 双推理五位置 top_k 一致 (期 {record['next_period']})"
                )
            else:
                logger.warning(
                    f"[C5 自检] 确定性影子比对不一致: 仅 {n_match}/5 位置 top_k 一致 "
                    f"(集合相同仅排序 churn {n_set_match}/5, 两次推理 max|Δp|="
                    f"{'NA' if max_dp_all is None else format(max_dp_all, '.3e')}) "
                    f"(期 {record['next_period']}) —— 详见 health/determinism_check.json"
                )
        except Exception as _de:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[C5 自检] 执行失败(非阻断): {_de}")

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
        except TypeError as _te:
            # [B-02 静默except加固] 控制流零变更：仍返回 False（判为不一致 ⇒ 调用方重训），仅补留痕。
            # 影响面大：False 会触发 _ensure_model_ready 重训（数十分钟级），
            # 而「为何不一致」此前无从追溯；此分支极罕见（特征列含不可哈希元素），warning 不刷屏。
            logger.warning(
                "[auto_scheduler:L6268 _feature_set_consistent] 特征列集合比较失败"
                "(按不一致处理 ⇒ 将触发重训): %r", _te,
            )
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
                try:
                    predictor.save_models()
                except Exception as e:  # 【O-25 P2 D1】含 ModelSaveError；内存中模型本周期仍
                    # 可用——保存失败不得让 1h 训练白跑（20260821/20260830 两次断号的
                    # 直接原因即 save_models 抛 ModelSaveError → 异常上播中断预测链）。
                    # 代价=训练成果延后一周期（下周期即时重训），换本周期预测链不中断。
                    logger.warning(
                        f"[{task_label}][熔断] 模型保存失败，降级用内存模型继续: {e}"
                    )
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
            try:
                predictor.save_models()
            except Exception as e:  # 【O-25 P2 D1】同上：保存失败降级用内存模型继续
                logger.warning(
                    f"[{task_label}][熔断] 模型保存失败，降级用内存模型继续: {e}"
                )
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

        start_time = now_utc8()

        if self.workflow_enabled and self.orchestrator:
            self.orchestrator.start_task(task_name)

        try:
            from src.core.data.collector import PL5DataCollector
            from src.core.features.engineer import FeatureEngineer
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
                logger.info("  最佳策略: 未知")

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
                "verification_time": now_utc8().isoformat(),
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
                except Exception as _ce:  # 边界统一捕获异常并记录（含异常对象）
                    logger.warning(f"[佐证共识] 计算失败(非致命): {_ce}")

            self.log_status(round_name, "完成", 100)

            if self.workflow_enabled and self.orchestrator:
                self.orchestrator.complete_task(task_name, verification_info)

            self.history_manager.add_task_record(task_name, "SUCCESS", start_time, now_utc8())
            return True
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            error_msg = f"{round_name}失败: {e!s}"
            logger.error(error_msg)
            self.log_status(round_name, f"失败: {e!s}", 0)

            if self.workflow_enabled and self.orchestrator:
                self.orchestrator.fail_task(task_name, error_msg)

            self.history_manager.add_task_record(
                task_name, "FAILED", start_time, now_utc8(), error_msg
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
          - 逐位 agreement_level 与整体 verdict（诚实表述：高共识=稳健，低=与 i.i.d. 检验
            基线一致、未显出可拒绝 i.i.d. 的证据；Top-8≈0.80 为效验基线而非推理硬顶）。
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
                except Exception as _e:  # 边界统一捕获异常并记录（含异常对象）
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
                "三轮分歧较大（与 i.i.d. 检验基线一致：未显出可拒绝 i.i.d. 的证据；"
                "Top-8≈0.80 为效验基线而非推理硬顶），"
                "共识位方可谨慎参考、勿对分歧位重仓"
                if overall == "low"
                else "三轮部分一致，以 consensus_top10 稳健排序为准"
            )
        )
        summary = {
            "generated_at": now_utc8().isoformat(),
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
    #  闸门（多数窗口共识）与差值门槛（抗噪声），与科研平台四重门「未达准入门即不提权」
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
        # 【2026-09-25 O-13 方案B1·客户全权授权】margin_robust 语义升级：与上方 (wins, mean)
        # 字典序选择规则对齐——wins 严格胜出即视为差值稳健；wins 并列时才回退到均值差 >= eps。
        # 修复 winner 靠 wins 胜出时 margin<0 导致生产注入门槛恒拒的问题（09-24 实测
        # margin=-0.0127），落地 2026-08-29 客户「默认启用多尺度融合」决策至 100% 周期。
        margin_robust = winner["wins"] > runner["wins"] or (
            winner["wins"] == runner["wins"] and margin >= eps
        )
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
        except Exception as e:  # 融合失败绝不影响主链  # 边界统一捕获异常并记录（含异常对象）
            logger.debug(f"[多尺度融合] 融合失败，回退单一稳健选择: {e}")
            return None

    def _get_deep_strategy_test_windows(self):
        """【2026-09-25 O-5 方案A·客户全权授权】deep_strategy 测试窗口配置化。

        从 scheduler_config_v8.json 读取键 `deep_strategy_test_windows`（list[int]）。
        合法性校验：非空 list、长度>=2、元素均为正整数（bool 除外）。
        缺失/非法时回退默认 [15, 25, 35]（3 窗均匀分布）并打 INFO。
        min_wins=(n+1)//2 与 n_windows>=2 门槛均随 n 自适应（n=3 → min_wins=2）。
        """
        default_windows = [15, 25, 35]
        raw = (getattr(self, "config", None) or {}).get("deep_strategy_test_windows")
        valid = (
            isinstance(raw, list)
            and len(raw) >= 2
            and all(
                isinstance(w, int) and not isinstance(w, bool) and w > 0 for w in raw
            )
        )
        if valid:
            windows = [int(w) for w in raw]
            logger.info(f"[深度策略优化] 使用配置测试窗口: {windows}")
            return windows
        logger.info(
            f"[深度策略优化] 配置 deep_strategy_test_windows 缺失或非法({raw!r})，"
            f"回退默认 {default_windows}"
        )
        return list(default_windows)

    def task_deep_strategy_optimization(self):
        """深度策略优化（跨窗口稳健选择 + 多尺度融合）"""
        logger.info("=" * 80)
        logger.info("【任务9】深度策略优化（跨窗口稳健选择）")
        logger.info("=" * 80)
        self.log_status("深度策略优化", "开始执行", 0)

        start_time = now_utc8()
        task_name = "deep_strategy_optimization"

        if self.workflow_enabled and self.orchestrator:
            self.orchestrator.start_task(task_name)

        try:
            from src.core.self_learning import SelfLearningSystem
            from src.core.strategy_evaluator import StrategyEvaluator

            evaluator = StrategyEvaluator()
            SelfLearningSystem()

            # 使用多个测试窗口进行深度优化
            # 【2026-09-25 O-5 方案A·客户全权授权】测试窗口配置化：从
            # scheduler_config_v8.json 读 `deep_strategy_test_windows`，默认
            # [15, 25, 35]（3 窗均匀分布）。原 5 窗硬编码每周期固定多耗约 60min
            # （每窗口约 30min，重复加载特征）；配置缺失/非法时回退默认并打 INFO。
            test_windows = self._get_deep_strategy_test_windows()
            all_results = []

            # 【O-25 P2 D3·2026-09-28】任务9窗口总预算（第二道保险，O-5 方案A 5→3
            # 之外的保险丝）：每完成一个窗口检查总耗时，超预算则停止后续窗口，
            # 用已完成窗口走跨窗口稳健选择（_select_strategy_cross_window）。
            # 旋钮 deep_strategy_budget_min（分钟，默认 90），config 缺失/非法回退默认。
            _default_budget = 90
            _raw_budget = (getattr(self, "config", None) or {}).get(
                "deep_strategy_budget_min"
            )
            try:
                _budget_min = int(_raw_budget) if _raw_budget is not None else _default_budget
                if _budget_min <= 0:
                    _budget_min = _default_budget
            except (TypeError, ValueError) as _be:
                # [B-02 静默except加固] 控制流零变更：仍回退默认 90 分钟预算，仅补留痕。
                # 配置值非数值会让深度策略的耗时保险丝按默认值运行而无人知晓 ⇒ 必须可见。
                logger.warning(
                    "[task_deep_strategy_optimization] deep_strategy_budget_min=%r 非法"
                    "(回退默认 %s 分钟): %r", _raw_budget, _default_budget, _be,
                )
                _budget_min = _default_budget
            _task_deadline = now_utc8() + timedelta(minutes=_budget_min)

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

                # [N-1 方案A · 2026-09-22] 原 ``time.sleep(30)`` 窗口间隔已移除。
                # 该等待不承担任何语义：评估器内部心跳 + 上方窗口级心跳已保证日志推进，
                # 看门狗不会误判；却固定吃掉 4×30s（每周期约 2 分钟）。
                # deep_strategy 耗时主体是「每窗口重复加载特征」（约 38 次/窗口），
                # 与窗口期数无关，属方案 C（跨窗口共享特征缓存）范围，须单独立项。

                # 【O-25 P2 D3】窗口完成后检查任务总预算；至少保留 1 个已完成窗口
                # 供跨窗口选择。超预算截断后续窗口不视为失败。
                if now_utc8() > _task_deadline:
                    # 【告警分级 2026-09-29 复检】预算耗尽有「截断」与「未截断」两种语义，
                    # 必须分开记：
                    #   - 截断（i+1 < 计划窗口数）：真有窗口被丢弃 → WARNING（设计告警）；
                    #   - 未截断（i+1 == 计划窗口数）：break 发生在循环末尾，对
                    #     all_results / _select_strategy_cross_window 零影响，
                    #     只是「预算 < 计划窗口总耗时」的阈值滞后噪声 → 降 INFO。
                    # 实测（09-28 周期）：3 窗 × ~32.6min = 97.8min > 默认 90min 预算，
                    # 每轮必然命中未截断分支并产生空转 WARNING。本改动零数值改动，
                    # 仅改变日志级别与措辞，熔断/break 行为一字未动。
                    _planned = len(test_windows)
                    _truncated = (i + 1) < _planned
                    _msg = (
                        f"[O-25 P2][熔断] 任务9总耗时超预算({_budget_min}min)，"
                        f"已完成 {i + 1}/{_planned} 个窗口，"
                        f"{'停止后续窗口' if _truncated else '（全部计划窗口已完成，无窗口被截断）'}"
                    )
                    if _truncated:
                        logger.warning(_msg)
                    else:
                        logger.info(_msg)
                    break

            # 【2026-08-17 改进】跨窗口稳健选择：不再 cherry-pick 单窗口最高分胜者，
            # 改为「策略×窗口」得分矩阵 → 一致胜出（胜出次数优先、跨窗口均值兜底），
            # 并设多数窗口共识闸门与差值噪声门槛。详见 _select_strategy_cross_window。
            # 【O-25 P2 D3】第二参数传**实际完成**的窗口列表（而非计划列表）：
            # 熔断截断后 min_wins=⌈n/2⌉ 随已完成数自适应（n=1 → 1），避免
            # "要求 2 窗共识却只有 1 窗数据"导致静默退化到均值兜底。
            selection = self._select_strategy_cross_window(
                all_results, [rd["window"] for rd in all_results] or test_windows
            )
            best_strategy_name = selection["best_strategy_name"]
            best_score = selection["best_score"]
            logger.info(
                f"\n🏆 深度优化完成（跨窗口稳健选择），最佳策略: {best_strategy_name}, "
                f"跨窗口均值得分: {best_score:.4f}, 一致胜出窗口数: {selection['wins']}, "
                f"稳健: {selection['robust']}, 差值稳健: {selection['margin_robust']}"
            )

            # 保存深度策略优化结果（含完整跨窗口证据，不再丢弃窗口信息）
            deep_optimization_info = {
                "optimization_time": now_utc8().isoformat(),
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
            atomic_write_json(deep_optimization_path, deep_optimization_info)

            # 【2026-09-25 只读影子】门槛 B1 判据对照：额外记录「若采用 B1 本周期是否
            # 会通过」，供后续 >=3 周期对照。纯影子，不参与生产决策。
            self._run_strategy_gate_b1_shadow()

            self.log_status("深度策略优化", "完成", 100)
            logger.info("✓ 深度策略优化完成（四次佐证）")

            if self.workflow_enabled and self.orchestrator:
                self.orchestrator.complete_task(task_name, deep_optimization_info)

            self.history_manager.add_task_record(
                "deep_strategy_optimization", "SUCCESS", start_time, now_utc8()
            )
            return True
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            error_msg = f"深度策略优化失败: {e!s}"
            logger.error(error_msg)
            self.log_status("深度策略优化", f"失败: {e!s}", 0)

            if self.workflow_enabled and self.orchestrator:
                self.orchestrator.fail_task(task_name, error_msg)

            self.history_manager.add_task_record(
                "deep_strategy_optimization", "FAILED", start_time, now_utc8(), error_msg
            )
            return False

    def task_prediction_preview(self):
        """预测结果预生成（五次佐证）"""
        logger.info("=" * 80)
        logger.info("【任务10】预测结果预生成（五次佐证）")
        logger.info("=" * 80)
        self.log_status("预测预生成", "开始执行", 0)

        start_time = now_utc8()
        task_name = "prediction_preview"

        if self.workflow_enabled and self.orchestrator:
            self.orchestrator.start_task(task_name)

        try:
            from src.core.data.collector import PL5DataCollector
            from src.core.features.engineer import FeatureEngineer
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
            except Exception as _fe:  # 边界统一捕获异常并记录（含异常对象）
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
            # 【T14·P1】推理侧有界软偏置：经 predict() 显式传参（默认 OFF → None，零改动）
            try:
                from src.core.self_learn_guidance.guidance_bridge import soft_bias_for_inference

                _bias_mw, _bias_em = soft_bias_for_inference()
            except Exception as _e:  # 边界统一捕获异常并记录（含异常对象）
                logger.debug(f"[guidance] 软偏置取参失败(忽略, 走基线): {_e}")
                _bias_mw, _bias_em = None, None
            preview_prediction = predictor.predict(
                test_features, recent_data, top_k=8, feature_names=feature_cols,
                model_weights=_bias_mw, ensemble_method_override=_bias_em,
            )

            # 【SG-18·P0】prediction_preview 补 contract_failure 拦截：
            # 与 final(:4997)/pre_sale(:5421) 同构检查；命中时**不写 preview 产物、不记成功**，
            # 告警并标记该步降级（非阻断主链，与 final/pre_sale 的硬失败不同）。
            if getattr(predictor, "contract_failure", False):
                logger.warning(
                    "特征契约失败（prediction_preview）：预测已回退均匀分布，"
                    "不写 prediction_preview.json、不记为成功预测，本步降级为非阻断告警。"
                )
                self.log_status("预测预生成", "降级(契约失败,非阻断)", 0)
                if self.workflow_enabled and self.orchestrator:
                    # 仍以降级态标记完成，避免阻断主链 16 步
                    self.orchestrator.complete_task(
                        task_name, {"degraded": True, "reason": "contract_failure"}
                    )
                self.history_manager.add_task_record(
                    "prediction_preview",
                    "DEGRADED",
                    start_time,
                    now_utc8(),
                    "contract_failure: 预测回退均匀分布，已降级为非阻断告警，不写 preview 产物",
                )
                return True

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
                "preview_time": now_utc8().isoformat(),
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
                "prediction_preview", "SUCCESS", start_time, now_utc8()
            )
            return True
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            error_msg = f"预测结果预生成失败: {e!s}"
            logger.error(error_msg)
            self.log_status("预测预生成", f"失败: {e!s}", 0)

            if self.workflow_enabled and self.orchestrator:
                self.orchestrator.fail_task(task_name, error_msg)

            self.history_manager.add_task_record(
                "prediction_preview", "FAILED", start_time, now_utc8(), error_msg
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
            f"{current_pid}{now_utc8().isoformat()}".encode(), usedforsecurity=False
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
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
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
            except Exception as cleanup_err:  # 边界统一捕获异常并记录（含异常对象）
                logger.warning(f"[进程管理] PID 文件清理失败: {cleanup_err}")

    def get_task_monitoring_data(self) -> dict:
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
            is_success = _is_task_success(result)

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
            logger.exception(f"[单任务模式] {task_name_display} 异常: {e!s}")
            self.orchestrator.fail_task(task_name, str(e))
            return False


def _single_task_admission_gate(task_name: str) -> str:
    """【B2-1.4 2026-10-25】`--task` 单任务调用的启动准入判定（四态）。

    返回：
      * "run"            —— 通过判定，允许执行任务本体
      * "skip_done"      —— 当前周期（23:01 锚窗）已完成 ⇒ 同周期重复调用直接退出
      * "refuse_running" —— 主链 pipeline 正在运行 ⇒ 拒绝并发任务调用
      * "busy"           —— cycle_launch 锁被另一启动器（guard/sentinel）持有 ⇒ 本次放弃

    WHY：`--task` 分支此前无任何互斥与完成判定——
      * 主链在跑时并发单任务会抢 workflow_state/latest.json（实测 2026-10-25T15:34
        非主链进程写入 workflow_state；T01 只堵「跨周期保存」半边，并发面由本闸门堵）；
      * 周期已完成后再调 send_report 会重复外发邮件/重复推理（P0-2 双拉家族的
        任务调用面；create_scheduled_tasks.ps1 仍保留 `--task send_report` 任务定义）。

    锁语义：cycle_launch_lock 只包「判定」段（与 guard/sentinel 同一互斥面）；
    任务本体（含 SMTP 外发）在锁外执行——防慢任务/SMTP 挂死长期占锁，把 guard
    的拉起决策饿死（B2 风险项原文：锁只包「判定+登记」段，不包 SMTP）。
    """
    # O-76：monitor.pl5_proc_utils 是唯一被豁免的 monitor 包外导入（常量/工具入口）。
    from monitor.pl5_proc_utils import (
        CycleLaunchLockBusy,
        cycle_launch_lock,
        find_pipeline_pid,
        today_cycle_done,
    )

    status_path = LOGS_DIR / "scheduler_v8_status.json"  # 与 pl5_guard.STATUS 同一真源
    try:
        with cycle_launch_lock():
            pid = find_pipeline_pid()
            if pid is not None:
                logger.error(
                    "[单任务准入] 拒绝 %s：主链 pipeline 正在运行(PID=%s)，"
                    "并发单任务会抢 workflow_state/latest.json（B2-1.4）",
                    task_name, pid,
                )
                return "refuse_running"
            if today_cycle_done(str(status_path)):
                logger.info(
                    "[单任务准入] 跳过 %s：当前周期(23:01 锚窗)已完成，同周期重复"
                    "任务调用直接退出，不写任何状态（B2-1.4）",
                    task_name,
                )
                return "skip_done"
    except CycleLaunchLockBusy:
        logger.error(
            "[单任务准入] 放弃 %s：cycle_launch 锁被另一启动器持有（guard/sentinel "
            "拉起决策进行中），请稍后重试（B2-1.4）",
            task_name,
        )
        return "busy"
    return "run"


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
    parser.add_argument(
        "--wake-only",
        action="store_true",
        help="仅唤醒占位（供 Windows 计划任务 WakeToRun 使用）：不执行任何任务，exit 0",
    )

    args = parser.parse_args()

    if args.wake_only:
        # 【2026-10-14 修复】唤醒占位：计划任务（WakeToRun/StartWhenAvailable）只负责把机器
        # 唤醒；任务真实执行由内部依赖链 + 续跑逻辑驱动（23:01 锚点起，见 run_full_pipeline）。
        # 历史缺陷：9 个唤醒任务误用 `--task <config 任务名>`（不在 --task 的 choices 内），
        # 每次触发都以 argparse SystemExit(2) 收场 ⇒ 计划任务历史长期"失败"噪声，真故障被淹没。
        # 本分支为显式 no-op：不构造调度器、不获取任何锁、不写任何状态。
        print("[WAKE-ONLY] 定时唤醒占位：不执行任务（主链由内部依赖链驱动）")
        sys.exit(0)

    # 【B2-1.4 2026-10-25】单任务准入：先于调度器构造做互斥与同周期完成判定
    # （拒绝时不得构造 AutoSchedulerV8——构造有读状态等副作用）。判定在锁内，
    # 任务本体在锁外。exit code：skip_done=0（幂等跳过，对齐 wake-only 不制造
    # 计划任务失败噪声的先例）；refuse_running/busy=1（请求未被执行，运维可见）。
    if args.task:
        _verdict = _single_task_admission_gate(args.task)
        if _verdict == "skip_done":
            sys.exit(0)
        if _verdict in ("refuse_running", "busy"):
            sys.exit(1)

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
            is_success = _is_task_success(result)
            if not is_success:
                logger.error(f"[单任务模式] {task_name} 执行失败")
                sys.exit(1)
            else:
                logger.info(f"[单任务模式] {task_name} 执行成功")
                sys.exit(0)
        except Exception as e:
            logger.exception(f"[单任务模式] {task_name} 异常: {e!s}")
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
