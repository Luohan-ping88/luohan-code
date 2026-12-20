"""预测器运行时小件：产物路径解析 + 概率校准收缩。

从 enhanced_predictor.py 抽离（big_file_gate 收缩纪律，SDD IN-02）。

校准证据（scripts/analysis/skill_benchmark.py，102 期 530 个位置样本）：
- 生产融合分布 OOF NLL=2.3281，劣于均匀基线 ln10=2.3026（过自信）；
- 步行前推折内最优收缩 α=[0.05, 0, 0]，即当前无可证实的样本外技能；
- 收缩 p_out = α·p + (1−α)/10 是严格单调变换 ⇒ Top-k 排名与命中率不变，
  仅让过自信概率向基线收敛（NLL/Brier 改善、不确定性更诚实、输出更稳）。
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from src.core.utils.logger import get_logger

logger = get_logger(__name__)

REPO_ROOT = Path(__file__).resolve().parents[3]
SHRINKAGE_DEFAULT_ALPHA = 0.1  # 保守正则：接近 OOF 最优（0–0.05），保留排名语义
_SHRINKAGE_CFG_CACHE: dict[str, tuple[tuple[str, int], dict] | None] = {"entry": None}


def applied_strategy_weights_path() -> Path:
    """阶段2 treatment 权重文件路径（测试可重定向，避免依赖生产 logs/）。"""
    return REPO_ROOT / "logs" / "applied_strategy_weights.json"


def load_shrinkage_cfg() -> dict:
    """读取 prediction_enhancements.probability_shrinkage；异常=空配置。

    配置可能被 predict 的每个位置各读一次，故按 ``mtime_ns`` 缓存：文件一变即失效，
    未变时只付一次 ``stat``。返回的 dict 是缓存对象，调用方只读不改。
    """
    path = REPO_ROOT / "config" / "scheduler_config_v8.json"
    try:
        mtime = path.stat().st_mtime_ns
    except OSError:
        return {}
    cached = _SHRINKAGE_CFG_CACHE.get("entry")
    key = (str(path), mtime)
    if cached is not None and cached[0] == key:
        return cached[1]
    try:
        cfg = json.loads(path.read_text(encoding="utf-8"))
        sec = cfg.get("prediction_enhancements", {})
        sh = sec.get("probability_shrinkage", {}) if isinstance(sec, dict) else {}
        sh = sh if isinstance(sh, dict) else {}
    except Exception:
        sh = {}
    _SHRINKAGE_CFG_CACHE["entry"] = (key, sh)
    return sh


def apply_probability_shrinkage(p_final, cfg: dict):
    """纯函数：按 cfg {"enabled": true, "alpha": 0.1} 收缩；非法配置原样返回。"""
    if not cfg.get("enabled", True):
        return p_final
    try:
        alpha = float(cfg.get("alpha", SHRINKAGE_DEFAULT_ALPHA))
    except (TypeError, ValueError):
        return p_final
    if not 0.0 < alpha < 1.0:
        return p_final
    p = np.asarray(p_final, dtype=float)
    if p.ndim != 1 or p.size == 0:
        return p_final
    out = np.clip(alpha * p + (1.0 - alpha) / p.size, 0.0, None)
    total = float(out.sum())
    if total <= 0:
        return p_final
    return out / total


def apply_configured_shrinkage(p_final):
    """生产入口：读配置 + 收缩；任何异常 fail-open 返回原分布。"""
    try:
        return apply_probability_shrinkage(p_final, load_shrinkage_cfg())
    except Exception as exc:
        logger.debug("[probability_shrinkage] 静默异常留痕，维持原 p_final: %s", exc)
        return p_final


def apply_output_gate(p_final, pos=None, period=None, k=8):
    """生产入口：无信号门控 + 概率收缩（二者合流，避免二次压平排序）。

    语义与证据见 ``src/core/models/no_signal_gate.py`` 模块 docstring。
    - 门给出裁决（BELOW_GATE / EDGE_DETECTED）→ 用门输出的最终分布，
      **不再**叠加 α 收缩：门已按样本外 λ 校准，二次收缩会把概率间隙压到
      归档 4 位舍入以下，从而破坏 ``top_k ≡ argsort(prob)[:k]`` 契约。
    - 门不裁决（关闭/样本不足/异常）→ 回落原有的 α 概率收缩（零行为改动）。
    返回 ``(分布, 门控留痕 dict|None)``。
    """
    try:
        from src.core.models.no_signal_gate import apply_gate

        gated, info = apply_gate(p_final, pos=pos, period=period, k=k)
        if info is not None:
            return gated, info
        return apply_configured_shrinkage(p_final), None
    except Exception as exc:  # 边界统一捕获：门控失效绝不阻断预测主链
        logger.debug("[no_signal_gate] 入口异常，回落原收缩: %s", exc)
        return apply_configured_shrinkage(p_final), None
