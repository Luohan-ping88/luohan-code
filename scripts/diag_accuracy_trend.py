#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""准确率劣化只读诊断（2026-10-05）

用户报：「锁定契约特征=171，训推产出准确率下降太过明显」。
本脚本 trust-but-verify，不修改任何生产状态，只回答三问：
  Q1 下降真实吗？（长窗口命中率 vs 0.80 锚定，给 z / CI / 分段趋势）
  Q2 若真实，根因是覆盖不足吗？（Top-8 去重后实际覆盖数字个数）
  Q3 是否与「契约锁定 171」时间对齐？（需外部提供锁定生效期号）

口径：
  - 数据源 data/archive/prediction_archive.json（权威预测归档，含 reconciled 标记）
  - 只统计 reconciled=True 的期（已核对，避免未开奖期被记 0 命中）
  - H0: p0 = 0.80（i.i.d. 下 8/10 覆盖的数学期望）
  - 同时给「5 位最小值选择偏差」校正：5 个位置里挑最低的，期望本就低于 p0
"""
import json
import math
import sys
from collections import Counter

POS = ["wan", "qian", "bai", "shi", "ge"]
POS_CN = {"wan": "万", "qian": "千", "bai": "百", "shi": "十", "ge": "个"}
P0 = 0.80


def load_records(path="data/archive/prediction_archive.json"):
    with open(path, encoding="utf-8") as f:
        raw = json.load(f)
    recs = []
    for per, r in raw.items():
        if not isinstance(r, dict):
            continue
        if not r.get("reconciled"):
            continue
        hits = r.get("hits") or {}
        preds = r.get("predictions") or {}
        if not hits or not preds:
            continue
        recs.append({"period": per, "hits": hits, "preds": preds})
    recs.sort(key=lambda x: x["period"])
    return recs


def wilson(k, n, z=1.96):
    if n == 0:
        return (0.0, 0.0)
    p = k / n
    den = 1 + z * z / n
    ctr = (p + z * z / (2 * n)) / den
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return (max(0.0, ctr - half), min(1.0, ctr + half))


def stats(hit_list, label):
    n = len(hit_list)
    if n == 0:
        return None
    k = sum(1 for h in hit_list if h > 0)
    p = k / n
    se = math.sqrt(P0 * (1 - P0) / n)
    z = (p - P0) / se
    lo, hi = wilson(k, n)
    return {"label": label, "n": n, "k": k, "p": p, "se": se, "z": z,
            "ci": (lo, hi)}


def coverage_stats(recs):
    """每位：Top-8 去重后实际覆盖数字个数 + 各数字出现频次。"""
    out = {}
    for pos in POS:
        lens = []
        digit_cnt = Counter()
        for r in recs:
            tk = (r["preds"].get(pos) or {}).get("top_k") or []
            uniq = set(tk)
            lens.append(len(uniq))
            for d in uniq:
                digit_cnt[d] += 1
        n = len(lens)
        out[pos] = {
            "mean_cover": sum(lens) / n if n else 0,
            "min_cover": min(lens) if lens else 0,
            "distinct_counts": dict(Counter(lens)),
            "digit_freq": {d: digit_cnt.get(d, 0) for d in range(10)},
            "n": n,
        }
    return out


def main():
    recs = load_records()
    print("=" * 78)
    print("只读诊断 · 准确率劣化核查   期数(reconciled)=%d  范围 %s ~ %s"
          % (len(recs), recs[0]["period"] if recs else "-", recs[-1]["period"] if recs else "-"))
    print("=" * 78)

    # ---- Q1 全窗口 ----
    print("\n【Q1】全窗口 Top-8 命中率（H0: p0=0.80）")
    print("%-6s %6s %6s %8s %7s %8s  %s" % ("位置", "N", "命中", "命中率", "z", "95%CI", "判定"))
    all_hits = {p: [] for p in POS}
    for r in recs:
        for p in POS:
            all_hits[p].append((r["hits"].get(p) or {}).get("top8", 0))
    full = {}
    for p in POS:
        s = stats(all_hits[p], POS_CN[p])
        full[p] = s
        verdict = "显著偏低" if s["z"] < -1.96 else ("正常" if abs(s["z"]) <= 1.96 else "偏高")
        print("%-6s %6d %6d %8.4f %7.2f  [%.3f,%.3f]  %s"
              % (s["label"], s["n"], s["k"], s["p"], s["z"], s["ci"][0], s["ci"][1], verdict))

    # 全位置汇总
    flat = [h for p in POS for h in all_hits[p]]
    s_all = stats(flat, "全体")
    print("%-6s %6d %6d %8.4f %7.2f  [%.3f,%.3f]  %s"
          % ("全体", s_all["n"], s_all["k"], s_all["p"], s_all["z"],
             s_all["ci"][0], s_all["ci"][1],
             "显著偏低" if s_all["z"] < -1.96 else "正常"))

    # ---- Q2 分段趋势 ----
    print("\n【Q2】分段趋势（每 ~30 期一段，看是否真的「下降」）")
    seg = 30
    nseg = (len(recs) + seg - 1) // seg
    print("%-16s %6s %s" % ("段(期号区间)", "N", " ".join("%s=%s" % (POS_CN[p], "--") for p in POS)))
    header = "%-16s %6s " % ("段", "N") + " ".join("%7s" % POS_CN[p] for p in POS)
    print(header)
    for i in range(nseg):
        chunk = recs[i * seg:(i + 1) * seg]
        if not chunk:
            continue
        rng = "%s~%s" % (chunk[0]["period"], chunk[-1]["period"])
        row = "%-16s %6d " % (rng, len(chunk))
        for p in POS:
            hs = [(r["hits"].get(p) or {}).get("top8", 0) for r in chunk]
            row += "%7.3f" % (sum(1 for h in hs if h > 0) / len(hs))
        print(row)

    # ---- Q3 覆盖诊断 ----
    print("\n【Q3】Top-8 实际覆盖数字个数（去重后）—— 覆盖不足会直接压低命中率上限")
    cov = coverage_stats(recs)
    print("%-6s %10s %10s %10s  %s" % ("位置", "平均覆盖", "最小覆盖", "理论", "覆盖数分布(次数)"))
    for p in POS:
        c = cov[p]
        dist = " ".join("%d个×%d" % (k, v) for k, v in sorted(c["distinct_counts"].items()))
        flag = "  ⚠️覆盖不足" if c["mean_cover"] < 7.95 else ""
        print("%-6s %10.3f %10d %10d  %s%s"
              % (POS_CN[p], c["mean_cover"], c["min_cover"], 8, dist, flag))

    print("\n  万位各数字进入 Top-8 的期数（N=%d，均匀期望=%.1f）:" % (cov["wan"]["n"], cov["wan"]["n"] * 0.8))
    for d in range(10):
        c = cov["wan"]["digit_freq"][d]
        pct = c / cov["wan"]["n"] if cov["wan"]["n"] else 0
        bar = "█" * int(pct * 40)
        warn = "  ⚠️被排除" if pct < 0.5 else ""
        print("    数字 %d: %4d 期 (%.1f%%) %s%s" % (d, c, pct * 100, bar, warn))

    # ---- 选择偏差校正说明 ----
    print("\n【注】5 位最小值的选择偏差校正")
    n_full = len(recs)
    se5 = math.sqrt(P0 * (1 - P0) / n_full)
    print("  单期单位置 se=%.4f；5 个位置里挑【最低】的那个，其期望值 ≈ p0 - 1.163*se = %.4f"
          % (se5, P0 - 1.163 * se5))
    print("  ⇒ 万位 0.633 若只是「5 位里最低」，须对比该校正后期望，而非直接对比 0.80。")

    return 0


if __name__ == "__main__":
    sys.exit(main())
