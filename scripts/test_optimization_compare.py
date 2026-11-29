"""测试优化效果对比脚本"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import time

import numpy as np

from src.core.data.collector import PL5DataCollector as DataCollector
from src.core.features.engineer import FeatureEngineer
from src.core.models.enhanced_predictor import EnhancedPL5Predictor

POSITIONS = ["wan", "qian", "bai", "shi", "ge"]


def calculate_hit_rate(predictions, actual, top_k_list=[3, 5, 8]):
    """计算不同Top-k的命中率"""
    results = {}
    for top_k in top_k_list:
        hits = 0
        total = 0
        for pos in POSITIONS:
            if pos in predictions and pos in actual:
                pred_top = predictions[pos].get("top_k", [])[:top_k]
                actual_val = actual[pos]
                if actual_val in pred_top:
                    hits += 1
                total += 1
        results[f"top{top_k}"] = hits / max(total, 1)
    return results


def run_backtest(predictor, df_features, feature_cols, test_size=30):
    """运行回测"""
    train_data = df_features.iloc[:-test_size]
    test_data = df_features.iloc[-test_size:]

    print("\n训练模型...")
    start_time = time.time()
    predictor.fit(train_data, feature_cols)
    elapsed = time.time() - start_time
    print(f"训练完成! 耗时: {elapsed:.2f}s")

    total_results = {k: [] for k in ["top3", "top5", "top8"]}

    for i in range(test_size):
        test_row = test_data.iloc[i]
        features = test_row[feature_cols].fillna(0).values

        recent_data = {
            pos: df_features[pos].iloc[: len(train_data) + i].values for pos in POSITIONS
        }

        pred = predictor.predict(features, recent_data, top_k=8)

        actual = {pos: int(test_row[pos]) for pos in POSITIONS}

        hit_rates = calculate_hit_rate(pred, actual)
        for k, v in hit_rates.items():
            total_results[k].append(v)

    avg_results = {k: np.mean(v) for k, v in total_results.items()}
    std_results = {k: np.std(v) for k, v in total_results.items()}

    print(f"\n回测结果 ({test_size}期):")
    for k in ["top3", "top5", "top8"]:
        print(f"  {k}: {avg_results[k]:.4f} ± {std_results[k]:.4f}")

    return avg_results


def main():
    print("=" * 60)
    print("优化效果对比测试")
    print("=" * 60)

    print("\n[1/3] 加载数据...")
    collector = DataCollector()
    df = collector.load_processed_data()
    print(f"数据加载完成: {len(df)} 条记录")

    print("\n[2/3] 特征提取...")
    engineer = FeatureEngineer()

    df_features = engineer.extract_all_features(
        df, select_top=150, feature_selection_method="lightgbm"
    )

    feature_cols = [
        col
        for col in df_features.columns
        if col not in ["period", "date", "full_number", "wan", "qian", "bai", "shi", "ge"]
    ]
    print(f"特征提取完成: {len(feature_cols)} 个特征")

    print("\n[3/3] 运行回测...")
    predictor = EnhancedPL5Predictor()
    results = run_backtest(predictor, df_features, feature_cols)

    print("\n" + "=" * 60)
    print("优化后结果汇总:")
    print("=" * 60)
    for k, v in results.items():
        print(f"  {k} 命中率: {v:.4f}")


if __name__ == "__main__":
    main()
