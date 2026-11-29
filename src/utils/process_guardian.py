"""
进程保护守护模块 V2.0
确保系统进程持续运行，定时任务正常执行
【修复】精确匹配PL5系统进程，避免误杀外部Python进程
"""
import json
import logging
import subprocess  # nosec B404 -- 受控子进程(固定参数, 无 shell 拼接)
import sys
import time
from datetime import timedelta
from pathlib import Path
from threading import Event, Thread

import psutil

from src.core.utils.logger import get_logger  # O-32 补全：统一 PL5 命名空间
from src.core.utils.time_utils import now_utc8

# 【V4.0】统一进程识别实现，杜绝子串误杀
from src.utils.pl5_process_identity import identify_pl5_process

# 配置日志
logging.basicConfig(
    level=logging.INFO, format="%(asctime)s - %(name)s - %(levelname)s - %(message)s"
)
logger = get_logger(__name__)

# 【V4.0】以下旧的子串匹配逻辑已废弃，统一委托 src.utils.pl5_process_identity。
# 保留空壳仅为兼容历史引用；请勿再使用。


def _is_pl5_process_strict(cmdline: list, cwd: str | None = None) -> bool:  # 需人工确认（隐式 Optional）
    """
    严格检查进程是否属于PL5系统（避免误杀）【V4.0 统一实现】

    委托给 src.utils.pl5_process_identity.identify_pl5_process，
    仅通过 PID 文件 + 精确命令行解析识别，绝不依赖子串匹配。

    Args:
        cmdline: 进程命令行参数列表
        cwd: 进程工作目录（用于强化模块方式识别）

    Returns:
        bool: 是否属于PL5系统进程
    """
    return identify_pl5_process(cmdline, None, cwd)


class ProcessGuardian:
    """
    进程保护守护类 V2.0

    功能：
    1. 监控主进程状态（精确匹配PL5系统进程）
    2. 自动重启崩溃的进程
    3. 确保定时任务按时执行
    4. 记录进程健康状态

    修复：
    - 使用多个标识符精确匹配PL5进程，避免误杀外部Python进程
    - 停止进程时只终止属于PL5系统的进程
    """

    def __init__(self, config_path: str | None = None):  # 需人工确认（隐式 Optional）
        self.config_path = (
            config_path or Path(__file__).parent.parent.parent / "config" / "guardian_config.json"
        )
        self.config = self._load_config()
        self.stop_event = Event()
        self.main_process = None
        self.restart_count = 0
        self.max_restarts = self.config.get("max_restarts", 5)
        self.restart_window = self.config.get("restart_window", 3600)  # 1小时
        self.restart_history = []

    def _load_config(self) -> dict:
        """加载配置"""
        default_config = {
            "enabled": True,
            "check_interval": 30,
            "max_restarts": 5,
            "restart_window": 3600,
            "main_script": "pl5_intelligent_system.py",
            "service_script": "scripts/service.py",
            "auto_start": True,
            "health_check": {
                "enabled": True,
                "cpu_threshold": 90,
                "memory_threshold": 90,
                "disk_threshold": 95,
            },
        }

        if Path(self.config_path).exists():
            try:
                with open(self.config_path, "r", encoding="utf-8") as f:
                    config = json.load(f)
                    default_config.update(config)
            except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
                logger.error(f"加载配置失败: {e}")

        return default_config

    def _save_config(self):
        """保存配置"""
        try:
            with open(self.config_path, "w", encoding="utf-8") as f:
                json.dump(self.config, f, ensure_ascii=False, indent=2)
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            logger.error(f"保存配置失败: {e}")

    def _is_pl5_process(self, cmdline: list, cwd: str | None = None) -> bool:  # 需人工确认（隐式 Optional）
        """
        检查命令行是否属于PL5系统进程

        Args:
            cmdline: 进程命令行参数列表
            cwd: 进程工作目录

        Returns:
            bool: 是否属于PL5系统进程
        """
        return _is_pl5_process_strict(cmdline, cwd)

    def is_process_running(self, process_name: str | None = None) -> bool:  # 需人工确认（隐式 Optional）
        """检查PL5主进程是否运行（精确匹配）"""
        process_name = process_name or self.config.get("main_script", "pl5_intelligent_system.py")

        for proc in psutil.process_iter(["pid", "name", "cmdline"]):
            try:
                cmdline = proc.info["cmdline"] or []
                try:
                    cwd = proc.cwd()
                except Exception as e:  # 边界统一捕获全部异常（兜底）
                    # [B-02 静默except加固] 控制流零变更：cwd 仍按 None 处理
                    # （退化为纯命令行识别，不影响 is_process_running 的 True/False 语义），仅补留痕。
                    logger.warning(
                        "[process_guardian:L134 is_process_running] "
                        "proc.cwd() 读取失败(按 None 处理): %r", e,
                    )
                    cwd = None
                if self._is_pl5_process(cmdline, cwd):
                    # 额外检查是否匹配特定的主脚本
                    cmdline_str = " ".join(cmdline)
                    if process_name in cmdline_str:
                        return True
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                logger.warning('[silent-except] src/utils/process_guardian.py:L141 in is_process_running: (psutil.NoSuchProcess, psutil.AccessDenied) 异常被静默吞掉，已留痕', exc_info=True)
                continue
        return False

    def get_process_info(self) -> dict:
        """获取PL5主进程信息（精确匹配）"""
        process_name = self.config.get("main_script", "pl5_intelligent_system.py")

        for proc in psutil.process_iter(
            ["pid", "name", "cmdline", "cpu_percent", "memory_percent"]
        ):
            try:
                cmdline = proc.info["cmdline"] or []
                try:
                    cwd = proc.cwd()
                except Exception as e:  # 边界统一捕获全部异常（兜底）
                    # [B-02 静默except加固] 控制流零变更：cwd 仍按 None 处理，仅补留痕。
                    logger.warning(
                        "[process_guardian:L163 get_process_info] "
                        "proc.cwd() 读取失败(按 None 处理): %r", e,
                    )
                    cwd = None
                if self._is_pl5_process(cmdline, cwd):
                    cmdline_str = " ".join(cmdline)
                    if process_name in cmdline_str:
                        return {
                            "pid": proc.info["pid"],
                            "cpu_percent": proc.info["cpu_percent"],
                            "memory_percent": proc.info["memory_percent"],
                            "status": "running",
                        }
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                logger.warning('[silent-except] src/utils/process_guardian.py:L167 in get_process_info: (psutil.NoSuchProcess, psutil.AccessDenied) 异常被静默吞掉，已留痕', exc_info=True)
                continue

        return {"status": "not_running"}

    def get_all_pl5_processes(self) -> list:
        """获取所有PL5相关的进程列表"""
        pl5_processes = []
        for proc in psutil.process_iter(["pid", "name", "cmdline"]):
            try:
                cmdline = proc.info["cmdline"] or []
                try:
                    cwd = proc.cwd()
                except Exception as e:  # 边界统一捕获全部异常（兜底）
                    # [B-02 静默except加固] 控制流零变更：cwd 仍按 None 处理，仅补留痕。
                    logger.warning(
                        "[process_guardian:L193 get_all_pl5_processes] "
                        "proc.cwd() 读取失败(按 None 处理): %r", e,
                    )
                    cwd = None
                if self._is_pl5_process(cmdline, cwd):
                    pl5_processes.append(
                        {"pid": proc.info["pid"], "cmdline": " ".join(cmdline)[:200]}
                    )
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                logger.warning('[silent-except] src/utils/process_guardian.py:L186 in get_all_pl5_processes: (psutil.NoSuchProcess, psutil.AccessDenied) 异常被静默吞掉，已留痕', exc_info=True)
                continue
        return pl5_processes

    def _can_restart(self) -> bool:
        """检查是否允许重启（防止无限重启）"""
        now = now_utc8()
        # 清理过期的重启记录
        self.restart_history = [
            t for t in self.restart_history if now - t < timedelta(seconds=self.restart_window)
        ]

        if len(self.restart_history) >= self.max_restarts:
            logger.error(
                f"重启次数过多 ({len(self.restart_history)}次/{self.restart_window}秒)，停止重启"
            )
            return False

        return True

    def start_main_process(self) -> subprocess.Popen:
        """启动主进程"""
        if not self._can_restart():
            logger.error("无法重启主进程，已达到最大重启次数")
            return None

        try:
            main_script = self.config.get("main_script", "pl5_intelligent_system.py")
            base_dir = Path(__file__).parent.parent.parent
            script_path = base_dir / main_script

            logger.info(f"启动主进程: {script_path}")

            # 使用 subprocess 启动进程
            process = subprocess.Popen(  # nosec B603 -- 固定参数列表子进程, 输入受控
                [sys.executable, str(script_path)],
                cwd=str(base_dir),
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                creationflags=subprocess.CREATE_NEW_PROCESS_GROUP,
            )

            self.restart_history.append(now_utc8())
            self.restart_count += 1

            logger.info(f"主进程已启动，PID: {process.pid}")
            return process

        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            logger.error(f"启动主进程失败: {e}")
            return None

    def stop_main_process(self):
        """停止主进程（只停止PL5系统进程）"""
        if self.main_process and self.main_process.poll() is None:
            try:
                logger.info("停止主进程...")
                self.main_process.terminate()
                self.main_process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                logger.warning("主进程未响应，强制终止")
                self.main_process.kill()
            except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
                logger.error(f"停止主进程失败: {e}")

    def stop_all_pl5_processes(self):
        """停止所有PL5相关进程（安全停止，不杀外部Python进程）"""
        logger.info("正在停止所有PL5相关进程...")
        pl5_processes = self.get_all_pl5_processes()

        if not pl5_processes:
            logger.info("未发现PL5相关进程")
            return

        for proc_info in pl5_processes:
            try:
                pid = proc_info["pid"]
                proc = psutil.Process(pid)
                logger.info(f"  终止PL5进程 PID={pid}: {proc_info['cmdline'][:80]}...")
                proc.terminate()

                # 等待进程终止
                try:
                    proc.wait(timeout=5)
                except psutil.TimeoutExpired:
                    logger.warning(f"  进程 {pid} 未响应，强制终止")
                    proc.kill()

            except psutil.NoSuchProcess:
                logger.debug(f"  进程 {pid} 已不存在")
            except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
                logger.error(f"  终止进程 {pid} 失败: {e}")

        logger.info("PL5进程清理完成")

    def health_check(self) -> dict:
        """健康检查"""
        result = {"timestamp": now_utc8().isoformat(), "status": "healthy", "issues": []}

        # 检查进程状态
        if not self.is_process_running():
            result["status"] = "critical"
            result["issues"].append("主进程未运行")
            return result

        # 获取进程信息
        proc_info = self.get_process_info()

        # 检查资源使用
        health_config = self.config.get("health_check", {})

        if health_config.get("enabled", True):
            cpu_threshold = health_config.get("cpu_threshold", 90)
            memory_threshold = health_config.get("memory_threshold", 90)

            if proc_info.get("cpu_percent", 0) > cpu_threshold:
                result["issues"].append(f"CPU使用率过高: {proc_info['cpu_percent']:.1f}%")

            if proc_info.get("memory_percent", 0) > memory_threshold:
                result["issues"].append(f"内存使用率过高: {proc_info['memory_percent']:.1f}%")

        if result["issues"]:
            result["status"] = "warning"

        return result

    def run(self):
        """运行守护进程"""
        logger.info("=" * 80)
        logger.info("进程保护守护 V2.0 启动")
        logger.info("【修复】精确匹配PL5系统进程，避免误杀外部Python进程")
        logger.info("=" * 80)

        if not self.config.get("enabled", True):
            logger.info("守护进程已禁用")
            return

        check_interval = self.config.get("check_interval", 30)

        # 启动时如果配置了自动启动，则启动主进程
        if self.config.get("auto_start", True) and not self.is_process_running():
            logger.info("自动启动主进程")
            self.main_process = self.start_main_process()

        while not self.stop_event.is_set():
            try:
                # 健康检查
                health = self.health_check()

                if health["status"] == "critical":
                    logger.error("健康检查失败，尝试重启主进程")
                    self.stop_main_process()
                    time.sleep(2)
                    self.main_process = self.start_main_process()

                elif health["status"] == "warning":
                    logger.warning(f"健康检查警告: {health['issues']}")

                else:
                    logger.debug("健康检查通过")

                # 等待下一次检查
                self.stop_event.wait(check_interval)

            except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
                logger.error(f"守护进程异常: {e}")
                time.sleep(5)

        logger.info("守护进程停止")
        self.stop_main_process()

    def stop(self):
        """停止守护进程"""
        logger.info("收到停止信号")
        self.stop_event.set()


def start_guardian_daemon():
    """启动守护进程（后台运行）"""
    guardian = ProcessGuardian()

    # 创建守护线程
    guardian_thread = Thread(target=guardian.run, daemon=True)
    guardian_thread.start()

    return guardian


if __name__ == "__main__":
    # 直接运行守护进程
    guardian = ProcessGuardian()

    try:
        guardian.run()
    except KeyboardInterrupt:
        logger.info("收到中断信号")
        guardian.stop()
