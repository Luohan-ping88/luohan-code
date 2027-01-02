"""极值实证求取与 4.4 三项稳健性校验（SPEC §4.1–§4.5 / §8.3）。

三条硬约束，逐条落地：
1. **每条死链只贡献自身生命周期内的次数**（``Chain.peak`` = 链内成员数），
   严禁跨中断拼接多条链抬高极值；
2. **极值由间隔密度决定，不由窗口长度决定**：窗口只是「往回看多远」的取样容器，
   因此只做「多窗口交叉」比对，不做「短窗口必然更小」的假设；
3. **三项稳健性校验**（SPEC §4.4）：
   - 多窗口交叉（50/100/200）：剧烈跳动 → 标记「极值不稳定，暂不可用」；
   - 多次重采样：在训练段不同起点重复求极值，取分布均值/方差/最大观测值，
     判定标尺取「稳健上界」而非单次偶然最大值；
   - 样本置信：样本链数过少 → 标注「极值样本不足，判定不可靠」。

只有 ``reliable=True`` 的形态才允许进入中断判定与排除决策（SPEC §4.5）。
"""

from __future__ import annotations

import math
import random
import statistics
from collections.abc import Mapping, Sequence

from src.core.hewei.chains import Chain


def extreme_in_window(dead: Sequence[Chain], window: int, ref_issue: int) -> int | None:
    """窗口内极值 E(W)：死链峰值最大值；无死链返回 None（不填补、不猜）。"""
    counts = [
        chain.peak
        for chain in dead
        if chain.death_issue is not None and chain.death_issue >= ref_issue - window
    ]
    return max(counts) if counts else None


def sample_count_in_window(dead: Sequence[Chain], window: int, ref_issue: int) -> int:
    return sum(
        1 for chain in dead if chain.death_issue is not None and chain.death_issue >= ref_issue - window
    )


def _resample_values(
    dead: Sequence[Chain],
    *,
    window: int,
    train_start: int,
    ref_issue: int,
    times: int,
    rng: random.Random,
) -> list[int]:
    """训练段不同起点重复求极值（SPEC §4.4 多次重采样）。"""
    span = ref_issue - train_start
    values: list[int] = []
    for _ in range(times):
        if span <= window:
            end = ref_issue
        else:
            end = rng.randint(train_start + window, ref_issue)
        value = extreme_in_window(dead, window, end)
        if value is not None:
            values.append(value)
    return values


def _converged(e_by_window: Mapping[int, int | None], spread_tol: float) -> bool:
    """多窗口交叉是否收敛：各窗口极值离散度不超过容差。"""
    values = [v for v in e_by_window.values() if v is not None]
    if len(values) < 2:
        # 少于两个窗口有样本 → 无法交叉验证，按「不稳定」处理（不做乐观默认）。
        return False
    spread = max(values) - min(values)
    allowed = max(1, math.ceil(spread_tol * max(values)))
    return spread <= allowed


def robustness(
    dead: Sequence[Chain],
    *,
    windows: Sequence[int],
    ref_issue: int,
    train_start: int,
    resample_times: int,
    resample_z: float,
    min_sample: int,
    spread_tol: float,
    rng: random.Random,
) -> dict:
    """对单个形态分层做 4.4 三项校验，返回极值报告。"""
    e_by_window = {int(w): extreme_in_window(dead, int(w), ref_issue) for w in windows}
    primary_window = max(int(w) for w in windows)
    sample_n = sample_count_in_window(dead, primary_window, ref_issue)

    values = _resample_values(
        dead,
        window=primary_window,
        train_start=train_start,
        ref_issue=ref_issue,
        times=resample_times,
        rng=rng,
    )
    mean = statistics.fmean(values) if values else None
    var = statistics.pvariance(values) if len(values) > 1 else 0.0
    sd = statistics.pstdev(values) if len(values) > 1 else 0.0
    resample_max = max(values) if values else None

    observed_max = max((chain.peak for chain in dead), default=None)
    robust_upper: int | None = None
    if mean is not None and observed_max is not None:
        # 稳健上界：均值 + z·σ 向上取整，并被「全样本实测最大」封顶
        # ⇒ 绝不是单次偶然最大值，也绝不凭空调高到实测之外。
        raw = max(mean, mean + resample_z * sd)
        robust_upper = min(int(observed_max), max(math.ceil(mean), math.ceil(raw)))
        robust_upper = max(1, robust_upper)

    converged = _converged(e_by_window, spread_tol)
    notes: list[str] = []
    if robust_upper is None:
        notes.append("窗口内无死链样本，极值不可求")
    if sample_n < min_sample:
        notes.append(f"极值样本不足（样本链数 {sample_n} < {min_sample}），判定不可靠")
    if not converged:
        notes.append("极值不稳定（多窗口交叉跳动），暂不可用")
    reliable = bool(robust_upper is not None and sample_n >= min_sample and converged)

    return {
        "sample_n": sample_n,
        "sample_n_all": len(dead),
        "E_by_window": {str(k): v for k, v in e_by_window.items()},
        "primary_window": primary_window,
        "observed_max": observed_max,
        "resample": {
            "times": resample_times,
            "n_effective": len(values),
            "mean": mean,
            "var": var,
            "sd": sd,
            "max": resample_max,
        },
        "converged": converged,
        "robust_upper": robust_upper,
        "E": robust_upper,
        "reliable": reliable,
        "notes": notes,
    }


def build_extremes(
    dead_by_variety: Mapping[str, Sequence[Chain]],
    *,
    varieties: Sequence[str],
    windows: Sequence[int],
    ref_issue: int,
    train_start: int,
    params,
    rng: random.Random,
) -> dict[str, dict]:
    """对全部形态分层产出极值报告（分层粒度 = 组合 + 形态 + 间隔 d）。"""
    out: dict[str, dict] = {}
    for key in varieties:
        dead = list(dead_by_variety.get(key, ()))
        report = robustness(
            dead,
            windows=windows,
            ref_issue=ref_issue,
            train_start=train_start,
            resample_times=params.resample_times,
            resample_z=params.resample_z,
            min_sample=params.min_sample,
            spread_tol=params.window_spread_tol,
            rng=rng,
        )
        report["variety"] = key
        out[key] = report
    return out
