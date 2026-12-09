"""digit_bias_recalibration 单元测试：fail-open / 均匀跳过 / 校正数学 / 归一化。"""
from __future__ import annotations

import json

import numpy as np
import pytest

from src.core.models import digit_bias_recalibration as dbr


def _write_history(path, pos, digits):
    """pos in {wan..ge}; 写 pl5_history 格式，其它位置填 0。"""
    POS = ("wan", "qian", "bai", "shi", "ge")
    idx = POS.index(pos)
    lines = []
    for i, d in enumerate(digits):
        row = ["0"] * 7
        row[0] = "2026%03d" % (i + 1)
        row[1] = "2026-01-01"
        row[2 + idx] = str(d)
        lines.append(" ".join(row))
    path.write_text("\n".join(lines), encoding="utf-8")


def _write_raw_scores(path, pos, fused_list):
    """每条用 itransformer 权重 1.0 承载 fused 向量。"""
    lines = []
    for i, fused in enumerate(fused_list):
        entry = {
            "period": "2026%03d" % (i + 1),
            "position": pos,
            "weights_used": {"stacking": 0, "hmm": 0, "copula": 0, "bsts": 0,
                             "mamba": 0, "itransformer": 1.0},
        }
        for m in ("stacking", "hmm", "copula", "bsts", "mamba"):
            entry["p_" + m] = [0.1] * 10
        entry["p_itransformer"] = [float(x) for x in fused]
        lines.append(json.dumps(entry))
    path.write_text("\n".join(lines), encoding="utf-8")


def test_disabled_returns_unchanged(tmp_path):
    p = np.array([0.3] + [0.0778] * 9)
    out = dbr.apply_digit_bias_recalibration(p, "ge", {"enabled": False})
    assert np.allclose(out, p)


def test_uniform_skipped_even_with_data(tmp_path):
    h = tmp_path / "h.txt"
    s = tmp_path / "s.jsonl"
    _write_history(h, "ge", [1] * 60)
    _write_raw_scores(s, "ge", [np.full(10, 0.1)] * 60)
    cfg = {"enabled": True, "history_path": str(h), "raw_scores_path": str(s),
           "window": 200, "min_samples": 50}
    uniform = np.full(10, 0.1)
    out = dbr.apply_digit_bias_recalibration(uniform, "ge", cfg)
    assert np.allclose(out, uniform)  # 近均匀 → 不校正


def test_insufficient_samples_fail_open(tmp_path):
    h = tmp_path / "h.txt"
    s = tmp_path / "s.jsonl"
    _write_history(h, "ge", [1] * 10)  # < min_samples
    _write_raw_scores(s, "ge", [np.full(10, 0.1)] * 10)
    cfg = {"enabled": True, "history_path": str(h), "raw_scores_path": str(s),
           "window": 200, "min_samples": 50}
    p = np.array([0.3] + [0.0778] * 9)
    out = dbr.apply_digit_bias_recalibration(p, "ge", cfg)
    assert np.allclose(out, p)


def test_bias_correction_shifts_mass_toward_empirical(tmp_path):
    # 模型预测边际：稳定高估 digit 2（pred_marg[2] 高）；真实开奖边际：digit 1 高频。
    h = tmp_path / "h.txt"
    s = tmp_path / "s.jsonl"
    _write_history(h, "ge", [1] * 50 + [2] * 10 + [3] * 10 + [4] * 10 + [5] * 10 + [6] * 10)
    fused_over2 = np.array([0.05, 0.05, 0.40, 0.08, 0.08, 0.08, 0.08, 0.06, 0.06, 0.06])
    _write_raw_scores(s, "ge", [fused_over2] * 80)
    cfg = {"enabled": True, "history_path": str(h), "raw_scores_path": str(s),
           "window": 200, "min_samples": 50, "floor": 1e-3, "strength": 1.0}
    p = fused_over2.copy()  # 当前也高估 digit 2
    out = dbr.apply_digit_bias_recalibration(p, "ge", cfg)
    assert out.sum() == pytest.approx(1.0)
    # 校正后 digit 2 质量下降、digit 1 上升（向真实边际靠拢）
    assert out[2] < p[2]
    assert out[1] > p[1]
    # 排名：digit 2 不再稳居第一（被真实高频的 digit 1 拉近/反超）
    assert np.argmax(out) != 2 or out[1] >= out[2] * 0.9


def test_bad_shape_fail_open():
    out = dbr.apply_digit_bias_recalibration(np.ones(8), "ge", {"enabled": True})
    assert np.allclose(out, np.ones(8))


def _mock_marginals(monkeypatch):
    pred = np.full(10, 0.1)
    emp = np.array([0.2] + [0.8 / 9] * 9)
    monkeypatch.setattr(dbr, "_get_marginals", lambda cfg: {"ge": (pred, emp, 100)})
    return pred, emp


def test_default_strength_quarter_preserves_period_signal(monkeypatch):
    pred, emp = _mock_marginals(monkeypatch)
    p = np.array([0.3] + [0.7 / 9] * 9)
    out = dbr.apply_digit_bias_recalibration(p, "ge", {"enabled": True})
    ratio = emp / pred
    expected = p * np.power(ratio, 0.25)
    expected /= expected.sum()
    assert np.allclose(out, expected)
    # 完整强度会把 digit 0 推得过高；1/4 强度必须显著保留原分布特征
    full = p * ratio
    full /= full.sum()
    assert out[0] < full[0]
    assert out[0] > p[0]


def test_strength_one_matches_legacy_full_correction(monkeypatch):
    pred, emp = _mock_marginals(monkeypatch)
    p = np.array([0.3] + [0.7 / 9] * 9)
    out = dbr.apply_digit_bias_recalibration(
        p, "ge", {"enabled": True, "strength": 1.0}
    )
    expected = p * (emp / pred)
    expected /= expected.sum()
    assert np.allclose(out, expected)


def test_strength_zero_disables_correction(monkeypatch):
    _mock_marginals(monkeypatch)
    p = np.array([0.3] + [0.7 / 9] * 9)
    out = dbr.apply_digit_bias_recalibration(
        p, "ge", {"enabled": True, "strength": 0.0}
    )
    assert np.allclose(out, p)
