"""
⚠️ 遗留独立脚本（非 pytest 测试，无断言，勿改名回 test_*.py）。

【2026-10-14】本文件曾被 pytest 收集：顶层 `collector.update_data()` 在**收集阶段**执行，
早于一切 fixture ⇒ 绕过 tests/conftest.py 的 O-8 生产写路径隔离，实测每次
`pytest tests`（连 `--co` 也算）都会真实改写生产 6 个文件：
  data/raw/pl5_history.txt、data/raw/backups/pl5_backup.csv、data/processed/pl5_processed.csv、
  models/data_version.json、data/quality/cross_validation_report.json、health/decorrelate_cond.json。
现已在 conftest 的 ``collect_ignore`` 中排除；**运行本脚本 = 直接操作生产数据**，需人工显式执行。

特征工程冒烟：验证 update_data + extract_all_features 能跑通
"""


from core.data.collector import PL5DataCollector
from core.features.engineer import FeatureEngineer

# 初始化数据采集器
collector = PL5DataCollector()
df = collector.update_data()
print(f"数据采集完成，记录数: {len(df)}")

# 初始化特征工程器
engineer = FeatureEngineer()

# 测试特征工程
try:
    print("开始特征工程...")
    df_features = engineer.extract_all_features(df)
    feature_cols = [
        c
        for c in df_features.columns
        if c not in ["period", "full_number", "wan", "qian", "bai", "shi", "ge"]
    ]
    print(f"特征工程完成，特征数: {len(feature_cols)}")
    print(f"特征列: {feature_cols[:10]}...")  # 只显示前10个特征
    print("测试成功！特征工程能够正常完成")
except Exception as e:
    print(f"测试失败！特征工程失败: {e}")
    import traceback

    traceback.print_exc()
