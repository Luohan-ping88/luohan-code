"""回归锁：频率偏离条件动能。

防的核心回归：
1. ⛔ **绝不能提供 p50 作为主指标** —— K 小时取值离散，中位数退化到 0（实测 900 行全是 0.00pp）。
2. 主指标必须是均值，且在小 K 下仍有分辨力。
3. 不得产出否决型裁定（无 verdict / NO_EDGE 字段）。
"""

from __future__ import annotations

import numpy as np

from src.core.analysis import deviation_kinetics as dk


def test_no_median_key_in_output() -> None:
    """⛔ 主回归锁：输出里不能出现 p50（中位数）作为调整量指标。"""
    rng = np.random.default_rng(3)
    v = rng.integers(0, 10, 4000)
    res = dk.analyze_digit(v, digit=0, w=20, k=5)
    for band, stat in res["bands"].items():
        assert "p50" not in stat, f"{band} 含 p50，会在小 K 下退化为 0"
        assert "mean" in stat
        assert "adjust_pp" in stat


def test_mean_has_resolution_at_small_k() -> None:
    """K=5 时，均值必须有分辨力（不能像中位数那样恒为 0）。"""
    rng = np.random.default_rng(4)
    v = rng.integers(0, 10, 5000)
    res = dk.analyze_digit(v, digit=3, w=20, k=5)
    means = [s["mean"] for s in res["bands"].values()]
    assert means, "应当至少有一档达到最小类比集"
    # 均匀随机数据下，均值应接近 0.1（全局），而不是 0
    for m in means:
        assert 0.05 < m < 0.20, f"均值 {m} 偏离全局 0.1 太远，疑似退化"


def test_no_verdict_field() -> None:
    """⛔ LSK 铁律：不产出否决型裁定。"""
    rng = np.random.default_rng(6)
    v = rng.integers(0, 10, 3000)
    res = dk.analyze_digit(v, digit=1, w=20, k=5)
    flat = str(res).lower()
    for forbidden in ("no_edge", "below_gate", "伪信号", "不可预测"):
        assert forbidden not in flat
    assert "verdict" not in res


def test_rolling_and_forward_shapes() -> None:
    b = np.array([1.0, 0.0, 1.0, 1.0, 0.0, 0.0, 1.0, 1.0])
    rm = dk.rolling_mean(b, 3)
    assert np.isnan(rm[0]) and np.isnan(rm[1])
    assert abs(rm[2] - (1 + 0 + 1) / 3) < 1e-12
    fm = dk.forward_mean(b, 2)
    assert abs(fm[0] - (0 + 1) / 2) < 1e-12
    assert np.isnan(fm[-1])


def test_band_mapping() -> None:
    assert dk.band_of(-3.0) == 0
    assert dk.band_of(-0.5) == 1
    assert dk.band_of(0.5) == 2
    assert dk.band_of(3.0) == 3


def test_current_state_fields_present() -> None:
    rng = np.random.default_rng(8)
    v = rng.integers(0, 10, 4000)
    res = dk.analyze_digit(v, digit=2, w=20, k=5)
    cur = res["current"]
    for key in ("last_w_freq", "delta_pp", "band", "analog_n",
                "forward_mean", "forward_mean_ci95_pp", "adjust_pp"):
        assert key in cur
    # ⛔ 不应再暴露离散化放大的带宽（K=5 时会显示 20pp，误导判断）
    assert "band_p25_p75_pp" not in cur


def test_ci_is_meaningful_not_discrete_band() -> None:
    """置信区间必须来自标准误，不能被离散格点放大成 20pp。"""
    rng = np.random.default_rng(13)
    v = rng.integers(0, 10, 5000)
    res = dk.analyze_digit(v, digit=4, w=20, k=5)
    for band, stat in res["bands"].items():
        lo, hi = stat["mean_ci95_pp"]
        width = hi - lo
        assert 0 < width < 5.0, f"{band} 的 CI 宽 {width}pp 不合理，疑似用了离散分位"


def test_aggregate_adjust_direction() -> None:
    """聚合必须能给出方向一致率，且对无符号档位返回 None。"""
    rng = np.random.default_rng(12)
    v = rng.integers(0, 10, 5000)
    per = dk.analyze_position(v, w=20, k=5)
    high_band = "高_gt_1.5pp"
    agg = dk.aggregate_adjust(per, high_band)
    if agg.get("n_series", 0) > 0:
        assert "direction_agree" in agg
        assert 0.0 <= agg["direction_agree"] <= 1.0

    mid = dk.aggregate_adjust(per, "平_pos")
    if mid.get("n_series", 0) > 0:
        assert mid["direction_agree"] is None
