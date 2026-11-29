"""src/core/self_learn_guidance/supply_controller.py

【LBSC M1 2026-10-17】侧边界供给控制器 · 影子裁决点（SDD §4.2 / §4.3 / §5.1）
==============================================================================

治什么（SDD §1/§2 实测的三个断点）
----------------------------------
1. **耦合倒置（断点 A/B）**：修正通道开启条件是 ``gate_verdict == EDGE_DETECTED``，
   而漂移纠偏需求出现在漂移期（通常无 EDGE）→ 漂移窗口内「既不纠正也不抑制，只记录」。
   解法 = **双触发源解耦**（SDD §4.2）：源 A 维持既有 EDGE 语义；源 B 只看
   ``drift_level ∈ {mild, severe}``，**不要求 EDGE**，且方向恒为「收缩」（更保守），
   绝不反向押注。
2. **算力边界总量式（断点 C 前半）**：``BudgetGuard`` 超限整体降 L0 → 验证与供给被
   同时牺牲。解法 = 三桶分项配额（:mod:`compute_quota`），verify 桶硬配额不可压缩，
   超限只降供给不降验证。
3. **口径盲区（SDD §2.6）**：``super_learning`` 的 ``{"severe","critical"}`` 判定里
   ``critical`` 永不出现、``mild`` 不被消费。解法 = 本层对 ``stable/mild/severe``
   **三档都有显式动作映射**（stable = 显式无动作），未知等级一律拒绝留痕 —— 盲区
   在供给侧收口。

M1 铁律（本模块的结构性保证）
----------------------------
- ``effective_mode`` **恒为 shadow**：配置写 ``gray``/``enforce``/非法值一律告警回退
  （镜像 ``load_guidance_config`` 对 ``hard_set_enabled`` 的代码级拒绝范式）；
- **不落地**：本模块不 import 任何执行器、不写任何模型/权重/状态文件，只产出
  ``SupplyContract``（``landable=False`` + ``landing={"status":"deferred", ...}``）
  并追加双账本 —— M2 的落地接线必须走 :mod:`oc_control` 的 propose/apply 同一范式
  （``_write_back_actuator`` 是全仓唯一写回点），绝不另起写回通道；
- ``lateral_supply.enabled=false``（默认）时 ``evaluate_cycle`` **零副作用**：不写
  任何账本、不产出任何契约（零变更铁律）；
- **无静默失败**：账本写失败必须 ``logger.error`` 留痕并在摘要里记
  ``LEDGER_WRITE_FAILED``（对齐 2026-10-17 fail-open 加固纪律）。

「第一刀」范围（SDD §4.2 关键接头，经实测收窄）
----------------------------------------------
``DriftDetector.recommend_learning_mode()`` 的三项建议中，只有落在
``K5_FIELD_WHITELIST = ("sample_weight_multiplier", "train_window_adjust_pct")``
内的才可经 K5 通道落地：
  - ``train_window_scale`` → 映射为白名单内 ``train_window_adjust_pct``（±15% 裁剪）；
  - ``regularization_multiplier`` / ``enable_incremental`` → **不在白名单**，本期
    记 ``KNOB_WHITELIST_OUT_OF_SCOPE`` 不落地（避免扩白名单的不可控面）；
  - 漂移窗样本降权沿用**既有** PR-R2 治理卡规格（默认 0.5，经
    ``K5_SAMPLE_WEIGHT_*`` 区间裁剪到 0.80）—— 引用而非另造。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from src.core.self_learn_guidance.compute_quota import (
    LBS_DEFAULT_QUOTA,
    LBS_QUOTA_LEDGER_PATH,
    allocate_quota,
    append_quota_ledger,
    check_quota,
    merge_quota_limits,
)
from src.core.self_learn_guidance.constants import (
    DEFAULT_MODEL_WEIGHTS,
    EPS_CARD,
    STRENGTH_L0,
)
from src.core.self_learn_guidance.supply_contract import (
    LBS_DRIFT_LEVELS,
    LBS_KNOB_BOUNDS,
    LBS_REASON_CODES,
    LBS_SUPPLY_MODES,
    SupplyContract,
    clamp_knob,
    landing_allowed,
    make_contract,
    set_dedupe_key,
    to_ledger_record,
    train_window_scale_to_adjust_pct,
    validate_contract,
)
from src.core.utils.logger import get_logger

logger = get_logger(__name__)

# 配置节路径（与包 __init__.py 的 load_guidance_config 同一范式：相对本文件上 3 级）
_CONFIG_PATH = Path(__file__).resolve().parents[3] / "config" / "scheduler_config_v8.json"
LATERAL_SUPPLY_KEY = "lateral_supply"

# 供给账本（命名以 _PATH 结尾 + conftest ISOLATION_TARGET_MODULES 已登记）
LBS_SUPPLY_LEDGER_PATH: Path = (
    Path(__file__).resolve().parents[3] / "logs" / "lbsc_supply_ledger.jsonl"
)

# ---------------------------------------------------------------------------
# 源 B（漂移收缩）旋钮目标 —— **缺省值**，均带出处；调用方传入
# drift_recommendation.adjustments 时以其覆盖 train_window_scale。
#   sample_weight_multiplier=0.5 出处：process_governance PR-R2 治理卡默认
#     （「经验回放/增量训练对该区间样本降权（默认 0.5）」）；经
#     LBS_KNOB_BOUNDS 裁剪到 0.80 —— 裁剪前原值进 magnitude.requested_raw 留痕。
#   train_window_scale 出处：drift_detector.recommend_learning_mode 既有档位
#     （mild=0.85 / severe=0.60，drift_detector.py:288-308）。
# ⛔ 方向纪律（SDD §4.2 反例约束）：源 B 只允许「收缩」（乘子 <1 / 窗口 <0），
#   绝不反向押注 —— 守卫测试断言两档目标全部落在收缩侧。
# ---------------------------------------------------------------------------
LBS_DRIFT_KNOB_TARGETS: dict[str, dict[str, float]] = {
    "stable": {},  # 显式无动作（非盲区）
    "mild": {"sample_weight_multiplier": 0.5, "train_window_scale": 0.85},
    "severe": {"sample_weight_multiplier": 0.5, "train_window_scale": 0.60},
}

# 源 A（EDGE 正向偏置）的量级上限（SDD §4.2：‖Δ‖₁ ≤ EPS_CARD）
LBS_EDGE_BIAS_CAP: float = EPS_CARD

# 权重回拉 / 学习率衰减在 M1 只记**延迟项**（不产契约）：二者都依赖主链当前值
# （applied_strategy_weights / 当前 LR），影子期刻意不取用，避免为凑契约而虚构量级。
LBS_DEFERRED_NOTE_REASONS: tuple[str, ...] = (
    "KNOB_WHITELIST_OUT_OF_SCOPE",  # regularization_multiplier / enable_incremental
)


# ---------------------------------------------------------------------------
# 配置（镜像包 __init__.load_guidance_config 范式：读失败回退默认 + 告警）
# ---------------------------------------------------------------------------
@dataclass
class SupplyConfig:
    """``lateral_supply`` 节的守卫后配置。

    ``mode`` 是**配置原文**；``effective_mode`` 是守卫后的**生效模式** —— M1 恒为
    ``shadow``（gray/enforce/非法值全部回退并留痕 ``mode_guard_notes``）。
    """

    enabled: bool = False
    mode: str = "shadow"
    effective_mode: str = "shadow"
    edge_supply_enabled: bool = False
    drift_supply_enabled: bool = False
    # 双钥匙之二（Archi 加固①，防单键误翻）：false 时即使 mode 门放行也不落地。
    # 默认 False 是安全态而非错误，load_supply_config 读取时不告警。
    landing_enabled: bool = False
    quota: dict[str, dict[str, float]] = field(
        default_factory=lambda: {b: dict(v) for b, v in LBS_DEFAULT_QUOTA.items()}
    )
    mode_guard_notes: list[str] = field(default_factory=list)
    raw: dict[str, Any] = field(default_factory=dict)


def load_supply_config(config_path: Any | None = None) -> SupplyConfig:
    """读取 ``scheduler_config_v8.json`` 的 ``lateral_supply`` 节并做守卫。

    守卫规则（镜像 ``hard_set_enabled`` 代码级拒绝范式，SDD §3 硬约束 2）：
      - ``mode`` 不在 :data:`LBS_SUPPLY_MODES` → 告警 + 回退 ``shadow``；
      - ``mode == "gray"`` → 告警 + 回退 ``shadow``（M2 未开，落地通道未接线）；
      - ``mode == "enforce"`` → 告警 + 回退 ``shadow``（M3 未开，须三出口 + 非劣效门）；
      - ``quota`` 非法键/非法值 → 丢弃该键 + 告警（默认值兜底）。
    """
    path = Path(config_path) if config_path else _CONFIG_PATH
    cfg = SupplyConfig()
    try:
        if path.exists():
            data = json.loads(path.read_text(encoding="utf-8"))
            raw = data.get(LATERAL_SUPPLY_KEY, {}) or {}
            cfg.raw = raw if isinstance(raw, dict) else {}
            cfg.enabled = bool(cfg.raw.get("enabled", False))
            cfg.mode = str(cfg.raw.get("mode", "shadow"))
            cfg.edge_supply_enabled = bool(cfg.raw.get("edge_supply_enabled", False))
            cfg.drift_supply_enabled = bool(cfg.raw.get("drift_supply_enabled", False))
            # 双钥匙之二：默认 False（安全态，不告警）
            cfg.landing_enabled = bool(cfg.raw.get("landing_enabled", False))
            merged = merge_quota_limits(cfg.raw.get("quota"))
            dropped = merged.pop("__dropped__", [])
            cfg.quota = {b: merged[b] for b in ("perception", "supply", "verify")}
            if dropped:
                logger.warning(
                    "[lbsc] lateral_supply.quota 非法键已丢弃(默认值兜底): %s", dropped
                )
    except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）——绝不静默
        logger.error("[lbsc] 读取 lateral_supply 配置失败(回退全默认 OFF): %r", exc)
        cfg.mode_guard_notes.append("CONFIG_INVALID")
        cfg = SupplyConfig(mode_guard_notes=["CONFIG_INVALID"])

    # —— 模式守卫：M1 生效模式恒为 shadow ——
    if cfg.mode not in LBS_SUPPLY_MODES:
        logger.warning(
            "[lbsc] lateral_supply.mode=%r 非法（允许 %s）-> 回退 shadow",
            cfg.mode,
            LBS_SUPPLY_MODES,
        )
        cfg.mode_guard_notes.append("CONFIG_INVALID")
        cfg.mode = "shadow"
    elif cfg.mode == "gray":
        logger.warning(
            "[lbsc] lateral_supply.mode='gray' 属 M2（落地通道未接线）-> 本期回退 shadow"
        )
        cfg.mode_guard_notes.append("MODE_GRAY_NOT_ENABLED_M2")
        cfg.mode = "shadow"
    elif cfg.mode == "enforce":
        logger.warning(
            "[lbsc] lateral_supply.mode='enforce' 属 M3（须 P1/P2/P3 三出口 + 非劣效门）"
            "-> 本期回退 shadow"
        )
        cfg.mode_guard_notes.append("MODE_ENFORCE_NOT_ENABLED_M3")
        cfg.mode = "shadow"
    cfg.effective_mode = cfg.mode  # 走到这里 mode 必为 shadow
    if cfg.effective_mode != "shadow":  # pragma: no cover - 结构性断言（防将来改坏）
        raise AssertionError("M1 生效模式必须恒为 shadow，当前: %r" % cfg.effective_mode)
    return cfg


# ---------------------------------------------------------------------------
# 影子供给控制器
# ---------------------------------------------------------------------------
class SupplyController:
    """感知结论 → 有界供给契约的**唯一裁决点**（M1：只算不落地 + 双账本）。"""

    def __init__(
        self,
        config: SupplyConfig | None = None,
        *,
        ledger_path: Any | None = None,
        quota_ledger_path: Any | None = None,
        now_fn: Any | None = None,
    ) -> None:
        self.config = config or load_supply_config()
        self._ledger_path = Path(ledger_path) if ledger_path else LBS_SUPPLY_LEDGER_PATH
        self._quota_ledger_path = (
            Path(quota_ledger_path) if quota_ledger_path else LBS_QUOTA_LEDGER_PATH
        )
        self._now_fn = now_fn or datetime.now
        self._seen: set[str] = set()  # 进程内幂等（dedupe_key）

    # ------------------------------------------------------------------
    # 对外主入口
    # ------------------------------------------------------------------
    def evaluate_cycle(self, perception: dict[str, Any] | None) -> dict[str, Any]:
        """消费一周期的感知结论，产出契约 + 双账本（M1 影子，零落地）。

        Args:
            perception: ``{cycle, trace_id, gate_verdict, drift_level,
                drift_recommendation, evidence_ref, edge_bias_requested,
                quota_usage}``。全部可选；缺 ``drift_level`` 按 ``stable`` 处理。

        Returns:
            摘要 dict（含 ``contracts`` / ``unlandable_recommendations`` /
            ``reason_codes`` / 双账本是否落盘 / 配额裁决）。
        """
        p = dict(perception or {})
        now = self._now_fn()
        cycle = p.get("cycle")
        trace_id = str(p.get("trace_id") or "")
        gate_verdict = str(p.get("gate_verdict") or "")
        raw_level = str(p.get("drift_level") or "stable").lower()
        evidence_ref = str(p.get("evidence_ref") or "")
        summary: dict[str, Any] = {
            "kind": "cycle_summary",
            "cycle": cycle,
            "trace_id": trace_id,
            "gate_verdict": gate_verdict,
            "drift_level": raw_level,
            "effective_mode": self.config.effective_mode,
            "contracts": [],
            "skipped_duplicates": 0,
            "unlandable_recommendations": [],
            "reason_codes": [],
            "quota": {},
            "supply_ledger_written": False,
            "quota_ledger_written": False,
        }

        # —— 铁律：开关 OFF -> 零副作用（不写任何账本，零变更）——
        if not self.config.enabled:
            summary["reason_codes"].append("SUPPLY_DISABLED")
            summary["ran"] = False
            return summary
        summary["ran"] = True

        # —— 漂移等级词表守卫（宁拒不猜；unknown 也必须留痕=可观测）——
        drift_level = raw_level
        if drift_level not in LBS_DRIFT_LEVELS:
            logger.error(
                "[lbsc] 未知漂移等级 %r（允许 %s）-> 本周期零契约，仅留痕",
                raw_level,
                LBS_DRIFT_LEVELS,
            )
            summary["reason_codes"].append("DRIFT_LEVEL_UNKNOWN")
            drift_level = "stable"  # 配额按最保守档（不缩供给）
        summary["drift_level_effective"] = drift_level

        # —— 三桶配额：分配 + 越限裁决（used 由调用方显式传入，M1 通常无实测）——
        alloc = allocate_quota(self.config.quota, drift_level)
        verdict = check_quota(p.get("quota_usage"), alloc["limits"])
        if alloc["perception_downsampled"]:
            summary["reason_codes"].append("PERCEPTION_DOWNSAMPLED")
        summary["quota"] = {
            "allocated": alloc["limits"],
            "reallocation": alloc["reallocation"],
            "power_note": alloc["power_note"],
            "verdict": verdict,
        }
        summary["reason_codes"].extend(verdict["reason_codes"])

        contracts: list[SupplyContract] = []

        # —— 源 B：漂移收缩（不要求 EDGE；方向恒为收缩）——
        if self.config.drift_supply_enabled and drift_level in ("mild", "severe"):
            level_contracts, deferred = self._build_drift_contracts(
                drift_level=drift_level,
                recommendation=p.get("drift_recommendation"),
                cycle=cycle,
                trace_id=trace_id,
                evidence_ref=evidence_ref,
                degraded=verdict["degrade_supply_to_l0"],
                now=now,
            )
            contracts.extend(level_contracts)
            summary["unlandable_recommendations"].extend(deferred)
            summary["reason_codes"].append(
                "DRIFT_SEVERE_CONTRACTION" if drift_level == "severe"
                else "DRIFT_MILD_CONTRACTION"
            )
        elif drift_level == "stable":
            summary["reason_codes"].append("DRIFT_STABLE_NO_ACTION")

        # —— 源 A：EDGE 正向偏置（既有通道语义；量级须由既有链路提供）——
        if self.config.edge_supply_enabled and gate_verdict.upper() == "EDGE_DETECTED":
            requested = p.get("edge_bias_requested")
            if isinstance(requested, (int, float)) and not isinstance(requested, bool):
                c = make_contract(
                    actuator="soft_bias",
                    trigger_kind="edge",
                    trigger_level="EDGE_DETECTED",
                    evidence_ref=evidence_ref or "gate_verdict=EDGE_DETECTED",
                    cycle=cycle,
                    trace_id=trace_id,
                    magnitude={
                        "metric": "l1_distance_to_default",
                        "requested": round(float(requested), 6),
                        "requested_raw": float(requested),
                        "applied": None,
                        "epsilon_ref": "EPS_CARD",
                        "bound": EPS_CARD,
                    },
                    rollback_ref="restore_default:model_weights",
                    reason_codes=["EDGE_POSITIVE_BIAS"],
                    now=now,
                )
                contracts.append(c)
            else:
                # 影子期刻意不虚构量级：需要既有 compute_biased_weights 的输出
                summary["unlandable_recommendations"].append(
                    {
                        "actuator": "soft_bias",
                        "item": "edge_positive_bias",
                        "reason": "KNOB_WHITELIST_OUT_OF_SCOPE",
                        "note": "需既有 soft_bias 通道提供 ‖Δ‖₁ 量级；M1 影子不取用"
                                "（默认基线 = constants.DEFAULT_MODEL_WEIGHTS，"
                                "键序 MODEL_KEY_ORDER=%s）" % (len(DEFAULT_MODEL_WEIGHTS),),
                    }
                )

        # —— 幂等（同周期同执行器同旋钮只出一张）——
        unique: list[SupplyContract] = []
        for c in contracts:
            if c.dedupe_key in self._seen:
                summary["skipped_duplicates"] += 1
                continue
            self._seen.add(c.dedupe_key)
            unique.append(c)

        # —— 裁决：mode / SEA / 校验（M1 生效模式恒 shadow -> 恒不落地）——
        for c in unique:
            allowed, why = landing_allowed(c, mode=self.config.effective_mode)
            # —— 双钥匙之二（Archi 加固①，防单键误翻）：mode 门在前、key 门在后。
            # shadow 档因 mode 门在前，reason 仍 MODE_SHADOW_NO_LANDING；
            # landing_enabled=False 时任何契约落地都被拦，reason 统一 LANDING_DISABLED。
            if allowed and not self.config.landing_enabled:
                allowed = False
                why = "LANDING_DISABLED"
            # SEA 未注册是 M2 的前置缺口（非 M1 的 mode 主因），另写 reason_codes
            # 保持可见 —— 交付报告据此向客户提出「M2 前须预注册 SEA」。
            if c.sea_ref is None and "SEA_UNREGISTERED" not in c.reason_codes:
                c.reason_codes.append("SEA_UNREGISTERED")
            # 配额超限（verify/supply 任一桶）→ 供给整体降 L0_OBSERVE（SDD §4.3 规则 1/3）
            if verdict["degrade_supply_to_l0"]:
                c.strength = STRENGTH_L0
                if "L0_OBSERVE_ONLY" not in c.reason_codes:
                    c.reason_codes.append("L0_OBSERVE_ONLY")
            violations = validate_contract(c)
            c.landable = bool(allowed) and not violations
            if violations:
                logger.error(
                    "[lbsc] 契约校验失败(绝不落地): %s violations=%s",
                    c.contract_id,
                    violations,
                )
                c.landing = {"status": "rejected", "reason": "CONFIG_INVALID",
                             "violations": violations}
                summary["reason_codes"].append("CONFIG_INVALID")
            else:
                c.landing = {"status": "deferred", "reason": why}
            summary["contracts"].append(to_ledger_record(c))

        # —— 双账本落盘（失败必须留痕，绝不静默）——
        try:
            self._append_supply_ledger(summary, now)
            summary["supply_ledger_written"] = True
        except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
            logger.error("[lbsc] 供给账本写失败: %r", exc)
            summary["reason_codes"].append("LEDGER_WRITE_FAILED")
        try:
            quota_rec = {
                "kind": "quota_cycle",
                "cycle": cycle,
                "drift_level": drift_level,
                "allocated": alloc["limits"],
                "reallocation": alloc["reallocation"],
                "perception_downsampled": alloc["perception_downsampled"],
                "power_note": alloc["power_note"],
                "used": p.get("quota_usage") or {},
                "verdict": verdict,
                "degrade_supply_to_l0": verdict["degrade_supply_to_l0"],
            }
            append_quota_ledger(quota_rec, self._quota_ledger_path)
            summary["quota_ledger_written"] = True
        except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
            logger.error("[lbsc] 配额账本写失败: %r", exc)
            summary["reason_codes"].append("LEDGER_WRITE_FAILED")

        for code in summary["reason_codes"]:
            if code not in LBS_REASON_CODES:  # pragma: no cover - 词表守卫
                raise AssertionError("摘要码不在封闭词表: %r" % code)
        return summary

    # ------------------------------------------------------------------
    # 源 B：漂移收缩契约（白名单内两旋钮；越界建议只记延迟项）
    # ------------------------------------------------------------------
    def _build_drift_contracts(
        self,
        *,
        drift_level: str,
        recommendation: Any,
        cycle: int | None,
        trace_id: str,
        evidence_ref: str,
        degraded: bool,
        now: datetime,
    ) -> tuple[list[SupplyContract], list[dict[str, Any]]]:
        targets = dict(LBS_DRIFT_KNOB_TARGETS.get(drift_level) or {})
        deferred: list[dict[str, Any]] = []

        # 以既有 recommend_learning_mode 输出覆盖窗口档位（真实消费，不再只进日志）
        adj = {}
        if isinstance(recommendation, dict):
            adj = recommendation.get("adjustments") or {}
        if isinstance(adj, dict):
            if "train_window_scale" in adj:
                targets["train_window_scale"] = adj.get("train_window_scale")
            # 非白名单建议项：显式不落地（SDD 规则：扩白名单属不可控面）
            for key in ("regularization_multiplier", "enable_incremental"):
                if key in adj:
                    deferred.append(
                        {
                            "actuator": "training_guidance",
                            "item": key,
                            "requested": adj.get(key),
                            "reason": "KNOB_WHITELIST_OUT_OF_SCOPE",
                            "note": "不在 K5_FIELD_WHITELIST，本期不落地"
                                    "（避免扩白名单不可控面）",
                        }
                    )

        trigger = "DRIFT_SEVERE_CONTRACTION" if drift_level == "severe" else "DRIFT_MILD_CONTRACTION"
        ev = evidence_ref or ("drift_level=%s" % drift_level)
        contracts: list[SupplyContract] = []
        degrade = degraded or self.config.effective_mode != "enforce"

        # ① 漂移窗样本降权（PR-R2 规格）—— 白名单旋钮 sample_weight_multiplier
        if "sample_weight_multiplier" in targets:
            raw_v = float(targets["sample_weight_multiplier"])
            clamped, was_clamped = clamp_knob("sample_weight_multiplier", raw_v)
            codes = [trigger, "PR_R2_REPLAY_DOWNWEIGHT"]
            if was_clamped:
                codes.append("BOUND_CLAMPED")
            if degrade:
                codes.append("L0_OBSERVE_ONLY")
            c = make_contract(
                actuator="replay_weight",
                trigger_kind="drift",
                trigger_level=drift_level,
                evidence_ref=ev,
                cycle=cycle,
                trace_id=trace_id,
                magnitude={
                    "metric": "sample_weight_multiplier",
                    "requested": clamped,
                    "requested_raw": raw_v,
                    "applied": None,
                    "epsilon_ref": None,
                    "bound_ref": "LBS_KNOB_BOUNDS:sample_weight_multiplier",
                    "bound": list(LBS_KNOB_BOUNDS["sample_weight_multiplier"]),
                },
                rollback_ref="restore_default:sample_weight_multiplier",
                cost_quota={"supply_ms": 0, "mem_mb": 0},
                reason_codes=codes,
                now=now,
            )
            set_dedupe_key(c, "sample_weight_multiplier")
            contracts.append(c)

        # ② 训练窗口收缩 —— train_window_scale 映射为白名单旋钮偏移量
        if "train_window_scale" in targets:
            raw_pct = train_window_scale_to_adjust_pct(targets["train_window_scale"])
            clamped, was_clamped = clamp_knob("train_window_adjust_pct", raw_pct)
            codes = [trigger, "TRAIN_WINDOW_SHRINK"]
            if was_clamped:
                codes.append("BOUND_CLAMPED")
            if degrade:
                codes.append("L0_OBSERVE_ONLY")
            c = make_contract(
                actuator="training_guidance",
                trigger_kind="drift",
                trigger_level=drift_level,
                evidence_ref=ev,
                cycle=cycle,
                trace_id=trace_id,
                magnitude={
                    "metric": "train_window_adjust_pct",
                    "requested": clamped,
                    "requested_raw": round(raw_pct, 6),
                    "applied": None,
                    "epsilon_ref": None,
                    "bound_ref": "LBS_KNOB_BOUNDS:train_window_adjust_pct",
                    "bound": list(LBS_KNOB_BOUNDS["train_window_adjust_pct"]),
                },
                rollback_ref="restore_default:train_window_adjust_pct",
                cost_quota={"supply_ms": 0, "mem_mb": 0},
                reason_codes=codes,
                now=now,
            )
            set_dedupe_key(c, "train_window_adjust_pct")
            contracts.append(c)
        return contracts, deferred

    # ------------------------------------------------------------------
    # 账本
    # ------------------------------------------------------------------
    def _append_supply_ledger(self, summary: dict[str, Any], now: datetime) -> None:
        """周期摘要 + 每契约一行（零契约也写摘要 —— 「感知被消费且可观测」）。"""
        self._ledger_path.parent.mkdir(parents=True, exist_ok=True)
        with open(self._ledger_path, "a", encoding="utf-8") as fh:
            fh.write(
                json.dumps(
                    {k: v for k, v in summary.items() if k != "contracts"},
                    ensure_ascii=False,
                    sort_keys=True,
                )
                + "\n"
            )
            for rec in summary["contracts"]:
                fh.write(json.dumps(rec, ensure_ascii=False, sort_keys=True) + "\n")
