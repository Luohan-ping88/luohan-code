#!/usr/bin/env python3
"""训练/校准层拟合入口：从归档（唯一预测事实源）拟合 λ/T 并落盘 active。

用法::

    python scripts/fit_calibration_layer.py --dry-run
    python scripts/fit_calibration_layer.py --online

输出：``models/calibration/active.json``（覆盖前 .ocbak）；NO_SKILL 时同时写
``models/calibration/no_skill_registry.json``。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.core.models import calibration_layer as cl  # noqa: E402


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="拟合校准层（均匀收缩 + 温度）")
    ap.add_argument("--repo", default=str(ROOT))
    ap.add_argument("--archive", default=None)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--online", action="store_true", help="并入上一版 active 做慢更新")
    ap.add_argument("--json-out", default=None)
    args = ap.parse_args(argv)

    root = Path(args.repo)
    archive_path = Path(args.archive or root / "data" / "archive" / "prediction_archive.json")
    if not archive_path.exists():
        print(f"归档不存在: {archive_path}", file=sys.stderr)
        return 2
    archive = json.loads(archive_path.read_text(encoding="utf-8"))
    payload = cl.fit_from_archive(archive)
    if args.online and not args.dry_run:
        proba, y, _ = cl.pairs_from_archive(archive)
        prev = cl.load_active()
        if prev and proba.shape[0]:
            payload = cl.online_update(prev, proba, y)
    if not args.dry_run:
        cl.save_active(payload)
    print(
        json.dumps(
            {
                "skill": payload.get("skill"),
                "n_observations": payload.get("n_observations"),
                "period_range": payload.get("period_range"),
                "lambda": payload.get("lambda"),
                "temperature": payload.get("temperature"),
                "metrics": payload.get("metrics"),
                "written": not args.dry_run,
            },
            ensure_ascii=False,
        )
    )
    if args.json_out:
        Path(args.json_out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.json_out).write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
