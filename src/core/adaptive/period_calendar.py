"""排列五开奖日历 / 期号安全推算 / 新鲜度闸门 (B+H 合并)。

设计（2026-09-03 定型，见 results/suspension_calendar_audit_20260903.md）：

1. 期号格式 ``YYYYNNN``，每年内 seq 严格 +1，跨年重置 ``YYYY001``。
2. **关键语义**：目标期号的「年前缀」= 该目标期**实际开奖日**的年份，
   而非 latest 年份 +1。因此 2026-12-31 当晚 22:00 周期（当年最后一天）
   预测的目标 = 2027-01-01 开奖 → ``2027001``（不是错误值 2026353）。
3. ``compute_next_period`` 用「下一个开奖日」推算，天然处理跨年，且无需预先
   知道某年最大 seq（旧写法 ``str(int(latest)+1)`` 在年末边界算错）。
4. ``assess_freshness`` 实现 B+H 合并闸门：
   - HOLD：本地数据落后于「今天应开期号」→ 多为断网回退 → 不应产出回溯预测。
   - FRESH：本地 == 期望 → 新鲜，正常预测。
   - ALERT：本地领先于现实 → 异常（多为系统时钟偏差）。

休市日历来自 ``config/draw_calendar.json``（由数据驱动生成，绝不硬编码"14天/年"）。
"""
from __future__ import annotations

import json
import logging  # noqa: F401  # 保留：改动前供 logging.getLogger 使用，避免删除引入未知依赖
from datetime import date, datetime, timedelta
from pathlib import Path

from src.core.utils.logger import get_logger
from src.core.utils.time_utils import now_utc8, parse_iso_aware

# ---------------------------------------------------------------------------
# 日历加载（模块级缓存，避免每周期重复读盘）
# ---------------------------------------------------------------------------
_DRAW_CALENDAR: dict | None = None
_CALENDAR_PATH = (
    Path(__file__).resolve().parents[3] / "config" / "draw_calendar.json"
)


def load_draw_calendar(path: str | None = None) -> dict:
    """读取开奖日历；文件缺失/损坏时回退为空日历（=每天都开奖，最宽松）。"""
    global _DRAW_CALENDAR
    if _DRAW_CALENDAR is not None:
        return _DRAW_CALENDAR
    p = Path(path) if path else _CALENDAR_PATH
    try:
        with open(p, "r", encoding="utf-8") as f:
            cal = json.load(f)
        if not isinstance(cal, dict) or "suspensions" not in cal:
            cal = {"suspensions": []}
    except (OSError, json.JSONDecodeError):
        cal = {"suspensions": []}
    _DRAW_CALENDAR = cal
    return cal


def _suspension_ranges(cal: dict):
    """解析日历 suspensions 配置为 (start, end) 日期区间列表；非法条目跳过并留痕。"""

    out = []
    for s in cal.get("suspensions", []):
        try:
            start = date.fromisoformat(s["start"])
            end = date.fromisoformat(s["end"])
        except (KeyError, ValueError, TypeError):
            # 【O-32 A-03 2026-09-30】迁移至 PL5 命名空间：原 __name__ logger 的 INFO
            # 被 root handler（WARNING 级）静默丢弃；DetailFormatter 剥离 "PL5." 前缀后
            # 渲染标签与本迁移前逐字符相同。
            get_logger(__name__).warning('[silent-except] src/core/adaptive/period_calendar.py:L58 in _suspension_ranges: (KeyError, ValueError, TypeError) 异常被静默吞掉，已留痕', exc_info=True)
            continue
        out.append((start, end))
    return out


# ---------------------------------------------------------------------------
# 日期工具
# ---------------------------------------------------------------------------
def _to_date(v) -> date:
    """接受 'YYYY-MM-DD' 字符串 / date / datetime，统一成 date。"""
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    s = str(v).strip()
    return parse_iso_aware(s[:10], fmt="%Y-%m-%d").date()


def is_draw_day(d: date, cal: dict | None = None) -> bool:
    """d 是否为开奖日（不在任何休市区间内）。"""
    if cal is None:
        cal = load_draw_calendar()
    for (s, e) in _suspension_ranges(cal):
        if s <= d <= e:
            return False
    return True


def next_draw_date_after(d: date, cal: dict | None = None) -> date:
    """返回 d 之后第一个开奖日（跳过休市区间）。"""
    if cal is None:
        cal = load_draw_calendar()
    nd = d + timedelta(days=1)
    while not is_draw_day(nd, cal):
        nd += timedelta(days=1)
    return nd


def seq_within_year(d: date, cal: dict | None = None) -> int:
    """d 是当年第几个开奖日（1-based，含 d 当天）。"""
    if cal is None:
        cal = load_draw_calendar()
    cnt = 0
    cur = date(d.year, 1, 1)
    while cur <= d:
        if is_draw_day(cur, cal):
            cnt += 1
        cur += timedelta(days=1)
    return cnt


# ---------------------------------------------------------------------------
# 核心：日历安全 next_period
# ---------------------------------------------------------------------------
def compute_next_period(
    latest_period,
    latest_date=None,
    calendar: dict | None = None,
) -> str:
    """返回 latest_period 的下一期号（``YYYYNNN`` 字符串）。

    - 有 latest_date：用「下一个开奖日」推算（跨年正确，2026-12-31 → 2027001）。
    - 无 latest_date 或异常：回退到旧写法 ``str(int(latest)+1)``（非退化、不会更差）。
    """
    lp = str(int(latest_period))
    if latest_date is None:
        return str(int(lp) + 1)
    try:
        d = _to_date(latest_date)
        nd = next_draw_date_after(d, calendar)
        return f"{nd.year}{seq_within_year(nd, calendar):03d}"
    except Exception:  # 边界统一捕获全部异常（兜底）
        # 任意异常都不应阻断日循环：回退到与历史一致的行为
        return str(int(lp) + 1)


# ---------------------------------------------------------------------------
# B+H 合并新鲜度闸门
# ---------------------------------------------------------------------------
FRESH = "FRESH"
HOLD = "HOLD"
ALERT = "ALERT"


def reference_date_for_draw(now: datetime | None = None) -> date:
    """用于新鲜度判定的「参考开奖日」。

    开奖在每天 21:25。若当前时刻早于 21:25，则「今天的开奖尚未发生」，
    参考日取昨天；否则取今天。这样即使周期因延迟在 00:30 才跑，也不会把
    正常的「昨天开奖」误判为陈旧（避免误 HOLD）。
    """
    if now is None:
        now = now_utc8()
    draw_cutoff = now.replace(hour=21, minute=25, second=0, microsecond=0)
    if now < draw_cutoff:
        return (now - timedelta(days=1)).date()
    return now.date()


def expected_latest_period_date(run_date: date, cal: dict | None = None) -> date:
    """run_date 当天/之前最后一次开奖的日期（休市日自然落到休市前最后一天）。"""
    if cal is None:
        cal = load_draw_calendar()
    d = run_date
    guard = 0
    while not is_draw_day(d, cal):
        d -= timedelta(days=1)
        guard += 1
        if guard > 400:  # 防御：日历异常时不死循环
            break
    return d


def assess_freshness(
    local_latest_date,
    run_date: date | None = None,
    calendar: dict | None = None,
) -> str:
    """比较本地数据末期号开奖日期 vs 期望末期号开奖日期。

    返回 FRESH / HOLD / ALERT（见模块 docstring）。
    """
    if calendar is None:
        calendar = load_draw_calendar()
    ld = _to_date(local_latest_date)
    if run_date is None:
        run_date = reference_date_for_draw()
    elif isinstance(run_date, str):
        run_date = _to_date(run_date)
    exp_date = expected_latest_period_date(run_date, calendar)
    if ld < exp_date:
        return HOLD
    if ld == exp_date:
        return FRESH
    return ALERT
