"""和尾形态学链引擎编排（SPEC §7 标准执行流程）。

一次完整运行 = 数据校验 → 训练段成链与极值实证 → 参数冻结（含极值 E）→
冻结验证段纯向前滚动 → 随机对照 → 三条件裁决 → 产物落盘。

安全边界：
- ``enabled=false``（默认）时直接返回 ``DISABLED``，**不读数据、不产出任何结论**；
- ``params_frozen=false``（默认）时训练段照跑、极值照算，但**拒绝进入冻结验证段**
  —— SPEC §7 步骤 0 要求先复述确认，未经确认不得跑验证段；
- 本引擎只写 ``results/hewei_chain/``，不碰 models/、不改主预测概率。
"""

from __future__ import annotations

import random
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from src.core.config import PROCESSED_DATA_DIR, RESULTS_DIR
from src.core.hewei import backtest as bt
from src.core.hewei.chains import ChainManager
from src.core.hewei.datasource import Period, index_by_issue, load_periods_from_csv
from src.core.hewei.extremes import build_extremes
from src.core.hewei.params import HeWeiConfigError, HeWeiParams, load_params
from src.core.hewei.report import write_artifacts
from src.core.utils.logger import get_logger
from src.core.utils.time_utils import now_utc8

logger = get_logger(__name__)

SPEC_VERSION = "v1.0"
DEFAULT_DATA_FILE = PROCESSED_DATA_DIR / "pl5_processed.csv"

STATUS_OK = "OK"
STATUS_DISABLED = "DISABLED"
STATUS_PARAMS_NOT_CONFIRMED = "PARAMS_NOT_CONFIRMED"
STATUS_NO_DATA = "NO_DATA"
STATUS_INSUFFICIENT_DATA = "INSUFFICIENT_DATA"
STATUS_DATA_ERROR = "DATA_ERROR"
STATUS_CONFIG_ERROR = "CONFIG_ERROR"

CONCLUSION_NOT_RUN = "未运行（SPEC §7 步骤0：冻结参数待客户确认）"


def _resonance_summary(records: Sequence[Mapping]) -> dict[str, Any]:
    """多链共振强度表（SPEC §9.1，死链不计入）。"""
    acc: dict[str, list[int]] = {}
    for rec in records:
        for value, count in (rec.get("resonance") or {}).items():
            acc.setdefault(str(value), []).append(int(count))
    per_value = {
        value: {
            "periods": len(counts),
            "mean": sum(counts) / len(counts),
            "max": max(counts),
        }
        for value, counts in sorted(acc.items(), key=lambda kv: int(kv[0]))
    }
    top = sorted(per_value.items(), key=lambda kv: (-kv[1]["max"], int(kv[0])))[:5]
    return {
        "per_value": per_value,
        "top": [[value, info["max"]] for value, info in top],
        "latest": records[-1].get("resonance") if records else {},
    }


def _chain_summary(manager: ChainManager, extremes: Mapping[str, Mapping]) -> dict[str, Any]:
    active = [c for c in manager.active_chains() if c.is_active]
    dead = manager.dead_chains()
    return {
        "active": len(active),
        "dead": len(dead),
        "dead_validation": sum(1 for c in dead if c.segment == "validation"),
        "max_peak_train": max((c.peak for c in dead if c.segment == "train"), default=0),
        "reliable_varieties": sorted(k for k, v in extremes.items() if v.get("reliable")),
    }


def run_engine(
    periods: Sequence[Period],
    params: HeWeiParams,
    *,
    anomalies: Sequence[Mapping] | None = None,
    run_id: str | None = None,
    exclusion_mapping=None,
) -> dict[str, Any]:
    """按 SPEC §7 执行一次完整流程，返回报告字典（不落盘）。

    ``exclusion_mapping``：``None`` = 旧映射（同值套多位置，保持既有 run 可复现）；
    传入 ``PositionExclusionMap`` = 诊断用的按位置派生映射（见 ``src.core.hewei.mapping``）。
    """
    now = now_utc8()
    rid = run_id or now.strftime("%Y%m%d_%H%M%S")
    report: dict[str, Any] = {
        "spec_version": SPEC_VERSION,
        "run_id": rid,
        "generated_at": now.isoformat(),
        "enabled": params.enabled,
        "mode": params.mode,
        "params_frozen": params.params_frozen,
        "frozen_params": params.frozen_payload(),
        "data": {
            "n_periods": len(periods),
            "first_issue": periods[0].issue if periods else None,
            "last_issue": periods[-1].issue if periods else None,
            "n_anomalies": len(anomalies or ()),
            "anomalies": list(anomalies or ())[:50],
        },
        "split_issue": None,
        "extremes": {},
        "chain_summary": {},
        "resonance_summary": {},
        "verdict": None,
        "backtest": {},
        "control": {},
        "chains_log": [],
    }

    if not periods:
        report["status"] = STATUS_NO_DATA
        return report

    max_window = max(params.windows)
    split_idx = int(len(periods) * params.train_ratio)
    if split_idx < max_window or len(periods) - split_idx < 2:
        report["status"] = STATUS_INSUFFICIENT_DATA
        report["data"]["required"] = {
            "min_train_periods": max_window,
            "min_validation_periods": 2,
        }
        return report

    report["status"] = STATUS_PARAMS_NOT_CONFIRMED
    train = periods[:split_idx]
    index = index_by_issue(periods)
    train_end_issue = train[-1].issue
    report["split_issue"] = train_end_issue

    # ── 步骤 2：训练段成链 + 极值实证 + 三项稳健性校验 ──
    manager = ChainManager(params)
    for period in train:
        manager.feed(period.issue, index, segment="train")
    train_dead = {key: list(tracker.dead) for key, tracker in manager.trackers.items()}
    extremes = build_extremes(
        train_dead,
        varieties=list(manager.trackers.keys()),
        windows=params.windows,
        ref_issue=train_end_issue,
        train_start=train[0].issue,
        params=params,
        rng=random.Random(params.control_seed),
    )
    report["extremes"] = extremes
    report["frozen_signature"] = params.with_extremes(extremes).frozen_signature()

    if not params.params_frozen:
        # SPEC §7 步骤 0：未复述确认 → 只产出训练段的极值证据，禁止跑验证段。
        report["chain_summary"] = _chain_summary(manager, extremes)
        report["chains_log"] = manager.lifecycle_log(extremes)
        report["verdict"] = {
            "conclusion": CONCLUSION_NOT_RUN,
            "conditions": [],
            "all_passed": False,
            "reasons": ["params_frozen=false：按 SPEC §7 步骤0，冻结参数待客户确认后开启"],
        }
        report["data"]["missing_tail_count"] = manager.missing_tail_count
        return report

    # ── 步骤 3：冻结验证段纯向前滚动回测 ──
    frozen = params.with_extremes(extremes)
    manager.bind_extremes(extremes)
    roll = bt.roll_forward(
        manager, periods, index, extremes, frozen, start=split_idx, mapping=exclusion_mapping
    )
    metrics = bt.summarize_records(roll["records"], params.n_positions)

    # ── 步骤 4：随机对照组（同剔除数量、多次重复）──
    control = bt.random_controls(roll["records"], frozen)

    # ── 步骤 5：指标汇总与有效性裁决 ──
    decision = bt.verdict(metrics, control, extremes, roll["used_varieties"], frozen)

    report["status"] = STATUS_OK
    report["frozen_signature"] = frozen.frozen_signature()
    report["mapping"] = {
        "kind": getattr(exclusion_mapping, "kind", bt.LEGACY_KIND),
        "signature": (
            exclusion_mapping.signature() if exclusion_mapping is not None else None
        ),
        "detail": (
            exclusion_mapping.to_dict() if exclusion_mapping is not None else None
        ),
    }
    report["backtest"] = {
        "start_issue": periods[split_idx].issue,
        "n_periods": roll["n_periods"],
        "n_signal_periods": roll["n_signal_periods"],
        "used_varieties": roll["used_varieties"],
        "metrics": metrics,
        "records": roll["records"],
    }
    report["control"] = control
    report["verdict"] = decision
    report["chain_summary"] = _chain_summary(manager, extremes)
    report["chains_log"] = manager.lifecycle_log(extremes)
    report["resonance_summary"] = _resonance_summary(roll["records"])
    report["data"]["missing_tail_count"] = manager.missing_tail_count
    logger.info(
        "[和尾链] 裁决=%s｜力度=%.3f｜剔错率=%s｜信号期=%d",
        decision["conclusion"],
        metrics["mean_excluded_per_position"],
        metrics["wrong_exclusion_rate"],
        roll["n_signal_periods"],
    )
    return report


def run_daily(
    *,
    config_path: Path | None = None,
    data_path: Path | None = None,
    root: Path | None = None,
) -> dict[str, Any]:
    """日循环入口（fail-open）：关闭时立刻返回，异常由调用方降级。

    Returns:
        ``{"status":..., "report":..., "paths":...}``；``status`` 取值见模块常量。
    """
    try:
        params = load_params(config_path)
    except HeWeiConfigError as exc:
        logger.warning("[和尾链] 配置非法，跳过（不影响主链）: %s", exc)
        return {"status": STATUS_CONFIG_ERROR, "error": str(exc), "paths": {}}

    if not params.enabled:
        logger.info("[和尾链] enabled=false（默认关闭），本周期跳过")
        return {"status": STATUS_DISABLED, "report": {}, "paths": {}}

    target = Path(data_path) if data_path is not None else DEFAULT_DATA_FILE
    try:
        periods, anomalies = load_periods_from_csv(target, n_positions=params.n_positions)
    except (OSError, ValueError, KeyError, TypeError, ImportError) as exc:
        logger.warning("[和尾链] 数据加载失败，跳过（不影响主链）: %s", exc)
        return {"status": STATUS_DATA_ERROR, "error": str(exc), "paths": {}}

    report = run_engine(periods, params, anomalies=anomalies)
    paths = write_artifacts(report, root=Path(root) if root is not None else RESULTS_DIR)
    return {"status": report["status"], "report": report, "paths": paths}
