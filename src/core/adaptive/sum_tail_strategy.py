"""和尾（和值 mod 10）核心运算 + 策略化接入 + 闭环回封（2027-01-01）。

客户策略：复用**现有** strategy 配置体系（``config/model_config.yaml`` 的
``strategy_adaptation.sum_tail`` 子块）决定和尾是否接入训练/推理、用哪些滚动窗。
环境变量 ``PL5_SUM_TAIL=0/1`` 可强制开关（便于演练/回滚）。

三件事
------
1. **核心运算**：和尾 = 五位数之和 mod 10；并给出奇偶指示。纯函数、无副作用。
2. **接入训练/推理**：``integrate(df, cols)`` 在策略 enabled 时于特征帧追加
   ``agg_sum_tail`` / ``agg_sum_tail_odd`` 及滚动均值，并把新增列并入 ``cols``；
   disabled 时**原样返回**（列集与数值零变化，保证默认行为不变）。
3. **闭环回封**：``feedback()`` 把一次回封同时写入——
   * 特征门控状态 ``models/pl5_morphology_features_oos_state.json``（``sum_tail`` 段）；
   * 自学习台账 ``counterfactual_ledger.record_decision``（可注入路径便于测试）；
   * ``StrategyAdaptor`` 的表现序列（策略名 ``sum_tail``，参与后续选择/融合）。

设计约束：滚动均值 ``min_periods=window``，行 i 只用 ≤i 信息，严格因果无泄漏；
所有落盘走 tmp + ``os.replace`` 原子写；任何 IO/依赖异常降级为告警，不抛给调用方。
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Mapping, Sequence

import pandas as pd

from src.core.utils.logger import get_logger

logger = get_logger(__name__)

POSITIONS: tuple[str, ...] = ("wan", "qian", "bai", "shi", "ge")
DEFAULT_WINDOWS: tuple[int, ...] = (30, 150, 500)
STRATEGY_NAME = "sum_tail"
STRATEGY_SECTION = "strategy_adaptation"
ENV_FORCE = "PL5_SUM_TAIL"

_REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_GATE_STATE = _REPO_ROOT / "models" / "pl5_morphology_features_oos_state.json"


# ── 1. 核心运算 ─────────────────────────────────────────────────────
def sum_tail(digits: Sequence[int]) -> int:
    """和尾 = 各位数字和 mod 10（和值 0–45 → 尾 0–9）。"""
    return int(sum(int(d) for d in digits)) % 10


def sum_tail_odd(tail: int) -> int:
    """和尾奇偶：1=奇，0=偶。"""
    return int(int(tail) % 2)


def sum_tail_series(df: pd.DataFrame) -> pd.Series:
    """按行（wan..ge 五列）计算和尾序列；缺少数字列时抛 ``KeyError``。"""
    missing = [p for p in POSITIONS if p not in df.columns]
    if missing:
        raise KeyError(f"缺少数字列: {missing}")
    sums = df[list(POSITIONS)].apply(pd.to_numeric, errors="coerce").sum(axis=1)
    return (sums.astype("int64") % 10).rename("agg_sum_tail")


# ── 2. 策略配置（复用现有 strategy_adaptation 体系）──────────────────
def default_strategy() -> dict[str, Any]:
    return {"enabled": False, "min_periods": 60, "windows": list(DEFAULT_WINDOWS)}


def load_strategy(strategy: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """读取和尾策略：入参覆盖 > ``strategy_adaptation.sum_tail`` 配置 > 默认。

    默认 ``enabled=False``（沿用「默认关闭、过门才启用」的既有纪律），
    环境变量 ``PL5_SUM_TAIL`` 为最高优先级强制开关。
    """
    if strategy is not None:
        merged = {**default_strategy(), **dict(strategy)}
    else:
        merged = default_strategy()
        try:
            from src.core.config import get_model_config

            section = get_model_config().get_dict(STRATEGY_SECTION, {}) or {}
            sub = section.get("sum_tail", {}) if isinstance(section, dict) else {}
            if isinstance(sub, dict):
                merged.update(sub)
        except (ImportError, OSError, ValueError, TypeError, AttributeError) as exc:
            logger.warning("[sum_tail] 读取策略配置失败，用默认(关闭): %r", exc)

    env = os.environ.get(ENV_FORCE, "").strip().lower()
    if env in ("0", "false", "no", "off"):
        merged["enabled"] = False
    elif env in ("1", "true", "yes", "on"):
        merged["enabled"] = True

    windows: list[int] = []
    for w in merged.get("windows") or list(DEFAULT_WINDOWS):
        try:
            w_i = int(w)
        except (TypeError, ValueError):
            continue
        if w_i > 0:
            windows.append(w_i)
    merged["windows"] = windows or list(DEFAULT_WINDOWS)
    merged["enabled"] = bool(merged.get("enabled", False))
    return merged


def is_enabled(strategy: Mapping[str, Any] | None = None) -> bool:
    return bool(load_strategy(strategy).get("enabled"))


def feature_columns(strategy: Mapping[str, Any] | None = None) -> list[str]:
    """策略启用时接入的特征列名（按 windows 生成滚动列）。"""
    cfg = load_strategy(strategy)
    cols = ["agg_sum_tail", "agg_sum_tail_odd"]
    for w in cfg["windows"]:
        cols.append(f"agg_sum_tail_r{int(w)}")
    return cols


# ── 3. 接入训练/推理 ────────────────────────────────────────────────
def sum_tail_features(
    df: pd.DataFrame, *, strategy: Mapping[str, Any] | None = None
) -> pd.DataFrame:
    """策略启用时追加和尾列；关闭时返回等值副本（列集与数值均不变）。"""
    cfg = load_strategy(strategy)
    out = df.copy()
    if not cfg["enabled"]:
        return out
    tail = sum_tail_series(df).to_numpy(dtype="float64")
    out["agg_sum_tail"] = tail
    out["agg_sum_tail_odd"] = (tail.astype("int64") % 2).astype("float64")
    base = pd.Series(tail)
    for w in cfg["windows"]:
        w_i = int(w)
        out[f"agg_sum_tail_r{w_i}"] = base.rolling(w_i, min_periods=w_i).mean().to_numpy()
    return out


def integrate(
    df: pd.DataFrame,
    cols: Sequence[str],
    *,
    strategy: Mapping[str, Any] | None = None,
) -> tuple[pd.DataFrame, list[str], dict[str, Any]]:
    """训练/推理统一接缝：返回 ``(df, cols, meta)``。

    disabled ⇒ 原样（``cols`` 不变、不加列）；enabled ⇒ 追加和尾列并并入 ``cols``。
    meta 记录是否生效/新增列，供运行清单留痕。
    """
    cfg = load_strategy(strategy)
    cols_out = list(cols)
    if not cfg["enabled"]:
        return df, cols_out, {"enabled": False, "added": []}
    before = set(df.columns)
    out = sum_tail_features(df, strategy=cfg)
    added = [c for c in feature_columns(cfg) if c in out.columns and c not in before]
    for c in added:
        if c not in cols_out:
            cols_out.append(c)
    return out, cols_out, {"enabled": True, "added": added, "windows": cfg["windows"]}


# ── 4. 闭环回封 ─────────────────────────────────────────────────────
def _now_iso() -> str:
    from src.core.utils.time_utils import now_utc8

    return now_utc8().isoformat()


def _atomic_write_json(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    os.replace(str(tmp), str(path))


def feedback(
    summary: Mapping[str, Any],
    *,
    score: float | None = None,
    strategy: Mapping[str, Any] | None = None,
    gate_state_path: Path | str | None = None,
    ledger_path: Path | str | None = None,
    adaptor: Any = None,
    cycle: str | None = None,
    target_period: int | None = None,
) -> dict[str, Any]:
    """把一次和尾评估回封到门控状态 + 自学习台账 + 策略自适应器。

    summary 期望含 ``gates`` / ``metrics`` / ``adopted``(或 ``edge_detected``) /
    ``reason``。返回各落点信息，便于运行清单取证。
    """
    cfg = load_strategy(strategy)
    gates = dict(summary.get("gates") or {})
    adopted = bool(summary.get("adopted", summary.get("edge_detected", False)))
    record = {
        "schema": "sum_tail_feedback.v1",
        "strategy": STRATEGY_NAME,
        "enabled": bool(cfg["enabled"]),
        "gates": gates,
        "metrics": dict(summary.get("metrics") or {}),
        "score": None if score is None else round(float(score), 6),
        "adopted": adopted,
        "reason": str(summary.get("reason", ""))[:200],
        "updated_at": _now_iso(),
    }

    result: dict[str, Any] = {"record": record, "gate_state": None, "ledger": None, "adaptor": None}

    # (1) 特征门控状态文件（sum_tail 段合并，不覆盖其它组的既有内容）
    gsp = Path(gate_state_path) if gate_state_path is not None else DEFAULT_GATE_STATE
    merged: dict[str, Any] = {}
    try:
        if gsp.exists():
            loaded = json.loads(gsp.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                merged = loaded
    except (OSError, ValueError, UnicodeDecodeError) as exc:
        logger.warning("[sum_tail] 门控状态读取失败，重建: %r", exc)
    merged[STRATEGY_NAME] = record
    try:
        _atomic_write_json(gsp, merged)
        result["gate_state"] = str(gsp)
    except OSError as exc:
        logger.warning("[sum_tail] 门控状态写入失败(忽略): %r", exc)

    # (2) 自学习台账：注入路径时写 JSONL，否则走现有 counterfactual_ledger
    if ledger_path is not None:
        lp = Path(ledger_path)
        try:
            lp.parent.mkdir(parents=True, exist_ok=True)
            with open(lp, "a", encoding="utf-8") as f:
                f.write(
                    json.dumps(
                        {**record, "cycle": cycle, "target_period": target_period},
                        ensure_ascii=False,
                        default=str,
                    )
                    + "\n"
                )
            result["ledger"] = str(lp)
        except OSError as exc:
            logger.warning("[sum_tail] 台账写入失败(忽略): %r", exc)
    else:
        try:
            from src.core.learning import counterfactual_ledger as cl

            ok = cl.record_decision(
                cycle=cycle or _now_iso()[:10],
                category=STRATEGY_NAME,
                confidence_level=float(score if score is not None else 0.0),
                priority=int(gates.get("n_fdr_reject", 0) or 0),
                adopted=adopted,
                reason=record["reason"],
                suggestion_id=STRATEGY_NAME,
                thresholds=gates,
                target_period=target_period,
            )
            result["ledger"] = {"counterfactual_ledger": bool(ok)}
        except (ImportError, OSError, ValueError, TypeError) as exc:
            logger.warning("[sum_tail] 自学习台账写入失败(忽略): %r", exc)

    # (3) 策略自适应器表现序列（参与后续选择/融合）
    if adaptor is not None and score is not None:
        try:
            from src.core.adaptive.strategy_adaptor import StrategyContext

            adaptor.update_performance(STRATEGY_NAME, float(score), StrategyContext(position="all"))
            result["adaptor"] = "updated"
        except (AttributeError, TypeError, ValueError, OSError) as exc:
            logger.warning("[sum_tail] 策略自适应器更新失败(忽略): %r", exc)

    return result


__all__ = [
    "POSITIONS",
    "DEFAULT_WINDOWS",
    "STRATEGY_NAME",
    "default_strategy",
    "sum_tail",
    "sum_tail_odd",
    "sum_tail_series",
    "load_strategy",
    "is_enabled",
    "feature_columns",
    "sum_tail_features",
    "integrate",
    "feedback",
]
