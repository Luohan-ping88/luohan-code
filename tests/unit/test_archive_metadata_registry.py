"""P0-5 第十九轮（2026-12-04）：归档附加元数据登记表 + 契约测试。

背景：``save_prediction`` 用硬编码白名单重建每位置记录，上游新增附加字段若未
登记会被**静默丢弃**——已发生两次（``conformal_*`` 第十六轮、``uncertainty_detail``
第十七/十八轮），各浪费一整轮才发现，长期跟踪项因样本凑不满而无法评估。

本文件锁定：
  1. 生产者位置字典的键全部可被登记表分类（无 unknown）——新增字段必须登记；
  2. 三类（值 / 附加元数据 / 有意不归档诊断）互斥且覆盖全集；
  3. ``save_prediction`` 实际写出的位置键 == ``ARCHIVED_PER_POSITION_KEYS``；
  4. 未登记的新键会被标为 unknown（证明门有区分力，不是空壳）；
  5. 运行时对未登记键 WARNING 留痕（不再静默）；
  6. 登记表条目必须有来源与用途（防止无脑塞键）。
"""

import scripts.prediction_archive as pa

POSITIONS = ["wan", "qian", "bai", "shi", "ge"]

# 生产者位置字典的键快照。
# 来源：logs/final_prediction.json（2026-12-04 日循环，期 2026324）五位置并集 25 键；
# 另加 uncertainty_detail（12-05 起由 attach_uncertainty_detail 附加）与 fallback
# （未训练兜底路径标记）。此快照是"当前生产者契约"的事实基准，随上游演进更新。
PRODUCER_KEY_SNAPSHOT = {
    "_bayesian_report",
    "_runtime_conclusions",
    "_short_window_break",
    "_swb_blend",
    "abstained_models",
    "calibration",
    "confidence_adjusted",
    "conformal_coverage",
    "conformal_set",
    "conformal_source",
    "consistency_score",
    "conviction",
    "ensemble_method",
    "fallback",
    "fused_probs",
    "fused_probs_shrunk",
    "fusion_mode",
    "model_top_k",
    "no_signal_gate",
    "probabilities",
    "shrink_alpha",
    "signal_score",
    "strategy_driven",
    "sum_tail_constraint",
    "temperature",
    "top_k",
    "uncertainty",
    "uncertainty_detail",
    "weights_effective",
    "weights_used",
}


def _mk_producer_position(pos_index):
    """构造一个"生产者形状"的位置字典（覆盖快照全部键，值仅需可 JSON 化）。"""
    return {
        "top_k": [(pos_index + j) % 10 for j in range(8)],
        "probabilities": [0.1] * 8,
        "uncertainty": 0.9971,
        "weights_used": {"stacking": 1.0},
        "fused_probs": [0.1] * 10,
        "model_top_k": {"stacking": [9, 1, 2]},
        "conformal_set": [0, 1, 2],
        "conformal_coverage": 0.9,
        "conformal_source": "empirical",
        "uncertainty_detail": {
            "aleatoric": 0.9971,
            "epistemic": 0.666667,
            "boundary_risk": 0.203456,
            "combined": 0.600278,
            "model_agreement": 0.5,
            "boundary_margin": 0.012345,
            "top_k": 8,
            "n_models": 6,
        },
        "no_signal_gate": {
            "verdict": "BELOW_GATE",
            "lambda": 0.0,
            "delta_nll": 0.0198,
            "t": 1.99,
            "n": 480,
            "window": 120,
            "k": 8,
            "excluded": [3, 9],
            "p_model": [0.1] * 10,
        },
        "calibration": {
            "applied": True,
            "skill": "NO_SKILL",
            "no_skill": True,
            "lambda_fit": 1.0,
            "lambda_effective": 0.95,
            "lambda": 0.95,
            "temperature": 5.0,
            "label": "无信号、排序仅供参考",
            "period": "2099101",
        },
        "sum_tail_constraint": {
            "applied": False,
            "reason": "no_skill",
            "skill": "NO_SKILL",
            "tail_top1": 0,
            "tail_top3": [0, 1, 2],
            "tail_top5": [0, 1, 2, 3, 4],
            "period": "2099101",
            "model_trained_at": "2027-01-01T00:00:00+08:00",
        },
        "_bayesian_report": {},
        "_runtime_conclusions": {},
        "_short_window_break": False,
        "_swb_blend": 0.0,
        "abstained_models": [],
        "confidence_adjusted": "boosted",
        "consistency_score": 0.8,
        "conviction": "high",
        "ensemble_method": "weighted_average",
        "fused_probs_shrunk": [0.1] * 10,
        "fusion_mode": "stacking",
        "shrink_alpha": 0.9,
        "signal_score": 0.5,
        "strategy_driven": False,
        "temperature": 1.2,
        "weights_effective": {"stacking": 1.0},
        "fallback": False,
    }


def _mk_predictions(with_extra=None):
    preds = {}
    for i, pos in enumerate(POSITIONS):
        d = _mk_producer_position(i)
        if with_extra:
            d.update(with_extra)
        preds[pos] = d
    return preds


def _patch_io(monkeypatch, saved, tmp_path):
    monkeypatch.setattr(pa, "_load_archive", lambda: {})
    monkeypatch.setattr(pa, "_save_archive", lambda a: (saved.update(a), True)[1])
    monkeypatch.setattr(pa, "REPORTS_DIR", tmp_path)
    monkeypatch.setattr(pa, "_with_param_snapshot", lambda x: x)


def test_snapshot_keys_all_classified():
    cls = pa.classify_producer_keys(PRODUCER_KEY_SNAPSHOT)
    assert cls["unknown"] == [], (
        "生产者输出了未登记的预测键（会被静默丢弃），请在 "
        f"ATTACHED_METADATA_REGISTRY 或 UNARCHIVED_DIAGNOSTIC_KEYS 登记: {cls['unknown']}"
    )


def test_registry_partitions_are_disjoint_and_total():
    cls = pa.classify_producer_keys(PRODUCER_KEY_SNAPSHOT)
    values, metadata, diagnostic = set(cls["values"]), set(cls["metadata"]), set(cls["diagnostic"])
    assert values | metadata | diagnostic == PRODUCER_KEY_SNAPSHOT
    assert not (values & metadata)
    assert not (values & diagnostic)
    assert not (metadata & diagnostic)
    # 值键与附加元数据必须正是归档契约
    assert values == set(pa.ARCHIVED_VALUE_KEYS)
    assert metadata == set(pa.ATTACHED_METADATA_REGISTRY)


def test_archived_schema_matches_registry(monkeypatch, tmp_path):
    """save_prediction 实际写出的位置键必须严格等于登记契约。"""
    saved = {}
    _patch_io(monkeypatch, saved, tmp_path)
    rec = pa.save_prediction("2099101", _mk_predictions())
    for pos in POSITIONS:
        assert set(rec["predictions"][pos]) == set(pa.ARCHIVED_PER_POSITION_KEYS), (
            f"{pos} 归档键与 ARCHIVED_PER_POSITION_KEYS 不一致"
        )
    # 落盘一致
    for pos in POSITIONS:
        assert set(saved["2099101"]["predictions"][pos]) == set(
            pa.ARCHIVED_PER_POSITION_KEYS
        )


def test_unregistered_new_key_is_flagged():
    """门必须有区分力：新键不能自动被当作已知。"""
    cls = pa.classify_producer_keys({"top_k", "brand_new_boost"})
    assert cls["unknown"] == ["brand_new_boost"]
    assert "top_k" in cls["values"]


def test_save_prediction_warns_on_unregistered_key(monkeypatch, tmp_path):
    saved = {}
    _patch_io(monkeypatch, saved, tmp_path)
    calls = []

    def _fake_warning(msg, *args, **kwargs):
        calls.append((msg, args, kwargs))

    monkeypatch.setattr(pa.logger, "warning", _fake_warning)
    pa.save_prediction("2099102", _mk_predictions({"brand_new_boost": 1.23}))

    joined = " ".join(str(c) for c in calls)
    assert "brand_new_boost" in joined, "未登记键必须 WARNING 留痕（不得静默丢弃）"
    assert "未登记" in joined
    # 未登记键确实没有进入归档（只告警，不无界写入）
    assert "brand_new_boost" not in saved["2099102"]["predictions"]["wan"]


def test_registry_entries_have_provenance():
    """登记表不能是无脑键集合：每条必须有来源与用途，诊断键必须写原因。"""
    for key, meta in pa.ATTACHED_METADATA_REGISTRY.items():
        assert meta.get("source"), f"{key} 缺少 source"
        assert meta.get("purpose"), f"{key} 缺少 purpose"
        assert key in pa.ARCHIVED_PER_POSITION_KEYS
    for key, reason in pa.UNARCHIVED_DIAGNOSTIC_KEYS.items():
        assert isinstance(reason, str) and reason.strip(), f"{key} 缺少不归档原因"
        assert key not in pa.ARCHIVED_PER_POSITION_KEYS


def test_registry_and_known_set_consistent():
    assert pa.KNOWN_PRODUCER_KEYS == (
        set(pa.ARCHIVED_VALUE_KEYS)
        | set(pa.ATTACHED_METADATA_REGISTRY)
        | set(pa.UNARCHIVED_DIAGNOSTIC_KEYS)
    )
