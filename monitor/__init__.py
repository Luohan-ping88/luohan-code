"""
PL5 排列五分析系统 - 监控模块

包含系统监控、防睡眠、系统检查和哨兵服务等功能
"""

from .perfect_monitor import PerfectSystemMonitor
from .performance_monitor import PerformanceMonitor
from .prevent_sleep import prevent_sleep
from .system_checker import PerfectSystemChecker
from .system_monitor import SystemMonitor

# 【D5 隔离·2026-09-22】原 ``from .sentinel_service import SentinelService`` 已移除，
# 该模块是死代码（未接入任何 Windows 计划任务；其 _recover_pl5_system 用
# ``python -m src.app.auto_scheduler_v8`` 且依赖 os.getcwd() 相对路径，与现行
# stealth/审计门体系脱节）。文件已移至 ``_archive/sentinel_service.py``（保留不删），
# 本包不再 re-export，避免未来误接。

__all__ = [
    "SystemMonitor",
    "PerfectSystemMonitor",
    "prevent_sleep",
    "PerfectSystemChecker",
    "PerformanceMonitor",
]
