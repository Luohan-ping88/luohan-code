# -*- coding: utf-8 -*-
"""O-125（2026-11-01 登记并根治）终态不变量 ``workflow_terminal`` 自 adjudication 排自回归锁。

背景（真缺陷，不是判据微调）：
    本检查在 ``observability_center_sweep`` 的 handler **内部**运行，此刻
      * ``workflow_state.workflow_status`` 恒为 ``running``（finalize 在 handler 返回后）
      * 自任务在 ``tasks`` 里恒为 ``pending``（start/end 在 handler 返回后落盘）
    ⇒ 旧判据 ``status in {completed,failed} and (...)`` **结构性恒 False**。
    生产实测连续 5 轮（2026-10-27 ~ 2026-10-31）均为
    ``passed=False failed=['workflow_terminal']``，末轮真值：
      ``status=running, pending_or_in_progress=['observability_center_sweep']``
    —— pending 集合里**只有它自己**，是自指的同义反复。

    同一 BUG 类第一处已于 O-111② 在同文件调用方修过
    （``build_health_snapshot(self_task=...)``），``check_cycle_invariants``
    是漏网的第二个消费点。

修正口径（本锁把它钉死）：
  A. 周期中（status=="running" 且 pending 含自任务）⇒ 判「除自任务外无滞留」
     —— 真正卡住的任务仍然报 False（负用例 R2 覆盖）；
  B. 非周期中 ⇒ 与修复前逐位一致（包括 ``self_task=None`` 的遗留调用方式）。

⛔ 本锁**不得**手工跑 ``python -m src.core.monitoring.cycle_invariants``：
会覆写生产 ``logs/cycle_invariants.json``。全部用例在 pytest 沙箱内，
通过 monkeypatch 把 LOGS/MODELS/OUT_PATH 重定向到 tmp_path。
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from src.core.monitoring import cycle_invariants as ci

SELF_TASK = "observability_center_sweep"
OTHER = "data_fetch"

_PROD_OUT = ci.OUT_PATH  # 生产落盘路径（仅用于前置/后置只读校验）


def _seed(tmp_path: Path, status: str, pending: list[str], total: int = 26) -> tuple[Path, Path]:
    """在 tmp 下伪造 LOGS/MODELS 目录树，返回 (logs_dir, models_dir)。"""
    logs = tmp_path / "logs"
    models = tmp_path / "models"
    logs.mkdir(parents=True, exist_ok=True)
    models.mkdir(parents=True, exist_ok=True)

    names = [SELF_TASK, OTHER, "learning_contract", "send_report", "evaluation", "training"]
    names += [f"tail_task_{i}" for i in range(max(0, total - len(names)))]
    tasks = {n: {"status": "pending" if n in pending else "completed"} for n in names[:total]}
    (logs / "workflow_state.json").write_text(
        json.dumps({"workflow_status": status, "tasks": tasks}), encoding="utf-8"
    )
    (logs / "scheduler_v8_status.json").write_text(
        json.dumps({"last_run_success": True, "last_failed_tasks": [], "last_blocked_tasks": []}),
        encoding="utf-8",
    )
    (models / "super_learning_state.json").write_text(
        json.dumps({"history": [{"cycle": "2026289"}, {"cycle": "2026290"}]}), encoding="utf-8"
    )
    (models / "system_health.json").write_text(
        json.dumps({"overall": "healthy"}), encoding="utf-8"
    )
    (models / "alert_state.json").write_text(json.dumps({"alerts": {}}), encoding="utf-8")
    (models / "data_version.json").write_text(
        json.dumps({"latest_period": "2026290"}), encoding="utf-8"
    )
    return logs, models


@pytest.fixture
def sandboxed(tmp_path, monkeypatch):
    """把读/写根全部重定向到 tmp_path，返回便于断言的命名空间。"""
    logs, models = _seed(tmp_path, "running", [SELF_TASK])  # 默认：周期中稳态
    monkeypatch.setattr(ci, "LOGS", logs)
    monkeypatch.setattr(ci, "MODELS", models)
    monkeypatch.setattr(ci, "OUT_PATH", tmp_path / "out" / "cycle_invariants.json")
    return {"tmp": tmp_path, "logs": logs, "models": models}


def _wf_check(report: dict) -> dict:
    return next(c for c in report["checks"] if c["name"] == "workflow_terminal")


# ── R1 正用例：修复目标场景 —— 自 pending 不得再判失败 ───────────────────
def test_r1_midcycle_self_pending_passes(sandboxed):
    report = ci.check_cycle_invariants(self_task=SELF_TASK)
    chk = _wf_check(report)
    assert chk["passed"] is True, chk["detail"]
    assert report["passed"] is True
    assert report["failed_checks"] == []
    # 自任务被显式排除，且有留痕
    assert f"excluded_self={SELF_TASK}" in chk["detail"]
    assert "other_pending=[]" in chk["detail"]


# ── R2 负用例（关键）：不能把「真卡住的任务」也一并放过 ─────────────────
def test_r2_midcycle_other_task_still_detected(sandboxed):
    _seed(sandboxed["tmp"], "running", [SELF_TASK, OTHER])
    report = ci.check_cycle_invariants(self_task=SELF_TASK)
    chk = _wf_check(report)
    assert chk["passed"] is False, chk["detail"]
    assert "workflow_terminal" in report["failed_checks"]
    assert OTHER in chk["detail"]
    assert f"other_pending=['{OTHER}']" in chk["detail"]


# ── R3 遗留语义：self_task=None 时与修复前逐位一致 ──────────────────────
def test_r3_none_self_task_keeps_legacy_semantics(sandboxed):
    _seed(sandboxed["tmp"], "running", [SELF_TASK])
    assert _wf_check(ci.check_cycle_invariants())["passed"] is False

    _seed(sandboxed["tmp"], "completed", [])
    assert _wf_check(ci.check_cycle_invariants())["passed"] is True

    _seed(sandboxed["tmp"], "completed", [OTHER])
    assert _wf_check(ci.check_cycle_invariants())["passed"] is False

    _seed(sandboxed["tmp"], "failed", [OTHER])
    assert _wf_check(ci.check_cycle_invariants())["passed"] is True


# ── R4 生产性：outputs 落在被重定向的位置，生产 logs/ 零写入 ────────────
def test_r4_no_production_write(sandboxed):
    before = (_PROD_OUT.read_bytes() if _PROD_OUT.is_file() else b"")
    before_md5 = hashlib.md5(before).hexdigest()

    ci.check_cycle_invariants(self_task=SELF_TASK)

    after = (_PROD_OUT.read_bytes() if _PROD_OUT.is_file() else b"")
    assert hashlib.md5(after).hexdigest() == before_md5, "测试用例污染了生产 cycle_invariants.json"
    assert (sandboxed["tmp"] / "out" / "cycle_invariants.json").is_file(), "沙箱落盘缺失"


# ── R5 调用方契约：scheduler 必须自报身份（静态结构断言） ────────────────
def test_r5_caller_passes_self_task():
    """静态锁：防调用方漏传 self_task 导致 O-125 复发。

    ⛔ 禁朴素 ``in src`` 扫描 —— 修复注释里写着被禁字面量会触发假失败，
    必须 tokenize 剥注释 + AST 剥 docstring 后再扫（O-124 教训）。
    """
    import ast
    import io
    import tokenize

    src_path = Path(__file__).resolve().parents[2] / "src" / "app" / "auto_scheduler_v8.py"
    raw = src_path.read_text(encoding="utf-8")
    # 【大文件拆分 2026-11-30】OC 任务体迁入 Mixin，合并扫描真源。
    raw += "\n" + (src_path.parent / "_scheduler_task_handlers.py").read_text(encoding="utf-8")

    # 1) 剥注释
    stripped = tokenize.untokenize(
        (t for t in tokenize.generate_tokens(io.StringIO(raw).readline) if t.type != tokenize.COMMENT)
    )
    # 2) 剥 docstring / 常量字符串
    tree = ast.parse(stripped)
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            body = getattr(node, "body", None)
            if (
                body
                and isinstance(body[0], ast.Expr)
                and isinstance(body[0].value, ast.Constant)
                and isinstance(body[0].value.value, str)
            ):
                node.body = node.body[1:] or [ast.Pass()]

    calls = [
        n
        for n in ast.walk(tree)
        if isinstance(n, ast.Call)
        and isinstance(n.func, ast.Name)
        and n.func.id == "check_cycle_invariants"
    ]
    assert calls, "未找到 check_cycle_invariants 调用点（锁空转）"
    assert all(c.keywords for c in calls), (
        f"发现未传 self_task 的调用点 {len([c for c in calls if not c.keywords])} 处 —— O-125 复发"
    )
    assert any(k.arg == "self_task" for c in calls for k in c.keywords), "调用点未传 self_task"
