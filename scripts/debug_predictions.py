#!/usr/bin/env python
"""
调试预测结果格式
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, ".")

from src.core.data.collector import PL5DataCollector
from src.core.features.engineer import FeatureEngineer
from src.core.models.enhanced_predictor import EnhancedPL5Predictor


def main():
    print("调试预测结果格式")
    print("=" * 50)

    # 加载数据
    collector = PL5DataCollector()
    df = collector.load_processed_data()
    if df is None:
        df = collector.load_local_data()

    df_recent = df.iloc[-500:]

    # 特征工程
    engineer = FeatureEngineer()
    df_features = engineer.extract_all_features(df_recent, select_top=None)

    exclude_cols = ["period", "date", "full_number", "qian", "bai", "shi", "ge", "wan"]
    all_features = [
        c
        for c in df_features.columns
        if c not in exclude_cols
        and df_features[c].dtype in ["int64", "float64", "int32", "float32"]
    ]

    train_data = df_features.iloc[:400]
    test_data = df_features.iloc[400:450]

    # 训练模型
    print("训练模型...")
    predictor = EnhancedPL5Predictor()
    predictor.fit(train_data, all_features, parallel=True)

    # 预测
    print("\n预测...")
    predictions = predictor.predict(test_data)

    print(f"\n预测结果类型: {type(predictions)}")
    print(f"预测结果长度: {len(predictions)}")

    if predictions:
        print(f"\n第一个预测: {predictions[0]}")
        print(f"类型: {type(predictions[0])}")

        # 查看实际数据
        print("\n实际数据:")
        for i in range(min(5, len(test_data))):
            actual = test_data.iloc[i][["qian", "bai", "shi", "ge", "wan"]].values
            pred = predictions[i]
            print(f"  期{i}: 实际={actual}, 预测Top5={pred[:5]}")
            print(f"    Top8命中: {sum(1 for p in pred[:8] if p in actual)}")

    # 检查训练数据中的目标值
    print("\n训练数据目标值统计:")
    for col in ["qian", "bai", "shi", "ge", "wan"]:
        print(
            f"  {col}: 唯一值={train_data[col].nunique()}, 范围=[{train_data[col].min()}, {train_data[col].max()}]"
        )

    # 检查预测值范围
    all_preds = []
    for pred in predictions:
        all_preds.extend(pred)
    print(f"\n预测值统计: 唯一值={len(set(all_preds))}, 范围=[{min(all_preds)}, {max(all_preds)}]")


if __name__ == "__main__":
    main()
