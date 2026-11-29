"""回归锁：机制事件台账。

防的核心回归：
1. 空台账必须报 known=False（「未知」≠「没变」）—— 这是最容易退化的语义。
2. confirmed 事件必须硬性截断稳定窗口；suspected 只降级、不截断。
3. 非法输入必须拒绝，不能静默写脏台账。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from src.core.analysis import mechanism_event_ledger as mel


def _write(tmp: Path, events: list[dict]) -> Path:
    p = tmp / "me.json"
    p.write_text(json.dumps({"schema_version": "1.0", "events": events}, ensure_ascii=False),
                 encoding="utf-8")
    return p


def test_empty_ledger_is_unknown_not_clean() -> None:
    """⛔ 空台账 = 情况未知，绝不能被读成「机制从未变更」。"""
    w = mel.stable_window(events=[])
    assert w.known is False
    assert w.clean is True  # 没被截断
    assert w.start_date is None
    # 必须给出「未知」的限定语，而不是沉默
    text = mel.scope_statement(w)
    assert "未知" in text
    assert "台账为空" in text


def test_confirmed_event_truncates_window() -> None:
    evs = [
        mel.MechanismEvent("ME-0001", "2015-03-01", "ball_change", confidence=mel.CONFIRMED),
        mel.MechanismEvent("ME-0002", "2021-07-01", "machine_maintenance", confidence=mel.CONFIRMED),
    ]
    w = mel.stable_window(events=evs)
    assert w.known is True
    assert w.clean is False
    assert w.start_date == "2021-07-01"  # 取最近一次
    assert w.truncated_by is not None
    assert w.truncated_by["type"] == "machine_maintenance"
    assert w.n_confirmed_events == 2


def test_suspected_does_not_truncate() -> None:
    evs = [mel.MechanismEvent("ME-0001", "2022-01-01", "ball_change", confidence=mel.SUSPECTED)]
    w = mel.stable_window(events=evs)
    assert w.clean is True
    assert w.start_date is None
    assert w.n_suspected_events == 1
    assert any("未确认事件" in a for a in w.assumptions)


def test_scope_filter_affects_position() -> None:
    evs = [
        mel.MechanismEvent("ME-0001", "2020-01-01", "ball_change", scope="wan"),
        mel.MechanismEvent("ME-0002", "2020-06-01", "rule_change", scope="all"),
    ]
    assert len(mel.events_affecting("wan", evs)) == 2
    assert len(mel.events_affecting("ge", evs)) == 1  # 只有 scope=all 命中


def test_load_skips_invalid_entries(tmp_path: Path) -> None:
    p = _write(tmp_path, [
        {"date": "2020-01-01", "type": "ball_change"},
        {"date": "2020-02-01", "type": "不存在的类型"},
        {"type": "ball_change"},  # 缺日期
    ])
    evs = mel.load_events(p)
    assert len(evs) == 1
    assert evs[0].type == "ball_change"


def test_add_event_persists_and_validates(tmp_path: Path) -> None:
    p = tmp_path / "me2.json"
    p.write_text(json.dumps({"schema_version": "1.0", "events": []}), encoding="utf-8")

    ev = mel.add_event("2026-01-15", "ball_change", scope="all",
                       description="测试登记", path=p)
    assert ev.event_id == "ME-0001"

    raw = json.loads(p.read_text(encoding="utf-8"))
    assert len(raw["events"]) == 1
    assert raw["updated_at"]  # 必须打时间戳

    with pytest.raises(ValueError):
        mel.add_event("2026-01-15", "不存在的类型", path=p)
    with pytest.raises(ValueError):
        mel.add_event("2026/01/15", "ball_change", path=p)  # 日期格式错
    with pytest.raises(ValueError):
        mel.add_event("2026-01-15", "ball_change", scope="不存在的位", path=p)

    # 失败调用不得污染台账
    raw2 = json.loads(p.read_text(encoding="utf-8"))
    assert len(raw2["events"]) == 1


def test_missing_file_returns_empty_not_crash(tmp_path: Path) -> None:
    raw = mel.load_ledger(tmp_path / "not_exist.json")
    assert raw["events"] == []
    assert raw.get("_missing") is True
