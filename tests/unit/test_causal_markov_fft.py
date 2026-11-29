# -*- coding: utf-8 -*-
"""【2026-09-27 批次A】markov_entropy / fft 因果路径回归（前视修复）。

设计：docs/DESIGN_前视特征修复_markov_fft_20260927.md
开关：env PL5_CAUSAL_MARKOV_FFT / engineer.CAUSAL_MARKOV_FFT_DEFAULT
默认 OFF = 旧行为逐位不变（bit-level 零变更铁律）。

核心断言：
1. OFF（默认）时不改变任何生产行为（列集合与旧逻辑一致）；
2. ON 时最后一行数值与 OFF 一致（因果矩阵在第 n-1 行已含全部转移对 /
   滚动窗在末行即末尾窗）——「预测期口径不变」的关键保证；
3. ON 时具备前缀不变性（截断重算 == 全量取前缀，旧行为正是这里 FAIL）；
4. ON 时 fft 逐行不同（旧行为整列同值）。
"""
import numpy as np
import pandas as pd
import pytest

import src.core.features.engineer as eng_mod
from src.core.features.engineer import FeatureEngineerV9

POS = "wan"


@pytest.fixture()
def tiny_df():
    """120 行合成数据（可复现），覆盖 5 位置列。"""
    rng = np.random.default_rng(42)
    n = 120
    data = {}
    for pos in ("wan", "qian", "bai", "shi", "ge"):
        data[pos] = rng.integers(0, 10, n)
    return pd.DataFrame(data)


def _markov_col(df):
    eng = FeatureEngineerV9(use_config=False)
    return eng._add_markov_features(df.copy())[f"{POS}_markov_entropy"].values


def _fft_cols(df):
    eng = FeatureEngineerV9(use_config=False)
    out = eng._add_fourier_features(df.copy())
    cols = [c for c in out.columns if c.startswith(f"{POS}_fft_")]
    return out[cols]


def test_off_by_default_is_legacy(monkeypatch, tiny_df):
    """开关默认 OFF：不设 env、不改 DEFAULT 时走旧路径——fft 整列同值（旧行为特征）。"""
    monkeypatch.setattr(eng_mod, "CAUSAL_MARKOV_FFT", False)
    cols = _fft_cols(tiny_df)
    assert cols.shape[1] == 6
    # 旧行为：末尾 20 期 FFT 标量广播 → 每列全列同值
    for c in cols:
        assert cols[c].nunique() == 1, f"OFF 时 {c} 应为整列同值（旧行为）"


def test_causal_last_row_matches_legacy(monkeypatch, tiny_df):
    """ON 时最后一行 == OFF 的广播值：预测期口径不变的关键保证。"""
    monkeypatch.setattr(eng_mod, "CAUSAL_MARKOV_FFT", False)
    legacy_markov = _markov_col(tiny_df)
    legacy_fft = _fft_cols(tiny_df)

    monkeypatch.setattr(eng_mod, "CAUSAL_MARKOV_FFT", True)
    causal_markov = _markov_col(tiny_df)
    causal_fft = _fft_cols(tiny_df)

    assert causal_markov[-1] == pytest.approx(legacy_markov[-1])
    for c in legacy_fft.columns:
        assert causal_fft[c].iloc[-1] == pytest.approx(legacy_fft[c].iloc[-1])


def test_causal_markov_prefix_invariance(monkeypatch, tiny_df):
    """ON 时 markov 前缀不变：截断 k 重算 == 全量取前 k 行（旧路径正是在此 FAIL）。"""
    monkeypatch.setattr(eng_mod, "CAUSAL_MARKOV_FFT", True)
    full = _markov_col(tiny_df)
    k = 80
    part = _markov_col(tiny_df.iloc[:k].reset_index(drop=True))
    np.testing.assert_allclose(part, full[:k], rtol=0, atol=0)


def test_causal_fft_prefix_invariance(monkeypatch, tiny_df):
    """ON 时 fft 前缀不变。"""
    monkeypatch.setattr(eng_mod, "CAUSAL_MARKOV_FFT", True)
    full = _fft_cols(tiny_df)
    k = 80
    part = _fft_cols(tiny_df.iloc[:k].reset_index(drop=True))
    for c in full.columns:
        np.testing.assert_allclose(part[c].values, full[c].values[:k], rtol=0, atol=0)


def test_causal_fft_rows_vary(monkeypatch, tiny_df):
    """ON 时 fft 逐行不同（行间区分度恢复；末行前窗口随行滑动）。"""
    monkeypatch.setattr(eng_mod, "CAUSAL_MARKOV_FFT", True)
    cols = _fft_cols(tiny_df)
    c = f"{POS}_fft_real_0"
    # 前 19 行为 0（无完整窗），第 20 行起应有非零且逐行变化
    tail = cols[c].values[19:]
    assert np.any(tail != 0.0)
    assert np.std(np.diff(tail)) > 0


def test_causal_markov_first_rows_fill_log10(monkeypatch, tiny_df):
    """ON 时首行/无有效 prev 行填充与原版一致：log(10)。"""
    monkeypatch.setattr(eng_mod, "CAUSAL_MARKOV_FFT", True)
    vals = _markov_col(tiny_df)
    assert vals[0] == pytest.approx(np.log(10))


def test_short_frame_branches_unchanged(monkeypatch):
    """n<10 / n<20 边界分支与原版一致：markov 全 log(10)；fft 不建列。"""
    tiny = pd.DataFrame({p: [1] * 5 for p in ("wan", "qian", "bai", "shi", "ge")})

    monkeypatch.setattr(eng_mod, "CAUSAL_MARKOV_FFT", True)
    eng = FeatureEngineerV9(use_config=False)
    m = eng._add_markov_features(tiny.copy())
    assert m[f"{POS}_markov_entropy"].nunique() == 1
    f = eng._add_fourier_features(tiny.copy())
    assert not [c for c in f.columns if c.startswith(f"{POS}_fft_")]


def test_causal_corr_prefix_invariance_and_last_row(monkeypatch, tiny_df):
    """corr_* 因果路径（批次 A 追加，与 fft 同构缺陷）：前缀不变 + 末行==旧广播值。"""
    monkeypatch.setattr(eng_mod, "CAUSAL_MARKOV_FFT", False)
    eng = FeatureEngineerV9(use_config=False)
    legacy = eng._add_cross_correlation_features(tiny_df.copy())
    legacy_cols = [c for c in legacy.columns if c.startswith("corr_")]
    assert len(legacy_cols) == 10

    monkeypatch.setattr(eng_mod, "CAUSAL_MARKOV_FFT", True)
    causal = eng._add_cross_correlation_features(tiny_df.copy())
    causal_cols = [c for c in causal.columns if c.startswith("corr_")]
    assert sorted(causal_cols) == sorted(legacy_cols)
    # 末行 == 旧广播值（同用末尾 20 期窗）
    for c in legacy_cols:
        assert causal[c].iloc[-1] == pytest.approx(legacy[c].iloc[-1])
    # 前缀不变：截断 k=80 重算 == 全量取前 80 行
    part = eng._add_cross_correlation_features(tiny_df.iloc[:80].reset_index(drop=True))
    for c in legacy_cols:
        np.testing.assert_allclose(part[c].values, causal[c].values[:80], rtol=0, atol=0)
