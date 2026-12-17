#!/usr/bin/env python3
"""一键复现全部实验。

用法（在仓库根目录）:
    python research/innovation_2026-12-17/pl5_research/run_all.py

依序执行 exp1→exp5，日志写入 logs/，结果写入 results/，图写入 figures/，
最后生成 results/manifest.json（含环境、种子、git 提交与文件清单）。
"""

from __future__ import annotations

import hashlib
import json
import platform
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

EXPERIMENTS = [
    ("exp1_draw_channel", "抽签通道: 边际偏置 / 边缘上限 / 独立性 / 滚动样本外 / 功效"),
    ("exp1b_anomaly_audit", "候选异常审计: 窗口频率→下一期数字的方向性效应与 look-elsewhere 校正"),
    ("exp2_crowd_channel", "人群通道: 人气场 Poisson 回归与样本外检验"),
    ("exp3_selection_optimism", "选择乐观偏差与多重比较护栏"),
    ("exp4_kelly_growth", "固定奖 vs 池式派奖的经济价值分离"),
    ("exp5_theory_checks", "理论主张的数值核验(T2/T3/T4)"),
]


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()[:16]


def main() -> None:
    results = {}
    t_all = time.time()
    for name, desc in EXPERIMENTS:
        t0 = time.time()
        print(f"\n=== {name}: {desc} ===", flush=True)
        proc = subprocess.run([sys.executable, "-m", f"pl5_research.{name}"], cwd=str(ROOT),
                              capture_output=True, text=True)
        dt = time.time() - t0
        if proc.returncode != 0:
            print(proc.stdout[-3000:])
            print(proc.stderr[-3000:])
            raise SystemExit(f"{name} 失败 (exit={proc.returncode})")
        results[name] = {"description": desc, "seconds": round(dt, 1), "ok": True}
        print(f"--- {name} 完成，用时 {dt:.1f}s", flush=True)

    files = sorted([p for p in (ROOT / "results").glob("*") if p.is_file() and p.name != "manifest.json"])
    figs = sorted((ROOT / "figures").glob("*.png"))
    logs = sorted((ROOT / "logs").glob("*.log"))
    import numpy as np
    import pandas as pd
    import scipy

    manifest = {
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "total_seconds": round(time.time() - t_all, 1),
        "python": sys.version,
        "platform": platform.platform(),
        "packages": {"numpy": np.__version__, "pandas": pd.__version__, "scipy": scipy.__version__},
        "seed": json.loads((ROOT / "config.json").read_text(encoding="utf-8"))["seed"],
        "data_file": "data/raw/pl5_history.txt",
        "data_sha256_16": sha256(Path(__file__).resolve().parents[3] / "data/raw/pl5_history.txt"),
        "experiments": results,
        "result_files": [{"name": p.name, "bytes": p.stat().st_size} for p in files],
        "figures": [p.name for p in figs],
        "logs": [p.name for p in logs],
    }
    out = ROOT / "results" / "manifest.json"
    out.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n全部完成，用时 {manifest['total_seconds']}s；manifest → {out}")


if __name__ == "__main__":
    main()
