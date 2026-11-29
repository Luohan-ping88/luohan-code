"""data_fetch 去重改造的判据 / 取数入口单元测试。

覆盖范围（规格 tests/unit/test_datafetch_dedup.py）：
  * is_fresh_data_for_cycle 六类：全满足 / 跨日 / 任务未完成 / source=local(backup)
    / 字段缺失 / JSON 损坏（含反例牙齿：source=lecai 但任务未完成）；
  * get_data_for_cycle(force=False) 新鲜读盘、不新鲜回退重拉；
  * get_data_for_cycle(force=True) 恒调 update_data。

⛔ 只读测试：所有判据读取路径 monkeypatch 到 tmp_path；update_data / load_processed_data
   一律用桩替换，绝不真联网、绝不写生产 data/ models/ logs/。
"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

import src.core.data.collector as collector_mod
from src.core.data.collector import PL5DataCollectorV8

pytestmark = pytest.mark.unit

# 固定锚点：2026-11-25 23:01（cycle 未翻面，date 与 2026-11-25 一致）
_ANCHOR = datetime(2026, 11, 25, 23, 1, 0)
_ANCHOR_DATE = "2026-11-25"
_OLD_DATE = "2026-11-24"


def _write_json(path: Path, payload: Any) -> None:
    """把 payload 写成 JSON（仅写 tmp_path，绝不写生产）。"""
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def _fetch_task(status: str = "completed", error: Any = None) -> dict[str, Any]:
    """构造与生产 schema 同形的 data_fetch 任务项。"""
    return {
        "status": status,
        "start_time": "2026-11-25T23:01:00.000000+08:00",
        "end_time": "2026-11-25T23:01:01.000000+08:00",
        "result": {"record_count": 7790, "latest_period": "2026315"},
        "error": error,
        "retry_count": 0,
    }


def _workflow_payload(
    cycle_date: Any = _ANCHOR_DATE,
    task: Any = None,
    *,
    include_cycle_date: bool = True,
    include_tasks: bool = True,
) -> dict[str, Any]:
    """构造 workflow_state.json 的最小合法 payload。"""
    payload: dict[str, Any] = {}
    if include_cycle_date:
        payload["cycle_date"] = cycle_date
    if include_tasks:
        payload["tasks"] = {
            "data_fetch": _fetch_task() if task is None else task,
            "training": {"status": "pending", "error": None},
        }
    return payload


def _version_payload(
    source: str = "lecai",
    latest_period: Any = "2026315",
    *,
    include_source: bool = True,
    include_latest_period: bool = True,
) -> dict[str, Any]:
    """构造 data_version.json 的最小合法 payload。"""
    payload: dict[str, Any] = {"version": "20261125.230101", "record_count": 7790}
    if include_source:
        payload["source"] = source
    if include_latest_period:
        payload["latest_period"] = latest_period
    return payload


@pytest.fixture
def fresh_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Any, Path, Path]:
    """交付一个"判据全满足"的隔离环境 + 显式禁网哨兵。

    返回 (collector, workflow_path, version_path)。collector 不调用 __init__，
    只装配 is_fresh_data_for_cycle 所需的 version_manager.version_file，
    避免 conftest 的实例隔离种子复制带来的额外 IO。
    """
    workflow_path = tmp_path / "workflow_state.json"
    version_path = tmp_path / "data_version.json"
    _write_json(workflow_path, _workflow_payload())
    _write_json(version_path, _version_payload())

    monkeypatch.setattr(collector_mod, "WORKFLOW_STATE_PATH", workflow_path)
    monkeypatch.setattr(collector_mod, "current_cycle_start", lambda: _ANCHOR)

    def _forbid_network(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("本测试禁止真实联网")

    monkeypatch.setattr(collector_mod.requests, "get", _forbid_network)

    collector = PL5DataCollectorV8.__new__(PL5DataCollectorV8)
    collector.version_manager = SimpleNamespace(version_file=version_path)
    return collector, workflow_path, version_path


# ═══════════════════════════════════════════════════════════════════
# is_fresh_data_for_cycle —— 六类判据
# ═══════════════════════════════════════════════════════════════════


def test_is_fresh_all_conditions_true(fresh_env: tuple[Any, Path, Path]) -> None:
    """① 全满足 → True，且判据读取不得改写任何文件（只读语义）。"""
    collector, workflow_path, version_path = fresh_env
    before = (workflow_path.read_bytes(), version_path.read_bytes())

    assert collector.is_fresh_data_for_cycle() is True

    assert (workflow_path.read_bytes(), version_path.read_bytes()) == before


def test_is_fresh_cycle_date_mismatch_false(fresh_env: tuple[Any, Path, Path]) -> None:
    """② 跨日新周期：cycle_date 落后于当前锚点 → False。"""
    collector, workflow_path, _ = fresh_env
    _write_json(workflow_path, _workflow_payload(cycle_date=_OLD_DATE))

    assert collector.is_fresh_data_for_cycle() is False


def test_is_fresh_task_not_completed_false(fresh_env: tuple[Any, Path, Path]) -> None:
    """③ 中途续跑：data_fetch 未完成/带错误 → False。"""
    collector, workflow_path, _ = fresh_env

    _write_json(workflow_path, _workflow_payload(task=_fetch_task(status="running")))
    assert collector.is_fresh_data_for_cycle() is False

    _write_json(workflow_path, _workflow_payload(task=_fetch_task(error="network timeout")))
    assert collector.is_fresh_data_for_cycle() is False


@pytest.mark.parametrize("fallback_source", ["local", "backup"])
def test_is_fresh_fallback_source_false(
    fresh_env: tuple[Any, Path, Path], fallback_source: str
) -> None:
    """④ 联网失败：source=local/backup 兜底产物 → False。"""
    collector, _, version_path = fresh_env
    _write_json(version_path, _version_payload(source=fallback_source))

    assert collector.is_fresh_data_for_cycle() is False


@pytest.mark.parametrize(
    "mutator",
    [
        "drop_cycle_date",
        "drop_tasks",
        "drop_status",
        "drop_error",
        "drop_source",
        "drop_latest_period",
        "empty_latest_period",
    ],
)
def test_is_fresh_missing_or_empty_field_false(
    fresh_env: tuple[Any, Path, Path], mutator: str
) -> None:
    """⑤ 字段缺失 / 空值 → False（fail-safe，绝不靠单一字段判新鲜）。"""
    collector, workflow_path, version_path = fresh_env

    if mutator == "drop_cycle_date":
        _write_json(workflow_path, _workflow_payload(include_cycle_date=False))
    elif mutator == "drop_tasks":
        _write_json(workflow_path, _workflow_payload(include_tasks=False))
    elif mutator == "drop_status":
        task = _fetch_task()
        del task["status"]
        _write_json(workflow_path, _workflow_payload(task=task))
    elif mutator == "drop_error":
        task = _fetch_task()
        del task["error"]
        _write_json(workflow_path, _workflow_payload(task=task))
    elif mutator == "drop_source":
        _write_json(version_path, _version_payload(include_source=False))
    elif mutator == "drop_latest_period":
        _write_json(version_path, _version_payload(include_latest_period=False))
    else:
        _write_json(version_path, _version_payload(latest_period="  "))

    assert collector.is_fresh_data_for_cycle() is False


@pytest.mark.parametrize("target", ["workflow", "version"])
def test_is_fresh_broken_json_false(
    fresh_env: tuple[Any, Path, Path], target: str
) -> None:
    """⑥ JSON 损坏 → False（异常统一吞掉并按不新鲜处理）。"""
    collector, workflow_path, version_path = fresh_env
    broken_path = workflow_path if target == "workflow" else version_path
    broken_path.write_text("{not-valid-json", encoding="utf-8")

    assert collector.is_fresh_data_for_cycle() is False


def test_is_fresh_file_missing_false(fresh_env: tuple[Any, Path, Path]) -> None:
    """判据文件缺失 → False（fail-safe）。"""
    collector, workflow_path, _ = fresh_env
    workflow_path.unlink(missing_ok=True)

    assert collector.is_fresh_data_for_cycle() is False


def test_counterexample_lecai_source_but_task_incomplete(
    fresh_env: tuple[Any, Path, Path],
) -> None:
    """反例有牙齿：伪造 source=lecai 但 data_fetch 未完成，仍必须 False。"""
    collector, workflow_path, version_path = fresh_env
    _write_json(version_path, _version_payload(source="lecai"))
    _write_json(workflow_path, _workflow_payload(task=_fetch_task(status="failed", error="boom")))

    assert collector.is_fresh_data_for_cycle() is False


# ═══════════════════════════════════════════════════════════════════
# get_data_for_cycle —— 新鲜读盘 / 不新鲜重拉 / force 恒重拉
# ═══════════════════════════════════════════════════════════════════


def test_get_data_for_cycle_fresh_reads_processed(
    fresh_env: tuple[Any, Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    """force=False 且判据命中 → 只调 load_processed_data，不调 update_data。"""
    collector, _, _ = fresh_env
    calls: list[str] = []
    sentinel = object()

    monkeypatch.setattr(
        collector,
        "load_processed_data",
        lambda: calls.append("load") or sentinel,
    )
    monkeypatch.setattr(
        collector,
        "update_data",
        lambda: calls.append("update") or object(),
    )

    result = collector.get_data_for_cycle()

    assert result is sentinel
    assert calls == ["load"]


def test_get_data_for_cycle_stale_falls_back_to_update(
    fresh_env: tuple[Any, Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    """force=False 且判据不新鲜 → 只调 update_data，不读盘。"""
    collector, workflow_path, _ = fresh_env
    _write_json(workflow_path, _workflow_payload(cycle_date=_OLD_DATE))
    calls: list[str] = []
    sentinel = object()

    monkeypatch.setattr(
        collector,
        "load_processed_data",
        lambda: calls.append("load") or object(),
    )
    monkeypatch.setattr(
        collector,
        "update_data",
        lambda: calls.append("update") or sentinel,
    )

    result = collector.get_data_for_cycle()

    assert result is sentinel
    assert calls == ["update"]


@pytest.mark.parametrize("make_stale", [False, True])
def test_get_data_for_cycle_force_always_updates(
    fresh_env: tuple[Any, Path, Path],
    monkeypatch: pytest.MonkeyPatch,
    make_stale: bool,
) -> None:
    """force=True 恒调 update_data，与判据命中与否无关（链首语义）。"""
    collector, workflow_path, _ = fresh_env
    if make_stale:
        _write_json(workflow_path, _workflow_payload(cycle_date=_OLD_DATE))
    calls: list[str] = []
    sentinel = object()

    monkeypatch.setattr(
        collector,
        "load_processed_data",
        lambda: calls.append("load") or object(),
    )
    monkeypatch.setattr(
        collector,
        "update_data",
        lambda: calls.append("update") or sentinel,
    )

    result = collector.get_data_for_cycle(force=True)

    assert result is sentinel
    assert calls == ["update"]
