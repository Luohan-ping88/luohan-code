"""OC 决策消费预测概率证据（2026-12-28 观测审计 C）。

边界：
- 预测证据放在独立命名空间（``prediction_evidence``），**不进入** channels，
  元层 genome 评分仍禁用预测指标；
- 文件缺失/损坏 fail-open（present=False），不抛错。
"""

from __future__ import annotations

import json

from src.core.observability import oc_decision as od


def test_reads_calibration_active(tmp_path):
    cal = tmp_path / "models" / "calibration"
    cal.mkdir(parents=True)
    (cal / "active.json").write_text(
        json.dumps(
            {
                "skill": "NO_SKILL",
                "n_observations": 96,
                "metrics": {
                    "top8_calibrated": 0.8146,
                    "nll_calibrated": 2.3015,
                    "delta_nll_vs_uniform": -0.0011,
                },
            }
        ),
        encoding="utf-8",
    )
    ev = od.collect_prediction_evidence(tmp_path)
    assert ev["present"] is True
    assert ev["skill"] == "NO_SKILL"
    assert ev["coverage"] == 0.8146
    assert "收缩分布" in ev["note"]


def test_falls_back_to_archive_coverage(tmp_path):
    d = tmp_path / "data" / "archive"
    d.mkdir(parents=True)
    (d / "prediction_archive.json").write_text(
        json.dumps(
            {
                "1": {
                    "reconciled": True,
                    "hits": {p: {"top8": 1} for p in ("wan", "qian", "bai", "shi", "ge")},
                },
                "2": {
                    "reconciled": True,
                    "hits": {p: {"top8": 0} for p in ("wan", "qian", "bai", "shi", "ge")},
                },
            }
        ),
        encoding="utf-8",
    )
    ev = od.collect_prediction_evidence(tmp_path)
    assert ev["present"] is True
    assert ev["coverage"] == 0.5
    assert ev["n_observations"] == 10


def test_missing_everything_is_fail_open(tmp_path):
    ev = od.collect_prediction_evidence(tmp_path)
    assert ev["present"] is False
    assert ev["note"] is not None


def test_decision_carries_prediction_evidence_without_touching_channels(tmp_path):
    channels = od.collect_channel_evidence(tmp_path)
    pred_ev = {"present": True, "skill": "NO_SKILL", "coverage": 0.8}
    d = od.build_oc_decision(
        decision_id="t1",
        knob=None,
        direction=None,
        channel_evidence=channels,
        prediction_evidence=pred_ev,
    )
    assert d["prediction_evidence"] == pred_ev
    assert sorted(d["oc_evidence"]["channel_summary"].keys()) == [
        "experience_replay",
        "orientation_head",
        "regret",
        "signal_gate",
    ]

    plain = od.build_oc_decision(
        decision_id="t2", knob=None, direction=None, channel_evidence=channels
    )
    assert "prediction_evidence" not in plain
