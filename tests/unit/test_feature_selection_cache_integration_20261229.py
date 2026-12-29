"""``_select_features`` 的 RFE 结果缓存集成测试（P1·2026-12-29 eve）。

用**替身 analyzer** 记账，不用真 sklearn，故本文件 <1 s：
1. 首次调用 5 个位置各算一次；第二次调用全部命中，analyzer 不再被调用；
2. 命中/重算两条路径产出**逐列相同**的列顺序（排序语义不能因缓存改变）；
3. 数据取值变化 ⇒ 键变化 ⇒ 必须重算（不能返回陈旧选择）；
4. ``PL5_SELECTION_CACHE=0`` ⇒ 每次重算。
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from src.core.features.engineer import FeatureEngineer

POSITIONS = ("wan", "qian", "bai", "shi", "ge")


class _StubAnalyzer:
    """替身：返回可预测、与位置相关的列名，并记录调用次数。"""

    def __init__(self):
        self.calls: list[str] = []

    def rfe_feature_selection(self, X, y, n_features):
        self.calls.append(str(y.name))
        cols = [c for c in X.columns if c.startswith("c") and "_" not in c]
        idx = POSITIONS.index(str(y.name))
        # 每个位置取互不重叠的 5 列；**故意逆序**返回，以检验合并/截断顺序未被缓存改变
        return list(reversed(cols[idx * 5:(idx + 1) * 5]))


def _frame(rows: int = 40, cols: int = 30, seed: int = 0) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    df = pd.DataFrame(
        rng.normal(size=(rows, cols)).astype("float64"),
        columns=[f"c{i}" for i in range(cols)],
    )
    df.insert(0, "period", np.arange(2000000, 2000000 + rows))
    df.insert(1, "full_number", [f"{i:05d}" for i in range(rows)])
    for p in POSITIONS:
        df[p] = rng.integers(0, 10, size=rows)
    return df


def _engineer() -> tuple[FeatureEngineer, _StubAnalyzer]:
    eng = FeatureEngineer(enable_parallel=False)
    stub = _StubAnalyzer()
    eng.importance_analyzer = stub
    return eng, stub


@pytest.fixture(autouse=True)
def _isolated_cache(tmp_path, monkeypatch):
    monkeypatch.setenv("PL5_SELECTION_CACHE", "1")
    monkeypatch.setenv("PL5_SELECTION_CACHE_DIR", str(tmp_path / "sel"))
    from src.core.features import selection_cache as sc

    monkeypatch.setattr(sc, "_SHARED", None, raising=False)
    yield
    monkeypatch.setattr(sc, "_SHARED", None, raising=False)


def test_second_call_hits_cache_and_skips_analyzer():
    df = _frame()
    eng, stub = _engineer()
    out1 = eng._select_features(df, 25, "rfe")
    assert sorted(stub.calls) == sorted(POSITIONS)

    eng2, stub2 = _engineer()  # 新实例 => 无进程内特征缓存，只能靠磁盘缓存
    out2 = eng2._select_features(df, 25, "rfe")
    assert stub2.calls == []  # 全部命中
    assert list(out1.columns) == list(out2.columns)


def test_cached_output_preserves_column_order():
    df = _frame()
    eng, _ = _engineer()
    out1 = eng._select_features(df, 25, "rfe")
    eng2, _ = _engineer()
    out2 = eng2._select_features(df, 25, "rfe")
    assert list(out1.columns) == list(out2.columns)
    # 去重 + [:n_features] 截断语义不变：n_features=25 -> 5 位置 × 5 列 = 25，无截断
    assert len([c for c in out1.columns if c not in
                ("period", "full_number", "wan", "qian", "bai", "shi", "ge")]) == 25


def test_value_change_invalidates_cache():
    df = _frame(seed=1)
    eng, stub = _engineer()
    eng._select_features(df, 25, "rfe")
    assert len(stub.calls) == 5

    df2 = df.copy()
    df2.iloc[3, 5] = df2.iloc[3, 5] + 1.0  # 改一个特征取值
    eng2, stub2 = _engineer()
    eng2._select_features(df2, 25, "rfe")
    assert len(stub2.calls) == 5  # 必须重算，不能命中


def test_disable_env_forces_recompute():
    df = _frame()
    eng, stub = _engineer()
    eng._select_features(df, 25, "rfe")
    assert len(stub.calls) == 5

    import os

    os.environ["PL5_SELECTION_CACHE"] = "0"
    try:
        eng2, stub2 = _engineer()
        eng2._select_features(df, 25, "rfe")
        assert len(stub2.calls) == 5
    finally:
        os.environ["PL5_SELECTION_CACHE"] = "1"


def test_partial_hit_only_computes_missing_positions():
    df = _frame()
    eng, stub = _engineer()
    eng._select_features(df, 25, "rfe")
    assert len(stub.calls) == 5

    # 改数据后再跑一次 => 全 miss；但把缓存目录保留一份再删一个位置的文件
    from src.core.features import selection_cache as sc

    cache = sc.get_selection_cache()
    files = sorted(cache.root.glob("*.json"))
    assert len(files) == 5
    files[0].unlink()

    eng2, stub2 = _engineer()
    eng2._select_features(df, 25, "rfe")
    assert len(stub2.calls) == 1  # 只有被删的那一个位置重算
