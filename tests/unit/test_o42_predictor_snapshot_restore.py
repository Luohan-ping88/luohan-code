"""O-42 回归锁：predictor 快照/还原必须保住策略权重。

缺陷（2026-10-07 实证）
----------------------
``window_winners_fusion._snapshot_predictor`` 原先取 ``model_weights`` 与
``feature_selection``，而 ``EnhancedPredictor`` 上**不存在**这两个属性
（真名 ``_strategy_weights`` / ``feature_selection_method``）⇒ getattr 恒 None
⇒ ``_restore_predictor`` 调 ``apply_strategy_weights(None, ...)`` 走 else 分支把
``_strategy_weights`` 置 None ⇒ ``final_prediction`` 主推理回落默认动态权重。

生产后果：``final_prediction.json`` 与 ``pre_sale_prediction.json`` 口径不一致
⇒ C5 确定性自检首次 0/5；且 ``feedback_learning`` 消费 final_prediction 会拿到
错误权重下的结果。日志铁证：L322384 只打 ``ensemble_method``、无「已应用策略权重」行。

锁范式（对齐 O-37 / O-44）
--------------------------
* 期望值由**生产源码结构性推导**（禁硬编码清单）
* 直接驱动**生产真方法** ``EnhancedPredictor.apply_strategy_weights``（不用 stub）
* ``test_has_teeth`` 防退化、``test_scan_nonempty`` 防空转
"""

from __future__ import annotations

import re
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[2]
ENHANCED = ROOT / "src" / "core" / "models" / "enhanced_predictor.py"
FUSION = ROOT / "src" / "core" / "fusion" / "window_winners_fusion.py"

try:
    from src.core.fusion.window_winners_fusion import (
        _STRATEGY_WEIGHT_ORDER,
        _restore_predictor,
        _snapshot_predictor,
    )
    from src.core.models.enhanced_predictor import EnhancedPL5Predictor
except ImportError:  # pragma: no cover
    import sys

    sys.path.insert(0, str(ROOT))
    from src.core.fusion.window_winners_fusion import (
        _STRATEGY_WEIGHT_ORDER,
        _restore_predictor,
        _snapshot_predictor,
    )
    from src.core.models.enhanced_predictor import EnhancedPL5Predictor


def _predictor() -> EnhancedPL5Predictor:
    """轻量实例：只装配 apply_strategy_weights 需要的属性，避免加载模型。"""
    p = EnhancedPL5Predictor.__new__(EnhancedPL5Predictor)
    p._strategy_weights = None
    p.ensemble_method = "weighted_average"
    p.feature_selection_method = None
    return p


def _src(path: Path) -> str:
    text = path.read_text(encoding="utf-8")
    # 【大文件拆分 2026-11-30】权重/策略方法迁入 Mixin，合并扫描保持守卫有效。
    if path == ENHANCED:
        text += "\n" + (path.parent / "_predictor_weight_mixin.py").read_text(encoding="utf-8")
    return text


# --------------------------------------------------------------------------
def test_t1_snapshot_keys_exist_on_predictor() -> None:
    """快照键必须是 EnhancedPredictor 上**真实存在**的属性（O-42 根因防复发）。"""
    src = _src(ENHANCED)
    # 真属性（结构性推导：源码中确实被赋值过）
    assert re.search(r"self\._strategy_weights\s*=", src), "源码中未找到 self._strategy_weights"
    assert re.search(r"self\.feature_selection_method\s*=", src), "未找到 feature_selection_method"
    assert re.search(r"self\.ensemble_method\s*=", src), "未找到 ensemble_method"

    p = _predictor()
    p.apply_strategy_weights({"stacking": 0.38, "hmm": 0.08, "copula": 0.08})
    snap = _snapshot_predictor(p)

    assert "_strategy_weights" in snap
    assert "feature_selection_method" in snap
    assert "ensemble_method" in snap
    # 缺陷键不得回来
    assert "model_weights" not in snap
    assert "feature_selection" not in snap
    # 且旧键在 predictor 上确实取不到（证明当年 getattr 恒 None）
    assert getattr(p, "model_weights", None) is None
    assert getattr(p, "feature_selection", None) is None


def test_t2_weight_order_matches_production() -> None:
    """``_STRATEGY_WEIGHT_ORDER`` 必须与 enhanced_predictor 内的 order 逐一对应。"""
    src = _src(ENHANCED)
    # 文件内有多处 order=[...]（2047/2060 为特征列重排），须取**模型权重顺序**那一处：
    # 判据 = 列表中含 "stacking"（结构性推导，不硬编码行号，容忍行号漂移）
    candidates = [
        [x.strip().strip("\"'") for x in m.group(1).split(",") if x.strip()]
        for m in re.finditer(r"order\s*=\s*\[([^\]]+)\]", src)
    ]
    prod_order = next((c for c in candidates if "stacking" in c), None)
    assert prod_order, "未能在 enhanced_predictor.py 中定位模型权重 order 列表（源码结构可能已变）"
    assert list(_STRATEGY_WEIGHT_ORDER) == prod_order, (
        f"权重顺序漂移: 融合侧={list(_STRATEGY_WEIGHT_ORDER)} vs 生产={prod_order}"
    )


def test_t3_restore_preserves_strategy_weights() -> None:
    """核心行为锁：影子融合污染后，还原必须把策略权重恢复如初。"""
    p = _predictor()
    p.apply_strategy_weights(
        {"stacking": 0.38, "hmm": 0.08, "copula": 0.08, "bsts": 0.107, "mamba": 0.127,
         "itransformer": 0.226}
    )
    w0 = p._strategy_weights.copy()
    em0, fs0 = p.ensemble_method, p.feature_selection_method

    snap = _snapshot_predictor(p)

    # 模拟影子融合的多次 apply（污染）
    p.apply_strategy_weights({"stacking": 0.4, "hmm": 0.08, "copula": 0.08, "bsts": 0.1,
                              "mamba": 0.12, "itransformer": 0.22})
    assert not np.allclose(p._strategy_weights, w0), "污染步骤未生效，用例空转"
    p.apply_strategy_weights({"stacking": 0.34, "hmm": 0.08, "copula": 0.08, "bsts": 0.12,
                              "mamba": 0.14, "itransformer": 0.24})

    _restore_predictor(p, snap)

    assert p._strategy_weights is not None, "O-42 回归：还原后策略权重被清空"
    assert np.allclose(p._strategy_weights, w0), "O-42 回归：还原后权重与快照不一致"
    assert p.ensemble_method == em0
    assert p.feature_selection_method == fs0


def test_t4_restore_none_snapshot_keeps_dynamic_weights() -> None:
    """快照本就无策略权重时，还原后仍应是无策略权重（不凭空造权重）。"""
    p = _predictor()
    snap = _snapshot_predictor(p)
    assert snap["_strategy_weights"] is None

    p.apply_strategy_weights({"stacking": 0.5, "mamba": 0.5})
    assert p._strategy_weights is not None

    _restore_predictor(p, snap)
    assert p._strategy_weights is None


def test_has_teeth() -> None:
    """防退化：扫描器必须能检出旧的错误键（给带毒样本自测）。"""
    poison = [
        '"model_weights": getattr(predictor, "model_weights", None),',
        '"feature_selection": getattr(predictor, "feature_selection", None),',
        '"_strategy_weights": None,',  # 合规范式，不应被检出
    ]
    bad_key_re = re.compile(r'"(?:model_weights|feature_selection)"\s*:\s*getattr\(')
    detected = [s for s in poison if bad_key_re.search(s)]
    assert len(detected) == 2, f"扫描器失明，仅检出 {len(detected)}/2"
    assert poison[2] not in detected


def test_scan_nonempty() -> None:
    """防空转：被扫文件真实存在、非空，且当前源码不得残留错误键。"""
    for path in (ENHANCED, FUSION):
        assert path.exists() and path.stat().st_size > 1000, f"路径漂移: {path}"
    fusion_src = _src(FUSION)
    bad_key_re = re.compile(r'"(?:model_weights|feature_selection)"\s*:\s*getattr\(')
    hits = [ln.strip()[:100] for ln in fusion_src.splitlines() if bad_key_re.search(ln)]
    assert not hits, f"window_winners_fusion.py 残留 O-42 错误快照键: {hits}"
    # 且确实走了真属性
    assert "_strategy_weights" in fusion_src
    assert "feature_selection_method" in fusion_src


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(pytest.main([__file__, "-q"]))


def test_o35_clear_warning_names_caller(monkeypatch) -> None:
    """2026-12-15：清空策略权重的告警必须带 caller=函数@文件:行，便于定位来源。"""
    import src.core.models._predictor_weight_mixin as mixin

    p = _predictor()
    p.apply_strategy_weights(
        {"stacking": 0.28, "hmm": 0.08, "copula": 0.08, "bsts": 0.14, "mamba": 0.16,
         "itransformer": 0.26}
    )
    assert p._strategy_weights is not None
    calls = []
    monkeypatch.setattr(mixin.logger, "warning", lambda fmt, *a, **k: calls.append(fmt % a))
    p.apply_strategy_weights(None)
    assert p._strategy_weights is None, "清空语义不得改变"
    assert calls, "清空时必须留痕"
    assert "caller=" in calls[0] and "test_o35_clear_warning_names_caller" in calls[0]
