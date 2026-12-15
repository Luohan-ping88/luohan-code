"""位置专属、步行前推、无泄漏的数字边际偏差重校准。

背景（2026-12-03 AI 自主对账，证据见 F:\\cloud\\_sync）：
- 对 245 期存档对账发现模型存在**固化的静态数字频率偏置**：预测 top-1 数字频率与
  真实开奖频率的 chi2-like 高达 70~141（如个位稳定高估 2 号 +12.7%、低估 1 号 -11.8%）。
- 该偏置是模型过拟合训练期数字边际、而非真实时序信号的表现，且在样本外持续存在
  （5 折无泄漏回测：移除偏置后 top1 +0.4pp / top3 +0.8pp / top8 +1.1pp）。

本模块用**最近 window 期**的「模型自身预测边际」与「真实开奖边际」之比修正当前
p_final，仅使用历史数据（无未来泄漏），消除静态偏置：

    corrected = renorm(p_final * (emp_marg / max(pred_marg, floor)) ** strength)

设计纪律：
- fail-open：配置禁用 / 数据不足 / 分布近均匀 / 任何异常 → 原样返回 p_final。
- 校正强度 strength 默认 0.25：完整强度 1.0 会用 200 期边际覆盖当期信号，
  使 Top8 集合僵化（2026-12-09 实测十位连续 6 期同集合）。106 期无泄漏步行前推：
  strength=0.25 的 Top8=83.21%（完整强度 83.93%），集合相邻变化率 83.64%
  （完整强度仅 50.91%），且 NLL 最优；故保留校准但显著降低覆盖当期排名的能力。
- fail-open：配置禁用 / 数据不足 / 分布近均匀 / 任何异常 → 原样返回 p_final。
- 近均匀跳过门：当 p_final.max() <= 0.101（模型无主张）时不校正，避免把无信息分布
  强行推向历史频率，同时保护未训练/零特征的均匀金标输出。
- 按文件 mtime 缓存边际估计，避免每次预测重读全量历史（与 predictor_runtime 同模式）。
"""

from __future__ import annotations

import json
import logging
from pathlib import Path

import numpy as np

logger = logging.getLogger(__name__)

REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_HISTORY = REPO_ROOT / "data" / "raw" / "pl5_history.txt"
DEFAULT_RAW_SCORES = REPO_ROOT / "data" / "archive" / "raw_model_scores.jsonl"
DEFAULT_CONFIG = REPO_ROOT / "config" / "scheduler_config_v8.json"

_POSITIONS = ("wan", "qian", "bai", "shi", "ge")
_MODELS = ("stacking", "hmm", "copula", "bsts", "mamba", "itransformer")

# 模块级边际缓存：{(history_path, scores_path, mtime_tuple): {pos: (pred_marg, emp_marg, n)}}
_MARG_CACHE: dict[tuple, dict] = {}


def _load_cfg() -> dict:
    try:
        cfg = json.loads(DEFAULT_CONFIG.read_text(encoding="utf-8"))
        sec = cfg.get("prediction_enhancements", {})
        dbr = sec.get("digit_bias_recalibration", {}) if isinstance(sec, dict) else {}
        dbr = dbr if isinstance(dbr, dict) else {}
    except Exception:
        return {}
    return _merge_math_theory_strength(dbr)


def _merge_math_theory_strength(dbr: dict) -> dict:
    """【数学理论阶段 2026-12-15】合并 ``digit_bias_strength``（**只降不升**）。

    当数学阶段在本周期给出了「边际非平稳/出现反例」的反例证据时，长期窗口边际的
    可信度下降 ⇒ 降低校正强度；任何异常/无输入/降级 一律原样返回（行为零变化）。
    """
    try:
        from src.core.research.math_theory_bridge import prediction_overrides

        ov = prediction_overrides(configured_strength=dbr.get("strength", 0.25))
        strength = ov.get("digit_bias_strength")
        if strength is None:
            return dbr
        merged = dict(dbr)
        merged["strength"] = strength
        merged["math_theory_source"] = "models/math_theory_directive.json"
        return merged
    except Exception as exc:
        logger.debug("[digit_bias_recalibration] 数学理论旋钮合并跳过: %s", exc)
        return dbr


def _file_signature(path: Path) -> int:
    try:
        return path.stat().st_mtime_ns
    except OSError:
        return 0


def _reconstruct_fused(entry: dict) -> np.ndarray | None:
    """从 raw_model_scores 一行复现融合分布（权重加权 6 向量）。"""
    w = entry.get("weights_used") or {}
    vecs = [entry.get("p_" + m) for m in _MODELS]
    if any(v is None or len(v) != 10 for v in vecs):
        return None
    total = sum(float(w.get(m, 0.0)) for m in _MODELS)
    if total <= 0:
        return None
    p = np.zeros(10)
    for m, v in zip(_MODELS, vecs):
        p += float(w.get(m, 0.0)) * np.asarray(v, dtype=float)
    s = p.sum()
    return p / s if s > 0 else None


def _estimate_marginals(
    history_path: Path,
    scores_path: Path,
    window: int,
    min_samples: int,
) -> dict[str, tuple[np.ndarray, np.ndarray, int]]:
    """返回 {pos: (pred_marg, emp_marg, n)}；任一来源缺失返回空 dict（fail-open）。"""
    out: dict[str, tuple[np.ndarray, np.ndarray, int]] = {}
    try:
        # 真实开奖边际（最近 window 行）
        emp: dict[str, list[int]] = {p: [] for p in _POSITIONS}
        if history_path.exists():
            lines = history_path.read_text(encoding="utf-8", errors="replace").splitlines()
            for line in lines[-window:]:
                parts = line.split()
                if len(parts) < 7 or not (parts[0].isdigit() and len(parts[0]) == 7):
                    continue
                try:
                    digits = [int(x) for x in parts[2:7]]
                except ValueError:
                    continue
                for i, p in enumerate(_POSITIONS):
                    if 0 <= digits[i] <= 9:
                        emp[p].append(digits[i])
        # 模型预测边际（最近 window 条 raw scores，按位置）
        pred: dict[str, list[np.ndarray]] = {p: [] for p in _POSITIONS}
        if scores_path.exists():
            # 只读末尾 window*6 行足够覆盖每位置 window 条
            with scores_path.open("r", encoding="utf-8") as fh:
                tail = fh.readlines()[-window * 8:]
            for line in tail:
                line = line.strip()
                if not line:
                    continue
                try:
                    entry = json.loads(line)
                except Exception:
                    continue
                pos = entry.get("position")
                if pos not in pred:
                    continue
                fused = _reconstruct_fused(entry)
                if fused is not None:
                    pred[pos].append(fused)
        for p in _POSITIONS:
            if len(emp[p]) < min_samples or len(pred[p]) < min_samples:
                continue
            emp_marg = np.bincount(np.asarray(emp[p], dtype=int), minlength=10).astype(float)
            emp_marg = emp_marg / emp_marg.sum()
            pred_marg = np.mean(np.asarray(pred[p][-window:], dtype=float), axis=0)
            pred_marg = pred_marg / pred_marg.sum()
            out[p] = (pred_marg, emp_marg, min(len(emp[p]), len(pred[p])))
    except Exception as exc:
        logger.debug("[digit_bias_recalibration] 边际估计异常 fail-open: %s", exc)
        return {}
    return out


def _get_marginals(cfg: dict) -> dict[str, tuple[np.ndarray, np.ndarray, int]]:
    history_path = Path(cfg.get("history_path", str(DEFAULT_HISTORY)))
    scores_path = Path(cfg.get("raw_scores_path", str(DEFAULT_RAW_SCORES)))
    window = int(cfg.get("window", 200))
    min_samples = int(cfg.get("min_samples", 50))
    key = (str(history_path), str(scores_path), _file_signature(history_path),
           _file_signature(scores_path), window, min_samples)
    cached = _MARG_CACHE.get(key)
    if cached is not None:
        return cached
    marginals = _estimate_marginals(history_path, scores_path, window, min_samples)
    _MARG_CACHE.clear()  # 单键缓存，文件一变即整体失效
    _MARG_CACHE[key] = marginals
    return marginals


def apply_digit_bias_recalibration(
    p_final,
    pos: str,
    cfg: dict | None = None,
) -> np.ndarray:
    """对 p_final(10,) 施加位置专属边际偏差校正；任何异常/不足原样返回。"""
    if cfg is None:
        cfg = _load_cfg()
    if not cfg.get("enabled", False):
        return np.asarray(p_final, dtype=float)
    p = np.asarray(p_final, dtype=float)
    if p.ndim != 1 or p.size != 10:
        return p
    uniform_skip_maxp = float(cfg.get("uniform_skip_maxp", 0.101))
    if p.max() <= uniform_skip_maxp:
        # 模型近均匀（无主张）→ 不校正（保护金标 + 避免无信息放大）
        return p
    try:
        marginals = _get_marginals(cfg)
        if pos not in marginals:
            return p
        pred_marg, emp_marg, n = marginals[pos]
        strength = float(cfg.get("strength", 0.25))
        strength = min(1.0, max(0.0, strength))
        if strength <= 0:
            return p
        floor = float(cfg.get("floor", 1e-3))
        ratio = emp_marg / np.clip(pred_marg, floor, None)
        # 温度化校正：strength<1 保留当期融合信号，避免长期边际直接锁死 Top8 集合。
        corrected = p * np.power(ratio, strength)
        s = corrected.sum()
        if s <= 0:
            return p
        return corrected / s
    except Exception as exc:
        logger.debug("[digit_bias_recalibration] apply 异常 fail-open: %s", exc)
        return p
