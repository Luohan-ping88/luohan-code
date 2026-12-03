#!/usr/bin/env python3
"""cross_period_state 特征组单元测试 (客户建议 V-cps)

验证:
  - 辅助函数(遗漏/滚动条件概率/滚动波动)正确性
  - 特征组方法不崩溃、列名规范、数量符合预期、非全 NaN
  - 默认关闭(DEFAULT_CONFIG.enabled=False)
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import numpy as np
import pandas as pd
import pytest

from src.core.features.engineer import (
    FeatureEngineerV9,
    _rolling_cond_prob,
    _rolling_mode_first_seen,
    _rolling_mode_smallest,
    _rolling_std_safe,
    _vectorized_omission,
    _vectorized_rolling_polyfit_trend,
)


def _make_df(n: int = 80, seed: int = 7) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    cols = {p: rng.integers(0, 10, size=n) for p in ["wan", "qian", "bai", "shi", "ge"]}
    return pd.DataFrame(cols)


def test_omission_helper():
    s = pd.Series([9, 2, 8, 8, 2])
    out = _vectorized_omission(s)
    # 9:首现→0; 2:首现→1; 8:首现→2; 8:距上次(2)→0; 2:距上次(1)→2
    assert out.tolist() == [0.0, 1.0, 2.0, 0.0, 2.0], out.tolist()


def test_rolling_cond_prob():
    target = pd.Series([1.0, 0.0, 1.0, 1.0, 0.0])
    cond = pd.Series([1.0, 1.0, 0.0, 1.0, 0.0])
    p = _rolling_cond_prob(target, cond, 1.0, 1.0, window=5)
    # 当 cond==1 的位置: idx0(1, target1), idx1(1, target0), idx3(1, target1)
    # P(target==1 | cond==1) 全局 = 2/3
    assert abs(p.dropna().iloc[-1] - 2 / 3) < 1e-9


def test_rolling_std_safe():
    s = pd.Series([0.5, 0.5, 0.5, 0.9, 0.1])
    out = _rolling_std_safe(s, window=3)
    assert out.dropna().iloc[-1] > 0.0


def test_feature_group_default_off():
    FeatureEngineerV9(use_config=False).config
    # use_config=False -> config is None；改为加载默认配置校验
    from src.core.features.engineer import FeatureConfig

    assert FeatureConfig.DEFAULT_CONFIG["cross_period_state"]["enabled"] is False


def test_feature_group_columns():
    fe = FeatureEngineerV9(use_config=False, enable_parallel=False)
    df = _make_df(80)
    out = fe._add_cross_period_state_features(df)
    new_cols = [c for c in out.columns if c not in df.columns]
    # 5位置×4lag×9 + 20跨位置对×4lag×3 = 180 + 240 = 420
    assert len(new_cols) == 420, f"got {len(new_cols)}"

    # 列名规范
    assert any(c.startswith("wan_oe_trans_odd_given_odd_lag1") for c in new_cols)
    assert any(c.startswith("xpos_wan_to_qian_num_repeat_prob_lag1") for c in new_cols)

    # 非全 NaN(滚动序列仅在头部有 NaN)
    sample = out["wan_oe_trans_odd_given_odd_lag1"]
    assert sample.notna().sum() > len(df) * 0.5
    # 取值应在 [0,1] 概率区间
    finite = sample.dropna()
    assert finite.min() >= 0.0 and finite.max() <= 1.0


def test_feature_group_dispatch_registered():
    fe = FeatureEngineerV9(use_config=False, enable_parallel=False)
    # 通过 _compute_feature_group 校验 dispatch 含 cross_period_state
    partial = fe._compute_feature_group(_make_df(80), "cross_period_state")
    new_cols = [c for c in partial.columns if c not in ["wan", "qian", "bai", "shi", "ge"]]
    assert len(new_cols) == 420


def test_rolling_mode_helpers_match_pandas():
    """滚动众数向量化实现必须与 pandas 原语逐值一致（含并列分支）。"""
    s = pd.Series([9, 2, 8, 8, 2, 0, 9, 9, 0, 1, 1, 2, 3, 3, 3, 4])
    for window in (1, 3, 5, 10):
        legacy_small = pd.Series(
            [
                (w.mode().iloc[0] if not w.mode().empty else 0)
                for w in (s.iloc[max(0, i - window + 1) : i + 1] for i in range(len(s)))
            ],
            index=s.index,
        )
        legacy_first = s.rolling(window=window, min_periods=1).apply(
            lambda x: x.value_counts().idxmax(), raw=False
        )
        assert _rolling_mode_smallest(s, window).equals(legacy_small)
        assert np.allclose(
            _rolling_mode_first_seen(s, window).to_numpy(),
            legacy_first.to_numpy(),
            equal_nan=True,
        )


def test_rolling_polyfit_trend_matches_naive():
    """O(n) 前缀和斜率必须与逐窗 OLS 一致（NaN 窗口保持 NaN）。"""
    rng = np.random.default_rng(11)
    s = pd.Series(rng.integers(0, 10, size=120).astype(float))
    s.iloc[30:33] = np.nan
    for window in (5, 10):
        x = np.arange(window, dtype=float)
        x_mean = x.mean()
        x_ss = ((x - x_mean) ** 2).sum()
        expected = np.full(len(s), np.nan)
        for i in range(window - 1, len(s)):
            y = s.iloc[i - window + 1 : i + 1].to_numpy()
            expected[i] = ((x - x_mean) * (y - y.mean())).sum() / x_ss
        got = _vectorized_rolling_polyfit_trend(s, window).to_numpy()
        assert np.allclose(got, expected, equal_nan=True, atol=1e-12)


def test_entropy_features_match_naive():
    """熵特征向量化（独热+前缀和）必须与逐窗 bincount 逐值一致，含零方差列。"""
    df = _make_df(60, seed=13)
    df["ge"] = 3  # 零方差列：probs 恒为 {1/1}
    fe = FeatureEngineerV9(use_config=False, enable_parallel=False)
    out = fe._add_entropy_features(df)

    for pos in ["wan", "qian", "bai", "shi", "ge"]:
        values = df[pos].values.astype(np.int32)
        for window in (10, 20, 30):
            if len(df) < window:
                continue
            expected = np.full(len(df), np.nan)
            for i in range(window - 1, len(df)):
                counts = np.bincount(values[i - window + 1 : i + 1], minlength=10)
                probs = counts[counts > 0] / window
                expected[i] = -np.sum(probs * np.log2(probs + 1e-10))
            expected[: window - 1] = expected[window - 1]
            got = out[f"{pos}_entropy_{window}"].to_numpy()
            assert np.allclose(got, expected, atol=1e-12), (pos, window)


def test_causal_cross_correlation_matches_naive():
    """因果互相关（滚动相关）必须与逐窗 np.corrcoef 一致，含零方差 → 0.0 分支。"""
    df = _make_df(60, seed=17)
    df["ge"] = 5  # 零方差列：与原实现 std==0 -> 0.0 对齐
    fe = FeatureEngineerV9(use_config=False, enable_parallel=False)
    out = fe._add_cross_correlation_features_causal(df)

    positions = ["wan", "qian", "bai", "shi", "ge"]
    for i, pos1 in enumerate(positions):
        for pos2 in positions[i + 1 :]:
            a = df[pos1].values.astype(float)
            b = df[pos2].values.astype(float)
            expected = np.zeros(len(df), dtype=float)
            for j in range(19, len(df)):
                sa = a[j - 19 : j + 1]
                sb = b[j - 19 : j + 1]
                if sa.std() == 0 or sb.std() == 0:
                    c = np.nan
                else:
                    c = np.corrcoef(sa, sb)[0, 1]
                expected[j] = c if not np.isnan(c) else 0.0
            got = out[f"corr_{pos1}_{pos2}"].to_numpy()
            assert np.allclose(got, expected, atol=1e-12), (pos1, pos2)


def test_pl5_specific_scalar_windows_match_naive():
    """pl5_specific 三个历史逐行循环（李雅普诺夫/柯尔莫哥洛夫/趋势斜率）向量化后逐值一致。"""
    import zlib

    from src.core.features import _feature_utils as fu

    df = _make_df(80, seed=29)
    df["ge"] = 4  # 常量列边界
    for pos in ("wan", "ge"):
        s = df[pos]

        naive_lyap = []
        naive_kolm = []
        naive_slope = []
        for i in range(len(s)):
            if i < 10:
                naive_lyap.append(0.0)
                naive_slope.append(0.0)
            else:
                naive_lyap.append(float(np.mean(np.abs(np.diff(s.iloc[i - 10 : i].values)))))
                naive_slope.append(np.polyfit(np.arange(10), s.iloc[i - 10 : i].values, 1)[0])
            if i < 5:
                naive_kolm.append(0.0)
            else:
                data = "".join(map(str, s.iloc[i - 5 : i].values))
                naive_kolm.append(len(zlib.compress(data.encode())) / len(data))

        assert np.allclose(fu._rolling_mean_abs_diff(s), naive_lyap, atol=1e-12), pos
        assert np.allclose(fu._kolmogorov_complexity_approx(s), naive_kolm, atol=1e-12), pos
        assert np.allclose(fu._rolling_trend_slope(s), naive_slope, atol=1e-12), pos

    # 短序列：n<window 全 0，且不抛错
    short = df.head(4)
    assert np.all(fu._rolling_mean_abs_diff(short["wan"]) == 0)
    assert np.all(fu._rolling_trend_slope(short["wan"]) == 0)
    assert np.all(fu._kolmogorov_complexity_approx(short["wan"]) == 0)


def test_centroid_block4_matches_naive():
    """质心 block4：两两相关只算一次 + 同步移动向量化，必须与旧朴素实现逐值一致。

    旧实现把 10 对质心相关各算两遍（单对列 + 整体均值各一遍），并用
    ``apply(axis=1)`` 逐行判断同步移动；重构后必须输出完全相同。
    """
    positions = ["wan", "qian", "bai", "shi", "ge"]
    df = _make_df(120, seed=31)
    fe = FeatureEngineerV9(use_config=False, enable_parallel=False)
    out = fe._add_centroid_features(df)

    cfg = fe.config.config.get("centroid", {}) if fe.config else {}
    correlation_windows = cfg.get("correlation_windows", [10, 20])

    def _tail(s):
        # 与方法尾部完全一致：inf→nan→0
        return s.replace([np.inf, -np.inf], np.nan).fillna(0)

    for window in correlation_windows:
        centroids = {p: df[p].rolling(window=window, min_periods=3).mean() for p in positions}

        # 朴素：每对相关算两遍
        pair_corrs = {}
        all_corr_values = []
        for i, p1 in enumerate(positions):
            for j, p2 in enumerate(positions):
                if i < j:
                    c = centroids[p1].rolling(window=window, min_periods=5).corr(centroids[p2])
                    pair_corrs[(p1, p2)] = c
                    all_corr_values.append(c)
        for (p1, p2), c in pair_corrs.items():
            got = out[f"cntrd_corr_{p1}_{p2}_{window}"].to_numpy(dtype=float)
            assert np.allclose(
                got, _tail(c).to_numpy(dtype=float), equal_nan=True
            ), (p1, p2, window)
        if all_corr_values:
            mean_corr = sum(all_corr_values) / len(all_corr_values)
            got = out[f"cntrd_all_corr_mean_{window}"].to_numpy(dtype=float)
            assert np.allclose(got, _tail(mean_corr).to_numpy(dtype=float), equal_nan=True), window

        # 朴素：逐行 apply 同步移动
        changes = pd.DataFrame({p: centroids[p].diff() for p in positions})
        naive_sync = changes.apply(
            lambda x: (x > 0).all() or (x < 0).all(), axis=1
        ).astype(int)
        got = out[f"cntrd_all_sync_{window}"].to_numpy(dtype=int)
        assert np.array_equal(got, naive_sync.to_numpy(dtype=int)), window


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-v"]))
