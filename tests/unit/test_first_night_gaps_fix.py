# -*- coding: utf-8 -*-
"""首夜复查不足点修复回归锁（2026-11-08 客户令「全部做完善」）。

覆盖四项（详见 2026-11-07 工作区日志 §二十）：
- A1：OC 双门自动评估接线——oc_decision_sweep 内自动跑 run_oc_apply
  （--apply --provider file），消除「提案永远 DUAL_GATE_PENDING 无人点火」。
- A2：SSL 离线表征训练接线——learning_artifact_sweep 内每期跑
  run_ssl_pretrain_offline（失败/超时非阻断），消除「迁移层路通无车」。
- B3：策略评估结束恢复 held-out 策略权重无覆盖态（防实例级残留跨阶段扩散）。
- B4：写回提案证据包补强（收敛/质量明细入 evidence，双门评估证据自足）。

锁风格：A1/A2 用源码静态锁（tokenize 剥注释 + AST，O-123③ 同款），B3/B4 用行为测试。
"""
from __future__ import annotations

import ast
import tokenize
from pathlib import Path

import numpy as np
import pytest

_ROOT = Path(__file__).resolve().parents[2]
_SCHED = _ROOT / "src" / "app" / "auto_scheduler_v8.py"
# 【大文件拆分 2026-11-30】AutoSchedulerV8 任务体迁入 Mixin，AST 查找需回退扫描。
_SCHED_MIXIN = _ROOT / "src" / "app" / "_scheduler_task_handlers.py"
_EVAL = _ROOT / "src" / "core" / "strategy_evaluator.py"
_COLL = _ROOT / "src" / "core" / "observability" / "oc_collectors.py"


def _code_tokens(path: Path) -> str:
    """tokenize 剥注释/字符串外的代码文本（O-123③：静态锁禁朴素 in src）。"""
    with open(path, "rb") as fh:
        toks = [
            t.string
            for t in tokenize.tokenize(fh.readline)
            if t.type not in (tokenize.COMMENT, tokenize.NL, tokenize.NEWLINE, tokenize.INDENT, tokenize.DEDENT)
        ]
    return " ".join(toks)


def _ast_of(path: Path) -> ast.Module:
    return ast.parse(path.read_text(encoding="utf-8"))


def _find_method(tree: ast.Module, cls_name: str, fn_name: str) -> ast.FunctionDef:
    trees = [tree]
    if cls_name == "AutoSchedulerV8":
        trees.append(_ast_of(_SCHED_MIXIN))
    for cur in trees:
        for node in ast.walk(cur):
            if isinstance(node, ast.ClassDef) and node.name in (cls_name, "TaskHandlersMixin"):
                for item in node.body:
                    if isinstance(item, ast.FunctionDef) and item.name == fn_name:
                        return item
    raise AssertionError(f"{cls_name}.{fn_name} 未找到")


class TestA1DoubleGateAutoTrigger:
    """A1：oc_decision_sweep 自动触发学习写回双门巡检。"""

    def test_sweep_invokes_run_oc_apply_with_apply_and_file_provider(self):
        tree = _ast_of(_SCHED)
        fn = _find_method(tree, "AutoSchedulerV8", "task_oc_decision_sweep")
        src = ast.unparse(fn)
        assert "run_oc_apply" in src, "oc_decision_sweep 必须调用 run_oc_apply（双门自动点火）"
        # --apply（叠加 env 全局开关）与 --provider file（轻量只读，门一真实）双参数
        # 注意：ast.unparse 输出的字符串字面量统一为单引号形态
        norm = src.replace("'", '"')
        assert '"--apply"' in norm and '"--provider"' in norm and '"file"' in norm

    def test_sweep_gate_inspection_nonblocking(self):
        """巡检失败必须非阻断（try/except 包裹，不影响主链交付）。"""
        tree = _ast_of(_SCHED)
        fn = _find_method(tree, "AutoSchedulerV8", "task_oc_decision_sweep")
        has_try = any(isinstance(n, ast.Try) for n in ast.walk(fn))
        assert has_try, "双门巡检必须包在 try/except（非阻断纪律）"

    def test_apply_gate_rc_recorded_in_result(self):
        """巡检退出码必须进 result（complete_task payload 可审计）。"""
        tree = _ast_of(_SCHED)
        fn = _find_method(tree, "AutoSchedulerV8", "task_oc_decision_sweep")
        assert "apply_gate_rc" in ast.unparse(fn)


class TestA2SslOfflineWiring:
    """A2：learning_artifact_sweep 每期自动跑 SSL 离线表征训练。"""

    def test_sweep_invokes_run_ssl_pretrain_offline(self):
        tree = _ast_of(_SCHED)
        fn = _find_method(tree, "AutoSchedulerV8", "task_learning_artifact_sweep")
        src = ast.unparse(fn)
        assert "run_ssl_pretrain_offline" in src, "sweep 必须调 SSL 离线训练（路通有车）"
        assert "ssl_exit_code" in src, "SSL 退出码必须进 complete_task payload"

    def test_ssl_step_nonblocking_with_timeout(self):
        """SSL 步必须有超时保护且失败非阻断（subprocess.TimeoutExpired 捕获）。"""
        tree = _ast_of(_SCHED)
        fn = _find_method(tree, "AutoSchedulerV8", "task_learning_artifact_sweep")
        src = ast.unparse(fn)
        assert "TimeoutExpired" in src, "必须显式捕获子进程超时"
        assert "非阻断" in src


class TestB3HeldoutWeightRestore:
    """B3：evaluate_strategy 结束（含异常）恢复 held-out 策略权重无覆盖态。"""

    def test_finally_restore_present_in_evaluate_strategy(self):
        tree = _ast_of(_EVAL)
        fn = _find_method(tree, "StrategyEvaluator", "evaluate_strategy")
        # finally 块存在（快照恢复在 try/finally 中，异常路径也恢复）
        fns = [n for n in ast.walk(fn) if isinstance(n, ast.Try) and n.finalbody]
        assert fns, "evaluate_strategy 必须有 finally 恢复块"

    def test_behavior_weights_restored_after_evaluation_error(self):
        """行为验证：评估异常路径结束后 _strategy_weights 必须回落 None。"""
        from src.core.strategy_evaluator import StrategyEvaluator

        ev = StrategyEvaluator.__new__(StrategyEvaluator)
        stub = type("StubPredictor", (), {})()
        stub._strategy_weights = np.array([0.4, 0.08, 0.08, 0.1, 0.12, 0.22])
        ev.predictor = stub
        # df_raw=None ⇒ 方法体在 try 内早期异常 ⇒ finally 恢复路径必经
        res = ev.evaluate_strategy("stub", {"model_weights": {}}, None, None)
        assert res.get("success") is False
        assert stub._strategy_weights is None, "评估异常结束后 held-out 策略权重必须回落 None"

    def test_behavior_no_restore_when_already_none(self):
        """无覆盖态时评估结束不得误动其他属性（幂等）。"""
        from src.core.strategy_evaluator import StrategyEvaluator

        ev = StrategyEvaluator.__new__(StrategyEvaluator)
        stub = type("StubPredictor", (), {})()
        stub._strategy_weights = None
        ev.predictor = stub
        ev.evaluate_strategy("stub", {}, None, None)
        assert stub._strategy_weights is None


class TestB4EvidenceEnriched:
    """B4：写回提案证据包必须携带收敛/质量明细（双门评估证据自足）。"""

    _REQUIRED_KEYS = (
        "convergence_signals",
        "w_l1_delta_last",
        "keys_churn_last",
        "calibration_verdict",
        "quality_available",
        "sources_missing",
    )

    def test_propose_evidence_contains_convergence_details(self):
        tree = _ast_of(_COLL)
        fn = _find_method(tree, None, "collect_learning_artifacts") if False else None
        # collect_learning_artifacts 是模块级函数
        fn = None
        for node in tree.body:
            if isinstance(node, ast.FunctionDef) and node.name == "collect_learning_artifacts":
                fn = node
                break
        assert fn is not None, "collect_learning_artifacts 未找到"
        src = ast.unparse(fn)
        for key in self._REQUIRED_KEYS:
            assert key in src, f"提案证据包缺字段: {key}"

    def test_end_to_end_evidence_keys_in_ledger(self, tmp_path):
        """端到端：propose 台账记录的 evidence_keys 含补强字段。"""
        import json

        from src.core.observability.oc_bus import OcBus
        from src.core.observability.oc_collectors import collect_learning_artifacts
        from src.core.observability.oc_state import OcStateBuilder

        payload = {
            "schema": "oc.learning_artifacts/1.0",
            "period": 2026299,
            "n_artifacts": 4,
            "convergence": {
                "verdict": "STABLE",
                "signals": [],
                "w_l1_delta_last": 0.01,
                "keys_churn_last": [],
            },
            "quality_snapshot": {"available": True, "calibration_verdict": "INSUFFICIENT_PERIODS"},
            "artifacts": {
                "best_hyperparams": {
                    "valid_json": True,
                    "fields": {"last_updated": "2026-11-08T00:00:00"},
                }
            },
        }
        p = tmp_path / "oc_learning_artifacts.json"
        p.write_text(json.dumps(payload), encoding="utf-8")
        bus = OcBus(tmp_path / "bus.jsonl", mode="w")
        builder = OcStateBuilder(tmp_path)
        info = collect_learning_artifacts(bus, builder, p, repo_root=tmp_path)
        prop = (info.get("writeback_proposals") or {}).get("best_hyperparams")
        assert prop is not None and prop.get("landable") is True
        ledger = tmp_path / "logs" / "oc_decisions" / "learning_writeback_ledger.jsonl"
        assert ledger.exists()
        rec = json.loads(ledger.read_text(encoding="utf-8").strip().splitlines()[-1])
        ev_keys = set(rec.get("evidence_keys") or [])
        for key in self._REQUIRED_KEYS:
            assert key in ev_keys, f"台账 evidence_keys 缺补强字段: {key}"


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
