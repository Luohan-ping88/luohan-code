#!/usr/bin/env python
"""
诊断: self_evolve 特征重建失败 (The truth value of a Series is ambiguous)

复现 integration.load_model_and_data() 中的特征重建分支:
    fe = FeatureEngineerV9(enable_parallel=False)
    feat_df = fe.extract_all_features(df, select_top=None, enable_scaler=False)

目的: 拿到完整 traceback 定位到具体行；并封堵所有写盘操作，绝不污染生产 pkl。

只读 + 零写（所有 to_pickle / joblib.dump / np.save 被 monkey-patch 为 no-op）。
"""
from __future__ import annotations

import sys
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))

# ---------- 零写保护：封堵所有可能的落盘 ----------
import joblib  # noqa: E402
import pandas as pd  # noqa: E402

_BLOCKED: list[str] = []


def _block_pickle(*a, **k):
    _BLOCKED.append("DataFrame.to_pickle")


def _block_joblib_dump(*a, **k):
    _BLOCKED.append("joblib.dump")


def _block_to_csv(self, *a, **k):
    _BLOCKED.append("DataFrame.to_csv")


pd.DataFrame.to_pickle = _block_pickle
pd.DataFrame.to_csv = _block_to_csv
joblib.dump = _block_joblib_dump

try:
    import numpy as np

    _np_save = np.save

    def _block_npsave(*a, **k):
        _BLOCKED.append("np.save")

    np.save = _block_npsave
except Exception as e:
    import sys as _sw; print(f"[diag_self_evolve_feature_rebuild_20260903.py:L60] 静默异常已留痕: {e!r}", file=_sw.stderr)  # noqa: E702, I001


def main() -> int:
    csv = ROOT / "data" / "processed" / "pl5_processed.csv"
    print(f"[1] 读取 {csv}")
    df = pd.read_csv(csv)
    print(f"    shape={df.shape} cols={list(df.columns)}")

    print("\n[2] 构造 FeatureEngineerV9(enable_parallel=False)")
    from src.core.features.engineer import FeatureEngineerV9

    fe = FeatureEngineerV9(enable_parallel=False)

    print("\n[3] 复现调用 extract_all_features(df, select_top=None, enable_scaler=False)")
    try:
        feat_df = fe.extract_all_features(df, select_top=None, enable_scaler=False)
        print(f"    ✅ 成功: shape={feat_df.shape}")
        print(f"    前8列={list(feat_df.columns)[:8]}")
        return 0
    except Exception as exc:
        print(f"    ❌ 复现失败: {type(exc).__name__}: {exc}")
        print("\n===== 完整 TRACEBACK =====")
        tb = traceback.format_exc()
        print(tb)

        # 高亮：定位到 src/ 下最后一帧
        lines = tb.splitlines()
        print("===== src/ 下相关帧（由内到外）=====")
        for i, ln in enumerate(lines):
            if "\\src\\" in ln or "/src/" in ln:
                print(f"  {ln.strip()}")
                if i + 1 < len(lines):
                    print(f"      {lines[i + 1].strip()[:160]}")
        return 1


if __name__ == "__main__":
    rc = main()
    print(f"\n[4] 被封堵的写盘调用: {len(_BLOCKED)} 次 -> {set(_BLOCKED)}")
    sys.exit(rc)
