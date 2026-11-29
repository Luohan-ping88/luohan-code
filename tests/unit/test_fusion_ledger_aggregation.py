"""融合台账 ``weight_mutations`` 聚合表示的不变量。

背景（2026-11-14 实证）：``evaluate`` 每个周期对 5 个位置各写一条台账，而
``ArbitrationLedger._mutations`` 按设计在**整个周期内累积**（不被各位置写盘抽干）。
若每条台账都全量导出该缓冲区，则总量随 predict 次数呈 **O(N²)**：

    单周期 185 条台账 → 末条携带 3604 条 mutation（regret 1802 + experience_replay 1802）
    → 单条 783 KB、单日 68 MB（前一日仅 6 MB）

本组测试锁住三件事：
  1. 聚合对 A2 判据**无损**（``sum(count) == 原始条数``）；
  2. ``applied_count`` 仍是**累计真实施加次数**，不因聚合而缩水；
  3. 落盘体积**有界**（唯一键数级，不是次数级），防止有人把聚合改回去。
"""

from __future__ import annotations

import json

import numpy as np
import pytest

from src.core.fusion.weight_arbiter import (
    ArbitrationDecision,
    _aggregate_mutations,
    _uniq_mutations_by_source,
)

# 【2026-11-14】不手抄行号，也不抄表：直接调生产解析器（按日志原文定位）。
# 演进：硬编码 2505/2586 → import 生产表 → 现改调 resolve_*，彻底无副本。
from src.core.fusion.ledger import resolve_mutation_source_lines  # noqa: E402

#: 解析一次即可（宿源码在本测试进程内不变；生产侧同样带进程内缓存）。
LINES: dict[str, str] = resolve_mutation_source_lines()


def _mut(source: str, delta: float, at: str) -> dict:
    return {
        "source": source,
        "delta_linf": delta,
        "from_line": LINES.get(source),
        "applied_log": f"[dynamic_weights] 应用 {source} 权重",
        "at": at,
    }


def _realistic(n_round: int = 1802) -> list[dict]:
    """复刻 2026-11-14 真实形状：每轮 regret+replay 各 1 条，regret 前 20 轮 delta 不同。"""
    out: list[dict] = []
    for i in range(n_round):
        d_regret = 0.057345 if i < 20 else 0.026348
        out.append(_mut("regret", d_regret, f"2026-11-14T00:13:46.{i:06d}+08:00"))
        out.append(_mut("experience_replay", 0.026348, f"2026-11-14T00:13:46.{i:06d}+08:00"))
    return out


def _decision() -> ArbitrationDecision:
    return ArbitrationDecision(
        final_weights=np.array([0.28, 0.08, 0.08, 0.14, 0.16, 0.26]),
        mode="strategy_override",
        anchor_source="strategy_weights",
        bit_identical_to_anchor=True,
    )


class TestAggregateMutations:
    def test_merges_identical_keys(self):
        rows = [_mut("regret", 0.05, "t1"), _mut("regret", 0.05, "t2"), _mut("regret", 0.05, "t3")]
        agg = _aggregate_mutations(rows)
        assert len(agg) == 1
        assert agg[0]["count"] == 3

    def test_splits_when_delta_changes(self):
        rows = [_mut("regret", 0.05, "t1"), _mut("regret", 0.09, "t2")]
        agg = _aggregate_mutations(rows)
        assert [a["delta_linf"] for a in agg] == [0.05, 0.09]
        assert all(a["count"] == 1 for a in agg)

    def test_splits_when_source_differs(self):
        rows = [_mut("regret", 0.05, "t1"), _mut("experience_replay", 0.05, "t2")]
        assert len(_aggregate_mutations(rows)) == 2

    def test_preserves_total_count(self):
        rows = _realistic()
        agg = _aggregate_mutations(rows)
        assert sum(a["count"] for a in agg) == len(rows)

    def test_keeps_first_and_last_timestamp(self):
        rows = [_mut("regret", 0.05, "t1"), _mut("regret", 0.05, "t2"), _mut("regret", 0.05, "t3")]
        agg = _aggregate_mutations(rows)
        assert agg[0]["first_at"] == "t1"
        assert agg[0]["last_at"] == "t3"

    def test_preserves_first_seen_order(self):
        rows = [_mut("experience_replay", 0.05, "t1"), _mut("regret", 0.05, "t2")]
        assert [a["source"] for a in _aggregate_mutations(rows)] == ["experience_replay", "regret"]

    def test_empty_input(self):
        assert _aggregate_mutations([]) == []

    def test_real_shape_collapses_to_three(self):
        """真实形状（regret 两段 delta + replay 一段）应收敛为 3 条。"""
        agg = _aggregate_mutations(_realistic())
        assert len(agg) == 3
        assert {a["source"] for a in agg} == {"regret", "experience_replay"}


class TestUniqBySource:
    def test_keeps_first_occurrence_only(self):
        rows = [_mut("regret", 0.05, "t1"), _mut("regret", 0.09, "t2")]
        uniq = _uniq_mutations_by_source(rows)
        assert len(uniq) == 1
        assert uniq[0]["delta_linf"] == 0.05

    def test_preserves_order(self):
        rows = [_mut("experience_replay", 0.05, "t1"), _mut("regret", 0.05, "t2")]
        assert [m["source"] for m in _uniq_mutations_by_source(rows)] == [
            "experience_replay",
            "regret",
        ]


class TestLedgerRecordBounded:
    def test_applied_count_keeps_raw_total(self):
        """回归锁：``applied_count`` 是累计真实施加次数，不得等于聚合后条数。"""
        rows = _realistic()
        rec = _decision().to_ledger_record("2026-11-14", None, "wan", mutations=rows)
        assert rec["a2_invariant"]["applied_count"] == len(rows) == 3604
        assert rec["mutation_count_total"] == 3604
        assert len(rec["weight_mutations"]) == 3

    def test_mutate_sources_deduped_with_counts(self):
        rows = _realistic()
        rec = _decision().to_ledger_record("2026-11-14", None, "wan", mutations=rows)
        a2 = rec["a2_invariant"]
        assert a2["mutate_sources"] == ["regret", "experience_replay"]
        assert a2["mutation_source_counts"] == {"regret": 1802, "experience_replay": 1802}

    def test_payload_stays_bounded(self):
        """防回退：3604 条原始输入必须压到 KB 级，否则 O(N²) 会重新出现。"""
        rows = _realistic()
        rec = _decision().to_ledger_record("2026-11-14", None, "wan", mutations=rows)
        payload = len(json.dumps(rec["weight_mutations"], ensure_ascii=False))
        a2_payload = len(json.dumps(rec["a2_invariant"], ensure_ascii=False))
        assert payload < 2000, f"weight_mutations 膨胀到 {payload}B"
        assert a2_payload < 500, f"a2_invariant 膨胀到 {a2_payload}B"
        # 哨兵：若有人把聚合去掉，这里会是 72 万字节、断言必然失败
        assert len(json.dumps(rows, ensure_ascii=False)) > 600_000

    def test_total_is_zero_when_no_mutation(self):
        rec = _decision().to_ledger_record("2026-11-14", None, "wan", mutations=[])
        assert rec["weight_mutations"] == []
        assert rec["mutation_count_total"] == 0
        assert rec["a2_invariant"]["applied_count"] == 0
        assert rec["a2_invariant"]["mutate_sources"] == []


@pytest.mark.parametrize("n", [1, 2, 5, 20])
def test_aggregate_length_bounded_for_small_n(n):
    """次数少时条数不超过唯一键数（regret 单段 delta ⇒ 2 条）。"""
    assert len(_aggregate_mutations(_realistic(n_round=n))) <= 3


def test_aggregate_length_plateaus_at_unique_keys():
    """核心性质：条数封顶于唯一键数，**不随施加次数增长**。"""
    small = len(_aggregate_mutations(_realistic(n_round=200)))
    large = len(_aggregate_mutations(_realistic(n_round=1802)))
    assert small == large == 3
