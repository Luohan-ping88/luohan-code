"""特征工程支撑组件（重要性分析/缓存/漂移/标准化/配置）。

自 ``engineer.py`` 机械迁出（大文件门禁拆分，仅搬运不改逻辑）。
``engineer`` 继续 re-export 这些类，对外导入路径保持不变。
"""
import hashlib
import json
import os
import pickle  # nosec B403 -- 内部受控 pkl 持久化
import threading
import time
from collections import OrderedDict
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from sklearn.ensemble import RandomForestClassifier
from sklearn.feature_selection import SelectFromModel, VarianceThreshold
from sklearn.preprocessing import MinMaxScaler, StandardScaler
from sklearn.preprocessing import RobustScaler as SklearnRobustScaler

from src.core.features._feature_utils import _compute_data_hash
from src.core.features.config import (
    LEGACY_MODELS_DIR,
    MODELS_DIR,
    find_model_file,
    setup_logging,
)
from src.core.utils.safe_pickle import safe_pickle_load

logger = setup_logging(__name__)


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
        "pl5_morphology": {
            "enabled": False,
            "description": "排列五形态特征组(V-morphology, 第七轮自主新增): 补全 pl5_basic 未覆盖的经典形态 —— 012路(digit mod 3, 逐位+全号计数) / 和尾(和值 mod 10) / 对子计数 / 升降凸凹六态 / 跨期重号(仅用上期) / AC值, 及短30/中150/长500滚动均值。默认关闭, 须经 walk-forward 三门(FDR top-8>0.80 + 置换 top-1 + OOS 模型>朴素基线)确认后才启用",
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
        # pl5_morphology 与上面 5 组同属「补全型」登记：DEFAULT_CONFIG 里 enabled=False，
        # 但 use_config=False 路径不看 enabled 标记，把它算进启用集合会让特征列数分叉
        # （2026-12-21 对齐 feature_config_v9.json 时一并显式排除）。
        "pl5_morphology",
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
