#!/usr/bin/env python
"""
跨期动态交互特征对比测试脚本
测试新增特征后模型的实际效果
"""

import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, ".")

from src.core.data.collector import PL5DataCollector
from src.core.features.engineer import FeatureEngineer
from src.core.models.enhanced_predictor import POSITIONS, EnhancedPL5Predictor


def run_backtest(predictor, engineer, df, test_periods=30):
    """运行回测"""
    results = {pos: {"correct": 0, "total": 0, "top1_correct": 0} for pos in POSITIONS}

    start_idx = len(df) - test_periods

    for i in range(start_idx, len(df) - 1):
        train_df = df.iloc[:i]
        actual = df.iloc[i]

        try:
            df_features = engineer.extract_all_features(train_df, select_top=None)
            feature_cols = [
                c
                for c in df_features.columns
                if c
                not in [
                    "period",
                    "date",
                    "full_number",
                    "parse_line",
                    "wan",
                    "qian",
                    "bai",
                    "shi",
                    "ge",
                ]
            ]

            if (
                predictor.trained_feature_dim > 0
                and len(feature_cols) > predictor.trained_feature_dim
            ):
                feature_cols = feature_cols[: predictor.trained_feature_dim]

            features = df_features.iloc[-1][feature_cols].values
            recent_data = {pos: train_df[pos].values for pos in POSITIONS}
            pred = predictor.predict(features, recent_data, top_k=8)

            for pos in POSITIONS:
                actual_num = int(actual[pos])
                if pos in pred:
                    top8 = pred[pos].get("top_k", [])
                    top1 = top8[0] if top8 else -1

                    if actual_num in top8:
                        results[pos]["correct"] += 1
                    if top1 == actual_num:
                        results[pos]["top1_correct"] += 1
                    results[pos]["total"] += 1

        except Exception as e:
            print(f"回测第{i}期失败: {e}")
            continue

    return results


def print_results(results, title):
    """打印回测结果"""
    print(f"\n{'='*70}")
    print(f"{title}")
    print(f"{'='*70}")

    overall_top8 = 0
    overall_top1 = 0
    overall_total = 0

    for pos in POSITIONS:
        total = results[pos]["total"]
        if total > 0:
            top8_rate = results[pos]["correct"] / total
            top1_rate = results[pos]["top1_correct"] / total
            overall_top8 += results[pos]["correct"]
            overall_top1 += results[pos]["top1_correct"]
            overall_total += total

            print(f"\n位置 {pos}:")
            print(f"  Top-8命中率: {top8_rate:.4f} ({results[pos]['correct']}/{total})")
            print(f"  Top-1命中率: {top1_rate:.4f} ({results[pos]['top1_correct']}/{total})")

    if overall_total > 0:
        print("\n" + "=" * 70)
        print(f"总体 Top-8命中率: {overall_top8/overall_total:.4f}")
        print(f"总体 Top-1命中率: {overall_top1/overall_total:.4f}")
        print("=" * 70)

    return overall_top8 / overall_total if overall_total > 0 else 0


def main():
    print("=" * 70)
    print("跨期动态交互特征对比测试")
    print("验证新增特征后模型的实际效果")
    print("=" * 70)

    # 1. 加载数据
    print("\n[1/4] 加载数据...")
    collector = PL5DataCollector()
    df = collector.load_processed_data()
    if df is None:
        df = collector.load_local_data()

    if df is None or len(df) < 200:
        print(f"数据不足，当前数据量: {len(df) if df is not None else 0}")
        return

    print(f"数据量: {len(df)} 期")
    print(f"最新期号: {df['period'].max()}")

    # 2. 特征工程（包含新特征）
    print("\n[2/4] 特征工程（包含跨期动态交互特征）...")
    engineer = FeatureEngineer()
    start_time = time.time()
    df_features = engineer.extract_all_features(df, select_top=None)
    elapsed = time.time() - start_time
    print(f"特征提取完成: {len(df_features.columns)} 列, 耗时: {elapsed:.2f}s")

    feature_cols = [
        c
        for c in df_features.columns
        if c
        not in ["period", "date", "full_number", "parse_line", "wan", "qian", "bai", "shi", "ge"]
    ]
    print(f"有效特征列数: {len(feature_cols)}")

    # 3. 训练新模型
    print("\n[3/4] 训练模型...")
    predictor = EnhancedPL5Predictor()

    train_data = df_features.iloc[:-30]
    test_data = df_features.iloc[-30:]

    print(f"训练数据: {len(train_data)} 期")
    print(f"测试数据: {len(test_data)} 期")

    try:
        start_time = time.time()
        predictor.fit(train_data, feature_cols)
        elapsed = time.time() - start_time
        print(f"训练完成! 耗时: {elapsed:.2f}s")

        # 保存模型
        predictor.save_models()
        print("模型已保存")

    except Exception as e:
        print(f"训练错误: {e}")
        import traceback

        traceback.print_exc()
        return

    # 4. 回测验证
    print("\n[4/4] 回测验证...")
    results = run_backtest(predictor, engineer, df, test_periods=30)
    top8_rate = print_results(results, "新增特征后模型回测结果")

    # 5. 对比分析
    print("\n" + "=" * 70)
    print("对比分析")
    print("=" * 70)
    print("\n随机基线:")
    print("  Top-8随机命中: 0.8000")
    print("  Top-1随机命中: 0.1000")

    print("\n当前模型:")
    print(f"  Top-8命中率: {top8_rate:.4f}")

    if top8_rate < 0.80:
        print("\n⚠️  Top-8命中率低于随机基线，模型效果不佳")
    elif top8_rate < 0.85:
        print("\n⚠️  Top-8命中率接近随机基线，需要优化")
    else:
        print("\n✅  Top-8命中率优于随机基线")

    # 6. 特征重要性分析
    print("\n" + "=" * 70)
    print("新增特征重要性分析")
    print("=" * 70)

    # 加载特征重要性
    try:
        import joblib

        importance = joblib.load("src/models/feature_importance_v9_rfe.pkl")

        # 筛选新增特征的重要性
        new_feature_importance = {}
        for feature, imp in importance.items():
            if feature.startswith("dyn_"):
                new_feature_importance[feature] = imp

        if new_feature_importance:
            print(f"\n新增特征数量: {len(new_feature_importance)}")

            # 按重要性排序
            sorted_features = sorted(
                new_feature_importance.items(), key=lambda x: x[1], reverse=True
            )

            print("\n重要性排名前10的新增特征:")
            for i, (feature, imp) in enumerate(sorted_features[:10], 1):
                print(f"  {i}. {feature}: {imp:.6f}")

            print(f"\n新增特征平均重要性: {np.mean(list(new_feature_importance.values())):.6f}")
            print(f"所有特征平均重要性: {np.mean(list(importance.values())):.6f}")
        else:
            print("未找到新增特征的重要性数据")
    except Exception as e:
        print(f"加载特征重要性失败: {e}")


if __name__ == "__main__":
    main()
