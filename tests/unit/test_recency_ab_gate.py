"""test_recency_ab_gate.py — 近期权重 A/B 写入方单测（Q-26 配套 · 补 ab_time_weight_experiment.json 无写入方缺口）。

覆盖：
  - register 幂等 + 默认 planned（treatment 不激活，消费端 _recency_ab_active 语义下为 control）；
  - start 未注册拒绝 / register→start→running（消费端判据 status=="running" 逐字对齐）；
  - pause 回退 control；
  - record 自动归臂（running=treatment / 其余=control）；
  - evaluate 未运行 / 累积中 / TTL 超龄 auto-paused（P-6）/ 达标 promote；
  - schema 消费端契约：状态文件字段与 enhanced_predictor._recency_ab_active 读取方式一致。

运行: venv/Scripts/python.exe -m pytest tests/unit/test_recency_ab_gate.py -q
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta

import pytest

import scripts.recency_ab_gate as gate


@pytest.fixture
def gate_env(tmp_path, monkeypatch):
    """把实验状态文件与指标台账重定向到 tmp（绝不触生产 logs）。"""
    state_file = tmp_path / "ab_time_weight_experiment.json"
    metric_log = tmp_path / "recency_ab_metrics.jsonl"
    monkeypatch.setattr(gate, "EXP_STATE_FILE", state_file)
    monkeypatch.setattr(gate, "METRIC_LOG", metric_log)
    return {"state": state_file, "metrics": metric_log}


def _read_state(env) -> dict:
    return json.loads(env["state"].read_text(encoding="utf-8"))


class TestLifecycle:

    def test_register_planned_not_running(self, gate_env):
        assert gate.register() is True
        st = _read_state(gate_env)
        assert st["status"] == "planned"  # 消费端判据 != "running" => control，treatment 未激活
        assert st["treatment_alpha"] == 0.6
        assert st["started_at"] is None
        assert st["experiment_id"] == gate.EXP_ID == "time_weight_recency"

    def test_register_idempotent_preserves_running(self, gate_env):
        gate.register()
        gate.start()
        assert gate.register() is True  # running 时不覆写
        assert _read_state(gate_env)["status"] == "running"

    def test_start_rejected_without_register(self, gate_env):
        assert gate.start() is False
        assert not gate_env["state"].exists()

    def test_start_sets_running_and_started_at(self, gate_env):
        gate.register()
        assert gate.start() is True
        st = _read_state(gate_env)
        assert st["status"] == "running"  # 与 _recency_ab_active 判据逐字对齐
        assert st["started_at"] is not None

    def test_pause_reverts_to_control(self, gate_env):
        gate.register()
        gate.start()
        assert gate.pause() is True
        assert _read_state(gate_env)["status"] == "paused"


class TestRecordArms:

    def test_record_arm_assignment(self, gate_env):
        gate.register()
        gate.record(2026249, 0.79)  # planned -> control 臂
        gate.start()
        gate.record(2026250, 0.81)  # running -> treatment 臂
        rows = [json.loads(line) for line in
                gate_env["metrics"].read_text(encoding="utf-8").strip().splitlines()]
        assert rows[0]["variant"] == "control"
        assert rows[1]["variant"] == "treatment"
        assert rows[1]["top8_accuracy"] == 0.81


class TestEvaluate:

    def test_evaluate_not_running(self, gate_env):
        assert gate.evaluate()["verdict"] == "experiment_not_running"

    def test_evaluate_accumulating(self, gate_env):
        gate.register()
        gate.start()
        for i in range(10):
            gate.record(2026000 + i, 0.80)
        ev = gate.evaluate()
        assert ev["verdict"] == "accumulating"
        assert ev["treatment_n"] == 10 < gate.MIN_DAYS_PER_ARM

    def test_ttl_auto_pause(self, gate_env):
        gate.register()
        gate.start()
        # 回拨 started_at 25 天（> TTL 21 天）
        st = _read_state(gate_env)
        st["started_at"] = (datetime.now() - timedelta(days=25)).isoformat(timespec="seconds")
        gate_env["state"].write_text(json.dumps(st), encoding="utf-8")
        ev = gate.evaluate()
        assert ev["verdict"] == "auto_paused_ttl"
        assert _read_state(gate_env)["status"] == "paused"  # P-6 防永久 running

    def test_promote_path(self, gate_env):
        gate.register()
        for i in range(40):
            gate.record(2026000 + i, 0.79)  # planned -> control 臂
        gate.start()
        # treatment 期（running 下 record 已归 treatment 臂）
        for i in range(40, 80):
            gate.record(2026000 + i, 0.80)
        ev = gate.evaluate()
        assert ev["verdict"] == "promote"
        assert ev["promote"] is True
        pr = gate.promote()
        assert pr["ok"] is True
        assert _read_state(gate_env)["status"] == "completed"

    def test_promote_blocked_when_not_passing(self, gate_env):
        gate.register()
        for i in range(40):
            gate.record(2026000 + i, 0.80)  # planned -> control 臂
        gate.start()
        for i in range(40, 80):
            gate.record(2026000 + i, 0.79)  # treatment 更差
        ev = gate.evaluate()
        assert ev["verdict"] == "keep_experimenting"
        assert gate.promote()["ok"] is False


class TestConsumerSchemaCompat:
    """状态文件 schema 与 enhanced_predictor._recency_ab_active 消费契约逐字段对齐。"""

    def test_reader_semantics(self, gate_env):
        """消费端读法：json.loads(text).get("status") == "running"（小写、缺省不激活）。"""
        gate.register()
        assert json.loads(gate_env["state"].read_text(encoding="utf-8")).get("status") != "running"
        gate.start()
        assert json.loads(gate_env["state"].read_text(encoding="utf-8")).get("status") == "running"
        gate.pause()
        assert json.loads(gate_env["state"].read_text(encoding="utf-8")).get("status") != "running"

    def test_valid_statuses_all_lowercase(self):
        assert gate._VALID_STATUSES == ("planned", "running", "paused", "completed")
