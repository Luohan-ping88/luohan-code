"""O-95 预排查审计加固回归测试（tests/unit/test_o95_pre_cycle_audit_hardening.py）。

覆盖 scripts/pre_cycle_deep_audit.py 四类加固：
  (a) E-1  run_script 阻塞门超时 → FAIL（fail-closed），非阻塞 → WARN
  (b) E-1  run_script 阻塞门执行异常 → FAIL，非阻塞 → WARN
  (c) C-3  phase_deep_code_audit 报告缺失 / 解析失败 → 登记可见 DEBT Issue
  (d) ⑨    _refresh_gate_lock_mtime 仅在持锁时刷新门锁 mtime
  (e) F-A  阻塞门 FAIL → _alert_blocking_fail 写入 G_ALERTS（进告警邮件）
  (f) F-B  run_rvr_loop 每轮刷新门锁 mtime（按实际执行轮数计数）

⛔ 全程不触碰真实 F:/PL5/logs/pre_cycle_audit.lock（一律用 tmp_path）。
运行: venv/Scripts/python.exe -m pytest tests/unit/test_o95_pre_cycle_audit_hardening.py -q
"""
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "monitor"))

import pl5_proc_utils  # noqa: E402, I001
import pre_cycle_deep_audit as audit  # noqa: E402


# ---------------------------------------------------------------------------
# (a)/(b) E-1：阻塞门超时 / 异常必须 fail-closed 按 FAIL
# ---------------------------------------------------------------------------

class TestRunScriptFailClosed:

    def test_blocking_timeout_is_fail(self, monkeypatch):
        def fake_run(*_a, **_k):
            raise audit.subprocess.TimeoutExpired(cmd="x", timeout=1)

        monkeypatch.setattr(audit.subprocess, "run", fake_run)
        ph = audit.run_script("t", "x.py", timeout=1, blocking=True)
        assert ph.status == "FAIL"
        assert ph.timed_out is True
        assert "FAIL" in ph.detail

    def test_nonblocking_timeout_is_warn(self, monkeypatch):
        def fake_run(*_a, **_k):
            raise audit.subprocess.TimeoutExpired(cmd="x", timeout=1)

        monkeypatch.setattr(audit.subprocess, "run", fake_run)
        ph = audit.run_script("t", "x.py", timeout=1, blocking=False)
        assert ph.status == "WARN"
        assert ph.timed_out is True

    def test_blocking_exception_is_fail(self, monkeypatch):
        def fake_run(*_a, **_k):
            raise RuntimeError("boom")

        monkeypatch.setattr(audit.subprocess, "run", fake_run)
        ph = audit.run_script("t", "x.py", timeout=1, blocking=True)
        assert ph.status == "FAIL"
        assert "FAIL" in ph.detail

    def test_nonblocking_exception_is_warn(self, monkeypatch):
        def fake_run(*_a, **_k):
            raise RuntimeError("boom")

        monkeypatch.setattr(audit.subprocess, "run", fake_run)
        ph = audit.run_script("t", "x.py", timeout=1, blocking=False)
        assert ph.status == "WARN"


# ---------------------------------------------------------------------------
# (c) C-3：daily_check 报告缺失 / 解析失败必须登记可见 DEBT Issue
# ---------------------------------------------------------------------------

class TestDeepCodeAuditReportVisibility:

    @staticmethod
    def _stub_run_script(*_a, **_k):
        # 返回非 FAIL 的阶段桩，跳过「降级 WARN」分支，直达报告处理尾部
        return audit.Phase("P3 深度代码体检(daily_check)", blocking=False)

    def test_report_parse_failed_registers_debt(self, monkeypatch):
        monkeypatch.setattr(audit, "run_script", self._stub_run_script)
        monkeypatch.setattr(audit, "_latest_daily_check_report",
                            lambda: Path("dummy_daily_check.md"))

        def boom(_md):
            raise ValueError("parse error")

        monkeypatch.setattr(audit, "_register_daily_check_issues", boom)
        monkeypatch.setattr(audit, "G_ISSUES", [])

        audit.phase_deep_code_audit()
        keys = [it.key for it in audit.G_ISSUES]
        assert "P3/report-parse-failed" in keys
        it = next(x for x in audit.G_ISSUES if x.key == "P3/report-parse-failed")
        assert it.category == "DEBT"

    def test_report_missing_registers_debt(self, monkeypatch):
        monkeypatch.setattr(audit, "run_script", self._stub_run_script)
        monkeypatch.setattr(audit, "_latest_daily_check_report", lambda: None)
        monkeypatch.setattr(audit, "G_ISSUES", [])

        audit.phase_deep_code_audit()
        keys = [it.key for it in audit.G_ISSUES]
        assert "P3/report-missing" in keys
        it = next(x for x in audit.G_ISSUES if x.key == "P3/report-missing")
        assert it.category == "DEBT"


# ---------------------------------------------------------------------------
# (d) ⑨：门锁 mtime 仅在持锁时刷新
# ---------------------------------------------------------------------------

class TestRefreshGateLockMtime:

    def test_refresh_when_owned(self, tmp_path, monkeypatch):
        lock = tmp_path / "fake_pre_cycle_audit.lock"
        lock.write_text("{}", encoding="utf-8")
        old = time.time() - 3600
        os.utime(str(lock), (old, old))

        monkeypatch.setattr(pl5_proc_utils, "PRE_AUDIT_LOCK_PATH", lock)
        monkeypatch.setattr(audit, "_GATE_LOCK_OWNED", True)

        audit._refresh_gate_lock_mtime()
        assert lock.stat().st_mtime > old + 60, "持锁时应刷新 mtime 为近期"

    def test_no_refresh_when_not_owned(self, tmp_path, monkeypatch):
        lock = tmp_path / "fake_pre_cycle_audit.lock"
        lock.write_text("{}", encoding="utf-8")
        old = time.time() - 3600
        os.utime(str(lock), (old, old))

        monkeypatch.setattr(pl5_proc_utils, "PRE_AUDIT_LOCK_PATH", lock)
        monkeypatch.setattr(audit, "_GATE_LOCK_OWNED", False)

        audit._refresh_gate_lock_mtime()
        assert abs(lock.stat().st_mtime - old) < 1.0, "未持锁时不得刷新 mtime"


# ---------------------------------------------------------------------------
# F-A：阻塞门 FAIL 必须进告警邮件
# ---------------------------------------------------------------------------

class TestAlertBlockingFail:

    def test_blocking_fail_added_to_alerts(self, monkeypatch):
        monkeypatch.setattr(audit, "G_ALERTS", [])
        p = audit.Phase("P1.1 编译检查", blocking=True)
        p.status = "FAIL"
        p.detail = "py_compile 失败"

        audit._alert_blocking_fail([p])
        assert len(audit.G_ALERTS) == 1
        assert "P1.1" in audit.G_ALERTS[0]
        assert "阻塞门未过" in audit.G_ALERTS[0]

    def test_no_blocking_fail_no_alert(self, monkeypatch):
        monkeypatch.setattr(audit, "G_ALERTS", [])
        audit._alert_blocking_fail([])
        assert audit.G_ALERTS == []


# ---------------------------------------------------------------------------
# F-B：RVR 循环内每轮刷新门锁 mtime（覆盖 2×1200s 复检）
# ---------------------------------------------------------------------------

class TestRvrLoopRefreshesGateLock:

    def test_refresh_called_each_round(self, monkeypatch):
        calls = []
        monkeypatch.setattr(audit, "_refresh_gate_lock_mtime",
                            lambda: calls.append(1))
        state = {"n": 0}

        def recheck():
            state["n"] += 1
            return (state["n"] >= 2), ("ok" if state["n"] >= 2 else "still bad")

        it = audit.Issue("k", "P-SL", "d", "PROBLEM",
                         repair=lambda: "try", recheck=recheck)
        audit.run_rvr_loop([it], max_rounds=2)
        assert len(calls) == 2, "两轮各刷新一次"
        assert it.status == "FIXED_VERIFIED"

    def test_early_break_counts_only_executed_rounds(self, monkeypatch):
        calls = []
        monkeypatch.setattr(audit, "_refresh_gate_lock_mtime",
                            lambda: calls.append(1))
        # 只有 DEBT（第 1 轮即无 OPEN PROBLEM）→ progressed=False → 提前 break
        it = audit.Issue("k2", "P-SL", "d", "DEBT")
        audit.run_rvr_loop([it], max_rounds=2)
        assert len(calls) == 1, "首轮即 break，只刷新一次"
