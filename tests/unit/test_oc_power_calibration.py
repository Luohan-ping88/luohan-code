"""OC 双门功效校准（设计 §5.3 落项，2026-10-14 补）。

对齐 `design-oc-dual-gate-full-interception-2026-10-14.md` §5.3：
    - **前置断言**：`check_reachability(1, n_perm)[0] is True`（否则分辨率地板使 EDGE 结构不可达，
      测 power 无意义）；
    - **(a) Type-I**：H0（δ=0）合成差，实测 α̂ 的 95% Wilson CI 必须**覆盖**名义 α=0.05，
      且 ≤3σ 带上限（防"反保守"）；
    - **(b) Power**：随 δ、n 单调增长；**MDE_measured 须落在解析值**
      `(z_{1-α/2}+z_{1-β})·σ/√n` 的 **[0.7, 1.4] 倍**内（z=2.80 与 oc_control 同源）。

口径纪律：
    * 统计量与被调函数**全部复用生产实现**（`admission_gate.adjudicate` /
      `oc_control._Z_POWER_080`），本文件不复制门逻辑；
    * 随机数用**固定种子** ⇒ 结果确定，不做"种子上浮"式掩饰，也不制造 flaky；
    * 标 `slow` + `performance`（夜间非阻塞档），但断言有牙齿（区间越线即红）。

未覆盖（属 §5.3 夜间档遗留）：(c) AR(1) 相关序列的 n_eff / 分层 FDR 无 α 漂移验证 —— 需先有
`n_eff` 口径落地；本文件不假装已覆盖，避免"锁在但锁空"。
"""

from __future__ import annotations

import math
import random

import pytest

from src.core.self_learn_guidance.admission_gate import (
    N_MIN,
    N_PERM_MIN,
    N_PERM_RUN,
    adjudicate,
    check_reachability,
)
from src.core.observability.oc_control import _Z_POWER_080

ALPHA = 0.05
TARGET_POWER = 0.80
N_OBS = 100          # 每轮合成样本量（≥ N_MIN）
N_TRIALS_TYPE1 = 400  # Type-I 轮数（δ=0）
N_TRIALS_POWER = 200  # 功效曲线轮数
SEED = 20261014


def _wilson_ci(k: int, n: int, z: float = 1.959964) -> tuple[float, float]:
    """Wilson 得分区间（小样本下比正态近似可靠）。"""
    if n <= 0:
        return (0.0, 1.0)
    p = k / n
    denom = 1.0 + z * z / n
    center = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return (max(0.0, center - half), min(1.0, center + half))


def _synthetic_diffs(delta: float, n: int, rng: random.Random) -> list[float]:
    """合成配对差：±1 以概率 (1±δ)/2 取值 ⇒ E[x]=δ、σ≈1（与门二的 {−1,0,+1} 离散族同型）。"""
    p_pos = (1.0 + delta) / 2.0
    return [1.0 if rng.random() < p_pos else -1.0 for _ in range(n)]


def _reject_rate(delta: float, trials: int, rng: random.Random) -> float:
    hits = 0
    for _ in range(trials):
        verdict, _ev = adjudicate({"paired_diffs": _synthetic_diffs(delta, N_OBS, rng)})
        hits += int(verdict == "EDGE_DETECTED")
    return hits / trials


def test_reachability_precondition():
    """§5.3 前置：分辨率地板不得让 EDGE 结构不可达（否则后续 power 断言无意义）。"""
    assert N_MIN == 50 and N_PERM_MIN >= 200
    ok_run, note_run = check_reachability(1, N_PERM_RUN)[:2]
    assert ok_run is True, f"n_perm={N_PERM_RUN} 下 EDGE 结构不可达: {note_run}"
    ok_min, note_min = check_reachability(1, N_PERM_MIN)[:2]
    assert ok_min is True, f"n_perm={N_PERM_MIN}（下限）下 EDGE 结构不可达: {note_min}"


@pytest.mark.slow
@pytest.mark.performance
def test_type1_error_rate_covers_nominal_alpha():
    """(a) H0 下 α̂ 的 95% Wilson CI 覆盖名义 α=0.05，且不越过 3σ 带上限（防反保守）。"""
    rng = random.Random(SEED)
    hits = 0
    for _ in range(N_TRIALS_TYPE1):
        verdict, _ev = adjudicate({"paired_diffs": _synthetic_diffs(0.0, N_OBS, rng)})
        hits += int(verdict == "EDGE_DETECTED")
    alpha_hat = hits / N_TRIALS_TYPE1
    lo, hi = _wilson_ci(hits, N_TRIALS_TYPE1)
    band_high = ALPHA + 3.0 * math.sqrt(ALPHA * (1 - ALPHA) / N_TRIALS_TYPE1)

    assert lo <= ALPHA <= hi, (
        f"α̂={alpha_hat:.4f} 的 95% Wilson CI=[{lo:.4f},{hi:.4f}] 未覆盖名义 α={ALPHA}"
    )
    assert alpha_hat <= band_high, (
        f"α̂={alpha_hat:.4f} 越过 3σ 带上限 {band_high:.4f} ⇒ 门反保守（Type-I 膨胀）"
    )


@pytest.mark.slow
@pytest.mark.performance
def test_power_curve_monotone_and_mde_within_analytic_band():
    """(b) 功效随 δ 单调增长；MDE_measured（power≈0.8 的 δ）落在解析值 [0.7,1.4]× 内。"""
    analytic_mde = _Z_POWER_080 * 1.0 / math.sqrt(N_OBS)  # σ≈1（±1 离散族）
    rng = random.Random(SEED + 1)

    # —— 单调性（粗网格；允许 ±1 个样本的抽样抖动，用非递减判定） ——
    grid = [0.0, 0.15, 0.30, 0.60]
    rates = [_reject_rate(d, N_TRIALS_POWER, rng) for d in grid]
    for a, b, ra, rb in zip(grid, grid[1:], rates, rates[1:]):
        assert rb >= ra - 0.02, f"功效非单调：δ={a}->{b} 时 {ra:.3f}->{rb:.3f}"
    assert rates[-1] >= 0.80, f"δ={grid[-1]} 处功效仍只有 {rates[-1]:.3f}（<0.8）"

    # —— MDE_measured：在 [0, 0.6] 上二分到 power≈0.8 ——
    lo_d, hi_d = 0.05, 0.60
    for _ in range(6):
        mid = (lo_d + hi_d) / 2.0
        if _reject_rate(mid, N_TRIALS_POWER, rng) >= TARGET_POWER:
            hi_d = mid
        else:
            lo_d = mid
    mde_measured = hi_d
    ratio = mde_measured / analytic_mde
    assert 0.7 <= ratio <= 1.4, (
        f"MDE_measured={mde_measured:.4f} 偏离解析值 {analytic_mde:.4f} 的 [0.7,1.4]× "
        f"（实际 {ratio:.2f}×）⇒ 功效口径与解析式不同源"
    )


@pytest.mark.slow
@pytest.mark.performance
def test_sample_size_shrinks_mde():
    """边界：n 越大，能检出的最小 δ 越小（MDE∝1/√n）—— 防"门只对超大效应灵敏"的静默退化。"""
    rng = random.Random(SEED + 2)
    delta, p_small, p_large = 0.20, 0.0, 0.0
    n_small, n_large = N_MIN, N_MIN * 4
    trials = 120

    def _rate(n: int) -> float:
        hits = 0
        for _ in range(trials):
            p_pos = (1.0 + delta) / 2.0
            xs = [1.0 if rng.random() < p_pos else -1.0 for _ in range(n)]
            verdict, _ev = adjudicate({"paired_diffs": xs})
            hits += int(verdict == "EDGE_DETECTED")
        return hits / trials

    p_small = _rate(n_small)
    p_large = _rate(n_large)
    assert p_large > p_small, (
        f"同一 δ={delta} 下 n={n_large} 的功效({p_large:.3f}) 未超过 n={n_small}({p_small:.3f})"
    )
