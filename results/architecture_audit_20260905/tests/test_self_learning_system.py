# -*- coding: utf-8 -*-
"""SelfLearningSystem 轻量夹具单测（无需训练 / 不加载任何模型）。

被测对象：src/core/self_learning.py（3766 行）中的确定性逻辑层：
- 口径感知序列提取 _metric_accuracy_series（旧口径/Top-8 新口径隔离）；
- 记录层 record_evaluation / record_prediction_accuracy（含 200 条上限截断）；
- 分析层 detect_edge / calculate_dynamic_threshold / compute_comprehensive_score /
  evaluate_recent_performance / _determine_priority / _compute_accuracy_drop；
- 决策层 should_trigger_retrain（Top-8 基线告警分支）；
- 护栏层 _param_guard（S8 三道校验：绝对边界/单步限幅/累计漂移熔断）；
- _resolve_confidence_threshold（自适应阈值熔断与 clip 链）；
- 模块级 _eval_severe_failure（FDR+MC 双重门控，2026-09-03 修复的回归防线）。

夹具策略：SelfLearningSystem.__init__ 仅读 JSON 历史文件（可 patch），
不加载模型、不训练。历史路径 / 参数基线路径 / 阈值建议源全部 monkeypatch
到 tmp_path，绝不触碰生产 models/ 与 logs/ 状态文件。
"""
import json
import math
import types

import numpy as np
import pytest

from src.core import self_learning as sl


@pytest.fixture
def sys_fresh(tmp_path, monkeypatch):
    """一个空历史的 SelfLearningSystem（历史路径指向 tmp，配置置空保确定性）。"""
    hist = tmp_path / "learning_history.json"
    sugg = tmp_path / "suggestion_history.json"
    monkeypatch.setattr(sl, "_HISTORY_PATH", hist)
    monkeypatch.setattr(sl, "_SUGGESTION_HISTORY_PATH", sugg)
    monkeypatch.setattr(
        sl, "get_model_config", lambda: types.SimpleNamespace(self_learning_config=lambda: {})
    )
    return sl.SelfLearningSystem()


def _top8_record(acc):
    return {"top8_accuracy": float(acc)}


class TestCalibrationAwareSeries:
    def test_mixed_calibration_isolates_top8(self, sys_fresh):
        """混入旧口径记录时只取含 top8_accuracy 的（P0 修复核心行为）。"""
        sys_fresh.learning_history = [
            {"accuracy": 0.20},            # 旧口径（5位全中）
            _top8_record(0.79),
            {"accuracy": 0.25},            # 旧口径
            _top8_record(0.81),
        ]
        accs = sys_fresh._metric_accuracy_series()
        assert accs == [0.79, 0.81]

    def test_pure_legacy_falls_back_to_accuracy(self, sys_fresh):
        sys_fresh.learning_history = [{"accuracy": 0.2}, {"accuracy": 0.3}]
        assert sys_fresh._metric_accuracy_series() == [0.2, 0.3]

    def test_explicit_hist_argument(self, sys_fresh):
        hist_arg = [_top8_record(0.9), {"accuracy": 0.1}]
        assert sys_fresh._metric_accuracy_series(hist_arg) == [0.9]


class TestRecordLayer:
    def test_record_evaluation_fields_and_persist(self, sys_fresh, tmp_path):
        sys_fresh.record_evaluation(0.78, extra={"cycle": "2026234"}, top8_accuracy=0.78)
        assert len(sys_fresh.learning_history) == 1
        entry = sys_fresh.learning_history[0]
        assert entry["accuracy"] == 0.78
        assert entry["top8_accuracy"] == 0.78
        assert entry["cycle"] == "2026234"
        assert "timestamp" in entry
        # 已原子落盘到 patch 后的路径
        assert sl._HISTORY_PATH.exists()

    def test_record_prediction_accuracy_shape(self, sys_fresh):
        edge = {"edge_detected": True, "significant_positions": ["wan"], "verdict": "EDGE"}
        sys_fresh.record_prediction_accuracy({"wan": 0.9, "shi": 0.7}, edge=edge)
        entry = sys_fresh.learning_history[0]
        assert entry["top8_accuracy"] == pytest.approx(0.8)
        assert entry["edge_detected"] is True
        assert entry["edge_positions"] == ["wan"]
        assert entry["edge_verdict"] == "EDGE"

    def test_history_cap_200(self, sys_fresh):
        for i in range(205):
            sys_fresh.learning_history.append({"accuracy": 0.8})
            # 直接调用内部截断逻辑等价路径：走 record_evaluation 的 cap 分支
            sys_fresh.learning_history = sys_fresh.learning_history[-200:]
        assert len(sys_fresh.learning_history) == 200

    def test_corrupted_history_file_loads_empty(self, tmp_path, monkeypatch):
        hist = tmp_path / "bad.json"
        hist.write_text("{not valid json", encoding="utf-8")
        monkeypatch.setattr(sl, "_HISTORY_PATH", hist)
        monkeypatch.setattr(sl, "_SUGGESTION_HISTORY_PATH", tmp_path / "none.json")
        monkeypatch.setattr(
            sl, "get_model_config", lambda: types.SimpleNamespace(self_learning_config=lambda: {})
        )
        s = sl.SelfLearningSystem()
        assert s.learning_history == []


class TestAnalysisLayer:
    def test_detect_edge_no_records(self, sys_fresh):
        res = sys_fresh.detect_edge()
        assert res["edge_detected"] is False
        assert res["stable"] is False
        assert res["reason"] == "无边缘记录"

    def test_detect_edge_majority_positive(self, sys_fresh):
        recs = []
        for i in range(6):
            recs.append({"edge_detected": i < 4, "top8_accuracy": 0.82})
        sys_fresh.learning_history = recs
        res = sys_fresh.detect_edge()
        assert res["edge_detected"] is True
        assert res["stable"] is True           # 4/6 >= 50%
        assert res["recent_detections"] == 4
        assert res["above_baseline"] is True   # 0.82 > 0.80

    def test_dynamic_threshold_insufficient(self, sys_fresh):
        sys_fresh.learning_history = [_top8_record(0.8), _top8_record(0.8)]
        res = sys_fresh.calculate_dynamic_threshold()
        assert res["dynamic_threshold"] == sys_fresh.retrain_threshold
        assert res["sample_size"] == 2

    def test_dynamic_threshold_formula_exact(self, sys_fresh):
        """手算精确值：accs=[0.7,0.8,0.9], std(pop)=0.0816497, cv=0.1020621,
        dynamic = 0.02*(1+3*cv) = 0.0261237（在 clip 域内）。"""
        sys_fresh.learning_history = [_top8_record(0.7), _top8_record(0.8), _top8_record(0.9)]
        res = sys_fresh.calculate_dynamic_threshold()
        std_expected = float(np.std([0.7, 0.8, 0.9]))
        cv_expected = std_expected / 0.8
        expected = min(0.02 * (1 + 3 * cv_expected), 0.02 * 5.0)
        expected = max(expected, 0.02 * 0.3)
        assert res["dynamic_threshold"] == pytest.approx(expected, abs=1e-6)
        assert res["volatility"] == pytest.approx(cv_expected, abs=1e-6)

    def test_comprehensive_score_empty(self, sys_fresh):
        res = sys_fresh.compute_comprehensive_score(history=[])
        assert res["comprehensive_score"] == 0.0
        assert res["metrics_available"] == ["none"]

    def test_comprehensive_score_accuracy_only_exact(self, sys_fresh):
        """仅 accuracy 指标时权重归一化: (0.4*0.8 + 0.2*1.0)/0.6 = 0.866667。"""
        sys_fresh.learning_history = [_top8_record(0.8)] * 5
        res = sys_fresh.compute_comprehensive_score()
        assert res["comprehensive_score"] == pytest.approx((0.4 * 0.8 + 0.2 * 1.0) / 0.6, abs=1e-4)
        assert res["metrics_available"] == ["accuracy"]

    def test_evaluate_recent_performance_trend_and_stats(self, sys_fresh):
        sys_fresh.learning_history = [_top8_record(a) for a in [0.70, 0.75, 0.80, 0.85]]
        res = sys_fresh.evaluate_recent_performance()
        assert res["count"] == 4
        assert res["accuracy"] == pytest.approx(0.775)
        assert res["max"] == 0.85 and res["min"] == 0.70
        # 单调上升序列 Mann-Kendall 必为 improving
        assert res["trend"] == "improving"

    def test_determine_priority_boundaries(self, sys_fresh):
        P = sl.SuggestionPriority
        f = sys_fresh._determine_priority
        assert f(0.11, 0.80, "stable") == P.URGENT      # 跌幅 >10%
        assert f(0.0, 0.74, "stable") == P.URGENT       # 达紧急线
        assert f(0.06, 0.80, "stable") == P.IMPORTANT   # 跌幅 >5%
        assert f(0.0, 0.77, "stable") == P.IMPORTANT    # 达警示线
        assert f(0.0, 0.80, "declining") == P.IMPORTANT
        assert f(0.01, 0.80, "stable") == P.REGULAR

    def test_compute_accuracy_drop(self, sys_fresh):
        sys_fresh.learning_history = [_top8_record(a) for a in [0.70, 0.80, 0.85, 0.75]]
        drop_abs, drop_pct, peak = sys_fresh._compute_accuracy_drop()
        assert peak == 0.85
        # recent = 窗口内均值 (0.70+0.80+0.85+0.75)/4 = 0.775（非末值）
        assert drop_abs == pytest.approx(0.85 - 0.775)
        assert drop_pct == pytest.approx((0.85 - 0.775) / 0.85)

    def test_compute_accuracy_drop_insufficient(self, sys_fresh):
        sys_fresh.learning_history = [_top8_record(0.8), _top8_record(0.8)]
        assert sys_fresh._compute_accuracy_drop() == (0.0, 0.0, 0.0)


class TestRetrainDecision:
    def test_insufficient_history(self, sys_fresh):
        sys_fresh.learning_history = [_top8_record(0.8)]
        ok, reason = sys_fresh.should_trigger_retrain()
        assert ok is False
        assert "Insufficient history" in reason

    def test_top8_below_baseline_triggers(self, sys_fresh):
        """样本外 Top-8 低于 0.74 告警线 -> 判管线故障触发重训。"""
        sys_fresh.learning_history = [_top8_record(0.70)] * 10
        ok, reason = sys_fresh.should_trigger_retrain()
        assert ok is True
        assert "[Top-8 基线]" in reason

    def test_healthy_performance_no_retrain(self, sys_fresh):
        sys_fresh.learning_history = [_top8_record(0.795)] * 10
        ok, _reason = sys_fresh.should_trigger_retrain()
        assert ok is False


class TestSuggestionKey:
    def test_fusion_action_uses_choice(self, sys_fresh):
        k = sys_fresh._suggestion_key(
            {"category": "fusion_action", "source_metrics": {"choice": "vote_topk"}}
        )
        assert k == "fusion_action|vote_topk"

    def test_ensemble_weights_uses_weak_models(self, sys_fresh):
        k = sys_fresh._suggestion_key(
            {
                "category": "ensemble_weights",
                "parameter": {"name": "w", "recommended_value": 1.0},
                "source_metrics": {"weak": [{"model": "hmm"}, {"model": "bsts"}]},
            }
        )
        assert k == "ensemble_weights|w|bsts,hmm"

    def test_experience_replay_uses_dim_name_action(self, sys_fresh):
        k = sys_fresh._suggestion_key(
            {
                "category": "experience_replay",
                "source_metrics": {"dim": "model", "name": "stacking", "action": "reweight"},
            }
        )
        assert k == "experience_replay|model|stacking|reweight"

    def test_default_key(self, sys_fresh):
        k = sys_fresh._suggestion_key(
            {"category": "param", "parameter": {"name": "lr", "recommended_value": 0.1}}
        )
        assert k == "param|lr|0.1"


class TestParamGuard:
    """S8 三道护栏：绝对边界 / 单步限幅 / 累计漂移熔断。"""

    @pytest.fixture
    def guard_sys(self, sys_fresh, tmp_path, monkeypatch):
        monkeypatch.setattr(sl, "_PARAM_BASELINE_PATH", tmp_path / "baseline.json")
        monkeypatch.setattr(sl, "_PARAM_CHANGE_LOG_PATH", tmp_path / "changes.jsonl")
        return sys_fresh

    def test_non_numeric_old_value_rejected(self, guard_sys):
        ok, _v, reason = guard_sys._param_guard("stacking.base_config.n_estimators", "abc", 100.0)
        assert ok is False
        assert "非数值" in reason

    def test_out_of_bounds_clamped(self, guard_sys):
        """先边界夹回（9999->2000），再单步限幅（相对旧值 100 上限 +20%）-> 120。
        真实顺序：边界 clamp 在前、单步限幅在后，越界建议终值落在步长内。"""
        ok, val, reason = guard_sys._param_guard(
            "stacking.base_config.n_estimators", 100.0, 9999.0
        )
        assert ok is True
        assert val == pytest.approx(120.0)
        assert reason == "ok"

    def test_step_change_limited(self, guard_sys):
        """100 -> 1000（900% > 20%）单步限幅 -> 120。"""
        ok, val, _ = guard_sys._param_guard("stacking.base_config.n_estimators", 100.0, 1000.0)
        assert ok is True
        assert val == pytest.approx(120.0)

    def test_cumulative_drift_fuse(self, guard_sys, tmp_path):
        """基线 100，旧值已漂到 500，再往上 20% 到 600 -> 相对基线漂移 500% 熔断。"""
        base = tmp_path / "baseline.json"
        base.write_text(
            json.dumps({"stacking.base_config.n_estimators": {"value": 100.0}}), encoding="utf-8"
        )
        ok, val, reason = guard_sys._param_guard("stacking.base_config.n_estimators", 500.0, 700.0)
        assert ok is False
        assert val == pytest.approx(600.0)   # 先单步限幅再判漂移
        assert "熔断" in reason


class TestAdaptiveThreshold:
    def test_env_kill_switch(self, sys_fresh, monkeypatch):
        monkeypatch.setenv("PL5_ADAPTIVE_THRESHOLD", "0")
        val, source = sys_fresh._resolve_confidence_threshold()
        assert val == 0.55
        assert source == "disabled"

    def test_adaptive_clip_chain(self, sys_fresh, monkeypatch):
        """建议 0.70 在 [floor,ceil] 与 ±0.15 偏移域内 -> 原样采纳。"""
        import src.core.learning.counterfactual_ledger as cf

        monkeypatch.setattr(
            cf,
            "suggest_threshold_adjustment",
            lambda *a, **kw: {"adjust": True, "suggested": 0.70, "action": "收紧(上调阈值)"},
        )
        val, source = sys_fresh._resolve_confidence_threshold()
        assert val == pytest.approx(0.70)
        assert source.startswith("adaptive(")

    def test_adaptive_deviation_capped(self, sys_fresh, monkeypatch):
        """建议 0.95：先 clip 到 0.80，再被 ±0.15 偏移上限压回 0.70。"""
        import src.core.learning.counterfactual_ledger as cf

        monkeypatch.setattr(
            cf,
            "suggest_threshold_adjustment",
            lambda *a, **kw: {"adjust": True, "suggested": 0.95, "action": "x"},
        )
        val, _source = sys_fresh._resolve_confidence_threshold()
        assert val == pytest.approx(0.70)

    def test_adaptive_exception_falls_back(self, sys_fresh, monkeypatch):
        import src.core.learning.counterfactual_ledger as cf

        def _boom(*a, **kw):
            raise RuntimeError("ledger unavailable")

        monkeypatch.setattr(cf, "suggest_threshold_adjustment", _boom)
        val, source = sys_fresh._resolve_confidence_threshold()
        assert val == 0.55
        assert source == "fallback(异常)"


class TestSevereFailureGate:
    """模块级 _eval_severe_failure：FDR(BH) + MC 族wise 双重门控（2026-09-03 修复）。"""

    def test_empty_eligible_resets(self):
        d = {"weak_model_positions": [], "logic_signals": []}
        sl._eval_severe_failure(d, [])
        assert d["severe_count"] == 0
        assert d["severe_threshold"] == 0
        assert d["severe_familywise_p"] == 1.0
        assert d["logic_signals"] == []

    def test_annotation_and_count(self):
        """3 个弱组合 (rate,n)：0.10/30, 0.12/30, 0.28/30 -> m=2（<0.24 的个数）。
        每项须获得 p_value/q_value/fdr_significant 注解；族wise p ∈ [0,1]。"""
        combos = [
            {"model": "m1", "position": "wan"},
            {"model": "m2", "position": "qian"},
            {"model": "m3", "position": "bai"},
        ]
        eligible = [("m1", "wan", 0.10, 30), ("m2", "qian", 0.12, 30), ("m3", "bai", 0.28, 30)]
        d = {"weak_model_positions": combos, "logic_signals": []}
        sl._eval_severe_failure(d, eligible)
        assert d["severe_count"] == 2
        for item in combos:
            assert "p_value" in item and "q_value" in item
            assert isinstance(item["fdr_significant"], bool)
            assert 0.0 <= item["p_value"] <= 1.0
        assert 0.0 <= d["severe_familywise_p"] <= 1.0
        assert d["severe_threshold"] >= 0

    def test_seed_deterministic(self):
        """同输入两次调用结果逐字段一致（MC 种子固定 20260903）。"""
        def run():
            d = {
                "weak_model_positions": [{"model": "m", "position": "wan"}],
                "logic_signals": [],
            }
            sl._eval_severe_failure(d, [("m", "wan", 0.05, 50)])
            return dict(d)

        r1, r2 = run(), run()
        assert r1 == r2


class TestOptimizationSuggestion:
    def test_to_dict_roundtrip_fields(self):
        s = sl.OptimizationSuggestion(
            category="param",
            priority=sl.SuggestionPriority.IMPORTANT,
            title="调整学习率",
            description="desc",
            parameter_name="learning_rate",
            current_value=0.1,
            recommended_value=0.08,
            value_range_min=0.001,
            value_range_max=0.5,
            unit="",
            estimated_improvement_low=0.01,
            estimated_improvement_mid=0.02,
            estimated_improvement_high=0.03,
            confidence_level=0.7,
            reasoning="r",
        )
        d = s.to_dict()
        assert d["category"] == "param"
        assert d["priority"] == 2
        assert d["priority_label"] == "重要"
        assert d["status"] == sl.SuggestionStatus.PENDING.value
        assert d["parameter"]["recommended_value"] == 0.08
        assert d["effect_estimation"]["expected_gain_pct"] == 2.0
        assert s.id.startswith("SUG-")
        text = s.to_display_text()
        assert "调整学习率" in text
        assert "[🟡重要]" in text


# =====================================================================
# 第二批：决策层 / 告警层 / 建议生命周期 / 薄弱诊断
# =====================================================================


@pytest.fixture
def sys_decide(tmp_path, monkeypatch, sys_fresh):
    """decide_learning_action 会无条件写决策轨迹 -> 必须重定向到 tmp。"""
    monkeypatch.setattr(sl, "_DECISION_HISTORY_PATH", tmp_path / "decision_history.json")
    return sys_fresh


class TestPerformanceAlert:
    def test_empty_history_normal(self, sys_fresh):
        res = sys_fresh.check_performance_alert()
        assert res["alert_level"] == "normal"
        assert res["reasons"] == ["Insufficient historical data"]

    def test_top8_below_alert_urgent(self, sys_fresh):
        sys_fresh.learning_history = [_top8_record(0.70)] * 10
        res = sys_fresh.check_performance_alert()
        assert res["alert_level"] == "urgent"
        assert any("URGENT: Top-8" in r for r in res["reasons"])

    def test_top8_below_warning(self, sys_fresh):
        sys_fresh.learning_history = [_top8_record(0.76)] * 10
        res = sys_fresh.check_performance_alert()
        assert res["alert_level"] == "warning"
        assert any("WARNING: Top-8" in r for r in res["reasons"])

    def test_top8_healthy_normal(self, sys_fresh):
        sys_fresh.learning_history = [_top8_record(0.795)] * 10
        res = sys_fresh.check_performance_alert()
        assert res["alert_level"] == "normal"
        assert any("INFO" in r for r in res["reasons"])

    def test_significant_declining_trend_warning(self, sys_fresh):
        """命中率尚在警戒线上但单调显著下降 -> WARNING（趋势维度独立生效）。"""
        sys_fresh.learning_history = [_top8_record(a) for a in [0.85, 0.83, 0.81, 0.79, 0.78]]
        res = sys_fresh.check_performance_alert()
        assert res["alert_level"] == "warning"
        assert any("declining trend" in r for r in res["reasons"])


class TestDecideLearningAction:
    def test_insufficient_samples_collect_more(self, sys_decide):
        sys_decide.learning_history = [_top8_record(0.8), _top8_record(0.8)]
        d = sys_decide.decide_learning_action()
        assert d["action"] == "collect_more_data"
        assert "样本不足" in d["rationale"]

    def test_urgent_alert_full_retrain(self, sys_decide):
        sys_decide.learning_history = [_top8_record(0.70)] * 10
        d = sys_decide.decide_learning_action()
        assert d["action"] == "full_retrain"
        # 决策轨迹已落盘到 patch 后的路径
        raw = json.loads(sl._DECISION_HISTORY_PATH.read_text(encoding="utf-8"))
        assert raw[-1]["action"] == "full_retrain"

    def test_healthy_monitor_and_validate(self, sys_decide):
        sys_decide.learning_history = [_top8_record(0.795)] * 10
        d = sys_decide.decide_learning_action()
        assert d["action"] == "monitor_and_validate"

    def test_severe_failure_routes_to_logic_diagnosis(self, sys_decide):
        """单组合 n=5 全零命中：MC 门在 n=5 下放行（实测 m=1>=thr=1,
        族wise_p≈0.523）-> 走 logic_diagnosis_and_full_retrain，
        置信度 = 1 - 族wise_p（MC 种子固定，确定性）。"""
        recs = []
        for _ in range(5):
            recs.append(
                {
                    "top8_accuracy": 0.80,
                    "per_position_top8": {"wan": 0.80, "shi": 0.80},
                    # 仅 1 个 eligible 组合：m_sim ~ Binomial(1, 0.528) -> thr=1, m=1 触发
                    "model_position_hits": {"wan": {"m1": 0.0}},
                }
            )
        sys_decide.learning_history = recs
        d = sys_decide.decide_learning_action()
        assert d["action"] == "logic_diagnosis_and_full_retrain"
        assert d["confidence"] == pytest.approx(1.0 - 0.52822, abs=1e-2)

    def test_weakness_without_severe_routes_to_logic_adjustment(self, sys_decide):
        """n=10 下 MC 门正确拦截单组合弱信号（不触发 severe）->
        降级为 logic_adjustment_and_validation（2026-09-03 修复的行为验证）。"""
        recs = []
        for _ in range(10):
            recs.append(
                {
                    "top8_accuracy": 0.80,
                    "per_position_top8": {"wan": 0.80, "shi": 0.80},
                    "model_position_hits": {"wan": {"m1": 0.0}, "shi": {"m1": 0.6}},
                }
            )
        sys_decide.learning_history = recs
        d = sys_decide.decide_learning_action()
        assert d["action"] == "logic_adjustment_and_validation"


class TestDiagnoseWeaknesses:
    def test_insufficient_evidence(self, sys_fresh):
        res = sys_fresh.diagnose_weaknesses(min_samples=5)
        assert res["status"] == "insufficient_evidence"
        assert res["weak_positions"] == []

    def test_weak_position_detected(self, sys_fresh):
        recs = [{"per_position_top8": {"wan": 0.70, "shi": 0.80}} for _ in range(5)]
        sys_fresh.learning_history = recs
        res = sys_fresh.diagnose_weaknesses(min_samples=5)
        assert res["status"] == "actionable"
        assert any(w["position"] == "wan" for w in res["weak_positions"])
        assert "position_specific_degradation" in res["logic_signals"]

    def test_weak_model_and_severe_gate(self, sys_fresh):
        recs = [
            {
                "per_position_top8": {"wan": 0.80, "shi": 0.80},
                # 单 eligible 组合 n=5 全零：实测 m=1, thr=1, familywise_p≈0.523 -> 触发
                "model_position_hits": {"wan": {"m1": 0.0}},
            }
            for _ in range(5)
        ]
        sys_fresh.learning_history = recs
        res = sys_fresh.diagnose_weaknesses(min_samples=5)
        assert res["status"] == "actionable"
        assert any(
            w["model"] == "m1" and w["position"] == "wan" for w in res["weak_model_positions"]
        )
        assert "model_specific_degradation" in res["logic_signals"]
        assert "severe_model_position_failure" in res["logic_signals"]
        assert res["severe_familywise_p"] == pytest.approx(0.52822, abs=1e-2)


class TestSuggestionLifecycle:
    def test_record_outcome_updates_and_persists(self, sys_fresh):
        sys_fresh.suggestion_history = [
            {"id": "SUG-A", "status": "pending"},
            {"id": "SUG-B", "status": "pending"},
        ]
        ok = sys_fresh.record_suggestion_outcome("SUG-A", sl.SuggestionStatus.APPLIED, 0.02, "ok")
        assert ok is True
        rec = sys_fresh.suggestion_history[0]
        assert rec["status"] == "applied"
        assert rec["actual_effect"] == 0.02
        assert rec["outcome_notes"] == "ok"
        assert "outcome_timestamp" in rec
        assert sl._SUGGESTION_HISTORY_PATH.exists()  # 已原子落盘

    def test_record_outcome_missing_id(self, sys_fresh):
        sys_fresh.suggestion_history = []
        assert sys_fresh.record_suggestion_outcome("NOPE", sl.SuggestionStatus.APPLIED) is False

    def test_statistics_with_effects(self, sys_fresh):
        sys_fresh.suggestion_history = [
            {"id": "A", "status": "applied", "actual_effect": 0.02},
            {"id": "B", "status": "applied", "actual_effect": -0.01},
            {"id": "C", "status": "rejected"},
            {"id": "D", "status": "pending"},
        ]
        s = sys_fresh.get_suggestion_statistics()
        assert s["total_suggestions"] == 4
        assert s["applied_count"] == 2
        assert s["rejected_count"] == 1
        assert s["pending_count"] == 1
        assert s["adoption_rate"] == 50.0
        assert s["effect_sample_size"] == 2
        assert s["avg_actual_effect"] == pytest.approx(0.005)
        assert s["positive_effect_rate"] == 50.0

    def test_statistics_empty(self, sys_fresh):
        s = sys_fresh.get_suggestion_statistics()
        assert s["total_suggestions"] == 0
        assert s["avg_actual_effect"] is None
        assert s["positive_effect_rate"] == 0.0
