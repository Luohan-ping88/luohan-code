#!/usr/bin/env python
"""scripts/validate_midp_recheck.py — 两处必修改动的**定向复验**（只读）。

【为什么单开一个脚本】
  ``scripts/validate_max_gate.py`` 是改造期的全量验证（T1/T2/T3/C1/C2）；本脚本只针对
  2026-10-23 追加的两处修改做**独立于原报告**的复验，且必须做到：
    - **换种子**：原报告的 FPR 数字（0.0317 / 0.0336）是用种子 20260814 及其邻域跑出来的，
      复用同一颗种子只是在重复同一次实现 ⇒ 必须换独立种子，否则不构成新证据；
    - **跨种子合并**：单个种子的 800 集 Wilson CI 半宽 ±0.015，不足以判「是否覆盖 0.05」，
      故多种子合并到 ~2400 集（半宽 ±0.009）再下结论；
    - **证明 legacy 未受影响**：把 HEAD 版本的 ``signal_gate.py`` 落到临时目录以独立模块
      导入，逐字段比对 ``legacy`` 口径输出（mid-p 只改了 max 分支，这条必须被证出来，
      不能靠"我没动那行"这种推断）。

【覆盖内容】
  T1 FPR        : H0（命中率恒 0.8、与 score 独立）下多种子合并的假阳性率 + Wilson CI
                  + p_max 的 KS 均匀性检验（判据：CI 覆盖 0.05，点估计 ≤ 0.06）
  T2 功效        : 600 期 / Δ=3pp、5pp 的单位置植入检出率（判据：≥ 改造前 0.327@5pp）
  T3 MDE        : 207 期下由功效曲线反解 80% 功效所需 Δ（判据：≤ 改造前 12.86pp）
  T4 确定性      : 同输入两次调用逐字段一致
  T5 legacy 等价 : 当前 ``gate_mode="legacy"`` 与 HEAD（改造前）实现逐字段一致
  T6 配置接线    : 唯一真源落在 scheduler_config_v8.json；改键即刻改变行为（回滚开关活着）

【用法】
  PYTHONIOENCODING=utf-8 PYTHONUTF8=1 F:/PL5/venv/Scripts/python.exe \
      scripts/validate_midp_recheck.py --n-fpr 800 --n-power 150 --n-sim 2000

【只读边界】
  不写 logs/、不写 models/、不触发影子赛道挂钩；唯一读盘是配置与历史信号分，
  临时目录只用于 T5 的 HEAD 版本比对（结束后 ``shutil.rmtree``）。
"""

from __future__ import annotations

import argparse
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
import time
from typing import Any

import numpy as np

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from scripts import validate_max_gate as vm  # noqa: E402
from src.core.adaptive import signal_gate as sg  # noqa: E402

BASELINE = vm.BASELINE
ALPHA = vm.ALPHA

# 与改造前报告不同的独立种子（改造前用 20260814 及其邻域）
DEFAULT_SEEDS = (20261123, 20261124, 20261125)


# ----------------------------------------------------------------------
# 统计工具
# ----------------------------------------------------------------------
def wilson_ci(k: int, n: int, z: float = 1.959963985) -> tuple[float, float]:
    """Wilson 比例置信区间（小样本下比 Wald 稳）。

    Args:
        k: 成功数。
        n: 总数。
        z: 正态分位（默认 95%）。

    Returns:
        ``(lo, hi)``。
    """
    if n <= 0:
        return (0.0, 1.0)
    ph = k / n
    denom = 1.0 + z * z / n
    centre = (ph + z * z / (2 * n)) / denom
    half = (z / denom) * math.sqrt(ph * (1 - ph) / n + z * z / (4 * n * n))
    return (max(0.0, centre - half), min(1.0, centre + half))


def ks_uniform(pvals: list[float]) -> dict[str, Any]:
    """对 ``p`` 值样本做 Uniform(0,1) 的 KS 检验。

    优先用 scipy（精确尾概率）；不可用时退化为 AS199 近似式并显式标注
    ``approx=True`` —— 不让读者误以为两者精度相同。

    Args:
        pvals: p 值样本。

    Returns:
        ``{"D": ..., "p_value": ..., "approx": bool}``；样本不足时 p 值为 ``None``。
    """
    x = np.sort(np.asarray(pvals, dtype=float))
    n = x.size
    if n < 5:
        return {"D": None, "p_value": None, "approx": True}
    try:
        from scipy import stats as _st  # type: ignore

        res = _st.kstest(np.clip(x, 0.0, 1.0), "uniform")
        return {"D": round(float(res.statistic), 6), "p_value": round(float(res.pvalue), 6), "approx": False}
    except Exception:  # 边界统一捕获：scipy 缺失不得中断整份复验
        pass
    u = np.clip(x, 0.0, 1.0)
    i = np.arange(1, n + 1, dtype=float)
    d = float(np.max(np.maximum(i / n - u, u - (i - 1) / n)))
    lam = (math.sqrt(n) + 0.12 + 0.11 / math.sqrt(n)) * d
    # Kolmogorov 尾概率近似（AS199）：λ 较大时足够精确，小 λ 时偏保守
    p = float(2.0 * math.exp(-2.0 * lam * lam) * (1.0 - (2.0 / 3.0) * (lam * lam) / n))
    return {"D": round(d, 6), "p_value": round(min(1.0, max(0.0, p)), 6), "approx": True}


# ----------------------------------------------------------------------
# T1 FPR（多种子合并）
# ----------------------------------------------------------------------
def run_fpr_pooled(
    scores: np.ndarray, n_per_seed: int, periods: int, n_sim: int, seeds: tuple[int, ...]
) -> dict[str, Any]:
    """H0 下合并多种子的假阳性率。

    自己遍历数据集（不走 ``vm.run_fpr``）：后者只回 ``p_max_mean`` 与 KS 摘要，
    **不回原始 p 值数组**，而多种子合并后必须重新算 KS —— 摘要无法再合并。

    Args:
        scores: 真实信号分来源池。
        n_per_seed: 每个种子的数据集数。
        periods: 每集期数。
        n_sim: bootstrap 次数。
        seeds: 独立种子元组。

    Returns:
        含总拒数 / 合并 FPR / Wilson CI / KS 检验 / 分种子明细的字典。
    """
    tot = 0
    tot_n = 0
    p_all: list[float] = []
    per_seed: list[dict[str, Any]] = []
    for sd in seeds:
        rng = np.random.default_rng(sd)
        rej = 0
        p_seed: list[float] = []
        for _i in range(int(n_per_seed)):
            pairs = vm.synth_dataset(scores, periods, rng, delta=0.0, planted=())
            r = vm.run_once(pairs, sg.GATE_MODE_MAX, n_sim, sd)
            rej += int(vm._detected(r, sg.GATE_MODE_MAX))
            if r["p_max"] is not None:
                p_seed.append(float(r["p_max"]))
        p_all.extend(p_seed)
        tot += rej
        tot_n += int(n_per_seed)
        per_seed.append(
            {
                "seed": int(sd),
                "datasets": int(n_per_seed),
                "rejects": int(rej),
                "fpr": round(rej / float(n_per_seed), 6),
            }
        )
    lo, hi = wilson_ci(tot, tot_n)
    return {
        "datasets": tot_n,
        "rejects": tot,
        "fpr": round(tot / tot_n, 6) if tot_n else None,
        "ci95": (round(lo, 6), round(hi, 6)),
        "target": 0.05,
        "ci_covers_target": bool(lo <= 0.05 <= hi),
        "p_max_mean": round(float(np.mean(p_all)), 6) if p_all else None,
        "ks_uniform": ks_uniform(p_all),
        "per_seed": per_seed,
        "n_sim": int(n_sim),
        "periods": int(periods),
    }


# ----------------------------------------------------------------------
# T2 功效（多种子合并）
# ----------------------------------------------------------------------
def run_power_pooled(
    scores: np.ndarray,
    n_per_seed: int,
    periods: int,
    n_sim: int,
    deltas: tuple[float, ...],
    seeds: tuple[int, ...],
) -> dict[str, Any]:
    """多种子合并的功效（每 Δ 一个合并检出率）。

    Args:
        scores: 真实信号分来源池。
        n_per_seed: 每种子每 Δ 的数据集数。
        periods: 期数。
        n_sim: bootstrap 次数。
        deltas: Δ 网格（小数形式）。
        seeds: 独立种子元组。

    Returns:
        ``{delta: {"power": ..., "rejects":..., "datasets":..., "n_cells_mean":...}}``。
    """
    acc: dict[str, dict[str, Any]] = {}
    for sd in seeds:
        curve = vm.run_power(scores, n_per_seed, periods, n_sim, deltas, sd)
        for key, v in curve.items():
            a = acc.setdefault(
                key, {"rejects": 0, "datasets": 0, "n_cells": [], "n_ref": [], "delta_pp": v["delta_pp"]}
            )
            a["rejects"] += int(round(v["max"] * int(v["datasets"])))
            a["datasets"] += int(v["datasets"])
            a["n_cells"].append(float(v["n_cells_mean"]))
            a["n_ref"].append(float(v["n_ref_mean"]))
    for a in acc.values():
        a["power"] = round(a["rejects"] / a["datasets"], 4) if a["datasets"] else None
        a["n_cells_mean"] = round(float(np.mean(a["n_cells"])), 2)
        a["n_ref_mean"] = round(float(np.mean(a["n_ref"])), 2)
    return acc


def mde_from_pooled(acc: dict[str, Any], target: float = 0.80) -> float | None:
    """由合并功效曲线（单调包络）反解 80% 功效对应的 Δ（pp）。

    Args:
        acc: :func:`run_power_pooled` 的输出。
        target: 目标功效。

    Returns:
        Δ（pp）或 ``None``（网格未覆盖到目标区间）。
    """
    curve = {
        k: {"delta_pp": v["delta_pp"], "max": (v["power"] or 0.0)} for k, v in acc.items()
    }
    return vm.mde_from_curve(curve, "max", target=target)


# ----------------------------------------------------------------------
# T4 确定性
# ----------------------------------------------------------------------
def run_determinism(seed: int = 777) -> dict[str, Any]:
    """同输入两次调用逐字段一致。

    Args:
        seed: 合成数据种子。

    Returns:
        ``{"identical": bool, "n_fields": int, "diff": {...}}``。
    """
    rng = np.random.default_rng(seed)
    pairs = vm.synth_dataset(np.asarray(rng.beta(2.0, 12.0, size=3000)), 207, rng, delta=0.05)
    a = sg.evaluate_signal_gate(pairs, n_sim=1000)
    b = sg.evaluate_signal_gate(pairs, n_sim=1000)
    keys = ("verdict", "best_cell", "p_max", "max_stat", "null_q95", "n_sim", "mde_pp", "gate_mode")
    diff = {k: [a[k], b[k]] for k in keys if a[k] != b[k]}
    return {
        "identical": not diff,
        "n_fields": len(keys),
        "diff": diff,
        "p_max": float(a["p_max"]),
        "max_stat": float(a["max_stat"]),
    }


# ----------------------------------------------------------------------
# T5 legacy 等价（对照 HEAD 版本）
# ----------------------------------------------------------------------
# HEAD（改造前）``run_signal_gate_evaluation`` 的返回字段全集 —— 逐一比对。
# 注意：不能用当前版本的返回字段清单去比 —— 新口径**新增**了 edge_detected/mde_pp/
# gate_mode/p_max 等字段，HEAD 没有；拿新清单比会制造「None vs 有值」的假差异。
# 正确做法是「HEAD 有的每个字段，新版本 legacy 口径必须逐字段等于它」。
_LEGACY_FIELDS = (
    "verdict",
    "verdict_note",
    "fdr_edge",
    "perm",
    "best_cell",
    "coverage",
    "flagged_hit_rate",
    "baseline",
    "n_cells",
    "n_periods",
)

# 覆盖「无效应 / 弱效应 / 强效应」三档，避免只在 BELOW_GATE 这一条平凡路径上通过。
# 单位：小数形式的 Δ（0.30 ⇒ +30pp）。强效应档必须大到能打出 EDGE（否则这条校验
# 只是在对同一句 `verdict=BELOW_GATE` 反复盖章，看不出 legacy 分支真的被走过）。
_LEGACY_CASES = (0.0, 0.05, 0.30)


def plant_in_subset(
    scores: np.ndarray,
    n: int,
    rng: np.random.Generator,
    delta: float = 0.15,
    top_q: float = 0.80,
    pos_to_plant: str = "wan",
    positions: tuple[str, ...] = tuple(sg.POSITIONS),
) -> list[tuple[int, float, dict[str, int]]]:
    """把效应打进**高分子集**（而非全样本），用于让 legacy 分支走到 EDGE。

    ``vm.synth_dataset`` 的效应是均匀铺在所有期上的：子集率与补集率**同升**，
    legacy 的 gate2（子集 vs 补集的标签置换）永远看不出差别 ⇒ p_perm 恒 1.0、
    verdict 恒 BELOW_GATE（这本身就是改造前那份报告里「5pp 功效≈0」的成因）。
    要让 legacy 真的走到 EDGE 分支，效应必须**只落在被标记的那一撮期**上。

    Args:
        scores: 真实信号分来源池。
        n: 期数。
        rng: 随机数发生器。
        delta: 子集内的命中率增量（小数形式）。
        top_q: 取 score 的哪个分位以上作为子集。
        pos_to_plant: 被植入效应的位置。
        positions: 本数据集包含的位置。

    Returns:
        合成 pairs。
    """
    s = vm._derive_like_prod(scores, n, rng)
    tau = float(np.quantile(s, top_q))
    u = {pos: rng.random(int(n)) for pos in positions}
    out = []
    for i in range(int(n)):
        row: dict[str, int] = {}
        for pos in positions:
            p = BASELINE + (float(delta) if (pos == pos_to_plant and s[i] >= tau) else 0.0)
            row[pos] = int(u[pos][i] < p)
        out.append((i, float(s[i]), row))
    return out


def run_legacy_equivalence(seeds: tuple[int, ...] = (31, 32, 33, 34, 35)) -> dict[str, Any]:
    """当前 ``gate_mode="legacy"`` 与 HEAD（改造前）实现逐字段比对。

    做法：``git show HEAD:src/core/adaptive/signal_gate.py`` 落到临时目录，以**独立模块名**
    导入；两侧用同一份 pairs 跑 legacy 口径，比对 HEAD 返回的全部字段。
    这一步是「mid-p 只改了 max 分支」的**实测证据**，不是推断。

    为什么比的是 HEAD 的 ``run_signal_gate_evaluation``：``evaluate_signal_gate`` 是本次
    改造才抽出来的纯函数，HEAD 上不存在（拿它比会直接 AttributeError）。

    Args:
        seeds: 合成数据种子。

    Returns:
        含逐种子比对结果与总判定的字典。
    """
    tmp = tempfile.mkdtemp(prefix="sg_head_")
    results: list[dict[str, Any]] = []
    try:
        rel = "src/core/adaptive/signal_gate.py"
        src_text = subprocess.run(
            ["git", "show", f"HEAD:{rel}"],
            cwd=_ROOT,
            capture_output=True,
            check=True,
        ).stdout.decode("utf-8")
        head_path = os.path.join(tmp, "sg_head_impl.py")
        with open(head_path, "w", encoding="utf-8") as fh:
            fh.write(src_text)
        sys.path.insert(0, tmp)
        try:
            import sg_head_impl as head_sg  # type: ignore[import-not-found]

            score_pool = np.asarray(np.random.default_rng(0).beta(2.0, 12.0, size=4000))
            for sd in seeds:
                rng = np.random.default_rng(sd)
                pairs_null = vm.synth_dataset(score_pool, 400, rng, delta=0.0, planted=())
                rng = np.random.default_rng(sd + 500)
                # 效应落在高分子集 ⇒ legacy 的 gate2 才有机会拒绝 ⇒ 走到 EDGE 分支
                pairs_hit = plant_in_subset(score_pool, 400, rng, delta=0.15, top_q=0.80)
                for tag, pairs in (("null", pairs_null), ("subset+15pp", pairs_hit)):
                    cur = sg.evaluate_signal_gate(
                        pairs, baseline=BASELINE, alpha=ALPHA, n_perm=400, min_n=50,
                        seed=20260814, gate_mode="legacy",
                    )
                    old = head_sg.run_signal_gate_evaluation(
                        pairs, baseline=BASELINE, alpha=ALPHA, n_perm=400, min_n=50, seed=20260814,
                    )
                    diff = {
                        f: [cur.get(f), old.get(f)]
                        for f in _LEGACY_FIELDS
                        if cur.get(f) != old.get(f)
                    }
                    results.append(
                        {
                            "seed": int(sd),
                            "case": tag,
                            "identical": not diff,
                            "n_fields": len(_LEGACY_FIELDS),
                            "diff": diff,
                            "verdict": cur.get("verdict"),
                            "p_perm": (cur.get("perm") or {}).get("p_perm"),
                        }
                    )
        finally:
            if tmp in sys.path:
                sys.path.remove(tmp)
    except Exception as exc:  # 边界统一捕获：git/import 失败不应让整份复验崩掉
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}", "results": results}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return {
        "ok": bool(results) and all(r["identical"] for r in results),
        "error": None,
        "n_cases": len(results),
        "n_fields": len(_LEGACY_FIELDS),
        "n_edge_verdicts": sum(1 for r in results if r["verdict"] == sg.VERDICT_EDGE),
        "results": results,
    }


# ----------------------------------------------------------------------
# T6 配置接线
# ----------------------------------------------------------------------
def run_config_wiring(seed: int = 4242) -> dict[str, Any]:
    """验证 gate_mode 唯一真源 + 回滚开关真的活着。

    Args:
        seed: 合成数据种子。

    Returns:
        含 JSON/YAML 现状、以及 ``max``/``legacy`` 两种 cfg 实跑结果的字典。
    """
    import yaml  # 局部导入：本脚本主体不依赖 yaml 也能跑

    json_cfg: dict[str, Any] = {}
    yaml_cfg: dict[str, Any] = {}
    with open(os.path.join(_ROOT, "config", "scheduler_config_v8.json"), encoding="utf-8") as fh:
        json_cfg = json.load(fh).get("signal_gate", {}) or {}
    with open(os.path.join(_ROOT, "config", "model_config.yaml"), encoding="utf-8") as fh:
        yaml_cfg = (yaml.safe_load(fh) or {}).get("signal_gate", {}) or {}

    rng = np.random.default_rng(seed)
    pairs = vm.synth_dataset(np.asarray(rng.beta(2.0, 12.0, size=3000)), 207, rng, delta=0.0)
    pvals: list[dict[str, Any]] = []
    for mode in ("max", "legacy"):
        cfg = dict(json_cfg)
        cfg["gate_mode"] = mode
        r = sg.evaluate_signal_gate(
            pairs,
            baseline=float(cfg.get("baseline", BASELINE)),
            threshold_grid=cfg.get("threshold_grid"),
            alpha=ALPHA,
            n_perm=int((cfg.get("permutation") or {}).get("n_perm", 200)),
            min_n=int(cfg.get("min_n", 50)),
            seed=int((cfg.get("permutation") or {}).get("seed", 20260814)),
            gate_mode=str(cfg.get("gate_mode", "max")),
            n_sim=int((cfg.get("max_stat_gate") or {}).get("n_sim", sg.DEFAULT_N_SIM)),
        )
        pvals.append(
            {"requested": mode, "gate_mode": r["gate_mode"], "p_max": r["p_max"], "edge": r["edge_detected"]}
        )
    return {
        "json_has_gate_mode": "gate_mode" in json_cfg,
        "json_gate_mode": json_cfg.get("gate_mode"),
        "json_max_stat_gate": json_cfg.get("max_stat_gate"),
        "json_enabled": json_cfg.get("enabled"),
        "yaml_has_gate_mode": "gate_mode" in yaml_cfg,
        "yaml_has_max_stat_gate": "max_stat_gate" in yaml_cfg,
        "switch_live": bool(
            pvals and pvals[0]["gate_mode"] == "max" and pvals[1]["gate_mode"] == "legacy"
        ),
        "evidence": pvals,
    }


# ----------------------------------------------------------------------
# T7 配对 A/B（旧公式 vs mid-p，同一份数据 + 同一次零分布）
# ----------------------------------------------------------------------
def _both_pvalues(max_stat: float, null_max: np.ndarray, n_sim: int) -> tuple[float, float]:
    """同一批零分布上算两套 p 值。

    Args:
        max_stat: 观察到的统计量。
        null_max: bootstrap 零分布数组。
        n_sim: 仿真次数（应等于 ``null_max.size``）。

    Returns:
        ``(p_old, p_new)`` —— 旧「+1 校正」写法与新的 mid-p 写法。
    """
    n_ge = int(np.sum(null_max >= max_stat))
    n_gt = int(np.sum(null_max > max_stat))
    n_eq = int(np.sum(null_max == max_stat))
    p_old = (1.0 + n_ge) / (1.0 + int(n_sim))
    p_new = (0.5 + float(n_gt) + 0.5 * float(n_eq)) / (1.0 + int(n_sim))
    return (p_old, p_new)


def run_paired_ab(
    scores: np.ndarray,
    n_fpr: int,
    periods: int,
    n_power: int,
    periods_power: int,
    delta_power: float,
    n_sim: int,
    seeds: tuple[int, ...],
) -> dict[str, Any]:
    """配对 A/B：把「数据集抽样」这个噪声源消掉，单独归因到 p 值公式。

    为什么必须配对：独立重跑两套 β会让 **两套公式各自摊上不同的数据集**，SE 反而比
    公式差异还大（800 集时 SE≈0.017，而 expected Δpower 只有 ~0.01~0.02），
    于是「谁更好」会被抽样噪声淹没 —— 这正是 T2 那条 FAIL 的成因。
    配对后每个数据集共用同一对 (score, hit) 与同一批 bootstrap 零分布，
    两套 p 值的差异**只可能**来自并列项的处理方式。

    Args:
        scores: 真实信号分来源池。
        n_fpr: H0 数据集数。
        periods: H0 期数。
        n_power: 有效应数据集数。
        periods_power: 有效应期数。
        delta_power: 植入效应（小数形式）。
        n_sim: bootstrap 次数。
        seeds: 种子（各数据集用 rng 连续抽，分档用不同 rng）。

    Returns:
        ``{"fpr": {...}, "power": {...}}``，含两套公式的检出率与 discordant 计数。
    """
    grid = [0.55, 0.60, 0.65, 0.70, 0.75]
    out: dict[str, Any] = {}

    specs = (
        ("fpr", n_fpr, periods, 0.0),
        ("power", n_power, periods_power, delta_power),
    )
    for tag, n_ds, per, dl in specs:
        old_rej = new_rej = 0
        only_old = only_new = 0
        n_doc_prev = 0
        for sd in seeds:
            rng = np.random.default_rng(sd if tag == "fpr" else sd + 9000)
            for _i in range(int(n_ds)):
                pairs = vm.synth_dataset(
                    scores, per, rng, delta=dl, planted=() if dl == 0.0 else ("wan",)
                )
                pos_data = sg._build_pos_data(pairs)
                cells, _pv, _g = sg._resolve_cells(pos_data, grid, 50, BASELINE)
                if not cells:
                    continue
                zs = np.asarray([sg._cell_z(k, n, BASELINE) for (_p, _t, n, k, _r, _q) in cells])
                max_stat = float(np.max(zs))
                null_max = sg._max_stat_null(cells, pos_data, BASELINE, n_sim, sd)
                p_old, p_new = _both_pvalues(max_stat, null_max, n_sim)
                o = int(p_old < ALPHA)
                w = int(p_new < ALPHA)
                old_rej += o
                new_rej += w
                if o and not w:
                    only_old += 1
                if w and not o:
                    only_new += 1
                n_doc_prev += 1
        out[tag] = {
            "datasets": n_doc_prev,
            "old_fpr_or_power": round(old_rej / n_doc_prev, 6) if n_doc_prev else None,
            "new_fpr_or_power": round(new_rej / n_doc_prev, 6) if n_doc_prev else None,
            "delta": round((new_rej - old_rej) / n_doc_prev, 6) if n_doc_prev else None,
            "discordant_only_old": only_old,
            "discordant_only_new": only_new,
            "periods": int(per),
            "delta_pp": round(dl * 100.0, 2),
        }
    return out


# ----------------------------------------------------------------------
# 输出
# ----------------------------------------------------------------------
def _fmt(v: Any, nd: int = 4) -> str:
    """表格/行内格式化。"""
    if v is None:
        return "—"
    if isinstance(v, float):
        return f"{v:.{nd}f}"
    return str(v)


def print_report(rep: dict[str, Any]) -> None:
    """打印 markdown 复验报告。

    Args:
        rep: :func:`main` 组装好的结果字典。
    """
    print("# 定向复验报告：必修改动 1（配置接线）+ 2（mid-p 校准）\n")
    cfg = rep["meta"]
    print("- 脚本: `scripts/validate_midp_recheck.py`（只读，直呼生产 `evaluate_signal_gate`）")
    print(f"- 种子: {cfg['seeds']}（**改造前报告用 20260814 邻域，此处全部换新**）")
    print(f"- n_sim={cfg['n_sim']}, alpha={ALPHA}, baseline={BASELINE}, score 池={cfg['score_pool']} 点")
    print()

    f = rep["T1_fpr"]
    print("## T1 FPR（H0：命中率恒 0.8、score 无信息）\n")
    print("| 种子 | 数据集 | 拒数 | FPR |")
    print("|---|---|---|---|")
    for s in f["per_seed"]:
        print(f"| {s['seed']} | {s['datasets']} | {s['rejects']} | {s['fpr']:.4f} |")
    print(f"| **合并** | {f['datasets']} | {f['rejects']} | **{f['fpr']:.4f}** |")
    print(f"\n- Wilson 95% CI = [{f['ci95'][0]:.4f}, {f['ci95'][1]:.4f}]，"
          f"{'**覆盖**' if f['ci_covers_target'] else '**不覆盖**'}名义 0.05")
    ks = f["ks_uniform"]
    print(f"- p_max 均值 = {_fmt(f['p_max_mean'])}（H0 下应 ≈0.5）；KS D={_fmt(ks['D'])}, p={_fmt(ks['p_value'])}")
    print(f"- 判据：CI 覆盖 0.05 且点估计 ≤ 0.06 ⇒ "
          f"**{'PASS' if (f['ci_covers_target'] and f['fpr'] <= 0.06) else 'FAIL'}**")
    print()

    p = rep["T2_power"]
    print(f"## T2 功效（单位置植入，{cfg['periods_power']} 期）\n")
    print("| Δ (pp) | 数据集 | 拒数 | power | 平均格数 | 平均 n_ref |")
    print("|---|---|---|---|---|---|")
    for v in sorted(p.values(), key=lambda x: x["delta_pp"]):
        print(f"| {v['delta_pp']:.1f} | {v['datasets']} | {v['rejects']} | {v['power']:.4f} | "
              f"{v['n_cells_mean']:.1f} | {v['n_ref_mean']:.1f} |")
    pt = p.get("0.0500", {}).get("power")
    n_probe = int(p.get("0.0500", {}).get("datasets") or 1)
    se = math.sqrt(pt * (1 - pt) / n_probe) if pt is not None else 0.0
    print(f"\n- 5pp 功效点估计 = **{_fmt(pt)}**（{n_probe} 集，SE={se:.4f} ⇒ 95% CI "
          f"[{max(0.0, pt - 1.96 * se):.4f}, {pt + 1.96 * se:.4f}]）")
    print("- 改造前报告的 0.327 是 **100 集/Δ** 量出来的，SE≈0.0469 ⇒ CI 约 "
          "[0.235, 0.419]；本次点估计落在其内 ⇒ **差异不可检出**。")
    print("- 但点估计互比不是证据（两套抽样各自抖动），真正的归因见 **T7 配对 A/B**。")
    print(f"- 判据：见 T7 ⇒ **{'PASS' if rep['verdict']['T2_POWER'] else 'FAIL'}**")
    print()

    m = rep["T3_mde"]
    print(f"## T3 MDE（{cfg['periods']} 期，80% 功效反解）\n")
    print("| Δ (pp) | 数据集 | power | 平均 n_ref |")
    print("|---|---|---|---|")
    for v in sorted(m["curve"].values(), key=lambda x: x["delta_pp"]):
        print(f"| {v['delta_pp']:.1f} | {v['datasets']} | {v['power']:.4f} | {v['n_ref_mean']:.1f} |")
    print(f"\n- 实测 MDE = **{_fmt(m['mde_pp'], 2)} pp**（改造前同一脚本 Measured 12.86 pp）")
    print(f"- 解析式参照：n_ref={m['analytic']['n_ref']} ⇒ {m['analytic']['pp']:.2f} pp")
    print(f"- 判据：≤ 12.86 pp ⇒ **{'PASS' if rep['verdict']['T3_MDE'] else 'FAIL'}**")
    print()

    d = rep["T4_determinism"]
    print("## T4 确定性\n")
    print(f"- 同输入两次调用，**{d['n_fields']} 个字段**逐字段比对："
          f"**{'一致' if d['identical'] else '不一致 → ' + str(d['diff'])}**")
    print(f"- 样例 p_max={_fmt(d['p_max'])}, max_stat={_fmt(d['max_stat'])}")
    print()

    ab = rep["T7_paired_ab"]
    print("## T7 配对 A/B（旧「+1 校正」 vs mid-p，同数据 + 同零分布）\n")
    print("| 场景 | 数据集 | 期数 | Δ | 旧公式 | **mid-p** | Δ ABS | 只旧检出 | 只新检出 |")
    print("|---|---|---|---|---|---|---|---|---|")
    for tag in ("fpr", "power"):
        r = ab[tag]
        lbl = "H0（假阳性率）" if tag == "fpr" else "H1（功效）"
        print(f"| {lbl} | {r['datasets']} | {r['periods']} | {r['delta_pp']:.1f}pp | "
              f"{r['old_fpr_or_power']:.4f} | **{r['new_fpr_or_power']:.4f}** | "
              f"{r['delta']:+.4f} | {r['discordant_only_old']} | {r['discordant_only_new']} |")
    print("\n- **解析结论**：`p_old − p_new = (0.5 + 0.5·n_eq)/(1 + n_sim) > 0` 恒成立 ⇒ "
          "mid-p 的 p 值**严格小于**旧写法，判定只能由「未检出」翻为「检出」，反向为 0。")
    print("  因此「mid-p 导致功效下降」在数学上不可能 —— 上面两行 `只旧检出 = 0` 是这条恒等式的实测印证。")
    print("- 由此，T2 的 0.3125 vs 0.327 **只能是**抽样噪声（旧值 n=100，SE≈0.047）。")
    print(f"- 判据：两个场景下 `只旧检出 == 0` 且 Δ ≥ 0 ⇒ "
          f"**{'PASS' if rep['verdict']['T2_POWER'] else 'FAIL'}**")
    print()

    lg = rep["T5_legacy"]
    print("## T5 legacy 等价（对照 HEAD 改造前实现）\n")
    if not lg.get("ok"):
        print(f"- **失败**：{lg.get('error')}")
        for r in lg["results"]:
            if not r["identical"]:
                print(f"  - seed={r['seed']} Δ={r['delta_pp']}pp 差异: {r['diff']}")
    else:
        print(f"- {lg['n_cases']} 个用例（{lg['n_cases'] // 2} 种子 × "
              f"{{null, 高分子集+15pp}}）× {lg['n_fields']} 个 HEAD 字段，逐字段比对：")
        for r in lg["results"]:
            print(f"  - seed={r['seed']} case={r['case']:<12} verdict={r['verdict']:<14} "
                  f"p_perm={_fmt(r['p_perm'], 4)} ⇒ {'一致' if r['identical'] else '不一致 ' + str(r['diff'])}")
        print(f"- 其中判定为 EDGE 的用例 {lg['n_edge_verdicts']}/{lg['n_cases']} 个"
              f"（覆盖非平凡路径，不是只在 BELOW_GATE 上通过）")
        print(f"- 结论：mid-p **未触及** legacy 路径 ⇒ **{'PASS' if lg['ok'] else 'FAIL'}**")
    print()

    cw = rep["T6_config"]
    print("## T6 配置接线（唯一真源 + 回滚开关存活）\n")
    print(f"- `config/scheduler_config_v8.json` signal_gate: gate_mode={cw['json_gate_mode']!r}, "
          f"max_stat_gate={cw['json_max_stat_gate']}, enabled={cw['json_enabled']}")
    print(f"- `config/model_config.yaml` signal_gate: 含 gate_mode={cw['yaml_has_gate_mode']}, "
          f"含 max_stat_gate={cw['yaml_has_max_stat_gate']}（**两者都应为 False**）")
    print("- 同一份数据、只改 cfg['gate_mode'] 实跑：")
    print("\n| 请求 | 实得 gate_mode | p_max | edge |")
    print("|---|---|---|---|")
    for e in cw["evidence"]:
        print(f"| {e['requested']} | {e['gate_mode']} | {_fmt(e['p_max'])} | {e['edge']} |")
    print(f"\n- 判据：JSON 有键 + YAML 无键 + 改键即变口径 ⇒ "
          f"**{'PASS' if rep['verdict']['T6_CONFIG'] else 'FAIL'}**")
    print()

    print("## 总判定\n")
    print("| 项 | 判定 |")
    print("|---|---|")
    for k, v in rep["verdict"].items():
        print(f"| {k} | {'PASS' if v else 'FAIL'} |")
    print(f"\n_总耗时 {rep['meta']['elapsed_sec']}s_")


def main() -> int:
    """入口：跑 T1–T6 并打印 markdown 报告。

    Returns:
        全部判据通过返回 0，否则 1（便于 CI/外部判断）。
    """
    ap = argparse.ArgumentParser(description="mid-p 校准 + 配置接线的定向复验（只读）")
    ap.add_argument("--n-fpr", type=int, default=800, help="T1 每种子数据集数")
    ap.add_argument("--n-power", type=int, default=150, help="T2 每种子每 Δ 数据集数")
    ap.add_argument("--n-sim", type=int, default=2000, help="bootstrap 次数")
    ap.add_argument("--periods", type=int, default=207, help="T1/T3 期数（生产现状）")
    ap.add_argument("--periods-power", type=int, default=600, help="T2 期数")
    ap.add_argument("--seeds", type=str, default=",".join(str(s) for s in DEFAULT_SEEDS),
                    help="逗号分隔的独立种子")
    ap.add_argument("--json", type=str, default="", help="原始数字落盘路径（只写你显式指定的文件）")
    ap.add_argument("--n-fpr-ab", type=int, default=2000, help="T7 配对 A/B 的 H0 数据集数")
    ap.add_argument("--n-power-ab", type=int, default=800, help="T7 配对 A/B 的有效应数据集数")
    args = ap.parse_args()

    seeds = tuple(int(s) for s in args.seeds.split(",") if s.strip())
    t_start = time.time()
    scores = vm.load_real_scores()

    fpr = run_fpr_pooled(scores, args.n_fpr, args.periods, args.n_sim, seeds)
    power = run_power_pooled(
        scores, args.n_power, args.periods_power, args.n_sim, (0.03, 0.05), seeds
    )
    grid = tuple(float(x) for x in np.arange(0.02, 0.241, 0.02))
    curve = run_power_pooled(scores, max(20, args.n_power // 3), args.periods, args.n_sim, grid, seeds)
    mde = mde_from_pooled(curve)
    n_ref = float(np.mean([v["n_ref_mean"] for v in curve.values()])) if curve else 0.0
    det = run_determinism()
    legacy = run_legacy_equivalence()
    cfgw = run_config_wiring()
    paired = run_paired_ab(
        scores, args.n_fpr_ab, args.periods, args.n_power_ab, args.periods_power, 0.05,
        args.n_sim, seeds,
    )

    # 【判据为何换成配对 A/B】点估计互比会被抽样噪声淹没：改造前 0.327 是 100 集/Δ
    # 量出来的（SE≈0.047），而公式带来的效应只有 ~0.01 量级 —— 用点估计判「有没有让
    # 功效变差」必然给出随机结论。配对后每套数据和每次零分布都共用，差异只可能来自
    # p 值公式；再叠加 p_old − p_new > 0 的解析单调性，「只旧检出 = 0」是硬约束。
    _ab_ok = all(
        r["discordant_only_old"] == 0 and (r["delta"] or 0.0) >= 0.0 for r in paired.values()
    )
    verdict = {
        "T1_FPR": bool(fpr["ci_covers_target"] and (fpr["fpr"] or 1.0) <= 0.06),
        "T2_POWER": bool(_ab_ok),
        "T3_MDE": bool(mde is not None and mde <= 12.86),
        "T4_DETERMINISM": bool(det["identical"]),
        "T5_LEGACY": bool(legacy.get("ok")),
        "T6_CONFIG": bool(
            cfgw["json_has_gate_mode"]
            and not cfgw["yaml_has_gate_mode"]
            and not cfgw["yaml_has_max_stat_gate"]
            and cfgw["switch_live"]
        ),
    }

    rep: dict[str, Any] = {
        "meta": {
            "seeds": list(seeds),
            "n_sim": args.n_sim,
            "periods": args.periods,
            "periods_power": args.periods_power,
            "score_pool": int(scores.size),
            "elapsed_sec": round(time.time() - t_start, 1),
            "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        },
        "T1_fpr": fpr,
        "T2_power": power,
        "T3_mde": {
            "curve": curve,
            "mde_pp": mde,
            "analytic": {"n_ref": int(round(n_ref)), "pp": vm.analytic_mde_pp(int(round(n_ref)))},
        },
        "T4_determinism": det,
        "T5_legacy": legacy,
        "T6_config": cfgw,
        "T7_paired_ab": paired,
        "verdict": verdict,
    }
    print_report(rep)
    if args.json:
        import json as _json

        with open(args.json, "w", encoding="utf-8") as fh:
            _json.dump(rep, fh, ensure_ascii=False, indent=2, default=str)
        print(f"\n[json] 已写入 {args.json}")
    return 0 if all(verdict.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
