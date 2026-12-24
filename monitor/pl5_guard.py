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
23:01 daily automation relaunches it (and the pipeline).

All detection is scoped to F:\\PL5 only and never touches E:\\pailiewu-01.
"""

import logging
import os
import sys
import time
from datetime import datetime
from pathlib import Path

import psutil

HERE = Path(__file__).resolve().parent  # F:\PL5\monitor
ROOT = HERE.parent  # F:\PL5
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.core.utils.logger import get_logger  # noqa: E402  # O-32 补全：统一 PL5 命名空间（须在 ROOT 引导后导入）

from pl5_proc_utils import (  # noqa: E402
    find_keepalive_pid,
    find_pipeline_pid,
    find_watchdog_pid,
    launch_detached,
    today_cycle_done,
    cycle_launch_lock,
    CycleLaunchLockBusy,
    pre_audit_lock_active,
    read_audit_lock_info,
    MAX_PIPELINE_RESTARTS_PER_DAY,
    read_restart_cap,
    bump_and_check_restart_cap,
    interpreter_gate,
)

# 【2026-08-27 修复】依赖指纹自检：monitor/pl5_proc_utils.current_cycle_start /
# today_cycle_done 改动后，运行中的旧 guard 仍用旧字节码(进程启动一次 import)。
# 部署后下次 tick 检测到文件变化即 self-restart，由计划任务(WB_DataCycleSentinel,
# 每5min/AtLogon/AtStartup)自动拉起新版本，无需手动重启 guard。
import hashlib

_DEP_FILE = HERE / "pl5_proc_utils.py"

# 【O-62 2026-10-11 联合指纹】原指纹**只**覆盖 pl5_proc_utils.py，造成结构性盲区：
# guard 是常驻进程，本文件(pl5_guard.py)的字节码在启动时即固定，而它恰恰是唯一
# 执行指纹比对的地方 ⇒ **只改本文件的部署永远不可能触发自重载**。
# 实证：2026-10-10 commit 7d570a2 改了本文件（O-60 审计 defer 复述 30min->5min），
# guard PID 3768（2026-10-08 14:18:08 启动）此后连续 40h 仍跑旧逻辑 ——
# 行为级证据：23:13:57 打出唯一一条持锁 WARNING 后，23:14:58/23:16:00/23:17:02/
# 23:18:04/**23:19:06**（距上次 WARNING 309s ≥ 300s 复述间隔）5 个 tick 全部只有
# keep-alive，第二条 WARNING 从未出现 ⇒ 执行的是 30min 常量。
# 现在把本文件一并纳入指纹：任一文件变化 -> 下一个 tick self-restart。
_DEP_FILES = (HERE / "pl5_proc_utils.py", HERE / "pl5_guard.py")


def _dep_fingerprint():
    """pl5_proc_utils.py + pl5_guard.py 的**联合** md5 指纹；读取失败返回 None。"""
    try:
        _h = hashlib.md5()
        for _f in _DEP_FILES:
            _h.update(_f.read_bytes())
        return _h.hexdigest()
    except Exception as e:
        # [B-01 静默except加固] 控制流零变更：仍返回 None，仅补留痕。
        # 用内联 getLogger 而非模块级 log（本函数在 import 期（L69）先于 basicConfig 执行，
        # 此时 log 尚未绑定，引用会 NameError）。
        get_logger(__name__).warning(
            "[pl5_guard.py:L65] 依赖指纹读取失败(按 None 处理): %r", e
        )
        return None


_GUARD_DEP_FP = _dep_fingerprint()

VENV_PY = str(ROOT / "venv" / "Scripts" / "python.exe")
LOGS = ROOT / "logs"
STATUS = LOGS / "scheduler_v8_status.json"
HEARTBEAT = 60  # seconds between checks

# 内存安全环境的**单一真源**在 monitor/pl5_proc_utils.build_safe_env()。
# 历史教训（2026-09-01 事故）：本文件曾内联一份硬编码 threads=1，而
# pl5_launcher.py 于 2026-08-20 升到 4 线程时未同步 —— 结果是「自愈路径
# （guard/sentinel 拉起）」的周期比「23:01 正式启动」的周期慢得多，有次日
# 23:01 前跑不完、按周期归属铁律被 kill 作废的风险。
# （2026-10-28 启动锚点由 22:00 平移至 23:01：该风险窗口随之整体后移 61 分钟，
#   即从「次日 22:00 前跑不完」放宽为「次日 23:01 前跑不完」—— 窗口变宽，风险减轻，
#   但结论方向不变：自愈路径拉起的周期仍必须能在一个周期内跑完。）
# 现统一从 build_safe_env() 现算（含内存感知降级），禁止再内联副本。

# 【2026-10-27 O-54 澄清 · 死配置留痕】以下 basicConfig 配置的是 **Python root logger**，
# 而本进程实际使用的 `log = get_logger(__name__)` 属于 `PL5` 命名空间，且
# `PL5.propagate = False`（src/core/utils/logger.py:~114）→ 记录**不会**传播到 root。
# 故下面这个 FileHandler(logs/pl5_guard.log) **对本模块日志从未生效**（实测该文件里
# 绝大多数的 `[HH:MM:SS]` 行全部来自 stdout 重定向，而非此处 handler）。
#   pl5_guard.log 真实写入路径 = pl5_launcher.py:110-120 / cycle_sentinel.py:227 的
#   `_launch()` → `stdout=open(log,'a')`，格式由 CleanFormatter / DatedCleanFormatter 决定。
# 保留 basicConfig 仅作 **root 兜底**（第三方库 `logging.getLogger()` 仍能落盘），不删。
# ⛔ 不要据此认为「guard 日志由 logging FileHandler 写入」—— 曾因此误判取证口径
#    （2026-10-27 把 2026-10-04 的 defer 行当成当日，见 `_bind_dated_console_formatter`）。
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[
        logging.FileHandler(str(LOGS / "pl5_guard.log"), encoding="utf-8"),
        logging.StreamHandler(),
    ],
)
log = get_logger(__name__)


def _bind_dated_console_formatter() -> None:
    """把本进程的**控制台** handler 换成带日期格式（O-54 根因修复）。

    只作用于 `PL5` logger 的 StreamHandler（stdout），因此只影响被 `_launch()`
    重定向的 `logs/pl5_guard.log`（累积单文件，跨 3.5 个月无日期 ⇒ 取证必串日）。
    刻意**不改** `CleanFormatter` 本身：主链日志 `daily_cycle_run_PROD_*.log`
    同样是 stdout 重定向，格式一变会打坏 6 处行首解析器 + 1 个回归测试
    （`TS_HEAD`/`CYCLE_BANNER`/`cycle_cost_audit.TS_RE`/`feature_input_fingerprint.TS_RE`）。

    失败不致命：纯格式增强，异常时按原格式继续（门控逻辑零依赖）。
    """
    try:
        from src.core.utils.logger import DatedCleanFormatter

        # 从本模块 logger 向上找**持有 handler 的祖先**（即 PL5 根）。
        # 刻意不写 `logging.getLogger("PL5")` 字面量：O-37 回归锁
        # （tests/unit/test_o37_logger_namespace.py）要求 logger 字面量命名空间与
        # 模块路径一致，否则渲染标签漂移 —— 这里只是取祖先的 handler，不是新建
        # logger，用遍历可同时满足语义与约束。
        node = log
        seen: set[int] = set()
        while id(node) not in seen and not node.handlers and node.parent is not node:
            seen.add(id(node))
            node = node.parent

        for h in node.handlers:
            # FileHandler 是 StreamHandler 子类，必须排除，否则会改掉 system.log 的格式
            if isinstance(h, logging.StreamHandler) and not isinstance(
                h, logging.FileHandler
            ):
                h.setFormatter(DatedCleanFormatter())
    except Exception as e:
        log.warning("[O-54] 控制台日期格式绑定失败（按原格式继续，不影响门控）: %r", e)


_bind_dated_console_formatter()

# 【O-62 2026-10-11 启动留痕】把「本进程实际载入的自愈层源码 mtime + pid + 指纹」
# 打一条 INFO，使「改了自愈层但常驻进程没重载」从**推断**变成可直接比对的事实：
# 与 scripts/_recheck_selfheal_freshness.py 的进程 create_time 判据互为交叉验证。
# 纯留痕，零判定影响；失败不影响 guard 运行。
try:
    log.info(
        "[GUARD-START] pid=%s guard_py_mtime=%s proc_utils_mtime=%s dep_fp=%s",
        os.getpid(),
        datetime.fromtimestamp(
            (HERE / "pl5_guard.py").stat().st_mtime
        ).isoformat(timespec="seconds"),
        datetime.fromtimestamp(
            (HERE / "pl5_proc_utils.py").stat().st_mtime
        ).isoformat(timespec="seconds"),
        str(_GUARD_DEP_FP)[:8] if _GUARD_DEP_FP else "NA",
    )
except Exception as _e:  # 留痕失败绝不能拖垮 guard
    log.warning("[pl5_guard.py:L92] 启动留痕失败(不影响 guard 运行): %r", _e)


def _launch(script_path: Path, log_name: str, extra_args=None) -> int:
    """Launch a stealth PL5 script as a detached background process that
    survives its parent, writing to its own log file.

    实现已统一到 ``pl5_proc_utils.launch_detached``（2026-12-24 去重）：
    guard 与 sentinel 曾各持一份 Popen 参数副本，detach 语义一旦单侧漂移
    另一侧毫无感知（同 build_safe_env 的 2026-09-01 漂移教训）。
    """
    return launch_detached(
        VENV_PY,
        script_path,
        log_name,
        args=extra_args,
        root=ROOT,
        logs_dir=LOGS,
        logger=log,
    )


# --- 启动闭环参数（2026-12-24）--------------------------------------------
# babe859 引入了 monitor/cycle_recovery.py 的「诊断→修复→重启→判活」终态机，
# 但生产路径从未调用它 —— 拉起后没有任何判活，进程启动即崩（缺依赖/契约坏掉）
# 会被当成「已重启」，直到下一个 tick 再判 missing，反复烧配额。
# 现在 _maybe_restart 的拉起一律走该终态机，并对其时序参数留出可注入点
# （测试用 _recovery_sleep 归零，不产生真实退避等待）。
RECOVERY_ATTEMPTS = 2
RECOVERY_GRACE_SEC = 20.0
RECOVERY_POLL_SEC = 1.0
_recovery_sleep = time.sleep


def _pipeline_alive() -> bool:
    """判活唯一口径：能找到本工作区的 pipeline 进程（find_pipeline_pid 内部已限域）。"""
    return find_pipeline_pid() is not None


def _closed_loop_restart(reason: str) -> dict:
    """诊断→修复→重启→判活，**保证返回终态**（RESTARTED / SKIPPED / ESCALATED）。

    每次拉起都先原子占用共享配额；配额耗尽时由终态机做一次可审计 override
    （每启动轮一次，写 ``logs/restart_cap.json`` 的 overrides）。
    """
    from monitor.cycle_recovery import run as recovery_run

    def _launch_once():
        allowed, count = bump_and_check_restart_cap(MAX_RESTARTS)
        if not allowed:
            # 交给终态机判定：下一轮尝试前它会尝试一次 override，仍不行则 ESCALATED
            raise RuntimeError(f"restart_cap_denied {count}/{MAX_RESTARTS}")
        _launch(
            ROOT / "pl5_daily.py",
            f"daily_cycle_run_PROD_{datetime.now():%Y%m%d}.log",
            extra_args=["schedule", "--once"],
        )

    return recovery_run(
        _launch_once,
        _pipeline_alive,
        root=ROOT,
        attempts=RECOVERY_ATTEMPTS,
        grace_sec=RECOVERY_GRACE_SEC,
        poll_sec=RECOVERY_POLL_SEC,
        sleep=_recovery_sleep,
        allow_cap_override=True,
        cap_max=MAX_RESTARTS,
    )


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
# 【R1 修复·2026-09-22】单一真源在 pl5_proc_utils.MAX_PIPELINE_RESTARTS_PER_DAY：
# guard 与 sentinel 共享 logs/restart_cap.json 同一配额，禁止再各自计数。
# 原实现用内存 _restart_count，而本 guard 会在 pl5_proc_utils 变更时 self-restart
# （见 main_loop 依赖指纹自检），计数随进程归零；与 sentinel 的持久计数叠加后
# 单日 pipeline 实际可被拉起 6+6=12 次，与「防 OOM 死循环」的设计意图不符。
MAX_RESTARTS = MAX_PIPELINE_RESTARTS_PER_DAY  # per-day cap to avoid OOM death-loops
# CPU threshold: process must consume at least this much CPU (seconds) over a
# single watchdog tick (~HEARTBEAT=60s) to count as "actively computing".
# 0.5s/60s ~= 0.8% CPU -- far below any real ML workload, so busy stages are
# never flagged idle, while a frozen process (~0% CPU) is correctly detected.
CPU_ACTIVE_DELTA = 0.5
# 注：自愈重启计数已迁至 pl5_proc_utils（持久化单源日志 logs/restart_cap.json），
# 本模块不再保留任何内存计数（防 R1 配额分裂复发）。
_pipeline_state = {}  # pid -> {cpu, last_log, progress_time}


def _interpreter_ok() -> bool:
    """VENV_PY 能否真正跑起来（``exists()`` 不够）。

    缓存 600s：guard tick 60s，不能每 tick 起一个 python。
    检测点用 ``import pandas, numpy``，因为生产主链第一步就要它们；
    只跑 ``-c pass`` 会漏掉 site-packages 被破坏的情形。

    WHY（D3 缺陷，2026-10-28 修）：``venv\\Scripts\\python.exe`` 与基座
    ``...\\Python312\\python.exe`` 是**同字节复制品**（md5 相同），真正依赖
    ``venv/pyvenv.cfg`` 的 ``home=`` 与基座的 ``python312.dll``。基座被卸载/升级
    后 venv 目录文件全在、``exists()`` 全真，但解释器跑不起来 —— 这是「存在但
    不可执行」，任何 ``exists()`` 级自检都抓不到。旧代码在锁内**先扣配额后
    _launch**，Popen 抛 OSError 时配额已被扣掉（异常只被 main_loop 的
    ``except Exception: log.exception`` 吞掉），OOM 死循环保护因此漏计。

    单一实现在 ``pl5_proc_utils.interpreter_ok`` / ``interpreter_gate``（与
    cycle_sentinel 共用同一份，禁止两处各写一份）。失败时本函数已打出
    ``log.error`` + ``raise_alert(critical, dedup_key="interpreter_broken")``；
    成功时 ``resolve_alert`` 收起历史告警。
    """
    return interpreter_gate(VENV_PY, component="pl5_guard", owner="guard", logger=log)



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
    except Exception as e:
        # [B-01 静默except加固] 控制流零变更：仍返回 0.0，仅补留痕（判活将退化为 CPU 单通道）。
        log.warning(
            "[pl5_guard.py:L177] PROD 日志 mtime 获取失败(按 0.0 处理): %r", e
        )
        return 0.0


def _proc_cpu_total(pid: int):
    """Total CPU time (user+system, seconds) consumed by pid, or None."""
    try:
        p = psutil.Process(pid)
        ct = p.cpu_times()
        return ct.user + ct.system
    except Exception as e:
        # [B-01 静默except加固] 控制流零变更：仍返回 None，仅补留痕。
        log.warning(
            "[pl5_guard.py:L187] CPU 采样失败 pid=%s(按 None 处理): %r", pid, e
        )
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
    # 【R4 修复·2026-09-22】清理已消失 pid 的历史条目：pipeline 正常退出换 pid 后，
    # 旧条目原先只在挂死 kill 时 pop，长生命周期 guard 会微量累积。判活只看当前 pid。
    if len(_pipeline_state) > 1:
        for _stale in [k for k in _pipeline_state if k != pid]:
            _pipeline_state.pop(_stale, None)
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
    except Exception as e:
        # [B-01 静默except加固] 控制流零变更：仍返回 0.0（保守方向：触发内存门而非漏判）。
        log.warning(
            "[pl5_guard.py:L231] psutil 内存读取失败(按 0.0 处理, 保守方向): %r", e
        )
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


# [O-22 可观测性 2026-09-28] 持锁推迟的时长阈值：连续 defer 超过该值升级为
# WARNING，之后每 AUDIT_DEFER_WARN_EVERY_SEC 复述一次（避免 60s 心跳刷屏）。
# 只影响日志级别与字段，**不触碰任何拉起判定**（判定仍由 pre_audit_lock_active 单源裁决）。
#
# [O-60 2026-10-10] 复述间隔 30min -> 5min。
# 缺陷实证：10-09 周期 guard 于 23:13:52 打出唯一一条「持锁 932s(>900s)」WARNING，
# 主链 23:21:08 才拉起 —— 中间 **7m16s 完全静默**（debug 级不可见），且因 O-52 把
# 审计触发器搬到 22:56 后该长尾**每天必现**。30min 复述间隔 > 典型审计尾巴长度，
# 等价「一条即终条」。降至 5min：单轮至多 2~3 条（vs 旧 60s 心跳刷屏），
# 长尾可见性与噪声量级同时达标。判据与拉起逻辑一字未动。
AUDIT_DEFER_WARN_AFTER_SEC = 15 * 60
AUDIT_DEFER_WARN_EVERY_SEC = 5 * 60
_audit_defer_since = [None]
_audit_defer_last_warn = [0.0]


def _reset_audit_defer():
    """锁已释放 -> 复位推迟计时，使下一轮 defer 从 0 重新计时。"""
    _audit_defer_since[0] = None
    _audit_defer_last_warn[0] = 0.0


def _log_audit_defer():
    """推迟拉起时打印可自解释的锁信息，超时升级 WARNING。

    2026-09-26 教训：block 锁 + 固定 INFO 文案 = 5h45m 静默推迟无人知晓。
    现在每次 defer 都带 blocked/reason/valid_until/lock_pid/lock_age/defer_held。
    """
    info = read_audit_lock_info()
    now = time.time()
    if _audit_defer_since[0] is None:
        _audit_defer_since[0] = now
    held = now - _audit_defer_since[0]
    detail = (
        f"blocked={info.get('blocked')} reason={info.get('reason') or '-'} "
        f"valid_until={info.get('valid_until') or '-'} lock_pid={info.get('pid')} "
        f"lock_age={info.get('age_sec')}s defer_held={held:.0f}s"
    )
    if held >= AUDIT_DEFER_WARN_AFTER_SEC and (
        now - _audit_defer_last_warn[0] >= AUDIT_DEFER_WARN_EVERY_SEC
    ):
        _audit_defer_last_warn[0] = now
        log.warning(
            "pre-cycle audit lock held for %.0fs (> %ds) -> still deferring pipeline "
            "launch: %s — 若非预期请检查 logs/pre_cycle_audit_exit.json 与排查锁",
            held,
            AUDIT_DEFER_WARN_AFTER_SEC,
            detail,
        )
    elif held >= AUDIT_DEFER_WARN_AFTER_SEC:
        log.debug("pre-cycle audit lock still held (in cooldown): %s", detail)
    else:
        log.info("pre-cycle audit lock held -> defer pipeline launch: %s", detail)


def _maybe_restart(reason: str):
    """按安全策略重启 pipeline，含六道护栏 + 启动闭环。

        依次检查：启动前排查锁推迟 -> 今日周期已成功跳过 -> 本周期重启配额
        (logs/restart_cap.json，guard/sentinel 共享单源，按 23:01 周期窗口归集)
        -> 可用内存下限。全部通过后在 F-8 cycle_launch_lock 互斥锁内二次确认
        pipeline 仍缺失 -> **解释器预检**(D3：VENV_PY 真能跑起来) -> 交
        ``cycle_recovery.run`` 做「诊断→修复→重启→判活」。

        2026-12-24 起**不存在「拉起即成功」**：终态只有 RESTARTED / SKIPPED /
        ESCALATED，三者都写入 logs/cycle_recovery.jsonl；ESCALATED 额外发
        critical 告警（客户硬约束：任何起不来的情形都不允许只写日志就 return）。
        """
    # 【2026-09-05 新增】启动前排查门：pre_cycle_deep_audit.py 持锁期间推迟
    # pipeline 拉起——客户要求主链必须等排查修复彻底完成后再启动（先修复后启动）。
    # 锁逻辑单一真源在 pl5_proc_utils.pre_audit_lock_active()，此处禁止内联副本。
    if pre_audit_lock_active():
        _log_audit_defer()
        return
    _reset_audit_defer()
    if today_cycle_done(STATUS):
        log.info("today's cycle already succeeded -> skip restart")
        return
    # 【R1 修复·2026-09-22】配额只读预检（给出明确日志）；权威裁决在锁内
    # bump_and_check_restart_cap —— 因为另一启动器可能在本 tick 内已抢先用掉名额。
    used, _ = read_restart_cap()
    if used >= MAX_RESTARTS:
        log.error(f"restart cap ({MAX_RESTARTS}) reached today -> 尝试闭环修复(配额 override)")
        # 【2026-12-24 客户硬约束】配额耗尽不允许"只记录不动作"：先做一次
        # 可审计的 override（每启动轮仅一次，写进 restart_cap.json），放行本轮重启；
        # 若本轮已 override 过或写入失败 → 升级为 ESCALATED 并告警责任人。
        try:
            from monitor.cycle_recovery import record_escalation, reset_restart_cap_once

            _ov = reset_restart_cap_once(
                ROOT, reason=f"pl5_guard: cap {used}/{MAX_RESTARTS} exhausted, 闭环修复", cap_max=MAX_RESTARTS
            )
        except Exception as _ov_e:  # 边界统一捕获：自愈层异常不得静默
            _ov = {"reset": False, "reason": f"exception:{_ov_e!r}"}
        if not _ov.get("reset"):
            record_escalation(ROOT, "restart_cap_escalated", str(_ov.get("reason")))
            try:
                from src.core.monitoring.alert_center import raise_alert

                raise_alert(
                    "critical",
                    "pl5_guard",
                    f"restart cap ({MAX_RESTARTS}) 无法 override({_ov.get('reason')})，"
                    "需人工确认后重启日循环",
                    dedup_key="restart_cap",
                    owner="guard",
                )
            except Exception as _ac_e:
                log.warning(f"alert_center raise failed (non-blocking): {_ac_e!r}")
            return
        log.warning(f"restart cap override 生效(已审计): {_ov}，本轮继续尝试拉起")
    free = _free_mem_mb()
    if free < MIN_FREE_MEM_MB:
        log.warning(
            f"free mem {free:.0f}MB < {MIN_FREE_MEM_MB}MB -> defer restart (avoid OOM loop)"
        )
        try:
            from monitor.cycle_recovery import record_escalation

            record_escalation(ROOT, "free_mem_defer", f"{free:.0f}MB < {MIN_FREE_MEM_MB}MB")
        except Exception as _re:  # 边界统一捕获：记账失败不影响告警
            log.warning(f"recovery ledger write failed (non-blocking): {_re!r}")
        try:
            from src.core.monitoring.alert_center import raise_alert

            raise_alert(
                "warning",
                "pl5_guard",
                f"free mem {free:.0f}MB < {MIN_FREE_MEM_MB}MB; restart deferred",
                dedup_key="free_mem",
                owner="guard",
            )
        except Exception as _ac_e:
            log.warning(f"alert_center raise failed (non-blocking): {_ac_e!r}")
        return
    # 【F-8 修复·2026-09-03】跨进程锁：guard 与 sentinel 可能同时判定 pipeline 缺失。
    # 用 cycle_launch_lock 把「再判缺失 + 启动」做成跨进程原子，杜绝双拉周期抢 workflow_state。
    # 锁内再次确认 pipeline 仍缺失（另一启动器可能已抢先拉起），避免双拉。
    try:
        with cycle_launch_lock():
            if find_pipeline_pid() is not None:
                log.info("pipeline 已被另一启动器(guard/sentinel)拉起 -> 跳过本次重启")
                return
            # 【D3 修复·2026-10-28】解释器预检必须夹在 bump **之前**：不可执行时
            # 不扣配额、不启动。旧顺序（先 bump 后 _launch）在 Popen 抛 OSError 时
            # 配额已被扣掉，OOM 死循环保护被空转消耗。放在锁内、find_pipeline_pid()
            # 判定之后，避免为一次「pipeline 已存在 -> 立即 return」白白付探测成本。
            if not _interpreter_ok():
                # 解释器坏掉属不可自动修复：必须留下 ESCALATED 终态（不能只有日志）
                try:
                    from monitor.cycle_recovery import record_escalation

                    record_escalation(ROOT, "interpreter_broken", "venv 解释器不可执行")
                except Exception as _re:
                    log.warning(f"recovery ledger write failed (non-blocking): {_re!r}")
                return
            # 【2026-12-24 闭环修复】原实现「bump 配额 -> _launch -> 打一行 restarted」
            # 不判活：子进程启动即崩（缺依赖 / 契约列缺失 / 解释器加载失败）也会被记成
            # 「已重启」，随后每个 tick 再判 missing，静默烧配额直到日内上限。
            # 现改为：每次拉起都进 cycle_recovery 终态机（诊断→修复→重启→判活），
            # 以进程真实存在为唯一成功判据；终态非 RESTARTED 一律 ESCALATED + 告警。
            outcome = _closed_loop_restart(reason)
            status = outcome.get("status")
            if status == "RESTARTED":
                log.info(
                    f"pipeline restarted ({reason}); 终态=RESTARTED "
                    f"attempt={outcome.get('attempt')}, free mem {free:.0f}MB, "
                    f"actions={[a.get('action') for a in outcome.get('actions') or []]}"
                )
                try:
                    from src.core.monitoring.alert_center import resolve_alert

                    resolve_alert(
                        "pl5_guard", dedup_key="restart_cap", reason="pipeline restarted"
                    )
                    resolve_alert("pl5_guard", dedup_key="free_mem", reason="pipeline restarted")
                except Exception as _ac_e:
                    log.warning(f"alert_center resolve failed (non-blocking): {_ac_e!r}")
                return
            if status == "SKIPPED":
                log.info("pipeline 已在跑（终态机判定 already_running）-> 无需动作")
                return
            # ESCALATED：终态机已写 logs/cycle_recovery.jsonl，这里补责任人级告警
            log.error(f"pipeline 拉起失败，终态=ESCALATED ({outcome.get('code')}): {outcome}")
            try:
                from src.core.monitoring.alert_center import raise_alert

                raise_alert(
                    "critical",
                    "pl5_guard",
                    f"日循环多次拉起仍不可用 (code={outcome.get('code')}, "
                    f"attempts={outcome.get('attempts')})，需人工介入；"
                    f"证据见 logs/cycle_recovery.jsonl",
                    dedup_key="cycle_unrecoverable",
                    owner="guard",
                )
            except Exception as _ac_e:
                log.warning(f"alert_center raise failed (non-blocking): {_ac_e!r}")
    except CycleLaunchLockBusy:
        log.info("cycle_launch 锁被另一启动器持有 -> 跳过本次启动决策，由持有方负责拉起")
        return


def ensure_keepalive():
    """keep-alive 进程不在则拉起；存活则仅记录。

        【R3 修复·2026-09-22】keep-alive 拉起与 pipeline 同为「检测-启动」竞态：
        guard 与本函数的对端 cycle_sentinel step1 可同时判定缺失、各拉一个 -> 两个
        keepalive 进程。现与 pipeline 启动共用 cycle_launch_lock，把「再判缺失 +
        启动」做成跨进程原子。
        """
    if find_keepalive_pid() is not None:
        log.info("keep-alive alive")
        return
    try:
        with cycle_launch_lock():
            if find_keepalive_pid() is not None:
                log.info("keep-alive 已被另一启动器拉起 -> 跳过")
                return
            _launch(HERE / "pl5_keepalive.py", "pl5_keepalive.log")
            log.info("keep-alive was missing -> restarted")
    except CycleLaunchLockBusy:
        log.info("cycle_launch 锁被另一启动器持有 -> 跳过 keep-alive 启动")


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
                    "[GUARD-SELF] 自愈层源码已变更(pl5_proc_utils.py / pl5_guard.py)，"
                    "self-restart 以加载新逻辑 (由计划任务自动拉起新 guard)"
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