#!/usr/bin/env python3
"""src/core/fusion/prior_shrink_shadow.py

融合层「向收缩边际回拉」的**影子通道**（2026-12-16）。

为什么需要它
------------
2026-12-15 的实验结论：生产 ``fused_probs`` 的 log-loss（2.31949）**劣于均匀分布**
（2.30259），而把融合输出沿对数线性方向向分层经验贝叶斯（HD-EB）收缩边际回拉
``w=0.75`` 后，log-loss 在后半段 46 期上显著下降（Δ=−0.0214，95% CI
[−0.0385, −0.0042]）。结论虽然有证据，但 46 期样本不足以直接改生产口径，
因此先走**影子通道**：每期照常产出 ``fused_probs``，同时另算一份回拉后的
``shadow_probs`` 并落盘比对，供后续 N 期累积评估。

三条硬约束（与 ``src/core/adaptive/orientation_head.py`` 的影子通道同构）
--------------------------------------------------------------------------
1. **绝不改生产输出**：本模块只读 ``models/prediction_history.json``，
   只写 ``logs/shadow/fusion_prior_shadow.jsonl``，不写回任何生产文件。
2. **配置化开关**：``config/fusion_prior_shadow.json`` 的 ``enabled`` 默认 ``false``；
   ``apply_weight`` 恒为 0（即使被误配成非 0，本模块也只当 0 用并告警）。
3. **fail-open**：任何异常只记 warning，绝不阻断主链（调用方同样包一层）。

接入点
------
``src/app/tasks/feedback.py`` 的「影子接线」段（与 Δ-head 影子并排），
由日循环每个 cycle 调用一次；不参与预测链的任何计算。
"""

from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path
from typing import Any

import numpy as np

from src.core.utils.logger import get_logger
from src.research import pl5_bayes_decoder as B

LOGGER = get_logger("PL5.core.fusion.prior_shrink_shadow")

REPO_ROOT = Path(__file__).resolve().parents[3]
CONFIG_PATH = REPO_ROOT / "config" / "fusion_prior_shadow.json"
PRODUCTION_PREDICTION_PATH = REPO_ROOT / "models" / "prediction_history.json"
PROCESSED_CSV_PATH = REPO_ROOT / "data" / "processed" / "pl5_processed.csv"

DEFAULT_CONFIG: dict[str, Any] = {
    "enabled": False,
    "shadow_weight": 0.75,
    "apply_weight": 0.0,
    "prior_window": 200,
    "alpha": 0.5,
    "log_path": "logs/shadow/fusion_prior_shadow.jsonl",
}

__all__ = [
    "build_prior_probs",
    "is_enabled",
    "load_config",
    "log_linear_pullback",
    "run_shadow",
]


# ---------------------------------------------------------------------------
# 配置
# ---------------------------------------------------------------------------


def load_config(path: Path | None = None) -> dict[str, Any]:
    """读取影子配置并与默认值合并；非法值回退默认并告警（不抛异常）。

    Args:
        path: 配置文件路径；``None`` 时用 ``config/fusion_prior_shadow.json``。

    Returns:
        合并后的配置字典（至少包含 ``DEFAULT_CONFIG`` 的全部键）。
    """
    cfg = dict(DEFAULT_CONFIG)
    p = Path(path) if path is not None else CONFIG_PATH
    if not p.exists():
        LOGGER.info("[shadow] 未找到配置 %s，按默认禁用处理", p)
        cfg["enabled"] = False
        return cfg
    try:
        with open(p, encoding="utf-8") as fh:
            raw = json.load(fh)
        if not isinstance(raw, dict):
            raise ValueError("配置根节点必须是对象")
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        LOGGER.warning("[shadow] 配置读取失败(%s)，按默认禁用处理: %r", p, exc)
        cfg["enabled"] = False
        return cfg

    for key in DEFAULT_CONFIG:
        if key in raw:
            cfg[key] = raw[key]

    try:
        cfg["shadow_weight"] = float(cfg["shadow_weight"])
        cfg["prior_window"] = int(cfg["prior_window"])
        cfg["alpha"] = float(cfg["alpha"])
    except (TypeError, ValueError):
        LOGGER.warning("[shadow] 配置数值非法，回退默认值")
        return dict(DEFAULT_CONFIG, enabled=False)

    if not 0.0 <= cfg["shadow_weight"] <= 1.0:
        LOGGER.warning("[shadow] shadow_weight 越界(%s)，回退 0.75", cfg["shadow_weight"])
        cfg["shadow_weight"] = 0.75
    if cfg["prior_window"] < 30:
        LOGGER.warning("[shadow] prior_window 过小(%s)，回退 200", cfg["prior_window"])
        cfg["prior_window"] = 200

    # apply_weight 是「绝不生效」的保险丝：任何非 0 配置都被强制归零并留痕
    try:
        apply_w = float(cfg.get("apply_weight", 0.0))
    except (TypeError, ValueError):
        apply_w = 0.0
    if apply_w != 0.0:
        LOGGER.warning("[shadow] apply_weight=%s 被强制归零（影子通道不得改生产）", apply_w)
    cfg["apply_weight"] = 0.0
    cfg["enabled"] = bool(cfg.get("enabled", False))
    return cfg


def is_enabled(path: Path | None = None) -> bool:
    """影子通道是否启用（只读配置，零计算；禁用时调用方零开销跳过）。"""
    return bool(load_config(path).get("enabled"))


# ---------------------------------------------------------------------------
# 核心数学：对数线性回拉
# ---------------------------------------------------------------------------


def log_linear_pullback(probs: Any, prior: Any, weight: float) -> np.ndarray:
    """``p' ∝ p^{1−w} · π^{w}``（逐位置、按行归一），``w ∈ [0,1]``。

    这是几何桥（geometric bridge）：``w=0`` 恒等；``w=1`` 完全取先验。
    取对数线性的理由（而非算术混合 ``(1−w)p + wπ``）：
        * 在 ``π`` 上做指数族倾斜，等价于把 ``log π − log p`` 当作一个得分，
          不做「概率质量平摊」，不会产生算术混合那种把分布拉平、抬高小概率格的副作用；
        * 对 ``w<1`` **支撑不变**（任何正概率格不会被压到 0），但**排序会变**——
          每个数字被乘上 ``(π_d/p_d)^w``。这正是它可能改善 Top-8 的原因，也是影子通道
          必须把「Top-8 重合率」作为口径漂移指标记录下来的原因。

    Args:
        probs: 生产融合概率 ``(P, 10)``（每行和应为 1）。
        prior: 收缩边际 ``(P, 10)``（每行和应为 1）。
        weight: 回拉强度 ``w``。

    Returns:
        回拉后的概率矩阵 ``(P, 10)``，行和为 1。

    Raises:
        ValueError: 形状不一致、含负值，或 ``weight`` 越界。
    """
    p = np.asarray(probs, dtype=np.float64)
    q = np.asarray(prior, dtype=np.float64)
    if p.shape != q.shape:
        raise ValueError(f"probs 与 prior 形状不一致: {p.shape} vs {q.shape}")
    if p.ndim != 2:
        raise ValueError(f"probs 应为二维 (P,10)，实际 {p.shape}")
    w = float(weight)
    if not 0.0 <= w <= 1.0:
        raise ValueError(f"weight 必须在 [0,1]，实际 {weight}")
    if np.any(p < 0) or np.any(q < 0):
        raise ValueError("probs/prior 必须非负")
    if w == 0.0:
        return p / np.maximum(p.sum(axis=1, keepdims=True), 1e-12)

    floor = 1e-12
    log_p = np.log(np.maximum(p, floor))
    log_q = np.log(np.maximum(q, floor))
    log_r = (1.0 - w) * log_p + w * log_q
    log_r = log_r - log_r.max(axis=1, keepdims=True)
    out = np.exp(log_r)
    return out / out.sum(axis=1, keepdims=True)


def build_prior_probs(counts: Any, alpha: float = 0.5) -> np.ndarray:
    """由训练窗计数得到 HD-EB 收缩边际 ``(P, 10)``（复用 2026-12-15 内核）。"""
    fit = B.posterior_probs(counts, alpha=float(alpha))
    return np.asarray(fit.probs, dtype=np.float64)


# ---------------------------------------------------------------------------
# 影子运行
# ---------------------------------------------------------------------------


def _read_draws(csv_path: Path, window: int) -> tuple[np.ndarray, list[str]]:
    """读最后 ``window`` 期开奖（不足则全给），返回 ``(draws, periods)``。"""
    import pandas as pd

    df = pd.read_csv(csv_path)
    cols = list(B.POSITIONS)
    missing = [c for c in cols if c not in df.columns]
    if missing:
        raise ValueError(f"数据缺列: {missing}")
    df = df.dropna(subset=cols)
    tail = df.tail(int(window))
    return (
        tail.loc[:, cols].to_numpy(dtype=np.int64),
        [str(x) for x in tail["period"].tolist()],
    )


def _load_record(path: Path, period: str | None) -> dict[str, Any] | None:
    """从 ``prediction_history.json`` 取指定期（或最新一期）的记录。"""
    with open(path, encoding="utf-8") as fh:
        hist = json.load(fh)
    if not isinstance(hist, list) or not hist:
        return None
    if period is None:
        return hist[-1]
    for item in reversed(hist):
        if str(item.get("period")) == str(period):
            return item
    return None


def _probs_from_record(record: dict[str, Any]) -> np.ndarray | None:
    """从预测记录抽 ``(5,10)`` 的 ``fused_probs``（缺失则返回 ``None``）。"""
    preds = record.get("predictions") or {}
    rows = []
    for pos in B.POSITIONS:
        entry = preds.get(pos) or {}
        vec = entry.get("fused_probs")
        if vec is None:
            return None
        arr = np.asarray(vec, dtype=np.float64).reshape(-1)
        if arr.size != B.N_DIGITS:
            return None
        rows.append(arr / max(float(arr.sum()), 1e-12))
    return np.stack(rows)


def _top_k_sets(probs: np.ndarray, k: int = 8) -> list[set[int]]:
    return [set(B.rank_digits(probs[i : i + 1], k)[0].tolist()) for i in range(probs.shape[0])]


def _log_loss(probs: np.ndarray, y: np.ndarray) -> float:
    total = 0.0
    for i, d in enumerate(y):
        total += -float(np.log(max(probs[i, int(d)], 1e-12)))
    return total / len(y)


def run_shadow(
    period: str | None = None,
    config_path: Path | None = None,
    prediction_path: Path | None = None,
    csv_path: Path | None = None,
) -> dict[str, Any] | None:
    """执行一次影子比对：生产 ``fused_probs`` vs 回拉后的 ``shadow_probs``。

    Args:
        period: 目标期号；``None`` 时取预测台账里最新一期。
        config_path: 影子配置路径（便于测试注入）。
        prediction_path: 生产预测台账路径（只读）。
        csv_path: 开奖数据路径（用于构造收缩先验）。

    Returns:
        影子记录字典（含 TV 距离、Top-8 重合率、若已知开奖则含两臂 log-loss）；
        通道未启用或数据不足时返回 ``None``。

    Notes:
        本函数**不写任何生产文件**；唯一的副作用是向 ``log_path`` 追加一行 JSONL。
    """
    cfg = load_config(config_path)
    if not cfg["enabled"]:
        return None

    pred_path = Path(prediction_path) if prediction_path is not None else PRODUCTION_PREDICTION_PATH
    data_path = Path(csv_path) if csv_path is not None else PROCESSED_CSV_PATH
    log_path = Path(cfg["log_path"])
    if not log_path.is_absolute():
        log_path = REPO_ROOT / log_path

    record = _load_record(pred_path, period)
    if record is None:
        LOGGER.info("[shadow] 预测台账无可用记录，跳过本期影子")
        return None
    target_period = str(record.get("period"))
    prod = _probs_from_record(record)
    if prod is None:
        LOGGER.info("[shadow] 台账 %s 缺 fused_probs，跳过", target_period)
        return None

    draws, periods = _read_draws(data_path, int(cfg["prior_window"]) + 50)
    # 只用**目标期之前**的数据拟合先验，绝不用目标期自身（目标期通常尚未开奖）
    if target_period in periods:
        idx = periods.index(target_period)
        train = draws[:idx]
    else:
        train = draws
    if train.shape[0] < 30:
        LOGGER.info("[shadow] 目标期 %s 的训练窗不足(%d)，跳过", target_period, train.shape[0])
        return None
    train = train[-int(cfg["prior_window"]) :]
    counts = np.stack(
        [np.bincount(train[:, i], minlength=B.N_DIGITS) for i in range(len(B.POSITIONS))]
    ).astype(np.float64)

    fit = B.posterior_probs(counts, alpha=float(cfg["alpha"]))
    prior = np.asarray(fit.probs, dtype=np.float64)
    shadow = log_linear_pullback(prod, prior, float(cfg["shadow_weight"]))

    tv_prod_prior = np.array(
        [B.tv_distance(prod[i], prior[i]) for i in range(prod.shape[0])]
    )
    tv_prod_shadow = np.array(
        [B.tv_distance(prod[i], shadow[i]) for i in range(prod.shape[0])]
    )
    overlap = [
        len(a & b) / max(len(a), 1)
        for a, b in zip(_top_k_sets(prod), _top_k_sets(shadow), strict=False)
    ]

    rec: dict[str, Any] = {
        "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
        "period": target_period,
        "shadow_weight": float(cfg["shadow_weight"]),
        "apply_weight": 0.0,
        "prior_window": int(train.shape[0]),
        "kappa": float(fit.kappa),
        "tv_prod_vs_prior_mean": float(tv_prod_prior.mean()),
        "tv_prod_vs_prior_max": float(tv_prod_prior.max()),
        "tv_prod_vs_shadow_mean": float(tv_prod_shadow.mean()),
        "tv_prod_vs_shadow_max": float(tv_prod_shadow.max()),
        "top8_overlap_mean": float(np.mean(overlap)),
        "production_sha256": hashlib.sha256(
            json.dumps(record, sort_keys=True, ensure_ascii=False).encode("utf-8")
        ).hexdigest()[:16],
        "shadow_probs": [[float(x) for x in row] for row in shadow],
        "production_probs": [[float(x) for x in row] for row in prod],
    }
    # 若该期开奖已入库，顺带记录两臂真实 log-loss（事后评估，不改任何生产口径）
    hit = np.flatnonzero(np.array([p == target_period for p in periods], dtype=bool))
    if hit.size:
        y = draws[int(hit[0])]
        rec["outcome"] = [int(x) for x in y]
        rec["log_loss_production"] = _log_loss(prod, y)
        rec["log_loss_shadow"] = _log_loss(shadow, y)
        rec["is_better"] = bool(rec["log_loss_shadow"] < rec["log_loss_production"])

    try:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        with open(log_path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except OSError as exc:  # 落盘失败不得影响主链
        LOGGER.warning("[shadow] 影子记录写入失败(非阻断): %r", exc)
        return rec

    LOGGER.info(
        "[shadow] %s 期: TV(prod,shadow)=%.4f, Top8重合=%.3f, w=%.2f, 先验窗=%d",
        target_period,
        rec["tv_prod_vs_shadow_mean"],
        rec["top8_overlap_mean"],
        rec["shadow_weight"],
        rec["prior_window"],
    )
    return rec
