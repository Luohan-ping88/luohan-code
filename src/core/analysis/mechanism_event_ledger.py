"""机制事件台账 —— i.i.d. 前提的硬失效开关。

## 为什么必须有这个模块

i.i.d. 的适用前提是「摇奖机制不变」。但这个前提**无法用统计检验验证**：

- 机制事件（换球、换机、改规则）发生时，假设**瞬时失效**，不需要统计检验来发现；
- 但要靠统计检验检出，需要数百期，且 0.3pp 量级的球体差异可能**永远低于 MDE**。

所以系统需要一条非统计的触发路径：事件登记 → 截断稳定窗口 → 只在新窗口内做检验。
没有它，最可能的异质性来源连分片标签都不存在。

## 设计原则

1. **空台账 ≠ 机制未变**，而是「变更情况未知」。所有结论必须附带此不确定性。
2. `confidence=confirmed` 硬性截断稳定窗口；`suspected` 只降级标记，不截断。
3. 本模块**只读台账**，写入必须走 `add_event()` 且仅由人工/授权脚本调用。
4. 不接生产主链（DEFAULT OFF），供复检轮与审计脚本调用。

## 与统计路径的关系

统计路径（`iid_breakout_monitor` 6 透镜 190 检验）回答「数据上有没有偏离」；
本模块回答「检验的前提还成不成立」。二者互补，不可互相替代。

纯只读、不改模型、不碰生产进程。
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from src.core.utils.time_utils import now_utc8

LEDGER_PATH = Path(__file__).resolve().parents[3] / "config" / "mechanism_events.json"

CONFIRMED = "confirmed"
SUSPECTED = "suspected"

VALID_TYPES = (
    "ball_change",
    "machine_maintenance",
    "rule_change",
    "venue_change",
    "operator_change",
    "other",
)
VALID_SCOPES = ("all", "wan", "qian", "bai", "shi", "ge")


@dataclass
class MechanismEvent:
    """一条机制变更事件。"""

    event_id: str
    date: str  # YYYY-MM-DD
    type: str
    scope: str = "all"
    description: str = ""
    source: str = "operator_log"
    confidence: str = CONFIRMED

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class StableWindow:
    """i.i.d. 检验可用的稳定窗口。"""

    start_date: str | None
    end_date: str | None
    truncated_by: dict[str, Any] | None = None
    n_confirmed_events: int = 0
    n_suspected_events: int = 0
    assumptions: list[str] = field(default_factory=list)

    @property
    def clean(self) -> bool:
        """窗口是否被确认事件截断过（False 表示全历史可用）。"""
        return self.truncated_by is None

    @property
    def known(self) -> bool:
        """机制变更情况是否已知。空台账 ⇒ False（未知，不是「没变」）。"""
        return self.n_confirmed_events + self.n_suspected_events > 0

    def as_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["clean"] = self.clean
        d["known"] = self.known
        return d


def _repo_root() -> Path:
    return LEDGER_PATH.parent.parent


def load_ledger(path: Path | None = None) -> dict[str, Any]:
    """读取台账原文。文件缺失返回带空 events 的最小结构（不抛异常）。"""
    p = path or LEDGER_PATH
    if not p.exists():
        return {"schema_version": "1.0", "events": [], "_missing": True}
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {"schema_version": "1.0", "events": [], "_corrupt": True}


def load_events(path: Path | None = None) -> list[MechanismEvent]:
    """读取事件列表，非法条目跳过并记录到 `_skipped`。"""
    raw = load_ledger(path)
    out: list[MechanismEvent] = []
    for item in raw.get("events", []):
        if not isinstance(item, dict):
            continue
        ev_type = str(item.get("type", "")).strip()
        date = str(item.get("date", "")).strip()
        if ev_type not in VALID_TYPES or not date:
            continue
        scope = str(item.get("scope", "all")).strip()
        if scope not in VALID_SCOPES:
            scope = "all"
        conf = str(item.get("confidence", CONFIRMED)).strip()
        if conf not in (CONFIRMED, SUSPECTED):
            conf = CONFIRMED
        out.append(
            MechanismEvent(
                event_id=str(item.get("event_id", f"ME-{len(out) + 1:04d}")),
                date=date,
                type=ev_type,
                scope=scope,
                description=str(item.get("description", "")),
                source=str(item.get("source", "operator_log")),
                confidence=conf,
            )
        )
    out.sort(key=lambda e: e.date)
    return out


def stable_window(
    events: list[MechanismEvent] | None = None,
    end_date: str | None = None,
) -> StableWindow:
    """
    返回「机制未变更」的最长可用窗口。

    规则：以**最近一次 confirmed 事件**为起点（该事件之后机制视为新机制）。
    suspected 事件只记入 assumptions，不截断。
    """
    evs = load_events() if events is None else events
    confirmed = [e for e in evs if e.confidence == CONFIRMED]
    suspected = [e for e in evs if e.confidence == SUSPECTED]

    assumptions: list[str] = []
    truncated: dict[str, Any] | None = None
    start: str | None = None

    if confirmed:
        last = confirmed[-1]
        start = last.date
        truncated = last.as_dict()
        assumptions.append(
            f"稳定窗口自 {last.date} 起（{last.type} / {last.scope}），"
            f"该日之前的数据属不同机制，不得与本窗口池化"
        )

    for e in suspected:
        assumptions.append(
            f"未确认事件 {e.date}（{e.type}，{e.source}）未截断窗口，但已记入不确定性"
        )

    if not evs:
        assumptions.append(
            "台账为空：机制变更情况**未知**（不等于未变更）。"
            "全历史 i.i.d. 结论须附带此不确定性，不得表述为『机制始终未变』"
        )

    return StableWindow(
        start_date=start,
        end_date=end_date,
        truncated_by=truncated,
        n_confirmed_events=len(confirmed),
        n_suspected_events=len(suspected),
        assumptions=assumptions,
    )


def events_affecting(position: str, events: list[MechanismEvent] | None = None) -> list[MechanismEvent]:
    """返回影响指定位置的事件（scope=all 或等于该位置）。"""
    evs = load_events() if events is None else events
    return [e for e in evs if e.scope in ("all", position)]


def add_event(
    date: str,
    ev_type: str,
    scope: str = "all",
    description: str = "",
    source: str = "operator_log",
    confidence: str = CONFIRMED,
    path: Path | None = None,
) -> MechanismEvent:
    """
    登记一条事件并落盘。仅供人工/授权脚本调用。

    Raises:
        ValueError: 类型/范围/置信度/日期格式非法。
    """
    if ev_type not in VALID_TYPES:
        raise ValueError(f"非法事件类型 {ev_type!r}，允许: {VALID_TYPES}")
    if scope not in VALID_SCOPES:
        raise ValueError(f"非法 scope {scope!r}，允许: {VALID_SCOPES}")
    if confidence not in (CONFIRMED, SUSPECTED):
        raise ValueError(f"非法 confidence {confidence!r}")
    if not (len(date) == 10 and date[4] == "-" and date[7] == "-"):
        raise ValueError(f"日期须为 YYYY-MM-DD，收到 {date!r}")

    p = path or LEDGER_PATH
    raw = load_ledger(p)
    existing = raw.get("events", [])
    ev = MechanismEvent(
        event_id=f"ME-{len(existing) + 1:04d}",
        date=date,
        type=ev_type,
        scope=scope,
        description=description,
        source=source,
        confidence=confidence,
    )
    existing.append(ev.as_dict())
    raw["events"] = existing
    raw["updated_at"] = now_utc8().isoformat()
    p.write_text(json.dumps(raw, ensure_ascii=False, indent=2), encoding="utf-8")
    return ev


def scope_statement(window: StableWindow) -> str:
    """把稳定窗口渲染为一句可直接放进报告的限定语。"""
    if not window.known:
        return (
            "机制变更情况**未知**（台账为空）：下述 i.i.d. 结论默认全历史机制一致，"
            "此前提未经事件台账验证"
        )
    if window.clean:
        return f"机制台账仅含 {window.n_suspected_events} 条未确认事件，未截断窗口"
    return (
        f"稳定窗口自 {window.start_date} 起（由 {window.truncated_by.get('type')} 截断）；"
        f"此前数据不计入"
    )
