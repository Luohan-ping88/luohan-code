"""R7 时间稳定性口径单测（对照验证报告 2026-10-05 整改项 R7）。

口径一: 跨长窗数字经验频率标准差（阈值 5%）；
口径二: 特征组重要性跨窗 CV（轻量线性探针，研究域代理）。
"""

import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from src.research.rolling_window_monitor import (  # noqa: E402
    WindowConfig,
    digit_rate_std_across_windows,
    group_importance_cv_across_windows,
    stability_metrics,
)

POSITIONS = ["wan", "qian", "bai", "shi", "ge"]


def _iid_df(n: int = 600, seed: int = 42) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    return pd.DataFrame({p: rng.integers(0, 10, n) for p in POSITIONS})


class TestDigitRateStd:
    def test_insufficient_windows(self):
        r = digit_rate_std_across_windows(np.arange(150) % 10, 100)
        assert r["ok"] is False and r["n_windows"] == 1

    def test_uniform_iid_stable(self):
        rng = np.random.default_rng(7)
        vals = rng.integers(0, 10, 500)
        r = digit_rate_std_across_windows(vals, 100)
        assert r["ok"] is True
        assert r["stable"] is True, f"iid 噪声 std 应 <5%: max_std={r['max_std']}"

    def test_structural_shift_unstable(self):
        """窗 1-3 全为 0-1，窗 4-5 全为 8-9 → 跨窗频率剧烈漂移，必须判 unstable。"""
        seg_a = np.tile(np.array([0, 1] * 50), 3)  # 3 窗 × 100
        seg_b = np.tile(np.array([8, 9] * 50), 2)  # 2 窗 × 100
        r = digit_rate_std_across_windows(np.concatenate([seg_a, seg_b]), 100)
        assert r["ok"] is True and r["stable"] is False
        assert r["max_std"] > 0.20, "结构性漂移的跨窗 std 应远超 5% 稳定阈"


class TestGroupImportanceCV:
    def test_insufficient_windows(self):
        df = _iid_df(250)
        r = group_importance_cv_across_windows(df, 100, min_windows=3)
        assert r["ok"] is False

    def test_persistent_lag1_dominates_stably(self):
        """双值交替序列 s[i]=3,7,3,7…：lag1 完美预测且两类齐全 → lag1 稳定主导（CV 低）。"""
        vals = np.tile(np.array([3, 7]), 300)  # 600 期交替
        df = pd.DataFrame({p: vals for p in POSITIONS})
        r = group_importance_cv_across_windows(df, 100, min_windows=3)
        assert r["ok"] is True
        assert r["group_cv"]["lag1"] is not None
        assert r["group_cv"]["lag1"] < 0.5, "完美预测组跨窗 CV 应低（稳定主导）"
        assert "lag1" not in r["unstable_groups"]

    def test_iid_runs_ok(self):
        df = _iid_df(600)
        r = group_importance_cv_across_windows(df, 100, min_windows=3)
        assert r["ok"] is True
        assert set(r["group_cv"].keys()) == {"freq10", "lag1", "lag2"}
        assert "probe_note" in r


class TestStabilityIntegration:
    def test_stability_metrics_structure(self):
        df = _iid_df(600)
        cfg = WindowConfig(stability_window_len=100)
        st = stability_metrics(df, cfg)
        assert "rate_std" in st and "group_importance_cv" in st
        assert st["rate_std"]["window_len"] == 100
        assert set(st["rate_std"]["per_position_max_std"].keys()) == set(POSITIONS)

    def test_full_run_includes_stability(self):
        """run() 报告须包含 stability 段（消费面: review_kb rolling_window.json）。"""
        from src.research.rolling_window_monitor import RollingWindowMonitor

        df = _iid_df(600)
        df.insert(0, "period", np.arange(2026001, 2026001 + len(df)))
        mon = RollingWindowMonitor(cfg=WindowConfig(stability_window_len=100))
        out = mon.run(df=df.copy())
        assert out.get("ok") is True
        assert "stability" in out
        assert "rate_std" in out["stability"]
