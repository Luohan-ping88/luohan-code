"""R4 熵值漂移监控（对照验证报告 2026-10-05 整改项 R4）。

监控预测分布熵相对均匀基线的退化信号（分布塌缩 = 过度自信）：
  * 归一化熵 uncertainty = H_bits / log2(10)；均匀 10 分布 H=log2(10)≈3.3219 bits
    ⇒ 归一化熵 = 1.0（理论下界方向，越低越集中；>1.0 仅数值噪声）。
  * 显著低于 1.0 = 概率质量向少数号码集中——万位 stacking 对 0 给 71% 的极端
    倾斜事故即该形态（当时归一化熵 ≈ 0.54）。
  * i.i.d. 纪律下诚实预测应贴近 1.0；持续显著 < 1.0 即模型退化信号。

复用 calibration_drift_guard 范式（2026-10-05 对照报告 §1.6/§2.4.1 R4）：
  * evaluate(archive_json) 每日对账后在发信评估站调用（auto_scheduler_v8 发信前）；
  * 状态落 logs/entropy_drift_state.json；历史行追加 logs/entropy_drift_history.jsonl；
  * 观测 + 告警，**不熔断不阻断**（与 R4 治理铁律对齐：告警有消费面——发信评估站
    日志 + 状态文件，供晨检 grep 与人工复核；是否升级为熔断留待拍板）。

全防御式：归档缺失/字段缺失/scipy 依赖一律优雅降级，绝不抛异常中断主流程。
"""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path

import numpy as np

from src.core.utils.time_utils import now_utc8

logger = logging.getLogger("PL5.src.core.monitor.entropy_drift_monitor")

ROOT = Path(__file__).resolve().parent.parent.parent.parent
STATE_PATH = ROOT / "logs" / "entropy_drift_state.json"
HISTORY_PATH = ROOT / "logs" / "entropy_drift_history.jsonl"
POSITIONS = ["wan", "qian", "bai", "shi", "ge"]

# 均匀 10 分布基线（bits）：log2(10) ≈ 3.321928
UNIFORM_BASELINE_BITS = float(np.log2(10.0))


def _enabled() -> bool:
    """kill switch：PL5_ENTROPY_DRIFT=0/false/off 关闭（默认开，纯观测零阻断）。"""
    v = str(os.environ.get("PL5_ENTROPY_DRIFT", "1")).strip().lower()
    return v not in ("0", "false", "off", "no")


def normalized_entropy(p: np.ndarray) -> float | None:
    """单个 10 维概率分布的归一化熵（均匀=1.0）；无效输入返回 None。"""
    arr = np.asarray(p, dtype=float).reshape(-1)
    if arr.size != 10 or not np.all(np.isfinite(arr)) or arr.sum() <= 0:
        return None
    q = np.clip(arr / arr.sum(), 1e-12, 1.0)
    return float(-(q * np.log2(q)).sum() / UNIFORM_BASELINE_BITS)


def evaluate(
    archive_json: Path,
    window: int = 60,
    min_periods: int = 15,
    low_threshold: float = 0.90,
    pos_threshold: float = 0.80,
) -> dict:
    """评估预测分布熵健康度（观测告警，不熔断）。返回状态字典。

    判据（两路，任一命中即 collapse=True）：
      1) 窗口平均归一化熵 < low_threshold（整体塌缩）；
      2) 单位置窗口平均归一化熵 < pos_threshold（单位置塌缩，stacking 倾斜形态）。
    样本 < min_periods 时仅记录不判定（样本不足不产伪告警）。
    """
    empty_state = {
        "evaluated_at": now_utc8().isoformat(timespec="seconds"),
        "collapse": False,
        "n_periods": 0,
        "mean_normalized_entropy": None,
        "uniform_baseline_bits": round(UNIFORM_BASELINE_BITS, 6),
        "per_position": {},
        "reasons": [],
        "window": int(window),
        "skipped": None,
    }
    if not _enabled():
        s = dict(empty_state)
        s["skipped"] = "PL5_ENTROPY_DRIFT=0"
        return s

    try:
        arch = json.loads(archive_json.read_text(encoding="utf-8")) if archive_json.exists() else {}
    except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
        s = dict(empty_state)
        s["skipped"] = f"archive read fail: {e!r}"
        logger.warning(f"[R4 熵值监控] 归档读取失败(非阻断): {e!r}")
        return s

    # 逐期归一化熵（仅取已对账且有 fused_probs 的记录）
    per_period: list[tuple[int, dict[str, float]]] = []
    for r in arch.values():
        if not (r.get("reconciled") and r.get("predictions")):
            continue
        preds = r.get("predictions") or {}
        pos_norm: dict[str, float] = {}
        for pos in POSITIONS:
            fp = (preds.get(pos) or {}).get("fused_probs")
            if isinstance(fp, list) and len(fp) == 10:
                ne = normalized_entropy(np.asarray(fp, dtype=float))
                if ne is not None:
                    pos_norm[pos] = ne
        if pos_norm:
            try:
                period = int(r.get("period", 0))
            except Exception:  # 边界统一捕获异常并记录（含异常对象）
                period = 0
            per_period.append((period, pos_norm))

    if not per_period:
        s = dict(empty_state)
        s["skipped"] = "no reconciled fused_probs records"
        return s

    per_period.sort(key=lambda t: t[0])
    per_period = per_period[-window:]
    n = len(per_period)

    pos_means = {
        pos: float(np.mean([pn[pos] for _, pn in per_period if pos in pn]))
        for pos in POSITIONS
        if any(pos in pn for _, pn in per_period)
    }
    period_means = [float(np.mean(list(pn.values()))) for _, pn in per_period]
    mean_norm = float(np.mean(period_means))
    min_norm = float(np.min(period_means))

    reasons: list[str] = []
    collapse = False
    if n >= min_periods:
        if mean_norm < low_threshold:
            collapse = True
            reasons.append(
                f"窗口平均归一化熵 {mean_norm:.4f} < 阈值 {low_threshold:.2f}"
                f"（均匀基线=1.0，整体分布塌缩/过度自信）"
            )
        for pos, m in pos_means.items():
            if m < pos_threshold:
                collapse = True
                reasons.append(
                    f"位置 {pos} 平均归一化熵 {m:.4f} < 位置阈值 {pos_threshold:.2f}"
                    f"（单位置塌缩，stacking 倾斜形态）"
                )

    state = {
        "evaluated_at": now_utc8().isoformat(timespec="seconds"),
        "collapse": collapse,
        "n_periods": n,
        "mean_normalized_entropy": round(mean_norm, 4),
        "min_period_normalized_entropy": round(min_norm, 4),
        "uniform_baseline_bits": round(UNIFORM_BASELINE_BITS, 6),
        "per_position": {k: round(v, 4) for k, v in pos_means.items()},
        "reasons": reasons,
        "window": int(window),
        "min_periods": int(min_periods),
        "low_threshold": float(low_threshold),
        "pos_threshold": float(pos_threshold),
        "skipped": None,
    }

    try:
        STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
        STATE_PATH.write_text(json.dumps(state, indent=2, ensure_ascii=False), encoding="utf-8")
    except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
        logger.warning(f"[R4 熵值监控] 状态持久化失败(非阻断): {e}")

    try:
        HISTORY_PATH.parent.mkdir(parents=True, exist_ok=True)
        with HISTORY_PATH.open("a", encoding="utf-8") as f:
            f.write(
                json.dumps(
                    {
                        "evaluated_at": state["evaluated_at"],
                        "n_periods": n,
                        "mean_normalized_entropy": state["mean_normalized_entropy"],
                        "per_position": state["per_position"],
                        "collapse": collapse,
                    },
                    ensure_ascii=False,
                )
                + "\n"
            )
    except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
        logger.warning(f"[R4 熵值监控] 历史追加失败(非阻断): {e}")

    if collapse:
        logger.warning(f"[R4 熵值监控] 塌缩告警: {reasons}")
    return state


def get_state() -> dict:
    """读取最近一次评估状态（消费面：晨检/报告渲染）。"""
    try:
        if STATE_PATH.exists():
            return json.loads(STATE_PATH.read_text(encoding="utf-8"))
    except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
        logger.warning(f"[entropy_drift_monitor.py:get_state] 静默异常已留痕: {e!r}")
    return {}


def is_collapse_active() -> bool:
    """塌缩告警是否处于活跃状态（供未来熔断升级决策查询，当前仅观测）。"""
    return bool(get_state().get("collapse", False))
