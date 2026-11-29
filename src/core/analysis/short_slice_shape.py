"""短期切片**形态**检验核心（只读，纯计算，不接生产主链）。

为什么需要本模块（方法学缺口，客户 2026-11-19 指出）
----------------------------------------------------
此前全部检验都是**长期分布值**：把 7783 期池化成一条 ``C(k)``、一个转移率、
一个 chi2。池化把「短期形态」平均掉了 —— 一个平稳链完全可以做到「每期边际都
均匀、局部 30 期块在 13%/7% 间交替」，池化后恰为 10%，全部长期检验通过，而短期
形态是强结构。实测口径：池化检出率 0.000，而分片 k=20 的 power 达 0.417~1.000。
⇒ 长期点估计**不能**用来断言「无短期形态」。本模块补的就是这一层。

「形态」在本模块的操作化定义（三层，逐层比单标量保留更多信息）
--------------------------------------------------------------
1. **分布形态**（``digit_shape``）：一个切片内 10 个号码的归一化直方图**廓线**，
   不只看某个号的比例，而看 TV 距离、归一化熵、头部优势(t1−t2)、冷号缺口数、
   极差。同一 TV 下「1 号独热」与「5 号略高」形态完全不同，策略后果也不同。
2. **持续形态**（``run_shape`` / ``lag_excess``）：游程长度的**分布形状**（相对
   几何分布的离散度超额，几何分布下恒等式 ``var/mean = mean−1``），以及滞后一致
   度**廓线** ``rho(l)=agree(l) − [p1²+(1−p1)²]``（i.i.d. 下恒 0，且与边际失衡
   无关）。这两者都只需 O(W) 样本，可在 W=20 上估计。
3. **切换形态**（``switch_shape``）：把切片再切成子块，看切换次数在子块间的
   **离散度**(``od_index``) —— 即「切换频率本身随时间的起伏形态」。i.i.d. 下子块
   切换数 ~ Binomial(block, p)，``od_index=1``；>1 即切换聚簇，<1 即切换过于规律。

⛔ 为什么短切片**不能**用 C(k)（实测判据，见 ``c_curve_estimable``）
------------------------------------------------------------------
``C(k)`` 的合格事件数 ≈ ``W·0.5^k``；本项目 ``min_events=30``（统计有效性前提，
非调参）⇒ 要求 ``W ≥ 30·2^k + k - 1``：k=2 需 W≥121、k=3 需 W≥242、k=4 需 W≥483。
因此在 W∈{20,50,100,200} 上 ``C(k)`` 除 k=1 外**根本不可估**，强行计算只会得到
「事件数 1~2 ⇒ C 取 0 或 1 ⇒ 统计量饱和 ⇒ 与零分布同点退化 ⇒ 检验失效」。
这是 C(k) 的固有性质，不是实现问题；结论：**持续值在短周期必须换统计量**
（游程离散度 + 滞后廓线），C(k) 保留作长周期对照。

安全边界
--------
- 纯计算：无文件 I/O、无环境变量、无 logger、不写任何状态。
- 只出**描述性形态读数**：不做显著性裁决、不产权重、不产下注建议。
- 所有切法（window/stride/block/min_events）由调用方**事前预注册**并原样落盘。
- RNG 一律由调用方按「每条序列 × 每个检验各取独立同种子派生生成器」注入
  （2026-11-07 教训：共享单 rng 会使后跑零分布整体移位，同 seed p=0.9281 vs 0.9182）。

CLI 入口见 ``scripts/short_slice_shape_report.py``。
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np

# ---------------------------------------------------------------- 常量

#: 切片内 10 个号码的形态读数键（全部为**形状**量，非单号比例）。
DIGIT_SHAPE_KEYS: tuple[str, ...] = (
    "tv",            # 与均匀分布的 TV 距离 0.5*sum|share-1/10|
    "max_dev",       # 单个号的最大偏离 |share-1/10|
    "entropy_norm",  # 归一化熵 H/log(10)，1=完全均匀
    "top1",          # 头部号占比
    "top_margin",    # top1-top2，头部优势（形态：独热 vs 平缓）
    "zeros",         # 未出现号个数（冷号缺口形态）
    "hot_span",      # top1-bottom1
    "chi2",          # sum (c-n/k)^2/(n/k)，df=k-1，描述性
)

#: 默认形态切法（调用方仍须在 prereg 里显式冻结，此处仅为默认值）。
DEFAULT_SHAPE_CFG: dict[str, Any] = {
    "windows": [20, 50, 100, 200],
    "stride": "non_overlapping",   # stride == window
    "block": 10,                   # 切换聚簇的子块长度
    "max_lag": 5,                  # 滞后一致度廓线上限
    "kmax": 8,                     # C(k) 长周期对照上限
    "min_events": 30,              # C(k) 统计有效性前提（非调参）
    "min_runs": 6,                 # 游程统计最少游程数（少于则离散度不可估）
    "min_blocks": 4,               # 切换聚簇最少子块数
}

# ---------------------------------------------------------------- 尺度无关零分布（核心）
#
# 客户 2026-11-19：「数据的切片方式是越短越明显，所以检测的方法学 AI 需要学会如何去做。」
# 这句话在**绝对幅度**上成立、在**检出口径**上不成立，差别就在下面这组常数。
#
# 实测（150 个 i.i.d. 整段副本 × 5 位，同切法，n=7783，k=10）：
#   TV 的零分布中位数 ≈ 1.131/sqrt(W)，标准差 ≈ 0.301/sqrt(W)
#   ⇒ **S = TV·sqrt(W) 的零分布与 W 无关**：P50=1.131、sd=0.301、P95=1.700、P99=1.900
# 因此「越短越明显」只是 1/sqrt(W) 的噪声通胀：W=20 的 TV 中位数是 W=200 的 2.9 倍，
# 但把 TV 乘上 sqrt(W) 后两者完全同分布。⛔ 跨窗口比较**必须**用 S，不能用 TV。
#
# 另测（同一物理异常 L=100、3x 集中度，看它在不同窗口下的表现）：
#   TV 绝对值 0.4248(W=10) → 0.1038(W=300)，**随窗口变短而单调变大**（越短越明显）；
#   但标准化 z 平均 1.25(W=10) → 峰值 2.56(W=150)，**信噪比在短端反而最差**。
#   ⇒ 盲目切短会同时抬高表观幅度、压低信噪比，是**双输**。
SCALE_FREE_TV: dict[str, Any] = {
    "statistic": "TV * sqrt(W)",
    "center": 1.131,          # 零分布 P50
    "scale": 0.301,           # 零分布 sd
    "p95": 1.700,             # 零分布 P95 ⇒ 5% 阈值 = 1.700/sqrt(W)
    "p99": 1.900,
    "valid_min_window": 20,   # W<20 时计数离格严重，常数不适用
    "empirical_fp": (0.030, 0.063),   # 用 1.700/sqrt(W) 的实测假阳性区间
    "digit_base": 10,
    "provenance": (
        "150 个 i.i.d. 整段仿真副本 × 5 位、同切法非重叠；实测 sd*sqrt(W) 在 W=15..500 "
        "上恒为 0.263~0.315（±10%）；闭式阈值 1.700/sqrt(W) 的逐窗口假阳性 3.0%~6.3%，"
        "比逐窗口自算 P95（2.2%~4.9%）更稳，因为避开了离散计数格点造成的分位数抖动。"
    ),
}

#: 异常**持续宽度未知**时的极小极大最优固定窗口（实测 worst-case 功效最高）。
#: 见 :func:`window_power_table` 的实测矩阵：W=20 的最差情形 0.34，是 W=75/100 的 2.8 倍、
#: W=300 的 6.8 倍。⚠️ 理由**不是**「越短越明显」，而是短窗口对窄异常不稀释、
#: 且 z 已把噪声通胀除掉 —— 两者缺一就会得出相反结论。
MINIMAX_WINDOW: int = 20

#: 实测检出功效矩阵（FPR=5%，注入份额 0.30=3x，digit.tv，区域内 max z，
#: N_TRY=100）。行=异常持续宽度 L，列=测量窗口 W。
WINDOW_POWER_MATRIX: dict[str, Any] = {
    "windows": [10, 20, 30, 50, 75, 100, 150, 200, 300],
    "widths": [20, 50, 100, 200],
    "power": {
        20: [0.16, 0.35, 0.25, 0.15, 0.12, 0.12, 0.08, 0.07, 0.05],
        50: [0.10, 0.34, 0.68, 0.62, 0.52, 0.54, 0.34, 0.28, 0.19],
        100: [0.15, 0.76, 0.79, 0.81, 1.00, 0.97, 0.90, 0.84, 0.66],
        200: [0.41, 0.80, 0.91, 0.98, 1.00, 1.00, 1.00, 1.00, 0.95],
    },
    "note": (
        "最优窗口≈异常宽度的 0.4~0.75 倍（L=20→W20、L=50→W30、L=100→W75、L=200→W75）；"
        "极小极大（宽度未知）最优=W20；跨窗口 max/mean 融合均劣于最优单窗口"
        "（max 融合在 L=20 上 0.09 vs 单窗口 0.35），因多重比较惩罚大于信号增益。"
    ),
}

_NAN = float("nan")


# ---------------------------------------------------------------- 切法


def slice_bounds(n: int, window: int, stride: int | None = None) -> list[tuple[int, int]]:
    """生成**非重叠**切片边界 ``[(start, end), ...]``，尾部不足一片直接丢弃。

    ⛔ 非重叠是为了让切片在 i.i.d. 零假设下**近似独立**；重叠切片会让跨切片的
    形态分布被人为平滑，"切片间变异"被系统性低估 ⇒ 越界计数失真。

    Args:
        n: 序列长度。
        window: 切片长度 W。
        stride: 步长；``None`` 表示 ``stride=window``（非重叠）。

    Returns:
        ``[start, end)`` 列表，长度 ``floor((n-window)/stride)+1``；不足一片返回 ``[]``。

    Raises:
        ValueError: ``window < 2`` 或 ``stride < 1``。
    """
    w = int(window)
    if w < 2:
        raise ValueError("window must be >= 2")
    st = w if stride is None else int(stride)
    if st < 1:
        raise ValueError("stride must be >= 1")
    out: list[tuple[int, int]] = []
    s = 0
    while s + w <= n:
        out.append((s, s + w))
        s += st
    return out


def c_curve_estimable(window: int, k: int, min_events: int = 30) -> bool:
    """``C(k)`` 在该窗口长度下事件数是否可能达标（预注册判据，非经验调参）。

    合格事件数期望 ≈ ``(W-k+1) * 0.5**k``（二值特征 p=0.5）。
    """
    if window <= k:
        return False
    return float(window - k + 1) * (0.5 ** k) >= float(min_events)


def estimable_kmax(window: int, kmax: int = 8, min_events: int = 30) -> int:
    """该窗口长度下**可达标**的最大 k（0 表示连 k=1 都不达标）。"""
    best = 0
    for k in range(1, int(kmax) + 1):
        if c_curve_estimable(window, k, min_events):
            best = k
    return best


# ---------------------------------------------------------------- 尺度无关化（怎么比才公平）


def scale_free_tv(tv: float, window: int) -> float:
    """把 ``digit.tv`` 转成**尺度无关**统计量 ``S = TV·sqrt(W)``。

    ⛔ 这是跨窗口比较的唯一合法口径。裸 TV 的零分布 ∝ ``1/sqrt(W)``：W=20 的中位数
    是 W=200 的 2.9 倍，直接用 TV 比较等于「越短越显得有信号」，全是噪声通胀。

    Args:
        tv: ``digit_shape`` 返回的 tv（或任意切片的 tv）。
        window: 该 tv 所用切片长度 W。

    Returns:
        ``TV·sqrt(W)``；非法输入返回 NaN。
    """
    if not (math.isfinite(float(tv)) and window and window > 0):
        return _NAN
    return float(tv) * math.sqrt(float(window))


def tv_z(tv: float, window: int) -> float:
    """``digit.tv`` 的标准化 z（用 :data:`SCALE_FREE_TV` 的闭式零分布）。

    ⚠️ 该 z 用正态化尺度，仅用于**排序/跨窗口合并/展示**；判 5% 显著性请用
    :func:`tv_threshold`（分布右偏且离格，z>1.645 等价于约 6~10%，会偏松）。
    """
    s = scale_free_tv(tv, window)
    cfg = SCALE_FREE_TV
    if not math.isfinite(s):
        return _NAN
    return (s - float(cfg["center"])) / float(cfg["scale"])


def tv_threshold(window: int, q: str = "p95") -> float:
    """``digit.tv`` 在窗口 W 上的零带阈值（闭式，免仿真）。

    ``q='p95'`` ⇒ ``1.700/sqrt(W)``，实测假阳性 3.0%~6.3%（W=20..500）。
    ``q='p99'`` ⇒ ``1.900/sqrt(W)``。

    Raises:
        KeyError: ``q`` 不在 ``{'p95','p99'}``。
    """
    if q not in ("p95", "p99"):
        raise KeyError("q must be 'p95' or 'p99'")
    if not window or window <= 0:
        return _NAN
    return float(SCALE_FREE_TV[q]) / math.sqrt(float(window))


def window_power_table() -> list[dict[str, Any]]:
    """展开 :data:`WINDOW_POWER_MATRIX` 为逐行记录（含最优窗口与极小极大）。"""
    ws = WINDOW_POWER_MATRIX["windows"]
    out: list[dict[str, Any]] = []
    for L, row in WINDOW_POWER_MATRIX["power"].items():
        best_i = int(np.argmax(row))
        out.append({
            "anomaly_width": int(L),
            "power": {int(w): float(p) for w, p in zip(ws, row)},
            "best_window": int(ws[best_i]),
            "best_power": float(row[best_i]),
            "worst_case": float(min(row)),
        })
    return out


def minimax_window() -> dict[str, Any]:
    """宽度未知时的极小极大最优窗口（实测，非启发式）。"""
    ws = WINDOW_POWER_MATRIX["windows"]
    rows = WINDOW_POWER_MATRIX["power"]
    per_w = {int(w): float(min(rows[L][i] for L in rows)) for i, w in enumerate(ws)}
    best = max(per_w, key=lambda w: per_w[w])
    return {"window": int(best), "worst_case_power": per_w[best],
            "per_window_worst_case": per_w,
            "constant": MINIMAX_WINDOW,
            "consistent": int(best) == int(MINIMAX_WINDOW)}


def recommend_window(anomaly_width: float | None = None,
                     windows: list[int] | tuple[int, ...] | None = None) -> dict[str, Any]:
    """**怎么选窗口**（本模块最重要的可执行规则，全部由实测矩阵推出）。

    Args:
        anomaly_width: 预期异常持续期数 L；``None`` 表示未知。
        windows: 候选窗口网格；默认取 :data:`WINDOW_POWER_MATRIX` 的网格。

    Returns:
        ``{"window":..., "rule":..., "rationale":...}``
    """
    grid = [int(x) for x in (windows or WINDOW_POWER_MATRIX["windows"])]
    if anomaly_width is None or not math.isfinite(float(anomaly_width)):
        mm = minimax_window()
        return {
            "window": int(mm["window"]),
            "rule": "minimax（宽度未知）",
            "rationale": (f"实测各窗口最差情形功效最高的为 W={mm['window']}"
                          f"（{mm['worst_case_power']:.2f}）；理由是对窄异常不稀释 + z 已除噪声，"
                          f"**不是**「越短越明显」"),
        }
    L = float(anomaly_width)
    # ① 表内宽度：直接用实测 argmax，不让启发式盖掉实测
    #    ⚠️ 这条分支必须先判，否则 L=20 会被「max(网格最小, 0.5L)」错判成 W=10
    #    （实测 L=20 在 W=10 功效 0.16、在 W=20 功效 0.35）。
    for row in window_power_table():
        if row["anomaly_width"] == int(round(L)) and int(row["best_window"]) in grid:
            return {
                "window": int(row["best_window"]),
                "rule": "实测 argmax（宽度在已测表内）",
                "rationale": (f"L={row['anomaly_width']} 时实测最优 W={row['best_window']}"
                              f"（功效 {row['best_power']:.2f}）"),
            }
    # ② 表外宽度：启发式 W≈0.6·L（实测最优区间 0.375~0.75L），下限 MINIMAX_WINDOW
    target = max(float(MINIMAX_WINDOW), 0.6 * L)
    pick = min(grid, key=lambda w: (abs(w - target), -w))
    return {
        "window": int(pick),
        "rule": "W ≈ 0.6·L（表外宽度启发式）",
        "rationale": (f"实测最优窗口落在异常宽度的 0.375~0.75 倍；"
                      f"目标 W≈{target:.0f} → 网格内最近 {pick}（下限 {MINIMAX_WINDOW}）"),
    }


def detection_rules() -> list[dict[str, str]]:
    """把「短切片该怎么检」固化成可核对规则（供报告/产物原样落盘）。"""
    return [
        {"rule": "标准化", "do": "跨窗口比较只用 S=TV·sqrt(W)；零分布 P50=1.131、sd=0.301、P95=1.700",
         "dont": "裸 TV 跨窗口比较（W=20 中位是 W=200 的 2.9 倍，全是噪声通胀）"},
        {"rule": "阈值", "do": "5% 阈值 = 1.700/sqrt(W)（闭式，实测假阳性 3.0%~6.3%）",
         "dont": "拿某个窗口的阈值当通用阈值（W=200 的 0.12 套到 W=20 上假阳性 97.9%）"},
        {"rule": "窗宽选择", "do": "宽度在已测表内时用实测 argmax（L=20→20/50→30/100→75/200→75）；表外取 W≈0.6·L；宽度未知取极小极大 W=20",
         "dont": "无条件切到最短（W=10 对 L=100 的功效只有 0.15，且比 W=75 低 6.7 倍）"},
        {"rule": "多分辨率", "do": "分层报告各窗口读数，按 z 比较",
         "dont": "跨窗口 max/mean 融合（多重比较惩罚大于信号增益；max 融合 L=20 得 0.09 vs 单窗口 0.35）"},
        {"rule": "确认", "do": "连续 2 片越界且同热号（H0 假触发 0.0017 / 0.0001）",
         "dont": "单片越界即下结论（W=50 上单片假触发 9.3%，389 片约 19 次纯噪声）"},
    ]


# ---------------------------------------------------------------- 1. 分布形态


def digit_shape(counts: np.ndarray) -> dict[str, float]:
    """由 10 个号码的计数向量计算**分布形态**廓线。

    Args:
        counts: 长度 k（通常 10）的非负计数数组。

    Returns:
        含 :data:`DIGIT_SHAPE_KEYS` 各键的字典；``n<=0`` 时全 NaN。
    """
    c = np.asarray(counts, dtype=np.float64).ravel()
    n = float(c.sum())
    k = c.size
    if n <= 0 or k < 2:
        return {key: _NAN for key in DIGIT_SHAPE_KEYS} | {"n": 0}
    share = c / n
    uni = 1.0 / k
    dev = np.abs(share - uni)
    nz = share[share > 0]
    ent = float(-(nz * np.log(nz)).sum()) / math.log(k) if nz.size else _NAN
    srt = np.sort(share)
    top1 = float(srt[-1])
    top2 = float(srt[-2])
    exp = n / k
    return {
        "n": int(n),
        "tv": float(0.5 * dev.sum()),
        "max_dev": float(dev.max()),
        "entropy_norm": float(ent),
        "top1": top1,
        "top_margin": float(top1 - top2),
        "zeros": int((c == 0).sum()),
        "hot_span": float(srt[-1] - srt[0]),
        "chi2": float((((c - exp) ** 2) / exp).sum()),
    }


# ---------------------------------------------------------------- 2. 持续形态


def run_lengths_binary(b: np.ndarray) -> np.ndarray:
    """二值序列的游程长度数组（自包含实现，不依赖 local_state_kinetics）。

    ⛔ 刻意不复用 ``local_state_kinetics.run_lengths``：本模块要求「零外部依赖、
    可被任意切片独立调用」，且该函数返回元组约定不同；重复 10 行代码换掉跨包
    耦合与版本漂移风险，是有意取舍。
    """
    arr = np.asarray(b).ravel()
    if arr.size == 0:
        return np.empty(0, dtype=np.int64)
    cut = np.flatnonzero(np.diff(arr) != 0) + 1
    edges = np.concatenate([[0], cut, [arr.size]])
    return np.diff(edges).astype(np.int64)


def run_shape(b: np.ndarray, min_runs: int = 6) -> dict[str, float]:
    """游程长度的**分布形态**（相对几何分布的离散度超额）。

    几何分布恒等式：若切换概率 s 恒定，则 ``L~Geom(s)``，``var/mean = 1/s - 1 =
    mean - 1``。故 ``dispersion_excess = var/mean - (mean-1)`` 在 i.i.d. 下**恒为 0**，
    且与 ``s`` 无关（无需知道边际）。>0 = 游程长短悬殊（聚簇/混合态），<0 = 比几何
    分布更规整（交替倾向）。这是可在 W=20 上估计的持续性形态量。

    Args:
        b: 二值序列。
        min_runs: 最少游程数；不足则离散度不可估（返回 NaN）。

    Returns:
        ``n_runs``/``mean_run``/``max_run``/``run_cv``/``dispersion_excess``。
    """
    rl = run_lengths_binary(b)
    nr = int(rl.size)
    if nr < 2:
        return {"n_runs": nr, "mean_run": _NAN, "max_run": nr,
                "run_cv": _NAN, "dispersion_excess": _NAN}
    mean = float(rl.mean())
    out = {
        "n_runs": nr,
        "mean_run": mean,
        "max_run": int(rl.max()),
        "run_cv": float(rl.std(ddof=1) / mean) if mean > 0 else _NAN,
        "dispersion_excess": _NAN,
    }
    if nr >= int(min_runs) and mean > 0:
        var = float(rl.var(ddof=1))
        out["dispersion_excess"] = float(var / mean - (mean - 1.0))
    return out


def lag_excess(b: np.ndarray, max_lag: int = 5) -> dict[str, Any]:
    """滞后一致度**廓线** ``rho(l) = agree(l) - [p1^2+(1-p1)^2]``。

    i.i.d. 下 ``E[agree(l)] = p1^2+(1-p1)^2``，故 ``rho(l)`` 恒 0，且**与边际失衡
    无关**（这一点优于直接看 agree，后者在 p1≠0.5 时天然偏大）。只需 ``W-l`` 个
    样本对 ⇒ 在 W=20 上仍可估。

    Returns:
        ``lags``/``rho``（list，供落盘）/``rho_first``/``rho_absmax``/``rho_sum``。
    """
    arr = np.asarray(b).astype(np.int8).ravel()
    n = arr.size
    p1 = float(arr.mean()) if n else _NAN
    base = p1 * p1 + (1.0 - p1) ** 2 if n else _NAN
    lags: list[int] = []
    rho: list[float] = []
    for lag in range(1, int(max_lag) + 1):
        if n - lag < 2:
            break
        lags.append(lag)
        agree = float((arr[lag:] == arr[:-lag]).mean())
        rho.append(agree - base)
    arr_rho = np.asarray(rho, dtype=np.float64)
    finite = np.isfinite(arr_rho)
    return {
        "lags": lags,
        "rho": [float(x) for x in arr_rho],
        "rho_first": float(arr_rho[0]) if arr_rho.size else _NAN,
        "rho_absmax": float(np.abs(arr_rho[finite]).max()) if finite.any() else _NAN,
        "rho_sum": float(arr_rho[finite].sum()) if finite.any() else _NAN,
        "p1": p1,
    }


def cond_shape(b: np.ndarray, kmax: int = 8, min_events: int = 30) -> dict[str, Any]:
    """``C(k)`` 曲线的**形态**读数（长周期对照层；短切片上多数字段为 NaN）。

    ⛔ 先用 :func:`estimable_kmax` 判断该窗口能估到几阶，不要拿 NaN 当 0 用。
    """
    from src.core.adaptive.state_conditional import cond_curve  # 惰性导入，避免包间耦合

    arr = np.asarray(b).astype(np.int8).ravel()
    c, ev = cond_curve(arr, int(kmax))
    valid = np.isfinite(c) & (ev >= int(min_events))
    out: dict[str, Any] = {
        "n_valid_k": int(valid.sum()),
        "kmax_estimable": estimable_kmax(arr.size, kmax, min_events),
        "c": [None if not np.isfinite(x) else float(x) for x in c],
        "events": [int(x) for x in ev],
        "max_abs_dev": _NAN,
        "c1": _NAN,
        "curv_small": _NAN,
    }
    if not valid.any():
        return out
    dev = np.abs(c[valid] - 0.5)
    out["max_abs_dev"] = float(dev.max())
    out["c1"] = float(c[0]) if valid[0] else _NAN
    if valid.size >= 3 and valid[:3].all():
        out["curv_small"] = float(c[2] - 2.0 * c[1] + c[0])
    return out


# ---------------------------------------------------------------- 3. 切换形态


def switch_shape(b: np.ndarray, block: int = 10, min_blocks: int = 4) -> dict[str, float]:
    """切换频率的**时间形态**：子块切换数的离散度 ``od_index``。

    i.i.d. 下子块切换数 ``X_b ~ Binomial(block, p)`` ⇒ ``var = block*p*(1-p)``，
    故 ``od_index = var(X)/(block*p*(1-p)) = 1``。>1 = 切换成簇（时而密集时而停滞），
    <1 = 切换过于均匀。这是「切换频率本身的变化形态」，池化转移率对此完全不可见。

    Args:
        b: 二值序列。
        block: 子块长度。
        min_blocks: 最少子块数。

    Returns:
        ``n_blocks``/``switch_rate``/``od_index``/``block_min``/``block_max``。
    """
    arr = np.asarray(b).astype(np.int8).ravel()
    out: dict[str, float] = {"n_blocks": 0, "switch_rate": _NAN, "od_index": _NAN,
                             "block_min": _NAN, "block_max": _NAN, "block_span": _NAN}
    if arr.size < 2:
        return out
    d = (arr[1:] != arr[:-1]).astype(np.float64)
    blk = int(block)
    nb = d.size // blk if blk > 0 else 0
    out["switch_rate"] = float(d.mean())
    out["n_blocks"] = int(nb)
    if nb < int(min_blocks) or nb < 3:
        return out
    x = d[: nb * blk].reshape(nb, blk).sum(axis=1)
    p = float(d.mean())
    exp_var = blk * p * (1.0 - p)
    out["block_min"] = float(x.min())
    out["block_max"] = float(x.max())
    out["block_span"] = float(x.max() - x.min())
    if exp_var > 0:
        out["od_index"] = float(x.var(ddof=1) / exp_var)
    return out


# ---------------------------------------------------------------- 单切片 / 全量扫描


def slice_stats(digits: np.ndarray, n_digit: int = 10, block: int = 10,
                max_lag: int = 5, min_runs: int = 6, min_blocks: int = 4) -> dict[str, Any]:
    """一个切片内的全部形态读数（号码级 + 二值级）。

    Args:
        digits: 该切片的号码序列（0..n_digit-1 的整数数组）。
        n_digit: 号码基数（排列五为 10）。
        block / max_lag / min_runs / min_blocks: 见 :data:`DEFAULT_SHAPE_CFG`。

    Returns:
        扁平字典：``digits_shape`` 各键 + ``bin_shape``（二值级）各键。
    """
    arr = np.asarray(digits).astype(np.int64).ravel()
    counts = np.bincount(arr, minlength=int(n_digit))[: int(n_digit)]
    out: dict[str, Any] = {"n": int(arr.size), "digit": digit_shape(counts)}
    # 二值化：奇偶（parity）。⛔ 只做奇偶一条，理由：另外再挂一条 size 会引入
    # 「同一序列同一检验跑两遍」的多重比较，而本层只做形态描述、不裁决，
    # 二值侧取代表性的一条即可（若需 size 由调用方另建序列）。
    b = (arr % 2).astype(np.int8)
    out["parity"] = run_shape(b, min_runs=min_runs) | switch_shape(
        b, block=block, min_blocks=min_blocks) | {"lag": lag_excess(b, max_lag=max_lag)}
    out["parity"]["transition_rate"] = out["parity"]["switch_rate"]
    return out


def scan(digits: np.ndarray, window: int, n_digit: int = 10, **kw: Any) -> dict[str, Any]:
    """按**预注册切法**扫描整条序列，逐切片产出形态读数。

    Returns:
        ``{"window":W, "n_slices":S, "bounds":[...], "slices":[{...}], "dropped":k}``
    """
    arr = np.asarray(digits).astype(np.int64).ravel()
    bounds = slice_bounds(arr.size, window)
    slices = []
    for (s, e) in bounds:
        st = slice_stats(arr[s:e], n_digit=n_digit, **kw)
        st["start"] = int(s)
        st["end"] = int(e)
        slices.append(st)
    return {
        "window": int(window),
        "n_slices": len(bounds),
        "dropped": int(arr.size - (bounds[-1][1] if bounds else 0)),
        "slices": slices,
    }


# ---------------------------------------------------------------- 跨切片汇总


def summarize(values: np.ndarray) -> dict[str, float]:
    """跨切片汇总一个形态统计量的**分布**（而不是均值）。"""
    v = np.asarray([x for x in np.asarray(values, dtype=np.float64) if np.isfinite(x)])
    if v.size == 0:
        return {k: _NAN for k in ("n", "mean", "sd", "p10", "p50", "p90", "iqr", "vmin", "vmax")}
    p10, p50, p90 = np.percentile(v, [10, 50, 90])
    return {
        "n": int(v.size),
        "mean": float(v.mean()),
        "sd": float(v.std(ddof=1)) if v.size > 1 else _NAN,
        "p10": float(p10),
        "p50": float(p50),
        "p90": float(p90),
        "iqr": float(np.percentile(v, 75) - np.percentile(v, 25)),
        "vmin": float(v.min()),
        "vmax": float(v.max()),
    }


def collect(scan_result: dict[str, Any], path: tuple[str, ...]) -> np.ndarray:
    """从 :func:`scan` 结果中按路径取出某形态统计量的逐切片数组。

    Example:
        ``collect(res, ("digit", "tv"))`` / ``collect(res, ("parity", "od_index"))``
    """
    out = []
    for st in scan_result["slices"]:
        cur: Any = st
        ok = True
        for key in path:
            if isinstance(cur, dict) and key in cur:
                cur = cur[key]
            else:
                ok = False
                break
        out.append(float(cur) if ok and cur is not None else _NAN)
    return np.asarray(out, dtype=np.float64)


def ks_stat(a: np.ndarray, b: np.ndarray) -> float:
    """两样本 KS 统计量（不含 p 值；p 由整体仿真零分布给出）。"""
    x = np.sort(np.asarray([v for v in np.asarray(a, float) if np.isfinite(v)]))
    y = np.sort(np.asarray([v for v in np.asarray(b, float) if np.isfinite(v)]))
    if x.size == 0 or y.size == 0:
        return _NAN
    grid = np.concatenate([x, y])
    cdf_x = np.searchsorted(x, grid, side="right") / x.size
    cdf_y = np.searchsorted(y, grid, side="right") / y.size
    return float(np.abs(cdf_x - cdf_y).max())


def exceed_frac(values: np.ndarray, lo: float, hi: float) -> float:
    """越出 ``[lo, hi]`` 的切片比例（**双尾合并**，方向另由 ``dir_split`` 给出）。"""
    v = np.asarray(values, dtype=np.float64)
    v = v[np.isfinite(v)]
    if v.size == 0:
        return _NAN
    return float(((v < lo) | (v > hi)).mean())


def dir_split(values: np.ndarray, center: float) -> dict[str, float]:
    """越界方向的**分组**比例：高于/低于参考中心各占多少。

    形态分析必须看方向 —— 同一越界比例下「系统性偏高」与「对称散布」后果完全不同
    （前者是形态偏移，后者是方差偏大）。
    """
    v = np.asarray(values, dtype=np.float64)
    v = v[np.isfinite(v)]
    if v.size == 0:
        return {"frac_above": _NAN, "frac_below": _NAN}
    return {"frac_above": float((v > center).mean()),
            "frac_below": float((v < center).mean())}


# ---------------------------------------------------------------- 场景判定（描述性）


def scenario_label(
    *,
    digit_tv_exceed: float,
    digit_tv_exceed_null: float,
    run_disp_exceed: float,
    run_disp_exceed_null: float,
    od_exceed: float,
    od_exceed_null: float,
    sustained_slices: int,
    digit_tv_p: float = _NAN,
    run_disp_p: float = _NAN,
    od_p: float = _NAN,
    alpha: float = 0.05,
    tol: float = 1.5,
) -> dict[str, str]:
    """把形态读数映射为**应用场景**标签（描述性，不构成放行/否决）。

    判定原则（双条件，缺一不可）：
      ① 越界比例明显高于**同切法**零分布下的期望越界比例（``ratio > tol``）；
      ② 该比值的副本级 MC ``p < alpha``。
    ⛔ 只用比值不看 p 会把「190 个切片上的偶然偏高」当形态偏移；只用 p 不看比值
    会在零期望极小的统计量上（如 ``zeros``）被单点触发。
    ⛔ 不用固定百分比阈值 —— 越界比例的期望值本身随切法/窗口变化，必须与同切法
    零分布对比（这正是池化检验做不到的）。

    Args:
        digit_tv_exceed / digit_tv_exceed_null: 分布形态越界比例（真实/零期望）。
        run_disp_exceed / run_disp_exceed_null: 游程离散度越界比例（真实/零期望）。
        od_exceed / od_exceed_null: 切换聚簇度越界比例（真实/零期望）。
        sustained_slices: 同位置最长**连续**越界切片数。
        digit_tv_p / run_disp_p / od_p: 对应比值的副本级 MC p；NaN 表示不做 p 门槛。
        alpha: p 门槛。
        tol: 比值容忍倍数（形态等价带，预注册）。

    Returns:
        ``{"regime":..., "rationale":..., "action":...}``
    """
    def excess(obs: float, null: float, p: float) -> float:
        if not (math.isfinite(obs) and math.isfinite(null)) or null <= 0:
            return 1.0
        r = obs / null
        # 有 p 就用 p 卡：不显著一律按等价处理（ratio 回落到 1.0）
        if math.isfinite(p) and p >= alpha:
            return 1.0
        return r

    e_tv = excess(digit_tv_exceed, digit_tv_exceed_null, digit_tv_p)
    e_run = excess(run_disp_exceed, run_disp_exceed_null, run_disp_p)
    e_od = excess(od_exceed, od_exceed_null, od_p)
    worst = max(e_tv, e_run, e_od)
    if worst <= tol:
        return {
            "regime": "S0_NO_SHAPE",
            "rationale": (f"三类形态越界比例均未超同切法零期望的 {tol}x"
                          f"（tv {e_tv:.2f}x / run {e_run:.2f}x / od {e_od:.2f}x）"),
            "action": "均匀先验；不做局部加权；验收用全局窗口",
        }
    if e_tv >= worst and sustained_slices >= 2:
        return {
            "regime": "S2_SHAPE_SHIFT",
            "rationale": (f"分布形态越界为同切法零期望的 {e_tv:.2f}x 且连续 {sustained_slices} "
                          f"切片同向，超出抽样噪声"),
            "action": "只做前向验证（用切片 t 形态预测 t+1）；通过才可进影子加权层",
        }
    if e_tv >= worst:
        return {
            "regime": "S1_LOCAL_BURST",
            "rationale": f"分布形态越界为同切法零期望的 {e_tv:.2f}x 但未连续，属孤立切片",
            "action": "视为抽样噪声；不启用局部加权；仅记录备查",
        }
    if e_run >= e_od:
        return {
            "regime": "S2_RUN_SHAPE",
            "rationale": f"游程离散度形态越界为同切法零期望的 {e_run:.2f}x",
            "action": "前向验证游程形态是否可续；未过则维持均匀",
        }
    return {
        "regime": "S3_SWITCH_CLUSTER",
        "rationale": f"切换聚簇度越界为同切法零期望的 {e_od:.2f}x",
        "action": "验收窗口必须按 regime 分段，禁用全局转移率作验收值",
    }
