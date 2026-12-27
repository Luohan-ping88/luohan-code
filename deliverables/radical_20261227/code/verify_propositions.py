"""命题 13–17 的可复核数值核对（独立于各实验脚本的主流程，读取 results/ 与直接计算）。

输出：results/theory_checks.json
"""

from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np

import common as C

RESULTS = Path(__file__).resolve().parents[1] / "results"


def kl_shift(delta: float) -> dict:
    """二阶替代 X_t=(X_{t-2}+B_t) mod 10 的 KL(P*||u) 与混合极限 KL。"""
    p = np.full(10, (1.0 - delta) / 10.0)
    p[1] = delta + (1.0 - delta) / 10.0
    u = np.full(10, 0.1)
    kl_u = float(np.sum(p * np.log(p / u)))
    mix_half = 0.5 * p + 0.5 * u
    kl_half = float(np.sum(p * np.log(p / mix_half)))
    mix_quarter = 0.25 * p + 0.75 * u
    kl_quarter = float(np.sum(p * np.log(p / mix_quarter)))
    return {
        "delta": delta,
        "p_shifted": round(float(p[1]), 6),
        "p_other": round(float(p[0]), 6),
        "kl_to_uniform": round(kl_u, 6),
        "kl_to_half_mixture": round(kl_half, 6),
        "kl_to_quarter_mixture": round(kl_quarter, 6),
    }


def main() -> None:
    w1 = json.loads((RESULTS / "w1_ctw.json").read_text())
    w2 = json.loads((RESULTS / "w2_padic_hensel.json").read_text())
    w3 = json.loads((RESULTS / "w3_weak_signal.json").read_text())
    w4 = json.loads((RESULTS / "w4_mdl_adversarial.json").read_text())

    out: dict = {}

    # 命题 13：树先验权重和、满树内部节点数、先验惩罚
    def tree_weight(depth: int, m: int = 10) -> float:
        if depth == 0:
            return 1.0
        return 0.5 + 0.5 * tree_weight(depth - 1, m) ** m

    out["P13"] = {
        "tree_weight_sum_depth1": tree_weight(1),
        "tree_weight_sum_depth2": tree_weight(2),
        "tree_weight_sum_depth3": tree_weight(3),
        "full_depth2_internal_nodes": 1 + 10,
        "full_depth2_prior_penalty_nats": round((1 + 10) * math.log(2), 4),
        "full_depth3_internal_nodes": 1 + 10 + 100,
        "full_depth3_prior_penalty_nats": round((1 + 10 + 100) * math.log(2), 4),
        "predictive_norm_err": w1["self_checks"]["predictive_norm_max_err"],
        "online_vs_exact_log_pw_diff": w1["self_checks"]["online_vs_exact_abs_diff"],
    }

    # 命题 14：解的计数公式 |S_{e+1}| = |S_e| * p^(d-r)
    p14 = {}
    for name, ctrl in w2["controls"].items():
        levels = ctrl.get("levels") or []
        counts = [l["n_solutions"] for l in levels if l["n_solutions"] > 0]
        p14[name] = {
            "solvable_mod_pe": ctrl.get("solvable_mod_pe"),
            "level_counts": counts,
            "constant_across_levels": len(set(counts)) <= 1,
        }
    out["P14"] = p14

    # 命题 15：KT 冗余标度与 Jensen 偏置
    d = C.load_draws()
    n = len(d)
    k0 = w4["real"]["wan"]["code_lengths"]["k=0"]["neg_log_lik_nats"]
    redundancy = k0 - n * math.log(10)
    out["P15"] = {
        "n": n,
        "k0_neg_log_lik": k0,
        "n_log_m": round(n * math.log(10), 4),
        "redundancy_nats": round(redundancy, 4),
        "leading_term_half_m_minus_1_log_n": round(4.5 * math.log(n), 4),
        "ratio_redundancy_to_leading": round(redundancy / (4.5 * math.log(n)), 4),
        "jensen_example": {
            "q": [0.9, 0.1 / 9] + [0.0] * 8,
            "avg_log_q": round((math.log(0.9) + 9 * math.log(0.1 / 9)) / 10, 6),
            "log_uniform": round(math.log(0.1), 6),
            "less_than_uniform": (math.log(0.9) + 9 * math.log(0.1 / 9)) / 10 <= math.log(0.1),
        },
    }

    # 命题 16：top-π 期望覆盖的解析式（与数值实现交叉）
    rng = np.random.default_rng(20261227)
    pi = rng.dirichlet(np.full(10, 0.6), size=5)
    design = [[int(x) for x in sorted(range(10), key=lambda t: (-pi[j, t], t))[:3]]
              for j in range(5)]
    exp_analytic = sum(sum(float(pi[j, x]) for x in design[j]) for j in range(5))
    exp_sorted = sum(sum(sorted(pi[j].tolist(), reverse=True)[:3]) for j in range(5))
    out["P16"] = {
        "top_pi_design_k3": design,
        "expected_hits_by_design": round(exp_analytic, 12),
        "expected_hits_by_sorted_top3": round(exp_sorted, 12),
        "abs_diff": abs(exp_analytic - exp_sorted),
    }

    # 命题 17：KL 与实测增长率对照
    kl_table = {str(delta): kl_shift(delta) for delta in (0.02, 0.05, 0.1, 0.2)}
    g = w3["growth_and_sample_size"]
    out["P17"] = {
        "kl_table": kl_table,
        "observed_growth_delta_0.2_second_half": g["0.2"]["mean_log_growth_per_step_second_half"],
        "theory_quarter_mixture_delta_0.2": kl_table["0.2"]["kl_to_quarter_mixture"],
        "theory_half_mixture_delta_0.2": kl_table["0.2"]["kl_to_half_mixture"],
        "n5000_total_kl_delta_0.05": round(5000 * kl_table["0.05"]["kl_to_uniform"], 2),
        "order2_kt_redundancy_estimate": round(100 * 4.5 * math.log(5000 / 100), 1),
        "weak_signal_detectable": bool(5000 * kl_table["0.05"]["kl_to_uniform"]
                                       > 100 * 4.5 * math.log(5000 / 100)),
    }

    path = RESULTS / "theory_checks.json"
    path.write_text(json.dumps(out, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(out, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
