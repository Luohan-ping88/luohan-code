"""A1 校准矩阵（src/core/models/calibration_matrix.py）单元测试。

覆盖：样本护栏、单调性、期级 fail-closed、save/load 往返、泄漏边界。
"""
from __future__ import annotations

import logging

import pytest

import src.core.models.calibration_matrix as cm_mod
from src.core.models.calibration_matrix import (
    MIN_TRAIN_PERIODS,
    POSITIONS,
    CalibrationMatrix,
    _collect_samples,
    _diagnostics,
    load_default,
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


def _fitted_cm(n_periods: int = 20) -> CalibrationMatrix:
    cm = CalibrationMatrix()
    samples, meta = _collect_samples(_synthetic_archive(n_periods))
    assert cm.fit(samples, meta=meta) is True
    return cm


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

    def test_position_with_too_few_samples_skipped(self):
        """单位置样本 < MIN_TRAIN_PERIODS×5 ⇒ 该位置不出映射，整矩阵 not ready。"""
        cm = CalibrationMatrix()
        samples = {p: [(0.1, 0)] * 10 for p in POSITIONS}  # 每位置仅 10 条
        samples["wan"] = [(0.1, 0)] * (MIN_TRAIN_PERIODS * 5)  # 仅 wan 样本足量
        assert cm.fit(samples, meta={"n_periods": MIN_TRAIN_PERIODS}) is True
        assert "wan" in cm._knots
        assert "qian" not in cm._knots
        assert cm.is_ready() is False

    def test_sklearn_unavailable_returns_false(self, monkeypatch, caplog):
        """sklearn 缺失 ⇒ 拟合降级为 False 并告警，不抛错。"""
        import sys

        monkeypatch.setitem(sys.modules, "sklearn.isotonic", None)  # 触发 ImportError
        cm = CalibrationMatrix()

        with caplog.at_level(logging.WARNING):
            assert cm.fit({p: [(0.1, 1)] * 100 for p in POSITIONS}, meta={"n_periods": 20}) is False

        assert "sklearn 不可用" in caplog.text

    def test_fit_from_archive_missing_path_returns_false(self, tmp_path, caplog):
        """archive 不存在 ⇒ 返回 False 并告警（日循环不因缺归档抛错）。"""
        cm = CalibrationMatrix()

        with caplog.at_level(logging.WARNING):
            assert cm.fit_from_archive(tmp_path / "nope.json") is False

        assert "archive 不存在" in caplog.text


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

    def test_missing_mapping_fail_closed(self):
        """5 位置概率齐全但矩阵缺某位置映射（降级/部分拟合）也必须返回 None。"""
        cm = self._fitted()
        cm._knots.pop("wan")
        assert cm.period_confidence({p: [0.1] * 10 for p in POSITIONS}) is None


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

    def test_load_empty_knots_returns_none(self, tmp_path):
        """knots 为空 ⇒ 视为未拟合，返回 None（不产出半截矩阵）。"""
        p = tmp_path / "empty.json"
        p.write_text('{"knots": {}, "meta": {"fitted": true}}', encoding="utf-8")
        assert CalibrationMatrix.load(p) is None

    def test_load_expired_matrix_rejected(self, tmp_path, caplog):
        """超 TTL ⇒ 拒绝消费返回 None（P2-2：过期矩阵必须有回退，不得静默使用）。"""
        import os
        import time

        cm = _fitted_cm()
        p = tmp_path / "cal.json"
        assert cm.save(p) is True
        old = time.time() - 60 * 86400  # 60 天前
        os.utime(p, (old, old))

        with caplog.at_level(logging.WARNING):
            assert CalibrationMatrix.load(p, max_age_days=14.0) is None

        assert "已过期 60.0 天 > 14.0 天" in caplog.text

    def test_load_near_expiry_warns_but_returns(self, tmp_path, caplog):
        """超过 0.67×TTL 但未超 TTL ⇒ 告警且仍可用（不误杀）。"""
        import os
        import time

        cm = _fitted_cm()
        p = tmp_path / "cal.json"
        assert cm.save(p) is True
        old = time.time() - 10 * 86400  # 10 天 / 14 天阈值
        os.utime(p, (old, old))

        with caplog.at_level(logging.WARNING):
            loaded = CalibrationMatrix.load(p, max_age_days=14.0)

        assert loaded is not None and loaded.is_ready() is True
        assert "接近过期" in caplog.text

    def test_save_exception_returns_false(self, tmp_path, monkeypatch, caplog):
        """写盘异常 ⇒ save 返回 False 并告警，不抛错（调用方据此保留旧文件）。"""
        import src.core.utils.atomic_io as atomic_io_mod

        def _boom(*_a, **_k):
            raise OSError("disk full")

        monkeypatch.setattr(atomic_io_mod, "atomic_write_json", _boom)
        cm = _fitted_cm()

        with caplog.at_level(logging.WARNING):
            assert cm.save(tmp_path / "cal.json") is False

        assert "保存失败" in caplog.text

    def test_load_age_check_oserror_fails_open(self, tmp_path, monkeypatch, caplog):
        """年龄检查 OSError（权限/IO）⇒ fail-open 按可用处理，不误杀可用矩阵（P0-1）。"""
        from pathlib import Path

        cm = _fitted_cm()
        p = tmp_path / "cal.json"
        assert cm.save(p) is True
        real_stat = Path.stat
        target = str(p)

        def _stat(self, *a, **k):
            # exists() 会以 follow_symlinks= 关键字调用 stat，勿误伤；只让年龄检查那一处失败
            if str(self) == target and "follow_symlinks" not in k:
                raise OSError("permission denied")
            return real_stat(self, *a, **k)

        monkeypatch.setattr(Path, "stat", _stat)

        with caplog.at_level(logging.WARNING):
            loaded = CalibrationMatrix.load(p, max_age_days=14.0)

        assert loaded is not None and loaded.is_ready() is True
        assert "年龄检查失败(按可用处理)" in caplog.text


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

    def test_bad_actual_skipped_without_aborting(self):
        """actual 缺位置键(KeyError) ⇒ 整期丢弃：不计期数、不留半截样本（2026-12-13 修复）。"""
        arch = _synthetic_archive(20)
        arch["2026202"]["actual"].pop("ge")
        samples, meta = _collect_samples(arch)
        assert meta["n_periods"] == 19
        # 修复前：wan/qian/bai/shi=200、ge=190（半写入）；修复后五位置一致
        assert {p: len(samples[p]) for p in POSITIONS} == {p: 190 for p in POSITIONS}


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

    # ── 2026-12-13 P2-2 健康自检接线（1b0643c）────────────────────────
    def test_diag_absent_below_min_periods(self, tmp_path):
        """期数 < 30（_diagnostics 的 min_periods）不写 meta.diag，避免小样本噪声。"""
        import json

        arch = self._write_archive(tmp_path, 20)
        out = tmp_path / "cal.json"
        res = refit_default(archive_path=arch, save_path=out)
        assert res["ok"] is True
        assert "diag" not in res["meta"]
        assert "diag" not in json.loads(out.read_text(encoding="utf-8"))["meta"]

    def test_overconf_warning_logged_and_diag_persisted(self, tmp_path, monkeypatch, caplog):
        """joint_overconf > 0.10 必须 WARNING，且 diag 原样落盘（消费方可据此降级）。"""
        arch = self._write_archive(tmp_path, 20)
        out = tmp_path / "cal.json"
        diag = {
            "n_eval_periods": 42,
            "ece_top1_cal": 0.0123,
            "joint_mean_q": 0.3872,
            "joint_hit": 0.2524,
            "joint_overconf": 0.1348,
        }
        monkeypatch.setattr(cm_mod, "_diagnostics", lambda *a, **k: dict(diag))

        with caplog.at_level(logging.WARNING):
            res = refit_default(archive_path=arch, save_path=out)

        assert res["ok"] is True
        assert res["meta"]["diag"] == diag
        assert "过度自信 0.1348" in caplog.text
        assert "预测 0.3872 vs 实际 0.2524" in caplog.text
        assert "n=42" in caplog.text
        assert "cal_top8_min_pos" in caplog.text

    def test_overconf_boundary_010_not_warned(self, tmp_path, monkeypatch, caplog):
        """阈值是严格大于：恰好 0.10 不告警（避免踩线噪声刷屏）。"""
        arch = self._write_archive(tmp_path, 20)
        out = tmp_path / "cal.json"
        monkeypatch.setattr(
            cm_mod,
            "_diagnostics",
            lambda *a, **k: {
                "n_eval_periods": 30,
                "ece_top1_cal": 0.01,
                "joint_mean_q": 0.30,
                "joint_hit": 0.20,
                "joint_overconf": 0.10,
            },
        )

        with caplog.at_level(logging.WARNING):
            res = refit_default(archive_path=arch, save_path=out)

        assert res["ok"] is True
        assert res["meta"]["diag"]["joint_overconf"] == 0.10
        assert "过度自信" not in caplog.text

    def test_diagnostics_exception_is_swallowed(self, tmp_path, monkeypatch, caplog):
        """自检异常只记 DEBUG，不得阻断重拟合落盘（诊断是附加项，不是主链）。"""
        arch = self._write_archive(tmp_path, 20)
        out = tmp_path / "cal.json"

        def _boom(*a, **k):
            raise RuntimeError("diag disk full")

        monkeypatch.setattr(cm_mod, "_diagnostics", _boom)

        caplog.set_level(logging.DEBUG, logger=cm_mod.logger.name)
        res = refit_default(archive_path=arch, save_path=out)

        assert res["ok"] is True
        assert "diag" not in res["meta"]
        assert out.exists() is True
        assert "健康自检跳过" in caplog.text
        assert "diag disk full" in caplog.text


class TestDiagnostics:
    """2026-12-13 P2-2：期级连乘过度自信自检（只读描述，不改映射）。"""

    def test_skips_unreconciled_and_incomplete_records(self):
        """未对账/无 actual/fused_probs 不足 10 维的记录一律跳过，不产出 diag。"""
        cm = _fitted_cm()
        arch = _synthetic_archive(3)
        arch["2026200"]["reconciled"] = False
        arch["2026201"].pop("actual")
        arch["2026202"]["predictions"]["wan"]["fused_probs"] = [0.1] * 9
        assert _diagnostics(cm, arch, min_periods=1) == {}

    def test_bad_actual_values_skip_record_without_poisoning_count(self):
        """actual 缺键(KeyError)/非数字(ValueError) 的记录被丢弃，期级计数只算完整记录。"""
        cm = _fitted_cm()
        arch = _synthetic_archive(3)
        arch["2026200"]["actual"].pop("ge")  # KeyError
        arch["2026201"]["actual"]["wan"] = "x"  # int("x") → ValueError

        diag = _diagnostics(cm, arch, min_periods=1)

        assert diag["n_eval_periods"] == 1  # 仅 2026202 完整走完
        assert 0.0 <= diag["joint_hit"] <= 1.0
        assert abs(diag["joint_overconf"] - (diag["joint_mean_q"] - diag["joint_hit"])) < 1e-4

    def test_missing_position_mapping_skipped(self):
        """矩阵缺位置映射 ⇒ calibrate_probs=None 被跳过，period_confidence fail-closed。"""
        cm = _fitted_cm()
        cm._knots.pop("ge")
        assert _diagnostics(cm, _synthetic_archive(3), min_periods=1) == {}

    def test_min_periods_gate(self):
        """期级样本数严格小于 min_periods 返回空；达到下限才产出，n_eval_periods 如实计数。"""
        cm = _fitted_cm(20)
        arch = _synthetic_archive(20)
        assert _diagnostics(cm, arch) == {}  # 默认 min_periods=30
        diag = _diagnostics(cm, arch, min_periods=20)
        assert diag["n_eval_periods"] == 20
        assert 0.0 <= diag["ece_top1_cal"] <= 1.0


class TestLoadDefault:
    """load_default：TTL 策略解析与降级（第十轮 P2-2）。"""

    def test_explicit_max_age_skips_policy(self, monkeypatch):
        """显式传值优先，不解析配置（回滚/测试口径可确定）。"""
        import src.core.evidence_guard as eg

        seen = {}

        def _fake_load(path=None, max_age_days=None):
            seen.update(path=path, age=max_age_days)
            return "SENTINEL"

        def _no_resolve(*_a, **_k):
            raise AssertionError("显式 max_age_days 不应触发策略解析")

        monkeypatch.setattr(CalibrationMatrix, "load", _fake_load)
        monkeypatch.setattr(eg, "resolve_max_age_days", _no_resolve)

        assert load_default(max_age_days=3.0) == "SENTINEL"
        assert seen == {"path": cm_mod.DEFAULT_CALIB_PATH, "age": 3.0}

    def test_resolves_ttl_from_policy(self, monkeypatch):
        """未显式传值 ⇒ 用 artifact_freshness 策略值（键与默认值固定）。"""
        import src.core.evidence_guard as eg

        calls = []
        seen = {}

        def _fake_resolve(key, default):
            calls.append((key, default))
            return 7.0

        def _fake_load(path=None, max_age_days=None):
            seen["age"] = max_age_days
            return "OK"

        monkeypatch.setattr(eg, "resolve_max_age_days", _fake_resolve)
        monkeypatch.setattr(CalibrationMatrix, "load", _fake_load)

        assert load_default() == "OK"
        assert calls == [("calibration_matrix_max_age_days", 45.0)]
        assert seen["age"] == 7.0

    def test_policy_resolution_failure_falls_back_45(self, monkeypatch, caplog):
        """策略解析异常 ⇒ 回退 45 天并 WARNING，不抛错（日循环零侵入）。"""
        import src.core.evidence_guard as eg

        seen = {}

        def _boom(*_a, **_k):
            raise RuntimeError("config broken")

        def _fake_load(path=None, max_age_days=None):
            seen["age"] = max_age_days
            return "OK"

        monkeypatch.setattr(eg, "resolve_max_age_days", _boom)
        monkeypatch.setattr(CalibrationMatrix, "load", _fake_load)

        with caplog.at_level(logging.WARNING):
            assert load_default() == "OK"

        assert seen["age"] == 45.0
        assert "TTL 策略解析失败(回退 45 天)" in caplog.text
        assert "config broken" in caplog.text
