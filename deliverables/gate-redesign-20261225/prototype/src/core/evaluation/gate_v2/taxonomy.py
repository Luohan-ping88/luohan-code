"""门控 v2 主张分类学：把「一个 ΔNLL 门槛」拆成「5 类主张 × 2 条轨道」的验收契约。

## 要解决的问题（结构性）

现行门控（``proper_scoring_gate`` / ``regime_policy`` / ``information_channel_audit`` /
``hypothesis_miner`` / ``strategy_evaluator`` / ``optimization_gate``）共用同一把尺子：
「样本外 ΔNLL 显著为负」。这条尺子对**预测边际**类主张是恰当的，但对另外四类主张
根本不适用：

* **结构与机制**主张（"某机制导致某现象"）的真伪由「样本外复现 + 特异性/不变性 +
  消融必要性」决定，ΔNLL 只是其中一个可选度量；
* **工程性能**主张（延迟/内存/稳定性/可复现）是**等价性**问题，用 TOST 或硬约束判定，
  检验显著为负才是错的口径；
* **决策场景**主张（预算-覆盖、风险-成本）是**期望效用/组合可行性**问题，可由精确
  枚举验证，与「猜中率显著性」无关；
* **理论**主张由「证明检查 + 可证伪预言 + 独立复现」决定。

同一把尺子还会制造第二个错误：把「样本量不足、检验功效不够」当成「创新不成立」。
``n=625`` 时 ΔNLL 的最小可检出效应约 ``0.0244`` nats/样本，而真实可期的机制性效应
常在 ``0.002–0.01`` 量级——此时**任何**正确创新都会被判 HOLD。

## 本模块的定义

* ``ClaimType``：五类主张，各自有独立的证据模式与判据集；
* ``Track``：``EXPLORE``（可复现 + 非劣 + 可回滚即可合并）与 ``LAND``（更严格）；
* ``Verdict``：三值 ``PASS`` / ``INCONCLUSIVE`` / ``FAIL``。**功效不足一律
  ``INCONCLUSIVE``，不得写成 ``FAIL``**；
* ``Decision``：判定结果 + 逐项检查明细 + 所需样本量 + 当前功效，可序列化留痕。

纯数据结构与常量，无 I/O、无随机性、无第三方依赖。
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field, replace
from enum import Enum
from typing import Any


class ClaimType(str, Enum):
    """主张类型：决定用哪一套判据（而不是决定阈值松紧）。"""

    PREDICTION = "prediction"      # 预测边际：分布比基线更准
    STRUCTURAL = "structural"      # 结构与机制：某机制导致某现象
    ENGINEERING = "engineering"    # 工程性能：延迟/内存/稳定性/可复现
    DECISION = "decision"          # 决策场景：预算-覆盖、风险-成本下的期望效用
    THEORY = "theory"              # 理论：证明检查 + 可证伪预言 + 独立复现


class Track(str, Enum):
    """轨道：探索轨允许失败与重构，只要求可复现、非劣、可回滚。"""

    EXPLORE = "explore"
    LAND = "land"


class Verdict(str, Enum):
    """三值判定。``INCONCLUSIVE`` 是一等公民：它表示「证据还不够」，不是「否」。"""

    PASS = "PASS"
    INCONCLUSIVE = "INCONCLUSIVE"
    FAIL = "FAIL"


class ReasonCode:
    """判定理由码（稳定字符串，便于统计与看板聚合）。"""

    # —— 通用
    EVIDENCE_SUFFICIENT = "evidence_sufficient"
    EVIDENCE_ANYTIME_VALID = "evidence_anytime_valid"
    EVIDENCE_INSUFFICIENT = "evidence_insufficient"
    UNDERPOWERED = "underpowered"                  # 样本量不足以分辨声明效应
    UNRESOLVABLE_AT_FEASIBLE_N = "unresolvable_at_feasible_n"  # 可达数据规模内无法判定
    NO_DECLARED_EFFECT = "no_declared_effect"      # 未声明最小有意义效应
    SIGNIFICANT_HARM = "significant_harm"          # 反向证据显著（比基线更差）
    SIGNAL_ABSENT = "signal_absent"                # 功效足够但仍无效应
    REPRODUCIBLE = "reproducible"
    NOT_REPRODUCIBLE = "not_reproducible"
    NON_INFERIOR = "non_inferior"
    INFERIOR = "inferior"
    ROLLBACK_READY = "rollback_ready"
    ROLLBACK_MISSING = "rollback_missing"
    EVIDENCE_ARTIFACT_MISSING = "evidence_artifact_missing"

    # —— 结构与机制
    OOS_REPLICATED = "oos_replicated"
    OOS_NOT_REPLICATED = "oos_not_replicated"
    SPECIFICITY_OK = "specificity_ok"
    SPECIFICITY_BROKEN = "specificity_broken"      # 打乱机制标签后仍"检出" ⇒ 非特异
    NECESSITY_OK = "necessity_ok"
    NECESSITY_BROKEN = "necessity_broken"          # 去掉机制后效应仍在 ⇒ 机制非必要
    DOSE_RESPONSE_MONOTONE = "dose_response_monotone"
    DOSE_RESPONSE_FLAT = "dose_response_flat"

    # —— 工程
    LATENCY_WITHIN_TOLERANCE = "latency_within_tolerance"
    LATENCY_REGRESSED = "latency_regressed"
    MEMORY_WITHIN_TOLERANCE = "memory_within_tolerance"
    MEMORY_REGRESSED = "memory_regressed"
    NONDETERMINISTIC = "nondeterministic"
    UNSTABLE = "unstable"

    # —— 决策
    EXACT_VERIFICATION_OK = "exact_verification_ok"
    EXACT_VERIFICATION_FAILED = "exact_verification_failed"
    BUDGET_RESPECTED = "budget_respected"
    BUDGET_VIOLATED = "budget_violated"
    UTILITY_POSITIVE = "utility_positive"
    UTILITY_NON_INFERIOR = "utility_non_inferior"
    UTILITY_NEGATIVE = "utility_negative"
    CVAR_BREACH = "cvar_breach"

    # —— 理论
    IDENTITY_VERIFIED = "identity_verified"
    IDENTITY_VIOLATED = "identity_violated"
    PREDICTION_CONFIRMED = "prediction_confirmed"
    PREDICTION_REFUTED = "prediction_refuted"
    INDEPENDENT_REPLICATION_OK = "independent_replication_ok"
    INDEPENDENT_REPLICATION_FAILED = "independent_replication_failed"


@dataclass(frozen=True)
class Thresholds:
    """统一阈值表（按主张类型分开，彼此不共享一个"显著性水平"）。

    所有阈值都可被调用方覆盖；默认值来自本轮校准（见 CALIBRATION 报告），不是拍脑袋：

    * ``alpha_land=0.01`` / ``alpha_explore=0.10``：e 过程门槛 ``1/alpha``；
    * ``sigma_delta_nll=0.2185``：真实归档 480 个位置-期样本实测的 ΔNLL 标准差；
    * ``mme_prediction=0.005``：nats/样本量级的最小有意义效应（≈ 把真数字概率抬高
      约 12%，KL 增益 0.005 nats）；低于它的效应在排五单机数据规模内不具运营价值；
    * ``ni_margin=0.005``：探索轨非劣边界（ΔNLL 点估计不得超过 +0.005）；
    * ``clip_c=1.0`` / ``bet_grid``：ΔNLL 裁剪常数与 betting 混合网格。裁到 1.0 而不是
      先前的 8.0，是因为实测 |ΔNLL| 的 99.9% 分位 < 1；用 8.0 会让 Hoeffding 惩罚
      项大 64 倍，直接抹掉全部功效（见校准报告 §4.3）；
    * 工程：对数比值容差 10%（延迟/内存），配对样本下限 20；
    * 决策：效用差的单侧下界须 > 0（落地）/ ≥ -margin（探索），CVaR 5% 不破界；
    * 理论：数值恒等式容差 1e-9，独立复现相对容差 1e-6。
    """

    alpha_land: float = 0.01
    alpha_explore: float = 0.10
    alpha_harm: float = 0.05
    alpha_specificity: float = 0.05
    target_power: float = 0.80
    sigma_delta_nll: float = 0.2185
    mme_prediction: float = 0.005
    ni_margin: float = 0.005
    min_effect_land: float = 0.005
    clip_c: float = 1.0
    bet_grid: tuple[float, ...] = (0.5, 1.0, 2.0, 4.0)
    min_windows_land: int = 2
    #: 亚高斯规划公式的实测修正系数：校准显示经验所需样本量是解析式的 2–4 倍
    #: （混合惩罚 + ΔNLL 右偏），取 4 作保守规划，避免"按解析值攒样本永远差一点"。
    design_factor: float = 4.0
    # 工程
    eng_log_margin: float = 0.10
    eng_min_pairs: int = 20
    eng_n_runs_for_determinism: int = 3
    # 决策
    decision_utility_margin: float = 0.0
    decision_cvar_alpha: float = 0.05
    decision_min_periods: int = 30
    # 理论
    theory_abs_tol: float = 1e-9
    theory_rel_tol: float = 1e-6

    def for_track(self, track: Track | str) -> float:
        """该轨道对应的 e 过程显著性水平。"""
        return self.alpha_explore if str(track) in {Track.EXPLORE, "explore"} else self.alpha_land

    def with_overrides(self, **kwargs: Any) -> Thresholds:
        """返回覆盖后的新阈值对象（frozen，不做原地修改）。"""
        return replace(self, **kwargs)

    def as_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["bet_grid"] = list(self.bet_grid)
        return d


@dataclass
class ClaimSpec:
    """一条待裁决主张。``payload`` 放主张特有的声明（机制名、成本模型、预言等）。"""

    claim_id: str
    claim_type: ClaimType | str
    track: Track | str = Track.EXPLORE
    mme: float | None = None                 # 声明的最小有意义效应（如 nats/样本）
    declared_effect: float | None = None     # 主张方声称的效应量（须先声明，禁事后挑）
    rollback_ready: bool = False
    reproducible: bool = False
    window_count: int = 1
    payload: dict[str, Any] = field(default_factory=dict)

    def claim_type_value(self) -> str:
        return self.claim_type.value if isinstance(self.claim_type, ClaimType) else str(self.claim_type)

    def track_value(self) -> str:
        return self.track.value if isinstance(self.track, Track) else str(self.track)

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["claim_type"] = self.claim_type_value()
        d["track"] = self.track_value()
        return d


@dataclass
class Decision:
    """一次裁决的完整结果：三值判定 + 理由码 + 逐项检查 + 功效/样本量诊断。"""

    claim_id: str
    claim_type: str
    track: str
    verdict: str
    reasons: list[str] = field(default_factory=list)
    checks: dict[str, Any] = field(default_factory=dict)
    stats: dict[str, Any] = field(default_factory=dict)
    required_n: int | None = None
    power_at_current_n: float | None = None
    next_action: str = ""
    note: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @property
    def passed(self) -> bool:
        return self.verdict == Verdict.PASS.value

    @property
    def inconclusive(self) -> bool:
        return self.verdict == Verdict.INCONCLUSIVE.value

    @property
    def failed(self) -> bool:
        return self.verdict == Verdict.FAIL.value

    def has(self, code: str) -> bool:
        return code in self.reasons


def make_decision(
    claim: ClaimSpec,
    verdict: Verdict,
    reasons: list[str],
    checks: dict[str, Any] | None = None,
    stats: dict[str, Any] | None = None,
    required_n: int | None = None,
    power: float | None = None,
    next_action: str = "",
    note: str = "",
) -> Decision:
    """构造 ``Decision`` 的唯一入口（保证字段口径一致）。"""
    return Decision(
        claim_id=claim.claim_id,
        claim_type=claim.claim_type_value(),
        track=claim.track_value(),
        verdict=Verdict(verdict).value,
        reasons=list(dict.fromkeys(reasons)),
        checks=checks or {},
        stats=stats or {},
        required_n=required_n,
        power_at_current_n=power,
        next_action=next_action,
        note=note,
    )


__all__ = [
    "ClaimSpec",
    "ClaimType",
    "Decision",
    "ReasonCode",
    "Thresholds",
    "Track",
    "Verdict",
    "make_decision",
]
