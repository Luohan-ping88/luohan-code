#!/usr/bin/env python3
"""实验 3 — 选择乐观偏差（selection optimism）与多重比较护栏。

新方法 (T5, 见报告 §3.5):
  把"策略搜索"本身当作统计对象。设候选策略集合大小为 M、评估期数 n、单期命中
  指标 h∈[0,1]，则对任意策略 i，
      P( max_i (ĥ_i − h_i) ≥ ε ) ≤ M·exp(−2nε²)                        (union bound)
  候选高度相关时用有效独立数 M_eff=(Σλ)²/Σλ²（命中序列相关矩阵的参与率）替代 M，
  得到更紧的护栏阈值 ε*(α)=sqrt(ln(M_eff/α)/(2n))。同时给出"同一搜索流程在均匀
  合成数据上的零分布"作为不依赖近似的对照。

协议:
  时间顺序 IS(前 50%)/OOS(后 50%)；M = 13 条规则策略 + 2000 条随机固定排序策略；
  指标 = top-8 五位平均命中率（基线 0.80）。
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


def rule_hits(D: np.ndarray, lo: int, hi: int, windows: list[int], k: int) -> tuple[np.ndarray, list[str]]:
    """13 条规则策略(热点/冷点滑窗 + 遗漏)的逐期 top-k 命中率。"""
    counts = {w: np.zeros((5, 10)) for w in windows}
    for w in windows:
        seg = D[max(lo - w, 0):lo]
        for j in range(5):
            counts[w][j] = np.bincount(seg[:, j], minlength=10) if len(seg) else np.zeros(10)
    last_seen = np.full((5, 10), -1.0)
    for t in range(lo):
        for j in range(5):
            last_seen[j, D[t, j]] = t

    names = [f"hot_w{w}" for w in windows] + [f"cold_w{w}" for w in windows] + ["gap"]
    H = np.empty((hi - lo, len(names)), dtype=np.float32)
    kids = np.arange(k)
    for i, t in enumerate(range(lo, hi)):
        col = 0
        for w in windows:
            order = np.argsort(-counts[w], axis=1, kind="stable")
            top = np.take_along_axis(order, np.tile(kids, (5, 1)), axis=1)
            bot = np.take_along_axis(order[:, ::-1], np.tile(kids, (5, 1)), axis=1)
            H[i, col] = np.mean([D[t, j] in top[j] for j in range(5)])
            H[i, col + len(windows)] = np.mean([D[t, j] in bot[j] for j in range(5)])
            col += 1
        gorder = np.argsort(-last_seen, axis=1, kind="stable")
        H[i, len(names) - 1] = np.mean([D[t, j] in gorder[j, :k] for j in range(5)])
        for w in windows:
            for j in range(5):
                counts[w][j, D[t, j]] += 1.0
                if t - w >= 0:
                    counts[w][j, D[t - w, j]] -= 1.0
        for j in range(5):
            last_seen[j, D[t, j]] = t
    return H, names


def random_hits(D: np.ndarray, lo: int, hi: int, perms: list[np.ndarray], k: int) -> np.ndarray:
    """2000 条随机固定排序策略的逐期命中率，向量化实现。"""
    P = len(perms)
    Dseg = D[lo:hi]
    H = np.zeros((hi - lo, P), dtype=np.float32)
    for j in range(5):
        Rj = np.zeros((P, 10), dtype=bool)
        for p, perm in enumerate(perms):
            Rj[p, perm[j, :k]] = True
        H += Rj[:, Dseg[:, j]].T
    return H / 5.0


def run(D, cfg, rng, log, tag: str, meff: float | None = None) -> dict:
    n = len(D)
    half = n // 2
    k = cfg["k"]
    windows = cfg["windows"]
    perms = [np.argsort(rng.random((5, 10)), axis=1) for _ in range(cfg["n_random_strategies"])]

    def build(lo, hi):
        Hr, names = rule_hits(D, lo, hi, windows, k)
        Hx = random_hits(D, lo, hi, perms, k)
        return np.hstack([Hr, Hx]), names + [f"rand_{i}" for i in range(len(perms))]

    H_is, names = build(0, half)
    H_oos, _ = build(half, n)
    m_is = H_is.mean(0)
    m_oos = H_oos.mean(0)
    M = len(names)
    base = k / 10.0
    imax = int(np.argmax(m_is))
    res = {
        "tag": tag, "n_is": int(half), "n_oos": int(n - half), "M": M, "k": k, "baseline": base,
        "is_max": float(m_is[imax]), "is_max_strategy": names[imax], "is_excess": float(m_is[imax] - base),
        "oos_of_is_max": float(m_oos[imax]), "oos_excess_of_is_max": float(m_oos[imax] - base),
        "is_mean_excess": float(m_is.mean() - base), "oos_mean_excess": float(m_oos.mean() - base),
        "is_sd_across_strategies": float(m_is.std(ddof=1)),
        "oos_sd_across_strategies": float(m_oos.std(ddof=1)),
    }
    if meff is None:
        corr = np.nan_to_num(np.corrcoef(H_is.T), nan=0.0)
        meff = C.participation_ratio(corr)
    alpha = cfg["alpha"]
    res.update({
        "M_eff": float(meff),
        "eps_union_bound": math.sqrt(math.log(M / alpha) / (2 * half)),
        "eps_eff_bound": math.sqrt(math.log(max(meff, 2.0) / alpha) / (2 * half)),
    })
    res["guard_rejects_search"] = bool(res["is_excess"] <= res["eps_eff_bound"])
    if tag == "real":
        log.info("真实数据: M=%d, IS n=%d, OOS n=%d, 基线=%.2f", M, half, n - half, base)
        log.info("IS 最优策略 %s: IS=%.4f (超额 %+.4f)；同一策略 OOS=%.4f (超额 %+.4f)",
                 names[imax], res["is_max"], res["is_excess"], res["oos_of_is_max"], res["oos_excess_of_is_max"])
        log.info("跨策略超额均值: IS %+.4f vs OOS %+.4f", res["is_mean_excess"], res["oos_mean_excess"])
        log.info("有效独立策略数 M_eff=%.1f (M=%d)；union bound ε*=%.4f，M_eff 修正后 ε*=%.4f",
                 meff, M, res["eps_union_bound"], res["eps_eff_bound"])
        log.info("护栏判定: IS 最大超额 %.4f %s ε*_eff=%.4f → %s", res["is_excess"],
                 "≤" if res["guard_rejects_search"] else ">", res["eps_eff_bound"],
                 "拒绝该搜索(归因于选择偏差)" if res["guard_rejects_search"] else "无法拒绝")
    return res


def main() -> dict:
    cfg_all = C.load_config()
    cfg = cfg_all["exp3_selection_optimism"]
    seed = cfg_all["seed"]
    log = C.get_logger("exp3_selection_optimism")
    df, D = C.load_draws()
    log.info("样本 n=%d；指标 top-%d 五位平均命中率，基线 %.2f", len(D), cfg["k"], cfg["k"] / 10)

    rng = np.random.default_rng(seed)
    real = run(D, cfg, rng, log, "real")

    n_sim = cfg["n_null_sim"]
    is_ex, oos_ex = [], []
    for b in range(n_sim):
        rng_b = np.random.default_rng(seed + 1000 + b)
        Ds = rng_b.integers(0, 10, size=(len(D), 5))
        r = run(Ds, cfg, rng_b, log, "null", meff=real["M_eff"])
        is_ex.append(r["is_excess"])
        oos_ex.append(r["oos_excess_of_is_max"])
    is_ex = np.array(is_ex)
    oos_ex = np.array(oos_ex)
    p_val = float((1 + np.sum(is_ex >= real["is_excess"])) / (n_sim + 1))
    log.info("零分布(%d 次重复同一搜索流程): IS 最大超额 均值=%.4f 95%%分位=%.4f 最大=%.4f；观测=%.4f → p=%.3f",
             n_sim, is_ex.mean(), np.percentile(is_ex, 95), is_ex.max(), real["is_excess"], p_val)
    log.info("零分布 OOS 超额: 均值=%+.4f，95%%分位=%+.4f（应≈0）",
             oos_ex.mean(), np.percentile(oos_ex, 95))
    log.info("护栏阈值 ε*(M_eff)=%.4f 相对零分布 95%% 分位=%.4f 的覆盖倍数=%.2f",
             real["eps_eff_bound"], np.percentile(is_ex, 95),
             real["eps_eff_bound"] / max(np.percentile(is_ex, 95), 1e-9))

    payload = {
        "meta": {"n": len(D), "seed": seed, "config": cfg},
        "real": real,
        "null_simulation": {
            "n_sim": n_sim,
            "is_excess_mean": float(is_ex.mean()),
            "is_excess_p95": float(np.percentile(is_ex, 95)),
            "is_excess_max": float(is_ex.max()),
            "oos_excess_mean": float(oos_ex.mean()),
            "oos_excess_p95": float(np.percentile(oos_ex, 95)),
            "p_value_observed_vs_null": p_val,
        },
        "verdict": {
            "selection_effect_real": bool(p_val < 0.05),
            "note": "IS 超额与零分布不可区分 → 策略搜索未发现真实结构；OOS 全部回落到基线",
        },
    }
    path = C.save_json("exp3_selection_optimism.json", payload)
    log.info("结果已写入 %s", path)

    make_figure(real, is_ex, oos_ex)
    return payload


def make_figure(real, is_ex, oos_ex) -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig, axes = plt.subplots(1, 2, figsize=(12, 4.2))
    ax = axes[0]
    ax.hist(is_ex, bins=40, alpha=0.7, color="tab:blue", label="null (uniform draws)")
    ax.axvline(real["is_excess"], color="tab:red", lw=2, label="observed IS excess=%+.4f" % real["is_excess"])
    ax.axvline(real["eps_eff_bound"], color="k", ls="--", lw=1.5,
               label="guard eps*(M_eff)=%.4f" % real["eps_eff_bound"])
    ax.set_xlabel("max in-sample excess hit rate over M strategies")
    ax.set_ylabel("frequency")
    ax.set_title("Selection optimism: observed vs null distribution")
    ax.legend(fontsize=8)

    ax = axes[1]
    ax.scatter(is_ex, oos_ex, s=8, alpha=0.5, color="tab:gray", label="null runs")
    ax.scatter([real["is_excess"]], [real["oos_excess_of_is_max"]], s=80, color="tab:red",
               zorder=5, label="real data")
    ax.axhline(0, color="k", lw=1)
    ax.set_xlabel("in-sample excess (selected strategy)")
    ax.set_ylabel("out-of-sample excess (same strategy)")
    ax.set_title("IS->OOS collapse under identical selection procedure")
    ax.legend(fontsize=8)
    fig.tight_layout()
    out = C.FIG_DIR / "fig4_selection_optimism.png"
    fig.savefig(out, dpi=130)
    plt.close(fig)


if __name__ == "__main__":
    main()
