#!/usr/bin/env python3
"""逐期对账：训练数据真实开奖 vs 历史归档预测 / 上一期交付预测 / 当次运行预测。"""
from __future__ import annotations

import argparse
import csv
import json
import math
from collections import Counter
from pathlib import Path

POS = ("wan", "qian", "bai", "shi", "ge")


def load_actuals(path: Path):
    rows = []
    with open(path, encoding="utf-8-sig", newline="") as f:
        for r in csv.DictReader(f):
            if not r.get("period"):
                continue
            rows.append(r)
    actual = {}
    order = []
    for r in rows:
        p = str(r["period"]).strip()
        actual[p] = {
            "date": r.get("date", ""),
            "digits": [int(r[p_]) for p_ in POS],
            "full_number": r.get("full_number", ""),
        }
        order.append(p)
    return rows, actual, order


def continuity_gaps(order):
    gaps = []
    for i in range(len(order) - 1):
        a, b = order[i], order[i + 1]
        ya, sa = int(a) // 1000, int(a) % 1000
        yb, sb = int(b) // 1000, int(b) % 1000
        ok = (yb == ya and sb == sa + 1) or (yb == ya + 1 and sb == 1)
        if not ok:
            gaps.append([a, b])
    return gaps


def score_prediction_record(pred_rec, actual_digits):
    out = {"positions": {}}
    exact_all = True
    sum_ln = 0.0
    hits_top8 = hits_top5 = hits_top3 = 0
    for i, pos in enumerate(POS):
        item = pred_rec["predictions"][pos]
        top_k = [int(x) for x in item.get("top_k", [])]
        probs = [float(x) for x in item.get("probabilities", [])]
        fused = item.get("fused_probs")
        shrunk = item.get("fused_probs_shrunk")
        ad = int(actual_digits[i])
        in_top8 = ad in top_k[:8]
        in_top5 = ad in top_k[:5]
        in_top3 = ad in top_k[:3]
        in_top1 = ad in top_k[:1]
        rank = top_k.index(ad) + 1 if ad in top_k else None
        q = None
        q_src = "missing"
        # 与上一轮前向台账口径一致：命中 Top-8 时取 probabilities 中该位概率
        if in_top8 and len(probs) >= top_k.index(ad) + 1:
            q = probs[top_k.index(ad)]
            q_src = "top8_prob"
        elif isinstance(shrunk, list) and len(shrunk) == 10:
            q = float(shrunk[ad])
            q_src = "fused_probs_shrunk"
        elif isinstance(fused, list) and len(fused) == 10:
            q = float(fused[ad])
            q_src = "fused_probs"
        if q is None:
            exact_all = False
        else:
            sum_ln += math.log(10.0 * max(q, 1e-300))
        hits_top8 += int(in_top8)
        hits_top5 += int(in_top5)
        hits_top3 += int(in_top3)
        out["positions"][pos] = {
            "actual": ad,
            "in_top8": in_top8,
            "in_top5": in_top5,
            "in_top3": in_top3,
            "in_top1": in_top1,
            "rank": rank,
            "q_actual": q,
            "q_source": q_src,
            "contrib_ln10q": math.log(10.0 * q) if q else None,
            "top8": top_k[:8],
        }
    out.update(
        {
            "hits_top8": hits_top8,
            "hits_top5": hits_top5,
            "hits_top3": hits_top3,
            "q_exact_all": exact_all,
            "sum_ln10q": sum_ln if exact_all else None,
            "e_value": math.exp(sum_ln) if exact_all else None,
        }
    )
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", default="/home/trae/pl5-run-20270101/repo")
    ap.add_argument("--outdir", default="/home/trae/pl5-archive/2027-01-01/daily_loop")
    ap.add_argument("--previous-prediction", default=None)
    ap.add_argument("--current-prediction", default=None)
    ap.add_argument("--upstream-file", default="/home/trae/pl5-run-20270101/upstream_pl5_asc_20270101.txt")
    ap.add_argument("--upstream-check", default="/home/trae/pl5-run-20270101/upstream_check.txt")
    args = ap.parse_args()

    repo = Path(args.repo)
    outdir = Path(args.outdir)
    outdir.mkdir(parents=True, exist_ok=True)

    rows, actual, order = load_actuals(repo / "data/processed/pl5_processed.csv")
    dup_count = len(order) - len(set(order))
    gaps_data = continuity_gaps(order)

    archive_path = repo / "data/archive/prediction_archive.json"
    archive = json.loads(archive_path.read_text(encoding="utf-8"))
    arch_periods = sorted(archive)
    arch_ints = [int(p) for p in arch_periods]
    arch_gaps = [
        [str(arch_ints[i]), str(arch_ints[i + 1])]
        for i in range(len(arch_ints) - 1)
        if arch_ints[i + 1] - arch_ints[i] != 1
    ]

    period_csv_rows = []
    pos_csv_rows = []
    recompute_hits = {}
    archive_actual_mismatch = []
    stored_hit_mismatch = []
    exact_scores = []
    pos_hits_top8 = {p: 0 for p in POS}
    pos_hits_top5 = {p: 0 for p in POS}
    pos_hits_top3 = {p: 0 for p in POS}
    pos_hits_top1 = {p: 0 for p in POS}
    pos_q_stats = {p: {"n": 0, "sum_ln": 0.0} for p in POS}
    n_pos_obs = 0

    valid_flags = []
    by_source = {}
    ordered_valid_periods = []

    for period in arch_periods:
        rec = archive[period]
        a = actual.get(period)
        if a is None:
            continue
        digits = a["digits"]
        pred = rec.get("predictions", {})
        # 与归档内记录的 actual 比对
        rec_actual = rec.get("actual") or {}
        if rec_actual:
            ra = [int(rec_actual[p]) for p in POS]
            if ra != digits:
                archive_actual_mismatch.append([period, ra, digits])
        recon = rec.get("reconciliation") or {}
        valid = bool(recon.get("valid", False)) and rec.get("source") != "backfill_walkforward"
        valid_flags.append(valid)
        src = rec.get("source", "unknown")
        by_source.setdefault(src, {"periods": 0, "top8_hits": 0, "obs": 0})
        by_source[src]["periods"] += 1
        if valid:
            ordered_valid_periods.append(period)
        scored = score_prediction_record(rec, digits)
        row = {
            "group": "archive",
            "period": period,
            "date": a["date"],
            "predicted_at": rec.get("predicted_at", ""),
            "based_on": "",
            "source": src,
            "valid_before_draw": valid,
            "actual_digits": " ".join(map(str, digits)),
            "hits_top8": scored["hits_top8"],
            "hits_top5": scored["hits_top5"],
            "hits_top3": scored["hits_top3"],
            "sum_ln10q": scored["sum_ln10q"] if scored["sum_ln10q"] is not None else "",
            "e_value": scored["e_value"] if scored["e_value"] is not None else "",
            "q_exact_all": scored["q_exact_all"],
        }
        for pos in POS:
            v = scored["positions"][pos]
            row[f"hit_{pos}"] = int(v["in_top8"])
            row[f"rank_{pos}"] = v["rank"] if v["rank"] is not None else ""
            row[f"q_{pos}"] = v["q_actual"] if v["q_actual"] is not None else ""
            pos_csv_rows.append(
                {
                    "group": "archive",
                    "period": period,
                    "date": a["date"],
                    "position": pos,
                    "actual_digit": v["actual"],
                    "top8": ",".join(map(str, v["top8"])),
                    "rank": v["rank"] if v["rank"] is not None else "",
                    "in_top8": int(v["in_top8"]),
                    "in_top5": int(v["in_top5"]),
                    "in_top3": int(v["in_top3"]),
                    "in_top1": int(v["in_top1"]),
                    "q_actual": v["q_actual"] if v["q_actual"] is not None else "",
                    "q_source": v["q_source"],
                    "contrib_ln10q": v["contrib_ln10q"] if v["contrib_ln10q"] is not None else "",
                }
            )
            pos_hits_top8[pos] += int(v["in_top8"])
            pos_hits_top5[pos] += int(v["in_top5"])
            pos_hits_top3[pos] += int(v["in_top3"])
            pos_hits_top1[pos] += int(v["in_top1"])
            if v["contrib_ln10q"] is not None:
                pos_q_stats[pos]["n"] += 1
                pos_q_stats[pos]["sum_ln"] += v["contrib_ln10q"]
            n_pos_obs += 1
        by_source[src]["top8_hits"] += scored["hits_top8"]
        by_source[src]["obs"] += 5
        if scored["sum_ln10q"] is not None:
            exact_scores.append(
                {
                    "period": period,
                    "valid_before_draw": valid,
                    "sum_ln10q": scored["sum_ln10q"],
                    "e_value": scored["e_value"],
                }
            )
        # 归档 hits 字段一致性
        rec_hits = rec.get("hits") or {}
        for i, pos in enumerate(POS):
            calc = int(digits[i] in [int(x) for x in pred[pos]["top_k"][:8]])
            stored = int((rec_hits.get(pos) or {}).get("top8", -1))
            if stored != calc:
                stored_hit_mismatch.append([period, pos, stored, calc])
        recompute_hits[period] = scored["hits_top8"]
        period_csv_rows.append(row)

    # 对齐诊断（shift 仅作诊断：模型 top-8 是历史输入的确定性函数，
    # 对模型见过的历史开奖 shift≠0 会天然偏高，不能单独作为漂移判据）
    idx_map = {p: i for i, p in enumerate(order)}
    shift_stats = {}
    for shift in (-1, 0, 1):
        hit = obs = 0
        for period in arch_periods:
            i = idx_map[period] + shift
            if i < 0 or i >= len(order):
                continue
            d = actual[order[i]]["digits"]
            for pi, pos in enumerate(POS):
                tk = [int(x) for x in archive[period]["predictions"][pos]["top_k"][:8]]
                hit += int(d[pi] in tk)
                obs += 1
        shift_stats[str(shift)] = {
            "top8_coverage": round(hit / obs, 6) if obs else None,
            "obs": obs,
            "note": "诊断项：shift!=0 偏高源于模型对历史输入的记忆，不代表期号错位漂移",
        }

    # 时间漂移：合规(盘前)期近期窗口 vs 整体
    valid_coverages = []
    for period in ordered_valid_periods:
        valid_coverages.append(recompute_hits[period] / 5.0)
    recent_n = min(30, len(valid_coverages))
    recent_cov = sum(valid_coverages[-recent_n:]) / recent_n if recent_n else None
    overall_valid_cov = sum(valid_coverages) / len(valid_coverages) if valid_coverages else None
    first_half = valid_coverages[: len(valid_coverages) // 2]
    second_half = valid_coverages[len(valid_coverages) // 2 :]
    drift_recent_delta = (
        recent_cov - overall_valid_cov if recent_cov is not None and overall_valid_cov is not None else None
    )
    temporal_z = None
    if recent_cov is not None and overall_valid_cov is not None and recent_n:
        p_pool = (recent_cov * recent_n + overall_valid_cov * len(valid_coverages)) / (
            recent_n + len(valid_coverages)
        )
        se = math.sqrt(p_pool * (1 - p_pool) * (1.0 / recent_n + 1.0 / len(valid_coverages)))
        temporal_z = (recent_cov - overall_valid_cov) / se if se > 0 else 0.0

    alignment_drift = bool(archive_actual_mismatch or stored_hit_mismatch or gaps_data or dup_count)

    # 上一期交付预测（2026-12-31 夜轮 prediction_2026349.json）
    prev_path = Path(
        args.previous_prediction
        or (repo / "deliverables/nightly_20261231/daily_loop/prediction_2026349.json")
    )
    prev_result = None
    if prev_path.exists():
        prev = json.loads(prev_path.read_text(encoding="utf-8"))
        pperiod = str(prev["period"])
        a = actual.get(pperiod)
        if a:
            scored = score_prediction_record(prev, a["digits"])
            prev_result = {
                "prediction_file": str(prev_path),
                "period": pperiod,
                "based_on_period": prev.get("based_on_period"),
                "actual_date": a["date"],
                "actual_digits": a["digits"],
                "hits_top8": scored["hits_top8"],
                "hits_top5": scored["hits_top5"],
                "hits_top3": scored["hits_top3"],
                "positions": scored["positions"],
                "sum_ln10q": scored["sum_ln10q"],
                "e_value": scored["e_value"],
                "q_exact_all": scored["q_exact_all"],
            }
            row = {
                "group": "previous_delivered",
                "period": pperiod,
                "date": a["date"],
                "predicted_at": prev.get("timestamp", ""),
                "based_on": prev.get("based_on_period", ""),
                "source": "deliverables/nightly_20261231/daily_loop/prediction_2026349.json",
                "valid_before_draw": True,
                "actual_digits": " ".join(map(str, a["digits"])),
                "hits_top8": scored["hits_top8"],
                "hits_top5": scored["hits_top5"],
                "hits_top3": scored["hits_top3"],
                "sum_ln10q": scored["sum_ln10q"] if scored["sum_ln10q"] is not None else "",
                "e_value": scored["e_value"] if scored["e_value"] is not None else "",
                "q_exact_all": scored["q_exact_all"],
            }
            for pos in POS:
                v = scored["positions"][pos]
                row[f"hit_{pos}"] = int(v["in_top8"])
                row[f"rank_{pos}"] = v["rank"] if v["rank"] is not None else ""
                row[f"q_{pos}"] = v["q_actual"] if v["q_actual"] is not None else ""
                pos_csv_rows.append(
                    {
                        "group": "previous_delivered",
                        "period": pperiod,
                        "date": a["date"],
                        "position": pos,
                        "actual_digit": v["actual"],
                        "top8": ",".join(map(str, v["top8"])),
                        "rank": v["rank"] if v["rank"] is not None else "",
                        "in_top8": int(v["in_top8"]),
                        "in_top5": int(v["in_top5"]),
                        "in_top3": int(v["in_top3"]),
                        "in_top1": int(v["in_top1"]),
                        "q_actual": v["q_actual"] if v["q_actual"] is not None else "",
                        "q_source": v["q_source"],
                        "contrib_ln10q": v["contrib_ln10q"] if v["contrib_ln10q"] is not None else "",
                    }
                )
            period_csv_rows.append(row)

    # 上游快照（2027001 等，用于对当期预测做前向评分）
    upstream_last = None
    upstream_meta = {}
    up_file = Path(args.upstream_file)
    if up_file.exists():
        lines = [ln.strip() for ln in up_file.read_text(encoding="utf-8", errors="ignore").splitlines() if ln.strip()]
        if lines:
            parts = lines[-1].split()
            if len(parts) >= 7:
                upstream_last = {
                    "period": parts[0],
                    "date": parts[1],
                    "digits": [int(x) for x in parts[2:7]],
                    "full_number": parts[7] if len(parts) > 7 else "",
                }
    up_check = Path(args.upstream_check)
    if up_check.exists():
        upstream_meta["check"] = up_check.read_text(encoding="utf-8").strip()

    # 当次运行预测
    cur_path = Path(args.current_prediction) if args.current_prediction else None
    if cur_path is None:
        cands = sorted((repo / "results").glob("prediction_2027*.json"))
        if not cands:
            cands = sorted((repo / "results").glob("prediction_*.json"))
        cur_path = cands[-1] if cands else None
    current_result = None
    if cur_path and cur_path.exists():
        cur = json.loads(cur_path.read_text(encoding="utf-8"))
        cperiod = str(cur["period"])
        a = actual.get(cperiod)
        actual_source = "training_data"
        if a is None and upstream_last and upstream_last["period"] == cperiod:
            a = {"date": upstream_last["date"], "digits": upstream_last["digits"]}
            actual_source = "upstream_http_snapshot"
        if a:
            scored = score_prediction_record(cur, a["digits"])
            current_result = {
                "prediction_file": str(cur_path),
                "period": cperiod,
                "based_on_period": cur.get("based_on_period"),
                "actual_source": actual_source,
                "actual_date": a["date"],
                "actual_digits": a["digits"],
                "hits_top8": scored["hits_top8"],
                "hits_top5": scored["hits_top5"],
                "hits_top3": scored["hits_top3"],
                "positions": scored["positions"],
                "sum_ln10q": scored["sum_ln10q"],
                "e_value": scored["e_value"],
                "q_exact_all": scored["q_exact_all"],
                "top8_summary": {
                    pos: {
                        "top8": cur["predictions"][pos].get("top_k", [])[:8],
                        "probs": [
                            round(float(x), 6) for x in cur["predictions"][pos].get("probabilities", [])[:8]
                        ],
                    }
                    for pos in POS
                },
                "sum_tail_constraint": cur.get("sum_tail_constraint"),
            }
            row = {
                "group": "current_run",
                "period": cperiod,
                "date": a["date"],
                "predicted_at": cur.get("timestamp", ""),
                "based_on": cur.get("based_on_period", ""),
                "source": f"results/{cur_path.name}",
                "valid_before_draw": True,
                "actual_digits": " ".join(map(str, a["digits"])),
                "hits_top8": scored["hits_top8"],
                "hits_top5": scored["hits_top5"],
                "hits_top3": scored["hits_top3"],
                "sum_ln10q": scored["sum_ln10q"] if scored["sum_ln10q"] is not None else "",
                "e_value": scored["e_value"] if scored["e_value"] is not None else "",
                "q_exact_all": scored["q_exact_all"],
            }
            for pos in POS:
                v = scored["positions"][pos]
                row[f"hit_{pos}"] = int(v["in_top8"])
                row[f"rank_{pos}"] = v["rank"] if v["rank"] is not None else ""
                row[f"q_{pos}"] = v["q_actual"] if v["q_actual"] is not None else ""
                pos_csv_rows.append(
                    {
                        "group": "current_run",
                        "period": cperiod,
                        "date": a["date"],
                        "position": pos,
                        "actual_digit": v["actual"],
                        "top8": ",".join(map(str, v["top8"])),
                        "rank": v["rank"] if v["rank"] is not None else "",
                        "in_top8": int(v["in_top8"]),
                        "in_top5": int(v["in_top5"]),
                        "in_top3": int(v["in_top3"]),
                        "in_top1": int(v["in_top1"]),
                        "q_actual": v["q_actual"] if v["q_actual"] is not None else "",
                        "q_source": v["q_source"],
                        "contrib_ln10q": v["contrib_ln10q"] if v["contrib_ln10q"] is not None else "",
                    }
                )
            period_csv_rows.append(row)

    # 写 CSV
    if period_csv_rows:
        fields = list(period_csv_rows[0].keys())
        for r in period_csv_rows:
            for k in r:
                if k not in fields:
                    fields.append(k)
        with open(outdir / "reconciliation_periods.csv", "w", encoding="utf-8-sig", newline="") as f:
            w = csv.DictWriter(f, fieldnames=fields)
            w.writeheader()
            w.writerows(period_csv_rows)
    if pos_csv_rows:
        fields = list(pos_csv_rows[0].keys())
        for r in pos_csv_rows:
            for k in r:
                if k not in fields:
                    fields.append(k)
        with open(outdir / "reconciliation_positions.csv", "w", encoding="utf-8-sig", newline="") as f:
            w = csv.DictWriter(f, fieldnames=fields)
            w.writeheader()
            w.writerows(pos_csv_rows)

    # 覆盖缺口：训练数据末尾无归档预测的期
    arch_set = set(arch_periods)
    prev_period = prev_result["period"] if prev_result else None
    unmatched_data_periods = [
        p for p in order if int(p) > int(max(arch_periods)) and p != prev_period and p != (current_result["period"] if current_result else None)
    ]

    summary = {
        "generated_at": __import__("datetime").datetime.now().astimezone().isoformat(timespec="seconds"),
        "training_data": {
            "path": str(repo / "data/processed/pl5_processed.csv"),
            "rows": len(order),
            "first_period": order[0],
            "last_period": order[-1],
            "first_date": actual[order[0]]["date"],
            "last_date": actual[order[-1]]["date"],
            "duplicate_periods": dup_count,
            "continuity_gaps": gaps_data,
        },
        "upstream": {
            **upstream_meta,
            "snapshot_file": str(up_file) if up_file.exists() else None,
            "latest_line": upstream_last,
            "note": "上游本次实测可达（非 429）；日循环按任务指定离线口径运行，训练数据取仓库历史至 2026351。",
        },
        "prediction_archive": {
            "path": str(archive_path),
            "periods": len(arch_periods),
            "first_period": arch_periods[0],
            "last_period": arch_periods[-1],
            "period_gaps": arch_gaps,
            "sources": dict(Counter(r.get("source", "unknown") for r in archive.values())),
            "valid_before_draw_periods": sum(1 for v in valid_flags if v),
            "backfill_excluded_periods": sum(1 for v in valid_flags if not v),
            "actual_vs_training_mismatches": len(archive_actual_mismatch),
            "actual_vs_training_mismatch_samples": archive_actual_mismatch[:5],
            "stored_hits_vs_recomputed_mismatches": len(stored_hit_mismatch),
            "stored_hits_mismatch_samples": stored_hit_mismatch[:5],
        },
        "archive_metrics_all_periods": {
            "periods": len(arch_periods),
            "obs_positions": n_pos_obs,
            "overall_top8_coverage": (sum(pos_hits_top8.values()) / n_pos_obs) if n_pos_obs else None,
            "overall_top5_coverage": (sum(pos_hits_top5.values()) / n_pos_obs) if n_pos_obs else None,
            "overall_top3_coverage": (sum(pos_hits_top3.values()) / n_pos_obs) if n_pos_obs else None,
            "overall_top1_coverage": (sum(pos_hits_top1.values()) / n_pos_obs) if n_pos_obs else None,
            "per_position_top8": {p: pos_hits_top8[p] / len(arch_periods) for p in POS},
            "by_source": {
                k: {
                    **v,
                    "top8_coverage": (v["top8_hits"] / v["obs"]) if v["obs"] else None,
                }
                for k, v in by_source.items()
            },
            "exact_log_score_periods": len(exact_scores),
            "exact_log_score_periods_valid_before_draw": sum(
                1 for x in exact_scores if x["valid_before_draw"]
            ),
            "sum_ln10q_exact_all": sum(x["sum_ln10q"] for x in exact_scores) if exact_scores else None,
            "sum_ln10q_exact_valid_before_draw": (
                sum(x["sum_ln10q"] for x in exact_scores if x["valid_before_draw"])
                if exact_scores
                else None
            ),
            "mean_ln10q_per_position_exact_valid_before_draw": (
                sum(x["sum_ln10q"] for x in exact_scores if x["valid_before_draw"])
                / (sum(1 for x in exact_scores if x["valid_before_draw"]) * 5)
                if any(x["valid_before_draw"] for x in exact_scores)
                else None
            ),
            "e_value_exact_valid_before_draw": (
                math.exp(sum(x["sum_ln10q"] for x in exact_scores if x["valid_before_draw"]))
                if any(x["valid_before_draw"] for x in exact_scores)
                else None
            ),
            "note_log_score": "仅对 q_actual 精确可得（Top-8 命中或带 fused_probs）的期计算；"
            "回溯补录 120 期 predicted_at 晚于开奖，已从盘前合规口径剔除，不纳入有效性结论。",
        },
        "drift_checks": {
            "actual_vs_training_mismatches": len(archive_actual_mismatch),
            "stored_hits_vs_recomputed_mismatches": len(stored_hit_mismatch),
            "training_data_duplicates_or_gaps": bool(gaps_data or dup_count),
            "period_alignment_shift_test_diagnostic": shift_stats,
            "alignment_drift_detected": alignment_drift,
            "valid_before_draw_overall_top8": overall_valid_cov,
            "valid_before_draw_recent_30_top8": recent_cov,
            "valid_before_draw_recent_30_delta": drift_recent_delta,
            "valid_before_draw_recent_vs_overall_z": temporal_z,
            "temporal_drift_detected": bool(temporal_z is not None and abs(temporal_z) >= 2.0),
            "valid_before_draw_first_half_top8": (sum(first_half) / len(first_half)) if first_half else None,
            "valid_before_draw_second_half_top8": (
                sum(second_half) / len(second_half) if second_half else None
            ),
            "archive_period_gaps": arch_gaps,
            "archive_trailing_gap": {
                "archive_last_period": arch_periods[-1],
                "training_data_last_period": order[-1],
                "periods_after_archive_not_covered_by_archive": len(unmatched_data_periods),
                "unmatched_sample": unmatched_data_periods[:5] + unmatched_data_periods[-3:],
            },
        },
        "previous_prediction": prev_result,
        "current_prediction": current_result,
    }
    (outdir / "reconciliation_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    if prev_result:
        (outdir / "previous_prediction_reconciliation.json").write_text(
            json.dumps(prev_result, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    if current_result:
        (outdir / "current_prediction_scoring.json").write_text(
            json.dumps(current_result, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    print(json.dumps({"outdir": str(outdir), "period_rows": len(period_csv_rows), "position_rows": len(pos_csv_rows)}, ensure_ascii=False))


if __name__ == "__main__":
    main()
