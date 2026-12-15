"""数学理论阶段任务（日循环第 0 步，非阻断）。

定位
----
在 data_fetch / 训练 / 预测之前，先用 1–2 小时（可配）做数学研究，产出可复核证据链
与有界输入（``models/math_theory_directive.json``）。**任何失败都不阻断日循环**：

* 超时 → ``status=timeout``，knobs 清空（消费端行为零变化）；
* 异常 → ``status=degraded``，本任务仍返回 True；
* 历史数据不足 → ``status=degraded``，同上。

调度器侧 ``run_full_pipeline`` 的 DEP-GATE 只按「上游失败」阻断，本任务恒返回 True
且其不在下游任务的依赖列表中，因此不会污染训练 / 预测的可执行性。
"""

from __future__ import annotations

from src.core.utils.logger import get_logger
from src.core.utils.time_utils import now_utc8

logger = get_logger(__name__)


def run_math_theory(self) -> bool:
    """执行数学理论阶段（薄壳：配置解析 + 记账 + 调用 lab）。"""
    logger.info("=" * 80)
    logger.info("【任务0】数学理论阶段（假设 → 证明/反例 → 实验 → 证据链 → 有界输入）")
    logger.info("=" * 80)
    self.log_status("数学理论", "开始执行", 0)

    task_name = "math_theory"
    t0 = now_utc8()
    if self.workflow_enabled and self.orchestrator:
        self.orchestrator.start_task(task_name)

    raw_cfg = {}
    try:
        raw_cfg = (self.config or {}).get("math_theory_phase") or {}
    except Exception as exc:  # 配置读取异常也不阻断
        logger.warning("[数学理论] 配置读取失败，按默认参数执行: %r", exc)

    session: dict = {}
    error: Exception | None = None
    try:
        from src.core.research.math_theory_lab import run_phase

        session = run_phase(raw_cfg, now=now_utc8(), logger_=logger) or {}
        summary = session.get("summary") or {}
        logger.info(
            "[数学理论] 完成: status=%s 用时=%.1fs 命题=%s 结论分布=%s 收口原因=%s",
            session.get("status"),
            float(session.get("elapsed_sec") or 0.0),
            summary.get("n_claims"),
            summary.get("by_status"),
            session.get("stop_reason"),
        )
        knobs = session.get("knobs") or {}
        if knobs:
            logger.info("[数学理论] 本轮可复核输入(仅白名单有界键): %s", knobs)
        else:
            logger.info("[数学理论] 本轮无可用输入（降级/证据不足）⇒ 训练与预测保持既有行为")
        paths = session.get("paths") or {}
        if paths:
            logger.info("[数学理论] 产物: session=%s directive=%s", paths.get("session"), paths.get("directive"))
    except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
        error = exc
        logger.exception("[数学理论] 阶段异常已隔离（不阻断日循环）: %s", exc)

    if self.workflow_enabled and self.orchestrator:
        if error is None:
            self.orchestrator.complete_task(
                task_name,
                {
                    "status": session.get("status"),
                    "n_claims": (session.get("summary") or {}).get("n_claims"),
                    "stop_reason": session.get("stop_reason"),
                    "elapsed_sec": session.get("elapsed_sec"),
                    "duration_sec": round((now_utc8() - t0).total_seconds(), 1),
                },
            )
        else:
            self.orchestrator.fail_task(task_name, f"数学理论阶段异常(非阻断): {error}")

    try:
        self.current_status["last_math_theory"] = now_utc8().isoformat()
        self.current_status["last_math_theory_status"] = session.get("status") or "degraded"
        self.save_current_status()
    except Exception as exc:  # 状态记账失败不影响主链
        logger.warning("[数学理论] 状态记账失败(非阻断): %r", exc)

    self.log_status("数学理论", "完成", 1)
    return True
