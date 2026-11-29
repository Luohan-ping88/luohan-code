"""B 部分：calibration_loop 纠偏闭环单元测试（纯合成数据 + tmp_path，不碰生产文件）。"""
import json

import numpy as np
import pytest

from src.core.calibration import calibration_loop as cl
from src.core.models.base_model import (
    N_DIGITS,
    N_POSITIONS,
    POSITION_KEYS,
    TemperatureCalibrator,
    ece_top1,
)

N_REC = 40


def _synthetic_history(n=N_REC, wan2_suppressed=False, seed=11):
    """构造 n 条预测记录：Dirichlet 随机概率 + 权重。可选模拟万位 2 被极端压制。"""
    rng = np.random.default_rng(seed)
    records = []
    for i in range(n):
        period = 2026001 + i
        preds = {}
        for pi, pos in enumerate(POSITION_KEYS):
            p = rng.dirichlet(np.ones(N_DIGITS))
            if wan2_suppressed and pos == "wan":
                p[2] = 0.001
                p = p / p.sum()
            preds[pos] = {
                "top_k": [int(x) for x in np.argsort(-p)[:8]],
                "probabilities": [0.1] * 8,
                "uncertainty": 0.98,
                "weights_used": {
                    "stacking": 0.4, "hmm": 0.08, "copula": 0.08,
                    "bsts": 0.1, "mamba": 0.12, "itransformer": 0.22,
                },
                "fused_probs": [round(float(v), 6) for v in p],
            }
        records.append({
            "timestamp": f"2026-01-{(i % 28) + 1:02d}T22:00:00",
            "period": str(period),
            "predictions": preds,
        })
    return records, {str(2026001 + i): tuple(rng.integers(0, 10, size=5)) for i in range(n)}


def _write_actuals_csv(tmp_path, actuals):
    lines = ["period,date,wan,qian,bai,shi,ge,parse_line"]
    for period in sorted(actuals):
        digits = actuals[period]
        lines.append(f"{period},2026-01-01,{digits[0]},{digits[1]},{digits[2]},{digits[3]},{digits[4]},1")
    path = tmp_path / "pl5_processed.csv"
    path.write_text("\n".join(lines), encoding="utf-8")
    return path


class TestBuildPairs:
    def test_align_and_skip(self, tmp_path):
        records, actuals = _synthetic_history()
        del actuals[records[0]["period"]]          # 1 条无开奖 → skipped
        proba, y, periods, skipped = cl.build_pairs(records, actuals)
        assert proba.shape == (N_REC - 1, N_POSITIONS, N_DIGITS)
        assert y.shape == (N_REC - 1, N_POSITIONS)
        assert skipped == 1
        assert np.all((y >= 0) & (y <= 9))

    def test_missing_fused_probs_skipped(self):
        records, actuals = _synthetic_history(n=5)
        records[0]["predictions"]["wan"]["fused_probs"] = [0.1] * 8   # 长度错
        proba, y, periods, skipped = cl.build_pairs(records, actuals)
        assert proba.shape[0] == 4
        assert skipped == 1


class TestBiasDetection:
    def test_suppressed_digit_flagged(self):
        records, actuals = _synthetic_history(n=60, wan2_suppressed=True, seed=13)
        proba, y, _, _ = cl.build_pairs(records, actuals)
        flags = cl.detect_position_bias(proba)
        assert flags.get("wan") == [2]

    def test_clean_dirichlet_no_flags(self):
        records, actuals = _synthetic_history(n=60, seed=17)
        proba, y, _, _ = cl.build_pairs(records, actuals)
        flags = cl.detect_position_bias(proba)
        # Dirichlet(1) 均值 0.1，60 期均值远达不到 <0.03 / >0.30 的越界线
        assert flags == {}

    def test_bias_compensation_conservative(self):
        records, actuals = _synthetic_history(n=60, wan2_suppressed=True, seed=13)
        proba, y, _, _ = cl.build_pairs(records, actuals)
        comp = cl.bias_compensation_vector(proba)
        for pos, vec in comp.items():
            assert len(vec) == 10
            # 强收缩：补偿量不越过 [0.5, 2.0] 包络（不把噪声当信号）
            assert all(0.5 <= v <= 2.0 for v in vec)
        wan = comp["wan"]
        assert max(wan, key=lambda v: abs(v - 1.0)) == wan[2]   # 2 号补偿量偏移最大


class TestWeightDiagnostics:
    def test_stack_tilt_detected(self):
        records, _ = _synthetic_history(n=30)
        ens = cl.weight_diagnostics(records)
        assert ens["tilt_model"] == "stacking"
        assert ens["tilt_weight"] == pytest.approx(0.4, abs=0.05)
        assert 0 < ens["weight_entropy"] <= 1.0


class TestTemperatureLoop:
    def test_overconfident_temperature_reduces_ece(self):
        rng = np.random.default_rng(19)
        n = 400
        y = rng.integers(0, 10, size=(n, 5))
        p = np.full((n, 5, 10), 0.5 / 9)
        p[:, :, 0] = 0.5
        calib = TemperatureCalibrator().fit(p, y)
        assert np.all(calib.temperatures > 1.0)
        ece_before = ece_top1(p, y)
        ece_after = ece_top1(calib.apply(p), y)
        assert ece_after < ece_before


class TestRunEndToEnd:
    def test_run_dry_run_returns_state(self, tmp_path):
        records, actuals = _synthetic_history(n=60, wan2_suppressed=True)
        hist = tmp_path / "prediction_history.json"
        hist.write_text(json.dumps(records), encoding="utf-8")
        csv = _write_actuals_csv(tmp_path, actuals)
        state = cl.run(window=60, dry_run=True, history_path=hist,
                       actuals_path=csv, state_path=tmp_path / "state.json")
        assert state["window_used"] == 60
        assert state["applied"] is False
        assert state["per_position"]["wan"]["bias_flags"] == [2]
        assert any("wan" in d for d in state["decisions"])
        assert not (tmp_path / "state.json").exists()      # dry-run 不落盘

    def test_run_writes_state_atomically(self, tmp_path):
        records, actuals = _synthetic_history(n=60)
        hist = tmp_path / "prediction_history.json"
        hist.write_text(json.dumps(records), encoding="utf-8")
        csv = _write_actuals_csv(tmp_path, actuals)
        out = tmp_path / "calibration_state.json"
        cl.run(window=60, dry_run=False, history_path=hist,
               actuals_path=csv, state_path=out)
        assert out.exists()
        loaded = json.loads(out.read_text(encoding="utf-8"))
        assert loaded["schema"] == "calibration_state.v1"
        assert not list(tmp_path.glob("*.tmp"))            # 原子替换无残留

    def test_run_rejects_small_window(self, tmp_path):
        records, actuals = _synthetic_history(n=20)
        hist = tmp_path / "prediction_history.json"
        hist.write_text(json.dumps(records), encoding="utf-8")
        csv = _write_actuals_csv(tmp_path, actuals)
        with pytest.raises(RuntimeError, match="不具校准效力"):
            cl.run(window=20, dry_run=True, history_path=hist, actuals_path=csv)
