# -*- coding: utf-8 -*-
"""B2 选择性出注回测 v2：F1 回补后全量 period_confidence 数据上的 selectivity-yield 曲线。
分数口径：prod8 / mean8 / min8（原始）+ cal_top8_all5（A1 校准，29 期子集）。
判定：是否存在"覆盖率≤40% 且 条件全中(Top-8)≥60%"工作点。"""
import json
import sys

import numpy as np

sys.path.insert(0, r"f:\PL5")
from src.core.models.calibration_matrix import POSITIONS  # noqa: E402
from src.core.models.calibration_matrix import CalibrationMatrix  # noqa: E402

# ── 收集：(period, score_dict, all8_hit, all5_hit) ──────────────
recs = {}
for line in open(r"f:\PL5\logs\experience_replay\prediction_records.jsonl", encoding="utf-8"):
    r = json.loads(line)
    if r.get("kind") == "prediction":
        recs[int(r["target_period"])] = r
outs = {}
for line in open(r"f:\PL5\logs\experience_replay\prediction_records.jsonl", encoding="utf-8"):
    r = json.loads(line)
    if r.get("kind") == "prediction_outcome":
        outs[int(r["target_period"])] = r

data = []  # (per, scores, hit8, hit5)
for per, s in recs.items():
    o = outs.get(per)
    if not o or not o.get("hit_results"):
        continue
    pc = s.get("period_confidence") or {}
    hr = o["hit_results"]
    hit8 = all((hr.get(p) or {}).get("top8_hit") for p in POSITIONS)
    hit5 = all((hr.get(p) or {}).get("top5_hit") for p in POSITIONS)
    # A1 校准口径（有 fused_probs 的期现算）
    cal_score = None
    if s.get("contract_used") is not None and pc:
        pass  # 快照不含 fused_probs，校准分在下方 archive 源计算
    if pc:
        data.append((per, pc, hit8, hit5))
print(f"有 period_confidence 且已对账: {len(data)} 期")

# archive 源的校准分数（29 期）
arch = json.loads(open(r"f:\PL5\data\archive\prediction_archive.json", encoding="utf-8").read())
cm = CalibrationMatrix.load()
cal_data = []
for k, r in arch.items():
    try:
        if not (r.get("reconciled") and r.get("actual")):
            continue
        preds = r.get("predictions") or {}
        fps = {p: (preds.get(p) or {}).get("fused_probs") or [] for p in POSITIONS}
        if not all(len(fps[p]) >= 10 for p in POSITIONS) or cm is None:
            continue
        conf = cm.period_confidence(fps)
        if conf is None:
            continue
        actual = r["actual"]
        hit8 = all(int(actual[p]) in ((preds.get(p) or {}).get("top_k") or [])[:8] for p in POSITIONS)
        cal_data.append((int(r["period"]), conf["cal_top8_all5"], hit8))
    except (KeyError, TypeError, ValueError):
        continue
print(f"校准口径可用期: {len(cal_data)}")

def curve(pairs, label, target="hit8"):
    """pairs=[(score, hit)] → 覆盖率-条件命中率曲线 + AUC"""
    arr = sorted(pairs, key=lambda x: -x[0])
    n = len(arr)
    total_hits = sum(1 for _, h in arr if h)
    base = total_hits / n
    # AUC
    pos = [s for s, h in arr if h]; neg = [s for s, h in arr if not h]
    import bisect
    rank_all = sorted([s for s, _ in arr])
    auc = 0.0
    for s in pos:
        lo = bisect.bisect_left(rank_all, s); eq = bisect.bisect_right(rank_all, s) - lo
        auc += lo + 0.5 * eq
    auc /= (len(pos) * len(neg)) if pos and neg else 1
    print(f"\n[{label}] n={n} 全中率={base:.3f}  AUC={auc:.4f}")
    print(f"  {'覆盖率':>7} {'阈值τ':>8} {'条件全中率':>9} {'提升x':>6}")
    for cov in (1.0, 0.75, 0.6, 0.5, 0.4, 0.33, 0.25, 0.15):
        k = max(1, int(n * cov))
        sub = arr[:k]
        hits = sum(1 for _, h in sub if h)
        tau = sub[-1][0]
        print(f"  {cov:>7.0%} {tau:>8.3f} {hits/k:>9.3f} {hits/k/base:>6.2f}")
    return auc

# 三个原始口径 + 校准口径
for key, label in (("prod8", "prod8 原始"), ("mean8", "mean8 原始"), ("min8", "min8 原始")):
    pairs = [(pc[key], h8) for _, pc, h8, _ in data if key in pc]
    if len(pairs) >= 50:
        curve(pairs, label)

if cal_data:
    curve([(s, h) for _, s, h in cal_data], "cal_top8_all5 校准(A1)")

# 交叉：top5 全中口径（客户体验目标）
pairs5 = [(pc.get("prod8", 0), h5) for _, pc, _, h5 in data if "prod8" in pc]
if pairs5:
    print(f"\n[prod8 → Top-5 全中(客户口径)] n={len(pairs5)}")
    arr = sorted(pairs5, key=lambda x: -x[0])
    n = len(arr); base = sum(1 for _, h in arr if h) / n
    print(f"  基线 Top-5 全中率={base:.3f}")
    for cov in (1.0, 0.5, 0.33, 0.2):
        k = max(1, int(n * cov))
        hits = sum(1 for _, h in arr[:k] if h)
        print(f"  覆盖{cov:.0%}: 条件全中率={hits/k:.3f} (x{hits/k/base:.2f}) τ={arr[:k][-1][0]:.3f}")