"""SG-15 方向卡反事实台账 RDD JOIN 测试（T17）。

覆盖：
  - ``run_rdd_join()`` 读取方向卡采纳决策 + 真实战绩，输出采纳组 vs 未采纳组
    的 Top-8 命中率 + Wilson 区间 + 重叠判定 + 结论。
  - 无样本 / 未 JOIN 上的样本处理。
  - 反事实台账写入→读取 roundtrip（T17 落盘路径），含 ε_card/ε_cycle/gate_threshold 快照。

实现说明：JOIN 依赖的 ``read_card_decisions`` 与 ``_load_outcomes_by_period`` 均为模块级
全局，测试中直接 monkeypatch 以隔离真实日志，不污染 logs/。
"""
from __future__ import annotations

import pytest

from src.core.learning import counterfactual_ledger as cf
from src.tools import direction_card_rdd_join as drj


def test_rdd_join_adopted_vs_skipped(monkeypatch) -> None:
    """采纳组 vs 未采纳组配对输出结构正确。"""
    decisions = [
        {"target_period": 1, "accepted": True},
        {"target_period": 2, "accepted": True},
        {"target_period": 3, "accepted": False},
        {"target_period": 4, "accepted": False},
    ]
    outcomes = {1: 0.9, 2: 0.8, 3: 0.4, 4: 0.5}
    monkeypatch.setattr(drj, "read_card_decisions", lambda: decisions)
    monkeypatch.setattr(drj, "_load_outcomes_by_period", lambda: outcomes)

    res = drj.run_rdd_join()
    assert res["n_card_decisions"] == 4
    assert res["n_outcomes"] == 4
    assert res["n_joined"] == 4
    assert res["adopted"]["n"] == 2
    assert res["skipped"]["n"] == 2
    assert res["adopted"]["rate"] == pytest.approx(0.85, abs=1e-6)
    assert res["skipped"]["rate"] == pytest.approx(0.45, abs=1e-6)
    assert isinstance(res["intervals_overlap"], bool)
    assert "verdict" in res
    assert "delta_rate" in res


def test_rdd_join_separated_intervals_no_overlap(monkeypatch) -> None:
    """采纳组战绩显著更高（大样本）→ 区间不重叠，结论为「似带来增益」。"""
    # 各 30 个样本，全部命中/不命中，区间足够窄以分离
    decisions = (
        [{"target_period": p, "accepted": True} for p in range(1, 31)]
        + [{"target_period": p, "accepted": False} for p in range(31, 61)]
    )
    outcomes = {p: 0.9 for p in range(1, 31)} | {p: 0.3 for p in range(31, 61)}
    monkeypatch.setattr(drj, "read_card_decisions", lambda: decisions)
    monkeypatch.setattr(drj, "_load_outcomes_by_period", lambda: outcomes)

    res = drj.run_rdd_join()
    assert res["adopted"]["n"] == 30
    assert res["skipped"]["n"] == 30
    # 0.9 vs 0.3 大间隔不可能重叠
    assert res["intervals_overlap"] is False
    assert "似带来增益" in res["verdict"]


def test_rdd_join_no_samples(monkeypatch) -> None:
    """无决策记录 → 结论为「暂无可 JOIN 样本」，不报错。"""
    monkeypatch.setattr(drj, "read_card_decisions", lambda: [])
    monkeypatch.setattr(drj, "_load_outcomes_by_period", lambda: {})
    res = drj.run_rdd_join()
    assert res["n_card_decisions"] == 0
    assert res["n_joined"] == 0
    assert res["adopted"]["n"] == 0
    assert res["skipped"]["n"] == 0
    assert "暂无可 JOIN 样本" in res["verdict"]


def test_rdd_join_unmatched_not_joined(monkeypatch) -> None:
    """决策无对应期号战绩 → 不计入 JOIN 样本。"""
    decisions = [{"target_period": 9, "accepted": True}]  # 无 period=9 的 outcome
    outcomes = {1: 0.9}
    monkeypatch.setattr(drj, "read_card_decisions", lambda: decisions)
    monkeypatch.setattr(drj, "_load_outcomes_by_period", lambda: outcomes)
    res = drj.run_rdd_join()
    assert res["n_joined"] == 0
    assert res["adopted"]["n"] == 0


def test_card_decision_ledger_roundtrip(tmp_path, monkeypatch) -> None:
    """T17 落盘路径：log_card_decision 写 → read_card_decisions 读，字段齐全。"""
    dec = tmp_path / "counterfactual_ledger.jsonl"
    pred = tmp_path / "prediction_records.jsonl"
    monkeypatch.setattr(cf, "_DECISION_FILE", dec)
    monkeypatch.setattr(cf, "_PREDICTION_FILE", pred)

    ok = cf.log_card_decision(
        {
            "card_id": "DC-K5-1",
            "knob": "K5",
            "gate_verdict": "EDGE_DETECTED",
            "strength": "L1_SOFT_BIAS",
        },
        accepted=True,
        threshold_snapshot={
            "epsilon_card": 0.05,
            "epsilon_cycle": 0.10,
            "gate_threshold": 0.05,
        },
        period=12345,
        reason="test-admit",
    )
    assert ok is True

    recs = cf.read_card_decisions()
    assert len(recs) == 1
    r = recs[0]
    assert r["kind"] == "direction_card_decision"
    assert r["card_id"] == "DC-K5-1"
    assert r["knob"] == "K5"
    assert r["accepted"] is True
    assert r["target_period"] == 12345
    assert r["epsilon_card"] == 0.05
    assert r["epsilon_cycle"] == 0.10
    assert r["gate_threshold"] == 0.05
    assert r["reason"] == "test-admit"
    # 与既有超参阈值决策（kind=="decision"）共存，互不串
    assert not any(x.get("kind") == "decision" for x in recs)
