"""激进探索轮（2026-12-26）公共工具。

与 2026-12-25 轮 `common.py` 的差异（本轮增量，逐条可核对）：
1. 数据改为本轮抓取的 7821 期（2004001–2026346），与仓库 processed CSV 的 7794 期重叠逐位一致；
2. LZ76 改为 **后缀数组 + LCP RMQ** 的全史实现（O(n log n)），不再受前缀 2000 期限制，
   并内置与教科书 Kaspar–Schuster 实现在短序列上的等价性自检；
3. Berlekamp–Massey 改为 numpy 向量化（逐位置 O(n) 但常数在 C 层），可对全史 7821 期
   做 GF(2)/GF(5) 线性复杂度，不再受前缀 1200 期限制；
4. 新增 KT **阶混合** e 过程（order-0..D 的固定权重混合），对"边际均匀 + 高阶相关"有定向功效。

只读本交付目录的 data/pl5_draws.csv；所有随机过程固定种子；不写生产目录。
"""

from __future__ import annotations

import csv
import hashlib
import json
import math
from dataclasses import dataclass
from pathlib import Path

import numpy as np

SEED = 20261226
POSITIONS = ("wan", "qian", "bai", "shi", "ge")
N_DIGITS = 10
N_VALUES = 100_000

HERE = Path(__file__).resolve().parents[1]  # deliverables/radical_20261226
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
    values: np.ndarray  # (n,) int64，wan..ge 拼成 0–99999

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
    """联立 KT 边际混合 e 值累计对数（承 2026-12-25 命题 1，闭式 Γ 形式）。"""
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


def repeat_log_evalue(seq: np.ndarray, eps: float = 0.5) -> np.ndarray:
    """重复下注 e 过程：q_t(a)=(1-eps)/10+eps·1{a=x_{t-1}}。"""
    seq = np.asarray(seq, dtype=np.int64)
    n = len(seq)
    same = (seq[1:] == seq[:-1]).astype(np.float64)
    e = (1.0 - eps) + 10.0 * eps * same
    out = np.zeros(n, dtype=np.float64)
    out[1:] = np.cumsum(np.log(e))
    return out


def transition_log_evalue(seq: np.ndarray, eps: float = 0.25) -> np.ndarray:
    """历史边际下注 e 过程：q_t=(1-eps)/10+eps·KT 历史频率。"""
    seq = np.asarray(seq, dtype=np.int64)
    n = len(seq)
    onehot = np.zeros((n, N_DIGITS), dtype=np.float64)
    onehot[np.arange(n), seq] = 1.0
    cum_before = np.cumsum(onehot, axis=0) - onehot
    t_before = np.arange(n, dtype=np.float64)[:, None]
    q = (cum_before + 0.5) / (t_before + 5.0)
    p = (1.0 - eps) / N_DIGITS + eps * q[np.arange(n), seq]
    out = np.zeros(n, dtype=np.float64)
    out[1:] = np.cumsum(np.log(N_DIGITS * p[1:]))
    return out


def order_mixture_log_evalue(
    seq: np.ndarray, orders: tuple[int, ...] = (0, 1, 2, 3), alphabet: int = N_DIGITS
) -> tuple[np.ndarray, dict]:
    """KT 阶混合 e 过程：q_t = Σ_k w_k · q_k(x_t | 过去 k 个符号)，w_k 固定。

    每个 q_k 都是 F_{t-1}-可测的 KT 预测分布；固定权重混合仍是 F_{t-1}-可测分布，
    故 e_t = m·q_t(X_t) 条件期望为 1，累计乘积是非负鞅（任意时有效）。
    对「边际均匀但 k 阶相关」的替代有定向功效；k=0 项是边际 KT。
    """
    seq = np.asarray(seq, dtype=np.int64)
    n = len(seq)
    w = np.full(len(orders), 1.0 / len(orders))
    # 每个阶的上下文字典：ctx -> 长度 alphabet 的计数
    counts: list[dict[tuple, np.ndarray]] = [dict() for _ in orders]
    log_e = np.zeros(n, dtype=np.float64)
    for t in range(n):
        x = int(seq[t])
        probs = np.zeros(len(orders), dtype=np.float64)
        for oi, k in enumerate(orders):
            ctx = tuple(int(v) for v in seq[max(0, t - k):t]) if k > 0 else ()
            if k > 0 and len(ctx) < k:
                probs[oi] = 1.0 / alphabet  # 历史不足 k 阶时退回均匀，保持可测性
                continue
            cnt = counts[oi].get(ctx)
            if cnt is None:
                probs[oi] = 1.0 / alphabet
            else:
                probs[oi] = (cnt[x] + 0.5) / (cnt.sum() + alphabet / 2.0)
        q = float(np.dot(w, probs))
        log_e[t] = math.log(alphabet * q) + (log_e[t - 1] if t > 0 else 0.0)
        for oi, k in enumerate(orders):
            ctx = tuple(int(v) for v in seq[max(0, t - k):t]) if k > 0 else ()
            if k > 0 and len(ctx) < k:
                continue
            cnt = counts[oi].get(ctx)
            if cnt is None:
                cnt = np.zeros(alphabet, dtype=np.float64)
                counts[oi][ctx] = cnt
            cnt[x] += 1.0
    return log_e, {"orders": list(orders), "weights": w.tolist()}


# ---------------------------------------------------- 算法随机性（非概率）度量


def _suffix_array(seq: np.ndarray) -> np.ndarray:
    """倍增法后缀数组（整数序列，O(n log n)）。"""
    n = len(seq)
    sa = list(range(n))
    rank = list(np.asarray(seq, dtype=np.int64).tolist())
    k = 1
    while k < n:
        key = lambda i: (rank[i], rank[i + k] if i + k < n else -1)
        sa.sort(key=key)
        new_rank = [0] * n
        for idx in range(1, n):
            new_rank[sa[idx]] = new_rank[sa[idx - 1]] + (1 if key(sa[idx]) != key(sa[idx - 1]) else 0)
        rank = new_rank
        if rank[sa[-1]] == n - 1:
            break
        k *= 2
    return np.asarray(sa, dtype=np.int64)


def _lcp_array(seq: np.ndarray, sa: np.ndarray) -> np.ndarray:
    """Kasai LCP：lcp[i] = LCP(sa[i], sa[i+1])，长度 n-1。"""
    n = len(seq)
    rank = np.empty(n, dtype=np.int64)
    rank[sa] = np.arange(n)
    lcp = np.zeros(max(n - 1, 0), dtype=np.int64)
    h = 0
    for i in range(n):
        r = int(rank[i])
        if r == n - 1:
            h = 0
            continue
        j = int(sa[r + 1])
        while i + h < n and j + h < n and seq[i + h] == seq[j + h]:
            h += 1
        lcp[r] = h
        if h:
            h -= 1
    return lcp


class _RMQ:
    """LCP 区间最小值查询（稀疏表）。"""

    def __init__(self, arr: np.ndarray):
        self.arr = arr
        n = len(arr)
        self.log = np.zeros(max(n + 1, 1), dtype=np.int64)
        for i in range(2, n + 1):
            self.log[i] = self.log[i // 2] + 1
        k = max(1, int(math.floor(math.log2(max(n, 1)))) + 1)
        self.table = np.zeros((k, max(n, 1)), dtype=np.int64)
        if n:
            self.table[0, :n] = arr
        for j in range(1, k):
            span = 1 << (j - 1)
            if span >= n:
                break
            self.table[j, : n - span] = np.minimum(
                self.table[j - 1, : n - span], self.table[j - 1, span : n]
            )

    def query(self, a: int, b: int) -> int:
        """min(arr[a:b])，空区间返回 0。"""
        if a >= b:
            return 0
        j = int(self.log[b - a])
        return int(min(self.table[j, a], self.table[j, b - (1 << j)]))


def lz76_complexity_sa(seq: np.ndarray) -> int:
    """LZ76 复杂度全史实现：后缀数组 + 活跃集最近邻 LCP（O(n log n)）。

    贪心分析：在位置 l 取「与 S[0:l] 中某后缀的最长公共前缀」长度 L，
    该短语计入一次复杂度并前进 L+1（L=0 时前进 1）。
    """
    seq = np.asarray(seq)
    n = len(seq)
    if n == 0:
        return 0
    if n == 1:
        return 1
    sa = _suffix_array(seq)
    lcp = _lcp_array(seq, sa)
    rmq = _RMQ(lcp)
    rank = np.empty(n, dtype=np.int64)
    rank[sa] = np.arange(n)
    import bisect

    active: list[int] = []  # 已解析前缀后缀的 SA 秩（有序）
    count = 0
    l = 0
    insert_ptr = 0
    while l < n:
        while insert_ptr < l:
            bisect.insort(active, int(rank[insert_ptr]))
            insert_ptr += 1
        r = int(rank[l])
        pos = bisect.bisect_left(active, r)
        best = 0
        if pos > 0:
            best = max(best, rmq.query(active[pos - 1], r))
        if pos < len(active):
            best = max(best, rmq.query(r, active[pos]))
        count += 1
        l += best + 1
    return count


def lz76_complexity_reference(seq: np.ndarray) -> int:
    """教科书 Kaspar–Schuster 实现（O(n²)，仅用于短序列自检）。"""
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


def bm_linear_complexity(seq: np.ndarray, p: int) -> int:
    """Berlekamp–Massey：GF(p) 上最短线性递推阶数（numpy 向量化，全史可用）。"""
    s = np.asarray(seq, dtype=np.int64) % p
    n = len(s)
    c = np.zeros(n + 1, dtype=np.int64)
    b = np.zeros(n + 1, dtype=np.int64)
    c[0] = 1
    b[0] = 1
    L = 0
    m = 1
    for i in range(n):
        d = int(np.dot(c[: L + 1], s[i - L : i + 1][::-1])) % p
        if d == 0:
            m += 1
            continue
        coef = d * pow(int(b[0]), -1, p) % p
        t = c.copy()
        c[m:] = (c[m:] - coef * b[: n + 1 - m]) % p
        if 2 * L <= i:
            L = i + 1 - L
            b = t
            m = 1
        else:
            m += 1
    return int(L)


def digit_to_bits(d: np.ndarray) -> np.ndarray:
    out = np.zeros((len(d), 4), dtype=np.uint8)
    for b in range(4):
        out[:, 3 - b] = (d >> b) & 1
    return out


# ------------------------------------------------------------ 蒙特卡洛零分布


def mc_max(values_fn, n: int, reps: int, seed: int = SEED, **kwargs) -> np.ndarray:
    """通用 MC：零假设 iid 均匀，返回每次仿真的最大值统计量。"""
    rng = np.random.default_rng(seed)
    out = np.empty(reps, dtype=np.float64)
    for r in range(reps):
        seq = rng.integers(0, N_DIGITS, size=n)
        out[r] = float(np.max(values_fn(seq, **kwargs)))
    return out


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
