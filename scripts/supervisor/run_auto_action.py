"""闭环监督子系统·统一动作仲裁与执行入口（阶段 1 影子 / 阶段 2 执行 / 阶段 3 验证回灌；生产默认 apply）。

每周期先验证「上一周期真实执行」并回灌统计与熔断（action_verifier），再读取
「六维监督快照」与「super_learning 动作建议」，经 action_arbiter 仲裁：
  - mode="shadow"：仅记录决策台账（will_execute 恒 False），绝不真实执行；
  - mode="apply" ：对仲裁通过的可自动执行动作调 action_executor 真实落地
                   （validate_signal 真跑信号门重评估；collect_more_data / incremental_retrain
                    写指令 directive，不改主链重训行为）；
  - 熔断：连续验证未通过的动作在打开期间不自动执行，经过 reset_after_cycles 自动复位，
          也可用 ``--reset-breaker`` 手动复位。

产出：
  - ``models/auto_action_state.json``（最新决策+执行+验证+guard，observation）；
  - ``logs/auto_action_ledger.jsonl``（每周期一条决策+执行台账）；
  - ``models/auto_action_verify_state.json``（逐动作验证统计与熔断，observation）；
  - ``logs/auto_action_verify_ledger.jsonl``（每周期一条验证台账）。

任何输入缺失/损坏 → 仲裁器回退 observe，不抛异常；执行/验证异常均非阻断。
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.core.supervisor.action_arbiter import arbitrate  # noqa: E402
from src.core.supervisor.action_executor import (  # noqa: E402
    DEFAULT_DIRECTIVE_REL,
    execute_action,
    last_exec_cycles_from_ledger,
)
from src.core.supervisor.action_verifier import verify_and_learn  # noqa: E402
from src.core.supervisor.phase_coupling import (  # noqa: E402
    consensus_state as _consensus_state,
)
from src.core.utils.atomic_io import atomic_write_text  # noqa: E402

_TZ = timezone(timedelta(hours=8))


def _read_json(path: Path) -> Any:
    try:
        if path.is_file():
            # utf-8-sig 兼容带/不带 BOM 的配置文件，避免 BOM 导致配置静默落空（灰度开关失效）
            return json.loads(path.read_text(encoding="utf-8-sig"))
    except Exception:
        return {}
    return {}


def _verdicts_from_snapshot(snapshot: dict) -> dict[str, str]:
    """从 supervisor 快照提取六维 verdict（供耦合振子历史与共识计算）。"""
    dims = (snapshot or {}).get("dimensions") or {}
    return {
        str(k): str(v.get("verdict") if isinstance(v, dict) else v)
        for k, v in dims.items()
        if v is not None
    }


def _append_verdict_history(path: Path, cycle: Any, verdicts: dict[str, str]) -> bool:
    """每周期追加一条 verdict 快照；按 cycle 去重（同周期重跑不污染历史）。返回是否新增。

    纯观测数据落盘（logs/ 台账），不改变任何生产决策；任何异常静默降级（非阻断）。
    """
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        seen: set[str] = set()
        if path.is_file():
            for line in path.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                    if rec.get("cycle") is not None:
                        seen.add(str(rec["cycle"]))
                except Exception:
                    continue
        if cycle is not None and str(cycle) in seen:
            return False
        rec = {"cycle": cycle, "verdicts": verdicts, "ts": datetime.now(_TZ).isoformat()}
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
        return True
    except Exception:
        return False


def _read_verdict_history(path: Path) -> list[dict[str, str]]:
    """读 verdict 历史台账，返回每行的 verdicts dict（时间正序，供 ω 估计）。"""
    rows: list[dict[str, str]] = []
    try:
        if not path.is_file():
            return rows
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
                v = rec.get("verdicts")
                if isinstance(v, dict):
                    rows.append({str(k): str(x) for k, x in v.items()})
            except Exception:
                continue
    except Exception:
        return []
    return rows


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="PL5 闭环监督·动作仲裁与执行入口")
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--config", type=Path, default=ROOT / "config" / "scheduler_config_v8.json")
    parser.add_argument("--snapshot-path", type=Path, default=ROOT / "logs" / "supervisor_snapshot.json")
    parser.add_argument("--super-state", type=Path, default=ROOT / "models" / "super_learning_state.json")
    parser.add_argument("--state-path", type=Path, default=ROOT / "models" / "auto_action_state.json")
    parser.add_argument("--ledger-path", type=Path, default=ROOT / "logs" / "auto_action_ledger.jsonl")
    parser.add_argument("--verify-state-path", type=Path, default=None)
    parser.add_argument("--verify-ledger-path", type=Path, default=None)
    parser.add_argument("--verdict-history-path", type=Path, default=None,
                        help="覆盖 phase_coupling.history_path（影子验证隔离用）")
    parser.add_argument("--reset-breaker", action="store_true", help="手动复位所有熔断（一次性）")
    parser.add_argument("--mode", choices=["shadow", "apply"], default=None, help="覆盖 config 的 mode")
    args = parser.parse_args(argv)

    cfg = _read_json(args.config) or {}
    section = (cfg.get("closed_loop_auto_action") or {}) if isinstance(cfg, dict) else {}
    mode = args.mode or str(section.get("mode") or "shadow")
    execute_flags = section.get("execute_actions") or {}
    cooldown_cycles = int(section.get("cooldown_cycles") or 1)
    # 方案A 灰度：overall/closed_loop=FAIL 时是否豁免只读动作的健康阻断
    health_block = section.get("health_block") or {}
    exempt_readonly = bool(health_block.get("exempt_readonly"))
    # 阶段4（灰度，默认 false）：耦合振子共识门。true 时才把 consensus 传给仲裁器；
    # 样本不足（默认 <8 周期）时共识态为 insufficient，门控 no_change，行为与关闭态一致。
    phase_cfg = section.get("phase_coupling") or {}
    phase_enabled = bool(phase_cfg.get("enabled"))
    verdict_hist_rel = str(
        phase_cfg.get("history_path") or "logs/verdict_history.jsonl"
    )
    verdict_hist_path = args.verdict_history_path or (args.root / verdict_hist_rel)
    directive_rel = str(section.get("directive_path") or DEFAULT_DIRECTIVE_REL)
    verify_state_rel = str(section.get("verify_state_path") or "models/auto_action_verify_state.json")
    verify_ledger_rel = str(section.get("verify_ledger_path") or "logs/auto_action_verify_ledger.jsonl")
    verify_state_path = args.verify_state_path or (args.root / verify_state_rel)
    verify_ledger_path = args.verify_ledger_path or (args.root / verify_ledger_rel)

    snapshot = _read_json(args.snapshot_path)
    super_state = _read_json(args.super_state)
    last = (super_state or {}).get("last") or {}
    current_cycle = last.get("cycle")
    now = datetime.now(_TZ).isoformat()

    # 阶段 3：先验证上一周期执行并回灌统计/熔断，再仲裁本周期动作
    prev_state = _read_json(args.state_path)
    last_execution = prev_state.get("last_execution") if isinstance(prev_state, dict) else None
    learn = verify_and_learn(
        last_execution=last_execution,
        prev_verify_state=_read_json(verify_state_path),
        root=args.root,
        current_cycle=current_cycle,
        verify_cfg=section.get("verify") or {},
        breaker_cfg=section.get("breaker") or {},
        reset_breaker=bool(args.reset_breaker),
    )
    guard = learn["guard"]
    verify_state_path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(
        verify_state_path,
        json.dumps(learn["state"], ensure_ascii=False, indent=2),
    )
    verify_ledger_path.parent.mkdir(parents=True, exist_ok=True)
    with verify_ledger_path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(learn["record"], ensure_ascii=False) + "\n")

    # 阶段4：先落本周期 verdict 历史（纯观测、按 cycle 去重），再按需计算共识态。
    # 历史落盘恒执行（供未来标定积累数据），但共识门只在 phase_coupling.enabled=true 时介入。
    verdicts = _verdicts_from_snapshot(snapshot)
    hist_appended = _append_verdict_history(verdict_hist_path, current_cycle, verdicts)
    consensus = None
    if phase_enabled:
        consensus = _consensus_state(
            verdicts,
            _read_verdict_history(verdict_hist_path),
            min_history=int(phase_cfg.get("min_history") or 8),
            coherent_r=float(phase_cfg.get("coherent_r") or 0.75),
            incoherent_r=float(phase_cfg.get("incoherent_r") or 0.40),
        )
    decision = arbitrate(
        snapshot, super_state, mode=mode, guard=guard,
        exempt_readonly=exempt_readonly, consensus=consensus,
    )
    decision["cycle"] = current_cycle
    decision["timestamp"] = now

    execution = None
    if mode == "apply":
        last_exec = last_exec_cycles_from_ledger(args.ledger_path)
        execution = execute_action(
            decision,
            root=args.root,
            config=cfg,
            execute_flags=execute_flags,
            cooldown_cycles=cooldown_cycles,
            last_exec_cycle=last_exec,
            current_cycle=current_cycle,
            directive_rel=directive_rel,
            breaker_guard=guard,
        )

    record = {"decision": decision, "execution": execution}
    # 兼容旧台账字段：顶层冗余 decision 关键字段，便于 cooldown/检索
    record.update({k: decision.get(k) for k in ("final_action", "decision", "will_execute", "cycle", "timestamp")})
    # 阶段4 可观测：历史是否新增 + 共识态（关闭态下 phase_gate 字段仍缺席）
    record["verdict_history_appended"] = hist_appended
    if phase_enabled and isinstance(consensus, dict):
        record["phase_consensus"] = consensus

    prev = prev_state if isinstance(prev_state, dict) else {}
    tracking = (learn["state"] or {}).get("tracking") or {}
    max_bad = max([int(e.get("consecutive_bad") or 0) for e in tracking.values()] or [0])
    state = {
        "schema": "pl5.auto_action/1.2",
        "mode": mode,
        "updated_at": now,
        "decision_count": int(prev.get("decision_count") or 0) + 1,
        "consecutive_degraded": max_bad,
        "last_decision": decision,
        "last_execution": execution,
        "last_verify": learn["last_verify"],
        "guard": guard,
    }
    args.state_path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(args.state_path, json.dumps(state, ensure_ascii=False, indent=2))

    args.ledger_path.parent.mkdir(parents=True, exist_ok=True)
    with args.ledger_path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, ensure_ascii=False) + "\n")

    ex_str = "n/a" if execution is None else f"executed={execution['executed']} result={execution['result']}"
    print(
        f"[auto_action] mode={mode} super={decision['super_action']} "
        f"final={decision['final_action']} decision={decision['decision']} "
        f"will_execute={decision['will_execute']} | {ex_str}"
    )
    print(f"[auto_action] reason: {decision['reason']}")
    if execution is not None:
        print(f"[auto_action] execution: {execution['detail']}")
    lv = learn.get("last_verify")
    if lv:
        print(f"[auto_action] verify: {lv.get('action')} -> {lv.get('status')} ({lv.get('detail')})")
    if guard.get("open_actions"):
        print(f"[auto_action] breaker: OPEN {guard.get('open_actions')} | {guard.get('reason')}")
    else:
        print("[auto_action] breaker: closed")
    if phase_enabled:
        _pg = decision.get("phase_gate") or {}
        print(
            f"[auto_action] phase_coupling: enabled state={_pg.get('state')} "
            f"r={_pg.get('r')} effect={_pg.get('effect')} hist_new={hist_appended}"
        )
    print(f"[auto_action] state:  {args.state_path}")
    print(f"[auto_action] ledger: {args.ledger_path}")
    print(f"[auto_action] verify_state:  {verify_state_path}")
    print(f"[auto_action] verify_ledger: {verify_ledger_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
