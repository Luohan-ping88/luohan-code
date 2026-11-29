# -*- coding: utf-8 -*-
"""SSL 表征产物导出 / 加载（v1 = 影子对照，⛔ 不回灌生产 fit()/predict()）。

背景（2026-11-07）：``objective.py`` 的学习产物此前只存在于内存中的
``SSLObjectiveResult``，其 docstring 自述「不持久化任何可回灌权重」。
本模块补上**持久化**这一环：把 on 臂（F1 掩码位重建）的表征初始化限定物
（``export_init_state()`` 的返回）与各位置边际数字先验落盘为
``ssl_representation.json``（只落 ``.tmp/`` 报告白名单目录）。

**预注册晋升路径（⛔ 不得绕过）**：
* v1 产物只供影子对照（``migration.py`` / ``scripts/ssl_prior_shadow.py``）
  做「SSL 先验 vs 生产融合分布」的离线距离度量，不进入任何预测数值热路径，
  不改 171 列特征契约；
* 晋升（``apply_weight>0`` 或把本产物用作训练 init 消费）必须同时满足：
  ① SSL 门（M3 阳性对照 power 达标 + M4 阴性对照 FPR 在带内 + 样本外双数字）
  过门；② 客户拍板书面批准。

加载侧（:func:`load_artifact`）fail-closed：schema 不符、指纹缺失、
产物过期一律返回 ``None``，绝不抛异常、绝不做「宽松解释」。
"""
from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np

if TYPE_CHECKING:  # 仅类型标注；运行时不 import sklearn 重模块
    from .config import SSLConfig
    from .objective import SSLObjectiveResult

__all__ = [
    "SCHEMA",
    "TZ8",
    "build_representation_artifact",
    "save_artifact",
    "load_artifact",
]

SCHEMA = "ssl.representation/1.0"
# 与仓库统一的东八区时间口径（fusion_trace.ts / control_report.generated_at 同源）。
TZ8 = timezone(timedelta(hours=8))
# 时间戳允许的时钟回拨容差（小时）；超出视为异常产物，fail-closed。
_MAX_CLOCK_SKEW_H = 0.1
_HEX = frozenset("0123456789abcdef")


def now_iso8() -> str:
    """当前东八区时间（ISO 8601，带 +08:00）。"""
    return datetime.now(TZ8).isoformat(timespec="seconds")


def build_representation_artifact(
    on_result: "SSLObjectiveResult",
    config: "SSLConfig",
    snapshot_sha256: str,
) -> dict:
    """组装 ``ssl.representation/1.0`` 表征产物（纯函数，不落盘）。

    Args:
        on_result: on 臂（F1 掩码位重建）的 ``SSLObjectiveResult``；
            其 ``init_state`` 来自 :meth:`RepresentationProjector.export_init_state`，
            ``aux_stats["marginals"]`` 为 (5,10) 表观窗边际概率矩阵。
        config: 本次 SSL 阶段的已解析配置（进 config 哈希，防口径漂移）。
        snapshot_sha256: 数据快照哈希（复用 control_report 的同一口径）。

    Returns:
        dict: 含 schema / generated_at / fingerprint / projector_init_state /
        position_priors / meta 的 JSON 友好产物。

    Raises:
        Exception: 输入结构非法时原样抛出（由调用方决定阻断策略）。
    """
    # 惰性 import：保持本模块顶层轻量（migration.py 会连带 import 本模块）。
    from .data import POSITIONS

    marginals = np.asarray(on_result.aux_stats["marginals"], dtype=np.float64)
    if marginals.shape != (5, 10):
        raise ValueError(
            f"边际先验形状非法：{marginals.shape}，期望 (5,10)；⛔ 不做静默截断"
        )
    row_sums = marginals.sum(axis=1)
    if not bool(np.all(np.isfinite(row_sums))) or bool(np.any(row_sums <= 0.0)):
        raise ValueError(f"边际先验含非正/非有限行和：{row_sums.tolist()}")
    # 防御性再归一化（_marginal_head 已归一，此处钉死 sum≈1 口径）。
    marginals = marginals / row_sums[:, None]

    init_state = dict(on_result.init_state)
    snapshot = str(snapshot_sha256)
    if len(snapshot) != 64 or any(c not in _HEX for c in snapshot):
        raise ValueError(f"snapshot_sha256 非法（应为 64 位 hex）：{snapshot!r}")

    config_payload = config.to_dict()
    config_sha256 = hashlib.sha256(
        json.dumps(config_payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
    ).hexdigest()
    # 指纹口径：snapshot 数据哈希 + 配置哈希（bridge 的快照哈希同源：snapshot_sha256）。
    fingerprint = hashlib.sha256(
        json.dumps(
            {
                "schema": SCHEMA,
                "snapshot_sha256": snapshot,
                "config_sha256": config_sha256,
            },
            sort_keys=True,
            ensure_ascii=False,
        ).encode("utf-8")
    ).hexdigest()

    return {
        "schema": SCHEMA,
        "generated_at": now_iso8(),
        "fingerprint": fingerprint,
        "snapshot_sha256": snapshot,
        "config_sha256": config_sha256,
        "projector_init_state": init_state,
        "position_priors": {
            POSITIONS[j]: [float(v) for v in marginals[j]] for j in range(5)
        },
        "priors_source": "data_window_marginal",
        "meta": {
            "objective_id": str(on_result.objective_id),
            "n_components": int(init_state.get("k", 0)),
            "mode": str(init_state.get("mode", "")),
            "note": (
                "v1=影子对照：本产物只供离线 L1/top8 距离度量；"
                "⛔ 不回灌生产 fit()/predict()，晋升须 SSL 门过门 + 客户拍板"
                "（路径预注册见 src/core/ssl_pretrain/migration.py docstring）。"
            ),
        },
    }


def save_artifact(obj: dict, path: str | Path) -> Path:
    """把产物写为 JSON（tmp + os.replace 原子写），返回最终路径。

    ⛔ 调用方负责保证 ``path`` 落在 ``.tmp/`` 白名单内（stage 侧已二次校验）。
    """
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + ".tmp")
    tmp.write_text(
        json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    os.replace(tmp, target)
    return target


def load_artifact(path: str | Path, max_age_hours: float = 48.0) -> dict | None:
    """fail-closed 加载：任一校验不满足返回 ``None``（不抛、不宽松解释）。

    校验项：文件存在可解析、``schema`` 精确匹配、``fingerprint`` 为 64 位 hex、
    ``generated_at`` 在 ``max_age_hours`` 新鲜度窗口内（回拨超容差同样拒绝）。
    """
    try:
        target = Path(path)
        if not target.is_file():
            return None
        obj = json.loads(target.read_text(encoding="utf-8"))
        if not isinstance(obj, dict):
            return None
        if obj.get("schema") != SCHEMA:
            return None
        fingerprint = obj.get("fingerprint")
        if (
            not isinstance(fingerprint, str)
            or len(fingerprint) != 64
            or any(c not in _HEX for c in fingerprint)
        ):
            return None
        generated = datetime.fromisoformat(str(obj.get("generated_at")))
        if generated.tzinfo is None:
            generated = generated.replace(tzinfo=TZ8)
        age_hours = (datetime.now(TZ8) - generated).total_seconds() / 3600.0
        if age_hours > float(max_age_hours) or age_hours < -_MAX_CLOCK_SKEW_H:
            return None
        return obj
    except (OSError, ValueError, TypeError):
        return None
