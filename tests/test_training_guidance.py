"""SG-13 训练侧 K5 通道测试（T15 / O1 / O5）。

覆盖：
  - 默认 OFF（enabled=False / 配置默认 false）→ mc **逐样本不变**，直接返回原引用。
  - 开启后：样本权重乘子越界裁剪到 [0.80, 1.25]、训练窗口调整越界裁剪到 ±15%，并记账。
  - within 边界的合法值正常落地。
  - 未过闸门（gate_verdict != EDGE_DETECTED）的卡不落地。
  - 越权键（非 K5_FIELD_WHITELIST，如 research_lock 的 _ALLOWED_HP_KEYS）**一律忽略**，
    绝不被静默写入 mc（不绕过既有超参白名单）。
"""
from __future__ import annotations

import pytest

from src.core.adaptive.signal_gate import VERDICT_BELOW_GATE, VERDICT_EDGE
from src.core.self_learn_guidance.constants import (
    K5_SAMPLE_WEIGHT_MAX,
    K5_SAMPLE_WEIGHT_MIN,
    K5_TRAIN_WINDOW_MAX_PCT,
)
from src.core.self_learn_guidance.guidance_bridge import (
    K5_FIELD_WHITELIST,
    apply_training_guidance,
)


def _k5_card(card_id: str, direction: dict, verdict: str = VERDICT_EDGE) -> dict:
    return {
        "card_id": card_id,
        "knob": "K5",
        "gate_verdict": verdict,
        "direction": direction,
    }


def test_default_off_returns_mc_unchanged() -> None:
    """enabled=False → mc 原样返回，逐样本不变。"""
    mc = {"sample_weight_multiplier": 1.0, "train_window": 100.0}
    cards = [_k5_card("DC-K5-1", {"sample_weight_multiplier": 2.0})]
    out = apply_training_guidance(mc, cards, enabled=False)
    assert out is mc
    assert mc["sample_weight_multiplier"] == 1.0
    assert mc["train_window"] == 100.0


def test_default_config_off_unchanged() -> None:
    """不传 enabled（读默认配置 k5_training_enabled=false）→ mc 不变。"""
    mc = {"sample_weight_multiplier": 1.0}
    cards = [_k5_card("DC-K5-2", {"sample_weight_multiplier": 1.99})]
    apply_training_guidance(mc, cards)  # 不传 enabled
    assert mc["sample_weight_multiplier"] == 1.0


def test_enabled_out_of_bounds_clipped_and_ledger(monkeypatch) -> None:
    """开启后越界值裁剪 + 记账（sample_weight→1.25，train_window_adjust→0.15）。"""
    captured: dict = {}
    monkeypatch.setattr(
        "src.core.self_learn_guidance.guidance_bridge._log_k5",
        lambda log: captured.setdefault("log", log),
    )
    mc = {"sample_weight_multiplier": 1.0, "train_window": 100.0}
    cards = [
        _k5_card(
            "DC-K5-3",
            {"sample_weight_multiplier": 2.0, "train_window_adjust_pct": 0.50},
        )
    ]
    out = apply_training_guidance(mc, cards, enabled=True)
    assert out is mc
    # 乘子越界裁剪
    assert mc["sample_weight_multiplier"] == pytest.approx(K5_SAMPLE_WEIGHT_MAX)
    # 窗口调整越界裁剪到 +15% → 100 * 1.15 = 115
    assert mc["train_window"] == pytest.approx(100.0 * (1.0 + K5_TRAIN_WINDOW_MAX_PCT))

    clipped = captured["log"]["clipped"]
    keys = {c["key"] for c in clipped}
    assert "sample_weight_multiplier" in keys
    assert "train_window_adjust_pct" in keys
    sw = next(c for c in clipped if c["key"] == "sample_weight_multiplier")
    assert sw["applied"] == pytest.approx(K5_SAMPLE_WEIGHT_MAX)
    assert sw["requested"] == pytest.approx(2.0)


def test_in_bounds_applied() -> None:
    """合法区间内的值原样落地（不裁剪）。"""
    mc = {"sample_weight_multiplier": 1.0, "train_window": 100.0}
    cards = [
        _k5_card(
            "DC-K5-4",
            {"sample_weight_multiplier": 0.90, "train_window_adjust_pct": 0.10},
        )
    ]
    apply_training_guidance(mc, cards, enabled=True)
    assert mc["sample_weight_multiplier"] == pytest.approx(0.90)
    assert mc["train_window"] == pytest.approx(100.0 * 1.10)


def test_non_edge_card_not_applied() -> None:
    """未过闸门（gate_verdict != EDGE_DETECTED）的 K5 卡不落地。"""
    mc = {"sample_weight_multiplier": 1.0}
    cards = [_k5_card("DC-K5-5", {"sample_weight_multiplier": 1.25}, verdict=VERDICT_BELOW_GATE)]
    apply_training_guidance(mc, cards, enabled=True)
    assert mc["sample_weight_multiplier"] == 1.0


def test_out_of_whitelist_keys_ignored(monkeypatch) -> None:
    """越权键（含 research_lock 白名单键）不得写入 mc，须记入 ignored。"""
    captured: dict = {}
    monkeypatch.setattr(
        "src.core.self_learn_guidance.guidance_bridge._log_k5",
        lambda log: captured.setdefault("log", log),
    )
    mc = {"sample_weight_multiplier": 1.0, "train_window": 100.0}
    # learning_rate / n_estimators 是 research_lock 的 _ALLOWED_HP_KEYS 类越权键
    cards = [
        _k5_card(
            "DC-K5-6",
            {
                "sample_weight_multiplier": 1.10,
                "learning_rate": 0.01,
                "n_estimators": 500,
                "max_depth": 8,
            },
        )
    ]
    apply_training_guidance(mc, cards, enabled=True)
    # 合法乘子落地
    assert mc["sample_weight_multiplier"] == pytest.approx(1.10)
    # 越权键绝不被静默写入 mc
    assert "learning_rate" not in mc
    assert "n_estimators" not in mc
    assert "max_depth" not in mc
    ignored = {i["key"] for i in captured["log"]["ignored"]}
    assert "learning_rate" in ignored
    assert "n_estimators" in ignored
    assert "max_depth" in ignored
    # 白名单键不得出现在 ignored 中
    assert not (set(K5_FIELD_WHITELIST) & ignored)
