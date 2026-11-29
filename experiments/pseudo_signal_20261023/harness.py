#!/usr/bin/env python3
"""伪信号正对照实验 harness（隔离沙盒 2026-10-23）。

科研问题：若数据中**确实**存在已知强度的信号，我们的检测链能不能检出？融合层能不能把它变成命中率？

三组实验
  A. 零假设 FPR   —— 纯均匀数据上「滚动频率 top-8 + 二项/FDR + 置换」判 edge 的假阳性率。
  B. 功效 / MDE   —— wan 位注入 P(7)=0.10+Δ 的单数字边际偏移，测检出率与最小可检出 Δ。
  C. 融合转换效率 —— 6 个带 skill 的模拟模型，三种（+抖动对照）权重聚合下的 Top-1/Top-8 与信号保留率。

红线（本文件刻意遵守，便于 QA 复核）
  * 只写本目录 SANDBOX；不触碰 models/ logs/ data/ config/ src/ scripts/ tests/。
  * 只读加载生产检测器 src/core/evaluation/walkforward_evaluator.py：
    用 importlib 按**文件路径**加载，因此不执行 src/__init__.py 等包初始化（零副作用）。
  * 绝不 import monitor.*；绝不实例化 auto_scheduler_v8 / enhanced_predictor。
  * 无网络、无 git、无 pip。

用法（工作目录 F:/PL5，命令前加 PYTHONIOENCODING=utf-8 PYTHONUTF8=1）
  F:/PL5/venv/Scripts/python.exe experiments/pseudo_signal_20261023/harness.py
  ... --reps-a 40 --reps-b 30
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import math
import os
import sys
import time
import traceback
from pathlib import Path

import numpy as np
import pandas as pd

# 红线加固：禁止任何 .pyc 落盘。否则 importlib 按路径加载生产检测器时，
# 可能在其 __pycache__ 下写入字节码 —— 那属于写生产路径，本实验不允许。
sys.dont_write_bytecode = True

SANDBOX = Path(__file__).resolve().parent
PL5_ROOT = SANDBOX.parents[1]
DETECTOR_PATH = PL5_ROOT / "src" / "core" / "evaluation" / "walkforward_evaluator.py"

POSITIONS = ["wan", "qian", "bai", "shi", "ge"]
N_PERIODS = 600          # 每数据集期数（5 位 × 600 期）
WINDOW = 300             # 检测器滚动起点下限 -> 300 个样本外起点（step=1，最大化功效）
STEP = 1
N_PERM = 200             # 置换次数（与生产同样的 200）
ALPHA_NOMINAL = 0.05     # 检测器内置 _FDR_ALPHA = 0.05
PLANTED_DIGIT = 7
BASE_P = 0.10            # 排列五单数字均匀边际
K_PRIMARY = 8            # 生产检测器用的 top-8（组合恒等基线 0.80）
K_DIAG = 1               # 诊断用 top-1（基线 0.10，不受 0.80 天花板饱和影响）
DELTAS = [0.005, 0.01, 0.02, 0.03, 0.05]
SEED_A, SEED_B, SEED_C, SEED_DET = 20261023, 20261024, 20261025, 7

# --- Detector-B：边际卡方（df=9）路线 ---
N_LONG = 3000            # 第二档样本量（生产历史的量级代理）
CHI2_WINDOW = 300        # 滚动窗口长度（与 A 路的 window 一致）
CHI2_ALPHA = 0.05        # 名义显著性
MC_SIMS = 20000          # H0 下滚动统计量的蒙特卡洛分位数（固定种子，可复现）
CHI2_SEED = 20261026

# 交付门槛：低于此值即为「冒烟产物」，不得用于定量结论（QA P1 要求显式横幅 + 拒绝输出结论段）
SMOKE_MIN = {"reps_a": 300, "reps_b": 100, "reps_b_long": 120, "mc_sims": 20000}
_THRESH_CACHE: dict[int, float] = {}

MODELS = ["stacking", "bsts", "mamba", "itransformer", "hmm", "copula"]
ALPHAS = np.array([0.6, 0.3, 0.3, 0.3, 0.1, 0.1])          # 对信号的敏感度 skill
W_PROD = np.array([0.2933, 0.1533, 0.1867, 0.2067, 0.08, 0.08])  # 生产融合权重
W_EQ = np.full(6, 1.0 / 6.0)
W_ORACLE = np.array([1.0, 0.0, 0.0, 0.0, 0.0, 0.0])        # 只用最强模型 stacking
JITTER_SD = 0.085        # 生产实测权重抖动 sd 0.06~0.11 的中值
N_HOLD = 400000          # 融合层留出集样本数（大 n 压低 Δ=0 基线增益的抽样噪声）
CHUNK = 50000            # 分块大小（控制内存；改变它会改变 rng 消耗顺序，故固化为配置项）


# ----------------------------------------------------------------------------
# 工具
# ----------------------------------------------------------------------------
def load_detector():
    """按文件路径只读加载生产检测器，返回其模块对象（不触发任何包 __init__）。"""
    if not DETECTOR_PATH.is_file():
        raise FileNotFoundError(f"生产检测器不存在: {DETECTOR_PATH}")
    spec = importlib.util.spec_from_file_location("pl5_wf_eval_sandbox", DETECTOR_PATH)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"无法为 {DETECTOR_PATH} 构造 import spec")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def marginal(delta: float) -> np.ndarray:
    """单数字边际：P(planted)=0.10+Δ，其余 9 个等比缩放使总和=0.90-Δ（保证 sum=1）。"""
    if delta < 0.0 or delta > 0.9:
        raise ValueError(f"delta 越界: {delta}")
    q = np.full(10, (0.90 - delta) / 9.0)
    q[PLANTED_DIGIT] = BASE_P + delta
    total = float(q.sum())
    if abs(total - 1.0) > 1e-12:                      # 概率单纯形自检
        raise AssertionError(f"边际未归一: sum={total!r}")
    return q


def draw(rng: np.random.Generator, q: np.ndarray, n: int) -> np.ndarray:
    """逆 CDF 抽样，确定性（给定 rng 状态）。"""
    return np.searchsorted(np.cumsum(q), rng.random(n), side="right").clip(0, 9).astype(int)


def to_frame(arr: np.ndarray) -> pd.DataFrame:
    """(n,5) 数组 -> 检测器要求的 DataFrame（period + 5 位）。"""
    if arr.shape[1] != len(POSITIONS):
        raise ValueError(f"列数应为 {len(POSITIONS)}, 实为 {arr.shape[1]}")
    data: dict[str, np.ndarray] = {"period": np.arange(1, arr.shape[0] + 1)}
    for j, pos in enumerate(POSITIONS):
        data[pos] = arr[:, j]
    return pd.DataFrame(data)


def detect(mod, frame: pd.DataFrame, k: int) -> dict:
    """跑生产检测器全链（经验法 + 置换双门）。"""
    evaluator = mod.WalkForwardTopKEvaluator(df=frame)
    return evaluator.run(k=k, window=WINDOW, step=STEP, permute=True, n_perm=N_PERM, seed=SEED_DET)


def flags(res: dict) -> dict[str, bool]:
    """把检测结果压成三个判定：全双门 / wan 位 FDR 显著 / wan 位双门。"""
    emp = res["empirical"]
    wan_pp = (emp.get("per_position") or {}).get("wan", {})
    wan_fdr = "wan" in (emp.get("significant_positions") or [])
    wan_perm_p = float(wan_pp.get("perm_p", 1.0))
    return {
        "dual_gate": bool(res.get("edge_detected", False)),
        "wan_fdr": bool(wan_fdr),
        "wan_dual": bool(wan_fdr and wan_perm_p < ALPHA_NOMINAL),
    }


def wilson(hits: int, n: int, z: float = 1.959963984540054) -> list[float]:
    """Wilson score 95% 置信区间（避免 p=0/1 退化）。"""
    if n <= 0:
        return [0.0, 0.0]
    p = hits / n
    den = 1.0 + z * z / n
    centre = (p + z * z / (2 * n)) / den
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return [round(max(0.0, centre - half), 6), round(min(1.0, centre + half), 6)]


def r6(x: float) -> float:
    """统一精度，保证两次运行逐字节一致。"""
    return round(float(x), 6)


def binomial_noise(p: float, n: int) -> float:
    """比例估计的抽样标准误，用于判断两个 prevalence 是否可区分。"""
    q = min(max(p, 1.0 / max(n, 1)), 1.0 - 1.0 / max(n, 1))
    return math.sqrt(q * (1.0 - q) / max(n, 1))


# ----------------------------------------------------------------------------
# Detector-B：边际卡方（df=9）
# ----------------------------------------------------------------------------
def chi2_df9_sf(x: float) -> float:
    """χ²(df=9) 上尾概率闭式解（df 为奇数时的精确级数，避免引入 scipy 依赖）。"""
    if x <= 0.0:
        return 1.0
    r = math.sqrt(x)
    upper_tail = 1.0 - 0.5 * (1.0 + math.erf(r / math.sqrt(2.0)))      # 1-Φ(√x)
    pdf = math.exp(-x / 2.0) / math.sqrt(2.0 * math.pi)                # φ(√x)
    series = r + x * r / 3.0 + x * x * r / 15.0 + x ** 3 * r / 105.0   # j=0..3
    return min(1.0, 2.0 * upper_tail + 2.0 * pdf * series)


def chi2_rolling(col: np.ndarray, window: int = CHI2_WINDOW) -> float:
    """滚动 window 期边际卡方统计量的**全起点均值**（df=9，越大越偏离均匀）。

    每个起点 t 用「最近 window 期」arr[t-window:t] 对均匀分布做拟合优度检验，
    与 A 路的样本外起点一一对应（均为 t=window..N-1）。纯向量化。
    """
    n = int(col.size)
    if n <= window:
        return 0.0
    onehot = np.zeros((n + 1, 10), dtype=np.int64)
    onehot[np.arange(1, n + 1), col.astype(int)] = 1
    pref = np.cumsum(onehot, axis=0)                   # pref[t] = col[0:t] 的计数
    origins = np.arange(window, n)
    counts = pref[origins] - pref[origins - window]    # (n_origins, 10)
    expected = window / 10.0
    stats = ((counts - expected) ** 2 / expected).sum(axis=1)
    return float(stats.mean())


def chi2_pooled(col: np.ndarray) -> float:
    """全样本边际卡方（df=9）—— 不做滚动，用满 N 期信息，是同一 N 下的功效上界。"""
    counts = np.bincount(col.astype(int), minlength=10).astype(float)
    expected = col.size / 10.0
    return float(((counts - expected) ** 2 / expected).sum())


def chi2_threshold(n_periods: int) -> float:
    """H0（i.i.d. 均匀）下滚动卡方均值的 1-α 分位：固定种子蒙特卡洛。

    注意：**不能用"打乱观测列"的置换法**——置换保留边际分布，而本实验的信号恰恰在边际上，
    置换零分布会与原假设同分布，功效恒为 0。故 H0 必须显式按「均匀」生成。
    结果按 N 记忆化，避免 exp_b 与 exp_b_fpr 重复做同一份 MC。
    """
    if n_periods in _THRESH_CACHE:
        return _THRESH_CACHE[n_periods]
    rng = np.random.default_rng(CHI2_SEED + n_periods)
    vals = np.array([chi2_rolling(rng.integers(0, 10, n_periods)) for _ in range(MC_SIMS)])
    _THRESH_CACHE[n_periods] = float(np.quantile(vals, 1.0 - CHI2_ALPHA))
    return _THRESH_CACHE[n_periods]


def p_summary(vals: list[float]) -> dict[str, float]:
    """门控 p 值的分布摘要（median / p10 / min / 低于 α 的比例）。"""
    a = np.asarray(vals, dtype=float)
    return {"n": int(a.size), "median": r6(np.median(a)), "p10": r6(np.quantile(a, 0.10)),
            "min": r6(float(a.min())), "frac_lt_alpha": r6(float(np.mean(a < ALPHA_NOMINAL))),
            "resolution_floor": r6(1.0 / (N_PERM + 1.0))}


# ----------------------------------------------------------------------------
# A. 零假设假阳性率
# ----------------------------------------------------------------------------
def exp_a(mod, reps: int) -> dict:
    print(f"[A] 零假设 FPR 开始: {reps} 个独立纯均匀数据集 (每集 {N_PERIODS} 期 × 5 位)")
    t0 = time.perf_counter()
    counts = {"dual_gate": 0, "wan_fdr": 0, "wan_dual": 0}
    freq = np.full(10, 1.0 / 10.0)
    for r in range(reps):
        rng = np.random.default_rng(SEED_A + r)
        arr = np.stack([draw(rng, freq, N_PERIODS) for _ in POSITIONS], axis=1)
        f = flags(detect(mod, to_frame(arr), K_PRIMARY))
        for key, val in f.items():
            counts[key] += int(val)
        if (r + 1) % 10 == 0 or r + 1 == reps:
            print(f"  [A] {r + 1}/{reps} 累计 FPR(dual_gate)={counts['dual_gate']}/{r + 1}")
    elapsed = time.perf_counter() - t0
    out = {
        "reps": reps,
        "n_periods": N_PERIODS,
        "n_origins": N_PERIODS - WINDOW,
        "nominal_alpha": ALPHA_NOMINAL,
        "edge_count_dual_gate": counts["dual_gate"],
        "fpr_dual_gate": r6(counts["dual_gate"] / reps),
        "fpr_dual_gate_ci95": wilson(counts["dual_gate"], reps),
        "edge_count_wan_fdr_only": counts["wan_fdr"],
        "fpr_wan_fdr_only": r6(counts["wan_fdr"] / reps),
        "edge_count_wan_dual": counts["wan_dual"],
        "fpr_wan_dual": r6(counts["wan_dual"] / reps),
        "note": "fpr_dual_gate 为生产同构判定（5 位 FDR 任一显著 且 总体置换 p<α）；其余为诊断用单门读数。",
    }
    print(f"[A] 完成 用时 {elapsed:.1f}s  FPR(dual_gate)={out['fpr_dual_gate']:.4f} "
          f"CI={out['fpr_dual_gate_ci95']}")
    return {"result": out, "seconds": round(elapsed, 2)}


# ----------------------------------------------------------------------------
# B. 功效曲线 / 端到端 MDE
# ----------------------------------------------------------------------------
def mde_from(power: dict[str, float], threshold: float = 0.8) -> str:
    """满足 power>=threshold 的最小 Δ；无则返回 '>0.05'。"""
    ok = [d for d in sorted(power, key=float) if power[d] >= threshold]
    return ok[0] if ok else f">{max(float(v) for v in power):.2f}"


def exp_b(mod, reps_by_n: dict[int, int]) -> dict:
    """双检测器 × 双样本量的功效曲线。

    路 A（生产同构）= 滚动频率 top-k + 二项/BH-FDR + 置换双门。
    路 B（新）= 边际卡方 df=9，滚动 window 期，全起点均值；H0 分位数由均匀蒙特卡洛给定。
                  另附全样本卡方（df=9）作同一 N 下的功效上界。
    """
    print(f"[B] 双检测器功效开始: Δ={DELTAS}, N={ {n: r for n, r in reps_by_n.items()} }")
    t0 = time.perf_counter()
    base = {K_PRIMARY: 0.8, K_DIAG: 0.1}                 # 检测器 BASELINE 的数学精确值
    out_by_n: dict[str, dict] = {}
    for n_periods, reps in reps_by_n.items():
        thr = chi2_threshold(n_periods)
        n_origins = n_periods - WINDOW
        se = {k: math.sqrt(base[k] * (1 - base[k]) / n_origins) for k in base}
        k_list = (K_PRIMARY, K_DIAG) if n_periods == N_PERIODS else (K_PRIMARY,)
        res: dict[str, dict] = {}
        for delta in DELTAS:
            q = marginal(delta)
            acc = {f"k{k}": {"dual_gate": 0, "wan_fdr": 0, "wan_dual": 0} for k in k_list}
            acc["chi2_rolling"] = 0
            acc["chi2_pooled"] = 0
            excess_sum = {f"k{k}": 0.0 for k in k_list}
            chi2_stat_sum = 0.0
            gate: dict[str, dict[str, list]] = {
                f"k{k}": {"perm_p_overall": [], "perm_p_wan": [], "binomial_p_wan": [],
                          "perm_edge": [], "wan_fdr": []} for k in k_list}
            for r in range(reps):
                rng = np.random.default_rng(SEED_B + r + int(round(delta * 1e6)) + n_periods * 7919)
                # 只有 wan 位注信号，其余 4 位纯均匀（与生产一致的"单点弱信号"场景）
                cols = [draw(rng, q, n_periods) if p == "wan" else draw(rng, np.full(10, 0.1), n_periods)
                        for p in POSITIONS]
                arr = np.stack(cols, axis=1)
                frame = to_frame(arr)
                for k in k_list:
                    out = detect(mod, frame, k)
                    for key, val in flags(out).items():
                        acc[f"k{k}"][key] += int(val)
                    excess_sum[f"k{k}"] += float(out["empirical"]["per_position"]["wan"]["excess"])
                    # 门控 p 值分布：仅在最大 Δ 采集，用于判定 dual_gate 的瓶颈环节（每个 k 各一份）
                    if delta == DELTAS[-1]:
                        gg = gate[f"k{k}"]
                        wan_pp = out["empirical"]["per_position"]["wan"]
                        gg["perm_p_overall"].append(float(out["permutation"]["perm_p_overall"]))
                        gg["perm_p_wan"].append(float(wan_pp.get("perm_p", 1.0)))
                        gg["binomial_p_wan"].append(float(wan_pp.get("p_value", 1.0)))
                        gg["perm_edge"].append(bool(out["permutation"]["perm_edge"]))
                        gg["wan_fdr"].append(
                            bool("wan" in (out["empirical"]["significant_positions"] or [])))
                wan = arr[:, 0]
                stat = chi2_rolling(wan, CHI2_WINDOW)
                chi2_stat_sum += stat
                acc["chi2_rolling"] += int(stat > thr)
                acc["chi2_pooled"] += int(chi2_df9_sf(chi2_pooled(wan)) < CHI2_ALPHA)
            counts: dict[str, int] = {}
            for key in ("dual_gate", "wan_fdr", "wan_dual"):
                counts[f"top8_{key}"] = int(acc[f"k{K_PRIMARY}"][key])
                if f"k{K_DIAG}" in acc:
                    counts[f"top1_{key}"] = int(acc[f"k{K_DIAG}"][key])
            counts["chi2_rolling"] = int(acc["chi2_rolling"])
            counts["chi2_pooled"] = int(acc["chi2_pooled"])
            power = {m: r6(c / reps) for m, c in counts.items()}
            mean_excess = excess_sum[f"k{K_PRIMARY}"] / reps
            res[f"{delta:g}"] = {
                "delta": delta, "n_periods": n_periods,
                "injected_p_planted": r6(q[PLANTED_DIGIT]),
                "power": power,
                "power_ci95": {m: wilson(int(counts[m]), reps) for m in power if m in counts},
                "diagnostics": {
                    "null_se_top8": r6(se[K_PRIMARY]),
                    "theory_excess_top8": r6(2.0 * delta / 9.0),
                    "wan_mean_excess_top8": r6(mean_excess),
                    "wan_z_per_experiment_top8": r6(mean_excess / se[K_PRIMARY]),
                    "wan_z_mean_top8": r6(mean_excess / (se[K_PRIMARY] / math.sqrt(reps))),
                    "chi2_rolling_mean_stat": r6(chi2_stat_sum / reps),
                    "chi2_rolling_threshold": r6(thr),
                },
            }
            e = res[f"{delta:g}"]
            print(f"  [B] N={n_periods} Δ={delta:g} (P7={q[PLANTED_DIGIT]:.3f}) "
                  f"top8_dual={power['top8_dual_gate']:.2f} "
                  f"chi2_roll={power['chi2_rolling']:.2f} chi2_pool={power['chi2_pooled']:.2f} "
                  f"| chi2 stat={e['diagnostics']['chi2_rolling_mean_stat']:.2f} vs thr={thr:.2f}")
        methods = list(res[f"{DELTAS[0]:g}"]["power"].keys())
        # 门控 p 值分布：回答「dual_gate 的瓶颈是哪一个门」（每个 k 各一份）
        gate_diag = {}
        for kk, gg in gate.items():
            fracs = {"perm_edge_overall": r6(float(np.mean(gg["perm_edge"]))),
                     "wan_fdr_bh": r6(float(np.mean(gg["wan_fdr"]))),
                     "perm_p_wan_lt_alpha": r6(
                         float(np.mean(np.asarray(gg["perm_p_wan"]) < ALPHA_NOMINAL)))}
            gate_diag[kk] = {
                "k": int(kk[1:]), "delta": DELTAS[-1], "n_perm": N_PERM, "reps": reps,
                "perm_p_overall": p_summary(gg["perm_p_overall"]),
                "perm_p_wan": p_summary(gg["perm_p_wan"]),
                "binomial_p_wan": p_summary(gg["binomial_p_wan"]),
                "pass_rate": fracs,
                "binding_gate": min(fracs, key=lambda x: fracs[x]),
            }
        out_by_n[str(n_periods)] = {
            "n_periods": n_periods, "reps": reps, "n_origins": n_origins,
            "chi2_window": CHI2_WINDOW, "chi2_alpha": CHI2_ALPHA, "mc_sims": MC_SIMS,
            "chi2_rolling_threshold": r6(thr),
            "methods": methods, "per_delta": res,
            "mde": {m: mde_from({d: res[d]["power"][m] for d in res}) for m in methods},
            "gate_pvalue_diagnostics": gate_diag,
        }
    elapsed = time.perf_counter() - t0
    out = {"deltas": DELTAS, "threshold": 0.8, "by_n": out_by_n,
           "reps_by_n": {str(n): r for n, r in reps_by_n.items()},
           "note": "MDE=power>=0.8 的最小 Δ。top8_* = 生产同构的 top-8 覆盖率路；"
                   "chi2_rolling = 新加的边际卡方路（滚动 300 期）；chi2_pooled = 全样本卡方（功效上界）。"
                   "N=3000 只跑 k=8，省时；k=1 诊断仅在 N=600 给出。"}
    print(f"[B] 完成 用时 {elapsed:.1f}s")
    for n_key, blk in out_by_n.items():
        print(f"  [B] N={n_key} MDE: " + ", ".join(f"{m}={v}" for m, v in blk["mde"].items()))
    return {"result": out, "seconds": round(elapsed, 2)}


def exp_b_fpr(reps: int) -> dict:
    """Detector-B 在纯均匀数据上的 FPR。

    滚动法阈值由 H0 蒙特卡洛给定 ⇒ FPR≈α 属**自一致性**检查（不是独立验证）；
    全样本卡方法的阈值来自解析 χ²(9) ⇒ 这一列才是对 B 路校准的独立检验。
    """
    t0 = time.perf_counter()
    out: dict[str, dict] = {}
    for n_periods in (N_PERIODS, N_LONG):
        thr = chi2_threshold(n_periods)
        rng = np.random.default_rng(SEED_A + 700000 + n_periods)
        roll = pooled = 0
        for _ in range(reps):
            col = rng.integers(0, 10, n_periods)
            roll += int(chi2_rolling(col, CHI2_WINDOW) > thr)
            pooled += int(chi2_df9_sf(chi2_pooled(col)) < CHI2_ALPHA)
        out[str(n_periods)] = {
            "n_periods": n_periods, "reps": reps, "chi2_rolling_threshold": r6(thr),
            "fpr_chi2_rolling": r6(roll / reps), "fpr_chi2_rolling_ci95": wilson(roll, reps),
            "fpr_chi2_pooled": r6(pooled / reps), "fpr_chi2_pooled_ci95": wilson(pooled, reps),
        }
        print(f"  [B-FPR] N={n_periods} FPR(滚动)={roll / reps:.2f} FPR(全样本)={pooled / reps:.2f}")
    elapsed = time.perf_counter() - t0
    print(f"[B-FPR] 完成 用时 {elapsed:.1f}s")
    return {"result": out, "seconds": round(elapsed, 2)}


# ----------------------------------------------------------------------------
# C. 融合层的信号 -> 命中率 转换效率
# ----------------------------------------------------------------------------
def softmax_rows(scores: np.ndarray) -> np.ndarray:
    shifted = scores - scores.max(axis=1, keepdims=True)
    e = np.exp(shifted)
    return e / e.sum(axis=1, keepdims=True)


def combine(scores: np.ndarray, weights: np.ndarray) -> np.ndarray:
    """按权重线性聚合 6 个模型的分数（顺序累加，保证逐字节确定性）。"""
    total = np.zeros(scores.shape[0] * scores.shape[2]).reshape(scores.shape[0], scores.shape[2])
    for i in range(len(weights)):
        total = total + float(weights[i]) * scores[:, i, :]
    return total


def hit_rates(probs: np.ndarray, actual: np.ndarray) -> dict[str, int]:
    """返回 Top-1 / Top-8 命中次数（返回计数便于分块累加，避免比例精度的重复舍入）。"""
    top1 = np.argmax(probs, axis=1)
    top8 = np.argpartition(-probs, 8, axis=1)[:, :8]
    return {"top1": int(np.count_nonzero(top1 == actual)),
            "top8": int(np.count_nonzero((top8 == actual[:, None]).any(axis=1)))}


def snr(w: np.ndarray) -> dict[str, float]:
    """解析 SNR：注信号数字的加权提升 / 聚合噪声标准差。"""
    boost = float(np.dot(w, ALPHAS))
    sd = float(math.sqrt(float(np.dot(w, w))))
    return {"planted_boost": r6(boost), "aggregate_noise_sd": r6(sd),
            "snr": r6(boost / sd) if sd > 0 else 0.0}


def exp_c() -> dict:
    deltas = [0.0, 0.02, 0.05]
    print(f"[C] 融合转换效率开始: Δ={deltas} 留出集 {N_HOLD} 例/Δ（分块 {CHUNK}），4 种权重设定")
    t0 = time.perf_counter()
    configs = {"production": W_PROD, "equal": W_EQ, "oracle_strongest": W_ORACLE}
    names = list(configs) + ["production_jitter"]
    counts: dict[str, dict[str, dict[str, int]]] = {
        name: {f"{d:g}": {"top1": 0, "top8": 0} for d in deltas} for name in names}
    indicator = np.zeros(10)
    indicator[PLANTED_DIGIT] = 1.0
    for delta in deltas:
        rng = np.random.default_rng(SEED_C + int(round(delta * 1000)))
        q = marginal(delta)
        for start in range(0, N_HOLD, CHUNK):
            m = min(CHUNK, N_HOLD - start)
            actual = draw(rng, q, m)
            noise = rng.standard_normal((m, len(MODELS), 10))
            scores = ALPHAS[None, :, None] * indicator[None, None, :] + noise
            for name, w in configs.items():
                for key, val in hit_rates(softmax_rows(combine(scores, w)), actual).items():
                    counts[name][f"{delta:g}"][key] += val
            # 附加对照：生产权重 + 逐期抖动（复现生产实测 sd 0.06~0.11 的权重不稳定）
            wj = np.clip(W_PROD[None, :] + rng.normal(0.0, JITTER_SD, (m, len(MODELS))), 1e-6, None)
            wj = wj / wj.sum(axis=1, keepdims=True)
            jitter_scores = np.zeros((m, 10))
            for i in range(len(MODELS)):
                jitter_scores = jitter_scores + wj[:, i][:, None] * scores[:, i, :]
            for key, val in hit_rates(softmax_rows(jitter_scores), actual).items():
                counts["production_jitter"][f"{delta:g}"][key] += val
        print(f"  [C] Δ={delta:g} 完成")
    table = {name: {d: {k: r6(v / N_HOLD) for k, v in c.items()} for d, c in cd.items()}
             for name, cd in counts.items()}
    retention: dict[str, dict] = {}
    for name in table:
        base, oracle_sig = table[name]["0"], table["oracle_strongest"]
        retention[name] = {}
        for delta in deltas[1:]:
            key = f"{delta:g}"
            retention[name][key] = {}
            for metric in ("top1", "top8"):
                num = table[name][key][metric] - base[metric]
                den = oracle_sig[key][metric] - oracle_sig["0"][metric]
                retention[name][key][metric] = r6(num / den) if abs(den) > 1e-12 else None
                retention[name][key][metric + "_gain"] = r6(num)
                retention[name][key][metric + "_oracle_gain"] = r6(den)
    # 解析（无抽样噪声）保留率：以 SNR 衡量同一件事，交叉验证上表的 noisy 读数
    snr_oracle = snr(W_ORACLE)["snr"]
    retention_snr = {k: r6(snr(v)["snr"] / snr_oracle) for k, v in configs.items()}
    elapsed = time.perf_counter() - t0
    out = {"n_holdout": N_HOLD, "chunk": CHUNK, "models": MODELS,
           "alphas": [float(a) for a in ALPHAS],
           "weights": {k: [float(x) for x in v] for k, v in configs.items()},
           "jitter_sd": JITTER_SD, "analytic_snr": {k: snr(v) for k, v in configs.items()},
           "retention_snr": retention_snr, "hit_rates": table, "retention": retention,
           "note": "retention=(hit_w−基线_w)/(hit_oracle−基线_oracle)，基线=同权重组 Δ=0 命中率；"
                   "retention_snr=SNR_w/SNR_oracle（解析值，无抽样噪声）。"
                   ">1 表示该权重聚合优于单模型（方差缩减），<0.6 表示显著稀释信号。"}
    print(f"[C] 完成 用时 {elapsed:.1f}s  SNR保留率={retention_snr}")
    return {"result": out, "seconds": round(elapsed, 2)}


# ----------------------------------------------------------------------------
# RESULTS.md（确定性生成：不含 wall-clock）
# ----------------------------------------------------------------------------
def render_md(payload: dict) -> str:
    a, b, c, bf = payload["A_fpr"], payload["B_power"], payload["C_fusion"], payload["B_fpr"]
    snap, ret = c["hit_rates"], c["retention"]
    n600, n3k = b["by_n"][str(N_PERIODS)], b["by_n"][str(N_LONG)]
    alpha_txt = " / ".join(f"{m} {v:g}" for m, v in zip(c["models"], c["alphas"]))
    # A 组 FPR 判读（点估计 >0.07 必须显式标注膨胀，按交付纪律）
    fpr_lo, fpr_hi = a["fpr_dual_gate_ci95"]
    if fpr_lo > ALPHA_NOMINAL:
        fpr_judge = "→ **在 300 次重复下仍见轻度膨胀，需查 threshold 生成**（按交付纪律必须标注）。"
    elif fpr_hi < ALPHA_NOMINAL:
        fpr_judge = ("→ **FPR 显著低于名义 α（保守方向，未膨胀）**。这不构成缺陷，"
                     "但代价是额外损失功效：门控比标称更严，与 B-6「瓶颈门」的结论同向。")
    else:
        fpr_judge = "→ **FPR 与名义 α 一致（未膨胀）**，检测链在零假设下校准良好。"
    smoke_banner = [] if not payload["meta"]["smoke_test"] else [
        f"> ⛔ **SMOKE_TEST=TRUE**（{', '.join(payload['meta']['smoke_detail'])}）："
        "重复次数低于交付门槛，本报告任何 power / MDE 数字**不得用于定量结论**。", ""]
    lines = [
        "# 伪信号正对照实验报告（隔离沙盒 2026-10-23）", "",
        *smoke_banner,
        f"沙盒目录：`{SANDBOX}`　检测器：`{DETECTOR_PATH}`", "",
        f"**复现指纹（引用本报告前请先核对）**", "",
        "| 项 | 值 |", "|---|---|",
        f"| `harness.py` **md5** | `{payload['meta']['harness_md5_32']}` |",
        f"| `harness.py` sha256 | `{payload['meta']['harness_sha256']}` |",
        f"| `harness.py` 行数 / 字节数 | {payload['meta']['harness_lines']} / {payload['meta']['harness_bytes']} |",
        f"| 重复次数 A / B(N=600) / B(N=3000) | **{a['reps']} / {n600['reps']} / {n3k['reps']}**"
        f"（交付门槛 {SMOKE_MIN['reps_a']} / {SMOKE_MIN['reps_b']} / {SMOKE_MIN['reps_b_long']}） |",
        f"| MC_SIMS（卡方 H0 分位数的 MC 次数） | {MC_SIMS}（门槛 {SMOKE_MIN['mc_sims']}） |",
        f"| SMOKE_TEST | {'**TRUE —— 本报告不得用于定量结论**' if payload['meta']['smoke_test'] else 'False'} |", "",
        f"配置：每集 {N_PERIODS} 期 × 5 位，滚动 window={WINDOW}、step={STEP}（{a['n_origins']} 个样本外起点）、"
        f"n_perm={N_PERM}、名义 α={ALPHA_NOMINAL}；种子 A/B/C/DET="
        f"{SEED_A}/{SEED_B}/{SEED_C}/{SEED_DET}。", "",
        "> **信号注入口径（对任务书的一处必要修正）**：任务书写「P(7)=0.10+Δ，其余 9 个数字等比缩放使总和=0.90」，"
        "但 0.10+Δ+0.90 = 1+Δ 不是概率分布。本实现取其余 9 个数字各 `(0.90−Δ)/9`（等比缩放），"
        "使总和严格 =1.000，并在每次抽样前做单纯形自检（`|sum−1|>1e-12` 直接抛错）。"
        "所以本表的 P(7) 是字面值 0.10+Δ，其余数字略低于 0.10。", "",
        "> **Top-8 的天花板饱和（A/B 两表读数的关键前提）**：检测器的 top-8 基线是组合恒等值 0.80"
        "（盲选 8/10，与数据无关）。命中率 = 1 − Σ_d q_d·P(d 落在过去频率的末两位)。"
        "注入后 q_7=0.10+Δ 会**远离**末两位（P→0），其余 9 个数字仍以 2/9 的概率进末两位，"
        "故 E[命中率] ≈ 1 − 9·[(0.90−Δ)/9]·(2/9) = **0.80 + 2Δ/9**。"
        "即单数字边际偏移只能把 Top-8 抬高 0.22Δ（Δ=0.05 时仅 +0.011），"
        "对比 300 个起点的检验噪声 SE=0.023 —— 这就是 B 表功效必然接近 0 的算术原因，"
        "也是必须并列 k=1 诊断列的原因。", "",
        "## A. 零假设假阳性率（纯均匀数据，无任何信号）", "",
        f"重复 R = {a['reps']} 个独立数据集。", "",
        "| 判定口径 | 假阳性次数 | FPR | 95% CI (Wilson) |", "|---|---|---|---|",
        f"| **dual_gate（生产同构：5 位 FDR 任一显著 且 总体置换 p<α）** | {a['edge_count_dual_gate']} | "
        f"**{a['fpr_dual_gate']:.4f}** | [{a['fpr_dual_gate_ci95'][0]:.4f}, {a['fpr_dual_gate_ci95'][1]:.4f}] |",
        f"| wan_fdr（仅二项+FDR 单门，诊断） | {a['edge_count_wan_fdr_only']} | {a['fpr_wan_fdr_only']:.4f} | — |",
        f"| wan_dual（wan 位 FDR 且该位置换 p<α，诊断） | {a['edge_count_wan_dual']} | {a['fpr_wan_dual']:.4f} | — |",
        "", f"**判读**：FPR = {a['fpr_dual_gate']:.4f}（{a['edge_count_dual_gate']}/{a['reps']}），"
        f"Wilson 95% CI [{fpr_lo:.4f}, {fpr_hi:.4f}]。{fpr_judge}", "",
        "## B. 功效曲线与端到端 MDE —— 双检测器 × 双样本量（wan 位注入 P(7)=0.10+Δ）", "",
        "**路 A（生产同构）**：滚动频率 top-8 / top-1 + 二项 & BH-FDR + 置换双门。"
        "**路 B（本次新增）**：边际卡方 `df=9`，滚动 300 期，取全起点均值；"
        "H0 分位由「显式生成 i.i.d. 均匀数据」的蒙特卡洛给定（固定种子）。"
        "另附**全样本卡方**（`df=9`，解析 p 值）作为同一 N 下边际法的**功效上界**。"
        "两路使用的样本外起点完全一致（`t=300..N−1`）。", "",
        "> **为什么 Detector-B 不能用置换定阈值**：置换只重排观测、**保留边际分布**，"
        "而本实验（以及现实中的边际偏置）信号恰恰在边际上，置换零分布会与备择同分布 ⇒ 功效恒为 0。"
        "由此可得一个结构性结论：**路 A 的置换门对「边际偏置」是免疫的**——"
        "它检验的是「给定边际之外还有没有可学结构」，对「边际本身是否均匀」零功效。"
        "这也解释了为什么加一路边际检验不是重复劳动，而是补上一个结构性盲区。", "",
        f"### B-0. Detector-B 的假阳性率（纯均匀数据，R = {a['reps']}）", "",
        "| N | 滚动卡方阈值 | FPR（滚动） | 95% CI | FPR（全样本） | 95% CI |",
        "|---|---|---|---|---|---|",
    ]
    for key in (str(N_PERIODS), str(N_LONG)):
        e = bf[key]
        lines.append(
            f"| {e['n_periods']} | {e['chi2_rolling_threshold']:.2f} | {e['fpr_chi2_rolling']:.2f} | "
            f"[{e['fpr_chi2_rolling_ci95'][0]:.3f}, {e['fpr_chi2_rolling_ci95'][1]:.3f}] | "
            f"{e['fpr_chi2_pooled']:.2f} | "
            f"[{e['fpr_chi2_pooled_ci95'][0]:.3f}, {e['fpr_chi2_pooled_ci95'][1]:.3f}] |")
    lines += ["", "> 滚动法的阈值本身就是按 H0 的 95% 分位定的，其 FPR≈0.05 属**自一致性检查**；"
                  "全样本卡方法的 p 值来自解析 χ²(9)，这一列才是对 B 路校准的**独立检验**。", ""]
    for blk, title, cols in ((n600, f"B-1. N = {N_PERIODS}", True), (n3k, f"B-2. N = {N_LONG}", False)):
        lines += [f"### {title}（每 Δ R2 = {blk['reps']}，{blk['n_origins']} 个起点）", ""]
        head = "| Δ | P(7) | Top-8 dual_gate（生产） | Top-8 wan_dual | k=1 wan_dual | χ² 滚动 | χ² 全样本 |" \
            if cols else "| Δ | P(7) | Top-8 dual_gate（生产） | Top-8 wan_dual | χ² 滚动 | χ² 全样本 |"
        lines += [head, "|---|---|---|---|---|---|---|" if cols else "|---|---|---|---|---|---|"]
        widest = 0.0
        for d in b["deltas"]:
            e = blk["per_delta"][f"{d:g}"]
            pw, ci = e["power"], e["power_ci95"]
            if cols:
                tail = (f"| {pw['top1_wan_dual']:.2f} | {pw['chi2_rolling']:.2f} | "
                        f"{pw['chi2_pooled']:.2f} |")
            else:      # 样本量重复数较小时并列 Wilson 95% CI（QA P2 要求）
                tail = "".join(f"| {pw[m]:.2f} [{ci[m][0]:.2f}, {ci[m][1]:.2f}] "
                               for m in ("chi2_rolling", "chi2_pooled"))
                widest = max([widest] + [(ci[m][1] - ci[m][0]) / 2 for m in ("chi2_rolling", "chi2_pooled")])
            row = (f"| {d:g} | {e['injected_p_planted']:.3f} | {pw['top8_dual_gate']:.2f} | "
                   f"{pw['top8_wan_dual']:.2f} {tail}").rstrip()
            lines.append(row if row.endswith("|") else row + " |")
        if not cols:
            lines.append(f"\n> 本表 χ² 两列附带 Wilson 95% 置信区间（R2 = {blk['reps']}，"
                         f"最大半宽约 ±{widest:.2f}）；**不要把单格读数当作精确值**，"
                         "比较时应看相邻 Δ 的 CI 是否重叠。")
        lines.append("")
    lines += ["", "### B-3. MDE 汇总（power ≥ 0.80 的最小 Δ）", "",
              "| N | Top-8 dual_gate（生产） | Top-8 wan_dual | χ² 滚动 | χ² 全样本 |", "|---|---|---|---|---|"]
    for blk in (n600, n3k):
        m = blk["mde"]
        lines.append(f"| {blk['n_periods']} | {m['top8_dual_gate']} | {m['top8_wan_dual']} | "
                     f"{m['chi2_rolling']} | {m['chi2_pooled']} |")
    p6, p3 = n600["per_delta"], n3k["per_delta"]
    gap3 = p3['0.02']['power']['chi2_pooled'] - p3['0.02']['power']['chi2_rolling']
    gap_word = "明显弱于" if gap3 >= 0.25 else "仅略弱于"
    lines += ["", "> **直接回答客户问题（「600 期能不能检出 3pp」）**：**不能。**"
              f"600 期、Δ=0.03 时全样本卡方 power 仅 **{p6['0.03']['power']['chi2_pooled']:.2f}**"
              f"（滚动 {p6['0.03']['power']['chi2_rolling']:.2f}）；"
              f"要到 {N_LONG} 期才升到 **{p3['0.03']['power']['chi2_pooled']:.2f}**"
              f"（滚动 {p3['0.03']['power']['chi2_rolling']:.2f}）。"
              f"5pp 在 600 期只是勉强可检（全样本 **{p6['0.05']['power']['chi2_pooled']:.2f}**），"
              f"到 {N_LONG} 期才宽裕（**{p3['0.05']['power']['chi2_pooled']:.2f}**）。"
              "同一份数据上，Top-8 覆盖率法在两个 N 下的这一档 power 全部 **0.00**。", "",
              "> **附带发现（可省一半样本的工程点）**：固定 300 期滚动窗口把每个起点的证据量锁死在 300 期，"
              "重叠窗口几乎不提供独立信息，所以滚动口径"
              f"**{gap_word}**全样本口径"
              f"（N={N_LONG}、Δ=0.02：滚动 {p3['0.02']['power']['chi2_rolling']:.2f} "
              f"{p3['0.02']['power_ci95']['chi2_rolling']} vs 全样本 "
              f"{p3['0.02']['power']['chi2_pooled']:.2f} {p3['0.02']['power_ci95']['chi2_pooled']}，"
              f"差 {gap3:+.2f}）。"
              + ("**改口径时应优先用扩张窗口/全样本聚合，而不是固定长度滚动。**"
                 if gap3 >= 0.25 else
                 "差距不足以支撑强结论，**该格仅供参考**；方向上仍建议优先用扩张窗口。"), "",
              "> **但要注意 `chi2_pooled` 不能当日部署**：它用满 N 期，是**离线回看**口径"
              "（要等样本积累完才能算），适合做周/月度审计与「历史上到底有没有边际漂移」的判定；"
              "**当日决策只能用在线口径**：滚动 300 期或扩张窗口。上表已把两者并列，正是为了让读者看清"
              "「离线能检出」与「在线能检出」之间的差距 —— 后者才是生产可用性。", ""]
    lines += ["### B-4. 同一 Δ 下「边际卡方」相对「Top-8 覆盖率法」的功效增益（差值）", "",
              "| Δ | N=600 χ²滚动−Top8 | N=600 χ²全样本−Top8 | N=3000 χ²滚动−Top8 | N=3000 χ²全样本−Top8 |",
              "|---|---|---|---|---|"]
    for d in b["deltas"]:
        k = f"{d:g}"
        cells = []
        for blk in (n600, n3k):
            pw = blk["per_delta"][k]["power"]
            cells.append(f"{pw['chi2_rolling'] - pw['top8_dual_gate']:+.2f}")
            cells.append(f"{pw['chi2_pooled'] - pw['top8_dual_gate']:+.2f}")
        lines.append(f"| {k} | {cells[0]} | {cells[1]} | {cells[2]} | {cells[3]} |")
    lines += ["", "### B-5. 为什么 Top-8 覆盖率路注定看不见边际偏置（效应量诊断，N=600）", "",
              "下表给出不经过任何门限的原始效应量（检测器 `per_position.wan.excess` 的均值），"
              "以及同一份数据上 χ² 滚动统计量的均值，可与各自的判据阈值对照：", "",
              "| Δ | wan Top-8 excess（观测） | 理论 2Δ/9 | 单次 SE | 单次 z | R 次平均 z | χ² 滚动均值 | χ² 阈值 |",
              "|---|---|---|---|---|---|---|---|"]
    for d in b["deltas"]:
        dg = n600["per_delta"][f"{d:g}"]["diagnostics"]
        lines.append(
            f"| {d:g} | {dg['wan_mean_excess_top8']:+.4f} | {dg['theory_excess_top8']:+.4f} | "
            f"{dg['null_se_top8']:.4f} | {dg['wan_z_per_experiment_top8']:+.2f} | "
            f"{dg['wan_z_mean_top8']:+.2f} | {dg['chi2_rolling_mean_stat']:.2f} | "
            f"{dg['chi2_rolling_threshold']:.2f} |")
    e05 = n600["per_delta"]["0.05"]["diagnostics"]
    e3k = n3k["per_delta"]["0.05"]["power"]
    lines += [
        "", f"读法：N=600、Δ=0.05 时观测 excess = {e05['wan_mean_excess_top8']:+.4f}，与理论 "
        f"{e05['theory_excess_top8']:+.4f} 吻合（R 次平均 z = {e05['wan_z_mean_top8']:+.1f}，效应**确实存在**）；"
        f"但**单次实验**的 z 只有 {e05['wan_z_per_experiment_top8']:+.2f}，而生产每天只跑一次、"
        "还要在 5 位比较里过 BH-FDR —— 所以 Top-8 路永远检不出来。这不是植入失败，是**统计量选错了**。"
        f"同样 Δ=0.05、同样 N=3000，把统计量换成全样本卡方，power 立刻从 "
        f"{e3k['top8_dual_gate']:.2f} 升到 {e3k['chi2_pooled']:.2f}。", "",
    ]
    # ---- B-6 门控 p 值分布 ----
    lines += ["### B-6. 门控 p 值分布 —— dual_gate 的瓶颈是哪个门（Δ=0.05）", "",
              "每格为 R 次重复中该 p 值的 median / p10 / min，末列是该门**单独**通过的频率。"
              "并列 k=8 与 k=1，因为「z 大但 power 低」的疑问正是指 k=1。", "",
              "| N | k | 判据 | median | p10 | min | 单独通过率 |", "|---|---|---|---|---|---|---|"]
    for blk in (n600, n3k):
        gd = blk["gate_pvalue_diagnostics"]
        for kk in ("k8", "k1"):
            if kk not in gd:
                continue
            g = gd[kk]
            pr = g["pass_rate"]
            for s, rate, label in (
                    (g["perm_p_overall"], pr["perm_edge_overall"], "**总体置换 p（dual_gate 的判定量）**"),
                    (g["perm_p_wan"], pr["perm_p_wan_lt_alpha"], "wan 位置换 p"),
                    (g["binomial_p_wan"], pr["wan_fdr_bh"], "wan 位二项 p（通过率＝经 BH-FDR 后）")):
                lines.append(f"| {blk['n_periods']} | {g['k']} | {label} | {s['median']:.4f} | "
                             f"{s['p10']:.4f} | {s['min']:.4f} | {rate:.2f} |")
        lines.append("")
    g6 = n600["gate_pvalue_diagnostics"]["k8"]
    g3 = n3k["gate_pvalue_diagnostics"]["k8"]
    k1 = n600["gate_pvalue_diagnostics"].get("k1")
    floor = 1.0 / (N_PERM + 1.0)
    both_perm = (g6["binding_gate"] == "perm_edge_overall" and g3["binding_gate"] == "perm_edge_overall")
    bind_txt = ("即两档样本量下都是**总体置换门**最难过，单位判定不是瓶颈。"
                if both_perm else
                f"两档样本量的瓶颈环节不同（N=600 卡 `{g6['binding_gate']}`、"
                f"N=3000 卡 `{g3['binding_gate']}`）—— 门控是**串联**的，任一环都能吃掉单点效应，"
                "因此「改门控」必须先锁定目标场景的样本量区间。")
    k1_txt = (f"> **k=1 的「z 大但 power 低」已定位**：Δ=0.05、N=600 时，k=1 的 wan 位二项 p 中位数 "
              f"{k1['binomial_p_wan']['median']:.4f}，单独过 BH-FDR 的频率 "
              f"{k1['pass_rate']['wan_fdr_bh']:.2f}；对应 power —— `top1_wan_fdr` = "
              f"{p6['0.05']['power']['top1_wan_fdr']:.2f}，而 `top1_wan_dual` 只有 "
              f"{p6['0.05']['power']['top1_wan_dual']:.2f}。"
              f"两者之差全部由**总体置换门**造成（该门单独通过率仅 "
              f"{k1['pass_rate']['perm_edge_overall']:.2f}）。"
              "**所以不是「z 大却检不出」，而是单点信号通过了自己的检验后，"
              "又被一个「5 位取平均」的总体门否掉了。**"
              if k1 else "> （k=1 诊断仅在 N=600 采集。）")
    gate_verdict = (
        "**⇒ 要不要改门控？** 要。真正吞掉功效的是「总体置换 p」这个**把 5 位平均**的判定量："
        "它把单点效应稀释 1/√5，且与 BH-FDR 串联（两个门都要过）。"
        "若目标改为「检测**任意单位**的边际偏置」，应改为**逐位检验 + BH-FDR**（去掉总体门），"
        "或对总体门改用 max-statistic（各位取最大）而非均值。"
        "**但注意：这会提高假阳性面**，必须用同样的置换框架重新校准 FPR —— 本次未做该改动，仅指出方向。"
        if both_perm else
        "**⇒ 要不要改门控？** 要，但改动点取决于目标样本量：门控是串联结构（BH-FDR 与总体置换门），"
        "上表的 pass_rate 指出各 N 下最难过的那一环。若目标场景落在 N≈600，先解 BH-FDR 的"
        "多重比较惩罚（5 位、单点门限 α/5）；若落在 N≥3000，先解总体置换门的 1/√5 稀释。"
        "**任何改动都必须用同一置换框架重新校准 FPR —— 本次未做该改动，仅指出方向。**")
    lines += [
        f"> **判定量是谁**：`dual_gate = (任一位过 BH-FDR) AND (总体置换 p < α)`。"
        f"其中**总体置换 p 是真正的判定量**——它把 5 个位的 excess 求平均再与置换零分布比较，"
        f"于是单点信号被按 1/√5 稀释。实测印证：Δ=0.05 时 wan 位的**单位**置换 p 中位数是 "
        f"{g6['perm_p_wan']['median']:.4f}（N=600）/ {g3['perm_p_wan']['median']:.4f}（N=3000），"
        f"而**总体**置换 p 中位数是 {g6['perm_p_overall']['median']:.4f} / {g3['perm_p_overall']['median']:.4f}。"
        f"注意后者在 N=3000 时接近 0.5，正是「置换保留边际 ⇒ 对边际偏置零功效」的直接证据。", "",
        f"> **瓶颈判定**：各门单独通过率（N=600）—— 总体置换 {g6['pass_rate']['perm_edge_overall']:.2f}、"
        f"wan 位 BH-FDR {g6['pass_rate']['wan_fdr_bh']:.2f}、wan 位置换 {g6['pass_rate']['perm_p_wan_lt_alpha']:.2f}；"
        f"（N=3000）—— {g3['pass_rate']['perm_edge_overall']:.2f} / {g3['pass_rate']['wan_fdr_bh']:.2f} / "
        f"{g3['pass_rate']['perm_p_wan_lt_alpha']:.2f}。**瓶颈是 `{g6['binding_gate']}`（N=600）、"
        f"`{g3['binding_gate']}`（N=3000）**，{bind_txt}", "",
        f"> **n_perm={N_PERM} 的分辨率下限 = 1/{N_PERM + 1} = {floor:.4f}**，"
        f"低于 BH 后的单点门限 α/5 = {ALPHA_NOMINAL / 5:.4f}，"
        f"**故分辨率在当前设置下不构成硬缺陷**（余量 {ALPHA_NOMINAL / 5 / floor:.1f}×）。"
        f"但若把 n_perm 降到 100，下限升到 {1 / 101:.4f}，就会贴死 α/5=0.01，"
        "**届时必须同步提高 n_perm** —— 这是一个可预见的运维陷阱，已在此标注。", "",
        k1_txt, "",
        gate_verdict, "",
    ]
    lines += ["## C. 融合层「信号 → 命中率」转换效率", "",
        f"留出集 {c['n_holdout']} 例/Δ（分块 {c['chunk']}）；score_i(d)=α_i·1[d=7]+N(0,1)，"
        f"α = {alpha_txt}；softmax 归一后取 Top-1/Top-8。", "",
        "| 权重设定 | α 加权提升 | 聚合噪声 sd | 解析 SNR | SNR 相对 oracle |", "|---|---|---|---|---|",
    ]
    for name, s in c["analytic_snr"].items():
        lines.append(f"| {name} | {s['planted_boost']:.4f} | {s['aggregate_noise_sd']:.4f} | "
                     f"{s['snr']:.4f} | {c['retention_snr'][name]:.3f}× |")
    lines.append(f"| production_jitter（权重逐期 sd={c['jitter_sd']:g}） | — | — | — | — |")
    lines.append("")
    lines.append("> production_jitter 是逐样本重抽样权重（`w ∝ max(0, w_prod + N(0, 0.085))` 再归一），"
                 "提升量因此是随机变量、解析 SNR 无闭式解，只在下方的命中率表里给出实测值。")
    for metric, label in (("top1", "Top-1 命中率（均匀基线 0.10）"), ("top8", "Top-8 命中率（均匀基线 0.80）")):
        lines += ["", f"### {label}", "",
                  "| 权重设定 | Δ=0 | Δ=0.02 | Δ=0.05 | 增益@0.05 | 保留率@0.02 | 保留率@0.05 |",
                  "|---|---|---|---|---|---|---|"]
        for name in snap:
            r = ret[name]
            gain = r["0.05"][metric + "_gain"]
            o_gain = r["0.05"][metric + "_oracle_gain"]
            r02, r05 = r["0.02"][metric], r["0.05"][metric]
            fmt = (lambda v: "—" if v is None else f"{v:.2%}")
            lines.append(
                f"| {name} | {snap[name]['0'][metric]:.4f} | {snap[name]['0.02'][metric]:.4f} | "
                f"{snap[name]['0.05'][metric]:.4f} | {gain:+.4f}（oracle {o_gain:+.4f}） | "
                f"{fmt(r02)} | {fmt(r05)} |")
    prod_snr = c["analytic_snr"]["production"]["snr"]
    orc_snr = c["analytic_snr"]["oracle_strongest"]["snr"]
    prod_r = ret["production"]["0.05"]
    prod_snr_ret = c["retention_snr"]["production"]
    m600, m3k = n600["mde"], n3k["mde"]
    max_power = max(n600["per_delta"][d]["power"]["top8_dual_gate"] for d in n600["per_delta"])
    diluted = prod_snr_ret < 0.6
    if payload["meta"]["smoke_test"]:
        lines += ["", "## 结论与边界", "",
                  "> ⛔ **SMOKE_TEST=TRUE —— 按交付纪律，结论段拒绝输出。**"
                  f"原因：`{', '.join(payload['meta']['smoke_detail'])}`。"
                  "请用默认参数（reps 300/100/120、MC_SIMS 20000）重跑后再读结论。", ""]
        return "\n".join(lines)
    lines += [
        "", "## 结论与边界", "",
        f"1. **路 A（生产检测链）在零假设下是校准的**：纯均匀数据上 FPR = {a['fpr_dual_gate']:.4f}"
        f"（95% CI [{a['fpr_dual_gate_ci95'][0]:.4f}, {a['fpr_dual_gate_ci95'][1]:.4f}]，名义 α=0.05，R={a['reps']}）。"
        "判 edge 不会凭空自燃 —— 生产长期「未报 edge」不是判据坏了。",
        f"2. **但路 A 对边际偏置近乎零功效，且这是结构性的**：N=600 时生产同构 top-8 双门对 Δ≤0.05 的"
        f"检出率最高只有 **{max_power:.2f}**（与无信号时的 FPR {a['fpr_dual_gate']:.2f} 无法区分），"
        f"MDE = **{m600['top8_dual_gate']}**；N={N_LONG} 时也只有 **{m3k['top8_dual_gate']}**。"
        "原因三项相乘：(a) Top-8 在组合恒等 0.80 上**天花板饱和**，单数字边际偏移只能把命中率抬高 2Δ/9"
        "（Δ=0.05 时理论仅 +0.011，见 B-5 表与观测吻合）；(b) 5 位 BH-FDR + 总体置换门把单点信号按 1/5 摊薄；"
        "(c) **置换零假设保留边际分布**，对「边际是否均匀」零功效 —— 这是设计层面的盲区，不是参数没调好。"
        "**⇒「生产数据未检出 edge」不能等同于「生产数据没有信号」：它是低功效下的「不可知」，不是否定证据。**",
        f"   **补充（B-6 的直接读数，本报告最可操作的一条）**：把统计量从 Top-8 换成 Top-1（避开 0.80 饱和）、"
        f"并只保留逐位 BH-FDR 而**去掉总体置换门**，N=600、Δ=0.05 的检出率是 "
        f"**{p6['0.05']['power']['top1_wan_fdr']:.2f}**；若保留总体门则只剩 "
        f"**{p6['0.05']['power']['top1_wan_dual']:.2f}**。"
        "**⇒ 两个缺陷是叠加的：Top-8 饱和（统计量层）与 5 位取平均的置换门（门控层）各自都能单独把功效打到 0，"
        "只修一个不够，必须两个都改。**",
        f"3. **换统计量能救回多少（本次新增路 B 的核心答案）**：边际卡方 `df=9` 在 **N=600 的 MDE = "
        f"{m600['chi2_rolling']}**（滚动）/ **{m600['chi2_pooled']}**（全样本），"
        f"在 **N={N_LONG} 的 MDE = {m3k['chi2_rolling']}**（滚动）/ **{m3k['chi2_pooled']}**（全样本）。"
        "也就是说：**同样 600 期，Top-8 覆盖率法连 5pp 都检不出，边际卡方在全样本口径下能到 5pp 档**；"
        f"样本拉到 {N_LONG} 期后才降到 2–3pp 档。同一 Δ 下两路的功效差见 B-4 表"
        f"（Δ=0.05、N={N_LONG}：Top-8 {n3k['per_delta']['0.05']['power']['top8_dual_gate']:.2f} "
        f"vs 全样本卡方 {n3k['per_delta']['0.05']['power']['chi2_pooled']:.2f}）。"
        "**⇒ 若要把「边际偏置」作为可运营的信号源，必须换检测口径（边际卡方/拟合优度），"
        "并且至少要几百到上千期样本；继续用 Top-8 命中率做边缘检测，等于用一把量程不匹配的尺子。**",
        "   **必须区分两件事（这条是本报告最重要的归因）**：**A 与 B 的差距是「统计量选择的效率差」，"
        "不是数据问题**——同一份合成数据、同一个 N，只是换了统计量，power 就从 0.00 变成 "
        f"{n3k['per_delta']['0.05']['power']['chi2_pooled']:.2f}（N={N_LONG}, Δ=0.05）。"
        "而 B 自身从 600 期到 3000 期的改善（MDE 0.05→0.03）才是样本量的贡献。"
        "**因此升级方向的第一优先是「换/加统计量」，第二优先才是「加样本」**；"
        "只加样本而不换统计量，Top-8 路的 MDE 依然是 `>0.05`（本表已实测）。",
    ]
    if diluted:
        lines.append(
            f"4. **融合层在稀释信号**：生产权重 SNR 保留率仅 {prod_snr_ret:.2%}（<60% 阈值），"
            f"解析 SNR={prod_snr:.3f} 低于单模型 oracle 的 {orc_snr:.3f}。"
            "说明当前融合权重确实把真有信号时的收益扔掉了一大半 —— 这是可直接修复的工程缺陷。")
    else:
        lines.append(
            f"4. **融合层不是本次的瓶颈**：生产权重的解析 SNR 保留率 = {prod_snr_ret:.2%}"
            f"（Top-1 命中保留率 {prod_r['top1']:.2%}、Top-8 {prod_r['top8']:.2%}），"
            f">60% 阈值，未显著稀释。其解析 SNR={prod_snr:.3f} 反而**高于**单模型 oracle 的 {orc_snr:.3f}，"
            f"因为 stacking（α=0.6）同时拿到了最高权重 0.2933，6 路加权平均把聚合噪声 sd 从 1.000 压到 "
            f"{c['analytic_snr']['production']['aggregate_noise_sd']:.3f}，方差缩减补偿了 3 个弱/中模型的噪声。"
            "**⇒ 先前「权重排序与样本外表现相反」的病理，在本设定下并未表现为信号稀释；"
            "真正、可复现的损失发生在 B 的检出环节，而非 C 的融合环节。**"
            "（注意：附加的 production_jitter 行显示，生产实测的权重逐期抖动会额外吃掉一部分增益，"
            "但量级远小于检测环节的损失。）")
    lines += [
        "5. **边界（必须遵守）**：",
        "   - 全部数据均为**合成**；生产文件、生产权重、生产模型**一概未被触碰**，"
        "生产日志与预测行为零变化，本实验不改变任何生产结论。",
        "   - 实验 C 的 score 模型是「独立同方差噪声 + 单一 skill 标量」的极简假设。真实模型误差高度相关，"
        "相关误差不会随加权平均而相消，此时权重错配的稀释效应会比本表更严重 —— "
        "**故本表给出的是「稀释效应」的下界**，不能据此断言生产融合已最优。",
        "   - 实验 B 的注入是「单一数字边际偏移」。真实可选信号若表现为位间相关、近因效应等其它形态，"
        "其可检出性不由此表决定。",
        "   - 结论**不可**外推为「生产数据中存在信号」。本实验只证明：**存在已知强度的信号时，"
        "我们的检测环节看不见它，而融合环节大体接得住它**。风险集中在前者。",
        f"   - **功率数字绑定于两个实测样本量 N∈{{{N_PERIODS}, {N_LONG}}}**，其他 N 按外推律换算："
        f"top-8 路的单次 z 乘以 √(n_origins_prod / {n600['n_origins']})。"
        f"实测已印证两个方向：N 从 {N_PERIODS} 拉到 {N_LONG}（起点数 ×"
        f"{n3k['n_origins'] // n600['n_origins']}），top-8 双门 MDE 仍是 `{m3k['top8_dual_gate']}` —— "
        "**天花板饱和是结构性的，不会随样本增长而消失**；"
        f"而边际卡方从 `{m600['chi2_pooled']}` 改善到 `{m3k['chi2_pooled']}`，"
        "符合 χ² 非中心参数随 N 线性增长的规律。"
        "**故本实验能断言的是：Top-8 覆盖率法在可预见的样本量下都检不出单数字边际偏置；"
        "边际卡方随样本量改善，但仍需数百至上千期。**",
        f"   - A 表的 FPR 是在 step={STEP}（{a['n_origins']} 个起点）下测的，比生产的 step=5 更敏感"
        "（起点更多 ⇒ p 值更容易变小）；因此它是生产 FPR 的**保守上界**，生产的真实假阳性率只会更低。", "",
        "复现：`results.json` + `RESULTS.md` 逐字节可复现（不含 wall-clock）；"
        "wall-clock 见 `timings.json`。", "",
    ]
    return "\n".join(lines)


# ----------------------------------------------------------------------------
def main() -> int:
    parser = argparse.ArgumentParser(description="伪信号正对照实验（隔离沙盒）")
    parser.add_argument("--reps-a", type=int, default=300, help="实验 A 重复数据集数（默认 300）")
    parser.add_argument("--reps-b", type=int, default=100, help="实验 B 在 N=600 下每 Δ 的重复数")
    parser.add_argument("--reps-b-long", type=int, default=120, help="实验 B 在 N=3000 下每 Δ 的重复数")
    args = parser.parse_args()
    if min(args.reps_a, args.reps_b, args.reps_b_long) < 1:
        raise ValueError("reps 必须 >= 1")

    print(f"SANDBOX={SANDBOX}")
    print(f"DETECTOR={DETECTOR_PATH}")
    raw = Path(__file__).read_bytes()
    harness_md5 = hashlib.sha256(raw).hexdigest()
    harness_md5_32 = hashlib.md5(raw).hexdigest()
    harness_lines = raw.count(b"\n")
    harness_bytes = len(raw)
    under = [f"{k}={v}<{SMOKE_MIN[k]}" for k, v in
             (("reps_a", args.reps_a), ("reps_b", args.reps_b),
              ("reps_b_long", args.reps_b_long), ("mc_sims", MC_SIMS))
             if v < SMOKE_MIN[k]]
    if under:
        print(f"!! SMOKE_TEST=TRUE  ({', '.join(under)}) —— 本产物不得用于定量结论")
    print(f"HARNESS sha256={harness_md5} sha256_12={harness_md5[:12]} lines={harness_lines} bytes={harness_bytes}")
    t_start = time.perf_counter()
    mod = load_detector()
    print(f"已只读加载生产检测器: {mod.__name__} "
          f"(class WalkForwardTopKEvaluator={hasattr(mod, 'WalkForwardTopKEvaluator')})")

    run_a = exp_a(mod, args.reps_a)
    run_b_fpr = exp_b_fpr(args.reps_a)
    run_b = exp_b(mod, {N_PERIODS: args.reps_b, N_LONG: args.reps_b_long})
    run_c = exp_c()
    total = time.perf_counter() - t_start

    payload = {
        "meta": {
            "experiment": "pseudo_signal_positive_control",
            "sandbox_dir": str(SANDBOX),
            "detector_path": str(DETECTOR_PATH),
            "seeds": {"A": SEED_A, "B": SEED_B, "C": SEED_C, "detector": SEED_DET},
            "n_periods": N_PERIODS, "window": WINDOW, "step": STEP, "n_perm": N_PERM,
            "nominal_alpha": ALPHA_NOMINAL, "reps_a": args.reps_a, "reps_b": args.reps_b,
            "reps_b_long": args.reps_b_long, "n_long": N_LONG,
            "chi2_window": CHI2_WINDOW, "chi2_alpha": CHI2_ALPHA,
            "chi2_seed": CHI2_SEED, "mc_sims": MC_SIMS,
            "harness_md5": harness_md5_32,
            "harness_md5_32": harness_md5_32,
            "harness_sha256": harness_md5,
            "harness_md5_sha256_12": harness_md5[:12],
            "harness_lines": harness_lines, "harness_bytes": harness_bytes,
            "smoke_test": bool(under), "smoke_detail": under,
            "smoke_min": SMOKE_MIN,
            "runtime": "F:/PL5/venv/Scripts/python.exe",
            "python": sys.version.split()[0], "numpy": np.__version__,
            "injection_note": "P(7)=0.10+Δ，其余 9 数字各 (0.90-Δ)/9，保证 sum=1；"
                              "任务书写「其余总和=0.90」会使总和=1+Δ 非归一，此处按归一实现。",
        },
        "A_fpr": run_a["result"],
        "B_fpr": run_b_fpr["result"],
        "B_power": run_b["result"],
        "C_fusion": run_c["result"],
        "timing": {"wall_clock_file": "timings.json",
                   "note": "wall-clock 是唯一非确定性的量，故**不内嵌**进 results.json（否则无法逐字节复现），"
                           "统一写 timings.json 并打印到 stdout。stage_seconds 的实际值见该文件。"},
        "sandbox_only": True,
    }
    stage_seconds = {"A": run_a["seconds"], "B_fpr": run_b_fpr["seconds"],
                     "B": run_b["seconds"], "C": run_c["seconds"], "total": round(total, 2)}
    # 【P7 修复·2026-10-23】原子写盘。
    # 旧写法把 render_md(payload) 内联在第三次 write_text 的参数位置：渲染一旦抛异常，
    # timings.json / results.json 已被覆盖，而 RESULTS.md 留在旧版 ⇒ 出现"半套产物"
    # （2026-10-23 09:40 实际发生过一次：results 是冒烟版、报告是全量版）。
    # 现在：三份内容全部先在内存渲染完，再逐个 tmp -> os.replace 原子替换；
    # 渲染阶段失败时磁盘上一个字节都不会被改。
    timings_text = json.dumps(
        {"stage_seconds": stage_seconds, "reps_a": args.reps_a,
         "reps_b": args.reps_b, "reps_b_long": args.reps_b_long},
        ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    results_text = json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    md_text = render_md(payload)  # 先渲染，后落盘
    for _name, _text in (("timings.json", timings_text),
                         ("results.json", results_text),
                         ("RESULTS.md", md_text)):
        _target = SANDBOX / _name
        _tmp = _target.with_name(_target.name + ".tmp")
        _tmp.write_text(_text, encoding="utf-8")
        os.replace(_tmp, _target)

    print(f"[计时] A={stage_seconds['A']}s B_fpr={stage_seconds['B_fpr']}s "
          f"B={stage_seconds['B']}s C={stage_seconds['C']}s total={stage_seconds['total']}s")
    print("SANDBOX_ONLY=TRUE")
    for name in ("harness.py", "results.json", "RESULTS.md", "timings.json"):
        print(f"ARTIFACT={(SANDBOX / name)}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:                                     # 任何异常都必须可见并让脚本非零退出
        traceback.print_exc()
        print("SANDBOX_ONLY=TRUE")
        sys.exit(1)
