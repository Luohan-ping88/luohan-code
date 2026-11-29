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

FDR-BH：跨 5 位置 × 3 窗口 × 3 方向 = 45 检验做多重比较校正；
  FDR 通过数=0 即**未达准入门 → 不提权**（诚实留白，不作定性否决）。

【2026-09-10 语义限定·客户范式修订】
  旧口径「未通过即判死」的准确含义是**准入闸门**语义：**未达准入门 → 不提权**、
  不纳入可信集、不宣称边缘。
  它**不表示**该方向被判定为噪声/伪信号；全历史统计会把「仅对当前开奖趋势有效」的
  局部模式稀释，稀释结果只作准入读数（不提权），更**不得用于回溯否决**局部模式。
  局部模式只做**条件类比 + 波动范围**描述：src/core/analysis/local_state_kinetics.py。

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
from typing import Any

from src.core.utils.logger import get_logger

# 项目根 (F:\PL5) 引导：直接 `python src/core/analysis/direction_arbiter.py` 运行时，
# 解释器只把本文件所在目录放进 sys.path，导致 `from src.core.config` 失败。
# 经 `python -m` 或生产 (self_learning 导入) 上下文时 src 已在 path，此引导为 no-op。
_PROJ_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
if _PROJ_ROOT not in sys.path:
    sys.path.insert(0, _PROJ_ROOT)

import numpy as np  # noqa: E402

from src.core.analysis.d2_reeval_policy import (  # noqa: E402
    read_state,
    signature_token,
    structural_break_signature,
)
from src.core.config import MODELS_DIR  # noqa: E402
from src.core.stats import bh_qvalues  # noqa: E402

# 【O-32 A-03 2026-09-30】迁移至 PL5 命名空间：原 __name__ logger 的 INFO
# 被 root handler（WARNING 级）静默丢弃；DetailFormatter 剥离 "PL5." 前缀后
# 渲染标签与本迁移前逐字符相同。
logger = get_logger(__name__)

POSITIONS = ["wan", "qian", "bai", "shi", "ge"]
_STATE_PATH = os.path.join(MODELS_DIR, "direction_arbiter_state.json")
_WINDOWS_W = (10, 20, 30)   # revert/momentum 短尺度（W=10 经窗口扫描验证为甜点）
_DRIFT_R = 50               # drift 长尺度频率偏离检测窗
_N_PERM = 500               # 置换零分布样本数（FDR 筛查分辨率 0.002）
_SEED = 20260902

# ── C4 跨时间多重比较暴露（2026-09-09）────────────────────────────────────
# 背景：C 方案把 D2 从「存在即不重算」改成「每周期重算 / 断点触发重算」。重算越频繁，
# 假阳性机会越多：D2 内部的 FDR-BH + 500 置换只控制**单次重算内** 45 个检验的 FPR，
# 控制不了**跨时间反复重测**的累计 FPR —— 45 检验 × 每天 1 次 × 30 天 = 1350 次机会，
# 长期必然撞出假阳性。
# 本模块的职责边界（纪律）：**只如实记录与暴露**累计重估计数，供报告读者与统计设计
# 者判断，**绝不**把累计次数当作显著性校正参数去调阈值/alpha —— 那是统计设计决策。
_REEVAL_KEYS_DEFAULT: dict[str, Any] = {
    "n_reevaluations": 0,
    "first_generated_at": None,
    "last_reevaluated_at": None,
    "n_drift_fdr_pass_cumulative": 0,  # nosec B105 -- 状态字段名含敏感子串, 值为数值, 非凭据
    "n_any_edge_cumulative": 0,
    "last_trigger": None,
    "last_break_signature": None,
}


def _load_previous_reevaluation(state_path: str) -> dict[str, Any]:
    """读取上一次裁决 state 中的累计重估元数据（向后兼容：旧 state 无此字段 -> 全 0/None）。

    Args:
        state_path: D2 state 路径（可被 monkeypatch 指向 tmp，便于测试隔离）。

    Returns:
        规范化后的累计重估元数据 dict（键齐全，缺失项取默认）。
    """
    prev = read_state(state_path) or {}
    raw = prev.get("reevaluation")
    meta = dict(_REEVAL_KEYS_DEFAULT)
    if isinstance(raw, dict):
        for k in _REEVAL_KEYS_DEFAULT:
            if k in raw:
                meta[k] = raw[k]
    # 旧 state（2026-09-02 落盘）没有 reevaluation 段：首次裁决时间取 state 自身的
    # generated_at，累计重算次数按 0 计（本次落盘后记为第 1 次）。
    if meta.get("first_generated_at") in (None, ""):
        meta["first_generated_at"] = prev.get("generated_at")
    try:
        meta["n_reevaluations"] = int(meta.get("n_reevaluations") or 0)
    except (TypeError, ValueError):
        meta["n_reevaluations"] = 0
    try:
        meta["n_drift_fdr_pass_cumulative"] = int(meta.get("n_drift_fdr_pass_cumulative") or 0)
    except (TypeError, ValueError):
        meta["n_drift_fdr_pass_cumulative"] = 0
    try:
        meta["n_any_edge_cumulative"] = int(meta.get("n_any_edge_cumulative") or 0)
    except (TypeError, ValueError):
        meta["n_any_edge_cumulative"] = 0
    return meta


# --------------------------------------------------------------------- 数据
def _load_series() -> dict[str, np.ndarray]:
    path = os.path.join("data", "raw", "pl5_history.txt")
    if not os.path.exists(path):
        return {}
    cols: dict[str, list[int]] = {p: [] for p in POSITIONS}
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
    except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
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
def _oos_three_ways(seq: np.ndarray, W: int, R: int) -> dict[str, float]:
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
def _perm_p(seq: np.ndarray, W: int, R: int, rng: np.random.Generator, n_perm: int) -> dict[str, float]:
    """打乱整条序列，重算三方向 OOS 命中，返回观测相对置换的 p 值（越大越不显著）。"""
    obs = _oos_three_ways(seq, W, R)
    if not obs.get("available"):
        return {"available": False}
    om, orv, od = obs["hit_momentum"], obs["hit_revert"], obs["hit_drift"]
    cnt_m = cnt_r = cnt_d = 0
    len(seq)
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
def _fdr_bh(pvals: list[float], alpha: float = 0.05) -> list[bool]:
    """返回与 pvals 同序的 bool 列表：True=通过 FDR 校正。

    【审计 M1 2026-10-25】改为 canonical ``bh_qvalues``。原实现用
    ``sig[order[rank:]] = True`` 把较大的 p 值也标为显著，方向与 BH 相反；
    本次迁移同时修复该语义错误。
    """
    valid = [float(p) for p in pvals if p is not None]
    if not valid:
        return [False] * len(pvals)
    q = bh_qvalues(valid)
    sig = [bool(x <= alpha) for x in q]
    out = [False] * len(pvals)
    j = 0
    for i, p in enumerate(pvals):
        if p is not None:
            out[i] = sig[j]
            j += 1
    return out


# --------------------------------------------------------------------- 主流程
def run_direction_arbiter(trigger: str | None = None) -> dict[str, Any]:
    """跑一次 D2 三方向裁决并落盘（含 C4 累计重估元数据）。

    Args:
        trigger: 本次重算的触发原因，写入 state 供审计。取值
            ``bootstrap``(首次自举) / ``stale``(老化) / ``structural_break``(新断点) /
            ``manual``(手工或脚本调用)。为 None 时自动推断。

    Returns:
        裁决结果 dict（与落盘内容一致，额外带 elapsed_sec）。
    """
    t0 = time.time()
    prev_meta = _load_previous_reevaluation(_STATE_PATH)
    # C3：记录本次重算「当时」的断点签名 —— 下次判「新断点」时与之比对，保证幂等。
    break_token_now = signature_token(structural_break_signature())
    if trigger is None:
        trigger = "bootstrap" if int(prev_meta.get("n_reevaluations") or 0) == 0 else "manual"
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
        rec["fdr_momentum"] = bool(fdr_pass[k])
        k += 1
        rec["fdr_revert"] = bool(fdr_pass[k])
        k += 1
        rec["fdr_drift"] = bool(fdr_pass[k])
        k += 1

    n_sig = sum(1 for rec in results if rec["fdr_momentum"] or rec["fdr_revert"] or rec["fdr_drift"])
    # drift 方向是否通过（P3 激活先决）
    drift_pass = [rec for rec in results if rec["fdr_drift"]]
    generated_at = time.strftime("%Y-%m-%d %H:%M:%S")

    # ── C4 累计重估元数据（跨时间多重比较的**暴露**，非校正）────────────────
    n_reeval = int(prev_meta.get("n_reevaluations") or 0) + 1
    drift_cum = int(prev_meta.get("n_drift_fdr_pass_cumulative") or 0) + (1 if drift_pass else 0)
    edge_cum = int(prev_meta.get("n_any_edge_cumulative") or 0) + (1 if n_sig > 0 else 0)
    first_at = prev_meta.get("first_generated_at") or generated_at
    reevaluation: dict[str, Any] = {
        "n_reevaluations": n_reeval,
        "first_generated_at": first_at,
        "last_reevaluated_at": generated_at,
        "n_drift_fdr_pass_cumulative": drift_cum,
        "n_any_edge_cumulative": edge_cum,
        "last_trigger": trigger,
        "last_break_signature": break_token_now,
        "note": (
            "跨时间多重比较暴露：D2 内部 FDR-BH+置换仅控制单次重算内 45 检验的 FPR，"
            "不控制跨时间反复重测的累计 FPR（45 × 每天1次 × 30天 = 1350 次机会）。"
            "本段仅如实记录累计重估历史供报告读者判断，**未被用作**任何阈值/alpha 的校正参数。"
        ),
    }

    out: dict[str, Any] = {
        "ok": True,
        "n_periods": int(n),
        "generated_at": generated_at,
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
            "no_edge(三方向均未达准入门 -> 不提权, 不宣称边缘; 非判定为噪声/伪信号, "
            "不得用于回溯否决局部时效性模式)"
            if n_sig == 0 else
            "edge_candidate(存在 FDR 通过方向 -> 交 D5 + 经验回放 Wilson 门裁决)"
        ),
        "reevaluation": reevaluation,
        "detail": results,
    }
    try:
        os.makedirs(MODELS_DIR, exist_ok=True)
        with open(_STATE_PATH, "w", encoding="utf-8") as fh:
            json.dump(out, fh, ensure_ascii=False, indent=2, default=str)
        logger.info(f"[direction_arbiter] 已落盘 {_STATE_PATH} (FDR通过={n_sig}/{len(all_p)}, "
                    f"drift通过={len(drift_pass)})")
    except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
        logger.warning(f"[direction_arbiter] 落盘失败(非致命): {e}")
    out["elapsed_sec"] = round(time.time() - t0, 1)

    # ── 影子赛道挂钩（DEFAULT OFF；未显式 enable 不生效，绝不改生产行为）──
    try:
        from src.core.analysis import shadow_track_adapters as _sta
        if _sta.is_shadow_enabled("direction_arbiter_d2"):
            _sta.shadow_propose(
                "direction_arbiter_d2",
                hypothesis=f"D2 重算触发={trigger} n_sig={n_sig} drift_pass={len(drift_pass)}",
            )
        # 【影子赛道·窗口重置】C3 结构性变点触发时重置全部活跃赛道观测窗口。
        # 复用本函数已算好的 break_token_now（structural_break_signature 规范化），
        # 仅当「任意 site 已启用」才生效（shadow_reset_windows 内部自判），否则零副作用。
        if trigger == "structural_break":
            _sta.shadow_reset_windows(reason="structural_break", token=break_token_now)
    except Exception:
        logger.warning(
            "[direction_arbiter] 影子赛道挂钩异常(非阻断，默认 OFF，已留痕)", exc_info=True
        )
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
