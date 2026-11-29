#!/usr/bin/env python
"""V3: 设计假设爆破测试 —— 零分布钉死 baseline=0.8，但真实覆盖率偏离 0.8。

工程师自陈的风险：``_max_stat_null`` 用 ``hit_null ~ Bernoulli(baseline=0.8)``，
若某位置真实 top-8 覆盖率 ≠ 0.8（即使与 score 无关、没有 edge），
分母方差与均值都错，max-statistic 会被系统性抬高 ⇒ FPR 失控。

DGP（严格「边际偏高但无 edge」）：
  位置 wan 的真实命中率 = r（r ∈ {0.80, 0.82, 0.83, 0.85, 0.88}），其余 4 位置 0.80；
  hit 与 score **完全独立**；score 用真实历史信号分分布；期数 207；n_sim 2000。

判据（客户给）：若某 r 下 FPR 显著 > 0.10 ⇒ 设计缺陷，判 FAIL 并说明触发条件。
本脚本额外给出 FPR 随 r 的完整曲线，用于回答「真实数据离 0.8 有多远才安全」。

用法:
  PYTHONUTF8=1 F:/PL5/venv/Scripts/python.exe \
      deliverables/engineering-assurance/qa_gate_max/v3_baseline_offset.py --n 200 --workers 7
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

SEED_DS = 991127  # 本项专用数据集种子基准（与 V2 / 工程师均不同）


def run_level(r: float, n: int, n_periods: int, n_sim: int, workers: int) -> dict:
    """在真实命中率 r 下跑 n 个 H0（无 edge）数据集。"""
    jobs = [(SEED_DS + int(r * 10000) + i, n_periods, r, SEED_DS + i, n_sim) for i in range(n)]
    rows = []
    with ProcessPoolExecutor(max_workers=workers, initializer=C.init_worker) as ex:
        for x in ex.map(C.task_h0, jobs, chunksize=4):
            rows.append(x)
    k = sum(1 for x in rows if x["max_edge"])
    kl = sum(1 for x in rows if x["legacy_edge"])
    ps = [float(x["p_max"]) for x in rows if x["p_max"] is not None]
    return {
        "true_rate": r,
        "datasets": len(rows),
        "rejects": k,
        "fpr": k / len(rows),
        "ci95": C.wilson_ci(k, len(rows)),
        "legacy_rejects": kl,
        "legacy_fpr": kl / len(rows),
        "p_max_mean": float(np.mean(ps)),
        "ks_uniform": C.ks_uniform(ps),
        "max_stat_mean": float(np.mean([x["max_stat"] for x in rows])),
        "n_cells_mean": float(np.mean([x["n_cells"] for x in rows])),
        "best_rate_mean": float(np.mean([x["best_rate"] for x in rows])),
    }


def real_data_offsets() -> dict:
    """真实逐位置命中率与 0.8 的距离（回答「真实数据离假设多远」）。"""
    from src.core.adaptive import signal_gate as sg
    from src.core.evaluation.walkforward_evaluator import POSITIONS

    pairs = sg.build_historical_pairs()
    out = {}
    for i, pos in enumerate(POSITIONS):
        hits = [p[2][pos] for p in pairs if pos in p[2]]
        out[pos] = {
            "n": len(hits),
            "rate": float(np.mean(hits)),
            "offset_pp": float((np.mean(hits) - C.BASELINE) * 100.0),
            "p_vs_08": None,
        }
        try:
            from scipy import stats  # type: ignore

            out[pos]["p_vs_08"] = float(
                stats.binomtest(int(np.sum(hits)), len(hits), C.BASELINE, alternative="greater").pvalue
            )
        except Exception:  # 边界统一捕获：scipy 缺失不影响主结论
            pass
    rates = [v["rate"] for v in out.values()]
    out["_summary"] = {
        "max_offset_pp": float((max(rates) - C.BASELINE) * 100.0),
        "min_offset_pp": float((min(rates) - C.BASELINE) * 100.0),
        "n_below_baseline": int(sum(1 for r in rates if r < C.BASELINE)),
    }
    return out


def main() -> int:
    """入口。"""
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=200)
    ap.add_argument("--periods", type=int, default=207)
    ap.add_argument("--n-sim", type=int, default=C.N_SIM)
    ap.add_argument("--workers", type=int, default=7)
    ap.add_argument("--levels", type=str, default="0.80,0.82,0.83,0.85,0.88")
    ap.add_argument("--json", type=str, default="")
    a = ap.parse_args()

    t0 = time.time()
    levels = [float(x) for x in a.levels.split(",")]
    print("# V3 baseline 偏移爆破测试（边际偏高但无 edge）\n")
    print(f"- 期数 {a.periods}；n_sim {a.n_sim}；每档 {a.n} 个数据集；alpha {C.ALPHA}")
    print(f"- wan 真实命中率 = r，其余 4 位置 = 0.80；hit 与 score 独立（无 edge）")
    print(f"- 数据集种子基准 {SEED_DS}\n")

    rows = [run_level(r, a.n, a.periods, a.n_sim, a.workers) for r in levels]
    print("| 真实 wan 覆盖率 | 偏离 baseline (pp) | 检出/总数 | 新门 FPR | Wilson 95% CI | legacy FPR | 平均 max_stat |")
    print("|---|---|---|---|---|---|---|")
    for r in rows:
        print(f"| {r['true_rate']:.2f} | {(r['true_rate'] - C.BASELINE) * 100:+.1f} | "
              f"{r['rejects']}/{r['datasets']} | {r['fpr']:.4f} | "
              f"[{r['ci95'][0]:.4f}, {r['ci95'][1]:.4f}] | {r['legacy_fpr']:.4f} | "
              f"{r['max_stat_mean']:.2f} |")

    print("\n## 真实数据的逐位置命中率（回答「离 0.8 多远」）\n")
    real = real_data_offsets()
    print("| 位置 | n | 命中率 | 相对 0.8 | 单侧二项 p(>0.8) |")
    print("|---|---|---|---|---|")
    for pos, v in real.items():
        if pos.startswith("_"):
            continue
        pv = "—" if v["p_vs_08"] is None else f"{v['p_vs_08']:.4f}"
        print(f"| {pos} | {v['n']} | {v['rate']:.4f} | {v['offset_pp']:+.2f} pp | {pv} |")
    sm = real["_summary"]
    print(f"\n- 真实最大正偏离 = {sm['max_offset_pp']:+.2f} pp；最小（最负）偏离 = "
          f"{sm['min_offset_pp']:+.2f} pp；5 个位置中 {sm['n_below_baseline']} 个 **低于** 0.8")

    worst = max(rows, key=lambda x: x["fpr"])
    fail = [r for r in rows if r["ci95"][0] > 0.10]
    # 找 FPR 首次突破 0.10 的档位（线性插值）
    cross = None
    for r in rows:
        if r["fpr"] > 0.10:
            cross = r["true_rate"] - C.BASELINE
            break
    print(f"\n- 最坏档 r={worst['true_rate']:.2f} 的 FPR = {worst['fpr']:.4f} "
          f"(CI [{worst['ci95'][0]:.4f}, {worst['ci95'][1]:.4f}])")
    print(f"- 首个 FPR>0.10 的偏差点: {('+' + format(cross * 100, '.0f') + ' pp') if cross else '未触发（本曲线范围内）'}")
    print(f"\n**V3 结论: {'FAIL（设计缺陷）' if fail else 'PASS（在实测偏差范围内无失控）'}**"
          f" —— 判据为 CI 下界 > 0.10 的档位数 = {len(fail)}")
    print(f"_耗时 {time.time() - t0:.1f}s_")
    if a.json:
        with open(a.json, "w", encoding="utf-8") as fh:
            json.dump({"levels": rows, "real_offsets": real}, fh, ensure_ascii=False, indent=1, default=str)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
