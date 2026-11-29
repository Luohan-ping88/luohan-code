"""预测 vs 实际开奖 · 月度对账（只读，可每日复跑）。

为什么需要这个脚本
------------------
客户要看的不是「模型自评」，而是**实际交付的预测**与**实际开奖**逐期对账。
仓库里现有的准确率数字有两个口径，都不能直接回答这个问题：

  1. ``models/evaluation_feedback.json`` 的 ``top8_accuracy``
     = ``StrategyEvaluator.evaluate_all_strategies(test_window=30)`` 的**策略回测**，
       不是实际交付预测的对账。2026-11-07 00:42 该值为 0.8067。
  2. ``models/prediction_history.json`` 的 ``period`` 字段
     = 反馈分析器在**周期早期用滞后的数据截止点**写入的标签，实测 97/97 条记录
       的时间戳都晚于其所标期号的开奖时刻（非预测时刻，是**写入时刻**）。
       直接拿它对账会得到与「模型已见过该期开奖」无法区分的数字。

因此本脚本只认 ``data/archive/prediction_archive.json``（``source=final_prediction``
的最终预测归档），并按**唯一有效判据**筛选：

  ⛔ 只保留 ``predicted_at`` 严格早于该期开奖时刻（21:25）的期。
     归档里 2026070–2026189 共 120 期是 2026-07-19 一次性**回溯补录**
     （``predicted_at`` 比开奖晚数百小时），必须剔除，否则准确率失真。

为什么不能用「平移对齐」去凑高准确率
------------------------------------
``--shift`` 只用于**诊断**：模型 top-8 是其历史输入的确定性函数，因此拿它去对
**模型见过的历史开奖**必然偏高（实测 shift=−2 时 85.35%，而正确对齐 shift=0
只有 76.04%）。shift≠0 的数字**不是准确率**，是「模型有多像它的输入」。

判据说明
--------
* 等概率参照（各位置独立均匀 0..9）：Top-8 = 0.80、Top-5 = 0.50、Top-3 = 0.30、
  Top-1 = 0.10、五位置全中 = 0.8^5 = 0.32768。
* 显著性用**期级聚类稳健**（每期 5 位求均值再算 SE），不把 5 个位置当独立观测，
  否则 n 虚增 5 倍、p 值虚低。
* ⛔ 本脚本只测量、不调参、不改任何生产状态。

用法::

    F:/PL5/venv/Scripts/python.exe scripts/accuracy_reconciliation.py
    ... --window 30 --shift 0 --json .tmp/accuracy_reconciliation.json
    ... --shift -2          # 诊断用：向后对照（结果必然偏高，非准确率）
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

POSITIONS = ("wan", "qian", "bai", "shi", "ge")
#: 每期开奖时刻（与 src/core/adaptive/period_calendar.py::reference_date_for_draw 一致）
DRAW_HOUR, DRAW_MINUTE = 21, 25
#: `predicted_at` 必须早于开奖至少该小时数（容差，吸收时钟/调度抖动）
MIN_LEAD_HOURS = 0.5
DEFAULT_ARCHIVE = ROOT / "data" / "archive" / "prediction_archive.json"
#: 等概率参照
BASELINE = {"top8": 0.80, "top5": 0.50, "top3": 0.30, "top1": 0.10, "all5": 0.8 ** 5}


def _seq_to_date(year: int = 2026) -> dict[int, date]:
    """期号内的年内序号 -> 日期（用项目日历经，处理停售日）。"""
    import logging

    logging.disable(logging.CRITICAL)
    from src.core.adaptive.period_calendar import (
        is_draw_day,
        load_draw_calendar,
        seq_within_year,
    )

    cal = load_draw_calendar()
    out: dict[int, date] = {}
    d = date(year, 1, 1)
    while d <= date(year, 12, 31):
        if is_draw_day(d, cal):
            # 直接复用项目实现，避免自造日历规则（停售日/跨年）
            out[seq_within_year(d, cal)] = d
        d += timedelta(days=1)
    return out


def load_records(path: Path = DEFAULT_ARCHIVE) -> dict[str, dict]:
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def classify(period: str, rec: dict, seq2date: dict[int, date]) -> tuple[dict | None, str]:
    """返回 (有效记录 或 None, 排除原因)。"""
    if not rec.get("reconciled"):
        return None, "未对账"
    actual = rec.get("actual") or {}
    if len(actual) != 5:
        return None, "开奖缺失"
    pa = rec.get("predicted_at")
    if not pa:
        return None, "缺 predicted_at"
    try:
        seq = int(period) - 2026000
        dd = seq2date.get(seq)
    except (TypeError, ValueError):
        return None, "期号异常"
    if dd is None:
        return None, "期号无法映射到日期"
    ts = datetime.fromisoformat(pa).replace(tzinfo=None)
    cut = datetime(dd.year, dd.month, dd.day, DRAW_HOUR, DRAW_MINUTE)
    lead = (ts - cut).total_seconds() / 3600.0
    if lead >= -MIN_LEAD_HOURS:
        # 按类别聚合（不把具体小时数写进键，否则剔除统计不可读）
        if lead > 24:
            return None, "预测晚于开奖 >24h（回溯补录批次）"
        return None, "预测晚于开奖（<=24h）"
    return {"period": period, "date": dd, "lead_hours": lead, "actual": actual,
            "predictions": rec["predictions"]}, ""


def score(rec: dict, actual: dict) -> dict:
    row = {}
    for pos in POSITIONS:
        tk = rec["predictions"][pos]["top_k"]
        a = actual[pos]
        row[pos] = {"top1": int(a == tk[0]), "top3": int(a in tk[:3]),
                    "top5": int(a in tk[:5]), "top8": int(a in tk[:8])}
    for k in ("top1", "top3", "top5", "top8"):
        row[k] = sum(row[pos][k] for pos in POSITIONS)
    return row


def summarize(rows: list[dict]) -> dict:
    n = len(rows)
    if n == 0:
        return {"n_periods": 0}
    trials = n * 5
    out = {"n_periods": n, "n_obs": trials}
    for k in ("top1", "top3", "top5", "top8"):
        hits = sum(r[k] for r in rows)
        out[k] = {"hits": hits, "rate": hits / trials, "baseline": BASELINE[k],
                  "diff_pp": (hits / trials - BASELINE[k]) * 100}
    # 期级聚类稳健：每期命中率 -> t 检验（不把 5 位当独立观测）
    means = [r["top8"] / 5 for r in rows]
    mu = sum(means) / n
    var = sum((m - mu) ** 2 for m in means) / (n - 1) if n > 1 else 0.0
    se = math.sqrt(var / n) if n > 1 else float("nan")
    t = (mu - BASELINE["top8"]) / se if se and se > 0 else float("nan")
    p = math.erfc(abs(t) / math.sqrt(2)) if t == t else float("nan")
    out["top8_cluster"] = {
        "mean": mu, "se": se, "t": t, "p_two_sided": p,
        "ci95": [mu - 1.96 * se, mu + 1.96 * se] if se == se else None,
    }
    all5 = sum(1 for r in rows if r["top8"] == 5)
    out["all5"] = {"hits": all5, "rate": all5 / n, "baseline": BASELINE["all5"],
                   "diff_pp": (all5 / n - BASELINE["all5"]) * 100}
    leads = sorted(r["lead_hours"] for r in rows)
    out["lead_hours"] = {"median": leads[n // 2], "min": leads[0], "max": leads[-1]}
    return out


def monthly(rows: list[dict]) -> dict[str, dict]:
    buckets: dict[str, list[dict]] = {}
    for r in rows:
        buckets.setdefault(r["date"].strftime("%Y-%m"), []).append(r)
    return {ym: summarize(v) for ym, v in sorted(buckets.items())}


def per_position(rows: list[dict]) -> dict[str, dict]:
    n = len(rows)
    out = {}
    for pos in POSITIONS:
        hits = sum(r[pos]["top8"] for r in rows)
        out[pos] = {"hits": hits, "n": n, "rate": hits / n,
                    "diff_pp": (hits / n - 0.8) * 100}
    return out


def rolling(rows: list[dict], window: int = 30) -> list[dict]:
    if len(rows) <= window:
        return []
    series = []
    for i in range(window, len(rows) + 1):
        sub = rows[i - window:i]
        hits = sum(r["top8"] for r in sub)
        series.append({"end_period": sub[-1]["period"], "n": len(sub),
                       "top8": hits / (len(sub) * 5)})
    return series


def shift_scan(periods: list[str], recs: dict[str, dict], seq2date, shifts) -> list[dict]:
    """诊断：把预测对到「前/后第 k 期」的开奖上。

    ⛔ shift≠0 的结果**不是准确率** —— 模型见过那些历史开奖。
    """
    out = []
    all_dates = sorted(seq2date)
    d2seq = {v: k for k, v in seq2date.items()}
    for sh in shifts:
        rows = []
        for p in periods:
            r = recs[p]
            dd = seq2date.get(int(p) - 2026000)
            if dd is None:
                continue
            idx = all_dates.index(d2seq[dd]) + sh
            if idx < 0 or idx >= len(all_dates):
                continue
            tgt = seq2date[all_dates[idx]]
            ap = f"{tgt.year}{all_dates[idx]:03d}"
            tr = recs.get(ap)
            if not tr or not tr.get("reconciled"):
                continue
            sc = score(r, tr["actual"])
            rows.append(sc)
        if rows:
            hits = sum(x["top8"] for x in rows)
            out.append({"shift": sh, "n_obs": len(rows) * 5,
                        "top8": hits / (len(rows) * 5),
                        "top5": sum(x["top5"] for x in rows) / (len(rows) * 5)})
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="预测 vs 实际开奖 · 月度对账（只读）")
    ap.add_argument("--archive", default=str(DEFAULT_ARCHIVE))
    ap.add_argument("--window", type=int, default=30, help="滚动窗口期数")
    ap.add_argument("--shift", type=int, default=0, help="诊断用平移；0=正确对齐")
    ap.add_argument("--scan", action="store_true", help="额外输出平移敏感性与逐位分解")
    ap.add_argument("--json", default=None, help="把结果写入该 JSON 路径")
    ap.add_argument("--guard", action="store_true",
                    help="额外打印覆盖门三值判定（证据不足/亏空确认/与基线一致）")
    a = ap.parse_args(argv)

    os.chdir(ROOT)
    seq2date = _seq_to_date(2026)
    recs = load_records(Path(a.archive))

    rows, excluded = [], {}
    for p in sorted(recs):
        rec, why = classify(p, recs[p], seq2date)
        if rec is None:
            excluded[why] = excluded.get(why, 0) + 1
            continue
        rows.append({**rec, **score(rec, rec["actual"])})

    if a.shift:
        # 诊断模式：把每期预测对到目标平移期的开奖
        all_dates = sorted(seq2date)
        d2seq = {v: k for k, v in seq2date.items()}
        shifted = []
        for r in rows:
            idx = all_dates.index(d2seq[r["date"]]) + a.shift
            if idx < 0 or idx >= len(all_dates):
                continue
            tgt = seq2date[all_dates[idx]]
            tp = f"{tgt.year}{all_dates[idx]:03d}"
            tr = recs.get(tp)
            if not tr or not tr.get("reconciled"):
                continue
            shifted.append({**r, **score(r, tr["actual"])})
        rows = shifted

    total = summarize(rows)
    # 覆盖门（纯测量）：判「证据是否足够」，不判「模型好不好」。⛔ 不改任何生产状态。
    guard = None
    guard_line = ""
    if a.guard:
        from src.core.evaluation.coverage_guard import explain, guard_verdict

        # .get 兜底：归档为空时 summarize 只返回 n_periods，guard 不应成为新的崩点
        guard = guard_verdict(total.get("top8", {}).get("hits", 0), total.get("n_obs", 0))
        guard_line = explain(guard)
    result = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "archive": str(a.archive),
        "shift": a.shift,
        "excluded_reasons": excluded,
        "overall": total,
        "last_window": summarize(rows[-a.window:]) if len(rows) >= a.window else None,
        "monthly": monthly(rows),
        "per_position": per_position(rows),
        "rolling": rolling(rows, a.window),
    }
    if a.scan:
        live = [r["period"] for r in rows]
        result["shift_scan"] = shift_scan(live, recs, seq2date, [-3, -2, -1, 0, 1, 2, 3])
    if guard is not None:
        result["guard"] = guard

    # ---------------- 打印 ----------------
    t = total
    print("=" * 78)
    print("预测 vs 实际开奖 · 对账（只读，口径：predicted_at 严格早于开奖 21:25）")
    print("=" * 78)
    print(f"有效期数 {t['n_periods']}  观测 {t['n_obs']} (期×5位)  "
          f"期号 {rows[0]['period']} ~ {rows[-1]['period']}")
    print(f"剔除：{excluded}")
    print(f"领先开奖：中位 {t['lead_hours']['median']:.1f}h  "
          f"[{t['lead_hours']['min']:.1f}h, {t['lead_hours']['max']:.1f}h]")
    print()
    print(f"{'指标':<8}{'命中':>10}{'实测':>9}{'等概率基线':>11}{'差':>9}")
    for k, label in (("top1", "Top-1"), ("top3", "Top-3"), ("top5", "Top-5"), ("top8", "Top-8")):
        v = t[k]
        print(f"{label:<8}{v['hits']:>6}/{t['n_obs']:<4}{v['rate']:>9.4f}"
              f"{v['baseline']:>11.4f}{v['diff_pp']:>+8.2f}pp")
    a5 = t["all5"]
    print(f"{'五位全中':<8}{a5['hits']:>6}/{t['n_periods']:<4}{a5['rate']:>9.4f}"
          f"{a5['baseline']:>11.4f}{a5['diff_pp']:>+8.2f}pp")
    c = t["top8_cluster"]
    print(f"\nTop-8 期级聚类稳健：均值 {c['mean']:.4f}  SE {c['se']:.4f}  "
          f"t={c['t']:+.2f}  p={c['p_two_sided']:.4f}  "
          f"95%CI [{c['ci95'][0]:.4f}, {c['ci95'][1]:.4f}]")
    if guard_line:
        # 三值判定：INSUFFICIENT_EVIDENCE ≠ 「没有问题」，只表示「样本不足以判断」
        print(guard_line)
    print()
    print(f"{'月份':<9}{'期数':>4}{'Top-8':>9}{'差':>9}{'五位全中':>10}{'全中率':>9}")
    for ym, v in result["monthly"].items():
        print(f"{ym:<9}{v['n_periods']:>4}{v['top8']['rate']:>9.4f}"
              f"{v['top8']['diff_pp']:>+8.2f}pp{v['all5']['hits']:>7}/{v['n_periods']:<3}"
              f"{v['all5']['rate']:>9.4f}")
    if result["last_window"]:
        w = result["last_window"]
        print(f"\n最近 {w['n_periods']} 期：Top-8 {w['top8']['rate']:.4f} "
              f"({w['top8']['diff_pp']:+.2f}pp)  五位全中 {w['all5']['hits']}/{w['n_periods']}")
    if a.scan:
        print(f"\n{'位置':<7}{'Top-8命中':>11}{'命中率':>9}{'差':>9}")
        for pos, v in result["per_position"].items():
            print(f"{pos:<7}{v['hits']:>7}/{v['n']:<4}{v['rate']:>9.4f}{v['diff_pp']:>+8.2f}pp")
        print("\n平移敏感性（⛔ shift≠0 不是准确率：模型见过那些开奖）")
        for s in result["shift_scan"]:
            mark = " ← 正确对齐" if s["shift"] == 0 else ""
            print(f"  shift {s['shift']:+d}: Top-8 {s['top8']:.4f}  Top-5 {s['top5']:.4f}{mark}")

    if a.json:
        p = Path(a.json)
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:
            json.dump(result, f, ensure_ascii=False, indent=1, default=str)
        print(f"\n→ {p}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
