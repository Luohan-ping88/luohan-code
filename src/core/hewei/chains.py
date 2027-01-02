"""链状态机与生命周期（SPEC §2.4 / §3 / §8.2 / §10）。

铁律（最高优先级，SPEC §1）：
1. **中断即销毁，永不复活**：链一旦判中断即永久作废并进入死链归档；
   同一形态/组合此后再生，属全新独立链，从 C=1 重新计数，与死链无继承、无记忆。
2. **死链不拼接、不复用、不计入共振**。
3. 同一时刻每个「组合 + 形态 + 间隔」至多 1 条活跃链（分层统计的天然粒度）。

关于既定间隔 d（SPEC §2.3 / §3.3 / §11 实例 5 的一致性读法）：
- 链成员只在「到期期」（距链尾成员恰好 d 期）参与形态推进判定；
- 到期之前的空档期不属于该链，既不贡献成员、也不判中断（实例 5：300/303/306/309，d=3）；
- 到期期值不符 → 「值不符」中断；到期期缺失导致期号差 > d → 「间隔不符」中断；
- d=1 时本实现与 SPEC §8.2 伪代码逐条等价（伪代码即 d=1 特例）。
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field

from src.core.hewei.params import HeWeiParams
from src.core.hewei.tails import advance_ok, next_tail, resolve_tail

ACTIVE = "active"
DEAD = "dead"

EV_BIRTH = "birth"
EV_GROWTH = "growth"
EV_NEAR_EXTREME = "near_extreme"
EV_DEATH = "death"


def variety_key(combo_id: str, shape: str, gap: int) -> str:
    """极值分层键：形态 + 间隔密度 + 组合（SPEC §4.3 分层统计）。"""
    return f"{combo_id}|{shape}|d{gap}"


@dataclass
class Chain:
    """一条有生命周期的链（SPEC §2.4）。"""

    chain_id: str
    combo_id: str
    shape: str
    gap: int
    members: list[tuple[int, int]] = field(default_factory=list)  # [(期号, 和尾)]
    state: str = ACTIVE
    death_issue: int | None = None
    death_reason: str = ""
    near_extreme_issues: list[int] = field(default_factory=list)
    segment: str = "train"  # train / validation（仅用于追溯，不影响判定）

    # ── 派生属性 ─────────────────────────────────────────────
    @property
    def C(self) -> int:
        """当前连续次数 = 成员数。"""
        return len(self.members)

    @property
    def peak(self) -> int:
        """峰值连续次数（链内取最大，跨链不拼接）。"""
        return len(self.members)

    @property
    def birth_issue(self) -> int:
        return self.members[0][0]

    @property
    def last_issue(self) -> int:
        return self.members[-1][0]

    @property
    def last_tail(self) -> int:
        return self.members[-1][1]

    @property
    def is_active(self) -> bool:
        return self.state == ACTIVE

    def add(self, issue: int, tail_value: int) -> None:
        self.members.append((issue, tail_value))

    def kill(self, issue: int, reason: str) -> None:
        self.state = DEAD
        self.death_issue = issue
        self.death_reason = reason

    def due_at(self, issue: int) -> bool:
        """目标期是否为该链的到期期（既定间隔 d）。"""
        return self.is_active and self.last_issue + self.gap == issue

    def to_log(self, extreme: int | None = None, reliable: bool | None = None) -> dict:
        """SPEC §10.1 日志字段（另附组合/间隔，便于分层追溯）。"""
        if self.is_active:
            if extreme is None or reliable is False:
                note = f"C={self.C}，极值未通过稳健验证，不参与中断判定"
            elif self.near_extreme_issues:
                note = f"C={self.C}，E={extreme}，已逼近极值"
            else:
                note = f"C={self.C}，E={extreme}，未逼近极值"
            death_issue: object = "active"
        else:
            note = self.death_reason or "中断销毁"
            death_issue = self.death_issue
        return {
            "chain_id": self.chain_id,
            "combo_id": self.combo_id,
            "shape": self.shape,
            "gap": self.gap,
            "birth_issue": self.birth_issue,
            "members": [f"{i}:{t}" for i, t in self.members],
            "peak": self.peak,
            "death_issue": death_issue,
            "status": self.state,
            "near_extreme": bool(self.near_extreme_issues),
            "segment": self.segment,
            "note": note,
        }


class VarietyTracker:
    """单个「组合 + 形态 + 间隔」的链状态机（SPEC §8.2）。"""

    def __init__(
        self,
        combo_id: str,
        shape: str,
        gap: int,
        *,
        value_mismatch: bool = True,
        gap_mismatch: bool = True,
        id_prefix: str = "C",
    ) -> None:
        self.combo_id = combo_id
        self.shape = shape
        self.gap = gap
        self.value_mismatch = value_mismatch
        self.gap_mismatch = gap_mismatch
        self.id_prefix = id_prefix
        self.active: Chain | None = None
        self.dead: list[Chain] = []
        self._seq = 0
        self.threshold_fn: Callable[[int], int] | None = None
        self.extreme: int | None = None

    # ── 内部 ─────────────────────────────────────────────────
    def _next_id(self) -> str:
        self._seq += 1
        return f"{self.id_prefix}-{self._seq:04d}"

    def _birth(self, issue: int, tail_value: int, segment: str) -> Chain:
        chain = Chain(
            chain_id=self._next_id(),
            combo_id=self.combo_id,
            shape=self.shape,
            gap=self.gap,
            members=[(issue, tail_value)],
            segment=segment,
        )
        self.active = chain
        return chain

    def _threshold(self) -> int | None:
        if self.threshold_fn is None or self.extreme is None:
            return None
        return self.threshold_fn(self.extreme)

    def _mark_near_extreme(self, chain: Chain, issue: int, events: list[dict]) -> None:
        limit = self._threshold()
        if limit is None or chain.C < limit:
            return
        chain.near_extreme_issues.append(issue)
        events.append(
            {
                "type": EV_NEAR_EXTREME,
                "chain_id": chain.chain_id,
                "issue": issue,
                "C": chain.C,
                "threshold": limit,
                "extreme": self.extreme,
            }
        )

    # ── 状态机 ───────────────────────────────────────────────
    def on_period(self, issue: int, tail_value: int, *, segment: str = "train") -> list[dict]:
        """喂入一期的和尾，返回本期事件（诞生/成长/逼近极值/中断）。"""
        events: list[dict] = []
        active = self.active
        if active is None or not active.is_active:
            chain = self._birth(issue, tail_value, segment)
            events.append({"type": EV_BIRTH, "chain_id": chain.chain_id, "issue": issue})
            self._mark_near_extreme(chain, issue, events)
            return events

        gap = issue - active.last_issue
        if gap < self.gap:
            # 未到既定间隔：本期不属于该链，既不贡献成员也不判中断。
            return events

        value_ok = advance_ok(self.shape, active.last_tail, tail_value)
        gap_ok = gap == self.gap

        if value_ok and gap_ok:
            active.add(issue, tail_value)
            events.append(
                {
                    "type": EV_GROWTH,
                    "chain_id": active.chain_id,
                    "issue": issue,
                    "C": active.C,
                }
            )
            self._mark_near_extreme(active, issue, events)
            return events

        # ── 中断：满足任一判据即销毁（SPEC §3.3）──
        next_chain = self._birth(issue, tail_value, segment)
        reason = self._death_reason(active, issue, tail_value, gap, gap_ok)
        active.kill(issue, reason)
        self.dead.append(active)
        self.active = next_chain
        events.append(
            {
                "type": EV_DEATH,
                "chain_id": active.chain_id,
                "issue": issue,
                "peak": active.peak,
                "reason": reason,
            }
        )
        events.append({"type": EV_BIRTH, "chain_id": next_chain.chain_id, "issue": issue})
        self._mark_near_extreme(next_chain, issue, events)
        return events

    def _death_reason(
        self,
        chain: Chain,
        issue: int,
        tail_value: int,
        gap: int,
        gap_ok: bool,
    ) -> str:
        if not gap_ok and self.gap_mismatch:
            return (
                f"{issue}期与链尾{chain.last_issue}期期号差{gap}≠既定间隔{self.gap}，"
                f"间隔不符，中断销毁；后续再出{tail_value}为新链"
            )
        expected = next_tail(self.shape, chain.last_tail)
        return (
            f"{issue}期和尾{tail_value}，值不符（应{expected}），中断销毁；"
            f"后续再出{tail_value}为新链"
        )

    def active_due_at(self, issue: int) -> bool:
        return bool(self.active and self.active.due_at(issue))

    def finalize(self) -> None:
        """区间收尾：活跃链保持 active（未中断就是未中断，不做任何"补死"）。"""


class ChainManager:
    """全部形态分层的链管理器：逐期喂数据、按目标期产出「逼近极值」信号。"""

    def __init__(self, params: HeWeiParams) -> None:
        self.params = params
        self.trackers: dict[str, VarietyTracker] = {}
        self._combos = {c.combo_id: c for c in params.combos}
        self._combo_positions = {c.combo_id: c.positions for c in params.combos}
        for idx, combo in enumerate(params.combos):
            for shape in params.shapes:
                key = variety_key(combo.combo_id, shape, params.gap)
                self.trackers[key] = VarietyTracker(
                    combo.combo_id,
                    shape,
                    params.gap,
                    value_mismatch=params.death_value_mismatch,
                    gap_mismatch=params.death_gap_mismatch,
                    id_prefix=f"C{idx:02d}",
                )
        self.missing_tail_count = 0

    # ── 逐期推进 ─────────────────────────────────────────────
    def feed(self, issue: int, index: Mapping[int, Sequence[int]], *, segment: str) -> list[dict]:
        """把所有形态分层的和尾喂入状态机（组合被引用期缺失则跳过该层，不填补）。"""
        events: list[dict] = []
        for tracker in self.trackers.values():
            combo = self._combos[tracker.combo_id]
            tail_value = resolve_tail(issue, index, combo)
            if tail_value is None:
                self.missing_tail_count += 1
                continue
            events.extend(tracker.on_period(issue, tail_value, segment=segment))
        return events

    def bind_extremes(self, extremes: Mapping[str, Mapping]) -> None:
        """把已冻结极值绑定到各层（只有 reliable 的层才允许进入中断判定，SPEC §4.5）。"""
        for key, tracker in self.trackers.items():
            info = extremes.get(key) or {}
            if info.get("reliable") and info.get("E") is not None:
                tracker.extreme = int(info["E"])
                tracker.threshold_fn = self.params.threshold
            else:
                tracker.extreme = None
                tracker.threshold_fn = None

    # ── 查询 ─────────────────────────────────────────────────
    def dead_chains(self) -> list[Chain]:
        out: list[Chain] = []
        for tracker in self.trackers.values():
            out.extend(tracker.dead)
        return out

    def active_chains(self) -> list[Chain]:
        return [t.active for t in self.trackers.values() if t.active is not None]

    def signals_for(self, issue: int, extremes: Mapping[str, Mapping]) -> list[dict]:
        """目标期的「逼近极值 → 即将中断」信号（死链自然不在活跃集合内）。"""
        signals: list[dict] = []
        for key, tracker in self.trackers.items():
            chain = tracker.active
            if chain is None or not chain.is_active:
                continue
            info = extremes.get(key) or {}
            if not info.get("reliable") or info.get("E") is None:
                continue
            due = chain.last_issue + chain.gap
            if not (due <= issue < due + self.params.due_horizon):
                continue
            limit = self.params.threshold(int(info["E"]))
            if chain.C < limit:
                continue
            target = next_tail(chain.shape, chain.last_tail)
            if target is None:
                continue
            signals.append(
                {
                    "variety": key,
                    "combo_id": chain.combo_id,
                    "shape": chain.shape,
                    "gap": chain.gap,
                    "chain_id": chain.chain_id,
                    "C": chain.C,
                    "E": int(info["E"]),
                    "threshold": limit,
                    "target_tail": target,
                    "positions": list(self._combo_positions.get(chain.combo_id, ())),
                    "last_issue": chain.last_issue,
                }
            )
        return signals

    def resonance(self, min_members: int = 1) -> dict[str, int]:
        """多链共振（SPEC §8.5）：成员和尾包含该值的**活跃链条数**；死链不计。

        严格对齐伪代码 ``sum(1 for c in active_chains if target_tail in c.tail_list)``：
        同一条链重复出现同值只计 1 条，不做成员计数累加。
        """
        counts: dict[int, int] = {}
        for chain in self.active_chains():
            if not chain.is_active or chain.C < max(1, min_members):
                continue
            for value in sorted({value for _issue, value in chain.members}):
                counts[value] = counts.get(value, 0) + 1
        return {str(k): v for k, v in sorted(counts.items())}

    def lifecycle_log(self, extremes: Mapping[str, Mapping] | None = None) -> list[dict]:
        """全量链生命周期日志（诞生 → 峰值 → 中断 → 是否作废，SPEC §10）。"""
        extremes = extremes or {}
        out: list[dict] = []
        for key, tracker in self.trackers.items():
            info = extremes.get(key) or {}
            extreme = info.get("E")
            reliable = info.get("reliable")
            for chain in tracker.dead:
                out.append(chain.to_log(extreme=extreme, reliable=reliable))
            if tracker.active is not None:
                out.append(tracker.active.to_log(extreme=extreme, reliable=reliable))
        out.sort(key=lambda item: (item["birth_issue"], item["chain_id"]))
        return out
