"""客户策略「和尾约束逐位候选」推理约束层（2027-01-01）。

与 ``sum_tail_strategy`` 的关系：后者负责和尾核心运算（``sum_tail``）与
strategy_adaptation 配置化特征接入/闭环回封（特征层）；本模块负责客户策略的
**推理约束层**：训练和尾分布模型、推理时用和尾分布对逐位候选做精确贝叶斯
边缘化重加权，并把「和尾预测 → 开奖命中」回封自学习台账
（``logs/experience_replay/counterfactual_ledger.jsonl``），供智能自学习归因
（不改生产权重）。核心和尾运算复用 ``sum_tail_strategy.sum_tail``，单一事实源。

核心运算（纯函数 + 薄 I/O）
--------------------------
1. 和尾：``sum_tail_of``（复用 ``sum_tail_strategy.sum_tail``）/ ``tail_series_from_df``；
2. 训练：``fit_model`` —— 经验边际 + 一阶转移（向均匀 0.1 收缩），时间切分
   样本外检验（NLL 对比均匀 log(10)），落盘 ``models/sum_tail/model.json``；
3. 推理：``predict_tail_probs`` → 下一期和尾分布；
4. 逐位候选约束：``reweight_positions`` —— 以
   ``P(d) ∝ ∏_pos q_pos(d_pos) · w((Σd) mod 10)`` 精确贝叶斯边缘化重加权每个
   位置的分布；w 为均匀 0.1 时该变换严格恒等（无技能 ⇒ 预测数值不变）；
5. 应用：``apply_to_prediction`` —— 沿用校准层（``calibration_layer``）的写回
   纪律：由落盘 ``fused_probs``（5 位取整）派生 ``top_k/probabilities``；无模型/
   无技能（除非 ``force_apply``）/关闭/异常一律 fail-open 原样返回；
6. 回封：``record_prediction_to_ledger`` → counterfactual_ledger 的
   ``kind=sum_tail_prediction``；对账由 ``record_sum_tail_outcome`` 回填
   ``kind=sum_tail_outcome``（top1/top3/top5 命中 + 实际和尾，同期幂等）。

门控（诚实纪律）
----------------
和尾在均匀数位下严格均匀（任一位均匀 ⇒ 五位和 mod 10 均匀，理论 NLL=log(10)）。
模型 OOS NLL 未优于均匀基线 ``edge_margin`` 时记 ``NO_SKILL`` 且不改变预测；
``config/sum_tail_constraint.json`` 的 ``force_apply=true`` 可按客户策略强制生效
（仍保留 applied 留痕）。自学习侧用 ``counterfactual_ledger.sum_tail_merit`` 复核。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Mapping, Sequence

import numpy as np

from src.core.adaptive.sum_tail_strategy import sum_tail as _core_sum_tail
from src.core.config import MODELS_DIR
from src.core.utils.atomic_io import atomic_write_json
from src.core.utils.logger import get_logger
from src.core.utils.time_utils import now_utc8

logger = get_logger(__name__)

POSITIONS: tuple[str, ...] = ("wan", "qian", "bai", "shi", "ge")
N_TAILS: int = 10
SCHEMA: str = "pl5.sum_tail_model/1.0"
UNIFORM_NLL: float = float(np.log(10.0))

SKILL_EDGE: str = "EDGE"
SKILL_NO_SKILL: str = "NO_SKILL"
SKILL_INSUFFICIENT: str = "INSUFFICIENT_DATA"

_ROOT: Path = Path(__file__).resolve().parents[3]
_CONFIG_PATH: Path = _ROOT / "config" / "sum_tail_constraint.json"
_MODEL_PATH: Path = Path(MODELS_DIR) / "sum_tail" / "model.json"
_CSV_PATH: Path = _ROOT / "data" / "processed" / "pl5_processed.csv"

_DEFAULT_CFG: dict[str, Any] = {
    "enabled": True,
    "apply_in_production": True,
    # 门控默认：只有模型 OOS 优于均匀基线才改变候选；false=纯门控，true=客户强制生效
    "force_apply": False,
    "shrink": 0.5,
    "min_periods": 200,
    "holdout_frac": 0.2,
    "min_holdout": 60,
    "edge_margin": 0.005,
}


# ──────────────────────────────────────────────────────────────── 核心运算


def sum_tail_of(digits: Sequence[int]) -> int:
    """和尾核心运算：多位数字之和的个位数（mod 10）；复用 sum_tail_strategy.sum_tail。"""
    return int(_core_sum_tail(digits))


def tail_series_from_df(df: Any) -> np.ndarray | None:
    """由含 wan/qian/bai/shi/ge 的 DataFrame 计算逐期和尾序列；缺列返回 None。"""
    raw_cols = getattr(df, "columns", None)
    if raw_cols is None:
        return None
    if not set(POSITIONS).issubset(set(raw_cols)):
        return None
    arr = np.column_stack([df[p].to_numpy(dtype="int64") for p in POSITIONS])
    return (arr.sum(axis=1) % N_TAILS).astype("int64")


def last_tail_from_df(df: Any) -> int | None:
    """取 DataFrame 末行开奖号码的和尾（推理侧「上一期和尾」）。"""
    series = tail_series_from_df(df)
    if series is None or len(series) == 0:
        return None
    return int(series[-1])


def _normalize(vec: Any, fallback: np.ndarray | None = None) -> np.ndarray:
    """把非负向量归一化为概率分布；全零/非法回退 fallback 或均匀分布。"""
    v = np.asarray(vec, dtype=float).ravel()[:N_TAILS]
    if v.size != N_TAILS:
        v = np.zeros(N_TAILS, dtype=float)
    v = np.where(np.isfinite(v) & (v > 0), v, 0.0)
    s = float(v.sum())
    if s > 0:
        return v / s
    if fallback is not None:
        f = np.asarray(fallback, dtype=float).ravel()[:N_TAILS]
        if f.size == N_TAILS:
            f = np.where(np.isfinite(f) & (f > 0), f, 0.0)
            fs = float(f.sum())
            if fs > 0:
                return f / fs
    return np.full(N_TAILS, 1.0 / N_TAILS, dtype=float)


def _fit_tables(tails: np.ndarray, shrink: float) -> tuple[np.ndarray, np.ndarray]:
    """拟合和尾边际与一阶转移（向均匀 0.1 收缩）。"""
    arr = np.asarray(tails, dtype=int).ravel()
    n = int(arr.size)
    lam = float(min(max(shrink, 0.0), 1.0))
    counts = np.bincount(arr, minlength=N_TAILS).astype(float) if n else np.zeros(N_TAILS)
    marginal = _normalize((1.0 - lam) * (counts / max(n, 1)) + lam * (1.0 / N_TAILS))
    trans_counts = np.zeros((N_TAILS, N_TAILS), dtype=float)
    if n >= 2:
        np.add.at(trans_counts, (arr[:-1], arr[1:]), 1.0)
    prior = max(lam, 0.0) * float(N_TAILS)
    trans = np.zeros_like(trans_counts)
    for a in range(N_TAILS):
        trans[a] = _normalize(trans_counts[a] + prior * marginal)
    return marginal, trans


def _oos_eval(
    tails: np.ndarray, *, shrink: float, holdout_frac: float, min_holdout: int
) -> dict[str, Any]:
    """时间切分样本外检验：用训练段拟合的转移分布预测留出段的和尾。"""
    empty: dict[str, Any] = {
        "n": 0,
        "nll_model": None,
        "nll_uniform": round(UNIFORM_NLL, 6),
        "delta_nll": None,
        "top1_hit": None,
        "top3_hit": None,
        "top5_hit": None,
    }
    arr = np.asarray(tails, dtype=int).ravel()
    n = int(arr.size)
    holdout = max(int(min_holdout), int(round(float(holdout_frac) * n)))
    holdout = min(holdout, max(1, n - 50))
    if holdout <= 1 or n - holdout < 20:
        return empty
    train = arr[: n - holdout]
    _, trans = _fit_tables(train, shrink)
    prev = arr[n - holdout - 1 : n - 1]
    cur = arr[n - holdout :]
    probs = np.clip(trans[prev, cur], 1e-12, 1.0)
    nll = float(-np.mean(np.log(probs)))
    order = np.argsort(-trans[prev], axis=1, kind="stable")
    hits = {}
    for k in (1, 3, 5):
        hit = np.any(order[:, :k] == cur[:, None], axis=1)
        hits[f"top{k}_hit"] = round(float(hit.mean()), 4)
    return {
        "n": int(cur.size),
        "nll_model": round(nll, 6),
        "nll_uniform": round(UNIFORM_NLL, 6),
        "delta_nll": round(nll - UNIFORM_NLL, 6),
        "top1_hit": hits["top1_hit"],
        "top3_hit": hits["top3_hit"],
        "top5_hit": hits["top5_hit"],
    }


def fit_model(
    tails: Sequence[int] | np.ndarray,
    *,
    shrink: float = 0.5,
    min_periods: int = 200,
    holdout_frac: float = 0.2,
    min_holdout: int = 60,
    edge_margin: float = 0.005,
) -> dict[str, Any]:
    """训练和尾模型（经验边际 + 一阶转移 + 时间切分 OOS 门）。

    Returns:
        模型字典（``schema/trained_at/n_periods/last_tail/shrink/marginal/
        transition/skill/edge_detected/oos``）。样本不足记 ``INSUFFICIENT_DATA``。
    """
    arr = np.asarray(list(tails), dtype=int).ravel()
    arr = arr[(arr >= 0) & (arr < N_TAILS)]
    n = int(arr.size)
    model: dict[str, Any] = {
        "schema": SCHEMA,
        "trained_at": now_utc8().isoformat(timespec="seconds"),
        "n_periods": n,
        "last_period": None,
        "last_tail": int(arr[-1]) if n else None,
        "shrink": float(shrink),
        "marginal": [round(1.0 / N_TAILS, 8)] * N_TAILS,
        "transition": [[round(1.0 / N_TAILS, 8)] * N_TAILS for _ in range(N_TAILS)],
        "skill": SKILL_INSUFFICIENT,
        "edge_detected": False,
        "oos": _oos_eval(
            arr, shrink=shrink, holdout_frac=holdout_frac, min_holdout=min_holdout
        ),
    }
    if n < max(int(min_periods), 20):
        model["oos"] = {
            "n": 0,
            "nll_model": None,
            "nll_uniform": round(UNIFORM_NLL, 6),
            "delta_nll": None,
            "top1_hit": None,
            "top3_hit": None,
            "top5_hit": None,
        }
        return model
    marginal, trans = _fit_tables(arr, shrink)
    model["marginal"] = [round(float(v), 8) for v in marginal]
    model["transition"] = [[round(float(v), 8) for v in row] for row in trans]
    oos = _oos_eval(arr, shrink=shrink, holdout_frac=holdout_frac, min_holdout=min_holdout)
    model["oos"] = oos
    delta = oos.get("delta_nll")
    edge = bool(delta is not None and float(delta) < -abs(float(edge_margin)))
    model["edge_detected"] = edge
    model["skill"] = SKILL_EDGE if edge else SKILL_NO_SKILL
    return model


def predict_tail_probs(model: Mapping[str, Any] | None, last_tail: int | None = None) -> list[float]:
    """推理：由模型给出下一期和尾分布（0-9，10 维，和为 1）。

    优先用「上一期和尾 → 一阶转移行」；无合法 last_tail 时回退边际分布；
    无模型/畸形模型回退均匀 0.1（恒等约束）。
    """
    if not isinstance(model, Mapping):
        return [1.0 / N_TAILS] * N_TAILS
    tail = last_tail
    if not isinstance(tail, (int, np.integer)) or not (0 <= int(tail) < N_TAILS):
        tail = model.get("last_tail")
    trans = model.get("transition")
    if (
        isinstance(tail, (int, np.integer))
        and 0 <= int(tail) < N_TAILS
        and isinstance(trans, (list, tuple))
        and len(trans) == N_TAILS
    ):
        row = trans[int(tail)]
        if isinstance(row, (list, tuple)) and len(row) == N_TAILS:
            return [float(v) for v in _normalize(row)]
    marginal = model.get("marginal")
    if isinstance(marginal, (list, tuple)) and len(marginal) == N_TAILS:
        return [float(v) for v in _normalize(marginal)]
    return [1.0 / N_TAILS] * N_TAILS


def _circular_conv(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """模 10 循环卷积：out[k] = Pr(A + B ≡ k (mod 10))。"""
    out = np.zeros(N_TAILS, dtype=float)
    for i in range(N_TAILS):
        if a[i] == 0.0:
            continue
        out += a[i] * np.roll(b, i)
    return out


def reweight_positions(
    fused_by_pos: Mapping[str, Sequence[float]], tail_probs: Sequence[float]
) -> dict[str, list[float]]:
    """和尾约束核心运算：按和尾分布对逐位候选分布做精确贝叶斯边缘化重加权。

    联合分布 ``P(d1..d5) ∝ ∏_pos q_pos(d_pos) · w((Σd) mod 10)``，对位置 j 精确
    边缘化：``m_j(v) ∝ q_j(v) · Σ_t w(t) · conv_{k≠j}((t - v) mod 10)``。
    w 为均匀 0.1 时该变换严格恒等（返回各位置归一化原分布）。纯函数，无副作用。
    """
    probs: dict[str, np.ndarray] = {}
    for pos in POSITIONS:
        row = fused_by_pos.get(pos)
        if row is None or len(list(row)) != N_TAILS:
            raise ValueError(f"{pos} 的 fused_probs 必须是 10 维分布")
        probs[pos] = _normalize(list(row))
    w = _normalize(list(tail_probs))
    if np.allclose(w, 1.0 / N_TAILS, atol=1e-12):
        return {pos: [float(v) for v in probs[pos]] for pos in POSITIONS}
    out: dict[str, list[float]] = {}
    for j, pos in enumerate(POSITIONS):
        conv = np.zeros(N_TAILS, dtype=float)
        conv[0] = 1.0
        for k, other in enumerate(POSITIONS):
            if k == j:
                continue
            conv = _circular_conv(conv, probs[other])
        factor = np.zeros(N_TAILS, dtype=float)
        for v in range(N_TAILS):
            s = 0.0
            for t in range(N_TAILS):
                s += w[t] * conv[(t - v) % N_TAILS]
            factor[v] = s
        m = probs[pos] * factor
        out[pos] = [float(v) for v in _normalize(m, fallback=probs[pos])]
    return out


# ──────────────────────────────────────────────────────────────── 配置/持久化


def load_config(path: Path | str | None = None) -> dict[str, Any]:
    """读取和尾策略配置（缺失/损坏回退安全默认；fail-open）。"""
    cfg = dict(_DEFAULT_CFG)
    p = Path(path) if path else _CONFIG_PATH
    if not p.exists():
        return cfg
    try:
        data = json.loads(p.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, UnicodeDecodeError) as e:
        logger.warning("[和尾约束] 配置读取失败，使用默认: %s", e)
        return cfg
    if isinstance(data, dict):
        cfg.update(data)
    return cfg


def model_path(models_dir: Path | str | None = None) -> Path:
    if models_dir is not None:
        return Path(models_dir) / "sum_tail" / "model.json"
    return _MODEL_PATH


def save_model(model: Mapping[str, Any], models_dir: Path | str | None = None) -> Path:
    """原子落盘和尾模型到 models/sum_tail/model.json。"""
    p = model_path(models_dir)
    p.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_json(p, dict(model), indent=2)
    return p


def load_model(models_dir: Path | str | None = None) -> dict[str, Any] | None:
    """读取和尾模型；缺失/损坏返回 None（调用方按无模型 fail-open）。"""
    p = model_path(models_dir)
    if not p.exists():
        return None
    try:
        data = json.loads(p.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, UnicodeDecodeError) as e:
        logger.warning("[和尾模型] 读取失败(按无模型处理): %s", e)
        return None
    return data if isinstance(data, dict) else None


def fit_and_save_from_df(
    df: Any,
    *,
    save: bool = True,
    models_dir: Path | str | None = None,
    config: Mapping[str, Any] | None = None,
) -> dict[str, Any] | None:
    """训练入口（训练任务/日循环调用）：由开奖数据拟合并落盘和尾模型。"""
    if df is None:
        return None
    tails = tail_series_from_df(df)
    if tails is None or tails.size == 0:
        logger.warning("[和尾模型] 数据缺少数字列或为空，跳过训练")
        return None
    cfg = dict(_DEFAULT_CFG)
    cfg.update(config if config is not None else load_config())
    model = fit_model(
        tails,
        shrink=float(cfg.get("shrink", 0.5)),
        min_periods=int(cfg.get("min_periods", 200)),
        holdout_frac=float(cfg.get("holdout_frac", 0.2)),
        min_holdout=int(cfg.get("min_holdout", 60)),
        edge_margin=float(cfg.get("edge_margin", 0.005)),
    )
    raw_cols = getattr(df, "columns", None)
    if raw_cols is not None and "period" in set(raw_cols):
        try:
            model["last_period"] = str(df["period"].iloc[-1])
        except (IndexError, KeyError, TypeError):
            pass
    if save:
        try:
            save_model(model, models_dir)
        except OSError as e:
            logger.warning("[和尾模型] 落盘失败(不影响主链): %s", e)
    return model


def fit_and_save_from_csv(
    csv_path: Path | str | None = None, **kwargs: Any
) -> dict[str, Any] | None:
    """训练入口（CSV 路径版）：读 processed CSV 拟合和尾模型并落盘。"""
    p = Path(csv_path) if csv_path else _CSV_PATH
    if not p.exists():
        logger.warning("[和尾模型] 数据文件不存在: %s", p)
        return None
    try:
        import pandas as pd

        df = pd.read_csv(p)
    except (OSError, ValueError, ImportError) as e:
        logger.warning("[和尾模型] 读取数据失败: %s", e)
        return None
    return fit_and_save_from_df(df, **kwargs)


def _last_tail_from_csv() -> int | None:
    """读取 processed CSV 末行开奖号码的和尾（推理侧兜底取上一期和尾）。"""
    if not _CSV_PATH.exists():
        return None
    try:
        import pandas as pd

        df = pd.read_csv(_CSV_PATH, usecols=list(POSITIONS))
    except (OSError, ValueError, ImportError, KeyError):
        return None
    return last_tail_from_df(df)


# ──────────────────────────────────────────────────────────────── 推理应用


def apply_to_prediction(
    prediction: Mapping[str, Any],
    *,
    period: Any = None,
    last_tail: int | None = None,
    config: Mapping[str, Any] | None = None,
    models_dir: Path | str | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """推理侧应用和尾约束（fail-open：关闭/无模型/无技能/异常原样返回）。

    无技能且未 ``force_apply`` 时：不改变任何预测数值，但每位置仍写
    ``sum_tail_constraint`` 留痕（applied=False/reason=no_skill），供
    自学习台账归因。生效时按校准层同款纪律更新 fused_probs/top_k/probabilities。
    """
    cfg = dict(_DEFAULT_CFG)
    cfg.update(config if config is not None else load_config())
    base_meta: dict[str, Any] = {
        "applied": False,
        "reason": "not_called",
        "skill": None,
        "edge_detected": False,
        "force_apply": bool(cfg.get("force_apply", False)),
        "tail_probs": None,
        "tail_top1": None,
        "tail_top3": [],
        "tail_top5": [],
        "period": None if period is None else str(period),
        "model_trained_at": None,
    }
    if not cfg.get("enabled", True) or not cfg.get("apply_in_production", True):
        return dict(prediction), {**base_meta, "reason": "disabled"}
    model = load_model(models_dir)
    if not isinstance(model, Mapping):
        return dict(prediction), {**base_meta, "reason": "no_model"}
    if last_tail is None:
        try:
            last_tail = _last_tail_from_csv()
        except (OSError, ValueError, KeyError, TypeError, ImportError):
            last_tail = None
    if last_tail is None:
        last_tail = model.get("last_tail")
    tail_probs = predict_tail_probs(model, last_tail)
    order = sorted(range(N_TAILS), key=lambda i: (-tail_probs[i], i))
    edge = bool(model.get("edge_detected"))
    skill = model.get("skill")
    meta: dict[str, Any] = {
        **base_meta,
        "skill": skill,
        "edge_detected": edge,
        "tail_probs": [round(float(v), 6) for v in tail_probs],
        "tail_top1": int(order[0]),
        "tail_top3": [int(i) for i in order[:3]],
        "tail_top5": [int(i) for i in order[:5]],
        "model_trained_at": model.get("trained_at"),
        "last_tail": None if last_tail is None else int(last_tail),
    }
    per_pos = {
        "applied": False,
        "reason": "no_skill",
        "skill": skill,
        "tail_top1": meta["tail_top1"],
        "tail_top3": meta["tail_top3"],
        "tail_top5": meta["tail_top5"],
        "period": meta["period"],
        "model_trained_at": meta["model_trained_at"],
    }
    should_apply = bool(edge or cfg.get("force_apply", False))
    if not should_apply:
        out = {k: (dict(v) if isinstance(v, dict) else v) for k, v in prediction.items()}
        for pos in POSITIONS:
            if pos in out and isinstance(out[pos], dict):
                out[pos]["sum_tail_constraint"] = dict(per_pos)
        return out, {**meta, "applied": False, "reason": "no_skill"}

    fused: dict[str, list[float]] = {}
    for pos in POSITIONS:
        node = prediction.get(pos)
        fp = node.get("fused_probs") if isinstance(node, Mapping) else None
        if not isinstance(fp, (list, tuple)) or len(fp) != N_TAILS:
            return dict(prediction), {
                **meta,
                "applied": False,
                "reason": "missing_fused_probs",
            }
        fused[pos] = [float(v) for v in fp]
    try:
        new_fused = reweight_positions(fused, tail_probs)
    except (ValueError, TypeError, KeyError) as e:
        return dict(prediction), {**meta, "applied": False, "reason": f"error:{e}"}

    out = {k: (dict(v) if isinstance(v, dict) else v) for k, v in prediction.items()}
    changed = 0
    for pos in POSITIONS:
        if pos not in out or not isinstance(out[pos], dict):
            continue
        row_r = [round(float(v), 5) for v in new_fused[pos]]
        top8 = sorted(range(N_TAILS), key=lambda i: (-row_r[i], i))[:8]
        before = list(out[pos].get("top_k") or [])
        out[pos]["fused_probs"] = row_r
        out[pos]["top_k"] = top8
        out[pos]["probabilities"] = [round(row_r[i], 4) for i in top8]
        out[pos]["sum_tail_constraint"] = {**per_pos, "applied": True, "reason": "ok"}
        if before != top8:
            changed += 1
    logger.info(
        "[和尾约束] 已应用 period=%s skill=%s 变更位置=%d", period, skill, changed
    )
    return out, {**meta, "applied": True, "reason": "ok", "positions_changed": changed}


# ──────────────────────────────────────────────────────────────── 回封自学习台账


def record_prediction_to_ledger(target_period: Any, meta: Mapping[str, Any] | None) -> bool:
    """把和尾预测回封到自学习台账（counterfactual_ledger，append-only、同期幂等）。"""
    try:
        from src.core.learning.counterfactual_ledger import record_sum_tail_prediction

        if not isinstance(meta, Mapping):
            return False
        probs = meta.get("tail_probs")
        if not isinstance(probs, (list, tuple)) or len(probs) != N_TAILS:
            return False
        return record_sum_tail_prediction(
            target_period=target_period,
            tail_probs=[float(v) for v in probs],
            applied=bool(meta.get("applied")),
            skill=meta.get("skill"),
            extra={
                "reason": meta.get("reason"),
                "edge_detected": bool(meta.get("edge_detected")),
                "model_trained_at": meta.get("model_trained_at"),
            },
        )
    except (ImportError, ValueError, TypeError, KeyError, OSError):
        return False
