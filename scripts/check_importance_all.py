#!/usr/bin/env python
"""
检查所有特征重要性文件内容
"""

from pathlib import Path

import joblib

models_dir = Path("src/models")
importance_files = list(models_dir.glob("feature_importance*.pkl"))

for f in importance_files:
    print(f"\n=== {f.name} ===")
    importance = joblib.load(f)
    print(f"类型: {type(importance)}")

    if isinstance(importance, dict):
        print(f"键: {list(importance.keys())}")
        for k, v in importance.items():
            if isinstance(v, dict):
                dyn_keys = [key for key in v.keys() if key.startswith("dyn_")]
                print(f"  {k}: {len(v)} 个特征, 其中 dyn_ 开头: {len(dyn_keys)}")
                if dyn_keys:
                    sorted_dyn = sorted(
                        [(key, v[key]) for key in dyn_keys], key=lambda x: x[1], reverse=True
                    )
                    print(f"  前5个dyn特征: {sorted_dyn[:5]}")
            else:
                print(f"  {k}: {type(v)}")
    else:
        print(f"内容长度: {len(importance) if hasattr(importance, '__len__') else 'N/A'}")
