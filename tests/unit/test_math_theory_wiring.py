"""数学理论阶段的主链接线与消费端接线。

锁定三件事：
  1. **非阻断**：阶段任务无论成功 / 降级 / 抛异常都返回 True（DEP-GATE 不会阻断数据获取与训练）；
  2. **任务图**：enabled 时作为第 0 步插在主链首位，关闭时完全摘除（恢复原链）；
  3. **消费端**：预测侧两个旋钮经 bridge 白名单/有界合并；无 directive 时行为不变。
"""

from __future__ import annotations

import json
from datetime import datetime

import pytest

from src.app.auto_scheduler_v8 import AutoSchedulerV8
from src.app.tasks.math_theory import run_math_theory
from src.core.research import math_theory_bridge as bridge


class _StubScheduler:
    """仅提供 run_math_theory 需要的属性（不构造真实调度器、不写生产状态）。"""

    def __init__(self, cfg):
        self.config = cfg
        self.workflow_enabled = False
        self.orchestrator = None
        self.current_status = {}
        self.status_calls = []

    def log_status(self, *args):
        self.status_calls.append(args)

    def save_current_status(self):
        self.status_calls.append(("save",))


class TestNonBlocking:
    def test_returns_true_on_success(self, monkeypatch):
        stub = _StubScheduler({"math_theory_phase": {"enabled": True}})
        monkeypatch.setattr(
            "src.core.research.math_theory_lab.run_phase",
            lambda *a, **k: {"status": "ok", "summary": {"n_claims": 8}, "knobs": {}, "paths": {}},
        )
        assert run_math_theory(stub) is True
        assert stub.current_status["last_math_theory_status"] == "ok"

    def test_returns_true_when_lab_raises(self, monkeypatch):
        def boom(*_a, **_k):
            raise RuntimeError("模拟崩溃")

        stub = _StubScheduler({"math_theory_phase": {"enabled": True}})
        monkeypatch.setattr("src.core.research.math_theory_lab.run_phase", boom)
        assert run_math_theory(stub) is True
        assert stub.current_status["last_math_theory_status"] == "degraded"

    def test_returns_true_on_degraded_session(self, monkeypatch):
        stub = _StubScheduler({"math_theory_phase": {"enabled": True}})
        monkeypatch.setattr(
            "src.core.research.math_theory_lab.run_phase",
            lambda *a, **k: {"status": "timeout", "summary": {}, "knobs": {}, "paths": {}},
        )
        assert run_math_theory(stub) is True
        assert stub.current_status["last_math_theory_status"] == "timeout"


class TestTaskGraph:
    @staticmethod
    def _build(cfg):
        sched = AutoSchedulerV8.__new__(AutoSchedulerV8)
        sched.config = cfg
        sched.orchestrator = None
        sched.task_map = {}
        sched.custom_tasks = []
        sched._custom_tasks = []
        sched._build_task_map()
        return sched

    def test_enabled_inserts_at_front(self):
        sched = self._build({"math_theory_phase": {"enabled": True}})
        assert sched.custom_tasks[0] == "math_theory"
        assert "math_theory" in sched.task_map

    def test_disabled_removes_task(self):
        sched = self._build({"math_theory_phase": {"enabled": False}})
        assert "math_theory" not in sched.custom_tasks
        # 关闭后主链应与改造前一致：data_fetch 仍是第一步
        assert sched.custom_tasks[0] == "data_fetch"

    def test_no_downstream_dependency(self):
        sched = self._build({"math_theory_phase": {"enabled": True}})
        assert sched.task_dependencies["math_theory"] == []
        assert "math_theory" not in sched.task_dependencies["data_fetch"]


@pytest.fixture()
def directive(tmp_path, monkeypatch):
    """写一份「当前周期有效」的 directive（消费端不带 now，走真实时钟）。"""
    now = datetime.now()
    p = tmp_path / "directive.json"
    p.write_text(
        json.dumps(
            {
                "schema": bridge.SCHEMA_DIRECTIVE,
                "cycle_date": bridge.current_cycle_date(now),
                "generated_at": now.isoformat(timespec="seconds"),
                "status": "ok",
                "apply_to_training": True,
                "apply_to_prediction": True,
                "knobs": {
                    "prediction": {
                        "probability_shrinkage_alpha": 0.15,
                        "digit_bias_strength": 0.125,
                    }
                },
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(bridge, "DIRECTIVE_PATH", p)
    bridge._CACHE["entry"] = None
    return p


class TestPredictionConsumers:
    def test_shrinkage_alpha_merged(self, directive):
        from src.core.models import predictor_runtime

        cfg = predictor_runtime.load_shrinkage_cfg()
        assert cfg.get("alpha") == 0.15
        assert cfg.get("math_theory_source")

    def test_shrinkage_without_directive_is_unchanged(self, tmp_path, monkeypatch):
        from src.core.models import predictor_runtime

        monkeypatch.setattr(bridge, "DIRECTIVE_PATH", tmp_path / "absent.json")
        bridge._CACHE["entry"] = None
        cfg = predictor_runtime.load_shrinkage_cfg()
        assert "math_theory_source" not in cfg
        assert cfg.get("alpha") == 0.1  # 生产配置原值

    def test_digit_bias_strength_is_lower_bound(self, directive):
        from src.core.models import digit_bias_recalibration as dbr

        cfg = dbr._load_cfg()
        assert cfg.get("strength") == 0.125
        assert cfg.get("math_theory_source")

    def test_digit_bias_never_raised_above_config(self, directive):
        from src.core.models import digit_bias_recalibration as dbr

        payload = json.loads(directive.read_text(encoding="utf-8"))
        payload["knobs"]["prediction"]["digit_bias_strength"] = 0.4
        directive.write_text(json.dumps(payload), encoding="utf-8")
        bridge._CACHE["entry"] = None
        cfg = dbr._load_cfg()
        assert cfg.get("strength") == 0.25  # min(0.4, 生产配置 0.25)
