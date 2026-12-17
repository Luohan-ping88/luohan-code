#!/usr/bin/env python3
"""实验 4 — 双通道经济价值分离（T4）：固定奖 vs 池式派奖下的人群信息价值。

理论要点(报告 §3.4):
  抽签通道: 固定奖下正期望阈值 E>2 已由 exp1 排除。
  人群通道: 奖金是否依赖中奖注数决定 q 是否具有货币价值。
    (a) 固定奖(现行 10 万元/注): 单注派奖与 W 无关 ⇒ EV 与 q 无关 ⇒ 人群信息货币价值 = 0。
    (b) 池式(parimutuel): 派奖 = min(封顶C, ρ·2N/(1+W)), W~Pois(N·1e-5·q) ⇒
        EV(q) 严格递减, 存在盈亏平衡人气 q*; 封顶会截断低人气带来的尾部收益。
  经验: 用 exp2 估计的人气场代入, 计算 q* 与"最冷门串"的 EV，检验是否存在可行套利。

数据依据: 本仓库 pl5_history.txt 的 prize 列在 2014 年 230~259 期呈浮动/封顶形态
  (200000 封顶 + 池式分享), 可作为池式派奖机制的经验锚点; 其余时期固定 10 万元。
"""

from __future__ import annotations

import itertools
import sys
from pathlib import Path

import numpy as np
from scipy import stats

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from pl5_research import common as C
else:
    from . import common as C


def poisson_pmf(lam: float, w_max: int) -> np.ndarray:
    from math import lgamma

    w = np.arange(w_max + 1)
    logp = -lam + w * np.log(max(lam, 1e-12)) - np.array([lgamma(i + 1) for i in w])
    pmf = np.exp(logp)
    return pmf / pmf.sum()


def ev_pari_mutuel(q: np.ndarray, n_tickets: float, rho: float, cap: float | None,
                   ticket_price: float = 2.0, w_max: int = 4000) -> np.ndarray:
    """单注期望回报(元)。p(win)=1e-5 与 q 无关; q 只改变同串同中注数 W。"""
    lam = n_tickets * C.UNIFORM_P
    pool = rho * ticket_price * n_tickets
    out = np.empty(len(q))
    for i, qi in enumerate(q):
        pmf = poisson_pmf(lam * qi, w_max)
        w = np.arange(len(pmf))
        payout = pool / (1.0 + w)
        if cap is not None:
            payout = np.minimum(payout, cap)
        out[i] = C.UNIFORM_P * float(np.sum(pmf * payout))
    return out


def growth_rate(q: np.ndarray, n_tickets: float, rho: float, cap: float | None, frac: float,
                rng=None, ticket_price: float = 2.0, w_max: int = 4000) -> np.ndarray:
    """每期投入财富比例 frac 的期望对数增长率（解析求和，无需蒙特卡洛）：

        g(q) = (1-p)·log(1-f) + p·Σ_w P(W=w)·log(1 - f + f·派奖(w)/票面)
    """
    lam = n_tickets * C.UNIFORM_P
    pool = rho * ticket_price * n_tickets
    out = np.empty(len(q))
    for i, qi in enumerate(q):
        pmf = poisson_pmf(lam * qi, w_max)
        w = np.arange(len(pmf))
        payout = pool / (1.0 + w)
        if cap is not None:
            payout = np.minimum(payout, cap)
        gross = payout / ticket_price
        g_win = float(np.sum(pmf * np.log(1.0 - frac + frac * gross)))
        out[i] = (1.0 - C.UNIFORM_P) * np.log(1.0 - frac) + C.UNIFORM_P * g_win
    return out


def main() -> dict:
    cfg_all = C.load_config()
    cfg = cfg_all["exp4_kelly_growth"]
    log = C.get_logger("exp4_kelly_growth")
    seed = cfg_all["seed"]
    rng = np.random.default_rng(seed)

    raw = C.load_raw()
    # ---------- A. 派奖机制的经验锚点 ----------
    floating = raw[(raw["prize"] != C.PRIZE_FIXED) & (raw["prize"] > 0) & (raw["winners"] > 0)]
    y2014 = floating[(floating["year"] == 2014)]
    log.info("派奖机制识别: 非固定奖且有中奖的期数=%d，其中 2014 年=%d 期（%s~%s）",
             len(floating), len(y2014),
             y2014["period"].iloc[0] if len(y2014) else "-", y2014["period"].iloc[-1] if len(y2014) else "-")
    sp = stats.spearmanr(y2014["prize"], y2014["winners"])
    pear = stats.pearsonr(np.log(y2014["prize"]), np.log(y2014["winners"]))
    capped = y2014[y2014["prize"] < 200000]
    sp_unc = stats.spearmanr(capped["prize"], capped["winners"])
    log.info("2014 浮动期: Spearman(prize, winners)=%.3f (p=%.4f); log-log Pearson=%.3f (p=%.4f)",
             sp.statistic, sp.pvalue, pear.statistic, pear.pvalue)
    log.info("  剔除封顶(200000)后 %d 期: Spearman=%.3f (p=%.4f) → 派奖随中奖注数下降，与池式机制一致",
             len(capped), sp_unc.statistic, sp_unc.pvalue)
    fixed = raw[(raw["prize"] == C.PRIZE_FIXED) & (raw["sales"] > 0)]
    log.info("固定奖时期: prize 取值唯一=%s（%d 期）→ 派奖与注数无关",
             fixed["prize"].unique().tolist()[:3], len(fixed))

    # ---------- B. 估计人气场 ----------
    z = np.load(C.RESULT_DIR / "crowd_model.npz", allow_pickle=True)
    q_all = z["q_all"]
    allD = np.array(list(itertools.product(range(10), repeat=5)), dtype=int)
    assert len(q_all) == len(allD)
    dec = np.percentile(q_all, np.arange(0, 101, 10))
    q_rep = [float(np.median(q_all[(q_all >= dec[i]) & (q_all <= dec[i + 1])])) for i in range(10)]
    log.info("人气场分位: p0=%.2f p10=%.2f p50=%.2f p90=%.2f p100=%.2f；E[1/q]=%.3f（均匀抽样下的池式增益上界）",
             dec[0], dec[1], dec[5], dec[9], dec[10], float(np.mean(1.0 / q_all)))

    N = cfg["n_tickets"]
    rho = cfg["return_rate"]
    lam = N * C.UNIFORM_P

    # ---------- C. 固定奖: EV 与 q 无关 ----------
    ev_fixed = C.UNIFORM_P * C.PRIZE_FIXED * np.ones(len(q_rep))
    log.info("固定奖(10万元/注, 2元/注): 单注 EV=%.4f 元（回报率 %.0f%%），与 q 无关（理论值 1.0000）",
             ev_fixed[0], 100 * ev_fixed[0] / 2.0)

    # ---------- D. 池式: EV(q) 与盈亏平衡 q* ----------
    qq = np.concatenate([np.linspace(0.2, 3.0, 120), q_rep])
    ev_nocap = ev_pari_mutuel(qq, N, rho, None)
    ev_cap = ev_pari_mutuel(qq, N, rho, 200000.0)
    # 盈亏平衡: EV=2（票面 2 元）→ 插值求 q*
    def solve_qstar(qs, evs):
        order = np.argsort(qs)
        qs, evs = qs[order], evs[order]
        idx = np.where(np.diff(np.sign(evs - 2.0)) != 0)[0]
        if len(idx) == 0:
            return None
        i = idx[0]
        return float(qs[i] + (qs[i + 1] - qs[i]) * (2.0 - evs[i]) / (evs[i + 1] - evs[i]))

    qstar_nocap = solve_qstar(qq, ev_nocap)
    qstar_cap = solve_qstar(qq, ev_cap)
    log.info("池式(N=%.0e 注, 回报率 %.1f, 期望同串注数 λ=%.0f): 无封顶盈亏平衡 q*=%.3f；封顶 20 万时 q*=%s",
             N, rho, lam, qstar_nocap if qstar_nocap else float("nan"),
             f"{qstar_cap:.3f}" if qstar_cap else "不存在(EV 始终<2 元)")
    for name, qv in [("最冷门(p0)", float(dec[0])), ("p10", float(dec[1])),
                     ("中位(p50)", float(dec[5])), ("最热门(p100)", float(dec[10]))]:
        e1 = float(ev_pari_mutuel(np.array([qv]), N, rho, None)[0])
        e2 = float(ev_pari_mutuel(np.array([qv]), N, rho, 200000.0)[0])
        log.info("   %-10s q=%.2f: 无封顶 EV=%.3f 元 (回报 %.0f%%) | 封顶 EV=%.3f 元 (回报 %.0f%%)",
                 name, qv, e1, 100 * e1 / 2, e2, 100 * e2 / 2)

    # 池式下"随机均匀选号"的 EV(与票量加权守恒对照, 验证定理的守恒推论)
    ev_uniform = float(np.mean(ev_pari_mutuel(q_all[::37], N, rho, None)))
    log.info("均匀随机选号的池式 EV=%.3f 元（理论=ρ·2=%.1f 元）；E[1/q]=%.2f 导致高于面值回报率的错觉",
             ev_uniform, 2 * rho, float(np.mean(1.0 / q_all)))

    # ---------- E. 增长率(对数效用)随 q 单调 ----------
    frac = cfg["wealth_fraction"]
    g_nocap = growth_rate(q_rep, N, rho, None, frac)
    g_cap = growth_rate(q_rep, N, rho, 200000.0, frac)
    g_fixed = (C.UNIFORM_P * np.log(1 - frac + frac * (C.PRIZE_FIXED / 2.0))
               + (1 - C.UNIFORM_P) * np.log(1 - frac))
    log.info("增长率(f=%.2f, 每期独立 1 注):", frac)
    for i in range(len(q_rep)):
        log.info("   q=%.2f: 池式无封顶 g=%.3e | 封顶 g=%.3e | 固定奖 g=%.3e (常数,与 q 无关)",
                 q_rep[i], g_nocap[i], g_cap[i], float(g_fixed))
    # 固定奖下理论上 g 与 q 无关；这里用解析值 + 数值验证
    log.info("固定奖增长率解析式: E[log(1-f+f·X/2)] = P(win)·log(1-f+f·10^5/2)+(1-P(win))·log(1-f)，与 q 无关")

    # ---------- F. 保守判断 ----------
    verdict = {
        "qstar_parimutuel_nocap": qstar_nocap,
        "qstar_parimutuel_cap": qstar_cap,
        "q_field_min": float(q_all.min()),
        "q_field_median": float(np.median(q_all)),
        "q_field_max": float(q_all.max()),
        "best_case_EV_nocap": float(ev_nocap.max()),
        "best_case_EV_cap": float(ev_cap.max()),
        "crowd_channel_has_monetary_value": bool(qstar_nocap is not None and q_all.min() < qstar_nocap),
    }
    log.info("判定: 现行固定奖下人群信息货币价值=0；池式(无封顶)需 q<%.2f 才正期望, 而估计的最冷门串 q=%.2f → %s",
             qstar_nocap if qstar_nocap else float("nan"), q_all.min(),
             "存在边际机会" if verdict["crowd_channel_has_monetary_value"] else "处于临界/无稳健套利")

    payload = {
        "meta": {"seed": seed, "config": cfg, "q_source": "results/crowd_model.npz (exp2 M3_full, t_index=0)"},
        "payout_regime": {
            "n_floating_prize": int(len(floating)),
            "y2014_periods": [str(y2014["period"].iloc[0]), str(y2014["period"].iloc[-1])] if len(y2014) else [],
            "spearman_2014": [float(sp.statistic), float(sp.pvalue)],
            "spearman_2014_uncapped": [float(sp_unc.statistic), float(sp_unc.pvalue)],
            "n_uncapped": int(len(capped)),
            "fixed_prize_unique": int(fixed["prize"].nunique()),
        },
        "economics": {
            "n_tickets": N, "return_rate": rho, "expected_cowinners_lambda": lam,
            "ev_fixed_prize_yuan": float(ev_fixed[0]),
            "ev_pari_nocap_curve": {"q": qq.tolist(), "ev": ev_nocap.tolist()},
            "ev_pari_cap_curve": {"q": qq.tolist(), "ev": ev_cap.tolist()},
            "q_deciles": [float(x) for x in dec],
            "q_representatives": q_rep,
            "ev_at_representatives_nocap": [float(x) for x in ev_nocap[-len(q_rep):]],
            "ev_at_representatives_cap": [float(x) for x in ev_cap[-len(q_rep):]],
            "growth_rate_nocap": [float(x) for x in g_nocap],
            "growth_rate_cap": [float(x) for x in g_cap],
            "growth_rate_fixed": float(g_fixed),
        },
        "verdict": verdict,
    }
    path = C.save_json("exp4_kelly_growth.json", payload)
    log.info("结果已写入 %s", path)
    make_figure(qq, ev_nocap, ev_cap, q_rep, g_nocap, g_cap, dec, qstar_nocap, qstar_cap)
    return payload


def make_figure(qq, ev_nocap, ev_cap, q_rep, g_nocap, g_cap, dec, qstar_nocap, qstar_cap) -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig, axes = plt.subplots(1, 2, figsize=(12.5, 4.3))
    ax = axes[0]
    ax.plot(qq, ev_nocap, label="parimutuel, no cap", color="tab:blue")
    ax.plot(qq, ev_cap, label="parimutuel, cap=200k", color="tab:orange")
    ax.axhline(2.0, color="k", ls="--", lw=1.5, label="break-even (2 CNY ticket)")
    if qstar_nocap:
        ax.axvline(qstar_nocap, color="tab:blue", ls=":", lw=1.2, label="q*=%.2f (no cap)" % qstar_nocap)
    if qstar_cap:
        ax.axvline(qstar_cap, color="tab:orange", ls=":", lw=1.2, label="q*=%.2f (cap)" % qstar_cap)
    ax.axvspan(dec[0], dec[-1], color="gray", alpha=0.12, label="estimated q field range")
    ax.set_xlabel("crowd popularity q (1 = uniform popularity)")
    ax.set_ylabel("expected value per 2-CNY ticket (CNY)")
    ax.set_title("Crowd channel: EV vs popularity (rho=0.5, N=1e7)")
    ax.legend(fontsize=7)
    ax.set_ylim(0, 3.2)

    ax = axes[1]
    ax.plot(q_rep, g_nocap, "o-", label="parimutuel, no cap", color="tab:blue")
    ax.plot(q_rep, g_cap, "s-", label="parimutuel, cap=200k", color="tab:orange")
    ax.axhline(0, color="k", lw=1)
    ax.set_xlabel("crowd popularity q (decile representatives)")
    ax.set_ylabel("E[log growth] per draw (f=1%)")
    ax.set_title("Log-growth vs popularity: unpopular numbers grow faster")
    ax.legend(fontsize=8)
    fig.tight_layout()
    out = C.FIG_DIR / "fig5_crowd_economics.png"
    fig.savefig(out, dpi=130)
    plt.close(fig)


if __name__ == "__main__":
    main()
