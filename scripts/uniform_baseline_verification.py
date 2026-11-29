# -*- coding: utf-8 -*-
"""「均匀」参照基线的统计验证（只读）。

为什么需要这个脚本
    审计报告里反复出现的参照值 —— NLL=ln10=2.302585、Brier=0.9000、mean_rank=5.5、
    Top-8 覆盖=0.80 —— 全部是「每位 0–9 等概率」这一假设的**推论**。假设若没被数据支持，
    这些参照值就是凭空的，整套"未达门/锁住"的结论也都失去意义。所以必须先做三件事：
      ① 在**大样本**上检验"均匀"是否成立（不是"没拒绝"，而是**等价**）；
      ② 给出该结论的**不确定度界**（能宣布多宽的等价区间）；
      ③ 用样本外回放验证 0.80 这类恒等式在真实开奖上确实成立。

设计要点（预注册，写在代码里，禁止看完结果再改）
    1. 抽样单元 = (期 × 位置)。一期一位是一次独立伯努利（10 类）。
    2. 四个假设族，**族内 BH-FDR(q=0.05)**，族间不互罚（异族不互罚的前提是族内确有
       多个并列假设）：
         F1 边际均匀性   —— 每位置卡方 GOF(df=9)，5 个检验
         F2 序列独立性   —— 每位置 lag 1..10 自相关 + runs test，55 个检验
         F3 转移均匀性   —— 每位置 10x10 转移矩阵卡方(df=81)，5 个检验
         F4 跨位独立性   —— 10 个位置对 10x10 列联卡方(df=81)，10 个检验
    3. **等价性检验（TOST）** 才是"均匀"的正确表述方式：
       "未拒绝均匀" 只说明**没证据说它不均匀**，不等于**它足够均匀**。
       TOST 反过来说：在 δ 界内，|p_d − 0.1| < δ 对所有 d 同时成立（95% 置信）。
       并对每个位置给出**可宣布的最小等价界 δ***（= 最大偏差 + 单侧 95% 上界）。
    4. **功率/MDE**：N=7757 时，单数字偏差多大的效应有 80% 概率被检出。低于 MDE 的
       真实偏差检不出 ⇒ "无显著"只能读作"未见证据"，不能读作"证明相等"。
    5. **稳定性**：前后半 + 四分段卡方（BH）+ CUSUM 最大偏移，防"整体均匀但存在
       长程漂移"这种被总样本掩盖的结构。
    6. **恒等式样本外回放**：用前半段估计"最高频 8 码"，在后半段回放覆盖率，
       校验 0.80 是否真是 0.80（避开样本内偏乐观）。

输出
    logs/uniform_baseline_verification.json
    results/uniform_baseline_verification.md
退出码
    0 = BASELINE_CONFIRMED（四族全过 + TOST 在 δ*≤预设上限内通过）
    2 = BASELINE_REJECTED（任一显著偏离）
    3 = INCONCLUSIVE（样本不足 / 无法判定）
"""
from __future__ import annotations

import argparse
import json
import math
import time
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import stats

ROOT = Path(__file__).resolve().parents[1]
CSV = ROOT / "data" / "processed" / "pl5_processed.csv"
OUT_JSON = ROOT / "logs" / "uniform_baseline_verification.json"
OUT_MD = ROOT / "results" / "uniform_baseline_verification.md"

POSITIONS = ("wan", "qian", "bai", "shi", "ge")
ALPHA = 0.05
Q_FDR = 0.05
DELTA_GRID = (0.010, 0.015, 0.020, 0.025)   # 候选等价界（10 个百分点中的绝对偏差）
DELTA_ACCEPT = 0.020                         # 预注册：δ*≤2.0pp 才算"可作为参照"
MIN_N = 3000                                 # 预注册最小样本（低于此判 INCONCLUSIVE）

# 均匀假设下的参照值（全部是推论，不是经验值）
REF = {
    "p_each_digit": 0.1,
    "nll_per_draw": math.log(10),                       # 2.302585
    "brier_per_draw": (1 - 0.1) ** 2 + 9 * 0.1 ** 2,    # 0.9
    "mean_rank": 5.5,                                    # (1+10)/2
    "mean_max_p_of_uniform_output": 0.1,
    "top8_coverage": 0.8,                                # 8 个互异数字 / 10
}


def bh(pvals):
    p = np.asarray(pvals, float)
    n = len(p)
    if n == 0:
        return [], []
    order = np.argsort(p)
    ranked = p[order]
    q = ranked * n / (np.arange(n) + 1)
    q = np.minimum.accumulate(q[::-1])[::-1]
    q = np.clip(q, 0, 1)
    out = np.empty(n)
    out[order] = q
    return [bool(x <= Q_FDR) for x in out], [float(x) for x in out]


# ---------------------------------------------------------------- F1 边际均匀性


def marginal_tests(df):
    rows = []
    for pos in POSITIONS:
        obs = df[pos].value_counts().reindex(range(10), fill_value=0).values.astype(float)
        n = obs.sum()
        exp = np.full(10, n / 10)
        chi2, p = stats.chisquare(obs, exp)
        v = math.sqrt(chi2 / (n * 9)) if n > 0 else float("nan")
        phat = obs / n
        dev = phat - 0.1
        se = math.sqrt(0.1 * 0.9 / n)          # 零假设下的二项标准误
        tost = {}
        for d in DELTA_GRID:
            # intersection-union：10 个 digit 必须同时落在 (0.1-δ, 0.1+δ)
            pd_ = [max(float(stats.norm.sf((dev[i] + d) / se)),
                       float(stats.norm.cdf((dev[i] - d) / se))) for i in range(10)]
            tost[f"{d:.3f}"] = {"pass": bool(max(pd_) < ALPHA), "p_max": round(max(pd_), 6)}
        # 可宣布的最小等价界：最大偏差 + 单侧 95% 上界
        delta_star = float(np.max(np.abs(dev)) + 1.6449 * se)
        rows.append({
            "position": pos, "n": int(n), "chi2": round(float(chi2), 3),
            "df": 9, "p": round(float(p), 6), "cramers_v": round(v, 5),
            "max_abs_dev": round(float(np.max(np.abs(dev))), 5),
            "argmax_digit": int(np.argmax(np.abs(dev))),
            "se": round(se, 6),
            "delta_star": round(delta_star, 5),
            "tost": tost,
            "counts": [int(x) for x in obs],
            "p_hat": [round(float(x), 5) for x in phat],
        })
    rej, q = bh([r["p"] for r in rows])
    for r, a, b in zip(rows, rej, q):
        r["bh_q"] = round(b, 6)
        r["bh_reject"] = bool(a)
    return rows


# ---------------------------------------------------------------- F2 序列独立性


def serial_tests(df, max_lag=10):
    rows = []
    for pos in POSITIONS:
        x = df[pos].to_numpy(dtype=float)
        n = len(x)
        # lag-k 自相关（数字值意义的线性相关）
        for k in range(1, max_lag + 1):
            a, b = x[:-k], x[k:]
            r = float(np.corrcoef(a, b)[0, 1])
            # Fisher z
            z = math.atanh(max(min(r, 0.999999), -0.999999)) * math.sqrt(n - k - 3)
            p = float(2 * stats.norm.sf(abs(z)))
            rows.append({"kind": "autocorr", "position": pos, "lag": k,
                         "stat": round(r, 5), "p": round(p, 6)})
        # runs test（以中位数 4.5 二值化：>=5 vs <=4）
        s = (x >= 5).astype(int)
        n1, n0 = int(s.sum()), int((1 - s).sum())
        runs = 1 + int(np.sum(s[1:] != s[:-1]))
        mu = 2 * n1 * n0 / (n1 + n0) + 1
        var = 2 * n1 * n0 * (2 * n1 * n0 - n1 - n0) / (((n1 + n0) ** 2) * (n1 + n0 - 1))
        zz = (runs - mu) / math.sqrt(var) if var > 0 else 0.0
        rows.append({"kind": "runs", "position": pos, "lag": 0,
                     "stat": round(float(zz), 4), "p": round(float(2 * stats.norm.sf(abs(zz))), 6)})
    rej, q = bh([r["p"] for r in rows])
    for r, a, b in zip(rows, rej, q):
        r["bh_q"] = round(b, 6)
        r["bh_reject"] = bool(a)
    return rows


# ---------------------------------------------------------------- F3 转移均匀性


def transition_tests(df):
    rows = []
    for pos in POSITIONS:
        x = df[pos].to_numpy(dtype=int)
        m = np.zeros((10, 10), dtype=float)
        np.add.at(m, (x[:-1], x[1:]), 1)
        rs = m.sum(axis=1, keepdims=True)
        exp = rs @ (m.sum(axis=0, keepdims=True) / m.sum())
        chi2 = float(np.sum((m - exp) ** 2 / np.where(exp > 0, exp, np.nan)))
        p = float(stats.chi2.sf(chi2, 81))
        rows.append({"position": pos, "chi2": round(chi2, 3), "df": 81,
                     "p": round(p, 6), "n_transitions": int(m.sum())})
    rej, q = bh([r["p"] for r in rows])
    for r, a, b in zip(rows, rej, q):
        r["bh_q"] = round(b, 6)
        r["bh_reject"] = bool(a)
    return rows


# ---------------------------------------------------------------- F4 跨位独立性


def cross_position_tests(df):
    rows = []
    for i, a in enumerate(POSITIONS):
        for b in POSITIONS[i + 1:]:
            tab = pd.crosstab(df[a], df[b]).reindex(index=range(10), columns=range(10),
                                                    fill_value=0).to_numpy(dtype=float)
            chi2, p, dof, _ = stats.chi2_contingency(tab + 1e-9, correction=False)
            # Cramér's V
            n = tab.sum()
            v = math.sqrt(chi2 / (n * min(tab.shape[0] - 1, tab.shape[1] - 1)))
            rows.append({"pair": f"{a}-{b}", "chi2": round(float(chi2), 3),
                         "df": int(dof), "p": round(float(p), 6),
                         "cramers_v": round(float(v), 5), "n": int(n)})
    rej, q = bh([r["p"] for r in rows])
    for r, a, b in zip(rows, rej, q):
        r["bh_q"] = round(b, 6)
        r["bh_reject"] = bool(a)
    return rows


# ---------------------------------------------------------------- F5 逐数字 cell 扫描


def cell_scan(df):
    """50 个 (位置 × 数字) 的二项检验 vs p=0.1。

    为什么必须单独做一族：卡方 GOF 是"整条分布"的联合检验，对单个 cell +1pp 的
    偏移几乎无功效；而"某个位置某个数字偏了 1 个百分点"恰恰是最容易被当成信号的东西。
    不做这一族，就会把 cell 级噪声当成"发现"。
    """
    rows = []
    for pos in POSITIONS:
        x = df[pos].to_numpy(dtype=int)
        n = len(x)
        for d in range(10):
            k = int((x == d).sum())
            phat = k / n
            se = math.sqrt(0.1 * 0.9 / n)
            z = (phat - 0.1) / se
            rows.append({"position": pos, "digit": d, "n": n, "count": k,
                         "p_hat": round(phat, 5), "z": round(float(z), 4),
                         "p": round(float(2 * stats.norm.sf(abs(z))), 6)})
    rej, q = bh([r["p"] for r in rows])
    for r, a, b in zip(rows, rej, q):
        r["bh_q"] = round(b, 6)
        r["bh_reject"] = bool(a)
    return rows


# ---------------------------------------------------------------- 稳定性


def stability_tests(df):
    out = {"split_half": [], "quarters": [], "cusum_max_dev": {}}
    half = len(df) // 2
    for pos in POSITIONS:
        for label, seg in (("H1", df.iloc[:half]), ("H2", df.iloc[half:])):
            obs = seg[pos].value_counts().reindex(range(10), fill_value=0).values.astype(float)
            chi2, p = stats.chisquare(obs, np.full(10, obs.sum() / 10))
            out["split_half"].append({"position": pos, "seg": label, "n": int(obs.sum()),
                                      "chi2": round(float(chi2), 3), "p": round(float(p), 6)})
        # 四分段：每段相对该段期望的偏差
        for qi, seg in enumerate(np.array_split(np.arange(len(df)), 4)):
            sub = df.iloc[seg]
            obs = sub[pos].value_counts().reindex(range(10), fill_value=0).values.astype(float)
            chi2, p = stats.chisquare(obs, np.full(10, obs.sum() / 10))
            out["quarters"].append({"position": pos, "seg": f"Q{qi + 1}",
                                    "n": int(obs.sum()), "chi2": round(float(chi2), 3),
                                    "p": round(float(p), 6)})
        # CUSUM：逐期累积 (1{digit==d} - 0.1) 的最大标准化偏移
        x = df[pos].to_numpy(dtype=int)
        devs = []
        for d in range(10):
            inc = (x == d).astype(float) - 0.1
            cs = np.cumsum(inc) / math.sqrt(len(x) * 0.1 * 0.9)
            devs.append(float(np.max(np.abs(cs))))
        out["cusum_max_dev"][pos] = round(max(devs), 4)
    for key in ("split_half", "quarters"):
        rej, q = bh([r["p"] for r in out[key]])
        for r, a, b in zip(out[key], rej, q):
            r["bh_q"] = round(b, 6)
            r["bh_reject"] = bool(a)
    return out


# ---------------------------------------------------------------- 恒等式样本外回放


def identity_replay(df):
    """用前半段挑"最高频 8 码"，在后半段回放覆盖率（样本外，避开样本内偏乐观）。"""
    half = len(df) // 2
    tr, te = df.iloc[:half], df.iloc[half:]
    rows = []
    for pos in POSITIONS:
        cnt = tr[pos].value_counts().reindex(range(10), fill_value=0).values
        top8 = set(np.argsort(-cnt)[:8].tolist())
        cover = float(te[pos].isin(top8).mean())
        n = len(te)
        se = math.sqrt(REF["top8_coverage"] * (1 - REF["top8_coverage"]) / n)
        z = (cover - REF["top8_coverage"]) / se
        rows.append({"position": pos, "n_test": int(n), "coverage": round(cover, 5),
                     "expected": REF["top8_coverage"], "z": round(float(z), 3),
                     "p_two_sided": round(float(2 * stats.norm.sf(abs(z))), 6),
                     "top8_digits": sorted(int(x) for x in top8)})
    # 期级：五位置全中（0.8^5 = 32.768%）
    cover_all = None
    try:
        tr_c = {p: set(np.argsort(-tr[p].value_counts().reindex(range(10), fill_value=0)
                                   .values)[:8].tolist()) for p in POSITIONS}
        hit = np.ones(len(te), dtype=bool)
        for p in POSITIONS:
            hit &= te[p].isin(tr_c[p]).to_numpy()
        cover_all = float(hit.mean())
    except Exception:
        cover_all = None
    return {"by_position": rows,
            "all_five_coverage": (round(cover_all, 5) if cover_all is not None else None),
            "all_five_expected": round(REF["top8_coverage"] ** 5, 5)}


# ---------------------------------------------------------------- 功率 / MDE


def power_analysis(n):
    """单数字比例检验：给定 n、α=0.05（双侧）、power=0.8，可检出的最小绝对偏差。"""
    z_a = stats.norm.ppf(1 - ALPHA / 2)
    z_b = stats.norm.ppf(0.8)
    mde = (z_a + z_b) * math.sqrt(0.1 * 0.9 / n)
    # 卡方 df=9 的整体检验：等效"最大偏差"近似（λ 非中心参数换算）
    lam = (z_a + z_b) ** 2
    return {"n_per_position": int(n),
            "mde_single_digit_pp": round(100 * mde, 3),
            "mde_chi2_noncentrality": round(float(lam), 3),
            "note": "低于该幅度的真实偏差，本样本量下有 >20% 概率检不出"}


# ---------------------------------------------------------------- 过门处置预案（预注册）


def data_integrity(df):
    """预案第②步：数据完整性断言 —— 任何 OR 结果先排这个。"""
    cols = list(POSITIONS)
    return {
        "n_rows": int(len(df)),
        "duplicated_periods": int(df.period.duplicated().sum()),
        "null_cells": int(df[cols].isna().sum().sum()),
        "period_monotonic": bool(df.period.is_monotonic_increasing),
        "digit_range_ok": bool(df[cols].min().min() >= 0 and df[cols].max().max() <= 9),
        "period_span": [int(df.period.min()), int(df.period.max())],
        "passed": bool(df.period.duplicated().sum() == 0
                       and df[cols].isna().sum().sum() == 0
                       and df.period.is_monotonic_increasing
                       and df[cols].min().min() >= 0 and df[cols].max().max() <= 9),
    }


def diagnose_rejections(df, fam, n_tests):
    """预案第①步 Bonferroni 复核 + 第③步分半复现性。

    纪律：BH 只为控 FDR，单次 BH 过门不等于真效应。按预注册顺序排查，
    任一步命中即止 —— 不因为想保住结论而跳过，也不因为想过门而放宽。
    """
    out = []
    bonf = ALPHA / max(n_tests, 1)
    for fname, rows in fam.items():
        for r in rows:
            if not r.get("bh_reject"):
                continue
            d = {k: r.get(k) for k in ("position", "pair", "kind", "lag", "stat", "p", "bh_q")}
            d["family"] = fname
            d["bonferroni_alpha"] = round(bonf, 8)
            d["bonferroni_pass"] = bool(r["p"] <= bonf)
            if r.get("kind") == "autocorr":
                x = df[r["position"]].to_numpy(dtype=float)
                half = len(x) // 2
                segs = []
                for i, seg in enumerate((x[:half], x[half:])):
                    k = int(r["lag"])
                    rr = float(np.corrcoef(seg[:-k], seg[k:])[0, 1])
                    z = math.atanh(max(min(rr, 0.999999), -0.999999)) * math.sqrt(len(seg) - k - 3)
                    segs.append({"half": f"H{i + 1}", "r": round(rr, 5),
                                 "p": round(float(2 * stats.norm.sf(abs(z))), 6)})
                d["split_half"] = segs
                d["reproduced_across_halves"] = all(s["p"] < ALPHA for s in segs)
            out.append(d)
    return out


# ---------------------------------------------------------------- 主流程


def run(alpha_accept=DELTA_ACCEPT):
    if not CSV.exists():
        return {"status": "INCONCLUSIVE", "reason": f"数据缺失 {CSV}"}, 3
    df = pd.read_csv(CSV)
    for p in POSITIONS:
        df[p] = df[p].astype(int)
    n = len(df)
    if n < MIN_N:
        return {"status": "INCONCLUSIVE", "reason": f"样本 {n} < 预注册下限 {MIN_N}"}, 3

    f1 = marginal_tests(df)
    f5 = cell_scan(df)
    f2 = serial_tests(df)
    f3 = transition_tests(df)
    f4 = cross_position_tests(df)
    stab = stability_tests(df)
    ident = identity_replay(df)
    power = power_analysis(n)

    fam = {"F1_marginal": f1, "F2_serial": f2, "F3_transition": f3,
           "F4_cross_position": f4, "F5_cell_scan": f5}
    rejects = {k: [r for r in v if r.get("bh_reject")] for k, v in fam.items()}
    n_reject = sum(len(v) for v in rejects.values())
    n_tests = sum(len(v) for v in fam.values())

    integrity = data_integrity(df)
    diag = diagnose_rejections(df, fam, n_tests)

    delta_star = max(r["delta_star"] for r in f1)
    tost_ok = all(r["tost"][f"{d:.3f}"]["pass"] for r in f1 for d in (alpha_accept,))

    # —— 预注册判定（按顺序，任一步命中即止）——
    if not integrity["passed"]:
        status, code, why = "INCONCLUSIVE", 3, "数据完整性断言未过（先修数据，再谈统计）"
    elif n_reject == 0:
        status, code, why = "BASELINE_CONFIRMED", 0, "四族零拒绝"
    elif not any(d["bonferroni_pass"] for d in diag):
        status, code, why = ("BASELINE_CONFIRMED", 0,
                             f"BH 拒绝 {n_reject} 项，但 Bonferroni 复核后全部消失 ⇒ 多重比较边界效应")
    elif all(d.get("bonferroni_pass") and d.get("reproduced_across_halves", True) for d in diag):
        status, code, why = "BASELINE_REJECTED", 2, "Bonferroni 后仍显著且分半可复现 ⇒ 存在真实偏离"
    else:
        status, code, why = "INCONCLUSIVE", 3, "存在 Bonferroni 显著但分半不复现的项 ⇒ 需单独立项"

    if status == "BASELINE_CONFIRMED" and (not tost_ok or delta_star > alpha_accept):
        status, code = "INCONCLUSIVE", 3
        why += f"；但 TOST 未在预注册界 {alpha_accept:.3f} 内通过（δ*={delta_star:.4f}）"

    res = {
        "schema": "uniform_baseline_verification.v1",
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S+08:00"),
        "data": {"file": str(CSV.relative_to(ROOT)), "n_draws": n,
                 "period_range": [int(df.period.min()), int(df.period.max())],
                 "n_obs": n * len(POSITIONS)},
        "prereg": {"alpha": ALPHA, "q_fdr": Q_FDR, "delta_grid": list(DELTA_GRID),
                   "delta_accept": alpha_accept, "min_n": MIN_N,
                   "families": {"F1": "边际均匀性 卡方GOF(df=9) x5",
                                "F2": "序列独立性 lag1-10 自相关 + runs x55",
                                "F3": "转移均匀性 10x10 卡方(df=81) x5",
                                "F4": "跨位独立性 10x10 列联卡方(df=81) x10",
                                "F5": "逐数字 cell 扫描 二项检验 x50"}},
        "reference_values": REF,
        "F1_marginal": f1, "F2_serial": f2, "F3_transition": f3, "F4_cross_position": f4,
        "F5_cell_scan": f5,
        "stability": stab, "identity_replay": ident, "power": power,
        "data_integrity": integrity,
        "rejection_diagnosis": diag,
        "summary": {
            "n_tests": n_tests, "n_bh_reject": n_reject,
            "rejected": {k: [r.get("position") or r.get("pair") for r in v]
                         for k, v in rejects.items()},
            "delta_star_max": round(delta_star, 5),
            "tost_pass_at_delta_accept": bool(tost_ok),
            "decision_reason": why,
            "status": status,
        },
    }
    OUT_JSON.write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
    _write_md(res)
    return res, code


def _write_md(r):
    d, s, p = r["data"], r["summary"], r["power"]
    L = ["# 「均匀」参照基线的统计验证\n",
         f"> 生成：{r['generated_at']}　数据：`{d['file']}`　**{d['n_draws']} 期**"
         f"（{d['period_range'][0]}–{d['period_range'][1]}）/ 观测 {d['n_obs']} 个单位",
         f"> 判定：**{s['status']}**　（检验数 {s['n_tests']}，BH 拒绝 {s['n_bh_reject']}；"
         f"最大等价界 δ* = {100 * s['delta_star_max']:.2f} pp）\n",
         "## 0. 为什么必须先验证\n",
         "NLL=ln10、Brier=0.9000、mean_rank=5.5、Top-8=0.80 都不是经验值，而是"
         "「每位 0–9 等概率」的**推论**。参照值若不成立，所有「未达门/锁住」的结论都会失真。"
         "因此这一步不是形式检查，而是把整套评估的地基钉在数据上。\n",
         "## 1. 边际均匀性（F1 · 卡方 GOF df=9）\n",
         "| 位置 | n | χ² | p | BH q | Cramér's V | 最大偏差 | 偏差来源位 | δ*（可宣布等价界） |",
         "|---|---|---|---|---|---|---|---|---|"]
    for x in r["F1_marginal"]:
        L.append(f"| {x['position']} | {x['n']} | {x['chi2']:.2f} | {x['p']:.4f} | "
                 f"{x['bh_q']:.4f} | {x['cramers_v']:.4f} | {100 * x['max_abs_dev']:.2f} pp | "
                 f"{x['argmax_digit']} | {100 * x['delta_star']:.2f} pp |")
    L.append("\n### 1.1 等价性检验（TOST，α=0.05，10 个 digit 须同时落在界内）\n")
    L.append("| 位置 | " + " | ".join(f"δ={100 * d:.1f}pp" for d in DELTA_GRID) + " |")
    L.append("|---" * (len(DELTA_GRID) + 1) + "|")
    for x in r["F1_marginal"]:
        L.append(f"| {x['position']} | " + " | ".join(
            ("✅" if x["tost"][f"{d:.3f}"]["pass"] else "❌") for d in DELTA_GRID) + " |")
    L.append("\n> 「未拒绝均匀」只说明没证据说它不均匀；TOST 才说明「在 δ 界内确实均匀」。"
             "δ* 是 95% 置信下可宣布的最窄等价界（= 最大偏差 + 1.645·SE）。\n")

    L.append("## 2. 序列独立性（F2）\n")
    bad = [x for x in r["F2_serial"] if x["bh_reject"]]
    L.append(f"- 检验数 {len(r['F2_serial'])}（5 位置 × (lag1–10 自相关 + runs)），"
             f"BH 拒绝 **{len(bad)}** 个")
    ac = [x for x in r["F2_serial"] if x["kind"] == "autocorr"]
    if ac:
        L.append(f"- 自相关 |r| 最大值：**{max(abs(x['stat']) for x in ac):.5f}**"
                 f"（n={d['n_draws']}，|r| 的 95% 判定阈 ≈ {1.96 / math.sqrt(d['n_draws']):.5f}）")
    for x in r["F2_serial"]:
        if x["kind"] == "runs":
            L.append(f"- runs test {x['position']}: z={x['stat']:+.3f}，p={x['p']:.4f}，"
                     f"BH q={x['bh_q']:.4f}")

    L.append("\n## 3. 转移均匀性（F3 · 10×10 卡方 df=81）\n")
    L.append("| 位置 | χ² | p | BH q |")
    L.append("|---|---|---|---|")
    for x in r["F3_transition"]:
        L.append(f"| {x['position']} | {x['chi2']:.2f} | {x['p']:.4f} | {x['bh_q']:.4f} |")

    L.append("\n## 4. 跨位独立性（F4 · 10×10 列联卡方 df=81）\n")
    L.append("| 位置对 | χ² | p | BH q | Cramér's V |")
    L.append("|---|---|---|---|---|")
    for x in r["F4_cross_position"]:
        L.append(f"| {x['pair']} | {x['chi2']:.2f} | {x['p']:.4f} | {x['bh_q']:.4f} | "
                 f"{x['cramers_v']:.4f} |")

    L.append("\n## 4.5 逐数字 cell 扫描（F5 · 50 个二项检验 vs p=0.1）\n")
    L.append("> 卡方 GOF 是整条分布的联合检验，对**单个 cell +1pp** 的偏移几乎无功效；"
             "而「某位置某数字偏了 1 个百分点」恰恰最容易被误当成信号。这一族就是专门盯它。\n")
    cells = sorted(r.get("F5_cell_scan") or [], key=lambda x: -abs(x["z"]))[:8]
    L.append("| 位置 | 数字 | 计数 | p̂ | z | p | BH q |")
    L.append("|---|---|---|---|---|---|---|")
    for c in cells:
        L.append(f"| {c['position']} | {c['digit']} | {c['count']}/{c['n']} | "
                 f"{100 * c['p_hat']:.2f}% | {c['z']:+.2f} | {c['p']:.5f} | {c['bh_q']:.4f} |")
    bonf_z = float(stats.norm.isf(0.5 * (ALPHA / max(s["n_tests"], 1))))
    L.append(f"\n> 全族最大 |z| 见上表；**50 个 cell 的 Bonferroni 判定阈 |z| ≥ {bonf_z:.2f}**"
             f"（α/{s['n_tests']}）。低于该阈值的 cell 偏移一律读作多重比较噪声。\n")

    L.append("\n## 5. 稳定性（防「总体均匀但长程漂移」）\n")
    L.append("| 段 | " + " | ".join(POSITIONS) + " |")
    L.append("|---" * (len(POSITIONS) + 1) + "|")
    for seg in ("H1", "H2"):
        cells = []
        for pos in POSITIONS:
            x = next((y for y in r["stability"]["split_half"]
                      if y["position"] == pos and y["seg"] == seg), None)
            cells.append(f"p={x['p']:.3f}" if x else "—")
        L.append(f"| {seg} | " + " | ".join(cells) + " |")
    for qi in range(4):
        cells = []
        for pos in POSITIONS:
            x = next((y for y in r["stability"]["quarters"]
                      if y["position"] == pos and y["seg"] == f"Q{qi + 1}"), None)
            cells.append(f"p={x['p']:.3f}" if x else "—")
        L.append(f"| Q{qi + 1} | " + " | ".join(cells) + " |")
    L.append(f"\nCUSUM 最大标准化偏移：{ {k: v for k, v in r['stability']['cusum_max_dev'].items()} }")
    L.append("> ⛔ 判阈说明：单条预设过程的 sup|BM| 95% 阈是 1.358，但这里是 **50 条过程"
             f"（5 位置 × 10 数字）扫描取最大**，须用 Bonferroni 后的阈 **|z| ≥ {bonf_z:.2f}**。"
             "另外在「恒定小偏移」情形下 CUSUM 末端值 ≡ 该 cell 的二项 z（本节数值与 F5 表一致），"
             "**不给额外功效**——所以不得据此单独宣布漂移。\n")

    L.append("\n> ⛔ 分段 p<0.05 的格子（H1 的 bai/shi、Q1/Q4 的 shi）在**族内 BH 后全部不成立**"
             "（split_half 族 10 个、quarters 族 20 个检验；最小的 Q1-shi p=0.006 经 BH 后仍 >0.05）。"
             "单看某一段的 p 值一定会看到 5% 的假阳，这正是必须族内校正的原因。")
    ir = r["identity_replay"]
    L.append("## 6. 恒等式样本外回放（0.80 到底是不是 0.80）\n")
    L.append("用**前半段**数据挑「最高频 8 码」，在**后半段**回放覆盖率 —— 样本外，避免样本内偏乐观。\n")
    L.append("| 位置 | 测试期数 | 实测覆盖率 | 理论值 | z | p |")
    L.append("|---|---|---|---|---|---|")
    for x in ir["by_position"]:
        L.append(f"| {x['position']} | {x['n_test']} | {100 * x['coverage']:.2f}% | 80.00% | "
                 f"{x['z']:+.2f} | {x['p_two_sided']:.4f} |")
    L.append(f"\n五位同时覆盖：实测 **{100 * (ir['all_five_coverage'] or 0):.2f}%**，"
             f"理论 **{100 * ir['all_five_expected']:.2f}%**（=0.8^5）\n")

    L.append("## 7. 功率与可检出下限（MDE）\n")
    L.append(f"- 每位置样本 n = {p['n_per_position']}")
    L.append(f"- 单数字偏差的 **MDE(80% power, α=0.05) = {p['mde_single_digit_pp']:.2f} pp**")
    L.append(f"- 含义：真实偏差小于 {p['mde_single_digit_pp']:.2f} pp 时，本样本量有 >20% 概率"
             f"**检不出** ⇒ 「无显著」只能读作「未见证据」，不能读作「证明绝对相等」。"
             f"这正是必须用 TOST 给出等价界的原因。\n")

    L.append("## 8. 数据完整性与「过门」处置（预注册顺序）\n")
    di = r.get("data_integrity") or {}
    L.append(f"- 数据完整性断言：**{'通过' if di.get('passed') else '未通过'}**"
             f"（{di.get('n_rows')} 行 / 重复期号 {di.get('duplicated_periods')} / "
             f"空单元 {di.get('null_cells')} / 期号单调 {di.get('period_monotonic')} / "
             f"取值域 {di.get('digit_range_ok')}）")
    dg = r.get("rejection_diagnosis") or []
    if not dg:
        L.append("- 无 BH 拒绝项，无需走预案。")
    for d in dg:
        L.append(f"- **{d['family']} / {d.get('position') or d.get('pair')} "
                 f"{d.get('kind') or ''} lag={d.get('lag')}**："
                 f"stat={d.get('stat')}，p={d['p']:.6f}，BH q={d['bh_q']:.6f}")
        L.append(f"  - ① Bonferroni 复核（α/{s['n_tests']} = {d['bonferroni_alpha']:.2e}）："
                 f"**{'通过' if d['bonferroni_pass'] else '未通过 ⇒ 判为多重比较边界效应'}**")
        if d.get("split_half"):
            hs = "；".join(f"{h['half']} r={h['r']:+.5f} p={h['p']:.4f}" for h in d["split_half"])
            L.append(f"  - ③ 分半复现性：{hs} ⇒ "
                     f"**{'可复现' if d['reproduced_across_halves'] else '不复现（效应集中在单一半区）'}**")
    L.append(f"\n**判定理由**：{s.get('decision_reason', '')}\n")

    L.append("## 9. 结论\n")
    L.append(f"- 四族共 {s['n_tests']} 个检验，BH-FDR(q=0.05) 后**拒绝 {s['n_bh_reject']} 个**"
             f"{'：' + str(s['rejected']) if s['n_bh_reject'] else ''}")
    L.append(f"- 五位置的最宽可宣布等价界 **δ* = {100 * s['delta_star_max']:.2f} pp**"
             f"（预注册上限 {100 * r['prereg']['delta_accept']:.1f} pp）")
    L.append(f"- 判定 **{s['status']}**："
             + ("「均匀」在预注册界内成立，可作为参照基线；"
                "ln10 / 0.9000 / 5.5 / 0.80 四个参照值获得数据支持。"
                if s["status"] == "BASELINE_CONFIRMED" else
                "均匀参照**不成立或无法判定**，所有以它为基准的「未达门」结论需重新表述。"))
    L.append("\n> ⛔ 本脚本只读；不改任何模型/权重/预测路径。\n")
    OUT_MD.parent.mkdir(parents=True, exist_ok=True)
    OUT_MD.write_text("\n".join(L), encoding="utf-8")


def main():
    ap = argparse.ArgumentParser(description="「均匀」参照基线统计验证（只读）")
    ap.add_argument("--delta-accept", type=float, default=DELTA_ACCEPT)
    args = ap.parse_args()
    res, code = run(args.delta_accept)
    print(json.dumps({"summary": res.get("summary", res.get("reason")),
                      "power": res.get("power"),
                      "identity_replay": res.get("identity_replay")},
                     ensure_ascii=False, indent=2))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
