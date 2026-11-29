"""过程治理接线（2026-09-22）：把过程监控结论变成自进化**真实消费**的治理决策。

为什么需要本模块
----------------
前两轮交付（过程监控子系统、非劣效判据）都停在「能算、能出报告」，但**没有
进入生产调用链** —— 客户指出「必须落地并被消费，否则这些升级就没有实际意义」。
本模块即那根线：把 `results/process_monitor_*.json` 的结论接进自进化的
`auto_apply_suggestions` 前置门，并让 `noninferiority_gate` 在真实链路上被每周期调用。

消费链路（本期最小闭环）
------------------------
```
results/process_monitor_*.json ──只读──> evaluate()
                                            ├─ 判定当前是否处于漂移窗口
                                            ├─ R1/R2/R3 治理卡走非劣效门裁决（noninferiority_gate）
                                            ├─ 写 logs/process_governance_decisions.jsonl（影子证据）
                                            └─ auto_apply 前置门
                                                 mode="shadow"  -> 只留痕，不拦截（默认）
                                                 mode="enforce" -> 漂移窗口内冻结 auto_apply
```

稳定性设计（稳中求进，三条硬约束）
----------------------------------
1. **fail-open**：任何异常（文件缺失 / 解析失败 / 依赖不可用 / 配置损坏）一律返回
   ``blocked=False``。本模块**永不阻断**既有 auto_apply 主链——宁可漏治，不可误停。
2. **默认 shadow**：配置缺失或 ``enabled=false`` 时 ``mode="shadow"`` —— 决策
   **真实计算并留痕**，但不改变任何生产行为。判定权需客户显式置 ``mode="enforce"``
   才开启，且对齐 P-5 / recency_ab_gate 的「影子 + 显式 promote」纪律。
3. **只读、不重算**：不触发 process_monitor 重算（重算由 CLI 在主链之外负责）。
   读不到 JSON 即视为「无过程证据」→ 不冻结（fail-open 的自然结果）。

诚实报告：影子期内的治理卡裁决一律 ``insufficient_sample`` / ``BELOW_GATE``
（无 30 期配对数据），**绝不伪造配对样本**。台账的作用就是累积这 30 期证据。
"""
from __future__ import annotations

import json
import logging  # noqa: F401  # O-32 保留历史导入
import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from src.core.utils.logger import get_logger  # O-32 补全：统一 PL5 命名空间

logger = get_logger(__name__)

GOVERNANCE_CONFIG_KEY = "process_governance"
MODE_SHADOW = "shadow"
MODE_ENFORCE = "enforce"
DEFAULT_MODE = MODE_SHADOW

_CONFIG_PATH = Path(__file__).resolve().parents[3] / "config" / "scheduler_config_v8.json"
_RESULTS_DIR = Path(__file__).resolve().parents[3] / "results"
_LEDGER_PATH = Path(__file__).resolve().parents[3] / "logs" / "process_governance_decisions.jsonl"


@dataclass
class GovernanceConfig:
    """过程治理开关配置。"""

    enabled: bool = True      # 总开关：False -> 完全不介入（连影子留痕也不写）
    mode: str = DEFAULT_MODE  # shadow（只留痕）/ enforce（漂移窗口内冻结 auto_apply）
    raw: dict = field(default_factory=dict)


@dataclass
class GovernanceDecision:
    """一次治理决策的完整留痕（可序列化）。"""

    blocked: bool = False             # True = 本周期应冻结 auto_apply
    mode: str = DEFAULT_MODE          # 生效模式
    in_drift_window: bool = False     # 当前是否处于漂移窗口
    process_status: str = "unknown"   # 过程监控总体状态
    triggered_scales: list = field(default_factory=list)  # 触发的判定族尺度
    period_ranges: list = field(default_factory=list)     # 漂移期号区间（若可得）
    rules: list = field(default_factory=list)             # R1/R2/R3 卡及其非劣效门裁决
    reason: str = ""                  # 人类可读结论
    source_report: str = ""           # 依据的 process_monitor 报告路径
    degraded: bool = False            # True = 发生过降级（fail-open），决策不可信
    degrade_reason: str = ""

    def to_dict(self) -> dict:
        return {
            "blocked": self.blocked,
            "mode": self.mode,
            "in_drift_window": self.in_drift_window,
            "process_status": self.process_status,
            "triggered_scales": list(self.triggered_scales),
            "period_ranges": list(self.period_ranges),
            "rules": list(self.rules),
            "reason": self.reason,
            "source_report": self.source_report,
            "degraded": self.degraded,
            "degrade_reason": self.degrade_reason,
        }


def load_governance_config(config_path: Any | None = None) -> GovernanceConfig:
    """读取 ``process_governance`` 配置节；读取失败回退 ``enabled=True / mode=shadow``。

    回退到「影子」而非「关闭」：即便配置损坏，影子留痕仍应继续累积证据。
    """
    path = Path(config_path) if config_path else _CONFIG_PATH
    raw: dict[str, Any] = {}
    enabled = True
    mode = DEFAULT_MODE
    try:
        if path.exists():
            data = json.loads(path.read_text(encoding="utf-8"))
            raw = data.get(GOVERNANCE_CONFIG_KEY, {}) or {}
            enabled = bool(raw.get("enabled", True))
            mode = str(raw.get("mode", DEFAULT_MODE) or DEFAULT_MODE).strip().lower()
            if mode not in (MODE_SHADOW, MODE_ENFORCE):
                logger.warning(
                    "[process_governance] 非法 mode=%r，回退 %s（判定权只由显式配置开启）",
                    mode, MODE_SHADOW,
                )
                mode = MODE_SHADOW
    except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
        logger.warning("[process_governance] 配置读取失败(回退 shadow): %s", exc)
    return GovernanceConfig(enabled=enabled, mode=mode, raw=raw)


def load_latest_process_monitor(results_dir: Any | None = None) -> tuple[dict | None, str]:
    """只读最新的**主链**过程监控产物 ``results/process_monitor_YYYYMMDD.json``。

    **排除** CLI 人工报告 ``process_monitor_report_<date>.json``（不同前缀、无期号字段、
    口径非主链）。其余 ``process_monitor_*.json`` 仍照旧参与候选：M0-A 守卫要求
    「脏文件名也读出来、再按过期保守处理」（见 ``_evidence_staleness``）。
    缺失返回 ``(None, "")``。
    """
    try:
        base = Path(results_dir) if results_dir else _RESULTS_DIR
        if not base.exists():
            return None, ""
        # 【2026-10-25 · 审计 A1 补完（第二处）】排除 CLI 人工报告
        # process_monitor_report_<date>.json：glob 的 * 会命中它，而 sorted() 为字典序
        # （'r' > '2'）⇒ cands[-1] 恒选中它，把无期号字段的人工报告当成「最新过程监控」
        # 证据（进而被 _evidence_staleness 判 STALE_EVIDENCE，治理链静默降级）。
        # 刻意**只排前缀、不做 \d{8} 白名单**：白名单会让"脏文件名"直接不可见，
        # 破坏 M0-A「脏名仍读取并按过期保守处理」的既有语义（由
        # test_dirty_filename_treated_stale_without_raise 守护）。
        cands = sorted(
            p for p in base.glob("process_monitor_*.json")
            if not p.stem.startswith("process_monitor_report_")
        )
        if not cands:
            return None, ""
        p = cands[-1]
        data = json.loads(p.read_text(encoding="utf-8"))
        return (data if isinstance(data, dict) else None), str(p)
    except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
        logger.warning("[process_governance] 读取过程监控报告失败(视为无证据): %s", exc)
        return None, ""


def drift_windows(monitor: dict) -> list[str]:
    """抽取漂移期号区间（来自 KL 段超阈明细 + 判定族触发尺度）。"""
    ranges: list[str] = []
    kl = monitor.get("uniformity_kl") or {}
    for pos in ("wan", "qian", "bai", "shi", "ge"):
        cell = kl.get(pos) or {}
        for r in (cell.get("over_p99_ranges") or [])[:5]:
            try:
                ranges.append("%s:%d~%d" % (pos, r["start_period"], r["end_period"]))
            except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
                logger.debug("[process_governance] 期号区间解析跳过: %s", exc)
    return ranges


def _triggered_decision_scales(monitor: dict) -> list[int]:
    """判定族（参与 process_status 的尺度）中 verdict != ok 的尺度。"""
    scan = monitor.get("local_scan") or {}
    out: list[int] = []
    for it in scan.get("items", []) or []:
        if it.get("role") == "report_only":
            continue  # 观测族无判定权（双族设计）
        if it.get("verdict") != "ok":
            out.append(int(it.get("scale", 0)))
    return out


def _build_rules(monitor: dict) -> list[dict]:
    """产出 R1/R2/R3 治理卡并走非劣效门裁决（无配对数据 -> 诚实判 insufficient）。"""
    fired = bool(_triggered_decision_scales(monitor))
    ranges = drift_windows(monitor)
    specs = [
        (
            "PR-R1-freeze-auto-apply-on-drift",
            "冻结 auto_apply：该窗口内自进化只写观察台账，不进 pending apply 队列",
        ),
        (
            "PR-R2-downweight-replay-on-drift",
            "经验回放/增量训练对该区间样本降权（默认 0.5）",
        ),
        (
            "PR-R3-attribution-shield-by-model",
            "该窗口命中率不计入 by_model 降权/提权证据，标注为『环境变化』",
        ),
    ]
    cards = [
        {
            "rule_id": rid,
            "trigger": {"fired": fired, "period_ranges": ranges if fired else []},
            "action": {"type": rid.split("-", 2)[2], "behavior": behavior},
            "applied": False,  # 影子纪律：即便通过非劣效门也不落地
            "gate": {"verdict": "BELOW_GATE", "shadow_only": True},
        }
        for rid, behavior in specs
    ]
    try:
        from src.core.self_learn_guidance.noninferiority_gate import gate_governance_rules

        return gate_governance_rules(cards, backtests=None)
    except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
        logger.warning("[process_governance] 非劣效门不可用，治理卡退回原始 gate: %s", exc)
        for c in cards:
            c["gate"]["note"] = f"非劣效门降级: {exc}"
        return cards


# ---------------------------------------------------------------------------
# M0-A 证据新鲜度守卫（2026-10-17）：过期证据只降级留痕，不授权冻结
# ---------------------------------------------------------------------------
_FILENAME_DATE_RE = re.compile(r"process_monitor_(\d{8})\.json$")
_STALE_TOLERANCE_DAYS = 1


def _evidence_staleness(src: str) -> tuple[bool, str]:
    """按**文件名**日期判定过程监控证据是否过期（M0-A 守卫，纯函数，不抛异常）。

    真源 = 文件名 ``process_monitor_YYYYMMDD.json`` 内嵌日期，**刻意不用 mtime**：
    mtime 可被触碰/回写污染（touch、跨机复制、同步工具都会改写），而文件名是
    process_monitor 的产出口径、随报告生成时一并落定，事后不会被无害工具改写。
    周期跨午夜场景（报告生成于 23:59、治理读取于次日 00:01，Archi 提出的顾虑）
    由「容差 1 天」吸收：只有文件名日期与今天相差 >1 天才判过期，午夜边界不会
    误报（天粒度差 1 属正常跨日，仍按新鲜处理）。

    Returns:
        (是否过期, 降级原因)。文件名无 8 位日期（脏文件）或日期非法 ->
        按过期保守处理（不抛异常）。
    """
    name = Path(str(src)).name
    m = _FILENAME_DATE_RE.fullmatch(name)
    if m is None:
        return True, "STALE_EVIDENCE: 文件名无 8 位日期(按过期保守处理) name=%s" % name
    try:
        latest = datetime.strptime(m.group(1), "%Y%m%d").date()
    except ValueError:
        return True, "STALE_EVIDENCE: 文件名日期非法(按过期保守处理) name=%s" % name
    age_days = (datetime.now().date() - latest).days
    if age_days > _STALE_TOLERANCE_DAYS:
        return True, "STALE_EVIDENCE: latest=%s age=%d天" % (
            latest.strftime("%Y%m%d"), age_days,
        )
    return False, ""


def evaluate(
    config: GovernanceConfig | None = None,
    results_dir: Any | None = None,
) -> GovernanceDecision:
    """计算一次治理决策（纯函数式读取 + 计算，不含副作用）。

    M0-A 新鲜度守卫：依据报告**文件名**内嵌日期判定证据新鲜度（真源=文件名，
    刻意不用 mtime——mtime 可被触碰/回写污染；周期跨午夜由容差 1 天吸收）。
    证据过期 -> ``degraded=True`` + ``degrade_reason`` 含 ``STALE_EVIDENCE``，
    且 **blocked=False**（shadow 恒 False 自不待言；enforce+漂移窗口也 False ——
    冻结是重治理动作，必须由新鲜证据授权，陈旧证据只降级告警、不放权）。

    Returns:
        GovernanceDecision。异常路径一律 ``blocked=False`` 且 ``degraded=True``。
    """
    cfg = config or load_governance_config()
    if not cfg.enabled:
        return GovernanceDecision(
            blocked=False, mode=cfg.mode, reason="process_governance.enabled=false，本周期不介入"
        )

    monitor, src = load_latest_process_monitor(results_dir)
    if monitor is None:
        return GovernanceDecision(
            blocked=False,
            mode=cfg.mode,
            degraded=True,
            degrade_reason="未读到 process_monitor 报告(fail-open: 无过程证据即不冻结)",
            reason="无过程监控证据 → 按 fail-open 不冻结 auto_apply",
        )

    stale, stale_note = _evidence_staleness(src)

    try:
        status = str(monitor.get("process_status", "unknown"))
        triggered = _triggered_decision_scales(monitor)
        in_drift = bool(triggered) or status not in ("normal", "unknown")
        rules = _build_rules(monitor)
        decision = GovernanceDecision(
            blocked=False,
            mode=cfg.mode,
            in_drift_window=in_drift,
            process_status=status,
            triggered_scales=triggered,
            period_ranges=drift_windows(monitor),
            rules=rules,
            source_report=src,
            reason="",
        )
        if in_drift and cfg.mode == MODE_ENFORCE:
            decision.blocked = True
            decision.reason = (
                "漂移窗口(process_status=%s, 判定族触发尺度=%s) → enforce 模式冻结 auto_apply；"
                "建议本周期只写观察台账，不进 pending apply 队列" % (status, triggered)
            )
        elif in_drift:
            decision.reason = (
                "漂移窗口(process_status=%s, 判定族触发尺度=%s)，但 mode=shadow → "
                "仅留痕，不拦截 auto_apply（影子证据累积中）" % (status, triggered)
            )
        else:
            decision.reason = (
                "过程状态正常(process_status=%s)，无治理动作" % status
            )
        if stale:
            # M0-A：过期证据**不支撑冻结** —— shadow 恒 False 自不待言；enforce+漂移
            # 窗口也 False（冻结必须由新鲜证据授权）。复用既有 degraded/degrade_reason
            # 字段路径降级留痕（不新造字段），保留既有 degrade_reason 语义可叠加。
            decision.degraded = True
            decision.degrade_reason = (
                decision.degrade_reason + "; " + stale_note
                if decision.degrade_reason else stale_note
            )
            if decision.blocked:
                decision.blocked = False
                decision.reason = (
                    "过程监控证据过期(%s) → 不支撑冻结：blocked 降为 False"
                    "（陈旧证据只降级告警，不授权治理动作）；原判定: %s"
                    % (stale_note, decision.reason)
                )
            logger.warning(
                "[process_governance] 过程监控证据过期(STALE_EVIDENCE): %s (source=%s)",
                stale_note, src,
            )
        return decision
    except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
        logger.warning("[process_governance] 决策计算异常(fail-open): %s", exc)
        return GovernanceDecision(
            blocked=False,
            mode=cfg.mode,
            degraded=True,
            degrade_reason=str(exc),
            reason=f"治理决策异常降级 → 不冻结 auto_apply: {exc}",
        )


def record_decision(
    decision: GovernanceDecision,
    ledger_path: Any | None = None,
    cycle: str | None = None,
) -> bool:
    """把治理决策追加写 ``logs/process_governance_decisions.jsonl``（只增不改）。

    这是影子期的**证据累积**：30 期后据此做 promote 决策。失败仅 warning，
    绝不阻断主链（与 P-4 观察台账同款纪律）。
    """
    try:
        path = Path(ledger_path) if ledger_path else _LEDGER_PATH
        path.parent.mkdir(parents=True, exist_ok=True)
        from src.core.utils.time_utils import now_utc8

        entry = {
            "ts": now_utc8().isoformat(),
            "cycle": cycle or now_utc8().strftime("%Y-%m-%d"),
            **decision.to_dict(),
        }
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False, default=str) + "\n")
        return True
    except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
        logger.warning("[process_governance] 治理台账写入失败(忽略): %s", exc)
        return False


def gate_auto_apply(
    config: GovernanceConfig | None = None,
    results_dir: Any | None = None,
    ledger_path: Any | None = None,
) -> GovernanceDecision:
    """auto_apply 前置门——**生产接线入口**（由 self_learning.auto_apply_suggestions 调用）。

    语义：``decision.blocked is True`` 时调用方应跳过本周期的 auto_apply。
    **fail-open**：任何异常都返回 ``blocked=False``。

    Returns:
        GovernanceDecision（已写入台账）。
    """
    cfg = config or load_governance_config()
    if not cfg.enabled:
        return GovernanceDecision(
            blocked=False, mode=cfg.mode, reason="process_governance.enabled=false，不介入"
        )
    try:
        decision = evaluate(cfg, results_dir)
        record_decision(decision, ledger_path=ledger_path)
        if decision.blocked:
            logger.warning(
                "[process_governance] %s —— 本周期 auto_apply 被冻结（mode=enforce）",
                decision.reason,
            )
        elif decision.degraded:
            logger.warning("[process_governance] %s", decision.reason)
        else:
            logger.info("[process_governance] %s", decision.reason)
        return decision
    except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
        logger.warning("[process_governance] 前置门异常(fail-open 放行): %s", exc)
        return GovernanceDecision(
            blocked=False,
            mode=cfg.mode,
            degraded=True,
            degrade_reason=str(exc),
            reason=f"前置门异常 → 放行 auto_apply: {exc}",
        )


__all__ = [
    "DEFAULT_MODE",
    "GOVERNANCE_CONFIG_KEY",
    "MODE_ENFORCE",
    "MODE_SHADOW",
    "GovernanceConfig",
    "GovernanceDecision",
    "drift_windows",
    "evaluate",
    "gate_auto_apply",
    "load_governance_config",
    "load_latest_process_monitor",
    "record_decision",
]
