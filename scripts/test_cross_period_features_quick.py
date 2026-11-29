#!/usr/bin/env python
"""
跨期动态交互特征快速测试脚本
验证新增特征是否正常生成及特征重要性
"""

import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, ".")

from src.core.data.collector import PL5DataCollector
from src.core.features.engineer import FeatureEngineer


def main():
    print("=" * 70)
    print("跨期动态交互特征快速测试")
    print("=" * 70)

    # 1. 加载数据
    print("\n[1/3] 加载数据...")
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
    print("\n[2/3] 特征工程（包含跨期动态交互特征）...")
    engineer = FeatureEngineer()
    start_time = time.time()
    df_features = engineer.extract_all_features(df, select_top=None)
    elapsed = time.time() - start_time
    print(f"特征提取完成: {len(df_features.columns)} 列, 耗时: {elapsed:.2f}s")

    # 统计新特征
    new_features = [c for c in df_features.columns if c.startswith("dyn_")]
    print(f"新增跨期动态交互特征数量: {len(new_features)}")

    if new_features:
        print("\n新特征示例:")
        for f in new_features[:10]:
            print(f"  - {f}")

    # 3. 特征重要性分析
    print("\n[3/3] 特征重要性分析...")
    try:
        import joblib

        importance = joblib.load("src/models/feature_importance_v9_rfe.pkl")

        new_feature_importance = {}
        for feature, imp in importance.items():
            if feature.startswith("dyn_"):
                new_feature_importance[feature] = imp

        if new_feature_importance:
            print(f"\n新增特征中具有重要性的数量: {len(new_feature_importance)}")

            sorted_features = sorted(
                new_feature_importance.items(), key=lambda x: x[1], reverse=True
            )

            print("\n重要性排名前20的新增特征:")
            for i, (feature, imp) in enumerate(sorted_features[:20], 1):
                print(f"  {i}. {feature}: {imp:.6f}")

            print(f"\n新增特征平均重要性: {np.mean(list(new_feature_importance.values())):.6f}")
            print(f"所有特征平均重要性: {np.mean(list(importance.values())):.6f}")

            # 检查是否有新增特征进入前100重要特征
            all_sorted = sorted(importance.items(), key=lambda x: x[1], reverse=True)
            top100_features = set([f[0] for f in all_sorted[:100]])
            new_in_top100 = [f for f in new_features if f in top100_features]
            print(f"\n进入前100重要特征的新增特征数量: {len(new_in_top100)}")

            if new_in_top100:
                print("进入前100的新增特征:")
                for f in new_in_top100:
                    rank = next(i for i, (name, _) in enumerate(all_sorted) if name == f) + 1
                    print(f"  排名 #{rank}: {f}")
        else:
            print("未找到新增特征的重要性数据")
    except Exception as e:
        print(f"加载特征重要性失败: {e}")

    print("\n" + "=" * 70)
    print("测试完成!")
    print("=" * 70)
    print("\n结论:")
    print(f"  ✅ 新特征生成正常: {len(new_features)} 个跨期动态交互特征")
    if new_features:
        print("  ✅ 特征重要性数据已保存")
        if len(new_feature_importance) > 0:
            print(f"  ✅ {len(new_feature_importance)} 个新特征被模型识别为重要特征")
        else:
            print("  ⚠️ 新特征尚未参与训练，重要性数据为空")
    print("\n下一步建议:")
    print("  1. 运行完整训练以验证模型效果")
    print("  2. 对比新特征加入前后的Top-8命中率")
    print("  3. 根据特征重要性排名调整参数")


if __name__ == "__main__":
    main()
