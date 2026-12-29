"""位置级特征选择的调度与缓存（P1·2026-12-29 eve，2026-12-30 收尾抽出）。

为什么单独成模块
----------------
``FeatureEngineer._select_features`` 原本就被 ``scripts/lint/big_file_gate.py``
钉在**只减不增**的棘轮上（基线 2279 行）。把「查缓存 → 只算未命中位置 → 回写缓存」
这段并入 ``engineer.py`` 会让它 +44 行触发 BLOCK，因此把调度逻辑抽到这里，
``engineer._select_features`` 只保留一次调用 + 原有的顺序合并/截断语义。

⛔ 为什么缓存只在**父进程**读写
----------------------------
日循环里 train / 样本外 / 待售预测是不同进程，``FeatureCacheManager`` 的进程内 LRU
无法跨进程复用；而 loky 子进程继承的是「创建 worker 时」的环境变量，若把开关判断放进
worker，会因 worker 池复用而读到上一轮的旧环境（2026-12-29 A/B 实测：5 个 worker
全部没落盘，``data/cache/feature_selection/`` 为空）。故本模块的调用点必须在父进程。
"""

from __future__ import annotations

from typing import Any

import pandas as pd

from src.core.features._feature_utils import _select_features_for_position
from src.core.features.selection_cache import RFE_PARAMS, get_selection_cache


def select_positions(
    df: pd.DataFrame,
    positions: tuple[str, ...],
    n_features_per_pos: int,
    method: str,
    feature_cols: list[str],
    *,
    enable_parallel: bool,
    n_jobs: int,
    analyzer: Any,
    log: Any = None,
) -> dict[str, list[str]]:
    """按位置做特征选择，命中持久化缓存的位置直接复用。

    Args:
        df: 全量特征帧（RFE 的输入）。
        positions: 位置顺序（决定合并顺序，必须与改动前一致）。
        n_features_per_pos: 每位置配额。
        method: ``"rfe"`` / ``"model_based"`` / ``"lightgbm"`` 等。
        feature_cols: 当前候选特征列（用于命中时校验列名未漂移）。
        enable_parallel / n_jobs / analyzer: 透传给位置级选择调用。
        log: 日志器；由调用方传入以保持 logger 命名空间不变。

    Returns:
        ``{position: [列名, ...]}``，键集合等于 ``positions``（失败位置缺键）。
    """
    import time

    logger = log
    pos_map: dict[str, list[str]] = {}
    keys: dict[str, str] = {}
    pending = list(positions)
    cache = None

    if method == "rfe":
        cache = get_selection_cache()
        valid = set(feature_cols)
        for pos in positions:
            keys[pos] = cache.key_for(df, pos, n_features_per_pos, method, RFE_PARAMS)
            hit = cache.get(keys[pos], valid_names=valid)
            if hit is not None:
                pos_map[pos] = hit
        pending = [p for p in positions if p not in pos_map]
        if len(pending) < len(positions):
            logger.info(
                "[SEL-CACHE] 复用 %d/%d 个位置的 RFE 结果（待算 %d 个）",
                len(positions) - len(pending),
                len(positions),
                len(pending),
            )

    started = time.time()
    if pending:
        if enable_parallel:
            logger.info("并行执行特征选择...")
            from joblib import Parallel, delayed

            try:
                results = Parallel(n_jobs=n_jobs, prefer="processes")(
                    delayed(_select_features_for_position)(
                        df, pos, method, n_features_per_pos, analyzer
                    )
                    for pos in pending
                )
                for pos, pos_features in zip(pending, results):
                    pos_map[pos] = pos_features
            except Exception as parallel_error:  # 边界统一捕获异常并记录（含异常对象）
                logger.warning(f"joblib.Parallel执行失败，降级为串行执行: {parallel_error}")
                _run_serial(df, pending, method, n_features_per_pos, analyzer, pos_map,
                            logger, swallow=True)
        else:
            # 纯串行路径保持改动前语义：异常上抛（不做逐位置吞掉）
            _run_serial(df, pending, method, n_features_per_pos, analyzer, pos_map,
                        logger, swallow=False)

    if cache is not None and pending:
        # 并行时无法逐位置计时，按「本次总耗时 / 待算位置数」摊分记账（诚实口径）
        cost_each = (time.time() - started) / max(1, len(pending))
        for pos in pending:
            if pos in pos_map:
                cache.put(
                    keys[pos],
                    pos_map[pos],
                    target=pos,
                    n_features=n_features_per_pos,
                    method=method,
                    cost_sec=cost_each,
                )
    return pos_map


def _run_serial(
    df: pd.DataFrame,
    pending: list[str],
    method: str,
    n_features_per_pos: int,
    analyzer: Any,
    pos_map: dict[str, list[str]],
    logger: Any,
    *,
    swallow: bool,
) -> None:
    """串行执行各位置选择。

    ``swallow=True``：并行失败后的降级路径——逐位置记录并跳过失败位置（与原实现一致）。
    ``swallow=False``：正常串行路径——异常直接上抛（与原实现一致，不改调用方语义）。
    """
    for pos in pending:
        if not swallow:
            pos_map[pos] = _select_features_for_position(
                df, pos, method, n_features_per_pos, analyzer
            )
            continue
        try:
            pos_map[pos] = _select_features_for_position(
                df, pos, method, n_features_per_pos, analyzer
            )
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            logger.error(f"位置 {pos} 特征选择失败: {e}")
