#!/usr/bin/env python
"""V2b: FPR 保守性（3% vs nominal 5%）的根因定位。

现象：V2/V3b 实测 FPR ≈ 0.033，显著低于 nominal 0.05，且 p_max 的 KS 拒绝均匀性。
本脚本用**生产的内部函数**（只读调用，不改源码）在同一批 H0 数据集上比较三种 p 定义：

  p_prod = (1 + #{null >= obs}) / (1 + n_sim)      ← 生产实现（含 +1 校正、并列计入）
  p_excl = (1 + #{null >  obs}) / (1 + n_sim)      ← 并列不计入（反保守方向）
  p_mid  = (#{>} + 0.5*#{=} + 0.5) / (1 + n_sim)   ← mid-p（离散统计量的常规校正）
  tie    = #{null == obs} / n_sim                  ← 并列质量（离散统计量特有）

判读：若 p_excl/p_mid 的 FPR 接近 0.05 而 p_prod ≈ 0.033 ⇒ 保守性来自
「离散统计量 + 并列计入 + +1 校正」，属**统计量定义**的性质（不是实现错误）；
若三者都远离 0.05 ⇒ 零分布本身构造有误（import 路径级缺陷）。

用法:
  PYTHONUTF8=1 F:/PL5/venv/Scripts/python.exe \
      deliverables/engineering-assurance/qa_gate_max/v2b_pvalue_diag.py --n 400 --workers 7
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from concurrent.futures import ProcessPoolExecutor

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import common as C  # noqa: E402

SEED_DS = 480731


def _task(args: tuple) -> dict:
    """一个 H0 数据集：用生产内部函数复算 obs / null_max，并给出三种 p。"""
    ds_seed, periods, n_sim, boot_seed = args
    from src.core.adaptive import signal_gate as sg

    rng = np.random.default_rng(ds_seed)
    pairs = C.make_pairs(C.get_scores(), periods, rng)
    pos_data = sg._build_pos_data(pairs)
    cells, _pvals, _grid = sg._resolve_cells(
        pos_data, C.PROD_GRID, 50, C.BASELINE
    )
    if not cells:
        return {"ok": False}
    zs = np.asarray([sg._cell_z(k, n, C.BASELINE) for (_p, _t, n, k, _r, _pv) in cells])
    obs = float(np.max(zs))
    null = sg._max_stat_null(cells, pos_data, C.BASELINE, n_sim, boot_seed)
    n_ge = int(np.sum(null >= obs))
    n_gt = int(np.sum(null > obs))
    ties = n_ge - n_gt
    return {
        "ok": True,
        "obs": obs,
        "p_prod": (1.0 + n_ge) / (1.0 + n_sim),
        "p_excl": (1.0 + n_gt) / (1.0 + n_sim),
        "p_mid": (n_gt + 0.5 * ties + 0.5) / (1.0 + n_sim),
        "tie_frac": ties / float(n_sim),
        "n_cells": len(cells),
    }


def _fpr(rows: list[dict], key: str) -> dict:
    """某 p 定义下的 FPR + Wilson CI。"""
    k = sum(1 for r in rows if r[key] < C.ALPHA)
    n = len(rows)
    return {"rejects": k, "n": n, "fpr": k / n, "ci95": C.wilson_ci(k, n)}


def main() -> int:
    """入口。"""
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=400)
    ap.add_argument("--periods", type=int, default=207)
    ap.add_argument("--n-sim", type=int, default=C.N_SIM)
    ap.add_argument("--workers", type=int, default=7)
    ap.add_argument("--json", type=str, default="")
    a = ap.parse_args()

    t0 = time.time()
    jobs = [(SEED_DS + i, a.periods, a.n_sim, SEED_DS + 100000 + i) for i in range(a.n)]
    rows = []
    with ProcessPoolExecutor(max_workers=a.workers, initializer=C.init_worker) as ex:
        for x in ex.map(_task, jobs, chunksize=4):
            if x["ok"]:
                rows.append(x)
    print("# V2b p_max 保守性根因定位（H0，无 edge）\n")
    print(f"- 期数 {a.periods}；n_sim {a.n_sim}；{len(rows)} 个数据集；种子基准 {SEED_DS}\n")
    print("| p 值定义 | 检出 | FPR | Wilson 95% CI |")
    print("|---|---|---|---|")
    for key, label in (
        ("p_prod", "p_prod = (1+#{null≥obs})/(1+n_sim)（生产）"),
        ("p_excl", "p_excl = (1+#{null>obs})/(1+n_sim)"),
        ("p_mid", "p_mid（并列折半，标准 mid-p）"),
    ):
        s = _fpr(rows, key)
        print(f"| {label} | {s['rejects']}/{s['n']} | {s['fpr']:.4f} | "
              f"[{s['ci95'][0]:.4f}, {s['ci95'][1]:.4f}] |")
    ties = [r["tie_frac"] for r in rows]
    print(f"\n- 并列质量 mean(#{'{'}null==obs{'}'}/n_sim) = {np.mean(ties):.4f}"
          f"（中位数 {np.median(ties):.4f}，最大 {np.max(ties):.4f}）")
    print(f"- 平均格数 = {np.mean([r['n_cells'] for r in rows]):.1f}")
    print("\n判读：若 p_excl / p_mid 的 FPR ≈ 0.05 而 p_prod ≈ 0.033，则保守性来自"
          "「离散统计量的并列计入 + +1 校正」，属统计量定义的固有性质（非实现错误）；"
          "修正方向是 mid-p 或随机化 tie-break，属口径变更，需客户拍板。")
    print(f"\n_耗时 {time.time() - t0:.1f}s_")
    if a.json:
        with open(a.json, "w", encoding="utf-8") as fh:
            json.dump({
                "p_prod": _fpr(rows, "p_prod"),
                "p_excl": _fpr(rows, "p_excl"),
                "p_mid": _fpr(rows, "p_mid"),
                "tie_frac_mean": float(np.mean(ties)),
                "datasets": len(rows),
            }, fh, ensure_ascii=False, indent=1, default=str)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
