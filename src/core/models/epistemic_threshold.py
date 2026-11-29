"""A2-3 期级认知不确定性阈值判定与滚动分位拟合（2026-09-21）。

陌生期判定阈值（对照 Spec 定稿）：
- 75 分位（τ_75）：分类边界，误标代价仅是更保守，漏标代价是分布外自信预测 → 保召回。
- 95 分位（τ_95）：独立告警旁路（人工复核 + 跳过调权），不替代 75 分位。
- 弃用 90 分位（既不满足保召回也无极端告警语义）。
- 泄漏防护：拟合（写 models/epistemic_threshold.json）与判定分离——判定用**上一期**
  已拟合的 τ，避免「本期抬高阈值判己」。

P5 fail-closed：历史不足（n<20）→ 判定回退 familiar / 返回 None。
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np

# 默认持久化路径（与 calibration_matrix.json 同根）
_THRESHOLD_PATH = (
    Path(__file__).resolve().parents[3] / "models" / "epistemic_threshold.json"
)

_WINDOW = 30
_WARMUP_N = 20


def fit_threshold(history: list[float], window: int = _WINDOW) -> dict[str, float] | None:
    """滚动线性插值分位拟合：{"tau75", "tau95", "n"}。n<WARMUP_N 返回 None。

    线性插值即 numpy 默认 'linear' 方法（j = q*(W-1)），与 Spec 公式等价。
    """
    h = [float(x) for x in history if x is not None]
    if len(h) < _WARMUP_N:
        return None
    arr = np.array(h, dtype=float)
    return {
        "tau75": float(np.percentile(arr, 75)),
        "tau95": float(np.percentile(arr, 95)),
        "n": int(len(arr)),
    }


def classify_epistemic(
    mc_epistemic: float | None,
    history: list[float] | None = None,
    tau75: float | None = None,
    tau95: float | None = None,
    window: int = _WINDOW,
) -> str:
    """返回 "novel" | "familiar" | "alert_novel" | "warming_up" | "no_data"。

    - mc_epistemic 为 None → "no_data"
    - 历史 n<WARMUP_N（且未显式给定 τ）→ "warming_up"
    - mc_epistemic > τ_95 → "alert_novel"（告警旁路）
    - mc_epistemic > τ_75（且 W>=20）→ "novel"
    - 否则 "familiar"
    provision：优先用外部拟合的 (tau75, tau95)；缺省时按滚动窗口内联计算。
    """
    if mc_epistemic is None or not np.isfinite(mc_epistemic):
        return "no_data"
    if tau75 is None or tau95 is None:
        h = [float(x) for x in (history or []) if x is not None]
        if len(h) < _WARMUP_N:
            return "warming_up"
        arr = np.array(h, dtype=float)
        tau75 = float(np.percentile(arr, 75))
        tau95 = float(np.percentile(arr, 95))
    if mc_epistemic > tau95:
        return "alert_novel"
    if mc_epistemic > tau75:
        return "novel"
    return "familiar"


def save_threshold(
    payload: dict[str, Any], path: Path = _THRESHOLD_PATH
) -> bool:
    """原子写阈值文件（先写 tmp 再 rename）。"""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        tmp.replace(path)
        return True
    except Exception:
        return False


def load_threshold(path: Path = _THRESHOLD_PATH) -> dict[str, Any] | None:
    try:
        if not path.exists():
            return None
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None
