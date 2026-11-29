"""
Baseline预测器 V1.0 - 基于统计规则的排除法预测
核心思路：识别最不可能出现的2个数字并排除，剩余8个作为预测结果

关键特征：
1. 遗漏值分析 - 长期未出现的数字回补概率高
2. 冷热号切换 - 热号持续、冷号回补的周期性
3. 邻号规律 - 相邻数字出现的概率
4. 对子/连号模式 - 重复数字和连续数字的规律
"""

import logging  # noqa: F401  # 保留：改动前供 logging.getLogger 使用，避免删除引入未知依赖
from typing import Any

import numpy as np
import pandas as pd

from src.core.utils.logger import get_logger

# 【O-32 A-03 2026-09-30】迁移至 PL5 命名空间：原 __name__ logger 的 INFO
# 被 root handler（WARNING 级）静默丢弃；DetailFormatter 剥离 "PL5." 前缀后
# 渲染标签与本迁移前逐字符相同。
logger = get_logger(__name__)

POSITIONS = ["wan", "qian", "bai", "shi", "ge"]


class StatisticalEliminationPredictor:
    """基于统计规则的排除法预测器"""

    def __init__(self):
        self.analysis_window = 30
        self.hot_threshold = 0.15
        self.cold_threshold = 0.05
        self.omission_weight = 0.4
        self.frequency_weight = 0.3
        self.pattern_weight = 0.3

    def _compute_omission(self, series: pd.Series) -> np.ndarray:
        """计算每个数字的遗漏值（距离上次出现的期数）"""
        omission = np.zeros(10)
        last_occurrence = {d: -1 for d in range(10)}

        for i, val in enumerate(series):
            last_occurrence[int(val)] = i

        for d in range(10):
            if last_occurrence[d] == -1:
                omission[d] = len(series)
            else:
                omission[d] = len(series) - last_occurrence[d]

        return omission

    def _compute_frequency(self, series: pd.Series) -> np.ndarray:
        """计算每个数字的频率"""
        freq = np.zeros(10)
        for val in series:
            freq[int(val)] += 1
        return freq / len(series) if len(series) > 0 else freq

    def _compute_pattern_score(self, series: pd.Series) -> np.ndarray:
        """计算模式分数（邻号、对子、连号）"""
        score = np.zeros(10)

        if len(series) < 5:
            return score

        for i in range(1, len(series)):
            prev = int(series.iloc[i - 1])
            curr = int(series.iloc[i])

            if abs(curr - prev) == 1:
                score[curr] += 0.5
                score[prev] += 0.25

            if curr == prev:
                score[curr] += 0.3

        for i in range(2, len(series)):
            a, b, c = int(series.iloc[i - 2]), int(series.iloc[i - 1]), int(series.iloc[i])
            if abs(b - a) == 1 and abs(c - b) == 1:
                score[a] += 0.2
                score[b] += 0.2
                score[c] += 0.2

        return score / len(series) if len(series) > 0 else score

    def _compute_elimination_score(self, series: pd.Series) -> np.ndarray:
        """计算每个数字的排除分数（越高越应该被排除）"""
        window_series = (
            series.iloc[-self.analysis_window :] if len(series) > self.analysis_window else series
        )

        omission = self._compute_omission(window_series)
        freq = self._compute_frequency(window_series)
        pattern = self._compute_pattern_score(window_series)

        omission_normalized = omission / (omission.max() + 1e-12)
        freq_normalized = freq / (freq.max() + 1e-12)
        pattern_normalized = pattern / (pattern.max() + 1e-12) if pattern.max() > 0 else pattern

        elimination_score = (
            (1 - omission_normalized) * self.omission_weight
            + (1 - freq_normalized) * self.frequency_weight
            + (1 - pattern_normalized) * self.pattern_weight
        )

        return elimination_score

    def predict(self, df: pd.DataFrame, top_k: int = 8) -> dict[str, dict[str, Any]]:
        """预测各位置的Top-k数字（基于排除法）"""
        result = {}

        for pos in POSITIONS:
            if pos not in df.columns:
                continue

            series = df[pos]
            elimination_score = self._compute_elimination_score(series)

            elimination_indices = np.argsort(elimination_score)[::-1]

            n_eliminate = max(0, 10 - top_k)
            eliminated = set(elimination_indices[:n_eliminate])

            selected = [d for d in range(10) if d not in eliminated]

            probabilities = np.zeros(10)
            for d in selected:
                probabilities[d] = 1.0 / len(selected)

            result[pos] = {
                "top_k": selected,
                "probabilities": [float(probabilities[d]) for d in selected],
                "eliminated": list(eliminated),
                "elimination_scores": {int(d): float(elimination_score[d]) for d in range(10)},
            }

        return result


class FrequencyBasedPredictor:
    """纯频率统计预测器（作为对比基线）"""

    def predict(self, df: pd.DataFrame, top_k: int = 8) -> dict[str, dict[str, Any]]:
        result = {}

        for pos in POSITIONS:
            if pos not in df.columns:
                continue

            series = df[pos]
            freq = np.zeros(10)
            for val in series:
                freq[int(val)] += 1

            freq = freq / len(series) if len(series) > 0 else freq

            top_indices = np.argsort(freq)[::-1][:top_k]

            result[pos] = {
                "top_k": [int(i) for i in top_indices],
                "probabilities": [float(freq[i]) for i in top_indices],
                "frequency": {int(d): float(freq[d]) for d in range(10)},
            }

        return result


def evaluate_predictor(predictor, df: pd.DataFrame, test_periods: int = 50) -> dict[str, float]:
    """评估预测器的命中率"""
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
    print(f"最新期号: {df['period'].max()}")
    print()

    elimination_predictor = StatisticalEliminationPredictor()
    frequency_predictor = FrequencyBasedPredictor()

    print("=" * 60)
    print("统计排除法预测器评估")
    print("=" * 60)
    result1 = evaluate_predictor(elimination_predictor, df, test_periods=50)
    print(f"总体 Top-8命中率: {result1['overall_top8']:.4f}")
    for pos, rate in result1["per_position"].items():
        print(f"  位置 {pos}: {rate:.4f}")

    print()
    print("=" * 60)
    print("纯频率预测器评估")
    print("=" * 60)
    result2 = evaluate_predictor(frequency_predictor, df, test_periods=50)
    print(f"总体 Top-8命中率: {result2['overall_top8']:.4f}")
    for pos, rate in result2["per_position"].items():
        print(f"  位置 {pos}: {rate:.4f}")

    print()
    print("=" * 60)
    print("随机基线:")
    print("  Top-8随机命中: 0.8000")
    print("  Top-1随机命中: 0.1000")
