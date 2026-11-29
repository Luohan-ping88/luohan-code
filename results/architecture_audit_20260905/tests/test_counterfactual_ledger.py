# -*- coding: utf-8 -*-
"""counterfactual_ledger 纯函数与增量落盘单测（真实签名）。

- _wilson：精确 Wilson 95% 区间（数学可核验）。
- record_decision：纯增量落盘，monkeypatch 路径到 tmp，验证写入与字段。
- counterfactual_merit：0 样本时返回「证据不足」结构（smoke，不依赖生产数据）。
"""

import json

import pytest

from src.core.learning import counterfactual_ledger as cf


def test_wilson_empty():
    r = cf._wilson(0, 0)
    assert r == {"rate": 0.0, "lo": 0.0, "hi": 0.0, "n": 0}


def test_wilson_known_rate():
    # 8/10 命中：rate=0.8，区间应包住 0.8 且 [0,1]
    r = cf._wilson(8.0, 10)
    assert r["rate"] == pytest.approx(0.8, abs=1e-9)
    assert r["n"] == 10
    assert r["lo"] <= 0.8 <= r["hi"]
    assert 0.0 <= r["lo"] <= r["hi"] <= 1.0


def test_wilson_monotone_narrows():
    wide = cf._wilson(50.0, 100)
    narrow = cf._wilson(500.0, 1000)
    # 同比率，大样本区间更窄
    assert (narrow["hi"] - narrow["lo"]) <= (wide["hi"] - wide["lo"]) + 1e-9


def test_record_decision_appends(tmp_path, monkeypatch):
    led = tmp_path / "counterfactual_ledger.jsonl"
    monkeypatch.setattr(cf, "_DECISION_FILE", led)
    ok = cf.record_decision(
        cycle="2026234",
        category="feature",
        confidence_level=0.7,
        priority=2,
        adopted=True,
        reason="smoke",
        suggestion_id="s1",
        thresholds={"confidence_threshold": 0.55, "priority_threshold": 2},
        target_period=2026234,
    )
    assert ok is True
    lines = led.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1
    rec = json.loads(lines[0])
    assert rec["kind"] == "decision"
    assert rec["cycle"] == "2026234"
    assert rec["adopted"] is True
    assert rec["target_period"] == 2026234
    assert rec["thresholds"]["confidence_threshold"] == 0.55


def test_record_decision_rollback(tmp_path, monkeypatch):
    led = tmp_path / "led2.jsonl"
    monkeypatch.setattr(cf, "_DECISION_FILE", led)
    cf.record_decision("2026234", "feature", 0.6, 1, False)
    cf.record_decision("2026234", "model", 0.8, 3, True)
    lines = led.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2


def test_counterfactual_merit_insufficient_when_empty(tmp_path, monkeypatch):
    led = tmp_path / "empty.jsonl"
    led.write_text("", encoding="utf-8")
    monkeypatch.setattr(cf, "_DECISION_FILE", led)
    # outcome 文件不存在 -> 空样本 -> 证据不足
    res = cf.counterfactual_merit(min_samples=5)
    assert isinstance(res, dict)
    assert res.get("sufficient") is False
    # 空样本时返回 adopted/skipped 零计数结构（verdict 仅在阈值跳变分析分支设置，此处不存在）
    assert res["adopted"]["n"] == 0 and res["skipped"]["n"] == 0
