#!/usr/bin/env python
"""
跨期动态交互特征效果验证 - 正确解析预测结果格式
"""

import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, ".")

from src.core.data.collector import PL5DataCollector
from src.core.features.engineer import FeatureEngineer
from src.core.models.enhanced_predictor import EnhancedPL5Predictor

POSITIONS = ["qian", "bai", "shi", "ge", "wan"]


def calculate_hit_rate(predictions_dict, actual_data):
    """计算命中率 - 正确解析predict返回的字典格式"""
    hit_top8 = []
    hit_top1 = []

    for i in range(len(actual_data)):
        actual = actual_data.iloc[i][POSITIONS].values
        actual_set = set(actual)

        all_preds = []
        for pos in POSITIONS:
            if pos in predictions_dict:
                preds_for_pos = predictions_dict[pos].get("top_k", [])
                all_preds.extend(preds_for_pos)

        all_preds = list(dict.fromkeys(all_preds))
        top8_preds = all_preds[:8]

        hit_top8.append(sum(1 for p in top8_preds if p in actual_set))
        hit_top1.append(1 if (all_preds[0] if all_preds else -1) in actual_set else 0)

    return {
        "top8_mean": np.mean(hit_top8),
        "top8_rate": np.mean(hit_top8) / 5 * 100,
        "top1_rate": np.mean(hit_top1) * 100,
        "samples": len(hit_top8),
    }


def main():
    print("=" * 70)
    print("跨期动态交互特征效果验证")
    print("=" * 70)

    # 1. 加载数据（使用最近数据加速）
    print("\n[1/4] 加载数据...")
    collector = PL5DataCollector()
    df = collector.load_processed_data()
    if df is None:
        df = collector.load_local_data()

    df_recent = df.iloc[-2000:].copy()
    print(f"总数据量: {len(df)} 期")
    print(f"使用最近: {len(df_recent)} 期")

    # 2. 特征工程
    print("\n[2/4] 特征工程...")
    engineer = FeatureEngineer()

    start_time = time.time()
    df_features = engineer.extract_all_features(df_recent, select_top=None)
    elapsed = time.time() - start_time
    print(f"特征提取完成: {len(df_features.columns)} 列, 耗时: {elapsed:.2f}s")

    # 过滤特征
    exclude_cols = ["period", "date", "full_number", "qian", "bai", "shi", "ge", "wan"]
    all_features = [
        c
        for c in df_features.columns
        if c not in exclude_cols
        and df_features[c].dtype in ["int64", "float64", "int32", "float32"]
    ]

    new_features = [c for c in all_features if c.startswith("dyn_")]
    old_features = [c for c in all_features if not c.startswith("dyn_")]

    print(f"有效特征数: {len(all_features)}")
    print(f"  - 旧特征: {len(old_features)}")
    print(f"  - 新特征: {len(new_features)}")

    # 3. 划分数据
    train_size = int(len(df_features) * 0.8)
    train_data = df_features.iloc[:train_size]
    test_data = df_features.iloc[train_size:]

    print(f"\n训练集: {len(train_data)} 期")
    print(f"测试集: {len(test_data)} 期")

    # 4. 训练对比
    print("\n[3/4] 训练模型...")

    results = {}

    # 4.1 基线模型（无新特征）
    print("\n--- 基线模型（无新特征）---")
    predictor_base = EnhancedPL5Predictor()
    start_time = time.time()
    try:
        predictor_base.fit(train_data, old_features, parallel=True)
        elapsed = time.time() - start_time
        print(f"训练完成! 耗时: {elapsed:.2f}s")

        preds_list = []
        for i in range(len(test_data)):
            row = test_data.iloc[i : i + 1]
            pred = predictor_base.predict(row)
            preds_list.append(pred)

        results["base"] = calculate_hit_rate(preds_list[0], test_data)
        print(f"Top-8命中率: {results['base']['top8_rate']:.2f}%")
        print(f"Top-1命中率: {results['base']['top1_rate']:.2f}%")
    except Exception as e:
        print(f"训练错误: {e}")
        import traceback

        traceback.print_exc()
        results["base"] = {"top8_rate": 0, "top1_rate": 0, "samples": 0}

    # 4.2 新模型（含新特征）
    print("\n--- 新模型（含跨期动态交互特征）---")
    predictor_new = EnhancedPL5Predictor()
    start_time = time.time()
    try:
        predictor_new.fit(train_data, all_features, parallel=True)
        elapsed = time.time() - start_time
        print(f"训练完成! 耗时: {elapsed:.2f}s")

        preds_list = []
        for i in range(len(test_data)):
            row = test_data.iloc[i : i + 1]
            pred = predictor_new.predict(row)
            preds_list.append(pred)

        results["new"] = calculate_hit_rate(preds_list[0], test_data)
        print(f"Top-8命中率: {results['new']['top8_rate']:.2f}%")
        print(f"Top-1命中率: {results['new']['top1_rate']:.2f}%")
    except Exception as e:
        print(f"训练错误: {e}")
        import traceback

        traceback.print_exc()
        results["new"] = {"top8_rate": 0, "top1_rate": 0, "samples": 0}

    # 5. 结果对比
    print("\n[4/4] 结果对比")
    print("=" * 70)

    if results["base"]["samples"] > 0 and results["new"]["samples"] > 0:
        top8_diff = results["new"]["top8_rate"] - results["base"]["top8_rate"]
        top1_diff = results["new"]["top1_rate"] - results["base"]["top1_rate"]

        print(f"\n{'指标':<20} {'基线模型':<15} {'新模型':<15} {'变化':<10}")
        print("-" * 60)
        print(
            f"{'Top-8命中率':<20} {results['base']['top8_rate']:<15.2f}% {results['new']['top8_rate']:<15.2f}% {'+' if top8_diff > 0 else ''}{top8_diff:<+.2f}%"
        )
        print(
            f"{'Top-1命中率':<20} {results['base']['top1_rate']:<15.2f}% {results['new']['top1_rate']:<15.2f}% {'+' if top1_diff > 0 else ''}{top1_diff:<+.2f}%"
        )
        print(
            f"{'测试样本数':<20} {results['base']['samples']:<15} {results['new']['samples']:<15}"
        )

        print("\n" + "=" * 70)

        if top8_diff > 0:
            print(f"✅ 新特征有效! Top-8命中率提升 {top8_diff:.2f}%")
            print("   跨期动态交互特征成功捕捉号码间状态转移依赖")
        elif top8_diff == 0:
            print("⚠️ 新特征效果不明显，命中率持平")
            print("   建议：检查特征质量或尝试特征选择")
        else:
            print(f"❌ 新特征导致性能下降，Top-8命中率降低 {abs(top8_diff):.2f}%")
            print("   建议：减少特征数量或调整参数")
    else:
        print("⚠️ 训练未完成，无法对比")

    print("\n下一步建议:")
    print("  1. 在完整数据集上训练以验证稳定性")
    print("  2. 根据特征重要性筛选有效特征")
    print("  3. 集成到日循环中持续验证")


if __name__ == "__main__":
    main()
