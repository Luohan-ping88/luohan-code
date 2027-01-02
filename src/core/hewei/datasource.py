"""历史数据加载与校验（SPEC §6.1 / §7 步骤 1）。

校验要求：期号递增且唯一、各位数字落在声明范围（0~9）；
缺失或异常期**单独记录、不静默填补**。
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

# PL5 位序：万/千/百/十/个 = P1..P5
DEFAULT_POSITION_COLUMNS: tuple[str, ...] = ("wan", "qian", "bai", "shi", "ge")


@dataclass(frozen=True)
class Period:
    """一期的开奖记录：期号 + 各位数字（P1..Pk）。"""

    issue: int
    digits: tuple[int, ...]


def _coerce_int(value) -> int | None:
    try:
        if value is None:
            return None
        text = str(value).strip()
        if not text or text.lower() in {"nan", "none"}:
            return None
        return int(float(text)) if "." in text else int(text)
    except (TypeError, ValueError):
        return None


def periods_from_rows(
    rows: Iterable[Mapping],
    *,
    n_positions: int = 5,
    position_columns: Sequence[str] = DEFAULT_POSITION_COLUMNS,
) -> tuple[list[Period], list[dict]]:
    """把记录行转成期次序列，并返回异常行清单（异常行被剔除而非填补）。"""
    periods: list[Period] = []
    anomalies: list[dict] = []
    seen: set[int] = set()
    last_issue: int | None = None
    for raw_index, row in enumerate(rows):
        issue = _coerce_int(row.get("period"))
        digits_raw = [row.get(col) for col in position_columns[:n_positions]]
        digits = [_coerce_int(v) for v in digits_raw]
        if issue is None:
            anomalies.append({"row": raw_index, "reason": "期号缺失或非整数", "row_data": dict(row)})
            continue
        if any(d is None or not 0 <= d <= 9 for d in digits):
            anomalies.append({"row": raw_index, "reason": "号码缺失或越界", "issue": issue})
            continue
        if issue in seen:
            anomalies.append({"row": raw_index, "reason": "期号重复", "issue": issue})
            continue
        if last_issue is not None and issue <= last_issue:
            anomalies.append({"row": raw_index, "reason": "期号非递增", "issue": issue})
            continue
        seen.add(issue)
        last_issue = issue
        periods.append(Period(issue=issue, digits=tuple(int(d) for d in digits)))
    return periods, anomalies


def load_periods_from_csv(
    path: Path | str,
    *,
    n_positions: int = 5,
    position_columns: Sequence[str] = DEFAULT_POSITION_COLUMNS,
) -> tuple[list[Period], list[dict]]:
    """从 ``data/processed/pl5_processed.csv`` 同构文件读取历史数据。"""
    import pandas as pd

    df = pd.read_csv(path, dtype={"period": str})
    return periods_from_rows(
        df.to_dict("records"),
        n_positions=n_positions,
        position_columns=position_columns,
    )


def index_by_issue(periods: Sequence[Period]) -> dict[int, tuple[int, ...]]:
    return {p.issue: p.digits for p in periods}
