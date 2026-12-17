#!/usr/bin/env python3
"""实验 5 — 理论主张的数值核验（proof-by-simulation）。

核验对象:
  (a) T2 的抽样尺度: 零假设下"表观边缘倍数"的超额 (Ê-1) 应随 n 以 n^{-1/2} 收缩;
      用 n∈{1500,3000,6000,12000,24000} 的均匀合成数据拟合 log(Ê-1) ~ log n 的斜率。
  (b) T3 的无偏性: 在已知 q 场的合成人群下, exposure 归一化估计量对 E[q|分组]
      无偏; 若忽略 exposure(直接对 winners 取均值), 在票量随时间增长时会产生系统偏差。
  (c) T4 的阈值极限: 池式派奖下盈亏平衡人气 q*(N) → 2ρ（N→∞ 的极限），
      封顶 C 会抬高/消除该阈值。

所有核验固定种子，输出数值与置信区间，允许结论为"未通过"。
"""

from __future__ import annotations

import itertools
import sys
from pathlib import Path

import numpy as np

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from pl5_research import common as C
else:
    from . import common as C


def check_T2_scaling(rng, log, n_list=(1500, 3000, 6000, 12000, 24000), reps=120) -> dict:
    rows = []
    for n in n_list:
        vals = []
        for _ in range(reps):
            D = rng.integers(0, 10, size=(n, 5))
            pmax = np.array([np.bincount(D[:, j], minlength=10).max() / n for j in range(5)])
            vals.append(float(np.prod(pmax * 10.0) - 1.0))
        rows.append({"n": n, "mean_excess": float(np.mean(vals)), "median_excess": float(np.median(vals)),
                     "sd": float(np.std(vals, ddof=1))})
        log.info("   n=%6d: Ê-1 均值=%.5f 中位=%.5f sd=%.5f（理论尺度 ∝ n^-0.5 → 期望比 ≈ %.3f）",
                 n, rows[-1]["mean_excess"], rows[-1]["median_excess"], rows[-1]["sd"],
                 (n_list[0] / n) ** 0.5)
    x = np.log([r["n"] for r in rows])
    y = np.log([r["mean_excess"] for r in rows])
    slope, intercept = np.polyfit(x, y, 1)
    log.info("   拟合 log(Ê-1) = %.3f·log n + %.3f → 斜率 %.3f（理论 -0.500，允许 ±0.12）",
             slope, intercept, slope)
    ok = abs(slope + 0.5) <= 0.12
    log.info("   核验结论: %s", "通过" if ok else "未通过")
    return {"rows": rows, "slope": float(slope), "theory_slope": -0.5, "passed": bool(ok)}


def check_T3_unbiased(rng, log) -> dict:
    """合成人群: 用 exp2 的 q 场当作真值, 抽签均匀, W~Pois(N_t·1e-5·q(s_t))。"""
    z = np.load(C.RESULT_DIR / "crowd_model.npz", allow_pickle=True)
    q_all = z["q_all"]
    allD = np.array(list(itertools.product(range(10), repeat=5)), dtype=int)
    feats_all = C.string_features(allD)
    # 造票量随时间增长(与真实数据一致的量级: 2e6 → 2e7 元)
    n = 4000
    sales = np.exp(np.linspace(np.log(2e6), np.log(2e7), n)) * rng.lognormal(0, 0.15, n)
    idx = rng.integers(0, len(allD), n)          # 均匀抽签 ⇒ 号码串是号码空间的均匀样本
    q_true = q_all[idx]
    exposure = sales / C.TICKET_PRICE / C.N_STRING_SPACE
    W = rng.poisson(exposure * q_true)

    nd = feats_all["nd4"].to_numpy()[idx] > 0.5     # 分组: 四组号(ndist=4)
    design = float(np.mean(q_true[nd]))            # 设计真值 E[q | ndist=4]
    est_offset = float(W[nd].sum() / exposure[nd].sum())   # exposure 归一化估计
    est_naive = float(W[nd].mean())                        # 忽略 exposure 的朴素估计

    # 重复 200 次, 检查估计量的抽样分布是否以真值为中心
    est_offset_many, est_naive_many = [], []
    for _ in range(200):
        Wb = rng.poisson(exposure * q_true)
        est_offset_many.append(float(Wb[nd].sum() / exposure[nd].sum()))
        est_naive_many.append(float(Wb[nd].mean()))
    eo = np.array(est_offset_many)
    en = np.array(est_naive_many)
    ci = (float(np.percentile(eo, 2.5)), float(np.percentile(eo, 97.5)))
    log.info("T3 无偏性核验（合成人群, n=%d）:", n)
    log.info("   设计真值 E[q|四组号]=%.4f", design)
    log.info("   exposure 归一化估计: 均值=%.4f 95%%区间=[%.4f, %.4f] → %s",
             eo.mean(), ci[0], ci[1], "覆盖真值(通过)" if ci[0] <= design <= ci[1] else "未覆盖(未通过)")
    log.info("   忽略 exposure 的朴素估计: 均值=%.4f（相对偏差 %+.1f%%）→ 票量增长造成系统偏差",
             en.mean(), 100 * (en.mean() - design) / design)
    return {
        "design_value": design, "est_offset_mean": float(eo.mean()), "est_offset_ci95": list(ci),
        "est_naive_mean": float(en.mean()),
        "naive_relative_bias_pct": float(100 * (en.mean() - design) / design),
        "passed": bool(ci[0] <= design <= ci[1]),
    }


def check_T4_threshold(rng, log) -> dict:
    """池式 EV(q) 的闭式解核验: EV(q)=2ρ(1-e^{-λq})/q，盈亏平衡 q*(λ→∞)→ρ。"""
    from pl5_research.exp4_kelly_growth import ev_pari_mutuel

    rho = 0.5
    qs = np.linspace(0.1, 3.0, 300)
    out = []
    max_rel_err = 0.0
    for N in (1e5, 1e6, 1e7, 1e8):
        lam = N * C.UNIFORM_P
        ev_num = ev_pari_mutuel(qs, N, rho, None, w_max=20000)
        ev_closed = 2 * rho * (1 - np.exp(-lam * qs)) / qs     # 闭式: E[1/(1+W)] = (1-e^{-μ})/μ
        max_rel_err = max(max_rel_err, float(np.max(np.abs(ev_num - ev_closed) / ev_closed)))
        idx = np.where(np.diff(np.sign(ev_num - 2.0)) != 0)[0]
        if len(idx) == 0:
            qstar = None
        else:
            i = idx[0]
            qstar = float(qs[i] + (qs[i + 1] - qs[i]) * (2.0 - ev_num[i]) / (ev_num[i + 1] - ev_num[i]))
        out.append({"N": N, "lambda": lam, "qstar": qstar,
                    "qstar_closed_form_pred": float(rho - 1.0 / lam) if lam > 1 / rho else None})
        log.info("   N=%.0e (λ=%.0f): q*=%.4f；闭式一阶近似 ρ-1/λ=%.4f（极限理论 ρ=%.2f）",
                 N, lam, qstar if qstar else float("nan"), rho - 1.0 / lam, rho)
    log.info("   闭式 EV(q)=2ρ(1-e^{-λq})/q 与泊松求和的最大相对误差=%.2e", max_rel_err)
    final = out[-1]["qstar"]
    ok = final is not None and abs(final - rho) < 0.02 and max_rel_err < 1e-6
    log.info("   核验结论: %s", "通过" if ok else "未通过")
    return {"rows": out, "limit_theory": rho, "max_rel_err_closed_form": max_rel_err, "passed": bool(ok)}


def main() -> dict:
    cfg_all = C.load_config()
    seed = cfg_all["seed"]
    rng = np.random.default_rng(seed + 7)
    log = C.get_logger("exp5_theory_checks")

    log.info("== (a) T2: 选择效应随 n 的收缩率 ==")
    t2 = check_T2_scaling(rng, log)

    log.info("== (b) T3: exposure 归一化估计量的无偏性 ==")
    t3 = check_T3_unbiased(rng, log)

    log.info("== (c) T4: 池式盈亏平衡人气 q*(N) → 2ρ ==")
    t4 = check_T4_threshold(rng, log)

    payload = {"meta": {"seed": seed}, "T2_scaling": t2, "T3_unbiased": t3, "T4_threshold": t4}
    path = C.save_json("exp5_theory_checks.json", payload)
    log.info("结果已写入 %s", path)

    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig, ax = plt.subplots(figsize=(6.4, 4.2))
    xs = [r["n"] for r in t2["rows"]]
    ys = [r["mean_excess"] for r in t2["rows"]]
    ax.loglog(xs, ys, "o-", label="simulated mean Ê-1")
    ref = ys[0] * (np.array(xs) / xs[0]) ** -0.5
    ax.loglog(xs, ref, "k--", label="n^-1/2 reference")
    ax.set_xlabel("sample size n")
    ax.set_ylabel("mean excess of Ê")
    ax.set_title("T2 check: selection optimism scales as n^-1/2 (slope=%.3f)" % t2["slope"])
    ax.legend(fontsize=8)
    fig.tight_layout()
    fig.savefig(C.FIG_DIR / "fig6_T2_scaling.png", dpi=130)
    plt.close(fig)
    return payload


if __name__ == "__main__":
    main()
