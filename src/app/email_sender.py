"""
邮件发送模块 - 发送预测报告到邮箱
V10.0版本 - 全彩色清晰版
"""
import json
import os
import smtplib
import socket
import ssl
import time
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from pathlib import Path
from typing import Any

from src.core.utils.logger import logger
from src.core.utils.time_utils import now_utc8

# ─────────────────────────────────────────────────────────────────────────────
# 【2026-12-27 邮件异常体系】把 smtplib / ssl / socket 的底层异常翻译成带分类的
# 领域异常，调用方按「是否可重试」决策，不再依赖 except Exception 兜底。
#
# 历史问题：analyze_and_send 的邮件重试链用 `except (SMTPException, SSLError,
# gaierror, TimeoutError, ConnectionError)` 拼装瞬时故障族 + 最后一道
# `except Exception` 兜底 —— 族的边界靠记忆维护，新增故障类型要么被静默归入
# 「未知」1 次即放弃（丢信），要么被误判为可重试而白等 50s。
# ─────────────────────────────────────────────────────────────────────────────


class EmailSendError(Exception):
    """邮件发送异常基类：所有发信失败都归一到本族。

    Attributes:
        category: 分类标签（auth/connection/timeout/recipient/protocol/unknown）。
        retryable: 是否值得在同一周期内重试（瞬时故障 True，配置/收件人问题 False）。
        original: 触发本异常的底层异常（保留堆栈因果）。
    """

    category = "unknown"
    retryable = False

    def __init__(self, message: str, *, original: BaseException | None = None):
        super().__init__(message)
        self.original = original

    def __str__(self) -> str:  # pragma: no cover - 仅日志格式
        base = super().__str__()
        return f"[{self.category}] {base}"


class EmailAuthError(EmailSendError):
    """认证失败（账号/授权码错误）：重试无意义。"""

    category = "auth"
    retryable = False


class EmailConnectionError(EmailSendError):
    """连接层故障（TLS/握手/DNS/连接重置）：瞬时，可重试。"""

    category = "connection"
    retryable = True


class EmailTimeoutError(EmailSendError):
    """超时（连接/读写）：瞬时，可重试。"""

    category = "timeout"
    retryable = True


class EmailRecipientError(EmailSendError):
    """收件人/发件人被拒：改配置才有意义，重试无意义。"""

    category = "recipient"
    retryable = False


class EmailProtocolError(EmailSendError):
    """SMTP 协议层错误（4xx/5xx 响应、连接被服务器断开）：可重试。"""

    category = "protocol"
    retryable = True


class EmailUnknownError(EmailSendError):
    """未归类的发送失败：保守按「不可重试」处理，但必须留痕。"""

    category = "unknown"
    retryable = False


# 分类映射表：顺序即匹配优先级（先具体后笼统）。
_CATEGORY_TYPES: dict[str, type[EmailSendError]] = {
    "auth": EmailAuthError,
    "connection": EmailConnectionError,
    "timeout": EmailTimeoutError,
    "recipient": EmailRecipientError,
    "protocol": EmailProtocolError,
    "unknown": EmailUnknownError,
}


def classify_email_exception(exc: BaseException) -> type[EmailSendError]:
    """把底层异常映射到异常类（纯函数，便于单测逐一覆盖分支）。

    判定顺序（先具体后笼统）：

    1. 已是 :class:`EmailSendError` → 原样；
    2. ``SMTPAuthenticationError`` → 认证；
    3. 收件人/发件人被拒（``SMTPRecipientsRefused`` / ``SMTPSenderRefused``）→ 收件人；
    4. ``TimeoutError``（含 ``socket.timeout``）→ 超时；
    5. ``ssl.SSLError`` / ``socket.gaierror`` / ``ConnectionError`` → 连接（瞬时）；
    6. 其余 ``SMTPException`` → 协议；
    7. 其他（含 ``FileNotFoundError`` 等非瞬时 OSError）→ 未知（不可重试）。
    """
    if isinstance(exc, EmailSendError):
        return type(exc)
    if isinstance(exc, smtplib.SMTPAuthenticationError):
        return EmailAuthError
    if isinstance(exc, (smtplib.SMTPRecipientsRefused, smtplib.SMTPSenderRefused)):
        return EmailRecipientError
    if isinstance(exc, TimeoutError):
        return EmailTimeoutError
    if isinstance(exc, (ssl.SSLError, socket.gaierror, ConnectionError)):
        return EmailConnectionError
    if isinstance(exc, smtplib.SMTPException):
        return EmailProtocolError
    return EmailUnknownError


def wrap_email_exception(exc: BaseException) -> EmailSendError:
    """构造分类后的邮件异常实例（保留原始异常为 ``original``）。"""
    cls = classify_email_exception(exc)
    if isinstance(exc, EmailSendError):
        return exc
    return cls(str(exc) or cls.__name__, original=exc)


class EmailSender:
    """邮件发送器"""

    def __init__(
        self,
        sender_email: str,
        auth_code: str,
        smtp_server: str = "smtp.qq.com",
        smtp_port: int = 465,
    ):
        self.sender_email = sender_email
        self.auth_code = auth_code
        self.smtp_server = smtp_server
        self.smtp_port = smtp_port

    def send_report(
        self, recipient_email: str, subject: str, html_content: str, text_content: str | None = None  # 需人工确认（隐式 Optional）
    ):
        """发送报告邮件。

        Raises:
            EmailAuthError: 认证失败（不可重试）
            EmailRecipientError: 收件人/发件人被拒（不可重试）
            EmailConnectionError: TLS/DNS/连接类瞬时故障（可重试）
            EmailTimeoutError: 超时（可重试）
            EmailProtocolError: SMTP 协议错误（可重试）
            EmailUnknownError: 其他未知失败（不可重试，必须留痕）

        所有底层异常统一翻译为 :class:`EmailSendError` 子类（``raise ... from exc``
        保留原始堆栈），调用方按 ``retryable`` 决定是否重试，无需再写宽泛兜底。
        """
        try:
            # 创建邮件对象
            msg = MIMEMultipart("alternative")
            msg["From"] = self.sender_email
            msg["To"] = recipient_email
            msg["Subject"] = subject

            # 添加纯文本内容
            if text_content:
                msg.attach(MIMEText(text_content, "plain", "utf-8"))

            # 添加HTML内容
            msg.attach(MIMEText(html_content, "html", "utf-8"))

            # 连接SMTP服务器并发送
            context = ssl.create_default_context()
            with smtplib.SMTP_SSL(self.smtp_server, self.smtp_port, context=context) as server:
                server.login(self.sender_email, self.auth_code)
                server.sendmail(self.sender_email, recipient_email, msg.as_string())
        except EmailSendError:
            raise
        except Exception as exc:  # 【保留宽泛·已评估】适配层边界：把底层任意异常翻译成带分类的 EmailSendError 后立即重抛，不吞异常
            raise wrap_email_exception(exc) from exc

        logger.info(f"✓ 邮件发送成功: {recipient_email}")
        return True


# ─────────────────────────────────────────────────────────────────────────────
# 【P2-7 第九轮 2026-12-03】校准漂移熔断降级通知邮件
# halt=True 时 analyze_and_send 会阻断正常预测邮件（不基于退化模型做动作）；
# 但"纯阻断、无通知"会让用户把"熔断拦截"误判为"系统没发/故障"。本模块在
# halt 触发时另发一封短通知：说明漂移指标 + 本期预测已被安全暂扣 + 下期恢复，
# 不附任何预测号码。fail-safe：任何异常返回 False，绝不抛出中断主循环。
# ─────────────────────────────────────────────────────────────────────────────

_NOTICE_LOCK_DEDUP_SECONDS = 6 * 3600  # 同期 6 小时内不重复发降级通知


def _resolve_email_credentials() -> dict:
    """与 analyze_and_send 相同的凭据解析顺序（env > prod.json > json > 旧路径）。

    返回 {"sender","recipient","auth_code","valid"}；valid=False 表示不可用。
    """
    sender = os.environ.get("PL5_EMAIL", "")
    auth = os.environ.get("PL5_AUTH_CODE", "")
    recipient = os.environ.get("PL5_RECIPIENT", "")
    if not auth:
        cfg_dir = Path(__file__).resolve().parent.parent.parent / "config"
        for cp in (
            cfg_dir / "email_config.prod.json",
            cfg_dir / "email_config.json",
            Path(__file__).resolve().parent.parent.parent / "email_config.json",
        ):
            if cp.exists():
                try:
                    ec = json.loads(cp.read_text(encoding="utf-8"))
                    sender = sender or ec.get("from_email", "")
                    auth = auth or ec.get("auth_code", "")
                    recipient = recipient or ec.get("to_email", "")
                    if auth:
                        break
                except Exception as _e:  # 边界统一捕获异常并记录（含异常对象）
                    logger.warning(f"[degraded-notice] 读取邮件配置失败 {cp}: {_e}")
    valid = bool(auth and sender and auth != "your_auth_code")
    if valid and not recipient:
        recipient = sender
    return {"sender": sender, "recipient": recipient, "auth_code": auth, "valid": valid}


def _build_degraded_notice_html(drift_state: dict, period: str) -> str:
    ece = drift_state.get("ece")
    cov = drift_state.get("empirical_coverage")
    reasons = drift_state.get("reasons") or []
    warnings = drift_state.get("warnings") or []
    reason_txt = "；".join(str(r) for r in reasons) if reasons else "（详见 logs/calibration_drift_state.json）"
    ece_txt = f"{float(ece):.4f}" if isinstance(ece, (int, float)) else "N/A"
    cov_txt = f"{float(cov):.4f}" if isinstance(cov, (int, float)) else "N/A"
    warn_extra = (
        f"<li>影子预警：{'; '.join(str(w) for w in warnings)}</li>" if warnings else ""
    )
    now_str = now_utc8().strftime("%Y-%m-%d %H:%M:%S")
    return f"""<!DOCTYPE html><html><head><meta charset="UTF-8"></head>
<body style="font-family:-apple-system,'Segoe UI','Microsoft YaHei',sans-serif;background:#FFF5F5;padding:16px;">
<div style="max-width:560px;margin:0 auto;background:#fff;border:1px solid #FFCDD2;border-radius:12px;padding:20px;box-shadow:0 4px 12px rgba(0,0,0,.06);">
  <h2 style="color:#C62828;margin:0 0 8px;">⚠️ 排列五预测降级通知</h2>
  <p style="color:#5D4037;font-size:13px;line-height:1.7;">
    第 <b>{period}</b> 期校准健康度未达标，系统已触发<b>漂移熔断</b>：
    本期预测号码已被安全暂扣（不基于退化模型输出做动作），预测仍本地归档。
  </p>
  <div style="background:#FFF3E0;border-radius:8px;padding:12px;margin:12px 0;font-size:13px;color:#5D4037;">
    <div>📊 漂移指标（近 {drift_state.get('window', 60)} 期，n={drift_state.get('n_records')}）：</div>
    <ul style="margin:6px 0 0;padding-left:20px;line-height:1.8;">
      <li>ECE（期望校准误差）= <b>{ece_txt}</b>（越小越好）</li>
      <li>Top-8 经验覆盖 = <b>{cov_txt}</b></li>
      <li>熔断原因：{reason_txt}</li>
      {warn_extra}
    </ul>
  </div>
  <p style="color:#5D4037;font-size:13px;line-height:1.7;">
    下一周期系统会重新评估校准健康度；若指标回到健康区间，预测邮件将自动恢复正常发送。
    详情可查看 <code>logs/calibration_drift_state.json</code>。
  </p>
  <p style="color:#9E9E9E;font-size:11px;margin-top:16px;">PL5 智能预测系统 · {now_str} · 本通知由系统自动生成</p>
</div>
</body></html>"""


def _notice_already_sent(lock_path: Path, period: str) -> bool:
    if not lock_path.exists():
        return False
    try:
        lock = json.loads(lock_path.read_text(encoding="utf-8"))
    except Exception:  # 边界统一捕获全部异常（兜底）
        return False
    if lock.get("period") != period:
        return False
    ts = lock.get("ts")
    return bool(ts) and (time.time() - float(ts)) < _NOTICE_LOCK_DEDUP_SECONDS


def send_degraded_drift_notice(drift_state: dict, period: str, logs_dir) -> bool:
    """halt 触发时发送降级通知邮件（不附预测）。返回是否发送成功；异常返回 False。"""
    try:
        logs_path = Path(logs_dir)
        lock_path = logs_path / "drift_degraded_notice_lock.json"
        if _notice_already_sent(lock_path, str(period)):
            logger.info(f"[degraded-notice] 第{period}期降级通知 6h 内已发，跳过重复发送")
            return True  # 视为已完成，不算失败

        cred = _resolve_email_credentials()
        if not cred["valid"]:
            logger.warning("[degraded-notice] 邮件凭据不可用，降级通知未发送（非致命）")
            return False

        html = _build_degraded_notice_html(drift_state, str(period))
        subject = f"⚠️ 排列五第{period}期预测降级通知 - {now_utc8().strftime('%Y-%m-%d')}"
        sender = EmailSender(cred["sender"], cred["auth_code"])
        # 同正常邮件：3 次重试，间隔递增；认证失败不再重试
        for attempt, delay in enumerate([5, 15, 30]):
            try:
                sender.send_report(
                    recipient_email=cred["recipient"],
                    subject=subject,
                    html_content=html,
                )
                # 成功后落去重锁
                try:
                    lock_path.parent.mkdir(parents=True, exist_ok=True)
                    lock_path.write_text(
                        json.dumps({"period": str(period), "ts": time.time(), "status": "sent"}),
                        encoding="utf-8",
                    )
                except Exception as _we:  # 边界统一捕获异常并记录（含异常对象）
                    logger.warning(f"[degraded-notice] 去重锁写入失败(非阻断): {_we}")
                logger.info(f"✓ 降级通知发送成功: {cred['recipient']}")
                return True
            except (EmailAuthError, smtplib.SMTPAuthenticationError) as auth_err:
                logger.error(f"[degraded-notice] SMTP认证失败，不再重试: {auth_err}")
                return False
            except Exception as _se:  # 边界统一捕获异常并记录（含异常对象）
                if attempt == 2:
                    logger.error(f"[degraded-notice] 发送失败(重试耗尽): {_se}")
                    return False
                time.sleep(delay)
        return False
    except Exception as _e:  # 边界统一捕获异常并记录（含异常对象）
        logger.warning(f"[degraded-notice] 降级通知发送异常(已吞掉, 不影响主循环): {_e}")
        return False


def _extract_topk_buckets(predictions):
    """从 predictions 抽取各位置的 Top-1/3/5/8 号码桶（纯计算，无副作用）。"""
    top_8, top_5, top_3, top_1 = {}, {}, {}, {}
    for pos in ["wan", "qian", "bai", "shi", "ge"]:
        top_k = predictions.get(pos, {}).get("top_k", [])
        top_8[pos] = top_k[:8]
        top_5[pos] = top_k[:5]
        top_3[pos] = top_k[:3]
        top_1[pos] = top_k[:1]
    return top_8, top_5, top_3, top_1


def _build_position_card_html(pos_name, top1, top3, top5, top8):
    """生成单个位置的预测卡片 HTML（与重构前逐字符一致）。"""
    return f"""
                <div class="position-card">
                    <div class="position-name">{pos_name}</div>
                    <div class="prediction-rows">
                        <div class="prediction-row">
                            <span class="row-label">Top 1</span>
                            <div class="number-list">
                                {''.join([f'<span class="number top1">{n}</span>' for n in top1])}
                            </div>
                        </div>
                        <div class="prediction-row">
                            <span class="row-label">Top 3</span>
                            <div class="number-list">
                                {''.join([f'<span class="number top3">{n}</span>' for n in top3])}
                            </div>
                        </div>
                        <div class="prediction-row">
                            <span class="row-label">Top 5</span>
                            <div class="number-list">
                                {''.join([f'<span class="number top5">{n}</span>' for n in top5])}
                            </div>
                        </div>
                        <div class="prediction-row">
                            <span class="row-label">Top 8</span>
                            <div class="number-list">
                                {''.join([f'<span class="number top8">{n}</span>' for n in top8])}
                            </div>
                        </div>
                    </div>
                </div>
"""


def _build_optional_model_tags(analysis_data):
    """根据 analysis_data 生成 Mamba / iTransformer 模型状态标签（active/inactive）。"""
    parts = []
    if analysis_data and "mamba" in str(analysis_data).lower():
        parts.append('<span class="model-tag active">Mamba</span>')
    else:
        parts.append('<span class="model-tag inactive">Mamba</span>')
    if analysis_data and "itransformer" in str(analysis_data).lower():
        parts.append('<span class="model-tag active">iTransformer</span>')
    else:
        parts.append('<span class="model-tag inactive">iTransformer</span>')
    return "".join(parts)


def _esc(text: Any) -> str:
    """HTML 转义（防注入 / 防破坏报告结构）。"""
    return (
        str(text)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )


def _build_direction_guidance_section() -> str:
    """【P0·SG-03】渲染方向卡章节（L0 观察）。读 logs/direction_cards_latest.json。

    验收：
      - 章节卡数 == 当日台账 accepted 卡数（latest.json 已按 accepted 聚合）。
      - 每张卡同时呈现 evidence 与 counter_evidence。
      - gate_verdict=BELOW_GATE 的卡呈现固定句式「未达准入门（不提权/不纳入可信集/不锐化）」。
    命中禁用词 -> 抛 RuntimeError（构建失败，不带回病发出）；调用方捕获后跳过章节并告警。
    """
    import json
    import os

    from src.core.config import LOGS_DIR, MODELS_DIR
    from src.core.self_learn_guidance.constants import BELOW_GATE_PHRASE
    from src.core.self_learn_guidance.wording_validator import validate_wording

    def _compact_evidence(ev: dict) -> str:
        """证据栏紧凑呈现：L0 观察卡的 paired_diff/p_perm/fdr_q 均为 null，
        原样倾倒 JSON 只会产生一长串 null 噪声。抽取 note 与非空字段，
        保留原值语义但不倾倒空槽；无内容时给明确的诚实占位。"""
        if not isinstance(ev, dict):
            return _esc(str(ev))
        note = ev.get("note")
        meaningful = {
            k: v
            for k, v in ev.items()
            if v is not None and k != "note" and not (isinstance(v, (list, dict)) and not v)
        }
        parts: list[str] = []
        if meaningful:
            parts.append(json.dumps(meaningful, ensure_ascii=False))
        if note:
            parts.append(str(note))
        return _esc(" ｜ ".join(parts)) if parts else "L0 观察：未达准入门，无配对回测证据（诚实报告）"

    def _strategy_state_line() -> str:
        """模型最新策略状态摘要（只读真源）：生效策略组合权重 Top-3 + 更新时间。
        读失败返回空串，不阻断方向卡章节；措辞避开禁用词（SG-07/I-001）。"""
        try:
            scw_path = os.path.join(str(MODELS_DIR), "strategy_combo_weights.json")
            if not os.path.exists(scw_path):
                return ""
            with open(scw_path, "r", encoding="utf-8") as fh:
                scw = json.load(fh)
            weights = scw.get("weights") or {}
            if not weights:
                return ""
            top = sorted(weights.items(), key=lambda kv: -float(kv[1]))[:3]
            top_txt = " / ".join(f"{k} {float(v):.3f}" for k, v in top)
            upd = str(scw.get("updated_at", ""))[:16]
            suffix = f"（更新 {_esc(upd)}）" if upd else ""
            return (
                f'<div class="prediction-row"><span class="row-label">生效策略</span>'
                f'<div class="number-list">{_esc(top_txt)}{suffix}</div></div>'
            )
        except Exception as _e:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[email] 策略状态摘要读取失败(非阻断): {_e}")
            return ""

    path = os.path.join(str(LOGS_DIR), "direction_cards", "direction_cards_latest.json")
    if not os.path.exists(path):
        return ""
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
        logger.warning(f"[email] 方向卡 latest 读取失败: {e}")
        return ""

    accepted = data.get("accepted", []) or []
    if not accepted:
        return ""

    # 措辞校验（SG-07）：任一卡含禁用词 -> 构建失败（不带回病发出）
    for c in accepted:
        txt = json.dumps(c.get("rationale", {}), ensure_ascii=False) + " " + json.dumps(
            c.get("direction", {}), ensure_ascii=False
        )
        ok, violations = validate_wording(txt)
        if not ok:
            raise RuntimeError(f"[email] 方向卡章节含禁用词 {violations}，构建失败（不发出）")

    rows = []
    for c in accepted:
        gv = c.get("gate_verdict", "BELOW_GATE")
        gv_text = BELOW_GATE_PHRASE if gv == "BELOW_GATE" else "检出边缘(EDGE)"
        ev = c.get("evidence", {}) or {}
        rat = c.get("rationale", {}) or {}
        counter = rat.get("counter_evidence", "无")
        rows.append(
            f"""
        <div class="position-card">
            <div class="position-name">方向卡 {_esc(c.get('card_id', ''))} · 旋钮 {_esc(c.get('knob', ''))}</div>
            <div class="prediction-rows">
                <div class="prediction-row"><span class="row-label">强度</span><div class="number-list">{_esc(c.get('strength', 'L0_OBSERVE'))}</div></div>
                <div class="prediction-row"><span class="row-label">闸门</span><div class="number-list">{_esc(gv_text)}</div></div>
                <div class="prediction-row"><span class="row-label">方向</span><div class="number-list">{_esc(json.dumps(c.get('direction', {}), ensure_ascii=False))}</div></div>
                <div class="prediction-row"><span class="row-label">证据</span><div class="number-list">{_compact_evidence(ev)}</div></div>
                <div class="prediction-row"><span class="row-label">反证</span><div class="number-list">{_esc(str(counter))}</div></div>
                <div class="prediction-row"><span class="row-label">有效期</span><div class="number-list">{_esc(c.get('valid_until', ''))}</div></div>
            </div>
        </div>
        """
        )

    return f"""
        <div class="info-card">
            <h2>🧭 自学习方向指导（L0 观察）</h2>
            <div class="info-grid">
                <div class="position-card">
                    <div class="position-name">模型最新策略状态（真源只读）</div>
                    <div class="prediction-rows">
                        {_strategy_state_line()}
                    </div>
                </div>
                {"".join(rows)}
            </div>
        </div>
    """


def generate_html_report(
    period: str, predictions: dict, analysis_data: dict, data_count: int, latest_period: str
) -> str:
    """生成HTML格式的报告 - 全彩色清晰版"""

    position_names = {"wan": "万位", "qian": "千位", "bai": "百位", "shi": "十位", "ge": "个位"}

    # 提取预测结果
    top_8, top_5, top_3, top_1 = _extract_topk_buckets(predictions)

    current_time = now_utc8().strftime("%Y-%m-%d %H:%M")

    html = f"""<!DOCTYPE html>
<html>
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>排列五第{period}期预测分析报告</title>
    <style>
        * {{ margin: 0; padding: 0; box-sizing: border-box; }}
        body {{
            font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', 'PingFang SC', 'Hiragino Sans GB', 'Microsoft YaHei', sans-serif;
            background: linear-gradient(135deg, #E8D5F2 0%, #D5E8F2 100%);
            padding: 10px;
        }}
        .container {{
            max-width: 600px;
            margin: 0 auto;
            background: linear-gradient(180deg, #FFFAF5 0%, #FFF5F0 100%);
            border-radius: 16px;
            overflow: hidden;
            box-shadow: 0 8px 32px rgba(139, 123, 232, 0.15);
        }}
        /* 头部 - 温暖渐变 */
        .header {{
            background: linear-gradient(135deg, #A8B5E8 0%, #D4A8E8 50%, #E8A8C8 100%);
            color: white;
            padding: 25px 20px;
            text-align: center;
        }}
        .header-title {{
            display: flex;
            align-items: center;
            justify-content: center;
            gap: 10px;
            margin-bottom: 6px;
        }}
        .header-icon {{
            width: 32px;
            height: 32px;
            background: rgba(255,255,255,0.25);
            border-radius: 50%;
            display: flex;
            align-items: center;
            justify-content: center;
            font-size: 16px;
            box-shadow: 0 2px 8px rgba(0,0,0,0.1);
        }}
        .header h1 {{
            font-size: 22px;
            font-weight: 700;
            margin: 0;
            color: #FFFFFF;
            text-shadow: 0 2px 4px rgba(0,0,0,0.2);
            letter-spacing: 1px;
        }}
        .header-subtitle {{
            font-size: 14px;
            margin-top: 6px;
            color: #FFFFFF;
            opacity: 0.95;
            text-shadow: 0 1px 2px rgba(0,0,0,0.1);
        }}
        /* 内容区 */
        .content {{
            padding: 18px;
        }}
        /* 信息卡片 - 柔和背景 */
        .info-card {{
            background: linear-gradient(135deg, #F0F4FF 0%, #F8F0FF 100%);
            border-radius: 12px;
            padding: 16px;
            margin-bottom: 16px;
            border: 1px solid rgba(168, 181, 232, 0.2);
        }}
        .info-card h2 {{
            font-size: 15px;
            margin-bottom: 12px;
            display: flex;
            align-items: center;
            gap: 6px;
            color: #7B68EE;
            font-weight: 700;
        }}
        .info-grid {{
            display: grid;
            grid-template-columns: 1fr 1fr;
            gap: 12px;
        }}
        .info-item {{
            display: flex;
            flex-direction: column;
            gap: 3px;
        }}
        .info-label {{
            font-size: 12px;
            color: #888888;
            font-weight: 500;
        }}
        .info-value {{
            font-size: 14px;
            font-weight: 600;
            color: #444444;
        }}
        .info-value.highlight {{
            color: #7B68EE;
            font-weight: 700;
        }}
        /* 预测结果 */
        .prediction-section {{
            margin-bottom: 16px;
        }}
        .section-header {{
            background: linear-gradient(135deg, #A8B5E8 0%, #D4A8E8 100%);
            color: white;
            padding: 12px 16px;
            border-radius: 10px;
            font-size: 14px;
            font-weight: 600;
            margin-bottom: 14px;
            box-shadow: 0 4px 12px rgba(168, 181, 232, 0.3);
        }}
        .position-card {{
            background: #FFFFFF;
            border-radius: 12px;
            padding: 16px;
            margin-bottom: 14px;
            border: 2px solid #E8E0F0;
            box-shadow: 0 2px 8px rgba(0,0,0,0.05);
        }}
        .position-name {{
            font-size: 18px;
            font-weight: 800;
            margin-bottom: 14px;
            color: #4A3FB5;
            text-shadow: 0 1px 2px rgba(0,0,0,0.05);
        }}
        .prediction-rows {{
            display: flex;
            flex-direction: column;
            gap: 12px;
        }}
        .prediction-row {{
            display: flex;
            align-items: center;
            gap: 14px;
        }}
        .row-label {{
            font-size: 14px;
            width: 55px;
            flex-shrink: 0;
            color: #555555;
            font-weight: 700;
        }}
        .number-list {{
            display: flex;
            gap: 8px;
            flex-wrap: wrap;
        }}
        .number {{
            width: 32px;
            height: 32px;
            border-radius: 50%;
            display: flex;
            align-items: center;
            justify-content: center;
            font-weight: 800;
            font-size: 15px;
            color: #FFFFFF;
            text-shadow: 0 1px 2px rgba(0,0,0,0.2);
            border: 2px solid rgba(255,255,255,0.5);
        }}
        .number.top1 {{
            background: #FF7A9A;
            box-shadow: 0 3px 8px rgba(255, 122, 154, 0.5);
        }}
        .number.top3 {{
            background: #5A9AE8;
            box-shadow: 0 3px 8px rgba(90, 154, 232, 0.5);
        }}
        .number.top5 {{
            background: #4AC4C4;
            box-shadow: 0 3px 8px rgba(74, 196, 196, 0.5);
        }}
        .number.top8 {{
            background: #8CD65A;
            box-shadow: 0 3px 8px rgba(140, 214, 90, 0.5);
        }}
        /* 模型状态 */
        .model-section {{
            background: linear-gradient(135deg, #F5FFF0 0%, #F0FFF5 100%);
            border-radius: 12px;
            padding: 14px;
            margin-bottom: 16px;
            border: 1px solid rgba(168, 232, 125, 0.2);
        }}
        .model-section h3 {{
            font-size: 14px;
            margin-bottom: 12px;
            display: flex;
            align-items: center;
            gap: 6px;
            color: #4A9A6A;
            font-weight: 700;
        }}
        .model-tags {{
            display: flex;
            flex-wrap: wrap;
            gap: 10px;
        }}
        .model-tag {{
            padding: 6px 14px;
            border-radius: 14px;
            font-size: 12px;
            font-weight: 700;
        }}
        .model-tag.active {{
            background: #E8F5E9;
            color: #2E7D32;
            border: 2px solid #81C784;
        }}
        .model-tag.inactive {{
            background: #FFEBEE;
            color: #C62828;
            border: 2px solid #EF9A9A;
        }}
        /* 风险提示 */
        .warning {{
            background: linear-gradient(135deg, #FFF9E8 0%, #FFF5D8 100%);
            border: 1px solid #FFE8A0;
            border-radius: 10px;
            padding: 14px;
            margin-top: 12px;
        }}
        .warning-title {{
            font-size: 13px;
            font-weight: 700;
            margin-bottom: 8px;
            color: #E65100;
        }}
        .warning-text {{
            font-size: 12px;
            line-height: 1.7;
            color: #5D4037;
            font-weight: 500;
        }}
        /* 底部 */
        .footer {{
            background: linear-gradient(135deg, #F8F0FF 0%, #F0F8FF 100%);
            padding: 16px;
            text-align: center;
            border-top: 1px solid rgba(168, 181, 232, 0.2);
        }}
        .footer-text {{
            font-size: 12px;
            line-height: 1.6;
            color: #7A7A9A;
            font-weight: 500;
        }}
    </style>
</head>
<body>
    <div class="container">
        <!-- 头部 -->
        <div class="header">
            <div class="header-title">
                <div class="header-icon">🎯</div>
                <h1>PL5智能预测系统</h1>
            </div>
            <div class="header-subtitle">排列五第{period}期预测分析报告</div>
        </div>

        <div class="content">
            <!-- 基本信息 -->
            <div class="info-card">
                <h2>📋 基本信息</h2>
                <div class="info-grid">
                    <div class="info-item">
                        <span class="info-label">预测期号</span>
                        <span class="info-value highlight">第{period}期</span>
                    </div>
                    <div class="info-item">
                        <span class="info-label">基于数据</span>
                        <span class="info-value">第{int(period)-1}期</span>
                    </div>
                    <div class="info-item">
                        <span class="info-label">历史数据量</span>
                        <span class="info-value">{data_count}期</span>
                    </div>
                    <div class="info-item">
                        <span class="info-label">分析时间</span>
                        <span class="info-value">{current_time}</span>
                    </div>
                </div>
            </div>

            <!-- 预测结果 -->
            <div class="prediction-section">
                <div class="section-header">🎯 预测结果 (Top 8 / 5 / 3)</div>
"""

    # 生成每个位置的预测卡片
    for pos in ["wan", "qian", "bai", "shi", "ge"]:
        pos_name = position_names.get(pos, pos)
        html += _build_position_card_html(
            pos_name,
            top_1.get(pos, []),
            top_3.get(pos, []),
            top_5.get(pos, []),
            top_8.get(pos, []),
        )

    html += """
            </div>

            <!-- 模型状态 -->
            <div class="model-section">
                <h3>🔧 模型状态</h3>
                <div class="model-tags">
                    <span class="model-tag active">Stacking</span>
                    <span class="model-tag active">HMM</span>
                    <span class="model-tag active">Copula</span>
                    <span class="model-tag active">BSTS</span>
"""

    # 根据V10模块状态显示标签
    html += _build_optional_model_tags(analysis_data)

    html += """
                </div>
            </div>
    """

    # 【P0·SG-03】方向卡章节（L0 观察）：读 latest.json 渲染；
    # 命中禁用词则构建失败告警并跳过章节（不带回病发出，非阻断报告）。
    try:
        html += _build_direction_guidance_section()
    except Exception as _e:  # 边界统一捕获异常并记录（含异常对象）
        logger.warning(f"[email] 方向卡章节渲染失败(跳过, 不阻断报告): {_e}")

    html += """
            <!-- 风险提示 -->
            <div class="warning">
                <div class="warning-title">⚠️ 风险提示</div>
                <div class="warning-text">
                    1. 彩票本质是概率游戏，任何模型均只能提升概率优势，无法保证100%中奖<br>
                    2. 本报告仅用于数理研究与规律分析，不构成购彩建议<br>
                    3. 请理性购彩，量力而行
                </div>
            </div>
        </div>

        <!-- 底部 -->
        <div class="footer">
            <div class="footer-text">
                PL5智能预测系统 V10.4 | 基于深度学习与数理统计<br>
                本报告由系统自动生成
            </div>
        </div>
    </div>
</body>
</html>
"""

    return html


if __name__ == "__main__":
    import os

    # 【M-14】原实现用 "your_email@qq.com" / "your_auth_code" 作为占位默认值：
    # ① 代码里出现形似真实凭据的字面量，容易被误当成样例直接提交；
    # ② 忘记配置时会以无效凭据连 SMTP，报出难以定位的认证错误。
    # 改为：缺失即明确报错退出。
    sender_email = os.environ.get("PL5_EMAIL")
    auth_code = os.environ.get("PL5_AUTH_CODE")

    if not sender_email or not auth_code:
        print("错误: 请先设置环境变量 PL5_EMAIL 与 PL5_AUTH_CODE 后再发送邮件")
        print("示例: set PL5_EMAIL=xxx@qq.com && set PL5_AUTH_CODE=xxxx")
        raise SystemExit(1)

    sender = EmailSender(sender_email, auth_code)

    test_predictions = {
        "wan": {"top_k": [1, 5, 0, 7, 3, 4, 8, 6]},
        "qian": {"top_k": [4, 1, 3, 5, 9, 0, 2, 7]},
        "bai": {"top_k": [9, 5, 1, 7, 4, 8, 0, 3]},
        "shi": {"top_k": [6, 4, 8, 2, 1, 5, 9, 3]},
        "ge": {"top_k": [7, 2, 9, 4, 1, 5, 3, 6]},
    }

    html = generate_html_report("2026090", test_predictions, {})

    print("HTML报告生成完成")
    print("提示: 凭据来自环境变量 PL5_EMAIL / PL5_AUTH_CODE，请勿写入代码或配置文件")
