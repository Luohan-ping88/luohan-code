"""W4 · 在线专家聚合的 anytime-valid 版本（训练策略 / 验证逻辑改造）。

思想：把若干**定向下注**的 e 过程当成专家，用 Hedge 权重在线聚合：
    w_{t,k} ∝ exp(η · Σ_{s<t} log e_{s,k})，   E_t^{agg} = Σ_k w_{t,k} E_{t,k}
因为 w_t 是 F_{t-1}-可测的凸组合系数，E[E_t^{agg}|F_{t-1}] = Σ_k w_{t,k} E_{t-1,k}
= E_{t-1}^{agg}，所以聚合仍是鞅 ⇒ 任意时有效。它解决的是"不知道该往哪个方向下注"：
事先不知道重复/历史边际/高阶相关/进位结构哪一个成立时，不需要选择，聚合自动靠近表现最好的专家。

两个任务：
- A（位置级，字母表 10）：专家 = 边际 KT、重复下注、历史边际、0–2 阶混合；
- B（整期级，字母表 1e5）：专家 = mod 10^1 / 10^2 尾数下注、末尾 9 下注、差分 mode 鞅。
每个任务给：真实数据 max_t log E、MC 零分布 p 值、合成替代功效（含"最优单专家"上界对照）。
"""

from __future__ import annotations

import math
import time

import numpy as np

import common as C

ETA = 0.05
B_NULL = 100
B_POWER = 100
N_POWER = 1000
M = C.N_VALUES


def _log_e_from_cum(log_cum: np.ndarray) -> np.ndarray:
    out = np.zeros_like(log_cum)
    out[1:] = np.diff(log_cum)
    return out


def digit_experts(seq: np.ndarray) -> dict[str, np.ndarray]:
    seq = np.asarray(seq, dtype=np.int64)
    kt = _log_e_from_cum(C.kt_log_evalue(seq))
    rep = _log_e_from_cum(C.repeat_log_evalue(seq, 0.5))
    trans = _log_e_from_cum(C.transition_log_evalue(seq, 0.25))
    order2 = _log_e_from_cum(C.order_mixture_log_evalue(seq, (0, 1, 2))[0])
    return {"kt": kt, "repeat": rep, "transition": trans, "order012": order2}


def _modk_log_e(values: np.ndarray, k: int, eps: float = 0.5) -> np.ndarray:
    hit = (np.diff(values) % M % (10 ** k)) == 0
    e = (1 - eps) + eps * (10 ** k) * hit.astype(np.float64)
    out = np.zeros(len(values))
    out[1:] = np.log(e)
    return out


def _nines_log_e(values: np.ndarray, k: int, eps: float = 0.5) -> np.ndarray:
    arr = values.copy()
    cnt = np.zeros(len(values), dtype=np.int64)
    for _ in range(k):
        hit = arr % 10 == 9
        cnt[hit] += 1
        arr[hit] //= 10
    e = (1 - eps) + eps * (10 ** k) * (cnt >= k)
    return np.log(e)


def _mode_log_e(values: np.ndarray, eps: float = 0.005) -> np.ndarray:
    d = np.diff(values) % M
    out = np.zeros(len(values))
    cnt: dict[int, int] = {}
    mode, best = -1, 0
    for t in range(1, len(values)):
        dv = int(d[t - 1])
        hit = dv == mode
        out[t] = math.log((1 - eps) + (eps * M if hit else 0.0))
        c = cnt.get(dv, 0) + 1
        cnt[dv] = c
        if c > best or (c == best and (mode < 0 or dv < mode)):
            best, mode = c, dv
    return out


def value_experts(values: np.ndarray) -> dict[str, np.ndarray]:
    values = np.asarray(values, dtype=np.int64)
    return {
        "mod10": _modk_log_e(values, 1),
        "mod100": _modk_log_e(values, 2),
        "nines1": _nines_log_e(values, 1),
        "diff_mode": _mode_log_e(values),
    }


def hedge(log_e: dict[str, np.ndarray], eta: float = ETA) -> tuple[np.ndarray, dict]:
    """Hedge 聚合；返回 (聚合累计 log E, 诊断)。log_e 每项长度相同。"""
    names = list(log_e)
    L = np.vstack([log_e[k] for k in names])  # (K,n)
    n = L.shape[1]
    S = np.zeros(len(names))
    out = np.zeros(n)
    weights_used = np.zeros((n, len(names)))
    for t in range(n):
        z = eta * S
        z -= z.max()
        w = np.exp(z)
        w /= w.sum()
        weights_used[t] = w
        mixed = float(np.dot(w, np.exp(L[:, t])))
        out[t] = (out[t - 1] if t > 0 else 0.0) + math.log(max(mixed, 1e-300))
        S += L[:, t]
    avg_w = weights_used.mean(axis=0)
    return out, {"experts": names, "avg_weights": {k: round(float(v), 4) for k, v in zip(names, avg_w)}}


def average(log_e: dict[str, np.ndarray]) -> np.ndarray:
    names = list(log_e)
    L = np.vstack([log_e[k] for k in names])
    n = L.shape[1]
    out = np.zeros(n)
    for t in range(n):
        out[t] = (out[t - 1] if t > 0 else 0.0) + math.log(max(float(np.mean(np.exp(L[:, t]))), 1e-300))
    return out


def synthetic_order2(n: int, delta: float, rng: np.random.Generator) -> np.ndarray:
    x = np.empty(n, dtype=np.int64)
    x[0] = int(rng.integers(0, 10))
    x[1] = int(rng.integers(0, 10))
    for t in range(2, n):
        b = 1 if rng.random() < delta else int(rng.integers(0, 10))
        x[t] = (int(x[t - 2]) + b) % 10
    return x


def synthetic_increment(n: int, rng: np.random.Generator) -> np.ndarray:
    x = 12345
    out = np.empty(n, dtype=np.int64)
    for i in range(n):
        out[i] = x = (x + 12345) % M
    return out


def main() -> None:
    t_start = time.time()
    d = C.load_draws()
    n = len(d)
    payload: dict = {"workflow": "W4 online expert aggregation (anytime-valid Hedge)",
                     "env": C.dump_env(), "n_draws": n, "eta": ETA,
                     "null_reps": B_NULL, "power_reps": B_POWER, "power_n": N_POWER}

    # ---------------- 任务 A：位置级
    def null_digit(rng):
        return digit_experts(rng.integers(0, 10, size=n))

    real_A = {}
    for j, pos in enumerate(C.POSITIONS):
        exps = digit_experts(d.digits[:, j].astype(np.int64))
        log_comb, diag = hedge(exps)
        log_avg = average(exps)
        real_A[pos] = {
            "combined_max_log_e": round(float(np.max(log_comb)), 3),
            "avg_max_log_e": round(float(np.max(log_avg)), 3),
            "single": {k: round(float(np.max(np.cumsum(v))), 3) for k, v in exps.items()},
            "weights": diag["avg_weights"],
        }
    rng = np.random.default_rng(C.SEED + 61)
    null_comb = np.empty(B_NULL)
    for r in range(B_NULL):
        exps = null_digit(rng)
        null_comb[r] = float(np.max(hedge(exps)[0]))
    for pos in real_A:
        real_A[pos]["mc_p"] = C.mc_pvalue(null_comb, real_A[pos]["combined_max_log_e"])
        real_A[pos]["reject_log20"] = bool(real_A[pos]["combined_max_log_e"] >= np.log(20.0))
    payload["task_A_positions"] = {
        "real": real_A,
        "null_combined": {"mean": round(float(null_comb.mean()), 3),
                          "sd": round(float(null_comb.std(ddof=1)), 3),
                          "q95": round(float(np.quantile(null_comb, 0.95)), 3)},
    }

    # ---------------- 任务 B：整期级
    exps_B = value_experts(d.values)
    log_comb_B, diag_B = hedge(exps_B)
    rng = np.random.default_rng(C.SEED + 62)
    null_B = np.empty(B_NULL)
    for r in range(B_NULL):
        null_B[r] = float(np.max(hedge(value_experts(rng.integers(0, M, size=n)))[0]))
    payload["task_B_values"] = {
        "real": {
            "combined_max_log_e": round(float(np.max(log_comb_B)), 3),
            "avg_max_log_e": round(float(np.max(average(exps_B))), 3),
            "single": {k: round(float(np.max(np.cumsum(v))), 3) for k, v in exps_B.items()},
            "weights": diag_B["avg_weights"],
            "mc_p": C.mc_pvalue(null_B, float(np.max(log_comb_B))),
            "reject_log20": bool(np.max(log_comb_B) >= np.log(20.0)),
        },
        "null_combined": {"mean": round(float(null_B.mean()), 3),
                          "sd": round(float(null_B.std(ddof=1)), 3),
                          "q95": round(float(np.quantile(null_B, 0.95)), 3)},
    }

    # ---------------- 合成功效
    rng = np.random.default_rng(C.SEED + 63)
    power_A = {}
    for delta in (0.0, 0.05, 0.1, 0.2, 0.5):
        hits = {"combined_hedge": 0, "simple_average": 0, "oracle_best_single": 0}
        per = {"kt": 0, "repeat": 0, "transition": 0, "order012": 0}
        for _ in range(B_POWER):
            exps = digit_experts(synthetic_order2(N_POWER, delta, rng))
            lc = hedge(exps)[0]
            la = average(exps)
            singles = {k: np.cumsum(v) for k, v in exps.items()}
            oracle = np.max(np.vstack(list(singles.values())), axis=0)
            hits["combined_hedge"] += lc.max() >= np.log(20.0)
            hits["simple_average"] += la.max() >= np.log(20.0)
            hits["oracle_best_single"] += oracle.max() >= np.log(20.0)
            for k, v in singles.items():
                per[k] += v.max() >= np.log(20.0)
        power_A[str(delta)] = {
            "power": {k: v / B_POWER for k, v in hits.items()},
            "per_expert": {k: v / B_POWER for k, v in per.items()},
        }
    payload["power_A_order2_alternative"] = {
        "alternative": "X_t=(X_{t-2}+B_t) mod 10, B_t=1 w.p. delta else U{0..9}",
        "threshold": "max_t log E >= log 20",
        "table": power_A,
    }

    rng = np.random.default_rng(C.SEED + 64)
    hits_B = {"combined_hedge": 0, "simple_average": 0, "oracle_best_single": 0}
    per_B = {k: 0 for k in exps_B}
    for _ in range(B_POWER):
        exps = value_experts(synthetic_increment(N_POWER, rng))
        lc = hedge(exps)[0]
        la = average(exps)
        singles = {k: np.cumsum(v) for k, v in exps.items()}
        oracle = np.max(np.vstack(list(singles.values())), axis=0)
        hits_B["combined_hedge"] += lc.max() >= np.log(20.0)
        hits_B["simple_average"] += la.max() >= np.log(20.0)
        hits_B["oracle_best_single"] += oracle.max() >= np.log(20.0)
        for k, v in singles.items():
            per_B[k] += v.max() >= np.log(20.0)
    payload["power_B_increment_alternative"] = {
        "alternative": "X_{t+1}=X_t+12345 mod 1e5 (deterministic carry transducer)",
        "threshold": "max_t log E >= log 20",
        "power": {k: v / B_POWER for k, v in hits_B.items()},
        "per_expert": {k: v / B_POWER for k, v in per_B.items()},
    }

    payload["elapsed_seconds"] = round(time.time() - t_start, 1)
    C.write_json("w4_expert_aggregation.json", payload)

    print("[A null]", payload["task_A_positions"]["null_combined"])
    for pos, row in real_A.items():
        print(f"[A {pos}] combined={row['combined_max_log_e']:.2f} p={row['mc_p']:.2f} single={row['single']}")
    print("[B real]", payload["task_B_values"]["real"])
    for delta, row in power_A.items():
        print(f"[A power δ={delta}] {row['power']} per={row['per_expert']}")
    print("[B power]", payload["power_B_increment_alternative"]["power"],
          payload["power_B_increment_alternative"]["per_expert"])
    print("elapsed", payload["elapsed_seconds"])


if __name__ == "__main__":
    main()
