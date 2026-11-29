#!/usr/bin/env python
"""
跨期动态交互特征效果验证脚本
对比新特征加入前后的模型效果
"""

import sys
import time
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, ".")

from src.core.data.collector import PL5DataCollector
from src.core.features.engineer import FeatureEngineer
from src.core.models.enhanced_predictor import EnhancedPL5Predictor


def run_backtest(predictor, test_data, feature_cols, periods=30):
    """运行回测并计算命中率"""
    results = []
    for i in range(len(test_data) - periods):
        train_slice = test_data.iloc[:i]
        test_slice = test_data.iloc[i : i + periods]

        if len(train_slice) < 100:
            continue

        try:
            predictor.fit(train_slice, feature_cols, incremental=(i > 0))

            actual = test_slice[["qian", "bai", "shi", "ge", "wan"]].values
            preds = predictor.predict(test_slice)

            for j, (act, pred) in enumerate(zip(actual, preds)):
                hit_top8 = sum(1 for p in pred[:8] if p in act)
                hit_top1 = 1 if pred[0] in act else 0
                results.append({"hit_top8": hit_top8, "hit_top1": hit_top1})
        except Exception as e:
            print(f"回测错误: {e}")
            continue

    if results:
        df_results = pd.DataFrame(results)
        return {
            "top8_rate": df_results["hit_top8"].mean(),
            "top1_rate": df_results["hit_top1"].mean(),
            "samples": len(results),
        }
    return {"top8_rate": 0, "top1_rate": 0, "samples": 0}


def main():
    print("=" * 70)
    print("跨期动态交互特征效果验证")
    print("=" * 70)

    # 1. 加载数据
    print("\n[1/4] 加载数据...")
    collector = PL5DataCollector()
    df = collector.load_processed_data()
    if df is None:
        df = collector.load_local_data()

    print(f"数据量: {len(df)} 期")
    print(f"最新期号: {df['period'].max()}")

    # 2. 特征工程
    print("\n[2/4] 特征工程...")
    engineer = FeatureEngineer()
    df_features = engineer.extract_all_features(df, select_top=None)

    exclude_cols = ["period", "date", "full_number", "qian", "bai", "shi", "ge", "wan"]
    new_features = [
        c for c in df_features.columns if c.startswith("dyn_") and c not in exclude_cols
    ]
    old_features = [
        c for c in df_features.columns if not c.startswith("dyn_") and c not in exclude_cols
    ]

    new_features = [
        c for c in new_features if df_features[c].dtype in ["int64", "float64", "int32", "float32"]
    ]
    old_features = [
        c for c in old_features if df_features[c].dtype in ["int64", "float64", "int32", "float32"]
    ]

    print(f"总特征数: {len(df_features.columns)}")
    print(f"旧特征数: {len(old_features)}")
    print(f"新特征数: {len(new_features)}")

    # 3. 划分数据
    train_size = int(len(df_features) * 0.9)
    train_data = df_features.iloc[:train_size]
    test_data = df_features.iloc[train_size:]

    print(f"\n训练集: {len(train_data)} 期")
    print(f"测试集: {len(test_data)} 期")

    # 4. 对比测试
    print("\n[3/4] 训练模型并对比效果...")

    # 4.1 无新特征（基线）
    print("\n--- 基线模型（无新特征）---")
    predictor_base = EnhancedPL5Predictor()
    start_time = time.time()
    try:
        predictor_base.fit(train_data, old_features, parallel=True)
        elapsed_base = time.time() - start_time
        print(f"训练完成! 耗时: {elapsed_base:.2f}s")
        predictor_base.save_models()
        print("模型已保存")

        # 回测
        base_result = run_backtest(predictor_base, test_data, old_features, periods=30)
        print(f"Top-8命中率: {base_result['top8_rate']:.4f}")
        print(f"Top-1命中率: {base_result['top1_rate']:.4f}")
        print(f"测试样本: {base_result['samples']}")
    except Exception as e:
        print(f"基线训练错误: {e}")
        import traceback

        traceback.print_exc()
        base_result = {"top8_rate": 0, "top1_rate": 0, "samples": 0}
        elapsed_base = 0

    # 4.2 有新特征
    print("\n--- 新模型（含跨期动态交互特征）---")
    predictor_new = EnhancedPL5Predictor()
    start_time = time.time()
    try:
        all_features = old_features + new_features
        predictor_new.fit(train_data, all_features, parallel=True)
        elapsed_new = time.time() - start_time
        print(f"训练完成! 耗时: {elapsed_new:.2f}s")
        predictor_new.save_models()
        print("模型已保存")

        # 回测
        new_result = run_backtest(predictor_new, test_data, all_features, periods=30)
        print(f"Top-8命中率: {new_result['top8_rate']:.4f}")
        print(f"Top-1命中率: {new_result['top1_rate']:.4f}")
        print(f"测试样本: {new_result['samples']}")
    except Exception as e:
        print(f"新模型训练错误: {e}")
        import traceback

        traceback.print_exc()
        new_result = {"top8_rate": 0, "top1_rate": 0, "samples": 0}
        elapsed_new = 0

    # 5. 结果对比
    print("\n[4/4] 结果对比分析")
    print("=" * 70)

    print(f"\n{'指标':<20} {'基线模型':<15} {'新模型':<15} {'变化':<10}")
    print("-" * 60)

    top8_diff = new_result["top8_rate"] - base_result["top8_rate"]
    top1_diff = new_result["top1_rate"] - base_result["top1_rate"]
    time_diff = elapsed_new - elapsed_base

    print(
        f"{'Top-8命中率':<20} {base_result['top8_rate']:<15.4f} {new_result['top8_rate']:<15.4f} {'+' if top8_diff > 0 else ''}{top8_diff:<+.4f}"
    )
    print(
        f"{'Top-1命中率':<20} {base_result['top1_rate']:<15.4f} {new_result['top1_rate']:<15.4f} {'+' if top1_diff > 0 else ''}{top1_diff:<+.4f}"
    )
    print(
        f"{'训练耗时(s)':<20} {elapsed_base:<15.2f} {elapsed_new:<15.2f} {'+' if time_diff > 0 else ''}{time_diff:<+.2f}"
    )
    print(f"{'测试样本数':<20} {base_result['samples']:<15} {new_result['samples']:<15} {'-'*10}")

    print("\n" + "=" * 70)

    if top8_diff > 0:
        improvement = (
            (top8_diff / base_result["top8_rate"]) * 100 if base_result["top8_rate"] > 0 else 0
        )
        print(f"✅ 新特征有效! Top-8命中率提升: {improvement:.2f}%")
        print("   说明：跨期动态交互特征有助于捕捉号码间的状态转移依赖")
    elif top8_diff == 0:
        print("⚠️ 新特征无明显效果，命中率持平")
        print("   可能原因：特征冗余、需要更多训练数据、或需要调整参数")
    else:
        improvement = (
            (abs(top8_diff) / base_result["top8_rate"]) * 100 if base_result["top8_rate"] > 0 else 0
        )
        print(f"❌ 新特征效果下降，命中率降低: {improvement:.2f}%")
        print("   建议：检查特征质量或减少特征数量")

    print("\n下一步建议:")
    print("  1. 查看特征重要性，筛选有效特征")
    print("  2. 调整LightGBM参数优化训练")
    print("  3. 增加回测周期验证稳定性")


if __name__ == "__main__":
    main()
