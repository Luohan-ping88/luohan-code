"""Shared process detection for the PL5 isolation layer (stealth signatures).

All detection is scoped to OUR workspace (F:\\PL5) by checking the
command line / cwd for the F:\\PL5 root, so we never mistake the
foreign E:\\pailiewu-01 processes for our own (and never touch them).
"""

import os
from pathlib import Path

import psutil
import msvcrt
import time
import contextlib

ROOT_MARKERS = ("f:\\pl5", "f:/pl5")
ROOT_CWDS = ("f:/pl5", "f:\\pl5")


def _cl_tokens(p):
    """Lowercased cmdline tokens of process p, or [] on failure."""
    try:
        cl = p.info.get("cmdline") or []
    except Exception:
        return []
    if isinstance(cl, (list, tuple)):
        return [str(x).lower() for x in cl]
    return [str(cl).lower()]


def _script_basenames(cl_tokens):
    """Basename (path-stripped, lowercased) of each cmdline token."""
    out = []
    for t in cl_tokens:
        norm = t.replace("\\", "/")
        out.append(norm.rsplit("/", 1)[-1])
    return out


def _is_our_workspace(cl_tokens, proc) -> bool:
    """判定进程属于本工作区：cmdline 含根标记，或 cwd 命中本仓库目录。"""

    joined = " ".join(cl_tokens)
    if any(m in joined for m in ROOT_MARKERS):
        return True
    try:
        return proc.cwd().lower() in ROOT_CWDS
    except Exception:
        return False


# Exact script signatures (token/basename match) -- deliberately NOT substring.
# Substring matching (`"pl5_daily.py" in cl`) previously 误杀:
#   * a backup `pl5_daily.py.bak` run with `schedule`
#   * an unrelated `main.py schedule` experiment under F:\PL5
#   * any path whose substring happened to contain these names
# `main.py schedule --once` is a FORBIDDEN legacy launcher (ops memory), so it
# is intentionally no longer matched -- only the sanctioned `pl5_daily.py`
# live signature counts as the pipeline.
_PIPELINE_SCRIPTS = ("pl5_daily.py",)
_KEEPALIVE_SCRIPTS = ("pl5_keepalive.py", "prevent_sleep.py")
_WATCHDOG_SCRIPTS = ("pl5_guard.py",)


# ---------------------------------------------------------------------------
# 跨进程启动互斥锁（F-8 修复·2026-09-03）
# ---------------------------------------------------------------------------
# guard 与 sentinel 各自基于状态判定「pipeline 缺失 -> 重启」，存在 TOCTOU 竞态：
# 二者可能同时读到 pipeline 未运行，从而双拉周期抢 workflow_state/latest.json。
# 用 logs/cycle_launch.lock 上的 OS 字节锁把「再判缺失 + 启动」做成跨进程原子操作。
# Windows 上 msvcrt.locking 在进程退出时由 OS 自动释放，无陈旧锁文件风险。
_CYCLE_LAUNCH_LOCK_PATH = Path(__file__).resolve().parent.parent / "logs" / "cycle_launch.lock"


class CycleLaunchLockBusy(Exception):
    """另一启动器(guard/sentinel)正持有 cycle_launch 锁，本次应跳过启动决策。"""


@contextlib.contextmanager
def cycle_launch_lock(timeout: float = 3.0):
    """跨进程互斥上下文：进入即尝试获取 logs/cycle_launch.lock 的独占字节锁。

    用法：
        try:
            with cycle_launch_lock():
                if find_pipeline_pid() is not None:
                    return  # 另一启动器已拉起，跳过
                _launch(...)  # 仅一个启动器能到达这里
        except CycleLaunchLockBusy:
            return  # 让持有锁的启动器负责
    """
    _CYCLE_LAUNCH_LOCK_PATH.parent.mkdir(parents=True, exist_ok=True)
    f = open(str(_CYCLE_LAUNCH_LOCK_PATH), "a+b")
    acquired = False
    try:
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
                acquired = True
                break
            except (OSError, IOError):
                time.sleep(0.05)
        if not acquired:
            raise CycleLaunchLockBusy("cycle_launch lock busy (another launcher active)")
        try:
            yield
        finally:
            try:
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
            except (OSError, IOError) as e:
                import sys as _sw; print(f"[pl5_proc_utils.py:L112] 静默异常已留痕: {e!r}", file=_sw.stderr)
    finally:
        f.close()


def _matches(p, scripts, require_schedule):
    """Return p.info['pid'] if p is one of `scripts` under F:\\PL5, else None."""
    try:
        toks = _cl_tokens(p)
        if "python" not in (p.info.get("name") or "").lower():
            return None
        bases = _script_basenames(toks)
        if not any(s in bases for s in scripts):
            return None
        if require_schedule and "schedule" not in toks:
            return None
        if not _is_our_workspace(toks, p):
            return None
        return p.info["pid"]
    except Exception:
        return None


def find_pipeline_pid():
    """PID of the running PL5 daily pipeline (`pl5_daily.py schedule`), F:\\PL5-scoped.

    Token/basename match only -- never substring -- so backups, experiments,
    and unrelated `main.py` runs are NOT mistaken for the live pipeline.
    Returns None if not running.
    """
    for p in psutil.process_iter(["pid", "name", "cmdline"]):
        pid = _matches(p, _PIPELINE_SCRIPTS, require_schedule=True)
        if pid is not None:
            return pid
    return None


def find_keepalive_pid():
    """PID of our keep-alive process (pl5_keepalive.py OR prevent_sleep.py), F:\\PL5-scoped."""
    for p in psutil.process_iter(["pid", "name", "cmdline"]):
        pid = _matches(p, _KEEPALIVE_SCRIPTS, require_schedule=False)
        if pid is not None:
            return pid
    return None


def find_watchdog_pid():
    """PID of our watchdog (pl5_guard.py), F:\\PL5-scoped."""
    for p in psutil.process_iter(["pid", "name", "cmdline"]):
        pid = _matches(p, _WATCHDOG_SCRIPTS, require_schedule=False)
        if pid is not None:
            return pid
    return None


CYCLE_BOUNDARY_HOUR = 22  # daily cycle starts at 22:00 (== DATA_FETCH_TIME)


def current_cycle_start(now=None):
    """Start instant of the daily cycle window that `now` belongs to.

    A PL5 cycle spans 22:00 on day D through ~08:00-13:00 on day D+1, so the
    natural window boundary is 22:00 -- NOT midnight.
    """
    from datetime import datetime, timedelta

    now = now or datetime.now()
    boundary = now.replace(hour=CYCLE_BOUNDARY_HOUR, minute=0, second=0, microsecond=0)
    if now < boundary:
        boundary -= timedelta(days=1)
    return boundary


def today_cycle_done(status_path, now=None) -> bool:
    """True if the cycle for the CURRENT 22:00-anchored window already
    succeeded.

    WHY not `last_successful_run.date() == today` (the previous logic):
      a daytime catch-up run that succeeds at, say, 13:05 stamps
      `last_successful_run` with today's date, which made this gate return
      True for the whole rest of the day -- including the 22:00-23:59 window.
      L1 (pl5_guard) and L2 (cycle_sentinel) therefore refused to restart the
      *official* 22:00 round if it crashed, and only recovered after midnight
      flipped the date, delaying the real cycle by up to 2 hours
      (observed 2026-08-03 -> 2026-08-04).

    Window-anchored semantics fix every case:
      * before 22:00  -> window = yesterday 22:00; a morning success counts
        as done, so no redundant daytime cycle is started.
      * after 22:00   -> window = today 22:00; a 13:05 success no longer
        counts, so a crashed official round IS restarted.
    """
    try:
        import json
        from datetime import datetime

        data = json.loads(Path(status_path).read_text(encoding="utf-8"))
        ts = data.get("last_successful_run")
        if not ts:
            return False
        dt = datetime.fromisoformat(ts)
        return dt >= current_cycle_start(now or datetime.now())
    except Exception:
        return False


# ---------------------------------------------------------------------------
# Memory-safe child environment -- SINGLE SOURCE OF TRUTH
# ---------------------------------------------------------------------------
# WHY THIS EXISTS (2026-09-01): pl5_launcher.py, pl5_guard.py and
# monitor/cycle_sentinel.py each carried their OWN hardcoded copy of these
# thread-limit env vars. When the launcher moved 1 -> 4 threads (2026-08-20,
# balance point for 8 logical cores / ~7.9GB RAM) the other two were left at 1.
# Result: any cycle launched by the self-heal path (guard / sentinel) ran
# single-threaded -- materially slower, and therefore at risk of not finishing
# before the next 22:00 anchor, where the cycle-ownership rule forces a kill
# and the whole round is wasted.
#
# Duplicated literals drift; one shared builder cannot. All three entry points
# MUST call build_safe_env() when launching a child. Do not reintroduce inline
# copies of these env vars.

# Fast/quick-mode switches that must never leak into a production child.
FAST_MODE_FLAGS = ("PL5_FAST_TRAIN", "PL5_SKIP_ENTROPY_V12", "PL5_FAST")

# Operator override, e.g. PL5_NUM_THREADS=1 restores the old conservative mode.
NUM_THREADS_ENV = "PL5_NUM_THREADS"

# Vetted default (2026-08-20): thread-level OMP/BLAS/MKL workers share memory,
# so going 1 -> 4 adds only modest footprint while cutting wall-clock.
DEFAULT_NUM_THREADS = 4

# Memory-aware degradation: if RAM is already this (>=) percent used at launch
# time, fall back to CONSERVATIVE_NUM_THREADS. With only ~7.9GB, spawning a
# 4-thread child on top of an already-swollen footprint is exactly how we OOM
# (observed 2026-09-01 17:00: an auxiliary script was OOM-killed twice while
# the pipeline was running at 81.3% used).
HIGH_MEM_USED_PCT = 80.0
CONSERVATIVE_NUM_THREADS = 1

THREAD_ENV_KEYS = (
    "LOKY_MAX_CPU_COUNT",
    "OMP_NUM_THREADS",
    "OPENBLAS_NUM_THREADS",
    "MKL_NUM_THREADS",
    "NUMEXPR_NUM_THREADS",
)


def _mem_used_pct():
    """Currently-used RAM as a percentage, or None if unavailable."""
    try:
        return psutil.virtual_memory().percent
    except Exception:
        return None


def resolve_num_threads(env=None, default=None, high_mem_pct=None, low_threads=None):
    """Thread budget (as str) for a PL5 child process.

    Precedence:
      1. PL5_NUM_THREADS override (explicit operator intent always wins)
      2. memory-aware degradation (RAM already tight -> conservative)
      3. DEFAULT_NUM_THREADS

    Returned as a string because every consumer drops it into an env var.
    """
    src = os.environ if env is None else env
    default = DEFAULT_NUM_THREADS if default is None else default
    high_mem_pct = HIGH_MEM_USED_PCT if high_mem_pct is None else high_mem_pct
    low_threads = CONSERVATIVE_NUM_THREADS if low_threads is None else low_threads

    override = src.get(NUM_THREADS_ENV)
    if override:
        override = str(override).strip()
        # Ignore a malformed override rather than feeding garbage to BLAS.
        if override.isdigit() and int(override) >= 1:
            return override

    used = _mem_used_pct()
    if used is not None and used >= high_mem_pct:
        return str(low_threads)
    return str(default)


def build_safe_env(base=None):
    """Env for a PL5 child process: memory-safe thread limits + fast-mode
    flags stripped. Shared by pl5_launcher.py, pl5_guard.py and
    monitor/cycle_sentinel.py.

    Call this at LAUNCH time (not import time) so the memory reading is fresh
    for every (re)launch.
    """
    env = dict(os.environ if base is None else base)
    threads = resolve_num_threads(env=env)
    for key in THREAD_ENV_KEYS:
        env[key] = threads
    for flag in FAST_MODE_FLAGS:
        env.pop(flag, None)
    return env


# ---------------------------------------------------------------------------
# Pre-cycle audit gate (2026-09-05) -- SINGLE SOURCE OF TRUTH
# ---------------------------------------------------------------------------
# 客户要求（2026-09-05 23:11）：22:00 锚点体系不变，但主链必须等「启动前全自动
# 排查修复」彻底完成后再拉起——保证主链启动的是健康系统，不带着问题执行。
#
# 机制：pre_cycle_deep_audit.py 运行期间在 logs/pre_cycle_audit.lock 持锁；
# guard / sentinel 在拉起 pipeline 前先查本锁（两处调用方禁止内联副本）：
#   * 锁新鲜（mtime <= PRE_AUDIT_LOCK_FRESH_SEC）   -> 推迟拉起（排查进行中）
#   * 锁标记 blocked 且未过 valid_until             -> 本轮禁拉起（GATE_BLOCK）
#   * 锁老化 / blocked 过期                          -> 视为 stale 清除，
#     恢复常规自愈（排查进程崩溃的最坏情况是主链晚 ~45min 启动，不是永锁）
# 历史教训对齐：与 build_safe_env 同理——guard 与 sentinel 曾因内联副本漂移
# 出事（2026-09-01），锁逻辑必须单源。

import json as _json
from datetime import datetime as _dt

# 默认 logs/pre_cycle_audit.lock；PL5_AUDIT_LOCK_PATH 环境变量可覆盖
# （测试隔离用——测试进程设 env 指 tmp 目录，绝不触碰生产锁文件）。
PRE_AUDIT_LOCK_PATH = Path(
    os.environ.get("PL5_AUDIT_LOCK_PATH")
    or (Path(__file__).resolve().parent.parent / "logs" / "pre_cycle_audit.lock")
)
PRE_AUDIT_LOCK_FRESH_SEC = 45 * 60  # 排查预算 30min + 缓冲 15min


def _audit_lock_read():
    """Parse the lock file, or None on missing/corrupt (half-written JSON is
    handled by the freshness window, not trusted)."""
    try:
        return _json.loads(PRE_AUDIT_LOCK_PATH.read_text(encoding="utf-8"))
    except Exception:
        return None


def _audit_lock_unlink():
    """删除启动前排查锁文件；OSError 静默（锁可能已被他方清理）。"""

    with contextlib.suppress(OSError):
        PRE_AUDIT_LOCK_PATH.unlink()


def pre_audit_lock_active():
    """True -> caller (guard/sentinel) MUST NOT launch the pipeline now.

    Deleting a stale lock here is safe and intentional: the audit process
    refreshes nothing once dead, so an old lock must never wedge the
    self-heal loop.
    """
    try:
        age = time.time() - PRE_AUDIT_LOCK_PATH.stat().st_mtime
    except OSError:
        return False

    data = _audit_lock_read()
    if data and data.get("blocked"):
        exp = None
        try:
            vu = data.get("valid_until")
            exp = _dt.fromisoformat(vu) if vu else None
        except Exception:
            exp = None
        if exp is not None:
            if _dt.now() < exp:
                return True
            _audit_lock_unlink()  # GATE_BLOCK 已过期 -> 恢复常规自愈
            return False
        # blocked 但 valid_until 不可解析 -> 落到普通新鲜窗口（防永久禁启动）

    if age <= PRE_AUDIT_LOCK_FRESH_SEC:
        return True  # 排查进行中（或半截锁未老化，保守推迟）

    _audit_lock_unlink()  # stale -> 清除
    return False


def write_audit_lock(blocked=False, valid_until=None, reason="", pid=None):
    """Create/overwrite the audit gate lock. Used by pre_cycle_deep_audit.py
    (running phase) and scripts/audit_gate_lock.py CLI."""
    payload = {
        "pid": pid if pid is not None else os.getpid(),
        "created": _dt.now().isoformat(timespec="seconds"),
        "blocked": bool(blocked),
        "valid_until": valid_until,
        "reason": reason,
    }
    PRE_AUDIT_LOCK_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = PRE_AUDIT_LOCK_PATH.with_suffix(".tmp")
    tmp.write_text(_json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, PRE_AUDIT_LOCK_PATH)  # 原子写（对齐 run-lock 加固纪律）
    return payload