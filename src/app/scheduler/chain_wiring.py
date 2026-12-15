"""主链动态接线（config-gated）。

从 ``auto_scheduler_v8._build_task_map`` 抽出，避免巨型文件继续增长（big_file_gate
「旧巨型文件只减不增」纪律）。本模块只做**纯列表操作**，不读盘、不写盘、不抓锁。
"""

from __future__ import annotations

from src.core.utils.logger import get_logger

logger = get_logger(__name__)


def wire_math_theory_task(custom_tasks: list[str], config: dict | None) -> bool:
    """按 ``math_theory_phase.enabled`` 把数学理论阶段挂到主链首位（第 0 步）。

    返回是否已挂链。关闭时确保摘除，保证主链与改造前逐项一致。
    """
    enabled = bool(((config or {}).get("math_theory_phase") or {}).get("enabled", False))
    if enabled:
        if "math_theory" not in custom_tasks:
            custom_tasks.insert(0, "math_theory")
            logger.info("[数学理论] math_theory_phase.enabled=true, 已插入主链首位(第 0 步)")
        return True
    if "math_theory" in custom_tasks:
        custom_tasks.remove("math_theory")
    return False
