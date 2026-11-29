"""动作执行器（闭环监督·阶段 2 真实执行）。

把仲裁通过的可自动执行动作真正落地，带完整护栏：
  - 预算：每周期仅执行仲裁出的唯一动作（仲裁器保证单动作）；
  - cooldown：同一动作距上次真实执行需 >= cooldown_cycles 个周期；
  - 逐动作开关：execute_flags[action] 关闭则跳过；
  - 熔断：breaker_guard.open_actions 命中的动作直接跳过（阶段 3 验证回灌）；
  - 非阻断：任何执行异常被捕获并记入 result，不向上抛。

动作语义（最小侵入、不新造管线、不改生产重训行为）：
  - validate_signal     → 真实复用 signal_gate.run_signal_gate_sweep（只读评估）；
  - collect_more_data   → 写「补数据指令」directive（真实历史回补由主链 data_fetch 承担）；
  - incremental_retrain → 写「重训确认指令」directive（供主链/人工消费）；
                          不自动开启主链 auto_apply、不另起训练，不改变现有重训行为。
  - full_retrain        → 仲裁器恒 requires_human_confirm，will_execute=False，永不进入此执行器。
"""
from __future__ import annotations

import json
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

_TZ = timezone(timedelta(hours=8))
EXECUTABLE_ACTIONS = ("validate_signal", "collect_more_data", "incremental_retrain")
DEFAULT_DIRECTIVE_REL = "models/auto_action_directive.json"


def _now() -> str:
    return datetime.now(_TZ).isoformat()


def _default_signal_runner(root: Path, config: dict) -> dict:
    """真实信号门重评估（只读，不改预测）。惰性 import 避免重型依赖。"""
    from src.core.adaptive.gate_api import run_signal_gate_sweep

    cfg = (config or {}).get("signal_gate", {}) or {}
    res = run_signal_gate_sweep(cfg) or {}
    return {"verdict": res.get("verdict"), "fdr_edge": res.get("fdr_edge")}


def _write_directive(root: Path, directive_rel: str, action: str, decision: dict, current_cycle) -> str:
    path = root / directive_rel
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "schema": "pl5.auto_action_directive/1.0",
        "action": action,
        "cycle": current_cycle,
        "confirmed": True,
        "reason": decision.get("reason"),
        "timestamp": _now(),
        "note": (
            "闭环监督仲裁产出。incremental_retrain 需主链 auto_apply 消费方生效"
            "（当前默认不开，不改变重训行为）；collect_more_data 由主链 data_fetch 回补。"
        ),
    }
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return str(path)


def execute_action(
    decision: dict,
    *,
    root: Path,
    config: dict | None = None,
    execute_flags: dict | None = None,
    cooldown_cycles: int = 1,
    last_exec_cycle: dict | None = None,
    current_cycle: Any = None,
    directive_rel: str = DEFAULT_DIRECTIVE_REL,
    signal_runner: Callable[[Path, dict], dict] | None = None,
    breaker_guard: dict | None = None,
) -> dict:
    """执行仲裁决策（带护栏）。返回 execution dict（纯数据，可 JSON 序列化）。"""
    start = time.time()
    action = decision.get("final_action")
    flags = execute_flags or {}
    last_exec = last_exec_cycle or {}

    def _ret(executed: bool, result: str, detail: str, skipped: str | None = None) -> dict:
        return {
            "action": action,
            "cycle": current_cycle,
            "executed": executed,
            "result": result,
            "detail": detail,
            "skipped_reason": skipped,
            "duration_s": round(time.time() - start, 3),
            "timestamp": _now(),
        }

    open_actions = {str(a) for a in ((breaker_guard or {}).get("open_actions") or [])}
    if action in open_actions:
        return _ret(False, "skipped", f"熔断打开：{action}", skipped="circuit_open")
    if not decision.get("will_execute"):
        return _ret(False, "skipped", "仲裁未通过或影子模式", skipped="not_will_execute")
    if action not in EXECUTABLE_ACTIONS:
        return _ret(False, "skipped", f"动作 {action} 不在可执行集", skipped="not_executable")
    if not flags.get(action, False):
        return _ret(False, "skipped", f"动作 {action} 执行开关关闭", skipped="flag_off")

    last = last_exec.get(action)
    if last is not None and current_cycle is not None:
        try:
            if int(current_cycle) - int(last) < int(cooldown_cycles):
                return _ret(False, "skipped",
                            f"cooldown 未满（间隔 {int(current_cycle) - int(last)} < {cooldown_cycles}）",
                            skipped="cooldown")
        except (TypeError, ValueError):
            pass

    try:
        if action == "validate_signal":
            runner = signal_runner or _default_signal_runner
            res = runner(root, config or {}) or {}
            return _ret(True, "ok", f"信号门重评估 verdict={res.get('verdict')} fdr_edge={res.get('fdr_edge')}")
        if action in ("collect_more_data", "incremental_retrain"):
            p = _write_directive(root, directive_rel, action, decision, current_cycle)
            kind = "补数据指令" if action == "collect_more_data" else "重训确认指令"
            return _ret(True, "directive", f"{kind}已写 {p}")
    except Exception as e:  # 非阻断：执行异常仅记录
        return _ret(False, "error", f"执行异常(非阻断): {e!s}", skipped="error")
    return _ret(False, "skipped", "未匹配动作", skipped="unmatched")


def last_exec_cycles_from_ledger(ledger_path: Path) -> dict:
    """从台账（jsonl）读取每个动作最近一次『真实执行成功』的周期，供 cooldown 判定。"""
    out: dict = {}
    try:
        if not ledger_path.is_file():
            return out
        for line in ledger_path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except Exception:
                continue
            ex = rec.get("execution") or {}
            if ex.get("executed") and ex.get("result") in ("ok", "directive"):
                act = ex.get("action")
                cyc = ex.get("cycle", rec.get("cycle"))
                if act is not None and cyc is not None:
                    out[act] = cyc
    except Exception:
        return out
    return out
