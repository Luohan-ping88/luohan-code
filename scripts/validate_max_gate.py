#!/usr/bin/env python
"""scripts/validate_max_gate.py — 门控改造的只读统计验证（FPR / 功效 / MDE）。

【定位】
  只读脚本，**独立于主链**：不写 logs/、不写 models/、不触发影子赛道挂钩、
  不 import monitor.* / auto_scheduler_v8。只调用
  ``src.core.adaptive.signal_gate`` 的纯计算函数（``evaluate_signal_gate``）
  与被测模块共享同一套统计代码 —— 因此验证到的是**生产实现本身**，不是复刻品。

【验证内容】
  T1 FPR  : H0（命中率恒 0.8、与 score 独立）下 300 个数据集，
            ``p_max < 0.05`` 的比例（目标 0.05 ± 0.015），并给 legacy 双门对照。
  T2 功效 : 植入「某位置命中率 = 0.80 + Δ」，600 期、100 个数据集，
            新门 / legacy 的双口径检出率。
  T3 MDE  : 由 T2 的功效曲线反解 80% 功效所需 Δ（pp），与解析式
            ``(1.645+0.8416)*sqrt(0.8*0.2/n)*100`` 对照。
  C1 对照 : 「单格满样本」配置（只 1 个位置、阈值 -inf ⇒ 1 格、n=期数），
            用于隔离「解析式 MDE 与实测 MDE 的差异来源」：
            该配置下实测 MDE 应≈解析式的 6.9pp（n=207），
            若如此 ⇒ 生产网格的差异全部来自**阈值子集化 + max 多重性**，而非实现错误。
  C2 对照 : 效应植入**所有位置**（全局均匀偏移），给出另一种 MDE 口径。

【用法】
  PYTHONIOENCODING=utf-8 PYTHONUTF8=1 F:/PL5/venv/Scripts/python.exe \
      scripts/validate_max_gate.py --n-fpr 300 --n-power 100 --n-sim 2000

  # 快速冒烟（约 1/10 规模，数字仅供结构检查）
  ... scripts/validate_max_gate.py --quick
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
import time
from typing import Any

import numpy as np

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from src.core.adaptive import signal_gate as sg  # noqa: E402
from src.core.evaluation.walkforward_evaluator import POSITIONS  # noqa: E402

BASELINE = 0.8
ALPHA = 0.05
# 生产默认阈值网格（与 signal_gate.run_signal_gate_sweep 的 cfg 默认一致）
PROD_GRID = [0.55, 0.60, 0.65, 0.70, 0.75]
# C1 对照专用：阈值低于任何可能的信号分 ⇒ 单格吃完整个样本
FULL_SAMPLE_GRID = [-1.0e9]


# ----------------------------------------------------------------------
# 合成数据
# ----------------------------------------------------------------------
def load_real_scores() -> np.ndarray:
    """取生产历史信号分作为合成数据的 score 分布（只读；缺失则退化为参数化分布）。

    为什么要用真实 score：阈值网格在真实数据上会回退到**分位网格**
    （0.55~0.75 与真实信号分尺度 0.01~0.20 不匹配），分位网格决定每格吃多少期数，
    直接决定 MDE。用真实分布才能让验证的 n 结构与生产一致。

    Returns:
        一维信号分数组。
    """
    try:
        pairs = sg.build_historical_pairs()
        if pairs:
            s = np.asarray([p[1] for p in pairs], dtype=float)
            s = s[np.isfinite(s)]
            if s.size >= 50:
                return s
    except Exception as exc:  # 边界统一捕获：验证脚本不应因数据缺失而崩溃
        print(f"[warn] 读取真实信号分失败，退化为参数化分布: {exc!r}", file=sys.stderr)
    # 退化：右偏的正值分布，量级与真实信号分同阶（0.01~0.20）
    base = np.random.default_rng(0).beta(2.0, 12.0, size=4000)
    return np.clip(base, 0.005, 0.30)


def _derive_like_prod(scores: np.ndarray, n: int, rng: np.random.Generator) -> np.ndarray:
    """从真实分位结构里抽 n 个 score（有放回），保持尺度/形状。"""
    return rng.choice(scores, size=int(n), replace=True)


def synth_dataset(
    scores: np.ndarray,
    n: int,
    rng: np.random.Generator,
    delta: float = 0.0,
    planted: tuple[str, ...] = (),
    positions: tuple[str, ...] = tuple(POSITIONS),
) -> list[tuple[int, float, dict[str, int]]]:
    """生成一个合成数据集 ``[(period, s, {pos: hit})]``。

    ``hit ~ Bernoulli(p_pos)``，``p_pos = baseline + delta``（``pos ∈ planted``）否则
    ``baseline``；``hit`` 与 ``score`` **完全独立** —— 这正是本门控声称能测的
    「位置命中率相对基线的绝对偏移」，也是 H0 的精确定义（均匀开奖 + top-8 ⇒ 0.8）。

    Args:
        scores: 信号分来源池。
        n: 期数。
        rng: 随机数发生器。
        delta: 植入效应（pp 的小数形式，如 0.05）。
        planted: 被植入效应的位置元组。
        positions: 本数据集包含的位置（C1 对照只放 1 个位置以隔离单格）。

    Returns:
        合成 pairs。
    """
    s = _derive_like_prod(scores, n, rng)
    probs = {pos: BASELINE + (float(delta) if pos in planted else 0.0) for pos in positions}
    u = {pos: rng.random(int(n)) for pos in positions}
    return [
        (i, float(s[i]), {pos: int(u[pos][i] < probs[pos]) for pos in positions})
        for i in range(int(n))
    ]


# ----------------------------------------------------------------------
# 单次评估
# ----------------------------------------------------------------------
def run_once(
    pairs: list[tuple[int, float, dict[str, int]]],
    mode: str,
    n_sim: int,
    seed: int,
    grid: list[float] | None = None,
    min_n: int = 50,
) -> dict[str, Any]:
    """调用**生产实现**跑一次门控（纯计算，零副作用）。

    Args:
        pairs: 合成 pairs。
        mode: ``"max"`` | ``"legacy"``。
        n_sim: bootstrap 次数（max 模式）。
        seed: 随机种子（bootstrap / 置换共用）。
        grid: 阈值网格；``None`` ⇒ 生产默认网格（会按需回退到分位网格）。
        min_n: 每格最小样本量（生产默认 50）。

    Returns:
        生产结果字典（已含 ``gate_mode``/``p_max``/``max_stat``/``mde_pp`` 等）。
    """
    return sg.evaluate_signal_gate(
        pairs,
        baseline=BASELINE,
        threshold_grid=PROD_GRID if grid is None else grid,
        alpha=ALPHA,
        n_perm=200,
        min_n=min_n,
        seed=seed,
        gate_mode=mode,
        n_sim=n_sim,
    )


def _detected(res: dict[str, Any], mode: str) -> bool:
    """从结果字典取「本次是否判定 edge」。"""
    if mode == sg.GATE_MODE_LEGACY:
        return bool(res["verdict"] == sg.VERDICT_EDGE)
    return bool(res["p_max"] is not None and res["p_max"] < ALPHA)


# ----------------------------------------------------------------------
# T1 FPR
# ----------------------------------------------------------------------
def run_fpr(
    scores: np.ndarray,
    n_datasets: int,
    n_periods: int,
    n_sim: int,
    seed: int,
) -> dict[str, Any]:
    """H0 下的假阳性率（300 个数据集）。

    Args:
        scores: 信号分来源池。
        n_datasets: 数据集个数。
        n_periods: 每集期数。
        n_sim: bootstrap 次数。
        seed: 数据集种子基准。

    Returns:
        ``{"max": {...}, "legacy": {...}}``，含命中数与比例、Wilson 95% CI。
    """
    rng = np.random.default_rng(seed)
    hits = {"max": 0, "legacy": 0}
    p_max_list: list[float] = []
    for _i in range(int(n_datasets)):
        pairs = synth_dataset(scores, n_periods, rng, delta=0.0, planted=())
        r_max = run_once(pairs, sg.GATE_MODE_MAX, n_sim, seed)
        r_leg = run_once(pairs, sg.GATE_MODE_LEGACY, n_sim, seed)
        hits["max"] += int(_detected(r_max, sg.GATE_MODE_MAX))
        hits["legacy"] += int(_detected(r_leg, sg.GATE_MODE_LEGACY))
        if r_max["p_max"] is not None:
            p_max_list.append(float(r_max["p_max"]))
    out = {}
    for mode, k in hits.items():
        out[mode] = {
            "datasets": int(n_datasets),
            "rejects": int(k),
            "fpr": k / float(n_datasets),
            "ci95": _wilson_ci(k, int(n_datasets)),
        }
    out["p_max_mean"] = float(np.mean(p_max_list)) if p_max_list else None
    out["p_max_uniform_ks"] = _ks_uniform(p_max_list) if p_max_list else None
    return out


def _wilson_ci(k: int, n: int, z: float = 1.959963984540054) -> tuple[float, float]:
    """Wilson 二项比例 95% 置信区间。"""
    if n <= 0:
        return (0.0, 1.0)
    p = k / float(n)
    denom = 1.0 + z * z / n
    centre = (p + z * z / (2.0 * n)) / denom
    half = z * math.sqrt(p * (1.0 - p) / n + z * z / (4.0 * n * n)) / denom
    return (max(0.0, centre - half), min(1.0, centre + half))


def _ks_uniform(pvals: list[float]) -> dict[str, float]:
    """对 p_max 做「是否服从 U(0,1)」的 KS 检验（无 scipy 时给 D 统计量）。

    p_max 是 FWER 意义上的有效 p 值 ⇒ H0 下应近似均匀。这是比「FPR≈5%」更强、
    对校准偏差更敏感的检验（300 个点即可看出系统性偏离）。

    Args:
        pvals: p_max 列表。

    Returns:
        ``{"D": ..., "p_value": ...}``；无 scipy 时 ``p_value`` 为 ``None``。
    """
    x = np.sort(np.asarray(pvals, dtype=float))
    n = x.size
    if n == 0:
        return {"D": float("nan"), "p_value": None}
    i = np.arange(1, n + 1, dtype=float)
    d = float(np.max(np.maximum(i / n - x, x - (i - 1.0) / n)))
    p_value: float | None = None
    try:
        from scipy import stats  # type: ignore

        p_value = float(stats.kstest(x, "uniform").pvalue)
    except Exception as exc:  # 边界统一捕获：报错不能影响主验证
        print(f"[warn] scipy KS 不可用（仅给 D 统计量）: {exc!r}", file=sys.stderr)
    return {"D": d, "p_value": p_value}


# ----------------------------------------------------------------------
# T2 功效
# ----------------------------------------------------------------------
def run_power(
    scores: np.ndarray,
    n_datasets: int,
    n_periods: int,
    n_sim: int,
    deltas: tuple[float, ...],
    seed: int,
    planted: tuple[str, ...] = ("wan",),
    grid: list[float] | None = None,
    min_n: int = 50,
    positions: tuple[str, ...] = tuple(POSITIONS),
) -> dict[str, Any]:
    """植入效应后的检出率（每 Δ 一个数据集批次，同样本喂给两个口径）。

    Args:
        scores: 信号分来源池。
        n_datasets: 每 Δ 的数据集个数。
        n_periods: 每集期数。
        n_sim: bootstrap 次数。
        deltas: 待测 Δ 网格（小数形式）。
        seed: 数据集种子基准。
        planted: 被植入位置元组。
        grid: 阈值网格覆盖（``None`` 用生产默认）。
        min_n: 每格最小样本量。
        positions: 本数据集包含的位置（C1 对照只放 1 个位置以隔离单格）。

    Returns:
        ``{delta: {"max": power, "legacy": power, "n_cells_mean": ...}}``。
    """
    rng = np.random.default_rng(seed)
    out: dict[str, Any] = {}
    for d in deltas:
        cnt = {"max": 0, "legacy": 0}
        n_cells: list[int] = []
        n_ref: list[int] = []
        for _i in range(int(n_datasets)):
            pairs = synth_dataset(
                scores, n_periods, rng, delta=float(d), planted=planted, positions=positions
            )
            r_max = run_once(pairs, sg.GATE_MODE_MAX, n_sim, seed, grid=grid, min_n=min_n)
            r_leg = run_once(pairs, sg.GATE_MODE_LEGACY, n_sim, seed, grid=grid, min_n=min_n)
            cnt["max"] += int(_detected(r_max, sg.GATE_MODE_MAX))
            cnt["legacy"] += int(_detected(r_leg, sg.GATE_MODE_LEGACY))
            n_cells.append(int(r_max["n_cells"]))
            if r_max["mde_basis_n"]:
                n_ref.append(int(r_max["mde_basis_n"]))
        out[f"{float(d):.4f}"] = {
            "delta_pp": float(d) * 100.0,
            "max": cnt["max"] / float(n_datasets),
            "legacy": cnt["legacy"] / float(n_datasets),
            "datasets": int(n_datasets),
            "n_cells_mean": float(np.mean(n_cells)) if n_cells else 0.0,
            "n_ref_mean": float(np.mean(n_ref)) if n_ref else 0.0,
        }
    return out


def mde_from_curve(curve: dict[str, Any], mode: str, target: float = 0.80) -> float | None:
    """由功效曲线线性反解 ``power = target`` 对应的 Δ（pp）。

    先取**单调包络**（随 Δ 的累积最大功效）再求跨越点：蒙特卡洛功效曲线在小
    数据集批次下会非单调抖动（如 Δ=3pp 恰好 0/5 而 Δ=1pp 1/5），直接用原始点会
    锁到假跨越点上。包络只抹掉「更大的效应反而更少被检出」这种不可能情形。

    Args:
        curve: :func:`run_power` 的输出。
        mode: ``"max"`` | ``"legacy"``。
        target: 目标功效（默认 0.8）。

    Returns:
        Δ（pp）或 ``None``（网格未覆盖到目标功效区间）。
    """
    raw = sorted((v["delta_pp"], v[mode]) for v in curve.values())
    pts: list[tuple[float, float]] = []
    best = -1.0
    for d, p in raw:
        best = max(best, float(p))
        pts.append((float(d), best))
    for (d0, p0), (d1, p1) in zip(pts, pts[1:]):
        if p0 < target <= p1:
            if p1 == p0:
                return float(d1)
            return float(d0 + (target - p0) * (d1 - d0) / (p1 - p0))
    if pts and pts[0][1] >= target:
        return float(pts[0][0])
    return None


def analytic_mde_pp(n: int, baseline: float = BASELINE) -> float:
    """解析式单格 MDE（pp，单侧 α=0.05、80% 功效）—— 与生产代码同式。"""
    return float(
        (sg.Z_ALPHA_ONE_SIDED_05 + sg.Z_POWER_80)
        * math.sqrt(baseline * (1.0 - baseline) / float(n))
        * 100.0
    )


# ----------------------------------------------------------------------
# 输出
# ----------------------------------------------------------------------
def _fmt(v: Any, nd: int = 4) -> str:
    """表格单元格格式化。"""
    if v is None:
        return "—"
    if isinstance(v, float):
        return f"{v:.{nd}f}"
    return str(v)


def print_fpr_table(res: dict[str, Any]) -> None:
    """打印 T1 表。"""
    print("\n### T1 FPR（H0：命中率恒 0.8、score 无信息）\n")
    print("| 口径 | 数据集 | 检出数 | FPR | 95% CI (Wilson) | 目标 |")
    print("|---|---|---|---|---|---|")
    for mode, label, target in (
        ("max", "新门 max-statistic", "0.050 ± 0.015"),
        ("legacy", "legacy 双门（对照）", "≈0.007"),
    ):
        r = res[mode]
        ci = r["ci95"]
        print(
            f"| {label} | {r['datasets']} | {r['rejects']} | {r['fpr']:.4f} | "
            f"[{ci[0]:.4f}, {ci[1]:.4f}] | {target} |"
        )
    ks = res.get("p_max_uniform_ks") or {}
    print(
        f"\n- p_max 均值 = {_fmt(res.get('p_max_mean'))}（H0 下应 ≈0.5）; "
        f"KS D = {_fmt(ks.get('D'))}, p = {_fmt(ks.get('p_value'))}"
    )


def print_table(title: str, curve: dict[str, Any], extra: str = "") -> None:
    """打印功效表。"""
    print(f"\n{title}\n")
    print("| Δ (pp) | 新门 power | legacy power | 平均格数 | 平均 n_ref |")
    print("|---|---|---|---|---|")
    for v in sorted(curve.values(), key=lambda x: x["delta_pp"]):
        print(
            f"| {v['delta_pp']:.1f} | {v['max']:.3f} | {v['legacy']:.3f} | "
            f"{v['n_cells_mean']:.1f} | {v['n_ref_mean']:.1f} |"
        )
    if extra:
        print(extra)


def main() -> int:
    """入口：跑 T1/T2/T3 + C1/C2 对照，打印 markdown 表并可选落 JSON。"""
    ap = argparse.ArgumentParser(description="max-statistic 门控的只读统计验证")
    ap.add_argument("--n-fpr", type=int, default=300, help="T1 数据集个数")
    ap.add_argument("--n-power", type=int, default=100, help="T2/T3 每 Δ 的数据集个数")
    ap.add_argument("--n-sim", type=int, default=2000, help="bootstrap 次数")
    ap.add_argument("--periods", type=int, default=207, help="T1 期数（生产现状）")
    ap.add_argument("--periods-power", type=int, default=600, help="T2 期数")
    ap.add_argument("--seed", type=int, default=20260814, help="种子基准")
    ap.add_argument("--json", type=str, default="", help="把原始数字写到该路径（只写你显式指定的文件）")
    ap.add_argument("--quick", action="store_true", help="冒烟规模：1/10 数据量、n_sim=400")
    args = ap.parse_args()

    if args.quick:
        args.n_fpr = max(10, args.n_fpr // 10)
        args.n_power = max(5, args.n_power // 10)
        args.n_sim = 400

    t_start = time.time()
    scores = load_real_scores()
    print("# max-statistic 门控验证报告（自动生成）")
    print(
        f"\n- 脚本: `scripts/validate_max_gate.py`（只读，调用生产 `evaluate_signal_gate`）"
        f"\n- 配置: n_sim={args.n_sim}, alpha={ALPHA}, baseline={BASELINE}, "
        f"score 池={scores.size} 点（真实信号分分布）"
        f"\n- 生产阈值网格: {PROD_GRID}（无有效格时自动回退分位网格）"
    )

    # ---------- T1 ----------
    t0 = time.time()
    fpr = run_fpr(scores, args.n_fpr, args.periods, args.n_sim, args.seed)
    print_fpr_table(fpr)
    print(f"\n_耗时 {time.time() - t0:.1f}s_")

    # ---------- T2 ----------
    t0 = time.time()
    deltas_5 = (0.03, 0.05)
    curve_5 = run_power(
        scores, args.n_power, args.periods_power, args.n_sim, deltas_5, args.seed + 1
    )
    print_table(
        f"### T2a 功效：单位置植入 Δ，{args.periods_power} 期，{args.n_power} 个数据集", curve_5
    )
    print(f"\n_耗时 {time.time() - t0:.1f}s_")

    # ---------- T3 ----------
    t0 = time.time()
    grid_deltas = tuple(float(x) for x in np.arange(0.01, 0.201, 0.02))
    curve_mde = run_power(
        scores, max(5, args.n_power // 2), args.periods_power, args.n_sim, grid_deltas, args.seed + 2
    )
    print_table(
        f"### T3 功效曲线（反解 MDE）：{args.periods_power} 期，"
        f"{max(5, args.n_power // 2)} 个数据集/Δ",
        curve_mde,
    )
    mde_max = mde_from_curve(curve_mde, "max")
    mde_leg = mde_from_curve(curve_mde, "legacy")
    n_ref_c = float(np.mean([v["n_ref_mean"] for v in curve_mde.values()])) if curve_mde else 0.0
    print("\n| 口径 | 实测 MDE (pp) | 解析式 @n_ref | 解析式 @期数 |")
    print("|---|---|---|---|")
    print(
        f"| 新门 max-statistic | {_fmt(mde_max, 2)} | {analytic_mde_pp(int(round(n_ref_c))):.2f} "
        f"(n={int(round(n_ref_c))}) | {analytic_mde_pp(args.periods_power):.2f} "
        f"(n={args.periods_power}) |"
    )
    print(
        f"| legacy 双门（对照） | {_fmt(mde_leg, 2)} | — | — |"
    )
    print(f"\n_耗时 {time.time() - t0:.1f}s_")

    # ---------- T3b：生产现状期数（207）下的同口径 MDE ----------
    t0 = time.time()
    curve_mde_207 = run_power(
        scores,
        max(5, args.n_power // 2),
        args.periods,
        args.n_sim,
        grid_deltas,
        args.seed + 5,
    )
    mde_max_207 = mde_from_curve(curve_mde_207, "max")
    mde_leg_207 = mde_from_curve(curve_mde_207, "legacy")
    n_ref_207 = (
        float(np.mean([v["n_ref_mean"] for v in curve_mde_207.values()])) if curve_mde_207 else 0.0
    )
    print_table(
        f"### T3b 功效曲线（生产现状期数）：{args.periods} 期，"
        f"{max(5, args.n_power // 2)} 个数据集/Δ",
        curve_mde_207,
    )
    print("\n| 口径 | 实测 MDE (pp) | 解析式 @n_ref | 解析式 @期数 |")
    print("|---|---|---|---|")
    print(
        f"| 新门 max-statistic | {_fmt(mde_max_207, 2)} | "
        f"{analytic_mde_pp(int(round(n_ref_207))):.2f} (n={int(round(n_ref_207))}) | "
        f"{analytic_mde_pp(args.periods):.2f} (n={args.periods}) |"
    )
    print(f"| legacy 双门（对照） | {_fmt(mde_leg_207, 2)} | — | — |")
    print(f"\n_耗时 {time.time() - t0:.1f}s_")

    # ---------- C1：单格满样本对照 ----------
    t0 = time.time()
    curve_c1 = run_power(
        scores,
        max(5, args.n_power // 2),
        args.periods,
        args.n_sim,
        grid_deltas,
        args.seed + 3,
        planted=("wan",),
        grid=FULL_SAMPLE_GRID,
        positions=("wan",),
    )
    mde_c1 = mde_from_curve(curve_c1, "max")
    print_table(
        f"### C1 对照：单位置 + 单格满样本（阈值 -inf ⇒ 1 格、n={args.periods}），"
        f"用于隔离差异来源",
        curve_c1,
    )
    print(
        f"\n- C1 实测 MDE = **{_fmt(mde_c1, 2)} pp** vs 解析式 "
        f"{analytic_mde_pp(args.periods):.2f} pp (n={args.periods})"
        f" ⇒ 差值 = {_fmt(None if mde_c1 is None else mde_c1 - analytic_mde_pp(args.periods), 2)} pp"
    )
    print(f"\n_耗时 {time.time() - t0:.1f}s_")

    # ---------- C2：全局均匀偏移 ----------
    t0 = time.time()
    curve_c2 = run_power(
        scores,
        max(5, args.n_power // 2),
        args.periods_power,
        args.n_sim,
        grid_deltas,
        args.seed + 4,
        planted=tuple(POSITIONS),
    )
    mde_c2 = mde_from_curve(curve_c2, "max")
    print_table(
        f"### C2 对照：效应植入**所有位置**（全局均匀偏移），{args.periods_power} 期",
        curve_c2,
    )
    print(f"\n- C2 实测 MDE = **{_fmt(mde_c2, 2)} pp**")
    print(f"\n_耗时 {time.time() - t0:.1f}s_")

    print(f"\n总耗时 {time.time() - t_start:.1f}s")

    if args.json:
        payload = {
            "config": {
                "n_sim": args.n_sim,
                "alpha": ALPHA,
                "baseline": BASELINE,
                "periods_fpr": args.periods,
                "periods_power": args.periods_power,
                "n_fpr": args.n_fpr,
                "n_power": args.n_power,
                "grid": PROD_GRID,
            },
            "T1_fpr": fpr,
            "T2_power_5pp": curve_5,
            "T3_power_curve": curve_mde,
            "T3_mde_pp": {"max": mde_max, "legacy": mde_leg, "n_ref_mean": n_ref_c},
            "T3b_power_curve_207": curve_mde_207,
            "T3b_mde_pp": {
                "max": mde_max_207,
                "legacy": mde_leg_207,
                "n_ref_mean": n_ref_207,
                "analytic_at_n_ref": analytic_mde_pp(int(round(n_ref_207))) if n_ref_207 else None,
                "analytic_at_periods": analytic_mde_pp(args.periods),
            },
            "C1_full_sample": {"curve": curve_c1, "mde_pp": mde_c1,
                               "analytic_pp": analytic_mde_pp(args.periods)},
            "C2_global_shift": {"curve": curve_c2, "mde_pp": mde_c2},
        }
        with open(args.json, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=1)
        print(f"[json] 已写出 {args.json}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
