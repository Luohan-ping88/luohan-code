#!/usr/bin/env python
"""冻结 lockbox：把最近 N 个期号封存为只用于最终验收的样本。

用法::

    python scripts/experiments/freeze_lockbox.py --periods 500
    python scripts/experiments/freeze_lockbox.py --periods 500 --dry-run

产物::

    experiments/lockbox/lockbox_<timestamp>.json
    experiments/lockbox/latest.json

注意：本脚本只读 ``data/processed/pl5_processed.csv``，只写 ``experiments/lockbox/``；
不修改任何生产状态、模型或主链配置。
"""

from __future__ import annotations

import argparse
import hashlib
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.core.utils.atomic_io import atomic_write_json  # noqa: E402

DEFAULT_SOURCE = ROOT / "data" / "processed" / "pl5_processed.csv"
DEFAULT_OUT_DIR = ROOT / "experiments" / "lockbox"


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def build_lockbox(source: Path, n_periods: int) -> dict:
    """从 processed CSV 取最近 N 个唯一期号，构造 lockbox 字典。"""
    import pandas as pd

    if not source.exists():
        raise FileNotFoundError(f"数据源不存在: {source}")
    df = pd.read_csv(source, usecols=["period"])
    if df.empty:
        raise ValueError(f"数据源为空: {source}")
    periods = pd.to_numeric(df["period"], errors="coerce").dropna().astype("int64")
    unique = sorted({int(p) for p in periods.tolist()})
    if len(unique) < n_periods:
        raise ValueError(f"唯一期号数 {len(unique)} < 请求的 {n_periods}")
    selected = unique[-n_periods:]
    return {
        "schema": "pl5.lockbox/1.0",
        "created_at": datetime.now().astimezone().isoformat(),
        "source": str(source.relative_to(ROOT)) if source.is_relative_to(ROOT) else str(source),
        "source_sha256": _sha256(source),
        "n_periods": len(selected),
        "period_start": int(selected[0]),
        "period_end": int(selected[-1]),
        "periods": selected,
        "note": (
            "Lockbox：只用于最终验收；调参/特征选择/模型选择/阈值调整不得读取。"
            " 训练入口应调用 src.core.evaluation.lockbox.assert_unlocked。"
        ),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="冻结 PL5 lockbox")
    parser.add_argument("--periods", type=int, default=500, help="封存最近 N 个期号（默认 500）")
    parser.add_argument("--source", type=Path, default=DEFAULT_SOURCE, help="processed CSV 路径")
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR, help="输出目录")
    parser.add_argument("--dry-run", action="store_true", help="只打印，不写文件")
    args = parser.parse_args(argv)

    if args.periods <= 0:
        parser.error("--periods 必须为正整数")

    lockbox = build_lockbox(args.source, args.periods)
    print(
        f"[lockbox] {lockbox['n_periods']} 期 "
        f"{lockbox['period_start']}..{lockbox['period_end']} "
        f"source_sha256={lockbox['source_sha256'][:12]}"
    )
    if args.dry_run:
        print("[lockbox] dry-run：未写文件")
        return 0

    out_dir = args.out_dir
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    out_path = out_dir / f"lockbox_{stamp}.json"
    atomic_write_json(out_path, lockbox)
    atomic_write_json(out_dir / "latest.json", lockbox)
    print(f"[lockbox] 已写入 {out_path}")
    print(f"[lockbox] 已更新 {out_dir / 'latest.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
