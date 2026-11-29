#!/usr/bin/env python
"""
检查特征重要性文件内容
"""

import joblib

importance = joblib.load("src/models/feature_importance_v9_rfe.pkl")
print(f"类型: {type(importance)}")
print(f"长度: {len(importance) if hasattr(importance, '__len__') else 'N/A'}")
print("内容:")

if isinstance(importance, dict):
    for k, v in list(importance.items())[:20]:
        print(f"  {k}: {v} (类型: {type(v)})")
else:
    print(importance)
