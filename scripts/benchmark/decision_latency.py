# -*- coding: utf-8 -*-
"""决策链延迟基准（SDD Spec v2.1 §5.3，SLA P95<300ms / 超时 3s）。

基准集：合成 GateInputs 走完整决策链（DecisionRouter.route →
audit 事件构造），N 轮取样输出 P50/P95/P99/max 与 SLA 判定。
纯本地 CPU 计算，无 IO（审计构造传 logs_dir=tmp 内存化由调用方决定；本脚本
用独立 tmp 避免写生产 logs/）。用法：

    F:/PL5/venv/Scripts/python.exe scripts/benchmark/decision_latency.py [--rounds N]

结果打印到 stdout 并追加到 docs/baseline_report.md（Task 1 基线锚）。
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
import tempfile
import time
import uuid
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from src.core.self_learn_loop.decision_router import DecisionRouter, GateInputs

SCENARIOS = [
    {"gate_verdict": "PASSED_ALL_GATES", "confidence": 0.9, "risk_level": "low"},          # apply
    {"gate_verdict": "EDGE_DETECTED", "confidence": 0.7},                                  # gray
    {"gate_verdict": "BELOW_GATE"},                                                        # observe
    {"gate_verdict": "PASSED_ALL_GATES", "uncertainty_high": True},                        # review
    {"dependency_ok": False},                                                              # fallback
    {"gate_verdict": "PASSED_ALL_GATES", "confidence": 0.9, "risk_level": "high"},         # 钳制
]


def run_one(router: DecisionRouter, audit_dir: Path) -> float:
    import time

    t0 = time.perf_counter()
    gates = GateInputs(**SCENARIOS[hash(uuid.uuid4().int) % len(SCENARIOS)])
    out = router.route(gates)
    t1 = time.perf_counter()
    return (t1 - t0) * 1000.0  # ms


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--rounds", type=int, default=2000)
    args = parser.parse_args()

    from src.core.self_learn_loop.audit_log import AuditLog

    router = DecisionRouter()
    with tempfile.TemporaryDirectory() as td:
        audit = AuditLog(logs_dir=td)
        samples = [run_one(router, Path(td)) for _ in range(args.rounds)]
        # 审计构造同样纳入延迟样本（§5.3 决策链口径含审计）
        for _ in range(args.rounds // 4):
            t0 = time.perf_counter()
            ev = audit.build_event("decision_apply", request_id=str(uuid.uuid4()))
            audit.append(ev)
            samples.append((time.perf_counter() - t0) * 1000.0)

    samples.sort()
    n = len(samples)
    p50 = samples[n // 2]
    p95 = samples[int(n * 0.95)]
    p99 = samples[int(n * 0.99)]
    report = {
        "date": datetime.now().astimezone().isoformat(timespec="seconds"),
        "rounds": n,
        "p50_ms": round(p50, 4),
        "p95_ms": round(p95, 4),
        "p99_ms": round(p99, 4),
        "max_ms": round(samples[-1], 4),
        "mean_ms": round(statistics.mean(samples), 4),
        "sla_p95_lt_300ms": p95 < 300.0,
        "sla_timeout_3s": samples[-1] < 3000.0,
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))

    # 追加到基线报告
    br = Path(__file__).resolve().parents[2] / "docs" / "baseline_report.md"
    entry = (
        f"\n## 决策链延迟基准（{report['date']}）\n\n"
        f"- 样本量: {n}（route {args.rounds} + audit {args.rounds // 4}）\n"
        f"- P50={report['p50_ms']}ms / P95={report['p95_ms']}ms / P99={report['p99_ms']}ms / max={report['max_ms']}ms\n"
        f"- SLA P95<300ms: {'PASS' if report['sla_p95_lt_300ms'] else 'FAIL'} ｜ 超时<3s: {'PASS' if report['sla_timeout_3s'] else 'FAIL'}\n"
    )
    if not br.exists():
        br.write_text("# 基线报告（Task 1，SDD Spec v2.1 §5.3）\n", encoding="utf-8")
    with open(br, "a", encoding="utf-8") as f:
        f.write(entry)
    print(f"[baseline] appended -> {br}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
