# -*- coding: utf-8 -*-
"""G0 口径归一导出（决策大脑方案 §4.1；官方命中口径 = Top-8）。

三个台账（prediction_records 对账 / prediction_history ensemble / strategy_
evaluation_history 策略评估）口径各异：对账=逐位置命中、history=ensemble 全中、
evaluation=窗口策略对比。本脚本从**对账台账**（唯一含 per-期开奖比对的真源）导出
统一口径快照 + `docs/performance_metrics.md`，消除"56.8% vs 31.4% vs 46~54%"
的口径混淆（位置均值 ≠ ensemble 全中 ≠ 逐位置均值）。

用法: F:/PL5/venv/Scripts/python.exe scripts/benchmark/metrics_dedup.py
"""

from __future__ import annotations

import json
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

ROOT = Path(__file__).resolve().parents[2]
RECORDS = ROOT / "logs" / "experience_replay" / "prediction_records.jsonl"
ARCHIVE = ROOT / "data" / "archive" / "prediction_archive.json"
OUT_JSON = ROOT / "logs" / "performance_metrics_snapshot.json"
OUT_MD = ROOT / "docs" / "performance_metrics.md"
POS = ("wan", "qian", "bai", "shi", "ge")
POS4 = POS[:4]  # 客户重点口径：万~十（个位仅平衡和值/奇偶/大小）
COST_THRESHOLDS = (81, 625, 1296, 2401, 4096)  # 客户 M⁴ 成本阈值（3⁴~8⁴）


def _load_archive_topk() -> dict[int, dict[str, list[int]]]:
    """tp -> {pos: Top-8 列表}（供名次/成本口径计算）。"""
    if not ARCHIVE.exists():
        return {}
    archive = json.loads(ARCHIVE.read_text(encoding="utf-8"))
    out: dict[int, dict[str, list[int]]] = {}
    for ps, entry in archive.items():
        preds = (entry or {}).get("predictions") or {}
        try:
            out[int(ps)] = {
                p: [int(x) for x in (preds[p].get("top_k") or [])] for p in POS if p in preds
            }
        except (ValueError, TypeError):
            continue
    return out


def main() -> int:
    hit8 = {p: 0 for p in POS}
    hit5 = {p: 0 for p in POS}
    all8 = all5 = all5_4 = total = 0
    first_period = last_period = None
    archive_topk = _load_archive_topk()
    m_dist: dict[int, int] = {m: 0 for m in range(3, 9)}  # 无黑天的 M 分布（名次 3~8 可能出现 1/2，防御扩展）
    m_days = 0  # 无黑天数
    cost_days = {t: 0 for t in COST_THRESHOLDS}  # M⁴ ≤ 阈值 的天数
    for line in RECORDS.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        r = json.loads(line)
        if r.get("kind") != "prediction_outcome":
            continue
        hr = r.get("hit_results") or {}
        if not hr:
            continue
        tp = int(r["target_period"])
        first_period = tp if first_period is None else min(first_period, tp)
        last_period = tp if last_period is None else max(last_period, tp)
        total += 1
        a8 = a5 = True
        for p in POS:
            h = hr.get(p) or {}
            if h.get("top8_hit"):
                hit8[p] += 1
            else:
                a8 = False
            if h.get("top5_hit"):
                hit5[p] += 1
            else:
                a5 = False
        all8 += a8
        all5 += a5
        all5_4 += all((hr.get(p) or {}).get("top5_hit") for p in POS4)

        # ── 客户 M⁴ 成本口径：四位置名次 → M = max（有黑即 ×）──
        topk = archive_topk.get(tp) or {}
        actual = r.get("actual_outcome") or []
        if len(topk) == 5 and len(actual) == 5:
            ranks = []
            for i, p in enumerate(POS4):
                tk = topk.get(p) or []
                d = actual[i]
                ranks.append(tk.index(d) + 1 if d in tk else 0)
            if 0 in ranks:
                pass  # ×：无法有限组合覆盖
            else:
                m = max(ranks)
                m_days += 1
                m_dist[m] = m_dist.get(m, 0) + 1
                cost = m**4
                for t in COST_THRESHOLDS:
                    if cost <= t:
                        cost_days[t] += 1

    snapshot = {
        "date": datetime.now().astimezone().isoformat(timespec="seconds"),
        "official_metric": "Top-8（与指标词表同源；Top-5/Top-3 为可选视图）",
        "reconciled_periods": total,
        "period_range": [first_period, last_period],
        "position_top8": {p: round(hit8[p] / total, 4) for p in POS},
        "position_top5": {p: round(hit5[p] / total, 4) for p in POS},
        "all_hit_top8": {"n": all8, "total": total, "rate": round(all8 / total, 4), "random_baseline": 0.32768},
        "all_hit_top5": {"n": all5, "total": total, "rate": round(all5 / total, 4), "random_baseline": 0.03125},
        "all_hit_top5_first4": {"n": all5_4, "total": total, "rate": round(all5_4 / total, 4), "random_baseline": 0.0625,
                                  "note": "客户重点口径：万~十 4 位 Top-5 全中（个位不列入重点检验）"},
        "m4_cost": {
            "note": "客户成本口径：四位置名次最大值 M（有黑=×）→ 覆盖组合成本 M⁴；阈值=可接受单期成本",
            "no_black_days": m_days,
            "m_distribution": {str(m): c for m, c in sorted(m_dist.items()) if c},
            "cost_threshold_days": {str(t): {"days": c, "rate": round(c / total, 4)} for t, c in cost_days.items()},
        },
        "caveats": [
            "口径说明：逐位置命中率 ≠ ensemble 全中率 ≠ 策略评估窗口口径，三者不可直接比较",
            "对账覆盖：per_model_topk 完整快照仅 20/178 期（per_model_topk 残缺为 merit_ledger 空账根因）",
            "B1/B2 回测结论：期置信度候选 AUC≈0.5、选择性曲线平坦——均匀随机下无选择信号（G1=uniform_with_watch_items）",
        ],
    }
    OUT_JSON.write_text(json.dumps(snapshot, ensure_ascii=False, indent=2), encoding="utf-8")

    md = [
        "# 性能指标统一口径（G0 归一导出）",
        "",
        f"> 生成: {snapshot['date']} ｜ **官方命中口径 = Top-8**；本表由 `scripts/benchmark/metrics_dedup.py` 从对账台账导出。",
        "",
        "| 指标 | 值 |",
        "|---|---|",
        f"| 对账期数 | {total}（{first_period}~{last_period}） |",
        "| 位置 Top-8 命中率 | " + " ".join(f"{p}={hit8[p]/total:.1%}" for p in POS) + " |",
        "| 位置 Top-5 命中率 | " + " ".join(f"{p}={hit5[p]/total:.1%}" for p in POS) + " |",
        f"| 5 位全中 Top-8 | {all8}/{total} = {all8/total:.1%}（随机基线 32.8%） |",
        f"| 5 位全中 Top-5 | {all5}/{total} = {all5/total:.1%}（随机基线 3.1%） |",
        f"| **前 4 位全中 Top-5（客户重点口径）** | {all5_4}/{total} = {all5_4/total:.1%}（随机基线 6.25%） |",
        "",
        "## 客户 M⁴ 成本口径（万~十，有黑=×）",
        "",
        f"| 覆盖成本上限 | 天数（{total} 期） | 占比 |",
        "|---|---|---|",
        *[f"| M⁴ ≤ {t}（M ≤ {round(t ** 0.25):d}） | {c} | {c/total:.1%} |" for t, c in cost_days.items()],
        f"| ×（存在黑，无法有限覆盖） | {total - m_days} | {(total - m_days)/total:.1%} |",
        "",
        f"M 分布：{json.dumps({str(m): c for m, c in sorted(m_dist.items())}, ensure_ascii=False)}",
        "## 口径纪律",
        "",
        "1. 逐位置命中率（位置口径）≠ ensemble 全中率（prediction_history）≠ 策略评估窗口（strategy_evaluation）——三者不可混引；",
        "2. 全中承诺一律用条件口径（见 selectivity_yield_curve 回测：无条件口径在均匀随机下受 0.8^5 数学上界约束）；",
        "3. per_model_topk 快照残缺（20/178）为 merit_ledger 空账根因，回填方案待拍板（B4）。",
    ]
    OUT_MD.write_text("\n".join(md) + "\n", encoding="utf-8")
    print(f"[G0] 快照 -> {OUT_JSON}")
    print(f"[G0] 文档 -> {OUT_MD}")
    print(json.dumps({k: snapshot[k] for k in ("reconciled_periods", "all_hit_top8", "all_hit_top5")}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
