"""时区统一入口（Phase 3 / TZ-02）。

全系统统一使用 Asia/Shanghai (+08:00) 时区感知时间，消除 naive datetime 在跨年 /
22:00 结算边界与持久化时区不一致导致的隐患。所有时间戳落盘应带 +08:00 后缀
（见 TZ-03）。

设计要点
--------
- ``now_utc8``：当前 +08:00 时区感知时间，替换 ``datetime.now()``。
- ``to_utc8``：将任意 datetime 归一到 +08:00 感知；naive 视为东八区，aware 保持瞬时不变
  （用于比较边界的兜底归一，避免 aware/naive 比较抛 TypeError）。
- ``parse_iso_aware``：解析时间字符串为 +08:00 感知 datetime，naive 结果视为东八区。

环境变量 ``PL5_TZ`` 可覆盖默认时区（默认 ``Asia/Shanghai``），便于测试与部署调整。
本模块仅依赖标准库，无项目内导入，避免循环依赖。
"""

from __future__ import annotations

import os
from datetime import UTC, datetime

try:  # Python 3.9+
    from zoneinfo import ZoneInfo
except Exception:  # pragma: no cover -- 极旧解释器兜底  # ZoneInfo 不可用时兜底
    ZoneInfo = None  # type: ignore[assignment]

PL5_TZ_NAME = "Asia/Shanghai"


def _pl5_tz():
    """解析生效时区；默认 Asia/Shanghai，允许 PL5_TZ 覆盖；解析失败回退 UTC。"""
    name = os.environ.get("PL5_TZ", PL5_TZ_NAME)
    if ZoneInfo is not None:
        try:
            return ZoneInfo(name)
        except Exception:  # 时区名解析失败兜底 UTC
            return UTC
    return UTC


def now_utc8() -> datetime:
    """返回当前 Asia/Shanghai 时区感知时间（替换 ``datetime.now()``）。

    Returns:
        带 ``+08:00`` 时区信息的 ``datetime``。
    """
    return datetime.now(_pl5_tz())


def to_utc8(dt: datetime | None) -> datetime | None:
    """将任意 datetime 归一到 +08:00 感知。

    - ``None`` 直接透传。
    - naive 视为东八区（补 ``+08:00``）。
    - aware 保持瞬时不变，仅转换到 +08:00 墙钟（``astimezone``）。

    用于比较边界的兜底归一，避免 ``can't compare offset-naive and offset-aware``。
    """
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=_pl5_tz())
    return dt.astimezone(_pl5_tz())


def parse_iso_aware(s: str, fmt: str | None = None) -> datetime:
    """解析时间字符串为 +08:00 感知 datetime。

    Args:
        s: 时间字符串。
        fmt: 可选 ``strptime`` 格式；为 ``None`` 时尝试 ISO-8601（``fromisoformat``）。

    Returns:
        naive 结果视为东八区，统一返回带 ``+08:00`` 的感知 datetime。
    """
    if fmt is not None:
        dt = datetime.strptime(s, fmt)  # 后续 L82 统一 attach +08:00，非遗留 naive
    else:
        dt = datetime.fromisoformat(s)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=_pl5_tz())
    return dt
