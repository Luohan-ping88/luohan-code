"""命题数值核对（2026-12-29）：把四个命题的可计算推论逐项复算，输出 theory_checks.json。

不依赖外部实验脚本的结果文件，全部从定义重新计算（自洽性检查）。
"""

from __future__ import annotations

import math
import time

import numpy as np

import common as C
import w1_bitplane_ctw as W1
import w2_matrix_recurrence as W2
import w3_kolmogorov_compression as W3
import w4_microstate_search as W4


def main() -> None:
    t0 = time.time()
    out: dict = {"env": C.dump_env(), "checks": {}}

    # 命题 18 / 推论 18.1–18.2
    norms = {m: W1.normalize_check(m) for m in ("order_mix_0_3", "ctw_m10_d2", "da_ctw_m10_d3")}
    out["checks"]["prop18_normalization_sum_q"] = norms
    out["checks"]["prop18_bitplane_valid_mass"] = W1.normalize_check("bitplane_d3")
    out["checks"]["prop18_penalty_ratio_Pen2_12_over_Pen10_3"] = (
        (2 ** 12 - 1) / ((10 ** 3 - 1) / 9)
    )
    out["checks"]["prop18_internal_nodes"] = {
        "m10_D3": (10 ** 3 - 1) // 9,
        "binary_bD_12": 2 ** 12 - 1,
    }

    # 命题 19：可数性/可解性（小规模自洽复算：真递推必须 0 违反）
    rng = np.random.default_rng(C.SEED + 31)
    y = W2.synth_matrix_recurrence(600, 20, 2, rng, q=2, noise=0.0)
    M, rhs, _ = W2.gf2_build(y, 2, bias=True)
    res_true = W2.gf2_solve(M, rhs.copy())
    y_iid = rng.integers(0, 2, size=(600, 20)).astype(np.uint8)
    M, rhs, _ = W2.gf2_build(y_iid, 2, bias=True)
    res_iid = W2.gf2_solve(M, rhs.copy())
    out["checks"]["prop19_true_recurrence_violations"] = res_true["violated_equations"]
    out["checks"]["prop19_iid_violations"] = res_iid["violated_equations"]
    out["checks"]["prop19_iid_bound_log10"] = -(
        res_iid["rows"] - res_iid["rank"]
    ) * math.log10(2.0)

    # 命题 20：可压缩对照必须给出巨大 Δ
    n = 2000
    period = np.arange(n) % 10
    d_period = W3.delta_bits(period, "lzma")
    d_iid = W3.delta_bits(rng.integers(0, 10, size=n), "lzma")
    out["checks"]["prop20_period10_delta_bits_per_draw"] = d_period["delta_bits_per_draw"]
    out["checks"]["prop20_iid_delta_bits_per_draw"] = d_iid["delta_bits_per_draw"]
    out["checks"]["prop20_bound_log10_for_period"] = d_period["p_upper_bound_log10"]

    # 命题 21：二次映射可识别等价类
    x = C.synthetic_quadratic(1500, 3, 7, 4, np.random.default_rng(C.SEED + 41))
    scan = W4.poly_map_scan(x, 2)
    out["checks"]["prop21_quadratic_consistent_candidates"] = scan["consistent_candidates"]
    out["checks"]["prop21_quadratic_true_in_set"] = any(
        c == {"a": 3, "b": 7, "c": 4} for c in scan["consistent_coeffs"]
    )
    out["checks"]["prop21_countability_log10_bound_m1_n7823"] = (
        10 + 1 - 7823 * 1.0
    )

    out["elapsed_sec"] = round(time.time() - t0, 1)
    C.write_json("theory_checks.json", out)
    print(f"verify done {out['elapsed_sec']}s")


if __name__ == "__main__":
    main()
