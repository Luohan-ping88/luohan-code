"""SG-11 准入闸门裁决测试（T12）。

覆盖：
  - evidence 六字段齐全（paired_diff / p_perm / fdr_q / n / n_perm / seed）。
  - n<50 或 n_perm<200 → 强制 BELOW_GATE + insufficient_sample。
  - evidence / verdict schema **禁止** is_noise / falsified 键（诚实报告铁律）。
"""
from __future__ import annotations

import pytest

from src.core.self_learn_guidance.admission_gate import adjudicate, apply_fdr
from src.core.adaptive.signal_gate import VERDICT_BELOW_GATE, VERDICT_EDGE

EVIDENCE_KEYS = ("paired_diff", "p_perm", "fdr_q", "n", "n_perm", "seed")


def _assert_clean_evidence(evidence: dict) -> None:
    for k in EVIDENCE_KEYS:
        assert k in evidence, f"evidence 缺字段 {k}"
    assert "is_noise" not in evidence, "schema 禁止 is_noise 键"
    assert "falsified" not in evidence, "schema 禁止 falsified 键"


def test_evidence_six_fields_present_on_edge() -> None:
    """强信号配对差值 → EDGE_DETECTED，evidence 六字段齐全，无真伪定性键。"""
    backtest = {
        "paired_diffs": [0.1] * 120,
        "n_perm": 200,
        "seed": 7,
        "n": 120,
    }
    verdict, evidence = adjudicate(backtest)
    assert verdict == VERDICT_EDGE
    _assert_clean_evidence(evidence)
    assert evidence["n"] == 120
    assert evidence["n_perm"] == 200
    assert evidence["seed"] == 7
    assert evidence["paired_diff"] is not None


def test_insufficient_n_forces_below_gate() -> None:
    """n<50 → 强制 BELOW_GATE + insufficient_sample，六字段仍齐全。"""
    backtest = {
        "paired_diffs": [0.5] * 10,  # n=10 < 50
        "n_perm": 200,
        "seed": 1,
        "n": 10,
    }
    verdict, evidence = adjudicate(backtest)
    assert verdict == VERDICT_BELOW_GATE
    assert evidence.get("insufficient_sample") is True
    _assert_clean_evidence(evidence)
    assert evidence["n"] == 10


def test_insufficient_n_perm_forces_below_gate() -> None:
    """n_perm<200 → 强制 BELOW_GATE + insufficient_sample。"""
    backtest = {
        "paired_diffs": [0.1] * 100,
        "n_perm": 50,  # < 200
        "seed": 3,
        "n": 100,
    }
    verdict, evidence = adjudicate(backtest)
    assert verdict == VERDICT_BELOW_GATE
    assert evidence.get("insufficient_sample") is True
    _assert_clean_evidence(evidence)
    assert evidence["n_perm"] == 50


def test_no_signal_stays_below_gate() -> None:
    """配对差值无效应（均值≈0）→ BELOW_GATE，不放行。"""
    backtest = {
        "paired_diffs": [0.0] * 100,
        "n_perm": 200,
        "seed": 11,
        "n": 100,
    }
    verdict, evidence = adjudicate(backtest)
    assert verdict == VERDICT_BELOW_GATE
    _assert_clean_evidence(evidence)


def test_apply_fdr_batch_keeps_six_fields() -> None:
    """批量 FDR-BH 修正后，六字段仍齐全、无真伪定性键。"""
    bt = {"paired_diffs": [0.1] * 120, "n_perm": 200, "seed": 7, "n": 120}
    v1, e1 = adjudicate(bt)
    bt2 = {"paired_diffs": [0.0] * 120, "n_perm": 200, "seed": 9, "n": 120}
    v2, e2 = adjudicate(bt2)
    out = apply_fdr([(v1, e1), (v2, e2)])
    assert len(out) == 2
    for _, ev in out:
        _assert_clean_evidence(ev)
    # 强信号卡经 FDR 后仍 EDGE
    assert out[0][0] == VERDICT_EDGE
    assert out[1][0] == VERDICT_BELOW_GATE
