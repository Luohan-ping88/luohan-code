# -*- coding: utf-8 -*-
"""
热号持续性回测（Hot-digit persistence, walk-forward OOS）
用户质疑：上一窗口的高频数字集合(如末10期万位 {0,8,9} 开7/10) 是否会在下一窗口继续高频开出？

方法（防数据窥探）：
  对每一对相邻窗口 (t, t+1)、每个位置：
    - 取窗口 t 的「高频三元组」= 该窗口出现次数最多的 3 个数字（推广自用户挑的 {0,8,9}，避免只盯一个事后集合）
    - 记录其在 t 的频率 f_t
    - 记录同一三元组在「下一窗口 t+1」的频率 f_{t+1}
  零假设（i.i.d.）：t+1 中任一数字概率恒为 0.1，故三元组期望频率恒为 0.3，与 f_t 无关。
检验：
    (1) 均值检验：mean(f_{t+1}) 是否 > 0.3（ttest_1samp vs 0.3）
    (2) 相关性：corr(f_t, f_{t+1}) 是否 > 0（热号是否"持续热"）
    (3) 条件检验：f_t 高的窗口，其 f_{t+1} 是否显著高于 f_t 低的窗口
    (4) 单组事后核对：历史上高频三元组恰好={0,8,9} 的窗口，其 f_{t+1} 几何（描述性，标注窥探）
"""

import json

import numpy as np
import pandas as pd
from scipy import stats

POS = ["wan", "qian", "bai", "shi", "ge"]
ALPHA = 0.05


def hot_triple(seq):
    c = np.bincount(np.asarray(seq, dtype=int), minlength=10)
    triple = tuple(np.argsort(c)[::-1][:3].tolist())
    return triple, c[list(triple)].sum() / len(seq)


def main():
    df = pd.read_csv("data/processed/pl5_processed.csv", encoding="utf-8")
    N = len(df)
    digits = df[POS].to_numpy(dtype=int)
    out = {"N": N, "alpha": ALPHA, "null_freq": 0.3}

    result = {}
    for W in (10, 15):
        nblocks = N // W
        blocks = digits[: nblocks * W].reshape(nblocks, W, 5)
        pos_res = {}
        for pi, p in enumerate(POS):
            ft, ft1 = [], []
            triples_t = []
            for t in range(nblocks - 1):
                tr, f_t = hot_triple(blocks[t, :, pi])
                f_t1 = np.isin(blocks[t + 1, :, pi], tr).mean()
                ft.append(f_t)
                ft1.append(f_t1)
                triples_t.append(tr)
            ft = np.array(ft)
            ft1 = np.array(ft1)
            # (1) 均值 vs 0.3
            t_stat, p_mean = stats.ttest_1samp(ft1, 0.3)
            # (2) 相关性
            if np.std(ft) > 0 and np.std(ft1) > 0:
                r, p_r = stats.pearsonr(ft, ft1)
            else:
                r, p_r = 0.0, 1.0
            # (3) 条件：高 f_t (>=0.5) vs 低
            hi = ft >= 0.5
            if hi.sum() > 5 and (~hi).sum() > 5:
                mean_hi = ft1[hi].mean()
                mean_lo = ft1[~hi].mean()
                u_stat, p_cond = stats.mannwhitneyu(ft1[hi], ft1[~hi], alternative="greater")
            else:
                mean_hi = mean_lo = p_cond = None
            pos_res[p] = {
                "npairs": len(ft),
                "mean_f_t1": round(float(ft1.mean()), 4),
                "null_0.3": 0.3,
                "ttest_vs_0.3_p": round(float(p_mean), 4),
                "mean_f_t": round(float(ft.mean()), 4),
                "pearson_r": round(float(r), 4),
                "pearson_p": round(float(p_r), 4),
                "high_ft_windows": int(hi.sum()),
                "mean_f_t1_when_ft_high": round(float(mean_hi), 4) if mean_hi is not None else None,
                "mean_f_t1_when_ft_low": round(float(mean_lo), 4) if mean_lo is not None else None,
                "cond_mannwhitney_p": round(float(p_cond), 4) if p_cond is not None else None,
            }
        result[f"W{W}"] = pos_res

    # (4) 事后单组核对：历史上高频三元组={0,8,9}(任意顺序) 的窗口，其 f_{t+1}
    posthoc = {}
    for W in (10, 15):
        nblocks = N // W
        blocks = digits[: nblocks * W].reshape(nblocks, W, 5)
        for pi, p in enumerate(POS):
            vals = []
            for t in range(nblocks - 1):
                tr, _ = hot_triple(blocks[t, :, pi])
                if set(tr) == {0, 8, 9}:
                    f_t1 = np.isin(blocks[t + 1, :, pi], tr).mean()
                    vals.append(float(f_t1))
            posthoc[f"W{W}_{p}"] = {
                "n_matches": len(vals),
                "mean_f_t1_of_089": round(float(np.mean(vals)), 4) if vals else None,
            }
    out["hot_triple_persistence"] = result
    out["posthoc_089"] = posthoc

    with open("results/hot_digit_persistence.json", "w", encoding="utf-8") as _f:
        json.dump(
        out,
        _f,
        ensure_ascii=False,
        indent=2,
        )


    print(f"=== 热号持续性回测 (N={N}, 三元组期望频率=0.3) ===")
    for W in (10, 15):
        print(f"\n--- 窗口 W={W} ---")
        for p in POS:
            r = result[f"W{W}"][p]
            print(
                f"  {p:4s}: mean(f_t+1)={r['mean_f_t1']} (null=0.3, p={r['ttest_vs_0.3_p']}) | "
                f"corr(f_t,f_t+1)={r['pearson_r']}(p={r['pearson_p']}) | "
                f"高f_t窗口 f_t+1={r['mean_f_t1_when_ft_high']} vs 低f_t={r['mean_f_t1_when_ft_low']} (MW p={r['cond_mannwhitney_p']})"
            )
    print("\n[事后{0,8,9}核对] 仅描述性(数据窥探, 仅供参考):")
    for k, v in posthoc.items():
        if v["n_matches"]:
            print(
                f"  {k}: 命中 {v['n_matches']} 窗口, 其下一窗口 {set((0,8,9))} 频率均值={v['mean_f_t1_of_089']}"
            )
        else:
            print(f"  {k}: 历史无窗口恰好以{{0,8,9}}为高频三元组")
    print("EXIT=0")


if __name__ == "__main__":
    main()
