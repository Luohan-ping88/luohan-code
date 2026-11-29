"""监督子系统采集器单测（只读聚合 + 优雅降级 + md/json 落盘）。

所有写操作走 tmp_path，不碰生产 logs/ / deliverables/。
"""

from __future__ import annotations

import importlib.util
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

_TZ = timezone(timedelta(hours=8))
_HERE = Path(__file__).resolve()
ROOT = _HERE.parents[2]
COLLECTOR = ROOT / "scripts" / "supervisor" / "build_supervisor_report.py"

DIMS = (
    "training_runtime",
    "logic_strategy",
    "learning_feedback",
    "function_application",
    "hyperparameter_activation",
    "closed_loop",
)


@pytest.fixture(scope="module")
def mod():
    spec = importlib.util.spec_from_file_location("build_supervisor_report", str(COLLECTOR))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def _write_happy_root(root: Path, overrides: dict | None = None) -> Path:
    """写入一份「全维 PASS」的状态根；overrides 按相对路径合并覆盖。"""
    now = datetime.now(_TZ).isoformat()
    files: dict[str, object] = {
        "logs/workflow_state.json": {
            "workflow_status": "completed",
            "tasks": {"training": {"status": "completed"},
                      "incremental_training": {"status": "completed"}},
            "updated_at": now,
        },
        "models/learning_history.json": [{"timestamp": now, "top8_accuracy": 0.7}],
        "logs/information_sentinel.json": {"alert": False, "n_period": 10, "generated_at": now},
        "models/signal_gate_state.json": {"verdict": "BELOW_GATE", "edge_detected": False, "updated_at": now},
        "models/learning_decision_history.json": [{"action": "KEEP", "confidence": 0.9, "timestamp": now}],
        "models/feedback_learning_history.json": [{"timestamp": now}],
        "experiments/lockbox/prospective_20261113.json": {
            "periods": [2026303, 2026304, 2026305], "updated_at": now,
        },
        "models/super_learning_state.json": {"last": {"action": "KEEP"}, "updated_at": now},
        "models/feature_gate_state.json": {
            "tests": [{"verdict": "PASSED_GATE"}, {"verdict": "BELOW_GATE"}],
            "group_summary": {}, "generated_at": now,
        },
        "models/best_feature_config.json": {"best_config": {"feature_selection_method": "rfe"}},
        "models/best_hyperparams.json": {"applied": True, "best_config": {"stacking": {}}, "last_updated": now},
        "models/strategy_combo_weights.json": {"weights": {"default": {}}, "updated_at": now},
        "models/adaptive_lr_state.json": {"best": {"base_lr": 0.1, "n_estimators": 100, "schedule_type": "cosine"}},
        "logs/cycle_invariants.json": {"passed": True, "failed_checks": [],
                                       "checks": [{} for _ in range(6)], "generated_at": now},
        "models/system_health.json": {"overall": "healthy", "critical_reasons": [],
                                      "degraded_reasons": [], "generated_at": now},
        "logs/scheduler_v8_status.json": {"last_run_success": True, "last_run_success_count": 27,
                                          "last_run_total": 27, "last_failed_tasks": [],
                                          "last_blocked_tasks": []},
    }
    overrides = overrides or {}
    written: set[str] = set()
    for rel, data in files.items():
        fp = root / rel
        fp.parent.mkdir(parents=True, exist_ok=True)
        if rel in overrides:
            ov = overrides[rel]
            if isinstance(data, dict) and isinstance(ov, dict):
                data = {**data, **ov}
            else:
                data = ov
        fp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        written.add(rel)
    for rel, data in overrides.items():
        if rel in written:
            continue
        fp = root / rel
        fp.parent.mkdir(parents=True, exist_ok=True)
        fp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return root


class TestEmptyRootDegradesGracefully:
    def test_all_unknown_no_exception(self, mod, tmp_path):
        snap = mod.build_snapshot(tmp_path)
        assert snap["schema"] == "pl5.supervisor/1.1"
        assert len(snap["dimensions"]) == 6
        for k in DIMS:
            assert snap["dimensions"][k]["verdict"] == "UNKNOWN", k
        assert snap["overall"] == "UNKNOWN"

    def test_corrupt_file_isolated(self, mod, tmp_path):
        root = _write_happy_root(tmp_path)
        (root / "logs" / "workflow_state.json").write_text("not-json{broken", encoding="utf-8")
        snap = mod.build_snapshot(root)  # 不得抛
        assert snap["dimensions"]["training_runtime"]["verdict"] == "UNKNOWN"
        # 其余维度仍正常判定
        assert snap["dimensions"]["closed_loop"]["verdict"] == "PASS"


class TestHappyAllPass:
    def test_all_dimensions_pass(self, mod, tmp_path):
        root = _write_happy_root(tmp_path)
        snap = mod.build_snapshot(root)
        for k in DIMS:
            assert snap["dimensions"][k]["verdict"] == "PASS", (k, snap["dimensions"][k])
        assert snap["overall"] == "PASS"


class TestIndividualVerdicts:
    def test_logic_alert_is_warn(self, mod, tmp_path):
        now = datetime.now(_TZ).isoformat()
        root = _write_happy_root(tmp_path, {"logs/information_sentinel.json": {"alert": True, "n_period": 3, "generated_at": now}})
        assert mod.build_snapshot(root)["dimensions"]["logic_strategy"]["verdict"] == "WARN"

    def test_workflow_failed_is_fail(self, mod, tmp_path):
        root = _write_happy_root(tmp_path, {"logs/workflow_state.json": {"workflow_status": "failed", "tasks": {}, "updated_at": datetime.now(_TZ).isoformat()}})
        assert mod.build_snapshot(root)["dimensions"]["training_runtime"]["verdict"] == "FAIL"

    def test_learning_lockbox_gaps_is_warn(self, mod, tmp_path):
        now = datetime.now(_TZ).isoformat()
        root = _write_happy_root(tmp_path, {"experiments/lockbox/prospective_20261113.json": {"periods": [2026303, 2026305], "updated_at": now}})
        assert mod.build_snapshot(root)["dimensions"]["learning_feedback"]["verdict"] == "WARN"

    def test_no_feature_passed_is_warn(self, mod, tmp_path):
        now = datetime.now(_TZ).isoformat()
        root = _write_happy_root(tmp_path, {"models/feature_gate_state.json": {
            "tests": [{"verdict": "BELOW_GATE"}, {"verdict": "BELOW_GATE"}],
            "group_summary": {}, "generated_at": now,
        }})
        assert mod.build_snapshot(root)["dimensions"]["function_application"]["verdict"] == "WARN"

    def test_hyperparams_not_applied_is_warn(self, mod, tmp_path):
        now = datetime.now(_TZ).isoformat()
        root = _write_happy_root(tmp_path, {"models/best_hyperparams.json": {"applied": False, "best_config": {"stacking": {}}, "last_updated": now}})
        assert mod.build_snapshot(root)["dimensions"]["hyperparameter_activation"]["verdict"] == "WARN"

    def test_cycle_invariants_failed_is_fail(self, mod, tmp_path):
        now = datetime.now(_TZ).isoformat()
        root = _write_happy_root(tmp_path, {"logs/cycle_invariants.json": {
            "passed": False, "failed_checks": ["x"], "checks": [{} for _ in range(6)], "generated_at": now,
        }})
        assert mod.build_snapshot(root)["dimensions"]["closed_loop"]["verdict"] == "FAIL"

    def test_system_health_critical_is_fail(self, mod, tmp_path):
        root = _write_happy_root(tmp_path, {"models/system_health.json": {
            "overall": "critical", "critical_reasons": ["x"], "degraded_reasons": [], "generated_at": datetime.now(_TZ).isoformat(),
        }})
        assert mod.build_snapshot(root)["dimensions"]["closed_loop"]["verdict"] == "FAIL"

    def test_scheduler_failed_task_is_fail(self, mod, tmp_path):
        root = _write_happy_root(tmp_path, {"logs/scheduler_v8_status.json": {
            "last_run_success": False, "last_run_success_count": 26, "last_run_total": 27,
            "last_failed_tasks": ["x"], "last_blocked_tasks": [],
        }})
        assert mod.build_snapshot(root)["dimensions"]["closed_loop"]["verdict"] == "FAIL"


class TestOverallTakesWorst:
    def test_one_fail_dominates_pass(self, mod, tmp_path):
        now = datetime.now(_TZ).isoformat()
        root = _write_happy_root(tmp_path, {"logs/cycle_invariants.json": {
            "passed": False, "failed_checks": ["x"], "checks": [{} for _ in range(6)], "generated_at": now,
        }})
        snap = mod.build_snapshot(root)
        assert snap["dimensions"]["closed_loop"]["verdict"] == "FAIL"
        assert snap["overall"] == "FAIL"

    def test_warn_dominates_pass(self, mod, tmp_path):
        now = datetime.now(_TZ).isoformat()
        root = _write_happy_root(tmp_path, {"logs/information_sentinel.json": {"alert": True, "n_period": 1, "generated_at": now}})
        snap = mod.build_snapshot(root)
        assert snap["overall"] == "WARN"


class TestMainWritesOutputs:
    def test_md_and_json_written(self, mod, tmp_path, capsys):
        root = _write_happy_root(tmp_path)
        report_dir = tmp_path / "reports"
        snap_path = tmp_path / "snap.json"
        rc = mod.main(["--root", str(root), "--report-dir", str(report_dir),
                       "--snapshot-path", str(snap_path)])
        assert rc == 0
        assert snap_path.is_file()
        snap = json.loads(snap_path.read_text(encoding="utf-8"))
        assert snap["schema"] == "pl5.supervisor/1.1"
        assert set(snap["dimensions"]) == set(DIMS)
        mds = list(report_dir.glob("supervisor_*.md"))
        assert len(mds) == 1
        text = mds[0].read_text(encoding="utf-8")
        assert "总览" in text and "PASS" in text
        captured = capsys.readouterr().out
        assert "overall=PASS" in captured


class TestRecommendations:
    """下一步行动建议（规则派生，纯观测）。"""

    def test_all_pass_yields_allclear(self, mod, tmp_path):
        snap = mod.build_snapshot(_write_happy_root(tmp_path))
        assert snap["recommendations"] == []
        na = snap["next_action"]
        assert na["dimension"] == "overall" and "PASS" in na["title"]

    def test_fail_produces_p0_and_is_top(self, mod, tmp_path):
        now = datetime.now(_TZ).isoformat()
        root = _write_happy_root(tmp_path, {"logs/cycle_invariants.json": {
            "passed": False, "failed_checks": ["inv_x"],
            "checks": [{} for _ in range(6)], "generated_at": now,
        }})
        snap = mod.build_snapshot(root)
        recs = snap["recommendations"]
        assert recs and recs[0]["priority"] == "P0"
        assert recs[0]["dimension"] == "closed_loop"
        assert snap["next_action"] == recs[0]

    def test_warn_produces_p1_no_p0(self, mod, tmp_path):
        now = datetime.now(_TZ).isoformat()
        root = _write_happy_root(tmp_path, {"logs/information_sentinel.json": {
            "alert": True, "n_period": 1, "generated_at": now,
        }})
        recs = mod.build_snapshot(root)["recommendations"]
        assert recs and all(r["priority"] != "P0" for r in recs)
        assert any(r["dimension"] == "logic_strategy" and r["priority"] == "P1" for r in recs)
        assert mod.build_snapshot(root)["next_action"]["priority"] == "P1"

    def test_empty_root_all_p2_observability(self, mod, tmp_path):
        snap = mod.build_snapshot(tmp_path)
        recs = snap["recommendations"]
        assert len(recs) == len(DIMS)
        assert all(r["priority"] == "P2" for r in recs)
        assert snap["next_action"]["priority"] == "P2"

    def test_priority_ordering_p0_before_p1(self, mod, tmp_path):
        now = datetime.now(_TZ).isoformat()
        root = _write_happy_root(tmp_path, {
            "logs/cycle_invariants.json": {"passed": False, "failed_checks": ["x"],
                                            "checks": [{} for _ in range(6)], "generated_at": now},
            "logs/information_sentinel.json": {"alert": True, "n_period": 1, "generated_at": now},
        })
        recs = mod.build_snapshot(root)["recommendations"]
        p0 = next(i for i, r in enumerate(recs) if r["priority"] == "P0")
        p1 = next(i for i, r in enumerate(recs) if r["priority"] == "P1")
        assert p0 < p1

    def test_md_renders_recommendations_section(self, mod, tmp_path):
        now = datetime.now(_TZ).isoformat()
        root = _write_happy_root(tmp_path, {"logs/information_sentinel.json": {
            "alert": True, "n_period": 1, "generated_at": now,
        }})
        report_dir = tmp_path / "reports"
        rc = mod.main(["--root", str(root), "--report-dir", str(report_dir),
                       "--snapshot-path", str(tmp_path / "snap.json")])
        assert rc == 0
        text = list(report_dir.glob("supervisor_*.md"))[0].read_text(encoding="utf-8")
        assert "下一步行动建议" in text and "信息哨兵告警触发" in text


class TestClosedLoopStatsInSnapshot:
    """方案D：闭环动作回路统计并入⑥ 链路闭环态证据。"""

    def test_stats_merged_when_auto_action_files_present(self, mod, tmp_path):
        root = _write_happy_root(tmp_path, {
            "models/auto_action_state.json": {
                "schema": "pl5.auto_action/1.2", "mode": "apply",
                "decision_count": 2, "consecutive_degraded": 0,
                "last_decision": {"super_action": "validate_signal",
                                  "final_action": "observe", "decision": "blocked",
                                  "will_execute": False, "reason": "链路不健康"},
            },
            "models/auto_action_verify_state.json": {
                "schema": "pl5.auto_action_verify/1.0", "cycle": "2026313",
                "tracking": {
                    "validate_signal": {"verified": 3, "failed": 1,
                                        "ineffective": 0, "pending": 0},
                },
                "breaker": {"validate_signal": {"open": True, "trip_count": 1}},
                "guard": {"all_closed": False},
            },
        })
        ev = mod.build_snapshot(root)["dimensions"]["closed_loop"]["evidence"]
        assert ev["auto_action_mode"] == "apply"
        assert ev["auto_action_decision_count"] == 2
        assert ev["auto_action_verify_totals"]["verified"] == 3
        assert ev["auto_action_verify_totals"]["failed"] == 1
        assert ev["auto_action_open_actions"] == ["validate_signal"]
        assert ev["auto_action_guard_all_closed"] is False
        assert ev["auto_action_last"]["final_action"] == "observe"

    def test_missing_files_keeps_verdict_and_no_stats(self, mod, tmp_path):
        root = _write_happy_root(tmp_path)  # 无 auto_action 文件
        snap = mod.build_snapshot(root)
        assert snap["dimensions"]["closed_loop"]["verdict"] == "PASS"
        assert "auto_action_mode" not in snap["dimensions"]["closed_loop"]["evidence"]

    def test_stats_do_not_change_closed_loop_verdict(self, mod, tmp_path):
        # 统计是只读聚合：即使熔断打开，verdict 仍由周期不变量/健康/调度决定
        root = _write_happy_root(tmp_path, {
            "models/auto_action_verify_state.json": {
                "cycle": "2026313",
                "tracking": {"validate_signal": {"verified": 0, "failed": 5,
                                                 "ineffective": 0, "pending": 0}},
                "breaker": {"validate_signal": {"open": True, "trip_count": 2}},
            },
        })
        assert mod.build_snapshot(root)["dimensions"]["closed_loop"]["verdict"] == "PASS"
