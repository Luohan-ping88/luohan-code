# -*- coding: utf-8 -*-
"""
direction_arbiter.py — 方向判别器 D2（Layer D 只读落地，需 A/B 待命）
=======================================================================

【只读·不写生产权重·不触碰 latest.json/pkl】本模块把 polarization_reversion_probe.py
(2026-09-02, 7709 期, FDR 0/195) 的"方向"结论**升级为可证伪的方向判别器**：对每个偏振
事件同时检验三个方向的 walk-forward 样本外(OOS)预测力，让*数据*裁决方向，而非硬编码押
over（这是原 Layer B 致命缺口：只押 momentum 失败就误判整现象零预测力）。

三方向（每个都是"下一期 digit 的 Top-8 命中" OOS 检验）：
  · revert    : 押"窗口内最欠频 digit 会回补"（排除 W 窗内 2 个最频 digit）。
  · momentum  : 押"窗口内最频 digit 继续"（取 W 窗内 8 个最频 digit）。
  · drift     : 长尺度(50 期)频率偏离检测(CUSUM 式阈值门) -> 检出"热 digit"则押其所在
                trailing-R Top-8；未检出则退化为 momentum。这是 D5 体制切换的主攻向量。

零分布纪律（★ 复用 2026-09-02 统计陷阱教训）：
  · 一切 OOS 命中率的零分布由"打乱整条序列"得到（破坏一切时序结构 -> i.i.d. 基准），
    绝不用直觉的 0.80/0.5。
  · 符号/离散化统计量同理须置换，本模块不引入任何直觉零分布。

FDR-BH：跨 5 位置 × 3 窗口 × 3 方向 = 45 检验做多重比较校正；FDR 通过数=0 即诚实"证伪收手"。

生产接线纪律：
  · 只消费历史 + 只写自有 state 文件 models/direction_arbiter_state.json（新文件，运行进程
    不读写），绝不碰 structural_break_state.json / latest.json / *.pkl。
  · 本模块只出"方向裁决读数"，不写任何预测数值/权重/top_k；若 drift 方向 FDR 通过，
    才由 D5 (regime_exploiter) 在经验回放 Wilson 门 + A/B 待命下产出候选覆盖，仍只建议不动作。
  · 当前仅作"变化感知器"：每天如实报告三方向裁决，供 self_learning 第 11 类建议消费。
"""

from __future__ import annotations

import json
import logging
import os
import sys
import time
from typing import Any, Dict, List, Tuple

# 项目根 (F:\PL5) 引导：直接 `python src/core/analysis/direction_arbiter.py` 运行时，
# 解释器只把本文件所在目录放进 sys.path，导致 `from src.core.config` 失败。
# 经 `python -m` 或生产 (self_learning 导入) 上下文时 src 已在 path，此引导为 no-op。
_PROJ_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
if _PROJ_ROOT not in sys.path:
    sys.path.insert(0, _PROJ_ROOT)

import numpy as np

from src.core.config import MODELS_DIR

logger = logging.getLogger(__name__)

POSITIONS = ["wan", "qian", "bai", "shi", "ge"]
_STATE_PATH = os.path.join(MODELS_DIR, "direction_arbiter_state.json")
_WINDOWS_W = (10, 20, 30)   # revert/momentum 短尺度（W=10 经窗口扫描验证为甜点）
_DRIFT_R = 50               # drift 长尺度频率偏离检测窗
_N_PERM = 500               # 置换零分布样本数（FDR 筛查分辨率 0.002）
_SEED = 20260902


# --------------------------------------------------------------------- 数据
def _load_series() -> Dict[str, np.ndarray]:
    path = os.path.join("data", "raw", "pl5_history.txt")
    if not os.path.exists(path):
        return {}
    cols: Dict[str, List[int]] = {p: [] for p in POSITIONS}
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as fh:
            for line in fh:
                parts = line.split()
                if len(parts) < 7:
                    continue
                try:
                    _ = int(parts[0])
                    ds = [int(parts[2 + i]) for i in range(5)]
                except (ValueError, IndexError):
                    logger.warning('[silent-except] src/core/analysis/direction_arbiter.py:L77 in _load_series: (ValueError, IndexError) 异常被静默吞掉，已留痕', exc_info=True)
                    continue
                for p, d in zip(POSITIONS, ds):
                    cols[p].append(d)
    except Exception as e:
        logger.warning(f"[direction_arbiter] 历史读取失败: {e}")
        return {}
    return {p: np.asarray(cols[p], dtype=int) for p in POSITIONS}


def _rolling_counts(seq: np.ndarray, W: int) -> np.ndarray:
    """行 i -> 窗口 seq[i:W+i] 的 (m,10) 频数；m = n-W。严格无泄漏。"""
    n = len(seq)
    oh = np.zeros((n, 10), dtype=np.float64)
    oh[np.arange(n), seq.astype(int)] = 1.0
    cum = np.vstack([np.zeros((1, 10)), np.cumsum(oh, axis=0)])
    return cum[W:] - cum[:-W]


# --------------------------------------------------------------------- 单位置 OOS 三方向
def _oos_three_ways(seq: np.ndarray, W: int, R: int) -> Dict[str, float]:
    """对单位置序列做 walk-forward OOS，返回三方向 Top-8 命中 + drift 细则。

    预测点 t = W..n-1，窗口 = seq[t-W:t)，目标 = seq[t]（无泄漏）。
    """
    n = len(seq)
    if n < max(W, R) + 50:
        return {"available": False}
    C = _rolling_counts(seq, W)          # (m,10), m = n-W
    target = seq[W:].astype(int)         # (m,)
    m = len(target)
    # 行内频次排名 0..9（9=最频, 0=最欠频）
    order = np.argsort(np.argsort(C, axis=1))
    y_rank = order[np.arange(m), target]  # (m,)
    hit_mom = float(np.mean(y_rank >= 2))   # 8 最频 -> 押 momentum
    hit_rev = float(np.mean(y_rank <= 7))   # 8 最欠频 -> 押 revert（排除 2 最频）

    # drift：长尺度 trailing-R 频率偏离检测（CUSUM 式阈值门），全向量化
    se = float(np.sqrt(0.1 * 0.9 / R))
    thr = 0.1 + 2.0 * se                  # ≈0.185 @R=50
    oh = np.zeros((n, 10), dtype=np.float64)
    oh[np.arange(n), seq.astype(int)] = 1.0
    cum = np.vstack([np.zeros((1, 10)), np.cumsum(oh, axis=0)])  # (n+1,10)
    t_arr = W + np.arange(m)              # 每个预测点的绝对位置
    valid_mask = t_arr >= R              # 仅 t>=R 的预测点有 trailing 窗
    nv_idx = np.where(valid_mask)[0]
    hit_drift_arr = (y_rank >= 2).astype(np.float64)  # 默认退化为 momentum
    fire = 0
    hot_hit = 0
    if nv_idx.size > 0:
        ti = t_arr[nv_idx]                          # (nv,)
        tr = cum[ti] - cum[ti - R]                  # (nv,10) trailing-R 计数
        freq = tr / R
        h = np.argmax(tr, axis=1)                   # (nv,) 热 digit
        fired = freq[np.arange(len(ti)), h] > thr   # (nv,) 检出体制
        tr_order = np.argsort(np.argsort(tr, axis=1))
        yv = target[nv_idx]
        hit_drift_valid = (tr_order[np.arange(len(ti)), yv] >= 2).astype(np.float64)
        # 仅"检出"的行用 drift 裁决覆盖默认 momentum
        fired_idx = nv_idx[fired]
        hit_drift_arr[fired_idx] = hit_drift_valid[fired]
        fire = int(fired.sum())
        hot_hit = int((yv[fired] == h[fired]).sum())
    valid = int(m)
    hit_drift = float(hit_drift_arr.mean())
    fire_rate = fire / valid if valid else 0.0
    hot_hit_cond = (hot_hit / fire) if fire else None

    return {
        "available": True,
        "n_oos": int(m),
        "hit_momentum": round(hit_mom, 4),
        "hit_revert": round(hit_rev, 4),
        "hit_drift": round(hit_drift, 4),
        "drift_fire_rate": round(fire_rate, 4),
        "drift_hot_hit_cond": round(hot_hit_cond, 4) if hot_hit_cond is not None else None,
    }


# --------------------------------------------------------------------- 置换零分布
def _perm_p(seq: np.ndarray, W: int, R: int, rng: np.random.Generator, n_perm: int) -> Dict[str, float]:
    """打乱整条序列，重算三方向 OOS 命中，返回观测相对置换的 p 值（越大越不显著）。"""
    obs = _oos_three_ways(seq, W, R)
    if not obs.get("available"):
        return {"available": False}
    om, orv, od = obs["hit_momentum"], obs["hit_revert"], obs["hit_drift"]
    cnt_m = cnt_r = cnt_d = 0
    n = len(seq)
    for _ in range(n_perm):
        sp = rng.permutation(seq)
        ps = _oos_three_ways(sp, W, R)
        if not ps.get("available"):
            continue
        if ps["hit_momentum"] >= om:
            cnt_m += 1
        if ps["hit_revert"] >= orv:
            cnt_r += 1
        if ps["hit_drift"] >= od:
            cnt_d += 1
    denom = max(n_perm, 1)
    return {
        "available": True,
        "p_momentum": round(cnt_m / denom, 4),
        "p_revert": round(cnt_r / denom, 4),
        "p_drift": round(cnt_d / denom, 4),
    }


# --------------------------------------------------------------------- FDR-BH
def _fdr_bh(pvals: List[float], alpha: float = 0.05) -> List[bool]:
    """返回与 pvals 同序的 bool 列表：True=通过 FDR 校正。"""
    arr = np.asarray([p for p in pvals if p is not None], dtype=float)
    if len(arr) == 0:
        return [False] * len(pvals)
    order = np.argsort(arr)
    m = len(arr)
    sig = np.zeros(m, dtype=bool)
    prev = False
    for rank, idx in enumerate(order):
        thr = (rank + 1) / m * alpha
        # BH step-up：从最小 p 起，最后一个满足 p<=thr 及其之后全部显著
        if arr[idx] <= thr:
            sig[order[rank:]] = True
            prev = True
            break
    # 还原到原始顺序（仅对有效 p）
    out = [False] * len(pvals)
    j = 0
    for i, p in enumerate(pvals):
        if p is not None:
            out[i] = bool(sig[j])
            j += 1
    return out


# --------------------------------------------------------------------- 主流程
def run_direction_arbiter() -> Dict[str, Any]:
    t0 = time.time()
    series = _load_series()
    if not series:
        return {"ok": False, "error": "历史加载失败"}
    rng = np.random.default_rng(_SEED)
    n = len(series["wan"])

    results = []
    all_p = []
    for W in _WINDOWS_W:
        for pos in POSITIONS:
            obs = _oos_three_ways(series[pos], W, _DRIFT_R)
            if not obs.get("available"):
                continue
            perm = _perm_p(series[pos], W, _DRIFT_R, rng, _N_PERM)
            rec = {"window": W, "position": pos, **obs, **perm}
            results.append(rec)
            all_p.append(perm["p_momentum"])
            all_p.append(perm["p_revert"])
            all_p.append(perm["p_drift"])

    fdr_pass = _fdr_bh(all_p, alpha=0.05)
    # 回写每条记录的 fdr 标志（顺序与 all_p 对应）
    k = 0
    for rec in results:
        rec["fdr_momentum"] = bool(fdr_pass[k]); k += 1
        rec["fdr_revert"] = bool(fdr_pass[k]); k += 1
        rec["fdr_drift"] = bool(fdr_pass[k]); k += 1

    n_sig = sum(1 for rec in results if rec["fdr_momentum"] or rec["fdr_revert"] or rec["fdr_drift"])
    # drift 方向是否通过（P3 激活先决）
    drift_pass = [rec for rec in results if rec["fdr_drift"]]

    out: Dict[str, Any] = {
        "ok": True,
        "n_periods": int(n),
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "design": "Layer D · D2 方向判别器 (revert/momentum/drift, OOS+perm+FDR-BH)",
        "windows": list(_WINDOWS_W),
        "drift_R": _DRIFT_R,
        "n_perm": _N_PERM,
        "baseline_top8": 0.80,
        "n_tests": len(all_p),
        "n_fdr_pass": int(sum(fdr_pass)),
        "any_edge": n_sig > 0,
        "drift_direction_passed": len(drift_pass) > 0,
        "verdict": (
            "no_edge(三方向均被证伪 -> 证伪收手, 不宣称边缘)"
            if n_sig == 0 else
            "edge_candidate(存在 FDR 通过方向 -> 交 D5 + 经验回放 Wilson 门裁决)"
        ),
        "detail": results,
    }
    try:
        os.makedirs(MODELS_DIR, exist_ok=True)
        with open(_STATE_PATH, "w", encoding="utf-8") as fh:
            json.dump(out, fh, ensure_ascii=False, indent=2, default=str)
        logger.info(f"[direction_arbiter] 已落盘 {_STATE_PATH} (FDR通过={n_sig}/{len(all_p)}, "
                    f"drift通过={len(drift_pass)})")
    except Exception as e:
        logger.warning(f"[direction_arbiter] 落盘失败(非致命): {e}")
    out["elapsed_sec"] = round(time.time() - t0, 1)
    return out


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    res = run_direction_arbiter()
    print(json.dumps({k: v for k, v in res.items() if k != "detail"}, ensure_ascii=False, indent=2))
    print("--- per (window,position) 三方向命中 / p / FDR ---")
    for r in res.get("detail", []):
        print(f"  W={r['window']} {r['position']}: "
              f"mom={r['hit_momentum']}(p={r['p_momentum']},FDR={r['fdr_momentum']}) "
              f"rev={r['hit_revert']}(p={r['p_revert']},FDR={r['fdr_revert']}) "
              f"drift={r['hit_drift']}(p={r['p_drift']},FDR={r['fdr_drift']}) "
              f"fire={r['drift_fire_rate']} hot|fire={r['drift_hot_hit_cond']}")
