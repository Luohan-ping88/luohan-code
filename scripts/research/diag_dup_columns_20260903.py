#!/usr/bin/env python
"""
探针: 验证 extract_all_features 崩溃点(engineer.py:2452)是否由「重名列」引起。

原理: monkey-patch pandas.DataFrame.select_dtypes —— 仅观测(不改行为),
      针对宽表(列数>500, 即特征矩阵)报告重复列名情况。

只读, 零写(封堵 to_pickle / to_csv / joblib.dump)。
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))

# ---------- 零写保护 ----------
import joblib  # noqa: E402
import pandas as pd  # noqa: E402


def _no(*a, **k):
    return None


pd.DataFrame.to_pickle = _no
pd.DataFrame.to_csv = _no
joblib.dump = _no

# ---------- 观测 select_dtypes ----------
_orig_select_dtypes = pd.DataFrame.select_dtypes
_REPORTED: set = set()


def _probe_select_dtypes(self, *a, **k):
    out = _orig_select_dtypes(self, *a, **k)
    try:
        if self.shape[1] > 500:
            ndup = int(self.columns.duplicated().sum())
            key = (self.shape, ndup)
            if key not in _REPORTED:
                _REPORTED.add(key)
                print(f"\n[PROBE] select_dtypes 宽表: shape={self.shape} 重复列数={ndup}")
                if ndup:
                    vc = pd.Index(self.columns).value_counts()
                    dups = vc[vc > 1]
                    print(f"[PROBE]   重复列名共 {len(dups)} 个, 前15个(名x次数):")
                    for name, cnt in list(dups.items())[:15]:
                        print(f"[PROBE]     {name}  x{cnt}")
                    # 验证: 重名列 -> df[c] 返回 DataFrame 而非 Series
                    first_dup = dups.index[0]
                    got = self[first_dup]
                    print(
                        f"[PROBE]   验证 self['{first_dup}'] -> type={type(got).__name__} "
                        f"shape={getattr(got, 'shape', None)}"
                    )
                    print(f"[PROBE]   .isna().all() -> {type(got.isna().all()).__name__}")
    except Exception as exc:
        print(f"[PROBE] 探测异常(忽略): {exc}")
    return out


pd.DataFrame.select_dtypes = _probe_select_dtypes


def main() -> int:
    csv = ROOT / "data" / "processed" / "pl5_processed.csv"
    df = pd.read_csv(csv)
    print(f"[1] 输入 shape={df.shape}")

    from src.core.features.engineer import FeatureEngineerV9

    fe = FeatureEngineerV9(enable_parallel=False)

    print("\n[2] 调用 extract_all_features(select_top=None, enable_scaler=False)")
    try:
        out = fe.extract_all_features(df, select_top=None, enable_scaler=False)
        print(f"    ✅ 成功 shape={out.shape}")
        return 0
    except Exception as exc:
        print(f"    ❌ 失败: {type(exc).__name__}: {exc}")
        return 1


if __name__ == "__main__":
    rc = main()
    print(f"\n[3] 探针报告次数={len(_REPORTED)}")
    sys.exit(rc)
