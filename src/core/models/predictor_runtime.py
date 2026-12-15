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
import logging
from pathlib import Path

import numpy as np

logger = logging.getLogger(__name__)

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

    【数学理论阶段 2026-12-15】合并 ``models/math_theory_directive.json`` 的
    白名单旋钮 ``probability_shrinkage_alpha``（[0.05,0.20] 有界、同周期 status=ok）。
    无可用输入时返回**原配置对象**，调用方行为与未接入前逐位一致。
    """
    path = REPO_ROOT / "config" / "scheduler_config_v8.json"
    try:
        mtime = path.stat().st_mtime_ns
    except OSError:
        return {}
    cached = _SHRINKAGE_CFG_CACHE.get("entry")
    key = (str(path), mtime)
    if cached is not None and cached[0] == key:
        sh = cached[1]
    else:
        try:
            cfg = json.loads(path.read_text(encoding="utf-8"))
            sec = cfg.get("prediction_enhancements", {})
            sh = sec.get("probability_shrinkage", {}) if isinstance(sec, dict) else {}
            sh = sh if isinstance(sh, dict) else {}
        except Exception:
            sh = {}
        _SHRINKAGE_CFG_CACHE["entry"] = (key, sh)
    return _merge_math_theory_alpha(sh)


def _merge_math_theory_alpha(sh: dict) -> dict:
    """把数学理论阶段的 alpha 合并进收缩配置（失败/无输入原样返回）。"""
    try:
        from src.core.research.math_theory_bridge import prediction_overrides

        ov = prediction_overrides()
        alpha = ov.get("probability_shrinkage_alpha")
        if alpha is None or not sh.get("enabled", True):
            return sh
        merged = dict(sh)
        merged["alpha"] = alpha
        merged["math_theory_source"] = "models/math_theory_directive.json"
        return merged
    except Exception as exc:
        logger.debug("[math_theory] 收缩旋钮合并跳过(非阻断): %s", exc)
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
