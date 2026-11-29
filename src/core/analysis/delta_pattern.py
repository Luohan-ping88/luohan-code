"""短期变化形态观察器（delta_pattern_short，第 14 类观察族）。

【2026-10-06·客户诉求】客户拍板：智能自学习应学的是**近期数据的变化形态与模式、
变化值的位数范围特征**，应用面向近期——长期频率均匀性已证明准 i.i.d.、不可利用，
不应在那里消耗学习容量。本模块补齐"变化量"维度（既有 Δ-head 只学水平量
share/z/top2_hot，无变化量口径）：

- 变化幅度：相邻期差值 |d| 的分布（微变/中变/跳变占比、均值）
- 变化惯性：连涨/连跌 run（方向持续性读数）
- 位域特征（客户点名）：变化前后数字在 [0-4]/[5-9] 两域的转移占比
- 同数字复读率：d=0 占比

诚实纪律（不可妥协）：
- i.i.d. 均匀两位独立下，上述各量的零假设期望是**解析可算**的（见 _IID_* 常量），
  全部读数必须与零假设同报，短窗 z 仅供参考，不得单凭 |z|>1.96 断言"学到模式"；
  唯一合法判据是同窗对称对照（hot vs cold / 本形态 vs 其反形态）+ 跨部署样本外。
- 本模块只写观察台账（logs/self_learning_observations.jsonl，经 self_learning
  观察族通道），绝不进 apply 队列、绝不改 fused_probs/权重/特征契约。
"""

from __future__ import annotations

import math
import os
from pathlib import Path
from typing import Any

import numpy as np

from src.core.utils.logger import get_logger

logger = get_logger(__name__)

# 与 changepoint_ledger 同约定：src/core/analysis/ 上三级 = 仓库根
_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
HISTORY_PATH = Path(_ROOT) / "data" / "raw" / "pl5_history.txt"

# ── 冻结零假设基准（i.i.d. 均匀、两位独立；解析值，非拟合）────────────────
# d = 当期数字 − 前期数字，两位各均匀 0-9 共 100 组合：
_IID_MEAN_ABS_DELTA = 3.30          # E|d| = Σ_k 2k(10−k)/100 = 3.30
_IID_P_SAME_DIGIT = 0.10            # P(d=0) = 10/100
_IID_P_MICRO = 0.28                 # P(|d|<=1) = (10+18)/100
_IID_P_JUMP = 0.42                  # P(|d|>=4) = 2*(6+5+4+3+2+1)/100
_IID_P_SAME_BAND = 0.50             # P(前后数字同属 [0-4]/[5-9]) = 50/100
_SE_MEAN_ABS = 1.724                # sd(|d|) 解析值（E[d^2]=17.0 → sd=√(17−3.3²)=1.724）

WINDOWS = (10, 20, 30)
BAND_SPLIT = 5  # 位域切分：[0-4] / [5-9]


def load_history_digits(path: Path | None = None) -> tuple[list[str], np.ndarray]:
    """读历史开奖，返回 (periods, digits[n,5])。

    格式与 changepoint_ledger._load_periods_digits 同口径：``期号 日期 d1..d5 …``
    （数字自 parts[2] 起）。
    """
    p = Path(path) if path else HISTORY_PATH
    periods: list[str] = []
    rows: list[list[int]] = []
    for line in p.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = line.strip()
        if not line:
            continue
        parts = line.split()
        if len(parts) < 7:
            continue
        try:
            periods.append(str(parts[0]))
            rows.append([int(x) for x in parts[2:7]])
        except ValueError:
            continue
    return periods, np.asarray(rows, dtype=int)


def compute_delta_pattern(
    digits: np.ndarray, periods: list[str], windows: tuple[int, ...] = WINDOWS
) -> dict[str, Any]:
    """逐位置 × 逐窗口计算变化形态读数（只用于严格历史数据，因果）。"""
    n = len(digits)
    if n < min(windows) + 2:
        return {"available": False, "reason": f"history too short: n={n}"}

    d = np.abs(np.diff(digits, axis=0))  # |Δ|，shape=(n-1, 5)
    band_prev = (digits[:-1] >= BAND_SPLIT).astype(int)
    band_next = (digits[1:] >= BAND_SPLIT).astype(int)
    same_band = (band_prev == band_next).astype(int)

    positions = ["wan", "qian", "bai", "shi", "ge"]
    out: dict[str, Any] = {"available": True, "n_history": n, "last_period": periods[-1], "windows": {}}
    for w in windows:
        if n - 1 < w:
            continue
        wres = {}
        for pi, pos in enumerate(positions):
            dw = d[-w:, pi]
            sbw = same_band[-w:, pi]
            micro = float((dw <= 1).mean())
            jump = float((dw >= 4).mean())
            same_digit = float((dw == 0).mean())
            mean_abs = float(dw.mean())
            stick = float(sbw.mean())

            def _z(obs: float, exp: float, se: float) -> float:
                return round((obs - exp) / se, 2) if se > 0 else 0.0

            wres[pos] = {
                "mean_abs_delta": round(mean_abs, 3),
                "mean_abs_z": _z(mean_abs, _IID_MEAN_ABS_DELTA, _SE_MEAN_ABS / math.sqrt(w)),
                "micro_rate": round(micro, 3),
                "micro_z": _z(micro, _IID_P_MICRO, math.sqrt(_IID_P_MICRO * (1 - _IID_P_MICRO) / w)),
                "jump_rate": round(jump, 3),
                "jump_z": _z(jump, _IID_P_JUMP, math.sqrt(_IID_P_JUMP * (1 - _IID_P_JUMP) / w)),
                "same_digit_rate": round(same_digit, 3),
                "same_digit_z": _z(
                    same_digit, _IID_P_SAME_DIGIT, math.sqrt(_IID_P_SAME_DIGIT * 0.9 / w)
                ),
                "band_stick_rate": round(stick, 3),
                "band_stick_z": _z(
                    stick, _IID_P_SAME_BAND, math.sqrt(_IID_P_SAME_BAND * 0.5 / w)
                ),
            }
        out["windows"][w] = wres
    out["iid_baseline"] = {
        "mean_abs_delta": _IID_MEAN_ABS_DELTA,
        "p_same_digit": _IID_P_SAME_DIGIT,
        "p_micro": _IID_P_MICRO,
        "p_jump": _IID_P_JUMP,
        "p_same_band": _IID_P_SAME_BAND,
        "note": "i.i.d. 均匀两位独立解析值（冻结），仅作零假设参照（PRD O8），非硬顶",
    }
    return out


def get_delta_pattern_insight(path: Path | None = None) -> dict[str, Any]:
    """供 self_learning 观察族消费的入口（fail-open：任何异常返回 available=False）。"""
    try:
        periods, digits = load_history_digits(path)
        return compute_delta_pattern(digits, periods)
    except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
        logger.warning("[delta_pattern] 读数失败(非致命): %s", exc)
        return {"available": False, "reason": str(exc)}


def _top_reads(insight: dict[str, Any], max_items: int = 3) -> list[dict[str, Any]]:
    """挑出 |z| 最大的读数供观察建议展示（描述性排序，非显著性断言）。"""
    if not insight.get("available"):
        return []
    w = max(insight["windows"]) if insight["windows"] else None
    if w is None:
        return []
    reads = []
    metrics = [
        ("mean_abs_delta", "mean_abs_z", "变化幅度均值"),
        ("micro_rate", "micro_z", "微变率(|d|≤1)"),
        ("jump_rate", "jump_z", "跳变率(|d|≥4)"),
        ("same_digit_rate", "same_digit_z", "同数字复读率"),
        ("band_stick_rate", "band_stick_z", "位域粘滞率(变化前后同域)"),
    ]
    for pos, rd in insight["windows"][w].items():
        for key, zkey, label in metrics:
            reads.append(
                {
                    "position": pos,
                    "window": w,
                    "metric": key,
                    "label": label,
                    "obs": rd[key],
                    "z": rd[zkey],
                }
            )
    reads.sort(key=lambda r: abs(r["z"]), reverse=True)
    return reads[:max_items]
