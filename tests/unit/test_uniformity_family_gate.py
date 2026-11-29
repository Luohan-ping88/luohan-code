# -*- coding: utf-8 -*-
"""C67 · 过程完整性闸门「全族系 α」语义锁（AST/结构化键，不锁字面量）。

根因：``uniformity_scan`` 内部只做族内 Bonferroni（α/5=0.01）；调用方对 5 个位置
各调一次 ⇒ 实际 25 次检验，族外 FWER≈22%，纯 i.i.d. 工作假设下周期性误报 WARN。
修复：调用方用 ``family_wise_drift`` 按 α/(5×5)=0.002 重查原始 p 值。

本测试证明修复是「收紧」而非「取消门禁」：
  1. p=0.00448（真实误报点）新口径不触发、旧族内口径会触发；
  2. p=0.001（真强漂移）新口径仍触发，不是恒假门禁；
  3. INFO_INSUFFICIENT / p=None 不触发；
  4. AST 断言生产调用方真的接入新门控、且不再消费单位置 ``drift_any``。
"""
from __future__ import annotations

import ast
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import pre_cycle_deep_audit as audit  # noqa: E402
from src.core.self_learn_health.metrics import ALPHA  # noqa: E402

SCALES = (50, 100, 200, 500, 1000)
N_POSITIONS = 5


def _scan_results(p_overrides=(), *, status="OK", default_p=0.5):
    """构造 5 位置 × 5 尺度的 uniformity_scan 结构化结果。

    Args:
        p_overrides: (position, scale, p) 三元组序列，覆盖指定单元格的 p。
        status: 尺度记录的 status（INFO_INSUFFICIENT 用于缺数场景）。
        default_p: 未覆盖单元格的 p；缺数场景传 None。

    Returns:
        list[dict]: 每个位置的扫描结果，drift_any 按「旧族内口径」填写，
        用于验证新门控不依赖该汇总标志。
    """
    def base_scale(p):
        return {
            "status": status,
            "chi2": 1.0,
            "p": p,
            "alpha_family": round(ALPHA / len(SCALES), 5),
            "drift": bool(p is not None and p < ALPHA / len(SCALES)),
        }

    scales = {str(w): base_scale(default_p) for w in SCALES}
    for pos, w, p in p_overrides:
        scales[str(w)] = base_scale(p)
    out = []
    for _ in range(N_POSITIONS):
        out.append({
            "status": "OK",
            "scales": {k: dict(v) for k, v in scales.items()},
            "drift_any": any(v["drift"] for v in scales.values()),
        })
    return out


def _all_p(scan_results):
    """抽取所有有效尺度 p（供旧口径复算）。"""
    return [rec["p"] for r in scan_results for rec in r["scales"].values()
            if isinstance(rec.get("p"), (int, float)) and not isinstance(rec["p"], bool)]


def test_real_residual_is_tightened_not_cancelled():
    """p=0.00448：新全族系口径 False，旧族内口径 True —— 证明确实收紧。"""
    results = _scan_results([(3, 1000, 0.00448)])
    assert results[3]["drift_any"] is True, "构造数据须真实复现旧口径的 watch 触发"

    gate = audit.family_wise_drift(results, alpha=ALPHA, n_scales=len(SCALES))
    assert gate["drift_any"] is False
    assert gate["alpha_family"] == pytest.approx(ALPHA / (N_POSITIONS * len(SCALES)))
    assert gate["n_tests"] == N_POSITIONS * len(SCALES)
    assert gate["hits"] == []

    # 旧族内口径 α/5=0.01 复算：同一 p 必须会触发（反例有牙齿，不是把告警删掉）
    old_alpha_within = ALPHA / len(SCALES)
    old_would_fire = any(p < old_alpha_within for p in _all_p(results))
    assert old_would_fire is True


def test_strong_drift_still_detected():
    """p=0.001 < α_fam=0.002：新口径仍必须触发，证明不是恒假门禁。"""
    results = _scan_results([(3, 1000, 0.001)])
    gate = audit.family_wise_drift(results, alpha=ALPHA, n_scales=len(SCALES))
    assert gate["drift_any"] is True
    assert gate["hits"], "触发时必须给出结构化命中项（供 detail 如实报告）"
    assert any(h["position"] == 3 and h["scale"] == "1000" and h["p"] == pytest.approx(0.001)
               for h in gate["hits"])


def test_insufficient_never_triggers():
    """INFO_INSUFFICIENT / p=None 一律跳过，即使数值低于门限也不得触发。"""
    insufficient = _scan_results([(3, 1000, 0.001)],
                                 status="INFO_INSUFFICIENT", default_p=None)
    gate = audit.family_wise_drift(insufficient, alpha=ALPHA, n_scales=len(SCALES))
    assert gate["drift_any"] is False and gate["hits"] == []

    none_p = _scan_results([(3, 1000, None)])
    gate2 = audit.family_wise_drift(none_p, alpha=ALPHA, n_scales=len(SCALES))
    assert gate2["drift_any"] is False and gate2["hits"] == []


def test_empty_results_fail_safe():
    """空扫描结果：不触发，门限退化为单位置口径，不得除零。"""
    gate = audit.family_wise_drift([], alpha=ALPHA, n_scales=len(SCALES))
    assert gate["drift_any"] is False
    assert gate["n_tests"] >= 1
    assert gate["alpha_family"] > 0


def test_production_caller_wired_to_family_gate_ast():
    """AST 语义锁：生产调用方接入全族系门控、且不再直接消费单位置 drift_any。"""
    tree = ast.parse((ROOT / "scripts" / "pre_cycle_deep_audit.py").read_text(encoding="utf-8"))
    top_defs = {n.name: n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
    assert "family_wise_drift" in top_defs, "纯函数须留在模块级，供单测直接调用"
    phase = top_defs["phase_process_integrity"]

    calls = [n for n in ast.walk(phase) if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)]
    gate_calls = [n for n in calls if n.func.id == "family_wise_drift"]
    assert gate_calls, "调用方必须接入 family_wise_drift"
    assert any(k.arg == "alpha" and isinstance(k.value, ast.Name) and k.value.id == "ALPHA"
               for k in gate_calls[0].keywords), "α 必须从 metrics.ALPHA 注入，不得硬编码"
    assert [n for n in calls if n.func.id == "uniformity_scan"], "不得绕过真实均匀性扫描"

    legacy = [
        n for n in ast.walk(phase)
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
        and n.func.attr == "get" and n.args
        and isinstance(n.args[0], ast.Constant) and n.args[0].value == "drift_any"
    ]
    assert not legacy, "调用方不得再直接采信单位置 drift_any（族外多重比较误报根因）"

    strings = {n.value for n in ast.walk(phase)
               if isinstance(n, ast.Constant) and isinstance(n.value, str)}
    assert {"WARN", "PASS"} <= strings, "WARN/PASS 状态分支不得被删除"
