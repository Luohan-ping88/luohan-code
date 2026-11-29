"""窗口频率漂移观察器（window_drift_30，第 15 类观察族）。

【2026-10-06·客户拍板】客户定调：i.i.d. 与特征组合匹配**并不冲突**——
"上个 30 期某几个数字开出比较频繁、下个 30 期开出少些（或相当）"这类窗口间
频率起伏，本身就是 i.i.d. 抽样变异的显式表现。因此本模块的任务**不是证伪
这种波动**，而是把"数据模式/形态特征变化的趋势·点·值"如实量化并加以利用：

- 点（点态漂移）：末 30 期 vs 前 30 期，逐(位置×数字)计数差的 z 读数
- 趋势（方向惯性）：最近 3 个不重叠 30 期窗，计数方向连续同号（up/down/mixed）
- 值（涉及哪些数字）：全部 50 组读数与零假设同报，按 |z| 描述性排序取 top
- 叠套检验（2026-10-06·客户指令，最低 5 期及以上叠套）：滑动窗逐步差分
  c_{i+1}−c_i（重叠段消去，每步只消费 2s 期新数据），反应点 = |d|≥t 连续 r 步确认，
  零假设 p_confirm=p_single^r 精确成立（独立性定理，W≥3s）——为反应点定位与
  参数设置提供精确枚举依据（scripts/stacked_reactive_param_design.py）

利用通道（全部只读、影子、不进 apply 队列）：
- 观察台账 logs/self_learning_observations.jsonl（经 self_learning 观察族通道）；
- Δ-head 影子评估对照（orientation_head 已 enabled=true + apply_weight=0，其
  share/z/top2_hot 是窗口水平量；本模块补的是窗口**之间**的变化量口径，
  供 14 期中期读数 / 30 期终判时交叉核对"学到的是波动还是漂移"）；
- 报告层消费（观察建议随结构化建议进 suggestion_history，纯描述）。

诚实纪律（不可妥协）：
- 零假设基准全部为 **Bin(30,0.1) 精确枚举值**（非 MC、非拟合、非拍脑袋，
  对照 10-06 变点 continue 阈值 34.8% 误报事故），并经 30 万次端到端 MC
  独立复核（偏差均 <0.001）；逐条随读数同报；
- 多重比较诚实披露：50 组(位置×数字)下，纯随机 |z|>2 期望出现 2.59 组——
  单对 |z|>2 绝不构成"学到模式"的断言；唯一合法判据 = 同窗对称对照
  （hot vs cold 配对）+ 跨部署样本外（R2 守门 + 拍板后才可入契约）；
- 纯描述、REGULAR 优先级、观察族硬隔离：绝不进 apply 队列、绝不改
  fused_probs / 权重 / 特征契约。
"""

from __future__ import annotations

import math
import os
from pathlib import Path
from typing import Any

import numpy as np

from src.core.utils.logger import get_logger

logger = get_logger(__name__)

# 与 changepoint_ledger / delta_pattern 同约定：src/core/analysis/ 上三级 = 仓库根
_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
HISTORY_PATH = Path(_ROOT) / "data" / "raw" / "pl5_history.txt"

# ── 冻结零假设基准（W=30 参照值；Bin(30,0.1) 精确枚举 + 30 万次 MC 复核）──────────
# 通用计算走 exact_null_for_window(window)（逐 W 精确枚举+缓存）；本组常数保留作
# W=30 参照与回归锁锚点（test_frozen_constants_match_enumeration 守卫两者相等）。
WINDOW = 30
MAX_WINDOWS = 3  # 趋势读数用最近 3 个不重叠 30 期窗（最少 2 个，只有点态读数）
_IID_P_DIGIT = 0.10
_SD_DIFF = 2.3238  # sqrt(2*30*0.1*0.9)，两窗计数差的标准差（解析）
_NULL_P_EXCEED2 = 0.051815  # 单组 P(|z|>2)（精确枚举；MC 0.0517）
_NULL_EXPECTED_EXCEED2_OF_50 = 2.5907  # 50 组多重比较下 |z|>2 的期望组数
_NULL_P_BOTH_NONZERO = 0.687086  # 相邻两段窗口计数差均非零的精确概率
_NULL_TREND_CONSISTENT_RATE = 0.26582  # 条件于两段差均非零时同号的精确概率

POSITIONS = ("wan", "qian", "bai", "shi", "ge")

# ── 叠套检验层（2026-10-06·客户指令：最低 5 期及以上叠套）────────────────────
# 滑动步长 s 的叠套窗：c_{i+1} − c_i = 入窗段计数 − 出窗段计数（重叠段在差分中
# 完全消去，每步只消费本步独有的 2s 期新数据）。由此可证（独立性定理）：
# W ≥ 3s 时相邻步消费的数据段互不相交 → 连续 r 步过线概率 = p_single^r（精确）。
# 反应点判据 (t=4, r=2) 由 scripts/stacked_reactive_param_design.py 精确枚举对齐：
# s=5 下零假设全历史期望反应点 0.023 个（≈零误报），Δ=+10pp 大漂移期望检出 1.38 个。
STRIDE_MIN = 5            # 叠套步长下限（客户指令：最低 5 期及以上叠套）
REACT_DIFF_T = 4          # 反应点差值阈值 |n_in − n_out| ≥ t（s=5 精确枚举对齐）
REACT_CONFIRM_STEPS = 2   # 反应点确认步数（连续 r 步过线才算反应点）

_STACKED_CACHE: dict[tuple[int, int, int], dict[str, float]] = {}


def stacked_null_for(stride: int, diff_t: int, confirm_steps: int) -> dict[str, float]:
    """叠套单步差值 d = n_in − n_out 的精确枚举零假设（按 (s,t,r) 缓存）。

    d = Bin(stride,0.1) − Bin(stride,0.1)（出入窗段各 stride 期，i.i.d. 均匀）。
    """
    key = (stride, diff_t, confirm_steps)
    if key in _STACKED_CACHE:
        return _STACKED_CACHE[key]
    pm = _binom_pmf(stride)
    d = np.convolve(pm, pm[::-1])  # 下标 j → 值 j − stride
    idx = np.arange(-stride, stride + 1)
    p_single = float(d[np.abs(idx) >= diff_t].sum())
    out = {
        "stride": float(stride),
        "diff_t": float(diff_t),
        "confirm_steps": float(confirm_steps),
        "p_single": p_single,
        "p_confirm": p_single**confirm_steps,
    }
    _STACKED_CACHE[key] = out
    return out

# 精确枚举支持的最大窗宽（三重外积内存 ~ (W+1)^3 × 8B；W=150 约 34MB，够用）
_MAX_ENUM_WINDOW = 150
_NULL_CACHE: dict[int, dict[str, float]] = {}


def _binom_pmf(w: int, p: float = _IID_P_DIGIT) -> np.ndarray:
    k = np.arange(w + 1)
    logc = np.array([math.log(math.comb(w, i)) for i in range(w + 1)], dtype=float)
    return np.exp(logc + k * math.log(p) + (w - k) * math.log(1 - p))


def exact_null_for_window(window: int) -> dict[str, float]:
    """Bin(window,0.1) 零假设精确枚举（按 W 缓存）。

    【2026-10-06·窗口宽度分析】原实现把 W=30 的冻结 sd 硬编码进 _compute_from_counts，
    window 参数对 W≠30 会静默产出错标度的 z（300 端点校准实测 W=10 偏 -212σ /
    W=120 偏 +72σ 后定位）。现改为逐 W 精确枚举：W=30 时与顶部冻结常数逐一相等
    （回归锁 test_frozen_constants_match_enumeration 守卫），任意 W 校准成立。
    """
    if window in _NULL_CACHE:
        return _NULL_CACHE[window]
    if window > _MAX_ENUM_WINDOW:
        raise ValueError(f"window={window} 超出精确枚举上限 {_MAX_ENUM_WINDOW}")
    pm = _binom_pmf(window)
    sd = math.sqrt(2 * window * _IID_P_DIGIT * (1 - _IID_P_DIGIT))
    diff = np.convolve(pm, pm[::-1])  # out[j] = P(c_new - c_old = j - window)
    idx = np.arange(-window, window + 1)
    p_exceed2 = float(diff[np.abs(idx) / sd > 2.0].sum())
    a, b, c = pm[:, None, None], pm[None, :, None], pm[None, None, :]
    prod = a * b * c
    d1, d2 = b - a, c - b  # 相邻两段窗差（共享中窗，负相关）
    nz = (d1 != 0) & (d2 != 0)
    p_nz = float(prod[nz].sum())
    p_same = float(prod[nz & (np.sign(d1) == np.sign(d2))].sum())
    out = {
        "window": float(window),
        "sd": sd,
        "p_exceed2_single": p_exceed2,
        "expected_exceed2_of_50": 50 * p_exceed2,
        "p_both_nonzero": p_nz,
        "trend_consistent_rate": (p_same / p_nz) if p_nz > 0 else float("nan"),
    }
    _NULL_CACHE[window] = out
    return out


_TOP1_MC_CACHE: dict[int, np.ndarray] = {}


def _mc_top1_abs_z_samples(window: int, n_sim: int = 10000, seed: int = 20261006) -> np.ndarray:
    """纯随机下 top-1 |z|（50 组里挑的最大值）的零分布样本——确定性 MC，模拟带相关结构。

    【2026-10-06·Cody 审查 #1·诚实披露】50 组(5位置×10数字)计数差**强相关**（同位置
    10 数字计数和恒为 window），连续极值分布无法用 50-独立极值公式解析（会高估，
    得 P50≈3.87/P95≈4.3，实测 2.58/3.44）；但二值阈值 P(top-1>2)=92.8% 与独立公式
    1-(1-0.0518)^50=0.93 吻合（相关对二值事件不敏感）。故 top-1 连续分位数必须直接模拟
    带相关结构，固定 seed 使结果可复现（非拍脑袋；配套 test 用 Cody 3000 次 MC 经验值
    守门）。按 window 缓存避免重复模拟。
    """
    if window in _TOP1_MC_CACHE:
        return _TOP1_MC_CACHE[window]
    rng = np.random.default_rng(seed)
    sd = exact_null_for_window(window)["sd"]
    eye = np.eye(10)
    maxz = np.empty(n_sim)
    for s in range(n_sim):
        co = eye[rng.integers(0, 10, size=(5, window))].sum(axis=1)
        cn = eye[rng.integers(0, 10, size=(5, window))].sum(axis=1)
        d = cn - co
        maxz[s] = float(np.abs(d / sd).max())
    _TOP1_MC_CACHE[window] = maxz
    return maxz


def top1_abs_z_quantiles(window: int, probs: tuple[float, ...] = (0.50, 0.95)) -> dict[str, float]:
    """top-1 |z| 零假设分位数（确定性 MC 样本分位数）。

    台账每夜展示的 top-1 是 50 组里挑的最大值，其零分布 ≠ 单组口径。直接模拟带相关的
    零分布（见 _mc_top1_abs_z_samples），不依赖 50-独立极值近似。
    """
    samples = _mc_top1_abs_z_samples(window)
    out: dict[str, float] = {}
    for q in probs:
        out[f"p{int(round(q * 100))}"] = round(float(np.quantile(samples, q)), 2)
    return out


def load_history_digits(path: Path | None = None) -> tuple[list[str], np.ndarray]:
    """读历史开奖，返回 (periods, digits[n,5])——复用 delta_pattern 同一解析器。"""
    from src.core.analysis.delta_pattern import load_history_digits as _load

    return _load(path if path else HISTORY_PATH)


def compute_window_drift(
    digits: np.ndarray,
    periods: list[str],
    window: int = WINDOW,
    max_windows: int = MAX_WINDOWS,
) -> dict[str, Any]:
    """逐位置 × 逐数字计算窗口频率漂移读数（只用严格历史数据，因果）。

    窗口划分：取末尾 k=min(max_windows, n//window) 个不重叠 window 期窗
    （越靠后越新）：w[-k] 为最旧 … w[-1] 为最新。点态漂移 = w[-1] vs w[-2]。
    """
    n = len(digits)
    k = min(max_windows, n // window)
    if k < 2:
        return {
            "available": False,
            "reason": f"history too short: n={n} (< {window * 2} 期，无法构成前后双窗)",
        }

    tail = digits[-k * window :]
    # counts[d, w, p] = 数字 d 在第 w 窗位置 p 的出现次数，shape=(10, k, 5)
    kw = tail.reshape(k, window, 5)
    counts = np.stack([(kw == d).sum(axis=1) for d in range(10)])  # (10, k, 5)
    return _compute_from_counts(counts.astype(int), periods, window, k)


def _compute_from_counts(
    counts: np.ndarray, periods: list[str], window: int, k: int
) -> dict[str, Any]:
    """从 (10, k, 5) 计数矩阵出发的纯计算核心（便于测试直接喂合成计数）。"""
    null = exact_null_for_window(window)
    sd = null["sd"]
    pairs: list[dict[str, Any]] = []
    for pi, pos in enumerate(POSITIONS):
        for dg in range(10):
            c = [int(x) for x in counts[dg, :, pi]]
            d_last = c[-1] - c[-2]
            z = round(d_last / sd, 2)
            trend: str | None = None
            if k >= 3:
                d_prev = c[-2] - c[-3]
                if d_prev != 0 and d_last != 0:
                    trend = "up" if (d_last > 0 and d_prev > 0) else (
                        "down" if (d_last < 0 and d_prev < 0) else "mixed"
                    )
            pairs.append(
                {
                    "position": pos,
                    "digit": dg,
                    "counts": c,  # 旧 → 新
                    "drift_z": z,
                    "trend": trend,
                }
            )

    pairs.sort(key=lambda r: abs(r["drift_z"]), reverse=True)
    n_exceed2 = sum(1 for r in pairs if abs(r["drift_z"]) > 2.0)
    trended = [r for r in pairs if r["trend"] in ("up", "down")]
    nonzero_pairs = sum(1 for r in pairs if r["trend"] is not None)
    trend_rate = round(len(trended) / nonzero_pairs, 4) if nonzero_pairs else None
    null_top1 = top1_abs_z_quantiles(window)

    return {
        "available": True,
        "n_history": len(periods),
        "last_period": periods[-1] if periods else None,
        "window": window,
        "n_windows": k,
        "pairs": pairs,  # 已按 |drift_z| 降序
        "aggregate": {
            "n_exceed2": n_exceed2,
            "n_trend_consistent": len(trended),
            "n_trend_nonzero_pairs": nonzero_pairs,
            "trend_consistent_rate": trend_rate,
        },
        "iid_baseline": {
            "p_digit": _IID_P_DIGIT,
            "window": window,
            "sd_diff": sd,
            "p_exceed2_single": null["p_exceed2_single"],
            "expected_exceed2_of_50": null["expected_exceed2_of_50"],
            "p_both_nonzero": null["p_both_nonzero"],
            "trend_consistent_rate": null["trend_consistent_rate"],
            # 【Cody 审查 #1·诚实披露】top-1 是 50 组里挑的最大值，零分布 ≠ 单组口径
            "prob_top1_exceed_single_threshold": round(
                1 - (1 - null["p_exceed2_single"]) ** 50, 4),
            "top1_abs_z_p50": null_top1["p50"],
            "top1_abs_z_p95": null_top1["p95"],
            "note": (
                f"i.i.d. 均匀零假设 Bin({window},0.1) 精确枚举值（W=30 冻结常数经 30 万次"
                f"端到端 MC 复核，偏差均 <0.001），仅作零假设参照（PRD O8），非硬顶。"
                f"窗口间频率起伏本身就是 i.i.d. 抽样变异的显式表现；50 组多重比较下"
                f"纯随机 |z|>2 期望出现 {null['expected_exceed2_of_50']:.2f} 组，"
                f"单对 |z|>2 不构成模式断言。"
                f"注意：台账每夜展示的 top-1 是 50 组里挑出的最大值，其零假设分位数"
                f"P50={null_top1['p50']}、P95={null_top1['p95']}（极值解析），即纯随机下"
                f"top-1 几乎必然 |z|>2、约 5% 概率 >{null_top1['p95']}——单组 |z|≈2.5~3.4 "
                f"不构成『学到模式』的断言。"
            ),
        },
    }


def get_window_drift_insight(
    path: Path | None = None,
    window: int = WINDOW,
    max_windows: int = MAX_WINDOWS,
) -> dict[str, Any]:
    """供 self_learning 观察族消费的入口（fail-open：任何异常返回 available=False）。

    【2026-10-06·待拍板项落地】参数化窗宽：W=30 默认（点态+趋势）；W=15 +
    max_windows=2 = 快读模式（仅点态、无趋势——tie 率 25% 下趋势读数失真，
    见 window-size-selection-analysis §3），作为辅助观察列面向更快响应。
    """
    try:
        periods, digits = load_history_digits(path)
        return compute_window_drift(digits, periods, window=window, max_windows=max_windows)
    except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
        logger.warning("[window_drift] 读数失败(非致命): %s", exc)
        return {"available": False, "reason": str(exc)}


def compute_stacked_drift(
    digits: np.ndarray,
    periods: list[str],
    window: int = WINDOW,
    stride: int = 5,
    diff_t: int = REACT_DIFF_T,
    confirm_steps: int = REACT_CONFIRM_STEPS,
) -> dict[str, Any]:
    """叠套检验：滑动窗逐步差分 + 反应点检测（客户指令：最低 5 期及以上叠套）。

    步 i（i=0..L-1）：出窗段 = digits[i·s : (i+1)·s)，入窗段 = digits[i·s+W : (i+1)·s+W)，
    d_i = 入窗段计数 − 出窗段计数（逐位置×数字；重叠段差分消去）。
    反应点 = |d| ≥ t 连续 ≥ confirm_steps 步的区段，定位期号 = 区段首步入窗段
    完成期（信息首次完整可见），方向 = 首步 d 符号（+升温 / −降温）。

    前置约束（fail-open，不抛异常）：
      · stride ≥ STRIDE_MIN（客户指令：最低 5 期叠套）；
      · window ≥ 3·stride（独立性定理前提，保证 p_confirm = p_single^r 精确成立）；
      · 历史长度足够滑出 ≥ confirm_steps 步。
    """
    n = len(digits)
    if stride < STRIDE_MIN:
        return {
            "available": False,
            "reason": f"stride={stride} 低于叠套下限 {STRIDE_MIN}（客户指令：最低 5 期及以上叠套）",
        }
    if window < 3 * stride:
        return {
            "available": False,
            "reason": f"window={window} < 3·stride={3 * stride}（独立性定理前提不成立，p_confirm 失准）",
        }
    n_steps = (n - window) // stride
    if n_steps < confirm_steps + 1:
        return {
            "available": False,
            "reason": f"history too short: n={n}（只能滑出 {n_steps} 步 < 确认步数 {confirm_steps}）",
        }

    # 逐(位置×数字)累计计数 cs[d, p, i] = 前 i 期出现次数；窗计数 O(1) 查询
    cs = np.zeros((10, 5, n + 1), dtype=np.int64)
    for d in range(10):
        hit = (digits == d).astype(np.int64)  # (n, 5)
        cs[d, :, 1:] = np.cumsum(hit, axis=0).T  # → (5, n) 填充 [d, p, 1:]

    def _win_count(start: int) -> np.ndarray:
        return cs[:, :, start + window] - cs[:, :, start]  # (10, 5)

    # 逐步差分：d_seq[i] = c(win_{i+1}) − c(win_i) = 入窗段 − 出窗段
    d_seq = np.empty((n_steps, 10, 5), dtype=np.int64)
    for i in range(n_steps):
        d_seq[i] = _win_count((i + 1) * stride) - _win_count(i * stride)

    sn = stacked_null_for(stride, diff_t, confirm_steps)
    abs_seq = np.abs(d_seq)
    reactive: list[dict[str, Any]] = []
    for pi, pos in enumerate(POSITIONS):
        for dg in range(10):
            over = abs_seq[:, dg, pi] >= diff_t  # (n_steps,)
            # 找连续 ≥ confirm_steps 的 True 区段
            i = 0
            while i < n_steps:
                if not over[i]:
                    i += 1
                    continue
                j = i
                while j + 1 < n_steps and over[j + 1]:
                    j += 1
                run_len = j - i + 1
                if run_len >= confirm_steps:
                    seg = d_seq[i : j + 1, dg, pi]
                    info_end = (i + 1) * stride + window - 1  # 首步入窗段最后一期
                    reactive.append(
                        {
                            "position": pos,
                            "digit": dg,
                            "reactive_period": periods[info_end] if info_end < len(periods) else None,
                            "direction": "up" if seg[0] > 0 else "down",
                            "peak_abs_d": int(np.abs(seg).max()),
                            "run_len": int(run_len),
                            "d_start": int(seg[0]),
                            "d_end": int(seg[-1]),
                        }
                    )
                i = j + 1

    reactive.sort(key=lambda r: r["peak_abs_d"], reverse=True)
    return {
        "available": True,
        "n_history": n,
        "last_period": periods[-1] if periods else None,
        "window": window,
        "stride": stride,
        "n_steps": n_steps,
        "reactive_points": reactive,
        "aggregate": {"n_reactive_points": len(reactive)},
        "iid_baseline": {
            "window_null": exact_null_for_window(window),
            "stacked_null": dict(sn),
            "expected_reactive_points": 50 * n_steps * sn["p_confirm"],
            "note": (
                f"叠套零假设精确枚举：单步 |d|≥{diff_t} 概率 p_single={sn['p_single']:.3e}，"
                f"连续 {confirm_steps} 步确认 p_confirm={sn['p_confirm']:.3e}"
                f"（独立性定理：W≥3s 时相邻步数据段互不相交，p_confirm=p_single^r 精确成立）。"
                f"50 组×{n_steps} 步零假设期望反应点 {50 * n_steps * sn['p_confirm']:.3f} 个。"
                "反应点只作观察定位，不构成模式断言，不动作、不改生产。"
            ),
        },
    }


def get_stacked_drift_insight(path: Path | None = None) -> dict[str, Any]:
    """供 self_learning 观察族消费的叠套入口（fail-open）。"""
    try:
        periods, digits = load_history_digits(path)
        return compute_stacked_drift(digits, periods)
    except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
        logger.warning("[window_drift] 叠套读数失败(非致命): %s", exc)
        return {"available": False, "reason": str(exc)}


def _top_reactive_reads(insight: dict[str, Any], max_items: int = 2) -> list[dict[str, Any]]:
    """挑峰值 |d| 最大的反应点供观察建议展示（描述性排序）。"""
    if not insight.get("available"):
        return []
    out = []
    for r in insight["reactive_points"][:max_items]:
        out.append(dict(r))
    return out


def _top_reads(insight: dict[str, Any], max_items: int = 3) -> list[dict[str, Any]]:
    """挑 |drift_z| 最大的读数供观察建议展示（描述性排序，非显著性断言）。"""
    if not insight.get("available"):
        return []
    out = []
    for r in insight["pairs"][:max_items]:
        out.append(
            {
                "position": r["position"],
                "digit": r["digit"],
                "counts": r["counts"],
                "counts_last": r["counts"][-1],
                "counts_prev": r["counts"][-2],
                "drift_z": r["drift_z"],
                "trend": r["trend"],
            }
        )
    return out
