"""特征组消融「影子度量」—— Stage 0 归因底座（只读生产预测，不改任何生产配置）。

背景
----
特征组建议目前【无执行端】：merit_ledger 会算 by_feature_group，self_learning 会生成
组级裁决，但 enhanced_predictor 只消费 dim=="model"。更根本的问题是：21 个特征组始终
同时启用 ⇒ 它们在 by_feature_group 中 100% 共现 ⇒ 统计上无法把战绩归因到单个组。
本模块用「逐组消融影子实验」提供单组增益的独立估计，为 Stage 1(组配额执行端) 提供
归因依据。设计见 results/feature_group_actuator_design_20260830.md。

原理
----
用同一批已训练模型，在最近的 OOS 窗口上做两遍推理：
  · 基线：完整特征
  · 消融：把该组全部列置为「训练期均值」（该组不再携带个体信息）
比较 Top-k 命中率的**配对差异**（逐 期×位置 配对），并给出置信区间。

方法学局限（必须如实标注，不得包装成因果结论）
------------------------------------------
1. 消融=置为均值，对模型而言是分布外输入，其输出差异【不等价于】"去掉该组重训"。
   严谨做法是重训 N 个消融模型，在 7907MB 内存 / 9.5-11.5h 周期下不可行。
2. 只作用于【消费特征矩阵的模型分支】(stacking)；hmm/copula/bsts/mamba/itransformer
   直接吃原始号码序列，消融特征列对它们无影响 ⇒ 本度量只反映特征分支的贡献，
   最终融合后的影响会被模型权重稀释。
3. 窗口样本量有限，delta 的 CI 常跨越 0；须多周期累积（旋转测量）才有判别力。

安全约束
--------
· 纯影子：不写模型、不改契约、不影响预测与报告内容
· 任何异常都吞掉并告警，绝不阻断训练任务
· 时间预算 / 内存门 / 环境变量 kill switch (PL5_FG_ABLATION=0)
"""
from __future__ import annotations

import json
import logging
import os
import time
from pathlib import Path
from typing import Any

import numpy as np

from src.core.utils.time_utils import now_utc8

logger = logging.getLogger("PL5.src.core.features.group_ablation")

try:  # 项目内绝对路径（避免 cwd 依赖）
    from src.core.config import LOGS_DIR as _LOGS_DIR
except Exception:  # pragma: no cover  # 边界统一捕获全部异常（兜底）
    _LOGS_DIR = Path(__file__).resolve().parents[3] / "logs"

OUTPUT_PATH = Path(_LOGS_DIR) / "feature_group_ablation.json"
FEATURE_STATE_PATH = Path(_LOGS_DIR) / "feature_ablation_state.json"
POSITIONS = ["wan", "qian", "bai", "shi", "ge"]

DEFAULT_TOP_K = int(os.environ.get("PL5_FG_ABLATION_TOP_K", "8"))
DEFAULT_N_PERIODS = int(os.environ.get("PL5_FG_ABLATION_N_PERIODS", "60"))
DEFAULT_PER_RUN = int(os.environ.get("PL5_FG_ABLATION_GROUPS_PER_RUN", "3"))
DEFAULT_BUDGET_S = float(os.environ.get("PL5_FG_ABLATION_BUDGET_S", "600"))
MEM_GATE_PCT = float(os.environ.get("PL5_FG_ABLATION_MEM_GATE", "85"))

# 【R3】逐特征消融（对照验证报告 2026-10-05 整改项 R3）轮转参数
DEFAULT_FEATURES_PER_RUN = int(os.environ.get("PL5_FEATURE_ABLATION_PER_RUN", "8"))
DEFAULT_FEATURE_BUDGET_S = float(os.environ.get("PL5_FEATURE_ABLATION_BUDGET_S", "300"))
AUTO_MASK_ENV = "PL5_FEATURE_ABLATION_AUTO_MASK"
DEFAULT_AUTO_MASK_MIN_RUNS = 3


def _auto_mask_enabled() -> bool:
    """【拍板项②】自动置位总开关：PL5_FEATURE_ABLATION_AUTO_MASK（默认 0=关）。"""
    v = str(os.environ.get(AUTO_MASK_ENV, "0")).strip().lower()
    return v in ("1", "true", "yes", "on")

_METHOD_NOTE = (
    "消融=将该组列置为训练期均值(分布外输入), 差异不等价于'去掉该组重训'; "
    "仅度量消费特征矩阵的分支(stacking), 序列类模型不受影响; 不可作因果结论。"
)


def _enabled() -> bool:
    """环境变量 kill switch，默认开启（'0'/'false'/'off' 关闭）。"""
    v = str(os.environ.get("PL5_FG_ABLATION", "1")).strip().lower()
    return v not in ("0", "false", "off", "no")


def _memory_ok() -> bool:
    """已用内存 > MEM_GATE_PCT 则跳过（与项目巡检内存门同口径）。"""
    try:
        import psutil

        if psutil.virtual_memory().percent > MEM_GATE_PCT:
            logger.warning(
                f"[组消融] 已用内存 {psutil.virtual_memory().percent:.1f}% > {MEM_GATE_PCT}%，本轮跳过"
            )
            return False
    except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
        logger.warning(f"[group_ablation.py:L85] 静默异常已留痕: {e!r}")
    return True


# ----------------------------------------------------------------------
# 1) 特征组 → 列 映射
# ----------------------------------------------------------------------
def build_group_column_map(
    engineer: Any,
    sample_df: Any,
    exclude: list[str] | None = None,
) -> dict[str, list[str]]:
    """逐组计算一次，取「该组新增的列」作为组→列映射。

    为什么不用 FeatureScaler._get_group：生产实例化 FeatureScaler 时未传
    group_mapping（engineer.py:898），_get_group 恒返回 "_default"，映射实为空。

    注意：逐组重算会真实执行各组的计算逻辑（含 deep_learning 的 LSTM 训练），
    开销大 ⇒ 调用方应使用带缓存的 get_group_column_map()，仅在特征集变化时重算。
    """
    mapping: dict[str, list[str]] = {}
    exclude = set(
        exclude
        if exclude is not None
        else [g for g in str(os.environ.get("PL5_FG_ABLATION_EXCLUDE", "deep_learning")).split(",") if g]
    )
    try:
        groups = list(engineer.config.get_enabled_features() or [])
    except Exception:  # 边界统一捕获全部异常（兜底）
        groups = []

    base_cols = set(sample_df.columns)
    for gname in groups:
        if gname in exclude:
            continue
        try:
            out = engineer._compute_feature_group(sample_df, gname)
            added = [c for c in out.columns if c not in base_cols]
            if added:
                mapping[gname] = added
        except Exception as e:  # 单组失败不影响其他组  # 边界统一捕获异常并记录（含异常对象）
            logger.debug(f"[组消融] 组 {gname} 列映射构建失败(跳过): {e}")
    return mapping


def get_group_column_map(
    engineer: Any,
    raw_df: Any,
    feature_cols: list[str],
) -> dict[str, list[str]]:
    """带缓存的组→列映射：仅当特征列集合变化时重算（避免每周期触发 LSTM 训练）。

    raw_df 必须是【未抽特征的原始数据】（含 wan/qian/bai/shi/ge）——映射靠"该组新增了
    哪些列"判定，若传入已抽好特征的矩阵，所有组列都已存在，added 必为空。
    """
    import hashlib

    sig = hashlib.sha256("\x00".join(sorted(feature_cols)).encode("utf-8")).hexdigest()[:16]
    cache_path = Path(_LOGS_DIR) / "feature_group_column_map.json"
    try:
        if cache_path.exists():
            c = json.loads(cache_path.read_text(encoding="utf-8"))
            if c.get("feature_sig") == sig and isinstance(c.get("map"), dict):
                return c["map"]
    except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
        logger.warning(f"[group_ablation.py:L150] 静默异常已留痕: {e!r}")

    sample = raw_df.tail(120) if len(raw_df) > 120 else raw_df
    mapping = build_group_column_map(engineer, sample)
    try:
        from src.core.utils.atomic_io import atomic_write_json

        cache_path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_json(
            cache_path,
            {"feature_sig": sig, "generated_at": now_utc8().isoformat(), "map": mapping},
        )
    except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
        logger.warning(f"[组消融] 组→列映射缓存写入失败(不影响主链): {e}")
    return mapping


# ----------------------------------------------------------------------
# 2) 旋转选择本轮要测的组
# ----------------------------------------------------------------------
def select_groups_for_cycle(all_groups: list[str], run_index: int, per_run: int) -> list[str]:
    """按 run_index 轮转，保证多周期后覆盖全部组（解决单次预算不足）。"""
    if not all_groups or per_run <= 0:
        return []
    gs = sorted(all_groups)
    start = (int(run_index) * per_run) % len(gs)
    return [gs[(start + i) % len(gs)] for i in range(min(per_run, len(gs)))]


# ----------------------------------------------------------------------
# 3) 核心：消融影子实验
# ----------------------------------------------------------------------
def _predict_topk(predictor: Any, row: np.ndarray, top_k: int) -> dict[str, list[int]]:
    """用 stacking 分支逐位置取 Top-k（序列类模型不吃特征矩阵，不受消融影响）。"""
    out: dict[str, list[int]] = {}
    stacking = getattr(predictor, "stacking", None) or {}
    for pos in POSITIONS:
        m = stacking.get(pos)
        if m is None or not hasattr(m, "predict_proba_position"):
            continue
        try:
            p = np.asarray(m.predict_proba_position(pos, row), dtype=float).reshape(-1)
            if p.size != 10 or not np.all(np.isfinite(p)):
                continue
            out[pos] = list(np.argsort(-p)[:top_k].astype(int))
        except Exception:
            logger.warning('[silent-except] src/core/features/group_ablation.py:L195 in _predict_topk: Exception 异常被静默吞掉，已留痕', exc_info=True)
            continue
    return out


def _hit_rates(
    predictor: Any,
    X: np.ndarray,
    rows: list[int],
    actuals: np.ndarray,
    feature_order: list[str],
    top_k: int,
    col_index: dict[str, int],
) -> np.ndarray | None:
    """返回逐 (行, 位置) 的命中指示数组，长度 = len(rows)*5；失败返回 None。"""
    hits: list[float] = []
    for r in rows:
        topk = _predict_topk(predictor, X[r], top_k)
        if len(topk) != len(POSITIONS):
            return None
        for pi, pos in enumerate(POSITIONS):
            a = actuals[r, pi]
            hits.append(1.0 if (np.isfinite(a) and int(a) in topk[pos]) else 0.0)
    return np.asarray(hits, dtype=float)


def run_group_ablation(
    predictor: Any,
    df_features: Any,
    feature_cols: list[str],
    df_history: Any,
    group_cols: dict[str, list[str]],
    groups_to_test: list[str],
    top_k: int = DEFAULT_TOP_K,
    n_periods: int = DEFAULT_N_PERIODS,
    time_budget_s: float = DEFAULT_BUDGET_S,
) -> dict[str, Any]:
    """执行消融影子实验（调用方需已确保模型已训练）。

    df_features 与 df_history 行对齐；模型语义为 X[i] → y[i+1]，
    故可评估的行为 i ∈ [0, L-2]，标签取 df_history 的第 i+1 行。
    """
    t0 = time.time()
    res: dict[str, Any] = {
        "generated_at": now_utc8().isoformat(),
        "top_k": int(top_k),
        "measured_on": "stacking_only",
        "method_note": _METHOD_NOTE,
        "groups": {},
        "skipped": [],
    }

    L = min(len(df_features), len(df_history))
    if L < 20:
        res["error"] = f"样本过少(L={L})，跳过"
        return res

    # 可评估行：需要 i+1 存在 → i <= L-2
    last_i = L - 2
    n = int(max(0, min(n_periods, last_i + 1)))
    if n <= 0:
        res["error"] = "无可评估行"
        return res
    rows = list(range(last_i - n + 1, last_i + 1))

    # 特征矩阵（按训练列序）
    have = [c for c in feature_cols if c in df_features.columns]
    if len(have) < len(feature_cols) * 0.8:
        res["error"] = f"特征列缺失过多({len(have)}/{len(feature_cols)})，跳过"
        return res
    X = df_features[have].astype(float).values
    col_index = {c: i for i, c in enumerate(have)}

    # 标签：模型语义为 X[i] → y[i+1]，故 row i 的标签是【第 i+1 期】的逐位数字。
    # （此处曾错写成 actuals[r] 造成整体错位一期，基线命中率异常偏低即为表征）
    try:
        actuals_all = df_history[POSITIONS].astype(float).values
    except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
        res["error"] = f"读取真实号码失败: {e}"
        return res
    labels = np.full((len(df_features), len(POSITIONS)), np.nan)
    n_lbl = min(len(actuals_all) - 1, len(labels))
    if n_lbl > 0:
        labels[:n_lbl] = actuals_all[1 : n_lbl + 1]
    actuals = labels

    baseline = _hit_rates(predictor, X, rows, actuals, have, top_k, col_index)
    if baseline is None:
        res["error"] = "基线推理失败(stacking 不可用?)"
        return res
    res["baseline_top8"] = float(baseline.mean())
    res["n_periods"] = int(n)
    res["n_samples"] = int(baseline.size)

    # 消融基准值：取窗口之前的行（训练期）均值；不足则退化为窗口均值
    pre_start = max(0, rows[0] - max(200, n))
    pre_rows = slice(pre_start, rows[0]) if rows[0] > pre_start else slice(0, 1)

    for g in groups_to_test:
        if time.time() - t0 > time_budget_s:
            res["skipped"].append({"group": g, "reason": "时间预算耗尽"})
            continue
        cols = [c for c in (group_cols.get(g) or []) if c in col_index]
        if not cols:
            res["skipped"].append({"group": g, "reason": "该组无入选特征列"})
            continue

        Xa = X.copy()
        idxs = [col_index[c] for c in cols]
        means = X[pre_rows][:, idxs].mean(axis=0)
        means = np.where(np.isfinite(means), means, 0.0)
        Xa[:, idxs] = means

        abl = _hit_rates(predictor, Xa, rows, actuals, have, top_k, col_index)
        if abl is None:
            res["skipped"].append({"group": g, "reason": "消融推理失败"})
            continue

        d = baseline - abl  # 配对差：>0 表示该组有正向贡献
        nn = d.size
        delta = float(d.mean())
        if nn > 1:
            se = float(d.std(ddof=1) / np.sqrt(nn))
        else:
            se = 0.0
        res["groups"][g] = {
            "delta": round(delta, 6),
            "ci_low": round(delta - 1.96 * se, 6),
            "ci_high": round(delta + 1.96 * se, 6),
            "ablated_top8": round(float(abl.mean()), 6),
            "n_samples": int(nn),
            "n_cols": len(cols),
        }

    res["elapsed_s"] = round(time.time() - t0, 1)
    return res


# ----------------------------------------------------------------------
# 5) 【R3】逐特征消融（轮转 + 状态累积，正式门报告源）
# ----------------------------------------------------------------------
def _feature_ablation_enabled() -> bool:
    """kill switch：PL5_FEATURE_ABLATION=0 关闭（默认开，纯影子零阻断）。"""
    v = str(os.environ.get("PL5_FEATURE_ABLATION", "1")).strip().lower()
    return v not in ("0", "false", "off", "no")


def _load_feature_state() -> dict:
    try:
        if FEATURE_STATE_PATH.exists():
            return json.loads(FEATURE_STATE_PATH.read_text(encoding="utf-8"))
    except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
        logger.warning(f"[feature_ablation.py:_load_feature_state] 静默异常已留痕: {e!r}")
    return {"schema_version": 1, "run_index": 0, "features": {}, "runs": []}


def _save_feature_state(state: dict) -> None:
    try:
        from src.core.utils.atomic_io import atomic_write_json

        atomic_write_json(FEATURE_STATE_PATH, state)
    except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
        logger.warning(f"[逐特征消融] 状态写入失败(不影响主链): {e}")


def select_features_for_cycle(feature_cols: list[str], state: dict, per_run: int) -> list[str]:
    """轮转选择本轮要测的特征：未测优先，其次最久未测（保证多周期全覆盖）。"""
    measured = state.get("features", {})
    unmeasured = [c for c in feature_cols if c not in measured]
    stale = sorted(
        (c for c in feature_cols if c in measured),
        key=lambda c: str(measured[c].get("last_measured_cycle") or ""),
    )
    return (unmeasured + stale)[: max(0, per_run)]


def run_feature_ablation(
    predictor: Any,
    df_features: Any,
    feature_cols: list[str],
    df_history: Any,
    features_to_test: list[str],
    top_k: int = DEFAULT_TOP_K,
    n_periods: int = DEFAULT_N_PERIODS,
    time_budget_s: float = DEFAULT_FEATURE_BUDGET_S,
) -> dict[str, Any]:
    """逐特征消融影子实验：单列置为训练期均值，与基线做逐(期×位置)配对差。

    与 run_group_ablation 同构（基线一遍 + 逐目标掩码一遍），差别仅在掩码粒度
    为单列。方法学局限与组级相同（掩码≠重训；仅 stacking 分支；相关列分摊贡献
    ⇒ 单列 Δ≈0 不必然"无价值"，解读须结合组级结果与 R2 守门 verdict）。
    """
    t0 = time.time()
    res: dict[str, Any] = {
        "generated_at": now_utc8().isoformat(),
        "top_k": int(top_k),
        "measured_on": "stacking_only",
        "method_note": _METHOD_NOTE + " 单列掩码对相关列分摊贡献敏感，Δ≈0 须结合组级结果解读。",
        "features": {},
        "skipped": [],
        "baseline_top8": None,
        "n_periods": 0,
    }
    L = min(len(df_features), len(df_history))
    if L < 20:
        res["error"] = f"样本过少(L={L})，跳过"
        return res
    last_i = L - 2
    n = int(max(0, min(n_periods, last_i + 1)))
    if n <= 0:
        res["error"] = "无可评估行"
        return res
    rows = list(range(last_i - n + 1, last_i + 1))

    have = [c for c in feature_cols if c in df_features.columns]
    if len(have) < len(feature_cols) * 0.8:
        res["error"] = f"特征列缺失过多({len(have)}/{len(feature_cols)})，跳过"
        return res
    X = df_features[have].astype(float).values
    col_index = {c: i for i, c in enumerate(have)}

    try:
        actuals_all = df_history[POSITIONS].astype(float).values
    except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
        res["error"] = f"读取真实号码失败: {e}"
        return res
    labels = np.full((len(df_features), len(POSITIONS)), np.nan)
    n_lbl = min(len(actuals_all) - 1, len(labels))
    if n_lbl > 0:
        labels[:n_lbl] = actuals_all[1 : n_lbl + 1]

    baseline = _hit_rates(predictor, X, rows, labels, have, top_k, col_index)
    if baseline is None:
        res["error"] = "基线推理失败(stacking 不可用?)"
        return res
    res["baseline_top8"] = float(baseline.mean())
    res["n_periods"] = int(n)

    pre_start = max(0, rows[0] - max(200, n))
    pre_rows = slice(pre_start, rows[0]) if rows[0] > pre_start else slice(0, 1)

    for feat in features_to_test:
        if time.time() - t0 > time_budget_s:
            res["skipped"].append({"feature": feat, "reason": "时间预算耗尽"})
            continue
        if feat not in col_index:
            res["skipped"].append({"feature": feat, "reason": "不在特征矩阵"})
            continue
        Xa = X.copy()
        j = col_index[feat]
        m = X[pre_rows][:, j].mean()
        Xa[:, j] = m if np.isfinite(m) else 0.0
        abl = _hit_rates(predictor, Xa, rows, labels, have, top_k, col_index)
        if abl is None:
            res["skipped"].append({"feature": feat, "reason": "消融推理失败"})
            continue
        d = baseline - abl  # 配对差：>0 = 该列有正向贡献
        nn = d.size
        delta = float(d.mean())
        se = float(d.std(ddof=1) / np.sqrt(nn)) if nn > 1 else 0.0
        res["features"][feat] = {
            "delta": round(delta, 6),
            "ci_low": round(delta - 1.96 * se, 6),
            "ci_high": round(delta + 1.96 * se, 6),
            "n_samples": int(nn),
        }
    res["elapsed_s"] = round(time.time() - t0, 1)
    return res


def maybe_auto_mask_from_state(
    state: dict[str, Any], min_runs: int = DEFAULT_AUTO_MASK_MIN_RUNS
) -> list[str]:
    """【拍板项②·2026-10-05】invalid_feature_mask 自动置位（证据阈值门控，默认关）。

    客户已批准机制落地；但**证据未攒够前不产生任何置位**，AND 条件（全满足才写）：
      1) env PL5_FEATURE_ABLATION_AUTO_MASK 开启（默认 0=关）
      2) 列累计测量 n_runs >= min_runs（默认 3 轮独立日测量）
      3) 跨轮合并 delta 的 95%CI 上界 <= 0（最乐观估计也无正贡献——有害方向铁证；
         单轮 last CI 不作准，须近 10 次累积一致）
    写入复用 auto_feature_learner.INVALID_MASK_PATH（union 合并不覆盖他人条目）；
    消费端 engineer.extract_all_features 仍受 is_invalid_feature_active() 默认关
    控制 ⇒ 双开关：mask 写入与 mask 生效各自独立显式开启。
    返回本轮新置位列清单（供留痕/报告）。失败非阻断。
    """
    if not _auto_mask_enabled():
        return []
    try:
        from src.core.features.auto_feature_learner import (
            INVALID_MASK_PATH,
            PROTECTED_COLS,
            load_invalid_mask,
        )
        from src.core.utils.atomic_io import atomic_write_json

        feats = state.get("features") or {}
        hit: list[str] = []
        for feat, rec in feats.items():
            if feat in PROTECTED_COLS:
                continue
            dlist = [float(x) for x in (rec.get("deltas") or []) if np.isfinite(x)]
            if len(dlist) < min_runs:
                continue
            mean = float(np.mean(dlist))
            se = float(np.std(dlist, ddof=1) / np.sqrt(len(dlist))) if len(dlist) > 1 else 0.0
            if mean + 1.96 * se <= 0.0:
                hit.append(feat)
        if not hit:
            return []

        existing = load_invalid_mask() or {}
        already = set(existing.get("invalid_features", []))
        new_cols = sorted(set(hit) - already)
        if not new_cols:
            return []

        merged = list(existing.get("invalid_features", [])) + new_cols
        reason = dict(existing.get("reason") or {})
        reason["ablation_delta_ci_nonpositive"] = sorted(
            set(reason.get("ablation_delta_ci_nonpositive", [])) | set(new_cols)
        )
        payload = {
            "version": "1.0",
            "invalid_features": merged,
            "reason": reason,
            "n_invalid": len(merged),
            "created_at": now_utc8().isoformat(timespec="seconds"),
        }
        atomic_write_json(INVALID_MASK_PATH, payload)
        logger.warning(
            f"[自动置位] invalid_feature_mask 新增 {len(new_cols)} 列"
            f"(n_runs>={min_runs} 且跨轮合并 CI 上界<=0): {new_cols}"
        )
        return new_cols
    except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
        logger.warning(f"[自动置位] 执行失败(非阻断): {e}")
        return []


def run_and_persist_feature_level(
    predictor: Any,
    engineer: Any,
    df_features: Any,
    feature_cols: list[str],
    df_history: Any,
    cycle: str | None = None,
) -> dict[str, Any]:
    """【R3】训练后逐特征消融轮转入口：预算内测 K 列，结果累积进状态文件。

    纯影子（不写模型/不改契约）；invalid_feature_mask 自动置位机制在位但
    默认关（PL5_FEATURE_ABLATION_AUTO_MASK + 证据阈值，见 maybe_auto_mask_from_state）；
    异常自吞不阻断。报告由 scripts/feature_ablation_report.py 从状态文件生成。
    """
    empty: dict[str, Any] = {}
    if not _feature_ablation_enabled():
        logger.info("[逐特征消融] 已通过 PL5_FEATURE_ABLATION 关闭，跳过")
        return empty
    if not _memory_ok():
        return empty

    state = _load_feature_state()
    run_index = int(state.get("run_index", 0)) + 1
    cycle_name = cycle or now_utc8().strftime("%Y-%m-%d")

    try:
        # 组归属（用于报告解读）：复用带缓存的组→列映射（仅特征集变化时重算）
        try:
            gmap = get_group_column_map(engineer, df_history, feature_cols)
            col2group = {c: g for g, cols in gmap.items() for c in cols}
        except Exception:  # 边界统一捕获异常并记录（含异常对象）
            col2group = {}

        picked = select_features_for_cycle(list(feature_cols), state, DEFAULT_FEATURES_PER_RUN)
        if not picked:
            logger.info("[逐特征消融] 无可测特征，跳过")
            return empty

        res = run_feature_ablation(
            predictor=predictor,
            df_features=df_features,
            feature_cols=feature_cols,
            df_history=df_history,
            features_to_test=picked,
        )

        feats = state.setdefault("features", {})
        for feat, r in res.get("features", {}).items():
            prev = feats.get(feat, {"n_runs": 0, "deltas": []})
            deltas = list(prev.get("deltas", []))[-9:] + [r["delta"]]  # 保留近 10 次测量
            feats[feat] = {
                "delta_last": r["delta"],
                "delta_mean": round(float(np.mean(deltas)), 6),
                "ci_low_last": r["ci_low"],
                "ci_high_last": r["ci_high"],
                "n_runs": int(prev.get("n_runs", 0)) + 1,
                "deltas": deltas,
                "group": col2group.get(feat),
                "last_measured_cycle": cycle_name,
            }
        state["run_index"] = run_index
        state["last_run"] = {
            "cycle": cycle_name,
            "baseline_top8": res.get("baseline_top8"),
            "n_periods": res.get("n_periods"),
            "measured": sorted(res.get("features", {}).keys()),
            "skipped": res.get("skipped", []),
            "elapsed_s": res.get("elapsed_s"),
        }
        state.setdefault("runs", []).append(
            {"cycle": cycle_name, "n_measured": len(res.get("features", {}))}
        )
        state["runs"] = state["runs"][-50:]
        _save_feature_state(state)

        # 【拍板项②】自动置位（默认关；开关开启且证据阈值满足才写 mask）
        masked_now = maybe_auto_mask_from_state(state)
        if masked_now:
            state["auto_masked"] = sorted(
                set(state.get("auto_masked", [])) | set(masked_now)
            )
            _save_feature_state(state)

        logger.info(
            "[逐特征消融] run=%d 测量=%d/%d 跳过=%d 预算=%.0fs",
            run_index,
            len(res.get("features", {})),
            len(feature_cols),
            len(res.get("skipped", [])),
            DEFAULT_FEATURE_BUDGET_S,
        )
        return res
    except Exception as e:  # 纯影子：任何异常不阻断训练
        logger.warning(f"[逐特征消融] 影子度量失败(不阻断训练): {e}", exc_info=True)
        return empty


# ----------------------------------------------------------------------
# 4) 入口：护栏 + 落盘（组级轮转）
# ----------------------------------------------------------------------
def run_and_persist(
    predictor: Any,
    engineer: Any,
    df_features: Any,
    feature_cols: list[str],
    df_history: Any,
    cycle: str | None = None,
) -> dict[str, Any]:
    """训练完成后调用：轮转测量若干组，原子落盘。任何异常都不阻断调用方。"""
    empty: dict[str, Any] = {}
    if not _enabled():
        logger.info("[组消融] 已通过 PL5_FG_ABLATION 关闭，跳过")
        return empty
    if not _memory_ok():
        return empty

    try:
        from src.core.utils.atomic_io import atomic_write_json
    except Exception:  # 边界统一捕获全部异常（兜底）
        atomic_write_json = None

    # 读取上次轮转进度
    run_index = 0
    try:
        if OUTPUT_PATH.exists():
            prev = json.loads(OUTPUT_PATH.read_text(encoding="utf-8"))
            run_index = int(prev.get("run_index", 0)) + 1
    except Exception:  # 边界统一捕获全部异常（兜底）
        run_index = 0

    try:
        # 注意：必须用【原始历史 df】构建映射，不能用已抽特征的 df_features
        gmap = get_group_column_map(engineer, df_history, feature_cols)
        usable = {g: c for g, c in gmap.items() if any(x in set(feature_cols) for x in c)}
        if not usable:
            logger.warning("[组消融] 未能构建任何组→列映射，跳过")
            return empty

        picked = select_groups_for_cycle(list(usable.keys()), run_index, DEFAULT_PER_RUN)
        res = run_group_ablation(
            predictor=predictor,
            df_features=df_features,
            feature_cols=feature_cols,
            df_history=df_history,
            group_cols=usable,
            groups_to_test=picked,
        )
        res["cycle"] = cycle or now_utc8().strftime("%Y-%m-%d")
        res["run_index"] = run_index
        res["rotation_pending"] = [
            g for g in sorted(usable.keys()) if g not in res.get("groups", {})
        ]

        if atomic_write_json is not None:
            atomic_write_json(OUTPUT_PATH, res)
        else:  # pragma: no cover
            OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
            OUTPUT_PATH.write_text(
                json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8"
            )

        gb = res.get("groups", {})
        if gb:
            logger.info(
                "[组消融] 完成 基线=%.4f 本轮测量=%s",
                res.get("baseline_top8", float("nan")),
                ", ".join(f"{k}:Δ{v['delta']:+.4f}" for k, v in gb.items()),
            )
        else:
            logger.info("[组消融] 完成但无有效组结果: %s", res.get("error") or res.get("skipped"))
        return res
    except Exception as e:
        logger.warning(f"[组消融] 影子度量失败(不阻断训练): {e}", exc_info=True)
        return empty
