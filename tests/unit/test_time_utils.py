"""Phase 3 / TZ-02 时区工具单元测试（T-01）。

验证 ``src.core.utils.time_utils`` 的时区感知与幂等性：
- ``now_utc8`` 返回 +08:00 感知时间；
- ``to_utc8`` 对 naive 补 +08、对 aware 保持瞬时不变（仅墙钟转 +08）；
- ``parse_iso_aware`` 解析带/不带格式的时间字符串并补 +08；
- ``PL5_TZ`` 环境变量可覆盖默认时区；
- ``None`` 透传。
"""

import os

import pytest
from datetime import datetime, timezone

from src.core.utils.time_utils import now_utc8, to_utc8, parse_iso_aware, PL5_TZ_NAME


def test_now_utc8_is_aware_and_shanghai():
    dt = now_utc8()
    assert dt.tzinfo is not None
    # 默认时区为 Asia/Shanghai (+08:00)
    assert dt.utcoffset().total_seconds() == 8 * 3600


def test_to_utc8_on_naive_attaches_plus8():
    naive = datetime(2026, 9, 12, 22, 0, 0)
    conv = to_utc8(naive)
    assert conv.tzinfo is not None
    assert conv.utcoffset().total_seconds() == 8 * 3600
    # 墙钟值保持不变
    assert (conv.year, conv.month, conv.day, conv.hour) == (2026, 9, 12, 22)


def test_to_utc8_on_aware_utc_preserves_instant():
    utc = datetime(2026, 9, 12, 14, 0, 0, tzinfo=timezone.utc)
    conv = to_utc8(utc)
    # 14:00 UTC == 22:00 +08，瞬时一致
    assert conv.hour == 22
    assert conv.utcoffset().total_seconds() == 8 * 3600
    # 与原始 UTC 瞬时相等
    assert conv.astimezone(timezone.utc) == utc


def test_to_utc8_none_passthrough():
    assert to_utc8(None) is None


def test_parse_iso_aware_with_fmt():
    dt = parse_iso_aware("2026-09-12 22:00:00", "%Y-%m-%d %H:%M:%S")
    assert dt.tzinfo is not None
    assert dt.utcoffset().total_seconds() == 8 * 3600
    assert dt.hour == 22


def test_parse_iso_aware_iso_format():
    dt = parse_iso_aware("2026-09-12T22:00:00")
    assert dt.tzinfo is not None
    assert dt.utcoffset().total_seconds() == 8 * 3600


def test_pl5_tz_env_override(monkeypatch):
    monkeypatch.setenv("PL5_TZ", "UTC")
    # 重新导入模块以读取环境变量（模块级缓存了 _pl5_tz 闭包，需重载）
    import importlib
    import src.core.utils.time_utils as tu

    importlib.reload(tu)
    dt = tu.now_utc8()
    assert dt.utcoffset().total_seconds() == 0
    # 还原，避免影响后续测试
    monkeypatch.setenv("PL5_TZ", PL5_TZ_NAME)
    importlib.reload(tu)


def test_aware_naive_comparison_no_typeerror():
    # 修复前 naive vs aware 比较会抛 TypeError；归一后应可比较
    a = now_utc8()
    b = to_utc8(datetime(2026, 9, 12, 22, 0, 0))
    # 比较不抛异常
    _ = a >= b
