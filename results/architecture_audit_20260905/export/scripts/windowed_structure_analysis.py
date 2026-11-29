# -*- coding: utf-8 -*-
"""
窗口化结构分析：把 7691 期切成 10/15 期网格，检验局部是否存在全局分析掩盖的真实结构。

三层设计：
  A. 描述层：最近 10/15 期每位置逐期数字 + 变化指标（直接回答用户问题）
  B. 正式检验层：非重叠区块卡方均匀性检验 × 5 位置 → FDR-BH 多重校正（防假阳性）
  C. 决定性 OOS 层：第 t 窗口局部经验分布 → 样本外预测第 t+1 窗口
       - 命中率 vs 0.1 基线（二项检验）
       - 交叉熵超额 NLL（Wilcoxon 符号秩，H1: 局部更优）
所有检验默认 alpha=0.05；FDR 校正后才算"真信号"。
"""

import json

import numpy as np
import pandas as pd
from scipy import stats

POS = ["wan", "qian", "bai", "shi", "ge"]
ALPHA = 0.05
SMOOTH = 0.5  # Laplace 平滑，避免局部模型出现 0 概率


def bh_correct(pvals, alpha=ALPHA):
    """Benjamini-Hochberg FDR 校正，返回与输入对齐的显著掩码。"""
    p = np.asarray(pvals, dtype=float)
    m = len(p)
    order = np.argsort(p)
    ranked = p[order]
    # 找最大的 k 使 p_(k) <= k/m * alpha
    k = 0
    for i in range(1, m + 1):
        if ranked[i - 1] <= alpha * i / m:
            k = i
    sig_sorted = np.zeros(m, dtype=bool)
    sig_sorted[:k] = True
    sig = np.zeros(m, dtype=bool)
    sig[order] = sig_sorted
    return sig


def block_chi2(counts, W):
    """对单块(长度W)的 10 类计数做均匀性卡方，返回 (chi2, p)。"""
    expected = W / 10.0
    chi2 = np.sum((counts - expected) ** 2 / expected)
    p = stats.chi2.sf(chi2, df=9)
    return float(chi2), float(p)


def describe_window(seq, label):
    """对某个位置的窗口序列计算变化指标。"""
    seq = list(map(int, seq))
    n = len(seq)
    distinct = len(set(seq))
    repeats = sum(1 for i in range(1, n) if seq[i] == seq[i - 1])
    # 最大游程
    run = mx = 1
    for i in range(1, n):
        if seq[i] == seq[i - 1]:
            run += 1
            mx = max(mx, run)
        else:
            run = 1
    move = sum(abs(seq[i] - seq[i - 1]) for i in range(1, n)) / max(1, n - 1)
    chi2, p = block_chi2(np.bincount(np.array(seq), minlength=10), n)
    return {
        "label": label,
        "n": n,
        "seq": seq,
        "distinct": distinct,
        "repeats": repeats,
        "max_run": mx,
        "mean_abs_step": round(move, 3),
        "chi2": round(chi2, 2),
        "p_uniform": round(p, 4),
    }


def main():
    df = pd.read_csv("data/processed/pl5_processed.csv", encoding="utf-8")
    N = len(df)
    digits = df[POS].to_numpy(dtype=int)  # (N,5)

    out = {"N": N, "alpha": ALPHA}

    # ───────── A. 描述层：最近 10/15 期 ─────────
    desc = {}
    for W in (10, 15):
        tail = digits[-W:]
        desc[f"last_{W}"] = {
            p: describe_window(tail[:, i], f"末{W}期·{p}") for i, p in enumerate(POS)
        }
    out["descriptive"] = desc

    # ───────── B. 正式检验层：非重叠区块卡方 + FDR ─────────
    block_tests = {}
    for W in (10, 15):
        nblocks = N // W
        trimmed = N - nblocks * W  # 末尾不足一块的丢弃
        blocks = digits[: nblocks * W].reshape(nblocks, W, 5)
        p_all = []
        chi_all = []
        for b in range(nblocks):
            for pi in range(5):
                c = np.bincount(blocks[b, :, pi], minlength=10)
                chi2, p = block_chi2(c, W)
                p_all.append(p)
                chi_all.append(chi2)
        p_all = np.array(p_all)
        chi_all = np.array(chi_all)
        sig = bh_correct(p_all)
        block_tests[f"W{W}"] = {
            "nblocks": nblocks,
            "ntests": len(p_all),
            "raw_p_lt_005": int((p_all < 0.05).sum()),
            "raw_p_lt_005_rate": round(float((p_all < 0.05).mean()), 4),
            "expected_false_pos": round(0.05 * len(p_all), 1),
            "fdr_survivors": int(sig.sum()),
            "min_p": round(float(p_all.min()), 6),
            "median_chi2": round(float(np.median(chi_all)), 3),
            "chi2_95pct": round(float(np.percentile(chi_all, 95)), 3),
            "chi2_theory_95": round(float(stats.chi2.ppf(0.95, 9)), 2),
        }
    out["block_chi2_fdr"] = block_tests

    # ───────── C. 决定性 OOS 层：局部模型预测下一窗口 ─────────
    oos = {}
    for W in (10, 15):
        nblocks = N // W
        blocks = digits[: nblocks * W].reshape(nblocks, W, 5)
        # 逐位置：用 block t 的平滑经验分布预测 block t+1
        hit_counts = []  # 局部 top1 命中 t+1 的次数
        expected_hits = []  # 理论期望 = W*0.1
        nll_local = []  # 局部模型在 t+1 上的 NLL
        nll_unif = W * (-np.log(0.1))
        nll_excess = []  # nll_local - nll_unif （负=局部更优）
        for pi in range(5):
            for t in range(nblocks - 1):
                ct = np.bincount(blocks[t, :, pi], minlength=10).astype(float)
                q = (ct + SMOOTH) / (W + 10 * SMOOTH)  # 平滑局部模型
                d_next = blocks[t + 1, :, pi]
                # 命中：t+1 中是否出现 t 的 top1 数字
                top1 = int(np.argmax(q))
                hit_counts.append(int((d_next == top1).sum()))
                expected_hits.append(W * 0.1)
                # NLL
                ll = np.sum(np.log(q[d_next] + 1e-12))
                nll_local.append(-ll)
                nll_excess.append(-ll - nll_unif)
        hit_counts = np.array(hit_counts)
        expected_hits = np.array(expected_hits)
        nll_excess = np.array(nll_excess)
        total_hits = hit_counts.sum()
        total_exp = expected_hits.sum()
        total_draws = hit_counts.size * W
        # 二项检验：命中数 vs 期望(W*0.1 每对)
        binom_p = stats.binomtest(int(total_hits), int(total_draws), 0.1).pvalue
        # Wilcoxon：nll_excess 是否系统性 < 0（局部更优）
        w_stat, w_p = stats.wilcoxon(nll_excess, alternative="less")
        oos[f"W{W}"] = {
            "npairs_x_pos": len(hit_counts),
            "total_draws": int(total_draws),
            "local_top1_hits": int(total_hits),
            "expected_hits_01": round(float(total_exp), 1),
            "local_hit_rate": round(float(total_hits / total_draws), 4),
            "baseline_rate": 0.1,
            "binom_p_vs_01": round(float(binom_p), 6),
            "nll_excess_mean": round(float(nll_excess.mean()), 4),
            "nll_excess_median": round(float(np.median(nll_excess)), 4),
            "frac_pairs_local_better": round(float((nll_excess < 0).mean()), 4),
            "wilcoxon_p_local_better": round(float(w_p), 6),
        }
    out["oos_regime"] = oos

    # ───────── 滚动探索层：最近 60 个滚动窗口卡方(重叠,仅供参考) ─────────
    roll = {}
    for W in (10, 15):
        p_seq = []
        for s in range(0, N - W + 1):
            for pi in range(5):
                c = np.bincount(digits[s : s + W, pi], minlength=10)
                _, p = block_chi2(c, W)
                p_seq.append(p)
        p_seq = np.array(p_seq)
        roll[f"W{W}"] = {
            "n_rolling_tests": len(p_seq),
            "raw_p_lt_005_rate": round(float((p_seq < 0.05).mean()), 4),
            "expected_if_null": 0.05,
        }
    out["rolling_exploratory"] = roll

    # ───────── 结论判定 ─────────
    verdict = []
    for W in (10, 15):
        bt = block_tests[f"W{W}"]
        oo = oos[f"W{W}"]
        verdict.append(
            {
                "W": W,
                "fdr_survivors": bt["fdr_survivors"],
                "oos_binom_p": oo["binom_p_vs_01"],
                "oos_wilcoxon_p": oo["wilcoxon_p_local_better"],
                "local_hit_rate": oo["local_hit_rate"],
                "conclusion": (
                    "无系统性局部结构(OOS不可预测)"
                    if (
                        bt["fdr_survivors"] == 0
                        and oo["binom_p_vs_01"] >= ALPHA
                        and oo["wilcoxon_p_local_better"] >= ALPHA
                    )
                    else "发现疑似局部结构→需进一步验证"
                ),
            }
        )
    out["verdict"] = verdict

    with open("results/windowed_structure_analysis.json", "w", encoding="utf-8") as _f:
        json.dump(
        out,
        _f,
        ensure_ascii=False,
        indent=2,
        )


    # 控制台摘要
    print(f"=== 窗口化结构分析 (N={N}) ===")
    for W in (10, 15):
        print(f"\n--- 窗口 W={W} ---")
        bt = block_tests[f"W{W}"]
        print(
            f"[B] 非重叠区块卡方: {bt['ntests']} 检验 | 原始 p<0.05 率={bt['raw_p_lt_005_rate']} (期望≈0.05, 即 {bt['expected_false_pos']} 个) | FDR校正后存活={bt['fdr_survivors']} 个 | 最小p={bt['min_p']}"
        )
        oo = oos[f"W{W}"]
        print(
            f"[C] OOS 局部预测: 命中率={oo['local_hit_rate']} vs 基线0.1 | 二项p={oo['binom_p_vs_01']} | NLL超额均值={oo['nll_excess_mean']} | 局部更优占比={oo['frac_pairs_local_better']} | Wilcoxon p={oo['wilcoxon_p_local_better']}"
        )
        print(f"     判定: {verdict[[v['W'] for v in verdict].index(W)]['conclusion']}")
    print("\n[A] 描述层已写入 JSON (末10/15期每位置逐期数字+变化指标)")
    print("EXIT=0")


if __name__ == "__main__":
    main()
