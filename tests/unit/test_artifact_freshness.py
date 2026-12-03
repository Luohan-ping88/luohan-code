# -*- coding: utf-8 -*-
"""T-10 产物时效门控（artifact_freshness）单元测试（第十轮 2026-12-03 P2-2）。

覆盖：TTL 配置解析优先级、回滚开关、配置损坏回退、mtime 判定、校准矩阵集成。
"""
import json
import os
import time

import pytest

import src.core.evidence_guard as eg
import src.core.models.calibration_matrix as cm


@pytest.fixture(autouse=True)
def _reset_policy_cache():
    eg._POLICY_CACHE["mtime"] = None
    eg._POLICY_CACHE["policy"] = {}
    yield
    eg._POLICY_CACHE["mtime"] = None
    eg._POLICY_CACHE["policy"] = {}


def _touch_aged(path, days):
    ts = time.time() - days * 86400
    os.utime(path, (ts, ts))


class TestResolveMaxAgeDays:
    def test_policy_value_wins(self, monkeypatch):
        monkeypatch.setattr(
            eg, "load_artifact_freshness_policy",
            lambda: {"enabled": True, "calibration_matrix_max_age_days": 14},
        )
        assert eg.resolve_max_age_days("calibration_matrix_max_age_days", 45.0) == 14.0

    def test_disabled_falls_back_to_legacy(self, monkeypatch):
        monkeypatch.setattr(
            eg, "load_artifact_freshness_policy",
            lambda: {"enabled": False, "calibration_matrix_max_age_days": 14},
        )
        assert eg.resolve_max_age_days("calibration_matrix_max_age_days", 45.0) == 45.0

    def test_missing_key_falls_back_to_legacy(self, monkeypatch):
        monkeypatch.setattr(
            eg, "load_artifact_freshness_policy", lambda: {"enabled": True}
        )
        assert eg.resolve_max_age_days("unknown_key", 30.0) == 30.0

    def test_empty_policy_falls_back_to_legacy(self, monkeypatch):
        monkeypatch.setattr(eg, "load_artifact_freshness_policy", lambda: {})
        assert eg.resolve_max_age_days("calibration_matrix_max_age_days", 45.0) == 45.0

    def test_non_positive_value_falls_back(self, monkeypatch):
        monkeypatch.setattr(
            eg, "load_artifact_freshness_policy",
            lambda: {"enabled": True, "calibration_matrix_max_age_days": 0},
        )
        assert eg.resolve_max_age_days("calibration_matrix_max_age_days", 45.0) == 45.0

    def test_invalid_type_falls_back(self, monkeypatch):
        monkeypatch.setattr(
            eg, "load_artifact_freshness_policy",
            lambda: {"enabled": True, "calibration_matrix_max_age_days": "abc"},
        )
        assert eg.resolve_max_age_days("calibration_matrix_max_age_days", 45.0) == 45.0


class TestLoadPolicyFromConfig:
    def test_reads_section_and_caches_by_mtime(self, tmp_path, monkeypatch):
        cfg = tmp_path / "config" / "scheduler_config_v8.json"
        cfg.parent.mkdir(parents=True)
        cfg.write_text(
            json.dumps(
                {"artifact_freshness": {"enabled": True,
                                        "calibration_matrix_max_age_days": 14}}
            ),
            encoding="utf-8",
        )
        monkeypatch.setattr(eg, "ROOT", tmp_path)
        assert eg.load_artifact_freshness_policy()["calibration_matrix_max_age_days"] == 14
        # 命中缓存（同 mtime）
        assert eg.load_artifact_freshness_policy()["enabled"] is True

    def test_corrupt_config_returns_empty(self, tmp_path, monkeypatch):
        cfg = tmp_path / "config" / "scheduler_config_v8.json"
        cfg.parent.mkdir(parents=True)
        cfg.write_text("{not-json", encoding="utf-8")
        monkeypatch.setattr(eg, "ROOT", tmp_path)
        assert eg.load_artifact_freshness_policy() == {}

    def test_missing_config_returns_empty(self, tmp_path, monkeypatch):
        monkeypatch.setattr(eg, "ROOT", tmp_path)
        assert eg.load_artifact_freshness_policy() == {}


class TestIsArtifactFresh:
    def test_missing_is_not_fresh(self, tmp_path):
        assert eg.is_artifact_fresh(tmp_path / "nope.json", 14.0) is False

    def test_recent_is_fresh(self, tmp_path):
        p = tmp_path / "a.json"
        p.write_text("{}", encoding="utf-8")
        assert eg.is_artifact_fresh(p, 14.0) is True

    def test_old_is_not_fresh(self, tmp_path):
        p = tmp_path / "a.json"
        p.write_text("{}", encoding="utf-8")
        _touch_aged(p, 15)
        assert eg.is_artifact_fresh(p, 14.0) is False

    def test_boundary_within_ttl(self, tmp_path):
        p = tmp_path / "a.json"
        p.write_text("{}", encoding="utf-8")
        _touch_aged(p, 13.5)
        assert eg.is_artifact_fresh(p, 14.0) is True


def _write_matrix(path, days_old=0):
    path.write_text(
        json.dumps({"schema_version": "1.0", "knots": {"wan": {"x": [0, 1], "y": [0, 1]}},
                    "meta": {"n_periods": 100}}),
        encoding="utf-8",
    )
    if days_old:
        _touch_aged(path, days_old)


class TestCalibrationLoadDefaultTTL:
    def test_stale_matrix_rejected_under_tight_ttl(self, tmp_path, monkeypatch):
        p = tmp_path / "calibration_matrix.json"
        _write_matrix(p, days_old=39)
        monkeypatch.setattr(cm, "DEFAULT_CALIB_PATH", p)
        monkeypatch.setattr(
            eg, "load_artifact_freshness_policy",
            lambda: {"enabled": True, "calibration_matrix_max_age_days": 14},
        )
        assert cm.load_default() is None

    def test_stale_matrix_loaded_when_policy_disabled(self, tmp_path, monkeypatch):
        p = tmp_path / "calibration_matrix.json"
        _write_matrix(p, days_old=39)
        monkeypatch.setattr(cm, "DEFAULT_CALIB_PATH", p)
        monkeypatch.setattr(
            eg, "load_artifact_freshness_policy",
            lambda: {"enabled": False, "calibration_matrix_max_age_days": 14},
        )
        obj = cm.load_default()
        assert obj is not None
        assert obj._knots

    def test_fresh_matrix_loaded(self, tmp_path, monkeypatch):
        p = tmp_path / "calibration_matrix.json"
        _write_matrix(p, days_old=1)
        monkeypatch.setattr(cm, "DEFAULT_CALIB_PATH", p)
        monkeypatch.setattr(
            eg, "load_artifact_freshness_policy",
            lambda: {"enabled": True, "calibration_matrix_max_age_days": 14},
        )
        assert cm.load_default() is not None

    def test_explicit_max_age_overrides_config(self, tmp_path, monkeypatch):
        p = tmp_path / "calibration_matrix.json"
        _write_matrix(p, days_old=39)
        monkeypatch.setattr(cm, "DEFAULT_CALIB_PATH", p)
        monkeypatch.setattr(
            eg, "load_artifact_freshness_policy",
            lambda: {"enabled": True, "calibration_matrix_max_age_days": 14},
        )
        # 显式传 60 天 → 覆盖配置的 14 天
        assert cm.load_default(max_age_days=60) is not None
