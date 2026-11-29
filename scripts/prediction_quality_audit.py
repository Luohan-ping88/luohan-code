#!/usr/bin/env python3
"""预测质量度量（只读）：把「命中数」换成「名次 + 校准」的可度量诊断。

背景（2026-10-20 实测确立，勿再争）
-----------------------------------
* 排列五是 i.i.d.，Top-8 恒为 8 个**不同**数字、actual 在 0–9 均匀
  ⇒ **E[Top-8 命中率] ≡ 0.80 是数学恒等**，与模型质量无关。
  Top-5 / Top-3 同理恒为 0.50 / 0.30。故「命中 X/5」**不能**作为评价依据。
* 有信息量的只有两个连续量：
  1) **名次**（actual 在 fused_probs 中的排位，零假设 Uniform(1,10)）
  2) **校准**（Brier / LogLoss / ECE，零假设取均匀分布）
* 校准方向有硬定理：E[Brier] = (Σp² + 0.8)/10，仅 p 全 =0.1 时取最小 0.0900；
  E[LogLoss] = −(1/10)Σ log p_d ≥ log10 = 2.30259，同样仅均匀取等。
  ⇒ **i.i.d. 下任何锐化在期望上都严格劣于均匀预测**。

本脚本只读、不写任何预测链文件；输出 Markdown + JSON 供日循环尾部巡检。

用法
----
    venv\\Scripts\\python.exe scripts/prediction_quality_audit.py
    ... --since 2026222 --until 2026278
    ... --md-out reports/daily/prediction_quality_2026-10-20.md --json-out logs/prediction_quality.json

退出码：0 = 正常出数；3 = 无可用样本（数据缺失/未对账）。
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
from datetime import datetime

import numpy as np

POSITIONS = ("wan", "qian", "bai", "shi", "ge")
MODELS = ("stacking", "hmm", "copula", "bsts", "mamba", "itransformer")
RAW_FIELDS = ("p_stacking", "p_hmm", "p_copula", "p_bsts", "p_mamba", "p_itransformer")
HEALTHY_MODELS = ("stacking", "hmm", "copula", "bsts", "mamba")  # 剔除 itransformer 的对照

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ARCHIVE_PATH = os.path.join(ROOT, "data", "archive", "prediction_archive.json")
RAW_SCORE_PATH = os.path.join(ROOT, "data", "archive", "raw_model_scores.jsonl")
FUSION_TRACE_PATH = os.path.join(ROOT, "data", "archive", "fusion_trace.jsonl")

# 零假设基线（闭式，不依赖样本）
UNIFORM_BRIER = 0.09                     # (0.81 + 9*0.01)/10
UNIFORM_LOGLOSS = math.log(10.0)         # 2.302585
TOP_K_NULL = {8: 0.80, 5: 0.50, 3: 0.30}
RANK_NULL_MEAN = 5.5

# ⛔ 判定门槛（2026-10-20 客户指正后确立）：期望类恒等式是**渐近**性质，
# 低于该期数时观测偏离与零假设不可区分，禁止下方向性结论。
MIN_PERIODS_FOR_VERDICT = 100
Z_ALPHA = 1.959964                       # 双侧 5%
Z_POWER = 0.841621                       # 单侧 80% power

# 序贯检验（SPRT）参数：把「等够固定样本量」换成「证据够就停」
SPRT_ALPHA = 0.05                        # 误判"有信息"的概率
SPRT_BETA = 0.20                         # 误判"无信息"的概率
SPRT_H0_MU = 0.1                         # 零假设：p_actual = 0.1（无信息）
SPRT_H1_GRID = (0.105, 0.110, 0.120)     # 备择：p_actual 相对提升 5% / 10% / 20%
# 预注册主臂（O-116/O-123）：H1 档位中**最小**的那个 = 最小可检出效应量（+5% 提升）。
# 退出码 2、σ 敏感性、贝叶斯因子、分位置 SPRT 与 main_verdict **一律只认此臂**；
# 其余档位保留在 grid 中仅供对照展示，不得用于判定。
# ⛔ 真源在此：scripts/information_sentinel.py 的 PRIMARY_ARM_INDEX 必须引用本常量，
#   不得各自硬编码（O-123 的根因就是审计侧硬编码 [1]=0.110 与哨兵侧 [0]=0.105 分叉，
#   同一指标报出 −38.296 与 −8.332 两个数）。
PRIMARY_ARM_INDEX = 0
BF_PRIOR_TAUS = (0.01, 0.02)             # 贝叶斯因子先验尺度
FUSION_STAGES = (
    "p_fused",
    "p_scaled",
    "p_voted",
    "consistency",
    "p_after_mix",
    "p_after_mix_norm",
    "p_after_floor",
    "p_after_gap",
    "p_after_swb",
    "p_after_human",
    "p_final",
)
# O-99 影子对照所需的最少期数（不是校准判决门槛；热力学式的熵变化是构造性的，
# 但 Brier 方向仍需 ≥MIN_PERIODS_FOR_VERDICT 期才可判）
SHADOW_MIN_PERIODS = 30


# ────────────────────────────── 基础度量 ──────────────────────────────
def _norm(p):
    p = np.clip(np.asarray(p, dtype=float).ravel(), 1e-12, None)
    s = p.sum()
    return p / s if s > 0 else np.full(10, 0.1)


def rank_of_actual(p, actual):
    """1 = 最可能。平秩按严格大于计数（与归档 top_k 的 argsort 口径一致）。"""
    return 1 + int((p > p[actual] + 1e-15).sum())


def brier(p, actual):
    return float(((p - np.eye(10)[actual]) ** 2).sum() / 10.0)


def logloss(p, actual):
    return float(-math.log(max(p[actual], 1e-12)))


def norm_entropy(p):
    return float(-(p * np.log(p)).sum() / math.log(10.0))


def ece(p, actual, bins=10):
    """按预测概率分箱的期望校准误差（10 个数字视作 10 个 (p, hit) 对）。"""
    y = np.eye(10)[actual]
    total = 0.0
    for lo in np.linspace(0.0, 1.0, bins + 1)[:-1]:
        hi = lo + 1.0 / bins
        m = (p >= lo) & (p < hi)
        if not m.any():
            continue
        total += m.sum() * abs(p[m].mean() - y[m].mean())
    return float(total / 10.0)


def softmax_T(p, T):
    q = np.exp(np.log(np.clip(p, 1e-12, None)) / float(T))
    return q / q.sum()


def config_temperature(p):
    """生产口径温度（enhanced_predictor.py:4789-4792）：T = 0.5 + 1.5·H_norm，夹 [0.5, 2.0]。"""
    h = -(p * np.log(p + 1e-12)).sum() / math.log(10.0)
    return float(np.clip(0.5 + 1.5 * h, 0.5, 2.0))


def summarize(vals):
    a = np.asarray(vals, dtype=float)
    return {
        "n": int(a.size),
        "mean": float(a.mean()) if a.size else None,
        "sd": float(a.std(ddof=1)) if a.size > 1 else None,
    }


# ────────────────────────────── 统计检验 ──────────────────────────────
def _z_binom(hits, n, q):
    if n <= 0:
        return None, None
    se = math.sqrt(max(q * (1 - q) / n, 1e-30))
    z = (hits / n - q) / se
    # 双侧正态 p
    p = math.erfc(abs(z) / math.sqrt(2.0))
    return float(z), float(p)


def _chi2_uniform(counts):
    """名次 1..10 的卡方（df=9）。返回 (chi2, p)；p 用 Wilson–Hilferty 近似避免 scipy 依赖。"""
    exp = sum(counts) / 10.0
    if exp <= 0:
        return None, None
    chi2 = float(sum((c - exp) ** 2 / exp for c in counts))
    # Wilson–Hilferty: (chi2/k)^(1/3) ~ N(1 - 2/(9k), 2/(9k))
    k = 9.0
    z = ((chi2 / k) ** (1.0 / 3.0) - (1 - 2.0 / (9 * k))) / math.sqrt(2.0 / (9 * k))
    p = 0.5 * math.erfc(z / math.sqrt(2.0))
    return chi2, float(p)


def _t_one_sample(diffs):
    """单样本 t（vs 0），返回 (t, p, mean)。p 用正态近似（n 大时足够）。"""
    a = np.asarray(diffs, dtype=float)
    n = a.size
    if n < 2:
        return None, None, (float(a.mean()) if n else None)
    m = float(a.mean())
    sd = float(a.std(ddof=1))
    if sd == 0:
        return None, None, m
    t = m / (sd / math.sqrt(n))
    p = math.erfc(abs(t) / math.sqrt(2.0))
    return float(t), float(p), m


def _perm_signflip(diffs, n_perm=5000, seed=20261020):
    """符号翻转置换检验（单侧：观测均值是否显著为负）。"""
    a = np.asarray(diffs, dtype=float)
    if a.size < 5:
        return None
    obs = a.mean()
    rng = np.random.default_rng(seed)
    cnt = 0
    for _ in range(n_perm):
        s = rng.choice((-1.0, 1.0), size=a.size)
        if (a * s).mean() <= obs:
            cnt += 1
    return float((cnt + 1) / (n_perm + 1))


# ────────────────────────────── 数据装载 ──────────────────────────────
def load_archive(path=ARCHIVE_PATH):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def load_raw_scores(path=RAW_SCORE_PATH):
    out = {}
    if not os.path.isfile(path):
        return out
    with open(path, encoding="utf-8", errors="ignore") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                o = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(o, dict):
                continue
            per = o.get("period")
            pos = o.get("position")
            if per is None or pos not in POSITIONS:
                continue
            out[(str(per), pos)] = o
    return out


def load_fusion_trace(path=FUSION_TRACE_PATH):
    out = {}
    if not os.path.isfile(path):
        return out
    with open(path, encoding="utf-8", errors="ignore") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                o = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(o, dict):
                continue
            per, pos = o.get("period"), o.get("position")
            if per is None or pos not in POSITIONS:
                continue
            out[(str(per), pos)] = o
    return out


def build_samples(archive, since=None, until=None):
    """产出统一的位置级样本表（含 actual / top_k / fused_probs / 子模型原始向量）。"""
    samples = []
    for per in sorted(archive.keys()):
        if since and per < str(since):
            continue
        if until and per > str(until):
            continue
        entry = archive[per]
        actual = entry.get("actual")
        if not actual:
            continue
        preds = entry.get("predictions") or {}
        for pos in POSITIONS:
            p = preds.get(pos) or {}
            top_k = [int(x) for x in (p.get("top_k") or [])]
            if not top_k:
                continue
            samples.append(
                {
                    "period": per,
                    "position": pos,
                    "actual": int(actual[pos]),
                    "top_k": top_k,
                    "fused_probs": p.get("fused_probs") if len(p.get("fused_probs") or []) == 10 else None,
                    "weights_used": p.get("weights_used") or {},
                    "hit": {k: int(int(actual[pos]) in top_k[:k]) for k in (3, 5, 8)},
                }
            )
    return samples


# ────────────────────────────── 主分析 ──────────────────────────────
def audit_coverage(samples):
    n = len(samples)
    res = {"n": n}
    for k in (8, 5, 3):
        hits = sum(s["hit"][k] for s in samples)
        z, p = _z_binom(hits, n, TOP_K_NULL[k])
        res[f"top{k}"] = {
            "hits": hits,
            "rate": (hits / n if n else None),
            "null": TOP_K_NULL[k],
            "z": z,
            "p": p,
            "indistinguishable": (p is not None and p >= 0.05),
        }
    return res


def audit_rank(samples):
    rows = [s for s in samples if s["fused_probs"]]
    if not rows:
        return {"n": 0}
    ranks = [rank_of_actual(_norm(s["fused_probs"]), s["actual"]) for s in rows]
    counts = [sum(1 for r in ranks if r == i) for i in range(1, 11)]
    chi2, p = _chi2_uniform(counts)
    mean = float(np.mean(ranks))
    se = float(np.std(ranks, ddof=1) / math.sqrt(len(ranks))) if len(ranks) > 1 else None
    z_mean = ((mean - RANK_NULL_MEAN) / se) if se else None
    by_pos = {}
    for pos in POSITIONS:
        rs = [rank_of_actual(_norm(s["fused_probs"]), s["actual"]) for s in rows if s["position"] == pos]
        if rs:
            by_pos[pos] = {
                "n": len(rs),
                "mean_rank": float(np.mean(rs)),
                "se": float(np.std(rs, ddof=1) / math.sqrt(len(rs))) if len(rs) > 1 else None,
            }
    return {
        "n": len(rows),
        "counts": counts,
        "chi2": chi2,
        "chi2_p": p,
        "mean_rank": mean,
        "mean_rank_se": se,
        "mean_rank_z": z_mean,
        "miss_rate_9_10": sum(1 for r in ranks if r >= 9) / len(ranks),
        "by_position": by_pos,
    }


def audit_calibration(samples):
    """校准审计。**统计单位 = 期**（同一期 5 位不是独立重复），并给出可判定性门槛。

    ⛔ 恒等式的正确形式（2026-10-20 修正）
    --------------------------------------
    精确恒等（对任意单个预测 p，非期望）：
        Brier = (Σ_d p_d² + 1 − 2·p_actual) / 10
    取期望（actual 均匀 ⇒ E[1] = 1）：
        E[Brier] = (Σp² + 1 − 2·E[p_actual]) / 10
    只有当「预测与开奖独立」时才有 E[p_actual] = 0.1，此时
        E[Brier] = (Σp² + 0.8) / 10 ≥ 0.09（均匀最小）。
    **因此「均匀最优」是零假设下的结论，不能反过来用它证明零假设成立**（循环论证）。
    正确分解：
        ΔBrier = [ Δ(Σp²) − 2·ΔE(p_actual) ] / 10
                 └ 锐化项（正值=吃亏） └ 信息项（正值=占优）
    净方向由两项之比决定，不是「任何锐化必然更差」。
    """
    rows = [s for s in samples if s["fused_probs"]]
    if not rows:
        return {"n": 0}

    pos_cases = []  # (period, brier, logloss, p_actual, sum_p2)
    for s in rows:
        p = _norm(s["fused_probs"])
        a = s["actual"]
        pos_cases.append(
            (s["period"], brier(p, a), logloss(p, a), float(p[a]), float((p ** 2).sum()))
        )

    periods = sorted({c[0] for c in pos_cases})
    per_br = np.array([np.mean([c[1] for c in pos_cases if c[0] == k]) for k in periods])
    per_ll = np.array([np.mean([c[2] for c in pos_cases if c[0] == k]) for k in periods])
    per_pa = np.array([np.mean([c[3] for c in pos_cases if c[0] == k]) for k in periods])
    sum_p2 = float(np.mean([c[4] for c in pos_cases]))

    def _desc(arr, mu):
        t, pval, dmean = _t_one_sample(arr - mu)  # dmean = arr.mean() - mu
        n = int(arr.size)
        real_mean = float(arr.mean())
        sd = float(arr.std(ddof=1)) if n > 1 else None
        se = sd / math.sqrt(n) if sd else None
        mde = (Z_ALPHA + Z_POWER) * sd / math.sqrt(n) if sd and n > 1 else None
        return {
            "n_period": n,
            "mean": real_mean,
            "sd": sd,
            "se": se,
            "t": t,
            "p": pval,
            "mde": mde,
            "delta": dmean,
            "detectable": (mde is not None and dmean is not None and abs(dmean) >= mde),
        }

    br_p, ll_p, pa_p = _desc(per_br, UNIFORM_BRIER), _desc(per_ll, UNIFORM_LOGLOSS), _desc(per_pa, 0.1)

    # 块 bootstrap（按期重采样；不假设位间独立、不依赖正态）
    rng = np.random.default_rng(20261020)
    boot = {}
    for name, arr in (("brier", per_br), ("logloss", per_ll), ("p_actual", per_pa)):
        if arr.size < 5:
            continue
        n = arr.size
        draws = np.array([arr[rng.integers(0, n, n)].mean() for _ in range(5000)])
        boot[name] = [float(np.percentile(draws, 2.5)), float(np.percentile(draws, 97.5))]

    # 分解：Δ Brier = 锐化项 + 信息项
    sharpen = (sum_p2 - 0.1) / 10.0
    info = -2.0 * (pa_p["mean"] - 0.1) / 10.0 if pa_p["mean"] is not None else None
    total = br_p["delta"]

    # 要检出观测大小的偏离需要多少期
    need = None
    if br_p["sd"] and total not in (None, 0):
        need = int(math.ceil(((Z_ALPHA + Z_POWER) * br_p["sd"] / abs(total)) ** 2))

    n_period = len(periods)
    if n_period < MIN_PERIODS_FOR_VERDICT:
        verdict = "INSUFFICIENT_SAMPLE"
    elif br_p["detectable"]:
        verdict = "DETECTABLE"
    else:
        verdict = "NOT_DETECTABLE"

    ec = [ece(_norm(s["fused_probs"]), s["actual"]) for s in rows]
    ent = [norm_entropy(_norm(s["fused_probs"])) for s in rows]
    pmax = [float(_norm(s["fused_probs"]).max()) for s in rows]
    return {
        "n_pos": len(rows),
        "n_period": n_period,
        "period_range": [periods[0], periods[-1]],
        "position_level_reference": {
            # 仅作参考：位置级自由度被高估（同期 5 位不独立），**不得用于下结论**
            "n": len(pos_cases),
            "brier_t": _t_one_sample([c[1] - UNIFORM_BRIER for c in pos_cases])[0],
            "brier_p": _t_one_sample([c[1] - UNIFORM_BRIER for c in pos_cases])[1],
        },
        "period_level": {"brier": br_p, "logloss": ll_p, "p_actual": pa_p},
        "bootstrap_95ci": boot,
        "decomposition": {
            "sum_p2_mean": sum_p2,
            "p_actual_mean": pa_p["mean"],
            "sharpen_term": sharpen,
            "info_term": info,
            "total_delta": total,
            "reconciles": (
                None if info is None or total is None else abs((sharpen + info) - total) < 1e-9
            ),
        },
        "min_periods_for_verdict": MIN_PERIODS_FOR_VERDICT,
        "periods_needed_for_observed": need,
        "verdict": verdict,
        "ece": {"mean": float(np.mean(ec))},
        "norm_entropy": {"mean": float(np.mean(ent))},
        "p_max": {"mean": float(np.mean(pmax))},
    }


def audit_shrinkage(samples, lambdas=(0.0, 0.2, 0.4, 0.6, 0.8, 1.0)):
    """收缩扫描 p'=(1−λ)p+λ/10：**排序不变 ⇒ top_k 不变**，只改概率数值。"""
    rows = [s for s in samples if s["fused_probs"]]
    if not rows:
        return []
    out = []
    for lam in lambdas:
        br, ll, ent, mgs = [], [], [], []
        for s in rows:
            p = _norm(s["fused_probs"])
            q = (1 - lam) * p + lam * 0.1
            q = q / q.sum()
            a = s["actual"]
            br.append(brier(q, a))
            ll.append(logloss(q, a))
            ent.append(norm_entropy(q))
            desc = np.sort(q)[::-1]
            mgs.append(float(desc[7] - desc[8]))
        out.append(
            {
                "lambda": lam,
                "brier": float(np.mean(br)),
                "brier_delta": float(np.mean(br) - UNIFORM_BRIER),
                "logloss": float(np.mean(ll)),
                "norm_entropy": float(np.mean(ent)),
                "margin_8_9_median": float(np.median(mgs)),
            }
        )
    return out


def audit_model_ensemble(samples, raw_scores):
    """六子模型体检 + 剔除 itransformer 的对照（需 raw_model_scores）。"""
    rows = [s for s in samples if (s["period"], s["position"]) in raw_scores]
    if not rows:
        return {"n": 0}
    per_model = {}
    for m, f in zip(MODELS, RAW_FIELDS):
        br, ll, ec, ent, pmax, hit8 = [], [], [], [], [], []
        for s in rows:
            o = raw_scores[(s["period"], s["position"])]
            if not o.get(f) or len(o[f]) != 10:
                continue
            p = _norm(o[f])
            a = s["actual"]
            br.append(brier(p, a))
            ll.append(logloss(p, a))
            ec.append(ece(p, a))
            ent.append(norm_entropy(p))
            pmax.append(float(p.max()))
            hit8.append(int(a in np.argsort(-p, kind="stable")[:8]))
        if not br:
            continue
        per_model[m] = {
            "n": len(br),
            "brier": float(np.mean(br)),
            "brier_delta": float(np.mean(br) - UNIFORM_BRIER),
            "logloss": float(np.mean(ll)),
            "ece": float(np.mean(ec)),
            "norm_entropy": float(np.mean(ent)),
            "p_max": float(np.mean(pmax)),
            "top8_rate": float(np.mean(hit8)),
            "top1_hit": float(
                np.mean(
                    [
                        int(np.argmax(_norm(raw_scores[(s["period"], s["position"])][f])) == s["actual"])
                        for s in rows
                        if raw_scores[(s["period"], s["position"])].get(f)
                        and len(raw_scores[(s["period"], s["position"])][f]) == 10
                    ]
                )
            )
            if br
            else None,
        }
    # 六模型 vs 五模型（同一后处理：线性加权 + 生产温度）
    def _fuse(s, keys, names):
        o = raw_scores[(s["period"], s["position"])]
        w = np.array([float((o.get("weights_used") or {}).get(n, 0.0)) for n in names])
        if w.sum() <= 0:
            w = np.ones(len(names)) / len(names)
        w = w / w.sum()
        p = sum(wi * _norm(o[k]) for wi, k in zip(w, keys))
        return softmax_T(_norm(p), config_temperature(_norm(p)))

    b6, b5 = [], []
    for s in rows:
        o = raw_scores[(s["period"], s["position"])]
        if not all(o.get(f) and len(o[f]) == 10 for f in RAW_FIELDS):
            continue
        b6.append(brier(_fuse(s, RAW_FIELDS, MODELS), s["actual"]))
        b5.append(
            brier(
                _fuse(s, RAW_FIELDS[:5], HEALTHY_MODELS),
                s["actual"],
            )
        )
    t, p, d = _t_one_sample([y - x for x, y in zip(b6, b5)])
    return {
        "n": len(b6),
        "per_model": per_model,
        "six_model_brier": float(np.mean(b6)) if b6 else None,
        "five_model_brier": float(np.mean(b5)) if b5 else None,
        "drop_itransformer": {
            "delta": d,
            "t": t,
            "p": p,
            "perm_p": _perm_signflip([y - x for x, y in zip(b6, b5)]) if b6 else None,
        },
    }


def audit_fusion_trace(samples, trace):
    """逐层对账：p_final(落盘) 与归档 fused_probs 一致 ⇒ 快照链完整。"""
    rows = [
        s
        for s in samples
        if s["fused_probs"] and (s["period"], s["position"]) in trace
    ]
    if not rows:
        return {"n": 0}
    stage_stats = {st: {"brier": [], "norm_entropy": []} for st in FUSION_STAGES}
    dev_final, dev_close = [], []
    for s in rows:
        t = trace[(s["period"], s["position"])]
        a = s["actual"]
        arch = _norm(s["fused_probs"])
        for st in FUSION_STAGES:
            vec = t.get(st)
            if not vec or len(vec) != 10:
                continue
            p = _norm(vec)
            stage_stats[st]["brier"].append(brier(p, a))
            stage_stats[st]["norm_entropy"].append(norm_entropy(p))
        fin = t.get("p_final")
        if fin and len(fin) == 10:
            dev_final.append(float(np.abs(_norm(fin) - arch).max()))
        hum = t.get("p_after_human")
        if hum and len(hum) == 10:
            dev_close.append(float(np.abs(_norm(hum) - arch).max()))
    return {
        "n": len(rows),
        "stages": {
            st: {
                "n": len(v["brier"]),
                "brier": float(np.mean(v["brier"])) if v["brier"] else None,
                "norm_entropy": float(np.mean(v["norm_entropy"])) if v["norm_entropy"] else None,
            }
            for st, v in stage_stats.items()
            if v["brier"]
        },
        "max_dev_p_final_vs_archive": max(dev_final) if dev_final else None,
        "max_dev_p_after_human_vs_archive": max(dev_close) if dev_close else None,
        "reproduce_rate": (
            sum(1 for d in dev_final if d < 2e-5) / len(dev_final) if dev_final else None
        ),
    }


# ────────────────────────────── O-99 影子对照 ──────────────────────────────
def audit_shadow_normalization(trace, samples):
    """O-99 影子：`p_after_mix`（生产式） vs `p_after_mix_norm`（consistency 归一化）。

    背景
    ----
    生产式 `p_final = 0.65·p_scaled + 0.25·p_voted + 0.10·consistency` 中，
    `consistency` 是**秩加权计数**（sum≈5.5，不是概率分布），未归一就参与线性混合
    ⇒ 归一后它的实际权重≈37.9%，把温度层（唯一显著改善校准的一层）从 65% 挤到 44.8%。

    读法（重要，别搞混）
    --------------------
    * **熵的变化是构造性的**：归一化后 consistency 权重从 37.9% 降到 10%，平滑分量上升
      ⇒ 熵必然更接近 1。这一条**不需要统计检验**，是代数结果。
    * **top_k 换位数是可直接观测的**：决定影子方案会不会改选号。
    * **Brier 方向仍需 ≥100 期**：与 §3 同一把尺子（`MIN_PERIODS_FOR_VERDICT`）。
    """
    rows = []
    for s in samples:
        if not s["fused_probs"]:
            continue
        t = trace.get((s["period"], s["position"]))
        if not t:
            continue
        a, b = t.get("p_after_mix"), t.get("p_after_mix_norm")
        if not a or not b or len(a) != 10 or len(b) != 10:
            continue
        rows.append((s["period"], _norm(a), _norm(b), s["actual"], t))
    if not rows:
        return {"n": 0}

    periods = sorted({r[0] for r in rows})
    ent_p, ent_n, br_p, br_n, ov = [], [], [], [], []
    for _, p, q, a, _t in rows:
        ent_p.append(norm_entropy(p))
        ent_n.append(norm_entropy(q))
        br_p.append(brier(p, a))
        br_n.append(brier(q, a))
        top_p = set(np.argsort(-p, kind="stable")[:8].tolist())
        top_n = set(np.argsort(-q, kind="stable")[:8].tolist())
        ov.append(len(top_p & top_n))

    # 有效权重（用实测 consistency 求和的均值）
    sums = [float(np.sum(t.get("consistency") or [])) for _, _, _, _, t in rows if t.get("consistency")]
    c_sum = float(np.mean(sums)) if sums else None
    mix = (rows[0][4].get("mix_weights") or {})
    wf, wv, wc = (float(mix.get("fused", 0.65)), float(mix.get("voted", 0.25)),
                  float(mix.get("consistency", 0.10)))
    eff_prod = eff_norm = None
    if c_sum:
        tot_p = wf + wv + wc * c_sum
        tot_n = wf + wv + wc
        eff_prod = {"fused": wf / tot_p, "voted": wv / tot_p, "consistency": wc * c_sum / tot_p}
        eff_norm = {"fused": wf / tot_n, "voted": wv / tot_n, "consistency": wc / tot_n}

    t, p, d = _t_one_sample([y - x for x, y in zip(br_p, br_n)])
    perm = _perm_signflip([y - x for x, y in zip(br_p, br_n)])
    return {
        "n": len(rows),
        "n_period": len(periods),
        "min_periods_for_verdict": MIN_PERIODS_FOR_VERDICT,
        "shadow_min_periods": SHADOW_MIN_PERIODS,
        "consistency_sum_mean": c_sum,
        "effective_weight_prod": eff_prod,
        "effective_weight_norm": eff_norm,
        "norm_entropy": {"prod": float(np.mean(ent_p)), "norm": float(np.mean(ent_n))},
        "brier": {
            "prod": float(np.mean(br_p)),
            "norm": float(np.mean(br_n)),
            "delta": d,
            "t": t,
            "p": p,
            "perm_p": perm,
            "verdict": (
                "INSUFFICIENT_SAMPLE" if len(periods) < MIN_PERIODS_FOR_VERDICT else "JUDGEABLE"
            ),
        },
        "topk": {
            "same_set_ratio": float(np.mean([1.0 if o == 8 else 0.0 for o in ov])),
            "overlap_mean": float(np.mean(ov)),
            "readable": len(periods) >= SHADOW_MIN_PERIODS,
        },
    }


# ────────────────────────────── 序贯信息侦测 ──────────────────────────────
def _sprt_llr(xi, mu0, mu1, sigma):
    """正态均值 SPRT 的单步对数似然比（σ 已知近似）。"""
    return (mu1 - mu0) / sigma ** 2 * (xi - (mu0 + mu1) / 2.0)


def _logsumexp(a):
    """数值稳定的 log(Σexp(a))（避免 BF 在强证据时下溢成 0/None）。"""
    a = np.asarray(a, dtype=float)
    m = float(np.max(a))
    return m + float(np.log(np.exp(a - m).sum()))


def _bayes_factor_10(xs, mu0, mu1_center, tau, sigma):
    """BF10：H0(μ=mu0) vs H1(μ~N(mu1_center, tau²))，σ 已知、正态似然。

    >3 支持有信息；<1/3 支持无信息；介于两者=证据不足（Jeffreys 标度）。
    全程在 log 域计算：似然绝对量级 ~1e4，先 exp 再相减会下溢。
    """
    s2 = sigma ** 2
    log_l0 = float(np.sum(-0.5 * ((xs - mu0) ** 2) / s2))
    grid = np.linspace(mu1_center - 4 * tau, mu1_center + 4 * tau, 401)
    log_w = -0.5 * ((grid - mu1_center) / tau) ** 2
    log_w = log_w - _logsumexp(log_w)
    log_l1 = np.array([float(np.sum(-0.5 * ((xs - g) ** 2) / s2)) for g in grid])
    log_m1 = _logsumexp(log_l1 + log_w)
    return float(np.exp(log_m1 - log_l0))


def audit_sequential(samples):
    """序贯检验：**不预设样本量**，用累积 LLR / 贝叶斯因子判「有无可检出信息」。

    为什么需要它
    ------------
    固定样本 t 检验必须先定样本量：55 期 → p=0.91 → 只能说「不可判，需 161 期」。
    但这只是**方法的局限**，不是数据没有答案。SPRT 边收数据边判：
      H0: p_actual = 0.100（无信息）  vs  H1: p_actual = 0.110（+10%）
      上界 A = ln((1−β)/α)，下界 B = ln(β/(1−α))
    若累积 LLR ≤ B ⇒ 以 β 风险接受「无信息」；≥ A ⇒ 以 α 风险接受「有信息」。
    这样「无信息」也能被判出来，而不是永远悬在"不可判"。

    前提：期级观测近似独立同分布、σ 稳定。σ 漂移时须分段重算（见 sensitivity）。
    """
    rows = [s for s in samples if s["fused_probs"]]
    if len(rows) < 10:
        return {"n_period": len(rows), "verdict": "INSUFFICIENT_SAMPLE"}

    pos_cases = []
    for s in rows:
        p = _norm(s["fused_probs"])
        pos_cases.append((s["period"], s["position"], float(p[s["actual"]])))
    periods = sorted({c[0] for c in pos_cases})
    xs = np.array([np.mean([c[2] for c in pos_cases if c[0] == k]) for k in periods])
    sigma = float(xs.std(ddof=1))
    if sigma <= 0:
        return {"n_period": int(xs.size), "verdict": "DEGENERATE_SIGMA"}

    A = math.log((1 - SPRT_BETA) / SPRT_ALPHA)
    B = math.log(SPRT_BETA / (1 - SPRT_ALPHA))

    def _sprt(xs_local, mu1, s):
        lam = np.cumsum([_sprt_llr(v, SPRT_H0_MU, mu1, s) for v in xs_local])
        hit_a = int(np.argmax(lam >= A) + 1) if (lam >= A).any() else None
        hit_b = int(np.argmax(lam <= B) + 1) if (lam <= B).any() else None
        if hit_a is not None:
            verdict = "INFORMATION_DETECTED"
        elif hit_b is not None:
            verdict = "NO_INFORMATION"
        else:
            verdict = "KEEP_OBSERVING"
        return {
            "mu1": mu1,
            "llr_final": float(lam[-1]),
            "bound_upper": A,
            "bound_lower": B,
            "stopped_at": hit_a or hit_b,
            "verdict": verdict,
        }

    grid = [_sprt(xs, mu1, sigma) for mu1 in SPRT_H1_GRID]

    # σ 敏感性：结论是否依赖 σ 的精确估计
    sens = []
    for mult in (0.8, 1.0, 1.2, 1.5, 2.0):
        llr_k = float(
            np.sum([_sprt_llr(v, SPRT_H0_MU, SPRT_H1_GRID[PRIMARY_ARM_INDEX], sigma * mult) for v in xs])
        )
        sens.append(
            {
                "sigma_mult": mult,
                "llr": llr_k,
                "verdict": (
                    "INFORMATION_DETECTED" if llr_k >= A else ("NO_INFORMATION" if llr_k <= B else "KEEP_OBSERVING")
                ),
            }
        )

    bf = {}
    for tau in BF_PRIOR_TAUS:
        bf[str(tau)] = _bayes_factor_10(xs, SPRT_H0_MU, SPRT_H1_GRID[PRIMARY_ARM_INDEX], tau, sigma)

    # 分位置（多重比较前先看原始；5 位 ⇒ 需要时再走 BH）
    by_pos = {}
    for pos in POSITIONS:
        sub = np.array([np.mean([c[2] for c in pos_cases if c[0] == k and c[1] == pos]) for k in periods])
        s_pos = float(sub.std(ddof=1))
        if s_pos <= 0:
            continue
        by_pos[pos] = _sprt(sub, SPRT_H1_GRID[PRIMARY_ARM_INDEX], s_pos)
        by_pos[pos]["p_actual_mean"] = float(sub.mean())
        by_pos[pos]["sigma"] = s_pos

    main_verdict = grid[PRIMARY_ARM_INDEX]["verdict"]
    return {
        "n_period": int(xs.size),
        "sigma": sigma,
        "p_actual_mean": float(xs.mean()),
        "alpha": SPRT_ALPHA,
        "beta": SPRT_BETA,
        "grid": grid,
        "sensitivity": sens,
        "bayes_factor_10": bf,
        "by_position": by_pos,
        "verdict": main_verdict,
        "still_observing_positions": [p for p, d in by_pos.items() if d["verdict"] == "KEEP_OBSERVING"],
    }


# ────────────────────────────── 报告 ──────────────────────────────
def _fmt_p(p):
    if p is None:
        return "—"
    if p < 1e-4:
        return f"{p:.2e}"
    return f"{p:.4f}"


def _mark(sig):
    return "✅" if sig else "⚠️"


def render_md(result):
    cov, rank, cal = result["coverage"], result["rank"], result["calibration"]
    sh, ens, tr = result["shrinkage"], result["ensemble"], result["fusion_trace"]
    L = []
    L.append(f"# 预测质量度量 — {result['generated_at'][:10]}")
    L.append("")
    L.append(f"> 样本区间：{result['range']['since'] or '全部'} ~ {result['range']['until'] or '全部'}"
             f" | 位置样本 n={cov['n']} | 名次/校准 n={rank.get('n', 0)} | 逐模型 n={ens.get('n', 0)}")
    L.append("> 只读诊断，不写任何预测链文件。口径：**Top-k 期望是数学恒等，不作评价依据**。")
    L.append("")
    L.append("## 1. 覆盖（仅作健全性检查，非质量指标）")
    L.append("")
    L.append("| 指标 | 实测 | 零假设（恒等） | z | p | 判读 |")
    L.append("|---|---|---|---|---|---|")
    for k in (8, 5, 3):
        d = cov[f"top{k}"]
        L.append(f"| Top-{k} | {d['rate']:.4f} | {d['null']:.2f} | "
                 f"{d['z']:+.2f} | {_fmt_p(d['p'])} | {_mark(d['indistinguishable'])} 与恒等不可区分 |")
    L.append("")
    L.append("## 2. 名次（唯一有信息量的排序量）")
    L.append("")
    if rank.get("n"):
        L.append(f"- n={rank['n']}；平均名次 **{rank['mean_rank']:.3f}**（零假设 5.500，"
                 f"se={rank['mean_rank_se']:.3f}，z={rank['mean_rank_z']:+.2f}）")
        L.append(f"- 名次分布卡方 **{rank['chi2']:.2f}**（df=9，p={_fmt_p(rank['chi2_p'])}）"
                 f" ⇒ {_mark((rank['chi2_p'] or 0) >= 0.05)} 与 Uniform(1,10) 不可区分")
        L.append(f"- 漏失率（rank 9–10）**{rank['miss_rate_9_10']*100:.1f}%**（零假设 20%）")
        L.append("")
        L.append("| 名次 | " + " | ".join(str(i) for i in range(1, 11)) + " |")
        L.append("|---|" + "---|" * 10)
        L.append("| 次数 | " + " | ".join(str(c) for c in rank["counts"]) + " |")
        L.append("| 分位置均名次 | " + " | ".join(
            f"{p}:{rank['by_position'].get(p, {}).get('mean_rank', float('nan')):.2f}"
            for p in POSITIONS) + " |")
    else:
        L.append("- 无 `fused_probs` 样本，跳过。")
    L.append("")
    L.append("## 3. 校准（唯一可优化的诚实指标，但**有可判定性门槛**）")
    L.append("")
    if cal.get("n_period"):
        pl = cal["period_level"]
        L.append(f"**样本结构**：位置级 n={cal['n_pos']}，**统计独立单位 = 期** n={cal['n_period']}"
                 f"（{cal['period_range'][0]}–{cal['period_range'][1]}）"
                 f"；判定门槛 **{cal['min_periods_for_verdict']} 期**。")
        L.append("")
        L.append(f"**当前判定：`{cal['verdict']}`** ⇒ "
                 + ("⛔ 样本不足，**不得**对校准方向下任何结论（观测偏离小于最小可检测效应）。"
                    if cal["verdict"] == "INSUFFICIENT_SAMPLE"
                    else ("✅ 观测偏离超过最小可检测效应。" if cal["verdict"] == "DETECTABLE"
                          else "⚠️ 样本量达标但观测偏离仍低于 MDE。")))
        L.append("")
        L.append("| 指标 | 期级均值 | 零假设 | 差 | se | t | p | MDE(80% power) | 可检出 |")
        L.append("|---|---|---|---|---|---|---|---|---|")
        for name, key, mu in (("Brier", "brier", UNIFORM_BRIER),
                              ("LogLoss", "logloss", UNIFORM_LOGLOSS),
                              ("p_actual", "p_actual", 0.1)):
            d = pl[key]
            L.append(f"| {name} | {d['mean']:.6f} | {mu:.6f} | {d['delta']:+.6f} | {d['se']:.6f} | "
                     f"{d['t']:+.2f} | {_fmt_p(d['p'])} | {d['mde']:.6f} | "
                     f"{'✅' if d['detectable'] else '❌'} |")
        L.append("")
        b = cal["bootstrap_95ci"]
        if b:
            L.append("**块 bootstrap（按期重采样，5000 次）**："
                     + "；".join(
                         f"{k} 95%CI=[{v[0]:.6f}, {v[1]:.6f}]"
                         for k, v in b.items())
                     + "。")
            L.append("")
        dec = cal["decomposition"]
        L.append("**Brier 偏离分解**（精确恒等 `Brier ≡ (Σp² + 1 − 2·p_actual)/10`，"
                 "故 `ΔBrier = 锐化项 + 信息项`）：")
        L.append("")
        L.append("| 项 | 值 | 方向判读 |")
        L.append("|---|---|---|")
        L.append(f"| Σp²（锐化程度） | {dec['sum_p2_mean']:.6f}（均匀 0.1） | 高于 0.1 ⇒ 锐化项为正（对 Brier 不利） |")
        L.append(f"| 锐化项 Δ(Σp²)/10 | **{dec['sharpen_term']:+.6f}** | "
                 f"{'拖累' if dec['sharpen_term'] > 0 else '改善'} |")
        L.append(f"| 信息项 −2ΔE(p_actual)/10 | **{dec['info_term']:+.6f}** | "
                 f"{'有正信息（改善）' if (dec['info_term'] or 0) > 0 else '无正信息'} |")
        L.append(f"| 合计 ΔBrier | **{dec['total_delta']:+.6f}** | "
                 f"对账{'✅' if dec.get('reconciles') else '❌'} |")
        L.append("")
        L.append(f"> 要可靠检出当前量级（{abs(dec['total_delta']):.6f}）的偏离，"
                 f"约需 **{cal['periods_needed_for_observed']} 期**。")
        L.append("")
        L.append("| 辅助指标 | 实测 | 参照 |")
        L.append("|---|---|---|")
        L.append(f"| ECE | {cal['ece']['mean']:.4f} | ≈0 |")
        L.append(f"| 归一熵 H/log10 | {cal['norm_entropy']['mean']:.4f} | 1.0000 |")
        L.append(f"| p_max | {cal['p_max']['mean']:.4f} | 0.1000 |")
        L.append("")
        L.append("> ⛔ **表述纪律（2026-10-20 修正）**：`E[Brier]=(Σp²+0.8)/10` 只在"
                 "「预测与开奖独立（E[p_actual]=0.1）」时成立；因此**不能用它去证明独立性**"
                 "（循环论证）。正确读法是上面的两项分解：锐化推高 Brier、信息压低 Brier，"
                 "净方向由两者之比决定，**不是「任何锐化必然更差」**。")
    else:
        L.append("- 无 `fused_probs` 样本，跳过。")
    L.append("")
    if sh:
        L.append("## 4. 收缩扫描（p'=(1−λ)p+λ/10，**排序不变 ⇒ top_k 不变**）")
        L.append("")
        L.append("| λ | Brier | ΔBrier | LogLoss | 归一熵 | 8/9 名边际中位 |")
        L.append("|---|---|---|---|---|---|")
        for r in sh:
            L.append(f"| {r['lambda']:.1f} | {r['brier']:.5f} | {r['brier_delta']:+.6f} | "
                     f"{r['logloss']:.4f} | {r['norm_entropy']:.4f} | {r['margin_8_9_median']:.2e} |")
        L.append("")
        L.append("> 校准与边界区分度是同一旋钮两端：λ↑ 校准变好、Top-8 第 8/9 名边际变小。"
                 "**属产品取舍，需客户拍板。**")
        L.append("")
    if ens.get("n"):
        L.append("## 5. 六子模型体检 + 剔模对照")
        L.append("")
        L.append("| 模型 | n | Brier | ΔBrier | LogLoss | ECE | 归一熵 | p_max | Top-1 命中 |")
        L.append("|---|---|---|---|---|---|---|---|---|")
        for m in MODELS:
            d = ens["per_model"].get(m)
            if not d:
                continue
            L.append(f"| {m} | {d['n']} | {d['brier']:.5f} | {d['brier_delta']:+.5f} | "
                     f"{d['logloss']:.4f} | {d['ece']:.4f} | {d['norm_entropy']:.4f} | "
                     f"{d['p_max']:.4f} | {d['top1_hit']:.3f} |")
        L.append("")
        dr = ens["drop_itransformer"]
        L.append(f"- 六模型 Brier **{ens['six_model_brier']:.5f}** → 五模型（剔 itransformer）"
                 f"**{ens['five_model_brier']:.5f}**；配对差 **{dr['delta']:+.6f}**"
                 f"（t={dr['t']:+.2f}, p={_fmt_p(dr['p'])}, 置换 p={_fmt_p(dr['perm_p'])}）"
                 f" ⇒ {_mark((dr['p'] or 1) >= 0.05)} **未达 0.05 门，不可直接接线**")
        L.append("")
        L.append("> ⛔ 剔除组件会改变排序 ⇒ 属「改预测主链」，须先过影子通道（≥30 条裁决 + FDR/置换）。")
        L.append("")
    if tr.get("n"):
        L.append("## 6. 融合管道逐层对账")
        L.append("")
        L.append(f"- 快照样本 n={tr['n']}；`p_final` vs 归档 max|Δ| = "
                 f"{tr['max_dev_p_final_vs_archive']:.2e}；复现率 "
                 f"**{tr['reproduce_rate']*100:.1f}%**（阈值 2e-5）")
        L.append("")
        L.append("| 阶段 | n | Brier | ΔBrier(vs 均匀) | 归一熵 |")
        L.append("|---|---|---|---|---|")
        for st in FUSION_STAGES:
            d = tr["stages"].get(st)
            if not d:
                continue
            L.append(f"| {st} | {d['n']} | {d['brier']:.5f} | {d['brier']-UNIFORM_BRIER:+.6f} | "
                     f"{d['norm_entropy']:.4f} |")
        L.append("")
        L.append("> 读法：Brier 逐层**下降**=该层在改善校准；**上升**=该层在制造额外锐度（负资产）。")
        L.append("")
        sh = result.get("shadow_norm") or {}
        if sh.get("n"):
            L.append("**O-99 影子对照**（`p_after_mix` 生产式 vs `p_after_mix_norm` 归一化 consistency）：")
            L.append("")
            L.append(f"- 样本 n={sh['n']}（**{sh['n_period']} 期**）；consistency 实测求和均值 "
                     f"**{sh['consistency_sum_mean']:.3f}**（非概率分布 ⇒ 未归一就被放大）")
            if sh.get("effective_weight_prod"):
                a, b = sh["effective_weight_prod"], sh["effective_weight_norm"]
                L.append(f"- 有效权重：**生产式** fused {a['fused']:.1%} / voted {a['voted']:.1%} / "
                         f"consistency **{a['consistency']:.1%}**；**归一化后** "
                         f"fused {b['fused']:.1%} / voted {b['voted']:.1%} / consistency {b['consistency']:.1%}")
            L.append(f"- 归一熵：生产式 **{sh['norm_entropy']['prod']:.4f}** → 归一化后 "
                     f"**{sh['norm_entropy']['norm']:.4f}**（向 1 靠拢 ⇒ 锐化下降；此项**代数必然**，无需检验）")
            L.append(f"- Top-8 选号：完全一致的样本 **{sh['topk']['same_set_ratio']*100:.1f}%**，"
                     f"平均交集 **{sh['topk']['overlap_mean']:.2f}/8**"
                     f"（{'可读' if sh['topk']['readable'] else f'样本 <{sh['shadow_min_periods']} 期，仅参考'}）")
            bd = sh["brier"]
            L.append(f"- Brier：生产式 **{bd['prod']:.5f}** → 归一化 **{bd['norm']:.5f}**"
                     f"（Δ={bd['delta']:+.6f}, t={bd['t']:+.2f}, p={_fmt_p(bd['p'])}, "
                     f"置换 p={_fmt_p(bd['perm_p'])}）")
            L.append(f"- 判定：`{bd['verdict']}`"
                     + (f" ⇒ ⛔ 期数 <{sh['min_periods_for_verdict']}，**Brier 方向不可判**"
                        if bd["verdict"] == "INSUFFICIENT_SAMPLE" else " ⇒ 可判"))
            L.append("")
            L.append("> ⛔ 三件事别混：熵下降是**代数必然**（不需检验）；top_k 变化是**可观测量**；"
                     "Brier 方向**仍需 ≥100 期**。影子分布只落盘、不写回 p_final。")
            L.append("")
    sq = result.get("sequential") or {}
    L.append("## 7. 序贯信息侦测（SPRT + 贝叶斯因子）—— **不预设样本量**")
    L.append("")
    if sq.get("n_period") and sq.get("grid"):
        L.append(f"观测序列：每期 p_actual 均值，n_period=**{sq['n_period']}**，σ̂=**{sq['sigma']:.6f}**，"
                 f"期均 p_actual=**{sq['p_actual_mean']:.6f}**（零假设 0.100）。")
        L.append("")
        L.append(f"H0: p_actual=0.100（无信息） vs H1: p_actual>0.100；"
                 f"α={sq['alpha']}, β={sq['beta']} ⇒ 上界 A={sq['grid'][0]['bound_upper']:.3f}、"
                 f"下界 B={sq['grid'][0]['bound_lower']:.3f}。")
        L.append("")
        L.append("| H1 设定 | 累积 LLR | 触界期 | 判定 |")
        L.append("|---|---|---|---|")
        for g in sq["grid"]:
            L.append(f"| p_actual={g['mu1']:.3f}（+{100*(g['mu1']/0.1-1):.0f}%） | "
                     f"{g['llr_final']:+.3f} | {g['stopped_at'] or '—'} | `{g['verdict']}` |")
        L.append("")
        bf = sq.get("bayes_factor_10") or {}
        if bf:
            L.append("**贝叶斯因子**（H1: μ~N(0.110, τ²)）："
                     + "；".join(f"τ={k} → BF10=**{v:.3f}**（BF01≈{1/v:.1f}）"
                                 for k, v in bf.items() if v)
                     + "。按 Jeffreys 标度：BF01>10 = **强证据支持无信息**。")
            L.append("")
        L.append("**σ 敏感性**（结论是否依赖 σ 估计）：")
        L.append("")
        L.append("| σ 倍数 | LLR(μ1=0.110) | 判定 |")
        L.append("|---|---|---|")
        for s in sq["sensitivity"]:
            L.append(f"| ×{s['sigma_mult']:.1f} | {s['llr']:+.2f} | `{s['verdict']}` |")
        L.append("")
        bp = sq.get("by_position") or {}
        if bp:
            L.append("**分位置**（每位置独立 SPRT，多重比较前先看原始）：")
            L.append("")
            L.append("| 位置 | p_actual 均值 | σ | LLR | 判定 |")
            L.append("|---|---|---|---|---|")
            for p in POSITIONS:
                d = bp.get(p)
                if not d:
                    continue
                L.append(f"| {p} | {d['p_actual_mean']:.6f} | {d['sigma']:.6f} | "
                         f"{d['llr_final']:+.2f} | `{d['verdict']}` |")
            L.append("")
            if sq.get("still_observing_positions"):
                L.append(f"> 仍在观测的位置：**{'、'.join(sq['still_observing_positions'])}** "
                         "—— 若存在真信号，它会最先触上界，应作为下一轮的盯防对象。")
                L.append("")
        L.append("> 读法：SPRT 与固定样本 t 检验**不矛盾** —— 后者要求事前定样本量（55 期→不可判），"
                 "前者累积证据比（同样 55 期可能已可判「无信息」）。"
                 "**「无信息」是有价值的结论，不是失败**；它把优化方向从『提高预测』转向『诚实交付 + 降本』。")
        L.append("")
        L.append("> ⚠️ 前提：期级观测近似独立同分布、σ 稳定。若 σ 漂移（数据源/规则变更），"
                 "须分段重算，不可跨段累加 LLR。")
    else:
        L.append("- 样本不足（<10 期），跳过。")
    L.append("")
    L.append("## 8. 结论口径（写入任何报告前必读）")
    L.append("")
    L.append("1. **禁止**用「命中 X/5」下结论 —— Top-8/Top-5/Top-3 期望恒为 0.80/0.50/0.30。")
    L.append("2. 结论必须同时给：平均名次（+零假设 z）、Brier/LogLoss（+零假设差、se、p、MDE）。")
    L.append("3. 「与零假设不可区分」必须附检验统计量，不得只写「无明显异常」。")
    L.append(f"4. ⛔ **期数 < {MIN_PERIODS_FOR_VERDICT} 时禁止对校准方向下结论**"
             "（观测偏离小于 MDE 时，正负都能被噪声翻转）。统计独立单位是**期**，"
             "不是位置 —— 同期 5 位不得当作 5 个独立重复。")
    L.append("5. ⛔ 「均匀最优」是**零假设下**的结论（需 E[p_actual]=0.1）。"
             "不得用它反证独立性；引用时必须写成两项分解（锐化项 + 信息项）。")
    L.append("6. ⛔ 判「有无信息」优先用**序贯检验**（§7，SPRT + BF）：固定样本 t 检验在样本不足时"
             "只能报不可判，而 SPRT 常能在同一数据上给出「无信息」的结论。"
             "两者都不可越过的前提是：**观测须按期聚合、σ 须稳定**。")
    L.append("7. 可优化项只有**校准**与**可审计性**；「提升命中率」在数学上不成立。")
    L.append("")
    return "\n".join(L)


def main(argv=None):
    ap = argparse.ArgumentParser(description="PL5 预测质量度量（只读）")
    ap.add_argument("--since", help="起始期号（YYYYMMDD，含）")
    ap.add_argument("--until", help="结束期号（YYYYMMDD，含）")
    ap.add_argument("--md-out", default=None)
    ap.add_argument("--json-out", default=None)
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args(argv)

    archive = load_archive()
    samples = build_samples(archive, args.since, args.until)
    if not samples:
        print("[PQ] 无可用样本（归档缺失或尚未对账）", file=sys.stderr)
        return 3

    raw_scores = load_raw_scores()
    trace = load_fusion_trace()

    result = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "range": {"since": args.since, "until": args.until},
        "coverage": audit_coverage(samples),
        "rank": audit_rank(samples),
        "calibration": audit_calibration(samples),
        "shrinkage": audit_shrinkage(samples),
        "ensemble": audit_model_ensemble(samples, raw_scores),
        "fusion_trace": audit_fusion_trace(samples, trace),
        "shadow_norm": audit_shadow_normalization(trace, samples),
        "sequential": audit_sequential(samples),
        "paths": {
            "archive": ARCHIVE_PATH,
            "raw_scores": RAW_SCORE_PATH,
            "fusion_trace": FUSION_TRACE_PATH,
            "raw_scores_present": os.path.isfile(RAW_SCORE_PATH),
            "fusion_trace_present": os.path.isfile(FUSION_TRACE_PATH),
        },
    }

    today = datetime.now().strftime("%Y-%m-%d")
    md_out = args.md_out or os.path.join(ROOT, "reports", "daily", f"prediction_quality_{today}.md")
    json_out = args.json_out or os.path.join(ROOT, "logs", f"prediction_quality_{today}.json")
    for path, payload in ((md_out, render_md(result)), (json_out, json.dumps(result, ensure_ascii=False, indent=2))):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(payload + ("\n" if not payload.endswith("\n") else ""))

    if not args.quiet:
        cov, rank, cal = result["coverage"], result["rank"], result["calibration"]
        print(f"[PQ] 样本 n={cov['n']}（名次/校准 {rank.get('n', 0)}，逐模型 {result['ensemble'].get('n', 0)}）")
        print(f"     Top-8 {cov['top8']['rate']:.4f}（零假设 0.80，z={cov['top8']['z']:+.2f}）"
              f"  Top-5 {cov['top5']['rate']:.4f}  Top-3 {cov['top3']['rate']:.4f}")
        if rank.get("n"):
            print(f"     平均名次 {rank['mean_rank']:.3f}（5.500, z={rank['mean_rank_z']:+.2f}）"
                  f"  卡方 {rank['chi2']:.2f} p={rank['chi2_p']:.4f}")
        if cal.get("n_period"):
            pl, dec = cal["period_level"], cal["decomposition"]
            print(f"     校准 n_period={cal['n_period']}（门槛 {cal['min_periods_for_verdict']}）"
                  f"  verdict={cal['verdict']}")
            print(f"     Brier {pl['brier']['mean']:.6f}（Δ{pl['brier']['delta']:+.6f}, "
                  f"MDE {pl['brier']['mde']:.6f}, p={pl['brier']['p']:.4f}）  "
                  f"LogLoss {pl['logloss']['mean']:.4f}（Δ{pl['logloss']['delta']:+.5f}）")
            print(f"     分解: 锐化 {dec['sharpen_term']:+.6f} + 信息 {dec['info_term']:+.6f} "
                  f"= {dec['total_delta']:+.6f}"
                  f"   ECE {cal['ece']['mean']:.4f}  熵 {cal['norm_entropy']['mean']:.4f}")
        sq = result.get("sequential") or {}
        if sq.get("grid"):
            # ⛔ O-124：这里曾按硬编码下标取 grid 的第 2 格（0.110 次级臂），导致审计头行
            # 报出与预注册主臂（0.105）不同的数 —— 与 O-123 同源，只因藏在打印分支里，
            # O-123 的静态锁（只比对写死的 grid 下标字面量）没扫到这一处。
            g = sq["grid"][PRIMARY_ARM_INDEX]
            bf = (sq.get("bayes_factor_10") or {}).get("0.02")
            print(f"     序贯(SPRT): n={sq['n_period']} σ̂={sq['sigma']:.6f}  "
                  f"LLR(μ1={g['mu1']:.3f})={g['llr_final']:+.2f} → {g['verdict']}"
                  f"（触界@第 {g['stopped_at']} 期）"
                  + (f"  BF10={bf:.3f}（BF01≈{1/bf:.1f}）" if bf else ""))
            if sq.get("still_observing_positions"):
                print(f"     仍在观测的位置: {sq['still_observing_positions']}")
        print(f"     → {md_out}")
        print(f"     → {json_out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
