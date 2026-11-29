"""六维监督子系统采集器（每周期只读聚合，非阻断观测）。

整合现有审计/可观测基础设施，产出：
  - ``deliverables/supervisory/supervisor_<YYYYMMDD>.md``：每周期监督报告；
  - ``logs/supervisor_snapshot.json``：结构化快照（机器可读，state_registry 登记为 observation）。

六维：① 训练推理运行态 ② 逻辑策略 ③ 智能学习回灌机制 ④ 函数的应用
      ⑤ 超参数选定与激活策略 ⑥ 链路闭环态。

设计纪律：
  - 只读现有 ``logs/`` / ``models/`` / ``experiments/lockbox/`` / ``config/`` 文件，
    不加载模型、不重算统计、不写生产状态（仅写自身报告/快照）；
  - 任何文件缺失/损坏 → 该维度记 UNKNOWN，不抛异常（早期周期优雅降级）；
  - verdict 仅作态势感知，不作生产决策依据，不替代 recheck 报告与审计门。
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.core.utils.atomic_io import atomic_write_text  # noqa: E402

_TZ = timezone(timedelta(hours=8))
_STALE_HOURS = 48  # 日循环应 ~24h 刷新，给 48h 宽限

VERDICTS = ("PASS", "UNKNOWN", "WARN", "FAIL")
_V_RANK = {"PASS": 0, "UNKNOWN": 1, "WARN": 2, "FAIL": 3}


# ───────────────────────── 通用工具 ─────────────────────────

def _read_json(path: Path) -> Any:
    """防御式读取：缺失/损坏/非 JSON → 返回 {}（不抛）。"""
    try:
        if path.is_file():
            raw = json.loads(path.read_text(encoding="utf-8"))
            return raw
    except Exception:
        return {}
    return {}


def _age_hours(ts: Any) -> float | None:
    """ISO 时间戳距现在的小时数；解析失败 → None。"""
    if not isinstance(ts, str):
        return None
    try:
        s = ts.replace("Z", "+00:00")
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=_TZ)
        return (datetime.now(_TZ) - dt).total_seconds() / 3600.0
    except Exception:
        return None


def _file_age_hours(path: Path) -> float | None:
    try:
        if path.is_file():
            return (datetime.now(_TZ).timestamp() - path.stat().st_mtime) / 3600.0
    except Exception:
        return None
    return None


def _worst(verdicts: list[str]) -> str:
    if not verdicts:
        return "UNKNOWN"
    return max(verdicts, key=lambda v: _V_RANK.get(v, 1))


def _dim(verdict: str, evidence: dict[str, Any], source: str, updated_at: Any = None) -> dict:
    return {
        "verdict": verdict,
        "evidence": evidence,
        "source": source,
        "updated_at": updated_at,
    }


# ───────────────────────── 六维采集 ─────────────────────────

def _collect_training_runtime(root: Path) -> dict:
    """① 训练推理运行态：训练任务终态 + 学习历史末行 + 模型退化。"""
    ws = _read_json(root / "logs" / "workflow_state.json")
    tasks = ws.get("tasks") if isinstance(ws, dict) else None
    train_status = {}
    if isinstance(tasks, dict):
        for name, val in tasks.items():
            if "train" in name.lower() and isinstance(val, dict):
                train_status[name] = val.get("status")
    workflow_status = ws.get("workflow_status") if isinstance(ws, dict) else None
    ws_age = _age_hours(ws.get("updated_at")) if isinstance(ws, dict) else None

    lh = _read_json(root / "models" / "learning_history.json")
    last_learn = lh[-1] if isinstance(lh, list) and lh else {}
    learn_age = _age_hours(last_learn.get("timestamp")) if isinstance(last_learn, dict) else None

    sh = _read_json(root / "models" / "system_health.json")
    deg = sh.get("model_degeneracy") if isinstance(sh, dict) else {}
    deg_summary = deg.get("summary") if isinstance(deg, dict) else None
    degenerate = deg.get("degenerate_models") or deg.get("DEGENERATE") if isinstance(deg, dict) else None

    evidence = {
        "workflow_status": workflow_status,
        "train_tasks": train_status,
        "workflow_age_hours": round(ws_age, 1) if ws_age is not None else None,
        "last_learning_top8_accuracy": last_learn.get("top8_accuracy") if isinstance(last_learn, dict) else None,
        "learning_age_hours": round(learn_age, 1) if learn_age is not None else None,
        "model_degeneracy": deg_summary,
    }
    verdicts: list[str] = []
    if not ws:
        verdicts.append("UNKNOWN")
    else:
        if workflow_status and workflow_status != "completed":
            verdicts.append("FAIL")
        bad_train = [n for n, s in train_status.items() if s not in ("completed", "success", None)]
        if bad_train:
            verdicts.append("WARN")
        if ws_age is not None and ws_age > _STALE_HOURS:
            verdicts.append("WARN")
        if degenerate:
            verdicts.append("WARN")  # 已知退化登记，只告警不致命
        if not verdicts:
            verdicts.append("PASS")
    return _dim(_worst(verdicts), evidence, "logs/workflow_state.json + models/learning_history.json",
                ws.get("updated_at") if isinstance(ws, dict) else None)


def _collect_logic_strategy(root: Path) -> dict:
    """② 逻辑策略：信息哨兵 + 信号门。"""
    isnt = _read_json(root / "logs" / "information_sentinel.json")
    alert = isnt.get("alert") if isinstance(isnt, dict) else None
    isnt_age = _age_hours(isnt.get("generated_at")) if isinstance(isnt, dict) else None

    sg = _read_json(root / "models" / "signal_gate_state.json")
    sg_verdict = sg.get("verdict") if isinstance(sg, dict) else None
    sg_edge = sg.get("edge_detected") if isinstance(sg, dict) else None
    sg_age = _age_hours(sg.get("updated_at")) if isinstance(sg, dict) else None

    evidence = {
        "info_sentinel_alert": alert,
        "info_sentinel_n_period": isnt.get("n_period") if isinstance(isnt, dict) else None,
        "info_sentinel_age_hours": round(isnt_age, 1) if isnt_age is not None else None,
        "signal_gate_verdict": sg_verdict,
        "signal_gate_edge_detected": sg_edge,
        "signal_gate_age_hours": round(sg_age, 1) if sg_age is not None else None,
    }
    verdicts: list[str] = []
    if not isnt and not sg:
        verdicts.append("UNKNOWN")
    else:
        if alert is True:
            verdicts.append("WARN")  # 统计告警，非致命
        for age in (isnt_age, sg_age):
            if age is not None and age > _STALE_HOURS:
                verdicts.append("WARN")
        if not verdicts:
            verdicts.append("PASS")
    return _dim(_worst(verdicts), evidence, "logs/information_sentinel.json + models/signal_gate_state.json",
                isnt.get("generated_at") if isinstance(isnt, dict) else None)


def _collect_learning_feedback(root: Path) -> dict:
    """③ 智能学习回灌机制：学习决策 + 反馈 + 锁箱连续性。"""
    ldh = _read_json(root / "models" / "learning_decision_history.json")
    last_dec = ldh[-1] if isinstance(ldh, list) and ldh else {}
    dec_age = _age_hours(last_dec.get("timestamp")) if isinstance(last_dec, dict) else None

    flh = _read_json(root / "models" / "feedback_learning_history.json")
    n_feedback = len(flh) if isinstance(flh, list) else 0

    # 锁箱：期号连续性 + 新鲜度
    lb_dir = root / "experiments" / "lockbox"
    lb_files = sorted(lb_dir.glob("prospective_*.json")) if lb_dir.is_dir() else []
    lb = _read_json(lb_files[-1]) if lb_files else {}
    periods = lb.get("periods") if isinstance(lb, dict) else []
    n_periods = len(periods) if isinstance(periods, list) else 0
    gaps = 0
    if isinstance(periods, list) and len(periods) >= 2:
        sp = sorted(int(p) for p in periods)
        gaps = sum(1 for a, b in zip(sp, sp[1:]) if b - a > 1)
    lb_age = _age_hours(lb.get("updated_at")) if isinstance(lb, dict) else None

    sls = _read_json(root / "models" / "super_learning_state.json")
    sls_last = sls.get("last") if isinstance(sls, dict) else {}
    sls_action = sls_last.get("action") if isinstance(sls_last, dict) else None

    evidence = {
        "last_learning_action": last_dec.get("action") if isinstance(last_dec, dict) else None,
        "last_learning_confidence": last_dec.get("confidence") if isinstance(last_dec, dict) else None,
        "learning_decision_age_hours": round(dec_age, 1) if dec_age is not None else None,
        "n_feedback_records": n_feedback,
        "lockbox_n_periods": n_periods,
        "lockbox_gaps": gaps,
        "lockbox_age_hours": round(lb_age, 1) if lb_age is not None else None,
        "super_learning_last_action": sls_action,
    }
    verdicts: list[str] = []
    if not ldh and not lb:
        verdicts.append("UNKNOWN")
    else:
        if gaps > 0:
            verdicts.append("WARN")
        if lb_age is not None and lb_age > _STALE_HOURS:
            verdicts.append("WARN")
        if dec_age is not None and dec_age > _STALE_HOURS:
            verdicts.append("WARN")
        if not verdicts:
            verdicts.append("PASS")
    return _dim(_worst(verdicts), evidence,
                "models/learning_decision_history.json + experiments/lockbox/ + models/super_learning_state.json",
                lb.get("updated_at") if isinstance(lb, dict) else None)


def _collect_function_application(root: Path) -> dict:
    """④ 函数的应用：特征门覆盖率（active vs 旁路）。"""
    fg = _read_json(root / "models" / "feature_gate_state.json")
    tests = fg.get("tests") if isinstance(fg, dict) else []
    group_summary = fg.get("group_summary") if isinstance(fg, dict) else {}
    fg_age = _age_hours(fg.get("generated_at")) if isinstance(fg, dict) else None

    n_tests = len(tests) if isinstance(tests, list) else 0
    n_passed = n_structural = n_skipped = 0
    if isinstance(tests, list):
        for t in tests:
            if not isinstance(t, dict):
                continue
            v = t.get("verdict")
            if v == "PASSED_GATE":
                n_passed += 1
            elif v == "STRUCTURALLY_UNREACHABLE":
                n_structural += 1
            elif v == "SKIPPED":
                n_skipped += 1
    # group_summary 也有计数，交叉核对
    if isinstance(group_summary, dict) and n_tests == 0:
        for gv in group_summary.values():
            if isinstance(gv, dict):
                n_passed += int(gv.get("PASSED_GATE", 0) or 0)
                n_structural += int(gv.get("STRUCTURALLY_UNREACHABLE", 0) or 0)

    bfc = _read_json(root / "models" / "best_feature_config.json")
    best_cfg = bfc.get("best_config") if isinstance(bfc, dict) else {}
    configured_method = best_cfg.get("feature_selection_method") if isinstance(best_cfg, dict) else None

    coverage = round(n_passed / n_tests, 3) if n_tests else None
    evidence = {
        "n_feature_tests": n_tests,
        "n_passed_gate": n_passed,
        "n_structurally_unreachable": n_structural,
        "n_skipped": n_skipped,
        "feature_coverage": coverage,
        "configured_feature_method": configured_method,
        "feature_gate_age_hours": round(fg_age, 1) if fg_age is not None else None,
    }
    verdicts: list[str] = []
    if not fg:
        verdicts.append("UNKNOWN")
    else:
        if n_tests == 0:
            verdicts.append("WARN")
        if n_passed == 0 and n_tests > 0:
            verdicts.append("WARN")  # 无任何特征通过门
        if fg_age is not None and fg_age > _STALE_HOURS:
            verdicts.append("WARN")
        if not verdicts:
            verdicts.append("PASS")
    return _dim(_worst(verdicts), evidence, "models/feature_gate_state.json + models/best_feature_config.json",
                fg.get("generated_at") if isinstance(fg, dict) else None)


def _collect_hyperparameter_activation(root: Path) -> dict:
    """⑤ 超参数选定与激活策略：best_hyperparams 是否 applied + 新鲜度。"""
    bh = _read_json(root / "models" / "best_hyperparams.json")
    applied = bh.get("applied") if isinstance(bh, dict) else None
    bh_age = _age_hours(bh.get("last_updated")) if isinstance(bh, dict) else None
    best_cfg = bh.get("best_config") if isinstance(bh, dict) else {}
    selected_keys = sorted(best_cfg.keys()) if isinstance(best_cfg, dict) else []

    scw = _read_json(root / "models" / "strategy_combo_weights.json")
    scw_age = _age_hours(scw.get("updated_at")) if isinstance(scw, dict) else None
    n_combos = len(scw.get("weights")) if isinstance(scw, dict) and isinstance(scw.get("weights"), dict) else 0

    alr = _read_json(root / "models" / "adaptive_lr_state.json")
    alr_best = alr.get("best") if isinstance(alr, dict) else {}

    evidence = {
        "best_hyperparams_applied": applied,
        "selected_models": selected_keys,
        "best_hyperparams_age_hours": round(bh_age, 1) if bh_age is not None else None,
        "n_strategy_combos": n_combos,
        "strategy_weights_age_hours": round(scw_age, 1) if scw_age is not None else None,
        "adaptive_lr_best": {k: alr_best.get(k) for k in ("base_lr", "n_estimators", "schedule_type")}
        if isinstance(alr_best, dict) else None,
    }
    verdicts: list[str] = []
    if not bh:
        verdicts.append("UNKNOWN")
    else:
        if applied is False:
            verdicts.append("WARN")  # 已选定但未激活
        for age in (bh_age, scw_age):
            if age is not None and age > _STALE_HOURS:
                verdicts.append("WARN")
        if not verdicts:
            verdicts.append("PASS")
    return _dim(_worst(verdicts), evidence,
                "models/best_hyperparams.json + models/strategy_combo_weights.json + models/adaptive_lr_state.json",
                bh.get("last_updated") if isinstance(bh, dict) else None)


def _collect_closed_loop_stats(root: Path) -> dict:
    """闭环动作回路统计摘要（只读，并入⑥ 链路闭环态证据；缺失/损坏返回空）。

    来源：models/auto_action_state.json + models/auto_action_verify_state.json。
    纯聚合、不改变 verdict，让动作决策/验证计数/熔断状态在快照与报告中可见（方案D）。
    """
    aas = _read_json(root / "models" / "auto_action_state.json")
    vs = _read_json(root / "models" / "auto_action_verify_state.json")
    aas_ok = isinstance(aas, dict) and bool(aas)
    vs_ok = isinstance(vs, dict) and bool(vs)
    if not aas_ok and not vs_ok:
        return {}
    stats: dict[str, Any] = {}
    if aas_ok:
        stats["auto_action_mode"] = aas.get("mode")
        stats["auto_action_decision_count"] = aas.get("decision_count")
        stats["auto_action_consecutive_degraded"] = aas.get("consecutive_degraded")
        ld = aas.get("last_decision") if isinstance(aas.get("last_decision"), dict) else {}
        stats["auto_action_last"] = {
            "super_action": ld.get("super_action"),
            "final_action": ld.get("final_action"),
            "decision": ld.get("decision"),
            "will_execute": ld.get("will_execute"),
            "reason": ld.get("reason"),
        }
    if vs_ok:
        stats["auto_action_verify_cycle"] = vs.get("cycle")
        tracking = vs.get("tracking") if isinstance(vs.get("tracking"), dict) else {}
        totals = {"verified": 0, "failed": 0, "ineffective": 0, "pending": 0}
        for entry in tracking.values():
            if not isinstance(entry, dict):
                continue
            for k in totals:
                totals[k] += int(entry.get(k) or 0)
        stats["auto_action_verify_totals"] = totals
        breaker = vs.get("breaker") if isinstance(vs.get("breaker"), dict) else {}
        open_actions = sorted(
            a for a, b in breaker.items() if isinstance(b, dict) and b.get("open")
        )
        stats["auto_action_open_actions"] = open_actions
        guard = vs.get("guard") if isinstance(vs.get("guard"), dict) else {}
        stats["auto_action_guard_all_closed"] = guard.get("all_closed")
    return stats


def _collect_closed_loop(root: Path) -> dict:
    """⑥ 链路闭环态：周期不变量 + 系统健康 + 调度终态。"""
    ci = _read_json(root / "logs" / "cycle_invariants.json")
    ci_passed = ci.get("passed") if isinstance(ci, dict) else None
    ci_failed = ci.get("failed_checks") if isinstance(ci, dict) else []
    ci_n = len(ci.get("checks")) if isinstance(ci, dict) and isinstance(ci.get("checks"), list) else 0
    ci_age = _age_hours(ci.get("generated_at")) if isinstance(ci, dict) else None

    sh = _read_json(root / "models" / "system_health.json")
    overall = sh.get("overall") if isinstance(sh, dict) else None
    n_critical = len(sh.get("critical_reasons")) if isinstance(sh, dict) and isinstance(sh.get("critical_reasons"), list) else 0
    n_degraded = len(sh.get("degraded_reasons")) if isinstance(sh, dict) and isinstance(sh.get("degraded_reasons"), list) else 0

    st = _read_json(root / "logs" / "scheduler_v8_status.json")
    last_success = st.get("last_run_success") if isinstance(st, dict) else None
    success_count = st.get("last_run_success_count") if isinstance(st, dict) else None
    total = st.get("last_run_total") if isinstance(st, dict) else None
    failed = st.get("last_failed_tasks") if isinstance(st, dict) else []
    blocked = st.get("last_blocked_tasks") if isinstance(st, dict) else []

    evidence = {
        "cycle_invariants_passed": ci_passed,
        "cycle_invariants_checks": ci_n,
        "cycle_invariants_failed": ci_failed if isinstance(ci_failed, list) else ci_failed,
        "cycle_invariants_age_hours": round(ci_age, 1) if ci_age is not None else None,
        "system_health_overall": overall,
        "system_health_critical": n_critical,
        "system_health_degraded": n_degraded,
        "scheduler_last_run_success": last_success,
        "scheduler_success_count": success_count,
        "scheduler_total": total,
        "scheduler_failed_tasks": failed,
        "scheduler_blocked_tasks": blocked,
    }
    evidence.update(_collect_closed_loop_stats(root))
    verdicts: list[str] = []
    if not ci and not sh and not st:
        verdicts.append("UNKNOWN")
    else:
        if ci_passed is False:
            verdicts.append("FAIL")
        if last_success is False:
            verdicts.append("FAIL")
        if (failed or blocked):
            verdicts.append("FAIL")
        if n_critical > 0:
            verdicts.append("FAIL")
        if overall in ("degraded",):
            verdicts.append("WARN")  # degraded 是常态告警位，非致命
        if overall in ("critical", "down", "unhealthy"):
            verdicts.append("FAIL")
        if ci_age is not None and ci_age > _STALE_HOURS:
            verdicts.append("WARN")
        if not verdicts:
            verdicts.append("PASS")
    return _dim(_worst(verdicts), evidence,
                "logs/cycle_invariants.json + models/system_health.json + logs/scheduler_v8_status.json",
                ci.get("generated_at") if isinstance(ci, dict) else None)


# ───────────────────────── 聚合与渲染 ─────────────────────────

DIMENSIONS = [
    ("training_runtime", "① 训练推理运行态", _collect_training_runtime),
    ("logic_strategy", "② 逻辑策略", _collect_logic_strategy),
    ("learning_feedback", "③ 智能学习回灌机制", _collect_learning_feedback),
    ("function_application", "④ 函数的应用", _collect_function_application),
    ("hyperparameter_activation", "⑤ 超参数选定与激活策略", _collect_hyperparameter_activation),
    ("closed_loop", "⑥ 链路闭环态", _collect_closed_loop),
]
_DIM_ORDER = {key: i for i, (key, _label, _fn) in enumerate(DIMENSIONS)}

# ───────────────────────── 下一步行动建议（规则派生，纯观测不执行） ─────────────────────────

# P0 立即处置 / P1 排查确认 / P2 补齐观测或维持
_PRIORITIES = ("P0", "P1", "P2")
_P_RANK = {"P0": 0, "P1": 1, "P2": 2}
_ALL_CLEAR = {
    "dimension": "overall",
    "priority": "P2",
    "title": "六维全部 PASS：维持现状",
    "detail": "无需处置，继续按周期观测；若某维度转 WARN/FAIL 将在此给出针对性建议。",
}


def _rec(dimension: str, priority: str, title: str, detail: str) -> dict:
    return {"dimension": dimension, "priority": priority, "title": title, "detail": detail}


def _stale(age_val) -> bool:
    return isinstance(age_val, (int, float)) and age_val > _STALE_HOURS


def _build_recommendations(snapshot: dict) -> list[dict]:
    """根据六维 verdict + 证据派生建议；仅非 PASS 维度产出，按 P0→P1→P2 排序。

    纯规则、确定性、离线：不调用模型、不做生产决策、不自动执行，
    仅供人工研判与下周期计划参考。
    """
    recs: list[dict] = []
    for key, _label, _fn in DIMENSIONS:
        dim = snapshot["dimensions"].get(key, {})
        v = dim.get("verdict", "UNKNOWN")
        if v == "PASS":
            continue
        ev = dim.get("evidence") or {}
        base_pri = {"FAIL": "P0", "WARN": "P1", "UNKNOWN": "P2"}.get(v, "P2")
        n = len(recs)

        if key == "training_runtime":
            ws_status = ev.get("workflow_status")
            if ws_status and ws_status != "completed":
                recs.append(_rec(key, "P0", "训练主链未 completed",
                                 f"workflow_status={ws_status}：检查 training/incremental_training 失败原因并重跑失败段。"))
            if ev.get("model_degeneracy"):
                recs.append(_rec(key, base_pri, "复核模型退化登记",
                                 "存在退化模型登记：确认是否应降权/回退；对比 learning_history 末行 top8_accuracy 是否持续下滑。"))
            bad_train = [k for k, s in (ev.get("train_tasks") or {}).items()
                         if s not in ("completed", "success", None)]
            if bad_train:
                recs.append(_rec(key, base_pri, f"训练子任务状态异常：{bad_train}",
                                 "查阅对应任务日志，确认是否需要重训或修复数据。"))
            if _stale(ev.get("workflow_age_hours")) or _stale(ev.get("learning_age_hours")):
                recs.append(_rec(key, base_pri, "训练态证据陈旧（>48h）",
                                 "确认日循环 training 段是否被跳过或卡住。"))

        elif key == "logic_strategy":
            if ev.get("info_sentinel_alert") is True:
                recs.append(_rec(key, base_pri, "信息哨兵告警触发",
                                 "核查 information_sentinel 的漂移明细，确认是否为真实分布偏移（非数据噪声）。"))
            if ev.get("signal_gate_edge_detected") is True:
                recs.append(_rec(key, base_pri, "信号门检测到边沿",
                                 "结合 signal_gate verdict 与 horizon_drift，确认是否需要触发再评估。"))
            if _stale(ev.get("info_sentinel_age_hours")) or _stale(ev.get("signal_gate_age_hours")):
                recs.append(_rec(key, base_pri, "逻辑策略证据陈旧（>48h）",
                                 "确认信息哨兵 / 信号门扫描是否被跳过。"))

        elif key == "learning_feedback":
            gaps = ev.get("lockbox_gaps") or 0
            if isinstance(gaps, int) and gaps > 0:
                recs.append(_rec(key, base_pri, f"锁箱期号断档（{gaps} 处）",
                                 "检查 build_prospective_lockbox --sync 是否逐期执行，定位缺失期号的数据缺口。"))
            if (ev.get("n_feedback_records") or 0) == 0:
                recs.append(_rec(key, base_pri, "反馈学习尚无记录",
                                 "确认 feedback learning 是否启用，或数据量尚未达到触发阈值。"))
            if _stale(ev.get("lockbox_age_hours")) or _stale(ev.get("learning_decision_age_hours")):
                recs.append(_rec(key, base_pri, "学习回灌证据陈旧（>48h）",
                                 "确认 learning_decision 产出与锁箱 sync 是否运行。"))

        elif key == "function_application":
            n_tests = ev.get("n_feature_tests") or 0
            n_passed = ev.get("n_passed_gate") or 0
            if isinstance(n_tests, int) and n_tests > 0 and n_passed == 0:
                recs.append(_rec(key, base_pri, "无任何特征通过门",
                                 f"{n_tests} 项特征全被挡：复核 feature_gate 阈值与 best_feature_config.feature_selection_method，确认是否全被旁路。"))
            if isinstance(n_tests, int) and n_tests == 0:
                recs.append(_rec(key, base_pri, "特征门未产出测试结果",
                                 "确认 feature gate 扫描是否运行、输入特征是否齐备。"))
            if _stale(ev.get("feature_gate_age_hours")):
                recs.append(_rec(key, base_pri, "特征门证据陈旧（>48h）",
                                 "确认特征门扫描任务是否被跳过。"))

        elif key == "hyperparameter_activation":
            if ev.get("best_hyperparams_applied") is False:
                recs.append(_rec(key, base_pri, "最佳超参已选定但未激活",
                                 "best_hyperparams.applied=false：确认是否应 apply，或记录未激活原因（如等待锁箱验证）。"))
            if _stale(ev.get("best_hyperparams_age_hours")) or _stale(ev.get("strategy_weights_age_hours")):
                recs.append(_rec(key, base_pri, "超参/策略权重证据陈旧（>48h）",
                                 "确认超参扫描与策略组合权重刷新是否运行。"))

        elif key == "closed_loop":
            if ev.get("cycle_invariants_passed") is False:
                failed = ev.get("cycle_invariants_failed") or []
                recs.append(_rec(key, "P0", "周期不变量未通过",
                                 f"失败项：{failed}：立即定位并修复对应不变量。"))
            if ev.get("scheduler_last_run_success") is False or ev.get("scheduler_failed_tasks") or ev.get("scheduler_blocked_tasks"):
                recs.append(_rec(key, "P0", "调度终态异常",
                                 f"last_run_success={ev.get('scheduler_last_run_success')}，"
                                 f"失败任务={ev.get('scheduler_failed_tasks')}，"
                                 f"阻塞任务={ev.get('scheduler_blocked_tasks')}：立即排查并重跑。"))
            if (ev.get("system_health_critical") or 0) > 0 or ev.get("system_health_overall") in ("critical", "down", "unhealthy"):
                recs.append(_rec(key, "P0", "系统健康 critical",
                                 "按 system_health.critical_reasons 逐项处置。"))
            if ev.get("system_health_overall") == "degraded":
                recs.append(_rec(key, base_pri, "系统健康 degraded",
                                 "排查 degraded_reasons，确认是否为已知常态退化项。"))
            if _stale(ev.get("cycle_invariants_age_hours")):
                recs.append(_rec(key, base_pri, "闭环态证据陈旧（>48h）",
                                 "确认 cycle_invariants 与日循环是否完整执行。"))

        # 兜底：该维度非 PASS 但上面没匹配到具体规则 → 给一条补齐/排查建议
        if len(recs) == n:
            if v == "UNKNOWN":
                recs.append(_rec(key, "P2", f"补齐「{key}」观测",
                                 "该维度状态文件缺失或不可读：确认上游任务是否产出对应文件。"))
            else:
                recs.append(_rec(key, base_pri, f"排查「{key}」异常",
                                 f"verdict={v}：详见上方证据，人工研判根因。"))

    recs.sort(key=lambda r: (_P_RANK.get(r["priority"], 9), _DIM_ORDER.get(r["dimension"], 99)))
    return recs


def build_snapshot(root: Path) -> dict[str, Any]:
    """采集六维快照。任何维度异常不影响其余维度（逐维 try 隔离）。"""
    dims: dict[str, Any] = {}
    for key, _label, fn in DIMENSIONS:
        try:
            dims[key] = fn(root)
        except Exception as exc:  # 边界统一捕获：单维失败不拖垮整体
            dims[key] = _dim("UNKNOWN", {"error": repr(exc)}, fn.__name__)
    overall = _worst([d["verdict"] for d in dims.values()])
    snapshot = {
        "schema": "pl5.supervisor/1.1",
        "generated_at": datetime.now(_TZ).isoformat(),
        "overall": overall,
        "dimensions": dims,
    }
    recs = _build_recommendations(snapshot)
    snapshot["recommendations"] = recs
    snapshot["next_action"] = recs[0] if recs else dict(_ALL_CLEAR)
    return snapshot


def _render_markdown(snapshot: dict, root: Path) -> str:
    overall = snapshot.get("overall", "UNKNOWN")
    banner = {"PASS": "🟢 PASS", "WARN": "🟡 WARN", "FAIL": "🔴 FAIL", "UNKNOWN": "⚪ UNKNOWN"}.get(overall, overall)
    lines: list[str] = []
    lines.append(f"# PL5 六维监督报告 — {datetime.now(_TZ).strftime('%Y-%m-%d')}")
    lines.append("")
    lines.append(f"> 总览：**{banner}**  ｜  生成于 {snapshot.get('generated_at')}")
    lines.append("> 本报告为只读观测态势感知，不替代 recheck 深度复检与审计门，不作生产决策依据。")
    lines.append("")
    lines.append("## 维度总览")
    lines.append("")
    lines.append("| 维度 | 判定 | 关键证据 |")
    lines.append("|---|---|---|")
    for key, label, _fn in DIMENSIONS:
        d = snapshot["dimensions"].get(key, {})
        v = d.get("verdict", "UNKNOWN")
        ev = d.get("evidence", {})
        brief = ", ".join(f"{k}={ev[k]}" for k in list(ev)[:3] if ev.get(k) is not None)
        lines.append(f"| {label} | {v} | {brief} |")
    lines.append("")
    lines.append("## 下一步行动建议（按优先级）")
    lines.append("")
    lines.append("> 规则派生、仅供人工研判，不自动执行；P0=立即处置 / P1=排查确认 / P2=补齐观测或维持。")
    lines.append("")
    recs = snapshot.get("recommendations") or []
    if not recs:
        na = snapshot.get("next_action") or {}
        lines.append(f"- **{na.get('title', '六维全部 PASS：维持现状')}**：{na.get('detail', '')}")
    else:
        _pmark = {"P0": "🔴", "P1": "🟡", "P2": "⚪"}
        lines.append("| 优先级 | 维度 | 建议 | 说明 |")
        lines.append("|---|---|---|---|")
        for r in recs:
            mark = _pmark.get(r.get("priority"), "")
            lines.append(f"| {mark} {r.get('priority')} | {r.get('dimension')} | {r.get('title')} | {r.get('detail')} |")
    lines.append("")
    for key, label, _fn in DIMENSIONS:
        d = snapshot["dimensions"].get(key, {})
        lines.append(f"## {label}")
        lines.append("")
        lines.append(f"- **判定**：{d.get('verdict')}")
        lines.append(f"- **证据源**：`{d.get('source')}`")
        if d.get("updated_at"):
            lines.append(f"- **证据时间**：{d.get('updated_at')}")
        ev = d.get("evidence", {})
        if ev:
            lines.append("- **细节**：")
            for k, val in ev.items():
                lines.append(f"  - {k}: {json.dumps(val, ensure_ascii=False) if not isinstance(val, str) else val}")
        lines.append("")
    return "\n".join(lines)


# ───────────────────────── 入口 ─────────────────────────

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="PL5 六维监督子系统采集器")
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--report-dir", type=Path, default=ROOT / "deliverables" / "supervisory")
    parser.add_argument("--snapshot-path", type=Path, default=ROOT / "logs" / "supervisor_snapshot.json")
    args = parser.parse_args(argv)

    root = args.root.resolve()
    snapshot = build_snapshot(root)

    # json 快照（机器可读）
    args.snapshot_path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(
        args.snapshot_path,
        json.dumps(snapshot, ensure_ascii=False, indent=2),
    )

    # md 报告
    args.report_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(_TZ).strftime("%Y%m%d")
    md_path = args.report_dir / f"supervisor_{stamp}.md"
    md_path.write_text(_render_markdown(snapshot, root), encoding="utf-8")

    print(f"[supervisor] overall={snapshot['overall']} dimensions={len(snapshot['dimensions'])}")
    print(f"[supervisor] snapshot: {args.snapshot_path}")
    print(f"[supervisor] report:   {md_path}")
    for key, label, _fn in DIMENSIONS:
        print(f"[supervisor]   {label}: {snapshot['dimensions'][key]['verdict']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
