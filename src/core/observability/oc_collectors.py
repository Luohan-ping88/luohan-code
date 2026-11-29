"""OC 采集器：从双轴共享落点读取既有产物，汇入总线与状态登记。

落点（从代码常量反查，绝不硬编码 survey 路径）：
- logs/self_learning_observations.jsonl  (观察主流水)
- models/*_state.json                    (子系统快照)
- logs/shadow/orientation_head/          (影子轨迹)
- logs/changepoint_events.json           (变点台账)
- logs/signal_gate_ledger.jsonl          (SignalGate 决策)
- scripts/_recheck_*.py 退出码           (门控健康)

全部只读；缺失/损坏文件优雅跳过并登记 sources_missing。纯 stdlib。
严禁 import monitor.pl5_guard / monitor.pl5_keepalive。
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Optional

from .oc_bus import OcBus
from .oc_state import OcStateBuilder, _shallow_summary

# 自身产出的快照名，避免被当成子系统 state 反复聚合
_SELF_STATE_NAME = "observability_center_state"


def _read_json(path: Path) -> tuple[Optional[dict], Optional[str]]:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8")), None
    except FileNotFoundError:
        return None, "missing"
    except Exception as e:
        return None, f"parse_error:{e}"


def collect_observations(bus: OcBus, obs_path: Path, tail: int = 20000) -> dict:
    info = {"path": str(obs_path), "present": False, "line_count": 0,
            "categories": {}, "periods": []}
    if not obs_path.exists():
        bus.emit(source="observations", kind="source_missing",
                 payload={"path": str(obs_path), "reason": "file_not_found"})
        return info
    cats: dict[str, int] = {}
    periods: set[str] = set()
    n = 0
    # 只读末尾 tail 行以控内存（台账可能很大）
    lines = obs_path.read_text(encoding="utf-8").splitlines()[-tail:]
    for raw in lines:
        raw = raw.strip()
        if not raw:
            continue
        try:
            rec = json.loads(raw)
        except Exception:
            continue
        n += 1
        cat = rec.get("category", "unknown")
        cats[cat] = cats.get(cat, 0) + 1
        p = rec.get("period")
        if p:
            periods.add(str(p))
    info.update(present=True, line_count=n, categories=cats,
                periods=sorted(periods)[-50:])
    bus.emit(source="observations", kind="observation_summary",
             payload={"line_count": n, "categories": cats,
                      "period_count": len(periods)})
    return info


def collect_subsystem_states(bus: OcBus, builder: OcStateBuilder, models_dir: Path) -> None:
    for p in sorted(Path(models_dir).glob("*_state.json")):
        name = p.stem
        if name == _SELF_STATE_NAME:
            continue
        obj, err = _read_json(p)
        if obj is None:
            builder.add_subsystem_state(name, p, False, error=err)
            bus.emit(source="subsystem_state", kind="source_missing",
                     payload={"name": name, "path": str(p), "reason": err})
            continue
        summary = _shallow_summary(obj)
        builder.add_subsystem_state(name, p, True, summary=summary)
        bus.emit(source="subsystem_state", kind="state",
                 payload={"name": name, "keys": list(summary.keys())})


def collect_shadow(bus: OcBus, shadow_dir: Path) -> dict:
    state_path = Path(shadow_dir) / "state.json"
    info = {"path": str(state_path), "present": False}
    obj, err = _read_json(state_path)
    if obj is None:
        bus.emit(source="shadow", kind="source_missing",
                 payload={"path": str(state_path), "reason": err})
        return info
    info.update(present=True, summary=_shallow_summary(obj))
    bus.emit(source="shadow", kind="shadow_state", payload={"summary": info["summary"]})
    return info


def collect_changepoint(bus: OcBus, events_path: Path) -> dict:
    info = {"path": str(events_path), "present": False}
    obj, err = _read_json(events_path)
    if obj is None:
        bus.emit(source="changepoint", kind="source_missing",
                 payload={"path": str(events_path), "reason": err})
        return info
    info.update(present=True, summary=_shallow_summary(obj))
    bus.emit(source="changepoint", kind="changepoint_state",
             payload={"summary": info["summary"]})
    return info


def collect_signal_gate(bus: OcBus, state_path: Path, ledger_path: Path) -> dict:
    info = {"state_path": str(state_path), "ledger_path": str(ledger_path),
            "present": False}
    obj, err = _read_json(state_path)
    if obj is None:
        bus.emit(source="signal_gate", kind="source_missing",
                 payload={"path": str(state_path), "reason": err})
        return info
    info.update(present=True, summary=_shallow_summary(obj))
    ledger_lines = 0
    if Path(ledger_path).exists():
        try:
            ledger_lines = sum(1 for _ in Path(ledger_path).open("r", encoding="utf-8"))
        except Exception:
            ledger_lines = -1
    info["ledger_lines"] = ledger_lines
    bus.emit(source="signal_gate", kind="signal_gate_state",
             payload={"summary": info["summary"], "ledger_lines": ledger_lines})
    return info


def collect_detection(
    bus: OcBus,
    builder: OcStateBuilder,
    report_path: Path,
    state_path: Path,
) -> dict:
    """检测架构 v1：报告（当轮）+ 状态机（连续计数），只读聚合。"""
    info = {
        "report_path": str(report_path),
        "state_path": str(state_path),
        "present": False,
    }
    report, err = _read_json(report_path)
    state, _ = _read_json(state_path)
    if report is None:
        builder.set_detection(info)
        bus.emit(source="detection", kind="source_missing",
                 payload={"path": str(report_path), "reason": err})
        return info

    detectors = report.get("detectors") or []
    verdicts: dict[str, int] = {}
    for d in detectors:
        v = str(d.get("verdict") or "UNKNOWN")
        verdicts[v] = verdicts.get(v, 0) + 1
    info.update(
        present=True,
        generated_at=report.get("generated_at"),
        n_detectors=len(detectors),
        verdicts=verdicts,
        state=state or {},
    )
    builder.set_detection(info)
    bus.emit(source="detection", kind="detection_summary",
             payload={"n_detectors": len(detectors), "verdicts": verdicts})
    return info


def collect_rechecks(
    bus: OcBus, builder: OcStateBuilder, scripts_dir: Path,
    run: bool = True, timeout: int = 30,
) -> None:
    """运行只读门控重检脚本，捕获退出码入状态。run=False 时仅登记 skipped。"""
    curated = [
        "_recheck_selfheal_freshness.py",
        "_recheck_audit_gate_order.py",
        "check_prediction_archive_continuity.py",
    ]
    for name in curated:
        script = Path(scripts_dir) / name
        if not script.exists():
            builder.set_recheck(name, None, note="script_missing")
            bus.emit(source="recheck", kind="source_missing",
                     payload={"name": name, "reason": "script_missing"})
            continue
        if not run:
            builder.set_recheck(name, None, note="skipped")
            continue
        try:
            proc = subprocess.run(
                [sys.executable, str(script)],
                cwd=str(script.parent), capture_output=True, text=True,
                timeout=timeout,
            )
            exit_code = proc.returncode
            tail = (proc.stdout or proc.stderr or "")[-400:].strip()
            builder.set_recheck(name, exit_code, note=tail)
            bus.emit(source="recheck", kind="recheck_exit",
                     payload={"name": name, "exit": exit_code, "tail": tail})
        except subprocess.TimeoutExpired:
            builder.set_recheck(name, None, note="timeout")
            bus.emit(source="recheck", kind="recheck_timeout", payload={"name": name})
        except Exception as e:
            builder.set_recheck(name, None, note=f"error:{e}")
            bus.emit(source="recheck", kind="recheck_error",
                     payload={"name": name, "error": str(e)})

def collect_learning_artifacts(
    bus: OcBus, builder: OcStateBuilder, json_path: Path,
    repo_root: Path | None = None,
) -> dict:
    """A 类学习产物观测（审计追溯 + 过程稳定性）。只读 + 写回提案接线。

    数据由 `scripts/learning_artifact_observatory.py` 产出（schema
    `oc.learning_artifacts/1.0`）；本函数做搬运与总线播报，**不做任何质量判定**
    —— 质量好坏需 >=100 期，判定权在 prediction_quality_audit，不在这里。

    【2026-11-07 打通学习写回·客户令】读到观测产物后，对 4 个 A 类候选产物各发
    一次 `oc_learning_writeback.propose`（每期记台账，可审计）。证据只携带观测层
    产物（当前值快照/quality_snapshot/convergence_verdict）；**双门批准位**要求
    证据显式携带 `double_gate.passed=True`，观测层不产 effect 边沿 ⇒ 诚实稳态 =
    DUAL_GATE_PENDING（提案可见、批准需双门证据，绝不无门写回）。
    `repo_root`：写回台账的仓库根；生产调用不传（默认仓库根），测试必须传 tmp。
    """
    info: dict = {"path": str(json_path), "present": False}
    obj, err = _read_json(json_path)
    if obj is None:
        bus.emit(source="learning_artifacts", kind="source_missing",
                 payload={"path": str(json_path), "reason": err})
        # 缺失也必须登记（否则 sources_missing 里看不到它，等于静默漏采）
        builder.set_learning_artifacts(info)
        return info
    conv = obj.get("convergence") or {}
    q = obj.get("quality_snapshot") or {}
    info.update(
        present=True,
        schema=obj.get("schema"),
        period=obj.get("period"),
        n_valid=obj.get("n_valid"),
        n_artifacts=obj.get("n_artifacts"),
        convergence_verdict=conv.get("verdict"),
        convergence_signals=conv.get("signals") or [],
        w_l1_delta_last=conv.get("w_l1_delta_last"),
        keys_churn_last=conv.get("keys_churn_last") or [],
        quality_available=bool(q.get("available")),
        calibration_verdict=q.get("calibration_verdict"),
        sources_missing=obj.get("sources_missing") or [],
    )
    # 写回提案接线（2026-11-07 客户令）：提案每期入台账；写回须双门证据。
    try:
        from .oc_learning_writeback import CANDIDATE_ARTIFACTS as _WB_CANDS
        from .oc_learning_writeback import propose as _wb_propose

        arts = obj.get("artifacts") or {}
        proposals: dict = {}
        for _art in _WB_CANDS:
            _a = arts.get(_art) or {}
            if not _a.get("valid_json"):
                continue
            _ev = {
                "current": _a.get("fields") or _a.get("weights") or {},
                "proposed": None,  # 观测层不越权产出新值；调整由自学习层显式产出
                "quality_snapshot": q,
                "convergence_verdict": conv.get("verdict"),
                # 【2026-11-08 B4 证据补强】收敛/质量明细入证据包，使双门评估与
                # 事后审计不必回翻观测产物——证据自足。
                "convergence_signals": conv.get("signals") or [],
                "w_l1_delta_last": conv.get("w_l1_delta_last"),
                "keys_churn_last": conv.get("keys_churn_last") or [],
                "calibration_verdict": q.get("calibration_verdict"),
                "quality_available": bool(q.get("available")),
                "sources_missing": obj.get("sources_missing") or [],
                "period": obj.get("period"),
                "source": "learning_artifact_sweep",
            }
            _rec = _wb_propose(_art, _ev, repo_root=repo_root)
            proposals[_art] = {
                "landable": _rec.get("landable"),
                "reason": _rec.get("reason"),
                "dual_gate": _rec.get("dual_gate"),
                "applied": _rec.get("applied"),
            }
        if proposals:
            info["writeback_proposals"] = proposals
    except Exception as _wp_e:  # 边界统一捕获：提案失败不影响观测主流程
        info["writeback_proposals_error"] = f"{type(_wp_e).__name__}:{_wp_e}"
    # 写回通道状态（2026-11-07 起：四重门默认开，landable 反映熔断开关状态）
    try:
        from .oc_learning_writeback import status as _wb_status

        info["writeback"] = _wb_status()
    except Exception as _wb_e:  # 边界统一捕获：状态取不到不影响观测
        info["writeback"] = {"landable_any": False, "error": f"{type(_wb_e).__name__}:{_wb_e}"}
    builder.set_learning_artifacts(info)
    bus.emit(
        source="learning_artifacts",
        kind="learning_artifact_snapshot",
        payload={
            "period": info["period"],
            "n_valid": info["n_valid"],
            "convergence": info["convergence_verdict"],
            "signals": info["convergence_signals"],
            "w_l1_delta_last": info["w_l1_delta_last"],
            "calibration_verdict": info["calibration_verdict"],
        },
    )
    return info
