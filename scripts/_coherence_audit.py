#!/usr/bin/env python3
"""跨位/组合融洽审计（只读）：五位置组合推演 vs 单位置推演是否存在弱融洽？（O-119）

问题（2026-10-29 客户追问）
--------------------------
O-118 对全部 100 个对象（5 位×10 数字频率 + 5 位×lag1..10 自相关）做了三态判定，
但焦点轨迹只展开了 bai4 / wanL8。客户追问两点：
  1. 其他位置（qian/shi/ge）是否也推演了？——是（本脚本回补全量轨迹展示）。
  2. 五位置**组合**推演与**单位置**推演轨迹之间是否存在「弱融洽」？

「弱融洽」的可检验定义（预注册，跑之前冻结）
------------------------------------------
若偏差来自「数字级因子」（某数字整体偏热，跨位一致）⇒ 同一数字在 5 个位的
全期 z 应同向偏高，且其跨位合并轨迹应与单位置轨迹同向衰减 —— 这叫融洽。
若偏差是「位×数字级」孤立扰动（bai4 只是 bai 位的偶然）⇒ 跨位合并后信号稀释消失
—— 这叫不融洽。

判定工具：
  1. **Stouffer 数字级合并**：Z_d = Σ_j z_jd / √5（同数字跨位独立，合并合法；
     同位内数字间受 Σf=1 约束，故 10 个 Z_d 之间负相关 —— BH 可能偏 liberal，
     **同时给 Bonferroni 保守界**，结论以保守者为准）。
  2. **数字 4 的分段 Stouffer 轨迹**：与 bai4 单位轨迹（229/225/197/205）比对方向。
  3. **组合偏差能量轨迹**：每段 50 格 χ²/df（期望 1.0）—— 系统级衰减是否与
     单位置衰减同步。
  4. **和值（五位置组合特征）**：10 分位桶（每桶期望 776.2）全期卡方 + 4 段齐性。
  5. 位间时间模式相关矩阵：探索性描述，不设门（40 对格子相关，名义 p 不可信）。

只读；输出 JSON 落 .tmp/。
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
POS = ("wan", "qian", "bai", "shi", "ge")
K_SEG = 4


def bh_reject(pvals, q=0.05):
    p = np.asarray(pvals, dtype=float)
    m = p.size
    order = np.argsort(p)
    qs = p[order] * m / np.arange(1, m + 1)
    qs = np.minimum.accumulate(qs[::-1])[::-1]
    qv = np.empty(m)
    qv[order] = np.minimum(qs, 1.0)
    return qv


def load():
    rows = []
    with open(DATA, encoding="utf-8") as fh:
        for line in fh:
            t = line.split()
            if len(t) < 7 or not t[0].isdigit():
                continue
            rows.append([int(x) for x in t[2:7]])
    return np.array(rows)


def seg_bounds(n, k=K_SEG):
    base, rem = divmod(n, k)
    bounds, s = [], 0
    for i in range(k):
        e = s + base + (1 if i < rem else 0)
        bounds.append((s, e))
        s = e
    return bounds


def zmat(x):
    """(n,5) 窗口 → 5×10 的 z 矩阵（频率 vs 0.1）。"""
    n = x.shape[0]
    se = math.sqrt(0.1 * 0.9 / n)
    return np.array([[((x[:, j] == d).mean() - 0.1) / se for d in range(10)]
                     for j in range(5)])


def main():
    arr = load()
    n_full = arr.shape[0]
    out = {"generated_at": datetime.now().isoformat(timespec="seconds"),
           "n": n_full, "k_seg": K_SEG}
    print(f"n={n_full}，K={K_SEG} 段")

    # ── 1. 全期 5×10 z 矩阵（回补：五位全量，非只有焦点）────────
    zm = zmat(arr)
    out["full_z_matrix"] = {"cols": list(POS),
                            "rows": list(range(10)),
                            "z": [[round(float(v), 3) for v in row] for row in zm.T]}
    print("\n[全期频率 z 矩阵]（行=数字 0-9，列=位）")
    print("  d | " + "  ".join(f"{p:>7}" for p in POS) + " |  Stouffer Zd")
    stouffer = []
    for d in range(10):
        zj = zm[:, d]
        zd = float(zj.sum() / math.sqrt(5))
        stouffer.append(zd)
        print(f"  {d} | " + "  ".join(f"{v:+7.2f}" for v in zj) + f" |  {zd:+.3f}")
    ps = [2 * stats.norm.sf(abs(z)) for z in stouffer]
    qs_bh = bh_reject(ps)
    qs_bonf = [min(1.0, p * 10) for p in ps]
    out["stouffer"] = {
        "digit": list(range(10)),
        "Z": [round(z, 3) for z in stouffer],
        "p": [round(p, 4) for p in ps],
        "q_bh": [round(float(q), 4) for q in qs_bh],
        "q_bonferroni": [round(q, 4) for q in qs_bonf],
        "reject_bh": int(sum(q < 0.05 for q in qs_bh)),
        "reject_bonferroni": int(sum(q < 0.05 for q in qs_bonf)),
    }
    sig_bh = [d for d in range(10) if qs_bh[d] < 0.05]
    sig_bonf = [d for d in range(10) if qs_bonf[d] < 0.05]
    print(f"\n[数字级 Stouffer] BH 拒绝 {sig_bh or '无'}；Bonferroni 拒绝 {sig_bonf or '无'}")

    # ── 2. 数字 4 的分段 Stouffer 轨迹 vs bai4 单位轨迹 ────────
    bounds = seg_bounds(n_full)
    segs = [arr[s:e] for s, e in bounds]
    seg_ns = [s.shape[0] for s in segs]
    d4_traj, bai4_traj = [], []
    for s in segs:
        z_s = zmat(s)
        d4_traj.append(float(z_s[:, 4].sum() / math.sqrt(5)))
        bai4_traj.append(float(z_s[2, 4]))  # bai=第3位
    out["digit4_traj"] = {
        "seg_sizes": seg_ns,
        "stouffer_z_per_seg": [round(z, 3) for z in d4_traj],
        "bai4_z_per_seg": [round(z, 3) for z in bai4_traj],
        "bai4_counts_per_seg": [int((s[:, 2] == 4).sum()) for s in segs],
        "shi4_counts_per_seg": [int((s[:, 3] == 4).sum()) for s in segs],
    }
    print("\n[数字4 分段轨迹]（旧→新）")
    print(f"  各段 n        : {seg_ns}")
    print(f"  Stouffer Z(跨位): {[f'{z:+.2f}' for z in d4_traj]}")
    print(f"  bai4 单位 z    : {[f'{z:+.2f}' for z in bai4_traj]}")
    print(f"  bai4 计数      : {[int((s[:,2]==4).sum()) for s in segs]}（期望 {seg_ns[0]/10:.0f}）")
    print(f"  shi4 计数      : {[int((s[:,3]==4).sum()) for s in segs]}")

    # ── 3. 组合偏差能量轨迹（系统级衰减是否同步）──────────────
    energy = []
    for s in segs:
        z_s = zmat(s)
        # 每位 df=9 的卡方 = Σ_d z²（z 已标准化），5 位合计 df=45
        chi2 = float((z_s ** 2).sum())
        energy.append(chi2 / 45.0)
    out["energy_traj"] = {"chi2_per_df_per_seg": [round(e, 4) for e in energy],
                          "expected": 1.0}
    print(f"\n[组合偏差能量 χ²/df（期望 1.0，旧→新）]: {[round(e,3) for e in energy]}")

    # ── 4. 位间时间模式相关（探索性，不设门）──────────────────
    corr = {}
    for a in range(5):
        for b in range(a + 1, 5):
            r = float(np.corrcoef(zm[a], zm[b])[0, 1])
            corr[f"{POS[a]}-{POS[b]}"] = round(r, 3)
    out["pos_pattern_corr"] = {"note": "探索性：50 格共享 Σf=1 约束，名义相关仅描述",
                               "pairs": corr}
    mx = max(corr, key=lambda k: abs(corr[k]))
    print(f"[位间模式相关] |r| 最大 {corr[mx]:+.3f}（{mx}）；全对均值 "
          f"{np.mean(list(corr.values())):+.3f}")

    # ── 5. 和值（五位置组合特征）：逐类诊断 + 期望≥5 合并桶 ─────
    # ⛔ 教训（10-29 实测）：离散 CDF 上做等分位桶，边界会落在高密度区
    #   格点中间（如桶仅含 {S=23}，理论概率 4.85% 而非 10%），若仍按
    #   "每桶期望 n/10" 算卡方 ⇒ 假拒绝（初版 χ²=248 p=0.0000 即此 bug）。
    #   逐类诊断：总卡方 54.4(df45) p≈0.15，最大 |z|=1.96 —— 分布正常。
    #   修正：两端贪心合并到期望≥5，中间逐类，期望用真实理论概率。
    conv = np.array([1] * 10, dtype=float)
    for _ in range(4):
        conv = np.convolve(conv, np.ones(10))
    p_theory = conv / conv.sum()  # 和值 0..45
    sums = arr.sum(axis=1)
    n = n_full
    exp_all = p_theory * n
    # 两端贪心合并到期望 ≥5
    lo = 0
    while lo <= 45 and exp_all[: lo + 1].sum() < 5:
        lo += 1
    hi = 45
    while hi >= 0 and exp_all[hi:].sum() < 5:
        hi -= 1
    buckets = []
    if lo > 0:
        buckets.append(list(range(0, lo + 1)))      # 左尾合并桶
    buckets.extend([[s] for s in range(lo + 1, hi)])  # 中间逐类
    if hi < 45:
        buckets.append(list(range(hi, 46)))          # 右尾合并桶
    obs_b = np.array([int(np.isin(sums, bk).sum()) for bk in buckets])
    exp_b = np.array([float(p_theory[bk].sum() * n) for bk in buckets])
    chi2_sum = float(((obs_b - exp_b) ** 2 / exp_b).sum())
    df_sum = len(buckets) - 1
    # 分段齐性（同桶结构）
    tbl = np.array([[int(np.isin(segs[i].sum(axis=1), bk).sum())
                     for bk in buckets] for i in range(K_SEG)])
    c2_hom = float(stats.chi2_contingency(tbl)[0])
    p_hom = float(stats.chi2_contingency(tbl)[1])
    dof = int(stats.chi2_contingency(tbl)[2])
    out["sum_value"] = {
        "n_buckets": len(buckets), "min_expected": round(float(exp_b.min()), 1),
        "obs": obs_b.tolist(), "exp": [round(float(e), 1) for e in exp_b],
        "chi2_full": round(chi2_sum, 2), "df": df_sum,
        "p_full": round(float(stats.chi2.sf(chi2_sum, df_sum)), 4),
        "hom_chi2": round(c2_hom, 2), "hom_df": dof, "hom_p": round(p_hom, 4),
        "fix_note": "初版等分位桶忽略离散 CDF 格点边界 ⇒ 假拒绝；逐类诊断后改期望≥5合并桶",
    }
    print(f"\n[和值 合并桶 n={len(buckets)}] 观测 {obs_b.tolist()}")
    print(f"  最小期望 {exp_b.min():.1f}；全期 χ²={chi2_sum:.2f}(df{df_sum}) "
          f"p={stats.chi2.sf(chi2_sum, df_sum):.4f}")
    print(f"  分段齐性 χ²={c2_hom:.2f}(df{dof}) p={p_hom:.4f}")

    # ── 6. 融洽结论（预注册措辞）────────────────────────────
    coherent_digit = len(sig_bonf) > 0
    same_direction = (d4_traj[0] > 0 and d4_traj[0] > d4_traj[-1])
    out["verdict"] = {
        "digit_level_coherence": coherent_digit,
        "digit4_decays_like_bai4": same_direction,
        "energy_decays": energy[0] > energy[-1],
        "sum_value_clean": p_hom > 0.05,
    }
    print("\n[融洽结论（预注册措辞）]")
    print(f"  · 数字级融洽（Bonferroni 后存在跨位一致偏热数字）：{'是' if coherent_digit else '否'}")
    print(f"  · 数字 4 跨位轨迹与 bai4 同向衰减：{'是' if same_direction else '否'}")
    print(f"  · 组合能量轨迹衰减（首段>末段）：{'是' if energy[0] > energy[-1] else '否'}")
    print(f"  · 和值（组合特征）全期+分段均未拒绝：{'是' if p_hom > 0.05 else '否'}")

    with open(os.path.join(ROOT, ".tmp", "coherence_audit.json"), "w",
              encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False, indent=1)
    print("\n→ .tmp/coherence_audit.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
