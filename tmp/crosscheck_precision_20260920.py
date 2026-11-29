# -*- coding: utf-8 -*-
"""计算精度交叉验证：用台账实际开奖 + 存储候选独立重算 top8/5/3 命中，与 hit_results 比对；
同时校验候选列表合法性（长度/重复/类型），并核对 outcome 与 prediction 快照的候选一致性。"""
import json, sys
from collections import Counter

PATH = r"f:\PL5\logs\experience_replay\prediction_records.jsonl"
POS = ["wan", "qian", "bai", "shi", "ge"]

outcomes = {}   # tp -> {"actual": [...], "hr": {...}, "src": ...}
snapshots = {}  # tp -> prediction 快照
with open(PATH, encoding="utf-8") as f:
    for line in f:
        r = json.loads(line)
        k = r.get("kind")
        tp = r.get("target_period")
        if k == "prediction_outcome":
            outcomes[tp] = {"actual": r.get("actual_outcome") or [],
                            "hr": r.get("hit_results") or {}}
        elif k == "prediction":
            snapshots[tp] = r

overlap = sorted(set(outcomes) & set(snapshots))
print(f"outcome={len(outcomes)}  snapshot={len(snapshots)}  overlap={len(overlap)}")

# ── 1) 逐期交叉验证（用 ensemble 候选重算 vs 台账 hr ──────────────────
mismatch = []
pos_mismatch = Counter()
digits_issues = []
per_pos_store = Counter()
for tp in overlap:
    o = outcomes[tp]; s = snapshots[tp]
    ens = (s.get("per_strategy_topk") or {}).get("ensemble") or {}
    act = o["actual"]; hr = o["hr"]
    for i, p in enumerate(POS):
        tk = ens.get(p)
        if tk is None:
            continue
        per_pos_store[p] += 1
        # 候选合法性
        if len(tk) != len(set(tk)) or len(tk) < 8:
            digits_issues.append((tp, p, tk))
        if not act or i >= len(act):
            continue
        av = act[i]
        exp = {"top8": int(av in tk[:8]), "top5": int(av in tk[:5]), "top3": int(av in tk[:3])}
        got = {k2: int(bool((hr.get(p) or {}).get(k2))) for k2 in ("top8_hit", "top5_hit", "top3_hit")}
        for label, key in (("top8","top8_hit"), ("top5","top5_hit"), ("top3","top3_hit")):
            if exp[label] != got[key]:
                pos_mismatch[key] += 1
                mismatch.append((tp, p, label, av, tk, exp[label], got[key]))

print(f"\n[1] ensemble 候选重算 vs 台账 hr 不一致: {len(mismatch)} 处")
for tp, p, label, av, tk, e, g in mismatch[:15]:
    print(f"  {tp} {p} {label}: actual={av} 算得={e} 台账={g}  tk={tk}")

# ── 2) 候选合法性 ────────────────────────────────────────────────────
print(f"\n[2] ensemble 候选重复/不足8位: {len(digits_issues)} 处")
mm = 0
for tp, p, tk in digits_issues[:10]:
    mm += 1
    print(f"  {tp} {p}: len={len(tk)} uniq={len(set(tk))} tk={tk}")
if not digits_issues:
    print("  无（全部 8 位且无重复）")

# ── 3) per_model_topk 候选合法性（提权/降权依据）──────────────────────
model_issues = 0
model_len_counter = Counter()
for tp, s in snapshots.items():
    pm = s.get("per_model_topk") or {}
    for p, mdl in pm.items():
        for m, tk in mdl.items():
            model_len_counter[len(tk)] += 1
            if len(tk) != 8 or len(tk) != len(set(tk)) or any(not isinstance(d, int) for d in tk):
                model_issues += 1
                if model_issues <= 8:
                    print(f"  [3] {tp} {p} {m}: len={len(tk)} uniq={len(set(tk))} tk={tk}")
print(f"[3] per_model_topk 候选非法(非8位/含重复/非int): {model_issues} 处; 长度分布={dict(model_len_counter)}")

# ── 4) 类型精度：actual 是否为 int、候选是否混入 float/str ───────────
type_issues = 0
for tp, s in snapshots.items():
    ens = (s.get("per_strategy_topk") or {}).get("ensemble") or {}
    pm = s.get("per_model_topk") or {}
    for p, tk in ens.items():
        if any(not isinstance(d, int) for d in tk):
            type_issues += 1
    for p, mdl in pm.items():
        for m, tk in mdl.items():
            if any(not isinstance(d, int) for d in tk):
                type_issues += 1
print(f"[4] 候选含非 int 类型(浮点/字符串混入): {type_issues} 处")

# ── 5) outcome 命中率记账问题：hr 是否按位置键齐全 ─────────────────────
hr_incomplete = [tp for tp, o in outcomes.items()
                 if len(o["hr"]) < 5 or any(not isinstance(v, dict) for v in o["hr"].values())]
print(f"[5] outcome hr 位置键不全/非dict: {len(hr_incomplete)} 期, 例: {hr_incomplete[:5]}")

# ── 6) 存档 predictions vs 台账 ensemble 候选一致性（命中源错位风险）──
# 命中由 archive 的 predictions 计算(auto_scheduler_v8:3770)，而台账冻结 per_strategy_topk；
# 若两处候选不同，会产出『台账hr与台账候选不一致』的永久性口径错位。
print("\n[6] 已对账期中有候选快照的比例:", f"{len(overlap)}/{len(outcomes)} — "
      f"其余 {len(outcomes)-len(overlap)} 期台账内无候选快照，无法从台账自证命中正确性（命中源在 archive）。")