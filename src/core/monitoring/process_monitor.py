"""PL5 过程漂移监控核心模块。

定位（见 docs/direction_pivot_decision_20260921.md）：只读观察——输出
「开奖生成过程」的状态（输入数据审计 / 宏观统计量 SPC 控制图 / 每位置
数字均匀性 KL），输出「过程状态」而非号码预测；不接生产主链、不产生
任何自动决策。

设计约束：
- 纯函数、零副作用、零项目内耦合（不 import 本项目其他模块）
- 数值计算只依赖 numpy / 标准库
- 所有阈值均有合成 i.i.d. 标定依据，随机实验固定 seed 保证可复现
"""

from __future__ import annotations

import logging
import math
from typing import Any, Dict, List, Sequence, Tuple

import numpy as np

_LOGGER = logging.getLogger("PL5.src.core.monitoring.process_monitor")

# ---- 常量（数学事实 / 惯例参数） ---------------------------------------
POSITION_KEYS: Tuple[str, ...] = ("wan", "qian", "bai", "shi", "ge")
N_POSITIONS = 5
N_DIGITS = 10
DIGIT_MIN = 0
DIGIT_MAX = 9
UNIFORM_P = 1.0 / N_DIGITS  # 均匀先验/参照分布：每个数字 0.1（数学事实）
STAT_KEYS: Tuple[str, ...] = ("sum", "span", "odd_count", "ac_value")

# SPC 惯例参数：CUSUM k=0.5、h=5σ；EWMA λ=0.2、3σ 限
CUSUM_K = 0.5
CUSUM_H = 5.0
EWMA_LAM_DEFAULT = 0.2
EWMA_LIMIT_SIGMA = 3.0

DEFAULT_BASELINE_N = 5000
DEFAULT_WINDOW = 1000
DEFAULT_SEED = 20260921
DEFAULT_N_MC = 300  # 合成 i.i.d. 标定蒙特卡洛次数默认值（QA 复审后由 60/100 提高）

# ---- 多尺度局部漂移扫描（2026-09-21 客户质疑后补入）--------------------
# 方法论修正：长窗（W=1000）均匀性检验测的是「长期是否收敛到均匀」，而 i.i.d. 大数律保证
# 长期必收敛 —— 间歇性短窗漂移会被按 (重叠长度/W) 稀释，长窗 normal 不能推出「任意尺度无漂移」。
# 短窗漂移的正确检验是「多尺度局部卡方扫描 + 按尺度标定的扫描最大值零分布」，
# 且必须同时给出最小可检出效应（MDE），诚实声明不可检出区。
DEFAULT_SCALES: Tuple[int, ...] = (10, 20, 50, 100, 200, 500, 1000)
# ---- 双族设计（2026-09-22 复检后引入）-------------------------------------
# 客户要求观测窗下探到 10 期。复检（experiments/s1_exp5_scale_extension.py）实测：
#   * 方向成立 —— L=10 的漂移在 W>=50 的窗上被完全稀释（stat 72→25，判定 anomaly→ok），
#     只有 <=20 期的窗能看见，短窗确实提供了 W>=50 没有的观测能力。
#   * 但代价不可忽略 —— 扫描窗数从 640/位（W=50）暴涨到 3860/位（W=10），
#     族内 Bonferroni 的 K 由 5 增到 7，实测族系假阳率由 13.3% 抬到 23.3%，
#     且 W=10 的 anomaly 阈值 p99 已顶到零分布 MC 的最大观测值（近似死门），
#     MDE eps=0.84 —— 需「10 期里 9 期同一数字」才判 anomaly。
# 结论：小窗**保留为观测通道，但不进判定族**。判定族维持原 K=5 的已校准口径，
# 小窗独立标定（K=2）且只报告、不产生 flag、不影响 process_status。
DEFAULT_DECISION_SCALES: Tuple[int, ...] = (50, 100, 200, 500, 1000)
DEFAULT_REPORT_ONLY_SCALES: Tuple[int, ...] = (10, 20)
DEFAULT_STEP_FRAC = 4  # 扫描步长 = max(1, W // 4)
DEFAULT_N_MC_SCAN = 400  # 扫描族尾部（Bonferroni 后 ~99 分位）分位估计需要更多样本
MDE_TARGET_POWER = 0.8
# MDE 搜索网格上限：p(digit) = 0.1 + eps <= 1.0 的物理上界。
# 原上限 0.45 会让 10/20 期窗误报「不可检出」（实测 W=10 需 eps=0.84）。
MDE_EPS_MAX = 0.90

# 族内多重比较校正（2026-09-21 补入）：同一族内 K 个并列检验若各自用 α=0.05，
# 族系误报率为 1-(1-α)^K —— 实测 4 尺度扫描在纯 零假设参照下 20 次跑触发 11 次 watch（55%），
# 不可用作运行期判据。故族内一律 Bonferroni：watch α/K、anomaly α'/K。
FAMILY_ALPHA_WATCH = 0.05
FAMILY_ALPHA_ANOMALY = 0.01


def _family_percentiles(k: int) -> Tuple[float, float]:
    """K 个并列检验的族内 Bonferroni 分位（百分数制）：(watch, anomaly)。"""
    k = max(1, int(k))
    return (
        100.0 * (1.0 - FAMILY_ALPHA_WATCH / k),
        100.0 * (1.0 - FAMILY_ALPHA_ANOMALY / k),
    )

REQUIRED_FIELDS: Tuple[str, ...] = ("period", "date", "digits", "sales", "winners", "pool")

__all__ = [
    "POSITION_KEYS",
    "STAT_KEYS",
    "load_history",
    "compute_derived_stats",
    "derived_stats_matrix",
    "cusum_alarms",
    "ewma_alarms",
    "dirichlet_kl_series",
    "calibrate_kl_thresholds",
    "calibrate_kl_max_null",
    "audit_input_data",
    "run_process_monitor",
    "chi2_scan_max",
    "calibrate_scan_null",
    "local_scan_section",
    "min_detectable_effect",
]


# ---- 数据加载与校验 ----------------------------------------------------
def load_history(path: str) -> List[Dict[str, Any]]:
    """解析 pl5_history.txt，返回结构化记录列表。

    每行 10 个空格分隔字段：期号 日期 万 千 百 十 个 销售额 中奖注数 奖池。

    校验（失败抛 ValueError，绝不静默）：
    - 字段数必须为 10；日期格式 YYYY-MM-DD
    - 数字必须为 0-9 的整数，且恰好 5 个
    - 销售额/中奖注数/奖池必须为非负整数
    - 期号必须严格递增（含重复或回退即报错）

    :param path: 历史文件路径
    :return: 记录列表，每条含 period/date/digits/sales/winners/pool
    """
    records: List[Dict[str, Any]] = []
    prev_period: int = -1
    with open(path, "r", encoding="utf-8") as fh:
        for lineno, raw in enumerate(fh, start=1):
            line = raw.strip()
            if not line:
                continue
            tokens = line.split()
            if len(tokens) != 10:
                raise ValueError(
                    "第 %d 行字段数应为 10，实际 %d: %r" % (lineno, len(tokens), line[:80])
                )
            try:
                period = int(tokens[0])
                date = tokens[1]
                digits = [int(t) for t in tokens[2:7]]
                sales = int(tokens[7])
                winners = int(tokens[8])
                pool = int(tokens[9])
            except ValueError as e:
                raise ValueError("第 %d 行数值解析失败: %r (%s)" % (lineno, line[:80], e)) from e
            if len(date) != 10 or date[4] != "-" or date[7] != "-":
                raise ValueError("第 %d 行日期格式应为 YYYY-MM-DD: %r" % (lineno, date))
            for d in digits:
                if d < DIGIT_MIN or d > DIGIT_MAX:
                    raise ValueError("第 %d 行数字越界(须 0-9): %r" % (lineno, digits))
            if sales < 0 or winners < 0 or pool < 0:
                raise ValueError("第 %d 行销售额/注数/奖池出现负数: %r" % (lineno, line[:80]))
            if period <= prev_period:
                raise ValueError(
                    "第 %d 行期号未严格递增: %d 之后出现 %d" % (lineno, prev_period, period)
                )
            prev_period = period
            records.append(
                {
                    "period": period,
                    "date": date,
                    "digits": digits,
                    "sales": sales,
                    "winners": winners,
                    "pool": pool,
                }
            )
    if not records:
        raise ValueError("历史文件为空: %s" % path)
    return records


# ---- 衍生统计量 --------------------------------------------------------
def compute_derived_stats(digits: Sequence[int]) -> Dict[str, float]:
    """计算单期 5 位号码的 4 个宏观衍生统计量。

    - sum: 和值（5 位之和）
    - span: 跨度（max - min）
    - odd_count: 奇数个数
    - ac_value: AC 值（5 个数两两绝对差的去重个数，含差为 0 的情形）

    :param digits: 长度 5 的数字序列（0-9）
    :return: {"sum","span","odd_count","ac_value"}（均为 float）
    """
    arr = np.asarray(list(digits), dtype=int)
    if arr.shape != (N_POSITIONS,):
        raise ValueError("digits 应为长度 5 的序列，实际 shape=%r" % (arr.shape,))
    for d in arr:
        if d < DIGIT_MIN or d > DIGIT_MAX:
            raise ValueError("数字越界(须 0-9): %r" % (list(arr),))
    pairs = [(i, j) for i in range(N_POSITIONS) for j in range(i + 1, N_POSITIONS)]
    diffs = {abs(int(arr[i]) - int(arr[j])) for i, j in pairs}
    return {
        "sum": float(arr.sum()),
        "span": float(int(arr.max()) - int(arr.min())),
        "odd_count": float(int((arr % 2 == 1).sum())),
        "ac_value": float(len(diffs)),
    }


def derived_stats_matrix(digits_matrix: np.ndarray) -> Dict[str, np.ndarray]:
    """对 (n,5) 数字矩阵批量计算 4 个衍生统计量，返回每统计量长度 n 的数组。"""
    d = np.asarray(digits_matrix, dtype=int)
    if d.ndim != 2 or d.shape[1] != N_POSITIONS:
        raise ValueError("digits_matrix 应为 shape (n,5)，实际 %r" % (d.shape,))
    if d.shape[0] == 0:
        raise ValueError("digits_matrix 为空")
    if int(d.min()) < DIGIT_MIN or int(d.max()) > DIGIT_MAX:
        raise ValueError("数字越界(须 0-9)")
    sums = d.sum(axis=1).astype(float)
    spans = (d.max(axis=1) - d.min(axis=1)).astype(float)
    odds = (d % 2 == 1).sum(axis=1).astype(float)
    # AC 值向量化：10 个两两绝对差排序后数「相邻不同值」次数 +1
    diff_mat = np.abs(d[:, :, None] - d[:, None, :])  # (n,5,5)
    iu_rows, iu_cols = np.triu_indices(N_POSITIONS, k=1)
    pair_diffs = np.sort(diff_mat[:, iu_rows, iu_cols], axis=1)  # (n,10)
    acs = (1.0 + (pair_diffs[:, 1:] != pair_diffs[:, :-1]).sum(axis=1)).astype(float)
    return {"sum": sums, "span": spans, "odd_count": odds, "ac_value": acs}


# ---- SPC 控制图 --------------------------------------------------------
def cusum_alarms(
    series: Sequence[float],
    baseline_n: int = DEFAULT_BASELINE_N,
    k: float = CUSUM_K,
    h: float = CUSUM_H,
) -> List[int]:
    """标准化单侧 CUSUM 控制图，返回告警（上穿 h 的回合起点）索引。

    前 baseline_n 个点估均值/方差作基线；此后逐点前向评估。
    标准化 z_i=(x_i-mu)/sigma；d_i=z_i-k；C_i=max(0, C_{i-1}+d_i)。
    用前缀和 + 前缀最小值向量化实现（C_i = P_i - min_{j<=i} P_j）。

    :param series: 数值序列
    :param baseline_n: 基线期数
    :param k: 容许偏移（σ 单位，惯例 0.5）
    :param h: 决策限（σ 单位，惯例 5σ）
    :return: 告警回合起点索引列表（仅索引 >= baseline_n）
    """
    arr = np.asarray(series, dtype=float)
    if arr.ndim != 1 or arr.size == 0:
        raise ValueError("series 应为非空一维序列")
    if baseline_n <= 0 or baseline_n >= arr.size:
        _LOGGER.warning(
            "cusum_alarms: baseline_n=%s 不在 (0, %s) 区间，返回空告警", baseline_n, arr.size
        )
        return []
    base = arr[:baseline_n]
    mu = float(base.mean())
    sigma = float(base.std(ddof=1))
    if sigma <= 0.0 or not math.isfinite(sigma):
        _LOGGER.warning("cusum_alarms: 基线标准差为 0/非有限，无法标准化，返回空告警")
        return []
    z = (arr - mu) / sigma
    prefix = np.cumsum(z - k)
    running_min = np.minimum.accumulate(np.concatenate(([0.0], prefix)))[:-1]
    c_pos = prefix - running_min
    # 向量化收集告警回合起点：评估区内 C 上穿 h（前一点 <= h）
    eval_c = c_pos[baseline_n:]
    prev_c = np.concatenate(([0.0], eval_c[:-1]))
    starts_mask = (eval_c > h) & (prev_c <= h)
    return [int(i) for i in np.nonzero(starts_mask)[0] + baseline_n]


def _ewma_z(scores: np.ndarray, lam: float) -> np.ndarray:
    """向量化计算 EWMA 递推 z_i = lam*s_i + (1-lam)*z_{i-1}，z_0=0。

    分块实现：块长限制使 (1-lam)^(-块长) 不溢出 float64，块内用负指数
    累加一次算出整块 z（数值误差 O(1e-15)，与逐点递推等价）。
    """
    w = 1.0 - lam
    n = scores.size
    z = np.empty(n, dtype=float)
    # 块长上界：chunk * ln(1/w) < 600，保证 w^(-chunk) ~ e^600 内不溢出
    chunk = max(16, int(600.0 / math.log(1.0 / w)))
    z_prev = 0.0
    start = 0
    while start < n:
        end = min(start + chunk, n)
        t = np.arange(1, end - start + 1, dtype=float)
        wt = w ** t
        # z_{start+t} = w^t * z_prev + lam * w^t * Σ_{u=1..t} w^(-u) * s_{start+u}
        weighted = scores[start:end] * (w ** (-t))
        z[start:end] = wt * z_prev + lam * wt * np.cumsum(weighted)
        z_prev = float(z[end - 1])
        start = end
    return z


def ewma_alarms(
    series: Sequence[float],
    baseline_n: int = DEFAULT_BASELINE_N,
    lam: float = EWMA_LAM_DEFAULT,
    n_sigma: float = EWMA_LIMIT_SIGMA,
) -> List[int]:
    """EWMA 控制图（λ=0.2、3σ 时变异限），返回告警回合起点索引。

    标准化观测 s_i=(x_i-mu)/sigma（基线 mu/sigma）；
    z_i = lam*s_i + (1-lam)*z_{i-1}，z_0=0；
    第 i 点限值 = n_sigma*sqrt(lam/(2-lam)*(1-(1-lam)^(2(i+1))))。

    :return: 告警回合起点索引列表（仅索引 >= baseline_n）
    """
    arr = np.asarray(series, dtype=float)
    if arr.ndim != 1 or arr.size == 0:
        raise ValueError("series 应为非空一维序列")
    if not (0.0 < lam < 1.0):
        raise ValueError("lam 应在 (0,1) 内，实际 %r" % (lam,))
    if baseline_n <= 0 or baseline_n >= arr.size:
        _LOGGER.warning(
            "ewma_alarms: baseline_n=%s 不在 (0, %s) 区间，返回空告警", baseline_n, arr.size
        )
        return []
    base = arr[:baseline_n]
    mu = float(base.mean())
    sigma = float(base.std(ddof=1))
    if sigma <= 0.0 or not math.isfinite(sigma):
        _LOGGER.warning("ewma_alarms: 基线标准差为 0/非有限，无法标准化，返回空告警")
        return []
    s = (arr - mu) / sigma
    z = _ewma_z(s, lam)
    idx = np.arange(arr.size, dtype=float)
    limits = n_sigma * np.sqrt(
        lam / (2.0 - lam) * (1.0 - (1.0 - lam) ** (2.0 * (idx + 1.0)))
    )
    is_alarm = np.abs(z) > limits
    alarm_mask = np.zeros(arr.size, dtype=bool)
    alarm_mask[baseline_n:] = is_alarm[baseline_n:]
    starts_mask = alarm_mask & ~np.concatenate(([False], alarm_mask[:-1]))
    return [int(i) for i in np.nonzero(starts_mask)[0]]


# ---- 贝叶斯均匀性（Dirichlet 后验 KL） ----------------------------------
def dirichlet_kl_series(
    digits_seq: Sequence[int], window: int = DEFAULT_WINDOW
) -> List[float]:
    """单位置数字序列的滑窗 Dirichlet 后验均值 KL(后验均值‖均匀 0.1) 时间序列。

    先验 Dir(1,...,1)；窗口内计数 count_i，后验均值 p_i=(count_i+1)/(window+10)；
    KL = sum_i p_i * ln(p_i / 0.1)。窗口步长 1。

    :param digits_seq: 一维数字序列（0-9），单个位置
    :param window: 滑窗长度
    :return: KL 值列表，长度 n-window+1；第 t 个值对应窗口 [t, t+window)
    """
    arr = np.asarray(list(digits_seq), dtype=int)
    if arr.ndim != 1 or arr.size == 0:
        raise ValueError("digits_seq 应为非空一维序列")
    if int(arr.min()) < DIGIT_MIN or int(arr.max()) > DIGIT_MAX:
        raise ValueError("数字越界(须 0-9): min=%d max=%d" % (int(arr.min()), int(arr.max())))
    if window <= 0 or window > arr.size:
        raise ValueError("window=%s 应在 (0, %d] 内" % (window, arr.size))
    onehot = np.zeros((arr.size, N_DIGITS), dtype=float)
    onehot[np.arange(arr.size), arr] = 1.0
    cum = np.vstack([np.zeros((1, N_DIGITS)), np.cumsum(onehot, axis=0)])
    counts = cum[window:] - cum[:-window]  # (n-window+1, 10)
    posterior_mean = (counts + 1.0) / (window + N_DIGITS)
    kl = np.sum(posterior_mean * np.log(posterior_mean / UNIFORM_P), axis=1)
    return [float(v) for v in kl]


def calibrate_kl_thresholds(
    seq_len: int,
    window: int,
    n_mc: int = DEFAULT_N_MC,
    seed: int = DEFAULT_SEED,
) -> Dict[str, float]:
    """用合成 i.i.d. 序列标定 KL 序列的 95/99 分位阈值。

    在 i.i.d. 均匀假设下 5 个位置同分布，故阈值按合成序列池化标定，
    对所有位置通用。固定 seed 保证可复现。

    :param seq_len: 目标序列长度（与真实历史等长）
    :param window: 滑窗长度
    :param n_mc: 蒙特卡洛次数
    :return: {"p95","p99","mean","std","n_samples","n_mc"}
    """
    if seq_len < window:
        raise ValueError("seq_len=%d 小于 window=%d" % (seq_len, window))
    if n_mc <= 0:
        raise ValueError("n_mc 必须为正整数")
    rng = np.random.default_rng(seed)
    pooled: List[float] = []
    for _ in range(n_mc):
        syn = rng.integers(DIGIT_MIN, DIGIT_MAX + 1, size=seq_len)
        pooled.extend(dirichlet_kl_series(syn, window))
    arr = np.asarray(pooled, dtype=float)
    return {
        "p95": float(np.percentile(arr, 95)),
        "p99": float(np.percentile(arr, 99)),
        "mean": float(arr.mean()),
        "std": float(arr.std(ddof=1)),
        "n_samples": int(arr.size),
        "n_mc": int(n_mc),
    }


def _kl_matrix(digits_matrix: np.ndarray, window: int) -> np.ndarray:
    """(n,k) 数字矩阵（k>=1 个位置）→ 每位置滑窗 KL 序列矩阵 (n-window+1, k)。

    内部函数：一次性对所有位置做 cumsum 滑窗计数（O(n×k×10)），供批量标定
    与单位置参照序列复用。
    """
    d = np.asarray(digits_matrix, dtype=int)
    if d.ndim != 2 or d.shape[1] < 1 or d.shape[0] == 0:
        raise ValueError("digits_matrix 应为 shape (n,k) 且 k>=1、非空，实际 %r" % (d.shape,))
    if window <= 0 or window > d.shape[0]:
        raise ValueError("window=%s 应在 (0, %d] 内" % (window, d.shape[0]))
    n = d.shape[0]
    k = d.shape[1]
    onehot = np.zeros((n, k, N_DIGITS), dtype=float)
    onehot[np.arange(n)[:, None], np.arange(k)[None, :], d] = 1.0
    cum = np.concatenate(
        [np.zeros((1, k, N_DIGITS)), np.cumsum(onehot, axis=0)], axis=0
    )
    counts = cum[window:] - cum[:-window]  # (m, 5, 10)
    posterior_mean = (counts + 1.0) / (window + N_DIGITS)
    return np.sum(posterior_mean * np.log(posterior_mean / UNIFORM_P), axis=2)


def calibrate_kl_max_null(
    seq_len: int,
    window: int,
    n_mc: int = DEFAULT_N_MC,
    seed: int = DEFAULT_SEED,
    pct_watch: float = 95.0,
    pct_anomaly: float = 99.0,
) -> Dict[str, float]:
    """标定 null（i.i.d. 均匀）下整序列 kl_max（每位置最大 KL 值）的分布。

    判定主据统计量：kl_max = max(整条 KL 序列)。每次 MC 生成
    (seq_len,5) i.i.d. 数字矩阵，对 5 个位置分别取 KL 序列最大值；
    零假设参照下 5 位置同分布，池化 n_mc×5 个 kl_max 作为每个位置通用的
    null 分布。判定：kl_max >= 分位(pct_anomaly) → anomaly；
    >= 分位(pct_watch) → watch。分位默认 95/99，族内多重比较时由
    _family_percentiles(K) 收紧后传入（Bonferroni）。

    :return: {"mean","std","p95","p99","max","n_samples","n_mc"}
    """
    if seq_len < window:
        raise ValueError("seq_len=%d 小于 window=%d" % (seq_len, window))
    if n_mc <= 0:
        raise ValueError("n_mc 必须为正整数")
    rng = np.random.default_rng(seed)
    pooled: List[float] = []
    for _ in range(n_mc):
        syn = rng.integers(DIGIT_MIN, DIGIT_MAX + 1, size=(seq_len, N_POSITIONS))
        kl_mat = _kl_matrix(syn, window)
        pooled.extend(float(v) for v in kl_mat.max(axis=0))
    arr = np.asarray(pooled, dtype=float)
    return {
        "mean": float(arr.mean()),
        "std": float(arr.std(ddof=1)),
        "p95": float(np.percentile(arr, pct_watch)),
        "p99": float(np.percentile(arr, pct_anomaly)),
        "pct_watch": float(pct_watch),
        "pct_anomaly": float(pct_anomaly),
        "max": float(arr.max()),
        "n_samples": int(arr.size),
        "n_mc": int(n_mc),
    }


# ---- 输入数据审计 ------------------------------------------------------
def audit_input_data(records: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    """审计开奖记录输入质量：缺口 / 重复期 / 数字越界 / 必填字段缺失。

    期号连续性规则：q == p+1，或跨年（q 的年段 == p 的年段+1 且 q 序号为 1）。

    :return: 结构化审计结果（含 is_clean 总体布尔）
    """
    missing: List[Dict[str, Any]] = []
    digit_violations: List[Dict[str, Any]] = []
    period_counter: Dict[int, int] = {}
    for idx, rec in enumerate(records):
        absent = [f for f in REQUIRED_FIELDS if f not in rec or rec[f] is None]
        if absent:
            missing.append({"index": idx, "period": rec.get("period"), "missing": absent})
            continue
        digits = rec["digits"]
        if (
            not isinstance(digits, (list, tuple))
            or len(digits) != N_POSITIONS
            or any(not isinstance(d, int) or d < DIGIT_MIN or d > DIGIT_MAX for d in digits)
        ):
            digit_violations.append({"index": idx, "period": rec["period"], "digits": digits})
        period_counter[int(rec["period"])] = period_counter.get(int(rec["period"]), 0) + 1

    duplicates = [
        {"period": p, "count": c} for p, c in sorted(period_counter.items()) if c > 1
    ]

    gaps: List[Dict[str, Any]] = []
    sorted_periods = sorted(period_counter.keys())
    for prev_p, cur_p in zip(sorted_periods[:-1], sorted_periods[1:]):
        is_consecutive = cur_p == prev_p + 1
        is_year_rollover = (cur_p // 1000 == prev_p // 1000 + 1) and (cur_p % 1000 == 1)
        if not (is_consecutive or is_year_rollover):
            same_year = cur_p // 1000 == prev_p // 1000
            gaps.append(
                {
                    "after_period": prev_p,
                    "before_period": cur_p,
                    "missing_estimate": (cur_p - prev_p - 1) if same_year else None,
                }
            )

    is_clean = not (gaps or duplicates or digit_violations or missing)
    return {
        "n_records": len(records),
        "n_gaps": len(gaps),
        "gaps": gaps,
        "n_duplicates": len(duplicates),
        "duplicates": duplicates,
        "n_digit_violations": len(digit_violations),
        "digit_violations": digit_violations,
        "n_missing_fields": len(missing),
        "missing_fields": missing,
        "is_clean": is_clean,
    }


# ---- 汇总监控入口 ------------------------------------------------------
def _consecutive_ranges(indices: np.ndarray) -> List[Tuple[int, int]]:
    """把升序索引数组折叠为连续区间 [(start, end), ...]（含端点）。"""
    if indices.size == 0:
        return []
    ranges: List[Tuple[int, int]] = []
    start = int(indices[0])
    prev = start
    for v in indices[1:]:
        v = int(v)
        if v == prev + 1:
            prev = v
        else:
            ranges.append((start, prev))
            start = v
            prev = v
    ranges.append((start, prev))
    return ranges


def _verdict_from_quantiles(value: float, p95: float, p99: float) -> str:
    """统一判定规则（先于真实数据固定的常数）：
    值 >= null p99 → anomaly；>= null p95 → watch；否则 ok。"""
    if value >= p99:
        return "anomaly"
    if value >= p95:
        return "watch"
    return "ok"


def run_process_monitor(
    history: Sequence[Dict[str, Any]],
    baseline_n: int = DEFAULT_BASELINE_N,
    window: int = DEFAULT_WINDOW,
    n_mc_spc: int = DEFAULT_N_MC,
    n_mc_kl: int = DEFAULT_N_MC,
    n_mc_scan: int = DEFAULT_N_MC_SCAN,
    scales: Sequence[int] = DEFAULT_SCALES,
    seed: int = DEFAULT_SEED,
) -> Dict[str, Any]:
    """过程监控汇总入口：数据审计 + SPC 控制图 + KL 均匀性 + 多尺度局部扫描 + 总体结论。

    全部只读计算；合成标定固定 seed，结果可复现。每项结论均带状态标注。

    判定规则（先于真实数据固定，见 QA 复审记录）：
    - 数据审计：任一缺口/重复/越界/缺字段 → anomaly（硬事实）
    - SPC：统计量×检测器的告警回合数对 null（合成 i.i.d.）回合数分布判定，
      >= null p95 → watch、>= null p99 → anomaly
    - KL：每位置整序列 kl_max 对 null kl_max 分布判定，同上规则；
      超阈窗口计数仅作报告明细（step=1 重叠滑窗下该计数天然重尾，
      不再作判定主据）
    - 总判定：任一 anomaly → anomaly；否则任一 watch → watch；否则 normal

    :param history: load_history 产出的记录列表
    :param baseline_n: SPC 基线期数（惯例 5000）
    :param window: KL 滑窗长度（惯例 1000）
    :param n_mc_spc: SPC null 标定蒙特卡洛次数（默认 300）
    :param n_mc_kl: KL null 标定蒙特卡洛次数（默认 300）
    :param seed: 随机种子
    :return: 汇总 dict（JSON 可序列化），含 process_status: normal/watch/anomaly
    """
    if not history:
        raise ValueError("history 为空")
    n = len(history)
    if n <= baseline_n or n <= window:
        raise ValueError(
            "history 长度 %d 须大于 baseline_n=%d 且大于 window=%d" % (n, baseline_n, window)
        )
    periods = [int(r["period"]) for r in history]
    digits_matrix = np.asarray([list(r["digits"]) for r in history], dtype=int)

    # 1) 数据审计：任何缺口/重复/越界/缺字段均为硬事实 → 直接 anomaly
    audit = audit_input_data(history)
    n_violations = (
        audit["n_gaps"]
        + audit["n_duplicates"]
        + audit["n_digit_violations"]
        + audit["n_missing_fields"]
    )
    audit_verdict = "anomaly" if n_violations > 0 else "ok"
    audit_section: Dict[str, Any] = dict(audit)
    audit_section["verdict"] = audit_verdict
    audit_section["status_tag"] = "已验证（直接核对记录字段与期号序列）"
    audit_section["conclusion"] = (
        "记录 %d 期（%d-%d），缺口 %d、重复 %d、越界 %d、缺字段 %d。"
        % (
            n,
            periods[0],
            periods[-1],
            audit["n_gaps"],
            audit["n_duplicates"],
            audit["n_digit_violations"],
            audit["n_missing_fields"],
        )
    )

    # 数字越界/缺字段时无法计算衍生统计量：按硬事实直接返回 anomaly（短路）
    if audit["n_digit_violations"] > 0 or audit["n_missing_fields"] > 0:
        notes = [
            "数学事实：号码 i.i.d. 假设下随机 top-1 命中率=10%，EV 盈亏平衡门槛=每位置 top-1 11.5%（q^5>=2/100000），随机 top-8=80%，单注期望=-1 元",
            "本模块输出过程状态，不预测号码；退出码/状态仅供人工判读，不接任何自动决策门",
            "判定判据（先于真实数据固定）：数据审计硬事实→anomaly；SPC 告警回合数、每位置 kl_max、每尺度局部扫描最大值均对合成 i.i.d. null 分布按族内 Bonferroni 校正分位判定（watch α/K、anomaly α'/K；K=SPC 8、KL 5、扫描=尺度数；α=0.05、α'=0.01）；n_mc 默认 300（扫描 200），seed=%d" % DEFAULT_SEED,
            "状态标注：数据审计与控制图计算为已验证（真实数据回测）；均匀 i.i.d. 合成标定为近似参照（待验证：真实过程是否严格 i.i.d.）",
        ]
        return {
            "n_records": int(n),
            "period_range": [periods[0], periods[-1]],
            "params": {
                "baseline_n": int(baseline_n),
                "window": int(window),
                "n_mc_spc": int(n_mc_spc),
                "n_mc_kl": int(n_mc_kl),
                "seed": int(seed),
            },
            "data_audit": audit_section,
            "spc_charts": {
                "skipped": True,
                "_flags": ["anomaly"],
                "reason": "存在数字越界/必填字段缺失，衍生统计量不可计算",
                "status_tag": "已验证（数据审计硬事实短路）",
            },
            "uniformity_kl": {
                "skipped": True,
                "_flags": ["anomaly"],
                "reason": "存在数字越界/必填字段缺失，KL 序列不可计算",
                "status_tag": "已验证（数据审计硬事实短路）",
            },
            "process_status": "anomaly",
            "overall_conclusion": "数据审计发现硬性违规（数字越界/必填字段缺失），过程状态直接判为异常；SPC/KL 计算已跳过",
            "notes": notes,
        }

    # 2) SPC 控制图（真实序列 + 合成 i.i.d. 误报标定）
    real_series = derived_stats_matrix(digits_matrix)
    real_alarms = {
        stat: {
            "cusum": cusum_alarms(real_series[stat], baseline_n),
            "ewma": ewma_alarms(real_series[stat], baseline_n),
        }
        for stat in STAT_KEYS
    }
    rng_spc = np.random.default_rng(seed)
    syn_spc: Dict[str, Dict[str, List[int]]] = {
        stat: {"cusum": [], "ewma": []} for stat in STAT_KEYS
    }
    for _ in range(n_mc_spc):
        syn_mat = rng_spc.integers(DIGIT_MIN, DIGIT_MAX + 1, size=(n, N_POSITIONS))
        syn_series = derived_stats_matrix(syn_mat)
        for stat in STAT_KEYS:
            syn_spc[stat]["cusum"].append(len(cusum_alarms(syn_series[stat], baseline_n)))
            syn_spc[stat]["ewma"].append(len(ewma_alarms(syn_series[stat], baseline_n)))

    spc_family_k = len(STAT_KEYS) * 2  # 统计量×检测器并列检验数（8）
    pct_watch_spc, pct_anomaly_spc = _family_percentiles(spc_family_k)
    spc_section: Dict[str, Any] = {"_flags": [], "family_k": spc_family_k}
    for stat in STAT_KEYS:
        spc_section[stat] = {}
        for method in ("cusum", "ewma"):
            syn_arr = np.asarray(syn_spc[stat][method], dtype=float)
            real_idx = real_alarms[stat][method]
            real_episodes = int(len(real_idx))
            syn_p95 = float(np.percentile(syn_arr, pct_watch_spc))
            syn_p99 = float(np.percentile(syn_arr, pct_anomaly_spc))
            verdict = _verdict_from_quantiles(float(real_episodes), syn_p95, syn_p99)
            if verdict != "ok":
                spc_section["_flags"].append(verdict)
            spc_section[stat][method] = {
                "real_episodes": real_episodes,
                "alarm_periods": [periods[i] for i in real_idx[:20]],
                "syn_mean": float(syn_arr.mean()),
                "syn_std": float(syn_arr.std(ddof=1)) if syn_arr.size > 1 else 0.0,
                "syn_p95": syn_p95,
                "syn_p99": syn_p99,
                "syn_max": float(syn_arr.max()),
                "verdict": verdict,
                "params": {
                    "baseline_n": int(baseline_n),
                    "cusum": {"k": CUSUM_K, "h": CUSUM_H},
                    "ewma": {"lam": EWMA_LAM_DEFAULT, "n_sigma": EWMA_LIMIT_SIGMA},
                    "n_mc": int(n_mc_spc),
                    "seed": int(seed),
                },
            }
    spc_section["status_tag"] = (
        "已验证（真实序列回测 + 合成 i.i.d. 固定 seed 蒙特卡洛 null 标定；"
        "判定：告警回合数 >= null p95 → watch、>= null p99 → anomaly）"
    )

    # 3) 每位置 KL 均匀性
    # 判定主据：每位置整序列 kl_max 对 null kl_max 分布（分位数规则）；
    # 超阈窗口计数与期号区间仅作明细（step=1 重叠滑窗下窗口计数天然重尾）
    kl_matrix = _kl_matrix(digits_matrix, window)  # (n_windows, 5)
    thresholds = calibrate_kl_thresholds(n, window, n_mc=n_mc_kl, seed=seed + 1)
    pct_watch_kl, pct_anomaly_kl = _family_percentiles(len(POSITION_KEYS))  # K=5 位置
    kl_max_null = calibrate_kl_max_null(
        n,
        window,
        n_mc=n_mc_kl,
        seed=seed + 3,
        pct_watch=pct_watch_kl,
        pct_anomaly=pct_anomaly_kl,
    )
    # 参照明细：合成 i.i.d. 每序列超 p99 窗口数分布（不再作判定主据）
    rng_kl = np.random.default_rng(seed + 2)
    syn_over99: List[int] = []
    for _ in range(n_mc_kl):
        syn_digits = rng_kl.integers(DIGIT_MIN, DIGIT_MAX + 1, size=n)
        kl_syn = _kl_matrix(syn_digits[:, None], window)[:, 0]
        syn_over99.append(int(np.sum(kl_syn > thresholds["p99"])))
    syn_over_arr = np.asarray(syn_over99, dtype=float)

    kl_section: Dict[str, Any] = {
        "thresholds": thresholds,
        "kl_max_null": kl_max_null,
    }
    kl_flags: List[str] = []
    for pos_idx, pos_key in enumerate(POSITION_KEYS):
        kl = kl_matrix[:, pos_idx]
        kl_max = float(kl.max())
        verdict = _verdict_from_quantiles(
            kl_max, kl_max_null["p95"], kl_max_null["p99"]
        )
        if verdict != "ok":
            kl_flags.append(verdict)
        over99_idx = np.nonzero(kl > thresholds["p99"])[0]
        over95_idx = np.nonzero(kl > thresholds["p95"])[0]
        over99_ranges = [
            {"start_period": periods[s + window - 1], "end_period": periods[e + window - 1]}
            for s, e in _consecutive_ranges(over99_idx)
        ]
        kl_section[pos_key] = {
            "n_windows": int(kl.size),
            "kl_mean": float(kl.mean()),
            "kl_max": kl_max,
            "kl_max_null_p95": float(kl_max_null["p95"]),
            "kl_max_null_p99": float(kl_max_null["p99"]),
            "n_over_p95": int(over95_idx.size),
            "n_over_p99": int(over99_idx.size),
            "syn_over99_mean": float(syn_over_arr.mean()),
            "syn_over99_max": float(syn_over_arr.max()),
            "over_p99_ranges": over99_ranges[:20],
            "verdict": verdict,
        }
    kl_section["_flags"] = kl_flags
    kl_section["status_tag"] = (
        "已验证（Dirichlet(1,...,1) 后验滑窗 KL；判定主据=整序列 kl_max 对 "
        "合成 i.i.d. null kl_max 分布（n_mc=%d）：>= p95 → watch、>= p99 → anomaly；"
        "窗口计数为明细）" % int(n_mc_kl)
    )

    # 3.5) 多尺度局部漂移扫描（短窗漂移的正确检验；长窗 KL 对短漂移功效≈0）
    scan_section = local_scan_section(digits_matrix, scales=scales, n_mc=n_mc_scan, seed=seed)
    scan_section["status_tag"] = (
        "已验证（多尺度局部卡方扫描，零分布按尺度用合成 i.i.d. 扫描最大值标定，n_mc=%d；"
        ">=p95→watch、>=p99→anomaly；MDE 列给出 80%% 功效所需最小漂移强度）" % int(n_mc_scan)
    )
    scan_section["method_note"] = (
        "长窗（W=1000）均匀性测的是「长期是否收敛到均匀」，i.i.d. 大数律保证长期必收敛，"
        "间歇性短窗漂移会被稀释 → 长窗 normal 不等于任意尺度无漂移；本段为其补充检验。"
        "MDE 之外（更短/更弱）的漂移在本数据量下不可检出，属不可检出区而非「已排除」。"
    )

    # 4) 总体结论
    all_flags_list: List[str] = [audit_verdict] if audit_verdict != "ok" else []
    all_flags_list.extend(spc_section["_flags"])
    all_flags_list.extend(kl_section["_flags"])
    all_flags_list.extend(scan_section["_flags"])
    if "anomaly" in all_flags_list:
        process_status = "anomaly"
    elif "watch" in all_flags_list:
        process_status = "watch"
    else:
        process_status = "normal"

    status_text = {
        "normal": (
            "各监控项（数据审计 / SPC 控制图 / 长窗 KL / 多尺度局部扫描）均未达到合成 i.i.d. "
            "null 分布的 p95 分位；**仅在已检验尺度上未见异常**——对低于 MDE 表的短窗弱漂移无检验功效，"
            "不可解读为「任意尺度已排除漂移」"
        ),
        "watch": "部分监控项达到/超过合成 i.i.d. null 分布的 p95 分位（观察级），建议人工复核告警明细",
        "anomaly": "存在达到/超过合成 i.i.d. null 分布 p99 分位的监控项（异常观察级），建议立即人工复核",
    }

    return {
        "n_records": int(n),
        "period_range": [periods[0], periods[-1]],
        "params": {
            "baseline_n": int(baseline_n),
            "window": int(window),
            "n_mc_spc": int(n_mc_spc),
            "n_mc_kl": int(n_mc_kl),
            "n_mc_scan": int(n_mc_scan),
            "scales": [int(s) for s in scales],
            "seed": int(seed),
        },
        "data_audit": audit_section,
        "spc_charts": spc_section,
        "uniformity_kl": kl_section,
        "local_scan": scan_section,
        "process_status": process_status,
        "overall_conclusion": status_text[process_status],
        "notes": [
            "数学事实：号码 i.i.d. 假设下随机 top-1 命中率=10%，EV 盈亏平衡门槛=每位置 top-1 11.5%（q^5>=2/100000），随机 top-8=80%，单注期望=-1 元",
            "本模块输出过程状态，不预测号码；退出码/状态仅供人工判读，不接任何自动决策门",
            "判定判据（先于真实数据固定）：数据审计硬事实→anomaly；SPC 告警回合数、每位置 kl_max、每尺度局部扫描最大值均对合成 i.i.d. null 分布按族内 Bonferroni 校正分位判定（watch α/K、anomaly α'/K；K=SPC 8、KL 5、扫描=尺度数；α=0.05、α'=0.01）；n_mc 默认 300（扫描 200），seed=%d" % DEFAULT_SEED,
            "状态标注：数据审计与控制图计算为已验证（真实数据回测）；均匀 i.i.d. 合成标定为近似参照（待验证：真实过程是否严格 i.i.d.）",
            "尺度有效性边界（2026-09-21 补入）：长窗均匀性对短窗漂移功效≈0，须看 local_scan；local_scan 各项的 mde_eps_at_80pct_power 即该尺度 80%% 功效所需最小漂移强度，低于该强度的漂移属不可检出区，不是「已排除」",
        ],
    }


# ---- 多尺度局部漂移扫描实现（append 于 2026-09-21）----------------------
def _onehot_cumsum(col: np.ndarray) -> np.ndarray:
    """单列数字 -> (n, 10) one-hot 前缀和，用于 O(1) 取任意窗内计数。"""
    oh = np.zeros((col.size, N_DIGITS), dtype=np.int64)
    oh[np.arange(col.size), col] = 1
    return np.cumsum(oh, axis=0)


def _window_counts(cum: np.ndarray, starts: np.ndarray, w: int) -> np.ndarray:
    """前缀和取窗内计数，返回 (n_starts, 10)。"""
    hi = cum[starts + w - 1]
    lo = np.zeros_like(hi)
    mask = starts > 0
    if np.any(mask):
        lo[mask] = cum[starts[mask] - 1]
    return hi - lo


def chi2_scan_max(
    digits_matrix: np.ndarray, w: int, step: int | None = None
) -> np.ndarray:
    """每位置在长度 w 的滑动窗上做 10 分类卡方（期望 w*0.1，df=9），返回扫描最大值 (5,)。

    扫描最大值（而非单窗 p 值）是 scan statistic 的标准做法：零分布必须按「扫描后的
    最大值」标定，以吸收「扫了成百上千个窗」带来的多重比较膨胀。
    """
    dm = np.asarray(digits_matrix, dtype=int)
    n = dm.shape[0]
    w = int(w)
    if w <= 0 or w > n:
        raise ValueError("窗长 w=%d 非法（n=%d）" % (w, n))
    if step is None:
        step = max(1, w // DEFAULT_STEP_FRAC)
    starts = np.arange(0, n - w + 1, step)
    exp = w * UNIFORM_P
    out = np.empty(dm.shape[1], dtype=float)
    for j in range(dm.shape[1]):
        cum = _onehot_cumsum(dm[:, j])
        cnt = _window_counts(cum, starts, w)
        out[j] = float((((cnt - exp) ** 2) / exp).sum(axis=1).max())
    return out


def calibrate_scan_null(
    n: int,
    scales: Sequence[int] = DEFAULT_SCALES,
    n_mc: int = DEFAULT_N_MC_SCAN,
    seed: int = DEFAULT_SEED,
    family_k: int = 1,
) -> Dict[int, Dict[str, float]]:
    """纯 零假设参照下每尺度「扫描最大值」的零分布分位数（池化 n_mc×5 位置）。

    family_k 为族内并列检验数（尺度数），分位按 Bonferroni 收紧。
    """
    pct_watch, pct_anomaly = _family_percentiles(family_k)
    rng = np.random.default_rng(int(seed))
    n = int(n)
    out: Dict[int, Dict[str, float]] = {}
    for w in scales:
        w = int(w)
        step = max(1, w // DEFAULT_STEP_FRAC)
        vals = []
        for _ in range(int(n_mc)):
            d = rng.integers(0, N_DIGITS, size=(n, N_POSITIONS))
            vals.append(chi2_scan_max(d, w, step))
        arr = np.concatenate(vals)
        out[w] = {
            "p95": float(np.percentile(arr, pct_watch)),
            "p99": float(np.percentile(arr, pct_anomaly)),
            "pct_watch": float(pct_watch),
            "pct_anomaly": float(pct_anomaly),
            "family_k": int(max(1, family_k)),
            "n_windows": int(1 + (n - w) // step),
        }
    return out


def _drift_probs(eps: float, digit: int = 9) -> np.ndarray:
    """均匀 0.1 上给 digit 加 eps，其余 9 个均摊 -eps/9。"""
    p = np.full(N_DIGITS, UNIFORM_P)
    p[digit] += float(eps)
    p[np.arange(N_DIGITS) != digit] -= float(eps) / (N_DIGITS - 1)
    return p


def min_detectable_effect(
    w: int,
    p99_threshold: float,
    n_mc: int = 300,
    target_power: float = MDE_TARGET_POWER,
    seed: int = DEFAULT_SEED + 7,
) -> Tuple[Any, float]:
    """长度 w 的漂移段（匹配窗）达到 target_power 功效所需的最小强度 eps。

    功效 = Multinomial(w, p(eps)) 抽样下卡方 >= 该尺度 null p99 阈值的比例。
    返回 (eps, power)；网格内无法达到则返回 (None, best_power)。
    """
    rng = np.random.default_rng(int(seed))
    w = int(w)
    exp = w * UNIFORM_P
    best_power = 0.0
    # 网格上限 0.90 = p(digit)<=1.0 的物理上界（0.45 会让 10/20 期窗误报不可检出）
    for eps in np.arange(0.02, MDE_EPS_MAX + 1e-9, 0.01):
        p = _drift_probs(float(eps))
        cnt = rng.multinomial(w, p, size=int(n_mc))
        stat = (((cnt - exp) ** 2) / exp).sum(axis=1)
        power = float((stat >= p99_threshold).mean())
        best_power = max(best_power, power)
        if power >= target_power:
            return float(eps), power
    return None, best_power


def local_scan_section(
    digits_matrix: np.ndarray,
    scales: Sequence[int] = DEFAULT_SCALES,
    n_mc: int = DEFAULT_N_MC_SCAN,
    seed: int = DEFAULT_SEED,
    decision_scales: Sequence[int] | None = None,
) -> Dict[str, Any]:
    """多尺度局部漂移扫描段（**双族**：判定族 + 观测族）。

    - **判定族**（``decision_scales``，缺省 ``DEFAULT_DECISION_SCALES`` = 50~1000）：
      族内 Bonferroni（K = 族内尺度数）标定，判定结果进入 ``_flags``，
      进而影响 ``run_process_monitor`` 的 ``process_status``。
    - **观测族**（其余尺度，缺省 10/20 期）：**独立标定**（K = 观测族尺度数），
      产出只进 ``items`` 供人工查看，**不产生 flag、不影响 process_status**。

    分离理由见 ``DEFAULT_DECISION_SCALES`` 处注释：小窗扫描窗数是 W=50 的 6 倍
    （3860/位 vs 640/位），并入同一 Bonferroni 族会把 K 由 5 抬到 7、族系假阳率
    由 13.3% 抬到 23.3%，并使 W=10 的 anomaly 阈值顶到零分布 MC 的最大观测值
    （近似死门）。故小窗**保留观测能力、剥离判定权**。

    每尺度给出真实扫描最大值、null 分位、判定、角色与 MDE 边界。
    """
    dm = np.asarray(digits_matrix, dtype=int)
    usable = [int(w) for w in scales if 0 < int(w) <= dm.shape[0]]
    skipped = [int(w) for w in scales if int(w) > dm.shape[0]]
    if skipped:
        _LOGGER.warning("局部扫描跳过尺度 %s（大于样本量 %d）", skipped, dm.shape[0])

    # 注意：用 `is None` 判定，空序列是合法入参（意为「无判定族，全部只观测」）
    dec_set = (
        {int(w) for w in DEFAULT_DECISION_SCALES}
        if decision_scales is None
        else {int(w) for w in decision_scales}
    )
    dec = [w for w in usable if w in dec_set]
    rep = [w for w in usable if w not in dec_set]

    nulls: Dict[int, Dict[str, float]] = {}
    if dec:
        nulls.update(
            calibrate_scan_null(
                dm.shape[0], dec, n_mc=n_mc, seed=seed, family_k=len(dec)
            )
        )
    if rep:
        nulls.update(
            calibrate_scan_null(
                dm.shape[0], rep, n_mc=n_mc, seed=seed, family_k=max(len(rep), 1)
            )
        )

    items: List[Dict[str, Any]] = []
    flags: List[str] = []
    for w in usable:
        w = int(w)
        role = "decision" if w in dec_set else "report_only"
        step = max(1, w // DEFAULT_STEP_FRAC)
        stat = chi2_scan_max(dm, w, step)
        p95 = nulls[w]["p95"]
        p99 = nulls[w]["p99"]
        verdict = _verdict_from_quantiles(float(stat.max()), p95, p99)
        if role == "decision" and verdict != "ok":
            flags.append(verdict)
        eps, power = min_detectable_effect(w, p99, seed=seed + 7)
        items.append(
            {
                "scale": w,
                "role": role,
                "n_windows": nulls[w]["n_windows"],
                "max_chi2_per_position": [float(v) for v in stat],
                "max_chi2_overall": float(stat.max()),
                "null_p95": p95,
                "null_p99": p99,
                "verdict": verdict,
                "mde_eps_at_80pct_power": None if eps is None else round(float(eps), 3),
                "mde_digit_prob": None if eps is None else round(UNIFORM_P + float(eps), 3),
                "mde_power": round(float(power), 3),
            }
        )
    return {
        "items": items,
        "skipped_scales": skipped,
        "decision_scales": dec,
        "report_only_scales": rep,
        "family_k": int(len(dec)),
        "caveat": (
            "残余误报实测：判定族（W=50~1000，族内 Bonferroni K=5）纯 i.i.d. 合成序列 "
            "30 次运行中触发 4 次（13.3%，校正前为 55%）；若把 W=10/20 并入同一族（K=7），"
            "族系假阳率抬到 23.3%（7/30）。残余来自小窗卡方的离散性（期望计数小）与"
            "尾部分位的蒙特卡洛估计误差，非真实漂移证据。故 watch 级仅为「人工复核队列」，"
            "不应直接解读为异常；W=10/20 为观测族，其 verdict 仅供参考、不参与 process_status 判定。"
        ),
        "_flags": flags,
    }
