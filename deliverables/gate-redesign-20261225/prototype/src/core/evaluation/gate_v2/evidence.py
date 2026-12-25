"""证据累积：把「一次判定」变成「跨轮次的状态机」。

## 为什么需要它

旧门控每次运行都是**无状态**的：``proper_scoring_gate.summarize`` 只吃当次窗口的
``(n, ΣΔ, ΣΔ²)``，``regime_policy`` 的状态要调用方自己传。于是"证据不足"这个结论
无法跨轮累积，每晚都从同一个欠功效的点重新开始，永远不会走到能判定的样本量。

本模块提供两件东西：

* ``EvidenceAccumulator``：把逐期/逐位置样本累加成 ``(n, ΣΔ, ΣΔ²)``，并能按窗口
  切分（供落地轨的"窗口一致"检查）；纯内存、可序列化、可合并（跨进程续跑）。
* ``Ledger``：append-only JSONL 台账，记录每次 ``Decision``。``open_items()`` 返回
  仍处于 ``INCONCLUSIVE`` 的主张及其所需样本量——这就是"证据累积"的落地形式：
  下一次只需把新样本喂进去，而不是重新发明一套检验。

O-8 纪律：所有写入路径由调用方显式给出（默认不落到 ``data/`` 或 ``models/``）。
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

SCHEMA_VERSION = 2


@dataclass
class EvidenceAccumulator:
    """逐样本 ΔNLL 的累加器（与 ``proper_scoring_gate`` 的矩口径逐位一致）。"""

    n: int = 0
    delta_sum: float = 0.0
    delta_sq_sum: float = 0.0
    windows: list[dict[str, float]] = field(default_factory=list)
    _current: dict[str, float] | None = None

    def add(self, delta: float | None) -> None:
        """累加一个样本；``None``/非有限值跳过（不补 0，避免污染均值）。"""
        if delta is None:
            return
        d = float(delta)
        if not math.isfinite(d):
            return
        self.n += 1
        self.delta_sum += d
        self.delta_sq_sum += d * d
        if self._current is not None:
            self._current["n"] += 1
            self._current["delta_sum"] += d

    def add_many(self, deltas: Iterable[float | None]) -> None:
        for d in deltas:
            self.add(d)

    def begin_window(self) -> None:
        """开始一个新窗口（用于落地轨的窗口一致性检查）。"""
        self._current = {"n": 0.0, "delta_sum": 0.0}

    def end_window(self) -> None:
        """结束当前窗口；样本数为 0 的窗口不记录。"""
        if self._current is not None and self._current["n"] > 0:
            self.windows.append(dict(self._current))
        self._current = None

    def merge(self, other: EvidenceAccumulator) -> EvidenceAccumulator:
        """合并另一个累加器（跨进程续跑）。"""
        self.n += int(other.n)
        self.delta_sum += float(other.delta_sum)
        self.delta_sq_sum += float(other.delta_sq_sum)
        self.windows.extend(dict(w) for w in other.windows)
        return self

    def to_evidence(self, **extra: Any) -> dict[str, Any]:
        """转成各判据模块可直接消费的 ``evidence`` 字典。"""
        out: dict[str, Any] = {
            "n": int(self.n),
            "delta_sum": float(self.delta_sum),
            "delta_sq_sum": float(self.delta_sq_sum),
        }
        if self.windows:
            out["windows"] = [dict(w) for w in self.windows]
        out.update(extra)
        return out

    def to_dict(self) -> dict[str, Any]:
        return {
            "n": int(self.n),
            "delta_sum": float(self.delta_sum),
            "delta_sq_sum": float(self.delta_sq_sum),
            "windows": [dict(w) for w in self.windows],
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> EvidenceAccumulator:
        return cls(
            n=int(raw.get("n") or 0),
            delta_sum=float(raw.get("delta_sum") or 0.0),
            delta_sq_sum=float(raw.get("delta_sq_sum") or 0.0),
            windows=[dict(w) for w in (raw.get("windows") or [])],
        )


class Ledger:
    """append-only 判定台账（JSONL）。只做 I/O，不做判定。"""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)

    def append(self, record: dict[str, Any]) -> dict[str, Any]:
        """追加一条记录（自动补 ``schema``）。返回写入的完整记录。"""
        row = {"schema": SCHEMA_VERSION, **record}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
        return row

    def append_decision(self, decision: Any, **extra: Any) -> dict[str, Any]:
        """写入一个 ``Decision``（或其 ``to_dict()`` 结果）。"""
        payload = decision.to_dict() if hasattr(decision, "to_dict") else dict(decision)
        return self.append({**payload, **extra})

    def load(self) -> list[dict[str, Any]]:
        if not self.path.exists():
            return []
        rows = []
        for line in self.path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError:
                continue
        return rows

    def open_items(self) -> list[dict[str, Any]]:
        """仍未判定的主张：取其最后一次判定为 ``INCONCLUSIVE`` 的记录。"""
        last: dict[str, dict[str, Any]] = {}
        for row in self.load():
            cid = row.get("claim_id")
            if cid:
                last[str(cid)] = row
        return [r for r in last.values() if str(r.get("verdict")) == "INCONCLUSIVE"]

    def latest(self, claim_id: str) -> dict[str, Any] | None:
        out = None
        for row in self.load():
            if row.get("claim_id") == claim_id:
                out = row
        return out


__all__ = ["EvidenceAccumulator", "Ledger", "SCHEMA_VERSION"]
