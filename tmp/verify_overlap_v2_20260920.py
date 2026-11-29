# -*- coding: utf-8 -*-
"""验证v2：52期完整逐模型数据（models/prediction_history.json）上的重叠-可靠性检验。
维度：① 6模型 overlap(k) → P(hit|k)；② ensemble fused_probs 概率 → P(hit|概率分位)（校准）。
配对真实开奖：logs/experience_replay/prediction_records.jsonl 的 outcome。"""
import json, math
from collections import defaultdict

POS = ["wan", "qian", "bai", "shi", "ge"]
MODELS = ["stacking", "hmm", "copula", "bsts", "mamba", "itransformer"]

hist = json.load(open(r"f:\PL5\models\prediction_history.json", encoding="utf-8"))
outs = {}
for line in open(r"f:\PL5\logs\experience_replay\prediction_records.jsonl", encoding="utf-8"):
    r = json.loads(line)
    if r.get("kind") == "prediction_outcome":
        outs[int(r["target_period"])] = r.get("actual_outcome") or []

pairs = []
for h in hist:
    per = int(h["period"])
    if per in outs and h.get("predictions"):
        pairs.append((per, h["predictions"], outs[per]))
print(f"prediction_history={len(hist)}  可配对outcome={len(pairs)}")

# ── ① 模型重叠 ──────────────────────────────────────────────
by_k_hit, by_k_n = defaultdict(int), defaultdict(int)
# ── ② fused_probs 概率（10维，按数字索引）──────────────────────
by_p_hit, by_p_n = defaultdict(int), defaultdict(int)   # 概率十分位
prob_true, prob_false = [], []  # 真实数字的概率 vs 非真实数字的概率（AUC 用）

for per, preds, act in pairs:
    for i, p in enumerate(POS):
        if i >= len(act) or p not in preds:
            continue
        d_true = act[i]
        mt = preds[p].get("model_top_k") or {}
        fp = preds[p].get("fused_probs") or []
        for d in range(10):
            k = sum(1 for m in MODELS if d in (mt.get(m) or []))
            by_k_n[k] += 1
            if d == d_true:
                by_k_hit[k] += 1
        if len(fp) >= 10:
            for d in range(10):
                decile = min(int(fp[d] * 100) // 1, 99)  # 0.01 精度桶
                key = round(fp[d], 2)
                by_p_n[key] += 1
                if d == d_true:
                    by_p_hit[key] += 1
                    prob_true.append(fp[d])
                else:
                    prob_false.append(fp[d])

print(f"\n[①] P(命中 | overlap=k)，n_pos={sum(by_k_hit.values())}")
print(f"{'k':>2} {'n':>6} {'P(hit|k)':>9}")
for k in sorted(by_k_n):
    n = by_k_n[k]; h = by_k_hit[k]
    print(f"{k:>2} {n:>6} {h/n if n else 0:>9.4f}")

# ── AUC（overlap 维度）──
import bisect
def auc(pos, neg):
    if not pos or not neg: return float("nan")
    rank_all = sorted(pos + neg)
    a = sum(bisect.bisect_left(rank_all, s) + 0.5*(bisect.bisect_right(rank_all,s)-bisect.bisect_left(rank_all,s)) for s in pos)
    return a/(len(pos)*len(neg))

pos_s, neg_s = [], []
for per, preds, act in pairs:
    for i, p in enumerate(POS):
        if i >= len(act): continue
        mt = preds[p].get("model_top_k") or {}
        for d in range(10):
            k = sum(1 for m in MODELS if d in (mt.get(m) or []))
            (pos_s if d == act[i] else neg_s).append(k)
print(f"[①] AUC(overlap→hit) = {auc(pos_s, neg_s):.4f}  (n_pos={len(pos_s)})")

# ── ② 概率校准 ──
print(f"\n[②] fused_probs 概率校准：P(hit | 概率桶)  （完美校准 → P(hit)≈p，均匀基线 p=0.1）")
print(f"{'概率桶':>8} {'n':>6} {'实测P(hit)':>10} {'偏差(pp)':>9}")
for key in sorted(by_p_n):
    n = by_p_n[key]; h = by_p_hit[key]
    if n >= 30:
        print(f"{key:>8.2f} {n:>6} {h/n:>10.4f} {(h/n-key)*100:>+9.1f}")

print(f"\n[②] AUC(概率→hit) = {auc(prob_true, prob_false):.4f}  (n_pos={len(prob_true)}, n_neg={len(prob_false)})")
import statistics as st
if prob_true and prob_false:
    print(f"  真实数字平均概率={st.mean(prob_true):.4f}  非真实平均概率={st.mean(prob_false):.4f}")

# ── ③ 高重叠组合检验：k=6 数字组 vs k<=3 组 ──
print(f"\n[③] 极端组对比")
for lo, hi, label in [(6, 6, "k=6（全模型一致）"), (0, 3, "k<=3（少数模型）")]:
    n = sum(by_k_n[k] for k in range(lo, hi+1))
    h = sum(by_k_hit[k] for k in range(lo, hi+1))
    print(f"  {label}: n={n}  P(hit)={h/n if n else 0:.4f}")
n6, h6 = by_k_n[6], by_k_hit[6]
n3, h3 = sum(by_k_n[k] for k in range(4)), sum(by_k_hit[k] for k in range(4))
if n6 and n3:
    # 两比例 z 检验
    p1, p2 = h6/n6, h3/n3
    pp = (h6+h3)/(n6+n3)
    z = (p1-p2)/math.sqrt(pp*(1-pp)*(1/n6+1/n3))
    print(f"  z检验(k=6 vs k<=3): z={z:.2f}  ({'显著' if abs(z)>1.96 else '不显著'}@0.05)")