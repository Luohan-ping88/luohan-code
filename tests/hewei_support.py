"""和尾形态学链单测共用夹具（**合成数据**，绝不读取真实开奖数据）。

放在 ``tests/`` 而非 ``tests/unit/``：``tests`` 是包（有 ``__init__.py``），
``tests/unit`` 不是包，故共享模块用 ``from tests.hewei_support import ...`` 更稳。
"""

from __future__ import annotations

import random
from collections.abc import Sequence

from src.core.hewei.datasource import Period
from src.core.hewei.params import HeWeiParams, params_from_mapping

# 与 config/hewei_chain.yaml 同构的测试基线（不读真实配置文件，避免与被测配置耦合）
BASE_CONFIG: dict = {
    "enabled": True,
    "mode": "shadow",
    "params_frozen": True,
    "combos": [
        {"id": "ALL", "terms": [{"offset": 0, "positions": [1, 2, 3, 4, 5]}]},
        {"id": "P1P2", "terms": [{"offset": 0, "positions": [1, 2]}]},
        {"id": "P3P4P5", "terms": [{"offset": 0, "positions": [3, 4, 5]}]},
    ],
    "shapes": ["same"],
    "gap": 1,
    "windows": [50, 100, 200],
    "threshold_mode": "ge_E_minus_1",
    "threshold_ratio": 0.8,
    "resample_times": 20,
    "resample_z": 2.0,
    "min_sample": 5,
    "window_spread_tol": 0.25,
    "train_ratio": 0.8,
    "due_horizon": 1,
    "max_exclude_per_position": 2,
    "min_exclude_power": 2.0,
    "exclude_power_basis": "active_periods",
    "alpha": 0.05,
    "control_trials": 200,
    "control_seed": 20270102,
    "resonance_min_members": 1,
    "n_positions": 5,
}


def make_params(**overrides) -> HeWeiParams:
    """构造冻结参数快照（默认 params_frozen=True，便于直接跑验证段）。"""
    cfg = dict(BASE_CONFIG)
    cfg.update(overrides)
    return params_from_mapping(cfg)


# 人工植入的「规律期」与「打破期」：
#   规律期 (1,6,2,3,3)：ALL=5、P1P2=7、P3P4P5=8，三位都不等于任何将被排除的和尾；
#   打破期 (0,0,0,0,0)：三个组合同时断开 → 每条链长 4、随后中断（E=4）。
GOOD_DIGITS = (1, 6, 2, 3, 3)
BREAK_DIGITS = (0, 0, 0, 0, 0)


def planted_periods(n: int = 400, start: int = 2000000) -> list[Period]:
    """正对照数据：每 5 期植入一条「4 长同值链 + 1 期打断」的可检出链。"""
    out: list[Period] = []
    for i in range(n):
        digits = BREAK_DIGITS if i % 5 == 4 else GOOD_DIGITS
        out.append(Period(issue=start + i, digits=digits))
    return out


def random_periods(n: int = 400, seed: int = 7, start: int = 2000000) -> list[Period]:
    """负对照数据：纯随机（固定种子可复现）。"""
    rng = random.Random(seed)
    return [
        Period(issue=start + i, digits=tuple(rng.randrange(10) for _ in range(5)))
        for i in range(n)
    ]


def issues_of(periods: Sequence[Period]) -> list[int]:
    return [p.issue for p in periods]


def train_manager(periods: Sequence[Period], params: HeWeiParams, split_idx: int):
    """只用训练段（``periods[:split_idx]``）喂出的链管理器。"""
    from src.core.hewei.chains import ChainManager
    from src.core.hewei.datasource import index_by_issue

    index = index_by_issue(periods)
    manager = ChainManager(params)
    for period in periods[:split_idx]:
        manager.feed(period.issue, index, segment="train")
    return manager


def train_extremes(periods: Sequence[Period], params: HeWeiParams, split_idx: int) -> dict:
    """按引擎同口径在训练段求极值（供纯向前滚动类用例复算）。"""
    from src.core.hewei.extremes import build_extremes

    manager = train_manager(periods, params, split_idx)
    dead = {key: list(tracker.dead) for key, tracker in manager.trackers.items()}
    return build_extremes(
        dead,
        varieties=list(manager.trackers.keys()),
        windows=params.windows,
        ref_issue=periods[split_idx - 1].issue,
        train_start=periods[0].issue,
        params=params,
        rng=random.Random(params.control_seed),
    )
