"""
诊断脚本：快速分析当前系统各位置Top-8命中率
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


from src.core.data.collector import PL5DataCollector
from src.core.features.engineer import FeatureEngineer
from src.core.models.enhanced_predictor import POSITIONS, EnhancedPL5Predictor


def run_diagnosis():
    print("=" * 80)
    print("排列五系统诊断分析")
    print("=" * 80)

    collector = PL5DataCollector()
    df = collector.load_processed_data()
    if df is None:
        df = collector.load_local_data()

    if df is None or len(df) < 100:
        print(f"数据不足，当前数据量: {len(df) if df is not None else 0}")
        return

    print(f"数据量: {len(df)} 期")
    print(f"最新期号: {df['period'].max()}")
    print()

    predictor = EnhancedPL5Predictor()
    if not predictor.load_models():
        print("模型加载失败，需要训练")
        return

    print("模型已加载，开始快速回测...")
    print()

    test_periods = 20
    start_idx = len(df) - test_periods

    if start_idx < 0:
        print("数据不足")
        return

    engineer = FeatureEngineer()

    results = {pos: {"correct": 0, "total": 0, "top1_correct": 0} for pos in POSITIONS}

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

    print("=" * 80)
    print("各位置Top-8命中率分析")
    print("=" * 80)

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
        print("\n" + "=" * 80)
        print(f"总体 Top-8命中率: {overall_top8/overall_total:.4f}")
        print(f"总体 Top-1命中率: {overall_top1/overall_total:.4f}")
        print("=" * 80)

    print()
    print("随机基线:")
    print("  Top-8随机命中: 0.8000")
    print("  Top-1随机命中: 0.1000")

    print()
    print("诊断结论:")
    overall_top8_rate = overall_top8 / overall_total if overall_total > 0 else 0
    if overall_top8_rate < 0.80:
        print(f"  ⚠️  Top-8命中率 {overall_top8_rate:.4f} < 随机基线 0.80，系统需要重构")
    elif overall_top8_rate < 0.85:
        print(f"  ⚠️  Top-8命中率 {overall_top8_rate:.4f} 接近随机基线，效果不佳")
    else:
        print(f"  ✅  Top-8命中率 {overall_top8_rate:.4f} 优于随机基线")


if __name__ == "__main__":
    run_diagnosis()
