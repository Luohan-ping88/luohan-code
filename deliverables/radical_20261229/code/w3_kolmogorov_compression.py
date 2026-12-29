"""W3 · 压缩式（Kolmogorov 型）e 值：非概率型不可压缩性判据。

命题 20（压缩 e 值的精确上界）：
  记 C_U 为通用前缀机的最短描述长度。对长度 n、字母表 10 的串 x，
      #{x : C_U(x) ≤ n·log2 10 − Δ} ≤ 2^{n·log2 10 − Δ}
  因此在「iid 均匀」零假设下
      P( C_U(X) ≤ n·log2 10 − Δ ) ≤ 2^{−Δ}。
  即 E_Δ := 2^{n·log2 10 − C_U(x)} 是一个有效 e 值（Ville：P(∃ 时刻 E ≥ 1/α) ≤ α）。
  与 KT/CTW 等「模型型」判据的区别：不预设阶数、不预设平稳性，对**任何**有限描述
  长度的确定性生成器都一致（若 x 由长度 L 的程序生成，则 C_U(x) ≤ L + O(log n)）。

实操：C_U 不可计算，用 lzma/bz2/zlib 作为上界近似（C_LZMA ≥ C_U），故
  Δ_eff = n·log2 10 − C_LZMA − overhead，overhead 用置换零分布标定；
同时给出精确置换 p 值（iid ⇒ 可交换 ⇒ 置换检验精确）。
"""

from __future__ import annotations

import bz2
import lzma
import math
import time
import zlib

import numpy as np

import common as C


def compress_bits(data: bytes, kind: str = "lzma") -> int:
    if kind == "lzma":
        blob = lzma.compress(data, preset=9 | lzma.PRESET_EXTREME)
    elif kind == "bz2":
        blob = bz2.compress(data, compresslevel=9)
    else:
        blob = zlib.compress(data, 9)
    return len(blob) * 8


def to_bytes(seq: np.ndarray) -> bytes:
    return bytes(int(v) for v in np.asarray(seq).tolist())


def delta_bits(seq: np.ndarray, kind: str = "lzma") -> dict:
    """Δ = n·log2 10 − C(x)（bit），及对应 e 值上界 2^Δ 与 p 上界 2^{-Δ}。"""
    n = len(seq)
    c = compress_bits(to_bytes(seq), kind)
    ideal = n * math.log2(10.0)
    delta = ideal - c
    return {
        "n": n,
        "compressed_bits": c,
        "ideal_bits": ideal,
        "delta_bits": delta,
        "delta_bits_per_draw": delta / max(n, 1),
        "kologorov_evalue_log2": delta,
        "p_upper_bound_log10": -delta * math.log10(2.0),
    }


def permutation_null(seq: np.ndarray, reps: int, seed: int, kind: str = "lzma") -> np.ndarray:
    rng = np.random.default_rng(seed)
    out = np.empty(reps, dtype=np.float64)
    base = np.asarray(seq, dtype=np.int64).copy()
    for i in range(reps):
        rng.shuffle(base)
        out[i] = delta_bits(base, kind)["delta_bits"]
    return out


def joint_delta(digits: np.ndarray, kind: str = "lzma") -> dict:
    """跨位置联合：Δ_joint = Σ_i C(x_i) − C(交织后的 5 字节/期流)（bit）。"""
    n, m = digits.shape
    indiv = [compress_bits(to_bytes(digits[:, j]), kind) for j in range(m)]
    inter = compress_bits(bytes(int(v) for v in digits.reshape(-1).tolist()), kind)
    return {
        "individual_bits": indiv,
        "sum_individual_bits": int(sum(indiv)),
        "joint_interleaved_bits": inter,
        "delta_joint_bits": int(sum(indiv) - inter),
        "n": n,
    }


def joint_permutation_null(digits: np.ndarray, reps: int, seed: int, kind: str = "lzma") -> np.ndarray:
    """零校准：各位置独立置换（保留各自边际，破坏跨位置对齐）。"""
    rng = np.random.default_rng(seed)
    n, m = digits.shape
    out = np.empty(reps, dtype=np.float64)
    for i in range(reps):
        d = digits.copy()
        for j in range(m):
            rng.shuffle(d[:, j])
        out[i] = joint_delta(d, kind)["delta_joint_bits"]
    return out


def synthetic_coupled(n: int, delta: float, rng: np.random.Generator) -> np.ndarray:
    """跨位置耦合对照：Y 以概率 δ 等于前一期同位数字（边际仍均匀）。"""
    x = rng.integers(0, 10, size=n).astype(np.int64)
    y = rng.integers(0, 10, size=n).astype(np.int64)
    mask = rng.random(n) < delta
    y[mask] = x[np.maximum(np.arange(n)[mask] - 1, 0)]
    return x, y


def main() -> None:
    t0 = time.time()
    d = C.load_draws()
    payload: dict = {
        "workflow": "W3 Kolmogorov compression e-value",
        "env": C.dump_env(),
        "n_draws": len(d),
        "period_range": [d.period[0], d.period[-1]],
        "compressors": {},
        "real_data": {},
        "joint": {},
        "controls": {},
    }

    reps = 200
    for kind in ("lzma", "bz2", "zlib"):
        payload["compressors"][kind] = {}
        for j, pos in enumerate(C.POSITIONS):
            seq = d.digits[:, j]
            obs = delta_bits(seq, kind)
            null = permutation_null(seq, reps, C.SEED + j, kind)
            obs["perm_p_value"] = C.mc_pvalue(null, obs["delta_bits"])
            obs["null_mean"] = float(np.mean(null))
            obs["null_sd"] = float(np.std(null))
            obs["z_vs_null"] = float((obs["delta_bits"] - obs["null_mean"]) / max(obs["null_sd"], 1e-9))
            payload["compressors"][kind][pos] = obs
            if kind == "lzma":
                payload["real_data"][pos] = obs

    # 跨位置联合压缩
    jd = joint_delta(d.digits, "lzma")
    jnull = joint_permutation_null(d.digits, reps, C.SEED + 99, "lzma")
    jd["perm_p_value"] = C.mc_pvalue(jnull, jd["delta_joint_bits"])
    jd["null_mean"] = float(np.mean(jnull))
    jd["null_sd"] = float(np.std(jnull))
    jd["z_vs_null"] = float((jd["delta_joint_bits"] - jd["null_mean"]) / max(jd["null_sd"], 1e-9))
    payload["joint"] = jd

    # 对照：可压缩性灵敏度（lzma）
    rng = np.random.default_rng(C.SEED + 5)
    n = 5000
    ctrl = {}
    ctrl["iid_uniform"] = delta_bits(rng.integers(0, 10, size=n), "lzma")
    ctrl["period_10_cycle"] = delta_bits(np.arange(n) % 10, "lzma")
    ctrl["fibonacci_mod10"] = delta_bits(C.synthetic_fibonacci(n, rng), "lzma")
    ctrl["markov_delta_0.2"] = delta_bits(C.synthetic_markov(n, 0.2, rng), "lzma")
    ctrl["lag2_delta_0.2"] = delta_bits(C.synthetic_lag(n, 2, 0.2, rng), "lzma")
    for k, v in ctrl.items():
        v["p_upper_bound_log10"] = -v["delta_bits"] * math.log10(2.0)
    payload["controls"]["single_stream"] = ctrl

    # 跨位置耦合灵敏度（δ 网格）
    cross = {}
    for delta in (0.0, 0.1, 0.3, 0.6):
        rng2 = np.random.default_rng(C.SEED + int(delta * 100) + 7)
        x, y = synthetic_coupled(3000, delta, rng2)
        dig = np.stack([x, y], axis=1)
        j = joint_delta(dig, "lzma")
        nl = joint_permutation_null(dig, 100, C.SEED + 3, "lzma")
        cross[str(delta)] = {
            "delta_joint_bits": j["delta_joint_bits"],
            "null_mean": float(np.mean(nl)),
            "null_sd": float(np.std(nl)),
            "perm_p_value": C.mc_pvalue(nl, j["delta_joint_bits"]),
        }
    payload["controls"]["cross_position"] = cross

    payload["elapsed_sec"] = round(time.time() - t0, 1)
    C.write_json("w3_komogorov_compression.json", payload)
    print("W3 done", payload["elapsed_sec"])


if __name__ == "__main__":
    main()
