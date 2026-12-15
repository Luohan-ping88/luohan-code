#!/usr/bin/env python3
"""scripts/research/run_bayes_decoder_experiment.py

可复现实验：验证 ``src/research/pl5_bayes_decoder.py`` 的 M1–M4 并给出与基线的对比。

用法（仓库根目录，固定种子、单进程、CPU 友好）::

    nice -n 15 .venv/bin/python scripts/research/run_bayes_decoder_experiment.py

产物（默认写入 ``deliverables/innovation-2026-12-15/``）：
    * ``results.json`` —— 全部数字（机器可读，含 seed / 命令行 / 时间戳）
    * ``run.log``      —— 运行日志（含每阶段耗时）

设计要点
--------
1. **walk-forward，不做未来信息泄漏**：第 t 期只使用 ``draws[:t]`` 拟合；
   为控制 CPU，模型按 ``--refit-every`` 期定期重拟合（重拟合之间沿用上次参数），
   此近似在脚本内显式声明，并在 ``results.json`` 里记录。
2. **与生产口径对齐**：Top-8、命中率、log-loss / Brier / ECE 直接复用
   ``src/core/evaluation/strict_scoring.py``，不另写一套指标。
3. **可复核**：所有随机性都来自显式 seed；每个结论都能由 ``results.json`` 复算。
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:  # 允许 `python scripts/research/xxx.py` 直接运行
    sys.path.insert(0, str(REPO_ROOT))

from src.core.evaluation import strict_scoring as SS  # noqa: E402
from src.core.utils.logger import get_logger  # noqa: E402
from src.research import pl5_bayes_decoder as B  # noqa: E402

LOGGER = get_logger("PL5.research.pl5_bayes_decoder_experiment")

POSITIONS = B.POSITIONS
TOP_K = 8
BUDGET = TOP_K * len(POSITIONS)


# ---------------------------------------------------------------------------
# 数据
# ---------------------------------------------------------------------------


def load_draws(csv_path: Path) -> tuple[np.ndarray, list[str]]:
    """读取开奖表，返回 ``(draws (n,5) int, periods list[str])``。"""
    import pandas as pd

    df = pd.read_csv(csv_path)
    missing = [c for c in POSITIONS if c not in df.columns]
    if missing:
        raise SystemExit(f"数据缺列: {missing}")
    df = df.dropna(subset=list(POSITIONS))
    draws = df.loc[:, list(POSITIONS)].to_numpy(dtype=np.int64)
    periods = [str(x) for x in df["period"].tolist()]
    return draws, periods


def load_production_histories(path: Path) -> dict[str, np.ndarray]:
    """读取生产落盘的每期预测，返回 ``{period: probs(5,10)}``（``fused_probs``）。"""
    with open(path, encoding="utf-8") as fh:
        hist = json.load(fh)
    out: dict[str, np.ndarray] = {}
    for item in hist:
        period = str(item.get("period"))
        preds = item.get("predictions") or {}
        rows = []
        for pos in POSITIONS:
            entry = preds.get(pos) or {}
            vec = entry.get("fused_probs")
            if vec is None:
                vec = entry.get("probabilities")
            if vec is None:
                rows = []
                break
            arr = np.asarray(vec, dtype=np.float64)
            if arr.shape != (B.N_DIGITS,):
                rows = []
                break
            rows.append(arr / max(arr.sum(), 1e-12))
        if rows:
            out[period] = np.stack(rows)
    return out


# ---------------------------------------------------------------------------
# 指标（复用生产评估口径）
# ---------------------------------------------------------------------------


def score_arms(
    probs_by_arm: dict[str, np.ndarray], y: np.ndarray
) -> dict[str, dict[str, float]]:
    """对同一期全部 arm 计算 log-loss / Brier / ECE（跨 5 个位置合并）。"""
    out: dict[str, dict[str, float]] = {}
    for arm, probs in probs_by_arm.items():
        out[arm] = {
            "log_loss": float(np.mean(SS.log_score(probs, y))),
            "brier": float(np.mean(SS.brier_score(probs, y))),
            "ece": float(SS.ece(probs, y, n_bins=10)),
        }
    return out


def hit_counts(probs: np.ndarray, y: np.ndarray, allocation: np.ndarray) -> np.ndarray:
    """逐位置是否命中（Top-``k_i`` 集合包含真实数字），返回 ``(5,)`` 的 0/1 数组。"""
    hits = np.zeros(len(POSITIONS), dtype=np.int64)
    for i in range(len(POSITIONS)):
        order = np.lexsort((np.arange(B.N_DIGITS), -probs[i]))[: int(allocation[i])]
        hits[i] = int(y[i] in order)
    return hits


def _json_default(obj):
    """numpy 标量/数组 → 原生 JSON 类型（results.json 需可被任意工具复算）。"""
    if isinstance(obj, np.integer):
        return int(obj)
    if isinstance(obj, np.floating):
        return float(obj)
    if isinstance(obj, np.bool_):
        return bool(obj)
    if isinstance(obj, np.ndarray):
        return obj.tolist()
    raise TypeError(f"不可序列化的对象: {type(obj)!r}")


def paired_bootstrap(
    a: np.ndarray, b: np.ndarray, n_boot: int, seed: int
) -> dict[str, float]:
    """配对 bootstrap：``a - b`` 的均值与 95% 百分位区间（按期为重采样单位）。"""
    diff = np.asarray(a, dtype=np.float64) - np.asarray(b, dtype=np.float64)
    if diff.size == 0:
        return {"mean": float("nan"), "lo": float("nan"), "hi": float("nan"), "n": 0}
    rng = np.random.default_rng(int(seed))
    idx = rng.integers(0, diff.size, size=(int(n_boot), diff.size))
    means = diff[idx].mean(axis=1)
    return {
        "mean": float(diff.mean()),
        "lo": float(np.quantile(means, 0.025)),
        "hi": float(np.quantile(means, 0.975)),
        "n": int(diff.size),
        "bootstrap_draws": int(n_boot),
        "seed": int(seed),
    }


# ---------------------------------------------------------------------------
# 阶段 A：walk-forward 主实验
# ---------------------------------------------------------------------------


def arm_probs(
    history: np.ndarray,
) -> tuple[dict[str, np.ndarray], B.HDirichletFit]:
    """给定训练窗历史 ``(n,5)``，返回各 arm 的 5×10 概率矩阵与 HD-EB 拟合对象。"""
    counts = _counts(history)
    win = history[-200:]
    counts_win = _counts(win)
    pooled = B.pooled_prior_mean(counts)
    fit = B.posterior_probs(counts)
    return {
        "uniform": np.full((len(POSITIONS), B.N_DIGITS), 1.0 / B.N_DIGITS),
        "mle_all": B.laplace_probs(counts),
        "mle_200": B.laplace_probs(counts_win),
        "pooled": np.tile(pooled, (len(POSITIONS), 1)),
        "hdeb": fit.probs,
    }, fit


def run_walkforward(
    draws: np.ndarray, periods: list[str], holdout: int, refit_every: int
) -> dict:
    """walk-forward 主实验：逐期打分 + 解码器对比 + 和值倾斜的逐期效果。"""
    n = len(draws)
    start = n - holdout
    if start < 300:
        raise SystemExit(f"历史不足以支撑 holdout={holdout}（仅 {n} 期）")

    metric_rows: dict[str, list[dict[str, float]]] = {}
    per_period: dict[str, list[float]] = {}
    decoder_names = (
        "top8_equal",
        "threshold40",
        "transfer_best",
        "m2_optimal",
        "m5_optimal",
        "tilted_top8",
    )
    decoder_hits: dict[str, list[int]] = {name: [] for name in decoder_names}
    decoder_pred: dict[str, dict[str, list[float]]] = {
        name: {"p2": [], "p5": []} for name in decoder_names
    }
    kappa_by_refit: list[dict] = []
    allocs = _allocation_candidates(BUDGET, 4, 10)

    for t in range(holdout):
        g = start + t
        if t % refit_every == 0:
            probs_arms, fit = arm_probs(draws[:g])
            kappa_by_refit.append(
                {"t": t, "period": periods[g], "kappa": float(fit.kappa)}
            )
        y = draws[g]

        scores = score_arms(probs_arms, y)
        for arm, vals in scores.items():
            metric_rows.setdefault(arm, []).append(vals)

        # 每个 arm 用**自己的** Top-8 集合算命中位数（口径一致，避免串味）
        for arm, probs in probs_arms.items():
            r8 = B.rank_digits(probs, TOP_K)
            hits = np.array([int(y[i] in set(r8[i].tolist())) for i in range(len(POSITIONS))])
            per_period.setdefault(arm, []).append(float(hits.sum()))

        hdeb = probs_arms["hdeb"]
        # --- 解码器对比（统一总预算 40） ---
        table = B._cum_mass_table(hdeb)
        masses = table[np.arange(len(POSITIONS))[None, :], allocs]
        j2 = B._at_least_from_masses(masses, 2)
        j5 = B._at_least_from_masses(masses, 5)
        alloc_thr = B.global_threshold_selection(hdeb, BUDGET)[0]
        cand, _labels = B.transfer_candidates(hdeb, BUDGET, max_delta=4)
        cmasses = table[np.arange(len(POSITIONS))[None, :], cand]
        c2 = B._at_least_from_masses(cmasses, 2)
        alloc_tilt = np.full(len(POSITIONS), TOP_K)

        # 和值倾斜（用训练窗估计的 r，逐期应用到 hdeb 边际）
        if t < len(_TILT_STATE["ratio_by_t"]):
            ratio = _TILT_STATE["ratio_by_t"][t]
            if ratio is not None:
                mg, _zs, _z = B.tilted_marginals(hdeb, ratio)
                alloc_tilt = B.global_threshold_selection(mg, BUDGET)[0]

        variants = {
            "top8_equal": np.full(len(POSITIONS), TOP_K),
            "threshold40": alloc_thr,
            "transfer_best": cand[int(np.argmax(c2))],
            "m2_optimal": allocs[int(np.argmax(j2))],
            "m5_optimal": allocs[int(np.argmax(j5))],
            "tilted_top8": alloc_tilt,
        }
        for name, alloc in variants.items():
            h = hit_counts(hdeb, y, np.asarray(alloc))
            decoder_hits[name].append(int(h.sum()))
            masses_one = table[np.arange(len(POSITIONS)), np.asarray(alloc)][None, :]
            decoder_pred[name]["p2"].append(float(B._at_least_from_masses(masses_one, 2)[0]))
            decoder_pred[name]["p5"].append(float(B._at_least_from_masses(masses_one, 5)[0]))

    # 汇总
    summary: dict[str, dict[str, float]] = {}
    for arm, rows in metric_rows.items():
        arr = np.array([[r["log_loss"], r["brier"], r["ece"]] for r in rows])
        summary[arm] = {
            "log_loss": float(arr[:, 0].mean()),
            "brier": float(arr[:, 1].mean()),
            "ece": float(arr[:, 2].mean()),
            "mean_hits_top8": float(np.mean(per_period[arm])),
        }

    dec_summary: dict[str, dict[str, float]] = {}
    for name, hits in decoder_hits.items():
        h = np.asarray(hits, dtype=np.float64)
        entry = {
            "mean_hits": float(h.mean()),
            "p_ge_1": float((h >= 1).mean()),
            "p_ge_2": float((h >= 2).mean()),
            "p_ge_3": float((h >= 3).mean()),
            "p_ge_4": float((h >= 4).mean()),
            "p_ge_5": float((h >= 5).mean()),
            "p_all5": float((h >= 5).mean()),
            "predicted_p_ge_2": float(np.mean(decoder_pred[name]["p2"])),
            "predicted_p_all5": float(np.mean(decoder_pred[name]["p5"])),
        }
        dec_summary[name] = entry

    return {
        "holdout_periods": [periods[start], periods[-1]],
        "holdout_n": holdout,
        "refit_every": refit_every,
        "models": summary,
        "decoders": dec_summary,
        "kappa_trace": kappa_by_refit,
        "_decoder_hits": {k: list(map(int, v)) for k, v in decoder_hits.items()},
        "_metric_rows": metric_rows,
        "_per_period": per_period,
    }


# 和值倾斜需要的「逐期 ratio」由阶段 B 预置（避免阶段 A 里重复拟合）
_TILT_STATE: dict[str, list] = {"ratio_by_t": []}

# 分配候选只依赖 (预算, lo, hi)，与概率无关 ⇒ 全流程缓存一次即可
_ALLOC_CACHE: dict[tuple[int, int, int], np.ndarray] = {}


def _allocation_candidates(budget: int, lo: int, hi: int) -> np.ndarray:
    """缓存所有满足 ``Σk=budget``、``lo≤k≤hi`` 的分配（形状 ``(n_cand, 5)``）。"""
    key = (int(budget), int(lo), int(hi))
    if key not in _ALLOC_CACHE:
        _ALLOC_CACHE[key] = np.asarray(
            list(B._iter_allocations(len(POSITIONS), int(budget), int(lo), int(hi))),
            dtype=np.int64,
        )
    return _ALLOC_CACHE[key]


# ---------------------------------------------------------------------------
# 阶段 B：和值倾斜的三段式评估
# ---------------------------------------------------------------------------


def run_sum_tilt(draws: np.ndarray, start: int, holdout: int, seed: int) -> dict:
    """和值倾斜：r 在训练窗估计、λ 在 A 段选择、B 段评估（严格三段，不回流）。"""
    train = draws[max(0, start - 1000) : start]
    holdout_draws = draws[start : start + holdout]
    half = holdout // 2
    seg_a, seg_b = holdout_draws[:half], holdout_draws[half:]

    fit = B.posterior_probs(_counts(train))
    model_sum = B.digit_sum_pmf(fit.probs)
    emp_train = B.empirical_sum_pmf(train)
    emp_a = B.empirical_sum_pmf(seg_a)
    emp_b = B.empirical_sum_pmf(seg_b)

    lam_grid = [0.0, 0.25, 0.5, 0.75, 1.0]
    curve = {}
    for lam in lam_grid:
        ratio = B.shrink_ratio(emp_train, model_sum, lam)
        q_sum = model_sum * ratio
        q_sum = q_sum / q_sum.sum()
        curve[str(lam)] = {
            "tv_A": B.tv_distance(q_sum, emp_a),
            "tv_B": B.tv_distance(q_sum, emp_b),
            "tv_model_B": B.tv_distance(model_sum, emp_b),
        }
    best_lam = min(lam_grid, key=lambda x: curve[str(x)]["tv_A"])

    # 逐期 ratio（阶段 A 复用；A 段用 lam*，B 段沿用同一 r，不做区间内更新）
    ratio_star = B.shrink_ratio(emp_train, model_sum, best_lam)
    _TILT_STATE["ratio_by_t"] = [ratio_star] * holdout

    # 倾斜对位置边际的位移（逐期）
    shift = []
    for t in range(holdout):
        g = start + t
        p = B.posterior_probs(_counts(draws[:g])).probs
        mg, _zs, _z = B.tilted_marginals(p, ratio_star)
        shift.append(float(np.abs(mg - p).sum() / 2.0))

    return {
        "train_window": int(len(train)),
        "segments_n": {"train": int(len(train)), "A": int(len(seg_a)), "B": int(len(seg_b))},
        "lambda_grid": lam_grid,
        "lambda_selected": float(best_lam),
        "curve": curve,
        "identity_E_model_r": float(np.dot(model_sum, ratio_star)),
        "ratio_range": [float(ratio_star.min()), float(ratio_star.max())],
        "emp_sum_pmf_train_head": [float(x) for x in emp_train[:6]],
        "model_sum_pmf_head": [float(x) for x in model_sum[:6]],
        "per_period_marginal_shift_l1_mean": float(np.mean(shift)),
        "per_period_marginal_shift_l1_p95": float(np.quantile(shift, 0.95)),
        "seed": int(seed),
    }


def _counts(history: np.ndarray) -> np.ndarray:
    counts = np.zeros((len(POSITIONS), B.N_DIGITS), dtype=np.float64)
    for i in range(len(POSITIONS)):
        counts[i] = np.bincount(history[:, i], minlength=B.N_DIGITS)
    return counts


# ---------------------------------------------------------------------------
# 阶段 C：与生产链路的对齐对比（prediction_history.json）
# ---------------------------------------------------------------------------


def run_production_comparison(
    draws: np.ndarray, periods: list[str], prod: dict[str, np.ndarray], seed: int
) -> dict:
    """在生产预测覆盖的期上，比 prod / hdeb / 凸组合（log-linear pool）。"""
    period_to_idx = {p: i for i, p in enumerate(periods)}
    common = [p for p in periods if p in prod and p in period_to_idx]
    if len(common) < 10:
        return {"n": len(common), "note": "生产历史与开奖表交集过少，跳过"}

    rows = {"prod": [], "hdeb": [], "uniform": []}
    blend_curve: dict[str, list[float]] = {}
    weights = [0.0, 0.25, 0.5, 0.75, 1.0]
    per_period_ll: dict[str, list[float]] = {f"blend_{w}": [] for w in weights}
    for w in weights:
        blend_curve[f"blend_{w}"] = []

    for p in common:
        g = period_to_idx[p]
        y = draws[g]
        fit = B.posterior_probs(_counts(draws[:g]))
        probs = {"prod": prod[p], "hdeb": fit.probs,
                 "uniform": np.full((len(POSITIONS), B.N_DIGITS), 0.1)}
        for arm, mat in probs.items():
            rows[arm].append(
                {
                    "log_loss": float(np.mean(SS.log_score(mat, y))),
                    "brier": float(np.mean(SS.brier_score(mat, y))),
                    "ece": float(SS.ece(mat, y, n_bins=10)),
                }
            )
        for w in weights:
            logp = (1.0 - w) * np.log(np.maximum(prod[p], 1e-12)) + w * np.log(
                np.maximum(fit.probs, 1e-12)
            )
            mat = np.exp(logp - logp.max(axis=1, keepdims=True))
            mat = mat / mat.sum(axis=1, keepdims=True)
            ll = float(np.mean(SS.log_score(mat, y)))
            blend_curve[f"blend_{w}"].append(ll)
            per_period_ll[f"blend_{w}"].append(ll)

    out: dict = {"n": len(common), "periods": [common[0], common[-1]]}
    for arm, rs in rows.items():
        arr = np.array([[r["log_loss"], r["brier"], r["ece"]] for r in rs])
        out[arm] = {
            "log_loss": float(arr[:, 0].mean()),
            "brier": float(arr[:, 1].mean()),
            "ece": float(arr[:, 2].mean()),
        }
    out["blend_curve_mean_logloss"] = {k: float(np.mean(v)) for k, v in blend_curve.items()}

    # 权重在前半选择、后半评估（避免在评估段挑权重）
    pos_idx = {p: i for i, p in enumerate(common)}
    half = len(common) // 2
    front = common[:half]
    back = common[half:]
    sel = {}
    for w in weights:
        key = f"blend_{w}"
        sel[key] = float(np.mean([per_period_ll[key][pos_idx[p]] for p in front]))
    best_w_key = min(sel, key=sel.get)
    best_w = float(best_w_key.split("_")[1])
    out["weight_selection"] = {
        "selected_weight": best_w,
        "selection_on": "front_half",
        "front_mean_logloss": sel,
    }

    prod_back = [per_period_ll["blend_0.0"][pos_idx[p]] for p in back]
    best_back = [per_period_ll[f"blend_{best_w}"][pos_idx[p]] for p in back]
    out["bootstrap_blend_vs_prod_back"] = paired_bootstrap(
        np.asarray(best_back), np.asarray(prod_back), 2000, seed
    )
    out["bootstrap_hdeb_vs_prod_back"] = paired_bootstrap(
        np.asarray([per_period_ll["blend_1.0"][pos_idx[p]] for p in back]),
        np.asarray(prod_back),
        2000,
        seed + 1,
    )
    out["bootstrap_hdeb_vs_prod_all"] = paired_bootstrap(
        np.asarray(per_period_ll["blend_1.0"]), np.asarray(per_period_ll["blend_0.0"]),
        2000, seed + 2,
    )
    out["back_half_n"] = len(back)
    return out


# ---------------------------------------------------------------------------
# 阶段 D：定理的数值校验
# ---------------------------------------------------------------------------


def _equal_mass(p: np.ndarray, alloc: np.ndarray) -> float:
    table = B._cum_mass_table(p)
    return float(table[np.arange(p.shape[0]), alloc].sum())


def check_theorem1(seed: int, n_instances: int = 300) -> dict:
    """定理 1：固定总预算下，阈值解的覆盖质量 ≥ 任意可行分配（穷举校验）。"""
    rng = np.random.default_rng(seed)
    worst = 0.0
    violations = 0
    for _ in range(n_instances):
        p = rng.dirichlet(np.ones(B.N_DIGITS) * rng.uniform(0.3, 3.0), size=len(POSITIONS))
        p = p / p.sum(axis=1, keepdims=True)
        budget = BUDGET
        alloc, _thr, mass = B.global_threshold_selection(p, budget)
        cand = np.asarray(
            list(B._iter_allocations(len(POSITIONS), budget, 4, 10)), dtype=np.int64
        )
        table = B._cum_mass_table(p)
        best = float(table[np.arange(len(POSITIONS))[None, :], cand].sum(axis=1).max())
        gap = best - mass
        worst = max(worst, gap)
        if gap > 1e-9:
            violations += 1
    return {
        "instances": n_instances,
        "threshold_solution_suboptimal_count": violations,
        "max_gap_best_minus_threshold": float(worst),
        "note": "gap<=1e-9 表示阈值解与穷举最优完全一致",
    }


def check_theorem2(seed: int, n_instances: int = 400) -> dict:
    """定理 2 的闭式判据：3 位置、m=2、只在基础 1 个之上多给 1 个数字。

    判据（见 ``theory.md``）：多出的数字应给使 ``δ_i·(a_j + a_k − 2 a_j a_k)`` 最大的位置。
    本函数用穷举最优分配校验该判据的一致率。
    """
    rng = np.random.default_rng(seed)
    agree = 0
    for _ in range(n_instances):
        p = rng.dirichlet(np.ones(B.N_DIGITS) * rng.uniform(0.2, 2.0), size=3)
        p = p / p.sum(axis=1, keepdims=True)
        a1 = B.selected_mass(p, 1)
        delta = np.array([B.selected_mass(p[i : i + 1], 2)[0] - a1[i] for i in range(3)])
        gain = np.array(
            [
                delta[i] * (a1[(i + 1) % 3] + a1[(i + 2) % 3] - 2 * a1[(i + 1) % 3] * a1[(i + 2) % 3])
                for i in range(3)
            ]
        )
        rule = int(np.argmax(gain))
        oa = B.optimal_allocation(p, m=2, budget=4, lo=1, hi=2)
        exhaustive = int(np.argmax(oa["allocation"]))
        agree += int(rule == exhaustive)
    return {
        "instances": n_instances,
        "agreement": float(agree / n_instances),
        "rule": "extra digit -> argmax_i delta_i * (a_j + a_k - 2 a_j a_k)",
    }


def collect_counterexamples(seed: int) -> dict:
    """构造并记录可复核的反例 / 对照实例。

    目标：把「等分配、阈值解、联合最优」三者的差异钉在**具体数值**上，
    而不是停留在文字论断。记录三件事：
        1. ``equal_vs_threshold``：等分配不是「期望命中数」最优（定理 1 的直接后果）；
        2. ``m5_vs_equal``：``m=5``（全中）目标下等分配同样不是最优；
        3. ``m2_vs_m5_direction``：``m=2`` 与 ``m=5`` 的最优分配方向相反
           （前者把数字堆到最强位置，后者堆到最弱位置）。
    """
    rng = np.random.default_rng(seed)
    found: dict[str, dict] = {}
    for _ in range(300):
        rng2 = np.random.default_rng(int(rng.integers(0, 2**31 - 1)))
        counts = rng2.integers(5, 200, size=(len(POSITIONS), B.N_DIGITS)).astype(float)
        p = B.posterior_probs(counts, kappa=float(rng2.uniform(5, 60))).probs
        eq_alloc = np.full(len(POSITIONS), TOP_K)
        eq_mass = _equal_mass(p, eq_alloc)
        thr_alloc, _thr, thr_mass = B.global_threshold_selection(p, BUDGET)
        oa2 = B.optimal_allocation(p, m=2, budget=BUDGET, lo=4, hi=10)
        oa5 = B.optimal_allocation(p, m=5, budget=BUDGET, lo=4, hi=10)
        top1 = p.max(axis=1)

        if "equal_vs_threshold" not in found and thr_mass - eq_mass > 1e-9:
            found["equal_vs_threshold"] = {
                "probs_top1": [round(float(x), 6) for x in top1],
                "expected_hits_equal8": eq_mass,
                "expected_hits_threshold": thr_mass,
                "gap": thr_mass - eq_mass,
                "threshold_allocation": [int(x) for x in thr_alloc],
            }
        if "m5_vs_equal" not in found and oa5["value"] - oa5["equal_value"] > 1e-4:
            found["m5_vs_equal"] = {
                "probs_top1": [round(float(x), 6) for x in top1],
                "equal_allocation": list(oa5["equal_allocation"]),
                "equal_value": oa5["equal_value"],
                "optimal_allocation": list(oa5["allocation"]),
                "optimal_value": oa5["value"],
                "gain": oa5["value"] - oa5["equal_value"],
            }
        same_strong = int(np.argmax(oa2["allocation"])) == int(np.argmax(top1))
        same_weak = int(np.argmax(oa5["allocation"])) == int(np.argmin(top1))
        if "m2_vs_m5_direction" not in found and same_strong and same_weak:
            found["m2_vs_m5_direction"] = {
                "probs_top1": [round(float(x), 6) for x in top1],
                "strong_position": int(np.argmax(top1)),
                "weak_position": int(np.argmin(top1)),
                "m2_optimal_allocation": list(oa2["allocation"]),
                "m2_optimal_value": oa2["value"],
                "m5_optimal_allocation": list(oa5["allocation"]),
                "m5_optimal_value": oa5["value"],
                "equal_value_m2": oa2["equal_value"],
                "equal_value_m5": oa5["equal_value"],
            }
        if len(found) == 3:
            break
    return found


# ---------------------------------------------------------------------------
# 阶段 E：KL 门控
# ---------------------------------------------------------------------------


def run_gates(draws: np.ndarray, seed: int, n_sim: int) -> dict:
    """在多个窗口上跑 KL 门控，并同时给出两种零模型（用于说明功效差异）。"""
    out = {}
    for window in (None, 1000, 300, 100):
        hist = draws if window is None else draws[-window:]
        key = "all" if window is None else f"last_{window}"
        counts = _counts(hist)
        out[key] = {
            "pooled": B.kl_gate(counts, n_sim=n_sim, seed=seed, null_model="pooled"),
            "hierarchical": B.kl_gate(
                counts, n_sim=n_sim, seed=seed, null_model="hierarchical"
            ),
        }
    return out


# ---------------------------------------------------------------------------
# 阶段 F：κ 敏感性（收缩强度 → 评分）
# ---------------------------------------------------------------------------


def run_kappa_sweep(draws: np.ndarray, start: int, seed: int) -> dict:
    """固定训练窗、变化 κ，看 holdout log-loss 如何随收缩强度变化。

    ``κ`` 由**边际似然**确定（不调 log-loss），故本扫描是事后诊断，不是调参。
    其中 ``κ=0`` 用 Laplace-MLE 代表「不收缩」。
    """
    counts = _counts(draws[:start])
    kappas = [0.0, 1.0, 10.0, 100.0, 1000.0, 10000.0, 100000.0]
    out: dict[str, dict[str, float]] = {}
    for k in kappas:
        probs = B.laplace_probs(counts) if k == 0.0 else B.posterior_probs(counts, kappa=k).probs
        ll = np.array(
            [float(np.mean(SS.log_score(probs, draws[g]))) for g in range(start, len(draws))]
        )
        br = np.array(
            [float(np.mean(SS.brier_score(probs, draws[g]))) for g in range(start, len(draws))]
        )
        out[str(k)] = {"log_loss": float(ll.mean()), "brier": float(br.mean())}
    best = min(out, key=lambda k: out[k]["log_loss"])
    return {
        "curve": out,
        "best_by_log_loss": best,
        "ml_kappa": float(B.fit_kappa(counts).kappa),
        "note": "κ 由边际似然给出；本曲线仅用于展示收缩强度与评分的关系",
        "holdout_from": int(start),
        "seed": int(seed),
    }


# ---------------------------------------------------------------------------
# 阶段 G：和值倾斜的抽样噪声地板
# ---------------------------------------------------------------------------


def run_tv_noise_floor(
    probs: np.ndarray, n_holdout: int, n_sim: int, seed: int
) -> dict:
    """在「模型为真」的假设下，``n`` 期经验和值分布与模型的 TV 的抽样分布。

    用途：真实数据上观测到 ``TV=0.157`` 时，先回答「这算大吗」——
    若落在噪声地板的 95% 分位内，则只能说明「与模型一致」，不能说明「模型偏了」。
    """
    model_sum = B.digit_sum_pmf(probs)
    rng = np.random.default_rng(int(seed))
    tvs = np.empty(int(n_sim))
    for b in range(int(n_sim)):
        sim = np.stack(
            [rng.choice(B.N_DIGITS, size=int(n_holdout), p=probs[i]) for i in range(probs.shape[0])],
            axis=1,
        )
        tvs[b] = B.tv_distance(model_sum, B.empirical_sum_pmf(sim))
    return {
        "n_holdout": int(n_holdout),
        "n_sim": int(n_sim),
        "mean": float(tvs.mean()),
        "q50": float(np.quantile(tvs, 0.50)),
        "q95": float(np.quantile(tvs, 0.95)),
        "seed": int(seed),
    }


# ---------------------------------------------------------------------------
# 阶段 H：合成数据对照（零假设 size + 备择假设 power）
# ---------------------------------------------------------------------------


def _synth_iid_uniform(n: int, rng: np.random.Generator) -> np.ndarray:
    return rng.integers(0, B.N_DIGITS, size=(n, len(POSITIONS)))


def _synth_position_bias(
    n: int, rng: np.random.Generator, concentration: float = 0.35
) -> np.ndarray:
    """每个位置一个独立 Dirichlet(0.35) 偏置：强位置异质性，边际仍近均匀。"""
    p = rng.dirichlet(np.full(B.N_DIGITS, concentration), size=len(POSITIONS))
    return np.stack(
        [rng.choice(B.N_DIGITS, size=n, p=p[i]) for i in range(len(POSITIONS))], axis=1
    )


def _synth_sum_tilt(
    n: int, rng: np.random.Generator, band_half: int = 2, band_prob: float = 0.5
) -> np.ndarray:
    """和值耦合：``band_prob`` 比例的样本被条件化在 ``|s − 22| ≤ band_half``。

    与「余弦倾斜」相比，这个构造的联合结构**远离**乘积分布（和值双峰），
    而位置边际几乎不变 ⇒ 是检验 M3（和值倾斜）能否把结构捞回来的强对照。
    生成后统一打乱，保证三段切分同分布。
    """
    center = 22
    accepted: list[list[int]] = []
    n_band = int(round(n * band_prob))
    while len(accepted) < n_band:
        cand = rng.integers(0, B.N_DIGITS, size=(max(n, 1024), len(POSITIONS)))
        keep = np.abs(cand.sum(axis=1) - center) <= band_half
        accepted.extend(cand[keep].tolist())
    accepted = accepted[:n_band]
    free = rng.integers(0, B.N_DIGITS, size=(n - n_band, len(POSITIONS))).tolist()
    out = np.asarray(accepted + free, dtype=np.int64)
    # 必须打乱：否则 fit/val/holdout 三段会分别落在「带内样本」与「自由样本」上，
    # 三段不同分布，实验会变成一次不可比的错位比较（本脚本早期就踩过这个坑）。
    return out[rng.permutation(out.shape[0])]


def run_synthetic_control(
    name: str, synth: np.ndarray, seed: int, n_sim_gate: int = 400
) -> dict:
    """在已知真值的合成数据上做同样的评估：门控 size / power，方法优劣是否翻转。

    三段切分：``fit``（前 n−600）/ ``val``（300，选 λ）/ ``holdout``（最后 300，评估）。
    """
    n = synth.shape[0]
    fit_draws = synth[: n - 600]
    val_draws = synth[n - 600 : n - 300]
    hold = synth[n - 300 :]
    counts = _counts(fit_draws)

    arms = {
        "uniform": np.full((len(POSITIONS), B.N_DIGITS), 1.0 / B.N_DIGITS),
        "mle": B.laplace_probs(counts),
        "hdeb": B.posterior_probs(counts).probs,
    }
    metrics = {}
    for arm, probs in arms.items():
        ll = np.array([float(np.mean(SS.log_score(probs, y))) for y in hold])
        metrics[arm] = {"log_loss": float(ll.mean())}

    gate = B.kl_gate(counts, n_sim=n_sim_gate, seed=seed, null_model="pooled")
    gate_hier = B.kl_gate(counts, n_sim=n_sim_gate, seed=seed, null_model="hierarchical")

    model_sum = B.digit_sum_pmf(arms["hdeb"])
    emp_fit = B.empirical_sum_pmf(fit_draws)
    emp_val = B.empirical_sum_pmf(val_draws)
    emp_hold = B.empirical_sum_pmf(hold)
    lam_grid = [0.0, 0.5, 1.0]
    lam_tv = {}
    for lam in lam_grid:
        q_sum = model_sum * B.shrink_ratio(emp_fit, model_sum, lam)
        lam_tv[str(lam)] = B.tv_distance(q_sum / q_sum.sum(), emp_val)
    best_lam = float(min(lam_grid, key=lambda x: lam_tv[str(x)]))
    q_star = model_sum * B.shrink_ratio(emp_fit, model_sum, best_lam)
    q_star = q_star / q_star.sum()

    return {
        "scenario": name,
        "n_total": int(n),
        "metrics_holdout": metrics,
        "hdeb_beats_uniform": bool(
            metrics["hdeb"]["log_loss"] < metrics["uniform"]["log_loss"]
        ),
        "gate": gate,
        "gate_hierarchical": gate_hier,
        "sum_tilt": {
            "lambda_val_tv": lam_tv,
            "lambda_selected": best_lam,
            "tv_holdout_untilted": B.tv_distance(model_sum, emp_hold),
            "tv_holdout_tilted": B.tv_distance(q_star, emp_hold),
            "tv_improvement": B.tv_distance(model_sum, emp_hold) - B.tv_distance(q_star, emp_hold),
        },
    }


def run_synthetic_suite(seed: int) -> dict:
    """三个对照场景：零假设（应判无 edge）+ 位置异质（应判有 edge）+ 和值耦合。"""
    out = {}
    n = 6000
    out["iid_uniform"] = run_synthetic_control(
        "iid_uniform", _synth_iid_uniform(n, np.random.default_rng(seed + 1)), seed
    )
    out["position_bias"] = run_synthetic_control(
        "position_bias", _synth_position_bias(n, np.random.default_rng(seed + 2)), seed
    )
    out["sum_tilted"] = run_synthetic_control(
        "sum_tilted", _synth_sum_tilt(n, np.random.default_rng(seed + 3)), seed
    )
    return out


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="PL5 贝叶斯解码器实验（M1–M4）")
    parser.add_argument("--csv", default=str(REPO_ROOT / "data/processed/pl5_processed.csv"))
    parser.add_argument(
        "--prod-history", default=str(REPO_ROOT / "models/prediction_history.json")
    )
    parser.add_argument("--holdout", type=int, default=300)
    parser.add_argument("--refit-every", type=int, default=25)
    parser.add_argument("--n-sim", type=int, default=1000)
    parser.add_argument("--seed", type=int, default=20261215)
    parser.add_argument(
        "--out-dir", default=str(REPO_ROOT / "deliverables/innovation-2026-12-15")
    )
    args = parser.parse_args(argv)

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    timings: dict[str, float] = {}

    LOGGER.info("[实验] 读取数据 %s", args.csv)
    draws, periods = load_draws(Path(args.csv))
    LOGGER.info("[实验] 共 %d 期：%s → %s", len(draws), periods[0], periods[-1])
    n = len(draws)
    start = n - int(args.holdout)

    # 顺序固定：先做和值倾斜（产出逐期 ratio，供 walk-forward 的 tilted_top8 臂使用）
    t = time.time()
    tilt = run_sum_tilt(draws, start, int(args.holdout), int(args.seed))
    timings["sum_tilt_s"] = time.time() - t

    t = time.time()
    wf = run_walkforward(draws, periods, int(args.holdout), int(args.refit_every))
    timings["walkforward_s"] = time.time() - t
    LOGGER.info("[实验] walk-forward 完成，用时 %.1fs", timings["walkforward_s"])

    t = time.time()
    prod_path = Path(args.prod_history)
    if prod_path.exists():
        prod = load_production_histories(prod_path)
        prod_cmp = run_production_comparison(draws, periods, prod, int(args.seed))
    else:
        prod_cmp = {"note": f"未找到 {prod_path}"}
    timings["production_cmp_s"] = time.time() - t

    t = time.time()
    theory = {
        "theorem1_threshold_optimal_for_expected_hits": check_theorem1(int(args.seed)),
        "theorem2_allocation_rule": check_theorem2(int(args.seed)),
        "counterexamples": collect_counterexamples(int(args.seed)),
    }
    timings["theory_checks_s"] = time.time() - t

    t = time.time()
    gates = run_gates(draws, int(args.seed), int(args.n_sim))
    timings["gates_s"] = time.time() - t

    t = time.time()
    kappa_sweep = run_kappa_sweep(draws, start, int(args.seed))
    tv_floor = run_tv_noise_floor(
        B.posterior_probs(_counts(draws[:start])).probs,
        int(args.holdout) // 2,
        300,
        int(args.seed),
    )
    synth = run_synthetic_suite(int(args.seed))
    timings["controls_s"] = time.time() - t
    LOGGER.info("[实验] 对照实验完成，用时 %.1fs", timings["controls_s"])
    timings["total_s"] = time.time() - t0

    results = {
        "meta": {
            "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "seed": int(args.seed),
            "argv": sys.argv[1:] if argv is None else list(argv),
            "python": sys.version.split()[0],
            "numpy": np.__version__,
            "data": str(Path(args.csv)),
            "n_draws": len(draws),
            "period_range": [periods[0], periods[-1]],
            "timings_s": {k: round(v, 3) for k, v in timings.items()},
            "notes": [
                "walk-forward：第 t 期只用 draws[:t]；为控制 CPU，模型每 refit_every 期重拟合一次",
                "指标复用 src/core/evaluation/strict_scoring.py（与生产口径一致）",
                "总预算统一为 40 = 5 位置 × Top-8，便于与生产 Top-8 口径对齐",
            ],
        },
        "walkforward": {k: v for k, v in wf.items() if not k.startswith("_")},
        "sum_tilt": tilt,
        "production_comparison": prod_cmp,
        "theory_checks": theory,
        "kl_gates": gates,
        "kappa_sweep": kappa_sweep,
        "tv_noise_floor": tv_floor,
        "synthetic_controls": synth,
    }
    with open(out_dir / "results.json", "w", encoding="utf-8") as fh:
        json.dump(results, fh, ensure_ascii=False, indent=2, sort_keys=True, default=_json_default)

    LOGGER.info("[实验] 结果写入 %s（总耗时 %.1fs）", out_dir / "results.json", timings["total_s"])
    print(json.dumps(results["walkforward"]["models"], ensure_ascii=False, indent=2))
    print(json.dumps(results["walkforward"]["decoders"], ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
