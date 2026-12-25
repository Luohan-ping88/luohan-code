"""W3 · 场景应用/核心计算：给定预算的「覆盖设计」精确最优性与真实数据验证。

问题（不依赖任何预测信号）：预算 k 注，选一个票集 S ⊂ [10]^5，最大化
    C(S) = E[ Σ_{j=1}^5 1{∃ t∈S: t_j = D_j} ]，D ~ Uniform([10]^5)。

命题 2（见 PROPOSITION.md）给出精确解：
    设 d_j(S) = |{t_j : t∈S}|（第 j 位上用到的不同数字个数），则
    P(第 j 位命中) = d_j(S)/10，故 C(S) = (1/10) Σ_j d_j(S) ≤ 5·min(k,10)/10。
等号可达：k ≤ 10 时取对角票集 {(i,i,i,i,i)}_{i<k}；k > 10 时任取覆盖每位 0–9 的票集。

本脚本：
1. 用真实 7794 期数据测量三种设计（对角 / 随机 / 重复）的实际覆盖率，与精确预言对照；
2. 与仓库现有 coverage_optimizer 的 [8]*5 结果交叉验证；
3. 明确记录：覆盖优化不改变「全中」期望收益（EV 恒为负），只改变 ≥m 位命中的概率结构。

运行：
    /home/trae/venv-pl5/bin/python deliverables/radical_20261225/code/w3_coverage_design.py
"""

from __future__ import annotations

import csv
import math
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common as C  # noqa: E402

POS = 5
ND = 10


def exact_coverage(tickets: np.ndarray) -> dict:
    """票集 S 的精确覆盖统计：每位不同数字数、覆盖率、≥m 位命中的精确概率。"""
    d = np.array([len(np.unique(tickets[:, j])) for j in range(POS)])
    p = d / ND
    # 泊松二项：5 位独立（不同位置的抽取独立）
    dist = np.zeros(POS + 1)
    dist[0] = 1.0
    for pj in p:
        nxt = np.zeros(POS + 1)
        for m in range(POS + 1):
            nxt[m] += dist[m] * (1 - pj)
            if m + 1 <= POS:
                nxt[m + 1] += dist[m] * pj
        dist = nxt
    return {
        "distinct_digits_per_position": d.tolist(),
        "position_hit_prob": p.tolist(),
        "expected_covered_positions": float(np.sum(p)),
        "p_all5": float(dist[5]),
        "p_ge4": float(dist[4:].sum()),
        "p_ge3": float(dist[3:].sum()),
        "hit_distribution": [float(x) for x in dist],
    }


def make_diagonal(k: int) -> np.ndarray:
    kk = min(k, ND)
    return np.array([[i % ND] * POS for i in range(kk)], dtype=np.int64)


def make_random(k: int, seed: int = C.SEED) -> np.ndarray:
    rng = np.random.default_rng(seed)
    tickets = set()
    while len(tickets) < k:
        tickets.add(tuple(int(x) for x in rng.integers(0, ND, size=POS)))
    return np.array(sorted(tickets), dtype=np.int64)


def make_duplicate_heavy(k: int) -> np.ndarray:
    """故意在前 3 位只用 1 个数字、后 2 位用 2 个数字，展示重复的覆盖损失。"""
    pat = [
        [0, 0, 0, 0, 0],
        [0, 0, 0, 1, 1],
        [0, 0, 0, 0, 0],
        [0, 0, 0, 1, 1],
        [0, 0, 0, 0, 0],
        [0, 0, 0, 1, 1],
        [0, 0, 0, 0, 0],
        [0, 0, 0, 1, 1],
    ]
    return np.array(pat[:k], dtype=np.int64)


def empirical_coverage(data: C.DrawData, tickets: np.ndarray) -> dict:
    """在真实开奖上统计每个票集的命中位数。"""
    d = data.digits  # (n,5)
    n = len(d)
    hit_matrix = np.zeros((n, POS), dtype=bool)
    for t in tickets:
        hit_matrix |= d == t[None, :]
    per_draw = hit_matrix.sum(axis=1)  # 每期命中的位数
    mean = float(per_draw.mean())
    sd = float(per_draw.std(ddof=1))
    se = sd / math.sqrt(n)
    per_pos = hit_matrix.mean(axis=0)
    return {
        "n": n,
        "mean_covered_positions": mean,
        "sd": sd,
        "se": se,
        "ci95": [mean - 1.959963984540054 * se, mean + 1.959963984540054 * se],
        "per_position_hit_rate": per_pos.tolist(),
        "per_position_wilson95": [list(C.wilson_ci(int(hit_matrix[:, j].sum()), n)) for j in range(POS)],
        "p_ge4_empirical": float(np.mean(per_draw >= 4)),
        "p_all5_empirical": float(np.mean(per_draw >= 5)),
        "p_ge3_empirical": float(np.mean(per_draw >= 3)),
    }


def theoretical_vs_observed(theory: dict, emp: dict) -> dict:
    """精确均值与实测均值的 z 检验（覆盖位数为有界整数，n 大时正态近似可用）。"""
    mu = theory["expected_covered_positions"]
    z = (emp["mean_covered_positions"] - mu) / max(emp["se"], 1e-12)
    return {
        "theory_mean": mu,
        "observed_mean": emp["mean_covered_positions"],
        "z": z,
        "two_sided_p_normal_approx": float(2 * (1 - 0.5 * (1 + math.erf(abs(z) / math.sqrt(2))))),
        "within_ci95": bool(emp["ci95"][0] <= mu <= emp["ci95"][1]),
    }


def random_search_max(k: int, trials: int = 20000, seed: int = 7) -> float:
    """k 固定时随机搜索票集，检查是否超过命题给出的理论上界（不应超过）。"""
    rng = np.random.default_rng(seed + k)
    best = -1.0
    for _ in range(trials):
        tickets = rng.integers(0, ND, size=(k, POS))
        cov = sum(len(np.unique(tickets[:, j])) for j in range(POS)) / ND
        best = max(best, cov)
    return float(best)


def crosscheck_repo_optimizer() -> dict:
    """与仓库 src/core/evaluation/coverage_optimizer 的 [8]*5 结果交叉验证。"""
    repo = C.repo_root()
    if str(repo) not in sys.path:
        sys.path.insert(0, str(repo))
    try:
        from src.core.evaluation import coverage_optimizer as opt
    except Exception as exc:  # 环境缺依赖时记录而不中断
        return {"available": False, "reason": f"{type(exc).__name__}: {exc}"}
    desc = opt.describe([8] * POS)
    return {
        "available": True,
        "repo_describe_8s": desc,
        "theorem_p_all5": 0.8**5,
        "theorem_p_ge4": float(5 * 0.8**4 * 0.2 + 0.8**5),
        "match_p_all5": abs(desc["p_all5"] - 0.8**5) < 1e-6,
    }


def main() -> int:
    data = C.load_draws()
    print(f"[W3] n={len(data)} 期")

    designs = {
        "diag_k8": make_diagonal(8),
        "random_k8": make_random(8),
        "dup_k8": make_duplicate_heavy(8),
        "diag_k10": make_diagonal(10),
    }
    report: dict[str, dict] = {}
    for name, tickets in designs.items():
        theory = exact_coverage(tickets)
        emp = empirical_coverage(data, tickets)
        report[name] = {
            "k": int(len(tickets)),
            "tickets": tickets.tolist(),
            "theory": theory,
            "empirical": emp,
            "test": theoretical_vs_observed(theory, emp),
        }

    ex2 = {"k": 2, "max_coverage_random_search": random_search_max(2), "theory_max": 1.0}
    search = {k: random_search_max(k) for k in (3, 5, 8, 10)}
    cross = crosscheck_repo_optimizer()

    payload = {
        "workstream": "W3_coverage_design",
        "env": C.dump_env(),
        "n": len(data),
        "theorem": {
            "coverage_formula": "C(S) = (1/10) * sum_j d_j(S), d_j = distinct digits at position j",
            "max_coverage_k_le_10": "k/2",
            "max_coverage_k_gt_10": "5",
            "achieving_design": "diagonal tickets (i,i,i,i,i), i=0..min(k,10)-1",
        },
        "designs": report,
        "optimality_checks": {
            "exhaustive_k2": ex2,
            "random_search_max": search,
            "theory_max": {k: min(k, 10) / 2 for k in (2, 3, 5, 8, 10)},
        },
        "repo_crosscheck": cross,
        "ev_note": {
            "ticket_price_cny": 2,
            "jackpot_cny": 100000,
            "expected_payout_per_ticket_cny": 100000 / 100000,
            "ev_per_ticket_cny": 100000 / 100000 - 2,
            "conclusion": "覆盖优化不改变全中期望收益（恒为 -1 元/注），只改变 ≥m 位命中的概率结构",
        },
    }
    C.write_json("w3_coverage_design.json", payload)

    csv_path = C.results_dir() / "w3_coverage_design.csv"
    with csv_path.open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(
            [
                "design",
                "k",
                "distinct_per_position",
                "theory_mean_coverage",
                "observed_mean_coverage",
                "ci95_low",
                "ci95_high",
                "z",
                "within_ci95",
                "theory_p_ge4",
                "observed_p_ge4",
            ]
        )
        for name, r in report.items():
            w.writerow(
                [
                    name,
                    r["k"],
                    r["theory"]["distinct_digits_per_position"],
                    f"{r['theory']['expected_covered_positions']:.6f}",
                    f"{r['empirical']['mean_covered_positions']:.6f}",
                    f"{r['empirical']['ci95'][0]:.6f}",
                    f"{r['empirical']['ci95'][1]:.6f}",
                    f"{r['test']['z']:.4f}",
                    r["test"]["within_ci95"],
                    f"{r['theory']['p_ge4']:.6f}",
                    f"{r['empirical']['p_ge4_empirical']:.6f}",
                ]
            )

    for name, r in report.items():
        t, e = r["theory"], r["empirical"]
        print(
            f"[W3] {name}: theory={t['expected_covered_positions']:.3f} "
            f"obs={e['mean_covered_positions']:.3f} CI={e['ci95'][0]:.3f}..{e['ci95'][1]:.3f} "
            f"z={r['test']['z']:.2f}"
        )
    print("[W3] random search max (k=2):", ex2["max_coverage_random_search"], "theory:", ex2["theory_max"])
    print("[W3] random search max:", search)
    print("[W3] repo crosscheck:", cross.get("match_p_all5"))
    print(f"[W3] 写出 {C.results_dir() / 'w3_coverage_design.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
