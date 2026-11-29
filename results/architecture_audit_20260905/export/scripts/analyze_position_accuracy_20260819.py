"""按位(top-8/5/3 命中率)精度分析 — 验证客户跟踪的「千/百强、万/十弱、个及格」观察。

数据源: data/archive/prediction_archive.json (每条记录已含 hits[pos].top8/5/3 与 actual)。
全读、只读；不触碰任何在跑进程。输出各窗口下按位命中率 + 显著性检验。
"""

import json
import os
from collections import OrderedDict

import numpy as np
from scipy import stats

POS = ["wan", "qian", "bai", "shi", "ge"]
ARCHIVE = "data/archive/prediction_archive.json"
P0 = 0.80  # top-8 经验硬顶基线
WINDOWS = [("full", None), ("last30", 30), ("last20", 20), ("last13", 13)]


def load():
    with open(ARCHIVE, encoding="utf-8") as _f:
        d = json.load(_f)

    recs = []
    for k, v in d.items():
        if not v.get("actual") or not v.get("hits"):
            continue
        recs.append((int(k), v))
    recs.sort(key=lambda x: x[0])
    return recs


def window(recs, n):
    return recs if n is None else recs[-n:]


def rate(hits_list):
    arr = np.array(hits_list, dtype=float)
    return float(arr.mean()) if len(arr) else float("nan"), len(arr)


def main():
    recs = load()
    print(f"有效周期数: {len(recs)}  ({recs[0][0]} ~ {recs[-1][0]})")
    print(f"基线 top-8 = {P0}\n")

    for wname, n in WINDOWS:
        sub = window(recs, n)
        print(f"===== 窗口 {wname} (N={len(sub)}) =====")
        # 按位命中率
        table = []  # 用于卡方：每行一个位置 [hit, miss]
        rows = []
        for p in POS:
            t8 = [r[1]["hits"][p]["top8"] for r in sub]
            t5 = [r[1]["hits"][p]["top5"] for r in sub]
            t3 = [r[1]["hits"][p]["top3"] for r in sub]
            r8, c = rate(t8)
            r5, _ = rate(t5)
            r3, _ = rate(t3)
            # 二项检验 H0: p=0.8
            bt = stats.binomtest(int(round(r8 * c)), c, P0)
            table.append([int(round(r8 * c)), c - int(round(r8 * c))])
            rows.append((p, r8, r5, r3, c, bt.pvalue))
            print(
                f"  {p:>4}: top8={r8*100:5.1f}%  top5={r5*100:5.1f}%  top3={r3*100:5.1f}%  (N={c})  binom_p={bt.pvalue:.3f}"
            )
        # 卡方独立性检验：位置 × top8命中/未中
        chi2, p_chi, dof, _ = stats.chi2_contingency(table)
        print(
            f"  -> 位置间 top8 差异 (卡方独立性): chi2={chi2:.2f}, dof={dof}, p={p_chi:.3f}"
            f"  {'[显著]' if p_chi < 0.05 else '[不显著=噪声]'}"
        )
        # Bonferroni 修正(5 位置)下是否有位置显著偏离 0.8
        sig = [p for p, *_, pv in [(r[0],) + r[1:] for r in rows] if pv < 0.05 / 5]
        print(f"  -> Bonferroni(α=0.01) 显著偏离 0.8 的位置: {sig or '无'}")
        print()

    # 全历史排序（验证用户观察）
    sub = recs
    order = []
    for p in POS:
        t8 = [r[1]["hits"][p]["top8"] for r in sub]
        order.append((p, rate(t8)[0]))
    order.sort(key=lambda x: -x[1])
    print("全历史 top-8 命中率排序 (高->低):")
    print("  " + " > ".join(f"{p}={r*100:.1f}%" for p, r in order))


if __name__ == "__main__":
    main()
