# -*- coding: utf-8 -*-
"""T-09 周级自动特征发现接线单元测试（第九轮 2026-12-03 新增）。

覆盖：周期去重锁、历史量门槛、调用参数、默认关闭时不触发。所有发现逻辑均 mock，
不读生产 logs、不跑真实 GBDT。
"""
import json
import time

import pytest

import scripts.prediction_archive as pa
from scripts.prediction_archive import (
    _fd_mark_run,
    _fd_should_run,
    _run_weekly_feature_discovery,
)


@pytest.fixture
def _isolated_lock(tmp_path, monkeypatch):
    lock = tmp_path / "feature_discovery_last_run.json"
    monkeypatch.setattr(pa, "_fd_last_run_path", lambda: lock)
    return lock


class TestFeatureDiscoveryCadence:
    def test_no_lock_should_run(self, _isolated_lock):
        assert _fd_should_run(7) is True

    def test_recent_lock_skips(self, _isolated_lock):
        _fd_mark_run("2026300")
        assert _fd_should_run(7) is False

    def test_old_lock_reruns(self, _isolated_lock):
        _isolated_lock.write_text(
            json.dumps({"period": "2026001", "ts": time.time() - 8 * 86400}),
            encoding="utf-8",
        )
        assert _fd_should_run(7) is True

    def test_corrupt_lock_treated_as_due(self, _isolated_lock):
        _isolated_lock.write_text("not json", encoding="utf-8")
        assert _fd_should_run(7) is True

    def test_mark_run_writes_period_and_ts(self, _isolated_lock):
        _fd_mark_run("2026300")
        rec = json.loads(_isolated_lock.read_text(encoding="utf-8"))
        assert rec["period"] == "2026300"
        assert rec["ts"] > 0


def _fake_history(n=801):
    return {p: {"wan": p % 10, "qian": (p + 1) % 10, "bai": (p + 2) % 10,
                "shi": (p + 3) % 10, "ge": (p + 4) % 10} for p in range(1, n + 1)}


class TestRunWeeklyFeatureDiscovery:
    def test_skips_when_recent(self, _isolated_lock, monkeypatch):
        _fd_mark_run("2026300")
        called = {"v": False}

        def fake_run(*a, **k):
            called["v"] = True
            return []

        monkeypatch.setattr(
            "src.core.features.auto_feature_learner.run_auto_feature_discovery", fake_run
        )
        _run_weekly_feature_discovery({"feature_discovery_week_interval_days": 7})
        assert called["v"] is False

    def test_runs_when_due_and_marks_lock(self, _isolated_lock, monkeypatch):
        monkeypatch.setattr(
            "src.core.adaptive.pl5_morphology_features._load_history", _fake_history
        )
        captured = {}

        def fake_run(df, y_by_pos, base_feature_cols, **kwargs):
            captured["base"] = list(base_feature_cols)
            captured["positions"] = kwargs.get("positions")
            captured["max_candidates"] = kwargs.get("max_candidates")
            captured["n_rows"] = len(df)
            return []

        monkeypatch.setattr(
            "src.core.features.auto_feature_learner.run_auto_feature_discovery", fake_run
        )
        _run_weekly_feature_discovery({
            "feature_discovery_week_interval_days": 7,
            "feature_discovery_min_history": 800,
            "feature_discovery_max_candidates": 200,
        })
        assert captured["base"] == ["wan", "qian", "bai", "shi", "ge"]
        assert captured["positions"] == ["wan", "qian", "bai", "shi", "ge"]
        assert captured["max_candidates"] == 200
        assert captured["n_rows"] == 801
        # 成功后落去重锁
        rec = json.loads(_isolated_lock.read_text(encoding="utf-8"))
        assert rec["period"] == "801"

    def test_skips_when_history_insufficient(self, _isolated_lock, monkeypatch):
        monkeypatch.setattr(
            "src.core.adaptive.pl5_morphology_features._load_history",
            lambda: _fake_history(n=100),
        )
        called = {"v": False}

        def fake_run(*a, **k):
            called["v"] = True
            return []

        monkeypatch.setattr(
            "src.core.features.auto_feature_learner.run_auto_feature_discovery", fake_run
        )
        _run_weekly_feature_discovery({
            "feature_discovery_week_interval_days": 7,
            "feature_discovery_min_history": 800,
        })
        assert called["v"] is False
        # 未达门槛不应写锁
        assert not _isolated_lock.exists()
