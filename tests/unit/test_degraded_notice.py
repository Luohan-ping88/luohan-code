# -*- coding: utf-8 -*-
"""T-09 校准漂移降级通知邮件单元测试（第九轮 2026-12-03 新增）。"""
import json
import time

import src.app.email_sender as es
from src.app.email_sender import (
    _notice_already_sent,
    send_degraded_drift_notice,
)


class _FakeSender:
    def __init__(self, fail_times=0, auth_fail=False):
        self.calls = []
        self._fail_times = fail_times
        self._auth_fail = auth_fail

    def send_report(self, recipient_email, subject, html_content, text_content=None):
        self.calls.append(
            {"recipient": recipient_email, "subject": subject, "html": html_content}
        )
        if self._auth_fail:
            import smtplib

            raise smtplib.SMTPAuthenticationError(535, b"auth fail")
        if self._fail_times > 0:
            self._fail_times -= 1
            raise RuntimeError("transient")
        return True


def _patch(monkeypatch, cred_valid=True, sender=None):
    if cred_valid:
        monkeypatch.setattr(
            es,
            "_resolve_email_credentials",
            lambda: {"sender": "a@b.com", "recipient": "c@d.com",
                     "auth_code": "secret", "valid": True},
        )
    else:
        monkeypatch.setattr(
            es,
            "_resolve_email_credentials",
            lambda: {"sender": "", "recipient": "", "auth_code": "", "valid": False},
        )
    monkeypatch.setattr(es, "EmailSender", lambda *a, **k: sender)


class TestSendDegradedDriftNotice:
    def test_valid_creds_sends_and_writes_lock(self, tmp_path, monkeypatch):
        fake = _FakeSender()
        _patch(monkeypatch, sender=fake)
        ok = send_degraded_drift_notice(
            {"halt": True, "ece": 0.12, "empirical_coverage": 0.72,
             "reasons": ["ECE 超阈值"], "window": 60, "n_records": 60},
            "2026300", tmp_path,
        )
        assert ok is True
        assert len(fake.calls) == 1
        assert "2026300" in fake.calls[0]["subject"]
        assert "降级通知" in fake.calls[0]["subject"]
        assert "0.1200" in fake.calls[0]["html"]
        lock = json.loads((tmp_path / "drift_degraded_notice_lock.json").read_text(encoding="utf-8"))
        assert lock["period"] == "2026300"
        assert lock["status"] == "sent"

    def test_dedup_skips_second_send(self, tmp_path, monkeypatch):
        fake = _FakeSender()
        _patch(monkeypatch, sender=fake)
        assert send_degraded_drift_notice({"halt": True}, "2026301", tmp_path) is True
        assert send_degraded_drift_notice({"halt": True}, "2026301", tmp_path) is True
        assert len(fake.calls) == 1  # 第二次被去重

    def test_different_period_still_sends(self, tmp_path, monkeypatch):
        fake = _FakeSender()
        _patch(monkeypatch, sender=fake)
        send_degraded_drift_notice({"halt": True}, "2026301", tmp_path)
        send_degraded_drift_notice({"halt": True}, "2026302", tmp_path)
        assert len(fake.calls) == 2

    def test_invalid_creds_returns_false_no_send(self, tmp_path, monkeypatch):
        fake = _FakeSender()
        _patch(monkeypatch, cred_valid=False, sender=fake)
        ok = send_degraded_drift_notice({"halt": True}, "2026301", tmp_path)
        assert ok is False
        assert fake.calls == []

    def test_transient_failure_retries_then_succeeds(self, tmp_path, monkeypatch):
        fake = _FakeSender(fail_times=1)
        _patch(monkeypatch, sender=fake)
        # 避免真实 sleep 拖慢测试
        monkeypatch.setattr(es.time, "sleep", lambda *_a, **_k: None)
        ok = send_degraded_drift_notice({"halt": True}, "2026303", tmp_path)
        assert ok is True
        assert len(fake.calls) == 2  # 第一次抛，第二次成功

    def test_auth_failure_no_retry(self, tmp_path, monkeypatch):
        fake = _FakeSender(auth_fail=True)
        _patch(monkeypatch, sender=fake)
        monkeypatch.setattr(es.time, "sleep", lambda *_a, **_k: None)
        ok = send_degraded_drift_notice({"halt": True}, "2026304", tmp_path)
        assert ok is False
        assert len(fake.calls) == 1

    def test_outer_exception_is_swallowed(self, tmp_path, monkeypatch):
        # 模拟凭据解析抛异常 → fail-safe 返回 False，不抛出
        def boom():
            raise RuntimeError("boom")
        monkeypatch.setattr(es, "_resolve_email_credentials", boom)
        ok = send_degraded_drift_notice({"halt": True}, "2026305", tmp_path)
        assert ok is False


def test_notice_already_sent_logic(tmp_path):
    lock = tmp_path / "drift_degraded_notice_lock.json"
    assert _notice_already_sent(lock, "2026300") is False
    lock.write_text(json.dumps({"period": "2026300", "ts": time.time()}), encoding="utf-8")
    assert _notice_already_sent(lock, "2026300") is True
    assert _notice_already_sent(lock, "2026301") is False
    # 过期锁不算
    lock.write_text(json.dumps({"period": "2026300", "ts": time.time() - 7 * 3600}), encoding="utf-8")
    assert _notice_already_sent(lock, "2026300") is False
