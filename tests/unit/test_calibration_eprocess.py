# -*- coding: utf-8 -*-
"""顺序校准 e-process（SAVCE）数学契约测试（2026-12-18 自主算法构造）。

锁定四条性质：
  1. H0 下资本过程是鞅（E[K_T]=1）；
  2. Ville 不等式给出的连续监看误报率上界（P(max K ≥ 20) ≤ 0.05）；
  3. 阴性对照（过度自信/欠自信）能被快速识别——证明门有区分力，非恒真；
  4. 归档回放幂等 + 观测接线不改 halt。
"""

import json
import math

import numpy as np
import pytest

import src.core.monitor.calibration_drift_guard as cdg
from src.core.monitoring.calibration_eprocess import (
    BET_GRID,
    CalibrationEProcess,
    replay_archive,
    top8_probability,
    update_from_archive,
)


def _run(p_values, y_values, bet_grid=BET_GRID, threshold=20.0):
    ep = CalibrationEProcess(bet_grid=bet_grid, reject_threshold=threshold)
    out = None
    for p, y in zip(p_values, y_values):
        out = ep.update(p, y)
    return ep, out


# ── 1. 鞅性质 ─────────────────────────────────────────────────────────
def test_null_is_martingale_mean_one():
    """H0（y~Bernoulli(p)）下 E[K_T]=1：20k 次蒙特卡洛均值须落在 4 SE 内。"""
    rng = np.random.default_rng(20261218)
    T, reps = 20, 20000
    p = 0.85
    finals = []
    for _ in range(reps):
        ys = rng.binomial(1, p, size=T)
        ep, _ = _run([p] * T, ys)
        finals.append(ep.summary["e_value"])
    finals = np.asarray(finals)
    se = finals.std(ddof=1) / math.sqrt(reps)
    assert abs(finals.mean() - 1.0) <= max(4.0 * se, 0.05), (
        f"E[K_T]={finals.mean():.4f} 偏离 1 超过 4SE({se:.4f})——鞅性质被破坏"
    )


# ── 2. Ville 上界 ─────────────────────────────────────────────────────
def test_ville_false_alarm_bound():
    """连续监看（每步都看）下，P(∃t: K_t ≥ 20) 必须 ≤ α=0.05。"""
    rng = np.random.default_rng(7)
    reps, T = 3000, 200
    hits = 0
    for _ in range(reps):
        ps = rng.uniform(0.75, 0.95, size=T)
        ys = rng.binomial(1, ps)
        ep, _ = _run(ps, ys)
        hits += int(ep.summary["rejected_once"])
    rate = hits / reps
    assert rate <= 0.05, f"误报率 {rate:.3f} > 0.05，Ville 保证被破坏"


# ── 3. 阴性对照：真实漂移必须被抓到 ──────────────────────────────────
def test_detects_overconfidence():
    """模型系统性过度自信（p=0.9 但从不命中）应在 30 步内拒绝。"""
    ep, out = _run([0.9] * 30, [0] * 30)
    assert out["rejected_once"] is True
    assert out["direction"] == "overconfident"
    assert out["log10_e"] > math.log10(20)


def test_detects_underconfidence():
    """模型系统性欠自信（p=0.85 但 100% 命中）应被识别为反方向漂移。

    注意功效不对称：p 越高，(1-p)/s 越小 ⇒ 同样偏差下「欠自信」方向单步信息更少，
    故这里给 60 步（对照过度自信方向 30 步即可拒绝）。
    """
    ep, out = _run([0.85] * 60, [1] * 60)
    assert out["rejected_once"] is True
    assert out["direction"] == "underconfident"


def test_no_false_alarm_on_short_null():
    """短期 H0（30 步）不得拒绝（对照：上面同长度阴性对照必须拒绝）。"""
    rng = np.random.default_rng(3)
    ps = np.full(30, 0.8)
    ys = rng.binomial(1, ps)
    _, out = _run(ps, ys)
    assert out["rejected_once"] is False


# ── 4. 数值稳健性 ─────────────────────────────────────────────────────
@pytest.mark.parametrize("p", [0.0, 1.0, 1e-9, 1 - 1e-9, 0.5])
def test_extreme_probabilities_are_clipped(p):
    ep = CalibrationEProcess()
    out = ep.update(p, 1)
    assert math.isfinite(out["log10_e"])
    assert out["e_value"] >= 0.0


def test_state_roundtrip():
    grid = (0.05, 0.10, 0.20, 0.35)
    ep, _ = _run([0.8] * 10, [1, 0] * 5, bet_grid=grid)
    st = ep.to_state()
    ep2 = CalibrationEProcess.from_state(st, bet_grid=grid)
    assert ep2.n_steps == ep.n_steps
    assert ep2.summary["log10_e"] == pytest.approx(ep.summary["log10_e"], rel=1e-12)


# ── 5. 归档回放：幂等 + 增量 ──────────────────────────────────────────
def _archive(periods, hit=True):
    out = {}
    for i in periods:
        rec = {
            "period": i,
            "reconciled": True,
            "actual": {p: 1 for p in ["wan", "qian", "bai", "shi", "ge"]},
            "hits": {p: {"top8": 1 if hit else 0} for p in ["wan", "qian", "bai", "shi", "ge"]},
            "predictions": {
                p: {"top_k": [1, 2, 3, 4, 5, 6, 7, 8], "probabilities": [0.1] * 8}
                for p in ["wan", "qian", "bai", "shi", "ge"]
            },
        }
        out[str(i)] = rec
    return out


def test_replay_is_deterministic_and_idempotent(tmp_path):
    arch_path = tmp_path / "archive.json"
    state_path = tmp_path / "state.json"
    arch_path.write_text(json.dumps(_archive([1, 2, 3])), encoding="utf-8")

    first = update_from_archive(arch_path, state_path)
    assert first["steps"] == 15 and first["new_periods"] == 3
    second = update_from_archive(arch_path, state_path)  # 同一归档再跑
    assert second["steps"] == 15 and second["new_periods"] == 0

    arch = _archive([1, 2, 3, 4])
    arch_path.write_text(json.dumps(arch), encoding="utf-8")
    third = update_from_archive(arch_path, state_path)
    assert third["steps"] == 20 and third["new_periods"] == 1


def test_top8_probability_prefers_probabilities_then_fused():
    assert top8_probability({"probabilities": [0.1] * 8}) == pytest.approx(0.8)
    fused = [0.01] * 2 + [0.1225] * 8  # top8 质量和 ≈0.98
    p = top8_probability({"fused_probs": fused})
    assert p is None or 0.0 < p < 1.0  # 和=1.0 时拒绝（p 不得为 1）
    assert top8_probability({}) is None


def test_replay_skips_invalid_reconciliation():
    arch = _archive([1])
    arch["1"]["reconciliation"] = {"valid": False}  # 回溯补录：必须剔除
    ep, snaps = replay_archive(arch)
    assert snaps == [] and ep.n_steps == 0


# ── 6. 观测接线：只加字段，不改 halt ──────────────────────────────────
@pytest.fixture(autouse=True)
def _isolate_state(tmp_path, monkeypatch):
    monkeypatch.setattr(cdg, "STATE_PATH", tmp_path / "drift_state.json")
    monkeypatch.setattr(cdg, "METRIC_HISTORY_PATH", tmp_path / "metric_history.jsonl")


def test_guard_wiring_is_shadow_only(tmp_path):
    arch_path = tmp_path / "archive.json"
    arch_path.write_text(json.dumps(_archive(range(1, 21))), encoding="utf-8")
    eproc_path = tmp_path / "eproc.json"

    without = cdg.evaluate(arch_path, window=20)
    with_ep = cdg.evaluate(arch_path, window=20, eprocess_state_path=eproc_path)

    assert without["halt"] == with_ep["halt"], "e-process 不得改变熔断判定"
    assert with_ep["eprocess"]["steps"] == 100
    assert eproc_path.exists()
