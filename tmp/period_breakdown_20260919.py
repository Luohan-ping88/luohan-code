# -*- coding: utf-8 -*-
"""分月战绩统计：按期号(年内天数)切月，输出各位置 Top-8/5/3 命中与全中频率 + 二项显著性。"""
import json, math, sys
from collections import defaultdict

PATH = r"f:\PL5\logs\experience_replay\prediction_records.jsonl"
POS = ["wan", "qian", "bai", "shi", "ge"]
# 排列五每日一期，期号 2026xxx = 年内第 xxx 期 ≈ 年内第 xx 天
MONTH_OF = [31, 59, 90, 120, 151, 181, 212, 243, 273, 304, 334, 365]
def month_of_day(d):
    for i, e in enumerate(MONTH_OF):
        if d <= e:
            return i + 1
    return 12

outcomes = []
per_month = defaultdict(lambda: {"n": 0, "pos8": defaultdict(int), "pos5": defaultdict(int),
                                 "pos3": defaultdict(int), "all8": 0, "all5": 0, "all3": 0})
max_tp = 0
with open(PATH, encoding="utf-8") as f:
    for line in f:
        r = json.loads(line)
        if r.get("kind") != "prediction_outcome":
            continue
        tp = r.get("target_period")
        hr = r.get("hit_results") or {}
        max_tp = max(max_tp, tp or 0)
        day = (tp % 1000) if tp and tp > 10000 else None
        if day is None or not hr:
            continue
        m = month_of_day(day)
        pm = per_month[m]
        pm["n"] += 1
        all8 = all5 = all3 = True
        for p in POS:
            h = hr.get(p) or {}
            for k, key in ((8, "top8_hit"), (5, "top5_hit"), (3, "top3_hit")):
                if h.get(key):
                    pm[f"pos{k}"][p] += 1
            if not h.get("top8_hit"): all8 = False
            if not h.get("top5_hit"): all5 = False
            if not h.get("top3_hit"): all3 = False
        if all8: pm["all8"] += 1
        if all5: pm["all5"] += 1
        if all3: pm["all3"] += 1
        outcomes.append((tp, r.get("recorded_at", "")))

print(f"最大期号: {max_tp} | outcome 总条数: {sum(pm['n'] for pm in per_month.values())} / 177")

def binom_p(x, n, p0):
    """单侧 P(X>=x | Bin(n,p0)) 用正态近似(连续性修正)"""
    if n == 0: return float("nan")
    z = (x - 0.5 - n * p0) / math.sqrt(n * p0 * (1 - p0))
    return 0.5 * math.erfc(z / math.sqrt(2))

P8 = 0.8 ** 5   # random null for all-hit top8
P5 = 0.5 ** 5
P3 = 0.3 ** 5
P8pos, P5pos, P3pos = 0.8, 0.5, 0.3

print(f"\n{'月份':<6}{'n':>4} | {'Top-8全中':>9}{'':12}{'Top-5全中':>9}{'':12}{'Top-3全中':>9} | 位置Top-8命中")
print("-" * 130)
for m in range(3, 10):
    pm = per_month.get(m)
    if not pm or pm["n"] == 0:
        print(f"{m:>4}月   0")
        continue
    n = pm["n"]
    a8, a5, a3 = pm["all8"], pm["all5"], pm["all3"]
    p8, p5, p3 = binom_p(a8, n, P8), binom_p(a5, n, P5), binom_p(a3, n, P3)
    posline = "  ".join(f"{p}:{pm['pos8'][p]/n:.3f}" for p in POS)
    print(f"{m:>4}月 {n:>4} | {a8:>4}/{n:<4}({a8/n:.1%} p={p8:.3f}) {a5:>4}/{n:<4}({a5/n:.1%} p={p5:.3f}) {a3:>4}/{n:<4}({a3/n:.1%} p={p3:.3f}) | {posline}")

# 9月 vs 之前
pre = {m: per_month[m] for m in per_month if m < 9}
sep = per_month.get(9)
def agg(d):
    n = sum(v["n"] for v in d.values())
    a5 = sum(v["all5"] for v in d.values())
    a8 = sum(v["all8"] for v in d.values())
    return n, a5, a8
print("\n=== 9月 vs 1-8月 ===")
for label, d in (("9月", {9: sep}), ("1-8月", pre), ("全部", per_month)):
    n, a5, a8 = agg(d)
    print(f"{label}: n={n}, Top-5全中={a5}({a5/n:.1%}, p_vs_random={binom_p(a5,n,P5):.3f}), "
          f"Top-8全中={a8}({a8/n:.1%}, p_vs_random={binom_p(a8,n,P8):.3f})")

# 滑动窗口：最近 25/50/100 期的全中率（按时按期号倒序）
outs = sorted(outcomes, key=lambda x: x[0])
seq_all8 = []
with open(PATH, encoding="utf-8") as f:
    for line in f:
        r = json.loads(line)
        if r.get("kind") != "prediction_outcome":
            continue
        tp = r.get("target_period"); hr = r.get("hit_results") or {}
        day = (tp % 1000) if tp and tp > 10000 else None
        if day is None or not hr: continue
        ok = all((hr.get(p) or {}).get("top8_hit") for p in POS)
        ok5 = all((hr.get(p) or {}).get("top5_hit") for p in POS)
        seq_all8.append((tp, ok, ok5))
seq_all8.sort()
print("\n=== 按期号时间顺序的滚动全中率 ===")
for w in (25, 50, 100):
    sub = seq_all8[-w:]
    a8 = sum(1 for _, o, _ in sub if o); a5 = sum(1 for _, _, o in sub if o)
    n = len(sub)
    print(f"最近{w}期: 全中Top-8={a8}/{n}({a8/n:.1%})  全中Top-5={a5}/{n}({a5/n:.1%})  [期号 {sub[0][0]}~{sub[-1][0]}]")
print(f"时序上最近20期逐期全中Top-8: {''.join('1' if o else '0' for _, o, _ in seq_all8[-20:])}")