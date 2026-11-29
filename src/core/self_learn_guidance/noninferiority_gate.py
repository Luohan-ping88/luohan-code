"""SG-12 非劣效（non-inferiority）准入判据 + 闸门自校准诊断（2026-09-22）。

背景：既有闸门为什么「被长期 i.i.d. 均匀锁住」
------------------------------------------------
``admission_gate.adjudicate`` 是一个**优效性（superiority）双侧置换检验**：

    H0: mean(candidate - baseline) == 0     （双侧符号翻转置换 p）

排列五在全部零假设检验中未显出可拒绝的证据（7728 期，卡方 / 自相关 / 跨位相关；证据状态而非「已实证为 i.i.d.」），
因此**任何预测类改动的真效应恒为 0**。在真效应 ≡ 0 的前提下：

  * 优效假设（μ > 0）恒不为真 ⇒ 门的合法产出只有 **α 比例的假阳**；
  * 治理型规则（漂移窗口冻结 auto_apply / 漂移期样本降权 / 归因屏蔽）
    **不产生预测增益**，其价值是「不使基线变差」。用优效门裁决它们 =
    **结构性死门**：无论证据多充分都不可能合法通过。

结论：**改善不是调阈值 / 调参，而是把治理类决策的判据换成非劣效，
并给闸门加一个可测量的自校准诊断**——把「被 i.i.d. 锁住」这句定性抱怨
变成可量化、可复现、可回归的指标。

本模块做什么
------------
1. **非劣效判据**``adjudicate_non_inferiority``
   H0: μ_d <= -margin（候选劣于基线超过 margin）；H1: μ_d > -margin。
   实现：``e_i = d_i + margin``，对 e 做**右尾**符号翻转置换，
   ``p_ni = P*(mean(eps*e) >= mean(e))``；``p_ni < alpha`` → ``NON_INFERIOR_PASS``。
   真效应 = 0 时 0 > -margin 恒真 ⇒ 门**数理可达**，误判率 = α（可测、可控）。

2. **闸门自校准诊断**``calibrate_gate_null``
   在指定真效应下用蒙特卡洛实测两类门的实际通过率，与 α 的 3σ 二项带比较，
   产出 ``gate_health`` ∈ {``structurally_unreachable`` / ``anti_conservative`` /
   ``conservative`` / ``calibrated``}。这是「闸门是否健康」的唯一可测量真源。

3. **按主张路由**``adjudicate_claim``
   卡声明 ``claim_type``：``superiority`` 走既有 ``adjudicate``（**零改动**），
   ``non_inferiority`` 走本模块。既有路径语义完全不变。

诚实报告纪律（PR-O7 / SG-08 / 诚实报告）
----------------------------------------
  * ``NON_INFERIOR_PASS`` **不等于** ``EDGE_DETECTED``：前者只声明
    「未观测到超过 margin 的劣化」，**不得据此提权 / 锐化 / 纳入可信集**。
  * evidence **禁止** ``is_noise`` / ``falsified`` 一类键。
  * 样本不足（``n < N_MIN`` 或 ``n_perm < N_PERM_MIN``）→ 强制 ``BELOW_GATE`` +
    ``insufficient_sample``，但 evidence 键**齐全**（不缺键、不放行）。
  * 非劣效裁决**不进 FDR-BH**（不同主张族）；族内多重比较用 Bonferroni
    （``family_alpha``），与本项目既有「并列检验必须族内校正」铁律一致。
  * 全链非阻断：本模块纯函数，调用方负责异常捕获与降级。
"""
from __future__ import annotations

import copy
import logging  # noqa: F401  # O-32 保留历史导入
import math
from typing import Any

import numpy as np

from src.core.adaptive.signal_gate import (
    VERDICT_BELOW_GATE,
    VERDICT_EDGE,
)
from src.core.self_learn_guidance.admission_gate import adjudicate, check_reachability
from src.core.self_learn_guidance.constants import (
    FDR_ALPHA,
    N_PERM_MIN,
    N_PERM_RUN,
)
from src.core.utils.logger import get_logger  # O-32 补全：统一 PL5 命名空间

logger = get_logger(__name__)

# ---------------------------------------------------------------------------
# 常量
# ---------------------------------------------------------------------------
# 非劣效裁决：未观测到超过 margin 的劣化（**不是**「检出增益」）
VERDICT_NON_INFERIOR: str = "NON_INFERIOR_PASS"

# 主张类型
CLAIM_SUPERIORITY: str = "superiority"
CLAIM_NON_INFERIORITY: str = "non_inferiority"

# 默认非劣效界：命中率绝对差 2pp。
# 口径依据：by_model 单位置基线 0.80 是刀锋值（n=15→0.796 降权 / n=16→0.806 提权），
# 单期噪声量级约 ±0.006~0.01；取 2pp 作为「不可接受的劣化」门槛，留出约 2× 余量。
DEFAULT_MARGIN: float = 0.02

# 自校准蒙特卡洛缺省试验数
DEFAULT_CALIB_TRIALS: int = 200
# 自校准缺省配对样本量（>= N_MIN，不触发 insufficient）
DEFAULT_CALIB_N: int = 200
# 自校准缺省配对差值标准差（命中率量级）
DEFAULT_CALIB_SIGMA: float = 0.05
# 自校准缺省 RNG 种子
DEFAULT_CALIB_SEED: int = 20260922

# gate_health 取值
HEALTH_CALIBRATED: str = "calibrated"
HEALTH_UNREACHABLE: str = "structurally_unreachable"
HEALTH_ANTI_CONSERVATIVE: str = "anti_conservative"
HEALTH_CONSERVATIVE: str = "conservative"
# 真效应非 0 时，通过率的含义是**检验功效（power）**而非假阳率，
# 与 α 的 3σ 带比较无意义 —— 显式标注为不适用，避免把「功效高」误读成「闸门偏松」。
HEALTH_NA_EFFECT_NONZERO: str = "not_applicable_effect_nonzero"


def family_alpha(alpha: float = FDR_ALPHA, k: int = 1) -> float:
    """族内 Bonferroni 校正：k 个并列检验 → 每个检验的显著性水平。

    K 个并列检验若各自用 α，族系假阳率为 ``1-(1-α)^K``（本项目已实测：
    K=5 尺度扫描时族系假阳率从 5% 膨胀到 55%）。族内必须按 α/K 校正。

    Args:
        alpha: 族系目标显著性水平（缺省 ``FDR_ALPHA``）。
        k: 族内并列检验个数。

    Returns:
        ``alpha / max(k, 1)``。
    """
    return float(alpha) / max(int(k), 1)


def _sign_flip_p_right(x: Any, n_perm: int, seed: int) -> float:
    """右尾符号翻转置换 p 值：``P*(mean(eps*x) >= mean(x))``。

    与 ``admission_gate._permutation_p`` 同口径（``(count+1)/(eff+1)`` 平滑，
    保证 p 恒 > 0，可达下限 ``1/(n_perm+1)``），仅把双侧改为单侧右尾——
    非劣效检验是单侧问题（只关心「是否劣化超过 margin」）。

    Args:
        x: 已平移的配对差值 ``d_i + margin``。
        n_perm: 置换轮数。
        seed: RNG 种子（确定性可复现）。

    Returns:
        float，``(0, 1]`` 区间；空输入返回 1.0。
    """
    arr = np.asarray([float(v) for v in (x or [])], dtype=float)
    n = arr.size
    if n == 0:
        return 1.0
    obs = float(np.mean(arr))
    rng = np.random.default_rng(int(seed))
    eff = max(int(n_perm), 1)
    count = 0
    for _ in range(eff):
        signs = rng.integers(0, 2, size=n) * 2 - 1  # ±1
        perm = float(np.mean(arr * signs))
        if perm >= obs - 1e-12:
            count += 1
    return float((count + 1) / (eff + 1))


def adjudicate_non_inferiority(
    backtest: dict,
    margin: float = DEFAULT_MARGIN,
    alpha: float = FDR_ALPHA,
) -> tuple[str, dict]:
    """非劣效准入裁决：候选是否「未劣于基线超过 margin」。

    判据：``H0: μ_d <= -margin`` vs ``H1: μ_d > -margin``。
    实现：平移 ``e_i = d_i + margin`` 后做右尾符号翻转置换检验。

    Args:
        backtest: 同 ``admission_gate.adjudicate``（``paired_diffs`` / ``n_perm`` /
            ``seed`` / ``n``），另支持 ``margin`` 覆盖参数。
        margin: 非劣效界（命中率绝对差）。
        alpha: 显著性水平（族内已校正后的值）。

    Returns:
        ``(gate_verdict, evidence)``。verdict ∈ {``NON_INFERIOR_PASS``,
        ``BELOW_GATE``}。evidence 在既有六字段基础上追加
        ``claim_type / margin / alpha / p_non_inferiority / shifted_stat /
        superiority_gate_verdict``；样本不足时后两者可为 ``None`` 但键不缺。
    """
    m = float(backtest.get("margin", margin))
    alpha = float(alpha)

    # 复用既有优效裁决：拿到六字段 + insufficient_sample 标记（不重复实现置换）
    sup_verdict, ev = adjudicate(backtest)

    paired = [float(x) for x in (backtest.get("paired_diffs") or [])]
    n_perm = int(backtest.get("n_perm", N_PERM_RUN))
    seed = int(backtest.get("seed", 12345))

    ev["claim_type"] = CLAIM_NON_INFERIORITY
    ev["margin"] = m
    ev["alpha"] = alpha
    ev["p_non_inferiority"] = None
    ev["shifted_stat"] = None
    ev["superiority_gate_verdict"] = sup_verdict

    if ev.get("insufficient_sample"):
        prev_note = str(ev.get("note") or "")
        ev["note"] = (
            prev_note + " 非劣效门受同一约束：样本/置换轮数不足不放行。"
        ).strip()
        return (VERDICT_BELOW_GATE, ev)

    if not paired:
        ev["note"] = "无配对差值数据，按铁律不放行（不得伪造配对样本）"
        return (VERDICT_BELOW_GATE, ev)

    shifted = [d + m for d in paired]
    p_ni = _sign_flip_p_right(shifted, n_perm, seed)
    ev["p_non_inferiority"] = float(p_ni)
    ev["shifted_stat"] = float(np.mean(shifted))

    verdict = VERDICT_NON_INFERIOR if p_ni < alpha else VERDICT_BELOW_GATE
    return (verdict, ev)


def adjudicate_claim(backtest: dict) -> tuple[str, dict]:
    """按 ``claim_type`` 路由到优效门或非劣效门。

    Args:
        backtest: 含 ``claim_type``（缺省 ``superiority``）、``paired_diffs``、
            ``n_perm`` / ``seed`` / ``n`` / ``margin`` / ``alpha``。

    Returns:
        ``(gate_verdict, evidence)``。``superiority`` 分支完全等价于
        ``admission_gate.adjudicate``（既有语义零改动）。
    """
    claim = str(backtest.get("claim_type") or CLAIM_SUPERIORITY)
    if claim == CLAIM_NON_INFERIORITY:
        return adjudicate_non_inferiority(
            backtest,
            margin=float(backtest.get("margin", DEFAULT_MARGIN)),
            alpha=float(backtest.get("alpha", FDR_ALPHA)),
        )
    return adjudicate(backtest)


def calibrate_gate_null(
    n_trials: int = DEFAULT_CALIB_TRIALS,
    n: int = DEFAULT_CALIB_N,
    sigma: float = DEFAULT_CALIB_SIGMA,
    true_effect: float = 0.0,
    n_perm: int = N_PERM_MIN,
    seed: int = DEFAULT_CALIB_SEED,
    margin: float = DEFAULT_MARGIN,
    family_k: int = 1,
    alpha: float = FDR_ALPHA,
) -> dict:
    """闸门自校准诊断：在给定真效应下实测两类门的实际通过率。

    这是「闸门是否被 i.i.d. 锁住」的**唯一可测量真源**。关键预期（也是本模块的
    存在理由）：

      * ``true_effect = 0``（i.i.d. 现实）：优效门通过率 ≈ α —— 说明「锁住」是
        **正确行为**，但通过者**不可与 α 级噪声区分**；非劣效门通过率应很高
        —— 说明治理类决策的门**数理可达**。
      * ``true_effect = -2*margin``（真劣化）：非劣效门应大量拒绝（正确拦截）。
      * ``true_effect > 0``（真增益）：优效门通过率 = 检验功效，随效应增大上升。

    Args:
        n_trials: 蒙特卡洛试验数。
        n: 每轮配对样本量。
        sigma: 配对差值标准差（命中率量级）。
        true_effect: 真效应均值（0 = 纯 无方向性零假设）。
        n_perm: 置换轮数。
        seed: RNG 种子（确定性可复现）。
        margin: 非劣效界。
        family_k: 族内并列检验个数（用于 Bonferroni）。
        alpha: 族系目标显著性水平。

    Returns:
        dict：含 ``edge_rate`` / ``ni_pass_rate`` / ``se`` / ``band_low`` /
        ``band_high`` / ``gate_health`` / ``diagnosis`` / ``caveat`` 等。
    """
    n_trials = max(1, int(n_trials))
    n = int(n)
    a_eff = family_alpha(alpha, family_k)
    rng = np.random.default_rng(int(seed))

    edge_hits = 0
    ni_hits = 0
    for t in range(n_trials):
        diffs = rng.normal(float(true_effect), float(sigma), size=n)
        pairs = [float(x) for x in diffs]
        t_seed = int(seed) + t
        bt: dict[str, Any] = {
            "paired_diffs": pairs,
            "n_perm": int(n_perm),
            "seed": t_seed,
            "n": n,
        }
        v_sup, _ = adjudicate(bt)
        v_ni, _ = adjudicate_non_inferiority(bt, margin=float(margin), alpha=a_eff)
        if v_sup == VERDICT_EDGE:
            edge_hits += 1
        if v_ni == VERDICT_NON_INFERIOR:
            ni_hits += 1

    edge_rate = edge_hits / n_trials
    ni_rate = ni_hits / n_trials

    reachable, reach_note = check_reachability(1, int(n_perm), alpha=a_eff)
    se = math.sqrt(max(float(alpha), 0.0) * (1.0 - max(float(alpha), 0.0)) / n_trials)
    band_low = max(0.0, float(alpha) - 3.0 * se)
    band_high = min(1.0, float(alpha) + 3.0 * se)

    zero_effect = abs(float(true_effect)) < 1e-12
    if not zero_effect:
        # 真效应非 0：edge_rate 是检验功效，不是假阳率 —— 与 α 带宽比较无意义
        health = HEALTH_NA_EFFECT_NONZERO
        metric_meaning = "power"
    elif not reachable:
        health = HEALTH_UNREACHABLE
        metric_meaning = "false_positive_rate"
    elif edge_rate > band_high:
        health = HEALTH_ANTI_CONSERVATIVE
        metric_meaning = "false_positive_rate"
    elif edge_rate < band_low:
        health = HEALTH_CONSERVATIVE
        metric_meaning = "false_positive_rate"
    else:
        health = HEALTH_CALIBRATED
        metric_meaning = "false_positive_rate"

    if health == HEALTH_NA_EFFECT_NONZERO:
        diagnosis = (
            "真效应非 0（%+.4f）：通过率的含义是**检验功效（power）**而非假阳率，"
            "与 alpha 的 3σ 带比较无意义，故本轮不做校准判定。"
            "闸门校准结论只在真效应=0 的零假设下成立。" % float(true_effect)
        )
    elif health == HEALTH_UNREACHABLE:
        diagnosis = (
            "结构性不可达：置换 p 分辨率下限 1/(n_perm+1) 已使最强信号也无法低于 alpha。"
            "这是死门，与信号强度无关，须提升 n_perm 或细分族。"
        )
    elif health == HEALTH_ANTI_CONSERVATIVE:
        diagnosis = (
            "反保守：零假设下优效通过率显著高于 alpha，闸门偏松（疑似校准缺陷），"
            "通过者更不可信，需排查 p 值实现。"
        )
    elif health == HEALTH_CONSERVATIVE:
        diagnosis = (
            "保守：零假设下优效通过率显著低于 alpha，结构可达但实际偏紧，"
            "通常提示样本量/置换轮数不足，而非信号不足。"
        )
    else:
        if abs(float(true_effect)) < 1e-12:
            diagnosis = (
                "校准正常（真效应=0）：优效门通过率≈alpha，说明『锁住』是正确行为，"
                "但通过者不可与 alpha 级噪声区分；非劣效门在真效应 0 下可达，"
                "这才是治理类决策应走的门。"
            )
        else:
            diagnosis = (
                "校准正常（真效应=%+.4f）：优效门通过率≈alpha 基准带内，"
                "非零真效应下通过率反映检验功效。" % float(true_effect)
            )

    caveat = (
        "1) 本诊断用高斯配对差值近似真实回测分布，结论为量级参考而非生产证据；"
        "2) 优效门通过率≈alpha 不等于『无信号』，只等于『通过者不可与噪声区分』；"
        "3) NON_INFERIOR_PASS 只声明未观测到超过 margin 的劣化，不构成增益证据；"
        "4) 真效应非 0 时通过率为检验功效，非假阳率（见 metric_meaning）。"
    )

    return {
        "n_trials": n_trials,
        "n": n,
        "sigma": float(sigma),
        "true_effect": float(true_effect),
        "n_perm": int(n_perm),
        "seed": int(seed),
        "margin": float(margin),
        "family_k": int(family_k),
        "alpha": float(alpha),
        "family_alpha": a_eff,
        "edge_hits": int(edge_hits),
        "ni_hits": int(ni_hits),
        "edge_rate": float(edge_rate),
        "ni_pass_rate": float(ni_rate),
        "se": float(se),
        "band_low": float(band_low),
        "band_high": float(band_high),
        "superiority_verdict_reachable": bool(reachable),
        "reachability_note": reach_note,
        "metric_meaning": metric_meaning,
        "gate_health": health,
        "diagnosis": diagnosis,
        "caveat": caveat,
    }


def gate_governance_rules(
    rules: list[dict],
    backtests: dict[str, dict] | None = None,
) -> list[dict]:
    """对治理规则卡族做「族内 Bonferroni + 非劣效」裁决（影子，恒不落地）。

    治理规则（R1 冻结 auto_apply / R2 样本降权 / R3 归因屏蔽）**不预测号码**，
    因此其闸门不应是「预测增益」（零假设参照下结构性死门），而是「未使基线劣化
    超过 margin」。本函数即这条路径的落地入口。

    Args:
        rules: 治理规则卡列表（每张含 ``rule_id`` 与 ``gate`` 子 dict）。
        backtests: ``{rule_id: backtest_dict}``；**缺失即诚实判定为样本不足**，
            绝不伪造配对数据。

    Returns:
        深拷贝后的新列表（**不修改入参**）。每张卡的 ``gate`` 追加
        ``claim_type / family_k / alpha_eff / margin / p_non_inferiority /
        verdict / insufficient_sample / note / evidence_ref``，且 ``applied``
        恒 ``False``（影子纪律，对齐 P-5 / recency_ab_gate）。
    """
    rules_out = copy.deepcopy(list(rules or []))
    k = len(rules_out)
    a_eff = family_alpha(FDR_ALPHA, k if k > 0 else 1)
    backtests = backtests or {}

    for rule in rules_out:
        gate = rule.get("gate") or {}
        rule["gate"] = gate
        gate["claim_type"] = CLAIM_NON_INFERIORITY
        gate["family_k"] = int(k)
        gate["alpha_eff"] = float(a_eff)
        gate["margin"] = float(DEFAULT_MARGIN)
        gate["applied"] = False
        rule["applied"] = False

        rid = str(rule.get("rule_id") or rule.get("card_id") or "")
        bt = backtests.get(rid)
        if not bt:
            gate["verdict"] = VERDICT_BELOW_GATE
            gate["insufficient_sample"] = True
            gate["p_non_inferiority"] = None
            gate["evidence_ref"] = None
            gate["note"] = "尚无影子期配对数据，按铁律不放行（不得伪造配对样本）"
            continue

        try:
            v, ev = adjudicate_non_inferiority(
                bt,
                margin=float(bt.get("margin", DEFAULT_MARGIN)),
                alpha=a_eff,
            )
        except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning("[ni_gate] 治理卡 %s 裁决异常，降级 BELOW_GATE: %s", rid, exc)
            gate["verdict"] = VERDICT_BELOW_GATE
            gate["insufficient_sample"] = True
            gate["p_non_inferiority"] = None
            gate["evidence_ref"] = None
            gate["note"] = f"裁决异常降级不放行: {exc}"
            continue

        gate["verdict"] = v
        gate["p_non_inferiority"] = ev.get("p_non_inferiority")
        gate["margin"] = ev.get("margin", DEFAULT_MARGIN)
        gate["insufficient_sample"] = bool(ev.get("insufficient_sample", False))
        gate["note"] = ev.get("note", "")
        gate["evidence_ref"] = ev

    return rules_out


__all__ = [
    "CLAIM_NON_INFERIORITY",
    "CLAIM_SUPERIORITY",
    "DEFAULT_CALIB_N",
    "DEFAULT_CALIB_SEED",
    "DEFAULT_CALIB_SIGMA",
    "DEFAULT_CALIB_TRIALS",
    "DEFAULT_MARGIN",
    "HEALTH_ANTI_CONSERVATIVE",
    "HEALTH_CALIBRATED",
    "HEALTH_CONSERVATIVE",
    "HEALTH_NA_EFFECT_NONZERO",
    "HEALTH_UNREACHABLE",
    "VERDICT_BELOW_GATE",
    "VERDICT_EDGE",
    "VERDICT_NON_INFERIOR",
    "adjudicate_claim",
    "adjudicate_non_inferiority",
    "calibrate_gate_null",
    "family_alpha",
    "gate_governance_rules",
]
