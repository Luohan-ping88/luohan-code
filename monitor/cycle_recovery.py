"""日循环自愈闭环：启动失败时**必须**做完「诊断 → 修复 → 重启 → 结论」四步。

## 为什么需要（客户硬约束）

历史缺陷：pipeline 起不来时，guard 只打印一行日志（或只发一条告警）就 return，
下一个 tick 再判一次、再打印一次。结果是「记录齐全、修复为零」——日循环停摆
一整天，直到人工发现。客户要求：**任何无法启动的情形都不允许只记录**，必须
要么自动修好并拉起，要么给出带责任人的终态升级。

## 闭环的定义（本模块强制）

每次调用都以下列**终态之一**结束，并写入 ``logs/cycle_recovery.jsonl``：

* ``RESTARTED``  —— 修复动作生效且进程已被拉起并判活；
* ``SKIPPED``    —— 今日周期已成功/已在运行（无需动作，附证据）；
* ``ESCALATED``  —— 所有修复手段用尽仍起不来（附阻塞原因与人工处置命令）。

不存在「无终态返回」：函数结尾的兜底保证这一点。

## 修复手段（全部可审计、可回滚）

1. 陈旧启动锁：``logs/cycle_launch.lock`` 超过 ``STALE_LOCK_SEC`` 且无持有者 → 删除；
2. 损坏状态文件：``logs/workflow_state.json`` 等 JSON 无法解析 → 隔离为
   ``.corrupt-<ts>``（保留证据），由下次启动重建；
3. 陈旧临时文件：``tmp/`` 下超过 1 天的 ``*.tmp`` → 删除；
4. 重启配额耗尽：**每启动轮只允许一次** override（记入 ``restart_cap.json``
   的 ``overrides``），避免把防 OOM 死循环保护彻底废掉；
5. 解释器损坏 / 磁盘不足：不可自动修复 → 直接 ESCALATED（附修复命令）。

只写 ``logs/``，不碰 ``data/``、``models/``。
"""

from __future__ import annotations

import json
import os
import shutil
import time
from pathlib import Path
from typing import Callable

ROOT = Path(__file__).resolve().parents[1]
LOGS = ROOT / "logs"
LEDGER = LOGS / "cycle_recovery.jsonl"

STALE_LOCK_SEC = 900        # 15 分钟未释放的启动锁视为陈旧
STALE_TMP_SEC = 86400       # tmp 下超过 1 天的临时文件可清
MIN_FREE_DISK_MB = 300.0
MAX_ATTEMPTS = 3
BACKOFF_SEC = (0, 15, 45)
DEFAULT_CAP_MAX = 6

_STATE_FILES = ("workflow_state.json", "report_info.json", "prediction_verification.json")


# ──────────────────────────────────────────────────────────────
#  台账
# ──────────────────────────────────────────────────────────────


def record(root: Path | None = None, **entry) -> dict:
    """追加一条闭环记录（JSONL）。写失败不抛异常（自愈层不能因记账失败而停摆）。"""
    base = Path(root) if root else ROOT
    p = base / "logs" / "cycle_recovery.jsonl"
    payload = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), **entry}
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, "a", encoding="utf-8") as f:
            f.write(json.dumps(payload, ensure_ascii=False) + "\n")
    except Exception:  # 边界统一捕获：记账失败不得影响修复动作
        pass
    return payload


def record_escalation(root: Path | None, code: str, detail: str = "") -> dict:
    """把「只记录/只告警」的历史分支升级成终态记录（ESCALATED）。"""
    return record(root, status="ESCALATED", code=code, detail=detail)


# ──────────────────────────────────────────────────────────────
#  诊断
# ──────────────────────────────────────────────────────────────


def _read_json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def diagnose(root: Path | None = None, now: float | None = None) -> list[dict]:
    """返回问题清单；每条含 code / detail / fixable。纯读，不改任何文件。"""
    base = Path(root) if root else ROOT
    logs = base / "logs"
    now = time.time() if now is None else float(now)
    out: list[dict] = []

    lock = logs / "cycle_launch.lock"
    try:
        if lock.exists():
            age = now - lock.stat().st_mtime
            if age > STALE_LOCK_SEC:
                out.append(
                    {
                        "code": "stale_launch_lock",
                        "detail": f"{lock.name} 已 {age / 60:.0f} 分钟未更新",
                        "fixable": True,
                        "path": str(lock),
                    }
                )
    except OSError as exc:
        out.append({"code": "lock_stat_error", "detail": repr(exc), "fixable": False})

    for name in _STATE_FILES:
        f = logs / name
        if f.exists() and _read_json(f) is None:
            out.append(
                {
                    "code": "corrupt_state",
                    "detail": f"{name} 无法解析",
                    "fixable": True,
                    "path": str(f),
                }
            )

    tmp = base / "tmp"
    try:
        if tmp.is_dir():
            stale = [
                p
                for p in tmp.glob("*.tmp")
                if now - p.stat().st_mtime > STALE_TMP_SEC
            ]
            if stale:
                out.append(
                    {
                        "code": "stale_tmp",
                        "detail": f"tmp/ 下 {len(stale)} 个超过 1 天的临时文件",
                        "fixable": True,
                        "paths": [str(p) for p in stale[:20]],
                    }
                )
    except OSError as exc:
        out.append({"code": "tmp_scan_error", "detail": repr(exc), "fixable": False})

    try:
        free_mb = shutil.disk_usage(str(base)).free / 1048576.0
        if free_mb < MIN_FREE_DISK_MB:
            out.append(
                {
                    "code": "disk_low",
                    "detail": f"可用磁盘 {free_mb:.0f}MB < {MIN_FREE_DISK_MB:.0f}MB",
                    "fixable": False,
                }
            )
    except OSError as exc:
        out.append({"code": "disk_stat_error", "detail": repr(exc), "fixable": False})

    return out


# ──────────────────────────────────────────────────────────────
#  修复
# ──────────────────────────────────────────────────────────────


def repair(findings: list[dict], root: Path | None = None, now: float | None = None) -> list[dict]:
    """按诊断结果执行可自动修复项；返回已执行动作（含失败留痕）。"""
    base = Path(root) if root else ROOT
    now = time.time() if now is None else float(now)
    actions: list[dict] = []
    for f in findings:
        code = f.get("code")
        if not f.get("fixable"):
            continue
        try:
            if code == "stale_launch_lock":
                # 再判一次新鲜度：诊断到修复之间可能已有进程重新加锁
                lock = Path(f["path"])
                if lock.exists() and now - lock.stat().st_mtime > STALE_LOCK_SEC:
                    lock.unlink()
                    actions.append({"action": "remove_stale_lock", "path": str(lock)})
            elif code == "corrupt_state":
                src = Path(f["path"])
                if src.exists():
                    dst = src.with_suffix(src.suffix + f".corrupt-{int(now)}")
                    src.replace(dst)
                    actions.append(
                        {"action": "quarantine_corrupt_state", "path": str(src), "moved_to": str(dst)}
                    )
            elif code == "stale_tmp":
                removed = 0
                for p in f.get("paths") or []:
                    try:
                        Path(p).unlink()
                        removed += 1
                    except OSError:
                        continue
                actions.append({"action": "clean_stale_tmp", "removed": removed})
        except OSError as exc:
            actions.append({"action": f"{code}_failed", "detail": repr(exc)})
    if actions:
        record(base, status="REPAIRED", code="repair", detail=actions)
    return actions


# ──────────────────────────────────────────────────────────────
#  重启配额 override（每启动轮仅一次）
# ──────────────────────────────────────────────────────────────


def _cap_path(root: Path | None) -> Path:
    env = os.environ.get("PL5_RESTART_CAP_PATH")
    if env:
        return Path(env)
    return (Path(root) if root else ROOT) / "logs" / "restart_cap.json"


def reset_restart_cap_once(
    root: Path | None = None, reason: str = "cap exhausted", cap_max: int = DEFAULT_CAP_MAX
) -> dict:
    """配额耗尽时放行一次重启，并在配额文件里留 override 审计；同轮不可重复。

    只放宽一次是为了保留「防 OOM 死循环」的底线：真正的死循环会在 override 后
    仍起不来，从而走到 ESCALATED，而不是无限重启。
    """
    path = _cap_path(root)
    st = _read_json(path)
    if not isinstance(st, dict):
        st = {}
    key = str(st.get("restart_day") or st.get("window_key") or st.get("key") or "")
    used = int(st.get("restart_count") or 0)
    overrides = [o for o in (st.get("overrides") or []) if isinstance(o, dict)]
    same_key = [o for o in overrides if str(o.get("window_key")) == key]
    if used < int(cap_max):
        return {"reset": False, "reason": "not_exhausted", "used": used}
    if same_key:
        return {"reset": False, "reason": "override_already_used", "used": used}
    overrides.append(
        {"window_key": key, "at": time.strftime("%Y-%m-%dT%H:%M:%S"), "reason": reason}
    )
    st["restart_count"] = 0
    st["overrides"] = overrides[-5:]
    st["override_note"] = "override 每启动轮仅一次；再次耗尽需人工介入"
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(json.dumps(st, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(path)
    except OSError as exc:
        record(root, status="ESCALATED", code="cap_override_write_failed", detail=repr(exc))
        return {"reset": False, "reason": f"write_failed:{exc!r}"}
    record(root, status="REPAIRED", code="cap_override", detail={"window_key": key, "reason": reason})
    return {"reset": True, "used_before": used, "window_key": key}


# ──────────────────────────────────────────────────────────────
#  闭环主入口
# ──────────────────────────────────────────────────────────────


def run(
    launch: Callable[[], object],
    is_alive: Callable[[], bool],
    root: Path | None = None,
    attempts: int = MAX_ATTEMPTS,
    grace_sec: float = 20.0,
    poll_sec: float = 1.0,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.time,
    allow_cap_override: bool = False,
    cap_max: int = DEFAULT_CAP_MAX,
) -> dict:
    """诊断→修复→重启→判活；**保证返回终态**（RESTARTED / SKIPPED / ESCALATED）。"""
    base = Path(root) if root else ROOT
    if is_alive():
        rec = record(base, status="SKIPPED", code="already_running")
        return {**rec, "attempts": 0, "actions": []}

    all_actions: list[dict] = []
    attempts = max(1, int(attempts))
    for i in range(attempts):
        wait = BACKOFF_SEC[min(i, len(BACKOFF_SEC) - 1)]
        if wait:
            sleep(wait)
        findings = diagnose(base)
        actions = repair(findings, base)
        all_actions.extend(actions)

        blocking = [f for f in findings if not f.get("fixable")]
        if blocking:
            rec = record(
                base,
                status="ESCALATED",
                code="unfixable_blocker",
                detail=[f["code"] for f in blocking],
                hint="interpreter_broken→重建 venv；disk_low→清理磁盘后重跑",
                attempts=i + 1,
            )
            return {**rec, "attempts": i + 1, "actions": all_actions}

        if allow_cap_override:
            ov = reset_restart_cap_once(base, reason="run(): 启动受阻且配额耗尽", cap_max=cap_max)
            all_actions.append({"action": "cap_override", **ov})

        try:
            launch()
        except Exception as exc:  # 启动异常必须留痕并继续尝试，不能静默
            all_actions.append({"action": "launch_failed", "detail": repr(exc)})
            record(base, status="RETRY", code="launch_exception", detail=repr(exc), attempt=i + 1)
            continue

        deadline = clock() + float(grace_sec)
        alive = False
        while clock() < deadline:
            if is_alive():
                alive = True
                break
            sleep(poll_sec)
        if alive:
            rec = record(
                base, status="RESTARTED", code="alive_after_launch",
                attempt=i + 1, actions=all_actions,
            )
            return {**rec, "attempts": i + 1, "actions": all_actions}
        record(base, status="RETRY", code="not_alive_after_grace", attempt=i + 1)

    rec = record(
        base,
        status="ESCALATED",
        code="attempts_exhausted",
        attempts=attempts,
        actions=all_actions,
        hint="检查 logs/daily_cycle_run_PROD_*.log 与 logs/cycle_recovery.jsonl",
    )
    return {**rec, "attempts": attempts, "actions": all_actions}


__all__ = [
    "BACKOFF_SEC",
    "MAX_ATTEMPTS",
    "diagnose",
    "record",
    "record_escalation",
    "repair",
    "reset_restart_cap_once",
    "run",
]
