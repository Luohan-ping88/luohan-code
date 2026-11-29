"""O-98 回归锁：M2 影子准入回测的「权重契约 + 回退污染 fail-closed」。

背景（2026-10-20 复检首跑实证）：
  ``StrategyEvaluator.backtest_paired_diffs`` 把 ``{模型名: 权重}`` dict 直接下传给
  ``EnhancedPL5Predictor.predict(model_weights=...)``，而后者（``enhanced_predictor.py:4336``）
  执行 ``np.asarray(model_weights, dtype=float)`` —— 该处只接受 6 元有序 list。
  传 dict ⇒ ``TypeError: float() argument must be a string or a real number, not 'dict'``
  ⇒ 五位置全部走 HIGH-4 均匀分布回退 ⇒ 候选/基线两侧结果恒等 ⇒ 配对差恒 0
  ⇒ 影子裁决被**静默伪造**成 BELOW_GATE（当晚 200 条 [ERROR] 全部由此产生）。

本锁固定三件事（任一退化即红灯）：
  c1  回测下传的 model_weights 必须是 6 元有序 list（MODEL_KEY_ORDER 顺序），绝不是 dict；
  c2  回退（fallback）段必须被计数并暴露为 ``last_backtest_fallback_hits``（可感知，不静默）；
  c3  台账读取必须剔除 ``backtest_status=invalid`` / ``INVALID_BACKTEST`` 记录，且可数。
  c4  根因不可回潮：``np.asarray(dict, dtype=float)`` 必须仍然抛 TypeError（文档化契约）。
"""

from __future__ import annotations

import json
import os
import sys
import types

import numpy as np
import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from src.core.self_learn_guidance.constants import (  # noqa: E402
    DEFAULT_MODEL_WEIGHTS,
    MODEL_KEY_ORDER,
)
from src.core.strategy_evaluator import POSITION_NAMES, StrategyEvaluator  # noqa: E402

SHADOW_SCHEMA = "oc.m2_admission_shadow/1.0"


class _FakePredictor:
    """只记录 predict 调用形态，返回可控结果。"""

    def __init__(self, fallback: bool = False):
        self.calls: list = []
        self.contract_failure = False
        self._fallback = fallback

    def predict(
        self,
        features,
        recent_original_data=None,
        top_k=8,
        use_rl=True,
        use_uncertainty=True,
        model_weights=None,
    ):
        self.calls.append(model_weights)
        out = {}
        for pos in POSITION_NAMES:
            item = {
                "top_k": list(range(10))[:top_k],
                "probabilities": [0.1] * top_k,
            }
            if self._fallback:
                item["fallback"] = True
                item["error"] = "injected"
            out[pos] = item
        return out


def _make_evaluator(fallback: bool = False) -> StrategyEvaluator:
    """绕过重构造（不加载 pkl / 不碰生产状态），只装回测所需最小依赖。"""
    ev = object.__new__(StrategyEvaluator)
    ev.predictor = _FakePredictor(fallback=fallback)
    ev._fit_heldout_predictor = lambda df: True
    ev.last_backtest_fallback_hits = 0
    return ev


def _make_df(n: int = 140):
    import pandas as pd

    rows = []
    for i in range(n):
        rows.append(
            {
                "period": 2026000 + i,
                "wan": i % 10,
                "qian": (i + 1) % 10,
                "bai": (i + 2) % 10,
                "shi": (i + 3) % 10,
                "ge": (i + 4) % 10,
            }
        )
    return pd.DataFrame(rows)


def _patch_prefix(ev: StrategyEvaluator, cols: list[str]):
    import pandas as pd

    def _get(df_raw, target):
        row = pd.Series({c: 0.5 for c in cols})
        return row, cols

    ev._get_prefix_feature_row = _get


# ───────────────────────── c1: 权重契约 ─────────────────────────


def test_c1_dict_weights_are_coerced_to_ordered_list():
    """dict 权重必须被规约成 MODEL_KEY_ORDER 有序的 6 元 list，不能原样下传。"""
    ev = _make_evaluator()
    cols = ["f%d" % i for i in range(4)]
    _patch_prefix(ev, cols)

    cand = dict(DEFAULT_MODEL_WEIGHTS)
    base = dict(DEFAULT_MODEL_WEIGHTS)
    ev.backtest_paired_diffs(cand, base, _make_df(), cols, 2)

    assert ev.predictor.calls, "predict 未被调用，回测路径退化"
    for w in ev.predictor.calls:
        assert isinstance(w, list), f"下传类型退化为 {type(w).__name__}（dict 会触发 TypeError）"
        assert len(w) == len(MODEL_KEY_ORDER)
        assert all(isinstance(x, float) for x in w)


def test_c1b_order_follows_model_key_order():
    """规约必须按 MODEL_KEY_ORDER 对齐，不能按 dict 插入序（否则权重错位）。"""
    ev = _make_evaluator()
    cols = ["f0", "f1"]
    _patch_prefix(ev, cols)

    # 只给 stacking 全权重；其它键置 0 但打乱插入顺序
    shuffled = {m: 0.0 for m in reversed(MODEL_KEY_ORDER)}
    shuffled["stacking"] = 1.0
    ev.backtest_paired_diffs(shuffled, shuffled, _make_df(), cols, 1)

    w = ev.predictor.calls[0]
    assert w[MODEL_KEY_ORDER.index("stacking")] == pytest.approx(1.0)
    assert w[MODEL_KEY_ORDER.index("itransformer")] == pytest.approx(0.0)


def test_c1c_none_weights_pass_through():
    """None 必须原样透传（保持旧行为：由 predictor 内部默认权重接管）。"""
    ev = _make_evaluator()
    cols = ["f0"]
    _patch_prefix(ev, cols)
    ev.backtest_paired_diffs(None, None, _make_df(), cols, 1)
    assert ev.predictor.calls and ev.predictor.calls[0] is None


# ───────────────────────── c2: 回退污染可感知 ─────────────────────────


def test_c2_fallback_segments_are_counted():
    """任一侧 fallback ⇒ 计数暴露，禁止静默吞成恒 0 差值。"""
    ev = _make_evaluator(fallback=True)
    cols = ["f0", "f1"]
    _patch_prefix(ev, cols)

    ev.backtest_paired_diffs(dict(DEFAULT_MODEL_WEIGHTS), dict(DEFAULT_MODEL_WEIGHTS), _make_df(), cols, 3)
    # 3 期 × 5 位置 = 15 段
    assert ev.last_backtest_fallback_hits == 3 * len(POSITION_NAMES)


def test_c2b_clean_backtest_reports_zero():
    """无回退时计数必须为 0（不得误报污染）。"""
    ev = _make_evaluator(fallback=False)
    cols = ["f0"]
    _patch_prefix(ev, cols)
    ev.backtest_paired_diffs(dict(DEFAULT_MODEL_WEIGHTS), dict(DEFAULT_MODEL_WEIGHTS), _make_df(), cols, 2)
    assert ev.last_backtest_fallback_hits == 0


# ───────────────────────── c3: 台账读取 fail-closed ─────────────────────────


def _import_gate():
    import importlib.util

    path = os.path.join(ROOT, "scripts", "_recheck_edge_promote_gate.py")
    spec = importlib.util.spec_from_file_location("_recheck_edge_promote_gate_o98", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_c3_invalid_records_are_excluded(tmp_path):
    """backtest_status=invalid / INVALID_BACKTEST 必须被剔除且可数。"""
    mod = _import_gate()
    d = tmp_path / "admission_shadow"
    d.mkdir()
    good = {
        "schema_version": SHADOW_SCHEMA,
        "gate_verdict_shadow": "BELOW_GATE",
        "card_id": "G1",
        "backtest_status": "ok",
    }
    bad1 = {
        "schema_version": SHADOW_SCHEMA,
        "gate_verdict_shadow": "INVALID_BACKTEST",
        "card_id": "B1",
        "backtest_status": "invalid",
    }
    bad2 = {
        "schema_version": SHADOW_SCHEMA,
        "gate_verdict_shadow": "BELOW_GATE",
        "card_id": "B2",
        "backtest_status": "invalid",
    }
    legacy = {  # 旧记录无 backtest_status ⇒ 向后兼容视为有效
        "schema_version": SHADOW_SCHEMA,
        "gate_verdict_shadow": "BELOW_GATE",
        "card_id": "L1",
    }
    with open(d / "20261020.jsonl", "w", encoding="utf-8") as fh:
        for o in (good, bad1, bad2, legacy):
            fh.write(json.dumps(o) + "\n")

    rows, errors, n_invalid = mod.load_shadow_rows(str(d))
    assert errors == []
    assert n_invalid == 2, "回退污染条数统计错误"
    ids = sorted(r["card_id"] for r in rows)
    assert ids == ["G1", "L1"], f"无效裁决未剔除: {ids}"


def test_c3b_missing_dir_returns_empty(tmp_path):
    mod = _import_gate()
    rows, errors, n_invalid = mod.load_shadow_rows(str(tmp_path / "nope"))
    assert (rows, errors, n_invalid) == ([], [], 0)


# ───────────────────────── c4: 根因文档化 ─────────────────────────


def test_c4_np_asarray_dict_still_raises():
    """根因冻结：dict → np.asarray(float) 仍必须抛 TypeError（说明契约不匹配真实存在）。"""
    with pytest.raises(TypeError) as ei:
        np.asarray(dict(DEFAULT_MODEL_WEIGHTS), dtype=float)
    assert "not 'dict'" in str(ei.value)
    assert isinstance(ei.value, TypeError)


def test_c4b_list_form_is_accepted():
    ordered = [float(DEFAULT_MODEL_WEIGHTS[m]) for m in MODEL_KEY_ORDER]
    arr = np.asarray(ordered, dtype=float)
    assert arr.shape == (len(MODEL_KEY_ORDER),)
    assert arr.sum() == pytest.approx(1.0)
    assert isinstance(np, types.ModuleType)
