"""云端定时执行策略：方案 A（云主机常开）与方案 B（GitHub Actions 兜底）共用的纯判定逻辑。

设计原则
--------
1. 纯函数：不读文件、不取系统时区，所有时间由调用方传入；
2. 固定时区 +08:00（与 ``scripts/prediction_archive.py`` 的 ARCHIVE_LOCAL_TZ 一致），
   跨机器、跨 CI 判定结果可复现；
3. 只回答两个问题：
   - 最近一轮是否健康（无记录 / 未收尾 / 断档 / 退出码非 0）；
   - 今天这一轮是否需要补跑（计划时刻已过，且当天没有 start 记录）。

背景：原先执行绑定在本机 Windows 计划任务上（WakeToRun=False、Interactive 登录、
无开机自启），机器关机或停在登录界面就静默漏跑，且 2026-12-14 实测
``StartWhenAvailable=True`` 并未真正补跑。云端方案必须自己给出可验证的判定，
而不是依赖调度器的"应该会跑"。
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

# 固定业务时区（PL5 全机单时区），刻意不取 astimezone()，避免宿主机/CI 时区漂移。
LOCAL_TZ = timezone(timedelta(hours=8), "UTC+08:00")

# 日循环每天一轮；超过 26h 没有成功收尾即视为断档（留 2h 给单轮超时收尾）。
DEFAULT_MAX_AGE_HOURS = 26.0
# 云端默认 01:00（Asia/Shanghai）触发，与历史日循环一致。
DEFAULT_SCHEDULE_HOUR = 1
# 到点后留 30 分钟余量再判"今天没跑"，避免整点抖动误判。
DEFAULT_GRACE_MINUTES = 30


def to_local(value: datetime | None) -> datetime | None:
    """把可能为 naive 的时间统一到 +08:00。None 原样返回。"""
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=LOCAL_TZ)
    return value.astimezone(LOCAL_TZ)


def parse_ts(text: object) -> datetime | None:
    """解析 ISO8601 时间字符串；失败返回 None（不抛错）。"""
    if not isinstance(text, str) or not text.strip():
        return None
    raw = text.strip().replace("Z", "+00:00")
    try:
        return to_local(datetime.fromisoformat(raw))
    except ValueError:
        return None


def parse_history(text: str) -> list[dict]:
    """逐行解析 JSONL 历史；空行/坏行/非对象行直接跳过，保留顺序。"""
    records: list[dict] = []
    for line in (text or "").splitlines():
        line = line.strip().lstrip("\ufeff")
        if not line:
            continue
        try:
            rec = json.loads(line)
        except (TypeError, ValueError):
            continue
        if isinstance(rec, dict):
            records.append(rec)
    return records


def _start_time(rec: dict) -> datetime | None:
    return parse_ts(rec.get("started_at"))


def _finish_time(rec: dict) -> datetime | None:
    return parse_ts(rec.get("finished_at")) or parse_ts(rec.get("started_at"))


def latest_run(records: list[dict], now: datetime | None = None) -> dict:
    """取最近一条 start 与最近一条 finish，合成"最近一轮"摘要。

    传入 ``now`` 时忽略晚于它的记录——否则用 ``--now`` 回放历史时，
    "未来"的记录会被当成已发生，判定出负的 age 或误判"今天已跑"。
    """
    now_local = to_local(now)
    last_start = None
    last_finish = None
    for rec in records:
        event = rec.get("event")
        if event == "start":
            ts = _start_time(rec)
            if ts is None or (now_local is not None and ts > now_local):
                continue
            last_start = {"at": ts, "pid": rec.get("pid")}
        elif event == "finish":
            ts = _finish_time(rec)
            if ts is None or (now_local is not None and ts > now_local):
                continue
            last_finish = {
                "at": ts,
                "exit_code": rec.get("exit_code"),
                "error": rec.get("error"),
                "duration_sec": rec.get("duration_sec"),
            }
    return {"start": last_start, "finish": last_finish}


def evaluate_last_run(
    records: list[dict],
    now: datetime | None = None,
    max_age_hours: float = DEFAULT_MAX_AGE_HOURS,
) -> dict:
    """判定最近一轮健康度。

    Returns:
        {"ok", "reason", "age_hours", "exit_code", "last_started_at",
         "last_finished_at", "error"}
        reason ∈ {ok, no_history, no_finish, stale, failed}
    """
    now_local = to_local(now) or datetime.now(LOCAL_TZ)
    run = latest_run(records, now=now_local)
    start = run["start"]
    finish = run["finish"]

    result = {
        "ok": False,
        "reason": "",
        "age_hours": None,
        "exit_code": None,
        "last_started_at": None,
        "last_finished_at": None,
        "error": None,
    }
    if start is not None:
        result["last_started_at"] = start["at"].isoformat()
    if finish is None:
        result["reason"] = "no_history" if start is None else "no_finish"
        return result

    result["last_finished_at"] = finish["at"].isoformat()
    result["exit_code"] = finish["exit_code"]
    result["error"] = finish["error"]
    age = (now_local - finish["at"]).total_seconds() / 3600.0
    result["age_hours"] = round(age, 2)

    if age > max_age_hours:
        result["reason"] = "stale"
        return result
    if finish["exit_code"] != 0:
        result["reason"] = "failed"
        return result

    result["ok"] = True
    result["reason"] = "ok"
    return result


def evaluate_catch_up(
    records: list[dict],
    now: datetime | None = None,
    schedule_hour: int = DEFAULT_SCHEDULE_HOUR,
    grace_minutes: int = DEFAULT_GRACE_MINUTES,
) -> dict:
    """判定今天是否需要补跑。

    Returns:
        {"needed", "reason", "today", "scheduled_at", "today_started_at"}
        reason ∈ {before_schedule, already_started_today, missed_today}
    """
    now_local = to_local(now) or datetime.now(LOCAL_TZ)
    today = now_local.date()
    scheduled = now_local.replace(
        hour=int(schedule_hour), minute=0, second=0, microsecond=0
    )
    deadline = scheduled + timedelta(minutes=int(grace_minutes))

    started_today = None
    for rec in records:
        if rec.get("event") != "start":
            continue
        ts = _start_time(rec)
        if ts is None or ts.date() != today:
            continue
        if ts > now_local:
            # 用 --now 回放时，晚于 now 的记录尚未发生，不能算"今天已跑"。
            continue
        if started_today is None or ts > started_today:
            started_today = ts

    result = {
        "needed": False,
        "reason": "",
        "today": today.isoformat(),
        "scheduled_at": scheduled.isoformat(),
        "today_started_at": None if started_today is None else started_today.isoformat(),
    }
    if now_local < deadline:
        result["reason"] = "before_schedule"
        return result
    if started_today is not None:
        result["reason"] = "already_started_today"
        return result
    result["needed"] = True
    result["reason"] = "missed_today"
    return result


def heartbeat_records(heartbeat: dict) -> list[dict]:
    """把心跳字典还原成 start/finish 记录，复用 ``evaluate_last_run`` 判定。

    方案 B 在 CI 里拿不到 logs/（未入库），只能读心跳；用同一套判定避免两套口径。
    """
    if not isinstance(heartbeat, dict):
        return []
    records: list[dict] = []
    if parse_ts(heartbeat.get("last_started_at")) is not None:
        records.append({"event": "start", "started_at": heartbeat.get("last_started_at")})
    if parse_ts(heartbeat.get("last_finished_at")) is not None:
        records.append(
            {
                "event": "finish",
                "finished_at": heartbeat.get("last_finished_at"),
                "exit_code": heartbeat.get("exit_code"),
                "error": heartbeat.get("error"),
                "duration_sec": heartbeat.get("duration_sec"),
            }
        )
    return records


def decide_run(
    records: list[dict],
    now: datetime | None = None,
    schedule_hour: int = DEFAULT_SCHEDULE_HOUR,
    grace_minutes: int = DEFAULT_GRACE_MINUTES,
    force: bool = False,
    max_age_hours: float = DEFAULT_MAX_AGE_HOURS,
) -> dict:
    """把"补跑判定 + 最近一轮健康度"合成执行决策（供 guard_run.py 使用）。

    Returns:
        {"run": bool, "reason": str, "exit_code": int|None, ...}
        当"今天已开跑但最近一轮不健康"时不自动重跑（4 小时/轮，避免叠加），
        但返回 exit_code=1 让调度器与告警看到失败。
    """
    if force:
        return {"run": True, "reason": "forced", "exit_code": None}

    catch = evaluate_catch_up(
        records, now=now, schedule_hour=schedule_hour, grace_minutes=grace_minutes
    )
    if catch["needed"]:
        return {**catch, "run": True, "exit_code": None}

    last = evaluate_last_run(records, now=now, max_age_hours=max_age_hours)
    if catch["reason"] == "already_started_today" and not last["ok"]:
        return {
            **catch,
            "run": False,
            "exit_code": 1,
            "last": last,
        }
    return {**catch, "run": False, "exit_code": None, "last": last}
