#!/usr/bin/env python
"""建立/同步 prospective lockbox（未来期号）。

用法::

    python scripts/experiments/build_prospective_lockbox.py --start-period 2026303
    python scripts/experiments/build_prospective_lockbox.py --sync

产物::

    experiments/lockbox/prospective_20261113.json

状态：
* ``open``：累计期数 < min_periods_for_eval；
* ``ready_for_eval``：累计期数 >= min_periods_for_eval，可运行
  ``run_prospective_lockbox_eval.py``。

本脚本只读 processed、只写 lockbox 文件，不改变生产状态。
"""

from __future__ import annotations

import argparse
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.core.utils.atomic_io import atomic_write_json  # noqa: E402

DEFAULT_OUT = ROOT / "experiments" / "lockbox" / "prospective_20261113.json"
DEFAULT_PROCESSED = ROOT / "data" / "processed" / "pl5_processed.csv"


def _load_processed_periods(path: Path) -> list[int]:
    import pandas as pd

    df = pd.read_csv(path, usecols=["period"])
    values = pd.to_numeric(df["period"], errors="coerce").dropna().astype("int64")
    return sorted({int(x) for x in values.tolist()})


def _load_existing(path: Path) -> dict:
    import json

    if not path.exists():
        return {}
    raw = json.loads(path.read_text(encoding="utf-8"))
    return raw if isinstance(raw, dict) else {}


def build(
    start_period: int,
    min_periods: int = 30,
    processed_path: Path = DEFAULT_PROCESSED,
    existing: dict | None = None,
    sync: bool = False,
) -> dict:
    """构造 prospective lockbox 字典。"""
    if start_period <= 0:
        raise ValueError(f"start_period 必须为正，实际={start_period}")
    if min_periods <= 0:
        raise ValueError(f"min_periods 必须为正，实际={min_periods}")
    base = dict(existing or {})
    periods = [int(x) for x in base.get("periods", [])]
    if sync:
        all_periods = _load_processed_periods(processed_path)
        periods = [p for p in all_periods if p >= int(start_period)]
    periods = sorted(set(periods))
    status = "ready_for_eval" if len(periods) >= min_periods else "open"
    return {
        "schema": "pl5.lockbox.prospective/1.0",
        "created_at": base.get("created_at")
        or datetime.now().astimezone().isoformat(),
        "updated_at": datetime.now().astimezone().isoformat(),
        "start_period": int(start_period),
        "min_periods_for_eval": int(min_periods),
        "n_periods": len(periods),
        "periods": periods,
        "status": status,
        "source_processed": str(processed_path.relative_to(ROOT))
        if processed_path.is_relative_to(ROOT)
        else str(processed_path),
        "note": (
            "Prospective lockbox：start_period 之后的未来期号；只用于最终验收。"
            " 调参/特征选择/模型选择不得读取；评估入口 run_prospective_lockbox_eval.py。"
        ),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="建立/同步 PL5 prospective lockbox")
    parser.add_argument("--start-period", type=int, default=2026303)
    parser.add_argument("--min-periods", type=int, default=30)
    parser.add_argument("--processed", type=Path, default=DEFAULT_PROCESSED)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--sync", action="store_true", help="从 processed 同步已开奖期号")
    args = parser.parse_args(argv)

    existing = _load_existing(args.out)
    data = build(
        start_period=args.start_period,
        min_periods=args.min_periods,
        processed_path=args.processed,
        existing=existing,
        sync=args.sync,
    )
    atomic_write_json(args.out, data)
    print(
        f"[prospective] status={data['status']} n={data['n_periods']} "
        f"start={data['start_period']} -> {args.out}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
