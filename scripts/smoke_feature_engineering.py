"""特征工程冒烟脚本（人工显式运行，**会读写生产数据**）。

2026-11-30 从 ``tests/test_feature_engineering.py`` 迁出：原文件无断言，且在 pytest
收集阶段执行 ``collector.update_data()``，早于所有 fixture，会绕过 tests/conftest.py
的 O-8 隔离直接改写 production 的 data/、models/、health/（6 个文件）。

运行前置（防误触）：
    $env:PL5_ALLOW_PRODUCTION_WRITE = "1"
    python scripts/smoke_feature_engineering.py

验证：update_data + extract_all_features 能跑通。
"""

from __future__ import annotations

import os
import sys
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

if os.environ.get("PL5_ALLOW_PRODUCTION_WRITE") != "1":
    raise SystemExit(
        "拒绝执行：本脚本会直接操作生产 data/、models/、health/。"
        "如确需运行，请先设置 PL5_ALLOW_PRODUCTION_WRITE=1。"
    )

from src.core.data.collector import PL5DataCollector
from src.core.features.engineer import FeatureEngineer

collector = PL5DataCollector()
df = collector.update_data()
print(f"数据采集完成，记录数: {len(df)}")

engineer = FeatureEngineer()

try:
    print("开始特征工程...")
    df_features = engineer.extract_all_features(df)
    feature_cols = [
        c
        for c in df_features.columns
        if c not in ["period", "full_number", "wan", "qian", "bai", "shi", "ge"]
    ]
    print(f"特征工程完成，特征数: {len(feature_cols)}")
    print(f"特征列: {feature_cols[:10]}...")
    print("测试成功！特征工程能够正常完成")
except Exception as e:
    print(f"测试失败！特征工程失败: {e}")
    traceback.print_exc()
