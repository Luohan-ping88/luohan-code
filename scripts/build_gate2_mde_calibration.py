#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""门二（admission_gate 符号翻转置换）离线 MDE 校准表生成器 —— ADR-06 W3 离线部分。

用途
----
`src/core/observability/oc_control.py` 中门二的 MDE 目前是闭式折中实现
``2.80*sigma/sqrt(n_nonzero)``（源码内显式标注「待接线」）。设计 §5.4 要求用
**同源**的门二统计量做功率搜索求 MDE；运行时时序预算不允许现场搜索，故改为
**离线预表 + 运行时 O(1) 插值**。本脚本产出该预表。

为什么不能直接用 ``noninferiority_gate.calibrate_gate_null``
------------------------------------------------------------
1. 它用 ``rng.normal(...)`` 合成配对差值（高斯、无零占比、连续支撑），
   与门二真实的「离散 ±1 + 零膨胀」支撑不同源；
2. 它内部对 ``n < N_MIN(50)`` 强制 ``insufficient_sample ⇒ BELOW_GATE``，
   若按 ``n_nonzero``（如 20）传入则恒 BELOW_GATE、power 恒 0。

故本脚本自建**离散全向量合成**：长度 ``n_total``、其中恰好 ``m`` 个元素取 ±1、
其余为 0；内部仍调 ``admission_gate.adjudicate``（⇒ 与门二同源）。

算法（严格照做，保证可复现）
---------------------------
对每个 m（非零数）：
  * 合成向量长度 ``n_total = max(300, m)``，恰好 m 个元素 ∈ {−1,+1}，
    ``P(+1) = (1+δ)/2``，其余 0；
  * ``power(δ)`` = n_trials 轮中 ``adjudicate({"paired_diffs": vec, "n": n_total,
    "n_perm": 200, "seed": seed + t})[0] == "EDGE_DETECTED"`` 的比例；
  * 对 δ ∈ [0,1] 做 ``iters`` 次二分，求 ``power(δ) ≈ target_power``，返回 ``hi``。
  * **每次进入一个新 δ 评估前重置** ``rng = numpy.random.default_rng(seed)``，
    使各 δ 用同一条随机流的不同阈值切分 ⇒ 功率曲线单调耦合、二分稳定，
    且整体逐值可复现（同参数两次运行必须逐值一致）。

n_total 不变性检验（1-D 表的关键依据）
------------------------------------
符号翻转置换的标准化统计量 ``t = S/(σ_all·√n_total)`` 中，稀释因子 ``m/n_total``
与分母 ``√n_total`` 相消 ⇒ δ* 只依赖 m、与 n_total 近似无关（理论 ``t ≈ δ·√m``，
故 ``k = δ*·√m`` 近似常数）。脚本对 m=20 分别用 ``n_total=300`` 与 ``n_total=60``
各跑一遍并报告相对差；若差异很大则如实报告（不掩盖），必要时加大 n_trials 复核。

纪律
----
* 不 import ``monitor.pl5_guard`` / ``monitor.pl5_keepalive``。
* 纯离线计算，只写表文件（幂等覆盖）；不改仓库任何其它文件；不 git 提交。

用法
----
    F:/PL5/venv/Scripts/python.exe scripts/build_gate2_mde_calibration.py
    ... [--out <path>] [--seed <int>]
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

# ---------------------------------------------------------------------------
# 常量（与需求文档逐字对齐）
# ---------------------------------------------------------------------------
DEFAULT_OUT = Path("logs") / "oc_apply_cheap" / "gate2_mde_calibration.json"

APPROACH_VERSION = "gate2_discrete_pm1_v1"
SUPPORT = "discrete_pm1"
SIGMA_REF = 1.0
N_PERM = 200
N_TRIALS = 300
ITERS = 8
DEFAULT_SEED = 20261016
TARGET_POWER = 0.80

# m 网格（整数）
GRID = [5, 8, 10, 15, 20, 30, 40, 60, 80, 100, 150, 200, 250, 300]

# n_total = max(N_TOTAL_FLOOR, m)；floor=300 使 n_total >= N_MIN(50)，避免
# 误触 insufficient_sample（N_MIN=50）而把 power 恒压为 0。
N_TOTAL_FLOOR = 300

# n_total 不变性检验参数
INVAR_M = 20
INVAR_N_SMALL = 60   # >= N_MIN(50)
INVAR_N_LARGE = 300

VERDICT_EDGE = "EDGE_DETECTED"


def _repo_root() -> Path:
    """脚本位于 <repo>/scripts/ 下 ⇒ 仓库根 = 上两级。"""
    return Path(__file__).resolve().parents[1]


def _load_adjudicate():
    """惰性、显式注入仓库根后导入门二裁决函数（与生产同源）。

    禁止 import monitor.pl5_guard / monitor.pl5_keepalive —— 本脚本不触碰它们。
    """
    root = str(_repo_root())
    if root not in sys.path:
        sys.path.insert(0, root)
    from src.core.self_learn_guidance.admission_gate import adjudicate  # noqa: E402

    return adjudicate


def _synth_vector(rng: np.random.Generator, n_total: int, m: int, delta: float) -> np.ndarray:
    """合成一条离散全向量：长度 n_total，恰好 m 个位置取 ±1（P(+1)=(1+δ)/2），其余 0。

    抽样顺序固定（先 choice 选位置、后 random 定符号），保证逐值可复现。
    """
    vec = np.zeros(int(n_total), dtype=float)
    idx = rng.choice(int(n_total), size=int(m), replace=False)
    p_plus = (1.0 + float(delta)) / 2.0
    signs = np.where(rng.random(int(m)) < p_plus, 1.0, -1.0)
    vec[idx] = signs
    return vec


def power(
    delta: float,
    m: int,
    n_total: int,
    adjudicate,
    *,
    n_trials: int = N_TRIALS,
    n_perm: int = N_PERM,
    seed: int = DEFAULT_SEED,
):
    """在给定 δ 下实测 EDGE_DETECTED 比例。

    **每次调用前重置 rng = default_rng(seed)**（新 δ 评估即新调用 ⇒ 满足需求）。
    返回 ``(power, hits)``。
    """
    rng = np.random.default_rng(int(seed))
    hits = 0
    for t in range(int(n_trials)):
        vec = _synth_vector(rng, n_total, m, delta)
        verdict, _ev = adjudicate(
            {
                "paired_diffs": vec.tolist(),
                "n": int(n_total),
                "n_perm": int(n_perm),
                "seed": int(seed) + t,
            }
        )
        if verdict == VERDICT_EDGE:
            hits += 1
    return hits / float(n_trials), hits


def solve_mde(
    m: int,
    n_total: int,
    adjudicate,
    *,
    n_trials: int = N_TRIALS,
    n_perm: int = N_PERM,
    iters: int = ITERS,
    seed: int = DEFAULT_SEED,
    target_power: float = TARGET_POWER,
):
    """二分求 ``power(δ) ≈ target_power`` 的最小 δ（返回 hi）。

    单调假设：δ↑ ⇒ 信号↑ ⇒ power↑。每次评估内部重置 rng ⇒ 曲线确定、可复现。
    返回 ``(delta, power_at_hi, hits_at_hi)``。
    """
    lo, hi = 0.0, 1.0
    power_at_hi, hits_at_hi = None, None
    for _ in range(int(iters)):
        mid = 0.5 * (lo + hi)
        p, hits = power(
            mid, m, n_total, adjudicate,
            n_trials=n_trials, n_perm=n_perm, seed=seed,
        )
        if p >= float(target_power):
            hi = mid
            power_at_hi, hits_at_hi = p, hits
        else:
            lo = mid
    return hi, power_at_hi, hits_at_hi


def main(argv=None):
    ap = argparse.ArgumentParser(description="门二离线 MDE 校准表生成器（ADR-06 W3）")
    ap.add_argument("--out", default=None, help="输出 JSON 路径（缺省 logs/oc_apply_cheap/gate2_mde_calibration.json）")
    ap.add_argument("--seed", type=int, default=DEFAULT_SEED, help=f"RNG 种子（缺省 {DEFAULT_SEED}）")
    args = ap.parse_args(argv)

    t0 = time.time()
    seed = int(args.seed)
    root = _repo_root()
    out_path = Path(args.out) if args.out else (root / DEFAULT_OUT)
    if not out_path.is_absolute():
        out_path = root / out_path

    adjudicate = _load_adjudicate()

    print(f"[gate2-mde] repo={root}")
    print(f"[gate2-mde] out={out_path}")
    print(f"[gate2-mde] params: n_trials={N_TRIALS} iters={ITERS} n_perm={N_PERM} "
          f"seed={seed} target_power={TARGET_POWER}")

    mde: dict[int, float] = {}
    kvals: dict[int, float] = {}

    for m in GRID:
        n_total = max(N_TOTAL_FLOOR, int(m))
        ts = time.time()
        delta, p_hi, hits = solve_mde(
            m, n_total, adjudicate,
            n_trials=N_TRIALS, n_perm=N_PERM, iters=ITERS,
            seed=seed, target_power=TARGET_POWER,
        )
        mde[int(m)] = float(delta)
        kvals[int(m)] = float(delta * (int(m) ** 0.5))
        print(
            f"[gate2-mde] m={m:<4d} n_total={n_total:<4d} "
            f"delta*={delta:.6f} k=delta*sqrt(m)={kvals[int(m)]:.6f} "
            f"power@hi={p_hi if p_hi is None else round(p_hi, 4)}({hits}/{N_TRIALS}) "
            f"dt={time.time() - ts:.2f}s"
        )

    # ---- n_total 不变性检验（m=20，n=300 vs n=60）----
    ts = time.time()
    d_large, p_large, h_large = solve_mde(
        INVAR_M, INVAR_N_LARGE, adjudicate,
        n_trials=N_TRIALS, n_perm=N_PERM, iters=ITERS,
        seed=seed, target_power=TARGET_POWER,
    )
    d_small, p_small, h_small = solve_mde(
        INVAR_M, INVAR_N_SMALL, adjudicate,
        n_trials=N_TRIALS, n_perm=N_PERM, iters=ITERS,
        seed=seed, target_power=TARGET_POWER,
    )
    denom = d_large if d_large > 0 else 1.0
    rel_diff = abs(d_large - d_small) / denom
    print(
        f"[gate2-mde] invariance m={INVAR_M}: "
        f"delta*(n{INVAR_N_LARGE})={d_large:.6f} (power@hi={p_large if p_large is None else round(p_large,4)}) "
        f"delta*(n{INVAR_N_SMALL})={d_small:.6f} (power@hi={p_small if p_small is None else round(p_small,4)}) "
        f"rel_diff={rel_diff:.4%}  [rel to n{INVAR_N_LARGE}] dt={time.time() - ts:.2f}s"
    )
    if rel_diff > 0.10:
        print(f"[gate2-mde][WARN] rel_diff={rel_diff:.4%} > 10%：与理论预期（δ* 与 n_total 近似无关）"
              f"偏离较大，建议加大 n_trials 复核（如实报告，不掩盖）。")

    runtime_s = time.time() - t0
    computed_at = datetime.now(timezone.utc).astimezone().isoformat()

    table = {
        "approach_version": APPROACH_VERSION,
        "support": SUPPORT,
        "sigma_ref": SIGMA_REF,
        "n_perm": N_PERM,
        "n_trials": N_TRIALS,
        "iters": ITERS,
        "seed": seed,
        "target_power": TARGET_POWER,
        "computed_at": computed_at,
        "n_total_used": N_TOTAL_FLOOR,
        "grid": [int(x) for x in GRID],
        "mde_sigma1": {str(int(m)): float(mde[int(m)]) for m in GRID},
        "k": {str(int(m)): float(kvals[int(m)]) for m in GRID},
        "invariance_check": {
            "m": INVAR_M,
            "mde_n300": float(d_large),
            "mde_n60": float(d_small),
            "rel_diff": float(rel_diff),
        },
        "runtime_s": round(float(runtime_s), 3),
    }

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(table, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    size = out_path.stat().st_size
    print(f"[gate2-mde] wrote {out_path} ({size} bytes) in {runtime_s:.2f}s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
