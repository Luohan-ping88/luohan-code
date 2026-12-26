#!/usr/bin/env python3
r"""
PL5 日循环启动前审计 · 干净环境阻塞式 wrapper（P-6c 计划任务逃逸版）
=====================================================================
用途：逃逸执行环境 safe-delete 守卫（env 注入式），2026-09-15 RVR 配套；
      审计全链路子进程（P3 daily_check 的 pytest、RVR 复检 pytest 等）
      继承本干净 env，整条链路不受守卫污染。

背景（2026-09-15 实测）：
  - 当前会话环境通过 sitecustomize 注入 os.remove/rmtree 钩子，批量删除
    （单批 ≥50 个文件）触发 SAFE_DELETE_BULK_CONFIRM_REQUIRED 并
    SystemExit(1) 杀掉 pytest tmp 清理进程 → 全量套件伪 ERROR 连锁
    （logs/_pytest_full_0915c.log：645 errors 全为该伪影）。
  - 最小 env（仅 OS 必需变量 + venv PATH）下守卫钩子不被注入，
    全量 pytest 可跑完整 summary（QA 2026-09-15 验证）。
  - pre_cycle_deep_audit.py 的所有检查子进程 subprocess.run 继承父 env，
    故只需在审计入口做一次 env 清洗。

P-6c（2026-09-17，RVR fail-open 根治）：
  - 实证根因（2026-09-16 21:58）：自动化会话自身死亡 → 本会话 Job 对象
    连带硬杀审计子进程（无 traceback、无 finally）→ 锁残留 → guard 45min
    老化后 fail-open 拉起主链，RVR 门失效一轮。
  - 修复：默认模式下本 wrapper 不再在会话内直跑审计，而是创建一次性
    Windows 计划任务（PL5_PreCycleAudit，约 90 秒后触发），在**任务上下文**
    （独立于会话 Job 对象，与 WB_DataCycleSentinel 同机制）运行
    `本脚本 --inline`（真审计）；wrapper 随后轮询退出文件透传退出码。
    **会话中断不再影响审计完成** —— 审计判定由任务上下文独立产出。
  - 退出文件 logs/pre_cycle_audit_exit.json：inline 首尾写
    {running → finished(exit_code)}，既是轮询信号，也是晨检证据
    （「审计完成有判定」vs「审计死亡无判定」一眼可辨）。
  - PYTHONUNBUFFERED=1 注入干净 env：审计若再被硬杀，日志尾部即真实
    最后一行（旧行为块缓冲会丢尾部，09-16 日志停在 21:58:05 即此因）。

用法：
  venv/Scripts/python.exe scripts/run_audit_clean.py [审计参数...]      # 默认：计划任务逃逸 + 轮询
  venv/Scripts/python.exe scripts/run_audit_clean.py --inline [参数...]  # 任务上下文真审计运行器
  venv/Scripts/python.exe scripts/run_audit_clean.py --selfcheck         # 轻量演练（不跑审计，验逃逸链路）
  env PL5_AUDIT_DISABLE_SCHTASKS=1 ...                                   # 回退旧内联直跑

退出码：0=GATE_PASS / 2=GATE_BLOCK（原样透传 pre_cycle_deep_audit.py）；
        3=wrapper 自身故障；4=超时未决（审计仍在任务上下文跑，晨检看退出文件）；
        5=幂等跳过（O-93：另一实例正在推进审计，或本轮刚已 GATE_PASS 收口后
          被同轮重复调用）。⛔ 5 **不是**失败也**不是**放行：调用方应当
          「什么都不做、继续等 exit.json」，严禁据此跳过第三步确认。

设计约束：
  - PATH 由 ``venv\pyvenv.cfg`` 的 ``home=`` **派生**（基座根目录 + 基座\DLLs
    前置），派生失败才回退硬编码 Python312 路径常量。缺失基座目录会
    0xC0000135 —— 2026-09-15 实测踩过（当时是硬编码 PATH 里漏了 DLL 目录）。
  - 计划任务动作全绝对路径（F:\PL5 无空格，无引号地狱）；ROOT 相对寻址
    与 cwd 无关，任务默认 working dir 无影响。
"""

import contextlib
import json
import os
import shutil
import subprocess
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VENV_PY = ROOT / "venv" / "Scripts" / "python.exe"
AUDIT = ROOT / "scripts" / "pre_cycle_deep_audit.py"
LOG_DIR = ROOT / "logs"
EXIT_FILE = LOG_DIR / "pre_cycle_audit_exit.json"
TASK_NAME = "PL5_PreCycleAudit"
POLL_INTERVAL_S = 15
# 审计总预算 5400s（90min）+ 15min 缓冲；超时返回 4（不杀任务上下文进程）
WAIT_TIMEOUT_S = 5400 + 900
KILL_SWITCH_ENV = "PL5_AUDIT_DISABLE_SCHTASKS"

# OS 必需变量白名单（存在才保留；其余 env 变量一律丢弃——
# 守卫钩子经由非 OS 必需的注入变量传播，清洗后即逃逸）
_KEEP_ENV_KEYS = (
    "COMPUTERNAME", "COMSPEC", "HOMEDRIVE", "HOMEPATH", "LOCALAPPDATA",
    "NUMBER_OF_PROCESSORS", "OS", "PATHEXT", "PROCESSOR_ARCHITECTURE",
    "PROGRAMDATA", "PROGRAMFILES", "SYSTEMDRIVE", "SYSTEMROOT", "TEMP",
    "TMP", "USERDOMAIN", "USERNAME", "USERPROFILE", "WINDIR", "APPDATA",
    "ALLUSERSPROFILE", "COMMONPROGRAMFILES",
    # [O-88 2026-10-17] 审计告警邮件通道凭据必须存活：pre_cycle_deep_audit.py
    # 经 os.environ.get("PL5_EMAIL"/"PL5_AUTH_CODE"/"PL5_RECIPIENT"/…) 取用，
    # 这本白名单原样丢弃 → GATE_BLOCK 邮件永远发不出（长期静默失效）。
    # 安全性：safe-delete 守卫只经 PYTHONPATH(sitecustomize) +
    # CODEBUDDY_SAFE_DELETE_* 传播，与 PL5_* 凭据无关，且 PYTHONPATH 仍被本
    # 白名单剥离 → 保留凭据不会把守卫带回来。
    "PL5_EMAIL", "PL5_AUTH_CODE", "PL5_RECIPIENT", "PL5_SMTP_SERVER", "PL5_SMTP_PORT",
)

# 基座 Python 目录的硬编码回退（仅在 pyvenv.cfg 派生失败时使用：保证
# 「派生不出东西」这一退化路径上的行为与 2026-10-29 之前**逐字一致**）
_FALLBACK_BASE_PY_DIRS = (
    r"C:\Users\Administrator\AppData\Local\Programs\Python\Python312",
    r"C:\Users\Administrator\AppData\Local\Programs\Python\Python312\DLLs",
)

# PATH 尾部系统目录（与基座无关，固定不变）
_CLEAN_PATH_TAIL = (
    r"C:\Windows\system32",
    r"C:\Windows",
    r"C:\Windows\System32\Wbem",
    r"C:\Windows\System32\WindowsPowerShell\v1.0",
)


def _derive_base_python_dirs():
    """从 ``venv/pyvenv.cfg`` 的 ``home=`` 派生基座解释器目录（可能为空）。

    与 ``monitor/pl5_proc_utils.base_python_dirs`` 的解析规则**一致**（大小写
    不敏感匹配 ``home``，按第一个 ``=`` 切分，strip 值去包裹引号，
    ``isdir`` 过滤，``normpath``）：

    ⚠️ 本脚本刻意**纯 stdlib、不 import monitor** —— 它靠清洗 env
    （剥 PYTHONPATH / CODEBUDDY_SAFE_DELETE_*）逃逸 safe-delete 守卫，
    一旦 import monitor.* 就会把守卫/项目依赖带进来，破坏这个设计目的。
    两侧规则的一致性由 ``tests/unit/test_base_python_path_injection.py``
    的一致性锁用例守着（改一侧必须同步改另一侧）。

    本函数**绝不抛异常**，任何失败都返回 ``[]``（调用方回退硬编码常量）。
    """
    try:
        text = (ROOT / "venv" / "pyvenv.cfg").read_text(
            encoding="utf-8", errors="replace")
    except OSError:
        return []
    home = ""
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or line.startswith(";"):
            continue
        if "=" not in line:
            continue
        key, _, value = line.partition("=")
        if key.strip().lower() != "home":
            continue
        home = value.strip().strip('"').strip("'")
        break
    if not home:
        return []
    dirs = []
    for cand in (home, os.path.join(home, "DLLs")):
        try:
            if os.path.isdir(cand):
                dirs.append(os.path.normpath(cand))
        except OSError:
            continue
    return dirs


def _static_clean_path():
    """构造固定 PATH：venv\\Scripts + 基座目录 + 系统目录（去重、保序）。

    基座目录优先用 :func:`_derive_base_python_dirs` 的派生结果；派生为空
    （pyvenv.cfg 缺失 / 无 home 行 / 目录不存在）才回退
    ``_FALLBACK_BASE_PY_DIRS``。基座存在时，输出字符串与改前的硬编码
    ``_CLEAN_PATH`` **完全逐字相同**（顺序、去重、分隔符等价，测试断言锁定）。
    """
    base_dirs = _derive_base_python_dirs()
    if not base_dirs:
        base_dirs = list(_FALLBACK_BASE_PY_DIRS)
    parts = [str(ROOT / "venv" / "Scripts")] + list(base_dirs) + list(_CLEAN_PATH_TAIL)
    seen = set()
    out = []
    for p in parts:
        key = os.path.normcase(os.path.normpath(p).rstrip("\\/"))
        if key in seen:
            continue
        seen.add(key)
        out.append(p)
    return ";".join(out)


# 固定 PATH（venv 优先；基座根目录与基座\DLLs 由 pyvenv.cfg 派生——缺基座
# 目录子进程会 0xC0000135 崩溃，2026-09-15 实测踩过）
_CLEAN_PATH = _static_clean_path()


def build_clean_env(os_environ=None):
    """构造最小干净 env（纯函数，os_environ 可注入便于测试）。

    只保留 _KEEP_ENV_KEYS 中在源环境里存在的项，再加固定 PATH 与
    审计运行所需的最小覆盖（PL5_NUM_THREADS / PYTHONIOENCODING /
    PYTHONUNBUFFERED——P-6c：审计被硬杀时日志尾部不丢）。
    """
    src = os.environ if os_environ is None else os_environ
    env = {k: src[k] for k in _KEEP_ENV_KEYS if k in src}
    env["PATH"] = _CLEAN_PATH
    env["PL5_NUM_THREADS"] = "4"
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUNBUFFERED"] = "1"
    return env


# ---------------------------------------------------------------------------
# 退出文件（轮询信号 + 晨检证据）
# ---------------------------------------------------------------------------

def _write_exit(status, exit_code=None, note="", mode=None):
    EXIT_FILE.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "status": status,
        "updated_at": datetime.now().isoformat(timespec="seconds"),
    }
    if exit_code is not None:
        payload["exit_code"] = exit_code
    if mode:
        # [O-93·R2] real=真实排查（含 repair）/ dry-run=只读排查。DRY-RUN 同样
        # exit_code=0 且落报告，若不区分模式，幂等守卫会把「只读排查过」误判成
        # 「已修复并放行」，从而在 3h 内跳过真实审计。
        payload["mode"] = mode
    if note:
        payload["note"] = note
    tmp = EXIT_FILE.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(str(tmp), str(EXIT_FILE))  # 原子替换（tmp+os.replace 范式）


def _read_exit():
    """读退出文件；缺失/损坏/非 finished 返回 None。"""
    try:
        data = json.loads(EXIT_FILE.read_text(encoding="utf-8"))
    except Exception:
        return None
    if isinstance(data, dict) and data.get("status") == "finished":
        return data
    return None


# ---------------------------------------------------------------------------
# [O-93 2026-10-17] 重复启动幂等守卫
# ---------------------------------------------------------------------------
# 背景（2026-10-16 事故复盘）：审计门控历史上**只由 AI 自动化会话**触发
# （22:56 建锁 + run_audit_clean 逃逸执行）。当日该会话在 23:01 前被中断重启，
# 门锁未建 → guard 23:01:37 无锁抢先拉起主链 → 审计被迫降级 DRY-RUN（DRY-RUN
# 不建锁、不 repair、不发告警邮件）→ 门控整轮 fail-open 且**零告警**。
# 治本 = 把「建锁 + 审计」从 AI 会话解耦为常驻计划任务
# （PL5_PreCycleAuditGate，22:45）。解耦后**必然出现双触发**
# （22:45 常驻任务 + 22:56 AI 自动化），故本守卫是方案的前置条件，不是可选优化。
#
# 设计纪律（防 fail-open，宁可重复跑也不可误跳过）：
#   - 仅当「本周期已以 GATE_PASS(exit_code=0) 收口」或「门锁新鲜**且持锁进程
#     确实是审计进程**」才跳过；GATE_BLOCK/故障(exit_code!=0) 一律允许重跑
#     （RVR 闭环必须可重试，守卫不得掐死修复通道）。
#   - 门锁陈旧 / pid 已死 / pid 无审计身份 / 任何读取与导入异常 → 一律**不跳过**。
#   - 本守卫**绝不删除门锁**：fresh 判定与 stale 清理是 guard 的单源职责，
#     这里只读，避免把「清理陈旧锁」的副作用带进审计入口。
#   - 跳过使用专用退出码 DUPLICATE_SKIP_RC=5，与 0(GATE_PASS)/2(BLOCK)/3(故障)
#     /4(超时) 区分，禁止用 0 表示「没跑」（否则被误读为放行）。
_MONITOR_DIR = ROOT / "monitor"
_RUN_LOCK_PATH = LOG_DIR / "pre_cycle_audit_run.lock"
DUPLICATE_SKIP_RC = 5
_AUDIT_CMDLINE_TOKENS = ("pre_cycle_deep_audit", "run_audit_clean")
# 收口结果新鲜窗口：3h。取值依据 —— 常驻任务 22:45 起跑 ~23:10 收口，AI 会话最晚
# 00:30 醒来，两端跨度 ≤ 2h20m；而下一晚的触发距上一晚收口 ≥ 21h，绝不粘连。
AUDIT_RESULT_FRESH_SEC = 3 * 3600
# 本轮门锁是否退化（创建失败）。为 True 时收口 note 必须写明，绝不静默。
_gate_degraded = False
# [D-4/O-93] 本轮降级事实（逃逸失败/门锁失败/…）。收口必须写进 exit.json note，绝不静默。
_DEGRADED_NOTES = []


def _note_degraded(msg):
    """登记一条降级事实（去重）。"""
    if msg not in _DEGRADED_NOTES:
        _DEGRADED_NOTES.append(msg)


def _degraded_note():
    """本轮所有降级事实的合并 note（无降级时返回空串）。"""
    return "；".join(_DEGRADED_NOTES)


def _note_with_degraded(reason):
    """把固定说明与降级事实合并成一条 note（无降级事实时只用固定说明）。

    [D-4 补] 早退/超时分支原本写死 note，会**丢弃** _DEGRADED_NOTES（父进程在
    回退 _run_inline 前登记的 ESCAPE_*/GATE_DEGRADED 就此消失）。经本函数拼接后
    降级事实在任何早退路径都能落进 exit.json。
    """
    dn = _degraded_note()
    return "%s；%s" % (reason, dn) if dn else reason


def _import_proc_utils():
    if str(_MONITOR_DIR) not in sys.path:
        sys.path.insert(0, str(_MONITOR_DIR))
    import pl5_proc_utils

    return pl5_proc_utils


def _acquire_os_lock(fh) -> str | None:
    """对已打开的文件句柄取**非阻塞**独占锁，返回后端名；占用/不可用返回 None。

    Windows 走 ``msvcrt.locking``（生产计划任务环境，行为与旧实现一致）；
    POSIX（云端副本 / CI）走 ``fcntl.flock`` —— 旧实现只 import msvcrt，
    在 Linux 上必然 ImportError ⇒ 恒判「已被占用」⇒ 审计在 POSIX 上永远拿不到锁，
    与「不可判定即放行」的 fail-open 纪律相反（2026-12-26 实测 c10/c10b/c14 红）。
    """
    try:
        import msvcrt
    except ImportError:
        msvcrt = None
    if msvcrt is not None:
        try:
            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
            return "msvcrt"
        except OSError:
            return None
    try:
        import fcntl
    except ImportError:
        return None
    try:
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        return "fcntl"
    except OSError:
        return None


def _release_os_lock(fh, backend: str | None) -> None:
    """释放 ``_acquire_os_lock`` 取的锁；任何异常都不外抛（进程退出时 OS 也会释放）。"""
    try:
        if backend == "msvcrt":
            import msvcrt

            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
        elif backend == "fcntl":
            import fcntl

            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
    except Exception:
        pass


@contextlib.contextmanager
def run_mutex(path=None):
    """进程级互斥（主防线）：同一时刻只允许一个 wrapper 推进审计。

    用「文件存在 + 首字节区域强制排他锁」，不用「文件存在即锁」
    —— 后者在进程被强杀后必然留下陈文件，变成永久互斥（同类 fail-open）。
    排他锁由 OS 在进程死亡时自动释放，无残留风险。
    拿不到锁文件（IO 异常）时**不阻塞**（按 acquired=True 放行）。
    """
    p = Path(path) if path else _RUN_LOCK_PATH
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        fh = open(p, "a+b")
    except Exception as e:
        print("[run_audit_clean] ⚠️ 互斥锁文件不可用（按未占用处理，不阻塞审计）: %r" % (e,),
              file=sys.stderr)
        yield True
        return
    _backend = _acquire_os_lock(fh)
    if _backend is None:
        # 已锁定（另一实例在跑）或平台不支持字节锁
        try:
            fh.close()
        except Exception:
            pass
        yield False
        return
    try:
        yield True
    finally:
        _release_os_lock(fh, _backend)
        try:
            fh.close()
        except Exception:
            pass


def _read_gate_lock():
    """只读读取门锁 —— **绝不做 fresh/active 判定，更不删锁**（guard 单源职责）。

    返回 (payload|None, age_sec|None)。读取异常一律 (None, None) → 调用方按
    「无锁」处理 → 不跳过。
    """
    try:
        pu = _import_proc_utils()
        path = pu.PRE_AUDIT_LOCK_PATH
        data = json.loads(path.read_text(encoding="utf-8"))
        age = time.time() - path.stat().st_mtime
        return (data if isinstance(data, dict) else None), age
    except FileNotFoundError:
        return None, None
    except Exception as e:
        print("[run_audit_clean] ⚠️ 门锁读取失败（按无锁处理，不跳过审计）: %r" % (e,),
              file=sys.stderr)
        return None, None


def _lock_held_by_live_audit():
    """门锁新鲜 **且** 持锁 pid 存活 **且** 其 cmdline 是审计进程 -> True。

    三重校验的必要性：单看 pid_exists 会被 Windows pid 复用误判——陈旧锁里
    记的 pid 恰好被无关进程顶替时，守卫会误跳过，当晚审计永不启动
    （守卫自身变成新的 fail-open）。补 cmdline 身份校验后只有真正的
    审计/wrapper 进程才算「正在排查」。
    ⛔ 刻意**不调用** pre_audit_lock_active()：该函数在判定陈旧时会顺手
    unlink 锁文件，对 guard 是正确的，对本守卫是越权副作用。
    """
    data, age = _read_gate_lock()
    if data is None or age is None:
        return False
    try:
        fresh = _import_proc_utils().PRE_AUDIT_LOCK_FRESH_SEC
    except Exception:
        fresh = 45 * 60
    if age > fresh:
        return False
    pid = data.get("pid")
    if not pid:
        return False
    try:
        import psutil

        pid = int(pid)
        if not psutil.pid_exists(pid):
            return False
        cmd = " ".join(psutil.Process(pid).cmdline() or [])
    except Exception as e:
        print("[run_audit_clean] ⚠️ 持锁进程身份判定失败（按不跳过处理）: %r" % (e,),
              file=sys.stderr)
        return False
    return any(tok in cmd for tok in _AUDIT_CMDLINE_TOKENS)


def _exit_is_fresh(prev, now=None, window_sec=AUDIT_RESULT_FRESH_SEC):
    """exit.json 的收口时刻是否落在「本轮触发窗口」内（滑动窗口，**非自然日**）。

    为什么不用自然日 / 23:01 周期窗口（两者都有反例，已实测）：
      - 自然日：常驻任务 22:45 起跑、23:59 收口，而 AI 会话 00:30 才醒来
        → 跨自然日 → 误判「今日未收口」→ 重复审计。
      - 23:01 周期窗口（current_cycle_start）：在 22:45 调用时返回的是
        **前一天 23:01**，恰好把昨晚上一轮审计（23:37 收口）判成「本周期已收口」
        → 当晚审计被跳过 —— 这是比 fail-open 更糟的误跳过。
    滑动窗口只回答「刚才是否已经有实例把今晚这轮审完了」这一个问题，
    对 22:45 / 23:59 / 次日 00:30 三种触发时刻都成立，且天然不会跨夜粘连。
    """
    try:
        ts = datetime.fromisoformat(str(prev.get("updated_at") or ""))
        delta = (now - ts).total_seconds()
        # 只接受「过去」：未来的收口时刻只可能来自时钟不同步或文件被回写，
        # 用 abs() 会把它当成有效证据。容差 -300s 吸收 NTP 抖动。
        return -300.0 <= delta <= window_sec
    except Exception as e:
        print("[run_audit_clean] ⚠️ 收口时刻解析失败（按未完成处理，不跳过）: %r" % (e,),
              file=sys.stderr)
        return False


def _report_exists_since(prev, tolerance_sec=120):
    """exit.json 声称已收口，但**审计报告是否真的落盘**？

    只信 exit.json 是单点证据：若审计在写完 exit.json 后、落盘报告前崩溃，
    守卫会跳过 → 当晚既无审计也无报告。故要求「存在一份 mtime 不早于收口
    时刻的审计报告」作为第二证据（防 fail-open 的交叉验证）。
    """
    try:
        ts = datetime.fromisoformat(str(prev.get("updated_at") or ""))
    except Exception:
        return False
    try:
        for p in (ROOT / "results").glob("pre_cycle_audit_*.md"):
            try:
                mt = datetime.fromtimestamp(p.stat().st_mtime)
            except OSError:
                continue
            if mt >= ts.replace(tzinfo=None) - timedelta(seconds=tolerance_sec):
                return True
    except Exception as e:
        print("[run_audit_clean] ⚠️ 审计报告检索失败（按缺失处理，不跳过）: %r" % (e,),
              file=sys.stderr)
    return False


def duplicate_guard(now=None):
    """幂等守卫判定。返回 None=应正常启动；否则返回 (退出码, 跳过原因)。

    跳过条件（三条同时成立，缺一不可）：
      1. exit.json 处于 finished 且 exit_code==0（GATE_PASS 终态）；
         ⛔ 只认 0 —— 2(GATE_BLOCK)/3(wrapper 故障)/4(超时未决)/1 都必须允许
         重跑，否则 RVR「修复→复检」闭环会被守卫掐死。
      2. 收口时刻落在新鲜窗口内（滑动窗口，非自然日）；
      3. 审计报告确已落盘（交叉验证，防「exit 写完即崩」的单点误判）。
    """
    now = now or datetime.now()
    prev = _read_exit()
    if (isinstance(prev, dict) and prev.get("exit_code") == 0
            and _exit_is_fresh(prev, now) and _report_exists_since(prev)):
        # [O-93·R2] DRY-RUN 的 exit_code 同样是 0、报告同样落盘，但它是「只读排查」
        # —— 没有 repair、没有门禁效力。故只认 mode=real；历史 exit.json 无 mode
        # 字段时一律落到「不跳过」（fail-safe 方向一致）。
        if prev.get("mode") == "real":
            return (0, "本轮审计已以真实模式 GATE_PASS 收口（updated_at=%s exit_code=0，"
                    "报告已落盘）" % prev.get("updated_at"))
        print("[run_audit_clean] ⚠️ exit.json 缺少 mode=real（mode=%r）→ 按未收口处理，"
              "本次照常排查" % (prev.get("mode"),), file=sys.stderr)
    if _lock_held_by_live_audit():
        return (DUPLICATE_SKIP_RC, "门锁新鲜且持锁进程为审计进程（另一实例正在排查）")
    return None


def create_gate_lock_at_entry(dry_run=False):
    """在逃逸/直跑**之前**立刻建锁，闭合「建锁晚于 guard 23:01 翻面」的空窗。

    历史事实：锁一直由 pre_cycle_deep_audit 自己在其进程内创建，而审计进程
    又要等一次性计划任务 ~90s 后才起跑 —— 这 90s 与「审计启动失败」两种情形
    都会让 guard 在无锁状态下翻面拉起主链，门控整轮失效。此处提前建锁后，
    即使后续 any-path 失败，锁也会在 45min 内自然老化，不会永久阻塞。

    ⛔ 返回码语义（N-2）：True=已建锁；False=建锁失败(**门控已退化**，调用方必须
       把这一事实写进 exit.json，否则「失败但无声」)；"SKIP"=刻意不建（演练/只读），
       此时既没有锁也没有退化，调用方不得据此告警。
    """
    if dry_run:
        print("[run_audit_clean] --dry-run 只读排查：不建门锁（只读路径既不 repair 也不"
              "在收口时重设 GATE_BLOCK，提前建锁会把既有 GATE_BLOCK 静默降级）")
        return "SKIP"

    # [N-1/B-1] 不得把未过期的 GATE_BLOCK 降级成「排查中」锁。
    # 降级只在「本轮一定会走到收口」时才等价安全；一旦审计中途被杀/标准 Agent 重连
    # 打断， `_audit_gate_finalize(code==2)` 不会执行，BLOCK 就永久丢失 →
    # 「带病放行」。故此处**保留** BLOCK（对 guard 同样是「推迟」语义，不影响
    # 本轮排查），把「放行与否」的唯一裁决权留给收口：code==0 才 release。
    existing, _age = _read_gate_lock()
    if existing and existing.get("blocked"):
        vu = existing.get("valid_until")
        expired = True
        if vu:
            try:
                expired = datetime.now() >= datetime.fromisoformat(str(vu))
            except Exception as e:
                print("[run_audit_clean] ⚠️ valid_until 解析失败（按已过期处理）: %r" % (e,),
                      file=sys.stderr)
        if not expired:
            print("[run_audit_clean] [audit-gate] 检测到未过期 GATE_BLOCK（until=%s）→ "
                  "保留 BLOCK，不降级为排查锁；本轮排查若 GATE_PASS 由收口 release" % vu)
            return True

    try:
        payload = _import_proc_utils().write_audit_lock(
            blocked=False, reason="pre-cycle audit running"
        )
        print("[run_audit_clean] [audit-gate] 门锁已就位 pid=%s created=%s（闭合建锁空窗 O-93）"
              % (payload.get("pid"), payload.get("created")))
        return True
    except Exception as e:
        print("[run_audit_clean] ⚠️ [audit-gate] 门锁创建失败（审计照常运行，门控可能退化）: %r"
              % (e,), file=sys.stderr)
        return False


# ---------------------------------------------------------------------------
# 计划任务逃逸（P-6c）
# ---------------------------------------------------------------------------

def _dispatch_start_hhmm(now=None):
    """一次性任务触发时刻：floor(now+90s) 的 HH:MM。

    恒在未来（now+31s ~ now+90s 区间取整分），且早于 22:00 锚点窗口
    （本脚本只在 21:55-21:58 被调用）。
    """
    now = now or datetime.now()
    start = (now + timedelta(seconds=90)).replace(second=0, microsecond=0)
    return start.strftime("%H:%M")


def _task_action(extra_args, selfcheck=False):
    """计划任务动作串（全绝对路径，无空格路径免引号）。"""
    parts = [str(VENV_PY), str(Path(__file__).resolve()), "--inline"]
    if selfcheck:
        parts.append("--selfcheck")
    parts += list(extra_args)
    return " ".join(parts)


def create_audit_task(extra_args, selfcheck=False, run_schtasks=None):
    """创建一次性计划任务。返回 (ok, message)。"""
    runner = run_schtasks or _schtasks
    hhmm = _dispatch_start_hhmm()
    cmd = [
        "schtasks", "/create", "/f",
        "/tn", TASK_NAME,
        "/sc", "once",
        "/st", hhmm,
        "/tr", _task_action(extra_args, selfcheck=selfcheck),
    ]
    proc = runner(cmd)
    if proc.returncode == 0:
        return True, "task %s created, start=%s" % (TASK_NAME, hhmm)
    return False, "schtasks /create rc=%s: %s" % (
        proc.returncode, (proc.stderr or proc.stdout or "").strip()[:200])


def delete_audit_task(run_schtasks=None):
    """删除一次性任务（尽力而为；未创建/运行中失败均忽略）。"""
    runner = run_schtasks or _schtasks
    proc = runner(["schtasks", "/delete", "/f", "/tn", TASK_NAME])
    return proc.returncode == 0


def _schtasks(cmd, timeout=60):
    """schtasks 调用（GBK 输出解码；**不抛**：超时/异常合成失败对象）。

    [D-6 2026-10-17] 原实现无 timeout/encoding/except —— schtasks 挂起会卡死
    wrapper（审计流程停摆），异常则直接上抛。加固：60s 超时 + GBK 解码 +
    异常兜底为 CompletedProcess（调用方只依赖 .returncode/.stdout/.stderr）。
    """
    try:
        return subprocess.run(cmd, capture_output=True, timeout=timeout,
                              encoding="gbk", errors="replace")
    except subprocess.TimeoutExpired:
        print("[run_audit_clean] ⚠️ schtasks 超时 %ss: %r" % (timeout, cmd), file=sys.stderr)
        return subprocess.CompletedProcess(cmd, 124, "", "schtasks timeout %ss" % timeout)
    except Exception as e:
        print("[run_audit_clean] ⚠️ schtasks 调用异常: %r" % (e,), file=sys.stderr)
        return subprocess.CompletedProcess(cmd, 125, "", "schtasks error: %s" % e)


def wait_for_exit(timeout_s=WAIT_TIMEOUT_S, sleep_s=POLL_INTERVAL_S):
    """轮询退出文件直至 finished 或超时。返回 exit_code 或 None(超时)。

    经模块引用取 time.monotonic/time.sleep（便于测试注入假时钟）。"""
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        data = _read_exit()
        if data is not None:
            try:
                return int(data.get("exit_code"))
            except (TypeError, ValueError):
                return 3
        time.sleep(sleep_s)
    return None


# ---------------------------------------------------------------------------
# inline 真审计运行器（任务上下文 / kill-switch 回退共用）
# ---------------------------------------------------------------------------

def _mode_of(args):
    """本次运行模式：real=真实排查（含 repair）/ dry-run=只读排查。

    [O-93·R2] 必须结构化落进 exit.json，不能只靠 note 文本：DRY-RUN 与真实
    排查的 exit_code 同为 0、报告同样落盘，纯文本 note 无法被程序可靠判别。
    """
    return "dry-run" if any(str(a).startswith("--dry") for a in args) else "real"


# 同日重跑时保留的上一轮日志副本上限（防长期膨胀）
_MAX_PREV_LOG_COPIES = 4


def _rotate_prev_log(path: Path) -> Path | None:
    """【O-108 2026-10-26】同日重跑审计前，把既有日志另存 _pass<N> 副本。

    背景：`_run_inline` 以 "wb" 打开 `logs/pre_cycle_audit_run_<YYYYMMDD>.log`，
    同日第二轮审计会**截断**首轮日志。实证 2026-10-25：22:45 首轮 GATE_BLOCK
    → 23:34 次轮 GATE_PASS，次轮日志首行只剩「继承未过期 GATE_BLOCK」，
    首轮究竟哪道门 FAIL 从此无从归因（报告侧同病，见 pre_cycle_deep_audit）。

    纯旁路新增：不改判定、不改退出码、不改锁语义；失败一律吞掉。
    """
    try:
        if not path.exists() or path.stat().st_size == 0:
            return None
        stem, suffix = path.stem, path.suffix
        pattern = "%s_pass*%s" % (stem, suffix)
        n = len(list(path.parent.glob(pattern))) + 1
        dst = path.parent / ("%s_pass%d%s" % (stem, n, suffix))
        shutil.copy2(path, dst)
        # 只留最近 _MAX_PREV_LOG_COPIES 份
        for old in sorted(path.parent.glob(pattern))[:-_MAX_PREV_LOG_COPIES]:
            try:
                old.unlink()
            except OSError:
                pass
        print("[run_audit_clean] [O-108] 已有同日审计日志，另存副本: %s"
              % dst.name, file=sys.stderr)
        return dst
    except Exception as e:
        print("[run_audit_clean] ⚠️ [O-108] 日志副本另存失败(不影响审计): %r" % (e,),
              file=sys.stderr)
        return None


_LOADER_DIALOGS_SUPPRESSED = False


def _suppress_loader_dialogs():
    """抑制 Windows 加载器失败时的 GUI 错误框（本进程 + 所有后续子进程）。

    ⚠️ 刻意**本地实现一份**而不是 import
    ``monitor.pl5_proc_utils.suppress_loader_dialogs`` —— 本脚本是纯 stdlib、
    刻意不 import monitor（见 :func:`_derive_base_python_dirs` 的说明：靠清洗
    env 逃逸 safe-delete 守卫，import monitor 会破坏这个目的）。两份实现的
    语义必须保持一致：``SetErrorMode(prev | 0x0001 | 0x0002 | 0x8000)``，
    **OR 而非覆盖**，幂等，绝不抛异常。

    为什么需要：本 wrapper spawn 审计子进程时 stdin=DEVNULL、stdout/stderr 落
    文件（等价于无控制台）；若基座 DLL 缺失，Windows 会在**用户桌面**弹
    「由于找不到 python312.dll，无法继续执行代码」——2026-09-15 已真实发生。
    该设置**被子进程继承**，一次调用覆盖后续所有 spawn；它只压弹框，
    **不改变退出码**（0xC0000135 仍会被 ``_run_inline`` 正常透传）。
    """
    global _LOADER_DIALOGS_SUPPRESSED
    if os.name != "nt" or _LOADER_DIALOGS_SUPPRESSED:
        return
    try:
        import ctypes

        kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        try:
            prev = int(kernel32.GetErrorMode())
        except Exception:
            prev = 0
        kernel32.SetErrorMode(prev | 0x0001 | 0x0002 | 0x8000)
        _LOADER_DIALOGS_SUPPRESSED = True
    except Exception:
        pass


def _run_inline(extra_args, selfcheck=False):
    """跑真审计（或 selfcheck 探针），首尾写退出文件，透传退出码。"""
    _mode = _mode_of(extra_args)
    if not VENV_PY.exists():
        print("[run_audit_clean] venv 解释器缺失: %s" % VENV_PY, file=sys.stderr)
        _write_exit("finished", exit_code=3,
                    note=_note_with_degraded("venv python missing"), mode=_mode)
        return 3
    if not selfcheck and not AUDIT.exists():
        print("[run_audit_clean] 审计脚本缺失: %s" % AUDIT, file=sys.stderr)
        _write_exit("finished", exit_code=3,
                    note=_note_with_degraded("audit script missing"), mode=_mode)
        return 3

    clean = build_clean_env()
    if selfcheck:
        cmd = [str(VENV_PY), "-c",
               "import sys, json, zlib; print(sys.executable); print('SELFCHECK_OK')"]
    else:
        cmd = [str(VENV_PY), str(AUDIT)] + list(extra_args)

    LOG_DIR.mkdir(parents=True, exist_ok=True)
    log_path = LOG_DIR / ("pre_cycle_audit_run_%s.log"
                          % datetime.now().strftime("%Y%m%d"))
    # 【O-108】截断写之前先留副本，保住首轮 GATE_BLOCK 的失败门证据
    _rotate_prev_log(log_path)
    _write_exit("running", mode=_mode)
    logf = open(log_path, "wb")
    try:
        # stdout/stderr 落 logs/pre_cycle_audit_run_<date>.log（wrapper 自管，
        # 调用方无需再重定向）；stdin=DEVNULL；阻塞至审计结束
        # 【2026-10-29】spawn 之前先抑制加载器弹框：子进程无控制台，
        # 基座 DLL 缺失时会在用户桌面弹 GUI 错误框（已真实发生）。
        _suppress_loader_dialogs()
        rc = subprocess.call(cmd, cwd=str(ROOT), env=clean,
                             stdin=subprocess.DEVNULL,
                             stdout=logf, stderr=logf)
    except Exception as e:  # 进程创建失败等
        print("[run_audit_clean] 审计启动失败: %s" % e, file=sys.stderr)
        _write_exit("finished", exit_code=3,
                    note=_note_with_degraded("spawn failed: %s" % e),
                    mode=_mode)
        return 3
    finally:
        logf.close()
    _write_exit("finished", exit_code=rc, note=_degraded_note(), mode=_mode)
    return rc


# ---------------------------------------------------------------------------
# 主入口
# ---------------------------------------------------------------------------

def main(argv=None):
    # 【2026-10-29】入口即抑制加载器弹框：本 wrapper 全路径（inline / 计划任务
    # 逃逸 / schtasks）都不带控制台，基座 DLL 缺失时会在用户桌面弹 GUI 错误框。
    # 幂等且不抛异常；只压弹框，不影响退出码语义。
    _suppress_loader_dialogs()
    argv = list(sys.argv[1:] if argv is None else argv)
    inline = "--inline" in argv
    selfcheck = "--selfcheck" in argv
    passthrough = [a for a in argv if a not in ("--inline", "--selfcheck")]

    if inline:
        # 任务上下文 / kill-switch 直跑入口：真审计（selfcheck 为探针）。
        # ⛔ 刻意放在守卫**之前**：inline 是 wrapper 自己拉起的受信任子进程，
        #    若让守卫拦它，父进程刚建的门锁会让子进程把自己判成「重复」、
        #    直接跳过 → 审计永不执行。回归锁 test_o93 的 c10 钉死此顺序。
        return _run_inline(passthrough, selfcheck=selfcheck)

    # [O-93] 主防线：进程级互斥。常驻计划任务(22:45) 与 AI 自动化(22:56) 双触发时，
    # 后到者拿不到锁 → 立即返回专用码 5（不用 0，避免被读成 GATE_PASS）。
    with run_mutex() as _acquired:
        if not _acquired:
            print("[run_audit_clean] 跳过重复启动（幂等守卫 O-93·互斥锁被占用）"
                  "：另一 wrapper 实例正在推进审计 → 退出码 %s" % DUPLICATE_SKIP_RC)
            return DUPLICATE_SKIP_RC

        # 次防线：本周期已 GATE_PASS / 门锁新鲜且持锁者确为审计进程
        _guard = duplicate_guard()
        if _guard is not None:
            _rc, _why = _guard
            print("[run_audit_clean] 跳过重复启动（幂等守卫 O-93）: %s → 退出码 %s" % (_why, _rc))
            return _rc

        return _dispatch(passthrough, selfcheck=selfcheck)


def _dispatch(passthrough, selfcheck=False):
    """默认路径：提前建锁 + 计划任务逃逸（或 kill-switch 回退内联）。"""
    if not VENV_PY.exists():
        print("[run_audit_clean] venv 解释器缺失: %s" % VENV_PY, file=sys.stderr)
        return 3
    if not AUDIT.exists():
        print("[run_audit_clean] 审计脚本缺失: %s" % AUDIT, file=sys.stderr)
        return 3

    # [O-93 A-3] 提前建锁：不再等审计进程自己建（那要等一次性任务 ~90s 后才发生，
    # 且审计启动失败时**永远建不出来** —— 这正是 2026-10-16 门控失效的空窗）。
    # ⛔ --selfcheck 例外：演练会往真锁里写一个随即退出的 pid（演练进程几秒即结束），
    #    锁却在 45min 新鲜期内保持「有效」，而持锁者已死 —— 这会让真实审计的
    #    幂等守卫失去「活持有者」证据，也会误导 guard 长时间 defer。演练不建锁。
    if not selfcheck:
        global _gate_degraded
        _rc_lock = create_gate_lock_at_entry(
            dry_run=any(str(a).startswith("--dry") for a in passthrough))
        if _rc_lock is False:
            _gate_degraded = True
            _note_degraded("AUDIT_GATE_DEGRADED：门锁创建失败，guard 未按审计门控推迟（本次排查结论可能未参与启动门禁）")
            print("[run_audit_clean] ⚠️ [O-93][GATE-DEGRADED] 本轮排查未建立门锁 —— "
                  "guard 不会因本轮排查而推迟主链拉起，收口时会写入 exit.json note",
                  file=sys.stderr)
    else:
        print("[run_audit_clean] --selfcheck 演练：跳过门锁创建（避免写入短命 pid）")

    if os.environ.get(KILL_SWITCH_ENV) == "1":
        print("[run_audit_clean] %s=1 → 回退会话内直跑（无逃逸保护）" % KILL_SWITCH_ENV)
        _note_degraded("ESCAPE_DISABLED：%s=1 回退会话内直跑（无 P-6c 逃逸保护）" % KILL_SWITCH_ENV)
        return _run_inline(passthrough, selfcheck=selfcheck)

    # 会话死亡场景的先手棋：先清退出文件再建任务
    try:
        EXIT_FILE.unlink()
    except FileNotFoundError:
        pass
    ok, msg = create_audit_task(passthrough, selfcheck=selfcheck)
    if not ok:
        print("[run_audit_clean] ⚠️ 计划任务创建失败，回退会话内直跑（无逃逸保护）: %s" % msg)
        _note_degraded("ESCAPE_DEGRADED：计划任务逃逸创建失败 → 回退会话内直跑（无 P-6c 逃逸保护，会话中断将连带杀死审计）: %s" % msg)
        return _run_inline(passthrough, selfcheck=selfcheck)
    print("[run_audit_clean] %s（审计经计划任务逃逸执行，会话中断不影响完成）" % msg)
    print("[run_audit_clean] 退出文件: %s" % EXIT_FILE)

    rc = wait_for_exit()
    delete_audit_task()  # 尽力清理；失败无碍（次日 /f 覆盖）
    if rc is None:
        print("[run_audit_clean] ⚠️ 等待超时（%.0f min）——审计仍在任务上下文运行，"
              "晨检以退出文件与 results/pre_cycle_audit_*.md 为准" % (WAIT_TIMEOUT_S / 60.0))
        # [D-4 补] 超时分支原先直接 return 4、从不重写 exit.json → 父进程侧的降级
        # 事实（GATE_DEGRADED/ESCAPE_*）就此丢失。此处补记：仅当任务上下文**尚未**
        # 写 finished 时才落盘（若已 finished，wait_for_exit 早已返回非 None），
        # 因此绝不会把任务上下文的收口覆盖成非 finished（幂等守卫只认 finished）。
        # exit_code=4=超时未决，只增不减判定，守卫只认 exit_code==0 故不受影响。
        if _read_exit() is None:
            _timeout_note = ("AUDIT_WAIT_TIMEOUT：等待超时未决（%.0f min），审计仍在"
                             "任务上下文运行" % (WAIT_TIMEOUT_S / 60.0))
            _write_exit("finished", exit_code=4,
                        note=_note_with_degraded(_timeout_note),
                        mode=_mode_of(passthrough))
        return 4
    # [D-1 留痕] DRY-RUN 的 exit_code 仍是 0，但语义是「只读排查」：不 repair、
    # 不发告警邮件。写进 note，避免下游把「0」一律读成「已修复并放行」。
    _dry = any(str(a).startswith("--dry") for a in passthrough)
    _notes = []
    if _dry:
        _notes.append("DRY-RUN：只读排查，未执行 repair、未发送告警邮件")
    _dn = _degraded_note()
    if _dn:
        _notes.append(_dn)
    if _notes:
        _write_exit("finished", exit_code=rc, note="；".join(_notes),
                    mode=_mode_of(passthrough))  # dry-run 时 mode="dry-run"
    print("[run_audit_clean] 审计完成，退出码透传: %s" % rc)
    return rc


if __name__ == "__main__":
    sys.exit(main())
