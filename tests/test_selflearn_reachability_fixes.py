"""自学习可达性修复（P-2 / P-4 / P-5）回归测试。

覆盖：
  - P-2（guidance_bridge）：连续 >=3 期方向卡全 BELOW_GATE 时，_load_cards_by_knob
    回退返回 K1/K2/K3 各 1 张（共 3 张，带 fallback 标记），且全拒计数持久化到
    logs/direction_card_gate_stats.json（测试中重定向到 tmp）；任一 EDGE 即清零；
    不足 3 期不回退；K5 训练路径不受回退影响。
  - P-4（self_learning）：观察类建议（OBSERVATION_CATEGORIES）只追加写
    self_learning_observations.jsonl，绝不进入 suggestion_history（pending 队列），
    apply_suggestion 无法消费；可落地建议行为不变。
  - P-5（window_winners_fusion）：promote_to_production 缺省 False（影子模式）；
    文件缺失/损坏安全回退 False；影子模式剥离策略文件里的提权标记。

测试隔离：全部使用 tmp_path + monkeypatch，不触碰生产配置/台账，不依赖运行中的进程。
"""
from __future__ import annotations

import json

import pytest

import src.core.self_learning as sl
from src.core.adaptive.signal_gate import VERDICT_BELOW_GATE, VERDICT_EDGE
from src.core.fusion import window_winners_fusion as wwf
from src.core.self_learn_guidance import guidance_bridge as gb


# ---------------------------------------------------------------------------
# P-2 · guidance_bridge 连续全拒窗口
# ---------------------------------------------------------------------------
@pytest.fixture()
def bridge_env(tmp_path, monkeypatch):
    """隔离 guidance_bridge 的台账路径与进程内计数。"""
    monkeypatch.setattr(
        gb, "_LATEST_PATH", tmp_path / "direction_cards_latest.json"
    )
    monkeypatch.setattr(
        gb, "_GATE_STATS_PATH", tmp_path / "direction_card_gate_stats.json"
    )
    monkeypatch.setattr(gb, "_ALL_REJECT_STREAK", 0)
    monkeypatch.setattr(gb, "_GATE_STREAK_LOADED", False)
    return gb


def _write_latest(gb, date_key: str, cards: list[dict]) -> None:
    """把卡汇总写入（重定向后的）direction_cards_latest.json。"""
    gb._LATEST_PATH.write_text(
        json.dumps(
            {"date": date_key, "accepted": cards, "rejected": [], "updated_at": date_key},
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )


def _below_card(card_id: str, knob: str) -> dict:
    return {
        "card_id": card_id,
        "knob": knob,
        "gate_verdict": VERDICT_BELOW_GATE,
        "direction": {"note": "below-gate"},
    }


def test_p2_three_all_reject_periods_fallback_three_cards(bridge_env) -> None:
    """连续 3 期全 BELOW_GATE -> 回退返回 K1/K2/K3 各 1 张 + 计数持久化。"""
    gb = bridge_env
    cards = [_below_card(f"DC-{k}", k) for k in ("K1", "K2", "K3")]
    out: list[dict] = []
    for day in ("2026-09-20", "2026-09-21", "2026-09-22"):
        _write_latest(gb, day, cards)
        out = gb._load_cards_by_knob(("K1", "K2", "K3"), fallback_enabled=True)

    assert len(out) == 3, "第 3 个连续全拒期应回退放行 3 张兜底卡"
    assert sorted(c["knob"] for c in out) == ["K1", "K2", "K3"]
    assert all(c.get("fallback") is True for c in out)
    assert all("fallback_reason" in c for c in out)
    # 绝不伪造 EDGE 裁决：证据等级保持原样
    assert all(c["gate_verdict"] == VERDICT_BELOW_GATE for c in out)

    # 计数持久化到 json（JSON list of {period, ts, all_reject_count}）
    hist = json.loads(gb._GATE_STATS_PATH.read_text(encoding="utf-8"))
    assert isinstance(hist, list) and len(hist) == 3
    assert hist[-1]["all_reject_count"] == 3
    assert hist[-1]["period"] == "2026-09-22"
    assert {"period", "ts", "all_reject_count"} <= set(hist[-1].keys())


def test_p2_below_threshold_no_fallback(bridge_env) -> None:
    """仅 2 个连续全拒期 -> 不回退，返回空（维持现行为）。"""
    gb = bridge_env
    cards = [_below_card(f"DC-{k}", k) for k in ("K1", "K2", "K3")]
    for day in ("2026-09-20", "2026-09-21"):
        _write_latest(gb, day, cards)
        out = gb._load_cards_by_knob(("K1", "K2", "K3"), fallback_enabled=True)
    assert out == []
    hist = json.loads(gb._GATE_STATS_PATH.read_text(encoding="utf-8"))
    assert hist[-1]["all_reject_count"] == 2


def test_p2_edge_card_resets_streak(bridge_env) -> None:
    """任一卡 EDGE -> 计数清零，回退失效（EDGE 卡走正常路径）。"""
    gb = bridge_env
    cards = [_below_card(f"DC-{k}", k) for k in ("K1", "K2", "K3")]
    for day in ("2026-09-20", "2026-09-21", "2026-09-22"):
        _write_latest(gb, day, cards)
        gb._load_cards_by_knob(("K1", "K2", "K3"), fallback_enabled=True)

    # 第 4 期：K5 出现一张 EDGE 卡 -> 全拒窗口清零；K1~K3 仍无 EDGE -> 正常路径为空
    _write_latest(
        gb,
        "2026-09-23",
        cards + [{"card_id": "DC-K5-OK", "knob": "K5", "gate_verdict": VERDICT_EDGE}],
    )
    out = gb._load_cards_by_knob(("K1", "K2", "K3"), fallback_enabled=True)
    assert out == []
    hist = json.loads(gb._GATE_STATS_PATH.read_text(encoding="utf-8"))
    assert hist[-1]["all_reject_count"] == 0


def test_p2_k5_training_path_unaffected_by_fallback(bridge_env) -> None:
    """全拒回退仅作用于推理路径（knobs 含 K1）；K5 训练读取不受影响。"""
    gb = bridge_env
    cards = [_below_card(f"DC-{k}", k) for k in ("K1", "K2", "K3")]
    for day in ("2026-09-20", "2026-09-21", "2026-09-22"):
        _write_latest(gb, day, cards)
        gb._load_cards_by_knob(("K1", "K2", "K3"), fallback_enabled=True)
    assert gb._load_cards_by_knob(("K5",)) == []


def test_p2_expired_card_excluded_from_fallback(bridge_env) -> None:
    """过期卡不参与兜底（fail-closed）：对应 knob 缺位，兜底只回退未过期卡。"""
    gb = bridge_env
    cards = [
        _below_card("DC-K1", "K1"),
        {**_below_card("DC-K2", "K2"), "valid_until": "2000-01-01T00:00:00+08:00"},
        _below_card("DC-K3", "K3"),
    ]
    for day in ("2026-09-20", "2026-09-21", "2026-09-22"):
        _write_latest(gb, day, cards)
        out = gb._load_cards_by_knob(("K1", "K2", "K3"), fallback_enabled=True)
    assert sorted(c["knob"] for c in out) == ["K1", "K3"]


# ---------------------------------------------------------------------------
# P-4 · 观察类建议只记录、不入 pending 队列
# ---------------------------------------------------------------------------
@pytest.fixture()
def sl_env(tmp_path, monkeypatch):
    """隔离 self_learning 的历史/观察台账路径（全部指向 tmp）。"""
    monkeypatch.setattr(
        sl, "_OBSERVATION_LOG_PATH", tmp_path / "self_learning_observations.jsonl"
    )
    monkeypatch.setattr(
        sl, "_SUGGESTION_HISTORY_PATH", tmp_path / "suggestion_history.json"
    )
    monkeypatch.setattr(sl, "_HISTORY_PATH", tmp_path / "learning_history.json")
    return sl


def test_p4_observation_recorded_but_not_queued(sl_env) -> None:
    """观察类建议写入 observations.jsonl 且不入 suggestion_history。"""
    system = sl.SelfLearningSystem()

    obs_sug = sl.OptimizationSuggestion(
        category="polarization_state",
        priority=sl.SuggestionPriority.REGULAR,
        title="偏振状态: 无回复力（i.i.d. 常态）",
        description="Layer D 只读读数，描述性洞察，非可落地动作。",
        confidence_level=0.85,
        reasoning="Layer D 读数",
        source_metrics={"restoring_force_verdict": "none", "period": "2026-09-22"},
    )
    actionable_sug = sl.OptimizationSuggestion(
        category="parameter_n_estimators",
        priority=sl.SuggestionPriority.REGULAR,
        title="调参建议",
        description="Top-8 轻度低于基线，适度增加树数。",
        parameter_name="n_estimators",
        recommended_value=120.0,
        confidence_level=0.60,
    )
    system._persist_suggestions([obs_sug, actionable_sug])

    # 观察类不入队列；可落地类正常入队
    cats = [r.get("category") for r in system.suggestion_history]
    assert "polarization_state" not in cats
    assert "parameter_n_estimators" in cats

    # 观察台账已按 {ts, period, category, payload} 追加
    log_path = sl._OBSERVATION_LOG_PATH
    assert log_path.exists()
    entries = [
        json.loads(line)
        for line in log_path.read_text(encoding="utf-8").strip().splitlines()
    ]
    assert len(entries) == 1
    assert entries[0]["category"] == "polarization_state"
    assert entries[0]["period"] == "2026-09-22"
    assert {"ts", "period", "category", "payload"} <= set(entries[0].keys())
    assert entries[0]["payload"]["title"].startswith("偏振状态")

    # apply_suggestion 无法按类别找到该观察建议（永不被消费）
    res = system.apply_suggestion(category="polarization_state")
    assert res.get("applied") is False


def test_p4_observation_categories_constant_matches_generators(sl_env) -> None:
    """OBSERVATION_CATEGORIES 必须等于观察类 category 的单一真源（结构性断言）。

    2026-10-02 修正：原实现硬编码 6 项期望字面量。生产侧随 09-27~10-01 接线增长到 9 项后
    （新增 process_integrity / deviation_trajectory / orientation_head_shadow），该断言必然失败，
    且它无法表达真实约束——「新增观察类必须登记在单一真源」。改为与真源常量比对：
    今后新增观察类只需在 OBSERVATION_GENERATOR_CATEGORIES 登记一次，生产与测试同时满足。
    """
    assert sl.OBSERVATION_CATEGORIES == frozenset(sl.OBSERVATION_GENERATOR_CATEGORIES)
    # 真源内不得重复登记（tuple 重复会让 frozenset 静默变小而不报错）
    assert len(sl.OBSERVATION_CATEGORIES) == len(sl.OBSERVATION_GENERATOR_CATEGORIES)
    # 方向卡子集必须是全集真子集：防止 observe_cats 副本再次漂移出全集之外
    assert sl._DIRECTION_CARD_OBSERVE_CATEGORIES < sl.OBSERVATION_CATEGORIES
    assert sl._DIRECTION_CARD_OBSERVE_CATEGORIES == frozenset(
        {
            "short_window_break",
            "changepoint_insight",
            "polarization_state",
            "direction_arbiter",
            "regime_exploiter",
            "local_state_kinetics",
        }
    )


def test_p4_observation_categories_not_leaked_into_advisory_only(sl_env) -> None:
    """观察类与 advisory_only 类互斥：advisory 类别绝不落进纯观察集合（否则无人消费）。"""
    assert not (sl.OBSERVATION_CATEGORIES & sl.ADVISORY_ONLY_CATEGORIES)


def test_p4_observation_log_failure_never_crashes(sl_env, tmp_path, monkeypatch) -> None:
    """观察台账写失败（如路径指向目录）时仅降级，不入队也不抛出。"""
    system = sl.SelfLearningSystem()
    bad_dir = tmp_path / "obs_is_a_dir"
    bad_dir.mkdir()
    monkeypatch.setattr(sl, "_OBSERVATION_LOG_PATH", bad_dir)
    obs_sug = sl.OptimizationSuggestion(
        category="direction_arbiter",
        priority=sl.SuggestionPriority.REGULAR,
        title="方向裁决读数",
        description="描述性",
    )
    system._persist_suggestions([obs_sug])  # 不应抛出
    assert system.suggestion_history == []


# ---------------------------------------------------------------------------
# P-5 · 融合策略影子门控
# ---------------------------------------------------------------------------
def test_p5_promotion_disabled_by_default_and_safe_fallback(tmp_path) -> None:
    """promote_to_production：缺省 False；文件缺失/损坏/结构异常一律 False。"""
    # 配置文件不存在 -> False（影子）
    assert wwf.is_promotion_enabled(tmp_path / "nope.json") is False

    cfg = tmp_path / "scheduler_config_v8.json"
    # 显式 False
    cfg.write_text(
        json.dumps({"fusion_action": {"promote_to_production": False}}),
        encoding="utf-8",
    )
    assert wwf.is_promotion_enabled(cfg) is False
    # 字段缺失
    cfg.write_text(json.dumps({"fusion_action": {}}), encoding="utf-8")
    assert wwf.is_promotion_enabled(cfg) is False
    # fusion_action 不是 dict
    cfg.write_text(json.dumps({"fusion_action": "yes"}), encoding="utf-8")
    assert wwf.is_promotion_enabled(cfg) is False
    # JSON 损坏
    cfg.write_text("{not-json", encoding="utf-8")
    assert wwf.is_promotion_enabled(cfg) is False
    # 管理员显式开启
    cfg.write_text(
        json.dumps({"fusion_action": {"promote_to_production": True}}),
        encoding="utf-8",
    )
    assert wwf.is_promotion_enabled(cfg) is True


def _stub_vote_prob() -> tuple[dict, dict]:
    vote_topk = {p: [1, 2, 3, 4, 5, 6, 7, 8] for p in wwf.POSITION_NAMES}
    prob_avg = {
        p: {"top_k": [2, 3, 4, 5, 6, 7, 8, 9], "probs": [0.1] * 10}
        for p in wwf.POSITION_NAMES
    }
    return vote_topk, prob_avg


def test_p5_shadow_mode_strips_promotion_markers(tmp_path, monkeypatch) -> None:
    """promote=False（默认）时策略仅影子消费：提权标记被剥离、结果正常产出。"""
    cfg = tmp_path / "scheduler_config_v8.json"
    cfg.write_text(
        json.dumps({"fusion_action": {"promote_to_production": False}}),
        encoding="utf-8",
    )
    monkeypatch.setattr(wwf, "_SCHEDULER_CONFIG_PATH", cfg)
    vote_topk, prob_avg = _stub_vote_prob()

    policy = {
        "choice": "prob_avg",
        "promote": True,
        "promote_to_production": True,
        "source_suggestion_id": "SUG-TEST",
    }
    final, label = wwf._consume_policy(vote_topk, prob_avg, policy)
    assert label == "prob_avg"
    assert all(len(v) == 8 for v in final.values())
    # 提权标记被剥离 -> 任何消费方都无法据此把影子结果落生产
    assert "promote" not in policy
    assert "promote_to_production" not in policy


def test_p5_admin_enabled_keeps_policy_semantics(tmp_path, monkeypatch) -> None:
    """管理员显式开启时不剥离标记（允许提权语义），消费行为不变。"""
    cfg = tmp_path / "scheduler_config_v8.json"
    cfg.write_text(
        json.dumps({"fusion_action": {"promote_to_production": True}}),
        encoding="utf-8",
    )
    monkeypatch.setattr(wwf, "_SCHEDULER_CONFIG_PATH", cfg)
    vote_topk, prob_avg = _stub_vote_prob()

    policy = {"choice": "blend", "promote": True}
    final, label = wwf._consume_policy(vote_topk, prob_avg, policy)
    assert label == "blend"
    assert policy.get("promote") is True
    assert all(len(v) == 8 for v in final.values())


def test_p2_fallback_disabled_by_default(bridge_env) -> None:
    """【O-7/Q-20】fallback_cards_enabled 默认 OFF：streak>=3 也不放行（铁律优先）。"""
    gb = bridge_env
    cards = [_below_card(f"DC-{k}", k) for k in ("K1", "K2", "K3")]
    out: list[dict] = []
    for day in ("2026-09-20", "2026-09-21", "2026-09-22"):
        _write_latest(gb, day, cards)
        out = gb._load_cards_by_knob(("K1", "K2", "K3"))  # 缺省 fallback_enabled=False
    assert out == [], "默认 OFF 下即便 streak>=3 也不得放行兜底卡"
    # 计数仍持久化（观测不断，只是不放行）
    hist = json.loads(gb._GATE_STATS_PATH.read_text(encoding="utf-8"))
    assert hist[-1]["all_reject_count"] == 3
    # 显式启用后同一状态即放行
    _write_latest(gb, "2026-09-23", cards)
    out_on = gb._load_cards_by_knob(("K1", "K2", "K3"), fallback_enabled=True)
    assert sorted(c["knob"] for c in out_on) == ["K1", "K2", "K3"]
