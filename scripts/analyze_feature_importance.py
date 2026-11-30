#!/usr/bin/env python
"""
分析现有特征的信息量，找出真正有价值的特征
"""

import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, ".")

from src.core.data.collector import PL5DataCollector
from src.core.features.engineer import FeatureEngineer

POSITIONS = ["qian", "bai", "shi", "ge", "wan"]


def main():
    print("=" * 70)
    print("分析现有特征的信息量")
    print("=" * 70)

    # 1. 加载数据
    print("\n[1/2] 加载数据并提取特征...")
    collector = PL5DataCollector()
    df = collector.load_processed_data()
    if df is None:
        df = collector.load_local_data()

    df_recent = df.iloc[-5000:].copy()

    engineer = FeatureEngineer()
    df_features = engineer.extract_all_features(df_recent, select_top=None)

    exclude_cols = ["period", "date", "full_number", "qian", "bai", "shi", "ge", "wan"]
    feature_cols = [
        c
        for c in df_features.columns
        if c not in exclude_cols
        and df_features[c].dtype in ["int64", "float64", "int32", "float32"]
    ]

    print(f"总特征数: {len(feature_cols)}")

    # 2. 分析特征与目标变量的相关性
    print("\n[2/2] 分析特征与目标变量的相关性...")

    results = {}
    for pos in POSITIONS:
        corr_list = []
        for feat in feature_cols:
            try:
                corr = df_features[feat].corr(df_features[pos])
                if not np.isnan(corr):
                    corr_list.append((feat, abs(corr)))
            except Exception as e:
                import sys as _sw
                print(f"[analyze_feature_importance.py:L61] 静默异常已留痕: {e!r}", file=_sw.stderr)

        corr_list.sort(key=lambda x: x[1], reverse=True)
        results[pos] = corr_list[:20]

        print(f"\n位置 {pos} - 前10个最相关特征:")
        for i, (feat, corr) in enumerate(corr_list[:10], 1):
            print(f"  {i}. {feat}: {corr:.4f}")

        avg_corr = np.mean([c for _, c in corr_list])
        high_corr_count = sum(1 for _, c in corr_list if c > 0.1)
        print(f"  平均相关: {avg_corr:.4f}, |corr|>0.1的特征数: {high_corr_count}")

    # 找出所有位置都有较高相关性的特征
    print("\n" + "=" * 70)
    print("跨位置一致重要的特征:")
    print("=" * 70)

    all_important = set()
    for pos, corr_list in results.items():
        all_important.update([feat for feat, corr in corr_list if corr > 0.05])

    print(f"|corr|>0.05的特征总数: {len(all_important)}")

    feat_counts = {}
    for pos, corr_list in results.items():
        for feat, corr in corr_list:
            if corr > 0.05:
                feat_counts[feat] = feat_counts.get(feat, 0) + 1

    sorted_counts = sorted(feat_counts.items(), key=lambda x: x[1], reverse=True)
    print("\n在多个位置都重要的特征:")
    for feat, count in sorted_counts[:20]:
        print(f"  {feat}: 在 {count}/5 个位置上重要")


if __name__ == "__main__":
    main()
