# -*- coding: utf-8 -*-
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
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

logger = logging.getLogger(__name__)

try:  # 项目内绝对路径（避免 cwd 依赖）
    from src.core.config import LOGS_DIR as _LOGS_DIR
except Exception:  # pragma: no cover
    _LOGS_DIR = Path(__file__).resolve().parents[3] / "logs"

OUTPUT_PATH = Path(_LOGS_DIR) / "feature_group_ablation.json"
POSITIONS = ["wan", "qian", "bai", "shi", "ge"]

DEFAULT_TOP_K = int(os.environ.get("PL5_FG_ABLATION_TOP_K", "8"))
DEFAULT_N_PERIODS = int(os.environ.get("PL5_FG_ABLATION_N_PERIODS", "60"))
DEFAULT_PER_RUN = int(os.environ.get("PL5_FG_ABLATION_GROUPS_PER_RUN", "3"))
DEFAULT_BUDGET_S = float(os.environ.get("PL5_FG_ABLATION_BUDGET_S", "600"))
MEM_GATE_PCT = float(os.environ.get("PL5_FG_ABLATION_MEM_GATE", "85"))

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
    except Exception as e:
        logger.warning(f"[group_ablation.py:L85] 静默异常已留痕: {e!r}")
    return True


# ----------------------------------------------------------------------
# 1) 特征组 → 列 映射
# ----------------------------------------------------------------------
def build_group_column_map(
    engineer: Any,
    sample_df: Any,
    exclude: Optional[List[str]] = None,
) -> Dict[str, List[str]]:
    """逐组计算一次，取「该组新增的列」作为组→列映射。

    为什么不用 FeatureScaler._get_group：生产实例化 FeatureScaler 时未传
    group_mapping（engineer.py:898），_get_group 恒返回 "_default"，映射实为空。

    注意：逐组重算会真实执行各组的计算逻辑（含 deep_learning 的 LSTM 训练），
    开销大 ⇒ 调用方应使用带缓存的 get_group_column_map()，仅在特征集变化时重算。
    """
    mapping: Dict[str, List[str]] = {}
    exclude = set(
        exclude
        if exclude is not None
        else [g for g in str(os.environ.get("PL5_FG_ABLATION_EXCLUDE", "deep_learning")).split(",") if g]
    )
    try:
        groups = list(engineer.config.get_enabled_features() or [])
    except Exception:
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
        except Exception as e:  # 单组失败不影响其他组
            logger.debug(f"[组消融] 组 {gname} 列映射构建失败(跳过): {e}")
    return mapping


def get_group_column_map(
    engineer: Any,
    raw_df: Any,
    feature_cols: List[str],
) -> Dict[str, List[str]]:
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
    except Exception as e:
        logger.warning(f"[group_ablation.py:L150] 静默异常已留痕: {e!r}")

    sample = raw_df.tail(120) if len(raw_df) > 120 else raw_df
    mapping = build_group_column_map(engineer, sample)
    try:
        from src.core.utils.atomic_io import atomic_write_json

        cache_path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_json(
            cache_path,
            {"feature_sig": sig, "generated_at": datetime.now().isoformat(), "map": mapping},
        )
    except Exception as e:
        logger.warning(f"[组消融] 组→列映射缓存写入失败(不影响主链): {e}")
    return mapping


# ----------------------------------------------------------------------
# 2) 旋转选择本轮要测的组
# ----------------------------------------------------------------------
def select_groups_for_cycle(all_groups: List[str], run_index: int, per_run: int) -> List[str]:
    """按 run_index 轮转，保证多周期后覆盖全部组（解决单次预算不足）。"""
    if not all_groups or per_run <= 0:
        return []
    gs = sorted(all_groups)
    start = (int(run_index) * per_run) % len(gs)
    return [gs[(start + i) % len(gs)] for i in range(min(per_run, len(gs)))]


# ----------------------------------------------------------------------
# 3) 核心：消融影子实验
# ----------------------------------------------------------------------
def _predict_topk(predictor: Any, row: np.ndarray, top_k: int) -> Dict[str, List[int]]:
    """用 stacking 分支逐位置取 Top-k（序列类模型不吃特征矩阵，不受消融影响）。"""
    out: Dict[str, List[int]] = {}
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
    rows: List[int],
    actuals: np.ndarray,
    feature_order: List[str],
    top_k: int,
    col_index: Dict[str, int],
) -> Optional[np.ndarray]:
    """返回逐 (行, 位置) 的命中指示数组，长度 = len(rows)*5；失败返回 None。"""
    hits: List[float] = []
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
    feature_cols: List[str],
    df_history: Any,
    group_cols: Dict[str, List[str]],
    groups_to_test: List[str],
    top_k: int = DEFAULT_TOP_K,
    n_periods: int = DEFAULT_N_PERIODS,
    time_budget_s: float = DEFAULT_BUDGET_S,
) -> Dict[str, Any]:
    """执行消融影子实验（调用方需已确保模型已训练）。

    df_features 与 df_history 行对齐；模型语义为 X[i] → y[i+1]，
    故可评估的行为 i ∈ [0, L-2]，标签取 df_history 的第 i+1 行。
    """
    t0 = time.time()
    res: Dict[str, Any] = {
        "generated_at": datetime.now().isoformat(),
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
    except Exception as e:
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
# 4) 入口：护栏 + 落盘
# ----------------------------------------------------------------------
def run_and_persist(
    predictor: Any,
    engineer: Any,
    df_features: Any,
    feature_cols: List[str],
    df_history: Any,
    cycle: Optional[str] = None,
) -> Dict[str, Any]:
    """训练完成后调用：轮转测量若干组，原子落盘。任何异常都不阻断调用方。"""
    empty: Dict[str, Any] = {}
    if not _enabled():
        logger.info("[组消融] 已通过 PL5_FG_ABLATION 关闭，跳过")
        return empty
    if not _memory_ok():
        return empty

    try:
        from src.core.utils.atomic_io import atomic_write_json
    except Exception:
        atomic_write_json = None

    # 读取上次轮转进度
    run_index = 0
    try:
        if OUTPUT_PATH.exists():
            prev = json.loads(OUTPUT_PATH.read_text(encoding="utf-8"))
            run_index = int(prev.get("run_index", 0)) + 1
    except Exception:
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
        res["cycle"] = cycle or datetime.now().strftime("%Y-%m-%d")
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