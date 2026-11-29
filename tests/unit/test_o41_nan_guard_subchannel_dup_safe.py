"""O-41 回归锁：engineer.py「NaN 护栏·副道」重复列名安全（2026-10-07）。

背景（生产实证 2026-10-07 00:03:57）：
    src/core/features/engineer.py 副道原实现
        `_num2[c].isna().any() and not _num2[c].isna().all()`
    在**重复列名**下 `_num2[c]` 退化为 DataFrame → `.isna().any()` 返回 Series
    → `and` 触发 ValueError("The truth value of a Series is ambiguous")，
    异常上抛令 extract_all_features 整体失败。后果链：
        integration.load_model_and_data() 捕获 → feature_cols=[]
        → run_self_evolution() 标记 FAILED → 自进化整轮空转
        → 但 task_self_evolve 恒 return True → 外层记 SUCCESS / 四段式「失败 0」。

同文件主道 NaN 护栏已于 2026-09-03 改为按位置范式，副道未同步 → 同病灶第二处。

本锁的三件套（对照 O-37 范式）：
    T1 缺陷存在性（防"修了但没修"）：旧实现在重名列下必崩，新实现不崩
    T2 行为正确性：重名列下按位置填充，全 NaN 列保留可见
    T3 等价性：唯一列名下新旧实现逐位等价（生产契约路径零影响）
    T4 防空转：生产源码块必须能被定位到且真的被执行（定位失败即 fail）

零 I/O：不读真实数据、不写文件、不加载模型。
"""

from __future__ import annotations

import sys
import textwrap
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))

ENGINEER = ROOT / "src" / "core" / "features" / "engineer.py"

_START = "# ===== 【健壮性护栏】全局 NaN 收尾清洗(副道) ====="
_END = "self.cache.put(cache_key, result_df)"


def _extract_subchannel_block() -> str:
    """从生产源码中定位副道代码块（结构性推导，禁硬编码行号）。"""
    src = ENGINEER.read_text(encoding="utf-8")
    i = src.find(_START)
    assert i >= 0, f"未定位到副道起始标记: {_START!r}"
    j = src.find(_END, i)
    assert j > i, f"未定位到副道结束标记: {_END!r}"
    lines = src[i:j].splitlines()
    # 首行（起始标记）本身无缩进，会让 dedent 公共前缀退化为 0，必须先剔除
    return textwrap.dedent("\n".join(lines[1:]))


def _code_only(block: str) -> str:
    """剔除注释行，供"防退化"断言只审查真实代码。"""
    return "\n".join(
        ln for ln in block.splitlines() if ln.strip() and not ln.strip().startswith("#")
    )


def _run_prod_block(df: pd.DataFrame) -> pd.DataFrame:
    """执行生产源码副道片段（去缩进后 exec），返回处理后的 DataFrame。"""
    block = _extract_subchannel_block()
    ns = {"np": np, "pd": pd, "result_df": df.copy(), "logger": _NullLogger()}
    exec(compile(block, "<engineer.py:NaN副道>", "exec"), ns)
    return ns["result_df"]


class _NullLogger:
    """吸收打点，避免污染生产 system.log。"""

    def info(self, *a, **k) -> None:
        return None

    def warning(self, *a, **k) -> None:
        return None

    def debug(self, *a, **k) -> None:
        return None

    def error(self, *a, **k) -> None:
        return None


def _old_subchannel(df: pd.DataFrame) -> pd.DataFrame:
    """修复前的实现：按列名取值，遇重名列崩溃。"""
    out = df.copy()
    _num2 = out.select_dtypes(include=[np.number])
    if _num2.isna().any().any():
        _part2 = [
            c for c in _num2.columns if _num2[c].isna().any() and not _num2[c].isna().all()
        ]
        if _part2:
            out[_part2] = out[_part2].fillna(0)
    return out


def _dup_frame() -> pd.DataFrame:
    """构造含重名数值列的宽表：a 出现两次（一次部分 NaN），allnan 全 NaN。"""
    n = 6
    a1 = np.array([1.0, np.nan, 3.0, 4.0, 5.0, 6.0])
    a2 = np.array([1.5, 2.5, np.nan, 4.5, 5.5, 6.5])
    allnan = np.full(n, np.nan)
    b = np.array([1.0, 2.0, 3.0, 4.0, 5.0, 6.0])
    left = pd.DataFrame({"a": a1, "allnan": allnan})
    right = pd.DataFrame({"a": a2, "b": b, "txt": ["x"] * n})
    return pd.concat([left, right], axis=1)


def _uniq_frame() -> pd.DataFrame:
    n = 6
    return pd.DataFrame(
        {
            "a": np.array([1.0, np.nan, 3.0, 4.0, 5.0, 6.0]),
            "allnan": np.full(n, np.nan),
            "b": np.array([1.0, 2.0, 3.0, 4.0, 5.0, 6.0]),
            "txt": ["x"] * n,
        }
    )


def test_t1_old_impl_crashes_on_duplicate_columns() -> None:
    """T1 缺陷存在性：旧实现在重名列下必抛 ValueError。"""
    df = _dup_frame()
    assert int(df.columns.duplicated().sum()) == 1, "构造前提：a 必须重名"
    with pytest.raises(ValueError, match="ambiguous"):
        _old_subchannel(df)


def test_t2_new_impl_dup_safe_and_keeps_allnan_visible() -> None:
    """T2 重名列下：不抛异常、部分 NaN 填 0、全 NaN 列保留可见。"""
    df = _dup_frame()
    out = _run_prod_block(df)  # 不应抛异常
    cols = list(out.columns)
    a_pos = [i for i, c in enumerate(cols) if c == "a"]
    assert len(a_pos) == 2, "重名列结构应保持"
    for i in a_pos:
        assert not out.iloc[:, i].isna().any(), f"第 {i} 个 a 列应被填 0"
    an = cols.index("allnan")
    assert out.iloc[:, an].isna().all(), "全 NaN 列按设计保留可见，不得填 0"
    bb = cols.index("b")
    assert not out.iloc[:, bb].isna().any()


def test_t3_equivalent_to_old_when_columns_unique() -> None:
    """T3 唯一列名下：新旧实现逐位等价（生产契约路径零影响）。"""
    df = _uniq_frame()
    old = _old_subchannel(df)
    new = _run_prod_block(df)
    pd.testing.assert_frame_equal(new, old)


def test_t5_timedelta_dtype_parity_with_old_select_dtypes() -> None:
    """T5 dtype 口径等价：旧实现 select_dtypes(include=[np.number]) 含 timedelta64
    且不含 bool（pandas 2.3.3 实测）；新谓词必须与之逐列一致，否则等价性有缺口。"""
    df = pd.DataFrame(
        {
            "i": [1, 2, 3],
            "f": [1.0, np.nan, 3.0],
            "b": [True, False, True],
            "td": pd.to_timedelta([1, np.nan, 3], unit="d"),
            "s": ["a", "b", "c"],
        }
    )
    old = _old_subchannel(df)
    new = _run_prod_block(df)
    pd.testing.assert_frame_equal(new, old)
    # 语义锚点：timedelta 的 NaN 被填（与旧口径同），bool 列不参与
    assert not new["td"].isna().any(), "timedelta64 须与旧 select_dtypes 口径一致被处理"


def test_t4_guard_has_teeth_block_is_live() -> None:
    """T4 防空转：副道块可定位、非空、且确实含按位置写回（iloc）。"""
    block = _extract_subchannel_block()
    code = _code_only(block)
    assert len(block.strip()) > 200, "副道块不应为空（防定位退化）"
    assert len(code.strip()) > 100, "副道代码行不应为空（防注释膨胀冒充实现）"
    assert "iloc" in code, "副道必须走按位置写回（防退化回按列名）"
    assert ".isna().any() and not" not in code, "不得回退到按列名的布尔歧义写法"
    # 真实执行一遍，确认块可执行（防语法/名称漂移）
    _run_prod_block(_uniq_frame())
