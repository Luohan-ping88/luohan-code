# -*- coding: utf-8 -*-
"""实验2：候选「先进计算矩阵」的严格滚动样本外回测。
矩阵方法：M1 一阶马尔可夫转移矩阵；M2 滞后交叉共现矩阵（20 对）；M3 指数衰减频率矩阵。
判定：top-8 命中率 vs 0.8 基线（二项 p 值）；严格 rolling——每期只用之前数据建矩阵。"""
import csv as _csv
import math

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
D = np.array([r[1:] for r in rows])  # (N,5)
N = len(D)
print(f"样本 {N} 期，回测最近 500 期（每期用 t-1 及之前全量数据建矩阵）")

BT = 500  # 回测期数
ALPHA_HALF = 200  # M3 半衰期

def markov_probs(hist, j):
    """M1: P(d_t | d_{t-1})（拉普拉斯平滑 + 回退边际）"""
    prev = hist[-1, j]
    col = hist[:-1, j][np.where(hist[1:, j] == None)[0]] if False else None
    # 条件计数
    nxt = hist[1:, j]
    prv = hist[:-1, j]
    cond = nxt[prv == prev]
    if len(cond) >= 5:
        c = np.bincount(cond, minlength=10) + 1.0  # 平滑
        return c / c.sum()
    return np.bincount(hist[:, j], minlength=10) + 1.0, None if False else (np.bincount(cond if len(cond) else hist[:, j], minlength=10) + 1.0)

def m1_probs(hist, j):
    prev_d = hist[-1, j]
    nxt = hist[1:, j]; prv = hist[:-1, j]
    cond = nxt[prv == prev_d]
    if len(cond) >= 5:
        c = np.bincount(cond, minlength=10) + 1.0
    else:
        c = np.bincount(hist[:, j], minlength=10) + 1.0
    return c / c.sum()

def m2_probs(hist, j):
    """M2: 滞后交叉——P(d_t(位置j) | d_{t-1}(位置a)) 对所有 a≠j 平均"""
    ps = []
    for a in range(5):
        if a == j:
            continue
        prev_d = hist[-1, a]
        nxt = hist[1:, j]; prv = hist[:-1, a]
        cond = nxt[prv == prev_d]
        if len(cond) >= 5:
            c = np.bincount(cond, minlength=10) + 1.0
            ps.append(c / c.sum())
    if ps:
        return np.mean(ps, axis=0)
    return np.ones(10) / 10

def m3_probs(hist, j):
    """M3: 指数衰减频率（半衰期 ALPHA_HALF，捕捉慢漂移）"""
    n = len(hist)
    w = 0.5 ** ((np.arange(n)[::-1]) / ALPHA_HALF)
    c = np.zeros(10)
    for d in range(10):
        c[d] = w[hist[:, j] == d].sum()
    c += 1e-6
    return c / c.sum()

def binom_p_gt(x, n, p0):
    z = (x - 0.5 - n * p0) / math.sqrt(n * p0 * (1 - p0))
    return 0.5 * math.erfc(z / math.sqrt(2))

methods = {"M1_马尔可夫": m1_probs, "M2_滞后交叉": m2_probs, "M3_衰减频率": m3_probs}
res = {m: np.zeros(5, dtype=int) for m in methods}
n_bt = 0
for t in range(N - BT, N):
    hist = D[:t]
    truth = D[t]
    n_bt += 1
    for mname, fn in methods.items():
        for j in range(5):
            pr = fn(hist, j)
            top8 = np.argsort(pr)[::-1][:8]
            if truth[j] in top8:
                res[mname][j] += 1

print(f"\n回测 {n_bt} 期 × 5 位置 = {n_bt*5} 样本/方法  (基线 0.8)")
for mname, hits in res.items():
    total = hits.sum(); n = n_bt * 5
    rate = total / n
    pv = binom_p_gt(total, n, 0.8)
    per_pos = " ".join(f"{POS[j]}:{hits[j]/n_bt:.3f}" for j in range(5))
    print(f"  {mname}: top8命中={total}/{n}={rate:.4f}  p(vs0.8)={pv:.3f}  {'*显著增益*' if pv<0.05 else '无增益'}  [{per_pos}]")

# 额外：4 个候选滞后对的单独样本外检验（wan→shi 等）
print(f"\n[焦点] 4 个候选滞后交叉对的单独回测（top8 命中 vs 0.8）")
pairs = [(0, 3, "wan→shi"), (2, 0, "bai→wan"), (2, 3, "bai→shi"), (3, 2, "shi→bai")]
for a, j, label in pairs:
    hits = 0
    for t in range(N - BT, N):
        hist = D[:t]
        prev_d = hist[-1, a]
        nxt = hist[1:, j]; prv = hist[:-1, a]
        cond = nxt[prv == prev_d]
        if len(cond) >= 5:
            c = np.bincount(cond, minlength=10) + 1.0
        else:
            c = np.bincount(hist[:, j], minlength=10) + 1.0
        pr = c / c.sum()
        if D[t, j] in np.argsort(pr)[::-1][:8]:
            hits += 1
    pv = binom_p_gt(hits, n_bt, 0.8)
    print(f"  {label}: {hits}/{n_bt}={hits/n_bt:.3f}  p={pv:.3f}  {'*变现*' if pv<0.05 else '未变现（假阳确认）'}")