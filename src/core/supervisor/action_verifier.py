"""动作验证与学习回灌（闭环监督·阶段 3）。

在每周期仲裁前，验证「上一周期真实执行」是否生效，并把结论回灌为：
  - 逐动作统计（verified / failed / ineffective / pending）；
  - 熔断状态（连续验证未通过达阈值即打开，打开期间禁止该动作自动执行）；
  - 下一周期 guard（仲裁器与执行器共同消费）。

验证口径（只读现有状态文件，不新增生产管线）：
  - validate_signal     → models/signal_gate_state.json 是否在执行后刷新且含 verdict；
                          连续无 edge 达阈值记为 ineffective（重复验证无新增信息）；
  - collect_more_data   → models/data_version.json 的 latest_period 是否越过指令周期；
                          超过 pending_max_cycles 仍未前进 → ineffective；
  - incremental_retrain → models/model_version_log.json 是否出现指令后的 save；
                          超过 pending_max_cycles 仍无新模型 → ineffective（指令未被消费）。

纪律：
  - 纯读 + 返回纯数据；写盘由调用方（run_auto_action.py）统一完成；
  - 任何异常不得向上抛，验证失败降级为 pending 并留痕；
  - 熔断打开不是永久阻断：经过 reset_after_cycles 自动复位并重新计数，
    也可由入口脚本 ``--reset-breaker`` 手动复位。
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

_TZ = timezone(timedelta(hours=8))

VERIFY_STATUSES = ("verified", "failed", "ineffective", "pending", "not_applicable")
DEFAULT_PENDING_MAX_CYCLES = 2
DEFAULT_FAILURE_THRESHOLD = 3
DEFAULT_RESET_AFTER_CYCLES = 3
DEFAULT_NO_EDGE_THRESHOLD = 3


def _now() -> str:
    return datetime.now(_TZ).isoformat()


def _read_json(path: Path) -> Any:
    try:
        if path.is_file():
            return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}
    return {}


def _as_int(value: Any) -> int | None:
    try:
        return int(str(value))
    except (TypeError, ValueError):
        return None


def _parse_ts(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except Exception:
        return None


def _ts_ge(later: datetime | None, base: datetime | None) -> bool | None:
    """later >= base；任一不可解析 → None（不做判断）。混合时区按本地墙钟比较。"""
    if later is None or base is None:
        return None
    try:
        if (later.tzinfo is None) != (base.tzinfo is None):
            later = later.replace(tzinfo=None)
            base = base.replace(tzinfo=None)
        return later >= base
    except Exception:
        return None


def cycle_gap(current: Any, base: Any) -> int | None:
    """周期差。

    支持 7 位「年份+期号」格式（如 2026311）的跨年：
      2026311 -> 2026312 = 1；2026366 -> 2027001 = 1。
    任一端无法解析为整数期号时，退而解析 ISO 时间戳并按整日差近似为周期数
    （日循环 ≈ 1 天/周期），避免畸形值令 guard 永不复位；两端仍不可解析
    （缺失/非数字/回退）→ None。
    """
    ci = _as_int(current)
    bi = _as_int(base)
    if ci is None or bi is None:
        ct = _parse_ts(current)
        bt = _parse_ts(base)
        if ct is None or bt is None:
            return None
        # 混合时区按本地墙钟比较（与 _ts_ge 口径一致）
        if (ct.tzinfo is None) != (bt.tzinfo is None):
            ct = ct.replace(tzinfo=None)
            bt = bt.replace(tzinfo=None)
        days = (ct.date() - bt.date()).days
        return days if days >= 0 else None
    if ci < bi:
        return None
    if ci == bi:
        return 0
    if ci >= 1_000_000 and bi >= 1_000_000:
        cy, c_issue = divmod(ci, 1000)
        by, b_issue = divmod(bi, 1000)
        if cy == by:
            return c_issue - b_issue
        if cy == by + 1:
            return (366 - b_issue) + c_issue
        return (cy - by) * 366 - b_issue + c_issue
    return ci - bi


# ───────────────────────── 逐动作验证口径 ─────────────────────────


def _verify_validate_signal(root: Path, entry: dict) -> tuple[str, str, dict]:
    st = _read_json(root / "models" / "signal_gate_state.json")
    if not isinstance(st, dict) or not st:
        return "failed", "信号门状态缺失，无法确认执行生效", {}
    # fdr_edge 是 25 格 FDR-BH 的诊断量；真正的判定量是 edge_detected。
    # 老状态文件缺 edge_detected 时回退用 fdr_edge，保持向后兼容。
    raw_edge_detected = st.get("edge_detected")
    edge_detected = (
        bool(raw_edge_detected)
        if raw_edge_detected is not None
        else bool(st.get("fdr_edge"))
    )
    evidence = {
        "verdict": st.get("verdict"),
        "fdr_edge": bool(st.get("fdr_edge")),  # 诊断量，保留
        "edge_detected": edge_detected,       # 判定量，no_edge_streak 消费
        "period": st.get("period"),
        "updated_at": st.get("updated_at"),
    }
    if not st.get("verdict"):
        return "failed", "信号门状态缺少 verdict", evidence
    fresh = _ts_ge(_parse_ts(st.get("updated_at")), _parse_ts(entry.get("exec_ts")))
    if fresh is False:
        return "failed", "信号门状态早于执行时间（未生效）", evidence
    return "verified", f"信号门重评估已落盘 verdict={st.get('verdict')}", evidence


def _verify_collect_more_data(root: Path, entry: dict) -> tuple[str, str, dict]:
    dv = _read_json(root / "models" / "data_version.json")
    if not isinstance(dv, dict) or not dv:
        return "pending", "数据版本状态缺失，暂无法验证", {}
    latest = _as_int(dv.get("latest_period"))
    base = _as_int(entry.get("exec_cycle"))
    evidence = {
        "latest_period": dv.get("latest_period"),
        "record_count": dv.get("record_count"),
        "exec_cycle": entry.get("exec_cycle"),
    }
    if latest is None or base is None:
        return "pending", "期号不可比较，暂无法验证", evidence
    if latest > base:
        return "verified", f"数据期号已前进 {base}->{latest}", evidence
    if latest == base:
        return "pending", f"数据尚未前进（仍为 {latest}）", evidence
    return "failed", f"数据期号回退 {base}->{latest}", evidence


def _verify_incremental_retrain(root: Path, entry: dict) -> tuple[str, str, dict]:
    log = _read_json(root / "models" / "model_version_log.json")
    if not isinstance(log, list):
        return "pending", "模型版本日志缺失，暂无法验证", {}
    saves = [e for e in log if isinstance(e, dict) and e.get("operation") == "save"]
    exec_ts = _parse_ts(entry.get("exec_ts"))
    after = [e for e in saves if _ts_ge(_parse_ts(e.get("timestamp")), exec_ts) is True]
    evidence = {
        "n_saves": len(saves),
        "n_after_exec": len(after),
        "latest_version": saves[-1].get("to_version") if saves else None,
    }
    if after:
        return "verified", f"执行后出现新模型版本 {after[-1].get('to_version')}", evidence
    return "pending", "执行后尚无新模型（重训指令待主链 auto_apply 消费）", evidence


_VERIFIERS = {
    "validate_signal": _verify_validate_signal,
    "collect_more_data": _verify_collect_more_data,
    "incremental_retrain": _verify_incremental_retrain,
}


def verify_action(action: str, root: Path, entry: dict) -> tuple[str, str, dict]:
    """按动作口径验证一次，返回 (status, detail, evidence)。永不抛异常。"""
    fn = _VERIFIERS.get(action)
    if fn is None:
        return "not_applicable", f"动作 {action} 无验证口径", {}
    try:
        return fn(root, entry)
    except Exception as exc:  # 验证失败降级 pending，不阻断闭环
        return "pending", f"验证异常(降级 pending): {exc!s}", {}


# ───────────────────────── 统计、熔断与回灌 ─────────────────────────


def _new_entry(prev: dict | None, exec_cycle: Any, exec_ts: Any) -> dict:
    p = prev or {}
    return {
        "exec_cycle": exec_cycle,
        "exec_ts": exec_ts,
        "status": "pending",
        "detail": "待验证",
        "evidence": {},
        "verified": int(p.get("verified") or 0),
        "failed": int(p.get("failed") or 0),
        "ineffective": int(p.get("ineffective") or 0),
        "consecutive_bad": int(p.get("consecutive_bad") or 0),
        "no_edge_streak": int(p.get("no_edge_streak") or 0),
        # 同一动作连续执行且上一条仍是 pending 时，沿用其计时起点，
        # 否则 cooldown=1 下每周期重置会让 gap 恒为 1，pending 永不升级 ineffective。
        "pending_since": (
            p.get("pending_since")
            if p.get("status") == "pending" and p.get("pending_since") is not None
            else exec_cycle
        ),
        "last_check_cycle": None,
    }


def _apply_breaker(
    breaker: dict,
    tracking: dict,
    current_cycle: Any,
    cfg: dict,
    reset: bool,
) -> dict:
    threshold = int(cfg.get("failure_threshold") or DEFAULT_FAILURE_THRESHOLD)
    reset_after = int(cfg.get("reset_after_cycles") or DEFAULT_RESET_AFTER_CYCLES)
    open_actions: list[str] = []
    reasons: list[str] = []

    for action, entry in tracking.items():
        b = dict(breaker.get(action) or {})
        b.setdefault("open", False)
        b.setdefault("tripped_at_cycle", None)
        b.setdefault("trip_count", 0)
        b.setdefault("reason", "")

        if reset:
            b.update({"open": False, "tripped_at_cycle": None, "trip_count": 0, "reason": "手动复位"})
            entry["consecutive_bad"] = 0

        bad = int(entry.get("consecutive_bad") or 0)
        if not b.get("open") and bad >= threshold:
            # 【2026-12-14】区分「技术验证失败」与「动作无效（无 edge/未生效）」：
            # 2026-12-13 生产 validate_signal 因连续无 edge 触发熔断，reason 却写成
            # "验证未通过"，易被误读为验证链路故障。判定语义不变，仅修正文案。
            _kind = "动作无效（无 edge/未生效）" if entry.get("status") == "ineffective" else "验证未通过"
            b.update({
                "open": True,
                "tripped_at_cycle": current_cycle,
                "trip_count": int(b.get("trip_count") or 0) + 1,
                "reason": f"连续 {bad} 次{_kind}（阈值 {threshold}）",
            })

        if b.get("open"):
            gap = cycle_gap(current_cycle, b.get("tripped_at_cycle"))
            if gap is not None and gap >= reset_after:
                b.update({
                    "open": False,
                    "tripped_at_cycle": None,
                    "reason": f"熔断自动复位（间隔 {gap} 周期）",
                })
                entry["consecutive_bad"] = 0

        if b.get("open"):
            open_actions.append(action)
            reasons.append(f"{action}: {b.get('reason')}")
        breaker[action] = b

    return {
        "open_actions": sorted(open_actions),
        "all_closed": not open_actions,
        "reason": "；".join(reasons),
    }


def verify_and_learn(
    *,
    last_execution: dict | None,
    prev_verify_state: dict | None,
    root: Path,
    current_cycle: Any,
    verify_cfg: dict | None = None,
    breaker_cfg: dict | None = None,
    reset_breaker: bool = False,
) -> dict:
    """验证上一周期执行并回灌统计/熔断，返回可落盘的 state、guard 与台账记录。"""
    cfg = verify_cfg or {}
    pending_max = int(cfg.get("pending_max_cycles") or DEFAULT_PENDING_MAX_CYCLES)
    no_edge_th = int(cfg.get("no_edge_threshold") or DEFAULT_NO_EDGE_THRESHOLD)

    prev = prev_verify_state if isinstance(prev_verify_state, dict) else {}
    tracking = {
        str(k): dict(v)
        for k, v in (prev.get("tracking") or {}).items()
        if isinstance(v, dict)
    }
    breaker = {
        str(k): dict(v)
        for k, v in (prev.get("breaker") or {}).items()
        if isinstance(v, dict)
    }
    verifications: list[dict] = []

    # 1) 新执行入账（同一执行不重复验证）
    if isinstance(last_execution, dict) and last_execution.get("action"):
        action = str(last_execution.get("action"))
        exec_cycle = last_execution.get("cycle")
        exec_ts = last_execution.get("timestamp")
        prev_entry = tracking.get(action) or {}
        is_new = (
            prev_entry.get("exec_cycle") != exec_cycle
            or prev_entry.get("exec_ts") != exec_ts
        )
        if is_new:
            entry = _new_entry(prev_entry, exec_cycle, exec_ts)
            tracking[action] = entry
            if last_execution.get("result") == "error":
                entry["status"] = "failed"
                entry["detail"] = f"执行异常：{last_execution.get('detail')}"
                entry["failed"] = int(entry.get("failed") or 0) + 1
                entry["consecutive_bad"] = int(entry.get("consecutive_bad") or 0) + 1
                entry["last_check_cycle"] = current_cycle
                verifications.append({
                    "action": action,
                    "status": "failed",
                    "detail": entry["detail"],
                    "evidence": {},
                    "exec_cycle": exec_cycle,
                })

    # 2) 验证所有待验项（新执行 + 上周期未决 pending）
    for action, entry in tracking.items():
        if entry.get("status") not in ("pending", None):
            continue
        if entry.get("last_check_cycle") == current_cycle:
            continue

        status, detail, evidence = verify_action(action, root, entry)
        entry["evidence"] = evidence

        if status == "verified" and action == "validate_signal" and not evidence.get(
            "edge_detected", evidence.get("fdr_edge")
        ):
            entry["no_edge_streak"] = int(entry.get("no_edge_streak") or 0) + 1
            if int(entry["no_edge_streak"]) >= no_edge_th:
                status = "ineffective"
                detail = f"连续 {entry['no_edge_streak']} 次验证无 edge（阈值 {no_edge_th}）"
        elif status == "verified":
            entry["no_edge_streak"] = 0

        if status == "pending":
            gap = cycle_gap(current_cycle, entry.get("pending_since"))
            if gap is not None and gap >= pending_max:
                status = "ineffective"
                detail = f"连续 {gap} 周期未见生效（阈值 {pending_max}）"

        entry["status"] = status
        entry["detail"] = detail
        entry["last_check_cycle"] = current_cycle

        if status == "verified":
            entry["verified"] = int(entry.get("verified") or 0) + 1
            entry["consecutive_bad"] = 0
        elif status == "failed":
            entry["failed"] = int(entry.get("failed") or 0) + 1
            entry["consecutive_bad"] = int(entry.get("consecutive_bad") or 0) + 1
        elif status == "ineffective":
            entry["ineffective"] = int(entry.get("ineffective") or 0) + 1
            entry["consecutive_bad"] = int(entry.get("consecutive_bad") or 0) + 1

        verifications.append({
            "action": action,
            "status": status,
            "detail": detail,
            "evidence": evidence,
            "exec_cycle": entry.get("exec_cycle"),
        })

    guard = _apply_breaker(breaker, tracking, current_cycle, breaker_cfg or {}, reset_breaker)

    state = {
        "schema": "pl5.auto_action_verify/1.0",
        "updated_at": _now(),
        "cycle": current_cycle,
        "tracking": tracking,
        "breaker": breaker,
        "guard": guard,
        "last_verify": verifications[-1] if verifications else None,
    }
    record = {
        "cycle": current_cycle,
        "timestamp": state["updated_at"],
        "verifications": verifications,
        "guard": guard,
        "breaker": breaker,
    }
    return {
        "state": state,
        "guard": guard,
        "last_verify": state["last_verify"],
        "record": record,
    }
