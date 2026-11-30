"""M1-06 锁箱同步/评估正确性守卫（2026-11-22 二次复检修复回归）。

锁定二次复检检出的两个隐蔽缺陷，防止在 30 期阈值处复发：

  缺陷A：评估脚本在 NOT_READY 时仍向 results/ 落盘 → 每日堆积 NOT_READY 报告，
         违背「避免每日堆积」的设计目标。修复：status != READY 时不落盘。
  缺陷B：台账目录写入端读 PL5_MODEL_PROBS_LEDGER_DIR env，而调度器门控与
         shadow 评估硬编码默认目录 → env 重定向后读写错位，n_ledger 恒 0、
         shadow 永不自动评估。修复：三处共用 model_probs_ledger.ledger_dir()。

另锁定：prospective 评估传 --lockbox（honor config），shadow 传 --ledger-dir。
"""

from __future__ import annotations

import ast
import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCHED_PATH = ROOT / "src" / "app" / "auto_scheduler_v8.py"


def _load_script(name: str):
    path = ROOT / "scripts" / "experiments" / name
    spec = importlib.util.spec_from_file_location(path.stem, str(path))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _task_src() -> str:
    # 【大文件拆分 2026-11-30】任务体已迁入 Mixin，AST 需回退扫描。
    for path in (SCHED_PATH, SCHED_PATH.parent / "_scheduler_task_handlers.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef) and node.name in ("AutoSchedulerV8", "TaskHandlersMixin"):
                for item in node.body:
                    if isinstance(item, ast.FunctionDef) and item.name == "task_lockbox_sweep":
                        return ast.unparse(item).replace("'", '"')
    raise AssertionError("task_lockbox_sweep 未找到")


class TestEvalSelfCensorship:
    """缺陷A 回归：未就绪不落盘，就绪才落盘。"""

    def test_prospective_not_ready_writes_nothing(self, tmp_path, monkeypatch):
        mod = _load_script("run_prospective_lockbox_eval.py")
        monkeypatch.setattr(mod, "build_report", lambda *a, **k: {"status": "NOT_READY"})
        monkeypatch.setattr(mod, "_render_markdown", lambda r: "md")
        out = tmp_path / "out"
        rc = mod.main(["--out-dir", str(out), "--min-periods", "30"])
        assert rc == 0
        assert not (out.exists() and any(out.iterdir()))

    def test_prospective_ready_writes_files(self, tmp_path, monkeypatch):
        mod = _load_script("run_prospective_lockbox_eval.py")
        monkeypatch.setattr(mod, "build_report", lambda *a, **k: {"status": "READY"})
        monkeypatch.setattr(mod, "_render_markdown", lambda r: "md")
        out = tmp_path / "out"
        rc = mod.main(["--out-dir", str(out), "--min-periods", "30"])
        assert rc == 0
        assert out.exists() and any(out.iterdir())

    def test_shadow_not_ready_writes_nothing(self, tmp_path, monkeypatch):
        mod = _load_script("run_model_probs_shadow.py")
        monkeypatch.setattr(mod, "build_report", lambda *a, **k: {"status": "NOT_READY"})
        monkeypatch.setattr(mod, "_render_markdown", lambda r: "md")
        out = tmp_path / "out"
        rc = mod.main(["--out-dir", str(out), "--min-periods", "30"])
        assert rc == 0
        assert not (out.exists() and any(out.iterdir()))

    def test_shadow_ready_writes_files(self, tmp_path, monkeypatch):
        mod = _load_script("run_model_probs_shadow.py")
        monkeypatch.setattr(mod, "build_report", lambda *a, **k: {"status": "READY"})
        monkeypatch.setattr(mod, "_render_markdown", lambda r: "md")
        out = tmp_path / "out"
        rc = mod.main(["--out-dir", str(out), "--min-periods", "30"])
        assert rc == 0
        assert out.exists() and any(out.iterdir())


class TestLedgerDirConsistency:
    """缺陷B 回归：台账目录真源唯一，env 重定向写读一致。"""

    def test_ledger_dir_honors_env(self, monkeypatch, tmp_path):
        from src.core.models.model_probs_ledger import DEFAULT_DIR, ledger_dir

        redirected = tmp_path / "custom_ledger"
        monkeypatch.setenv("PL5_MODEL_PROBS_LEDGER_DIR", str(redirected))
        assert ledger_dir() == redirected

        monkeypatch.delenv("PL5_MODEL_PROBS_LEDGER_DIR", raising=False)
        assert ledger_dir() == DEFAULT_DIR

    def test_task_uses_ledger_dir_not_hardcoded(self):
        """调度器门控必须调用 ledger_dir()，不得硬编码 logs/model_probs_ledger。"""
        src = _task_src()
        assert "ledger_dir()" in src
        assert '"--ledger-dir"' in src

    def test_task_passes_lockbox_to_prospective(self):
        """prospective 评估必须显式传 --lockbox（honor config.lockbox_path）。"""
        src = _task_src()
        assert '"--lockbox"' in src
