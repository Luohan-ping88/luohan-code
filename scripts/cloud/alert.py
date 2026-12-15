"""云端最小告警发送（仅标准库）。

为什么不用 ``src/app/email_sender.py``：方案 B 跑在 GitHub Actions 托管运行器上，
不安装项目依赖（pandas/numpy 等）也要能发告警；因此这里只依赖 ``smtplib``。

凭据解析顺序与 ``src/app/email_sender.py::_resolve_email_credentials`` 保持一致：
环境变量 ``PL5_EMAIL`` / ``PL5_AUTH_CODE`` / ``PL5_RECIPIENT`` 优先，
其次 ``config/email_config.prod.json``、``config/email_config.json``。

fail-safe：任何异常返回 False，绝不抛出——告警失败不得掩盖真正的健康问题。
"""

from __future__ import annotations

import json
import os
import smtplib
from email.message import EmailMessage
from pathlib import Path

DEFAULT_SMTP_SERVER = "smtp.qq.com"
DEFAULT_SMTP_PORT = 465
DEFAULT_TIMEOUT_S = 20


def resolve_credentials(root: Path | None = None) -> dict:
    """返回 {"sender","recipient","auth_code","valid"}；valid=False 表示不可用。"""
    sender = os.environ.get("PL5_EMAIL", "")
    auth = os.environ.get("PL5_AUTH_CODE", "")
    recipient = os.environ.get("PL5_RECIPIENT", "")

    if not auth and root is not None:
        for rel in ("config/email_config.prod.json", "config/email_config.json"):
            path = Path(root) / rel
            if not path.exists():
                continue
            try:
                cfg = json.loads(path.read_text(encoding="utf-8"))
            except Exception:
                continue
            sender = sender or cfg.get("from_email", "")
            auth = auth or cfg.get("auth_code", "")
            recipient = recipient or cfg.get("to_email", "")
            if auth:
                break

    valid = bool(auth and sender and auth != "your_auth_code")
    if valid and not recipient:
        recipient = sender
    return {"sender": sender, "recipient": recipient, "auth_code": auth, "valid": valid}


def send_alert(
    subject: str,
    body_text: str,
    body_html: str | None = None,
    root: Path | None = None,
    timeout: int = DEFAULT_TIMEOUT_S,
) -> bool:
    """发送告警邮件；成功 True，任何失败 False（不抛错）。"""
    creds = resolve_credentials(root)
    if not creds["valid"]:
        return False

    try:
        msg = EmailMessage()
        msg["From"] = creds["sender"]
        msg["To"] = creds["recipient"]
        msg["Subject"] = subject
        msg.set_content(body_text)
        if body_html:
            msg.add_alternative(body_html, subtype="html")

        # 空字符串也要回退到默认值（CI 里未配置的 vars 会注入空串）。
        host = os.environ.get("PL5_SMTP_SERVER") or DEFAULT_SMTP_SERVER
        port = int(os.environ.get("PL5_SMTP_PORT") or DEFAULT_SMTP_PORT)
        with smtplib.SMTP_SSL(host, port, timeout=timeout) as server:
            server.login(creds["sender"], creds["auth_code"])
            server.send_message(msg)
        return True
    except Exception:
        return False
