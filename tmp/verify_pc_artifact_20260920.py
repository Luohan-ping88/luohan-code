# -*- coding: utf-8 -*-
"""验证 selectivity 曲线的口径混杂假设：archive probabilities 维度（8 vs 10）分布、
两口径期的全中率差异、同口径内的真实区分度。"""
import json
import sys

import numpy as np

sys.path.insert(0, r"f:\PL5")

arch = json.loads(open(r"f:\PL5\data\archive\prediction_archive.json", encoding="utf-8").read())
POS = ["wan", "qian", "bai", "shi", "ge"]

recs, outs = {}, {}
for line in open(r"f:\PL5\logs\experience_replay\prediction_records.jsonl", encoding="utf-8"):
    r = json.loads(line)
    if r.get("kind") == "prediction":
        recs[int(r["target_period"])] = r
    elif r.get("kind") == "prediction_outcome":
        outs[int(r["target_period"])] = r

# 1) 维度分布
dims = {}
for k, r in arch.items():
    try:
        if not (r.get("reconciled") and r.get("actual")):
            continue
        ds = tuple(len((r["predictions"].get(p) or {}).get("probabilities") or []) for p in POS)
        dims.setdefault(ds, []).append(int(r["period"]))
    except (KeyError, TypeError, ValueError):
        continue
for ds, pers in sorted(dims.items(), key=lambda x: -len(x[1])):
    print(f"probabilities 维度组合 {ds}: {len(pers)} 期  例: {sorted(pers)[:3]}...{sorted(pers)[-2:]}")

# 2) 分口径的全中率
for ds, pers in dims.items():
    h8 = h5 = n = 0
    for per in pers:
        o = outs.get(per)
        if not o or not o.get("hit_results"):
            continue
        hr = o["hit_results"]
        n += 1
        if all((hr.get(p) or {}).get("top8_hit") for p in POS):
            h8 += 1
        if all((hr.get(p) or {}).get("top5_hit") for p in POS):
            h5 += 1
    if n:
        print(f"  维度{ds}: n={n} 全中Top-8={h8/n:.3f} 全中Top-5={h5/n:.3f}")

# 3) 同口径（8维）内重跑 selectivity：按 sum8 均值（mean8）排序
pairs = []
for k, r in arch.items():
    try:
        per = int(r["period"])
        if not (r.get("reconciled") and r.get("actual")):
            continue
        ds = [len((r["predictions"].get(p) or {}).get("probabilities") or []) for p in POS]
        if set(ds) != {8}:
            continue
        o = outs.get(per)
        if not o or not o.get("hit_results"):
            continue
        hr = o["hit_results"]
        sums8 = [sum(r["predictions"][p]["probabilities"]) for p in POS]
        hit8 = all((hr.get(p) or {}).get("top8_hit") for p in POS)
        pairs.append((float(np.prod(sums8)), hit8))
    except (KeyError, TypeError, ValueError):
        continue

print(f"\n[同口径 8 维] n={len(pairs)}")
if pairs:
    arr = sorted(pairs, key=lambda x: -x[0])
    n = len(arr); base = sum(1 for _, h in arr if h) / n
    # AUC
    import bisect
    rank_all = sorted([s for s, _ in arr])
    pos_ = [s for s, h in arr if h]; neg_ = [s for s, h in arr if not h]
    auc = sum(bisect.bisect_left(rank_all, s) + 0.5 * (bisect.bisect_right(rank_all, s) - bisect.bisect_left(rank_all, s)) for s in pos_) / (len(pos_) * len(neg_)) if pos_ and neg_ else float("nan")
    print(f"  全中率基线={base:.3f}  AUC(prod8)={auc:.4f}")
    for cov in (0.5, 0.4, 0.33, 0.25, 0.15):
        k2 = max(1, int(n * cov))
        hits = sum(1 for _, h in arr[:k2] if h)
        print(f"  覆盖{cov:.0%}: τ={arr[:k2][-1][0]:.3f} 条件全中={hits/k2:.3f} (x{hits/k2/base:.2f})")

# 4) 台账 period_confidence 的 prod8 分布（确认 1.0 混杂来源）
pc_vals = []
for per, s in recs.items():
    pc = s.get("period_confidence") or {}
    if "prod8" in pc:
        pc_vals.append((per, pc["prod8"]))
    elif "mean8" in pc:
        pc_vals.append((per, pc["mean8"]))
n1 = sum(1 for _, v in pc_vals if v >= 0.999)
print(f"\n台账 period_confidence 期数={len(pc_vals)}  其中 ≥0.999 的期数={n1}")