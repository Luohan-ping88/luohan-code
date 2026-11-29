# -*- coding: utf-8 -*-
"""A1 校准矩阵样本外评估：rolling 最后 K 期，每期仅用之前期拟合 isotonic → 校准当期概率。
指标：ECE（期望校准误差）、可靠性桶、top8 覆盖概率 vs 实际命中率跟踪。"""
import json
import math
import sys

import numpy as np

sys.path.insert(0, r"f:\PL5")
from src.core.models.calibration_matrix import (  # noqa: E402
    POSITIONS,
    CalibrationMatrix,
    _collect_samples,
)

ARCH = json.loads(open(r"f:\PL5\data\archive\prediction_archive.json", encoding="utf-8").read())

# 提取可用期（有 fused_probs + reconciled）
avail = []
for k, r in ARCH.items():
    try:
        per = int(r["period"])
        preds = r.get("predictions") or {}
        if r.get("reconciled") and r.get("actual") and all(
            len((preds.get(p) or {}).get("fused_probs") or []) >= 10 for p in POSITIONS
        ):
            avail.append((per, r))
    except (KeyError, TypeError, ValueError):
        continue
avail.sort()
print(f"可用期: {len(avail)} [{avail[0][0]}~{avail[-1][0]}]")

K_TEST = 10  # 样本外测试期数
train_base = avail[:-K_TEST]
test = avail[-K_TEST:]
print(f"训练池 {len(train_base)} 期 + 滚动测试 {K_TEST} 期")

def ece(pairs, n_bins=8):
    """pairs=[(p, y)] → ECE + 桶明细"""
    ps = np.array([p for p, _ in pairs]); ys = np.array([y for _, y in pairs])
    edges = np.linspace(0, 1, n_bins + 1)
    e = 0.0; rows = []
    for i in range(n_bins):
        m = (ps >= edges[i]) & (ps < edges[i + 1] if i < n_bins - 1 else ps <= edges[i + 1])
        if m.sum() < 5:
            continue
        pm, ym = ps[m].mean(), ys[m].mean()
        e += m.sum() / len(ps) * abs(pm - ym)
        rows.append((edges[i], edges[i + 1], int(m.sum()), pm, ym))
    return e, rows

raw_pairs, cal_pairs = [], []
raw_top8_err, cal_top8_err = [], []  # 期×位置 top8 覆盖概率 vs 实际命中(0/1)

for per, rec in test:
    # 用 < per 的期拟合（防泄漏）
    samples, meta = _collect_samples({str(p): r for p, r in avail if p < per}, max_period=None)
    cm = CalibrationMatrix()
    if not cm.fit(samples, meta=meta) or not cm.is_ready():
        print(f"  期 {per}: 训练样本不足，跳过")
        continue
    preds = rec["predictions"]
    for p in POSITIONS:
        fp = [float(x) for x in preds[p]["fused_probs"]]
        d_true = int(rec["actual"][p])
        raw = fp
        cal = cm.calibrate_probs(p, fp)
        for d in range(10):
            raw_pairs.append((raw[d], 1 if d == d_true else 0))
            cal_pairs.append((cal[d], 1 if d == d_true else 0))
        r8 = sum(sorted(raw, reverse=True)[:8])
        c8 = sum(sorted(cal, reverse=True)[:8])
        hit = 1 if d_true in sorted(range(10), key=lambda d: -raw[d])[:8] else 0
        raw_top8_err.append((r8, hit))
        cal_top8_err.append((c8, hit))

print(f"\n样本外对数: raw={len(raw_pairs)} cal={len(cal_pairs)}")
e_raw, rows_raw = ece(raw_pairs)
e_cal, rows_cal = ece(cal_pairs)
print(f"\n[ECE] 原始概率: {e_raw:.4f}  →  校准后: {e_cal:.4f}  ({'改善' if e_cal<e_raw else '未改善'})")

print(f"\n[可靠性桶] 原始（p 区间 | n | 平均p | 实测频率）")
for lo, hi, n, pm, ym in rows_raw:
    print(f"  {lo:.2f}~{hi:.2f} | n={n:>4} | p̄={pm:.4f} | 实测={ym:.4f} | Δ={100*(pm-ym):+.1f}pp")
print(f"[可靠性桶] 校准后")
for lo, hi, n, pm, ym in rows_cal:
    print(f"  {lo:.2f}~{hi:.2f} | n={n:>4} | p̄={pm:.4f} | 实测={ym:.4f} | Δ={100*(pm-ym):+.1f}pp")

# 期级 top8 覆盖概率跟踪：预测概率均值 vs 实际命中率
rp = np.mean([p for p, _ in raw_top8_err]); rh = np.mean([h for _, h in raw_top8_err])
cp = np.mean([p for p, _ in cal_top8_err]); ch = np.mean([h for _, h in cal_top8_err])
print(f"\n[期级 Top-8 覆盖] 原始: 预测均值={rp:.4f} vs 实际命中率={rh:.4f} (|Δ|={abs(rp-rh):.4f})")
print(f"[期级 Top-8 覆盖] 校准: 预测均值={cp:.4f} vs 实际命中率={ch:.4f} (|Δ|={abs(cp-ch):.4f})")

# 全量拟合（生产用）+ 落盘验证
cm_full = CalibrationMatrix()
ok = cm_full.fit_from_archive()
if ok and cm_full.is_ready():
    saved = cm_full.save()
    print(f"\n[生产拟合] {len(avail)} 期全量: 保存={saved}")
    print(f"  meta: {json.dumps(cm_full.meta(), ensure_ascii=False)}")
    # 回读验证（load 不依赖 sklearn 路径）
    cm2 = CalibrationMatrix.load()
    if cm2 and cm2.is_ready():
        fp0 = [float(x) for x in test[0][1]["predictions"]["wan"]["fused_probs"]]
        same = cm2.calibrate_probs("wan", fp0) == cm_full.calibrate_probs("wan", fp0)
        print(f"  回读一致性: {same}")
else:
    print("\n[生产拟合] 样本不足或失败")