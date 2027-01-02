"""位置级共振（v3，客户 2027-01-02 口径变更 · 方法定义重写）。

与 v2 的本质差别（**旧 run 原样留档，不覆盖**）：

1. **位置级约束可解**：组合必须**恰好含一个本期未知位置**（目标位 p），其余相加项一律取
   历史固定「期/位」（offset ≥ 1，已开奖）。于是目标期和尾 ``tail = x_p + S``（S 已知），
   链判「即将中断」即 ``tail ≠ t``（t = 该形态的续值）⇒ 该位置唯一数字::

       d = (t − S) mod 10

   → 一个组合只影响**一个**位置，**禁止**把同值和尾复制到其他位置（v2 的 ``tail_duplicated`` 缺陷）。
2. **共振 ≥ 3 才发信号**：同一「位置 + 数字」必须被 **≥ 3 条不同组合**同时指向（形态可同可异，
   组合必须不同）；死链不计入。
3. **全枚举、不挑组合**：枚举域固定为（见 ``GRID``）：目标位 5 种 × 历史项 1~2 个 ×
   历史期 offset∈{1,2,3} × 历史位 5 种 → 每目标位 240 条组合、共 1200 条组合 × 3 形态 = 3600 个形态分层。
   全部计入报告，不做事后挑选（SPEC §12）。

实现要点（与 v2 的 ``ChainManager`` 等价但更省）：d=1 时链必含紧邻上一期，
故「截至 N-1 的连续次数」= 值序列在 N-1 结尾的连续段长度，可用 numpy 向量化求出
（[`run_lengths`](positional.py)），无需逐期模拟 3600 个状态机；极值取每段连续串的峰值，
跨中断不拼接。全程无前视：目标期 N 的链状态只用到 N-1，历史项只取 offset ≥ 1。
"""

from __future__ import annotations

import hashlib
import json
import math
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from src.core.hewei.params import HeWeiParams

# 冻结枚举域（客户口径：全枚举，不得事后挑选）
GRID_KS: tuple[int, ...] = (1, 2)
GRID_OFFSETS: tuple[int, ...] = (1, 2, 3)
SHAPES: tuple[str, ...] = ("same", "up", "down")

RESONANCE_MIN = 3  # 客户口径：≥3 条不同组合同指「同位置同数字」才发信号


@dataclass(frozen=True)
class ComboSpec:
    """位置级组合：目标位 p（本期未知）+ 历史项（offset≥1, 固定位置）。"""

    combo_id: str
    target_position: int
    terms: tuple[tuple[int, int], ...]  # ((offset, position), ...) 历史项

    def to_dict(self) -> dict[str, Any]:
        return {
            "combo_id": self.combo_id,
            "target_position": self.target_position,
            "terms": [{"offset": o, "position": p} for o, p in self.terms],
        }


def enumerate_combos(n_positions: int = 5) -> list[ComboSpec]:
    """全枚举：目标位 × 历史项（k=1、k=2）× (offset, position)。

    k=2 时两个历史项可落在同一「期/位」（含重复），枚举域是笛卡尔积而非组合数，
    以保证"全枚举 + 无挑选"，同时把规模控制在可复算范围（1200 条组合）。
    """
    combos: list[ComboSpec] = []
    pool = [(o, p) for o in GRID_OFFSETS for p in range(1, n_positions + 1)]
    for target in range(1, n_positions + 1):
        idx = 0
        for k in GRID_KS:
            if k == 1:
                for term in pool:
                    idx += 1
                    combos.append(
                        ComboSpec(f"P{target}#k1#{term[0]}-{term[1]}", target, (term,))
                    )
            else:
                for a in pool:
                    for b in pool:
                        idx += 1
                        combos.append(
                            ComboSpec(
                                f"P{target}#k2#{a[0]}-{a[1]}+{b[0]}-{b[1]}",
                                target,
                                (a, b),
                            )
                        )
    return combos


def combos_signature(combos: list[ComboSpec]) -> str:
    blob = json.dumps([c.to_dict() for c in combos], ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def history_sum(digits: np.ndarray, spec: ComboSpec) -> np.ndarray:
    """历史项之和（不含目标位）；被引用期缺失处记为 -1（非法）。"""
    n = digits.shape[0]
    out = np.zeros(n, dtype=np.int16)
    ok = np.ones(n, dtype=bool)
    max_off = max((o for o, _ in spec.terms), default=0)
    out[: max_off] = -1
    ok[: max_off] = False
    for offset, pos in spec.terms:
        shifted = np.full(n, -1, dtype=np.int16)
        shifted[offset:] = digits[:-offset, pos - 1] if offset else digits[:, pos - 1]
        valid = shifted >= 0
        out = np.where(valid & ok, out + shifted, -1)
        ok &= valid
    out[~ok] = -1
    return out


def tail_series(digits: np.ndarray, spec: ComboSpec) -> np.ndarray:
    """各期和尾（含目标位当期数字）；历史缺失处为 -1。"""
    hist = history_sum(digits, spec)
    vals = np.where(hist >= 0, (hist + digits[:, spec.target_position - 1]) % 10, -1)
    return vals.astype(np.int16)


def run_lengths(vals: np.ndarray, shape: str) -> np.ndarray:
    """截至第 i 期、满足该形态连续性的次数 C（d=1；非法值为 0）。"""
    n = vals.shape[0]
    valid = vals >= 0
    if n <= 1:
        return np.where(valid, 1, 0).astype(np.int16)
    if shape == "same":
        step = vals[1:] == vals[:-1]
    elif shape == "up":
        step = (vals[1:].astype(np.int32) - vals[:-1]) == 1
    elif shape == "down":
        step = (vals[1:].astype(np.int32) - vals[:-1]) == -1
    else:
        raise ValueError(f"未知形态: {shape}")
    step &= valid[1:] & valid[:-1]
    breaks = np.concatenate(([0], np.flatnonzero(~step) + 1))
    counts = np.diff(np.concatenate((breaks, [n])))
    start = np.repeat(breaks, counts)
    run = (np.arange(n) - start + 1).astype(np.int16)
    run[~valid] = 0
    return run


def segment_peaks(vals: np.ndarray, shape: str) -> tuple[np.ndarray, np.ndarray, int]:
    """切出「链段」：返回 (中断位置下标数组, 峰值数组, 末段活跃 C)。

    向量化：某期 run==1 且上期 run>0 ⇒ 该期打断，前一段峰值 = run[i-1]。
    """
    n = vals.shape[0]
    if n == 0:
        return np.array([], dtype=np.int64), np.array([], dtype=np.int64), 0
    run = run_lengths(vals, shape)
    cut = np.flatnonzero((run[1:] == 1) & (run[:-1] > 0)) + 1
    peaks = run[cut - 1].astype(np.int64)
    return cut.astype(np.int64), peaks, int(run[-1]) if n else 0


def extreme_in_window(
    death_issues: np.ndarray, peaks: np.ndarray, window: int, ref_issue: int
):
    """窗口内极值 E(W)：死链峰值最大值（**期号空间**，与 v2 口径一致）。"""
    if death_issues.size == 0:
        return None
    lo = int(np.searchsorted(death_issues, ref_issue - window, side="left"))
    hi = int(np.searchsorted(death_issues, ref_issue + 1, side="right"))
    if hi <= lo:
        return None
    return int(peaks[lo:hi].max())


def robustness(
    death_issues: np.ndarray,
    peaks: np.ndarray,
    *,
    windows: tuple[int, ...],
    ref_issue: int,
    train_first_issue: int,
    resample_times: int,
    resample_z: float,
    min_sample: int,
    spread_tol: float,
    rng: np.random.Generator,
) -> dict:
    """与 v2 完全相同的 4.4 三项校验（口径不变，便于并排比较）。"""
    e_by_window = {
        int(w): extreme_in_window(death_issues, peaks, int(w), ref_issue) for w in windows
    }
    primary = max(int(w) for w in windows)
    sample_n = int((death_issues >= ref_issue - primary).sum()) if death_issues.size else 0
    vals: list[int] = []
    span = ref_issue - train_first_issue
    for _ in range(resample_times):
        end = (
            ref_issue
            if span <= primary
            else int(rng.integers(train_first_issue + primary, ref_issue + 1))
        )
        e = extreme_in_window(death_issues, peaks, primary, end)
        if e is not None:
            vals.append(e)
    if vals:
        mean = float(np.mean(vals))
        sd = float(np.std(vals))
        resample_max = int(max(vals))
    else:
        mean = sd = None
        resample_max = None
    observed_max = int(peaks.max()) if peaks.size else None
    robust_upper = None
    if mean is not None and observed_max is not None:
        robust_upper = min(
            observed_max, max(math.ceil(mean), math.ceil(max(mean, mean + resample_z * sd)))
        )
        robust_upper = max(1, int(robust_upper))
    ws = [v for v in e_by_window.values() if v is not None]
    converged = False
    if len(ws) >= 2:
        converged = (max(ws) - min(ws)) <= max(1, math.ceil(spread_tol * max(ws)))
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
        "E_by_window": {str(k): v for k, v in e_by_window.items()},
        "primary_window": primary,
        "observed_max": observed_max,
        "resample": {
            "times": resample_times,
            "n_effective": len(vals),
            "mean": mean,
            "sd": sd,
            "max": resample_max,
        },
        "converged": converged,
        "E": robust_upper,
        "reliable": reliable,
        "notes": notes,
    }


@dataclass
class PositionalModel:
    """全枚举组合池的冻结结构（tail/run 矩阵 + 每分层极值）。"""

    combos: list[ComboSpec]
    shapes: tuple[str, ...]
    varieties: list[tuple[int, str]]            # (combo 下标, shape)
    tails: np.ndarray                           # (n_variety, n_issue) int16
    history: np.ndarray                         # (n_variety, n_issue) int16（历史项之和）
    runs: dict[str, np.ndarray] = field(default_factory=dict)  # shape -> (n_variety, n_issue)
    extremes: dict[str, dict] = field(default_factory=dict)
    split_idx: int = 0

    def key(self, vidx: int) -> str:
        combo = self.combos[self.varieties[vidx][0]]
        shape = self.varieties[vidx][1]
        return f"{combo.combo_id}|{shape}"

    def to_summary(self) -> dict:
        return {
            "n_combos": len(self.combos),
            "n_varieties": len(self.varieties),
            "shapes": list(self.shapes),
            "grid": {"ks": list(GRID_KS), "offsets": list(GRID_OFFSETS),
                     "target_positions": len({c.target_position for c in self.combos})},
            "combos_signature": combos_signature(self.combos),
            "reliable_varieties": sum(1 for v in self.extremes.values() if v["reliable"]),
        }


def build_model(
    digits: np.ndarray,
    issues: np.ndarray,
    split_idx: int,
    params: HeWeiParams,
    *,
    n_positions: int = 5,
    seed: int | None = None,
) -> PositionalModel:
    """构建全枚举组合池：tail/run 矩阵 + 训练段极值（含 4.4 三项校验）。"""
    combos = enumerate_combos(n_positions)
    varieties: list[tuple[int, str]] = []
    tails_rows: list[np.ndarray] = []
    hist_rows: list[np.ndarray] = []
    for ci, spec in enumerate(combos):
        hist = history_sum(digits, spec)
        vals = np.where(hist >= 0, (hist + digits[:, spec.target_position - 1]) % 10, -1)
        for shape in SHAPES:
            varieties.append((ci, shape))
            hist_rows.append(hist.astype(np.int16))
            tails_rows.append(vals.astype(np.int16))
    tails = np.vstack(tails_rows)
    history = np.vstack(hist_rows)
    model = PositionalModel(
        combos=combos, shapes=SHAPES, varieties=varieties, tails=tails, history=history,
        split_idx=split_idx,
    )
    for shape in SHAPES:
        runs = np.empty((tails.shape[0], tails.shape[1]), dtype=np.int16)
        for i, (_ci, s) in enumerate(varieties):
            if s == shape:
                runs[i] = run_lengths(tails[i], shape)
        model.runs[shape] = runs

    rng = np.random.default_rng(params.control_seed if seed is None else seed)
    ref_issue = int(issues[split_idx - 1])
    first_issue = int(issues[0])
    for i, (ci, shape) in enumerate(varieties):
        cut, peaks, active_c = segment_peaks(tails[i], shape)
        death_issues = issues[cut]
        keep = death_issues <= ref_issue
        rep = robustness(
            death_issues[keep], peaks[keep],
            windows=tuple(params.windows), ref_issue=ref_issue,
            train_first_issue=first_issue,
            resample_times=params.resample_times, resample_z=params.resample_z,
            min_sample=params.min_sample, spread_tol=params.window_spread_tol, rng=rng,
        )
        rep.update({
            "variety": model.key(i),
            "combo_id": combos[ci].combo_id,
            "shape": shape,
            "target_position": combos[ci].target_position,
            "max_peak_train": int(peaks[keep].max()) if keep.any() else 0,
            "n_chains_train": int(keep.sum()),
            "n_chains_all": int(peaks.size),
            "active_c_at_split": active_c,
            "threshold": params.threshold(rep["E"]) if rep["E"] else None,
        })
        model.extremes[model.key(i)] = rep
    return model


# ── 验证段：位置级共振信号 ────────────────────────────────────────
def _next_tail_vec(shape: str, vals: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """向量化 next_tail：返回 (续值, 是否合法)；不回绕（9 再 +1 / 0 再 −1 非法）。"""
    if shape == "same":
        return vals.copy(), vals >= 0
    if shape == "up":
        return vals + 1, (vals >= 0) & (vals <= 8)
    if shape == "down":
        return vals - 1, vals >= 1
    raise ValueError(f"未知形态: {shape}")


def roll_forward_positional(
    model: PositionalModel,
    digits: np.ndarray,
    issues: np.ndarray,
    params: HeWeiParams,
    *,
    resonance_min: int = RESONANCE_MIN,
    group_by_peak: bool = False,
) -> dict:
    """纯向前滚动：目标期 N 只用 ≤ N−1 的链状态与历史项，产出 (位置, 数字) 排除项。

    ``group_by_peak=False``（v3 口径）：按「位置 + 数字」聚合，≥``resonance_min`` 条不同组合即发信号。
    ``group_by_peak=True``（v4 口径）：按「位置 + 数字 + **峰值 C**」聚合，
    同一组内 ≥``resonance_min`` 条不同组合**且峰值完全一致**才发信号（5/3/4 混合不算）。

    关于"峰值"的等价说明：参与判定的都是**活跃链**（上期为链尾、未中断），
    活跃链的 ``peak = max(C 历史) = 当前 C``（链自诞生以来只增不减、未发生中断），
    故本实现直接用 ``C`` 分组与用 ``peak`` 分组**完全等价**；产物中同时给出 ``C`` 字段。
    """
    n = digits.shape[0]
    n_positions = digits.shape[1]
    shape_of = np.array([s for _c, s in model.varieties])
    thr = np.array([
        (model.extremes[model.key(i)]["threshold"]
         if model.extremes[model.key(i)]["reliable"] else 10**6)
        for i in range(len(model.varieties))
    ], dtype=np.int64)
    target_pos = np.array([model.combos[ci].target_position for ci, _s in model.varieties])
    combo_idx = np.array([ci for ci, _s in model.varieties])

    records: list[dict] = []
    degree_hist: dict[int, dict[int, int]] = defaultdict(lambda: defaultdict(int))
    variety_use: dict[int, int] = defaultdict(int)
    # 同峰佐证：每个 C 值下的过线期数 / 选中分布
    over_line_by_c: dict[int, set[int]] = defaultdict(set)
    selected_by_c: dict[int, dict[tuple[int, int], int]] = defaultdict(lambda: defaultdict(int))
    cells_by_c: dict[int, int] = defaultdict(int)
    for idx in range(model.split_idx, n):
        issue = int(issues[idx])
        groups: dict[tuple[int, int, int], set[tuple[int, str]]] = defaultdict(set)
        for shape in SHAPES:
            rows = np.flatnonzero(shape_of == shape)
            if rows.size == 0:
                continue
            c_prev = model.runs[shape][rows, idx - 1]
            ok = (c_prev >= thr[rows]) & (model.tails[rows, idx - 1] >= 0)
            if not ok.any():
                continue
            sel = rows[ok]
            cont, cont_ok = _next_tail_vec(shape, model.tails[sel, idx - 1])
            hist = model.history[sel, idx]
            valid = cont_ok & (hist >= 0)
            out_digits = (cont - hist) % 10
            c_sel = c_prev[ok]
            for row, d, c_val in zip(sel[valid], out_digits[valid], c_sel[valid]):
                peak_key = int(c_val) if group_by_peak else -1
                groups[(int(target_pos[row]), int(d), peak_key)].add((int(combo_idx[row]), shape))

        best: dict[int, tuple[int, int, int]] = {}
        detail: list[dict] = []
        for (pos, d, peak_key), members in groups.items():
            combo_ids = {c for c, _s in members}
            deg = len(combo_ids)
            degree_hist[pos][deg] += 1
            if peak_key >= 0:
                cells_by_c[peak_key] += 1
            if deg >= resonance_min:
                if peak_key >= 0:
                    over_line_by_c[peak_key].add(issue)
                detail.append({
                    "position": pos,
                    "digit": int(d),
                    "resonance": deg,
                    "C": None if peak_key < 0 else peak_key,
                    "shapes": sorted({s for _c, s in members}),
                    "varieties": sorted(
                        f"{model.combos[c].combo_id}|{s}" for c, s in members),
                    "combos_sample": sorted(model.combos[c].combo_id for c in combo_ids)[:6],
                })
                for c in combo_ids:
                    variety_use[c] += 1
                cur = best.get(pos)
                rank = (deg, peak_key, -int(d))
                if cur is None or rank > cur:
                    best[pos] = rank
        per_position: dict[int, tuple[int, ...]] = {p: () for p in range(1, n_positions + 1)}
        selected_c: dict[int, int] = {}
        for pos, rank in best.items():
            d = -rank[2]
            per_position[pos] = (d,)
            if group_by_peak and rank[1] >= 0:
                selected_by_c[rank[1]][(pos, d)] += 1
                selected_c[pos] = rank[1]
        ambiguous = len({item["position"] for item in detail}) - len(best) if detail else 0
        actual = digits[idx]
        hits = {p: tuple(d for d in v if actual[p - 1] == d) for p, v in per_position.items()}
        records.append({
            "issue": issue,
            "actual": [int(x) for x in actual],
            "excluded": {f"P{p}": list(v) for p, v in per_position.items()},
            "hits": {f"P{p}": list(v) for p, v in hits.items()},
            "exclude_count": sum(len(v) for v in per_position.values()),
            "hit_count": sum(len(v) for v in hits.values()),
            "resonance_degree": {
                f"P{p}": int(next((it["resonance"] for it in detail if it["position"] == p), 0))
                for p in per_position
            },
            # 同峰模式下只记录**实际被选中**那条 cell 的 C（与 selected_by_c 一致），
            # 避免按 detail 顺序取到未入选 cell 的 C。
            "peak_by_position": {f"P{p}": selected_c.get(p) for p in per_position}
            if group_by_peak else {},
            "signals": detail,
            "ambiguous_positions": max(0, ambiguous),
        })
    out = {
        "records": records,
        "n_periods": len(records),
        "degree_hist": {f"P{p}": dict(sorted(h.items())) for p, h in sorted(degree_hist.items())},
        "combo_usage": {model.combos[c].combo_id: v for c, v in sorted(variety_use.items())},
        "group_by_peak": group_by_peak,
        "resonance_min": resonance_min,
    }
    if group_by_peak:
        out["same_peak_stats"] = {
            "cells_by_c": {str(c): n for c, n in sorted(cells_by_c.items())},
            "over_line_periods_by_c": {str(c): len(v) for c, v in sorted(over_line_by_c.items())},
            "selected_by_c": {
                str(c): [{"position": f"P{pos}", "digit": d, "periods": n}
                         for (pos, d), n in sorted(v.items(), key=lambda kv: (-kv[1], kv[0]))]
                for c, v in sorted(selected_by_c.items())
            },
        }
    return out


def metrics_by_position(records: list[dict], n_positions: int = 5) -> dict:
    n_periods = len(records)
    per: dict[str, dict] = {}
    tot_ex = tot_hit = 0
    for p in range(1, n_positions + 1):
        key = f"P{p}"
        ex = sum(len(r["excluded"].get(key) or ()) for r in records)
        ht = sum(len(r["hits"].get(key) or ()) for r in records)
        active = sum(1 for r in records if r["excluded"].get(key))
        tot_ex += ex
        tot_hit += ht
        per[key] = {
            "excluded_total": ex,
            "hit_total": ht,
            "n_active_periods": active,
            "wrong_exclusion_rate": ht / ex if ex else None,
            "mean_excluded_active": ex / active if active else 0.0,
            "mean_excluded_all": ex / n_periods if n_periods else 0.0,
        }
    active_all = sum(v["n_active_periods"] for v in per.values())
    return {
        "n_periods": n_periods,
        "n_positions": n_positions,
        "excluded_total": tot_ex,
        "hit_total": tot_hit,
        "wrong_exclusion_rate": tot_hit / tot_ex if tot_ex else None,
        "mean_excluded_active": tot_ex / active_all if active_all else 0.0,
        "per_position": per,
    }


def wilson_ci(k: int, n: int, z: float = 1.959964) -> tuple[float, float]:
    if n == 0:
        return (0.0, 1.0)
    p = k / n
    denom = 1 + z * z / n
    center = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return (max(0.0, center - half), min(1.0, center + half))


def bh_adjust(pvals: list[float]) -> list[float]:
    """Benjamini–Hochberg 校正（保序单调）。"""
    m = len(pvals)
    if m == 0:
        return []
    order = sorted(range(m), key=lambda i: pvals[i])
    adjusted = [0.0] * m
    prev = 1.0
    for rank, i in enumerate(reversed(order), start=1):
        k = m - rank + 1
        val = min(prev, pvals[i] * m / k)
        adjusted[i] = val
        prev = val
    return adjusted


def random_controls_positional(
    records: list[dict], params: HeWeiParams, n_positions: int = 5, seed: int | None = None
) -> dict:
    """随机对照①：每期按同样的位置数与每位置数字数随机排除，重复 control_trials 次。"""
    rng = np.random.default_rng(params.control_seed if seed is None else seed)
    rates: list[float] = []
    per_pos: dict[str, list[float]] = {f"P{p}": [] for p in range(1, n_positions + 1)}
    for _ in range(params.control_trials):
        hit = tot = 0
        ph = {p: 0 for p in range(1, n_positions + 1)}
        pe = {p: 0 for p in range(1, n_positions + 1)}
        for rec in records:
            actual = rec["actual"]
            for p in range(1, n_positions + 1):
                k = len(rec["excluded"].get(f"P{p}") or ())
                if k == 0:
                    continue
                picks = rng.choice(10, size=k, replace=False)
                pe[p] += k
                tot += k
                h = sum(1 for d in picks if actual[p - 1] == d)
                ph[p] += h
                hit += h
        rates.append(hit / tot if tot else 0.0)
        for p in range(1, n_positions + 1):
            per_pos[f"P{p}"].append(ph[p] / pe[p] if pe[p] else 0.0)
    return {
        "kind": "independent",
        "trials": params.control_trials,
        "rates": rates,
        "rate_mean": float(np.mean(rates)) if rates else None,
        "rate_sd": float(np.std(rates)) if len(rates) > 1 else 0.0,
        "per_position": {
            k: {"mean": float(np.mean(v)) if v else None, "sd": float(np.std(v)) if v else 0.0,
                "rates": v}
            for k, v in per_pos.items()
        },
    }


def timeshift_control_positional(
    records: list[dict], params: HeWeiParams, n_positions: int = 5, seed: int | None = None
) -> dict:
    """结构保持对照②：把整段「位置→数字」信号按随机期数循环平移。

    多重共振使信号时间聚集（少数期集中），独立对照会低估方差；
    本对照保留每期排除的位数与数字，只平移"哪一期出信号"，用于反映该结构偏差。
    """
    n = len(records)
    rng = np.random.default_rng((params.control_seed + 7) if seed is None else seed)
    if n < 2:
        return {"kind": "timeshift", "trials": 0, "rates": [], "rate_mean": None,
                "rate_sd": 0.0}
    actual = np.array([r["actual"] for r in records], dtype=np.int16)
    excl = np.array([[len(r["excluded"].get(f"P{p}") or ()) for p in range(1, n_positions + 1)]
                     for r in records])
    digits_ex = np.array([
        [int((r["excluded"].get(f"P{p}") or (0,))[0]) if r["excluded"].get(f"P{p}") else -1
         for p in range(1, n_positions + 1)]
        for r in records
    ])
    rates: list[float] = []
    for _ in range(params.control_trials):
        lag = int(rng.integers(1, n))
        shifted_cnt = np.roll(excl, lag, axis=0)
        shifted_digit = np.roll(digits_ex, lag, axis=0)
        hit = int(((shifted_digit == actual) & (shifted_cnt > 0)).sum())
        tot = int(shifted_cnt.sum())
        rates.append(hit / tot if tot else 0.0)
    return {
        "kind": "timeshift",
        "trials": params.control_trials,
        "rates": rates,
        "rate_mean": float(np.mean(rates)) if rates else None,
        "rate_sd": float(np.std(rates)) if len(rates) > 1 else 0.0,
    }
