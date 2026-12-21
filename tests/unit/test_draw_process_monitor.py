"""开奖过程在线监测（e-process / CUSUM）回归测试。

覆盖四类性质（对应 docs/audit/draw_process_monitor_theory_20261220.md）：

1. **鞅性**：t=1 时混合 e 值恒为 1（任意数字），这是命题 1 的最强单点校验；
2. **误报率**：H0 下经验 FPR ≤ α（Ville 界，小样本模拟）；
3. **功效**：已知边际偏移 / 一阶马尔可夫依赖能被检出，且 CUSUM 同步生效；
4. **在线台账**：增量续跑（不重复喂旧期）、状态往返、坏状态冷启动、trim 保留。

⛔ O-8：本文件全部写入落在 ``tmp_path``，不触达 models/ 生产台账。
"""

from __future__ import annotations

import json
import math
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.core.evaluation import draw_process_monitor as dpm  # noqa: E402


@pytest.fixture()
def cfg():
    return dpm.MonitorConfig(alpha=0.01)


# ──────────────────────────────────────────────────────────────
#  1. 鞅性 / 数值
# ──────────────────────────────────────────────────────────────


class TestMartingale:
    def test_logsumexp_matches_naive(self):
        x = np.array([-1000.0, 0.0, 0.5, 2.0])
        naive = math.log(float(np.sum(np.exp(x))))
        assert dpm.logsumexp(x) == pytest.approx(naive, rel=1e-12)

    def test_logsumexp_empty_and_neginf(self):
        assert dpm.logsumexp(np.array([])) == float("-inf")
        assert dpm.logsumexp(np.array([float("-inf")])) == float("-inf")

    @pytest.mark.parametrize("digit", list(range(10)))
    def test_first_step_e_value_is_exactly_one(self, cfg, digit):
        """命题 1 的直接校验：t=1 时混合 e 值恒为 1（与开出哪个数字无关）。"""
        mon = dpm.PositionMonitor("wan", cfg)
        mon.update(digit)
        assert mon.log_e == pytest.approx(0.0, abs=1e-12)
        assert mon.e_value == pytest.approx(1.0, abs=1e-12)

    def test_e_value_grows_on_persistent_bias(self, cfg):
        """连续开出同一数字 ⇒ 边际 e 值必须单调上升（对偏斜敏感）。"""
        mon = dpm.PositionMonitor("wan", cfg)
        logs = []
        for _ in range(40):
            mon.update(3)
            logs.append(mon.log_e)
        assert all(b > a for a, b in zip(logs, logs[1:])), logs
        assert mon.alarm is True

    def test_growth_rate_negative_at_null(self):
        """H0 下 log 资本增速必须 ≤ 0（Jensen：E 资本=1 而 log 凹），λ→0 时趋于 0。"""
        for bet in dpm.DEFAULT_BETS:
            assert dpm.growth_rate(bet, 0.0) <= 0.0
        assert dpm.growth_rate(1e-4, 0.0) == pytest.approx(0.0, abs=1e-7)

    def test_growth_rate_increases_with_delta(self):
        g = [dpm.growth_rate(0.5, d) for d in (0.0, 0.05, 0.10, 0.20)]
        assert g == sorted(g)


# ──────────────────────────────────────────────────────────────
#  2. 误报率标定（Ville）
# ──────────────────────────────────────────────────────────────


class TestFalseAlarm:
    def test_h0_fpr_within_alpha(self):
        cfg = dpm.MonitorConfig(alpha=0.05)
        res = dpm.simulate_false_alarm(cfg, n_periods=120, n_sims=80, seed=123)
        assert res["n_sims"] == 80
        assert res["fpr_ok"] is True, res
        assert res["empirical_fpr"] <= 0.05

    def test_uniform_sequence_does_not_alarm(self, cfg):
        rng = np.random.default_rng(2026)
        res = dpm.monitor_sequence(rng.integers(0, 10, size=150), cfg)
        assert res["crossing"] is None
        assert res["max_log_e"] < cfg.log_threshold

    def test_cusum_threshold_gives_expected_arl(self, cfg):
        """阈值 h ⇒ 误报概率 ≤ e^{−h}（命题 3）；h=10 时 120 期内不应触发。"""
        rng = np.random.default_rng(7)
        fired = 0
        for _ in range(60):
            mon = dpm.PositionMonitor("wan", cfg)
            for d in rng.integers(0, 10, size=120):
                mon.update(int(d))
            fired += int(mon.cusum_alarm)
        assert fired / 60 <= math.exp(-cfg.cusum_h) + 0.02


# ──────────────────────────────────────────────────────────────
#  3. 功效：边际偏移 / 结构相依
# ──────────────────────────────────────────────────────────────


class TestPower:
    def test_detects_marginal_bias(self, cfg):
        rng = np.random.default_rng(11)
        probs = np.full(10, (1.0 - 0.16) / 9)
        probs[3] = 0.16
        seq = list(rng.integers(0, 10, size=50)) + list(rng.choice(10, size=1500, p=probs))
        res = dpm.monitor_sequence(seq, cfg)
        assert res["crossing"] is not None
        assert res["crossing"] > 50

    def test_detects_transition_dependence(self, cfg):
        """P(X_t = X_{t−1}) = 0.6 ⇒ KT 转移 e-process 必须越界。"""
        rng = np.random.default_rng(5)
        seq = [int(rng.integers(0, 10))]
        for _ in range(400):
            if rng.random() < 0.6:
                seq.append(seq[-1])
            else:
                seq.append(int(rng.choice([d for d in range(10) if d != seq[-1]])))
        mon = dpm.PositionMonitor("wan", cfg)
        for d in seq:
            mon.update(d)
        assert mon._log_kt_trans > cfg.log_threshold

    def test_clean_uniform_keeps_transition_stat_low(self, cfg):
        rng = np.random.default_rng(99)
        mon = dpm.PositionMonitor("wan", cfg)
        for d in rng.integers(0, 10, size=400):
            mon.update(int(d))
        assert mon._log_kt_trans < cfg.log_threshold

    def test_theoretical_delay_monotone(self):
        d1 = dpm.theoretical_delay(0.04, 0.01, bet=0.5, n_components=50)["delay_via_growth"]
        d2 = dpm.theoretical_delay(0.08, 0.01, bet=0.5, n_components=50)["delay_via_growth"]
        assert d1 is not None and d2 is not None and d1 > d2
        kl = dpm.theoretical_delay(0.06, 0.01)["kl_divergence"]
        assert kl > 0


# ──────────────────────────────────────────────────────────────
#  4. 状态 / 台账
# ──────────────────────────────────────────────────────────────


class TestState:
    def test_state_roundtrip(self, cfg):
        mon = dpm.PositionMonitor("wan", cfg)
        for d in (1, 2, 3, 3, 3):
            mon.update(d)
        clone = dpm.PositionMonitor.from_state(mon.to_state(), cfg)
        assert clone.log_e == pytest.approx(mon.log_e)
        assert clone.n_processed == mon.n_processed
        # 续跑一致：两者吃同一期后 e 值相同
        mon.update(3)
        clone.update(3)
        assert clone.log_e == pytest.approx(mon.log_e)

    def test_corrupted_state_falls_back_to_cold_start(self, cfg):
        mon = dpm.PositionMonitor.from_state({"name": "wan", "log_caps": "bad"}, cfg)
        assert mon.n_processed == 0
        assert mon.log_e == pytest.approx(0.0)

    def test_aggregate_state_roundtrip(self, cfg):
        agg = dpm.DrawProcessMonitor(cfg=cfg)
        agg.update({"wan": 1, "qian": 2, "bai": 3, "shi": 4, "ge": 5})
        clone = dpm.DrawProcessMonitor.from_state(agg.to_state(), cfg)
        assert clone.n_periods == 1
        assert set(clone.monitors) == set(dpm.POSITIONS)

    def test_config_clamps(self):
        c = dpm.MonitorConfig(alpha=10.0, bets=(0.0, -1.0, 2.0, 99.0), cusum_shift=1.0)
        assert 0 < c.alpha <= 0.5
        assert all(0 < b < dpm.N_DIGITS for b in c.bets)
        assert c.cusum_shift <= 0.09


class TestLedger:
    def _df(self):
        import pandas as pd

        rows = []
        rng = np.random.default_rng(4)
        for i, period in enumerate(range(2026001, 2026061)):
            d = rng.integers(0, 10, size=5)
            rows.append(
                {
                    "period": period,
                    "wan": int(d[0]),
                    "qian": int(d[1]),
                    "bai": int(d[2]),
                    "shi": int(d[3]),
                    "ge": int(d[4]),
                }
            )
        return pd.DataFrame(rows)

    def test_incremental_advance_and_no_duplicate(self, tmp_path, cfg):
        import pandas as pd

        ledger = tmp_path / "monitor.json"
        df = self._df()
        first = dpm.run_and_persist(df=df, path=ledger, cfg=cfg)
        assert first["advanced_periods"] == len(df)
        assert ledger.exists()

        second = dpm.run_and_persist(df=df, path=ledger, cfg=cfg)
        assert second["advanced_periods"] == 0
        raw = json.loads(ledger.read_text(encoding="utf-8"))
        assert len(raw["history"]) == 1, "无新期时不得重复追加记录"

        extra = pd.concat(
            [df, pd.DataFrame([{"period": 2026061, "wan": 1, "qian": 2,
                                "bai": 3, "shi": 4, "ge": 5}])],
            ignore_index=True,
        )
        third = dpm.run_and_persist(df=extra, path=ledger, cfg=cfg)
        assert third["advanced_periods"] == 1
        raw = json.loads(ledger.read_text(encoding="utf-8"))
        assert len(raw["history"]) == 2
        assert raw["last_period"] == "2026061"

    def test_ledger_history_trimmed(self, tmp_path, cfg):
        ledger = tmp_path / "monitor.json"
        df = self._df()
        for i in range(5):
            sub = df.iloc[: 10 * (i + 1)]
            dpm.run_and_persist(df=sub, path=ledger, cfg=cfg, keep=2)
        raw = json.loads(ledger.read_text(encoding="utf-8"))
        assert len(raw["history"]) <= 2

    def test_corrupted_ledger_cold_starts(self, tmp_path, cfg):
        ledger = tmp_path / "monitor.json"
        ledger.write_text("{not json", encoding="utf-8")
        res = dpm.run_and_persist(df=self._df(), path=ledger, cfg=cfg)
        assert res["verdict"] in {"NO_DEVIATION", "CUSUM_ALARM", "ALARM"}
        assert ledger.exists()

    def test_disabled_returns_disabled(self, tmp_path):
        cfg = dpm.MonitorConfig(enabled=False)
        res = dpm.run_and_persist(df=None, path=tmp_path / "x.json", cfg=cfg)
        assert res["verdict"] == "DISABLED"

    def test_empty_df_returns_no_data(self, tmp_path, cfg):
        import pandas as pd

        res = dpm.run_and_persist(df=pd.DataFrame(), path=tmp_path / "x.json", cfg=cfg)
        assert res["verdict"] == "NO_DATA"

    def test_prev_verdict_is_exposed_for_edge_triggering(self, tmp_path, cfg):
        """报警闭环依赖 prev_verdict：首轮 UNKNOWN，次轮应为上轮真实 verdict。"""
        ledger = tmp_path / "monitor.json"
        df = self._df()
        first = dpm.run_and_persist(df=df, path=ledger, cfg=cfg)
        assert first["prev_verdict"] == "UNKNOWN"
        second = dpm.run_and_persist(df=df, path=ledger, cfg=cfg)
        assert second["prev_verdict"] == first["verdict"], "无新期分支也必须带 prev_verdict"
        raw = json.loads(ledger.read_text(encoding="utf-8"))
        assert raw["history"][-1]["verdict"] == first["verdict"], "台账须记录 verdict"

    def test_legacy_record_without_verdict_is_backfilled(self):
        """旧台账记录没有 verdict 字段：必须由报警位回算，不能一律当 NO_DEVIATION。"""
        assert dpm._verdict_from_record({"any_alarm": True}) == "ALARM"
        assert dpm._verdict_from_record({"cusum_any": True}) == "CUSUM_ALARM"
        assert dpm._verdict_from_record({}) == "NO_DEVIATION"
        assert dpm._verdict_from_record({"verdict": "ALARM", "any_alarm": False}) == "ALARM"


class TestAlarmNotification:
    """ALARM → 告警闭环（2026-12-21 接线）：边沿触发 + 可恢复 + 零生产写入。"""

    @pytest.fixture()
    def captured(self, monkeypatch):
        from src.core.monitoring import alert_center

        box = {"raised": [], "resolved": []}
        monkeypatch.setattr(
            alert_center, "raise_alert",
            lambda **kw: box["raised"].append(kw) or {},
        )
        monkeypatch.setattr(
            alert_center, "resolve_alert",
            lambda source, dedup_key=None, reason="": box["resolved"].append(source) or 1,
        )
        return box

    @staticmethod
    def _dp(verdict, prev, **kw):
        base = {
            "verdict": verdict,
            "prev_verdict": prev,
            "latest_period": "2026301",
            "threshold_log_e": 3.0,
            "cusum_h": 12.0,
            "positions": {"wan": {"alarm": verdict == "ALARM"}},
        }
        base.update(kw)
        return base

    def test_alarm_edge_sends_once(self, captured):
        from src.app.tasks.feedback import notify_draw_process_alarm as notify

        calls = []
        assert notify(self._dp("ALARM", "NO_DEVIATION"),
                      lambda t, m, level="ERROR": calls.append((t, m, level))) == "sent"
        assert len(calls) == 1 and calls[0][0] == "draw_process_monitor"
        assert calls[0][2] == "WARNING", "过程漂移不是任务失败，级别用 WARNING"

    def test_sustained_alarm_is_suppressed(self, captured):
        from src.app.tasks.feedback import notify_draw_process_alarm as notify

        calls = []
        assert notify(self._dp("ALARM", "ALARM"),
                      lambda *a, **k: calls.append(a)) == "suppressed"
        assert calls == [], "持续报警不得每天重复发信（报警疲劳）"

    def test_alarm_without_send_alert_registers_only(self, captured):
        from src.app.tasks.feedback import notify_draw_process_alarm as notify

        assert notify(self._dp("ALARM", "UNKNOWN")) == "registered"
        assert len(captured["raised"]) == 1
        assert captured["raised"][0]["source"] == "draw_process_monitor"

    def test_recovery_resolves(self, captured):
        from src.app.tasks.feedback import notify_draw_process_alarm as notify

        assert notify(self._dp("NO_DEVIATION", "ALARM")) == "resolved"
        assert captured["resolved"] == ["draw_process_monitor"]

    def test_cusum_edge_registers_once(self, captured):
        from src.app.tasks.feedback import notify_draw_process_alarm as notify

        assert notify(self._dp("CUSUM_ALARM", "NO_DEVIATION")) == "registered"
        assert notify(self._dp("CUSUM_ALARM", "CUSUM_ALARM")) == "noop"
        assert len(captured["raised"]) == 1
        assert notify(self._dp("NO_DEVIATION", "NO_DEVIATION")) == "noop"
