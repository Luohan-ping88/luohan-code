#!/usr/bin/env python3
"""scripts/research/run_eprocess_experiment.py

可复现实验（2026-12-16）：验证 ``src/research/pl5_eprocess_gate.py`` 的
任意时刻有效序贯证据门控（E1 混合似然比鞅 / E2 Dirichlet 混合贝叶斯因子）。

四个阶段
--------
A 零假设校准：纯均匀数据上 E1/E2 的实际误报率是否 ≤ 名义 ``α``（Ville 不等式）。
A2 窥视膨胀：固定样本量 G 检验「每期都看一眼」时误报率随期数上升（反衬 e-process）。
B 功效与延迟：方向已知（E1 预烧窗指定）vs 方向未知（E2 通用）的检出时间；
   B2 给出「用后验期数据估 q」导致误报率膨胀的数值反例。
C 真实数据：对 ``data/processed/pl5_processed.csv`` 全历史跑 E2，并做滚动窗 E1，
   给出任意时刻有效 p 值；与固定样本量单次检验对照。

用法（仓库根目录）::

    nice -n 15 .venv/bin/python scripts/research/run_eprocess_experiment.py

产物：``deliverables/innovation-2026-12-16/results.json``（含 seed / 参数 / 全部数字）；
运行日志走仓库统一 logger（``logs/system.log``）。所有随机性来自显式 seed，可逐位复算。
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from src.core.utils.logger import get_logger  # noqa: E402
from src.research import pl5_eprocess_gate as E  # noqa: E402

LOGGER = get_logger("PL5.research_run_eprocess")
POSITIONS = E.POSITIONS
SEED = 20261216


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


def _json_default(obj):
    if isinstance(obj, np.integer):
        return int(obj)
    if isinstance(obj, np.floating):
        return float(obj)
    if isinstance(obj, np.bool_):
        return bool(obj)
    if isinstance(obj, np.ndarray):
        return obj.tolist()
    raise TypeError(f"不可序列化的对象: {type(obj)!r}")


# ---------------------------------------------------------------------------
# A / A2：校准与窥视膨胀
# ---------------------------------------------------------------------------


def stage_a_calibration(trials: int, n_periods: int, burn_in: int) -> dict:
    """E1/E2 在两个名义水平下的实际误报率（应 ≤ α）。"""
    out = {}
    for alpha in (0.05, 0.01):
        t0 = time.time()
        res = E.simulate_null_fpr(
            alpha=alpha, n_periods=n_periods, trials=trials, seed=SEED, burn_in=burn_in
        )
        res["elapsed_s"] = round(time.time() - t0, 3)
        res["ville_ok"] = bool(res["e1_fpr"] <= alpha and res["e2_fpr"] <= alpha)
        LOGGER.info(
            "A α=%.2f → E1 FPR=%.4f, E2 FPR=%.4f (名义 %.2f, %d trial)",
            alpha,
            res["e1_fpr"],
            res["e2_fpr"],
            alpha,
            trials,
        )
        out[f"alpha_{alpha}"] = res
    return out


def stage_a2_peeking(trials: int, horizons: list[int]) -> dict:
    """固定样本量 G 检验在连续窥视下的误报率曲线。"""
    out = {"alpha": 0.05, "trials": trials, "curve": []}
    for n in horizons:
        res = E.fixed_n_gate_fpr(n_periods=n, alpha=0.05, trials=trials, seed=SEED)
        out["curve"].append({"n_periods": n, "fpr": res["fpr"]})
        LOGGER.info("A2 固定 n=%d 每期窥视 → 实际误报 %.4f (名义 0.05)", n, res["fpr"])
    return out


# ---------------------------------------------------------------------------
# B：功效 / 延迟 / 反例
# ---------------------------------------------------------------------------


def _biased_position_prob(strength: float = 0.25) -> np.ndarray:
    """位置 0 的数字 0 概率为 ``strength``，其余数字均分（其余位置均匀）。"""
    p = np.full(E.N_DIGITS, (1.0 - strength) / (E.N_DIGITS - 1))
    p[0] = strength
    return p


def _simulate_arm(
    arm: str,
    probs: np.ndarray,
    n_paths: int,
    burn_in: int,
    horizon: int,
    alpha: float,
    seed: int,
    burn_from_null: bool = False,
) -> dict:
    """单臂蒙特卡洛：返回检出率、首次越界时间的中位数与分位数。"""
    rng = np.random.default_rng(int(seed))
    n_pos = len(POSITIONS)
    thr = E.ville_threshold(alpha)
    crossings: list[int] = []
    for _ in range(int(n_paths)):
        uniform = np.tile(E.uniform_probs(n_pos)[0], (n_pos, 1))
        burn_probs = uniform if burn_from_null else probs
        burn_draws = np.stack(
            [rng.choice(E.N_DIGITS, size=burn_in, p=burn_probs[i]) for i in range(n_pos)],
            axis=1,
        )
        post = np.stack(
            [rng.choice(E.N_DIGITS, size=horizon, p=probs[i]) for i in range(n_pos)], axis=1
        )
        if arm == "e1":
            burn = np.stack(
                [np.bincount(burn_draws[:, i], minlength=E.N_DIGITS) for i in range(n_pos)]
            ).astype(np.float64)
            alts = E.mixture_alternatives_from_counts(burn)
            path = E.mixture_path_e_values(alts, post)
        elif arm == "e2":
            path = np.exp(np.minimum(E.dirichlet_log_bf_path(post, kappas=(1.0, 10.0, 100.0)), 700.0))
        else:
            raise ValueError(f"未知 arm: {arm}")
        idx = E.first_crossing(path, thr)
        crossings.append(-1 if idx is None else idx)
    arr = np.asarray(crossings, dtype=np.int64)
    hit = arr >= 0
    detected = arr[hit]
    return {
        "arm": arm,
        "n_paths": int(n_paths),
        "detection_rate": float(hit.mean()),
        "median_crossing": float(np.median(detected) + 1) if detected.size else None,
        "q25_crossing": float(np.quantile(detected, 0.25) + 1) if detected.size else None,
        "q75_crossing": float(np.quantile(detected, 0.75) + 1) if detected.size else None,
        "alpha": float(alpha),
        "burn_in": int(burn_in),
        "horizon": int(horizon),
        "burn_from_null": bool(burn_from_null),
    }


def stage_b_power(n_paths: int, burn_in: int, horizon: int) -> dict:
    """方向已知 vs 方向未知；以及「预烧窗来自零假设（变点场景）」的失效对照。"""
    n_pos = len(POSITIONS)
    probs = np.tile(E.uniform_probs(n_pos)[0], (n_pos, 1))
    probs[0] = _biased_position_prob(0.25)
    rate_known = E.growth_rate(probs[0], probs[0])
    rate_uniform_q = E.growth_rate(probs[0], np.full(E.N_DIGITS, 0.1))

    arms = {
        "e1_known_direction": _simulate_arm(
            "e1", probs, n_paths, burn_in, horizon, 0.05, SEED + 11
        ),
        "e2_universal": _simulate_arm("e2", probs, n_paths, burn_in, horizon, 0.05, SEED + 12),
        "e1_change_point_burn_null": _simulate_arm(
            "e1", probs, n_paths, burn_in, horizon, 0.05, SEED + 13, burn_from_null=True
        ),
    }
    return {
        "alternative": {
            "desc": "位置0数字0概率0.25，其余数字均分；位置1-4均匀",
            "rate_known_direction": float(rate_known),
            "rate_if_q_uniform": float(rate_uniform_q),
        },
        "theoretical_bound_known": E.detection_delay_bound(
            rate_known, alpha=0.05, n_alternatives=15
        ),
        "arms": arms,
    }


def stage_b2_in_sample_counterexample(trials: int, burn_in: int, horizon: int) -> dict:
    """反例：把后验期数据本身拿来估 q（in-sample），Ville 保证失效、误报率膨胀。"""
    rng = np.random.default_rng(SEED + 21)
    n_pos = len(POSITIONS)
    thr = E.ville_threshold(0.05)
    hit = 0
    for _ in range(int(trials)):
        # 全部来自零假设（均匀），但 q 用整段（含监控窗）数据估 —— 典型的非法做法
        stream = rng.integers(0, E.N_DIGITS, size=(int(burn_in) + int(horizon), n_pos))
        counts = np.stack(
            [np.bincount(stream[:, i], minlength=E.N_DIGITS) for i in range(n_pos)]
        ).astype(np.float64)
        alts = E.mixture_alternatives_from_counts(counts)
        path = E.mixture_path_e_values(alts, stream[int(burn_in) :])
        hit += int(np.any(path >= thr))
    return {
        "trials": int(trials),
        "fpr": float(hit / max(int(trials), 1)),
        "nominal": 0.05,
        "horizon": int(horizon),
        "burn_in": int(burn_in),
        "note": "q 用含监控窗的数据估计 ⇒ 鞅性破坏，误报率远超名义水平",
    }


# ---------------------------------------------------------------------------
# C：真实数据
# ---------------------------------------------------------------------------


def _g_test(draws: np.ndarray) -> dict:
    """固定样本量 G 检验（单次、不看中间结果）：``2·Σ N_i·KL(p̂_i‖u)`` vs χ²_{45}。"""
    n_pos = draws.shape[1]
    counts = np.stack(
        [np.bincount(draws[:, i], minlength=E.N_DIGITS) for i in range(n_pos)]
    ).astype(np.float64)
    n_i = counts.sum(axis=1)
    mle = counts / n_i[:, None]
    with np.errstate(divide="ignore", invalid="ignore"):
        kl = np.sum(np.where(mle > 0, mle * np.log(np.maximum(mle, E.EPS) * E.N_DIGITS), 0.0), axis=1)
    stat = 2.0 * float(np.sum(n_i * kl))
    crit = E.chi2_quantile(E.N_DIGITS * n_pos, 0.05)
    return {
        "statistic": stat,
        "crit_95": float(crit),
        "reject_95": bool(stat > crit),
        "n_periods": int(draws.shape[0]),
        "mle_position0": mle[0].tolist(),
    }


def stage_c_real(draws: np.ndarray, periods: list[str], kappas: tuple[float, ...]) -> dict:
    """真实数据：E2 全历史 + 任意时刻有效 p；滚动窗 E1 与固定窗 E1。"""
    log_bf = E.dirichlet_log_bf_path(draws, kappas=kappas)
    e_path = np.exp(np.minimum(log_bf, 700.0))
    avp = E.always_valid_p_value(e_path)
    crossing = E.first_crossing(e_path, E.ville_threshold(0.05))
    crossing01 = E.first_crossing(e_path, E.ville_threshold(0.01))
    best_t = int(np.argmax(e_path))
    last = len(periods) - 1

    # 滚动窗 E1（每个窗口前 1000 期作独立预烧窗）
    window, burn = 250, 1000
    roll = []
    start = burn
    while start + window <= len(draws):
        b = draws[start - burn : start]
        counts = np.stack(
            [np.bincount(b[:, i], minlength=E.N_DIGITS) for i in range(len(POSITIONS))]
        ).astype(np.float64)
        alts = E.mixture_alternatives_from_counts(counts)
        path = E.mixture_path_e_values(alts, draws[start : start + window])
        roll.append(
            {
                "start_period": periods[start],
                "end_period": periods[start + window - 1],
                "max_e": float(np.max(path)),
                "crossed": bool(np.max(path) >= E.ville_threshold(0.05)),
            }
        )
        start += window
    n_cross = sum(1 for r in roll if r["crossed"])

    return {
        "e2_kappas": list(kappas),
        "e2_max_log_bf": float(np.max(log_bf)),
        "e2_max_e": float(e_path[best_t]),
        "e2_max_e_period": periods[best_t],
        "e2_final_log_bf": float(log_bf[last]),
        "e2_final_e": float(e_path[last]),
        "e2_always_valid_p_final": float(avp[last]),
        "e2_crossing_alpha05": (None if crossing is None else periods[crossing]),
        "e2_crossing_alpha01": (None if crossing01 is None else periods[crossing01]),
        "e2_period0_bias_final": float(np.max(e_path[last:])),
        "e1_rolling_windows": len(roll),
        "e1_rolling_crossings": int(n_cross),
        "e1_rolling_max_e": float(max((r["max_e"] for r in roll), default=1.0)),
        "e1_rolling_detail": roll[-10:],
        "g_test_full_history": _g_test(draws),
        "n_periods": int(len(draws)),
        "first_period": periods[0],
        "last_period": periods[last],
    }


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------


def main() -> int:
    ap = argparse.ArgumentParser(description="anytime-valid 序贯证据门控实验")
    ap.add_argument("--csv", default="data/processed/pl5_processed.csv")
    ap.add_argument("--out-dir", default="deliverables/innovation-2026-12-16")
    ap.add_argument("--trials", type=int, default=1000)
    ap.add_argument("--n-periods", type=int, default=300)
    ap.add_argument("--burn-in", type=int, default=800)
    ap.add_argument("--power-paths", type=int, default=300)
    ap.add_argument("--power-horizon", type=int, default=200)
    ap.add_argument("--seed", type=int, default=SEED)
    args = ap.parse_args()

    out_dir = REPO_ROOT / args.out_dir
    out_dir.mkdir(parents=True, exist_ok=True)
    t_all = time.time()

    draws, periods = load_draws(REPO_ROOT / args.csv)
    LOGGER.info("数据: %s 期 ~ %s 期, 共 %d 期", periods[0], periods[-1], len(draws))

    results: dict = {
        "meta": {
            "script": "scripts/research/run_eprocess_experiment.py",
            "module": "src/research/pl5_eprocess_gate.py",
            "seed": int(args.seed),
            "data": str(args.csv),
            "n_draws": int(len(draws)),
            "created": time.strftime("%Y-%m-%d %H:%M:%S"),
        }
    }

    results["A_calibration"] = stage_a_calibration(args.trials, args.n_periods, args.burn_in)
    results["A2_peeking_inflation"] = stage_a2_peeking(args.trials, [200, 400, 800, 1600])
    results["B_power"] = stage_b_power(args.power_paths, args.burn_in, args.power_horizon)
    results["B2_in_sample_counterexample"] = stage_b2_in_sample_counterexample(
        max(args.trials // 2, 200), args.burn_in, args.power_horizon
    )
    results["C_real_data"] = stage_c_real(draws, periods, (1.0, 10.0, 100.0))
    results["meta"]["elapsed_s"] = round(time.time() - t_all, 2)

    out = out_dir / "results.json"
    with open(out, "w", encoding="utf-8") as fh:
        json.dump(results, fh, ensure_ascii=False, indent=2, default=_json_default)
    LOGGER.info("结果写入 %s（用时 %.1fs）", out, results["meta"]["elapsed_s"])
    print(json.dumps({k: v for k, v in results.items() if k != "C_real_data"}, ensure_ascii=False,
                     indent=2, default=_json_default)[:4000])
    print("C_real_data:", json.dumps(
        {k: v for k, v in results["C_real_data"].items() if k != "e1_rolling_detail"},
        ensure_ascii=False, indent=2, default=_json_default))
    return 0


if __name__ == "__main__":
    sys.exit(main())
