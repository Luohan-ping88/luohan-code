# -*- coding: utf-8 -*-
"""B2 最终判定：fused_probs 新口径分数（原始 + A1 校准）的 selectivity-yield 曲线（29 期全样本）。"""
import json
import sys

import numpy as np

sys.path.insert(0, r"f:\PL5")
from src.core.models.calibration_matrix import POSITIONS, CalibrationMatrix  # noqa: E402

arch = json.loads(open(r"f:\PL5\data\archive\prediction_archive.json", encoding="utf-8").read())
cm = CalibrationMatrix.load()

raw, cal = [], []
for k, r in arch.items():
    try:
        if not (r.get("reconciled") and r.get("actual")):
            continue
        preds = r.get("predictions") or {}
        fps = {p: (preds.get(p) or {}).get("fused_probs") or [] for p in POSITIONS}
        if not all(len(fps[p]) >= 10 for p in POSITIONS):
            continue
        actual = r["actual"]
        hit8 = all(int(actual[p]) in ((preds.get(p) or {}).get("top_k") or [])[:8] for p in POSITIONS)
        sums8 = [sum(sorted(fps[p], reverse=True)[:8]) for p in POSITIONS]
        raw.append((float(np.prod(sums8)), hit8))
        if cm and cm.is_ready():
            conf = cm.period_confidence(fps)
            if conf:
                cal.append((conf["cal_top8_all5"], hit8))
    except (KeyError, TypeError, ValueError):
        continue

print(f"新口径样本: raw={len(raw)} cal={len(cal)}")

import bisect

def report(pairs, label):
    arr = sorted(pairs, key=lambda x: -x[0])
    n = len(arr)
    base = sum(1 for _, h in arr if h) / n
    rank_all = sorted([s for s, _ in arr])
    pos_ = [s for s, h in arr if h]
    neg_ = [s for s, h in arr if not h]
    auc = (
        sum(bisect.bisect_left(rank_all, s) + 0.5 * (bisect.bisect_right(rank_all, s) - bisect.bisect_left(rank_all, s)) for s in pos_)
        / (len(pos_) * len(neg_))
        if pos_ and neg_ else float("nan")
    )
    print(f"\n[{label}] n={n} 全中基线={base:.3f} AUC={auc:.4f}")
    print(f"  分数分布: min={min(s for s,_ in arr):.4f} max={max(s for s,_ in arr):.4f}（有真实变异）")
    for cov in (1.0, 0.6, 0.5, 0.4, 0.33, 0.25):
        k2 = max(1, int(n * cov))
        sub = arr[:k2]
        hits = sum(1 for _, h in sub if h)
        print(f"  覆盖{cov:.0%}: τ={sub[-1][0]:.4f} 条件全中率={hits/k2:.3f} (x{hits/k2/base:.2f})")

report(raw, "fused_probs prod8（新口径·原始）")
report(cal, "cal_top8_all5（A1 校准）")