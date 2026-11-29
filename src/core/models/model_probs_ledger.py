"""逐模型概率台账（旁路，只写不读；生产开关已开启）。

用途
----
为 M1-06 / M2 的离线评估保留每次预测的**逐模型 10 维概率**、融合权重、
最终分布与 Top-K。没有这份台账，历史归档只存 ``fused_probs``，无法回答
「去掉 mamba/itransformer 会怎样」「哪个模型贡献了信号」这类问题。

开关
----
* 代码层默认 ``False``，但**生产配置已开启**：``config/scheduler_config_v8.json`` 的
  ``prediction_enhancements.model_probs_ledger_enabled=true``（2026-11-13 起）；单一真源为该 JSON，经 ``config_effective.py`` 下发。
* 环境变量优先级最高：``PL5_MODEL_PROBS_LEDGER=1`` 强制开启，
  ``=0`` 强制关闭。
* 目录可用 ``PL5_MODEL_PROBS_LEDGER_DIR`` 重定向（测试/影子用）。
* 默认只记录 ``period is not None`` 的调用（避免回测/评估刷盘）；
  ``PL5_MODEL_PROBS_LEDGER_ALL=1`` 可记录全部调用。

安全语义
--------
* 只写 ``logs/model_probs_ledger/``，不参与任何预测计算。
* 任何异常 fail-open（返回 False），绝不阻断预测。
* 进程内最多写 ``PL5_MODEL_PROBS_LEDGER_MAX_RECORDS`` 条（默认 5000）。
"""

from __future__ import annotations

import json
import os
import threading
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[3]
DEFAULT_DIR = ROOT / "logs" / "model_probs_ledger"
DEFAULT_MAX_RECORDS = 5000

_LOCK = threading.Lock()
_COUNT = 0
_WARNED = False


def _env_flag(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name, "").strip().lower()
    if raw in ("1", "true", "yes", "on"):
        return True
    if raw in ("0", "false", "no", "off"):
        return False
    return default


def is_enabled(config_enabled: bool = False) -> bool:
    """是否启用台账：env 优先，其次配置。"""
    raw = os.environ.get("PL5_MODEL_PROBS_LEDGER", "").strip().lower()
    if raw in ("1", "true", "yes", "on"):
        return True
    if raw in ("0", "false", "no", "off"):
        return False
    return bool(config_enabled)


def ledger_dir() -> Path:
    """台账根目录真源：环境变量 PL5_MODEL_PROBS_LEDGER_DIR 优先，否则默认目录。

    写入端（record_model_probs）与读取端（shadow 评估 / 调度器门控）必须共用
    此解析，否则一旦设置 env 重定向就会出现「写 A 目录、读 B 目录」的静默错位，
    导致台账期数恒为 0、shadow 永不自动评估。
    """
    raw = os.environ.get("PL5_MODEL_PROBS_LEDGER_DIR", "").strip()
    return Path(raw) if raw else DEFAULT_DIR


def _ledger_path() -> Path:
    stamp = datetime.now().strftime("%Y%m%d")
    return ledger_dir() / f"model_probs_{stamp}.jsonl"


def _max_records() -> int:
    try:
        return max(1, int(os.environ.get("PL5_MODEL_PROBS_LEDGER_MAX_RECORDS", DEFAULT_MAX_RECORDS)))
    except (TypeError, ValueError):
        return DEFAULT_MAX_RECORDS


def _as_list(value: Any) -> list[float]:
    import numpy as np

    return [float(x) for x in np.asarray(value, dtype=float).reshape(-1)]


def _warn_once(message: str) -> None:
    global _WARNED
    if _WARNED:
        return
    _WARNED = True
    import logging

    logging.getLogger("PL5.src.core.models.model_probs_ledger").warning(message)


def record_model_probs(
    *,
    period: int | None,
    position: str,
    model_probs: dict[str, Any],
    weights: Any,
    weights_effective: Any,
    abstained: list[str],
    fused_probs: Any,
    final_probs: Any,
    top_k: Any,
    temperature: float,
    fusion_mode: str,
    config_enabled: bool = False,
) -> bool:
    """写一条逐模型概率记录；未启用/不满足条件时返回 False。"""
    global _COUNT
    if not is_enabled(config_enabled):
        return False
    if period is None and not _env_flag("PL5_MODEL_PROBS_LEDGER_ALL", False):
        return False
    if _COUNT >= _max_records():
        return False

    try:
        names = ["stacking", "hmm", "copula", "bsts", "mamba", "itransformer"]
        w = _as_list(weights)
        we = _as_list(weights_effective)
        record = {
            "schema": "pl5.model_probs/1.0",
            "timestamp": datetime.now().astimezone().isoformat(),
            "period": int(period) if period is not None else None,
            "position": str(position),
            "model_probs": {
                name: _as_list(model_probs[name])
                for name in names
                if name in model_probs
            },
            "weights_used": {name: w[i] for i, name in enumerate(names) if i < len(w)},
            "weights_effective": {
                name: we[i] for i, name in enumerate(names) if i < len(we)
            },
            "abstained_models": [str(x) for x in abstained],
            "fused_probs": _as_list(fused_probs),
            "final_probs": _as_list(final_probs),
            "top_k": [int(x) for x in top_k],
            "temperature": float(temperature),
            "fusion_mode": str(fusion_mode),
        }
        path = _ledger_path()
        with _LOCK:
            if _COUNT >= _max_records():
                return False
            path.parent.mkdir(parents=True, exist_ok=True)
            with open(path, "a", encoding="utf-8") as f:
                f.write(json.dumps(record, ensure_ascii=False) + "\n")
            _COUNT += 1
        return True
    except Exception as exc:  # 只写旁路，绝不阻断预测
        _warn_once(f"[model_probs_ledger] 写入失败(非阻断): {exc!r}")
        return False
