#!/usr/bin/env python
"""
设计验证: severe_model_position_failure 判据的统计能力评估 (2026-09-03)

问题: 现行判据 any(top3_rate < 0.24), min_samples=5, 基线 0.30, M=30 组合
      -> 零假设下触发率 99.99999998% (伪信号)

本脚本回答三件事:
  Q1 现行判据在零假设下的触发率(复算确认)
  Q2 现行判据在 N=5 时是否**有能力**产生统计证据?
      -> 单组合最小可达 p 值 = P(K=0) = 0.7^N
      -> BH-FDR(M=30, alpha=0.05) 要求最优秩 p <= 0.05/30
      -> 求满足 0.7^N <= 0.05/30 的最小 N
  Q3 新门控「机会超额检验」(chance-excess test) 的尺寸与功效
      H0: 各组合命中率 = 0.30 (i.i.d.)
      统计: K = 被标记组合数;  E[K]=Σp_i, Var=Σp_i(1-p_i)  (Poisson-binomial)
            z = (K_obs - E[K]) / sqrt(Var);  单侧 p = 1-Φ(z)
      判信号: p < 0.05 且 K_obs > E[K]  (超额而非不足)

只读, 零写。
"""
from __future__ import annotations

import sys
from math import comb, sqrt

import numpy as np

P0 = 0.30          # i.i.d. 下 Top-3 命中基线 = 3/10
THR = 0.24         # _TOP3_ALERT_BELOW
M = 30             # 6 模型 x 5 位置
ALPHA = 0.05


def pair_flag_prob(n: int, p: float = P0, thr: float = THR) -> float:
    """单个组合被标记的概率: mean = k/n < thr, k ~ Bin(n, p)。"""
    return sum(comb(n, k) * p**k * (1 - p) ** (n - k) for k in range(n + 1) if k / n < thr)


def chance_excess_pvalue(k_obs: int, ns: list[int], p: float = P0) -> float:
    """Poisson-binomial 正态近似的机会超额检验(单侧)。"""
    ps = [pair_flag_prob(n, p) for n in ns]
    e = float(np.sum(ps))
    v = float(np.sum([q * (1 - q) for q in ps]))
    if v <= 0:
        return 1.0
    z = (k_obs - e) / sqrt(v)
    return float(0.5 * (1 + np.math.erf(-z / np.sqrt(2)))) if z > 0 else 1.0


def main() -> int:
    print("=" * 78)
    print("Q1 现行判据零假设触发率")
    print("=" * 78)
    pf5 = pair_flag_prob(5)
    print(f"  N=5: 单组合被标记概率 = {pf5:.6f}")
    print(f"       M=30 至少1个被标记 = {1 - (1 - pf5) ** M:.10f}")
    print(f"       期望被标记组合数 = {M * pf5:.2f} / {M}")

    print()
    print("=" * 78)
    print("Q2 N=5 时该判据是否**有能力**产生统计证据?")
    print("=" * 78)
    print("  单组合最小可达 p 值 = P(K=0) = 0.7^N  (K~Bin(N,0.30))")
    print(f"  {'N':>4} {'0.7^N':>12} {'BH阈值(秩1)':>14} {'可否过BH':>10}")
    bh1 = ALPHA / M
    min_n_bh = None
    for n in range(3, 41):
        pmin = 0.7**n
        ok = pmin <= bh1
        if ok and min_n_bh is None:
            min_n_bh = n
        if n in (5, 9, 12, 15, 18, 20, 25, 30):
            print(f"  {n:>4} {pmin:>12.6f} {bh1:>14.6f} {'是' if ok else '否':>10}")
    print(f"\n  BH-FDR 下能出证据的最小 N = {min_n_bh}")
    min_n_unc = next(n for n in range(1, 100) if 0.7**n <= ALPHA)
    print(f"  未校正(alpha=0.05)能出证据的最小 N = {min_n_unc}")
    print(f"  → **N=5 时该判据在数学上不可能产生任何统计证据** (最小 p=0.168 >> BH 阈值 {bh1:.6f})")

    print()
    print("=" * 78)
    print("Q3 新门控「机会超额检验」尺寸(size)与功效(power)")
    print("=" * 78)
    rng = np.random.default_rng(20260903)
    trials = 20000
    ns = [5] * M

    def sim(p_true: float) -> tuple[float, float]:
        """返回 (现行判据触发率, 新门控触发率)。"""
        old_fire = 0
        new_fire = 0
        hits = rng.random((trials, M, ns[0])) < p_true
        means = hits.mean(axis=2)                 # (trials, M)
        flagged = means < THR                     # (trials, M)
        old_fire = int(flagged.any(axis=1).sum())
        e = M * pair_flag_prob(ns[0], P0)
        v = M * pair_flag_prob(ns[0], P0) * (1 - pair_flag_prob(ns[0], P0))
        kobs = flagged.sum(axis=1)
        z = (kobs - e) / np.sqrt(v)
        pvals = np.where(z > 0, 0.5 * (1 + np.vectorize(np.math.erf)(-np.abs(z) / np.sqrt(2))), 1.0)
        new_fire = int(((pvals < ALPHA) & (kobs > e)).sum())
        return old_fire / trials, new_fire / trials

    print(f"  {'真实命中率':>10} {'现行判据':>12} {'新门控':>12}   说明")
    for p_true, note in [
        (0.30, "H0 纯噪声 -> 应为 ~5% (尺寸)"),
        (0.25, "轻度退化"),
        (0.20, "中度退化"),
        (0.15, "重度退化 -> 应接近 100% (功效)"),
    ]:
        o, n = sim(p_true)
        print(f"  {p_true:>10.2f} {o:>12.4f} {n:>12.4f}   {note}")

    print()
    print("  判读: 新门控在 H0 下触发率应≈0.05(尺寸正确);")
    print("        随真实退化加深而单调上升(有功效); 现行判据则恒≈1.0(无区分度)。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
