"""
网格单元→网格单元「变化逻辑」检验（组合特征：奇偶 / 大小）
================================================================
针对客户的明确需求：
  不要用「拉匀到每个数字」的边际检验（会把局部细微波拉斯稀释掉），
  而是用 上 N 期 数据网格单元 → 下 N 期 网格单元，看它们的变化逻辑。

检验对象（组合特征，每个窗口聚合）：
  - 奇偶：窗口内奇数占比 / 偶数占比
  - 大小：窗口内大数(5-9)占比 / 小数(0-4)占比

「变化逻辑」= 相邻网格单元之间是否存在系统性关系：
  - 动量(momentum)：上一窗口奇偶偏态 → 下一窗口同向偏态
  - 均值回归(reversion)：上一窗口偏态 → 下一窗口反向偏态
  - 独立(independent)：下一窗口与上一窗口无关（i.i.d.）

方法（严格，防数据窥探）：
  1. 非重叠窗口 W∈{10,15,20}；每窗口算奇偶率 big率（逐位置 + 全5位聚合）
  2. t→t+1 相关：pearsonr(率_t, 率_{t+1})
  3. 2×2 列联：上一窗口「偏态?」× 下一窗口「偏态?」 → chi2 + 条件概率
  4. 规则准确度：动量规则 / 回归规则 vs 0.5 基线（二项检验）
  5. 全部 p 值 → FDR-BH 多重校正
"""

import json

import numpy as np
import pandas as pd
from scipy import stats
from statsmodels.stats.multitest import multipletests

RNG = np.random.default_rng(20260815)
POS = ["wan", "qian", "bai", "shi", "ge"]
W_LIST = [10, 15, 20]
P = 0.5  # 奇偶/大小 的理论基线


def build_windows(digits, W):
    """返回 (n_win, W, 5) 的非重叠窗口数字数组（整除截断）"""
    n = (len(digits) // W) * W
    return digits[:n].reshape(n // W, W, 5)


def analyze():
    df = pd.read_csv("data/processed/pl5_processed.csv", encoding="utf-8")
    digits = df[POS].to_numpy(dtype=int)
    out = {
        "meta": {
            "n": len(digits),
            "latest_period": int(df["period"].iloc[-1]),
            "W_list": W_LIST,
            "features": ["odd", "big"],
        },
        "results": {},
    }
    pvals = []  # (W, pos, feature, test, p)
    detail = {}

    for W in W_LIST:
        win = build_windows(digits, W)  # (n_win, W, 5)
        odd = (win % 2 == 1).astype(float)  # 奇=1
        big = (win >= 5).astype(float)  # 大=1
        # 每窗口率：逐位置 (n_win,5) 与 全位置聚合 (n_win,)
        odd_rate_pos = odd.mean(axis=1)  # (n_win,5)
        big_rate_pos = big.mean(axis=1)
        odd_rate_all = odd.reshape(win.shape[0], -1).mean(axis=1)
        big_rate_all = big.reshape(win.shape[0], -1).mean(axis=1)

        targets = list(POS) + ["ALL"]
        detail[W] = {}
        for ti, tname in enumerate(targets):
            orate = odd_rate_all if tname == "ALL" else odd_rate_pos[:, ti]
            brate = big_rate_all if tname == "ALL" else big_rate_pos[:, ti]
            detail[W][tname] = {}

            for feat, rate in (("odd", orate), ("big", brate)):
                n = len(rate)
                rt = rate[:-1]
                rn = rate[1:]
                # 1) 相关性
                r, rp = stats.pearsonr(rt, rn)
                # 2) 偏态二值（>0.5 为偏态窗口）
                heavy_t = rt > 0.5
                heavy_n = rn > 0.5
                # 条件概率
                ht = heavy_t.sum()
                hn_given_ht = heavy_n[heavy_t].sum() if ht else 0
                hn_given_not = heavy_n[~heavy_t].sum()
                notht = (~heavy_t).sum()
                p_next_given_ht = hn_given_ht / ht if ht else np.nan
                p_next_given_not = hn_given_not / notht if notht else np.nan
                marginal_next = heavy_n.mean()
                # 2x2 chi2
                a, b = hn_given_ht, ht - hn_given_ht
                c, d = hn_given_not, notht - hn_given_not
                table = np.array([[a, b], [c, d]])
                if table.min() >= 0:
                    chi2, cp, _, _ = stats.chi2_contingency(table, correction=True)
                else:
                    chi2, cp = np.nan, np.nan
                # 3) 规则准确度（二项检验 vs 0.5 基线）
                persistence_acc = float((heavy_t == heavy_n).mean())
                reversion_acc = float((heavy_t != heavy_n).mean())
                kp = int(round(persistence_acc * (n - 1)))
                kr = int(round(reversion_acc * (n - 1)))
                p_pers = float(stats.binomtest(kp, n - 1, 0.5).pvalue)
                p_rev = float(stats.binomtest(kr, n - 1, 0.5).pvalue)
                # 记录
                detail[W][tname][feat] = {
                    "n_windows": int(n),
                    "n_transitions": int(n - 1),
                    "corr_r": float(r),
                    "corr_p": float(rp),
                    "marginal_next_heavy": float(marginal_next),
                    "P(next_heavy|prev_heavy)": float(p_next_given_ht),
                    "P(next_heavy|prev_not)": float(p_next_given_not),
                    "delta": float(
                        (p_next_given_ht - p_next_given_not) if (ht and notht) else np.nan
                    ),
                    "chi2": float(chi2) if not np.isnan(chi2) else None,
                    "chi2_p": float(cp) if not np.isnan(cp) else None,
                    "persistence_acc": float(persistence_acc),
                    "persistence_p": float(p_pers),
                    "reversion_acc": float(reversion_acc),
                    "reversion_p": float(p_rev),
                    "logic": _classify(p_next_given_ht, p_next_given_not, marginal_next),
                }
                pvals.append((W, tname, feat, "corr", float(rp)))
                pvals.append((W, tname, feat, "chi2", float(cp) if not np.isnan(cp) else 1.0))
                pvals.append((W, tname, feat, "persistence", float(p_pers)))
                pvals.append((W, tname, feat, "reversion", float(p_rev)))

        out["results"][W] = detail[W]

    # FDR-BH
    pv = np.array([x[4] for x in pvals])
    mask = ~np.isnan(pv)
    rej, padj, _, _ = multipletests(pv[mask], method="fdr_bh", alpha=0.05)
    adj = np.full(len(pv), np.nan)
    adj[mask] = padj
    sig = int((adj < 0.05).sum())
    out["fdr"] = {
        "n_tests": len(pv),
        "n_significant": sig,
        "all_padj": [float(x) for x in adj],
        "tests": [
            {"W": w, "pos": p_, "feat": f_, "test": t_, "raw_p": float(pp), "padj": float(a_)}
            for (w, p_, f_, t_, pp), a_ in zip(pvals, adj)
        ],
    }
    with open("results/grid_transition_parity.json", "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)
    # 控制台摘要
    print(f"W={W_LIST}  总检验数={len(pv)}  FDR显著={sig}  raw_p_min={np.nanmin(pv):.4f}")
    for W in W_LIST:
        for tname in ["wan", "ALL"]:
            for feat in ["odd", "big"]:
                d = out["results"][W][tname][feat]
                print(
                    f"  W={W} {tname:4s} {feat:4s} corr={d['corr_r']:+.3f}(p={d['corr_p']:.2f}) "
                    f"P(next|prev)={d['P(next_heavy|prev_heavy)']:.3f} "
                    f"P(next|not)={d['P(next_heavy|prev_not)']:.3f} "
                    f"mom_acc={d['persistence_acc']:.3f} rev_acc={d['reversion_acc']:.3f} "
                    f"逻辑={d['logic']}"
                )
    return out


def _classify(p_ht, p_not, marg):
    if np.isnan(p_ht) or np.isnan(p_not):
        return "insufficient"
    if p_ht > p_not + 0.04:
        return "momentum(动量: 同向持续)"
    if p_ht < p_not - 0.04:
        return "reversion(均值回归: 反向)"
    return "independent(独立: i.i.d.)"


if __name__ == "__main__":
    analyze()
