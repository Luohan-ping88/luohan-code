# -*- coding: utf-8 -*-
"""T-08 校准漂移熔断守卫单元测试（第八轮 2026-12-03 门控审计新增）。

重点覆盖影子预警带（warn_ece / warn_coverage_floor）：越过只置 warning，不置 halt。
"""
import json

import pytest

import src.core.monitor.calibration_drift_guard as cdg


def _write_archive(tmp_path, records):
    p = tmp_path / "prediction_archive.json"
    p.write_text(json.dumps(records, ensure_ascii=False), encoding="utf-8")
    return p


def _aligned_fused(actual_digit):
    """actual 位给 0.95，其余 9 位均分 0.05 → argmax==actual, conf=0.95, acc=1.0 → ECE≈0.05。"""
    p = [0.05 / 9.0] * 10
    p[actual_digit] = 0.95
    return p


def _constant_fused(actual_digit, max_p):
    """actual 位给 max_p，其余均分 → 控制置信度以制造目标 ECE。"""
    p = [(1.0 - max_p) / 9.0] * 10
    p[actual_digit] = max_p
    return p


def _rec(period, actuals, top8s, fused_list):
    return {
        "period": period,
        "reconciled": True,
        "actual": {pos: actuals[i] for i, pos in enumerate(cdg.POSITIONS)},
        "hits": {pos: {"top8": top8s[i]} for i, pos in enumerate(cdg.POSITIONS)},
        "predictions": {
            pos: {"fused_probs": fused_list[i]} for i, pos in enumerate(cdg.POSITIONS)
        },
    }


@pytest.fixture(autouse=True)
def _isolate_state(tmp_path, monkeypatch):
    monkeypatch.setattr(cdg, "STATE_PATH", tmp_path / "calibration_drift_state.json")
    monkeypatch.setattr(cdg, "METRIC_HISTORY_PATH", tmp_path / "metric_history.jsonl")


def _build(n, actuals_fn, top8s_fn, fused_fn):
    return {
        f"p{i:04d}": _rec(
            i,
            [actuals_fn(i, j) for j in range(5)],
            [top8s_fn(i, j) for j in range(5)],
            [fused_fn(i, j) for j in range(5)],
        )
        for i in range(n)
    }


class TestShadowWarningBand:
    def test_ece_warn_does_not_halt(self, tmp_path):
        # argmax=0 但 actual 恒为 1（全错），conf=0.14 → acc=0, ECE≈0.14
        # 0.09(warn) < 0.14 < 0.15(halt) → 预警但不熔断
        arch = _write_archive(
            tmp_path,
            _build(
                20,
                actuals_fn=lambda i, j: 1,
                top8s_fn=lambda i, j: 1,
                fused_fn=lambda i, j: _constant_fused(0, 0.14),
            ),
        )
        state = cdg.evaluate(arch, warn_ece=0.09, warn_coverage_floor=0.76,
                             ece_threshold=0.15)
        assert state["halt"] is False
        assert state["warning"] is True
        assert any("ECE" in w for w in state["warnings"])
        assert state["reasons"] == []

    def test_coverage_warn_does_not_halt(self, tmp_path):
        # ECE≈0.05（对齐），覆盖 0.74：> 熔断线 0.70 但 < 预警线 0.76 → 仅覆盖预警
        recs = {}
        hit_count = 0
        for i in range(20):
            actuals = [(i + j) % 10 for j in range(5)]
            top8s = []
            for _ in range(5):
                top8s.append(1 if hit_count < 74 else 0)
                hit_count += 1
            recs[f"p{i:04d}"] = _rec(
                i, actuals, top8s, [_aligned_fused(a) for a in actuals]
            )
        arch = _write_archive(tmp_path, recs)
        state = cdg.evaluate(arch, warn_ece=0.09, warn_coverage_floor=0.76,
                             ece_threshold=0.15)
        assert state["halt"] is False
        assert state["warning"] is True
        assert any("覆盖" in w for w in state["warnings"])
        # 只有覆盖预警，不应混入 ECE 预警
        assert not any("ECE" in w for w in state["warnings"])
        assert state["reasons"] == []

    def test_halt_takes_precedence_over_warning(self, tmp_path):
        # conf=0.5 全错 → ECE=0.5 > 0.15 → 熔断；此时不应再叠预警
        arch = _write_archive(
            tmp_path,
            _build(
                20,
                actuals_fn=lambda i, j: 1,
                top8s_fn=lambda i, j: 1,
                fused_fn=lambda i, j: _constant_fused(0, 0.5),
            ),
        )
        state = cdg.evaluate(arch, warn_ece=0.09, warn_coverage_floor=0.76,
                             ece_threshold=0.15)
        assert state["halt"] is True
        assert state["warning"] is False  # 熔断优先，不重复告警
        assert state["reasons"]
        assert state["warnings"] == []

    def test_healthy_metrics_no_warning_no_halt(self, tmp_path):
        # 对齐 fused（ECE≈0.05）+ 全覆盖 → 无预警无熔断
        arch = _write_archive(
            tmp_path,
            _build(
                20,
                actuals_fn=lambda i, j: (i + j) % 10,
                top8s_fn=lambda i, j: 1,
                fused_fn=lambda i, j: _aligned_fused((i + j) % 10),
            ),
        )
        state = cdg.evaluate(arch, warn_ece=0.09, warn_coverage_floor=0.76,
                             ece_threshold=0.15)
        assert state["halt"] is False
        assert state["warning"] is False
        assert state["reasons"] == []
        assert state["warnings"] == []

    def test_warning_bands_disabled_by_default(self, tmp_path):
        # 不传 warn_* → 即便 ECE 偏高（但未到高 halt 线）也不产生 warning
        arch = _write_archive(
            tmp_path,
            _build(
                20,
                actuals_fn=lambda i, j: 1,
                top8s_fn=lambda i, j: 1,
                fused_fn=lambda i, j: _constant_fused(0, 0.14),
            ),
        )
        state = cdg.evaluate(arch, ece_threshold=0.6)  # 抬高高线避免熔断
        assert state["halt"] is False
        assert state["warning"] is False
        assert state["warnings"] == []
