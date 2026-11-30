"""以「精确 PID + 正确顺序 + 原子化」重启 PL5 日循环。

WHY (2026-08-31 用户铁律 / 2026-09-01 事故)
------------------------------------------
1. 顺序必须是 guard -> pipeline -> keepalive。先杀 guard 是关键：guard 的
   `_maybe_restart()` 若在自己被杀的瞬间发现 pipeline 消失，会把旧周期的
   尾部步骤(13~16)重新拉起，污染新一轮。绝不能反过来先杀 pipeline。
2. 必须精确匹配 F:\\PL5 的 PID 逐个 terminate，**严禁裸 taskkill python.exe**。
3. kill 与 launch 必须原子化：L2 sentinel 每 5 分钟巡检，一旦发现 pipeline
   不在且当日周期未成功，会**自己**拉起 pl5_daily.py —— 但那条路径不重置
   workflow_state（continue-from-completed），且会消耗每日重启配额。
   因此「杀完 -> 校验 -> 立即用 pl5_launcher.py 起新周期」要在同一进程内
   连续完成，把窗口压到毫秒级。

用法
----
    venv/Scripts/python.exe scripts/restart_daily_cycle.py            # 执行
    venv/Scripts/python.exe scripts/restart_daily_cycle.py --dry-run   # 只看不动手
"""

from __future__ import annotations

import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MONITOR = ROOT / "monitor"
for _p in (str(ROOT), str(MONITOR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import psutil  # noqa: E402
from pl5_proc_utils import (  # noqa: E402
    build_safe_env,
    find_keepalive_pid,
    find_pipeline_pid,
    find_watchdog_pid,
)

VENV_PY = str(ROOT / "venv" / "Scripts" / "python.exe")
# 严格的终止顺序：guard 必须先死。
KILL_ORDER = (
    ("guard", find_watchdog_pid),
    ("pipeline", find_pipeline_pid),
    ("keepalive", find_keepalive_pid),
)
GRACE_SEC = 15


def _alive(pid) -> bool:
    if not pid:
        return False
    try:
        return psutil.pid_exists(pid) and psutil.Process(pid).is_running()
    except Exception:
        return False


def _kill_one(name: str, pid: int | None, dry_run: bool) -> str:
    if not pid:
        return f"  {name:<10} (not running) -> skip"
    if dry_run:
        return f"  {name:<10} pid={pid} -> WOULD terminate"
    try:
        proc = psutil.Process(pid)
    except Exception as e:
        return f"  {name:<10} pid={pid} -> gone already ({e.__class__.__name__})"
    try:
        proc.terminate()
        proc.wait(timeout=GRACE_SEC)
        return f"  {name:<10} pid={pid} -> terminated"
    except Exception:
        try:
            proc.kill()
            proc.wait(timeout=5)
            return f"  {name:<10} pid={pid} -> killed (forced)"
        except Exception as e:
            return f"  {name:<10} pid={pid} -> FAILED: {e}"


def _verify_clean() -> list[str]:
    left = []
    for name, finder in KILL_ORDER:
        pid = finder()
        if pid:
            left.append(f"{name}={pid}")
    return left


def main() -> int:
    dry_run = "--dry-run" in sys.argv
    now = datetime.now()
    print("=" * 78)
    print(f"PL5 日循环重启  {now:%Y-%m-%d %H:%M:%S}" + ("  [DRY-RUN]" if dry_run else ""))
    print("=" * 78)

    # 1. 现探 PID（绝不假设：guard 有依赖指纹自检会自行退出重拉）
    targets = [(name, finder()) for name, finder in KILL_ORDER]
    print("[1/4] 现有进程：")
    for name, pid in targets:
        print(f"  {name:<10} pid={pid}")

    # 2. 按序精确终止
    print("[2/4] 按序精确终止 (guard -> pipeline -> keepalive)：")
    for name, pid in targets:
        print(_kill_one(name, pid, dry_run))

    # 3. 校验无残留
    left = _verify_clean()
    print("[3/4] 残留校验： " + ("无残留 OK" if not left else f"仍有 {left}"))
    if left and not dry_run:
        print("  !! 残留未清，放弃启动（避免双周期抢 workflow_state / latest.json）")
        return 1
    if dry_run:
        print("[4/4] dry-run：未实际启动")
        return 0

    # 4. 原子化启动新周期（launcher 会重置 workflow_state 走全新一轮）
    env = build_safe_env()
    print(f"[4/4] 启动 pl5_launcher.py (threads={env['OMP_NUM_THREADS']}) ...")
    proc = subprocess.run(
        [VENV_PY, str(ROOT / "pl5_launcher.py")],
        cwd=str(ROOT),
        env=env,
        capture_output=True,
        text=True,
        timeout=300,
    )
    print(proc.stdout.strip())
    if proc.stderr.strip():
        print("STDERR:", proc.stderr.strip())

    # 5. 启动后置校验（给子进程一点注册时间）
    time.sleep(3)
    print("--- 启动后状态 ---")
    for name, finder in KILL_ORDER:
        print(f"  {name:<10} pid={finder()}")
    print(f"  内存已用 {psutil.virtual_memory().percent:.1f}%")
    print("done")
    return 0


if __name__ == "__main__":
    sys.exit(main())
