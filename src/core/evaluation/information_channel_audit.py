"""信息通道自证：每期盘点「我们真正拿得到的信息」，并逐条检验它是否含信息。

## 为什么需要这个模块

开奖是确定性过程；真正能提高预测的只有**未被粗粒化丢掉的信息**（球位/球速、换球
记录、机械态）。这些属于彩票中心机密，外部拿不到。于是智能学习模块能做、也必须
每期做的一件事是：**盘点当前可用的信息通道，逐条自证"它到底有没有信息"**，
而不是假设某个特征有用、或假设某个特征没用。

本模块把「可用信息」显式化为通道清单（全部来自公开数据，逐期可获取）：

* ``calendar``：星期、月份、与上期间隔天数
* ``metadata``：期号奇偶
* ``history``：同位上期、同位上上期、上期和值分箱

每条通道对每个位置做**滚动样本外**条件分布检验：只用该期之前的样本估计
``P(数字 | 通道取值)``（Laplace 平滑），再对该期算配对 ΔNLL（对比均匀分布）。
这样得到的结论不受"用未来数据拟合"影响；显著为负（BH 校正后 q≤0.05）才算
"这条通道含信息"。

任何一条通道通过 → 允许该通道进入特征集（``verdict=CHANNEL_FOUND``）；
全部不通过 → ``NO_USABLE_CHANNEL``：此时继续在历史数字上加模型/特征/参数是
封闭信息通道内的自我循环，正确动作是**停止拟合并等待新的公开信息源**。

产出写入 ``models/information_channel_audit.json``（保留最近 N 期），
与 ``regime_policy`` 的 ``evidence_class`` 对齐：通道审计属于 ``statistical``，
机制级信息一旦可得应作为新通道登记后重新自证。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable

import numpy as np
import pandas as pd

from src.core.evaluation import proper_scoring_gate as psg
from src.core.stats import bh_qvalues
from src.core.utils.atomic_io import atomic_write_json
from src.core.utils.logger import get_logger
from src.core.utils.time_utils import now_utc8

logger = get_logger(__name__)

POSITIONS = ("wan", "qian", "bai", "shi", "ge")
AUDIT_PATH = Path(__file__).resolve().parents[3] / "models" / "information_channel_audit.json"

DEFAULT_WINDOW = 1500      # 只在这段时间上计分（样本外滚动）
DEFAULT_MIN_SAMPLES = 300  # 单条通道-位置的最少计分样本
DEFAULT_ALPHA = 0.05
_WARMUP = 30               # 某通道取值至少见过 30 次才用它做预测（否则跳过该样本）
_SMOOTH = 0.5              # Laplace 平滑


def _date_series(df: pd.DataFrame) -> pd.Series | None:
    for col in ("date", "draw_date"):
        if col in df.columns:
            return pd.to_datetime(df[col], errors="coerce")
    return None


def _calendar_keys(df: pd.DataFrame) -> dict[str, list]:
    n = len(df)
    dates = _date_series(df)
    if dates is None:
        empty = [None] * n
        return {"weekday": empty, "month": empty, "gap_days": empty}
    gaps = dates.diff().dt.days
    return {
        "weekday": [None if pd.isna(x) else int(x) for x in dates.dt.weekday],
        "month": [None if pd.isna(x) else int(x) for x in dates.dt.month],
        "gap_days": [None if pd.isna(x) else int(min(x, 30)) for x in gaps],
    }


def _metadata_keys(df: pd.DataFrame) -> dict[str, list]:
    period = df["period"].astype(str).str.replace(r"\D", "", regex=True)
    out = []
    for p in period:
        try:
            out.append(int(p) % 2)
        except ValueError:
            out.append(None)
    return {"period_parity": out}


def _history_keys(df: pd.DataFrame, pos: str) -> dict[str, list]:
    prev = df[pos].shift(1)
    lag2 = df[pos].shift(2)
    total = df[list(POSITIONS)].sum(axis=1).shift(1) if set(POSITIONS) <= set(df.columns) else None
    out = {
        "prev_digit": [None if pd.isna(x) else int(x) for x in prev],
        "prev_digit_lag2": [None if pd.isna(x) else int(x) for x in lag2],
    }
    if total is not None:
        # 和值 0–45 → 9 个桶（每桶 5 点），避免过细分箱导致样本稀薄
        out["prev_sum_bucket"] = [None if pd.isna(x) else int(min(int(x) // 5, 8)) for x in total]
    return out


CHANNEL_FAMILY: dict[str, str] = {
    "weekday": "calendar",
    "month": "calendar",
    "gap_days": "calendar",
    "period_parity": "metadata",
    "prev_digit": "history",
    "prev_digit_lag2": "history",
    "prev_sum_bucket": "history",
}


def _walk_forward_deltas(keys: list, digits: np.ndarray, start: int) -> tuple[list[float], int, int]:
    """滚动样本外：仅用 t 之前样本估计 P(数字|key)，返回 (ΔNLL 序列, 计分样本数, 缺失数)。"""
    counts: dict[Any, np.ndarray] = {}
    deltas: list[float] = []
    missing = 0
    for t in range(len(digits)):
        key = keys[t] if t < len(keys) else None
        if key is not None:
            bucket = counts.get(key)
            if bucket is not None and bucket.sum() >= _WARMUP and t >= start:
                probs = (bucket + _SMOOTH) / (bucket.sum() + _SMOOTH * 10)
                deltas.append(psg.delta_nll(probs, int(digits[t])) or 0.0)
            elif t >= start:
                missing += 1
            counts.setdefault(key, np.zeros(10))[int(digits[t])] += 1
        elif t >= start:
            missing += 1
    return deltas, len(deltas), missing


def audit_channels(
    df: pd.DataFrame,
    window: int = DEFAULT_WINDOW,
    min_samples: int = DEFAULT_MIN_SAMPLES,
    alpha: float = DEFAULT_ALPHA,
    positions: tuple[str, ...] = POSITIONS,
) -> dict:
    """逐通道 × 逐位置做样本外条件检验；返回可 JSON 序列化的审计报告（纯计算）。"""
    if df is None or len(df) < min_samples + _WARMUP:
        return {"verdict": "INSUFFICIENT", "channels": [], "accepted_channels": [], "n_rows": 0}
    df = df.sort_values("period").reset_index(drop=True)
    n = len(df)
    start = max(_WARMUP, n - int(window))

    tests: list[dict] = []
    # 日历/元数据类通道与位置无关，先各算一次，避免逐位置重复解析日期
    calendar = _calendar_keys(df)
    meta = _metadata_keys(df)
    for channel in CHANNEL_FAMILY:
        for pos in positions:
            if pos not in df.columns:
                continue
            if channel in calendar:
                keys = calendar[channel]
            elif channel in meta:
                keys = meta[channel]
            else:
                keys = _history_keys(df, pos).get(channel)
            if keys is None:
                continue
            digits = df[pos].to_numpy(dtype=int)
            deltas, scored, missing = _walk_forward_deltas(keys, digits, start)
            if scored <= 0:
                continue
            summary = psg.summarize(
                scored, float(np.sum(deltas)), float(np.sum(np.square(deltas))),
                alpha=alpha, min_samples=int(min_samples),
            )
            coverage = scored / max(scored + missing, 1)
            tests.append(
                {
                    "channel": channel,
                    "family": CHANNEL_FAMILY[channel],
                    "position": pos,
                    "coverage": round(coverage, 4),
                    "n": scored,
                    "delta_nll": summary["delta_nll"],
                    "t": summary["t"],
                    "p_value": summary["p_value"],
                    "verdict": summary["verdict"],
                }
            )

    if not tests:
        return {"verdict": "INSUFFICIENT", "channels": [], "accepted_channels": [], "n_rows": n}

    qvals = bh_qvalues([float(t["p_value"]) for t in tests])
    for t, q in zip(tests, qvals):
        t["q_value"] = round(float(q), 6)
        # 双门：自身口径通过 + BH 校正后仍显著 + 覆盖足够（缺失太多则结论不可靠）
        t["accepted"] = bool(
            t["verdict"] == "ACCEPT" and float(q) <= alpha and t["coverage"] >= 0.95
        )

    by_channel: dict[str, dict] = {}
    for t in tests:
        info = by_channel.setdefault(
            t["channel"],
            {"channel": t["channel"], "family": t["family"], "accepted": False,
             "tests": [], "best": None},
        )
        info["tests"].append(t)
        if t["accepted"]:
            info["accepted"] = True
        if info["best"] is None or (t["delta_nll"] is not None
                                   and t["delta_nll"] < info["best"]["delta_nll"]):
            info["best"] = t

    accepted = [c["channel"] for c in by_channel.values() if c["accepted"]]
    return {
        "generated_at": now_utc8().isoformat(),
        "n_rows": n,
        "window": int(window),
        "min_samples": int(min_samples),
        "alpha": float(alpha),
        "n_tests": len(tests),
        "channels": list(by_channel.values()),
        "accepted_channels": accepted,
        "verdict": "CHANNEL_FOUND" if accepted else "NO_USABLE_CHANNEL",
        "note": (
            "只审计公开可得通道；机制级信息（球位/球速/换球记录）属机密未纳入。"
            "NO_USABLE_CHANNEL 表示在现有信息集内不可预测，应停止拟合而非加大训练。"
        ),
    }


def load_last_audit(path: Path | None = None) -> dict:
    """读取最近一次通道审计（缺失/损坏 → 空 dict）。"""
    p = Path(path) if path else AUDIT_PATH
    try:
        if p.exists():
            raw = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(raw, list) and raw:
                return raw[-1] if isinstance(raw[-1], dict) else {}
            return raw if isinstance(raw, dict) else {}
    except Exception as exc:  # 边界统一捕获：审计不可读 = 无证据
        logger.warning(f"[通道自证] 读取失败: {exc}")
    return {}


def run_and_persist(
    df: pd.DataFrame | None = None,
    path: Path | None = None,
    keep: int = 60,
    auditor: Callable[..., dict] = audit_channels,
) -> dict:
    """每期执行一次：审计 → 追加写入台账（保留最近 keep 条）→ 返回本次报告。"""
    if df is None:
        from src.core.data.collector import PL5DataCollector

        df = PL5DataCollector().load_processed_data()
    report = auditor(df)
    p = Path(path) if path else AUDIT_PATH
    try:
        history: list = []
        if p.exists():
            raw = json.loads(p.read_text(encoding="utf-8"))
            history = raw if isinstance(raw, list) else [raw]
        history.append(report)
        p.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_json(p, history[-int(keep):])
    except Exception as exc:  # 边界统一捕获：台账写失败不阻断主链，但必须留痕
        logger.warning(f"[通道自证] 台账写入失败(结果仍返回): {exc}")
    logger.info(
        "[通道自证] verdict=%s accepted=%s tests=%s",
        report.get("verdict"),
        report.get("accepted_channels"),
        report.get("n_tests"),
    )
    return report


__all__ = [
    "CHANNEL_FAMILY",
    "DEFAULT_WINDOW",
    "audit_channels",
    "load_last_audit",
    "run_and_persist",
]
