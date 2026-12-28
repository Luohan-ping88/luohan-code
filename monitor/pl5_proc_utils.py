"""Shared process detection for the PL5 isolation layer (stealth signatures).

All detection is scoped to OUR workspace (F:\\PL5) by checking the
command line / cwd for the F:\\PL5 root, so we never mistake the
foreign E:\\pailiewu-01 processes for our own (and never touch them).
"""

import sys
from pathlib import Path

# 【P0 回归修复 2026-10-04】本库被 monitor/、scripts/ 多处以独立脚本方式导入,
# sys.path[0] 未必是项目根; O-32 批次新增的 src 导入必须先自引导 ROOT。
_ROOT = Path(__file__).resolve().parents[1]  # F:\PL5
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from src.core.utils.logger import get_logger  # noqa: E402  # O-32 补全：统一 PL5 命名空间
import contextlib
import json as _json_util
import os
import subprocess
import threading
import time

import psutil

# 跨平台字节锁：Windows 用 msvcrt.locking，POSIX 用 fcntl.flock。
# 本库位于主链（src/core/data/collector.py -> monitor.pl5_proc_utils），
# 模块级硬 import msvcrt 会让 Linux/CI 直接 ImportError（CI 跑 ubuntu-latest）。
if sys.platform == "win32":
    import msvcrt as _msvcrt
else:
    _msvcrt = None
    import fcntl as _fcntl

# 【2026-09-24 O-9 批次A】模块级日志器：except 块禁止 print（客户硬约束）
# 注：guard/sentinel 启动时已 logging.basicConfig（见 pl5_guard.py:82、cycle_sentinel.py:78），
# 本 logger 有归宿；此处仅在 import 期绑定名称，不创建 handler，无递归风险。
_LOGGER = get_logger(__name__)

ROOT_MARKERS = ("f:\\pl5", "f:/pl5")
ROOT_CWDS = ("f:/pl5", "f:\\pl5")


def _cl_tokens(p):
    """Lowercased cmdline tokens of process p, or [] on failure."""
    try:
        cl = p.info.get("cmdline") or []
    except Exception as e:
        # [B-01 静默except加固] 控制流零变更：仍返回 []，仅补留痕。
        _LOGGER.warning("[pl5_proc_utils:L31] cmdline 读取失败(按 [] 处理): %r", e)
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
    except Exception as e:
        # [B-01 静默except加固] 控制流零变更：仍返回 False，仅补留痕。
        # 触发场景：候选脚本 cwd 被系统拒绝（AccessDenied）等，发生率低（仅 basename 命中后调用）。
        _LOGGER.warning(
            "[pl5_proc_utils:L55] cwd 读取失败 pid=%s(按 False 处理): %r",
            getattr(proc, "pid", "?"), e,
        )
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


def _lock_fd(fd: int):
    """非阻塞独占字节锁（Windows: msvcrt / POSIX: flock）。被占用抛 OSError。"""
    if _msvcrt is not None:
        _msvcrt.locking(fd, _msvcrt.LK_NBLCK, 1)
    else:
        _fcntl.flock(fd, _fcntl.LOCK_EX | _fcntl.LOCK_NB)


def _unlock_fd(fd: int):
    if _msvcrt is not None:
        _msvcrt.locking(fd, _msvcrt.LK_UNLCK, 1)
    else:
        _fcntl.flock(fd, _fcntl.LOCK_UN)


# POSIX 的 flock 是「进程内可重入」的（同进程另开 fd 仍能拿到锁），与 Windows
# msvcrt 语义不同；补一个进程内标志，保持「本进程内二次进入即 Busy」的原语义。
_IN_PROCESS_LOCK = threading.Lock()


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
    if not _IN_PROCESS_LOCK.acquire(blocking=False):
        raise CycleLaunchLockBusy("cycle_launch lock already held in this process")
    try:
        f = open(str(_CYCLE_LAUNCH_LOCK_PATH), "a+b")
        acquired = False
        try:
            # Windows 的 msvcrt.locking 要求锁定区域已存在，空文件上锁会抛 OSError
            # 并被误判为"锁被占用"→ 周期永不启动；先补 1 字节（同 scripts/cloud/guard_run.py）。
            f.seek(0, os.SEEK_END)
            if f.tell() == 0:
                f.write(b" ")
                f.flush()
            deadline = time.time() + timeout
            while time.time() < deadline:
                try:
                    f.seek(0)
                    _lock_fd(f.fileno())
                    acquired = True
                    break
                except (OSError, IOError):
                    time.sleep(0.05)
            if not acquired:
                raise CycleLaunchLockBusy("cycle_launch lock busy (another launcher active)")
            # 【2026-12-28 自愈层口径对齐】持有期间必须刷新锁文件 mtime：
            # ``cycle_recovery`` 以「mtime 超过 STALE_LOCK_SEC(15min) ⇒ 无持有者」
            # 判陈旧并删除该文件；而本锁只在「判活 + 拉起」窗口内持有、从不写文件
            # ⇒ 不刷新时 mtime 永远停在创建时刻，仍被持有的锁会被误删。POSIX 上
            # unlink 成功后新进程可重建同名文件并再次加锁 ⇒ 两个启动器同时拉起
            # 周期（双拉 ⇒ 并发写 workflow_state/归档）。刷新后「新鲜 ⇒ 可能被持有」
            # 成立，陈旧判定等价于「近 15 分钟无人加过锁」。
            try:
                os.utime(str(_CYCLE_LAUNCH_LOCK_PATH), None)
            except OSError as _ut_e:
                _LOGGER.warning(
                    "cycle_launch 锁 mtime 刷新失败(自愈层可能误删旧锁): %r", _ut_e
                )
            try:
                yield
            finally:
                try:
                    f.seek(0)
                    _unlock_fd(f.fileno())
                except (OSError, IOError) as e:
                    # 【2026-09-24 O-9 批次A】控制流零变更：外层 finally 的 f.close()
                    # 仍会释放字节锁（OS 级兜底），此处仅补留痕。
                    # 留痕原因：本进程内再次 cycle_launch_lock() 会 LK_NBLCK 失败 →
                    # 抛 CycleLaunchLockBusy → guard/sentinel 跳过启动 → 周期静默不启动。
                    _LOGGER.error(
                        "[pl5_proc_utils] cycle_launch 锁释放失败 (%s): %r —— "
                        "本进程内后续周期启动将被判 Busy 而跳过",
                        _CYCLE_LAUNCH_LOCK_PATH, e, exc_info=True,
                    )
        finally:
            f.close()
    finally:
        _IN_PROCESS_LOCK.release()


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
    except Exception as e:
        # [B-01 静默except加固] 控制流零变更：仍返回 None（按不匹配处理），仅补留痕。
        # p.pid 是构造期缓存属性，不会再抛，handler 内取用安全。
        _LOGGER.warning(
            "[pl5_proc_utils:L148] 进程匹配异常 pid=%s(按不匹配处理): %r",
            getattr(p, "pid", "?"), e,
        )
        return None


# ---------------------------------------------------------------------------
# 【B2-1.3 2026-10-25】第二签名：`python -m src.app.auto_scheduler_v8`（完整 pipeline 形态）
# ---------------------------------------------------------------------------
# 动机：watchdog.ps1:155（历史自愈路径）与运维手工/部署脚本都以裸
# `-m src.app.auto_scheduler_v8` 直接拉起完整 pipeline——该形态 cmdline 里没有
# `pl5_daily.py`，第一签名（require_schedule）看不见它 ⇒ guard/sentinel 判
# 「pipeline 缺失」重复拉链（P0-2 双拉的残余面）。
# 匹配纪律：精确相邻 token 对（禁子串，防误杀 scripts/xxx_auto_scheduler_v8_probe.py
# 等同前缀诊断脚本）+ 任务/诊断模式 token 排除。--task 型进程若被误判为 pipeline，
# guard 会拒拉 ⇒ 周期丢失（方向相反的误杀更危险），故排除表与命中表同等重要。
# 注意：--run-once 与无参数分支都走 run_full_pipeline，算 pipeline，不在排除表。
_MODULE_RUN_SIGNATURE = ("-m", "src.app.auto_scheduler_v8")
_MODULE_EXCLUDE_TOKENS = (
    "--task",
    "--manual-task",
    "--wake-only",
    "--status",
    "--monitor",
    "--setup-task",
)


def _matches_pipeline_module(p):
    """Return p.info['pid'] if p runs `-m src.app.auto_scheduler_v8` as a full
    pipeline under F:\\PL5, else None (B2-1.3 second signature)."""
    try:
        toks = _cl_tokens(p)
        if "python" not in (p.info.get("name") or "").lower():
            return None
        hit = any(
            toks[i] == _MODULE_RUN_SIGNATURE[0]
            and toks[i + 1] == _MODULE_RUN_SIGNATURE[1]
            for i in range(len(toks) - 1)
        )
        if not hit:
            return None
        if any(t in _MODULE_EXCLUDE_TOKENS for t in toks):
            return None
        if not _is_our_workspace(toks, p):
            return None
        return p.info["pid"]
    except Exception as e:
        # [B-01 静默except加固] 控制流零变更：仍返回 None（按不匹配处理），仅补留痕。
        _LOGGER.warning(
            "[pl5_proc_utils] -m 第二签名匹配异常 pid=%s(按不匹配处理): %r",
            getattr(p, "pid", "?"), e,
        )
        return None


def find_pipeline_pid():
    """PID of the running PL5 daily pipeline, F:\\PL5-scoped.

    Two exact signatures (B2-1.3, 2026-10-25) -- token/basename match only,
    never substring, so backups, experiments, `--task` invocations, and
    unrelated `main.py` runs are NOT mistaken for the live pipeline:
      1. `pl5_daily.py ... schedule ...` -- the official stealth wrapper
         (`schedule --once` runpy-executes main.py in-process, so the OS
         cmdline keeps the pl5_daily.py token);
      2. `python -m src.app.auto_scheduler_v8` with NO task/diagnostic mode
         token -- direct full-pipeline launches (legacy watchdog relaunch
         path, manual ops, deploy scripts).
    Returns None if not running.
    """
    for p in psutil.process_iter(["pid", "name", "cmdline"]):
        pid = _matches(p, _PIPELINE_SCRIPTS, require_schedule=True)
        if pid is not None:
            return pid
        pid = _matches_pipeline_module(p)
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


# 23:01 = 系统**周期锚点**（一轮从 D 23:01 归属到 D+1 23:01 之前），
# 同时是 today_cycle_done 的**宽限期**边界（见 today_cycle_done 的 docstring）。
#
# ⚠️ 与 config/scheduler_config_v8.json 的 "data_fetch_time" = "23:16" 的关系
#    （**2026-10-28 更正：早前注释称「等 15 分钟再执行首任务」是错的**）：
#    data_fetch_time **不是执行门控**，主链不会等到 23:16 才动手。
#      * `src/app/auto_scheduler_v8.py` 里它只出现在 :163 的 required_keys 校验与
#        :215 的默认值；init_time_scheduler() 根本不读它，_build_task_map() 把
#        custom_tasks 第一项 data_fetch 直接挂在 run_full_pipeline 顺序执行。
#      * 生产实证 logs/workflow_state.json（10-27 周期）：workflow start
#        2026-10-27T23:35:59.838324+08:00 与 data_fetch start 同一时间戳，实际执行
#        晚 1.08s ⇒ **启动即刻取数，零等待**。
#      * 它真正的消费者是展示层：src/ai/api.py:1980/2106/2136/2163 把它返回给前端
#        当作「时间表」显示 ⇒ data_fetch_time 是**展示口径**，不是调度口径。
#    本常量是「周期归属」口径的**代码真源**；计划任务 PL5_DailyCycle 的
#    StartBoundary（23:01）与 LAUNCH_BOUNDARY_* 同值，仅作拉起触发器，
#    不参与归属计算。**不要**把本常量改去对齐 23:16（那只是给前端看的时间）。
#
#    教训：启动时刻 ≡ 主链开始执行的时刻。今后若有人再改启动时刻，必须知道它
#    等价于**整体平移主链开始时间**，而不是调整某个不存在的前置预热窗口。
CYCLE_BOUNDARY_HOUR = 23  # 周期锚点 / today_cycle_done 宽限期边界（≠ data_fetch_time 23:16 展示口径）
CYCLE_BOUNDARY_MINUTE = 1


def current_cycle_start(now=None):
    """Start instant of the daily cycle window that `now` belongs to.

    A PL5 cycle spans 23:01 on day D through ~08:00-13:00 on day D+1, so the
    natural window boundary is 23:01 -- NOT midnight.
    """
    from datetime import datetime, timedelta

    now = now or datetime.now()
    boundary = now.replace(hour=CYCLE_BOUNDARY_HOUR, minute=CYCLE_BOUNDARY_MINUTE, second=0, microsecond=0)
    if now < boundary:
        boundary -= timedelta(days=1)
    return boundary


# [2026-10-28 客户决策] 系统启动锚点由 22:00 平移至 **23:01**（与周期锚点同值）。
# 真实链路：PL5_DailyCycle 计划任务 23:01 拉起 pipeline 后**立即**执行 data_fetch；
# 主链 run_full_pipeline 不按 config/scheduler_config_v8.json 的
# "data_fetch_time"="23:16" 等待 —— 该值只是 src/ai/api.py 返回给前端的**展示口径**
# （实测 10-27：workflow start 与 data_fetch start 同一时间戳，实际执行晚 1.08s）。
# 本次**只**平移启动锚点：等价于**整条主链整体推迟 61 分钟开始**（22:00 -> 23:01），
# 不是「提前 15 分钟预热」，data_fetch_time 的展示值保持 23:16 不变。
# 教训：今后若有人再改启动时刻，必须知道它等价于整体平移主链开始时间，而不是调整
# 某个预热窗口。
LAUNCH_BOUNDARY_HOUR = 23  # 正式轮启动锚点（23:01 计划任务，= CYCLE_BOUNDARY 同值）
LAUNCH_BOUNDARY_MINUTE = 1


def current_launch_window_start(now=None):
    """配额记账用的「本轮」起点 = 最近一次 23:01 启动时刻。

    **客户决策（2026-10-28）**：系统启动锚点由 22:00 平移至 23:01，与本模块的
    周期锚点 ``CYCLE_BOUNDARY_HOUR/MINUTE``（23:01）**同值**。因此
    ``current_launch_window_start`` 与 ``current_cycle_start`` 现在对任意 ``now``
    返回同一个时刻。

    ⚠️ 同值 ≠ 应合并成一个函数。**保留两个函数**的理由：

      1. **语义不同**（这才是拆分的真正原因，与日期是否相等无关）：
         * ``current_cycle_start`` 是 ``today_cycle_done`` 的**宽限期**边界 ——
           回答「本轮算不算已完成」，决定 guard 是否该出手（防抢跑双拉）。
         * ``current_launch_window_start`` 是「**这一轮该共享同一份 6 次重启配额**」
           的**归属**边界 —— 回答「这次重启记在哪一轮名下」。
         两者今天恰好取同一时刻，是「客户把启动时刻挪到周期锚点上」的**结果**，
         不是「两个概念同一」的证明。
      2. **未来若再次分叉，不必重写调用方**：只要保留两个入口，把任一侧常量改回
         不同值即恢复旧形态（例如将来客户把启动锚点整体回退到 22:30，而周期归属
         仍按 23:01 切分），
         调用方（``_restart_cap_key`` / ``read_restart_cap`` /
         ``bump_and_check_restart_cap`` / ``_count_quarantine_events``）一行都不用动。
         合并成一个函数则会把这次「可逆平移」变成一次不可逆的语义合并。
      3. **四处同源的约束仍然成立且必须保住**：``_restart_cap_key``、
         ``read_restart_cap``、``bump_and_check_restart_cap``、
         ``_count_quarantine_events`` 必须全部经由 ``_restart_cap_key`` 取窗口，
         禁止任何一处自行 ``strftime`` 拼日界 —— 同值期的隐蔽风险是「看起来合并也
         没差」，一旦有人顺手合并，将来分叉时就会漏改其中一处。

    历史警告为何不再成立：旧 docstring 里的论证——「统一到 23:01 ⇒ 一轮的名额被
    23:01 切成两段；次日 22:00-23:01 崩溃时读到已被昨夜用尽的 D ⇒ 双重锁死 61 分钟」
    —— 成立的前提是**启动锚点(22:00) 早于周期锚点(23:01)**，那段 61 分钟的分叉区间
    正是「同一轮跨越两个配额键」的来源。启动锚点平移到 23:01 后该区间**不存在了**
    （启动与归属同刻），所以「名额被切成两段」的前提随之消失。注意：这次平移是
    「把启动锚点挪到周期锚点上」，而**不是**「拿周期锚点当配额键」——后者依然是错的
    （那等于让 ``today_cycle_done`` 的宽限期语义去兼任归属语义）。

    配额迁移结论（**不需要**任何迁移代码）：
      磁盘上的 ``restart_day`` 是自然日串 ``YYYY-MM-DD``，在新窗口
      「D 23:01 -> D+1 23:01」下：
        * 旧口径在 [D 23:01, D+1 22:00) 写入的 "D"，在整个新窗口内都命中新键 ⇒ 平滑续用。
        * 旧口径在 [D 22:00, D 23:01) 这 61 分钟写入的是 "D"，而该区间的新键是 "D-1"
          ⇒ 这是**唯一**可能出现的不匹配，且只发生一次：**本次改动上线后的第一个
          22:00-23:01 区间**（前提是旧口径恰好在这段区间内已写过一个 "D"，即旧 guard
          已在该区间重启过；若上线时该区间还没被写过，磁盘上的 "D-1" 与新键一致，完全无感）。
          此时按既有「跨窗口」语义归零一次。
        * 方向是**放宽**（该轮临时多出至多一份配额），不是收紧 —— 不会造成新的锁死，
          代价仅是那至多 61 分钟内 OOM 死循环保护略松（一次性、有界、之后永久消失）。
          这是有意接受的取舍，不要为此加迁移代码。
    """
    from datetime import datetime, timedelta

    now = now or datetime.now()
    boundary = now.replace(
        hour=LAUNCH_BOUNDARY_HOUR, minute=LAUNCH_BOUNDARY_MINUTE, second=0, microsecond=0
    )
    if now < boundary:
        boundary -= timedelta(days=1)
    return boundary


def today_cycle_done(status_path, now=None) -> bool:
    """True if the cycle for the CURRENT 23:01-anchored window already
    succeeded.

    WHY not `last_successful_run.date() == today` (the previous logic):
      a daytime catch-up run that succeeds at, say, 13:05 stamps
      `last_successful_run` with today's date, which made this gate return
      True for the whole rest of the day -- including the 23:01-23:59 window.
      L1 (pl5_guard) and L2 (cycle_sentinel) therefore refused to restart the
      *official* round (22:00 back then; 23:01 since 2026-10-28) if it crashed,
      and only recovered after midnight
      flipped the date, delaying the real cycle by up to 2 hours
      (observed 2026-08-03 -> 2026-08-04).

    Window-anchored semantics fix every case:
      * before 23:01  -> window = yesterday 23:01; a morning success counts
        as done, so no redundant daytime cycle is started.
      * after 23:01   -> window = today 23:01; a 13:05 success no longer
        counts, so a crashed official round IS restarted.
        （客户 2026-10-28 把系统启动锚点从 22:00 平移到 23:01 后，宽限期区间
          「22:00 -> 23:01」已消失，本边界同时也是启动轮的配额归属边界，
          见 ``current_launch_window_start``。）
    """
    try:
        import json
        from datetime import datetime

        data = json.loads(Path(status_path).read_text(encoding="utf-8"))
        ts = data.get("last_successful_run")
        if not ts:
            return False
        dt = datetime.fromisoformat(ts)
        # [2026-09-14 fix] scheduler 时间戳带 "+08:00"（aware），而
        # current_cycle_start(datetime.now()) 是 naive，直接比较抛 TypeError
        # 被 except 吞掉 -> today_cycle_done 恒 False，guard 把「跑完即退出的
        # 补跑」当 missing 反复重启烧光配额（2026-09-14 实测 04:45/08:04 两轮×6）。
        # 统一转 naive 本地墙钟再比较。
        if dt.tzinfo is not None:
            dt = dt.replace(tzinfo=None)
        return dt >= current_cycle_start(now or datetime.now())
    except Exception as e:
        # [B-01 静默except加固] 控制流零变更：仍返回 False，仅补留痕。
        # 留痕价值：本函数 False 会驱动 guard/sentinel 判定「周期未完成」，
        # 状态文件缺失/损坏导致的持续 False 必须在日志可见（09-14 bug 家族现场）。
        _LOGGER.warning(
            "[pl5_proc_utils:L238] 状态文件解析失败 path=%s(按未完成处理): %r",
            status_path, e,
        )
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
# before the next anchor (22:00 back then; 23:01 since the 2026-10-28 launch-anchor
# move), where the cycle-ownership rule forces a kill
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
    except Exception as e:
        # [B-01 静默except加固] 控制流零变更：仍返回 None（跳过降级判定），仅补留痕。
        _LOGGER.warning(
            "[pl5_proc_utils:L289] 内存占用读取失败(按 None 处理, 跳过降级判定): %r", e
        )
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


# ---------------------------------------------------------------------------
# 基座 Python 目录派生 + DLL 弹框抑制（2026-10-29）
# ---------------------------------------------------------------------------
# WHY（缺陷已定性，勿重新论证）：
#   本仓库 ``venv\\Scripts\\python.exe`` 是基座 ``python.exe`` 的**同字节复制品**
#   （手工复制型 venv，非 venvlauncher 生成），``Scripts\\`` 里**没有**
#   ``python312.dll``。该 DLL 在 **Windows 加载器阶段**由 **PATH** 解析——
#   ``pyvenv.cfg`` 的 ``home=`` 是 CPython 启动后由 getpath.c 才读的，加载器阶段
#   根本用不到它（它只决定 ``sys.prefix``）。所以：
#     * PATH 缺基座目录 -> 进程创建即 ``rc=0xC0000135``(STATUS_DLL_NOT_FOUND)；
#     * 若父进程**无控制台**（``capture_output=True`` / 计划任务上下文 / GUI
#       spawn），Windows 还会在用户桌面弹「找不到 python312.dll」的 GUI 错误框
#       —— 这条已经真实发生过。
#   用户机器 USER PATH 里同时有 Python312 / 314 / 311 / 310，基座一旦被装卸或
#   改名，生产链就会静默变成 0xC0000135。故此处从 ``pyvenv.cfg`` **派生**基座
#   目录并前置进子进程 PATH（不再依赖调用方 shell 的 PATH 恰好正确）。

# 逃生阀：=1 时整段跳过 PATH 注入（测试隔离 / 紧急回退）。
BASEPY_PATH_DISABLE_ENV = "PL5_DISABLE_BASEPY_PATH"

# 默认 pyvenv.cfg 位置（本仓库 venv 的唯一真源）
PYVENV_CFG_PATH = _ROOT / "venv" / "pyvenv.cfg"


def _read_pyvenv_home(pyvenv_cfg) -> str:
    """从 pyvenv.cfg 读 ``home=`` 的值（去空白、去包裹引号）；失败返空串。

    解析规则（大小写不敏感、``home =`` 与 ``home=`` 都吃）：按**第一个** ``=``
    切分键值，键 ``strip().lower()`` 必须等于 ``home``，值 ``strip()`` 后去掉
    可能存在的成对引号。**绝不抛异常**（读失败 / 编码错 / 无该行 -> 空串）。
    """
    cfg = Path(pyvenv_cfg)
    try:
        # errors="replace"：pyvenv.cfg 理论上是纯 ASCII，但换了编辑器/编码也不该
        # 让整个派生逻辑崩掉（我们只需要 home 那一行）。
        text = cfg.read_text(encoding="utf-8", errors="replace")
    except Exception as e:  # 文件缺失 / 权限 / 非法路径
        # DEBUG 而非 WARNING：guard 每 60s 一个 tick 都会走到这里，
        # warning 会在基座真缺失时把日志刷成噪声（客户噪声纪律）。
        _LOGGER.debug(
            "[pl5_proc_utils] pyvenv.cfg 读取失败(基座目录派生返回空): %s (%r)", cfg, e
        )
        return ""
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or line.startswith(";"):
            continue
        if "=" not in line:
            continue
        key, _, value = line.partition("=")
        if key.strip().lower() != "home":
            continue
        return value.strip().strip('"').strip("'")
    return ""


def base_python_dirs(pyvenv_cfg=None) -> list[str]:
    """本 venv 的基座 Python 目录（**只返回真实存在的**），用于前置进 PATH。

    返回 ``[home, home\\DLLs]`` 中 ``os.path.isdir()`` 为真的那些，顺序固定：
    基座根目录在前、``home\\DLLs`` 在后（``DLLs`` 里是 IDE 调试用的
    ``python3.dll`` 等，二者都必须在 PATH 上）。路径经 ``os.path.normpath``。

    ``pyvenv_cfg`` 仅用于测试注入（``pathlib.Path`` 或 str 均可），默认读
    ``<repo>/venv/pyvenv.cfg``。

    **绝不抛异常**：文件缺失 / 无 ``home`` 行 / 编码错 / 目录不存在 -> ``[]``。
    返回空表示「派生失败」，调用方应保持原 PATH 不动（fail-safe，不做猜测）。
    """
    cfg = PYVENV_CFG_PATH if pyvenv_cfg is None else pyvenv_cfg
    home = _read_pyvenv_home(cfg)
    if not home:
        if pyvenv_cfg is not None:
            _LOGGER.debug("[pl5_proc_utils] pyvenv.cfg 无 home= 行: %s", cfg)
        return []
    out: list[str] = []
    for cand in (home, os.path.join(home, "DLLs")):
        try:
            if os.path.isdir(cand):
                out.append(os.path.normpath(cand))
            else:
                # 基座目录被卸载/改名：这是 0xC0000135 的直接前兆，但仍在
                # DEBUG 级别（tick 频率高）。interpreter_ok 的 error 日志会兜底。
                _LOGGER.debug("[pl5_proc_utils] 基座目录不存在: %s", cand)
        except Exception as e:  # 非法路径字符等极端输入
            _LOGGER.debug("[pl5_proc_utils] 基座目录判定异常(跳过): %r (%r)", cand, e)
    return out


def _path_key(p) -> str:
    """PATH 项的规范化比较键（大小写/分隔符/尾斜杠不敏感）。"""
    try:
        return os.path.normcase(os.path.normpath(str(p)).rstrip("\\/"))
    except Exception as e:  # 极端输入兜底：退化为小写字符串比较
        _LOGGER.debug("[pl5_proc_utils] PATH 项规范化失败(退化为小写比较): %r (%r)", p, e)
        return str(p).lower()


def _basepy_path_disabled(env=None) -> bool:
    """逃生阀判定：``PL5_DISABLE_BASEPY_PATH=1`` -> True。"""
    for src in (os.environ, env or {}):
        val = str(src.get(BASEPY_PATH_DISABLE_ENV) or "").strip()
        if val == "1":
            return True
    return False


def _prepend_base_python_to_path(env: dict) -> None:
    """把基座 Python 目录**前置**到 ``env["PATH"]``（就地修改，无返回值）。

    ⚠️ 只能 prepend，**绝不能 append**：用户 PATH 里同时装着 Python310 / 311 /
    314，只有**前置**基座目录才能保证加载器解析到与本 venv 匹配的那个
    ``python312.dll``。append 会把这几个 DLL 同名目录的解析顺序交给运气。

    幂等：已在 PATH 中的目录不重复添加、也不移动其位置（否则 guard 每 60s
    一次 tick 会把 PATH 越堆越长）。比较用 :func:`_path_key`（normcase +
    normpath + 去尾斜杠）。

    ``env["PATH"]`` 缺失或为空也能工作；逃生阀 ``PL5_DISABLE_BASEPY_PATH=1``
    时整段跳过（测试隔离 / 紧急回退）。派生不出目录时**不动** PATH。
    """
    if _basepy_path_disabled(env):
        return
    dirs = base_python_dirs()
    if not dirs:
        return
    current = env.get("PATH")
    if current is None:
        current = ""
    parts = [p for p in str(current).split(os.pathsep) if p and p.strip()]
    existing = {_path_key(p) for p in parts}
    # 倒序 prepend：保证最终顺序是 [home, home\DLLs, ...原 PATH]。
    for d in reversed(dirs):
        key = _path_key(d)
        if key in existing:  # 已在 PATH 中 -> 不重复、不移动
            continue
        parts.insert(0, d)
        existing.add(key)
    env["PATH"] = os.pathsep.join(parts)


# 模块级幂等标记：SetErrorMode 被子进程继承，一次调用即可覆盖后续所有 spawn。
_LOADER_DIALOGS_SUPPRESSED = False


def suppress_loader_dialogs() -> None:
    """抑制 Windows 加载器失败时的 GUI 错误框（本进程 + 所有后续子进程）。

    场景：DLL 解析失败（如 ``python312.dll`` 找不到）时，若**子进程无控制台**
    ——``subprocess.run(..., capture_output=True)``、计划任务上下文、从 GUI
    应用 spawn ——Windows 会在**用户桌面**弹「由于找不到 …dll，无法继续执行
    代码」。这条已经真实发生过一次。

    机制：``SetErrorMode(prev | SEM_FAILCRITICALERRORS | SEM_NOGPFAULTERRORBOX
    | SEM_NOOPENFILEERRORBOX)``。**必须是 OR 而不是覆盖**——覆盖会把调用方
    （或宿主进程）原有的 error mode 位清掉，可能引出别处的弹框/静默行为变化。

    关键语义（勿误读）：
      * 该设置**被子进程继承**，所以一次调用即可覆盖后续所有 spawn；
      * 它只抑制「弹框」，**不改变退出码**——``rc=0xC0000135`` 依然能被
        :func:`interpreter_ok` 正常探测到，故障不会被掩盖。

    幂等（模块级 flag）、非 Windows 直接返回、**绝不抛异常**。
    """
    global _LOADER_DIALOGS_SUPPRESSED
    if os.name != "nt":
        return
    if _LOADER_DIALOGS_SUPPRESSED:
        return
    try:
        import ctypes

        kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        try:
            prev = int(kernel32.GetErrorMode())
        except Exception as e:  # 拿不到就按 0 处理（不因此放弃抑制）
            _LOGGER.debug("[pl5_proc_utils] GetErrorMode 失败(按 0 处理): %r", e)
            prev = 0
        # SEM_FAILCRITICALERRORS | SEM_NOGPFAULTERRORBOX | SEM_NOOPENFILEERRORBOX
        flags = 0x0001 | 0x0002 | 0x8000
        kernel32.SetErrorMode(prev | flags)
        _LOADER_DIALOGS_SUPPRESSED = True
        _LOGGER.debug(
            "[pl5_proc_utils] 已抑制加载器弹框 prev_error_mode=0x%04X -> 0x%04X",
            prev, prev | flags,
        )
    except Exception as e:
        _LOGGER.debug("[pl5_proc_utils] 加载器弹框抑制失败(忽略): %r", e)


def build_safe_env(base=None):
    """Env for a PL5 child process: memory-safe thread limits + fast-mode
    flags stripped + 基座 Python 目录前置进 PATH.

    Shared by pl5_launcher.py, pl5_guard.py and monitor/cycle_sentinel.py.

    Call this at LAUNCH time (not import time) so the memory reading is fresh
    for every (re)launch.

    [2026-10-29] 末尾追加 :func:`_prepend_base_python_to_path`：本仓库
    ``venv\\Scripts\\python.exe`` 没有自带的 ``python312.dll``，加载器阶段只能
    靠 PATH 解析到基座目录；不前置的话，任何「PATH 里没有 Python312」的父环境
    （Git Bash / 计划任务变体 / 从 GUI spawn）拉起的子进程都会 0xC0000135。
    该步骤幂等且可被 ``PL5_DISABLE_BASEPY_PATH=1`` 关闭。
    """
    env = dict(os.environ if base is None else base)
    threads = resolve_num_threads(env=env)
    for key in THREAD_ENV_KEYS:
        env[key] = threads
    for flag in FAST_MODE_FLAGS:
        env.pop(flag, None)
    _prepend_base_python_to_path(env)
    return env


# ---------------------------------------------------------------------------
# Detached child launch -- SINGLE SOURCE OF TRUTH（2026-12-24）
# ---------------------------------------------------------------------------
# 历史形态：pl5_guard._launch 与 cycle_sentinel._launch 各写一份 Popen 参数
# （creationflags / start_new_session / close_fds / build_safe_env / 日志追加）。
# 两份副本的分离代价已在 build_safe_env 上有过先例（2026-09-01 线程数漂移）：
# 任一侧改了 detach 语义（例如 POSIX 下漏 start_new_session），另一侧毫无感知。
# 现统一到本函数，两侧只保留带自己日志标签的薄封装（签名与返回值不变）。
_POSIX_LAUNCH = os.name != "nt"
_DETACH_FLAGS = (
    0
    if _POSIX_LAUNCH
    else (
        subprocess.CREATE_NEW_PROCESS_GROUP
        | subprocess.CREATE_NO_WINDOW
        | subprocess.DETACHED_PROCESS
    )
)
_DETACH_KWARGS = {"start_new_session": True} if _POSIX_LAUNCH else {}


def launch_detached(
    python_exe,
    script,
    log_name,
    *,
    args=None,
    root=None,
    logs_dir=None,
    logger=None,
    dry_run=False,
) -> int:
    """以脱离父进程的方式启动 PL5 脚本，stdout/stderr 追加到 ``logs/<log_name>``。

    返回子进程 pid；``dry_run=True`` 时不启动、返回 -1（仅留日志）。
    Popen 的异常**不吞**：调用方（cycle_recovery.run）需要据此记录 launch_failed
    并进入下一轮尝试，而不是把「没起来」当成「已起来」。
    """
    _log = logger or _LOGGER
    base = Path(root) if root else _ROOT
    logs = Path(logs_dir) if logs_dir else base / "logs"
    if dry_run:
        _log.info(f"[dry-run] would launch {Path(script).name} {' '.join(args or [])}")
        return -1
    env = build_safe_env()
    with open(str(logs / log_name), "a", encoding="utf-8") as f:
        proc = subprocess.Popen(
            [str(python_exe), str(script)] + list(args or []),
            cwd=str(base),
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=f,
            stderr=subprocess.STDOUT,
            creationflags=_DETACH_FLAGS,
            close_fds=True,
            **_DETACH_KWARGS,
        )
    _log.info(
        f"launched {Path(script).name} pid={proc.pid} -> {log_name} "
        f"(threads={env['OMP_NUM_THREADS']})"
    )
    return proc.pid


# ---------------------------------------------------------------------------
# Pre-cycle audit gate (2026-09-05) -- SINGLE SOURCE OF TRUTH
# ---------------------------------------------------------------------------
# 客户要求（2026-09-05 23:11）：22:00 锚点体系不变，但主链必须等「启动前全自动
# 排查修复」彻底完成后再拉起——保证主链启动的是健康系统，不带着问题执行。
# [2026-10-28 更新] 客户把系统启动锚点由 22:00 平移至 23:01；本节其余文字
# （含上面的引述）保留为当时的要求原貌，实际生效时刻以 LAUNCH_BOUNDARY_* 为准。
#
# 机制：pre_cycle_deep_audit.py 运行期间在 logs/pre_cycle_audit.lock 持锁；
# guard / sentinel 在拉起 pipeline 前先查本锁（两处调用方禁止内联副本）：
#   * 锁新鲜（mtime <= PRE_AUDIT_LOCK_FRESH_SEC）   -> 推迟拉起（排查进行中）
#   * 锁标记 blocked 且未过 valid_until             -> 本轮禁拉起（GATE_BLOCK）
#   * 锁老化 / blocked 过期                          -> 视为 stale 清除，
#     恢复常规自愈（排查进程崩溃的最坏情况是主链晚 ~45min 启动，不是永锁）
# 历史教训对齐：与 build_safe_env 同理——guard 与 sentinel 曾因内联副本漂移
# 出事（2026-09-01），锁逻辑必须单源。
#
# 【已接线 2026-09-28 / O-22】：read_audit_lock_info() 为**只读诊断**出口，
# 已被 pl5_guard._log_audit_defer() 与 cycle_sentinel step 调用，用于给 defer
# 日志补上 blocked/reason/valid_until/lock_pid/lock_age 字段并在超时后升级
# WARNING（详见 pl5_guard.AUDIT_DEFER_WARN_AFTER_SEC）。判定与 stale 清理仍
# 只由 pre_audit_lock_active() 负责，调用方不得据此改判拉起与否。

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
    except Exception as e:
        # [B-01 静默except加固] 控制流零变更：仍返回 None，仅补留痕。
        # 调用方（pre_audit_lock_active / read_audit_lock_info）均先 stat 成功才走到这里，
        # 故本 except = 锁文件存在但损坏/不可读，属值得留痕的异常态（半截 JSON 等）。
        _LOGGER.warning(
            "[pl5_proc_utils:L376] audit lock 读取/解析失败(按 None 处理, 走新鲜窗口兜底): %r", e
        )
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
    except OSError as e:
        # [B-01 静默except加固] 控制流零变更：仍按无锁返回 False。
        # FileNotFoundError = 无锁（日间常态，guard/sentinel 每 60s/5min 心跳轮询），
        # 若无条件 WARNING 将产生 ~1440 行/天刷屏（噪声纪律），仅非预期 OSError 留痕。
        if not isinstance(e, FileNotFoundError):
            _LOGGER.warning(
                "[pl5_proc_utils:L396] audit lock stat 失败(按无锁处理): %r", e
            )
        return False

    data = _audit_lock_read()
    if data and data.get("blocked"):
        exp = None
        try:
            vu = data.get("valid_until")
            exp = _dt.fromisoformat(vu) if vu else None
        except Exception as e:
            # [B-01 静默except加固] 控制流零变更：仍按 exp=None 落到新鲜窗口兜底，仅补留痕。
            _LOGGER.warning(
                "[pl5_proc_utils:L405] valid_until 解析失败(按 None 处理): %r", e
            )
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


def read_audit_lock_info():
    """只读诊断：返回启动前排查锁的摘要（**不判定、不删除、不写任何状态**）。

    与 pre_audit_lock_active() 的分工：判定与 stale 清理永远是后者单源裁决，
    本函数只给 guard / sentinel 的 defer 日志补上「谁持锁、为什么、到什么时候」。

    动机（O-22，2026-09-26 事件复盘）：block 锁生效后 guard 连续 defer 约
    5h45m，而日志只有一句固定 INFO 文案，运维侧无法区分「排查跑得慢」与
    「本轮被禁拉起」，只能事后翻事故文档才定位。补齐字段后长时间静默推迟
    在日志里即可自解释。
    """
    info = {
        "exists": False,
        "blocked": None,
        "reason": "",
        "valid_until": "",
        "pid": None,
        "age_sec": None,
    }
    try:
        info["age_sec"] = round(time.time() - PRE_AUDIT_LOCK_PATH.stat().st_mtime, 1)
        info["exists"] = True
    except OSError as e:
        # [B-01 静默except加固] 控制流零变更：仍返回 exists=False 的 info。
        # 与 L396 同策略：FileNotFoundError = 无锁常态（只读诊断高频轮询），仅其他 OSError 留痕。
        if not isinstance(e, FileNotFoundError):
            _LOGGER.warning(
                "[pl5_proc_utils:L443] audit lock stat 失败(按不存在处理): %r", e
            )
        return info
    data = _audit_lock_read()
    if isinstance(data, dict):
        info["blocked"] = bool(data.get("blocked"))
        info["reason"] = str(data.get("reason") or "")
        info["valid_until"] = str(data.get("valid_until") or "")
        info["pid"] = data.get("pid")
    return info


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


def atomic_write_json(path, obj, *, indent=2):
    """Monitor 层原子写 JSON（与 src/core/utils/atomic_io.atomic_write_json 同语义，
    但本文件不依赖 src 包，供 cycle_sentinel / pl5_guard 等 stealth 脚本独立使用）。

    Windows 下 os.replace 等价 MoveFileEx，临时文件与终态同目录，原子替换、安全；
    失败时清理临时文件并上抛，杜绝半截/残留锁文件。
    """
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + ".tmp")
    try:
        tmp.write_text(_json_util.dumps(obj, ensure_ascii=False, indent=indent), encoding="utf-8")
        os.replace(tmp, p)
    except Exception as e:
        # [B-01 静默except加固] 控制流零变更：仍清理临时文件并 raise 上抛，仅补留痕。
        _LOGGER.warning(
            "[pl5_proc_utils:L484] atomic_write_json 写入失败 path=%s(清理临时文件后上抛): %r",
            p, e, exc_info=True,
        )
        try:
            if tmp.exists():
                tmp.unlink()
        except Exception as cleanup_err:
            # [B-01 静默except加固] 控制流零变更：外层 raise 照常执行，仅补清理失败留痕。
            _LOGGER.warning(
                "[pl5_proc_utils:L488] 临时文件清理失败 path=%s: %r", tmp, cleanup_err
            )
        raise


# ---------------------------------------------------------------------------
# 单启动轮重启配额（R1 修复·2026-09-22 / 边界修订 2026-10-28）-- SINGLE SOURCE OF TRUTH
# 「一轮」= 一次 23:01 正式启动到次日收尾（约 01:47；启动锚点 2026-10-28 由 22:00
# 平移至 23:01），归集键见 _restart_cap_key()。
# ---------------------------------------------------------------------------
# 统一为 logs/restart_cap.json 单一持久化真源，两个启动器共享同一配额。
MAX_PIPELINE_RESTARTS_PER_DAY = 6  # 单一真源：guard 与 sentinel 都必须引用本值

# [D2 修复·2026-10-28] 同一启动轮内允许的**连续损坏**次数上限，达到即 fail-closed。
# 取舍见 _recover_corrupt_cap() 的 docstring：一次性损坏自愈，连续损坏才收口。
CORRUPT_EVENTS_FAIL_CLOSED = 3

# 损坏文件隔离文件名：restart_cap.corrupt.<YYYYmmdd_HHMMSS>.json（同目录）
_QUARANTINE_PREFIX = "restart_cap.corrupt."
_QUARANTINE_TS_FMT = "%Y%m%d_%H%M%S"


def _restart_cap_path() -> Path:
    """配额文件路径；PL5_RESTART_CAP_PATH 环境变量可覆盖（测试隔离用）。
    调用时解析，使测试无需重载模块即可换路径。"""
    env = os.environ.get("PL5_RESTART_CAP_PATH")
    if env:
        return Path(env)
    return Path(__file__).resolve().parent.parent / "logs" / "restart_cap.json"


def _restart_cap_key(now=None) -> str:
    """配额归集键 = ``now`` 所属**启动轮**的起点日期（23:01 锚定，非自然日）。

    WHY（D1 缺陷，2026-10-28 修）：旧实现用 ``strftime("%Y-%m-%d")`` 以**零点**
    为日界，于是 00:00 一过配额归零重计，单轮实际可重启 12 次（22:00 轮 6 次 +
    零点后 6 次），OOM 死循环保护被腰斩。生产实证 logs/pl5_guard.log:264886-264888——
        23:59:44 [ERROR] restart cap (6) reached today -> wait for next 22:00 launch
        00:00:47 [INFO]  pipeline restarted (pipeline missing); restart #1, free mem 3056MB

    边界取 ``current_launch_window_start``（**启动轮**归属边界）。客户 2026-10-28
    决策把启动锚点从 22:00 平移到 23:01，因此该函数与 ``current_cycle_start``
    （``today_cycle_done`` 的宽限期边界）现在**同值**。两者**仍然刻意分成两个函数**
    （语义不同、便于未来再次分叉、且四处同源约束不变），详见
    ``current_launch_window_start`` 的 docstring。
    要点：同值是因为「启动时刻被挪到了周期锚点上」，**不是**因为「周期锚点可以兼任
    配额归属边界」—— 不要让 ``today_cycle_done`` 的宽限期语义来决定配额归属。

    兼容性（**不需要**任何数据迁移）：新窗口 [D 23:01, D+1 23:01) 与旧口径
    「22:00 启动轮」在 [D 23:01, D+1 22:00) 完全重合，旧口径写入的 "D" 照常命中；
    仅 [D 22:00, D 23:01) 这 61 分钟会错位成 "D-1"，且只影响改动上线后的第一个
    22:00-23:01（一次性、方向为放宽），详见 ``current_launch_window_start``。

    **不变式**：read_restart_cap 与 bump_and_check_restart_cap 对**同一个 now**
    必须算出同一个键 —— 两者只能经由本函数取键，禁止再各自 strftime 拼日界。
    损坏隔离计数（_count_quarantine_events）也用本函数反算窗口，四处同源。

    NOTE: 必须显式把 ``_t`` 传给边界函数 —— 它们在入参为 None 时会自己取
    ``datetime.now()``，漏传会让「判定用的 now」与「取键用的 now」分叉
    （跨边界的同一 tick 内即可复现，正是 D1 的成因）。
    """
    _t = now or _dt.now()
    return current_launch_window_start(_t).strftime("%Y-%m-%d")


def _parse_quarantine_ts(name: str):
    """从隔离文件名解析时刻；非本模块命名返回 None。

    兼容同一秒内的去重后缀（``..._20261028_000045_1.json``）：先按全串解析，
    失败再用最后一个 ``_`` 前的前缀解析。
    """
    if not (name.startswith(_QUARANTINE_PREFIX) and name.endswith(".json")):
        return None
    ts = name[len(_QUARANTINE_PREFIX): -len(".json")]
    for cand in (ts, ts.rsplit("_", 1)[0]):
        try:
            return _dt.strptime(cand, _QUARANTINE_TS_FMT)
        except Exception:
            continue
    return None


def _count_quarantine_events(directory: Path, key: str) -> int:
    """统计**同一启动轮**内已隔离的损坏文件数（corrupt_events 的重建依据）。

    隔离文件名自带时间戳，而 ``_restart_cap_key``（23:01 启动轮锚定）是纯函数
    ⇒ 无需额外状态文件就能跨进程、跨 guard 自重启地累计「本轮损坏了几次」
    （配额文件本身已损坏，读不出字段，只能这样重建计数）。
    归属边界与配额键**同源**（都走 ``_restart_cap_key``），禁止这里另算窗口。
    """
    n = 0
    try:
        for entry in directory.iterdir():
            when = _parse_quarantine_ts(entry.name)
            if when is None:
                continue
            if _restart_cap_key(when) == key:
                n += 1
    except FileNotFoundError:
        return 0  # 目录不存在 = 还没有任何隔离文件
    except Exception as e:
        _LOGGER.warning(
            "[pl5_proc_utils] 隔离文件扫描失败(按 0 计) dir=%s: %r", directory, e
        )
    return n


def _quarantine_corrupt_cap(path: Path, key: str, now=None) -> int:
    """把损坏的配额文件改名为 ``restart_cap.corrupt.<YYYYmmdd_HHMMSS>.json``。

    Returns: **隔离前**同窗口的隔离文件数（调用方 +1 即本次 corrupt_events）。

    隔离失败（被占用 / 无权限）只记 warning：隔离是取证与自愈手段，不能让
    「读配额」这条心跳路径抛异常。同一秒内多次隔离时文件名追加 ``_1``/``_2`` 去重。
    """
    prior = _count_quarantine_events(path.parent, key)
    stem = f"{_QUARANTINE_PREFIX}{(now or _dt.now()).strftime(_QUARANTINE_TS_FMT)}"
    target = path.parent / f"{stem}.json"
    idx = 1
    while target.exists() and idx <= 100:
        target = path.parent / f"{stem}_{idx}.json"
        idx += 1
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        os.replace(str(path), str(target))
        _LOGGER.error("[pl5_proc_utils] restart_cap 损坏文件已隔离 -> %s", target)
    except Exception as e:
        _LOGGER.warning(
            "[pl5_proc_utils] restart_cap 损坏文件隔离失败(忽略) path=%s target=%s: %r",
            path, target, e,
        )
    return prior


def _recover_corrupt_cap(path: Path, key: str, now=None):
    """损坏配额文件的**单一处置入口**：隔离 -> 重建计数文件。

    Returns: ``(payload, blocked)``。payload 已按 ``key`` 规范化且 restart_count=0；
    ``blocked=True`` 表示本轮应视为「配额已满」。

    设计取舍（**刻意不**一律 fail-closed）：一次性损坏（AV 扫描撞上写入、断电
    半截写）由「隔离 + 重写」自愈；若当场就按「已满」处理，会把一次可自愈的
    文件故障升级成整夜不重启 —— 对生产是更糟的结果。只有**同一启动轮内连续**
    CORRUPT_EVENTS_FAIL_CLOSED(3) 次损坏才 fail-closed：连续损坏说明有外部进程
    在反复删除/破坏配额文件（AV、清理脚本），此时继续按 0 计等于把上限保护彻底
    废掉，宁可少重启也不能放任 OOM 死循环。
    """
    prior = _quarantine_corrupt_cap(path, key, now)
    events = prior + 1
    payload = {
        "restart_day": key,
        "restart_count": 0,
        "corrupt_events": events,
        "corrupt_at": (now or _dt.now()).isoformat(timespec="seconds"),
    }
    try:
        # 重建写盘只为持久化 corrupt_events / 复位计数，**不推进配额**。
        atomic_write_json(path, payload)
    except Exception as e:
        _LOGGER.error(
            "[pl5_proc_utils] restart_cap 隔离后重建失败(本次仍按 0 计) path=%s: %r",
            path, e,
        )
    blocked = events >= CORRUPT_EVENTS_FAIL_CLOSED
    if blocked:
        _LOGGER.error(
            "[pl5_proc_utils] restart_cap 本轮连续损坏 %d 次(>= %d) -> fail-closed，"
            "本轮不再自动重启 pipeline；请检查是否有外部进程反复破坏 %s",
            events, CORRUPT_EVENTS_FAIL_CLOSED, path,
        )
    return payload, blocked


def _load_restart_cap_state(key: str, now=None):
    """读取配额状态并统一处置「缺失 / 损坏 / 跨窗口」。Returns (payload, blocked)。

    * 文件缺失 —— 首次运行常态：按 0 计，不写盘、不计 corrupt。
    * 其他任何异常（不可读 / JSON 坏 / 顶层不是 object / 字段非法）—— 走
      ``_recover_corrupt_cap``（隔离 + 重建 + corrupt_events 累计）。
    * ``restart_day != key``（跨窗口）—— 计数归零，不写盘（写盘留给 bump）。
    """
    path = _restart_cap_path()
    try:
        st = _json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        # 与旧行为完全一致：不算损坏（日间空闲 tick 会反复走这条分支）。
        return {"restart_day": key, "restart_count": 0, "corrupt_events": 0}, False
    except Exception as e:
        _LOGGER.error(
            "[pl5_proc_utils] restart_cap 不可读/JSON 坏(-> 隔离后重建) path=%s: %r",
            path, e,
        )
        return _recover_corrupt_cap(path, key, now)

    corrupt_err = None
    if not isinstance(st, dict):
        corrupt_err = f"payload 顶层不是 JSON object({type(st).__name__})"
    else:
        try:
            int(st.get("restart_count", 0) or 0)
            int(st.get("corrupt_events", 0) or 0)
            if not isinstance(st.get("restart_day", ""), str):
                corrupt_err = f"restart_day 类型非法({type(st.get('restart_day')).__name__})"
        except Exception as e:
            corrupt_err = f"计数字段非法: {e!r}"
    if corrupt_err is not None:
        _LOGGER.error(
            "[pl5_proc_utils] restart_cap 字段非法(-> 隔离后重建) path=%s: %s",
            path, corrupt_err,
        )
        return _recover_corrupt_cap(path, key, now)

    if st.get("restart_day") != key:
        # 跨入新启动轮：上一轮计数作废，corrupt_events 同步归零（键变即重置）。
        return {"restart_day": key, "restart_count": 0, "corrupt_events": 0}, False

    events = int(st.get("corrupt_events", 0) or 0)
    blocked = events >= CORRUPT_EVENTS_FAIL_CLOSED
    if blocked:
        _LOGGER.error(
            "[pl5_proc_utils] restart_cap corrupt_events=%d(>= %d) -> fail-closed，"
            "本轮不再自动重启 pipeline",
            events, CORRUPT_EVENTS_FAIL_CLOSED,
        )
    out = {
        "restart_day": key,
        "restart_count": int(st.get("restart_count", 0) or 0),
        "corrupt_events": events,
    }
    # 【2026-12-24 闭环修复】同窗口内必须把 override 审计透传出去：本函数此前只回
    # 3 个字段，bump 写回时 overrides 被静默丢弃 → 「每启动轮仅一次 override」失守。
    if isinstance(st.get("overrides"), list) and st["overrides"]:
        out["overrides"] = st["overrides"]
    if isinstance(st.get("override_note"), str) and st["override_note"]:
        out["override_note"] = st["override_note"]
    return out, blocked


def read_restart_cap(now=None):
    """只读预检：返回 (本轮已用次数, 启动轮键 ``YYYY-MM-DD``)。

    键 = 启动轮起点（23:01 锚定，见 ``_restart_cap_key`` /
    ``current_launch_window_start``），**不是**自然日 ——
    这是 D1 修复的核心：零点不再重置配额。
    （2026-10-28 起启动锚点与周期锚点同为 23:01，两者仍分属两个函数：
    键只由启动轮归属边界决定，语义见 ``current_launch_window_start``。）
    文件缺失 / 跨窗口 -> 次数按 0 计；文件损坏 -> 隔离 + 重建（见
    ``_recover_corrupt_cap``），单次损坏仍按 0 计，同周期连续 3 次则 fail-closed
    返回 ``(MAX_PIPELINE_RESTARTS_PER_DAY, key)``。
    全程 naive 本地墙钟 + 日期字符串比较，规避 naive/aware 混比（该 bug 家族
    已在本仓库出现 4 次）。
    """
    key = _restart_cap_key(now)
    st, blocked = _load_restart_cap_state(key, now)
    if blocked:
        return MAX_PIPELINE_RESTARTS_PER_DAY, key
    return int(st.get("restart_count", 0) or 0), key


def bump_and_check_restart_cap(max_per_day=MAX_PIPELINE_RESTARTS_PER_DAY, *, now=None):
    """配额内原子自增，返回 (allowed, count)。

    未超限：原子写盘 +1 并返回 (True, 新计数)；
    已达上限：返回 (False, 当前计数) 且**不写盘**（被拒绝的调用不消耗配额）。
    这是唯一允许写配额文件的入口——guard 与 sentinel 必须共用，禁止再各自维护
    内存/私有状态计数（否则配额再次分裂，回到 6+6=12/周期）。

    计数口径（D1）：按 23:01 锚定的**启动轮**归集，与 read_restart_cap 用同一个
    ``_restart_cap_key(now)``，两者对同一 now 必须得到同一键。
    （启动锚点 2026-10-28 由 22:00 平移至 23:01；归属边界与
    ``today_cycle_done`` 的宽限期边界同值但仍是两个函数，见
    ``current_launch_window_start``。）
    损坏口径（D2）：单次损坏隔离后重建、仍按 0 起算；同一启动轮内连续
    ``CORRUPT_EVENTS_FAIL_CLOSED`` 次损坏则返回 ``(False, MAX_PIPELINE_RESTARTS_PER_DAY)``
    且**不推进配额计数**（重建写盘仅用于持久化 corrupt_events，不等于自增）。
    """
    _now = now or _dt.now()
    key = _restart_cap_key(_now)
    st, blocked = _load_restart_cap_state(key, _now)
    if blocked:
        _LOGGER.error(
            "[pl5_proc_utils] restart_cap 连续损坏达阈值 -> 拒绝本次重启且不推进配额"
        )
        return False, MAX_PIPELINE_RESTARTS_PER_DAY
    try:
        count = int(st.get("restart_count", 0) or 0)
    except Exception as e:
        # [B-01 静默except加固] 控制流零变更：仍按 0 计，仅补留痕。
        _LOGGER.warning(
            "[pl5_proc_utils:L546] restart_count 字段解析失败(bump 按 0 计): %r", e
        )
        count = 0
    if count >= int(max_per_day):
        return False, count
    count += 1
    payload = {
        "restart_day": key,
        "restart_count": count,
        "corrupt_events": int(st.get("corrupt_events", 0) or 0),
        "last_restart_at": _now.isoformat(timespec="seconds"),
    }
    # 【2026-12-24 闭环修复】override 审计必须随配额一起写回：否则 override 之后的
    # 首次自增就会抹掉 overrides，cycle_recovery.reset_restart_cap_once 便再也看不到
    # 「本轮已 override」，变成可无限 override —— 直接击穿「每启动轮仅一次」的底线。
    # 唯一来源是 _load_restart_cap_state 的透传（同窗口内保留、跨窗口自然丢弃），
    # 不再另开「回读原始文件」的第二条路径（两套实现必然漂移）。
    if isinstance(st.get("overrides"), list) and st["overrides"]:
        payload["overrides"] = st["overrides"]
    if isinstance(st.get("override_note"), str) and st["override_note"]:
        payload["override_note"] = st["override_note"]
    atomic_write_json(_restart_cap_path(), payload)
    return True, count


# ---------------------------------------------------------------------------
# 解释器可用性预检（D3 修复·2026-10-28）-- SINGLE SOURCE OF TRUTH
# ---------------------------------------------------------------------------
# WHY: venv\Scripts\python.exe 与基座 python.exe 是**同字节复制品**（md5 相同，
# 105832 字节），真正依赖 venv\pyvenv.cfg 的 home= 与基座的 python312.dll。
# 基座被卸载/升级后，venv 目录里文件全在、Path.exists() 全真，但解释器跑不起来
# —— 这是「存在但不可执行」，任何 exists() 级自检都抓不到。
#
# 旧代码在锁内**先扣配额后 _launch**（改前 pl5_guard.py:472 bump -> :479 launch；
# 改后预检在 :503、bump 在 :505、_launch 在 :512 —— 预检严格早于扣配额），
# 于是 Popen 抛 OSError 时配额已被扣掉，异常只被 main_loop 的
# `except Exception: log.exception` 吞掉（cycle_sentinel 更糟：异常逃出 main() ->
# sys.exit(1)）。现在把「解释器能不能真正跑起来」前置到 bump **之前**：
# 不可执行 -> 不扣配额、不启动。guard 与 sentinel 共用本模块的**同一份**实现，
# 禁止在两处各写一份（副本漂移教训见 build_safe_env）。
#
# 【运维备注 2026-10-28 · 必读】这个 venv 是「手工复制型」而非 venvlauncher：
#   * venv\Scripts\python.exe == 基座 python.exe 的**同字节复制品**（md5 相同），
#     venv\Scripts\ 目录下**没有** python312.dll；
#   * 它靠 **PATH 上的 ...\Programs\Python\Python312\** 解析 python312.dll。
#   实测（活体 guard 进程 environ）：计划任务环境的 PATH 含该目录 ⇒ 探测 True；
#   若在**不含**该目录的 shell 里直接 exec，会拿到 rc=0xC0000135（STATUS_DLL_NOT_FOUND）
#   —— 这正是本会话「Git Bash 里跑 venv\Scripts\python.exe 恒 127」的根因。
#   ⇒ 因此：**从系统 PATH 移除 Python312 后，guard/sentinel 会 fail-closed 拒绝重启
#     并打 critical 告警（dedup_key="interpreter_broken"）。这是期望信号，不是故障**：
#     那种状态下即使扣了配额 _launch 也一样起不来。
DEFAULT_INTERP_PROBE_TTL = 600.0  # 秒；guard tick 60s，不能每 tick 起一个 python
INTERP_PROBE_CODE = "import pandas, numpy"
INTERP_PROBE_TIMEOUT = 30  # 秒；冷启动 numpy/pandas 导入在慢盘上也可用数秒
_INTERP_OK_CACHE = {"ts": 0.0, "ok": True, "exe": ""}


def _default_interpreter() -> Path:
    """本仓库约定的解释器位置 F:\\PL5\\venv\\Scripts\\python.exe。

    与 pl5_guard.VENV_PY / cycle_sentinel.VENV_PY 同源（两处都由此推导），
    避免「预检的解释器」与「真正启动用的解释器」不是同一个文件。
    """
    return _ROOT / "venv" / "Scripts" / "python.exe"


def _interp_probe_ttl() -> float:
    """探测结果缓存时长（秒）；``PL5_INTERP_PROBE_TTL`` 可覆盖，<=0 表示不缓存。"""
    raw = os.environ.get("PL5_INTERP_PROBE_TTL")
    if raw is None or str(raw).strip() == "":
        return DEFAULT_INTERP_PROBE_TTL
    try:
        return float(raw)
    except Exception as e:
        _LOGGER.warning(
            "[pl5_proc_utils] PL5_INTERP_PROBE_TTL 非法(按默认 %.0fs) value=%r: %r",
            DEFAULT_INTERP_PROBE_TTL, raw, e,
        )
        return DEFAULT_INTERP_PROBE_TTL


def _probe_stderr_tail(stderr, limit: int = 200) -> str:
    """把子进程 stderr 压成一行便于日志（解码失败不抛异常）。"""
    try:
        if isinstance(stderr, (bytes, bytearray)):
            text = stderr.decode("utf-8", "replace")
        else:
            text = str(stderr or "")
    except Exception:
        return "<unreadable>"
    return " ".join(text.split())[-limit:]


def interpreter_ok(python_exe=None, *, force: bool = False) -> bool:
    """``python_exe`` 能否**真正跑起来**（不是 exists()）—— 返回 True/False。

    判定 = ``<exe> -c "import pandas, numpy"`` 的 returncode 是否为 0。
    探测点选 ``import pandas, numpy`` 而非 ``-c pass``：生产主链第一步就要这两个
    包，只验证「解释器能启动」会漏掉 site-packages 被破坏的情形。

    结果缓存 ``_interp_probe_ttl()`` 秒（默认 600；``PL5_INTERP_PROBE_TTL`` 覆盖，
    <=0 完全不缓存）。缓存是必需的：guard 每 60s 一个 tick，冷启动一次 pandas+
    numpy 导入要数百毫秒到数秒，每 tick 起一个解释器既浪费又干扰主链内存。
    ``force=True`` 跳过缓存强制探测（运维/测试用）。

    超时 -> ``TimeoutExpired`` 是**唯一例外**：按可用（True）处理且不缓存，理由见
    下方「不对称代价」注释；其余异常（文件不存在 -> FileNotFoundError、无执行权限 ->
    OSError）一律判 False，绝不向调用方抛异常。

    **DLL 解析依赖（2026-10-28 实测，改动本函数前必读）**：本仓库的
    ``venv\\Scripts\\python.exe`` 是基座 ``python.exe`` 的同字节复制品，``Scripts\\``
    目录里**没有** ``python312.dll`` —— 它依赖 **PATH** 上的
    ``...\\Programs\\Python\\Python312\\`` 来解析 DLL。因此同一台机器上：
      * 计划任务环境（PATH 含 Python312）-> 本函数 True，``_launch`` 也成功；
      * 不含该目录的 shell 直接 exec -> rc=``0xC0000135``(STATUS_DLL_NOT_FOUND)
        -> 本函数 False（本会话「Git Bash 跑 venv python 恒 127」即此因）。
    换句话说，本函数的 False **与 _launch 会失败等价**，不是误伤：
    **从系统 PATH 移除 Python312 ⇒ guard/sentinel fail-closed 拒绝重启并打 critical
    （dedup_key="interpreter_broken"），这是期望信号而非故障**。
    """
    exe = str(python_exe) if python_exe else str(_default_interpreter())
    ttl = _interp_probe_ttl()
    if not force and ttl > 0 and _INTERP_OK_CACHE.get("exe") == exe:
        age = time.time() - float(_INTERP_OK_CACHE.get("ts") or 0.0)
        if 0.0 <= age < ttl:
            return bool(_INTERP_OK_CACHE.get("ok"))
    ok = False
    try:
        # 【2026-10-29】探测用的子进程**无控制台**（capture_output=True），
        # 正是「加载器失败 -> 用户桌面弹 GUI 错误框」的场景（已真实发生）。
        # 先抑制弹框再 spawn：只压弹框，不改退出码语义——rc=0xC0000135 仍会
        # 被下面的 returncode 判定捕获，故障不会被掩盖。
        suppress_loader_dialogs()
        proc = subprocess.run(
            [exe, "-c", INTERP_PROBE_CODE],
            timeout=INTERP_PROBE_TIMEOUT,
            capture_output=True,
        )
        ok = proc.returncode == 0
        if not ok:
            _LOGGER.error(
                "[pl5_proc_utils] 解释器探测失败 exe=%s rc=%s stderr=%s",
                exe, proc.returncode, _probe_stderr_tail(getattr(proc, "stderr", b"")),
            )
    except subprocess.TimeoutExpired:
        # 【不对称代价·2026-10-28】超时**不能**证明解释器坏了（Defender 冷扫描下
        # 一次 `import pandas, numpy` 完全可能超过 30s）。对「启动前闸门」而言，
        # 两类错误的代价极不对称：
        #   * 误判坏了(fail-closed) -> 拒绝重启 -> 可能丢掉整轮周期(S=10)；
        #   * 误判好了(fail-open)  -> 照常尝试启动 -> 若真坏，_launch 报错并烧 1 次
        #     配额，与加固前的旧行为**完全一致**，不会更糟。
        # 故超时走 fail-open，且**不写缓存**——避免把一次慢启动固化成任何结论。
        _LOGGER.warning(
            "[pl5_proc_utils] 解释器探测超时(%ss) exe=%s -> 按可用处理(不缓存)，"
            "交由 _launch 裁决",
            INTERP_PROBE_TIMEOUT,
            exe,
        )
        return True
    except Exception as e:
        ok = False
        _LOGGER.error(
            "[pl5_proc_utils] 解释器探测异常(判不可执行) exe=%s: %r", exe, e
        )
    _INTERP_OK_CACHE.update({"ts": time.time(), "ok": ok, "exe": exe})
    return ok


def interpreter_gate(
    python_exe=None,
    *,
    component: str = "pl5_guard",
    owner: str = "guard",
    logger=None,
) -> bool:
    """D3 预检 + 告警的**单源**封装：返回 True 才允许扣配额并启动子进程。

    * False：已 ``log.error`` + ``raise_alert("critical", ..., dedup_key=
      "interpreter_broken")``，调用方只需 ``return``（**不 bump、不 launch**）。
    * True：``resolve_alert`` 收起历史告警（自愈闭环），调用方继续原流程。

    ``logger`` 允许传入调用方自己的 logger，使日志标签落在 pl5_guard /
    cycle_sentinel 命名空间下（本模块只做兜底）。
    """
    exe = str(python_exe) if python_exe else str(_default_interpreter())
    _log = logger or _LOGGER
    if interpreter_ok(exe):
        try:
            from src.core.monitoring.alert_center import resolve_alert

            resolve_alert(component, dedup_key="interpreter_broken", reason="venv 解释器可执行")
        except Exception as e:
            _log.warning("alert_center resolve failed (non-blocking): %r", e)
        return True
    _log.error(
        "venv 解释器不可执行: %s (无法运行 `-c %s`) -> 不扣配额、不启动 pipeline；"
        "请检查基座 Python 是否被卸载/升级(venv\\pyvenv.cfg 的 home=)",
        exe, INTERP_PROBE_CODE,
    )
    try:
        from src.core.monitoring.alert_center import raise_alert

        raise_alert(
            "critical",
            component,
            f"venv 解释器不可执行: {exe} (无法运行 `-c {INTERP_PROBE_CODE}`); "
            "pipeline 无法自愈启动，请检查基座 Python",
            dedup_key="interpreter_broken",
            owner=owner,
        )
    except Exception as e:
        _log.warning("alert_center raise failed (non-blocking): %r", e)
    return False


# [guard-restart nudge 2026-10-14] 纯注释行，仅用于改变本文件 md5 以触发常驻 guard 的
# _DEP_FILE 指纹失配自重启，使其加载磁盘上含 O-62 联合指纹(_DEP_FILES) 的新 pl5_guard.py 字节码。
# 无任何行为影响；可安全保留或删除。
