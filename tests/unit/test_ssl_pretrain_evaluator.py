# -*- coding: utf-8 -*-
"""回归锁：``SSLEvaluator`` 的双列指标 / 对照门 / 措辞 / TOST 自检。

覆盖：M1–M6 表观与样本外双列 + ``Gap_M``、阳性对照先行（λ3 Wilson 下限 > α）、
阴性对照越界 ⇒ 退出码 2 语义、BH-FDR 复用既有设施、``NOT_ADMITTED`` 终态措辞、
TOST 注入变异自检必须被检出（验证器不恒真 / 不恒假）、报告写盘白名单。

⛔ O-8：输入全部由 numpy 合成；写盘只发生在本文件用 ``monkeypatch`` 把
白名单根指到 ``tmp_path`` 的用例中；不写 logs/ models/ data/ config/。
"""
from __future__ import annotations

import copy
import json
import math
import sys
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.core.ssl_pretrain.config import (  # noqa: E402
    PROJECT_ROOT,
    SSLContractViolation,
    resolve_config,
)
from src.core.ssl_pretrain.data import (  # noqa: E402
    DUPLICATE_NOTE,
    PerturbationBuilder,
    Snapshot,
)
from src.core.ssl_pretrain.evaluate import (  # noqa: E402
    ALPHA,
    MetricRecord,
    SSLEvaluator,
)
from src.core.ssl_pretrain.objective import (  # noqa: E402
    LevelResult,
    SSLObjectiveResult,
)
from src.core.ssl_pretrain.stats import StatAdapter  # noqa: E402

SYNTHETIC_N = 600
SYNTHETIC_SPLIT = 400
EVAL_SEED = 20261107
EVAL_REPEATS = 40


def _make_snapshot() -> Snapshot:
    """纯 numpy 合成的只读快照（不读生产 CSV）。"""
    rng = np.random.default_rng(EVAL_SEED)
    digits = rng.integers(0, 10, (SYNTHETIC_N, 5)).astype(np.int64)
    return Snapshot(
        csv_path="<synthetic-numpy-array>",
        digits=digits,
        periods=2004001 + np.arange(SYNTHETIC_N, dtype=np.int64),
        sha256="0" * 64,
        n_rows=SYNTHETIC_N,
        gap_indices=np.array([], dtype=np.int64),
        duplicate_extra_rows=280,
        duplicate_involved_rows=560,
        duplicate_note=DUPLICATE_NOTE,
        split_index=SYNTHETIC_SPLIT,
        holdout_size=SYNTHETIC_N - SYNTHETIC_SPLIT,
        distribution_baseline={
            "means_per_position": [4.5] * 5,
            "shannon_entropy_bits_per_position": [3.3219] * 5,
            "uniform_theory_entropy_bits": 3.321928,
        },
    )


def _make_batches(snapshot: Snapshot):
    return PerturbationBuilder(
        clean=snapshot.digits,
        gap_indices=snapshot.gap_indices,
        seed=EVAL_SEED,
    ).build()


def _make_objective_result(objective_id: str, batches, delta_offset: float):
    """构造 on/off 两臂的最小 LevelResult 集合（M1/M2 的判据输入）。

    两臂仅差一个常数偏移 ⇒ 退化斜率与稳定度相同 ⇒ M1/M2 样本外判据未过，
    从而稳定复现 ``NOT_ADMITTED`` 终态，不受随机波动影响。
    """
    levels = []
    for batch in batches:
        delta = 0.01 + 0.002 * batch.intensity + delta_offset
        levels.append(
            LevelResult(
                key=batch.key,
                kind=batch.spec.kind,
                intensity=batch.intensity,
                param_name=batch.spec.param_name,
                param_value=batch.spec.param_value,
                anchor=batch.spec.anchor,
                delta_l_row=np.full(SYNTHETIC_N, delta, dtype=np.float64),
                s_rep_row=np.full(
                    SYNTHETIC_N, 0.9 - 0.01 * batch.intensity, dtype=np.float64
                ),
                d_rep_row=np.full(
                    SYNTHETIC_N, 0.1 + 0.05 * batch.intensity, dtype=np.float64
                ),
                recon_clean_row=np.full(SYNTHETIC_N, 2.0, dtype=np.float64),
                recon_pert_row=np.full(
                    SYNTHETIC_N, 2.0 + delta, dtype=np.float64
                ),
            )
        )
    return SSLObjectiveResult(
        objective_id=objective_id,
        representation={},
        consistency={},
        aux_stats={},
        init_state={},
        regularizer=0.0,
        levels=levels,
    )


def _make_inference(seed: int) -> np.ndarray:
    return np.random.default_rng(seed).integers(
        0, 10, (SYNTHETIC_N, 5)
    ).astype(np.int64)


@pytest.fixture(scope="module")
def report_bundle(tmp_path_factory):
    """跑一次完整 ``evaluate()``，供多个断言复用（避免重复 MC 开销）。"""
    stats = StatAdapter()
    # 第二守护统计量只是并列报告的保守多透镜；主判据只用 drift_any。
    # 用轻量替身缩短 MC 时长，不改变 M3 主曲线与 G0–G5 判定语义。
    stats.breakout_alert = lambda series: False
    cfg = replace(
        resolve_config(env={}),
        pretrain_enabled=True,
        repeats=EVAL_REPEATS,
        seed=EVAL_SEED,
    )
    snapshot = _make_snapshot()
    batches = _make_batches(snapshot)
    evaluator = SSLEvaluator(
        config=cfg,
        stats=stats,
        repeats=EVAL_REPEATS,
        seed=EVAL_SEED,
        report_root=tmp_path_factory.mktemp("ssl_eval"),
    )
    proof = {
        "verdict": "IDENTICAL",
        "selftest": {"pass": True},
        "production_files_unchanged": True,
    }
    report = evaluator.evaluate(
        snapshot=snapshot,
        batches=batches,
        off_result=_make_objective_result("off_random_projection", batches, 0.0),
        on_result=_make_objective_result("f1_masked_denoise", batches, 0.001),
        off_inference=_make_inference(11),
        on_inference=_make_inference(22),
        equivalence_proof=proof,
        timing={"off": 0.1, "on": 0.1},
    )
    return report, evaluator, stats


class TestMetricDualColumns:
    """M1–M6 必须同时给出表观 / 样本外两列与 Gap_M。"""

    def test_six_metrics_carry_both_windows_and_gap(self, report_bundle):
        report, _, _ = report_bundle
        assert [m.metric_id for m in report.metrics] == [
            "M1", "M2", "M3", "M4", "M5", "M6",
        ]
        for metric in report.metrics:
            assert isinstance(metric, MetricRecord)
            assert math.isfinite(metric.apparent)
            assert math.isfinite(metric.oos)
            assert math.isclose(
                metric.gap_m, abs(metric.apparent - metric.oos), abs_tol=1e-6
            )
            assert metric.wilson_ci[0] <= metric.wilson_ci[1]
            assert isinstance(metric.passed, bool)
            assert metric.assertion_site and metric.reused_facility

    def test_render_text_exposes_both_windows_and_gap(self, report_bundle):
        report, _, _ = report_bundle
        text = report.render_text()
        assert "表观(训练窗)" in text
        assert "样本外(留出窗)" in text
        assert "Gap_M" in text
        for metric_id in ("M1", "M2", "M3", "M4", "M5", "M6"):
            assert metric_id in text

    def test_report_to_dict_has_oos_and_gap_for_each_metric(self, report_bundle):
        report, _, _ = report_bundle
        payload = report.to_dict()
        assert len(payload["metrics"]) == 6
        for row in payload["metrics"]:
            assert {"apparent", "oos", "gap_m"} <= set(row)


class TestControlGates:
    """阳性对照先行 / 阴性对照越界 / 终态措辞 / BH-FDR 复用。"""

    def test_positive_control_precedes_admission(self, report_bundle):
        report, evaluator, _ = report_bundle
        positive = report.positive_control
        assert positive["primary_detector"].startswith("uniformity_scan.drift_any")
        assert positive["monotone_non_decreasing"] is True
        assert positive["lambda3_wilson_low"] > ALPHA
        assert positive["q_min"] < 0.05
        assert report.metrics[2].passed is True  # M3

        # 反例：λ3 Wilson 下限未过 α 时 M3 必须 FAIL（对照门不可绕过）
        broken = copy.deepcopy(positive)
        broken["primary_curve"][-1]["wilson"] = [0.01, 0.5]
        assert evaluator.compute_m3(broken).passed is False

    def test_negative_control_out_of_band_forces_exit_code_2(self):
        stats = StatAdapter()
        # 恒触发守护 ⇒ FPR=1.0，必然越出 [α−3SE, α+3SE]
        stats._uniformity_scan = lambda digits: {"drift_any": True}
        harness = stats.null_mc_harness(EVAL_REPEATS, EVAL_SEED)
        assert harness["in_band"] is False
        assert harness["exit_code"] == 2

        evaluator = SSLEvaluator(
            resolve_config(env={}), stats, EVAL_REPEATS, EVAL_SEED,
            PROJECT_ROOT / ".tmp",
        )
        m4 = evaluator.compute_m4(harness)
        assert m4.passed is False
        assert "退出码 ≠ 2" in m4.assertion_site

    def test_not_admitted_wording_is_terminal_without_waiting_plan(self, report_bundle):
        report, _, _ = report_bundle
        assert report.final_verdict == "NOT_ADMITTED"
        reason = report.verdict_reason
        assert "未达准入门" in reason
        assert "锁住 = 系统正确稳态" in reason
        assert "⛔ 不设任何等待" in reason
        for banned in (
            "继续攒样本",
            "将来可达",
            "攒够样本",
            "后续将复核",
            "等待更多样本后",
        ):
            assert banned not in reason
        assert report.exit_code == 0

    def test_bh_fdr_reuses_existing_facilities(self, report_bundle):
        report, _, stats = report_bundle
        checklist = report.reuse_checklist
        assert (
            checklist["statsmodels.stats.multitest.multipletests(fdr_bh)"]
            == "已复用 / 未替换"
        )
        assert "scripts/_iid_equivalence_audit.py::bh_reject" in checklist
        assert "scripts/_iid_equivalence_audit.py::wilson" in checklist
        assert "未另起零分布" in checklist["zero_distribution_discipline"]

        from statsmodels.stats.multitest import multipletests

        pvals = [0.001, 0.02, 0.5]
        _, q_reference, _, _ = multipletests(
            np.asarray(pvals), method="fdr_bh", alpha=0.05
        )
        assert np.allclose(stats.fdr_bh(pvals, 0.05)["qvalues"], q_reference)


class TestTostSelfTest:
    """TOST 注入变异自检必须检出；验证器既非恒真也非恒假。"""

    def test_injected_shift_is_detected(self):
        stats = StatAdapter()
        evaluator = SSLEvaluator(
            resolve_config(env={}), stats, EVAL_REPEATS, EVAL_SEED,
            PROJECT_ROOT / ".tmp",
        )
        n_rows, split = 100000, 70000
        base = np.random.default_rng(EVAL_SEED).integers(
            0, 10, (n_rows, 5)
        ).astype(np.int64)
        equivalence = evaluator.run_tost(
            base.copy(), base.copy(), slice(0, split), slice(split, n_rows)
        )
        # 恒等输入在大样本下可确立等价 ⇒ 验证器不是「永远判未达等价」
        assert equivalence["strict_apparent"]["equivalent_at_0.05"] is True
        # 注入已知偏移后必须判未达等价 ⇒ 验证器不是「永远判等价」
        assert equivalence["selftest_detected"] is True
        assert equivalence["selftest_probe"]["equivalent_at_0.05"] is False
        assert (
            equivalence["shift_classification"]
            == "NO_OBSERVED_SHIFT__EQUIVALENCE_NOT_ESTABLISHED"
        )


class TestReportWriteWhitelist:
    """``ControlReport.write`` 只接受 .tmp 白名单。"""

    @pytest.mark.parametrize("root", ["logs", "models", "data", "config"])
    def test_write_rejects_production_roots(self, report_bundle, root):
        report, _, _ = report_bundle
        target = PROJECT_ROOT / root / "ssl_qa_probe.json"
        with pytest.raises(SSLContractViolation):
            report.write(target)

    def test_write_accepts_tmp_whitelist(self, report_bundle, tmp_path, monkeypatch):
        import src.core.ssl_pretrain.evaluate as evaluate_mod

        monkeypatch.setattr(evaluate_mod, "PROJECT_ROOT", tmp_path)
        target = tmp_path / ".tmp" / "ssl_qa" / "control_report.json"
        written = report_bundle[0].write(target)
        assert written == target
        payload = json.loads(target.read_text(encoding="utf-8"))
        assert payload["final_verdict"] == "NOT_ADMITTED"
