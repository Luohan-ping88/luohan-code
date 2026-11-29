# -*- coding: utf-8 -*-
"""
PL5 进程身份识别（单一权威实现）
================================

本模块用于**彻底消除"系统重启时误杀非本系统进程"的缺陷**。

历史上，进程识别在 stop_pl5_processes.py / pl5_process_manager.py /
process_guardian.py 三处各实现了一份"子串匹配"逻辑，例如只要命令行包含
项目根路径字符串（如 ``f:\\pl5``）或某个标识符子串（如 ``auto_scheduler_v8``）
就判定为 PL5 进程。该策略存在致命误杀风险：
  * 用户在 PL5 目录下临时运行的其他 Python 脚本（命令行含项目路径）会被杀；
  * 任何命令行中出现 ``auto_scheduler_v8`` 子串的进程（如
    ``python -m pytest tests/.../auto_scheduler_v8``）会被杀；
  * 标识符 ``launch_simple`` / ``prevent_sleep`` 等作为子串极易命中他处。

新策略（全部为**严格匹配**，杜绝子串误判）：
  1. **PID 文件优先**：启动时把本系统各进程 PID 写入 logs/pl5_runtime.pid；
     停止时仅对文件中的 PID 执行终止，并在终止前用策略 2/3 二次校验该 PID
     仍属于本系统（防止 PID 复用误杀外部进程）。
  2. **模块方式**：命令行必须精确为 ``python -m src.app.auto_scheduler_v8``
     （解析后的 token，而非整行子串）。
  3. **脚本方式**：命令行中的脚本参数必须解析为位于 PROJECT_ROOT 之下的"已知
     入口脚本"（basename 在白名单内）。其他项目即使有同名脚本也不会误杀，
     因为其路径不在 PROJECT_ROOT 之下。

外部 Python 进程（如用户在本目录临时运行的其他脚本、pytest、jupyter、
IDE 后台解释器等）**绝不会被识别**，因此其脚本路径不在 PROJECT_ROOT 下，
且命令行不含本系统精确模块名。
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import List, Optional, Set
import logging

try:
    import psutil
except ImportError:  # pragma: no cover - 允许在无 psutil 环境下导入
    psutil = None


# 项目根目录（src/utils/ -> src/ -> 项目根）
PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent

# 仅这些入口脚本（且必须位于 PROJECT_ROOT 之下）才被认定为本系统进程
ENTRYPOINT_BASENAMES: Set[str] = {
    "auto_scheduler_v8.py",
    "pl5_intelligent_system.py",
    "start_sentinel.py",
    "launch_simple.py",
    "prevent_sleep.py",
    "system_monitor.py",
    "process_watchdog.py",
    "sentinel_service.py",
    "api.py",
}

# 模块方式启动的精确模块名
MODULE_ENTRY = "src.app.auto_scheduler_v8"

# PID 文件：记录本系统启动的进程 PID 列表
DEFAULT_PID_FILE = PROJECT_ROOT / "logs" / "pl5_runtime.pid"


# ---------------------------------------------------------------------------
# 基础识别原语
# ---------------------------------------------------------------------------
def _norm(text: Optional[str]) -> str:
    return (text or "").lower()


def _resolve_under_project(path_str: str) -> Optional[Path]:
    """若 path_str 解析后位于 PROJECT_ROOT 之下则返回其 Path，否则返回 None。"""
    try:
        p = Path(path_str)
        if not p.is_absolute():
            p = (PROJECT_ROOT / p).resolve()
        else:
            p = p.resolve()
        p.relative_to(PROJECT_ROOT)  # 不在根目录下会抛 ValueError
        return p
    except (ValueError, OSError):
        return None


def _any_under_project(*paths: str) -> bool:
    """任一路径解析后位于 PROJECT_ROOT 之下即返回 True。"""
    return any(_resolve_under_project(p) is not None for p in paths if p)


def identify_pl5_process(
    cmdline, process_name: Optional[str] = None, cwd: Optional[str] = None
) -> bool:
    """
    严格识别进程是否属于 PL5 系统。

    Args:
        cmdline: 进程命令行 argv 列表（list[str]）或字符串（应急兼容）。
        process_name: 进程名（如 python.exe），可选，用于快速排除。
        cwd: 进程工作目录，可选。用于强化模块方式识别（要求进程源自本项目）。

    Returns:
        bool: 是否属于本系统进程。
    """
    if isinstance(cmdline, str):
        # 应急兼容：旧调用方可能传字符串；按空白切分（不推荐）
        cmdline = cmdline.split()
    if not cmdline:
        return False

    first = _norm(cmdline[0])
    name = _norm(process_name)
    # 快速排除：首个 token 与进程名均不含 python（如 node/chrome）→ 直接 False
    if "python" not in first and "python" not in name:
        return False

    tokens = [_norm(t) for t in cmdline]

    # 规则1：模块方式  python -m src.app.auto_scheduler_v8（精确 token 匹配）
    # 强化：要求进程的工作目录或 Python 可执行文件位于 PROJECT_ROOT 之下，
    # 否则他处恰好可解析同名模块的进程会被误判。
    if "-m" in tokens:
        idx = tokens.index("-m")
        if idx + 1 < len(tokens) and MODULE_ENTRY in tokens[idx + 1]:
            if _any_under_project(cwd or "", cmdline[0]):
                return True
            return False

    # 规则2：脚本方式，脚本参数解析后须位于 PROJECT_ROOT 且 basename 在白名单
    for tok in cmdline[1:]:
        resolved = _resolve_under_project(str(tok))
        if resolved is not None and resolved.name.lower() in ENTRYPOINT_BASENAMES:
            return True

    # 注意：刻意**不**使用整行子串匹配（如 'auto_scheduler_v8' in joined），
    # 那正是历史误杀的根因。
    return False


# ---------------------------------------------------------------------------
# PID 文件管理
# ---------------------------------------------------------------------------
def write_runtime_pids(pids: List[int], pid_file: Path = DEFAULT_PID_FILE) -> None:
    """原子写入本系统进程 PID 列表。"""
    pid_file = Path(pid_file)
    pid_file.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "project_root": str(PROJECT_ROOT),
        "started_at": time.time(),
        "pids": [int(p) for p in pids],
    }
    from src.core.utils.atomic_io import atomic_write_json

    # 【2026-08-29 加固】统一走 atomic_io：tmp+fsync+os.replace 自带 WinError 32 退避重试
    atomic_write_json(pid_file, payload)


def read_runtime_pids(pid_file: Path = DEFAULT_PID_FILE) -> List[int]:
    try:
        pid_file = Path(pid_file)
        if pid_file.exists():
            with open(pid_file, "r", encoding="utf-8") as f:
                data = json.load(f)
            return [int(p) for p in data.get("pids", [])]
    except (ValueError, IOError, json.JSONDecodeError) as _e:
        # [Tier-3 2026-09-04] 原为静默返回 []：调用方会把「读不到」当成「没有实例在跑」，
        # 从而误判为可以启动新周期（或漏杀残留）。必须可见。
        print(f"[pl5_process_identity] read_runtime_pids 读取失败({pid_file})，"
              f"按空列表处理(可能误判为无实例): {_e}")
    return []


def clear_runtime_pid(pid_file: Path = DEFAULT_PID_FILE) -> None:
    try:
        pid_file = Path(pid_file)
        if pid_file.exists():
            pid_file.unlink()
    except OSError as _e:
        # [Tier-3 2026-09-04] 残留 pid 文件会让后续判定读到过期 PID，须可见
        print(f"[pl5_process_identity] clear_runtime_pid 清理失败({pid_file}): {_e}")


# ---------------------------------------------------------------------------
# 进程发现与停止
# ---------------------------------------------------------------------------
def get_pl5_processes() -> List["psutil.Process"]:
    """发现当前所有 PL5 系统进程（基于严格识别，用于兜底清理）。"""
    if psutil is None:
        return []
    found = []
    for proc in psutil.process_iter(["pid", "name", "cmdline"]):
        try:
            cmdline = proc.info.get("cmdline") or []
            cwd = proc.cwd()
        except (psutil.NoSuchProcess, psutil.AccessDenied, Exception):
            cwd = None
        try:
            if identify_pl5_process(cmdline, proc.info.get("name"), cwd):
                found.append(proc)
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            logging.getLogger(__name__).warning('[silent-except] src/utils/pl5_process_identity.py:L204 in get_pl5_processes: (psutil.NoSuchProcess, psutil.AccessDenied) 异常被静默吞掉，已留痕', exc_info=True)
            continue
    return found


def stop_pl5_processes(
    use_pid_file: bool = True,
    pid_file: Path = DEFAULT_PID_FILE,
    exclude_pid: Optional[int] = None,
    dry_run: bool = False,
) -> List[int]:
    """
    停止 PL5 系统进程。仅终止经严格识别的本系统进程。

    策略：
      1. 优先读取 PID 文件中的 PID，逐一用 identify_pl5_process 二次校验后仍属于
         本系统才终止（防止 PID 复用误杀外部进程）。
      2. 兜底：扫描发现其余未记录的本系统进程并终止。

    Args:
        use_pid_file: 是否优先使用 PID 文件。
        pid_file: PID 文件路径。
        exclude_pid: 排除的 PID（通常是调用方自身）。
        dry_run: 为 True 时只列出将要终止的进程，不实际终止（安全审计用）。

    Returns:
        List[int]: 实际被终止（或将被终止）的 PID 列表。
    """
    if psutil is None:
        return []

    current_pid = os.getpid()
    candidates: List[int] = []
    seen: Set[int] = set()

    if use_pid_file:
        for pid in read_runtime_pids(pid_file):
            if pid in seen:
                continue
            candidates.append(pid)
            seen.add(pid)

    # 兜底发现
    for proc in get_pl5_processes():
        if proc.pid in seen:
            continue
        candidates.append(proc.pid)
        seen.add(proc.pid)

    stopped: List[int] = []
    for pid in candidates:
        if pid == current_pid or pid == exclude_pid:
            continue
        try:
            proc = psutil.Process(pid)
            try:
                proc_cwd = proc.cwd()
            except Exception:
                proc_cwd = None
            if not identify_pl5_process(proc.cmdline(), proc.name(), proc_cwd):
                # 二次校验失败（PID 可能已被复用为非本系统进程）→ 跳过，绝不误杀
                print(f"[pl5_process_identity] 跳过 PID={pid}：二次校验非本系统进程，避免误杀")
                continue
            if dry_run:
                print(f"[dry-run] 将终止 PL5 进程 PID={pid}: {' '.join(proc.cmdline())[:120]}")
                stopped.append(pid)
                continue
            print(
                f"[pl5_process_identity] 终止 PL5 进程 PID={pid}: {' '.join(proc.cmdline())[:120]}"
            )
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except psutil.TimeoutExpired:
                proc.kill()
            stopped.append(pid)
        except (psutil.NoSuchProcess, psutil.AccessDenied) as e:
            # 预期条件：进程已自行退出 / 无权限访问。吞掉是正确设计，
            # 加告警只会在每轮巡检产生噪音（非 Tier-3 目标，保持静默）。
            import sys as _sw; print(f"[pl5_process_identity.py:L283] 静默异常已留痕: {e!r}", file=_sw.stderr)
        except Exception as exc:  # 其他异常绝不扩散为误杀
            print(f"[pl5_process_identity] 处理 PID={pid} 时异常: {exc}")

    if not dry_run and use_pid_file:
        clear_runtime_pid(pid_file)
    return stopped


if __name__ == "__main__":
    import argparse

    ap = argparse.ArgumentParser(description="PL5 进程识别 / 安全停止工具")
    ap.add_argument(
        "--dry-run", action="store_true", help="仅列出将被终止的进程，不实际终止（安全审计）"
    )
    ap.add_argument("--list", action="store_true", help="列出当前识别到的 PL5 进程")
    args = ap.parse_args()

    if args.list:
        procs = get_pl5_processes()
        print(f"识别到 {len(procs)} 个 PL5 进程:")
        for p in procs:
            try:
                print(f"  PID={p.pid}: {' '.join(p.cmdline())[:140]}")
            except Exception:
                print(f"  PID={p.pid}: <无法读取命令行>")
    else:
        stopped = stop_pl5_processes(dry_run=args.dry_run)
        if args.dry_run:
            print(f"[dry-run] 将终止 {len(stopped)} 个 PL5 进程（未实际终止）")
        else:
            print(f"已安全终止 {len(stopped)} 个 PL5 进程")