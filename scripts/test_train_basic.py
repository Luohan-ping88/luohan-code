#!/usr/bin/env python
"""
测试模型训练是否正常工作
"""

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, ".")

from src.core.data.collector import PL5DataCollector
from src.core.features.engineer import FeatureEngineer
from src.core.models.enhanced_predictor import EnhancedPL5Predictor

POSITIONS = ["qian", "bai", "shi", "ge", "wan"]


def main():
    print("=" * 70)
    print("测试模型训练是否正常工作")
    print("=" * 70)

    # 1. 加载数据
    print("\n[1/3] 加载数据...")
    collector = PL5DataCollector()
    df = collector.load_processed_data()
    if df is None:
        df = collector.load_local_data()

    df_recent = df.iloc[-1000:].copy()

    # 2. 特征工程（禁用新特征）
    print("\n[2/3] 特征工程（仅使用旧特征）...")
    engineer = FeatureEngineer()

    # 临时禁用新特征组
    original_groups = engineer._mc.feature_config().get("enabled_feature_groups", [])
    if "cross_period_dynamic" in original_groups:
        original_groups.remove("cross_period_dynamic")

    df_features = engineer.extract_all_features(df_recent, select_top=None)

    exclude_cols = ["period", "date", "full_number", "qian", "bai", "shi", "ge", "wan"]
    feature_cols = [
        c
        for c in df_features.columns
        if c not in exclude_cols
        and df_features[c].dtype in ["int64", "float64", "int32", "float32"]
    ]

    print(f"特征数: {len(feature_cols)}")

    # 3. 训练模型
    print("\n[3/3] 训练模型...")
    predictor = EnhancedPL5Predictor()
    train_size = int(len(df_features) * 0.8)
    train_data = df_features.iloc[:train_size]

    try:
        start_time = time.time()
        predictor.fit(train_data, feature_cols, parallel=True)
        elapsed = time.time() - start_time
        print(f"训练完成! 耗时: {elapsed:.2f}s")
        predictor.save_models()
        print("模型已保存")
    except Exception as e:
        print(f"训练错误: {e}")
        import traceback

        traceback.print_exc()
        return

    print("\n✅ 模型训练正常工作")


if __name__ == "__main__":
    main()
