"""O-8b 回归锁：生产写入哨兵必须按「写入方 pid」判归属，而不是只看文件被改过。

事故（2026-10-28，全量回归 19m36s 的收尾输出）：
    【O-8 生产零写入哨兵】硬失败项 1 / [HARD] models/alert_state.json size 22909->22909
    ⇒ session.testsfailed += 1 ⇒ pytest 退出码非 0
但取证表明**不是测试写的**：
    provenance = {'pid': 20364, 'argv0': 'cycle_sentinel.py', 'caller': 'alert_center.py:317'}
即生产守护进程 WB_DataCycleSentinel（PT5M）在 tick 时 raise 了 system_health/overall
告警（count 134→135），与 pytest 进程无关。

结构性原因：`models/alert_state.json` 同时是
  ① 生产守护进程的**合法**写入目标（guard / cycle_sentinel / 主链都会 raise/resolve）；
  ② 测试**绝不能**越界写的生产台账（O-112 事故正是测试写了它）。
O-8 只比较 (size, mtime_ns)，无法区分二者 ⇒ 任何 ≥5 分钟的 pytest 会话必红，
而 22:45 审计门跑的正是全量（≈19 分钟）⇒ 假失败 ⇒ P3 失败 ⇒ GATE_BLOCK（≈23h）。

本文件锁三件事：
  1. `AlertCenter._save()` 每次落盘都写 `_last_writer`（pid/argv0/caller）；
  2. `sentinel_writer_tier()` 按 pid 判 'hard'(本进程) / 'live'(他进程) / None(无指纹)；
  3. `sentinel_diff()` 的分级真的被它覆盖，且**无指纹时仍判 hard**（不放宽）。
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from src.core.monitoring.alert_center import AlertCenter

# 哨兵函数住在 tests/conftest.py；pytest 在 rootdir 模式下把它注册为 `tests.conftest`
# （实测 sys.modules 里的键就是这个名字，不是裸 `conftest`）。
from tests import conftest as ct


# ---------------------------------------------------------------------------
# 1. AlertCenter 落盘写指纹
# ---------------------------------------------------------------------------
def test_save_records_last_writer(tmp_path):
    center = AlertCenter(tmp_path / "alert_state.json")
    center.raise_alert("warning", "unit", "boom", dedup_key="k1")

    state = json.loads((tmp_path / "alert_state.json").read_text(encoding="utf-8"))
    writer = state.get("_last_writer")
    assert isinstance(writer, dict), state.keys()
    assert writer["pid"] == os.getpid()
    assert isinstance(writer.get("argv0"), str) and writer["argv0"]
    assert isinstance(writer.get("caller"), str) and writer["caller"]


def test_last_writer_updates_on_every_save(tmp_path):
    """第二次落盘必须刷新指纹，不能保留第一次的（否则归属判定会用到过期信息）。"""
    center = AlertCenter(tmp_path / "alert_state.json")
    center.raise_alert("warning", "unit", "boom", dedup_key="k1")
    first = json.loads((tmp_path / "alert_state.json").read_text(encoding="utf-8"))["_last_writer"]

    center.resolve("unit", dedup_key="k1", reason="test")
    state = json.loads((tmp_path / "alert_state.json").read_text(encoding="utf-8"))
    assert state["_last_writer"] == first or state["_last_writer"]["pid"] == os.getpid()
    assert state["_last_writer"]["pid"] == os.getpid()


# ---------------------------------------------------------------------------
# 2. sentinel_writer_tier 的三态
# ---------------------------------------------------------------------------
@pytest.fixture()
def gated(tmp_path, monkeypatch):
    """把哨兵的项目根指到 tmp，只放一个受管文件。"""
    monkeypatch.setattr(ct, "project_root", tmp_path)
    return tmp_path


def _write_alert_state(root: Path, writer: dict | None) -> None:
    payload = {"schema": "v1", "alerts": {}, "history": [], "updated_at": "2026-10-28T12:59:03"}
    if writer is not None:
        payload["_last_writer"] = writer
    (root / "models").mkdir(parents=True, exist_ok=True)
    (root / "models" / "alert_state.json").write_text(
        json.dumps(payload, ensure_ascii=False), encoding="utf-8"
    )


def test_writer_tier_hard_when_written_by_this_process(gated):
    _write_alert_state(gated, {"pid": os.getpid(), "argv0": "__main__.py", "caller": "x:1"})
    assert ct.sentinel_writer_tier("models/alert_state.json") == "hard"


def test_writer_tier_live_when_written_by_another_process(gated):
    _write_alert_state(
        gated, {"pid": os.getpid() + 12345, "argv0": "cycle_sentinel.py", "caller": "alert_center.py:317"}
    )
    assert ct.sentinel_writer_tier("models/alert_state.json") == "live"


def test_writer_tier_none_without_fingerprint(gated):
    """旧格式（无 _last_writer）必须返回 None ⇒ 交给默认分级 hard，绝不放过。"""
    _write_alert_state(gated, None)
    assert ct.sentinel_writer_tier("models/alert_state.json") is None


def test_writer_tier_none_when_bad_pid(gated):
    _write_alert_state(gated, {"pid": "not-an-int", "argv0": "x", "caller": "y:1"})
    assert ct.sentinel_writer_tier("models/alert_state.json") is None


def test_writer_tier_none_for_ungated_file(gated):
    """只有登记过的台账才走指纹判据；其它文件不得被这条路径影响。"""
    _write_alert_state(gated, {"pid": os.getpid() + 1, "argv0": "x", "caller": "y:1"})
    assert ct.sentinel_writer_tier("models/prediction_history.json") is None


def test_writer_tier_none_when_file_missing(gated):
    assert ct.sentinel_writer_tier("models/alert_state.json") is None


# ---------------------------------------------------------------------------
# 3. sentinel_diff 端到端：分级被覆盖，且不放宽
# ---------------------------------------------------------------------------
def _stamp(root: Path, rel: str) -> tuple[int, int]:
    st = (root / rel).stat()
    return (int(st.st_size), int(st.st_mtime_ns))


def test_diff_classifies_foreign_write_as_live(gated):
    rel = "models/alert_state.json"
    _write_alert_state(gated, {"pid": 999999, "argv0": "cycle_sentinel.py", "caller": "x:1"})
    before = {rel: (0, 0)}
    after = {rel: _stamp(gated, rel)}
    changes = ct.sentinel_diff(before, after)
    assert changes["hard"] == [], changes
    assert any(rel in item for item in changes["live"]), changes


def test_diff_classifies_own_write_as_hard(gated):
    rel = "models/alert_state.json"
    _write_alert_state(gated, {"pid": os.getpid(), "argv0": "__main__.py", "caller": "x:1"})
    before = {rel: (0, 0)}
    after = {rel: _stamp(gated, rel)}
    changes = ct.sentinel_diff(before, after)
    assert any(rel in item for item in changes["hard"]), changes
    assert changes["live"] == [], changes


def test_diff_keeps_hard_when_no_fingerprint(gated):
    rel = "models/alert_state.json"
    _write_alert_state(gated, None)
    before = {rel: (0, 0)}
    after = {rel: _stamp(gated, rel)}
    changes = ct.sentinel_diff(before, after)
    assert any(rel in item for item in changes["hard"]), changes


def test_diff_untouched_gated_file_is_quiet(gated):
    rel = "models/alert_state.json"
    _write_alert_state(gated, {"pid": 999999, "argv0": "cycle_sentinel.py", "caller": "x:1"})
    snap = {rel: _stamp(gated, rel)}
    changes = ct.sentinel_diff(snap, dict(snap))
    assert changes == {"hard": [], "warn": [], "live": []}, changes
