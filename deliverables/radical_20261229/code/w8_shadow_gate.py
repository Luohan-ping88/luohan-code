"""W8 · B14 判定：ASM 影子决策闸门在真实数据/合成对照上的行为。

预注册（在看结果之前固定，事后不调阈值）：
  阈值 threshold = ln(20)（e ≥ 20，Ville 界 ⟹ 均匀零假设下任意时误报 ≤ 5%）；
  判定条：真实数据 5 个位置、共 7823 期，触发总数 == 0  → 闸门应当「保持关闭」。

对照（证明闸门不是死闸门）：
  * 阳性对照：common.synthetic_lag(2000, 2, 0.2, rng)（二阶替代，边际均匀）必须 ≥ 1 次触发；
  * H0 对照：iid 均匀序列（与真实数据同长度 7823，5 次重复）应在 ≥ 4/5 次里 0 触发。
"""

from __future__ import annotations

import math
import time

import numpy as np

import common as C
import shadow_gate as G

THRESHOLD = math.log(20)
H0_REPS = 5


def main() -> None:
    t0 = time.time()
    d = C.load_draws()
    n = len(d)
    payload: dict = {
        "workflow": "W8 ASM shadow decision gate (B14)",
        "env": C.dump_env(),
        "n_draws": n,
        "period_range": [d.period[0], d.period[-1]],
        "preregistration": {
            "gate": "trigger when running log_e >= threshold, re-armed only after log_e < threshold",
            "predictor": "common.sparse_order_mixture_log_evalue(seq, (0,1,2,3), pi=0.5)",
            "threshold": THRESHOLD,
            "threshold_e_value": 20.0,
            "bar": "real-data trigger count over 7823 draws == 0",
            "controls": {
                "positive": "synthetic_lag(2000, 2, 0.2) must give >= 1 trigger",
                "h0": f"iid uniform (n={n}), {H0_REPS} reps, must give 0 triggers in >= 4/5",
            },
            "tuned_after_seeing_results": False,
        },
        "positions": {},
        "controls": {},
        "elapsed_sec": None,
    }

    total = 0
    for j, pos in enumerate(C.POSITIONS):
        r = G.run_shadow_gate(d.digits[:, j], THRESHOLD)
        total += r["n_triggers"]
        lo, hi = C.wilson_ci(r["hit_rate_n_hits"], r["n_topk_evaluated"])
        payload["positions"][pos] = {
            "n": int(n),
            "n_triggers": r["n_triggers"],
            "triggers": r["triggers"],
            "max_log_e": round(r["max_log_e"], 6),
            "final_log_e": round(r["final_log_e"], 6),
            "hit_rate_top8": round(r["hit_rate_top8"], 6),
            "hit_rate_top8_wilson95": [round(lo, 6), round(hi, 6)],
            "n_top8_evaluated": r["n_topk_evaluated"],
            "threshold_crossings_total": r["crossings_total"],
            "log_e_vs_common_max_abs_diff": r["log_e_vs_common_max_abs_diff"],
        }
        print(f"[{pos}] triggers={r['n_triggers']} max_log_e={r['max_log_e']:.4f} "
              f"hit8={r['hit_rate_top8']:.4f} diff={r['log_e_vs_common_max_abs_diff']:.2e}",
              flush=True)

    payload["real_data_total_triggers"] = total
    payload["verdict_gate_stays_closed"] = "PASS" if total == 0 else "FAIL"

    # 阳性对照：二阶替代（边际均匀，含真实依赖）
    rng = np.random.default_rng(C.SEED + 914)
    pos_seq = C.synthetic_lag(2000, 2, 0.2, rng)
    rp = G.run_shadow_gate(pos_seq, THRESHOLD)
    payload["controls"]["positive_synthetic_lag2_2000"] = {
        "n": 2000,
        "lag": 2,
        "delta": 0.2,
        "n_triggers": rp["n_triggers"],
        "triggers": rp["triggers"],
        "max_log_e": round(rp["max_log_e"], 6),
        "hit_rate_top8": round(rp["hit_rate_top8"], 6),
        "pass": bool(rp["n_triggers"] >= 1),
    }

    # H0 对照：iid 均匀（与真实数据同长度）
    h0 = []
    for _ in range(H0_REPS):
        s = rng.integers(0, 10, size=n)
        r = G.run_shadow_gate(s, THRESHOLD)
        h0.append({
            "n_triggers": r["n_triggers"],
            "max_log_e": round(r["max_log_e"], 6),
            "hit_rate_top8": round(r["hit_rate_top8"], 6),
        })
    zero_reps = sum(1 for h in h0 if h["n_triggers"] == 0)
    payload["controls"]["h0_iid_uniform"] = {
        "reps": H0_REPS,
        "n_each": int(n),
        "reps_with_zero_triggers": zero_reps,
        "per_rep": h0,
        "pass": bool(zero_reps >= 4),
    }

    payload["elapsed_sec"] = round(time.time() - t0, 1)
    C.write_json("w8_shadow_gate.json", payload)
    print("real total", total, "| positive",
          payload["controls"]["positive_synthetic_lag2_2000"]["n_triggers"],
          "| h0 zero reps", zero_reps, "| elapsed", payload["elapsed_sec"])


if __name__ == "__main__":
    main()
