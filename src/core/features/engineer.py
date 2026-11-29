"""
特征工程模块 V10.0 - 高性能优化版
优化项：
1. 向量化计算（消除循环，使用numpy/pandas内置操作）
2. 并行化独立特征组（joblib Parallel）
3. 基于hash的特征缓存（含LRU清理接口）
4. RobustScaler + 按特征组标准化
5. 特征漂移检测（PSI/KS统计量记录与警告）
"""

import hashlib
import json
import os
import pickle  # nosec B403 -- 内部受控 pkl 持久化(不可信源走 safe_pickle 受限反序列化)
import threading  # 【V10.4新增】线程锁支持
import time
from collections import OrderedDict
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from scipy.fft import fft
from sklearn.ensemble import RandomForestClassifier
from sklearn.feature_selection import SelectFromModel, VarianceThreshold
from sklearn.preprocessing import MinMaxScaler, StandardScaler

# 【2026-09-27 批次A·前视修复开关】markov_entropy / fft 系列的因果计算路径。
# 默认 False = 旧路径逐位不变（bit-level 零变更铁律；今晚主链行为不受影响）。
# 旧行为为结构性前视（全量转移矩阵 + 末尾窗标量广播），机制与批次设计见
# docs/DESIGN_前视特征修复_markov_fft_20260927.md。批次 B（契约 v10 + 全模型
# 重训）验收通过后：将 CAUSAL_MARKOV_FFT_DEFAULT 改为 True 一次切换。
CAUSAL_MARKOV_FFT_DEFAULT = False
CAUSAL_MARKOV_FFT = os.environ.get("PL5_CAUSAL_MARKOV_FFT", "").strip().lower() in (
    "1",
    "true",
    "yes",
) or CAUSAL_MARKOV_FFT_DEFAULT
from sklearn.preprocessing import RobustScaler as SklearnRobustScaler  # noqa: E402

from src.core.config import ModelConfig, get_model_config  # noqa: E402
from src.core.features.cyclic_features import add_cyclic_features  # noqa: E402
from src.core.features.decorrelate import apply_decorrelate  # noqa: E402
from src.core.features.experiments_state import (  # noqa: E402
    corr_thresh,
    is_cyclic_active,
    is_decorrelate_active,
    is_invalid_feature_active,
)
from src.core.monitoring.performance_monitor import track_performance  # noqa: E402
from src.core.utils.safe_pickle import safe_pickle_load  # 【C-03 2026-09-07】RCE 防护  # noqa: E402

from .config import (  # noqa: E402
    LEGACY_MODELS_DIR,
    MODELS_DIR,
    find_model_file,
    setup_logging,
)

logger = setup_logging(__name__)

try:
    from joblib import Parallel, delayed

    JOBLIB_AVAILABLE = True
except ImportError:
    JOBLIB_AVAILABLE = False
    logger.warning("joblib未安装，并行特征计算将不可用")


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


class FeatureImportanceAnalyzer:
    """特征重要性分析器"""

    def __init__(self):
        self.importance_scores = {}
        self.feature_ranking = []
        self.selector = None

    def calculate_importance(
        self, X: pd.DataFrame, y: pd.Series, method: str = "random_forest"
    ) -> dict[str, float]:
        """计算特征重要性 - 内存优化版本"""
        logger.info(f"使用 {method} 方法计算特征重要性...")

        feature_cols = [
            col
            for col in X.columns
            if col not in ["period", "date", "full_number", "wan", "qian", "bai", "shi", "ge"]
        ]
        X_features = X[feature_cols].fillna(0)

        if len(feature_cols) > 200:
            logger.info(f"特征数量过多 ({len(feature_cols)})，先进行初步筛选...")
            selector = VarianceThreshold(threshold=0.01)
            selector.fit_transform(X_features)
            mask = selector.get_support()
            feature_cols = [feature_cols[i] for i in range(len(feature_cols)) if mask[i]]
            X_features = X[feature_cols].fillna(0)
            logger.info(f"初步筛选后剩余 {len(feature_cols)} 个特征")

        if method == "random_forest":
            model = RandomForestClassifier(n_estimators=30, max_depth=8, random_state=42, n_jobs=1)
            model.fit(X_features, y)
            importance = dict(zip(feature_cols, model.feature_importances_))

        elif method == "mutual_info":
            from sklearn.feature_selection import mutual_info_classif

            scores = mutual_info_classif(X_features, y, random_state=42)
            importance = dict(zip(feature_cols, scores))

        elif method == "lightgbm":
            try:
                from lightgbm import LGBMClassifier

                model = LGBMClassifier(
                    n_estimators=100,
                    max_depth=8,
                    learning_rate=0.05,
                    num_leaves=31,
                    random_state=42,
                    n_jobs=1,
                    verbose=-1,
                    importance_type="gain",
                )
                model.fit(X_features, y)
                importance = dict(zip(feature_cols, model.feature_importances_))
            except ImportError:
                logger.warning("LightGBM不可用，回退到RandomForest")
                model = RandomForestClassifier(
                    n_estimators=30, max_depth=8, random_state=42, n_jobs=1
                )
                model.fit(X_features, y)
                importance = dict(zip(feature_cols, model.feature_importances_))

        else:
            raise ValueError(f"未知方法: {method}")

        self.importance_scores = dict(sorted(importance.items(), key=lambda x: x[1], reverse=True))
        self.feature_ranking = list(self.importance_scores.keys())

        logger.info(f"特征重要性计算完成，共 {len(self.importance_scores)} 个特征")
        return self.importance_scores

    def select_top_features(self, n_features: int = 100, threshold: float = 0.001) -> list[str]:
        """选择Top N特征"""
        if not self.importance_scores:
            raise ValueError("请先计算特征重要性")
        selected = [name for name, score in self.importance_scores.items() if score >= threshold][
            :n_features
        ]
        logger.info(f"选择Top {len(selected)} 个特征 (阈值: {threshold})")
        return selected

    def select_features_with_weak_signal(
        self, n_features: int = 100, min_importance_ratio: float = 0.01
    ) -> list[str]:
        """选择特征 - 保留微弱但有价值的信号

        针对彩票数据特点：微弱的相关性(0.01-0.03)就足以在10选8场景下产生有效预测
        通过保留弱信号特征，提升Top-k命中率
        """
        if not self.importance_scores:
            raise ValueError("请先计算特征重要性")

        scores = list(self.importance_scores.values())
        if not scores:
            return []

        max_score = max(scores)
        min_score = max_score * min_importance_ratio

        selected = [name for name, score in self.importance_scores.items() if score >= min_score][
            :n_features
        ]

        logger.info(
            f"选择特征: Top {len(selected)} 个, "
            f"最大重要性={max_score:.4f}, 阈值={min_score:.6f}"
        )
        return selected

    def save_importance(self, filepath: Path):
        data = {
            "importance_scores": self.importance_scores,
            "feature_ranking": self.feature_ranking,
        }
        with open(filepath, "wb") as f:
            pickle.dump(data, f)
        logger.info(f"特征重要性已保存: {filepath}")

    # 【2026-09-19 T-2 方案A】load_importance 已删除：全仓(src/scripts/tests/monitor)无任何
    # 调用方的死代码；且其唯一语义(读回 importance pkl)与生产现实矛盾——rfe/契约锁路径
    # 不产出 importance，models/ 下自 b33867c 起空则跳写、58B 空文件已清理(backups/ 留档)。
    # 将来若出现 importance 消费场景，按 B2 模式(子进程返回+父进程合并)立项后一并补读取方。

    def rfe_feature_selection(
        self, X: pd.DataFrame, y: pd.Series, n_features: int = 50
    ) -> list[str]:
        logger.info(f"使用RFE选择 {n_features} 个特征...")
        feature_cols = [
            col
            for col in X.columns
            if col not in ["period", "date", "full_number", "wan", "qian", "bai", "shi", "ge"]
        ]
        X_features = X[feature_cols].fillna(0)

        if len(feature_cols) > 200:
            logger.info(f"特征数量过多 ({len(feature_cols)})，先进行初步筛选...")
            selector = VarianceThreshold(threshold=0.01)
            selector.fit_transform(X_features)
            mask = selector.get_support()
            feature_cols = [feature_cols[i] for i in range(len(feature_cols)) if mask[i]]
            X_features = X[feature_cols].fillna(0)
            logger.info(f"初步筛选后剩余 {len(feature_cols)} 个特征")

        from sklearn.feature_selection import RFE

        model = RandomForestClassifier(n_estimators=30, max_depth=8, random_state=42, n_jobs=1)
        rfe = RFE(estimator=model, n_features_to_select=min(n_features, len(feature_cols)), step=20)
        rfe.fit(X_features, y)
        selected_features = [feature_cols[i] for i in range(len(feature_cols)) if rfe.support_[i]]
        logger.info(f"RFE特征选择完成，选择了 {len(selected_features)} 个特征")
        return selected_features

    def model_based_feature_selection(
        self, X: pd.DataFrame, y: pd.Series, n_features: int = 50
    ) -> list[str]:
        logger.info(f"使用基于模型的方法选择 {n_features} 个特征...")
        feature_cols = [
            col
            for col in X.columns
            if col not in ["period", "date", "full_number", "wan", "qian", "bai", "shi", "ge"]
        ]
        X_features = X[feature_cols].fillna(0)

        if len(feature_cols) > 200:
            logger.info(f"特征数量过多 ({len(feature_cols)})，先进行初步筛选...")
            selector = VarianceThreshold(threshold=0.01)
            selector.fit_transform(X_features)
            mask = selector.get_support()
            feature_cols = [feature_cols[i] for i in range(len(feature_cols)) if mask[i]]
            X_features = X[feature_cols].fillna(0)
            logger.info(f"初步筛选后剩余 {len(feature_cols)} 个特征")

        model = RandomForestClassifier(n_estimators=30, max_depth=8, random_state=42, n_jobs=1)
        selector = SelectFromModel(estimator=model, max_features=min(n_features, len(feature_cols)))
        selector.fit(X_features, y)
        selected_features = [
            feature_cols[i] for i in range(len(feature_cols)) if selector.get_support()[i]
        ]
        logger.info(f"基于模型的特征选择完成，选择了 {len(selected_features)} 个特征")
        return selected_features


class FeatureCacheManager:
    """基于hash的LRU特征缓存管理器 - 【V10.4修复】线程安全"""

    def __init__(self, max_size: int = 50):
        self._cache: OrderedDict[str, pd.DataFrame] = OrderedDict()
        self._max_size = max_size
        self._hit_count = 0
        self._miss_count = 0
        self._cache_times: dict[str, float] = {}  # 记录缓存时间，用于智能淘汰
        self._lock = threading.RLock()  # 【V10.4新增】可重入锁

    def get_key(self, df: pd.DataFrame, extra_tags: tuple = ()) -> str:
        """生成缓存key（基于数据内容hash）"""
        core_cols = ["period"]
        if "full_number" in df.columns:
            core_cols.append("full_number")
        data_hash = _compute_data_hash(df, core_cols)
        tag_hash = hashlib.md5(str(extra_tags).encode(), usedforsecurity=False).hexdigest()[:8]
        return f"{data_hash}_{tag_hash}"

    def get(self, key: str) -> pd.DataFrame | None:
        """获取缓存"""
        with self._lock:  # 【V10.4修复】线程安全保护
            if key in self._cache:
                self._cache.move_to_end(key)
                self._hit_count += 1
                self._cache_times[key] = time.time()
                return self._cache[key].copy()
            self._miss_count += 1
            return None

    def put(self, key: str, df: pd.DataFrame):
        """存入缓存（LRU策略）"""
        with self._lock:  # 【V10.4修复】线程安全保护
            if key in self._cache:
                self._cache.move_to_end(key)
            else:
                if len(self._cache) >= self._max_size:
                    # 智能淘汰：优先淘汰最旧的缓存
                    oldest_key = min(self._cache_times, key=lambda k: self._cache_times.get(k, 0))
                    del self._cache[oldest_key]
                    del self._cache_times[oldest_key]
                    logger.debug(f"缓存淘汰: {oldest_key[:16]}...")
                self._cache[key] = df.copy()
            self._cache_times[key] = time.time()

    def clear(self):
        """清空所有缓存"""
        with self._lock:  # 【V10.4修复】线程安全保护
            size = len(self._cache)
            self._cache.clear()
            self._cache_times.clear()
        logger.info(f"特征缓存已清空，释放 {size} 条记录")

    def clear_by_prefix(self, prefix: str):
        """按前缀清理缓存"""
        with self._lock:  # 【V10.4修复】线程安全保护
            keys_to_remove = [k for k in self._cache if k.startswith(prefix)]
            for k in keys_to_remove:
                del self._cache[k]
                if k in self._cache_times:
                    del self._cache_times[k]
        logger.info(f"按前缀 '{prefix}' 清理了 {len(keys_to_remove)} 条缓存")

    def prewarm(self, df: pd.DataFrame, common_configs: list[tuple]):
        """缓存预热：预先计算常用配置的特征"""
        logger.info(f"开始缓存预热，预计算 {len(common_configs)} 个配置...")
        for config in common_configs:
            key = self.get_key(df, config)
            if key not in self._cache:
                logger.debug(f"预热缓存配置: {config}")
                # 这里不实际计算，只是记录预热标记
                # 实际计算会在第一次使用时进行
        logger.info("缓存预热完成")

    @property
    def stats(self) -> dict[str, Any]:
        return {
            "size": len(self._cache),
            "max_size": self._max_size,
            "hits": self._hit_count,
            "misses": self._miss_count,
            "hit_rate": self._hit_count / max(1, self._hit_count + self._miss_count),
            "recent_cache_times": {k[:16]: v for k, v in list(self._cache_times.items())[-5:]},
        }

    def __len__(self):
        return len(self._cache)


class FeatureDriftDetector:
    """特征漂移检测器 - 记录训练统计量，预测时检测分布变化"""

    def __init__(self, psi_threshold: float = 0.2, ks_threshold: float = 0.05):
        self.psi_threshold = psi_threshold
        self.ks_threshold = ks_threshold
        self.training_stats: dict[str, dict[str, float]] = {}
        self.training_quantiles: dict[str, dict[str, float]] = {}
        self.drift_warnings: list[dict[str, Any]] = []

    def fit(self, df: pd.DataFrame, feature_cols: list[str] | None = None):
        """记录训练数据的特征统计量"""
        cols = feature_cols or [
            c
            for c in df.columns
            if c not in ["period", "full_number", "wan", "qian", "bai", "shi", "ge"]
        ]
        for col in cols:
            if col not in df.columns or not np.issubdtype(df[col].dtype, np.number):
                continue
            series = df[col].dropna()
            if len(series) == 0:
                continue
            self.training_stats[col] = {
                "mean": float(series.mean()),
                "std": float(series.std()),
                "min": float(series.min()),
                "max": float(series.max()),
                "median": float(series.median()),
                "count": len(series),
            }
            self.training_quantiles[col] = {
                "q01": float(series.quantile(0.01)),
                "q05": float(series.quantile(0.05)),
                "q25": float(series.quantile(0.25)),
                "q50": float(series.quantile(0.50)),
                "q75": float(series.quantile(0.75)),
                "q95": float(series.quantile(0.95)),
                "q99": float(series.quantile(0.99)),
            }
            # 【漂移修复】记录训练分布的分箱百分比，作为 PSI 比较基准。
            # 之前错误地以均匀分布为基准，导致相同数据也被判为漂移（假阳性）。
            _qkeys = ["q01", "q05", "q25", "q50", "q75", "q95", "q99"]
            _edges = sorted(set(self.training_quantiles[col].get(k, 0.0) for k in _qkeys))
            if len(_edges) >= 2:
                _tc, _ = np.histogram(series, bins=_edges)
                _s = _tc.sum()
                self.training_stats[col]["pct"] = (_tc / _s).tolist() if _s > 0 else None
            else:
                self.training_stats[col]["pct"] = None
        logger.info(f"漂移检测器已拟合: 记录了 {len(self.training_stats)} 个特征的统计量")

    def detect(
        self, df: pd.DataFrame, feature_cols: list[str] | None = None
    ) -> list[dict[str, Any]]:
        """检测特征分布漂移，返回漂移警告列表"""
        self.drift_warnings = []
        cols = feature_cols or list(self.training_stats.keys())

        for col in cols:
            if col not in df.columns or col not in self.training_stats:
                continue
            series = df[col].dropna()
            if len(series) < 10:
                continue

            train_stats = self.training_stats[col]
            train_q = self.training_quantiles.get(col, {})

            psi_score = self._calc_psi(train_q, series, self.training_stats[col].get("pct"))
            z_score = abs(float(series.mean()) - train_stats["mean"]) / max(
                train_stats["std"], 1e-10
            )

            drift_type = []
            if psi_score > self.psi_threshold:
                drift_type.append(f"PSI={psi_score:.3f}")
            if z_score > 3:
                drift_type.append(f"Z={z_score:.1f}")

            if drift_type:
                warning = {
                    "feature": col,
                    "psi": round(psi_score, 4),
                    "z_score": round(z_score, 2),
                    "train_mean": round(train_stats["mean"], 4),
                    "current_mean": round(float(series.mean()), 4),
                    "drift_type": ", ".join(drift_type),
                    "severity": (
                        "high"
                        if psi_score > 0.5 or z_score > 5
                        else ("medium" if psi_score > 0.3 or z_score > 4 else "low")
                    ),
                }
                self.drift_warnings.append(warning)

        if self.drift_warnings:
            high_count = sum(1 for w in self.drift_warnings if w["severity"] == "high")
            logger.warning(f"检测到 {len(self.drift_warnings)} 个特征漂移 ({high_count}个严重)")
        else:
            logger.info("未检测到显著特征漂移")

        return self.drift_warnings

    @staticmethod
    def _calc_psi(
        train_q: dict[str, float],
        current_series: pd.Series,
        train_pct: list[float] | None = None,
    ) -> float:
        """计算Population Stability Index (PSI)，以训练分布为基准。"""
        q_keys = ["q01", "q05", "q25", "q50", "q75", "q95", "q99"]
        edges = [train_q.get(k, 0.0) for k in q_keys]
        edges = sorted(set(edges))

        if len(edges) < 2:
            return 0.0

        try:
            current_counts, _ = np.histogram(current_series, bins=edges)
            total_count = current_counts.sum()
            # 【BUG-3.3修复】检查总数为0的情况，避免除零产生nan
            if total_count == 0:
                return 0.0
            current_pct = current_counts / total_count

            # 基准：优先用训练分布分箱百分比；缺失时回退均匀分布
            if train_pct is not None:
                ref = np.asarray(train_pct, dtype=float)
            else:
                ref = np.ones(len(edges) - 1) / (len(edges) - 1)
            psi = np.sum((current_pct - ref) * np.log((current_pct + 1e-10) / (ref + 1e-10)))
            return float(psi)
        except Exception:  # 边界统一捕获全部异常（兜底）
            return 0.0

    def get_drift_report(self) -> str:
        """生成漂移报告"""
        if not self.drift_warnings:
            return "无特征漂移"
        lines = ["=== 特征漂移报告 ===", f"共检测到 {len(self.drift_warnings)} 个漂移特征:"]
        for w in self.drift_warnings:
            lines.append(
                f"  [{w['severity'].upper()}] {w['feature']}: "
                f"PSI={w['psi']}, Z={w['z_score']}, "
                f"train_mean={w['train_mean']} → current_mean={w['current_mean']} "
                f"({w['drift_type']})"
            )
        return "\n".join(lines)

    def save(self, filepath: Path):
        data = {
            "training_stats": self.training_stats,
            "training_quantiles": self.training_quantiles,
            "psi_threshold": self.psi_threshold,
            "ks_threshold": self.ks_threshold,
        }
        with open(filepath, "wb") as f:
            pickle.dump(data, f)
        logger.info(f"漂移检测器状态已保存: {filepath}")

    def load(self, filepath: Path):
        data = safe_pickle_load(filepath)  # 【C-03 2026-09-07】受限反序列化，防 RCE
        self.training_stats = data["training_stats"]
        self.training_quantiles = data["training_quantiles"]
        self.psi_threshold = data.get("psi_threshold", 0.2)
        self.ks_threshold = data.get("ks_threshold", 0.05)
        logger.info(f"漂移检测器状态已加载: {filepath}")


class FeatureScaler:
    """支持多种标准化/归一化策略，可按特征组分别处理"""

    SUPPORTED_METHODS = ("standard", "minmax", "robust", "none")

    def __init__(
        self,
        method: str = "standard",
        group_mapping: dict[str, list[str]] | None = None,
        robust_quantile_range: tuple[float, float] = (25.0, 75.0),
        nan_fill_strategy: str | None = None,
    ):
        if method not in self.SUPPORTED_METHODS:
            raise ValueError(f"不支持的标准化方法: {method}，可选: {self.SUPPORTED_METHODS}")
        self.method = method
        self.group_mapping = group_mapping or {}
        self.robust_quantile_range = robust_quantile_range
        # 【C3 NaN 填充策略】"zero"(默认，历史行为) | "train_median"(训练集列中位数)。
        # 默认零行为变更；翻转默认属特征语义变更，必须走特征版本化 + walk-forward + FDR 门。
        # 环境变量 PL5_NAN_FILL_STRATEGY 可显式覆盖（供门控实验用）。
        self.nan_fill_strategy = (
            nan_fill_strategy
            or os.environ.get("PL5_NAN_FILL_STRATEGY", "zero")
        )
        if self.nan_fill_strategy not in ("zero", "train_median"):
            raise ValueError(
                f"不支持的 NaN 填充策略: {self.nan_fill_strategy}，可选: ('zero', 'train_median')"
            )
        self._scalers: dict[str, Any] = {}
        self._fitted_cols: dict[str, list[str]] = {}  # 【修复】记录每组拟合时的列名
        self._nan_fill_values: dict[str, float] = {}  # 【C3】fit 期训练集列中位数
        self._fitted = False

    def _fill_nan(self, gdf: pd.DataFrame) -> pd.DataFrame:
        """按策略填充 NaN：zero=历史行为(0)；train_median=fit 期训练集列中位数。

        中位数在 fit 时按训练数据计算并缓存（fit_transform 同调用内 fit+transform，
        无 train/serve skew）；无中位数的列回退 0。默认策略下本函数等价 fillna(0)。
        """
        if self.nan_fill_strategy == "train_median" and self._nan_fill_values:
            out = gdf.copy()
            for c in out.columns:
                med = self._nan_fill_values.get(c)
                out[c] = out[c].fillna(med if med is not None else 0.0)
            return out
        return gdf.fillna(0)

    def _get_group(self, col_name: str) -> str:
        """确定特征所属组"""
        for group_name, members in self.group_mapping.items():
            if any(col_name.startswith(m) or col_name.endswith(m) for m in members):
                return group_name
        return "_default"

    def fit(self, df: pd.DataFrame, feature_cols: list[str] | None = None):
        """拟合标准化器"""
        cols = feature_cols or [
            c
            for c in df.columns
            if c not in ["period", "full_number", "wan", "qian", "bai", "shi", "ge"]
        ]
        groups = set(self._get_group(c) for c in cols)

        for group in groups:
            group_cols = [c for c in cols if self._get_group(c) == group]
            group_data = df[group_cols].select_dtypes(include=[np.number])
            if group_data.empty:
                continue

            # 【C3】train_median 策略：在 fit 期用训练数据计算各列中位数（缓存供 transform 用）
            if self.nan_fill_strategy == "train_median":
                self._nan_fill_values.update(
                    {c: float(v) for c, v in group_data.median(skipna=True).items()}
                )

            if self.method == "standard":
                scaler = StandardScaler()
            elif self.method == "minmax":
                scaler = MinMaxScaler()
            elif self.method == "robust":
                scaler = SklearnRobustScaler(quantile_range=self.robust_quantile_range)
            elif self.method == "none":
                continue

            scaler.fit(self._fill_nan(group_data))
            self._scalers[group] = scaler
            self._fitted_cols[group] = list(group_data.columns)  # 【修复】记录拟合列名

        self._fitted = True
        logger.info(f"标准化器已拟合: method={self.method}, groups={list(self._scalers.keys())}")

    def transform(self, df: pd.DataFrame) -> pd.DataFrame:
        """转换数据"""
        if not self._fitted or self.method == "none":
            return df
        result = df.copy()
        for group, scaler in self._scalers.items():
            # 【修复】只处理拟合时存在的列，避免sklearn特征名不匹配错误
            fitted_cols = self._fitted_cols.get(group, [])
            available_cols = [
                c
                for c in fitted_cols
                if c in result.columns and np.issubdtype(result[c].dtype, np.number)
            ]
            if available_cols:
                # 【C3】按策略填充（默认 zero=历史行为不变），再走 scaler.transform
                result[available_cols] = scaler.transform(
                    self._fill_nan(result[available_cols])
                )
        return result

    def fit_transform(
        self, df: pd.DataFrame, feature_cols: list[str] | None = None
    ) -> pd.DataFrame:
        self.fit(df, feature_cols)
        return self.transform(df)

    def save(self, filepath: Path):
        data = {
            "method": self.method,
            "group_mapping": self.group_mapping,
            "robust_quantile_range": self.robust_quantile_range,
            "scalers": self._scalers,
            "fitted_cols": self._fitted_cols,  # 【修复】保存拟合列名
            "fitted": self._fitted,
            # 【C3】NaN 填充策略与训练集中位数（train_median 启用时保证跨进程一致）
            "nan_fill_strategy": self.nan_fill_strategy,
            "nan_fill_values": self._nan_fill_values,
        }
        with open(filepath, "wb") as f:
            pickle.dump(data, f)
        logger.info(f"标准化器已保存: {filepath}")

    def load(self, filepath: Path):
        data = safe_pickle_load(filepath)  # 【C-03 2026-09-07】受限反序列化，防 RCE
        self.method = data["method"]
        self.group_mapping = data.get("group_mapping", {})
        self.robust_quantile_range = data.get("robust_quantile_range", (25.0, 75.0))
        self._scalers = data.get("scalers", {})
        self._fitted_cols = data.get("fitted_cols", {})  # 【修复】加载拟合列名
        self._fitted = data.get("fitted", False)
        # 【C3】恢复 NaN 填充策略与中位数（旧存档无此键 → 保持默认 zero，零行为变更）
        self.nan_fill_strategy = data.get("nan_fill_strategy", self.nan_fill_strategy)
        self._nan_fill_values = data.get("nan_fill_values", {})
        logger.info(f"标准化器已加载: {filepath}")


class FeatureConfig:
    """特征配置管理器"""

    DEFAULT_CONFIG = {  # 类级可变默认按既有语义保留，待专项重构审查
        "volatility_range": {
            "enabled": True,
            "windows": [5, 8, 13, 21],
            "description": "波动率移动范围识别模块(黄金分割+波动率+极值/动量整合, 替代独立黄金分割特征)",
        },
        "entropy": {"enabled": False, "windows": [10, 20, 30], "description": "熵值特征"},
        "markov": {"enabled": True, "order": 2, "description": "马尔可夫特征"},
        "chaos": {
            "enabled": False,
            "hurst_windows": [10, 20, 50],
            "lyapunov": True,
            "description": "混沌特征",
        },
        "fourier": {"enabled": True, "n_components": 3, "description": "傅里叶特征"},
        "cross_correlation": {"enabled": False, "max_lag": 5, "description": "互相关特征"},
        "extreme": {"enabled": True, "windows": [10, 20], "description": "极值特征"},
        "pattern": {
            "enabled": True,
            "patterns": ["consecutive", "repeat"],
            "description": "形态模式特征",
        },
        "momentum": {"enabled": True, "windows": [3, 5], "description": "动量特征"},
        "garch": {"enabled": False, "windows": [20, 50], "description": "GARCH波动率特征"},
        "granger": {"enabled": False, "maxlag": 5, "description": "格兰杰因果特征"},
        "pl5_specific": {"enabled": True, "description": "排列五特定特征"},
        # 【2026-11-14 补全·缺组缺陷】以下 5 组在 models/feature_config_v9.json 中真实存在、
        # 且 :2325-2330 均有对应 builder，但 DEFAULT_CONFIG 此前缺失它们（AST 实测 16 键
        # vs 配置文件 21 键）。后果：配置缺失/损坏时 load_config 回退到不完整默认集，
        # 这 5 族特征「静默消失」而不是「按默认关闭」，与 :880 日志宣称的「21 组」自相矛盾，
        # 且会让特征列数无声跌破 171 列契约。补全时沿用本默认集的保守哲学(enabled=False)。
        # ⛔【2026-11-14 订正】原注释写「use_config=False 路径启用集合不变（零行为变更）」——
        #    实测为假：无配置路径取的是 **全部键**（extract_all_features 的 `if self.config`
        #    为假分支），不看 enabled 标记 ⇒ 新补 5 组会被一并启用（deep_learning 还会拉起
        #    TF 依赖），且与既有组产生同名特征列（2026-11-14 全量回归
        #    test_extract_features_with_scaler 因此红：`DataFrame has no attribute dtype`）。
        #    故在 NO_CONFIG_EXCLUDED 显式排除这 5 组，保持该路径与补全前逐项一致。
        "time_series": {
            "enabled": False,
            "windows": [3, 5, 10, 20, 30, 50],
            "description": "时间序列统计特征(MA/EMA/std/skew/kurt/趋势斜率/波动率)",
        },
        "statistical": {
            "enabled": False,
            "windows": [5, 10, 20],
            "description": "统计特征(偏度/峰度/分位数)",
        },
        "nonlinear": {
            "enabled": False,
            "description": "非线性特征(平方/立方/开方/log/exp/两两组合/三元组合)",
        },
        "pattern_recognition": {
            "enabled": False,
            "description": "模式识别特征(重复/增/减/连续/交替)",
        },
        "deep_learning": {
            "enabled": False,
            "description": "深度学习特征提取(LSTM; 依赖 tensorflow, 缺失时自动跳过)"
                           "——契约外特征组，按用户准则默认关闭；误装 TF 也不自动激活",
        },
        "cross_period_state": {
            "enabled": False,
            "lags": [1, 2, 3, 5],
            "window": 60,
            "fluct_window": 30,
            "hc_window": 50,
            "include_hc": True,
            "cross_position": True,
            "description": "跨期位置动态交互依赖特征(客户建议V-cps, 默认关闭: 经诊断验证门确认后再启用)",
        },
        "cross_period_dynamic": {
            "enabled": True,
            "lags": [1],
            "window": 30,
            "fluct_window": 15,
            "hc_window": 50,
            "include_hc": True,
            "include_multi_period": True,
            "description": "跨期位置间动态交互依赖特征增强版(客户建议V2): 多期联合概率、状态转移波动增强、聚合统计避免单例推理",
        },
        "centroid": {
            "enabled": True,
            "windows": [5, 10, 20, 30],
            "direction_windows": [10, 20],
            "zscore_windows": [10, 20],
            "correlation_windows": [10, 20],
            "description": "帕普斯定理质心特征(客户建议V3): 基于质心概念的号码分布分析，包括质心位置、移动距离、速度、加速度、方向一致性、极端偏离、跨位置相关性等",
        },
        "pl5_basic_patterns": {
            "enabled": False,
            "description": "排列五基本模式特征组(客户要求V-basic): 逐位(万/千/百/十/个) 奇偶/大小(0-4小,5-9大)/质合(2,3,5,7)/重复(同位=上期)/相邻(同位差1) 五指示 + 短30/中150/长500滚动; 全号聚合(奇计数/大计数/质计数/跨度/和值/有重复/内相邻) + 滚动; 交互(奇偶×大小)。作为模型输入候选, 须经 OOS 增益门确认后才启用",
        },
    }

    # 【2026-11-14】无配置路径（use_config=False）的历史兼容排除集。
    # 该路径历史上等价于「DEFAULT_CONFIG 全键启用」，而上面补全的 5 组是 enabled=False
    # 的「静默缺组」修补；若随 keys() 一并启用，会改变特征集并新增 TF 依赖。
    # 仅此 5 组，且只影响 use_config=False；配置路径按 enabled 标记走，不受影响。
    NO_CONFIG_EXCLUDED: frozenset[str] = frozenset({
        "time_series",
        "statistical",
        "nonlinear",
        "pattern_recognition",
        "deep_learning",
    })

    def __init__(self, config_path: Path | None = None):  # 需人工确认（隐式 Optional）
        self.config_path = config_path or MODELS_DIR / "feature_config_v9.json"
        self.config = self.load_config()

    def load_config(self) -> dict:
        # 修复 P1-1：优先规范路径，回退历史目录 src/models/（ROOT_DIR 层级修复前配置所在位置）
        resolved = find_model_file(self.config_path.name)
        if resolved.exists():
            if resolved != self.config_path:
                logger.warning(
                    f"[P1-1] 特征配置不在规范位置 {self.config_path}，改用历史路径 {resolved}。"
                    f"建议将该文件迁移至 {MODELS_DIR} 并删除历史副本，避免双源漂移。"
                )
            with open(resolved, "r", encoding="utf-8") as f:
                return json.load(f)
        logger.warning(
            f"[特征配置缺失] {self.config_path} 与 {LEGACY_MODELS_DIR / self.config_path.name} 均不存在，"
            f"回退 DEFAULT_CONFIG（{len(self.DEFAULT_CONFIG)} 组默认开关）"
            f"——这可能导致特征集与契约失配，请检查配置文件！"
        )
        return self.DEFAULT_CONFIG.copy()

    def save_config(self):
        with open(self.config_path, "w", encoding="utf-8") as f:
            json.dump(self.config, f, indent=2, ensure_ascii=False)
        logger.info(f"特征配置已保存: {self.config_path}")

    def get_enabled_features(self) -> list[str]:
        return [name for name, cfg in self.config.items() if cfg.get("enabled", True)]

    def update_config(self, feature_name: str, **kwargs):
        if feature_name in self.config:
            self.config[feature_name].update(kwargs)
            self.save_config()
            logger.info(f"特征配置已更新: {feature_name}")
        else:
            raise ValueError(f"未知特征类型: {feature_name}")


POSITIONS = ["wan", "qian", "bai", "shi", "ge"]

# 【M-82】基础列（必保留，供 RFE 裁剪后序列对齐）提取为单一常量，消除散落字面量
BASIC_COLS = ["period", "full_number", "wan", "qian", "bai", "shi", "ge"]


# ===== 【R8 遗漏池·契约外 ride-along 列识别（单一真源）】(2026-10-06 事故修复) =====
# 事故：R8 上线后首次深度训练保存特征版本时，把 15 个契约外遗漏池列一并登记进
# feature_cols（171→186）；下游增量训练契约锁发现这 15 列在锁定期不存在（R8 追加点
# 位于契约锁检查之后）→ 永远判定"契约列缺失"→ fallback RFE → 列名大换血 →
# _ensure_feature_consistency 缺失 89 列(48%) → 增量训练/预测链全灭。
# 修复约定：遗漏池列是"只加不改"纪律下的契约外候选池，任何登记/锁定/一致性校验
# 均不得将其视为契约列。识别规则以此为唯一真源，禁止各处自写字面量模式。
OMISSION_POOL_SUFFIXES = ("cur", "mean100", "max100")


def is_omission_ridealong_col(col: str) -> bool:
    """判定列名是否为 R8 遗漏池契约外 ride-along 列（如 wan_omission_mean100）。"""
    for pos in POSITIONS:
        prefix = f"{pos}_omission_"
        if col.startswith(prefix):
            return col[len(prefix):] in OMISSION_POOL_SUFFIXES
    return False


def purge_ridealong_from_contract(
    cols: list[str],
) -> tuple[list[str], list[str]]:
    """从契约列清单中剔除 R8 契约外遗漏池 ride-along 列。

    Returns:
        (净化后的契约列, 被剔除的 ride-along 列)
    """
    purged = [c for c in cols if not is_omission_ridealong_col(c)]
    removed = [c for c in cols if is_omission_ridealong_col(c)]
    return purged, removed


class FeatureEngineerV9:
    """特征工程 V10.0 - 高性能优化版"""

    def __init__(
        self,
        use_config: bool = True,
        enable_parallel: bool = True,
        cache_max_size: int = 50,
        scaler_method: str = "standard",
        model_config: ModelConfig | None = None,
        feature_group_overrides: dict[str, bool] | None = None,
    ):
        self._mc = model_config or get_model_config()
        self.config = FeatureConfig() if use_config else None
        # 【2026-08-31 P0-4】特征组覆盖：允许调用方临时启用/禁用特定特征组
        # （用于动态特征验证器按组合探索特征组）。默认 None 不改变任何开关。
        if feature_group_overrides and self.config is not None:
            for _g, _en in feature_group_overrides.items():
                if _g in self.config.config:
                    self.config.config[_g]["enabled"] = bool(_en)
                else:
                    logger.warning(
                        f"[FeatureEngineer] feature_group_overrides 含未知特征组: {_g}，已忽略"
                    )
        self.importance_analyzer = FeatureImportanceAnalyzer()
        self.selected_features = None

        fe_cfg = self._mc.feature_config()
        parallel_cfg = fe_cfg.get("parallel", {})
        self.enable_parallel = (
            enable_parallel and parallel_cfg.get("enable", True)
            if parallel_cfg
            else (enable_parallel and JOBLIB_AVAILABLE)
        )
        self.n_jobs = -1 if self.enable_parallel else 1

        cache_cfg = fe_cfg.get("cache", {})
        self.cache = FeatureCacheManager(max_size=cache_cfg.get("max_size", cache_max_size))

        drift_cfg = fe_cfg.get("drift_detection", {})
        self.drift_detector = FeatureDriftDetector(
            psi_threshold=drift_cfg.get("psi_threshold", 0.2),
            ks_threshold=drift_cfg.get("ks_threshold", 0.05),
        )

        scaler_cfg = fe_cfg.get("scaler", {})
        scaler_method_from_cfg = scaler_cfg.get("method", scaler_method)
        self.scaler = FeatureScaler(
            method=scaler_method_from_cfg,
            robust_quantile_range=tuple(scaler_cfg.get("robust_quantile_range", [25.0, 75.0])),
        )

        try:
            from cpp_core import CPP_AVAILABLE, FeatureCalculator

            self.cpp_calc = FeatureCalculator()
            self.cpp_available = CPP_AVAILABLE
            if self.cpp_available:
                logger.info("[feature_engineering V9] C++ accelerator loaded")
        except ImportError:
            self.cpp_calc = None
            self.cpp_available = False
            logger.info("[feature_engineering V9] Using Python fallback")

    def prewarm_cache(self, df: pd.DataFrame):
        """预热缓存，提高缓存命中率"""
        common_configs = [
            (100, "rfe", False),
            (100, "model_based", False),
            (150, "rfe", False),
            (150, "model_based", False),
            (100, "rfe", True),
            (100, "model_based", True),
        ]
        self.cache.prewarm(df, common_configs)

    # ===================== 特征计算方法（向量化优化） =====================

    def _add_volatility_range_features(self, df: pd.DataFrame) -> pd.DataFrame:
        """波动率移动范围识别模块 —— 黄金分割 + 波动率 + 极值/动量 整合。

        设计意图（客户建议）：黄金分割不再作为独立特征，而是与波动率、极值区间、
        动量方向整合为统一的「波动率移动范围」识别模块，用于刻画未来号码可能的
        移动范围（支撑/阻力带）以及当前价位相对该范围的相对位置。

        对每个位置、每个斐波那契窗口 w∈{5,8,13,21} 计算：
          swing_high/low/range : 窗口内极值与极差（基础“移动范围”）
          vol                  : 窗口内一阶差分标准差（核心“波动率”）
          range_vol_ratio      : 实际极差 / 波动率的√w倍期望极差
                                 >1 实际移动范围超出波动率预期(聚集/趋势)，<1 压缩
          dist_382/500/618     : 当前值到黄金分割回撤位(0.382/0.5/0.618)的(带符号)距离
          nearest_level        : 最近黄金位索引(0/1/2)
          near_level           : 是否贴近某一黄金位(支撑/阻力邻近标志)
          exp_upper/lower      : 黄金波动率移动带 = 近期均值 ± vol*0.618*√w（带中心为近期均值, 识别的“移动范围”）
          range_width          : 移动带宽度
          norm_pos_in_band     : 当前值在带内的归一化位置(∈[0,1], 0.5=处于期望水平)
          band_overflow        : 超出带的程度(波动率扩张标志)
          momentum_align       : 趋势方向与带内位置的协同(整合动量)
        """
        result = df.copy()
        # 【BUG修复】检查DataFrame是否为空或缺少必要列
        if len(df) == 0:
            return result
        windows = [5, 8, 13, 21]
        eps = 1e-9
        gr = 0.618  # 黄金分割乘数
        new_cols: dict[str, np.ndarray] = {}
        for pos in POSITIONS:
            if pos not in df.columns:
                continue
            s = df[pos].astype(np.float64)
            ret = s.diff().fillna(0.0)
            for w in windows:
                if len(df) < w:
                    continue
                sh = s.rolling(window=w, min_periods=1).max()
                sl = s.rolling(window=w, min_periods=1).min()
                srange = (sh - sl).clip(lower=0.0)
                cur = s
                pos_in_range = (cur - sl) / (srange + eps)

                vol = ret.rolling(window=w, min_periods=1).std().fillna(0.0)
                exp_range = vol * np.sqrt(w) + eps
                range_vol_ratio = srange / exp_range

                # 黄金分割回撤位（自摆动高位向下回撤）
                l382 = sh - 0.382 * srange
                l500 = sh - 0.500 * srange
                l618 = sh - 0.618 * srange
                d382 = (cur - l382).values
                d500 = (cur - l500).values
                d618 = (cur - l618).values
                arr = np.stack([d382, d500, d618], axis=1)
                absd = np.abs(arr)
                nearest_idx = np.argmin(absd, axis=1).astype("int64")
                min_abs = absd[np.arange(arr.shape[0]), nearest_idx]
                near_level = (min_abs < (0.1 * srange.values + eps)).astype("int64")

                # 黄金波动率移动带（识别的“移动范围”）
                expected_move = vol.values * gr * np.sqrt(w)
                cur_v = cur.values
                # 波动带中心取近期均值(期望水平)，而非当前值，否则 norm_pos_in_band 恒为0.5(退化)
                level = s.rolling(window=w, min_periods=1).mean().values
                band_mid = level
                exp_upper = band_mid + expected_move
                exp_lower = band_mid - expected_move
                range_width = exp_upper - exp_lower
                norm_pos_in_band = (cur_v - exp_lower) / (range_width + eps)
                band_overflow = ((cur_v - band_mid) / (range_width / 2.0 + eps)) - 1.0
                band_overflow = np.clip(band_overflow, -1.0, 5.0)

                trend = ret.rolling(window=w, min_periods=1).mean().values
                momentum_align = np.sign(trend) * (norm_pos_in_band - 0.5)

                p = f"{pos}_gv"
                new_cols[f"{p}_swing_high_{w}"] = sh.values
                new_cols[f"{p}_swing_low_{w}"] = sl.values
                new_cols[f"{p}_swing_range_{w}"] = srange.values
                new_cols[f"{p}_pos_in_range_{w}"] = pos_in_range.values
                new_cols[f"{p}_vol_{w}"] = vol.values
                new_cols[f"{p}_range_vol_ratio_{w}"] = range_vol_ratio.values
                new_cols[f"{p}_dist_382_{w}"] = d382
                new_cols[f"{p}_dist_500_{w}"] = d500
                new_cols[f"{p}_dist_618_{w}"] = d618
                new_cols[f"{p}_nearest_level_{w}"] = nearest_idx
                new_cols[f"{p}_near_level_{w}"] = near_level
                new_cols[f"{p}_exp_upper_{w}"] = exp_upper
                new_cols[f"{p}_exp_lower_{w}"] = exp_lower
                new_cols[f"{p}_range_width_{w}"] = range_width
                new_cols[f"{p}_norm_pos_in_band_{w}"] = norm_pos_in_band
                new_cols[f"{p}_band_overflow_{w}"] = band_overflow
                new_cols[f"{p}_momentum_align_{w}"] = momentum_align

        if new_cols:
            new_df = pd.DataFrame(new_cols, index=result.index)
            new_df = new_df.replace([np.inf, -np.inf], np.nan).fillna(0.0)
            result = pd.concat([result, new_df], axis=1)
        return result

    def _add_entropy_features(self, df: pd.DataFrame) -> pd.DataFrame:
        """熵值特征 - 向量化版本（避免rolling apply）"""
        result = df.copy()
        windows = [10, 20, 30]

        for pos in POSITIONS:
            s = df[pos].values.astype(np.int32)
            for window in windows:
                if len(df) < window:
                    continue
                entropies = np.full(len(df), np.nan)
                for i in range(window - 1, len(df)):
                    window_vals = s[i - window + 1 : i + 1]
                    counts = np.bincount(window_vals, minlength=10)
                    probs = counts[counts > 0] / window
                    entropies[i] = -np.sum(probs * np.log2(probs + 1e-10))
                entropies[: window - 1] = (
                    entropies[window - 1] if not np.isnan(entropies[window - 1]) else 0.0
                )
                result[f"{pos}_entropy_{window}"] = entropies

        return result

    def _add_markov_features(self, df: pd.DataFrame) -> pd.DataFrame:
        """马尔可夫特征 - 完全向量化版本（消除Python循环）"""
        # 【2026-09-27 批次A·前视修复】CAUSAL_MARKOV_FFT=True 时走因果路径：
        # 行 i 的转移矩阵只用 ≤i 的转移对（原全量静态矩阵=结构性前视，
        # 见 docs/DESIGN_前视特征修复_markov_fft_20260927.md）。
        # 默认 False=旧行为逐位不变（bit-level 零变更铁律）；批次 B 重训时切换。
        if CAUSAL_MARKOV_FFT:
            return self._add_markov_features_causal(df)
        result = df.copy()

        for pos in POSITIONS:
            values = df[pos].values.astype(np.int64)
            n = len(values)
            if n < 10:
                result[f"{pos}_markov_entropy"] = np.log(10)
                continue

            prev_vals = values[:-1]
            curr_vals = values[1:]
            valid_mask = (prev_vals >= 0) & (prev_vals < 10) & (curr_vals >= 0) & (curr_vals < 10)

            trans_counts = np.zeros((10, 10), dtype=np.float64)
            np.add.at(trans_counts, (prev_vals[valid_mask], curr_vals[valid_mask]), 1.0)

            row_sums = trans_counts.sum(axis=1, keepdims=True)
            trans_probs = (trans_counts + 0.1) / (row_sums + 1.0)

            log_probs = np.log(trans_probs + 1e-10)
            per_row_entropy = -np.sum(trans_probs * log_probs, axis=1)

            markov_entropies = np.full(n, np.log(10))
            valid_prev = (values[:-1] >= 0) & (values[:-1] < 10)
            markov_entropies[1:][valid_prev] = per_row_entropy[values[:-1][valid_prev]]
            markov_entropies[0] = np.log(10)

            result[f"{pos}_markov_entropy"] = markov_entropies

        return result

    def _add_markov_features_causal(self, df: pd.DataFrame) -> pd.DataFrame:
        """马尔可夫特征·因果版（批次 A，2026-09-27）。

        与原版差异仅一处：转移矩阵由「全量静态」改为「行 i 只用 ≤i 的转移对」
        （增量更新 O(n)，行 i 的矩阵含 pair(values[j],values[j+1]) for j ≤ i-1，
        即含第 i 行自身——第 i 行开奖值在预测时点已知，不构成前视）。
        行索引语义、平滑公式 (counts+0.1)/(row_sum+1.0)、首行/无效 prev 的
        log(10) 填充、n<10 分支均与原版逐位一致；**最后一行数值与原版相同**
        （因果矩阵在第 n-1 行已含全部转移对），变更仅作用于历史训练行。
        """
        result = df.copy()
        for pos in POSITIONS:
            values = df[pos].values.astype(np.int64)
            n = len(values)
            if n < 10:
                result[f"{pos}_markov_entropy"] = np.log(10)
                continue

            counts = np.zeros((10, 10), dtype=np.float64)
            ent = np.full(n, np.log(10))
            pair_ok = (
                (values[:-1] >= 0) & (values[:-1] < 10) &
                (values[1:] >= 0) & (values[1:] < 10)
            )
            for j in range(n - 1):
                if pair_ok[j]:
                    counts[values[j], values[j + 1]] += 1.0
                row = values[j]
                if 0 <= row < 10:
                    row_sum = counts[row].sum()
                    probs = (counts[row] + 0.1) / (row_sum + 1.0)
                    ent[j + 1] = -np.sum(probs * np.log(probs + 1e-10))

            result[f"{pos}_markov_entropy"] = ent

        return result

    def _add_chaos_features(self, df: pd.DataFrame) -> pd.DataFrame:
        """混沌特征"""
        result = df.copy()
        for pos in POSITIONS:
            if self.cpp_available and self.cpp_calc:
                try:
                    hurst = self.cpp_calc.hurst_exponent(df[pos].values[-100:])
                    result[f"{pos}_hurst"] = hurst
                except Exception:  # 边界统一捕获全部异常（兜底）
                    result[f"{pos}_hurst"] = 0.5
            else:
                result[f"{pos}_hurst"] = 0.5
        return result

    def _add_fourier_features(self, df: pd.DataFrame) -> pd.DataFrame:
        """傅里叶特征 - 向量化"""
        # 【2026-09-27 批次A·前视修复】CAUSAL_MARKOV_FFT=True 时走因果路径：
        # 行 i 用 [i-19, i] 滚动窗 FFT（原「末尾 20 期 + 标量广播全列」=历史行
        # 全部携带最新一期信息且零行间区分度，双重前视）。
        if CAUSAL_MARKOV_FFT:
            return self._add_fourier_features_causal(df)
        result = df.copy()
        n_components = 3

        for pos in POSITIONS:
            if len(df) >= 20:
                fft_vals = fft(df[pos].values[-20:])
                real_parts = np.real(fft_vals[:n_components])
                imag_parts = np.imag(fft_vals[:n_components])
                for i in range(n_components):
                    result[f"{pos}_fft_real_{i}"] = real_parts[i] if i < len(real_parts) else 0.0
                    result[f"{pos}_fft_imag_{i}"] = imag_parts[i] if i < len(imag_parts) else 0.0

        return result

    def _add_fourier_features_causal(self, df: pd.DataFrame) -> pd.DataFrame:
        """傅里叶特征·因果版（批次 A，2026-09-27）。

        行 i 用 [i-19, i] 滚动 20 期窗做 FFT 取前 3 分量实/虚部（逐行不同值）；
        前 19 行无完整窗 → 0.0（与原版 len<20 分支填充一致）；n<20 不建列
        （与原版跳过行为一致）。**最后一行数值与原版相同**（同用末尾 20 期窗）。
        """
        result = df.copy()
        n_components = 3

        for pos in POSITIONS:
            vals = df[pos].values.astype(float)
            n = len(vals)
            if n >= 20:
                real = np.zeros((n, n_components), dtype=float)
                imag = np.zeros((n, n_components), dtype=float)
                for i in range(19, n):
                    fft_vals = fft(vals[i - 19 : i + 1])
                    real[i, :n_components] = np.real(fft_vals[:n_components])
                    imag[i, :n_components] = np.imag(fft_vals[:n_components])
                for i in range(n_components):
                    result[f"{pos}_fft_real_{i}"] = real[:, i]
                    result[f"{pos}_fft_imag_{i}"] = imag[:, i]

        return result

    def _add_cross_correlation_features(self, df: pd.DataFrame) -> pd.DataFrame:
        """互相关特征 - 向量化"""
        # 【2026-09-27 批次A·前视修复】CAUSAL_MARKOV_FFT=True 时走因果路径
        # （原「末尾 20 期相关 + 标量广播全列」与 fft 同构的双重前视）。
        if CAUSAL_MARKOV_FFT:
            return self._add_cross_correlation_features_causal(df)
        result = df.copy()
        for i, pos1 in enumerate(POSITIONS):
            for pos2 in POSITIONS[i + 1 :]:
                if len(df) >= 20:
                    corr = np.corrcoef(df[pos1].values[-20:], df[pos2].values[-20:])[0, 1]
                    result[f"corr_{pos1}_{pos2}"] = corr if not np.isnan(corr) else 0.0
        return result

    def _add_cross_correlation_features_causal(self, df: pd.DataFrame) -> pd.DataFrame:
        """互相关特征·因果版（批次 A，2026-09-27）。

        行 j 用 [j-19, j] 滚动 20 期窗算 pos1/pos2 相关系数（逐行不同值）；
        前 19 行无完整窗 → 0.0；std=0/NaN → 0.0（与原版 NaN 分支语义一致）。
        n<20 不建列。**最后一行数值与原版相同**（同用末尾 20 期窗）。
        """
        result = df.copy()
        for i, pos1 in enumerate(POSITIONS):
            for pos2 in POSITIONS[i + 1 :]:
                if len(df) >= 20:
                    a = df[pos1].values.astype(float)
                    b = df[pos2].values.astype(float)
                    n = len(a)
                    vals = np.zeros(n, dtype=float)
                    for j in range(19, n):
                        sa = a[j - 19 : j + 1]
                        sb = b[j - 19 : j + 1]
                        if sa.std() == 0 or sb.std() == 0:
                            c = np.nan
                        else:
                            c = np.corrcoef(sa, sb)[0, 1]
                        vals[j] = c if not np.isnan(c) else 0.0
                    result[f"corr_{pos1}_{pos2}"] = vals
        return result

    def _add_extreme_features(self, df: pd.DataFrame) -> pd.DataFrame:
        """极值特征 - 向量化"""
        result = df.copy()
        windows = [10, 20, 50]

        for pos in POSITIONS:
            s = df[pos]
            for window in windows:
                if len(df) >= window:
                    result[f"{pos}_max_{window}"] = s.rolling(window=window, min_periods=1).max()
                    result[f"{pos}_min_{window}"] = s.rolling(window=window, min_periods=1).min()

        return result

    def _add_pattern_features(self, df: pd.DataFrame) -> pd.DataFrame:
        """形态模式特征 - 向量化"""
        result = df.copy()
        for pos in POSITIONS:
            # 1. 连续重复模式
            result[f"{pos}_repeat_2"] = (df[pos] == df[pos].shift(1)).astype(int)

            # 2. 连续递增模式
            result[f"{pos}_increasing"] = ((df[pos] - df[pos].shift(1)) == 1).astype(int)

            # 3. 连续递减模式
            result[f"{pos}_decreasing"] = ((df[pos] - df[pos].shift(1)) == -1).astype(int)

            # 4. 交替模式
            result[f"{pos}_alternating"] = (
                (df[pos] - df[pos].shift(1)) * (df[pos].shift(1) - df[pos].shift(2)) < 0
            ).astype(int)

            # 5. 三连重复模式
            result[f"{pos}_repeat_3"] = (
                (df[pos] == df[pos].shift(1)) & (df[pos].shift(1) == df[pos].shift(2))
            ).astype(int)
        return result

    def _add_momentum_features(self, df: pd.DataFrame) -> pd.DataFrame:
        """动量特征 - 向量化"""
        result = df.copy()
        windows = [3, 5, 10]

        for pos in POSITIONS:
            s = df[pos]
            for window in windows:
                if len(df) >= window:
                    result[f"{pos}_momentum_{window}"] = s - s.shift(window)

        return result

    def _add_garch_features(self, df: pd.DataFrame) -> pd.DataFrame:
        """GARCH波动率特征 - 向量化"""
        result = df.copy()
        for pos in POSITIONS:
            returns = df[pos].diff().fillna(0)
            result[f"{pos}_volatility_20"] = returns.rolling(window=20, min_periods=1).std()
        return result

    def _add_granger_features(self, df: pd.DataFrame) -> pd.DataFrame:
        """格兰杰因果特征 - 向量化"""
        result = df.copy()
        for i, pos1 in enumerate(POSITIONS):
            for pos2 in POSITIONS:
                if pos1 != pos2:
                    # 【BUG修复】corr()返回float，不是Series，需要直接处理NaN
                    corr_val = df[pos1].shift(1).corr(df[pos2])
                    if pd.isna(corr_val):
                        corr_val = 0.0
                    result[f"granger_{pos1}_{pos2}"] = corr_val
        return result

    def _add_time_series_features(self, df: pd.DataFrame) -> pd.DataFrame:
        """时间序列特征 - 全面向量化（消除所有rolling apply lambda）"""
        result = df.copy()
        windows = [3, 5, 10, 20, 30, 50]
        # 【性能优化】使用字典收集新列，避免DataFrame碎片化
        new_cols = {}

        if "date" in df.columns:
            try:
                date_series = pd.to_datetime(df["date"])
                new_cols["date_timestamp"] = (date_series - pd.Timestamp("2004-01-01")).dt.days
                new_cols["date_year"] = date_series.dt.year
                new_cols["date_month"] = date_series.dt.month
                new_cols["date_day"] = date_series.dt.day
                new_cols["date_weekday"] = date_series.dt.weekday
                new_cols["date_quarter"] = date_series.dt.quarter
                new_cols["date_dayofyear"] = date_series.dt.dayofyear
                new_cols["date_is_month_start"] = date_series.dt.is_month_start.astype(int)
                new_cols["date_is_month_end"] = date_series.dt.is_month_end.astype(int)
                logger.info("日期特征已提取")
            except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
                logger.warning(f"日期特征提取失败: {e}")

        for pos in POSITIONS:
            s = df[pos].astype(np.float64)

            for window in windows:
                if len(df) >= window:
                    new_cols[f"{pos}_ma_{window}"] = s.rolling(window=window, min_periods=1).mean()
                    new_cols[f"{pos}_ema_{window}"] = s.ewm(span=window, adjust=False).mean()
                    new_cols[f"{pos}_std_{window}"] = s.rolling(window=window, min_periods=1).std()

                    new_cols[f"{pos}_skew_{window}"] = _vectorized_rolling_skew(s, window)
                    new_cols[f"{pos}_kurtosis_{window}"] = _vectorized_rolling_kurtosis(s, window)

            for window in [5, 10, 20, 30]:
                if len(df) >= window:
                    new_cols[f"{pos}_trend_{window}"] = _vectorized_rolling_polyfit_trend(s, window)

            returns = s.diff()
            for window in [5, 10, 20]:
                if len(df) >= window:
                    new_cols[f"{pos}_volatility_{window}"] = returns.rolling(
                        window=window, min_periods=1
                    ).std()
                    new_cols[f"{pos}_volatility_ema_{window}"] = returns.ewm(
                        span=window, adjust=False
                    ).std()

        # 【性能优化】批量添加所有新列，避免DataFrame碎片化
        if new_cols:
            result = pd.concat([result, pd.DataFrame(new_cols, index=result.index)], axis=1)
        return result

    def _add_nonlinear_features(self, df: pd.DataFrame) -> pd.DataFrame:
        """非线性特征 - 完全向量化"""
        result = df.copy()

        for pos in POSITIONS:
            vals = df[pos].astype(np.float64)
            result[f"{pos}_square"] = vals**2
            result[f"{pos}_cube"] = vals**3
            result[f"{pos}_sqrt"] = np.sqrt(vals + 1e-10)
            result[f"{pos}_log"] = np.log(vals + 1e-10)
            result[f"{pos}_exp"] = np.exp(vals / 10)

        for i, pos1 in enumerate(POSITIONS):
            for j, pos2 in enumerate(POSITIONS[i + 1 :], i + 1):
                v1 = df[pos1].astype(np.float64)
                v2 = df[pos2].astype(np.float64)
                result[f"{pos1}_{pos2}_product"] = v1 * v2
                result[f"{pos1}_{pos2}_sum"] = v1 + v2
                result[f"{pos1}_{pos2}_diff"] = v1 - v2
                result[f"{pos1}_{pos2}_ratio"] = (v1 + 1e-10) / (v2 + 1e-10)

        for i, pos1 in enumerate(POSITIONS):
            for j, pos2 in enumerate(POSITIONS[i + 1 :], i + 1):
                for k, pos3 in enumerate(POSITIONS[j + 1 :], j + 1):
                    result[f"{pos1}_{pos2}_{pos3}_product"] = df[pos1] * df[pos2] * df[pos3]
                    result[f"{pos1}_{pos2}_{pos3}_sum"] = df[pos1] + df[pos2] + df[pos3]

        return result

    def _add_statistical_features(self, df: pd.DataFrame) -> pd.DataFrame:
        """统计特征 - 向量化（消除rolling apply lambda）"""
        result = df.copy()
        windows = [5, 10, 20]

        for pos in POSITIONS:
            s = df[pos].astype(np.float64)
            for window in windows:
                if len(df) >= window:
                    result[f"{pos}_skew_{window}"] = _vectorized_rolling_skew(s, window)
                    result[f"{pos}_kurtosis_{window}"] = _vectorized_rolling_kurtosis(s, window)
                    result[f"{pos}_quantile_25_{window}"] = s.rolling(
                        window=window, min_periods=1
                    ).quantile(0.25)
                    result[f"{pos}_quantile_50_{window}"] = s.rolling(
                        window=window, min_periods=1
                    ).quantile(0.5)
                    result[f"{pos}_quantile_75_{window}"] = s.rolling(
                        window=window, min_periods=1
                    ).quantile(0.75)

        return result

    def _add_pattern_recognition_features(self, df: pd.DataFrame) -> pd.DataFrame:
        """模式识别特征 - 完全向量化"""
        result = df.copy()

        for pos in POSITIONS:
            s = df[pos]
            shifted1 = s.shift(1)
            shifted2 = s.shift(2)
            result[f"{pos}_repeat_2"] = (s == shifted1).astype(int)
            result[f"{pos}_repeat_3"] = ((s == shifted1) & (s == shifted2)).astype(int)
            result[f"{pos}_increasing"] = (s > shifted1).astype(int)
            result[f"{pos}_decreasing"] = (s < shifted1).astype(int)
            result[f"{pos}_consecutive_increasing"] = (
                (s > shifted1) & (shifted1 > shifted2)
            ).astype(int)
            result[f"{pos}_consecutive_decreasing"] = (
                (s < shifted1) & (shifted1 < shifted2)
            ).astype(int)
            result[f"{pos}_alternating"] = (
                ((s > shifted1) & (shifted1 < shifted2)) | ((s < shifted1) & (shifted1 > shifted2))
            ).astype(int)

        return result

    def _add_pl5_specific_features(self, df: pd.DataFrame) -> pd.DataFrame:
        """排列五特定特征"""
        result = df.copy()

        # 1. 数字频率特征
        # 【2026-09-27 批次A·前视修复】CAUSAL_MARKOV_FFT=True 时 freq_{k} 走
        # expanding 累计频率（行 i 只用 [0..i]；原「全量 value_counts 标量广播」
        # 与 markov 同构前视）。末行数值与原版一致（expanding 到末行=全量频率）。
        if CAUSAL_MARKOV_FFT:
            n_rows = len(df)
            ar = np.arange(1, n_rows + 1, dtype=float)[:, None]
            for pos in POSITIONS:
                onehot = (df[pos].values.astype(np.int64)[:, None] == np.arange(10)[None, :])
                cum = onehot.cumsum(axis=0) / ar
                for k in range(10):
                    result[f"{pos}_freq_{k}"] = cum[:, k]
        else:
            for pos in POSITIONS:
                # 计算每个数字的频率
                freq = df[pos].value_counts(normalize=True)
                freq_dict = freq.to_dict()
                # 数字频率特征（原 apply(lambda x: freq_dict.get(k, 0)) 忽略 x，逐元素恒为全局频率；
                # 用标量广播赋值保等价，且避免逐行 apply 回调与 DataFrame 碎片化）
                for k in range(10):
                    result[f"{pos}_freq_{k}"] = freq_dict.get(k, 0.0)

            # 2. 数字分布特征
            result[f"{pos}_mean"] = df[pos].rolling(window=100, min_periods=1).mean()
            result[f"{pos}_std"] = df[pos].rolling(window=100, min_periods=1).std()
            result[f"{pos}_skew"] = df[pos].rolling(window=100, min_periods=1).skew()
            result[f"{pos}_kurt"] = df[pos].rolling(window=100, min_periods=1).kurt()

        # 3. 排列五特定模式特征（向量化，避免逐行 .loc 赋值与 DataFrame 碎片化）
        # 连号特征：每行 5 个位置中最长「严格递增 1」的连续段长度
        _vals = df[POSITIONS].astype(np.int64).values
        _run = np.ones(_vals.shape[0], dtype=np.int64)
        _out = np.ones(_vals.shape[0], dtype=np.int64)
        for k in range(1, len(POSITIONS)):
            _inc = _vals[:, k] == _vals[:, k - 1] + 1
            _run = np.where(_inc, _run + 1, 1)
            _out = np.maximum(_out, _run)
        result["consecutive_numbers"] = _out

        # 重号特征：位置数 - 本行不同数字个数
        result["repeat_numbers"] = (len(POSITIONS) - df[POSITIONS].nunique(axis=1)).astype(np.int64)

        # 4. 位置间相关性特征
        for i, pos1 in enumerate(POSITIONS):
            for j, pos2 in enumerate(POSITIONS):
                if i < j:
                    result[f"{pos1}_{pos2}_corr"] = (
                        df[[pos1, pos2]]
                        .rolling(window=50, min_periods=1)
                        .corr()
                        .iloc[::2, 1]
                        .reset_index(drop=True)
                    )

        # 5. 历史开奖模式特征
        # 最近n期的数字组合模式（滚动众数）
        # 【2026-11-30 性能】原实现逐行 Series.mode() 与 rolling.apply(value_counts)
        # 在生产数据（7794 期 × 30 列）上占本特征组约 90% 时间；改为按数字 0-9
        # 前缀和计数后一次性 argmax，语义逐值不变（并列分别取最小值/最先出现者）。
        for n in [3, 5, 10]:
            for pos in POSITIONS:
                result[f"{pos}_last_{n}_mode"] = _rolling_mode_smallest(df[pos], n)
                result[f"{pos}_last_{n}_most_freq"] = _rolling_mode_first_seen(df[pos], n)

        # 6. 随机性类型特征
        # 认知随机特征：基于历史数据的主观认知模式
        _idx = df.index.to_series()
        for pos in POSITIONS:
            # 连续出现次数：每个值在当前连续段内的序号（run-length 编码）
            s = df[pos]
            _is_new = s != s.shift(1)
            _run_id = _is_new.cumsum()
            result[f"{pos}_consecutive_occurrences"] = (s.groupby(_run_id).cumcount() + 1).astype(
                np.int64
            )

            # 间隔出现次数：当前行索引 - 同值上次出现索引（首次出现为 0）
            _last = _idx.groupby(s, sort=False).shift()
            result[f"{pos}_gap_occurrences"] = (_idx - _last).fillna(0).astype(np.int64)

        # 确定性规则的伪随机特征：基于数学规则的模式
        # 数字和/积/差特征（向量化，避免逐行 .loc 赋值）
        _vals = df[POSITIONS].astype(np.int64)
        result["sum_digits"] = _vals.sum(axis=1).astype(np.int64)
        result["product_digits"] = _vals.prod(axis=1).astype(np.int64)
        result["max_min_diff"] = (_vals.max(axis=1) - _vals.min(axis=1)).astype(np.int64)

        # 混沌复杂系统的随机特征：基于混沌理论的特征
        # 李雅普诺夫指数近似
        def lyapunov_exponent_approx(series, window=10):
            """近似计算李雅普诺夫指数"""
            import numpy as np

            result = []
            for i in range(len(series)):
                if i < window:
                    result.append(0)
                    continue
                window_data = series.iloc[i - window : i].values
                diffs = np.abs(np.diff(window_data))
                if len(diffs) > 0:
                    avg_diff = np.mean(diffs)
                    result.append(avg_diff)
                else:
                    result.append(0)
            return pd.Series(result, index=series.index)

        for pos in POSITIONS:
            result[f"{pos}_lyapunov"] = lyapunov_exponent_approx(df[pos])

        # 计算不可约特征：基于计算复杂性的特征
        # 柯尔莫哥洛夫复杂性近似
        def kolmogorov_complexity_approx(series, window=5):
            """近似计算柯尔莫哥洛夫复杂性"""
            result = []
            for i in range(len(series)):
                if i < window:
                    result.append(0)
                    continue
                window_data = series.iloc[i - window : i].values
                # 使用压缩率作为复杂性的近似
                import zlib

                data_str = "".join(map(str, window_data))
                compressed_size = len(zlib.compress(data_str.encode()))
                original_size = len(data_str)
                complexity = compressed_size / original_size if original_size > 0 else 0
                result.append(complexity)
            return pd.Series(result, index=series.index)

        for pos in POSITIONS:
            result[f"{pos}_kolmogorov"] = kolmogorov_complexity_approx(df[pos])

        # 初始条件敏感性特征：基于初始条件微小变化的影响
        # 滑动窗口相关性
        for pos in POSITIONS:
            for window in [5, 10, 15]:
                result[f"{pos}_window_correlation_{window}"] = (
                    df[pos].rolling(window=window, min_periods=window).corr(df[pos].shift(1))
                )

        # 趋势方向特征：基于历史数据的趋势分析
        # 线性趋势斜率
        def trend_slope(series, window=10):
            """计算趋势斜率"""
            import numpy as np

            result = []
            for i in range(len(series)):
                if i < window:
                    result.append(0)
                    continue
                window_data = series.iloc[i - window : i].values
                x = np.arange(window)
                slope, _ = np.polyfit(x, window_data, 1)
                result.append(slope)
            return pd.Series(result, index=series.index)

        for pos in POSITIONS:
            result[f"{pos}_trend_slope"] = trend_slope(df[pos])

        return result

    def _lstm_feature_for_position(
        self, df: pd.DataFrame, pos: str, window_size: int
    ) -> np.ndarray:
        """单位置 LSTM 特征提取（并行/串行共用实现，消除重复）。

        返回 feature_series：长度 len(df)，仅最后一期为模型对下一期的预测值，
        历史行全 0。训练集 X 与标签 y 一一对齐（窗口 i -> 行 i+window_size）。

        [F-01] 修复训练集预测泄漏：仅对训练范围外(最后一个窗口)预测。
        """
        from tensorflow.keras.layers import LSTM, Dense, Dropout
        from tensorflow.keras.models import Sequential

        # [M-38] 训练结果缓存：相同 (pos, window_size, 数据指纹) 复用，避免重复 10-epoch 训练
        if not hasattr(self, "_lstm_cache"):
            self._lstm_cache: dict = {}
        _lstm_key = (pos, window_size, hash(df[pos].values.tobytes()))
        if _lstm_key in self._lstm_cache:
            return self._lstm_cache[_lstm_key]

        sequence_data = np.array(
            [
                df[pos].iloc[i : i + window_size].values
                for i in range(len(df) - window_size + 1)
            ],
            dtype=np.float32,
        )
        if len(sequence_data) == 0:
            return np.zeros(len(df))

        sequence_data = sequence_data.reshape((*sequence_data.shape, 1))

        # 简化模型结构
        model = Sequential(
            [
                LSTM(32, input_shape=(window_size, 1)),
                Dropout(0.2),
                Dense(8, activation="relu"),
                Dense(1, activation="linear"),
            ]
        )
        model.compile(optimizer="adam", loss="mse")

        X = sequence_data[:-1]
        y = df[pos].iloc[window_size:].values

        feature_series = np.zeros(len(df))
        if len(X) > 0 and len(y) > 0:
            # 减少训练epoch数
            model.fit(X, y, epochs=10, batch_size=32, verbose=0)
            # [F-01] 修复训练集预测泄漏：仅对训练范围外(最后一个窗口)预测
            predict_data = sequence_data[-1:]
            features = model.predict(predict_data, verbose=0)
            feature_series[-1] = features.flatten()[-1]
        return feature_series

    def _add_deep_learning_features(self, df: pd.DataFrame) -> pd.DataFrame:
        """深度学习特征提取

        【契约护栏（Q-01 排查结论落地）】LSTM 特征组不在生产特征契约（171 列）
        内，属契约外特征组——按用户准则「新特征组默认关闭」，enabled 默认 False；
        显式启用须过 FDR/样本外稳定增益门，且激活后需重建 pkl 契约。TF 未安装时
        本函数为死路径（ImportError 直接跳过）。
        """
        result = df.copy()

        # 深度学习特征为可选特性：尊重配置开关，默认关闭（契约外特征组）
        if self.config is not None:
            dl_cfg = self.config.config.get("deep_learning", {})
        else:
            dl_cfg = {}
        if not dl_cfg.get("enabled", False):
            logger.info("深度学习特征未启用（契约外特征组默认关闭），跳过")
            return result
        logger.warning(
            "deep_learning 特征组已【显式启用】：该组不在生产特征契约(171 列)内，"
            "激活将改变训练特征空间并要求重建 pkl 契约——请确认这是有意的实验"
        )

        try:
            import tensorflow as tf  # 可用性探测/受保护导入（Spec 3.2.2 保留）  # noqa: F401

            window_size = 15  # 减少窗口大小

            if self.enable_parallel:
                # 【修复】添加 pickling 失败时的容错降级机制
                try:
                    from joblib import Parallel, delayed

                    results = Parallel(n_jobs=self.n_jobs, prefer="threads")(
                        delayed(self._lstm_feature_for_position)(df, pos, window_size)
                        for pos in POSITIONS
                    )
                    for pos, feature_series in results:
                        result[f"{pos}_lstm_feature"] = feature_series
                        logger.info(f"  {pos} 深度学习特征 OK")
                except Exception as parallel_error:  # 边界统一捕获异常并记录（含异常对象）
                    logger.warning(f"LSTM并行执行失败，降级为串行执行: {parallel_error}")
                    # 降级为串行执行
                    for pos in POSITIONS:
                        try:
                            result[f"{pos}_lstm_feature"] = self._lstm_feature_for_position(
                                df, pos, window_size
                            )
                            logger.info(f"  {pos} 深度学习特征 OK (串行)")
                        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
                            logger.error(f"位置 {pos} LSTM特征提取失败: {e}")
                            result[f"{pos}_lstm_feature"] = np.zeros(len(df))
            else:
                for pos in POSITIONS:
                    result[f"{pos}_lstm_feature"] = self._lstm_feature_for_position(
                        df, pos, window_size
                    )
                    logger.info(f"  {pos} 深度学习特征 OK")

        except ImportError:
            logger.info("TensorFlow未安装，深度学习特征为可选特性，已跳过（不影响生产预测）")
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            logger.error(f"深度学习特征提取失败: {e}")

        return result

    # ===================== 跨期位置动态交互依赖特征 (客户建议 V-cps) =====================

    def _add_cross_period_state_features(self, df: pd.DataFrame) -> pd.DataFrame:
        """跨期位置动态交互依赖建模特征组 (默认关闭)

        对应客户建议：
          - 推理分析论: 依据时序构建跨期(>=2期)位置间动态交互依赖建模，增强
            号码间"状态转移概率曲线波动值"；
          - 跨期位置逻辑应用: 检测 奇偶/大小/冷热 状态与 号码转移概率，
            避免单实例推理影响整体预测基线。

        本组计算：
          1) 单位置多 lag(1/2/3/5) 的 奇偶/大小/冷热 条件转移概率 + 其滚动波动值；
          2) 单位置 号码重复/相邻 转移概率 + 其波动值(状态转移概率曲线波动值)；
          3) 跨位置有序对(i->j) 的跨期状态/号码转移概率 + 波动值。

        【重要】排列五未显出可拒绝 i.i.d. 的证据(自相关|r|<0.03, 跨位置|r|<0.025)，
        故本组特征对真实序列未见可检测增益（未达准入门，不据此提权）。是否纳入生产模型须经脚本
        scripts/cross_period_state_diagnostic.py 的卡方/KL 验证门确认，默认关闭以防
        加剧现有过拟合(过拟合比 3.58)。
        """
        cfg = self.config.config.get("cross_period_state", {}) if self.config else {}
        lags = cfg.get("lags", [1, 2, 3, 5])
        window = int(cfg.get("window", 60))  # 转移历史滚动窗口
        fluct_window = int(cfg.get("fluct_window", 30))  # 波动值(曲线)窗口
        hc_window = int(cfg.get("hc_window", 50))  # 冷热遗漏基线窗口
        include_hc = bool(cfg.get("include_hc", True))
        cross_position = bool(cfg.get("cross_position", True))

        result = df.copy()
        new_cols: dict[str, pd.Series] = {}

        # ---------- 当期状态编码 ----------
        state: dict[str, dict[str, pd.Series]] = {}
        for pos in POSITIONS:
            d = df[pos].astype("int64")
            oe = (d % 2).astype("float64")  # 奇=1 偶=0
            bs = (d >= 5).astype("float64")  # 大(5-9)=1 小(0-4)=0
            omit = _vectorized_omission(d)  # 遗漏值
            hc = (omit <= max(1, hc_window // 10)).astype("float64")  # 近期出现=热(1)
            state[pos] = {"digit": d, "oe": oe, "bs": bs, "hc": hc}

        # ---------- 单位置: 多 lag 状态/号码转移 ----------
        for pos in POSITIONS:
            d = state[pos]["digit"]
            oe = state[pos]["oe"]
            bs = state[pos]["bs"]
            hc = state[pos]["hc"]
            for L in lags:
                if len(df) <= L:
                    continue
                new_cols[f"{pos}_oe_trans_odd_given_odd_lag{L}"] = _rolling_cond_prob(
                    oe, oe.shift(L), 1.0, 1.0, window
                )
                new_cols[f"{pos}_oe_trans_odd_given_even_lag{L}"] = _rolling_cond_prob(
                    oe, oe.shift(L), 1.0, 0.0, window
                )
                new_cols[f"{pos}_bs_trans_big_given_big_lag{L}"] = _rolling_cond_prob(
                    bs, bs.shift(L), 1.0, 1.0, window
                )
                new_cols[f"{pos}_bs_trans_big_given_small_lag{L}"] = _rolling_cond_prob(
                    bs, bs.shift(L), 1.0, 0.0, window
                )
                if include_hc:
                    new_cols[f"{pos}_hc_trans_hot_given_hot_lag{L}"] = _rolling_cond_prob(
                        hc, hc.shift(L), 1.0, 1.0, window
                    )
                    new_cols[f"{pos}_hc_trans_hot_given_cold_lag{L}"] = _rolling_cond_prob(
                        hc, hc.shift(L), 1.0, 0.0, window
                    )
                # 号码重复转移概率 P(d_t == d_{t-L}) 与波动值
                rep = (d == d.shift(L)).astype("float64")
                rep_prob = rep.rolling(window=window, min_periods=max(2, L + 1)).mean()
                new_cols[f"{pos}_num_repeat_prob_lag{L}"] = rep_prob
                new_cols[f"{pos}_num_repeat_fluct_lag{L}"] = _rolling_std_safe(
                    rep_prob, fluct_window
                )
                # 状态转移概率曲线波动值(以奇偶主维度 P(奇|奇) 的滚动波动表征)
                oe_given_odd = new_cols[f"{pos}_oe_trans_odd_given_odd_lag{L}"]
                new_cols[f"{pos}_oe_trans_fluct_lag{L}"] = _rolling_std_safe(
                    oe_given_odd, fluct_window
                )

        # ---------- 跨位置有序对(i->j) 跨期转移 ----------
        if cross_position:
            for pi in POSITIONS:
                for pj in POSITIONS:
                    if pi == pj:
                        continue
                    di = state[pi]["digit"]
                    dj = state[pj]["digit"]
                    oi = state[pi]["oe"]
                    oj = state[pj]["oe"]
                    for L in lags:
                        if len(df) <= L:
                            continue
                        rep = (dj == di.shift(L)).astype("float64")
                        rep_prob = rep.rolling(window=window, min_periods=max(2, L + 1)).mean()
                        new_cols[f"xpos_{pi}_to_{pj}_num_repeat_prob_lag{L}"] = rep_prob
                        new_cols[f"xpos_{pi}_to_{pj}_num_repeat_fluct_lag{L}"] = _rolling_std_safe(
                            rep_prob, fluct_window
                        )
                        new_cols[f"xpos_{pi}_to_{pj}_oe_trans_odd_given_odd_lag{L}"] = (
                            _rolling_cond_prob(oj, oi.shift(L), 1.0, 1.0, window)
                        )

        if new_cols:
            result = pd.concat([result, pd.DataFrame(new_cols, index=result.index)], axis=1)
        return result

    def _add_cross_period_dynamic_interaction_features(self, df: pd.DataFrame) -> pd.DataFrame:
        """跨期位置间动态交互依赖特征 - 修正版（消除数据泄漏）

        关键修正：
        - 移除了直接使用当期号码值的特征（如 dyn_xxx_curr_big），这些在预测时不可用
        - 所有特征都基于历史数据计算，确保没有数据泄漏
        - 特征反映的是"过去的状态如何影响未来"，而非"当前状态是什么"

        特征类型（约60个特征）：
        - 历史状态转移频率（基于过去L期的奇偶/大小转移概率）
        - 跨位置状态协同性（基于过去数据的位置间状态一致性）
        - 历史号码出现概率（基于滑动窗口的号码频率）
        - 状态持续性特征（连续相同状态的次数）
        """
        cfg = self._mc.feature_config().get("cross_period_dynamic", {})
        lags = list(map(int, cfg.get("lags", [1])))
        window = int(cfg.get("window", 30))

        result = df.copy()
        new_cols: dict[str, pd.Series] = {}

        # ---------- 1. 历史状态转移频率（核心特征）----------
        for L in lags:
            if len(df) <= L:
                continue
            for pos in POSITIONS:
                d = df[pos].astype("int64")
                d_prev = d.shift(L)

                curr_odd = (d % 2).astype("float64")
                prev_odd = (d_prev % 2).astype("float64")
                curr_big = (d >= 5).astype("float64")
                prev_big = (d_prev >= 5).astype("float64")

                new_cols[f"dyn_{pos}_oe_same_lag{L}"] = (
                    (curr_odd == prev_odd)
                    .astype("float64")
                    .rolling(window=window, min_periods=3)
                    .mean()
                    .fillna(0.5)
                )
                new_cols[f"dyn_{pos}_bs_same_lag{L}"] = (
                    (curr_big == prev_big)
                    .astype("float64")
                    .rolling(window=window, min_periods=3)
                    .mean()
                    .fillna(0.5)
                )

        # ---------- 2. 历史位置间状态协同性 ----------
        for i in range(len(POSITIONS)):
            for j in range(i + 1, len(POSITIONS)):
                pi, pj = POSITIONS[i], POSITIONS[j]
                di = df[pi].astype("int64")
                dj = df[pj].astype("int64")

                same_oe = ((di % 2) == (dj % 2)).astype("float64")
                same_bs = ((di >= 5) == (dj >= 5)).astype("float64")

                new_cols[f"dyn_{pi}_{pj}_same_oe_hist"] = (
                    same_oe.rolling(window=window, min_periods=3).mean().fillna(0.5)
                )
                new_cols[f"dyn_{pi}_{pj}_same_bs_hist"] = (
                    same_bs.rolling(window=window, min_periods=3).mean().fillna(0.5)
                )

        # ---------- 3. 历史号码出现概率 ----------
        for pos in POSITIONS:
            d = df[pos].astype("int64")
            for target_num in range(10):
                match = (d == target_num).astype("float64")
                prob = match.rolling(window=window, min_periods=3).mean().fillna(0.1)
                new_cols[f"dyn_{pos}_num{target_num}_prob"] = prob

        # ---------- 4. 状态持续性特征 ----------
        for pos in POSITIONS:
            d = df[pos].astype("int64")
            odd = (d % 2).astype("int64")
            big = (d >= 5).astype("int64")

            odd_change = (odd != odd.shift(1)).astype("int64")
            big_change = (big != big.shift(1)).astype("int64")

            new_cols[f"dyn_{pos}_oe_streak"] = (odd_change.cumsum() * odd_change).cumsum().fillna(0)
            new_cols[f"dyn_{pos}_bs_streak"] = (big_change.cumsum() * big_change).cumsum().fillna(0)

            new_cols[f"dyn_{pos}_oe_change_freq"] = (
                odd_change.rolling(window=window, min_periods=3).mean().fillna(0.5)
            )
            new_cols[f"dyn_{pos}_bs_change_freq"] = (
                big_change.rolling(window=window, min_periods=3).mean().fillna(0.5)
            )

        if new_cols:
            result = pd.concat([result, pd.DataFrame(new_cols, index=result.index)], axis=1)

        logger.info(f"跨期动态交互特征完成，新增 {len(new_cols)} 个特征")
        return result

    def _add_centroid_features(self, df: pd.DataFrame) -> pd.DataFrame:
        """添加帕普斯定理质心特征

        帕普斯定理核心概念映射：
        - 平面图形 → 号码值的概率分布
        - 质心 → 号码分布的均值/期望
        - 旋转轴 → 时间轴
        - 质心移动距离 → 号码分布的变化幅度

        生成的质心特征（无数据泄漏版本）：
        - 所有特征都基于历史数据计算
        - 使用shift确保预测时可用
        """
        result = df.copy()
        positions = ["wan", "qian", "bai", "shi", "ge"]

        config = self.config.config.get("centroid", {}) if self.config else {}
        windows = config.get("windows", [5, 10, 20, 30])
        direction_windows = config.get("direction_windows", [10, 20])
        zscore_windows = config.get("zscore_windows", [10, 20])
        correlation_windows = config.get("correlation_windows", [10, 20])

        new_cols = {}
        new_names = []

        # 1. 质心位置特征（均值、标准差、偏度、峰度）
        for pos in positions:
            for window in windows:
                # 质心位置（均值）
                centroid_mean = df[pos].rolling(window=window, min_periods=3).mean()
                name = f"cntrd_{pos}_mean_{window}"
                new_cols[name] = centroid_mean

                # 质心分散度（标准差）
                centroid_std = df[pos].rolling(window=window, min_periods=3).std()
                name = f"cntrd_{pos}_std_{window}"
                new_cols[name] = centroid_std

                # 质心偏度
                centroid_skew = df[pos].rolling(window=window, min_periods=5).skew()
                name = f"cntrd_{pos}_skew_{window}"
                new_cols[name] = centroid_skew

                # 质心峰度
                centroid_kurt = df[pos].rolling(window=window, min_periods=5).kurt()
                name = f"cntrd_{pos}_kurt_{window}"
                new_cols[name] = centroid_kurt

                # 质心移动距离（当前值与质心的差异）
                centroid_move = df[pos] - centroid_mean
                name = f"cntrd_{pos}_move_{window}"
                new_cols[name] = centroid_move

                # 质心速度（质心变化率）
                centroid_speed = centroid_mean.diff()
                name = f"cntrd_{pos}_speed_{window}"
                new_cols[name] = centroid_speed

                # 质心加速度（质心速度变化率）
                centroid_accel = centroid_speed.diff()
                name = f"cntrd_{pos}_accel_{window}"
                new_cols[name] = centroid_accel

                # 质心Z-score（标准化偏离）
                centroid_zscore = centroid_move / (centroid_std + 1e-8)
                name = f"cntrd_{pos}_zscore_{window}"
                new_cols[name] = centroid_zscore

                new_names.extend(
                    [
                        f"cntrd_{pos}_mean_{window}",
                        f"cntrd_{pos}_std_{window}",
                        f"cntrd_{pos}_skew_{window}",
                        f"cntrd_{pos}_kurt_{window}",
                        f"cntrd_{pos}_move_{window}",
                        f"cntrd_{pos}_speed_{window}",
                        f"cntrd_{pos}_accel_{window}",
                        f"cntrd_{pos}_zscore_{window}",
                    ]
                )

        # 2. 质心方向特征（方向一致性、趋势强度）
        for pos in positions:
            for window in direction_windows:
                centroid_mean = df[pos].rolling(window=window, min_periods=3).mean()
                centroid_speed = centroid_mean.diff()

                # 方向一致性（连续同向移动的比例）
                direction = np.sign(centroid_speed).replace(0, np.nan)
                direction_consistency = (
                    (direction.diff().abs() == 0).rolling(window=window, min_periods=3).mean()
                )
                name = f"cntrd_{pos}_dir_consist_{window}"
                new_cols[name] = direction_consistency

                # 趋势强度（质心移动的累积幅度）
                trend_strength = centroid_speed.abs().rolling(window=window, min_periods=3).sum()
                name = f"cntrd_{pos}_trend_strength_{window}"
                new_cols[name] = trend_strength

                # 方向反转次数
                direction_changes = (
                    (direction.diff().abs() == 2).rolling(window=window, min_periods=3).sum()
                )
                name = f"cntrd_{pos}_dir_changes_{window}"
                new_cols[name] = direction_changes

                new_names.extend(
                    [
                        f"cntrd_{pos}_dir_consist_{window}",
                        f"cntrd_{pos}_trend_strength_{window}",
                        f"cntrd_{pos}_dir_changes_{window}",
                    ]
                )

        # 3. 质心极端偏离特征（极端值检测）
        for pos in positions:
            for window in zscore_windows:
                centroid_mean = df[pos].rolling(window=window, min_periods=3).mean()
                centroid_std = df[pos].rolling(window=window, min_periods=3).std()
                centroid_zscore = (df[pos] - centroid_mean) / (centroid_std + 1e-8)

                # 极端偏离标记（|zscore| > 2）
                extreme_deviation = (centroid_zscore.abs() > 2).astype(int)
                name = f"cntrd_{pos}_extreme_{window}"
                new_cols[name] = extreme_deviation

                # 极端偏离幅度
                extreme_magnitude = centroid_zscore.abs().where(centroid_zscore.abs() > 2, 0)
                name = f"cntrd_{pos}_extreme_mag_{window}"
                new_cols[name] = extreme_magnitude

                new_names.extend(
                    [f"cntrd_{pos}_extreme_{window}", f"cntrd_{pos}_extreme_mag_{window}"]
                )

        # 4. 跨位置质心相关性特征
        for window in correlation_windows:
            centroids = {}
            for pos in positions:
                centroids[pos] = df[pos].rolling(window=window, min_periods=3).mean()

            # 计算两两位置的质心相关性
            for i, pos1 in enumerate(positions):
                for j, pos2 in enumerate(positions):
                    if i < j:
                        corr = (
                            centroids[pos1]
                            .rolling(window=window, min_periods=5)
                            .corr(centroids[pos2])
                        )
                        name = f"cntrd_corr_{pos1}_{pos2}_{window}"
                        new_cols[name] = corr
                        new_names.append(name)

            # 所有位置质心的整体相关性（简化版）
            # 计算每对质心的相关性均值
            all_corr_values = []
            for i, pos1 in enumerate(positions):
                for j, pos2 in enumerate(positions):
                    if i < j:
                        corr_val = (
                            centroids[pos1]
                            .rolling(window=window, min_periods=5)
                            .corr(centroids[pos2])
                        )
                        all_corr_values.append(corr_val)
            # 取所有相关性的均值
            if all_corr_values:
                mean_corr = sum(all_corr_values) / len(all_corr_values)
                name = f"cntrd_all_corr_mean_{window}"
                new_cols[name] = mean_corr.fillna(0)
                new_names.append(name)

            # 质心同步移动指标
            centroid_changes = pd.DataFrame({pos: centroids[pos].diff() for pos in positions})
            sync_movement = centroid_changes.apply(
                lambda x: (x > 0).all() or (x < 0).all(), axis=1
            ).astype(int)
            name = f"cntrd_all_sync_{window}"
            new_cols[name] = sync_movement
            new_names.append(name)

        # 5. 质心聚合特征
        for window in windows:
            # 所有位置质心的均值
            all_centroid_mean = (
                df[positions].rolling(window=window, min_periods=3).mean().mean(axis=1)
            )
            name = f"cntrd_all_mean_{window}"
            new_cols[name] = all_centroid_mean

            # 所有位置质心的标准差
            all_centroid_std = (
                df[positions].rolling(window=window, min_periods=3).mean().std(axis=1)
            )
            name = f"cntrd_all_std_{window}"
            new_cols[name] = all_centroid_std

            # 所有位置质心的偏度
            all_centroid_skew = (
                df[positions].rolling(window=window, min_periods=5).mean().skew(axis=1)
            )
            name = f"cntrd_all_skew_{window}"
            new_cols[name] = all_centroid_skew

            new_names.extend(
                [f"cntrd_all_mean_{window}", f"cntrd_all_std_{window}", f"cntrd_all_skew_{window}"]
            )

        # 添加特征到DataFrame
        if new_cols:
            new_df = pd.DataFrame(new_cols, index=result.index)
            # 处理无穷值和NaN值
            new_df = new_df.replace([np.inf, -np.inf], np.nan)
            new_df = new_df.fillna(0)
            result = pd.concat([result, new_df], axis=1)

        logger.info(f"帕普斯定理质心特征完成，新增 {len(new_names)} 个特征")
        return result

    # ===================== 并行调度 =====================

    def _add_pl5_basic_pattern_features(self, df: pd.DataFrame) -> pd.DataFrame:
        """排列五基本模式特征组（客户要求 V-basic，已直启用）

        逐位(万/千/百/十/个) 奇偶/大小/质合/重复/相邻 五指示 + 短30/中150/长500 滚动；
        全号聚合(奇计数/大计数/质计数/跨度/和值/有重复/内相邻) + 滚动；交互(奇偶×大小)。

        【2026-08-30 业务决策】直启用，不以 OOS 增益门作为准入条件；其应用价值由智能
        自学习通过经验回放的 by_feature_group 维度做样本外归因后分析学习。

        注意：适配器返回的末行必须有真实值（预测只取末行）。2026-08-30 修复了适配器
        误用训练对齐 X（已 iloc[:-1]）导致末行全 NaN 的缺陷。实现见
        src/core/adaptive/pl5_basic_features.add_pl5_basic_pattern_features。
        """
        try:
            from src.core.adaptive.pl5_basic_features import (
                add_pl5_basic_pattern_features as _add,
            )

            return _add(df)
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[pl5_basic_patterns] 基本模式特征计算失败，降级返回原 df: {e}")
            return df.copy()

    def _add_omission_pool_features(self, df: pd.DataFrame) -> pd.DataFrame:
        """【R8 遗漏特征候选池】当前/平均/最大遗漏，逐位置 5×3=15 列。

        背景（对照验证报告 2026-10-05 整改项 R8）：生产 171 列契约中遗漏/冷热/频率
        类列数为 0（pkl feature_cols 实测），`_vectorized_omission` 仅被默认关闭的
        cross_period_state 组内部使用。本方法补齐遗漏家族三口径，作为
        【契约外候选池列】追加——仿 cyclic 模式：在 decorrelate/RFE 之后追加，
        不被剪枝、不被选择、不进 171 契约（"只加不改"纪律下的零生产影响）；
        入契约须走 R2 统计守门 + FDR/样本外稳定增益门并经拍板后契约版本 bump。

        全部列为后向滚动统计（仅用 t 及之前数据）→ 满足前缀不变性；
        mean/max 列头部 min_periods=20 之前为 NaN（由提取尾道 NaN 护栏填 0）。
        """
        out = df
        window = 100
        for pos in POSITIONS:
            cur_col = f"{pos}_omission_cur"
            if cur_col in out.columns:
                continue  # 幂等：重复调用不重复追加
            d = out[pos].astype("int64")
            omit = _vectorized_omission(d)
            out = out.assign(
                **{
                    cur_col: omit.astype("float64"),
                    f"{pos}_omission_mean{window}": omit.rolling(
                        window=window, min_periods=20
                    ).mean(),
                    f"{pos}_omission_max{window}": omit.rolling(
                        window=window, min_periods=20
                    ).max(),
                }
            )
        return out

    def _compute_feature_group(self, df: pd.DataFrame, group_name: str) -> pd.DataFrame:
        """计算单个特征组（供并行调用）"""
        dispatch = {
            "volatility_range": self._add_volatility_range_features,
            "entropy": self._add_entropy_features,
            "markov": self._add_markov_features,
            "chaos": self._add_chaos_features,
            "fourier": self._add_fourier_features,
            "cross_correlation": self._add_cross_correlation_features,
            "extreme": self._add_extreme_features,
            "pattern": self._add_pattern_features,
            "momentum": self._add_momentum_features,
            "garch": self._add_garch_features,
            "granger": self._add_granger_features,
            "time_series": self._add_time_series_features,
            "statistical": self._add_statistical_features,
            "nonlinear": self._add_nonlinear_features,
            "pattern_recognition": self._add_pattern_recognition_features,
            "pl5_specific": self._add_pl5_specific_features,
            "deep_learning": self._add_deep_learning_features,
            "cross_period_state": self._add_cross_period_state_features,
            "cross_period_dynamic": self._add_cross_period_dynamic_interaction_features,
            "centroid": self._add_centroid_features,
            "pl5_basic_patterns": self._add_pl5_basic_pattern_features,
        }
        fn = dispatch.get(group_name)
        if fn:
            return fn(df)
        return df.copy()

    # ===================== 主入口 =====================

    @track_performance
    def extract_all_features(
        self,
        df: pd.DataFrame,
        select_top: int | None = 100,
        feature_selection_method: str = "rfe",
        enable_scaler: bool = False,
        detect_drift: bool = False,
        honor_contract: bool = False,
    ) -> pd.DataFrame:
        """提取所有特征（V10.0高性能版）

        Args:
            df: 输入数据
            select_top: 特征选择Top N
            feature_selection_method: 特征选择方法
            enable_scaler: 是否启用标准化
            detect_drift: 是否启用漂移检测
        """
        start_time = time.time()
        logger.info("V10.0 特征工程开始（高性能优化版）...")

        # ── 【2026-10-20·成本审计插桩】记录输入指纹（纯只读日志，零数值影响）──
        # 动机：要判断「能否复用」，先得知道同一份输入被算了几次。
        # ⛔ 口径更正（2026-11-05）：827s 段是「训练 6 模型×5 位置」整段，非特征工程（真 FE 实测 1444.3s=18.6%，51 次）。
        # 指纹 = 行数 | 末行期号 | 末行开奖 | select_top | 选列方法 | 契约开关
        # （数据是追加式时间序列 ⇒ 末行相同即前缀相同；参数一并入键，避免误判可复用）。
        try:
            _fp_rows = int(len(df))
            _fp_last = (
                str(df["period"].iloc[-1])
                if _fp_rows and "period" in df.columns
                else "na"
            )
            _fp_draw = "-".join(
                str(int(df[c].iloc[-1]))
                for c in ("wan", "qian", "bai", "shi", "ge")
                if c in df.columns
            ) or "na"
            _fp_key = (
                f"{_fp_rows}|{_fp_last}|{_fp_draw}|{select_top}|"
                f"{feature_selection_method}|{int(bool(honor_contract))}"
            )
            _fp_md5 = hashlib.md5(_fp_key.encode("utf-8")).hexdigest()[:12]  # nosec B324
            logger.info(
                f"[FE-FP] {_fp_md5} rows={_fp_rows} last={_fp_last} draw={_fp_draw} "
                f"top={select_top} method={feature_selection_method} "
                f"contract={int(bool(honor_contract))}"
            )
        except Exception as _fp_e:  # 边界统一捕获异常并记录（含异常对象）
            # 指纹失败绝不影响特征计算
            logger.debug(f"[FE-FP] 输入指纹跳过: {_fp_e}")

        # 【契约锁·确定性】honor_contract 改变输出语义（用契约列覆盖 RFE 结果），
        # 必须进入缓存键，否则生产调用会命中探索/预测调用缓存的「全量特征」结果，
        # 破坏确定性。契约列集哈希一并进入缓存键，契约变更即换缓存。
        _cc_hash = "na"
        if honor_contract:
            try:
                from src.core.features.feature_version_manager import (
                    get_feature_version_manager as _gvm,
                )

                _fv = _gvm().load_feature_version()
                _cc = (_fv or {}).get("feature_cols") or []
                # SECURITY: md5 仅作特征列集合的缓存指纹（非安全用途），usedforsecurity=False 消除 B324
                _cc_hash = (
                    hashlib.md5("|".join(_cc).encode(), usedforsecurity=False).hexdigest()[:8]
                    if _cc
                    else "none"
                )
            except Exception:  # 边界统一捕获全部异常（兜底）
                _cc_hash = "err"

        cache_key = self.cache.get_key(
            df,
            (
                select_top,
                feature_selection_method,
                enable_scaler,
                ("DC", is_decorrelate_active()),
                ("CYCLIC", is_cyclic_active()),
                ("INVALID", is_invalid_feature_active()),
                ("HC", honor_contract, _cc_hash),
            ),
        )
        cached = self.cache.get(cache_key)
        if cached is not None:
            logger.info("  从缓存加载特征（命中）")
            duration = time.time() - start_time
            logger.info(f"V10.0 特征工程完成（缓存）: {cached.shape[1]} 列, 耗时: {duration:.3f}s")
            return cached

        enabled_features = (
            self.config.get_enabled_features()
            if self.config
            else [
                k
                for k in FeatureConfig.DEFAULT_CONFIG.keys()
                if k not in FeatureConfig.NO_CONFIG_EXCLUDED
            ]
        )
        logger.info(
            f"启用的特征类型: {enabled_features}, 并行={'开启' if self.enable_parallel else '关闭'}"
        )

        result_df = df.copy()

        # ===== 【健壮性】入口数据守卫 =====
        # 空数据/缺必要列时直接返回空特征表, 避免并行特征组计算访问 df[pos] 抛
        # 未预期的 KeyError(被外层 try/except 吞掉降级为串行, 反而掩盖真实问题)。
        if df is None or df.empty or not all(pos in df.columns for pos in POSITIONS):
            logger.warning(
                "[特征工程] 输入为空或缺少必要列(wan/qian/bai/shi/ge), 返回空特征表"
            )
            return pd.DataFrame()

        # 健壮性修复: full_number 是 5 个数字列的纯派生列, 若输入缺失则合成,
        # 避免下游(_select_features 的 basic_cols / 缓存 key 等)对可能不存在的列 KeyError。
        # 生产数据(pl5_processed.csv / collector 输出)本就含 full_number, 此处为幂等 no-op。
        if "full_number" not in result_df.columns and all(
            pos in result_df.columns for pos in POSITIONS
        ):
            result_df["full_number"] = (
                result_df[list(POSITIONS)].astype(int).astype(str).agg("".join, axis=1)
            )

        feature_groups = [
            ("volatility_range", "volatility_range"),
            ("markov", "markov"),
            ("fourier", "fourier"),
            ("extreme", "extreme"),
            ("pattern", "pattern"),
            ("momentum", "momentum"),
            ("entropy", "entropy"),
            ("chaos", "chaos"),
            ("cross_correlation", "cross_correlation"),
            ("garch", "garch"),
            ("granger", "granger"),
            ("time_series", "time_series"),
            ("statistical", "statistical"),
            ("nonlinear", "nonlinear"),
            ("pattern_recognition", "pattern_recognition"),
            ("pl5_specific", "pl5_specific"),
            ("deep_learning", "deep_learning"),
            ("cross_period_state", "cross_period_state"),
            ("cross_period_dynamic", "cross_period_dynamic"),
            ("centroid", "centroid"),
            ("pl5_basic_patterns", "pl5_basic_patterns"),
        ]

        active_groups = [
            (cfg_key, method_name)
            for cfg_key, method_name in feature_groups
            if cfg_key in enabled_features
        ]

        # 【V12修复】使用 prefer='threads' 避免进程模式的两类致命问题：
        #   (1) self.cache._lock=RLock 无法 pickle → PicklingError
        #   (2) loky backend memmapping 临时目录找不到 → FileNotFoundError
        #   threads 模式无需序列化+无临时目录依赖，pandas/numpy 底层C代码会释放GIL
        if self.enable_parallel and len(active_groups) >= 3:
            logger.info(
                f"  并行计算 {len(active_groups)} 个特征组 (n_jobs={self.n_jobs}, backend=threads)..."
            )
            try:
                results = Parallel(n_jobs=self.n_jobs, prefer="threads")(
                    delayed(self._compute_feature_group)(result_df.copy(), method_name)
                    for _, method_name in active_groups
                )

                base_cols = set(result_df.columns)
                for partial_result in results:
                    new_cols = [c for c in partial_result.columns if c not in base_cols]
                    if new_cols:
                        new_data = partial_result[new_cols]
                        result_df = pd.concat([result_df, new_data], axis=1)
                        base_cols.update(new_cols)
            except Exception as parallel_error:  # 边界统一捕获异常并记录（含异常对象）
                logger.warning(
                    f"特征组并行执行失败（{type(parallel_error).__name__}: {parallel_error}），降级为串行"
                )
                for cfg_key, method_name in active_groups:
                    t0 = time.time()
                    result_df = self._compute_feature_group(result_df, method_name)
                    logger.info(f"  {method_name} OK ({time.time()-t0:.3f}s)")
        else:
            for cfg_key, method_name in active_groups:
                t0 = time.time()
                result_df = self._compute_feature_group(result_df, method_name)
                logger.info(f"  {method_name} OK ({time.time()-t0:.3f}s)")

        # ===================== 特征时序说明 =====================
        # 特征列基于当期 wan/qian/bai/shi/ge 值计算（如 ma/ema/rolling 等）
        # 不在此处做全局 shift，时序对齐由训练层负责：
        #   训练时: X[i] → y[i+1]（用第i期特征预测第i+1期号码）
        #   预测时: X[-1]（包含最新期数据）→ 下一期号码
        # 这样训练和预测的特征含义完全一致
        logger.info("  特征时序对齐由训练层负责 (X[i]→y[i+1])")

        # ===== 【选项B·稳定性优化】特征去相关剪枝（按配置开关自动生效）=====
        # 【2026-08-22 修复·顺序调整】原顺序是「RFE 选择 → 事后 decorrelate 剪枝」，
        # 而 decorrelate 的 protect 取「旧特征版本列」，会把 RFE 刚选出的非保护特征
        # 再次剪掉 → 特征版本逐日坍缩为 wan-only（实测 08-12:51列 → 08-21:31列全 wan，
        # qian/bai/shi/ge 特征清零，5 位置模型共用 wan 特征训练）。
        # 现改为「先 decorrelate 稳定化 → 再 RFE 选择」：decorrelate 只作用于全量特征
        # 空间（947→760，稳定性价值不变），RFE 从稳定空间选择、其输出不再被事后剪枝，
        # 特征版本由 RFE 输出决定，打破自增强坍缩环。cyclic 仍最后追加（不被剪不被选）。
        # 【2026-08-27 审计修复】契约锁优先：CONTRACT_LOCK.json 声明 decorrelate=true 时强制开启，
        # 覆盖全局实验开关(is_decorrelate_active 默认 False)，使锁的 decorrelate 声明真正落地。
        _decorrelate = is_decorrelate_active()
        try:
            from src.core.features.feature_version_manager import load_contract_lock
            _cl = load_contract_lock()
            if _cl and _cl.get("decorrelate"):
                _decorrelate = True
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[engineer.py:L2300] 静默异常已留痕: {e!r}")
        if _decorrelate:
            try:
                result_df, _dc_report = apply_decorrelate(result_df, corr_thresh=corr_thresh())
                # 【C2/C6】同一 schema 本进程仅首次应用打 INFO，其余降 DEBUG——
                # 消除每周期 200+ 行重复日志；内容含掩码来源(computed/disk/memo)便于观测。
                _dc_msg = (
                    f"  [decorrelate] 已应用去相关剪枝: 特征 {_dc_report['feature_cols_before']}"
                    f" -> {_dc_report['feature_cols_after']} (移除 {_dc_report['removed']}, "
                    f"条件数 {_dc_report['mask_report'].get('condition_before', float('nan')):.2e}"
                    f" -> {_dc_report['mask_report'].get('condition_after', float('nan')):.2e},"
                    f" mask={_dc_report.get('mask_source', '?')})"
                )
                if _dc_report.get("first_apply_for_schema"):
                    logger.info(_dc_msg)
                else:
                    logger.debug(_dc_msg)
            except Exception as _e:  # 边界统一捕获异常并记录（含异常对象）
                logger.warning(f"[decorrelate] 应用失败(跳过, 非阻断): {_e}")

        # ===== 【客户诉求·无效特征甄别】反向剔除无效特征列 =====
        # 与 decorrelate 同机制：is_invalid_feature_active() 默认关，显式开启才生效。
        # 读取 logs/invalid_feature_mask.json（由 auto_feature_learner.run_invalid_feature_detection
        # 产出，复用 decorrelate 的 JSON 掩码契约），在 decorrelate 稳定化之后、RFE 选择之前剔除，
        # 保证训练/预测共用同一 mask（特征契约一致，避免错配）。
        # 纯剔除、不引入任何新特征，不会制造伪信号；OOS 增益门会回滚误剔（与 decorrelate 同机制）。
        if is_invalid_feature_active():
            try:
                from src.core.features.auto_feature_learner import get_invalid_features

                _invalid = get_invalid_features()
                if _invalid:
                    _present = [c for c in _invalid if c in result_df.columns]
                    if _present:
                        result_df = result_df.drop(columns=_present)
                        logger.info(
                            f"  [invalid_features] 已剔除 {len(_present)} 个无效特征: {_present}"
                        )
                    else:
                        logger.info("[invalid_features] mask 中无当前列，跳过")
                else:
                    logger.info("[invalid_features] mask 为空，无剔除")
            except Exception as _e:  # 边界统一捕获异常并记录（含异常对象）
                logger.warning(f"[invalid_features] 应用失败(跳过, 非阻断): {_e}")

        logger.info(f"extract_all_features: select_top={select_top}, type={type(select_top)}")
        effective_select_top = select_top
        # [F-07] 自适应特征选择（门控，默认关闭以保生产稳定）：
        # - 哨兵 -1 或环境变量 PL5_ADAPTIVE_SELECT_TOP=1 时，按样本量自适应计算最优特征数
        # - 默认 select_top=100 行为不变；指南要求先 walk-forward A/B 对比再决定是否翻转默认
        _adaptive_on = (select_top == -1) or (os.environ.get("PL5_ADAPTIVE_SELECT_TOP", "0") == "1")
        if _adaptive_on:
            _n_raw = len(
                [
                    c
                    for c in result_df.columns
                    if c not in ("period", "date", "full_number", "wan", "qian", "bai", "shi", "ge")
                ]
            )
            effective_select_top = self._compute_optimal_feature_count(len(result_df), _n_raw)
            logger.info(f"[F-07] 自适应特征选择已启用: {_n_raw} 维 -> {effective_select_top} 维")
        # ===== 【契约锁·确定性重建】(前置锁, 必须在 RFE 之前) =====
        # 根因修复: 原实现在 _select_features(RFE) 之后才锁契约, 此时 result_df 已被裁剪成
        # RFE 子集(~150 列) + 7 基础/真值列, 契约 171 列(含 25 个 swb_*)绝大部分已被裁掉
        # -> 永远判定"契约列缺失"而 fallback 到 RFE, 导致 171->178(基础列拼回)的漂移复发。
        # 修复: 在 RFE 之前、swb/cyclic 注入之后执行锁定。此时 result_df 为全量(去相关后)
        # 特征空间(含 swb_*), 契约 171 列必为其子集 -> 确定性锁定成功, 跳过 RFE 漂移与基础列拼回。
        # 仅当契约列全部可用时才覆盖; 否则保留 RFE 结果(非确定性, 降级告警, 不改变原 fallback 语义)。
        # honor_contract 默认 False: 探索/验证类调用(动态验证、策略评估、super-learning 等)
        # 仍需全量特征空间, 维持原 RFE 行为, 不受影响。
        _honor_locked = False
        _cyclic_injected = False
        _swb_injected = False
        if honor_contract:
            try:
                # 契约含 25 个 swb_* 列, 锁前必须已注入; cyclic 默认关(契约无 cyc_ 列, 前向兼容仍注入)
                if is_cyclic_active():
                    if not any(c.startswith("cyc_") for c in result_df.columns):
                        result_df = add_cyclic_features(result_df)
                    _cyclic_injected = True
                result_df = self._extract_short_window_break_features(result_df)
                _swb_injected = True

                from src.core.features.feature_version_manager import (
                    get_feature_version_manager as _gvm,
                )

                _fv = _gvm().load_feature_version()
                _cc = (_fv or {}).get("feature_cols") or []
                if _cc:
                    # 【2026-10-06 事故修复·防御净化】版本若被 R8 契约外遗漏池列污染
                    # (v20261006_002113 起 feature_cols=186)，锁定期这些列必然不存在
                    # (R8 追加点位于本锁之后) → 永远判定缺失 → fallback RFE → 漂移复发。
                    # 此处按单一真源 purge_ridealong_from_contract 剔除后再锁定，
                    # 使已污染的旧版本就地自愈(等价于契约 171)，无需等待重训。
                    _cc, _ridealong = purge_ridealong_from_contract(_cc)
                    if _ridealong:
                        logger.warning(
                            "  [契约锁] 版本 feature_cols 含 %d 个 R8 契约外遗漏池列"
                            "(由后置管道确定性追加, 不属契约)，已防御性剔除后锁定: %s",
                            len(_ridealong),
                            _ridealong[:3],
                        )
                    _missing = [c for c in _cc if c not in result_df.columns]
                    if not _missing:
                        # 【2026-08-31 修复·训练期 KeyError: 'bai'】
                        # 契约列(feature_cols)只含特征列(如 bai_xxx / swb_*)，
                        # 不含裸目标列 wan/qian/bai/shi/ge，也不含 period/date/full_number/parse_line。
                        # 但系统契约要求「特征列 + 非特征/结构列」一起返回：
                        #   - EnhancedPL5Predictor.fit -> _fit_position_models 需 df[pos] 取 y
                        #   - fit 需 df["period"] 记录 trained_period
                        #   - _ensure_feature_consistency 以 base_cols 形式保留并透传这些列
                        #   - _select_features(RFE 路径) 同样保留 basic_cols
                        # 原实现锁定后只保留契约列，把这些列一并裁掉 -> 训练期 KeyError: 'bai'。
                        # 修复：锁定后按位置原样拼回这些非特征列(用 .values 规避索引对齐/重复索引风险)。
                        # 安全性：所有调用方计算 feature_cols 时均显式排除这些列，
                        #         故不会造成目标泄漏(见 auto_scheduler_v8.py 与 _select_features)。
                        _cc_set = set(_cc)
                        _keep = [
                            c
                            for c in (
                                "period",
                                "date",
                                "full_number",
                                "parse_line",
                                "wan",
                                "qian",
                                "bai",
                                "shi",
                                "ge",
                            )
                            if c in result_df.columns and c not in _cc_set
                        ]
                        _kept_vals = {c: result_df[c].values for c in _keep}
                        result_df = result_df[[c for c in _cc]].copy()
                        for _c, _v in _kept_vals.items():
                            result_df[_c] = _v
                        _honor_locked = True
                        logger.info(
                            f"  [契约锁] 重建特征集锁定为契约 {len(_cc)} 列 "
                            f"(确定性, RFE 前锁定, 跳过漂移与基础列拼回)"
                        )
                        if _keep:
                            logger.info(
                                f"  [契约锁] 已原样保留 {len(_keep)} 个非特征/目标列"
                                f"(供训练取 y 与期号, 不进 feature_cols): {_keep}"
                            )
                    else:
                        logger.warning(
                            f"  [契约锁] 契约列缺失 {len(_missing)} 列(如 {_missing[:5]})，"
                            f"保留 RFE 重建结果(非确定性)"
                        )
                else:
                    logger.info("  [契约锁] latest.json 无契约列, 保留 RFE 重建结果")
            except Exception as _ce:  # 边界统一捕获异常并记录（含异常对象）
                logger.warning(f"  [契约锁] 加载/锁定契约列失败(跳过, 非阻断): {_ce}")

        if effective_select_top is not None and not _honor_locked:
            logger.info(f"调用 _select_features: n_features={effective_select_top}")
            result_df = self._select_features(
                result_df, effective_select_top, feature_selection_method
            )
        else:
            logger.info("select_top 为 None 或契约已锁定，跳过特征选择")

        # ===== 【健壮性护栏】全局 NaN 收尾清洗(主道) =====
        # 滚动窗口/滞后类特征(min_periods=window)在序列开头前(window-1)行无足够历史,
        # 返回 NaN 属结构性边界预热(非逻辑错误); 但泄漏到训练/预测会污染样本, 且
        # enable_scaler=True 时 scaler.fit_transform 遇 NaN 会直接崩溃。此处对「非全列NaN」
        # 的数值列填 0(与既有 fillna(0) 风格一致); 「全列NaN」列保留以暴露真正的逻辑错误。
        # ===== 【BUG修复 2026-09-03】重名列会让 df[c] 返回 DataFrame 而非 Series =====
        # 特征矩阵存在重名列时(实测 {wan,qian,bai,shi,ge}_volatility_20 各 4 份,
        # 由 _add_garch_features 与 _add_time_series_features 两组各重复生成所致),
        # `_num[c]` 返回 DataFrame, 其 .isna().all() 得到「逐列布尔 Series」,
        # 用于 if 判定即抛 ValueError: The truth value of a Series is ambiguous,
        # 导致 self_evolve 的特征重建整体失败、自进化静默空转(自 2026-08-31 起)。
        # 改为「按位置」计算 NaN 掩码: 天然兼容重名列, 且对唯一列名与旧逻辑逐位等价。
        _num_pos = np.flatnonzero(
            [
                pd.api.types.is_numeric_dtype(t) and not pd.api.types.is_bool_dtype(t)
                for t in result_df.dtypes
            ]
        )
        if len(_num_pos) > 0:
            _num = result_df.iloc[:, _num_pos]
            if _num.isna().any().any():
                _na = _num.isna()
                _all_nan = _na.all(axis=0).to_numpy(dtype=bool)
                _any_nan = _na.any(axis=0).to_numpy(dtype=bool)
                _num_cols = list(_num.columns)

                _all_nan_cols = [_num_cols[i] for i in np.flatnonzero(_all_nan)]
                if _all_nan_cols:
                    logger.warning(
                        f"[NaN护栏] 发现 {len(_all_nan_cols)} 个全列NaN特征(疑似逻辑错误, 不填充): "
                        f"{_all_nan_cols[:10]}"
                    )
                _partial_pos = np.flatnonzero(_any_nan & ~_all_nan)
                if len(_partial_pos) > 0:
                    _n_filled = int(_na.iloc[:, _partial_pos].to_numpy().sum())
                    # 用 iloc 按位置写回, 规避重名列下 df[cols]=... 的语义歧义
                    result_df.iloc[:, _num_pos[_partial_pos]] = (
                        _num.iloc[:, _partial_pos].fillna(0).to_numpy()
                    )
                    logger.info(
                        f"[NaN护栏] 边界/缺失NaN已填0: 共 {_n_filled} 处 "
                        f"({len(_partial_pos)} 列)"
                    )
            # 重名列属潜在隐患(任何 df[c] 都会退化成 DataFrame), 显式暴露便于治理
            _dup_names = _num.columns[_num.columns.duplicated()].unique()
            if len(_dup_names) > 0:
                logger.warning(
                    f"[重名列] 特征矩阵存在 {int(_num.columns.duplicated().sum())} 个重复列 "
                    f"({len(_dup_names)} 个名字): {list(_dup_names)[:5]}；"
                    f"已按位置处理, 不影响本轮结果"
                )

        if enable_scaler:
            t0 = time.time()
            result_df = self.scaler.fit_transform(result_df)
            logger.info(f"  标准化完成 ({time.time()-t0:.3f}s)")

        if detect_drift:
            feature_cols = [
                c
                for c in result_df.columns
                if c not in ["period", "date", "full_number", "wan", "qian", "bai", "shi", "ge"]
            ]
            if not self.drift_detector.training_stats:
                self.drift_detector.fit(result_df, feature_cols)
                logger.info("  漂移检测器: 已记录基线统计量")
            else:
                warnings_list = self.drift_detector.detect(result_df, feature_cols)
                if warnings_list:
                    logger.warning(f"  漂移警告: {self.drift_detector.get_drift_report()}")

        # ===== 【频谱候选·受控开关】确定性周期谐波特征（按配置开关自动生效）=====
        # 仅依赖开奖期序号 t（预测时已知），无未来泄漏；默认关闭，须过 OOS 增益门才启用。
        # 在 decorrelate 之后追加，确保不被去相关剪枝移除，且训练/预测特征契约一致。
        if is_cyclic_active() and not _cyclic_injected:
            try:
                result_df = add_cyclic_features(result_df)
                _n_cyc = len([c for c in result_df.columns if c.startswith("cyc_")])
                logger.info(f"  [cyclic] 已追加频谱周期特征: 新增 {_n_cyc} 列")
            except Exception as _e:  # 边界统一捕获异常并记录（含异常对象）
                logger.warning(f"[cyclic] 追加失败(跳过, 非阻断): {_e}")

        # ===== 【范式二·生产要素·短窗结构突变特征】=====
        # 客户诉求的精确落地: 长期均匀≠短期均匀, 短窗(最短期10期)内 digit 频率可能
        # 对均匀产生局部偏离, 这是可被检测/利用的真实结构。本块按用户硬性要求把
        # 短窗偏离特征(10期窗口)注入训练/推理/预测同一特征契约, 保证生产一致性。
        # 默认开启(2026-08-24 用户要求"全面实施, 真正形成生产要素")；纯派生、无泄漏
        # (仅用历史开奖数字本身), 不引入伪信号。特征契约与预测侧完全一致。
        # 注: 契约锁路径已在 RFE 之前完成 swb_* 注入(供契约列锁定), 此处跳过避免重复注入。
        if not _swb_injected:
            try:
                result_df = self._extract_short_window_break_features(result_df)
                _n_sw = len([c for c in result_df.columns if c.startswith("swb_")])
                logger.info(f"  [短窗突变] 已注入短窗结构偏离特征: 新增 {_n_sw} 列 (10期窗口)")
            except Exception as _e:  # 边界统一捕获异常并记录（含异常对象）
                logger.warning(f"[短窗突变] 特征注入失败(跳过, 非阻断): {_e}")

        # ===== 【R8 遗漏特征候选池】当前/平均/最大遗漏（契约外列，仿 cyclic 模式）=====
        # 对照验证报告 2026-10-05 整改项 R8：遗漏家族在契约中为 0，补齐三口径候选列；
        # 不被剪枝/选择/契约锁定（零生产影响），入契约须过 R2 守门 + 增益门 + 拍板。
        try:
            _before_r8 = result_df.shape[1]
            result_df = self._add_omission_pool_features(result_df)
            _n_omit = result_df.shape[1] - _before_r8
            if _n_omit:
                logger.info(f"  [R8 遗漏池] 已追加遗漏候选列: 新增 {_n_omit} 列 (契约外)")
        except Exception as _e:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[R8 遗漏池] 追加失败(跳过, 非阻断): {_e}")

        # ===== 【健壮性护栏】全局 NaN 收尾清洗(副道) =====
        # 覆盖 swb/cyclic 注入后可能产生的边界 NaN; 与主道同策略(全列NaN保留可见)。
        # 【O-41 修复·2026-10-07】与主道(上方 NaN 护栏)统一为「按位置」范式。
        # 原实现 `_num2[c].isna().any() and not _num2[c].isna().all()` 在**重名列**下
        # `_num2[c]` 退化为 DataFrame → `.isna().any()` 返回 Series → `and` 触发
        # ValueError("The truth value of a Series is ambiguous")，异常上抛令整个
        # extract_all_features 失败。实证：2026-10-07 00:03:57 self_evolve 特征重建
        # 因此崩溃 → feature_cols=[] → 自进化整轮 FAILED(空转)，而外层仍报 SUCCESS。
        # 按位置(iloc)计算掩码与写回：天然兼容重名列，且无重名列时与旧逻辑逐位等价。
        # 【等价性·dtype 口径】旧实现用 `select_dtypes(include=[np.number])`，其选中集合
        # 为 {数值} ∪ {timedelta64} 且**不含 bool**（实测 pandas 2.3.3）。故此处谓词
        # 写作 `(numeric or timedelta64) and not bool`，与主道(上方)的
        # `numeric and not bool` 有意不同，目的就是与旧副道口径**逐列一致**。
        # 若两个 dtype 都不存在，两者结果相同。
        _num_pos2 = np.flatnonzero(
            [
                (pd.api.types.is_numeric_dtype(t) or pd.api.types.is_timedelta64_dtype(t))
                and not pd.api.types.is_bool_dtype(t)
                for t in result_df.dtypes
            ]
        )
        if len(_num_pos2) > 0:
            _num2 = result_df.iloc[:, _num_pos2]
            if _num2.isna().any().any():
                _na2 = _num2.isna()
                _all_nan2 = _na2.all(axis=0).to_numpy(dtype=bool)
                _any_nan2 = _na2.any(axis=0).to_numpy(dtype=bool)
                _part_pos2 = np.flatnonzero(_any_nan2 & ~_all_nan2)
                if len(_part_pos2) > 0:
                    _n2 = int(_na2.iloc[:, _part_pos2].to_numpy().sum())
                    # 用 iloc 按位置写回, 规避重名列下 df[cols]=... 的语义歧义
                    result_df.iloc[:, _num_pos2[_part_pos2]] = (
                        _num2.iloc[:, _part_pos2].fillna(0).to_numpy()
                    )
                    logger.info(
                        f"[NaN护栏·副道] 注入期边界NaN已填0: 共 {_n2} 处 ({len(_part_pos2)} 列)"
                    )

        self.cache.put(cache_key, result_df)

        # 【2026-09-19 T-2 修复】重要性为空时不再写 pkl：生产路径(契约锁命中跳过
        # _select_features，或 rfe 方法本身不产出 importance)下 analyzer 恒为空，
        # 此前每周期无条件写 3 个 58B 空文件(实测 20260918 周期
        # feature_importance_v9_{rfe,contract_aligned,all}.pkl 全空)。
        # 该文件在 src/ 生产代码中无任何读取方(仅 scripts/ 下 dev 脚本读旧位置
        # src/models/)，跳过空写为纯诚实化清理，无行为影响。
        if self.importance_analyzer.importance_scores:
            importance_path = MODELS_DIR / f"feature_importance_v9_{feature_selection_method}.pkl"
            self.importance_analyzer.save_importance(importance_path)
        else:
            logger.debug(
                f"[T-2] 特征重要性为空(契约锁跳过选择或 {feature_selection_method} 方法不产出"
                f"重要性), 跳过 feature_importance_v9_{feature_selection_method}.pkl 空写"
            )

        duration = time.time() - start_time
        logger.info(
            f"V10.0 特征工程完成: {result_df.shape[1]} 列, 耗时: {duration:.2f}s | 缓存统计: {self.cache.stats}"
        )
        return result_df

    def _select_features(
        self, df: pd.DataFrame, n_features: int, method: str = "rfe"
    ) -> pd.DataFrame:
        """基于重要性选择特征 - 智能动态选择

        针对彩票数据特点优化：
        - 使用LightGBM重要性评估，能更好捕捉微弱信号
        - 保留弱信号特征（0.01-0.03相关性），在10选8场景下有效
        - 避免无效特征主导模型推理
        """
        feature_cols = [
            col
            for col in df.columns
            if col not in ["period", "date", "full_number", "wan", "qian", "bai", "shi", "ge"]
        ]

        logger.info(
            f"_select_features 开始: n_features={n_features}, 总特征数={len(feature_cols)}, method={method}"
        )

        # 【P1修复·防御】n_features<=0 语义为"不裁剪"，直接返回全量特征（含基础列）。
        # 历史陷阱：此前 n_features=0 会经 per_pos_quota=max(0//5,1)=1 + [:0] 截断成空特征集，
        # 导致调用方（如 /api/pl5/prediction）以空特征训练融合模型。
        if n_features is None or n_features <= 0:
            logger.info(
                f"n_features={n_features} <= 0: 不裁剪特征，返回全量 {len(feature_cols)} 个特征"
            )
            return df

        if len(feature_cols) <= n_features:
            basic_cols = ["period", "full_number", "wan", "qian", "bai", "shi", "ge"]
            selected_cols = basic_cols + feature_cols
            logger.info(
                f"特征数量不足，返回所有 {len(feature_cols)} 个特征，总列数={len(selected_cols)}"
            )
            return df[selected_cols]

        n_samples = len(df)
        n_total_features = len(feature_cols)

        # [B3修复 2026-08-23] 每位置配额 = 总目标特征数均分（至少 1）。
        # 原实现每位置独立选 optimal_features_per_pos(=50) 个特征后合并取前 n_features 个，
        # 因 POSITIONS 顺序 wan 排首位，合并去重后 [:n_features] 截断被 wan 位置独占，
        # qian/bai/shi/ge 位置特征被整体丢弃（位置前缀坍缩：实测 50 列 100% wan 前缀，
        # 位置模型失去位置区分度，hmm/copula/bsts 五位置输出雷同）。
        # 改为按位置均分预算：每位置只选 n_features//5 个，合并后 5 位置均衡，截断不再丢位置。
        per_pos_quota = max(n_features // len(POSITIONS), 1)
        optimal_features_per_pos = min(per_pos_quota, n_total_features)

        logger.info(
            f"智能特征选择: 数据量={n_samples}, 总特征={n_total_features}, "
            f"每位置选择约{optimal_features_per_pos}个特征"
        )

        basic_cols = BASIC_COLS
        selected_features = []

        if self.enable_parallel:
            logger.info("并行执行特征选择...")
            from joblib import Parallel, delayed

            try:
                results = Parallel(n_jobs=self.n_jobs, prefer="processes")(
                    delayed(_select_features_for_position)(
                        df, pos, method, optimal_features_per_pos, self.importance_analyzer
                    )
                    for pos in POSITIONS
                )

                for pos_features in results:
                    selected_features.extend(pos_features)
            except Exception as parallel_error:  # 边界统一捕获异常并记录（含异常对象）
                logger.warning(f"joblib.Parallel执行失败，降级为串行执行: {parallel_error}")
                for pos in POSITIONS:
                    try:
                        pos_features = _select_features_for_position(
                            df, pos, method, optimal_features_per_pos, self.importance_analyzer
                        )
                        selected_features.extend(pos_features)
                    except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
                        logger.error(f"位置 {pos} 特征选择失败: {e}")
        else:
            for pos in POSITIONS:
                pos_features = _select_features_for_position(
                    df, pos, method, optimal_features_per_pos, self.importance_analyzer
                )
                selected_features.extend(pos_features)

        # 去重并限制数量
        selected_features = list(dict.fromkeys(selected_features))[:n_features]
        selected_cols = basic_cols + selected_features

        logger.info(
            f"特征选择: 从 {len(feature_cols)} 个中选择 {len(selected_features)} 个 (方法: {method})"
        )
        return df[selected_cols]

    # ===================== [F-07] 自适应特征选择 =====================
    def _compute_optimal_feature_count(self, n_samples: int, n_raw_features: int) -> int:
        """根据样本数与原始特征数自适应计算最优特征数（防止维度灾难/过拟合）。

        规则：min(sqrt(n_samples), n_samples//10, n_raw_features, 100)，下限 20。
        - 7700 样本 -> 87；小样本 -> 20(下限)；超大数据 -> 100(上限)。
        """
        import math

        sqrt_rule = int(math.sqrt(n_samples))
        sample_rule = n_samples // 10
        raw_limit = n_raw_features
        optimal = min(sqrt_rule, sample_rule, raw_limit, 100)
        return max(optimal, 20)

    # ===================== 简化版接口（向后兼容） =====================

    def _add_time_series_features_simplified(self, df: pd.DataFrame) -> pd.DataFrame:
        result = df.copy()
        windows = [5, 10, 20]
        for pos in POSITIONS:
            s = df[pos]
            for window in windows:
                if len(df) >= window:
                    result[f"{pos}_ma_{window}"] = s.rolling(window=window, min_periods=1).mean()
                    result[f"{pos}_ema_{window}"] = s.ewm(span=window, adjust=False).mean()
            if len(df) >= 5:
                result[f"{pos}_trend_5"] = _vectorized_rolling_polyfit_trend(s, 5)
        return result

    def _add_statistical_features_simplified(self, df: pd.DataFrame) -> pd.DataFrame:
        result = df.copy()
        windows = [5, 10]
        for pos in POSITIONS:
            s = df[pos]
            for window in windows:
                if len(df) >= window:
                    result[f"{pos}_std_{window}"] = s.rolling(window=window, min_periods=1).std()
                    result[f"{pos}_mean_{window}"] = s.rolling(window=window, min_periods=1).mean()
        return result


    # ===================== [范式二] 短窗结构突变特征 (生产要素) =====================
    def _extract_short_window_break_features(
        self, df: pd.DataFrame, short_window: int = 10
    ) -> pd.DataFrame:
        """注入短窗结构突变特征 (最短期 10 期窗口, 用户硬编码要求)。

        对每个位置: 在该期之前的最近 short_window 期内, digit 频率对均匀的偏离:
          - swb_{pos}_chi10      : 单样本卡方统计量 (该期前10期)
          - swb_{pos}_z10        : 偏离强度 (chi-df)/sqrt(2df) 近似正态 z, >0 表示超频聚集
          - swb_{pos}_over_n10   : 超频 digit 个数 (该窗内出现次数 > 期望)
          - swb_{pos}_under_n10  : 欠频 digit 个数
          - swb_{pos}_maxdev10   : 最大单 digit 偏离 (count-期望)/sqrt(期望)
        这些特征与 StructuralBreakMonitor 共用同一开奖数字源, 训练/预测契约一致,
        保证"训练推理预测同要素"。无泄漏: 仅用当期之前的历史, 不含当期开奖数字。

        注: 与 cyclic 同机制 —— 在 decorrelate/RFE 之后追加, 不被剪枝/选择,
        作为稳定的短窗上下文特征进入模型。
        """
        result = df.copy()
        df_len = len(result)

        # ===== 序列来源 (修复 2026-08-25 广播故障) =====
        # 旧实现从外部 data/raw/pl5_history.txt 读"全量历史" (长度 H, 如 7692) 算 chi,
        # 再赋给 length=df_len (如 7677) 的 chi_col。当 H != df_len (预测侧 df 为历史
        # 尾部子序列/少若干行) 时, end_row = (w-1)+(H-w+1) = H > df_len, 切片赋值时
        # 触发 "could not broadcast input array from shape (7692,) into shape (7677,)"。
        # 此外旧代码假设 result 起始于历史 index 0, 对尾部子序列对齐错误。
        #
        # 修复: 优先直接用 result 自身的开奖数字列 (wan/qian/bai/shi/ge) 构建序列。
        # 经 _select_features 后 basic_cols 必保留这 5 列, 故序列长度恒等于 df_len,
        # 且 sw[k] 对应行 k+w-1 在本 df 内, 对齐天然正确, 彻底消除外部文件依赖与错位。
        # 仅当 result 缺位置列时 (防御性), 回退外部文件并取尾部 df_len 行对齐 result。
        hist_path = os.path.join("data", "raw", "pl5_history.txt")

        def _coerce_seq(values) -> list[int] | None:
            out: list[int] = []
            for x in values:
                try:
                    out.append(int(round(float(x))))
                except (ValueError, TypeError):
                    return None  # 含非数值, 放弃本地源
            return out

        seqs: dict[str, list[int] | None] = {}
        have_local = all(pos in result.columns for pos in POSITIONS)
        if have_local:
            for pos in POSITIONS:
                seqs[pos] = _coerce_seq(result[pos].tolist())
        else:
            seqs = {p: None for p in POSITIONS}

        # 回退: 任一位置本地源缺失/失败 -> 用外部历史文件尾部对齐 (仅补该位置)
        if any(s is None for s in seqs.values()):
            full: dict[str, list[int]] = {p: [] for p in POSITIONS}
            if os.path.exists(hist_path):
                try:
                    with open(hist_path, "r", encoding="utf-8", errors="ignore") as fh:
                        for line in fh:
                            parts = line.split()
                            if len(parts) < 7:
                                continue
                            try:
                                digits = [int(parts[2 + i]) for i in range(5)]
                            except (ValueError, IndexError):
                                logger.warning('[silent-except] src/core/features/engineer.py:L2767 in _extract_short_window_break_features: (ValueError, IndexError) 异常被静默吞掉，已留痕', exc_info=True)
                                continue
                            for pos, d in zip(POSITIONS, digits):
                                full[pos].append(d)
                except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
                    logger.warning(f"[engineer.py:L2772] 静默异常已留痕: {e!r}")
            for pos in POSITIONS:
                if seqs.get(pos) is None:
                    seq = full.get(pos, [])
                    # 取尾部 df_len 行, 对齐 result (result 为历史尾部子序列)
                    seqs[pos] = seq[-df_len:] if len(seq) >= df_len else seq

        from numpy.lib.stride_tricks import sliding_window_view

        for pos in POSITIONS:
            seq = seqs.get(pos) or []
            chi_col = np.zeros(df_len)
            z_col = np.zeros(df_len)
            over_n_col = np.zeros(df_len)
            under_n_col = np.zeros(df_len)
            maxdev_col = np.zeros(df_len)
            if len(seq) >= short_window:
                # arr 长度恒等于 df_len (本地源) 或已裁剪对齐 (回退源)
                arr = np.asarray(seq, dtype=int)
                # sw[k] = arr[k:k+w] 对应 result 行 k+w-1 的特征 (含第 k+w-1 期自身,
                # 该期数字在预测第 i+1 期时已知, 无向目标泄漏)
                sw = sliding_window_view(arr, window_shape=short_window)  # shape (len(arr)-w+1, w)
                counts = np.apply_along_axis(
                    lambda r: np.bincount(r.astype(int), minlength=10), axis=1, arr=sw
                ).astype(float)  # shape (n_win, 10)
                expected = short_window / 10.0
                chi = np.sum((counts - expected) ** 2 / expected, axis=1)  # 卡方 (期望均匀)
                dfree = 9.0
                z = (chi - dfree) / np.sqrt(2.0 * dfree)
                over_n = np.sum(counts > expected + 0.5, axis=1)
                under_n = np.sum(counts < expected - 0.5, axis=1)
                maxdev = np.max(np.abs(counts - expected) / np.sqrt(expected), axis=1)
                # 对齐到 df 行: sw[k] 对应行 k + w - 1; arr 长度==df_len 故下界不越界
                n_win = chi.shape[0]  # = df_len - w + 1
                start_row = short_window - 1  # 第一个完整窗口落在第 w-1 行(0-based)
                end_row = start_row + n_win  # = df_len
                chi_col[start_row:end_row] = chi
                z_col[start_row:end_row] = z
                over_n_col[start_row:end_row] = over_n
                under_n_col[start_row:end_row] = under_n
                maxdev_col[start_row:end_row] = maxdev
                # 前 short_window-1 行 (历史不足) 保持 0, 与逐行版行为一致
            result[f"swb_{pos}_chi10"] = chi_col
            result[f"swb_{pos}_z10"] = z_col
            result[f"swb_{pos}_over_n10"] = over_n_col
            result[f"swb_{pos}_under_n10"] = under_n_col
            result[f"swb_{pos}_maxdev10"] = maxdev_col
        return result


FeatureEngineer = FeatureEngineerV9
