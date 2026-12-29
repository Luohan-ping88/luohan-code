"""``EnhancedPL5Predictor.predict`` / ``fit`` 的确定性阶段（纯函数，2026-12-29 客户授权重构）。

本模块只做一件事：把原先内联在
``src/core/models/enhanced_predictor.py`` 的 ``predict_position`` / ``fit`` 里
**已经是纯计算**的片段（逐模型概率 → 弃权权重 → 加权融合 → 温度缩放 → 投票 →
混合 → 反饥饿 → top3_gap → 熵/top_k → 只读打点）抽出来，变成可单测、无副作用、
无 I/O、无日志的函数。

逐位等价约束（重构不得改变结果）
--------------------------------
1. **浮点运算顺序逐字保留**：例如加权融合仍按
   ``stacking → hmm → copula → bsts → mamba → itransformer`` 从左到右累加
   （Python 的 ``a+b+c`` 与顺序累加在 IEEE754 下等价，换顺序则不等价）。
2. **归一化 eps 差异是原始语义**：多数归一化用 ``/ (sum + 1e-12)``；
   原 ``_legacy_resolve_fusion_weights`` 的 dynamic 分支用 ``/ sum``（**无 eps**）——
   该函数未在本模块重写，仍在 mixin 里，差异不被"顺手统一"。
3. **top_k 平秩 tie-break**：全部 ``argsort(-p, kind="stable")``，即
   「概率降序；概率相等时**数字下标小者在前**」（stable 排序保留原始下标顺序）。
   见 :func:`select_top_k_indices` 与 :func:`top_k_voting`。
4. **不做异常兜底**：原代码在此段没有额外 try/except（外层 ``predict_position``
   统一捕获），故本模块也不加，保持"异常向上抛"的同一行为边界。

未抽取（仍在 ``predict_position`` 内，因为它们有副作用/依赖外部状态）
--------------------------------------------------------------------
``_apply_short_window_break_blend``（读监测器 state）、
``_apply_human_corrections_if_enabled``（读 logs/applied_corrections.json）、
``_digit_bias_recalibration`` / ``_predictor_runtime.apply_configured_shrinkage``
（读证据文件，fail-open）、``_persist_*`` 落盘、``_mpl`` / ``_dguard`` 影子台账、
conformal / signal_gate 元数据 —— 这些只做**元数据**或**文件**副作用，
数值链上的确定性部分已全部在本模块。
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np

#: 参与融合的 6 个模型，顺序即权重下标顺序（⛔ 不得调整：改序即改权重绑定）
MODEL_NAMES: tuple[str, ...] = (
    "stacking",
    "hmm",
    "copula",
    "bsts",
    "mamba",
    "itransformer",
)

#: 归一化下限（与 ``predict`` 内联值一致；改动即改变输出）
EPS: float = 1e-12

#: 弃权判定阈值：常数分布（ptp < 1e-9）视为弃权模型，权重置 0 后重归一化
ABSTAIN_PTP_EPS: float = 1e-9

#: Top-K 边界余量「过薄」阈值（原内联 ``_o15_thin = margin < 1e-3``）
TOPK_MARGIN_THIN: float = 1e-3

#: copula 单调斜坡打点用的 top-K 宽度（原内联硬编码 8）
COPULA_RAMP_K: int = 8

#: 反饥饿触发门槛（与 ``src.core.constants`` 的生产值绑定处见 predict 调用点）
#: 这里不重复常量，由调用方传入，避免两处真源漂移。


# ──────────────────────────────────────────────────────────────────────────
# 基础归一化 / 分布构造
# ──────────────────────────────────────────────────────────────────────────
def uniform_distribution(n_digits: int = 10) -> np.ndarray:
    """均匀分布 ``1/n``（原代码多处 ``np.ones(10) / 10`` 的唯一实现）。"""
    return np.ones(n_digits) / n_digits


def normalize_distribution(probs: np.ndarray, eps: float = EPS) -> np.ndarray:
    """``p / (sum(p) + eps)`` —— 与原内联归一化逐位一致（含 eps 位置）。"""
    arr = np.asarray(probs, dtype=float)
    return arr / (arr.sum() + eps)


def distribution_entropy(probs: np.ndarray, eps: float = EPS) -> float:
    """香农熵（原内联 ``-np.sum(p * np.log(p + 1e-12))``）。"""
    arr = np.asarray(probs, dtype=float)
    return float(-np.sum(arr * np.log(arr + eps)))


def normalized_uncertainty(probs: np.ndarray, n_digits: int = 10) -> float:
    """归一到 [0,1] 的不确定度 ``entropy / log(10)``（原 ``pos_result["uncertainty"]``）。"""
    return float(distribution_entropy(probs) / np.log(n_digits))


# ──────────────────────────────────────────────────────────────────────────
# 冻结 1：弃权权重 + 加权融合
# ──────────────────────────────────────────────────────────────────────────
def compute_effective_weights(
    weights: Sequence[float],
    model_probs: Sequence[np.ndarray],
    ptp_eps: float = ABSTAIN_PTP_EPS,
) -> tuple[np.ndarray, list[int]]:
    """【2026-11-03 F2】弃权模型不占权重 —— 返回 ``(weights_effective, abstained_idx)``。

    原文（``predict`` 内联）语义：
      * 用 ``min(权重下标)`` 对齐 ``model_probs``，逐个检查 ``np.ptp(p) < 1e-9``；
        ptp 为 0 表示该模型输出常数分布（如 copula 预测期按设计弃权）⇒ 弃权；
      * 弃权位权重置 0，其余按 ``sum`` 重归一化；
      * **若全部弃权**（重归一化分母为 0）⇒ 回到**原权重**并清空弃权表，
        避免除零（原代码注释："全部弃权 → 回到原权重，避免除零"）。
      * ``weights_used`` 仍记原权重，本函数只给 ``weights_effective`` 用。

    Args:
        weights: 6 维原始融合权重（长度须与 ``model_probs`` 一致）。
        model_probs: 6 个 10 维概率向量，顺序同 :data:`MODEL_NAMES`。
        ptp_eps: 弃权判定阈值（默认 1e-9，与生产一致）。

    Returns:
        ``(weights_effective, abstained_indices)``；全部弃权时 ``abstained_indices == []``
        且 ``weights_effective`` 等于原始权重的拷贝。
    """
    weff = np.asarray(weights, dtype=float).copy()
    abstain = [
        i
        for i, p in enumerate(model_probs)
        if float(np.ptp(np.asarray(p, dtype=float))) < ptp_eps
    ]
    if abstain:
        weff[abstain] = 0.0
        total = float(weff.sum())
        if total > 0:
            weff = weff / total
        else:  # 全部弃权 → 回到原权重，避免除零
            weff = np.asarray(weights, dtype=float).copy()
            abstain = []
    return weff, abstain


def fuse_weighted_probabilities(
    weights: Sequence[float],
    model_probs: Sequence[np.ndarray],
    eps: float = EPS,
) -> np.ndarray:
    """加权融合并归一化：``sum_i w_i * p_i``，再 ``/(sum + eps)``。

    ⛔ 累加顺序固定为 ``stacking → hmm → copula → bsts → mamba → itransformer``，
    与原文的显式六项相加逐位一致（IEEE754 下换序会改变末位）。
    ``weights`` 传的是 **weights_effective**（弃权已剔除）。

    无零和护栏：若权重全 0，结果为全 0 向量 —— 这是**原代码行为**，不得擅自加保护。
    """
    total = np.asarray(weights[0], dtype=float) * np.asarray(model_probs[0], dtype=float)
    for i in range(1, len(model_probs)):
        total = total + np.asarray(weights[i], dtype=float) * np.asarray(
            model_probs[i], dtype=float
        )
    return total / (total.sum() + eps)


# ──────────────────────────────────────────────────────────────────────────
# 冻结 2：温度缩放
# ──────────────────────────────────────────────────────────────────────────
def compute_temperature(probs: np.ndarray, eps: float = EPS) -> float:
    """温度系数：熵越高越平滑（方向已校正，见 ``_compute_temperature`` 长注释）。

    ``entropy_norm = -sum(p*log(p+eps))/log(10)``，``T = clip(0.5 + 1.5*entropy_norm, 0.5, 2.0)``。
    """
    arr = np.asarray(probs, dtype=float)
    entropy = -np.sum(arr * np.log(arr + eps)) / np.log(10)
    temperature = 0.5 + 1.5 * entropy
    temperature = np.clip(temperature, 0.5, 2.0)
    return float(temperature)


def apply_temperature_scaling(
    probs: np.ndarray, temperature: float, eps: float = EPS
) -> np.ndarray:
    """``softmax(log(p)/T)`` 等价写法：``exp(log(p+eps)/T)`` 再归一化。"""
    arr = np.asarray(probs, dtype=float)
    scaled = np.exp(np.log(arr + eps) / temperature)
    return scaled / (scaled.sum() + eps)


# ──────────────────────────────────────────────────────────────────────────
# 冻结 3：Top-K 投票 / 秩一致性
# ──────────────────────────────────────────────────────────────────────────
def top_k_voting(
    all_probs: Sequence[np.ndarray], weights: Sequence[float], top_k: int = 5
) -> np.ndarray:
    """Top-K 集成投票（原 ``WeightOptimizationMixin._top_k_voting`` 的实现体）。

    规则逐字保留：
      * 每个模型按 ``argsort(-p, kind="stable")`` 取前 ``top_k``（平秩 → 小数字优先）；
      * 名次权重 1st=0.5、2nd~3rd=0.3、其余=0.2；置信度 ``1 + p*2``；
      * 被 ≥2 个模型选中的数字乘 ``1 + (cnt-1)*0.15``；被 0 个选中的置 0.001；
      * 归一化；若 top1-top2 差 > 0.3 则对 top1 做 0.7 阻尼并把溢出按比例回填；
      * 末尾再归一化。

    ``weights`` 传的是**原始 weights**（原文 voting 用 ``weights`` 而非 ``weff``）。
    """
    votes = np.zeros(10)
    vote_counts = np.zeros(10)

    for probs, weight in zip(all_probs, weights):
        sorted_indices = np.argsort(-probs, kind="stable")
        sorted_probs = probs[sorted_indices]

        for idx, pos in enumerate(sorted_indices[:top_k]):
            prob_value = sorted_probs[idx]
            if idx == 0:
                rank_weight = 0.5
            elif idx <= 2:
                rank_weight = 0.3
            else:
                rank_weight = 0.2
            confidence_boost = 1 + prob_value * 2
            votes[pos] += weight * rank_weight * confidence_boost
            vote_counts[pos] += 1

    for i in range(10):
        if vote_counts[i] >= 2:
            consistency_bonus = 1 + (vote_counts[i] - 1) * 0.15
            votes[i] *= consistency_bonus
        elif vote_counts[i] == 0:
            votes[i] = 0.001

    votes = votes / (votes.sum() + EPS)

    sorted_votes = np.sort(votes)[::-1]
    if len(sorted_votes) >= 2:
        max_diff = sorted_votes[0] - sorted_votes[1]
        if max_diff > 0.3:
            damp_factor = 0.7
            max_idx = np.argmax(votes)
            excess = votes[max_idx] * (1 - damp_factor)
            votes[max_idx] *= damp_factor
            other_sum = votes.sum() - votes[max_idx]
            if other_sum > 0:
                votes = votes + excess * votes / other_sum

    return votes / (votes.sum() + EPS)


def rank_consistency_scores(all_probs: Sequence[np.ndarray], top_k: int = 10) -> np.ndarray:
    """秩加权一致性分（原内联 ``compute_top_k_consistency``）。

    ⚠ 该分量已从 ``p_final`` 剔除（PV-1+PV-2），现**仅供 fusion_trace 审计留痕**；
    保留计算是为了让历史 trace 行继续可比，且一旦有人把权重改回非 0 能立刻暴露。

    每模型 ``argsort(-p, kind="stable")[:top_k]``，第 idx 名加 ``(top_k-idx)/top_k``，
    再除以模型数。注意该向量 ``sum`` 恒等于 ``top_k*(top_k+1)/2/top_k`` 量级，
    **不是概率分布**（这正是它被剔除的原因）。
    """
    consistency_scores = np.zeros(10)
    for probs in all_probs:
        top_indices = np.argsort(-np.asarray(probs, dtype=float), kind="stable")[:top_k]
        for idx, pos in enumerate(top_indices):
            consistency_scores[pos] += (top_k - idx) / top_k
    return consistency_scores / len(all_probs)


# ──────────────────────────────────────────────────────────────────────────
# 冻结 4：融合混合（weighted / consensus 两口径）
# ──────────────────────────────────────────────────────────────────────────
def resolve_mix_weights(ensemble_method: str | None) -> tuple[float, float]:
    """混合系数：``voting`` ⇒ (0.35, 0.65)；其它（默认 weighted）⇒ (0.65, 0.25)。

    原文另有 ``spread_cond`` 高扩散分支，2026-10-24 已判定为死分支（实测 20/20 恒 False）
    并剔除；``spread_cond`` 仍由 :func:`compute_mix_spreads` 计算，仅供 trace 对账。
    """
    if ensemble_method == "voting":
        return 0.35, 0.65
    return 0.65, 0.25


def compute_mix_spreads(
    p_scaled: np.ndarray, p_voted: np.ndarray
) -> tuple[float, float, bool]:
    """返回 ``(spread_scaled, spread_voted, spread_cond)``，供 trace 与审计对账。

    ``spread = max - min``（长度 <2 时置 0，与原内联三元表达式一致）；
    ``spread_cond = scaled > 0.2 and voted > 0.15``（死分支判据，保留仅为留痕）。
    """
    s_scaled = np.sort(np.asarray(p_scaled, dtype=float))[::-1]
    s_voted = np.sort(np.asarray(p_voted, dtype=float))[::-1]
    spread_scaled = s_scaled[0] - s_scaled[-1] if len(s_scaled) >= 2 else 0
    spread_voted = s_voted[0] - s_voted[-1] if len(s_voted) >= 2 else 0
    cond = bool(spread_scaled > 0.2 and spread_voted > 0.15)
    return float(spread_scaled), float(spread_voted), cond


def consensus_fusion(
    all_probs: Sequence[np.ndarray], weights: Sequence[float], eps: float = EPS
) -> np.ndarray:
    """【2026-11-03 F1】共识优先融合（``fusion_mode == "consensus"``）。

    主序 = 被几个模型选进各自 top8（出现次数）；次序 = 平均名次：
    ``score = cnt*10 + (9 - avg_rank)``（``cnt>0``），``cnt==0`` 时置 0.001；
    末尾归一化。次数项乘 10 ⇒ 次数差 1 必然压过名次差（名次项域 1~8）。

    ``weights`` 在此分支**不参与数值**（原文 ``zip(all_probs, weights)`` 仅解包），
    保留形参只为与原调用点签名一致。
    """
    cnt = np.zeros(10)
    rank_sum = np.zeros(10)
    for probs in all_probs:
        idx = np.argsort(-np.asarray(probs, dtype=float), kind="stable")[:8]
        for r, d in enumerate(idx, start=1):
            cnt[d] += 1
            rank_sum[d] += r
    avg = np.where(cnt > 0, rank_sum / np.maximum(cnt, 1), 0.0)
    score = cnt * 10.0 + np.where(cnt > 0, 9.0 - avg, 0.0)
    score = np.where(cnt == 0, 0.001, score)
    return score / (score.sum() + eps)


def mix_fusion_components(
    p_scaled: np.ndarray,
    p_voted: np.ndarray,
    fused_weight: float,
    voted_weight: float,
    eps: float = EPS,
) -> np.ndarray:
    """默认（weighted）混合：``fw*p_scaled + vw*p_voted`` 再归一化。

    consistency 分量权重恒 0（2026-10-24 剔除），故不出现于本函数签名。
    """
    mixed = fused_weight * np.asarray(p_scaled, dtype=float) + voted_weight * np.asarray(
        p_voted, dtype=float
    )
    return mixed / (mixed.sum() + eps)


# ──────────────────────────────────────────────────────────────────────────
# 冻结 5：退化守卫（反饥饿 / top3_gap 二次温度）
# ──────────────────────────────────────────────────────────────────────────
def apply_antistarvation_floor(
    p_final: np.ndarray,
    min_prob: float,
    min_ratio: float,
    eps: float = EPS,
) -> tuple[np.ndarray, bool]:
    """方案A+ 反饥饿校正（仅退化位生效，健康位零影响）。

    触发：``min(p) < min_prob`` **或** ``max(p) > 0 and min/max < min_ratio``。
    校正：把低于下限的"饥饿"数字单独抬到 ``min_prob``，差额从健康位**按比例**扣减
    （保持 ``sum = 1``，健康位相对结构不失真）；若健康位不足（``extra <= 0`` 或无健康位）
    则退化为 ``clip + 归一``（原注释："极少触发"）。

    NaN 行为沿用原式：``nan < min_prob`` 为 False、``nan/nan`` 为 nan 亦 False ⇒
    不触发、原样返回（不吞 NaN，也不额外兜底）。

    Returns:
        ``(p_final_out, floor_applied)``；返回的是**新数组**（不改入参）。
    """
    p = np.asarray(p_final, dtype=float).copy()
    degenerate = p.min() < min_prob or (
        p.max() > 0 and p.min() / p.max() < min_ratio
    )
    if not degenerate:
        return p, False
    floor = min_prob
    hungry = p < floor
    if hungry.any():
        extra = float((floor - p[hungry]).sum())
        healthy = ~hungry
        if healthy.any() and extra > 0:
            p[hungry] = floor
            healthy_sum = float(p[healthy].sum())
            p[healthy] = p[healthy] * (1.0 - extra) / max(healthy_sum, eps)
        else:
            # 极端：健康位不足，退化为 clip + 归一（原代码极少数分支）
            p = np.where(p < floor, floor, p)
            p = p / (p.sum() + eps)
    return p, True


def apply_top3_gap_temperature(
    p_final: np.ndarray,
    gap_threshold: float = 0.05,
    temperature: float = 1.0,
    eps: float = EPS,
) -> np.ndarray:
    """top3 差距过小时的二次温度（``temperature=1.0`` ⇒ 不缩放）。

    原文：``top3_gap = sorted[0] - sorted[2]``；``< 0.05`` 时按
    ``exp(log(p+eps)/1.0)`` 重算并归一（零假设参照下不该强行锐化）。
    注意即使 T=1，该步仍有 ``exp/log`` 往返与重归一的**浮点效应**，故必须保留。

    返回新数组；未触发时返回入参的拷贝（原代码行为等价）。
    """
    p = np.asarray(p_final, dtype=float)
    sorted_final = np.sort(p)[::-1]
    if len(sorted_final) >= 3:
        top3_gap = sorted_final[0] - sorted_final[2]
        if top3_gap < gap_threshold:
            p = np.exp(np.log(p + eps) / temperature)
            p = p / (p.sum() + eps)
    return np.array(p, dtype=float, copy=True)


# ──────────────────────────────────────────────────────────────────────────
# 冻结 6：top_k 选择 / 逐模型 top_k
# ──────────────────────────────────────────────────────────────────────────
def select_top_k_indices(probs: np.ndarray, top_k: int) -> np.ndarray:
    """稳定降序取前 ``top_k`` 下标。

    tie-break（**契约，不得改**）：``np.argsort(-p, kind="stable")`` ⇒
    概率相等时**数字下标小者优先**（0 < 1 < ... < 9）。这消除了旧
    ``quicksort + [::-1]`` 的平秩抖动（"万位固定排除 2/7"类缺陷根因）。
    """
    return np.argsort(-np.asarray(probs, dtype=float), kind="stable")[:top_k]


def model_top_k_map(
    model_probs: Mapping[str, np.ndarray], k: int = 8
) -> dict[str, list[int]]:
    """逐模型 Top-k 数字（落盘审计用；``model_top_k`` 键）。同 :func:`select_top_k_indices` 口径。"""
    return {
        name: [int(x) for x in select_top_k_indices(np.asarray(probs, dtype=float), k)]
        for name, probs in model_probs.items()
    }


# ──────────────────────────────────────────────────────────────────────────
# 冻结 7：只读打点（O-23 斜坡 / O-15 边界余量）
# ──────────────────────────────────────────────────────────────────────────
def detect_copula_ramp(
    p_copula: np.ndarray, k: int = COPULA_RAMP_K
) -> dict[str, Any] | None:
    """【O-23 影子观测】检测 copula top-k 是否退化为单调斜坡；非斜坡返回 ``None``。

    只做判定与度量（不含日志、不累加计数器、**不写回任何向量**）：
    ``amp = max/(min+1e-12)``、``l1 = sum(|p - 0.1|)``、``direction ∈ {asc, desc}``。
    调用方（``predict_position``）负责计数器与告警去重，保持原有"每位置每周期
    ≤1 条"的打点预算不变。
    """
    arr = np.asarray(p_copula, dtype=float)
    order = np.argsort(-arr, kind="stable")
    top = [int(x) for x in order[:k]]
    if len(top) < 2:
        return None
    asc = all(top[i + 1] > top[i] for i in range(len(top) - 1))
    desc = all(top[i + 1] < top[i] for i in range(len(top) - 1))
    if not (asc or desc):
        return None
    return {
        "direction": "asc" if asc else "desc",
        "top_k": top,
        "amplitude": float(arr.max() / (arr.min() + EPS)),
        "l1_from_uniform": float(np.abs(arr - 0.1).sum()),
    }


def compute_topk_margin(p_final: np.ndarray, top_k: int) -> dict[str, Any] | None:
    """【O-15 打点】第 k 名 vs 第 k+1 名的入选边界余量（只读，零数值影响）。

    返回 ``None`` 当 ``top_k`` 不在 ``(0, len(p))`` 开区间内（原内联
    ``if 0 < _o15_k < len(_o15_desc)`` 的等价早退）。
    ``min_gap_in`` 为 Top-K **内部**相邻间隔最小值（``top_k==1`` 时 NaN），
    2026-09-26 起仅作附带字段、不参与触发判定。
    """
    arr = np.asarray(p_final, dtype=float)
    order = np.argsort(-arr, kind="stable")
    desc = arr[order]
    k = int(top_k)
    if not (0 < k < len(desc)):
        return None
    margin = float(desc[k - 1] - desc[k])
    if k > 1:
        min_gap = float(np.min(desc[: k - 1] - desc[1:k]))
    else:
        min_gap = float("nan")
    return {
        "margin": margin,
        "min_gap_in": min_gap,
        "in_digit": int(order[k - 1]),
        "p_in": float(desc[k - 1]),
        "out_digit": int(order[k]),
        "p_out": float(desc[k]),
        "top_k_order": [int(x) for x in order[:k]],
        "thin": bool(margin < TOPK_MARGIN_THIN),
    }


# ──────────────────────────────────────────────────────────────────────────
# 冻结 8：predict 末端元数据（贝叶斯入参 / 候选自检）
# ──────────────────────────────────────────────────────────────────────────
def build_bayesian_input(
    result: Mapping[str, dict[str, Any]], n_digits: int = 10, eps: float = EPS
) -> dict[str, np.ndarray]:
    """把 ``{pos: {"top_k", "probabilities"}}`` 还原成 10 维分布（贝叶斯量化器入参）。

    原内联逻辑：按 ``zip(top_k, probabilities)`` 落到对应数字位（越界数字跳过，
    缺失位保持 0），再 ``/(sum+eps)``。仅取 ``top_k`` 个候选 ⇒ 未入选数字为 0。
    """
    out: dict[str, np.ndarray] = {}
    for pos, data in result.items():
        probs = np.zeros(n_digits)
        for num, prob in zip(data["top_k"], data["probabilities"]):
            if 0 <= num < n_digits:
                probs[num] = prob
        out[pos] = probs / (probs.sum() + eps)
    return out


def collect_top_k_candidate_issues(
    result: Mapping[str, Any], top_k: int
) -> list[str]:
    """【F3 输出自检】候选合法性检查，返回**告警文案列表**（不打印、不阻断）。

    文案与原内联 ``logger.warning`` 的 f-string **逐字一致**，调用方按序 warning 即可
    保持日志逐条相同。检查顺序（命中即跳过该位置的后续检查，与原 ``continue`` 一致）：
      1. 非 dict ⇒ 跳过（原文 ``if not isinstance(...): continue``，无日志）；
      2. ``top_k`` 非 list ⇒ 一条告警后跳过；
      3. 长度 != ``top_k``；
      4. 含重复候选；
      5. 含越界/非整数。
    """
    issues: list[str] = []
    for pos, payload in result.items():
        if not isinstance(payload, dict):
            continue
        tk = payload.get("top_k")
        if not isinstance(tk, list):
            issues.append(f"[predict 自检] {pos} top_k 缺失或非列表: {tk!r}")
            continue
        if len(tk) != top_k:
            issues.append(f"[predict 自检] {pos} top_k 长度 {len(tk)} != {top_k}: {tk}")
        if len(set(tk)) != len(tk):
            issues.append(f"[predict 自检] {pos} top_k 含重复候选: {tk}")
        bad = [d for d in tk if not isinstance(d, int) or not (0 <= d <= 9)]
        if bad:
            issues.append(f"[predict 自检] {pos} top_k 含越界/非整数: {bad} in {tk}")
    return issues


# ──────────────────────────────────────────────────────────────────────────
# fit 侧阶段（纯判定 / 可选深度模型训练包装）
# ──────────────────────────────────────────────────────────────────────────
@dataclass(frozen=True)
class TrainingModuleSummary:
    """``fit`` 收尾时的模块完整性判定结果（等价原内联 ``basic_modules_fitted`` 等）。"""

    basic_fitted: bool
    v10_fitted: bool
    stacking_positions: int
    hmm_positions: int
    bsts_positions: int
    copula_present: bool
    mamba_present: bool
    itransformer_present: bool
    bayesian_present: bool


def summarize_training_modules(
    *,
    stacking: Mapping[str, Any],
    hmm_models: Mapping[str, Any],
    copula_model: Any,
    bsts_models: Mapping[str, Any],
    mamba_predictor: Any,
    itransformer_predictor: Any,
    bayesian_quantifier: Any,
) -> TrainingModuleSummary:
    """判定基础模块 / V10 模块是否训练完整（原文内联布尔表达式，逐字保留）。

    基础完整 = ``bool(stacking) and bool(hmm_models) and copula is not None
    and bool(bsts_models)``；V10 完整 = mamba + itransformer + bayesian 三者在位。
    纯判定，无日志（原 ``logger.warning/info`` 分支留在 ``fit`` 内以保日志一致）。
    """
    basic = bool(stacking) and bool(hmm_models) and copula_model is not None and bool(
        bsts_models
    )
    v10 = (
        mamba_predictor is not None
        and itransformer_predictor is not None
        and bayesian_quantifier is not None
    )
    return TrainingModuleSummary(
        basic_fitted=basic,
        v10_fitted=v10,
        stacking_positions=len(stacking),
        hmm_positions=len(hmm_models),
        bsts_positions=len(bsts_models),
        copula_present=copula_model is not None,
        mamba_present=mamba_predictor is not None,
        itransformer_present=itransformer_predictor is not None,
        bayesian_present=bayesian_quantifier is not None,
    )


def fit_optional_model(
    factory: Callable[[], Any],
    data: Mapping[str, np.ndarray],
    *,
    epochs: int = 20,
    verbose: bool = False,
) -> tuple[Any | None, str | None]:
    """训练"可选/非致命"深度模型（mamba / iTransformer 共用）。

    原文两处结构完全相同：``factory()`` → ``.fit(data, epochs=20, verbose=False)``，
    失败**不阻断训练**，仅告警并把该模块置 ``None``。这里只抽机制，日志仍留调用方
    （保证告警文案与触发条件逐字不变）。

    Returns:
        ``(model_or_None, error_message_or_None)``；成功时 error 为 ``None``。
    """
    try:
        model = factory()
        model.fit(data, epochs=epochs, verbose=verbose)
        return model, None
    except (RuntimeError, ValueError, TypeError, MemoryError, ImportError,
            OSError, AttributeError, KeyError) as exc:
        # 可选深度模型（torch/lightgbm）的已知失败面：训练期运行时错误、参数/形状不合法、
        # OOM、依赖缺失、后端缺属性/键。故意不接 AssertionError/SystemExit 等程序性信号，
        # 使其仍能上抛；「非致命」语义由调用方把 None 当作跳过。
        return None, str(exc)


__all__ = [
    "ABSTAIN_PTP_EPS",
    "COPULA_RAMP_K",
    "EPS",
    "MODEL_NAMES",
    "TOPK_MARGIN_THIN",
    "TrainingModuleSummary",
    "apply_antistarvation_floor",
    "apply_temperature_scaling",
    "apply_top3_gap_temperature",
    "build_bayesian_input",
    "collect_top_k_candidate_issues",
    "compute_effective_weights",
    "compute_mix_spreads",
    "compute_temperature",
    "compute_topk_margin",
    "consensus_fusion",
    "detect_copula_ramp",
    "distribution_entropy",
    "fit_optional_model",
    "fuse_weighted_probabilities",
    "mix_fusion_components",
    "model_top_k_map",
    "normalize_distribution",
    "normalized_uncertainty",
    "rank_consistency_scores",
    "resolve_mix_weights",
    "select_top_k_indices",
    "summarize_training_modules",
    "top_k_voting",
    "uniform_distribution",
]
