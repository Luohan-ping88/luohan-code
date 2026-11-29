#!/usr/bin/env python3
"""
PL5 本轮回放修复隔离回归测试（2026-08-27）

覆盖本轮审计修复的核心不变量；全部在临时目录运行，不依赖任何运行进程文件
（latest.json / pkl / src/logs/experience_replay），可安全在任意时刻执行。

运行：
    cd F:/PL5 && venv/Scripts/python.exe -m pytest tests/test_session_fixes.py -q
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.core.constants import (
    DEFAULT_TOP_K,
    MIN_DEPLOYMENTS,
    STACKING_MIN_PROB,
    STACKING_MIN_RATIO,
)
from src.core.learning import experience_replay as er
from src.core.models.enhanced_predictor import FeatureContractError
from src.core.utils.atomic_io import atomic_write_json, atomic_write_text


# ── 1. 常量值（审计收敛，防止字面量漂移）────────────────────────────
def test_constants_values():
    assert STACKING_MIN_PROB == 0.04
    assert STACKING_MIN_RATIO == 0.30
    assert MIN_DEPLOYMENTS == 3
    assert DEFAULT_TOP_K == 8


# ── 2. 原子写：内容正确 + 无残留临时文件 ────────────────────────────
def test_atomic_write_json_roundtrip(tmp_path):
    p = tmp_path / "a.json"
    atomic_write_json(p, {"k": [1, 2, 3], "v": "中文"})
    assert json.loads(p.read_text(encoding="utf-8")) == {"k": [1, 2, 3], "v": "中文"}
    # 不应残留 .tmp 中间文件
    assert not list(tmp_path.glob("*.tmp"))


def test_atomic_write_text_roundtrip(tmp_path):
    p = tmp_path / "b.txt"
    atomic_write_text(p, "hello")
    assert p.read_text(encoding="utf-8") == "hello"
    assert not list(tmp_path.glob("*.tmp"))


# ── 3. HIGH-1：FeatureContractError 真实可导入且为 Exception 子类 ────
def test_feature_contract_error_importable():
    assert issubclass(FeatureContractError, Exception)


# ── 4. HIGH-2：merit_ledger.by_model 按「部署」计数（非按位置）───────
_POSITIONS = ["wan", "qian", "bai", "shi", "ge"]


def _build_deployment(period: int, digits):
    """构造一次预测快照 + 对账记录，使每个位置每个模型都命中真实 digit。"""
    per_model_topk = {}
    hit_results = {}
    for i, pos in enumerate(_POSITIONS):
        d = digits[i]
        # 每个模型 Top-8 都包含真实 digit，保证命中
        per_model_topk[pos] = {
            "stacking": [d] + [(d + j + 1) % 10 for j in range(7)],
            "copula": [d] + [(d + j + 2) % 10 for j in range(7)],
        }
        hit_results[pos] = {"top8_hit": True}
    return period, digits, per_model_topk, hit_results


def _seed_deployments(tmp_path, n, monkeypatch):
    # 【2026-09-27 修复】原为直接赋值 er._PREDICTION_FILE = ...，不随用例结束恢复，
    # 会泄漏到后续收集的 tests/unit/* 用例（production_write_isolation 断言其保持
    # 生产只读身份而失败）。改 monkeypatch 自动还原。
    monkeypatch.setattr(er, "_PREDICTION_FILE", tmp_path / "replay.jsonl")
    for i in range(n):
        period = 2026001 + i
        digits = [(i + p) % 10 for p in range(5)]
        p, actual, pmtk, hr = _build_deployment(period, digits)
        er.record_prediction(
            run_id="r", cycle="c", target_period=p,
            used_features={}, per_strategy_topk={},
            actual_outcome=actual, per_model_topk=pmtk,
        )
        er.record_prediction_outcome(
            target_period=p, actual_outcome=actual, hit_results=hr,
        )


def test_by_model_two_deployments_not_credible(tmp_path, monkeypatch):
    _seed_deployments(tmp_path, 2, monkeypatch)
    ledger = er.merit_ledger()
    bm = ledger["by_model"]
    assert bm["stacking"]["deployments"] == 2
    assert bm["stacking"]["hits"] == 2  # 每部署都命中
    assert bm["copula"]["deployments"] == 2
    # 2 部署 < min_deployments(3) => 不可信（护栏生效）
    assert bm["stacking"]["credible"] is False


def test_by_model_three_deployments_credible(tmp_path, monkeypatch):
    _seed_deployments(tmp_path, 3, monkeypatch)
    ledger = er.merit_ledger()
    bm = ledger["by_model"]
    assert bm["stacking"]["deployments"] == 3
    # 3 部署 >= min_deployments(3) => 可信
    assert bm["stacking"]["credible"] is True


# ── 5. A4：record_prediction_outcome 去重（同周期二次写入返回 False）─
def test_outcome_dedup(tmp_path, monkeypatch):
    monkeypatch.setattr(er, "_PREDICTION_FILE", tmp_path / "replay.jsonl")
    ok1 = er.record_prediction_outcome(
        target_period=999, actual_outcome=[1, 2, 3, 4, 5],
        hit_results={"wan": {"top8_hit": True}},
    )
    ok2 = er.record_prediction_outcome(
        target_period=999, actual_outcome=[1, 2, 3, 4, 5],
        hit_results={"wan": {"top8_hit": True}},
    )
    assert ok1 is True
    assert ok2 is False  # 已记录，跳过
