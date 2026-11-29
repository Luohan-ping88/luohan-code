"""PL5 模型侧纠偏层（B）—— 校准闭环：reliability 监控 + 温度校准 + 偏差补偿。

设计来源：2026-10-18「模型侧四环设计」B 部分。
定位：旁路批处理模块——由 scripts/run_calibration_loop.py 显式调用或人工触发，
**不自动接入 16 步生产日循环**；产出到 models/calibration_state.json 的均为
「建议与参数」，不直接改写生产权重（应用须走 optimization_gate 评审，见 C）。

边界声明（2026-10-19 中性化）：本模块纠的是「模型系统性概率偏差」（如 stacking
对万位 2/7 给 <0.04% 的极端倾斜）。数据侧漂移**不由本模块预设其不存在**——
漂移是否存在由 drift/horizon_drift/iid_breakout 监测链持续检验；若未来检出
可拒绝证据，数据侧纠偏属新决策点，另行立项。

数据源（实测 2026-10-18）：
- 预测：models/prediction_history.json —— 记录含 period / predictions.{pos}.fused_probs
  （完整 10 维）/ weights_used（6 模型权重）；滑窗命中比对逻辑同
  src/core/feedback_learning.py:152-165
- 开奖：data/processed/pl5_processed.csv —— 列 period,date,wan,qian,bai,shi,ge
"""
from __future__ import annotations

import argparse
import json
import os
import time
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from src.core.models.base_model import (
    N_DIGITS,
    POSITION_KEYS,
    TemperatureCalibrator,
    brier_full,
    ece_top1,
)

PROJECT_ROOT = Path(__file__).resolve().parents[3]  # .../src/core/calibration -> F:\PL5
PREDICTION_HISTORY_PATH = PROJECT_ROOT / "models" / "prediction_history.json"
PROCESSED_CSV_PATH = PROJECT_ROOT / "data" / "processed" / "pl5_processed.csv"
STATE_PATH = PROJECT_ROOT / "models" / "calibration_state.json"

#: 偏差判定阈值（i.i.d. 均匀期望 0.1/位）
BIAS_LOW_MEAN = 0.03     # 窗口内某位数字平均概率 < 0.03 → 极端排除嫌疑
BIAS_HIGH_MEAN = 0.30    # 窗口内某位数字平均概率 > 0.30 → 极端倾斜嫌疑
TILT_WEIGHT = 0.50       # 单模型平均权重 > 0.50 → 权重倾斜
#: 位置偏差补偿的经验频率收缩系数（k 越大越保守，60 期窗口下强收缩）
BIAS_SHRINK_K = 100.0


# ---------------------------------------------------------------- 数据加载


def load_prediction_history(path: Path = PREDICTION_HISTORY_PATH, window: int = 60) -> list[dict]:
    """读取最近 window 条预测记录（文件按时间追加，取尾部）。"""
    if not path.exists():
        raise FileNotFoundError(f"预测历史不存在: {path}")
    with path.open("r", encoding="utf-8") as fh:
        records = json.load(fh)
    if not isinstance(records, list):
        raise ValueError(f"预测历史格式异常（期望 list）: {type(records)}")
    return records[-int(window):]


def load_actuals(path: Path = PROCESSED_CSV_PATH) -> dict[str, tuple[int, ...]]:
    """period -> (wan,qian,bai,shi,ge) 整数元组。"""
    df = pd.read_csv(path, usecols=["period", *POSITION_KEYS], dtype={c: int for c in POSITION_KEYS})
    df["period"] = df["period"].astype(str)
    return {row.period: (row.wan, row.qian, row.bai, row.shi, row.ge) for row in df.itertuples()}


def build_pairs(
    records: list[dict], actuals: dict[str, tuple[int, ...]]
) -> tuple[np.ndarray, np.ndarray, list[str], int]:
    """对齐预测与开奖 → (proba (N,5,10), y_digits (N,5), periods, skipped)。

    只保留 5 位置 fused_probs 完整且开奖已知的记录；缺一口径即跳过并计数。
    """
    probas: list[list[list[float]]] = []
    ys: list[list[int]] = []
    periods: list[str] = []
    skipped = 0
    for rec in records:
        period = str(rec.get("period", ""))
        preds = rec.get("predictions") or {}
        actual = actuals.get(period)
        if actual is None:
            skipped += 1
            continue
        row_p: list[list[float]] = []
        ok = True
        for pos in POSITION_KEYS:
            fused = (preds.get(pos) or {}).get("fused_probs")
            if not isinstance(fused, list) or len(fused) != N_DIGITS:
                ok = False
                break
            row_p.append([float(v) for v in fused])
        if not ok:
            skipped += 1
            continue
        probas.append(row_p)
        ys.append([int(d) for d in actual])
        periods.append(period)
    proba = np.asarray(probas, dtype=float)
    y = np.asarray(ys, dtype=int)
    return proba, y, periods, skipped


# ---------------------------------------------------------------- 诊断


def position_mean_probs(proba: np.ndarray) -> np.ndarray:
    """窗口内逐位置逐数字平均概率 (5,10)。i.i.d. 期望 0.1。"""
    return proba.mean(axis=0)


def detect_position_bias(proba: np.ndarray) -> dict[str, list[int]]:
    """逐位置检测持续性极端偏差（极端排除 / 极端倾斜）。"""
    mean_p = position_mean_probs(proba)
    flags: dict[str, list[int]] = {}
    for pi, pos in enumerate(POSITION_KEYS):
        digits = []
        for d in range(N_DIGITS):
            if mean_p[pi, d] < BIAS_LOW_MEAN or mean_p[pi, d] > BIAS_HIGH_MEAN:
                digits.append(d)
        if digits:
            flags[pos] = digits
    return flags


def bias_compensation_vector(proba: np.ndarray) -> dict[str, list[float]]:
    """逐位置偏差补偿向量（强收缩经验频率 / 均匀期望）。

    corr_d = 1 + λ·(emp_d/0.1 − 1)，λ = N/(N+k)，k=BIAS_SHRINK_K。
    60 期窗口下 λ≈0.375，纯噪声经验频率只会轻微扰动补偿量——不会把
    伯努利噪声当信号放大（诚实原则）。
    """
    n = proba.shape[0]
    lam = n / (n + BIAS_SHRINK_K)
    mean_p = position_mean_probs(proba)
    out: dict[str, list[float]] = {}
    for pi, pos in enumerate(POSITION_KEYS):
        emp = np.clip(mean_p[pi], 1e-6, 1.0)
        corr = 1.0 + lam * (emp / 0.1 - 1.0)
        out[pos] = [round(float(c), 6) for c in corr]
    return out


def weight_diagnostics(records: list[dict]) -> dict[str, Any]:
    """窗口内 6 模型权重诊断：均值、熵、倾斜模型。"""
    acc = {k: [] for k in (
        "stacking", "hmm", "copula", "bsts", "mamba", "itransformer")}
    for rec in records:
        for pos_key, pred in (rec.get("predictions") or {}).items():
            wu = (pred or {}).get("weights_used") or {}
            for k in acc:
                if k in wu:
                    acc[k].append(float(wu[k]))
    mean_w = {k: (float(np.mean(v)) if v else 0.0) for k, v in acc.items()}
    total = sum(mean_w.values())
    if total > 0:
        norm = {k: v / total for k, v in mean_w.items()}
    else:
        norm = mean_w
    w = np.array([norm.get(k, 0.0) for k in acc], dtype=float)
    entropy = float(-(w[w > 0] * np.log(w[w > 0])).sum() / np.log(len(acc))) if (w > 0).any() else 0.0
    tilt_model = max(norm, key=norm.get) if norm else None
    return {
        "mean_weights": {k: round(v, 6) for k, v in norm.items()},
        "weight_entropy": round(entropy, 6),
        "tilt_model": tilt_model,
        "tilt_weight": round(float(norm.get(tilt_model, 0.0)), 6),
        "tilt_flag": bool(norm.get(tilt_model, 0.0) > TILT_WEIGHT),
    }


def reliability_top1(proba: np.ndarray, y: np.ndarray, n_bins: int = 10) -> list[dict[str, float]]:
    """top-1 reliability 曲线（全位置合并）：置信分箱 → 经验命中率。"""
    conf = proba.max(axis=2).ravel()
    hit = (proba.argmax(axis=2) == y).astype(float).ravel()
    edges = np.linspace(0.0, 1.0, n_bins + 1)
    idx = np.clip(np.digitize(conf, edges) - 1, 0, n_bins - 1)
    curve = []
    for b in range(n_bins):
        m = idx == b
        if m.any():
            curve.append({
                "bin_low": round(float(edges[b]), 3),
                "bin_high": round(float(edges[b + 1]), 3),
                "n": int(m.sum()),
                "mean_conf": round(float(conf[m].mean()), 4),
                "emp_hit": round(float(hit[m].mean()), 4),
            })
    return curve


# ---------------------------------------------------------------- 主流程


def run(
    window: int = 60,
    dry_run: bool = False,
    history_path: Path = PREDICTION_HISTORY_PATH,
    actuals_path: Path = PROCESSED_CSV_PATH,
    state_path: Path = STATE_PATH,
) -> dict[str, Any]:
    """执行一次纠偏闭环体检：诊断 → 温度拟合 → 补偿向量 → 落盘 state。

    dry_run=True 时只返回结果、不写任何文件（零风险体检）。
    """
    records = load_prediction_history(history_path, window)
    actuals = load_actuals(actuals_path)
    proba, y, periods, skipped = build_pairs(records, actuals)
    if proba.shape[0] < 30:
        raise RuntimeError(
            f"可用对齐样本仅 {proba.shape[0]} 期（<30），滑窗统计不具校准效力，拒绝产出"
        )

    # 温度拟合（NLL 目标）
    calib = TemperatureCalibrator().fit(proba, y)
    proba_cal = calib.apply(proba)
    bias_flags_all = detect_position_bias(proba)

    per_position: dict[str, Any] = {}
    for pi, pos in enumerate(POSITION_KEYS):
        per_position[pos] = {
            "ece_before": round(ece_top1(proba[:, pi:pi + 1, :], y[:, pi:pi + 1]), 6),
            "ece_after": round(ece_top1(proba_cal[:, pi:pi + 1, :], y[:, pi:pi + 1]), 6),
            "brier_before": round(brier_full(proba[:, pi:pi + 1, :], y[:, pi:pi + 1]), 6),
            "brier_after": round(brier_full(proba_cal[:, pi:pi + 1, :], y[:, pi:pi + 1]), 6),
            "temperature": round(float(calib.temperatures[pi]), 6),
            "bias_flags": bias_flags_all.get(pos, []),
        }

    state: dict[str, Any] = {
        "schema": "calibration_state.v1",
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S+08:00"),
        "window_requested": int(window),
        "window_used": int(proba.shape[0]),
        "skipped_records": int(skipped),
        "period_range": [periods[0], periods[-1]] if periods else [],
        "per_position": per_position,
        "bias_compensation": bias_compensation_vector(proba),
        "ensemble": weight_diagnostics(records),
        "reliability_top1": reliability_top1(proba, y),
        "decisions": [],
        "applied": False,
    }

    # 决策建议（仅建议，不应用）
    for pos, d in per_position.items():
        if d["bias_flags"]:
            state["decisions"].append(
                f"{pos}: 数字 {d['bias_flags']} 窗口均值概率越界 → 位置偏差补偿向量已产出（见 bias_compensation）"
            )
        if d["ece_after"] < d["ece_before"] - 1e-4:
            state["decisions"].append(
                f"{pos}: 温度 T={d['temperature']} 使 ECE {d['ece_before']}→{d['ece_after']}，建议 EnsembleAdapter 采用"
            )
    ens = state["ensemble"]
    if ens["tilt_flag"]:
        state["decisions"].append(
            f"{ens['tilt_model']} 平均权重 {ens['tilt_weight']} > {TILT_WEIGHT} 且窗口倾斜 → 建议提交 optimization_gate 评审降权"
        )

    if not dry_run:
        tmp = state_path.with_suffix(".json.tmp")
        with tmp.open("w", encoding="utf-8") as fh:
            json.dump(state, fh, ensure_ascii=False, indent=2)
        os.replace(tmp, state_path)
    return state


def main() -> int:
    ap = argparse.ArgumentParser(description="PL5 纠偏闭环体检（旁路，不接生产调度）")
    ap.add_argument("--window", type=int, default=60, help="滑动窗口期数（默认60，<30拒绝）")
    ap.add_argument("--dry-run", action="store_true", help="只诊断不落盘")
    args = ap.parse_args()
    state = run(window=args.window, dry_run=args.dry_run)
    print(json.dumps({
        "window_used": state["window_used"],
        "period_range": state["period_range"],
        "per_position": {k: {kk: v[kk] for kk in ("temperature", "ece_before", "ece_after", "bias_flags")}
                          for k, v in state["per_position"].items()},
        "ensemble": {k: state["ensemble"][k] for k in ("weight_entropy", "tilt_model", "tilt_weight", "tilt_flag")},
        "decisions": state["decisions"],
        "written": (not args.dry_run),
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
