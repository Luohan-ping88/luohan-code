#!/usr/bin/env python3
"""归档一致性与连续性只读审计（2026-12-28 观测审计 P0）。

检查两类问题：

1. **字段一致性**：每个位置 ``top_k`` 必须是 ``argsort(-fused_probs)[:8]`` 的合法
   选择（并列容差 1e-9）；``probabilities`` 应等于 ``round(fused_probs[top_k],4)``。
   生产 2026347/ge（实际开奖 5）就是非并列失配，会把命中记成 miss。
2. **期号连续性**：以 ``data/processed`` 末行期号为上界（冷启动无最新预测也生效），
   报告尾部缺口与内部空洞。

只读：不修改归档、不写生产产物（``--json-out``/``--csv-out`` 由调用方指定）。
退出码：0=通过；1=发现非并列字段失配或尾部断号；2=输入异常。

用法::

    python scripts/audit_archive_consistency.py \
        --json-out /tmp/archive_audit.json --csv-out /tmp/archive_audit.csv
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

PERIODS = ("wan", "qian", "bai", "shi", "ge")
TIE_EPS = 1e-9
ROUND_TOL = 1.5e-4
# 与 tests/unit/test_o59_archive_field_consistency.py 对齐：逐条登记的历史豁免
CONSISTENT_FROM_PERIOD = 2026224
EXEMPT_PERIODS = {
    "2026222": "历史血缘失配（probabilities 与 fused 来自不同批次，max 2.56e-2）",
    "2026223": "历史血缘失配（同上，max 2.43e-2）",
}


def _load_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def _processed_max(path: Path) -> int | None:
    if not path.exists():
        return None
    last = ""
    try:
        with path.open("r", encoding="utf-8", errors="ignore") as fh:
            for line in fh:
                if line.strip():
                    last = line.strip()
    except OSError:
        return None
    if not last:
        return None
    head = last.split(",")[0].strip()
    try:
        return int(head)
    except ValueError:
        return None


def _is_top8_ok(fused: list[float], top_k: list[int]) -> bool:
    if len(fused) != 10 or len(top_k) != 8 or len(set(top_k)) != 8:
        return False
    want = sorted(range(10), key=lambda i: (-fused[i], i))[:8]
    if set(top_k) != set(want):
        return False
    if min(fused[top_k[i]] - fused[top_k[i + 1]] for i in range(7)) < -TIE_EPS:
        return False
    outside = [j for j in range(10) if j not in set(top_k)]
    if outside and max(fused[j] for j in outside) - min(fused[j] for j in top_k) > TIE_EPS:
        return False
    return True


def scan_fields(archive: dict) -> list[dict]:
    bad: list[dict] = []
    for period, rec in sorted(
        archive.items(), key=lambda kv: int(kv[0]) if str(kv[0]).isdigit() else -1
    ):
        if not str(period).isdigit() or int(period) < CONSISTENT_FROM_PERIOD:
            continue
        if str(period) in EXEMPT_PERIODS:
            continue
        preds = (rec or {}).get("predictions") or {}
        for pos in PERIODS:
            x = preds.get(pos) or {}
            fused = x.get("fused_probs") or []
            if len(fused) != 10:
                continue  # 旧期次无完整分布：不可校验
            try:
                fv = [float(v) for v in fused]
                tk = [int(v) for v in (x.get("top_k") or [])]
            except (TypeError, ValueError):
                bad.append({"period": period, "position": pos, "error": "non_numeric"})
                continue
            if not _is_top8_ok(fv, tk):
                want = sorted(range(10), key=lambda i: (-fv[i], i))[:8]
                bad.append(
                    {
                        "period": period,
                        "position": pos,
                        "error": "top_k_not_derived_from_fused",
                        "top_k": tk,
                        "fused_argsort_top8": want,
                        "actual": ((rec or {}).get("actual") or {}).get(pos),
                    }
                )
                continue
            probs = x.get("probabilities") or []
            if len(probs) != len(tk):
                bad.append(
                    {
                        "period": period,
                        "position": pos,
                        "error": "probabilities_len_mismatch",
                    }
                )
                continue
            diff = max(
                (abs(float(p) - round(fv[d], 4)) for p, d in zip(probs, tk)),
                default=0.0,
            )
            if diff > ROUND_TOL:
                bad.append(
                    {
                        "period": period,
                        "position": pos,
                        "error": "probabilities_not_rounded_fused",
                        "max_abs_diff": round(diff, 8),
                    }
                )
    return bad


def gap_report(archive: dict, processed_max: int | None) -> dict:
    periods = sorted({int(k) for k in archive if str(k).isdigit()})
    if not periods:
        return {"ok": False, "reason": "归档为空", "missing": []}
    present = set(periods)
    archive_min, archive_max = periods[0], periods[-1]
    upper = processed_max if processed_max is not None else archive_max
    tail_missing = [p for p in range(archive_max + 1, upper + 1) if p not in present]
    internal_missing = [p for p in range(archive_min, archive_max) if p not in present]
    return {
        "ok": not tail_missing,
        "archive_entries": len(periods),
        "archive_min": archive_min,
        "archive_max": archive_max,
        "processed_max": processed_max,
        "tail_upper_bound": upper,
        "tail_missing_count": len(tail_missing),
        "tail_missing": tail_missing,
        "internal_missing_count": len(internal_missing),
        "internal_missing": internal_missing,
    }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="归档字段一致性 + 期号连续性只读审计")
    ap.add_argument("--repo", default=str(ROOT), help="仓库根目录（默认本仓库）")
    ap.add_argument("--archive", default=None, help="归档 JSON 路径（默认 data/archive/...）")
    ap.add_argument("--processed", default=None, help="processed CSV 路径")
    ap.add_argument("--json-out", default=None)
    ap.add_argument("--csv-out", default=None)
    ap.add_argument(
        "--allow-tail-gap",
        action="store_true",
        help="尾部断号只报告不判失败（默认失败）",
    )
    args = ap.parse_args(argv)

    root = Path(args.repo)
    archive_path = Path(args.archive or root / "data" / "archive" / "prediction_archive.json")
    processed_path = Path(args.processed or root / "data" / "processed" / "pl5_processed.csv")
    if not archive_path.exists():
        print(f"归档不存在: {archive_path}", file=sys.stderr)
        return 2

    try:
        archive = _load_json(archive_path)
    except (OSError, ValueError) as e:
        print(f"归档解析失败: {e}", file=sys.stderr)
        return 2

    fields = scan_fields(archive)
    gaps = gap_report(archive, _processed_max(processed_path))
    report = {
        "schema": "pl5.archive_consistency_audit/1.0",
        "archive": str(archive_path),
        "processed_max": gaps.get("processed_max"),
        "field_mismatches": len(fields),
        "field_details": fields,
        "continuity": gaps,
        "ok": (not fields) and (gaps.get("ok") or args.allow_tail_gap),
    }

    print(
        json.dumps(
            {
                "ok": report["ok"],
                "archive_entries": gaps.get("archive_entries"),
                "archive_max": gaps.get("archive_max"),
                "processed_max": gaps.get("processed_max"),
                "field_mismatches": len(fields),
                "tail_missing": gaps.get("tail_missing_count"),
                "internal_missing": gaps.get("internal_missing_count"),
            },
            ensure_ascii=False,
        )
    )

    if args.json_out:
        Path(args.json_out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.json_out).write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    if args.csv_out:
        Path(args.csv_out).parent.mkdir(parents=True, exist_ok=True)
        with Path(args.csv_out).open("w", encoding="utf-8", newline="") as fh:
            w = csv.DictWriter(
                fh,
                fieldnames=["period", "position", "error", "top_k",
                            "fused_argsort_top8", "actual", "max_abs_diff"],
            )
            w.writeheader()
            for row in fields:
                w.writerow({k: row.get(k) for k in w.fieldnames})

    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
