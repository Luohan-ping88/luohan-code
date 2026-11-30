"""深度重检：我之前'无 edge'结论的三个盲区。
盲区1: 数位级非均匀（球重/磨损）-> 每位数 7684 观测可检出 0.5pp 偏差
盲区2: 跨数位联合结构（机械耦合）-> 5 位是否彼此独立
盲区3: 相邻期次机器状态传导（物理摇奖残差）-> digit(t) vs digit(t-1) 跨/同位
全程 FDR-BH(alpha=0.05) 多重校正。
"""

import logging  # noqa: F401  # O-32 保留历史导入
import math
from collections import Counter

import numpy as np
from scipy import stats

from src.core.utils.logger import get_logger  # O-32 补全：统一 PL5 命名空间

POS = ["wan", "qian", "bai", "shi", "ge"]
POSIDX = [2, 3, 4, 5, 6]  # 0-indexed in split

# 解析
rows = []
with open(r"F:\PL5\data\raw\pl5_history.txt", encoding="utf-8", errors="ignore") as f:
    for ln in f:
        p = ln.split()
        if len(p) < 7:
            continue
        try:
            per = int(p[0])
            digs = [int(x) for x in p[POSIDX[0] : POSIDX[-1] + 1]]
            if len(digs) != 5:
                continue
            rows.append((per,) + tuple(digs))
        except Exception:
            get_logger(__name__).warning('[silent-except] scripts/_edge_reexam.py:L32 in <module>: Exception 异常被静默吞掉，已留痕', exc_info=True)
            continue
rows.sort()
N = len(rows)
print(f"解析到 {N} 期有效开奖")
D = np.array([r[1:] for r in rows])  # (N,5)


def chisq_gof(counts, expected=None):
    counts = np.asarray(counts, float)
    if expected is None:
        expected = np.full(len(counts), counts.sum() / len(counts))
    # 合并期望<5 的格子到最小? 这里 10 类样本大，期望~768，无需合并
    stat = ((counts - expected) ** 2 / expected).sum()
    df = len(counts) - 1
    p = stats.chi2.sf(stat, df)
    return stat, df, p


def chisq_indep(table):
    """table: 2D np.array. 返回 chi2, df, p, Cramer's V"""
    table = np.asarray(table, float)
    rs = table.sum(1)
    cs = table.sum(0)
    tot = table.sum()
    exp = np.outer(rs, cs) / tot
    # 去除期望<1 的行/列
    stat = ((table - exp) ** 2 / exp).sum()
    df = (table.shape[0] - 1) * (table.shape[1] - 1)
    p = stats.chi2.sf(stat, df)
    # Cramer's V
    v = math.sqrt(stat / (tot * (min(table.shape) - 1)))
    return stat, df, p, v


tests = []  # (name, stat, df, p, extra)

# ---- 盲区1: 数位级非均匀 ----
print("\n=== 盲区1: 各数位边际分布均匀性 (chi2 GOF vs 均匀) ===")
for i, pos in enumerate(POS):
    c = Counter(D[:, i].astype(int))
    counts = [c.get(d, 0) for d in range(10)]
    stat, df, p = chisq_gof(counts)
    tests.append((f"G1_uniform_{pos}", stat, df, p, f"counts={counts}"))
    print(f"  {pos}: chi2={stat:.2f} df={df} p={p:.4f} 最偏数位={max(counts)-min(counts)}")

# ---- 盲区2: 跨数位联合独立性 (两两) ----
print("\n=== 盲区2: 跨数位联合独立性 (10x10 列联, 独立=无机械耦合) ===")
for a in range(5):
    for b in range(a + 1, 5):
        tab = np.zeros((10, 10))
        for n in range(N):
            tab[int(D[n, a]), int(D[n, b])] += 1
        stat, df, p, v = chisq_indep(tab)
        tests.append((f"G2_joint_{POS[a]}_{POS[b]}", stat, df, p, f"V={v:.3f}"))
        if p < 0.05:
            print(f"  {POS[a]}x{POS[b]}: chi2={stat:.1f} df={df} p={p:.4f} V={v:.3f} **")

# ---- 盲区3a: 同位滞后1自相关 (机器记忆) ----
print("\n=== 盲区3a: 同位 digit(t) vs digit(t-1) 滞后1 (10x10) ===")
for i, pos in enumerate(POS):
    tab = np.zeros((10, 10))
    for n in range(1, N):
        tab[int(D[n, i]), int(D[n - 1, i])] += 1
    stat, df, p, v = chisq_indep(tab)
    tests.append((f"G3a_lag1_same_{pos}", stat, df, p, f"V={v:.3f}"))
    if p < 0.05:
        print(f"  {pos}: chi2={stat:.1f} df={df} p={p:.4f} V={v:.3f} **")

# ---- 盲区3b: 跨位机器状态传导 digit_p(t) vs digit_q(t-1) ----
print("\n=== 盲区3b: 跨位传导 digit_p(t) vs digit_q(t-1), 25对 ===")
for i in range(5):
    for j in range(5):
        tab = np.zeros((10, 10))
        for n in range(1, N):
            tab[int(D[n, i]), int(D[n - 1, j])] += 1
        stat, df, p, v = chisq_indep(tab)
        tests.append((f"G3b_carry_{POS[i]}_from_{POS[j]}", stat, df, p, f"V={v:.3f}"))
        if p < 0.05:
            print(f"  {POS[i]}(t)<-{POS[j]}(t-1): chi2={stat:.1f} df={df} p={p:.4f} V={v:.3f} **")

# ---- FDR-BH 校正 ----
print("\n=== FDR-BH 多重校正 (alpha=0.05) ===")
pvals = sorted(tests, key=lambda x: x[3])
m = len(pvals)
reject = [False] * m
for k in range(m, 0, -1):
    idx = k - 1
    if pvals[idx][3] <= 0.05 * k / m:
        for j in range(idx, m):
            reject[j] = True
        break
sig = [pvals[i] for i in range(m) if reject[i]]
print(f"总检验数={m}, FDR拒绝数={len(sig)}")
if sig:
    print("存活检验(潜在 edge):")
    for t in sig:
        print(f"  {t[0]}: chi2={t[1]:.1f} df={t[2]} p={t[3]:.5f} {t[4]}")
else:
    print("  >>> 全部被 FDR 收口: 三个盲区均无统计显著结构 <<<")

# ---- 量化: 若某 carryover 显著, 算条件命中增益 ----
print("\n=== 附带: 边际非均匀的可榨增益上限(若 G1 有显著) ===")
for i, pos in enumerate(POS):
    c = Counter(D[:, i].astype(int))
    tot = sum(c.values())
    best = max(c.values()) / tot
    # 若永远押注最高频数位, Top1 增益
    print(f"  {pos}: 最高频数位占比={best*100:.2f}% (均匀=10%, 增益 { (best-0.1)*100:.2f}pp)")
