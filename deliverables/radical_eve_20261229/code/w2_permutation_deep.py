"""方向 2 补测：按登记口径（**200 次置换**）重做真实数据的置换检验。

初版只跑了 40 次置换，故 `p` 的分辨率下限是 `1/41 = 0.0244`——而 `ge` 位恰为 0.0244，
意味着「超过全部 40 次置换」，真实 p 可能更小。本脚本补到 200 次以符合登记口径。

产物：results/w2_permutation_deep.json
"""

from __future__ import annotations

import json

import numpy as np

import eve_common as C
import w2_context_mixing as W

CONFIGS = ((3, 1.0, "PPM_L3_pi1.0_all_positions"), (2, 0.6, "PPM_L2_pi0.6_all_positions"))
PERMS = 200


def main() -> None:
    rng = np.random.default_rng(C.SEED + 7)
    data = C.load_draws()
    out: dict = {"env": C.dump_env(), "perms": PERMS,
                 "note": "登记口径为 200 次置换；初版 40 次的 p 分辨率下限 0.0244，本脚本补测"}
    for depth, pi, tag in CONFIGS:
        row = {}
        for i, pos in enumerate(C.POSITIONS):
            seq = data.digits[:, i]
            obs = W.overhead_bits_per_period(W.ppm_log_evalue(seq, depth, pi))
            null = np.asarray([W.overhead_bits_per_period(
                W.ppm_log_evalue(rng.permutation(seq), depth, pi)) for _ in range(PERMS)])
            row[pos] = {
                "overhead": obs,
                "null_mean": float(null.mean()),
                "null_sd": float(null.std(ddof=1)),
                "null_max": float(null.max()),
                "z": float((obs - null.mean()) / null.std(ddof=1)),
                "p_upper": float((1 + int(np.sum(null >= obs))) / (PERMS + 1)),
                "n_null_exceed": int(np.sum(null >= obs)),
            }
        out[tag] = row
    path = C.write_json("w2_permutation_deep.json", out)
    print(f"[w2p] wrote {path}")
    print(json.dumps({k: v for k, v in out.items() if k not in ("env", "note")},
                     ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
