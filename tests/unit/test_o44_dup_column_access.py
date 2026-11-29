"""O-44 回归锁：重复列名安全的 DataFrame 列访问。

背景（2026-10-07）
-----------------
`df[col]` 在**重复列名**下退化为 DataFrame，其 `.isna().any()` / `.all()` 返回
Series，参与 `if` / `and` 即抛 ``ValueError: The truth value of a Series is ambiguous``。
同一根因已在生产爆过两次（O-41）：
  - 2026-10-07 00:03:57 自进化整轮 FAILED 空转且被外层记为 SUCCESS；
  - 2026-10-06 07:28:48 pre_sale_prediction 失败，该轮 12/20（失败 8）。

本锁覆盖 ``src/core/utils/df_access.py``（单一真源）与两个冷路径消费方
``src/tools/infrastructure.py`` / ``src/core/models/multi_feature_fusion.py``。

锁范式（对齐 O-37）
-------------------
* `test_t5_guard_has_teeth`  —— 防退化：扫描器必须能**检出**被禁写法（给带毒样本）
* `test_t6_scan_nonempty`    —— 防空转：被扫文件必须真实存在且非空
* 等价性由 ``test_t1`` / ``test_t2`` / ``test_t4`` 用旧实现 oracle 实测证明
"""

from __future__ import annotations

import logging
import re
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[2]

sys_path_ready = False
try:  # pragma: no cover - 仅在未安装为包时兜底
    from src.core.utils.df_access import col_as_series, numeric_positions
    from src.tools.infrastructure import DataLoaderTool, ValidationTool

    sys_path_ready = True
except ImportError:  # pragma: no cover
    import sys

    sys.path.insert(0, str(ROOT))
    from src.core.utils.df_access import col_as_series, numeric_positions
    from src.tools.infrastructure import DataLoaderTool, ValidationTool


# ---- 被禁写法：按列名取列后直接做布尔判断 / 取 .dtype ----
_FORBIDDEN_RE = re.compile(
    r"""
    (?: \[ [A-Za-z_][A-Za-z0-9_]* \] \. (?: isna|isnull ) \(\) \. (?: any|all ) \( \) )
    |
    (?: \[ [A-Za-z_][A-Za-z0-9_]* \] \. dtype )
    |
    (?: np\.isfinite \( [A-Za-z_][A-Za-z0-9_]* \[ [^\]]+ \] \) \. all \( \) )
    """,
    re.VERBOSE,
)

_GUARDED_FILES = [
    ROOT / "src" / "tools" / "infrastructure.py",
    ROOT / "src" / "core" / "models" / "multi_feature_fusion.py",
]


@pytest.fixture(autouse=True)
def _isolate_df_access_logger():
    """隔离 df_access 的 WARNING，避免测试污染生产 logs/system.log。

    该 logger 属 ``PL5.*`` 命名空间且挂生产 root_fh，WARNING 会真实落盘。
    """
    lg = logging.getLogger("PL5.src.core.utils.df_access")
    saved_handlers, saved_propagate, saved_level = list(lg.handlers), lg.propagate, lg.level
    lg.handlers = [logging.NullHandler()]
    lg.propagate = False
    try:
        yield
    finally:
        lg.handlers = saved_handlers
        lg.propagate = saved_propagate
        lg.level = saved_level


def _mixed_dtype_frame() -> pd.DataFrame:
    """覆盖 select_dtypes(include=[np.number]) 的全部分支。"""
    return pd.DataFrame(
        {
            "i": [1, 2, 3],
            "f": [1.0, np.nan, 3.0],
            "b": [True, False, True],
            "td": pd.to_timedelta([1, 2, 3], unit="D"),
            "dt": pd.to_datetime(["2020-01-01", "2020-01-02", "2020-01-03"]),
            "s": ["a", None, "c"],
            "ni": pd.array([1, None, 3], dtype="Int64"),
            "cx": [1 + 2j, 3 + 4j, 5 + 6j],
            "cat": pd.Categorical(["x", "y", "x"]),
        }
    )


def _dup_frame() -> pd.DataFrame:
    """含重复列名的数值框：'a' 出现两次。"""
    arr = np.array([[1.0, np.nan, 7.0], [np.nan, 5.0, 8.0], [3.0, 6.0, np.nan]])
    return pd.DataFrame(arr, columns=["a", "a", "x"])


# --------------------------------------------------------------------------
# T1 / T2：唯一列名下的逐位等价性（helper 层）
# --------------------------------------------------------------------------
def test_t1_col_as_series_equivalent_when_columns_unique() -> None:
    df = _mixed_dtype_frame()
    assert df.columns.is_unique
    for c in df.columns:
        got = col_as_series(df, c)
        assert isinstance(got, pd.Series), c
        assert got.equals(df[c]), f"{c} 未按位等价于 df[col]"


def test_t2_numeric_positions_matches_select_dtypes() -> None:
    df = _mixed_dtype_frame()
    expected = set(df.select_dtypes(include=[np.number]).columns)
    got = set(df.columns[numeric_positions(df)])
    assert expected == got, f"口径漂移: select_dtypes={sorted(expected)} vs got={sorted(got)}"
    # 口径锚点：含 timedelta64、不含 bool/datetime/object/category
    assert "td" in got
    assert "b" not in got
    assert "dt" not in got
    assert "s" not in got
    assert "cat" not in got


def test_t3_duplicate_columns_no_longer_raise() -> None:
    dup = _dup_frame()
    assert not dup.columns.is_unique

    # 原生写法复现根因（证明本锁确有对象，非空转）
    with pytest.raises(ValueError, match="ambiguous"):
        if dup["a"].isna().any():
            pass

    # helper：取首次出现，不抛
    s = col_as_series(dup, "a", where="test")
    assert s.equals(dup.iloc[:, 0])

    # 生产入口 1：DataLoaderTool._preprocess
    out, report = DataLoaderTool()._preprocess(dup)
    assert len(out) == len(dup)
    assert isinstance(report["actions"], list)

    # 生产入口 2：ValidationTool._detect_anomalies
    v = ValidationTool()
    ar = v._detect_anomalies(dup, {})
    assert ar["total_anomalies"] >= 0

    # 生产入口 3：ValidationTool._clean_data
    cleaned = v._clean_data(dup, {"a": {"fillna": 0}}, ar)
    assert cleaned.shape[1] == dup.shape[1]

    # 生产入口 4：ValidationTool._check_types
    res = v._check_types(dup, {"a": {"type": "numeric"}})
    assert res["a"]["actual"].startswith("float")


def test_t4_preprocess_matches_old_implementation_when_unique() -> None:
    """等价性证明：唯一列名下新实现 == 旧按标签实现（oracle 逐位比对）。"""

    def _old_preprocess(df: pd.DataFrame) -> pd.DataFrame:
        """O-44 改造前的原始实现（oracle，只读参考，勿改）。"""
        result = df.copy()
        numeric_cols = result.select_dtypes(include=[np.number]).columns
        if len(numeric_cols) > 0 and result[numeric_cols].isnull().any().any():
            for col in numeric_cols:
                if result[col].isnull().any():
                    median_val = result[col].median()
                    result[col] = result[col].fillna(median_val)
        non_numeric_cols = result.select_dtypes(exclude=[np.number]).columns
        if len(non_numeric_cols) > 0 and result[non_numeric_cols].isnull().any().any():
            for col in non_numeric_cols:
                if result[col].isnull().any():
                    mode_val = result[col].mode()
                    fill_value = mode_val.iloc[0] if len(mode_val) > 0 else "unknown"
                    result[col] = result[col].fillna(fill_value)
        dup_count = result.duplicated().sum()
        if dup_count > 0:
            result = result.drop_duplicates()
        return result

    df = pd.DataFrame(
        {
            "a": [1.0, np.nan, 3.0, 3.0],
            "b": [10, 20, 30, 30],
            "s": ["x", None, "z", "z"],
            "t": ["p", "q", None, "q"],
        }
    )
    assert df.columns.is_unique
    expected = _old_preprocess(df)
    got, _report = DataLoaderTool()._preprocess(df)
    pd.testing.assert_frame_equal(got, expected)


# --------------------------------------------------------------------------
# T5 / T6：锁自身的牙齿与空转防护
# --------------------------------------------------------------------------
def _scan(path: Path) -> list[tuple[int, str]]:
    hits: list[tuple[int, str]] = []
    for i, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if "iloc[" in line:  # 按位置访问是合规范式
            continue
        if _FORBIDDEN_RE.search(line):
            hits.append((i, line.strip()[:120]))
    return hits


def test_t5_guard_has_teeth() -> None:
    """防退化：扫描器必须能检出被禁写法（给一份带毒样本自测）。"""
    poison = [
        "if result[col].isnull().any():",
        "if np.isfinite(df[f]).all():",
        "actual = str(df[col].dtype)",
        "ok = df.iloc[:, 0].isna().any()",  # 合规范式，不应被检出
    ]
    detected = [p for p in poison if _FORBIDDEN_RE.search(p)]
    assert len(detected) == 3, f"扫描器失明，仅检出 {len(detected)}/3: {detected}"
    assert poison[3] not in detected


def test_t6_scan_nonempty() -> None:
    """防空转：被扫文件必须真实存在、非空，且扫描动作确实执行。"""
    assert _GUARDED_FILES, "守卫清单不得为空"
    for p in _GUARDED_FILES:
        assert p.exists(), f"被扫文件不存在: {p}"
        assert p.stat().st_size > 1000, f"被扫文件过小，疑似路径漂移: {p}"
    # 断言现状：两文件均不应残留被禁写法
    for p in _GUARDED_FILES:
        hits = _scan(p)
        assert not hits, f"{p.name} 残留按列名的布尔歧义写法: {hits[:5]}"
