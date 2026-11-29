"""SG-11 准入闸门裁决（T12）。

walk-forward 配对差值 + FDR-BH + 置换零分布「双门」 → ``gate_verdict`` + ``evidence``。

铁律（PR-O7 / SG-08 / 诚实报告纪律）：
  - 闸门**只裁**「能否提权（EDGE_DETECTED / BELOW_GATE）」，**不做真伪 / 噪声定性裁决**。
  - evidence / 落盘 schema **禁止** ``is_noise`` / ``falsified`` 一类键。
  - verdict 经 ``normalize_verdict`` 归一；新代码只用 ``VERDICT_BELOW_GATE`` / ``VERDICT_EDGE``，
    禁写裸 ``"NO_EDGE"``（SG-08）。
  - 样本不足（``n < N_MIN`` 或 ``n_perm < N_PERM_MIN``）→ 强制 ``BELOW_GATE`` +
    ``insufficient_sample`` 标记，但 evidence **六字段仍齐全**（不缺键、不放行）。
  - 全链非阻断：本模块纯函数，调用方负责异常捕获与降级。

实现要点：
  - 置换零分布：对配对差值做符号随机翻转，统计 ``|mean(perm)| >= |mean(obs)|`` 的比例 → ``p_perm``
    （双侧，确定性 RNG，seed 固定可复现）。
  - FDR-BH：批量裁决时由 ``apply_fdr`` 跨卡校正 ``fdr_q``，并据修正后的 ``fdr_q`` 复判 edge。
"""
from __future__ import annotations

import logging  # noqa: F401  # O-32 保留历史导入
from typing import Any

import numpy as np

from src.core.adaptive.signal_gate import (
    VERDICT_BELOW_GATE,
    VERDICT_EDGE,
    normalize_verdict,
)
from src.core.self_learn_guidance.constants import (
    FDR_ALPHA,
    N_MIN,
    N_PERM_MIN,
    N_PERM_RUN,
)
from src.core.stats import bh_qvalues
from src.core.utils.logger import get_logger  # O-32 补全：统一 PL5 命名空间

logger = get_logger(__name__)

FDR_METHOD = "fdr_bh"


def _fdr_bh(pvals: Any) -> Any:
    """Benjamini-Hochberg FDR 校正（canonical 实现，无 statsmodels 依赖）。

    Args:
        pvals: 原始 p 值数组（float 列表/ndarray）；``None`` 视为 1.0（不显著）。

    Returns:
        ndarray：与输入同序的 ``q`` 值（FDR 校正后）。
    """
    pvals = np.asarray(
        [1.0 if (p is None) else float(p) for p in (pvals or [])], dtype=float
    )
    if pvals.size == 0:
        return pvals
    return np.asarray(bh_qvalues([float(x) for x in pvals]), dtype=float)


def _permutation_p(
    paired_diffs: Any, n_perm: int, seed: int
) -> tuple[float, float | None]:
    """置换零分布双侧 p 值。

    Args:
        paired_diffs: 配对差值数组（candidate - baseline 每对）。
        n_perm: 置换轮数。
        seed: RNG 种子（确定性）。

    Returns:
        (p_perm, observed_mean)：``p_perm`` 经 +1 平滑避免 0。
    """
    diffs = np.asarray([float(x) for x in (paired_diffs or [])], dtype=float)
    n = diffs.size
    if n == 0:
        return 1.0, None
    obs = float(np.mean(diffs))
    abs_obs = abs(obs)
    rng = np.random.default_rng(int(seed))
    count = 0
    # 仅当 n_perm>=1 时执行；出现次数 +1 平滑
    eff = max(int(n_perm), 1)
    for _ in range(eff):
        signs = rng.integers(0, 2, size=n) * 2 - 1  # ±1
        perm = float(np.mean(diffs * signs))
        if abs(perm) >= abs_obs - 1e-12:
            count += 1
    p = (count + 1) / (eff + 1)
    return float(p), obs


def adjudicate(backtest: dict) -> tuple[str, dict]:
    """对一张候选卡的回测结果做准入裁决。

    Args:
        backtest: dict，至少含
            ``paired_diffs`` (list[float])：candidate - baseline 的逐对差值；
            ``n_perm`` (int, 可选)：置换轮数，缺省 ``N_PERM_RUN``；
            ``seed`` (int, 可选)：RNG 种子，缺省 ``12345``；
            ``n`` (int, 可选)：配对样本量，缺省取 ``len(paired_diffs)``。

    Returns:
        ``(gate_verdict, evidence)``；
        ``evidence`` 固定含六字段 ``paired_diff / p_perm / fdr_q / n / n_perm / seed``，
        **绝不**含 ``is_noise`` / ``falsified`` 键。

    铁律：n < N_MIN 或 n_perm < N_PERM_MIN → 强制 ``BELOW_GATE`` +
    ``insufficient_sample``，但六字段仍齐全（不放行）。

    【2026-09-16·Q-24】缺省 n_perm 由 N_PERM_MIN(200) 提升至 N_PERM_RUN(2000)：
    置换 p 分辨率下限 1/(n_perm+1) 从 1/201 降至 1/2001，配合按族分组 BH
    （apply_fdr_grouped）恢复 EDGE 可达性（闭式依据见 constants.py）。
    """
    paired = [float(x) for x in (backtest.get("paired_diffs") or [])]
    n_perm = int(backtest.get("n_perm", N_PERM_RUN))
    seed = int(backtest.get("seed", 12345))
    n = int(backtest.get("n", len(paired)))

    insufficient = (n < N_MIN) or (n_perm < N_PERM_MIN)

    # 始终填充六字段（即使不足样本也不缺键）
    paired_diff = float(np.mean(paired)) if n > 0 else None
    if n > 0 and n_perm >= 1:
        p_perm, _ = _permutation_p(paired, n_perm, seed)
    else:
        p_perm = None
    # 单卡默认 fdr_q == 原始 p；批量由 apply_fdr 修正
    fdr_q = p_perm

    evidence: dict[str, Any] = {
        "paired_diff": paired_diff,
        "p_perm": p_perm,
        "fdr_q": fdr_q,
        "n": n,
        "n_perm": n_perm,
        "seed": seed,
    }

    if insufficient:
        evidence["insufficient_sample"] = True
        evidence["note"] = (
            f"样本量(n={n})或置换轮数(n_perm={n_perm})低于下限"
            f"(n>={N_MIN}, n_perm>={N_PERM_MIN})，按铁律强制 BELOW_GATE（不提权、不纳入可信集、不锐化）。"
        )
        return (VERDICT_BELOW_GATE, evidence)

    passed = (p_perm is not None) and (p_perm < FDR_ALPHA)
    verdict = VERDICT_EDGE if passed else VERDICT_BELOW_GATE
    return (normalize_verdict(verdict), evidence)


def apply_fdr(verdicts_evidence: list[tuple[str, dict]]) -> list[tuple[str, dict]]:
    """对一批已裁决的 ``(verdict, evidence)`` 做 FDR-BH 跨卡校正，并据 ``fdr_q`` 复判 edge。

    双门语义：置换 ``p_perm`` 显著 **且** FDR 校正后 ``fdr_q`` 显著 → ``EDGE_DETECTED``；
    否则 ``BELOW_GATE``。样本不足的卡保持 ``BELOW_GATE``。

    Args:
        verdicts_evidence: 来自多次 ``adjudicate`` 的 ``(verdict, evidence)`` 列表。

    Returns:
        同序的 ``(verdict, evidence)`` 列表，逐项原地更新 ``fdr_q`` 与 ``gate_verdict``。
    """
    if not verdicts_evidence:
        return []
    pvals = [
        (ev.get("p_perm") if ev.get("p_perm") is not None else 1.0)
        for _, ev in verdicts_evidence
    ]
    qs = _fdr_bh(pvals)
    out: list[tuple[str, dict]] = []
    for (v, ev), q in zip(verdicts_evidence, qs):
        ev["fdr_q"] = float(q)
        if ev.get("insufficient_sample"):
            out.append((VERDICT_BELOW_GATE, ev))
            continue
        passed = (
            ev.get("p_perm") is not None
            and ev["p_perm"] < FDR_ALPHA
            and float(q) < FDR_ALPHA
        )
        out.append(
            (normalize_verdict(VERDICT_EDGE if passed else VERDICT_BELOW_GATE), ev)
        )
    return out


def check_reachability(
    m: int, n_perm: int, alpha: float = FDR_ALPHA
) -> tuple[bool, str]:
    """【2026-09-16·Q-24】族内可达性闭式校验：EDGE 在该 (m, n_perm) 下是否数学可达。

    判据（闭式，不依赖运行数据）：置换 p 分辨率下限 = 1/(n_perm+1)。
    BH 校正后最强候选（rank=1）q ≈ p*m；q < alpha 需 p < alpha/m。
    若 m/(n_perm+1) >= alpha，则即使观测到完美最强信号（p=p_min），
    q 也恒 >= alpha —— EDGE 结构性不可达（死门），与信号强度无关。

    Args:
        m: 本族参与 BH 校正的候选数（insufficient 的卡不计入——它们不进 BH）。
        n_perm: 置换轮数（族内取各卡实际 n_perm 的最大值，保守估计）。
        alpha: FDR 显著性水平（缺省 FDR_ALPHA）。

    Returns:
        (reachable, note)：
        reachable — True 可达 / False 结构性不可达；
        note — 说明文案（告警与 evidence 留痕用）。
    """
    if m <= 0 or n_perm <= 0:
        return True, "无候选或无效参数，跳过可达性校验"
    if m / (n_perm + 1) >= alpha:
        return False, (
            f"结构性不可达: 族内 m={m}, n_perm={n_perm}, "
            f"m/(n_perm+1)={m / (n_perm + 1):.4f} >= alpha={alpha}。"
            f"即使最强信号(p_min=1/{n_perm + 1:.0f})经 BH 放大 q>={alpha * 1:.2f} 也恒超 alpha —— "
            "请提升 n_perm 或细分 FDR 族（见 apply_fdr_grouped）。"
        )
    return True, (
        f"可达: 最强信号 p_min=1/{n_perm + 1:.0f}={1.0 / (n_perm + 1):.5f} < "
        f"alpha/m={alpha / m:.5f}（m={m}），EDGE 数理上可被检出。"
    )


def apply_fdr_grouped(
    verdicts_evidence: list[tuple[str, dict]],
    family_keys: list[Any] | None = None,
) -> list[tuple[str, dict]]:
    """【2026-09-16·Q-24】按族分组做 FDR-BH 校正（同族互校，异族不互罚）。

    旧 ``apply_fdr`` 对全部候选做**全局** BH：当日 L1 候选 m >= alpha*(n_perm+1)
    时最强候选 q 恒超 alpha（闭式死门，09-15 实测 m=104 全拒）。本函数按
    ``family_keys``（生产为 ``(knob, direction.category)`` 族）分组，各组内
    独立 BH —— 组内 m' 小，可达性恢复；且语义正确：只有同族假设才互相
    承担多重比较惩罚。

    每组校正前先做 ``check_reachability`` 族内校验：不可达时组内全部
    evidence 写 ``structurally_unreachable=True`` 并告警（fail-closed 语义：
    不放行，但显式区分「信号不足」与「结构性不可达」，杜绝静默死门）。

    Args:
        verdicts_evidence: 来自多次 ``adjudicate`` 的 ``(verdict, evidence)`` 列表。
        family_keys: 与列表同长的族键（Any 可哈希）；缺省/为空时全部视为
            同一''族，等价旧全局行为（兼容既有调用与测试）。

    Returns:
        同序的 ``(verdict, evidence)`` 列表；evidence 追加 ``fdr_family`` 键。
    """
    if not verdicts_evidence:
        return []
    if family_keys is None or len(family_keys) != len(verdicts_evidence):
        family_keys = [""] * len(verdicts_evidence)

    # 按族聚拢索引（保持输出同序）
    groups: dict[Any, list[int]] = {}
    for i, key in enumerate(family_keys):
        groups.setdefault(key, []).append(i)

    out: list[tuple[str, dict]] = [None] * len(verdicts_evidence)  # type: ignore[list-item]
    for key, idxs in groups.items():
        sub = [verdicts_evidence[i] for i in idxs]
        # 族内可达性校验：insufficient 卡不进 BH，不计入 m'
        _eff = [
            (v, ev) for (v, ev) in sub if not ev.get("insufficient_sample")
        ]
        _m = len(_eff)
        _nperm_max = max((int(ev.get("n_perm", N_PERM_RUN) or 0) for _, ev in _eff), default=0)
        reachable, note = check_reachability(_m, _nperm_max)
        if not reachable:
            logger.warning("[gate] %s", note)
        updated = apply_fdr(sub)
        for i, (v, ev) in zip(idxs, updated):
            ev["fdr_family"] = str(key)
            if not reachable:
                # fail-closed 留痕：结构性不可达显式标注（不伪造 EDGE、不放行）
                ev["structurally_unreachable"] = True
                ev["reachability_note"] = note
            out[i] = (v, ev)
    return out


__all__ = [
    "VERDICT_BELOW_GATE",
    "VERDICT_EDGE",
    "adjudicate",
    "apply_fdr",
    "apply_fdr_grouped",
    "check_reachability",
]
