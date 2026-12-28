#!/usr/bin/env python3
"""归档字段一致性修复（2026-12-28 观测审计 P0 / 2026347 ge 修复规格）。

规则：``fused_probs`` 是事实源，``top_k`` 必须由它派生。对每个非并列失配的位置：

1. 先整字节备份归档（``prediction_archive.json.ocbak``，D5 可回退）；
2. ``top_k = stable_argsort(-fused_probs)[:8]``；``probabilities`` 按 fused 重算；
3. 原交付值写 ``top_k_delivered``，``field_consistency="repaired"``；
4. 若该期已对账，按新 top_k 重算 hits，并写 ``field_repair`` 事件
   （旧/新 top8 命中、修复时刻），保证历史统计变化可审计；
5. 输出 ``repair_report.json``（期号/位置/旧新 top_k/影响命中）。

默认 dry-run：只报告不写。``--apply`` 才落盘。

用法::

    python scripts/repair_archive_field_consistency.py --period 2026347 --position ge
    python scripts/repair_archive_field_consistency.py --apply --report /tmp/repair.json
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

PERIODS = ("wan", "qian", "bai", "shi", "ge")
# 与 O-59 单测对齐：低于该期（历史血缘不同）与逐条豁免期一律不动。
CONSISTENT_FROM_PERIOD = 2026224
EXEMPT_PERIODS = {"2026222", "2026223"}
TIE_EPS = 1e-9


def _valid_selection(fused: list[float], top_k: list[int]) -> bool:
    """交付 top_k 是否为合法 Top-8 选择（并列容差；O-130 语义）。"""
    if len(top_k) != 8 or len(set(top_k)) != 8:
        return False
    if any(not 0 <= d <= 9 for d in top_k):
        return False
    if min(fused[top_k[i]] - fused[top_k[i + 1]] for i in range(7)) < -TIE_EPS:
        return False
    outside = [j for j in range(10) if j not in set(top_k)]
    if outside and max(fused[j] for j in outside) - min(fused[d] for d in top_k) > TIE_EPS:
        return False
    return True


def stable_top8(fused: list[float]) -> list[int]:
    return sorted(range(10), key=lambda i: (-float(fused[i]), i))[:8]


def find_mismatches(archive: dict, period=None, position=None) -> list[dict]:
    out: list[dict] = []
    for per, rec in sorted(
        archive.items(), key=lambda kv: int(kv[0]) if str(kv[0]).isdigit() else -1
    ):
        if period is not None and str(per) != str(period):
            continue
        if str(per) in EXEMPT_PERIODS:
            continue
        if str(per).isdigit() and int(per) < CONSISTENT_FROM_PERIOD:
            continue
        preds = (rec or {}).get("predictions") or {}
        for pos in PERIODS:
            if position is not None and pos != position:
                continue
            x = preds.get(pos) or {}
            fused = x.get("fused_probs") or []
            tk = x.get("top_k") or []
            if len(fused) != 10 or len(tk) != 8:
                continue
            try:
                fv = [float(v) for v in fused]
                tki = [int(v) for v in tk]
            except (TypeError, ValueError):
                continue
            want = stable_top8(fv)
            if tki != want and not _valid_selection(fv, tki):
                out.append(
                    {
                        "period": str(per),
                        "position": pos,
                        "old_top_k": tki,
                        "new_top_k": want,
                        "old_hit_top8": (
                            int(int(((rec or {}).get("actual") or {}).get(pos, -1)) in tki)
                            if (rec or {}).get("actual")
                            else None
                        ),
                        "new_hit_top8": (
                            int(int(((rec or {}).get("actual") or {}).get(pos, -1)) in want)
                            if (rec or {}).get("actual")
                            else None
                        ),
                    }
                )
    return out


def apply_repairs(archive: dict, mismatches: list[dict]) -> list[dict]:
    applied: list[dict] = []
    for m in mismatches:
        rec = archive.get(m["period"])
        if not isinstance(rec, dict):
            continue
        x = (rec.get("predictions") or {}).get(m["position"])
        if not isinstance(x, dict):
            continue
        fused = [float(v) for v in x.get("fused_probs")]
        new_tk = m["new_top_k"]
        old_tk = list(x.get("top_k") or [])
        x["top_k_delivered"] = old_tk
        x["top_k"] = new_tk
        x["probabilities"] = [round(round(fused[i], 5), 4) for i in new_tk]
        x["field_consistency"] = "repaired"
        event = {
            "repaired_at": datetime.now().isoformat(timespec="seconds"),
            "position": m["position"],
            "old_top_k": old_tk,
            "new_top_k": new_tk,
            "reason": "fused_probs 事实源派生（2026-12-28 观测审计 P0）",
        }
        # 已对账记录：按新 top_k 重算该位置 hits，并留修复事件
        actual = (rec.get("actual") or {}).get(m["position"])
        if rec.get("reconciled") and actual is not None:
            av = int(actual)
            old_hits = (rec.get("hits") or {}).get(m["position"])
            new_hits = {
                "top8": int(av in new_tk[:8]),
                "top5": int(av in new_tk[:5]),
                "top3": int(av in new_tk[:3]),
            }
            rec.setdefault("hits", {})[m["position"]] = new_hits
            event["old_hits"] = old_hits
            event["new_hits"] = new_hits
        rec.setdefault("field_repair", []).append(event)
        applied.append({**m, "event": event})
    return applied


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="归档 top_k/fused_probs 字段一致性修复")
    ap.add_argument("--repo", default=str(ROOT))
    ap.add_argument("--archive", default=None)
    ap.add_argument("--period", default=None, help="只修指定期号（如 2026347）")
    ap.add_argument("--position", default=None, help="只修指定位置（如 ge）")
    ap.add_argument("--apply", action="store_true", help="实际落盘（默认 dry-run）")
    ap.add_argument("--report", default=None, help="修复报告输出路径（JSON）")
    args = ap.parse_args(argv)

    root = Path(args.repo)
    path = Path(args.archive or root / "data" / "archive" / "prediction_archive.json")
    if not path.exists():
        print(f"归档不存在: {path}", file=sys.stderr)
        return 2
    try:
        archive = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        print(f"归档解析失败: {e}", file=sys.stderr)
        return 2

    mismatches = find_mismatches(archive, args.period, args.position)
    report = {
        "schema": "pl5.archive_field_repair/1.0",
        "archive": str(path),
        "applied": bool(args.apply),
        "mismatch_count": len(mismatches),
        "mismatches": mismatches,
        "backup": None,
    }
    print(
        json.dumps(
            {
                "mismatch_count": len(mismatches),
                "applied": bool(args.apply),
                "details": mismatches[:10],
            },
            ensure_ascii=False,
        )
    )
    if not mismatches:
        if args.report:
            Path(args.report).write_text(
                json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
            )
        return 0

    if args.apply:
        backup = path.with_suffix(path.suffix + ".ocbak")
        shutil.copy2(path, backup)
        report["backup"] = str(backup)
        report["applied_items"] = apply_repairs(archive, mismatches)
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(
            json.dumps(archive, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        tmp.replace(path)
        print(f"已修复 {len(mismatches)} 项；备份: {backup}")

    if args.report:
        Path(args.report).parent.mkdir(parents=True, exist_ok=True)
        Path(args.report).write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
