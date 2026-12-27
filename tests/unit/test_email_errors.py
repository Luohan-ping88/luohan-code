"""邮件异常体系单测（2026-12-27）。

背景：``analyze_and_send`` 的邮件重试链原先靠
``except (SMTPException, SSLError, gaierror, TimeoutError, ConnectionError)``
拼装瞬时故障族 + 最后一道 `except Exception` 兜底。族边界靠记忆维护，新增故障
类型要么被静默归入「未知」1 次即放弃（丢信），要么被误判为可重试白等 50s。

本模块锁定三件事：
1. ``classify_email_exception`` 对每一类底层异常给出确定的分类与 ``retryable``；
2. ``EmailSender.send_report`` 把所有底层异常**翻译**为 ``EmailSendError`` 子类，
   并用 ``raise ... from exc`` 保留原始堆栈（不吞异常、不改成功路径）；
3. 分类表与重试语义一一对应（认证/收件人/未知不可重试；连接/超时/协议可重试）。
"""

from __future__ import annotations

import smtplib
import socket
import ssl

import pytest

from src.app.email_sender import (
    EmailAuthError,
    EmailConnectionError,
    EmailProtocolError,
    EmailRecipientError,
    EmailSender,
    EmailSendError,
    EmailTimeoutError,
    EmailUnknownError,
    classify_email_exception,
    wrap_email_exception,
)

# ───────────────────────── 分类表 ─────────────────────────


@pytest.mark.parametrize(
    ("exc", "expected", "retryable"),
    [
        (smtplib.SMTPAuthenticationError(535, b"auth failed"), EmailAuthError, False),
        (smtplib.SMTPRecipientsRefused({"r@e.com": (550, b"no such user")}), EmailRecipientError, False),
        (smtplib.SMTPSenderRefused(553, b"sender rejected", "s@e.com"), EmailRecipientError, False),
        (TimeoutError("timed out"), EmailTimeoutError, True),
        (socket.timeout("timed out"), EmailTimeoutError, True),
        (ssl.SSLError("[SSL: WRONG_VERSION_NUMBER]"), EmailConnectionError, True),
        (socket.gaierror(11001, "getaddrinfo failed"), EmailConnectionError, True),
        (ConnectionResetError(10054, "reset"), EmailConnectionError, True),
        (ConnectionRefusedError(10061, "refused"), EmailConnectionError, True),
        (smtplib.SMTPServerDisconnected("disconnected"), EmailProtocolError, True),
        (smtplib.SMTPDataError(451, b"try later"), EmailProtocolError, True),
        (smtplib.SMTPException("generic"), EmailProtocolError, True),
        (FileNotFoundError("attachment missing"), EmailUnknownError, False),
        (PermissionError("denied"), EmailUnknownError, False),
        (ValueError("boom"), EmailUnknownError, False),
    ],
    ids=[
        "auth",
        "recipients-refused",
        "sender-refused",
        "timeout",
        "socket-timeout",
        "ssl",
        "gaierror",
        "conn-reset",
        "conn-refused",
        "disconnected",
        "data-error",
        "smtp-generic",
        "file-not-found",
        "permission",
        "value-error",
    ],
)
def test_classify_email_exception(exc, expected, retryable):
    cls = classify_email_exception(exc)
    assert cls is expected, f"{type(exc).__name__} 应分类为 {expected.__name__}，实际 {cls.__name__}"
    assert cls.retryable is retryable


def test_auth_classified_before_protocol():
    """认证失败是 SMTPException 子类 —— 分类顺序必须先具体后笼统。"""
    exc = smtplib.SMTPAuthenticationError(535, b"auth failed")
    assert isinstance(exc, smtplib.SMTPException)
    assert classify_email_exception(exc) is EmailAuthError


def test_existing_email_send_error_is_idempotent():
    """已是领域异常时不得再包一层（避免分类信息被抹掉）。"""
    err = EmailConnectionError("boom")
    assert classify_email_exception(err) is EmailConnectionError
    assert wrap_email_exception(err) is err


def test_wrap_keeps_original_and_category_text():
    exc = ssl.SSLError("[SSL: WRONG_VERSION_NUMBER]")
    wrapped = wrap_email_exception(exc)
    assert isinstance(wrapped, EmailSendError)
    assert wrapped.original is exc
    assert "connection" in str(wrapped)


def test_category_types_table_matches_classes():
    """分类表与类属性一一对应：category 是稳定标签（监控按它聚合）。"""
    samples = {
        "auth": EmailAuthError,
        "connection": EmailConnectionError,
        "timeout": EmailTimeoutError,
        "recipient": EmailRecipientError,
        "protocol": EmailProtocolError,
        "unknown": EmailUnknownError,
    }
    for category, cls in samples.items():
        assert cls.category == category
    assert {c for c in samples} == {cls.category for cls in samples.values()}


# ─────────────── send_report 翻译层（真实 EmailSender） ───────────────


class _Server:
    """替身 SMTP_SSL：按注入的异常在 login/sendmail 处抛。"""

    def __init__(self, *, login_exc=None, send_exc=None):
        self._login_exc = login_exc
        self._send_exc = send_exc

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def login(self, *_a, **_k):
        if self._login_exc is not None:
            raise self._login_exc

    def sendmail(self, *_a, **_k):
        if self._send_exc is not None:
            raise self._send_exc


@pytest.mark.parametrize(
    ("login_exc", "send_exc", "expected"),
    [
        (smtplib.SMTPAuthenticationError(535, b"bad code"), None, EmailAuthError),
        (None, ssl.SSLError("[SSL] handshake"), EmailConnectionError),
        (None, socket.gaierror(11001, "dns"), EmailConnectionError),
        (None, TimeoutError("read timed out"), EmailTimeoutError),
        (None, smtplib.SMTPServerDisconnected("gone"), EmailProtocolError),
        (None, smtplib.SMTPRecipientsRefused({"r@e.com": (550, b"no")}), EmailRecipientError),
        (None, RuntimeError("unexpected"), EmailUnknownError),
    ],
    ids=["auth", "ssl", "dns", "timeout", "protocol", "recipient", "unknown"],
)
def test_send_report_translates_low_level_exceptions(monkeypatch, login_exc, send_exc, expected):
    server = _Server(login_exc=login_exc, send_exc=send_exc)
    monkeypatch.setattr(smtplib, "SMTP_SSL", lambda *a, **k: server)

    sender = EmailSender("s@e.com", "code")
    with pytest.raises(expected) as ei:
        sender.send_report("r@e.com", "subject", "<html></html>")

    # raise ... from exc 必须保留原始异常（堆栈因果不丢）
    assert ei.value.__cause__ is not None, "翻译时必须保留底层异常（raise ... from exc）"
    assert isinstance(ei.value, EmailSendError)


def test_send_report_success_path_unchanged(monkeypatch):
    server = _Server()
    monkeypatch.setattr(smtplib, "SMTP_SSL", lambda *a, **k: server)
    assert EmailSender("s@e.com", "code").send_report("r@e.com", "s", "<html></html>") is True


def test_send_report_does_not_swallow_keyboard_interrupt(monkeypatch):
    """BaseException（Ctrl-C/SystemExit）不得被翻译层吞掉。"""
    monkeypatch.setattr(smtplib, "SMTP_SSL", lambda *a, **k: _Server())

    class _Boom:
        def __enter__(self):
            raise KeyboardInterrupt

        def __exit__(self, *a):
            return False

    monkeypatch.setattr(smtplib, "SMTP_SSL", lambda *a, **k: _Boom())
    with pytest.raises(KeyboardInterrupt):
        EmailSender("s@e.com", "code").send_report("r@e.com", "s", "<html></html>")


# ─────────────── 调用方语义：analyze_and_send 不再有宽泛兜底 ───────────────


def test_analyze_and_send_has_no_broad_except_in_email_block():
    """静态契约：邮件发送块不得再出现 ``except Exception``（已由异常体系取代）。"""
    from pathlib import Path

    src = (Path(__file__).resolve().parents[2] / "src/app/analyze_and_send.py").read_text(
        encoding="utf-8"
    )
    start = src.index("发送邮件（最多重试3次")
    end = src.index("【去重·落盘】")
    block = src[start:end]
    # 注释里会引用历史写法（"except (SMTPException, ...)" / "except Exception"），
    # 只对**非注释行**做断言，避免把说明文字误判成实现。
    code_lines = [ln for ln in block.splitlines() if not ln.lstrip().startswith("#")]
    code = "\n".join(code_lines)
    assert "except EmailSendError" in code, "邮件重试链必须按 EmailSendError 分支处理"
    assert "except Exception" not in code, "邮件重试链不得残留宽泛 except Exception"
