# -*- coding: utf-8 -*-
"""验证：候选重叠计数（模型间一致性）是否携带命中率信息。
数据：logs/experience_replay/prediction_records.jsonl（回补后 179 期快照 + outcome）。
命题（客户）：数字被重复映射出的次数越多 → 越可靠、命中率越高。
方法：对每个 (期,位置,数字d)，overlap(d)=把 d 选入 top-8 的模型数(0~6)；
      统计 P(d=真实开奖数字 | overlap=k) 及单调性/AUC/卡方。
零假设：模型选择与开奖独立时，overlap 不携带信息（P(hit|k) 与 k 无关）。"""
import json, math
from collections import defaultdict

PATH = r"f:\PL5\logs\experience_replay\prediction_records.jsonl"
POS = ["wan", "qian", "bai", "shi", "ge"]
MODELS = ["stacking", "hmm", "copula", "bsts", "mamba", "itransformer"]

snaps, outs = {}, {}
for line in open(PATH, encoding="utf-8"):
    r = json.loads(line)
    k = r.get("kind"); tp = r.get("target_period")
    if k == "prediction":
        snaps[tp] = r
    elif k == "prediction_outcome":
        outs[tp] = r

pairs = [(tp, s, o) for tp, s in snaps.items() for o in [outs.get(tp)] if o and o.get("actual_outcome")]
print(f"快照={len(snaps)} 对账={len(outs)} 可配对={len(pairs)}")

# 过滤 per_model_topk 不完整的期（2026222 批次 top3）
full, partial = [], 0
for tp, s, o in pairs:
    pm = s.get("per_model_topk") or {}
    ok = all(
        p in pm and all(len(pm[p].get(m) or []) >= 8 for m in MODELS)
        for p in POS
    )
    if ok:
        full.append((tp, s, o))
    else:
        partial += 1
print(f"六模型×5位置×8位完整期={len(full)}  不完整剔除={partial}")

# 统计：P(hit | overlap=k)（digit 粒度）
by_k_hit = defaultdict(int); by_k_n = defaultdict(int)
pos_k_hit = defaultdict(int); pos_k_n = defaultdict(int)   # 分位置
ens_rank_hit = defaultdict(int); ens_rank_n = defaultdict(int)  # ensemble 排名 vs 命中（对照）
for tp, s, o in full:
    pm = s.get("per_model_topk") or {}
    ens = (s.get("per_strategy_topk") or {}).get("ensemble") or {}
    act = o["actual_outcome"]
    for i, p in enumerate(POS):
        if i >= len(act):
            continue
        d_true = act[i]
        for d in range(10):
            k = sum(1 for m in MODELS if d in (pm[p].get(m) or []))
            by_k_n[k] += 1
            pos_k_n[(p, k)] += 1
            if d == d_true:
                by_k_hit[k] += 1
                pos_k_hit[(p, k)] += 1
        # ensemble 排名对照（同一数据，概率排序维度）
        tk = ens.get(p) or []
        if d_true in tk:
            rk = tk.index(d_true)
            ens_rank_n[rk] += 1; ens_rank_hit[rk] += 1

print(f"\n[核心] P(数字=真实开奖 | overlap=k)  —— k=把该数字选入top-8的模型数")
print(f"{'k':>2} {'n_digit':>8} {'hits':>7} {'P(hit|k)':>9} {'Bin(6,.8)期望频率':>16}")
binom68 = [math.comb(6, j) * 0.8**j * 0.2**(6-j) for j in range(7)]
for k in range(7):
    n = by_k_n[k]; h = by_k_hit[k]
    p_ = h / n if n else float("nan")
    print(f"{k:>2} {n:>8} {h:>7} {p_:>9.4f} {binom68[k]:>16.4f}")

# 卡方：k 分布 vs 二项(6,0.8)（模型间近似独立时）
tot = sum(by_k_n.values())
chi2 = sum((by_k_n[k] - tot * binom68[k])**2 / (tot * binom68[k]) for k in range(7) if tot * binom68[k] > 1)
print(f"\n[分布] overlap 分布 vs Binomial(6,0.8): chi2={chi2:.1f} (df≈6, 临界值12.6@0.05)")
print(f"  → chi2 大=模型间强相关/非独立（同数据同特征训练，预期相关）")

# AUC：overlap 作为分数预测 digit=真实
# 手工 AUC（正例=真实数字的 overlap，负例=非真实数字的 overlap）
pos_scores, neg_scores = [], []
for tp, s, o in full:
    pm = s.get("per_model_topk") or {}
    act = o["actual_outcome"]
    for i, p in enumerate(POS):
        if i >= len(act):
            continue
        for d in range(10):
            k = sum(1 for m in MODELS if d in (pm[p].get(m) or []))
            (pos_scores if d == act[i] else neg_scores).append(k)
n1, n0 = len(pos_scores), len(neg_scores)
rank_all = sorted(pos_scores + neg_scores)
# rank-based AUC
import bisect
auc = 0.0
for s_ in pos_scores:
    less = bisect.bisect_left(rank_all, s_)
    eq = bisect.bisect_right(rank_all, s_) - less
    auc += less + 0.5 * eq
auc /= (n1 * n0)
print(f"\n[AUC] overlap→命中: AUC={auc:.4f} (正例n={n1}, 负例n={n0}; 0.5=无信息, 1=完美)")

# ensemble 排名对照
print(f"\n[对照] ensemble 排名位置 vs 命中分布（同一批数据）")
for rk in sorted(ens_rank_n):
    n = ens_rank_n[rk]
    print(f"  rank {rk+1}: n={n}  占比={n/sum(ens_rank_n.values()):.3f}")

# 分位置 P(hit|k) 摘要（top k=6 vs k<=4 差）
print(f"\n[分位置] P(hit|k=6) - P(hit|k<=4):")
for p in POS:
    h6, n6 = pos_k_hit[(p, 6)], pos_k_n[(p, 6)]
    hlo = sum(pos_k_hit[(p, k)] for k in range(5)); nlo = sum(pos_k_n[(p, k)] for k in range(5))
    if n6 and nlo:
        print(f"  {p}: k=6 → {h6/n6:.4f} (n={n6})   k<=4 → {hlo/nlo:.4f} (n={nlo})   Δ={h6/n6-hlo/nlo:+.4f}")