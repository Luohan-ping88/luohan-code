# -*- coding: utf-8 -*-
"""实验1：全量历史开奖的结构检验 —— 「先进计算矩阵」的可达性前置判定。
若数据无结构（均匀/独立），任何矩阵方法（马尔可夫/共现/张量）都无信息可挖。
检验：① 各位置均匀性卡方 ② 位置对独立性（10×10 列联）③ 一阶/二阶时序转移卡方
     ④ 5位组合重复率（泊松） ⑤ 近窗口（500期）同套检验（近期结构 vs 长期）。"""
import csv as _csv
import math
from collections import Counter, defaultdict

import numpy as np

POS = ["wan", "qian", "bai", "shi", "ge"]
rows = []
with open(r"f:\PL5\data\processed\pl5_processed.csv", encoding="utf-8") as f:
    for r in _csv.DictReader(f):
        try:
            rows.append([int(r["period"]), *[int(float(r[p])) for p in POS]])
        except (KeyError, ValueError):
            continue
rows.sort()
N = len(rows)
D = np.array([r[1:] for r in rows])  # (N,5)
print(f"样本: {N} 期 [{rows[0][0]}~{rows[-1][0]}]")

def chi2_uniform(xs):
    c = Counter(xs)
    exp = len(xs) / 10
    return sum((c.get(d, 0) - exp) ** 2 / exp for d in range(10)), 9

def chi2_indep(xs, ys):
    tab = np.zeros((10, 10))
    for a, b in zip(xs, ys):
        tab[a, b] += 1
    rs, cs = tab.sum(1), tab.sum(0)
    n = tab.sum()
    exp = np.outer(rs, cs) / n
    mask = exp > 0
    return float(((tab - exp) ** 2 / exp)[mask].sum()), 81

def pvalue_chi2(x, df):
    # 正态近似 Wilson-Hilferty
    z = ((x / df) ** (1 / 3) - (1 - 2 / (9 * df))) / math.sqrt(2 / (9 * df))
    return 0.5 * math.erfc(z / math.sqrt(2))

print(f"\n[①] 各位置均匀性（卡方, df=9, 临界16.92@0.05）")
for j, p in enumerate(POS):
    x, df = chi2_uniform(D[:, j])
    print(f"  {p}: chi2={x:8.2f}  p={pvalue_chi2(x, df):.3f}  {'*偏离*' if pvalue_chi2(x,df)<0.05 else '均匀'}")

print(f"\n[②] 位置对独立性（10×10 列联, df=81, 临界103@0.05）")
for a in range(5):
    for b in range(a + 1, 5):
        x, df = chi2_indep(D[:, a], D[:, b])
        pv = pvalue_chi2(x, df)
        if pv < 0.10:
            print(f"  {POS[a]}×{POS[b]}: chi2={x:7.2f} p={pv:.3f}  *候选相关*")
print("  （其余位置对 p>=0.10，独立）" )

print(f"\n[③] 时序转移独立性（一阶 10×10, df=81）")
for j, p in enumerate(POS):
    x, df = chi2_indep(D[:-1, j], D[1:, j])
    pv = pvalue_chi2(x, df)
    print(f"  {p}: P(d_t|d_{{t-1}}) chi2={x:7.2f}  p={pv:.3f}  {'*时序结构*' if pv<0.05 else '独立'}")

print(f"\n[③b] 滞后交叉（位置a上期 → 位置b本期, df=81, 仅列 p<0.10）")
sig = 0
for a in range(5):
    for b in range(5):
        if a == b: continue
        x, df = chi2_indep(D[:-1, a], D[1:, b])
        pv = pvalue_chi2(x, df)
        if pv < 0.10:
            sig += 1
            print(f"  {POS[a]}(t-1)→{POS[b]}(t): chi2={x:7.2f} p={pv:.3f} *")
print(f"  20 个滞后对中 p<0.10 的有 {sig} 个（期望假阳 2 个）")

print(f"\n[④] 5 位组合重复率（10^5 空间, 泊松）")
combos = Counter(tuple(r[1:]) for r in rows)
dup = sum(c - 1 for c in combos.values() if c > 1)
exp_dup = N * (N - 1) / 2 / 10**5  # 生日碰撞期望
print(f"  观测重复对={dup}  独立均匀期望={exp_dup:.1f}  {'*超出*' if dup > exp_dup + 3*math.sqrt(exp_dup+1) else '符合独立期望'}")

print(f"\n[⑤] 近 500 期同套检验（近期是否出现结构）")
D5 = D[-500:]
for j, p in enumerate(POS):
    x, df = chi2_uniform(D5[:, j])
    pv = pvalue_chi2(x, df)
    flag = "*偏离*" if pv < 0.05 else "均匀"
    x2, _ = chi2_indep(D5[:-1, j], D5[1:, j])
    pv2 = pvalue_chi2(x2, 81)
    flag2 = "*时序*" if pv2 < 0.05 else "独立"
    print(f"  {p}: 均匀chi2={x:6.1f}(p={pv:.3f}) {flag} | 转移chi2={x2:6.1f}(p={pv2:.3f}) {flag2}")

# 近500期位置对
print("  近500期位置对 p<0.10：")
sig5 = 0
for a in range(5):
    for b in range(a + 1, 5):
        x, df = chi2_indep(D5[:, a], D5[:, b])
        pv = pvalue_chi2(x, df)
        if pv < 0.10:
            sig5 += 1
            print(f"    {POS[a]}×{POS[b]}: chi2={x:6.1f} p={pv:.3f}")
if sig5 == 0:
    print("    无（全部独立）")