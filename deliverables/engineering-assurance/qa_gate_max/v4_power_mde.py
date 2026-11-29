#!/usr/bin/env python
"""V4: 功效与 MDE 独立复核。

A. 600 期、单位置（wan）5pp 偏移，300 集：新门 power（工程师报 0.28）+ legacy 对照。
B. 207 期，Δ ∈ {5, 8, 10, 12, 13} pp，300 集/Δ：反解 80% 功效点（工程师报 12.80pp）。
C. 解析式核对：从结果读 ``mde_basis_n``（生产实现自报的 n_ref），
   用 (z_.95 + z_.8)*sqrt(p0(1-p0)/n) 复算 MDE，与实测 80% 功效点比对；
   若 |差异| > 30% 判 FAIL。

解析式在**单格**样本量 n 下是「无多重性代价」的乐观下限；本脚本额外给出
「单格满样本对照」（grid=[-inf]、只 1 个位置 ⇒ 1 格、n=期数）以隔离
差异来源（阈值子集化 vs max 多重性 vs 实现错误）。

用法:
  PYTHONUTF8=1 F:/PL5/venv/Scripts/python.exe \
      deliverables/engineering-assurance/qa_gate_max/v4_power_mde.py --n 300 --workers 7
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
import time
from concurrent.futures import ProcessPoolExecutor

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common as C  # noqa: E402

SEED_DS = 640219  # 本项专用种子基准（与 V2/V3/工程师均不同）
Z_A, Z_B = C.sg.Z_ALPHA_ONE_SIDED_05, C.sg.Z_POWER_80


def analytic_mde_pp(n: float) -> float:
    """解析式单格 MDE（pp，单侧 α=0.05、80% 功效）—— 独立重写的公式。"""
    return (Z_A + Z_B) * math.sqrt(C.BASELINE * (1 - C.BASELINE) / float(n)) * 100.0


def _task_power(args: tuple) -> dict:
    """进程池任务：一个「植入 Δ」数据集。"""
    ds_seed, n_periods, delta_pp, boot_seed, n_sim, mode = args
    from src.core.adaptive import signal_gate as sg

    rng = np.random.default_rng(ds_seed)
    if mode == "single_full":
        # 单格满样本对照：只 1 个位置 + 阈值 -inf ⇒ 单格，n = 期数
        pairs = C.make_pairs(
            C.get_scores(), n_periods, rng,
            rates={"wan": C.BASELINE + delta_pp / 100.0}, positions=("wan",),
        )
        r = sg.evaluate_signal_gate(
            pairs, baseline=C.BASELINE, threshold_grid=[-1e9], alpha=C.ALPHA,
            n_perm=200, min_n=50, seed=boot_seed, gate_mode=sg.GATE_MODE_MAX, n_sim=n_sim,
        )
        return {"edge": bool(r["edge_detected"]), "p_max": r["p_max"],
                "n_cells": r["n_cells"], "n_ref": r["mde_basis_n"]}
    pairs = C.make_pairs(
        C.get_scores(), n_periods, rng,
        rates={"wan": C.BASELINE + delta_pp / 100.0},
    )
    r_max = sg.evaluate_signal_gate(
        pairs, baseline=C.BASELINE, threshold_grid=C.PROD_GRID, alpha=C.ALPHA,
        n_perm=200, min_n=50, seed=boot_seed, gate_mode=sg.GATE_MODE_MAX, n_sim=n_sim,
    )
    r_leg = sg.evaluate_signal_gate(
        pairs, baseline=C.BASELINE, threshold_grid=C.PROD_GRID, alpha=C.ALPHA,
        n_perm=200, min_n=50, seed=boot_seed, gate_mode=sg.GATE_MODE_LEGACY, n_sim=n_sim,
    )
    return {
        "edge": bool(r_max["edge_detected"]),
        "edge_legacy": bool(r_leg["edge_detected"]),
        "p_max": r_max["p_max"],
        "n_cells": r_max["n_cells"],
        "n_ref": r_max["mde_basis_n"],
    }


def run_power(delta_pp: float, n: int, periods: int, n_sim: int, workers: int,
              mode: str = "prod") -> dict:
    """跑一个 Δ 的功效批次。"""
    jobs = [
        (SEED_DS + int(delta_pp * 1000) + i, periods, delta_pp, SEED_DS + i, n_sim, mode)
        for i in range(n)
    ]
    rows = []
    with ProcessPoolExecutor(max_workers=workers, initializer=C.init_worker) as ex:
        for x in ex.map(_task_power, jobs, chunksize=4):
            rows.append(x)
    k = sum(1 for x in rows if x["edge"])
    kl = sum(1 for x in rows if x.get("edge_legacy"))
    return {
        "delta_pp": delta_pp,
        "periods": periods,
        "datasets": len(rows),
        "power": k / len(rows),
        "power_ci95": C.wilson_ci(k, len(rows)),
        "power_legacy": (kl / len(rows)) if mode == "prod" else None,
        "n_cells_mean": float(np.mean([x["n_cells"] for x in rows])),
        "n_ref_mean": float(np.mean([x["n_ref"] for x in rows if x["n_ref"]])),
    }


def mde_from_curve(rows: list[dict], target: float = 0.80) -> float | None:
    """由功效曲线（单调包络）线性反解 target 功效对应的 Δ(pp)。"""
    pts = sorted((r["delta_pp"], r["power"]) for r in rows)
    env, best = [], -1.0
    for d, p in pts:
        best = max(best, p)
        env.append((d, best))
    for (d0, p0), (d1, p1) in zip(env, env[1:]):
        if p0 < target <= p1:
            return d0 + (target - p0) * (d1 - d0) / (p1 - p0) if p1 > p0 else d1
    if env and env[0][1] >= target:
        return env[0][0]
    if env and env[-1][1] < target:
        return None
    return None


def main() -> int:
    """入口。"""
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=300)
    ap.add_argument("--n-sim", type=int, default=C.N_SIM)
    ap.add_argument("--workers", type=int, default=7)
    ap.add_argument("--deltas", type=str, default="5,8,10,12,13")
    ap.add_argument("--json", type=str, default="")
    a = ap.parse_args()

    t0 = time.time()
    deltas = [float(x) for x in a.deltas.split(",")]
    print("# V4 功效与 MDE 复核\n")
    print(f"- n_sim {a.n_sim}；每点 {a.n} 集；alpha {C.ALPHA}；baseline {C.BASELINE}；种子基准 {SEED_DS}")
    print("- 效应植入：单位置 wan 命中率 = 0.8 + Δ，hit 与 score 独立\n")

    # ---------- A. 600 期 5pp ----------
    t1 = time.time()
    A = run_power(5.0, a.n, 600, a.n_sim, a.workers)
    print("## A. 600 期、单位置 +5pp\n")
    print("| 口径 | 数据集 | power | Wilson 95% CI | 平均格数 | 平均 n_ref |")
    print("|---|---|---|---|---|---|")
    print(f"| 新门 max-statistic | {A['datasets']} | {A['power']:.3f} | "
          f"[{A['power_ci95'][0]:.3f}, {A['power_ci95'][1]:.3f}] | "
          f"{A['n_cells_mean']:.1f} | {A['n_ref_mean']:.1f} |")
    print(f"| legacy 双门（对照） | {A['datasets']} | {A['power_legacy']:.3f} | — | — | — |")
    print(f"\n_耗时 {time.time() - t1:.1f}s_\n")

    # ---------- B. 207 期 Δ 扫描 ----------
    t1 = time.time()
    B = [run_power(d, a.n, 207, a.n_sim, a.workers) for d in deltas]
    print("## B. 207 期 Δ 扫描（生产现状期数）\n")
    print("| Δ (pp) | 新门 power | 95% CI | legacy power | 平均格数 | 平均 n_ref |")
    print("|---|---|---|---|---|---|")
    for r in B:
        print(f"| {r['delta_pp']:.0f} | {r['power']:.3f} | "
              f"[{r['power_ci95'][0]:.3f}, {r['power_ci95'][1]:.3f}] | "
              f"{r['power_legacy']:.3f} | {r['n_cells_mean']:.1f} | {r['n_ref_mean']:.1f} |")
    mde = mde_from_curve(B)
    print(f"\n- 实测 80% 功效点 = **{mde:.2f} pp**" if mde else "\n- 未在网格内跨越 80% 功效")

    # ---------- C. 解析式核对 ----------
    n_ref = float(np.mean([r["n_ref_mean"] for r in B])) if B else 0.0
    ana = analytic_mde_pp(n_ref)
    ana_full = analytic_mde_pp(207)
    print("\n## C. 解析式核对（n_ref 来自生产自报 mde_basis_n）\n")
    print("| 量 | 值 |")
    print("|---|---|")
    print(f"| 实测 80% 功效点 | {f'{mde:.2f} pp' if mde else '—'} |")
    print(f"| 解析式 @ n_ref={n_ref:.0f} | {ana:.2f} pp |")
    print(f"| 解析式 @ 总期数 207 | {ana_full:.2f} pp |")
    diff = None if mde is None else (mde - ana) / ana * 100.0
    print(f"| 相对差 (实测 vs 解析@n_ref) | {f'{diff:+.1f}%' if diff is not None else '—'} |")

    # ---------- D. 单格满样本对照（隔离差异来源） ----------
    t1 = time.time()
    D = [run_power(d, max(50, a.n // 2), 207, a.n_sim, a.workers, mode="single_full")
         for d in deltas]
    mde_d = mde_from_curve(D)
    print("\n## D. 单格满样本对照（1 位置 + 阈值 -inf ⇒ 1 格、n=207）\n")
    print("| Δ (pp) | power |")
    print("|---|---|")
    for r in D:
        print(f"| {r['delta_pp']:.0f} | {r['power']:.3f} |")
    print(f"\n- 对照实测 80% 功效 = {f'{mde_d:.2f} pp' if mde_d else '—'} vs 解析式 @n=207 = {ana_full:.2f} pp")
    if mde_d:
        print(f"- 差值 = {mde_d - ana_full:+.2f} pp（{(mde_d - ana_full) / ana_full * 100:+.1f}%）"
              " ⇒ 该差值代表 max 多重性 + 离散统计量的代价，不含阈值子集化")
    print(f"\n_耗时 {time.time() - t1:.1f}s_")

    verdict = "PASS"
    if diff is None or abs(diff) > 30.0:
        verdict = "FAIL"
    print(f"\n**V4 结论（实测 MDE 与解析@n_ref 差 ≤30%）: {verdict}**")
    print(f"_总耗时 {time.time() - t0:.1f}s_")
    if a.json:
        with open(a.json, "w", encoding="utf-8") as fh:
            json.dump({"A_600p_5pp": A, "B_207_sweep": B, "C_analytic": {
                "mde_measured": mde, "n_ref_mean": n_ref, "analytic_at_n_ref": ana,
                "analytic_at_periods": ana_full,
                "rel_diff_pct": diff}, "D_single_full": {"rows": D, "mde": mde_d}},
                fh, ensure_ascii=False, indent=1, default=str)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
