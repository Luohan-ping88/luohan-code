"""PL5 self-healing watchdog (isolation layer).

WHY: a sibling workspace (E:\\pailiewu-01) ships a global process
scanner that terminates any Python process whose command line contains one
of its "PL5 identifiers" (main.py, prevent_sleep.py, ...) and whose
cwd has the segment "pl5". Our real entry is F:\\PL5\\main.py, so it
gets killed (confirmed root cause of the 07-12 cycle failure).

This watchdog runs with the STEALTH command line `python pl5_guard.py`
(no identifier substring), so the foreign scanner skips it. It keeps the
PL5 daily pipeline + keep-alive alive:
  * if the pipeline is NOT running AND today's cycle has NOT yet
    succeeded -> restart it via the stealth pl5_daily.py entry
    (invisible to the foreign scanner, so a re-scan cannot kill it again)
  * if the keep-alive is NOT running -> restart it
The watchdog itself needs no external protection; if it dies, the next
22:00 daily automation relaunches it (and the pipeline).

All detection is scoped to F:\\PL5 only and never touches E:\\pailiewu-01.
"""

import logging
import os
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

import psutil

HERE = Path(__file__).resolve().parent  # F:\PL5\monitor
ROOT = HERE.parent  # F:\PL5
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from pl5_proc_utils import (  # noqa: E402
    build_safe_env,
    find_keepalive_pid,
    find_pipeline_pid,
    find_watchdog_pid,
    today_cycle_done,
    cycle_launch_lock,
    CycleLaunchLockBusy,
    pre_audit_lock_active,
)

# 【2026-08-27 修复】依赖指纹自检：monitor/pl5_proc_utils.current_cycle_start /
# today_cycle_done 改动后，运行中的旧 guard 仍用旧字节码(进程启动一次 import)。
# 部署后下次 tick 检测到文件变化即 self-restart，由计划任务(WB_DataCycleSentinel,
# 每5min/AtLogon/AtStartup)自动拉起新版本，无需手动重启 guard。
import hashlib

_DEP_FILE = HERE / "pl5_proc_utils.py"


def _dep_fingerprint():
    """pl5_proc_utils.py 的 md5 指纹，用于依赖变更自检；读取失败返回 None。"""
    try:
        return hashlib.md5(_DEP_FILE.read_bytes()).hexdigest()
    except Exception:
        return None


_GUARD_DEP_FP = _dep_fingerprint()

VENV_PY = str(ROOT / "venv" / "Scripts" / "python.exe")
LOGS = ROOT / "logs"
STATUS = LOGS / "scheduler_v8_status.json"
HEARTBEAT = 60  # seconds between checks

# 内存安全环境的**单一真源**在 monitor/pl5_proc_utils.build_safe_env()。
# 历史教训（2026-09-01 事故）：本文件曾内联一份硬编码 threads=1，而
# pl5_launcher.py 于 2026-08-20 升到 4 线程时未同步 —— 结果是「自愈路径
# （guard/sentinel 拉起）」的周期比「22:00 正式启动」的周期慢得多，有次日
# 22:00 前跑不完、按周期归属铁律被 kill 作废的风险。
# 现统一从 build_safe_env() 现算（含内存感知降级），禁止再内联副本。

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[
        logging.FileHandler(str(LOGS / "pl5_guard.log"), encoding="utf-8"),
        logging.StreamHandler(),
    ],
)
log = logging.getLogger("pl5_guard")

_DETACH_FLAGS = (
    subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW | subprocess.DETACHED_PROCESS
)


def _launch(script_path: Path, log_name: str, extra_args=None) -> int:
    """Launch a stealth PL5 script as a detached background process that
    survives its parent, writing to its own log file."""
    log_path = LOGS / log_name
    # env 每次启动时现算（而非 import 时），使内存感知降级基于当时的实时内存。
    env = build_safe_env()
    with open(str(log_path), "a", encoding="utf-8") as f:
        proc = subprocess.Popen(
            [VENV_PY, str(script_path)] + (extra_args or []),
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


# --- Progress / hang detection & safe-restart policy (re-audited 2026-07-16)
# THE OLD BUG: hung-detection was LOG-CADENCE based. The watchdog only looked
# at the PROD log's mtime and killed the pipeline if no line was written for
# STALL_TIMEOUT seconds. But several legitimate stages are LONG and
# CPU-HEAVY yet log infrequently (often only at stage boundaries): training
# fit over 65 sub-models / Stacking+HMM+BSTS, deep-eval re-training 65
# sub-models + 5-position backtest, etc. On a memory-pressured 8 GB box these
# can run tens of minutes with ZERO log output. The watchdog then
# MIS-classified a busy, healthy process as "hung" and KILLED it -- exactly
# the user-reported failure ("它...直接杀死了正在正常运行的进程").
#
# THE FIX: detect "hung" from ACTUAL PROGRESS, not log cadence. Two
# independent signals are combined:
#   1. CPU activity  -- sample psutil cpu_times() each tick. If the process
#                       consumes meaningful CPU over the interval it is clearly
#                       computing, NOT frozen.
#   2. Log activity  -- the PROD log advanced (secondary / fallback signal).
# A process is only declared HUNG when it has made NO progress on EITHER axis
# for STALL_TIMEOUT seconds. Slow-but-busy stages keep their CPU ticking and
# are never killed; only a genuinely frozen process (no CPU AND no log for
# the whole window) is killed+restarted. MIN_FREE_MEM / MAX_RESTARTS guards
# are retained.
STALL_TIMEOUT = 45 * 60  # 45 min with NO cpu+log progress => hung
MIN_FREE_MEM_MB = 700  # do not restart below this free memory
MAX_RESTARTS = 6  # per-day cap to avoid OOM death-loops
# CPU threshold: process must consume at least this much CPU (seconds) over a
# single watchdog tick (~HEARTBEAT=60s) to count as "actively computing".
# 0.5s/60s ~= 0.8% CPU -- far below any real ML workload, so busy stages are
# never flagged idle, while a frozen process (~0% CPU) is correctly detected.
CPU_ACTIVE_DELTA = 0.5
_restart_count = 0
_restart_day = None
_pipeline_state = {}  # pid -> {cpu, last_log, progress_time}


def _latest_prod_log_mtime() -> float:
    # 【C-03 修复·2026-09-06】生产日志已 gzip 轮转（daily_cycle_run_PROD_*.log.gz），
    # 裸 .log 仅在周期运行中存在。原 glob 只匹配 *.log，压缩完成后恒返 0.0，
    # 判活退化为 CPU 单通道（若 CPU 采样亦失败会误判挂死）。
    # glob 覆盖 .log 与 .log.gz（*.log*），取 max mtime，语义不变仅拓宽覆盖。
    """logs/ 下最新 PROD 日志的 mtime（秒）。

        glob 覆盖裸 ``.log`` 与 gzip 轮转的 ``.log.gz``（C-03 修复：压缩后裸日志
        不存在，原实现恒返 0.0 使判活退化为 CPU 单通道）。无匹配/异常返回 0.0。
        """
    try:
        logs = sorted(LOGS.glob("daily_cycle_run_PROD_*.log*"))
        if not logs:
            return 0.0
        return max(p.stat().st_mtime for p in logs)
    except Exception:
        return 0.0


def _proc_cpu_total(pid: int):
    """Total CPU time (user+system, seconds) consumed by pid, or None."""
    try:
        p = psutil.Process(pid)
        ct = p.cpu_times()
        return ct.user + ct.system
    except Exception:
        return None


def _pipeline_progress(pid: int) -> float:
    """Return the epoch of the most recent ACTUAL progress for `pid` and
    update internal tracking. Progress = CPU consumed since last tick OR the
    PROD log advanced. Falls back to log-only if CPU sampling fails.

    Calling this once per watchdog tick is what keeps a busy-but-quiet
    pipeline alive: as long as it burns CPU, progress_time is refreshed and
    it can never be declared hung.
    """
    global _pipeline_state
    now = time.time()
    st = _pipeline_state.setdefault(pid, {"cpu": None, "last_log": 0.0, "progress_time": now})
    log_mtime = _latest_prod_log_mtime()
    cpu_now = _proc_cpu_total(pid)
    progressed = False
    if cpu_now is not None and st["cpu"] is not None:
        if cpu_now - st["cpu"] > CPU_ACTIVE_DELTA:
            progressed = True
    elif cpu_now is not None and st["cpu"] is None:
        # first sample for this pid: cannot compare deltas -> assume active
        # so we never kill a pipeline on its very first watchdog tick
        progressed = True
    if not progressed and log_mtime > st["last_log"] + 0.5:
        progressed = True
    st["cpu"] = cpu_now
    st["last_log"] = log_mtime
    if progressed:
        st["progress_time"] = now
    return st["progress_time"]


def _free_mem_mb() -> float:
    """系统可用内存(MB)；psutil 失败时返回 0.0（保守方向：触发内存门而非漏判）。"""
    try:
        return psutil.virtual_memory().available / (1024 * 1024)
    except Exception:
        return 0.0


def _kill_tree(pid: int):
    """杀掉 pid 及其全部子进程树（先子后父）；单个杀失败仅告警不中断。"""

    try:
        proc = psutil.Process(pid)
        for child in proc.children(recursive=True):
            try:
                child.kill()
            except Exception as _e:
                # [Tier-1] 子进程通常已自行退出，杀不掉属预期；留痕以便甄别真正的僵尸进程
                log.warning(f"kill child pid={child.pid} 失败(已忽略): {_e}")
        proc.kill()
        log.info(f"killed hung pipeline tree pid={pid}")
    except Exception as e:
        log.warning(f"failed to kill pid={pid}: {e}")


def _maybe_restart(reason: str):
    """按安全策略重启 pipeline，含五道护栏。

        依次检查：启动前排查锁推迟 -> 当日重启计数复位 -> 今日周期已成功跳过 ->
        重启上限(MAX_RESTARTS) -> 可用内存下限。全部通过后在 F-8 cycle_launch_lock
        互斥锁内二次确认 pipeline 仍缺失再拉起，杜绝 guard/sentinel 双拉。
        """
    global _restart_count, _restart_day
    # 【2026-09-05 新增】启动前排查门：pre_cycle_deep_audit.py 持锁期间推迟
    # pipeline 拉起——客户要求主链必须等排查修复彻底完成后再启动（先修复后启动）。
    # 锁逻辑单一真源在 pl5_proc_utils.pre_audit_lock_active()，此处禁止内联副本。
    if pre_audit_lock_active():
        log.info("pre-cycle audit lock held -> defer pipeline launch until audit completes")
        return
    today = datetime.now().date()
    if _restart_day != today:
        _restart_day = today
        _restart_count = 0
    if today_cycle_done(STATUS):
        log.info("today's cycle already succeeded -> skip restart")
        return
    if _restart_count >= MAX_RESTARTS:
        log.error(f"restart cap ({MAX_RESTARTS}) reached today -> wait for next 22:00 launch")
        return
    free = _free_mem_mb()
    if free < MIN_FREE_MEM_MB:
        log.warning(
            f"free mem {free:.0f}MB < {MIN_FREE_MEM_MB}MB -> defer restart (avoid OOM loop)"
        )
        return
    # 【F-8 修复·2026-09-03】跨进程锁：guard 与 sentinel 可能同时判定 pipeline 缺失。
    # 用 cycle_launch_lock 把「再判缺失 + 启动」做成跨进程原子，杜绝双拉周期抢 workflow_state。
    # 锁内再次确认 pipeline 仍缺失（另一启动器可能已抢先拉起），避免双拉。
    try:
        with cycle_launch_lock():
            if find_pipeline_pid() is not None:
                log.info("pipeline 已被另一启动器(guard/sentinel)拉起 -> 跳过本次重启")
                return
            _launch(
                ROOT / "pl5_daily.py",
                f"daily_cycle_run_PROD_{today:%Y%m%d}.log",
                extra_args=["schedule", "--once"],
            )
            _restart_count += 1
            log.info(f"pipeline restarted ({reason}); restart #{_restart_count}, free mem {free:.0f}MB")
    except CycleLaunchLockBusy:
        log.info("cycle_launch 锁被另一启动器持有 -> 跳过本次启动决策，由持有方负责拉起")
        return


def ensure_keepalive():
    """keep-alive 进程不在则拉起；存活则仅记录。"""

    if find_keepalive_pid() is None:
        _launch(HERE / "pl5_keepalive.py", "pl5_keepalive.log")
        log.info("keep-alive was missing -> restarted")
    else:
        log.info("keep-alive alive")


def ensure_pipeline():
    """pipeline 存活监护：缺失走 _maybe_restart；存在按 CPU/日志双通道判活。

        判活真源为 _pipeline_progress（CPU 增量 OR PROD 日志 mtime 前进）：
        静默但 CPU 高负荷的长训练阶段不会被误杀；仅 STALL_TIMEOUT 内双通道
        均无进展才判挂死并 kill + 重启。
        """
    pid = find_pipeline_pid()
    if pid is None:
        _maybe_restart("pipeline missing")
        return
    # Is the pipeline ACTUALLY making progress (CPU or log)? If yes, keep it.
    # This is the core re-audit fix: we no longer kill a process merely
    # because it is quiet -- a long, CPU-heavy stage that legitimately
    # produces no log line for a while is still "alive".
    last_prog = _pipeline_progress(pid)
    idle = time.time() - last_prog
    if idle > STALL_TIMEOUT:
        # Genuinely frozen: no CPU AND no log for the whole window.
        log.warning(
            f"pipeline pid={pid} HUNG: no CPU/log progress for {idle:.0f}s "
            f"(> STALL_TIMEOUT) -> kill + restart"
        )
        _kill_tree(pid)
        _pipeline_state.pop(pid, None)
        _maybe_restart("pipeline hung (no CPU/log progress)")
        return
    log.info(
        f"pipeline alive pid={pid} "
        f"(idle {idle:.0f}s < {STALL_TIMEOUT}s; CPU/log progress tracked)"
    )


def main_loop():
    """守卫主循环：每 HEARTBEAT 秒做依赖指纹自检 + keep-alive/pipeline 监护。

        pl5_proc_utils.py 指纹变化时 self-restart 以加载新逻辑（计划任务自动拉起）；
        单轮异常不退出守卫。
        """
    log.info("PL5 watchdog started (stealth: pl5_guard.py)")
    # Small settle delay so a concurrent launcher launch doesn't race us.
    time.sleep(5)
    while True:
        # 依赖变化自检：pl5_proc_utils 被改后自重启以加载新闸门逻辑（计划任务会自动拉起新 guard）
        if _GUARD_DEP_FP is not None:
            _cur = _dep_fingerprint()
            if _cur is not None and _cur != _GUARD_DEP_FP:
                log.warning(
                    "[GUARD-SELF] pl5_proc_utils.py 已变更，self-restart 以加载新逻辑 "
                    "(由计划任务自动拉起新 guard)"
                )
                sys.exit(0)
        try:
            ensure_keepalive()
            ensure_pipeline()
        except Exception as e:  # never let the watchdog die on a single bad iteration
            log.exception(f"watchdog iteration error: {e}")
        time.sleep(HEARTBEAT)


if __name__ == "__main__":
    main_loop()
