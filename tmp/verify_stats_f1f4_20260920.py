# -*- coding: utf-8 -*-
"""独立复测交付报告 §1 战绩表与统计结论（只读，不改任何台账）。"""
import json
import math
from collections import Counter

PATH = r"f:\PL5\logs\experience_replay\prediction_records.jsonl"
POS = ["wan", "qian", "bai", "shi", "ge"]

outcomes = {}
with open(PATH, encoding="utf-8") as f:
    for line in f:
        r = json.loads(line)
        if r.get("kind") == "prediction_outcome":
            outcomes[int(r["target_period"])] = r

tps = sorted(outcomes)
print(f"outcome 期数 = {len(tps)}  范围 {tps[0]}~{tps[-1]}")

# ── 1) 逐位置 Top-8 / Top-5 命中率 ──────────────────────────────
rate8, rate5 = Counter(), Counter()
n_pos = Counter()
for tp in tps:
    hr = outcomes[tp].get("hit_results") or {}
    for p in POS:
        h = hr.get(p) or {}
        if "top8_hit" in h:
            n_pos[p] += 1
            rate8[p] += int(bool(h.get("top8_hit")))
            rate5[p] += int(bool(h.get("top5_hit")))
print("\n[逐位置命中率]（报告: 万74.6/千79.7/百80.8/十83.1/个76.3 ｜ Top5: 50.3/53.1/54.2/46.3/45.8）")
for p in POS:
    n = n_pos[p]
    print(f"  {p}: Top-8 {rate8[p]}/{n} = {rate8[p]/n*100:.1f}%   Top-5 {rate5[p]}/{n} = {rate5[p]/n*100:.1f}%")

# ── 2) 期级全中频率 ─────────────────────────────────────────────
def allhit(rate_key, window):
    seq = tps[-window:] if window else tps
    n = k = 0
    for tp in seq:
        hr = outcomes[tp].get("hit_results") or {}
        if all((hr.get(p) or {}).get(rate_key) is not None for p in POS):
            n += 1
            k += all(bool((hr.get(p) or {}).get(rate_key)) for p in POS)
    return k, n

print("\n[期级全中频率]（报告 Top-8: 全史31.1%/近100 29.0%/近50 30.0%/近25 32.0% ｜ Top-5: 5.1/5.0/10/12）")
for label, key in (("Top-8", "top8_hit"), ("Top-5", "top5_hit")):
    for w in (None, 100, 50, 25):
        k, n = allhit(key, w)
        print(f"  {label} {'全史' if w is None else f'近{w}'}: {k}/{n} = {k/n*100:.1f}%")

# ── 3) 精确二项检验 p 值 ────────────────────────────────────────
def binom_sf(k, n, p0):
    """P(X >= k), X~Bin(n,p0)，精确求和。"""
    def pm(i):
        return math.comb(n, i) * p0**i * (1 - p0) ** (n - i)
    return sum(pm(i) for i in range(k, n + 1))

p8 = 0.8
p5 = 0.5
print("\n[精确二项检验]（报告: 近50 Top-5 全中 p≈0.009 ｜ 近25 p≈0.024）")
for w, k in ((50, 5), (25, 3)):
    p0 = p5 ** 5
    p = binom_sf(k, w, p0)
    print(f"  Top-5 近{w}: 观测 {k}/{w}, H0 p0=0.5^5={p0:.5f}, P(X>={k}) = {p:.4f}")

k8, n8 = allhit("top8_hit", None)
p0_8 = p8 ** 5
print(f"  Top-8 全史: 观测 {k8}/{n8} = {k8/n8*100:.1f}%, 随机基线 0.8^5 = {p0_8:.4f} ({p0_8*100:.1f}%), "
      f"P(X>={k8}) = {binom_sf(k8, n8, p0_8):.3f}")

# ── 4) 92.2% 口径复核 ───────────────────────────────────────────
print("\n[口径复核] '3期至少2期全中' 等价单位置命中：")
q_half = 0.5
print(f"  若要求 P(Bin(3,q)>=2) >= 0.5 -> q>=0.5 -> p >= 0.5^(1/5) = {q_half**0.2*100:.1f}%")
q_two3 = 2 / 3
print(f"  若要求 E[全中期数] = 3q >= 2 -> q >= 2/3 -> p >= (2/3)^(1/5) = {q_two3**0.2*100:.1f}%  ← 报告 92.2% 出处")
