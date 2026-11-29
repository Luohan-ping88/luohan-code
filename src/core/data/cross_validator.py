"""数据源交叉校验（R1：报告《算法体系与工程优化方法论》§2.1.1 整改）
====================================================================

背景（docs/audit/报告核对_算法体系与工程方法论_20261005.md §4.1-R1）：
  现行采集为单网络源（lecai）+ local 兜底，无多源逐期比对——
  网络源历史被篡改/解析错位将直接污染特征契约与对账台账。

设计（对齐 PL5 纪律：append-only 台账、禁前向填充、fail-safe）：
  * 主源 = 网络拉取的最新全量（primary）；副源 = 本地 processed 存量
    （已经过 178 期人工对账验证的权威存量）+ 可选第二网络源
    （DATA_SOURCES 配置 `cross_check` 键后启用真双源，新期亦可交叉）。
  * 逐期比对（期号 + 五位数字 + 日期），四类结果：
      match        双源一致
      mismatch     双源同期号但数字/日期不一致（待核实队列，落 frozen_periods.json）
      primary_only 仅主源有（新期/副源断档）——无对照证据，不冻结
      secondary_only 仅副源有（主源缺期）——报告留痕
  * 执行模式（环境变量 PL5_CROSS_VALIDATION，默认 enforce）：
      enforce  mismatch 存量期**以本地 processed 版本为准**（防网络污染；不删期、
               无断档、禁前向填充——"冻结"语义 = 不采用网络版 + 入待核实队列）
      report   仅落报告，不改数据（观测模式，供灰度切换）
      off      完全关闭（逃生舱；行为与整改前逐位一致）
  * 报告原子落盘 data/quality/cross_validation_report.json；
    待核实队列落 data/quality/frozen_periods.json（append-only 累积，人工核实后清理）。
"""

from __future__ import annotations

import json
import os
from datetime import datetime
from pathlib import Path
from typing import Any

import pandas as pd

from src.core.utils.atomic_io import atomic_write_json
from src.core.utils.logger import get_logger  # O-37: 禁裸 getLogger(__name__)（INFO 静默丢弃）
from src.core.utils.time_utils import now_utc8

logger = get_logger(__name__)

ROOT_DIR = Path(__file__).resolve().parents[3]
QUALITY_DIR = ROOT_DIR / "data" / "quality"
REPORT_PATH = QUALITY_DIR / "cross_validation_report.json"
FROZEN_PATH = QUALITY_DIR / "frozen_periods.json"
POSITIONS = ("wan", "qian", "bai", "shi", "ge")
_COMPARE_COLS = list(POSITIONS) + ["date"]
SCHEMA_VERSION = "1.0"


def _mode() -> str:
    """执行模式：enforce（默认）| report | off。env 可覆盖（逃生舱）。"""
    return os.environ.get("PL5_CROSS_VALIDATION", "enforce").strip().lower()


def _to_period_key(v: Any) -> int | None:
    try:
        return int(str(v).strip())
    except (TypeError, ValueError):
        return None


def cross_validate(
    primary: pd.DataFrame,
    secondary: pd.DataFrame,
    max_report: int = 200,
) -> dict[str, Any]:
    """逐期交叉比对两份数据（纯函数，无 IO）。

    Args:
        primary:   主源全量（网络最新）
        secondary: 副源全量（本地 processed 存量）
        max_report: mismatch 明细上限（防报告爆炸；计数不受限）

    Returns:
        {"matched": n, "mismatch": [{"period", "primary", "secondary"}...],
         "primary_only": [...], "secondary_only": [...], "n_*": ...}
    """
    def _index(df: pd.DataFrame) -> dict[int, dict[str, Any]]:
        out: dict[int, dict[str, Any]] = {}
        for _, row in df.iterrows():
            per = _to_period_key(row.get("period"))
            if per is None:
                continue
            out[per] = {c: row.get(c) for c in _COMPARE_COLS}
        return out

    p_idx, s_idx = _index(primary), _index(secondary)
    report: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "generated_at": now_utc8().isoformat(timespec="seconds"),
        "n_primary": len(p_idx),
        "n_secondary": len(s_idx),
        "n_matched": 0,
        "n_mismatch": 0,
        "mismatch": [],
        "n_primary_only": 0,
        "primary_only": sorted(set(p_idx) - set(s_idx))[:max_report],
        "n_secondary_only": 0,
        "secondary_only": sorted(set(s_idx) - set(p_idx))[:max_report],
    }
    for per in sorted(set(p_idx) & set(s_idx)):
        p_rec, s_rec = p_idx[per], s_idx[per]
        if all(str(p_rec.get(c)) == str(s_rec.get(c)) for c in _COMPARE_COLS):
            report["n_matched"] += 1
        else:
            report["n_mismatch"] += 1
            if len(report["mismatch"]) < max_report:
                report["mismatch"].append(
                    {
                        "period": per,
                        "primary": {c: p_rec.get(c) for c in _COMPARE_COLS},
                        "secondary": {c: s_rec.get(c) for c in _COMPARE_COLS},
                    }
                )
    report["n_primary_only"] = len(set(p_idx) - set(s_idx))
    report["n_secondary_only"] = len(set(s_idx) - set(p_idx))
    return report


def _mismatch_periods(report: dict[str, Any]) -> list[int]:
    return sorted(int(m["period"]) for m in report.get("mismatch", []))


def _append_frozen(periods: list[int], reason: str) -> bool:
    """待核实队列 append-only 累积（人工核实后由运维清理该文件）。"""
    try:
        existing: dict[str, Any] = {}
        if FROZEN_PATH.exists():
            existing = json.loads(FROZEN_PATH.read_text(encoding="utf-8"))
        known: set[int] = set(existing.get("periods", []))
        merged = sorted(known | set(periods))
        atomic_write_json(
            FROZEN_PATH,
            {
                "schema_version": SCHEMA_VERSION,
                "updated_at": now_utc8().isoformat(timespec="seconds"),
                "reason": reason,
                "periods": merged,
                "n_periods": len(merged),
            },
        )
        return True
    except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
        logger.warning(f"[R1] 待核实队列落盘失败(非阻断): {e!r}")
        return False


def cross_validate_update(collector, new_df: pd.DataFrame) -> pd.DataFrame:
    """update_data 落盘前的交叉校验接线（防网络坏数据污染 processed）。

    Args:
        collector: PL5DataCollectorV8 实例（复用其 load_processed_data）
        new_df:    网络源解析后的全量 DataFrame（将写入 processed 的候选）

    Returns:
        校验后的 DataFrame：
          * enforce 模式下 mismatch 存量期以本地 processed 版本为准（本地为
            人工对账验证过的权威；网络版被丢弃 = "冻结不采用"，无断档、禁前向填充）；
          * report/off 模式原样返回（off 不落报告）。
    """
    mode = _mode()
    if mode == "off":
        return new_df

    if new_df is None or new_df.empty:
        return new_df

    secondary = None
    try:
        secondary = collector.load_processed_data()
    except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
        logger.warning(f"[R1] 本地存量加载失败(交叉校验跳过本轮): {e!r}")
    if secondary is None or secondary.empty:
        logger.info("[R1] 本地存量为空（首次运行），无对照基准，跳过交叉校验")
        return new_df

    report = cross_validate(new_df, secondary)
    mism = _mismatch_periods(report)
    if mism:
        _append_frozen(mism, reason="cross_source_mismatch")
        logger.warning(
            f"[R1] 交叉校验发现 {len(mism)} 期双源不一致(已入待核实队列 "
            f"data/quality/frozen_periods.json): {mism[:10]}{'...' if len(mism) > 10 else ''}"
        )
        if mode == "enforce":
            # 本地优先：mismatch 期用本地 processed 版本覆盖网络版（防污染；不删期）
            sec_idx = {
                _to_period_key(r.get("period")): r
                for _, r in secondary.iterrows()
            }
            fixed = 0
            for i, row in new_df.iterrows():
                per = _to_period_key(row.get("period"))
                if per in mism and per in sec_idx:
                    for c in new_df.columns:
                        if c in sec_idx[per] and c != "parse_line":
                            new_df.at[i, c] = sec_idx[per][c]
                    fixed += 1
            logger.info(f"[R1] enforce: {fixed} 期已按本地权威版修正(网络版丢弃)")
    else:
        logger.info(
            f"[R1] 交叉校验通过: match={report['n_matched']} "
            f"primary_only(新期)={report['n_primary_only']} "
            f"secondary_only={report['n_secondary_only']}"
        )

    try:
        QUALITY_DIR.mkdir(parents=True, exist_ok=True)
        atomic_write_json(REPORT_PATH, report)
    except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
        logger.warning(f"[R1] 校验报告落盘失败(非阻断): {e!r}")
    return new_df


def load_frozen_periods() -> list[int]:
    """查询待核实队列（供审计/新鲜度门/人工核实流程消费）。"""
    try:
        if FROZEN_PATH.exists():
            return json.loads(FROZEN_PATH.read_text(encoding="utf-8")).get("periods", [])
    except (OSError, json.JSONDecodeError) as e:
        logger.warning(f"[R1] 待核实队列读取失败: {e!r}")
    return []


def load_last_report() -> dict[str, Any] | None:
    """读取最近一次交叉校验报告（审计消费）。"""
    try:
        if REPORT_PATH.exists():
            return json.loads(REPORT_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        logger.warning(f"[R1] 校验报告读取失败: {e!r}")
    return None


if __name__ == "__main__":
    # CLI：全量历史比对（验收：python -m src.core.data.cross_validator）
    from src.core.data.collector import PL5DataCollectorV8

    col = PL5DataCollectorV8()
    primary = col.load_processed_data()
    local_raw = col.load_local_data()
    if primary is None or local_raw is None:
        print("主源或副源不可用，退出")
        raise SystemExit(2)
    rep = cross_validate(primary, local_raw)
    rep["mode_cli"] = "processed_vs_local_full_history"
    rep["run_at"] = datetime.now().isoformat(timespec="seconds")
    QUALITY_DIR.mkdir(parents=True, exist_ok=True)
    atomic_write_json(REPORT_PATH, rep)
    print(
        f"比对完成: match={rep['n_matched']} mismatch={rep['n_mismatch']} "
        f"primary_only={rep['n_primary_only']} secondary_only={rep['n_secondary_only']}"
    )
    for m in rep["mismatch"][:20]:
        print(f"  不一致期 {m['period']}: processed={m['primary']} local={m['secondary']}")
    raise SystemExit(0)
