"""P-3 验收：by_model boost/degrade 双向可达性（单位置 0.80 基线）。

根因回顾：旧实现用 5-of-5 复合天花板基线 1-(1-0.80)^5 ≈ 0.99968 ——
  * boost 需 wilson_lower > 0.99968 → 闭式 lower(n,n)=n/(n+3.8416) → n≥12002（≈33 年）不可达；
  * degrade 用上界 hi < baseline → 任一次 miss 即过触发。
修复后（P-3）：
  * 基线 = 单位置 Top-8 覆盖率 0.80（_BY_MODEL_P），与逐臂 Wilson 区间同量纲；
  * boost   判 wilson_lower >= 0.80；
  * degrade 判 wilson_lower <  0.80。
本文件全部用合成臂（直接调用 sync_experience_replay_policy，merit_ledger 被 monkeypatch），
不依赖真实生产模型/数据，无生产副作用。

数值说明（与任务书验证口径的偏差，见报告）：
  Wilson 95% 下界在 n=200、rate=0.85 时 ≈ 0.7939 < 0.80（不满足 lo>=0.80），
  故 boost 可达性用例取 n=200/rate=0.88（lo≈0.828）与 n=500/rate=0.85（lo≈0.816）。
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.core.learning import experience_replay as er

BASELINE = er._BY_MODEL_BASELINE  # = 0.80（单位置基线）


def _arm(hits: int, n: int, credible: bool = True) -> dict:
    """由 Wilson 公式构造 by_model 臂统计（不硬编码 lo/hi，避免实现漂移导致测试脆弱）。"""
    center, lo, hi = er._wilson(hits, n)
    return {
        "deployments": n,
        "hits": hits,
        "oos_hit_rate": round(center, 4),
        "wilson_lower": round(lo, 4),
        "wilson_upper": round(hi, 4),
        "credible": credible,
    }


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


def _sync(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, by_model: dict) -> dict:
    monkeypatch.setattr(er, "merit_ledger", lambda **kw: _fake_ledger(by_model))
    out = tmp_path / "policy.json"
    assert er.sync_experience_replay_policy(path=out) is True
    return json.loads(out.read_text(encoding="utf-8"))


# ── 基线口径 ─────────────────────────────────────────────────────────────
def test_baseline_is_per_position_not_compound() -> None:
    """P-3 核心：基线必须为单位置 0.80，而非 5-of-5 复合天花板 ≈0.99968。"""
    assert er._BY_MODEL_P == 0.80
    assert BASELINE == pytest.approx(0.80)
    assert BASELINE < 0.99  # 旧复合基线 ≈0.99968 不得回归


# ── boost 可达性 ─────────────────────────────────────────────────────────
def test_boost_reachable_n200_rate088(tmp_path, monkeypatch) -> None:
    """n=200, rate=0.88 → wilson_lower≈0.828 >= 0.80 → boost 可达。"""
    _center, lo, _hi = er._wilson(176, 200)
    assert lo >= BASELINE, "用例前提：n=200/rate=0.88 的 Wilson 下界应 >= 0.80"
    data = _sync(monkeypatch, tmp_path, {"stacking": _arm(176, 200)})
    boosts = [d for d in data["decisions"] if d.get("action") == "boost"]
    assert len(boosts) == 1
    assert boosts[0]["dim"] == "model"
    assert boosts[0]["name"] == "stacking"
    assert boosts[0]["weight_adjust"] > 0
    assert all(d.get("action") != "degrade" for d in data["decisions"])


def test_boost_reachable_n500_rate085(tmp_path, monkeypatch) -> None:
    """n=500, rate=0.85 → wilson_lower≈0.816 >= 0.80 → boost 可达（真实样本量）。"""
    _center, lo, _hi = er._wilson(425, 500)
    assert lo >= BASELINE, "用例前提：n=500/rate=0.85 的 Wilson 下界应 >= 0.80"
    data = _sync(monkeypatch, tmp_path, {"copula": _arm(425, 500)})
    assert any(d.get("action") == "boost" and d.get("name") == "copula" for d in data["decisions"])


def test_boundary_lo_equals_baseline_boosts(tmp_path, monkeypatch) -> None:
    """边界：lo 恰等于基线（lo>=baseline）→ boost（幅值落在 0.02 下限）。"""
    bm = {
        "y": {
            "deployments": 20,
            "hits": 19,
            "wilson_lower": 0.80,
            "wilson_upper": 1.0,
            "credible": True,
        }
    }
    data = _sync(monkeypatch, tmp_path, bm)
    assert any(d.get("action") == "boost" and d.get("name") == "y" for d in data["decisions"])


# ── degrade 可达性 ───────────────────────────────────────────────────────
def test_degrade_reachable_n200_rate060(tmp_path, monkeypatch) -> None:
    """n=200, rate=0.60 → wilson_lower≈0.531 < 0.80 → degrade 可达（真实样本量）。"""
    _center, lo, _hi = er._wilson(120, 200)
    assert lo < BASELINE, "用例前提：n=200/rate=0.60 的 Wilson 下界应 < 0.80"
    data = _sync(monkeypatch, tmp_path, {"hmm": _arm(120, 200)})
    degrades = [d for d in data["decisions"] if d.get("action") == "degrade"]
    assert len(degrades) == 1
    assert degrades[0]["dim"] == "model"
    assert degrades[0]["name"] == "hmm"
    assert degrades[0]["weight_adjust"] < 0
    assert all(d.get("action") != "boost" for d in data["decisions"])


def test_good_arm_not_degraded(tmp_path, monkeypatch) -> None:
    """明确好的臂（n=500/rate=0.85，lo≈0.816）不得被 degrade（旧上界过敏问题已修）。"""
    _center, lo, _hi = er._wilson(425, 500)
    assert lo >= BASELINE
    data = _sync(monkeypatch, tmp_path, {"stacking": _arm(425, 500)})
    assert all(d.get("action") != "degrade" for d in data["decisions"])
    assert any(d.get("action") == "boost" for d in data["decisions"])


# ── 护栏 ────────────────────────────────────────────────────────────────
def test_not_credible_arm_no_decision(tmp_path, monkeypatch) -> None:
    """credible=False（样本量不足）的臂不产生任何决策。"""
    data = _sync(
        monkeypatch,
        tmp_path,
        {"weak": {"deployments": 2, "hits": 2, "wilson_lower": 0.85, "wilson_upper": 1.0, "credible": False}},
    )
    assert data["decisions"] == []


def test_boost_not_applicable_flag_false_for_default_baseline(tmp_path, monkeypatch) -> None:
    """默认单位置 0.80 基线下，boost 事实可达 → by_model_boost_not_applicable 应为 False。"""
    data = _sync(monkeypatch, tmp_path, {"stacking": _arm(176, 200)})
    assert data["by_model_boost_not_applicable"] is False
