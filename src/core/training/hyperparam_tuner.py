"""
超参数优化器（生产级） - 将调优结果真正应用到生产训练

问题背景：
    系统原本存在大量"超参数优化"代码（OptimizationAgent / model_evaluator），
    但日常生产工作流的 optimization 步骤实际只做"推理策略评估"，其产出
    (best_strategy) 与模型超参无关；training 步骤只读静态 config/model_config.yaml，
    从不加载任何 HPO 结果。导致超参优化能力与生产训练彻底断开。

本模块职责（参照 best_feature_config.json 的"优化->训练"闭环范式）：
    1. 运行真实、有界、内存安全的超参数随机搜索（基于时间序列交叉验证）。
    2. 将最优超参持久化到 models/best_hyperparams.json（与 best_feature_config.json 并列）。
    3. 提供 load_best_hyperparams()（带缓存过期）与 apply_hyperparams_to_config()，
       供 task_train 在每次生产训练时真正加载并注入 ModelConfig。

设计要点：
    * 搜索空间偏向正则化（降低 max_depth、启用 subsample/reg），直接针对系统已确认的
      过度建模（过拟合比 3.58）问题，而非一味增加复杂度。
    * n_jobs=1、有限迭代 + 硬性时间预算，避免 OOM 与调度阻塞。
    * 所有调用方均有 try/except 回退，HPO 失败绝不影响原有训练路径。
"""
import json
import time
from datetime import timedelta
from typing import Any

import numpy as np
import pandas as pd
from sklearn.model_selection import TimeSeriesSplit, cross_val_score

from src.core.config import LOGS_DIR, MODELS_DIR
from src.core.utils import logger
from src.core.utils.time_utils import now_utc8, parse_iso_aware

# 超参结果缓存有效期（天）。超过则重新优化。
# 用户设计决策(2026-07-10): 开奖数据每期变化，超参需随数据重优化，
# 故设为 0 —— 每个日循环强制重跑超参搜索（约 15min, n_jobs=1, 内存安全）。
_HP_CACHE_DAYS = 0

# 结果文件名（与 best_feature_config.json 并列，便于统一排查）
_HP_FILENAME = "best_hyperparams.json"


def _to_native(v):
    """将 numpy 标量/数组转换为可 JSON 序列化的原生类型。"""
    if isinstance(v, (np.integer,)):
        return int(v)
    if isinstance(v, (np.floating,)):
        return float(v)
    if isinstance(v, (np.bool_,)):
        return bool(v)
    if isinstance(v, np.ndarray):
        return v.tolist()
    return v


# 静态基线搜索空间（无历史最优时的回退）
# num_leaves 偏向正则化（偏低值），与 max_depth 形成一致性约束（见 enhanced_predictor 的 2**max_d 上限）
#
# 【2026-07-13 收紧上限】直接降低搜索空间的峰值，进而压低训练内存/耗时峰值。
#   依据：07-12 周期首次「真实」HPO 选了 n_estimators=400（生产再 //2 = 200）推高训练峰值，
#   叠加外来 E:\pailiewu-01 进程争内存，导致流水线被外来扫描误杀。
#   收紧后 n_estimators≤200（生产≤100）、max_depth≤8（生产≤4）、num_leaves≤31，
#   在「偏向正则化」前提下进一步压低模型规模；自适应收窄仅会在已知最优邻域精炼，不会越过硬上限。
_STATIC_SEARCH_SPACE = {
    "n_estimators": [60, 100, 150, 200],
    "max_depth": [4, 6, 8],
    "learning_rate": [0.03, 0.05, 0.08, 0.1],
    "reg_alpha": [0.0, 0.1, 0.5, 1.0],
    "reg_lambda": [0.5, 1.0, 2.0],
    "min_child_weight": [3, 5, 10],
    "subsample": [0.7, 0.8, 0.9],
    "colsample_bytree": [0.7, 0.8, 0.9],
    "num_leaves": [15, 23, 31],
}

# 【2026-07-13 硬上限】无论自适应搜索如何收窄、历史最优多大，注入生产的超参绝不超此。
#   这是「时序对齐 HPO」与生产之间的最后一道闸门：即便历史 best_hyperparams.json
#   残留 n_estimators=400（07-12 旧值），也会被钳到 200 再注入。
#   注：enhanced_predictor 在 _get_model_configs 中还会对 n_estimators/max_depth 做 //2，
#   故生产单基模型实际树数 ≤100、深度 ≤4；num_leaves 另受 2**max_d 一致性上限。
_HP_CAPS = {
    "n_estimators": 200,  # 生产 _get_model_configs 再 //2 -> ≤100/基模型
    "max_depth": 8,  # 生产 //2 -> ≤4
    "num_leaves": 31,  # 与 max_depth 一致性约束(2**max_d)下进一步压低
}


def _clamp_params(params: dict[str, Any]) -> dict[str, Any]:
    """将超参钳制到硬上限（见 _HP_CAPS），仅作用于真正流入生产的键。"""
    out = dict(params)
    for k, cap in _HP_CAPS.items():
        if k in out and isinstance(out[k], (int, float)):
            out[k] = type(out[k])(min(out[k], cap))
    return out


def _complexity(params: dict[str, Any]) -> float:
    """模型复杂度代理：值越小 = 树更少/更浅、正则更强 = 更稳定/更不易过拟合。

    用于「稳定性感知覆选」：在零假设参照（无信号）彩票数据上，所有候选的
    CV 准确率都≈机会值(≈0.10)、彼此无判别力；此时不应在噪声里
    随机挑一个（会导致逐周期超参跳变→预测不稳定），而应挑最
    简单/最正则化的那个（奥卡姆剃刀），直接压低过拟合比(3.58)与波动率。
    """
    c = float(params.get("n_estimators", 100)) * (float(params.get("max_depth", 4)) + 1.0)
    c += 5.0 * float(params.get("num_leaves", 31))
    c -= 50.0 * (float(params.get("reg_alpha", 0)) + float(params.get("reg_lambda", 0)))
    c -= 10.0 * float(params.get("min_child_weight", 0))
    c -= 20.0 * (
        (1.0 - float(params.get("subsample", 0.8)))
        + (1.0 - float(params.get("colsample_bytree", 0.8)))
    )
    return c


def _narrow_candidates(key: str, candidates, center_val) -> list:
    """围绕历史最优值收窄候选，实现『搜索范围最佳值』的累积学习。

    - 整型超参(n_estimators/max_depth)：在有序列表里取最优值 ±1 邻域（3 个候选）。
    - 浮点超参：在最优值附近生成乘性带 (0.7x, 1.0x, 1.4x)，并按静态区间裁剪。
    任何异常均返回原候选列表（不缩小）。
    """
    try:
        cand = list(candidates)
        if center_val is None:
            return cand
        if key in ("n_estimators", "max_depth", "num_leaves"):
            try:
                idx = cand.index(center_val)
            except ValueError:
                idx = min(range(len(cand)), key=lambda i: abs(cand[i] - center_val))
            lo, hi = max(0, idx - 1), min(len(cand) - 1, idx + 1)
            return cand[lo : hi + 1]
        lo_b, hi_b = min(cand), max(cand)
        band = sorted({round(v, 4) for v in (center_val * f for f in (0.7, 1.0, 1.4))})
        band = [v for v in band if lo_b - 1e-9 <= v <= hi_b + 1e-9]
        if len(band) < 2:
            # 防止锁死在单点：补一个静态列表里最接近且不同的值，保留最小探索能力
            for v in sorted(cand, key=lambda x: abs(x - center_val)):
                if abs(v - center_val) > 1e-9 and v not in band:
                    band.append(v)
                    break
        return band if band else [center_val]
    except Exception:  # 边界统一捕获全部异常（兜底）
        return list(candidates)


def get_search_space(center: dict[str, Any] | None = None) -> dict[str, list[Any]]:
    """超参数搜索空间。

    仅包含真正会流入生产 base model 的键（见 enhanced_predictor._get_model_configs）：
        n_estimators / max_depth   -> 所有 base model（应用时会 //2）
        learning_rate              -> lgbm / xgb / gbm
        num_leaves                 -> lgbm（与 max_depth 一致性约束，上限 2**max_d）
        reg_alpha / reg_lambda / min_child_weight / subsample / colsample_bytree -> lgbm / xgb
    空间整体偏向正则化，针对过度建模问题。

    自适应（2026-07-10 客户设计落地）：传入上一轮 best_hyperparams 作为 center 时，
    围绕历史最优值收窄每个键的候选，使每轮随机搜索都在已知最优区域精炼——
    即『学习超参数搜索范围的最佳值』的累积闭环。无 center 或异常时回退静态基线。
    """
    try:
        if not center:
            return {k: list(v) for k, v in _STATIC_SEARCH_SPACE.items()}
        out = {}
        for k, v in _STATIC_SEARCH_SPACE.items():
            out[k] = _narrow_candidates(k, v, center.get(k))
        for k in out:
            if not out[k]:
                out[k] = list(_STATIC_SEARCH_SPACE[k])
        return out
    except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
        logger.warning(f"[HPO] 自适应搜索空间构建失败，回退静态空间: {e}")
        return {k: list(v) for k, v in _STATIC_SEARCH_SPACE.items()}


def _primary_model():
    """选择用于评分的主 base model（优先使用参数最全的 lgbm/xgb，否则 rf）。"""
    try:
        from lightgbm import LGBMClassifier

        return LGBMClassifier, {"verbose": -1, "random_state": 42, "n_jobs": 1}
    except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
        logger.warning(f"[hyperparam_tuner.py:L187] 静默异常已留痕: {e!r}")
    try:
        from xgboost import XGBClassifier

        return XGBClassifier, {
            "use_label_encoder": False,
            "eval_metric": "mlogloss",
            "verbosity": 0,
            "random_state": 42,
            "n_jobs": 1,
        }
    except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
        logger.warning(f"[hyperparam_tuner.py:L199] 静默异常已留痕: {e!r}")
    from sklearn.ensemble import RandomForestClassifier

    return RandomForestClassifier, {"random_state": 42, "n_jobs": 1}


def _filter_params(model_cls, extra: dict[str, Any], params: dict[str, Any]) -> dict[str, Any]:
    """仅保留目标模型接受的参数，并对树数量/深度施加与生产线一致的 //2。

    生产在 _get_model_configs 中对 n_estimators/max_depth 做了 //2，
    这里评分时也做同样变换，保证 HPO 评估反映真实训练效果。
    """
    try:
        accepted = set(model_cls().get_params().keys())
    except Exception:  # 边界统一捕获全部异常（兜底）
        accepted = set()
    out: dict[str, Any] = {}
    for k, v in extra.items():
        if k in accepted:
            out[k] = _to_native(v)
    for k, v in params.items():
        v = _to_native(v)
        if k in ("n_estimators", "max_depth") and isinstance(v, int):
            cap = _HP_CAPS.get(k)
            v = max(1, v // 2)
            if cap is not None:
                v = max(1, min(v, cap // 2))
        if k == "num_leaves" and isinstance(v, int):
            cap = _HP_CAPS.get("num_leaves")
            v = max(2, v)
            if cap is not None:
                v = min(v, cap)
        if k in accepted:
            out[k] = v
    return out


def _score_candidate(
    params: dict[str, Any], X, y, model_cls, extra: dict[str, Any], n_splits: int = 3
) -> "tuple[float, float]":
    """对单个候选超参做时间序列交叉验证评分，返回 (准确率均值, 标准差)。

    返回标准差是为了「稳定性感知选择」：在零假设参照（无信号）彩票数据上，所有候选
    的准确率均值都≈10% 上限、几乎无判别力；但跨折/跨位置的标准差
    能反映配置的训练稳定性——低方差=更稳。这是超参唯一可被有效优化的
    信号（准确率均值本身无信号）。
    """
    try:
        clf = model_cls(**_filter_params(model_cls, extra, params))
        tscv = TimeSeriesSplit(n_splits=n_splits)
        scores = cross_val_score(clf, X, y, cv=tscv, scoring="accuracy", n_jobs=1)
        return float(np.mean(scores)), float(np.std(scores))
    except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
        logger.warning(f"[HPO] 候选评分失败: {e}")
        return -1.0, 0.0


def _temporal_aligned_Xy(df_features: pd.DataFrame, cols, pos: str):
    """构造时序对齐的 (X, y)：X[i] -> y[i+1]，与生产 _fit_position_models 严格一致。

    排列五未显出可拒绝 i.i.d. 的证据（按无信号序列处理）。若不偏移，X[i] 直接携带 y[i]（当期号码）信息，
    cross_val_score 会把『已知当期号码』当成可预测信号，产生虚假高准确率
    （目标泄漏，证据见 07-11 best_cv_score=0.7608 远超 i.i.d. 随机基线 ~10%）。
    偏移后 X[i] 只能预测 y[i+1]，与生产训练/预测对齐，CV 分数才能反映真实泛化。
    """
    X = df_features[cols].values
    y = df_features[pos].values
    if len(X) > 1:
        X, y = X[:-1], y[1:]
    return X, y


def _expected_max_std_normal(m: int) -> float:
    """E[max of m i.i.d. standard normals] — 选择偏差放大因子的期望值。

    用于 HPO 选择阈值标定: 从 m 个候选里挑最高分, 最高分天然比真值高
    se * E[max of m] (Blom 近似 Φ^{-1}((m-0.375)/(m+0.25)))。
    m=6 时 ≈1.2672(与 selection_bias.py 实测一致); m<=1 返回 0。
    """
    if m <= 1:
        return 0.0
    p = (m - 0.375) / (m + 0.25)
    try:
        from scipy import stats  # type: ignore

        return float(stats.norm.ppf(p))
    except Exception:  # 边界统一捕获全部异常（兜底）
        from math import copysign, log, pi, sqrt

        # 纯 Python 回退: erfinv 近似 (Abramowitz & Stegun 7.1.26)
        def _erfinv(x: float) -> float:
            a = 0.147
            ln = log(1.0 - x * x)
            t = (2.0 / (pi * a)) * ln + log(a * pi / 8.0)
            return copysign(sqrt(-ln / 2.0 - t + sqrt(t * t - (1.0 - a) * ln / a)), x)

        return float(sqrt(2.0) * _erfinv(2.0 * p - 1.0))


def run_hyperparameter_optimization(
    df_features: pd.DataFrame,
    feature_cols: list[str],
    time_budget_min: int = 15,
    n_iterations: int = 10,
    positions: list[str] | None = None,
    persist: bool = True,
    max_features: int = 400,
) -> dict[str, Any]:
    """运行有界超参数随机搜索，返回最优配置并（默认）持久化。

    Args:
        df_features: 已做特征工程的 DataFrame（含各位置目标列）。
        feature_cols: 特征列名列表。
        time_budget_min: 硬性时间预算（分钟），到达即停止并返回当前最优。
        n_iterations: 最大迭代次数（受时间预算约束，可能提前结束）。
        positions: 参与评估的位置列表，默认全部 5 位。
        persist: 是否写入 best_hyperparams.json。
        max_features: HPO 代理使用的特征数上限。完整训练可能用 2000+ 特征，
            但超参（深度/学习率/正则）的泛化规律对特征数不敏感，用子集代理
            既能保证评估代表性，又能把单次迭代耗时牢牢控制在预算内。

    Returns:
        结构化结果 dict（best_config / best_cv_score / method / ...）。
    """
    positions = positions or ["wan", "qian", "bai", "shi", "ge"]
    # 截断到 max_features，避免 2000+ 维特征使单次 CV 超出预算
    cols = list(feature_cols)[:max_features]
    if len(cols) < len(feature_cols):
        logger.info(
            f"[HPO] 特征数 {len(feature_cols)} 超过上限 {max_features}，HPO 代理使用前 {len(cols)} 个特征"
        )
    # 读取上一轮最优超参作为搜索中心，实现搜索范围的累积学习（闭环核心）
    prev_best = load_previous_best()
    search = get_search_space(center=prev_best)
    if prev_best:
        logger.info(f"[HPO] 以历史最优超参为搜索中心(累积精炼): {prev_best}")
    else:
        logger.info("[HPO] 无历史最优超参，使用静态基线搜索空间")
    model_cls, extra = _primary_model()
    list(search.keys())
    rng = np.random.default_rng(42)

    start = time.time()
    budget = time_budget_min * 60.0
    # 【正则化优先 · 为何不再优化 CV 准确率】
    # 零假设参照（无信号）彩票数据上，最优候选 CV 准确率≈机会值(0.10)；更复杂模型靠
    # 「记忆训练折」得更高 CV（过拟合驱动），该信号不泛化、且逐周期随随机
    # 取数剧烈跳变。故优化 CV 准确率 = 优化噪声 → 选出随机赢家 → 训练/预测不稳。
    # 因此此处改为【正则化优先】：在全部评估候选里挑复杂度最低者（奥卡姆剃刀），
    # 直接压低过拟合比(3.58) 与逐周期超参跳变。锚点(_simple)保证每周期
    # 都收敛到同一最正则配置 → 训练/预测稳定可复现。
    # （若未来出现真实可学信号, 最高 CV 持续超过按选择偏差标定的 signal_threshold,
    #   才切回「准确率优先」选择 —— 阈值见下方两段式覆选的 E2 修复, 非固定 0.12。）

    # 【2026-07-28 修复·正则化棘轮】原实现取「当前(已收窄)空间的全局最简候选」，
    # 且下一轮以其为中心再收窄 → 每周期锚点单调下移，直至复杂度地板
    # (n_estimators=60/depth=4/lr=0.03/reg最大)。生产再 //2 后模型近似常数，
    # 输出概率近乎平坦 → Top-8 排除对跨期冻结(实测8期真实预测中数字0被排除5次)
    # → 未中高度相关 → 千位 0.375 命中 + 3 连挡。
    # 修复：锚点改为【静态基线空间的中位正则候选】(每键取中位档)，与历史
    # 0.75~0.87 命中期的模型容量一致；锚点不随收窄空间漂移 → 棘轮被拆除，
    # 同时保留「每周期收敛到同一配置」的稳定性初衷。
    _anchor = _clamp_params(
        {k: _to_native(v[len(v) // 2]) for k, v in _STATIC_SEARCH_SPACE.items()}
    )

    best: dict[str, Any] = {"params": None, "score": -1.0, "std": 0.0, "complexity": float("inf")}
    results: list[dict[str, Any]] = []
    it = 0
    best_mean_so_far = -1.0

    while it < n_iterations:
        if time.time() - start > budget:
            logger.info(f"[HPO] 达到时间预算 {time_budget_min}min，提前结束 (已完成 {it} 迭代)")
            break

        # 第 0 次迭代固定评估「静态中位正则锚点」，确保它必被纳入候选集（见上方注释）。
        if it == 0:
            cand = _anchor
        else:
            cand = {k: _to_native(rng.choice(v)) for k, v in search.items()}
        cand = _clamp_params(
            cand
        )  # 【2026-07-13】硬上限钳制（即便静态空间被历史中心收窄到更高候选）
        means, stds = [], []
        for pos in positions:
            if pos not in df_features.columns:
                continue
            # 内层时间守卫：单次迭代若过长，立即终止本迭代剩余位置的评估，
            # 保证总耗时不超过 预算 + 单个位置拟合时间。
            if time.time() - start > budget:
                logger.info("[HPO] 内层达到时间预算，提前结束本迭代")
                break
            # 时序对齐 X[i] -> y[i+1]（关键：避免目标泄漏，见 _temporal_aligned_Xy）
            X, y = _temporal_aligned_Xy(df_features, cols, pos)
            # _score_candidate 现返回 (均值, 标准差)；均值=准确率，标准差=跨折稳定性
            m, s = _score_candidate(cand, X, y, model_cls, extra)
            means.append(m)
            stds.append(s)

        mean = float(np.mean(means)) if means else -1.0
        std = float(np.mean(stds)) if stds else 0.0
        complexity = _complexity(cand)
        results.append({"params": cand, "score": mean, "std": std, "complexity": complexity})
        # 仅用于日志展示的「最高均值」游标；最终选择在循环后做两步法（见下）
        if mean > best_mean_so_far:
            best_mean_so_far = mean
            best = {"params": cand, "score": mean, "std": std, "complexity": complexity}

        logger.info(
            f"[HPO] 迭代 {it + 1}/{n_iterations} 均值={mean:.4f} 标准差={std:.4f} 复杂度={complexity:.1f} 最佳均值={best_mean_so_far:.4f} params={cand}"
        )
        it += 1

    # 【2026-07-28 修复·两段式覆选】+【E2 修复·2026-10-04】阈值按选择偏差重标定
    # 原硬阈 0.12 仅比机会值 0.10 高 0.02; 但「从 M 个候选挑最高分」的选择偏差会把
    # 最高分抬高 se×E[max of M](M=6 时≈4.14pp) → 0.12 落在选择噪声地板内,
    # 会在 i.i.d. 噪声上误触发「准确率优先」= 复活赢家诅咒。故阈值改为:
    #   selection_floor = CHANCE + se_hat*E_max(M)   # 选择偏差本身抬高的量
    #   signal_threshold = selection_floor + se_hat  # 再留 1 个 se 余量
    # 仅当最高分真的超过 signal_threshold(已扣除选择偏差)才切准确率优先; 否则维持
    # 静态中位正则锚点(拆除正则化棘轮, 跨周期稳定)。
    if results:
        _by_score = max(results, key=lambda r: (r["score"], -r["complexity"]))
        M = len(results)
        se_hat = float(np.std([r["score"] for r in results], ddof=1)) if M > 1 else 0.0
        e_max = _expected_max_std_normal(M)
        selection_floor = 0.10 + se_hat * e_max
        signal_threshold = selection_floor + se_hat
        if se_hat > 0 and _by_score["score"] >= signal_threshold:
            chosen = _by_score
            logger.info(
                f"[HPO] 检测到真实可学信号(cv={_by_score['score']:.4f}≥阈值{signal_threshold:.4f}"
                f"=机会0.10+选择地板{selection_floor:.4f}+1se), 按准确率选择"
            )
        else:
            chosen = next((r for r in results if r["params"] == _anchor), results[0])
            logger.info(
                f"[HPO] 无可学信号(最高cv={_by_score['score']:.4f}<阈值{signal_threshold:.4f}, "
                f"选择地板={selection_floor:.4f}), 采用静态中位正则锚点(拆除棘轮)"
            )
        best = {
            "params": chosen["params"],
            "score": chosen["score"],
            "std": chosen["std"],
            "complexity": chosen["complexity"],
        }

    out = {
        "best_config": {
            "stacking": {
                "base_config": {k: _to_native(v) for k, v in (best["params"] or {}).items()}
            }
        },
        "best_cv_score": _to_native(best["score"]),
        "best_cv_std": _to_native(best["std"]),
        "best_complexity": _to_native(best["complexity"]),
        "method": "random_search_timeseries_stability_aware",
        "primary_model": model_cls.__name__,
        "n_iterations": it,
        "search_space": search,
        "positions": positions,
        "last_updated": now_utc8().isoformat(),
        "applied": True,
    }
    # 闭环追溯：记录本周期评估选出的最佳策略，便于审计『评估→学习』链路
    try:
        fb = MODELS_DIR / "evaluation_feedback.json"
        if fb.exists():
            with open(fb, "r", encoding="utf-8") as f:
                fb_data = json.load(f)
            out["prev_best_strategy"] = fb_data.get("best_strategy_name")
    except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
        logger.warning(f"[hyperparam_tuner.py:L434] 静默异常已留痕: {e!r}")
    if persist:
        _persist(out)
        _persist_stability_history(out)
    return out


def _persist(out: dict[str, Any]) -> None:
    """将结果写入 models/ 与 logs/ 两处（与 best_feature_config.json 保持一致）。"""
    data = {
        "best_config": out["best_config"],
        "best_cv_score": out["best_cv_score"],
        "method": out["method"],
        "primary_model": out.get("primary_model"),
        "n_iterations": out.get("n_iterations"),
        "search_space": out.get("search_space"),
        "positions": out.get("positions"),
        "last_updated": out["last_updated"],
        "applied": True,
    }
    for d in [MODELS_DIR, LOGS_DIR]:
        try:
            p = d / _HP_FILENAME
            with open(p, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2, ensure_ascii=False)
            logger.info(f"[HPO] 超参数已保存: {p}")
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[HPO] 保存失败 {d}: {e}")


def _persist_stability_history(out: dict[str, Any]) -> None:
    """【R5 · 超参稳定性监控】将本轮 HPO 的稳定性指标追加写入
    logs/hpo_stability_history.jsonl（每行一条），供跨周期追踪：
      - best_complexity：越低=越正则/越稳；若逐周期跳变→不稳定。
      - best_cv_std：跨折标准差；越低=预测越稳。
      - best_cv_score：≈0.10 即 i.i.d. 机会基线，无信号属正常。
      - status：ok / no_valid_evaluation（本轮无任何有效位置评估，此时
        best_cv_score 为 null 而非数值 —— 2026-10-02 D-2 修复，原 -1.0 哨兵
        会污染下游均值/极差统计）。
    结合「正则化优先」选择，期望 best_complexity 稳定收敛、best_cv_std 低位。
    """
    try:
        # 【D-01 修复 D-2】失败哨兵治理：means 为空时 best_cv_score=-1.0 是
        # 「无有效评估」标记而非测量值，写入台账会被下游均值/极差统计污染
        # （实测 logs/hpo_stability_history.jsonl 134 条中 3 条 -1.0）。
        # 台账侧改为 null + status 字段；best_hyperparams.json 不受影响
        # （load/apply 链路只读 best_config，不读 best_cv_score）。
        _cv = out.get("best_cv_score")
        _no_eval = _cv is None or _cv == -1.0
        record = {
            "timestamp": now_utc8().isoformat(),
            "method": out.get("method"),
            "best_cv_score": None if _no_eval else _cv,
            "status": "no_valid_evaluation" if _no_eval else "ok",
            "best_cv_std": out.get("best_cv_std"),
            "best_complexity": out.get("best_complexity"),
            "n_iterations": out.get("n_iterations"),
            "best_base_config": {
                k: (out.get("best_config") or {}).get("stacking", {}).get("base_config", {}).get(k)
                for k in [
                    "n_estimators",
                    "max_depth",
                    "learning_rate",
                    "reg_alpha",
                    "reg_lambda",
                    "min_child_weight",
                    "subsample",
                    "colsample_bytree",
                    "num_leaves",
                ]
            },
        }
        p = LOGS_DIR / "hpo_stability_history.jsonl"
        with open(p, "a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
        logger.info(f"[HPO] 稳定性记录已追加: {p}")
    except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
        logger.warning(f"[HPO] 稳定性记录失败: {e}")


def load_best_hyperparams(cache_days: int = _HP_CACHE_DAYS) -> dict[str, Any] | None:
    """读取已持久化的最优超参；缓存过期或不存在返回 None。"""
    for d in [MODELS_DIR, LOGS_DIR]:
        p = d / _HP_FILENAME
        if p.exists():
            try:
                with open(p, "r", encoding="utf-8") as f:
                    data = json.load(f)
                lu = data.get("last_updated")
                if lu:
                    age = now_utc8() - parse_iso_aware(lu)
                    if age > timedelta(days=cache_days):
                        logger.info(f"[HPO] 缓存过期 ({age.days}天>{cache_days}天)，将重新优化")
                        return None
                return data
            except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
                logger.warning(f"[HPO] 读取失败 {p}: {e}")
    return None


def load_previous_best() -> dict[str, Any] | None:
    """读取已持久化的最优超参（忽略缓存过期），作为下一轮搜索中心。

    与 load_best_hyperparams 的区别：本函数只负责把『上一轮最优值』取出来当
    搜索中心（实现搜索范围累积学习），不做缓存过期判断——
    因 _HP_CACHE_DAYS=0 时 load_best_hyperparams 恒返回 None。
    """
    for d in [MODELS_DIR, LOGS_DIR]:
        p = d / _HP_FILENAME
        if p.exists():
            try:
                with open(p, "r", encoding="utf-8") as f:
                    data = json.load(f)
                bc = (data.get("best_config") or {}).get("stacking", {}).get("base_config", {})
                if bc:
                    return {k: _to_native(v) for k, v in bc.items()}
            except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
                logger.warning(f"[HPO] 读取历史最优失败 {p}: {e}")
    return None


def apply_hyperparams_to_config(mc, best: dict[str, Any]):
    """将 best_hyperparams.json 中的 stacking.base_config 注入 ModelConfig。

    只写入实际存在于结果中的键，不触碰其他配置段（hmm/copula/bsts/rl 等保持 yaml 原值）。
    """
    bc = (best.get("best_config") or {}).get("stacking", {}).get("base_config", {})
    for k, v in bc.items():
        try:
            val = _to_native(v)
            # 【2026-07-13】注入前再钳制一次，防残留/外来 best_hyperparams.json 超上限
            if k in _HP_CAPS and isinstance(val, (int, float)):
                val = type(val)(min(val, _HP_CAPS[k]))
            mc.set(f"stacking.base_config.{k}", val)
        except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[HPO] 应用参数失败 {k}={v}: {e}")
    return mc
