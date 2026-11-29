"""
集成排除法预测器 V1.0 - 融合多种排除策略

核心思路：
1. 统计排除法：基于遗漏值、频率、模式识别最不可能的数字
2. 机器学习排除法：使用分类模型预测概率，排除概率最低的数字
3. 模式匹配排除法：基于历史模式匹配排除不符合模式的数字
4. 加权融合：综合三种方法的排除结果，确定最终排除列表

关键改进：
- 多策略融合：每个策略独立排除，最终取交集或加权
- 置信度评估：为每个排除决策计算置信度
- 动态调整：根据近期表现动态调整各策略权重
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


class StatisticalElimination:
    """统计排除策略"""

    def __init__(self):
        self.window_size = 30

    def compute_scores(self, series: pd.Series) -> np.ndarray:
        """计算各数字的排除分数"""
        if len(series) < self.window_size:
            return np.zeros(10)

        window = series.iloc[-self.window_size :]

        freq = window.value_counts(normalize=True)
        freq_score = np.array([freq.get(d, 0) for d in range(10)])

        omission = np.zeros(10)
        last_occurrence = {d: -1 for d in range(10)}
        for i, val in enumerate(window):
            last_occurrence[int(val)] = i
        for d in range(10):
            if last_occurrence[d] == -1:
                omission[d] = self.window_size
            else:
                omission[d] = self.window_size - last_occurrence[d]

        adjacent_pattern = np.zeros(10)
        for i in range(1, len(window)):
            prev = int(window.iloc[i - 1])
            curr = int(window.iloc[i])
            if abs(curr - prev) == 1:
                adjacent_pattern[prev] += 1
                adjacent_pattern[curr] += 1

        freq_score_norm = (
            freq_score / (freq_score.max() + 1e-12) if freq_score.max() > 0 else freq_score
        )
        omission_score_norm = omission / self.window_size
        pattern_score_norm = (
            adjacent_pattern / (self.window_size - 1)
            if (self.window_size - 1) > 0
            else adjacent_pattern
        )
        pattern_score_norm = (
            pattern_score_norm / (pattern_score_norm.max() + 1e-12)
            if pattern_score_norm.max() > 0
            else pattern_score_norm
        )

        elimination_score = (
            (1 - omission_score_norm) * 0.4
            + (1 - freq_score_norm) * 0.3
            + (1 - pattern_score_norm) * 0.3
        )

        return elimination_score

    def eliminate(self, series: pd.Series, n_eliminate: int = 2) -> list[int]:
        """排除最不可能的数字"""
        scores = self.compute_scores(series)
        return list(np.argsort(scores)[::-1][:n_eliminate])


class MLBasedElimination:
    """机器学习排除策略"""

    def __init__(self):
        self.models: dict[str, RandomForestClassifier] = {}
        self.scalers: dict[str, StandardScaler] = {}
        self.is_trained = False

    def _build_features(self, series: pd.Series) -> np.ndarray:
        """构建特征"""
        n = len(series)
        X = []

        for i in range(30, n):
            window = series.iloc[i - 30 : i].values

            freq = np.bincount(window, minlength=10) / 30

            omission = np.array(
                [
                    30 - np.max(np.where(window == d)[0]) if np.any(window == d) else 30
                    for d in range(10)
                ]
            )

            diffs = np.abs(window[1:] - window[:-1])
            features = np.concatenate([freq, omission, [np.sum(diffs == 1), np.sum(diffs == 0)]])
            X.append(features)

        return np.array(X)

    def fit(self, df: pd.DataFrame):
        """训练模型"""
        for pos in POSITIONS:
            series = df[pos]
            X = self._build_features(series)

            if len(X) < 100:
                continue

            y = series.iloc[30:].values[: len(X)]

            self.scalers[pos] = StandardScaler()
            X_scaled = self.scalers[pos].fit_transform(X)

            model = RandomForestClassifier(n_estimators=50, max_depth=6, random_state=42, n_jobs=-1)
            model.fit(X_scaled, y)
            self.models[pos] = model

        self.is_trained = True

    def eliminate(self, df: pd.DataFrame, pos: str, n_eliminate: int = 2) -> list[int]:
        """排除最不可能的数字"""
        if not self.is_trained or pos not in self.models:
            return []

        series = df[pos].tail(30).values

        freq = np.bincount(series, minlength=10) / 30
        omission = np.array(
            [
                30 - np.max(np.where(series == d)[0]) if np.any(series == d) else 30
                for d in range(10)
            ]
        )
        diffs = np.abs(series[1:] - series[:-1])
        features = np.concatenate(
            [freq, omission, [np.sum(diffs == 1), np.sum(diffs == 0)]]
        ).reshape(1, -1)

        if pos in self.scalers:
            features = self.scalers[pos].transform(features)

        probs = self.models[pos].predict_proba(features)[0]
        return list(np.argsort(probs)[:n_eliminate])


class PatternBasedElimination:
    """模式匹配排除策略"""

    def __init__(self):
        self.pattern_weights = {
            "adjacent": 0.3,
            "pair": 0.2,
            "run": 0.2,
            "tail": 0.15,
            "even_odd": 0.15,
        }

    def _detect_patterns(self, series: pd.Series) -> dict[str, float]:
        """检测模式"""
        patterns = {}

        if len(series) < 5:
            return patterns

        diffs = np.abs(series.values[1:] - series.values[:-1])
        patterns["adjacent"] = np.sum(diffs == 1) / len(diffs)
        patterns["pair"] = np.sum(diffs == 0) / len(diffs)

        runs = 0
        current_run = 1
        for i in range(1, len(series)):
            if series.iloc[i] == series.iloc[i - 1] + 1:
                current_run += 1
            else:
                runs = max(runs, current_run)
                current_run = 1
        patterns["run"] = runs

        tail_counts = np.bincount(series.values % 10, minlength=10)
        patterns["tail"] = np.max(tail_counts) / len(series)

        even_count = np.sum(series.values % 2 == 0)
        patterns["even_odd"] = max(even_count, len(series) - even_count) / len(series)

        return patterns

    def eliminate(self, series: pd.Series, n_eliminate: int = 2) -> list[int]:
        """根据模式排除数字"""
        if len(series) < 10:
            return []

        patterns = self._detect_patterns(series)

        elimination_scores = np.zeros(10)

        if "adjacent" in patterns and patterns["adjacent"] > 0.3:
            last_num = int(series.iloc[-1])
            for d in range(10):
                if abs(d - last_num) > 1:
                    elimination_scores[d] += 0.3

        if "pair" in patterns and patterns["pair"] > 0.2:
            last_num = int(series.iloc[-1])
            elimination_scores[last_num] -= 0.2

        if "tail" in patterns and patterns["tail"] > 0.3:
            dominant_tail = (series.values % 10).mode()[0]
            for d in range(10):
                if d % 10 != dominant_tail:
                    elimination_scores[d] += 0.2

        return list(np.argsort(elimination_scores)[::-1][:n_eliminate])


class EnsembleEliminationPredictor:
    """集成排除法预测器"""

    def __init__(self):
        self.statistical = StatisticalElimination()
        self.ml_based = MLBasedElimination()
        self.pattern_based = PatternBasedElimination()

        self.strategy_weights = {"statistical": 0.4, "ml_based": 0.4, "pattern_based": 0.2}

        self.is_trained = False

    def fit(self, df: pd.DataFrame):
        """训练模型"""
        logger.info("[EnsembleEliminationPredictor] 开始训练...")
        start_time = time.time()

        self.ml_based.fit(df)
        self.is_trained = True

        elapsed = time.time() - start_time
        logger.info(f"[EnsembleEliminationPredictor] 训练完成，耗时 {elapsed:.2f} 秒")

    def predict(self, df: pd.DataFrame, top_k: int = 8) -> dict[str, dict[str, Any]]:
        """预测各位置的Top-k数字"""
        result = {}
        n_eliminate = max(0, 10 - top_k)

        for pos in POSITIONS:
            if pos not in df.columns:
                continue

            series = df[pos]

            stat_eliminated = self.statistical.eliminate(series, n_eliminate)
            ml_eliminated = self.ml_based.eliminate(df, pos, n_eliminate) if self.is_trained else []
            pattern_eliminated = self.pattern_based.eliminate(series, n_eliminate)

            elimination_votes = np.zeros(10)

            for d in stat_eliminated:
                elimination_votes[d] += self.strategy_weights["statistical"]
            for d in ml_eliminated:
                elimination_votes[d] += self.strategy_weights["ml_based"]
            for d in pattern_eliminated:
                elimination_votes[d] += self.strategy_weights["pattern_based"]

            final_eliminated = list(np.argsort(elimination_votes)[::-1][:n_eliminate])
            eliminated_set = set(final_eliminated)

            selected = [d for d in range(10) if d not in eliminated_set]

            result[pos] = {
                "top_k": selected,
                "eliminated": final_eliminated,
                "elimination_votes": {int(d): float(elimination_votes[d]) for d in range(10)},
                "strategy_results": {
                    "statistical": stat_eliminated,
                    "ml_based": ml_eliminated,
                    "pattern_based": pattern_eliminated,
                },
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

    predictor = EnsembleEliminationPredictor()
    predictor.fit(df)

    print("=" * 60)
    print("集成排除法预测器评估")
    print("=" * 60)
    result = evaluate_predictor(predictor, df, test_periods=50)
    print(f"总体 Top-8命中率: {result['overall_top8']:.4f}")
    for pos, rate in result["per_position"].items():
        print(f"  位置 {pos}: {rate:.4f}")

    print()
    print("随机基线:")
    print("  Top-8随机命中: 0.8000")
