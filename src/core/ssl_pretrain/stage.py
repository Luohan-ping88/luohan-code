# -*- coding: utf-8 -*-
"""可选离线阶段编排（默认路径 A：独立离线，⛔ 不进 ``task_train`` 主链）。

关闭语义：``not cfg.is_active()`` 时**立即返回**
``StageResult(active=False, online_delta_s=0.0, ...)``，
⛔ 不读数据、⛔ 不 import 任何重模块、⛔ 不改既有生产 .py，
训练链语句序列逐字节等价，在线增量恒 0 秒。

任何失败显式抛 :class:`SSLStageError`（或子类 ``SSLContractViolation``），
⛔ 禁止裸 except 吞掉、禁止静默成功。
"""
from __future__ import annotations

import importlib.util
import logging
import time
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType
from typing import Any

from .config import (
    PROJECT_ROOT,
    SSLConfig,
    SSLContractViolation,
    SSLStageError,
    resolve_config,
)

__all__ = ["SSLPretrainStage", "StageResult", "run_ssl_pretrain_stage"]

# 与 data.DEFAULT_CSV 同值；此处不 import data，避免 off 臂顶层加载 pandas。
DEFAULT_CSV = "data/processed/pl5_processed.csv"

# .tmp/ 报告目录的产物文件名白名单（硬编码清单；新增落盘文件必须登记于此）。
REPORT_FILE_WHITELIST = (
    "control_report.json",
    "control_report.txt",
    "equivalence_proof.json",
    "ssl_representation.json",
)
ARTIFACT_FILENAME = "ssl_representation.json"

_LOGGER = logging.getLogger("PL5.src.core.ssl_pretrain.stage")


@dataclass
class StageResult:
    """阶段运行结果。

    Attributes:
        active: 总开关是否启用；False 表示零成本 off 臂。
        elapsed_offline_s: 离线阶段总耗时（秒）。
        online_delta_s: 在线 ``training_duration`` 增量，恒 0.0（独立离线）。
        report_path: 对照报告路径（仅 ``.tmp/``）。
        verdict: ``PASS`` / ``NOT_ADMITTED``。
        exit_code: 0=完成（含 NOT_ADMITTED）；2=阴性对照 FPR 越界禁准入；3=契约违规。
        arm: 报告主臂标识。
        message: 裁定理由 / 关闭说明。
        control_report: 完整 :class:`ControlReport`（off 臂为 None）。
    """

    active: bool
    elapsed_offline_s: float
    online_delta_s: float
    report_path: str
    verdict: str
    exit_code: int
    arm: str
    message: str
    control_report: Any = None

    def to_dict(self) -> dict:
        """JSON 友好摘要。"""
        return {
            "active": bool(self.active),
            "elapsed_offline_s": round(float(self.elapsed_offline_s), 6),
            "online_delta_s": round(float(self.online_delta_s), 6),
            "report_path": self.report_path,
            "verdict": self.verdict,
            "exit_code": int(self.exit_code),
            "arm": self.arm,
            "message": self.message,
            "has_control_report": self.control_report is not None,
        }


def _load_verifier() -> ModuleType:
    """显式加载 ``scripts/verify_ssl_equivalence.py``（缺文件即抛错）。"""
    path = PROJECT_ROOT / "scripts" / "verify_ssl_equivalence.py"
    if not path.is_file():
        raise SSLStageError(
            f"等价性凭证脚本缺失：{path}；⛔ 禁止无凭证放行 G1"
        )
    try:
        spec = importlib.util.spec_from_file_location(
            "_pl5_verify_ssl_equivalence", path
        )
        if spec is None or spec.loader is None:
            raise ImportError("spec_from_file_location 返回空 spec/loader")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    except Exception as exc:
        raise SSLStageError(
            f"加载等价性凭证脚本失败：{path}（{type(exc).__name__}: {exc}）"
        ) from exc
    if not hasattr(module, "build_equivalence_proof"):
        raise SSLStageError(
            "等价性凭证脚本缺少 build_equivalence_proof；⛔ 禁止静默降级"
        )
    return module


def _generate_equivalence_proof(report_root: Path) -> dict:
    """生成 off 臂 AST 等价性凭证（含自检变异注入），产物只落 ``.tmp/``。"""
    verifier = _load_verifier()
    proof = verifier.build_equivalence_proof(report_root)
    if not isinstance(proof, dict) or "verdict" not in proof:
        raise SSLStageError("等价性凭证返回结构非法；⛔ 禁止静默降级")
    return proof


def _assert_tmp_root(report_root: Path) -> None:
    """写盘前二次校验目录白名单。"""
    resolved = Path(report_root).resolve()
    tmp_root = (PROJECT_ROOT / ".tmp").resolve()
    if not resolved.is_relative_to(tmp_root):
        raise SSLContractViolation(
            f"报告目录越出 .tmp 白名单：{resolved}；⛔ 不写 logs/ models/ data/ config/"
        )


def _run_active(config: SSLConfig, csv_path: str) -> StageResult:
    """启用臂的完整离线流程（重模块仅在此函数内 import）。

    日志静默只作用于本次调用的受控作用域：进入前记录
    ``logging.root.manager.disable`` 的当前值，``finally`` 中原样复原。
    ⛔ 禁止裸调用 ``logging.disable`` 后不复原——那会把**同进程此后所有
    INFO 永久静默**（实测 ``manager.disable`` 由 0 变 20 且不再回退）。
    """
    started = time.perf_counter()
    previous_disable = logging.root.manager.disable
    # 既有守护监控会在 INFO 级打印逐透镜日志；离线报告只需量化表。
    logging.disable(logging.INFO)
    try:
        from .artifact_export import build_representation_artifact, save_artifact
        from .data import PerturbationBuilder, load_snapshot
        from .evaluate import SSLEvaluator
        from .objective import (
            F1MaskedDenoiseObjective,
            RandomProjectionBaseline,
            make_mask,
        )
        from .stats import StatAdapter

        report_root = config.report_root()
        _assert_tmp_root(report_root)
        report_root.mkdir(parents=True, exist_ok=True)

        # G1 凭证先行：证明既有生产 .py 零改动。
        equivalence_proof = _generate_equivalence_proof(report_root)

        snapshot = load_snapshot(csv_path)
        builder = PerturbationBuilder(
            clean=snapshot.digits,
            gap_indices=snapshot.gap_indices,
            seed=config.seed,
            drift_lambda=config.drift_lambda,
            profile=config.perturb_profile,
        )
        batches = builder.build()
        mask = make_mask(snapshot.digits, config.seed)
        fit_rows = snapshot.split_index

        # A/B 两臂：同窗、同数据、同种子、同一退化序列、同一掩码。
        off_objective = RandomProjectionBaseline(seed=config.seed)
        on_objective = F1MaskedDenoiseObjective(seed=config.seed)
        t0 = time.perf_counter()
        off_result = off_objective.fit_transform(
            snapshot.digits, batches, config.seed, fit_rows=fit_rows, mask=mask
        )
        off_elapsed = time.perf_counter() - t0
        t1 = time.perf_counter()
        on_result = on_objective.fit_transform(
            snapshot.digits, batches, config.seed, fit_rows=fit_rows, mask=mask
        )
        on_elapsed = time.perf_counter() - t1

        # M5 的「推理输出」= 两臂各自重建边际在真实 CSV 行上采样的离线代理。
        # 生产 predict / predict_position 未被改动（AST 等价性凭证另证）；
        # 该代理只用于检验「若把离线头接入推理路径」是否会造成输出分布偏移。
        off_inference = off_objective.simulate_output(snapshot.digits, config.seed)
        on_inference = on_objective.simulate_output(snapshot.digits, config.seed)

        stats = StatAdapter()
        evaluator = SSLEvaluator(
            config=config,
            stats=stats,
            repeats=config.repeats,
            seed=config.seed,
            report_root=report_root,
        )
        report = evaluator.evaluate(
            snapshot=snapshot,
            batches=batches,
            off_result=off_result,
            on_result=on_result,
            off_inference=off_inference,
            on_inference=on_inference,
            equivalence_proof=equivalence_proof,
            timing={"off": off_elapsed, "on": on_elapsed},
        )
        elapsed = time.perf_counter() - started
        report.elapsed_offline_s = elapsed
        report.online_delta_s = 0.0

        report_path = report.write(report_root / "control_report.json")
        (report_root / "control_report.txt").write_text(
            report.render_text(), encoding="utf-8"
        )

        # v1 迁移层接线（影子对照产物，只落 .tmp/ 白名单目录）：
        # 把 on 臂表征初始化限定物 + 位置边际先验持久化为 ssl_representation.json，
        # 供 scripts/ssl_prior_shadow.py 做「SSL 先验 vs 生产融合分布」影子对照。
        # ⛔ 失败非阻断（warning 留痕，不影响对照报告 / final_verdict / 退出码）；
        #   不改 NOT_ADMITTED 判定逻辑；晋升路径预注册见 migration.py docstring。
        try:
            artifact = build_representation_artifact(
                on_result=on_result,
                config=config,
                snapshot_sha256=str(report.snapshot_sha256),
            )
            save_artifact(artifact, report_root / ARTIFACT_FILENAME)
        except Exception as exc:  # 持久化失败绝不阻断主对照流程
            _LOGGER.warning(
                "[stage] %s 落盘失败（非阻断，影子对照产物缺失）: %r",
                ARTIFACT_FILENAME,
                exc,
            )

        return StageResult(
            active=True,
            elapsed_offline_s=elapsed,
            online_delta_s=0.0,
            report_path=str(report_path),
            verdict=report.final_verdict,
            exit_code=int(report.exit_code),
            arm=config.ab_arm,
            message=report.verdict_reason,
            control_report=report,
        )
    finally:
        logging.disable(previous_disable)


class SSLPretrainStage:
    """离线阶段编排对象（模块级函数 ``run_ssl_pretrain_stage`` 为其入口）。"""

    def __init__(self, config: SSLConfig, csv_path: str = DEFAULT_CSV) -> None:
        self.config = config
        self.csv_path = csv_path

    def run(self) -> StageResult:
        """执行阶段；关闭时零成本返回。"""
        return run_ssl_pretrain_stage(self.config, self.csv_path)


def run_ssl_pretrain_stage(
    cfg: SSLConfig | None = None, csv_path: str = DEFAULT_CSV
) -> StageResult:
    """模块级入口：resolve config → 关闭即零成本返回 → 启用则跑完整 A/B 对照。

    Args:
        cfg: 已解析配置；``None`` 时从 ``os.environ`` 解析。
        csv_path: 只读 CSV 快照路径。

    Returns:
        StageResult: 含 ``active / elapsed_offline_s / online_delta_s /
        report_path / verdict``。

    Raises:
        SSLContractViolation: 配置 / 目录 / 契约违规（CLI 退出码 3）。
        SSLStageError: 任何其它阶段失败（显式抛出并保留 cause，⛔ 不吞）。
    """
    config = cfg if cfg is not None else resolve_config()
    if not config.is_active():
        return StageResult(
            active=False,
            elapsed_offline_s=0.0,
            online_delta_s=0.0,
            report_path="",
            verdict="NOT_ADMITTED",
            exit_code=0,
            arm=config.ab_arm,
            message=(
                "总开关 PL5_SSL_PRETRAIN 关闭：未读数据、未 import 重模块、"
                "未执行任何新分支；在线增量 0 秒（训练链逐字节等价）。"
                "本次不产出对照报告。"
            ),
        )
    try:
        return _run_active(config, csv_path)
    except SSLContractViolation:
        raise
    except SSLStageError:
        raise
    except Exception as exc:
        raise SSLStageError(
            f"离线阶段执行失败：{type(exc).__name__}: {exc}"
        ) from exc
