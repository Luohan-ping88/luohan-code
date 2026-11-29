#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
structural_dynamics.py — 长期/短期冲突动力学 (客户诉求: 能力边界探索版)

==========================================================
为什么需要本模块 (2026-08-29 客户诉求的精确落地)
==========================================================
「i.i.d. 只是**长期**的值」——这是公益彩票必须交出的公平性定义，事实也确实如此。
但**长期均匀不代表短期亦然**。把长期性质外推成"每期都均匀随机"，并据此驳回
一切短期现象，是理解偏差（本仓 structural_break_monitor.py 第 22 行已记载过
一次同类偏差，本模块是二次纠偏后的能力深化）。

现有 StructuralBreakMonitor 测的是「短期窗口 vs **理论均匀**」的**静态**偏离
（二元检测 + 强度 z）。客户要的是更深一层的能力边界探索——把"长期均匀与短期
结构的冲突"拆成三个**动态连续量**：

  1. **烈度 (Intensity)** —— 短期分布 vs **该序列自身长期基线**的冲突强度，
     用 JS 散度（对称、有界、跨窗口可比）。区别于既有实现的"vs 理论均匀"。
  2. **温感 (Thermal)** —— 每个 digit 的冷热方向与程度（标准化 z），以及整体
     热度档位。「温感阈值」即"偏离到什么程度才值得响应"。
  3. **变化率 (Rate of Change)** —— 烈度随时间的斜率：正在**升温**(冲突加剧)
     / 平稳 / **降温**(回归)。这决定**介入时机**——既有实现是静态快照，无此维度。

并回答终极问题：**这些量能否被利用**。本模块内置 walk-forward 回测，
用真实历史诚实测量「顺势(追热) vs 逆势(追冷) vs 不利用」在下期的表现，
不先验断言有用或无用——**用数据测量能力边界**。

无泄漏纪律
----------
所有量在时刻 t 只用「截至 t 已开奖」的数据计算，长期基线亦为截至 t 的
历史经验分布，绝不含未来信息。

依赖: numpy (标准科学栈)
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import logging

POSITIONS = ["wan", "qian", "bai", "shi", "ge"]

# 主检测窗口（沿用既有硬要求：最短期 10 期）
DEFAULT_SHORT_WINDOW = 10
# 变化率回看步数（用最近这么多个窗口末端的烈度求斜率）
DEFAULT_SLOPE_LOOKBACK = 5
# 温感阈值：|z| 超过该值视为"热/冷"（可由战绩自适应，见 counterfactual_ledger）
DEFAULT_THERMAL_Z = 1.0
# 温感分档阈值（由低到高）
THERMAL_TIERS = [1.0, 1.5, 2.0]  # 微温 / 温热 / 炽热
# Laplace 平滑，避免长期基线出现 0 概率
_ALPHA = 1.0


# ----------------------------------------------------------------------------
# 基础度量
# ----------------------------------------------------------------------------
def _js_divergence(p: np.ndarray, q: np.ndarray) -> float:
    """Jensen-Shannon 散度，归一化到 [0,1]（除以 ln2）。对称、有界、跨窗口可比。"""
    p = np.asarray(p, dtype=float)
    q = np.asarray(q, dtype=float)
    sp, sq = p.sum(), q.sum()
    if sp <= 0 or sq <= 0:
        return 0.0
    p = p / sp
    q = q / sq
    m = 0.5 * (p + q)

    def _kl(a: np.ndarray, b: np.ndarray) -> float:
        mask = a > 1e-12
        if not mask.any():
            return 0.0
        return float(np.sum(a[mask] * np.log(a[mask] / np.maximum(b[mask], 1e-12))))

    js = 0.5 * _kl(p, m) + 0.5 * _kl(q, m)
    return float(np.clip(js / np.log(2.0), 0.0, 1.0))


def build_cum_counts(seq: np.ndarray) -> np.ndarray:
    """累积计数矩阵 (n+1, 10)：cum[t] = 前 t 期中各 digit 出现次数。

    有了它，任意窗口计数可在 O(1) 求出：window = cum[t] - cum[t-W]。
    """
    seq = np.asarray(seq, dtype=int)
    n = len(seq)
    onehot = np.zeros((n, 10), dtype=np.int64)
    onehot[np.arange(n), seq] = 1
    cum = np.zeros((n + 1, 10), dtype=np.int64)
    cum[1:] = np.cumsum(onehot, axis=0)
    return cum


def _thermal_tier(max_abs_z: float) -> str:
    """温感档位：平静 / 微温 / 温热 / 炽热。"""
    if max_abs_z >= THERMAL_TIERS[2]:
        return "炽热"
    if max_abs_z >= THERMAL_TIERS[1]:
        return "温热"
    if max_abs_z >= THERMAL_TIERS[0]:
        return "微温"
    return "平静"


def dynamics_at(
    cum: np.ndarray,
    t: int,
    short_window: int = DEFAULT_SHORT_WINDOW,
    thermal_z: float = DEFAULT_THERMAL_Z,
) -> Dict[str, Any]:
    """在时刻 t 计算冲突动力学（只用截至 t 的开奖数据，无未来泄漏）。

    cum: build_cum_counts 的结果；t: 已观测期数（用 seq[:t] 计算）。

    返回:
      intensity      烈度 JS 散度 [0,1] —— 短期 vs 长期基线的冲突强度
      long_dist      长期基线分布 (截至 t)
      short_dist     短期分布 (最近 short_window 期)
      z              (10,) 各 digit 冷热 z 分数（正=超频/热，负=欠频/冷）
      hot_digits     z >= +thermal_z 的 digit
      cold_digits    z <= -thermal_z 的 digit
      max_abs_z      最大绝对 z（整体热度读数）
      thermal_tier   温感档位
      direction      'hot' / 'cold' / 'calm'（主导偏离方向）
    """
    if t < short_window + 1:
        return {"ready": False, "t": int(t), "reason": "样本不足"}

    long_counts = cum[t].astype(float)
    short_counts = (cum[t] - cum[t - short_window]).astype(float)

    # 长期基线：Laplace 平滑，避免某 digit 长期频次为 0 时除零/无穷 KL
    p_long = (long_counts + _ALPHA) / (long_counts.sum() + 10.0 * _ALPHA)
    # 烈度用平滑后的短窗分布（避免 log(0)）
    p_short_smooth = (short_counts + _ALPHA) / (short_counts.sum() + 10.0 * _ALPHA)
    # 温感必须用【原始】短窗频率：若也做平滑，W=10 下出现 0 次的 digit 会被拉到
    # p=0.05 而 z 仅 -0.53，冷端永远够不到阈值，逆势(追冷)将被结构性压死而无法检验。
    p_short_raw = short_counts / max(float(short_counts.sum()), 1.0)

    intensity = _js_divergence(p_short_smooth, p_long)

    # 温感：短窗原始比例相对长期基线的标准化偏离
    se = np.sqrt(p_long * (1.0 - p_long) / float(short_window))
    z = (p_short_raw - p_long) / np.maximum(se, 1e-9)

    max_abs_z = float(np.max(np.abs(z)))
    hot = [int(d) for d in range(10) if z[d] >= thermal_z]
    cold = [int(d) for d in range(10) if z[d] <= -thermal_z]
    if not hot and not cold:
        direction = "calm"
    elif len(hot) >= len(cold):
        direction = "hot"
    else:
        direction = "cold"

    return {
        "ready": True,
        "t": int(t),
        "intensity": float(intensity),
        "long_dist": p_long.tolist(),
        "short_dist": p_short_raw.tolist(),
        "short_dist_smooth": p_short_smooth.tolist(),
        "z": z.tolist(),
        "hot_digits": hot,
        "cold_digits": cold,
        "max_abs_z": max_abs_z,
        "thermal_tier": _thermal_tier(max_abs_z),
        "direction": direction,
    }


def scan_dynamics(
    seq: np.ndarray,
    short_window: int = DEFAULT_SHORT_WINDOW,
    slope_lookback: int = DEFAULT_SLOPE_LOOKBACK,
    thermal_z: float = DEFAULT_THERMAL_Z,
) -> Dict[str, Any]:
    """全历史扫描：逐期计算烈度/温感，并求烈度的**变化率**（斜率）。

    返回每期: t, intensity, rate(斜率), thermal_tier, direction, hot/cold。
    rate > 0 = 升温(冲突加剧)；rate < 0 = 降温(回归)。
    """
    seq = np.asarray(seq, dtype=int)
    cum = build_cum_counts(seq)
    n = len(seq)
    rows: List[Dict[str, Any]] = []
    ints: List[float] = []

    for t in range(short_window + 1, n + 1):
        d = dynamics_at(cum, t, short_window=short_window, thermal_z=thermal_z)
        if not d.get("ready"):
            continue
        ints.append(d["intensity"])
        rows.append(
            {
                "t": int(t),
                "intensity": d["intensity"],
                "thermal_tier": d["thermal_tier"],
                "direction": d["direction"],
                "hot": d["hot_digits"],
                "cold": d["cold_digits"],
                "max_abs_z": round(d["max_abs_z"], 4),
            }
        )

    # 变化率：用最近 slope_lookback 个点的烈度做 OLS 斜率
    ints_arr = np.asarray(ints, dtype=float)
    rates = np.full(len(rows), np.nan)
    x = np.arange(slope_lookback, dtype=float)
    x_centered = x - x.mean()
    denom = float(np.sum(x_centered ** 2))
    for i in range(slope_lookback - 1, len(rows)):
        y = ints_arr[i - slope_lookback + 1: i + 1]
        if denom <= 0:
            continue
        rates[i] = float(np.sum(x_centered * (y - y.mean())) / denom)
    for i, r in enumerate(rows):
        r["rate"] = None if np.isnan(rates[i]) else float(rates[i])

    return {"n": len(rows), "short_window": short_window, "rows": rows}


# ----------------------------------------------------------------------------
# 能力边界回测：这些量到底能不能被利用？
# ----------------------------------------------------------------------------
def backtest_edge(
    seq: np.ndarray,
    short_window: int = DEFAULT_SHORT_WINDOW,
    slope_lookback: int = DEFAULT_SLOPE_LOOKBACK,
    thermal_z: float = DEFAULT_THERMAL_Z,
    n_bins: int = 4,
) -> Dict[str, Any]:
    """walk-forward 回测：按烈度分层，检验「顺势/逆势」在下期的真实命中表现。

    对每一期 t（用截至 t 的数据判断），观察**下期 t+1** 的实际 digit：
      - 顺势命中：下期数字落在 hot_digits（追热）
      - 逆势命中：下期数字落在 cold_digits（追冷，均值回归思路）
    基线：随机选 k 个 digit 的期望命中率 = k/10。

    诚实口径：不先验断言有用/无用，只报告各层的命中率、超基线 Δ、
    Wilson 95% 区间与样本量，**由数据说话**。
    """
    seq = np.asarray(seq, dtype=int)
    scan = scan_dynamics(
        seq, short_window=short_window,
        slope_lookback=slope_lookback, thermal_z=thermal_z,
    )
    rows = scan["rows"]
    out: Dict[str, Any] = {
        "short_window": short_window,
        "thermal_z": thermal_z,
        "n_windows": len(rows),
        "overall": {},
        "by_intensity_bin": [],
        "by_thermal_tier": [],
        "by_rate": [],
    }
    if not rows:
        out["note"] = "样本不足"
        return out

    ints = np.array([r["intensity"] for r in rows])
    # 烈度分层（按分位数）
    edges = np.quantile(ints, np.linspace(0, 1, n_bins + 1))
    edges[0] -= 1e-12
    edges[-1] += 1e-12

    def _wilson(hits: int, n: int) -> Tuple[float, float, float]:
        if n <= 0:
            return (0.0, 0.0, 0.0)
        p = hits / n
        z = 1.96
        den = 1 + z * z / n
        c = (p + z * z / (2 * n)) / den
        m = z * np.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
        return (float(p), float(max(0.0, c - m)), float(min(1.0, c + m)))

    def _eval(idxs: List[int], label: str) -> Dict[str, Any]:
        """在给定子集上统计顺势/逆势命中 vs 各自基线。"""
        n = len(idxs)
        hot_hits = 0
        cold_hits = 0
        hot_size = 0.0
        cold_size = 0.0
        for i in idxs:
            r = rows[i]
            t_next = r["t"]  # rows 的 t 是已观测期数；下期索引 = t
            if t_next >= len(seq):
                continue
            actual = int(seq[t_next])
            hot, cold = r["hot"], r["cold"]
            hot_size += len(hot)
            cold_size += len(cold)
            if actual in hot:
                hot_hits += 1
            if actual in cold:
                cold_hits += 1
        # 基线 = 平均选中集合大小 / 10
        hot_base = hot_size / n / 10.0 if n else 0.0
        cold_base = cold_size / n / 10.0 if n else 0.0
        hp, hlo, hhi = _wilson(hot_hits, n)
        cp, clo, chi = _wilson(cold_hits, n)
        return {
            "label": label,
            "n": n,
            "hot": {
                "hits": hot_hits, "rate": round(hp, 4),
                "baseline": round(hot_base, 4),
                "delta": round(hp - hot_base, 4),
                "ci95": [round(hlo, 4), round(hhi, 4)],
                "ci_excludes_baseline": bool(hot_base < hlo or hot_base > hhi),
            },
            "cold": {
                "hits": cold_hits, "rate": round(cp, 4),
                "baseline": round(cold_base, 4),
                "delta": round(cp - cold_base, 4),
                "ci95": [round(clo, 4), round(chi, 4)],
                "ci_excludes_baseline": bool(cold_base < clo or cold_base > chi),
            },
        }

    out["overall"] = _eval(list(range(len(rows))), "全样本")

    for b in range(n_bins):
        mask = (ints > edges[b]) & (ints <= edges[b + 1])
        idxs = [i for i in range(len(rows)) if mask[i]]
        if len(idxs) < 30:
            continue
        out["by_intensity_bin"].append(
            _eval(idxs, f"烈度Q{b + 1} [{edges[b]:.4f},{edges[b + 1]:.4f}]")
        )

    for tier in ["平静", "微温", "温热", "炽热"]:
        idxs = [i for i, r in enumerate(rows) if r["thermal_tier"] == tier]
        if len(idxs) < 30:
            continue
        out["by_thermal_tier"].append(_eval(idxs, f"温感={tier}"))

    # 变化率分层：升温 / 平稳 / 降温
    rates = np.array([r["rate"] if r["rate"] is not None else np.nan for r in rows])
    valid = ~np.isnan(rates)
    if valid.sum() >= 90:
        q33, q67 = np.nanquantile(rates, [1 / 3, 2 / 3])
        for label, sel in [
            ("降温(回归)", [i for i in range(len(rows)) if valid[i] and rates[i] <= q33]),
            ("平稳", [i for i in range(len(rows)) if valid[i] and q33 < rates[i] <= q67]),
            ("升温(加剧)", [i for i in range(len(rows)) if valid[i] and rates[i] > q67]),
        ]:
            if len(sel) >= 30:
                out["by_rate"].append(_eval(sel, label))

    return out


# ----------------------------------------------------------------------------
# 生产接入：状态感知（只标注，不调权）
# ----------------------------------------------------------------------------
# 【2026-08-29 复检修正】状态文件必须用**模块相对锚点**构造绝对路径。
# 原为相对路径 'models/...'，依赖进程 CWD；而 atomic_write_json 内部会
# mkdir(parents=True, exist_ok=True)，一旦 CWD 不是项目根就会**静默**在错误
# 位置创建目录并写入且不报错，状态文件会落到谁也找不到的地方。
_ROOT = Path(__file__).resolve().parents[3]  # F:/PL5/src/core/analysis -> F:/PL5
_STATE_PATH = str(_ROOT / "models" / "structural_dynamics_state.json")


def _tail_rate(
    cum: np.ndarray,
    t: int,
    short_window: int,
    lookback: int,
    thermal_z: float,
) -> Optional[float]:
    """只计算最近 ``lookback`` 个窗口末端的烈度斜率（O(lookback)，非 O(n)）。

    与 ``scan_dynamics(...)[-1]['rate']`` 结果等价，但避免为取一个末端值而
    扫描全部历史（原实现 5 位置 × 7705 期耗时 1.79s 且随历史线性增长）。
    样本不足时返回 None（调用方按缺失处理）。
    """
    if lookback < 2 or t - (lookback - 1) < short_window + 1:
        return None
    ints: List[float] = []
    for k in range(lookback):
        tt = t - (lookback - 1 - k)
        d = dynamics_at(cum, tt, short_window=short_window, thermal_z=thermal_z)
        if not d.get("ready"):
            return None
        ints.append(float(d["intensity"]))
    x = np.arange(lookback, dtype=float)
    xc = x - x.mean()
    denom = float(np.sum(xc ** 2))
    if denom <= 0:
        return None
    y = np.asarray(ints, dtype=float)
    return float(np.sum(xc * (y - y.mean())) / denom)


def run_dynamics_monitor(
    digits: Optional[Dict[str, np.ndarray]] = None,
    short_window: int = DEFAULT_SHORT_WINDOW,
    slope_lookback: int = DEFAULT_SLOPE_LOOKBACK,
    thermal_z: float = DEFAULT_THERMAL_Z,
    persist: bool = True,
) -> Dict[str, Any]:
    """计算当前时点 5 个位置的冲突动力学状态，落盘供下游消费。

    **接入口径（2026-08-29 实测结论）**：
    五路独立测量（边际参数扫描 / 分层回测 / 互信息置换 / walk-forward LGBM /
    组合特征 MI）一致显示：这类短窗结构对【下一期数字】无可利用增益
    （LGBM walk-forward Top-8 Δ=-0.0019、Top-1 Δ=+0.0001，均无差异）。
    因此本状态**只用于感知与标注**（供条件模型与自学习知晓"当前处于变化期
    还是平静期"），**绝不据此调整 top-k 或融合权重** —— 那只会把噪声写进决策。
    任何写生产权重仍须走既有 auto_apply 门控 + A/B。
    """
    digits = digits or load_digits()
    if digits is None:
        return {"ok": False, "reason": "历史数据缺失"}

    from datetime import datetime as _dt

    per_pos: Dict[str, Any] = {}
    hot_any = 0
    cold_any = 0
    tiers: List[str] = []
    for p in POSITIONS:
        if p not in digits:
            continue
        cum = build_cum_counts(digits[p])
        d = dynamics_at(cum, len(digits[p]), short_window=short_window, thermal_z=thermal_z)
        if not d.get("ready"):
            continue
        # 【2026-08-29 复检优化】原实现对每位置调用 scan_dynamics 扫描【全历史】
        # (O(n))，仅为取末端斜率 —— 5 位置 × 7705 期实测 1.79s，且随历史线性增长。
        # 改为只算最近 slope_lookback 个窗口末端的烈度(O(lookback))，结果等价。
        last_rate = _tail_rate(
            cum, len(digits[p]), short_window, slope_lookback, thermal_z
        )
        d["rate"] = last_rate
        per_pos[p] = {
            "intensity": round(d["intensity"], 6),
            "max_abs_z": round(d["max_abs_z"], 4),
            "thermal_tier": d["thermal_tier"],
            "direction": d["direction"],
            "hot_digits": d["hot_digits"],
            "cold_digits": d["cold_digits"],
            "rate": None if last_rate is None else round(float(last_rate), 6),
        }
        hot_any += len(d["hot_digits"])
        cold_any += len(d["cold_digits"])
        tiers.append(d["thermal_tier"])

    result = {
        "ok": True,
        "generated_at": _dt.now().isoformat(timespec="seconds"),
        "short_window": short_window,
        "thermal_z": thermal_z,
        "positions": per_pos,
        "n_hot_digits_total": hot_any,
        "n_cold_digits_total": cold_any,
        "usage": "仅供状态感知与标注；不得据此调整 top-k 或融合权重(实测无可利用增益)",
    }

    if persist:
        try:
            from src.core.utils.atomic_io import atomic_write_json

            atomic_write_json(_STATE_PATH, result)
        except Exception as e:  # 落盘失败绝不影响调用方
            result["persist_error"] = str(e)
    return result


def to_feature_dict(state: Dict[str, Any]) -> Dict[str, float]:
    """把动力学状态摊平成 swd_* 特征（供未来条件模型接入时使用）。

    当前**默认不注入训练特征集**——实测无可利用增益，注入只会增加维度与
    过拟合面（生产已有 2133 维、171 列的过度建模底盘）。保留此接口是以便
    后续若要用**条件模型(序列模型)**做对照实验时可一键取用。
    """
    feats: Dict[str, float] = {}
    if not state.get("ok"):
        return feats
    tier_map = {"平静": 0.0, "微温": 1.0, "温热": 2.0, "炽热": 3.0}
    for p, d in (state.get("positions") or {}).items():
        feats[f"swd_{p}_intensity"] = float(d.get("intensity", 0.0))
        feats[f"swd_{p}_max_abs_z"] = float(d.get("max_abs_z", 0.0))
        feats[f"swd_{p}_tier"] = float(tier_map.get(d.get("thermal_tier"), 0.0))
        feats[f"swd_{p}_rate"] = 0.0 if d.get("rate") is None else float(d["rate"])
        feats[f"swd_{p}_n_hot"] = float(len(d.get("hot_digits") or []))
        feats[f"swd_{p}_n_cold"] = float(len(d.get("cold_digits") or []))
    return feats


def load_digits(path: Optional[str] = None) -> Optional[Dict[str, np.ndarray]]:
    """复用既有格式读取每位置 digit 序列（升序时间）。"""
    path = path or os.path.join("data", "raw", "pl5_history.txt")
    if not os.path.exists(path):
        return None
    cols: Dict[str, List[int]] = {p: [] for p in POSITIONS}
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as fh:
            for line in fh:
                parts = line.split()
                if len(parts) < 7:
                    continue
                try:
                    digits = [int(parts[2 + i]) for i in range(5)]
                except (ValueError, IndexError):
                    logging.getLogger(__name__).warning('[silent-except] src/core/analysis/structural_dynamics.py:L510 in load_digits: (ValueError, IndexError) 异常被静默吞掉，已留痕', exc_info=True)
                    continue
                for pos, d in zip(POSITIONS, digits):
                    cols[pos].append(d)
    except Exception:
        return None
    if not cols["wan"]:
        return None
    return {p: np.asarray(v, dtype=int) for p, v in cols.items()}
