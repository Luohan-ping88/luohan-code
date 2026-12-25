"""激进探索轮（2026-12-25）公共工具：真实数据读取、e 值、算法随机性度量、蒙特卡洛零分布。

设计原则
- 只读仓库内 data/processed/pl5_processed.csv，不写生产目录、不启动日循环；
- 所有随机过程显式固定种子（默认 20261225），结果可逐位复现；
- 统计口径只依赖标准库 + numpy，便于在任意 Python 3.10–3.13 环境复跑。
"""

from __future__ import annotations

import json
import math
import os
from dataclasses import dataclass
from pathlib import Path

import numpy as np

SEED = 20261225
POSITIONS = ("wan", "qian", "bai", "shi", "ge")
N_DIGITS = 10


def repo_root() -> Path:
    """定位仓库根目录（本文件位于 deliverables/radical_20261225/code/）。"""
    return Path(__file__).resolve().parents[3]


def results_dir() -> Path:
    d = Path(__file__).resolve().parents[1] / "results"
    d.mkdir(parents=True, exist_ok=True)
    return d


@dataclass(frozen=True)
class DrawData:
    """一期开奖：期号、日期、5 个位置数字、数值形态（0–99999）。"""

    period: list[str]
    date: list[str]
    digits: np.ndarray  # (n, 5) int8
    values: np.ndarray  # (n,) int32，按 wan..ge 拼成的 5 位数

    def __len__(self) -> int:
        return len(self.values)


def load_draws() -> DrawData:
    """从 CSV 读取真实开奖数据（不依赖 pandas，避免环境差异）。"""
    import csv

    path = repo_root() / "data" / "processed" / "pl5_processed.csv"
    periods: list[str] = []
    dates: list[str] = []
    rows: list[list[int]] = []
    with path.open("r", encoding="utf-8") as fh:
        reader = csv.DictReader(fh)
        for row in reader:
            try:
                digits = [int(row[c]) for c in POSITIONS]
            except (KeyError, TypeError, ValueError):
                continue
            if any(d < 0 or d > 9 for d in digits):
                continue
            periods.append(str(row.get("period", "")).strip())
            dates.append(str(row.get("date", "")).strip())
            rows.append(digits)
    arr = np.asarray(rows, dtype=np.int8)
    values = np.zeros(len(arr), dtype=np.int64)
    for j in range(len(POSITIONS)):
        values = values * 10 + arr[:, j]
    return DrawData(periods, dates, arr, values)


# ---------------------------------------------------------------- e 值工具


def kt_log_evalue(seq: np.ndarray, alphabet: int = N_DIGITS) -> np.ndarray:
    """KT（Krichevsky–Trofimov）混合 e 值的累计对数（向量化）。

    定义（见 PROPOSITION.md 命题 1）：
        q_t(a) = (N_t(a) + 1/2) / (t - 1 + alphabet/2)
        log E_t = sum_{s<=t} log(alphabet * q_s(x_s))
    闭式：log E_t = t log m + logΓ(m/2) − logΓ(t+m/2)
                    + Σ_a [logΓ(N_a(t)+1/2) − logΓ(1/2)]
    返回长度 n 的累计数组，log E_t 即到第 t 期为止的证据量（nats）。
    """
    from scipy.special import gammaln

    seq = np.asarray(seq, dtype=np.int64)
    n = len(seq)
    onehot = np.zeros((n, alphabet), dtype=np.float64)
    onehot[np.arange(n), seq] = 1.0
    cum = np.cumsum(onehot, axis=0)  # 到 t 期（含）的计数
    t = np.arange(1, n + 1, dtype=np.float64)[:, None]
    log_e = (
        t[:, 0] * math.log(alphabet)
        + gammaln(alphabet / 2.0)
        - gammaln(t[:, 0] + alphabet / 2.0)
        + np.sum(gammaln(cum + 0.5) - gammaln(0.5), axis=1)
    )
    return log_e


def betting_repeat_log_evalue(seq: np.ndarray, eps: float = 0.5) -> np.ndarray:
    """针对「重复上一期同位数字」的赌注 e 过程累计对数。

    预测 q_t(a) = (1-eps) * 1/10 + eps * 1{a == x_{t-1}}；
    在 H0（iid 均匀）下 e_t = 10 q_t(x_t) = 1-eps + 10 eps * 1{x_t=x_{t-1}}，
    条件期望为 1，故累计乘积是鞅（命题 1 的推论 2）。
    """
    seq = np.asarray(seq, dtype=np.int64)
    n = len(seq)
    same = (seq[1:] == seq[:-1]).astype(np.float64)
    e = (1.0 - eps) + 10.0 * eps * same
    log_e = np.zeros(n, dtype=np.float64)
    log_e[1:] = np.cumsum(np.log(e))
    return log_e


def betting_transition_log_evalue(seq: np.ndarray, eps: float = 0.25) -> np.ndarray:
    """针对「历史边际偏置」的赌注 e 过程：用历史计数混合均匀预测。

    q_t(a) = (1-eps) * 1/10 + eps * (N_{t-1}(a) + 1/2) / (n_{t-1} + 5)
    在 H0 下 e_t = 10 q_t(x_t)，条件期望仍为 1（因为 q_t 是 F_{t-1}-可测分布），
    但对早期出现的偏置下注更激进，对早停更敏感。
    """
    seq = np.asarray(seq, dtype=np.int64)
    n = len(seq)
    onehot = np.zeros((n, N_DIGITS), dtype=np.float64)
    onehot[np.arange(n), seq] = 1.0
    cum_before = np.cumsum(onehot, axis=0) - onehot  # N_{t-1}
    t_before = np.arange(n, dtype=np.float64)[:, None]
    q = (cum_before + 0.5) / (t_before + 5.0)
    p = (1.0 - eps) / N_DIGITS + eps * q[np.arange(n), seq]
    log_e = np.zeros(n, dtype=np.float64)
    log_e[1:] = np.cumsum(np.log(N_DIGITS * p[1:]))
    return log_e


# ---------------------------------------------------- 算法随机性（非概率）度量


def lz76_complexity(seq: np.ndarray) -> int:
    """LZ76 复杂度（Kaspar–Schuster 线性算法），序列元素可为任意可哈希符号。"""
    s = list(seq)
    n = len(s)
    if n == 0:
        return 0
    c = 1
    l = 1
    i = 0
    k = 1
    k_max = 1
    while True:
        if l + k > n:
            c += 1
            break
        if s[i + k - 1] == s[l + k - 1]:
            k += 1
            if l + k > n:
                c += 1
                break
        else:
            if k > k_max:
                k_max = k
            i += 1
            if i == l:
                c += 1
                l += k_max
                if l + 1 > n:
                    break
                i = 0
                k = 1
                k_max = 1
            else:
                k = 1
    return c


def berlekamp_massey_gf(seq: np.ndarray, p: int) -> int:
    """Berlekamp–Massey：返回 GF(p) 上最短线性反馈移位寄存器长度 L。

    输入 seq 的元素需已 mod p。L 接近 n/2 表示无低阶线性递推；
    L 显著小于 n/2 表示存在可利用的代数结构。
    """
    s = [int(x) % p for x in seq]
    n = len(s)
    c = [1] + [0] * n
    b = [1] + [0] * n
    l = 0
    m = 1

    def inv(a: int) -> int:
        a %= p
        if a == 0:
            raise ZeroDivisionError("GF(p) 逆元不存在")
        return pow(a, p - 2, p) if p > 2 else 1

    for i in range(n):
        d = s[i]
        for j in range(1, l + 1):
            d = (d + c[j] * s[i - j]) % p
        if d == 0:
            m += 1
            continue
        coef = d * inv(b[0]) % p
        t = c[:]
        for j in range(n - m):
            c[j + m] = (c[j + m] - coef * b[j]) % p
        if 2 * l <= i:
            l = i + 1 - l
            b = t
            m = 1
        else:
            m += 1
    return l


def digit_to_bits(d: np.ndarray) -> np.ndarray:
    """把 0–9 数字映射为 4 位二进制（高位在前），返回 (n,4) uint8。"""
    out = np.zeros((len(d), 4), dtype=np.uint8)
    for b in range(4):
        out[:, 3 - b] = (d >> b) & 1
    return out


# ------------------------------------------------------------ 蒙特卡洛零分布


def mc_max_log_evalue(
    n: int,
    alphabet: int = N_DIGITS,
    reps: int = 500,
    seed: int = SEED,
    kind: str = "kt",
    eps: float = 0.5,
) -> np.ndarray:
    """iid 均匀零假设下，累计 log e 值最大值 max_t log E_t 的 MC 分布。"""
    rng = np.random.default_rng(seed)
    out = np.empty(reps, dtype=np.float64)
    for r in range(reps):
        seq = rng.integers(0, alphabet, size=n)
        if kind == "kt":
            le = kt_log_evalue(seq, alphabet)
        elif kind == "repeat":
            le = betting_repeat_log_evalue(seq, eps)
        elif kind == "transition":
            le = betting_transition_log_evalue(seq, eps)
        else:
            raise ValueError(kind)
        out[r] = float(np.max(le))
    return out


def mc_lz_and_bm(
    n: int, alphabet: int, reps: int = 200, seed: int = SEED, bm_p: int = 2
) -> dict:
    """iid 均匀零假设下 LZ76 的 MC 分布（BM 单独用 mc_bm_prefix 计算，避免 O(n²) 过慢）。"""
    rng = np.random.default_rng(seed)
    lz = np.empty(reps, dtype=np.int64)
    for r in range(reps):
        seq = rng.integers(0, alphabet, size=n)
        lz[r] = lz76_complexity(seq)
    return {"lz": lz}


def mc_bm_prefix(n: int, bm_p: int = 2, reps: int = 20, seed: int = SEED) -> np.ndarray:
    """iid 均匀零假设下，长度 n 前缀的 GF(p) 线性复杂度 MC 分布。"""
    rng = np.random.default_rng(seed + 17)
    out = np.empty(reps, dtype=np.int64)
    for r in range(reps):
        seq = rng.integers(0, 2, size=n) if bm_p == 2 else rng.integers(0, bm_p, size=n)
        out[r] = berlekamp_massey_gf(seq, bm_p)
    return out


def mc_bm_prefix_max(
    n: int, planes: int = 4, reps: int = 20, seed: int = SEED
) -> np.ndarray:
    """同长度下 4 条独立二进制流的「最大线性复杂度」零分布（用于多平面取 max 的口径）。"""
    rng = np.random.default_rng(seed + 29)
    out = np.empty(reps, dtype=np.int64)
    for r in range(reps):
        vals = [
            berlekamp_massey_gf(rng.integers(0, 2, size=n), 2) for _ in range(planes)
        ]
        out[r] = max(vals)
    return out


def mc_pvalue(null: np.ndarray, observed: float) -> float:
    """右尾 MC p 值：(1 + #{null >= obs}) / (B + 1)。"""
    b = len(null)
    return float((1 + int(np.sum(null >= observed))) / (b + 1))


def wilson_ci(k: int, n: int, z: float = 1.959963984540054) -> tuple[float, float]:
    """二项比例的 Wilson 95% 置信区间。"""
    if n == 0:
        return (0.0, 1.0)
    p = k / n
    denom = 1.0 + z * z / n
    center = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return (max(0.0, center - half), min(1.0, center + half))


def write_json(name: str, payload: dict) -> Path:
    path = results_dir() / name
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=False) + "\n",
        encoding="utf-8",
    )
    return path


def dump_env() -> dict:
    import platform
    import sys

    return {
        "python": sys.version.split()[0],
        "platform": platform.platform(),
        "numpy": np.__version__,
        "seed": SEED,
        "cwd": os.getcwd(),
    }
