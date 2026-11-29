#!/usr/bin/env python3
"""
production_logics.py — 把「真实生产预测」注册成科研平台的 H0 基线逻辑。

设计要点（用户 2026-08-05 战略转向 + 完整接骨）:
- 科研平台要「灵活性」：任何逻辑用 @register_logic 注册即可进入三重门评测流水线。
- 生产集成(PL5PredictorV9)很重、不适合在滚动 OOS 里逐窗重拟合。
  因此 H0 基线改用 **prediction_archive 中已真实发出的 Top-8 预测** 作为分数，
  让生产系统自己的历史预测与候选理论在 *同一条三重门* 下公平竞争、接受同一判定口径。
- 这是「统一判定口径(单一事实源)」的落地：日循环边缘检测与科研评测共用 run_experiment。

fn(history_slice, feat_slice, k) -> {pos: score_10}
  history_slice 末行的 period + 1 = 目标期号；查 archive 取该期已发 Top-8 作为分数。
  查不到则返回近均匀分数（自然判为 BELOW_GATE，即未达准入门）。
"""

from __future__ import annotations

import json
import logging
import os

import numpy as np

from src.research.logic_registry import POSITIONS, register_logic

logger = logging.getLogger("PL5.src.research.production_logics")

ARCHIVE_PATH = os.path.join("data", "archive", "prediction_archive.json")
_ARCHIVE_CACHE: dict | None = None


def _load_archive() -> dict:
    global _ARCHIVE_CACHE
    if _ARCHIVE_CACHE is None:
        if os.path.exists(ARCHIVE_PATH):
            try:
                with open(ARCHIVE_PATH, "r", encoding="utf-8") as f:
                    _ARCHIVE_CACHE = json.load(f)
            except Exception as e:  # 读不出 -> 视为空, 不影响主干  # 边界统一捕获异常并记录（含异常对象）
                logger.warning("production_archive_baseline 读取归档失败(按无基线): %s", e)
                _ARCHIVE_CACHE = {}
        else:
            _ARCHIVE_CACHE = {}
    return _ARCHIVE_CACHE


@register_logic(
    "production_archive_baseline",
    description=(
        "生产集成真实历史预测(H0基线): 用 prediction_archive 中已发的 Top-8 作为分数，"
        "与候选理论同场接受三重门(FDR+OOS+二项)检验。"
    ),
    tags=["baseline", "production"],
)
def production_archive_baseline(history_slice, feat_slice, k=8):
    arch = _load_archive()
    if history_slice is None or len(history_slice) == 0:
        return {p: np.full(10, 0.1) for p in POSITIONS}

    try:
        target = int(history_slice.iloc[-1]["period"]) + 1
    except Exception:  # 边界统一捕获全部异常（兜底）
        return {p: np.full(10, 0.1) for p in POSITIONS}

    rec = arch.get(str(target)) or arch.get(target)
    preds = rec.get("predictions", {}) if isinstance(rec, dict) else {}

    out: dict[str, np.ndarray] = {}
    for pos in POSITIONS:
        score = np.full(10, 0.05, dtype=float)  # 非 Top-k 给低分
        tk = (preds.get(pos, {}) or {}).get("top_k", [])[:k]
        for d in tk:
            try:
                score[int(d)] = 1.0
            except (ValueError, TypeError, IndexError):
                logger.warning('[silent-except] src/research/production_logics.py:L78 in production_archive_baseline: (ValueError, TypeError, IndexError) 异常被静默吞掉，已留痕', exc_info=True)
                continue
        s = float(score.sum())
        out[pos] = score / s if s > 0 else np.full(10, 0.1)
    return out


def reset_archive_cache() -> None:
    """测试/重跑前清空归档缓存。"""
    global _ARCHIVE_CACHE
    _ARCHIVE_CACHE = None
