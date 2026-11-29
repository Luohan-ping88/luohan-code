#!/usr/bin/env python3
"""
experiment_runner.py — 把 (特征组合 + 逻辑理论) 接进科学方法学四重门

科学方法学（科研平台不可抛弃的核心）:
1. 滚动 walk-forward 样本外命中率 (对抗过拟合, 用历史训练、未来检验)
2. 二项检验 p 值 (vs 数学基线 k/10)
3. Benjamini-Hochberg FDR 跨 5 位多重比较校正 (控制假阳性)
4. 置换零分布门 (label-shuffle 生成零分布, 检验逻辑是否真的「比随机重排更好」——
   这是「随机性突破」最强的判据: 即便前 3 门给出信号, 也要在零分布下显著才算数)

产出 ResearchRecord: 含 edge_detected 判定 —— 在 FDR + 置换双门下是否仍能拒绝「i.i.d. 无边缘」。
任何假设若通不过这四重门, 结论为 BELOW_GATE (未达准入门, 与随机不可区分), 不据称突破。
"""

from __future__ import annotations

import logging
import time
from dataclasses import asdict, dataclass, field

import numpy as np
import pandas as pd

from src.core.evaluation.walkforward_evaluator import (
    BASELINE,
    POSITIONS,
    binomial_two_sided_p,
    fdr_bh,
)
from src.research.feature_combinator import FeatureCombo, build_feature_set
from src.research.logic_registry import LogicSpec, get_logic

logger = logging.getLogger("PL5.src.research.experiment_runner")


@dataclass
class ResearchRecord:
    hypothesis: str
    logic: str
    feature_combo: str
    k: int
    ts: str = ""
    oos_hit_rate: dict[str, float] = field(default_factory=dict)
    pvals: dict[str, float] = field(default_factory=dict)
    adj_pvals: dict[str, float] = field(default_factory=dict)
    fdr_reject: dict[str, bool] = field(default_factory=dict)
    n_obs: dict[str, int] = field(default_factory=dict)
    # 第四道门: 置换零分布
    perm_n: int = 0
    p_perm: float = 1.0
    perm_passed: bool = False
    edge_detected: bool = False
    verdict: str = ""
    notes: str = ""
    # 【平台总线·复盘→科研→训练】复盘提出的超参/学习率提案经四重门验证通过后，
    # 由科研写入此字段；research_to_training_bridge 读取它产出 research_lock.json。
    validated_hyperparams: dict[str, float] = field(default_factory=dict)

    def to_dict(self) -> dict:
        return asdict(self)


def _rolling_oos_hit(
    history_df: pd.DataFrame,
    spec: LogicSpec,
    k: int,
    train_window: int,
    step: int,
    feat_set: pd.DataFrame | None,
) -> tuple:
    """滚动起点 walk-forward: 用 [t-train_window, t) 训练逻辑得到 score, 在 t 期做 OOS 命中。

    额外返回每折的真实数字 (fold_actual) 与 Top-k 集合 (fold_topk), 供第四道门(置换零分布)
    复用 —— 置换门只打乱标签、不重跑逻辑, 因此开销极小。
    """
    hits = {p: [] for p in POSITIONS}
    actual_digits = {p: [] for p in POSITIONS}
    topk_sets = {p: [] for p in POSITIONS}
    n = len(history_df)
    # 【P2修复·特征对齐校验】FeatureEngineer 可能因窗口/NaN 剔除使特征行数与历史行数不一致，
    # 若仍按位置切片会把特征喂给错误期号，导致实验结论失真。因此：
    #   1) 长度不一致时给出显式警告（不再静默错位）；
    #   2) 若 feat_set 带 period 索引，按 period 对齐裁剪，否则退化到尾部对齐并限制遍历上界。
    if feat_set is not None:
        _n_feat = len(feat_set)
        if _n_feat != n:
            logger.warning(
                "[特征对齐] feat_set 行数 %d != history_df 行数 %d，将按尾部对齐并截断到公共同步范围",
                _n_feat,
                n,
            )
            # 尾部对齐基础：先取两表尾部对齐（较短一方为界）
            if _n_feat > n:
                feat_set = feat_set.iloc[_n_feat - n :].reset_index(drop=True)
                _n_feat = len(feat_set)
            elif _n_feat < n:
                history_df = history_df.iloc[n - _n_feat :].reset_index(drop=True)
                n = len(history_df)
        # 若两侧均有 period 索引，再做精确期号对齐（优先于尾部对齐，保证特征-标签期号一一对应）
        if (
            "period" in feat_set.columns
            and "period" in history_df.columns
            and set(feat_set["period"].astype(str)) != set(history_df["period"].astype(str))
        ):
            feat_periods = set(feat_set["period"].astype(str))
            common = [str(x) for x in history_df["period"] if str(x) in feat_periods]
            if common:
                history_df = history_df[history_df["period"].astype(str).isin(set(common))].reset_index(drop=True)
                feat_set = feat_set[feat_set["period"].astype(str).isin(set(common))].reset_index(drop=True)
                n = len(history_df)
            if len(feat_set) != n:
                logger.warning(
                    f"[特征对齐] 期号精确交集后仍不一致(feat={len(feat_set)}, hist={n})，可能含重复期号，按尾部截断"
                )
                _min = min(len(feat_set), n)
                feat_set = feat_set.iloc[-_min:].reset_index(drop=True)
                history_df = history_df.iloc[-_min:].reset_index(drop=True)
                n = _min

    for t in range(train_window, n, step):
        train = history_df.iloc[t - train_window : t]
        feat_slice = feat_set.iloc[t - train_window : t] if feat_set is not None else None
        try:
            scores = spec.fn(train, feat_slice, k)
        except Exception as e:  # 单个起点逻辑异常 -> 跳过该点, 不污染整体  # 边界统一捕获异常并记录（含异常对象）
            logger.warning("logic %s 在 t=%d 失败: %s", spec.name, t, e)
            continue
        actual = history_df.iloc[t]
        for p in POSITIONS:
            sc = np.asarray(scores.get(p, np.full(10, 0.1)), dtype=float).reshape(-1)
            # 【P2修复·维度规整】sc 必须为长度10的 0~9 数字评分向量，否则 argsort 索引
            # 越界(>9)会在 _permutation_gate 的 hitmat 列索引处崩溃。长度不足补齐均匀评分，
            # 长度超出截断到 10 位；NaN/Inf 按最低分处理，保证 topk 索引恒在 [0, 10)。
            if sc.size < 10:
                sc = np.pad(sc, (0, 10 - sc.size), constant_values=-np.inf)
            elif sc.size > 10:
                sc = sc[:10]
            sc = np.where(np.isfinite(sc), sc, -np.inf)
            topk = np.argsort(-sc)[:k]
            topk_sets[p].append(topk.clip(0, 9).astype(int))
            actual_digits[p].append(int(actual[p]))
            hits[p].append(1 if int(actual[p]) in topk else 0)
    rate = {p: float(np.mean(hits[p])) if hits[p] else float("nan") for p in POSITIONS}
    nobs = {p: len(hits[p]) for p in POSITIONS}
    fold_actual = {p: np.asarray(actual_digits[p], dtype=int) for p in POSITIONS}
    fold_topk = {p: np.asarray(topk_sets[p], dtype=int) for p in POSITIONS}  # (F, k)
    return rate, nobs, fold_actual, fold_topk


def _permutation_gate(
    fold_actual: dict[str, np.ndarray],
    fold_topk: dict[str, np.ndarray],
    rate: dict[str, float],
    n_perm: int = 500,
    seed: int = 20260805,
    alpha: float = 0.05,
    min_folds: int = 30,
) -> dict:
    """第四道门: 置换零分布。

    思路: 逻辑在每个折给出固定的 Top-k 集合 fold_topk[p][f]。若逻辑真能利用结构,
    则「真实标签落进 Top-k 的比例」应显著高于「把标签在各折间随机重排后」的比例。
    我们对每个位置独立打乱标签序列 (彩票各位独立 => 逐位置换合理), 重算 OOS 命中率,
    重复 n_perm 次得到零分布; 经验 p 值 = (1 + #{null_stat >= obs_stat}) / (1 + n_perm)。

    统计量 stat = 各位置 OOS 命中率的均值 (与 run_experiment 的聚合口径一致)。
    返回 p_perm / perm_passed (p_perm < alpha 即通过)。
    零开销: 仅用已算好的 fold_topk + fold_actual 做标签置换, 不重跑逻辑/特征工程。
    """
    positions_with_data = [p for p in POSITIONS if fold_actual.get(p, np.empty(0)).size >= 1]
    total_folds = sum(fold_actual[p].size for p in positions_with_data)
    if total_folds < min_folds or n_perm <= 0:
        return {
            "n": 0,
            "p_perm": 1.0,
            "perm_passed": False,
            "stat_obs": float("nan"),
            "notes": f"folds={total_folds}<{min_folds} 或 n_perm<=0, 置换门跳过(无法完成检验)",
        }

    rng = np.random.default_rng(seed)
    # 每个位置构建命中矩阵 hitmat[p] shape (F, 10): hitmat[f, d]=1 当 d 在 fold_topk[p][f]
    hitmat = {}
    for p in positions_with_data:
        F = fold_actual[p].size
        mat = np.zeros((F, 10), dtype=np.float64)
        tk = fold_topk[p]  # (F, k)
        if tk.ndim != 2 or tk.shape[0] != F or tk.shape[1] == 0:
            continue
        # 【P2修复·边界防护】值域 clamp 到 [0,9]；同时剔除 NaN（np.asarray 由 argmax 向量而来，
        # 出现 NaN 会令 np.repeat/高级索引静默错位）。NaN 的行置空，确保 mat 列索引永不越界。
        tk = np.nan_to_num(tk, nan=9.0).clip(0, 9).astype(int)
        rows = np.repeat(np.arange(F), tk.shape[1])
        cols = tk.reshape(-1)
        mat[rows, cols] = 1.0
        hitmat[p] = mat

    obs_rates = np.array([rate[p] for p in positions_with_data], dtype=float)
    stat_obs = float(np.mean(obs_rates))

    perm_stats = np.empty(n_perm, dtype=np.float64)
    for b in range(n_perm):
        perm_rates = np.empty(len(positions_with_data), dtype=np.float64)
        for i, p in enumerate(positions_with_data):
            F = fold_actual[p].size
            perm = rng.permutation(F)
            # 折 f 的标签改为第 perm[f] 折的真实数字; 命中 = hitmat[f, 该数字]
            perm_actual = fold_actual[p][perm]
            hm = hitmat.get(p)
            if hm is None:  # 【P2修复】hitmat 构建被跳过(形状异常)时该位置按 0 命中处理
                perm_hit = np.zeros(F, dtype=np.float64)
            else:
                perm_hit = hm[np.arange(F), perm_actual.clip(0, 9)]
            perm_rates[i] = perm_hit.mean()
        perm_stats[b] = perm_rates.mean()

    ge = int(np.sum(perm_stats >= stat_obs - 1e-12))
    p_perm = (1.0 + ge) / (1.0 + n_perm)
    return {
        "n": n_perm,
        "p_perm": float(p_perm),
        "perm_passed": bool(p_perm < alpha),
        "stat_obs": stat_obs,
        "notes": f"label-shuffle 零分布, alpha={alpha}",
    }


def run_experiment(
    hypothesis: str,
    logic_name: str,
    combo: FeatureCombo | None = None,
    history_df: pd.DataFrame | None = None,
    features_df: pd.DataFrame | None = None,
    k: int = 8,
    train_window: int = 300,
    step: int = 20,
    perm_enabled: bool = True,
    n_perm: int = 500,
    perm_seed: int = 20260805,
    perm_alpha: float = 0.05,
) -> ResearchRecord:
    """运行一次假设实验，返回结构化科研记录。"""
    from src.core.data.collector import PL5DataCollector
    from src.core.features.engineer import FeatureEngineer

    combo = combo or FeatureCombo(name="(none)")
    spec = get_logic(logic_name)
    if spec is None:
        raise ValueError(f"logic 未注册: {logic_name}")

    if history_df is None:
        history_df = PL5DataCollector().load_processed_data()
    history_df = history_df.sort_values("period").reset_index(drop=True)
    for pos in POSITIONS:
        history_df[pos] = pd.to_numeric(history_df[pos], errors="coerce")
    history_df = history_df.dropna(subset=POSITIONS).reset_index(drop=True)

    # 构建特征集（仅当组合声明了基特征）
    feat_set = None
    if combo.base_features:
        if features_df is None:
            features_df = FeatureEngineer().extract_all_features(history_df)
        feat_set = build_feature_set(features_df, combo)

    rate, nobs, fold_actual, fold_topk = _rolling_oos_hit(
        history_df, spec, k, train_window, step, feat_set
    )

    # 二项检验 vs 数学基线
    p0 = BASELINE[k]
    pvals: dict[str, float] = {}
    rates_out: dict[str, float] = {}
    for p in POSITIONS:
        nn = nobs[p]
        r = rate[p]
        if nn == 0 or (isinstance(r, float) and np.isnan(r)):
            pvals[p] = 1.0
            rates_out[p] = float("nan")
            continue
        k_hit = int(round(r * nn))
        pvals[p] = binomial_two_sided_p(k_hit, nn, p0)
        rates_out[p] = r

    # fdr_bh 返回 (reject_mask, adjusted_p) —— 注意顺序, 切勿解包反了
    reject_mask, adj_p = fdr_bh([pvals[p] for p in POSITIONS])
    adj_d = {p: float(adj_p[i]) for i, p in enumerate(POSITIONS)}
    rej_d = {p: bool(reject_mask[i]) for i, p in enumerate(POSITIONS)}
    fdr_edge = bool(reject_mask.any())

    # 第四道门: 置换零分布 (label-shuffle)。仅复用已算好的 fold_actual/fold_topk, 不重跑逻辑
    perm_info = {
        "n": 0,
        "p_perm": 1.0,
        "perm_passed": False,
        "stat_obs": float("nan"),
        "notes": "permutation disabled",
    }
    if perm_enabled:
        perm_info = _permutation_gate(
            fold_actual, fold_topk, rate, n_perm=n_perm, seed=perm_seed, alpha=perm_alpha
        )

    # 四重门裁定: FDR 信号 + 置换显著 才确认为 EDGE; 否则诚实降级为 NO_EDGE
    #
    # ⛔【2026-09-10 术语清理·勿改】下面两行 verdict 字符串是**历史存档键**，请勿改写：
    #   · "NO_EDGE (consistent with i.i.d.)"            —— 已在 experiments/results/logs 落盘 220 次
    #   · "NO_EDGE (FDR-only, fails permutation gate)"  —— 已落盘 154 次，并存在于 logs/workflow_state.pkl*
    #   改写会破坏跨周期回溯比对。其**语义**按客户 2026-09-10 新范式理解为「未达准入门 → 不提权」，
    #   **不是**「该信号被证明是噪声」；语义澄清一律写在注释里，不得修改字符串值。
    edge_detected = bool(fdr_edge and perm_info["perm_passed"])
    if fdr_edge and perm_info["perm_passed"]:
        verdict = "EDGE_DETECTED (OOS + FDR-BH + permutation)"
    elif fdr_edge and not perm_info["perm_passed"]:
        verdict = "NO_EDGE (FDR-only, fails permutation gate)"
    else:
        verdict = "NO_EDGE (consistent with i.i.d.)"

    # ── 影子赛道挂钩（DEFAULT OFF；未显式 enable 不生效，绝不改生产行为）──
    try:
        from src.core.analysis import shadow_track_adapters as _sta
        if _sta.is_shadow_enabled("experiment_runner"):
            _sta.shadow_propose(
                "experiment_runner",
                hypothesis=f"experiment verdict={verdict} fdr_edge={fdr_edge}",
            )
    except Exception:
        logger.warning(
            "[experiment_runner] 影子赛道挂钩异常(非阻断，默认 OFF，已留痕)", exc_info=True
        )

    return ResearchRecord(
        hypothesis=hypothesis,
        logic=logic_name,
        feature_combo=combo.name,
        k=k,
        ts=time.strftime("%Y-%m-%dT%H:%M:%S"),
        oos_hit_rate=rates_out,
        pvals=pvals,
        adj_pvals=adj_d,
        fdr_reject=rej_d,
        n_obs=nobs,
        perm_n=perm_info["n"],
        p_perm=perm_info["p_perm"],
        perm_passed=perm_info["perm_passed"],
        edge_detected=edge_detected,
        verdict=verdict,
        notes=(
            f"baseline={p0}, train_window={train_window}, step={step}, "
            f"total_periods={len(history_df)} | perm_n={perm_info['n']} "
            f"p_perm={perm_info['p_perm']:.4f} perm_passed={perm_info['perm_passed']}"
        ),
    )
