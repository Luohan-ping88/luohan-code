"""A1 校准矩阵（src/core/models/calibration_matrix.py）单元测试。

覆盖：样本护栏、单调性、期级 fail-closed、save/load 往返、泄漏边界。
"""
from __future__ import annotations

import pytest

from src.core.models.calibration_matrix import (
    MIN_TRAIN_PERIODS,
    POSITIONS,
    CalibrationMatrix,
    _collect_samples,
    refit_default,
)


def _synthetic_archive(n_periods: int = 20, seed: int = 7) -> dict:
    """构造 n 期可对账 archive（fused_probs 有区分度：真实数字概率抬高）。"""
    import random

    rng = random.Random(seed)
    arch = {}
    for i in range(n_periods):
        preds = {}
        actual = {}
        for p in POSITIONS:
            d_true = rng.randrange(10)
            fp = [0.09] * 10
            fp[d_true] = 0.13  # 真实数字概率抬高（可被 isotonic 学到）
            preds[p] = {"fused_probs": fp, "top_k": list(range(10))[:8]}
            actual[p] = d_true
        arch[str(2026200 + i)] = {
            "period": 2026200 + i,
            "reconciled": True,
            "actual": actual,
            "predictions": preds,
        }
    return arch


class TestFitGuards:
    def test_insufficient_periods_refuses(self):
        cm = CalibrationMatrix()
        samples = {p: [(0.1, 0)] * 10 for p in POSITIONS}
        assert cm.fit(samples, meta={"n_periods": MIN_TRAIN_PERIODS - 1}) is False
        assert cm.is_ready() is False

    def test_sufficient_periods_fits_all_positions(self):
        cm = CalibrationMatrix()
        samples, meta = _collect_samples(_synthetic_archive(n_periods=20))
        assert cm.fit(samples, meta=meta) is True
        assert cm.is_ready() is True
        assert cm.meta()["n_wan"] > 0


class TestCalibrate:
    def test_monotonic_non_decreasing(self):
        cm = CalibrationMatrix()
        samples, meta = _collect_samples(_synthetic_archive(20))
        cm.fit(samples, meta=meta)
        cal = cm.calibrate_probs("wan", [0.05] * 10)
        assert cal is not None and len(cal) == 10
        # isotonic 输出按输入排序不减（同输入同输出；阶梯单调）
        xs = [0.05, 0.07, 0.09, 0.11, 0.13, 0.15, 0.17, 0.19, 0.21, 0.23]
        cal2 = cm.calibrate_probs("qian", xs)
        assert all(cal2[i] <= cal2[i + 1] + 1e-9 for i in range(len(cal2) - 1))

    def test_range_clamped(self):
        cm = CalibrationMatrix()
        samples, meta = _collect_samples(_synthetic_archive(20))
        cm.fit(samples, meta=meta)
        cal = cm.calibrate_probs("shi", [0.0, 0.2, 0.4, 0.6, 0.8, 1.0, 0.3, 0.3, 0.3, 0.3])
        assert all(0.0 <= v <= 1.0 for v in cal)


class TestPeriodConfidence:
    def _fitted(self) -> CalibrationMatrix:
        cm = CalibrationMatrix()
        samples, meta = _collect_samples(_synthetic_archive(20))
        cm.fit(samples, meta=meta)
        return cm

    def test_full_positions_produces_fields(self):
        cm = self._fitted()
        probs = {p: [0.1] * 10 for p in POSITIONS}
        out = cm.period_confidence(probs)
        assert out is not None
        assert 0.0 < out["cal_top8_all5"] <= 1.0
        assert 0.0 < out["cal_top5_all5"] <= out["cal_top8_all5"]
        assert out["cal_n_periods"] >= MIN_TRAIN_PERIODS

    def test_missing_position_fail_closed(self):
        cm = self._fitted()
        probs = {p: [0.1] * 10 for p in POSITIONS if p != "ge"}  # 缺 ge
        assert cm.period_confidence(probs) is None


class TestSaveLoad:
    def test_roundtrip_via_json(self, tmp_path):
        cm = CalibrationMatrix()
        samples, meta = _collect_samples(_synthetic_archive(20))
        cm.fit(samples, meta=meta)
        path = tmp_path / "cal.json"
        assert cm.save(path) is True
        cm2 = CalibrationMatrix.load(path)
        assert cm2 is not None and cm2.is_ready()
        fp = [0.08, 0.09, 0.1, 0.11, 0.12, 0.13, 0.14, 0.15, 0.16, 0.17]
        assert cm2.calibrate_probs("wan", fp) == cm.calibrate_probs("wan", fp)

    def test_load_missing_returns_none(self, tmp_path):
        assert CalibrationMatrix.load(tmp_path / "nope.json") is None

    def test_load_corrupt_returns_none(self, tmp_path):
        bad = tmp_path / "bad.json"
        bad.write_text("{not json", encoding="utf-8")
        assert CalibrationMatrix.load(bad) is None


class TestLeakageBoundary:
    def test_collect_respects_max_period(self):
        arch = _synthetic_archive(n_periods=20)
        samples, meta = _collect_samples(arch, max_period=2026210)
        assert meta["n_periods"] == 10  # 仅 period < 2026210 的 10 期

    def test_unreconciled_excluded(self):
        arch = _synthetic_archive(20)
        arch["2026200"]["reconciled"] = False
        _, meta = _collect_samples(arch)
        assert meta["n_periods"] == 19

    def test_missing_fused_probs_excluded(self):
        arch = _synthetic_archive(20)
        arch["2026201"]["predictions"]["wan"]["fused_probs"] = []
        _, meta = _collect_samples(arch)
        assert meta["n_periods"] == 19


class TestWiring:
    def test_load_default_reads_models_dir(self):
        # 生产路径 models/calibration_matrix.json 已由评估脚本落盘
        cm = CalibrationMatrix.load()
        if cm is None:  # 环境未拟合时容忍（不作为失败条件）
            pytest.skip("生产校准矩阵未落盘")
        assert cm.is_ready() is True

    def test_period_confidence_keys_stable(self):
        cm = CalibrationMatrix.load()
        if cm is None:
            pytest.skip("生产校准矩阵未落盘")
        out = cm.period_confidence({p: [0.1] * 10 for p in POSITIONS})
        assert set(out.keys()) == {
            "cal_top8_all5", "cal_top8_min_pos", "cal_top5_all5",
            "cal_pos_sums", "cal_n_periods",
        }


class TestRefitDefault:
    """P2-2：日循环自动重拟合入口（此前仅 CLI，矩阵 46.6 天未更新）。"""

    def _write_archive(self, tmp_path, n_periods=20):
        import json

        p = tmp_path / "archive.json"
        p.write_text(json.dumps(_synthetic_archive(n_periods)), encoding="utf-8")
        return p

    def test_success_writes_fresh_matrix(self, tmp_path):
        arch = self._write_archive(tmp_path, 20)
        out = tmp_path / "cal.json"
        res = refit_default(archive_path=arch, save_path=out)
        assert res["ok"] is True
        assert out.exists()
        cm = CalibrationMatrix.load(out)
        assert cm is not None and cm.is_ready()
        assert cm.meta()["n_periods"] == 20

    def test_not_ready_keeps_existing_file(self, tmp_path):
        """样本不足时不得用空矩阵覆盖已有可用文件。"""
        import json

        good = self._write_archive(tmp_path, 20)
        out = tmp_path / "cal.json"
        assert refit_default(archive_path=good, save_path=out)["ok"] is True
        before = out.read_bytes()

        few = tmp_path / "few.json"
        few.write_text(json.dumps(_synthetic_archive(3)), encoding="utf-8")
        res = refit_default(archive_path=few, save_path=out)
        assert res["ok"] is False and res["reason"] == "not_ready"
        assert out.read_bytes() == before, "旧矩阵被残缺结果覆盖"

    def test_corrupt_archive_returns_reason(self, tmp_path):
        bad = tmp_path / "bad.json"
        bad.write_text("{not json", encoding="utf-8")
        res = refit_default(archive_path=bad, save_path=tmp_path / "cal.json")
        assert res["ok"] is False
        assert (tmp_path / "cal.json").exists() is False

    def test_refit_records_diag_without_changing_mapping(self, tmp_path):
        """P2-2：重拟合写入 meta.diag（过度自信自检），且不改变校准映射。"""
        import json

        arch = self._write_archive(tmp_path, 40)
        out = tmp_path / "cal.json"
        res = refit_default(archive_path=arch, save_path=out)
        assert res["ok"] is True
        diag = res["meta"]["diag"]
        assert set(diag) == {
            "n_eval_periods", "ece_top1_cal", "joint_mean_q", "joint_hit", "joint_overconf",
        }
        assert diag["n_eval_periods"] == 40
        assert 0.0 <= diag["joint_mean_q"] <= 1.0
        assert 0.0 <= diag["joint_hit"] <= 1.0
        assert abs(diag["joint_overconf"] - (diag["joint_mean_q"] - diag["joint_hit"])) < 1e-6
        # 诊断只写 meta：映射仍可正常推理
        cm = CalibrationMatrix.load(out)
        assert cm is not None and cm.is_ready()
        assert cm.period_confidence({p: [0.1] * 10 for p in POSITIONS}) is not None
        assert json.loads(out.read_text(encoding="utf-8"))["meta"]["diag"] == diag

    def test_fit_exception_returns_reason_and_keeps_file(self, tmp_path):
        """合法 JSON 但非 dict ⇒ _collect_samples 的 archive.items() 抛 AttributeError，
        不被 fit_from_archive（仅捕 OSError/JSONDecodeError）捕获 ⇒ 冒泡到
        refit_default 的 fit_exception 分支（287-289），且不得落盘。"""
        bad = tmp_path / "bad.json"
        bad.write_text("[1, 2, 3]", encoding="utf-8")
        out = tmp_path / "cal.json"
        res = refit_default(archive_path=bad, save_path=out)
        assert res["ok"] is False
        assert res["reason"].startswith("fit_exception:")
        assert "AttributeError" in res["reason"]
        assert out.exists() is False

    def test_save_failure_returns_save_failed(self, tmp_path, monkeypatch):
        """save() 返回 False ⇒ 不得用残缺结果覆盖，返回 save_failed（294）。"""
        arch = self._write_archive(tmp_path, 20)
        out = tmp_path / "cal.json"
        monkeypatch.setattr(CalibrationMatrix, "save", lambda self, path=None: False)
        res = refit_default(archive_path=arch, save_path=out)
        assert res["ok"] is False
        assert res["reason"] == "save_failed"
        assert "meta" in res
        assert out.exists() is False
