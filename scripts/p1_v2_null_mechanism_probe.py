# -*- coding: utf-8 -*-
"""诊断（非假设检验）：v2 置换零分布为什么是正的？

观测事实：p1-prereg-v2-multifold 的置换零分布均值 = +0.00318（SE≈0.00028，偏离 0 约 11 SE），
即「中带条件 + 回补规则」在**打乱期序后**仍系统性优于静态边际基准。

本脚本不检验任何效应，只做机制归因：把同一条管线喂三组**零结构（i.i.d.）** 数据——
  A. 严格均匀（每位数字 p=0.1，位置间独立）
  B. 非均匀（采用全历史实测边际分布，位置间独立）
  C. 行自助（整行**有放回**重抽真实行：保留行内联合结构，打破「多重集固定」约束）
三组与「置换（整行**无放回**打乱）」的差别可定位正零均值的来源：
  - C≈+0.0032 ⇒ 来源是**行内联合结构**（真实行不是独立边际的乘积）
  - C≈-0.0013 ⇒ 来源是置换**无放回导致的多重集固定**约束（即零分布本身有偏）
  - 三者皆≈0 ⇒ 置换零均值为其它原因，需再查

用法：F:/PL5/venv/Scripts/python.exe scripts/p1_v2_null_mechanism_probe.py [--reps 20]
"""
from __future__ import annotations

import argparse
import importlib.util
import sys
from pathlib import Path

import numpy as np

ROOT = Path(r"F:/PL5")
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _load_v2():
    spec = importlib.util.spec_from_file_location(
        "p1_prereg_v2_multifold", ROOT / "scripts" / "p1_prereg_v2_multifold.py"
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--reps", type=int, default=20)
    ap.add_argument("--seed", type=int, default=20261001)
    args = ap.parse_args()

    v2 = _load_v2()
    _, digits = v2.load_history()
    T, NPOS = digits.shape

    # 实测边际分布（跨 5 个位置合并）
    counts = np.bincount(digits.ravel(), minlength=10).astype(np.float64)
    emp = counts / counts.sum()

    rng = np.random.default_rng(args.seed)
    res = {"uniform": [], "empirical": [], "boot_rows": []}
    for r in range(args.reps):
        # A. 严格均匀，位置间独立
        Y = rng.choice(10, size=(T, NPOS), p=np.full(10, 0.1)).astype(np.int64)
        res["uniform"].append(float(np.concatenate(v2.compute(Y)["bands"]["mid"]).mean()))
        # B. 实测边际，位置间独立
        Y = rng.choice(10, size=(T, NPOS), p=emp).astype(np.int64)
        res["empirical"].append(float(np.concatenate(v2.compute(Y)["bands"]["mid"]).mean()))
        # C. 整行有放回重抽（保留行内联合结构）
        idx = rng.integers(0, T, size=T)
        res["boot_rows"].append(
            float(np.concatenate(v2.compute(digits[idx])["bands"]["mid"]).mean())
        )
    print(f"reps={args.reps}  置换零分布（v2 实测，R=200）mean=+0.00318 sd=0.00396")
    print("-" * 74)
    for name in ("uniform", "empirical", "boot_rows"):
        arr = np.asarray(res[name])
        se = arr.std(ddof=1) / np.sqrt(len(arr))
        gap = arr.mean() - 0.00318
        gse = float(np.hypot(se, 0.00396 / np.sqrt(200)))
        print(
            f"[{name:<9}] Δ_mid mean={arr.mean():+.5f} sd={arr.std(ddof=1):.5f} "
            f"se={se:.5f}  与置换零均值之差={gap:+.5f} ({gap / gse:+.1f}σ)"
        )

    print()
    print("实测边际分布（%）: " + " ".join(f"{i}:{p*100:.3f}" for i, p in enumerate(emp)))
    print("参照：全历史 38680 个数字 χ²=22.01 > 临界 16.919（拒绝严格均匀）")
    print()
    print("判读：")
    print("  C(boot_rows)≈+0.00318 ⇒ 正零均值来自「行内联合结构」")
    print("  C≈-0.0013（与 A/B 同） ⇒ 正零均值来自置换「多重集固定」约束 ⇒ 零分布本身有偏")
    return 0


if __name__ == "__main__":
    sys.exit(main())
