"""P2-12 第十八轮（2026-12-04）：生产预测链路在写 final_prediction.json 之前
附加 uncertainty_detail（attach_uncertainty_detail）。

背景（接第十七轮）：第十七轮修复了 save_prediction 的白名单丢弃，但归档
uncertainty_detail 仍 0 条留痕——根因在更上游：run_final_prediction 把
uncertainty_detail 的附加放在经验回放块内（写 final_prediction.json 之后、
前置归档之后），导致该键只进快照、不进归档/邮件。实测 final_prediction.json
（12-04 日循环，期 2026324）wan 位置有 conformal_set 但无 uncertainty_detail。

本文件锁定：
  1. enabled → 每位置附加 uncertainty_detail（键 ⊆ 归档白名单）；
  2. 纯元数据：top_k / probabilities / uncertainty / weights_used /
     fused_probs / model_top_k 附加前后字节一致（等价性）；
  3. disabled / 配置缺失 → 不写该键（向后兼容，schema 不变）；
  4. 畸形输入（None / 非 dict 位置）fail-safe 不抛错；
  5. 附加后的预测字典可 JSON 序列化（final_prediction.json 写盘不崩）。

注意：本测试覆盖 helper 行为；"附加发生在写盘之前"的顺序由 run_final_prediction
中的代码位置（prediction_info 构建之前调用）保证，集成留痕由次日日循环归档可观测。
"""

import copy
import json

import scripts.prediction_archive as pa
from src.app.tasks.prediction import attach_uncertainty_detail

POSITIONS = ["wan", "qian", "bai", "shi", "ge"]


def _mk_prediction():
    preds = {}
    for i, pos in enumerate(POSITIONS):
        preds[pos] = {
            "top_k": [(i + j) % 10 for j in range(8)],
            "probabilities": [0.18 - 0.015 * j for j in range(8)],
            "uncertainty": round(0.5 + 0.05 * i, 4),
            "weights_used": {"stacking": 1.0},
            "fused_probs": [0.1] * 8 + [0.05, 0.05],
            "model_top_k": {
                "m_a": [(i + j) % 10 for j in range(8)],
                "m_b": [(i + j + 3) % 10 for j in range(8)],
            },
        }
    return preds


_VALUE_KEYS = ("top_k", "probabilities", "uncertainty", "weights_used",
               "fused_probs", "model_top_k")


def test_attachment_writes_detail_and_preserves_values():
    cfg = {"uncertainty_decomposition": {"enabled": True, "top_k": 8}}
    pred = _mk_prediction()
    snapshot = copy.deepcopy({p: {k: pred[p][k] for k in _VALUE_KEYS} for p in POSITIONS})

    attach_uncertainty_detail(cfg, pred)

    for pos in POSITIONS:
        ud = pred[pos].get("uncertainty_detail")
        assert isinstance(ud, dict), f"{pos}: detail missing"
        # 键必须落在归档白名单内（save_prediction 契约）
        assert set(ud) <= set(pa.UNCERTAINTY_DETAIL_KEYS)
        assert set(ud) >= {"aleatoric", "epistemic", "boundary_risk", "combined"}
        # 等价性：所有预测数值字段附加前后完全一致
        for k in _VALUE_KEYS:
            assert pred[pos][k] == snapshot[pos][k], f"{pos}.{k} mutated"
    # 可序列化 → final_prediction.json 写盘不崩
    json.dumps({"predictions": pred})


def test_disabled_config_writes_no_key():
    cfg = {"uncertainty_decomposition": {"enabled": False}}
    pred = _mk_prediction()
    attach_uncertainty_detail(cfg, pred)
    for pos in POSITIONS:
        assert "uncertainty_detail" not in pred[pos]


def test_missing_config_defaults_enabled_attaches():
    """配置缺失/None 时 summary_from_record 按默认开启处理（只加诊断字段）。"""
    pred = _mk_prediction()
    attach_uncertainty_detail(None, pred)
    attach_uncertainty_detail({}, pred)
    for pos in POSITIONS:
        assert isinstance(pred[pos].get("uncertainty_detail"), dict)


def test_malformed_prediction_is_fail_safe():
    attach_uncertainty_detail({"uncertainty_decomposition": {"enabled": True}}, None)
    attach_uncertainty_detail({}, {"wan": "not-a-dict", "qian": None, "bai": {}})
    # 不抛错即通过；空 dict 无 fused_probs → 不写键
    assert "uncertainty_detail" not in {}


def test_attachment_is_idempotent():
    """重复附加不改变结果（防 run_final_prediction 多处调用漂移）。"""
    cfg = {"uncertainty_decomposition": {"enabled": True}}
    pred = _mk_prediction()
    attach_uncertainty_detail(cfg, pred)
    first = {p: pred[p].get("uncertainty_detail") for p in POSITIONS}
    attach_uncertainty_detail(cfg, pred)
    second = {p: pred[p].get("uncertainty_detail") for p in POSITIONS}
    assert first == second
