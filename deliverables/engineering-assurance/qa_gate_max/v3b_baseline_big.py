#!/usr/bin/env python
"""V3b: baseline 假设的**决策相关**加测（大样本 + 真实逐位置命中率场景）。

要回答两个 V3 小样本（每档 200）无法定论的问题：
  Q1 真实 wan 覆盖率 = 0.85（+5pp）时 FPR 是否**显著** > 0.10？（600 集收紧 CI）
  Q2 若把 5 个位置的真实命中率 (0.734/0.797/0.797/0.821/0.773) 原样用于
     无 score 依赖的 H0 数据，生产门控的 FPR 是多少？（最贴近现实的一档）
  Q3 严格 0.80 的参考档在大样本下的 FPR 与 nominal 5% 的偏差。

用法:
  PYTHONUTF8=1 F:/PL5/venv/Scripts/python.exe \
      deliverables/engineering-assurance/qa_gate_max/v3b_baseline_big.py --n 600 --workers 7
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

SEED_DS = 313007  # 本项专用种子基准（与 V2 / V3a / 工程师均不同）

REAL_RATES = (("wan", 0.7343), ("qian", 0.7971), ("bai", 0.7971), ("shi", 0.8213), ("ge", 0.7729))


def run(tag: str, rates: tuple, n: int, periods: int, n_sim: int, workers: int) -> dict:
    """跑一档并汇总。"""
    jobs = [(SEED_DS + len(tag) * 7919 + i, periods, rates, SEED_DS + i, n_sim) for i in range(n)]
    rows = []
    with ProcessPoolExecutor(max_workers=workers, initializer=C.init_worker) as ex:
        for x in ex.map(C.task_h0_rates, jobs, chunksize=4):
            rows.append(x)
    k = sum(1 for x in rows if x["max_edge"])
    kl = sum(1 for x in rows if x["legacy_edge"])
    ps = [float(x["p_max"]) for x in rows if x["p_max"] is not None]
    return {
        "tag": tag,
        "rates": list(rates),
        "datasets": len(rows),
        "rejects": k,
        "fpr": k / len(rows),
        "ci95": C.wilson_ci(k, len(rows)),
        "p_two_sided_vs_005": _p_binom_vs(k, len(rows), 0.05),
        "legacy_rejects": kl,
        "legacy_fpr": kl / len(rows),
        "legacy_ci95": C.wilson_ci(kl, len(rows)),
        "p_max_mean": float(np.mean(ps)),
        "ks_uniform": C.ks_uniform(ps),
        "max_stat_mean": float(np.mean([x["max_stat"] for x in rows])),
    }


def _p_binom_vs(k: int, n: int, p0: float) -> float | None:
    """H0: FPR = p0 的双侧二项检验 p（对照 nominal 5%）。"""
    try:
        from scipy import stats  # type: ignore

        return float(stats.binomtest(k, n, p0).pvalue)
    except Exception:  # 边界统一捕获：scipy 缺失不影响主结论
        return None


def main() -> int:
    """入口。"""
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=600)
    ap.add_argument("--periods", type=int, default=207)
    ap.add_argument("--n-sim", type=int, default=C.N_SIM)
    ap.add_argument("--workers", type=int, default=7)
    ap.add_argument("--json", type=str, default="")
    a = ap.parse_args()

    t0 = time.time()
    print("# V3b baseline 假设加测（大样本）\n")
    print(f"- 期数 {a.periods}；n_sim {a.n_sim}；每档 {a.n} 集；alpha {C.ALPHA}；种子基准 {SEED_DS}\n")

    specs = [
        ("严格 0.80（参考档）", tuple((p, 0.8) for p, _ in REAL_RATES)),
        ("wan=0.82 (+2pp)", (("wan", 0.82),) + tuple((p, 0.8) for p, _ in REAL_RATES[1:])),
        ("wan=0.85 (+5pp)", (("wan", 0.85),) + tuple((p, 0.8) for p, _ in REAL_RATES[1:])),
        ("真实逐位置命中率", REAL_RATES),
    ]
    out = []
    print("| 场景 | 集数 | 新门检出 | 新门 FPR | Wilson 95% CI | 对 nominal 5% 的双侧 p | legacy FPR |")
    print("|---|---|---|---|---|---|---|")
    for tag, rates in specs:
        r = run(tag, rates, a.n, a.periods, a.n_sim, a.workers)
        out.append(r)
        pv = r["p_two_sided_vs_005"]
        print(f"| {tag} | {r['datasets']} | {r['rejects']} | {r['fpr']:.4f} | "
              f"[{r['ci95'][0]:.4f}, {r['ci95'][1]:.4f}] | "
              f"{'—' if pv is None else f'{pv:.4g}'} | {r['legacy_fpr']:.4f} |")

    print("\n## 判读\n")
    ref = out[0]
    w85 = out[2]
    real = out[3]
    print(f"- 严格 0.80 参考档 FPR = {ref['fpr']:.4f}（nominal 0.05）："
          f"{'显著偏离' if (ref['p_two_sided_vs_005'] or 1) < 0.05 else '未显著偏离'}")
    print(f"- wan=0.85 档 FPR = {w85['fpr']:.4f}，CI 下界 = {w85['ci95'][0]:.4f} "
          f"⇒ {'显著 >0.10' if w85['ci95'][0] > 0.10 else '未显著 >0.10'}")
    print(f"- 真实逐位置命中率档 FPR = {real['fpr']:.4f}，CI = "
          f"[{real['ci95'][0]:.4f}, {real['ci95'][1]:.4f}]")
    print(f"_耗时 {time.time() - t0:.1f}s_")
    if a.json:
        with open(a.json, "w", encoding="utf-8") as fh:
            json.dump(out, fh, ensure_ascii=False, indent=1, default=str)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
