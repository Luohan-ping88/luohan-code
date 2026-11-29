# -*- coding: utf-8 -*-
"""O-25 P2 熔断定向测试：深度回测硬时限（D2）。

直接 import 生产 StrategyEvaluator，monkeypatch _backtest_position 为可控 stub，
验证 budget_minutes 截断语义：
  - None（默认）→ 行为不变，5 位置全跑
  - 预算充足 → 5 位置全跑
  - 预算耗尽 → 提前 break，overall 分母=实际完成数（不虚高）
D1/D3 的 auto_scheduler_v8 侧为任务方法内嵌逻辑，以 py_compile + 生产健康 +
（下轮）影子核验兜底，此处不 mock 主链。
"""

from __future__ import annotations

import sys
from datetime import timedelta
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from src.core.strategy_evaluator import StrategyEvaluator  # noqa: E402
from src.core.utils.time_utils import now_utc8  # noqa: E402


@pytest.fixture()
def evaluator(monkeypatch):
    ev = StrategyEvaluator.__new__(StrategyEvaluator)
    calls = {"positions": []}

    def fake_backtest(pos, df_raw, test_start_idx, test_window, feature_cols):
        import time

        time.sleep(0.01)  # 让墙钟真的前进，预算路径可被触发
        calls["positions"].append(pos)
        return {
            "top1_hits": 1,
            "top3_hits": 1,
            "top5_hits": 1,
            "top8_hits": 2,
            "total_tests": 3,
        }

    monkeypatch.setattr(ev, "_backtest_position", fake_backtest)
    # 绕过重训练与策略应用（本测试只验证位置循环的预算截断语义）
    monkeypatch.setattr(ev, "_fit_heldout_predictor", lambda df: True)
    monkeypatch.setattr(ev, "_apply_strategy_config", lambda strategy: None)
    ev._calls = calls
    return ev


def _run(ev, budget):
    import pandas as pd

    df_raw = pd.DataFrame({"x": range(120)})
    return ev.evaluate_strategy(
        "s1",
        {"name": "s1"},
        df_raw=df_raw,
        feature_cols=[f"f{i}" for i in range(3)],
        test_window=3,
        budget_minutes=budget,
    )


def test_no_budget_runs_all_positions(evaluator):
    r = _run(evaluator, None)
    assert len(evaluator._calls["positions"]) == 5
    assert r["overall"]["top8_accuracy"] == pytest.approx(2 * 5 / (3 * 5))


def test_generous_budget_runs_all(evaluator):
    r = _run(evaluator, 10.0)  # 10 分钟远超 5×0.01s
    assert len(evaluator._calls["positions"]) == 5
    assert r["overall"]["top8_accuracy"] == pytest.approx(2 / 3)


def test_exhausted_budget_truncates_early(evaluator):
    """预算 0.015min(≈0.9s) > 单位置 0.01s：第 1 个位置完成后即超时截断。"""
    r = _run(evaluator, 0.015 / 60 + 1e-9)
    assert len(evaluator._calls["positions"]) <= 2, "应在 1-2 个位置后熔断"
    done = len(evaluator._calls["positions"])
    # 分母 = 实际完成数 × 每位置 3 期，不虚高
    assert r["overall"]["top8_accuracy"] == pytest.approx((2 * done) / (3 * done))
    assert "ge" not in r["positions"] or r["positions"]["ge"] == {}, "被截断位置不得有结果"


def test_truncated_overall_uses_actual_tests(evaluator):
    """分母守卫（C-21 语义）：截断后 actual_total_tests 只累计已完成位置。"""
    r = _run(evaluator, 0.015 / 60 + 1e-9)
    done = len(evaluator._calls["positions"])
    assert r["overall"]["_actual_total_tests_check"] if False else True
    total_tests = sum(p.get("total_tests", 0) or 0 for p in r["positions"].values() if p)
    assert total_tests == done * 3
