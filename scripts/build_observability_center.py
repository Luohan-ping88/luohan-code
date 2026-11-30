"""OC v1 离线构建编排器。

读现有产物 -> 写 logs/oc_bus.jsonl + models/observability_center_state.json
+ reports/daily/observability_center_<date>.md + reports/daily/observability_center_trajectory_<date>.json。

纯只读聚合，不触碰任何既有文件 / 生产主链 / contract-lock。
用法: python scripts/build_observability_center.py [--no-rechecks]
"""
from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from src.core.observability import (  # noqa: E402
    OcBus,
    OcStateBuilder,
    build_trajectory,
    collect_changepoint,
    collect_detection,
    collect_learning_actuators,
    collect_learning_artifacts,
    collect_observations,
    collect_rechecks,
    collect_shadow,
    collect_signal_gate,
    collect_subsystem_states,
)

_TZ = timezone(timedelta(hours=8))


def _iso_date() -> str:
    return datetime.now(_TZ).strftime("%Y-%m-%d")


def main(run_rechecks: bool = True) -> int:
    logs = REPO_ROOT / "logs"
    models = REPO_ROOT / "models"
    scripts_dir = REPO_ROOT / "scripts"
    reports = REPO_ROOT / "reports" / "daily"
    archive = REPO_ROOT / "data" / "archive" / "prediction_archive.json"

    bus = OcBus(logs / "oc_bus.jsonl", mode="w")
    builder = OcStateBuilder(REPO_ROOT)

    # 1) 观察主流水
    obs_path = logs / "self_learning_observations.jsonl"
    builder.set_observations(collect_observations(bus, obs_path))

    # 2) 子系统 state（19 个 *_state.json）
    collect_subsystem_states(bus, builder, models)

    # 3) 影子轨迹
    builder.set_shadow(collect_shadow(bus, logs / "shadow" / "orientation_head"))

    # 4) 变点台账
    builder.set_changepoint(collect_changepoint(bus, logs / "changepoint_events.json"))

    # 5) SignalGate
    builder.set_signal_gate(
        collect_signal_gate(bus, models / "signal_gate_state.json",
                            logs / "signal_gate_ledger.jsonl")
    )

    # 5b) 检测架构 v1（报告 + 状态机）：为 logs/detection_report.json 补消费侧
    collect_detection(
        bus,
        builder,
        logs / "detection_report.json",
        logs / "detection_state.json",
    )

    # 6) 门控重检（只读 subprocess）
    collect_rechecks(bus, builder, scripts_dir, run=run_rechecks)

    # 7) L3 学习驱动平面（观测 + 死代码检测）
    collect_learning_actuators(bus, builder, REPO_ROOT)

    # 8) A 类学习产物（审计追溯 + 过程稳定性；无判定权，只登记事实）
    #    数据由 scripts/learning_artifact_observatory.py 产出；缺失则 source_missing。
    collect_learning_artifacts(bus, builder, logs / "oc_learning_artifacts.json")

    # 7) 全链路轨迹
    traj = build_trajectory(
        obs_path, archive if archive.exists() else None,
    )
    reports.mkdir(parents=True, exist_ok=True)
    traj_path = reports / f"observability_center_trajectory_{_iso_date()}.json"
    traj_path.write_text(
        json.dumps(traj, ensure_ascii=False, indent=2, default=str), encoding="utf-8",
    )

    # 落盘状态 + 总线
    state_path = builder.write(models)
    n = bus.flush()

    # 报告
    report = _render_report(builder.build(), n, traj_path)
    rep_path = reports / f"observability_center_{_iso_date()}.md"
    rep_path.write_text(report, encoding="utf-8")

    print(f"[OC] bus events written : {n} -> {bus.path}")
    print(f"[OC] state snapshot     : {state_path}")
    print(f"[OC] trajectory         : {traj_path}")
    print(f"[OC] report             : {rep_path}")
    print(f"[OC] sources_missing    : {len(builder.sources_missing)}")
    return 0


def _render_report(state: dict, bus_n: int, traj_path: Path) -> str:
    L: list[str] = []
    L.append(f"# PL5 可观测中心 (OC) 快照 — {state['built_at']}")
    L.append("")
    L.append(f"- 总线事件数: {bus_n}")
    L.append(f"- 子系统 state 数: {len(state['subsystem_states'])}")
    L.append(f"- 观察主流水: {'存在' if state['observations'].get('present') else '缺失'}"
             + (f" 行数={state['observations'].get('line_count')}"
                if state['observations'].get('present') else ""))
    L.append(f"- SignalGate state: {'存在' if state['signal_gate'].get('present') else '缺失'}")
    L.append(f"- 影子 orientation_head: {'存在' if state['shadow'].get('present') else '缺失'}")
    L.append(f"- 变点台账: {'存在' if state['changepoint'].get('present') else '缺失'}")
    L.append("")
    L.append("## 门控重检退出码")
    for name, info in state["rechecks"].items():
        note = info.get("note") or ""
        L.append(f"- {name}: exit={info.get('exit')} {('(' + note[:80] + ')') if note else ''}")
    L.append("")
    la = state.get("gates", {}).get("learning_actuators")
    if la:
        L.append("## 学习驱动平面（L3 观测）")
        for name in ("experience_replay", "regret", "ensemble_weights", "regime", "orientation_head"):
            f = la.get(name, {})
            L.append(f"- {name}: {f.get('verdict', 'n/a')}")
        dc = la.get("dead_code", {})
        if dc:
            L.append("")
            L.append("### 死代码检测")
            for sym, info in dc.items():
                L.append(f"- {sym}: defined={info.get('defined')} calls_excl_def={info.get('calls_excl_def')} dead={info.get('dead')}")
        L.append("")
    L.append(f"## 缺失源（{state['sources_missing_count']}）")
    for s in state["sources_missing"]:
        L.append(f"- {s}")
    L.append("")
    L.append(f"轨迹明细: {traj_path}")
    L.append("")
    L.append("> 本快照为 v1 只读聚合，未改动任何既有文件 / 生产主链 / contract-lock。")
    return "\n".join(L)


if __name__ == "__main__":
    _run = "--no-rechecks" not in sys.argv
    raise SystemExit(main(run_rechecks=_run))
