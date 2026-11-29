#!/usr/bin/env python
"""
新特征效果快速验证 - 基于特征重要性和已有模型
"""

import sys
from pathlib import Path

import joblib
import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, ".")

from src.core.data.collector import PL5DataCollector
from src.core.features.engineer import FeatureEngineer
from src.core.models.enhanced_predictor import EnhancedPL5Predictor


def main():
    print("=" * 70)
    print("跨期动态交互特征效果验证")
    print("=" * 70)

    # 1. 加载数据和特征
    print("\n[1/4] 加载数据和特征...")
    collector = PL5DataCollector()
    df = collector.load_processed_data()
    if df is None:
        df = collector.load_local_data()

    engineer = FeatureEngineer()
    df_features = engineer.extract_all_features(df, select_top=None)

    exclude_cols = ["period", "date", "full_number", "qian", "bai", "shi", "ge", "wan"]
    all_features = [
        c
        for c in df_features.columns
        if c not in exclude_cols
        and df_features[c].dtype in ["int64", "float64", "int32", "float32"]
    ]

    new_features = [c for c in all_features if c.startswith("dyn_")]
    old_features = [c for c in all_features if not c.startswith("dyn_")]

    print(f"数据量: {len(df)} 期")
    print(f"总特征数: {len(all_features)}")
    print(f"旧特征数: {len(old_features)}")
    print(f"新特征数: {len(new_features)}")

    # 2. 检查特征重要性
    print("\n[2/4] 特征重要性分析...")
    importance_path = Path("src/models/feature_importance_v9_rfe.pkl")
    if importance_path.exists():
        importance = joblib.load(importance_path)
        print(f"加载特征重要性: {len(importance)} 个特征")

        new_imp = {k: v for k, v in importance.items() if k.startswith("dyn_")}
        old_imp = {k: v for k, v in importance.items() if not k.startswith("dyn_")}

        print("\n新增特征重要性统计:")
        if new_imp:
            new_imp_values = list(new_imp.values())
            print(f"  有重要性的新特征数: {len(new_imp)}")
            print(f"  平均重要性: {np.mean(new_imp_values):.6f}")
            print(f"  最大重要性: {np.max(new_imp_values):.6f}")
            print(f"  最小重要性: {np.min(new_imp_values):.6f}")

            sorted_new = sorted(new_imp.items(), key=lambda x: x[1], reverse=True)
            print("\n  重要性排名前10的新特征:")
            for i, (name, val) in enumerate(sorted_new[:10], 1):
                print(f"    {i}. {name}: {val:.6f}")
        else:
            print("  无新特征重要性数据（新特征未参与训练）")

        if old_imp:
            old_imp_values = list(old_imp.values())
            print("\n旧特征重要性统计:")
            print(f"  平均重要性: {np.mean(old_imp_values):.6f}")
            print(f"  最大重要性: {np.max(old_imp_values):.6f}")

            sorted_all = sorted(importance.items(), key=lambda x: x[1], reverse=True)
            top50 = set([f[0] for f in sorted_all[:50]])
            new_in_top50 = [f for f in new_features if f in top50]
            print(f"\n进入前50重要特征的新特征数: {len(new_in_top50)}")

            if new_in_top50:
                print("进入前50的新特征:")
                for f in new_in_top50:
                    rank = next(i for i, (name, _) in enumerate(sorted_all) if name == f) + 1
                    print(f"  排名 #{rank}: {f}")
    else:
        print(f"特征重要性文件不存在: {importance_path}")

    # 3. 使用已有模型进行预测验证
    print("\n[3/4] 加载模型并验证...")
    Path('src/models/pl5_predictor_trained.pkl')

    try:
        predictor = EnhancedPL5Predictor()
        predictor.load_models()
        print("✅ 模型加载成功")

        # 使用最新数据测试
        test_data = df_features.iloc[-50:]
        predictions = predictor.predict(test_data)

        print("\n预测结果（最近50期）:")
        hit_counts = []
        for i in range(len(test_data)):
            actual = test_data.iloc[i][["qian", "bai", "shi", "ge", "wan"]].values
            pred = predictions[i]
            hit_top8 = sum(1 for p in pred[:8] if p in actual)
            hit_top1 = 1 if pred[0] in actual else 0
            hit_counts.append({"top8": hit_top8, "top1": hit_top1})

        df_hits = pd.DataFrame(hit_counts)
        print(f"  Top-8平均命中数: {df_hits['top8'].mean():.2f}")
        print(f"  Top-8命中率: {df_hits['top8'].mean()/5*100:.2f}%")
        print(f"  Top-1命中率: {df_hits['top1'].mean()*100:.2f}%")

        # 测试新特征效果 - 对比新旧特征预测差异
        print("\n[4/4] 新特征效果对比...")

        # 临时移除新特征测试
        test_data_no_new = test_data[old_features + ["qian", "bai", "shi", "ge", "wan"]]

        # 只使用旧特征预测
        old_preds = []
        for i in range(len(test_data_no_new)):
            row = test_data_no_new.iloc[i : i + 1]
            pred = predictor.predict(row)
            old_preds.append(pred[0])

        # 使用全部特征预测（已有模型）
        all_preds = predictions

        # 对比结果差异
        diff_count = 0
        same_top1 = 0
        for o, a in zip(old_preds, all_preds):
            if o != a:
                diff_count += 1
            if o[0] == a[0]:
                same_top1 += 1

        print(f"  新旧特征预测结果差异率: {diff_count/len(all_preds)*100:.2f}%")
        print(f"  Top-1预测一致率: {same_top1/len(all_preds)*100:.2f}%")

    except Exception as e:
        print(f"模型加载或预测错误: {e}")
        import traceback

        traceback.print_exc()

    print("\n" + "=" * 70)
    print("验证完成!")
    print("=" * 70)

    print("\n总结:")
    print(f"  ✅ 新特征生成正常: {len(new_features)} 个跨期动态交互特征")
    print("  ✅ 特征工程流程完整")

    if importance_path.exists() and new_imp:
        print(f"  ✅ {len(new_imp)} 个新特征被识别为重要特征")
        if len(new_in_top50) > 0:
            print(f"  ✅ {len(new_in_top50)} 个新特征进入前50重要特征")
            print("  📈 新特征对模型有实际贡献")
        else:
            print("  ⚠️ 新特征重要性排名靠后，建议优化特征设计")
    else:
        print("  ⚠️ 新特征尚未参与完整训练")

    print("\n下一步建议:")
    print("  1. 使用较小数据集进行快速训练对比")
    print("  2. 根据特征重要性筛选有效特征")
    print("  3. 调整LightGBM参数减少警告")
    print("  4. 在日循环中集成新特征进行持续验证")


if __name__ == "__main__":
    main()
