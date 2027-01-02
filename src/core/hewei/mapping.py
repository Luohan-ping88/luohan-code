"""按位置派生排除项（修正版映射）。

诊断背景（见 ``docs/REPORT_和尾形态学链_排除口径诊断_20270102.md``）：
旧映射 ``decide_exclusions`` 把「目标和尾值」原样复制到组合覆盖的**每一个位**，
一个覆盖 5 位的信号即产生 5 个排除项，使五个位置的命中事件强相关（同一数字）。
规格 §8.4 只给了 ``decide_exclude(active, E, threshold)`` 的调用（未定义实现），
其对照口径是「每期 k 个数字」，§9.1 要求**分位置**指标，均未授权「同值套多位置」。

本模块给出按位置派生的替代实现（**默认不启用**，保持既有 run 可逐位复现）：

1. 在**训练段**上枚举与该分层同口径的触发事件（到期 + C ≥ 阈值(E)）；
2. 记录每次事件目标期在「组合覆盖位」上**实际开出的数字**（仅训练段，不触碰验证段）；
3. 每位置按数字频率做 Dirichlet(1) 平滑，排除平滑频率最低的 k 个数字（`k = max_exclude_per_position`）；
4. 事件数 < ``min_events`` 的层**不产生任何排除**（宁缺毋造，不用小样本硬凑力度）。

注意：步骤 3 是不可由规格推出的**附加经验假设**（单点位数字分布近似独立于和尾形态；
真实数据下二者并非独立，因此本映射只是"给定假设下的最优静态剔除"，不代表规律存在）。
"""

from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any

from src.core.hewei.chains import ChainManager
from src.core.hewei.params import HeWeiParams

MAPPING_KIND = "position_derived"
LEGACY_KIND = "tail_duplicated"
DIGITS = 10
MIN_EVENTS_DEFAULT = 20


@dataclass(frozen=True)
class PositionExclusionMap:
    """训练段冻结的「每位置排除数字表」。"""

    k: int
    min_events: int
    excluded: dict[str, dict[int, tuple[int, ...]]] = field(default_factory=dict)
    counts: dict[str, dict[int, tuple[int, ...]]] = field(default_factory=dict)
    events: dict[str, int] = field(default_factory=dict)
    kind: str = MAPPING_KIND

    def exclude(self, signal: dict) -> dict[int, tuple[int, ...]]:
        """单个信号 → 逐位置排除数字（事件不足的层返回空）。"""
        variety = str(signal.get("variety"))
        table = self.excluded.get(variety) or {}
        out: dict[int, tuple[int, ...]] = {}
        for pos in signal.get("positions") or ():
            digits = table.get(int(pos)) or ()
            if digits:
                out[int(pos)] = tuple(digits)
        return out

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "k": self.k,
            "min_events": self.min_events,
            "events": dict(sorted(self.events.items())),
            "excluded": {
                key: {str(pos): list(vals) for pos, vals in sorted(table.items())}
                for key, table in sorted(self.excluded.items())
            },
            "counts": {
                key: {str(pos): list(vals) for pos, vals in sorted(table.items())}
                for key, table in sorted(self.counts.items())
            },
        }

    def signature(self) -> str:
        blob = json.dumps(self.to_dict(), ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def _smoothed(counts: list[int]) -> list[float]:
    total = sum(counts)
    return [(c + 1.0) / (total + DIGITS) for c in counts]


def excluded_digits(counts: list[int], k: int) -> tuple[int, ...]:
    """取平滑频率最低的 k 个数字；等频时取较小数字（确定性）。"""
    freq = _smoothed(counts)
    order = sorted(range(DIGITS), key=lambda d: (freq[d], d))
    return tuple(sorted(order[: max(0, k)]))


def fit_position_map(
    periods,
    params: HeWeiParams,
    extremes: dict[str, dict],
    *,
    k: int | None = None,
    min_events: int = MIN_EVENTS_DEFAULT,
) -> PositionExclusionMap:
    """用**训练段**拟合每位置排除表（不得传入验证段期次）。"""
    k = params.max_exclude_per_position if k is None else int(k)
    index = {p.issue: p.digits for p in periods}
    manager = ChainManager(params)
    manager.bind_extremes(extremes)

    per_variety_counts: dict[str, dict[int, list[int]]] = defaultdict(
        lambda: {pos: [0] * DIGITS for pos in range(1, params.n_positions + 1)}
    )
    events: dict[str, int] = defaultdict(int)
    for period in periods:
        issue = int(period.issue)
        for signal in manager.signals_for(issue, extremes):
            variety = str(signal["variety"])
            digits = index[issue]
            events[variety] += 1
            for pos in signal.get("positions") or ():
                pos = int(pos)
                if 1 <= pos <= len(digits):
                    per_variety_counts[variety][pos][int(digits[pos - 1])] += 1
        manager.feed(issue, index, segment="train")

    excluded: dict[str, dict[int, tuple[int, ...]]] = {}
    counts_out: dict[str, dict[int, tuple[int, ...]]] = {}
    for variety, table in per_variety_counts.items():
        counts_out[variety] = {pos: tuple(vals) for pos, vals in table.items()}
        if events[variety] < min_events:
            # 样本不足：不产生任何排除，避免用小样本硬凑「排除力度」
            excluded[variety] = {}
            continue
        excluded[variety] = {
            pos: excluded_digits(vals, k) for pos, vals in table.items() if sum(vals) > 0
        }

    return PositionExclusionMap(
        k=k,
        min_events=min_events,
        excluded=excluded,
        counts=counts_out,
        events=dict(events),
    )
