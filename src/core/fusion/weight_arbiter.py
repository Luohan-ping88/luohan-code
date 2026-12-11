"""P0-1 核心：融合权重仲裁器（Pure Core）。

把 ``_legacy_resolve_fusion_weights`` 原四选一 ``if/elif`` 的**隐式优先级抢占**，
替换为**「候选全收 → 单点裁决 → 硬契约校验 → 强制留痕」**的显式数据流。

设计依据：ARCH-PL5-DEEP-AUTOLEARN-2026-10-28 §1.3（架构模式）、§1.4（三种仲裁模式）、
§1.5（A2 可计算判据）、§3.1（类图）、§3.2（核心函数签名）、§3.3（台账 Schema）。

【R-N 硬契约】写死在本模块，验收脚本直接查：
    R-N1: ``strategy_override`` ⇒ identity passthrough，禁止再归一化
          （三分支归一化口径不一致：显式分支有 +1e-12、策略分支不二次归一、
          dynamic 分支无 eps。
          若"顺手"统一加一次 /(sum+1e-12) 会引入 ~1e-16 偏差，摧毁 A3「逐位一致」）
    R-N2: ``learned_delta`` / ``arbitrated`` ⇒ 输出前必须且仅一次 ``w/w.sum()``（无 eps），
          sum<=0 回退锚
    R-N3: |sum(final)-1| <= 1e-9，否则 reject_reason=NORMALIZATION_DRIFT 并回退
    R-N4: min(final) >= cfg.w_min_floor（默认 0.02，对齐 ``_get_dynamic_weights`` 内的
          ``np.maximum(..., 0.02)``），
          否则 reject_reason=VIOLATES_MIN_WEIGHT_FLOOR
    R-N5: |Δ|_inf(final, anchor) <= cfg.max_linf_delta（默认 0.10），否则 clip 到边界并记 CLIPPED

【技术陷阱规避】
    D1 归一化口径不一致        → 严守 R-N1（见上）
    D2 ``_get_dynamic_weights`` 有跨位置副作用（内部先写 ``self._prev_weights``
       再读它）→ ``collect_dynamic_shadow=false`` 时**绝不调用**它，
       否则 ``arbitrated`` 结果会依赖"本周期是否被调过"，破坏可复算性（A6）
    D3 A2 需要"声称已应用"的独立证据 → 由 ``ArbitrationLedger.note_weight_mutation``
       在各学习链改写 ``self.weights`` 的采集点收集，台账内嵌 ``weight_mutations`` 段

【纯函数纪律】本模块除 ``load_config``（显式 IO）与 ``log_discarded``（日志）外，
所有函数均为纯函数：相同输入 ⇒ 相同输出，无隐藏状态，可离线复算。
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

import numpy as np

from src.core.utils.logger import get_logger
from src.core.utils.time_utils import now_utc8

logger = get_logger(__name__)

# ------------------------------------------------------------------ 常量

#: 权重向量顺序。**恒** stacking,hmm,copula,bsts,mamba,itransformer
#: 对齐 ``predict`` 侧 ``weights_used`` 落盘顺序与 ``weight_set_evaluator.MODELS``。
ORDER: tuple[str, ...] = ("stacking", "hmm", "copula", "bsts", "mamba", "itransformer")

#: 模块级作用域占位名。三段式锚点中第二段写它 ⇒ 指「该文件的模块体」而非某个函数。
#: 用途：钉住**模块级常量**（如 ``weight_set_evaluator.RECOMMENDATION_PATH``）的定义处。
MODULE_SCOPE: str = "<module>"

#: 候选源枚举。**恒 7 条，缺失也占位** ⇒ 台账零缺条（A1）。
#: D8：``evaluation_feedback_weights`` 必须与 ``strategy_weights`` 单列，不得合并
#: （两者数值不同且当前无任何仲裁逻辑，合并会重演"竞争权重静默落败"）。
#: 设计文档 §5·T01 表格处写"恒返回 6 条"属 D8 定稿前的旧值，以本常量为准（见 §3.2 / §3.3 示例）。
CANDIDATE_SOURCES: tuple[str, ...] = (
    "explicit_model_weights",  # 原分支：predict(model_weights=...) 非 None 才 available
    "strategy_weights",  # self._strategy_weights（由 apply_strategy_weights 写入）
    "rl_weights",  # rl_optimizer.get_optimal_weights 分支
    "dynamic_weights",  # _get_dynamic_weights，含 pkl基线+regret+ERP+弱模型惩罚
    "weight_set_recommendation",  # P0-4 新增，按 scheme 名重建（D4）
    "applied_strategy_weights",  # _apply_dynamic_weights_if_enabled 双死锁链，P0 恒 DEADLOCK_AB_PAUSED
    "evaluation_feedback_weights",  # D8 新增：models/evaluation_feedback.json → model_weights
)

#: 三种仲裁模式（§1.4）。默认 strategy_override（与 10-27 基线浮点逐位一致 · A3）。
MODES: tuple[str, ...] = ("strategy_override", "learned_delta", "arbitrated")

#: 锚优先级（与原 ``_legacy_resolve_fusion_weights`` 的 if/elif 顺序逐字一致）
ANCHOR_PRIORITY: tuple[str, ...] = (
    "explicit_model_weights",
    "strategy_weights",
    "rl_weights",
    "dynamic_weights",
)

#: mutation source → candidate source 映射（§1.5 A2 勾稽等式）
#: regret/regime/erp 三者的效果最终都汇入 self.weights，而 self.weights 在融合数值上的
#: 唯一读点是 ``_get_dynamic_weights``（``base_weights = [self.weights.get(m) ...]``）
#: ⇒ 统一映射到 dynamic_weights，语义准确。
MUTATION_SOURCE_MAP: dict[str, str] = {
    "regret": "dynamic_weights",
    "regime": "dynamic_weights",
    "experience_replay": "dynamic_weights",
    "applied_strategy_weights": "applied_strategy_weights",
}

#: 台账 schema 常量（§3.3）
LEDGER_SCHEMA: str = "fusion_weight_arbitration.v1"

#: 融合点调用点（§3.3 call_site 字段）。
#: 三段式 ``path::func::symbol``（第二段可与 :data:`MODULE_SCOPE` 组合）。
#: 【2026-11-14 改造】原为硬编码行号快照 —— 会漂。本例原值指向的已不是调用点，
#: 而是 ``if getattr(cfg, "collect_dynamic_shadow", False)`` 这一行。真实调用是
#: ``_resolve_fusion_weights`` 内的 ``_core_resolve(ctx, cfg)``（Core 入口别名）。
CALL_SITE: str = "src/core/models/_predictor_weight_mixin.py::_resolve_fusion_weights::_core_resolve"

#: 日志前缀（§7.1）
LOG_PREFIX: str = "[FUSION-ARB]"

#: 默认配置文件相对仓库根的路径
CONFIG_REL_PATH: str = "config/fusion_arbitration.json"


class ArbitrationError(Exception):
    """仲裁层内部异常。

    Adapter 必须捕获并 fail-closed（回退 ``_legacy_resolve_fusion_weights``），
    **绝不上抛到 ``predict()``**（R3；避免破坏 26/26 与三层自愈 L1/L2/L3）。
    """


# ------------------------------------------------------------------ 小工具


def _repo_root() -> Path:
    """返回仓库根（``F:\\PL5``）。本文件位于 ``src/core/fusion/`` 下，上溯 4 级。"""
    return Path(__file__).resolve().parent.parent.parent.parent


def _env_flag(name: str, default: bool | None = None) -> bool | None:
    """解析布尔型环境变量。

    统一口径（与 ``oc_learning_writeback`` / ``analyze_and_send`` 的同名实现一致）：

    >>> _env_flag("X")            # 未设置
    >>> _env_flag("X", False)     # 未设置且给了默认
    False
    """
    raw = os.environ.get(name, "")
    if raw is None or str(raw).strip() == "":
        return default
    return str(raw).strip().lower() in ("1", "true", "on", "yes")


def _as_vector(weights: Any) -> np.ndarray | None:
    """把 dict / 序列 / ndarray 归一化成 ORDER 顺序的 float64 向量。

    Returns:
        长度 6 的 ``np.ndarray``；无法转换时返回 ``None``。
    """
    if weights is None:
        return None
    try:
        if isinstance(weights, dict):
            vec = np.array([float(weights.get(k, 0.0)) for k in ORDER], dtype=float)
        else:
            arr = np.asarray(list(weights), dtype=float).ravel()
            if arr.size != len(ORDER):
                return None
            vec = arr.astype(float)
    except Exception:
        return None
    if vec.size != len(ORDER) or not np.all(np.isfinite(vec)):
        return None
    return vec


def _as_dict(weights: Any) -> dict[str, float]:
    """把向量/dict 转成 ORDER 顺序的 dict（落盘用）。"""
    vec = _as_vector(weights)
    if vec is None:
        return {}
    return {k: round(float(v), 6) for k, v in zip(ORDER, vec)}


def _first_float(d: dict, keys: tuple[str, ...], default: float | None) -> float | None:
    for k in keys:
        if k in d and d[k] is not None:
            try:
                return float(d[k])
            except (TypeError, ValueError):
                continue
    return default


def _first_int(d: dict, keys: tuple[str, ...], default: int) -> int:
    for k in keys:
        if k in d and d[k] is not None:
            try:
                return int(d[k])
            except (TypeError, ValueError):
                continue
    return default


def _uniq_mutations_by_source(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """按 ``source`` 去重（保序，保留首次出现的那条）。

    A2 勾稽（``to_ledger_record`` 内）对**每条** mutation 跑一次
    ``np.array_equal``，但判定结果只取决于 ``source → candidate`` 映射与
    ``candidate.adopted``，与"第几次施加"无关 ⇒ 逐条循环是纯重复计算
    （2026-11-14 实测单周期 3604 条 ⇒ 3604 次数组比较）。
    """
    seen: set[str] = set()
    out: list[dict[str, Any]] = []
    for m in items or []:
        src = str(m.get("source"))
        if src in seen:
            continue
        seen.add(src)
        out.append(m)
    return out


def _aggregate_mutations(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """把逐次 ``weight_mutation`` 条目压成**按来源聚合**的视图（落盘用）。

    同一 ``(source, from_line, delta_linf)`` 的多次施加合并为 1 条，附
    ``count`` / ``first_at`` / ``last_at``。对 A2 判据无损：同一周期内 delta 由
    同一份学习产物决定，逐次条目除 ``at`` 外完全相同。

    实证（2026-11-14）：单周期 185 条台账中，末条携带 3604 条 mutation
    （``regret`` 1802 + ``experience_replay`` 1802）⇒ 单条 783 KB、单日 68 MB，
    且随 predict 次数呈 **O(N²)** 增长；聚合后同一条降至 2 条（<700 B）。
    """
    order: list[tuple[Any, Any, Any]] = []
    agg: dict[tuple[Any, Any, Any], dict[str, Any]] = {}
    for m in items or []:
        key = (str(m.get("source")), m.get("from_line"), m.get("delta_linf"))
        rec = agg.get(key)
        if rec is None:
            rec = {
                "source": key[0],
                "delta_linf": key[2],
                "from_line": key[1],
                "applied_log": m.get("applied_log") or "",
                "count": 0,
                "first_at": m.get("at"),
                "last_at": m.get("at"),
            }
            agg[key] = rec
            order.append(key)
        rec["count"] = int(rec["count"]) + 1
        if m.get("at"):
            rec["last_at"] = m.get("at")
    return [agg[k] for k in order]


def log_discarded(source: str, bypassed_by: str, weights: Any) -> None:
    """【R3 硬条款·禁止无声丢弃】任何学习产物写入 ``self.weights`` 后若被下游旁路，
    必须打**与"已应用"同级别（INFO）**的 DISCARDED 留痕，含「被谁旁路」。

    日志格式：``[FUSION-ARB] DISCARDED source={source} bypassed_by={bypassed_by} w={...}``
    使 ``applied`` 与 ``discarded`` 计数可对账（A2 的形式化基础，判据 P-1）。

    实证痛点：10-28 周期 2466 条「应用 regret 权重」INFO 无一条标记 discarded ⇒
    两版审计报告同时误判为「已打通」。
    """
    try:
        logger.info(
            "%s DISCARDED source=%s bypassed_by=%s w=%s",
            LOG_PREFIX,
            source,
            bypassed_by,
            _as_dict(weights),
        )
    except Exception:  # 留痕自身绝不阻断预测（R3）
        pass


# ------------------------------------------------------------------ 配置


@dataclass
class ArbitrationConfig:
    """仲裁层配置（§3.1 / §3.5）。

    优先级（§7.2）：``PL5_FUSION_ARB_*`` 环境变量 > ``config/fusion_arbitration.json``
    > :meth:`default`（**fail-closed 兜底**）。

    ``default()`` 即 fail-closed：``enabled=False``、``mode="strategy_override"``、
    ``collect_dynamic_shadow=False``、``weight_set_apply=False``。
    """

    enabled: bool = False
    mode: str = "strategy_override"
    collect_dynamic_shadow: bool = False
    weight_set_apply: bool = False

    q_threshold: float = 0.05
    perm_threshold: float = 0.01
    perm_is_hard_gate: bool = False
    stable_windows_required: int = 2
    freshness_limit_hours: int = 720

    w_min_floor: float = 0.02
    max_abs_delta: float = 0.05
    max_linf_delta: float = 0.10

    w_q: float = 0.5
    w_stab: float = 0.3
    w_fresh: float = 0.2
    min_score_margin: float = 0.15

    ledger_enabled: bool = True
    ledger_dir: str = "logs"
    ledger_filename_template: str = "fusion_weight_arbitration_{cycle}.jsonl"
    ledger_fsync: bool = True

    candidate_sources: dict[str, bool] = field(default_factory=dict)

    # ---- 构造 ----

    @classmethod
    def default(cls) -> "ArbitrationConfig":
        """fail-closed 默认值（L3 代码内建兜底，§7.2）。

        ``enabled=False`` ⇒ 走 ``_legacy_resolve_fusion_weights``（A9 档 1 回滚）。
        """
        return cls(
            enabled=False,
            mode="strategy_override",
            collect_dynamic_shadow=False,
            weight_set_apply=False,
            q_threshold=0.05,
            perm_threshold=0.01,
            perm_is_hard_gate=False,
            stable_windows_required=2,
            freshness_limit_hours=720,
            w_min_floor=0.02,
            max_abs_delta=0.05,
            max_linf_delta=0.10,
            w_q=0.5,
            w_stab=0.3,
            w_fresh=0.2,
            min_score_margin=0.15,
            ledger_enabled=True,
            ledger_dir="logs",
            ledger_filename_template="fusion_weight_arbitration_{cycle}.jsonl",
            ledger_fsync=True,
            candidate_sources={s: True for s in CANDIDATE_SOURCES},
        )

    @classmethod
    def from_dict(cls, d: dict | None) -> "ArbitrationConfig":
        """从配置字典构造。**未知键忽略，类型非法回落默认值，绝不抛异常**。"""
        base = cls.default()
        if not isinstance(d, dict) or not d:
            return base

        def _b(key: str, cur: bool) -> bool:
            v = d.get(key, None)
            return cur if v is None else bool(v)

        mode = str(d.get("mode", base.mode) or base.mode).strip()
        if mode not in MODES:
            mode = base.mode

        bounds = d.get("bounds") if isinstance(d.get("bounds"), dict) else {}
        scoring = d.get("arbitrated_scoring") if isinstance(d.get("arbitrated_scoring"), dict) else {}
        ledger = d.get("ledger") if isinstance(d.get("ledger"), dict) else {}
        ws = d.get("weight_set") if isinstance(d.get("weight_set"), dict) else {}

        # 【R3】weight_set.apply 是影子开关：默认 False（铁律 3 · 影子一律不碰 p_final）
        apply_switch = _safe_bool(ws.get("apply"))

        srcs = dict(base.candidate_sources)
        raw_srcs = d.get("candidate_sources")
        if isinstance(raw_srcs, dict):
            for k, v in raw_srcs.items():
                if k in CANDIDATE_SOURCES:
                    srcs[k] = bool(v)

        return cls(
            enabled=_b("enabled", base.enabled),
            mode=mode,
            collect_dynamic_shadow=_b("collect_dynamic_shadow", base.collect_dynamic_shadow),
            weight_set_apply=base.weight_set_apply if apply_switch is None else apply_switch,
            # 【A7】门限沿用既有值（config/scheduler_config_v8.json:65/66 与
            # src/core/self_learn_guidance/constants.py FDR_ALPHA=0.05 同值），diff = 0。
            q_threshold=_num(ws, "q_threshold", base.q_threshold),
            perm_threshold=_num(ws, "perm_threshold", base.perm_threshold),
            perm_is_hard_gate=(
                base.perm_is_hard_gate
                if _safe_bool(ws.get("perm_is_hard_gate")) is None
                else bool(_safe_bool(ws.get("perm_is_hard_gate")))
            ),
            stable_windows_required=int(_num(ws, "stable_windows_required", base.stable_windows_required)),
            freshness_limit_hours=int(_num(ws, "freshness_limit_hours", base.freshness_limit_hours)),
            w_min_floor=_num(bounds, "w_min_floor", base.w_min_floor),
            max_abs_delta=_num(bounds, "max_abs_delta", base.max_abs_delta),
            max_linf_delta=_num(bounds, "max_linf_delta", base.max_linf_delta),
            w_q=_num(scoring, "w_q", base.w_q),
            w_stab=_num(scoring, "w_stab", base.w_stab),
            w_fresh=_num(scoring, "w_fresh", base.w_fresh),
            min_score_margin=_num(scoring, "min_score_margin", base.min_score_margin),
            ledger_enabled=(
                base.ledger_enabled if _safe_bool(ledger.get("enabled")) is None else bool(_safe_bool(ledger.get("enabled")))
            ),
            ledger_dir=(str(ledger.get("dir")) or base.ledger_dir),
            ledger_filename_template=(str(ledger.get("filename_template")) or base.ledger_filename_template),
            ledger_fsync=(
                base.ledger_fsync if _safe_bool(ledger.get("fsync")) is None else bool(_safe_bool(ledger.get("fsync")))
            ),
            candidate_sources=srcs,
        )


def _safe_float(v: Any) -> float | None:
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _safe_bool(v: Any) -> bool | None:
    """三态解析：``True`` / ``False`` / ``None``（键缺失或类型非法 ⇒ ``None``）。"""
    if v is None:
        return None
    return bool(v)


def _num(d: dict, key: str, default: float) -> float:
    """从子段字典取数值；缺失/非法 ⇒ 回落默认值（**绝不抛异常**，R3）。"""
    v = _safe_float(d.get(key)) if isinstance(d, dict) else None
    return default if v is None else v


def load_config(path: Path | None = None) -> ArbitrationConfig:
    """读 ``config/fusion_arbitration.json``。

    优先级（§7.2）：``PL5_FUSION_ARB_*`` 环境变量 > 配置文件 > :meth:`ArbitrationConfig.default`。
    **配置缺失/损坏 ⇒ 返回 ``default()``（fail-closed），绝不抛异常**（R3）。

    Args:
        path: 显式配置路径；为 ``None`` 时用 ``<repo_root>/config/fusion_arbitration.json``。

    Returns:
        解析后的 :class:`ArbitrationConfig`。
    """
    cfg = ArbitrationConfig.default()
    p = Path(path) if path is not None else (_repo_root() / CONFIG_REL_PATH)
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            cfg = ArbitrationConfig.from_dict(raw)
    except FileNotFoundError:
        logger.info("%s 配置文件缺失(%s)，使用 default()(fail-closed: enabled=False)", LOG_PREFIX, p)
    except Exception as exc:  # 配置损坏一律 fail-closed，绝不阻断预测
        logger.warning("%s 配置文件解析失败(%s)：%r，使用 default()", LOG_PREFIX, p, exc)

    # L1 环境变量最高优先级（§7.2）
    _en = _env_flag("PL5_FUSION_ARB_ENABLED")
    if _en is not None:
        cfg.enabled = _en
    _mode = os.environ.get("PL5_FUSION_ARB_MODE", "").strip()
    if _mode in MODES:
        cfg.mode = _mode
    elif _mode:
        logger.warning("%s PL5_FUSION_ARB_MODE=%r 非法，忽略", LOG_PREFIX, _mode)
    _lg = _env_flag("PL5_FUSION_ARB_LEDGER")
    if _lg is not None:
        cfg.ledger_enabled = _lg
    return cfg


# ------------------------------------------------------------------ 数据结构


@dataclass
class FusionCandidate:
    """单个融合权重候选源（§3.1 / §3.3 candidates[]）。"""

    source: str
    available: bool = False
    unavailable_reason: str | None = None
    weights: np.ndarray | None = None
    evidence: dict[str, Any] = field(default_factory=dict)
    scheme: str | None = None
    gate: dict[str, Any] | None = None
    notes: str = ""
    adopted: bool = False
    adopted_as: str | None = None  # final / anchor / delta_component
    reject_reason: str | None = None

    def to_ledger(self) -> dict[str, Any]:
        """序列化成台账 ``candidates[]`` 单条（§3.3）。"""
        out: dict[str, Any] = {
            "source": self.source,
            "available": bool(self.available),
            "unavailable_reason": self.unavailable_reason,
            "weights": _as_dict(self.weights) if self.weights is not None else None,
            "adopted": bool(self.adopted),
            "adopted_as": self.adopted_as,
            "reject_reason": self.reject_reason,
            "evidence": dict(self.evidence),
        }
        if self.scheme is not None:
            out["scheme"] = self.scheme
        if self.gate is not None:
            out["gate"] = dict(self.gate)
        if self.notes:
            out["notes"] = self.notes
        return out


@dataclass
class RejectedCandidate:
    """被拒候选（§3.1）。``reason_code`` 非空是 A2 成立的必要条件。"""

    source: str
    reason_code: str
    detail: str = ""

    def to_ledger(self) -> dict[str, Any]:
        return {"source": self.source, "reason_code": self.reason_code, "detail": self.detail}


@dataclass
class ArbitrationDecision:
    """一次仲裁的完整结论（§3.1）。"""

    final_weights: np.ndarray | None
    mode: str
    anchor_source: str
    bit_identical_to_anchor: bool
    adopted: list[FusionCandidate] = field(default_factory=list)
    rejected: list[RejectedCandidate] = field(default_factory=list)
    delta_attribution: list[dict[str, Any]] = field(default_factory=list)
    anchor_weights: np.ndarray | None = None
    normalization: dict[str, Any] = field(default_factory=dict)
    contract_failures: list[str] = field(default_factory=list)
    candidates: list[FusionCandidate] = field(default_factory=list)
    notes: str = ""

    # ---- 序列化 ----

    def to_ledger_record(
        self,
        cycle: str,
        period: int | None,
        pos: str,
        mutations: list[dict[str, Any]] | None = None,
        discarded: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """产出台账一行（§3.3）。

        Args:
            cycle: ``YYYY-MM-DD``，与 ``logs/final_prediction.json`` 的 cycle_date 同口径。
            period: 预测目标期号。
            pos: ``wan/qian/bai/shi/ge`` 之一。
            mutations: 周期级 ``self.weights`` 真实改写来源集合（采集点见 ``ArbitrationLedger``）。
            discarded: 由 Adapter 在仲裁后按真实 ``bypassed_by`` 生成的丢弃留痕。

        Returns:
            可 JSON 序列化的台账记录。
        """
        mutations = list(mutations or [])
        # 累计真实施加次数（``applied_count`` 的语义基准，必须用未去重的原始长度）。
        raw_total = len(mutations)
        # 同一 source 的多次施加对 A2 判定等价（结果只取决于 by_source/adopted），
        # 逐条循环 ⇒ O(N²) 次 np.array_equal。去重只影响"判定次数"，不影响结论。
        uniq_mut = _uniq_mutations_by_source(mutations)
        discarded = list(discarded or [])
        by_source: dict[str, FusionCandidate] = {c.source: c for c in self.candidates}

        # ── A2 勾稽等式（§1.5）────────────────────────────────────────────
        silent_bypass = False
        unmapped: list[str] = []
        accounted = 0
        for m in uniq_mut:
            src = MUTATION_SOURCE_MAP.get(str(m.get("source")))
            if src is None:
                unmapped.append(str(m.get("source")))
                silent_bypass = True
                continue
            cand = by_source.get(src)
            if cand is None:
                unmapped.append(src)
                silent_bypass = True
                continue
            adopted_and_equal = (
                cand.adopted
                and cand.weights is not None
                and self.final_weights is not None
                and np.array_equal(np.asarray(cand.weights, dtype=float), np.asarray(self.final_weights, dtype=float))
            )
            if adopted_and_equal:
                accounted += 1  # 真实采纳 ⇒ 已交代，无需 DISCARDED 留痕
                continue
            if (not cand.adopted) and cand.reject_reason:
                accounted += 1  # 被拒但留痕 ⇒ 已交代（判据 P-2）
                continue
            silent_bypass = True

        src_counts: dict[str, int] = {}
        for _m in mutations:
            _s = str(_m.get("source"))
            src_counts[_s] = src_counts.get(_s, 0) + 1
        mut_sources = list(src_counts.keys())
        rec: dict[str, Any] = {
            "schema": LEDGER_SCHEMA,
            "ts": now_utc8().isoformat(),
            "cycle": cycle,
            "target_period": int(period) if period is not None else None,
            "position": pos,
            "call_site": CALL_SITE,
            "mode": self.mode,
            "anchor_source": self.anchor_source,
            "final_weights": _as_dict(self.final_weights),
            "bit_identical_to_anchor": bool(self.bit_identical_to_anchor),
            "normalization": dict(self.normalization),
            "weight_mutations": _aggregate_mutations(mutations),
            "mutation_count_total": raw_total,
            "discarded": discarded,
            "candidates": [c.to_ledger() for c in self.candidates],
            "delta_attribution": list(self.delta_attribution),
            "contract_failures": list(self.contract_failures),
            "a2_invariant": {
                "silent_bypass": silent_bypass,
                "mutate_sources": mut_sources,
                "mutation_source_counts": src_counts,
                "unmapped_sources": sorted(set(unmapped)),
                "applied_count": raw_total,
                "discarded_count": accounted,
            },
            "ledger_error": None,
        }
        if self.notes:
            rec["notes"] = self.notes
        return rec


@dataclass
class FusionContext:
    """仲裁所需的全部上下文（由 Thin Adapter 采集，§3.1）。

    所有入参**由外部注入**，Core 内零 IO、零全局状态 ⇒ 可离线复算（A6）。
    """

    position: str = ""
    explicit_weights: Any = None
    strategy_weights: Any = None

    rl_available: bool = False
    rl_getter: Callable[[], Any] | None = None

    #: 惰性 getter。**默认不被调用**（D2：``_get_dynamic_weights`` 会写 ``self._prev_weights``）
    dynamic_getter: Callable[[], Any] | None = None
    #: Adapter 已算好的动态权重（避免重复副作用）；非空时优先于 dynamic_getter
    dynamic_weights: Any = None

    probes: dict[str, Any] = field(default_factory=dict)
    predictor: Any = None

    #: D4：``models/weight_set_recommendation.json`` 全量内容（T05 接线前由 dict 注入）
    weight_set_recommendation: dict[str, Any] | None = None
    #: ``applied_strategy_weights`` 权重 dict；``ab_active`` 为 A/B 护栏状态
    applied_strategy_weights: dict[str, float] | None = None
    ab_active: bool = False
    #: D8：``models/evaluation_feedback.json → model_weights``
    evaluation_feedback_weights: dict[str, float] | None = None
    #: ``learned_delta`` 模式的 delta 分量：``[(source, np.ndarray|dict), ...]``
    delta_components: list[tuple[str, Any]] = field(default_factory=list)

    cycle: str = ""
    target_period: int | None = None


# ------------------------------------------------------------------ 仲裁器


class FusionWeightArbiter:
    """融合权重仲裁器（Pure Core，无 IO、无全局状态）。"""

    def __init__(self, cfg: ArbitrationConfig) -> None:
        self._cfg: ArbitrationConfig = cfg or ArbitrationConfig.default()
        #: 最近一次 :meth:`collect_candidates` 的上下文（供 ``learned_delta`` 取 delta 分量）
        self._ctx: FusionContext | None = None

    # ---------------------------------------------------------------- 候选收集

    def collect_candidates(self, ctx: FusionContext) -> list[FusionCandidate]:
        """无条件收集全部候选（**fail-open**：单个源异常 ⇒ 该源 ``available=False`` +
        ``unavailable_reason="SOURCE_EXCEPTION:..."``，不影响其余源）。

        Returns:
            长度恒 == ``len(CANDIDATE_SOURCES)``（=7）的候选列表 —— 源固定、缺失也占位，
            保证台账**零缺条**（A1）。

        ⚠ D2：``mode==strategy_override`` 且 ``collect_dynamic_shadow=False`` 时，
              **绝不调用** ``ctx.dynamic_getter``（``_get_dynamic_weights`` 会写 ``self._prev_weights``）。
        ⚠ D8：``evaluation_feedback_weights`` 必须作为独立候选入册，不得与
              ``strategy_weights`` 合并。
        """
        out: list[FusionCandidate] = []
        self._ctx = ctx
        for src in CANDIDATE_SOURCES:
            try:
                cand = self._collect_one(src, ctx)
            except Exception as exc:  # fail-open：单源异常不拖垮整轮留痕
                cand = FusionCandidate(
                    source=src,
                    available=False,
                    unavailable_reason=f"SOURCE_EXCEPTION:{type(exc).__name__}",
                    reject_reason="SOURCE_EXCEPTION",
                    evidence={"error": repr(exc)},
                )
            if not self._cfg.candidate_sources.get(src, True):
                cand.available = False
                cand.unavailable_reason = "DISABLED_BY_CONFIG"
                cand.reject_reason = "DISABLED_BY_CONFIG"
            # 【不变式】reject_reason / unavailable_reason 至少有一个非 null（§7.3）
            if cand.reject_reason is None and not cand.adopted:
                cand.reject_reason = cand.unavailable_reason or "NOT_EVALUATED"
            out.append(cand)
        return out

    def _collect_one(self, source: str, ctx: FusionContext) -> FusionCandidate:
        """收集单个候选源。"""
        if source == "explicit_model_weights":
            return self._c_explicit(ctx)
        if source == "strategy_weights":
            return self._c_strategy(ctx)
        if source == "rl_weights":
            return self._c_rl(ctx)
        if source == "dynamic_weights":
            return self._c_dynamic(ctx)
        if source == "weight_set_recommendation":
            return self._c_weight_set(ctx)
        if source == "applied_strategy_weights":
            return self._c_applied_strategy(ctx)
        if source == "evaluation_feedback_weights":
            return self._c_evaluation_feedback(ctx)
        raise ArbitrationError(f"未知候选源: {source}")

    # -- 各源 --

    def _c_explicit(self, ctx: FusionContext) -> FusionCandidate:
        vec = _as_vector(ctx.explicit_weights)
        if vec is None:
            return FusionCandidate(
                source="explicit_model_weights",
                available=False,
                unavailable_reason="ARG_IS_NONE",
                reject_reason="NOT_PROVIDED_BY_CALLER",
                evidence={"call_site": CALL_SITE},
            )
        # 【A3 逐位等价·必修】原显式分支在**构造**权重时就做了
        # ``w / (w.sum() + 1e-12)``；该步属"候选构造"而非"仲裁"。
        # 若不在采集端复现，显式权重锚会与基线相差 ~1e-13（实测 0.3 → 0.2999999999997），
        # 破坏 A3。R-N1「禁止再归一化」约束的是**仲裁阶段**的二次归一，不豁免此处。
        with np.errstate(invalid="ignore", divide="ignore"):
            vec = vec / (np.sum(vec) + 1e-12)
        return FusionCandidate(
            source="explicit_model_weights",
            available=True,
            weights=vec,
            evidence={
                "call_site": CALL_SITE,
                "note": "predict(model_weights=...) 显式传入，原最高优先级分支",
                "normalized_as_legacy": "w/(w.sum()+1e-12)  ← 原显式分支构造端逐字复现",
            },
        )

    def _c_strategy(self, ctx: FusionContext) -> FusionCandidate:
        """采集 ``self._strategy_weights``。

        evidence 里的三个锚点全部为三段式 ``path::func::symbol``（**值不含行号**）：
          * ``set_at``  —— 写入/归一化 ``self._strategy_weights`` 的地方；
          * ``guard``   —— 生产侧把它灌进预测器的注入点；
          * ``note``    —— 纯符号描述的自由文本（不含任何行号）。
        """
        vec = _as_vector(ctx.strategy_weights)
        if vec is None:
            return FusionCandidate(
                source="strategy_weights",
                available=False,
                unavailable_reason="STRATEGY_WEIGHTS_NONE",
                reject_reason="STRATEGY_NOT_SET",
                evidence={
                    "set_at": (
                        "src/core/models/_predictor_weight_mixin.py"
                        "::apply_strategy_weights::_strategy_weights"
                    ),
                },
            )
        return FusionCandidate(
            source="strategy_weights",
            available=True,
            weights=vec,
            evidence={
                "set_at": (
                    "src/core/models/_predictor_weight_mixin.py"
                    "::apply_strategy_weights::_strategy_weights"
                ),
                "guard": (
                    "src/app/auto_scheduler_v8.py"
                    "::_apply_selected_strategy_to_predictor::apply_strategy_weights"
                ),
                "note": "深度策略优化选中；已在 apply_strategy_weights 内归一化（sum=1）",
            },
        )

    def _c_rl(self, ctx: FusionContext) -> FusionCandidate:
        """采集 RL 权重。

        evidence 为三段式符号引用（**值不含行号**）：
          * ``guard``  —— ``_resolve_fusion_weights`` 内 ``_rl_ok`` 的可用性判定；
          * ``reader`` —— 真正读取 RL 权重的调用（``get_optimal_weights``）。
        """
        if not ctx.rl_available or ctx.rl_getter is None:
            return FusionCandidate(
                source="rl_weights",
                available=False,
                unavailable_reason="RL_NOT_TRAINED",
                reject_reason="RL_NOT_AVAILABLE",
                evidence={
                    "guard": "src/core/models/_predictor_weight_mixin.py::_resolve_fusion_weights::_rl_ok",
                },
            )
        vec = _as_vector(ctx.rl_getter())
        if vec is None:
            return FusionCandidate(
                source="rl_weights",
                available=False,
                unavailable_reason="RL_RETURNED_INVALID",
                reject_reason="RL_NOT_AVAILABLE",
                evidence={
                    "guard": "src/core/models/_predictor_weight_mixin.py::_resolve_fusion_weights::_rl_ok",
                },
            )
        return FusionCandidate(
            source="rl_weights",
            available=True,
            weights=vec,
            evidence={
                "reader": (
                    "src/core/models/_predictor_weight_mixin.py"
                    "::_resolve_fusion_weights::get_optimal_weights"
                ),
            },
        )

    def _c_dynamic(self, ctx: FusionContext) -> FusionCandidate:
        """D2：本方法是 ``_get_dynamic_weights`` 的**唯一调用门**。

        默认 ``collect_dynamic_shadow=False`` ⇒ 直接占位返回，绝不触碰
        ``self._prev_weights``（``_get_dynamic_weights`` 内部先写后读）。
        """
        evidence = {
            "read_point": (
                "src/core/models/_predictor_weight_mixin.py::_get_dynamic_weights::weights"
            ),
            "define_at": (
                "src/core/models/enhanced_predictor.py"
                "::EnhancedPL5Predictor.__init__::weights"
            ),
            "note": (
                "self.weights 已被 regret/regime/experience_replay 三条学习链改写，但 "
                "_get_dynamic_weights 是其在融合数值上的唯一读点（base_weights 取值）；"
                "本模式未调用 ⇒ 每轮计算、每轮作废（A2 病灶）"
            ),
        }
        # 【A3 逐位等价·必修】原 dynamic 分支尾部 `weights = weights / weights.sum()`
        # （**无 eps**）。该归一化属"候选构造"，不在采集端复现则 dynamic 锚与基线相差
        # ~1e-16~1e-13（仅在 _get_dynamic_weights 恰好返回 sum==1.0 时才偶然相等）。
        def _legacy_norm(v: np.ndarray) -> np.ndarray:
            with np.errstate(invalid="ignore", divide="ignore"):
                return v / np.sum(v)

        if ctx.dynamic_weights is not None:
            vec = _as_vector(ctx.dynamic_weights)
            if vec is not None:
                return FusionCandidate(
                    source="dynamic_weights",
                    available=True,
                    weights=_legacy_norm(vec),
                    evidence={**evidence, "collected_via": "ctx.dynamic_weights",
                              "normalized_as_legacy": "w/w.sum()  ← 原 dynamic 分支尾部逐字复现"},
                )
        if not self._cfg.collect_dynamic_shadow or ctx.dynamic_getter is None:
            reason = (
                "NOT_COLLECTED_IN_STRATEGY_OVERRIDE"
                if self._cfg.mode == "strategy_override"
                else "DYNAMIC_SHADOW_DISABLED"
            )
            if ctx.dynamic_getter is None:
                reason = "DYNAMIC_GETTER_ABSENT"
            return FusionCandidate(
                source="dynamic_weights",
                available=False,
                unavailable_reason=reason,
                reject_reason="MODE_STRATEGY_OVERRIDE_SHADOWS_DYNAMIC",
                evidence=evidence,
            )
        vec = _as_vector(ctx.dynamic_getter())
        if vec is None:
            return FusionCandidate(
                source="dynamic_weights",
                available=False,
                unavailable_reason="DYNAMIC_RETURNED_INVALID",
                reject_reason="MODE_STRATEGY_OVERRIDE_SHADOWS_DYNAMIC",
                evidence=evidence,
            )
        return FusionCandidate(
            source="dynamic_weights",
            available=True,
            weights=_legacy_norm(vec),
            evidence={**evidence, "collected_via": "ctx.dynamic_getter（有副作用，仅影子模式调用）",
                      "normalized_as_legacy": "w/w.sum()  ← 原 dynamic 分支尾部逐字复现"},
        )

    def _c_weight_set(self, ctx: FusionContext) -> FusionCandidate:
        """P0-4 影子候选：按 scheme 名重建（D4 —— 产物 candidates[] 不含 weights 字段）。

        evidence 里的锚点同样为三段式符号引用（**不含行号**）：
          * ``producer``   —— 产物路径常量的定义处（模块级常量 ⇒ 第二段用 ``<module>``）；
          * ``rebuilt_by`` —— 方案变换函数 ``default_schemes``。
        """
        producer_ref = (
            "src/core/evaluation/weight_set_evaluator.py"
            f"::{MODULE_SCOPE}::RECOMMENDATION_PATH"
        )
        rec = ctx.weight_set_recommendation
        if not isinstance(rec, dict) or not rec:
            return FusionCandidate(
                source="weight_set_recommendation",
                available=False,
                unavailable_reason="FILE_MISSING",
                reject_reason="RECOMMENDATION_ABSENT",
                evidence={"producer": producer_ref},
                notes="T05 接线前恒为占位（本任务不读真实文件）",
            )
        cands = rec.get("candidates") or []
        rec_blk = rec.get("recommendation") or {}
        scheme = str(rec_blk.get("best_by_nll") or rec_blk.get("best") or "")
        if not scheme and isinstance(cands, list) and cands:
            scheme = str(cands[0].get("scheme") or "")
        entry: dict[str, Any] = {}
        for c in cands if isinstance(cands, list) else []:
            if isinstance(c, dict) and str(c.get("scheme")) == scheme:
                entry = c
                break
        anchor_source, anchor_vec = self._anchor_vector(ctx)
        rebuilt = self.rebuild_weight_set(anchor_vec, scheme) if anchor_vec is not None else None
        if rebuilt is None:
            return FusionCandidate(
                source="weight_set_recommendation",
                available=False,
                unavailable_reason="SCHEME_UNRECOGNIZED",
                reject_reason="SCHEME_REBUILD_FAILED",
                scheme=scheme or None,
                evidence={
                    "producer": producer_ref,
                    "anchor_source": anchor_source,
                },
            )
        vec = _as_vector([rebuilt[k] for k in ORDER])
        gate = self.gate_weight_set(rec, entry, self._cfg)
        cand = FusionCandidate(
            source="weight_set_recommendation",
            available=True,
            weights=vec,
            scheme=scheme or None,
            gate=gate,
            evidence={
                "producer": producer_ref,
                "rebuilt_by": "src/core/evaluation/weight_set_evaluator.py::default_schemes",
                "anchor_source": anchor_source,
                "generated_at": rec.get("generated_at"),
            },
            notes=(
                "perm_p 仅作 evidence 如实记录、不设硬门（对齐 PRD P0-4 双门定义）；"
                "beats_uniform=false 符合 i.i.d. 稳态预期（R2）"
            ),
        )
        if gate.get("verdict") != "APPLIED":
            cand.reject_reason = "SHADOW_MODE_DEFAULT"
        return cand

    def _c_applied_strategy(self, ctx: FusionContext) -> FusionCandidate:
        # 【2026-11-14】原为硬编码行号快照：实测已漂到无关代码（现该行是概率裁剪的
        # ``continue``）。改为 path::func::symbol 三段式——符号稳定，且存在性由
        # tests/test_fusion_arbitration.py 自校验。
        # 这两条 evidence 会写进融合仲裁台账，用途是"事后取证时指回代码"；行号指向无关
        # 代码 ⇒ 取证链静默失真，因此不能当作普通注释对待。
        evidence = {
            "guard_site": "src/core/models/enhanced_predictor.py::_apply_dynamic_weights_if_enabled::_phase2_ab_active",
            "freshness_site": "src/core/models/enhanced_predictor.py::_apply_dynamic_weights_if_enabled::_is_evidence_fresh",
            "ab_active": bool(ctx.ab_active),
        }
        if ctx.applied_strategy_weights is None:
            return FusionCandidate(
                source="applied_strategy_weights",
                available=False,
                unavailable_reason="DEADLOCK_AB_PAUSED",
                reject_reason="AB_NOT_RUNNING_AND_EVIDENCE_STALE",
                evidence=evidence,
                notes="双死锁：A/B 未 RUNNING（_phase2_ab_active）+ 30 天证据新鲜度（_is_evidence_fresh）；P0 起由仲裁层统一管理（Q5 建议 c）",
            )
        if not ctx.ab_active:
            return FusionCandidate(
                source="applied_strategy_weights",
                available=False,
                unavailable_reason="DEADLOCK_AB_PAUSED",
                reject_reason="AB_NOT_RUNNING_AND_EVIDENCE_STALE",
                evidence=evidence,
                notes="A/B 实验未处于 RUNNING（_phase2_ab_active() 为 False）⇒ 拦截，treatment 不进生产 predict",
            )
        vec = _as_vector(ctx.applied_strategy_weights)
        if vec is None:
            return FusionCandidate(
                source="applied_strategy_weights",
                available=False,
                unavailable_reason="PAYLOAD_INVALID",
                reject_reason="AB_PAYLOAD_INVALID",
                evidence=evidence,
            )
        return FusionCandidate(source="applied_strategy_weights", available=True, weights=vec, evidence=evidence)

    def _c_evaluation_feedback(self, ctx: FusionContext) -> FusionCandidate:
        """D8：与 ``strategy_weights`` 数值不同且当前无任何仲裁逻辑，必须单列入册。"""
        vec = _as_vector(ctx.evaluation_feedback_weights)
        if vec is None:
            return FusionCandidate(
                source="evaluation_feedback_weights",
                available=False,
                unavailable_reason="FILE_MISSING",
                reject_reason="EVALUATION_FEEDBACK_ABSENT",
                evidence={"producer": "models/evaluation_feedback.json"},
            )
        return FusionCandidate(
            source="evaluation_feedback_weights",
            available=True,
            weights=vec,
            evidence={
                "producer": "models/evaluation_feedback.json",
                # 【2026-11-14】原为硬编码行号区间：实测已漂到 O-101 影子臂退化检测
                # （_deg_gap 计算）。真实读取点是 task_learning_contract 函数体里的一次
                # ``_read("evaluation_feedback")``，函数名已足够定位，故只到函数级
                # （三段式的 symbol 段留空 —— 二段式合法）。
                "reader_site": "src/app/_scheduler_task_handlers.py::task_learning_contract",
                "reader_path": "main_chain_contract",
                "note": (
                    "D8：与 strategy_weights 数值不同且无仲裁；当前仅进 strategy_report→"
                    "SuperLearningCoordinator 契约观测，不进 p_fused"
                ),
            },
        )

    # ---------------------------------------------------------------- 锚

    def _anchor_vector(self, ctx: FusionContext) -> tuple[str | None, np.ndarray | None]:
        """按 ``ANCHOR_PRIORITY`` 取锚向量（不触发任何副作用）。"""
        table: dict[str, Any] = {
            "explicit_model_weights": ctx.explicit_weights,
            "strategy_weights": ctx.strategy_weights,
            "dynamic_weights": ctx.dynamic_weights,
        }
        for src in ANCHOR_PRIORITY:
            if src == "rl_weights":
                continue  # RL 需副作用/训练态，不作重建锚
            vec = _as_vector(table.get(src))
            if vec is not None:
                return src, vec
        return None, None

    @staticmethod
    def _pick_anchor(cands: list[FusionCandidate]) -> FusionCandidate | None:
        """按 ``ANCHOR_PRIORITY`` 从候选集中挑锚（与 legacy if/elif 顺序逐字一致）。"""
        by_source = {c.source: c for c in cands}
        for src in ANCHOR_PRIORITY:
            c = by_source.get(src)
            if c is not None and c.available and c.weights is not None:
                return c
        return None

    # ---------------------------------------------------------------- 裁决

    def arbitrate(self, cands: list[FusionCandidate]) -> ArbitrationDecision:
        """按 ``cfg.mode`` 裁决，随后执行 R-N1..R-N5 硬契约校验。

        **任一校验失败 ⇒ fail-closed 回退锚 + ``reject_reason`` 非空。绝不抛异常**（R3）。
        """
        mode = self._cfg.mode if self._cfg.mode in MODES else "strategy_override"
        anchor = self._pick_anchor(cands)
        dec = ArbitrationDecision(
            final_weights=None,
            mode=mode,
            anchor_source=anchor.source if anchor is not None else "",
            bit_identical_to_anchor=False,
            anchor_weights=(np.asarray(anchor.weights, dtype=float) if anchor is not None else None),
            candidates=list(cands),
        )

        if anchor is None:
            dec.notes = "NO_AVAILABLE_ANCHOR ⇒ Adapter 应 fail-closed 走 legacy"
            for c in cands:
                c.reject_reason = c.reject_reason or "NO_ANCHOR_AVAILABLE"
                dec.rejected.append(
                    RejectedCandidate(c.source, c.reject_reason, c.unavailable_reason or "")
                )
            return dec

        if mode == "strategy_override":
            self._arbitrate_strategy_override(dec, cands, anchor)
        elif mode == "learned_delta":
            self._arbitrate_learned_delta(dec, cands, anchor)
        else:
            self._arbitrate_arbitrated(dec, cands, anchor)

        self._apply_contracts(dec, cands, anchor)
        return dec

    # -- 模式 1：strategy_override（默认 · A3 位等价） --

    def _arbitrate_strategy_override(
        self, dec: ArbitrationDecision, cands: list[FusionCandidate], anchor: FusionCandidate
    ) -> None:
        """R-N1：identity passthrough。**禁止任何再归一化**（D1）。"""
        anchor.adopted = True
        anchor.adopted_as = "final"
        anchor.reject_reason = None
        dec.adopted.append(anchor)
        dec.final_weights = anchor.weights  # 原对象透传 ⇒ 逐位一致（含 NaN 语义）
        dec.bit_identical_to_anchor = True
        dec.normalization = {
            "applied": False,
            "formula": "identity_passthrough",
            "sum_before": float(np.sum(anchor.weights)) if anchor.weights is not None else None,
            "sum_after": float(np.sum(anchor.weights)) if anchor.weights is not None else None,
        }
        reject_map = {
            "rl_weights": "LOWER_PRIORITY_THAN_ANCHOR",
            "dynamic_weights": "MODE_STRATEGY_OVERRIDE_SHADOWS_DYNAMIC",
            "applied_strategy_weights": "AB_NOT_RUNNING_AND_EVIDENCE_STALE",
            "evaluation_feedback_weights": "COMPETING_SOURCE_LOSE_TO_STRATEGY",
            "weight_set_recommendation": "SHADOW_MODE_DEFAULT",
            "explicit_model_weights": "NOT_PROVIDED_BY_CALLER",
            "strategy_weights": None,
        }
        for c in cands:
            if c is anchor:
                continue
            c.adopted = False
            if c.source == "weight_set_recommendation" and c.available:
                c.reject_reason = "SHADOW_MODE_DEFAULT"
            else:
                c.reject_reason = reject_map.get(c.source, "LOWER_PRIORITY_THAN_ANCHOR")
            dec.rejected.append(RejectedCandidate(c.source, c.reject_reason or "", c.unavailable_reason or ""))

    # -- 模式 2：learned_delta --

    def _arbitrate_learned_delta(
        self, dec: ArbitrationDecision, cands: list[FusionCandidate], anchor: FusionCandidate
    ) -> None:
        """锚 + Σdelta（clip 后代数和），输出前**必须且仅一次** ``w/w.sum()``（R-N2）。"""
        anchor.adopted = True
        anchor.adopted_as = "anchor"
        anchor.reject_reason = None
        dec.adopted.append(anchor)

        base = np.asarray(anchor.weights, dtype=float)
        total_delta = np.zeros(len(ORDER), dtype=float)
        for src, delta in self._iter_delta_components():
            d = _as_vector(delta)
            if d is None:
                continue
            d = np.clip(d, -self._cfg.max_abs_delta, self._cfg.max_abs_delta)
            total_delta += d
            dec.delta_attribution.append(
                {
                    "source": src,
                    "statistic": "clipped_delta",
                    "value": round(float(np.max(np.abs(d))), 6),
                    "delta_w": _as_dict(d),
                }
            )
        raw = base + total_delta

        w, applied, renorm = self._normalize_once(raw, base)
        dec.final_weights = w
        dec.normalization = {
            "applied": applied,
            "formula": "w/w.sum()（无 eps，对齐原 dynamic 分支尾部）" if applied else "identity(sum<=0 回退锚)",
            "sum_before": float(np.sum(raw)),
            "sum_after": float(np.sum(w)) if w is not None else None,
            "renormalized_after_clip": renorm,
        }
        dec.bit_identical_to_anchor = bool(
            w is not None and np.array_equal(np.asarray(w, dtype=float), base)
        )
        for c in cands:
            if c is anchor:
                continue
            c.adopted = False
            c.reject_reason = c.reject_reason or "NOT_SELECTED_IN_LEARNED_DELTA"
            dec.rejected.append(RejectedCandidate(c.source, c.reject_reason, c.unavailable_reason or ""))

    def _iter_delta_components(self) -> list[tuple[str, Any]]:
        """delta 分量来源。

        T01 阶段由 ``FusionContext.delta_components`` 注入（**零 IO**，便于离线复算）；
        T05 接线后由 Adapter 把 regret / erp / weight_set 的真实 delta 填进来。
        """
        if self._ctx is None:
            return []
        return list(self._ctx.delta_components or [])

    # -- 模式 3：arbitrated --

    def _arbitrate_arbitrated(
        self, dec: ArbitrationDecision, cands: list[FusionCandidate], anchor: FusionCandidate
    ) -> None:
        """全部候选按证据打分择优；margin 不足则维持锚（R3）。"""
        base = np.asarray(anchor.weights, dtype=float)
        best: FusionCandidate | None = None
        best_score = -1.0
        for c in cands:
            if not c.available or c.weights is None:
                continue
            s = self._score(c)
            if s > best_score:
                best_score, best = s, c
        anchor_score = self._score(anchor)
        if best is None or best is anchor or (best_score - anchor_score) < self._cfg.min_score_margin:
            dec.final_weights = base
            dec.bit_identical_to_anchor = True
            dec.anchor_source = anchor.source
            anchor.adopted = True
            anchor.adopted_as = "final"
            anchor.reject_reason = None
            dec.adopted.append(anchor)
            dec.normalization = {
                "applied": False,
                "formula": "identity_passthrough(margin_insufficient)",
                "sum_before": float(np.sum(base)),
                "sum_after": float(np.sum(base)),
            }
            dec.notes = f"margin={best_score - anchor_score:.4f} < {self._cfg.min_score_margin} ⇒ 维持锚（R3）"
            for c in cands:
                if c is anchor:
                    continue
                c.adopted = False
                c.reject_reason = c.reject_reason or "SCORE_MARGIN_INSUFFICIENT"
                dec.rejected.append(RejectedCandidate(c.source, c.reject_reason, c.unavailable_reason or ""))
            return

        w, applied, _ = self._normalize_once(np.asarray(best.weights, dtype=float), base)
        best.adopted = True
        best.adopted_as = "final"
        best.reject_reason = None
        dec.adopted.append(best)
        dec.anchor_source = anchor.source
        dec.final_weights = w
        dec.normalization = {
            "applied": applied,
            "formula": "w/w.sum()（无 eps）" if applied else "identity(sum<=0 回退锚)",
            "sum_before": float(np.sum(np.asarray(best.weights, dtype=float))),
            "sum_after": float(np.sum(w)) if w is not None else None,
        }
        dec.bit_identical_to_anchor = bool(
            w is not None and np.array_equal(np.asarray(w, dtype=float), base)
        )
        dec.notes = f"score(best)={best_score:.4f} score(anchor)={anchor_score:.4f}"
        for c in cands:
            if c is best:
                continue
            c.adopted = False
            c.reject_reason = c.reject_reason or "LOWER_SCORE"
            dec.rejected.append(RejectedCandidate(c.source, c.reject_reason, c.unavailable_reason or ""))

    def _score(self, cand: FusionCandidate) -> float:
        """三因子打分（§1.4）。输入全部来自台账可复算字段。"""
        ev = cand.evidence or {}
        gate = cand.gate or {}
        q = _first_float(gate, ("q", "bh_q"), None)
        q_part = 0.0
        if q is not None and self._cfg.q_threshold > 0:
            q_part = max(0.0, 1.0 - q / self._cfg.q_threshold)
        stable = _first_int(gate, ("stable_windows",), 0)
        stab_part = min(1.0, stable / float(max(1, self._cfg.stable_windows_required)))
        fh = _first_float(gate, ("freshness_hours",), None)
        fresh_part = 0.0
        if fh is not None and self._cfg.freshness_limit_hours > 0:
            fresh_part = max(0.0, 1.0 - fh / float(self._cfg.freshness_limit_hours))
        score = self._cfg.w_q * q_part + self._cfg.w_stab * stab_part + self._cfg.w_fresh * fresh_part
        if str(ev.get("reader_path")) in ("main_chain_contract", "report_fallback", "offline_tool", "shadow"):
            # D9：非 main_chain_predict 路径不得被判为可落地
            score *= 0.0
        return float(score)

    # ---------------------------------------------------------------- R-N 硬契约

    def _normalize_once(self, raw: np.ndarray, anchor: np.ndarray) -> tuple[np.ndarray, bool, bool]:
        """R-N5 clip（相对锚）→ R-N2 归一化（**仅一次**，无 eps）。

        Returns:
            ``(weights, normalization_applied, renormalized_after_clip)``
        """
        w = np.asarray(raw, dtype=float)
        renorm = False
        if anchor is not None and np.asarray(anchor).size == w.size:
            d = w - np.asarray(anchor, dtype=float)
            if float(np.max(np.abs(d))) > self._cfg.max_linf_delta:
                d = np.clip(d, -self._cfg.max_abs_delta, self._cfg.max_abs_delta)
                w = np.asarray(anchor, dtype=float) + d
                renorm = True
        s = float(np.sum(w))
        if not np.isfinite(s) or s <= 0:
            return np.asarray(anchor, dtype=float), False, renorm
        return w / s, True, renorm

    def _apply_contracts(
        self, dec: ArbitrationDecision, cands: list[FusionCandidate], anchor: FusionCandidate
    ) -> None:
        """R-N3 / R-N4 / R-N5 校验。失败 ⇒ fail-closed 回退锚（在 ``strategy_override``
        下即"维持不变"，因此 A3 逐位等价**结构性**成立）。"""
        if dec.final_weights is None:
            return
        w = np.asarray(dec.final_weights, dtype=float)
        base = np.asarray(anchor.weights, dtype=float)
        failures: list[str] = []

        # R-N3
        s = float(np.sum(w))
        if not np.isfinite(s) or abs(s - 1.0) > 1e-9:
            failures.append("NORMALIZATION_DRIFT")
        # R-N4
        # 【2026-12-12】identity/override 透传（final 与锚逐位相同）时跳过 min-floor 校验：
        # 锚是调用方给定的既有基线，可能合法含 0 权重（如 explicit_model_weights 未启用
        # 某模型）。此时"fail-closed 回退锚"与当前状态同值，判定失败只会产生 WARNING
        # 与 CONTRACT_FAIL 留痕（实测 2026-12-11 04:34:56 五位置各 1 条，12-10 为 0 条，
        # 随显式权重是否含 0 触发），并掩盖真实采纳路径的契约失败。
        # 真实采纳（final ≠ anchor）仍严格校验。
        _identity_to_anchor = w.shape == base.shape and bool(np.array_equal(w, base))
        if not _identity_to_anchor and float(np.min(w)) < self._cfg.w_min_floor:
            failures.append("VIOLATES_MIN_WEIGHT_FLOOR")
        # R-N5
        if float(np.max(np.abs(w - base))) > self._cfg.max_linf_delta + 1e-12:
            failures.append("LINF_DELTA_EXCEEDED")

        dec.contract_failures = failures
        if not failures:
            return

        # fail-closed：回退锚（strategy_override 下与现状同值 ⇒ 零行为变化）
        dec.final_weights = base
        if dec.mode != "strategy_override":
            dec.normalization = {
                **dec.normalization,
                "applied": False,
                "formula": "fail_closed_revert_to_anchor",
                "sum_after": float(np.sum(base)),
            }
        dec.bit_identical_to_anchor = True
        dec.notes = (dec.notes + " | " if dec.notes else "") + f"CONTRACT_FAIL={','.join(failures)}"
        for c in cands:
            if c.adopted:
                continue
            c.reject_reason = c.reject_reason or failures[0]
        if anchor.reject_reason is None and anchor.adopted:
            anchor.reject_reason = None
        logger.warning("%s 硬契约校验失败(%s) ⇒ fail-closed 回退锚 %s", LOG_PREFIX, failures, dec.anchor_source)

    # ---------------------------------------------------------------- weight_set 纯函数

    @staticmethod
    def rebuild_weight_set(anchor: Any, scheme: str) -> dict[str, float] | None:
        """按 scheme 名重建权重（D4）。

        复用 ``src/core/evaluation/weight_set_evaluator.py::default_schemes``：
        产物 ``candidates[]`` 只含 scheme 名 + 统计量、**不含 weights 字段**，故只能重建。
        方案变换是纯函数；此处**惰性导入**避免把 pandas 引入预测热路径的导入期。

        Args:
            anchor: 锚权重（dict / 序列 / ndarray，ORDER 顺序）。
            scheme: 方案名，如 ``drop_itransformer`` / ``equal`` / ``current``。

        Returns:
            ORDER 顺序的 6 键 dict；scheme 无法识别或重建失败时返回 ``None``。
        """
        vec = _as_vector(anchor)
        if vec is None or not scheme:
            return None
        base = {k: float(v) for k, v in zip(ORDER, vec)}
        try:
            from src.core.evaluation.weight_set_evaluator import (
                default_schemes,  # 惰性导入（无导入期副作用）
            )
        except Exception as exc:
            logger.info("%s weight_set_evaluator 不可用(%r)，scheme=%s 重建跳过", LOG_PREFIX, exc, scheme)
            return None
        try:
            fn = default_schemes().get(str(scheme))
            if fn is None:
                return None
            out = fn(base)
        except Exception as exc:
            logger.info("%s scheme=%s 重建失败：%r", LOG_PREFIX, scheme, exc)
            return None
        if not isinstance(out, dict):
            return None
        return {k: float(out.get(k, 0.0)) for k in ORDER}

    @staticmethod
    def gate_weight_set(rec: dict, candidate: dict, cfg: ArbitrationConfig) -> dict:
        """P0-4 双门（D6）。

        双门定义（PRD P0-4 原文）：① FDR-BH ``q < 0.05``；② ≥2 个滚动窗口同向 ΔNLL 增益。
        置换 ``perm_p`` **只作 evidence 如实记录、不设硬门**（实测 ``drop_itransformer``
        ``perm_p=0.013993 > 0.01``，若设为硬门则该方案数学上永远过不了 —— 不放宽也不隐藏）。

        Args:
            rec: ``models/weight_set_recommendation.json`` 全量内容（可为空 dict）。
            candidate: 该 scheme 对应的 ``candidates[]`` 条目 dict。
            cfg: 仲裁配置。

        Returns:
            ``{q_passed, perm_passed, perm_is_hard_gate, stability_passed, freshness_passed,
               apply_switch, verdict, failed_gates[], evidence{}}``，
            ``verdict ∈ {SHADOW, APPLIED}``。
        """
        rec = rec if isinstance(rec, dict) else {}
        cand = candidate if isinstance(candidate, dict) else {}

        q = _first_float(cand, ("bh_q", "q", "fdr_q"), None)
        perm_p = _first_float(cand, ("perm_p", "permutation_p"), None)
        stable = _first_int(cand, ("stable_windows", "n_stable_windows"), 0)
        delta_nll = _first_float(cand, ("delta_nll_vs_current", "delta_nll"), None)
        beats_uniform = cand.get("beats_uniform", None)

        apply_switch = bool(cfg.weight_set_apply)
        q_passed = bool(q is not None and q < cfg.q_threshold)
        perm_passed = bool(perm_p is None or perm_p < cfg.perm_threshold)
        stability_passed = bool(stable >= cfg.stable_windows_required)

        freshness_hours = _first_float(cand, ("freshness_hours",), None)
        if freshness_hours is None:
            freshness_hours = _first_float(rec, ("freshness_hours",), None)
        if freshness_hours is None:
            freshness_hours = _freshness_hours_from(rec.get("generated_at") or rec.get("mtime"))
        # 【R3 fail-closed】新鲜度未知 ⇒ 判不过门，绝不"未知即放行"
        freshness_passed = bool(freshness_hours is not None and freshness_hours <= cfg.freshness_limit_hours)

        failed: list[str] = []
        if not apply_switch:
            failed.append("apply_switch")
        if not q_passed:
            failed.append("q")
        if cfg.perm_is_hard_gate and not perm_passed:
            failed.append("perm")
        if not stability_passed:
            failed.append("stability")
        if not freshness_passed:
            failed.append("freshness")

        verdict = "APPLIED" if not failed else "SHADOW"
        return {
            "q": q,
            "q_threshold": cfg.q_threshold,
            "q_passed": q_passed,
            "perm_p": perm_p,
            "perm_threshold": cfg.perm_threshold,
            "perm_passed": perm_passed,
            "perm_is_hard_gate": bool(cfg.perm_is_hard_gate),
            "delta_nll": delta_nll,
            "beats_uniform": beats_uniform,
            "stable_windows": stable,
            "stable_windows_required": cfg.stable_windows_required,
            "stability_passed": stability_passed,
            "freshness_hours": freshness_hours,
            "freshness_limit_hours": cfg.freshness_limit_hours,
            "freshness_passed": freshness_passed,
            "apply_switch": apply_switch,
            "verdict": verdict,
            "failed_gates": failed,
            "evidence": {
                "scheme": cand.get("scheme"),
                "bh_reject": cand.get("bh_reject"),
                "n_records": rec.get("n_records"),
                "periods": rec.get("periods"),
            },
        }


def _freshness_hours_from(stamp: Any) -> float | None:
    """由 ISO8601 时间戳算新鲜度（小时）。无法解析返回 ``None``（⇒ 判不过门）。"""
    if not stamp:
        return None
    try:
        from src.core.utils.time_utils import parse_iso_aware

        dt = parse_iso_aware(str(stamp))
        if dt is None:
            return None
        delta = now_utc8() - dt
        return round(delta.total_seconds() / 3600.0, 3)
    except Exception:
        return None


# ------------------------------------------------------------------ 便捷入口


def resolve_fusion_weights(ctx: FusionContext, cfg: ArbitrationConfig | None = None) -> ArbitrationDecision:
    """一步式入口：采集候选 → 仲裁 → 返回 :class:`ArbitrationDecision`。

    Adapter 可用它替代「手工两步」；异常仍由 Adapter 负责 fail-closed 兜底。
    """
    arbiter = FusionWeightArbiter(cfg or load_config())
    return arbiter.arbitrate(arbiter.collect_candidates(ctx))
