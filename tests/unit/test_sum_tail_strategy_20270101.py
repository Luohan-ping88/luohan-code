"""和尾策略模块回归锁（2027-01-01）。

覆盖客户策略「和尾接入训练/推理 + 闭环回封」的三个层次：
1. 核心运算：和尾 = 和值 mod 10、奇偶指示、缺列报错；
2. 策略接入：复用 ``strategy_adaptation.sum_tail`` 配置，enabled 才追加列并并入
   cols，disabled 时列集与数值零变化；环境变量 ``PL5_SUM_TAIL`` 可强制开关；
3. 闭环回封：``feedback`` 同时写门控状态文件 + 自学习台账（注入路径/真实台账）
   并更新策略自适应器表现序列。

全部用固定小帧 + 临时文件，确定性、隔离、可独立运行。
"""

from __future__ import annotations

import json

import pandas as pd
import pytest

from src.core.adaptive import sum_tail_strategy as sts


def _df() -> pd.DataFrame:
    return pd.DataFrame(
        {
            "wan": [1, 0],
            "qian": [2, 0],
            "bai": [3, 0],
            "shi": [4, 0],
            "ge": [5, 0],
        }
    )


class _Adaptor:
    def __init__(self) -> None:
        self.calls: list[tuple[str, float]] = []

    def update_performance(self, name, score, context=None):
        self.calls.append((name, float(score)))


# ── 1. 核心运算 ─────────────────────────────────────────────────────
@pytest.mark.unit
def test_sum_tail_core():
    assert sts.sum_tail([1, 2, 3, 4, 5]) == 5  # 15 % 10
    assert sts.sum_tail([9, 9, 9, 9, 9]) == 5  # 45 % 10
    assert sts.sum_tail([0, 0, 0, 0, 0]) == 0
    assert sts.sum_tail_odd(5) == 1
    assert sts.sum_tail_odd(0) == 0


@pytest.mark.unit
def test_sum_tail_series_values_and_missing_columns():
    ser = sts.sum_tail_series(_df())
    assert ser.tolist() == [5, 0]
    with pytest.raises(KeyError):
        sts.sum_tail_series(pd.DataFrame({"wan": [1]}))


# ── 2. 策略配置 ─────────────────────────────────────────────────────
@pytest.mark.unit
def test_load_strategy_defaults_disabled(monkeypatch):
    monkeypatch.delenv(sts.ENV_FORCE, raising=False)
    cfg = sts.load_strategy({"enabled": False})
    assert cfg["enabled"] is False
    assert cfg["windows"] == list(sts.DEFAULT_WINDOWS)


@pytest.mark.unit
def test_env_force_overrides_config(monkeypatch):
    monkeypatch.setenv(sts.ENV_FORCE, "1")
    assert sts.load_strategy({"enabled": False})["enabled"] is True
    monkeypatch.setenv(sts.ENV_FORCE, "0")
    assert sts.load_strategy({"enabled": True})["enabled"] is False


@pytest.mark.unit
def test_load_strategy_sanitizes_windows():
    cfg = sts.load_strategy({"enabled": True, "windows": [5, -1, 0, "x", 10]})
    assert cfg["windows"] == [5, 10]


# ── 3. 接入训练/推理 ────────────────────────────────────────────────
@pytest.mark.unit
def test_features_disabled_is_zero_change(monkeypatch):
    monkeypatch.delenv(sts.ENV_FORCE, raising=False)
    out = sts.sum_tail_features(_df(), strategy={"enabled": False})
    assert list(out.columns) == list(_df().columns)
    assert "agg_sum_tail" not in out.columns


@pytest.mark.unit
def test_features_enabled_adds_causal_rolling_columns():
    df = _df()
    out = sts.sum_tail_features(df, strategy={"enabled": True, "windows": [2]})
    assert out["agg_sum_tail"].tolist() == [5.0, 0.0]
    assert out["agg_sum_tail_odd"].tolist() == [1.0, 0.0]
    # 滚动均值 min_periods=window：首行不足窗口 ⇒ NaN，第二行=均值(5,0)=2.5
    assert pd.isna(out["agg_sum_tail_r2"].iloc[0])
    assert out["agg_sum_tail_r2"].iloc[1] == 2.5


@pytest.mark.unit
def test_integrate_disabled_keeps_cols(monkeypatch):
    monkeypatch.delenv(sts.ENV_FORCE, raising=False)
    df, cols, meta = sts.integrate(_df(), ["a", "b"], strategy={"enabled": False})
    assert cols == ["a", "b"]
    assert meta == {"enabled": False, "added": []}


@pytest.mark.unit
def test_integrate_enabled_appends_feature_columns():
    df, cols, meta = sts.integrate(_df(), ["a"], strategy={"enabled": True, "windows": [2]})
    assert meta["enabled"] is True
    assert "agg_sum_tail" in cols and "agg_sum_tail_odd" in cols
    assert "agg_sum_tail_r2" in cols
    for c in meta["added"]:
        assert c in df.columns and c in cols


# ── 4. 闭环回封 ─────────────────────────────────────────────────────
@pytest.mark.unit
def test_feedback_writes_gate_state_and_ledger(tmp_path):
    gate = tmp_path / "oos_state.json"
    gate.write_text(json.dumps({"other_group": {"keep": 1}}), encoding="utf-8")
    ledger = tmp_path / "ledger.jsonl"
    adaptor = _Adaptor()

    res = sts.feedback(
        {"gates": {"fdr_top8_any_reject": True}, "metrics": {"cov": 0.81}, "adopted": True, "reason": "ok"},
        score=0.81,
        strategy={"enabled": True, "windows": [2]},
        gate_state_path=gate,
        ledger_path=ledger,
        adaptor=adaptor,
        cycle="2027-01-01",
        target_period=2027001,
    )

    state = json.loads(gate.read_text(encoding="utf-8"))
    assert state["other_group"] == {"keep": 1}, "不得覆盖其它组既有内容"
    assert state[sts.STRATEGY_NAME]["gates"]["fdr_top8_any_reject"] is True
    assert state[sts.STRATEGY_NAME]["score"] == 0.81

    rec = json.loads(ledger.read_text(encoding="utf-8").strip())
    assert rec["strategy"] == sts.STRATEGY_NAME
    assert rec["adopted"] is True
    assert rec["target_period"] == 2027001

    assert adaptor.calls == [(sts.STRATEGY_NAME, 0.81)]
    assert res["gate_state"] == str(gate) and res["ledger"] == str(ledger)


@pytest.mark.unit
def test_feedback_uses_counterfactual_ledger(monkeypatch, tmp_path):
    from src.core.learning import counterfactual_ledger as cl

    decision_file = tmp_path / "decision_ledger.jsonl"
    monkeypatch.setattr(cl, "_DECISION_FILE", decision_file)
    monkeypatch.setattr(cl, "_REPLAY_DIR", tmp_path)
    monkeypatch.setattr(cl, "_current_target_period", lambda: 2027001)

    res = sts.feedback(
        {"gates": {"fdr_top8_any_reject": True}, "adopted": True, "reason": "edge"},
        score=0.83,
        strategy={"enabled": True},
        gate_state_path=tmp_path / "oos_state.json",
        cycle="2027-01-01",
        target_period=2027001,
    )

    assert decision_file.exists()
    rec = json.loads(decision_file.read_text(encoding="utf-8").strip())
    assert rec["category"] == sts.STRATEGY_NAME
    assert rec["adopted"] is True
    assert rec["suggestion_id"] == sts.STRATEGY_NAME
    assert res["ledger"] == {"counterfactual_ledger": True}
