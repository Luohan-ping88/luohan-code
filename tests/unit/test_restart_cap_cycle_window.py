"""D1/D2/D3 回归：重启配额「启动轮」口径 + 损坏隔离 + 解释器预检。

三个缺陷（2026-10-28 修复，均在 monitor/ 自愈层）：

D1 配额按**自然日**重置，而一轮从启动时刻起跨零点跑到次日收尾：
   旧实现 ``strftime("%Y-%m-%d")`` 以零点为日界 ⇒ 00:00 一过配额归零重计，
   单轮实际可重启 12 次而非 6 次，OOM 死循环保护腰斩。
   生产实证 logs/pl5_guard.log:264886-264888 ——
       23:59:44 [ERROR] restart cap (6) reached today -> wait for next 22:00 launch
       00:00:47 [INFO]  pipeline restarted (pipeline missing); restart #1, free mem 3056MB
   边界时点（2026-10-28 二次修订 + 客户决策）：配额键锚 **启动轮**
   (``current_launch_window_start``)。客户 2026-10-28 把系统启动锚点由 22:00
   平移到 **23:01**，与周期锚点 ``current_cycle_start`` **同值** —— 两个函数仍
   各自存在（语义不同，便于未来再次分叉），但对任意 now 返回同一时刻。
   「22:00 vs 23:01 分叉 61 分钟」的旧断言已随平移作废，改为「同值但不可合并」钉子。
D2 配额文件损坏 = 静默清零（无限重试保护被解除）：现在隔离 + 重建计数，同一
   启动轮内连续 3 次损坏才 fail-closed。
D3 先扣配额后启动，且不校验解释器能否运行：现在把解释器预检夹在 bump 之前。

本文件全部用例通过 ``PL5_RESTART_CAP_PATH`` 指向 ``tmp_path``，**不触生产 logs/**。
"""

import contextlib
import json
import logging
import subprocess
import sys
from datetime import datetime
from pathlib import Path

import pytest

MONITOR_DIR = Path(__file__).resolve().parents[2] / "monitor"
if str(MONITOR_DIR) not in sys.path:
    sys.path.insert(0, str(MONITOR_DIR))

# 先占住 root logger，使 monitor 模块顶层的 logging.basicConfig() 变成 no-op
# （否则会为生产 logs/pl5_guard.log、logs/cycle_sentinel.log 建 FileHandler）。
if not logging.getLogger().handlers:
    logging.getLogger().addHandler(logging.NullHandler())

import cycle_sentinel as cs  # noqa: E402
import pl5_guard as guard  # noqa: E402
import pl5_proc_utils as pu  # noqa: E402

from src.core.monitoring import alert_center  # noqa: E402

# D1 核心时间点：同一个生产周期窗口（23:01 于 10-25 开启，跨零点）
T_BEFORE_MIDNIGHT = datetime(2026, 10, 25, 23, 59, 44)
T_AFTER_MIDNIGHT = datetime(2026, 10, 26, 0, 0, 47)
T_NEXT_WINDOW = datetime(2026, 10, 26, 23, 1, 1)
KEY_1025 = "2026-10-25"
KEY_1026 = "2026-10-26"


@pytest.fixture()
def cap_path(tmp_path, monkeypatch):
    """配额文件重定向到 tmp_path；同时复位解释器探测缓存，杜绝用例间串味。"""
    p = tmp_path / "restart_cap.json"
    monkeypatch.setenv("PL5_RESTART_CAP_PATH", str(p))
    monkeypatch.setattr(pu, "_INTERP_OK_CACHE", {"ts": 0.0, "ok": True, "exe": ""})
    return p


def _write(cap_path, day, count, **extra):
    payload = {"restart_day": day, "restart_count": count}
    payload.update(extra)
    cap_path.write_text(json.dumps(payload), encoding="utf-8")


def _null_lock(*_a, **_k):
    return contextlib.nullcontext()


def _quarantined(cap_path):
    return sorted(cap_path.parent.glob("restart_cap.corrupt.*.json"))


# ---------------------------------------------------------------------------
# 1) D1 核心回归：23:59:44 读到 6，跨零点 00:00:47 **仍然**是 6
# ---------------------------------------------------------------------------


def test_cap_survives_midnight_within_same_cycle_window(cap_path):
    for _ in range(pu.MAX_PIPELINE_RESTARTS_PER_DAY):
        assert pu.bump_and_check_restart_cap(now=T_BEFORE_MIDNIGHT)[0] is True
    assert pu.read_restart_cap(now=T_BEFORE_MIDNIGHT) == (6, KEY_1025)

    # 跨过零点但仍在同一周期窗口：旧实现（自然日键 "2026-10-26"）会给出 0
    # ⇒ 单周期可重启 12 次。这是本缺陷的核心回归点。
    assert pu._restart_cap_key(T_AFTER_MIDNIGHT) == KEY_1025
    assert pu.read_restart_cap(now=T_AFTER_MIDNIGHT) == (6, KEY_1025)

    # 配额已在零点前用满 ⇒ 零点后同样必须拒绝，且不推进计数
    assert pu.bump_and_check_restart_cap(now=T_AFTER_MIDNIGHT) == (False, 6)
    assert json.loads(cap_path.read_text(encoding="utf-8"))["restart_count"] == 6


def test_cap_key_is_launch_round_not_natural_day(cap_path):
    """键必须是启动轮起点（23:01 锚定）：D 23:01 - 次日 23:01 归属同一轮。"""
    assert pu._restart_cap_key(T_BEFORE_MIDNIGHT) == KEY_1025
    assert pu._restart_cap_key(T_AFTER_MIDNIGHT) == KEY_1025
    # 23:01 是**启动轮**边界（客户 2026-10-28 把启动锚点由 22:00 平移到 23:01）：
    # 23:00:59 仍属上一轮，23:01:00 起算新一轮
    assert pu._restart_cap_key(datetime(2026, 10, 26, 22, 0, 0)) == KEY_1025
    assert pu._restart_cap_key(datetime(2026, 10, 26, 23, 0, 59)) == KEY_1025
    assert pu._restart_cap_key(datetime(2026, 10, 26, 23, 1, 0)) == KEY_1026
    assert pu._restart_cap_key(T_NEXT_WINDOW) == KEY_1026


# ---------------------------------------------------------------------------
# 2) 跨到下一个**启动轮**（次日 23:01）才归零；23:01 之前（含 22:xx）不切段
# ---------------------------------------------------------------------------


def test_cap_resets_at_next_launch_round(cap_path):
    for _ in range(pu.MAX_PIPELINE_RESTARTS_PER_DAY):
        pu.bump_and_check_restart_cap(now=T_BEFORE_MIDNIGHT)
    assert pu.read_restart_cap(now=T_AFTER_MIDNIGHT) == (6, KEY_1025)

    # 次日 23:00:59 仍是同一启动轮（23:01 才开新一轮）
    assert pu.read_restart_cap(now=datetime(2026, 10, 26, 23, 0, 59)) == (6, KEY_1025)
    # 23:01:00 进入新启动轮 -> 归零
    assert pu.read_restart_cap(now=datetime(2026, 10, 26, 23, 1, 0)) == (0, KEY_1026)
    assert pu.bump_and_check_restart_cap(now=T_NEXT_WINDOW) == (True, 1)


# ---------------------------------------------------------------------------
# 3) 文件不存在：首次运行常态 -> (0, key)，不计 corrupt、不建文件
# ---------------------------------------------------------------------------


def test_missing_file_is_zero_and_not_corrupt(cap_path):
    assert not cap_path.exists()
    assert pu.read_restart_cap(now=T_BEFORE_MIDNIGHT) == (0, KEY_1025)
    assert not cap_path.exists()  # 只读预检不得因「缺失」而写盘
    assert _quarantined(cap_path) == []


# ---------------------------------------------------------------------------
# 4) 半截 JSON：按 0 计 + corrupt_events=1 + 原文件被隔离
# ---------------------------------------------------------------------------


def test_corrupt_file_is_quarantined_and_counted(cap_path):
    cap_path.write_text('{"restart_day": "2026-10-25", "restart_c', encoding="utf-8")
    assert pu.read_restart_cap(now=T_BEFORE_MIDNIGHT) == (0, KEY_1025)

    quarantined = _quarantined(cap_path)
    assert len(quarantined) == 1
    # 隔离的是**原始字节**（取证价值），不是重建后的内容
    assert quarantined[0].read_text(encoding="utf-8").endswith('"restart_c')

    payload = json.loads(cap_path.read_text(encoding="utf-8"))
    assert payload["restart_day"] == KEY_1025
    assert payload["restart_count"] == 0
    assert payload["corrupt_events"] == 1
    assert "corrupt_at" in payload

    # 单次损坏不 fail-closed：仍可正常自增（隔离 + 重写已自愈）
    assert pu.bump_and_check_restart_cap(now=T_BEFORE_MIDNIGHT) == (True, 1)
    assert json.loads(cap_path.read_text(encoding="utf-8"))["corrupt_events"] == 1


def test_field_illegal_is_treated_as_corrupt(cap_path):
    """文件可解析但字段非法（restart_count 非数字）也算损坏 -> 隔离重建。"""
    _write(cap_path, KEY_1025, "not-a-number")
    assert pu.read_restart_cap(now=T_BEFORE_MIDNIGHT) == (0, KEY_1025)
    assert len(_quarantined(cap_path)) == 1
    assert json.loads(cap_path.read_text(encoding="utf-8"))["corrupt_events"] == 1


# ---------------------------------------------------------------------------
# 5) 同一周期连续 3 次损坏 -> fail-closed（read 返回 MAX，bump 拒绝且不推进）
# ---------------------------------------------------------------------------


def test_three_consecutive_corruptions_fail_closed(cap_path):
    assert pu.read_restart_cap(now=T_BEFORE_MIDNIGHT) == (0, KEY_1025)
    cap_path.write_text("{ half-writ-1", encoding="utf-8")
    assert pu.read_restart_cap(now=T_BEFORE_MIDNIGHT) == (0, KEY_1025)
    cap_path.write_text("{ half-writ-2", encoding="utf-8")
    assert pu.read_restart_cap(now=T_BEFORE_MIDNIGHT) == (0, KEY_1025)
    cap_path.write_text("{ half-writ-3", encoding="utf-8")

    # 第 3 次损坏 -> 本周期视为配额已满
    assert pu.read_restart_cap(now=T_BEFORE_MIDNIGHT) == (
        pu.MAX_PIPELINE_RESTARTS_PER_DAY,
        KEY_1025,
    )
    payload = json.loads(cap_path.read_text(encoding="utf-8"))
    assert payload["corrupt_events"] >= pu.CORRUPT_EVENTS_FAIL_CLOSED
    assert payload["restart_count"] == 0  # fail-closed 不推进配额
    assert len(_quarantined(cap_path)) == 3

    # bump 同样拒绝，且不推进 restart_count（被拒绝的调用不消耗配额）
    assert pu.bump_and_check_restart_cap(now=T_BEFORE_MIDNIGHT) == (
        False,
        pu.MAX_PIPELINE_RESTARTS_PER_DAY,
    )
    assert json.loads(cap_path.read_text(encoding="utf-8"))["restart_count"] == 0


def test_corrupt_events_reset_in_next_cycle_window(cap_path):
    """corrupt_events 随键重置：新窗口里第一次损坏重新从 1 计。"""
    for _ in range(pu.CORRUPT_EVENTS_FAIL_CLOSED):
        cap_path.write_text("{ broken", encoding="utf-8")
        pu.read_restart_cap(now=T_BEFORE_MIDNIGHT)
    assert pu.read_restart_cap(now=T_BEFORE_MIDNIGHT)[0] == pu.MAX_PIPELINE_RESTARTS_PER_DAY

    cap_path.write_text("{ broken-new-window", encoding="utf-8")
    assert pu.read_restart_cap(now=T_NEXT_WINDOW) == (0, KEY_1026)
    assert json.loads(cap_path.read_text(encoding="utf-8"))["corrupt_events"] == 1


# ---------------------------------------------------------------------------
# 6) cap 边界回归：第 6 次 (True,6)、第 7 次 (False,6) 且不写盘
# ---------------------------------------------------------------------------


def test_cap_boundary_is_inclusive_and_denial_does_not_write(cap_path):
    results = [pu.bump_and_check_restart_cap(now=T_BEFORE_MIDNIGHT) for _ in range(6)]
    assert [r[0] for r in results] == [True] * 6
    assert [r[1] for r in results] == [1, 2, 3, 4, 5, 6]

    before = cap_path.read_text(encoding="utf-8")
    assert pu.bump_and_check_restart_cap(now=T_BEFORE_MIDNIGHT) == (False, 6)
    assert cap_path.read_text(encoding="utf-8") == before  # 拒绝 -> 字节级零变更


# ---------------------------------------------------------------------------
# 7) 解释器预检（D3）：rc=0 -> True；rc=1 -> False + raise_alert；缓存 / TTL=0
# ---------------------------------------------------------------------------


class _FakeProc:
    def __init__(self, returncode, stderr=b""):
        self.returncode = returncode
        self.stdout = b""
        self.stderr = stderr


class _ProbeRecorder:
    """记录探测调用的探针替身：``calls`` 累积调用参数，``rc`` 控制下一次返回码。"""

    def __init__(self):
        self.calls = []
        self.rc = {"rc": 0, "stderr": b""}


@pytest.fixture()
def probe_calls(monkeypatch):
    """替换 subprocess.run（pl5_proc_utils 通过模块属性调用，全局 patch 即生效）。"""
    rec = _ProbeRecorder()

    def _fake_run(cmd, timeout=None, capture_output=True):
        rec.calls.append({"cmd": cmd, "timeout": timeout, "capture_output": capture_output})
        return _FakeProc(rec.rc["rc"], rec.rc["stderr"])

    monkeypatch.setattr(subprocess, "run", _fake_run)
    return rec


@pytest.fixture()
def alerts(monkeypatch):
    """拦截告警中心，durable 记录调用（不写生产 models/alert_state.json）。"""
    raised = []
    resolved = []

    def _raise(level, component, message, dedup_key=None, owner=None):
        raised.append(
            {
                "level": level,
                "component": component,
                "message": message,
                "dedup_key": dedup_key,
                "owner": owner,
            }
        )

    def _resolve(component, dedup_key=None, reason=None):
        resolved.append({"component": component, "dedup_key": dedup_key, "reason": reason})

    monkeypatch.setattr(alert_center, "raise_alert", _raise)
    monkeypatch.setattr(alert_center, "resolve_alert", _resolve)
    return {"raised": raised, "resolved": resolved}


def test_interpreter_ok_true_when_probe_succeeds(cap_path, probe_calls, alerts):
    assert guard._interpreter_ok() is True
    assert len(probe_calls.calls) == 1
    cmd = probe_calls.calls[0]["cmd"]
    assert cmd[0] == guard.VENV_PY
    assert cmd[1] == "-c"
    assert "pandas" in cmd[2] and "numpy" in cmd[2]
    assert probe_calls.calls[0]["timeout"] == pu.INTERP_PROBE_TIMEOUT
    assert probe_calls.calls[0]["capture_output"] is True
    assert alerts["raised"] == []
    # 成功 -> resolve 收起历史告警（自愈闭环）
    assert [r["dedup_key"] for r in alerts["resolved"]] == ["interpreter_broken"]


def test_interpreter_broken_returns_false_and_raises_critical(cap_path, probe_calls, alerts):
    probe_calls.rc["rc"] = 1
    probe_calls.rc["stderr"] = b"DLL load failed while importing numpy"
    assert guard._interpreter_ok() is False
    assert len(alerts["raised"]) == 1
    a = alerts["raised"][0]
    assert a["level"] == "critical"
    assert a["component"] == "pl5_guard"
    assert a["dedup_key"] == "interpreter_broken"
    assert a["owner"] == "guard"
    assert "不可执行" in a["message"]


def test_interpreter_probe_result_is_cached(cap_path, probe_calls, alerts):
    assert guard._interpreter_ok() is True
    assert guard._interpreter_ok() is True
    assert len(probe_calls.calls) == 1  # 600s TTL 内不重复 spawn


def test_interpreter_probe_ttl_zero_disables_cache(cap_path, probe_calls, alerts, monkeypatch):
    monkeypatch.setenv("PL5_INTERP_PROBE_TTL", "0")
    assert guard._interpreter_ok() is True
    assert guard._interpreter_ok() is True
    assert len(probe_calls.calls) == 2


def test_interpreter_probe_exception_is_false(cap_path, alerts, monkeypatch):
    def _boom(*_a, **_k):
        raise OSError("cannot execute")

    monkeypatch.setattr(subprocess, "run", _boom)
    assert guard._interpreter_ok() is False
    assert alerts["raised"][0]["dedup_key"] == "interpreter_broken"


def test_interpreter_gate_is_shared_by_guard_and_sentinel(cap_path, probe_calls, alerts):
    """两处入口必须走**同一份**实现（pl5_proc_utils），只是告警标签不同。"""
    assert guard._interpreter_ok() is True
    assert cs._interpreter_ok() is True  # 命中缓存，不再 spawn
    assert len(probe_calls.calls) == 1

    probe_calls.rc["rc"] = 1
    pu._INTERP_OK_CACHE["ts"] = 0.0  # 清缓存，强制下一次调用真正探测
    assert cs._interpreter_ok() is False
    sentinel_alert = alerts["raised"][-1]
    assert sentinel_alert["component"] == "cycle_sentinel"
    assert sentinel_alert["owner"] == "sentinel"
    assert sentinel_alert["dedup_key"] == "interpreter_broken"


# ---------------------------------------------------------------------------
# 8) 接线回归（D3）：预检必须在 bump **之前**，且失败时既不自增也不启动
# ---------------------------------------------------------------------------


def test_guard_does_not_bump_quota_when_interpreter_broken(cap_path, tmp_path, monkeypatch):
    monkeypatch.setattr(guard, "ROOT", tmp_path)  # 台账不落生产
    monkeypatch.setattr(guard, "pre_audit_lock_active", lambda: False)
    monkeypatch.setattr(guard, "today_cycle_done", lambda *_a, **_k: False)
    monkeypatch.setattr(guard, "find_pipeline_pid", lambda: None)
    monkeypatch.setattr(guard, "_free_mem_mb", lambda: 99999.0)
    monkeypatch.setattr(guard, "_interpreter_ok", lambda: False)
    monkeypatch.setattr(guard, "cycle_launch_lock", _null_lock)
    launched = []
    monkeypatch.setattr(guard, "_launch", lambda *a, **k: launched.append(a) or 4242)

    guard._maybe_restart("interpreter-broken")
    assert launched == []  # 不启动
    assert pu.read_restart_cap() == (0, pu._restart_cap_key())  # 不扣配额


def test_sentinel_does_not_bump_quota_when_interpreter_broken(cap_path, tmp_path, monkeypatch):
    monkeypatch.setattr(cs, "ROOT", tmp_path)  # 台账不落生产
    monkeypatch.setattr(cs, "find_keepalive_pid", lambda: 1)
    monkeypatch.setattr(cs, "find_watchdog_pid", lambda: 1)
    monkeypatch.setattr(cs, "find_pipeline_pid", lambda: None)
    monkeypatch.setattr(cs, "today_cycle_done", lambda *_a, **_k: False)
    monkeypatch.setattr(cs, "pre_audit_lock_active", lambda: False)
    monkeypatch.setattr(cs, "_free_mem_mb", lambda: 99999.0)
    monkeypatch.setattr(cs, "_interpreter_ok", lambda: False)
    monkeypatch.setattr(cs, "cycle_launch_lock", _null_lock)
    launched = []
    monkeypatch.setattr(cs, "_launch", lambda *a, **k: launched.append(a) or -1)

    assert cs.main() == 4  # 4 = 解释器不可执行（新增，区别于 2=配额/3=内存）
    assert launched == []
    assert pu.read_restart_cap() == (0, pu._restart_cap_key())


def test_production_restart_cap_file_is_migrated_without_loss():
    """兼容性：旧自然日串在「零点后同窗口」下与新键自然相等，无需迁移。

    纯算术验证（**不触碰**生产 logs/restart_cap.json）：旧实现 23:59 写入 "D"，
    新实现在次日 00:00 算出的键仍是 "D" ⇒ 计数续用、不丢。
    """
    old_key_written_at_2359 = T_BEFORE_MIDNIGHT.strftime("%Y-%m-%d")
    assert old_key_written_at_2359 == KEY_1025
    assert pu._restart_cap_key(T_AFTER_MIDNIGHT) == old_key_written_at_2359


# ---------------------------------------------------------------------------
# 9) 启动轮边界 = 23:01（客户 2026-10-28 把系统启动锚点由 22:00 平移到 23:01）
# ---------------------------------------------------------------------------
# 背景：配额归属边界（current_launch_window_start）与 today_cycle_done 的宽限期
# 边界（current_cycle_start）现在**同值 23:01**。历史上两者相差 61 分钟
# （启动 22:00 / 周期 23:01），那段分叉区间正是「同一轮跨两个配额键」的来源；
# 启动锚点平移到周期锚点上后该区间**不存在**，旧警告的前提随之消失。
# 但两个函数**仍然各自存在**（语义不同：一个管「记在哪一轮」，一个管「算不算已
# 完成」），下面的钉子防止有人趁同值期把它们合并掉。


def test_current_launch_window_start_boundaries(cap_path):
    """23:01 边界逐格：23:00:59 属上一轮，23:01:00 开新轮，跨零点/跨早晨不换轮。"""
    f = pu.current_launch_window_start
    assert f(datetime(2026, 10, 28, 23, 0, 59)) == datetime(2026, 10, 27, 23, 1, 0)
    assert f(datetime(2026, 10, 28, 23, 1, 0)) == datetime(2026, 10, 28, 23, 1, 0)
    assert f(datetime(2026, 10, 29, 8, 0, 0)) == datetime(2026, 10, 28, 23, 1, 0)
    assert f(datetime(2026, 10, 29, 22, 59, 0)) == datetime(2026, 10, 28, 23, 1, 0)
    assert f(datetime(2026, 10, 29, 23, 1, 0)) == datetime(2026, 10, 29, 23, 1, 0)


def test_same_launch_round_quota_not_split_at_2301(cap_path):
    """零点不切段（D1 核心）：23:59:44 / 次日 00:00:47 / 01:30:00 三点同键。

    平移后这三点都落在「2026-10-28 23:01」窗口内 ⇒ 断言与旧口径完全一致，
    本用例预期不改即通过；它守的是「配额键不在 00:00 翻转」这一 D1 不变式。
    """
    t_d = datetime(2026, 10, 28, 23, 59, 44)
    t_1 = datetime(2026, 10, 29, 0, 0, 47)
    t_2 = datetime(2026, 10, 29, 1, 30, 0)

    keys = {pu._restart_cap_key(t) for t in (t_d, t_1, t_2)}
    assert keys == {"2026-10-28"}  # 三者同键才算「没被零点切断」

    for expected, t in enumerate((t_d, t_1, t_2), start=1):
        assert pu.bump_and_check_restart_cap(now=t) == (True, expected)
    assert pu.read_restart_cap(now=t_1) == (3, "2026-10-28")
    # 第 4 次仍 allowed（若在 00:00 切段，此处会从 0 重计而非 4）
    assert pu.bump_and_check_restart_cap(now=t_2) == (True, 4)


def test_next_launch_round_opens_fresh_quota(cap_path):
    """跨轮的 23:01 开新名额：D 23:30 用满 6 -> D+1 23:01:01 归零并可重启。"""
    t_fill = datetime(2026, 10, 28, 23, 30, 0)
    for _ in range(pu.MAX_PIPELINE_RESTARTS_PER_DAY):
        assert pu.bump_and_check_restart_cap(now=t_fill)[0] is True
    assert pu.read_restart_cap(now=t_fill) == (6, "2026-10-28")

    t_next = datetime(2026, 10, 29, 23, 1, 1)
    assert pu.read_restart_cap(now=t_next) == (0, "2026-10-29")
    assert pu.bump_and_check_restart_cap(now=t_next) == (True, 1)


def test_today_cycle_done_grace_period_unchanged(cap_path):
    """防回归钉子：today_cycle_done 的 23:01 宽限期一行不变（谁改 23:01 谁炸）。

    真实桩值：last_successful_run=2026-10-28T01:47:18+08:00（aware，带 +08:00）。
    22:10 / 23:00 仍判「今日已完成」；23:01 起才翻为 False，允许 guard 介入。
    CYCLE_BOUNDARY 本次未改动（仍 23:01）⇒ 本用例预期不改即通过。
    """
    status = cap_path.parent / "scheduler_v8_status.json"
    status.write_text(
        json.dumps({"last_successful_run": "2026-10-28T01:47:18+08:00"}), encoding="utf-8"
    )
    assert pu.today_cycle_done(status, now=datetime(2026, 10, 28, 22, 10, 0)) is True
    assert pu.today_cycle_done(status, now=datetime(2026, 10, 28, 23, 0, 0)) is True
    assert pu.today_cycle_done(status, now=datetime(2026, 10, 28, 23, 1, 0)) is False


def test_two_boundaries_coincide_at_2301(cap_path):
    """两个边界函数在 23:01 **同值**，但仍是两个独立实现（不可合并的钉子）。

    客户 2026-10-28 把启动锚点由 22:00 平移到 23:01；旧的「22:30 时 launch 已进
    新轮、cycle 仍在旧轮、跨度 61 分钟」断言随之作废。
    这里同时钉住两件事：
      1. 对任意 now 两者返回同一时刻（22:30 -> 10-27 23:01；23:01 -> 10-28 23:01）；
      2. 实现上**没有**合并 —— ``current_launch_window_start is not
         current_cycle_start``（两个独立函数对象），且各自可被单独改动。
         语义不同：「记在哪一轮」（配额归属）vs「本轮算不算已完成」（宽限期）。
    """
    # 1) 同值：23:01 之前，两者都回退到「昨日 23:01」
    for now in (datetime(2026, 10, 28, 22, 30, 0), datetime(2026, 10, 28, 17, 0, 0)):
        assert pu.current_launch_window_start(now) == datetime(2026, 10, 27, 23, 1, 0)
        assert pu.current_cycle_start(now) == datetime(2026, 10, 27, 23, 1, 0)
        assert pu.current_launch_window_start(now) == pu.current_cycle_start(now)

    # 2) 同值：23:01 起，两者都进入「今日 23:01」
    now = datetime(2026, 10, 28, 23, 1, 0)
    assert pu.current_launch_window_start(now) == datetime(2026, 10, 28, 23, 1, 0)
    assert pu.current_cycle_start(now) == datetime(2026, 10, 28, 23, 1, 0)
    assert pu.current_launch_window_start(now) == pu.current_cycle_start(now)

    # 3) 但仍是两个独立函数 / 两个独立的常量源（不是把实现合并成一个）
    assert pu.current_launch_window_start is not pu.current_cycle_start
    assert (pu.LAUNCH_BOUNDARY_HOUR, pu.LAUNCH_BOUNDARY_MINUTE) == (23, 1)
    assert (pu.CYCLE_BOUNDARY_HOUR, pu.CYCLE_BOUNDARY_MINUTE) == (23, 1)


def test_quota_window_rolls_at_2301_not_midnight(cap_path):
    """配额键在 **23:01** 翻转，而不是零点 —— D1 想防的形态，平移后仍然防住。

    这正是 D1 缺陷的形态：一轮从 23:01 启动、跨零点跑到次日约 01:47 收尾，
    旧实现以零点为日界 ⇒ 00:00 一过配额归零重计，单轮可重启 12 次而非 6 次。
    启动锚点从 22:00 平移到 23:01 只**挪动**了翻转时刻，没有削弱这条防护：
    23:00 还在上一轮（10-27），23:01 才进本轮（10-28），跨零点（00:30）与
    次日晚间 22:30 都**不**翻转。
    """
    # 23:00:00 仍在上一轮（窗口 = 2026-10-27 23:01）
    assert pu._restart_cap_key(datetime(2026, 10, 28, 23, 0, 0)) == "2026-10-27"
    # 23:01:00 翻转进本轮
    assert pu._restart_cap_key(datetime(2026, 10, 28, 23, 1, 0)) == "2026-10-28"
    # 跨零点不翻（D1 的核心：若翻，单轮可重启 12 次）
    assert pu._restart_cap_key(datetime(2026, 10, 29, 0, 30, 0)) == "2026-10-28"
    # 次日 23:01 之前（含 22:30 这段历史上的分叉区间）仍不翻
    assert pu._restart_cap_key(datetime(2026, 10, 29, 22, 30, 0)) == "2026-10-28"
    # 次日 23:01 才翻
    assert pu._restart_cap_key(datetime(2026, 10, 29, 23, 1, 0)) == "2026-10-29"
