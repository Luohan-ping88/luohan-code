from src.core.adaptive import SuperLearningCoordinator


def _records(count=10, score=0.81):
    return [{"top8_accuracy": score} for _ in range(count)]


def test_super_learning_collects_data_before_any_action(tmp_path, monkeypatch):
    import src.core.adaptive.super_learning as module

    monkeypatch.setattr(module, "_STATE_PATH", tmp_path / "state.json")
    result = SuperLearningCoordinator().evaluate(_records(3), cycle="c1")

    assert result["action"] == "collect_more_data"
    assert result["auto_apply_allowed"] is False
    assert result["gates"]["evidence"] is False


def test_super_learning_blocks_unverified_signal(tmp_path, monkeypatch):
    import src.core.adaptive.super_learning as module

    monkeypatch.setattr(module, "_STATE_PATH", tmp_path / "state.json")
    result = SuperLearningCoordinator().evaluate(
        _records(),
        signal_report={"verdict": "NO_EDGE"},
        drift_report={"level": "stable"},
        cycle="c1",
    )

    assert result["action"] == "validate_signal"
    assert result["gates"]["signal"] is False


def test_super_learning_fails_closed_when_signal_state_is_missing(tmp_path, monkeypatch):
    import src.core.adaptive.super_learning as module

    monkeypatch.setattr(module, "_STATE_PATH", tmp_path / "state.json")
    result = SuperLearningCoordinator().evaluate(_records(), cycle="c1")

    assert result["action"] == "validate_signal"
    assert result["gates"]["signal"] is False


def test_super_learning_enforces_strategy_concentration_limit(tmp_path, monkeypatch):
    import src.core.adaptive.super_learning as module

    monkeypatch.setattr(module, "_STATE_PATH", tmp_path / "state.json")
    result = SuperLearningCoordinator().evaluate(
        _records(),
        signal_report={"verdict": "EDGE"},
        strategy_report={"weights": {"rfe": 0.95, "auto": 0.05}},
        cycle="c1",
    )

    assert result["action"] == "monitor_and_validate"
    assert result["gates"]["risk"] is False


def test_super_learning_enforces_learning_rate_change_limit(tmp_path, monkeypatch):
    import src.core.adaptive.super_learning as module

    monkeypatch.setattr(module, "_STATE_PATH", tmp_path / "state.json")
    result = SuperLearningCoordinator().evaluate(
        _records(),
        signal_report={"verdict": "EDGE"},
        lr_recommendation={"base_lr": 0.25},
        current_learning_rate=0.1,
        cycle="c1",
    )

    assert result["evidence"]["learning_rate_change"] == 1.5
    assert result["gates"]["risk"] is False


def test_super_learning_requires_complete_context_for_training_action(tmp_path, monkeypatch):
    import src.core.adaptive.super_learning as module

    monkeypatch.setattr(module, "_STATE_PATH", tmp_path / "state.json")
    result = SuperLearningCoordinator().evaluate(
        _records(),
        signal_report={"verdict": "EDGE"},
        strict_context=True,
        cycle="c1",
    )

    assert result["action"] == "monitor_and_validate"
    assert result["gates"]["context"] is False


def test_super_learning_auto_apply_requires_canary(tmp_path, monkeypatch):
    import src.core.adaptive.super_learning as module

    monkeypatch.setattr(module, "_STATE_PATH", tmp_path / "state.json")

    class Config:
        def get_dict(self, key, default=None):
            return {"enabled": True, "auto_apply": True} if key == "super_learning" else default

    result = SuperLearningCoordinator(Config()).evaluate(
        _records(),
        drift_report={"level": "stable"},
        signal_report={"verdict": "EDGE"},
        strategy_report={"weights": {"rfe": 0.5, "auto": 0.5}},
        lr_recommendation={"base_lr": 0.1},
        current_learning_rate=0.1,
        strict_context=True,
        cycle="c1",
    )

    assert result["action"] == "incremental_retrain"
    assert result["auto_apply_allowed"] is False
    assert result["guardrails"]["canary_passed"] is False


def test_super_learning_allows_guarded_incremental_learning(tmp_path, monkeypatch):
    import src.core.adaptive.super_learning as module

    monkeypatch.setattr(module, "_STATE_PATH", tmp_path / "state.json")
    result = SuperLearningCoordinator().evaluate(
        _records(),
        signal_report={"verdict": "EDGE_DETECTED"},
        drift_report={"level": "stable"},
        strategy_report={"weights": {"rfe": 0.6, "auto": 0.4}},
        cycle="c1",
    )

    assert result["action"] == "incremental_retrain"
    assert result["guardrails"]["requires_canary_validation"] is True
    assert result["guardrails"]["rollback_required"] is True


def test_super_learning_cooldown_blocks_duplicate_cycle(tmp_path, monkeypatch):
    import src.core.adaptive.super_learning as module

    monkeypatch.setattr(module, "_STATE_PATH", tmp_path / "state.json")
    coordinator = SuperLearningCoordinator()
    coordinator.evaluate(_records(), signal_report={"verdict": "EDGE"}, cycle="c1")
    result = coordinator.evaluate(_records(), signal_report={"verdict": "EDGE"}, cycle="c1")

    assert result["action"] == "monitor_and_validate"
    assert result["gates"]["cooldown"] is False
