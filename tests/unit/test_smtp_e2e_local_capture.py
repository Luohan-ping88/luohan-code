"""SMTP 端到端（本地捕获服务器）：真实协议走查，零真实凭据、零外网。

做法：在 127.0.0.1 起一个最小 SMTP 服务器（socketserver），把 ``EmailSender`` 的
SSL 传输替换成明文 ``smtplib.SMTP``（本地服务器无证书），其余全部走真实代码：
``send_report`` → ``smtplib`` 协议 → ``MAIL FROM`` / ``RCPT TO`` / ``DATA`` → 服务器
收下的原始报文 → 用 ``email`` 解析回 MIME 结构。

覆盖：
* 成功：主题/收件人/纯文本+HTML 双段内容逐个断言；凭据为明显的假值；
* 认证失败（535）：异常必须上抛给外层重试，不得静默成功；
* 连接失败：端口无人监听 → ``SMTPConnectError``/``ConnectionRefusedError``。

不接触真实凭据：本文件不读取 .env / config/email_config*.json，也不用真实邮箱地址。
"""

from __future__ import annotations

import email
import smtplib
import socketserver
import threading
from email.header import decode_header, make_header

import pytest

import src.app.email_sender as email_sender_mod
from src.app.email_sender import EmailAuthError, EmailConnectionError, EmailSender


class _CaptureSMTPHandler(socketserver.StreamRequestHandler):
    """最小 SMTP 服务器：支持 EHLO / AUTH(PLAIN,LOGIN) / MAIL / RCPT / DATA / QUIT。"""

    def _send(self, line: str) -> None:
        self.wfile.write((line + "\r\n").encode("utf-8"))

    def handle(self) -> None:
        server = self.server
        self._send("220 localhost PL5 capture ready")
        while True:
            raw = self.rfile.readline()
            if not raw:
                return
            line = raw.decode("utf-8", "replace").strip()
            upper = line.upper()
            if upper.startswith("EHLO"):
                self.wfile.write(
                    b"250-localhost\r\n250-AUTH LOGIN PLAIN\r\n250-8BITMIME\r\n250 OK\r\n"
                )
            elif upper.startswith("HELO"):
                self._send("250 localhost")
            elif upper.startswith("AUTH LOGIN"):
                self._send("334 VXNlcm5hbWU6")  # Username:
                self.rfile.readline()
                self._send("334 UGFzc3dvcmQ6")  # Password:
                self.rfile.readline()
                if server.allow_auth:
                    self._send("235 2.7.0 Authentication successful")
                else:
                    self._send("535 5.7.8 Authentication failed")
            elif upper.startswith("AUTH PLAIN"):
                if server.allow_auth:
                    self._send("235 2.7.0 Authentication successful")
                else:
                    self._send("535 5.7.8 Authentication failed")
            elif upper.startswith("MAIL FROM"):
                server.mail_from.append(line)
                self._send("250 2.1.0 OK")
            elif upper.startswith("RCPT TO"):
                server.rcpt_to.append(line)
                self._send("250 2.1.5 OK")
            elif upper.startswith("DATA"):
                self._send("354 End data with <CR><LF>.<CR><LF>")
                chunks: list[bytes] = []
                while True:
                    body_line = self.rfile.readline()
                    if body_line in (b".\r\n", b".\n", b"."):
                        break
                    if body_line.startswith(b".."):
                        body_line = body_line[1:]
                    chunks.append(body_line)
                server.messages.append(b"".join(chunks))
                self._send("250 2.0.0 OK: queued")
            elif upper.startswith("RSET"):
                self._send("250 OK")
            elif upper.startswith("QUIT"):
                self._send("221 2.0.0 Bye")
                return
            else:
                self._send("250 OK")


class _CaptureServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, *args, allow_auth: bool = True, **kwargs):
        kwargs.setdefault("RequestHandlerClass", _CaptureSMTPHandler)
        super().__init__(*args, **kwargs)
        self.allow_auth = allow_auth
        self.messages: list[bytes] = []
        self.mail_from: list[str] = []
        self.rcpt_to: list[str] = []


@pytest.fixture()
def smtp_capture():
    server = _CaptureServer(("127.0.0.1", 0), allow_auth=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


@pytest.fixture()
def plain_transport(monkeypatch):
    """把 SSL 传输换成明文（本地捕获服务器无证书），其余代码路径不变。"""

    def _factory(host, port, context=None, timeout=None):
        return smtplib.SMTP(host, port, timeout=timeout or 10)

    monkeypatch.setattr(email_sender_mod.smtplib, "SMTP_SSL", _factory)


def _decode(value: str) -> str:
    return str(make_header(decode_header(value)))


def test_send_report_end_to_end_into_local_capture(smtp_capture, plain_transport):
    sender = EmailSender(
        sender_email="pl5-capture@example.invalid",
        auth_code="dummy-not-a-real-auth-code",
        smtp_server="127.0.0.1",
        smtp_port=smtp_capture.server_address[1],
    )

    ok = sender.send_report(
        recipient_email="pl5-recipient@example.invalid",
        subject="PL5 预测报告 · 测试期 2026260",
        html_content="<html><body><b>HTML-段落-标记</b></body></html>",
        text_content="纯文本-段落-标记",
    )

    assert ok is True
    assert len(smtp_capture.messages) == 1
    assert "pl5-capture@example.invalid" in smtp_capture.mail_from[0]
    assert "pl5-recipient@example.invalid" in smtp_capture.rcpt_to[0]

    msg = email.message_from_bytes(smtp_capture.messages[0])
    assert _decode(msg["Subject"]) == "PL5 预测报告 · 测试期 2026260"
    assert msg["From"] == "pl5-capture@example.invalid"
    assert msg["To"] == "pl5-recipient@example.invalid"

    parts = {
        part.get_content_type(): part.get_payload(decode=True).decode("utf-8")
        for part in msg.walk()
        if part.get_content_maintype() == "text" and not part.is_multipart()
    }
    assert "纯文本-段落-标记" in parts["text/plain"]
    assert "HTML-段落-标记" in parts["text/html"]


def test_send_report_raises_on_auth_rejected(monkeypatch):
    server = _CaptureServer(("127.0.0.1", 0), allow_auth=False)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    def _factory(host, port, context=None, timeout=None):
        return smtplib.SMTP(host, port, timeout=timeout or 10)

    monkeypatch.setattr(email_sender_mod.smtplib, "SMTP_SSL", _factory)
    try:
        sender = EmailSender(
            sender_email="pl5-capture@example.invalid",
            auth_code="dummy-not-a-real-auth-code",
            smtp_server="127.0.0.1",
            smtp_port=server.server_address[1],
        )
        with pytest.raises(EmailAuthError) as ei:
            sender.send_report("pl5-recipient@example.invalid", "s", "<b>x</b>")
        # 2026-12-27 邮件异常体系：底层 smtplib 异常被翻译为领域异常，原始异常留在 __cause__
        assert isinstance(ei.value.__cause__, smtplib.SMTPAuthenticationError)
        assert ei.value.retryable is False
        assert server.messages == []
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_send_report_raises_when_server_unreachable(plain_transport):
    # 先占一个端口再立刻释放，得到一个「大概率无人监听」的端口
    probe = _CaptureServer(("127.0.0.1", 0))
    port = probe.server_address[1]
    probe.server_close()

    sender = EmailSender(
        sender_email="pl5-capture@example.invalid",
        auth_code="dummy",
        smtp_server="127.0.0.1",
        smtp_port=port,
    )
    with pytest.raises(EmailConnectionError) as ei:
        sender.send_report("pl5-recipient@example.invalid", "s", "<b>x</b>")
    # 连接类属瞬时故障（可重试），底层 OSError 族保留在 __cause__
    assert isinstance(ei.value.__cause__, OSError)
    assert ei.value.retryable is True
