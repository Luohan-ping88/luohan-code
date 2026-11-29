#!/usr/bin/env python
"""V2: H0 下的 FPR 独立复测（换种子）+ p_max 均匀性 KS + legacy 口径 FPR。

DGP: score = 真实历史信号分有放回重采样；hit ~ Bernoulli(0.8)，与 score 独立（严格 H0）。
期数 = 207（生产现状）。alpha = 0.05，n_sim = 2000。

种子（**与工程师不同**）：
  数据集种子基准 SEED_DS = 771013（逐集 +i）
  bootstrap 种子基准 SEED_BOOT = 550117（逐集 +i）—— 变化 bootstrap 种子可避免
  p_max 的下限离散化在固定种子下系统性重合。
  另跑一组固定 bootstrap 种子 = 20260814（生产配置种子）作敏感性对照。

判据: 新门 FPR 的 Wilson 95% CI 覆盖 0.05。

用法:
  PYTHONUTF8=1 F:/PL5/venv/Scripts/python.exe \
      deliverables/engineering-assurance/qa_gate_max/v2_fpr.py --n 600 --workers 6
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from concurrent.futures import ProcessPoolExecutor

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common as C  # noqa: E402

SEED_DS = 771013
SEED_BOOT = 550117
PROD_BOOT_SEED = 20260814  # 生产配置里的 permutation.seed（敏感性对照用）


def run_block(n: int, n_periods: int, seed_ds: int, seed_boot: int, fix_boot: bool,
              n_sim: int, workers: int) -> dict:
    """跑一批 H0 数据集（进程池）。"""
    jobs = [
        (seed_ds + i, n_periods, None, seed_boot if fix_boot else seed_boot + i, n_sim)
        for i in range(n)
    ]
    out = []
    with ProcessPoolExecutor(max_workers=workers, initializer=C.init_worker) as ex:
        for r in ex.map(C.task_h0, jobs, chunksize=4):
            out.append(r)
    return summarize(out, n)


def summarize(rows: list[dict], n_requested: int) -> dict:
    """统计 FPR / Wilson CI / KS / p_max 均值。"""
    k_max = sum(1 for r in rows if r["max_edge"])
    k_leg = sum(1 for r in rows if r["legacy_edge"])
    ps = [float(r["p_max"]) for r in rows if r["p_max"] is not None]
    return {
        "datasets": len(rows),
        "n_requested": n_requested,
        "max": {
            "rejects": k_max,
            "fpr": k_max / len(rows),
            "ci95": C.wilson_ci(k_max, len(rows)),
        },
        "legacy": {
            "rejects": k_leg,
            "fpr": k_leg / len(rows),
            "ci95": C.wilson_ci(k_leg, len(rows)),
        },
        "p_max_mean": float(np.mean(ps)),
        "p_max_median": float(np.median(ps)),
        "ks_uniform": C.ks_uniform(ps),
        "n_cells_mean": float(np.mean([r["n_cells"] for r in rows])),
        "mde_pp_mean": float(np.mean([r["mde_pp"] for r in rows if r["mde_pp"]])),
        "mde_basis_n_mean": float(np.mean([r["mde_basis_n"] for r in rows if r["mde_basis_n"]])),
        "p_max_lt_05_frac": sum(1 for p in ps if p < 0.05) / len(ps),
        "p_max_ge_05_and_lt_10_frac": sum(1 for p in ps if 0.05 <= p < 0.10) / len(ps),
    }


def main() -> int:
    """入口。"""
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=600)
    ap.add_argument("--n-fixed", type=int, default=300, help="固定生产 bootstrap 种子的对照集大小")
    ap.add_argument("--periods", type=int, default=207)
    ap.add_argument("--n-sim", type=int, default=C.N_SIM)
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--json", type=str, default="")
    a = ap.parse_args()

    t0 = time.time()
    print("# V2 H0 FPR 独立复测\n")
    print(f"- 期数 = {a.periods}；alpha = {C.ALPHA}；n_sim = {a.n_sim}；baseline = {C.BASELINE}")
    print(f"- 数据集种子 {SEED_DS}..{SEED_DS + a.n - 1}；bootstrap 种子 {SEED_BOOT}..（逐集递增）")
    print("- DGP：score=真实信号分有放回重采样；hit~Bernoulli(0.8)，与 score 独立\n")

    res_a = run_block(a.n, a.periods, SEED_DS, SEED_BOOT, False, a.n_sim, a.workers)
    print(f"[A] 变化 bootstrap 种子（{res_a['datasets']} 集）")
    print("| 口径 | 检出/总数 | FPR | Wilson 95% CI | 判据 |")
    print("|---|---|---|---|---|")
    for mode, label in (("max", "新门 max-statistic"), ("legacy", "legacy 双门")):
        r = res_a[mode]
        print(f"| {label} | {r['rejects']}/{res_a['datasets']} | {r['fpr']:.4f} | "
              f"[{r['ci95'][0]:.4f}, {r['ci95'][1]:.4f}] | "
              f"{'覆盖 0.05' if r['ci95'][0] <= 0.05 <= r['ci95'][1] else '未覆盖 0.05'} |")
    ks = res_a["ks_uniform"]
    print(f"\n- p_max 均值 = {res_a['p_max_mean']:.4f}（H0 应 ≈0.5）；中位数 = {res_a['p_max_median']:.4f}")
    print(f"- p_max < 0.05 比例 = {res_a['p_max_lt_05_frac']:.4f}；[0.05,0.10) 比例 = {res_a['p_max_ge_05_and_lt_10_frac']:.4f}")
    print(f"- KS(U(0,1)) D = {ks['D']:.4f}, p = {ks['p_value']}, n = {ks['n']}")
    print(f"- 平均格数 = {res_a['n_cells_mean']:.1f}；平均 mde_pp = {res_a['mde_pp_mean']:.2f}"
          f"（n_ref 均值 {res_a['mde_basis_n_mean']:.1f}）")

    res_b = run_block(a.n_fixed, a.periods, SEED_DS + 500000, PROD_BOOT_SEED, True, a.n_sim, a.workers)
    print(f"\n[B] 固定生产 bootstrap 种子 {PROD_BOOT_SEED}（{res_b['datasets']} 集，敏感性对照）")
    print("| 口径 | 检出/总数 | FPR | Wilson 95% CI |")
    print("|---|---|---|---|")
    for mode, label in (("max", "新门 max-statistic"), ("legacy", "legacy 双门")):
        r = res_b[mode]
        print(f"| {label} | {r['rejects']}/{res_b['datasets']} | {r['fpr']:.4f} | "
              f"[{r['ci95'][0]:.4f}, {r['ci95'][1]:.4f}] |")
    print(f"- p_max 均值 = {res_b['p_max_mean']:.4f}；KS D = {res_b['ks_uniform']['D']:.4f}, "
          f"p = {res_b['ks_uniform']['p_value']}")

    cov = res_a["max"]["ci95"][0] <= 0.05 <= res_a["max"]["ci95"][1]
    leg_ok = res_a["legacy"]["ci95"][0] <= 0.01 <= res_a["legacy"]["ci95"][1]
    verdict = "PASS" if cov else "FAIL"
    print(f"\n**V2 结论（新门 FPR CI 覆盖 0.05）: {verdict}**")
    print(f"**legacy FPR ≈0.01: {'符合' if leg_ok else '偏离'}**"
          f"（{res_a['legacy']['rejects']}/{res_a['datasets']}，CI [{res_a['legacy']['ci95'][0]:.4f}, {res_a['legacy']['ci95'][1]:.4f}]）")
    print(f"_耗时 {time.time() - t0:.1f}s_")
    if a.json:
        with open(a.json, "w", encoding="utf-8") as fh:
            json.dump({"varying_boot_seed": res_a, "fixed_prod_seed": res_b}, fh,
                      ensure_ascii=False, indent=1, default=str)
    return 0 if cov else 1


if __name__ == "__main__":
    raise SystemExit(main())
