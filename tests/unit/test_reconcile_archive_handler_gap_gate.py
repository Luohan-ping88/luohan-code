"""task_reconcile_archive 断号闸门接线测试（2026-12-07）。

ddd2aea 给日循环的 ``TaskHandlersMixin.task_reconcile_archive`` 增加两条契约：
1. 从 ``logs/final_prediction.json`` 与 ``logs/pre_sale_prediction.json`` 取
   ``next_period`` 的**最大值**作为 ``latest_prediction_period`` 传给 ``reconcile_all``；
   文件缺失/损坏/非数字时跳过并不中断；
2. ``summary["gap_ok"] is False`` 时必须 ``fail_task("reconcile_archive", ...)``，
   不得静默 complete；``gap_ok`` 缺省（旧 summary）按 True 兼容。

隔离：``ROOT`` 通过 monkeypatch 模块 ``__file__`` 重定向到 tmp_path，
``LOGS_DIR`` / ``PROCESSED_DATA_DIR`` / ``reconcile_all`` / ``replay_gate`` 全部替换，
测试不读写生产 data/models/logs。
"""

import json
import logging

import pytest

import scripts.prediction_archive as pa
import src.app._scheduler_task_handlers as handlers
import src.core.config as config
import src.core.learning.replay_gate as replay_gate_mod
import src.core.models.calibration_matrix as cm_mod


class _Orch:
    def __init__(self):
        self.started = []
        self.completed = []
        self.failed = []

    def start_task(self, name):
        self.started.append(name)

    def complete_task(self, name):
        self.completed.append(name)

    def fail_task(self, name, msg):
        self.failed.append((name, msg))


class _Host:
    workflow_enabled = True

    def __init__(self):
        self.orchestrator = _Orch()


@pytest.fixture()
def env(tmp_path, monkeypatch):
    logs = tmp_path / "logs"
    logs.mkdir()
    processed = tmp_path / "processed"
    monkeypatch.setattr(handlers, "LOGS_DIR", logs)
    # ROOT = Path(__file__).resolve().parent.parent.parent → 重定向后 ROOT == tmp_path
    monkeypatch.setattr(
        handlers, "__file__", str(tmp_path / "src" / "app" / "_scheduler_task_handlers.py")
    )
    monkeypatch.setattr(config, "PROCESSED_DATA_DIR", processed)
    monkeypatch.setattr(replay_gate_mod, "replay_gate", lambda *a, **k: {"verdict": "PASS"})
    return {"root": tmp_path, "logs": logs, "processed": processed}


@pytest.fixture()
def calls(monkeypatch):
    recorded = {"reconcile": [], "audit": 0}

    def _reconcile(csv, latest_prediction_period=None):
        recorded["reconcile"].append(
            {"csv": csv, "latest_prediction_period": latest_prediction_period}
        )
        return recorded["summary"]

    def _audit():
        recorded["audit"] += 1
        return {"n_reconciled": 0, "best_position": "wan", "worst_position": "ge"}

    monkeypatch.setattr(pa, "reconcile_all", _reconcile)
    monkeypatch.setattr(pa, "build_audit", _audit)
    # 【P2-2 2026-12-12】隔离对账后自动重拟合：默认 stub 成功，避免既有 gap_ok=True
    # 用例无参调用 refit_default() 写入生产 models/calibration_matrix.json
    # （触发 O-8 生产零写入哨兵）。需验证接线契约的用例在自身 monkeypatch 中覆盖。
    monkeypatch.setattr(
        cm_mod,
        "refit_default",
        lambda *a, **k: {"ok": True, "meta": {"n_periods": 0}},
    )
    return recorded


def _pred(logs, name, period):
    (logs / name).write_text(json.dumps({"next_period": period}), encoding="utf-8")


def _gap_summary(reason="归档落后 2 期", gaps=None):
    return {
        "reconciled": 0,
        "pending": 0,
        "total": 1,
        "gap_ok": False,
        "gap": {"ok": False, "reason": reason},
        "gaps": gaps or [2026325, 2026326],
    }


def test_latest_period_is_max_of_final_and_pre_sale(env, calls):
    calls["summary"] = {"reconciled": 0, "gap_ok": True}
    _pred(env["logs"], "final_prediction.json", 2026326)
    _pred(env["logs"], "pre_sale_prediction.json", 2026327)
    host = _Host()

    assert handlers.TaskHandlersMixin.task_reconcile_archive(host) is True

    assert calls["reconcile"] == [
        {
            "csv": str(env["processed"] / "pl5_processed.csv"),
            "latest_prediction_period": 2026327,
        }
    ]
    assert host.orchestrator.started == ["reconcile_archive"]
    assert host.orchestrator.completed == ["reconcile_archive"]
    assert host.orchestrator.failed == []


def test_gap_failure_calls_fail_task_not_complete(env, calls):
    calls["summary"] = _gap_summary(reason="归档落后 2 期")
    host = _Host()

    assert handlers.TaskHandlersMixin.task_reconcile_archive(host) is False

    assert host.orchestrator.failed == [("reconcile_archive", "归档断号: 归档落后 2 期")]
    assert host.orchestrator.completed == []
    assert host.orchestrator.started == ["reconcile_archive"]


def test_legacy_summary_without_gap_ok_still_completes(env, calls):
    # 旧版 summary 无 gap_ok 键：按 True 兼容，不得误判失败
    calls["summary"] = {"reconciled": 0, "pending": 3, "total": 3}
    host = _Host()

    assert handlers.TaskHandlersMixin.task_reconcile_archive(host) is True

    assert host.orchestrator.completed == ["reconcile_archive"]
    assert host.orchestrator.failed == []


def test_new_internal_gap_fails_with_specific_message(env, calls):
    """b97ee21：尾部无断号但出现新增内部空洞，也必须 FAIL 并给出专属消息。"""
    calls["summary"] = {
        "reconciled": 0,
        "gap_ok": True,
        "gap": {"ok": True, "reason": "归档无尾部断号"},
        "gaps": [],
        "internal_gaps": [2026325],
        "new_internal_gaps": [2026325],
    }
    host = _Host()

    assert handlers.TaskHandlersMixin.task_reconcile_archive(host) is False

    assert host.orchestrator.failed == [
        ("reconcile_archive", "归档新增内部断号: [2026325]")
    ]
    assert host.orchestrator.completed == []
    assert host.orchestrator.started == ["reconcile_archive"]


def test_known_internal_holes_still_complete(env, calls):
    """已知基线空洞（new_internal_gaps 为空）不阻断对账任务。"""
    calls["summary"] = {
        "reconciled": 0,
        "gap_ok": True,
        "gap": {"ok": True, "reason": "归档无尾部断号"},
        "gaps": [],
        "internal_gaps": [2026320, 2026321],
        "new_internal_gaps": [],
    }
    host = _Host()

    assert handlers.TaskHandlersMixin.task_reconcile_archive(host) is True

    assert host.orchestrator.completed == ["reconcile_archive"]
    assert host.orchestrator.failed == []


def test_corrupt_prediction_file_is_skipped(env, calls):
    calls["summary"] = {"reconciled": 0, "gap_ok": True}
    (env["logs"] / "final_prediction.json").write_text("{broken", encoding="utf-8")
    _pred(env["logs"], "pre_sale_prediction.json", 2026327)

    assert handlers.TaskHandlersMixin.task_reconcile_archive(_Host()) is True

    assert calls["reconcile"][0]["latest_prediction_period"] == 2026327


def test_missing_prediction_files_pass_none(env, calls):
    calls["summary"] = {"reconciled": 0, "gap_ok": True}

    assert handlers.TaskHandlersMixin.task_reconcile_archive(_Host()) is True

    assert calls["reconcile"][0]["latest_prediction_period"] is None


def test_build_audit_runs_when_reconciled_positive(env, calls):
    calls["summary"] = {"reconciled": 2, "gap_ok": True}

    assert handlers.TaskHandlersMixin.task_reconcile_archive(_Host()) is True

    assert calls["audit"] == 1


def test_reconcile_all_exception_fails_task(env, calls, monkeypatch):
    def _boom(_csv, latest_prediction_period=None):
        raise ValueError("csv missing")

    monkeypatch.setattr(pa, "reconcile_all", _boom)
    host = _Host()

    assert handlers.TaskHandlersMixin.task_reconcile_archive(host) is False

    assert host.orchestrator.failed == [("reconcile_archive", "csv missing")]
    assert host.orchestrator.completed == []


# ─────────────────────────────────────────────
# 降级路径：workflow / 复盘 / 覆盖舱门异常均不得阻断主链返回值
# ─────────────────────────────────────────────
def test_start_task_exception_is_swallowed(env, calls):
    calls["summary"] = {"reconciled": 0, "gap_ok": True}

    class _StartBoomOrch(_Orch):
        def start_task(self, name):
            raise RuntimeError("workflow db locked")

    host = _Host()
    host.orchestrator = _StartBoomOrch()

    assert handlers.TaskHandlersMixin.task_reconcile_archive(host) is True
    assert len(calls["reconcile"]) == 1
    assert host.orchestrator.completed == ["reconcile_archive"]


def test_complete_task_exception_is_swallowed(env, calls):
    calls["summary"] = {"reconciled": 0, "gap_ok": True}

    class _CompleteBoomOrch(_Orch):
        def complete_task(self, name):
            raise RuntimeError("workflow state write failed")

    host = _Host()
    host.orchestrator = _CompleteBoomOrch()

    assert handlers.TaskHandlersMixin.task_reconcile_archive(host) is True


def test_fail_task_exception_keeps_false_return(env, calls):
    calls["summary"] = _gap_summary()

    class _FailBoomOrch(_Orch):
        def fail_task(self, name, msg):
            raise RuntimeError("workflow state write failed")

    host = _Host()
    host.orchestrator = _FailBoomOrch()

    assert handlers.TaskHandlersMixin.task_reconcile_archive(host) is False


def test_build_audit_exception_is_swallowed(env, calls, monkeypatch):
    calls["summary"] = {"reconciled": 2, "gap_ok": True}

    def _audit_boom():
        raise OSError("audit disk full")

    monkeypatch.setattr(pa, "build_audit", _audit_boom)

    assert handlers.TaskHandlersMixin.task_reconcile_archive(_Host()) is True


def test_replay_gate_exception_is_swallowed(env, calls, monkeypatch):
    calls["summary"] = {"reconciled": 0, "gap_ok": True}

    def _gate_boom(*_a, **_k):
        raise RuntimeError("gate unavailable")

    monkeypatch.setattr(replay_gate_mod, "replay_gate", _gate_boom)

    assert handlers.TaskHandlersMixin.task_reconcile_archive(_Host()) is True


# ─────────────────────────────────────────────
# P2-2 2026-12-12：对账后自动重拟合校准矩阵（refit_default）接线契约
# 生产 src/app/_scheduler_task_handlers.py 1724-1733：成功 INFO / 未落盘 WARNING /
# 异常被吞 WARNING；三种情况都不得阻断对账主链（仍 complete_task，返回 True）。
# ─────────────────────────────────────────────
def test_refit_success_logs_info_and_completes(env, calls, monkeypatch, caplog):
    calls["summary"] = {"reconciled": 0, "gap_ok": True}
    seen = []

    def _ok(*a, **k):
        seen.append((a, k))
        return {"ok": True, "meta": {"n_periods": 252, "cal_top8_all5": 0.41}}

    monkeypatch.setattr(cm_mod, "refit_default", _ok)
    host = _Host()

    with caplog.at_level(logging.INFO):
        assert handlers.TaskHandlersMixin.task_reconcile_archive(host) is True

    assert len(seen) == 1, "对账成功后必须恰好调用一次 refit_default"
    assert host.orchestrator.completed == ["reconcile_archive"]
    assert host.orchestrator.failed == []
    assert "校准矩阵已重拟合" in caplog.text
    assert "n_periods" in caplog.text  # meta 透传进日志


def test_refit_not_ok_logs_warning_and_still_completes(env, calls, monkeypatch, caplog):
    """降级契约：重拟合未落盘只告警，不得 fail_task，主链仍 complete。"""
    calls["summary"] = {"reconciled": 0, "gap_ok": True}

    monkeypatch.setattr(
        cm_mod, "refit_default", lambda *a, **k: {"ok": False, "reason": "not_ready"}
    )
    host = _Host()

    with caplog.at_level(logging.INFO):
        assert handlers.TaskHandlersMixin.task_reconcile_archive(host) is True

    assert host.orchestrator.completed == ["reconcile_archive"]
    assert host.orchestrator.failed == []
    assert "校准矩阵重拟合未落盘" in caplog.text
    assert "not_ready" in caplog.text


def test_refit_exception_is_swallowed_and_completes(env, calls, monkeypatch, caplog):
    """异常被吞：不得冒泡为对账失败，主链仍 complete（不影响日循环）。"""
    calls["summary"] = {"reconciled": 0, "gap_ok": True}

    def _boom(*a, **k):
        raise RuntimeError("calib disk full")

    monkeypatch.setattr(cm_mod, "refit_default", _boom)
    host = _Host()

    with caplog.at_level(logging.INFO):
        assert handlers.TaskHandlersMixin.task_reconcile_archive(host) is True

    assert host.orchestrator.completed == ["reconcile_archive"]
    assert host.orchestrator.failed == []
    assert "校准矩阵重拟合失败" in caplog.text
    assert "calib disk full" in caplog.text
