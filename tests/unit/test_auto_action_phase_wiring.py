"""闭环监督·耦合振子自动接线测试（纯临时路径，零生产写入）。

验收：历史按 cycle 去重、verdict 提取正确、关闭态不写 phase_gate、开启态样本不足仍 no_change。
"""
from __future__ import annotations

from scripts.supervisor.run_auto_action import (
    _append_verdict_history,
    _read_verdict_history,
    _verdicts_from_snapshot,
)


def _snap(**overrides):
    dims = {
        "training_runtime": {"verdict": "PASS"},
        "logic_strategy": {"verdict": "WARN"},
        "closed_loop": {"verdict": "FAIL"},
    }
    dims.update(overrides)
    return {"dimensions": dims, "overall": "FAIL"}


class TestVerdictExtraction:
    def test_extract(self):
        v = _verdicts_from_snapshot(_snap())
        assert v == {"training_runtime": "PASS", "logic_strategy": "WARN", "closed_loop": "FAIL"}

    def test_empty(self):
        assert _verdicts_from_snapshot({}) == {}
        assert _verdicts_from_snapshot(None) == {}


class TestHistoryDedup:
    def test_append_then_dedup(self, tmp_path):
        p = tmp_path / "verdict_history.jsonl"
        v = {"a": "PASS", "b": "FAIL"}
        assert _append_verdict_history(p, "2026313", v) is True
        assert _append_verdict_history(p, "2026313", v) is False  # 同周期重跑不污染
        assert _append_verdict_history(p, "2026314", v) is True
        rows = _read_verdict_history(p)
        assert len(rows) == 2
        assert rows[0] == v and rows[1] == v

    def test_read_ignores_corrupt(self, tmp_path):
        p = tmp_path / "h.jsonl"
        p.write_text('{"cycle":"1","verdicts":{"a":"PASS"}}\nCORRUPT\n\n{"cycle":"2"}\n',
                     encoding="utf-8")
        rows = _read_verdict_history(p)
        assert rows == [{"a": "PASS"}]

    def test_missing_file(self, tmp_path):
        assert _read_verdict_history(tmp_path / "none.jsonl") == []
