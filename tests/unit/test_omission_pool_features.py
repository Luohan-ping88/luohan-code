"""R8 遗漏特征候选池单测（对照验证报告 2026-10-05 整改项 R8）。

15 列（5 位置 × 当前/平均/最大遗漏）；契约外候选列，零生产契约影响；
全部后向滚动统计 → 前缀不变性必须成立。
"""

import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from src.core.features.engineer import (  # noqa: E402
    POSITIONS,
    FeatureEngineer,
)

OMISSION_COLS = [f"{p}_{s}" for p in POSITIONS for s in (
    "omission_cur", "omission_mean100", "omission_max100")]


def _make_df(n: int = 260, seed: int = 42) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    return pd.DataFrame(
        {p: rng.integers(0, 10, n) for p in POSITIONS},
        index=pd.RangeIndex(n),
    )


@pytest.fixture(scope="module")
def engineer() -> FeatureEngineer:
    return FeatureEngineer(use_config=True)


class TestOmissionPoolFeatures:
    def test_produces_15_columns(self, engineer):
        df = _make_df()
        out = engineer._add_omission_pool_features(df)
        for c in OMISSION_COLS:
            assert c in out.columns, f"缺列 {c}"
        assert out.shape[1] == df.shape[1] + 15

    def test_idempotent(self, engineer):
        df = _make_df()
        out1 = engineer._add_omission_pool_features(df)
        out2 = engineer._add_omission_pool_features(out1)
        assert out2.shape[1] == out1.shape[1], "重复调用不得重复追加"

    def test_current_omission_values(self, engineer):
        """手算对照: 数字序列 [3,3,7] → 当前遗漏 [0,0,2]（首次出现记行序）。"""
        df = pd.DataFrame({"wan": [3, 3, 7]}, index=pd.RangeIndex(3))
        for p in POSITIONS[1:]:
            df[p] = 0
        out = engineer._add_omission_pool_features(df)
        assert list(out["wan_omission_cur"]) == [0.0, 0.0, 2.0]

    def test_mean_max_window_semantics(self, engineer):
        """max ≥ mean ≥ cur 不必然，但 max ≥ mean 恒成立（同窗极值 vs 均值）。"""
        df = _make_df(260)
        out = engineer._add_omission_pool_features(df)
        m = out["wan_omission_mean100"].dropna()
        mx = out["wan_omission_max100"].dropna()
        assert (mx.values >= m.values - 1e-9).all()
        assert len(m) == 260 - 19, "min_periods=20 → 前 19 行 NaN"

    def test_prefix_invariance(self, engineer):
        """前缀不变性：截断未来行不改变历史行特征值（防前视偏差铁律）。"""
        df = _make_df(260, seed=7)
        full = engineer._add_omission_pool_features(df)
        cut = engineer._add_omission_pool_features(df.iloc[:150].copy())
        for c in OMISSION_COLS:
            a = full[c].iloc[:150].to_numpy(dtype=float)
            b = cut[c].to_numpy(dtype=float)
            a, b = np.nan_to_num(a, nan=-1.0), np.nan_to_num(b, nan=-1.0)
            assert np.allclose(a, b), f"前缀不变性被破坏: {c}"

    def test_no_contract_touch(self, engineer):
        """零生产影响护栏：契约 171 列不含任何 omission 列（契约外候选池）。"""
        import pickle

        p = Path(__file__).resolve().parents[2] / "models" / "enhanced_predictor_v10.pkl"
        if not p.exists():
            pytest.skip("契约 pkl 不存在，跳过")
        d = pickle.load(open(p, "rb"))
        fc = d.get("feature_cols") or []
        assert len(fc) == 171, "契约列数不得变化"
        assert not [c for c in fc if "omission" in c], "契约不得含 omission 候选列"
