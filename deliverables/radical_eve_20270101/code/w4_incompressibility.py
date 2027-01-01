"""B37（范式挑战 · 非概率型判据）：**算法不可压缩性**作为证据度量，及其不可能性定理。

新证据度量（不是概率模型，而是算法复杂度）：
  对长为 n 的数字流 σ，取定一族可计算压缩器 `Comp`（bz2 / lzma / zlib，参数固定），
  定义压缩长度 `L(σ) = |Comp(σ)|`，与零分布（**列内置换**：每个位置各自独立打乱，
  保持边缘分布、破坏时间结构）比较，得 `z = (L(σ) − μ_null)/s_null`。
  判据：`z ≪ 0` ⇒ 流具有可压缩规律；`z ≈ 0` ⇒ 在 `Comp` 的分辨率下与"无结构"不可区分。
  这是 Martin-Löf 随机性检验的直接实现：**不依赖任何概率参数化**。

命题（详见 docs/PROPOSITION_eve_20270101.md §P37）：

  P37（不可压缩性无法否证确定性）
    设微状态轨道 `θ_{t+1} = 2θ_t mod 1`（加倍映射），读出 `d_t = floor(10^5 θ_t)` 的五位数字。
    (a) 若 `θ_0 = u/q` 有理，则轨道**最终周期**，周期整除 `ord_q(2)` ⇒ 流可压缩（低复杂度确定性）。
    (b) 若 `θ_0` 的二进制展开 Martin-Löf 随机，则 `K(d_{1:n}) = K(θ_0) + O(1) = n + O(1)`
        （读出与 θ_0 之间是可计算双射）⇒ 对任何可计算压缩器都**不可压缩**，
        尽管该系统只有 **1 个参数**且完全确定。
    ⇒ 存在一族"单参数确定性系统"是任何压缩类判据**无法否证**的。可压缩性判据的有效范围
      只能是"低复杂度确定性"（短周期、低阶递推、低熵），不能触及"算法随机但确定"的混沌微状态。

实验（事前判据见 PREREGISTRATION_eve_20270101.md §D）：
  D-d1 真实数据 vs 列内置换零分布（200 次）× 3 压缩器
  D-d2 混沌微状态玩具（logistic r=4，非退化）——预期**无功效**（|z|<3）
  D-d3 低复杂度确定性（周期 2/8/100/1000 循环）——预期显著检出
  D-d4 有理初值的精确周期检测（Fraction 精确算术）vs 无理初值
  D-d5 压缩 z 值随周期 P 的退化曲线（判据的有效范围）

运行：``/home/trae/venv-pl5-312/bin/python w4_incompressibility.py``
"""

from __future__ import annotations

import bz2
import hashlib
import lzma
import math
import zlib
from fractions import Fraction

import numpy as np

import eve_common as C

N_PERM = 200
PERIODS = (2, 8, 100, 1000)


def compress_len(buf: bytes) -> dict:
    return {
        "bz2": len(bz2.compress(buf, compresslevel=9)),
        "lzma": len(lzma.compress(buf, preset=9)),
        "zlib": len(zlib.compress(buf, 9)),
        "raw": len(buf),
    }


def to_bytes(digits: np.ndarray) -> bytes:
    return bytes(int(x) for x in np.asarray(digits, dtype=np.int64).ravel())


def permute_columns(digits: np.ndarray, rng) -> np.ndarray:
    out = np.empty_like(digits)
    for j in range(digits.shape[1]):
        out[:, j] = digits[rng.permutation(len(digits)), j]
    return out


def z_test(digits: np.ndarray, n_perm: int, rng) -> dict:
    obs = compress_len(to_bytes(digits))
    null = {k: [] for k in ("bz2", "lzma", "zlib")}
    for _ in range(n_perm):
        cl = compress_len(to_bytes(permute_columns(digits, rng)))
        for k in null:
            null[k].append(cl[k])
    out = {"raw_len": obs["raw"], "compressors": {}}
    for k, vals in null.items():
        a = np.asarray(vals, dtype=float)
        mu, sd = float(a.mean()), float(a.std(ddof=1))
        z = (obs[k] - mu) / sd if sd > 0 else 0.0
        p = (1 + int(np.sum(a <= obs[k]))) / (len(a) + 1)
        out["compressors"][k] = {
            "L_obs": int(obs[k]), "null_mean": mu, "null_sd": sd,
            "ratio": float(obs[k] / obs["raw"]), "z": float(z), "p_one_sided": float(p),
        }
    return out


def logistic_digits(n: int, x0: float) -> np.ndarray:
    x = np.empty(n, dtype=np.float64)
    y = float(x0)
    for t in range(n):
        x[t] = y
        y = 4.0 * y * (1.0 - y)
    levels = np.clip(np.floor(y_digits(x)), 0, C.N_DIGITS**5 - 1)
    return split_levels(levels)


def y_digits(x: np.ndarray) -> np.ndarray:
    return x * (C.N_DIGITS**5)


def split_levels(levels: np.ndarray) -> np.ndarray:
    n = len(levels)
    dig = np.empty((n, 5), dtype=np.int64)
    for i in range(5):
        dig[:, i] = (levels // (C.N_DIGITS ** (4 - i))) % C.N_DIGITS
    return dig


def periodic_digits(n: int, period: int, seed: int = 0) -> np.ndarray:
    rng = np.random.default_rng(seed)
    block = rng.integers(0, C.N_DIGITS, size=(period, 5)).astype(np.int64)
    reps = n // period + 1
    return np.tile(block, (reps, 1))[:n]


def doubling_period(theta0: Fraction, limit: int = 20000) -> int | None:
    """精确算术下 2θ mod 1 的最小正周期（有理初值必然周期）。"""
    seen = {}
    x = theta0
    for t in range(limit):
        num, den = x.numerator, x.denominator
        key = (num % den, den)
        if key in seen:
            return t - seen[key]
        seen[key] = t
        x = (2 * x) % 1
    return None


def rational_orbit_digits(theta0: Fraction, n: int) -> np.ndarray:
    x = theta0
    levels = np.empty(n, dtype=np.int64)
    for t in range(n):
        levels[t] = int(x * (C.N_DIGITS**5))
        x = (2 * x) % 1
    return split_levels(np.clip(levels, 0, C.N_DIGITS**5 - 1))


def main() -> None:
    data = C.load_draws()
    n = len(data)
    rng = np.random.default_rng(C.SEED + 31)
    payload = {"env": C.dump_env(), "prereg": "PREREGISTRATION_eve_20270101.md §D",
               "n_perm": N_PERM}

    # D-d1 真实数据
    payload["real"] = z_test(data.digits, N_PERM, rng)
    print(f"[D-d1] real z: " + str({k: round(v["z"], 2) for k, v in payload["real"]["compressors"].items()}), flush=True)

    # D-d2 混沌微状态（确定性、算法随机）
    chaos = {}
    for i, x0 in enumerate((0.3141592653589793, 1.0 / math.pi, 0.2718281828459045)):
        d = logistic_digits(n, x0)
        chaos[f"logistic_x0_{i}"] = z_test(d, N_PERM, rng)
        print(f"[D-d2] logistic{x0:.6f} z: "
              + str({k: round(v["z"], 2) for k, v in chaos[f"logistic_x0_{i}"]["compressors"].items()}),
              flush=True)
    payload["chaos_microstate"] = chaos

    # D-d2' iid 对照
    iid = {}
    for i in range(2):
        d = rng.integers(0, C.N_DIGITS, size=(n, 5)).astype(np.int64)
        iid[f"iid_{i}"] = z_test(d, N_PERM, rng)
    payload["iid_controls"] = iid

    # D-d2'' 机制：粗粒度读出的**局部可预测性**（解释为什么压缩器有功效）
    def local_predictability(digits: np.ndarray, atoms: int = C.N_DIGITS**5, peak_hits: int = 8) -> dict:
        lv = np.zeros(len(digits), dtype=np.int64)
        for j in range(5):
            lv = lv * 10 + digits[:, j]
        nxt = np.empty(len(lv) - 1, dtype=np.int64)
        nxt[:] = lv[1:]
        # 由 x 区间 [lv/1e5,(lv+1)/1e5) 经 logistic r=4 的像区间，估计其后继落在哪个原子段
        lo = lv[:-1] / C.N_DIGITS**5
        hi = (lv[:-1] + 1) / C.N_DIGITS**5
        flo = 4 * lo * (1 - lo)
        fhi = 4 * hi * (1 - hi)
        a0 = np.minimum(flo, fhi)
        a1 = np.maximum(flo, fhi)
        inside = (nxt / C.N_DIGITS**5 >= a0) & (nxt / C.N_DIGITS**5 <= a1)
        return {"coverage_rate": float(inside.mean()),
                "mean_image_atoms": float(np.mean((a1 - a0) * C.N_DIGITS**5))}

    payload["local_predictability"] = {
        "logistic": local_predictability(logistic_digits(n, 0.3141592653589793)),
        "real": local_predictability(np.asarray(data.digits)),
    }
    print(f"[D-d2] local predictability: {payload['local_predictability']}", flush=True)

    # D-d3 低复杂度确定性
    per = {}
    for p in PERIODS:
        d = periodic_digits(n, p, seed=p)
        per[f"period_{p}"] = z_test(d, 60, rng)
        print(f"[D-d3] period {p}: "
              + str({k: round(v["z"], 1) for k, v in per[f"period_{p}"]["compressors"].items()}),
              flush=True)
    payload["periodic"] = per

    # D-d4 有理 vs 无理初值
    payload["orbit_periods"] = {
        "1/3": doubling_period(Fraction(1, 3)),
        "2/7": doubling_period(Fraction(2, 7)),
        "5/31": doubling_period(Fraction(5, 31)),
        "sqrt2-1(irrational)": None,
    }
    payload["rational_orbit"] = {
        "theta0=1/3": z_test(rational_orbit_digits(Fraction(1, 3), n), 60, rng),
        "theta0=5/31": z_test(rational_orbit_digits(Fraction(5, 31), n), 60, rng),
    }

    # ---------------- 判据
    rc = payload["real"]["compressors"]
    d1 = all(abs(v["z"]) < 2 for v in rc.values())
    d2 = all(abs(c["z"]) < 3 for r in chaos.values() for c in r["compressors"].values())
    d3 = all(v["compressors"]["lzma"]["z"] < -10 for v in per.values())
    d4 = (payload["orbit_periods"]["1/3"] is not None
          and payload["orbit_periods"]["1/3"] <= 100
          and payload["orbit_periods"]["2/7"] is not None
          and payload["orbit_periods"]["2/7"] <= 100
          and payload["rational_orbit"]["theta0=1/3"]["compressors"]["lzma"]["z"] < -5)

    payload["verdicts"] = {
        "D-d1_real_indistinguishable_from_permutation(|z|<2)": bool(d1),
        "D-d2_chaotic_microstate_no_power(|z|<3)": bool(d2),
        "D-d3_low_complexity_detected(z<-10)": bool(d3),
        "D-d4_rational_exact_period_and_detectable": bool(d4),
    }
    payload["summary"] = {
        "real_z": {k: v["z"] for k, v in rc.items()},
        "real_ratio": {k: v["ratio"] for k, v in rc.items()},
        "chaos_z_max_abs": max(abs(v["z"]) for v in chaos.values() for v in v["compressors"].values()),
        "period_z": {k: v["compressors"]["lzma"]["z"] for k, v in per.items()},
        "periods": payload["orbit_periods"],
        "sha256_data": hashlib.sha256(to_bytes(data.digits)).hexdigest(),
    }
    path = C.write_json("w4_incompressibility.json", payload)
    print(f"[w4] wrote {path}")
    for k, v in payload["verdicts"].items():
        print(f"  {'PASS' if v else 'FAIL'} {k}")


if __name__ == "__main__":
    main()
