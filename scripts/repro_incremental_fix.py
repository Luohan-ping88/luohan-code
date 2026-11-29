"""端到端复现：模拟增量训练特征工程路径（短窗数据 + 被污染 186 版本）。

验收判据（2026-10-06 事故修复）：
  1. 契约锁防御净化 WARNING 出现（15 个 R8 ride-along 列被剔除）
  2. 「重建特征集锁定为契约 171 列」出现（确定性锁定）
  3. 「保留 RFE 重建结果(非确定性)」绝不出现（不再 fallback）
  4. 输出特征列 = 171 契约 + 15 R8 追加 = 186，与版本 feature_cols 一致
"""

import json
import sys

sys.path.insert(0, ".")
sys.path.insert(0, "./src")

from src.core.data.collector import PL5DataCollector as DataCollector
from src.core.features.engineer import (
    FeatureEngineer,
    is_omission_ridealong_col,
)

# ── 收集日志判据 ──
captured = []


class _Capture:
    """捕获 PL5.src.core.features.engineer logger 的 warning/info 行。"""

    def process(self, record):
        if "engineer" in record.name:
            captured.append(record.getMessage())


import logging  # noqa: E402


class _Handler(logging.Handler):
    def emit(self, record):
        captured.append(record.getMessage())


_h = _Handler()
_tgt = logging.getLogger("PL5.src.core.features.engineer")
_tgt.addHandler(_h)
_h.setLevel(logging.DEBUG)
# 兜底：若命名空间根与目标都不收，挂 python root
logging.getLogger().addHandler(_h)

# ── 数据：全量加载后取最近 400 期（模拟增量训练短窗）──
dc = DataCollector()
df = dc.load_local_data()
print(f"loaded rows={len(df)} cols={list(df.columns)[:10]}")
df = df.tail(400).reset_index(drop=True)
print(f"short-window rows={len(df)} last_period={df['period'].iloc[-1]}")

# ── 当前 latest 版本（被污染 186）──
fv = json.load(open("models/feature_versions/latest.json", encoding="utf-8"))
ver_cols = fv["feature_cols"]
n_ride_ver = sum(1 for c in ver_cols if is_omission_ridealong_col(c))
print(f"latest version: id={fv['version_id']} n={len(ver_cols)} ridealong={n_ride_ver}")

# ── 跑特征工程（与增量训练/最终预测同参）──
eng = FeatureEngineer(enable_parallel=False)
out = eng.extract_all_features(
    df,
    select_top=171,
    feature_selection_method="rfe",
    detect_drift=False,
    enable_scaler=False,
    honor_contract=True,
)

feat_cols = [
    c
    for c in out.columns
    if c not in ("period", "date", "full_number", "wan", "qian", "bai", "shi", "ge")
]
n_ride_out = sum(1 for c in feat_cols if is_omission_ridealong_col(c))
print(f"output feature cols={len(feat_cols)} ridealong={n_ride_out}")

# ── 判据 ──
lock_line = any("重建特征集锁定为契约" in m and "171" in m for m in captured)
purge_line = any("已防御性剔除" in m for m in captured)
fallback_line = any("保留 RFE 重建结果" in m for m in captured)

print()
print("=== 判据 ===")
print(f"[1] 防御净化 WARNING 出现: {purge_line}")
print(f"[2] 契约锁 171 列确定性锁定: {lock_line}")
print(f"[3] 无 RFE fallback: {not fallback_line}")
print(f"[4] 输出 186 列(171+15): n={len(feat_cols)} ridealong_out={n_ride_out}")

missing = [c for c in ver_cols if c not in set(feat_cols)]
print(f"[5] 与版本 186 列对比: 缺失 {len(missing)} 列")

ok = purge_line and lock_line and not fallback_line and len(missing) == 0
print()
print("REPRO_VERDICT:", "PASS" if ok else "FAIL")
sys.exit(0 if ok else 2)
