# -*- coding: utf-8 -*-
"""验证v3（客户命题字面实验）：同输入多次扰动推算 → 数字进入 Top-8 的重叠频率 → 是否预测真实命中。
模型：生产 enhanced_predictor_v10.pkl 的 mamba（MC-dropout 采样，客户"上亿次推算"的可行等价物）。
指标：P(hit|频率分位)、AUC(频率→hit)、AUC(平均概率→hit) 对照、频率估计收敛性（推算次数功效）。"""
import csv as _csv
import pickle
import sys
from collections import defaultdict

import numpy as np

sys.path.insert(0, r"f:\PL5")
POS = ["wan", "qian", "bai", "shi", "ge"]

# ── 加载生产 mamba ──────────────────────────────────────────
with open(r"f:\PL5\models\enhanced_predictor_v10.pkl", "rb") as f:
    st = pickle.load(f)
mp = st["mamba_predictor"]
print("mamba loaded, fitted:", all(getattr(mp.predictors[p], "fitted", False) for p in POS))

# ── 读历史序列（processed CSV）─────────────────────────────
rows = []
with open(r"f:\PL5\data\processed\pl5_processed.csv", encoding="utf-8") as f:
    for r in _csv.DictReader(f):
        try:
            rows.append((int(r["period"]), *[int(float(r[p])) for p in POS]))
        except (KeyError, ValueError):
            continue
rows.sort()
print(f"CSV 期数={len(rows)} 最新期={rows[-1][0]}")

SEQ_LEN, N_RUNS, N_TEST = 20, 200, 40
tests = rows[-N_TEST:]  # 最近40个已开奖期
results = []  # (period, pos, digit_freq(10,), mean_probs(10,), true_digit)

for i in range(len(rows) - N_TEST, len(rows)):
    per, *digits = rows[i]
    hist = rows[:i]  # 该期之前
    if len(hist) < SEQ_LEN:
        continue
    for j, p in enumerate(POS):
        pred = mp.predictors[p]
        seq = np.array([r[j + 1] for r in hist[-SEQ_LEN:]], dtype=float)
        # MC-dropout 采样 N_RUNS 次（显式开训练模式）
        prev = [getattr(b, "_training", True) for b in pred.blocks]
        try:
            for b in pred.blocks:
                b._training = True
            cnt_top8 = np.zeros(10)
            probs_sum = np.zeros(10)
            for _ in range(N_RUNS):
                pr = pred._forward_probs(seq)
                probs_sum += pr
                top8 = np.argsort(pr)[::-1][:8]
                cnt_top8[top8] += 1
        finally:
            for b, pv in zip(pred.blocks, prev):
                b._training = pv
        results.append((per, p, cnt_top8 / N_RUNS, probs_sum / N_RUNS, digits[j]))

print(f"实验完成: {len(results)} 个(期×位置)样本 × {N_RUNS} 次扰动推算")

# ── 分析：重叠频率 → 命中 ──────────────────────────────────
freq_true, freq_false = [], []
pmean_true, pmean_false = [], []
freq_hit = defaultdict(int); freq_n = defaultdict(int)
for per, p, ff, mm, d_true in results:
    for d in range(10):
        fq = ff[d]
        bucket = round(fq, 1)  # 0.1 频率桶
        freq_n[bucket] += 1
        if d == d_true:
            freq_hit[bucket] += 1
            freq_true.append(fq); pmean_true.append(mm[d])
        else:
            freq_false.append(fq); pmean_false.append(mm[d])

import bisect
def auc(pos, neg):
    if not pos or not neg: return float("nan")
    rank_all = sorted(pos + neg)
    a = 0.0
    for s in pos:
        lo = bisect.bisect_left(rank_all, s)
        eq = bisect.bisect_right(rank_all, s) - lo
        a += lo + 0.5 * eq
    return a / (len(pos) * len(neg))

print(f"\n[核心] P(命中 | 数字进入Top-8的重叠频率)   n_pos={len(freq_true)} n_neg={len(freq_false)}")
print(f"{'频率桶':>7} {'n':>5} {'P(hit)':>8} {'均匀基线':>8}")
for b in sorted(freq_n):
    n = freq_n[b]
    if n >= 10:
        print(f"{b:>7.1f} {n:>5} {freq_hit[b]/n:>8.4f} {'(8/10=0.8候选内的1/10=0.1)':>10}")

print(f"\nAUC(重叠频率→命中) = {auc(freq_true, freq_false):.4f}")
print(f"AUC(平均概率→命中) = {auc(pmean_true, pmean_false):.4f}   [对照维度]")

# 高频 vs 低频极端组
hi = [f for f in freq_true + [] ]
hi_n = sum(1 for per,p,ff,mm,d in results for d2,f in enumerate(ff) if f>=0.95)
hi_h = sum(1 for per,p,ff,mm,d in results for d2,f in enumerate(ff) if f>=0.95 and d2==d)
lo_n = sum(1 for per,p,ff,mm,d in results for d2,f in enumerate(ff) if f<=0.5)
lo_h = sum(1 for per,p,ff,mm,d in results for d2,f in enumerate(ff) if f<=0.5 and d2==d)
print(f"\n极端组: 频率>=0.95(近全重叠): n={hi_n} P(hit)={hi_h/hi_n if hi_n else 0:.4f}")
print(f"        频率<=0.50:           n={lo_n} P(hit)={lo_h/lo_n if lo_n else 0:.4f}")

# ── 功效：频率估计噪声 vs 推算次数 ──────────────────────────
print(f"\n[功效] 重叠频率估计的标准误(SE)=sqrt(p(1-p)/N)：")
for N in (30, 100, 200, 1000, 10**6, 10**8):
    se = (0.8 * 0.2 / N) ** 0.5
    print(f"  N={N:>10,}: SE={se:.5f}")
print("  → N>1000 后 SE<1.4%，再增次数收益平方衰减；上亿次推算无统计必要（收敛于模型后验）")

# ── MC 分布稳定性演示（同一期重复实验的自一致性）─────────────
per0, p0 = results[0][0], results[0][1]
f_first = results[0][2]
pred = mp.predictors[p0]
hist_idx = [i for i, r in enumerate(rows) if r[0] == per0][0]
seq = np.array([r[1 + POS.index(p0)] for r in rows[hist_idx - SEQ_LEN:hist_idx]], dtype=float)
f_second = np.zeros(10)
prev = [getattr(b, "_training", True) for b in pred.blocks]
for b in pred.blocks: b._training = True
try:
    for _ in range(N_RUNS):
        pr = pred._forward_probs(seq)
        f_second[np.argsort(pr)[::-1][:8]] += 1
finally:
    for b, pv in zip(pred.blocks, prev): b._training = pv
f_second /= N_RUNS
print(f"\n[自一致性] 同期同位两次独立 200 次采样频率最大差: {np.max(np.abs(f_first-f_second)):.4f}"
      f"（差异即纯采样噪声，证明多次推算收敛于同一后验）")