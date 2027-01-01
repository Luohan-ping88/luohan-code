"""激进探索轮（2027-01-01 夜间）公共工具（在 12-31 版基础上增量）。

只读 ``data/pl5_draws.csv``（7826 期：2004001–2026351）；固定种子；结果写 ``results/``。

相对 2026-12-31 轮 ``eve_common.py`` 的增量：
  5. ``POS_PERMS`` / ``joint_values_order``：**任意位置序**（5!=120）的字典序读出，
     把 12-31 轮只覆盖「前缀式」联合量的缺陷补成完备搜索（B33）；
  6. ``inv_stats_fast``：向量化序反演统计（O(n·K) 或 O(n log n)），比逐组 searchsorted
     快 2–3 个数量级，使 120 序 × 上千配置的全搜索可行；与 ``inversions_within_blocks``
     在随机/真实数据上逐位一致（``verify_propositions.check_inv_fast``）；
  7. ``effective_comparable``：把「可比对数 m」折算成**有效可比对** m_eff
     （由 A 的零分布方差反解），供 B34 的可比对下限理论使用。
"""

from __future__ import annotations

import csv
import hashlib
import itertools
import json
import math
from dataclasses import dataclass
from pathlib import Path

import numpy as np

SEED = 20270101
POSITIONS = ("wan", "qian", "bai", "shi", "ge")
N_DIGITS = 10
LOG20 = math.log(20.0)

HERE = Path(__file__).resolve().parents[1]
DATA_CSV = HERE / "data" / "pl5_draws.csv"
RESULTS = HERE / "results"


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


def results_dir() -> Path:
    RESULTS.mkdir(parents=True, exist_ok=True)
    return RESULTS


def write_json(name: str, payload: dict) -> Path:
    path = results_dir() / name
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str) + "\n", encoding="utf-8")
    return path


def dump_env() -> dict:
    import platform
    import sys

    data = load_draws()
    return {
        "python": sys.version.split()[0],
        "platform": platform.platform(),
        "numpy": np.__version__,
        "seed": SEED,
        "data_sha256": data_sha256(),
        "n_periods": len(data),
        "period_range": [data.period[0], data.period[-1]],
    }


# ---------------------------------------------------------------------------
# M 支带符号（twisted）字典序
# ---------------------------------------------------------------------------
# 事实（实现依据，命题 25.2）：设块符号 s_1..s_k ∈ {0..M−1}，分支方向 σ ∈ {+1,−1}^M，
# 前缀积 P_i = ∏_{j<i} σ_{s_j}（P_1 = +1）。定义变换
#     u_i = s_i       若 P_i = +1
#     u_i = M−1−s_i   若 P_i = −1
# 则：(a) s ↦ u 是双射（P_i 只依赖前缀，可逐位还原）；
#     (b) 按 (u_1..u_k) 的普通字典序比较 ⇔ 按 (s_1..s_k) 的 twisted 字典序比较。
# 证明：两串首个不同位 k 处，前缀相同 ⇒ P_k 相同；若 P_k=+1 则 u 的比较与 s 一致，
# 若 P_k=−1 则 u 的比较把 s 的大小关系整体翻转，正好等于 twisted 规则。∎


def twisted_codes(symbols: np.ndarray, signs: np.ndarray) -> np.ndarray:
    """把 (n,k) 块符号矩阵按 twisted 字典序编码为整数（数值序 = 扭序）。"""
    s = np.asarray(symbols, dtype=np.int64)
    if s.ndim != 2:
        raise ValueError("symbols must be (n,k)")
    n, k = s.shape
    M = len(signs)
    if k > 12:
        raise ValueError("k too large for base-M integer code")
    # 每位是否为「反向分支」：odd_i = 1 表示 σ = −1
    odd = (np.asarray(signs, dtype=np.int64)[s] < 0).astype(np.int64)
    # P_i = 前缀（不含第 i 位）的奇偶
    cum = np.cumsum(odd, axis=1)
    parity_before = np.zeros_like(cum)
    if k > 1:
        parity_before[:, 1:] = cum[:, :-1] & 1
    u = np.where(parity_before == 1, M - 1 - s, s)
    weights = np.power(np.int64(M), np.arange(k - 1, -1, -1, dtype=np.int64))
    return u @ weights


def block_symbols(seq: np.ndarray, blocks: np.ndarray, k: int) -> np.ndarray:
    """窗口块符号矩阵：block_symbols[t, j] = blocks[seq[t+j]]，shape (n−k+1, k)。"""
    seq = np.asarray(seq, dtype=np.int64)
    win = np.lib.stride_tricks.sliding_window_view(seq, k)
    b = np.asarray(blocks, dtype=np.int64)
    return b[win]


def block_configs(M: int, digits: int = N_DIGITS):
    """枚举 10 原子到 M 个连续非空块的**对齐**配置（块边界落在原子边界上）。

    产出 (cut_points, blocks, signs)：
      cut_points —— M−1 个切点（切在第 c 个原子之后，c=1..digits−1）；
      blocks     —— 长度 digits 的块编号数组（0..M−1，按 x 递增）；
      signs      —— 长度 M 的方向数组（+1 增 / −1 减）。
    """
    for cuts in itertools.combinations(range(1, digits), M - 1):
        blocks = np.zeros(digits, dtype=np.int64)
        for c in cuts:
            blocks[c:] += 1
        for signs in itertools.product((1, -1), repeat=M):
            yield cuts, blocks, np.asarray(signs, dtype=np.int64)


def count_order_inversions(values: np.ndarray, codes: np.ndarray, mask: np.ndarray | None = None) -> dict:
    """统计 (t,s) 对：values[t] < values[s] 而 codes[t] > codes[s]（严格序反演）。

    codes 相等的对无法判定序（同 k-柱），既不记为一致也不记为反演，从分母剔除。
    """
    v = np.asarray(values)
    c = np.asarray(codes)
    if mask is not None:
        v = v[np.asarray(mask)]
        c = c[np.asarray(mask)]
    order = np.argsort(v, kind="stable")
    v_sorted = v[order]
    c_sorted = c[order]
    discordant = 0
    comparable = 0
    bounds = np.flatnonzero(np.diff(v_sorted)) + 1
    groups = np.split(np.arange(len(v_sorted)), bounds)
    prev_codes = np.empty(0, dtype=np.int64)
    for g in groups:
        cur = c_sorted[g]
        if prev_codes.size:
            left = np.searchsorted(prev_codes, cur, side="left")
            right = np.searchsorted(prev_codes, cur, side="right")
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


def inversions_within_blocks(seq: np.ndarray, blocks: np.ndarray, signs: np.ndarray, k: int) -> dict:
    """M 支判据的观测形式：只在**同一块**内比较序（同块 ⇒ 同一分支）。

    值用原子编号（数字）本身：块内数字不同 ⇒ 状态序已知（分割单调）。
    返回该配置下的序反演（各块累加）与可比较对数。
    """
    seq = np.asarray(seq, dtype=np.int64)
    codes = twisted_codes(block_symbols(seq, blocks, k), signs)
    vals = seq[: len(codes)]
    b = blocks[vals]
    inv = comp = 0
    per_block = {}
    for blk in np.unique(b):
        m = b == blk
        if m.sum() < 2:
            continue
        st = count_order_inversions(vals[m], codes[m])
        inv += st["inversions"]
        comp += st["comparable"]
        per_block[int(blk)] = {"inversions": st["inversions"], "comparable": st["comparable"]}
    rate = inv / comp if comp else 0.0
    return {
        "inversions": inv,
        "comparable": comp,
        "inv_rate": rate,
        "determinism_A": 1.0 - 2.0 * rate,
        "per_block": per_block,
    }


# ---------------------------------------------------------------------------
# 合成对照
# ---------------------------------------------------------------------------


def iid_digits(n: int, rng: np.random.Generator) -> np.ndarray:
    return rng.integers(0, N_DIGITS, size=n).astype(np.int64)


def logistic_orbit(n: int, r: float, x0: float) -> np.ndarray:
    x = np.empty(n, dtype=np.float64)
    y = float(x0)
    for t in range(n):
        x[t] = y
        y = r * y * (1.0 - y)
    return x


def tent_orbit(n: int, x0: float, peak: float = 0.5) -> np.ndarray:
    """**修正版**对称帐篷映射（2027-01-01 修复继承缺陷）。

    旧实现 ``tent_orbit(n, slope, x0, peak)`` 的两支为 ``slope·y`` 与 ``slope·(y−1)/(peak−1)``：
    后者把 ``y=peak`` 映到 ``slope``（>1）⇒ clip 到 1 ⇒ 下一步 0 ⇒ **轨道塌陷到不动点 0**。
    更根本的问题是：**帐篷映射的斜率由峰值唯一决定**（左支 1/peak，右支 1/(1−peak)），
    ``peak=0.5, slope=1.999`` 不是帐篷映射。故 12-31 轮 E5 故障曲线 / E7 的 tent 基线
    实为 4 个取值的退化轨道（见 ``results/tent_bug_audit.json``）。
    本实现：``y<peak ⇒ y/peak``；``y≥peak ⇒ (1−y)/(1−peak)``。
    """
    x = np.empty(n, dtype=np.float64)
    y = float(x0)
    for t in range(n):
        x[t] = y
        y = y / peak if y < peak else (1.0 - y) / (1.0 - peak)
        y = min(max(y, 0.0), 1.0)
    return x


def tent_orbit_legacy(n: int, slope: float, x0: float, peak: float = 0.5) -> np.ndarray:
    """12-31 轮旧实现（保留以便复核历史结果，**不要**用于新实验）。"""
    x = np.empty(n, dtype=np.float64)
    y = float(x0)
    for t in range(n):
        x[t] = y
        y = slope * y if y < peak else slope * (y - 1.0) / (peak - 1.0)
        y = min(max(y, 0.0), 1.0)
    return x


def monotone_partition(orbit: np.ndarray, atoms: int = N_DIGITS) -> np.ndarray:
    d = np.floor(np.asarray(orbit) * atoms).astype(np.int64)
    return np.clip(d, 0, atoms - 1)


def piecewise_linear_orbit(n: int, knots: list[float], signs: list[int], x0: float) -> np.ndarray:
    """连续分段线性映射的轨道：knots 给出 M+1 个端点，signs 给出每段方向。

    第 i 段把 [knots[i], knots[i+1]] 线性映到 [0,1]（σ=+1）或 [1,0]（σ=−1）。
    端点值由相邻段共享 ⇒ 连续性成立；每段严格单调 ⇒ 满足 M 支假设。
    """
    M = len(signs)
    assert len(knots) == M + 1
    x = np.empty(n, dtype=np.float64)
    y = float(x0)
    for t in range(n):
        x[t] = y
        idx = 0
        for i in range(M):
            if knots[i] <= y <= knots[i + 1]:
                idx = i
                break
        a, b = knots[idx], knots[idx + 1]
        frac = (y - a) / (b - a) if b > a else 0.0
        frac = min(max(frac, 0.0), 1.0)
        y = frac if signs[idx] > 0 else 1.0 - frac
        y = min(max(y, 0.0), 1.0)
    return x


def mc_pvalue(null: np.ndarray, observed: float) -> float:
    b = len(null)
    return float((1 + int(np.sum(np.asarray(null) >= observed))) / (b + 1))


def q025_q975(arr) -> tuple[float, float]:
    a = np.asarray(arr, dtype=np.float64)
    return float(np.quantile(a, 0.025)), float(np.quantile(a, 0.975))


# ---------------------------------------------------------------------------
# 2026-12-31 增量：联合可观测量（多位置）与大规模配置枚举
# ---------------------------------------------------------------------------


def joint_values(digits: np.ndarray, cols: tuple[int, ...]) -> np.ndarray:
    """把选定位置的数字拼成 base-10 字典序整数（单调可观测量 φ）。

    ``cols`` 为位置下标元组，按高位到低位排列。返回值域 ``0..10**len(cols)−1``。
    """
    d = np.asarray(digits, dtype=np.int64)
    out = np.zeros(len(d), dtype=np.int64)
    for c in cols:
        out = out * N_DIGITS + d[:, c]
    return out


def sample_block_configs(M: int, alphabet: int, rng: np.random.Generator, n_samples: int):
    """大字母表下的配置抽样（含切点单调递增排序后去重前的随机枚举）。

    仅在精确枚举不可行（``C(alphabet−1, M−1)·2**M`` 过大）时使用；
    抽样会削弱「可靠性」一侧（可能漏掉真配置），报告中必须标注 ``sampled``。
    """
    cuts_pool = np.arange(1, alphabet)
    seen = set()
    tries = 0
    while len(seen) < n_samples and tries < n_samples * 40:
        tries += 1
        cuts = tuple(sorted(rng.choice(cuts_pool, size=M - 1, replace=False).tolist()))
        if cuts in seen:
            continue
        seen.add(cuts)
        blocks = np.zeros(alphabet, dtype=np.int64)
        for c in cuts:
            blocks[c:] += 1
        for signs in itertools.product((1, -1), repeat=M):
            yield cuts, blocks, np.asarray(signs, dtype=np.int64)


def config_count(M: int, alphabet: int) -> int:
    return math.comb(alphabet - 1, M - 1) * (2**M)


def monotone_piece_map(n: int, pieces: list[tuple[float, float, int]], x0: float) -> np.ndarray:
    """任意分段（可**不连续**、可不覆盖全域）严格单调映射的轨道。

    ``pieces`` 为 ``(lo, hi, direction)`` 列表；落在任何段外的点按恒等映射处理
    （用于构造「块内单调、块间不连续」的确定性系统）。
    """
    x = np.empty(n, dtype=np.float64)
    y = float(x0)
    for t in range(n):
        x[t] = y
        nxt = y
        for lo, hi, sgn in pieces:
            if lo <= y < hi:
                frac = (y - lo) / (hi - lo)
                nxt = frac if sgn > 0 else 1.0 - frac
                nxt = min(max(nxt, 0.0), 1.0 - 1e-12)
                break
        y = nxt
    return x


def block_configs_grid(M: int, alphabet: int, step: int = 1):
    """切点限制在 ``step`` 的整数倍上的对齐配置（大规模字母表的**精确但受限**枚举）。

    step=1 与 ``block_configs`` 完全一致。使用 step>1 时报告必须标注
    ``grid_step``：否证结论只覆盖「块边界落在该格点上」的确定性类。
    """
    cuts_pool = list(range(step, alphabet, step))
    for cuts in itertools.combinations(cuts_pool, M - 1):
        blocks = np.zeros(alphabet, dtype=np.int64)
        for c in cuts:
            blocks[c:] += 1
        for signs in itertools.product((1, -1), repeat=M):
            yield cuts, blocks, np.asarray(signs, dtype=np.int64)


# ---------------------------------------------------------------------------
# 2027-01-01 增量
# ---------------------------------------------------------------------------

#: 5 个位置的**全部** 120 种排列（按「高→低」显著性顺序读出）
POS_PERMS: tuple[tuple[int, ...], ...] = tuple(itertools.permutations(range(5)))


def joint_values_order(digits: np.ndarray, order: tuple[int, ...]) -> np.ndarray:
    """按任意位置序 ``order`` 把多位置数字拼成 base-10 字典序整数。

    ``order[0]`` 放在最高位。``order == (0,1,2,3,4)`` 时与 ``joint_values`` 相同。
    """
    d = np.asarray(digits, dtype=np.int64)
    out = np.zeros(len(d), dtype=np.int64)
    for c in order:
        out = out * N_DIGITS + d[:, c]
    return out


def inv_stats_fast(values: np.ndarray, codes: np.ndarray, groups: np.ndarray) -> dict:
    """向量化「同组内」序反演统计，等价于 ``inversions_within_blocks`` 的合计口径。

    计数定义与 ``count_order_inversions`` 完全一致：
      * 反演：``values[i] < values[j]`` 且 ``codes[i] > codes[j]``；
      * 可比对：``values[i] < values[j]`` 且 ``codes[i] != codes[j]``；
      * 只有 ``groups[i] == groups[j]`` 的对才计入（同块 ⇒ 同一分支）。
    实现：按 (group, value) 排序后，用「码的一阶前缀计数」一次算出全部对，
    同值对（不能判序）在 run 内逐位解析扣除。O(n·K + n log n)。
    """
    v = np.asarray(values, dtype=np.int64)
    c = np.asarray(codes, dtype=np.int64)
    g = np.asarray(groups, dtype=np.int64)
    n = len(v)
    if n < 2:
        return {"inversions": 0, "comparable": 0, "inv_rate": 0.0, "determinism_A": 0.0}
    order = np.lexsort((v, g))          # 先按组、组内按值（稳定 ⇒ 同值保持原始时间序）
    g_s, v_s, c_s = g[order], v[order], c[order]
    K = int(c_s.max()) + 1
    oh = np.zeros((n, K), dtype=np.int64)
    oh[np.arange(n), c_s] = 1
    excl = np.cumsum(oh, axis=0) - oh          # excl[j, k] = #{i<j : c_i = k}
    idx = np.arange(n)

    # 组起点：同一 group 的行连续，只比较同组对 ⇒ 前缀计数必须「组内相对」
    new_g = np.ones(n, dtype=bool)
    new_g[1:] = g_s[1:] != g_s[:-1]
    gstart = np.maximum.accumulate(np.where(new_g, idx, 0))
    base_g = np.zeros((n, K), dtype=np.int64)
    hg = gstart > 0
    base_g[hg] = excl[gstart[hg]]              # #{i < gstart : c_i = k}
    excl_g = excl - base_g                     # 组内、不含自身的码计数
    le_g = np.cumsum(excl_g, axis=1)[idx, c_s]  # 组内 #{i<j : c_i <= c_j}
    eq_g = excl_g[idx, c_s]                    # 组内 #{i<j : c_i = c_j}
    rel = idx - gstart                         # 组内位置

    # run = 组内连续同值段（同值对不能判序，需从反演/可比对中扣除）
    new_key = np.ones(n, dtype=bool)
    new_key[1:] = (v_s[1:] != v_s[:-1]) | (g_s[1:] != g_s[:-1])
    starts = np.maximum.accumulate(np.where(new_key, idx, 0))
    base = np.zeros((n, K), dtype=np.int64)
    hp = starts > 0
    base[hp] = excl[starts[hp]]                # run 起点之前的码计数
    excl_run = excl - base                     # run 内、且不含自身的码计数
    le_run = np.cumsum(excl_run, axis=1)[idx, c_s]
    eq_run = excl_run[idx, c_s]

    tie_less = rel - (starts - gstart)         # 组内同值且在前的个数
    inv = int(((rel - le_g) - (tie_less - le_run)).sum())
    # 可比对：v_i < v_j 且 c_i != c_j  ⇔  (组内值不同在前) − (码相同且值不同)
    comp = int(((rel - tie_less) - (eq_g - eq_run)).sum())
    rate = inv / comp if comp else 0.0
    return {"inversions": inv, "comparable": comp, "inv_rate": rate,
            "determinism_A": 1.0 - 2.0 * rate}


def config_grid(order: tuple[int, ...], digits: np.ndarray, M: int, k: int,
                step: int, signs_all: bool = True, floor_ratio: float = 0.05) -> dict:
    """在给定位置序下扫描块配置（切点落在 ``step`` 的整数倍上）并取最小反演率。

    **可比对下限**（承接 12-31 轮 C.2 缺陷）：只在 ``comparable ≥ floor_ratio · max(comparable)``
    的配置里选最优，避免被「可比对极少 ⇒ INV 自然为 0」的退化配置骗到（B34）。
    返回最优配置的 (cuts, signs, inversions, comparable, inv_rate, A, n_configs, n_kept)。
    """
    vals = joint_values_order(digits, order)
    alphabet = N_DIGITS ** len(order)
    rows = []
    cuts_pool = list(range(step, alphabet, step))
    for cuts in itertools.combinations(cuts_pool, M - 1):
        blocks = np.zeros(alphabet, dtype=np.int64)
        for cc in cuts:
            blocks[cc:] += 1
        sym = blocks[vals]
        win = np.lib.stride_tricks.sliding_window_view(sym, k)
        for signs in (itertools.product((1, -1), repeat=M) if signs_all else [(1,) * M]):
            codes = twisted_codes(win, np.asarray(signs, dtype=np.int64))
            st = inv_stats_fast(vals[: len(codes)], codes, sym[: len(codes)])
            rows.append(dict(st, cuts=[int(x) for x in cuts], signs=[int(x) for x in signs]))
    max_comp = max(r["comparable"] for r in rows) if rows else 0
    kept = [r for r in rows if r["comparable"] >= floor_ratio * max_comp] or rows
    best = dict(min(kept, key=lambda r: r["inv_rate"]))
    best["n_configs"] = len(rows)
    best["n_kept"] = len(kept)
    best["max_comparable"] = int(max_comp)
    best["floor_ratio"] = floor_ratio
    best["step"] = step
    best["alphabet"] = alphabet
    return best


def effective_comparable(p_inv: float, sd_A: float) -> float:
    """由 A 的零分布标准差反解**有效可比对** m_eff：sd(A) = 2·sqrt(p(1−p)/m_eff)。

    当 sd_A=0 时返回 inf。用于 B34：把「可比对 m」与「真正起作用的有效样本」区分开。
    """
    if sd_A <= 0:
        return float("inf")
    return float(4.0 * p_inv * (1.0 - p_inv) / (sd_A ** 2))


def blocks_from_cuts(alphabet: int, cuts: tuple[int, ...] | list[int]) -> np.ndarray:
    """把切点列表变成原子→块编号表（块按原子序递增）。"""
    blocks = np.zeros(alphabet, dtype=np.int64)
    for cc in cuts:
        blocks[cc:] += 1
    return blocks


def measure_fixed(seq: np.ndarray, cuts, signs, k: int = 2, alphabet: int | None = None) -> dict:
    """在**指定**配置上计算序反演统计（不做 min 选择，用于零分布标定）。"""
    alphabet = alphabet or (int(np.max(seq)) + 1)
    blocks = blocks_from_cuts(alphabet, cuts)
    sym = blocks[seq]
    codes = twisted_codes(np.lib.stride_tricks.sliding_window_view(sym, k), np.asarray(signs, dtype=np.int64))
    return inv_stats_fast(seq[: len(codes)], codes, sym[: len(codes)])
