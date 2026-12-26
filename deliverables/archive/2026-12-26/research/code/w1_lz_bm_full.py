"""W1 · 全史算法随机性度量（核心计算逻辑 / 非概率判据）。

本轮要补的缺口（承 2026-12-25 路线图 B1）：
- LZ76 只在 2000 期前缀上做过；本轮用后缀数组实现覆盖全史 7821 期；
- GF(2)/GF(5) 线性复杂度只在 1200 期前缀上做过；本轮 numpy 向量化覆盖全史。

判据仍是「与 iid 均匀的 MC 零分布比较」：不宣称证明随机，只记录这三类非概率判据是否检出结构。
"""

from __future__ import annotations

import time

import numpy as np

import common as C

REPS_LZ = 200
REPS_LZ_BIG = 100
REPS_BM2 = 20
REPS_BM5 = 25


def lz_block(seqs: dict[str, np.ndarray], alphabet: int, reps: int, label: str) -> dict:
    rng = np.random.default_rng(C.SEED + 11)
    n = len(next(iter(seqs.values())))
    null = np.empty(reps, dtype=np.int64)
    for r in range(reps):
        null[r] = C.lz76_complexity_sa(rng.integers(0, alphabet, size=n))
    out = {}
    for name, seq in seqs.items():
        obs = C.lz76_complexity_sa(seq)
        mu, sd = float(null.mean()), float(null.std(ddof=1))
        out[name] = {
            "observed": obs,
            "null_mean": round(mu, 3),
            "null_sd": round(sd, 3),
            "z": round((obs - mu) / sd, 3) if sd > 0 else None,
            "p_lower": C.mc_pvalue(null, obs),  # 右尾：obs 过大
            "p_upper": float((1 + int(np.sum(null <= obs))) / (reps + 1)),  # 左尾：obs 过小
            "n": n,
            "alphabet": alphabet,
            "reps": reps,
        }
    return {"label": label, "items": out, "null_quantiles": {
        "q05": float(np.quantile(null, 0.05)), "q50": float(np.quantile(null, 0.5)),
        "q95": float(np.quantile(null, 0.95)),
    }}


def bm_block(bits: np.ndarray, p: int, reps: int, seed: int) -> dict:
    """bits: (streams, n)。返回 max-over-streams 线性复杂度与 MC 零分布。"""
    n = bits.shape[1]
    obs = max(C.bm_linear_complexity(bits[i], p) for i in range(bits.shape[0]))
    rng = np.random.default_rng(seed)
    null = np.empty(reps, dtype=np.int64)
    for r in range(reps):
        null[r] = max(
            C.bm_linear_complexity(rng.integers(0, p, size=n), p) for _ in range(bits.shape[0])
        )
    mu, sd = float(null.mean()), float(null.std(ddof=1))
    return {
        "observed_max_L": int(obs),
        "null_mean": round(mu, 3),
        "null_sd": round(sd, 3),
        "z": round((obs - mu) / sd, 3) if sd > 0 else None,
        "p_upper": C.mc_pvalue(null, obs),  # L 过大 = 无低阶递推
        "p_lower": float((1 + int(np.sum(null <= obs))) / (reps + 1)),
        "n": n,
        "streams": int(bits.shape[0]),
        "reps": reps,
        "p": p,
    }


def main() -> None:
    t_start = time.time()
    d = C.load_draws()
    n = len(d)
    pos_seqs = {name: d.digits[:, j].astype(np.int64) for j, name in enumerate(C.POSITIONS)}
    diff = (np.diff(d.values) % C.N_VALUES).astype(np.int64)

    payload: dict = {
        "workflow": "W1 full-history algorithmic randomness",
        "env": C.dump_env(),
        "n_draws": n,
        "period_range": [d.period[0], d.period[-1]],
        "date_range": [d.date[0], d.date[-1]],
    }

    # --- 全史 LZ76（5 个位置，字母表 10）
    t0 = time.time()
    payload["lz76_positions"] = lz_block(pos_seqs, C.N_DIGITS, REPS_LZ, "positions alphabet=10")
    # --- 全史 LZ76（整期数值流 / 差分流，字母表 1e5）
    big = {"values": d.values, "differences": diff}
    payload["lz76_values"] = lz_block(big, C.N_VALUES, REPS_LZ_BIG, "values/diffs alphabet=1e5")
    payload["lz76_seconds"] = round(time.time() - t0, 2)

    # --- 全史 BM（GF(2)：5 位置 × 4 位平面 = 20 条流；统计量取 max L）
    planes = np.vstack([C.digit_to_bits(d.digits[:, j]).T.astype(np.int64) for j in range(5)])
    t0 = time.time()
    payload["bm_gf2"] = bm_block(planes, 2, REPS_BM2, C.SEED + 21)
    payload["bm_gf2_seconds"] = round(time.time() - t0, 2)

    # --- 全史 BM（GF(5)：5 条位置流）
    gf5 = np.vstack([d.digits[:, j].astype(np.int64) % 5 for j in range(5)])
    t0 = time.time()
    payload["bm_gf5"] = bm_block(gf5, 5, REPS_BM5, C.SEED + 22)
    payload["bm_gf5_seconds"] = round(time.time() - t0, 2)

    # --- 阳性对照：证明检测器有功效（不是"永远不显著"）
    rng = np.random.default_rng(C.SEED + 31)
    # LFSR: x^5 + x^2 + 1 的 GF(2) 递推，周期 31
    reg = [1, 0, 1, 1, 0]
    lfsr = []
    for _ in range(400):
        fb = (reg[0] + reg[2]) % 2
        lfsr.append(reg[0])
        reg = reg[1:] + [fb]
    # GF(5) Fibonacci
    a, b = 1, 1
    fib5 = []
    for _ in range(400):
        fib5.append(a % 5)
        a, b = b, (a + b) % 5
    # 周期串：LZ76 复杂度应显著偏低
    periodic = np.tile(np.arange(10), 40)
    lz_null_periodic = np.array([C.lz76_complexity_sa(rng.integers(0, 10, size=len(periodic))) for _ in range(50)])
    payload["positive_controls"] = {
        "bm_gf2_lfsr_order5": {"L": C.bm_linear_complexity(np.array(lfsr), 2), "expect": 5},
        "bm_gf5_fibonacci": {"L": C.bm_linear_complexity(np.array(fib5), 5), "expect": 2},
        "lz76_periodic": {
            "observed": C.lz76_complexity_sa(periodic),
            "null_mean": round(float(lz_null_periodic.mean()), 3),
            "p_upper": float((1 + int(np.sum(lz_null_periodic <= C.lz76_complexity_sa(periodic)))) / 51),
        },
    }

    payload["elapsed_seconds"] = round(time.time() - t_start, 1)
    C.write_json("w1_lz_bm_full.json", payload)

    # 控制台摘要
    for key in ("lz76_positions", "lz76_values"):
        print(f"[{key}]")
        for name, it in payload[key]["items"].items():
            print(f"  {name:12s} obs={it['observed']:6d} z={it['z']:+6.2f} p_upper={it['p_upper']:.3f} p_lower={it['p_lower']:.3f}")
    for key in ("bm_gf2", "bm_gf5"):
        it = payload[key]
        print(f"[{key}] max_L={it['observed_max_L']} z={it['z']:+.2f} p_lower={it['p_lower']:.3f} streams={it['streams']}")
    print("[positive controls]", payload["positive_controls"])
    print(f"elapsed={payload['elapsed_seconds']}s")


if __name__ == "__main__":
    main()
