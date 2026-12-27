"""R1 回归：单一持久化重启配额（2026-09-22）。

背景 / 缺陷：pl5_guard 用内存 ``_restart_count``（guard 在 pl5_proc_utils 变更时
self-restart，计数随进程归零），cycle_sentinel 用持久化 logs/sentinel_state.json。
两套独立计数器各自封顶 6，叠加后单日 pipeline 实际可被拉起 6+6=12 次，与
MAX_RESTARTS=6「防 OOM 死循环」的设计意图不符。

修复后单一真源 = logs/restart_cap.json（原子写），guard 与 sentinel 共享。
配额路径可用 PL5_RESTART_CAP_PATH 覆盖，本测试全程指向 tmp_path，不触碰生产文件。
"""

import contextlib
import json
import logging
import os as _os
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

import monitor.cycle_recovery as cr  # noqa: E402

DAY = datetime(2026, 9, 22, 23, 5, 0)
# 【D1 修复·2026-10-28 / 启动锚点平移·2026-10-28】配额键从「自然日」改为「启动轮
# 锚定的窗口」；客户 2026-10-28 把系统启动锚点由 22:00 平移到 23:01，与周期锚点同值。
# 原值 23:00:00 恰在 23:01 边界**之前**，归属 2026-09-21 窗口 —— 因此把 DAY 挪到
# 23:05（窗口内的代表时刻，与生产 23:01 轮 + 零点后补跑同窗口），
# 其余断言（"2026-09-22"）语义不变。


@pytest.fixture()
def cap_path(tmp_path, monkeypatch):
    """把配额文件重定向到 tmp_path，杜绝测试写生产 logs/。"""
    p = tmp_path / "restart_cap.json"
    monkeypatch.setenv("PL5_RESTART_CAP_PATH", str(p))
    return p


def _write(cap_path, day, count):
    cap_path.write_text(json.dumps({"restart_day": day, "restart_count": count}), encoding="utf-8")


def test_shared_cap_cannot_exceed_max(cap_path):
    """guard 与 sentinel 交替调用，合计恰好 6 次；第 7 次被拒且不写盘。"""
    results = [pu.bump_and_check_restart_cap(6, now=DAY) for _ in range(6)]
    assert [r[0] for r in results] == [True] * 6
    assert [r[1] for r in results] == [1, 2, 3, 4, 5, 6]

    denied = pu.bump_and_check_restart_cap(6, now=DAY)
    assert denied == (False, 6)
    # 被拒的调用不得消耗/推进配额（旧双计数实现能一路到 12）
    assert json.loads(cap_path.read_text(encoding="utf-8"))["restart_count"] == 6
    assert pu.read_restart_cap(now=DAY) == (6, "2026-09-22")


def test_counter_survives_process_restart(cap_path):
    """模拟 guard self-restart：计数只来自文件，不依赖进程内状态。"""
    for _ in range(3):
        pu.bump_and_check_restart_cap(6, now=DAY)
    assert pu.bump_and_check_restart_cap(6, now=DAY) == (True, 4)


def test_day_rollover_resets(cap_path):
    """跨周期窗口（23:01）：昨日窗口已满 6 不影响新窗口。"""
    _write(cap_path, "2026-09-21", 6)
    nxt = datetime(2026, 9, 22, 23, 1, 1)
    assert pu.read_restart_cap(now=nxt) == (0, "2026-09-22")
    assert pu.bump_and_check_restart_cap(6, now=nxt) == (True, 1)


def test_missing_and_corrupt_file_are_safe(cap_path):
    """文件缺失 / 半截写 -> 一律按 0 计，且仍可正常自增（不炸调用方）。"""
    assert pu.read_restart_cap(now=DAY) == (0, "2026-09-22")
    cap_path.write_text("{ half-writ", encoding="utf-8")
    assert pu.read_restart_cap(now=DAY) == (0, "2026-09-22")
    assert pu.bump_and_check_restart_cap(6, now=DAY) == (True, 1)


def test_write_is_atomic_and_leaves_no_tmp(cap_path):
    """写盘可解析、字段完整、无 .tmp 残留（atomic_write_json 语义）。"""
    pu.bump_and_check_restart_cap(6, now=DAY)
    payload = json.loads(cap_path.read_text(encoding="utf-8"))
    assert payload["restart_day"] == "2026-09-22"
    assert payload["restart_count"] == 1
    assert payload["last_restart_at"].startswith("2026-09-22T23:05:00")
    leftovers = [f for f in _os.listdir(str(cap_path.parent)) if f.endswith(".tmp")]
    assert leftovers == []


def test_default_cap_is_single_source_constant():
    assert pu.MAX_PIPELINE_RESTARTS_PER_DAY == 6


def test_cap_override_audit_survives_later_bumps(cap_path, tmp_path, monkeypatch):
    """override 审计字段必须跨 bump 存活（2026-12-24 实测缺陷）。

    babe859 的 override 只在「配额耗尽」时写 overrides 并把计数清零，紧接着
    bump 会按白名单重建 payload —— 原实现会抹掉 overrides，使同一窗口可被
    **无限** override，防 OOM 死循环的底线归零。
    """
    from monitor.cycle_recovery import reset_restart_cap_once

    # reset_restart_cap_once(None) 会回退模块级 ROOT 写台账；重定向到 tmp_path
    monkeypatch.setattr(cr, "ROOT", tmp_path)

    for _ in range(6):
        pu.bump_and_check_restart_cap(6, now=DAY)
    first = reset_restart_cap_once(None, reason="first", cap_max=6)
    assert first["reset"] is True

    # override 之后的正常 bump 不得丢掉审计证据
    assert pu.bump_and_check_restart_cap(6, now=DAY) == (True, 1)
    payload = json.loads(cap_path.read_text(encoding="utf-8"))
    assert len(payload.get("overrides") or []) == 1

    # 再次耗尽：override 已用过 -> 必须拒绝
    for _ in range(5):
        pu.bump_and_check_restart_cap(6, now=DAY)
    second = reset_restart_cap_once(None, reason="second", cap_max=6)
    assert second["reset"] is False
    assert second["reason"] == "override_already_used"


def test_guard_and_sentinel_wired_to_shared_cap():
    """静态接线回归：guard 不再有内存计数；sentinel 不再有私有持久化计数。

    注意匹配的是「定义/赋值/函数」而非裸字串 —— 两个文件都保留了记录本次修复的
    注释（会提到旧名 _restart_count / _bump_restart_count），裸字串匹配会误报。
    """
    guard = (MONITOR_DIR / "pl5_guard.py").read_text(encoding="utf-8")
    sent = (MONITOR_DIR / "cycle_sentinel.py").read_text(encoding="utf-8")
    assert "global _restart_count" not in guard
    assert "_restart_count = " not in guard
    assert "_restart_day" not in guard
    assert "MAX_PIPELINE_RESTARTS_PER_DAY" in guard
    assert "def _bump_restart_count" not in sent
    assert "def _load_state" not in sent
    assert "STATE = LOGS" not in sent
    assert "bump_and_check_restart_cap" in sent


# ---------------------------------------------------------------------------
# 行为级回归：真实调用 guard._maybe_restart / cycle_sentinel.main，
# 全部外部副作用（启动/存活探测/审计门/跨进程锁）均被替换，配额仍走真实实现。
# ---------------------------------------------------------------------------


def _null_lock(*_a, **_k):
    return contextlib.nullcontext()


def _fast_recovery(mod, monkeypatch):
    """把启动闭环的时序参数归零，并让 sleep 不真实等待（测试不得阻塞 60s+）。"""
    monkeypatch.setattr(mod, "RECOVERY_ATTEMPTS", 1)
    monkeypatch.setattr(mod, "RECOVERY_GRACE_SEC", 0.05)
    monkeypatch.setattr(mod, "RECOVERY_POLL_SEC", 0.01)
    monkeypatch.setattr(mod, "_recovery_sleep", lambda _s: None)


class _AppearingPipeline:
    """首次查询为缺失，`_launch` 之后变为存活——模拟真实子进程拉起成功。"""

    def __init__(self):
        self.pid = None

    def __call__(self):
        return self.pid


def test_guard_restart_consumes_shared_quota(cap_path, tmp_path, monkeypatch):
    """拉起成功且被判活：恰好消耗 1 个配额名额，终态 RESTARTED。

    台账/诊断重定向到 ``tmp_path``，避免 O-8 生产写入哨兵把本用例判红。
    """
    _fast_recovery(guard, monkeypatch)
    monkeypatch.setattr(guard, "ROOT", tmp_path)
    monkeypatch.setattr(guard, "pre_audit_lock_active", lambda: False)
    monkeypatch.setattr(guard, "today_cycle_done", lambda *_a, **_k: False)
    monkeypatch.setattr(guard, "_free_mem_mb", lambda: 99999.0)
    # 【D3 修复·2026-10-28】解释器预检是新增的第 0 道门（bump 之前）。用例只验证
    # 配额语义，故把它钉成 True —— 否则会真实 spawn 一次 venv python。
    monkeypatch.setattr(guard, "_interpreter_ok", lambda: True)
    monkeypatch.setattr(guard, "cycle_launch_lock", _null_lock)
    sim = _AppearingPipeline()
    monkeypatch.setattr(guard, "find_pipeline_pid", sim)
    launched = []

    def _fake_launch(*a, **k):
        launched.append(a)
        sim.pid = 4242  # 拉起后进程真实存在
        return 4242

    monkeypatch.setattr(guard, "_launch", _fake_launch)

    guard._maybe_restart("unit-test")
    assert len(launched) == 1
    assert launched[0][0] == guard.ROOT / "pl5_daily.py"
    assert pu.read_restart_cap()[0] == 1


def _pin_restart_gates(monkeypatch, launched, alive=None):
    """钉住 _maybe_restart 的全部前置门，只留配额/override/判活语义可观测。

    【2026-12-24 变基合并】远端版本尚未接启动闭环（拉起不判活），本侧接入
    cycle_recovery 终态机后必须同时归零闭环时序参数；否则每个用例都会真实等待
    grace + 退避（最坏 55s/次），测试不可用。
    """
    _fast_recovery(guard, monkeypatch)
    monkeypatch.setattr(guard, "pre_audit_lock_active", lambda: False)
    monkeypatch.setattr(guard, "today_cycle_done", lambda *_a, **_k: False)
    monkeypatch.setattr(guard, "find_pipeline_pid", alive or (lambda: None))
    monkeypatch.setattr(guard, "_free_mem_mb", lambda: 99999.0)
    monkeypatch.setattr(guard, "_interpreter_ok", lambda: True)
    monkeypatch.setattr(guard, "cycle_launch_lock", _null_lock)
    monkeypatch.setattr(guard, "_launch", lambda *a, **k: launched.append(a) or 4242)
    # 升警会写 models/alert_state.json（生产目录）：测试只验证终态，必须打桩
    monkeypatch.setattr("src.core.monitoring.alert_center.raise_alert", lambda *a, **k: None)


BASELINE_DIR = (
    Path(__file__).resolve().parents[2]
    / "deliverables"
    / "quality_closure_20261227"
    / "baselines"
)
ESCALATION_BASELINE = BASELINE_DIR / "restart_cap_escalation.json"


def test_guard_escalates_when_launched_process_never_appears(cap_path, tmp_path, monkeypatch):
    """【2026-12-24 闭环】拉起后进程始终不存在 -> 不得记成重启成功，必须 ESCALATED。

    历史缺陷：原实现「bump -> _launch -> 打一行 restarted」不判活，进程启动即崩
    （缺依赖 / 契约列缺失）也会被当成已重启，随后每个 tick 继续判 missing 烧配额。

    【2026-12-27 冻结基线】原用例读/写仓库 ``logs/cycle_recovery.jsonl``（运行态），
    换机器后是否命中取决于历史台账；现把 ``guard.ROOT`` 重定向到 ``tmp_path``，
    只比对本次新写入的记录与 ``baselines/restart_cap_escalation.json`` 的冻结期望。
    """
    launched = []
    _pin_restart_gates(monkeypatch, launched)  # find_pipeline_pid 恒 None
    monkeypatch.setattr(guard, "ROOT", tmp_path)  # 台账/诊断全部落在 tmp_path

    guard._maybe_restart("never-appears")

    assert len(launched) == 1
    ledger = tmp_path / "logs" / "cycle_recovery.jsonl"
    lines = [json.loads(x) for x in ledger.read_text(encoding="utf-8").splitlines() if x.strip()]
    expected = json.loads(ESCALATION_BASELINE.read_text(encoding="utf-8"))
    hits = [x for x in lines if x.get("status") == expected["expected"]["status"]]
    assert hits, f"未写 ESCALATED 台账: {lines}"
    assert any(
        x.get("code") == expected["expected"]["code"] for x in hits
    ), f"ESCALATED code 不符: {hits}"
    assert set(expected["required_keys"]).issubset(hits[-1].keys())


def test_guard_overrides_exhausted_cap_and_restarts(cap_path, tmp_path, monkeypatch):
    """【2026-12-24 客户硬约束】配额耗尽不得只记录：一次可审计 override 后必须拉起。

    旧用例断言「耗尽 -> 不启动」，与 babe859「起不来必须闭环修复」的新语义冲突；
    此处改为锁定新契约：override 留痕 + 重置计数 + 本次确实启动。
    """
    monkeypatch.setattr(guard, "ROOT", tmp_path)  # 台账/诊断不落生产
    now = datetime.now()
    for _ in range(6):
        assert pu.bump_and_check_restart_cap(6, now=now)[0] is True

    records = []
    monkeypatch.setattr(cr, "record", lambda *a, **k: records.append(k) or {})
    launched = []
    _pin_restart_gates(monkeypatch, launched)

    guard._maybe_restart("cap-exhausted-override")

    assert len(launched) == 1
    assert launched[0][0] == guard.ROOT / "pl5_daily.py"

    st = json.loads(cap_path.read_text(encoding="utf-8"))
    assert st["restart_count"] == 1  # override 清零后重新计入
    assert st["overrides"][-1]["window_key"] == st["restart_day"]
    assert any(r.get("code") == "cap_override" for r in records)


def test_guard_second_exhaustion_escalates_without_launch(cap_path, tmp_path, monkeypatch):
    """override 每启动轮仅一次：再次耗尽必须 ESCALATED，禁止二次拉起。"""
    monkeypatch.setattr(guard, "ROOT", tmp_path)  # 台账/诊断不落生产
    now = datetime.now()
    for _ in range(6):
        assert pu.bump_and_check_restart_cap(6, now=now)[0] is True

    records = []
    monkeypatch.setattr(cr, "record", lambda *a, **k: records.append(k) or {})
    launched = []
    _pin_restart_gates(monkeypatch, launched)

    guard._maybe_restart("first-exhaustion")
    assert len(launched) == 1

    # 同一启动轮内把配额重新用满（1 -> 6）
    for _ in range(5):
        assert pu.bump_and_check_restart_cap(6, now=now)[0] is True
    launched.clear()

    guard._maybe_restart("second-exhaustion")

    assert launched == []
    assert any(r.get("code") == "restart_cap_escalated" for r in records)


def test_bump_preserves_override_audit(cap_path):
    """override 审计不得被后续自增抹掉，否则「每轮一次」失守（2026-12-24 回归）。"""
    now = datetime.now()
    key = pu.read_restart_cap(now=now)[1]
    _write(cap_path, key, 0)
    assert cr.reset_restart_cap_once(cap_path.parent, reason="unit", cap_max=0)["reset"] is True

    assert pu.bump_and_check_restart_cap(6, now=now) == (True, 1)

    st = json.loads(cap_path.read_text(encoding="utf-8"))
    assert [o["window_key"] for o in st["overrides"]] == [st["restart_day"]]
    assert "override_note" in st
    # 再次耗尽时 override 已用，必须拒绝
    for _ in range(5):
        pu.bump_and_check_restart_cap(6, now=now)
    assert cr.reset_restart_cap_once(cap_path.parent, cap_max=6)["reason"] == "override_already_used"


def test_sentinel_locks_keepalive_launch(cap_path, monkeypatch):
    """R3：sentinel 恢复 keepalive 时必须在 cycle_launch_lock 内二次确认。"""
    seq = iter([None, 7])  # 锁外缺失 -> 锁内已被他方拉起

    monkeypatch.setattr(cs, "find_keepalive_pid", lambda: next(seq))
    monkeypatch.setattr(cs, "find_watchdog_pid", lambda: 1)
    monkeypatch.setattr(cs, "find_pipeline_pid", lambda: 1)
    monkeypatch.setattr(cs, "cycle_launch_lock", _null_lock)
    launched = []
    monkeypatch.setattr(cs, "_launch", lambda *a, **k: launched.append(a) or -1)

    assert cs.main() == 0
    assert launched == []  # 锁内发现已存在 -> 不重复拉起


def test_sentinel_consumes_shared_quota(cap_path, tmp_path, monkeypatch):
    _fast_recovery(cs, monkeypatch)
    monkeypatch.setattr(cs, "ROOT", tmp_path)
    monkeypatch.setattr(cs, "find_keepalive_pid", lambda: 1)
    monkeypatch.setattr(cs, "find_watchdog_pid", lambda: 1)
    monkeypatch.setattr(cs, "today_cycle_done", lambda *_a, **_k: False)
    monkeypatch.setattr(cs, "pre_audit_lock_active", lambda: False)
    monkeypatch.setattr(cs, "_free_mem_mb", lambda: 99999.0)
    monkeypatch.setattr(cs, "_interpreter_ok", lambda: True)  # D3 门钉死为可通过
    monkeypatch.setattr(cs, "cycle_launch_lock", _null_lock)
    sim = _AppearingPipeline()
    monkeypatch.setattr(cs, "find_pipeline_pid", sim)
    launched = []

    def _fake_launch(*a, **k):
        launched.append(a)
        sim.pid = 4242
        return 4242

    monkeypatch.setattr(cs, "_launch", _fake_launch)

    assert cs.main() == 0
    assert len(launched) == 1
    assert launched[0][0] == cs.ROOT / "pl5_daily.py"
    assert pu.read_restart_cap()[0] == 1


def test_sentinel_dry_run_does_not_consume_quota(cap_path, tmp_path, monkeypatch):
    monkeypatch.setattr(cs, "ROOT", tmp_path)
    monkeypatch.setattr(cs, "DRY_RUN", True)
    monkeypatch.setattr(cs, "find_keepalive_pid", lambda: 1)
    monkeypatch.setattr(cs, "find_watchdog_pid", lambda: 1)
    monkeypatch.setattr(cs, "find_pipeline_pid", lambda: None)
    monkeypatch.setattr(cs, "today_cycle_done", lambda *_a, **_k: False)
    monkeypatch.setattr(cs, "pre_audit_lock_active", lambda: False)
    monkeypatch.setattr(cs, "_free_mem_mb", lambda: 99999.0)
    monkeypatch.setattr(cs, "cycle_launch_lock", _null_lock)

    assert cs.main() == 0
    assert pu.read_restart_cap()[0] == 0
