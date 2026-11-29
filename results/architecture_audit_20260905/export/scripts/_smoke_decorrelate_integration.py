# -*- coding: utf-8 -*-
"""去相关生产接入的端到端冒烟测试（非重型特征工程，直接复用真实矩阵）。"""

import json
import sys
import time

sys.path.insert(0, ".")
import importlib

import pandas as pd

from src.core.features.decorrelate import MASK_PATH, apply_decorrelate
from src.core.features.experiments_state import corr_thresh, is_decorrelate_active

print("config decorrelate_active =", is_decorrelate_active(), "| corr_thresh =", corr_thresh())

fe = importlib.import_module("src.core.features.engineer")
eng = fe.FeatureEngineerV9()
df = pd.read_csv("data/processed/pl5_processed.csv")

t0 = time.time()
fx = eng.extract_all_features(df)
print("extract_all_features 列数 =", fx.shape[1], "| 耗时 %.1fs" % (time.time() - t0))

feat_cols = [
    c
    for c in fx.columns
    if c not in ["period", "date", "full_number", "wan", "qian", "bai", "shi", "ge"]
]
print("  -> 特征列数(去相关前) =", len(feat_cols))

pruned, rep = apply_decorrelate(fx, corr_thresh=corr_thresh())
mr = rep["mask_report"]
print(
    "去相关后: 特征 %d -> %d (移除 %d)"
    % (rep["feature_cols_before"], rep["feature_cols_after"], rep["removed"])
)
print(
    "  mask 条件数: %.2e -> %.2e | 冗余 %.1f%% -> %.1f%%"
    % (
        mr["condition_before"],
        mr["condition_after"],
        mr["redundancy_before"] * 100,
        mr["redundancy_after"] * 100,
    )
)
print("掩码文件存在:", MASK_PATH.exists())

# 一致性: 再算一次, 同样掩码应得相同列
pruned2, rep2 = apply_decorrelate(fx, corr_thresh=corr_thresh())
print(
    "训练/预测一致性(列集合相等):",
    set(pruned.columns) == set(pruned2.columns),
    "| 列数",
    pruned.shape[1],
)

# 模拟预测行: 取最后一行, 应用同一掩码
row = fx.iloc[[-1]]
prow, _ = apply_decorrelate(row, corr_thresh=corr_thresh())
print("预测行应用同掩码: 列数 =", prow.shape[1], "(应等于", pruned.shape[1], ")")

# 写结果
out = {
    "config_active": is_decorrelate_active(),
    "feature_before": rep["feature_cols_before"],
    "feature_after": rep["feature_cols_after"],
    "removed": rep["removed"],
    "condition_before": mr["condition_before"],
    "condition_after": mr["condition_after"],
    "redundancy_before": mr["redundancy_before"],
    "redundancy_after": mr["redundancy_after"],
    "train_predict_consistent": set(pruned.columns) == set(pruned2.columns),
    "pred_row_cols": prow.shape[1],
}
with open("results/decorrelate_integration_smoke.json", "w") as _f:
    json.dump(
    out, _f, ensure_ascii=False, indent=2
    )

print("SMOKE_OK -> results/decorrelate_integration_smoke.json")
