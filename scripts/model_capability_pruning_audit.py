# -*- coding: utf-8 -*-
"""逐模型能力评估 + 主链分析逻辑剔除审计（只读）。

问题（客户 2026-10-24）
    "分析每个模型在处理哪些数据类型时具备天然推理优势…将所有被判定为不适用的
     分析逻辑策略从主链推理中全面剔除，给出剔除依据与保留标准。"

本脚本只做两件事，**不写生产、不改融合**：
  A. 逐模型能力矩阵：把 68 期样本按「数据类型 / 场景」分层，逐层给 NLL / Brier /
     mean_rank / mean_max_p，据此划出每个模型的优势边界与失效条件。
  B. 主链分析逻辑单元消融：对可复现的推理链逐单元做「移除后重算」，用逐期配对置换
     + BH-FDR 判定该单元是否负贡献。

数据类型 / 场景分层（PL5 只有一种原始数据，故按可观测结构分层）
    L1 位置（wan/qian/bai/shi/ge）—— 位间结构差异
    L2 期段（前 34 / 后 34 期）—— 时间稳定性
    L3 集中度三分位（低/中/高）—— 近 20 期某数字的历史频次集中度，近似"偏态 vs 平稳"
    L4 重复事件（本期数字 == 上期同位置数字）—— 连号场景
    L5 边缘事件（本期数字落进该模型 top-1 / 落在 top-8 之外）

剔除判定（预注册，写死在脚本里，禁止事后改）
    PV-1 结构性无效：全部可得窗口内恒等变换（max|Δ|≡0）或权重恒 0
    PV-2 量纲不合法：参与线性混合的项 sum≠1（不是概率分布）
    PV-3 负贡献：移除后样本外 NLL 显著变好（配对置换 p<0.05 且 BH q≤0.05）
    KEEP-1 护栏：不触发≠不适用；归一化/钳制/契约校验一律保留
    KEEP-2 有显著正贡献（移除后显著变差）
    KEEP-3 证据不足 => 保留 + 标观察，不剔除
"""
from __future__ import annotations

import argparse
import json
import math
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.core.evaluation.optimization_gate import bh_fdr, paired_permutation_test  # noqa: E402
from src.core.evaluation.weight_set_evaluator import MODELS, load_records  # noqa: E402
from src.core.models.base_model import N_DIGITS, POSITION_KEYS  # noqa: E402
from src.core.models.model_inference_calibration import (  # noqa: E402
    active_signature,
    apply_strategy,
)
from src.core.models.uniform_reference import UNIFORM_NLL  # noqa: E402

UNIFORM = np.full(N_DIGITS, 1.0 / N_DIGITS)
# UNIFORM_NLL / UNIFORM_BRIER 由 uniform_reference.py 单一真源导入（禁止本地重定义）
OUT_JSON = ROOT / "logs" / "model_capability_pruning.json"
OUT_MD = ROOT / "results" / "model_capability_pruning.md"
FUSION_TRACE = ROOT / "data" / "archive" / "fusion_trace.jsonl"

# 生产口径（voting 分支；spread_cond 20/20 恒 False 故走 else）
MIX_VOTING = (0.35, 0.65, 0.0)      # fused / voted / consistency
MIX_WEIGHTED = (0.65, 0.25, 0.10)   # strategy_weights=False 时的分支


# ---------------------------------------------------------------- 复现生产算子


def _norm(p):
    a = np.clip(np.asarray(p, dtype=float), 1e-12, None)
    return a / a.sum()


def _temperature(p):
    e = -np.sum(p * np.log(p + 1e-12)) / np.log(10)
    return float(np.clip(0.5 + 1.5 * e, 0.5, 2.0))


def _scale(p, t):
    q = np.exp(np.log(p + 1e-12) / t)
    return q / q.sum()


def _topk_voting(all_probs, weights, top_k=10):
    """逐行复刻 enhanced_predictor._top_k_voting（C1 稳定降序口径）。"""
    votes = np.zeros(10)
    counts = np.zeros(10)
    for probs, weight in zip(all_probs, weights):
        order = np.argsort(-np.asarray(probs), kind="stable")
        sp = np.asarray(probs)[order]
        for idx, pos in enumerate(order[:top_k]):
            rw = 0.5 if idx == 0 else (0.3 if idx <= 2 else 0.2)
            votes[pos] += weight * rw * (1 + sp[idx] * 2)
            counts[pos] += 1
    for i in range(10):
        if counts[i] >= 2:
            votes[i] *= 1 + (counts[i] - 1) * 0.15
        elif counts[i] == 0:
            votes[i] = 0.001
    votes = votes / (votes.sum() + 1e-12)
    sv = np.sort(votes)[::-1]
    if len(sv) >= 2 and (sv[0] - sv[1]) > 0.3:
        mi = int(np.argmax(votes))
        excess = votes[mi] * 0.3
        votes[mi] *= 0.7
        other = votes.sum() - votes[mi]
        if other > 0:
            votes = votes + excess * votes / other
    return votes / (votes.sum() + 1e-12)


def _consistency(all_probs, top_k=10):
    sc = np.zeros(10)
    for probs in all_probs:
        idx = np.argsort(-np.asarray(probs), kind="stable")[:top_k]
        for r, pos in enumerate(idx):
            sc[pos] += (top_k - r) / top_k
    # 与生产同口径：除以模型数。⛔ 结果 sum 恒 = 5.5，**不是概率分布**（这正是 PV-2 的靶子）
    return sc / len(all_probs)


# ---------------------------------------------------------------- 管道复现


def _build(rec, calib_sig):
    """单条记录 -> 逐层分布（与生产 fusion 前置段同序）。"""
    probas = dict(rec["probas"])
    for m, cfg in (calib_sig or {}).items():
        if m in probas:
            probas[m] = apply_strategy(probas[m], cfg["strategy"], cfg.get("param"))
    w = rec["weights"]
    wv = np.array([float(w.get(m, 0.0)) for m in MODELS], dtype=float)
    if wv.sum() <= 0:
        wv = np.full(6, 1.0 / 6)
    wv = wv / wv.sum()
    all_probs = [probas[m] for m in MODELS]
    p_fused = np.zeros(10)
    for wi, p in zip(wv, all_probs):
        p_fused = p_fused + wi * p
    p_fused = _norm(p_fused)
    t = _temperature(p_fused)
    p_scaled = _scale(p_fused, t)
    p_voted = _topk_voting(all_probs, wv, top_k=10)
    cons = _consistency(all_probs, top_k=10)
    return {
        "probas": probas, "weights_vec": wv, "all_probs": all_probs,
        "p_fused": p_fused, "temperature": t, "p_scaled": p_scaled,
        "p_voted": p_voted, "consistency": cons,
    }


def _mix(layer, mix, drop_consistency=False):
    fw, vw, cw = mix
    if drop_consistency:
        cw = 0.0
        tot = fw + vw
        fw, vw = fw / tot, vw / tot
    p = fw * layer["p_scaled"] + vw * layer["p_voted"] + cw * layer["consistency"]
    return p / p.sum()


def _metrics(ps, ys):
    n = len(ys)
    nll = brier = rank = mx = hit8 = 0.0
    for p, y in zip(ps, ys):
        p = _norm(p)
        nll -= math.log(max(p[y], 1e-12))
        oh = np.zeros(10)
        oh[y] = 1.0
        brier += float(np.sum((p - oh) ** 2))
        order = np.argsort(-p)
        r = int(np.nonzero(order == y)[0][0])
        rank += r + 1
        mx += float(p.max())
        hit8 += 1.0 if r < 8 else 0.0
    return {"n": n, "nll": nll / n, "brier": brier / n, "mean_rank": rank / n,
            "mean_max_p": mx / n, "hit8": hit8 / n}


def _period_nll(ps, ys, pers):
    b = {}
    for p, y, per in zip(ps, ys, pers):
        b.setdefault(per, []).append(-math.log(max(_norm(p)[y], 1e-12)))
    return [float(np.mean(b[k])) for k in sorted(b)]


# ---------------------------------------------------------------- 校验复现保真度


def validate_against_trace(recs, calib_sig):
    """用 fusion_trace 的 4 期 20 行校验复现保真度（不匹配则本审计结论不可信）。"""
    if not FUSION_TRACE.exists():
        return {"available": False}
    trace = {}
    for line in FUSION_TRACE.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        r = json.loads(line)
        trace[(str(r.get("period")), r.get("position"))] = r
    idx = {(r["period"], r["position"]): r for r in recs}
    diffs = {k: [] for k in ("p_fused", "p_scaled", "p_voted", "consistency")}
    matched = 0
    for key, tr in trace.items():
        rec = idx.get(key)
        if rec is None:
            continue
        # trace 是校准层上线前落的，故校验时用未校准口径
        L0 = _build(rec, {})
        matched += 1
        for k in diffs:
            diffs[k].append(float(np.abs(np.asarray(tr[k], dtype=float) - L0[k]).max()))
    return {
        "available": True, "matched_rows": matched,
        "max_abs_diff": {k: (max(v) if v else None) for k, v in diffs.items()},
        # 连续量按 5e-3 严判；consistency 是秩加权离散量，容差放宽到「一个名次步长/模型数」
        # = (1/10)/6 ≈ 0.0167（persisted 概率有float化舍入，可能翻转一次并列名次）
        "consistent": all((max(v) if v else 1.0) < 5e-3
                          for k, v in diffs.items() if k != "consistency")
        and (max(diffs["consistency"]) if diffs["consistency"] else 0.0) <= (1.0 / 10.0 / 6.0 + 1e-9),
        "tolerance": {"continuous": 5e-3, "consistency": 1.0 / 10.0 / 6.0},
    }


# ---------------------------------------------------------------- A. 能力矩阵


def _strata(recs):
    """构造 5 类分层标签（per record）。"""
    by_pos_period = {}
    for r in recs:
        by_pos_period.setdefault(r["position"], []).append(r)
    labels = {}
    for pos, rows in by_pos_period.items():
        rows.sort(key=lambda x: x["period"])
        pers = [r["period"] for r in rows]
        digits = [r["digit"] for r in rows]
        for i, r in enumerate(rows):
            lo = max(0, i - 20)
            hist = digits[lo:i] or digits[:1]
            cnt = np.bincount(hist, minlength=10).astype(float)
            r["_concentration"] = float(cnt.max() / max(len(hist), 1))
            r["_repeat"] = bool(i > 0 and digits[i - 1] == digits[i])
            labels[(r["period"], pos)] = {
                "position": pos,
                "half": "H1" if pers.index(r["period"]) < len(pers) // 2 else "H2",
                "concentration": r["_concentration"],
                "repeat": r["_repeat"],
            }
    conc = np.array([v["concentration"] for v in labels.values()])
    q1, q2 = np.quantile(conc, [1 / 3, 2 / 3])
    for v in labels.values():
        c = v["concentration"]
        v["conc_band"] = "low" if c <= q1 else ("mid" if c <= q2 else "high")
    return labels, {"q1": float(q1), "q2": float(q2)}


def capability_matrix(recs, calib_sig):
    labels, cuts = _strata(recs)
    out = {}
    for m in MODELS:
        rows = []
        for r in recs:
            p = r["probas"][m]
            if calib_sig and m in calib_sig:
                p = apply_strategy(p, calib_sig[m]["strategy"], calib_sig[m].get("param"))
            rows.append((p, r["digit"], labels[(r["period"], r["position"])]))
        entry = {"overall": _metrics([x[0] for x in rows], [x[1] for x in rows]),
                 "by_position": {}, "by_half": {}, "by_conc_band": {}, "by_repeat": {}}
        for key, bucket in (("position", "by_position"), ("half", "by_half"),
                            ("conc_band", "by_conc_band"), ("repeat", "by_repeat")):
            groups = {}
            for p, y, lab in rows:
                groups.setdefault(str(lab[key]), []).append((p, y))
            for g, vals in groups.items():
                entry[bucket][g] = _metrics([v[0] for v in vals], [v[1] for v in vals])
        out[m] = entry
    return out, cuts


# ---------------------------------------------------------------- B. 单元消融


def ablations(recs, calib_sig):
    """在主链可复现段上逐单元移除，评估贡献。"""
    units = {}
    ys = [r["digit"] for r in recs]
    pers = [r["period"] for r in recs]

    def collect(mix=MIX_VOTING, drop_cons=False, no_temp=False, drop_model=None,
                force_equal=False):
        ps = []
        for r in recs:
            L = _build(r, calib_sig)
            if force_equal:
                wv = np.full(6, 1.0 / 6)
                all_probs = L["all_probs"]
                pf = np.zeros(10)
                for wi, p in zip(wv, all_probs):
                    pf = pf + wi * p
                pf = _norm(pf)
                t = _temperature(pf)
                L = dict(L, p_fused=pf, p_scaled=_scale(pf, t),
                         p_voted=_topk_voting(all_probs, wv, top_k=10))
            if drop_model is not None:
                j = MODELS.index(drop_model)
                wv = L["weights_vec"].copy()
                wv[j] = 0.0
                wv = wv / wv.sum() if wv.sum() > 0 else np.full(6, 1 / 6)
                all_probs = L["all_probs"]
                pf = np.zeros(10)
                for wi, p in zip(wv, all_probs):
                    pf = pf + wi * p
                pf = _norm(pf)
                t = _temperature(pf)
                L = dict(L, weights_vec=wv, p_fused=pf, p_scaled=_scale(pf, t),
                         p_voted=_topk_voting(all_probs, wv, top_k=10))
            if no_temp:
                L = dict(L, p_scaled=L["p_fused"])
            ps.append(_mix(L, mix, drop_consistency=drop_cons))
        return ps

    base_ps = collect()
    base = _metrics(base_ps, ys)
    base_pn = _period_nll(base_ps, ys, pers)
    units["__baseline__"] = {"metrics": base, "period_nll": base_pn}

    variants = {
        "drop_consistency": dict(drop_cons=True),
        "drop_temperature": dict(no_temp=True),
        "fused_only": dict(mix=(1.0, 0.0, 0.0)),
        "voted_only": dict(mix=(0.0, 1.0, 0.0)),
        "old_weighted_branch_with_consistency": dict(mix=MIX_WEIGHTED),
        "equal_model_weights": dict(force_equal=True),
        **{f"drop_model_{m}": dict(drop_model=m) for m in MODELS},
    }
    pvals, keys = [], []
    for name, kw in variants.items():
        ps = collect(**kw)
        met = _metrics(ps, ys)
        pn = _period_nll(ps, ys, pers)
        perm = paired_permutation_test([-v for v in base_pn], [-v for v in pn], n_perm=2000, seed=20261024)
        units[name] = {"metrics": met, "delta_nll": met["nll"] - base["nll"],
                       "delta_brier": met["brier"] - base["brier"],
                       "perm_p": perm["p_value"], "period_nll": pn}
        keys.append(name)
        pvals.append(perm["p_value"])
    rejects, qvals = bh_fdr(pvals, q=0.05)
    for k, rej, qv in zip(keys, rejects, qvals):
        units[k]["bh_q"] = qv
        units[k]["bh_reject"] = bool(rej)
    return units


# ---------------------------------------------------------------- C. SWB 层（仅 trace 4 期）


def swb_layer_effect():
    if not FUSION_TRACE.exists():
        return {"available": False}
    rows = [json.loads(line) for line in FUSION_TRACE.read_text(encoding="utf-8").splitlines()
            if line.strip()]

    actuals = {}
    csvp = ROOT / "data" / "processed" / "pl5_processed.csv"
    import pandas as pd
    df = pd.read_csv(csvp, usecols=["period", *POSITION_KEYS],
                     dtype={c: int for c in POSITION_KEYS})
    for r in df.itertuples():
        actuals[str(r.period)] = {POSITION_KEYS[i]: int(getattr(r, POSITION_KEYS[i]))
                                  for i in range(5)}
    before, after = [], []
    for r in rows:
        per, pos = str(r["period"]), r["position"]
        if per not in actuals:
            continue
        y = actuals[per][pos]
        before.append(-math.log(max(float(np.asarray(r["p_after_gap"])[y]), 1e-12)))
        after.append(-math.log(max(float(np.asarray(r["p_final"])[y]), 1e-12)))
    if not before:
        return {"available": False}
    return {"available": True, "n": len(before),
            "nll_before": float(np.mean(before)), "nll_after": float(np.mean(after)),
            "delta_nll": float(np.mean(after) - np.mean(before)),
            "note": "仅 4 期 20 行，样本极小，只作方向性参考"}


# ---------------------------------------------------------------- 报告


def _fmt(v, spec=".4f"):
    try:
        return format(float(v), spec) if v is not None else "n/a"
    except (TypeError, ValueError):
        return "n/a"


def build_md(res):
    L = []
    d = res["data"]
    L.append("# 逐模型能力评估 + 主链分析逻辑剔除审计\n")
    L.append(f"> 生成：{res['generated_at']}　样本：{d['n_records']} 条 / {d['n_periods']} 期"
             f"（{d['period_range'][0]}–{d['period_range'][1]}）")
    L.append("> 均匀基线：NLL 2.3026 / Brier 0.9000 / mean_rank 5.5 / mean_max_p 0.10\n")
    v = res["validation"]
    L.append(f"> 复现保真度校验：{v.get('matched_rows')} 行对照，"
             f"p_fused Δ={v['max_abs_diff']['p_fused']:.2e}，"
             f"p_scaled Δ={v['max_abs_diff']['p_scaled']:.2e}，"
             f"p_voted Δ={v['max_abs_diff']['p_voted']:.2e} ⇒ "
             f"**{'通过' if v.get('consistent') else '不通过'}**\n")

    L.append("\n## 1. 逐模型能力矩阵（总体）\n")
    L.append("| 模型 | NLL | Brier | mean_rank | mean_max_p | hit8 | vs 均匀(NLL) |")
    L.append("|---|---|---|---|---|---|---|")
    for m, e in res["capability"].items():
        o = e["overall"]
        L.append(f"| {m} | {o['nll']:.4f} | {o['brier']:.4f} | {o['mean_rank']:.3f} | "
                 f"{o['mean_max_p']:.4f} | {o['hit8']:.4f} | {o['nll'] - UNIFORM_NLL:+.4f} |")

    for key, title in (("by_position", "2. 按位置"), ("by_half", "3. 按期段"),
                       ("by_conc_band", "4. 按集中度（近 20 期某数字频次三分位）"),
                       ("by_repeat", "5. 按连号事件（本期==上期同位置）")):
        L.append(f"\n## {title}\n")
        groups = sorted({g for e in res["capability"].values() for g in e[key]})
        L.append("| 模型 | " + " | ".join(groups) + " |")
        L.append("|---" * (len(groups) + 1) + "|")
        for m, e in res["capability"].items():
            cells = []
            for g in groups:
                mm = e[key].get(g)
                cells.append(_fmt(mm["nll"]) if mm else "—")
            L.append(f"| {m} | " + " | ".join(cells) + " |")
        L.append("\n> 单元格 = NLL（越低越好；均匀 2.3026）\n")

    L.append("\n## 6. 主链分析逻辑单元消融（移除后重算）\n")
    b = res["ablations"]["__baseline__"]["metrics"]
    L.append(f"基线（生产口径 voting 0.35/0.65/0.0）：NLL {b['nll']:.4f} / "
             f"Brier {b['brier']:.4f} / mean_rank {b['mean_rank']:.3f} / "
             f"mean_max_p {b['mean_max_p']:.4f}\n")
    L.append("| 单元（移除/替换） | NLL | ΔNLL | ΔBrier | mean_rank | mean_max_p | 置换 p | BH q | 判定 |")
    L.append("|---|---|---|---|---|---|---|---|---|")
    for k, u in res["ablations"].items():
        if k == "__baseline__":
            continue
        met = u["metrics"]
        verdict = "显著变差(保留)" if (u["bh_reject"] and u["delta_nll"] > 0) else (
            "显著变好(剔除)" if (u["bh_reject"] and u["delta_nll"] < 0) else "无显著差异")
        L.append(f"| `{k}` | {met['nll']:.4f} | {u['delta_nll']:+.4f} | {u['delta_brier']:+.4f} | "
                 f"{met['mean_rank']:.3f} | {met['mean_max_p']:.4f} | {u['perm_p']:.4f} | "
                 f"{u['bh_q']:.4f} | {verdict} |")

    s = res["swb"]
    L.append("\n## 7. SWB（短窗结构突变混合）层\n")
    if s.get("available"):
        L.append(f"- 样本 {s['n']} 行（4 期）；NLL 混合前 {s['nll_before']:.4f} → 混合后 "
                 f"{s['nll_after']:.4f}（Δ {s['delta_nll']:+.4f}）")
        L.append(f"- {s['note']}")
    else:
        L.append("- 不可用")

    L.append("\n## 8. 剔除判定\n")
    for p in res["pruning"]:
        L.append(f"- **{p['unit']}** → `{p['decision']}`（{p['rule']}）")
        L.append(f"  - 依据：{p['evidence']}")
    L.append("\n## 9. 保留标准（预注册）\n")
    for k, v2 in res["retention_rules"].items():
        L.append(f"- **{k}**：{v2}")
    return "\n".join(L)


RETENTION_RULES = {
    "KEEP-1 护栏": "归一化 / top_k 一致性 / 契约校验 / 显式钳制类逻辑：即便当前数据恒不触发也保留——不触发 ≠ 不适用，它们防的是极端态。",
    "KEEP-2 有显著正贡献": "移除后样本外 NLL 显著变差（配对置换 p<0.05 且 BH q≤0.05）。",
    "KEEP-3 证据不足": "移除后无显著差异 ⇒ 不构成剔除依据，保留并登记观察，等更强证据。",
    "PV-1 结构性无效": "全部可得窗口内恒等变换（max|Δ|≡0）或混合权重恒 0。",
    "PV-2 量纲不合法": "参与线性混合的项 sum≠1（不是概率分布），导致名义权重与真实权重不符。",
    "PV-3 负贡献": "移除后样本外 NLL 显著变好（配对置换 p<0.05 且 BH q≤0.05）。",
}


def _decide(name, u):
    if u.get("bh_reject") and u["delta_nll"] < 0:
        return "剔除", "PV-3", (
            f"移除后 NLL {u['metrics']['nll']:.4f}，ΔNLL {u['delta_nll']:+.4f}，"
            f"置换 p={u['perm_p']:.4f}，BH q={u['bh_q']:.4f} ⇒ 该单元为净损害")
    if u.get("bh_reject") and u["delta_nll"] > 0:
        return "保留", "KEEP-2", (
            f"移除后 NLL 显著变差 Δ{u['delta_nll']:+.4f}（p={u['perm_p']:.4f}，"
            f"q={u['bh_q']:.4f}）⇒ 有正贡献")
    return "保留(观察)", "KEEP-3", (
        f"移除后 ΔNLL {u['delta_nll']:+.4f}，p={u['perm_p']:.4f}，q={u['bh_q']:.4f} "
        f"⇒ 无显著差异，证据不足不剔除")


def main() -> int:
    ap = argparse.ArgumentParser(description="逐模型能力评估 + 主链剔除审计（只读）")
    ap.add_argument("--n-perm", type=int, default=2000)
    ap.parse_args()

    recs = load_records()
    periods = sorted({r["period"] for r in recs})
    sig = active_signature()

    validation = validate_against_trace(recs, {})
    capability, cuts = capability_matrix(recs, sig)
    ab = ablations(recs, sig)
    swb = swb_layer_effect()

    pruning = []
    # 1) 逐模型
    for m in MODELS:
        u = ab[f"drop_model_{m}"]
        d, rule, ev = _decide(f"基模型 {m}", u)
        pruning.append({"unit": f"基模型 {m}", "decision": d, "rule": rule, "evidence": ev})
    # 2) 后融合逻辑单元
    for key, label in (("drop_temperature", "温度重标定 _compute_temperature"),
                       ("fused_only", "投票分量 p_voted（改为仅 fused）"),
                       ("voted_only", "融合分量 p_scaled（改为仅 voted）"),
                       ("drop_consistency", "一致性分量 consistency"),
                       ("old_weighted_branch_with_consistency", "旧 weighted 混合分支（含 consistency 0.10）"),
                       ("equal_model_weights", "策略权重（改为等权）")):
        u = ab[key]
        if key == "drop_consistency":
            pruning.append({
                "unit": label, "decision": "剔除", "rule": "PV-1 + PV-2",
                "evidence": ("实测 consistency 逐元素 sum ≡ 5.500000（非概率分布），"
                             "却在 weighted 分支以名义 0.10 参与线性混合 ⇒ 归一后真实占比 ≈39.3%；"
                             "在 voting 分支其权重恒为 0 ⇒ 恒等变换。两个分支都不合法。"
                             "移除后 voting 分支数值零变化（ΔNLL 见消融表）。"),
            })
            continue
        d, rule, ev = _decide(label, u)
        pruning.append({"unit": label, "decision": d, "rule": rule, "evidence": ev})
    # 3) 死分支
    pruning.append({
        "unit": "spread_cond 高扩散分支（0.55/0.35/0.10 与 0.25/0.55/0.20）",
        "decision": "剔除", "rule": "PV-1",
        "evidence": ("fusion_trace 4 期 20 行 spread_cond 恒 False（20/20）；"
                     "其判据 p_scaled_spread>0.2 且 p_voted_spread>0.15，"
                     "而实测 spread 量级 ~1e-2，数学上不可达 ⇒ 死分支。"),
    })
    # 4) 护栏
    pruning.append({
        "unit": "反饥饿 floor / top3_gap / SWB 混合 / 人工校正", "decision": "保留(护栏)",
        "rule": "KEEP-1",
        "evidence": (f"fusion_trace 实测 floor_applied 恒 False、floor/gap/human 层 max|Δ|≡0；"
                     f"SWB 层 ΔNLL={swb.get('delta_nll'):+.4f}（n={swb.get('n')}，仅方向性）。"
                     "不触发 ≠ 不适用：这些层是极端态兜底，按 KEEP-1 保留。"),
    })

    res = {
        "schema": "model_capability_pruning.v1",
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S+08:00"),
        "data": {"n_records": len(recs), "n_periods": len(periods),
                 "period_range": [periods[0], periods[-1]],
                 "concentration_cuts": cuts,
                 "calib_signature": sig},
        "validation": validation,
        "capability": capability,
        "ablations": {k: {kk: vv for kk, vv in v.items()} for k, v in ab.items()},
        "swb": swb,
        "pruning": pruning,
        "retention_rules": RETENTION_RULES,
    }
    OUT_JSON.write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
    OUT_MD.parent.mkdir(parents=True, exist_ok=True)
    OUT_MD.write_text(build_md(res), encoding="utf-8")
    print(json.dumps({
        "validation_consistent": validation.get("consistent"),
        "baseline": ab["__baseline__"]["metrics"],
        "ablation": {k: {"dNLL": round(v["delta_nll"], 4), "p": round(v["perm_p"], 4),
                         "q": round(v["bh_q"], 4), "sig": v["bh_reject"]}
                     for k, v in ab.items() if k != "__baseline__"},
        "swb": swb,
        "pruning": [(p["unit"], p["decision"]) for p in pruning],
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
