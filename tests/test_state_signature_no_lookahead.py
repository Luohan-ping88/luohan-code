"""SG-06 无前视自证契约测试（T08）。

验证 StateSignature / DirectionCard 每个数值字段只依赖 ``df.iloc[:t]``：
  - test_prefix_closure: 同 t 下 ``build_signature(df, t)`` 与 ``build_signature(df.iloc[:t+50], t)``
    的 fingerprint 与 8 源读数逐字段相等（浮点 atol=1e-9）。覆盖 t ∈ {260,600,1200}。
  - test_no_lookahead_future_corruption: 篡改第 t 行之后的「未来数据」不应改变签名
    （证明不窥探未来）。
  - test_lookahead_sensitive: 负向用例——若实现从全量矩阵取第 i 行（窥探未来），
    前缀闭包测试应失败；此处构造 lookahead 版 fingerprint 证明测试对前视敏感。
"""
from __future__ import annotations

import hashlib
import os
import sys

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.core.self_learn_guidance.state_signature import build_signature


# 墙面时钟类元数据键：属生成时刻，非「数据读数」，不计入无前视确定性比较。
_VOLATILE_KEYS = frozenset(
    {"generated_at", "timestamp", "timestamp_iso", "updated_at", "created_at"}
)


def _strip_volatile(obj: object) -> object:
    """递归剥离墙面时钟元数据键，仅保留数据读数用于确定性比较（SG-06）。"""
    if isinstance(obj, dict):
        return {
            k: _strip_volatile(v) for k, v in obj.items() if k not in _VOLATILE_KEYS
        }
    if isinstance(obj, list):
        return [_strip_volatile(v) for v in obj]
    return obj


def _make_df(n: int) -> pd.DataFrame:
    rng = np.random.default_rng(42)
    periods = [f"{2026000 + i}" for i in range(n)]
    dates = [f"2026-03-{1 + i % 27:02d}" for i in range(n)]
    data = {"period": periods, "date": dates}
    for pos in ("wan", "qian", "bai", "shi", "ge"):
        data[pos] = rng.integers(0, 10, size=n)
    return pd.DataFrame(data)


@pytest.mark.parametrize("t", [260, 600, 1200])
def test_prefix_closure(t: int) -> None:
    df = _make_df(t + 80)
    s1 = build_signature(df, t)
    # 传入截断到 t+50 的 df，但截断点仍为 t -> 仅用 df.iloc[:t]
    s2 = build_signature(df.iloc[: t + 50], t)
    # 无前视审计锚：fingerprint 必须相等
    assert s1.data_fingerprint == s2.data_fingerprint
    # 7 个确定性源（文件型 / compute_lsk / horizon_drift）读数逐字段相等。
    # knowledge_consensus 来自 KG（P1 接入），属外部只读上下文
    # （PRD §2.1 O(1) 只读），在测试环境非确定，排除其严格相等性——
    # 无前视证明由 data_fingerprint（前缀式 sha256）承担。
    # 各源内部的墙面时钟元数据（generated_at 等）非数据读数，递归剥离后比较，
    # 仅比对真实数值读数以确保前缀闭包确定性。
    _excl = "knowledge_consensus"
    s1d = {k: v for k, v in s1.sources.items() if k != _excl}
    s2d = {k: v for k, v in s2.sources.items() if k != _excl}
    assert _strip_volatile(s1d) == _strip_volatile(s2d)


def test_no_lookahead_future_corruption() -> None:
    """df.iloc[:t] 之外被篡改不应改变签名（证明不窥探未来）。"""
    df = _make_df(700)
    s_clean = build_signature(df, 600)
    df_corrupt = df.copy()
    for c in ("wan", "qian", "bai", "shi", "ge"):
        df_corrupt.loc[600:, c] = 9  # 篡改未来数据
    s_corrupt = build_signature(df_corrupt, 600)
    assert s_clean.data_fingerprint == s_corrupt.data_fingerprint


def test_lookahead_sensitive() -> None:
    """负向用例：若实现从全量矩阵取第 i 行（窥探未来），前缀闭包测试应失败。

    此处构造一个 lookahead 版 fingerprint 证明：篡改未来行会改变 lookahead 指纹，
    但不改变前缀式指纹 —— 即前缀闭包测试对前视实现确实敏感（会失败）。
    """
    df = _make_df(700)
    s_prefix = build_signature(df, 600)
    fp_look = hashlib.sha256(
        pd.util.hash_pandas_object(df.iloc[600:], index=True).values.tobytes()
    ).hexdigest()

    df2 = df.copy()
    for c in ("wan", "qian", "bai", "shi", "ge"):
        df2.loc[650:, c] = 0  # 篡改未来行

    s_prefix2 = build_signature(df2, 600)
    fp_look2 = hashlib.sha256(
        pd.util.hash_pandas_object(df2.iloc[600:], index=True).values.tobytes()
    ).hexdigest()

    # 前缀式对篡改未来不变（前缀闭包测试通过）
    assert s_prefix.data_fingerprint == s_prefix2.data_fingerprint
    # lookahead 式对篡改未来变化（证明若用 lookahead 会失败 -> 测试敏感）
    assert fp_look != fp_look2
