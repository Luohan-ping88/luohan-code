"""耦合振子门·每周期自动复核与推进（确定性入口，供日循环提示词调用）。

读真实 verdict 历史 → 内置 self_control 牙齿检查 → 算持续值 R / 切换频率 ω →
输出 VERDICT + ACTION，可选 --apply 原子改 config 的 phase_coupling.enabled 并备份。

纪律：
  - 结论只来自真实 logs/verdict_history.jsonl，禁伪造样本凑门槛；
  - 验收只看持续值 R 与切换频率 ω，不用命中率/Brier/名次；
  - self_control 失灵（coherent_fail 未阻断 / insufficient 未 no_change）⇒ STOP，不改 config；
  - 样本 < min_history ⇒ NO_CHANGE（config 保持 false），绝不提前开闸；
  - QUALIFIED ⇒ PROMOTE；NOT_QUALIFIED 且当前已开 ⇒ ROLLBACK；
  - 全程可重定向 --config / --history / --trace-dir 到临时路径做影子验证。
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.core.supervisor.phase_coupling import (  # noqa: E402
    DEFAULT_COHERENT_R,
    order_parameter,
    self_control,
    switch_frequencies,
    verdict_to_phase,
)

_TZ = timezone(timedelta(hours=8))
DEFAULT_MIN_HISTORY = 8
PERSISTENCE_FRAC = 0.75   # 近 N 周期中 R >= coherent_r 的占比门槛
MAX_MEAN_OMEGA = 0.30     # 切换频率均值上限（超过视为噪声过强）


def _read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8-sig")
    except Exception:
        return ""


def read_history(path: Path) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    for line in _read_text(path).splitlines():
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
    return rows


def persistence_scan(
    history: list[dict[str, str]], omega: dict[str, float], coherent_r: float
) -> dict[str, Any]:
    """逐周期重算 R（持续值），给均值/标准差/达标占比。"""
    rs: list[float] = []
    for row in history:
        phases = {k: ph for k, v in row.items() if (ph := verdict_to_phase(v)) is not None}
        if len(phases) < 2:
            continue
        r, _ = order_parameter(phases, omega)
        rs.append(r)
    n = len(rs)
    if n == 0:
        return {"n": 0, "mean_r": 0.0, "sd_r": 0.0, "frac_qualified": 0.0}
    mean = sum(rs) / n
    sd = math.sqrt(sum((x - mean) ** 2 for x in rs) / n)
    frac = sum(1 for x in rs if x >= coherent_r) / n
    return {
        "n": n,
        "mean_r": round(mean, 6),
        "sd_r": round(sd, 6),
        "frac_qualified": round(frac, 6),
        "recent_r": [round(x, 4) for x in rs[-10:]],
    }


def decide(
    history: list[dict[str, str]],
    *,
    enabled: bool,
    min_history: int = DEFAULT_MIN_HISTORY,
    coherent_r: float = DEFAULT_COHERENT_R,
) -> dict[str, Any]:
    """返回 {verdict, action, evidence}。action ∈ PROMOTE/NO_CHANGE/ROLLBACK/STOP。"""
    sc = self_control()
    teeth = bool(
        sc["gate_coherent_fail_blocks"]
        and sc["gate_insufficient_no_change"]
        and sc["coherent_fail"]["state"] == "coherent_fail"
        and sc["insufficient"]["state"] == "insufficient"
    )
    omega = switch_frequencies(history)
    mean_omega = round(sum(omega.values()) / len(omega), 6) if omega else 0.0
    pers = persistence_scan(history, omega, coherent_r)
    ev = {
        "self_control": sc,
        "teeth_ok": teeth,
        "n_history": len(history),
        "min_history": int(min_history),
        "omega_by_dim": {k: round(v, 6) for k, v in sorted(omega.items())},
        "mean_omega": mean_omega,
        "coherent_r": coherent_r,
        "persistence": pers,
        "enabled_before": bool(enabled),
    }
    if not teeth:
        return {"verdict": "TEETH_FAIL", "action": "STOP", "evidence": ev}
    if len(history) < int(min_history):
        return {"verdict": "INSUFFICIENT", "action": "NO_CHANGE", "evidence": ev}
    qualified = (
        pers["n"] >= int(min_history)
        and pers["frac_qualified"] >= PERSISTENCE_FRAC
        and mean_omega <= MAX_MEAN_OMEGA
    )
    ev["persistence_frac_gate"] = PERSISTENCE_FRAC
    ev["mean_omega_gate"] = MAX_MEAN_OMEGA
    if qualified:
        action = "NO_CHANGE" if enabled else "PROMOTE"
        return {"verdict": "QUALIFIED", "action": action, "evidence": ev}
    action = "ROLLBACK" if enabled else "NO_CHANGE"
    return {"verdict": "NOT_QUALIFIED", "action": action, "evidence": ev}


def apply_config(config_path: Path, enabled: bool) -> str:
    """原子改 phase_coupling.enabled，原文件备份到 .tmp/。返回备份路径。"""
    raw = config_path.read_bytes()
    backup = ROOT / ".tmp" / f"phase_coupling_cfg_backup_{int(datetime.now().timestamp())}.json"
    backup.parent.mkdir(parents=True, exist_ok=True)
    backup.write_bytes(raw)
    cfg = json.loads(raw.decode("utf-8-sig"))
    cfg.setdefault("closed_loop_auto_action", {}).setdefault("phase_coupling", {})["enabled"] = bool(enabled)
    tmp = config_path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(config_path)
    return str(backup)


def render_trace(result: dict[str, Any], config_path: Path, backup: str | None) -> str:
    ev = result["evidence"]
    lines = [
        f"# 耦合振子门自动复核 — {datetime.now(_TZ).isoformat(timespec='seconds')}",
        "",
        f"- VERDICT: **{result['verdict']}**",
        f"- ACTION: **{result['action']}**",
        f"- config: `{config_path}`（enabled_before={ev['enabled_before']}）",
        f"- 样本: {ev['n_history']}/{ev['min_history']} 周期",
        f"- 持续值 R: mean={ev['persistence']['mean_r']} sd={ev['persistence']['sd_r']} "
        f"占比(R≥{ev['coherent_r']})={ev['persistence']['frac_qualified']}",
        f"- 切换频率 ω: mean={ev['mean_omega']}（上限 {ev.get('mean_omega_gate', MAX_MEAN_OMEGA)}）",
        f"- self_control 牙齿: {ev['teeth_ok']}（coherent_fail阻断 / insufficient不变）",
        f"- 备份: `{backup or 'N/A'}`",
        "",
        "结论依据：持续值 R 与切换频率 ω；不用命中率/Brier/名次。i.i.d. 仅工作假设，R 高只表示六维判定相干，非预测信号。",
        "",
    ]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="PL5 耦合振子门·每周期自动复核与推进")
    ap.add_argument("--root", type=Path, default=ROOT)
    ap.add_argument("--config", type=Path, default=None, help="scheduler_config_v8.json")
    ap.add_argument("--history", type=Path, default=None, help="verdict 历史 jsonl")
    ap.add_argument("--trace-dir", type=Path, default=None, help="留痕目录（默认 results/）")
    ap.add_argument("--min-history", type=int, default=DEFAULT_MIN_HISTORY)
    ap.add_argument("--coherent-r", type=float, default=DEFAULT_COHERENT_R)
    ap.add_argument("--apply", action="store_true", help="据 ACTION 原子改 config enabled（默认不写）")
    ap.add_argument("--json", action="store_true", help="机器可读输出")
    args = ap.parse_args(argv)

    root = args.root.resolve()
    config_path = args.config or (root / "config" / "scheduler_config_v8.json")
    history_path = args.history or (root / "logs" / "verdict_history.jsonl")
    trace_dir = args.trace_dir or (root / "results")
    cfg_raw = _read_text(config_path)
    try:
        cfg = json.loads(cfg_raw) if cfg_raw else {}
    except Exception:
        cfg = {}
    pc = (cfg.get("closed_loop_auto_action") or {}).get("phase_coupling") or {}
    enabled = bool(pc.get("enabled"))
    min_history = int(pc.get("min_history") or args.min_history)
    coherent_r = float(pc.get("coherent_r") or args.coherent_r)

    history = read_history(history_path)
    result = decide(history, enabled=enabled, min_history=min_history, coherent_r=coherent_r)

    backup: str | None = None
    if args.apply:
        if result["action"] == "PROMOTE":
            backup = apply_config(config_path, True)
        elif result["action"] == "ROLLBACK":
            backup = apply_config(config_path, False)

    trace_dir.mkdir(parents=True, exist_ok=True)
    trace_path = trace_dir / f"phase_coupling_auto_review_{datetime.now(_TZ).strftime('%Y%m%d')}.md"
    with trace_path.open("a", encoding="utf-8") as fh:
        fh.write(render_trace(result, config_path, backup) + "\n---\n")

    if args.json:
        print(json.dumps({**result, "backup": backup, "trace": str(trace_path)}, ensure_ascii=False, indent=2))
    else:
        print(f"VERDICT={result['verdict']} ACTION={result['action']}")
        print(f"n={result['evidence']['n_history']}/{min_history} "
              f"meanR={result['evidence']['persistence']['mean_r']} "
              f"meanOmega={result['evidence']['mean_omega']} teeth={result['evidence']['teeth_ok']}")
        print(f"trace: {trace_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
