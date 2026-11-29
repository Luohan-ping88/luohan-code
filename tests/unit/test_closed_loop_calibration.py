"""闭环阈值标定单测（方案C：只读分析 + 样本门槛 + 建议不落盘）。

所有输入写 tmp_path，不碰生产 logs/ / models/ / config/。
"""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

_HERE = Path(__file__).resolve()
ROOT = _HERE.parents[2]
CALIBRATOR = ROOT / "scripts" / "supervisor" / "calibrate_closed_loop.py"


@pytest.fixture(scope="module")
def mod():
    spec = importlib.util.spec_from_file_location("calibrate_closed_loop", str(CALIBRATOR))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def _rec(cycle: int, verifications: list[dict]) -> dict:
    return {"cycle": str(cycle), "verifications": verifications}


def _v(action: str, status: str, *, edge=None, detail: str = "") -> dict:
    evidence: dict = {}
    if edge is not None:
        evidence["edge_detected"] = edge
    return {
        "action": action,
        "status": status,
        "detail": detail,
        "evidence": evidence,
    }


class TestHelpers:
    def test_runs_counts_consecutive_true(self, mod):
        assert mod._runs([True, True, False, True, True, True]) == [2, 3]

    def test_runs_empty_and_all_false(self, mod):
        assert mod._runs([]) == []
        assert mod._runs([False, False]) == []

    def test_percentile_nearest_rank(self, mod):
        assert mod._percentile_nearest_rank([], 90) is None
        assert mod._percentile_nearest_rank([5], 90) == 5
        # 4 个值取 P90：ceil(3.6)-1 = 3 → 最大值
        assert mod._percentile_nearest_rank([1, 2, 3, 4], 90) == 4


class TestAnalyze:
    def test_insufficient_samples_keeps_thresholds(self, mod):
        records = [
            _rec(1, [_v("validate_signal", "verified", edge=False)]),
            _rec(2, [_v("validate_signal", "verified", edge=False)]),
        ]
        result = mod.analyze(records, min_samples=20)
        assert result["samples"]["sufficient"] is False
        assert result["suggested"] == result["current"]
        assert result["basis"] == []

    def test_effectiveness_and_counts(self, mod):
        records = [
            _rec(1, [_v("collect_more_data", "verified")]),
            _rec(2, [_v("collect_more_data", "verified")]),
            _rec(3, [_v("collect_more_data", "verified")]),
            _rec(4, [_v("collect_more_data", "verified")]),
            _rec(5, [_v("collect_more_data", "failed")]),
        ]
        result = mod.analyze(records, min_samples=3)
        stat = result["actions"]["collect_more_data"]
        assert stat["verified"] == 4
        assert stat["failed"] == 1
        assert stat["effectiveness"] == 0.8
        assert result["samples"]["evaluated"] == 5

    def test_bad_runs_drive_failure_threshold(self, mod):
        pattern: list[bool] = []
        for run in (2, 3, 4, 5, 6):
            pattern += [True] * run + [False]
        verifications = []
        for bad in pattern:
            status = "failed" if bad else "verified"
            verifications.append(_v("collect_more_data", status))
        result = mod.analyze([_rec(1, verifications)], min_samples=20)
        assert result["samples"]["sufficient"] is True
        # 坏链 [2,3,4,5,6] 共 5 段，P90 → 6，clamp 上限 6
        assert result["suggested"]["breaker.failure_threshold"] == 6
        assert any("failure_threshold" in b for b in result["basis"])

    def test_no_edge_runs_drive_no_edge_threshold(self, mod):
        verifications = []
        # 无 edge 链 [2,3,4,5,6] + 充足样本
        for run in (2, 3, 4, 5, 6):
            verifications += [_v("validate_signal", "verified", edge=False)] * run
            verifications.append(_v("validate_signal", "verified", edge=True))
        result = mod.analyze([_rec(1, verifications)], min_samples=20)
        # 链长 P90（5 段）→ 6，clamp 上限 6
        assert result["suggested"]["verify.no_edge_threshold"] == 6
        assert any("no_edge_threshold" in b for b in result["basis"])

    def test_pending_gaps_suggest_pending_max_cycles(self, mod):
        verifications = [
            _v("collect_more_data", "ineffective", detail="连续 4 周期未见生效（阈值 2）"),
            _v("collect_more_data", "ineffective", detail="连续 5 周期未见生效（阈值 2）"),
            _v("collect_more_data", "ineffective", detail="连续 3 周期未见生效（阈值 2）"),
        ] + [_v("collect_more_data", "verified")] * 17
        result = mod.analyze([_rec(1, verifications)], min_samples=20)
        # 间距 [3,4,5] 的 P90 → 5，clamp 上限 5
        assert result["suggested"]["verify.pending_max_cycles"] == 5
        assert any("pending_max_cycles" in b for b in result["basis"])

    def test_empty_records_graceful(self, mod):
        result = mod.analyze([])
        assert result["samples"]["total_events"] == 0
        assert result["samples"]["sufficient"] is False
        assert result["actions"] == {}
        assert result["suggested"] == result["current"]


class TestCli:
    def test_json_output_and_zero_writes(self, mod, tmp_path, capsys):
        ledger = tmp_path / "vl.jsonl"
        ledger.write_text(
            json.dumps(_rec(1, [_v("validate_signal", "verified", edge=False)])) + "\n",
            encoding="utf-8",
        )
        before = sorted(p.name for p in tmp_path.iterdir())
        code = mod.main(["--root", str(tmp_path), "--verify-ledger-path", str(ledger),
                         "--min-samples", "20", "--json"])
        assert code == 0
        out = capsys.readouterr().out
        payload = json.loads(out)
        assert payload["samples"]["sufficient"] is False
        assert payload["suggested"] == payload["current"]
        # 只读：调用前后 tmp_path 文件集合不变
        after = sorted(p.name for p in tmp_path.iterdir())
        assert after == before

    def test_missing_ledger_degrades(self, mod, tmp_path, capsys):
        code = mod.main(["--root", str(tmp_path), "--min-samples", "20"])
        assert code == 0
        assert "暂不建议调阈值" in capsys.readouterr().out
