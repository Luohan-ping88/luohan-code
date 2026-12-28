#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""PL5 观测中心审计：日循环预测 vs 实际开奖的可复现读数。

只读：不修改仓库、不写 logs/models/results；所有输出写到 --out 指定目录。
仅依赖 Python 标准库，避免审计环境缺 numpy/pandas 时无法复现。

用法（默认指向 2026-12-27 云端日循环运行副本）：
    python3 audit_predictions.py \
        --repo /home/trae/pl5-run-20261227/repo \
        --out  ../data

输出：
    metrics_summary.json        汇总读数（覆盖/NLL/校准/rank/偏置/漂移/陈旧度）
    per_period_metrics.csv      每期每位置明细
    calibration_bins.csv        top-1 置信度分箱
    rolling_windows.csv         滚动窗口 NLL / Top-8 命中
    position_bias.csv           每位实际频率、预测 argmax 频率、卡方
    archive_gap.json            归档断号与对账覆盖
    artifact_consistency.json   2026348 三处产物一致性
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import os
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

POSITIONS = ["wan", "qian", "bai", "shi", "ge"]
BASELINES = {"top8": 0.80, "top5": 0.50, "top3": 0.30, "top1": 0.10}
UNIFORM_LOGLOSS = math.log(10.0)


# ---------------------------------------------------------------- 基础工具
def read_json(path: Path, default=None):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def read_jsonl(path: Path):
    out = []
    if not path.exists():
        return out
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            out.append(json.loads(line))
        except Exception:
            continue
    return out


def read_processed(path: Path) -> dict[str, dict[str, int]]:
    rows: dict[str, dict[str, int]] = {}
    with path.open("r", encoding="utf-8", newline="") as fh:
        for r in csv.DictReader(fh):
            try:
                rows[str(r["period"])] = {p: int(r[p]) for p in POSITIONS}
            except (KeyError, TypeError, ValueError):
                continue
    return rows


def norm_sf(z: float) -> float:
    """标准正态右尾 P(Z>=z)。"""
    return 0.5 * math.erfc(z / math.sqrt(2.0))


def binom_lower_p(k: int, n: int, p0: float) -> float:
    """二项分布下尾 P(X<=k)，正态近似 + 连续性修正（审计量级足够）。"""
    if n <= 0:
        return 1.0
    mean = n * p0
    sd = math.sqrt(n * p0 * (1 - p0))
    if sd <= 0:
        return 1.0
    z = (k + 0.5 - mean) / sd
    return 0.5 * math.erfc(-z / math.sqrt(2.0))


def binom_upper_p(k: int, n: int, p0: float) -> float:
    lower = binom_lower_p(k - 1, n, p0)
    return max(0.0, min(1.0, 1.0 - lower))


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    if n <= 0:
        return (float("nan"), float("nan"))
    ph = k / n
    den = 1 + z * z / n
    centre = (ph + z * z / (2 * n)) / den
    half = z * math.sqrt(ph * (1 - ph) / n + z * z / (4 * n * n)) / den
    return (max(0.0, centre - half), min(1.0, centre + half))


def gammaincc(a: float, x: float) -> float:
    """正则化上不完全 Gamma Q(a,x)（Numerical Recipes 连分式），用于卡方 p 值。"""
    if x < 0 or a <= 0:
        return float("nan")
    if x == 0:
        return 1.0
    gln = math.lgamma(a)
    if x < a + 1.0:
        # 级数展开 P(a,x)
        ap = a
        s = 1.0 / a
        delta = s
        for _ in range(10000):
            ap += 1.0
            delta *= x / ap
            s += delta
            if abs(delta) < abs(s) * 1e-12:
                break
        p = s * math.exp(-x + a * math.log(x) - gln)
        return max(0.0, min(1.0, 1.0 - p))
    # 连分式 Q(a,x)
    tiny = 1e-300
    b = x + 1.0 - a
    c = 1.0 / tiny
    d = 1.0 / b
    h = d
    for i in range(1, 10000):
        an = -i * (i - a)
        b += 2.0
        d = an * d + b
        if abs(d) < tiny:
            d = tiny
        c = b + an / c
        if abs(c) < tiny:
            c = tiny
        d = 1.0 / d
        delta = d * c
        h *= delta
        if abs(delta - 1.0) < 1e-12:
            break
    return max(0.0, min(1.0, math.exp(-x + a * math.log(x) - gln) * h))


def chi2_sf_df9(chi2: float) -> float:
    return gammaincc(9.0 / 2.0, chi2 / 2.0)


def entropy(probs: list[float]) -> float:
    return -sum(p * math.log(p) for p in probs if p > 0)


def ols_slope(xs: list[float], ys: list[float]) -> float:
    n = len(xs)
    if n < 2:
        return float("nan")
    mx = sum(xs) / n
    my = sum(ys) / n
    den = sum((x - mx) ** 2 for x in xs)
    if den == 0:
        return float("nan")
    return sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / den


# ---------------------------------------------------------------- 主流程
def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", default="/home/trae/pl5-run-20261227/repo")
    ap.add_argument("--out", default="../data")
    args = ap.parse_args()

    repo = Path(args.repo).resolve()
    out = Path(args.out).resolve()
    out.mkdir(parents=True, exist_ok=True)

    archive = read_json(repo / "data/archive/prediction_archive.json", {}) or {}
    processed = read_processed(repo / "data/processed/pl5_processed.csv")
    pred_history = read_json(repo / "models/prediction_history.json", []) or []
    eval_fb = read_json(repo / "models/evaluation_feedback.json", {}) or {}
    calib_state = read_json(repo / "logs/calibration_drift_state.json", {}) or {}
    entropy_state = read_json(repo / "logs/entropy_drift_state.json", {}) or {}
    health = read_json(repo / "models/system_health.json", {}) or {}
    final_pred = read_json(repo / "logs/final_prediction.json", {}) or {}
    ledger = read_jsonl(sorted((repo / "logs/model_probs_ledger").glob("*.jsonl"))[-1]) if list((repo / "logs/model_probs_ledger").glob("*.jsonl")) else []
    inference_log = read_jsonl(repo / "logs/review_kb/inference_log.jsonl")

    reconciled = sorted([k for k, v in archive.items() if v.get("reconciled")], key=int)
    latest_draw = max((int(p) for p in processed), default=None)

    # ---- 归档断号
    all_periods = sorted(int(k) for k in archive)
    gaps = []
    for a, b in zip(all_periods, all_periods[1:]):
        if b != a + 1:
            gaps.append({"from": a, "to": b, "missing_count": b - a - 1,
                         "missing": [p for p in range(a + 1, b)]})
    archive_gap = {
        "archive_entries": len(all_periods),
        "archive_min": all_periods[0] if all_periods else None,
        "archive_max": all_periods[-1] if all_periods else None,
        "reconciled_entries": len(reconciled),
        "reconciled_max": int(reconciled[-1]) if reconciled else None,
        "latest_draw_period": latest_draw,
        "periods_between_reconciled_max_and_latest_draw": (
            latest_draw - int(reconciled[-1]) if reconciled and latest_draw else None
        ),
        "gaps": gaps,
        "missing_total": sum(g["missing_count"] for g in gaps),
    }

    # ---- 逐期逐位明细
    detail_rows = []
    for period in reconciled:
        rec = archive[period]
        preds = rec.get("predictions") or {}
        actual = rec.get("actual") or {}
        hits = rec.get("hits") or {}
        predicted_at = rec.get("predicted_at")
        for pos in POSITIONS:
            pr = preds.get(pos) or {}
            top_k = [int(x) for x in (pr.get("top_k") or [])]
            fused = pr.get("fused_probs")
            full = isinstance(fused, list) and len(fused) == 10 and abs(sum(fused) - 1.0) < 1e-3
            a = actual.get(pos)
            if a is None and period in processed:
                a = processed[period][pos]
            h = hits.get(pos) or {}
            top8 = int(h.get("top8", 0) or 0)
            top5 = int(h.get("top5", 0) or 0)
            top3 = int(h.get("top3", 0) or 0)
            rank = None
            p_actual = None
            nll = None
            top1_prob = None
            top1_hit = None
            ent = None
            order = []
            if full:
                order = sorted(range(10), key=lambda i: -fused[i])
                rank = order.index(int(a)) + 1 if a is not None else None
                p_actual = float(fused[int(a)]) if a is not None else None
                nll = -math.log(max(p_actual, 1e-12)) if p_actual is not None else None
                top1_prob = float(fused[order[0]])
                top1_hit = int(order[0] == int(a)) if a is not None else None
                ent = entropy(fused)
            detail_rows.append({
                "period": period,
                "position": pos,
                "actual": a,
                "predicted_at": predicted_at,
                "top_k": "|".join(str(x) for x in top_k),
                "top1": top_k[0] if top_k else None,
                "hit_top8_archive": top8,
                "hit_top5_archive": top5,
                "hit_top3_archive": top3,
                "hit_top8_recomputed": int(int(a) in top_k) if a is not None else None,
                "full_dist": int(full),
                "rank": rank,
                "p_actual": round(p_actual, 8) if p_actual is not None else None,
                "nll": round(nll, 8) if nll is not None else None,
                "top1_prob": round(top1_prob, 8) if top1_prob is not None else None,
                "top1_hit": top1_hit,
                "entropy_nats": round(ent, 8) if ent is not None else None,
                "fused_sum": round(sum(fused), 6) if full else None,
            })

    with (out / "per_period_metrics.csv").open("w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(detail_rows[0].keys()) if detail_rows else [])
        w.writeheader()
        w.writerows(detail_rows)

    # ---- 覆盖（全部已对账期，hits 来自归档）
    def coverage(hit_key: str):
        k = sum(int(r[hit_key] or 0) for r in detail_rows)
        n = len(detail_rows)
        lo, hi = wilson(k, n)
        base = BASELINES[hit_key.replace("hit_", "").replace("_archive", "")]
        return {
            "hits": k, "n": n, "rate": round(k / n, 6) if n else None,
            "baseline": base, "delta_vs_baseline": round(k / n - base, 6) if n else None,
            "wilson95": [round(lo, 6), round(hi, 6)] if n else None,
            "p_lower_tail_vs_baseline": round(binom_lower_p(k, n, base), 6) if n else None,
            "p_upper_tail_vs_baseline": round(binom_upper_p(k, n, base), 6) if n else None,
        }

    coverage_all = {k: coverage("hit_" + k + "_archive") for k in ("top8", "top5", "top3")}

    # 逐位置
    per_pos = {}
    for pos in POSITIONS:
        rows = [r for r in detail_rows if r["position"] == pos]
        k8 = sum(int(r["hit_top8_archive"] or 0) for r in rows)
        n = len(rows)
        lo, hi = wilson(k8, n)
        per_pos[pos] = {
            "top8_hits": k8, "n": n, "top8_rate": round(k8 / n, 6),
            "wilson95": [round(lo, 6), round(hi, 6)],
            "delta_vs_0.8": round(k8 / n - 0.8, 6),
            "p_lower_tail_vs_0.8": round(binom_lower_p(k8, n, 0.8), 6),
            "top5_rate": round(sum(int(r["hit_top5_archive"] or 0) for r in rows) / n, 6),
            "top3_rate": round(sum(int(r["hit_top3_archive"] or 0) for r in rows) / n, 6),
        }

    # 最近 60 期（与 calibration/health 口径对齐）
    last60 = [r for r in detail_rows if int(r["period"]) > int(reconciled[-1]) - 60] if reconciled else []
    last60_periods = sorted({r["period"] for r in last60}, key=int)
    last60_k = sum(int(r["hit_top8_archive"] or 0) for r in detail_rows if r["period"] in last60_periods)
    last60_n = len([r for r in detail_rows if r["period"] in last60_periods])
    coverage_last60 = {
        "periods": [last60_periods[0], last60_periods[-1]] if last60_periods else None,
        "n_periods": len(last60_periods), "n_obs": last60_n, "top8_hits": last60_k,
        "top8_rate": round(last60_k / last60_n, 6) if last60_n else None,
    }

    # ---- 完整 10 维子集：NLL / rank / top-k / Brier / ECE
    full_rows = [r for r in detail_rows if r["full_dist"] == 1 and r["actual"] is not None]
    nlls = [r["nll"] for r in full_rows]
    mean_nll = sum(nlls) / len(nlls) if nlls else None
    sd = math.sqrt(sum((x - mean_nll) ** 2 for x in nlls) / (len(nlls) - 1)) if len(nlls) > 1 else None
    se = sd / math.sqrt(len(nlls)) if sd is not None and nlls else None
    t = (mean_nll - UNIFORM_LOGLOSS) / se if se else None
    p_two = 2 * norm_sf(abs(t)) if t is not None else None

    ranks = [r["rank"] for r in full_rows if r["rank"]]
    rank_hist = {str(i): int((Counter(ranks).get(i, 0))) for i in range(1, 11)}
    top1 = [r["top1_hit"] for r in full_rows if r["top1_hit"] is not None]
    per_pos_nll = {}
    for pos in POSITIONS:
        vals = [r["nll"] for r in full_rows if r["position"] == pos]
        per_pos_nll[pos] = {
            "n_obs": len(vals),
            "mean_nll": round(sum(vals) / len(vals), 6) if vals else None,
            "delta_vs_uniform": round(sum(vals) / len(vals) - UNIFORM_LOGLOSS, 6) if vals else None,
            "top1_accuracy": round(
                sum(r["top1_hit"] for r in full_rows if r["position"] == pos) / len(vals), 6
            ) if vals else None,
        }
    brier = []
    for period in sorted({r["period"] for r in full_rows}, key=int):
        rec = archive[period]
        for pos in POSITIONS:
            pr = (rec.get("predictions") or {}).get(pos, {}).get("fused_probs")
            if not (isinstance(pr, list) and len(pr) == 10):
                continue
            a = processed.get(period, {}).get(pos)
            if a is None:
                continue
            brier.append(sum((pr[i] - (1.0 if i == a else 0.0)) ** 2 for i in range(10)))

    # top-k 覆盖曲线
    k_curve = {}
    for kk in range(1, 11):
        hit = 0
        for r in full_rows:
            rec = archive[r["period"]]
            pr = (rec.get("predictions") or {}).get(r["position"], {}).get("fused_probs")
            order = sorted(range(10), key=lambda i: -pr[i])
            if int(r["actual"]) in order[:kk]:
                hit += 1
        k_curve[str(kk)] = round(hit / len(full_rows), 6)

    # ECE（top-1 置信度分箱）
    bins = [(0.09, 0.10), (0.10, 0.11), (0.11, 0.12), (0.12, 0.14), (0.14, 0.20), (0.20, 1.00)]
    bin_rows = []
    ece = 0.0
    mce = 0.0
    mce_min20 = 0.0
    conf_all = [r["top1_prob"] for r in full_rows]
    hit_all = [r["top1_hit"] for r in full_rows]
    for lo, hi in bins:
        idx = [i for i, c in enumerate(conf_all) if lo <= c < hi]
        if not idx:
            bin_rows.append({"bin_lo": lo, "bin_hi": hi, "n": 0, "mean_conf": None, "accuracy": None, "gap": None})
            continue
        mc = sum(conf_all[i] for i in idx) / len(idx)
        acc = sum(hit_all[i] for i in idx) / len(idx)
        gap = acc - mc
        ece += len(idx) / len(conf_all) * abs(gap)
        mce = max(mce, abs(gap))
        if len(idx) >= 20:
            mce_min20 = max(mce_min20, abs(gap))
        bin_rows.append({"bin_lo": lo, "bin_hi": hi, "n": len(idx),
                         "mean_conf": round(mc, 6), "accuracy": round(acc, 6), "gap": round(gap, 6)})
    with (out / "calibration_bins.csv").open("w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=["bin_lo", "bin_hi", "n", "mean_conf", "accuracy", "gap"])
        w.writeheader()
        w.writerows(bin_rows)

    # ---- prediction_history 最近 60 条（校准层实际输入）
    hist60 = pred_history[-60:]
    # 去重前后两种口径
    def hist_stats(records, dedupe: bool):
        if dedupe:
            tmp = {}
            for r in records:
                tmp[str(r.get("period"))] = r
            records = [tmp[k] for k in sorted(tmp, key=int)]
        cov = 0
        n = 0
        nlls2 = []
        briers2 = []
        top1s = []
        confs2 = []
        for r in records:
            period = str(r.get("period"))
            actual = processed.get(period)
            if actual is None:
                continue
            for pos in POSITIONS:
                pr = (r.get("predictions") or {}).get(pos, {}).get("fused_probs")
                if not (isinstance(pr, list) and len(pr) == 10):
                    continue
                a = actual[pos]
                order = sorted(range(10), key=lambda i: -pr[i])
                cov += int(a in order[:8])
                n += 1
                nlls2.append(-math.log(max(pr[a], 1e-12)))
                briers2.append(sum((pr[i] - (1.0 if i == a else 0.0)) ** 2 for i in range(10)))
                top1s.append(int(order[0] == a))
                confs2.append(pr[order[0]])
        return {
            "records": len(records), "n_obs": n,
            "top8_rate": round(cov / n, 6) if n else None,
            "nll": round(sum(nlls2) / len(nlls2), 6) if nlls2 else None,
            "brier": round(sum(briers2) / len(briers2), 6) if briers2 else None,
            "top1_accuracy": round(sum(top1s) / len(top1s), 6) if top1s else None,
        }

    hist_stats_raw = hist_stats(hist60, False)
    hist_stats_dedup = hist_stats(hist60, True)
    hist_periods = sorted({str(r.get("period")) for r in hist60}, key=int)

    # ---- 时间漂移
    periods_full = sorted({r["period"] for r in full_rows}, key=int)
    half = len(periods_full) // 2
    def nll_of(periods):
        vals = [r["nll"] for r in full_rows if r["period"] in periods]
        return round(sum(vals) / len(vals), 6) if vals else None
    drift_split = {
        "first_half": {"periods": [periods_full[0], periods_full[half - 1]] if half else None,
                       "n_periods": half, "nll": nll_of(set(periods_full[:half]))},
        "second_half": {"periods": [periods_full[half], periods_full[-1]] if half else None,
                        "n_periods": len(periods_full) - half, "nll": nll_of(set(periods_full[half:]))},
    }

    # 滚动窗口（完整子集，w=30；全量 top8，w=50）
    roll_rows = []
    for w in (20, 30):
        if len(periods_full) < w:
            continue
        for i in range(len(periods_full) - w + 1):
            chunk = periods_full[i:i + w]
            vals = [r["nll"] for r in full_rows if r["period"] in chunk]
            hits = [r["hit_top8_archive"] for r in detail_rows if r["period"] in chunk]
            roll_rows.append({
                "series": "full_dist", "window": w, "start": chunk[0], "end": chunk[-1],
                "n_periods": w, "nll": round(sum(vals) / len(vals), 6),
                "top8_rate": round(sum(hits) / len(hits), 6),
            })
    all_periods_rec = sorted({r["period"] for r in detail_rows}, key=int)
    w = 50
    for i in range(max(0, len(all_periods_rec) - w + 1)):
        chunk = all_periods_rec[i:i + w]
        hits = [r["hit_top8_archive"] for r in detail_rows if r["period"] in chunk]
        roll_rows.append({
            "series": "top8_hits", "window": w, "start": chunk[0], "end": chunk[-1],
            "n_periods": len(chunk), "nll": None,
            "top8_rate": round(sum(hits) / len(hits), 6),
        })
    with (out / "rolling_windows.csv").open("w", encoding="utf-8", newline="") as fh:
        wtr = csv.DictWriter(fh, fieldnames=["series", "window", "start", "end", "n_periods", "nll", "top8_rate"])
        wtr.writeheader()
        wtr.writerows(roll_rows)

    # 漂移斜率（每个滚动窗口末期的 NLL 对时间）
    roll30 = [r for r in roll_rows if r["series"] == "full_dist" and r["window"] == 30]
    drift_slope = ols_slope([float(r["end"]) for r in roll30], [r["nll"] for r in roll30]) if roll30 else None
    roll50 = [r for r in roll_rows if r["series"] == "top8_hits" and r["window"] == 50]
    drift_slope_top8 = ols_slope([float(r["end"]) for r in roll50], [r["top8_rate"] for r in roll50]) if roll50 else None

    # ---- 偏置
    bias_rows = []
    for pos in POSITIONS:
        actual_counts = Counter(processed[p][pos] for p in reconciled if p in processed)
        n = sum(actual_counts.values())
        chi2 = sum((actual_counts.get(d, 0) - n / 10.0) ** 2 / (n / 10.0) for d in range(10)) if n else 0.0
        pred_top1 = Counter()
        for r in detail_rows:
            if r["position"] == pos and r["top1"] is not None:
                pred_top1[int(r["top1"])] += 1
        n_pred = sum(pred_top1.values())
        pred_share = {d: (pred_top1.get(d, 0) / n_pred if n_pred else 0.0) for d in range(10)}
        actual_share = {d: (actual_counts.get(d, 0) / n if n else 0.0) for d in range(10)}
        kl = sum(pred_share[d] * math.log(pred_share[d] / actual_share[d])
                 for d in range(10) if pred_share[d] > 0 and actual_share[d] > 0)
        over_d = max(range(10), key=lambda d: pred_share[d] - actual_share[d])
        bias_rows.append({
            "position": pos, "n_actual": n,
            "chi2_vs_uniform": round(chi2, 4), "df": 9,
            "p_value": round(chi2_sf_df9(chi2), 6) if n else None,
            "max_actual_count": max(actual_counts.values()) if actual_counts else None,
            "min_actual_count": min(actual_counts.values()) if actual_counts else None,
            "pred_top1_counts": "|".join(str(pred_top1.get(d, 0)) for d in range(10)),
            "pred_top1_share": "|".join(f"{pred_share[d]:.4f}" for d in range(10)),
            "kl_pred_top1_vs_actual": round(kl, 6),
            "most_overpredicted_digit": over_d,
            "overprediction_pp": round((pred_share[over_d] - actual_share[over_d]) * 100, 4),
        })
    with (out / "position_bias.csv").open("w", encoding="utf-8", newline="") as fh:
        wtr = csv.DictWriter(fh, fieldnames=list(bias_rows[0].keys()))
        wtr.writeheader()
        wtr.writerows(bias_rows)

    # ---- 产物一致性（最新归档期）
    latest_arch_period = str(all_periods[-1]) if all_periods else None
    consistency = {"period": latest_arch_period, "positions": {}}
    if latest_arch_period and latest_arch_period in archive:
        rec = archive[latest_arch_period]
        for pos in POSITIONS:
            a = (rec.get("predictions") or {}).get(pos, {})
            f = (final_pred.get("predictions") or {}).get(pos, {})
            lr = next((x for x in ledger if str(x.get("position")) == pos and str(x.get("period")) == latest_arch_period), {})
            at = [int(x) for x in (a.get("top_k") or [])]
            ft = [int(x) for x in (f.get("top_k") or [])]
            lt = [int(x) for x in (lr.get("top_k") or [])]
            consistency["positions"][pos] = {
                "archive_top8": at[:8], "final_top8": ft[:8], "ledger_top8": lt[:8],
                "archive_eq_final_top8": at[:8] == ft[:8],
                "archive_eq_final_top3": at[:3] == ft[:3],
                "ledger_eq_final_top8": lt[:8] == ft[:8],
                "archive_prob_sum": round(sum(a.get("probabilities") or []), 6),
                "final_prob_sum": round(sum(f.get("probabilities") or []), 6),
                "archive_max_prob_over_top8": round(max(a.get("probabilities") or [0]), 6),
                "final_max_prob": round(max(f.get("probabilities") or [0]), 6),
            }
        consistency["final_next_period"] = str(final_pred.get("next_period"))
        consistency["verification_consistency"] = final_pred.get("verification_consistency")
        consistency["verification_summary_fields"] = list((final_pred.get("verification_results_summary") or {}).keys())
        vsum = final_pred.get("verification_results_summary") or {}
        consistency["verification_summary_topk_len"] = {
            k: (len(((v or {}).get("predictions") or {}).get("wan") or []) if isinstance(v, dict) else None)
            for k, v in vsum.items()
        }

    # ---- 汇总
    summary = {
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "repo": str(repo),
        "sources": {
            "archive": str(repo / "data/archive/prediction_archive.json"),
            "processed": str(repo / "data/processed/pl5_processed.csv"),
            "prediction_history": str(repo / "models/prediction_history.json"),
            "model_probs_ledger": str(repo / "logs/model_probs_ledger"),
            "inference_log": str(repo / "logs/review_kb/inference_log.jsonl"),
        },
        "archive": archive_gap,
        "coverage_all_reconciled": coverage_all,
        "coverage_last60": coverage_last60,
        "per_position": per_pos,
        "full_dist_subset": {
            "n_periods": len(periods_full), "period_range": [periods_full[0], periods_full[-1]] if periods_full else None,
            "n_obs": len(full_rows), "mean_nll": round(mean_nll, 6) if mean_nll is not None else None,
            "uniform_nll": round(UNIFORM_LOGLOSS, 6),
            "delta_nll_vs_uniform": round(mean_nll - UNIFORM_LOGLOSS, 6) if mean_nll is not None else None,
            "se_nll": round(se, 6) if se else None, "t_vs_uniform": round(t, 4) if t is not None else None,
            "p_two_sided": round(p_two, 6) if p_two is not None else None,
            "top1_accuracy": round(sum(top1) / len(top1), 6) if top1 else None,
            "brier": round(sum(brier) / len(brier), 6) if brier else None,
            "ece_top1": round(ece, 6), "mce_top1": round(mce, 6),
            "mce_top1_bins_n_ge_20": round(mce_min20, 6),
            "mean_rank": round(sum(ranks) / len(ranks), 4) if ranks else None,
            "rank_hist": rank_hist,
            "topk_coverage": k_curve,
            "per_position_nll": per_pos_nll,
        },
        "prediction_history_last60": {
            "period_range": [hist_periods[0], hist_periods[-1]] if hist_periods else None,
            "unique_periods": len(hist_periods),
            "raw_records": hist_stats_raw, "dedup_records": hist_stats_dedup,
        },
        "reported_states": {
            "evaluation_feedback": {k: eval_fb.get(k) for k in ("top1_accuracy", "top3_accuracy", "top5_accuracy", "top8_accuracy", "timestamp")},
            "calibration_drift_state": {k: calib_state.get(k) for k in ("n_records", "empirical_coverage", "ece", "brier", "logloss", "window", "evaluated_at")},
            "entropy_drift_state": {k: entropy_state.get(k) for k in ("n_periods", "mean_normalized_entropy", "evaluated_at")},
            "system_health_model_quality": ((health.get("components") or {}).get("model_quality")),
        },
        "drift": {
            "split_half_nll": drift_split,
            "rolling30_nll_slope_per_period": round(drift_slope, 10) if drift_slope is not None else None,
            "rolling50_top8_slope_per_period": round(drift_slope_top8, 10) if drift_slope_top8 is not None else None,
            "rolling30_first": roll30[0] if roll30 else None,
            "rolling30_last": roll30[-1] if roll30 else None,
            "rolling50_first": roll50[0] if roll50 else None,
            "rolling50_last": roll50[-1] if roll50 else None,
        },
        "prediction_history_records": len(pred_history),
        "prediction_history_unique_periods": len({str(x.get("period")) for x in pred_history}),
        "artifact_consistency_latest": consistency,
        "staleness": {
            "latest_draw_period": latest_draw,
            "archive_reconciled_max": archive_gap["reconciled_max"],
            "prediction_history_last": str(pred_history[-1].get("period")) if pred_history else None,
            "prediction_history_mtime": datetime.fromtimestamp((repo / "models/prediction_history.json").stat().st_mtime).astimezone().isoformat(timespec="seconds") if (repo / "models/prediction_history.json").exists() else None,
            "calibration_input_last": hist_periods[-1] if hist_periods else None,
            "model_probs_ledger_periods": sorted({str(x.get("period")) for x in ledger}),
        },
    }

    (out / "metrics_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    (out / "archive_gap.json").write_text(json.dumps(archive_gap, ensure_ascii=False, indent=2), encoding="utf-8")
    (out / "artifact_consistency.json").write_text(json.dumps(consistency, ensure_ascii=False, indent=2, default=str), encoding="utf-8")

    print(json.dumps({
        "archive": {k: archive_gap[k] for k in ("archive_entries", "archive_max", "reconciled_entries", "reconciled_max", "latest_draw_period", "missing_total")},
        "top8": coverage_all["top8"],
        "nll": summary["full_dist_subset"]["mean_nll"],
        "delta_nll": summary["full_dist_subset"]["delta_nll_vs_uniform"],
        "ece": summary["full_dist_subset"]["ece_top1"],
        "last60_top8": coverage_last60["top8_rate"],
        "out": str(out),
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
