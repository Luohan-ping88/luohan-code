#!/usr/bin/env python3
"""
walkforward_evaluator.py — 严谨样本外 Top-k 评估 + 边缘检测 (V10.8 摘帽改造核心)

设计原则（落实用户"摘掉随机帽子"意图，但用"检验而非假设"保持诚实）:
- 不硬编码"排列五是随机的所以别学了"；改为: 假设可能存在弱结构, 用样本外检验让它自己说话。
- 唯一可能被合法学到的信号是【边际分布非均匀性】(某些数字更常出) 与极弱近因效应。
- 滚动频率 walk-forward: 用历史经验频率排 Top-k, 在滚动起点上做样本外命中率, 对标 0.80 基线。
- (可选) 模型 walk-forward: LightGBM 逐位排序, TimeSeriesSplit 样本外 Top-k, 检验"是否任何学到的结构能超基线"。
- Benjamini-Hochberg FDR 跨 5 位多重比较校正, 判定是否存在可 exploit 的边缘(edge)。

输出结构化 edge_verdict: edge_detected / significant_positions / verdict / per_position。
"""

from __future__ import annotations

import logging
import math
from typing import Any

import numpy as np
import pandas as pd

from src.core.stats import bh_qvalues

logger = logging.getLogger("PL5.src.core.evaluation.walkforward_evaluator")

POSITIONS = ["wan", "qian", "bai", "shi", "ge"]
K_LIST = [1, 3, 5, 8]
# 随机均匀基线(数学精确值): 从 0~9 盲选 k 个, 命中率 = k/10
BASELINE = {1: 0.10, 3: 0.30, 5: 0.50, 8: 0.80}
_FDR_ALPHA = 0.05


def fdr_bh(pvals: list[float]) -> tuple[np.ndarray, np.ndarray]:
    """Benjamini-Hochberg 多重比较校正。

    返回 (reject_mask, adjusted_p)。reject_mask[i]=True 表示第 i 个原假设被拒绝(显著)。
    【审计 M1 2026-10-25】改为 canonical ``bh_qvalues``；与旧 step-up/clip 实现逐位一致。
    """
    if len(pvals) == 0:
        return np.array([], dtype=bool), np.array([], dtype=float)
    adjusted = np.asarray(bh_qvalues([float(x) for x in pvals]), dtype=float)
    return adjusted <= _FDR_ALPHA, adjusted


def binomial_two_sided_p(k: int, n: int, p0: float) -> float:
    """二项检验双侧 p 值; 优先 scipy, 缺失则正态近似。"""
    if n <= 0:
        return 1.0
    try:
        from scipy import stats  # type: ignore

        res = stats.binomtest(int(k), int(n), float(p0), alternative="two-sided")
        return float(res.pvalue)
    except Exception:  # 边界统一捕获全部异常（兜底）
        mean = n * p0
        var = n * p0 * (1.0 - p0)
        if var <= 0:
            return 1.0
        z = abs(k - mean) / math.sqrt(var)
        from math import erf, sqrt

        return float(2.0 * (1.0 - 0.5 * (1.0 + erf(z / sqrt(2.0)))))


class WalkForwardTopKEvaluator:
    """滚动起点 walk-forward 样本外 Top-k 评估器。"""

    def __init__(
        self,
        df: pd.DataFrame | None = None,
        data_path: str | None = None,
    ):
        if df is not None:
            self.df = df.copy()
        elif data_path is not None:
            self.df = pd.read_csv(data_path)
        else:
            self.df = self._load_data()
        self.df = self.df.sort_values("period").reset_index(drop=True)
        # 仅保留 0~9 的合法数字, 丢弃 NaN
        for pos in POSITIONS:
            self.df[pos] = pd.to_numeric(self.df[pos], errors="coerce")
        self.df = self.df.dropna(subset=POSITIONS).reset_index(drop=True)

    @staticmethod
    def _load_data() -> pd.DataFrame:
        from src.core.data.collector import PL5DataCollector

        return PL5DataCollector().load_processed_data()

    # ------------------------------------------------------------------
    #  滚动频率 walk-forward (主边缘检测器, 瞬时, 无需训练)
    # ------------------------------------------------------------------
    def evaluate_empirical(self, k: int = 8, window: int = 300, step: int = 1) -> dict[str, Any]:
        """用历史经验频率排 Top-k, 在滚动起点上做样本外命中率。

        - window: 每个起点用于估计频率的历史长度。
        - step:   起点推进步长(默认1, 全量; 大数据可设 5/10 提速)。
        """
        if k not in BASELINE:
            raise ValueError(f"k={k} 不在支持列表 {K_LIST}")
        arr = self.df[POSITIONS].astype(int).values  # (N,5)
        n_total = len(arr)
        p0 = BASELINE[k]
        hits = {p: 0 for p in POSITIONS}
        n = 0
        if n_total <= window:
            logger.warning(f"[WalkForward] 数据量 {n_total} <= window {window}, 无法做样本外评估")
            return self._empty_result(k, n_total)
        for t in range(window, n_total, max(1, step)):
            past = arr[:t]  # (t,5) 训练窗
            actual = arr[t]  # (5,) 样本外
            for j, pos in enumerate(POSITIONS):
                counts = np.bincount(past[:, j].astype(int), minlength=10)
                topk = np.argsort(-counts)[:k]
                if actual[j] in topk:
                    hits[pos] += 1
            n += 1

        per_pos: dict[str, Any] = {}
        pvals: list[float] = []
        for pos in POSITIONS:
            h = hits[pos]
            acc = h / n if n else 0.0
            pval = binomial_two_sided_p(h, n, p0)
            pvals.append(pval)
            per_pos[pos] = {
                "hits": int(h),
                "n": int(n),
                "topk_accuracy": round(acc, 6),
                "baseline": p0,
                "excess": round(acc - p0, 6),
                "p_value": round(pval, 8),
            }
        reject, adj = fdr_bh(pvals)
        significant_positions = [POSITIONS[i] for i in range(len(POSITIONS)) if reject[i]]
        overall_hits = sum(hits.values())
        overall_acc = overall_hits / (n * len(POSITIONS)) if n else 0.0
        edge_detected = bool(reject.any())
        verdict = self._verdict(edge_detected, overall_acc, p0, significant_positions)
        return {
            "method": "empirical_frequency_walkforward",
            "k": k,
            "window": window,
            "step": step,
            "n_origins": int(n),
            "baseline": p0,
            "overall_topk_accuracy": round(overall_acc, 6),
            "overall_excess": round(overall_acc - p0, 6),
            "edge_detected": edge_detected,
            "significant_positions": significant_positions,
            "fdr_alpha": _FDR_ALPHA,
            "per_position": per_pos,
            "verdict": verdict,
        }

    # ------------------------------------------------------------------
    #  (可选) 模型 walk-forward — 检验是否任何学到的结构能超基线
    # ------------------------------------------------------------------
    def evaluate_model(
        self,
        k: int = 8,
        n_splits: int = 5,
        estimators: int = 80,
        freq_window: int = 60,
        min_train: int = 300,
    ) -> dict[str, Any]:
        """LightGBM 逐位排序 + TimeSeriesSplit 样本外 Top-k。

        仅用于周期性深度诊断(默认不在日循环热路径跑, 成本较高)。
        结论口径：若逐位模型未显著超无信息基线，只能说「**当前窗口未检出边缘**」，
        不得据此判定「不存在边缘」——「未检出」是功效问题，「不存在」是本体结论，
        两者不可互换（【2026-11-03 客户决策】禁止以基线为由否定改进空间）。

        min_train: 单折训练样本下限(N-04 加固)。早期折训练集过小时跳过,
        避免极早期小样本污染整体命中率(与 evaluate_empirical 的 window=300 同语义)。
        """
        try:
            from lightgbm import LGBMClassifier  # type: ignore
        except Exception as e:  # pragma: no cover  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[WalkForward] LightGBM 不可用, 跳过模型评估: {e}")
            return {"method": "model_walkforward", "skipped": True, "reason": str(e)}

        from sklearn.model_selection import TimeSeriesSplit

        arr = self.df[POSITIONS].astype(int).values
        len(arr)
        p0 = BASELINE[k]
        hits = {p: 0 for p in POSITIONS}
        n = 0
        skipped_folds = 0
        tscv = TimeSeriesSplit(n_splits=n_splits)
        for j, pos in enumerate(POSITIONS):
            y = arr[:, j]
            X = self._build_freq_feats(arr, j, freq_window)
            if X.shape[0] == 0:
                continue
            for tr, te in tscv.split(X):
                # N-04: 训练样本低于门槛的折直接跳过, 防止小样本噪声污染评估
                if len(tr) < min_train:
                    skipped_folds += 1
                    continue
                if len(te) == 0:
                    continue
                clf = LGBMClassifier(
                    n_estimators=estimators,
                    num_leaves=15,
                    learning_rate=0.05,
                    n_jobs=1,
                    verbosity=-1,
                )
                clf.fit(X[tr], y[tr])
                proba = clf.predict_proba(X[te])
                classes = clf.classes_
                topk_idx = np.argsort(-proba, axis=1)[:, :k]
                pred_topk = classes[topk_idx]
                for row in range(len(te)):
                    if y[te[row]] in pred_topk[row]:
                        hits[pos] += 1
                n += len(te)
        per_pos = {}
        pvals = []
        for pos in POSITIONS:
            h = hits[pos]
            acc = h / n if n else 0.0
            pval = binomial_two_sided_p(h, n, p0)
            pvals.append(pval)
            per_pos[pos] = {
                "hits": int(h),
                "n": int(n),
                "topk_accuracy": round(acc, 6),
                "baseline": p0,
                "excess": round(acc - p0, 6),
                "p_value": round(pval, 8),
            }
        reject, _ = fdr_bh(pvals)
        significant_positions = [POSITIONS[i] for i in range(5) if reject[i]]
        overall_acc = sum(hits.values()) / (n * 5) if n else 0.0
        edge_detected = bool(reject.any())
        return {
            "method": "model_walkforward",
            "k": k,
            "n_splits": n_splits,
            "estimators": estimators,
            "min_train": min_train,
            "skipped_folds": skipped_folds,
            "baseline": p0,
            "overall_topk_accuracy": round(overall_acc, 6),
            "overall_excess": round(overall_acc - p0, 6),
            "edge_detected": edge_detected,
            "significant_positions": significant_positions,
            "per_position": per_pos,
            "verdict": self._verdict(edge_detected, overall_acc, p0, significant_positions),
        }

    # ------------------------------------------------------------------
    #  置换双门 + MDE 不可检出区 (E1 修复, 2026-10-04)
    # ------------------------------------------------------------------
    @staticmethod
    def _wf_per_position_accuracy(arr: np.ndarray, k: int, window: int, step: int) -> np.ndarray:
        """向量化 walk-forward 逐位样本外命中率, 与 evaluate_empirical 同构。

        与 evaluate_empirical 一致: 每个起点 t 用 *全部* 历史 arr[:t] 估计频率
        (window 仅决定起点下限), 取 top-k 数字, 命中 = 实际数字落 top-k。
        返回 (5,) 各位置 hit/n。纯向量化, 供置换零分布复用(保证零分布与观测同构)。
        """
        n_total = int(arr.shape[0])
        if n_total <= window:
            return np.zeros(5)
        step = max(1, int(step))
        # one-hot 前缀: prefix[t] = arr[0:t] 各 (位,数字) 计数
        onehot = np.zeros((n_total, 5, 10), dtype=np.int64)
        onehot[np.arange(n_total)[:, None], np.arange(5)[None, :], arr.astype(int)] = 1
        prefix = np.cumsum(onehot, axis=0)
        origins = np.arange(window, n_total, step)
        if origins.size == 0:
            return np.zeros(5)
        accs = np.zeros(5)
        for j in range(5):
            C = prefix[origins - 1, j, :]            # (n,10) 各起点历史计数
            topk = np.argsort(-C, axis=1)[:, :k]     # (n,k) 高频数字
            actual = arr[origins, j].astype(int)     # (n,)
            hit = (actual[:, None] == topk).any(axis=1)
            accs[j] = float(hit.mean()) if hit.size else 0.0
        return accs

    def permutation_gate(
        self, k: int = 8, window: int = 300, step: int = 1, n_perm: int = 200, seed: int = 0
    ) -> dict[str, Any]:
        """置换双门 + MDE 不可检出区声明 (E1 修复, 2026-10-04)。

        零假设: 各位 i.i.d. 均匀(边际分布非均匀性为唯一可学结构)。
        做法: 对 5 个位**独立**打乱列顺序(保留每位边际分布、破坏时序/位间结构),
        在每个置换上跑 _wf_per_position_accuracy(与观测同构的 walk-forward)。
        零分布天然携带重叠窗口(step 小时起点高度相关)的相关结构,
        ⇒ 置换 p 即二项检验 i.i.d. 假设的正确修正(等价于 FPC 修正), 无需额外近似。

        返回: 置换 p(总体 + 逐位)、观测 excess、MDE(零分布 |excess| 的 1-α 分位)、
        in_mde_zone(观测 excess 是否落在不可检出区)、perm_edge(总体置换 p < α)。
        """
        rng = np.random.default_rng(seed)
        arr = self.df[POSITIONS].astype(int).values
        n_total = int(arr.shape[0])
        p0 = BASELINE[k]
        obs = self._wf_per_position_accuracy(arr, k, window, step)      # (5,)
        obs_excess = obs - p0
        null = np.empty((n_perm, 5), dtype=float)
        for b in range(n_perm):
            perm = arr.copy()
            for j in range(5):
                perm[:, j] = perm[rng.permutation(n_total), j]
            null[b] = self._wf_per_position_accuracy(perm, k, window, step)
        null_excess = null - p0                                       # (n_perm,5)
        # 双侧置换 p (+1 修正, 避免 p=0)
        perm_p_per_pos = (np.sum(np.abs(null_excess) >= np.abs(obs_excess), axis=0) + 1) / (n_perm + 1)
        obs_overall = float(obs_excess.mean())
        null_overall = null_excess.mean(axis=1)
        perm_p_overall = float((np.sum(np.abs(null_overall) >= abs(obs_overall)) + 1) / (n_perm + 1))
        # MDE 不可检出区: 零分布 |excess| 的 (1-α) 分位
        mde = np.quantile(np.abs(null_excess), 1.0 - _FDR_ALPHA, axis=0)   # (5,)
        in_mde_zone = np.abs(obs_excess) < mde
        return {
            "n_perm": int(n_perm),
            "perm_p_overall": perm_p_overall,
            "perm_p_per_position": perm_p_per_pos.tolist(),
            "obs_excess_per_position": obs_excess.tolist(),
            "mde_per_position": mde.tolist(),
            "in_mde_zone_per_position": in_mde_zone.tolist(),
            "perm_edge": bool(perm_p_overall < _FDR_ALPHA),
        }

    # ------------------------------------------------------------------
    #  综合 run()
    # ------------------------------------------------------------------
    def run(
        self,
        k: int = 8,
        include_model: bool = False,
        permute: bool = False,
        n_perm: int = 200,
        seed: int = 0,
        **kwargs,
    ) -> dict[str, Any]:
        empirical = self.evaluate_empirical(k=k, **kwargs)
        result: dict[str, Any] = {
            "k": k,
            "baseline": BASELINE[k],
            "empirical": empirical,
            # 扁平化关键指标, 便于消费方直接 edge.get(...) 读取
            "overall_topk_accuracy": empirical.get("overall_topk_accuracy"),
            "overall_excess": empirical.get("overall_excess"),
            "significant_positions": empirical.get("significant_positions"),
            "n_origins": empirical.get("n_origins"),
            "per_position": empirical.get("per_position"),
            "method": empirical.get("method"),
        }
        # 边缘判定默认取经验法二项+FDR 门(门 1)
        edge_detected = bool(empirical.get("edge_detected", False))
        if include_model:
            result["model"] = self.evaluate_model(k=k)
            mod_edge = bool(result["model"].get("edge_detected", False))
            edge_detected = edge_detected or mod_edge
        # 【E1 修复·2026-10-04】置换双门(门 2): 仅在 permute=True 时启用。
        # 重叠窗口(step=1)下起点高度相关, 二项检验把相关伯努利当 i.i.d. 会膨胀显著率;
        # 置换在真实序列上重跑同构 walk-forward, 零分布天然携带重叠相关结构(等价 FPC 修正)。
        # 双门同时显著才判边缘; 并声明 MDE 不可检出区, 防「落回盲区内却报显著」。
        if permute:
            pg = self.permutation_gate(
                k=k,
                window=kwargs.get("window", 300),
                step=kwargs.get("step", 1),
                n_perm=n_perm,
                seed=seed,
            )
            result["permutation"] = pg
            edge_detected = edge_detected and bool(pg["perm_edge"])
            # 把 MDE 区 / 置换 p 标注进逐位
            pp = result.get("per_position", {}) or {}
            for i, pos in enumerate(POSITIONS):
                if pos in pp:
                    pp[pos]["mde"] = round(float(pg["mde_per_position"][i]), 6)
                    pp[pos]["in_mde_zone"] = bool(pg["in_mde_zone_per_position"][i])
                    pp[pos]["perm_p"] = round(float(pg["perm_p_per_position"][i]), 6)
        result["edge_detected"] = edge_detected
        result["verdict"] = empirical.get("verdict", "")
        return result

    # ------------------------------------------------------------------
    #  工具
    # ------------------------------------------------------------------
    @staticmethod
    def _build_freq_feats(arr: np.ndarray, pos_idx: int, window: int) -> np.ndarray:
        """为 pos_idx 位构造滚动经验频率特征(每起点: 过去 window 期各数字频率)。"""
        n = arr.shape[0]
        if n <= window:
            return np.empty((0, 10), dtype=float)
        feats = np.zeros((n - window, 10), dtype=float)
        for t in range(window, n):
            past = arr[t - window : t, pos_idx].astype(int)
            counts = np.bincount(past, minlength=10).astype(float)
            s = counts.sum()
            feats[t - window] = counts / s if s > 0 else counts
        return feats

    @staticmethod
    def _verdict(
        edge_detected: bool, overall_acc: float, p0: float, significant_positions: list[str]
    ) -> str:
        if edge_detected:
            return (
                f"检出可 exploit 边缘: 样本外 Top-{int(p0*10)} 总体 {overall_acc:.4f} "
                f"显著高于基线 {p0:.2f} (FDR 校正后显著位: {significant_positions})。"
                f"应放大赢家特征/策略(知识图谱), 持续样本外验证。"
            )
        return (
            f"未检出可 exploit 边缘: 样本外 Top-{int(p0*10)} 总体 {overall_acc:.4f} "
            f"≈ 基线 {p0:.2f} (FDR 校正后无显著位)。"
            f"诚实结论: 当前数据无稳定可学的超越随机基线的信号; "
            f"继续压榨边际/近因结构并样本外监控, 不盲目过拟合。"
        )

    @staticmethod
    def _empty_result(k: int, n_total: int) -> dict[str, Any]:
        p0 = BASELINE[k]
        return {
            "method": "empirical_frequency_walkforward",
            "k": k,
            "n_origins": 0,
            "baseline": p0,
            "overall_topk_accuracy": 0.0,
            "edge_detected": False,
            "significant_positions": [],
            "per_position": {},
            "verdict": f"数据不足({n_total} 期), 无法评估",
        }

    @staticmethod
    def human_report(result: dict[str, Any]) -> str:
        lines = []
        lines.append("=" * 72)
        lines.append("Walk-Forward 样本外 Top-k 边缘检测报告 (检验而非假设)")
        lines.append("=" * 72)
        emp = result.get("empirical", result)
        k = emp.get("k", result.get("k", 8))
        base = emp.get("baseline", BASELINE.get(k, 0.8))
        lines.append(f"Top-{k} 随机基线: {base:.2f}  | 样本外起点数: {emp.get('n_origins', 0)}")
        lines.append(
            f"总体样本外命中率: {emp.get('overall_topk_accuracy', 0):.4f} "
            f"(超出基线 {emp.get('overall_excess', 0):+.4f})"
        )
        lines.append(
            f"边缘判定: {'是' if emp.get('edge_detected') else '否'}  "
            f"显著位: {emp.get('significant_positions', [])}"
        )
        lines.append("-" * 72)
        lines.append("逐位:")
        for pos, info in emp.get("per_position", {}).items():
            lines.append(
                f"  {pos}: 命中率 {info['topk_accuracy']:.4f} (基线 {info['baseline']:.2f}, "
                f"超出 {info['excess']:+.4f}, p={info['p_value']:.4f})"
            )
        lines.append("-" * 72)
        # 【E1 修复·2026-10-04】置换双门 + MDE 不可检出区可视化
        perm = result.get("permutation")
        if perm:
            lines.append(
                f"置换双门 (n_perm={perm['n_perm']}): 总体 p={perm['perm_p_overall']:.4f} "
                f"-> {'显著(门2过)' if perm['perm_edge'] else '不显著(门2未过, 边缘未确认)'}"
            )
            for i, pos in enumerate(POSITIONS):
                ppinfo = emp.get("per_position", {}).get(pos, {})
                zones = "MDE不可检出区" if ppinfo.get("in_mde_zone") else "可检出"
                lines.append(
                    f"  {pos}: 置换p={ppinfo.get('perm_p', float('nan')):.4f} | "
                    f"观测excess={perm['obs_excess_per_position'][i]:+.4f} | "
                    f"MDE={perm['mde_per_position'][i]:.4f} ({zones})"
                )
        lines.append("-" * 72)
        lines.append(f"结论: {emp.get('verdict', '')}")
        lines.append("=" * 72)
        return "\n".join(lines)
