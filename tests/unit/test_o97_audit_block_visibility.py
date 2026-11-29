"""O-97 回归锁：审计阻塞门的「失败可见性」与「复检未执行」区分。

背景（2026-10-21）：O-97 阻塞门误触发三次（10-17 冻结 7h22m / 10-19 5593s /
10-21 44min），根因定位被两个缺口挡住：

  缺口A  报告摘要写「失败: N」，明细段却固定输出「无发现问题」——
         `check_pytest` / `check_pytest_critical` 只给 errors 兜底、不给
         failed 兜底，失败用例名从不落盘。
  缺口B  `logs/audit_recheck_pytest_stdout.log` 实测为
         `exit_rc=2 / ERROR: file or directory not found: tests`
         —— 复检压根没跑起来，却被当成「测试真失败」判 BLOCK。

本锁冻结的**行为**（不是实现文本）：
  c1  全量：failed>0 而无 FAILED 行 ⇒ findings 必须非空且为 P0
  c2  关键子集：同上
  c3  有 FAILED 行时仍能取到节点 ID（正常路径不回归）
  c4  _pytest_failed_nodeids 去重保序并截断
  c5  _norm_recheck 兼容 2 元/3 元返回
  c6  默认非阻塞（客户 2026-10-21 拍板），但「真失败」仍恒 BLOCK
  c7  显式 PL5_AUDIT_INCONCLUSIVE_NONBLOCK=0 可退回旧的一律 BLOCK（开关可逆）
  c8  ROOT 无 tests 目录 ⇒ 复检判 INCONCLUSIVE 且不误报 FAIL
  c9  pytest rc=4 / "file or directory not found" ⇒ INCONCLUSIVE
  c10 INCONCLUSIVE 项在闭环终态进入 debts（不阻塞），且 notes 有留痕
  c14 INCONCLUSIVE 必须进 G_ALERTS（非阻塞 ≠ 静默，复用告警邮件链路）

运行: venv/Scripts/python.exe -m pytest tests/unit/test_o97_audit_block_visibility.py -q
"""
import importlib.util
import types
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[2]
_DC = _ROOT / "scripts" / "daily_check.py"
_PC = _ROOT / "scripts" / "pre_cycle_deep_audit.py"


def _load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _dc():
    return _load(_DC, "daily_check_o97_under_test")


def _pc():
    return _load(_PC, "pre_cycle_o97_under_test")


# ───────────────────────── 缺口A：失败必须可见 ─────────────────────────

# 有失败计数、但一行 FAILED 都没有（这正是线上「明细写无发现问题」的形态）
_FAIL_NO_LINES = (
    "....F....\n"
    "=== short test summary info ===\n"
    "1 failed, 12 passed, 2 skipped in 30.00s\n"
)


def test_c1_full_pytest_failure_without_node_lines_still_yields_p0(monkeypatch):
    mod = _dc()
    monkeypatch.setattr(mod, "run_cmd",
                        lambda cmd, timeout=120, cwd=None: (1, _FAIL_NO_LINES, ""),
                        raising=True)
    r = mod.check_pytest()
    assert r.status == "fail"
    assert r.findings, "failed>0 却没有任何 finding ⇒ 报告会写「无发现问题」（缺口A）"
    assert any(f.severity == mod.SEVERITY_P0 for f in r.findings)
    assert any("未能" in f.description and "用例名" in f.description for f in r.findings)


def test_c2_critical_pytest_failure_without_node_lines_still_yields_p0(monkeypatch):
    mod = _dc()
    monkeypatch.setattr(mod, "run_cmd",
                        lambda cmd, timeout=120, cwd=None: (1, _FAIL_NO_LINES, ""),
                        raising=True)
    r = mod.check_pytest_critical()
    assert r.status == "fail"
    assert r.findings
    assert any(f.severity == mod.SEVERITY_P0 for f in r.findings)


def test_c3_failed_lines_are_extracted_as_node_ids(monkeypatch):
    mod = _dc()
    out = (
        "=== short test summary info ===\n"
        "FAILED tests/unit/test_x.py::test_a - AssertionError: boom\n"
        "FAILED tests/unit/test_x.py::test_b\n"
        "2 failed, 5 passed in 3.00s\n"
    )
    monkeypatch.setattr(mod, "run_cmd",
                        lambda cmd, timeout=120, cwd=None: (1, out, ""),
                        raising=True)
    r = mod.check_pytest()
    joined = " ".join(f.description for f in r.findings)
    assert "test_a" in joined and "test_b" in joined
    # 正常路径下不应触发「未能解析」兜底
    assert not any("未能" in f.description for f in r.findings)


# ─────────── 缺口C：「short test summary info」标题被当成统计条 ───────────

_HEADER_TRAP = (
    "....F....\n"
    "=== short test summary info ===\n"
    "1 failed, 12 passed, 2 skipped in 30.00s\n"
)


def test_c4a_header_line_is_not_treated_as_stats_bar():
    """⛔ -q 在有失败时先打 `=== short test summary info ===`，
    旧实现把它当统计条 ⇒ 计数全归零 ⇒ 误判「收集到 0 个测试」P0。"""
    dc = _dc()
    assert dc._pytest_final_summary_line(_HEADER_TRAP) == ""
    s = dc._parse_pytest_summary(_HEADER_TRAP)
    assert (s["passed"], s["failed"], s["collected"]) == (12, 1, 15)


def test_c4b_header_trap_does_not_fake_p0(monkeypatch):
    dc = _dc()
    monkeypatch.setattr(dc, "run_cmd",
                        lambda cmd, timeout=120, cwd=None: (1, _HEADER_TRAP, ""),
                        raising=True)
    r = dc.check_pytest()
    assert "收集到 0 个测试" not in r.summary, "计数被标题行打穿 ⇒ 会伪造 P0"
    assert "失败: 1" in r.summary


def test_c4c_real_stats_bar_still_preferred():
    dc = _dc()
    out = "FAILED tests/a.py::t - x\n===== 1 failed, 20 passed in 5.00s =====\n"
    assert dc._pytest_final_summary_line(out).count("failed") == 1
    s = dc._parse_pytest_summary(out)
    assert s["failed"] == 1 and s["passed"] == 20


def test_c4_nodeids_dedup_and_limit():
    pc = _pc()
    out = "\n".join(
        ["FAILED tests/a.py::t1 - x", "FAILED tests/a.py::t1 - x",
         "FAILED tests/a.py::t2"] + ["FAILED tests/a.py::t%d" % i for i in range(3, 20)]
    )
    ids = pc._pytest_failed_nodeids(out, limit=5)
    assert len(ids) == 5
    assert ids[0] == "tests/a.py::t1" and ids[1] == "tests/a.py::t2"


# ─────────────────── 缺口B：复检未执行 ≠ 测试失败 ───────────────────

def test_c5_norm_recheck_accepts_2_and_3_tuple():
    pc = _pc()
    assert pc._norm_recheck((True, "ok")) == (True, "ok", "PASS")
    assert pc._norm_recheck((False, "bad")) == (False, "bad", "FAIL")
    assert pc._norm_recheck((False, "x", "INCONCLUSIVE")) == (False, "x", "INCONCLUSIVE")
    assert pc._norm_recheck((True, "x", "")) == (True, "x", "PASS")


def test_c6_inconclusive_defaults_to_nonblock_but_fail_still_blocks(monkeypatch):
    """⛔ 2026-10-21 客户拍板：默认非阻塞（环境问题不该冻整轮）。

    但「真失败」必须仍恒 BLOCK —— 放宽的只是「复检没跑起来」，不是「跑挂了」。
    """
    pc = _pc()
    monkeypatch.delenv("PL5_AUDIT_INCONCLUSIVE_NONBLOCK", raising=False)
    assert pc._inconclusive_nonblock() is True
    assert pc._verdict_to_status(False, "INCONCLUSIVE") == "INCONCLUSIVE"
    assert pc._verdict_to_status(False, "FAIL") == "BLOCK"
    assert pc._verdict_to_status(True, "PASS") == "FIXED_VERIFIED"


def test_c7_env_zero_restores_strict_blocking(monkeypatch):
    """显式 0 ⇒ 退回旧语义（INCONCLUSIVE 也 BLOCK），开关可逆。"""
    pc = _pc()
    for v in ("0", "false", "off", "no"):
        monkeypatch.setenv("PL5_AUDIT_INCONCLUSIVE_NONBLOCK", v)
        assert pc._inconclusive_nonblock() is False, f"{v!r} 应关闭非阻塞"
        assert pc._verdict_to_status(False, "INCONCLUSIVE") == "BLOCK"
    # 真失败在任何开关值下都必须 BLOCK
    monkeypatch.setenv("PL5_AUDIT_INCONCLUSIVE_NONBLOCK", "1")
    assert pc._verdict_to_status(False, "FAIL") == "BLOCK"


def test_c8_missing_tests_dir_is_inconclusive_not_fail(monkeypatch, tmp_path):
    """ROOT 下无 tests 目录（脚本被复制到仓库外运行）⇒ INCONCLUSIVE。"""
    pc = _pc()
    monkeypatch.setattr(pc, "ROOT", tmp_path, raising=True)
    monkeypatch.setattr(pc, "_dump_pytest_diag", lambda *a, **k: None, raising=True)
    ok, msg, verdict = pc._recheck_pytest_full(timeout=5)
    assert ok is False
    assert verdict == "INCONCLUSIVE"
    assert "tests" in msg and "INCONCLUSIVE" in msg


def test_c9_usage_error_is_inconclusive(monkeypatch, tmp_path):
    pc = _pc()
    (tmp_path / "tests").mkdir()
    monkeypatch.setattr(pc, "ROOT", tmp_path, raising=True)
    monkeypatch.setattr(pc, "_dump_pytest_diag", lambda *a, **k: None, raising=True)

    def fake_run(*a, **k):
        return types.SimpleNamespace(
            returncode=2, stdout="", stderr="ERROR: file or directory not found: tests")

    monkeypatch.setattr(pc, "subprocess",
                        types.SimpleNamespace(run=fake_run), raising=True)
    ok, msg, verdict = pc._recheck_pytest_full(timeout=5)
    assert ok is False and verdict == "INCONCLUSIVE"
    assert "INCONCLUSIVE" in msg


def test_c9b_real_failure_still_fail_verdict(monkeypatch, tmp_path):
    """反向锁：真失败必须判 FAIL，不能被 INCONCLUSIVE 吞掉。"""
    pc = _pc()
    (tmp_path / "tests").mkdir()
    monkeypatch.setattr(pc, "ROOT", tmp_path, raising=True)
    monkeypatch.setattr(pc, "_dump_pytest_diag", lambda *a, **k: None, raising=True)

    out = "FAILED tests/unit/test_z.py::test_k - AssertionError\n1 failed, 3 passed in 2s\n"
    monkeypatch.setattr(pc, "subprocess",
                        types.SimpleNamespace(
                            run=lambda *a, **k: types.SimpleNamespace(
                                returncode=1, stdout=out, stderr="")),
                        raising=True)
    ok, msg, verdict = pc._recheck_pytest_full(timeout=5)
    assert ok is False and verdict == "FAIL"
    assert "test_k" in msg, "失败用例名必须进消息（缺口A 配套）"


def test_c10_inconclusive_lands_in_debts_not_blocked(monkeypatch):
    """闭环终态：INCONCLUSIVE ⇒ debts（不阻塞），且 notes 留痕。"""
    pc = _pc()
    monkeypatch.setenv("PL5_AUDIT_INCONCLUSIVE_NONBLOCK", "1")
    it = pc.Issue(key="P3/pytest", source="P3", desc="d", category="PROBLEM",
                  repair=None,
                  recheck=lambda: (False, "复检未执行(INCONCLUSIVE): 无 tests", "INCONCLUSIVE"))
    fixed, debts, blocked = pc.run_rvr_loop([it], max_rounds=2, dry_run=False)
    assert not blocked, "INCONCLUSIVE 在开关打开后不应阻塞"
    assert it in debts
    assert any("INCONCLUSIVE" in n for n in it.notes)


def test_c11_inconclusive_lands_in_debts_by_default(monkeypatch):
    """默认（无 env）⇒ INCONCLUSIVE 不阻塞，落 debts。"""
    pc = _pc()
    monkeypatch.delenv("PL5_AUDIT_INCONCLUSIVE_NONBLOCK", raising=False)
    it = pc.Issue(key="P3/pytest", source="P3", desc="d", category="PROBLEM",
                  repair=None,
                  recheck=lambda: (False, "x", "INCONCLUSIVE"))
    fixed, debts, blocked = pc.run_rvr_loop([it], max_rounds=2, dry_run=False)
    assert it not in blocked
    assert it in debts


def test_c13_inconclusive_blocks_when_env_zero(monkeypatch):
    """显式 0 ⇒ 同旧语义 BLOCK（可逆开关的回归锁）。"""
    pc = _pc()
    monkeypatch.setenv("PL5_AUDIT_INCONCLUSIVE_NONBLOCK", "0")
    it = pc.Issue(key="P3/pytest", source="P3", desc="d", category="PROBLEM",
                  repair=None,
                  recheck=lambda: (False, "x", "INCONCLUSIVE"))
    fixed, debts, blocked = pc.run_rvr_loop([it], max_rounds=2, dry_run=False)
    assert it in blocked


def test_c14_inconclusive_must_be_alerted_not_silent(monkeypatch):
    """⛔ 非阻塞 ≠ 静默：INCONCLUSIVE 必须进 G_ALERTS（复用告警邮件链路）。

    否则就是「验证没做却零通知」——与 O-70 fail-open 同族。
    """
    pc = _pc()
    monkeypatch.setattr(pc, "G_ISSUES", [], raising=True)
    monkeypatch.setattr(pc, "G_ALERTS", [], raising=True)
    ok_it = pc.Issue(key="P3/ruf100", source="P3", desc="d", category="PROBLEM",
                     repair=lambda: "done", recheck=lambda: (True, "ok"))
    inc_it = pc.Issue(key="P3/pytest", source="P3", desc="d", category="PROBLEM",
                      repair=None, recheck=lambda: (False, "no tests", "INCONCLUSIVE"))
    pc.G_ISSUES.extend([ok_it, inc_it])
    pc.run_rvr_loop(pc.G_ISSUES, max_rounds=1, dry_run=False)
    pc._alert_inconclusive()
    assert len(pc.G_ALERTS) == 1
    assert "INCONCLUSIVE" in pc.G_ALERTS[0] and "P3/pytest" in pc.G_ALERTS[0]
    assert "P3/ruf100" not in pc.G_ALERTS[0], "只有 INCONCLUSIVE 项该报警"


def test_c15_no_alert_when_no_inconclusive(monkeypatch):
    pc = _pc()
    monkeypatch.setattr(pc, "G_ISSUES", [], raising=True)
    monkeypatch.setattr(pc, "G_ALERTS", [], raising=True)
    pc.G_ISSUES.append(pc.Issue(key="k", source="P3", desc="d", category="PROBLEM",
                                repair=lambda: "done", recheck=lambda: (True, "ok")))
    pc.run_rvr_loop(pc.G_ISSUES, max_rounds=1, dry_run=False)
    pc._alert_inconclusive()
    assert pc.G_ALERTS == []


def test_c12_two_tuple_closure_still_works(monkeypatch):
    """既有 2 元闭包（JSON/ruff 等）不得因 3 元改造而崩。"""
    pc = _pc()
    it = pc.Issue(key="P3/ruf100", source="P3", desc="d", category="PROBLEM",
                  repair=lambda: "done", recheck=lambda: (True, "已修复"))
    fixed, debts, blocked = pc.run_rvr_loop([it], max_rounds=1, dry_run=False)
    assert it.status == "FIXED_VERIFIED"


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
