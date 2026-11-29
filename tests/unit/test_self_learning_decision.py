"""Regression tests for the auditable self-learning decision layer."""

from src.core.self_learning import (
    OptimizationSuggestion,
    SelfLearningSystem,
    SuggestionPriority,
)


def test_learning_decision_requires_more_data(tmp_path, monkeypatch):
    import src.core.self_learning as self_learning_module

    monkeypatch.setattr(
        self_learning_module,
        "_DECISION_HISTORY_PATH",
        tmp_path / "learning_decisions.json",
    )
    system = SelfLearningSystem(min_history=3)
    system.learning_history = [{"accuracy": 0.8}]

    decision = system.decide_learning_action()

    assert decision["action"] == "collect_more_data"
    assert decision["evidence"]["sample_size"] == 1
    assert (tmp_path / "learning_decisions.json").exists()


def test_learning_decision_detects_declining_performance(tmp_path, monkeypatch):
    import src.core.self_learning as self_learning_module

    monkeypatch.setattr(
        self_learning_module,
        "_DECISION_HISTORY_PATH",
        tmp_path / "learning_decisions.json",
    )
    system = SelfLearningSystem(min_history=3, window=4)
    system.learning_history = [
        {"accuracy": 0.82, "top8_accuracy": 0.82},
        {"accuracy": 0.79, "top8_accuracy": 0.79},
        {"accuracy": 0.76, "top8_accuracy": 0.76},
        {"accuracy": 0.73, "top8_accuracy": 0.73},
    ]

    decision = system.decide_learning_action()

    assert decision["action"] in {"full_retrain", "incremental_retrain"}
    assert decision["evidence"]["trend"] in {"declining", "decreasing"}


def test_suggestion_statistics_returns_summary_dict():
    system = SelfLearningSystem()

    statistics = system.get_suggestion_statistics()

    assert isinstance(statistics, dict)
    assert "total_suggestions" in statistics
    assert "effect_sample_size" in statistics


def test_decision_records_action_evidence(tmp_path, monkeypatch):
    import src.core.self_learning as self_learning_module

    monkeypatch.setattr(
        self_learning_module,
        "_DECISION_HISTORY_PATH",
        tmp_path / "learning_decisions.json",
    )
    system = SelfLearningSystem(min_history=3)
    system.learning_history = [
        {"accuracy": 0.8},
        {"accuracy": 0.8},
        {"accuracy": 0.8},
    ]

    decision = system.decide_learning_action()

    assert decision["action"] == "monitor_and_validate"
    assert "should_retrain" in decision["evidence"]


def test_diagnose_weaknesses_requires_evidence_and_finds_weak_model():
    system = SelfLearningSystem(min_history=3)
    system.learning_history = [
        {
            "accuracy": 0.8,
            "per_position_top8": {"wan": 0.8},
            "model_position_hits": {"wan": {"stacking": 0.0, "hmm": 1.0}},
        },
        {
            "accuracy": 0.8,
            "per_position_top8": {"wan": 0.8},
            "model_position_hits": {"wan": {"stacking": 0.0, "hmm": 1.0}},
        },
        {
            "accuracy": 0.8,
            "per_position_top8": {"wan": 0.8},
            "model_position_hits": {"wan": {"stacking": 0.0, "hmm": 1.0}},
        },
        {
            "accuracy": 0.8,
            "per_position_top8": {"wan": 0.8},
            "model_position_hits": {"wan": {"stacking": 0.0, "hmm": 1.0}},
        },
        {
            "accuracy": 0.8,
            "per_position_top8": {"wan": 0.8},
            "model_position_hits": {"wan": {"stacking": 0.0, "hmm": 1.0}},
        },
    ]

    diagnosis = system.diagnose_weaknesses(min_samples=5)

    assert diagnosis["status"] == "actionable"
    assert diagnosis["weak_models"][0]["model"] == "stacking"
    assert diagnosis["weak_models"][0]["samples"] == 5


def test_applied_suggestion_can_be_rolled_back(monkeypatch, tmp_path):
    import src.core.self_learning as self_learning_module

    # 【P-6 门控隔离】本测试只验证 apply/rollback 机制（门控行为由
    # test_phase2_ab_ttl.py / test_selflearn_reachability_fixes.py 独立覆盖）。
    # _phase2_ab_state() 直读 logs/phase2_ab_experiment.json——生产环境该文件
    # 常处 running/paused（TTL 内实验），会把本测试的 param 建议误判为
    # "实验进行中→暂缓写入"。将状态文件指向临时不存在路径，门控按
    # "无实验"处理（self_learning.py:3519 缺失分支），测试恢复确定性。
    monkeypatch.setattr(
        self_learning_module,
        "_AB_EXPERIMENT_STATE_PATH",
        tmp_path / "phase2_ab_experiment_absent.json",
    )

    class FakeConfig:
        def __init__(self):
            self.values = {"stacking.base_config.max_depth": 12}

        def get(self, key, default=None):
            return self.values.get(key, default)

        def set(self, key, value):
            self.values[key] = value

        def save(self):
            return self

        def _validate(self):
            return None

        def self_learning_config(self):
            return {}

    config = FakeConfig()
    monkeypatch.setattr(self_learning_module, "get_model_config", lambda: config)
    system = SelfLearningSystem()
    system.suggestion_history = [
        {
            "id": "SUG-TEST",
            "status": "pending",
            "category": "parameter_max_depth",
            "parameter": {
                "name": "max_depth",
                "current_value": 12,
                "recommended_value": 8,
            },
        }
    ]

    applied = system.apply_suggestion(suggestion_id="SUG-TEST")
    assert applied["applied"] is True
    # 【适配实现·S8护栏】建议 12→8 单步变化 33% > _MAX_STEP_CHANGE_RATIO(20%)，
    # 会被限幅到 12*0.8=9.6 再取整为 10（非直接跳到 8）。断言应用后的值必然
    # 介于 8 与 12 之间（限幅而非越界），并验证回滚恢复原始值 12。
    applied_val = config.get("stacking.base_config.max_depth")
    assert 8 <= applied_val <= 12, f"护栏限幅后值 {applied_val} 应位于建议与原始之间"

    rolled_back = system.rollback_suggestion("SUG-TEST")

    assert rolled_back["rolled_back"] is True
    assert config.get("stacking.base_config.max_depth") == 12


def test_flush_persists_empty_learning_history(tmp_path, monkeypatch):
    import src.core.self_learning as self_learning_module

    history_path = tmp_path / "learning_history.json"
    monkeypatch.setattr(self_learning_module, "_HISTORY_PATH", history_path)
    system = SelfLearningSystem()
    system.learning_history = [{"accuracy": 0.5}]
    system.flush()

    assert history_path.exists()
    assert history_path.read_text(encoding="utf-8").strip() == "[]"


def test_short_history_does_not_compute_empty_dynamic_baseline():
    system = SelfLearningSystem(min_history=3, window=10)
    system.learning_history = [{"accuracy": 0.8} for _ in range(6)]

    should_retrain, reason = system.should_trigger_retrain()

    assert isinstance(should_retrain, bool)
    assert "nan" not in reason.lower()


def test_no_edge_keeps_suggestions_undowngraded(monkeypatch):
    """F-08（2026-09-06 去硬顶改造后语义）：NO_EDGE 状态(无可预判边缘)下，参数/模型
    调优建议**不应**被降级——不重命名 `exploratory_` 前缀、不压低置信度；仅对
    description 加 `[基线比对...]` 标注。与 `test_edge_detected_keeps_suggestions_undowngraded`
    构成双向不变式（无论是否检出边缘，都不以基线/边缘状态压制调优空间）。"""
    system = SelfLearningSystem(min_history=3)

    # 强制 NO_EDGE（i.i.d. 下的常态）
    monkeypatch.setattr(
        system,
        "detect_edge",
        lambda window=None: {"edge_detected": False, "reason": "no edge"},
    )
    # 避免 "Initialize system" 早返回
    monkeypatch.setattr(system, "evaluate_recent_performance", lambda: {"count": 5})
    monkeypatch.setattr(system, "_mk_trend_recent", dict)
    monkeypatch.setattr(system, "compute_comprehensive_score", dict)
    monkeypatch.setattr(system, "check_performance_alert", lambda: {"level": "ok"})
    # 避免测试污染持久化落盘
    monkeypatch.setattr(system, "_persist_suggestions", lambda sugs: None)

    param_sug = OptimizationSuggestion(
        category="parameter_learning_rate",
        priority=SuggestionPriority.IMPORTANT,
        title="tune lr",
        description="original param suggestion",
        confidence_level=0.7,
        estimated_improvement_mid=0.05,
    )
    model_sug = OptimizationSuggestion(
        category="model_stacking",
        priority=SuggestionPriority.REGULAR,
        title="tune model",
        description="original model suggestion",
        confidence_level=0.6,
        estimated_improvement_mid=0.03,
    )
    monkeypatch.setattr(
        system,
        "_generate_parameter_suggestions",
        lambda perf, mk, comp, alert: [param_sug],
    )
    monkeypatch.setattr(
        system,
        "_generate_data_and_model_suggestions",
        lambda perf, mk, comp, alert: [model_sug],
    )

    sugs = system.generate_structured_suggestions()

    # 去硬顶改造后：保留原 category，不被重命名为 exploratory_*
    param_out = next(s for s in sugs if s.category == "parameter_learning_rate")
    model_out = next(s for s in sugs if s.category == "model_stacking")

    # 核心不变式：不以 NO_EDGE 作硬顶压制调优建议
    assert not any(s.category.startswith("exploratory_") for s in sugs)
    assert param_out.category == "parameter_learning_rate"
    assert model_out.category == "model_stacking"
    assert param_out.confidence_level == 0.7   # 置信度不封顶
    assert model_out.confidence_level == 0.6
    # 仅做基线比对标注（description 前缀，非降级）
    assert param_out.description.startswith("[基线比对")
    assert model_out.description.startswith("[基线比对")
    # 边缘报告（无稳定可预判边缘时的诚实报告）仍应存在
    assert any(s.category == "edge_report" for s in sugs)


def test_edge_detected_keeps_suggestions_undowngraded(monkeypatch):
    """F-08 反向不变式：检出边缘时，参数/模型建议不应被加 exploratory_ 前缀。"""
    system = SelfLearningSystem(min_history=3)

    monkeypatch.setattr(
        system,
        "detect_edge",
        lambda window=None: {"edge_detected": True, "stable": True},
    )
    monkeypatch.setattr(system, "evaluate_recent_performance", lambda: {"count": 5})
    monkeypatch.setattr(system, "_mk_trend_recent", dict)
    monkeypatch.setattr(system, "compute_comprehensive_score", dict)
    monkeypatch.setattr(system, "check_performance_alert", lambda: {"level": "ok"})
    monkeypatch.setattr(system, "_persist_suggestions", lambda sugs: None)

    param_sug = OptimizationSuggestion(
        category="parameter_learning_rate",
        priority=SuggestionPriority.IMPORTANT,
        title="tune lr",
        description="original param suggestion",
        confidence_level=0.7,
        estimated_improvement_mid=0.05,
    )
    monkeypatch.setattr(
        system,
        "_generate_parameter_suggestions",
        lambda perf, mk, comp, alert: [param_sug],
    )
    monkeypatch.setattr(
        system,
        "_generate_data_and_model_suggestions",
        lambda perf, mk, comp, alert: [],
    )

    sugs = system.generate_structured_suggestions()

    assert not any(s.category.startswith("exploratory_") for s in sugs)
    assert param_sug.confidence_level == 0.7
