"""2026350 校准层缺陷回归锁：无技能期生效 λ 上限 0.95。

缺陷：``skill=NO_SKILL`` 且拟合 λ=1.0 时，生产生效 λ 也是 1.0 ⇒ 分布精确均匀
⇒ argsort 并列按数字升序 ⇒ 万/千/百 top8 退化为 ``01234567``，被误读为模型偏好。
修复：无技能期生效 λ 封顶 0.95（保留少量模型偏离用于排序），归档与报告新增
``no_skill`` / ``lambda_fit`` / ``lambda_effective`` 与「无信号、排序仅供参考」。

本文件只锁“生效值/排序/留痕”，不改融合、特征与 λ 拟合逻辑。
"""

from __future__ import annotations

import numpy as np

import scripts.prediction_archive as pa
from src.core.models import calibration_layer as cl
from src.core.models.probability_calibration import apply_shrinkage_per_position


def _cfg(**over):
    base = {
        "enabled": True,
        "apply_in_production": True,
        "min_periods": 60,
        "lambda_grid_step": 0.05,
        "lambda_floor_no_skill": 0.5,
        "lambda_cap_no_skill": 0.95,
        "delta_nll_edge_threshold": -0.005,
        "temperature_bounds": [0.2, 5.0],
        "online": {"enabled": True, "half_life": 150, "max_step": 0.1},
    }
    base.update(over)
    return base


def _no_info_data(n: int = 96, seed: int = 2026):
    """无信息偏离数据：模型有起伏但与开奖无关 ⇒ 拟合 λ 触顶 1.0 + NO_SKILL。"""
    rng = np.random.default_rng(seed)
    y = rng.integers(0, 10, size=(n, 5))
    proba = np.full((n, 5, 10), 0.1)
    for i in range(n):
        for j in range(5):
            row = np.full(10, 0.1)
            hot = int(rng.integers(0, 10))
            row[hot] += 0.04
            row[(hot + 1) % 10] += 0.02
            row[(hot + 5) % 10] -= 0.03
            proba[i, j] = row / row.sum()
    return proba, y


# 2026350 预测的模型分布（与开奖无关的少量偏离，模拟真实 fused_probs 量级）。
_FUSED_2026350 = {
    "wan": [0.08, 0.10, 0.13, 0.09, 0.11, 0.07, 0.15, 0.09, 0.10, 0.08],
    "qian": [0.12, 0.09, 0.08, 0.11, 0.10, 0.07, 0.13, 0.10, 0.11, 0.09],
    "bai": [0.09, 0.11, 0.10, 0.14, 0.08, 0.06, 0.12, 0.10, 0.11, 0.09],
    "shi": [0.10] * 10,
    "ge": [0.10] * 10,
}


def _prediction_2026350():
    """带校准留痕的 2026350 预测（形状同生产 predict 输出）。"""
    pred = {}
    for pos, fused in _FUSED_2026350.items():
        top8 = sorted(range(10), key=lambda i: (-fused[i], i))[:8]
        pred[pos] = {
            "top_k": top8,
            "probabilities": [round(fused[i], 4) for i in top8],
            "fused_probs": list(fused),
            "calibration": {
                "applied": True,
                "skill": cl.SKILL_NO_SKILL,
                "no_skill": True,
                "lambda_fit": 1.0 if pos in ("wan", "qian", "bai") else 0.5,
                "lambda_effective": 0.95 if pos in ("wan", "qian", "bai") else 0.5,
                "lambda": 0.95 if pos in ("wan", "qian", "bai") else 0.5,
                "temperature": 1.0,
                "label": cl.NO_SKILL_LABEL,
                "period": "2026350",
            },
        }
    return pred


class TestFitCap:
    def test_no_skill_fit_lambda_1_caps_effective_to_095(self):
        proba, y = _no_info_data()
        payload = cl.fit_calibration(proba, y, config=_cfg())
        assert payload["skill"] == cl.SKILL_NO_SKILL
        assert payload["no_skill"] is True
        assert payload["lambda_fit"][:3] == [1.0, 1.0, 1.0]
        assert payload["lambda_effective"][:3] == [0.95, 0.95, 0.95]
        # ``lambda`` 为历史别名，必须与生效值同源
        assert payload["lambda"] == payload["lambda_effective"]
        assert payload["label"] == cl.NO_SKILL_LABEL

    def test_effective_095_nll_delta_vs_uniform_below_0001(self):
        proba, y = _no_info_data()
        payload = cl.fit_calibration(proba, y, config=_cfg())
        assert payload["lambda_effective"][:3] == [0.95, 0.95, 0.95]
        calibrated = apply_shrinkage_per_position(proba, [0.95] * 5)
        uniform = np.full_like(proba, 0.1)
        delta = cl._nll(calibrated, y) - cl._nll(uniform, y)
        assert abs(delta) < 1e-3, f"λ_effective=0.95 的 NLL 相对均匀差应 <0.001，实际 {delta}"


class TestTop8Derivation:
    def test_2026350_wan_qian_bai_top8_not_digit_order(self, tmp_path):
        params = {
            "skill": cl.SKILL_NO_SKILL,
            "no_skill": True,
            "lambda_fit": [1.0, 1.0, 1.0, 0.75, 0.5],
            "lambda_effective": [0.95, 0.95, 0.95, 0.75, 0.5],
            "lambda": [0.95, 0.95, 0.95, 0.75, 0.5],
            "temperature": [5.0, 5.0, 5.0, 3.6365, 1.9077],
            "label": cl.NO_SKILL_LABEL,
            "generated_at": "2026-12-30T00:00:00+08:00",
        }
        cl.save_active(params, models_dir=tmp_path)
        pred, meta = cl.apply_to_prediction(
            _prediction_2026350(),
            period="2026350",
            models_dir=tmp_path,
            config=_cfg(),
        )
        assert meta["applied"] is True
        assert meta["no_skill"] is True
        assert meta["lambda_effective"][:3] == [0.95, 0.95, 0.95]
        for pos in ("wan", "qian", "bai"):
            fused = pred[pos]["fused_probs"]
            expected = sorted(range(10), key=lambda i: (-fused[i], i))[:8]
            assert pred[pos]["top_k"] == expected, "top8 必须由有效分布 argsort 派生"
            assert pred[pos]["top_k"] != list(range(8)), (
                "不得退化为精确均匀后的数字升序 01234567"
            )
            assert pred[pos]["calibration"]["lambda_fit"] == 1.0
            assert pred[pos]["calibration"]["lambda_effective"] == 0.95

    def test_legacy_active_with_lambda_1_is_capped_at_inference(self, tmp_path):
        # 部署后未重拟合：旧 active 仍是 λ=1.0，推理侧必须同样封顶。
        cl.save_active(
            {"skill": cl.SKILL_NO_SKILL, "lambda": [1.0] * 5, "temperature": [1.0] * 5},
            models_dir=tmp_path,
        )
        pred, meta = cl.apply_to_prediction(
            _prediction_2026350(), period="2026350", models_dir=tmp_path, config=_cfg()
        )
        assert meta["lambda_effective"] == [0.95] * 5
        for pos in ("wan", "qian", "bai"):
            assert pred[pos]["top_k"] != list(range(8))
            assert max(pred[pos]["fused_probs"]) > 0.1


class TestArchiveAndReportLabel:
    def test_archive_carries_calibration_meta_and_label(self, monkeypatch, tmp_path):
        saved = {}
        monkeypatch.setattr(pa, "_load_archive", lambda: {})
        monkeypatch.setattr(pa, "_save_archive", lambda a: (saved.update(a), True)[1])
        monkeypatch.setattr(pa, "REPORTS_DIR", tmp_path)
        monkeypatch.setattr(pa, "_with_param_snapshot", lambda x: x)

        rec = pa.save_prediction("2026350", _prediction_2026350())

        cal = rec["predictions"]["wan"]["calibration"]
        assert cal["no_skill"] is True
        assert cal["lambda_fit"] == 1.0
        assert cal["lambda_effective"] == 0.95
        assert cal["label"] == cl.NO_SKILL_LABEL
        # 归档储存文档（HTML）必须带「无信号、排序仅供参考」
        html = (tmp_path / "prediction_2026350.html").read_text(encoding="utf-8")
        assert "无信号、排序仅供参考" in html
        assert "lambda_effective" in html

    def test_email_report_note_contains_fields_and_label(self):
        from src.app.analyze_and_send import _format_calibration_note

        note = _format_calibration_note(_prediction_2026350())
        assert "无信号、排序仅供参考" in note
        assert "no_skill" in note
        assert "lambda_fit" in note and "lambda_effective" in note
        # 无校准元数据时不得凭空生成标注
        assert _format_calibration_note({}) == ""
