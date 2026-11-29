"""模型退化登记（U7 · 第 2 项收口，2026-10-27）

设计立场
--------
**只登记、只标注，绝不改任何预测、权重、门控或阈值。**

理由：在已验证 i.i.d. 的数据上，近冻结模型的作用是把融合权重拉回均匀分布 ——
这正是融合 Top-8 落在 0.80 的机制。把 copula 等模型"修好"不会提高命中率，
却会真实改变预测输出，属于必须由证据驱动的改动，不在本轮范围。
本模块只负责让**读报表的人不再把 80.97% 误当成信息**。

判定口径（全部可从数据复算，不写死结论）
--------------------------------------
* `unique_ratio` = 「单位置唯一 top-8 集合数」的最大值 / 有效期数。
  ⛔ 为什么不用「5 位置联合签名」：联合签名会把 5 个位置的变化相乘，copula
  实测联合签名 23 个（比值 0.371，会被误判 ACTIVE），而它的**任一位置**只输出
  2–5 个不同集合（比值 0.08）。冻结是"位置级"现象，必须按位置量。
  取「最大值」而非平均 = 取最保守口径（只要有一个位置还在变，就不算冻结）。
* `ramp_ratio` = top-8 恰为**连续等差序列**（步长 +1 或 −1）的比例。
  copula 的 `argsort` 单调斜坡是这条的极端形态（实测 0.984）。
* `same_across_positions` = 5 个位置 top-8 完全相同的周期占比（hmm 的病理形态，实测 16/62）。
* `top8_hit_rate` = top-8 覆盖真实开奖的比例（5 位置合并，按 `period` 与开奖对齐）。

⛔ 口径铁律（沿用 2026-10-27 审计结论）
------------------------------------
只统计 **len==8 体制**的期：冷启动期（2026222–2026229）每个模型只给 3 个候选，
其零假设是 0.30 而非 0.80，混算会伪造"模型显著劣于 80%"。

分级
----
* `DEGENERATE`   : `unique_ratio <= 0.15` 且 `ramp_ratio >= 0.60`
* `NEAR_FROZEN`  : `unique_ratio <= 0.35`
* `ACTIVE`       : 其余
* `INSUFFICIENT` : 有效期数 < `MIN_PERIODS`

产物位置
--------
**周期权威位置 = `models/system_health.json` 的 `model_degeneracy` 块**
（每轮随健康快照重建，永远新鲜）。本模块的 `write_report()` / `--write` 只用于
人工审计另存 `logs/model_degeneracy.json`，**刻意不纳入周期流程** —— 否则又是一个
"写了没人刷新"的陈旧状态文件（O-106② 的坑）。
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from src.core.config import LOGS_DIR, MODELS_DIR
from src.core.utils.time_utils import now_utc8

logger = logging.getLogger("PL5.src.core.monitoring.model_degeneracy")

POSITIONS: tuple[str, ...] = ("wan", "qian", "bai", "shi", "ge")
MODEL_NAMES: tuple[str, ...] = (
    "stacking",
    "hmm",
    "copula",
    "bsts",
    "mamba",
    "itransformer",
)

MIN_PERIODS = 20
TOP_K_EXPECTED = 8

DEGENERATE_UNIQUE_MAX = 0.15
DEGENERATE_RAMP_MIN = 0.60
NEAR_FROZEN_UNIQUE_MAX = 0.35

HISTORY_PATH = MODELS_DIR / "prediction_history.json"
REPORT_PATH = LOGS_DIR / "model_degeneracy.json"

# 报告缓存：(history_mtime_ns, csv_mtime_ns) -> report
_CACHE: dict[tuple, dict[str, Any]] = {}


def _processed_csv_path() -> Path | None:
    try:
        from src.core.data.config import PROCESSED_DATA_DIR

        return PROCESSED_DATA_DIR / "pl5_processed.csv"
    except Exception:  # 边界统一捕获（配置缺失时退化为不算命中率）
        return None


def _load_draws() -> dict[str, tuple[int, ...]]:
    """period -> (wan, qian, bai, shi, ge)。只读 CSV。"""
    path = _processed_csv_path()
    if path is None or not path.exists():
        return {}
    try:
        import pandas as pd

        df = pd.read_csv(path, encoding="utf-8")
        if "period" not in df.columns:
            return {}
        out: dict[str, tuple[int, ...]] = {}
        for row in df.itertuples(index=False):
            try:
                out[str(row.period)] = tuple(int(getattr(row, p)) for p in POSITIONS)
            except Exception:  # 边界统一捕获（脏行跳过）
                continue
        return out
    except Exception as exc:  # 边界统一捕获异常并记录
        logger.warning(f"[退化登记] 读取开奖数据失败: {exc!r}")
        return {}


def _is_monotone_ramp(digits: list[int]) -> bool:
    """是否为步长恒为 ±1 的连续等差序列（copula 斜坡的判据）。"""
    if len(digits) < 3:
        return False
    diffs = {b - a for a, b in zip(digits, digits[1:])}
    return len(diffs) == 1 and next(iter(diffs)) in (1, -1)


def _classify(unique_ratio: float, ramp_ratio: float, n_periods: int) -> str:
    if n_periods < MIN_PERIODS:
        return "INSUFFICIENT"
    if unique_ratio <= DEGENERATE_UNIQUE_MAX and ramp_ratio >= DEGENERATE_RAMP_MIN:
        return "DEGENERATE"
    if unique_ratio <= NEAR_FROZEN_UNIQUE_MAX:
        return "NEAR_FROZEN"
    return "ACTIVE"


def analyze_records(
    records: list[dict[str, Any]], draws: dict[str, tuple[int, ...]]
) -> dict[str, Any]:
    """纯函数：给定 prediction_history 记录与开奖表，产出退化报告。

    只统计 **len==8 体制**（每个模型都给出 8 个候选的期）。
    """
    # 1) 过滤：只保留 6 个模型都齐、且候选数恰为 8 的期
    usable: list[dict[str, Any]] = []
    for rec in records:
        preds = rec.get("predictions") or {}
        if not all(pos in preds for pos in POSITIONS):
            continue
        ok = True
        for pos in POSITIONS:
            mtk = preds[pos].get("model_top_k") or {}
            if not all(
                isinstance(mtk.get(m), list) and len(mtk.get(m)) == TOP_K_EXPECTED
                for m in MODEL_NAMES
            ):
                ok = False
                break
        if ok:
            usable.append(rec)

    periods = [str(r.get("period")) for r in usable]
    models: dict[str, dict[str, Any]] = {}

    for model in MODEL_NAMES:
        signatures: set[tuple] = set()
        per_position_sets: dict[str, set[tuple]] = {pos: set() for pos in POSITIONS}
        ramps = 0
        ramp_total = 0
        same_pos = 0
        hits = 0
        hit_total = 0
        missing_draw = 0

        for rec in usable:
            preds = rec["predictions"]
            per_pos = {pos: list(preds[pos]["model_top_k"][model]) for pos in POSITIONS}
            signatures.add(tuple(tuple(per_pos[pos]) for pos in POSITIONS))
            for pos in POSITIONS:
                per_position_sets[pos].add(tuple(per_pos[pos]))

            ramp_total += len(POSITIONS)
            ramps += sum(1 for pos in POSITIONS if _is_monotone_ramp(per_pos[pos]))

            first = per_pos[POSITIONS[0]]
            if all(per_pos[pos] == first for pos in POSITIONS):
                same_pos += 1

            draw = draws.get(str(rec.get("period")))
            if draw is None:
                missing_draw += 1
                continue
            for idx, pos in enumerate(POSITIONS):
                hit_total += 1
                if int(draw[idx]) in set(per_pos[pos]):
                    hits += 1

        n = len(usable)
        # 位置级唯一集合数（最保守口径：取最大值）
        per_pos_counts = {pos: len(s) for pos, s in per_position_sets.items()}
        unique_sets_max = max(per_pos_counts.values()) if per_pos_counts else 0
        unique_ratio = (unique_sets_max / n) if n else 0.0
        ramp_ratio = (ramps / ramp_total) if ramp_total else 0.0
        hit_rate = (hits / hit_total) if hit_total else None
        verdict = _classify(unique_ratio, ramp_ratio, n)

        models[model] = {
            "verdict": verdict,
            "periods": n,
            "unique_sets_per_position": per_pos_counts,
            "unique_sets_max": unique_sets_max,
            "unique_ratio": round(unique_ratio, 4),
            "joint_signatures": len(signatures),
            "ramp_ratio": round(ramp_ratio, 4),
            "same_across_positions": round((same_pos / n) if n else 0.0, 4),
            "top8_hit_rate": (round(hit_rate, 4) if hit_rate is not None else None),
            "hit_samples": hit_total,
            "missing_draw_periods": missing_draw,
        }

    degenerate = [m for m, v in models.items() if v["verdict"] == "DEGENERATE"]
    near_frozen = [m for m, v in models.items() if v["verdict"] == "NEAR_FROZEN"]

    return {
        "schema": "pl5.model_degeneracy/1.0",
        "generated_at": now_utc8().isoformat(),
        "regime": "len==8",
        "window": {
            "periods": len(usable),
            "first": periods[0] if periods else None,
            "last": periods[-1] if periods else None,
        },
        "models": models,
        "degenerate_models": degenerate,
        "near_frozen_models": near_frozen,
        "thresholds": {
            "degenerate_unique_max": DEGENERATE_UNIQUE_MAX,
            "degenerate_ramp_min": DEGENERATE_RAMP_MIN,
            "near_frozen_unique_max": NEAR_FROZEN_UNIQUE_MAX,
            "min_periods": MIN_PERIODS,
        },
        "annotation": (
            "DEGENERATE/NEAR_FROZEN 表示该模型输出近似恒定或退化为数字斜坡，"
            "其 top8_hit_rate 应读作**结构恒等式**而非预测信息；"
            "修复不会提高命中率，故本模块只登记不改预测。"
        ),
    }


def build_report(force: bool = False) -> dict[str, Any]:
    """构建退化报告（按 prediction_history / CSV 的 mtime 缓存）。"""
    if not HISTORY_PATH.exists():
        return {
            "schema": "pl5.model_degeneracy/1.0",
            "generated_at": now_utc8().isoformat(),
            "error": f"prediction_history 不存在: {HISTORY_PATH}",
        }
    csv_path = _processed_csv_path()
    key = (
        HISTORY_PATH.stat().st_mtime_ns,
        csv_path.stat().st_mtime_ns if csv_path and csv_path.exists() else 0,
    )
    if not force and key in _CACHE:
        return _CACHE[key]

    try:
        records = json.loads(HISTORY_PATH.read_text(encoding="utf-8"))
    except Exception as exc:  # 边界统一捕获异常并记录
        return {
            "schema": "pl5.model_degeneracy/1.0",
            "generated_at": now_utc8().isoformat(),
            "error": f"读取 prediction_history 失败: {exc!r}",
        }
    if not isinstance(records, list):
        records = []

    report = analyze_records(records, _load_draws())
    report["source"] = {
        "prediction_history": str(HISTORY_PATH),
        "draws": str(csv_path) if csv_path else None,
    }
    _CACHE.clear()
    _CACHE[key] = report
    return report


def write_report(force: bool = False) -> dict[str, Any]:
    """构建并落盘到 logs/model_degeneracy.json（原子写）。"""
    from src.core.utils.atomic_io import atomic_write_json

    report = build_report(force=force)
    try:
        REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_json(REPORT_PATH, report, indent=2)
    except Exception as exc:  # 边界统一捕获异常并记录
        logger.warning(f"[退化登记] 落盘失败(非阻断): {exc!r}")
    return report


def summarize(report: dict[str, Any]) -> str:
    """一行摘要，供日志/报告引用。"""
    if report.get("error"):
        return f"[退化登记] 不可用: {report['error']}"
    degenerate = report.get("degenerate_models") or []
    near = report.get("near_frozen_models") or []
    return (
        f"[退化登记] 窗口 {report['window']['first']}~{report['window']['last']}"
        f"（{report['window']['periods']} 期, len==8）；"
        f"DEGENERATE={degenerate or '无'}，NEAR_FROZEN={near or '无'}"
    )


def reset_cache() -> None:
    """清空报告缓存（测试隔离用）。"""
    _CACHE.clear()


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(description="模型退化登记（只读，不改预测）")
    parser.add_argument("--write", action="store_true", help="落盘到 logs/model_degeneracy.json")
    parser.add_argument("--json", action="store_true", help="打印完整 JSON")
    args = parser.parse_args(argv)

    report = write_report() if args.write else build_report()
    print(summarize(report))
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    elif not report.get("error"):
        for name, info in report["models"].items():
            print(
                f"  {name:14s} {info['verdict']:12s} unique={info['unique_ratio']:.3f} "
                f"ramp={info['ramp_ratio']:.3f} same_pos={info['same_across_positions']:.3f} "
                f"hit8={info['top8_hit_rate']}"
            )
    return 0 if not report.get("error") else 1


if __name__ == "__main__":
    raise SystemExit(main())
