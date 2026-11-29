# -*- coding: utf-8 -*-
"""B1 期级置信度 + B2 选择性出注曲线 + B3 失败画像（决策大脑方案 §4.3，回测）。

数据源（均为已落盘产物，只读）：
- ``data/archive/prediction_archive.json``（178 期，逐位置 top8 概率 + fused_probs）
- ``logs/experience_replay/prediction_records.jsonl``（outcome 对账 hit_results）

B1 期置信度候选（全部为**预测时已知**量，非事后）：
- ``mean8``  : 五位置 Top-8 覆盖概率和的均值（理想 ~0.80）
- ``min8``   : 五位置中最弱的 Top-8 覆盖概率和（短板口径）
- ``prod8``  : 五位置 Top-8 覆盖概率连乘（朴素联合）
- ``mean1``  : 五位置 Top-1 概率均值

B1 评估：候选分数对「Top-8 全中」的区分力（AUC + 五分位桶单调性）。
B2 评估：τ 扫描 → 选择性出注曲线（覆盖率 vs 条件全中率），输出工作点表
（报告假设"覆盖率 ≤40% 且全中 ≥60%"——实测值诚实输出，不迁就预期）。
B3 评估：非全中期的掉链子位置分布（全史/近期）。

用法: F:/PL5/venv/Scripts/python.exe scripts/benchmark/selectivity_yield_curve.py
"""

from __future__ import annotations

import json
import math
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

ROOT = Path(__file__).resolve().parents[2]
ARCHIVE = ROOT / "data" / "archive" / "prediction_archive.json"
RECORDS = ROOT / "logs" / "experience_replay" / "prediction_records.jsonl"
POS = ("wan", "qian", "bai", "shi", "ge")
OUT = ROOT / "logs" / "selectivity_yield_result.json"


def auc(scores: list[float], labels: list[int]) -> float:
    """Mann–Whitney AUC（labels: 1=全中）。"""
    pos = [s for s, lab in zip(scores, labels) if lab == 1]
    neg = [s for s, lab in zip(scores, labels) if lab == 0]
    if not pos or not neg:
        return float("nan")
    wins = ties = 0.0
    for sp in pos:
        for sn in neg:
            if sp > sn:
                wins += 1
            elif sp == sn:
                ties += 1
    return (wins + ties / 2) / (len(pos) * len(neg))


def main() -> int:
    archive = json.loads(ARCHIVE.read_text(encoding="utf-8"))
    outcomes: dict[int, dict] = {}
    for line in RECORDS.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        r = json.loads(line)
        if r.get("kind") != "prediction_outcome":
            continue
        hr = r.get("hit_results") or {}
        if hr:
            outcomes[int(r["target_period"])] = hr

    # 取交集：有预测概率且有对账结果
    rows = []
    for period_str, entry in archive.items():
        period = int(period_str)
        if period not in outcomes:
            continue
        preds = entry.get("predictions") or {}
        if any(p not in preds for p in POS):
            continue
        try:
            sums8 = {p: float(sum(preds[p].get("probabilities", []))) for p in POS}
            top1 = {p: float(max(preds[p].get("probabilities", [0.0]))) for p in POS}
        except (ValueError, TypeError):
            continue
        hr = outcomes[period]
        all8 = all(hr.get(p, {}).get("top8_hit") for p in POS)
        all5 = all(hr.get(p, {}).get("top5_hit") for p in POS)
        miss_pos = [p for p in POS if not hr.get(p, {}).get("top8_hit")]
        rows.append({
            "period": period,
            "sums8": sums8, "top1": top1,
            "scores": {
                "mean8": sum(sums8.values()) / 5,
                "min8": min(sums8.values()),
                "prod8": math.prod(sums8.values()),
                "mean1": sum(top1.values()) / 5,
            },
            "all8": all8, "all5": all5,
            "miss_pos": miss_pos,
        })

    rows.sort(key=lambda r: r["period"])
    n = len(rows)
    print(f"交集样本: {n} 期（预测概率 ∩ 对账）")
    labels8 = [1 if r["all8"] else 0 for r in rows]
    labels5 = [1 if r["all5"] else 0 for r in rows]

    # ---------- B1: 期置信度区分力 ----------
    print("\n[B1] 期置信度候选 vs Top-8 全中（AUC / 五分位桶全中率）")
    b1 = {}
    for name in ("mean8", "min8", "prod8", "mean1"):
        scores = [r["scores"][name] for r in rows]
        a = auc(scores, labels8)
        order = sorted(range(n), key=lambda i: scores[i])
        buckets = [[] for _ in range(5)]
        for bi, i in enumerate(order):
            buckets[min(bi * 5 // n, 4)].append(labels8[i])
        bucket_rates = [round(sum(b) / len(b), 3) if b else None for b in buckets]
        b1[name] = {"auc": round(a, 3), "quintile_all8_rate_low_to_high": bucket_rates}
        print(f"  {name}: AUC={a:.3f} 桶全中率(低→高)={bucket_rates}")
    best = max(b1, key=lambda k: b1[k]["auc"])

    # ---------- B2: 选择性出注曲线 ----------
    print("\n[B2] 选择性出注曲线（Top-8 口径；按最优候选分数降序取期）")
    scores = [r["scores"][best] for r in rows]
    ranked = sorted(range(n), key=lambda i: -scores[i])
    curve = []
    for cover_pct in (100, 70, 50, 40, 35, 30, 25, 20):
        take = max(1, int(n * cover_pct / 100))
        chosen = ranked[:take]
        hit = sum(labels8[i] for i in chosen)
        hit5 = sum(labels5[i] for i in chosen)
        curve.append({
            "coverage_pct": cover_pct,
            "periods": take,
            "cond_all8_rate": round(hit / take, 3),
            "cond_all5_rate": round(hit5 / take, 3),
        })
        print(f"  覆盖 {cover_pct:>3}% ({take:>3} 期): 条件 Top-8 全中 {hit/take:.1%} | Top-5 全中 {hit5/take:.1%}")
    meets = [c for c in curve if c["coverage_pct"] <= 40 and c["cond_all8_rate"] >= 0.60]
    workpoint = meets[0] if meets else None
    print(f"  报告预期工作点（覆盖率≤40% 且 Top-8 全中≥60%）: {'达成 ' + str(workpoint) if workpoint else '未达成——诚实输出，勿迁就预期'}")

    # ---------- B3: 失败画像 ----------
    print("\n[B3] 全中失败期掉链子位置分布")
    fail_rows = [r for r in rows if not r["all8"]]
    miss_counter = Counter(p for r in fail_rows for p in r["miss_pos"])
    total_miss = sum(miss_counter.values())
    b3 = {
        "fail_periods": len(fail_rows),
        "miss_position_dist": {p: {"count": miss_counter[p], "share": round(miss_counter[p] / total_miss, 3)} for p in POS},
        "recent_50_fail_rate": round(sum(1 for r in rows[-50:] if not r["all8"]) / 50, 3),
    }
    print(f"  失败期 {len(fail_rows)}/{n} | 掉链子占比: " + " ".join(f"{p}={b3['miss_position_dist'][p]['share']:.1%}" for p in POS))

    result = {
        "date": __import__("datetime").datetime.now().astimezone().isoformat(timespec="seconds"),
        "n_periods": n,
        "b1_scores": b1,
        "b1_best": best,
        "b2_curve": curve,
        "b2_workpoint_report_target_met": bool(workpoint),
        "b3_failure_profile": b3,
    }
    OUT.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n[落盘] {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
