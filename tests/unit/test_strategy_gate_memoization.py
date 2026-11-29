"""2026-09-25 告警治理·方案C：生产注入门槛判定记忆化的回归测试。

约束：零数值影响 —— _resolve_selected_strategy_config() 的返回值与分支行为逐位不变，
只是把同一周期内 6 次重复判定（3 个任务 × 2 次）合并为 1 次判定 + 最多 1 条 WARNING。
"""

import json
import os

import pytest

import src.app.auto_scheduler_v8 as scheduler_module

NEEDLE = "未通过生产注入门槛"


def _write_ds(logs_dir, **overrides):
    payload = {
        "best_strategy": "candidate",
        "robust": True,
        "margin_robust": False,
        "selection_basis": "consensus_winner",
        "cross_window_analysis": {
            "n_windows": 5,
            "min_wins_for_consensus": 3,
            "eps": 0.005,
            "winner": "candidate",
            "winner_mean": 0.817,
            "runner_mean": 0.8297,
            "margin": -0.0127,
            "ranked": [["candidate", 0.817, 3], ["other", 0.8297, 1]],
            "aggregate": {
                "candidate": {"mean": 0.817, "wins": 3, "n_windows": 5},
                "other": {"mean": 0.8297, "wins": 1, "n_windows": 5},
            },
        },
    }
    payload.update(overrides)
    path = logs_dir / "deep_strategy_optimization.json"
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return path


@pytest.fixture(autouse=True)
def _clean_cache():
    scheduler_module.AutoSchedulerV8._STRATEGY_GATE_CACHE.clear()
    scheduler_module.AutoSchedulerV8._STRATEGY_GATE_SHADOW_SEEN.clear()
    yield
    scheduler_module.AutoSchedulerV8._STRATEGY_GATE_CACHE.clear()
    scheduler_module.AutoSchedulerV8._STRATEGY_GATE_SHADOW_SEEN.clear()


def _warnings(caplog, needle=NEEDLE):
    return [r for r in caplog.records if r.levelname == "WARNING" and needle in r.getMessage()]


def test_gate_rejection_emits_single_warning_for_six_calls(tmp_path, monkeypatch, caplog):
    """同一周期 6 次调用（3 任务 × 2 次）只做 1 次判定 → 只 1 条门槛 WARNING。"""
    monkeypatch.setattr(scheduler_module, "LOGS_DIR", tmp_path)
    _write_ds(tmp_path)
    scheduler = object.__new__(scheduler_module.AutoSchedulerV8)

    with caplog.at_level("DEBUG", logger="PL5.scheduler"):
        results = [scheduler._resolve_selected_strategy_config() for _ in range(6)]

    assert all(r is None for r in results)
    hits = _warnings(caplog)
    assert len(hits) == 1, f"期望 1 条告警, 实得 {len(hits)}: {[h.getMessage() for h in hits]}"
    msg = hits[0].getMessage()
    # 告警信息升级：必须带可诊断字段，且保留原前缀便于 grep
    assert msg.startswith("[策略驱动]")
    assert "margin=-0.0127" in msg
    assert "best_strategy='candidate'" in msg
    assert "windows=5" in msg
    assert "判定=结构性拒绝" in msg


def test_passing_gate_returns_same_config_and_caches(tmp_path, monkeypatch, caplog):
    """门槛通过时返回多尺度融合配置，重复调用命中缓存（返回值一致、无告警）。"""
    monkeypatch.setattr(scheduler_module, "LOGS_DIR", tmp_path)
    monkeypatch.setenv("PL5_USE_FUSED_STRATEGY", "1")
    _write_ds(
        tmp_path,
        margin_robust=True,
        fused_strategy={
            "name": "fused_multiwindow",
            "model_weights": {"stacking": 0.3, "hmm": 0.1, "copula": 0.1,
                              "bsts": 0.1, "mamba": 0.2, "itransformer": 0.2},
            "ensemble_method": "weighted_average",
            "feature_selection": "all",
            "fusion_details": {"dominant_strategy": "candidate"},
        },
    )
    scheduler = object.__new__(scheduler_module.AutoSchedulerV8)

    with caplog.at_level("DEBUG", logger="PL5.scheduler"):
        first = scheduler._resolve_selected_strategy_config()
        second = scheduler._resolve_selected_strategy_config()

    assert first is not None
    assert first["name"] == "fused_multiwindow"
    assert json.dumps(first, sort_keys=True) == json.dumps(second, sort_keys=True)
    assert _warnings(caplog) == []


def test_cache_invalidates_when_file_changes(tmp_path, monkeypatch):
    """文件内容/mtime 变化后缓存必须失效，绝不读到陈旧决策。"""
    monkeypatch.setattr(scheduler_module, "LOGS_DIR", tmp_path)
    monkeypatch.setenv("PL5_USE_FUSED_STRATEGY", "1")
    path = _write_ds(tmp_path)  # margin_robust=False → 拒绝
    scheduler = object.__new__(scheduler_module.AutoSchedulerV8)
    assert scheduler._resolve_selected_strategy_config() is None

    # 改写为「通过」内容并强制改变 mtime
    _write_ds(
        tmp_path,
        margin_robust=True,
        fused_strategy={
            "name": "fused_multiwindow",
            "model_weights": {"stacking": 1.0},
            "ensemble_method": "weighted_average",
            "feature_selection": "all",
        },
    )
    st = os.stat(path)
    os.utime(path, (st.st_atime, st.st_mtime + 5))
    passed = scheduler._resolve_selected_strategy_config()
    assert passed is not None and passed["name"] == "fused_multiwindow"

    # 再改回「拒绝」内容 → 必须重新判定回 None
    _write_ds(tmp_path, margin_robust=False)
    st = os.stat(path)
    os.utime(path, (st.st_atime, st.st_mtime + 5))
    assert scheduler._resolve_selected_strategy_config() is None


def test_b1_shadow_is_readonly(tmp_path, monkeypatch):
    """B1 只读影子：落盘一行对照记录，且不污染生产决策与生产 json。"""
    monkeypatch.setattr(scheduler_module, "LOGS_DIR", tmp_path)
    path = _write_ds(tmp_path)
    before = path.read_bytes()
    scheduler = object.__new__(scheduler_module.AutoSchedulerV8)

    prod_before = scheduler._resolve_selected_strategy_config()
    scheduler._run_strategy_gate_b1_shadow()
    scheduler._run_strategy_gate_b1_shadow()  # 同周期重复调用应去重
    prod_after = scheduler._resolve_selected_strategy_config()

    assert prod_before is None and prod_after is None  # 生产决策未变
    assert path.read_bytes() == before  # 生产 json 未被影子改写

    shadow_file = tmp_path / "strategy_gate_shadow.jsonl"
    rows = [json.loads(x) for x in shadow_file.read_text(encoding="utf-8").split("\n") if x.strip()]
    assert len(rows) == 1
    row = rows[0]
    assert row["margin"] == -0.0127
    assert row["production_would_pass"] is False
    assert row["b1_would_pass"] is True  # winner.wins=3 > runner.wins=1
    assert row["b1_selected_strategy"] == "candidate"  # 无 fused_strategy → 单一稳健选择
    assert row["decision_source"] == "logs/deep_strategy_optimization.json"
