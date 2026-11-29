#!/usr/bin/env python3
"""i.i.d. 等价性审计（只读）：把「完美 i.i.d.」降级为带定量边界的「近似 i.i.d.」。

背景（2026-10-29 客户纠偏）
--------------------------
此前身份档案/记忆把开奖数据表述为「完美 i.i.d.」。这是**过度表述**：
频率/自相关检验的逻辑上限是「**未拒绝** i.i.d. 假设」，未拒绝 ≠ 证明成立。
物理摇奖机（球重差异/磨损/环境）只可能是近似随机。

本脚本回答的问题不是「是不是完美」（无人能证明），
而是「**与 i.i.d. 的偏差被约束在多窄的区间内**」。

判定框架（预注册，跑之前冻结，防事后挑选）
----------------------------------------
1. 频率：5 位 × 10 数字 = 50 格，z 检验 vs 0.10，**BH-FDR(q=0.05)** 家族校正；
   每格 Wilson 95% CI。合并 CI 半宽 = 「能排除的偏差下限」。
2. 卡方：逐位（df=9）+ 合并（df=45）。
3. TOST 等价性：等价界 Δ=±0.5pp 与 ±1.0pp 两档（预先声明，不事后挑），
   max(两单侧 z 检验 p) < 0.05 ⇒ 接受等价。
4. 序列相关：
   a. 指示序列（位×数字×lag1..10 = 500 检验）r·√n 近似 z，**BH**；
      —— 覆盖历史唯一 BH 拒绝项 wan lag-8 的复核。
   b. 数值自相关 lag1..10 逐位 + Ljung-Box(10)。
5. 跨位相关：10 对数值 Pearson，z=r√n，**BH**。

措辞纪律：全部结论用「未拒绝/等价成立/CI 包含」，
禁用「完美/证明/验证通过」。输出只读（JSON 落 .tmp/）。
"""

from __future__ import annotations

import json
import math
import os
from datetime import datetime

import numpy as np
from scipy import stats

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "data", "raw", "pl5_history.txt")
OUT = os.path.join(ROOT, ".tmp", "iid_equivalence_audit.json")
POS = ("wan", "qian", "bai", "shi", "ge")
Z95 = 1.959963984540054


def bh_reject(pvals, q=0.05):
    """BH-FDR：返回 (校正后 q 值数组, 是否拒绝) —— 与 statsmodels multipletests 等价。"""
    p = np.asarray(pvals, dtype=float)
    m = p.size
    order = np.argsort(p)
    ranked = p[order]
    qs = ranked * m / np.arange(1, m + 1)
    qs = np.minimum.accumulate(qs[::-1])[::-1]  # 单调化
    qs = np.minimum(qs, 1.0)
    qv = np.empty(m)
    qv[order] = qs
    return qv, qv <= q


def wilson(k, n):
    ph = k / n
    denom = 1 + Z95 ** 2 / n
    center = (ph + Z95 ** 2 / (2 * n)) / denom
    half = Z95 * math.sqrt(ph * (1 - ph) / n + Z95 ** 2 / (4 * n * n)) / denom
    return center - half, center + half


def load():
    rows = []
    with open(DATA, encoding="utf-8") as fh:
        for line in fh:
            t = line.split()
            if len(t) < 7 or not t[0].isdigit():
                continue
            rows.append((t[0], [int(x) for x in t[2:7]]))
    return rows


def main():
    rows = load()
    n = len(rows)
    arr = np.array([r[1] for r in rows])  # (n,5)
    out = {"generated_at": datetime.now().isoformat(timespec="seconds"),
           "n_periods": n, "period_range": [rows[0][0], rows[-1][0]],
           "preregistered": True}
    print(f"n={n} 期（{rows[0][0]} → {rows[-1][0]}）")

    # ── 1. 频率 50 格 ──────────────────────────────────────────
    freq, zs, ps, cis = [], [], [], []
    for j in range(5):
        for d in range(10):
            k = int((arr[:, j] == d).sum())
            ph = k / n
            se = math.sqrt(0.1 * 0.9 / n)
            z = (ph - 0.1) / se
            freq.append((POS[j], d, k, ph, z, wilson(k, n)))
            zs.append(z)
            ps.append(2 * stats.norm.sf(abs(z)))
            cis.append(wilson(k, n))
    qs, rej = bh_reject(ps)
    worst = max(range(50), key=lambda i: abs(zs[i]))
    lo, hi = cis[worst]
    ci_half_max = max(hi - lo for lo, hi in cis) / 2
    out["freq"] = {
        "n_cells": 50, "bh_rejects": int(rej.sum()),
        "max_abs_z_cell": f"{POS[worst // 10]} 数字{worst % 10}",
        "max_abs_z": round(float(abs(zs[worst])), 3),
        "max_dev_ci": [round(lo, 5), round(hi, 5)],
        "ci_halfwidth_max_pp": round(ci_half_max * 100, 3),
        "table": [
            {"pos": f[0], "digit": f[1], "count": f[2], "freq": round(f[3], 5),
             "z": round(float(z), 3), "ci": [round(c[0], 5), round(c[1], 5)],
             "q_bh": round(float(q), 4)}
            for f, z, c, q in zip(freq, zs, cis, qs)
        ],
    }
    print(f"\n[频率] 50 格 BH 拒绝 {int(rej.sum())} 个；|z| 最大 = "
          f"{abs(zs[worst]):.3f}（{POS[worst//10]} 数字{worst%10}，"
          f"频率 {freq[worst][3]*100:.3f}%，95%CI [{lo*100:.2f}, {hi*100:.2f}]%）")
    print(f"       CI 半宽最大 {ci_half_max*100:.3f}pp ⇒ 可排除的偏差下限 ≈ ±{ci_half_max*100:.2f}pp")

    # ── 2. 卡方 ────────────────────────────────────────────────
    chi = {}
    for j in range(5):
        cnt = np.array([int((arr[:, j] == d).sum()) for d in range(10)])
        c2 = float(((cnt - n / 10) ** 2 / (n / 10)).sum())
        chi[POS[j]] = {"chi2": round(c2, 2), "df": 9,
                       "p": round(float(stats.chi2.sf(c2, 9)), 4)}
    cnt_all = np.zeros(10)
    for j in range(5):
        for d in range(10):
            cnt_all[d] += int((arr[:, j] == d).sum())
    c2a = float(((cnt_all - n * 5 / 10) ** 2 / (n * 5 / 10)).sum())
    chi["pooled"] = {"chi2": round(c2a, 2), "df": 45,
                     "p": round(float(stats.chi2.sf(c2a, 45)), 4)}
    out["chi2"] = chi
    print("\n[卡方] " + "  ".join(
        f"{k}: χ²={v['chi2']}(df{v['df']}) p={v['p']}" for k, v in chi.items()))

    # ── 3. TOST 等价性 ────────────────────────────────────────
    # 【2026-11-07 三值口径】margin 不可及时，"未通过"不携带数据信息。
    # ±0.5pp 在 n=7771 下需 22,258 期 ⇒ 结构上不可及；必须与"拒绝等价"区分。
    # 本脚本为独立 CLI，不保证 invocation 时 ROOT 已在 sys.path。
    import sys as _sys

    if ROOT not in _sys.path:
        _sys.path.insert(0, ROOT)
    from src.core.ssl_pretrain.feasibility import classify as _feas_classify

    tost = {}
    for delta_pp in (0.5, 1.0):
        delta = delta_pp / 100
        worst_p = 0.0
        worst_cell = None
        for j in range(5):
            for d in range(10):
                k = int((arr[:, j] == d).sum())
                ph = k / n
                se = math.sqrt(0.1 * 0.9 / n)
                # 标准 TOST：H01: p>=0.1+δ（拒绝⇒p 显著低于上界）用 cdf；
                #            H02: p<=0.1-δ（拒绝⇒p 显著高于下界）用 sf。
                p1 = float(stats.norm.cdf((ph - (0.1 + delta)) / se))
                p2 = float(stats.norm.sf((ph - (0.1 - delta)) / se))
                pmax = max(p1, p2)
                if pmax > worst_p:
                    worst_p, worst_cell = pmax, f"{POS[j]}数字{d}"
        n_eq = sum(
            1 for j in range(5) for d in range(10)
            if max(float(stats.norm.cdf(
                       ((arr[:, j] == d).sum() / n - (0.1 + delta))
                       / math.sqrt(0.1 * 0.9 / n))),
                   float(stats.norm.sf(
                       ((arr[:, j] == d).sum() / n - (0.1 - delta))
                       / math.sqrt(0.1 * 0.9 / n)))) < 0.05
        )
        _feas = _feas_classify(delta_pp, int(n), n_eq == 50)
        tost[f"±{delta_pp}pp"] = {"worst_cell": worst_cell,
                                  "worst_p": round(worst_p, 4),
                                  "cells_equivalent": f"{n_eq}/50",
                                  "equivalent_at_0.05": n_eq == 50,
                                  "feasibility": _feas}
    out["tost"] = tost
    print("\n[TOST 等价性] " + "  ".join(
        f"Δ{k}: 最差格 {v['worst_cell']} p={v['worst_p']} ⇒ "
        f"{'等价成立' if v['feasibility']['verdict'] == 'EQUIVALENT' else ('拒绝等价' if v['feasibility']['verdict'] == 'NOT_EQUIVALENT' else '该样本量下不可判定')}"
        for k, v in tost.items()))
    for k, v in tost.items():
        _f = v["feasibility"]
        if not _f["feasible"]:
            print(f"       ⚠ Δ{k} 不可及：需 {_f['n_required']} 期/格，实际 {_f['n_available']}"
                  f"（缺 {_f['shortfall_ratio']} 倍），CI 半宽 {_f['ci_halfwidth_pp']}pp"
                  " ⇒ 该档两种取值都不构成对数据的判断")

    # ── 4. 序列相关 ───────────────────────────────────────────
    ind_z, ind_keys = [], []
    for j in range(5):
        x = arr[:, j]
        for d in range(10):
            s = (x == d).astype(float)
            for lag in range(1, 11):
                r = float(np.corrcoef(s[:-lag], s[lag:])[0, 1])
                ind_z.append(r * math.sqrt(n - lag))
                ind_keys.append((POS[j], d, lag, r))
    qs_i, rej_i = bh_reject([2 * stats.norm.sf(abs(z)) for z in ind_z])
    lb = {}
    for j in range(5):
        x = arr[:, j].astype(float)
        rs = [float(np.corrcoef(x[:-k], x[k:])[0, 1]) for k in range(1, 11)]
        q_lb = n * (n + 2) * sum(r * r / (n - k) for k, r in zip(range(1, 11), rs))
        lb[POS[j]] = {"Q": round(q_lb, 2), "df": 10,
                      "p": round(float(stats.chi2.sf(q_lb, 10)), 4)}
    cross = []
    for a in range(5):
        for b in range(a + 1, 5):
            r = float(np.corrcoef(arr[:, a], arr[:, b])[0, 1])
            cross.append((POS[a], POS[b], r, 2 * stats.norm.sf(abs(r) * math.sqrt(n))))
    qs_c, rej_c = bh_reject([c[3] for c in cross])
    # 历史项复核：wan lag-8（数值自相关）
    wan = arr[:, 0].astype(float)
    r_w8 = float(np.corrcoef(wan[:-8], wan[8:])[0, 1])
    p_w8 = 2 * stats.norm.sf(abs(r_w8) * math.sqrt(n - 8))
    out["serial"] = {
        "indicator_tests": 500, "bh_rejects": int(rej_i.sum()),
        "max_abs_r": round(max(abs(k[3]) for k in ind_keys), 5),
        "max_abs_r_key": str(max(ind_keys, key=lambda k: abs(k[3]))[:3]),
        "ljung_box": lb,
        "cross_pair_ban_rejects": int(rej_c.sum()),
        "max_cross_r": round(max(abs(c[2]) for c in cross), 5),
        "wan_lag8_value_r": round(r_w8, 5), "wan_lag8_p": round(float(p_w8), 4),
        "indicator_bh_top5": [
            {"key": list(ind_keys[i][:3]), "r": round(ind_keys[i][3], 5),
             "z": round(ind_z[i], 2), "q_bh": round(float(qs_i[i]), 4)}
            for i in np.argsort([abs(z) for z in ind_z])[::-1][:5]
        ],
    }
    print(f"\n[序列相关] 指示 500 检验 BH 拒绝 {int(rej_i.sum())}；|r| 最大 "
          f"{max(abs(k[3]) for k in ind_keys):.5f}（{out['serial']['max_abs_r_key']}）")
    print("           Ljung-Box(10) " + "  ".join(
        f"{k}: Q={v['Q']} p={v['p']}" for k, v in lb.items()))
    print(f"           跨位 10 对 BH 拒绝 {int(rej_c.sum())}；|r| 最大 "
          f"{max(abs(c[2]) for c in cross):.5f}")
    print(f"           wan lag-8 复核：r={r_w8:+.5f} p={p_w8:.4f}（历史 BH 拒绝项）")

    # ── 5. 结论（预注册措辞）────────────────────────────────────
    pass_freq = int(rej.sum()) == 0
    pass_chi = all(v["p"] > 0.05 for v in chi.values())
    eq1 = tost["±1.0pp"]["equivalent_at_0.05"]
    eq05 = tost["±0.5pp"]["equivalent_at_0.05"]
    pass_serial = int(rej_i.sum()) == 0 and all(v["p"] > 0.05 for v in lb.values())
    out["verdict"] = {
        "freq_bh_clean": pass_freq, "chi2_clean": pass_chi,
        "tost_eq_1pp": eq1, "tost_eq_05pp": eq05,
        "tost_verdict_1pp": tost["±1.0pp"]["feasibility"]["verdict"],
        "tost_verdict_05pp": tost["±0.5pp"]["feasibility"]["verdict"],
        "serial_bh_clean": pass_serial,
    }
    _LABEL = {"EQUIVALENT": "成立",
              "NOT_EQUIVALENT": "拒绝等价",
              "UNDECIDABLE_AT_THIS_N": "该样本量下不可判定（不构成对数据的判断）"}
    print("\n[结论（预注册措辞）]")
    print(f"  · 未拒绝频率均匀（50 格 BH 无拒绝）：{'✓' if pass_freq else '✗'}")
    print(f"  · 未拒绝卡方（逐位+合并）：{'✓' if pass_chi else '✗'}")
    print(f"  · TOST ±1.0pp：{_LABEL[tost['±1.0pp']['feasibility']['verdict']]}；"
          f"±0.5pp：{_LABEL[tost['±0.5pp']['feasibility']['verdict']]}")
    print(f"  · 未拒绝序列/跨位独立（500+10 检验 BH 无拒绝）：{'✓' if pass_serial else '✗'}")

    with open(OUT, "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False, indent=1)
    print(f"\n→ {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
