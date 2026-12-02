"""特征工程内部滚动/哈希工具函数。

自 ``engineer.py`` 机械迁出（大文件门禁拆分，仅搬运不改逻辑）。
``engineer`` 继续 re-export 这些名字。
"""
import hashlib
import zlib

import numpy as np
import pandas as pd


def _vectorized_rolling_skew(series: pd.Series, window: int) -> pd.Series:
    """向量化rolling skew - 避免逐行apply"""
    if len(series) < window:
        return pd.Series(np.nan, index=series.index)
    rolled = series.rolling(window=window, min_periods=window)
    mean = rolled.mean()
    std = rolled.std()
    n = window
    m3 = ((series - mean) ** 3).rolling(window=window, min_periods=window).sum()
    with np.errstate(invalid="ignore", divide="ignore"):
        # 【BUG-3.1修复】std是Series永远不为None，需检查std==0避免除零
        std_cubed = std**3
        result = (m3 / n) / std_cubed.replace(0, np.nan)
        if isinstance(result, (int, float)):
            result = pd.Series(np.full(len(series), result), index=series.index)
    return result


def _vectorized_rolling_kurtosis(series: pd.Series, window: int) -> pd.Series:
    """向量化rolling kurtosis - 避免逐行apply"""
    if len(series) < window:
        return pd.Series(np.nan, index=series.index)
    rolled = series.rolling(window=window, min_periods=window)
    mean = rolled.mean()
    std = rolled.std()
    n = window
    m4 = ((series - mean) ** 4).rolling(window=window, min_periods=window).sum()
    m2_var = std**2
    with np.errstate(invalid="ignore", divide="ignore"):
        # 【BUG-3.2修复】检查m2_var==0避免除零产生inf/nan
        m2_var_sq = (m2_var**2).replace(0, np.nan)
        result = (m4 / n) / m2_var_sq - 3
        if isinstance(result, (int, float)):
            result = pd.Series(np.full(len(series), result), index=series.index)
    return result


def _vectorized_rolling_polyfit_trend(series: pd.Series, window: int) -> pd.Series:
    """向量化 rolling OLS 斜率（闭式解 + 前缀和），O(n) 无 Python 逐窗循环。

    斜率 = [Σxy - x̄·Σy] / Σ(x-x̄)²，其中 x=0..w-1。
    对窗口 [i-w+1, i]，Σxy = Σ k·y_k - (i-w+1)·Σ y_k（k 为全局下标），
    两项都可由前缀和相减得到；NaN 窗口通过有效计数掩码保持 NaN。
    """
    n = len(series)
    out = np.full(n, np.nan, dtype=np.float64)
    if window <= 1 or n < window:
        return pd.Series(out, index=series.index)
    y = pd.to_numeric(series, errors="coerce").to_numpy(dtype=np.float64, copy=False)
    valid = np.isfinite(y)
    y0 = np.where(valid, y, 0.0)
    pos = np.arange(n, dtype=np.float64)
    csum = np.concatenate(([0.0], np.cumsum(y0)))
    csum_k = np.concatenate(([0.0], np.cumsum(pos * y0)))
    cvalid = np.concatenate(([0], np.cumsum(valid, dtype=np.int64)))
    ends = np.arange(window - 1, n)
    starts = ends - window + 1
    sum_y = csum[ends + 1] - csum[starts]
    sum_ky = csum_k[ends + 1] - csum_k[starts]
    count = cvalid[ends + 1] - cvalid[starts]
    x_mean = (window - 1) / 2.0
    x_ss = window * (window * window - 1) / 12.0
    slope = (sum_ky - starts * sum_y - x_mean * sum_y) / x_ss
    out[window - 1 :] = np.where(count == window, slope, np.nan)
    return pd.Series(out, index=series.index)


def _rolling_digit_counts(series: pd.Series, window: int) -> np.ndarray:
    """滚动窗口内 0-9 各数字出现次数，shape=(n,10)，窗口为 [max(0,i-w+1), i]。"""
    s = pd.to_numeric(series, errors="coerce").to_numpy(dtype=np.float64, copy=False)
    n = len(s)
    counts = np.zeros((n, 10), dtype=np.int32)
    if n == 0:
        return counts
    idx = np.arange(n)
    starts = np.maximum(0, idx - window + 1)
    for d in range(10):
        ind = (s == d).astype(np.int32)
        cs = np.concatenate(([0], np.cumsum(ind)))
        counts[:, d] = cs[idx + 1] - cs[starts]
    return counts


def _rolling_mode_smallest(series: pd.Series, window: int) -> pd.Series:
    """滚动众数（并列取最小值），等价 Series.mode().iloc[0]。"""
    counts = _rolling_digit_counts(series, window)
    if len(counts) == 0:
        return pd.Series([], index=series.index, dtype=np.int64)
    return pd.Series(counts.argmax(axis=1), index=series.index, dtype=np.int64)


def _rolling_mode_first_seen(series: pd.Series, window: int) -> pd.Series:
    """滚动众数（并列取窗口内最先出现者），等价 value_counts().idxmax()。"""
    counts = _rolling_digit_counts(series, window)
    n = len(counts)
    if n == 0:
        return pd.Series([], index=series.index, dtype=np.float64)
    s = pd.to_numeric(series, errors="coerce").to_numpy(dtype=np.float64, copy=False)
    idx = np.arange(n)
    starts = np.maximum(0, idx - window + 1)
    first_pos = np.full((n, 10), n, dtype=np.int64)
    for d in range(10):
        occ = np.flatnonzero(s == d)
        if occ.size == 0:
            continue
        j = np.searchsorted(occ, starts, side="left")
        valid = j < occ.size
        first_pos[valid, d] = occ[j[valid]]
    max_count = counts.max(axis=1, keepdims=True)
    cand = np.where(counts == max_count, first_pos, n)
    return pd.Series(cand.argmin(axis=1).astype(np.float64), index=series.index)


def _vectorized_omission(series: pd.Series) -> pd.Series:
    """向量化遗漏值: 距该数字上次出现的期数(0=当期刚出现, 首次出现记其行序)

    用于冷热(遗漏)状态判定，O(n) 仅遍历各数字(0-9)出现位置，开销恒定。
    """
    s = series.astype("int64").reset_index(drop=True)
    n = len(s)
    out = np.zeros(n, dtype="float64")
    arr = s.values
    for v in range(10):
        idx = np.where(arr == v)[0]
        prev = -1
        for i in idx:
            out[i] = (i - prev - 1) if prev >= 0 else float(i)
            prev = i
    return pd.Series(out, index=series.index)


def _rolling_cond_prob(
    target: pd.Series, cond: pd.Series, target_val: float, cond_val: float, window: int
) -> pd.Series:
    """滚动条件概率 P(target==target_val | cond==cond_val) (时间窗 window)

    用"分子/分母"滚动累加技巧避免逐行 apply；无样本时退化为先验 0.5(最不确定)。
    """
    tgt = (target == target_val).astype("float64")
    cm = (cond == cond_val).astype("float64")
    num = (tgt * cm).rolling(window=window, min_periods=2).sum()
    den = cm.rolling(window=window, min_periods=2).sum()
    with np.errstate(invalid="ignore", divide="ignore"):
        p = num / den.replace(0, np.nan)
    return p.fillna(0.5)


def _rolling_std_safe(series: pd.Series, window: int) -> pd.Series:
    """滚动标准差(波动值)，缺失填 0"""
    return series.rolling(window=window, min_periods=2).std().fillna(0.0)


def _rolling_digit_entropy(values, window: int) -> np.ndarray:
    """0-9 数字滚动窗口熵（bits），O(n) 前缀和实现。

    行 i 用窗口 ``[i-window+1, i]`` 的 10 桶计数算 ``-Σ p·log2(p+1e-10)``；
    前 ``window-1`` 行无完整窗 → 回填首个完整窗的熵（与原逐窗实现一致）。
    前提：``values`` 已通过 0-9 数据校验（与调用方 ``astype(np.int32)`` 约束一致）。
    """
    s = np.asarray(values).astype(np.int64, copy=False)
    n = len(s)
    out = np.empty(n, dtype=np.float64)
    onehot = np.zeros((n, 10), dtype=np.float64)
    onehot[np.arange(n), s] = 1.0
    cum = np.zeros((n + 1, 10), dtype=np.float64)
    np.cumsum(onehot, axis=0, out=cum[1:])
    counts = cum[window:] - cum[:-window]
    probs = counts / window
    terms = np.where(counts > 0, probs * np.log2(probs + 1e-10), 0.0)
    full = -terms.sum(axis=1)
    out[window - 1 :] = full
    out[: window - 1] = full[0]
    return out


def _rolling_corr_safe(a: pd.Series, b: pd.Series, window: int = 20) -> pd.Series:
    """滚动 Pearson 相关；窗口不满 / 零方差 → 0.0。

    零方差窗口在 ``rolling.corr`` 中表现为 NaN 或 ±inf（滚动方差的 Welford
    舍入把真零方差算成微小值），两者都与原逐窗实现的 ``std==0 -> 0.0`` 对齐。
    """
    corr = a.rolling(window, min_periods=window).corr(b)
    return corr.replace([np.inf, -np.inf], 0.0).fillna(0.0)


def _rolling_mean_abs_diff(values, window: int = 10) -> np.ndarray:
    """李雅普诺夫近似：窗口 [i-window, i-1] 内一阶差分绝对值的均值；i<window → 0。

    原实现逐行 ``np.mean(np.abs(np.diff(series.iloc[i-window:i])))``：窗口**不含** i。
    差分 ``absd[t]=|x[t+1]-x[t]|``，行 i 需要的 t∈[i-window, i-2]，
    恰为 ``rolling(window-1).mean()`` 在 t=i-2 处的值 ⇒ 整体 shift(2)。
    """
    s = np.asarray(values, dtype=np.float64)
    n = len(s)
    out = np.zeros(n, dtype=np.float64)
    if n < window:
        return out
    absd = np.abs(np.diff(s))
    r = pd.Series(absd).rolling(window - 1, min_periods=window - 1).mean().to_numpy()
    # out[i] = 差分序列在 j=i-2 处的滚动均值；i∈[window, n-1] ⇒ j∈[window-2, n-3]
    out[window:] = r[window - 2 : n - 2]
    return out


def _rolling_trend_slope(values, window: int = 10) -> np.ndarray:
    """窗口 [i-window, i-1] 的线性回归斜率；i<window → 0。

    x 固定为 ``0..window-1`` ⇒ 分母与权重都是常量，一次 ``sliding_window_view @ w``
    即可得到全部行的斜率，无需逐行 ``np.polyfit``（SVD）。
    与原实现仅差浮点末位（同一最小二乘解），语义逐值等价。
    """
    s = np.asarray(values, dtype=np.float64)
    n = len(s)
    out = np.zeros(n, dtype=np.float64)
    if n < window:
        return out
    x = np.arange(window, dtype=np.float64)
    xc = x - x.mean()
    w = xc / (xc * xc).sum()
    sw = np.lib.stride_tricks.sliding_window_view(s, window)
    out[window:] = (sw @ w)[: n - window]
    return out


def _kolmogorov_complexity_approx(values, window: int = 5) -> np.ndarray:
    """柯尔莫哥洛夫复杂性近似：窗口数字串的 zlib 压缩率；i<window → 0。

    与原实现等价：``"".join(map(str, window_vals))`` 对 0-9 数字即 ASCII 字节串，
    ``original_size`` 恒为 window。改为预构建 uint8 窗口 + ``tobytes``，
    省掉逐行 map/join 与 Series 构造（zlib 本身仍是逐行调用，无法向量化）。
    """
    s = np.asarray(values)
    n = len(s)
    out = np.zeros(n, dtype=np.float64)
    if n < window:
        return out
    arr = s.astype(np.uint8) + ord("0")
    sw = np.lib.stride_tricks.sliding_window_view(arr, window)
    for i in range(window, n):
        compressed = len(zlib.compress(sw[i - window].tobytes()))
        out[i] = compressed / window
    return out


def _compute_data_hash(df: pd.DataFrame, columns: list[str] | None = None) -> str:
    """基于DataFrame内容计算hash用于缓存"""
    cols = columns or list(df.columns)
    hash_obj = hashlib.md5(usedforsecurity=False)
    for col in cols:
        if col in df.columns:
            try:
                # 尝试使用 tobytes 方法（NumPy 数组）
                values = df[col].values.tobytes()
                hash_obj.update(values)
            except AttributeError:
                # 处理 ArrowStringArray 等其他类型
                values = df[col].values
                hash_obj.update(str(values).encode())
            hash_obj.update(str(len(df)).encode())
    return hash_obj.hexdigest()


def _select_features_for_position(
    df: pd.DataFrame, pos: str, method: str, n_features: int, analyzer
) -> list:
    """按位置执行特征选择（模块级函数, 供 joblib 进程级并行序列化）。

    2026-08-22 修复: 原实现是 `_select_features` 内的闭包, 捕获 self;
    self.cache(FeatureCacheManager) 持有 _thread.RLock 不可 pickle,
    导致 prefer='processes' 的 joblib 任务序列化失败, 恒降级串行
    (警告: Could not pickle the task to send it to the workers)。
    改为模块级函数 + 显式传参(df/pos/method/n_features/analyzer 均 pickle 安全),
    恢复进程级并行。逻辑与原闭包完全一致。
    """
    y = df[pos]
    if method == "rfe":
        return analyzer.rfe_feature_selection(df, y, n_features)
    elif method == "model_based":
        return analyzer.model_based_feature_selection(df, y, n_features)
    elif method == "lightgbm":
        if not analyzer.importance_scores:
            analyzer.calculate_importance(df, y, method="lightgbm")
        return analyzer.select_features_with_weak_signal(n_features)
    else:
        if not analyzer.importance_scores:
            analyzer.calculate_importance(df, y)
        return analyzer.select_features_with_weak_signal(n_features)
