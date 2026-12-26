"""把 data.17500.cn 原始抓取（带 Chrome UA）转成只读 CSV，并与仓库既有 processed CSV 交叉校验。

输出：deliverables/radical_20261226/data/pl5_draws.csv（含 header）
      deliverables/radical_20261226/data/data_manifest.json（sha256 + 期号范围 + 重叠校验）
只写本交付目录，不触碰 data/、models/。
"""

from __future__ import annotations

import csv
import hashlib
import json
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
RAW = HERE / "data" / "pl5_asc_20261226.txt"
OUT = HERE / "data" / "pl5_draws.csv"
MANIFEST = HERE / "data" / "data_manifest.json"
REPO_CSV = HERE.parents[1] / "data" / "processed" / "pl5_processed.csv"


def parse_raw() -> list[list[str]]:
    rows: list[list[str]] = []
    seen: set[str] = set()
    for line in RAW.read_text(encoding="utf-8", errors="strict").splitlines():
        parts = line.split()
        if len(parts) < 7:
            continue
        period, date = parts[0], parts[1]
        digits = parts[2:7]
        if not period.isdigit() or len(period) != 7:
            continue
        if any(not d.isdigit() or int(d) > 9 for d in digits):
            continue
        if period in seen:
            raise SystemExit(f"重复期号：{period}")
        seen.add(period)
        rows.append([period, date, *digits])
    return rows


def main() -> None:
    rows = parse_raw()
    rows.sort(key=lambda r: r[0])
    OUT.parent.mkdir(parents=True, exist_ok=True)
    with OUT.open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh, lineterminator="\n")
        w.writerow(["period", "date", "wan", "qian", "bai", "shi", "ge"])
        w.writerows(rows)
    sha = hashlib.sha256(OUT.read_bytes()).hexdigest()

    # 与仓库 processed CSV 的重叠期校验（只读到 2026319）
    overlap_checked = 0
    mismatch: list[str] = []
    if REPO_CSV.exists():
        with REPO_CSV.open("r", encoding="utf-8") as fh:
            for row in csv.DictReader(fh):
                p = str(row.get("period", "")).strip()
                match = [r for r in rows if r[0] == p]
                if not match:
                    continue
                overlap_checked += 1
                d_disk = match[0][2:7]
                d_repo = [str(row[c]).strip() for c in ("wan", "qian", "bai", "shi", "ge")]
                if d_disk != d_repo:
                    mismatch.append(f"{p}: disk={d_disk} repo={d_repo}")

    manifest = {
        "source": "https://data.17500.cn/pl5_asc.txt (Chrome UA)",
        "raw_file": RAW.name,
        "raw_sha256": hashlib.sha256(RAW.read_bytes()).hexdigest(),
        "csv_file": OUT.name,
        "csv_sha256": sha,
        "n_draws": len(rows),
        "first_period": rows[0][0],
        "first_date": rows[0][1],
        "last_period": rows[-1][0],
        "last_date": rows[-1][1],
        "repo_overlap_checked": overlap_checked,
        "repo_overlap_mismatch": mismatch,
        "note": "只读副本；仓库 data/processed 未修改",
    }
    MANIFEST.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(manifest, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
