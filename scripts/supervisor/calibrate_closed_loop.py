"""闭环监督·验证与熔断阈值离线标定（方案C：只读分析，不改配置）。

读取 ``logs/auto_action_verify_ledger.jsonl`` 的逐周期验证台账，统计逐动作有效率、
坏链长度、无 edge 链长度与 pending 间距，用分位数给出阈值建议。

用法::

    python scripts/supervisor/calibrate_closed_loop.py          # 人类可读
    python scripts/supervisor/calibrate_closed_loop.py --json   # 机器可读
    python scripts/supervisor/calibrate_closed_loop.py --min-samples 20

纪律：
  - 纯读台账与配置，不写任何文件、不改阈值；
  - 样本不足（默认 <20 个有效验证事件）时只报「样本不足」，不输出建议变更；
  - 阈值建议夹在安全区间内，最终须人工确认后改配置并走影子对比 + 回归。
"""
from __future__ import annotations

import argparse
import json
import math
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

_TZ = timezone(timedelta(hours=8))

DEFAULT_MIN_SAMPLES = 20
MIN_RUNS_FOR_SUGGESTION = 5
MIN_PENDING_GAPS_FOR_SUGGESTION = 3
_PENDING_GAP_RE = re.compile(r"连续\s*(\d+)\s*周期未见生效")
_THRESHOLD_KEYS = (
    "breaker.failure_threshold",
    "verify.no_edge_threshold",
    "verify.pending_max_cycles",
)
# 与 action_verifier 的缺省先验保持一致，配置缺失时用作「当前值」
_FALLBACK_CURRENT = {
    "breaker.failure_threshold": 3,
    "verify.no_edge_threshold": 3,
    "verify.pending_max_cycles": 2,
}


def _read_json(path: Path) -> Any:
    try:
        if path.is_file():
            return json.loads(path.read_text(encoding="utf-8-sig"))
    except Exception:
        return {}
    return {}


def _read_ledger(path: Path) -> list[dict]:
    """按行读 jsonl；损坏行跳过，永不抛异常。"""
    out: list[dict] = []
    try:
        if not path.is_file():
            return out
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except Exception:
                continue
            if isinstance(rec, dict):
                out.append(rec)
    except Exception:
        return out
    return out


def flatten_events(records: list[dict]) -> list[dict]:
    """台账 → 逐条验证事件（带 cycle/action/status/detail/evidence），保持时序。"""
    events: list[dict] = []
    for rec in records:
        if not isinstance(rec, dict):
            continue
        cycle = rec.get("cycle")
        for v in rec.get("verifications") or []:
            if not isinstance(v, dict) or not v.get("action"):
                continue
            evidence = v.get("evidence") if isinstance(v.get("evidence"), dict) else {}
            events.append({
                "cycle": cycle,
                "action": str(v.get("action")),
                "status": str(v.get("status") or ""),
                "detail": str(v.get("detail") or ""),
                "evidence": evidence,
            })
    return events


def _percentile_nearest_rank(values: list[int], p: float) -> int | None:
    """最近秩分位数（对小样本稳健，不做插值）。"""
    if not values:
        return None
    ordered = sorted(values)
    idx = math.ceil(p / 100.0 * len(ordered)) - 1
    idx = max(0, min(len(ordered) - 1, idx))
    return ordered[idx]


def _runs(flags: list[bool]) -> list[int]:
    """布尔序列 → 连续 True 的段长列表。"""
    out: list[int] = []
    cur = 0
    for flag in flags:
        if flag:
            cur += 1
        elif cur:
            out.append(cur)
            cur = 0
    if cur:
        out.append(cur)
    return out


def _clamp(value: int, low: int, high: int) -> int:
    return max(low, min(high, value))


def analyze(
    records: list[dict],
    *,
    current: dict[str, Any] | None = None,
    min_samples: int = DEFAULT_MIN_SAMPLES,
) -> dict:
    """纯函数：台账记录 → 统计与阈值建议（不写盘、不改配置）。"""
    cur: dict[str, int] = dict(_FALLBACK_CURRENT)
    for key, value in (current or {}).items():
        if key in cur and value is not None:
            try:
                cur[key] = int(value)
            except (TypeError, ValueError):
                pass

    events = flatten_events(records)
    by_action: dict[str, list[dict]] = {}
    for event in events:
        by_action.setdefault(event["action"], []).append(event)

    actions: dict[str, dict] = {}
    for action, evs in sorted(by_action.items()):
        counts = {
            "verified": 0,
            "failed": 0,
            "ineffective": 0,
            "pending": 0,
            "not_applicable": 0,
            "other": 0,
        }
        for ev in evs:
            status = ev["status"]
            counts[status if status in counts else "other"] += 1
        denom = counts["verified"] + counts["failed"] + counts["ineffective"]
        actions[action] = {
            "n_events": len(evs),
            **counts,
            "effectiveness": round(counts["verified"] / denom, 4) if denom else None,
        }

    evaluated = sum(
        a["verified"] + a["failed"] + a["ineffective"] for a in actions.values()
    )

    bad_runs: list[int] = []
    no_edge_runs: list[int] = []
    pending_gaps: list[int] = []
    for action, evs in by_action.items():
        bad_runs += _runs([ev["status"] in ("failed", "ineffective") for ev in evs])
        if action == "validate_signal":
            no_edge_flags = []
            for ev in evs:
                evidence = ev["evidence"]
                edge = evidence.get("edge_detected")
                if edge is None:
                    edge = evidence.get("fdr_edge")
                no_edge_flags.append(
                    ev["status"] in ("verified", "ineffective") and not edge
                )
            no_edge_runs += _runs(no_edge_flags)
        for ev in evs:
            if ev["status"] != "ineffective":
                continue
            match = _PENDING_GAP_RE.search(ev["detail"])
            if match:
                pending_gaps.append(int(match.group(1)))

    sufficient = evaluated >= int(min_samples)
    suggested = dict(cur)
    basis: list[str] = []
    if sufficient:
        if len(bad_runs) >= MIN_RUNS_FOR_SUGGESTION:
            value = _percentile_nearest_rank(bad_runs, 90)
            if value is not None:
                suggested["breaker.failure_threshold"] = _clamp(value, 2, 6)
                basis.append(
                    f"failure_threshold←坏链长P90={value}（{len(bad_runs)} 段）"
                )
        if len(no_edge_runs) >= MIN_RUNS_FOR_SUGGESTION:
            value = _percentile_nearest_rank(no_edge_runs, 90)
            if value is not None:
                suggested["verify.no_edge_threshold"] = _clamp(value, 2, 6)
                basis.append(
                    f"no_edge_threshold←无edge链长P90={value}（{len(no_edge_runs)} 段）"
                )
        if len(pending_gaps) >= MIN_PENDING_GAPS_FOR_SUGGESTION:
            value = _percentile_nearest_rank(pending_gaps, 90)
            if value is not None:
                suggested["verify.pending_max_cycles"] = _clamp(value, 1, 5)
                basis.append(
                    f"pending_max_cycles←pending间距P90={value}（{len(pending_gaps)} 条）"
                )

    return {
        "generated_at": datetime.now(_TZ).isoformat(),
        "samples": {
            "total_events": len(events),
            "evaluated": evaluated,
            "min_samples": int(min_samples),
            "sufficient": sufficient,
        },
        "actions": actions,
        "current": cur,
        "suggested": suggested,
        "basis": basis,
        "runs": {
            "bad": bad_runs,
            "no_edge": no_edge_runs,
            "pending_gaps": pending_gaps,
        },
        "note": "只读建议，不改配置；阈值变更须人工确认并走影子对比+回归。",
    }


def format_report(result: dict) -> str:
    samples = result["samples"]
    verdict = "充足" if samples["sufficient"] else "不足，暂不建议调阈值"
    lines = [
        f"【闭环阈值标定】{result['generated_at']}",
        f"样本：有效验证事件 {samples['evaluated']}"
        f"（门槛 {samples['min_samples']}）→ {verdict}",
    ]
    if result["actions"]:
        lines.append("逐动作：")
        for name, stat in result["actions"].items():
            eff = "n/a" if stat["effectiveness"] is None else f"{stat['effectiveness']:.2%}"
            lines.append(
                f"  {name}: verified={stat['verified']} failed={stat['failed']} "
                f"ineffective={stat['ineffective']} pending={stat['pending']} 有效率={eff}"
            )
    else:
        lines.append("逐动作：（无验证事件）")
    lines.append("阈值（当前 -> 建议）：")
    for key in _THRESHOLD_KEYS:
        cur = result["current"][key]
        sug = result["suggested"][key]
        lines.append(f"  {key}: {cur} -> {sug} " + ("（不变）" if cur == sug else "（建议变更）"))
    if result["basis"]:
        lines.append("依据：" + "；".join(result["basis"]))
    lines.append(result["note"])
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="PL5 闭环监督·阈值离线标定（只读）")
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--config", type=Path, default=None)
    parser.add_argument("--verify-ledger-path", type=Path, default=None)
    parser.add_argument("--min-samples", type=int, default=DEFAULT_MIN_SAMPLES)
    parser.add_argument("--json", action="store_true", help="输出机器可读 JSON")
    args = parser.parse_args(argv)

    config_path = args.config or (args.root / "config" / "scheduler_config_v8.json")
    cfg = _read_json(config_path)
    section = (cfg.get("closed_loop_auto_action") or {}) if isinstance(cfg, dict) else {}
    verify_cfg = section.get("verify") or {}
    breaker_cfg = section.get("breaker") or {}
    current = {
        "breaker.failure_threshold": breaker_cfg.get("failure_threshold"),
        "verify.no_edge_threshold": verify_cfg.get("no_edge_threshold"),
        "verify.pending_max_cycles": verify_cfg.get("pending_max_cycles"),
    }
    ledger_rel = str(
        section.get("verify_ledger_path") or "logs/auto_action_verify_ledger.jsonl"
    )
    ledger_path = args.verify_ledger_path or (args.root / ledger_rel)

    result = analyze(
        _read_ledger(ledger_path), current=current, min_samples=args.min_samples
    )
    result["source"] = str(ledger_path)
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(format_report(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
