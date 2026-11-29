"""任务重试管理器与任务历史管理器（从 auto_scheduler_v8.py 迁出，SDD Task-02）。

仅搬运、不改逻辑。原 auto_scheduler_v8.py 通过
``from src.app.scheduler.task_retry_mgr import TaskRetryManager, TaskHistoryManager``
兼容再导出。
"""
import json
import pickle  # nosec B403 -- 内部受控 pkl 持久化(不可信源走 safe_pickle 受限反序列化)
import threading
from datetime import datetime
from pathlib import Path

from src.core.utils.logger import get_logger
from src.core.utils.safe_pickle import safe_pickle_load  # 【C-05 2026-09-07】RCE 防护
from src.core.utils.time_utils import now_utc8

logger = get_logger("scheduler")


class TaskRetryManager:
    """任务重试管理器 - 增强版，支持结构化日志和错误分类"""

    def __init__(self):
        self.retry_config = {
            "max_retries": 3,
            "base_delay": 1,
            "max_delay": 60,
            "backoff_factor": 2,
        }
        self.retry_counts: dict[str, int] = {}
        self.failed_tasks: dict[str, dict] = {}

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
            "timestamp": now_utc8().isoformat(),
            "retry_count": self.retry_counts.get(task_name, 0),
        }


class TaskHistoryManager:
    """任务历史管理器 - 【V10.4修复】线程安全"""

    def __init__(self, history_file: Path):
        self.history_file = history_file
        self._lock = threading.Lock()  # 【V10.4新增】线程锁
        self.history = self.load_history()

    def load_history(self) -> list[dict]:
        """加载任务历史 - 双格式支持"""
        try:
            # 优先JSON
            json_file = self.history_file.with_suffix(".json")
            if json_file.exists():
                with open(json_file, "r", encoding="utf-8") as f:
                    return json.load(f)
            elif self.history_file.exists():
                return safe_pickle_load(self.history_file)  # 【C-05 2026-09-07】受限反序列化，防 RCE
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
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
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            logger.error(f"保存任务历史失败: {e}")

    # 最大保留记录数（约30天 × 每天约25条任务）
    MAX_HISTORY_RECORDS = 800

    def add_task_record(
        self,
        task_name: str,
        status: str,
        start_time: datetime,
        end_time: datetime,
        error_msg: str | None = None,  # 需人工确认（隐式 Optional）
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

    def get_task_history(self, task_name: str | None = None, limit: int = 10) -> list[dict]:  # 需人工确认（隐式 Optional）
        """获取任务历史记录"""
        if task_name:
            records = [r for r in self.history if r["task_name"] == task_name]
        else:
            records = self.history[:]

        # 按时间倒序排列
        records.sort(key=lambda x: x["start_time"], reverse=True)
        return records[:limit]
