"""O-74 回归锁：邮件发送 SSL 瞬时错误必须走内层重试，且成功打点不得静默。

背景（2026-10-13 周期实测）：
    `send_report` 首轮抛 ``[SSL: WRONG_VERSION_NUMBER] wrong version number``，
    而 ``ssl.SSLError`` 是 ``OSError`` 子类、**不是** ``smtplib.SMTPException`` 子类
    ⇒ 落入通用 ``except Exception`` 分支直接 ``break``，内层 3 次重试（5/15/30s）形同虚设，
    全靠 WorkflowOrchestrator 外层重试兜底；同时 ``✓ 预测和邮件发送在<名义时刻>前完成``
    只判时间不判结果，在邮件明确失败时依旧打 ✓（静默成功）。

    名义时刻（2026-10-14 起）：由 ``config.send_report_time`` 驱动（当前 21:16；旧表硬编码
    20:15 已随 23:01 时间表平移作废），由 ``test_completion_deadline_follows_config_not_hardcoded`` 锁定。

本锁不复制生产逻辑，而是用 AST 从 ``src/app/analyze_and_send.py`` **抽取真实的
邮件重试 for 循环 / 完成打点 if 块**并执行（exec），保证锁的是生产代码本身。

抓取范围纪律（10-07 教训）：exec 前必须注入该片段引用的**全部**前置定义，
否则 NameError 会被误读成「生产缺陷」。
"""

from __future__ import annotations

import ast
import datetime as _dt
import smtplib
import socket
import ssl
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SRC = REPO / "src" / "app" / "analyze_and_send.py"


# ─────────────────────────── 提取器 ───────────────────────────


def _load_source() -> tuple[str, ast.Module]:
    src = SRC.read_text(encoding="utf-8")
    return src, ast.parse(src)


def _dedent_from(seg: str, col_offset: int) -> str:
    """按节点自身缩进剥掉一层。

    `ast.get_source_segment` 返回的首行从节点起始列开始（无前导空白），
    而后续行仍保留源码缩进；`textwrap.dedent` 因此会把公共前缀算成 0 而失效
    （10-13 实测：dedent 后 `if not send_email` 顶格 → IndentationError）。
    统一按 `col_offset` 剥层才对。
    """
    pad = " " * col_offset
    lines = seg.splitlines()
    return "\n".join(
        [lines[0]] + [(ln[len(pad) :] if ln.startswith(pad) else ln) for ln in lines[1:]]
    )


def _extract_retry_block() -> str:
    """抽出 `for attempt in range(max_retries):` 整段（含 except 链）。"""
    src, tree = _load_source()
    for node in ast.walk(tree):
        if not isinstance(node, ast.For):
            continue
        if "max_retries" not in ast.unparse(node.iter):
            continue
        if not any(isinstance(n, ast.Try) for n in ast.walk(node)):
            continue
        if "email_attempted" not in ast.unparse(node):
            continue
        return _dedent_from(ast.get_source_segment(src, node), node.col_offset)
    raise AssertionError("未能在生产源码中定位邮件重试 for 循环（回归锁已腐烂）")


def _extract_completion_block() -> str:
    """抽出「发送名义时刻」完成打点整段：`current_time` 赋值 → deadline 解析 → if/else。

    抓取范围纪律：块内引用的**前置定义**必须一并纳入（现为 `_send_report_deadline_hm`，
    由 _extract_deadline_helper + _run_completion_block 注入），否则 exec 会因缺名字
    而 NameError（会被误读成生产缺陷）。
    """
    src, tree = _load_source()
    lines = src.splitlines()
    for fn in ast.walk(tree):
        if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        body = fn.body
        for i, st in enumerate(body):
            if not isinstance(st, ast.Assign):
                continue
            if not any(getattr(t, "id", "") == "current_time" for t in st.targets):
                continue
            for j in range(i + 1, len(body)):
                nxt = body[j]
                if isinstance(nxt, ast.If) and "tm_hour" in ast.unparse(nxt.test):
                    # 手切 slice 的首行**带**前导空白（与 get_source_segment 不同），
                    # 故按 col_offset 对所有行统一剥层。
                    seg = "\n".join(lines[st.lineno - 1 : nxt.end_lineno])
                    pad = " " * st.col_offset
                    return "\n".join(
                        ln[len(pad) :] if ln.startswith(pad) else ln for ln in seg.splitlines()
                    )
    raise AssertionError("未能在生产源码中定位完成打点块（回归锁已腐烂）")


def _extract_deadline_helper() -> str:
    """抽取生产函数 `_send_report_deadline_hm`（发送名义时刻真源），随完成打点一起 exec。

    纪律同 _extract_completion_block：不复制生产逻辑、直接跑生产源码。
    完成打点已改为依赖该函数（2026-10-14：硬编码 20:15 随 23:01 时间表平移为 21:16），
    缺它即视为回归锁腐烂。
    """
    src, tree = _load_source()
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name == "_send_report_deadline_hm":
            return _dedent_from(ast.get_source_segment(src, node), node.col_offset)
    raise AssertionError("未能在生产源码中定位 _send_report_deadline_hm（回归锁已腐烂）")


# ─────────────────────────── 桩件 ───────────────────────────


def _retry_tuple_text(block: str) -> str:
    """从生产源码里现取 `except (<元组>) as smtp_err:` 的元组文本。

    不硬编码字符串 —— 元组扩容（O-74-D 已扩到 5 类）时本锁自动跟随，
    避免「实现文本一变、锁就假失败」。
    """
    i = block.index("except (")
    j = block.index(") as smtp_err:", i)
    return block[i + len("except "): j + 1]


class _FakeTime:
    """替代 time：记录 sleep 次数（真实 sleep 会让测试慢 50s）。"""

    def __init__(self) -> None:
        self.slept: list[float] = []

    def sleep(self, sec: float) -> None:
        self.slept.append(sec)


class _FakeLogger:
    """日志记录桩：属性名必须与 logger 方法名错开，否则实例属性会遮蔽同名方法。"""

    def __init__(self) -> None:
        self.infos: list[str] = []
        self.warns: list[str] = []
        self.errors: list[str] = []

    def info(self, msg, *a, **k) -> None:
        self.infos.append(str(msg))

    def warning(self, msg, *a, **k) -> None:
        self.warns.append(str(msg))

    def error(self, msg, *a, **k) -> None:
        self.errors.append(str(msg))

    def exception(self, msg, *a, **k) -> None:
        self.errors.append(str(msg))


class _FakeSender:
    """每次 send_report 抛指定异常；`fail_times=None` 表示始终抛。"""

    def __init__(self, exc: BaseException | None):
        self._exc = exc
        self.calls = 0

    def __call__(self, sender_email, auth_code):  # 充当 EmailSender 类
        return self

    def send_report(self, **kwargs) -> bool:
        self.calls += 1
        if self._exc is not None:
            raise self._exc
        return True


def _run_retry_block(block: str, exc: BaseException | None, max_retries: int = 3):
    fake_time = _FakeTime()
    fake_logger = _FakeLogger()
    sender = _FakeSender(exc)
    ns = {
        "smtplib": smtplib,
        "ssl": ssl,
        "socket": socket,
        "time": fake_time,
        "logger": fake_logger,
        "EmailSender": sender,
        "now_utc8": lambda: _dt.datetime(2026, 10, 13, 5, 26, 0),
        "send_email": True,
        "_send_allowed": True,
        "recipient_email": "r@example.com",
        "sender_email": "s@example.com",
        "auth_code": "dummy",
        "html_report": "<html></html>",
        "text_report": "text",
        "period": 2026272,
        "max_retries": max_retries,
        "retry_delays": [0, 0, 0],
        "email_sent": False,
        "email_attempted": False,
    }
    exec(block, ns)  # 回归锁刻意执行生产源码片段
    return ns, sender, fake_logger, fake_time


# ─────────────────────────── 用例 ───────────────────────────


def test_ssl_error_is_not_smtp_exception():
    """类型学前提：ssl.SSLError 不是 SMTPException 子类（故旧链必然漏进通用分支）。"""
    assert issubclass(ssl.SSLError, OSError)
    assert not issubclass(ssl.SSLError, smtplib.SMTPException)
    # SMTPAuthenticationError 仍是 SMTPException 子类 ⇒ 认证失败分支不会被新分支抢走
    assert issubclass(smtplib.SMTPAuthenticationError, smtplib.SMTPException)


def test_ssl_error_now_retried():
    """修复性：SSL 瞬时错误由「break 不重试」改为走满 max_retries 次。"""
    block = _extract_retry_block()
    ns, sender, logger, _ = _run_retry_block(
        block, ssl.SSLError("[SSL: WRONG_VERSION_NUMBER] wrong version number (_ssl.c:1010)")
    )
    assert sender.calls == 3, f"SSL 错误应重试满 3 次，实际 {sender.calls}"
    assert ns["email_attempted"] is True
    assert ns["email_sent"] is False
    assert any("重试" in m for m in logger.warns)


def test_ssl_error_old_chain_did_not_retry():
    """A/B 等价性反证：把新分支退回旧的单一 SMTPException，SSL 错误立刻退回 1 次即 break。

    基线不落仓库外、不依赖 git，直接由生产源码派生（把 ssl.SSLError 从 except 元组移除）。
    """
    block = _extract_retry_block()
    assert "ssl.SSLError" in block and "smtplib.SMTPException" in block, (
        "生产 except 元组形态已变，请同步本锁"
    )
    old_block = block.replace(
        _retry_tuple_text(block),
        "smtplib.SMTPException",
    )
    assert old_block != block, "未能把生产元组退回旧的单元素形态（回归锁已腐烂）"
    _, sender, _, _ = _run_retry_block(
        old_block, ssl.SSLError("[SSL: WRONG_VERSION_NUMBER] wrong version number")
    )
    assert sender.calls == 1, f"旧链路下 SSL 错误应仅尝试 1 次即 break，实际 {sender.calls}"


def test_auth_error_still_no_retry():
    """回归：SMTP 认证失败仍是 1 次即 break（不得被 SSL 分支放宽）。"""
    block = _extract_retry_block()
    _, sender, logger, _ = _run_retry_block(
        block, smtplib.SMTPAuthenticationError(535, b"authentication failed")
    )
    assert sender.calls == 1
    assert any("认证失败" in m for m in logger.errors)


def test_plain_smtp_exception_still_retried():
    """回归：普通 SMTPException 仍走满 3 次重试（行为未回退）。"""
    block = _extract_retry_block()
    _, sender, _, _ = _run_retry_block(block, smtplib.SMTPException("451 timeout"))
    assert sender.calls == 3


def test_success_path_single_attempt():
    """等价性：成功路径仍只调用 1 次，email_sent=True。"""
    block = _extract_retry_block()
    ns, sender, logger, _ = _run_retry_block(block, None)
    assert sender.calls == 1
    assert ns["email_sent"] is True
    assert any("邮件发送成功" in m for m in logger.infos)


def test_unknown_exception_still_breaks():
    """回归：非 SMTP/SSL 的未知异常仍是 1 次即 break（不无限重试）。"""
    block = _extract_retry_block()
    _, sender, _, _ = _run_retry_block(block, ValueError("boom"))
    assert sender.calls == 1


# ─────────────── O-74-D（2026-10-14）：瞬时网络族补全 ───────────────


@pytest.mark.parametrize(
    "exc",
    [
        socket.gaierror(11001, "getaddrinfo failed"),
        TimeoutError("timed out"),
        ConnectionResetError(10054, "远程主机强迫关闭"),
        ConnectionRefusedError(10061, "由于目标计算机积极拒绝"),
    ],
    ids=["gaierror", "TimeoutError", "ConnectionReset", "ConnectionRefused"],
)
def test_transient_oserror_family_now_retried(exc):
    """修复性：OSError 族的瞬时网络故障由「1 次即 break」改为走满 max_retries 次。

    与 10-13 的 ssl.SSLError 同根因 —— 都不是 SMTPException 子类，旧链必然漏进
    通用 except 直接 break（同类丢信风险原样保留）。
    """
    block = _extract_retry_block()
    ns, sender, logger, _ = _run_retry_block(block, exc)
    assert sender.calls == 3, f"{type(exc).__name__} 应重试满 3 次，实际 {sender.calls}"
    assert ns["email_sent"] is False
    assert any("重试" in m for m in logger.warns)


def test_transient_family_old_chain_did_not_retry():
    """A/B 反证：退回 10-13 的 SSL-only 元组，gaierror 立刻退回 1 次即 break。"""
    block = _extract_retry_block()
    old_block = block.replace(
        _retry_tuple_text(block),
        "(smtplib.SMTPException, ssl.SSLError)",
    )
    _, sender, _, _ = _run_retry_block(old_block, socket.gaierror(11001, "failed"))
    assert sender.calls == 1, f"旧链路下 gaierror 应仅尝试 1 次即 break，实际 {sender.calls}"


def test_non_transient_oserror_still_breaks():
    """边界：非瞬时 OSError（FileNotFoundError）不重试 —— 重试配置/附件错误无收益。"""
    block = _extract_retry_block()
    _, sender, _, _ = _run_retry_block(block, FileNotFoundError("attachment missing"))
    assert sender.calls == 1, "FileNotFoundError 不应重试（非瞬时故障）"


# ─────────────────── 完成打点分档（静默成功） ───────────────────


class _FakeClock:
    """把 `time.localtime()/mktime()` 钉在指定时刻，验证跨零点判据。"""

    def __init__(self, when: _dt.datetime):
        self._when = when

    def localtime(self, *_a, **_k):
        return self._when.timetuple()

    def mktime(self, t):
        return _dt.datetime(*t[:6]).timestamp()

    def strftime(self, fmt, *_a):
        return self._when.strftime(fmt)

    def time(self):
        return self._when.timestamp()


def _run_completion_block(block: str, email_sent: bool, email_attempted: bool, when: _dt.datetime):
    logger = _FakeLogger()
    ns = {
        "logger": logger,
        "time": _FakeClock(when),
        "email_sent": email_sent,
        "email_attempted": email_attempted,
        "__file__": str(SRC),  # 名义时刻真源按 __file__ 定位 config，exec 时须补上
    }
    # 先注入生产源码里的「发送名义时刻」函数定义，再执行打点块
    exec(_extract_deadline_helper(), ns)
    exec(block, ns)
    return logger


def test_completion_banner_not_silent_on_email_failure():
    """修复性：邮件失败时不得再输出「✓ …在名义时刻前完成」。"""
    block = _extract_completion_block()
    logger = _run_completion_block(
        block, email_sent=False, email_attempted=True, when=_dt.datetime(2026, 10, 12, 19, 0)
    )
    assert not any("✓" in m for m in logger.infos), f"邮件失败仍打 ✓: {logger.infos}"
    assert any("邮件发送失败" in m for m in logger.warns), logger.warns


def test_completion_banner_success_unchanged():
    """等价性：当日名义时刻前成功，文案逐字不变（21:16 = config.send_report_time）。"""
    block = _extract_completion_block()
    logger = _run_completion_block(
        block, email_sent=True, email_attempted=True, when=_dt.datetime(2026, 10, 12, 19, 0)
    )
    assert "✓ 预测和邮件发送在21:16前完成" in logger.infos
    assert not logger.warns


def test_completion_banner_cross_midnight_stays_ok():
    """语义守卫：日循环 T 日 23:20 启动、T+1 日 05:26 收尾，产出供 **T+1 日 21:25** 开奖使用
    ⇒ deadline 指"完成时刻所在日"的发送名义时刻（21:16），凌晨 05:26 尚未到 ⇒ 判 ✓ 正确，
    不得"修"成 WARNING。

    （2026-10-13 曾误改为"与当日实际耗时比较"，实测会把每轮正常的 ✓ 全翻成告警，已撤回；
      2026-10-14 仅把硬编码 20:15 换成 config 真源 21:16，语义未变。）
    """
    block = _extract_completion_block()
    logger = _run_completion_block(
        block, email_sent=True, email_attempted=True, when=_dt.datetime(2026, 10, 13, 5, 26, 0)
    )
    assert "✓ 预测和邮件发送在21:16前完成" in logger.infos, logger.infos
    assert not logger.warns


def test_completion_deadline_follows_config_not_hardcoded():
    """真源锁：完成打点的 deadline 必须 == config.send_report_time，且不得退回旧硬编码 20:15。"""
    import json

    cfg = json.loads((REPO / "config" / "scheduler_config_v8.json").read_text(encoding="utf-8"))
    hh, mm = (int(x) for x in str(cfg["email_send_time"]).split(":"))
    ns: dict = {"__file__": str(SRC)}
    exec(_extract_deadline_helper(), ns)
    assert ns["_send_report_deadline_hm"]() == (hh, mm)
    assert (hh, mm) != (20, 15), "名义时刻疑似退回旧时间表硬编码（20:15）"


def test_completion_banner_not_requested():
    """等价性：未请求发送（熔断）时按 info 记录，不误报失败。"""
    block = _extract_completion_block()
    logger = _run_completion_block(
        block, email_sent=False, email_attempted=False, when=_dt.datetime(2026, 10, 12, 19, 0)
    )
    assert any("未请求发送邮件" in m for m in logger.infos), logger.infos
    assert not logger.warns


# ─────────── 防重锁 sending 占位回滚（O-74-C 丢信事故） ───────────

_LOCK_TMP: str = ""


def _mk_tmp() -> str:
    import tempfile

    return tempfile.mkdtemp(prefix="pl5_o74_")


def _now() -> float:
    import time as _t

    return _t.time()


def _extract_rollback_block() -> str:
    """抽出 `if not email_sent:` 内层 `if email_attempted:` 的 sending 回滚段。

    外层 `if not email_sent:` 也含 atomic_write_json/email_attempted（因其内嵌回滚段），
    故取**最短**候选 = 最内层；否则会把"备用方案落盘"一起卷进来。
    """
    src, tree = _load_source()
    cands = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.If):
            continue
        txt = ast.unparse(node)
        if "atomic_write_json" in txt and "email_attempted" in txt and "failed" in txt:
            cands.append(node)
    if not cands:
        raise AssertionError("未能在生产源码中定位 sending 回滚段（回归锁已腐烂）")
    node = min(cands, key=lambda n: len(ast.unparse(n)))
    return _dedent_from(ast.get_source_segment(src, node), node.col_offset)


def test_sending_placeholder_is_rolled_back_on_failure(tmp_path):
    """修复性：发送失败后 sending 占位必须回滚为 failed（否则重试被去重吞掉 ⇒ 丢信）。"""
    block = _extract_rollback_block()
    lock = tmp_path / "email_send_lock.json"
    writes: list[dict] = []
    logger = _FakeLogger()
    ns = {
        "atomic_write_json": lambda p, obj: writes.append(obj),
        "logger": logger,
        "period": 2026272,
        "email_sent": False,
        "email_attempted": True,
        "_email_lock_path": lock,
    }
    exec(block, ns)
    assert writes, "发送失败未回滚 sending 占位（会吞掉后续重试 ⇒ 邮件丢失）"
    assert writes[-1]["status"] == "failed", writes
    assert writes[-1]["period"] == 2026272
    assert float(writes[-1]["ts"]) == 0.0, "ts 必须归零，确保 _elapsed 取极大值放行重试"
    assert any("回滚" in m for m in logger.warns), logger.warns


def test_rollback_skipped_when_not_attempted(tmp_path):
    """等价性：未请求发送（熔断）时不动锁。"""
    block = _extract_rollback_block()
    writes: list[dict] = []
    ns = {
        "atomic_write_json": lambda p, obj: writes.append(obj),
        "logger": _FakeLogger(),
        "period": 2026272,
        "email_sent": False,
        "email_attempted": False,
        "_email_lock_path": tmp_path / "lock.json",
    }
    exec(block, ns)
    assert not writes


def _extract_dedup_block() -> str:
    """抽出同期限去重判定块（`if send_email and _email_lock_path.exists():` 整段）。

    必须取**最外层**候选：内部 `_same_period/_elapsed/_status` 的计算也在该块内，
    只取内层判定会因缺少前置定义而 NameError。
    """
    src, tree = _load_source()
    cands = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.If):
            continue
        txt = ast.unparse(node)
        if "_send_allowed = False" in txt and "_email_lock_path" in txt and "send_email" in txt:
            cands.append(node)
    if not cands:
        raise AssertionError("未能在生产源码中定位去重判定块（回归锁已腐烂）")
    node = max(cands, key=lambda n: len(ast.unparse(n)))
    return _dedent_from(ast.get_source_segment(src, node), node.col_offset)


def _run_dedup(block, lock_obj, period=2026272):
    import json as _json
    import time as _time
    from pathlib import Path as _Path

    logger = _FakeLogger()
    lock_path = _Path(_LOCK_TMP) / "email_send_lock.json"
    lock_path.write_text(_json.dumps(lock_obj, ensure_ascii=False), encoding="utf-8")
    ns = {
        "json": _json,
        "time": _time,
        "logger": logger,
        "send_email": True,
        "_send_allowed": True,
        "_email_lock_path": lock_path,
        "period": period,
    }
    exec(block, ns)
    return ns["_send_allowed"], logger


def test_dedup_window_swallowed_old_retry():
    """A/B 复现事故：锁停在 sending 且仅过 38s ⇒ 判定为重复发送而跳过（10-13 丢信直接原因）。"""
    global _LOCK_TMP
    block = _extract_dedup_block()
    _LOCK_TMP = _mk_tmp()
    allowed, _ = _run_dedup(block, {"period": 2026272, "ts": _now() - 38, "status": "sending"})
    assert allowed is False, "sending 窗口内本应拦截（这正是 10-13 丢信的直接原因）"


def test_dedup_allows_retry_after_rollback():
    """修复性：回滚后的 failed 状态放行重试；同时 sent 去重语义不得被削弱。"""
    global _LOCK_TMP
    block = _extract_dedup_block()
    _LOCK_TMP = _mk_tmp()
    allowed, _ = _run_dedup(block, {"period": 2026272, "ts": 0.0, "status": "failed"})
    assert allowed is True, "failed 状态必须放行重试"

    allowed2, _ = _run_dedup(block, {"period": 2026272, "ts": _now() - 60, "status": "sent"})
    assert allowed2 is False, "sent 6h 内必须仍拦截（防重发语义不得削弱）"


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-v"]))
