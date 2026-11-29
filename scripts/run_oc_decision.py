#!/usr/bin/env python3
"""run_oc_decision.py —— OC Decision Core 离线入口（dry-run 默认）。

用法：
    python scripts/run_oc_decision.py                 # dry-run：只算不写
    python scripts/run_oc_decision.py --write         # 落盘 artifact 台账 + latest
    python scripts/run_oc_decision.py --date 2026-10-19   # 回溯指定日期
    python scripts/run_oc_decision.py --explore 20    # 附带跑大范围探索（A4）
    python scripts/run_oc_decision.py --hypotheses    # 附带初始化越狱假设池（A3）
    python scripts/run_oc_decision.py --s2h           # 影子赛道→假设池自动生成（缺口②，幂等）
    python scripts/run_oc_decision.py --explore 40 --replay --write  # 探索+回放评分落盘（缺口③）

硬边界（与 oc_decision.py 一致，代码级保证）：
  - 绝不写 logs/direction_cards/ 台账；绝不改 gate_verdict；
  - 绝不改 DEFAULT_MODEL_WEIGHTS / applied_strategy_weights.json / pkl；
  - OC_APPLY_ENABLED 恒 False（本脚本不触碰该常量）；
  - dry-run 默认零变更。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Optional  # noqa: F401  # 注解引用（__future__ 下不求值，显式导入防误删）

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))


def main() -> int:
    ap = argparse.ArgumentParser(description="OC Decision Core 离线入口（dry-run 默认）")
    ap.add_argument("--write", action="store_true", help="落盘 artifact（缺省 dry-run 只算不写）")
    ap.add_argument("--date", default=None, help="回溯日期 YYYYMMDD 或 YYYY-MM-DD")
    ap.add_argument("--explore", type=int, default=0, help="附带采样 N 条策略基因组（A4，0=不跑）")
    ap.add_argument("--hypotheses", action="store_true", help="附带初始化越狱假设池（A3）")
    ap.add_argument("--s2h", action="store_true", help="影子赛道→假设池自动生成（深审缺口②，幂等）")
    ap.add_argument("--replay", action="store_true", help="genome 元层健康度回放评分（深审缺口③，真实 span 流）")
    args = ap.parse_args()

    from src.core.observability import oc_decision as od
    from src.core.observability.oc_bus import OcBus

    day = (args.date or "").replace("-", "") or None

    # ── 证据聚合（4 条在跑通道，只读） ──
    evidence = od.collect_channel_evidence(_REPO_ROOT)
    print("① 通道证据聚合：")
    for name, ch in evidence["channels"].items():
        print(f"   - {name:20s} present={ch.get('present')}  {ch.get('note', '')}")

    # ── 方向卡候选（只读台账，绝不写回） ──
    cards = od.collect_direction_card_candidates(_REPO_ROOT, day)
    print(f"\n② 方向卡候选（只读）：{len(cards)} 张")
    for c in cards:
        print(
            f"   - knob={c.get('knob')} strength={c.get('strength')} "
            f"verdict={c.get('gate_verdict')} applied={c.get('applied')}"
        )

    # ── admission 离线对照（只读卡片对象，不写回生产台账） ──
    admission_by_card: dict[str, Any] = {}
    if cards:
        print("\n③ admission 离线对照（guidance_bridge.run_admission_for_cards）：")
        try:
            judged = od.run_admission_offline(cards)
            if not judged:
                # run_admission_for_cards:729 仅对 strength==L1_SOFT_BIAS 的卡跑门；
                # 当前卡恒 L0 ⇒ 全部被跳过（fail-closed，正确行为）。
                n_l1 = sum(1 for c in cards if c.get("strength") == "L1_SOFT_BIAS")
                print(f"   0 条被裁决：{len(cards)} 张卡中 L1 候选 {n_l1} 张（L0 卡不进准入门，fail-closed）")
            for j in judged:
                cid = j.get("card_id")
                if cid:
                    admission_by_card[str(cid)] = j
                print(f"   - {json.dumps(j, ensure_ascii=False, default=str)[:160]}")
        except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
            print(f"   ⚠ admission 不可用（fail-open，不阻断）: {exc}")

    # ── OcDecision artifact 构造（ admission 结果挂入） ──
    decisions = []
    if cards:
        for i, c in enumerate(cards):
            decisions.append(
                od.build_oc_decision(
                    decision_id=f"ocd-{day or od._today_str()}-{i:02d}",
                    knob=c.get("knob"),
                    direction=c.get("direction"),
                    channel_evidence=evidence,
                    card_candidate=c,
                    suggested_strength="L0_OBSERVE",
                    suggested_verdict="BELOW_GATE",
                    admission=admission_by_card.get(str(c.get("card_id"))),
                    self_supervision_hint=_hint_for_knob(c.get("knob")),
                    rollback_token=None,
                    rationale="OC 侧观察：卡为 L0/BELOW_GATE（诚实 fail-closed），OC 仅记录不建议升档",
                )
            )
    else:
        decisions.append(
            od.build_oc_decision(
                decision_id=f"ocd-{day or od._today_str()}-nodata",
                knob=None,
                direction=None,
                channel_evidence=evidence,
                suggested_strength="L0_OBSERVE",
                suggested_verdict="BELOW_GATE",
                rationale="当日无方向卡候选；OC 仅登记通道证据摘要",
            )
        )
    print(f"\n④ OcDecision artifact：{len(decisions)} 条（admission 已挂入）")

    # ── A3 越狱假设池 ──
    if args.hypotheses:
        pool = od.HypothesisPool(_REPO_ROOT)
        pool.add(
            hypothesis_id="hyp-001-regret-drift",
            statement="regret 权重偏离默认幅度（hmm/copula +87%）与系统空转率无关联（元层假设）",
            claim_type=od.CLAIM_NON_INFERIORITY,
            meta_evidence={"source": "logs/regret_weights.json", "note": "§3.5 核心发现"},
        )
        pool.add(
            hypothesis_id="hyp-002-direction-stall",
            statement="方向卡全链空转根因是准入闸门零调用（生产无 run_admission_for_cards 调用点）",
            claim_type=od.CLAIM_NON_INFERIORITY,
            meta_evidence={"source": "logs/direction_cards/", "note": "§2 四段空转"},
        )
        pool.add(
            hypothesis_id="hyp-003-oc-orphan",
            statement="OC 产出零消费者（oc_bus_runtime/state/promotion ledger 均无生产读者）",
            claim_type=od.CLAIM_NON_INFERIORITY,
            meta_evidence={"source": "贯通性审计 2026-10-19", "note": "§4.2"},
        )
        if args.write:
            p = pool.flush()
            print(f"\n⑤ 假设池落盘: {p}")
        else:
            print(f"\n⑤ 假设池（dry-run，未落盘）: {len(pool.list())} 条")

    # ── 深审缺口②：影子赛道→假设桥 ──
    if args.s2h:
        from src.core.observability.oc_shadow_to_hypothesis import run_shadow_to_hypothesis

        r = run_shadow_to_hypothesis(repo_root=_REPO_ROOT, flush=bool(args.write))
        print(
            f"\n⑤b 影子→假设桥（缺口②）: seeds_present={r['seeds_present']} "
            f"终态track={r['n_terminal_tracks']} 转化={r['convert']}"
        )
        if not r["seeds_present"]:
            print(f"   reason: {r['reason']}")
        if r.get("flushed"):
            print(f"   假设池落盘: {r.get('pool_path')}")
        elif r["convert"].get("added") or r["convert"].get("updated"):
            print("   （dry-run：转化未落盘，--write 生效）")

    # ── A4 大范围探索 ──
    if args.explore > 0:
        from src.core.observability import oc_exploration as oe

        genomes = oe.sample_genomes(n=args.explore)
        print(f"\n⑥ 大范围探索（A4，仅离线层）: {len(genomes)} 条策略基因组")
        for g in genomes[:3]:
            print(
                f"   - {g['genome_id']} params={g['params']} "
                f"lr={g['learning_rate']['base_lr']}/{g['learning_rate']['schedule_type']} "
                f"topo={g['logic_topology']['topology_id']}"
            )
        if len(genomes) > 3:
            print(f"   ... 其余 {len(genomes) - 3} 条")
        # 黑名单闸门自证：故意传入预测指标必须被拒
        try:
            oe.score_genome(genomes[0], {"top8_accuracy": 0.79})
            print("   ⚠ 黑名单闸门失效（不应到达此处）")
        except ValueError as ve:
            print(f"   ✅ 黑名单闸门生效: {str(ve)[:80]}")
        if args.write:
            p = oe.flush_genome_pool(genomes, _REPO_ROOT)
            print(f"   候选池落盘: {p}")

    # ── 深审缺口③：genome 元层回放评分 ──
    if args.replay:
        from src.core.observability.oc_genome_replay import load_span_stream, replay_pool

        stream = load_span_stream(repo_root=_REPO_ROOT)
        print(
            f"\n⑥b genome 元层回放（缺口③）: span流 present={stream['present']} "
            f"事件={len(stream['events'])} 排除测试残留={stream['n_excluded']}"
        )
        if args.explore > 0:
            rp = replay_pool(genomes=genomes, repo_root=_REPO_ROOT, flush=bool(args.write))
        else:
            rp = replay_pool(repo_root=_REPO_ROOT, flush=bool(args.write))
        print(f"   回放 {rp['n_replayed']}/{rp['n_genomes']} | flush={rp['flushed']}")
        if rp.get("flushed"):
            print(f"   评分池落盘: {rp.get('pool_path')}")
        if not rp["stream_present"]:
            print(f"   reason: {rp['reason']}")
        elif rp["n_replayed"]:
            print("   指标口径: stall/gate_health/coord_latency=真实；degrade=逐关拦截期望模型(simulated)")

    # ── 落盘 / 总线广播 ──
    if args.write:
        res = od.write_decision_artifacts(decisions, _REPO_ROOT, day)
        print(f"\n⑦ 落盘: ledger_written={res.get('ledger_written')} latest_written={res.get('latest_written')}")
        bus = OcBus(_REPO_ROOT / "logs" / "oc_bus.jsonl", mode="a")
        n = od.emit_decisions_to_bus(bus, decisions)
        bus.flush()
        print(f"   总线广播: {n} 条")
    else:
        print("\n⑦ dry-run：未落盘、未广播（--write 才生效）")

    print("\n✅ 完成（OC_APPLY_ENABLED 未触碰；direction_cards 台账未写回）")
    return 0


def _hint_for_knob(knob: Optional[str]) -> Optional[str]:
    """self_supervision_hint：哪个自监督原语可观测该 knob 的效果（只做路由，不启用）。"""
    return {
        "K1": "orientation_head（影子：Δ-head 取向偏离）",
        "K2": "regret（在线遗憾权重，REAL 生效中）",
        "K3": "signal_gate（sweep 在跑，裁决恒 BELOW_GATE）",
        "K5": "experience_replay（REAL 无条件通道）",
    }.get(knob)


if __name__ == "__main__":
    raise SystemExit(main())
