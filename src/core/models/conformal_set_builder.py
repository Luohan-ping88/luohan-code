"""A. 保形预测接入生产 —— 滚动校准 + 有限样本有效覆盖保证。

设计要点（贴合排列五时序场景）:
- 保形预测只需「可交换性」(弱于 i.i.d.)，给出边际覆盖保证:
  真实数字落在预测集内的概率 ≥ 1 - alpha（有限样本成立）。
- 校准集取自「已对账历史预测」(reconcile 后既有 fused_probs 又有 actual)，
  用近期窗口滚动拟合，保证与当前模型分布尽量同分布。
- 生产预测时，用加载的逐位置分位数把融合概率映射成「达标覆盖」的预测集；
  校准不足时安全回退到固定 Top-k（与旧行为一致，不退化）。

与现有模块关系: 复用 bayesian_uncertainty.ConformalPredictor 的非一致性分数定义
(s = 1 - p[label])，但按位置持久化分位数，避免 pickle 整个估计器。
"""

from __future__ import annotations

import json
import logging  # noqa: F401  # 保留：改动前供 logging.getLogger 使用，避免删除引入未知依赖
from pathlib import Path

import numpy as np

from src.core.utils.logger import get_logger

# 【O-32 A-03 2026-09-30】迁移至 PL5 命名空间：原 __name__ logger 的 INFO
# 被 root handler（WARNING 级）静默丢弃；DetailFormatter 剥离 "PL5." 前缀后
# 渲染标签与本迁移前逐字符相同。
logger = get_logger(__name__)

ROOT = Path(__file__).resolve().parent.parent.parent.parent
STATE_PATH = ROOT / "logs" / "conformal_state.json"
POSITIONS = ["wan", "qian", "bai", "shi", "ge"]


def _compute_quantile(
    probs: np.ndarray, labels: np.ndarray, alpha: float, min_samples: int = 3
) -> float | None:
    """在标准保形约定下计算非一致性分位数 (s = 1 - p[label])。

    min_samples: 最小有效样本数（默认 3）。保形分位数在 n>=3 时已有统计意义，
    过严（如 5）会导致日循环初期 fused_probs 样本不足时永远拟合不出分位数。
    """
    n = len(labels)
    if n < min_samples:
        return None
    scores = 1.0 - probs[np.arange(n), labels.astype(int)]
    q_level = np.ceil((1 - alpha) * (n + 1)) / n
    q_level = min(q_level, 1.0)
    return float(np.quantile(scores, q_level, method="higher"))


def _predict_set_from_quantile(prob: np.ndarray, quantile: float) -> tuple[list[int], float]:
    """给定分位数，返回覆盖集(索引)与集合内概率和。"""
    scores = 1.0 - prob
    pred_set = np.where(scores <= quantile)[0].tolist()
    if not pred_set:
        pred_set = [int(np.argmax(prob))]
    coverage = float(np.sum(prob[pred_set]))
    return pred_set, coverage


def update_calibration_from_archive(
    archive_json: Path,
    window: int = 150,
    target_coverage: float = 0.85,
    min_samples: int = 3,
) -> dict:
    """读取已对账归档，按位置拟合保形分位数并持久化。

    要求归档记录含 predictions[pos]['fused_probs'] 与 actual[pos]。
    历史记录缺 fused_probs 时该位置跳过（自然累积，首数日可能为空）。
    min_samples: 每位置最小有效样本（默认 3，放宽原硬编码 5 以适配日循环初期）。
    """
    alpha = 1.0 - target_coverage
    try:
        if not archive_json.exists():
            return {"ok": False, "reason": "archive 不存在"}
        arch = json.loads(archive_json.read_text(encoding="utf-8"))
    except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
        return {"ok": False, "reason": str(e)}

    # 【对账有效性过滤 2026-11-07】剔除回溯补录期（predicted_at 晚于开奖，
    # 命中率被抬高到 0.80），否则校准覆盖被污染。无标记的历史记录默认有效（向后兼容）。
    recs = [
        r
        for r in arch.values()
        if r.get("reconciled")
        and r.get("actual")
        and r.get("predictions")
        and r.get("reconciliation", {}).get("valid", True) is not False
    ]
    recs.sort(key=lambda r: r.get("period", 0))
    recs = recs[-window:]

    per_pos: dict[str, dict] = {}
    for pos in POSITIONS:
        probs_list, labels = [], []
        for r in recs:
            fp = (r.get("predictions", {}).get(pos, {}) or {}).get("fused_probs")
            av = (r.get("actual", {}) or {}).get(pos)
            if isinstance(fp, list) and len(fp) == 10 and isinstance(av, int) and 0 <= av <= 9:
                probs_list.append(np.asarray(fp, dtype=float))
                labels.append(av)
        if len(labels) < min_samples:
            continue
        P = np.vstack(probs_list)
        L = np.asarray(labels, dtype=int)
        q = _compute_quantile(P, L, alpha, min_samples=min_samples)
        if q is None:
            continue
        # 包含率 = 真实数字落入保形集合的比例（保形有效性的正确度量，应 ≥ 1-alpha）
        incl = [
            1 if int(L[i]) in _predict_set_from_quantile(P[i], q)[0] else 0 for i in range(len(L))
        ]
        emp_cov = float(np.mean(incl))
        per_pos[pos] = {
            "alpha": round(alpha, 4),
            "quantile": round(q, 6),
            "empirical_coverage": round(emp_cov, 4),
            "target_coverage": round(target_coverage, 4),
            "n": len(L),
        }

    state = {
        "updated_at": __import__("datetime").datetime.now().isoformat(timespec="seconds"),
        "target_coverage": round(target_coverage, 4),
        "window": window,
        "positions": per_pos,
        "positions_available": len(per_pos),
    }
    try:
        STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
        STATE_PATH.write_text(json.dumps(state, indent=2, ensure_ascii=False), encoding="utf-8")
    except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
        logger.warning(f"[conformal] 持久化失败: {e}")
    return {"ok": True, "positions": list(per_pos.keys()), "n_records": len(recs)}


def load_state() -> dict:
    try:
        if STATE_PATH.exists():
            return json.loads(STATE_PATH.read_text(encoding="utf-8"))
    except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
        logger.warning(f"[conformal_set_builder.py:L133] 静默异常已留痕: {e!r}")
    return {}


def predict_set(
    pos: str, p_fused: np.ndarray, state: dict | None = None, fallback_top_k: int = 8
) -> tuple[list[int], float, str]:
    """对单位置融合概率产出保形覆盖集。

    Returns: (prediction_set, coverage, source)
      source = 'conformal' 或 'fallback'(校准不足时)
    """
    p_fused = np.asarray(p_fused, dtype=float)
    p_fused = p_fused / (p_fused.sum() + 1e-12)
    if state is None:
        state = load_state()
    pos_state = (state or {}).get("positions", {}).get(pos)
    if pos_state and "quantile" in pos_state:
        s, cov = _predict_set_from_quantile(p_fused, float(pos_state["quantile"]))
        return s, cov, "conformal"
    # 安全回退：固定 Top-k（与旧行为一致）
    idx = np.argsort(p_fused)[::-1][:fallback_top_k]
    return [int(i) for i in idx], float(np.sum(p_fused[idx])), "fallback"
