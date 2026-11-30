# -*- coding: utf-8 -*-
"""零假设蒙特卡洛验伪工装（T05 / PRD R-04）—— 健康度量的误报率标定。

原理（iid-gain-test-trap 技能同源）：i.i.d. 下真效应 ≡ 0，任何"检测器"对纯
均匀随机输入的触发率应恰等于名义 α；触发率越界 = 检测器本身有偏（伪信号）。

对 ``self_learn_health.metrics.uniformity_scan`` 标定：
    H0：数字序列 i.i.d. 均匀（纯随机生成）
    重复 N=2000 → drift_any 触发率须 ∈ [α-3SE, α+3SE] = [0.0353, 0.0647]
    （SE = sqrt(α(1-α)/N)，α=0.05）

用法：
    venv/Scripts/python.exe scripts/selflearn_null_mc_harness.py [--repeats 2000]

退出码：0 = 误报率在带内（验伪通过）；2 = 越界（检测器有偏，禁准入）。
报告落盘 results/null_mc_<date>.json。
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.core.self_learn_health.metrics import uniformity_scan  # noqa: E402

ALPHA = 0.05
DIGITS_PER_REPEAT = 600  # 覆盖判定族 50/100/200/500 全部有效


def main() -> int:
    ap = argparse.ArgumentParser(description="零假设 MC 验伪（uniformity_scan 误报率标定）")
    ap.add_argument("--repeats", type=int, default=2000)
    ap.add_argument("--seed", type=int, default=20260927)
    args = ap.parse_args()

    n = args.repeats
    se = (ALPHA * (1 - ALPHA) / n) ** 0.5
    lo, hi = ALPHA - 3 * se, ALPHA + 3 * se
    rng = np.random.default_rng(args.seed)
    t0 = time.time()
    hits = 0
    for i in range(n):
        digits = rng.integers(0, 10, DIGITS_PER_REPEAT).tolist()
        if uniformity_scan(digits).get("drift_any") is True:
            hits += 1
    rate = hits / n
    in_band = lo <= rate <= hi
    report = {
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "target": "self_learn_health.metrics.uniformity_scan",
        "h0": "i.i.d. uniform digits",
        "repeats": n,
        "digits_per_repeat": DIGITS_PER_REPEAT,
        "seed": args.seed,
        "alpha": ALPHA,
        "hits": hits,
        "false_positive_rate": round(rate, 5),
        "band": [round(lo, 5), round(hi, 5)],
        "in_band": bool(in_band),
        "elapsed_s": round(time.time() - t0, 1),
    }
    out = ROOT / "results" / f"null_mc_{time.strftime('%Y%m%d')}.json"
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    print(f"[null-mc] 报告 -> {out}")
    return 0 if in_band else 2


if __name__ == "__main__":
    sys.exit(main())
