# -*- coding: utf-8 -*-
"""O-105 回归锁：落盘契约（raw 必须是 raw；calib 必须真的落盘）。

背景（2026-10-24 整合复核发现的两处错位）
    F-1 错位：逐模型校准层在 `predict` 内**就地覆写** `p_stacking..p_itransformer`，
        而 `_persist_raw_model_scores(...)` 的调用点在其**下游** ⇒ 若不先快照，
        `data/archive/raw_model_scores.jsonl` 会被写成**校准后**值。后果：
          ① 文件名/字段语义失真（signal_gate / conformal / weight_set_evaluator
             都把它当"真实 6 模型分布"用）；
          ② 任何按 calib 再校一次的消费方会**双重收缩**
             （itransformer shrink 0.95 应用两次 ≈ 0.9975，等于把该模型抹平）。
    F-2 遗漏：`_persist_fusion_trace` 只拷贝**显式白名单**里的标量键，
        `calib` 不在白名单 ⇒ 报告声称"fusion_trace 新增 calib 字段"实际从未落盘，
        复现契约（raw + calib + weights ⇒ p_fused）名存实亡。

本锁钉三件事：
    1. 落盘函数真的会写 `calib`（且为空时不写，保持向后兼容）；
    2. `_persist_fusion_trace` 的白名单含 `calib`，并且传进去就能落盘；
    3. 源码层：`_persist_raw_model_scores` 的调用实参必须是**校准前快照**
       （`_raw_vec_precalib`），不得直接传被覆写过的 `p_*`。
"""
import ast
import json
import os

import numpy as np
import pytest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TARGET = os.path.join(REPO_ROOT, "src", "core", "models", "enhanced_predictor.py")


def _ep():
    import src.core.models.enhanced_predictor as EP
    return EP


# ---------------------------------------------------------------- 1. raw 落盘含 calib


def test_persist_raw_writes_calib(tmp_path, monkeypatch):
    EP = _ep()
    p = tmp_path / "raw.jsonl"
    monkeypatch.setattr(EP, "_RAW_SCORE_PATH", p)
    vecs = {f"p_{m}": np.full(10, 0.1) for m in
            ("stacking", "hmm", "copula", "bsts", "mamba", "itransformer")}
    EP._persist_raw_model_scores(2026999, "wan", vecs, {"stacking": 1.0},
                                 calib={"itransformer": {"strategy": "shrink", "param": 0.95}})
    rec = json.loads(p.read_text(encoding="utf-8").strip())
    assert rec["calib"] == {"itransformer": {"strategy": "shrink", "param": 0.95}}
    assert rec["period"] == 2026999 and rec["position"] == "wan"


def test_persist_raw_omits_calib_when_empty(tmp_path, monkeypatch):
    """未启用校准时不得凭空多出 calib 字段（保持历史行格式完全一致）。"""
    EP = _ep()
    p = tmp_path / "raw.jsonl"
    monkeypatch.setattr(EP, "_RAW_SCORE_PATH", p)
    EP._persist_raw_model_scores(2026999, "wan", {"p_bsts": np.full(10, 0.1)}, {}, calib={})
    rec = json.loads(p.read_text(encoding="utf-8").strip())
    assert "calib" not in rec


# ---------------------------------------------------------------- 2. fusion_trace 白名单


def test_fusion_trace_persists_calib(tmp_path, monkeypatch):
    EP = _ep()
    p = tmp_path / "fusion.jsonl"
    monkeypatch.setattr(EP, "_FUSION_TRACE_PATH", p)
    EP._persist_fusion_trace(
        2026999, "ge",
        {"p_fused": [0.1] * 10,
         "calib": {"itransformer": {"strategy": "shrink", "param": 0.95}}},
    )
    rec = json.loads(p.read_text(encoding="utf-8").strip())
    assert "calib" in rec, "calib 未落盘 —— 说明它不在 _persist_fusion_trace 的白名单里（F-2 复发）"
    assert rec["calib"]["itransformer"]["strategy"] == "shrink"


# ---------------------------------------------------------------- 3. 调用实参必须是快照


def test_call_site_uses_precalib_snapshot():
    src = open(TARGET, encoding="utf-8").read()
    tree = ast.parse(src)
    calls = [n for n in ast.walk(tree)
             if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
             and n.func.id == "_persist_raw_model_scores"]
    assert calls, "未找到 _persist_raw_model_scores 调用点（是否改名/删除？）"
    for c in calls:
        assert len(c.args) >= 3, "调用形态变了，请同步本锁"
        arg2 = c.args[2]
        # 允许名字里带 precalib（快照变量），禁止直接传裸 p_* 字典
        names = {n.id for n in ast.walk(arg2) if isinstance(n, ast.Name)}
        assert "_raw_vec_precalib" in names or any("precalib" in s for s in names), (
            "落盘实参不是校准前快照 —— raw_model_scores 会被写成校准后值（F-1 复发）"
        )


def test_precalib_snapshot_declared_before_calibration():
    """快照必须在 `_model_calib.calibrate_set` 之前赋值，否则等于没快照。"""
    src = open(TARGET, encoding="utf-8").read()
    i_snap = src.find("_raw_vec_precalib = {")
    i_cal = src.find("_model_calib.calibrate_set(")
    assert i_snap != -1 and i_cal != -1, "未找到快照或校准调用"
    assert i_snap < i_cal, "快照晚于校准 ⇒ 快照到的已是被覆写后的值（F-1 复发）"


# ---------------------------------------------------------------- 4. F-11：校准必须早于权重派生


def test_calibration_precedes_weight_derivation():
    """F-11 锁：校准块必须在 `_get_dynamic_weights` / `_build_rl_state` 之前。

    原实现把校准放在权重选择之后，导致动态权重仍按**未校准**的虚高自信分配
    （itransformer mean_max_p≈0.30 会被顶到高权重），而融合时其输出又已被压平
    ⇒ 「把过度自信的模型压下去」只落实一半。客户 2026-10-24 拍板把校准上移。
    """
    src = open(TARGET, encoding="utf-8").read()
    # 【大文件拆分 2026-11-30】_get_dynamic_weights/_build_rl_state 已迁入权重 Mixin；
    # 两份真源按「主文件 → Mixin」顺序拼接，保留「校准在前」的原始顺序语义。
    src += "\n" + open(
        os.path.join(os.path.dirname(TARGET), "_predictor_weight_mixin.py"), encoding="utf-8"
    ).read()
    i_cal = src.find("_model_calib.calibrate_set(")
    i_dyn = src.find("weights = self._get_dynamic_weights(")
    i_rl = src.find("state = self._build_rl_state(")
    assert i_cal != -1 and i_dyn != -1, "未找到校准或动态权重调用"
    assert i_cal < i_dyn, (
        "校准晚于 _get_dynamic_weights ⇒ 动态权重仍按未校准的虚高自信分配（F-11 复发）"
    )
    if i_rl != -1:
        assert i_cal < i_rl, (
            "校准晚于 _build_rl_state（当前只喂 3 个 as_is 模型，虽无数值影响，"
            "但顺序上不应回退）"
        )


def test_calibration_disabled_is_bit_identical():
    """关掉校准 ⇒ 位移不改变任何数值（fail-open 的等价性保证）。

    只验证算子层：enabled=false 时 calibrate_set 原样返回，且不产生副作用。
    """
    import numpy as np

    from src.core.models import model_inference_calibration as calib

    p = {m: np.array([0.15, 0.13, 0.12, 0.11, 0.10, 0.09, 0.08, 0.08, 0.07, 0.07])
         for m in ("stacking", "hmm", "copula", "bsts", "mamba", "itransformer")}
    table = {"schema": "model_inference_strategy.v1", "enabled": False,
             "models": {"itransformer": {"strategy": "shrink", "param": 0.95}}}
    out, sig = calib.calibrate_set(p, table)
    assert sig == {}
    for m in p:
        assert out[m] is p[m] or np.array_equal(out[m], p[m])


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
