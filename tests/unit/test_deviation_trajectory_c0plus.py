"""C-0+ 偏差轨迹追踪器：只读 + 影子校正时机信号（零模型行为变更）回归。

验证：
1. OBSERVATION_CATEGORIES 已注册 deviation_trajectory；
2. _track_deviation_trajectory 在真实数据上 fail-open 调用，写入观察记录；
3. 影子信号铁律：correction_timing_shadow 每条 applied 必须为 False（绝不进 apply 队列）；
4. payload schema 完整（candidates / correction_timing_shadow 为 list，候选带位置/数字/尺度/方向）。
不断言具体数字，避免对实时数据脆弱。
"""
import sys
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent.parent
sys.path.insert(0, str(ROOT))


def test_deviation_trajectory_category_registered():
    from src.core.self_learning import OBSERVATION_CATEGORIES
    assert "deviation_trajectory" in OBSERVATION_CATEGORIES


def test_track_deviation_trajectory_writes_shadow_observation():
    import src.core.self_learning as SL

    captured = {}

    def fake_log(rec):
        captured.setdefault("recs", []).append(rec)

    dummy = types.SimpleNamespace(_log_observation=fake_log)
    # MethodType 正确绑定 self（实例属性函数不走描述符协议，直接赋值会缺 self）
    dummy._scan_deviation = types.MethodType(SL.SelfLearningSystem._scan_deviation, dummy)
    # 真实数据上调用（fail-open，不应抛异常）
    SL.SelfLearningSystem._track_deviation_trajectory(dummy)

    assert captured.get("recs"), "应写入至少一条 deviation_trajectory 观察"
    rec = captured["recs"][0]
    assert rec.get("category") == "deviation_trajectory"
    pl = rec.get("payload", {})
    assert pl.get("n_candidates") is not None
    assert isinstance(pl.get("candidates"), list)
    assert isinstance(pl.get("correction_timing_shadow"), list)
    # 影子信号铁律：applied 必须为 False，绝不进 apply 队列
    for ct in pl.get("correction_timing_shadow", []):
        assert ct.get("applied") is False
    # 若存在候选，应带位置/数字/尺度/方向字段
    for c in pl.get("candidates", []):
        assert {"position", "digit", "scale", "direction", "recent_deviation"} <= set(c)


def test_correction_advisory_category_registered():
    from src.core.self_learning import OBSERVATION_CATEGORIES, ADVISORY_ONLY_CATEGORIES
    # 【2026-09-27·接线队列】correction_advisory 已从纯观察集合移出，改入 advisory_only 队列集合：
    # 进 suggestion_history 被报告+人工评审消费（不再死代码），但 auto_apply/apply_suggestion 跳过直接落地。
    assert "correction_advisory" in ADVISORY_ONLY_CATEGORIES
    assert "correction_advisory" not in OBSERVATION_CATEGORIES


def test_emit_correction_advisory_writes_shadow_and_no_apply():
    import src.core.self_learning as SL

    captured = {}

    def fake_log(rec):
        captured.setdefault("recs", []).append(rec)

    dummy = types.SimpleNamespace(_log_observation=fake_log)
    dummy._scan_deviation = types.MethodType(SL.SelfLearningSystem._scan_deviation, dummy)
    SL.SelfLearningSystem._emit_correction_advisory(dummy)

    assert captured.get("recs"), "应写入至少一条 correction_advisory 观察"
    rec = captured["recs"][0]
    assert rec.get("category") == "correction_advisory"
    pl = rec.get("payload", {})
    assert isinstance(pl.get("advisories"), list)
    # 影子建议铁律：applied 必须为 False，绝不入 apply 队列
    for adv in pl.get("advisories", []):
        assert adv.get("applied") is False
        assert isinstance(adv.get("recommended_action"), str)
        assert adv.get("sustained_periods") is not None
    # 【2026-10-02 修正】原断言写死 ("ge", 3, "pos")：该期望取自 2026-09-27 的历史快照，
    # 而 _scan_deviation 在**真实历史数据**上运行 —— 随 pl5_history.txt 增长（数据末尾已至
    # 2026263）偏振候选必然漂移，属对实时数据的脆弱断言（与本文件开头"不断言具体数字"自相矛盾）。
    # 改为结构性断言：真实数据上必须产出建议，且 (位置/数字/方向) 键在本批内不重复。
    advisories = pl.get("advisories", [])
    assert advisories, "真实数据上应至少产出一条 correction_advisory（跨尺度确认）"
    keys = {(a["position"], a["digit"], a["direction"]) for a in advisories}
    assert len(keys) == len(advisories), "同一 (位置/数字/方向) 不应在同一批建议中重复出现"


def test_emit_correction_advisory_returns_queued_suggestions():
    """C-1 现返回 OptimizationSuggestion 列表，准备进入 suggestion_history 队列消费。"""
    import src.core.self_learning as SL

    dummy = types.SimpleNamespace(_log_observation=lambda rec: None)
    dummy._scan_deviation = types.MethodType(SL.SelfLearningSystem._scan_deviation, dummy)
    sugs = SL.SelfLearningSystem._emit_correction_advisory(dummy)

    assert isinstance(sugs, list)
    if sugs:
        for s in sugs:
            d = s.to_dict()
            assert d["category"] == "correction_advisory"
            assert d["status"] == "pending"            # 影子，未落地
            assert d["priority"] == 1                 # REGULAR：auto_apply 跳过
            assert "approx_persistence_draws" in d["source_metrics"]  # F1 诚实字段
            assert "有效持续" in (d["reasoning"] or "") or "重叠窗位移" in (d["reasoning"] or "")


def test_correction_advisory_suggestion_key_is_unique_per_pos_digit_dir():
    """去重键按 (位置/数字/方向) 区分，避免类别去重只留一条。"""
    import src.core.self_learning as SL

    dummy = types.SimpleNamespace()
    dummy._suggestion_key = types.MethodType(SL.SelfLearningSystem._suggestion_key, dummy)
    rec_a = {"category": "correction_advisory", "source_metrics": {"position": "ge", "digit": 3, "direction": "pos"}}
    rec_b = {"category": "correction_advisory", "source_metrics": {"position": "ge", "digit": 3, "direction": "neg"}}
    assert dummy._suggestion_key(rec_a) != dummy._suggestion_key(rec_b)
    assert dummy._suggestion_key(rec_a) == dummy._suggestion_key(dict(rec_a))


def test_auto_apply_skips_advisory_only():
    """auto_apply 对 correction_advisory 静默跳过（保持 pending，不应用、不写反事实账本）。"""
    import src.core.self_learning as SL

    system = SL.SelfLearningSystem()
    rec = {
        "id": "SUG-ADV-001", "category": "correction_advisory", "status": "pending",
        "priority": 1, "confidence_level": 0.9, "parameter": {}, "source_metrics": {},
    }
    system.suggestion_history.append(rec)
    res = system.auto_apply_suggestions(dry_run=True)
    applied_ids = {a.get("id") for a in res.get("applied", [])}
    skipped_ids = {s.get("id") for s in res.get("skipped", [])}
    assert "SUG-ADV-001" not in applied_ids
    assert "SUG-ADV-001" not in skipped_ids   # 静默 continue，不入 skipped
    assert system.suggestion_history[0].get("status") == "pending"


def test_apply_suggestion_rejects_advisory_only():
    """apply_suggestion 拒绝直接落地 correction_advisory（需线下人工评估）。"""
    import src.core.self_learning as SL

    system = SL.SelfLearningSystem()
    rec = {
        "id": "SUG-ADV-002", "category": "correction_advisory", "status": "pending",
        "priority": 1, "confidence_level": 0.9, "parameter": {}, "source_metrics": {},
    }
    system.suggestion_history.append(rec)
    r = system.apply_suggestion(suggestion_id="SUG-ADV-002", dry_run=True)
    assert r.get("applied") is False
    assert "advisory_only" in (r.get("message") or "")


def test_apply_suggestion_applies_correction_with_human_approval(tmp_path, monkeypatch):
    """【方案A·生效】人显式批准(human_approved=True)后，correction_advisory 真正写盘生效。"""
    import json as _json

    import src.core.self_learning as SL

    system = SL.SelfLearningSystem()
    rec = {
        "id": "SUG-ADV-APP", "category": "correction_advisory", "status": "pending",
        "priority": 1, "confidence_level": 0.9, "parameter": {},
        "source_metrics": {"position": "ge", "digit": 3, "direction": "up"},
        "reasoning": "test rationale",
    }
    system.suggestion_history.append(rec)
    _cap = tmp_path / "applied_corrections.json"
    monkeypatch.setattr(SL.SelfLearningSystem, "_applied_corrections_path", lambda self=None: _cap)
    monkeypatch.setattr(system, "_save_suggestion_history", lambda: None)

    # 默认（无批准）仍拒绝
    r0 = system.apply_suggestion(suggestion_id="SUG-ADV-APP")
    assert r0.get("applied") is False

    # 人批准 → 写盘 + 标记 applied
    r = system.apply_suggestion(suggestion_id="SUG-ADV-APP", human_approved=True)
    assert r.get("applied") is True
    assert _cap.exists()
    data = _json.loads(_cap.read_text(encoding="utf-8"))
    assert data["schema_version"] == "1.0"
    corr = data["corrections"][0]
    assert corr["position"] == "ge" and corr["digit"] == 3 and corr["direction"] == "up"
    assert corr["baseline_target"] == 0.10
    assert 0 < corr["magnitude_cap"] <= 0.05
    assert corr["expires_period"] > 0  # 已按最新期号 + 30 计算
    assert rec["status"] == "applied" and rec.get("rollback_available") is True

    # 同 (pos,digit,direction) 再次批准应去重覆盖（不堆叠）
    rec2 = dict(rec, id="SUG-ADV-APP2")
    system.suggestion_history.append(rec2)
    system.apply_suggestion(suggestion_id="SUG-ADV-APP2", human_approved=True)
    data2 = _json.loads(_cap.read_text(encoding="utf-8"))
    assert len(data2["corrections"]) == 1  # 覆盖而非新增


def test_apply_suggestion_human_approval_dry_run_no_write(tmp_path, monkeypatch):
    """dry_run 下人批准只描述、不写盘。"""
    import src.core.self_learning as SL

    system = SL.SelfLearningSystem()
    rec = {
        "id": "SUG-ADV-DRY", "category": "correction_advisory", "status": "pending",
        "priority": 1, "confidence_level": 0.9, "parameter": {},
        "source_metrics": {"position": "wan", "digit": 7, "direction": "up"},
    }
    system.suggestion_history.append(rec)
    _cap = tmp_path / "applied_corrections.json"
    monkeypatch.setattr(SL.SelfLearningSystem, "_applied_corrections_path", lambda self=None: _cap)
    monkeypatch.setattr(system, "_save_suggestion_history", lambda: None)

    r = system.apply_suggestion(
        suggestion_id="SUG-ADV-DRY", human_approved=True, dry_run=True
    )
    assert r.get("dry_run") is True
    assert not _cap.exists(), "dry-run 不应写盘"


def test_human_correction_predictor_nudge_up(tmp_path, monkeypatch):
    """预测器对 (pos,digit) 做有界回拉：up = 往 10% 基线抬，整体和为 1。"""
    import json as _json
    import numpy as np

    import src.core.models.enhanced_predictor as EP

    _art = tmp_path / "applied_corrections.json"
    _art.write_text(
        _json.dumps(
            {
                "schema_version": "1.0",
                "corrections": [
                    {
                        "position": "wan", "digit": 0, "direction": "up",
                        "baseline_target": 0.10, "magnitude_cap": 0.05,
                        "expires_period": 9999999, "approved_at": "x",
                        "source_suggestion_id": "y", "rationale": "t",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(EP, "_human_correction_path", lambda: _art)
    p = np.array([0.02, 0.12, 0.11, 0.11, 0.11, 0.11, 0.11, 0.11, 0.10, 0.10])
    out = EP.EnhancedPL5Predictor._apply_human_corrections_if_enabled(
        object(), "wan", p
    )
    assert abs(float(out[0]) - 0.07) < 1e-6  # 0.02 + min(0.05, 0.10-0.02)=0.05
    assert abs(float(out.sum()) - 1.0) < 1e-6  # 整体 renormalize 保持和=1
    assert float(out[1]) < 0.12  # 其他位按比例扣减


def test_human_correction_predictor_nudge_down(tmp_path, monkeypatch):
    """down = 往 10% 基线拉（修过度自信）。"""
    import json as _json
    import numpy as np

    import src.core.models.enhanced_predictor as EP

    _art = tmp_path / "applied_corrections.json"
    _art.write_text(
        _json.dumps(
            {
                "schema_version": "1.0",
                "corrections": [
                    {
                        "position": "ge", "digit": 2, "direction": "down",
                        "baseline_target": 0.10, "magnitude_cap": 0.05,
                        "expires_period": 9999999, "approved_at": "x",
                        "source_suggestion_id": "y", "rationale": "t",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(EP, "_human_correction_path", lambda: _art)
    p = np.array([0.10, 0.10, 0.30, 0.10, 0.10, 0.10, 0.10, 0.05, 0.03, 0.02])
    out = EP.EnhancedPL5Predictor._apply_human_corrections_if_enabled(
        object(), "ge", p
    )
    assert abs(float(out[2]) - 0.25) < 1e-6  # 0.30 - min(0.05, 0.30-0.10)=0.05
    assert abs(float(out.sum()) - 1.0) < 1e-6


def test_human_correction_predictor_expired_skipped(tmp_path, monkeypatch):
    """expires_period < 当前最新期号 → 本次 predict 跳过（不修改 p_final）。"""
    import json as _json
    import numpy as np

    import src.core.models.enhanced_predictor as EP

    _art = tmp_path / "applied_corrections.json"
    _art.write_text(
        _json.dumps(
            {
                "schema_version": "1.0",
                "corrections": [
                    {
                        "position": "wan", "digit": 0, "direction": "up",
                        "baseline_target": 0.10, "magnitude_cap": 0.05,
                        "expires_period": 1, "approved_at": "x",  # 远小于真实最新期号
                        "source_suggestion_id": "y", "rationale": "t",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(EP, "_human_correction_path", lambda: _art)
    p = np.array([0.02, 0.12, 0.11, 0.11, 0.11, 0.11, 0.11, 0.11, 0.10, 0.10])
    out = EP.EnhancedPL5Predictor._apply_human_corrections_if_enabled(
        object(), "wan", p
    )
    assert np.array_equal(out, p)  # 过期未改


def test_human_correction_predictor_empty_noop(tmp_path, monkeypatch):
    """校正文件缺失 / 空列表 → p_final 零影响（与改造前等价）。"""
    import numpy as np

    import src.core.models.enhanced_predictor as EP

    _art = tmp_path / "applied_corrections.json"  # 不存在
    monkeypatch.setattr(EP, "_human_correction_path", lambda: _art)
    p = np.array([0.1] * 10)
    out = EP.EnhancedPL5Predictor._apply_human_corrections_if_enabled(
        object(), "wan", p
    )
    assert np.array_equal(out, p)


def test_health_cfg_get_reads_nested_section():
    """【配置真源修复】旋钮在 self_learn_health 嵌套节内，helper 必须读到（含顶层回退兼容）。"""
    from src.core.self_learning import _health_cfg_get

    cfg = {"self_learn_health": {"human_correction_enabled": False}, "other": 1}
    assert _health_cfg_get(cfg, "human_correction_enabled", True) is False
    # 顶层回退（兼容历史键位）
    assert (
        _health_cfg_get({"human_correction_enabled": False}, "human_correction_enabled", True)
        is False
    )
    # 都没有 → 默认
    assert _health_cfg_get({}, "human_correction_enabled", True) is True
    assert _health_cfg_get(None, "human_correction_enabled", True) is True


def test_real_config_knobs_reachable_via_helper():
    """真实配置里的旋钮（嵌套节）经 helper 可达——修复前读顶层恒为默认值（旋钮死）。"""
    import json as _json

    from src.core.self_learning import _health_cfg_get

    cfg = _json.loads((ROOT / "config" / "scheduler_config_v8.json").read_text(encoding="utf-8"))
    assert _health_cfg_get(cfg, "human_correction_enabled", None) is True
    assert _health_cfg_get(cfg, "human_correction_magnitude_cap", None) == 0.05
    assert _health_cfg_get(cfg, "human_correction_expiry_periods", None) == 30
    assert _health_cfg_get(cfg, "correction_advisory_enabled", None) is True
    assert _health_cfg_get(cfg, "correction_advisory_min_scales", None) == 2
    assert _health_cfg_get(cfg, "correction_advisory_min_periods", None) == 2
