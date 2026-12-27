"""analyze_and_send 纯 helper 的异常边界测试。

补齐 2026-12-27 宽泛 except 收窄时新增的「留痕分支」覆盖，确保诊断日志本身
被真实执行（不是新增死代码），同时锁死「异常一律降级、绝不外抛」的语义。
"""

from __future__ import annotations

from src.app.analyze_and_send import _normalize_predicted_at, _read_predicted_at_from_logs


def test_normalize_invalid_iso_string_returns_none():
    assert _normalize_predicted_at("not-a-date") is None


def test_normalize_overflow_timestamp_returns_none():
    # fromtimestamp(inf) → OverflowError/ValueError，走外层留痕后返回 None
    assert _normalize_predicted_at(float("inf")) is None


def test_normalize_non_scalar_value_returns_none():
    assert _normalize_predicted_at(object()) is None


def test_normalize_accepts_datetime_and_timestamp():
    from datetime import datetime

    assert _normalize_predicted_at(datetime(2026, 1, 2, 3, 4, 5)) == "2026-01-02T03:04:05"
    assert _normalize_predicted_at(0) is not None


def test_read_predicted_at_non_numeric_period_returns_none(tmp_path):
    assert _read_predicted_at_from_logs(tmp_path, "abc", "precomputed_reuse") is None


def test_read_predicted_at_bad_logs_dir_returns_none():
    # Path(None) → TypeError，走兜底留痕后返回 None（不阻断邮件/归档主链）
    assert _read_predicted_at_from_logs(None, "2026001", "precomputed_reuse") is None


def test_read_predicted_at_ignores_non_reuse_source(tmp_path):
    assert _read_predicted_at_from_logs(tmp_path, "2026001", "instant_inference") is None
