#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""一次性回填：为归档全量记录补写 `reconciliation` 有效性标记。

【2026-11-07】背景见 scripts/prediction_archive.py::reconciliation_validity 的 docstring：
归档同时承载「真实盘前预测」与「回溯补录」（2026070–2026189 共 120 期，
`predicted_at` 全为 2026-07-19，晚于各自开奖 22–2878h），下游消费者
（conformal / regret / drift_guard / monthly_scorecard）此前只看 `reconciled`
无法区分 ⇒ 补录期（实测 Top-8 命中率 0.8000）混进了月度统计与校准窗口。

本脚本：
* 只调用 `reconciliation_validity()`（与 reconcile_all 同一真源）给每条记录补标；
* 幂等：已有 `reconciliation` 且 `basis` 一致的记录跳过（除非 --force）；
* 经 `_save_archive()` 写回（保持归档既有序列化口径）；
* 结束后打印有效/无效/缺证三桶统计 + 受影响期号范围，供人工复核。

⛔ 只改 `reconciliation` 一个键，不动 predictions/actual/hits/预测数值。
用法：
    venv/Scripts/python.exe scripts/backfill_reconciliation_validity.py [--force]
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.prediction_archive import (  # noqa: E402
    ARCHIVE_JSON,
    RECONCILIATION_BASIS,
    _load_archive,
    _save_archive,
    reconciliation_validity,
)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--force", action="store_true", help="已有标记也强制重算")
    ap.add_argument("--dry-run", action="store_true", help="只打印统计，不写回")
    args = ap.parse_args()

    arch = _load_archive()
    if not isinstance(arch, dict) or not arch:
        print(f"❌ 归档为空或不可读: {ARCHIVE_JSON}")
        return 1

    stamped = kept = 0
    buckets = {"valid": [], "invalid": [], "unknown": []}
    for key, rec in arch.items():
        if not isinstance(rec, dict):
            continue
        existing = rec.get("reconciliation")
        if (
            isinstance(existing, dict)
            and existing.get("basis") == RECONCILIATION_BASIS
            and not args.force
        ):
            kept += 1
            verdict = existing.get("valid")
        else:
            rec["reconciliation"] = reconciliation_validity(rec)
            stamped += 1
            verdict = rec["reconciliation"].get("valid")
        if verdict is True:
            buckets["valid"].append(str(rec.get("period") or key))
        elif verdict is False:
            buckets["invalid"].append(str(rec.get("period") or key))
        else:
            buckets["unknown"].append(str(rec.get("period") or key))

    print(f"归档记录总数   : {len(arch)}")
    print(f"本次新打标     : {stamped}")
    print(f"已有标记跳过   : {kept}")
    for name in ("valid", "invalid", "unknown"):
        items = buckets[name]
        rng = f"{items[0]}–{items[-1]}" if items else "-"
        print(f"{name:8s}        : {len(items):4d}  期号范围 {rng}")
    if buckets["invalid"]:
        bad = buckets["invalid"]
        print(f"无效（回溯补录）明细: {','.join(bad[:8])}{'…' if len(bad) > 8 else ''}")

    if args.dry_run:
        print("⚠ --dry-run：未写回归档")
        return 0
    _save_archive(arch)
    print(f"✅ 已写回 {ARCHIVE_JSON}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
