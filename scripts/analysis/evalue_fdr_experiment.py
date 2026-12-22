#!/usr/bin/env python3
"""e-值 / e-BH / 流级门 的可复现实验（2026-12-22 轮次）。

四组实验，全部固定种子、可重跑，产物落 ``models/evalue_fdr_experiment.json``：

**E1 真实数据标定**：用 ``data/processed/pl5_processed.csv`` 真跑 ``hypothesis_miner``
的通道，统计真实 |ΔNLL| 分位数（验证裁剪界 c=8 是否够用）、逐通道 e 值、
BH / BY / e-BH 三口径的拒绝数 —— 回答「换 e-BH 会掉多少功率」。

**E2 H0 有效性（Ville）**：单通道零均值流多次重复，统计 ``P(e ≥ 1/α)`` 是否 ≤ α。

**E3 相依下 FDR**：m=120 个强正相关通道（共享潜因子），含 10% 真信号：
比较 BH / BY / e-BH 的经验 FDR 与功效。BH 的 FDR 承诺要求 PRDS，这里刻意破坏它。

**E4 流级 FWER（跨 60 期）**：全零假设下模拟 60 期挖掘，统计「整个流中至少出现
一次假拒绝」的概率：每期 BH / BY / e-BH 与流级 α-分配门（``StreamGateLedger``）。
理论预测：前三者随期数膨胀到 ~1，流级门 ≤ α。

用法：
    python scripts/analysis/evalue_fdr_experiment.py [--reps 200] [--out models/...]
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.core.evaluation import evalue_fdr_gate as ev  # noqa: E402

SEED = 20261222
ALPHA = 0.05
CLIP = ev.DEFAULT_CLIP
KAPPAS = np.asarray(ev.DEFAULT_KAPPA_GRID, dtype=float)


def _vec_log_e_from_stats(delta_sums: np.ndarray, n: int, c: float = CLIP) -> np.ndarray:
    """按通道向量化的固定 κ 混合对数 e 值（与模块闭式一致，见单测）。"""
    c2 = float(c) ** 2
    lam = KAPPAS / c2
    parts = np.outer(-np.asarray(delta_sums, dtype=float) / c2, KAPPAS) - (
        n * (lam**2) * c2 / 8.0
    )[None, :]
    m = parts.max(axis=1, keepdims=True)
    return m[:, 0] + np.log(np.exp(parts - m).mean(axis=1))


def _pvalues(mean: np.ndarray, sd: np.ndarray, n: int) -> np.ndarray:
    """单侧 p 值（H1: 均值 < 0），正态近似；与 proper_scoring_gate 同口径。"""
    se = sd / math.sqrt(n)
    with np.errstate(divide="ignore", invalid="ignore"):
        t = np.where(se > 0, mean / se, 0.0)
    p = 0.5 * np.array([math.erfc(-float(v) / math.sqrt(2.0)) for v in np.ravel(t)])
    return np.clip(p.reshape(np.shape(t)), 1e-300, 1.0)


def _bh_mask(pvals: np.ndarray, alpha: float = ALPHA) -> np.ndarray:
    m = len(pvals)
    order = np.argsort(pvals, kind="stable")
    thr = alpha * (np.arange(1, m + 1)) / m
    passed = pvals[order] <= thr
    k = int(np.max(np.nonzero(passed)[0]) + 1) if passed.any() else 0
    mask = np.zeros(m, dtype=bool)
    mask[order[:k]] = True
    return mask


def _by_mask(pvals: np.ndarray, alpha: float = ALPHA) -> np.ndarray:
    m = len(pvals)
    h_m = float(np.sum(1.0 / np.arange(1, m + 1)))
    order = np.argsort(pvals, kind="stable")
    thr = alpha * (np.arange(1, m + 1)) / (m * h_m)
    passed = pvals[order] <= thr
    k = int(np.max(np.nonzero(passed)[0]) + 1) if passed.any() else 0
    mask = np.zeros(m, dtype=bool)
    mask[order[:k]] = True
    return mask


def _ebh_mask(evals: np.ndarray, alpha: float = ALPHA) -> np.ndarray:
    m = len(evals)
    order = np.argsort(-evals, kind="stable")
    thr = m / (alpha * np.arange(1, m + 1))
    passed = evals[order] >= thr
    k = int(np.max(np.nonzero(passed)[0]) + 1) if passed.any() else 0
    mask = np.zeros(m, dtype=bool)
    mask[order[:k]] = True
    return mask


def experiment_real_data() -> dict:
    """E1：真实数据上的 ΔNLL 量级与三口径拒绝数。"""
    import pandas as pd

    from src.core.evaluation import hypothesis_miner as hm

    path = ROOT / "data" / "processed" / "pl5_processed.csv"
    if not path.exists():
        return {"status": "SKIPPED_NO_DATA", "path": str(path)}
    df = pd.read_csv(path)
    if len(df) < 500:
        return {"status": "SKIPPED_TOO_SHORT", "rows": int(len(df))}
    df = df.sort_values("period").reset_index(drop=True)
    n = len(df)
    d0, d1 = int(n * hm.DISCOVERY_SPAN[0]), int(n * hm.DISCOVERY_SPAN[1])

    per_pos: list[dict] = []
    all_abs: list[float] = []
    tested = 0
    for pos in hm.POSITIONS:
        if pos not in df.columns:
            continue
        digits = df[pos].to_numpy(dtype=int)
        names: list[str] = []
        means: list[float] = []
        sds: list[float] = []
        sums: list[float] = []
        counts: list[int] = []
        for name, keys in hm.candidates(df, pos):
            deltas, _missing = hm._segment_deltas(keys, digits, d0, d1)
            if len(deltas) < 50:
                continue
            arr = np.asarray(deltas, dtype=float)
            names.append(name)
            means.append(float(arr.mean()))
            sds.append(float(arr.std(ddof=1)))
            sums.append(float(arr.sum()))
            counts.append(len(arr))
            if len(all_abs) < 400000:
                all_abs.extend(np.abs(arr).tolist())
            tested += 1
        if not names:
            continue
        pv = _pvalues(np.asarray(means), np.asarray(sds), int(np.median(counts)))
        log_e = _vec_log_e_from_stats(np.asarray(sums), int(np.median(counts)))
        eval_s = np.exp(np.clip(log_e, -700, 700))
        per_pos.append(
            {
                "position": pos,
                "channels": len(names),
                "bh": int(_bh_mask(pv).sum()),
                "by": int(_by_mask(pv).sum()),
                "ebh": int(_ebh_mask(eval_s).sum()),
                "min_mean_delta": round(float(np.min(means)), 6),
                "max_log_e": round(float(np.max(log_e)), 4),
            }
        )

    a = np.asarray(all_abs, dtype=float)
    q = np.percentile(a, [50, 90, 99, 99.9, 100]).round(6).tolist()
    return {
        "status": "OK",
        "rows": int(n),
        "discovery_span": [d0, d1],
        "channels_tested": tested,
        "abs_delta_nll_percentiles": {
            "p50": q[0], "p90": q[1], "p99": q[2], "p999": q[3], "max": q[4],
        },
        "clip": CLIP,
        "clip_fraction": round(float(np.mean(a > CLIP)), 8),
        "per_position": per_pos,
    }


def experiment_ville(reps: int, n: int = 120, sd: float = 0.6) -> dict:
    """E2：单通道 H0 有效性（Ville 界）。"""
    rng = np.random.default_rng(SEED)
    thr = 1.0 / ALPHA
    xs = rng.normal(0.0, sd, size=(reps, n))
    log_e = np.asarray([ev.log_evalue(row)["log_e"] for row in xs])
    hits = int(np.sum(np.exp(np.clip(log_e, -700, 700)) >= thr))
    return {
        "reps": reps, "n": n, "sd": sd, "threshold": thr,
        "empirical_type1": round(hits / reps, 4), "bound": ALPHA,
    }


def _correlated_streams(
    rng: np.random.Generator, m: int, n: int, null: np.ndarray, delta: float, rho: float
) -> np.ndarray:
    """m 个通道的 ΔNLL 序列：共享潜因子 + 私有噪声；非空通道叠加 −δ 均值。"""
    latent = rng.normal(0.0, 1.0, size=n)
    private = rng.normal(0.0, 1.0, size=(m, n))
    base = rho * latent[None, :] + math.sqrt(max(1.0 - rho**2, 0.0)) * private
    xs = 0.35 * base
    xs[~null, :] -= delta
    return xs


def experiment_fdr_power(reps: int, m: int = 120, n: int = 300) -> dict:
    """E3：相依通道下 BH / BY / e-BH 的 FDR 与功效。"""
    rng = np.random.default_rng(SEED + 1)
    out: dict = {}
    for delta in (0.0, 0.1, 0.2):
        fdps: dict[str, list[float]] = {"bh": [], "by": [], "ebh": []}
        pows: dict[str, list[float]] = {"bh": [], "by": [], "ebh": []}
        for _ in range(reps):
            null = np.ones(m, dtype=bool)
            k = int(m * 0.10) if delta > 0 else 0
            if k:
                null[:k] = False
            xs = _correlated_streams(rng, m, n, null, delta, rho=0.7)
            pv = _pvalues(xs.mean(axis=1), xs.std(axis=1, ddof=1), n)
            log_e = _vec_log_e_from_stats(xs.sum(axis=1), n, CLIP)
            evals = np.exp(np.clip(log_e, -700, 700))
            for name, mask in (
                ("bh", _bh_mask(pv)),
                ("by", _by_mask(pv)),
                ("ebh", _ebh_mask(evals)),
            ):
                s = ev.fdr_power(np.nonzero(mask)[0].tolist(), null.tolist())
                fdps[name].append(s["fdp"])
                pows[name].append(s["power"])
        out[f"delta={delta}"] = {
            "fdr": {k: round(float(np.mean(v)), 4) for k, v in fdps.items()},
            "power": {k: round(float(np.mean(v)), 4) for k, v in pows.items()},
        }
    out["settings"] = {"m": m, "n": n, "rho": 0.7, "alpha": ALPHA, "reps": reps}
    return out


def experiment_stream_fwer(reps: int, rounds: int = 60, m: int = 120, n: int = 300) -> dict:
    """E4：全零假设下跨 ``rounds`` 期的流级 FWER（任一假拒绝即失败）。"""
    rng = np.random.default_rng(SEED + 2)
    gate = ev.StreamGateLedger(alpha=ALPHA)
    any_rej = {"bh": 0, "by": 0, "ebh": 0, "stream": 0}
    for _ in range(reps):
        flags = dict.fromkeys(any_rej, False)
        for t in range(1, rounds + 1):
            xs = _correlated_streams(rng, m, n, np.ones(m, dtype=bool), 0.0, rho=0.7)
            pv = _pvalues(xs.mean(axis=1), xs.std(axis=1, ddof=1), n)
            log_e = _vec_log_e_from_stats(xs.sum(axis=1), n, CLIP)
            evals = np.exp(np.clip(log_e, -700, 700))
            if _bh_mask(pv).any():
                flags["bh"] = True
            if _by_mask(pv).any():
                flags["by"] = True
            if _ebh_mask(evals).any():
                flags["ebh"] = True
            if gate.judge(evals.tolist(), t)["rejected"]:
                flags["stream"] = True
        for k, v in flags.items():
            any_rej[k] += int(v)
    return {
        "reps": reps, "rounds": rounds, "m": m,
        "empirical_stream_fwer": {k: round(v / reps, 4) for k, v in any_rej.items()},
        "bound": ALPHA,
        "note": "全零假设：任何拒绝都是假发现，故流级 FWER = P(至少一次拒绝)",
    }


def experiment_power_frontier(m: int = 120) -> dict:
    """E5：e-BH 的样本复杂度前沿 —— 单通道需多少期观测才可能被拒。

    解析式（见理论文档命题 4）：``log e ≈ n·δ²/(2c²) − log|Λ|``，
    e-BH 首门槛 ``log(m/α)``，故 ``n* ≈ 2c²(log(m/α) + log|Λ|)/δ²``。
    """
    thr_log_e = math.log(m / ALPHA)
    rows = []
    for delta in (0.1, 0.2, 0.3, 0.5, 0.8):
        n_star = None
        for n in range(100, 60001, 100):
            info = ev.fixed_mixture_log_evalue_from_stats(-delta * n, n, CLIP)
            if info["log_e"] >= thr_log_e:
                n_star = n
                break
        # 增量上界：max_κ[κδ/c² − κ²/(8c²)] = 2δ²/c²（κ*=4δ），混合损失 log|Λ|
        analytic = CLIP**2 * (thr_log_e + math.log(len(KAPPAS))) / (2 * delta**2)
        rows.append(
            {
                "delta": delta,
                "n_star_grid": n_star,
                "n_star_analytic": int(round(analytic)),
                "log_e_at_n_300": round(
                    ev.fixed_mixture_log_evalue_from_stats(-delta * 300, 300, CLIP)["log_e"], 4
                ),
                "log_e_at_n_3000": round(
                    ev.fixed_mixture_log_evalue_from_stats(-delta * 3000, 3000, CLIP)["log_e"], 4
                ),
            }
        )
    return {"m": m, "threshold_log_e": round(thr_log_e, 4), "clip": CLIP, "rows": rows}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--reps", type=int, default=200)
    ap.add_argument("--out", default="models/evalue_fdr_experiment.json")
    args = ap.parse_args()

    print("[E1] 真实数据标定 ...")
    e1 = experiment_real_data()
    print("     ", json.dumps(e1, ensure_ascii=False)[:500])

    print("[E2] H0 有效性（Ville）...")
    e2 = experiment_ville(reps=min(max(args.reps * 5, 500), 2000))
    print("     ", e2)

    print("[E3] 相依下 FDR / 功效 ...")
    e3 = experiment_fdr_power(reps=max(args.reps // 4, 20))
    print("     ", json.dumps(e3, ensure_ascii=False))

    print("[E4] 流级 FWER（60 期）...")
    e4 = experiment_stream_fwer(reps=max(args.reps // 8, 10))
    print("     ", json.dumps({k: v for k, v in e4.items() if k != "note"}, ensure_ascii=False))

    print("[E5] e-BH 样本复杂度前沿 ...")
    e5 = experiment_power_frontier()
    print("     ", json.dumps(e5, ensure_ascii=False))

    payload = {
        "generated_at": "2026-12-22",
        "seed": SEED,
        "alpha": ALPHA,
        "clip": CLIP,
        "kappa_grid": list(KAPPAS),
        "E1_real_data": e1,
        "E2_ville": e2,
        "E3_fdr_power": e3,
        "E4_stream_fwer": e4,
        "E5_power_frontier": e5,
    }
    out = ROOT / args.out
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\n[done] -> {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
