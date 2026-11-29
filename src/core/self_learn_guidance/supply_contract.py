"""src/core/self_learn_guidance/supply_contract.py

【LBSC M1 2026-10-17】侧边界供给控制器（Lateral Boundary Supply Controller）· 供给契约
=====================================================================================

SDD 依据：``deliverables/engineering-assurance/``（客户 LBSC SDD v1.0 §4.1 / §3 / §5.1）。

定位
----
供给层是「感知层 → 执行层」之间**缺失的中间层**（SDD §1/§2 实测：感知活跃 821 条观察、
执行层休眠 33 天、中间无任何统一供给裁决点）。本文件只定义**供给契约的数据结构与
有界性校验**，不含任何执行/落盘副作用 —— 可被任意生产模块安全 import。

五条硬约束（SDD §3，写入本模块的校验规则）：
  1. 不新建探测器/统计门：本层只消费既有感知结论（drift_level / gate_verdict）。
  2. 默认 OFF / shadow：``mode`` 缺省 ``shadow``；M1 内 gray/enforce 被守卫回退
     （见 ``supply_controller.load_supply_config``），主链数值逐位一致。
  3. 有界：每个动作必须带 ``magnitude`` 与 ``epsilon_ref``（或旋钮类契约的
     ``bound_ref``，见下）—— 越界即校验失败。
  4. 可回滚：每个动作必须带 ``rollback_ref``（缺省校验直接拒绝）。
  5. 算力可见：每个动作必须声明 ``cost_quota``（三桶分项，见 ``compute_quota``）。

与 SDD 的两处**有意偏差**（均有实测依据，详见交付报告）：
  - ``reason_codes`` 采用**供给域封闭词表** ``LBS_REASON_CODES``（同样禁自由文本），
    而非复用 ``self_learn_loop/error_codes.py`` —— 后者是带
    ``test_error_codes_sync.py`` + ``docs/error_codes.md`` 等值锁的严格同步契约，
    M1 零侵入既有契约；后续如需统一，只需把本词表并入该契约并同步 docs。
  - 旋钮类契约的 ``magnitude.epsilon_ref`` 允许为 ``None``，改带
    ``bound_ref="LBS_KNOB_BOUNDS:<field>"`` —— 因为 K5 训练侧旋钮的有界性来自
    ``K5_SAMPLE_WEIGHT_*`` / ``K5_TRAIN_WINDOW_MAX_PCT`` 区间，不是 ‖Δ‖₁ 预算；
    两种有界口径在 ``validate_contract`` 里都强制，杜绝「无界动作」。
"""

from __future__ import annotations

import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
from typing import Any

from src.core.self_learn_guidance.constants import (
    EPS_CARD,
    EPS_CYCLE,
    K5_SAMPLE_WEIGHT_MAX,
    K5_SAMPLE_WEIGHT_MIN,
    K5_TRAIN_WINDOW_MAX_PCT,
    STRENGTH_L0,
    VALIDITY_HOURS,
    get_sea,
)

# ---------------------------------------------------------------------------
# 受控枚举（封闭词表，禁自由文本）
# ---------------------------------------------------------------------------

# 供给模式（SDD §4.1）。M1 仅 shadow 可生效：gray 属 M2、enforce 属 M3，
# 配置写 gray/enforce 会被守卫回退 shadow（supply_controller.load_supply_config）。
LBS_SUPPLY_MODES: tuple[str, ...] = ("shadow", "gray", "enforce")
LBS_EFFECTIVE_MODE_M1: str = "shadow"

# 供给执行器枚举（SDD §4.1）。
# ⚠️ 与 SEA_REGISTRY 的关系（SDD §4.1 ``sea_ref = get_sea(actuator)`` 的直接推论）：
#   这 5 个执行器名**无一**出现在 SEA_REGISTRY（那里是 experience_replay / regret /
#   ensemble_weights / regime / orientation_head）。按「未注册不得出动作」纪律，
#   M1 全部契约 landable=False —— 这正是 M1「只算不落地」的结构性保证；
#   M2 若要落地，前置条件 = 客户把这些执行器预注册进 SEA_REGISTRY（constants.py），
#   与 ADR-01「SEA 预注册、禁判定处硬编码」纪律一致。
LBS_ACTUATORS: tuple[str, ...] = (
    "soft_bias",
    "training_guidance",
    "replay_weight",
    "lr_schedule",
    "freeze_auto_apply",
)

# 触发源种类（SDD §4.2 双触发源解耦 + §4.4 治理门）。
LBS_TRIGGER_KINDS: tuple[str, ...] = ("drift", "edge", "governance")

# 漂移等级词表 —— 真源 = src/core/adaptive/drift_detector.DriftLevel 的 str 值
# （STABLE="stable" / MILD="mild" / SEVERE="severe"，已核验无第 4 成员）。
# ⛔ 刻意**不引入** "critical"：SDD §2.6 实测 super_learning.py L175/L200 的
#   {"severe","critical"} 判定里 critical 永不出现；若供给层注入 "critical" 会
#   直通 full_retrain 分支。故未知等级一律显式拒绝（宁拒不猜），由
#   supply_controller 以 DRIFT_LEVEL_UNKNOWN 留痕 —— 这同时是 SDD §2.6
#   「口径盲区」在供给侧的收口：mild 在本层**有显式动作映射**，不再落空。
LBS_DRIFT_LEVELS: tuple[str, ...] = ("stable", "mild", "severe")

# ---------------------------------------------------------------------------
# 供给域封闭 reason_codes 词表（禁自由文本；加入新码必须改这里 + 同步测试）
# ---------------------------------------------------------------------------
LBS_REASON_CODES: tuple[str, ...] = (
    # —— 门控/开关
    "SUPPLY_DISABLED",              # lateral_supply.enabled=false（默认）
    "CONFIG_INVALID",               # 配置非法（已回退默认并告警）
    "MODE_SHADOW_NO_LANDING",       # shadow：只算不落地（M1 恒定）
    "MODE_GRAY_NOT_ENABLED_M2",     # 配置 gray -> 守卫回退 shadow（M2 未开）
    "MODE_ENFORCE_NOT_ENABLED_M3",  # 配置 enforce -> 守卫回退 shadow（M3 未开）
    # —— 触发源
    "DRIFT_STABLE_NO_ACTION",       # stable：显式无动作（非盲区）
    "DRIFT_LEVEL_UNKNOWN",          # 未知漂移等级：拒绝并留痕（宁拒不猜）
    "DRIFT_MILD_CONTRACTION",       # 源 B mild：收缩（降权+缩窗）
    "DRIFT_SEVERE_CONTRACTION",     # 源 B severe：更强收缩
    "EDGE_POSITIVE_BIAS",           # 源 A：EDGE_DETECTED 正向偏置（既有通道语义）
    # —— 动作语义（引用既有规格，不另造）
    "PR_R2_REPLAY_DOWNWEIGHT",      # 引用 process_governance PR-R2 治理卡规格
    "TRAIN_WINDOW_SHRINK",          # 训练窗口收缩（train_window_scale -> 白名单偏移）
    # —— 有界性
    "BOUND_CLAMPED",                # 请求值越界被裁剪（requested_raw 留原值）
    "KNOB_WHITELIST_OUT_OF_SCOPE",  # 建议项不在 K5_FIELD_WHITELIST -> 本期不落地
    "SEA_UNREGISTERED",             # 执行器未注册 SEA -> 不得出动作（landable=False）
    # —— 生命周期 / 配额
    "LANDING_DISABLED",             # 双钥匙之二：landing_enabled=false 时即使 mode=gray 也不落地
    "TTL_EXPIRED",                  # 超过 ttl_hours 不参与落地
    "QUOTA_VERIFY_OVERRUN",         # verify 桶超限（硬配额）
    "QUOTA_SUPPLY_OVERRUN",         # supply 桶超限
    "QUOTA_DEGRADED_TO_L0",         # 配额超限 -> 供给整体降 L0_OBSERVE
    "PERCEPTION_DOWNSAMPLED",       # severe 感知降采样（功率注记随配额账本）
    "L0_OBSERVE_ONLY",              # 降级后仅观察
    # —— 基础设施
    "LEDGER_WRITE_FAILED",          # 账本写失败（**必须留痕**，绝不静默）
)

# ---------------------------------------------------------------------------
# 有界口径真源（镜像 + 守卫测试断言相等，防两处漂移）
# ---------------------------------------------------------------------------
# ⚠️ 真源 = src/core/self_learn_guidance/guidance_bridge.py:K5_FIELD_WHITELIST
#   （SDD §2.5 误写为 constants.py:79-83，实测更正）。M1 刻意**不 import**
#   guidance_bridge（保持本模块「标准库 + constants、无副作用」），改用镜像 +
#   ``test_supply_contract.py`` 同步守卫断言两者相等；M2 接线时再收编单源。
LBS_KNOB_WHITELIST: tuple[str, ...] = (
    "sample_weight_multiplier",
    "train_window_adjust_pct",
)

# 旋钮有界区间（constants.py 既有真源，此处只做聚合视图）。
LBS_KNOB_BOUNDS: dict[str, tuple[float, float]] = {
    "sample_weight_multiplier": (K5_SAMPLE_WEIGHT_MIN, K5_SAMPLE_WEIGHT_MAX),
    "train_window_adjust_pct": (-K5_TRAIN_WINDOW_MAX_PCT, K5_TRAIN_WINDOW_MAX_PCT),
}

# ‖Δ‖₁ 预算口径（软偏置类契约用；SDD §4.2 源 A 量级约束）。
EPS_REF_BOUNDS: dict[str, float] = {"EPS_CARD": EPS_CARD, "EPS_CYCLE": EPS_CYCLE}

# cost_quota 允许的键（SDD §4.1；与 compute_quota 三桶口径对接）。
COST_QUOTA_KEYS: tuple[str, ...] = ("perception_ms", "supply_ms", "verify_s", "mem_mb")


# ---------------------------------------------------------------------------
# 有界裁剪助手（纯函数）
# ---------------------------------------------------------------------------
def clamp_knob(field_name: str, value: float) -> tuple[float, bool]:
    """把旋钮请求值裁剪进 ``LBS_KNOB_BOUNDS`` 区间。

    Returns:
        (裁剪后值, 是否发生了裁剪)。``field_name`` 不在白名单内 -> ``ValueError``
        （调用方必须先用 ``LBS_KNOB_WHITELIST`` 过滤，属编程错误而非运行态分支）。
    """
    bounds = LBS_KNOB_BOUNDS.get(field_name)
    if bounds is None:
        raise ValueError(f"非白名单旋钮: {field_name!r}（允许: {LBS_KNOB_WHITELIST}）")
    lo, hi = float(bounds[0]), float(bounds[1])
    v = float(value)
    clamped = min(max(v, lo), hi)
    return clamped, clamped != v


def train_window_scale_to_adjust_pct(scale: float) -> float:
    """``train_window_scale``（倍率，drift_detector 输出）→ ``train_window_adjust_pct``
    （K5 白名单内的**偏移量**口径）。

    例：scale=0.85（缩到 85%）→ pct=-0.15；scale=0.6 → pct=-0.40（会被
    ``clamp_knob`` 裁到 -0.15，即 ±15% 上限，SDD §4.2 量级约束）。
    """
    return float(scale) - 1.0


# ---------------------------------------------------------------------------
# 供给契约
# ---------------------------------------------------------------------------
@dataclass
class SupplyContract:
    """一条有界、可回滚、带算力声明的供给动作指令（SDD §4.1）。

    字段与 SDD §4.1 的对应关系：
      - ``trigger`` 三元组展平为 ``trigger_kind`` / ``trigger_level`` / ``evidence_ref``
        （台账单行可读，无需嵌套取值）；
      - ``magnitude`` 增加 ``requested_raw``（裁剪前原值）与 ``bound_ref``（旋钮类
        契约的有界依据）—— 「requested vs applied」之外再留「裁剪前」第三值，
        让 BOUND_CLAMPED 可审计；
      - ``landable`` / ``landing`` 由供给控制器裁决后写入（本模块只给默认 False）。
    """

    contract_id: str
    actuator: str
    trigger_kind: str
    trigger_level: str = ""
    evidence_ref: str = ""
    cycle: int | None = None
    trace_id: str = ""
    scope: dict[str, Any] = field(default_factory=dict)
    magnitude: dict[str, Any] = field(default_factory=dict)
    sea_ref: float | None = None
    ttl_hours: float = float(VALIDITY_HOURS)
    rollback_ref: str = ""
    cost_quota: dict[str, Any] = field(default_factory=dict)
    mode: str = LBS_EFFECTIVE_MODE_M1
    strength: str = STRENGTH_L0
    reason_codes: list[str] = field(default_factory=list)
    created_at: str = ""
    dedupe_key: str = ""
    landable: bool = False
    landing: dict[str, Any] = field(default_factory=dict)


def new_contract_id(cycle: int | None, actuator: str, trigger_kind: str) -> str:
    """契约 ID：``LBSC-<cycle|NA>-<actuator>-<kind>-<短随机>``（幂等可追踪）。"""
    cyc = "NA" if cycle is None else str(int(cycle))
    return "LBSC-%s-%s-%s-%s" % (cyc, actuator, trigger_kind, uuid.uuid4().hex[:8])


def make_contract(
    *,
    actuator: str,
    trigger_kind: str,
    trigger_level: str = "",
    evidence_ref: str = "",
    cycle: int | None = None,
    trace_id: str = "",
    scope: dict[str, Any] | None = None,
    magnitude: dict[str, Any] | None = None,
    rollback_ref: str = "",
    cost_quota: dict[str, Any] | None = None,
    strength: str = STRENGTH_L0,
    reason_codes: list[str] | tuple[str, ...] | None = None,
    ttl_hours: float | None = None,
    mode: str = LBS_EFFECTIVE_MODE_M1,
    now: datetime | None = None,
    contract_id: str | None = None,
) -> SupplyContract:
    """构建并预填一张契约：``sea_ref`` 经 ``get_sea(actuator)`` 读取（禁内联字面量）。

    本函数**不落地、不写盘**；``landable`` 恒 False，由控制器按 mode/配额/SEA 裁决。
    ``mode`` 是契约字段、可设置（非法值由 :func:`validate_contract` 拒绝）；M1 的
    「生效模式恒 shadow」不由本函数硬编码，而由 ``load_supply_config`` 守卫 +
    ``landing_allowed`` 裁决共同保证。校验交给 :func:`validate_contract`
    （构建与校验分离，便于先构造再修补）。
    """
    now = now or datetime.now()
    codes = list(reason_codes or [])
    mag = dict(magnitude or {})
    return SupplyContract(
        contract_id=contract_id or new_contract_id(cycle, actuator, trigger_kind),
        actuator=str(actuator),
        trigger_kind=str(trigger_kind),
        trigger_level=str(trigger_level or ""),
        evidence_ref=str(evidence_ref or ""),
        cycle=cycle,
        trace_id=str(trace_id or ""),
        scope=dict(scope or {}),
        magnitude=mag,
        sea_ref=get_sea(str(actuator)),
        ttl_hours=float(VALIDITY_HOURS if ttl_hours is None else ttl_hours),
        rollback_ref=str(rollback_ref or ""),
        cost_quota=dict(cost_quota or {}),
        mode=str(mode),
        strength=str(strength),
        reason_codes=codes,
        created_at=now.isoformat(timespec="seconds"),
        dedupe_key="",
        landable=False,
        landing={},
    )


def set_dedupe_key(contract: SupplyContract, knob: str | None = None) -> str:
    """幂等键：同周期 + 同执行器 + 同触发源 + 同旋钮 只出一张契约。"""
    key = "%s|%s|%s|%s" % (
        contract.cycle,
        contract.actuator,
        contract.trigger_kind,
        knob or "-",
    )
    contract.dedupe_key = key
    return key


# ---------------------------------------------------------------------------
# 校验 / 生命周期 / 台账
# ---------------------------------------------------------------------------
def validate_contract(c: SupplyContract) -> list[str]:
    """返回**违规清单**（空列表 = 合法）。有界性是硬校验：越界即违规，不静默裁剪。"""
    bad: list[str] = []
    if c.actuator not in LBS_ACTUATORS:
        bad.append("actuator_not_in_enum:%s" % c.actuator)
    if c.mode not in LBS_SUPPLY_MODES:
        bad.append("mode_not_in_enum:%s" % c.mode)
    if c.trigger_kind not in LBS_TRIGGER_KINDS:
        bad.append("trigger_kind_not_in_enum:%s" % c.trigger_kind)
    if not str(c.evidence_ref or "").strip():
        bad.append("evidence_ref_missing")
    if not str(c.rollback_ref or "").strip():
        bad.append("rollback_ref_missing")
    if float(c.ttl_hours) <= 0:
        bad.append("ttl_hours_non_positive")
    for code in c.reason_codes:
        if code not in LBS_REASON_CODES:
            bad.append("unknown_reason_code:%s" % code)
    for key in c.cost_quota:
        if key not in COST_QUOTA_KEYS:
            bad.append("unknown_cost_quota_key:%s" % key)

    mag = c.magnitude or {}
    metric = str(mag.get("metric") or "").strip()
    if not metric:
        bad.append("magnitude_metric_missing")
    req = mag.get("requested")
    if not isinstance(req, (int, float)) or isinstance(req, bool):
        bad.append("magnitude_requested_not_numeric")
    else:
        eps_ref = mag.get("epsilon_ref")
        bound_ref = mag.get("bound_ref")
        if eps_ref:
            bound = EPS_REF_BOUNDS.get(str(eps_ref))
            if bound is None:
                bad.append("unknown_epsilon_ref:%s" % eps_ref)
            elif abs(float(req)) > float(bound) + 1e-12:
                bad.append("magnitude_exceeds_epsilon:%s" % eps_ref)
        elif bound_ref:
            fname = str(bound_ref).split(":", 1)[-1]
            bounds = LBS_KNOB_BOUNDS.get(fname)
            if bounds is None:
                bad.append("unknown_bound_ref:%s" % bound_ref)
            elif not (float(bounds[0]) - 1e-12 <= float(req) <= float(bounds[1]) + 1e-12):
                bad.append("magnitude_out_of_knob_bounds:%s" % fname)
        else:
            bad.append("magnitude_unbounded")
    return bad


def is_expired(c: SupplyContract, now: datetime | None = None) -> bool:
    """TTL 判定：过期契约不参与落地（SDD §4.1 ``ttl_hours`` / constants.VALIDITY_HOURS）。"""
    now = now or datetime.now()
    if not c.created_at:
        return True  # 无出生时间 = 无法证明新鲜 -> 按过期（保守）
    try:
        born = datetime.fromisoformat(str(c.created_at))
    except (TypeError, ValueError):
        return True
    return now >= born + timedelta(hours=float(c.ttl_hours))


def landing_allowed(c: SupplyContract, *, mode: str | None = None) -> tuple[bool, str]:
    """落地裁决（SDD §3 硬约束 2/4 + §4.1「sea_ref 未注册不得出动作」）。

    返回 ``(是否允许, 原因码)``。**按策略外层→内层排序**：mode 门最外（M1 恒
    shadow → 恒 MODE_SHADOW_NO_LANDING），SEA 准入闸次之（未注册 -> sea_ref=None，
    控制器会把 ``SEA_UNREGISTERED`` 另写入 ``reason_codes`` 保持可见），TTL 最后。
    """
    eff_mode = str(mode or c.mode)
    if eff_mode not in LBS_SUPPLY_MODES:
        return False, "CONFIG_INVALID"
    if eff_mode == "shadow":
        return False, "MODE_SHADOW_NO_LANDING"
    if c.sea_ref is None:
        return False, "SEA_UNREGISTERED"
    if float(c.ttl_hours) <= 0 or is_expired(c):
        return False, "TTL_EXPIRED"
    if eff_mode == "gray":
        return False, "MODE_GRAY_NOT_ENABLED_M2"
    return False, "MODE_ENFORCE_NOT_ENABLED_M3"


def to_ledger_record(c: SupplyContract) -> dict[str, Any]:
    """台账单行记录（logs/lbsc_supply_ledger.jsonl）。

    必含 SDD §6.3 要求的五要素：contract_id / actuator / magnitude.requested vs
    applied / mode / reason_codes；另带 requested_raw（裁剪前）与 landing 裁决。
    """
    rec = asdict(c)
    rec["sea_registered"] = c.sea_ref is not None
    return rec
