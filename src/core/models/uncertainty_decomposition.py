# -*- coding: utf-8 -*-
"""不确定性三分量分解（第十一轮 P2-3，2026-12-03）。

## 现状与问题

`pos_result["uncertainty"]` 原为**融合分布的归一化熵**（`entropy / ln(10)`），
只刻画偶然不确定性（aleatoric），不含模型间分歧信息。实测 625 个位置样本：

- `corr(entropy_unc, top8_hit) ≈ -0.009`（几乎零信息量）；
- 四分位命中差 2.85pp，方向正确但落在噪声量级内。

## 本模块的分解（均「越大越不确定」，取值 [0, 1]）

| 分量 | 定义 | 含义 |
|---|---|---|
| `aleatoric` | 融合分布归一化熵 | 结果本身有多分散（与旧 uncertainty 完全一致） |
| `epistemic` | `1 - 模型 top-1 同票率`（归一化） | 6 个模型对「第一名是谁」的分歧 |
| `boundary_risk` | `1 - Σ(top-k 概率)` | 模型自评的漏选概率 |
| `combined` | `aleatoric` 与 `boundary_risk` 等权均值 | 合成分；`epistemic` 仅诊断，不并入 |

## 证据（真实 archive，480 个位置样本，必须如实引用）

| 分量 | corr(·, top8_hit) | 四分位命中差 |
|---|---|---|
| `aleatoric`（旧 uncertainty） | -0.017 | 3.33pp |
| `boundary_risk` | -0.030 | 6.02pp |
| `epistemic`（top-1 同票） | +0.051（以一致度计，方向相反） | 3.34pp |

n=480 时相关系数标准误约 0.046，**三者均未达统计显著**。因此本模块**只提供
可解释的附加字段，绝不改变 top_k / probabilities / uncertainty**；能否用于门控
需累积样本后按 P2-9 式观察再评估。

模块只读、无副作用；任何非法输入/未开启一律返回 None，由调用方跳过字段。
"""
from __future__ import annotations

import math
from typing import Any, Sequence

import numpy as np

from src.core.utils.logger import get_logger

logger = get_logger(__name__)

MODEL_NAMES: tuple[str, ...] = (
    "stacking",
    "hmm",
    "copula",
    "bsts",
    "mamba",
    "itransformer",
)


def _clean_probs(probs: Any) -> np.ndarray | None:
    try:
        arr = np.asarray(probs, dtype=float).ravel()
    except (TypeError, ValueError):
        return None
    if arr.size < 2 or not np.all(np.isfinite(arr)):
        return None
    total = float(arr.sum())
    if total <= 0:
        return None
    return arr / total


def _norm_entropy(arr: np.ndarray) -> float:
    p = arr[arr > 0]
    ent = float(-(p * np.log(p)).sum())
    return float(min(1.0, max(0.0, ent / math.log(arr.size))))


def top1_agreement(top1s: Sequence[int], n_models: int) -> float:
    """模型 top-1 一致度 = 最大同票数 / 模型数，∈ [1/M, 1]；无输入返回 0。"""
    vals = [int(v) for v in top1s if v is not None]
    if not vals or n_models <= 0:
        return 0.0
    _, counts = np.unique(vals, return_counts=True)
    return float(counts.max() / max(1, n_models))


def decompose(
    fused_probs: Any,
    top1s: Sequence[int] | None = None,
    top_k: int = 8,
) -> dict[str, Any] | None:
    """计算三分量不确定性。

    Args:
        fused_probs: 融合后 10 维概率（可为未归一化）。
        top1s: 各模型 top-1 数字（可选；缺失时 epistemic 置 None）。
        top_k: 边界口径 k（默认 8，与生产推荐一致）。

    Returns:
        dict 或 None（输入非法）。
    """
    fused = _clean_probs(fused_probs)
    if fused is None:
        return None

    aleatoric = _norm_entropy(fused)

    k = int(top_k)
    if not (1 <= k < fused.size):
        k = min(max(1, k), fused.size - 1)
    ordered = np.sort(fused)[::-1]
    boundary_margin = float(max(0.0, ordered[k - 1] - ordered[k]))
    boundary_risk = float(min(1.0, max(0.0, 1.0 - float(ordered[:k].sum()))))

    epistemic: float | None = None
    agreement: float | None = None
    n_models_used = 0
    if top1s is not None:
        try:
            vals = [int(v) for v in top1s if v is not None]
            n_models_used = len(vals)
            if n_models_used >= 2:
                agreement = top1_agreement(vals, n_models_used)
                denom = 1.0 - 1.0 / n_models_used
                epistemic = 0.0 if denom <= 0 else float(
                    min(1.0, max(0.0, (1.0 - agreement) / denom))
                )
        except (TypeError, ValueError):
            epistemic, agreement, n_models_used = None, None, 0

    # 合成只并入可离线验证的两项；epistemic 依赖逐模型全分布，仅作诊断。
    combined = float((aleatoric + boundary_risk) / 2.0)

    return {
        "aleatoric": round(aleatoric, 6),
        "epistemic": None if epistemic is None else round(epistemic, 6),
        "boundary_risk": round(boundary_risk, 6),
        "combined": round(combined, 6),
        "model_agreement": None if agreement is None else round(agreement, 6),
        "boundary_margin": round(boundary_margin, 6),
        "top_k": k,
        "n_models": n_models_used,
    }


def from_record(record: dict, top_k: int = 8) -> dict[str, Any] | None:
    """从已构建的位置预测记录计算三分量（只读 fused_probs / model_top_k）。"""
    if not isinstance(record, dict):
        return None
    mtk = record.get("model_top_k") or {}
    top1s: list[int] = []
    if isinstance(mtk, dict):
        for v in mtk.values():
            if isinstance(v, (list, tuple)) and v:
                try:
                    top1s.append(int(v[0]))
                except (TypeError, ValueError):
                    continue
    return decompose(record.get("fused_probs"), top1s=top1s or None, top_k=top_k)


def summary_from_record(enh_cfg: Any, record: dict) -> dict[str, Any] | None:
    """读 enhancement 配置并计算；关闭/异常一律 None（绝不阻断主链）。"""
    try:
        cfg: dict = {}
        if isinstance(enh_cfg, dict):
            raw = enh_cfg.get("uncertainty_decomposition")
            if isinstance(raw, dict):
                cfg = raw
        # 配置缺失/类型损坏 → 按默认开启处理（只附加诊断字段，零数值影响）
        if cfg.get("enabled", True) is False:
            return None
        return from_record(record, top_k=int(cfg.get("top_k", 8)))
    except Exception as _e:  # 边界统一捕获异常并记录（含异常对象）
        logger.debug("[uncertainty] 分解失败(非阻断): %s", _e)
        return None
