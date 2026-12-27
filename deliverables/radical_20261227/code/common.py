"""激进探索轮（2026-12-27）公共工具：只读 data/pl5_draws.csv；固定种子；不写生产目录。"""

from __future__ import annotations

import csv
import hashlib
import json
import math
from dataclasses import dataclass
from pathlib import Path

import numpy as np

SEED = 20261227
POSITIONS = ("wan", "qian", "bai", "shi", "ge")
N_DIGITS = 10
N_VALUES = 100_000

HERE = Path(__file__).resolve().parents[1]
DATA_CSV = HERE / "data" / "pl5_draws.csv"
RESULTS = HERE / "results"


def results_dir() -> Path:
    RESULTS.mkdir(parents=True, exist_ok=True)
    return RESULTS


@dataclass(frozen=True)
class DrawData:
    period: list[str]
    date: list[str]
    digits: np.ndarray  # (n,5) int8
    values: np.ndarray  # (n,) int64

    def __len__(self) -> int:
        return len(self.values)


def load_draws() -> DrawData:
    periods: list[str] = []
    dates: list[str] = []
    rows: list[list[int]] = []
    with DATA_CSV.open("r", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            digits = [int(row[c]) for c in POSITIONS]
            if any(d < 0 or d > 9 for d in digits):
                continue
            periods.append(str(row["period"]).strip())
            dates.append(str(row["date"]).strip())
            rows.append(digits)
    arr = np.asarray(rows, dtype=np.int8)
    values = np.zeros(len(arr), dtype=np.int64)
    for j in range(len(POSITIONS)):
        values = values * 10 + arr[:, j]
    return DrawData(periods, dates, arr, values)


def data_sha256() -> str:
    return hashlib.sha256(DATA_CSV.read_bytes()).hexdigest()


# ---------------------------------------------------------------- e 值工具


def kt_log_evalue(seq: np.ndarray, alphabet: int = N_DIGITS) -> np.ndarray:
    """联立 KT 边际混合 e 值累计对数（Γ 闭式）。"""
    from scipy.special import gammaln

    seq = np.asarray(seq, dtype=np.int64)
    n = len(seq)
    onehot = np.zeros((n, alphabet), dtype=np.float64)
    onehot[np.arange(n), seq] = 1.0
    cum = np.cumsum(onehot, axis=0)
    t = np.arange(1, n + 1, dtype=np.float64)
    return (
        t * math.log(alphabet)
        + gammaln(alphabet / 2.0)
        - gammaln(t + alphabet / 2.0)
        + np.sum(gammaln(cum + 0.5) - gammaln(0.5), axis=1)
    )


def order_mixture_log_evalue(
    seq: np.ndarray, orders: tuple[int, ...] = (0, 1, 2, 3), alphabet: int = N_DIGITS
) -> np.ndarray:
    """KT 阶混合 e 过程：q_t = Σ_k w_k q_k(x_t | 过去 k 个符号)，固定等权。"""
    seq = np.asarray(seq, dtype=np.int64)
    n = len(seq)
    w = np.full(len(orders), 1.0 / len(orders))
    counts: list[dict[tuple, np.ndarray]] = [dict() for _ in orders]
    log_e = np.zeros(n, dtype=np.float64)
    for t in range(n):
        x = int(seq[t])
        probs = np.zeros(len(orders), dtype=np.float64)
        ctxs: list[tuple | None] = []
        for oi, k in enumerate(orders):
            if k > 0 and t < k:
                ctxs.append(None)
                probs[oi] = 1.0 / alphabet
                continue
            ctx = tuple(int(v) for v in seq[t - k:t]) if k > 0 else ()
            ctxs.append(ctx)
            cnt = counts[oi].get(ctx)
            probs[oi] = 1.0 / alphabet if cnt is None else (cnt[x] + 0.5) / (cnt.sum() + alphabet / 2.0)
        q = float(np.dot(w, probs))
        log_e[t] = math.log(alphabet * q) + (log_e[t - 1] if t > 0 else 0.0)
        for oi in range(len(orders)):
            ctx = ctxs[oi]
            if ctx is None:
                continue
            cnt = counts[oi].get(ctx)
            if cnt is None:
                cnt = np.zeros(alphabet, dtype=np.float64)
                counts[oi][ctx] = cnt
            cnt[x] += 1.0
    return log_e


def sparse_prior_log_evalue(
    seq: np.ndarray, order: int = 2, pi: float = 0.5, alphabet: int = N_DIGITS
) -> np.ndarray:
    """稀疏先验 e 过程：q_t = (1-π)/m + π·q_KT(x_t | 过去 order 个符号)。

    可预测凸组合 ⇒ e_t = m·q_t 条件期望 1，任意时有效。
    """
    seq = np.asarray(seq, dtype=np.int64)
    n = len(seq)
    counts: dict[tuple, np.ndarray] = {}
    log_e = np.zeros(n, dtype=np.float64)
    for t in range(n):
        x = int(seq[t])
        if t < order:
            qk = 1.0 / alphabet
            ctx = None
        else:
            ctx = tuple(int(v) for v in seq[t - order:t])
            cnt = counts.get(ctx)
            qk = 1.0 / alphabet if cnt is None else (cnt[x] + 0.5) / (cnt.sum() + alphabet / 2.0)
        q = (1.0 - pi) / alphabet + pi * qk
        log_e[t] = math.log(alphabet * q) + (log_e[t - 1] if t > 0 else 0.0)
        if ctx is not None:
            cnt = counts.get(ctx)
            if cnt is None:
                cnt = np.zeros(alphabet, dtype=np.float64)
                counts[ctx] = cnt
            cnt[x] += 1.0
    return log_e


def context_kt_loglik(seq: np.ndarray, order: int, alphabet: int = N_DIGITS) -> float:
    """order 阶上下文 KT 混合的联合对数似然 log P_KT(x^n)（不乘 m，即真实概率）。"""
    seq = np.asarray(seq, dtype=np.int64)
    n = len(seq)
    counts: dict[tuple, np.ndarray] = {}
    total = 0.0
    for t in range(n):
        x = int(seq[t])
        if t < order:
            total += -math.log(alphabet)
            continue
        ctx = tuple(int(v) for v in seq[t - order:t]) if order > 0 else ()
        cnt = counts.get(ctx)
        if cnt is None:
            q = 1.0 / alphabet
            cnt = np.zeros(alphabet, dtype=np.float64)
            counts[ctx] = cnt
        else:
            q = (cnt[x] + 0.5) / (cnt.sum() + alphabet / 2.0)
        total += math.log(q)
        cnt[x] += 1.0
    return total


# ------------------------------------------------------------ 统计工具


def mc_pvalue(null: np.ndarray, observed: float) -> float:
    b = len(null)
    return float((1 + int(np.sum(null >= observed))) / (b + 1))


def wilson_ci(k: int, n: int, z: float = 1.959963984540054) -> tuple[float, float]:
    if n == 0:
        return (0.0, 1.0)
    p = k / n
    denom = 1.0 + z * z / n
    center = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return (max(0.0, center - half), min(1.0, center + half))


def write_json(name: str, payload: dict) -> Path:
    path = results_dir() / name
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


def dump_env() -> dict:
    import platform
    import sys

    return {
        "python": sys.version.split()[0],
        "platform": platform.platform(),
        "numpy": np.__version__,
        "seed": SEED,
        "data_sha256": data_sha256(),
    }
