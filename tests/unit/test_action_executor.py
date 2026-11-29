"""动作执行器单测（闭环监督·阶段2真实执行）+ apply 端到端。

覆盖：护栏（will_execute/白名单/逐动作开关/cooldown）、validate_signal 真跑与异常非阻断、
directive 写入（collect_more_data / incremental_retrain 不产训练产物）、台账 cooldown 读取、
apply 模式端到端（mock 信号门，零生产写入）。
"""
import importlib.util
import json
from pathlib import Path

from src.core.supervisor.action_executor import execute_action, last_exec_cycles_from_ledger

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "supervisor" / "run_auto_action.py"


def _decision(action="validate_signal", will=True):
    return {"final_action": action, "will_execute": will, "decision": "execute", "reason": "test"}


class TestGuards:
    def test_not_will_execute_skipped(self, tmp_path):
        r = execute_action(_decision(will=False), root=tmp_path, execute_flags={"validate_signal": True})
        assert r["executed"] is False and r["skipped_reason"] == "not_will_execute"

    def test_not_in_executable_set(self, tmp_path):
        r = execute_action(_decision(action="observe"), root=tmp_path, execute_flags={"observe": True})
        assert r["executed"] is False and r["skipped_reason"] == "not_executable"

    def test_flag_off(self, tmp_path):
        r = execute_action(_decision(), root=tmp_path, execute_flags={"validate_signal": False})
        assert r["executed"] is False and r["skipped_reason"] == "flag_off"

    def test_cooldown_blocks(self, tmp_path):
        r = execute_action(_decision(), root=tmp_path, execute_flags={"validate_signal": True},
                           cooldown_cycles=3, last_exec_cycle={"validate_signal": 2026307},
                           current_cycle=2026308)
        assert r["executed"] is False and r["skipped_reason"] == "cooldown"

    def test_circuit_open_skips(self, tmp_path):
        r = execute_action(_decision(), root=tmp_path, execute_flags={"validate_signal": True},
                           breaker_guard={"open_actions": ["validate_signal"], "reason": "连续失败"})
        assert r["executed"] is False and r["skipped_reason"] == "circuit_open"

    def test_cooldown_pass_after_interval(self, tmp_path):
        def runner(root, cfg):
            return {"verdict": "BELOW_GATE", "fdr_edge": 0}
        r = execute_action(_decision(), root=tmp_path, config={}, execute_flags={"validate_signal": True},
                           cooldown_cycles=1, last_exec_cycle={"validate_signal": 2026306},
                           current_cycle=2026308, signal_runner=runner)
        assert r["executed"] is True and r["result"] == "ok"


class TestValidateSignal:
    def test_real_runner_invoked(self, tmp_path):
        called = {}

        def runner(root, cfg):
            called["hit"] = True
            return {"verdict": "ABOVE_GATE", "fdr_edge": 1}

        r = execute_action(_decision(), root=tmp_path, config={},
                           execute_flags={"validate_signal": True}, signal_runner=runner)
        assert called["hit"] and r["executed"] and r["result"] == "ok"
        assert "ABOVE_GATE" in r["detail"]

    def test_runner_exception_nonblocking(self, tmp_path):
        def runner(root, cfg):
            raise RuntimeError("boom")

        r = execute_action(_decision(), root=tmp_path, config={},
                           execute_flags={"validate_signal": True}, signal_runner=runner)
        assert r["executed"] is False and r["result"] == "error" and r["skipped_reason"] == "error"


class TestDirective:
    def test_collect_more_data_writes_directive(self, tmp_path):
        r = execute_action(_decision(action="collect_more_data"), root=tmp_path,
                           execute_flags={"collect_more_data": True}, current_cycle=2026308)
        assert r["executed"] and r["result"] == "directive"
        d = json.loads((tmp_path / "models" / "auto_action_directive.json").read_text(encoding="utf-8"))
        assert d["action"] == "collect_more_data" and d["confirmed"] is True and d["cycle"] == 2026308

    def test_incremental_retrain_writes_directive_not_train(self, tmp_path):
        r = execute_action(_decision(action="incremental_retrain"), root=tmp_path,
                           execute_flags={"incremental_retrain": True}, current_cycle=2026308)
        assert r["executed"] and r["result"] == "directive"
        d = json.loads((tmp_path / "models" / "auto_action_directive.json").read_text(encoding="utf-8"))
        assert d["action"] == "incremental_retrain"
        assert not list(tmp_path.glob("**/*.pkl"))  # 只写指令，不产训练产物


class TestLedgerCooldown:
    def test_last_exec_cycles(self, tmp_path):
        ledger = tmp_path / "l.jsonl"
        recs = [
            {"cycle": 2026306, "execution": {"action": "validate_signal", "cycle": 2026306, "executed": True, "result": "ok"}},
            {"cycle": 2026307, "execution": {"action": "validate_signal", "cycle": 2026307, "executed": False, "result": "skipped"}},
            {"cycle": 2026308, "execution": {"action": "incremental_retrain", "cycle": 2026308, "executed": True, "result": "directive"}},
        ]
        ledger.write_text("\n".join(json.dumps(r) for r in recs), encoding="utf-8")
        out = last_exec_cycles_from_ledger(ledger)
        assert out["validate_signal"] == 2026306  # 跳过的不算
        assert out["incremental_retrain"] == 2026308


class TestApplyEndToEnd:
    def _inputs(self, tmp_path):
        snap = tmp_path / "snap.json"
        sup = tmp_path / "sup.json"
        cfg = tmp_path / "cfg.json"
        snap.write_text(json.dumps({"overall": "PASS", "dimensions": {
            "closed_loop": {"verdict": "PASS"}, "training_runtime": {"verdict": "PASS"}}}), encoding="utf-8")
        sup.write_text(json.dumps({"last": {"action": "validate_signal", "auto_apply_allowed": False,
                                            "confidence": 0.77, "cycle": 2026308}}), encoding="utf-8")
        cfg.write_text(json.dumps({
            "closed_loop_auto_action": {"mode": "apply", "execute_actions": {"validate_signal": True},
                                        "cooldown_cycles": 1, "directive_path": "models/auto_action_directive.json"},
            "signal_gate": {},
        }), encoding="utf-8")
        return snap, sup, cfg

    def test_apply_runs_validate_signal(self, tmp_path, monkeypatch):
        import src.core.supervisor.action_executor as ex
        monkeypatch.setattr(ex, "_default_signal_runner", lambda root, cfg: {"verdict": "BELOW_GATE", "fdr_edge": 0})
        spec = importlib.util.spec_from_file_location("run_auto_action", SCRIPT)
        m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(m)
        snap, sup, cfg = self._inputs(tmp_path)
        state = tmp_path / "state.json"
        ledger = tmp_path / "ledger.jsonl"
        rc = m.main(["--root", str(tmp_path), "--config", str(cfg), "--snapshot-path", str(snap),
                     "--super-state", str(sup), "--state-path", str(state), "--ledger-path", str(ledger)])
        assert rc == 0
        st = json.loads(state.read_text(encoding="utf-8"))
        assert st["mode"] == "apply"
        assert st["last_execution"]["executed"] is True
        assert st["last_execution"]["result"] == "ok"
        assert st["guard"]["all_closed"] is True
        assert st["last_verify"] is None  # 无可验证的上一周期执行
