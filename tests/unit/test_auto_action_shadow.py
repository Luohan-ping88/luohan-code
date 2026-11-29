"""影子动作仲裁执行器端到端（闭环监督·阶段1）。

覆盖：影子恒不执行、台账逐周期追加、闭环 FAIL 阻断、缺文件/损坏文件优雅降级。
所有写操作走 tmp_path，不碰生产 logs/ 与 models/。
"""
import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "supervisor" / "run_auto_action.py"


@pytest.fixture
def mod():
    spec = importlib.util.spec_from_file_location("run_auto_action_shadow", SCRIPT)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def _snapshot(overall="PASS", closed_loop="PASS", training="PASS"):
    return {"overall": overall, "dimensions": {
        "closed_loop": {"verdict": closed_loop},
        "training_runtime": {"verdict": training},
    }}


def _super(action="validate_signal", auto=False, conf=0.77):
    return {"last": {
        "action": action, "auto_apply_allowed": auto, "confidence": conf,
        "gates": {"evidence": True, "signal": False, "risk": True, "cooldown": True, "context": True},
        "cycle": 2026308,
    }}


def _run(mod, tmp_path, snapshot, super_state, mode="shadow"):
    sp = tmp_path / "snap.json"
    ss = tmp_path / "super.json"
    sp.write_text(json.dumps(snapshot), encoding="utf-8")
    ss.write_text(json.dumps(super_state), encoding="utf-8")
    state = tmp_path / "models" / "auto_action_state.json"
    ledger = tmp_path / "logs" / "auto_action_ledger.jsonl"
    verify_state = tmp_path / "models" / "auto_action_verify_state.json"
    verify_ledger = tmp_path / "logs" / "auto_action_verify_ledger.jsonl"
    rc = mod.main([
        "--root", str(tmp_path),
        "--snapshot-path", str(sp), "--super-state", str(ss),
        "--state-path", str(state), "--ledger-path", str(ledger),
        "--verify-state-path", str(verify_state), "--verify-ledger-path", str(verify_ledger),
        "--mode", mode,
    ])
    return rc, state, ledger


class TestShadowExecution:
    def test_shadow_never_executes(self, mod, tmp_path):
        rc, state, ledger = _run(mod, tmp_path, _snapshot(), _super(action="incremental_retrain", auto=True))
        assert rc == 0
        st = json.loads(state.read_text(encoding="utf-8"))
        d = st["last_decision"]
        assert d["will_execute"] is False
        assert d["final_action"] == "incremental_retrain" and d["would_execute"] is True
        assert st["mode"] == "shadow" and st["decision_count"] == 1

    def test_ledger_appends_each_cycle(self, mod, tmp_path):
        _run(mod, tmp_path, _snapshot(), _super())
        rc, state, ledger = _run(mod, tmp_path, _snapshot(), _super())
        lines = ledger.read_text(encoding="utf-8").strip().splitlines()
        assert len(lines) == 2  # 追加而非覆盖
        st = json.loads(state.read_text(encoding="utf-8"))
        assert st["decision_count"] == 2

    def test_blocked_on_closed_loop_fail(self, mod, tmp_path):
        rc, state, ledger = _run(mod, tmp_path, _snapshot(overall="FAIL", closed_loop="FAIL"),
                                 _super(action="full_retrain", auto=True))
        d = json.loads(state.read_text(encoding="utf-8"))["last_decision"]
        assert d["decision"] == "blocked" and d["will_execute"] is False

    def test_verify_state_written_and_guard_closed(self, mod, tmp_path):
        rc, state, ledger = _run(mod, tmp_path, _snapshot(), _super())
        vs = json.loads((tmp_path / "models" / "auto_action_verify_state.json").read_text(encoding="utf-8"))
        assert vs["schema"] == "pl5.auto_action_verify/1.0"
        assert vs["guard"]["all_closed"] is True
        assert vs["tracking"] == {}
        assert json.loads(state.read_text(encoding="utf-8"))["last_verify"] is None

    def test_missing_inputs_graceful(self, mod, tmp_path):
        state = tmp_path / "m" / "s.json"
        ledger = tmp_path / "l" / "a.jsonl"
        rc = mod.main([
            "--root", str(tmp_path),
            "--snapshot-path", str(tmp_path / "nope1.json"),
            "--super-state", str(tmp_path / "nope2.json"),
            "--state-path", str(state), "--ledger-path", str(ledger),
        ])
        assert rc == 0
        d = json.loads(state.read_text(encoding="utf-8"))["last_decision"]
        assert d["final_action"] == "observe" and d["will_execute"] is False

    def test_corrupt_inputs_graceful(self, mod, tmp_path):
        sp = tmp_path / "snap.json"
        ss = tmp_path / "super.json"
        sp.write_text("{bad json", encoding="utf-8")
        ss.write_text("[not json", encoding="utf-8")
        state = tmp_path / "m" / "s.json"
        ledger = tmp_path / "l" / "a.jsonl"
        rc = mod.main([
            "--root", str(tmp_path),
            "--snapshot-path", str(sp), "--super-state", str(ss),
            "--state-path", str(state), "--ledger-path", str(ledger),
        ])
        assert rc == 0
        d = json.loads(state.read_text(encoding="utf-8"))["last_decision"]
        assert d["final_action"] == "observe"
