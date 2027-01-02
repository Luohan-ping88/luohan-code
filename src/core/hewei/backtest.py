"""冻结验证段：纯向前滚动回测、随机对照组、多链共振与三条件裁决
（SPEC §5 / §8.4 / §8.5 / §9）。

无前视保证的落地方式：对目标期 N，链状态机只吃过 N 之前的全部期次
（``ChainManager.feed`` 在 ``decide`` 之后才喂 N），信号只由「N 之前已成立的链」
推导；组合里被引用的历史期一律 ≤ 成员期本身，故不存在偷看未来。
"""

from __future__ import annotations

import random
import statistics
from collections.abc import Mapping, Sequence

from src.core.hewei.chains import ChainManager
from src.core.hewei.params import HeWeiParams

CONCLUSION_VALID = "有效规律"
CONCLUSION_NONE = "未检出显著规律"
# 排除映射口径（见 src.core.hewei.mapping 与排除口径诊断报告）
LEGACY_KIND = "tail_duplicated"
MAPPING_POSITION = "position_derived"


def combo_positions(params: HeWeiParams) -> dict[str, tuple[int, ...]]:
    return {combo.combo_id: combo.positions for combo in params.combos}


def decide_exclusions(
    signals: Sequence[Mapping],
    params: HeWeiParams,
    mapping=None,
) -> dict[int, tuple[int, ...]]:
    """把「逼近极值 → 即将中断」信号落成逐位排除数字（SPEC §9.1 分位置）。

    ``mapping=None``（默认）= ``tail_duplicated`` 旧映射：组合覆盖哪些位，就把
    目标**和尾值**原样写入哪些位（一个覆盖 5 位的信号会产生 5 个同值排除项）。
    该映射是规格未定义的实现取舍，会造成跨位置命中相关（诊断见
    ``docs/REPORT_和尾形态学链_排除口径诊断_20270102.md``），保留它是为了让
    既有 run 可逐位复现。

    传入 ``PositionExclusionMap``（``src.core.hewei.mapping``）时改用
    ``position_derived`` 修正映射：每个位置用训练段冻结的「最低频数字表」派生排除项。
    多位聚合均取升序前 ``max_exclude_per_position`` 个，保证确定性。
    """
    buckets: dict[int, set[int]] = {p: set() for p in range(1, params.n_positions + 1)}
    for signal in signals:
        if mapping is None:
            value = int(signal["target_tail"])
            for pos in signal["positions"]:
                if 1 <= int(pos) <= params.n_positions:
                    buckets[int(pos)].add(value)
        else:
            for pos, digits in mapping.exclude(dict(signal)).items():
                if 1 <= int(pos) <= params.n_positions:
                    buckets[int(pos)].update(int(d) for d in digits)
    return {
        pos: tuple(sorted(values)[: params.max_exclude_per_position])
        for pos, values in buckets.items()
    }


def roll_forward(
    manager: ChainManager,
    periods: Sequence,
    index: Mapping[int, Sequence[int]],
    extremes: Mapping[str, Mapping],
    params: HeWeiParams,
    *,
    start: int,
    mapping=None,
) -> dict:
    """从 ``periods[start]`` 起纯向前滚动（每期只用之前数据）。

    ``periods`` 为全部期次（含训练段），``start`` 为验证段起始下标。
    ``mapping`` 为 ``None`` 时用旧映射（同值套多位置），否则用
    ``PositionExclusionMap`` 的按位置派生映射。
    """
    records: list[dict] = []
    used_varieties: set[str] = set()
    n_signal_periods = 0
    for period in periods[start:]:
        issue = int(period.issue)
        signals = manager.signals_for(issue, extremes)
        excluded = decide_exclusions(signals, params, mapping)
        resonance = manager.resonance(params.resonance_min_members)
        actual = tuple(int(d) for d in period.digits)
        hits = {
            pos: tuple(d for d in excluded[pos] if pos <= len(actual) and actual[pos - 1] == d)
            for pos in excluded
        }
        records.append(
            {
                "issue": issue,
                "actual": list(actual),
                "excluded": {f"P{p}": list(v) for p, v in excluded.items()},
                "hits": {f"P{p}": list(v) for p, v in hits.items()},
                "exclude_count": sum(len(v) for v in excluded.values()),
                "hit_count": sum(len(v) for v in hits.values()),
                "signals": [dict(s) for s in signals],
                "resonance": resonance,
            }
        )
        if signals:
            n_signal_periods += 1
            used_varieties.update(str(s["variety"]) for s in signals)
        # ⚠️ 决策完成之后才把本期喂进状态机（无前视）
        manager.feed(issue, index, segment="validation")

    return {
        "n_periods": len(records),
        "n_signal_periods": n_signal_periods,
        "records": records,
        "used_varieties": sorted(used_varieties),
        "resonance_latest": records[-1]["resonance"] if records else {},
    }


def summarize_records(records: Sequence[Mapping], n_positions: int) -> dict:
    """分位置 + 汇总的排除指标（SPEC §9.1）。

    排除力度给出两种口径（均入产物，裁决用 ``params.exclude_power_basis`` 指定）：
    - ``mean_excluded_per_position``：**全验证期**平均（最保守，分母含未触发期）；
    - ``mean_excluded_per_position_active``：**仅触发排除的期**平均
      （对应 §9.1「平均每位置**稳定**排除的数字个数」的读法）。
    """
    n_periods = len(records)
    per_position: dict[str, dict] = {}
    excluded_total = 0
    hit_total = 0
    active_periods = sum(1 for rec in records if rec.get("exclude_count"))
    for pos in range(1, n_positions + 1):
        key = f"P{pos}"
        excluded = sum(len(rec["excluded"].get(key) or ()) for rec in records)
        hits = sum(len(rec["hits"].get(key) or ()) for rec in records)
        periods_with = sum(1 for rec in records if rec["excluded"].get(key))
        excluded_total += excluded
        hit_total += hits
        per_position[key] = {
            "excluded_total": excluded,
            "hit_total": hits,
            "periods_with_exclusion": periods_with,
            "mean_excluded": (excluded / n_periods) if n_periods else 0.0,
            "mean_excluded_active": (excluded / active_periods) if active_periods else 0.0,
            "wrong_exclusion_rate": (hits / excluded) if excluded else None,
        }
    denom = n_periods * n_positions
    active_denom = active_periods * n_positions
    return {
        "n_periods": n_periods,
        "n_positions": n_positions,
        "n_active_periods": active_periods,
        "excluded_total": excluded_total,
        "hit_total": hit_total,
        "mean_excluded_per_position": (excluded_total / denom) if denom else 0.0,
        "mean_excluded_per_position_active": (
            excluded_total / active_denom if active_denom else 0.0
        ),
        "wrong_exclusion_rate": (hit_total / excluded_total) if excluded_total else None,
        "per_position": per_position,
    }


def random_controls(
    records: Sequence[Mapping],
    params: HeWeiParams,
    *,
    seed: int | None = None,
) -> dict:
    """随机对照组（SPEC §5 / §8.4）：每期每位置随机排除**同等数量**数字，重复多次。"""
    base_seed = params.control_seed if seed is None else int(seed)
    rng = random.Random(base_seed)
    rates: list[float] = []
    rates_by_position: dict[str, list[float]] = {
        f"P{p}": [] for p in range(1, params.n_positions + 1)
    }
    for _ in range(params.control_trials):
        hit_total = 0
        excluded_total = 0
        pos_hits = {p: 0 for p in range(1, params.n_positions + 1)}
        pos_excluded = {p: 0 for p in range(1, params.n_positions + 1)}
        for rec in records:
            actual = rec["actual"]
            for pos in range(1, params.n_positions + 1):
                picks = rec["excluded"].get(f"P{pos}") or ()
                k = len(picks)
                if k == 0:
                    continue
                sampled = rng.sample(range(10), min(k, 10))
                pos_excluded[pos] += k
                excluded_total += k
                if pos <= len(actual):
                    hit = sum(1 for d in sampled if d == actual[pos - 1])
                    pos_hits[pos] += hit
                    hit_total += hit
        rates.append(hit_total / excluded_total if excluded_total else 0.0)
        for pos in range(1, params.n_positions + 1):
            rates_by_position[f"P{pos}"].append(
                pos_hits[pos] / pos_excluded[pos] if pos_excluded[pos] else 0.0
            )

    valid = len(rates) > 1
    return {
        "trials": params.control_trials,
        "seed": base_seed,
        "excluded_total_per_trial": (
            sum(len(rec["excluded"].get(f"P{p}") or ())
                for rec in records for p in range(1, params.n_positions + 1))
        ),
        "rate_mean": statistics.fmean(rates) if rates else None,
        "rate_var": statistics.pvariance(rates) if valid else 0.0,
        "rate_sd": statistics.pstdev(rates) if valid else 0.0,
        "rate_min": min(rates) if rates else None,
        "rate_max": max(rates) if rates else None,
        "rates": rates,
        "rates_by_position": rates_by_position,
    }


def _z_score(value: float, mean: float, sd: float) -> float | None:
    if sd > 0:
        return (value - mean) / sd
    if value < mean:
        return float("-inf")
    if value > mean:
        return float("inf")
    return 0.0


def verdict(
    metrics: Mapping,
    control: Mapping,
    extremes: Mapping[str, Mapping],
    used_varieties: Sequence[str],
    params: HeWeiParams,
) -> dict:
    """三条件裁决（SPEC §9.2）：任一不满足即「未检出显著规律」，不得美化。"""
    basis = getattr(params, "exclude_power_basis", "active_periods")
    if basis == "all_periods":
        power = float(metrics.get("mean_excluded_per_position") or 0.0)
    else:
        power = float(metrics.get("mean_excluded_per_position_active") or 0.0)
    rate = metrics.get("wrong_exclusion_rate")
    cond1 = power >= params.min_exclude_power

    mean_c = control.get("rate_mean")
    sd_c = control.get("rate_sd") or 0.0
    z = None
    p_one_sided = None
    cond2 = False
    if rate is not None and mean_c is not None:
        z = _z_score(float(rate), float(mean_c), float(sd_c))
        z_crit = statistics.NormalDist().inv_cdf(1.0 - params.alpha)
        if z is not None and z != float("inf") and z != float("-inf"):
            # 单侧下尾检验（H1：本方法剔错率 < 对照均值）→ p = Φ(z)，z 越负 p 越小。
            p_one_sided = statistics.NormalDist().cdf(z)
        cond2 = bool(
            float(rate) < float(mean_c)
            and z is not None
            and z <= -z_crit
        )
    else:
        z_crit = statistics.NormalDist().inv_cdf(1.0 - params.alpha)

    used = list(used_varieties)
    unreliable = [k for k in used if not (extremes.get(k) or {}).get("reliable")]
    cond3 = bool(used) and not unreliable

    conditions = [
        {
            "id": 1,
            "name": "排除力度 ≥ 2（平均每位置排除数字个数）",
            "basis": basis,
            "value": power,
            "value_all_periods": metrics.get("mean_excluded_per_position"),
            "value_active_periods": metrics.get("mean_excluded_per_position_active"),
            "n_active_periods": metrics.get("n_active_periods"),
            "threshold": params.min_exclude_power,
            "passed": cond1,
        },
        {
            "id": 2,
            "name": "剔错率显著低于随机对照组",
            "value": rate,
            "control_mean": mean_c,
            "control_sd": sd_c,
            "z": z,
            "z_crit": z_crit,
            "p_one_sided": p_one_sided,
            "passed": cond2,
        },
        {
            "id": 3,
            "name": "所用极值均通过 4.4 稳健性验证",
            "used_varieties": used,
            "unreliable_varieties": unreliable,
            "passed": cond3,
        },
    ]
    all_passed = cond1 and cond2 and cond3
    reasons: list[str] = []
    if not cond1:
        reasons.append(
            f"条件1 未通过：平均每位置排除 {power:.3f} 个 < {params.min_exclude_power}"
            f"（口径 {basis}）"
        )
    if not cond2:
        if rate is None:
            reasons.append("条件2 未通过：验证段无任何排除，剔错率不可估")
        else:
            reasons.append(
                f"条件2 未通过：剔错率 {float(rate):.4f} 未显著低于随机对照"
                f"（对照均值 {mean_c}，z={z}）"
            )
    if not cond3:
        if not used:
            reasons.append("条件3 未通过：验证段未产生任何信号，无可靠极值可用")
        else:
            reasons.append(f"条件3 未通过：极值未通过稳健验证的形态 {unreliable}")
    return {
        "conclusion": CONCLUSION_VALID if all_passed else CONCLUSION_NONE,
        "conditions": conditions,
        "all_passed": all_passed,
        "reasons": reasons,
    }
