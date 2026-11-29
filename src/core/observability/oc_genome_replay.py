"""OC Genome Replay —— genome 元层健康度离线回放器（纯 OC 侧，零重训零预测指标）。

定位（2026-10-19 深审报告 §3 缺口③：score_genome 的 metrics 此前无生产者）
------------------------------------------------
对候选池中的 genome 做**离线路由回放**：把历史 span 流（``logs/oc_bus_runtime.jsonl``，
主链 chokepoint 真实执行记录）作为「决策事件序列」，按 genome 的 logic_topology
（gate_wiring × router_priority）模拟决策处置路由，产出元层健康度指标
（§3.7.6 白名单键），喂给 ``oc_exploration.score_genome`` —— 完成长周期
explore → validate → converge 中「validate」的离线半环。

**生死线（代码级）**：
  - 零模型重训 / 零特征工程 / 零生产路径触碰（只读 span 流 + 通道证据）；
  - 指标仅为 §3.7.6 元层白名单键，``oc_exploration._check_metrics`` 黑名单闸门兜底；
  - 指标分两类，逐项标注（2026-10-19 修正后语义）：
      * **真实观测**：stall_rate（ok=False + wiring 门证据缺失的事件占比）、
        gate_health（wiring 门证据 present 比率）、coord_latency_ms（end-span
        duration_ms 中位数）；
      * **拓扑画像（期望模型，simulated 全标注）**：degrade_rate =
        1 - 1/(1+gate_depth)，gate_depth = apply 在 router_priority 中的位置
        （守门链越长，apply 越难达）。**事件级路由在 decision_router 接线
        （M2）前不可真实模拟** —— 不逐事件编造处置分布（首版曾把
        router_priority[0]（恒 fallback）当路由结果 ⇒ 40 genome score 全同
        的假象，已修正）；
  - rejected_proposal_score 置 0.0 + pending 标注（本期无数据源，诚实缺口）。

数据卫生：
  - 排除构建期测试残留 task（``_TEST_TASK_IDS``，2026-10-14 build 写入的 ``t``）；
  - span 流缺失/损坏 → fail-closed 空结果 + 显式 reason，绝不编造指标。
"""
from __future__ import annotations

import json
import statistics
from pathlib import Path
from typing import Any, Optional

from src.core.observability.oc_exploration import OC_GENOME_POOL_PATH, score_genome

# oc_genome_replay.py -> observability(0)/core(1)/src(2)/PL5(3)
_REPO_ROOT = Path(__file__).resolve().parents[3]

# 只读源：主链 chokepoint span 流（_PATH 后缀 + 全大写，conftest 登记后哨兵可重定向）
OC_BUS_RUNTIME_SOURCE_PATH = _REPO_ROOT / "logs" / "oc_bus_runtime.jsonl"

SCHEMA_VERSION = "oc.genome_replay/1.0"

# 构建期测试残留 task（回放排除，避免把 smoke 数据当生产执行记录）
_TEST_TASK_IDS = frozenset({"t"})


def load_span_stream(
    repo_root: Optional[Path] = None,
    source_path: Optional[Path] = None,
    exclude_tasks: Optional[frozenset] = None,
) -> dict[str, Any]:
    """只读 span 流，产出决策事件序列（仅 end-phase，每个对应一次任务完成）。

    Returns:
        dict:
            present(bool)     span 流是否存在且至少 1 条可解析；
            reason(str)       不可用时的显式原因；
            events(list)      [{'task','ok','duration_ms','correlation_id'}, ...]；
            n_lines_raw(int)  原始行数（审计）；
            n_excluded(int)   被排除的测试残留行数。
    """
    root = Path(repo_root) if repo_root else _REPO_ROOT
    path = Path(source_path) if source_path else root / "logs" / "oc_bus_runtime.jsonl"
    excl = frozenset(exclude_tasks) if exclude_tasks is not None else _TEST_TASK_IDS
    out: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "present": False,
        "reason": "",
        "events": [],
        "n_lines_raw": 0,
        "n_excluded": 0,
        "source": str(path),
    }
    if not path.exists():
        out["reason"] = "oc_bus_runtime.jsonl 不存在（OC runtime span 尚未产生）"
        return out
    events: list[dict[str, Any]] = []
    n_raw = 0
    n_excl = 0
    try:
        with path.open("r", encoding="utf-8") as fh:
            for ln in fh:
                ln = ln.strip()
                if not ln:
                    continue
                n_raw += 1
                try:
                    d = json.loads(ln)
                except Exception:
                    continue  # 损坏行跳过（计数留在 n_raw）
                task = d.get("task")
                if task in excl:
                    n_excl += 1
                    continue
                if d.get("phase") != "end":
                    continue  # 事件 = end span（自带 ok + duration_ms）
                events.append(
                    {
                        "task": task,
                        "ok": d.get("ok"),
                        "duration_ms": d.get("duration_ms"),
                        "correlation_id": d.get("correlation_id"),
                    }
                )
    except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
        out["reason"] = f"span 流读取失败: {type(exc).__name__}: {exc}"[:200]
        return out
    out["n_lines_raw"] = n_raw
    out["n_excluded"] = n_excl
    if not events:
        out["reason"] = "无可回放事件（仅 start span 或全部被排除）"
        return out
    out["present"] = True
    out["events"] = events
    return out


def _route_disposition(genome: dict[str, Any], event_ok: Any, gates_present: dict[str, bool]) -> str:
    """轻量路由模拟（显式规则，simulated 语义，非生产路由器）。

    2026-10-19 修正：原实现把 ``router_priority[0]`` 直接当路由结果 ——
    四种预置拓扑首位全是 ``"fallback"``（语义=保守兜底**优先**，不是「只做
    fallback」），导致全部事件误计 stall（实测 40 genome score 全同的假象）。
    事件级路由在 decision_router 接线（M2）前**不可真实模拟**，此处仅保留
    **可真实判定**的两种 fallback，其余走「逐关拦截期望模型」（见 replay_genome）。

    Returns:
        'fallback'（仅 ok=False / 门缺失两种可真实判定情形）| 'neutral'（其余，
        拓扑画像另由期望模型给出，不逐事件分派）。
    """
    topo = genome.get("logic_topology") or {}
    wiring = [str(x) for x in (topo.get("gate_wiring") or [])]
    if event_ok is not True:
        return "fallback"                       # 任务失败 → 无动作产出 → 空转（真实）
    if wiring and not all(gates_present.get(g, False) for g in wiring):
        return "fallback"                       # 门证据缺失 → 保守空转（真实）
    return "neutral"                            # 逐事件路由不可模拟 → 不分派（诚实）


def replay_genome(
    genome: dict[str, Any],
    events: list[dict[str, Any]],
    channel_evidence: Optional[dict[str, Any]] = None,
    rejected_evidence: Optional[dict[str, Any]] = None,
    prev_history: Optional[list[dict[str, Any]]] = None,
) -> dict[str, Any]:
    """对单个 genome 回放历史事件流，填充 meta_health（经 score_genome 黑名单闸门）。

    Args:
        genome: 候选池 genome（sample_genomes 产物）；
        events: load_span_stream 产出的事件列表；
        channel_evidence: oc_decision.collect_channel_evidence 产物（门 present 证据）；
            缺省时按「OC 四通道全 present」的保守默认。
        rejected_evidence: oc_shadow_to_hypothesis.rejected_proposal_score_from_tracks
            产物；available=True 时 rejected_proposal_score 用**真实**命中率，
            否则诚实置 0.0 + pending。
        prev_history: 该 genome 此前的影子回放历史（长期实战积累，按 genome_id
            从现有池 merge）；本次结果将 append。

    Returns:
        更新后的 genome 副本：meta_health.score 填充 + 状态机推进
        （sampled→shadow_running→scored）+ replay 审计节（simulated 全标注）。
    """
    gates_present: dict[str, bool] = {
        "signal_gate": True, "super_learning": True, "noninferiority": True,
        "shadow_track": True, "budget_guard": True, "orientation_head": True,
    }
    if isinstance(channel_evidence, dict):
        channels = channel_evidence.get("channels") or {}
        # 通道名 → 拓扑 gate 名映射（OC 观测对象 ⊇ 拓扑 gate 词汇表）
        alias = {
            "signal_gate": "signal_gate",
            "regret": "super_learning",
            "experience_replay": "super_learning",
            "orientation_head": "orientation_head",
        }
        for ch, info in channels.items():
            g = alias.get(str(ch))
            if g and isinstance(info, dict):
                gates_present[g] = bool(info.get("present"))

    n = max(1, len(events))
    disp_count = {"fallback": 0, "neutral": 0}
    for ev in events:
        d = _route_disposition(genome, ev.get("ok"), gates_present)
        disp_count[d] = disp_count.get(d, 0) + 1

    stall_rate = disp_count["fallback"] / n
    wiring = [str(x) for x in ((genome.get("logic_topology") or {}).get("gate_wiring") or [])]
    if wiring:
        gate_health = sum(1.0 for g in wiring if gates_present.get(g, False)) / len(wiring)
    else:
        gate_health = 0.0
    durations = [float(e.get("duration_ms") or 0.0) for e in events if e.get("duration_ms") is not None]
    coord_latency_ms = round(statistics.median(durations), 3) if durations else 0.0

    # 拓扑画像（期望模型，全标注 simulated）：apply 在优先序中的深度 = 守门链长度。
    # 模型假设（显式声明）：成功事件自「观察端」走向「apply」须穿过 gate_depth 道优先级
    # 关卡，等概率拦截 → 期望降级率 degrade = 1 - 1/(1+gate_depth)；
    # apply 不在优先序中 → 该拓扑 apply 永不可达（degrade=1.0）。
    # 事件级路由在 decision_router 接线（M2）前不可真实模拟 —— 本节仅拓扑结构画像。
    prio = [str(x) for x in ((genome.get("logic_topology") or {}).get("router_priority") or [])]
    if "apply" in prio:
        gate_depth = prio.index("apply")
        degrade_rate = 1.0 - 1.0 / (1.0 + gate_depth)
    else:
        gate_depth = None
        degrade_rate = 1.0
    apply_reach = 1.0 - degrade_rate

    rej = rejected_evidence if isinstance(rejected_evidence, dict) else None
    rej_available = bool(rej and rej.get("available") and rej.get("score") is not None)
    metrics = {
        "stall_rate": round(stall_rate, 6),
        "gate_health": round(gate_health, 6),
        "coord_latency_ms": coord_latency_ms,
        "degrade_rate": round(degrade_rate, 6),
        # 有真实影子数据 → aggregate 命中率；否则诚实 0.0 + pending（绝不编造）
        "rejected_proposal_score": round(float(rej.get("score")), 6) if rej_available else 0.0,
    }
    # score_genome 内含预测指标黑名单闸门（raise）—— 复用而非重写
    scored = score_genome(genome, metrics)
    scored["meta_health"]["replay"] = {
        "schema_version": SCHEMA_VERSION,
        "simulated": True,                      # degrade_rate 为拓扑画像期望模型
        "n_events": len(events),
        "real_dispositions": disp_count,        # 真实可判定部分（ok=False/门缺失）
        "gate_depth": gate_depth,
        "apply_reachability": round(apply_reach, 6),
        "gates_present": {k: gates_present[k] for k in sorted(gates_present)},
        "rejected_proposal_pending": not rej_available,
        "note": (
            "stall_rate/gate_health/coord_latency_ms=真实观测；"
            "degrade_rate=逐关拦截期望模型 1-1/(1+gate_depth)（simulated）；"
            "事件级路由待 M2 接线后才有真实分布"
        ),
    }
    if rej_available:
        scored["meta_health"]["replay"]["rejected_proposal_source"] = {
            "n_rejected_tracks": rej.get("n_rejected_tracks"),
            "total_obs": rej.get("total_obs"),
            "total_hits": rej.get("total_hits"),
            "mean_p0": rej.get("mean_p0"),
        }
    # ── 长期实战积累：状态机 + shadow_history append（同 genome_id 跨轮回放纵向演化）──
    prev = list(prev_history or [])
    prev.append(
        {
            "scored_at": scored["meta_health"].get("scored_at"),
            "raw": dict(scored["meta_health"].get("raw") or {}),
            "score": scored["meta_health"].get("score"),
            "n_events": len(events),
        }
    )
    scored["shadow_history"] = prev
    scored["shadow_runs"] = len(prev)
    return scored


def replay_pool(
    genomes: Optional[list[dict[str, Any]]] = None,
    repo_root: Optional[Path] = None,
    flush: bool = True,
) -> dict[str, Any]:
    """整池回放：读 genomes.json（或传入列表）→ 逐 genome 回放 →（可选）flush 回池。

    Returns:
        dict: span 流摘要 + 池规模 + 已回放数 + flush 结果。span 流不可用时
        fail-closed（零回放 + reason），绝不编造指标。
    """
    root = Path(repo_root) if repo_root else _REPO_ROOT
    stream = load_span_stream(repo_root=root)
    result: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "stream_present": stream["present"],
        "reason": stream["reason"],
        "n_events": len(stream["events"]),
        "n_excluded_test_spans": stream["n_excluded"],
        "n_genomes": 0,
        "n_replayed": 0,
        "flushed": False,
    }
    if not stream["present"]:
        return result
    if genomes is None:
        pool_path = Path(root) / "logs" / "oc_decisions" / "genomes.json" if repo_root else OC_GENOME_POOL_PATH
        if not pool_path.exists():
            result["reason"] = f"genome 池不存在: {pool_path.name}（先 run_oc_decision.py --explore N）"
            return result
        try:
            data = json.loads(pool_path.read_text(encoding="utf-8"))
            genomes = list(data.get("genomes") or [])
        except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
            result["reason"] = f"genome 池损坏: {type(exc).__name__}: {exc}"[:200]
            return result
    result["n_genomes"] = len(genomes)
    # 通道证据：OC 侧只读聚合（fail-open，缺失→保守默认全 present）
    try:
        from src.core.observability.oc_decision import collect_channel_evidence

        evidence = collect_channel_evidence(repo_root=root)
    except Exception:  # 边界统一捕获异常并记录（含异常对象）
        evidence = None
    # 被否决提案战绩（真实数据源 = 影子 DEMOTED 终态统计；fail-open）
    try:
        from src.core.observability.oc_shadow_to_hypothesis import (
            rejected_proposal_score_from_tracks,
        )

        rej = rejected_proposal_score_from_tracks(repo_root=root)
    except Exception:  # 边界统一捕获异常并记录（含异常对象）
        rej = None
    result["rejected_proposal_available"] = bool(rej and rej.get("available"))
    # 长期实战 merge：读现有池，按 genome_id 接续 shadow_history（fail-open）
    prior_by_id: dict[str, list[dict[str, Any]]] = {}
    try:
        pool_path = Path(root) / "logs" / "oc_decisions" / "genomes.json" if repo_root else OC_GENOME_POOL_PATH
        if pool_path.exists():
            old = json.loads(pool_path.read_text(encoding="utf-8"))
            for og in old.get("genomes") or []:
                if isinstance(og, dict) and og.get("genome_id"):
                    prior_by_id[str(og["genome_id"])] = list(og.get("shadow_history") or [])
        if prior_by_id:
            result["history_merged_genomes"] = len(prior_by_id)
    except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
        result["history_merge_error"] = f"{type(exc).__name__}"[:80]
    replayed: list[dict[str, Any]] = []
    for g in genomes:
        try:
            replayed.append(
                replay_genome(
                    g,
                    stream["events"],
                    evidence,
                    rejected_evidence=rej,
                    prev_history=prior_by_id.get(str(g.get("genome_id"))),
                )
            )
            result["n_replayed"] += 1
        except ValueError as exc:
            # 黑名单闸门爆炸 = 池内有非法指标，显式保留未评分原样
            g2 = dict(g)
            g2["meta_health"] = {"error": f"forbidden-metric gate: {exc}"[:200]}
            replayed.append(g2)
    if flush and replayed:
        from src.core.observability.oc_exploration import flush_genome_pool

        out_path = flush_genome_pool(replayed, repo_root=root)
        result["flushed"] = out_path is not None
        result["pool_path"] = str(out_path) if out_path else None
    return result
