#!/usr/bin/env python3
"""契约状态修复 CLI（2026-12-28 二次修复）。

用途：F: 的 ``models/feature_versions/latest.json`` 与 ``v*.json`` 历史污染为 50
时，一键：

1. 隔离污染版本到 ``models/feature_versions/quarantine/`` 并登记
   ``pollution_registry.json``；
2. 把 ``models|logs/best_feature_config.json`` 修复为契约 171（``.ocbak`` 备份）。

默认 dry-run（只报告污染与当前契约），``--apply`` 才落盘。

用法::

    python scripts/repair_contract_state.py
    python scripts/repair_contract_state.py --apply --json-out logs/contract_repair.json
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.core.features import contract_guard as cg  # noqa: E402


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="特征契约状态修复（污染版本隔离 + 171 修复）")
    ap.add_argument("--repo", default=str(ROOT))
    ap.add_argument("--apply", action="store_true", help="实际落盘（默认 dry-run）")
    ap.add_argument("--json-out", default=None)
    args = ap.parse_args(argv)

    root = Path(args.repo)
    models_dir = root / "models"
    logs_dir = root / "logs"
    pollution = cg.version_pollution_report(models_dir)
    current = cg.resolve_contract_config(models_dir)
    payload = {
        "schema": "pl5.contract_repair_cli/1.0",
        "repo": str(root),
        "dry_run": not args.apply,
        "contract_target": cg.contract_target_count(models_dir),
        "current": current,
        "pollution_count": len(pollution),
        "pollution": pollution,
    }
    if args.apply:
        payload["result"] = cg.repair_contract_state(
            models_dir=models_dir, logs_dir=logs_dir, reason="cli_repair"
        )
        payload["after"] = cg.read_best_config(models_dir)
        payload["remaining_pollution"] = cg.version_pollution_report(models_dir)

    print(
        json.dumps(
            {
                "contract_target": payload["contract_target"],
                "current_select_top": current.get("select_top"),
                "version_ignored": current.get("version_ignored"),
                "pollution_count": len(pollution),
                "dry_run": payload["dry_run"],
                "repaired": (payload.get("result") or {}).get("repaired"),
                "quarantined": len((payload.get("result") or {}).get("quarantined") or []),
            },
            ensure_ascii=False,
        )
    )
    if args.json_out:
        p = Path(args.json_out)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
