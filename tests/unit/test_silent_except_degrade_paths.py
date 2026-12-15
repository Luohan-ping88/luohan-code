"""静默吞异常 → [silent-except] 留痕的降级分支回归（2026-12-14/15 提交）。

背景
----
`1d2dc92`（2026-12-14）把 6 处 ``except Exception: pass`` 改为 debug 留痕（含 exc_info），
`f8e0c96`（2026-12-15）给 O-35 清空告警补 caller。当时只加了静态文本守卫
（``test_no_silent_except``），**运行时降级分支一条都没被执行**——即"改完没跑过"。

本文件逐条驱动真实降级路径，锁死契约：
  * 吞异常语义不变：绝不向上抛、返回值/缓存/缓冲区不变；
  * 留痕语义生效：debug 日志出现且含可定位信息（模块标签 + 原因）。

所有写操作走 tmp_path / 内存；两处 scheduler handler 用假 subprocess + 绝对临时路径，
不触碰生产 data/models/logs（O-8 哨兵口径）。
"""

from __future__ import annotations

import json
import logging
import subprocess
import time as time_mod
from pathlib import Path
from types import SimpleNamespace

import pytest

import src.core.fusion.ledger as ledger_mod
import src.core.learning.experience_replay as er_mod
import src.core.learning.replay_gate as gate_mod
from src.app._scheduler_task_handlers import TaskHandlersMixin

# get_logger() 会把子 logger 级别钉在 INFO，DEBUG 留痕必须显式放开
_DEBUG_LOGGERS = (
    "PL5.src.app._scheduler_task_handlers",
    "PL5.src.core.fusion.ledger",
    "PL5.src.core.learning.experience_replay",
    "PL5.src.core.learning.replay_gate",
    "PL5.src.core.models._predictor_weight_mixin",
)


@pytest.fixture()
def debug_logs(caplog):
    for name in _DEBUG_LOGGERS:
        caplog.set_level(logging.DEBUG, logger=name)
    return caplog


def _messages(caplog, needle: str) -> list[str]:
    return [r.getMessage() for r in caplog.records if needle in r.getMessage()]


# ────────────────────────── 1. fusion ledger 序列化降级 ──────────────────────────


def test_ledger_append_non_mapping_record_never_raises(tmp_path, debug_logs):
    """record 连 dict(record) 都失败（keys() 抛错）⇒ 回填也失败，但仍只告警不抛。"""
    led = ledger_mod.ArbitrationLedger(
        cycle="20261215", enabled=True, ledger_dir=str(tmp_path), repo_root=tmp_path
    )

    class _NotMapping:
        def keys(self):
            raise RuntimeError("keys broken")

    before = list(led._buf)
    led.append(_NotMapping())  # 契约：不抛

    assert list(led._buf) == before, "序列化失败不得污染缓冲区"
    assert list(tmp_path.glob("*.jsonl")) == [], "序列化失败不得落盘"
    assert _messages(debug_logs, "回填失败"), "回填失败必须 debug 留痕"

    warns = [r.getMessage() for r in debug_logs.records if r.levelno == logging.WARNING]
    assert any("台账序列化失败" in m for m in warns), "仍须保留 WARNING 主告警"


# ────────────────────── 2. experience_replay 重试 sleep 降级 ──────────────────────


class _RunLogger:
    def __init__(self):
        self.warnings: list[str] = []

    def warning(self, msg):
        self.warnings.append(msg)


def test_retry_sleep_failure_is_swallowed_and_retry_continues(monkeypatch, debug_logs):
    """重试间隔 sleep 被打断 ⇒ 吞掉留痕，重试流程与 meta 统计不受影响。"""
    monkeypatch.setattr(er_mod, "record_prediction", lambda *a, **k: False)

    def _boom(_seconds):
        raise RuntimeError("sleep interrupted")

    monkeypatch.setattr(time_mod, "sleep", _boom)

    rl = _RunLogger()
    ok, meta = er_mod.record_prediction_with_retry(
        "p", retries=1, retry_delay_s=0.0, run_logger=rl
    )

    assert ok is False
    assert meta == {"attempts": 2, "snapshot_ok": False, "snapshot_retried": True}
    assert rl.warnings and "重试 2 次仍失败" in rl.warnings[0]
    assert _messages(debug_logs, "sleep 失败"), "sleep 失败必须 debug 留痕"


# ──────────────────────── 3. replay_gate run_logger 写入降级 ────────────────────────


class _BrokenLogger:
    def __init__(self):
        self.calls: list[str] = []

    def info(self, msg):
        self.calls.append(msg)
        raise RuntimeError("logger broken")


class _GoodLogger:
    def __init__(self):
        self.calls: list[str] = []

    def info(self, msg):
        self.calls.append(msg)


def test_log_swallows_broken_run_logger(debug_logs):
    rl = _BrokenLogger()
    gate_mod._log(rl, "info", "hello")  # 契约：不抛
    assert rl.calls == ["hello"], "调用应已发生（失败发生在写入内部）"
    assert _messages(debug_logs, "run_logger 写入失败"), "写入失败必须 debug 留痕"


def test_log_unknown_level_falls_back_to_info():
    rl = _GoodLogger()
    gate_mod._log(rl, "not-a-level", "x")
    assert rl.calls == ["x"], "未知级别必须回落 info"


# ─────────────── 4. predictor 融合配置 ledger_dir 注入降级 ───────────────


def test_fusion_cfg_ledger_dir_injection_failure_returns_cfg(monkeypatch, debug_logs):
    """ledger_dir 注入失败 ⇒ 吞掉留痕，仍返回并缓存 cfg（fail-open 不阻断预测）。"""
    import src.core.fusion.weight_arbiter as wa

    class _FrozenCfg:
        def __setattr__(self, key, value):
            raise RuntimeError(f"frozen:{key}")

    cfg = _FrozenCfg()
    monkeypatch.setattr(wa, "load_config", lambda: cfg)
    monkeypatch.setenv("PL5_FUSION_LEDGER_DIR", str(Path("C:/pl5-fake-ledger")))
    monkeypatch.delenv("PL5_FUSION_ARB", raising=False)

    from src.core.models.enhanced_predictor import EnhancedPL5Predictor

    p = EnhancedPL5Predictor.__new__(EnhancedPL5Predictor)
    p._strategy_weights = None
    p.ensemble_method = "weighted_average"
    p.feature_selection_method = None

    out = p._fusion_arb_config()

    assert out is cfg, "注入失败不得改变返回值"
    assert p._fusion_cfg_cache is cfg, "失败结果同样入缓存（同周期不重试）"
    assert _messages(debug_logs, "ledger_dir 注入失败"), "注入失败必须 debug 留痕"


# ─────────── 5. scheduler handler：快照/状态回读损坏的降级接线 ───────────


class _Orchestrator:
    def __init__(self):
        self.calls: list[tuple[str, dict]] = []

    def complete_task(self, name, payload):
        self.calls.append((name, payload))


class _SchedulerStub:
    """只装配 handler 需要的四件套，不启动调度器、不读生产配置。"""

    def __init__(self, config: dict):
        self.config = config
        self.orchestrator = _Orchestrator()
        self.workflow_enabled = True
        self.statuses: list[tuple] = []

    def log_status(self, *args):
        self.statuses.append(args)


def _fake_run(stdout: str = "", returncode: int = 0):
    return SimpleNamespace(stdout=stdout, stderr="", returncode=returncode)


def test_supervisor_sweep_bad_snapshot_degrades_to_unknown(tmp_path, monkeypatch, debug_logs):
    """快照 JSON 损坏 ⇒ 六维摘要降级为 UNKNOWN/{} ，任务仍成功收尾（非阻断）。"""
    bad = tmp_path / "bad_snapshot.json"
    bad.write_text("{ not json", encoding="utf-8")

    stub = _SchedulerStub(
        {"supervisory_subsystem": {"report_dir": "deliverables/supervisory", "snapshot_path": str(bad)}}
    )
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: _fake_run("line-1"))

    assert TaskHandlersMixin.task_supervisor_sweep(stub) is True, "非阻断必须 return True"

    name, payload = stub.orchestrator.calls[-1]
    assert name == "supervisor_sweep"
    assert payload == {
        "rc": 0, "overall": "UNKNOWN", "verdicts": {}, "next_action": None,
    }, "解析失败必须降级为 UNKNOWN/空摘要，而不是沿用脏值"
    assert _messages(debug_logs, "[silent-except][supervisor]")


def test_auto_action_sweep_bad_state_degrades_to_empty_payload(tmp_path, monkeypatch, debug_logs):
    """状态 JSON 损坏 ⇒ 决策/执行/验证全部降级为空，payload 不伪造数值。"""
    bad = tmp_path / "bad_state.json"
    bad.write_text("<<<not json>>>", encoding="utf-8")

    stub = _SchedulerStub(
        {"closed_loop_auto_action": {"mode": "shadow", "state_path": str(bad)}}
    )
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: _fake_run(""))

    assert TaskHandlersMixin.task_auto_action_sweep(stub) is True, "非阻断必须 return True"

    name, payload = stub.orchestrator.calls[-1]
    assert name == "auto_action_sweep"
    assert payload == {
        "rc": 0,
        "mode": "shadow",
        "final_action": None,
        "decision": None,
        "will_execute": None,
        "executed": None,
        "exec_result": None,
        "verify_status": None,
        "breaker_open": False,
    }
    assert _messages(debug_logs, "[silent-except][auto_action]")


def test_supervisor_sweep_happy_path_still_reports_verdicts(tmp_path, monkeypatch):
    """反向用例：快照合法时不得被降级路径吞掉（留痕分支不遮蔽正常摘要）。"""
    snap = tmp_path / "ok_snapshot.json"
    snap.write_text(
        json.dumps(
            {
                "overall": "WARN",
                "next_action": "collect_more_data",
                "dimensions": {"signal": {"verdict": "EDGE"}, "drift": None},
            }
        ),
        encoding="utf-8",
    )
    stub = _SchedulerStub(
        {"supervisory_subsystem": {"report_dir": "deliverables/supervisory", "snapshot_path": str(snap)}}
    )
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: _fake_run(""))

    assert TaskHandlersMixin.task_supervisor_sweep(stub) is True
    _, payload = stub.orchestrator.calls[-1]
    assert payload["overall"] == "WARN"
    assert payload["next_action"] == "collect_more_data"
    assert payload["verdicts"] == {"signal": "EDGE", "drift": "UNKNOWN"}


# ─────────── 6. O-35 清空告警的 caller 取栈降级（f8e0c96 兜底分支）───────────

_O35_WEIGHTS = {
    "stacking": 0.28, "hmm": 0.08, "copula": 0.08,
    "bsts": 0.14, "mamba": 0.16, "itransformer": 0.26,
}


def _bare_predictor():
    from src.core.models.enhanced_predictor import EnhancedPL5Predictor

    p = EnhancedPL5Predictor.__new__(EnhancedPL5Predictor)
    p._strategy_weights = None
    p.ensemble_method = "weighted_average"
    p.feature_selection_method = None
    return p


def _capture_clear_warning(monkeypatch, p):
    import src.core.models._predictor_weight_mixin as mixin

    calls: list[str] = []
    monkeypatch.setattr(mixin.logger, "warning", lambda fmt, *a, **k: calls.append(fmt % a))
    return mixin, calls


def test_o35_caller_unknown_when_currentframe_none(monkeypatch):
    """取栈失败（currentframe 为 None → AttributeError）⇒ caller=unknown，清空语义不变。"""
    p = _bare_predictor()
    p.apply_strategy_weights(dict(_O35_WEIGHTS))
    mixin, calls = _capture_clear_warning(monkeypatch, p)
    monkeypatch.setattr(mixin.inspect, "currentframe", lambda: None)

    p.apply_strategy_weights(None)

    assert p._strategy_weights is None, "取栈失败不得影响清空语义"
    assert calls and "caller=unknown" in calls[0]


def test_o35_caller_unknown_when_frame_lacks_back(monkeypatch):
    """f_back 为 None（无调用帧）⇒ caller=unknown，且不得抛异常。"""
    p = _bare_predictor()
    p.apply_strategy_weights(dict(_O35_WEIGHTS))
    mixin, calls = _capture_clear_warning(monkeypatch, p)
    monkeypatch.setattr(
        mixin.inspect, "currentframe", lambda: SimpleNamespace(f_back=None)
    )

    p.apply_strategy_weights(None)

    assert p._strategy_weights is None
    assert calls and "caller=unknown" in calls[0]
