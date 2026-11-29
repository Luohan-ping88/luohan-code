"""O-108 回归锁：同日多轮审计不得抹掉上一轮（首轮）证据。

背景（2026-10-25 实证）
--------------------
`run_audit_clean.py::_run_inline` 以 "wb" 打开 `logs/pre_cycle_audit_run_<YYYYMMDD>.log`，
`pre_cycle_deep_audit.py::build_report` 以 `results/pre_cycle_audit_<YYYYMMDD>.md` 落盘——
两者都只按**日期**命名。同日第二轮审计（RVR 复检 / 人工重跑）会截断/覆盖首轮产物。
10-25 实证：22:45 首轮 GATE_BLOCK → 23:34 次轮 GATE_PASS，次轮日志首行只剩
「继承未过期 GATE_BLOCK」，首轮究竟哪道门 FAIL 从此无从归因。

本测试锁定：
  1. 同日重跑前，既有日志被另存 `_pass<N>` 副本，原文一字不差；
  2. 既有报告同样另存副本；
  3. GATE_BLOCK 根因落入 append-only 台账 `pre_cycle_audit_blockers.jsonl`，
     追加写、不覆盖、且台账路径随 LOGS 重定向（测试零生产写入）。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import pre_cycle_deep_audit as pcd  # noqa: E402
import run_audit_clean as rac  # noqa: E402


@pytest.fixture
def redir(tmp_path, monkeypatch):
    """把两个模块的日志目录都重定向到 tmp_path，杜绝生产写入。"""
    monkeypatch.setattr(rac, "LOG_DIR", tmp_path)
    monkeypatch.setattr(pcd, "LOGS", tmp_path)
    monkeypatch.setattr(pcd, "RESULTS", tmp_path)
    return tmp_path


class TestO108PrevEvidencePreserved:
    def test_log_rotation_keeps_previous_content(self, redir, capsys):
        canonical = redir / "pre_cycle_audit_run_20261025.log"
        canonical.write_text("首轮 GATE_BLOCK: P1.2 主体检 FAIL\n", encoding="utf-8")

        dst = rac._rotate_prev_log(canonical)

        assert dst is not None and dst.exists()
        assert dst.name == "pre_cycle_audit_run_20261025_pass1.log"
        assert dst.read_text(encoding="utf-8") == canonical.read_text(encoding="utf-8")
        # 原文件不得被挪走/清空（新日志随后才截断它）
        assert canonical.read_text(encoding="utf-8").startswith("首轮 GATE_BLOCK")

    def test_log_rotation_noop_when_absent(self, redir):
        assert rac._rotate_prev_log(redir / "nope.log") is None

    def test_second_rotation_uses_pass2(self, redir):
        canonical = redir / "pre_cycle_audit_run_20261025.log"
        canonical.write_text("r1\n", encoding="utf-8")
        rac._rotate_prev_log(canonical)
        canonical.write_text("r2\n", encoding="utf-8")
        dst = rac._rotate_prev_log(canonical)
        assert dst is not None and dst.name.endswith("_pass2.log")

    def test_report_rotation_keeps_previous_content(self, redir):
        canonical = redir / "pre_cycle_audit_20261025.md"
        canonical.write_text("# 首轮\n判定: GATE_BLOCK\n", encoding="utf-8")

        dst = pcd._rotate_prev_report(canonical)

        assert dst is not None and dst.exists()
        assert dst.name == "pre_cycle_audit_20261025_pass1.md"
        assert "GATE_BLOCK" in dst.read_text(encoding="utf-8")


class TestO108BlockersLedger:
    def test_append_only_and_jsonl(self, redir):
        class _P:
            name = "P1.2 主体检"
            detail = "失败计数=3（正则提取）"

        class _I:
            key = "C-3"
            desc = "契约锁元数据漂移"

        pcd._append_blockers_ledger([_P()], [_I()])
        pcd._append_blockers_ledger([_P()], [])

        ledger = redir / "pre_cycle_audit_blockers.jsonl"
        assert ledger.exists()
        lines = [ln for ln in ledger.read_text(encoding="utf-8").splitlines() if ln]
        assert len(lines) == 2, "台账必须 append-only，不得覆盖"

        rec = json.loads(lines[0])
        assert rec["blocking_fail"][0]["name"] == "P1.2 主体检"
        assert rec["blocked_issues"][0]["key"] == "C-3"

    def test_ledger_failure_is_silent(self, redir):
        """台账写失败绝不影响放行判定（不得抛出）。"""
        pcd._append_blockers_ledger([], [])
        # 目录不可写时仍不抛
        redir.chmod(0o500)
        try:
            pcd._append_blockers_ledger([], [])
        finally:
            redir.chmod(0o700)
