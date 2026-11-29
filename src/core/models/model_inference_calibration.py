# -*- coding: utf-8 -*-
"""逐模型推理策略校准层（per-model inference calibration）。

为什么需要它
    PL5 的 6 个基模型不是「谁更准」的竞争关系（开奖序列与 i.i.d. 不可区分／未拒绝，
    Top-8 覆盖 ≡ 0.80 是该工作假设下的推论，任何命中率选优在 H0 下拒绝率恒 = α）。
    它们真正可区分的维度是
    **校准**：谁的概率输出该原样用、谁该先做温度缩放 / 向均匀收缩 / 只保序。

    2026-10-24 审计（scripts/model_inference_strength_audit.py，360 条 / 68 期，
    walk-forward 34/34 期样本外，BH-FDR q=0.05）实测：
      · itransformer 原样输出 NLL 2.9002（均匀红线 2.3026），ECE 0.2651，
        mean_max_p 0.3040（应 0.10）⇒ **过度自信是全系统唯一显著的净损害源**；
        四条独立校准策略（temperature/shrink/rank_unif/blend_half）方向一致，
        ΔNLL −0.33 ~ −0.59，BH q = 0.0030 ⇒ 不是单次 α 假阳。
      · bsts / copula：as_is 即最优（NLL 2.3005 / 2.3023，均 ≤ 红线）
      · stacking / hmm / mamba：轻微过度自信（mean_max_p 0.107–0.136），
        温和收缩可改善但 **无 BH 显著证据** ⇒ 按「敌不动我不动」保持 as_is。

设计约束
    1. **默认关闭**（`config/model_inference_strategy.json: enabled=false`）。
       开启会改变融合分布的锐度（实测 ΣP(top8) 均值 0.8534 → 0.8111，最低 0.8055），
       这会触及复检里 ΣP 0.81–0.87 的展示判据 ⇒ 属「展示语义类改动」，
       须先定稿阈值再开（对应工程纪律 §8）。
    2. **fail-open**：任何异常/表缺失/策略名未知 ⇒ 原样返回该模型概率，
       绝不因为校准层把预测链打断。
    3. **可复现**：调用方须把实际生效的策略表写进落盘元数据
       （见 :func:`active_signature`），否则 raw_model_scores → fused_probs 的
       复现契约会断（O-104 的同类教训）。
    4. 纯函数、无 I/O 副作用（除 :func:`load_table` 读配置）。
"""
from __future__ import annotations

import json
import math
import os
from pathlib import Path
from typing import Any

import numpy as np

N_DIGITS = 10
_UNIFORM = np.full(N_DIGITS, 1.0 / N_DIGITS, dtype=float)

KNOWN_STRATEGIES = ("as_is", "temperature", "shrink", "rank_unif", "blend_half")

CONFIG_PATH = Path(__file__).resolve().parents[3] / "config" / "model_inference_strategy.json"

# 审计产出的推荐表（applied 由配置文件的 enabled + 每模型 enabled 双层决定）
AUDIT_TABLE: dict[str, dict[str, Any]] = {
    "itransformer": {"strategy": "shrink", "param": 0.95, "reason": "过度自信(BH q=0.0030)"},
    "bsts": {"strategy": "as_is", "param": None, "reason": "原生校准已最优"},
    "copula": {"strategy": "as_is", "param": None, "reason": "原生校准已最优"},
    "stacking": {"strategy": "as_is", "param": None, "reason": "无显著证据"},
    "hmm": {"strategy": "as_is", "param": None, "reason": "无显著证据"},
    "mamba": {"strategy": "as_is", "param": None, "reason": "无显著证据"},
}


def _norm(p: np.ndarray) -> np.ndarray:
    a = np.clip(np.asarray(p, dtype=float).ravel(), 1e-12, None)
    s = float(a.sum())
    return a / s if s > 0 else _UNIFORM.copy()


def apply_strategy(p: np.ndarray, strategy: str, param: float | None = None) -> np.ndarray:
    """对单个模型的 10 维概率施加一条推理策略（幂等、无副作用）。"""
    a = _norm(p)
    if strategy == "as_is" or not strategy:
        return a
    if strategy == "temperature":
        t = max(float(param if param is not None else 1.0), 1e-3)
        return _norm(np.power(a, 1.0 / t))
    if strategy in ("shrink", "blend_half"):
        lam = 0.5 if strategy == "blend_half" else float(param if param is not None else 0.0)
        lam = float(np.clip(lam, 0.0, 1.0))
        return _norm((1.0 - lam) * a + lam * _UNIFORM)
    if strategy == "rank_unif":
        order = np.argsort(-a)
        w = np.empty(N_DIGITS, dtype=float)
        for r, idx in enumerate(order):
            w[idx] = float(N_DIGITS - r)
        return _norm(w)
    return a  # 未知策略：一次性 fail-open（调用方应记 warning）


def is_enabled() -> bool:
    """总开关：配置 enabled 为真 **且** 环境变量未显式关闭。"""
    if os.environ.get("PL5_MODEL_CALIB", "").strip().lower() in ("0", "off", "false", "no"):
        return False
    tbl = load_table()
    return bool(tbl.get("enabled"))


_TABLE_CACHE: dict[str, Any] | None = None


def load_table(path: Path | None = None, *, use_cache: bool = True) -> dict[str, Any]:
    """读配置；文件缺失/损坏一律回退「全 as_is + enabled=false」（fail-open）。"""
    global _TABLE_CACHE
    if use_cache and _TABLE_CACHE is not None and path is None:
        return _TABLE_CACHE
    p = Path(path) if path is not None else CONFIG_PATH
    fallback = {"schema": "model_inference_strategy.v1", "enabled": False,
                "models": {k: {"strategy": "as_is", "param": None} for k in AUDIT_TABLE}}
    try:
        doc = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return fallback
    if not isinstance(doc, dict):
        return fallback
    models = doc.get("models")
    if not isinstance(models, dict):
        doc["models"] = fallback["models"]
    out = {"schema": doc.get("schema", "model_inference_strategy.v1"),
           "enabled": bool(doc.get("enabled", False)),
           "models": dict(doc.get("models") or {})}
    if path is None:
        _TABLE_CACHE = out
    return out


def active_signature(table: dict[str, Any] | None = None) -> dict[str, dict[str, Any]]:
    """返回**实际生效**的 {模型: {strategy, param}}（仅非 as_is 项）。

    调用方须把本返回值写进落盘元数据，保证 raw_model_scores → fused_probs 可复现。
    ⛔ 「生效」必须同时满足：config.enabled 为真 **且** env 未强制关闭
    （`PL5_MODEL_CALIB=0`）。否则审计侧会据本函数误判"校准已生效"，
    而实际推理路径因 `is_enabled()` 为假而完全跳过。
    """
    if os.environ.get("PL5_MODEL_CALIB", "").strip().lower() in ("0", "off", "false", "no"):
        return {}
    tbl = table if table is not None else load_table()
    if not tbl.get("enabled"):
        return {}
    sig: dict[str, dict[str, Any]] = {}
    for m, cfg in (tbl.get("models") or {}).items():
        if not isinstance(cfg, dict):
            continue
        s = str(cfg.get("strategy") or "as_is")
        if s == "as_is" or s not in KNOWN_STRATEGIES:
            continue
        if cfg.get("enabled") is False:
            continue
        sig[m] = {"strategy": s, "param": cfg.get("param")}
    return sig


def calibrate_set(probas: dict[str, np.ndarray],
                  table: dict[str, Any] | None = None) -> tuple[dict[str, np.ndarray], dict[str, dict[str, Any]]]:
    """批量校准 {模型: 10 维概率}。返回 (校准后字典, 生效签名)。

    任一模型校准失败 ⇒ 该模型保持原样（逐字段容错，禁止大 try 包全部字段）。
    """
    sig = active_signature(table)
    if not sig:
        return dict(probas), {}
    out = dict(probas)
    applied: dict[str, dict[str, Any]] = {}
    for m, cfg in sig.items():
        p = probas.get(m)
        if p is None:
            continue
        try:
            q = apply_strategy(p, cfg["strategy"], cfg.get("param"))
            if np.all(np.isfinite(q)) and abs(float(q.sum()) - 1.0) < 1e-6:
                out[m] = q
                applied[m] = cfg
        except Exception:  # 逐字段容错：单个模型校准失败不影响其余，也不抛给主链
            continue
    return out, applied


def nll_of(p: np.ndarray, digit: int) -> float:
    """便捷函数：单条 NLL（供测试与自检）。"""
    return -math.log(max(float(_norm(p)[int(digit)]), 1e-12))
