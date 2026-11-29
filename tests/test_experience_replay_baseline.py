"""SG-17 → P-3 经验回放 by_model 基线口径验收（T09 → P-3 修订）。

【P-3 修订说明】原文件锁定的是 SG-17 的 5-of-5 复合天花板基线（≈0.99968）行为；
P-3 判定该基线双向失真（boost 需 n≥12002 不可达 / degrade 上界任一 miss 即过触发），
门控基线改回单位置 Top-8 覆盖率 0.80（与逐臂 Wilson 区间同量纲），判定统一用下界：
  boost   判 wilson_lower >= 0.80
  degrade 判 wilson_lower <  0.80
本文件按新契约重写，验收要点对应关系：
  #1 口径留痕（baseline_scope/value 记录单位置基线）
  #2 boost 可达（n=16 全胜 → boost；旧契约断言其不可达，已随 P-3 反转）
  #3 wilson_lower 单调性断言 n=11/15/16
  #4 degrade 可达（11/12 → 下界判定）+ boost_not_applicable 标志随基线取值联动
  #5 六模型战绩相同 → 等幅同向（相对净偏置为零）
  #6 判定结构验证（lo>=→boost / lo<→degrade 全划分）
  #7 历史存档键不改写 + merit_ledger 记录 baseline_scope/value
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path


sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.core.learning import experience_replay as er


def _fake_ledger(by_model: dict) -> dict:
    return {
        "schema_version": "x",
        "generated_at": "t",
        "min_deployments": 3,
        "k": 8,
        "by_feature_group": {},
        "by_strategy": {},
        "by_model": by_model,
        "notes": [],
    }


def test_p3_baseline_scope_recorded(tmp_path, monkeypatch) -> None:
    # #1 口径留痕：baseline_value = 单位置 0.80（非复合天花板 0.99968）
    bm = {
        "stacking": {
            "deployments": 11, "hits": 11, "wilson_lower": 0.7412,
            "wilson_upper": 1.0, "credible": True,
        }
    }
    monkeypatch.setattr(er, "merit_ledger", lambda **kw: _fake_ledger(bm))
    out = tmp_path / "policy.json"
    assert er.sync_experience_replay_policy(path=out) is True
    data = json.loads(out.read_text(encoding="utf-8"))
    assert abs(data["baseline_value"] - er._BY_MODEL_BASELINE) < 1e-6
    assert abs(er._BY_MODEL_BASELINE - 0.80) < 1e-9
    assert data["baseline_value"] < 0.99  # 旧复合天花板 ≈0.99968 不得回归
    assert "per-position" in data["baseline_scope"]
    # 历史存档键保留（未改写）
    assert "baseline" in data


def test_p3_boost_reachable_n16_allwin(tmp_path, monkeypatch) -> None:
    # #2 boost 可达（旧契约此用例断言"不可达"，P-3 反转）：n=16 全胜，
    # wilson_lower ≈ 0.8064 >= 0.80 → boost（幅值 (0.8064-0.80)*0.5≈0.0032 → 0.02 下限）。
    bm = {
        "stacking": {
            "deployments": 16, "hits": 16, "wilson_lower": 0.8064,
            "wilson_upper": 1.0, "credible": True,
        }
    }
    monkeypatch.setattr(er, "merit_ledger", lambda **kw: _fake_ledger(bm))
    out = tmp_path / "policy.json"
    er.sync_experience_replay_policy(path=out)
    data = json.loads(out.read_text(encoding="utf-8"))
    boosts = [d for d in data["decisions"] if d.get("action") == "boost"]
    assert len(boosts) == 1
    assert boosts[0]["name"] == "stacking"
    assert boosts[0]["weight_adjust"] == 0.02  # max(0.02, ~0.003) 下限截断


def test_p3_wilson_monotonicity() -> None:
    # #3 wilson_lower 单调性断言 n=11/15/16
    lo11 = er._wilson(11, 11)[1]
    lo15 = er._wilson(15, 15)[1]
    lo16 = er._wilson(16, 16)[1]
    assert abs(lo11 - 0.7412) < 1e-3
    assert abs(lo15 - 0.7961) < 1e-3
    assert abs(lo16 - 0.8064) < 1e-3
    assert lo11 < lo15 < lo16


def test_p3_degrade_reachable_lower_bound(tmp_path, monkeypatch) -> None:
    # #4 degrade 可达（下界判定）：11/12 的 wilson_lower ≈ 0.6461 < 0.80 → degrade。
    # 幅值 = (0.80 - lo)*0.5 ≈ 0.077（在 [0.02, 0.08] 内，不截断）。
    _hits, _n = 11, 12
    _center, _lo, _hi = er._wilson(_hits, _n)
    assert _lo < er._BY_MODEL_BASELINE, "用例前提：11/12 的 wilson_lower 须低于 by_model 基线"
    bm = {
        "stacking": {
            "deployments": _n, "hits": _hits, "wilson_lower": round(_lo, 4),
            "wilson_upper": round(_hi, 4), "credible": True,
        }
    }
    monkeypatch.setattr(er, "merit_ledger", lambda **kw: _fake_ledger(bm))
    out = tmp_path / "policy.json"
    er.sync_experience_replay_policy(path=out)
    data = json.loads(out.read_text(encoding="utf-8"))
    dg = [d for d in data["decisions"] if d.get("action") == "degrade"]
    assert len(dg) == 1
    assert dg[0]["dim"] == "model"
    assert dg[0]["name"] == "stacking"
    _expected = -round(min(0.08, max(0.02, (er._BY_MODEL_BASELINE - _lo) * 0.5)), 3)
    assert dg[0]["weight_adjust"] == _expected
    # 同一战绩不产生 boost
    assert all(d.get("action") != "boost" for d in data["decisions"])


def test_p3_boost_not_applicable_flag_tracks_baseline(tmp_path, monkeypatch) -> None:
    # #4-b boost_not_applicable 标志随基线联动：默认单位置 0.80 基线 → False（boost 可达）。
    bm = {
        "stacking": {
            "deployments": 16, "hits": 16, "wilson_lower": 0.8064,
            "wilson_upper": 1.0, "credible": True,
        }
    }
    monkeypatch.setattr(er, "merit_ledger", lambda **kw: _fake_ledger(bm))
    out = tmp_path / "policy.json"
    er.sync_experience_replay_policy(path=out)
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["by_model_boost_not_applicable"] is False
    # 显式传入复合天花板基线(>=0.999)时，标志恢复 True（历史兼容语义）
    er.sync_experience_replay_policy(path=out, baseline_value=1.0 - (1.0 - 0.80) ** 5)
    data2 = json.loads(out.read_text(encoding="utf-8"))
    assert data2["by_model_boost_not_applicable"] is True


def test_p3_identical_stats_uniform_adjustment(tmp_path, monkeypatch) -> None:
    # #5 六模型战绩相同 → 等幅同向调整（相对净偏置为零：模型间相对权重不变）。
    models = ["stacking", "hmm", "copula", "bsts", "mamba", "itransformer"]
    bm = {
        m: {
            "deployments": 11, "hits": 11, "wilson_lower": 0.7412,
            "wilson_upper": 1.0, "credible": True,
        }
        for m in models
    }
    monkeypatch.setattr(er, "merit_ledger", lambda **kw: _fake_ledger(bm))
    out = tmp_path / "policy.json"
    er.sync_experience_replay_policy(path=out)
    data = json.loads(out.read_text(encoding="utf-8"))
    assert len(data["decisions"]) == 6
    actions = {d["action"] for d in data["decisions"]}
    adjustments = {d["weight_adjust"] for d in data["decisions"]}
    assert len(actions) == 1  # 全部同向
    assert len(adjustments) == 1  # 全部等幅 → 相对权重不变


def test_p3_decision_partition_structure(tmp_path, monkeypatch) -> None:
    # #6 判定结构：lo>=0.80 → boost（边界含等号）；lo<0.80 → degrade；credible=False → 无决策。
    # (a) lo=0.99999 → boost
    bm = {
        "x": {
            "deployments": 100, "hits": 100, "wilson_lower": 0.99999,
            "wilson_upper": 1.0, "credible": True,
        }
    }
    monkeypatch.setattr(er, "merit_ledger", lambda **kw: _fake_ledger(bm))
    out = tmp_path / "policy.json"
    er.sync_experience_replay_policy(path=out)
    data = json.loads(out.read_text(encoding="utf-8"))
    assert any(d["action"] == "boost" and d["name"] == "x" for d in data["decisions"])

    # (b) lo=0.80（恰等于基线，>=）→ boost；旧契约此为"中性无决策"，P-3 全划分后为 boost
    bm2 = {
        "y": {
            "deployments": 20, "hits": 19, "wilson_lower": 0.80,
            "wilson_upper": 1.0, "credible": True,
        }
    }
    monkeypatch.setattr(er, "merit_ledger", lambda **kw: _fake_ledger(bm2))
    er.sync_experience_replay_policy(path=out)
    data2 = json.loads(out.read_text(encoding="utf-8"))
    assert any(d.get("action") == "boost" and d.get("name") == "y" for d in data2["decisions"])

    # (c) lo 恰低于基线 → degrade
    bm3 = {
        "z": {
            "deployments": 20, "hits": 19, "wilson_lower": 0.7999,
            "wilson_upper": 1.0, "credible": True,
        }
    }
    monkeypatch.setattr(er, "merit_ledger", lambda **kw: _fake_ledger(bm3))
    er.sync_experience_replay_policy(path=out)
    data3 = json.loads(out.read_text(encoding="utf-8"))
    assert any(d.get("action") == "degrade" and d.get("name") == "z" for d in data3["decisions"])


def test_p3_historical_keys_preserved(tmp_path, monkeypatch) -> None:
    # #7 历史存档键不改写：输出仍含原有键
    bm = {
        "stacking": {
            "deployments": 11, "hits": 11, "wilson_lower": 0.7412,
            "wilson_upper": 1.0, "credible": True,
        }
    }
    monkeypatch.setattr(er, "merit_ledger", lambda **kw: _fake_ledger(bm))
    out = tmp_path / "policy.json"
    er.sync_experience_replay_policy(path=out)
    data = json.loads(out.read_text(encoding="utf-8"))
    for k in (
        "decisions", "updated_at", "generated_by", "min_deployments", "baseline",
        "baseline_scope", "baseline_value", "by_model_boost_not_applicable",
    ):
        assert k in data


def test_p3_merit_ledger_records_baseline() -> None:
    # #7 可解释留痕：merit_ledger 输出含 by_model_baseline_scope/value
    src = Path(er.__file__).read_text(encoding="utf-8")
    assert "by_model_baseline_scope" in src
    assert "by_model_baseline_value" in src


# ---------------------------------------------------------------------------
# 【B1 期级置信度落账】record_prediction(period_confidence=...) 可选参数
# ---------------------------------------------------------------------------


def test_b1_period_confidence_recorded(tmp_path, monkeypatch) -> None:
    """period_confidence 传入时写入快照字段（B1 落账）。"""
    monkeypatch.setattr(er, "_PREDICTION_FILE", tmp_path / "prediction_records.jsonl")
    ok = er.record_prediction(
        run_id="pred-1", cycle="2026-09-19", target_period=2026300,
        used_features={}, per_strategy_topk={"ensemble": {"wan": [1, 2]}},
        period_confidence={"mean8": 0.78, "min8": 0.72, "prod8": 0.30},
    )
    assert ok is True
    rec = json.loads((tmp_path / "prediction_records.jsonl").read_text(encoding="utf-8").splitlines()[0])
    assert rec["period_confidence"] == {"mean8": 0.78, "min8": 0.72, "prod8": 0.30}


def test_b1_period_confidence_absent_by_default(tmp_path, monkeypatch) -> None:
    """period_confidence 缺省（None）→ 快照不含该字段（旧行为逐字节兼容）。"""
    monkeypatch.setattr(er, "_PREDICTION_FILE", tmp_path / "prediction_records.jsonl")
    er.record_prediction(
        run_id="pred-2", cycle="2026-09-19", target_period=2026301,
        used_features={}, per_strategy_topk={"ensemble": {"wan": [1, 2]}},
    )
    rec = json.loads((tmp_path / "prediction_records.jsonl").read_text(encoding="utf-8").splitlines()[0])
    assert "period_confidence" not in rec
