"""三个生产任务模块（training / feedback / prediction）的入口 smoke。

目标不是覆盖率数字，而是给「任务入口 → 产物落盘 → 返回值」建立真实回归保护：
- 用 ``tmp_path`` 重定向日志目录，用假 DataFrame 走完整入口；
- 关键断言落在**产物内容**与**任务返回值**上（不是只断言不抛异常）；
- 同时覆盖失败返回路径（False + FAILED 记录），防止异常被静默吞掉。
"""

from __future__ import annotations

import json
import sys
import types

import pandas as pd
import pytest

POSITIONS = ["wan", "qian", "bai", "shi", "ge"]


def _history(n: int = 40, start: int = 2026001) -> pd.DataFrame:
    rows = {
        "period": [str(start + i) for i in range(n)],
        "date": [f"2026-01-{(i % 28) + 1:02d}" for i in range(n)],
    }
    for pos in POSITIONS:
        rows[pos] = [0] * n  # 固定 0：让 Top-1 回测可确定命中，避免强化轮循环
    return pd.DataFrame(rows)


def _features(history: pd.DataFrame) -> pd.DataFrame:
    frame = history.copy()
    frame["f_alpha"] = [float(i % 5) for i in range(len(frame))]
    frame["f_beta"] = [float((i * 3) % 7) for i in range(len(frame))]
    return frame


class _HistoryManager:
    def __init__(self) -> None:
        self.records: list[tuple] = []

    def add_task_record(self, *args, **kwargs) -> None:
        self.records.append(args)


class _BaseScheduler:
    workflow_enabled = False
    orchestrator = None

    def __init__(self) -> None:
        self.status_calls: list[tuple] = []
        self.history_manager = _HistoryManager()
        self.current_status: dict = {}
        self.alerts: list[tuple] = []

    def log_status(self, task, status, percent) -> None:
        self.status_calls.append((task, status, percent))

    def send_alert(self, *args, **kwargs) -> None:
        self.alerts.append(args)

    def save_current_status(self) -> None:
        return None


# ───────────────────────── training ─────────────────────────


@pytest.fixture()
def training_env(tmp_path, monkeypatch):
    import src.app.tasks.training as task
    import src.core.adaptive.super_learning as super_learning
    import src.core.data.collector as collector_mod
    import src.core.features.engineer as engineer_mod
    import src.core.features.feature_group_gate as group_gate
    import src.core.features.feature_version_manager as version_mgr
    import src.core.features.group_ablation as group_ablation
    import src.core.learning.experience_replay as replay
    import src.core.models.enhanced_predictor as predictor_mod
    import src.core.self_learn_guidance.guidance_bridge as guidance
    import src.core.self_learning as self_learning

    history = _history()
    features = _features(history)

    class _Collector:
        def __init__(self, *a, **k):
            pass

        def get_data_for_cycle(self):
            return history.copy()

    class _Engineer:
        def __init__(self, *a, **k):
            self.config = types.SimpleNamespace(get_enabled_features=lambda: ["g_test"])

        def extract_all_features(self, df, **kwargs):
            features.attrs["extract_kwargs"] = dict(kwargs)
            return features.copy()

    class _Predictor:
        def __init__(self, *a, **k):
            self.trained_period = None

        def load_models(self, *a, **k):
            return True

        def apply_weakness_diagnosis(self, *a, **k):
            return None

        def fit(self, df, cols, **kwargs):
            self.trained_period = int(df["period"].iloc[-1])
            return self

        def validate_candidate_model(self):
            return {"passed": True, "checks": {}}

        def save_models(self, *a, **k):
            return True

        def predict(self, *a, **k):
            return {pos: {"top_k": list(range(10))} for pos in POSITIONS}

    class _SelfLearning:
        warning_accuracy = 0.8

        def __init__(self, *a, **k):
            pass

        def decide_learning_action(self):
            return {"action": "full_retrain", "confidence": 0.1, "rationale": "smoke"}

        def diagnose_weaknesses(self):
            return {"status": "ok", "weak_positions": [], "weak_models": []}

    class _BudgetGuard:
        @classmethod
        def enter_cycle(cls):
            return None

        @classmethod
        def sample_point(cls, *_a, **_k):
            return None

    class _VersionManager:
        # 训练入口经 training_frame.build_training_frame 先读契约快照（2026-12-29
        # 起该路径必调 load_feature_version），桩必须同时给出读取侧与写入侧。
        def load_feature_version(self, version_id=None):
            return {"version_id": "v-smoke-000", "feature_cols": ["f_alpha", "f_beta"]}

        def save_feature_version(self, **kwargs):
            self.payload = kwargs
            return "v-smoke-001"

    recorded: dict = {}

    monkeypatch.setattr(task, "LOGS_DIR", tmp_path)
    # training.py 在模块顶层 `from ... import get_feature_version_manager`，
    # 只 patch 源模块属性无效；必须同时 patch 任务模块的绑定，否则真实管理器会把
    # 特征版本写进会话级隔离目录，并让后续契约测试读到脏版本。
    monkeypatch.setattr(task, "get_feature_version_manager", lambda: _VersionManager())
    monkeypatch.setattr(collector_mod, "PL5DataCollector", _Collector)
    monkeypatch.setattr(engineer_mod, "FeatureEngineer", _Engineer)
    monkeypatch.setattr(engineer_mod, "purge_ridealong_from_contract", lambda cols: (list(cols), []))
    monkeypatch.setattr(predictor_mod, "EnhancedPL5Predictor", _Predictor)
    monkeypatch.setattr(self_learning, "SelfLearningSystem", _SelfLearning)
    monkeypatch.setattr(
        version_mgr, "get_feature_version_manager", lambda: _VersionManager()
    )
    monkeypatch.setattr(group_ablation, "run_and_persist", lambda **k: {})
    monkeypatch.setattr(group_ablation, "run_and_persist_feature_level", lambda **k: {})
    monkeypatch.setattr(group_gate, "run_gate", lambda *a, **k: {"group_summary": {}, "n_groups": 0, "n_tests": 0})
    monkeypatch.setattr(group_gate, "save_state", lambda *a, **k: None)
    monkeypatch.setattr(guidance, "BudgetGuard", _BudgetGuard)
    monkeypatch.setattr(guidance, "apply_training_guidance", lambda mc: mc)
    monkeypatch.setattr(
        super_learning, "load_previous_super_learning_decision", lambda *a, **k: None
    )
    monkeypatch.setattr(
        replay,
        "record_training",
        lambda **kwargs: recorded.setdefault("training", kwargs),
    )

    class _Scheduler(_BaseScheduler):
        def __init__(self):
            super().__init__()
            self.saved_config = None

        def _get_best_feature_config(self, force_validate=False):
            return {"select_top": 10, "feature_selection_method": "rfe"}

        def _save_feature_config(self, cfg):
            self.saved_config = dict(cfg)

        def _load_or_run_hyperparams(self, df, cols):
            return {"n_estimators": 10}

        def _phase2_ab_autoeval(self):
            return None

        def _current_enabled_feature_groups(self):
            return ["g_test"]

    return _Scheduler(), history, features, recorded


def test_training_entry_writes_training_info(training_env):
    from src.app.tasks.training import run_train

    scheduler, history, features, recorded = training_env
    assert run_train(scheduler) is True

    # training_info.json 落在被重定向的 LOGS_DIR（tmp_path）
    import src.app.tasks.training as task

    info_path = task.LOGS_DIR / "training_info.json"
    assert info_path.exists()
    info = json.loads(info_path.read_text(encoding="utf-8"))
    assert info["training_status"] == "SUCCESS"
    assert info["latest_period"] == history["period"].iloc[-1]
    assert info["data_count"] == len(history)
    assert scheduler.saved_config["select_top"] == 10
    assert recorded["training"]["period_end"] == int(history["period"].iloc[-1])
    assert any(status == "完成" for _, status, _ in scheduler.status_calls)
    # 训练入口必须把推理期的特征装配约定传给特征工程（含契约开关）
    assert features.attrs["extract_kwargs"]["honor_contract"] is True


def test_training_entry_returns_false_on_empty_data(tmp_path, monkeypatch):
    import src.app.tasks.training as task
    import src.core.data.collector as collector_mod

    class _EmptyCollector:
        def __init__(self, *a, **k):
            pass

        def get_data_for_cycle(self):
            return None

    monkeypatch.setattr(task, "LOGS_DIR", tmp_path)
    monkeypatch.setattr(collector_mod, "PL5DataCollector", _EmptyCollector)

    scheduler = _BaseScheduler()
    assert task.run_train(scheduler) is False
    assert scheduler.history_manager.records
    assert scheduler.history_manager.records[-1][1] == "FAILED"
    assert any(status.startswith("失败") for _, status, _ in scheduler.status_calls)


# ───────────────────────── feedback ─────────────────────────


@pytest.fixture()
def feedback_env(tmp_path, monkeypatch):
    import scripts.phase2_ab_gate as phase2_gate
    import src.app.tasks.feedback as task
    import src.core.adaptive.orientation_head as orientation
    import src.core.adaptive.regime_router as regime
    import src.core.analysis.changepoint_ledger as changepoint
    import src.core.analysis.iid_breakout_monitor as iid_mod
    import src.core.analysis.structural_break_monitor as structural_mod
    import src.core.data.collector as collector_mod
    import src.core.evaluation.draw_process_monitor as dpm
    import src.core.evaluation.hypothesis_miner as hypothesis
    import src.core.evaluation.information_channel_audit as channel_audit
    import src.core.evaluation.walkforward_evaluator as walkforward
    import src.core.feedback_learning as feedback_mod
    import src.core.models.enhanced_predictor as predictor_mod
    import src.core.models.no_signal_gate as no_signal
    import src.core.self_learning as self_learning

    logs = tmp_path / "logs"
    logs.mkdir()
    history = _history()
    last_period = history["period"].iloc[-1]
    actual = {pos: int(history[pos].iloc[-1]) for pos in POSITIONS}
    pred_doc = {
        "next_period": last_period,
        "predictions": {
            pos: {"top_k": [actual[pos], (actual[pos] + 1) % 10], "model_top_k": {"m1": [actual[pos]]}}
            for pos in POSITIONS
        },
    }
    (logs / "final_prediction.json").write_text(
        json.dumps(pred_doc, ensure_ascii=False), encoding="utf-8"
    )

    class _Collector:
        def __init__(self, *a, **k):
            pass

        def load_processed_data(self):
            return history.copy()

    class _Predictor:
        def __init__(self, *a, **k):
            pass

        def load_models(self, *a, **k):
            return False

    class _WalkForward:
        def __init__(self, *a, **k):
            pass

        def run(self, **kwargs):
            return None

    class _SelfLearning:
        warning_accuracy = 0.8

        def __init__(self, *a, **k):
            self.records: list[tuple] = []

        def record_prediction_accuracy(self, *args, **kwargs):
            self.records.append((args, kwargs))

        def diagnose_weaknesses(self):
            return {"status": "ok", "weak_positions": [], "weak_models": []}

        def generate_structured_suggestions(self):
            return []

        def auto_apply_suggestions(self, **kwargs):
            return {"applied_count": 0, "skipped_count": 0}

        def _log_observation(self, rec):
            return None

    class _FeedbackAnalyzer:
        def update_prediction_history(self, *a, **k):
            return None

        def run_feedback_analysis(self):
            return {}

    class _IID:
        def monitor(self, **kwargs):
            return {}

    class _Structural:
        def __init__(self, *a, **k):
            pass

        def monitor(self):
            return {"ok": False, "error": "smoke"}

    monkeypatch.setattr(task, "LOGS_DIR", logs)
    monkeypatch.setattr(collector_mod, "PL5DataCollector", _Collector)
    monkeypatch.setattr(predictor_mod, "EnhancedPL5Predictor", _Predictor)
    monkeypatch.setattr(walkforward, "WalkForwardTopKEvaluator", _WalkForward)
    monkeypatch.setattr(self_learning, "SelfLearningSystem", _SelfLearning)
    monkeypatch.setattr(feedback_mod, "FeedbackAnalyzer", _FeedbackAnalyzer)
    monkeypatch.setattr(no_signal, "window_evidence", lambda **k: None)
    monkeypatch.setattr(channel_audit, "run_and_persist", lambda **k: {})
    monkeypatch.setattr(hypothesis, "run_cycle", lambda **k: {})
    monkeypatch.setattr(
        dpm, "run_and_persist", lambda **k: {"verdict": "OK", "advanced_periods": 0, "latest_period": 0}
    )
    monkeypatch.setattr(orientation, "is_enabled", lambda: False)
    monkeypatch.setattr(phase2_gate, "register", lambda: None)
    monkeypatch.setattr(iid_mod, "IIDBreakoutMonitor", _IID)
    monkeypatch.setattr(regime, "persist_regime", lambda *a, **k: {})
    monkeypatch.setattr(structural_mod, "StructuralBreakMonitor", _Structural)
    monkeypatch.setattr(changepoint, "update_changepoint_ledger", lambda *a, **k: {"ok": False})

    class _Scheduler(_BaseScheduler):
        def _emit_period_review(self, *a, **k):
            return None

        def _consult_feature_experiment_verdict(self):
            return None

    scheduler = _Scheduler()
    scheduler.sl_instances = []
    return scheduler, logs, last_period, actual, self_learning


def test_feedback_entry_writes_verified_predictions(feedback_env, monkeypatch):
    from src.app.tasks.feedback import run_feedback_learning

    scheduler, logs, last_period, actual, self_learning_mod = feedback_env
    created = []
    orig_init = self_learning_mod.SelfLearningSystem

    class _TrackingSL(orig_init):
        def __init__(self, *a, **k):
            super().__init__(*a, **k)
            created.append(self)

    monkeypatch.setattr(self_learning_mod, "SelfLearningSystem", _TrackingSL)

    assert run_feedback_learning(scheduler) is True

    verified = json.loads((logs / "verified_predictions.json").read_text(encoding="utf-8"))
    assert len(verified) == 1
    assert verified[0]["period"] == last_period
    assert all(verified[0]["hits"][pos] == 1.0 for pos in POSITIONS)
    assert created and created[-1].records, "命中率未写入自学习系统"
    assert scheduler.history_manager.records[-1][1] == "SUCCESS"


def test_feedback_entry_deduplicates_same_period(feedback_env):
    from src.app.tasks.feedback import run_feedback_learning

    scheduler, logs, last_period, _actual, _sl = feedback_env
    assert run_feedback_learning(scheduler) is True
    assert run_feedback_learning(scheduler) is True
    verified = json.loads((logs / "verified_predictions.json").read_text(encoding="utf-8"))
    assert [v["period"] for v in verified] == [last_period]


def test_feedback_entry_skips_without_prediction_file(tmp_path, monkeypatch):
    import src.app.tasks.feedback as task

    logs = tmp_path / "logs"
    logs.mkdir()
    monkeypatch.setattr(task, "LOGS_DIR", logs)
    scheduler = _BaseScheduler()
    assert task.run_feedback_learning(scheduler) is True
    assert not (logs / "verified_predictions.json").exists()


# ───────────────────────── prediction ─────────────────────────


@pytest.fixture()
def prediction_env(tmp_path, monkeypatch):
    import src.app.tasks.prediction as task
    import src.core.adaptive.orientation_head as orientation
    import src.core.data.collector as collector_mod
    import src.core.features.engineer as engineer_mod
    import src.core.learning.experience_replay as replay
    import src.core.models.calibration_matrix as calibration

    logs = tmp_path / "logs"
    logs.mkdir()
    history = _history()
    features = _features(history)

    class _Collector:
        def __init__(self, *a, **k):
            pass

        def load_processed_data(self):
            return history.copy()

    class _Engineer:
        def __init__(self, *a, **k):
            self.config = types.SimpleNamespace(get_enabled_features=lambda: [])

        def extract_all_features(self, df, **kwargs):
            features.attrs["extract_kwargs"] = dict(kwargs)
            return features.copy()

    class _Predictor:
        contract_failure = False

        def __init__(self, *a, **k):
            self.calls = []

        def predict(self, test_features, recent, **kwargs):
            self.calls.append(kwargs)
            return {
                pos: {
                    "top_k": list(range(8)),
                    "probabilities": [0.125] * 8,
                    "fused_probs": [0.1] * 10,
                    "uncertainty": 0.5,
                    "model_top_k": {"m1": list(range(3))},
                }
                for pos in POSITIONS
            }

    class _Scheduler(_BaseScheduler):
        _selected_strategy_name = None
        _selected_strategy_config = None
        _enhancement_cfg = {"uncertainty_decomposition": {"enabled": False}}
        config = {"prediction_enhancements": {}}

        def _load_all_verification_results(self):
            return {}

        def _calculate_verification_consistency(self, results):
            return {"overall": 0.5, "positions": {}}

        def _assess_freshness(self, data):
            return "FRESH"

        def _get_prediction_feature_setup(self):
            return {
                "select_top": None,
                "feature_selection_method": "rfe",
                "feature_cols": [],
                "use_version": False,
            }

        def _resolve_selected_strategy_config(self):
            return None

        def _ensure_model_ready(self, features, feature_cols, task_label=""):
            self.predictor = _Predictor()
            return self.predictor, list(feature_cols)

        def _apply_selected_strategy_to_predictor(self, predictor):
            return None

        def _run_window_winners_fusion_shadow(self, *args, **kwargs):
            return None

    archive_mod = types.ModuleType("scripts.prediction_archive")
    archive_calls: list[dict] = []
    archive_mod.archive_prediction_if_absent = lambda **kw: archive_calls.append(kw) or {"action": "archived"}
    archive_mod.save_prediction = lambda **kw: archive_calls.append(kw)
    monkeypatch.setitem(sys.modules, "scripts.prediction_archive", archive_mod)
    monkeypatch.setattr(task, "LOGS_DIR", logs)
    monkeypatch.setattr(task, "compute_next_period", lambda last, date: 2026041)
    monkeypatch.setattr(collector_mod, "PL5DataCollector", _Collector)
    monkeypatch.setattr(engineer_mod, "FeatureEngineer", _Engineer)
    monkeypatch.setattr(orientation, "is_enabled", lambda: False)
    monkeypatch.setattr(calibration, "load_default", lambda: None)
    monkeypatch.setattr(replay, "record_prediction_with_retry", lambda **kw: (True, {}))
    return _Scheduler(), logs, history, features, archive_calls


def test_prediction_entry_writes_final_prediction(prediction_env):
    import src.app.tasks.prediction as task

    scheduler, logs, history, features, archive_calls = prediction_env
    assert task.run_final_prediction(scheduler) is True

    doc = json.loads((logs / "final_prediction.json").read_text(encoding="utf-8"))
    assert doc["latest_period"] == int(history["period"].iloc[-1])
    assert doc["next_period"] == 2026041
    assert set(doc["predictions"]) == set(POSITIONS)
    assert features.attrs["extract_kwargs"]["honor_contract"] is True
    assert archive_calls and archive_calls[0]["period"] == 2026041
    assert scheduler.history_manager.records[-1][1] == "SUCCESS"
    assert scheduler.predictor.calls[0]["feature_names"] == ["f_alpha", "f_beta"]


def test_prediction_entry_returns_false_on_empty_data(tmp_path, monkeypatch):
    import src.app.tasks.prediction as task
    import src.core.data.collector as collector_mod

    class _EmptyCollector:
        def __init__(self, *a, **k):
            pass

        def load_processed_data(self):
            return None

    class _Scheduler(_BaseScheduler):
        def _load_all_verification_results(self):
            return {}

        def _calculate_verification_consistency(self, results):
            return {"overall": 0.5, "positions": {}}

    monkeypatch.setattr(task, "LOGS_DIR", tmp_path)
    monkeypatch.setattr(collector_mod, "PL5DataCollector", _EmptyCollector)

    scheduler = _Scheduler()
    assert task.run_final_prediction(scheduler) is False
    assert scheduler.history_manager.records[-1][1] == "FAILED"
    assert any(status.startswith("失败") for _, status, _ in scheduler.status_calls)
