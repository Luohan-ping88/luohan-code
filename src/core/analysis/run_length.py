"""连续值（run length）边界审计：给定任意二值形态，算出「最大能到多大」以及「何时会出现」。

回答的问题
----------
「单个位置的奇/偶、大/小、质/合、0路/非0路 连续值，最大能到多大、最小多小，
 在什么数据形态下会出现？」

结论（数学上封闭）
------------------
在 i.i.d. 且单期命中概率为 p0 的前提下：
* run 长度服从几何分布：P(L = k) = p0^(k-1)·(1-p0)，均值 1/(1-p0)；
* P(L ≥ k) = p0^(k-1)，**与之前出现过什么完全无关**（无记忆）；
* n 期里最长 run 的期望 ≈ log_{1/p0}(n·(1-p0))，95% 分位由 MC 给定；
* 「最小」恒为 1（只要两种结果都出现过）。

⇒ 所以「边界」不是数据的秘密，而是 **p0 的函数**：p0=0.5 时 7756 期的最长 run
   95% 分位 ≈17；p0=0.4（0 路）时同一分位显著更长。若观测最长 run 超出该分位，
   才说明存在「连庄偏好」；否则一律是几何分布的尾部。

本模块只读：不写 models/、不改预测，只输出 logs/run_length_audit.json。
"""
from __future__ import annotations

import json
import math
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

import numpy as np

from src.core.config import DATA_DIR, LOGS_DIR
from src.core.utils.logger import get_logger

logger = get_logger(__name__)

POSITIONS = ("wan", "qian", "bai", "shi", "ge")
OUT_JSON = Path(LOGS_DIR) / "run_length_audit.json"
MC_SIMS = 4000
MC_SEED = 20261023

# 形态注册表：名字 -> (判定函数, 理论 p0)
# p0 = 该属性的数字个数 / 10（奇偶各5、大小各5、质合各5、012路为 4/3/3）
SHAPES: dict[str, tuple[Callable[[int], bool], float]] = {
    "parity_even": (lambda d: d % 2 == 0, 0.5),
    "parity_odd": (lambda d: d % 2 == 1, 0.5),
    "size_big": (lambda d: d >= 5, 0.5),
    "size_small": (lambda d: d <= 4, 0.5),
    "prime": (lambda d: d in (1, 2, 3, 5, 7), 0.5),
    "composite": (lambda d: d in (0, 4, 6, 8, 9), 0.5),
    "mod3_0": (lambda d: d % 3 == 0, 0.4),
    "mod3_1": (lambda d: d % 3 == 1, 0.3),
    "mod3_2": (lambda d: d % 3 == 2, 0.3),
}

_NULL_CACHE: dict[tuple[int, float], np.ndarray] = {}


def load_digits() -> dict[str, list[int]]:
    """pl5_history.txt -> 每位置的数字序列（按期号升序）。"""
    path = Path(DATA_DIR) / "raw" / "pl5_history.txt"
    if not path.exists():
        raise FileNotFoundError(f"历史数据缺失: {path}")
    rows: list[tuple[int, list[int]]] = []
    with open(path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            parts = line.split()
            if len(parts) < 7:
                continue
            try:
                period = int(parts[0])
                digits = [int(parts[2 + i]) for i in range(5)]
            except (ValueError, IndexError) as exc:
                logger.warning("[run_length] 跳过无法解析的行 %r: %s", line[:40], exc)
                continue
            if any(d < 0 or d > 9 for d in digits):
                continue
            rows.append((period, digits))
    rows.sort(key=lambda r: r[0])
    if not rows:
        raise ValueError("历史数据为空")
    out = {pos: [] for pos in POSITIONS}
    for _p, digits in rows:
        for i, pos in enumerate(POSITIONS):
            out[pos].append(digits[i])
    return out


def to_bits(seq: list[int], shape: str) -> np.ndarray:
    fn, _p0 = SHAPES[shape]
    return np.asarray([1 if fn(d) else 0 for d in seq], dtype=np.int8)


def run_lengths(bits: np.ndarray) -> list[int]:
    """所有连续同值段的长度（含首尾段）。"""
    n = bits.size
    if n == 0:
        return []
    change = np.flatnonzero(np.diff(bits) != 0) + 1
    bounds = np.concatenate(([0], change, [n]))
    return [int(bounds[i + 1] - bounds[i]) for i in range(len(bounds) - 1)]


def null_max_dist(n: int, p0: float, sims: int = MC_SIMS, seed: int = MC_SEED) -> np.ndarray:
    """i.i.d.(p0) 下 n 期最长 run 的 MC 分布（缓存）。"""
    key = (n, round(p0, 4))
    if key in _NULL_CACHE:
        return _NULL_CACHE[key]
    rng = np.random.default_rng(seed + int(p0 * 1000))
    out = np.empty(sims, dtype=np.int16)
    for i in range(sims):
        bits = (rng.random(n) < p0).astype(np.int8)
        out[i] = max(run_lengths(bits))
    _NULL_CACHE[key] = out
    return out


def ones_runs(bits: np.ndarray) -> list[int]:
    """只返回 value==1 的段长度（p0≠0.5 时必须与 0 段分开，否则均值/续接都会被带偏）。"""
    if bits.size == 0:
        return []
    change = np.flatnonzero(np.diff(bits) != 0) + 1
    bounds = np.concatenate(([0], change, [bits.size]))
    return [int(bounds[i + 1] - bounds[i]) for i in range(len(bounds) - 1)
            if bits[int(bounds[i])] == 1]


def continuation(bits: np.ndarray) -> dict[int, tuple[int, int]]:
    """{k: (续接次数, 机会数)}：**仅统计 value==1 的段**——已连 k 个「命中」后，下期是否仍命中。

    ⛔ 不能把 0 段和 1 段混在一起：p0=0.5 时两者相等看不出来，p0≠0.5 时会把
    「0 段续接（概率 1-p0）」混进「1 段续接（概率 p0）」，结果恒为 0.5（2026-10-23 实测踩过）。
    """
    if bits.size == 0:
        return {}
    change = np.flatnonzero(np.diff(bits) != 0) + 1
    bounds = np.concatenate(([0], change, [bits.size]))
    stats: dict[int, list[int]] = {}
    for i in range(len(bounds) - 1):
        start, end = int(bounds[i]), int(bounds[i + 1])
        if bits[start] != 1:          # 只看「命中」段
            continue
        L = end - start
        for k in range(1, L):
            stats.setdefault(k, [0, 0])[0] += 1
            stats.setdefault(k, [0, 0])[1] += 1
        stats.setdefault(L, [0, 0])[1] += 1
    return {k: (v[0], v[1]) for k, v in stats.items()}


def audit(shapes: tuple[str, ...] | None = None, positions: tuple[str, ...] = POSITIONS) -> dict[str, Any]:
    by_pos = load_digits()
    n = len(by_pos["wan"])
    # 默认只跑互不冗余的形态：奇/大/质 与其补集 run 长度完全相同，跑一遍即可
    shapes = shapes or ("parity_even", "size_big", "prime", "mod3_0", "mod3_1", "mod3_2")
    res: dict[str, Any] = {
        "schema": "pl5.run_length_audit/1.0",
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "n_periods": n,
        "mc_sims": MC_SIMS,
        "boundary_rule": "P(L>=k)=p0^(k-1)；n 期最长 run 的期望 ≈ log_{1/p0}(n·(1-p0))",
        "items": {},
    }
    for shape in shapes:
        p0 = SHAPES[shape][1]
        null = null_max_dist(n, p0)
        q95 = int(np.quantile(null, 0.95))
        q99 = int(np.quantile(null, 0.99))
        for pos in positions:
            bits = to_bits(by_pos[pos], shape)
            rl = run_lengths(bits)
            obs_max = max(rl) if rl else 0
            p_max = float(np.mean(null >= obs_max))
            cont = continuation(bits)
            rows = []
            for k in sorted(cont):
                succ, opp = cont[k]
                if opp < 50:
                    continue
                ph = succ / opp
                se = math.sqrt(p0 * (1 - p0) / opp)
                rows.append({"k": k, "opp": opp, "p_continue": round(ph, 4),
                             "expected": round(p0, 4), "z": round((ph - p0) / se, 2),
                             # 80% 功效、双侧 α=0.05 下，该 k 能检出的最小续接概率偏移
                             "mde80_pp": round((1.96 + 0.8416) * se * 100, 2)})
            res["items"][f"{shape}:{pos}"] = {
                "p0": p0, "n_runs": len(rl), "max_run": obs_max,
                "null_q95": q95, "null_q99": q99, "p_value_max": round(p_max, 4),
                "min_run": int(min(rl)) if rl else 0,
                "mean_run": round(float(np.mean(ones_runs(bits))), 3) if ones_runs(bits) else 0.0,
                "n_runs_ones": len(ones_runs(bits)),
                "expected_mean_run": round(1 / (1 - p0), 3),
                "exceeds_null": bool(p_max < 0.05),
                "continuation": rows,
            }
    return res


def probability_table(p0: float, ks: tuple[int, ...] = (5, 8, 10, 12, 15, 17, 20, 25)) -> list[dict]:
    return [{"k": k, "p_run_ge_k": round(p0 ** (k - 1), 6),
             "expected_runs_in_7756": round(7756 * (1 - p0) * p0 ** (k - 1), 2)} for k in ks]


def _main() -> int:
    res = audit()
    n = res["n_periods"]
    print(f"[RUN-LENGTH] n={n} mc={res['mc_sims']}")
    print(f"{'形态:位置':<22}{'p0':>5}{'最大':>5}{'零95':>5}{'零99':>5}{'p(max)':>8}{'均值':>7}{'理论':>7}")
    for key, v in res["items"].items():
        print(f"{key:<22}{v['p0']:>5}{v['max_run']:>5}{v['null_q95']:>5}{v['null_q99']:>5}"
              f"{v['p_value_max']:>8.3f}{v['mean_run']:>7.2f}{v['expected_mean_run']:>7.2f}")
    for p0 in (0.5, 0.4):
        print(f"\n[边界表 p0={p0}] 单次连 k 的概率 / 7756 期期望出现次数")
        for row in probability_table(p0):
            print(f"  k={row['k']:>2}  P={row['p_run_ge_k']:.5f}  期望次数={row['expected_runs_in_7756']}")
    Path(OUT_JSON).parent.mkdir(parents=True, exist_ok=True)
    tmp = OUT_JSON.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(OUT_JSON)
    print(f"\n→ {OUT_JSON}")
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())
