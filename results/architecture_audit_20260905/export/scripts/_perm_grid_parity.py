# -*- coding: utf-8 -*-
"""置换零分布：验证 grid_transition_parity 的 FDR 显著数是否超随机期望。
打乱「窗口顺序」（保留窗口内部结构，破坏窗口间链接）→ 重跑 144 检验。
"""

import json

import numpy as np
import pandas as pd
from scipy import stats
from statsmodels.stats.multitest import multipletests

RNG = np.random.default_rng(20260815)
POS = ["wan", "qian", "bai", "shi", "ge"]
W_LIST = [10, 15, 20]


def build_rates(digits, W):
    n = (len(digits) // W) * W
    win = digits[:n].reshape(n // W, W, 5)
    odd = (win % 2 == 1).astype(float)
    big = (win >= 5).astype(float)
    odd_pos = odd.mean(axis=1)
    big_pos = big.mean(axis=1)
    odd_all = odd.reshape(win.shape[0], -1).mean(axis=1)
    big_all = big.reshape(win.shape[0], -1).mean(axis=1)
    return {"odd": list(odd_pos.T) + [odd_all], "big": list(big_pos.T) + [big_all]}


def run_one(rates_by_W):
    pvals = []
    targets = list(POS) + ["ALL"]
    for W in W_LIST:
        rates = rates_by_W[W]
        for ti, tname in enumerate(targets):
            for feat in ["odd", "big"]:
                rate = rates[feat][ti]
                rt, rn = rate[:-1], rate[1:]
                r, rp = stats.pearsonr(rt, rn)
                heavy_t = rt > 0.5
                heavy_n = rn > 0.5
                pers = float((heavy_t == heavy_n).mean())
                rev = float((heavy_t != heavy_n).mean())
                kp = int(round(pers * (len(rt))))
                kr = int(round(rev * (len(rt))))
                pp = float(stats.binomtest(kp, len(rt), 0.5).pvalue)
                pr = float(stats.binomtest(kr, len(rt), 0.5).pvalue)
                pvals += [float(rp), 1.0, pp, pr]  # chi2 设为 1.0（置换下忽略，主看 corr+pers+rev）
    pvals = np.array(pvals)
    mask = ~np.isnan(pvals)
    rej, padj, _, _ = multipletests(pvals[mask], method="fdr_bh", alpha=0.05)
    adj = np.full(len(pvals), np.nan)
    adj[mask] = padj
    return int((adj < 0.05).sum()), float(np.nanmin(pvals))


def main():
    df = pd.read_csv("data/processed/pl5_processed.csv", encoding="utf-8")
    digits = df[POS].to_numpy(dtype=int)
    # 基准（真实窗口顺序）
    base_rates = {W: build_rates(digits, W) for W in W_LIST}
    base_sig, base_minp = run_one({W: base_rates[W] for W in W_LIST})
    print(f"真实顺序: FDR显著={base_sig}  min_p={base_minp:.4f}")

    N_PERM = 200
    sig_counts, min_ps = [], []
    for it in range(N_PERM):
        perm_rates = {}
        for W in W_LIST:
            perm_rates[W] = {}
            for feat in ["odd", "big"]:
                perm_rates[W][feat] = []
                for ti in range(len(base_rates[W][feat])):
                    arr = base_rates[W][feat][ti].copy()
                    RNG.shuffle(arr)  # 打乱窗口顺序
                    perm_rates[W][feat].append(arr)
        s, m = run_one({W: perm_rates[W] for W in W_LIST})
        sig_counts.append(s)
        min_ps.append(m)
    sig_counts = np.array(sig_counts)
    min_ps = np.array(min_ps)
    frac_sig = (sig_counts >= base_sig).mean()
    frac_minp = (min_ps <= base_minp).mean()
    print(
        f"置换 N={N_PERM}: FDR显著分布 mean={sig_counts.mean():.1f} max={sig_counts.max()} "
        f"P(≥真实{base_sig})={frac_sig:.3f}  P(min_p≤{base_minp:.4f})={frac_minp:.3f}"
    )
    out = {
        "base_sig": base_sig,
        "base_minp": base_minp,
        "perm_mean_sig": float(sig_counts.mean()),
        "perm_max_sig": int(sig_counts.max()),
        "frac_sig_ge_base": float(frac_sig),
        "frac_minp_le_base": float(frac_minp),
    }
    with open("results/grid_transition_perm.json", "w", encoding="utf-8") as _f:
        json.dump(
        out,
        _f,
        ensure_ascii=False,
        indent=2,
        )



if __name__ == "__main__":
    main()
