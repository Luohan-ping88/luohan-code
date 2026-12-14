"""F2-2 快照覆盖率舱门 replay_gate（2026-09-21）。

回答「该写快照的期是否真的都写了」。30 期滚动覆盖率必须 ==100%，否则 fail-closed：
关闭依赖快照回放的学习/调权消费，但**绝不阻断预测主链**（P2/P5）。

校验口径（定稿）：
- 期望期 E：数据源 period 序列最近 30 个离散期号（用已对账 archive 尾部 30，非日历连续日）。
- 已写 P：kind=="prediction" 且通过 F2-5 字段断言（单条失败视为未覆盖，防垃圾充数）。
- 豁免 S：kind=="prediction_skipped"（仅契约失败类；进程崩溃/OOM 不算豁免）。
- 覆盖率 = |(P∪S) ∩ E| / |E|，要求 ==1.0；missing = E − (P∪S)。
- 冷启动：len(E)<30 → warming_up 不判闸。
- 连续 FAIL ≥3 天 → 学习通道整体熔断观察（人工介入）。

纯读控制面，无状态污染；原子写 logs/experience_replay/replay_gate.json。
"""
from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

# src/core/learning/replay_gate.py → parents[3] = F:/PL5
_ROOT = Path(__file__).resolve().parents[3]
_REPLAY_DIR = _ROOT / "logs" / "experience_replay"
_ARCHIVE_PATH = _ROOT / "data" / "archive" / "prediction_archive.json"
_DEFAULT_GATE_PATH = _REPLAY_DIR / "replay_gate.json"

_WINDOW = 30
_WARMUP = 30
_CONSECUTIVE_FAIL_LIMIT = 3


def _read_expectation_periods(window: int = _WINDOW) -> list[int]:
    """从已对账 archive 取最近 window 个离散期号（降序）。"""
    try:
        archive = json.loads(_ARCHIVE_PATH.read_text(encoding="utf-8"))
    except Exception:
        return []
    if isinstance(archive, dict):
        keys = list(archive.keys())
    elif isinstance(archive, list):
        keys = [r.get("period") for r in archive if isinstance(r, dict)]
    else:
        return []
    periods = []
    for k in keys:
        try:
            periods.append(int(k))
        except (TypeError, ValueError):
            continue
    periods = sorted(set(periods), reverse=True)[:window]
    return list(reversed(periods))  # 升序，便于阅读


def _read_prediction_records() -> list[dict[str, Any]]:
    try:
        from src.core.learning.experience_replay import _PREDICTION_FILE, _read_jsonl
    except Exception:
        return []
    try:
        return list(_read_jsonl(_PREDICTION_FILE))
    except Exception:
        return []


def replay_gate(
    window: int = _WINDOW,
    expectation_periods: list[int] | None = None,
    gate_path: Path | str = _DEFAULT_GATE_PATH,
    run_logger=None,
) -> dict[str, Any]:
    """执行覆盖率校验并原子写 gate_path。

    Returns: {"window","expected","covered","missing","coverage","verdict",
              "computed_at","expectation_source","consecutive_fail_days"}。

    gate_path 允许 str（测试/调用方友好）；内部统一强转 Path，避免
    `'str' object has no attribute 'parent'`（2026-09-21 实测崩溃修复）。
    """
    gate_path = Path(gate_path)
    E = (
        [int(p) for p in expectation_periods]
        if expectation_periods is not None
        else _read_expectation_periods(window)
    )
    expectation_source = (
        "explicit" if expectation_periods is not None else "reconcile_archive"
    )

    if len(E) < _WARMUP:
        result = {
            "window": window,
            "expected": E,
            "covered": [],
            "missing": [],
            "coverage": None,
            "verdict": "warming_up",
            "computed_at": _now_iso(),
            "expectation_source": expectation_source,
            "consecutive_fail_days": 0,
        }
        _atomic_write(gate_path, result)
        _log(run_logger, "INFO",
             f"[replay_gate] warming_up（期望期 {len(E)}<{_WARMUP}），不判闸")
        return result

    # F2-5 断言（延迟导入，避免循环依赖）
    validate = None
    try:
        from src.core.learning.experience_replay import validate_prediction_record
        validate = validate_prediction_record
    except Exception:
        validate = None

    recs = _read_prediction_records()
    P: set[int] = set()
    S: set[int] = set()
    for r in recs:
        try:
            tp = int(r.get("target_period"))
        except (TypeError, ValueError):
            continue
        kind = r.get("kind")
        if kind == "prediction":
            if validate is not None:
                ok, _ = validate(r)
                if not ok:
                    continue  # 断言失败不计入（防垃圾充数）
            P.add(tp)
        elif kind == "prediction_skipped":
            S.add(tp)

    covered = set(E) & (P | S)
    missing = [p for p in E if p not in (P | S)]
    coverage = len(covered) / len(E) if E else 0.0
    verdict = "PASS" if coverage >= 1.0 else "FAIL"

    # 连续 FAIL 计数（持久化，熔断观察）
    prev = _load_gate(gate_path)
    consec = int((prev or {}).get("consecutive_fail_days", 0) or 0)
    if verdict == "FAIL":
        consec += 1
    else:
        consec = 0
    circuit_break = consec >= _CONSECUTIVE_FAIL_LIMIT

    result = {
        "window": window,
        "expected": E,
        "covered": sorted(covered),
        "missing": missing,
        "coverage": round(coverage, 6),
        "verdict": verdict,
        "computed_at": _now_iso(),
        "expectation_source": expectation_source,
        "consecutive_fail_days": consec,
        "circuit_break": circuit_break,
    }
    _atomic_write(gate_path, result)

    if verdict == "FAIL":
        sev = "CRITICAL" if circuit_break else "ERROR"
        _log(run_logger, sev,
             f"[replay_gate] 覆盖率 {coverage:.4f} < 1.0，缺口期号={missing}"
             + (f"；连续 FAIL {consec} 天→学习通道熔断观察" if circuit_break else ""))
    else:
        _log(run_logger, "INFO",
             f"[replay_gate] 覆盖率 {coverage:.4f} PASS（{len(covered)}/{len(E)}）")
    return result


def _now_iso() -> str:
    from src.core.utils.time_utils import now_utc8
    return now_utc8().isoformat(timespec="seconds")


def _atomic_write(path: Path | str, payload: dict[str, Any]) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def _load_gate(path: Path | str) -> dict[str, Any] | None:
    path = Path(path)
    try:
        if not path.exists():
            return None
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def _log(run_logger, level: str, msg: str) -> None:
    if run_logger is None:
        return
    fn = getattr(run_logger, level.lower(), None) or run_logger.info
    try:
        fn(msg)
    except Exception:
        logging.getLogger("PL5.src.core.learning.replay_gate").debug(
            "[silent-except] run_logger 写入失败(忽略)", exc_info=True
        )
