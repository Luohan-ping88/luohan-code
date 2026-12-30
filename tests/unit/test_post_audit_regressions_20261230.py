"""提交后审计回归锁（2026-12-30）。

锁定本次 λ 封顶（NO_SKILL λ_effective ≤ 0.95）引入的一致性缺陷：

概率被压缩到 0.095~0.105 窄带后，Top8 边界相邻差可小于 1e-5。``apply_to_prediction``
原先用**未取整**概率选 top8，却把 ``fused_probs`` 取整到 5 位落盘 ⇒ 归档按落盘
fused 派生 top8 时会判失配并改写 ``top_k``（原值仅留 ``top_k_delivered``），
导致归档命中统计与客户实收候选集不一致。

约束：**交付的 top_k 必须等于落盘 fused_probs 的派生 top8**。
"""

from __future__ import annotations

import scripts.prediction_archive as pa
from src.core.models import calibration_layer as cl

POSITIONS = ("wan", "qian", "bai", "shi", "ge")


def _near_uniform_fused():
    # 归一化后：0 位最低、9 位最高，其余并列 0.1
    return [0.09994, 0.1, 0.1, 0.1, 0.1, 0.1, 0.1, 0.1, 0.1, 0.10006]


def test_delivered_top8_equals_archived_fused_derivation(monkeypatch):
    params = {
        "schema": "pl5.calibration/1.0",
        "skill": "NO_SKILL",
        "no_skill": True,
        "lambda_fit": [1.0] * 5,
        "lambda_effective": [0.95] * 5,
        "lambda": [0.95] * 5,
        "temperature": [1.0] * 5,
        "label": "NO_SKILL",
    }
    monkeypatch.setattr(cl, "load_active", lambda models_dir=None: params)

    prediction = {
        pos: {"top_k": list(range(10))[:8], "probabilities": [0.1] * 8,
              "fused_probs": _near_uniform_fused()}
        for pos in POSITIONS
    }
    out, meta = cl.apply_to_prediction(prediction, period="2026350")
    assert meta["applied"] is True

    for pos in POSITIONS:
        fused = out[pos]["fused_probs"]
        tk = out[pos]["top_k"]
        assert len(tk) == 8 and len(set(tk)) == 8
        assert set(tk) == set(pa.stable_top8_from_fused(fused)), (
            f"{pos}: 交付 top8 与落盘 fused 派生不一致 → 归档会改写 top_k"
        )
        _tk, _probs, delivered, state = pa.derive_archive_fields(
            tk, out[pos]["probabilities"], fused
        )
        assert state == "ok", f"{pos}: 归档判定 {state}"
        assert delivered is None
