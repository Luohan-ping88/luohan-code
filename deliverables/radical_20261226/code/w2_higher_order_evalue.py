"""W2 · 高阶相关下的 anytime-valid e 过程（数学理论 / 范式挑战，承路线图 B2）。

核心对象：KT **阶混合** e 过程
    q_t(x) = Σ_{k=0}^{D} w_k · q_k(x | X_{t-k..t-1}),  w_k 固定
其中 q_k 是上下文的 KT 预测分布。每个 q_k 都是 F_{t-1}-可测分布，固定权重混合仍是
F_{t-1}-可测分布，故 e_t = 10·q_t(X_t) 条件期望为 1，E_t=∏e_t 在 H0 下是非负鞅
（Ville 界 ⇒ 任意停时有效）。它直接针对「边际均匀 + 高阶相关」这一 KT 边际的盲区。

实验：
1. 合成替代：X_t = (X_{t-2} + B_t) mod 10，B_t=1 以概率 δ，否则 Uniform{0..9}。
   该构造的**边际严格均匀**，因此边际 KT 无功效；阶混合应随 δ 增大检出。
2. 真实数据：5 个位置的 max_t log E_t 与 MC 零分布（B=200）。
"""

from __future__ import annotations

import time

import numpy as np

import common as C

B_NULL = 200
B_POWER = 100
N_POWER = 1000


def max_log_e(log_e: np.ndarray) -> float:
    return float(np.max(log_e))


def synthetic_order2(n: int, delta: float, rng: np.random.Generator) -> np.ndarray:
    """边际严格均匀、二阶相关的合成序列。"""
    x = np.empty(n, dtype=np.int64)
    x[0] = int(rng.integers(0, 10))
    x[1] = int(rng.integers(0, 10))
    for t in range(2, n):
        if rng.random() < delta:
            b = 1
        else:
            b = int(rng.integers(0, 10))
        x[t] = (int(x[t - 2]) + b) % 10
    return x


def synthetic_fibonacci(n: int, rng: np.random.Generator) -> np.ndarray:
    """确定性二阶递推：x_t=(x_{t-1}+x_{t-2}) mod 10；边际仍严格均匀。"""
    x = np.empty(n, dtype=np.int64)
    x[0] = int(rng.integers(0, 10))
    x[1] = int(rng.integers(0, 10))
    for t in range(2, n):
        x[t] = (int(x[t - 1]) + int(x[t - 2])) % 10
    return x


def synthetic_random_walk(n: int, rng: np.random.Generator) -> np.ndarray:
    """随机游走 mod 10：x_t=(x_{t-1}+U_t) mod 10，U_t iid 均匀。

    该过程**不是** iid，但条件分布恒为均匀 ⇒ 任何基于条件预测的 e 过程都没有功效。
    作为"检测器的失效边界"负对照，检出率应 ≈ α。
    """
    u = rng.integers(0, 10, size=n)
    x = np.cumsum(u) % 10
    return x.astype(np.int64)


def run_config(seq: np.ndarray, orders: tuple[int, ...]) -> float:
    log_e, _ = C.order_mixture_log_evalue(seq, orders)
    return max_log_e(log_e)


def main() -> None:
    t_start = time.time()
    d = C.load_draws()
    n = len(d)
    configs = {
        "marginal_kt(0)": (0,),
        "orders_0_1": (0, 1),
        "orders_0_1_2": (0, 1, 2),
        "orders_0_1_2_3": (0, 1, 2, 3),
    }
    payload: dict = {
        "workflow": "W2 higher-order anytime-valid e-process",
        "env": C.dump_env(),
        "n_draws": n,
        "thresholds": {"log20": float(np.log(20.0)), "log10": float(np.log(10.0))},
        "null_reps": B_NULL,
    }

    # ---- 零分布：每个 config 一套（位置间可交换，复用）
    rng = np.random.default_rng(C.SEED + 41)
    null = {name: np.empty(B_NULL) for name in configs}
    for r in range(B_NULL):
        sim = rng.integers(0, 10, size=n)
        for name, orders in configs.items():
            null[name][r] = run_config(sim, orders)
    payload["null"] = {
        name: {
            "mean": round(float(v.mean()), 3),
            "sd": round(float(v.std(ddof=1)), 3),
            "q50": round(float(np.quantile(v, 0.5)), 3),
            "q95": round(float(np.quantile(v, 0.95)), 3),
            "q99": round(float(np.quantile(v, 0.99)), 3),
        }
        for name, v in null.items()
    }

    # ---- 真实数据
    real: dict = {}
    for j, pos in enumerate(C.POSITIONS):
        row = {}
        for name, orders in configs.items():
            obs = run_config(d.digits[:, j].astype(np.int64), orders)
            row[name] = {
                "max_log_e": round(obs, 3),
                "max_e": round(float(np.exp(obs)), 3),
                "mc_p": C.mc_pvalue(null[name], obs),
                "reject_5pct": bool(obs >= np.log(20.0)),
            }
        real[pos] = row
    payload["real"] = real

    # ---- 合成功效
    deltas = (0.0, 0.02, 0.05, 0.1, 0.2, 0.5)
    rng = np.random.default_rng(C.SEED + 42)
    power: dict = {}
    for delta in deltas:
        hits = {name: 0 for name in configs}
        for _ in range(B_POWER):
            sim = synthetic_order2(N_POWER, delta, rng)
            for name, orders in configs.items():
                if run_config(sim, orders) >= np.log(20.0):
                    hits[name] += 1
        power[str(delta)] = {
            "delta": delta,
            "power": {name: h / B_POWER for name, h in hits.items()},
        }
    payload["synthetic_power"] = {
        "n": N_POWER,
        "reps": B_POWER,
        "alternative": "X_t=(X_{t-2}+B_t) mod 10, B_t=1 w.p. delta else U{0..9} (marginal exactly uniform)",
        "threshold": "max_t log E_t >= log 20",
        "table": power,
    }

    # ---- 阳性/负向对照：确定性二阶递推 vs "条件均匀"随机游走
    rng = np.random.default_rng(C.SEED + 43)
    controls = {}
    for name, gen in (("fibonacci_mod10", synthetic_fibonacci), ("random_walk_mod10", synthetic_random_walk)):
        hits = {n_: 0 for n_ in configs}
        for _ in range(B_POWER):
            sim = gen(N_POWER, rng)
            for n_, orders in configs.items():
                if run_config(sim, orders) >= np.log(20.0):
                    hits[n_] += 1
        controls[name] = {n_: h / B_POWER for n_, h in hits.items()}
    payload["synthetic_controls"] = {
        "n": N_POWER,
        "reps": B_POWER,
        "note": "fibonacci 是确定性二阶递推（应检出）；random_walk 条件分布恒均匀（任何条件预测 e 过程都无功效，检出率应≈α）",
        "power": controls,
    }

    # ---- 有效性自检：H0 下"max_t log E_t ≥ log 20"的比例应 ≤ α=0.05（Ville 的可操作形式）。
    # 注意：E[E_t]=1 但 e 值右尾极重，200 条路径的样本均值并不稳定，不能当校准证据。
    rng = np.random.default_rng(C.SEED + 44)
    sims, per_sim = 400, 300
    crossed = 0
    finals = np.empty(sims)
    for i in range(sims):
        le, meta = C.order_mixture_log_evalue(rng.integers(0, 10, size=per_sim), (0, 1, 2, 3))
        finals[i] = float(np.exp(le[-1]))
        crossed += int(float(np.max(le)) >= np.log(20.0))
    payload["validity_check"] = {
        "n_sims": sims,
        "n_per_sim": per_sim,
        "fraction_crossing_log20": crossed / sims,
        "ville_alpha": 0.05,
        "median_E_final": round(float(np.median(finals)), 6),
        "mean_E_final": round(float(finals.mean()), 4),
        "note": "H0 下 P(∃t: E_t≥20) ≤ 0.05；样本均值因右尾极重而不稳定，仅作量级参考",
        "meta": meta,
    }
    payload["elapsed_seconds"] = round(time.time() - t_start, 1)
    C.write_json("w2_higher_order_evalue.json", payload)

    print("[null]", payload["null"])
    for pos, row in real.items():
        line = "  ".join(f"{k}:{v['max_log_e']:.2f}(p={v['mc_p']:.2f})" for k, v in row.items())
        print(f"[real {pos}] {line}")
    for delta, row in payload["synthetic_power"]["table"].items():
        print(f"[power δ={delta}] " + "  ".join(f"{k}:{v:.2f}" for k, v in row["power"].items()))
    for name, row in payload["synthetic_controls"]["power"].items():
        print(f"[control {name}] " + "  ".join(f"{k}:{v:.2f}" for k, v in row.items()))
    print("elapsed", payload["elapsed_seconds"])


if __name__ == "__main__":
    main()
