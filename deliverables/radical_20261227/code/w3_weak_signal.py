"""W3 · 弱信号功效与稀疏先验 e 过程（承路线图 B7）。

事前登记（2026-12-26 路线图 B7）：
  n=5000、δ=0.05 时，KT 阶混合（0..3）检出率 ≥0.8，且边际 KT ≤0.1。

新增对象：稀疏先验 e 过程
    q_t(x) = (1-π)/m + π·q_KT(x | 过去 order 个符号)
可预测凸组合 ⇒ e_t = m·q_t 是检验鞅（任意时有效）。π 控制「把多少质量押在依赖上」，
用于检验「弱信号下稀疏先验是否优于等权阶混合」。
"""

from __future__ import annotations

import math
import time

import numpy as np

import common as C

THRESH = math.log(20.0)


def synthetic_order2(n: int, delta: float, rng: np.random.Generator) -> np.ndarray:
    x = np.empty(n, dtype=np.int64)
    x[0] = int(rng.integers(0, 10))
    x[1] = int(rng.integers(0, 10))
    for t in range(2, n):
        b = 1 if rng.random() < delta else int(rng.integers(0, 10))
        x[t] = (int(x[t - 2]) + b) % 10
    return x


def max_log_e(seq: np.ndarray, method: str) -> float:
    if method == "marginal_kt":
        return float(np.max(C.kt_log_evalue(seq)))
    if method == "order_mix_0_3":
        return float(np.max(C.order_mixture_log_evalue(seq, (0, 1, 2, 3))))
    if method.startswith("sparse_pi"):
        pi = float(method.split("pi")[1].replace("p", "."))
        return float(np.max(C.sparse_prior_log_evalue(seq, order=2, pi=pi)))
    raise ValueError(method)


def main() -> None:
    t0 = time.time()
    d = C.load_draws()
    n = len(d)
    methods = ("marginal_kt", "order_mix_0_3", "sparse_pi0p5", "sparse_pi0p8")
    payload: dict = {
        "workflow": "W3 weak-signal power + sparse-prior e-process (B7)",
        "env": C.dump_env(),
        "n_draws": n,
        "threshold_log20": THRESH,
        "methods": list(methods),
    }

    # 1) 真实数据：各方法 5 位置 max log E 与 MC p（B=120，iid 均匀）
    B = 120
    rng = np.random.default_rng(C.SEED + 21)
    null = {m: np.empty(B) for m in methods}
    for r in range(B):
        sim = rng.integers(0, 10, size=n)
        for m in methods:
            null[m][r] = max_log_e(sim, m)
    payload["null"] = {
        m: {
            "mean": round(float(null[m].mean()), 4),
            "sd": round(float(null[m].std(ddof=1)), 4),
            "q95": round(float(np.quantile(null[m], 0.95)), 4),
        }
        for m in methods
    }
    real = {}
    for j, pos in enumerate(C.POSITIONS):
        seq = d.digits[:, j].astype(np.int64)
        real[pos] = {}
        for m in methods:
            obs = max_log_e(seq, m)
            real[pos][m] = {
                "max_log_e": round(obs, 4),
                "mc_p": C.mc_pvalue(null[m], obs),
                "reject_5pct": bool(obs >= THRESH),
            }
    payload["real"] = real

    # 2) 事前登记实验：n=5000, δ=0.05，reps=100
    rng = np.random.default_rng(C.SEED + 22)
    reps = 100
    hits = {m: 0 for m in methods}
    log_e_samples = {m: [] for m in methods}
    for _ in range(reps):
        sim = synthetic_order2(5000, 0.05, rng)
        for m in methods:
            v = max_log_e(sim, m)
            log_e_samples[m].append(v)
            if v >= THRESH:
                hits[m] += 1
    power_005 = {m: round(hits[m] / reps, 4) for m in methods}
    payload["preregistered_B7"] = {
        "setting": "n=5000, delta=0.05, reps=100, threshold log 20",
        "power": power_005,
        "mean_max_log_e": {m: round(float(np.mean(v)), 4) for m, v in log_e_samples.items()},
        "prediction": "order_mix_0_3 power >= 0.8 and marginal_kt <= 0.1",
        "verdict": (
            "CONFIRMED"
            if power_005["order_mix_0_3"] >= 0.8 and power_005["marginal_kt"] <= 0.1
            else "REFUTED"
        ),
    }

    # 3) 功效曲线：δ ∈ {0.0,0.02,0.05,0.1,0.2} × n ∈ {1000,5000}
    curves: dict = {}
    for n_rep, rp in ((1000, 100), (5000, 60)):
        rng = np.random.default_rng(C.SEED + 30 + n_rep)
        row = {}
        for delta in (0.0, 0.02, 0.05, 0.1, 0.2):
            h = {m: 0 for m in methods}
            for _ in range(rp):
                sim = synthetic_order2(n_rep, delta, rng)
                for m in methods:
                    if max_log_e(sim, m) >= THRESH:
                        h[m] += 1
            row[str(delta)] = {m: round(h[m] / rp, 4) for m in methods}
        curves[str(n_rep)] = {"reps": rp, "power": row}
    payload["power_curves"] = curves

    # 4) 增长率估计与所需样本量：分别用全程均值与后半段斜率（避开上下文冗余的瞬态）
    growth: dict = {}
    rng = np.random.default_rng(C.SEED + 40)
    for delta in (0.02, 0.05, 0.1, 0.2):
        vals = []
        slopes = []
        for _ in range(30):
            sim = synthetic_order2(5000, delta, rng)
            le = C.order_mixture_log_evalue(sim, (0, 1, 2, 3))
            vals.append(float(le[-1]) / 5000.0)
            slopes.append(float(le[-1] - le[2499]) / 2500.0)
        g = float(np.mean(vals))
        gs = float(np.mean(slopes))
        growth[str(delta)] = {
            "mean_log_growth_per_step_full": round(g, 6),
            "sd_full": round(float(np.std(vals, ddof=1)), 6),
            "mean_log_growth_per_step_second_half": round(gs, 6),
            "sd_second_half": round(float(np.std(slopes, ddof=1)), 6),
            "required_n_approx_from_second_half": int(math.ceil(THRESH / gs)) if gs > 0 else None,
            "note": "全程均值在 δ≤0.1 为负：高阶上下文的 KT 冗余在 n=5000 尚未被弱信号 KL 增益覆盖",
        }
    payload["growth_and_sample_size"] = growth

    payload["elapsed_s"] = round(time.time() - t0, 2)
    C.write_json("w3_weak_signal.json", payload)
    print(f"[W3] done in {payload['elapsed_s']}s")
    print(f"[W3] prereg={payload['preregistered_B7']}")
    print(f"[W3] curves={curves}")
    print(f"[W3] growth={growth}")


if __name__ == "__main__":
    main()
