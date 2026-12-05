"""P2-12 第十七轮（2026-12-04）：归档写入透传不确定性三分量（uncertainty_detail）。

背景：生产预测链路（src/app/tasks/prediction.py）自第十一轮起按
config.prediction_enhancements.uncertainty_decomposition（默认 enabled=true）
为每个位置附加 uncertainty_detail（aleatoric / epistemic / boundary_risk /
combined …），但 save_prediction 的写入方显式挑选字段时把它丢弃——实测
1225 个位置槽 0 条留痕，队列项 14（P2-12，需 ≥2500 位置样本）因此永远无法
评估（与保形元数据同一"看似接线、实际归档断链"模式）。

本文件锁定：白名单透传；缺失/畸形时按 fused_probs+model_top_k 兜底重算
（第二十一轮契约，覆盖归档源为 pre_sale_prediction 的情形）；不改 top_k / uncertainty。
"""

import scripts.prediction_archive as pa

POSITIONS = ["wan", "qian", "bai", "shi", "ge"]


def _mk_predictions(with_detail=True):
    preds = {}
    for i, pos in enumerate(POSITIONS):
        d = {
            "top_k": list(range(i, i + 8)),
            "probabilities": [0.1] * 8,
            "uncertainty": 0.9971,
            "weights_used": {"stacking": 1.0},
            "fused_probs": [0.1] * 10,
            "model_top_k": {"stacking": [9, 1, 2]},
        }
        if with_detail:
            d["uncertainty_detail"] = {
                "aleatoric": 0.9971,
                "epistemic": 0.666667,
                "boundary_risk": 0.203456,
                "combined": 0.600278,
                "model_agreement": 0.5,
                "boundary_margin": 0.012345,
                "top_k": 8,
                "n_models": 6,
                "future_unknown_key": 123,  # 白名单外键必须被丢弃
            }
        preds[pos] = d
    return preds


def _patch_io(monkeypatch, saved, tmp_path):
    monkeypatch.setattr(pa, "_load_archive", lambda: {})
    monkeypatch.setattr(pa, "_save_archive", lambda a: (saved.update(a), True)[1])
    monkeypatch.setattr(pa, "REPORTS_DIR", tmp_path)
    monkeypatch.setattr(pa, "_with_param_snapshot", lambda x: x)


def test_uncertainty_detail_passthrough_whitelisted(monkeypatch, tmp_path):
    saved = {}
    _patch_io(monkeypatch, saved, tmp_path)
    rec = pa.save_prediction("2099003", _mk_predictions(True))
    for pos in POSITIONS:
        ud = rec["predictions"][pos]["uncertainty_detail"]
        assert ud["aleatoric"] == 0.9971
        assert ud["epistemic"] == 0.666667
        assert ud["boundary_risk"] == 0.203456
        assert set(ud) == set(pa.UNCERTAINTY_DETAIL_KEYS)
        assert "future_unknown_key" not in ud
    # 落盘一致
    arc_ud = saved["2099003"]["predictions"]["qian"]["uncertainty_detail"]
    assert arc_ud["combined"] == 0.600278
    # 关键：透传不影响既有字段
    assert saved["2099003"]["predictions"]["wan"]["top_k"] == list(range(0, 8))
    assert saved["2099003"]["predictions"]["ge"]["uncertainty"] == 0.9971


def test_uncertainty_detail_absent_is_recomputed(monkeypatch, tmp_path):
    """缺失时用融合概率兜底重算（第二十一轮契约：归档源无该字段仍要留痕）。"""
    saved = {}
    _patch_io(monkeypatch, saved, tmp_path)
    pa.save_prediction("2099004", _mk_predictions(False))
    for pos in POSITIONS:
        ud = saved["2099004"]["predictions"][pos]["uncertainty_detail"]
        assert isinstance(ud, dict), f"{pos}: 有融合输入应重算而非 None"
        assert set(ud) <= set(pa.UNCERTAINTY_DETAIL_KEYS)


def test_uncertainty_detail_malformed_is_recomputed(monkeypatch, tmp_path):
    """上游异常类型（float/str）不得抛错；有融合输入则重算，绝不落异常值。"""
    saved = {}
    _patch_io(monkeypatch, saved, tmp_path)
    preds = _mk_predictions(False)
    preds["wan"]["uncertainty_detail"] = 0.5  # 旧口径的纯浮点
    preds["qian"]["uncertainty_detail"] = "bad"
    pa.save_prediction("2099005", preds)
    for pos in ("wan", "qian"):
        ud = saved["2099005"]["predictions"][pos]["uncertainty_detail"]
        assert isinstance(ud, dict)
        assert set(ud) <= set(pa.UNCERTAINTY_DETAIL_KEYS)
