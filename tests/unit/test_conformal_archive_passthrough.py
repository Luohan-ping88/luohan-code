"""P2-11 第十六轮（2026-12-03）：归档写入透传保形覆盖集元数据（影子观察链路修复）。

背景：生产预测器 (enhanced_predictor) 自 2026-08-22 起按 config 08-05 接线计算
conformal_set/coverage/source（只写元数据不改 top_k/概率），但 save_prediction
的写入方显式挑选字段时把这三个键丢弃 —— 实测 110 条归档 0 条保形元数据，
影子观察从未留下数据（经验 100026032"看似接线实际链路断"模式）。
本文件锁定：透传存在时不丢失、缺失时写 None 保持 schema 稳定、绝不改 top_k。
"""

import scripts.prediction_archive as pa

POSITIONS = ["wan", "qian", "bai", "shi", "ge"]


def _mk_predictions(with_conformal=True):
    preds = {}
    for i, pos in enumerate(POSITIONS):
        # 2026-12-28：fused_probs 全并列时任意 8 码都是合法 Top-8（O-59 容差）；
        # 用轮转集合保证各位置 top_k 可区分且都合法（旧夹具 4..11 越界会被写时修正）。
        top_k = [(i + j) % 10 for j in range(8)]
        d = {
            "top_k": top_k,
            "probabilities": [0.1] * 8,
            "uncertainty": 0.5,
            "weights_used": {"stacking": 1.0},
            "fused_probs": [0.1] * 10,
            "model_top_k": {"stacking": list(range(10))},
        }
        if with_conformal:
            d.update({
                "conformal_set": [0, 1, 2, 3, 4, 5, 6, 7],
                "conformal_coverage": 0.8750,
                "conformal_source": "conformal",
            })
        preds[pos] = d
    return preds


def _patch_io(monkeypatch, saved, tmp_path):
    monkeypatch.setattr(pa, "_load_archive", lambda: {})
    monkeypatch.setattr(pa, "_save_archive", lambda a: (saved.update(a), True)[1])
    monkeypatch.setattr(pa, "REPORTS_DIR", tmp_path)
    # 参数快照读真实配置文件，单测隔离掉
    monkeypatch.setattr(pa, "_with_param_snapshot", lambda x: x)


def test_conformal_metadata_passthrough(monkeypatch, tmp_path):
    saved = {}
    _patch_io(monkeypatch, saved, tmp_path)
    rec = pa.save_prediction("2099001", _mk_predictions(True))
    assert rec["predictions"]["wan"]["conformal_set"] == [0, 1, 2, 3, 4, 5, 6, 7]
    assert rec["predictions"]["ge"]["conformal_coverage"] == 0.875
    assert rec["predictions"]["shi"]["conformal_source"] == "conformal"
    # 落盘内容一致
    arc = saved["2099001"]
    assert arc["predictions"]["qian"]["conformal_set"] == [0, 1, 2, 3, 4, 5, 6, 7]
    # top_k 不被保形字段影响（影子语义：不改预测行为）
    assert arc["predictions"]["wan"]["top_k"] == list(range(0, 8))


def test_conformal_metadata_absent_is_none(monkeypatch, tmp_path):
    saved = {}
    _patch_io(monkeypatch, saved, tmp_path)
    pa.save_prediction("2099002", _mk_predictions(False))
    pw = saved["2099002"]["predictions"]["ge"]
    assert pw["conformal_set"] is None
    assert pw["conformal_coverage"] is None
    assert pw["conformal_source"] is None
    # 其余既有字段不受影响
    assert pw["top_k"] == [4, 5, 6, 7, 8, 9, 0, 1]
    assert len(pw["fused_probs"]) == 10
