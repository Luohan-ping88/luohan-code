"""W5 · 覆盖设计的随机占优定理与 CVaR 决策层（场景应用 / 核心计算）。

2026-12-25 的命题 3 只证明了期望覆盖的上界 C(S) ≤ min(k,10)/2 与对角构造达到上界。
本轮把它加强为**逐点随机占优**：对任意 k 注票集 S，令 d_j(S) 为第 j 位用到的不同数字数，
则 1 ≤ d_j(S) ≤ min(k,10)，且覆盖率 C(S)=Σ_j 1{D_j∈A_j(S)} 是独立 Bernoulli(d_j/10) 之和。
用同一组 U_j 耦合可得
    C(S) ≤_st C(对角 k 注) ~ Binomial(5, min(k,10)/10)
因此对角设计同时最大化期望覆盖、P(C≥m)（任意 m）与任意单调风险度量（含低尾 CVaR）。
本脚本做精确枚举验证 + 真实数据复核 + 与仓库 coverage_optimizer 交叉验证。
"""

from __future__ import annotations

import itertools
import math
import time

import numpy as np

import common as C


def poisson_binomial(ds: tuple[int, ...]) -> list[float]:
    """独立 Bernoulli(d_j/10) 之和的精确分布（长度 6）。"""
    dist = [1.0]
    for dj in ds:
        p = dj / 10.0
        new = [0.0] * (len(dist) + 1)
        for i, v in enumerate(dist):
            new[i] += v * (1 - p)
            new[i + 1] += v * p
        dist = new
    return dist


def tail_probs(dist: list[float]) -> dict[str, float]:
    return {f"P_ge{m}": round(float(sum(dist[m:])), 6) for m in range(1, 6)}


def lower_cvar(dist: list[float], alpha: float) -> float:
    """低尾 CVaR：最差 alpha 分位的平均覆盖（离散分布按分位点插值）。"""
    mass = 0.0
    acc = 0.0
    for c, p in enumerate(dist):
        take = min(p, alpha - mass)
        if take <= 0:
            break
        acc += c * take
        mass += take
    return acc / alpha if alpha > 0 else 0.0


def main() -> None:
    t_start = time.time()
    d = C.load_draws()
    n = len(d)
    payload: dict = {"workflow": "W5 coverage stochastic dominance + CVaR",
                     "env": C.dump_env(), "n_draws": n}

    # ---------- 精确枚举：k=1..10，所有 d_j ∈ [1,k]^5
    enum = {}
    for k in range(1, 11):
        diag = tuple([k] * 5)
        diag_dist = poisson_binomial(diag)
        best_ge = {m: 0.0 for m in range(1, 6)}
        best_mean = 0.0
        argmax = {m: None for m in range(1, 6)}
        n_designs = 0
        for ds in itertools.product(range(1, k + 1), repeat=5):
            n_designs += 1
            dist = poisson_binomial(ds)
            mean = sum(c * p for c, p in enumerate(dist))
            best_mean = max(best_mean, mean)
            for m in range(1, 6):
                v = sum(dist[m:])
                if v > best_ge[m] + 1e-12:
                    best_ge[m] = v
                    argmax[m] = ds
        enum[str(k)] = {
            "n_designs": n_designs,
            "diag": list(diag),
            "diag_distribution": [round(p, 6) for p in diag_dist],
            "diag_mean": round(sum(c * p for c, p in enumerate(diag_dist)), 6),
            "diag_tails": tail_probs(diag_dist),
            "diag_cvar_0.10": round(lower_cvar(diag_dist, 0.10), 6),
            "diag_cvar_0.25": round(lower_cvar(diag_dist, 0.25), 6),
            "max_mean_over_designs": round(best_mean, 6),
            "max_tail_over_designs": {f"P_ge{m}": round(best_ge[m], 6) for m in range(1, 6)},
            "argmax_designs": {f"P_ge{m}": list(argmax[m]) if argmax[m] else None for m in range(1, 6)},
            "dominates_all": bool(
                abs(best_mean - sum(c * p for c, p in enumerate(diag_dist))) < 1e-9
                and all(abs(best_ge[m] - sum(diag_dist[m:])) < 1e-9 for m in range(1, 6))
            ),
        }
    payload["exact_enumeration"] = enum

    # ---------- 真实数据复核（对角设计）
    real = {}
    for k in (1, 3, 5, 6, 8, 10):
        tickets = [tuple([i] * 5) for i in range(k)]
        cov = np.zeros(n, dtype=np.int64)
        for j in range(5):
            used = {t[j] for t in tickets}
            cov += np.isin(d.digits[:, j], list(used)).astype(np.int64)
        dist = poisson_binomial(tuple([k] * 5))
        lo, hi = C.wilson_ci(int(cov.sum()), 5 * n)
        real[str(k)] = {
            "theory_mean": round(sum(c * p for c, p in enumerate(dist)), 4),
            "empirical_mean": round(float(cov.mean()), 4),
            "empirical_ci95": [round(lo * 5, 4), round(hi * 5, 4)],
            "empirical_distribution": [round(float((cov == m).mean()), 6) for m in range(6)],
            "theory_distribution": [round(p, 6) for p in dist],
            "tail_counts": {f"ge{m}": int(np.sum(cov >= m)) for m in range(1, 6)},
            "empirical_cvar_0.10": round(float(np.mean(np.sort(cov)[: max(1, int(0.10 * n))])), 4),
            "theory_cvar_0.10": round(lower_cvar(dist, 0.10), 4),
        }
    payload["real_data"] = real

    # ---------- 与仓库 coverage_optimizer 交叉验证
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))  # 仓库根
    try:
        from src.core.evaluation.coverage_optimizer import describe

        payload["repo_crosscheck"] = describe([8, 8, 8, 8, 8])
    except Exception as exc:  # 只报告，不掩盖
        payload["repo_crosscheck"] = {"error": f"{type(exc).__name__}: {exc}"}

    # ---------- k>10：10 注对角即可保证覆盖率 = 5
    dist10 = poisson_binomial(tuple([10] * 5))
    payload["k_ge_10"] = {
        "diag10_distribution": [round(p, 6) for p in dist10],
        "p_full_coverage": round(dist10[5], 6),
        "note": "k>=10 时对角 10 注使每位 d_j=10，覆盖率恒为 5（上界），额外票不再改变覆盖",
    }

    payload["elapsed_seconds"] = round(time.time() - t_start, 1)
    C.write_json("w5_coverage_cvar.json", payload)

    for k in ("1", "5", "8", "10"):
        e = enum[k]
        print(f"[k={k}] designs={e['n_designs']} diag_mean={e['diag_mean']} max_mean={e['max_mean_over_designs']} dominates_all={e['dominates_all']} diag_tails={e['diag_tails']}")
    for k, row in real.items():
        print(f"[real k={k}] theory={row['theory_mean']} empirical={row['empirical_mean']} CI={row['empirical_ci95']}")
    print("[repo]", payload["repo_crosscheck"])
    print("elapsed", payload["elapsed_seconds"])


if __name__ == "__main__":
    main()
