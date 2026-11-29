"""R4 熵值漂移监控单测（对照验证报告 2026-10-05 整改项 R4）。

均匀基线 = 归一化熵 1.0（=log2(10)≈3.3219 bits）；塌缩形态（万位 71% 事故）
≈ 0.54。判定：整体均值 < low_threshold 或 单位置均值 < pos_threshold。
"""

import json
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from src.core.monitor.entropy_drift_monitor import (  # noqa: E402
    UNIFORM_BASELINE_BITS,
    evaluate,
    normalized_entropy,
)

POSITIONS = ["wan", "qian", "bai", "shi", "ge"]


def _uniform_probs() -> list[float]:
    return [0.1] * 10


def _skewed_probs(p_top: float = 0.71) -> list[float]:
    """万位 71% 事故形态：主号吃 p_top，其余均摊。"""
    rest = (1.0 - p_top) / 9.0
    return [p_top] + [rest] * 9


def _make_archive(tmp_path: Path, n_periods: int, probs_for_pos: dict[str, list[float]]) -> Path:
    arch = {}
    for i in range(n_periods):
        period = 2026000 + i
        preds = {}
        for pos in POSITIONS:
            preds[pos] = {"fused_probs": probs_for_pos.get(pos, _uniform_probs())}
        arch[str(period)] = {
            "period": period,
            "reconciled": True,
            "actual": {p: 0 for p in POSITIONS},
            "hits": {p: {"top8": 1} for p in POSITIONS},
            "predictions": preds,
        }
    p = tmp_path / "prediction_archive.json"
    p.write_text(json.dumps(arch), encoding="utf-8")
    return p


class TestNormalizedEntropy:
    def test_uniform_is_one(self):
        assert abs(normalized_entropy(np.array([0.1] * 10)) - 1.0) < 1e-9

    def test_one_hot_is_zero(self):
        assert abs(normalized_entropy(np.array([1.0] + [0.0] * 9))) < 1e-9

    def test_baseline_bits(self):
        assert abs(UNIFORM_BASELINE_BITS - 3.321928) < 1e-5

    def test_invalid_inputs_none(self):
        assert normalized_entropy(np.array([0.5, 0.5])) is None
        assert normalized_entropy(np.array([np.nan] * 10)) is None
        assert normalized_entropy(np.array([0.0] * 10)) is None

    def test_skewed_incident_shape(self):
        """万位 71% 事故形态应落在塌缩区（≈0.54，远离均匀 1.0）。"""
        ne = normalized_entropy(np.array(_skewed_probs(0.71)))
        assert ne < 0.65


class TestEvaluate:
    def test_uniform_no_collapse(self, tmp_path):
        arch = _make_archive(tmp_path, 30, {})
        st = evaluate(arch, min_periods=15)
        assert st["collapse"] is False
        assert st["n_periods"] == 30
        assert abs(st["mean_normalized_entropy"] - 1.0) < 1e-6

    def test_skewed_single_position_collapse(self, tmp_path):
        """仅万位塌缩 → 单位置判据命中（stacking 倾斜形态）。"""
        arch = _make_archive(tmp_path, 30, {"wan": _skewed_probs(0.71)})
        st = evaluate(arch, min_periods=15)
        assert st["collapse"] is True
        assert any("wan" in r for r in st["reasons"])
        assert st["per_position"]["wan"] < 0.65
        assert st["per_position"]["qian"] > 0.99  # 其余位置仍均匀

    def test_all_positions_collapse(self, tmp_path):
        arch = _make_archive(tmp_path, 30, {p: _skewed_probs(0.6) for p in POSITIONS})
        st = evaluate(arch, min_periods=15)
        assert st["collapse"] is True
        assert st["mean_normalized_entropy"] < 0.90

    def test_insufficient_samples_no_verdict(self, tmp_path):
        arch = _make_archive(tmp_path, 10, {"wan": _skewed_probs(0.71)})
        st = evaluate(arch, min_periods=15)
        assert st["collapse"] is False, "样本不足不得产伪告警"
        assert st["n_periods"] == 10

    def test_window_limits_periods(self, tmp_path):
        arch = _make_archive(tmp_path, 100, {})
        st = evaluate(arch, window=40, min_periods=15)
        assert st["n_periods"] == 40

    def test_missing_archive(self, tmp_path):
        st = evaluate(tmp_path / "nope.json")
        assert st["collapse"] is False and st["n_periods"] == 0

    def test_unreconciled_ignored(self, tmp_path):
        arch = {}
        for i in range(30):
            arch[str(i)] = {
                "period": 2026000 + i,
                "reconciled": False,  # 未对账 → 不计入
                "predictions": {p: {"fused_probs": _skewed_probs(0.71)} for p in POSITIONS},
            }
        p = tmp_path / "a.json"
        p.write_text(json.dumps(arch), encoding="utf-8")
        st = evaluate(p, min_periods=15)
        assert st["n_periods"] == 0 and st["collapse"] is False

    def test_state_persisted(self, tmp_path, monkeypatch):
        """状态须真实落盘（消费面依赖 state 文件存在）。"""
        import src.core.monitor.entropy_drift_monitor as mod

        monkeypatch.setattr(mod, "STATE_PATH", tmp_path / "entropy_drift_state.json")
        monkeypatch.setattr(mod, "HISTORY_PATH", tmp_path / "entropy_drift_history.jsonl")
        arch = _make_archive(tmp_path, 20, {})
        st = evaluate(arch, min_periods=15)
        saved = json.loads((tmp_path / "entropy_drift_state.json").read_text(encoding="utf-8"))
        assert saved["collapse"] == st["collapse"]
        assert (tmp_path / "entropy_drift_history.jsonl").exists()

    def test_kill_switch(self, tmp_path, monkeypatch):
        monkeypatch.setenv("PL5_ENTROPY_DRIFT", "0")
        arch = _make_archive(tmp_path, 30, {})
        st = evaluate(arch, min_periods=15)
        assert st["skipped"] and st["collapse"] is False
