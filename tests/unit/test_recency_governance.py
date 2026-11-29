"""test_recency_governance.py — 近期权重治理单测（SDD 整合方案 2026-09-16 · Q-26/Q-27）。

覆盖（Task-19 验收 V-35~V-36 之单元面）：
  - merit_ledger 产出 by_model_recent（最近 RECENT_WINDOW_PERIODS 期独立口径）；
  - sync_experience_replay_policy 优先消费近期口径，近期可信臂不足回退全历史
    （产物留痕 recency_source，V-36）；
  - 近期权重 A/B 门默认 OFF（无实验文件 -> control，treatment 绝不静默进生产）；
  - 短窗 blend alpha_max 参数化（model_config.swb_alpha_max）；
  - model_config.yaml 顶层显式化四键（默认值=原行为，逐位不变）。
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest
import yaml

import src.core.learning.experience_replay as er
from src.core.models.enhanced_predictor import EnhancedPL5Predictor


def _mk_prediction(tp: int, stacking_hit: bool) -> dict:
    """构造一条预测快照：wan 位 stacking 模型 Top-k（命中=含真实 digit 1）。"""
    return {
        "kind": "prediction",
        "target_period": tp,
        "feature_groups": [],
        "per_model_topk": {
            "wan": {"stacking": [1, 2, 3, 4, 5, 6, 7, 8] if stacking_hit else [2, 3, 4, 5, 6, 7, 8, 9]}
        },
    }


def _mk_outcome(tp: int) -> dict:
    """构造一条真实对账记录：开奖 wan=1（其余位随意）。"""
    return {
        "kind": "prediction_outcome",
        "target_period": tp,
        "hit_results": {"wan": [1, 2, 3, 4, 5, 6, 7, 8]},
        "actual_outcome": [1, 2, 3, 4, 5],
    }


@pytest.fixture
def replay_files(tmp_path, monkeypatch):
    """把回放库重定向到 tmp：120 期已对账记录（后 100 期命中、前 20 期不命中）。"""
    pred_file = tmp_path / "prediction_records.jsonl"
    lines = []
    for i in range(120):
        tp = 2026000 + i
        lines.append(json.dumps(_mk_prediction(tp, stacking_hit=(i >= 20))))
        lines.append(json.dumps(_mk_outcome(tp)))
    pred_file.write_text("\n".join(lines) + "\n", encoding="utf-8")
    monkeypatch.setattr(er, "_PREDICTION_FILE", pred_file)
    monkeypatch.setattr(er, "_MERIT_FILE", tmp_path / "merit_ledger.json")
    return tmp_path


class TestMeritRecentWindow:
    """by_model_recent：最近 N 期独立 Wilson 口径（V-36 统计面）。"""

    def test_by_model_recent_windowed(self, replay_files):
        led = er.merit_ledger(min_deployments=3)
        full = led["by_model"]["stacking"]
        recent = led["by_model_recent"]["stacking"]
        # 全历史：n=120, hits=100（前 20 期不命中）；近期(最近100期)：n=100, hits=100
        assert full["deployments"] == 120
        assert full["hits"] == 100
        assert recent["deployments"] == 100
        assert recent["hits"] == 100
        assert led["recent_window_periods"] == er.RECENT_WINDOW_PERIODS == 100

    def test_recent_changes_verdict_direction(self, replay_files):
        # 近期口径命中更优（1.00 vs 全历史 0.833）——近期/全历史可给出不同裁决依据
        led = er.merit_ledger(min_deployments=3)
        assert (
            led["by_model_recent"]["stacking"]["wilson_lower"]
            > led["by_model"]["stacking"]["wilson_lower"]
        )


class TestSyncRecencySource:
    """sync 优先消费近期口径 + 回退留痕（V-36 消费面）。"""

    def test_recent_preferred(self, tmp_path, monkeypatch):
        fake_ledger = {
            "by_model": {
                "mamba": {"credible": True, "wilson_lower": 0.85},
                "hmm": {"credible": True, "wilson_lower": 0.70},
            },
            "by_model_recent": {"mamba": {"credible": True, "wilson_lower": 0.85}},
        }
        monkeypatch.setattr(er, "merit_ledger", lambda **kw: fake_ledger)
        policy_path = tmp_path / "policy.json"
        ok = er.sync_experience_replay_policy(path=policy_path)
        assert ok is True
        pol = json.loads(policy_path.read_text(encoding="utf-8"))
        assert pol["recency_source"] == "by_model_recent"
        names = {d["name"] for d in pol["decisions"]}
        assert names == {"mamba"}, "近期口径可信臂只有 mamba -> decisions 仅按近期裁决"

    def test_fallback_to_full_when_recent_empty(self, tmp_path, monkeypatch):
        fake_ledger = {
            "by_model": {"mamba": {"credible": True, "wilson_lower": 0.85}},
            "by_model_recent": {},  # 近期无可信臂
        }
        monkeypatch.setattr(er, "merit_ledger", lambda **kw: fake_ledger)
        policy_path = tmp_path / "policy.json"
        er.sync_experience_replay_policy(path=policy_path)
        pol = json.loads(policy_path.read_text(encoding="utf-8"))
        assert pol["recency_source"] == "by_model"
        assert {d["name"] for d in pol["decisions"]} == {"mamba"}


class TestRecencyABGate:
    """近期权重 A/B 门（Q-26）：默认 OFF，treatment 不静默进生产（V-35 护栏面）。"""

    def test_default_off_without_experiment(self):
        # 未注册实验（logs/ab_time_weight_experiment.json 不存在）-> control 安全待命
        pred = object.__new__(EnhancedPL5Predictor)  # 跳过重初始化（纯查询方法）
        assert pred._recency_ab_active() is False


def _swb_state(level: str = "high", s: float = 1.5) -> dict:
    """构造结构突变监测状态（wan 位高结构 + over/under digits + 强偏离 S）。"""
    return {
        "breakout_detected": True,
        "quantiles": [0.47, 0.59],
        "breakout_positions": {
            "wan": {
                "structure_level": level,
                "over_digits": [1, 2],
                "under_digits": [9],
                "current_S": s,
            }
        },
    }


class TestSwbAlphaMax:
    """短窗 blend alpha_max 参数化（Q-27）：配置可改、混入强度单调。"""

    def test_alpha_max_monotonic_effect(self):
        pred = object.__new__(EnhancedPL5Predictor)
        p_final = np.full(10, 0.1)
        state = _swb_state()
        p_lo, _ = pred._apply_short_window_break_blend(p_final.copy(), "wan", state, alpha_max=0.10)
        p_hi, _ = pred._apply_short_window_break_blend(p_final.copy(), "wan", state, alpha_max=0.30)
        # α 越大，over_digits(1,2) 概率抬升越强
        assert p_hi[1] > p_lo[1] >= p_final[1]
        assert abs(p_lo.sum() - 1.0) < 1e-6
        assert abs(p_hi.sum() - 1.0) < 1e-6

    def test_default_alpha_cap_unchanged(self):
        # 缺省 alpha_max=0.20 保持原行为（防回潮锚）
        pred = object.__new__(EnhancedPL5Predictor)
        p_final = np.full(10, 0.1)
        p_def, info = pred._apply_short_window_break_blend(p_final.copy(), "wan", _swb_state())
        assert p_def[1] > p_final[1]
        assert info is not None


class TestModelConfigExplicitKeys:
    """model_config.yaml 顶层显式化（默认值=原行为，逐位不变）。"""

    def test_recency_keys_present_with_defaults(self):
        cfg = yaml.safe_load(Path("config/model_config.yaml").read_text(encoding="utf-8"))
        assert cfg.get("time_weight_enabled") is True
        assert float(cfg.get("time_weight_alpha")) == 0.2
        assert int(cfg.get("rolling_train_window")) == 0  # 默认关=全量历史
        assert float(cfg.get("swb_alpha_max")) == 0.20
