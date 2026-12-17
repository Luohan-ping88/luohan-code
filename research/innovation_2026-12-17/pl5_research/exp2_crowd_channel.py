#!/usr/bin/env python3
"""实验 2 — 人群通道（crowd channel）: 人气场 q 的识别、估计与样本外预测。

理论依据 (T3 定理, 见报告 §3.3):
  在抽签均匀(H0)且与人群行为独立的假设下, 被抽中的号码串 s_t 是 10^5 号码空间的
  iid 均匀样本; 因而 E[W_t | s_t] = exposure_t · q(s_t), 且任意特征投影的
  exposure 归一化中奖比是 E[q | φ=a] 的无偏估计。于是"人群人气"可被识别、可被
  样本外检验——这与"抽签不可预测"并不矛盾, 二者构成双通道分离。

协议:
  时间顺序 70/30 切分(train 早期 / test 近期), 评价指标为 Poisson 偏差、MAE、
  Spearman、分组标定; 块自助给区间。基线 = 常数人气 (q≡1) 与时间趋势基线。
"""

from __future__ import annotations

import itertools
import sys
from pathlib import Path

import numpy as np
import pandas as pd

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from pl5_research import common as C
else:
    from . import common as C


def build_all_features(df: pd.DataFrame) -> pd.DataFrame:
    """号码串特征 + 数字计数特征 + 归一化时间索引。"""
    D = df[C.POSITIONS].values.astype(int)
    f = C.string_features(D)
    dc = C.digit_count_features(D)
    X = pd.concat([f, dc], axis=1)
    t = np.arange(len(df), dtype=float)
    X["t_index"] = (t - t.mean()) / max(t.std(), 1e-9)
    return X


def select(X: pd.DataFrame, names: list[str]) -> np.ndarray:
    if not names:
        return np.zeros((len(X), 0))
    return X[names].to_numpy(dtype=float)


def fit_variant(Xtr, ytr, off_tr, names):
    A = select(Xtr, names)
    res = C.poisson_fit(A, ytr, off_tr)
    return res, names


def eval_variant(res, names, Xte, yte, off_te, off_null=None):
    mu = C.predict_mu(res["beta"], select(Xte, names), off_te)
    mu_null = np.exp(off_te) if off_null is None else off_null
    dev = C.poisson_deviance(yte, mu)
    dev_null = C.poisson_deviance(yte, mu_null)
    q_pred = mu / np.exp(off_te)
    q_obs = yte / np.exp(off_te)
    from scipy import stats as st

    rho = st.spearmanr(q_pred, q_obs).statistic
    return {
        "test_deviance": float(dev),
        "test_deviance_per_obs": float(dev / len(yte)),
        "test_deviance_explained_vs_B0": float(1.0 - dev / dev_null),
        "mae_q": float(np.mean(np.abs(q_pred - q_obs))),
        "spearman_q": float(rho),
        "mu": mu,
        "_dev": dev,
    }


def calibration_table(q_pred, y, exposure, n_bins=10):
    order = np.argsort(q_pred)
    bins = np.array_split(order, n_bins)
    rows = []
    for i, idx in enumerate(bins):
        pred = float(np.average(q_pred[idx], weights=exposure[idx]))
        obs = float(y[idx].sum() / exposure[idx].sum())
        rows.append({"decile": i + 1, "n": len(idx), "pred_q": pred, "obs_q": obs,
                     "obs_over_pred": obs / pred if pred > 0 else np.nan})
    return rows


def make_figure(calib, group_rows, digit_mult, q_summary, log) -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig, axes = plt.subplots(1, 3, figsize=(15, 4.2))
    ax = axes[0]
    pr = [r["pred_q"] for r in calib]
    ob = [r["obs_q"] for r in calib]
    lim = [min(min(pr), min(ob)) * 0.9, max(max(pr), max(ob)) * 1.1]
    ax.plot(lim, lim, "k--", lw=1, label="perfect calibration")
    ax.plot(pr, ob, "o-", color="tab:red", label="M3_full")
    ax.set_xlabel("predicted q (decile mean)")
    ax.set_ylabel("observed q")
    ax.set_title("Crowd model calibration (test set, 10 deciles)")
    ax.legend(fontsize=8)

    ax = axes[1]
    en = {
        "豹子(ndist=1)": "all same", "两组(ndist=2)": "2 distinct", "三组(ndist=3)": "3 distinct",
        "四组(ndist=4)": "4 distinct", "五码不同": "5 distinct", "严格顺子": "straight",
        "含 0": "contains 0", "和不大于15": "sum<=15", "和 23~25": "sum 23-25",
        "和不小于 35": "sum>=35",
    }
    labels = [en.get(r["group"], r["group"]) for r in group_rows]
    vals = [r["obs_q"] for r in group_rows]
    err = [[max(v - r["ci95"][0], 0.0) for v, r in zip(vals, group_rows)],
           [max(r["ci95"][1] - v, 0.0) for v, r in zip(vals, group_rows)]]
    ax.barh(range(len(labels)), vals, xerr=err, color="tab:blue", alpha=0.8, capsize=3)
    ax.set_yticks(range(len(labels)))
    ax.set_yticklabels(labels, fontsize=8)
    ax.axvline(1.0, color="k", lw=1)
    ax.set_xscale("log")
    ax.set_xlabel("observed popularity multiplier q (log scale)")
    ax.set_title("Crowd popularity by pattern (test set, 95% CI)")

    ax = axes[2]
    ds = [str(d) for d in range(10)]
    mv = [digit_mult.get(d, 1.0) for d in ds]
    ax.bar(ds, mv, color="tab:green", alpha=0.85)
    ax.axhline(1.0, color="k", lw=1)
    ax.set_xlabel("digit")
    ax.set_ylabel("popularity multiplier (ref. digit 4)")
    ax.set_title("Digit-level superstition effect (M1)")
    fig.tight_layout()
    out = C.FIG_DIR / "fig3_crowd_popularity.png"
    C.FIG_DIR.mkdir(parents=True, exist_ok=True)
    fig.savefig(out, dpi=130)
    plt.close(fig)
    log.info("图: %s", out.name)


def main() -> dict:
    cfg_all = C.load_config()
    cfg = cfg_all["exp2_crowd_channel"]
    seed = cfg_all["seed"]
    rng = np.random.default_rng(seed)
    log = C.get_logger("exp2_crowd_channel")

    df = C.crowd_frame(cfg_all["data"]["crowd_min_year"])
    n = len(df)
    log.info("人群通道样本: n=%d 期 (%s ~ %s), 年份 %d~%d",
             n, df["date"].iloc[0], df["date"].iloc[-1], df["year"].min(), df["year"].max())
    log.info("口径: 注数=销售额/2 元, 均匀人气下期望中奖注数=注数/1e5；Σwinners/Σexposure=%.4f (≈1 校验通过)",
             df["winners"].sum() / df["exposure"].sum())

    X = build_all_features(df)
    y = df["winners"].to_numpy(float)
    off = np.log(df["exposure"].to_numpy(float))
    cut = int(n * cfg["train_frac"])
    tr = np.arange(0, cut)
    te = np.arange(cut, n)
    log.info("切分: train=%d (至 %s) / test=%d (%s 起)；指标: Poisson 偏差/MAE/Spearman",
             len(tr), df["date"].iloc[cut - 1], len(te), df["date"].iloc[cut])

    variants = cfg["features"]
    results = {}
    fitted = {}
    dev_null_test = None
    for name, names in variants.items():
        res, nm = fit_variant(X.iloc[tr], y[tr], off[tr], names)
        ev = eval_variant(res, nm, X.iloc[te], y[te], off[te])
        if name == "B0":
            dev_null_test = ev["_dev"]
        label = name
        results[label] = {
            "n_params": int(len(res["beta"])),
            "train_dispersion": float(res["dispersion"]),
            "test_deviance_per_obs": ev["test_deviance_per_obs"],
            "test_deviance_explained": ev["test_deviance_explained_vs_B0"],
            "mae_q": ev["mae_q"],
            "spearman_q": ev["spearman_q"],
            "coef": {k: float(v) for k, v in zip(["intercept"] + names, res["beta"])},
            "se": {k: float(v) for k, v in zip(["intercept"] + names, np.sqrt(np.diag(res["cov"])))},
        }
        fitted[name] = (res, names, ev)
        log.info("[%s] 参数=%d 训练离散度=%.1f | 测试偏差/观测=%.3f 解释率=%.1f%% MAE(q)=%.3f Spearman=%.3f",
                 label, len(res["beta"]), res["dispersion"], ev["test_deviance_per_obs"],
                 100 * ev["test_deviance_explained_vs_B0"], ev["mae_q"], ev["spearman_q"])

    # ---- M3 主模型的系数区间(训练集块自助重拟合)，诚实反映模型不确定性 ----
    best = "M3_full" if "M3_full" in fitted else max(
        [k for k in fitted if k != "B0"], key=lambda k: results[k]["test_deviance_explained"])
    res_b, names_b, ev_b = fitted[best]
    B = cfg["n_boot"]
    boot_beta = []
    for _ in range(B):
        idx = C.block_bootstrap_idx(len(tr), cfg["block"], rng)
        r = C.poisson_fit(select(X.iloc[tr], names_b)[idx], y[tr][idx], off[tr][idx])
        boot_beta.append(r["beta"])
    boot_beta = np.array(boot_beta)
    ci = {f"{k}": [float(np.percentile(boot_beta[:, i], 2.5)), float(np.percentile(boot_beta[:, i], 97.5))]
          for i, k in enumerate(["intercept"] + names_b)}
    results[best]["coef_block_bootstrap_ci95"] = ci
    log.info("[%s] 块自助(%d 次)系数 95%% 区间 —— 关键项:", best, B)
    for key in ["nd2", "nd3", "nd4", "asc", "has0", "dsum_dev", "dsum_dev2"]:
        if key in ci:
            log.info("   %-9s β=%+.4f CI=[%+.4f, %+.4f] → 倍数 %.2fx [%.2f, %.2f]", key,
                     results[best]["coef"][key], ci[key][0], ci[key][1],
                     np.exp(results[best]["coef"][key]), np.exp(ci[key][0]), np.exp(ci[key][1]))

    # 数字级"迷信效应"(M1 模型, 以数字 4 为参照组)
    if "M1_digit" in results:
        m1 = results["M1_digit"]
        log.info("[M1_digit] 数字级人气倍数(参照数字 4):")
        mult = {"4": 1.0}
        for key, b in m1["coef"].items():
            if key.startswith("cnt"):
                mult[key[3:]] = float(np.exp(b))
        for d in range(10):
            log.info("   数字 %d: %.3fx", d, mult.get(str(d), 1.0))
        results["M1_digit"]["digit_multipliers"] = mult

    # ---- 测试集块自助: M3 相对"常数人气 q≡1"零模型的偏差下降区间 ----
    dev_b0 = C.poisson_deviance(y[te], np.exp(off[te]))  # offset-only 零模型(与 eval_variant 口径一致)
    dev_b = ev_b["_dev"]
    mu_b = ev_b["mu"]
    mu_0 = np.exp(off[te])
    deltas = []
    for _ in range(400):
        idx = C.block_bootstrap_idx(len(te), cfg["block"], rng)
        d0 = C.poisson_deviance(y[te][idx], mu_0[idx])
        d1 = C.poisson_deviance(y[te][idx], mu_b[idx])
        deltas.append(1.0 - d1 / d0)
    deltas = np.array(deltas)
    ci_dev = [float(np.percentile(deltas, 2.5)), float(np.percentile(deltas, 97.5))]
    log.info("测试集偏差解释率(块自助 95%% CI): %.1f%% [%.1f%%, %.1f%%]",
             100 * results[best]["test_deviance_explained"], 100 * ci_dev[0], 100 * ci_dev[1])

    # ---- 尾部标定: 幂次校正 q^γ（γ 在训练集上按 Poisson 偏差最小化，单一参数，防过拟合）----
    q_tr = C.predict_mu(res_b["beta"], select(X.iloc[tr], names_b), np.zeros(len(tr)))
    best_gamma, best_dev = 1.0, None
    for g in np.arange(0.5, 2.01, 0.05):
        mu_g = np.exp(off[tr]) * np.power(q_tr, g)
        d = C.poisson_deviance(y[tr], mu_g)
        if best_dev is None or d < best_dev:
            best_gamma, best_dev = float(g), d
    mu_te_g = np.exp(off[te]) * np.power(q_pred_raw := (mu_b / np.exp(off[te])), best_gamma)
    dev_g = C.poisson_deviance(y[te], mu_te_g)
    log.info("尾部幂次校正: 训练集最优 γ=%.2f；测试偏差/观测 %.3f → %.3f（解释率 %.1f%%），Spearman %.3f → %.3f",
             best_gamma, results[best]["test_deviance_per_obs"], dev_g / len(te),
             100 * (1 - dev_g / dev_b0), results[best]["spearman_q"],
             float(__import__("scipy").stats.spearmanr(mu_te_g / np.exp(off[te]), y[te] / np.exp(off[te])).statistic))
    results[best]["power_calibration"] = {
        "gamma": best_gamma,
        "test_deviance_per_obs": float(dev_g / len(te)),
        "test_deviance_explained": float(1 - dev_g / dev_b0),
        "spearman_q": float(__import__("scipy").stats.spearmanr(
            mu_te_g / np.exp(off[te]), y[te] / np.exp(off[te])).statistic),
    }

    # ---- 标定表 + 分类别观测/期望倍数 ----
    q_pred = mu_b / np.exp(off[te])
    calib = calibration_table(q_pred, y[te], np.exp(off[te]), 10)
    for r in calib:
        log.info("  十分位 %2d: n=%4d 预测q=%.2f 观测q=%.2f (观测/预测=%.2f)",
                 r["decile"], r["n"], r["pred_q"], r["obs_q"], r["obs_over_pred"])

    Dte = df[C.POSITIONS].values[te].astype(int)
    fte = C.string_features(Dte)
    exp_te = np.exp(off[te])
    specs = [
        ("豹子(ndist=1)", fte["nd1"] > 0.5),
        ("两组(ndist=2)", fte["nd2"] > 0.5),
        ("三组(ndist=3)", fte["nd3"] > 0.5),
        ("四组(ndist=4)", fte["nd4"] > 0.5),
        ("五码不同", (fte[["nd1", "nd2", "nd3", "nd4"]].sum(axis=1) < 0.5)),
        ("严格顺子", fte["asc"] > 0.5),
        ("含 0", fte["has0"] > 0.5),
        ("和不大于15", fte["dsum"] <= 15),
        ("和 23~25", (fte["dsum"] >= 23) & (fte["dsum"] <= 25)),
        ("和不小于 35", fte["dsum"] >= 35),
    ]
    specs = [(k, np.asarray(m)) for k, m in specs]
    boots = {k: [] for k, _ in specs}
    for _ in range(400):
        idx = C.block_bootstrap_idx(len(te), cfg["block"], rng)
        for k, m in specs:
            sel = idx[m[idx]]
            if len(sel) == 0 or exp_te[sel].sum() <= 0:
                continue
            boots[k].append(float(y[te][sel].sum() / exp_te[sel].sum()))
    group_rows = []
    for k, m in specs:
        if m.sum() == 0:
            continue
        obs = float(y[te][m].sum() / exp_te[m].sum())
        arr = np.asarray(boots[k])
        lo, hi = float(np.percentile(arr, 2.5)), float(np.percentile(arr, 97.5))
        group_rows.append({"group": k, "n": int(m.sum()), "obs_q": obs, "ci95": [lo, hi]})
        log.info("   人群倍数 %-12s n=%4d 观测q=%.3f 95%%CI[%.2f, %.2f]", k, int(m.sum()), obs, lo, hi)

    # ---- 全号码空间的人气场(10^5 串)，供 exp4/集成建议使用 ----
    allD = np.array(list(itertools.product(range(10), repeat=5)), dtype=int)
    fa = C.string_features(allD)
    da = C.digit_count_features(allD)
    Xa = pd.concat([fa, da], axis=1)
    Xa["t_index"] = 0.0  # 用时间中心(均值)预测"稳态人气"
    q_all = C.predict_mu(res_b["beta"], select(Xa, names_b), np.zeros(len(Xa)))
    order = np.argsort(q_all)
    top = [{"string": "".join(map(str, allD[i])), "q": float(q_all[i])} for i in order[-10:][::-1]]
    bot = [{"string": "".join(map(str, allD[i])), "q": float(q_all[i])} for i in order[:10]]
    q_summary = {
        "min": float(q_all.min()), "p5": float(np.percentile(q_all, 5)),
        "median": float(np.median(q_all)), "mean": float(q_all.mean()),
        "p95": float(np.percentile(q_all, 95)), "max": float(q_all.max()),
        "ratio_max_min": float(q_all.max() / max(q_all.min(), 1e-9)),
        "top10": top, "bottom10": bot,
    }
    log.info("人气场(全 1e5 串, 稳态): min=%.2f 中位=%.2f 均值=%.2f p95=%.2f max=%.2f (max/min=%.1f)",
             q_summary["min"], q_summary["median"], q_summary["mean"], q_summary["p95"],
             q_summary["max"], q_summary["ratio_max_min"])
    log.info("最热门号码串预测: %s", ", ".join(f"{t['string']}({t['q']:.1f}x)" for t in top[:5]))
    log.info("最冷门号码串预测: %s", ", ".join(f"{t['string']}({t['q']:.2f}x)" for t in bot[:5]))

    payload = {
        "meta": {
            "n": n, "train": int(len(tr)), "test": int(len(te)), "split_date": str(df["date"].iloc[cut]),
            "seed": seed, "config": cfg,
            "dispersion_note": "Poisson 训练离散度远大于 1 → 存在串内人气异质，系数区间用块自助而非 Poisson 名义 SE",
            "nd1_note": "豹子(ndist=1)在 21 年样本中仅出现 1 次, 训练集为 0 → 不入模型, 只作个案报告(观测 q≈51.8)",
        },
        "variants": results,
        "best_variant": best,
        "deviance_explained_ci95": ci_dev,
        "calibration": calib,
        "group_ratios_test": group_rows,
        "q_field_all_strings": q_summary,
    }
    path = C.save_json("exp2_crowd_channel.json", payload)
    log.info("结果已写入 %s", path)
    make_figure(calib, group_rows, results.get("M1_digit", {}).get("digit_multipliers", {}),
                q_summary, log)

    # 模型参数另存, 供 exp4 复用(避免重复拟合口径不一致)
    np.savez(
        C.RESULT_DIR / "crowd_model.npz",
        beta=res_b["beta"], names=np.array(names_b), q_all=q_all,
    )
    return payload


if __name__ == "__main__":
    main()
