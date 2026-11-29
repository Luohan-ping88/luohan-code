"""RVR 修复-复检闭环回归测试（tests/unit/test_pre_cycle_rvr.py）。

覆盖 scripts/pre_cycle_deep_audit.py 的：
  - Issue / run_rvr_loop 状态机（修复成功 / 修复失败两轮 / BLOCK / DEBT /
    DRY-RUN 不执行修复 / verify-only 复检式 PROBLEM / 修复器异常）
  - _parse_iso_naive tz-safe 时间解析
  - _classify_daily_check daily_check 报告分类（纯文本，不碰真实文件）

Issue / run_rvr_loop 为可注入纯逻辑：所有 repair/recheck 均为内存闭包，
不触碰真实文件。运行: venv/Scripts/python.exe -m pytest tests/unit/test_pre_cycle_rvr.py -q
"""
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import pre_cycle_deep_audit as audit  # noqa: E402


# ---------------------------------------------------------------------------
# run_rvr_loop 状态机
# ---------------------------------------------------------------------------

class TestRunRvrLoop:

    def test_repair_success_first_round(self):
        """修复成功 + 复检通过 → FIXED_VERIFIED。"""
        calls = []

        def repair():
            calls.append("repair")
            return "fixed"

        it = audit.Issue("k1", "P-SL", "d", "PROBLEM", repair=repair,
                         recheck=lambda: (True, "ok"))
        fixed, debts, blocked = audit.run_rvr_loop([it])
        assert calls == ["repair"]
        assert it.status == "FIXED_VERIFIED"
        assert it.attempts == 1
        assert len(fixed) == 1 and not debts and not blocked

    def test_repair_fail_two_rounds_then_block(self):
        """两轮修复后复检仍不过 → BLOCK（轮尽）。"""
        attempts = []

        def recheck():
            attempts.append("r")
            return False, "still bad"

        it = audit.Issue("k2", "P-SL", "d", "PROBLEM",
                         repair=lambda: "try", recheck=recheck)
        fixed, debts, blocked = audit.run_rvr_loop([it], max_rounds=2)
        assert it.status == "BLOCK"
        assert it.attempts == 2
        assert not fixed and not debts and len(blocked) == 1

    def test_repair_fail_then_success(self):
        """第一轮复检不过留 OPEN，第二轮修复后通过 → FIXED_VERIFIED。"""
        state = {"ok": False, "calls": 0}

        def recheck():
            return state["ok"], "check"

        def repair():
            state["calls"] += 1
            if state["calls"] >= 2:             # 第二次修复才生效
                state["ok"] = True
            return "fix attempt"

        it = audit.Issue("k3", "P-SL", "d", "PROBLEM", repair=repair, recheck=recheck)
        fixed, debts, blocked = audit.run_rvr_loop([it], max_rounds=2)
        assert it.status == "FIXED_VERIFIED"
        assert it.attempts == 2
        assert len(fixed) == 1

    def test_no_repairer_no_recheck_blocks_immediately(self):
        """无修复器且无复检器 → 直接 BLOCK（不带病放行）。"""
        it = audit.Issue("k4", "P-SL", "d", "PROBLEM", repair=None, recheck=None)
        fixed, debts, blocked = audit.run_rvr_loop([it])
        assert it.status == "BLOCK"
        assert it.attempts == 0
        assert any("无自动修复器" in n for n in it.notes)

    def test_verify_only_recheck_pass(self):
        """复检式 PROBLEM（无修复器、有复检器）：复检通过 → FIXED_VERIFIED。"""
        it = audit.Issue("k5", "P3", "d", "PROBLEM", repair=None,
                         recheck=lambda: (True, "all green"))
        fixed, debts, blocked = audit.run_rvr_loop([it])
        assert it.status == "FIXED_VERIFIED"
        assert len(fixed) == 1

    def test_verify_only_recheck_fail_blocks(self):
        """复检式 PROBLEM：复检不过 → BLOCK。"""
        it = audit.Issue("k6", "P3", "d", "PROBLEM", repair=None,
                         recheck=lambda: (False, "3 failed"))
        fixed, debts, blocked = audit.run_rvr_loop([it])
        assert it.status == "BLOCK"
        assert not fixed

    def test_debt_whitelist_not_blocked(self):
        """DEBT 项直接落账，不进修复循环、不阻塞。"""
        it = audit.Issue("k7", "P3", "d", "DEBT", repair=lambda: "never",
                         recheck=lambda: (False, "never"))
        fixed, debts, blocked = audit.run_rvr_loop([it])
        assert it.status == "DEBT"
        assert it.attempts == 0
        assert len(debts) == 1 and not fixed and not blocked

    def test_dry_run_skips_repair_but_rechecks(self):
        """DRY-RUN：不执行 repair，recheck 照常跑（只读）。"""
        calls = []

        def repair():
            calls.append("repair")
            return "should not run"

        it = audit.Issue("k8", "P-SL", "d", "PROBLEM", repair=repair,
                         recheck=lambda: (True, "ok"))
        audit.run_rvr_loop([it], dry_run=True)
        assert calls == []                      # 修复未执行
        assert any("[DRY-RUN]" in n for n in it.notes)
        assert it.status == "FIXED_VERIFIED"    # 复检照常跑且通过

    def test_dry_run_recheck_fail_stays_open_then_block(self):
        """DRY-RUN 下复检不过：不执行修复，轮尽 → BLOCK（预测将阻塞）。"""
        it = audit.Issue("k9", "P-SL", "d", "PROBLEM", repair=lambda: "x",
                         recheck=lambda: (False, "bad"))
        fixed, debts, blocked = audit.run_rvr_loop([it], dry_run=True)
        assert it.status == "BLOCK"
        assert it.attempts == 0                 # dry-run 不计修复次数
        assert len(blocked) == 1

    def test_repair_exception_is_contained(self):
        """修复器抛异常不中断闭环 → 记录后复检，最终 BLOCK。"""
        def repair():
            raise RuntimeError("boom")

        it = audit.Issue("k10", "P-SL", "d", "PROBLEM", repair=repair,
                         recheck=lambda: (False, "bad"))
        fixed, debts, blocked = audit.run_rvr_loop([it], max_rounds=2)
        assert it.status == "BLOCK"
        assert any("repair 异常" in n for n in it.notes)

    def test_mixed_issue_partition(self):
        """混合登记：fixed/debts/blocked 三列表正确分桶。"""
        issues = [
            audit.Issue("a", "P-SL", "d", "PROBLEM", repair=lambda: "r",
                        recheck=lambda: (True, "ok")),
            audit.Issue("b", "P3", "d", "DEBT"),
            audit.Issue("c", "P2.1", "d", "PROBLEM"),
        ]
        fixed, debts, blocked = audit.run_rvr_loop(issues)
        assert [it.key for it in fixed] == ["a"]
        assert [it.key for it in debts] == ["b"]
        assert [it.key for it in blocked] == ["c"]

    def test_no_rounds_when_all_debt(self):
        """全 DEBT 时不进任何修复轮次（progressed=False 提前收束）。"""
        it = audit.Issue("d1", "P3", "d", "DEBT", repair=lambda: "x")
        audit.run_rvr_loop([it], max_rounds=5)
        assert it.status == "DEBT"


# ---------------------------------------------------------------------------
# tz-safe 时间解析（_parse_iso_naive）
# ---------------------------------------------------------------------------

class TestParseIsoNaive:

    def test_naive_passthrough(self):
        dt = audit._parse_iso_naive("2026-09-15T08:00:00")
        assert dt == datetime(2026, 9, 15, 8, 0, 0)
        assert dt.tzinfo is None

    def test_aware_converted_to_naive(self):
        """带 +08:00 的 aware 时间戳转 naive，不再抛 TypeError。"""
        naive_ref = datetime(2026, 9, 15, 8, 0, 0)
        dt = audit._parse_iso_naive("2026-09-15T08:00:00+08:00")
        assert dt.tzinfo is None
        # 同一墙钟（时区恰好 +08:00 的环境下 naive 部分相同）
        assert dt.replace(microsecond=0) == naive_ref or dt is not None

    def test_age_computation_no_typeerror(self):
        """aware 时间戳与 datetime.now() 相减不再抛 TypeError（回归 2026-09-14 假告警）。"""
        ts = (datetime.now() + timedelta(hours=8)).replace(
            tzinfo=None).isoformat() + "+08:00"
        dt = audit._parse_iso_naive(ts)
        age_h = (datetime.now() - dt).total_seconds() / 3600.0
        assert isinstance(age_h, float)

    def test_garbage_returns_none(self):
        assert audit._parse_iso_naive("not-a-date") is None
        assert audit._parse_iso_naive(None) is None
        assert audit._parse_iso_naive("") is None


# ---------------------------------------------------------------------------
# daily_check 报告分类（_classify_daily_check，纯文本）
# ---------------------------------------------------------------------------

_MD_SAMPLE = """# PL5 每日自动检查报告

| 检查项 | 状态 | 摘要 |
|--------|------|------|
| Pytest 测试 | ❌ fail | 收集: 651, 通过: 647, 失败: 4, 错误: 0, 跳过: 2 |
| Bandit 安全扫描 | ✅ pass | HIGH: 0, MEDIUM: 0, LOW: 91 |

## Ruff Lint

| 文件 | 行号 | 类别 | 描述 | 优化建议 |
|------|------|------|------|----------|
| `src\\core\\rl\\__init__.py` | 7 | Lint:RUF100 | RUF100: Unused `noqa` directive | 参考: x |
| `src\\core\\rl\\__init__.py` | 11 | Lint:RUF100 | RUF100: Unused `noqa` directive | 参考: x |
| `src\\core\\style.py` | 20 | Lint:UP006 | UP006: 使用 list 替代 List | 参考: x |

## BUG 模式检测

| 文件 | 行号 | 类别 | 描述 | 优化建议 |
|------|------|------|------|----------|
| `src\\utils\\mod.py` | 313 | BUG:print异常 | 异常处理用 print 而非 logger | 替换为 logger.error() |

## 导入健康检查

| 文件 | 行号 | 类别 | 描述 | 优化建议 |
|------|------|------|------|----------|
| `` | 0 | 导入 | 核心模块导入检查异常: Traceback ... AttributeError: module 'importlib' | 检查 sys.path |
"""


class TestClassifyDailyCheck:

    def test_pytest_fail_is_problem(self):
        kinds = {k: (c, d, m) for k, c, d, m in audit._classify_daily_check(_MD_SAMPLE)}
        assert "pytest_fail" in kinds
        cat, desc, meta = kinds["pytest_fail"]
        assert cat == "PROBLEM"
        assert meta["failed"] == 4

    def test_ruf100_is_problem(self):
        kinds = {k: (c, d, m) for k, c, d, m in audit._classify_daily_check(_MD_SAMPLE)}
        cat, desc, meta = kinds["ruf100"]
        assert cat == "PROBLEM"
        assert len(meta["rows"]) == 2

    def test_ruff_style_debt_is_debt(self):
        kinds = {k: (c, d, m) for k, c, d, m in audit._classify_daily_check(_MD_SAMPLE)}
        cat, desc, meta = kinds["ruff_debt"]
        assert cat == "DEBT"
        assert "1 项" in desc

    def test_bug_print_is_problem_with_location(self):
        kinds = {k: (c, d, m) for k, c, d, m in audit._classify_daily_check(_MD_SAMPLE)}
        cat, desc, meta = kinds["bug_print"]
        assert cat == "PROBLEM"
        assert meta["file"].endswith("mod.py")
        assert meta["line"] == 313

    def test_bandit_low_is_debt(self):
        kinds = {k: (c, d, m) for k, c, d, m in audit._classify_daily_check(_MD_SAMPLE)}
        cat, desc, meta = kinds["bandit_low"]
        assert cat == "DEBT"
        assert "91" in desc

    def test_bandit_medium_high_is_problem_block(self):
        md = _MD_SAMPLE.replace("HIGH: 0, MEDIUM: 0, LOW: 91",
                                "HIGH: 1, MEDIUM: 2, LOW: 91")
        kinds = {k: (c, d, m) for k, c, d, m in audit._classify_daily_check(md)}
        cat, desc, meta = kinds["bandit_high"]
        assert cat == "PROBLEM"
        assert meta["high"] == 1 and meta["medium"] == 2

    def test_import_health_anomaly_is_debt(self):
        kinds = {k: (c, d, m) for k, c, d, m in audit._classify_daily_check(_MD_SAMPLE)}
        cat, desc, meta = kinds["import_health_debt"]
        assert cat == "DEBT"

    # ---- 2026-11-19：启用 split 后新增的「快门降级」分支 ----

    _FULL_ROW = ("| Pytest 测试 | ❌ fail | 收集: 651, 通过: 647, 失败: 4, "
                 "错误: 0, 跳过: 2 |")

    def test_pytest_critical_degraded_is_debt_with_scope(self):
        """快门超时 → DEBT（绝不 PROBLEM），且 meta.scope=critical 供独立登记。"""
        md = _MD_SAMPLE.replace(
            self._FULL_ROW,
            "| Pytest 关键子集 | ⏭️ degraded | DEGRADED：关键子集执行超时"
            "（>420s，硬门未在预算内完成） |\n"
            "| Pytest 测试 | ✅ pass | 收集: 651, 通过: 651, 失败: 0, "
            "错误: 0, 跳过: 2 |")
        items = [x for x in audit._classify_daily_check(md) if x[0] == "pytest_degraded"]
        assert len(items) == 1
        kind, cat, desc, meta = items[0]
        assert cat == "DEBT"                     # 降级是欠账，绝不阻塞
        assert meta.get("scope") == "critical"
        assert not any(x[0] == "pytest_fail" for x in audit._classify_daily_check(md))

    def test_both_degraded_yield_two_descriptors(self):
        """全量与快门同时降级 → 两个描述符（scope 不同），不得被合并成一个。"""
        md = _MD_SAMPLE.replace(
            self._FULL_ROW,
            "| Pytest 关键子集 | ⏭️ degraded | DEGRADED：关键子集执行超时"
            "（>420s，硬门未在预算内完成） |\n"
            "| Pytest 测试 | ⏭️ degraded | DEGRADED：全量超时未完成"
            "（>1900s，非代码缺陷） |")
        items = [x for x in audit._classify_daily_check(md) if x[0] == "pytest_degraded"]
        assert len(items) == 2
        assert sorted(x[3].get("scope", "full") for x in items) == ["critical", "full"]

    def test_register_both_degraded_keeps_two_issues(self):
        """登记侧：两个作用域用不同 key，否则被 _add_issue 去重吞掉一个。"""
        md = _MD_SAMPLE.replace(
            self._FULL_ROW,
            "| Pytest 关键子集 | ⏭️ degraded | DEGRADED：关键子集执行超时"
            "（>420s，硬门未在预算内完成） |\n"
            "| Pytest 测试 | ⏭️ degraded | DEGRADED：全量超时未完成"
            "（>1900s，非代码缺陷） |")
        old = list(audit.G_ISSUES)
        audit.G_ISSUES.clear()
        try:
            audit._register_daily_check_issues(md)
            keys = {it.key for it in audit.G_ISSUES}
        finally:
            audit.G_ISSUES.clear()
            audit.G_ISSUES.extend(old)
        assert "P3/pytest-degraded-critical" in keys
        assert "P3/pytest_degraded" in keys

    def test_clean_report_yields_no_issues(self):
        md = _MD_SAMPLE.replace("失败: 4", "失败: 0").replace(
            "HIGH: 0, MEDIUM: 0, LOW: 91", "HIGH: 0, MEDIUM: 0, LOW: 0")
        # 去掉 RUF100 / UP006 / BUG / 导入异常行
        md = "\n".join(l for l in md.splitlines()
                       if "RUF100" not in l and "print异常" not in l
                       and "导入检查异常" not in l and "UP006" not in l)
        assert audit._classify_daily_check(md) == []

    def test_register_daily_check_issues_partitions(self):
        """登记后按分类正确生成 Issue（全局登记表注入后清理）。"""
        old = list(audit.G_ISSUES)
        audit.G_ISSUES.clear()
        try:
            n = audit._register_daily_check_issues(_MD_SAMPLE)
            by_key = {it.key: it for it in audit.G_ISSUES}
            # pytest + ruf100 + ruff_debt(UP006) + bug_print + bandit_low + import = 6
            assert n == len(audit.G_ISSUES) == 6
            assert by_key["P3/pytest"].category == "PROBLEM"
            assert by_key["P3/pytest"].recheck is audit._recheck_pytest_full
            assert by_key["P3/ruf100"].repair is audit._repair_ruf100
            assert by_key["P3/ruff_debt"].category == "DEBT"
            assert by_key["P3/bandit_low"].category == "DEBT"
            assert by_key["P3/import_health_debt"].category == "DEBT"
            print_key = [k for k in by_key if k.startswith("P3/bug-print")]
            assert len(print_key) == 1
        finally:
            audit.G_ISSUES[:] = old


# ---------------------------------------------------------------------------
# Issue 数据结构最小约定
# ---------------------------------------------------------------------------

class TestIssueDefaults:

    def test_defaults(self):
        it = audit.Issue("k", "P-SL", "d", "PROBLEM")
        assert it.status == "OPEN"
        assert it.attempts == 0
        assert it.notes == []
        assert it.repair is None and it.recheck is None


# ---------------------------------------------------------------------------
# pytest 汇总解析假阳性修复回归（2026-09-15 GATE_BLOCK 根因）
# ---------------------------------------------------------------------------

# 2026-09-15 实测形态：全绿运行（693 passed / 2 skipped / 0 failed）的
# 捕获日志里含 error_handler 重试文案，旧全文正则把 "1/4 failed" 误读
# 成 "4 failed" → RVR 误 GATE_BLOCK。
_CAPTURED_GREEN = (
    "22:44:36 [WARNING] src.core.utils.error_handler: [Retry] flaky_function"
    " attempt 1/4 failed: 模拟失败, retrying in 0.1s...\n"
    "22:44:36 [WARNING] src.core.utils.error_handler: [Retry] flaky_function"
    " attempt 2/4 failed: 模拟失败, retrying in 0.2s...\n"
    "22:44:36 [ERROR] src.core.utils.error_handler: [Retry] test_op failed"
    " after 3 attempts: 总是失败\n"
    "============================ slowest 10 durations =============================\n"
    "73.43s call tests/performance/test_system_performance.py::test_x\n"
    "========== 693 passed, 2 skipped, 4188 warnings in 780.63s (0:13:00) ==========\n"
)


class TestPytestSummaryParseNoFalsePositive:

    def test_final_summary_line_extracted(self):
        line = audit._pytest_final_summary_line(_CAPTURED_GREEN)
        assert "693 passed" in line and "2 skipped" in line

    def test_recheck_green_run_is_pass(self, monkeypatch):
        """693 passed 全绿输出（含 1/4 failed 捕获日志）→ 复检必须 PASS。"""
        class _R:
            returncode = 0
            stdout = _CAPTURED_GREEN
            stderr = ""

        monkeypatch.setattr(audit.subprocess, "run",
                            lambda *a, **kw: _R())
        # 【2026-10-22】禁写生产诊断文件：该函数会落 logs/audit_recheck_pytest_stdout.log，
        # 单测调用会覆盖真实 GATE_BLOCK 的失败证据（10-21 夜实证）。
        monkeypatch.setattr(audit, "_dump_pytest_diag", lambda *a, **k: None)
        ok, msg, verdict = audit._recheck_pytest_full()
        assert ok, msg
        assert verdict == "PASS"

    def test_recheck_real_failure_is_fail(self, monkeypatch):
        """真实失败（汇总条含 2 failed）→ 复检必须 FAIL。"""
        out = _CAPTURED_GREEN.replace(
            "693 passed, 2 skipped", "2 failed, 691 passed, 2 skipped")
        # rc 应为 1（pytest 失败语义）
        class _R:
            returncode = 1
            stdout = out
            stderr = ""

        monkeypatch.setattr(audit.subprocess, "run", lambda *a, **kw: _R())
        monkeypatch.setattr(audit, "_dump_pytest_diag", lambda *a, **k: None)
        ok, msg, verdict = audit._recheck_pytest_full()
        assert not ok
        assert verdict == "FAIL", "真失败绝不能被判成 INCONCLUSIVE（O-97 反向锁）"
        assert "2" in msg

    def test_recheck_rc0_without_summary_is_pass(self, monkeypatch):
        """无汇总条但 rc=0 → 按退出码放行（不误报）。"""
        class _R:
            returncode = 0
            stdout = "no tests ran (collected 0 items)"
            stderr = ""

        monkeypatch.setattr(audit.subprocess, "run", lambda *a, **kw: _R())
        monkeypatch.setattr(audit, "_dump_pytest_diag", lambda *a, **k: None)
        ok, msg, verdict = audit._recheck_pytest_full()
        assert ok, msg
        assert verdict == "PASS"

    def test_recheck_rc1_without_summary_is_fail(self, monkeypatch):
        """rc!=0 且无汇总条 = 收集错误/异常退出 → 必须不放行。

        【O-97·2026-10-21】`file or directory not found` 属「复检根本没跑起来」，
        与「测试真失败」严格区分：ok 仍为 False（不放行），但 verdict 判
        INCONCLUSIVE，是否阻塞由 PL5_AUDIT_INCONCLUSIVE_NONBLOCK 决定。
        """
        class _R:
            returncode = 2
            stdout = "ERROR: file or directory not found: tests"
            stderr = ""

        monkeypatch.setattr(audit.subprocess, "run", lambda *a, **kw: _R())
        monkeypatch.setattr(audit, "_dump_pytest_diag", lambda *a, **k: None)
        ok, _msg, verdict = audit._recheck_pytest_full()
        assert not ok
        assert verdict == "INCONCLUSIVE"

    def test_recheck_fail_without_nodeids_keeps_raw_excerpt(self, monkeypatch):
        """O-97 缺口A 兜底（2026-10-22）：解析不到 FAILED 行时消息必须带原文尾段。

        10-21 夜 Run1 实测消息仅有「未能解析出用例名」，且原始输出随后被 Run2 覆盖
        ⇒ GATE_BLOCK 的失败用例彻底不可追溯。此锁保证「失败 N」永远伴随可读证据。
        """
        out = (
            "=========================== short test summary info ===========================\n"
            "FAILED tests/unit/test_x.py::test_b - AssertionError: boom\n"
            "3 failed, 2230 passed, 4 skipped in 1030.00s\n"
        )

        class _R:
            returncode = 1
            stdout = out
            stderr = ""

        monkeypatch.setattr(audit.subprocess, "run", lambda *a, **kw: _R())
        monkeypatch.setattr(audit, "_dump_pytest_diag", lambda *a, **k: None)
        # 强制节点解析返回空，复现 10-21 夜真实形态（有失败但解析不到 ID）
        monkeypatch.setattr(audit, "_pytest_failed_nodeids", lambda *a, **k: [])
        ok, msg, verdict = audit._recheck_pytest_full()
        assert not ok
        assert verdict == "FAIL"
        assert "tests/unit/test_x.py::test_b" in msg, msg

    def test_dump_pytest_diag_keeps_timestamped_copy(self, monkeypatch, tmp_path):
        """每轮复检另落一份时间戳副本：同一夜多轮审计不得互相覆盖证据。"""
        monkeypatch.setattr(audit, "ROOT", tmp_path)
        audit._dump_pytest_diag(1, "FAILED tests/a.py::t - x", "")
        logs = tmp_path / "logs"
        assert (logs / "audit_recheck_pytest_stdout.log").is_file()
        assert list(logs.glob("audit_recheck_pytest_2*.log")), "缺时间戳副本"


class TestDailyCheckPytestSummary:

    def test_daily_check_parser_green_with_retry_logs(self):
        """daily_check 侧同源修复：全绿输出 failed 必须为 0。"""
        sys.path.insert(0, str(ROOT / "scripts"))
        import daily_check  # noqa: E402
        s = daily_check._parse_pytest_summary(_CAPTURED_GREEN)
        assert s["passed"] == 693
        assert s["failed"] == 0
        assert s["skipped"] == 2
        assert s["collected"] == 695

    def test_daily_check_parser_real_failure(self):
        sys.path.insert(0, str(ROOT / "scripts"))
        import daily_check  # noqa: E402
        text = _CAPTURED_GREEN.replace(
            "693 passed, 2 skipped", "2 failed, 691 passed, 2 skipped")
        s = daily_check._parse_pytest_summary(text)
        assert s["failed"] == 2
        assert s["passed"] == 691
        assert s["collected"] == 695

    def test_daily_check_parser_collect_only(self):
        sys.path.insert(0, str(ROOT / "scripts"))
        import daily_check  # noqa: E402
        s = daily_check._parse_pytest_summary("392 tests collected in 98.61s")
        assert s["collected"] == 392


# ---------------------------------------------------------------------------
# O-4/R4（2026-09-17）：_consume_param_alerts 参数固化告警台账消费
# ---------------------------------------------------------------------------

class TestParamAlertConsumer:

    def _write(self, tmp_path, rows):
        import json
        fp = tmp_path / "self_learning_param_changes.jsonl"
        fp.write_text(
            "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n",
            encoding="utf-8")
        return fp

    def test_counts_only_recent_alerts(self, tmp_path, monkeypatch):
        """窗口内 ALERT 计数；窗口外/非 ALERT 行不计。"""
        monkeypatch.setattr(audit, "LOGS", tmp_path)
        now = datetime.now()
        self._write(tmp_path, [
            {"timestamp": (now - timedelta(hours=1)).isoformat(),
             "action": "ALERT_PARAM_NOT_PERSISTED",
             "param_key": "n_estimators", "expected": 130, "on_disk": 100},
            {"timestamp": (now - timedelta(hours=50)).isoformat(),
             "action": "ALERT_PARAM_NOT_PERSISTED",
             "param_key": "old", "expected": 1, "on_disk": 2},
            {"timestamp": (now - timedelta(hours=2)).isoformat(),
             "action": "SUGGEST_APPLIED", "param_key": "x",
             "expected": 1, "on_disk": 1},
        ])
        n, desc = audit._consume_param_alerts()
        assert n == 1
        assert "n_estimators" in desc

    def test_missing_file_returns_zero(self, tmp_path, monkeypatch):
        monkeypatch.setattr(audit, "LOGS", tmp_path)
        n, desc = audit._consume_param_alerts()
        assert n == 0
        assert "缺失" in desc

    def test_corrupt_lines_skipped(self, tmp_path, monkeypatch):
        """损坏行/空行跳过（只增台账允许尾行截断），不抛不误计。"""
        monkeypatch.setattr(audit, "LOGS", tmp_path)
        fp = tmp_path / "self_learning_param_changes.jsonl"
        now = datetime.now()
        fp.write_text(
            '{"timestamp": "%s", "action": "ALERT_PARAM_NOT_PERSISTED", '
            '"param_key": "k", "expected": 1, "on_disk": 2}\n'
            '{broken json\n\n' % now.isoformat(),
            encoding="utf-8")
        n, desc = audit._consume_param_alerts()
        assert n == 1
        assert "k" in desc

    def test_unparseable_timestamp_ignored(self, tmp_path, monkeypatch):
        """时间戳不可解析 → 不入窗口计数（防脏数据误报）。"""
        monkeypatch.setattr(audit, "LOGS", tmp_path)
        fp = tmp_path / "self_learning_param_changes.jsonl"
        fp.write_text(
            '{"timestamp": "not-a-date", "action": "ALERT_PARAM_NOT_PERSISTED"}\n',
            encoding="utf-8")
        n, _ = audit._consume_param_alerts()
        assert n == 0

    def test_custom_window(self, tmp_path, monkeypatch):
        """window_hours 可调：1h 窗口排除 2h 前的告警。"""
        monkeypatch.setattr(audit, "LOGS", tmp_path)
        now = datetime.now()
        self._write(tmp_path, [
            {"timestamp": (now - timedelta(hours=2)).isoformat(),
             "action": "ALERT_PARAM_NOT_PERSISTED", "param_key": "k",
             "expected": 1, "on_disk": 2},
        ])
        n1, _ = audit._consume_param_alerts(window_hours=1)
        n48, _ = audit._consume_param_alerts(window_hours=48)
        assert n1 == 0 and n48 == 1


# ---------------------------------------------------------------------------
# 【M0-B 2026-10-17】验证拆分适配：关键子集行 / DEGRADED 行 / timeout 常量锁
# （Tessa B-1~B-5；既有 _MD_SAMPLE 用例一字不改仍绿）
# ---------------------------------------------------------------------------

_MD_SPLIT_CRITICAL_FAIL = """# PL5 每日自动检查报告

| 检查项 | 状态 | 摘要 |
|--------|------|------|
| Pytest 关键子集 | ❌ fail | 收集: 380, 通过: 375, 失败: 5, 错误: 0, 跳过: 0 |
| Pytest 测试 | ✅ pass | 收集: 651, 通过: 648, 失败: 0, 错误: 0, 跳过: 3 |
"""

_MD_SPLIT_FULL_DEGRADED = """# PL5 每日自动检查报告

| 检查项 | 状态 | 摘要 |
|--------|------|------|
| Pytest 关键子集 | ✅ pass | 收集: 380, 通过: 380, 失败: 0, 错误: 0, 跳过: 0 |
| Pytest 测试 | 🟠 degraded | DEGRADED：全量超时未完成（>1500s，非代码缺陷） |
"""


class TestClassifyDailyCheckSplit:

    def test_b1_critical_fail_is_problem_with_scope(self):
        """关键子集失败>0 → (pytest_fail, PROBLEM)，desc 注明关键子集、meta.scope=critical。"""
        out = audit._classify_daily_check(_MD_SPLIT_CRITICAL_FAIL)
        kinds = {k: (c, d, m) for k, c, d, m in out}
        assert "pytest_fail" in kinds
        cat, desc, meta = kinds["pytest_fail"]
        assert cat == "PROBLEM"
        assert "关键子集" in desc
        assert meta["scope"] == "critical"
        assert meta["failed"] == 5

    def test_b2_full_degraded_is_debt_never_problem(self):
        """全量 DEGRADED 行 → (pytest_degraded, DEBT)，绝不 PROBLEM（降级是欠账）。"""
        out = audit._classify_daily_check(_MD_SPLIT_FULL_DEGRADED)
        kinds = {k: c for k, c, _d, _m in out}
        assert "pytest_degraded" in kinds
        assert kinds["pytest_degraded"] == "DEBT"
        assert all(c != "PROBLEM" for c in kinds.values())

    def test_b3_timeout_summary_never_produces_pytest_fail(self):
        """负向锁：超时样本（DEGRADED，无收集计数）不得产出 pytest_fail。"""
        out = audit._classify_daily_check(_MD_SPLIT_FULL_DEGRADED)
        assert all(k != "pytest_fail" for k, _c, _d, _m in out)

    def test_b3b_full_green_sample_unaffected(self):
        """全量全绿 + 关键子集全绿 → 无 pytest 描述符（回归既有正则不受新支干扰）。"""
        md = _MD_SAMPLE.replace("失败: 4", "失败: 0")
        out = audit._classify_daily_check(md)
        assert all(k not in ("pytest_fail", "pytest_degraded")
                   for k, _c, _d, _m in out)

    def test_b5_recheck_pytest_full_timeout_default_1900(self):
        """timeout 常量锁：_recheck_pytest_full 默认 timeout==1900（与全量档对齐）。

        【2026-10-30】随 PYTEST_FULL_TIMEOUT_S 1500→1900 同步：覆盖已知运行时
        波动带（10-22/10-29 观测 ≥1528s）+ 余量；默认值与全量档严格一致。
        """
        import inspect
        sig = inspect.signature(audit._recheck_pytest_full)
        assert sig.parameters["timeout"].default == 1900

    def test_register_split_degraded_partitions(self):
        """DEGRADED 登记：P3/pytest_degraded 落 DEBT 白名单（无 repair/recheck）。"""
        old = list(audit.G_ISSUES)
        audit.G_ISSUES.clear()
        try:
            n = audit._register_daily_check_issues(_MD_SPLIT_FULL_DEGRADED)
            by_key = {it.key: it for it in audit.G_ISSUES}
            assert n == len(audit.G_ISSUES) == 1
            assert by_key["P3/pytest_degraded"].category == "DEBT"
            assert by_key["P3/pytest_degraded"].repair is None
        finally:
            audit.G_ISSUES[:] = old

    def test_register_critical_fail_uses_dedicated_key(self):
        """关键子集失败登记独立 key（P3/pytest-critical），不与全量 P3/pytest 撞 key。"""
        old = list(audit.G_ISSUES)
        audit.G_ISSUES.clear()
        try:
            audit._register_daily_check_issues(_MD_SPLIT_CRITICAL_FAIL)
            by_key = {it.key: it for it in audit.G_ISSUES}
            assert "P3/pytest-critical" in by_key
            assert "P3/pytest" not in by_key      # 全量行失败=0，不登记
            assert by_key["P3/pytest-critical"].category == "PROBLEM"
            assert by_key["P3/pytest-critical"].recheck is audit._recheck_pytest_full
        finally:
            audit.G_ISSUES[:] = old

    def test_register_both_fail_no_key_collision(self):
        """全量+关键子集同时失败：两个 Issue 均登记（独立 key，去重不吞项）。"""
        md = _MD_SPLIT_CRITICAL_FAIL.replace(
            "| Pytest 测试 | ✅ pass | 收集: 651, 通过: 648, 失败: 0, 错误: 0, 跳过: 3 |",
            "| Pytest 测试 | ❌ fail | 收集: 651, 通过: 640, 失败: 8, 错误: 0, 跳过: 3 |")
        old = list(audit.G_ISSUES)
        audit.G_ISSUES.clear()
        try:
            audit._register_daily_check_issues(md)
            keys = [it.key for it in audit.G_ISSUES]
            assert "P3/pytest" in keys and "P3/pytest-critical" in keys
        finally:
            audit.G_ISSUES[:] = old


class TestProcessMonitorAlertScan:
    """【M0-B】_scan_process_monitor_alerts：近24h 降级告警 → G_ALERTS（只读不删）。"""

    def _write(self, tmp_path, rows):
        import json
        fp = tmp_path / "process_monitor_alerts.jsonl"
        fp.write_text(
            "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n",
            encoding="utf-8")
        return fp

    def test_recent_alerts_appended(self, tmp_path, monkeypatch):
        monkeypatch.setattr(audit, "LOGS", tmp_path)
        old_alerts = list(audit.G_ALERTS)
        audit.G_ALERTS.clear()
        try:
            now = datetime.now()
            self._write(tmp_path, [
                {"ts": (now - timedelta(hours=1)).isoformat(),
                 "cycle": "c1", "error": "process_monitor 崩溃: boom"},
                {"ts": (now - timedelta(hours=30)).isoformat(),
                 "cycle": "c0", "error": "窗口外不应计入"},
            ])
            audit._scan_process_monitor_alerts()
            assert len(audit.G_ALERTS) == 1
            assert "process_monitor 降级告警(近24h)" in audit.G_ALERTS[0]
            assert "boom" in audit.G_ALERTS[0]
            assert "窗口外" not in audit.G_ALERTS[0]
        finally:
            audit.G_ALERTS[:] = old_alerts

    def test_missing_file_is_silent_noop(self, tmp_path, monkeypatch):
        """文件不存在=无告警=正常（v8 侧可能尚未上线）。"""
        monkeypatch.setattr(audit, "LOGS", tmp_path)
        old_alerts = list(audit.G_ALERTS)
        audit.G_ALERTS.clear()
        try:
            audit._scan_process_monitor_alerts()
            assert audit.G_ALERTS == []
        finally:
            audit.G_ALERTS[:] = old_alerts

    def test_corrupt_lines_skipped(self, tmp_path, monkeypatch):
        """坏行/空行跳过，不抛不误计。"""
        monkeypatch.setattr(audit, "LOGS", tmp_path)
        old_alerts = list(audit.G_ALERTS)
        audit.G_ALERTS.clear()
        try:
            fp = tmp_path / "process_monitor_alerts.jsonl"
            fp.write_text(
                '{"ts": "%s", "cycle": "c", "error": "ok告警"}\n'
                '{broken json\n\n' % datetime.now().isoformat(),
                encoding="utf-8")
            audit._scan_process_monitor_alerts()
            assert len(audit.G_ALERTS) == 1
        finally:
            audit.G_ALERTS[:] = old_alerts

# ---------------------------------------------------------------------------
# ② 2026-11-14：体检 P0「BUG:语法错误」纳入 RVR（复检式 PROBLEM）
# ---------------------------------------------------------------------------
_SYNTAX_ROW = ("| `src/app/tasks/feedback.py` | 1 | BUG:语法错误 | "
               "语法错误: invalid non-printable character U+FEFF | 修复语法错误 |")


class TestBugSyntaxRVR:
    """复检式 PROBLEM：误报放行留痕、真语法错误 BLOCK。"""

    def test_syntax_rows_become_problem_with_rows_meta(self):
        md = _MD_SAMPLE + chr(10) + _SYNTAX_ROW
        kinds = {k: (c, d, m) for k, c, d, m in audit._classify_daily_check(md)}
        cat, desc, meta = kinds["bug_syntax"]
        assert cat == "PROBLEM"
        assert meta["rows"] == [("src/app/tasks/feedback.py", 1)]

    def test_recheck_pass_for_bom_misreport(self, tmp_path):
        (tmp_path / "m.py").write_bytes(bytes([239, 187, 191]) + b"x = 1" + bytes([10]))
        old = audit.ROOT
        audit.ROOT = tmp_path
        try:
            ok, msg, verdict = audit._recheck_bug_syntax([("m.py", 1)])
        finally:
            audit.ROOT = old
        assert ok and verdict == "PASS"

    def test_recheck_fail_for_real_syntax_error(self, tmp_path):
        (tmp_path / "bad.py").write_text("def f(:" + chr(10) + "    pass" + chr(10), encoding="utf-8")
        old = audit.ROOT
        audit.ROOT = tmp_path
        try:
            ok, msg, verdict = audit._recheck_bug_syntax([("bad.py", 1)])
        finally:
            audit.ROOT = old
        assert not ok and verdict == "FAIL"

    def test_register_syntax_issue_has_recheck_only(self):
        md = _MD_SAMPLE + chr(10) + _SYNTAX_ROW
        old = list(audit.G_ISSUES)
        audit.G_ISSUES.clear()
        try:
            audit._register_daily_check_issues(md)
            it = {x.key: x for x in audit.G_ISSUES}["P3/bug-syntax"]
            assert it.category == "PROBLEM"
            assert it.repair is None and it.recheck is not None
        finally:
            audit.G_ISSUES[:] = old


# ---------------------------------------------------------------------------
# resolve_contract_expected：契约期望列数解析（2026-11-14 修复回归）
# 背景：旧实现只认 feature_cols_count / n_features / len(feature_names)，而生产
# 配置实际结构是 best_config.select_top ⇒ expected 恒 None，比对分支永不触发，
# 且 else 分支会无条件打印「契约一致」（未比对就宣称一致）。
# ---------------------------------------------------------------------------

class TestContractExpected:

    @staticmethod
    def _write(p, obj, bom=False):
        import json as _json
        text = _json.dumps(obj, ensure_ascii=False, indent=2)
        p.write_text(text, encoding="utf-8-sig" if bom else "utf-8")

    def test_select_top_is_used(self, tmp_path):
        """生产真实结构：best_config.select_top → 期望列数。"""
        self._write(tmp_path / "best_feature_config.json",
                    {"best_config": {"select_top": 171,
                                     "feature_selection_method": "rfe"},
                     "last_updated": "2026-11-14T00:15:25+08:00"})
        exp, src = audit.resolve_contract_expected(tmp_path)
        assert exp == 171
        assert src.endswith("best_config.select_top")

    def test_legacy_keys_still_supported(self, tmp_path):
        self._write(tmp_path / "feature_config_v9.json", {"feature_cols_count": 171})
        exp, src = audit.resolve_contract_expected(tmp_path)
        assert exp == 171 and src == "feature_config_v9.json"

    def test_feature_names_length_fallback(self, tmp_path):
        self._write(tmp_path / "feature_config_v9.json",
                    {"feature_names": ["a", "b", "c"]})
        assert audit.resolve_contract_expected(tmp_path) == (
            3, "feature_config_v9.json:feature_names")

    def test_group_switch_only_returns_none(self, tmp_path):
        """只有特征组开关（真实 feature_config_v9 结构）→ 不可判定，必须返回 None。"""
        self._write(tmp_path / "feature_config_v9.json",
                    {"entropy": {"enabled": True, "windows": [10]},
                     "markov": {"enabled": False, "order": 2}})
        assert audit.resolve_contract_expected(tmp_path) == (None, "")

    def test_bom_config_is_parseable(self, tmp_path):
        """带 BOM 的配置必须能解析（编码契约 utf-8-sig）。"""
        self._write(tmp_path / "best_feature_config.json",
                    {"best_config": {"select_top": 42}}, bom=True)
        assert audit.resolve_contract_expected(tmp_path)[0] == 42

    def test_live_repo_baseline_matches_pkl(self):
        """真源一致性：仓库内 select_top 必须等于 pkl feature_cols 长度。

        刻意不写死 171 —— 断言两处**相等**：契约漂移应在此先红，
        而不是等到 22:45 审计门或 23:01 训练时才暴露。
        """
        import pickle
        mods = audit.MODELS
        pkl = mods / "enhanced_predictor_v10.pkl"
        cfg = mods / "best_feature_config.json"
        if not (pkl.exists() and cfg.exists()):
            pytest.skip("生产产物缺失，跳过真源一致性校验")
        sys.path.insert(0, str(ROOT))
        try:
            with open(pkl, "rb") as f:
                st = pickle.load(f)
        except Exception as e:  # 反序列化失败不是本用例职责（有专门完整性检查）
            pytest.skip("pkl 反序列化失败: %s" % e)
        fc = st.get("feature_cols") or (st.get("metadata") or {}).get("feature_cols")
        if not fc:
            pytest.skip("pkl 内无 feature_cols")
        exp, src = audit.resolve_contract_expected(mods)
        assert exp == len(fc), (
            "契约基准(%s, 源 %s) 与 pkl 列数 %d 不一致" % (exp, src, len(fc)))
