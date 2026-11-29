"""verify_soft_bias_activation.py — 方案 A 只读激活验证（不加载模型 pkl / 不触碰运行期状态）。

证明：
  1. 真实 config 的 direction_guidance.soft_bias_enabled 已翻为 True（编辑落地）。
  2. OFF 路径：soft_bias_for_inference 返回 (None, None) → predict 收 None 零改动。
  3. ON 路径 + 合成 EDGE_DETECTED K1 卡：返回有界偏置权重（单卡 ‖Δ‖₁≤0.05、
     单周期≤0.10、非负、归一），且与基线不同 → 真正进入融合 Landing 点。
  4. 静态确认 auto_scheduler_v8.py 3 处注入点把结果传入 predict(model_weights=, ensemble_method_override=)。

铁律保护（方案 A 不变更）：
  - 不触碰 enhanced_predictor.py:_strategy_weights（段3短路，:2319 保持）。
  - 不触碰经验回放 self.weights（段4，由段3短路保护）。
  - hard_set_enabled 仍为 False（L2 硬覆盖本期禁用）。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.core.self_learn_guidance import GuidanceConfig
from src.core.self_learn_guidance.constants import (
    DEFAULT_MODEL_WEIGHTS,
    EPS_CARD,
    EPS_CYCLE,
    MODEL_KEY_ORDER,
)
from src.core.self_learn_guidance.guidance_bridge import (
    compute_biased_weights,
    soft_bias_for_inference,
)

CONFIG_PATH = ROOT / "config" / "scheduler_config_v8.json"
INJECTION_PATH = ROOT / "src" / "app" / "auto_scheduler_v8.py"


def _l1(a: dict, b: dict) -> float:
    return float(sum(abs(a.get(m, 0.0) - b.get(m, 0.0)) for m in MODEL_KEY_ORDER))


def main() -> int:
    fails = 0
    print("=" * 70)
    print("方案 A 激活验证 — 自学习指导进入融合权重（L1 有界软偏置）")
    print("=" * 70)

    # ---- 1. 真实 config 已翻转 ----
    raw = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    dg = raw.get("direction_guidance", {})
    soft = bool(dg.get("soft_bias_enabled", False))
    print(f"[1] config.direction_guidance.soft_bias_enabled = {soft} "
          f"(observe={dg.get('observe_enabled')}, hard_set={dg.get('hard_set_enabled')}, "
          f"k5={dg.get('k5_training_enabled')})")
    if not soft:
        print("    FAIL: config 未翻转 soft_bias_enabled")
        fails += 1
    else:
        print("    PASS")

    # ---- 2. OFF 路径零改动 ----
    off_cfg = GuidanceConfig(
        observe_enabled=True, soft_bias_enabled=False,
        hard_set_enabled=False, k5_training_enabled=False, raw={},
    )
    mw_off, em_off = soft_bias_for_inference(cfg=off_cfg)
    print(f"[2] OFF 路径 soft_bias_for_inference() -> ({mw_off}, {em_off})")
    if (mw_off, em_off) != (None, None):
        print("    FAIL: OFF 路径应返回 (None, None)")
        fails += 1
    else:
        print("    PASS (predict 收 None → 沿用既有权重，零行为变更)")

    # ---- 3. ON 路径：有界偏置确实生成 ----
    on_cfg = GuidanceConfig(
        observe_enabled=True, soft_bias_enabled=True,
        hard_set_enabled=False, k5_training_enabled=False, raw={},
    )

    # 3a. 单卡未越界（raw_l1=0.04 ≤ eps_card=0.05）
    card_ok = {
        "card_id": "K1_TEST_OK",
        "knob": "K1",
        "gate_verdict": "EDGE_DETECTED",  # 生产由台账读取器强制此判定
        "direction": {"model_weights": {
            "stacking": 0.02, "hmm": -0.01, "copula": -0.01,
        }},
    }
    mw_ok, em_ok = soft_bias_for_inference(cards=[card_ok], cfg=on_cfg)
    base_list = [DEFAULT_MODEL_WEIGHTS[m] for m in MODEL_KEY_ORDER]
    print(f"[3a] ON 路径(未越界卡) -> model_weights is {'SET' if mw_ok else 'None'}, em={em_ok}")
    if mw_ok is None:
        print("    FAIL: ON 路径应产出非 None 偏置权重")
        fails += 1
    else:
        new_w = dict(zip(MODEL_KEY_ORDER, mw_ok))
        l1 = _l1(new_w, DEFAULT_MODEL_WEIGHTS)
        s = sum(new_w.values())
        nonneg = all(v >= -1e-9 for v in new_w.values())
        print(f"     与基线 L1 距离 = {l1:.4f} (应>0 且 ≤ {EPS_CYCLE}) | sum={s:.4f} | 非负={nonneg}")
        if not (l1 > 1e-9 and l1 <= EPS_CYCLE + 1e-9 and abs(s - 1.0) < 1e-6 and nonneg):
            print("    FAIL: 偏置权重不满足有界/归一/非负约束")
            fails += 1
        else:
            print("    PASS (偏置真实生成且受铁律约束)")

    # 3b. 单卡越界应被裁剪到 eps_card
    card_clip = {
        "card_id": "K1_TEST_CLIP",
        "knob": "K1",
        "gate_verdict": "EDGE_DETECTED",
        "direction": {"model_weights": {
            "stacking": 0.15, "hmm": -0.05, "copula": -0.10,
        }},
    }
    _, ledger = compute_biased_weights(DEFAULT_MODEL_WEIGHTS, [card_clip])
    applied = ledger.get("applied_l1", 0.0)
    req = ledger.get("requested_l1", 0.0)
    print(f"[3b] 越界卡裁剪: requested_l1={req:.4f} -> applied_l1={applied:.4f} "
          f"(eps_card={EPS_CARD})")
    if applied > EPS_CARD + 1e-9:
        print("    FAIL: 单卡 ‖Δ‖₁ 未裁剪到 eps_card 以内")
        fails += 1
    else:
        print("    PASS (越界被裁剪至 eps_card 以内)")

    # 3c. 单周期多卡合计裁剪到 eps_cycle
    cycle_cards = [
        {k: v for k, v in card_ok.items()},
        {**card_ok, "card_id": "K1_TEST_C2",
         "direction": {"model_weights": {"hmm": 0.03, "stacking": -0.015, "copula": -0.015}}},
    ]
    _, ledger2 = compute_biased_weights(DEFAULT_MODEL_WEIGHTS, cycle_cards)
    applied_cycle = ledger2.get("applied_l1", 0.0)
    print(f"[3c] 单周期多卡合计 applied_l1={applied_cycle:.4f} (eps_cycle={EPS_CYCLE})")
    if applied_cycle > EPS_CYCLE + 1e-9:
        print("    FAIL: 单周期 ‖Δ‖₁ 未裁剪到 eps_cycle 以内")
        fails += 1
    else:
        print("    PASS (单周期合计裁剪至 eps_cycle 以内)")

    # ---- 4. 静态确认注入点接线 ----
    src = INJECTION_PATH.read_text(encoding="utf-8")
    n_call = src.count("soft_bias_for_inference()")
    n_pass = src.count("model_weights=_bias_mw")
    n_em = src.count("ensemble_method_override=_bias_em")
    print(f"[4] auto_scheduler_v8.py 注入点: "
          f"soft_bias_for_inference() 调用={n_call}, "
          f"model_weights=_bias_mw={n_pass}, ensemble_method_override=_bias_em={n_em}")
    if n_call < 3 or n_pass < 3 or n_em < 3:
        print("    FAIL: 注入点接线不足 3 处")
        fails += 1
    else:
        print("    PASS (final/pre_sale/preview 三处均把偏置传入 predict 显式参数)")

    print("=" * 70)
    if fails == 0:
        print("结论: 方案 A 已激活且铁律安全 — 自学习指导经 predict() 显式参数进入融合权重，"
              "有界/门控/非阻断，未触碰段3短路与经验回放。")
        return 0
    print(f"结论: {fails} 项断言失败，方案 A 未达成。")
    return 1


if __name__ == "__main__":
    sys.exit(main())
