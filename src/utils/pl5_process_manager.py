"""PL5 进程管理器 - 基于 PID 文件的可靠进程识别（V4.0 统一实现）

本模块仅作为兼容封装，所有实际识别/停止逻辑委托给
src.utils.pl5_process_identity，避免重复实现导致的不一致误杀。
"""

import logging
import os
from pathlib import Path

from src.utils.pl5_process_identity import (
    DEFAULT_PID_FILE,
    clear_runtime_pid,
    identify_pl5_process,
    read_runtime_pids,
    write_runtime_pids,
)
from src.utils.pl5_process_identity import get_pl5_processes as _discover
from src.utils.pl5_process_identity import stop_pl5_processes as _stop

# 【2026-09-24 O-9 批次A】模块级日志器：except 块禁止 print（客户硬约束）
_LOGGER = logging.getLogger("PL5.src.utils.pl5_process_manager")


class PL5ProcessManager:
    """基于 PID 文件 + 严格身份识别的进程管理（委托实现）"""

    def __init__(self, project_root: str | None = None):  # 需人工确认（隐式 Optional）
        if project_root is None:
            # 自动推断项目根目录：src/utils/ -> src/ -> 项目根
            self.project_root = Path(__file__).parent.parent.parent
        else:
            self.project_root = Path(project_root)
        self.pid_file = self.project_root / "logs" / "pl5.pid"
        # 兼容旧调用：运行时 PID 文件（统一实现使用 pl5_runtime.pid）
        self.runtime_pid_file = DEFAULT_PID_FILE

    def write_pid(self):
        """写入当前进程 PID（兼容旧接口，转发到运行时 PID 文件）"""
        write_runtime_pids([os.getpid()], self.runtime_pid_file)

    def read_pid(self) -> int | None:
        """读取 PID 文件（兼容旧接口）"""
        pids = read_runtime_pids(self.runtime_pid_file)
        return pids[0] if pids else None

    def is_process_running(self, pid: int) -> bool:
        """检查 PID 对应的进程是否在运行"""
        try:
            import psutil

            return psutil.pid_exists(pid) and psutil.Process(pid).is_running()
        except (ImportError, psutil.NoSuchProcess, psutil.AccessDenied):
            return False

    def get_pl5_processes(self) -> list:
        """获取所有 PL5 相关进程（严格识别，不误杀外部进程）"""
        return _discover()

    def stop_all_pl5_processes(self, exclude_self: bool = True):
        """停止所有 PL5 进程，可选排除自身（委托统一实现，PID 文件 + 二次校验）"""
        exclude_pid = os.getpid() if exclude_self else None
        return _stop(exclude_pid=exclude_pid)

    def cleanup_stale_pid(self):
        """清理过期的 PID 文件"""
        clear_runtime_pid(self.runtime_pid_file)
        if self.pid_file.exists():
            try:
                self.pid_file.unlink()
            except OSError as e:
                # 【2026-09-24 O-9 批次A】控制流零变更（仍吞掉继续）。
                # 留痕原因：陈旧 PID 残留 → guard 判定「仍有实例」→ 周期被跳过。
                _LOGGER.error(
                    "[pl5_process_manager] 陈旧 PID 文件清理失败 (%s): %r —— "
                    "残留 PID 会让 guard 判定仍有实例而跳过周期启动",
                    self.pid_file, e, exc_info=True,
                )


# 供测试 / 直接调用：兼容旧模块级函数
def is_pl5_process(cmdline, process_name=None, cwd=None):
    return identify_pl5_process(cmdline, process_name, cwd)
