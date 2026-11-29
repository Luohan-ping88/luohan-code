"""重复列名安全的 DataFrame 列访问（O-44 单一真源）。

背景
----
pandas 中若存在**重复列名**，`df[col]` 不再返回 Series，而是退化为 DataFrame；
随后 `.isna().any()` / `.all()` 返回 Series，一旦参与 ``if`` / ``and`` / ``or``
即抛 ``ValueError: The truth value of a Series is ambiguous``。

实证（2026-10-07，O-41）：
  - ``src/core/features/engineer.py`` 副道 NaN 护栏触发该异常，致 00:03:57
    自进化整轮 FAILED 空转，且被外层记为 SUCCESS（四段式「失败 0」失真）；
  - 同一根因在 2026-10-06 07:28:48 致 ``pre_sale_prediction`` 失败，该轮 12/20（失败 8）。

本模块是 O-44（同类范式残留）的统一入口，供冷路径（AI agent 工具 / API 编排）
复用；热路径 ``engineer.py`` 采用同款按位置语义，保持口径一致。

契约
----
* **列名唯一时**：`col_as_series` 与原生 ``df[col]`` 逐位等价；`numeric_positions`
  与 ``df.select_dtypes(include=[np.number])`` 的列集合等价。
* **列名重复时**：不再抛布尔歧义异常，改为按**位置**取首次出现的列，并留痕 WARNING。
  刻意不静默——重复列本身是特征契约层面的异常信号，必须可见。

使用范式
--------
读判断：``col_as_series(df, c).isna().any()``
写回：  一律用位置语义 ``df.iloc[:, pos] = ...``，避免按标签赋值的歧义。
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from src.core.utils.logger import get_logger

_LOGGER = get_logger(__name__)

__all__ = ["col_as_series", "column_positions", "numeric_positions"]


def column_positions(df: pd.DataFrame, col: object) -> list[int]:
    """返回列名为 `col` 的**全部位置**（重复列名时长度 > 1）。

    Args:
        df: 目标数据框。
        col: 列名。

    Returns:
        位置列表；不存在时为空列表（不抛异常，便于调用方自行决定语义）。
    """
    cols = df.columns
    return [i for i, c in enumerate(cols) if c == col]


def col_as_series(df: pd.DataFrame, col: object, *, where: str = "") -> pd.Series:
    """按位置取单列，**重复列名安全**。

    列名唯一时与 ``df[col]`` 完全等价；重复时取首次出现的列并留痕 WARNING。

    Args:
        df: 目标数据框。
        col: 列名。
        where: 调用点标识，写入告警便于定位（建议传 ``模块:行`` 或函数名）。

    Returns:
        对应的 Series。

    Warns:
        ⚠️ **返回的是 iloc 位置视图，不是副本**。对它做**就地**修改
        （如 ``s.fillna(v, inplace=True)``、``s.iloc[0] = x``）在某些 dtype /
        DataFrame 布局下会**连带写回原 df**（pandas 未保证返回副本）。
        需要改动列内容时，一律用显式位置赋值：
        ``df.iloc[:, pos] = df.iloc[:, pos].fillna(v)``，
        不要依赖就地修改。只读判断（isna / isfinite / dtype）不受影响。

    Raises:
        KeyError: 列名不存在。
    """
    positions = column_positions(df, col)
    if not positions:
        raise KeyError(col)
    if len(positions) > 1:
        _LOGGER.warning(
            "[O-44] 重复列名 %r 共 %d 处，按位置取首次出现(位置 %d)%s；"
            "重复列违反特征契约，请排查上游生成源",
            col,
            len(positions),
            positions[0],
            f" @{where}" if where else "",
        )
    return df.iloc[:, positions[0]]


def numeric_positions(df: pd.DataFrame) -> np.ndarray:
    """与 ``df.select_dtypes(include=[np.number])`` 等价的列**位置**数组。

    口径实测（pandas 2.3.3）：含 int/float/nullable 数值/complex/**timedelta64**，
    不含 bool、datetime64、object、category、string。

    Args:
        df: 目标数据框。

    Returns:
        int 位置数组（升序，可直接用于 ``df.iloc[:, pos]``）。
    """
    mask = [
        (pd.api.types.is_numeric_dtype(t) or pd.api.types.is_timedelta64_dtype(t))
        and not pd.api.types.is_bool_dtype(t)
        for t in df.dtypes
    ]
    return np.flatnonzero(np.array(mask, dtype=bool))
