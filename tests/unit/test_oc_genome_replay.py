#!/usr/bin/env python3
"""test_oc_genome_replay.py — genome 元层健康度离线回放器回归锁。

覆盖（深审缺口③）：
  - fail-closed：span 流缺失 / 只有 start 无 end → 显式 reason + 零回放；
  - 数据卫生：构建期测试残留 task（"t"）排除；
  - 路由模拟语义：ok=False→fallback、wiring gate 缺失→fallback、
    router_priority[0]=observe→degrade 计数；
  - 拓扑差异敏感性：不同 topology 产出不同处置分布（探索目的所在）；
  - coord_latency_ms = duration 真实中位数（非模拟）；
  - score_genome 黑名单闸门兜底 + simulated 全标注；
  - replay_pool 端到端（tmp repo_root，零生产写入）；
  - rejected_proposal_score 诚实置 0 + pending 标注。
"""
import json
from pathlib import Path

import pytest

from src.core.observability.oc_exploration import sample_genomes
from src.core.observability.oc_genome_replay import (
    SCHEMA_VERSION,
    load_span_stream,
    replay_genome,
    replay_pool,
)


def _write_spans(tmp_path: Path, spans: list[dict], name="oc_bus_runtime.jsonl") -> Path:
    p = tmp_path / "logs" / name
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("\n".join(json.dumps(s) for s in spans), encoding="utf-8")
    return p


def _span(task: str, phase: str, ok=None, ms=None) -> dict:
    return {
        "schema_version": "oc.runtime/1.0",
        "ts": 1.0,
        "task": task,
        "phase": phase,
        "ok": ok,
        "duration_ms": ms,
        "correlation_id": f"c-{task}-{phase}",
    }


def test_g1_missing_stream_fail_closed(tmp_path):
    out = load_span_stream(repo_root=tmp_path)
    assert out["present"] is False
    assert "不存在" in out["reason"]
    assert out["events"] == []


def test_g2_test_task_excluded(tmp_path):
    _write_spans(
        tmp_path,
        [
            _span("t", "end", ok=True, ms=1.0),          # 构建期残留 → 排除
            _span("t", "end", ok=False, ms=1.0),
            _span("training", "end", ok=True, ms=5.0),   # 生产 span → 保留
        ],
    )
    out = load_span_stream(repo_root=tmp_path)
    assert out["present"] is True
    assert out["n_excluded"] == 2
    assert [e["task"] for e in out["events"]] == ["training"]


def test_g3_start_only_fail_closed(tmp_path):
    _write_spans(tmp_path, [_span("training", "start"), _span("training", "start")])
    out = load_span_stream(repo_root=tmp_path)
    assert out["present"] is False
    assert "无可回放事件" in out["reason"]


def test_g4_route_semantics(tmp_path):
    """真实 fallback（ok=False / 门缺失）→ stall；gate_depth 期望模型 → degrade。"""
    _write_spans(
        tmp_path,
        [
            _span("training", "end", ok=True, ms=10.0),
            _span("evaluation", "end", ok=False, ms=2.0),
            _span("self_evolve", "end", ok=True, ms=30.0),
        ],
    )
    events = load_span_stream(repo_root=tmp_path)["events"]
    ev_present = {"channels": {"regret": {"present": True}, "signal_gate": {"present": True}}}

    # 拓扑 A：apply 首位（gate_depth=0）→ degrade=0，apply 全可达（画像）
    gA = sample_genomes(n=1, seed=1)[0]
    gA["logic_topology"] = {
        "topology_id": "x", "description": "",
        "gate_wiring": ["signal_gate", "super_learning"],
        "knob_combo": [], "router_priority": ["apply", "observe", "fallback"],
    }
    outA = replay_genome(gA, events, ev_present)
    rpA = outA["meta_health"]["replay"]
    assert rpA["real_dispositions"]["fallback"] == 1      # ok=False 那条（真实）
    assert rpA["real_dispositions"]["neutral"] == 2       # 其余不逐事件分派（诚实）
    assert rpA["gate_depth"] == 0
    assert outA["meta_health"]["raw"]["degrade_rate"] == 0.0
    assert rpA["apply_reachability"] == 1.0

    # 拓扑 B：apply 位次 2（gate_depth=2）→ degrade = 1 - 1/3 = 2/3
    gB = dict(gA)
    gB["logic_topology"] = dict(gA["logic_topology"], router_priority=["fallback", "observe", "apply"])
    outB = replay_genome(gB, events, ev_present)
    assert outB["meta_health"]["raw"]["degrade_rate"] == pytest.approx(1.0 - 1.0 / 3.0)

    # 拓扑 C：wiring 引用**明确缺失**的门（证据 present=False）→ 真实 stall 全计
    # （证据未覆盖的门默认 present=True 不惩罚——保守中性，见 replay 审计节 gates_present）
    gC = dict(gA)
    gC["logic_topology"] = dict(
        gA["logic_topology"],
        gate_wiring=["signal_gate", "orientation_head"],
        router_priority=["apply", "observe", "fallback"],
    )
    ev_missing = {"channels": {"regret": {"present": True}, "orientation_head": {"present": False}}}
    outC = replay_genome(gC, events, ev_missing)
    assert outC["meta_health"]["raw"]["stall_rate"] == 1.0  # 门缺失 → 保守空转（真实）

    # 拓扑 D：apply 不在优先序中 → 永不可达（degrade=1.0）
    gD = dict(gA)
    gD["logic_topology"] = dict(gA["logic_topology"], router_priority=["fallback", "observe"])
    outD = replay_genome(gD, events, ev_present)
    assert outD["meta_health"]["raw"]["degrade_rate"] == 1.0
    assert outD["meta_health"]["replay"]["gate_depth"] is None


def test_g5_topology_sensitivity(tmp_path):
    """不同 topology（gate_depth 差异）对同一事件流产出不同得分（探索目的：可区分）。"""
    _write_spans(tmp_path, [_span("training", "end", ok=True, ms=10.0)])
    events = load_span_stream(repo_root=tmp_path)["events"]
    g = sample_genomes(n=1, seed=1)[0]
    scores = []
    for pos in (0, 1, 3):
        prio = ["fallback", "observe", "gray", "review"]
        prio.insert(pos, "apply")
        g2 = dict(g)
        g2["logic_topology"] = {
            "topology_id": f"topo-pos{pos}", "description": "",
            "gate_wiring": ["signal_gate"], "knob_combo": [], "router_priority": prio,
        }
        out = replay_genome(g2, events, None)
        scores.append(out["meta_health"]["score"])
    assert len(set(scores)) == 3              # 三种 gate_depth 三种得分
    assert scores[0] > scores[1] > scores[2]  # apply 越靠前（守门链越短）得分越高


def test_g6_coord_latency_real_median(tmp_path):
    _write_spans(
        tmp_path,
        [
            _span("a", "end", ok=True, ms=10.0),
            _span("b", "end", ok=True, ms=100.0),
            _span("c", "end", ok=True, ms=20.0),
        ],
    )
    events = load_span_stream(repo_root=tmp_path)["events"]
    g = sample_genomes(n=1, seed=1)[0]
    out = replay_genome(g, events, None)
    assert out["meta_health"]["raw"]["coord_latency_ms"] == 20.0  # median(10,100,20)
    assert out["meta_health"]["replay"]["simulated"] is True      # 路由分布=模拟
    assert out["status"] == "scored"


def test_g7_rejected_proposal_honest_pending(tmp_path):
    _write_spans(tmp_path, [_span("training", "end", ok=True, ms=1.0)])
    events = load_span_stream(repo_root=tmp_path)["events"]
    g = sample_genomes(n=1, seed=1)[0]
    out = replay_genome(g, events, None)
    assert out["meta_health"]["raw"]["rejected_proposal_score"] == 0.0
    assert out["meta_health"]["replay"]["rejected_proposal_pending"] is True


def test_g8_replay_pool_end_to_end(tmp_path):
    _write_spans(
        tmp_path,
        [_span("training", "end", ok=True, ms=5.0), _span("t", "end", ok=True, ms=0.1)],
    )
    genomes = sample_genomes(n=3, seed=42)
    out = replay_pool(genomes=genomes, repo_root=tmp_path, flush=True)
    assert out["stream_present"] is True
    assert out["n_events"] == 1 and out["n_excluded_test_spans"] == 1
    assert out["n_replayed"] == 3 and out["flushed"] is True
    pool_file = tmp_path / "logs" / "oc_decisions" / "genomes.json"
    data = json.loads(pool_file.read_text(encoding="utf-8"))
    for g in data["genomes"]:
        assert g["status"] == "scored"
        assert "replay" in g["meta_health"]
        assert g["meta_health"]["replay"]["schema_version"] == SCHEMA_VERSION


def test_g9_replay_pool_no_stream_zero_replay(tmp_path):
    genomes = sample_genomes(n=2, seed=1)
    out = replay_pool(genomes=genomes, repo_root=tmp_path, flush=True)
    assert out["stream_present"] is False
    assert out["n_replayed"] == 0
    assert out["flushed"] is False


def test_g10_ranking_after_replay(tmp_path):
    """回放后 rank_genomes 可按 meta_health.score 排序（converge 输入就绪）。"""
    from src.core.observability.oc_exploration import rank_genomes

    _write_spans(
        tmp_path,
        [_span("a", "end", ok=True, ms=1.0), _span("b", "end", ok=False, ms=1.0)],
    )
    events = load_span_stream(repo_root=tmp_path)["events"]
    g = sample_genomes(n=1, seed=1)[0]
    outs = []
    for prio in (["apply"], ["observe"]):
        g2 = dict(g)
        g2["logic_topology"] = {
            "topology_id": f"t-{prio[0]}", "description": "",
            "gate_wiring": ["signal_gate"], "knob_combo": [], "router_priority": prio,
        }
        outs.append(replay_genome(g2, events, None))
    ranked = rank_genomes(outs)
    assert ranked[0]["meta_health"]["score"] >= ranked[-1]["meta_health"]["score"]


# ── 批次一：rejected_proposal_score 真实数据源 + 长期实战 history 积累 ──


def test_r4_rejected_evidence_real_score(tmp_path):
    """available 证据传入 → rejected_proposal_score=真实命中率 + pending=False。"""
    _write_spans(tmp_path, [_span("training", "end", ok=True, ms=1.0)])
    events = load_span_stream(repo_root=tmp_path)["events"]
    g = sample_genomes(n=1, seed=1)[0]
    rej = {
        "available": True,
        "score": 0.75,
        "n_rejected_tracks": 2,
        "total_obs": 8,
        "total_hits": 6,
        "mean_p0": 0.8,
    }
    out = replay_genome(g, events, None, rejected_evidence=rej)
    assert out["meta_health"]["raw"]["rejected_proposal_score"] == 0.75
    assert out["meta_health"]["replay"]["rejected_proposal_pending"] is False
    src = out["meta_health"]["replay"]["rejected_proposal_source"]
    assert src["total_obs"] == 8 and src["n_rejected_tracks"] == 2


def test_h1_history_accumulation_across_replays(tmp_path):
    """同 genome 跨轮回放：shadow_history append + shadow_runs 递增（长期实战）。"""
    _write_spans(tmp_path, [_span("training", "end", ok=True, ms=1.0)])
    events = load_span_stream(repo_root=tmp_path)["events"]
    g = sample_genomes(n=1, seed=1)[0]
    first = replay_genome(g, events, None)
    assert first["shadow_runs"] == 1
    assert len(first["shadow_history"]) == 1
    # 第二轮回放：传 prev_history（replay_pool 的 merge 语义）
    second = replay_genome(g, events, None, prev_history=first["shadow_history"])
    assert second["shadow_runs"] == 2
    assert len(second["shadow_history"]) == 2
    assert second["shadow_history"][0]["score"] == first["meta_health"]["score"]


def test_h2_replay_pool_merges_prior_history(tmp_path):
    """replay_pool 端到端 merge：现有池的 shadow_history 被接续（不重置）。"""
    _write_spans(tmp_path, [_span("training", "end", ok=True, ms=5.0)])
    genomes = sample_genomes(n=2, seed=42)
    # 第一轮回放落盘
    r1 = replay_pool(genomes=genomes, repo_root=tmp_path, flush=True)
    assert r1["n_replayed"] == 2
    # 第二轮回放（新采样对象、同 genome_id）→ history 接续
    genomes2 = sample_genomes(n=2, seed=42)  # 同 seed ⇒ 同 genome_id
    r2 = replay_pool(genomes=genomes2, repo_root=tmp_path, flush=True)
    assert r2["history_merged_genomes"] == 2
    data = json.loads((tmp_path / "logs" / "oc_decisions" / "genomes.json").read_text(encoding="utf-8"))
    for g in data["genomes"]:
        assert g["shadow_runs"] == 2
        assert len(g["shadow_history"]) == 2


def test_h3_replay_pool_reports_rejection_availability(tmp_path):
    """replay_pool 结果携带 rejected_proposal_available（无影子数据 → False）。"""
    _write_spans(tmp_path, [_span("training", "end", ok=True, ms=1.0)])
    genomes = sample_genomes(n=1, seed=1)
    out = replay_pool(genomes=genomes, repo_root=tmp_path, flush=True)
    assert out["rejected_proposal_available"] is False
    data = json.loads((tmp_path / "logs" / "oc_decisions" / "genomes.json").read_text(encoding="utf-8"))
    assert data["genomes"][0]["meta_health"]["replay"]["rejected_proposal_pending"] is True
