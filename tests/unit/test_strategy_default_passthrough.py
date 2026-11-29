"""【2026-11-07 学习贯通·客户令】default 等价策略不注入，放行动态学习权重。

根因（logs/fusion_weight_arbitration_2026-11-07.jsonl 台账实证）：
深度策略优化在跨窗口 margin=0.0（策略并列）时产出 fused 权重与
define_strategies()["default"] 逐位全等；该配置经
_apply_selected_strategy_to_predictor 注入后以 strategy_override 抢占
_resolve_fusion_weights 的 dynamic 分支（enhanced_predictor.py :4318-4324），
令 regret/experience_replay 对 self.weights 的改写在融合读点被静默丢弃
（单次最终预测丢弃 4926 条 mutation，regret Δ_L∞=0.0573）。

修复：_compute_selected_strategy_config 在权重与 default 全等时返回 (None, True)
（fused 分支与单一策略分支都覆盖）；环境变量 PL5_DEFAULT_STRATEGY_PASSTHROUGH=0
恢复旧行为（D5 可回退）。

测试纪律：全程 tmp_path + monkeypatch，绝不触碰生产 logs/（O-8 零写入）。
"""
from __future__ import annotations

import json

import pytest

import src.app.auto_scheduler_v8 as sched
from src.core.strategy_evaluator import StrategyEvaluator


def _default_weights() -> dict:
    """以 define_strategies()['default'] 为单一真源构造等价权重。"""
    return dict(StrategyEvaluator().define_strategies()["default"]["model_weights"])


def _write_ds(tmp_path, *, best="default", robust=True, margin_robust=True,
              n_windows=3, margin=0.0, fused=None):
    """在 tmp_path 写一份 deep_strategy_optimization.json。"""
    ds = {
        "optimization_time": "2026-11-07T02:16:00",
        "best_strategy": best,
        "best_score": 0.8,
        "selection_basis": "cross_window_consensus",
        "robust": robust,
        "margin_robust": margin_robust,
        "cross_window_analysis": {"n_windows": n_windows, "margin": margin, "eps": 0.005},
    }
    if fused is not None:
        ds["fused_strategy"] = fused
    (tmp_path / "deep_strategy_optimization.json").write_text(
        json.dumps(ds, ensure_ascii=False), encoding="utf-8"
    )


def _fused(weights: dict) -> dict:
    return {
        "name": "fused_multiwindow",
        "model_weights": weights,
        "ensemble_method": "weighted_average",
        "feature_selection": "all",
        "fusion_details": {"dominant_strategy": "default"},
    }


@pytest.fixture()
def sched_inst(monkeypatch, tmp_path):
    """object.__new__ 构造（跳过 __init__ 副作用），LOGS_DIR 指向 tmp_path。"""
    inst = object.__new__(sched.AutoSchedulerV8)
    inst._STRATEGY_GATE_CACHE = {}
    monkeypatch.setattr(sched, "LOGS_DIR", tmp_path)
    monkeypatch.delenv("PL5_DEFAULT_STRATEGY_PASSTHROUGH", raising=False)
    monkeypatch.delenv("PL5_USE_FUSED_STRATEGY", raising=False)
    return inst


class TestDefaultPassthrough:
    def test_default_equivalent_fused_passthrough(self, sched_inst, tmp_path):
        """fused 权重与 default 全等 ⇒ (None, True)，不再注入 strategy_override。"""
        _write_ds(tmp_path, fused=_fused(_default_weights()))
        cfg, decided = sched_inst._compute_selected_strategy_config()
        assert cfg is None
        assert decided is True

    def test_nondefault_fused_still_injects(self, sched_inst, tmp_path):
        """fused 权重偏离 default ⇒ 照常注入（回归保护：真策略优势不受影响）。"""
        w = _default_weights()
        w["stacking"] = round(float(w["stacking"]) + 0.02, 6)
        w["itransformer"] = round(float(w["itransformer"]) - 0.02, 6)
        _write_ds(tmp_path, fused=_fused(w))
        cfg, decided = sched_inst._compute_selected_strategy_config()
        assert decided is True
        assert cfg is not None
        assert cfg["name"] == "fused_multiwindow"
        assert abs(cfg["model_weights"]["stacking"] - w["stacking"]) < 1e-12

    def test_passthrough_env_off_restores_legacy(self, sched_inst, tmp_path, monkeypatch):
        """D5 回退：PL5_DEFAULT_STRATEGY_PASSTHROUGH=0 ⇒ 等价权重照常注入（旧行为）。"""
        monkeypatch.setenv("PL5_DEFAULT_STRATEGY_PASSTHROUGH", "0")
        _write_ds(tmp_path, fused=_fused(_default_weights()))
        cfg, decided = sched_inst._compute_selected_strategy_config()
        assert decided is True
        assert cfg is not None
        assert cfg["name"] == "fused_multiwindow"

    def test_best_strategy_default_plain_branch(self, sched_inst, tmp_path, monkeypatch):
        """PL5_USE_FUSED_STRATEGY=0 + best_strategy='default' ⇒ 单一策略分支同样放行。"""
        monkeypatch.setenv("PL5_USE_FUSED_STRATEGY", "0")
        _write_ds(tmp_path, best="default")  # 无 fused_strategy
        cfg, decided = sched_inst._compute_selected_strategy_config()
        assert cfg is None
        assert decided is True

    def test_best_strategy_nondefault_plain_branch_injects(self, sched_inst, tmp_path, monkeypatch):
        """单一策略分支：非 default 策略照常返回 cfg（回归保护）。"""
        monkeypatch.setenv("PL5_USE_FUSED_STRATEGY", "0")
        w = _default_weights()
        w["hmm"] = round(float(w["hmm"]) + 0.05, 6)
        w["stacking"] = round(float(w["stacking"]) - 0.05, 6)
        _write_ds(tmp_path, best="hmm_uplift")
        # 猴补 define_strategies 使其含非 default 策略（避免耦合候选池全量定义）
        from src.core.strategy_evaluator import StrategyEvaluator as _SE

        real = _SE.define_strategies

        def patched(self):
            strategies = real(self)
            strategies["hmm_uplift"] = {
                "name": "hmm_uplift",
                "model_weights": w,
                "ensemble_method": "weighted_average",
                "feature_selection": "all",
            }
            return strategies

        monkeypatch.setattr(_SE, "define_strategies", patched)
        cfg, decided = sched_inst._compute_selected_strategy_config()
        assert decided is True
        assert cfg is not None
        assert cfg["name"] == "hmm_uplift"

    def test_gate_fail_unchanged(self, sched_inst, tmp_path):
        """注入门槛不过（margin_robust=False）⇒ (None, True)，行为不变。"""
        _write_ds(tmp_path, margin_robust=False, fused=_fused(_default_weights()))
        cfg, decided = sched_inst._compute_selected_strategy_config()
        assert cfg is None
        assert decided is True

    def test_helper_unit_direct(self):
        """_cfg_weights_default_equivalent 直测：等价/偏离/空/异常输入。"""
        assert sched.AutoSchedulerV8._cfg_weights_default_equivalent(_default_weights()) is True
        w = _default_weights()
        w["bsts"] = round(float(w["bsts"]) + 1e-4, 6)
        assert sched.AutoSchedulerV8._cfg_weights_default_equivalent(w) is False
        assert sched.AutoSchedulerV8._cfg_weights_default_equivalent(None) is False
        assert sched.AutoSchedulerV8._cfg_weights_default_equivalent({}) is False
        # 键不齐（缺一个模型）⇒ 不等价
        w2 = _default_weights()
        w2.pop("mamba")
        assert sched.AutoSchedulerV8._cfg_weights_default_equivalent(w2) is False

    def test_resolve_wrapper_caches_passthrough_result(self, sched_inst, tmp_path):
        """_resolve_selected_strategy_config 缓存层与放行结果一致（decided=True 可入缓存）。"""
        _write_ds(tmp_path, fused=_fused(_default_weights()))
        cfg1 = sched_inst._resolve_selected_strategy_config()
        cfg2 = sched_inst._resolve_selected_strategy_config()
        assert cfg1 is None and cfg2 is None
