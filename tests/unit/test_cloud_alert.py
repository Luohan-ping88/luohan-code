"""云端告警发送单测：凭据解析优先级、占位值拒绝、fail-safe 与 SMTP 环境覆盖。

``scripts/cloud/alert.py`` 是 2026-12-15「云端定时执行 A+B」新增的模块，此前无任何
直接测试，仅 ``daily_healthcheck`` 在无凭据路径上间接调用过一次。它承担两件高风险事：

1. 凭据解析顺序：环境变量 > ``config/email_config.prod.json`` >
   ``config/email_config.json``，与 ``src/app/email_sender.py`` 保持一致；
2. fail-safe：任何 SMTP/解析异常都必须返回 False，绝不抛出——否则告警失败会掩盖
   真正的健康问题，且让 ``run_cycle.sh`` 的收尾阶段直接中断。
"""

from __future__ import annotations

import json

import pytest

from scripts.cloud import alert

_ENV_KEYS = (
    "PL5_EMAIL",
    "PL5_AUTH_CODE",
    "PL5_RECIPIENT",
    "PL5_SMTP_SERVER",
    "PL5_SMTP_PORT",
)


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    """屏蔽宿主机/CI 上可能已配置的邮件变量，保证用例可复现。"""
    for key in _ENV_KEYS:
        monkeypatch.delenv(key, raising=False)


@pytest.fixture
def fake_smtp(monkeypatch):
    """用内存桩替换 SMTP_SSL，记录连接参数与发送内容，绝不触网。"""
    instances: list["_FakeSMTP"] = []

    class _FakeSMTP:
        def __init__(self, host, port, timeout):
            self.host = host
            self.port = port
            self.timeout = timeout
            self.logged_in = None
            self.sent = None
            instances.append(self)

        def __enter__(self):
            return self

        def __exit__(self, *exc_info):
            return False

        def login(self, sender, auth_code):
            self.logged_in = (sender, auth_code)

        def send_message(self, msg):
            self.sent = msg

    monkeypatch.setattr(alert.smtplib, "SMTP_SSL", _FakeSMTP)
    return instances


def _set_env(monkeypatch, sender="bot@example.com", auth="secret", recipient=""):
    monkeypatch.setenv("PL5_EMAIL", sender)
    monkeypatch.setenv("PL5_AUTH_CODE", auth)
    monkeypatch.setenv("PL5_RECIPIENT", recipient)


def test_env_credentials_take_precedence(monkeypatch, tmp_path):
    _set_env(monkeypatch, recipient="ops@example.com")
    # 文件里放一套不同凭据，环境变量应整体胜出。
    cfg = tmp_path / "config" / "email_config.json"
    cfg.parent.mkdir(parents=True)
    cfg.write_text(
        json.dumps(
            {
                "from_email": "file@example.com",
                "auth_code": "file-auth",
                "to_email": "file-to@example.com",
            }
        ),
        encoding="utf-8",
    )

    creds = alert.resolve_credentials(tmp_path)

    assert creds == {
        "sender": "bot@example.com",
        "recipient": "ops@example.com",
        "auth_code": "secret",
        "valid": True,
    }


def test_missing_auth_marks_invalid(monkeypatch):
    monkeypatch.setenv("PL5_EMAIL", "bot@example.com")

    creds = alert.resolve_credentials()

    assert creds["valid"] is False
    assert creds["auth_code"] == ""


def test_placeholder_auth_code_is_rejected(monkeypatch):
    """``your_auth_code`` 是配置模板占位值，不得用于真实登录。"""
    _set_env(monkeypatch, auth="your_auth_code")

    assert alert.resolve_credentials()["valid"] is False


def test_recipient_falls_back_to_sender(monkeypatch):
    _set_env(monkeypatch, recipient="")

    creds = alert.resolve_credentials()

    assert creds["valid"] is True
    assert creds["recipient"] == "bot@example.com"


def test_config_file_used_when_env_missing(tmp_path):
    cfg = tmp_path / "config" / "email_config.json"
    cfg.parent.mkdir(parents=True)
    cfg.write_text(
        json.dumps(
            {
                "from_email": "file@example.com",
                "auth_code": "file-auth",
                "to_email": "file-to@example.com",
            }
        ),
        encoding="utf-8",
    )

    creds = alert.resolve_credentials(tmp_path)

    assert creds["valid"] is True
    assert creds["sender"] == "file@example.com"
    assert creds["recipient"] == "file-to@example.com"


def test_prod_config_preferred_over_plain(tmp_path):
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    (config_dir / "email_config.prod.json").write_text(
        json.dumps(
            {
                "from_email": "prod@example.com",
                "auth_code": "prod-auth",
                "to_email": "prod-to@example.com",
            }
        ),
        encoding="utf-8",
    )
    (config_dir / "email_config.json").write_text(
        json.dumps(
            {
                "from_email": "plain@example.com",
                "auth_code": "plain-auth",
                "to_email": "plain-to@example.com",
            }
        ),
        encoding="utf-8",
    )

    creds = alert.resolve_credentials(tmp_path)

    assert creds["sender"] == "prod@example.com"
    assert creds["auth_code"] == "prod-auth"


def test_corrupt_config_file_is_ignored(tmp_path):
    cfg = tmp_path / "config" / "email_config.json"
    cfg.parent.mkdir(parents=True)
    cfg.write_text("{not-json", encoding="utf-8")

    creds = alert.resolve_credentials(tmp_path)

    assert creds["valid"] is False


def test_send_alert_without_credentials_skips_smtp(monkeypatch, fake_smtp):
    def _boom(*args, **kwargs):  # pragma: no cover - 被调用即失败
        raise AssertionError("无凭据时不应建立 SMTP 连接")

    monkeypatch.setattr(alert.smtplib, "SMTP_SSL", _boom)

    assert alert.send_alert("subject", "body") is False
    assert fake_smtp == []


def test_send_alert_success_sends_text_and_html(monkeypatch, fake_smtp):
    _set_env(monkeypatch, recipient="ops@example.com")

    ok = alert.send_alert("告警标题", "纯文本正文", "<p>HTML 正文</p>")

    assert ok is True
    assert len(fake_smtp) == 1
    server = fake_smtp[0]
    assert server.logged_in == ("bot@example.com", "secret")
    msg = server.sent
    assert msg["From"] == "bot@example.com"
    assert msg["To"] == "ops@example.com"
    assert msg["Subject"] == "告警标题"
    body_types = {part.get_content_type() for part in msg.walk()}
    assert "text/plain" in body_types
    assert "text/html" in body_types


def test_send_alert_swallows_smtp_errors(monkeypatch):
    _set_env(monkeypatch)

    def _refused(*args, **kwargs):
        raise OSError("connection refused")

    monkeypatch.setattr(alert.smtplib, "SMTP_SSL", _refused)

    assert alert.send_alert("s", "b") is False


def test_smtp_host_and_port_env_override(monkeypatch, fake_smtp):
    _set_env(monkeypatch)
    monkeypatch.setenv("PL5_SMTP_SERVER", "smtp.internal")
    monkeypatch.setenv("PL5_SMTP_PORT", "2525")

    assert alert.send_alert("s", "b") is True
    assert fake_smtp[0].host == "smtp.internal"
    assert fake_smtp[0].port == 2525
    assert fake_smtp[0].timeout == alert.DEFAULT_TIMEOUT_S


def test_empty_smtp_env_falls_back_to_defaults(monkeypatch, fake_smtp):
    """CI 中未配置的 vars 会注入空串，空串必须回退默认值而不是端口转换失败。"""
    _set_env(monkeypatch)
    monkeypatch.setenv("PL5_SMTP_SERVER", "")
    monkeypatch.setenv("PL5_SMTP_PORT", "")

    assert alert.send_alert("s", "b") is True
    assert fake_smtp[0].host == "smtp.qq.com"
    assert fake_smtp[0].port == 465
