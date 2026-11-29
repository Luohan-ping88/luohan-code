"""O-74 一次性补发工具：补发第 2026272 期预测报告邮件。

背景（2026-10-13 06:35 实测）：
    本周期 `send_report` 首次执行 05:25:58 在 `smtplib.SMTP_SSL()` **握手阶段**抛
    `[SSL: WRONG_VERSION_NUMBER]`（login/sendmail 均未发生 ⇒ 邮件确未发出）；
    WorkflowOrchestrator 05:26:07 重试时，`logs/email_send_lock.json` 仍停在
    `status=sending`（10 分钟去重窗口）⇒ 被"去重"跳过，外层却报 SUCCESS 并打 ✓。
    ⇒ 客户本周期**未收到**邮件（本地 HTML/TXT 已落盘）。

本脚本只做一件事：用与生产完全相同的 `EmailSender` 通道、凭据来源（env 覆盖优先，F-06）
与报告正文，补发一次 2026272 期报告；成功后按生产约定写回 `status=sent` 锁。

幂等 & 安全：
    - 发送前检查锁：若已是 sent 且 ts 在 6h 内 ⇒ 直接退出（不重复发）。
    - 本脚本不修改任何生产代码、不触碰开奖数据与已落盘预测。
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from src.app.email_sender import EmailSender  # noqa: E402
from src.core.utils.atomic_io import atomic_write_json  # noqa: E402
from src.core.utils.time_utils import now_utc8  # noqa: E402

PERIOD = 2026272
LOCK_PATH = REPO / "logs" / "email_send_lock.json"
HTML = REPO / "data" / "archive" / "reports" / f"email_{PERIOD}.html"
TXT = REPO / "results" / f"prediction_{PERIOD}_report.txt"


def _load_config() -> dict:
    cfg = json.loads((REPO / "config" / "email_config.json").read_text(encoding="utf-8"))
    return cfg


def main() -> int:
    cfg = _load_config()
    server = os.environ.get("PL5_SMTP_SERVER") or cfg["smtp_server"]
    port = int(os.environ.get("PL5_SMTP_PORT") or cfg["smtp_port"])
    sender_email = os.environ.get("PL5_EMAIL") or cfg["from_email"]
    auth_code = os.environ.get("PL5_AUTH_CODE") or cfg.get("auth_code", "")
    recipient = os.environ.get("PL5_RECIPIENT") or cfg["to_email"]

    # 幂等闸门：已成功发送则不重复发
    if LOCK_PATH.exists():
        lock = json.loads(LOCK_PATH.read_text(encoding="utf-8"))
        if (
            lock.get("period") == PERIOD
            and lock.get("status") == "sent"
            and (now_utc8().timestamp() - float(lock.get("ts") or 0)) < 6 * 3600
        ):
            print(f"[O-74] 锁显示 {PERIOD} 已 sent（{lock.get('ts')}），跳过补发")
            return 0

    if not HTML.exists() or not TXT.exists():
        print(f"[O-74] 报告文件缺失: {HTML} / {TXT}")
        return 2

    html_content = HTML.read_text(encoding="utf-8")
    text_content = TXT.read_text(encoding="utf-8")
    subject = f"排列五第{PERIOD}期预测分析报告 V10.3 - {now_utc8().strftime('%Y-%m-%d')}"

    print(f"[O-74] 补发 {PERIOD} -> {recipient} via {server}:{port}")
    sender = EmailSender(sender_email, auth_code, smtp_server=server, smtp_port=port)
    sender.send_report(
        recipient_email=recipient,
        subject=subject,
        html_content=html_content,
        text_content=text_content,
    )

    atomic_write_json(LOCK_PATH, {"period": PERIOD, "ts": now_utc8().timestamp(), "status": "sent"})
    print(f"[O-74] 补发成功，锁已写回 sent: {LOCK_PATH}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
