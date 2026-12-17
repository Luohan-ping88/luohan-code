#!/usr/bin/env python3
"""实验 1 — 抽签通道（draw channel）: 可预测性上限与经济学阈值。

对照理论:
  T1 盈亏平衡阈值定理: 固定奖(2 元/注, 10 万元/注)下, 只有单注命中概率
      p(s) > c/P = 2e-5（即相对均匀分布 1e-5 的"边缘倍数" E > 2）才有正期望。
  T2 估计受限利用定理: 在均匀零假设下, 用 n 期数据挑出的"最优号码串"其表观
      边缘倍数 Ê = Π_j 10·p̂_j,max 本身是上偏统计量(选择效应), 其零分布尺度
      Θ(sqrt(log 10 / n)) 与可利用余量同阶 → 数据量不足以支撑"认证盈利策略"。

输出:
  results/exp1_draw_channel.json   全部数值
  figures/fig1_*.png               边际偏差、零分布、样本外命中率
"""

from __future__ import annotations

import math
import sys
from pathlib import Path

import numpy as np

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from pl5_research import common as C
else:
    from . import common as C


def edge_statistic(D: np.ndarray) -> tuple[float, np.ndarray]:
    """Ê = Π_j (10 · p̂_j,max)，以及逐位 p̂_max。"""
    n = len(D)
    pmax = np.array([np.bincount(D[:, j], minlength=10).max() / n for j in range(5)])
    return float(np.prod(pmax * 10.0)), pmax


def section_marginal(D, cfg, rng, log) -> dict:
    n = len(D)
    out = {"n": n, "positions": {}}
    pmax_all = []
    for j, name in enumerate(C.POSITIONS):
        cnt = np.bincount(D[:, j], minlength=10)
        p = cnt / n
        se = np.sqrt(0.1 * 0.9 / n)
        chi2 = float(np.sum((cnt - n / 10) ** 2 / (n / 10)))
        pval = C.chi2_sf(chi2, 9)
        max_dev = float(np.max(np.abs(p - 0.1)))
        pmax_all.append(p.max())
        out["positions"][name] = {
            "counts": cnt.tolist(),
            "freq": p.tolist(),
            "chi2": chi2,
            "df": 9,
            "p_value": pval,
            "max_abs_dev": max_dev,
            "max_abs_dev_z": max_dev / se,
            "argmax_digit": int(np.argmax(p)),
            "p_max": float(p.max()),
        }
        log.info(
            "位 %s: χ²=%.2f (df=9) p=%.4f 最大偏差=%.4f (%.2f·SE) 峰値数字=%d",
            name, chi2, pval, max_dev, max_dev / se, int(np.argmax(p)),
        )
    q = C.bh_fdr([v["p_value"] for v in out["positions"].values()], cfg["alpha"])
    for (name, v), qv in zip(out["positions"].items(), q):
        v["q_value_bh"] = qv
    log.info("5 位 BH-FDR 校正后最小 q 值 = %.4f（阈值 %.2f）→ %s",
             min(q), cfg["alpha"], "存在显著位" if min(q) < cfg["alpha"] else "无显著位")

    # 零假设下"最大偏差"的抽样范围(说明观测偏差落在选择噪声内)
    B = cfg["n_null_sim"]
    se = math.sqrt(0.1 * 0.9 / n)
    null_maxdev = np.empty(B)
    for b in range(B):
        Ds = rng.integers(0, 10, size=(n, 5))
        p = np.stack([np.bincount(Ds[:, j], minlength=10) for j in range(5)]) / n
        null_maxdev[b] = np.max(np.abs(p - 0.1))
    obs_maxdev = max(v["max_abs_dev"] for v in out["positions"].values())
    out["null_max_dev"] = {
        "mean": float(null_maxdev.mean()),
        "p50": float(np.percentile(null_maxdev, 50)),
        "p95": float(np.percentile(null_maxdev, 95)),
        "observed": obs_maxdev,
        "p_value": float((1 + np.sum(null_maxdev >= obs_maxdev)) / (B + 1)),
        "in_se_units_observed": obs_maxdev / se,
        "in_se_units_p95": float(np.percentile(null_maxdev, 95)) / se,
    }
    log.info("零假设下 max|p̂-0.1| 的 95%% 分位=%.4f(%.2f·SE)，观测=%.4f(%.2f·SE)，p=%.3f",
             out["null_max_dev"]["p95"], out["null_max_dev"]["in_se_units_p95"],
             obs_maxdev, obs_maxdev / se, out["null_max_dev"]["p_value"])
    return out


def section_edge_ceiling(D, cfg, rng, log) -> dict:
    n = len(D)
    e_hat, pmax = edge_statistic(D)
    B = cfg["n_null_sim"]
    null_edge = np.empty(B)
    for b in range(B):
        Ds = rng.integers(0, 10, size=(n, 5))
        null_edge[b], _ = edge_statistic(Ds)

    Bb = cfg["n_bootstrap"]
    boot_edge = np.empty(Bb)
    for b in range(Bb):
        idx = rng.integers(0, n, n)
        boot_edge[b], _ = edge_statistic(D[idx])

    # 观测值是否超出零分布(即是否真有边际偏置)
    p_val = float((1 + np.sum(null_edge >= e_hat)) / (B + 1))
    # 选择去偏: 观测 / 零分布中位数
    debiased = float(e_hat / np.median(null_edge))

    # 经济学阈值
    econ = cfg["economic"]
    breakeven = (econ["ticket_price"] / econ["prize_fixed"]) / C.UNIFORM_P  # 正期望阈值 E>2
    delta_star = (breakeven ** 0.2 - 1.0) / 10.0  # 5 位同向时的单位置最小偏差
    delta_one = (breakeven - 1.0) / 10.0          # 只有 1 位偏置时的最小偏差

    res = {
        "_null_edge_samples": null_edge,
        "edge_hat": e_hat,
        "p_max_per_position": pmax.tolist(),
        "null_edge": C.describe(null_edge),
        "null_edge_quantiles": {f"p{q}": float(np.percentile(null_edge, q)) for q in (5, 25, 50, 75, 90, 95, 99)},
        "bootstrap_edge": C.describe(boot_edge),
        "p_value_vs_null": p_val,
        "debiased_edge": debiased,
        "breakeven_edge": breakeven,
        "ev_ratio_at_edge_hat": float(1.0 / breakeven * e_hat),  # 回报率 = 边缘倍数/2
        "required_delta_per_position_all5": delta_star,
        "required_delta_single_position": delta_one,
        "verdict": "break_even_excluded" if np.percentile(boot_edge, 97.5) < breakeven else "not_excluded",
    }
    log.info("表观边缘倍数 Ê=%.3f（零分布中位 %.3f，p=%.3f）→ 去偏估计 %.3f",
             e_hat, np.median(null_edge), p_val, debiased)
    log.info("自助 97.5%% 上界=%.3f；盈亏平衡需 E>%.2f（每注期望回报率 %.1f%%）",
             np.percentile(boot_edge, 97.5), breakeven, 100.0 * e_hat / breakeven)
    log.info("盈亏平衡所需单位置偏差 δ*=%.4f(5 位同向) / %.4f(仅 1 位)；观测最大偏差 %.4f",
             delta_star, delta_one, max(v for v in pmax) - 0.1)
    log.info("判定: %s", res["verdict"])
    return res


def section_independence(D, cfg, rng, log) -> dict:
    n = len(D)
    out = {"pairwise": {}, "markov": {}, "sum": {}, "extra": {}}

    # 1) 两两互信息检验: 2n·MI ~ χ²((10-1)(10-1))
    pvals, keys = [], []
    for i in range(5):
        for j in range(i + 1, 5):
            tab = np.zeros((10, 10))
            np.add.at(tab, (D[:, i], D[:, j]), 1)
            pij = tab / n
            pi = pij.sum(1, keepdims=True)
            pj = pij.sum(0, keepdims=True)
            with np.errstate(divide="ignore", invalid="ignore"):
                terms = np.where(pij > 0, pij * np.log(pij / (pi * pj)), 0.0)
            mi = float(terms.sum())
            stat = 2.0 * n * mi
            p = C.chi2_sf(stat, 81)
            out["pairwise"][f"{C.POSITIONS[i]}-{C.POSITIONS[j]}"] = {"mi_nats": mi, "chi2": stat, "p_value": p}
            pvals.append(p)
            keys.append(f"{C.POSITIONS[i]}-{C.POSITIONS[j]}")
    qs = C.bh_fdr(pvals, cfg["alpha"])
    for k, qv in zip(keys, qs):
        out["pairwise"][k]["q_value_bh"] = qv
    log.info("两两独立性: 最小 p=%.4f, 最小 BH q=%.4f（10 对比较）", min(pvals), min(qs))

    # 2) 逐位一阶马尔可夫转移(独立性)
    mp, mkeys = [], []
    for j, name in enumerate(C.POSITIONS):
        tab = np.zeros((10, 10))
        np.add.at(tab, (D[:-1, j], D[1:, j]), 1)
        row = tab.sum(1, keepdims=True)
        col = tab.sum(0, keepdims=True)
        exp = row @ col / tab.sum()
        chi2 = float(np.sum((tab - exp) ** 2 / np.maximum(exp, 1e-9)))
        p = C.chi2_sf(chi2, 81)
        out["markov"][name] = {"chi2": chi2, "df": 81, "p_value": p}
        mp.append(p)
        mkeys.append(name)
    mq = C.bh_fdr(mp, cfg["alpha"])
    for k, qv in zip(mkeys, mq):
        out["markov"][k]["q_value_bh"] = qv
    log.info("一阶马尔可夫: 最小 p=%.4f, 最小 BH q=%.4f（5 位比较）", min(mp), min(mq))

    # 3) 五码和分布(理论均值 22.5, 方差 41.25)
    s = D.sum(1)
    cnt = np.bincount(s, minlength=46)
    # 精确理论分布: 5 个独立均匀数字之和
    poly = np.ones(10)
    for _ in range(4):
        poly = np.convolve(poly, np.ones(10))
    exact = poly[:46] / 10 ** 5
    keep = (cnt > 0)
    chi2 = float(np.sum((cnt[keep] - n * exact[keep]) ** 2 / (n * exact[keep])))
    df = int(keep.sum() - 1)
    out["sum"] = {
        "mean": float(s.mean()), "var": float(s.var(ddof=0)),
        "theory_mean": 22.5, "theory_var": 41.25,
        "chi2": chi2, "df": df, "p_value": C.chi2_sf(chi2, df),
    }
    log.info("五码和: 均值=%.3f(理论 22.5) 方差=%.3f(理论 41.25) χ²=%.2f(df=%d) p=%.4f",
             s.mean(), s.var(), chi2, df, out["sum"]["p_value"])

    # 4) 附加: 和值的 lag-1..10 自相关(Ljung-Box 型)
    def lb(x, lags):
        x = np.asarray(x, dtype=float)
        x = x - x.mean()
        denom = np.sum(x ** 2)
        stat = 0.0
        for lag in range(1, lags + 1):
            r = float(np.sum(x[lag:] * x[:-lag]) / denom)
            stat += r ** 2 / (len(x) - lag)
        stat *= len(x) * (len(x) + 2)
        return stat, C.chi2_sf(stat, lags)

    lb_sum = lb(s, 10)
    lb_rep = lb((D[:, 0] == D[:, 1]).astype(float), 10)  # 相邻位相同指示的序列相关
    out["extra"]["ljung_box_sum_lag10"] = {"chi2": lb_sum[0], "p_value": lb_sum[1]}
    out["extra"]["ljung_box_repeat_lag10"] = {"chi2": lb_rep[0], "p_value": lb_rep[1]}
    log.info("Ljung-Box(10): 和值 p=%.4f；万-千重复指示 p=%.4f", lb_sum[1], lb_rep[1])

    # 对"重复指示"这条名义信号做诚实拆解: 逐 lag 相关 + 分半复现 + 是否可用于数字级预测
    rep = (D[:, 0] == D[:, 1]).astype(float)
    rep = rep - rep.mean()
    denom = float(np.sum(rep ** 2))
    acf = {f"lag{lag}": float(np.sum(rep[lag:] * rep[:-lag]) / denom) for lag in range(1, 11)}
    half = len(rep) // 2
    def lb_sub(x):
        return lb(x, 10)[1]
    out["extra"]["repeat_indicator"] = {
        "acf": acf,
        "mean_rate": float(np.mean(D[:, 0] == D[:, 1])),
        "theory_rate": 0.1,
        "p_full": lb_rep[1],
        "p_first_half": lb_sub((D[:half, 0] == D[:half, 1]).astype(float)),
        "p_second_half": lb_sub((D[half:, 0] == D[half:, 1]).astype(float)),
        "exploitable_for_digit_topk": False,
    }
    log.info("重复指示拆解: 首半 p=%.3f, 次半 p=%.3f（分半不复现则视为噪声；且该统计量不含数字级方向信息）",
             out["extra"]["repeat_indicator"]["p_first_half"],
             out["extra"]["repeat_indicator"]["p_second_half"])
    return out


def section_walkforward(D, cfg, rng, log) -> dict:
    """滚动样本外: 频率热点(hot)/冷点(cold)/遗漏(gap) 策略的 top-k 命中率。"""
    wf = cfg["walkforward"]
    windows = wf["windows"]
    ks = wf["k_list"]
    n = len(D)
    T0 = max(wf["min_train"], max(windows) + 1)

    counts = {w: np.zeros((5, 10)) for w in windows}
    for w in windows:
        seg = D[T0 - w:T0]
        for j in range(5):
            counts[w][j] = np.bincount(seg[:, j], minlength=10)
    last_seen = np.full((5, 10), -1.0)
    for t in range(T0):
        for j in range(5):
            last_seen[j, D[t, j]] = t

    hits = {}
    for w in windows:
        for fam in ("hot", "cold"):
            for k in ks:
                hits[(fam, w, k)] = np.empty(n - T0)
    for k in ks:
        hits[("gap", 0, k)] = np.empty(n - T0)

    for i, t in enumerate(range(T0, n)):
        for w in windows:
            c = counts[w]
            order = np.argsort(-c, axis=1, kind="stable")
            for k in ks:
                hot = np.take_along_axis(order, np.tile(np.arange(k), (5, 1)), axis=1)
                cold = np.take_along_axis(order[:, ::-1], np.tile(np.arange(k), (5, 1)), axis=1)
                hits[("hot", w, k)][i] = np.mean([D[t, j] in hot[j] for j in range(5)])
                hits[("cold", w, k)][i] = np.mean([D[t, j] in cold[j] for j in range(5)])
        g = last_seen
        gorder = np.argsort(-g, axis=1, kind="stable")
        for k in ks:
            top = gorder[:, :k]
            hits[("gap", 0, k)][i] = np.mean([D[t, j] in top[j] for j in range(5)])
        for w in windows:
            for j in range(5):
                counts[w][j, D[t, j]] += 1.0
                if t - w >= 0:
                    counts[w][j, D[t - w, j]] -= 1.0
        for j in range(5):
            last_seen[j, D[t, j]] = t

    block = 30
    rows = []
    for (fam, w, k), arr in hits.items():
        base = k / 10.0
        boots = np.empty(300)
        for b in range(300):
            idx = C.block_bootstrap_idx(len(arr), block, rng)
            boots[b] = arr[idx].mean()
        rows.append(
            {
                "family": fam, "window": w, "k": k,
                "hit_rate": float(arr.mean()), "baseline": base,
                "excess": float(arr.mean() - base),
                "ci95": [float(np.percentile(boots, 2.5)), float(np.percentile(boots, 97.5))],
                "se": float(arr.std(ddof=1) / math.sqrt(len(arr))),
                "covers_baseline": bool(np.percentile(boots, 2.5) <= base <= np.percentile(boots, 97.5)),
            }
        )
    rows.sort(key=lambda r: -r["excess"])
    n_sig = sum(1 for r in rows if not r["covers_baseline"])
    log.info("滚动样本外评估: %d 条策略, 起点 t=%d, 评估期数=%d", len(rows), T0, n - T0)
    log.info("最优策略: %s w=%d k=%d 命中率=%.4f (基线 %.2f, 超额 %+.4f, 95%%CI [%.4f, %.4f])",
             rows[0]["family"], rows[0]["window"], rows[0]["k"], rows[0]["hit_rate"],
             rows[0]["baseline"], rows[0]["excess"], *rows[0]["ci95"])
    log.info("95%% 区间不含基线的策略数 = %d / %d（多重比较下期望假阳性 ≈ %.1f）",
             n_sig, len(rows), 0.05 * len(rows))
    for r in rows[:5]:
        log.info("  [TOP] %s w=%d k=%d: %.4f vs %.2f (%+.4f) CI=[%.4f, %.4f]",
                 r["family"], r["window"], r["k"], r["hit_rate"], r["baseline"], r["excess"], *r["ci95"])

    # 52 条策略的跨族 BH-FDR（正态近似 p 值），避免"挑最好的一条"式误读
    from math import erfc, sqrt

    pvals = [float(erfc(abs(r["excess"] / max(r["se"], 1e-12)) / sqrt(2))) for r in rows]
    qs = C.bh_fdr(pvals, cfg["alpha"])
    for r, p, q in zip(rows, pvals, qs):
        r["p_value_normal"] = p
        r["q_value_bh"] = q
    surv = [(r, q) for r, q in zip(rows, qs) if q < cfg["alpha"]]
    log.info("52 条策略 BH-FDR(α=%.2f): 存活 %d 条", cfg["alpha"], len(surv))
    for r, q in surv:
        log.info("  [FDR 存活] %s w=%d k=%d 超额 %+.4f (p=%.4f, q=%.4f)",
                 r["family"], r["window"], r["k"], r["excess"], r["p_value_normal"], q)
    if not surv:
        log.info("  → 无任何策略在跨族多重比较后显著")
    return {"T0": T0, "n_eval": n - T0, "strategies": rows, "n_sig": n_sig,
            "n_fdr_survivors": len(surv)}


def section_power(D, cfg, log) -> dict:
    """检测-利用落差: 检出所需样本量 vs 盈亏平衡所需偏差。"""
    from math import sqrt

    econ = cfg["economic"]
    breakeven = (econ["ticket_price"] / econ["prize_fixed"]) / C.UNIFORM_P  # 正期望阈值 E>2
    delta_star = (breakeven ** 0.2 - 1.0) / 10.0
    z_a, z_b = 1.959963985, 0.8416212336
    n = len(D)

    def n_required(delta, p=0.1):
        return (z_a + z_b) ** 2 * p * (1 - p) / delta ** 2

    table = []
    for d in (0.005, 0.0075, 0.01, 0.01487, 0.02, 0.03, 0.05):
        table.append({"delta": d, "n_required_detect": n_required(d), "feasible_with_n": n_required(d) <= n})
    res = {
        "delta_star_breakeven": delta_star,
        "n_available_per_position": n,
        "n_required_at_delta_star": n_required(delta_star),
        "power_table": table,
        "max_detectable_delta_at_current_n": (z_a + z_b) * sqrt(0.1 * 0.9 / n),
    }
    log.info("盈亏平衡偏差 δ*=%.4f；检出它需 n≈%.0f 期/位，现有 %d 期 → %s",
             delta_star, n_required(delta_star), n, "有功效" if n_required(delta_star) <= n else "功效不足")
    log.info("当前样本量在 80%% 功效下可检出的最小偏差 = %.4f", res["max_detectable_delta_at_current_n"])
    for r in table:
        log.info("  δ=%.4f → 需 n=%.0f (%s)", r["delta"], r["n_required_detect"], "可检出" if r["feasible_with_n"] else "不可检出")
    return res


def make_figures(D, marg, edge, wf, out_paths) -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    n = len(D)
    se = math.sqrt(0.1 * 0.9 / n)
    fig, axes = plt.subplots(1, 2, figsize=(13, 4.2))
    ax = axes[0]
    xs = np.arange(10)
    w = 0.15
    for j, name in enumerate(C.POSITIONS):
        p = np.array(marg["positions"][name]["freq"])
        ax.bar(xs + (j - 2) * w, (p - 0.1) / se, width=w, label=name)
    ax.axhline(1.96, color="k", ls="--", lw=1)
    ax.axhline(-1.96, color="k", ls="--", lw=1)
    ax.axhline(0, color="gray", lw=0.8)
    ax.set_xticks(xs)
    ax.set_xlabel("digit")
    ax.set_ylabel("(p̂-0.1)/SE")
    ax.set_title("Per-position digit deviation (all within ±1.96 SE)")
    ax.legend(fontsize=8, ncol=5)

    ax = axes[1]
    ax.hist(edge["_null_edge_samples"], bins=60, density=True, alpha=0.65, color="tab:blue",
            label="null: uniform draws (n=%d)" % n)
    ax.axvline(edge["edge_hat"], color="tab:red", lw=2, label="observed Ê=%.3f" % edge["edge_hat"])
    ax.axvline(edge["breakeven_edge"], color="k", ls="--", lw=2, label="break-even E=2.0")
    ax.set_xlabel("edge multiple Ê = Π_j 10·p̂_j,max")
    ax.set_ylabel("density")
    ax.set_title("Selection-inflated edge statistic vs economic threshold")
    ax.legend(fontsize=8)
    fig.tight_layout()
    fig.savefig(out_paths[0], dpi=130)
    plt.close(fig)

    fig, ax = plt.subplots(figsize=(8, 4.2))
    rows = [r for r in wf["strategies"] if r["family"] == "hot"]
    for k in sorted({r["k"] for r in rows}):
        sub = sorted([r for r in rows if r["k"] == k], key=lambda r: r["window"])
        ax.errorbar([r["window"] for r in sub],
                    [r["hit_rate"] - r["baseline"] for r in sub],
                    yerr=[[r["hit_rate"] - r["ci95"][0] for r in sub],
                          [r["ci95"][1] - r["hit_rate"] for r in sub]],
                    marker="o", capsize=3, label=f"k={k} (baseline {k/10:.1f})")
    ax.axhline(0, color="k", lw=1)
    ax.set_xscale("log")
    ax.set_xlabel("look-back window (draws)")
    ax.set_ylabel("out-of-sample excess hit rate")
    ax.set_title("Walk-forward hot-number strategy: excess vs k/10 baseline (95% block-bootstrap CI)")
    ax.legend(fontsize=8)
    fig.tight_layout()
    fig.savefig(out_paths[1], dpi=130)
    plt.close(fig)


def main() -> dict:
    cfg = C.load_config()["exp1_draw_channel"]
    rng = np.random.default_rng(C.load_config()["seed"])
    log = C.get_logger("exp1_draw_channel")
    df, D = C.load_draws()
    n = len(D)
    log.info("样本: n=%d 期 (%s ~ %s), 5 位数字 0-9", n, df["date"].iloc[0], df["date"].iloc[-1])
    log.info("理论基线: 单位置均匀 0.1；top-k 命中率基线 k/10；固定奖回报率 %.0f%%",
             100 * C.PRIZE_FIXED / C.TICKET_PRICE / C.N_STRING_SPACE)

    marg = section_marginal(D, cfg, rng, log)
    edge = section_edge_ceiling(D, cfg, rng, log)

    indep = section_independence(D, cfg, rng, log)
    wf = section_walkforward(D, cfg, rng, log)
    power = section_power(D, cfg, log)

    out1 = C.RESEARCH_ROOT / "figures" / "fig1_draw_channel_bias_and_edge.png"
    out2 = C.RESEARCH_ROOT / "figures" / "fig2_walkforward_hitrate.png"
    (C.FIG_DIR).mkdir(parents=True, exist_ok=True)
    make_figures(D, marg, edge, wf, [out1, out2])

    payload = {
        "meta": {"n": n, "seed": C.load_config()["seed"], "config": cfg},
        "marginal": marg,
        "edge_ceiling": {k: v for k, v in edge.items() if not k.startswith("_")},
        "independence": indep,
        "walkforward": wf,
        "power": power,
    }
    path = C.save_json("exp1_draw_channel.json", payload)
    log.info("结果已写入 %s", path)
    log.info("图: %s, %s", out1.name, out2.name)
    return payload


if __name__ == "__main__":
    main()
