#!/usr/bin/env python
"""
回归单测: engineer.py NaN 护栏「重名安全」改写 (2026-09-03)

验证目标:
  T1 唯一列名下, 新逻辑(按位置) 与 旧逻辑(按名字) 结果**逐位等价** -> 生产契约路径零影响
  T2 重名列下, 旧逻辑必崩 / 新逻辑正常工作且填充正确
  T3 边界: 全列NaN列不填充; 无非数值列时不炸; 无NaN时不进入分支

零 I/O, 不加载真实数据, 不写任何文件。
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

PASS = 0
FAIL = 0


def check(name: str, ok: bool, extra: str = "") -> None:
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  [PASS] {name}  {extra}")
    else:
        FAIL += 1
        print(f"  [FAIL] {name}  {extra}")


def old_guard(result_df: pd.DataFrame) -> pd.DataFrame:
    """修复前的实现: 按列名取值, 遇重名列崩溃。"""
    out = result_df.copy()
    _num = out.select_dtypes(include=[np.number])
    if _num.isna().any().any():
        _all_nan_cols = [c for c in _num.columns if _num[c].isna().all()]
        if _all_nan_cols:
            pass
        _partial_nan_cols = [
            c for c in _num.columns if _num[c].isna().any() and not _num[c].isna().all()
        ]
        if _partial_nan_cols:
            out[_partial_nan_cols] = out[_partial_nan_cols].fillna(0)
    return out


def new_guard(result_df: pd.DataFrame) -> tuple[pd.DataFrame, int]:
    """修复后的实现: 按位置计算, 兼容重名列。返回 (结果, 重名列数)。"""
    out = result_df.copy()
    _num_pos = np.flatnonzero(
        [
            pd.api.types.is_numeric_dtype(t) and not pd.api.types.is_bool_dtype(t)
            for t in out.dtypes
        ]
    )
    dup_n = 0
    if len(_num_pos) > 0:
        _num = out.iloc[:, _num_pos]
        dup_n = int(_num.columns.duplicated().sum())
        if _num.isna().any().any():
            _na = _num.isna()
            _all_nan = _na.all(axis=0).to_numpy(dtype=bool)
            _any_nan = _na.any(axis=0).to_numpy(dtype=bool)
            _num_cols = list(_num.columns)
            _all_nan_cols = [_num_cols[i] for i in np.flatnonzero(_all_nan)]
            if _all_nan_cols:
                pass  # 仅复刻日志分支
            _partial_pos = np.flatnonzero(_any_nan & ~_all_nan)
            if len(_partial_pos) > 0:
                out.iloc[:, _num_pos[_partial_pos]] = (
                    _num.iloc[:, _partial_pos].fillna(0).to_numpy()
                )
    return out, dup_n


def frames_equal(a: pd.DataFrame, b: pd.DataFrame) -> bool:
    if a.shape != b.shape or list(a.columns) != list(b.columns):
        return False
    for c in a.columns:
        sa, sb = a[c], b[c]
        if sa.dtype != sb.dtype:
            return False
        if pd.api.types.is_numeric_dtype(sa):
            if not np.array_equal(sa.to_numpy(), sb.to_numpy(), equal_nan=True):
                return False
        else:
            if not sa.astype(str).equals(sb.astype(str)):
                return False
    return True


def main() -> int:
    print("=" * 78)
    print("T1 唯一列名: 新旧逻辑逐位等价")
    print("=" * 78)

    scenarios = {
        "S1 含部分NaN+全NaN列": pd.DataFrame(
            {
                "period": [1, 2, 3, 4],
                "a": [1.0, np.nan, 3.0, 4.0],
                "b": [np.nan, np.nan, np.nan, np.nan],
                "c": [1.0, 2.0, 3.0, 4.0],
                "s": ["x", "y", "z", "w"],
                "bo": [True, False, True, False],
            }
        ),
        "S2 全部无NaN": pd.DataFrame(
            {"a": [1.0, 2.0], "b": [3, 4], "s": ["p", "q"]}
        ),
        "S3 全部NaN数值列": pd.DataFrame(
            {"a": [np.nan, np.nan], "b": [np.nan, np.nan], "s": ["p", "q"]}
        ),
        "S4 仅非数值列": pd.DataFrame({"s": ["p", "q"], "t": ["u", "v"]}),
        "S5 混合整型含NaN": pd.DataFrame(
            {
                "i": pd.array([1, 2, None], dtype="Int64"),
                "f": [1.5, np.nan, 3.5],
                "c": pd.Categorical(["a", "b", "a"]),
            }
        ),
    }
    for label, df in scenarios.items():
        try:
            o = old_guard(df)
        except Exception as exc:
            check(f"{label} 旧逻辑应正常", False, f"{type(exc).__name__}: {exc}")
            continue
        n, dup = new_guard(df)
        check(f"{label} 旧逻辑可运行", True, f"shape={o.shape}")
        check(f"{label} 新旧逐位等价", frames_equal(o, n), f"dup={dup}")
        check(f"{label} 无重名", dup == 0, f"dup={dup}")

    print()
    print("=" * 78)
    print("T2 重名列: 旧逻辑崩溃 / 新逻辑正常")
    print("=" * 78)

    dup_df = pd.concat(
        [
            pd.DataFrame({"wan_volatility_20": [1.0, np.nan, 3.0, 4.0]}),
            pd.DataFrame({"wan_volatility_20": [np.nan, 2.0, 3.0, np.nan]}),
            pd.DataFrame({"qian_volatility_20": [1.0, 2.0, 3.0, 4.0]}),
            pd.DataFrame({"s": ["a", "b", "c", "d"]}),
        ],
        axis=1,
    )
    old_crashed = False
    try:
        old_guard(dup_df)
    except ValueError as exc:
        old_crashed = "truth value of a Series is ambiguous" in str(exc)
    check("T2.1 旧逻辑在重名列下必崩", old_crashed)

    try:
        nd, ndup = new_guard(dup_df)
        check("T2.2 新逻辑不崩溃", True, f"shape={nd.shape} dup列数={ndup}")
        check("T2.3 检出重复列", ndup == 1, f"dup={ndup}(预期1)")
        # wan_volatility_20: 第1份 [1,nan,3,4] 部分NaN -> 填0; 第2份 [nan,2,3,nan] 部分NaN -> 填0
        sub = nd["wan_volatility_20"]
        check("T2.4 重名列两份均被填0", isinstance(sub, pd.DataFrame), f"type={type(sub).__name__}")
        vals = sub.to_numpy()
        check(
            "T2.5 填充值正确(无残留NaN)",
            not np.isnan(vals).any(),
            f"values={vals.tolist()}",
        )
        # 注意 to_numpy() 形状为 (行, 列), 取列须用 vals[:, i]
        check(
            "T2.6 非NaN原值保持",
            vals[:, 0].tolist() == [1.0, 0.0, 3.0, 4.0]
            and vals[:, 1].tolist() == [0.0, 2.0, 3.0, 0.0],
            f"col0={vals[:, 0].tolist()} col1={vals[:, 1].tolist()}",
        )
    except Exception as exc:
        check("T2.2 新逻辑不崩溃", False, f"{type(exc).__name__}: {exc}")

    print()
    print("=" * 78)
    print("T3 全列NaN不填充 / 边界")
    print("=" * 78)
    d = pd.DataFrame({"keep_nan": [np.nan] * 3, "fill": [1.0, np.nan, 3.0]})
    nd, _ = new_guard(d)
    check("T3.1 全列NaN保留(疑似逻辑错误不填充)", nd["keep_nan"].isna().all())
    check("T3.2 部分NaN已填0", nd["fill"].tolist() == [1.0, 0.0, 3.0])

    print()
    print("=" * 78)
    print(f"结果: {PASS} PASS / {FAIL} FAIL")
    print("=" * 78)
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
