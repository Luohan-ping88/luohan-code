# -*- coding: utf-8 -*-
"""
PL5 多窗口周期/时序结构验证  —— 检验而非假设
================================================
用户论点（正确）：
  - 10选8=80% 仅是「逐期 i.i.d. 均匀」下的硬顶。
  - chi-square 均匀性检验只证明「边际分布均匀」，并不排除「时序/周期依赖」。
    一个 Markov/周期过程可以边际均匀却从历史高度可预测。
  - 因此多窗口验证的真正目的是检测「数字的周期分布逻辑」——这才是突破 80% 的杠杆。

本脚本诚实检验该假设（不盲从，也不证伪后保留伪信号）：
  Part 1  当前真实水平：从 prediction_archive.json 算系统 Top-8 命中率 + 逐模型加权命中归因
  Part A  时序/Markov 滞后依赖：digit_{t-L} × digit_t 独立性(chi2 + Cramér's V)，FDR-BH
  Part B  周期/循环结构：draw-index mod k × digit 独立性 + 星期独立性，FDR-BH
  Part C  多窗口稳定性（防数据窥探）：把序列切成 10 窗，看最强信号是否跨窗稳健
  Part D  样本外诚实检验：用周期/滞后结构训一个轻量预测器，walk-forward/holdout 测 Top-8 覆盖率 vs 80%

落盘：F:/PL5/results/multiwindow_periodic_analysis.md + .json
"""

from __future__ import annotations

import json
import math
import os
from collections import defaultdict

import numpy as np
import pandas as pd
from scipy.stats import chi2_contingency

ROOT = "F:/PL5"
POS = ["wan", "qian", "bai", "shi", "ge"]
LAGS = [1, 2, 3, 5, 7, 10, 14, 21, 28, 30]
CYCLES = [2, 3, 4, 5, 6, 7, 10, 14, 21, 28, 30]


def cramers_v(chi2, n, r, c):
    denom = n * (min(r, c) - 1)
    return math.sqrt(chi2 / denom) if denom > 0 else 0.0


def bh_fdr(pairs, alpha=0.05):
    """pairs: list of (key, p). 返回被拒绝(显著)的 key 集合。"""
    m = len(pairs)
    if m == 0:
        return set()
    sp = sorted(pairs, key=lambda x: x[1])
    k = 0
    for i, (_, p) in enumerate(sp):
        if p <= alpha * (i + 1) / m:
            k = i + 1
    return {sp[i][0] for i in range(k)}


def j_f(x):
    """numpy -> json-safe"""
    if isinstance(x, (np.integer,)):
        return int(x)
    if isinstance(x, (np.floating,)):
        return float(x)
    if isinstance(x, (np.ndarray,)):
        return x.tolist()
    return x


# ---------------------------------------------------------------------------
# 数据
# ---------------------------------------------------------------------------
df = pd.read_csv(os.path.join(ROOT, "data", "processed", "pl5_processed.csv"))
df = df.sort_values("period").reset_index(drop=True)
N = len(df)
D = np.zeros((N, 5), dtype=int)
for i, p in enumerate(POS):
    D[:, i] = df[p].astype(int).values
dates = pd.to_datetime(df["date"])
weekday = dates.dt.dayofweek.values
idx = np.arange(N)

print(f"[数据] N={N} 期 ({df['period'].iloc[0]}..{df['period'].iloc[-1]})，含 date 列 → 星期可测")

# ---------------------------------------------------------------------------
# Part 1 — 当前真实水平
# ---------------------------------------------------------------------------
with open(os.path.join(ROOT, "data", "archive", "prediction_archive.json"), encoding="utf-8") as _f:
    arch = json.load(
    _f
    )

records = list(arch.values())
hits = 0
total = 0
model_w = defaultdict(float)
model_w_hit = defaultdict(float)
model_pos_w = {p: defaultdict(float) for p in POS}
model_pos_wh = {p: defaultdict(float) for p in POS}
for rec in records:
    preds = rec.get("predictions", {}) or {}
    actual = rec.get("actual") or {}
    for pos in POS:
        topk = preds.get(pos, {}).get("top_k") or []
        topk = [int(x) for x in topk]
        a = actual.get(pos)
        if a is None:
            continue
        hit = 1 if int(a) in topk else 0
        hits += hit
        total += 1
        wu = preds.get(pos, {}).get("weights_used") or {}
        for m, w in wu.items():
            wf = float(w)
            model_w[m] += wf
            model_w_hit[m] += wf * hit
            model_pos_w[pos][m] += wf
            model_pos_wh[pos][m] += wf * hit

system_top8 = (hits / total) if total else None
model_rates = {
    m: (round(model_w_hit[m] / model_w[m], 4) if model_w[m] > 0 else None) for m in model_w
}
model_rates_sorted = sorted(model_rates.items(), key=lambda kv: (kv[1] is None, -(kv[1] or 0)))
pos_model_rates = {}
for pos in POS:
    dd = {
        m: (
            round(model_pos_wh[pos][m] / model_pos_w[pos][m], 4)
            if model_pos_w[pos][m] > 0
            else None
        )
        for m in model_pos_w[pos]
    }
    pos_model_rates[pos] = dd

print(f"[Part1] 系统 Top-8 实测命中率 = {system_top8:.4f}  (基线80%，n={total})")
print(f"[Part1] 逐模型加权命中率(前6): {model_rates_sorted[:6]}")

# ---------------------------------------------------------------------------
# Part A — 时序/Markov 滞后依赖
# ---------------------------------------------------------------------------
serial_raw = []  # (key, p, pos_i, lag, chi2, pval, v)
for pi, p in enumerate(POS):
    col = D[:, pi]
    for L in LAGS:
        if L >= N:
            continue
        a = col[L:]
        b = col[:-L]
        ct = np.zeros((10, 10), dtype=int)
        for x, y in zip(b, a):
            ct[x, y] += 1
        chi2, pv, dof, _ = chi2_contingency(ct)
        v = cramers_v(chi2, N, 10, 10)
        serial_raw.append(((pi, L), pv, pi, L, chi2, pv, v))
serial_pairs = [(r[0], r[1]) for r in serial_raw]
serial_rej = bh_fdr(serial_pairs, 0.05)
serial_sig = [r for r in serial_raw if r[0] in serial_rej]
serial_sig.sort(key=lambda r: -r[6])
print(f"[PartA] 时序滞后依赖：{len(serial_sig)}/{len(serial_raw)} 经 FDR-BH 显著")

# ---------------------------------------------------------------------------
# Part B — 周期/循环结构
# ---------------------------------------------------------------------------
periodic_raw = []
for pi, p in enumerate(POS):
    col = D[:, pi]
    for k in CYCLES:
        grp = idx % k
        ct = np.zeros((k, 10), dtype=int)
        for g, d_ in zip(grp, col):
            ct[g, d_] += 1
        chi2, pv, dof, _ = chi2_contingency(ct)
        v = cramers_v(chi2, N, k, 10)
        periodic_raw.append(((pi, f"mod{k}"), pv, pi, k, chi2, pv, v))
    # 星期
    ct = np.zeros((7, 10), dtype=int)
    for g, d_ in zip(weekday, col):
        ct[g, d_] += 1
    chi2, pv, dof, _ = chi2_contingency(ct)
    v = cramers_v(chi2, N, 7, 10)
    periodic_raw.append(((pi, "weekday"), pv, pi, "weekday", chi2, pv, v))
periodic_pairs = [(r[0], r[1]) for r in periodic_raw]
periodic_rej = bh_fdr(periodic_pairs, 0.05)
periodic_sig = [r for r in periodic_raw if r[0] in periodic_rej]
periodic_sig.sort(key=lambda r: -r[6])
print(f"[PartB] 周期/循环结构：{len(periodic_sig)}/{len(periodic_raw)} 经 FDR-BH 显著")

# ---------------------------------------------------------------------------
# Part C — 多窗口稳定性（防数据窥探）
# ---------------------------------------------------------------------------
NW = 10
win_edges = np.linspace(0, N, NW + 1, dtype=int)


def window_effect(pi, kind, val):
    """对给定 (position, kind, val) 在每窗内算 chi2/V/p。返回每窗列表。"""
    col = D[:, pi]
    out = []
    for w in range(NW):
        s, e = win_edges[w], win_edges[w + 1]
        if e - s < 50:
            out.append((None, None, None))
            continue
        sub = col[s:e]
        sub_idx = idx[s:e]
        if kind == "lag":
            L = val
            if L >= (e - s):
                out.append((None, None, None))
                continue
            a = sub[L:]
            b = sub[:-L]
            ct = np.zeros((10, 10), dtype=int)
            for x, y in zip(b, a):
                ct[x, y] += 1
            chi2, pv, _, _ = chi2_contingency(ct)
            out.append((chi2, pv, cramers_v(chi2, e - s, 10, 10)))
        else:  # mod k
            k = val
            grp = sub_idx % k
            ct = np.zeros((k, 10), dtype=int)
            for g, d_ in zip(grp, sub):
                ct[g, d_] += 1
            chi2, pv, _, _ = chi2_contingency(ct)
            out.append((chi2, pv, cramers_v(chi2, e - s, k, 10)))
    return out


# 取最强候选：Part A/B 中 V 最大者（不论是否显著，看它跨窗是否稳健）
top_serial = max(serial_raw, key=lambda r: r[6])
top_periodic = max(periodic_raw, key=lambda r: r[6])
stability = {}
for label, cand in [("serial_top", top_serial), ("periodic_top", top_periodic)]:
    pi, kind, val = cand[2], ("lag" if isinstance(cand[3], int) else "mod"), cand[3]
    we = window_effect(pi, kind, val)
    vs = [round(x[2], 4) for x in we if x[2] is not None]
    ps = [x[1] for x in we if x[1] is not None]
    sig_frac = sum(1 for p in ps if p < 0.05) / len(ps) if ps else 0
    stability[label] = {
        "pos": POS[pi],
        "kind": kind,
        "val": val,
        "window_V": vs,
        "per_window_sig_frac": round(sig_frac, 3),
        "stable": sig_frac >= 0.6,
    }
    print(
        f"[PartC] {label}: pos={POS[pi]} {kind}={val} 跨窗显著占比={sig_frac:.2f} 稳健={sig_frac>=0.6}"
    )


# ---------------------------------------------------------------------------
# Part D — 样本外诚实检验（周期/滞后结构能否 Beat 80%）
# ---------------------------------------------------------------------------
def oos_coverage(train_n, context_fn, topk=8):
    """用前 train_n 期训练条件频率，后 (N-train_n) 期做样本外 Top-8 覆盖。
    context_fn(t, pi) -> 上下文 key（用于查训练条件频率表，按位置分别建表）。"""
    cov = {p: [0, 0] for p in POS}
    for pi, p in enumerate(POS):
        ctab = defaultdict(lambda: np.zeros(10, dtype=int))
        for t in range(train_n):
            ctx = context_fn(t, pi)
            if ctx is None:
                continue
            ctab[ctx][D[t, pi]] += 1
        for t in range(train_n, N):
            ctx = context_fn(t, pi)
            if ctx is None:
                continue
            counts = ctab.get(ctx)
            if counts is None or counts.sum() == 0:
                continue
            order = np.argsort(-counts)[:topk]
            actual = D[t, pi]
            cov[p][0] += 1 if actual in order else 0
            cov[p][1] += 1
    overall_hit = sum(v[0] for v in cov.values())
    overall_tot = sum(v[1] for v in cov.values())
    return overall_hit / overall_tot if overall_tot else None, {
        p: (cov[p][0] / cov[p][1] if cov[p][1] else None) for p in POS
    }


train_n = int(N * 0.6)
# D1: 滞后结构（用全局最佳滞后），逐位置单数字上下文 digit_{t-L}@同位置
best_lag = top_serial[3]


def make_lag_ctx(L):
    def f(t, pi):
        return int(D[t - L, pi]) if t >= L else None

    return f


cov_lag, perpos_lag = oos_coverage(train_n, make_lag_ctx(best_lag))
# D2: 周期结构（用全局最佳周期）
best_k = top_periodic[3] if isinstance(top_periodic[3], int) else 7


def make_mod_ctx(k):
    def f(t, pi):
        return int(t % k)

    return f


cov_mod, perpos_mod = oos_coverage(train_n, make_mod_ctx(best_k))
print(
    f"[PartD] OOS Top-8 覆盖: 滞后(L={best_lag})={cov_lag:.4f} | 周期(k={best_k})={cov_mod:.4f} | 基线=0.80"
)

# ---------------------------------------------------------------------------
# 汇总 & 落盘
# ---------------------------------------------------------------------------
report = {
    "meta": {
        "N": int(N),
        "period_min": int(df["period"].iloc[0]),
        "period_max": int(df["period"].iloc[-1]),
        "lags": LAGS,
        "cycles": CYCLES,
        "n_windows": NW,
        "train_frac": 0.6,
    },
    "part1_current_level": {
        "system_top8_hit_rate": system_top8,
        "n_predictions_positions": total,
        "baseline_80": 0.80,
        "model_weighted_hit_rates": {m: model_rates[m] for m in model_rates},
        "per_position_model_rates": pos_model_rates,
    },
    "partA_serial": {
        "n_tests": len(serial_raw),
        "n_fdr_sig": len(serial_sig),
        "top_effects": [
            {
                "pos": POS[r[2]],
                "lag": r[3],
                "chi2": j_f(r[4]),
                "p": j_f(r[5]),
                "cramers_v": round(r[6], 4),
            }
            for r in serial_sig[:15]
        ],
    },
    "partB_periodic": {
        "n_tests": len(periodic_raw),
        "n_fdr_sig": len(periodic_sig),
        "top_effects": [
            {
                "pos": POS[r[2]],
                "cycle": str(r[3]),
                "chi2": j_f(r[4]),
                "p": j_f(r[5]),
                "cramers_v": round(r[6], 4),
            }
            for r in periodic_sig[:15]
        ],
    },
    "partC_stability": stability,
    "partD_oos": {
        "train_n": train_n,
        "best_lag": best_lag,
        "best_cycle": best_k,
        "coverage_lag": cov_lag,
        "coverage_periodic": cov_mod,
        "baseline": 0.80,
        "per_position_lag": perpos_lag,
        "per_position_periodic": perpos_mod,
    },
}

# 诚实结论
sig_any = (len(serial_sig) > 0) or (len(periodic_sig) > 0)
strong_effect = any(r[6] >= 0.10 for r in serial_sig + periodic_sig)
oos_beat = (cov_lag and cov_lag > 0.80 + 0.01) or (cov_mod and cov_mod > 0.80 + 0.01)
conclusion = {
    "fdr_significant_structure": bool(sig_any),
    "meaningful_effect_size": bool(strong_effect),
    "multiwindow_stable": bool(
        stability.get("serial_top", {}).get("stable")
        or stability.get("periodic_top", {}).get("stable")
    ),
    "oos_beats_80": bool(oos_beat),
    "verdict": "",
}
if oos_beat:
    conclusion["verdict"] = (
        "样本外覆盖率显著 >80%：周期/滞后结构可被模型利用，80% 不是硬顶，应工程化相应特征并回归 walk-forward 评估器。"
    )
elif sig_any and not oos_beat:
    conclusion["verdict"] = (
        "存在统计显著的边际时序/周期结构，但样本外 Top-8 未稳定突破 80% → 该结构尚不足以支撑 90% 目标，需更强特征 + 更大样本外增益验证，不可据称已突破。"
    )
else:
    conclusion["verdict"] = (
        "FDR 校正后无显著时序/周期结构；且样本外未突破 80%。当前数据下 80% 即经验硬顶，应诚实报告，不保留伪信号。"
    )
report["conclusion"] = conclusion

with open(
    os.path.join(ROOT, "results", "multiwindow_periodic_analysis.json"), "w", encoding="utf-8"
) as f:
    json.dump(report, f, ensure_ascii=False, indent=2, default=j_f)

# ---- Markdown ----
L = []
L.append("# PL5 多窗口周期/时序结构验证报告\n")
L.append(
    f"- 数据：{N} 期（{int(df['period'].iloc[0])}..{int(df['period'].iloc[-1])}），含 date 列（星期可测）"
)
L.append(
    f"- 方法：chi-square 独立性 + Cramér's V 效应量 + FDR-BH 多重比较校正 + 10 窗口稳定性 + 样本外 Top-8 覆盖\n"
)
L.append("## Part 1 — 当前真实水平（来自 prediction_archive.json）")
L.append(f"- **系统 Top-8 实测命中率 = {system_top8:.4f}**（基线 80%，n={total} 个「预测×位置」）")
L.append(f"- 逐模型加权命中率（按 weights_used 归因，前 8）：")
for m, r in model_rates_sorted[:8]:
    L.append(f"  - {m}: {r}")
L.append("")
L.append("## Part A — 时序/Markov 滞后依赖（digit_{t-L} × digit_t）")
L.append(
    f"- 检验族：5 位置 × {len(LAGS)} 滞后 = {len(serial_raw)} 项；FDR-BH 显著 {len(serial_sig)} 项"
)
L.append(f"- 最强效应（按 Cramér's V）：")
for r in serial_sig[:8]:
    L.append(f"  - {POS[r[2]]} @ lag {r[3]}: V={r[6]:.4f}, chi2={j_f(r[4]):.1f}, p={j_f(r[5]):.2e}")
L.append("")
L.append("## Part B — 周期/循环结构（draw-index mod k × digit，含星期）")
L.append(
    f"- 检验族：5 位置 × {len(CYCLES)} 周期 + 5 星期 = {len(periodic_raw)} 项；FDR-BH 显著 {len(periodic_sig)} 项"
)
L.append(f"- 最强效应（按 Cramér's V）：")
for r in periodic_sig[:8]:
    L.append(f"  - {POS[r[2]]} @ {r[3]}: V={r[6]:.4f}, chi2={j_f(r[4]):.1f}, p={j_f(r[5]):.2e}")
L.append("")
L.append("## Part C — 多窗口稳定性（防数据窥探）")
for label, st in stability.items():
    L.append(
        f"- {label}: {st['pos']} {st['kind']}={st['val']} 跨窗显著占比={st['per_window_sig_frac']} 稳健={st['stable']}"
    )
    L.append(f"  - 各窗 V: {st['window_V']}")
L.append("")
L.append("## Part D — 样本外诚实检验（能否 Beat 80%）")
L.append(f"- 滞后结构(L={best_lag}) OOS Top-8 覆盖 = **{cov_lag:.4f}**")
L.append(f"- 周期结构(k={best_k}) OOS Top-8 覆盖 = **{cov_mod:.4f}**")
L.append(f"- 基线 = 0.80")
L.append("")
L.append("## 结论（诚实）")
L.append(f"- FDR 显著结构：{conclusion['fdr_significant_structure']}")
L.append(f"- 有意义效应量(V≥0.10)：{conclusion['meaningful_effect_size']}")
L.append(f"- 多窗口稳健：{conclusion['multiwindow_stable']}")
L.append(f"- 样本外突破 80%：{conclusion['oos_beats_80']}")
L.append(f"- **判定**：{conclusion['verdict']}")
L.append("")
L.append(
    "> 说明：chi-square 边际均匀性只排除「边际偏差」，不排除「时序/周期依赖」。本报告的 Part A/B/C/D "
)
L.append("> 正是为检测后者而生。最终裁决以 Part D 样本外覆盖为准——统计显著 ≠ 可 exploited。")

with open(
    os.path.join(ROOT, "results", "multiwindow_periodic_analysis.md"), "w", encoding="utf-8"
) as f:
    f.write("\n".join(L))

print("\nVERIFY DONE -> results/multiwindow_periodic_analysis.md + .json")
print("VERDICT:", conclusion["verdict"])
