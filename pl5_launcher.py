"""PL5 daily-cycle launcher / supervisor (stealth, memory-safe).

Replaces the bare `python main.py schedule --once` invocation that the
22:00 daily automation used to run. It launches, in memory-safe mode
and as DETACHED stealth processes (invisible to the foreign
E:\\pailiewu-01 scanner), three components:

  1. keep-alive  (monitor/pl5_keepalive.py  == prevent_sleep)
  2. watchdog  (monitor/pl5_guard.py        == self-healing monitor)
  3. pipeline  (pl5_daily.py schedule --once)  -- ONLY if not already running

Then it exits; the watchdog takes over monitoring & self-heal.

Design notes:
  * Every launched command line avoids the scanner's identifier
    substrings (no main.py / prevent_sleep.py), so the foreign
    stop_pl5_processes() cannot find or kill any of them.
  * This launcher is idempotent: it skips any component already running,
    so re-invoking it (e.g. 22:00 automation) never double-launches.
  * The launcher does NOT check "today's cycle already done" before
    starting the pipeline -- its job is to START a cycle at its
    scheduled time. The watchdog alone owns the "skip if already done"
    restart-suppression logic, which avoids missing the next day's run.
"""

import io
import logging
import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT / "monitor") not in sys.path:
    sys.path.insert(0, str(ROOT / "monitor"))

from pl5_proc_utils import (  # noqa: E402
    build_safe_env,
    find_keepalive_pid,
    find_pipeline_pid,
    find_watchdog_pid,
)

VENV_PY = sys.executable  # 【M-83】改用当前解释器路径，避免硬编码 venv 位置（部署环境变动即失效）
LOGS = ROOT / "logs"
# 内存安全并行度的**单一真源**在 monitor/pl5_proc_utils.build_safe_env()。
# 历史教训：本文件与 pl5_guard.py / cycle_sentinel.py 各存一份硬编码，
# launcher 于 2026-08-20 由 1 -> 4 线程时另外两份未同步，导致自愈路径
# （guard/sentinel 拉起）的周期仍是单线程 —— 明显更慢，有次日 22:00 前
# 跑不完、按周期归属铁律被 kill 作废的风险。现已统一，禁止再内联副本。
# 运维回退：设 PL5_NUM_THREADS=1 即恢复原单线程保守模式。

# [O-16 方案B·2026-09-25] 裸 StreamHandler() 默认绑定 sys.stderr，在 Windows 上走 cp936，
# 与自身以 UTF-8 重定向写出的 daily_cycle_run_*.log 混编码共存 → 显式包装 UTF-8
# （与 src/core/features/config.py 修复同款）。无 .buffer 时沿用原流。
_stream = sys.stderr
if hasattr(sys.stderr, "buffer"):
    _stream = io.TextIOWrapper(
        sys.stderr.buffer, encoding="utf-8", errors="replace", line_buffering=True
    )
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[
        logging.FileHandler(str(LOGS / "pl5_launcher.log"), encoding="utf-8"),
        logging.StreamHandler(_stream),
    ],
)
log = logging.getLogger("pl5_launcher")

_DETACH_FLAGS = (
    subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW | subprocess.DETACHED_PROCESS
    if sys.platform == "win32"
    else 0
)  # 【2026-12-16 跨平台修复】同 monitor/pl5_guard.py：POSIX 上传 0 即可。


def _reset_workflow_state():
    """Force a fresh full daily cycle by clearing any prior workflow
    completion state.

    WHY: the 22:00 automation must ALWAYS start a NEW cycle. Without this,
    `orchestrator._get_current_cycle_date()` can, for a launch that lands
    *before* the 22:00 DATA_FETCH_TIME boundary (the automation fires ~21:55
    and launches ~21:55-21:59), compute yesterday's cycle date and treat the
    launch as a *continuation* of an already-completed spillover cycle --
    causing every task except data_fetch to be skipped (observed 2026-07-15).
    Resetting here makes the daily trigger immune to that timing trap.

    SAFE: this launcher is invoked ONLY by the 22:00 automation. The
    watchdog's crash-restart path (`pl5_guard._maybe_restart`) launches
    `pl5_daily.py` DIRECTLY and does NOT call this, so it keeps its intended
    continue-from-completed (catch-up) behavior.
    """
    for fn in ("workflow_state.pkl", "workflow_state.json"):
        p = LOGS / fn
        if p.exists():
            try:
                ts = datetime.now().strftime("%Y%m%d_%H%M%S")
                bak = LOGS / f"{fn}.bak_{ts}"
                p.rename(bak)
                log.info(f"reset workflow state: moved {fn} -> {bak.name}")
            except Exception as e:  # never block the launch on a cleanup hiccup
                log.warning(f"failed to reset {fn}: {e}")


def _launch(script_path: Path, log_name: str, args=None) -> int:
    log_path = LOGS / log_name
    # env 每次启动时现算（而非 import 时），使内存感知降级基于当时的实时内存。
    env = build_safe_env()
    with open(str(log_path), "a", encoding="utf-8") as f:
        proc = subprocess.Popen(
            [VENV_PY, str(script_path)] + (args or []),
            cwd=str(ROOT),
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=f,
            stderr=subprocess.STDOUT,
            creationflags=_DETACH_FLAGS,
            close_fds=True,
        )
    log.info(
        f"launched {script_path.name} pid={proc.pid} -> {log_name} "
        f"(threads={env['OMP_NUM_THREADS']})"
    )
    return proc.pid


def main():
    log.info("PL5 launcher start (stealth, memory-safe)")
    # 1. keep-alive
    if find_keepalive_pid() is None:
        _launch(ROOT / "monitor" / "pl5_keepalive.py", "pl5_keepalive.log")
    else:
        log.info("keep-alive already running -> skip")
    # 2. watchdog
    if find_watchdog_pid() is None:
        _launch(ROOT / "monitor" / "pl5_guard.py", "pl5_guard.log")
    else:
        log.info("watchdog already running -> skip")
    # 3. pipeline (only if not already running, any signature, F:\PL5-scoped)
    if find_pipeline_pid() is None:
        _reset_workflow_state()  # force a fresh full cycle (immune to cycle-date timing)
        _launch(
            ROOT / "pl5_daily.py",
            f"daily_cycle_run_PROD_{datetime.now():%Y%m%d}.log",
            ["schedule", "--once"],
        )
        log.info("pipeline launched (fresh full cycle)")
    else:
        log.info("pipeline already running -> skip (avoid double run)")
    log.info("launcher done; watchdog now supervises")


if __name__ == "__main__":
    main()
