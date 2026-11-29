"""SG-12 推理侧有界软偏置测试（T14）。

覆盖：
  - 3 卡合计请求 ‖Δ‖₁=0.25 → 实际裁剪到 ε_cycle=0.10 + 记账。
  - 落地权重归一（sum==1±1e-9）且非负。
  - 下一周期未重新过闸门 → 回基线（无偏置注入）。
  - 开启路径（soft_bias_enabled=true）真实产出有界偏置；rollback 一步撤回。
"""
from __future__ import annotations

import json

import pytest

from src.core.adaptive.signal_gate import VERDICT_EDGE
from src.core.self_learn_guidance import GuidanceConfig
from src.core.self_learn_guidance.constants import (
    DEFAULT_MODEL_WEIGHTS,
    EPS_CYCLE,
    MODEL_KEY_ORDER,
)
from src.core.self_learn_guidance.guidance_bridge import (
    compute_biased_weights,
    rollback,
    soft_bias_for_inference,
)

_CARD_DIRS = (
    {"stacking": 0.04165, "itransformer": -0.04165},
    {"mamba": 0.04165, "bsts": -0.04165},
    {"copula": 0.04165, "hmm": -0.04165},
)


def _make_cards() -> list[dict]:
    cards = []
    for i, d in enumerate(_CARD_DIRS, start=1):
        cards.append(
            {
                "card_id": f"DC-K1-{i}",
                "knob": "K1",
                "gate_verdict": VERDICT_EDGE,
                "direction": dict(d),
            }
        )
    return cards


def _l1(weights: dict) -> float:
    return float(sum(abs(weights.get(m, 0.0) - DEFAULT_MODEL_WEIGHTS[m]) for m in MODEL_KEY_ORDER))


def test_three_cards_clipped_to_eps_cycle() -> None:
    """3 卡合计请求 ‖Δ‖₁=0.25 → 裁剪到 0.10，记账缺失裁剪。"""
    weights, ledger = compute_biased_weights(DEFAULT_MODEL_WEIGHTS, _make_cards())
    # 归一 + 非负
    assert abs(sum(weights.values()) - 1.0) < 1e-9
    assert all(v >= -1e-12 for v in weights.values())
    # 实际 L1 距离 ≤ ε_cycle（有界）
    assert _l1(weights) <= EPS_CYCLE + 1e-9
    # 台账：applied 裁剪到 0.10
    assert ledger["applied_l1"] == pytest.approx(EPS_CYCLE, abs=1e-6)
    assert ledger["eps_cycle"] == EPS_CYCLE
    assert any(c["clipped"] for c in ledger["clipped_cards"])


def test_next_period_no_reissue_returns_baseline() -> None:
    """无卡 → 返回基线权重（applied_l1=0），逐位等于默认。"""
    weights, ledger = compute_biased_weights(DEFAULT_MODEL_WEIGHTS, [])
    assert ledger["applied_l1"] == 0.0
    for m in MODEL_KEY_ORDER:
        assert abs(weights[m] - DEFAULT_MODEL_WEIGHTS[m]) < 1e-12


def test_open_path_soft_bias_enabled_produces_bias() -> None:
    """开启路径：soft_bias_enabled=true 时真实产出有界偏置（非 None）。"""
    cfg = GuidanceConfig(soft_bias_enabled=True)
    mw, em = soft_bias_for_inference(cards=_make_cards(), cfg=cfg)
    assert mw is not None, "开启路径须真实产出偏置权重"
    assert len(mw) == 6
    assert abs(sum(mw) - 1.0) < 1e-9
    assert em is None  # 无 K2 卡 → 离散 override 为 None
    base_list = [DEFAULT_MODEL_WEIGHTS[m] for m in MODEL_KEY_ORDER]
    assert sum(abs(a - b) for a, b in zip(mw, base_list)) > 1e-6
    # 显式 OFF cfg 路径：返回 None（零改动）——不依赖真实 config 的开关态
    assert soft_bias_for_inference(cards=_make_cards(), cfg=GuidanceConfig(soft_bias_enabled=False)) == (None, None)
    assert soft_bias_for_inference(cards=[], cfg=cfg) == (None, None)


def test_open_path_rollback_restores_baseline(tmp_path, monkeypatch) -> None:
    """开启路径 + 台账：本周期有 EDGE 卡→偏置；下一周期未重新过闸门→回基线；rollback 生效。"""
    latest = tmp_path / "direction_cards_latest.json"
    cards = _make_cards()
    data = {
        "date": "20260911",
        "accepted": cards,
        "updated_at": "2026-09-11T22:00:00",
    }
    latest.write_text(json.dumps(data), encoding="utf-8")
    monkeypatch.setattr(
        "src.core.self_learn_guidance.guidance_bridge._LATEST_PATH", latest
    )
    cfg = GuidanceConfig(soft_bias_enabled=True)

    # 本周期：卡在台账且已过闸门 → 偏置注入
    mw_this = soft_bias_for_inference(cards=None, cfg=cfg)
    assert mw_this is not None

    # 下一周期：卡未重新过闸门（台账清空）→ 回基线（None）
    latest.write_text(
        json.dumps({"date": "20260912", "accepted": [], "updated_at": "2026-09-12T22:00:00"}),
        encoding="utf-8",
    )
    mw_next, em_next = soft_bias_for_inference(cards=None, cfg=cfg)
    assert mw_next is None
    assert em_next is None

    # rollback：恢复有卡台账，撤回一张 → 返回 True 且该卡移出
    latest.write_text(json.dumps(data), encoding="utf-8")
    assert rollback("DC-K1-1") is True
    reloaded = json.loads(latest.read_text(encoding="utf-8"))
    ids = [c["card_id"] for c in reloaded["accepted"]]
    assert "DC-K1-1" not in ids
    assert rollback("DC-K1-NOPE") is False
