"""W2 · GF(2)^20 / GF(5)^10 上的矩阵线性递推可解性检验（新代数对象）。

对象定义：把每期 5 位数字编码为域向量 y_t ∈ F^d
  · GF(2)：每位数字取 4 位二进制，d=20（5×4）；
  · GF(5)：每位数字取 2 位五进制（x = 5a+b），d=10（5×2）。

k 阶矩阵线性微状态（matrix linear microstate）：
      y_t = Σ_{i=1..k} A_i y_{t-i} + b,   A_i ∈ F^{d×d}, b ∈ F^d
这是一类确定性生成机制：给定最近 k 期的 (位级) 观测即可完全决定下一期。

命题 19：给定 y_0..y_{n-1}，上述微状态存在 ⟺ 线性方程组 M·θ = y 相容，
  M 为 d(n-k) × (k·d² + d) 矩阵。若不相容，则**整类** k 阶矩阵线性微状态被否证
  （含所有跨位置耦合）。在 iid 均匀零假设下，随机数据相容概率 ≤ |F|^{-(行数-秩)}。

实现：GF(2) 用 uint64 位打包 + 全 Gauss–Jordan；GF(5) 用 uint8 模运算。
"""

from __future__ import annotations

import math
import time

import numpy as np

import common as C


# ---------------------------------------------------------------- 编码


def encode_bits(digits: np.ndarray) -> np.ndarray:
    """(n,5) 数字 → (n,20) GF(2) 位向量（每位数字 4 bit，MSB→LSB）。"""
    d = np.asarray(digits, dtype=np.int64)
    n = d.shape[0]
    out = np.zeros((n, 20), dtype=np.uint8)
    for p in range(5):
        for k in range(4):
            out[:, p * 4 + k] = (d[:, p] >> (3 - k)) & 1
    return out


def encode_base5(digits: np.ndarray) -> np.ndarray:
    """(n,5) 数字 → (n,10) GF(5) 向量（每位数字 2 个五进制位）。"""
    d = np.asarray(digits, dtype=np.int64)
    out = np.zeros((d.shape[0], 10), dtype=np.uint8)
    for p in range(5):
        out[:, p * 2] = d[:, p] // 5
        out[:, p * 2 + 1] = d[:, p] % 5
    return out


# ---------------------------------------------------------------- GF(2) 求解


def gf2_build(y: np.ndarray, k: int, bias: bool = True) -> tuple[np.ndarray, np.ndarray, list]:
    """构造 GF(2) 方程组（位打包）。返回 (系数矩阵 rows×W, rhs, 未知量索引表)。"""
    n, d = y.shape
    unk: list[tuple] = []
    for i in range(1, k + 1):
        for r in range(d):
            for c in range(d):
                unk.append(("A", i, r, c))
    if bias:
        unk.extend([("b", 0, r, -1) for r in range(d)])
    cols = len(unk)
    rows = d * (n - k)
    W = (cols + 1 + 63) // 64  # 末位留给 rhs
    M = np.zeros((rows, W), dtype=np.uint64)
    rhs = np.zeros(rows, dtype=np.uint8)
    col_of = {key: j for j, key in enumerate(unk)}
    for t in range(k, n):
        base = (t - k) * d
        for r in range(d):
            row = base + r
            word_idx = []
            for i in range(1, k + 1):
                yv = y[t - i]
                nz = np.nonzero(yv)[0]
                for c in nz:
                    j = col_of[("A", i, r, int(c))]
                    M[row, j // 64] |= np.uint64(1 << (j % 64))
                    word_idx.append(j)
            if bias:
                j = col_of[("b", 0, r, -1)]
                M[row, j // 64] |= np.uint64(1 << (j % 64))
            rhs[row] = y[t, r]
    return M, rhs, unk


def gf2_solve(M: np.ndarray, rhs: np.ndarray) -> dict:
    """全 Gauss–Jordan（位打包），返回秩、违反方程数、相容性。"""
    rows = M.shape[0]
    cols = M.shape[1] * 64 - 1  # 末位是 rhs 预留位
    pivot_row_of_col = {}
    r = 0
    for p in range(cols):
        word, bit = p // 64, p % 64
        if r >= rows:
            break
        colbits = ((M[r:, word] >> np.uint64(bit)) & np.uint64(1)).astype(bool)
        if not colbits.any():
            continue
        idx = r + int(np.argmax(colbits))
        if idx != r:
            M[[r, idx]] = M[[idx, r]]
            rhs[[r, idx]] = rhs[[idx, r]]
        mask = ((M[:, word] >> np.uint64(bit)) & np.uint64(1)).astype(bool)
        mask[r] = False
        if mask.any():
            M[mask] ^= M[r]
            rhs[mask] ^= rhs[r]
        pivot_row_of_col[p] = r
        r += 1
    zero_rows = ~np.any(M[:, : (cols + 1 + 63) // 64], axis=1)
    violated = int(np.sum(zero_rows & (rhs == 1)))
    return {
        "rank": r,
        "rows": rows,
        "cols": cols,
        "violated_equations": violated,
        "consistent": bool(violated == 0),
        "expected_violated_under_iid": (rows - r) / 2.0,
        # 命题 19 的零假设上界：相容概率 ≤ 2^{-(行数-秩)}
        "iid_consistency_prob_upper_bound_log10": float(-(rows - r) * math.log10(2)),
    }


# ---------------------------------------------------------------- GF(5) 求解


def gf5_build(y: np.ndarray, k: int, bias: bool = True) -> tuple[np.ndarray, np.ndarray, list]:
    n, d = y.shape
    unk: list[tuple] = []
    for i in range(1, k + 1):
        for r in range(d):
            for c in range(d):
                unk.append(("A", i, r, c))
    if bias:
        unk.extend([("b", 0, r, -1) for r in range(d)])
    cols = len(unk)
    rows = d * (n - k)
    M = np.zeros((rows, cols), dtype=np.int16)
    rhs = np.zeros(rows, dtype=np.int16)
    col_of = {key: j for j, key in enumerate(unk)}
    for t in range(k, n):
        base = (t - k) * d
        for r in range(d):
            row = base + r
            for i in range(1, k + 1):
                yv = y[t - i]
                nz = np.nonzero(yv)[0]
                for c in nz:
                    M[row, col_of[("A", i, r, int(c))]] = int(yv[c])
            if bias:
                M[row, col_of[("b", 0, r, -1)]] = 1
            rhs[row] = int(y[t, r])
    return M, rhs, unk


def gf5_solve(M: np.ndarray, rhs: np.ndarray) -> dict:
    rows, cols = M.shape
    M = M.astype(np.int16)
    rhs = rhs.astype(np.int16)
    inv = np.array([0, 1, 3, 2, 4], dtype=np.int16)  # mod 5 乘法逆
    r = 0
    for p in range(cols):
        if r >= rows:
            break
        nz = np.nonzero(M[r:, p])[0]
        if len(nz) == 0:
            continue
        idx = r + int(nz[0])
        if idx != r:
            M[[r, idx]] = M[[idx, r]]
            rhs[[r, idx]] = rhs[[idx, r]]
        factor = (inv[M[r, p]] * M[:, p]) % 5
        factor[r] = 0
        sel = factor != 0
        M[sel] = (M[sel] - factor[sel, None] * M[r][None, :]) % 5
        rhs[sel] = (rhs[sel] - factor[sel] * rhs[r]) % 5
        r += 1
    zero_rows = ~np.any(M, axis=1)
    violated = int(np.sum(zero_rows & (rhs != 0)))
    return {
        "rank": r,
        "rows": rows,
        "cols": cols,
        "violated_equations": violated,
        "consistent": bool(violated == 0),
        "expected_violated_under_iid": (rows - r) * (4.0 / 5.0),
    }


# ---------------------------------------------------------------- 对照与主流程


def synth_matrix_recurrence(n: int, d: int, k: int, rng: np.random.Generator, q: int = 2,
                            noise: float = 0.0) -> np.ndarray:
    """用随机 A_i（每行恰好 1 个非零元）生成顺序列，可叠加逐位噪声。"""
    A = []
    for _ in range(k):
        M = np.zeros((d, d), dtype=np.int64)
        for r in range(d):
            M[r, int(rng.integers(0, d))] = 1 + int(rng.integers(0, q - 1))
        A.append(M)
    y = np.zeros((n, d), dtype=np.int64)
    y[0] = rng.integers(0, q, size=d)
    for t in range(1, n):
        acc = np.zeros(d, dtype=np.int64)
        for i in range(1, k + 1):
            if t - i >= 0:
                acc += A[i - 1] @ y[t - i]
        y[t] = acc % q
    if noise > 0:
        flip = rng.random((n, d)) < noise
        y = np.where(flip, (y + rng.integers(1, q, size=(n, d))) % q, y)
    return y.astype(np.uint8)


def synth_nonlinear(n: int, d: int, rng: np.random.Generator) -> np.ndarray:
    """非线性耦合（AND 项）：y_t[r] = y_{t-1}[r] xor (y_{t-2}[r+1] and y_{t-3}[r+2])。

    与线性类的边界对照：若该序列仍被判「相容」，则说明检验对非线性不敏感。
    """
    y = np.zeros((n, d), dtype=np.uint8)
    y[:3] = rng.integers(0, 2, size=(3, d))
    idx1 = np.roll(np.arange(d), -1)
    idx2 = np.roll(np.arange(d), -2)
    for t in range(3, n):
        y[t] = (y[t - 1] ^ (y[t - 2][idx1] & y[t - 3][idx2])) & 1
    return y


def add_z(res: dict, p_fail: float = 0.5) -> dict:
    """把违反方程数标准化：z = (obs - E0)/sd0，E0/sd0 取 iid 零分布。"""
    rows = res["rows"]
    exp = res["expected_violated_under_iid"]
    sd = math.sqrt(rows * p_fail * (1 - p_fail))
    res["z_vs_iid"] = float((res["violated_equations"] - exp) / sd) if sd > 0 else 0.0
    return res


def main() -> None:
    t0 = time.time()
    d = C.load_draws()
    payload: dict = {
        "workflow": "W2 matrix linear recurrence over GF(2)^20 / GF(5)^10",
        "env": C.dump_env(),
        "n_draws": len(d),
        "period_range": [d.period[0], d.period[-1]],
        "gf2": {},
        "gf5": {},
        "controls": {},
    }

    y2 = encode_bits(d.digits)
    for k in (1, 2, 3):
        M, rhs, _ = gf2_build(y2, k, bias=True)
        res = add_z(gf2_solve(M, rhs.copy()))
        payload["gf2"][f"k{k}"] = res
        print("gf2", k, res["rank"], res["violated_equations"], res["consistent"])

    y5 = encode_base5(d.digits)
    for k in (1, 2):
        M, rhs, _ = gf5_build(y5, k, bias=True)
        res = add_z(gf5_solve(M, rhs.copy()), p_fail=0.8)
        payload["gf5"][f"k{k}"] = res
        print("gf5", k, res["rank"], res["violated_equations"], res["consistent"])

    # 对照：真递推 / 带噪递推 / 非线性耦合 / iid
    rng = np.random.default_rng(C.SEED)
    ctrl = {}
    y_true = synth_matrix_recurrence(4000, 20, 2, rng, q=2, noise=0.0)
    M, rhs, _ = gf2_build(y_true, 2, bias=True)
    r = gf2_solve(M, rhs.copy())
    ctrl["true_k2_noiseless"] = add_z(r)
    y_noisy = synth_matrix_recurrence(4000, 20, 2, rng, q=2, noise=0.02)
    M, rhs, _ = gf2_build(y_noisy, 2, bias=True)
    ctrl["true_k2_noise_2pct"] = add_z(gf2_solve(M, rhs.copy()))
    y_nl = synth_nonlinear(4000, 20, np.random.default_rng(C.SEED + 11))
    M, rhs, _ = gf2_build(y_nl, 2, bias=True)
    ctrl["nonlinear_high_entropy"] = add_z(gf2_solve(M, rhs.copy()))
    ctrl["nonlinear_high_entropy"]["bit_balance"] = float(y_nl.mean())

    # 边界：低熵非线性轨迹可能被线性递推「吸收」（种子扫描记录可复现的实例）
    absorbed, tried = None, 0
    for seed in range(0, 40):
        tried += 1
        y_try = synth_nonlinear(2000, 20, np.random.default_rng(seed))
        M2, rhs2, _ = gf2_build(y_try, 2, bias=True)
        r2 = gf2_solve(M2, rhs2.copy())
        if r2["consistent"]:
            absorbed = {"seed": seed, "bit_balance": float(y_try.mean()), **r2}
            break
    ctrl["nonlinear_absorbed_case"] = absorbed
    ctrl["nonlinear_absorbed_seeds_tried"] = tried
    y_iid = rng.integers(0, 2, size=(4000, 20)).astype(np.uint8)
    M, rhs, _ = gf2_build(y_iid, 2, bias=True)
    ctrl["iid_random_k2"] = add_z(gf2_solve(M, rhs.copy()))
    # 阶错配：真 k=3 用 k=2 检验
    y_k3 = synth_matrix_recurrence(4000, 20, 3, rng, q=2, noise=0.0)
    M, rhs, _ = gf2_build(y_k3, 2, bias=True)
    ctrl["true_k3_tested_as_k2"] = add_z(gf2_solve(M, rhs.copy()))
    payload["controls"] = ctrl

    payload["elapsed_sec"] = round(time.time() - t0, 1)
    C.write_json("w2_matrix_recurrence.json", payload)
    print("W2 done", payload["elapsed_sec"])


if __name__ == "__main__":
    main()
