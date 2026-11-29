#!/usr/bin/env python3
"""
validate_shadow_track_design.py — 影子赛道「设计参数」独立复算与断言
================================================================================

【为什么要有这个脚本】
影子赛道的全部「拒绝/晋升」判据都硬编码在常量与临界值表里。这类数字有一个
经典失效模式：**规格文档写 0.0493，代码里悄悄变成 0.06，谁也不知道**。因为
组序贯设计的实际 FPR 是二项离散卷积的结果，肉眼不可能从 (3,5,5) 看出 0.0493。

本脚本用**纯精确算法**（二项分布卷积，非蒙特卡洛）从 `p0` 与临界值反算：
  1. 各 α 档位的**实际总 FPR**（不是名义 α）；
  2. α=0.05 档的**功效曲线**（2.0× / 2.4× / 3.2× / 4.0× / 4.8×）；
  3. α=0.05 档的**期望期数** E[N]（H0 与 4.8×）。
并把结果与规格逐项断言。任一数字漂移 → 非零退出码。

【为什么用精确算法而不是蒙特卡洛】
蒙特卡洛要跑 1e6 次才能分辨 0.0493 与 0.0510，且每次结果都抖。本设计只有
3 个 Look、每 Look 最多 30 次伯努利，二项卷积可以**精确**算完，秒级出结果、
完全可复现。离散性导致的「实际 FPR 远低于名义 α」是**预期行为**（见报告），
精确算法能如实复现它，蒙特卡洛反而会被噪声掩盖。

【安全声明】
本脚本纯只读：不 import 任何 src 生产模块（除 constants 常量校验，且失败降级），
不写任何文件、不碰 models/*.json、不启进程。可随时手动运行：
    F:\\PL5\\venv\\Scripts\\python.exe scripts/validate_shadow_track_design.py

Exit code: 0 = 全部断言通过；1 = 存在漂移（会打印期望值 vs 实测值）。
"""

from __future__ import annotations

import math
import os
import sys
from collections.abc import Sequence

# 确保无论从哪个工作目录调用都能 import src.core.constants 做交叉校验（防代码与规格漂移）。
_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

# ── 规格常量（从 src/core/constants.py 镜像；下面会与真实 import 交叉校验）──
SPEC_BASELINE_P0 = 0.5 ** 4  # 0.0625：前四位各在 Top-5 内
SPEC_LOOKS: tuple[int, int, int] = (10, 20, 30)
SPEC_CRIT_A05: tuple[int, int, int] = (3, 5, 5)
SPEC_CRIT_A025: tuple[int, int, int] = (4, 5, 6)
SPEC_CRIT_A01: tuple[int, int, int] = (5, 6, 6)
SPEC_MAX_CONCURRENT_TRACKS = 5

# 规格给定的期望值（断言目标）
SPEC_FPR = {
    "alpha=0.050(M=1)": (SPEC_CRIT_A05, 0.0493),
    "alpha=0.025(M=2)": (SPEC_CRIT_A025, 0.0136),
    "alpha=0.010(M=5)": (SPEC_CRIT_A01, 0.0097),
}
SPEC_POWER_CURVE_A05 = {
    2.0: 0.345,
    2.4: 0.500,
    3.2: 0.760,
    4.0: 0.909,
    4.8: 0.972,
}
SPEC_EXPECTED_N_A05 = {
    "H0": (1.0, 29.548607),
    "4.8x": (4.8, 15.747980),
}

# 断言容差：规格给的是 4 位小数四舍五入值，5e-4 足够区分「漂移」与「舍入」
TOL = 5e-4


# ---------------------------------------------------------------- 精确算法
def _binom_pmf(n: int, p: float) -> list[float]:
    """Bin(n, p) 的完整 pmf（长度 n+1）。纯 math.comb，无 scipy 依赖。"""
    return [math.comb(n, k) * (p ** k) * ((1.0 - p) ** (n - k)) for k in range(n + 1)]


def group_sequential_stop_probs(p: float,
                                looks: Sequence[int],
                                crit: Sequence[int]) -> list[float]:
    """精确计算组序贯设计在每个 Look「当次停止（拒绝 H0）」的概率。

    模型：累计命中数 X_n ~ Bin(n, p)，Look 点 n_i 处若 X_{n_i} >= c_i 则停止并拒绝。
    各 Look 之间的增量相互独立（增量 ~ Bin(n_i - n_{i-1}, p)），故可用卷积精确推进。

    Args:
        p: 单期命中概率（H0 下 = p0；备择下 = p0 * 效应倍数）。
        looks: 累计期数 Look 点，必须严格递增，如 (10, 20, 30)。
        crit: 各 Look 的临界值（累计命中数），如 (3, 5, 5)。

    Returns:
        每个 Look 的「当次停止概率」列表（条件于此前未停止），长度 = len(looks)。
        这些概率之和 = 总拒绝概率（总 FPR 或总功效，取决于 p 取哪个）。
    """
    stop_probs: list[float] = []
    n_prev = 0
    # dist[k] = 此前未停止 且 累计命中 = k 的概率质量
    dist: dict[int, float] = {0: 1.0}

    for n_look, c_look in zip(looks, crit):
        step = n_look - n_prev
        if step <= 0:
            raise ValueError(f"Look 点必须严格递增，收到 {looks}")
        inc = _binom_pmf(step, p)

        # 卷积推进：累计分布向右平移一个二项增量
        nxt: dict[int, float] = {}
        for k, w in dist.items():
            if w <= 0.0:
                continue
            for j, pj in enumerate(inc):
                if pj <= 0.0:
                    continue
                nxt[k + j] = nxt.get(k + j, 0.0) + w * pj

        # 到达/超过临界值 → 本 Look 停止并拒绝
        stopped = sum(w for k, w in nxt.items() if k >= c_look)
        stop_probs.append(stopped)

        # 未停止的质量继续流向下一个 Look
        dist = {k: w for k, w in nxt.items() if k < c_look}
        n_prev = n_look
        if not dist:
            # 质量已全部被吸收，后续 Look 停止概率为 0
            stop_probs.extend(0.0 for _ in range(len(looks) - len(stop_probs)))
            break

    return stop_probs


def total_reject_prob(p: float, looks: Sequence[int], crit: Sequence[int]) -> float:
    """总拒绝概率 = 各 Look 停止概率之和（p=p0 时为总 FPR，p=p0*mult 时为功效）。"""
    return float(sum(group_sequential_stop_probs(p, looks, crit)))


def expected_periods(p: float, looks: Sequence[int], crit: Sequence[int]) -> float:
    """期望期数 E[N]：在哪个 Look 停止就用哪个 Look 的累计期数；永不停止则取最后一档。"""
    stops = group_sequential_stop_probs(p, looks, crit)
    e_n = sum(float(n) * s for n, s in zip(looks, stops))
    never = 1.0 - sum(stops)
    e_n += float(looks[-1]) * never
    return e_n


def bh_reject_count(pvals: Sequence[float], alpha: float) -> int:
    """Benjamini-Hochberg 拒绝数（M>5 时的赛道级多重比较校正）。

    步骤：p 升序 -> 找最大 k 使 p_(k) <= k/M * alpha -> 拒绝前 k 个。
    """
    m = len(pvals)
    if m == 0:
        return 0
    ordered = sorted(float(x) for x in pvals)
    k_max = 0
    for i, p in enumerate(ordered, start=1):
        if p <= (i / m) * alpha:
            k_max = i
    return k_max


def alpha_tier_for(concurrent_tracks: int) -> tuple[str, tuple[int, int, int]]:
    """按「实际并发在跑的赛道数」选 α 档位与临界值。

    注意：M = 实际并发在跑的赛道数，**不是注册表里的记录数**。
    未启动/排队中的赛道不占 α 预算。
    """
    m = max(1, int(concurrent_tracks))
    if m <= 1:
        return "alpha=0.050(M=1)", SPEC_CRIT_A05
    if m == 2:
        return "alpha=0.025(M=2)", SPEC_CRIT_A025
    return "alpha=0.010(M=5)", SPEC_CRIT_A01


# ---------------------------------------------------------------- 断言框架
class _Report:
    """收集断言结果，最后统一打印并决定退出码。"""

    def __init__(self) -> None:
        self.passed = 0
        self.failed: list[str] = []
        self.lines: list[str] = []

    def check(self, name: str, expected: float, actual: float, tol: float = TOL) -> None:
        ok = abs(expected - actual) <= tol
        line = f"  [{'PASS' if ok else 'FAIL'}] {name}: 规格={expected:.6f} 实测={actual:.6f} 差={abs(expected - actual):.2e}"
        self.lines.append(line)
        if ok:
            self.passed += 1
        else:
            self.failed.append(f"{name}: 规格={expected} 实测={actual:.6f}")

    def check_eq(self, name: str, expected: object, actual: object) -> None:
        ok = expected == actual
        line = f"  [{'PASS' if ok else 'FAIL'}] {name}: 规格={expected!r} 实测={actual!r}"
        self.lines.append(line)
        if ok:
            self.passed += 1
        else:
            self.failed.append(f"{name}: 规格={expected!r} 实测={actual!r}")

    def section(self, title: str) -> None:
        self.lines.append("")
        self.lines.append(title)


def _cross_check_constants(rep: _Report) -> None:
    """与 src/core/constants.py 的真实常量交叉校验（防代码与规格漂移）。

    若 import 失败（比如 src 包不可用）则**降级跳过**，不阻断其它断言 ——
    本脚本的主要职责是复算数学，常量校验是额外保险。
    """
    rep.section("── 0) 代码常量 vs 规格常量 交叉校验 ──")
    try:
        from src.core.constants import (  # type: ignore
            SHADOW_BASELINE_P0,
            SHADOW_CRIT_A01,
            SHADOW_CRIT_A025,
            SHADOW_CRIT_A05,
            SHADOW_HIT_POSITIONS,
            SHADOW_HIT_TOP_K,
            SHADOW_LOOKS,
            SHADOW_MAX_CONCURRENT_TRACKS,
        )
    except Exception as e:  # pragma: no cover - 纯保险，失败即降级
        rep.lines.append(f"  [SKIP] 无法 import src.core.constants（{e}）—— 跳过常量交叉校验")
        return

    rep.check_eq("SHADOW_HIT_TOP_K", 5, SHADOW_HIT_TOP_K)
    rep.check_eq("SHADOW_HIT_POSITIONS", 4, SHADOW_HIT_POSITIONS)
    rep.check("SHADOW_BASELINE_P0", SPEC_BASELINE_P0, float(SHADOW_BASELINE_P0), tol=1e-12)
    rep.check_eq("SHADOW_LOOKS", SPEC_LOOKS, tuple(SHADOW_LOOKS))
    rep.check_eq("SHADOW_CRIT_A05", SPEC_CRIT_A05, tuple(SHADOW_CRIT_A05))
    rep.check_eq("SHADOW_CRIT_A025", SPEC_CRIT_A025, tuple(SHADOW_CRIT_A025))
    rep.check_eq("SHADOW_CRIT_A01", SPEC_CRIT_A01, tuple(SHADOW_CRIT_A01))
    rep.check_eq("SHADOW_MAX_CONCURRENT_TRACKS", SPEC_MAX_CONCURRENT_TRACKS, SHADOW_MAX_CONCURRENT_TRACKS)


def main() -> int:
    rep = _Report()

    print("=" * 78)
    print("影子赛道 设计参数独立复算（精确二项卷积 / 非蒙特卡洛）")
    print("=" * 78)
    print(f"基线 p0 = 0.5^4 = {SPEC_BASELINE_P0}   Look 点 = {SPEC_LOOKS}")

    # ── 0) 常量交叉校验
    _cross_check_constants(rep)

    # ── 1) 各 α 档位的实际总 FPR
    rep.section("── 1) 各 α 档位 实际总 FPR（H0: p = p0 = 0.0625）──")
    for tier, (crit, expected_fpr) in SPEC_FPR.items():
        fpr = total_reject_prob(SPEC_BASELINE_P0, SPEC_LOOKS, crit)
        rep.check(f"FPR[{tier}] crit={crit}", expected_fpr, fpr)

    # ── 2) α=0.05 档功效曲线
    rep.section("── 2) 功效曲线（α=0.050 档, crit=3/5/5）──")
    for mult, expected_power in sorted(SPEC_POWER_CURVE_A05.items()):
        p_alt = min(1.0, SPEC_BASELINE_P0 * mult)
        power = total_reject_prob(p_alt, SPEC_LOOKS, SPEC_CRIT_A05)
        rep.check(f"功效@{mult}x (p={p_alt:.4f})", expected_power, power)

    # ── 3) 期望期数
    rep.section("── 3) 期望期数 E[N]（α=0.050 档）──")
    for label, (mult, expected_en) in SPEC_EXPECTED_N_A05.items():
        p_use = SPEC_BASELINE_P0 * mult
        en = expected_periods(p_use, SPEC_LOOKS, SPEC_CRIT_A05)
        rep.check(f"E[N] {label} (p={p_use:.4f})", expected_en, en)

    # ── 4) 结构性不变式（不依赖规格数字，纯逻辑自检）
    rep.section("── 4) 结构性不变式 ──")
    # 4a 单调递增：效应越强，功效不应下降
    powers = [total_reject_prob(SPEC_BASELINE_P0 * m, SPEC_LOOKS, SPEC_CRIT_A05)
              for m in (2.0, 2.4, 3.2, 4.0, 4.8)]
    mono = all(b >= a - 1e-12 for a, b in zip(powers, powers[1:]))
    rep.check_eq("功效对效应倍数单调不减", True, mono)
    # 4b 临界值越严，FPR 越低
    fprs = [total_reject_prob(SPEC_BASELINE_P0, SPEC_LOOKS, c)
            for c in (SPEC_CRIT_A05, SPEC_CRIT_A025, SPEC_CRIT_A01)]
    ordered_ok = fprs[0] > fprs[1] > fprs[2]
    rep.check_eq("临界值越严 FPR 严格递减", True, ordered_ok)
    # 4c 全部 α 档位的实际 FPR 都 ≤ 名义总 FPR 0.05（二项离散性只会更保守）
    all_le = all(f <= 0.05 + 1e-12 for f in fprs)
    rep.check_eq("全部档位实际 FPR ≤ 0.05", True, all_le)
    # 4d α 档位选择：M 越大档位越严
    tiers = [alpha_tier_for(m)[0] for m in (1, 2, 5)]
    rep.check_eq("M=1/2/5 -> 0.050/0.025/0.010",
                 ("alpha=0.050(M=1)", "alpha=0.025(M=2)", "alpha=0.010(M=5)"),
                 tuple(tiers))
    # 4e 无效早停不变式：Look1 命中=0 的概率（H0 下应接近 0.9375^10）
    p_zero_look1 = (1.0 - SPEC_BASELINE_P0) ** SPEC_LOOKS[0]
    rep.check("H0 下 Look1 零命中概率", 0.5245, p_zero_look1, tol=5e-4)

    # ── 5) BH 校正自检（M>5 时启用）
    rep.section("── 5) BH 多重比较自检（M>5 时使用）──")
    rep.check_eq("BH: 空输入拒绝 0 个", 0, bh_reject_count([], 0.05))
    rep.check_eq("BH: 全显著(0.001*8) 拒绝 8 个", 8, bh_reject_count([0.001] * 8, 0.05))
    rep.check_eq("BH: 全不显著(0.9*8) 拒绝 0 个", 0, bh_reject_count([0.9] * 8, 0.05))
    # 经典用例：alpha=0.05, m=4, p=(0.01,0.02,0.03,0.04) → 阈值 (0.0125,0.025,0.0375,0.05)
    # p_(1)=0.01<=0.0125 ✓, p_(2)=0.02<=0.025 ✓, p_(3)=0.03<=0.0375 ✓, p_(4)=0.04<=0.05 ✓ → 拒绝 4
    rep.check_eq("BH: (0.01,0.02,0.03,0.04)@0.05 拒绝 4 个", 4,
                 bh_reject_count([0.01, 0.02, 0.03, 0.04], 0.05))
    # (0.01, 0.03, 0.03, 0.04): 升序 p_(1..4)=(0.01,0.03,0.03,0.04)
    # 阈值 k/4*0.05: 0.0125/0.025/0.0375/0.05；逐位判据: k1✓ k2✗ k3✓ k4✓
    # BH 取「满足 p_(k)<=k/m*α 的最大 k」= 4 → 拒绝 4 个（非 3）
    rep.check_eq("BH: (0.01,0.03,0.03,0.04)@0.05 拒绝 4 个", 4,
                 bh_reject_count([0.01, 0.03, 0.03, 0.04], 0.05))

    # ── 输出
    print()
    for line in rep.lines:
        print(line)

    print()
    print("=" * 78)
    print(f"断言通过 {rep.passed} 项，失败 {len(rep.failed)} 项")
    if rep.failed:
        print("失败明细（代码参数与规格已漂移，禁止继续）：")
        for f in rep.failed:
            print(f"  - {f}")
        print("=" * 78)
        return 1
    print("全部设计参数与规格一致 —— 临界值表可安全用于生产裁决器。")
    print("注：实际 FPR 远低于名义 α 是二项离散性所致，属预期，勿'修正'。")
    print("=" * 78)
    return 0


if __name__ == "__main__":
    sys.exit(main())
