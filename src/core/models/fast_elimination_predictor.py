"""
高效排除法预测器 V1.0 - 简化架构，提高性能

核心改进：
1. 向量化特征提取，消除循环
2. 单一模型架构（随机森林）
3. 排除法预测逻辑
4. 快速训练和预测
"""

import logging  # noqa: F401  # 保留：改动前供 logging.getLogger 使用，避免删除引入未知依赖
import time
from typing import Any

import numpy as np
import pandas as pd
from sklearn.ensemble import RandomForestClassifier
from sklearn.preprocessing import StandardScaler

from src.core.utils.logger import get_logger

# 【O-32 A-03 2026-09-30】迁移至 PL5 命名空间：原 __name__ logger 的 INFO
# 被 root handler（WARNING 级）静默丢弃；DetailFormatter 剥离 "PL5." 前缀后
# 渲染标签与本迁移前逐字符相同。
logger = get_logger(__name__)

POSITIONS = ["wan", "qian", "bai", "shi", "ge"]


class FastEliminationPredictor:
    """高效排除法预测器"""

    def __init__(self, n_estimators: int = 50, max_depth: int = 6):
        self.models: dict[str, RandomForestClassifier] = {}
        self.scalers: dict[str, StandardScaler] = {}
        self.is_trained = False
        self.n_estimators = n_estimators
        self.max_depth = max_depth

    def _build_features_vectorized(self, series: pd.Series) -> np.ndarray:
        """向量化特征提取"""
        n = len(series)
        X = []

        for i in range(30, n):
            window = series.iloc[i - 30 : i].values

            freq = np.bincount(window, minlength=10) / 30

            omission = np.array(
                [
                    i - np.max(np.where(window == d)[0]) if np.any(window == d) else 30
                    for d in range(10)
                ]
            )

            diffs = np.abs(window[1:] - window[:-1])
            adjacent_count = np.sum(diffs == 1)
            pair_count = np.sum(diffs == 0)

            features = np.concatenate([freq, omission, [adjacent_count, pair_count]])
            X.append(features)

        return np.array(X)

    def fit(self, df: pd.DataFrame):
        """训练模型"""
        logger.info("[FastEliminationPredictor] 开始训练...")
        start_time = time.time()

        for pos in POSITIONS:
            series = df[pos]
            X = self._build_features_vectorized(series)

            if len(X) < 100:
                logger.warning(f"位置 {pos} 训练样本不足: {len(X)}")
                continue

            y = series.iloc[30:].values[: len(X)]

            self.scalers[pos] = StandardScaler()
            X_scaled = self.scalers[pos].fit_transform(X)

            model = RandomForestClassifier(
                n_estimators=self.n_estimators, max_depth=self.max_depth, random_state=42, n_jobs=-1
            )
            model.fit(X_scaled, y)
            self.models[pos] = model

            logger.info(f"  位置 {pos} 训练完成 (样本: {len(X)})")

        self.is_trained = True
        elapsed = time.time() - start_time
        logger.info(f"[FastEliminationPredictor] 训练完成，耗时 {elapsed:.2f} 秒")

    def predict_proba(self, df: pd.DataFrame, pos: str) -> np.ndarray:
        """预测指定位置各数字的概率"""
        if pos not in self.models:
            return np.ones(10) / 10

        series = df[pos].tail(30).values

        freq = np.bincount(series, minlength=10) / 30

        omission = np.array(
            [
                30 - np.max(np.where(series == d)[0]) if np.any(series == d) else 30
                for d in range(10)
            ]
        )

        diffs = np.abs(series[1:] - series[:-1])
        adjacent_count = np.sum(diffs == 1)
        pair_count = np.sum(diffs == 0)

        features = np.concatenate([freq, omission, [adjacent_count, pair_count]]).reshape(1, -1)

        if pos in self.scalers:
            features = self.scalers[pos].transform(features)

        probs = self.models[pos].predict_proba(features)[0]
        probs = probs / (probs.sum() + 1e-12)

        return probs

    def predict(self, df: pd.DataFrame, top_k: int = 8) -> dict[str, dict[str, Any]]:
        """预测各位置的Top-k数字"""
        if not self.is_trained:
            return {
                pos: {"top_k": list(range(10))[:top_k], "probabilities": [0.1] * top_k}
                for pos in POSITIONS
            }

        result = {}

        for pos in POSITIONS:
            probs = self.predict_proba(df, pos)

            n_eliminate = max(0, 10 - top_k)
            elimination_indices = np.argsort(probs)[:n_eliminate]
            eliminated = set(elimination_indices)

            selected = [d for d in range(10) if d not in eliminated]
            selected_probs = [float(probs[d]) for d in selected]

            result[pos] = {
                "top_k": selected,
                "probabilities": selected_probs,
                "eliminated": list(eliminated),
                "all_probabilities": {int(d): float(probs[d]) for d in range(10)},
            }

        return result


def evaluate_predictor(predictor, df: pd.DataFrame, test_periods: int = 50) -> dict[str, float]:
    """评估预测器"""
    results = {pos: {"correct": 0, "total": 0} for pos in POSITIONS}

    start_idx = max(0, len(df) - test_periods)

    for i in range(start_idx, len(df) - 1):
        train_df = df.iloc[:i]
        actual = df.iloc[i]

        try:
            pred = predictor.predict(train_df, top_k=8)

            for pos in POSITIONS:
                if pos in pred and pos in actual:
                    actual_num = int(actual[pos])
                    top8 = pred[pos].get("top_k", [])
                    if actual_num in top8:
                        results[pos]["correct"] += 1
                    results[pos]["total"] += 1
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"评估第{i}期失败: {e}")
            continue

    overall_correct = sum(results[pos]["correct"] for pos in POSITIONS)
    overall_total = sum(results[pos]["total"] for pos in POSITIONS)

    return {
        "overall_top8": overall_correct / overall_total if overall_total > 0 else 0,
        "per_position": {
            pos: results[pos]["correct"] / results[pos]["total"] if results[pos]["total"] > 0 else 0
            for pos in POSITIONS
        },
    }


if __name__ == "__main__":
    import os
    import sys

    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

    from src.core.data.collector import PL5DataCollector

    collector = PL5DataCollector()
    df = collector.load_processed_data()
    if df is None:
        df = collector.load_local_data()

    if df is None:
        print("数据加载失败")
        sys.exit(1)

    print(f"数据量: {len(df)} 期")
    print()

    predictor = FastEliminationPredictor()
    predictor.fit(df)

    print("=" * 60)
    print("高效排除法预测器评估")
    print("=" * 60)
    result = evaluate_predictor(predictor, df, test_periods=50)
    print(f"总体 Top-8命中率: {result['overall_top8']:.4f}")
    for pos, rate in result["per_position"].items():
        print(f"  位置 {pos}: {rate:.4f}")

    print()
    print("随机基线:")
    print("  Top-8随机命中: 0.8000")
