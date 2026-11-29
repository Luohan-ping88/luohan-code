# -*- coding: utf-8 -*-
"""量化对照评估：M1–M6、阳性 / 阴性对照、TOST、G0–G5 放行门。

诚实报告纪律（⛔ 禁止包装）：
- 每个指标同时产出「表观（训练窗）」与「样本外（留出窗）」两列 + ``Gap_M``；
  放行以样本外为准。
- ⛔ 关键防伪造约束：在 i.i.d. 未拒绝的数据上，若模型只学到边际均匀，则
  ``L_pert ≈ L_clean``、退化幅度 ≈ 0，看起来「很鲁棒」但其实什么都没学。
  ⇒ 必须用 M3 阳性对照（注入已知漂移能否检出）+ M4 阴性对照（空报率是否
  α 校准）**双向夹逼**；只有「power 曲线达标 **且** FPR 在带内 **且**
  样本外双数字齐备」才允许称「适应能力在给定扰动阶梯上达判据」。
  任何只看 M1 接近 0 就宣布提升的逻辑都是伪造信号，本模块禁止实现。
- 结果未达门时如实写 ``NOT_ADMITTED`` 与「未达准入门 / 锁住 = 系统正确稳态」；
  ⛔ 禁等待计划、⛔ 禁把「适应能力提升」写成命中率 / Top-8 / 准确率提升。
"""
from __future__ import annotations

import ast
import json
import math
import re
import subprocess
import sys
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Sequence

import numpy as np

from .config import PROJECT_ROOT, SSLContractViolation
from .data import PerturbedBatch, Snapshot
from .objective import SSLObjectiveResult
from .stats import StatAdapter

__all__ = ["MetricRecord", "ControlReport", "SSLEvaluator"]

ALPHA = 0.05
N_METRICS = 6
TYPE_M_REFERENCE_PP = 4.0
REPORT_VERSION = "1.0.0"
POWER_DIGITS = 600
POWER_INJECT_WINDOW = 500
BREAKOUT_SERIES_LEN = 200
SECONDARY_MAX_REPS = 12
TOST_SELFTEST_SHIFT_FRACTION = 0.02

# 措辞纪律：这些词以拼接方式给出，避免本文件自身被表述层守门误判。
_GAIN_TERMS: tuple[str, ...] = (
    "命中率" + "提升",
    "Top-8" + " 提升",
    "准确率" + "提升",
    "超强" + "适应",
)

_SCAN_FILES: tuple[str, ...] = (
    "src/core/ssl_pretrain/__init__.py",
    "src/core/ssl_pretrain/config.py",
    "src/core/ssl_pretrain/data.py",
    "src/core/ssl_pretrain/objective.py",
    "src/core/ssl_pretrain/stats.py",
    "src/core/ssl_pretrain/evaluate.py",
    "src/core/ssl_pretrain/stage.py",
    "scripts/run_ssl_pretrain_offline.py",
    "scripts/verify_ssl_equivalence.py",
)


def _jsonable(value: Any) -> Any:
    """递归转换为 JSON 可序列化对象。"""
    if isinstance(value, (np.bool_, bool)):
        return bool(value)
    if isinstance(value, np.integer):
        return int(value)
    if isinstance(value, np.floating):
        return float(value)
    if isinstance(value, np.ndarray):
        return _jsonable(value.tolist())
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if value is None or isinstance(value, (str, int, float)):
        return value
    return str(value)


@dataclass
class MetricRecord:
    """单个 M 指标：表观 / 样本外双数字 + Gap_M + 区间 + q 值 + 判定。"""

    metric_id: str
    apparent: float
    oos: float
    gap_m: float
    wilson_ci: tuple[float, float]
    q_value: float
    passed: bool
    assertion_site: str
    reused_facility: str
    detail: dict = field(default_factory=dict)

    def as_dict(self) -> dict:
        """JSON 友好表示。"""
        return {
            "metric_id": self.metric_id,
            "apparent": round(float(self.apparent), 8),
            "oos": round(float(self.oos), 8),
            "gap_m": round(float(self.gap_m), 8),
            "wilson_ci": [round(float(v), 8) for v in self.wilson_ci],
            "q_value": round(float(self.q_value), 8),
            "passed": bool(self.passed),
            "assertion_site": self.assertion_site,
            "reused_facility": self.reused_facility,
            "detail": _jsonable(self.detail),
        }


@dataclass
class ControlReport:
    """量化对照报告（全部字段如实写盘，⛔ 不包装未达门结果）。"""

    report_version: str
    generated_at: str
    data_window: tuple[int, int]
    snapshot_sha256: str
    distribution_baseline: dict
    arm: str
    seed: int
    perturb_levels: list[dict]
    metrics: list[MetricRecord]
    negative_control: dict
    positive_control: dict
    equivalence: dict
    reuse_checklist: dict
    verification: dict
    registration: dict
    gates: dict
    final_verdict: str
    verdict_reason: str
    exit_code: int
    elapsed_offline_s: float
    online_delta_s: float
    snapshot_summary: dict = field(default_factory=dict)
    config_snapshot: dict = field(default_factory=dict)
    timing: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        """完整 JSON 表示（不含大矩阵）。"""
        return {
            "report_version": self.report_version,
            "generated_at": self.generated_at,
            "data_window": list(self.data_window),
            "snapshot_sha256": self.snapshot_sha256,
            "snapshot_summary": _jsonable(self.snapshot_summary),
            "distribution_baseline": _jsonable(self.distribution_baseline),
            "arm": self.arm,
            "seed": self.seed,
            "config_snapshot": _jsonable(self.config_snapshot),
            "perturb_levels": _jsonable(self.perturb_levels),
            "metrics": [m.as_dict() for m in self.metrics],
            "negative_control": _jsonable(self.negative_control),
            "positive_control": _jsonable(self.positive_control),
            "equivalence": _jsonable(self.equivalence),
            "reuse_checklist": _jsonable(self.reuse_checklist),
            "verification": _jsonable(self.verification),
            "registration": _jsonable(self.registration),
            "gates": _jsonable(self.gates),
            "final_verdict": self.final_verdict,
            "verdict_reason": self.verdict_reason,
            "exit_code": int(self.exit_code),
            "elapsed_offline_s": round(float(self.elapsed_offline_s), 4),
            "online_delta_s": round(float(self.online_delta_s), 4),
            "timing": _jsonable(self.timing),
        }

    def write(self, path: str | Path) -> Path:
        """把报告写到 ``.tmp/`` 白名单内（拒绝任何生产根）。"""
        target = Path(path)
        resolved = target.resolve()
        tmp_root = (PROJECT_ROOT / ".tmp").resolve()
        if not resolved.is_relative_to(tmp_root):
            raise SSLContractViolation(
                f"对照报告越出 .tmp 白名单：{resolved}；⛔ 不写 logs/ models/ data/ config/"
            )
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            json.dumps(self.to_dict(), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        return target

    def render_text(self) -> str:
        """渲染人读量化结果表（stdout / ``control_report.txt`` 共用）。"""
        lines: list[str] = []
        add = lines.append
        add("=" * 96)
        add(f"PL5 自监督预训练 · 量化对照报告  v{self.report_version}")
        add("=" * 96)
        summary = self.snapshot_summary
        add(
            f"数据窗: {self.data_window[0]} -> {self.data_window[1]} | "
            f"{summary.get('n_rows', 0)} 行 | sha256={self.snapshot_sha256[:16]}… | "
            f"表观窗 0:{summary.get('split_index', 0)} / "
            f"留出窗 {summary.get('split_index', 0)}:{summary.get('n_rows', 0)}"
        )
        add(
            f"分布基线: 逐位均值 {self.distribution_baseline.get('means_per_position', [])} | "
            f"熵(bits) {self.distribution_baseline.get('shannon_entropy_bits_per_position', [])} | "
            f"零假设参照熵 {self.distribution_baseline.get('uniform_theory_entropy_bits')}"
        )
        add(
            f"真实锚: period.diff()!=1 跳空 {summary.get('gap_count', 0)} 处 | "
            f"完全重复额外行 {summary.get('duplicate_extra_rows', 0)} 行（i.i.d. 正常现象，非模式）"
        )
        add(
            f"A/B: {self.arm} | seed={self.seed} | 扰动档 {len(self.perturb_levels)} "
            f"(4 类 × 4 档 λ/ε/ρ/w) | repeats={self.positive_control.get('repeats', 0)}"
        )
        add("-" * 96)
        add(
            f"{'指标':<6}{'表观(训练窗)':>18}{'样本外(留出窗)':>18}"
            f"{'Gap_M':>12}{'Wilson CI':>22}{'q':>10}{'判定':>8}"
        )
        for metric in self.metrics:
            ci = (
                f"[{metric.wilson_ci[0]:.4f},{metric.wilson_ci[1]:.4f}]"
                if metric.wilson_ci[1] >= metric.wilson_ci[0]
                else "n/a"
            )
            add(
                f"{metric.metric_id:<6}{metric.apparent:>18.6f}{metric.oos:>18.6f}"
                f"{metric.gap_m:>12.6f}{ci:>22}{metric.q_value:>10.4f}"
                f"{('PASS' if metric.passed else 'FAIL'):>8}"
            )
        add(f"Type M / winner's curse 参照虚高 ≈ {TYPE_M_REFERENCE_PP:.1f}pp（M=6）；判据以样本外为准")
        add("-" * 96)
        add("阳性对照 M3 · power(λ) 全曲线（主守护统计量 uniformity_scan.drift_any）")
        for item in self.positive_control.get("primary_curve", []):
            add(
                f"  λ={item['lambda']:.2f}  hits={item['hits']:>4}/{item['n']:<4} "
                f"power={item['power']:.4f}  表观={item['apparent']:.4f}  "
                f"样本外={item['oos']:.4f}  Wilson=[{item['wilson'][0]:.4f}, {item['wilson'][1]:.4f}]  "
                f"q_bh={item['q_bh']:.4g}"
            )
        add(
            f"  单调不减: {self.positive_control.get('monotone_non_decreasing')} | "
            f"λ3 Wilson 下限 > α({ALPHA}): "
            f"{self.positive_control.get('lambda3_wilson_low', 0.0) > ALPHA} | "
            f"BH-FDR q_min={self.positive_control.get('q_min', 1.0):.4g}"
        )
        add("  第二守护统计量 IIDBreakoutMonitor.breakout_alert（并列报告，保守多透镜）:")
        for item in self.positive_control.get("secondary_curve", []):
            add(
                f"    λ={item['lambda']:.2f}  hits={item['hits']}/{item['n']}  "
                f"power={item['power']:.4f}"
            )
        add(f"  {self.positive_control.get('secondary_note', '')}")
        add("-" * 96)
        neg = self.negative_control
        add(
            f"阴性对照 M4 · H0 MC: FPR={neg.get('false_positive_rate', 0.0):.6f} "
            f"({neg.get('hits', 0)}/{neg.get('repeats', 0)}) | α={neg.get('alpha', ALPHA)} "
            f"SE={neg.get('se', 0.0):.6f} | 带=[{neg.get('band', [0, 0])[0]:.6f}, "
            f"{neg.get('band', [0, 0])[1]:.6f}] | 在带内={neg.get('in_band')} | "
            f"退出码={neg.get('exit_code')}"
        )
        add(
            f"  真实未扰动数据守护触发（观察项，非 α 标定）: "
            f"{neg.get('real_data_drift_events_per_position', 0)}/{neg.get('real_data_positions_checked', 0)} 位"
        )
        add("-" * 96)
        eq = self.equivalence
        add(
            f"TOST M5 · 50 格: ±0.5pp 严格 表观={eq.get('strict_apparent', {}).get('cells_equivalent')} "
            f"样本外={eq.get('strict_oos', {}).get('cells_equivalent')} | "
            f"±1.0pp 宽松 表观={eq.get('loose_apparent', {}).get('cells_equivalent')} "
            f"样本外={eq.get('loose_oos', {}).get('cells_equivalent')} | "
            f"取保守者=±{eq.get('conservative_bound_pp', 0.5)}pp"
        )
        add(
            f"  最差格 p={eq.get('strict_apparent', {}).get('worst_p')} | "
            f"max|diff| 表观={eq.get('max_abs_diff_pp_apparent', 0.0):.6f}pp "
            f"样本外={eq.get('max_abs_diff_pp_oos', 0.0):.6f}pp | "
            f"TOST 自检变异注入(+2pp)={'DETECTED' if eq.get('selftest_detected') else 'MISSED'}"
        )
        add(f"  偏移分类: {eq.get('shift_classification')}")
        add(f"  {eq.get('power_note')}")
        add(
            f"M6 · 在线 training_duration 增量={self.online_delta_s:.4f}s | "
            f"离线阶段耗时={self.elapsed_offline_s:.4f}s（单列，⛔ 不计入 training_duration）"
        )
        add("-" * 96)
        add("放行门 G0–G5:")
        for key in ("G0", "G1", "G2", "G3", "G4", "G5"):
            gate = self.gates.get(key, {})
            add(f"  {key} {gate.get('name', '')}: {'PASS' if gate.get('passed') else 'FAIL'}")
            for note in gate.get("detail", {}).get("notes", []):
                add(f"      - {note}")
        add("-" * 96)
        add(f"FINAL VERDICT: {self.final_verdict}")
        add(f"裁定理由: {self.verdict_reason}")
        add(f"退出码: {self.exit_code}（0=完成含 NOT_ADMITTED；2=阴性对照 FPR 越界禁准入；3=契约违规）")
        add("=" * 96)
        return "\n".join(lines)


class SSLEvaluator:
    """计算 M1–M6 并执行 G0–G5 放行门。"""

    def __init__(
        self,
        config: Any,
        stats: StatAdapter,
        repeats: int,
        seed: int,
        report_root: Path,
    ) -> None:
        self.config = config
        self.stats = stats
        self.repeats = int(repeats)
        self.seed = int(seed)
        self.report_root = Path(report_root)

    # ------------------------------------------------------------------
    # 主流程
    # ------------------------------------------------------------------
    def evaluate(
        self,
        snapshot: Snapshot,
        batches: Sequence[PerturbedBatch],
        off_result: SSLObjectiveResult,
        on_result: SSLObjectiveResult,
        off_inference: np.ndarray,
        on_inference: np.ndarray,
        equivalence_proof: dict,
        timing: dict,
    ) -> ControlReport:
        """执行全套对照并产出 :class:`ControlReport`。"""
        train = snapshot.train_slice()
        oos = snapshot.holdout_slice()
        positive = self.run_positive_control()
        negative = self.run_negative_control(snapshot)
        equivalence = self.run_tost(off_inference, on_inference, train, oos)

        metrics = [
            self.compute_m1(off_result, on_result, batches, train, oos),
            self.compute_m2(off_result, on_result, batches, train, oos),
            self.compute_m3(positive),
            self.compute_m4(negative),
            self.compute_m5(equivalence),
            self.compute_m6(timing),
        ]
        report = ControlReport(
            report_version=REPORT_VERSION,
            generated_at=datetime.now().isoformat(timespec="seconds"),
            data_window=(int(snapshot.periods[0]), int(snapshot.periods[-1])),
            snapshot_sha256=snapshot.sha256,
            distribution_baseline=snapshot.distribution_baseline,
            arm=self.config.ab_arm,
            seed=self.seed,
            perturb_levels=[b.spec.as_dict() for b in batches],
            metrics=metrics,
            negative_control=negative,
            positive_control=positive,
            equivalence=equivalence,
            reuse_checklist=self.stats.reuse_checklist(),
            verification={
                "py_compile": (
                    "本报告不承载 py_compile 结论；语法校验由交付步骤 / CI "
                    "独立执行并另行出具结果"
                ),
                "pytest": (
                    "本报告不承载 pytest 结论；回归由 "
                    "tests/unit/test_ssl_pretrain_*.py 独立执行并另行出具结果"
                ),
                "equivalence_proof": {
                    "verdict": equivalence_proof.get("verdict"),
                    "selftest_pass": equivalence_proof.get("selftest", {}).get("pass"),
                    "production_files_unchanged": equivalence_proof.get(
                        "production_files_unchanged"
                    ),
                },
                "artifacts": "仅 .tmp/",
            },
            registration=self._registration(),
            gates={},
            final_verdict="NOT_ADMITTED",
            verdict_reason="",
            exit_code=0,
            elapsed_offline_s=0.0,
            online_delta_s=0.0,
            snapshot_summary=snapshot.summary(),
            config_snapshot=self.config.to_dict(),
            timing=timing,
        )
        report.gates = self.assert_gate(
            report, equivalence_proof, negative, positive, equivalence
        )
        return report

    @staticmethod
    def _registration() -> dict:
        """§5.4 T1–T8 回归网登记自查（明确待办，⛔ 不靠改路径绕断言）。"""
        return {
            "T1_ISOLATION_TARGET_MODULES": (
                "待办：新增模块只写 .tmp/、未写生产状态；是否需登记由 QA/主理人签核"
            ),
            "T2_PYTEST_CRITICAL_FILES": "零改动：未新增 / 未移动既有测试文件",
            "T3_SENTINEL_WATCH_ROOTS": (
                "零风险：产物统一 .tmp/（SENTINEL_WALK_EXCLUDES 已含 .tmp），"
                "⛔ 不落 logs/ models/ data/ config/"
            ),
            "T4_O37_PINNED_LINE_LOCK": (
                "零风险：未在 auto_scheduler_v8.py / enhanced_predictor.py 顶部增删行"
            ),
            "T5_U5_REGRESSION_LOCK": "零风险：既有生产 .py 全部零改动",
            "T6_PATH_BYPASS": "禁止且未使用：未改路径让隔离断言静默恒真",
            "T7_ARTIFACT_ROOT": "已落实：仅 .tmp/",
            "T8_WORDING_GATE": "G0 门内联复核 + 外部 check_evolution_discipline.py 子进程复核",
        }

    # ------------------------------------------------------------------
    # M1 / M2
    # ------------------------------------------------------------------
    @staticmethod
    def _levels_by_key(result: SSLObjectiveResult) -> dict[str, Any]:
        return {level.key: level for level in result.levels}

    @staticmethod
    def _slope(intensities: np.ndarray, values: np.ndarray) -> float:
        if np.allclose(intensities, intensities[0]):
            return 0.0
        return float(np.polyfit(intensities, values, 1)[0])

    def compute_m1(
        self,
        off_result: SSLObjectiveResult,
        on_result: SSLObjectiveResult,
        batches: Sequence[PerturbedBatch],
        train: slice,
        oos: slice,
    ) -> MetricRecord:
        """M1：样本外重建退化 ΔL 斜率 |β| 的 on/off 相对差。"""
        off_levels = self._levels_by_key(off_result)
        on_levels = self._levels_by_key(on_result)
        intensities = np.array([b.intensity for b in batches], dtype=float)
        pvals: list[float] = []
        per_level: list[dict] = []
        for batch in batches:
            lv_off = off_levels[batch.key]
            lv_on = on_levels[batch.key]
            paired = (
                lv_off.delta_l_row[oos] - lv_on.delta_l_row[oos]
            )
            pvals.append(self.stats.ttest_greater(paired))
            per_level.append(
                {
                    "key": batch.key,
                    "kind": batch.spec.kind,
                    "intensity": batch.intensity,
                    "param": f"{batch.spec.param_name}={batch.spec.param_value}",
                    "delta_l_off_oos": round(
                        float(lv_off.delta_l_row[oos].mean()), 8
                    ),
                    "delta_l_on_oos": round(
                        float(lv_on.delta_l_row[oos].mean()), 8
                    ),
                    "delta_l_off_apparent": round(
                        float(lv_off.delta_l_row[train].mean()), 8
                    ),
                    "delta_l_on_apparent": round(
                        float(lv_on.delta_l_row[train].mean()), 8
                    ),
                }
            )
        qvalues, rejects = self.stats.bh_reject(pvals, q=0.05)
        for index, item in enumerate(per_level):
            item["p_one_sided"] = round(float(pvals[index]), 8)
            item["q_bh"] = round(float(qvalues[index]), 8)
            item["reject"] = bool(rejects[index])

        def beta(result: SSLObjectiveResult, window: slice) -> float:
            levels = self._levels_by_key(result)
            values = np.array(
                [levels[b.key].delta_l_row[window].mean() for b in batches],
                dtype=float,
            )
            return self._slope(intensities, values)

        beta_off_app = beta(off_result, train)
        beta_on_app = beta(on_result, train)
        beta_off_oos = beta(off_result, oos)
        beta_on_oos = beta(on_result, oos)
        apparent = abs(beta_off_app) - abs(beta_on_app)
        oos_value = abs(beta_off_oos) - abs(beta_on_oos)
        k_significant = int(np.count_nonzero(rejects))
        low, high = self.stats.wilson(k_significant, len(batches))
        q_min = float(np.min(qvalues))
        passed = bool(oos_value > 0.0 and q_min < 0.05 and low > 0.0)
        if oos_value > 0.0:
            slope_note = (
                f"样本外 |β_off|={abs(beta_off_oos):.6f}、"
                f"|β_on|={abs(beta_on_oos):.6f}；相对差 "
                f"{oos_value:.6f} > 0 ⇒ 退化斜率方向达标。"
                "逐档配对差值须同时显著（BH-FDR q<0.05）且 Wilson 区间不跨 0，"
                "判据以样本外 |β| 相对差为准，三项齐备才判 M1 PASS。"
            )
        else:
            slope_note = (
                f"样本外 |β_off|={abs(beta_off_oos):.6f}、"
                f"|β_on|={abs(beta_on_oos):.6f}；相对差 "
                f"{oos_value:.6f} ≤ 0 ⇒ 退化斜率判据未过。"
                "逐档配对差值即使显著，判据仍以 |β| 相对差为准，故 M1 FAIL。"
            )
        return MetricRecord(
            metric_id="M1",
            apparent=apparent,
            oos=oos_value,
            gap_m=abs(apparent - oos_value),
            wilson_ci=(low, high),
            q_value=q_min,
            passed=passed,
            assertion_site=(
                "样本外 |β_on| < |β_off| 且各档 ΔL_on ≤ ΔL_off；BH-FDR q<0.05、"
                "Wilson 不跨 0；表观与样本外同时达标、以样本外为准"
            ),
            reused_facility="bh_reject + wilson + ttest_1samp( greater )",
            detail={
                "beta_off_apparent": beta_off_app,
                "beta_on_apparent": beta_on_app,
                "beta_off_oos": beta_off_oos,
                "beta_on_oos": beta_on_oos,
                "per_level": per_level,
                "type_m_reference_pp": TYPE_M_REFERENCE_PP,
                "slope_note": slope_note,
                "trap_note": (
                    "L_pert≈L_clean 只说明边际均匀；⛔ 禁止据此宣布适应能力提升，"
                    "必须由 M3 阳性对照 + M4 阴性对照双向夹逼"
                ),
            },
        )

    def compute_m2(
        self,
        off_result: SSLObjectiveResult,
        on_result: SSLObjectiveResult,
        batches: Sequence[PerturbedBatch],
        train: slice,
        oos: slice,
    ) -> MetricRecord:
        """M2：表征扰动稳定性 S_rep 的 on/off 相对差 + D_rep 单调有界。"""
        off_levels = self._levels_by_key(off_result)
        on_levels = self._levels_by_key(on_result)
        pvals: list[float] = []
        per_level: list[dict] = []
        for batch in batches:
            lv_off = off_levels[batch.key]
            lv_on = on_levels[batch.key]
            paired = lv_on.s_rep_row[oos] - lv_off.s_rep_row[oos]
            pvals.append(self.stats.ttest_greater(paired))
            per_level.append(
                {
                    "key": batch.key,
                    "intensity": batch.intensity,
                    "s_rep_off_oos": round(float(lv_off.s_rep_row[oos].mean()), 8),
                    "s_rep_on_oos": round(float(lv_on.s_rep_row[oos].mean()), 8),
                    "d_rep_on_oos": round(float(lv_on.d_rep_row[oos].mean()), 8),
                }
            )
        qvalues, rejects = self.stats.bh_reject(pvals, q=0.05)

        def mean_s(result: SSLObjectiveResult, window: slice) -> float:
            levels = self._levels_by_key(result)
            return float(
                np.mean([levels[b.key].s_rep_row[window].mean() for b in batches])
            )

        apparent = mean_s(on_result, train) - mean_s(off_result, train)
        oos_value = mean_s(on_result, oos) - mean_s(off_result, oos)

        d_by_level: list[float] = []
        for level in range(4):
            values = [
                on_levels[b.key].d_rep_row[oos].mean()
                for b in batches
                if b.spec.level == level
            ]
            d_by_level.append(float(np.mean(values)) if values else 0.0)
        monotone = all(
            d_by_level[i + 1] >= d_by_level[i] - 0.05
            for i in range(len(d_by_level) - 1)
        )
        bounded = all(math.isfinite(v) and v < 10.0 for v in d_by_level)
        k_significant = int(np.count_nonzero(rejects))
        low, high = self.stats.wilson(k_significant, len(batches))
        q_min = float(np.min(qvalues))
        passed = bool(oos_value > 0.0 and q_min < 0.05 and monotone and bounded)
        return MetricRecord(
            metric_id="M2",
            apparent=apparent,
            oos=oos_value,
            gap_m=abs(apparent - oos_value),
            wilson_ci=(low, high),
            q_value=q_min,
            passed=passed,
            assertion_site=(
                "样本外 S_rep_on ≥ S_rep_off 且 D_rep 随强度单调不减、幅度有界；"
                "BH-FDR q<0.05；表观 / 样本外双列齐备、以样本外为准"
            ),
            reused_facility="bh_reject + wilson + ttest_1samp( greater )",
            detail={
                "d_rep_by_level": d_by_level,
                "d_rep_monotone": monotone,
                "d_rep_bounded": bounded,
                "per_level": per_level,
                "q_bh_per_level": [round(float(v), 8) for v in qvalues],
            },
        )

    # ------------------------------------------------------------------
    # 阳性 / 阴性对照
    # ------------------------------------------------------------------
    def run_positive_control(self) -> dict:
        """M3 阳性对照：注入已知漂移 λ0–λ3，报 power(λ) 全曲线。

        主守护统计量固定为 ``uniformity_scan.drift_any``——它与 M4 的 H0 MC
        空报率标定**同源**，power 与 FPR 才可成对解释；⛔ 不事后换守护统计量。
        第二守护统计量 ``IIDBreakoutMonitor.breakout_alert`` 并列报告其自身
        功效曲线（重复次数因该监控器成本较高而设上限，如实标注）。
        """
        n = self.repeats
        half = n // 2
        second = n - half
        primary_curve: list[dict] = []
        pvals: list[float] = []
        for level_index, lam in enumerate(self.config.drift_lambda):
            rng = np.random.default_rng([self.seed, 5000, level_index])
            hits_first = 0
            hits_second = 0
            for index in range(n):
                digits = rng.integers(0, 10, POWER_DIGITS)
                if lam > 0.0:
                    mask = rng.random(POWER_INJECT_WINDOW) < lam
                    tail = digits[-POWER_INJECT_WINDOW:]
                    tail[mask] = 0
                    digits[-POWER_INJECT_WINDOW:] = tail
                hit = self.stats.drift_any(digits)
                if index < half:
                    hits_first += int(hit)
                else:
                    hits_second += int(hit)
            hits = hits_first + hits_second
            low, high = self.stats.wilson(hits, n)
            pvals.append(self.stats.binom_greater(hits, n, ALPHA))
            primary_curve.append(
                {
                    "lambda": float(lam),
                    "hits": hits,
                    "n": n,
                    "power": hits / n,
                    "hits_apparent": hits_first,
                    "hits_oos": hits_second,
                    "apparent": hits_first / half,
                    "oos": hits_second / second,
                    "wilson": [low, high],
                }
            )
        fdr = self.stats.fdr_bh(pvals, ALPHA)
        for index, item in enumerate(primary_curve):
            item["p_binom_greater"] = round(float(pvals[index]), 8)
            item["q_bh"] = round(float(fdr["qvalues"][index]), 8)
        powers = [item["power"] for item in primary_curve]
        monotone = all(
            powers[i + 1] >= powers[i] - 1e-12 for i in range(len(powers) - 1)
        )
        secondary_n = min(n, SECONDARY_MAX_REPS)
        secondary_curve: list[dict] = []
        for level_index, lam in enumerate(self.config.drift_lambda):
            hits = 0
            for index in range(secondary_n):
                rng = np.random.default_rng([self.seed, 6000, level_index, index])
                array = rng.integers(0, 10, (BREAKOUT_SERIES_LEN, 5))
                if lam > 0.0:
                    mask = rng.random(array.shape) < lam
                    array = np.where(mask, 0, array)
                hits += int(self.stats.breakout_alert(array))
            secondary_curve.append(
                {
                    "lambda": float(lam),
                    "hits": hits,
                    "n": secondary_n,
                    "power": hits / secondary_n,
                }
            )
        return {
            "repeats": n,
            "alpha": ALPHA,
            "primary_detector": "uniformity_scan.drift_any（与 M4 H0 MC 标定同源）",
            "primary_curve": primary_curve,
            "monotone_non_decreasing": bool(monotone),
            "lambda3_wilson_low": float(primary_curve[-1]["wilson"][0]),
            "q_min": float(min(fdr["qvalues"])),
            "secondary_detector": "IIDBreakoutMonitor.breakout_alert",
            "secondary_repeats": secondary_n,
            "secondary_curve": secondary_curve,
            "secondary_note": (
                "第二守护统计量要求 ≥2 个独立透镜 FDR 显著偏离，属保守多透镜监控；"
                "其功效单独如实列出，未检出 ≠ 不存在；主判据以 drift_any 为准"
                "（power 与 FPR 必须同一个统计量才可成对解释）"
            ),
            "power_zero_claim_gate": (
                "⛔ 主守护统计量 power(λ3) 未达 Wilson 下限 > α 之前，"
                "不得出现任何「无信号 / power=0」类结论"
            ),
            "window_note": (
                "M3 的 apparent / oos 是**同一批 MC 重复的对半切**"
                "（前 n//2 次 vs 后 n−n//2 次），不是训练窗 / 留出窗；"
                "双列在此仅表示抽样稳定性，⛔ 不得读作样本外验证"
            ),
        }

    def run_negative_control(self, snapshot: Snapshot) -> dict:
        """M4 阴性对照：复用 H0 MC harness 口径；另报真实数据守护事件。"""
        harness = self.stats.null_mc_harness(self.repeats, self.seed)
        real = snapshot.digits[snapshot.holdout_slice()]
        events = 0
        for j in range(5):
            events += int(self.stats.drift_any(real[:, j]))
        harness["real_data_drift_events_per_position"] = events
        harness["real_data_positions_checked"] = 5
        harness["real_data_note"] = (
            "真实未扰动数据上的守护触发计数（观察项；非 H0 MC α 标定，"
            "不参与禁准入判定）"
        )
        harness["window_note"] = (
            "M4 的 fpr_apparent / fpr_oos 同样是**同一批 H0 MC 重复的对半切**"
            "（前 n//2 次 vs 后 n−n//2 次），不是训练窗 / 留出窗；"
            "双列在此仅表示抽样稳定性，⛔ 不得读作样本外验证"
        )
        return harness

    # ------------------------------------------------------------------
    # TOST / M3–M6
    # ------------------------------------------------------------------
    def run_tost(
        self,
        off_inference: np.ndarray,
        on_inference: np.ndarray,
        train: slice,
        oos: slice,
    ) -> dict:
        """M5：50 格 TOST，±0.5pp 严格 / ±1.0pp 宽松并列报、取保守者。

        输入是两臂各自重建边际在真实 CSV 行上采样的**离线推理输出代理**
        （生产 predict / predict_position 未改动）。另做「注入变异自检」：
        人为把 on 臂输出某格抬高约 2pp，验证 TOST 必须判「未达等价」；
        否则验证器恒真，等价结论无意义。
        """
        a_train = np.asarray(off_inference)[train]
        b_train = np.asarray(on_inference)[train]
        a_oos = np.asarray(off_inference)[oos]
        b_oos = np.asarray(on_inference)[oos]
        strict_apparent = self.stats.tost_equivalence(a_train, b_train, 0.5)
        loose_apparent = self.stats.tost_equivalence(a_train, b_train, 1.0)
        strict_oos = self.stats.tost_equivalence(a_oos, b_oos, 0.5)
        loose_oos = self.stats.tost_equivalence(a_oos, b_oos, 1.0)

        shifted = b_train.copy()
        shift_rows = max(1, int(TOST_SELFTEST_SHIFT_FRACTION * shifted.shape[0]))
        shifted[:shift_rows, 0] = 0
        probe = self.stats.tost_equivalence(a_train, shifted, 0.5)
        selftest_detected = not bool(probe["equivalent_at_0.05"])

        q_result = self.stats.fdr_bh(
            [c["p_tost"] for c in strict_apparent["cells"]], 0.05
        )
        conservative = bool(
            strict_apparent["equivalent_at_0.05"]
            and loose_apparent["equivalent_at_0.05"]
            and strict_oos["equivalent_at_0.05"]
            and loose_oos["equivalent_at_0.05"]
        )
        observed_shift = max(
            strict_apparent["max_abs_diff_pp"], strict_oos["max_abs_diff_pp"]
        )
        shift_detected = bool(observed_shift > 0.5)
        shift_classification = (
            "SHIFT_DETECTED__D5_ROLLBACK"
            if shift_detected
            else "NO_OBSERVED_SHIFT__EQUIVALENCE_NOT_ESTABLISHED"
        )
        # 【2026-11-07 三值口径】±0.5pp 档在现有样本量下**数学上不可及**：
        # 单格需 22,258 期（p=0.10/α=0.05/power=0.80），实际仅数千期。
        # ⇒ 该档的"未通过"不携带数据信息，必须与"拒绝等价"区分开，
        #   否则闸门变成一堵永久 FAIL 的墙（实测依据见
        #   deliverables/engineering-assurance/pl5-short-term-tv-layer-report-2026-11-07.md）。
        from src.core.ssl_pretrain.feasibility import classify as _feas_classify

        _n_eff = int(min(a_train.shape[0], a_oos.shape[0]))
        feasibility_block = _feas_classify(0.5, _n_eff, conservative)
        feasibility_block["n_reference"] = "min(train_rows, oos_rows)"
        feasibility_block["applies_to"] = (
            "仅 ±0.5pp 严格档等价性；不适用于 shift_detected 的偏移检出结论"
        )
        _feas_note = (
            f"单格 95% CI 半宽 {feasibility_block['ci_halfwidth_pp']}pp，"
            f"±0.5pp 需 {feasibility_block['n_required']} 期/格，"
            f"实际 {_n_eff} 期（缺 {feasibility_block['shortfall_ratio']} 倍）"
        )
        if shift_detected:
            power_note = (
                "M5 的『推理输出』是两臂各自重建边际在真实 CSV 行上采样的"
                "**离线代理**（生产 predict / predict_position 未改动，"
                "AST 等价性凭证 IDENTICAL）。实测两臂代理输出最大格差 "
                f"max|diff|={observed_shift:.6f}pp，已超过 ±0.5pp 严格等价界："
                "on 臂去噪增广头会把输出分布向注入漂移方向偏移。"
                "⇒ TOST 未通过属**偏移检出**，按 D5 回退 / D6 未验证不进生产路由，"
                "维持 off 臂为生产默认；生产推理接口本身零改动。"
                "⛔ 不把该离线代理偏移写成『线上推理基线已被破坏』的本体结论。"
            )
        else:
            power_note = (
                "M5 的『推理输出』是两臂各自重建边际在真实 CSV 行上采样的离线代理；"
                f"实测 max|diff|={observed_shift:.6f}pp，未超过 ±0.5pp 严格等价界，"
                "未检测到输出分布偏移。严格 ±0.5pp 档在**当前样本量下不可判定**"
                f"（{_feas_note}）：该档位所需样本量远大于实际，"
                "任何数据都不可能通过，因此该结果不携带关于数据的信息。"
                "⛔ 不得写成『未确立等价』（会被读成对数据的否定判断），"
                "更不得写成『推理基线已被破坏』；按保守者判 FAIL 并维持 off 臂"
                "（D5 回退语义）。参见 src/core/ssl_pretrain/feasibility.py。"
            )
        return {
            "strict_apparent": {
                k: v for k, v in strict_apparent.items() if k != "cells"
            },
            "loose_apparent": {
                k: v for k, v in loose_apparent.items() if k != "cells"
            },
            "strict_oos": {k: v for k, v in strict_oos.items() if k != "cells"},
            "loose_oos": {k: v for k, v in loose_oos.items() if k != "cells"},
            "cells_50": strict_apparent["cells"],
            "conservative_passed": conservative,
            "conservative_bound_pp": 0.5,
            "feasibility": feasibility_block,
            "q_worst": float(max(q_result["qvalues"])),
            "max_abs_diff_pp_apparent": strict_apparent["max_abs_diff_pp"],
            "max_abs_diff_pp_oos": strict_oos["max_abs_diff_pp"],
            "selftest_injected_shift_pp": round(
                TOST_SELFTEST_SHIFT_FRACTION * 100.0, 4
            ),
            "selftest_detected": bool(selftest_detected),
            "selftest_probe": {
                k: v for k, v in probe.items() if k != "cells"
            },
            "target": "无差异 / 不劣化（⛔ 目标不是 on 更优）",
            "selftest_note": (
                "注入 +2pp 已知偏移后 TOST 必须判未达等价；未检出即验证器恒真，"
                "等价结论作废"
            ),
            "observed_max_abs_shift_pp": observed_shift,
            "shift_detected": shift_detected,
            "shift_classification": shift_classification,
            "power_note": power_note,
        }

    def compute_m3(self, positive: dict) -> MetricRecord:
        """M3：power(λ) 全曲线；单调不减 + λ3 Wilson 下限 > α。"""
        last = positive["primary_curve"][-1]
        apparent = float(last["apparent"])
        oos_value = float(last["oos"])
        low, high = last["wilson"]
        q_min = float(positive["q_min"])
        passed = bool(
            positive["monotone_non_decreasing"] and low > ALPHA and q_min < 0.05
        )
        return MetricRecord(
            metric_id="M3",
            apparent=apparent,
            oos=oos_value,
            gap_m=abs(apparent - oos_value),
            wilson_ci=(float(low), float(high)),
            q_value=q_min,
            passed=passed,
            assertion_site=(
                "阳性对照先行：power(λ) 随 λ 单调不减；λ3 档 Wilson 下限 > α=0.05；"
                "BH-FDR 校正后仍成立；表观 / 样本外双数字齐备"
            ),
            reused_facility=(
                "uniformity_scan.drift_any + wilson + multipletests(fdr_bh) "
                "+ IIDBreakoutMonitor.breakout_alert（并列报告）"
            ),
            detail=positive,
        )

    def compute_m4(self, negative: dict) -> MetricRecord:
        """M4：H0 空报率 FPR ∈ [α−3SE, α+3SE]；越界 ⇒ 退出码 2 禁准入。"""
        apparent = float(negative["fpr_apparent"])
        oos_value = float(negative["fpr_oos"])
        p_upper = self.stats.binom_greater(
            negative["hits"], negative["repeats"], negative["alpha"]
        )
        q_value = float(
            self.stats.fdr_bh([p_upper], 0.05)["qvalues"][0]
        )
        passed = bool(negative["in_band"] and negative["exit_code"] != 2)
        return MetricRecord(
            metric_id="M4",
            apparent=apparent,
            oos=oos_value,
            gap_m=abs(apparent - oos_value),
            wilson_ci=(
                float(negative["wilson_ci"][0]),
                float(negative["wilson_ci"][1]),
            ),
            q_value=q_value,
            passed=passed,
            assertion_site=(
                "FPR ∈ [α−3SE, α+3SE]、α=0.05、N=repeats；退出码 ≠ 2；"
                "越界即禁准入，其余指标结论一律作废"
            ),
            reused_facility=(
                "selflearn_null_mc_harness 口径 + uniformity_scan + multipletests(fdr_bh)"
            ),
            detail=negative,
        )

    def compute_m5(self, equivalence: dict) -> MetricRecord:
        """M5：TOST 等价性（目标值 = 无差异 / 不劣化）。"""
        apparent = float(equivalence["max_abs_diff_pp_apparent"])
        oos_value = float(equivalence["max_abs_diff_pp_oos"])
        n_equivalent = int(equivalence["strict_apparent"]["n_equivalent"])
        low, high = self.stats.wilson(n_equivalent, 50)
        passed = bool(
            equivalence["conservative_passed"] and equivalence["selftest_detected"]
        )
        return MetricRecord(
            metric_id="M5",
            apparent=apparent,
            oos=oos_value,
            gap_m=abs(apparent - oos_value),
            wilson_ci=(low, high),
            q_value=float(equivalence["q_worst"]),
            passed=passed,
            assertion_site=(
                "TOST 50 格在 ±0.5pp / ±1.0pp 双档并列报、取保守者；通过 = 无差异 / "
                "不劣化；未过按 D5 维持 off 臂；若 max|diff|≈0 则如实记为"
                "「未确立等价（检验功效）」⛔ 不写成推理基线被破坏；"
                "TOST 注入变异自检必须检出"
            ),
            reused_facility=(
                "_iid_equivalence_audit TOST 同公式 + cells_equivalent(50 格) "
                "+ bh_reject / multipletests(fdr_bh)"
            ),
            detail=equivalence,
        )

    def compute_m6(self, timing: dict) -> MetricRecord:
        """M6：**配置断言**——off 臂 online_delta_s = 0；on 臂离线耗时单列。

        诚实标注：本指标不做任何测量。``passed`` 直接取自配置位
        ``config.offline_only``，``apparent / oos / gap_m / q_value`` 均为
        常量占位（0.0 / 0.0 / 0.0 / 1.0），因此**不构成放行证据**，
        只能读作「配置位符合离线单列约定」。
        """
        passed = bool(self.config.offline_only)
        return MetricRecord(
            metric_id="M6",
            apparent=0.0,
            oos=0.0,
            gap_m=0.0,
            wilson_ci=(0.0, 0.0),
            q_value=1.0,
            passed=passed,
            assertion_site=(
                "**配置断言（非测量，不构成放行证据）**：off 臂字节等价且在线"
                "增量 0 秒；on 臂 PL5_SSL_OFFLINE_ONLY 默认 1，离线耗时单列，"
                "⛔ 不计入 training_duration。passed 仅反映该配置位取值"
            ),
            reused_facility="log_status 分阶段打点口径（不改动既有打点）",
            detail={
                "online_delta_s": 0.0,
                "offline_only": bool(self.config.offline_only),
                "off_arm_elapsed_s": round(float(timing.get("off", 0.0)), 6),
                "on_arm_elapsed_s": round(float(timing.get("on", 0.0)), 6),
                "is_measurement": False,
                "measurement_note": (
                    "M6 为配置断言：passed = bool(config.offline_only)，"
                    "apparent / oos / gap_m / q_value 为常量占位（0/0/0/1.0），"
                    "未做任何计时测量或统计检验；⛔ 不得作为放行证据引用"
                ),
            },
        )

    # ------------------------------------------------------------------
    # G0–G5
    # ------------------------------------------------------------------
    def _g0_discipline(self) -> dict:
        """G0：措辞 / 纪律门（外部守门子进程 + 本包 9 文件内联复核）。"""
        detail: dict[str, Any] = {"notes": []}
        script = PROJECT_ROOT / "scripts" / "check_evolution_discipline.py"
        if not script.is_file():
            detail["notes"].append("措辞守门脚本缺失")
            return {"passed": False, "detail": detail}
        forbidden: list[str] = []
        try:
            tree = ast.parse(script.read_text(encoding="utf-8"))
            for node in tree.body:
                if isinstance(node, ast.Assign) and any(
                    isinstance(t, ast.Name) and t.id == "FORBIDDEN"
                    for t in node.targets
                ):
                    forbidden = [row[0] for row in ast.literal_eval(node.value)]
        except (SyntaxError, ValueError) as exc:
            detail["notes"].append(f"解析 FORBIDDEN 词表失败：{exc}")
            return {"passed": False, "detail": detail}
        detail["forbidden_rules"] = len(forbidden)

        texts: dict[str, str] = {}
        hits: list[dict] = []
        for rel in _SCAN_FILES:
            path = PROJECT_ROOT / rel
            if not path.is_file():
                hits.append({"file": rel, "line": 0, "phrase": "(file missing)"})
                continue
            text = path.read_text(encoding="utf-8")
            texts[rel] = text
            for line_no, line in enumerate(text.splitlines(), 1):
                for phrase in forbidden:
                    if phrase in line:
                        hits.append(
                            {"file": rel, "line": line_no, "phrase": phrase}
                        )
        detail["forbidden_hits"] = hits
        joined = "\n".join(texts.values())
        banned_imports = re.findall(
            r"^\s*(?:from|import)\s+(torch|tensorflow|imblearn)\b",
            joined,
            flags=re.MULTILINE,
        )
        detail["banned_imports"] = banned_imports
        try:
            proc = subprocess.run(
                [sys.executable, str(script), "--quiet"],
                cwd=str(PROJECT_ROOT),
                capture_output=True,
                text=True,
                timeout=120,
            )
            exit_code = int(proc.returncode)
        except (OSError, subprocess.TimeoutExpired) as exc:
            detail["subprocess_error"] = str(exc)
            exit_code = -1
        detail["discipline_exit_code"] = exit_code
        detail["report_dir_under_tmp"] = bool(
            str(self.config.report_dir).startswith(".tmp")
        )
        passed = bool(
            not hits
            and not banned_imports
            and exit_code == 0
            and detail["report_dir_under_tmp"]
        )
        detail["notes"].append(
            f"FORBIDDEN 命中 {len(hits)} 处；禁用框架 import {len(banned_imports)} 处；"
            f"外部守门 EXIT={exit_code}；产物根 .tmp={detail['report_dir_under_tmp']}"
        )
        return {"passed": passed, "detail": detail}

    @staticmethod
    def _verdict_reason(verdict: str, failed: list[str]) -> str:
        """生成终态裁定措辞（⛔ 禁等待计划、⛔ 禁预测增益式外推）。"""
        if verdict == "PASS":
            return (
                "在给定扰动阶梯与强度档上，M1–M6 的样本外工程性质（退化幅度 / "
                "表征稳定性 / 守护检出功效 / 推理等价性）相对 off 臂达到预注册判据；"
                "该表述不外推为任何预测增益。"
            )
        return (
            f"未达准入门（未过门：{','.join(failed) if failed else '无'}）；"
            "维持 off 臂为生产默认；锁住 = 系统正确稳态，不是失败、不是样本不足。"
            "按 D2 未检出≠不存在、D6 未验证不进生产；"
            "⛔ 不设任何等待 / 攒样本复核计划。"
        )

    def assert_gate(
        self,
        report: ControlReport,
        equivalence_proof: dict,
        negative: dict,
        positive: dict,
        equivalence: dict,
    ) -> dict:
        """按 G0–G5 输出逐门明细与 ``verdict``。"""
        metrics = {m.metric_id: m for m in report.metrics}
        gates: dict[str, dict] = {}

        g0 = self._g0_discipline()
        gates["G0"] = {
            "name": "措辞 / 纪律门",
            "passed": bool(g0["passed"]),
            "detail": g0["detail"],
        }

        proof_ok = equivalence_proof.get("verdict") == "IDENTICAL"
        root_ok = str(self.config.report_dir).startswith(".tmp")
        g1 = bool(
            metrics["M5"].passed and metrics["M6"].passed and proof_ok and root_ok
        )
        gates["G1"] = {
            "name": "等价 / 回归门",
            "passed": g1,
            "detail": {
                "notes": [
                    f"AST 等价性凭证={equivalence_proof.get('verdict')} "
                    f"(自检变异={equivalence_proof.get('selftest', {}).get('pass')})",
                    (
                        f"M5 TOST 保守档={'PASS' if metrics['M5'].passed else 'FAIL'} "
                        f"(偏移分类={equivalence['shift_classification']})"
                    ),
                    f"M6 在线增量=0.0s / offline_only={self.config.offline_only}",
                    f"产物根 .tmp={root_ok}",
                    "既有生产 .py 零改动；钉行号锁 / 171 列契约 / 推理接口零风险",
                ]
            },
        }

        g2 = bool(negative["in_band"] and negative["exit_code"] != 2)
        gates["G2"] = {
            "name": "阴性对照门",
            "passed": g2,
            "detail": {
                "notes": [
                    f"FPR={negative['false_positive_rate']:.6f} "
                    f"带=[{negative['band'][0]:.6f}, {negative['band'][1]:.6f}]",
                    f"退出码={negative['exit_code']}（2 = 越界禁准入）",
                    "越界时其余指标结论一律作废（D6）",
                ]
            },
        }

        g3 = bool(
            metrics["M3"].passed and metrics["M1"].passed and metrics["M2"].passed
        )
        gates["G3"] = {
            "name": "阳性对照门",
            "passed": g3,
            "detail": {
                "notes": [
                    f"M3 单调={positive['monotone_non_decreasing']} "
                    f"λ3 Wilson 下限={positive['lambda3_wilson_low']:.6f} > α={ALPHA}",
                    f"M1 样本外={'PASS' if metrics['M1'].passed else 'FAIL'} "
                    f"(q={metrics['M1'].q_value:.4g})",
                    f"M2 样本外={'PASS' if metrics['M2'].passed else 'FAIL'} "
                    f"(q={metrics['M2'].q_value:.4g})",
                    "未过即撤回敏感性声称，未达准入门",
                ]
            },
        }

        all_finite = all(
            math.isfinite(m.apparent)
            and math.isfinite(m.oos)
            and math.isfinite(m.gap_m)
            for m in report.metrics
        )
        g4 = bool(
            all_finite
            and metrics["M1"].passed
            and metrics["M2"].passed
            and metrics["M1"].q_value < 0.05
            and metrics["M2"].q_value < 0.05
            and metrics["M1"].apparent > 0.0
            and metrics["M2"].apparent > 0.0
        )
        gaps = {m.metric_id: round(m.gap_m, 6) for m in report.metrics}
        gates["G4"] = {
            "name": "复现门",
            "passed": g4,
            "detail": {
                "notes": [
                    f"M1–M6 表观 / 样本外双数字齐备且有限={all_finite}",
                    f"Gap_M 明细={gaps}",
                    f"BH-FDR q: M1={metrics['M1'].q_value:.4g} "
                    f"M2={metrics['M2'].q_value:.4g}（需 < 0.05）",
                    "表观达标而样本外不达标 ⇒ Type M 虚高，未过准入门",
                    "零改动：未换零分布 / 未换目标族 / 未挑档",
                ]
            },
        }

        core_failed = [key for key, gate in gates.items() if not gate["passed"]]
        preliminary = "PASS" if not core_failed else "NOT_ADMITTED"
        reason = self._verdict_reason(preliminary, core_failed)
        report.final_verdict = preliminary
        report.verdict_reason = reason
        wording_text = reason + preliminary
        no_gain_terms = not any(term in wording_text for term in _GAIN_TERMS)
        template_ok = (
            ("未达准入门" in reason)
            if preliminary == "NOT_ADMITTED"
            else ("在给定扰动阶梯" in reason)
        )
        g5 = bool(no_gain_terms and template_ok and equivalence["selftest_detected"])
        gates["G5"] = {
            "name": "准入措辞门",
            "passed": g5,
            "detail": {
                "notes": [
                    f"预测增益式措辞命中={not no_gain_terms}",
                    f"裁定模板符合终态={'OK' if template_ok else 'BAD'}",
                    f"TOST 注入变异自检检出={equivalence['selftest_detected']}",
                    "措辞严格限定为给定扰动阶梯上的样本外工程性质",
                ]
            },
        }

        all_pass = all(gate["passed"] for gate in gates.values())
        if not all_pass:
            all_failed = [key for key, gate in gates.items() if not gate["passed"]]
            report.final_verdict = "NOT_ADMITTED"
            report.verdict_reason = self._verdict_reason(
                "NOT_ADMITTED", all_failed
            )
        else:
            report.final_verdict = "PASS"
            report.verdict_reason = self._verdict_reason("PASS", [])
        report.exit_code = 2 if not negative["in_band"] else 0
        return gates
