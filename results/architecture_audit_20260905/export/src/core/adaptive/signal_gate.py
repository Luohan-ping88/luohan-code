"""src/core/adaptive/signal_gate.py

逐期信号门控 / 选择性预测 (selective prediction) —— 用户 2026-08-14 定稿范式。

核心思想: lottery 序列 = 多数期为 i.i.d. 噪声 + 少数期存在真实结构
(regime / 异常 / 模式重现)。智能模型应先判断「这期有没有信号」, 仅对
信号期高置信输出并加权 top-N, 对其余期诚实标注「无信号 / 低置信」。

本模块实现四块:
  A. SignalDetector        : 基于开奖前合法可得的 6 模型分布, 计算逐期信号分 s∈[0,1]
                             (无泄漏: 全部来自预测时已有的模型输出, 不含开奖后信息)
  B. 条件化 FDR 检验       : 历史中 s>阈值的子集上, top-N 命中率是否显著 > 基线(0.80)
                             (walk-forward + 二项检验 + FDR-BH + 置换零分布门)
  C. 选择性策略           : 高信号期提升/信任 top-N (锐化概率、标注 high conviction);
                             低信号期标注 low/none
  D. 新成功指标           : 覆盖度 ↔ 标记子集命中率, 落盘 logs/signal_gate_ledger.jsonl

所有统计判定均过 FDR-BH + 置换零分布门, 证伪即收手, 绝不注入伪信号。
"""

import json
import math
import os
import time
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

from src.core.config import LOGS_DIR, MODELS_DIR
from src.core.evaluation.walkforward_evaluator import (
    BASELINE,
    POSITIONS,
    binomial_two_sided_p,
    fdr_bh,
)
import logging

K_DEFAULT = 8
BASELINE_DEFAULT = BASELINE[K_DEFAULT]  # 0.80

MODEL_KEYS = ["stacking", "hmm", "copula", "bsts", "mamba", "itransformer"]

_LEDGER_PATH = os.path.join(LOGS_DIR, "signal_gate_ledger.jsonl")
_STATE_PATH = os.path.join(MODELS_DIR, "signal_gate_state.json")


# ----------------------------------------------------------------------
# 工具
# ----------------------------------------------------------------------
def _entropy(p: np.ndarray) -> float:
    """香农熵（自然对数）；输入按和归一化（1e-12 平滑），零向量熵为 0。"""

    p = np.asarray(p, dtype=float)
    p = p / (p.sum() + 1e-12)
    nz = p[p > 1e-12]
    return float(-np.sum(nz * np.log(nz)))


def _concentration(p: np.ndarray) -> float:
    """信息熵集中度的归一化: 1 - H(p)/log(10) ∈ [0,1]; 分布越尖越高。"""
    return 1.0 - _entropy(p) / math.log(10.0)


def _get_dist(d: Dict[str, Any], key: str) -> Optional[np.ndarray]:
    """从模型分布 dict 取 10 维概率向量，兼容 ``key``/``p_key`` 字段名；形状不符返回 None。"""

    for k in (key, "p_" + key):
        if k in d:
            v = d[k]
            if v is not None:
                arr = np.asarray(v, dtype=float)
                if arr.shape == (10,):
                    return arr
    return None


# ----------------------------------------------------------------------
# A. SignalDetector
# ----------------------------------------------------------------------
def position_signal(model_dists: Dict[str, Any]) -> float:
    """单个位置的开奖前信号分 ∈ [0,1] (无泄漏, 仅用 6 模型分布)。

    信号 = 0.5 × 集中度 + 0.5 × 一致性:
      - 集中度: 各模型分布「尖度」的均值 (模型越自信 = 越尖)
      - 一致性: 6 模型平均分布的「尖度」 (模型间越一致 = 越尖)
    两者高 → 模型们罕见地既自信又彼此认同 → 提示该期可能有可榨取结构。
    """
    dists = [_get_dist(model_dists, k) for k in MODEL_KEYS]
    dists = [d for d in dists if d is not None]
    if len(dists) < 2:
        return 0.0
    conc = float(np.mean([_concentration(d) for d in dists]))
    mean_dist = np.mean(np.stack(dists), axis=0)
    agree = _concentration(mean_dist)
    return 0.5 * conc + 0.5 * agree


def detect_signal(
    model_dists_by_pos: Dict[str, Dict[str, Any]], positions: List[str] = POSITIONS
) -> Dict[str, float]:
    """逐期信号分 (按位置)。返回 {pos: signal_score}。"""
    out = {}
    for pos in positions:
        md = model_dists_by_pos.get(pos, {})
        out[pos] = position_signal(md)
    return out


def conviction_from_signal(
    s: float, high_threshold: float = 0.65, low_threshold: float = 0.50
) -> str:
    """信号分映射置信档位：>=high 为 high，>=low 为 low，否则 none。"""

    if s >= high_threshold:
        return "high"
    if s >= low_threshold:
        return "low"
    return "none"


# ----------------------------------------------------------------------
# B. 条件化 FDR 检验
# ----------------------------------------------------------------------
def _permutation_gate(
    obs_rate: float, labels: np.ndarray, s_idx: np.ndarray, n_perm: int = 200, seed: int = 20260814
) -> Tuple[float, np.ndarray]:
    """标签置换零分布门: 在 s>=tau 子集内随机打乱 hit 标签, 重算命中率,
    返回 p_perm = 置换命中率 >= 观测命中率 的比例。"""
    rng = np.random.default_rng(seed)
    n = len(labels)
    if s_idx.sum() == 0:
        return 1.0, np.array([0.0])
    perm_stats = np.empty(n_perm)
    for b in range(n_perm):
        perm = rng.permutation(n)
        perm_labels = labels[perm]
        sub = perm_labels[s_idx]
        perm_stats[b] = float(sub.sum() / len(sub))
    # 【2026-08-30 修复·严重】置换 p 值必须使用 (1+ge)/(1+n_perm) 的 +1 校正。
    # 原式 mean(perm_stats >= obs_rate) 在 n_perm=200 时可精确为 0，
    # 使 perm_passed 恒真 —— 系统性偏向"显著"，是伪信号来源之一。
    # 对照 experiment_runner.py:_permutation_gate 的正确写法。
    ge = int(np.sum(perm_stats >= obs_rate))
    p = (1.0 + ge) / (1.0 + n_perm)
    return p, perm_stats


def _derive_grid(scores: np.ndarray, quants=(0.60, 0.70, 0.80, 0.90, 0.95)) -> List[float]:
    """从信号分分布派生阈值网格 (尺度无关): 取分位, 去重排序。"""
    if len(scores) == 0:
        return [0.55]
    qs = np.quantile(np.asarray(scores, dtype=float), quants)
    return sorted(set(round(float(x), 4) for x in qs))


def run_signal_gate_evaluation(
    pairs: List[Tuple[int, float, Dict[str, int]]],
    baseline: float = BASELINE_DEFAULT,
    threshold_grid: Optional[List[float]] = None,
    alpha: float = 0.05,
    n_perm: int = 200,
    min_n: int = 50,
    seed: int = 20260814,
) -> Dict[str, Any]:
    """对历史 (period, signal_score, hits_per_position) 做条件化 FDR 检验。

    pairs: [(period, s, {pos: hit_0_or_1}), ...]
    仅当 s>=tau 的子集中, 该位置 top-N 命中率是否显著 > baseline。
    跨 (阈值 × 位置) 网格做 FDR-BH; 对最优格做置换零分布门控。

    返回结构化结果, 含 verdict / coverage / 标记子集命中率 / ledger 字段。
    """
    if threshold_grid is None:
        threshold_grid = [0.55, 0.60, 0.65, 0.70, 0.75]

    # 按位置收集 (s, hit)
    pos_data: Dict[str, Dict[str, np.ndarray]] = {pos: {"s": [], "hit": []} for pos in POSITIONS}
    for _period, s, hits in pairs:
        for pos in POSITIONS:
            if pos in hits:
                pos_data[pos]["s"].append(s)
                pos_data[pos]["hit"].append(int(hits[pos]))
    for pos in pos_data:
        pos_data[pos]["s"] = np.asarray(pos_data[pos]["s"], dtype=float)
        pos_data[pos]["hit"] = np.asarray(pos_data[pos]["hit"], dtype=int)

    all_s = (
        np.concatenate([v["s"] for v in pos_data.values() if len(v["s"])])
        if any(len(v["s"]) for v in pos_data.values())
        else np.array([])
    )

    def _eval_grid(grid):
        """对 (位置 x 阈值) 网格逐格计算二项双侧 p 值；样本不足 min_n 的格跳过。"""

        pv: List[float] = []
        cl: List[Tuple[str, float, int, int, float, float]] = []
        for pos in POSITIONS:
            s = pos_data[pos]["s"]
            hit = pos_data[pos]["hit"]
            if len(s) < min_n:
                continue
            for tau in grid:
                idx = s >= tau
                n = int(idx.sum())
                if n < min_n:
                    continue
                k = int(hit[idx].sum())
                rate = k / n
                p = binomial_two_sided_p(k, n, baseline)
                pv.append(p)
                cl.append((pos, tau, n, k, rate, p))
        return cl, pv

    cells, pvals = _eval_grid(threshold_grid)
    # 回退: 用户提供网格导致无有效格 -> 改用数据分位网格 (尺度无关)
    if not cells and len(all_s):
        threshold_grid = _derive_grid(all_s)
        cells, pvals = _eval_grid(threshold_grid)

    if not pvals:
        return {
            "verdict": "NO_DATA",
            "fdr_edge": False,
            "perm": {"p_perm": 1.0, "perm_passed": False},
            "best_cell": None,
            "coverage": 0.0,
            "flagged_hit_rate": None,
            "baseline": baseline,
            "n_cells": 0,
            "n_periods": len(pairs),
        }

    pvals = np.asarray(pvals, dtype=float)
    reject, adjusted = fdr_bh(pvals)  # 正确解包: (reject_mask, adjusted_p)
    fdr_edge = bool(reject.any())

    best_i = int(np.argmin(adjusted))
    pos, tau, n, k, rate, p = cells[best_i]
    s_all = pos_data[pos]["s"]
    hit_all = pos_data[pos]["hit"]
    s_idx = s_all >= tau
    p_perm, _ = _permutation_gate(rate, hit_all, s_idx, n_perm=n_perm, seed=seed)
    perm_passed = p_perm < alpha

    edge_detected = fdr_edge and perm_passed
    coverage = float(s_idx.mean()) if s_idx.size else 0.0
    verdict = "EDGE_DETECTED" if edge_detected else "NO_EDGE"

    return {
        "verdict": verdict,
        "fdr_edge": fdr_edge,
        "perm": {"p_perm": float(p_perm), "perm_passed": bool(perm_passed)},
        "best_cell": {
            "position": pos,
            "threshold": tau,
            "n": n,
            "k": k,
            "rate": rate,
            "baseline": baseline,
            "p": float(p),
            "adj_p": float(adjusted[best_i]),
        },
        "coverage": coverage,
        "flagged_hit_rate": rate,
        "baseline": baseline,
        "n_cells": len(cells),
        "n_periods": len(pairs),
    }


# ----------------------------------------------------------------------
# C. 选择性策略
# ----------------------------------------------------------------------
def selective_sharpen(pos_result: Dict[str, Any], gamma: float = 1.3) -> Dict[str, Any]:
    """高信号期: 锐化概率 (把质量更集中到 top 选择上), 表达「更信任 top-N」。

    仅在 auto_apply 且信号高时调用; 不改变 top_k 数字, 仅调概率分布形态。
    """
    probs = np.asarray(pos_result.get("probabilities", []), dtype=float)
    if probs.size == 0:
        return pos_result
    sharp = np.power(probs + 1e-12, gamma)
    sharp = sharp / (sharp.sum() + 1e-12)
    pos_result = dict(pos_result)
    pos_result["probabilities"] = [float(x) for x in sharp]
    pos_result["signal_sharpened"] = True
    return pos_result


# ----------------------------------------------------------------------
# D. 历史对构造 + 主扫描
# ----------------------------------------------------------------------
def _load_history() -> Dict[int, Dict[str, int]]:
    """pl5_history.txt: 期号 日期 万 千 百 十 个 ... -> {period: {pos: digit}}。"""
    out: Dict[int, Dict[str, int]] = {}
    path = os.path.join("data", "raw", "pl5_history.txt")
    if not os.path.exists(path):
        return out
    with open(path, "r", encoding="utf-8", errors="ignore") as fh:
        for line in fh:
            parts = line.split()
            if len(parts) < 7:
                continue
            try:
                period = int(parts[0])
                digits = [int(parts[2 + i]) for i in range(5)]
                out[period] = {pos: d for pos, d in zip(POSITIONS, digits)}
            except (ValueError, IndexError):
                logging.getLogger(__name__).warning('[silent-except] src/core/adaptive/signal_gate.py:L300 in _load_history: (ValueError, IndexError) 异常被静默吞掉，已留痕', exc_info=True)
                continue
    return out


def _reconstruct_dist(top_k: List[int], probs: List[float]) -> np.ndarray:
    """从 archive 的 final top_k+概率 重建 10 维分布 (供无 raw 分时的集中度信号)。"""
    p = np.zeros(10)
    s = 0.0
    for d, pr in zip(top_k, probs):
        di = int(d)
        if 0 <= di < 10:
            p[di] = float(pr)
            s += float(pr)
    rem = 1.0 - s
    unassigned = [d for d in range(10) if p[d] == 0.0]
    if unassigned and rem > 1e-6:
        for d in unassigned:
            p[d] = rem / len(unassigned)
    return p / (p.sum() + 1e-12)


def _load_archive_topk() -> Dict[int, Dict[str, Dict[str, List[float]]]]:
    """prediction_archive.json: {period_str: {predictions:{pos:{top_k:[8], probabilities:[8]}}}}。"""
    out: Dict[int, Dict[str, Dict[str, List[float]]]] = {}
    path = os.path.join("data", "archive", "prediction_archive.json")
    if not os.path.exists(path):
        return out
    with open(path, "r", encoding="utf-8", errors="ignore") as fh:
        arch = json.load(fh)
    for pid, block in arch.items():
        try:
            period = int(pid)
        except (ValueError, TypeError):
            logging.getLogger(__name__).warning('[silent-except] src/core/adaptive/signal_gate.py:L333 in _load_archive_topk: (ValueError, TypeError) 异常被静默吞掉，已留痕', exc_info=True)
            continue
        preds = (block or {}).get("predictions", {})
        rec = {}
        for pos, pr in preds.items():
            if pos in POSITIONS and isinstance(pr, dict) and "top_k" in pr:
                rec[pos] = {
                    "top_k": [int(x) for x in pr["top_k"]],
                    "probabilities": [float(x) for x in pr.get("probabilities", [])],
                }
        if rec:
            out[period] = rec
    return out


def _load_raw_model_dists() -> Dict[int, Dict[str, Dict[str, List[float]]]]:
    """raw_model_scores.jsonl: 每行 {period, position, p_stacking,...,p_itransformer}。"""
    out: Dict[int, Dict[str, Dict[str, List[float]]]] = {}
    path = os.path.join("data", "archive", "raw_model_scores.jsonl")
    if not os.path.exists(path):
        return out
    with open(path, "r", encoding="utf-8", errors="ignore") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                logging.getLogger(__name__).warning('[silent-except] src/core/adaptive/signal_gate.py:L361 in _load_raw_model_dists: json.JSONDecodeError 异常被静默吞掉，已留痕', exc_info=True)
                continue
            period = int(rec.get("period", 0))
            pos = rec.get("position")
            if period == 0 or pos not in POSITIONS:
                continue
            dists = {}
            for k in MODEL_KEYS:
                v = rec.get(k) or rec.get("p_" + k)
                if isinstance(v, list):
                    dists[k] = v
            if not dists:
                continue
            out.setdefault(period, {}).setdefault(pos, dists)
    return out


def build_historical_pairs() -> List[Tuple[int, float, Dict[str, int]]]:
    """构造历史 (period, signal_score, hits) 对 (无泄漏)。

    - signal_score: 优先用该期开奖前已落盘的真实 6 模型分布 (raw_model_scores.jsonl,
      含集成一致性); 缺时退化为用 archive 的 final 分布重建 (仅集中度信号)。
    - hits: 实际开奖数字 ∈ 该期 top_k(archive) -> 1 else 0
    - 实际开奖数字来自 pl5_history.txt (开奖后真值, 仅作标签, 不进特征)
    """
    history = _load_history()
    archive = _load_archive_topk()
    raw = _load_raw_model_dists()
    pairs: List[Tuple[int, float, Dict[str, int]]] = []
    common = set(history) & set(archive)
    for period in sorted(common):
        rec = archive[period]
        actual = history[period]
        # 选分布: 有真实 6 模型分则用之(含一致性), 否则用 final 分布重建
        if period in raw and all(pos in raw[period] for pos in POSITIONS):
            model_by_pos = {pos: raw[period][pos] for pos in POSITIONS}
        else:
            model_by_pos = {}
            for pos in POSITIONS:
                if pos in rec:
                    p10 = _reconstruct_dist(rec[pos]["top_k"], rec[pos]["probabilities"])
                    model_by_pos[pos] = {k: p10 for k in MODEL_KEYS}
        sig = detect_signal(model_by_pos)
        hits = {}
        for pos in POSITIONS:
            if pos in rec:
                hits[pos] = 1 if actual[pos] in set(rec[pos]["top_k"]) else 0
        if hits:
            s = float(np.mean(list(sig.values()))) if sig else 0.0
            pairs.append((period, s, hits))
    return pairs


def run_signal_gate_sweep(cfg: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """主扫描: 构造历史对 -> 条件化 FDR 检验 -> 写 ledger + state。"""
    if cfg is None:
        cfg = {}
    baseline = float(cfg.get("baseline", BASELINE_DEFAULT))
    threshold_grid = cfg.get("threshold_grid", [0.55, 0.60, 0.65, 0.70, 0.75])
    perm = cfg.get("permutation", {}) or {}
    n_perm = int(perm.get("n_perm", 200))
    seed = int(perm.get("seed", 20260814))
    alpha = float(perm.get("alpha", 0.05))
    min_n = int(cfg.get("min_n", 50))

    t0 = time.time()
    pairs = build_historical_pairs()
    result = run_signal_gate_evaluation(
        pairs,
        baseline=baseline,
        threshold_grid=threshold_grid,
        alpha=alpha,
        n_perm=n_perm,
        min_n=min_n,
        seed=seed,
    )
    result["elapsed_sec"] = round(time.time() - t0, 2)
    result["config"] = {
        "baseline": baseline,
        "threshold_grid": threshold_grid,
        "n_perm": n_perm,
        "alpha": alpha,
        "min_n": min_n,
    }
    result["generated_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")

    # 写入 ledger (追加)
    os.makedirs("logs", exist_ok=True)
    with open(_LEDGER_PATH, "a", encoding="utf-8") as fh:
        fh.write(json.dumps({"type": "signal_gate_sweep", **result}, ensure_ascii=False) + "\n")

    # 写入 state (供 auto_apply 读取验证阈值)
    try:
        os.makedirs("models", exist_ok=True)
        state = {
            "verdict": result["verdict"],
            "fdr_edge": result["fdr_edge"],
            "perm_passed": result["perm"]["perm_passed"],
            "best_threshold": (result["best_cell"] or {}).get("threshold"),
            "coverage": result["coverage"],
            "flagged_hit_rate": result["flagged_hit_rate"],
            "baseline": baseline,
            "updated_at": result["generated_at"],
        }
        from src.core.utils.atomic_io import atomic_write_json

        # 【2026-08-29 加固】统一走 atomic_io：tmp+fsync+os.replace 自带 WinError 32 退避重试
        # （状态文件半截会让预测路径读到撕裂状态并影响信号门锐化判定，后果实际存在）
        atomic_write_json(_STATE_PATH, state)
    except Exception:
        try:
            if os.path.exists(_STATE_PATH + ".tmp"):
                os.remove(_STATE_PATH + ".tmp")
        except Exception as e:
            import sys as _sw; print(f"[signal_gate.py:L475] 静默异常已留痕: {e!r}", file=_sw.stderr)

    return result


def load_runtime_conclusions() -> Dict[str, Any]:
    """读取日循环思考模块已落盘的结论，供预测路径读取形成闭环（只读不写）。

    读取对象（均由对应任务落盘到 models/ 下，结构见各模块）：
      - signal_gate_state.json   : 信号门控 sweep 的 verdict/fdr_edge/perm_passed/阈值/覆盖度
      - drift_history.json       : 漂移检测的最近 level / drift_score
      - horizon_drift_state.json : 多视界漂移扫描的 edge_detected / verdict

    任何文件缺失/异常都跳过该源、绝不抛异常；全缺返回 {}。本函数仅把「已落盘的思考结论」
    原样读回，不做任何三态映射或行为改变——闭环的"读"这一环，消费方自行决定用法。
    """
    concl: Dict[str, Any] = {}

    def _rd(path: str) -> Any:
        """容错读 JSON：不存在或解析失败返回 None。（load_runtime_conclusions 内嵌套）"""

        if not os.path.exists(path):
            return None
        try:
            with open(path, "r", encoding="utf-8") as fh:
                return json.load(fh)
        except Exception:
            return None

    st = _rd(os.path.join(MODELS_DIR, "signal_gate_state.json"))
    if isinstance(st, dict):
        concl["signal_verdict"] = st.get("verdict")
        concl["signal_fdr_edge"] = bool(st.get("fdr_edge", False))
        concl["signal_perm_passed"] = bool(st.get("perm_passed", False))
        concl["signal_best_threshold"] = st.get("best_threshold")
        concl["signal_coverage"] = st.get("coverage")

    dh = _rd(os.path.join(MODELS_DIR, "drift_history.json"))
    if isinstance(dh, list) and dh:
        last = dh[-1] or {}
        if isinstance(last, dict):
            concl["drift_level"] = last.get("level")
            concl["drift_score"] = last.get("drift_score")

    hd = _rd(os.path.join(MODELS_DIR, "horizon_drift_state.json"))
    if isinstance(hd, dict):
        concl["horizon_drift_edge"] = hd.get("edge_detected")
        concl["horizon_drift_verdict"] = hd.get("verdict")

    ib = _rd(os.path.join(MODELS_DIR, "iid_breakout_state.json"))
    if isinstance(ib, dict):
        concl["iid_breakout_alert"] = ib.get("breakout_alert")
        concl["iid_holds"] = ib.get("iid_assumption_holds")
        concl["iid_oos_breakout"] = ib.get("oos_breakout")
        concl["iid_departure_lenses"] = ib.get("independent_departure_lenses")

    return concl