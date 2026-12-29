"""激进探索轮（2026-12-29 夜间）公共工具。

只读 ``data/pl5_draws.csv``；固定种子；结果写 ``results/``。
本模块提供三个方向共用的两件核心工具：
  1. parity-lex（kneading）序的差分变换实现 —— 方向 1；
  2. 序反演计数（确定性系数 A）—— 方向 1。
以及通用 IO / 环境留痕 / 合成对照。
"""

from __future__ import annotations

import csv
import hashlib
import json
import math
from dataclasses import dataclass
from pathlib import Path

import numpy as np

SEED = 20261229
POSITIONS = ("wan", "qian", "bai", "shi", "ge")
N_DIGITS = 10

HERE = Path(__file__).resolve().parents[1]
DATA_CSV = HERE / "data" / "pl5_draws.csv"
RESULTS = HERE / "results"

LOG20 = math.log(20.0)


def results_dir() -> Path:
    RESULTS.mkdir(parents=True, exist_ok=True)
    return RESULTS


@dataclass(frozen=True)
class DrawData:
    period: list[str]
    date: list[str]
    digits: np.ndarray  # (n,5) int64

    def __len__(self) -> int:
        return len(self.period)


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
    return DrawData(periods, dates, np.asarray(rows, dtype=np.int64))


def data_sha256() -> str:
    return hashlib.sha256(DATA_CSV.read_bytes()).hexdigest()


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
        "n_periods": len(load_draws()),
    }


# ---------------------------------------------------------------------------
# parity-lex（kneading）序
# ---------------------------------------------------------------------------
# 事实（实现依据）：设 w ∈ {L,R}^k，记 s_0 = 0、s_{j+1} = s_j XOR w_j（w: L=0, R=1），
# 定义差分变换 u_j = w_j XOR s_j。则 u 是 w 的双射（w_j = u_j XOR u_{j-1}, u_{-1}=0），
# 且 parity-lex 序与 u 的字典序完全一致。
# 证明：parity-lex 在首个不同位 j 处比较，若前缀 R 的个数（= s_j）为偶则 L<R，为奇则 R<L；
# 差分变换把「奇偶翻转」吸收进 u_j，于是逐位比较退化为普通字典序。∎


def parity_lex_codes(symbols: np.ndarray) -> np.ndarray:
    """把 {0,1}^(n,k) 的符号矩阵按 parity-lex 序编码为整数（字典序 = 数值序）。

    输入 shape (n, k)，返回 shape (n,) 的 int64（k ≤ 20 时用 2^k 编码，否则返回
    按位 u 拼接的 uint64 键，仅用于比较）。
    """
    s = np.asarray(symbols, dtype=np.int64)
    if s.ndim != 2:
        raise ValueError("symbols must be (n,k)")
    n, k = s.shape
    if k > 62:
        raise ValueError("k too large for exact integer code")
    u = s.copy()
    # s_j = XOR of s[:, :j]
    if k > 1:
        prefix = np.cumsum(s[:, :-1], axis=1) & 1
        u[:, 1:] = s[:, 1:] ^ prefix
    weights = (1 << np.arange(k - 1, -1, -1)).astype(np.int64)
    return u @ weights


def symbol_matrix(seq: np.ndarray, threshold: int, k: int) -> np.ndarray:
    """symbols[t, j] = 1[seq[t+j] >= threshold]，L=0, R=1。"""
    seq = np.asarray(seq, dtype=np.int64)
    n = len(seq) - k + 1
    if n <= 0:
        raise ValueError("sequence shorter than window")
    win = np.lib.stride_tricks.sliding_window_view(seq, k)
    return (win[:n] >= threshold).astype(np.int64)


def count_order_inversions(values: np.ndarray, codes: np.ndarray) -> dict:
    """统计 (t,s) 对：values[t] < values[s] 而 codes[t] > codes[s]（严格序反演）。

    注意：`codes` 相等的对无法判定序（kneading 前 k 位相同 ⇒ 同一 k-柱），既不记为
    一致也不记为反演，必须从分母剔除；否则 A=1−2·rate 会在符号高度偏斜时被系统性压低
    （实测 j=1,k=6 的 iid 基线因此从 0 掉到 0.29，属实现错误，已在本轮修正）。
    """
    v = np.asarray(values)
    c = np.asarray(codes)
    order = np.argsort(v, kind="stable")
    v_sorted = v[order]
    c_sorted = c[order]
    discordant = 0
    comparable = 0
    # 按 values 分组（严格小于才算可比较）
    bounds = np.flatnonzero(np.diff(v_sorted)) + 1
    groups = np.split(np.arange(len(v_sorted)), bounds)
    prev_codes = np.empty(0, dtype=np.int64)
    for g in groups:
        cur = c_sorted[g]
        if prev_codes.size:
            left = np.searchsorted(prev_codes, cur, side="left")  # prev < cur
            right = np.searchsorted(prev_codes, cur, side="right")  # prev <= cur
            ties = int((right - left).sum())
            discordant += int(prev_codes.size * cur.size - right.sum())
            comparable += int(prev_codes.size * cur.size - ties)
            prev_codes = np.sort(np.concatenate([prev_codes, cur]))
        else:
            prev_codes = np.sort(cur)
    rate = discordant / comparable if comparable else 0.0
    return {
        "inversions": discordant,
        "comparable": comparable,
        "inv_rate": rate,
        "determinism_A": 1.0 - 2.0 * rate,
    }


def count_order_inversions_same_side(
    values: np.ndarray, codes: np.ndarray, sides: np.ndarray
) -> dict:
    """只统计「同一侧」的对（sides[t] == sides[s]）；用于去掉首位符号的自耦合。

    首符号由 x_t 自身决定（1[x_t ≥ j]），在无条件下会给 A 带来正基线；限制在同一侧后
    parity-lex 比较从第 2 位起，且奇偶前缀相同，基线回到 0。
    """
    inv = comp = 0
    for side in (0, 1):
        m = sides == side
        if m.sum() < 2:
            continue
        st = count_order_inversions(np.asarray(values)[m], np.asarray(codes)[m])
        inv += st["inversions"]
        comp += st["comparable"]
    rate = inv / comp if comp else 0.0
    return {
        "inversions": inv,
        "comparable": comp,
        "inv_rate": rate,
        "determinism_A": 1.0 - 2.0 * rate,
    }


def count_order_inversions_drop_atom(
    values: np.ndarray, codes: np.ndarray, values_keep: np.ndarray
) -> dict:
    """只统计 values 落在 values_keep 集合内的对（用于剔除「转向点所在原子」）。"""
    m = np.isin(np.asarray(values), np.asarray(values_keep))
    if m.sum() < 2:
        return {"inversions": 0, "comparable": 0, "inv_rate": 0.0, "determinism_A": 0.0}
    return count_order_inversions(np.asarray(values)[m], np.asarray(codes)[m])


KNEADING_VARIANTS = ("full", "same_side", "drop_atom")


def kneading_stat(seq: np.ndarray, thresholds, ks) -> dict:
    """(threshold, k) 上的三种口径的序反演统计，并各取 min_j。"""
    seq = np.asarray(seq, dtype=np.int64)
    cells = {}
    best = {v: None for v in KNEADING_VARIANTS}
    all_digits = np.arange(N_DIGITS)
    for j in thresholds:
        for k in ks:
            if k >= len(seq):
                continue
            codes = parity_lex_codes(symbol_matrix(seq, j, k))
            vals = seq[: len(codes)]
            variants = {
                "full": count_order_inversions(vals, codes),
                "same_side": count_order_inversions_same_side(
                    vals, codes, (vals >= j).astype(np.int8)),
                "drop_atom": count_order_inversions_drop_atom(
                    vals, codes, np.setdiff1d(all_digits, [j - 1, j])),
            }
            for v, st in variants.items():
                cells[f"{v}_j{j}_k{k}"] = st
                cur = best[v]
                if cur is None or st["inversions"] < cur["inversions"]:
                    best[v] = {
                        "inversions": st["inversions"],
                        "threshold": j,
                        "k": k,
                        "determinism_A": st["determinism_A"],
                        "inv_rate": st["inv_rate"],
                        "comparable": st["comparable"],
                    }
    return {"best": best, "cells": cells}


# ---------------------------------------------------------------------------
# 合成对照：单峰映射轨道 + 单调 10 原子分割
# ---------------------------------------------------------------------------


def logistic_orbit(n: int, r: float, x0: float) -> np.ndarray:
    x = np.empty(n, dtype=np.float64)
    y = float(x0)
    for t in range(n):
        x[t] = y
        y = r * y * (1.0 - y)
    return x


def tent_orbit(n: int, slope: float, x0: float) -> np.ndarray:
    x = np.empty(n, dtype=np.float64)
    y = float(x0)
    for t in range(n):
        x[t] = y
        y = slope * y if y < 0.5 else slope * (1.0 - y)
        y = min(max(y, 0.0), 1.0)
    return x


def cubic_orbit(n: int, x0: float) -> np.ndarray:
    """非单峰但单峰的变形：g(y)=4y³−6y²+3y（[0,1] 上单峰），用于排除「只有二次」的怀疑。"""
    x = np.empty(n, dtype=np.float64)
    y = float(x0)
    for t in range(n):
        x[t] = y
        y = 4.0 * y**3 - 6.0 * y**2 + 3.0 * y
        y = min(max(y, 0.0), 1.0)
    return x


def monotone_partition(orbit: np.ndarray, atoms: int = 10) -> np.ndarray:
    """单调 10 原子分割：digit = floor(atoms·y)（clamp）。"""
    d = np.floor(np.asarray(orbit) * atoms).astype(np.int64)
    return np.clip(d, 0, atoms - 1)


def iid_digits(n: int, rng: np.random.Generator) -> np.ndarray:
    return rng.integers(0, 10, size=n).astype(np.int64)


def contaminate(orbit_digits: np.ndarray, eps: float, rng: np.random.Generator) -> np.ndarray:
    """以比例 eps 用 iid 均匀替换轨道点（同时破坏序结构与未来结构）。"""
    out = orbit_digits.copy()
    mask = rng.random(len(out)) < eps
    out[mask] = rng.integers(0, 10, size=int(mask.sum()))
    return out


def mc_pvalue(null: np.ndarray, observed: float) -> float:
    b = len(null)
    return float((1 + int(np.sum(np.asarray(null) >= observed))) / (b + 1))


# ---------------------------------------------------------------------------
# 合成替代（与 2026-12-29 轮 common.py 同定义，便于跨轮对照）
# ---------------------------------------------------------------------------


def synthetic_lag(n: int, lag: int, delta: float, rng: np.random.Generator) -> np.ndarray:
    """X_t = (X_{t−lag} + B_t) mod 10，B_t 以 δ 概率为 0（否则均匀）。边际严格均匀。"""
    x = np.empty(n, dtype=np.int64)
    x[:lag] = rng.integers(0, 10, size=lag)
    for t in range(lag, n):
        b = 1 if rng.random() < delta else int(rng.integers(0, 10))
        x[t] = (int(x[t - lag]) + b) % 10
    return x


def sparse_order_mixture_log_evalue(
    seq: np.ndarray,
    orders: tuple[int, ...] = (0, 1, 2, 3),
    pi: float = 0.5,
    alphabet: int = N_DIGITS,
) -> np.ndarray:
    """ASM（2026-12-29 轮原型）：q_t = (1−π)/m + π·Σ_k w_k q_k(·|过去 k 个符号)，等权。"""
    seq = np.asarray(seq, dtype=np.int64)
    w = np.full(len(orders), 1.0 / len(orders))
    counts: list[dict[tuple, np.ndarray]] = [dict() for _ in orders]
    log_e = np.zeros(len(seq), dtype=np.float64)
    for t in range(len(seq)):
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
            probs[oi] = (
                1.0 / alphabet if cnt is None else (cnt[x] + 0.5) / (cnt.sum() + alphabet / 2.0)
            )
        qk = float(np.dot(w, probs))
        q = (1.0 - pi) / alphabet + pi * qk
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
