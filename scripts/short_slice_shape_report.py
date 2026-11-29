"""短期切片**形态**读数产物（旁路只读，只出描述性过程量，不接主链决策）。

背景：客户 2026-11-19 指出方法学最大缺陷 —— 此前全部检验都是**长期分布值**
（把 7783 期池化成一条 C(k)、一个转移率），从不看**短期数据分布形态**。
本脚本补这一层，并把「什么分辨率能测什么」用预注册判据固定下来。

三层判据（各有实测盲区，互补而非替代）
--------------------------------------
1. **池化边际**（既有 chi2）：抓全局边际偏移 >=2pp；对「边际相同、局部两极分化」
   的构造**按构造失明**（实测 0/20）。本脚本不重复它，只做对照读数。
2. **单切片形态**：抓稀疏局部偏移（实测 strength>=0.3 时 18~20/20 检出），
   而池化 chi2 在同注入下 0/20。**这是唯一能服务「场景策略」的层**，
   但单片判据有 ~5% 假触发 ⇒ 必须配前向验证。
3. **聚合形态**（越界比 + 副本级 MC p）：判「是否存在普遍形态结构」，
   需 >=20% 切片受影响才有功效（实测 pi=0.20 时 17/20，pi=0.05 时 4/20）。

前向验证（把触发变策略的唯一合法通道）
--------------------------------------
``连续 2 片越界`` 且同热号：H0 假触发率 0.0001（61600 配对），
持续偏移检出 0.70~1.00，单发爆发检出 0.00（正确地不行动）。

⛔ 诚实边界（必须与读数同时呈现）
- 全部读数 descriptive；不裁决、不产权重、不产下注建议、不作放行依据。
- 真实数据层面本层结论预计为「不可区分于同切法 i.i.d.」—— 该结论只有在
  ``self_control`` 阳性对照通过时才有效（本脚本每次运行强制自带）。
- 本层对 ~1pp 级全局边际偏移**没有**功效（实测 0/20），那是池化层的活。

写盘：``logs/short_slice_shape_<date>.json`` + ``logs/short_slice_shape_latest.json``。
⛔ O-8 哨兵：``logs/`` 在生产写哨兵监视根内，pytest 会话期间写此文件会被判 hard
   失败 ⇒ 本脚本只允许在**无 pytest 窗口**运行（06:25 DataQualityGate 同时段）。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

import numpy as np

_ROOT: Path = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from scripts.process_metrics_snapshot import (  # noqa: E402
    POSITIONS,
    _atomic_write,
    load_hist_from_csv,
)
from src.core.analysis import short_slice_shape as S  # noqa: E402

SCHEMA: str = "pl5.short_slice_shape/1.0"

_LOG_DIR: Path = _ROOT / "logs"
_DEFAULT_CSV: Path = _ROOT / "data" / "processed" / "pl5_processed.csv"
_RAW_TRUTH: Path = _ROOT / "data" / "raw" / "pl5_history.txt"

# ── 预注册切法（全部原样落盘，禁止事后挑好看的）───────────────────────────────
PREREG: dict[str, Any] = {
    "schema_version": "1.0",
    "windows": [20, 50, 100, 200],
    "stride": "non_overlapping",          # 让切片在零假设下近似独立
    "band_percentiles": [5.0, 95.0],
    "block": 10,                          # 切换聚簇子块长度
    "min_blocks": 6,                      # od_index 可估前提（(W-1)//block >= 6 ⇒ W>=100）
    "max_lag": 5,
    "min_runs": 6,
    "kmax": 8,
    "min_events": 30,
    "n_perm": 120,                        # 同切法零分布副本数
    "seed": 20261119,
    "rng_dispatch": "per-replica-seedsequence",
    "aggregate_rule": {"ratio_gt": 1.5, "alpha": 0.05},
    "pair_rule": "consecutive_exceed_and_same_hot",
    "self_control": {"strength": 0.5, "n_try": 20, "window": 50},
    "provenance": (
        "客户 2026-11-19：检验方式全是长期分布值、不看短期形态，这是方法学最大缺陷；"
        "短期切片须更精细化。判据来源：①C(k) 事件数 ~= W*0.5^k 与 min_events=30 ⇒ "
        "W<=200 时 k>=2 不可估（精确门槛 W>=121/242/483 对应 k=2/3/4）；②od_index 需 (W-1)//block>=6；③2026-11-07 RNG 流污染"
        "教训（逐副本独立 SeedSequence）；④O-8 生产写哨兵（logs/ 在监视根内）。"
    ),
}

#: 逐位形态统计量：名字 -> 取值路径。
STATS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("digit.tv", ("digit", "tv")),
    ("digit.entropy_norm", ("digit", "entropy_norm")),
    ("digit.top_margin", ("digit", "top_margin")),
    ("parity.transition_rate", ("parity", "transition_rate")),
    ("parity.mean_run", ("parity", "mean_run")),
    ("parity.dispersion_excess", ("parity", "dispersion_excess")),
    ("parity.od_index", ("parity", "od_index")),
    ("parity.rho_absmax", ("parity", "lag", "rho_absmax")),
)

#: 场景判定只用这三类（分布形态 / 游程形态 / 切换形态），其余为辅助读数。
_DECISION_STATS = ("digit.tv", "parity.dispersion_excess", "parity.od_index")

_DISCLAIMER: str = (
    "本产物基于真实开奖数据 data/processed/pl5_processed.csv 逐行解析计算，仅给出"
    "【短期切片形态读数】：分布形态（TV/归一化熵/头部优势）、持续形态（游程离散度"
    "相对几何分布的恒等式超额、滞后一致度廓线）、切换形态（子块切换数离散度）。"
    "零分布按**同一套切法**用 i.i.d. 仿真副本生成（逐副本独立 SeedSequence）。"
    "所有切法在 prereg 中事前预注册并原样落盘。不做显著性裁决、不产权重、"
    "不作放行或否决依据、不产下注建议。"
)


# ---------------------------------------------------------------- 纯辅助


def _rng(replica: int) -> np.random.Generator:
    """第 ``replica`` 个仿真副本的独立生成器（逐副本 SeedSequence，无共享流）。

    ⛔ 2026-11-07 教训：共享单 rng 时先跑的检验会消耗随机数，把后跑的零分布整体
    移位（同 seed 实测 p=0.9281 vs 0.9182）。故每个副本各取独立同种子派生流。
    """
    return np.random.default_rng(np.random.SeedSequence([int(PREREG["seed"]), int(replica)]))


def _finite(v: Any) -> np.ndarray:
    arr = np.asarray(v, dtype=np.float64)
    return arr[np.isfinite(arr)]


def _band(pool: Any) -> tuple[float, float]:
    v = _finite(pool)
    if v.size < 10:
        return float("nan"), float("nan")
    lo, hi = PREREG["band_percentiles"]
    return float(np.percentile(v, lo)), float(np.percentile(v, hi))


def _hot_digit(seg: np.ndarray) -> int:
    c = np.bincount(np.asarray(seg, dtype=np.int64), minlength=10)[:10]
    return int(np.argmax(c))


def chi2_of(series: np.ndarray) -> float:
    """全期 10 bin 边际 chi2（df=9，与既有池化层同口径，仅作对照读数）。"""
    c = np.bincount(np.asarray(series, dtype=np.int64), minlength=10)[:10].astype(float)
    e = c.sum() / 10.0
    return float(((c - e) ** 2 / e).sum())


def _max_sustained(mask: np.ndarray) -> int:
    best = cur = 0
    for flag in mask:
        if bool(flag):
            cur += 1
            best = max(best, cur)
        else:
            cur = 0
    return best


def _runs_of(mask: np.ndarray) -> list[tuple[int, int]]:
    """布尔掩码的连续 True 段 ``[(start, length), ...]``（形态偏移事件）。"""
    out: list[tuple[int, int]] = []
    i = 0
    n = int(mask.size)
    while i < n:
        if bool(mask[i]):
            j = i
            while j < n and bool(mask[j]):
                j += 1
            out.append((i, j - i))
            i = j
        else:
            i += 1
    return out


# ---------------------------------------------------------------- 可估性阶梯


def stratification_ladder(n: int, prereg: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """把「每个分辨率能测什么」用预注册判据算出来（不是经验拍脑袋）。"""
    cfg = prereg or PREREG
    out: list[dict[str, Any]] = []
    for w in cfg["windows"]:
        blocks = (int(w) - 1) // int(cfg["block"])
        out.append({
            "window": int(w),
            "n_slices": int(n) // int(w),
            "dropped": int(n) % int(w),
            "digit_shape_estimable": True,
            "run_shape_estimable": (int(n) // int(w)) > 0,
            "lag_profile_estimable": int(w) - 1 >= 2,
            "od_blocks": int(blocks),
            "od_estimable": blocks >= int(cfg["min_blocks"]),
            "c_kmax_estimable": S.estimable_kmax(int(w), int(cfg["kmax"]), int(cfg["min_events"])),
            "c_events_k2": round((int(w) - 1) * 0.25, 1),
            "c_events_k3": round((int(w) - 2) * 0.125, 1),
        })
    return out


# ---------------------------------------------------------------- 真实读数


def measure(series_by_pos: dict[str, np.ndarray],
            prereg: dict[str, Any] | None = None) -> dict[str, dict[tuple[str, int], np.ndarray]]:
    """真实数据逐切片形态读数。

    Returns:
        ``{"by_stat": {(stat, w): array}, "by_pos": {(stat, w, pos): array},
           "hot": {(w, pos): array}, "scan": {w: {pos: scan_result}}}``
    """
    cfg = prereg or PREREG
    by_stat: dict[tuple[str, int], list[np.ndarray]] = {}
    by_pos: dict[tuple[str, int, str], np.ndarray] = {}
    hot: dict[tuple[int, str], np.ndarray] = {}
    scan: dict[int, dict[str, Any]] = {}
    for w in cfg["windows"]:
        scan[w] = {}
        for p in POSITIONS:
            res = S.scan(series_by_pos[p], w, n_digit=10, block=int(cfg["block"]),
                         max_lag=int(cfg["max_lag"]), min_runs=int(cfg["min_runs"]),
                         min_blocks=int(cfg["min_blocks"]))
            scan[w][p] = res
            for stat, path in STATS:
                vals = S.collect(res, path)
                by_pos[(stat, w, p)] = vals
                by_stat.setdefault((stat, w), []).append(vals)
            hot[(w, p)] = np.array([_hot_digit(series_by_pos[p][st["start"]:st["end"]])
                                    for st in res["slices"]], dtype=int)
    return {
        "by_stat": {k: np.concatenate(v) for k, v in by_stat.items()},
        "by_pos": by_pos,
        "hot": hot,
        "scan": scan,
    }


def null_model(n: int, prereg: dict[str, Any] | None = None
               ) -> dict[str, Any]:
    """按**同一套切法**生成 i.i.d. 零分布（逐副本独立生成器）。"""
    cfg = prereg or PREREG
    r = int(cfg["n_perm"])
    digits = np.empty((r, len(POSITIONS), n), dtype=np.int8)
    for i in range(r):
        digits[i] = _rng(i).integers(0, 10, size=(len(POSITIONS), n), dtype=np.int8)
    pools: dict[tuple[str, int], list[np.ndarray]] = {}
    per_replica: dict[tuple[str, int], list[np.ndarray]] = {}
    for i in range(r):
        for pi, _p in enumerate(POSITIONS):
            for w in cfg["windows"]:
                res = S.scan(digits[i, pi], w, n_digit=10, block=int(cfg["block"]),
                             max_lag=int(cfg["max_lag"]), min_runs=int(cfg["min_runs"]),
                             min_blocks=int(cfg["min_blocks"]))
                for stat, path in STATS:
                    vals = S.collect(res, path)
                    pools.setdefault((stat, w), []).append(vals)
                    per_replica.setdefault((stat, w), []).append(vals)
    return {
        "digits": digits,
        "pool": {k: np.concatenate(v) for k, v in pools.items()},
        "per_replica": per_replica,
    }


def aggregate(real: dict[str, Any], null: dict[str, Any],
              prereg: dict[str, Any] | None = None) -> dict[str, Any]:
    """越界比 + 副本级 MC p + 持续性 + 前向验证触发计数。"""
    cfg = prereg or PREREG
    rule = cfg["aggregate_rule"]
    out: dict[str, Any] = {"stats": {}, "trigger": {}}
    for stat, _p in STATS:
        for w in cfg["windows"]:
            if stat.startswith("parity.od_index"):
                blocks = (int(w) - 1) // int(cfg["block"])
                if blocks < int(cfg["min_blocks"]):
                    out["stats"][f"{stat}@{w}"] = {"estimable": False,
                                                   "reason": f"子块数 {blocks} < {cfg['min_blocks']}"}
                    continue
            lo, hi = _band(null["pool"][(stat, w)])
            real_v = real["by_stat"][(stat, w)]
            r_exc = S.exceed_frac(real_v, lo, hi)
            n_exc = S.exceed_frac(null["pool"][(stat, w)], lo, hi)
            per_rep = np.array([S.exceed_frac(v, lo, hi)
                                for v in null["per_replica"][(stat, w)]])
            per_rep = per_rep[np.isfinite(per_rep)]
            mc_p = float((per_rep >= r_exc).mean()) if per_rep.size else float("nan")
            sus = 0
            per_pos: dict[str, Any] = {}
            for p in POSITIONS:
                v = real["by_pos"][(stat, w, p)]
                f = np.isfinite(v)
                m = np.zeros(v.size, dtype=bool)
                m[f] = (v[f] < lo) | (v[f] > hi)
                sus = max(sus, _max_sustained(m))
                per_pos[p] = {"exceed": S.exceed_frac(v, lo, hi), "n": int(f.sum()),
                              "sustained": _max_sustained(m)}
            out["stats"][f"{stat}@{w}"] = {
                "estimable": True,
                "band": {"p5": lo, "p95": hi},
                "real_exceed": r_exc,
                "null_exceed": n_exc,
                "ratio": (r_exc / n_exc) if (np.isfinite(n_exc) and n_exc > 0) else float("nan"),
                "mc_p": mc_p,
                "sustained_max": int(sus),
                "ratio_pass": bool(
                    np.isfinite(n_exc) and n_exc > 0 and r_exc / n_exc > float(rule["ratio_gt"])
                    and np.isfinite(mc_p) and mc_p < float(rule["alpha"])),
                "per_position": per_pos,
            }

    # 前向验证触发（W=50 用 digit.tv 越界掩码）
    w = int(cfg["windows"][1]) if len(cfg["windows"]) > 1 else int(cfg["windows"][0])
    lo, hi = _band(null["pool"][("digit.tv", w)])
    trig: dict[str, Any] = {"window": w, "per_position": {}}
    for p in POSITIONS:
        v = real["by_pos"][("digit.tv", w, p)]
        f = np.isfinite(v)
        m = np.zeros(v.size, dtype=bool)
        m[f] = (v[f] < lo) | (v[f] > hi)
        hots = real["hot"][(w, p)]
        n_single = int(m.sum())
        pair = m[:-1] & m[1:] if m.size > 1 else np.zeros(0, dtype=bool)
        same = pair & (hots[:-1] == hots[1:]) if pair.size else np.zeros(0, dtype=bool)
        eps = []
        for (start, length) in _runs_of(m):
            if length >= 2:
                eps.append({
                    "start_slice": int(start),
                    "length": int(length),
                    "same_hot": bool(length > 1 and np.all(hots[start:start + length]
                                                          == hots[start])),
                    "hot_digit": int(hots[start]),
                })
        trig["per_position"][p] = {"n_slices": int(m.size), "n_single": n_single,
                                    "n_pair": int(pair.sum()), "n_pair_same_hot": int(same.sum()),
                                    "episodes": eps}
    trig["total"] = {
        "n_single": sum(x["n_single"] for x in trig["per_position"].values()),
        "n_pair": sum(x["n_pair"] for x in trig["per_position"].values()),
        "n_pair_same_hot": sum(x["n_pair_same_hot"] for x in trig["per_position"].values()),
        "n_episodes_ge2": sum(len(x["episodes"]) for x in trig["per_position"].values()),
        "n_episodes_ge2_same_hot": sum(1 for x in trig["per_position"].values()
                                       for e in x["episodes"] if e["same_hot"]),
    }
    out["trigger"] = trig
    return out


# ---------------------------------------------------------------- 阳性对照（每次运行强制自带）


def self_control(null: dict[str, Any], prereg: dict[str, Any] | None = None) -> dict[str, Any]:
    """在 i.i.d. 副本上注入**单片局部偏移**，验证本层确有牙口。

    ⛔ 任何「无形态信号」结论都必须同时给出本对照：探测器看不见 vs 不存在，
    两者读数同形，只有对照能区分。
    """
    cfg = prereg or PREREG
    sc = cfg["self_control"]
    w = int(sc["window"])
    st = float(sc["strength"])
    lo, hi = _band(null["pool"][("digit.tv", w)])
    bounds = S.slice_bounds(int(null["digits"].shape[2]), w)
    n_try = int(sc["n_try"])
    n_rep = int(null["digits"].shape[0])

    # 池化级门槛：i.i.d. 副本全期 chi2 的 P95（与注入序列同长度）
    null_chi2 = []
    for i in range(min(n_rep, 60)):
        c = np.bincount(null["digits"][i, 0].astype(np.int64), minlength=10)[:10].astype(float)
        e = c.sum() / 10.0
        null_chi2.append(float(((c - e) ** 2 / e).sum()))
    chi_hi = float(np.percentile(null_chi2, 95))

    det_slice = det_pool = 0
    for t in range(n_try):
        rg = _rng(10_000 + t)
        ser = null["digits"][t % n_rep, 0].astype(np.int64).copy()
        idx = int(rg.integers(5, len(bounds) - 5))
        s, e = bounds[idx]
        seg = ser[s:e].copy()
        seg[rg.random(seg.size) < st] = int(rg.integers(0, 10))
        ser[s:e] = seg
        if S.digit_shape(np.bincount(ser[s:e], minlength=10)[:10])["tv"] > hi:
            det_slice += 1
        if chi2_of(ser) > chi_hi:
            det_pool += 1
    return {
        "window": w,
        "strength": st,
        "n_try": n_try,
        "slice_level_detect": det_slice,
        "pooled_level_detect": det_pool,
        "slice_band_p95": hi,
        "pooled_chi2_p95": chi_hi,
        "verdict": ("牙口成立（切片级 >> 池化级）" if det_slice > det_pool
                    else "⛔ 牙口不成立，本层结论不可用"),
    }


# ---------------------------------------------------------------- 组装


def build_report(csv_path: str | Path = _DEFAULT_CSV,
                 prereg: dict[str, Any] | None = None) -> dict[str, Any]:
    cfg = prereg or PREREG
    t0 = time.time()
    hist, last_period = load_hist_from_csv(csv_path)
    periods = sorted(hist)
    n = len(periods)
    series = {p: np.array([hist[k][p] for k in periods], dtype=np.int64) for p in POSITIONS}

    real = measure(series, cfg)
    null = null_model(n, cfg)
    agg = aggregate(real, null, cfg)
    ctrl = self_control(null, cfg)
    ladder = stratification_ladder(n, cfg)

    regimes: dict[str, Any] = {}
    for w in cfg["windows"]:
        tv = agg["stats"][f"digit.tv@{w}"]
        rd = agg["stats"][f"parity.dispersion_excess@{w}"]
        od = agg["stats"].get(f"parity.od_index@{w}", {"estimable": False})
        lab = S.scenario_label(
            digit_tv_exceed=tv.get("real_exceed", float("nan")),
            digit_tv_exceed_null=tv.get("null_exceed", float("nan")),
            run_disp_exceed=rd.get("real_exceed", float("nan")),
            run_disp_exceed_null=rd.get("null_exceed", float("nan")),
            od_exceed=od.get("real_exceed", float("nan")),
            od_exceed_null=od.get("null_exceed", float("nan")),
            sustained_slices=int(tv.get("sustained_max", 0)),
            digit_tv_p=tv.get("mc_p", float("nan")),
            run_disp_p=rd.get("mc_p", float("nan")),
            od_p=od.get("mc_p", float("nan")),
            alpha=float(cfg["aggregate_rule"]["alpha"]),
            tol=float(cfg["aggregate_rule"]["ratio_gt"]),
        )
        lab["estimable"] = bool(tv.get("estimable", False))
        regimes[f"W{w}"] = lab

    # ── 尺度无关读数（跨窗口唯一可比口径）──────────────────────────────
    scale_free: dict[str, Any] = {
        "statistic": "TV*sqrt(W)",
        "null": {k: S.SCALE_FREE_TV[k] for k in ("center", "scale", "p95", "p99")},
        "by_window": {},
    }
    for w in cfg["windows"]:
        tv = real["by_stat"][("digit.tv", w)]
        sf = np.array([S.scale_free_tv(x, w) for x in tv], dtype=float)
        sf = sf[np.isfinite(sf)]
        thr = S.tv_threshold(w)
        # ⛔ 必须并排给出**零分布自身**在同一阈值下的越界率：闭式阈值的实际假阳性
        # 随 W 在 3.0%~6.3% 间漂移，拿 5% 当参照会把正常漂移误读成信号。
        null_sf = np.array([S.scale_free_tv(x, w)
                            for x in null["pool"][("digit.tv", w)]], dtype=float)
        null_sf = null_sf[np.isfinite(null_sf)]
        cut = float(S.SCALE_FREE_TV["p95"])
        scale_free["by_window"][f"W{w}"] = {
            "tv_threshold": thr,
            "scale_free_p50": float(np.median(sf)) if sf.size else float("nan"),
            "scale_free_p95": float(np.percentile(sf, 95)) if sf.size else float("nan"),
            "frac_above_threshold": float((sf > cut).mean()) if sf.size else float("nan"),
            "null_frac_above_threshold": float((null_sf > cut).mean())
            if null_sf.size else float("nan"),
            "ratio_vs_null": float(((sf > cut).mean()) / ((null_sf > cut).mean()))
            if (sf.size and null_sf.size and float((null_sf > cut).mean()) > 0) else float("nan"),
        }
    scale_free["minimax"] = S.minimax_window()
    scale_free["window_power"] = S.window_power_table()
    scale_free["detection_rules"] = S.detection_rules()

    raw_rows = 0
    if _RAW_TRUTH.exists():
        raw_rows = len(_RAW_TRUTH.read_text(encoding="utf-8", errors="replace").splitlines())
    digest = hashlib.sha256(Path(csv_path).read_bytes()).hexdigest()[:16]

    return {
        "schema": SCHEMA,
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "elapsed_sec": round(time.time() - t0, 1),
        "data": {
            "csv": str(Path(csv_path).relative_to(_ROOT)) if Path(csv_path).is_relative_to(_ROOT)
            else str(csv_path),
            "csv_sha256_16": digest,
            "rows": n,
            "last_period": last_period,
            "raw_truth_rows": raw_rows,
            "dual_source_consistent": raw_rows == n,
        },
        "prereg": cfg,
        "ladder": ladder,
        "readings": agg["stats"],
        "scale_free": scale_free,
        "trigger": agg["trigger"],
        "self_control": ctrl,
        "regime": regimes,
        "disclaimer": _DISCLAIMER,
    }


def _fmt(x: Any, nd: int = 4) -> str:
    try:
        v = float(x)
    except (TypeError, ValueError):
        return str(x)
    if not np.isfinite(v):
        return "N/A"
    return f"{v:.{nd}f}"


def print_summary(rep: dict[str, Any]) -> None:
    d = rep["data"]
    print(f"SHORT_SLICE_SHAPE rows={d['rows']} last_period={d['last_period']} "
          f"sha256_16={d['csv_sha256_16']} dual_source={d['dual_source_consistent']}")
    print("\n[ladder] 各分辨率可测什么（预注册判据）")
    print(f"  {'W':>4s} {'slices':>7s} {'C(k)kmax':>9s} {'od子块':>7s} {'od可估':>7s}")
    for row in rep["ladder"]:
        print(f"  {row['window']:>4d} {row['n_slices']:>7d} {row['c_kmax_estimable']:>9d} "
              f"{row['od_blocks']:>7d} {str(row['od_estimable']):>7s}")
    print("\n[readings] 越界比 vs 同切法零期望")
    print(f"  {'stat@W':<30s} {'P5':>8s} {'P95':>8s} {'real':>7s} {'null':>7s} "
          f"{'ratio':>6s} {'p':>6s} {'sust':>5s}")
    for key, r in rep["readings"].items():
        if not r.get("estimable", True):
            print(f"  {key:<30s} {'--':>8s} {'--':>8s} {'N/A':>7s} {'N/A':>7s} "
                  f"{'N/A':>6s} {'N/A':>6s} {'N/A':>5s}  ({r.get('reason','')})")
            continue
        print(f"  {key:<30s} {_fmt(r['band']['p5'],3):>8s} {_fmt(r['band']['p95'],3):>8s} "
              f"{_fmt(r['real_exceed'],4):>7s} {_fmt(r['null_exceed'],4):>7s} "
              f"{_fmt(r['ratio'],2):>6s} {_fmt(r['mc_p'],3):>6s} {r['sustained_max']:>5d}")
    sf = rep["scale_free"]
    print(f"\n[scale-free] TV*sqrt(W) 跨窗口可比读数（零分布 P50={sf['null']['center']:.3f} "
          f"P95={sf['null']['p95']:.3f}）")
    print(f"  {'W':>4s} {'裸阈值1.7/√W':>12s} {'实测P50':>9s} {'实测P95':>9s} "
          f"{'>阈(真实)':>10s} {'>阈(零)':>9s} {'比值':>6s}")
    for k, v in sf["by_window"].items():
        print(f"  {k[1:]:>4s} {_fmt(v['tv_threshold'],4):>12s} "
              f"{_fmt(v['scale_free_p50'],4):>9s} {_fmt(v['scale_free_p95'],4):>9s} "
              f"{_fmt(v['frac_above_threshold'],3):>10s} "
              f"{_fmt(v['null_frac_above_threshold'],3):>9s} "
              f"{_fmt(v['ratio_vs_null'],2):>6s}")
    mm = sf["minimax"]
    print(f"  极小极大窗口 W={mm['window']}（最差情形功效 {mm['worst_case_power']:.2f}，"
          f"与常量一致={mm['consistent']}）")
    print(f"  窗宽规则：{'；'.join(r['rule']+':'+r['do'] for r in sf['detection_rules'][:3])}")

    t = rep["trigger"]
    print(f"\n[trigger] 前向验证（W={t['window']}，digit.tv 越界）")
    print(f"  单片越界 {t['total']['n_single']}；连续2片 {t['total']['n_pair']}；"
          f"连续2片且同热号 {t['total']['n_pair_same_hot']}")
    print(f"  形态偏移事件(>=2片) {t['total']['n_episodes_ge2']}，其中同热号 "
          f"{t['total']['n_episodes_ge2_same_hot']}")
    for p, v in t["per_position"].items():
        if v["episodes"]:
            desc = ", ".join(f"片{e['start_slice']}起x{e['length']}(热号{e['hot_digit']}"
                             f"{'同' if e['same_hot'] else '变'})" for e in v["episodes"])
            print(f"    {p}: {desc}")
    print(f"  零假设参考：连续2片假触发率 0.0017，+同热号 0.0001（61600 配对实测）")
    c = rep["self_control"]
    print(f"\n[self_control] 注入 strength={c['strength']} 单片 ⇒ 切片级 {c['slice_level_detect']}"
          f"/{c['n_try']}，池化级 {c['pooled_level_detect']}/{c['n_try']}  [{c['verdict']}]")
    print("\n[regime] 场景判定")
    for k, v in rep["regime"].items():
        print(f"  {k:<6s} {v['regime']:<18s} {v['rationale']}")
        print(f"         action: {v['action']}")


def main() -> int:
    ap = argparse.ArgumentParser(description="短期切片形态读数（旁路只读）")
    ap.add_argument("--csv", default=str(_DEFAULT_CSV))
    ap.add_argument("--date", default="")
    ap.add_argument("--fast", action="store_true", help="小样本自检模式（不落盘定稿）")
    args = ap.parse_args()

    cfg = dict(PREREG)
    if args.fast:
        cfg["n_perm"] = 8
        cfg["windows"] = [20, 50]
        cfg["self_control"] = {"strength": 0.5, "n_try": 6, "window": 50}

    try:
        rep = build_report(args.csv, cfg)
    except Exception as exc:  # 黄金范式：异常收敛为 severity，不抛穿
        print(f"SHORT_SLICE_SHAPE_ERROR {type(exc).__name__}: {exc}")
        return 3

    print_summary(rep)
    if args.fast:
        print("\n[fast] 未落盘")
        return 0

    day = args.date or datetime.now().strftime("%Y%m%d")
    payload = json.dumps(rep, ensure_ascii=False, indent=2)
    for name in (f"short_slice_shape_{day}.json", "short_slice_shape_latest.json"):
        _atomic_write(_LOG_DIR / name, payload)
    print(f"\nSHORT_SLICE_SHAPE_OK wrote {_LOG_DIR / ('short_slice_shape_' + day + '.json')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
