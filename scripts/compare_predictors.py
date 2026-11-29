"""
综合评估脚本 - 对比所有预测器的性能
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


from src.core.data.collector import PL5DataCollector
from src.core.models.baseline_predictor import (
    FrequencyBasedPredictor,
    StatisticalEliminationPredictor,
)
from src.core.models.baseline_predictor import evaluate_predictor as eval_base
from src.core.models.ensemble_elimination_predictor import EnsembleEliminationPredictor
from src.core.models.ensemble_elimination_predictor import (
    evaluate_predictor as eval_ensemble,
)
from src.core.models.fast_elimination_predictor import FastEliminationPredictor
from src.core.models.fast_elimination_predictor import evaluate_predictor as eval_fast

POSITIONS = ["wan", "qian", "bai", "shi", "ge"]


def main():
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

    test_periods = 50

    results = {}

    print("=" * 70)
    print("1. 纯频率预测器 (Baseline)")
    print("=" * 70)
    freq_predictor = FrequencyBasedPredictor()
    r1 = eval_base(freq_predictor, df, test_periods)
    results["频率法"] = r1
    print(f"总体 Top-8命中率: {r1['overall_top8']:.4f}")
    for pos, rate in r1["per_position"].items():
        print(f"  位置 {pos}: {rate:.4f}")

    print()
    print("=" * 70)
    print("2. 统计排除法预测器")
    print("=" * 70)
    stat_predictor = StatisticalEliminationPredictor()
    r2 = eval_base(stat_predictor, df, test_periods)
    results["排除法"] = r2
    print(f"总体 Top-8命中率: {r2['overall_top8']:.4f}")
    for pos, rate in r2["per_position"].items():
        print(f"  位置 {pos}: {rate:.4f}")

    print()
    print("=" * 70)
    print("3. 高效排除法预测器 (ML)")
    print("=" * 70)
    fast_predictor = FastEliminationPredictor()
    fast_predictor.fit(df)
    r3 = eval_fast(fast_predictor, df, test_periods)
    results["ML排除法"] = r3
    print(f"总体 Top-8命中率: {r3['overall_top8']:.4f}")
    for pos, rate in r3["per_position"].items():
        print(f"  位置 {pos}: {rate:.4f}")

    print()
    print("=" * 70)
    print("4. 集成排除法预测器")
    print("=" * 70)
    ensemble_predictor = EnsembleEliminationPredictor()
    ensemble_predictor.fit(df)
    r4 = eval_ensemble(ensemble_predictor, df, test_periods)
    results["集成法"] = r4
    print(f"总体 Top-8命中率: {r4['overall_top8']:.4f}")
    for pos, rate in r4["per_position"].items():
        print(f"  位置 {pos}: {rate:.4f}")

    print()
    print("=" * 70)
    print("综合对比")
    print("=" * 70)
    print(
        f"{'方法':<10} {'总体Top-8':<12} {'万位':<8} {'千位':<8} {'百位':<8} {'十位':<8} {'个位':<8}"
    )
    print("-" * 70)

    for method_name, result in results.items():
        overall = f"{result['overall_top8']:.4f}"
        wan = f"{result['per_position']['wan']:.4f}"
        qian = f"{result['per_position']['qian']:.4f}"
        bai = f"{result['per_position']['bai']:.4f}"
        shi = f"{result['per_position']['shi']:.4f}"
        ge = f"{result['per_position']['ge']:.4f}"
        print(f"{method_name:<10} {overall:<12} {wan:<8} {qian:<8} {bai:<8} {shi:<8} {ge:<8}")

    print("-" * 70)
    print(
        f"{'随机基线':<10} {'0.8000':<12} {'0.8000':<8} {'0.8000':<8} {'0.8000':<8} {'0.8000':<8} {'0.8000':<8}"
    )

    print()
    print("=" * 70)
    print("各位置最佳方法")
    print("=" * 70)
    for pos in POSITIONS:
        best_method = None
        best_rate = 0
        for method_name, result in results.items():
            rate = result["per_position"][pos]
            if rate > best_rate:
                best_rate = rate
                best_method = method_name
        print(f"  {pos}位: {best_method} ({best_rate:.4f})")


if __name__ == "__main__":
    main()
