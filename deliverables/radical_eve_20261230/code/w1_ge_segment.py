"""方向 B（验证逻辑 / 算法随机性）：`ge` 位置「超不可压缩」边缘的独立分段复现。

背景：2026-12-29 轮在 PPM-C 压缩器口径下测得 `ge` 每期冗余 0.0588 bit vs 置换零
0.0498±0.0035（z=+2.56, p=0.0050, 200 次置换 0 次超过），经 10 次比较校正后不显著，
且方向与「可压缩」相反（比自身重排**更难**压缩）。路线图 B15 已事前登记结案规则：

    把 7823 期切成前 4000 / 后 3823 两段，两段 z 必须同号且均 > 1.5 才算复现；
    否则判波动结案。另需同边际 iid 阴性对照给出 z≈0。

实现纪律：**直接加载上一轮模块**（importlib），复用其 `ppm_log_evalue` 与
`overhead_bits_per_period`，避免重写导致统计量口径漂移。

产物：results/w1_ge_segment.json
"""

from __future__ import annotations

import importlib.util
import json
import sys
import time
from pathlib import Path

import numpy as np

import eve_common as C

PREV_W2 = Path(__file__).resolve().parents[2] / "radical_eve_20261229" / "code" / "w2_context_mixing.py"


def load_prev():
    """加载上一轮 w2 模块（其内部 `import eve_common as C` 会解析到本轮 common）。"""
    if "eve_common" not in sys.modules:
        sys.modules["eve_common"] = C
    spec = importlib.util.spec_from_file_location("prev_w2_context_mixing", PREV_W2)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)  # type: ignore[union-attr]
    return mod


CONFIGS = {"PPM_L3_pi1.0": (3, 1.0), "PPM_L2_pi0.6": (2, 0.6)}


def overhead(prev, seq: np.ndarray, depth: int, pi: float) -> float:
    return float(prev.overhead_bits_per_period(prev.ppm_log_evalue(seq, depth, pi)))


def segment_test(prev, seq: np.ndarray, depth: int, pi: float, reps: int, rng) -> dict:
    obs = overhead(prev, seq, depth, pi)
    null = np.asarray([
        overhead(prev, rng.permutation(seq), depth, pi) for _ in range(reps)
    ])
    sd = float(null.std(ddof=1))
    return {
        "n": int(len(seq)),
        "reps": reps,
        "overhead_bits_per_period": obs,
        "perm_mean": float(null.mean()),
        "perm_sd": sd,
        "z": float((obs - null.mean()) / sd) if sd > 0 else 0.0,
        "perm_p_upper": C.mc_pvalue(null, obs),
        "perm_exceed": int(np.sum(null >= obs)),
    }


def main() -> None:
    t0 = time.time()
    prev = load_prev()
    rng = np.random.default_rng(C.SEED)
    data = C.load_draws()
    n_all = len(data)
    # 上一轮口径：前 7823 期（至 2026348），与 20261229 数据完全一致
    N_PREV = 7823
    ge = data.digits[:, 4]

    payload: dict = {
        "env": C.dump_env(),
        "design": {
            "stat": "overhead_bits_per_period = -Σ log2(10·q_t(x_t)) / n（PPM-C + exclusion）",
            "prev_module": str(PREV_W2),
            "segments": {"A_head4000": [0, 4000], "B_tail3823": [4000, N_PREV],
                         "full7823": [0, N_PREV], "full7825": [0, n_all]},
            "prereg": "PREREGISTRATION_eve_20261230.md §B（判据 B-c1 同号且均 >1.5）",
        },
    }

    segs = {
        "full7823": ge[:N_PREV],
        "A_head4000": ge[:4000],
        "B_tail3823": ge[4000:N_PREV],
        "full7825": ge[:n_all],
    }
    primary = {}
    for name, (depth, pi) in CONFIGS.items():
        reps = 300
        row = {}
        for seg_name, seq in segs.items():
            row[seg_name] = segment_test(prev, seq, depth, pi, reps, rng)
        primary[name] = row
        print(f"[w1] {name} done {time.time()-t0:.1f}s")
    payload["ge_segments"] = primary

    # 其他四位置的参照（仅全样本，reps 较小）
    ref = {}
    for i, pos in enumerate(C.POSITIONS[:4]):
        ref[pos] = {
            name: segment_test(prev, data.digits[:, i], d, p, 150, rng)
            for name, (d, p) in CONFIGS.items()
        }
    payload["other_positions_full7825"] = ref
    print(f"[w1] other positions done {time.time()-t0:.1f}s")

    # 阴性对照：同边际 iid 序列的 z 是否中心在 0
    NEG_SEQS = 12
    NEG_REPS = 60
    neg = []
    for _ in range(NEG_SEQS):
        s = C.iid_digits(4000, rng)
        neg.append(segment_test(prev, s, 3, 1.0, NEG_REPS, rng)["z"])
    neg = np.asarray(neg)
    payload["iid_negative_control"] = {
        "n_seqs": NEG_SEQS, "reps": NEG_REPS, "seq_len": 4000,
        "z_mean": float(neg.mean()), "z_sd": float(neg.std(ddof=1)),
        "z_min": float(neg.min()), "z_max": float(neg.max()),
        "note": "统计量在 iid 上对自身置换的 z 若系统性偏离 0，则 B15 的 z 不可解释",
    }
    print(f"[w1] negative control done {time.time()-t0:.1f}s")

    # 判定
    def z_of(name, seg):
        return primary[name][seg]["z"]

    checks = {}
    for name in CONFIGS:
        z1 = z_of(name, "A_head4000")
        z2 = z_of(name, "B_tail3823")
        checks[f"B-c1_{name}_reproduced(same sign & both>1.5)"] = bool(
            (z1 > 1.5 and z2 > 1.5) or (z1 < -1.5 and z2 < -1.5))
        checks[f"B-c3_{name}_full_sign_consistent"] = bool(
            np.sign(z_of(name, "full7823")) == np.sign(z_of(name, "full7825")))
        checks[f"_detail_{name}"] = {"z_head4000": z1, "z_tail3823": z2,
                                     "z_full7823": z_of(name, "full7823"),
                                     "z_full7825": z_of(name, "full7825")}
    checks["B-c2_negative_control_centered"] = bool(
        abs(payload["iid_negative_control"]["z_mean"]) < 0.5
        and payload["iid_negative_control"]["z_sd"] < 1.5)
    payload["verdicts"] = checks
    payload["elapsed_sec"] = round(time.time() - t0, 1)
    C.write_json("w1_ge_segment.json", payload)
    print(json.dumps({k: v for k, v in checks.items()}, ensure_ascii=False, indent=2))
    print(f"[w1] elapsed {payload['elapsed_sec']}s")


if __name__ == "__main__":
    main()
