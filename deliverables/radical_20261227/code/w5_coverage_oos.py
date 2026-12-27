"""W5 · 非均匀边际下的覆盖设计严格样本外检验 + CVaR（承路线图 B3）。

场景：给定每期预算 k 注（每个位置给 k 个号，笛卡尔积），选一组数字集合 S_j。
命题 16（已知边际下的随机占优）：若 5 个位置独立、位置 j 的数字分布为 π_j，
则「每位置取概率最大的 k 个数字」的设计使命中位数 H 一阶随机占优（从而最大化
E[H] 与全部尾概率 P(H≥m) 以及 CVaR）。
命题 16′（估计误差的遗憾界）：用 T 期样本的频率估计 π̂ 做 plug-in 设计，
以概率 ≥1-δ，
    E[H*(π)] - E[H(π̂)] ≤ 2k · Σ_j max_d |π̂_j(d) - π_j(d)|
                       ≤ 10k · sqrt(log(20/δ)/(2T)).
实验：前 5000 期估计 π̂，后 2822 期严格样本外比较 top-π 设计 vs 固定对角设计
（数字 1..k）vs 固定数字 0..k-1，报告覆盖率差、CVaR 与配对检验。
"""

from __future__ import annotations

import math
import time

import numpy as np

import common as C


def design_top_pi(pi: np.ndarray, k: int) -> list[list[int]]:
    """pi shape (5,10) → 每位置概率最大的 k 个数字（降序取前 k）。"""
    return [list(map(int, np.argsort(-pi[j])[:k])) for j in range(5)]


def design_fixed(k: int, offset: int = 1) -> list[list[int]]:
    return [[(offset + i) % 10 for i in range(k)] for _ in range(5)]


def coverage_per_draw(digits: np.ndarray, design: list[list[int]]) -> np.ndarray:
    n = len(digits)
    hit = np.zeros(n, dtype=np.int64)
    for j in range(5):
        hit += np.isin(digits[:, j], design[j]).astype(np.int64)
    return hit


def cvar_lower(values: np.ndarray, alpha: float = 0.10) -> float:
    """下尾 CVaR：最差 alpha 质量上的平均命中位数。"""
    n = len(values)
    m = max(1, int(math.ceil(alpha * n)))
    s = np.sort(values)
    return float(s[:m].mean())


def main() -> None:
    t0 = time.time()
    d = C.load_draws()
    n = len(d)
    digits = d.digits.astype(np.int64)
    T = 5000
    train = digits[:T]
    test = digits[T:]
    n_test = len(test)

    pi_hat = np.zeros((5, 10), dtype=np.float64)
    for j in range(5):
        pi_hat[j] = np.bincount(train[:, j], minlength=10) / T

    payload: dict = {
        "workflow": "W5 non-uniform coverage OOS + CVaR (B3)",
        "env": C.dump_env(),
        "n_draws": n,
        "train_n": T,
        "test_n": n_test,
        "train_period_range": [d.period[0], d.period[T - 1]],
        "test_period_range": [d.period[T], d.period[-1]],
        "pi_hat": [[round(float(v), 5) for v in row] for row in pi_hat],
    }

    # 边际频率偏差检验（训练段）：每位置 χ² 均匀检验
    from scipy.stats import chisquare

    chi = []
    for j in range(5):
        counts = np.bincount(train[:, j], minlength=10)
        stat, p = chisquare(counts)
        chi.append({"position": C.POSITIONS[j], "chi2": round(float(stat), 3), "p": round(float(p), 4)})
    payload["train_marginal_chi2"] = chi

    results: dict = {}
    for k in range(1, 11):
        designs = {
            "top_pi": design_top_pi(pi_hat, k),
            "fixed_1_to_k": design_fixed(k, 1),
            "fixed_0_to_k-1": design_fixed(k, 0),
        }
        row = {}
        covs = {}
        for name, des in designs.items():
            hit = coverage_per_draw(test, des)
            covs[name] = hit
            row[name] = {
                "mean_coverage": round(float(hit.mean()), 4),
                "se": round(float(hit.std(ddof=1) / math.sqrt(n_test)), 4),
                "cvar_10pct": round(cvar_lower(hit, 0.10), 4),
                "p_ge3": round(float((hit >= 3).mean()), 4),
                "p_ge4": round(float((hit >= 4).mean()), 4),
                "p_all5": round(float((hit == 5).mean()), 5),
            }
        diff = covs["top_pi"] - covs["fixed_1_to_k"]
        mean_diff = float(diff.mean())
        se_diff = float(diff.std(ddof=1) / math.sqrt(n_test))
        row["diff_top_pi_minus_fixed_1_to_k"] = {
            "mean": round(mean_diff, 4),
            "se": round(se_diff, 4),
            "t_stat": round(mean_diff / se_diff, 4) if se_diff > 0 else 0.0,
        }
        results[str(k)] = row
    payload["results"] = results

    # 命题 16′ 数值界（T=5000, δ=0.05, k=8）
    delta = 0.05
    eps_bound = math.sqrt(math.log(20.0 / delta) / (2.0 * T))
    payload["regret_bound"] = {
        "T": T,
        "delta": delta,
        "hoeffding_eps": round(eps_bound, 5),
        "bound_k8": round(10 * 8 * eps_bound, 4),
        "note": "命题 16′：plug-in top-π 相对真实 top-π 的期望覆盖遗憾上界",
    }

    # 历史频率是否偏离均匀（全期）：最大偏差与标准误
    full_pi = np.zeros((5, 10))
    for j in range(5):
        full_pi[j] = np.bincount(digits[:, j], minlength=10) / n
    max_dev = float(np.max(np.abs(full_pi - 0.1)))
    se_uniform = math.sqrt(0.1 * 0.9 / n)
    payload["full_period_uniformity"] = {
        "max_abs_dev": round(max_dev, 5),
        "se_if_uniform": round(se_uniform, 5),
        "z": round(max_dev / se_uniform, 3),
        "expected_max_of_50_normal": round(2.25, 3),
    }

    # 事前登记预言（B3）：OOS 覆盖率差 < 1 个标准误（历史频率无可利用）
    k8 = results["8"]["diff_top_pi_minus_fixed_1_to_k"]
    payload["preregistered_B3"] = {
        "prediction": "k=8 OOS |diff| < 1 SE (no exploitable historical frequency)",
        "observed_diff": k8["mean"],
        "observed_se": k8["se"],
        "verdict": "CONFIRMED" if abs(k8["mean"]) < k8["se"] else "REFUTED",
    }
    payload["elapsed_s"] = round(time.time() - t0, 2)
    C.write_json("w5_coverage_oos.json", payload)
    print(f"[W5] done in {payload['elapsed_s']}s")
    for k in ("1", "3", "6", "8", "10"):
        print(f"[W5] k={k}:", {kk: vv for kk, vv in results[k].items() if kk in ("top_pi", "fixed_1_to_k", "diff_top_pi_minus_fixed_1_to_k")})
    print("[W5] prereg:", payload["preregistered_B3"])


if __name__ == "__main__":
    main()
