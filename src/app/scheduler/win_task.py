"""Windows 计划任务创建与进程内任务级互斥槽位（从 auto_scheduler_v8.py 迁出，SDD Task-02）。

仅搬运、不改逻辑。原模块通过
``from src.app.scheduler.win_task import _task_slot_acquire, _task_slot_release,
_task_slot_wait, create_windows_task`` 兼容再导出。

── 【2026-09-02 P1修复】进程内任务级互斥（消除任务重复执行） ──
根因：_acquire_run_lock() 仅做跨进程互斥，对「同一进程」直接放行
（auto_scheduler_v8.py:905-907 `if pid == os.getpid(): return True`），
导致【主链 run_full_pipeline 的 for 循环 → execute_with_retry(task_handler)】
与【智能依赖编排回调链 _on_task_completed → run_task_manually(from_chain=True)】
并发推进同一个任务。
实测（2026-09-01 周期日志）：步骤9 深度策略优化被并发执行 2 次（心跳成对出现、
特征工程 1045 次 = 路A 129 + 路B 916），任务2 评估执行 4 次 → 步骤9 单步耗时 9.63h。
修法：按 task_name 做进程内判重（线程安全 Lock + set），首进者登记、退出摘除。
"""
import sys
import threading
import time
from pathlib import Path

from src.core.utils.logger import get_logger

logger = get_logger("scheduler")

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
        f.write("@echo off\n")
        f.write("chcp 65001 > nul\n")
        f.write(f'cd /d "{project_root}"\n')
        f.write("::: 进程检测：避免重复启动\n")
        f.write(
            'python -c "from src.utils.pl5_process_manager import PL5ProcessManager; pm = PL5ProcessManager(); procs = pm.get_pl5_processes(); exit(1 if procs else 0)"\n'
        )
        f.write("if %errorlevel% equ 1 (\n")
        f.write("    echo [警告] 检测到PL5进程已在运行，跳过启动\n")
        f.write("    exit /b 0\n")
        f.write(")\n")
        f.write("::: 使用统一隐身入口启动日循环（与 pl5_launcher.py 一致，规避外部扫描器误杀/死代码路径）\n")
        f.write(f'"{python_path}" pl5_daily.py schedule --once\n')

    logger.info(f"✓ 启动脚本已创建: {startup_script}")
    return startup_script
