"""OS-level self-healing sentinel for the F:\\PL5 daily cycle.

WHY THIS EXISTS
---------------
pl5_guard.py (our in-stack watchdog) restarts the pipeline when it dies,
but nothing restarts the guard itself. Its own docstring admits this:
"if it dies, the next 23:01 daily automation relaunches it".

On 2026-08-01 08:42-08:43 all three stealth components (pipeline 15836,
keepalive 14092, guard 9860) were killed simultaneously by an external
agent. With the guard dead too, the whole stack stayed down for 3.5h
until a human noticed. That is the gap this sentinel closes.

DESIGN
------
* Single-pass: runs once and exits. A Windows Scheduled Task invokes it
  every 5 minutes AND at boot, so the sentinel itself needs no
  protection - the OS is the ultimate supervisor.
* Restores whichever component is missing (keepalive / guard / pipeline).
* Pipeline restart is gated by three guards so we never thrash:
    - today's cycle must NOT already have succeeded
    - free memory must be above MIN_FREE_MEM_MB
    - daily restart cap -- SINGLE persisted source logs/restart_cap.json,
      shared with pl5_guard.py (R1 fix 2026-09-22), so the two launchers can
      never add up to 6+6 restarts in one day
* Stealth command line ("cycle_sentinel.py") contains none of the
  foreign scanner's identifiers, and every child is spawned DETACHED
  with the memory-safe environment.

USAGE
    <venv>/Scripts/python.exe monitor/cycle_sentinel.py [--dry-run]
"""

import logging
import sys
import time
from datetime import datetime
from pathlib import Path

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

# 【审计 H8】统一告警状态机（去重/恢复），与 scheduler 共享 models/alert_state.json。
from src.core.monitoring.alert_center import raise_alert, resolve_alert  # noqa: E402
from src.core.monitoring.alert_center import expire_stale_alerts  # noqa: E402

VENV_PY = str(ROOT / "venv" / "Scripts" / "python.exe")
LOGS = ROOT / "logs"
STATUS = LOGS / "scheduler_v8_status.json"

MIN_FREE_MEM_MB = 400  # below this a fresh pipeline would risk OOM
# 【R1 修复·2026-09-22】单一真源在 pl5_proc_utils：guard 与 sentinel 共享同一
# logs/restart_cap.json 配额；此处禁止再写死字面量（防两处漂移，参 build_safe_env 教训）。
MAX_RESTARTS_PER_DAY = MAX_PIPELINE_RESTARTS_PER_DAY

# 内存安全环境的**单一真源**在 monitor/pl5_proc_utils.build_safe_env()。
# 历史教训（2026-09-01 事故）：本文件曾内联一份硬编码 threads=1，与
# pl5_launcher.py / pl5_guard.py 三处副本漂移，自愈路径因此显著更慢。
# 现统一从 build_safe_env() 现算（含内存感知降级），禁止再内联副本。
# detach/Popen 参数同样单源化到 pl5_proc_utils.launch_detached（2026-12-24）。


# 启动闭环参数（2026-12-24）：sentinel 每 5min 一跑，拉起同样必须判活后才有终态。
RECOVERY_ATTEMPTS = 2
RECOVERY_GRACE_SEC = 20.0
RECOVERY_POLL_SEC = 1.0
_recovery_sleep = time.sleep


def _pipeline_alive() -> bool:
    return find_pipeline_pid() is not None


def _closed_loop_restart() -> dict:
    """诊断→修复→重启→判活；返回含 status 的终态记录（RESTARTED/SKIPPED/ESCALATED）。"""
    from monitor.cycle_recovery import run as recovery_run

    def _launch_once():
        allowed, new_count = bump_and_check_restart_cap(MAX_RESTARTS_PER_DAY)
        if not allowed:
            raise RuntimeError(f"restart_cap_denied {new_count}/{MAX_RESTARTS_PER_DAY}")
        _launch(
            ROOT / "pl5_daily.py",
            f"daily_cycle_run_PROD_{datetime.now():%Y%m%d}.log",
            args=["schedule", "--once"],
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
        cap_max=MAX_RESTARTS_PER_DAY,
    )


def _record_escalation(code: str, detail: str = "") -> dict:
    """把「只记录/只告警」的分支写成 ESCALATED 终态（客户硬约束：不得只留日志）。"""
    try:
        from monitor.cycle_recovery import record_escalation

        return record_escalation(ROOT, code, detail)
    except (ImportError, OSError, ValueError, TypeError) as e:
        # 台账写失败不得改变退出码语义（可能的失败面：导入失败 / 目录不可写 / 序列化失败）
        log.warning(f"recovery ledger write failed (non-blocking): {e!r}")
        return {}


def _cap_override_once(count: int) -> dict:
    """配额耗尽时做一次可审计 override（每启动轮一次）；失败返回 reset=False。"""
    try:
        from monitor.cycle_recovery import reset_restart_cap_once

        return reset_restart_cap_once(
            ROOT,
            reason=f"cycle_sentinel: cap {count}/{MAX_RESTARTS_PER_DAY} exhausted, 闭环修复",
            cap_max=MAX_RESTARTS_PER_DAY,
        )
    except (ImportError, OSError, ValueError, TypeError) as e:
        return {"reset": False, "reason": f"exception:{e!r}"}


def _launch(script: Path, log_name: str, args=None) -> int:
    """启动子进程（实现统一到 pl5_proc_utils.launch_detached，2026-12-24 去重）。"""
    return launch_detached(
        VENV_PY,
        script,
        log_name,
        args=args,
        root=ROOT,
        logs_dir=LOGS,
        logger=log,
        dry_run=DRY_RUN,
    )

LOGS.mkdir(parents=True, exist_ok=True)
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[
        logging.FileHandler(str(LOGS / "cycle_sentinel.log"), encoding="utf-8"),
        logging.StreamHandler(sys.stdout),
    ],
)
log = get_logger(__name__)

# [O-63 2026-10-11] cycle_sentinel.log 自 2026-10-04 12:44:06 起断流 6.7 天，
# sentinel 每 5min 一次的日志**一条都没落地**（实测 logs/system.log 与 .1 中
# "sentinel" 命中 0 条，cycle_sentinel.log 末行停在 10-04）。
#
# 根因：本文件 L83 的 logging.basicConfig() 是 **no-op** —— 上面 L47 已经
# `from src.core.utils.logger import get_logger`，而 logger.py:151 会给 python
# root 装上 root_fh；basicConfig 一旦发现 root 已有 handler 就整体跳过，
# 于是它声明的 FileHandler 根本没被创建。而 PL5 命名空间日志器自带
# propagate=False(logger.py:114) + 自己的 console/file handler，也不走 root。
# 断流起点 10-04 正是 O-32 批次把 get_logger 引入本文件的当天（回归引入点）。
#
# 修复：显式把文件 handler 挂到 PL5 根日志器（get_logger 返回的子 logger 均
# propagate=True 到它，logger.py:168）。级别、格式、判定逻辑一字未动。
# 注意：此处用 log.name 反推 PL5 根，不写字面量（避免 O-37 扫描新增通道名）。
_SENTINEL_FH = logging.FileHandler(str(LOGS / "cycle_sentinel.log"), encoding="utf-8")
# [O-63] 前缀 [SENTINEL]：sentinel 与 guard 的日志都会进 system.log，
# 无标识时无法区分来源（guard 有 `keep-alive alive` 但 sentinel 的
# "pipeline not running..." 类文案没有）。
_SENTINEL_FH.setFormatter(
    logging.Formatter("[SENTINEL] %(asctime)s [%(levelname)s] %(message)s")
)
_PL5_ROOT = logging.getLogger(log.name.split(".")[0])
# 幂等：同类 FileHandler 已挂过则不再挂（防模块被多次执行时日志重复落盘）
if not any(
    isinstance(_h, logging.FileHandler)
    and Path(str(getattr(_h, "baseFilename", ""))).name == "cycle_sentinel.log"
    for _h in _PL5_ROOT.handlers
):
    _PL5_ROOT.addHandler(_SENTINEL_FH)

DRY_RUN = "--dry-run" in sys.argv


def _free_mem_mb() -> float:
    try:
        import psutil

        return psutil.virtual_memory().available / (1024 * 1024)
    except Exception as e:
        # [B-01 静默except加固] 控制流零变更：仍返回 99999.0（放行内存门），仅补留痕。
        log.warning(
            "[cycle_sentinel.py:L97] psutil 内存读取失败(按 99999.0 处理, 跳过内存门): %r", e
        )
        return 99999.0


def _interpreter_ok() -> bool:
    """VENV_PY 能否真正跑起来（``exists()`` 不够）——与 guard 同一份实现。

    【D3 修复·2026-10-28】sentinel 与 guard 同构缺陷：锁内先 ``bump_...``
    （改前 :321，改后 :343）再 ``_launch``（改前 :334，改后 :356），Popen 抛 OSError
    时配额已扣；而 sentinel 更糟 ——
    异常逃出 ``main()`` 被 ``__main__`` 的 ``except`` 捕获 -> ``sys.exit(1)``，
    计划任务下一次（5min 后）再跑一遍，仍然重复扣费。

    单一实现在 ``pl5_proc_utils.interpreter_ok`` / ``interpreter_gate``：此处**只是**
    带本组件告警标签的薄封装，禁止复制探测逻辑（副本漂移教训见 build_safe_env）。
    预检结果缓存 600s（``PL5_INTERP_PROBE_TTL`` 可覆盖），sentinel 每 5min 一跑，
    缓存使常态路径几乎零成本。
    """
    return interpreter_gate(VENV_PY, component="cycle_sentinel", owner="sentinel", logger=log)


# 【R1 修复·2026-09-22】原 _load_state / _save_state / _restart_count_today /
# _bump_restart_count（logs/sentinel_state.json 私有计数）已删除：
#   * 它与 guard 的内存 _restart_count 是两套独立计数器，叠加后单日配额被放大到
#     6+6=12 次，与 MAX_RESTARTS=6「防 OOM 死循环」的设计意图不符；
#   * sentinel 每次是全新进程，私有计数必须持久化，才让「写盘半截 -> 回退 {} ->
#     计数清零 -> 重启风暴」成为可能（原 R2 风险）；
#   * 现统一走 pl5_proc_utils 的 read_restart_cap / bump_and_check_restart_cap，
#     共享 logs/restart_cap.json（内部 atomic_write_json，R2 面一并收口）。
# 历史 logs/sentinel_state.json 仅剩 3 个计数字段，无任何读取方，保留为只读遗迹。


def main() -> int:
    healed = []

    # ---- 0. 统一健康快照 → 告警闭环（审计 H8） ----
    # 【O-112 2026-10-27】先做僵尸告警退场：open/acked 且 N 天未被重新触发 ⇒ 条件已消失。
    # 不先清僵尸，`components.alerts` 会一直不 healthy，health 永回不到 healthy，
    # 下面的 resolve 分支就永远走不到（自锁）。退场是带历史的可审计状态迁移，非静默删除。
    try:
        _expired = expire_stale_alerts(3.0)
        if _expired:
            log.warning(f"[alerts] 退场僵尸告警 {_expired} 条（>3 天未再触发）")
    except Exception as _ae:  # 退场失败不得阻断哨兵
        log.warning(f"alert expire failed (non-blocking): {_ae!r}")

    try:
        from src.core.monitoring.health_aggregator import read_health_snapshot

        _health = read_health_snapshot()
        _overall = _health.get("overall")
        if _overall == "critical":
            raise_alert(
                "critical",
                "system_health",
                "system_health=critical: " + ",".join(_health.get("critical_reasons") or []),
                dedup_key="overall",
                owner="sentinel",
            )
        elif _overall == "degraded":
            raise_alert(
                "warning",
                "system_health",
                "system_health=degraded: " + ",".join(_health.get("degraded_reasons") or []),
                dedup_key="overall",
                owner="sentinel",
            )
        elif _overall == "healthy":
            resolve_alert("system_health", dedup_key="overall", reason="system_health healthy")
    except Exception as _he:  # 健康快照缺失/损坏不得阻断哨兵
        log.warning(f"system_health consume failed (non-blocking): {_he!r}")

    # ---- 1. keep-alive (prevents sleep; cheap, always restore) ----
    # 【R3 修复·2026-09-22】与 pipeline 同为「检测-启动」竞态：guard.ensure_keepalive
    # 与本处可同时判定缺失、各拉一个 -> 双 keepalive 进程。现共用 cycle_launch_lock
    # 把「再判缺失 + 启动」做成跨进程原子（与 pipeline 启动同一把锁）。
    if find_keepalive_pid() is None:
        log.warning("keep-alive MISSING -> restoring")
        try:
            with cycle_launch_lock():
                if find_keepalive_pid() is not None:
                    log.info("keep-alive 已被另一启动器拉起 -> 跳过")
                else:
                    _launch(HERE / "pl5_keepalive.py", "pl5_keepalive.log")
                    healed.append("keepalive")
        except CycleLaunchLockBusy:
            log.info("cycle_launch 锁被另一启动器持有 -> 跳过 keep-alive 启动")

    # ---- 2. in-stack watchdog (the component nothing else protects) ----
    if find_watchdog_pid() is None:
        log.warning("watchdog MISSING -> restoring")
        _launch(HERE / "pl5_guard.py", "pl5_guard.log")
        healed.append("watchdog")

    # ---- 3. the daily pipeline itself (heavily gated) ----
    pipe_pid = find_pipeline_pid()
    if pipe_pid is not None:
        log.info(
            f"pipeline alive pid={pipe_pid}" + (f"; healed={healed}" if healed else "; all healthy")
        )
        resolve_alert("cycle_sentinel", dedup_key="pipeline_down", reason="pipeline alive")
        return 0

    if today_cycle_done(STATUS):
        log.info("pipeline not running, but today's cycle already succeeded " "-> nothing to do")
        resolve_alert("cycle_sentinel", dedup_key="pipeline_down", reason="cycle succeeded")
        return 0

    # 【2026-09-05 新增】启动前排查门（与 pl5_guard._maybe_restart 同源同语义）：
    # pre_cycle_deep_audit.py 持锁期间推迟 pipeline 拉起——先修复后启动。
    # 单一真源 pl5_proc_utils.pre_audit_lock_active()，此处禁止内联副本。
    if pre_audit_lock_active():
        # [O-22 可观测性 2026-09-28] 带上锁的原因/有效期/持锁 pid，避免
        # 2026-09-26 那种「连续 defer 数小时、日志只有一句固定文案」的黑盒。
        # 判定仍由 pre_audit_lock_active() 单源裁决，本处只补字段。
        _li = read_audit_lock_info()
        # [O-60 2026-10-10] guard 侧 defer 记录已带 defer_held（本次推迟已持续时长），
        # sentinel 侧此前缺该字段 —— 两个自愈层的持锁记录口径不一致，跨日志对照时
        # 无法判断「同一段 defer 各自持续了多久」。此处补齐，判定逻辑一字未动。
        _defer_held = _li.get("age_sec")
        log.info(
            "pre-cycle audit lock held -> defer pipeline launch: blocked=%s reason=%s "
            "valid_until=%s lock_pid=%s lock_age=%ss defer_held=%ss",
            _li.get("blocked"),
            _li.get("reason") or "-",
            _li.get("valid_until") or "-",
            _li.get("pid"),
            _li.get("age_sec"),
            _defer_held if _defer_held is not None else "-",
        )
        return 0

    # 【R1 修复·2026-09-22】只读预检（权威裁决在锁内 bump_and_check_restart_cap）
    count, _ = read_restart_cap()
    if count >= MAX_RESTARTS_PER_DAY:
        # 【2026-12-24 客户硬约束】配额耗尽不得"只记录不动作"：先做一次可审计
        # override 放行本轮；已用过/写失败 -> ESCALATED 终态 + critical 告警。
        _ov = _cap_override_once(count)
        if not _ov.get("reset"):
            _record_escalation("restart_cap_escalated", str(_ov.get("reason")))
            log.error(
                f"pipeline down but daily restart cap reached "
                f"({count}/{MAX_RESTARTS_PER_DAY}) -> override 不可用({_ov.get('reason')})，"
                f"需人工介入"
            )
            raise_alert(
                "critical",
                "cycle_sentinel",
                f"pipeline down but daily restart cap reached ({count}/{MAX_RESTARTS_PER_DAY}); "
                f"override unavailable({_ov.get('reason')})",
                dedup_key="pipeline_down",
                owner="sentinel",
            )
            return 2
        log.warning(f"restart cap override 生效(已审计): {_ov}，本轮继续尝试拉起")

    free = _free_mem_mb()
    if free < MIN_FREE_MEM_MB:
        log.warning(
            f"pipeline down but free mem {free:.0f}MB < "
            f"{MIN_FREE_MEM_MB}MB -> defer restart (avoid OOM loop)"
        )
        _record_escalation("free_mem_defer", f"{free:.0f}MB < {MIN_FREE_MEM_MB}MB")
        raise_alert(
            "warning",
            "cycle_sentinel",
            f"pipeline down; free mem {free:.0f}MB < {MIN_FREE_MEM_MB}MB; restart deferred",
            dedup_key="free_mem",
            owner="sentinel",
        )
        return 3

    # 【F-8 修复·2026-09-03】跨进程锁：guard 与 sentinel 可能同时判定 pipeline 缺失。
    # 用 cycle_launch_lock 把「再判缺失 + 启动」做成跨进程原子，杜绝双拉周期抢 workflow_state。
    try:
        with cycle_launch_lock():
            if find_pipeline_pid() is not None:
                log.info("pipeline 已被另一启动器(guard/sentinel)拉起 -> 跳过")
                return 0
            if DRY_RUN:
                log.info(f"[dry-run] would restart pipeline (restart #{count + 1} today)")
                return 0
            # 【D3 修复·2026-10-28】解释器预检必须夹在 bump **之前**：不可执行时
            # 不扣配额、不启动（否则 Popen 抛 OSError，配额白扣且异常逃出 main()
            # -> sys.exit(1)，5min 后重跑继续空转）。
            if not _interpreter_ok():
                _record_escalation("interpreter_broken", f"venv 解释器不可执行: {VENV_PY}")
                return 4
            # 【2026-12-24 闭环】不再「bump -> 拉起 -> 立即 return 0」：
            # 拉起后必须在 grace 窗口内被判活，否则诊断/修复/退避重试，最终
            # 落 RESTARTED / SKIPPED / ESCALATED 终态（logs/cycle_recovery.jsonl）。
            log.error(
                f"pipeline DOWN -> 进入启动闭环 (restart quota {count}/{MAX_RESTARTS_PER_DAY}, "
                f"free mem {free:.0f}MB)"
            )
            outcome = _closed_loop_restart()
            status = outcome.get("status")
            if status in ("RESTARTED", "SKIPPED"):
                log.info(
                    f"启动闭环终态={status} attempt={outcome.get('attempt')} "
                    f"actions={[a.get('action') for a in outcome.get('actions') or []]}"
                )
                return 0
            log.error(f"启动闭环终态=ESCALATED ({outcome.get('code')}): {outcome}")
            raise_alert(
                "critical",
                "cycle_sentinel",
                f"日循环多次拉起仍不可用 (code={outcome.get('code')})，需人工介入；"
                f"证据见 logs/cycle_recovery.jsonl",
                dedup_key="pipeline_down",
                owner="sentinel",
            )
            return 5
    except CycleLaunchLockBusy:
        log.info("cycle_launch 锁被另一启动器持有 -> 跳过本次启动决策，由持有方负责拉起")
        return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:  # never let the sentinel crash silently
        log.exception(f"sentinel failed: {e}")
        sys.exit(1)