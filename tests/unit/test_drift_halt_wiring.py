# -*- coding: utf-8 -*-
"""T-10 校准漂移熔断→降级通知接线回归测试（第十二轮 P2-9 2026-12-03 新增）。

验证 reporting._evaluate_drift_and_notify() 在真实 halt 时：
  (1) 阻断主预测邮件（send_email=False）；
  (2) 确实调用 send_degraded_drift_notice(state, period, LOGS_DIR)；
以及 fail-open / 异常吞掉语义不退化。
不发真实邮件（mock email_sender），不写生产 state（mock evaluate/is_halt_active）。
"""
import src.app.email_sender as es
import src.app.tasks.reporting as reporting
import src.core.monitor.calibration_drift_guard as cdg


def _setup(tmp_path, monkeypatch):
    """构造归档文件存在的目录布局，使 helper 走到 evaluate() 分支。"""
    logs_dir = tmp_path / "logs"
    logs_dir.mkdir()
    arch = logs_dir.parent / "data" / "archive" / "prediction_archive.json"
    arch.parent.mkdir(parents=True, exist_ok=True)
    arch.write_text("{}")
    monkeypatch.setattr(reporting, "LOGS_DIR", logs_dir)
    return logs_dir


def test_halt_blocks_main_email_and_calls_degraded_notice(tmp_path, monkeypatch):
    logs_dir = _setup(tmp_path, monkeypatch)
    halt_state = {
        "halt": True, "ece": 0.12, "empirical_coverage": 0.71,
        "reasons": ["ECE 0.120 > 阈值 0.09"], "n_records": 60,
    }
    calls = []
    monkeypatch.setattr(cdg, "evaluate", lambda *a, **k: halt_state)
    monkeypatch.setattr(cdg, "is_halt_active", lambda: True)
    monkeypatch.setattr(
        es, "send_degraded_drift_notice",
        lambda state, period, logs: calls.append((state, period, logs)) or True,
    )

    send_email, state = reporting._evaluate_drift_and_notify("2026320")

    assert send_email is False            # 主邮件被阻断
    assert state is halt_state
    assert len(calls) == 1                # 降级通知确实被调用
    assert calls[0] == (halt_state, "2026320", logs_dir)


def test_healthy_sends_main_email_no_notice(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch)
    calls = []
    monkeypatch.setattr(cdg, "evaluate", lambda *a, **k: {"halt": False, "warning": False})
    monkeypatch.setattr(cdg, "is_halt_active", lambda: False)
    monkeypatch.setattr(es, "send_degraded_drift_notice", lambda *a, **k: calls.append(1))

    send_email, state = reporting._evaluate_drift_and_notify("2026321")

    assert send_email is True
    assert calls == []                    # 健康时不发降级通知


def test_evaluate_exception_fail_open(tmp_path, monkeypatch):
    """守卫自身故障 → fail-open 按正常发送，不阻断、不抛。"""
    _setup(tmp_path, monkeypatch)

    def boom(*a, **k):
        raise RuntimeError("guard down")

    monkeypatch.setattr(cdg, "evaluate", boom)
    monkeypatch.setattr(cdg, "is_halt_active", lambda: True)  # 不应被触达
    monkeypatch.setattr(es, "send_degraded_drift_notice", lambda *a, **k: None)

    send_email, state = reporting._evaluate_drift_and_notify("2026322")

    assert send_email is True
    assert state == {}


def test_degraded_notice_exception_is_swallowed(tmp_path, monkeypatch):
    """降级通知发送异常被吞掉：主邮件仍阻断（halt 已生效），主循环不崩。"""
    _setup(tmp_path, monkeypatch)
    monkeypatch.setattr(cdg, "evaluate", lambda *a, **k: {"halt": True})
    monkeypatch.setattr(cdg, "is_halt_active", lambda: True)

    def boom_notice(*a, **k):
        raise RuntimeError("smtp down")

    monkeypatch.setattr(es, "send_degraded_drift_notice", boom_notice)

    send_email, _ = reporting._evaluate_drift_and_notify("2026323")

    assert send_email is False
