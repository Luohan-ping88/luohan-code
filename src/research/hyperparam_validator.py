"""
科研平台 · 超参/学习率 验证器（复盘→科研 的关键一环）
========================================================

复盘平台（continuous_review）会提出超参/学习率候选提案（review_hyperparam_proposals.json），
本模块负责让**科研平台用四重门独立复核这些提案**，决定是否晋升为训练锁。

验证方法（镜面 experiment_runner 四重门，但对象是"一组超参数"而非"一个逻辑"）
-----------------------------------------------------------------------
  1. 滚动 walk-forward 样本外命中率：用 [t-tw, t) 训练 GBM(带提案超参)，在 t 期做 Top-k OOS 命中。
  2. 二项检验 p 值（vs i.i.d. 数学基线 k/10）。
  3. Benjamini-Hochberg FDR 跨 5 位多重比较校正。
  4. 置换零分布门（label-shuffle）：真实标签落进 Top-k 的比例是否显著高于随机重排。

纪律
----
  * 防守式：任何异常 → 返回 BELOW_GATE（未达准入门），绝不中断主循环。
  * 时间盒：max_folds 限制折数（默认 30），lightgbm 单模型训练 <1s，总量可控。
  * 诚实：提案未在四重门下拒绝 i.i.d. → 不返回 validated_hyperparams（不锁、不留伪信号）。
  * 仅在 复盘真正给出 lockable 提案时才调用（无信号则科研验证 0 条，循环诚实留白）。
"""

from __future__ import annotations

import logging

import numpy as np
import pandas as pd

from src.core.evaluation.walkforward_evaluator import (
    BASELINE,
    POSITIONS,
    binomial_two_sided_p,
    fdr_bh,
)
from src.research.experiment_runner import _permutation_gate

logger = logging.getLogger("PL5.src.research.hyperparam_validator")

# 复盘提案的 dotted-key → lightgbm 参数名 映射（白名单，与 research_to_training_bridge 一致）
_KEYMAP = {
    "stacking.base_config.n_estimators": "n_estimators",
    "stacking.base_config.max_depth": "max_depth",
    "stacking.base_config.learning_rate": "learning_rate",
    "stacking.base_config.num_leaves": "num_leaves",
    "stacking.base_config.subsample": "subsample",
    "stacking.base_config.colsample_bytree": "colsample_bytree",
    "stacking.base_config.min_child_weight": "min_child_weight",
    "stacking.base_config.reg_alpha": "reg_alpha",
    "stacking.base_config.reg_lambda": "reg_lambda",
}


def _load_data() -> pd.DataFrame | None:
    """加载并清洗 processed 数据（带模块级缓存，供同一 sweep 内多提案复用）。"""
    try:
        from src.core.data.collector import PL5DataCollector

        df = PL5DataCollector().load_processed_data()
        df = df.sort_values("period").reset_index(drop=True)
        for pos in POSITIONS:
            df[pos] = pd.to_numeric(df[pos], errors="coerce")
        df = df.dropna(subset=POSITIONS).reset_index(drop=True)
        return df
    except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
        logger.warning("[超参验证] 数据加载失败: %s", e)
        return None


def _feature_cols(df: pd.DataFrame) -> list[str]:
    drop = set(POSITIONS) | {"period", "date", "draw", "draw_no", "open_time"}
    return [c for c in df.columns if c not in drop and pd.api.types.is_numeric_dtype(df[c])]


def _build_model(params: dict, n_jobs: int = 1):
    """构造 GBM（优先 lightgbm，回退 sklearn）。"""
    try:
        import lightgbm as lgb

        return lgb.LGBMClassifier(n_jobs=n_jobs, verbose=-1, random_state=20260817, **params)
    except Exception:  # 边界统一捕获全部异常（兜底）
        from sklearn.ensemble import GradientBoostingClassifier

        sk = {
            k: v
            for k, v in params.items()
            if k
            in (
                "n_estimators",
                "max_depth",
                "learning_rate",
                "min_samples_leaf",
                "subsample",
                "max_features",
            )
        }
        if "learning_rate" not in sk:
            sk["learning_rate"] = 0.1
        if "n_estimators" not in sk:
            sk["n_estimators"] = 100
        if "max_depth" not in sk:
            sk["max_depth"] = 4
        return GradientBoostingClassifier(random_state=20260817, **sk)


def _walkforward_oos(
    df: pd.DataFrame,
    feat_cols: list[str],
    hp: dict,
    k: int,
    train_window: int,
    step: int,
    max_folds: int,
):
    """滚动 walk-forward：返回 (rate, nobs, fold_actual, fold_topk)。"""
    params = {v: hp[kk] for kk, v in _KEYMAP.items() if kk in hp}
    # 数值兜底
    params.setdefault("n_estimators", 100)
    params.setdefault("learning_rate", 0.1)
    params["n_estimators"] = int(min(max(int(params.get("n_estimators", 100)), 40), 250))
    if "num_leaves" in params:
        params["num_leaves"] = int(min(max(int(params["num_leaves"]), 8), 63))
    if "max_depth" in params:
        params["max_depth"] = int(min(max(int(params["max_depth"]), 2), 10))

    n = len(df)
    starts = list(range(train_window, n, step))
    if max_folds and len(starts) > max_folds:
        starts = starts[-max_folds:]

    hits = {p: [] for p in POSITIONS}
    actual_digits = {p: [] for p in POSITIONS}
    topk_sets = {p: [] for p in POSITIONS}
    for t in starts:
        train = df.iloc[t - train_window : t]
        test = df.iloc[t]
        Xtr = train[feat_cols].values.astype(float)
        Xte = np.asarray(test[feat_cols], dtype=float).reshape(1, -1)
        try:
            model = _build_model(params)
            for pi, p in enumerate(POSITIONS):
                ytr = train[p].values.astype(int)
                model.fit(Xtr, ytr)
                proba = model.predict_proba(Xte)[0]
                topk = np.argsort(-proba)[:k]
                topk_sets[p].append(topk)
                actual_digits[p].append(int(test[p]))
                hits[p].append(1 if int(test[p]) in topk else 0)
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning("[超参验证] 折 t=%d 失败: %s", t, e)
            continue

    rate = {p: float(np.mean(hits[p])) if hits[p] else float("nan") for p in POSITIONS}
    nobs = {p: len(hits[p]) for p in POSITIONS}
    fold_actual = {p: np.asarray(actual_digits[p], dtype=int) for p in POSITIONS}
    fold_topk = {p: np.asarray(topk_sets[p], dtype=int) for p in POSITIONS}
    return rate, nobs, fold_actual, fold_topk


def validate_hyperparam_proposal(
    proposal: dict,
    k: int = 8,
    train_window: int = 300,
    step: int = 60,
    max_folds: int = 30,
    n_perm: int = 300,
    perm_seed: int = 20260817,
    perm_alpha: float = 0.05,
    df: pd.DataFrame | None = None,
) -> dict:
    """验证单个复盘超参/学习率提案。返回含 edge_detected / validated_hyperparams 的字典。

    proposal 期望结构:
      {"hyperparams": {"stacking.base_config.learning_rate": 0.08, ...},
       "reason": "...", "signal_source": "...", "lockable": true}
    """
    hp = proposal.get("hyperparams", {}) or {}
    reason = proposal.get("reason", "")
    signal_source = proposal.get("signal_source", "")
    lockable = bool(proposal.get("lockable", True))

    if not hp or not any(kk in _KEYMAP for kk in hp):
        return {
            "edge_detected": False,
            "validated_hyperparams": {},
            "verdict": "BELOW_GATE (空提案或含非白名单键)",
            "note": "无白名单内超参可验证",
        }

    data = df if df is not None else _load_data()
    if data is None or len(data) < train_window + 50:
        return {
            "edge_detected": False,
            "validated_hyperparams": {},
            "verdict": "BELOW_GATE (数据不足)",
            "note": "processed 数据不足，跳过验证",
        }

    feat_cols = _feature_cols(data)
    if not feat_cols:
        return {
            "edge_detected": False,
            "validated_hyperparams": {},
            "verdict": "BELOW_GATE (无特征列)",
        }

    try:
        rate, nobs, fold_actual, fold_topk = _walkforward_oos(
            data, feat_cols, hp, k, train_window, step, max_folds
        )
    except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
        logger.warning("[超参验证] walk-forward 失败: %s", e)
        return {
            "edge_detected": False,
            "validated_hyperparams": {},
            "verdict": "BELOW_GATE (walk-forward 异常)",
            "note": str(e),
        }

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

    reject_mask, adj_p = fdr_bh([pvals[p] for p in POSITIONS])
    adj_d = {p: float(adj_p[i]) for i, p in enumerate(POSITIONS)}
    rej_d = {p: bool(reject_mask[i]) for i, p in enumerate(POSITIONS)}
    fdr_edge = bool(reject_mask.any())

    perm_info = {"n": 0, "p_perm": 1.0, "perm_passed": False}
    if fdr_edge:
        try:
            perm_info = _permutation_gate(
                fold_actual,
                fold_topk,
                rate,
                n_perm=n_perm,
                seed=perm_seed,
                alpha=perm_alpha,
                min_folds=30,
            )
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning("[超参验证] 置换门异常: %s", e)

    # ⛔【2026-09-10 术语清理·勿改】下面两行 verdict 字符串是**历史存档键**，请勿改写：
    #   · "NO_EDGE (consistent with i.i.d.)"            —— 已在 experiments/results/logs 落盘 220 次
    #   · "NO_EDGE (FDR-only, fails permutation gate)"  —— 已落盘 154 次，并存在于 logs/workflow_state.pkl*
    #   （与 src/research/experiment_runner.py 同源同键。）改写会破坏跨周期回溯比对。
    #   其**语义**按客户 2026-09-10 新范式理解为「未达准入门 → 不提权」，**不是**
    #   「该信号被证明是噪声」；语义澄清一律写在注释里，不得修改字符串值。
    edge_detected = bool(fdr_edge and perm_info.get("perm_passed", False))
    if edge_detected:
        verdict = "EDGE_DETECTED (OOS + FDR-BH + permutation) —— 提案超参显著优于 i.i.d."
    elif fdr_edge and not perm_info.get("perm_passed", False):
        verdict = "NO_EDGE (FDR-only, fails permutation gate)"
    else:
        verdict = "NO_EDGE (consistent with i.i.d.)"

    validated = {}
    if edge_detected and lockable:
        validated = {kk: hp[kk] for kk in hp if kk in _KEYMAP}

    return {
        "edge_detected": edge_detected,
        "validated_hyperparams": validated,
        "oos_hit_rate": rates_out,
        "pvals": pvals,
        "adj_pvals": adj_d,
        "fdr_reject": rej_d,
        "n_obs": nobs,
        "p_perm": perm_info.get("p_perm", 1.0),
        "perm_passed": perm_info.get("perm_passed", False),
        "perm_n": perm_info.get("n", 0),
        "verdict": verdict,
        "reason": reason,
        "signal_source": signal_source,
        "lockable": lockable,
        "hypothesis": f"复盘提案超参 {hp} ({reason}) 是否在四重门下显著优于 i.i.d. 基线",
        "notes": f"baseline={p0}, train_window={train_window}, step={step}, "
        f"max_folds={max_folds}, perm_n={perm_info.get('n',0)} "
        f"p_perm={perm_info.get('p_perm', 1.0):.4f}",
    }


if __name__ == "__main__":
    import pprint

    # 自测：用当前 best_hyperparams 作为提案，应能跑通（多数情况下 NO_EDGE，诚实）
    sample = {
        "hyperparams": {
            "stacking.base_config.learning_rate": 0.08,
            "stacking.base_config.n_estimators": 150,
        },
        "reason": "self-test baseline",
        "signal_source": "test",
        "lockable": True,
    }
    pprint.pprint(validate_hyperparam_proposal(sample))
