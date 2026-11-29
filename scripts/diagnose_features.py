#!/usr/bin/env python
"""
诊断新特征质量
检查常量列、NaN比例、相关性
"""

import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, ".")

from src.core.data.collector import PL5DataCollector
from src.core.features.engineer import FeatureEngineer


def main():
    print("=" * 70)
    print("新特征质量诊断")
    print("=" * 70)

    # 加载数据
    print("\n[1/4] 加载数据...")
    collector = PL5DataCollector()
    df = collector.load_processed_data()
    if df is None:
        df = collector.load_local_data()

    df_recent = df.iloc[-2000:]

    # 特征工程
    print("\n[2/4] 特征提取...")
    engineer = FeatureEngineer()
    df_features = engineer.extract_all_features(df_recent, select_top=None)

    # 获取新特征
    exclude_cols = ["period", "date", "full_number", "qian", "bai", "shi", "ge", "wan"]
    new_features = [
        c for c in df_features.columns if c.startswith("dyn_") and c not in exclude_cols
    ]

    print(f"新特征总数: {len(new_features)}")

    if not new_features:
        print("未找到新特征!")
        return

    # 3. 特征质量分析
    print("\n[3/4] 特征质量分析...")

    # 提取新特征数据
    df_new = df_features[new_features]

    # 3.1 常量列检测
    constant_cols = []
    low_variance_cols = []
    for col in new_features:
        unique_vals = df_new[col].nunique()
        if unique_vals == 1:
            constant_cols.append(col)
        elif unique_vals <= 3:
            low_variance_cols.append(col)

    print("\n[常量列检测]")
    print(f"  完全常量列（方差为0）: {len(constant_cols)} 个")
    if constant_cols:
        print(f"  示例: {constant_cols[:5]}")
    print(f"  低方差列（<=3个唯一值）: {len(low_variance_cols)} 个")

    # 3.2 NaN比例检测
    nan_ratio = df_new.isna().mean() * 100
    high_nan_cols = nan_ratio[nan_ratio > 50].index.tolist()
    medium_nan_cols = nan_ratio[(nan_ratio > 20) & (nan_ratio <= 50)].index.tolist()

    print("\n[NaN比例检测]")
    print(f"  NaN比例 > 50%: {len(high_nan_cols)} 个")
    if high_nan_cols:
        print(f"  示例: {high_nan_cols[:5]}")
    print(f"  NaN比例 20%-50%: {len(medium_nan_cols)} 个")
    print(f"  平均NaN比例: {nan_ratio.mean():.2f}%")

    # 3.3 相关性分析
    print("\n[相关性分析]")
    corr_matrix = df_new.corr()

    # 计算与目标变量的相关性
    target_cols = ["qian", "bai", "shi", "ge", "wan"]
    for target in target_cols:
        if target in df_features.columns:
            target_corr = df_new.corrwith(df_features[target])
            avg_corr = target_corr.abs().mean()
            high_corr = target_corr[target_corr.abs() > 0.1].index.tolist()
            print(f"  {target} - 平均绝对相关: {avg_corr:.4f}, |corr|>0.1: {len(high_corr)} 个")

    # 特征间高相关性检测
    upper_tri = corr_matrix.where(np.triu(np.ones(corr_matrix.shape), k=1).astype(bool))
    high_corr_pairs = [
        (i, j, abs(upper_tri.loc[i, j]))
        for i in upper_tri.columns
        for j in upper_tri.columns
        if abs(upper_tri.loc[i, j]) > 0.8
    ]

    print(f"  特征间|corr|>0.8的对数: {len(high_corr_pairs)}")

    # 3.4 统计摘要
    print("\n[统计摘要]")
    print(f"  均值范围: [{df_new.mean().min():.6f}, {df_new.mean().max():.6f}]")
    print(f"  标准差范围: [{df_new.std().min():.6f}, {df_new.std().max():.6f}]")
    print(f"  方差为0的特征数: {len(constant_cols)}")

    # 3.5 有效特征筛选
    valid_features = [
        c
        for c in new_features
        if c not in constant_cols and nan_ratio[c] <= 50 and df_new[c].nunique() > 1
    ]

    print("\n[有效特征筛选]")
    print(f"  原始特征数: {len(new_features)}")
    print(f"  移除常量列后: {len(new_features) - len(constant_cols)}")
    print(f"  移除高NaN列后: {len(valid_features)}")

    # 保存有效特征列表
    if valid_features:
        output_file = Path("src/models/valid_dyn_features.txt")
        with open(output_file, "w") as f:
            f.writelines(f"{feat}\n" for feat in valid_features)
        print(f"\n有效特征列表已保存: {output_file}")

    print("\n" + "=" * 70)
    print("诊断完成!")
    print("=" * 70)

    return valid_features


if __name__ == "__main__":
    main()
