"""重启混合 e-process（RME）回归测试。

对应理论：``docs/audit/restart_mixture_theory_20261221.md``
可复现实验：``scripts/analysis/restart_mixture_experiment.py``

锁住四类性质：
1. **递推正确性**：``M_t = L_t(M_{t−1}+π_t)`` 必须与定义式的直接求和逐位一致；
2. **先验归一**：``π_s = 1/(s(s+1))`` 为合法概率质量（尾部 → 0）；
3. **任意时有效**：H0 下报警率 ≤ α（Ville，小样本模拟）；
4. **生产接入**：``PositionMonitor`` 的影子统计可序列化往返，且不改变既有 verdict。

⛔ O-8：全部写入落 tmp，不触达 models/ 生产台账。
"""

from __future__ import annotations

import math
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.core.evaluation.restart_mixture_detector import (  # noqa: E402
    RestartMixtureAccumulator,
    direct_mixture,
    log_prior,
)


class TestRecursion:
    def test_matches_direct_mixture(self):
        """递推是 O(1) 实现，必须与按定义 O(t²) 求和完全一致。"""
        rng = np.random.default_rng(20261221)
        logs = [float(v) for v in rng.normal(-0.02, 0.6, 80)]
        acc = RestartMixtureAccumulator()
        for v in logs:
            acc.update(v)
        assert acc.log_m == pytest.approx(direct_mixture(logs), abs=1e-10)

    def test_constant_unit_lr_yields_prior_mass(self):
        """L≡1 时 M_t = Σ_{s≤t} π_s = 1 − 1/(t+1)（E^s_t 全为 1）。"""
        acc = RestartMixtureAccumulator()
        for _ in range(199):
            acc.update(0.0)
        assert math.exp(acc.log_m) == pytest.approx(1.0 - 1.0 / 200, abs=1e-12)
        # 补上尾部质量后 M̃_t ≡ 1（起点为 1 的鞅）
        assert acc.log_m_augmented == pytest.approx(0.0, abs=1e-12)

    def test_prior_is_proper(self):
        total = sum(math.exp(log_prior(s)) for s in range(1, 200001))
        assert total == pytest.approx(1.0, abs=1e-5)
        assert log_prior(1) == pytest.approx(math.log(0.5))

    def test_invalid_prior_index_raises(self):
        with pytest.raises(ValueError):
            log_prior(0)


class TestAnytimeValidity:
    def test_null_alarm_rate_within_alpha(self):
        """Ville：H0 下任意时报警率必须 ≤ α（这里用宽松上界吸收 MC 误差）。"""
        alpha = 0.05
        acc_count = 0
        rng = np.random.default_rng(7)
        streams, n = 300, 150
        for _ in range(streams):
            acc = RestartMixtureAccumulator()
            hits = 0
            counts = np.zeros(10)
            for t in range(n):
                d = int(rng.integers(0, 10))
                q = (counts[d] + 0.5) / (t + 5.0)
                acc.update(math.log(q / 0.1))
                counts[d] += 1
                if acc.alarm(alpha):
                    hits = 1
                    break
            acc_count += hits
        fpr = acc_count / streams
        # 300 流的 MC 标准误 ≈ 0.013 @p=0.05 ⇒ 0.10 是约 3.8σ 的宽松上界
        assert fpr <= 0.10, f"H0 报警率 {fpr:.3f} 明显超出 Ville 界 α={alpha}"

    def test_alpha_must_be_in_unit_interval(self):
        acc = RestartMixtureAccumulator()
        with pytest.raises(ValueError):
            acc.alarm(0.0)
        with pytest.raises(ValueError):
            acc.alarm(1.0)


class TestSerialization:
    def test_roundtrip(self):
        acc = RestartMixtureAccumulator()
        for v in (-0.1, 0.2, 0.05, -0.3):
            acc.update(v)
        clone = RestartMixtureAccumulator.from_state(acc.to_state())
        assert clone.t == acc.t
        assert clone.log_m == pytest.approx(acc.log_m, abs=1e-12)

    def test_corrupt_state_cold_starts(self):
        assert RestartMixtureAccumulator.from_state(None).t == 0
        assert RestartMixtureAccumulator.from_state({"t": "bad", "log_m": "x"}).t == 0
        restored = RestartMixtureAccumulator.from_state({"t": 3, "log_m": None})
        assert restored.t == 3 and restored.log_m == float("-inf")


class TestProductionWiring:
    def test_position_monitor_exposes_shadow_rme(self):
        from src.core.evaluation.draw_process_monitor import MonitorConfig, PositionMonitor

        mon = PositionMonitor("wan", MonitorConfig(alpha=0.05))
        for d in [0, 1, 2, 3, 4, 5, 6, 7, 8, 9] * 3:
            mon.update(d)
        snap = mon.snapshot()
        assert "log_rme" in snap and "rme_alarm" in snap
        assert snap["log_rme"] <= snap["log_rme_augmented"] + 1e-12
        # 影子统计不得改变既有判定口径
        assert snap["alarm"] == (snap["log_e"] >= snap["threshold_log_e"])

    def test_state_roundtrip_keeps_rme(self):
        from src.core.evaluation.draw_process_monitor import MonitorConfig, PositionMonitor

        cfg = MonitorConfig(alpha=0.05)
        mon = PositionMonitor("wan", cfg)
        for d in (3, 3, 3, 7, 3, 9, 3):
            mon.update(d)
        clone = PositionMonitor.from_state(mon.to_state(), cfg)
        assert clone.log_rme == pytest.approx(mon.log_rme, abs=1e-12)
        assert clone.snapshot()["rme_alarm"] == mon.snapshot()["rme_alarm"]
