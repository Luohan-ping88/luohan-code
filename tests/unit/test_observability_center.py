"""OC v1 单元测试：总线 schema、缺失源优雅跳过、观察计数、子系统聚合、轨迹归组。

纯 stdlib，不 import 任何重模型模块；也不 import monitor.pl5_guard/pl5_keepalive。
"""
import json
import sys
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[2]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from src.core.observability import (  # noqa: E402
    OcBus,
    OcStateBuilder,
    build_trajectory,
    collect_changepoint,
    collect_learning_actuators,
    collect_observations,
    collect_rechecks,
    collect_shadow,
    collect_signal_gate,
    collect_subsystem_states,
    propose_promotion,
    apply_promotion,
    OC_APPLY_ENABLED,
)
from src.core.observability import oc_control


def _drain(bus: OcBus):
    return list(bus._buf)


def test_bus_emit_schema(tmp_path):
    bus = OcBus(tmp_path / "bus.jsonl", mode="w")
    rec = bus.emit(source="x", kind="y", payload={"a": 1}, period="2026273")
    assert rec["schema_version"].startswith("oc.bus/")
    assert rec["correlation_id"]
    assert rec["source"] == "x" and rec["kind"] == "y"
    assert rec["payload"] == {"a": 1}
    assert bus.flush() == 1
    lines = (tmp_path / "bus.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1
    assert json.loads(lines[0])["period"] == "2026273"


def test_bus_mode_w_truncates(tmp_path):
    p = tmp_path / "bus.jsonl"
    p.write_text("stale\n", encoding="utf-8")
    OcBus(p, mode="w")
    assert p.read_text(encoding="utf-8") == ""


def test_collect_observations_missing_graceful(tmp_path):
    bus = OcBus(tmp_path / "bus.jsonl", mode="w")
    info = collect_observations(bus, tmp_path / "nope.jsonl")
    assert info["present"] is False
    kinds = [e.get("kind") for e in _drain(bus)]
    assert "source_missing" in kinds


def test_collect_observations_tallies(tmp_path):
    obs = tmp_path / "self_learning_observations.jsonl"
    rows = [
        {"ts": "t1", "period": "2026270", "category": "changepoint_insight", "payload": {}},
        {"ts": "t2", "period": "2026270", "category": "changepoint_insight", "payload": {}},
        {"ts": "t3", "period": "2026271", "category": "polarization_state", "payload": {}},
    ]
    obs.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows), encoding="utf-8")
    bus = OcBus(tmp_path / "bus.jsonl", mode="w")
    info = collect_observations(bus, obs)
    assert info["present"] is True
    assert info["line_count"] == 3
    assert info["categories"]["changepoint_insight"] == 2
    assert info["categories"]["polarization_state"] == 1


def test_subsystem_states_synthetic(tmp_path):
    models = tmp_path / "models"
    models.mkdir()
    (models / "signal_gate_state.json").write_text(
        json.dumps({"verdict": "BELOW_GATE", "n": 5}), encoding="utf-8")
    (models / "regime_exploiter_state.json").write_text(
        json.dumps({"regime": "WEAK"}), encoding="utf-8")
    bus = OcBus(tmp_path / "bus.jsonl", mode="w")
    builder = OcStateBuilder(tmp_path)
    collect_subsystem_states(bus, builder, models)
    assert builder.subsystem_states["signal_gate_state"]["present"] is True
    assert builder.subsystem_states["signal_gate_state"]["summary"]["verdict"] == "BELOW_GATE"
    assert len(builder.sources_missing) == 0


def test_subsystem_states_parse_error_graceful(tmp_path):
    models = tmp_path / "models"
    models.mkdir()
    (models / "broken_state.json").write_text("{not json", encoding="utf-8")
    bus = OcBus(tmp_path / "bus.jsonl", mode="w")
    builder = OcStateBuilder(tmp_path)
    collect_subsystem_states(bus, builder, models)
    assert builder.subsystem_states["broken_state"]["present"] is False
    assert len(builder.sources_missing) == 1


def test_self_state_excluded_from_aggregation(tmp_path):
    models = tmp_path / "models"
    models.mkdir()
    (models / "observability_center_state.json").write_text("{}", encoding="utf-8")
    (models / "real_state.json").write_text(json.dumps({"k": 1}), encoding="utf-8")
    bus = OcBus(tmp_path / "bus.jsonl", mode="w")
    builder = OcStateBuilder(tmp_path)
    collect_subsystem_states(bus, builder, models)
    assert "observability_center_state" not in builder.subsystem_states
    assert "real_state" in builder.subsystem_states


def test_shadow_missing_graceful(tmp_path):
    bus = OcBus(tmp_path / "bus.jsonl", mode="w")
    info = collect_shadow(bus, tmp_path / "shadow" / "orientation_head")
    assert info["present"] is False


def test_signal_gate_missing_graceful(tmp_path):
    bus = OcBus(tmp_path / "bus.jsonl", mode="w")
    info = collect_signal_gate(bus, tmp_path / "sg_state.json", tmp_path / "sg_ledger.jsonl")
    assert info["present"] is False


def test_changepoint_missing_graceful(tmp_path):
    bus = OcBus(tmp_path / "bus.jsonl", mode="w")
    info = collect_changepoint(bus, tmp_path / "changepoint_events.json")
    assert info["present"] is False


def test_rechecks_skip_when_disabled(tmp_path):
    # 植入占位的重检脚本，使其走到 skip 分支而非 script_missing 分支
    scripts_dir = tmp_path / "scripts"
    scripts_dir.mkdir()
    for name in ("_recheck_selfheal_freshness.py", "_recheck_audit_gate_order.py",
                 "check_prediction_archive_continuity.py"):
        (scripts_dir / name).write_text("# dummy\n", encoding="utf-8")
    bus = OcBus(tmp_path / "bus.jsonl", mode="w")
    builder = OcStateBuilder(tmp_path)
    collect_rechecks(bus, builder, scripts_dir, run=False)
    assert all(v.get("note") == "skipped" for v in builder.rechecks.values())


def test_trajectory_groups_by_period(tmp_path):
    obs = tmp_path / "obs.jsonl"
    rows = [
        {"ts": "t1", "period": "2026270", "category": "a", "payload": {"k": 1}},
        {"ts": "t2", "period": "2026271", "category": "b", "payload": {}},
    ]
    obs.write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")
    arch = tmp_path / "arch.json"
    arch.write_text(json.dumps([{"period": 2026270}, {"period": 2026271}]), encoding="utf-8")
    traj = build_trajectory(obs, arch)
    assert traj["periods_covered"] == 2
    assert traj["periods"]["2026270"]["categories"] == ["a"]
    assert traj["periods"]["2026270"]["has_prediction"] is True
    assert traj["periods"]["2026271"]["has_prediction"] is True


def test_trajectory_unknown_period_when_no_period(tmp_path):
    obs = tmp_path / "obs.jsonl"
    obs.write_text(json.dumps({"ts": "t", "category": "x", "payload": {}}), encoding="utf-8")
    traj = build_trajectory(obs, None)
    assert "unknown" in traj["periods"]


def test_oc_runtime_emits_to_tmp_bus(tmp_path):
    from src.core.observability import oc_runtime
    bus = tmp_path / "rt.jsonl"
    oc_runtime.emit_span(task_name="data_fetch", phase="start", start_time=1000.0, bus_path=bus)
    oc_runtime.emit_span(task_name="data_fetch", phase="end", start_time=1000.0, ok=True, bus_path=bus)
    lines = bus.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2
    rec = json.loads(lines[1])
    assert rec["task"] == "data_fetch" and rec["phase"] == "end" and rec["ok"] is True
    assert rec["duration_ms"] is not None


def test_oc_runtime_disabled_no_write(tmp_path):
    from src.core.observability import oc_runtime
    prev = oc_runtime.OC_RUNTIME_ENABLED
    oc_runtime.OC_RUNTIME_ENABLED = False
    try:
        bus = tmp_path / "rt.jsonl"
        oc_runtime.emit_span(task_name="x", phase="start", bus_path=bus)
        assert not bus.exists()
    finally:
        oc_runtime.OC_RUNTIME_ENABLED = prev


def test_oc_runtime_fail_open_on_bad_args(tmp_path):
    from src.core.observability import oc_runtime
    bus = tmp_path / "rt.jsonl"
    # 坏参数也不应外抛
    oc_runtime.emit_span(task_name="x", phase="start", start_time="not-a-float", bus_path=bus)
    assert bus.exists()


def test_collect_learning_actuators_synthetic(tmp_path):
    repo = tmp_path / "repo"
    (repo / "logs").mkdir(parents=True)
    (repo / "models").mkdir()
    (repo / "config").mkdir()
    (repo / "src" / "sub").mkdir(parents=True)
    (repo / "logs" / "experience_replay_policy.json").write_text(json.dumps({"w": 0.5}), encoding="utf-8")
    (repo / "logs" / "regret_weights.json").write_text(json.dumps({"r": 1}), encoding="utf-8")
    (repo / "logs" / "regime_state.json").write_text(json.dumps({"regime": "WEAK"}), encoding="utf-8")
    (repo / "logs" / "applied_strategy_weights.json").write_text(json.dumps({"e": 2}), encoding="utf-8")
    # O-115：verdict 必须由配置真源派生。此处显式给出 apply 开关（生产 config:53/54 均为 true），
    # 否则 regret/regime 只能报 UNKNOWN(不可读) —— 那是诚实但无信息的状态。
    (repo / "config" / "scheduler_config_v8.json").write_text(
        json.dumps(
            {
                "orientation_head": {"enabled": True, "apply_weight": 0.0},
                "prediction_enhancements": {"regret_apply": True, "regime_apply": True},
            }
        ),
        encoding="utf-8",
    )
    # 死代码：record_suggestion_outcome 有定义无调用；update_effect_model 完全不存在
    (repo / "src" / "sub" / "dead.py").write_text(
        "def record_suggestion_outcome():\n    pass\n", encoding="utf-8")

    bus = OcBus(tmp_path / "bus.jsonl", mode="w")
    builder = OcStateBuilder(tmp_path)
    findings = collect_learning_actuators(bus, builder, repo)
    assert findings["experience_replay"]["verdict"] == "REAL(unconditional)"
    # 【O-115 修正】原断言为 startswith("REAL(default OFF") —— 那是把 oc_control.py:70 的
    # **硬编码谎话**锁进测试：配置真源 config:53 实为 regret_apply=true。现改为
    # 「verdict 必须与配置真源同向」，即真源 true ⇒ REAL 且不得出现 OFF。
    assert findings["regret"]["verdict"].startswith("REAL(config:prediction_enhancements.regret_apply=true)")
    assert findings["regime"]["verdict"].startswith("REAL(config:prediction_enhancements.regime_apply=true)")
    assert findings["orientation_head"]["verdict"].startswith("SHADOW")
    assert findings["dead_code"]["record_suggestion_outcome"]["dead"] is True
    assert findings["dead_code"]["update_effect_model"]["dead"] is False
    assert builder.gates["learning_actuators"] is findings
    # 叙述 × 真源 不得矛盾（O-115 不变式）
    assert findings["source_consistency"]["mismatch_count"] == 0, findings["source_consistency"]


def test_learning_actuator_verdict_follows_config_truth(tmp_path):
    """apply 开关为 false 时 verdict 必须是 OFF；配置不可读时必须是 UNKNOWN。

    这条锁的是「叙述由真源派生」本身——无论真源说 on 还是 off，
    OC 都不得凭硬编码下结论。
    """
    _seq = {"n": 0}

    def _build(pe_block, write_cfg=True):
        _seq["n"] += 1
        repo = tmp_path / f"repo_{_seq['n']}"
        for sub in ("logs", "models", "config", "src"):
            (repo / sub).mkdir(parents=True, exist_ok=True)
        for name, payload in (
            ("experience_replay_policy.json", {"w": 0.5}),
            ("regret_weights.json", {"r": 1}),
            ("regime_state.json", {"regime": "WEAK"}),
        ):
            (repo / "logs" / name).write_text(json.dumps(payload), encoding="utf-8")
        if write_cfg:
            (repo / "config" / "scheduler_config_v8.json").write_text(
                json.dumps(pe_block), encoding="utf-8")
        bus = OcBus(repo / "bus.jsonl", mode="w")
        return collect_learning_actuators(bus, OcStateBuilder(repo), repo)

    off = _build({"prediction_enhancements": {"regret_apply": False, "regime_apply": False}})
    assert off["regret"]["verdict"].startswith("OFF(config:prediction_enhancements.regret_apply=false)")
    assert off["regime"]["verdict"].startswith("OFF(config:prediction_enhancements.regime_apply=false)")
    assert off["source_consistency"]["mismatch_count"] == 0, off["source_consistency"]

    unknown = _build({"orientation_head": {}}, write_cfg=True)
    assert unknown["regret"]["verdict"].startswith("UNKNOWN(")
    assert unknown["regime"]["verdict"].startswith("UNKNOWN(")
    # 真源不可读时不得凭空断言 OFF/REAL —— mismatch 必须仍为 0（未知不算矛盾）
    assert unknown["source_consistency"]["mismatch_count"] == 0, unknown["source_consistency"]


def test_propose_promotion_dry_run_default():
    out = propose_promotion(actuator="orientation_head")
    assert isinstance(out, dict)
    assert out.get("dry_run") is True
    assert "verdict" in out


def test_apply_promotion_no_data_blocks(tmp_path):
    """双门缺一即不通过 → applied=False，且绝不写台账（零生产变更）。"""
    repo = tmp_path / "repo"
    (repo / "logs").mkdir(parents=True)
    bus = OcBus(tmp_path / "bus.jsonl", mode="w")
    builder = OcStateBuilder(tmp_path)
    # effect_data 空：pairs / paired_diffs 都缺 → 双门 NO_DATA → 不通过
    res = apply_promotion(
        actuator="orientation_head", effect_data={}, repo_root=repo,
        apply_enabled=True, bus=bus, builder=builder,
    )
    assert res["double_gate_passed"] is False
    assert res["applied"] is False
    # 即便开关 ON，也不应写任何台账文件
    assert not (repo / "logs" / "oc_promotion_ledger.jsonl").exists()
    # builder 仍记录该决议（可观测，但不回写）
    assert builder.gates["apply_decisions"]["orientation_head"]["applied"] is False


def test_apply_promotion_switch_off_blocks(tmp_path, monkeypatch):
    """双门通过 + 开关 OFF（默认） → applied=False，不写台账。"""
    repo = tmp_path / "repo"
    (repo / "logs").mkdir(parents=True)

    def fake_run_sg(pairs, **kwargs):
        return {"verdict": "EDGE_DETECTED", "fdr_edge": True,
                "perm": {"perm_passed": True}}

    def fake_adjudicate(backtest):
        return ("EDGE_DETECTED", {"p_perm": 0.001, "n": 100})

    monkeypatch.setattr(
        oc_control, "_import_gates",
        lambda: (fake_run_sg, "EDGE_DETECTED", fake_adjudicate),
    )
    bus = OcBus(tmp_path / "bus.jsonl", mode="w")
    builder = OcStateBuilder(tmp_path)
    # apply_enabled 不传 → 走全局 OC_APPLY_ENABLED
    # 【2026-11-07 ADR-05 修订】全局开关默认开（客户令打通）；本测试锁「全局关⇒拦截」
    # 语义，故显式把全局闸门置关（与旧默认等价）。
    monkeypatch.setattr(oc_control, "OC_APPLY_ENABLED", False)
    res = apply_promotion(
        actuator="regime", effect_data={"pairs": [(1, 0.9, {"0": 1})],
                                        "paired_diffs": [0.1] * 100},
        repo_root=repo, bus=bus, builder=builder,
    )
    assert res["double_gate_passed"] is True
    assert res["apply_enabled"] is False
    assert res["applied"] is False
    assert not (repo / "logs" / "oc_promotion_ledger.jsonl").exists()


def test_apply_promotion_switch_on_writes_ledger(tmp_path, monkeypatch):
    """双门通过 + 显式 apply_enabled=True → 只写审计台账，不直接改生产预测。"""
    repo = tmp_path / "repo"
    (repo / "logs").mkdir(parents=True)

    def fake_run_sg(pairs, **kwargs):
        return {"verdict": "EDGE_DETECTED", "fdr_edge": True,
                "perm": {"perm_passed": True}}

    def fake_adjudicate(backtest):
        return ("EDGE_DETECTED", {"p_perm": 0.001, "n": 100})

    monkeypatch.setattr(
        oc_control, "_import_gates",
        lambda: (fake_run_sg, "EDGE_DETECTED", fake_adjudicate),
    )
    bus = OcBus(tmp_path / "bus.jsonl", mode="w")
    builder = OcStateBuilder(tmp_path)
    # ADR-05：显式 apply_enabled=True 只是「请求」，仍需全局闸门同意 ⇒ 测试须显式开闸
    monkeypatch.setattr(oc_control, "OC_APPLY_ENABLED", True)
    res = apply_promotion(
        actuator="regime", effect_data={"pairs": [(1, 0.9, {"0": 1})],
                                        "paired_diffs": [0.1] * 100},
        repo_root=repo, apply_enabled=True, bus=bus, builder=builder,
    )
    assert res["double_gate_passed"] is True
    assert res["apply_enabled"] is True
    assert res["applied"] is True
    ledger = repo / "logs" / "oc_promotion_ledger.jsonl"
    assert ledger.exists()
    lines = ledger.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1
    rec = json.loads(lines[0])
    assert rec["actuator"] == "regime"
    assert rec["detail"]["passed"] is True
    assert rec["written"] is True
    # 全局开关未被本测试改动（monkeypatch 自动还原）；类型契约保留
    assert isinstance(OC_APPLY_ENABLED, bool)


def test_oc_runtime_degraded_trace_on_write_failure(tmp_path, monkeypatch):
    """fail-open 但**不得静默**：写盘失败须落降级痕迹 + 进程内计数。"""
    from src.core.observability import oc_runtime
    deg = tmp_path / "deg.log"
    # 常量名契约：须以 _PATH 结尾才能被 conftest 的 O-8 反射隔离（见 oc_runtime 注释）
    monkeypatch.setattr(oc_runtime, "_RUNTIME_DEGRADED_LOG_PATH", deg)
    before = oc_runtime._DEGRADED_COUNT
    # bus_path 指向一个目录 → open("a") 必失败 → 走降级留痕分支
    oc_runtime.emit_span(task_name="x", phase="start", bus_path=tmp_path)
    assert deg.exists()
    rec = json.loads(deg.read_text(encoding="utf-8").splitlines()[0])
    assert rec["kind"] == "emit_span" and "error" in rec
    assert oc_runtime._DEGRADED_COUNT == before + 1


def test_apply_promotion_bus_emit_error_recorded(tmp_path):
    """bus.emit 失败不得静默：错误须显式记进 result['bus_emit_error']。"""
    repo = tmp_path / "repo"
    (repo / "logs").mkdir(parents=True)

    class _BadBus:
        def emit(self, **kwargs):
            raise RuntimeError("boom")

    # 不外抛，且错误被记录
    res = apply_promotion(actuator="regime", effect_data={}, repo_root=repo,
                          bus=_BadBus())
    assert res["double_gate_passed"] is False
    assert res["bus_emit_error"].startswith("RuntimeError")


def test_sea_registry_registered_and_conservative():
    """SEA 注册真源：已注册执行器返回预注册值(0.02 pp)；未注册返回 None（须保守）。"""
    from src.core.self_learn_guidance import constants as _c
    assert isinstance(_c.SEA_REGISTRY, dict)
    assert _c.get_sea("regime") == 0.02
    assert _c.get_sea("__nonexistent__") is None


def test_anti_conservative_hard_gate_end_to_end(tmp_path, monkeypatch):
    """§F 锁②（有牙齿）：anti_conservative 态下即便双门通过、开关开启，也不得标 EDGE、不得写台账。

    此前 anti_conservative 只是 `_classify` 的形参、生产链路从不传入 ⇒ 锁形同虚设。
    """
    repo = tmp_path / "repo"
    (repo / "logs").mkdir(parents=True)

    def fake_run_sg(pairs, **kwargs):
        return {"verdict": "EDGE_DETECTED", "fdr_edge": True,
                "perm": {"perm_passed": True, "p_perm": 0.001},
                "coverage": 0.3, "n_periods": 198, "n_cells": 5,
                "flagged_hit_rate": 0.95, "baseline": 0.80,
                "best_cell": {"position": "wan", "threshold": 0.6, "n": 59, "adj_p": 0.001}}

    def fake_adjudicate(backtest):
        return ("EDGE_DETECTED", {"p_perm": 0.001, "n": 100, "n_perm": 2000,
                                 "paired_diff": 0.05, "fdr_q": 0.01})

    monkeypatch.setattr(oc_control, "_import_gates",
                        lambda: (fake_run_sg, "EDGE_DETECTED", fake_adjudicate))
    effect = {"pairs": [(1, 0.9, {"0": 1})], "paired_diffs": [1.0, 1.0, 1.0]}

    # ADR-05：全局闸门与 anti 硬门**正交** —— 显式开全局闸门，使「anti 仍拒写」具备区分度
    monkeypatch.setattr(oc_control, "OC_APPLY_ENABLED", True)
    res = apply_promotion(actuator="regime", effect_data=effect, repo_root=repo,
                          apply_enabled=True, anti_conservative=True)
    assert res["double_gate_passed"] is True        # 门本身通过
    assert res["anti_conservative"] is True
    assert res["applied"] is False                  # 硬门：不得写台账
    assert res["blocked_by"] == "anti_conservative" # 契约：anti 与全局闸门正交，不得串味
    assert not (repo / "logs" / "oc_promotion_ledger.jsonl").exists()
    d = res["detail"]
    assert d["anti_conservative"] is True
    assert d["classification"]["overall"] == "INCONCLUSIVE_LOW_POWER"   # 恒非 EDGE
    assert d["classification"]["gate1"] == "INCONCLUSIVE_LOW_POWER"
    assert d["classification"]["gate2"] == "INCONCLUSIVE_LOW_POWER"

    # 对照（有区分度，防"恒拦"）：同参数、非 anti 时必须放行并标 EDGE
    ok = apply_promotion(actuator="regime", effect_data=effect, repo_root=repo,
                         apply_enabled=True, anti_conservative=False)
    assert ok["applied"] is True
    assert ok["detail"]["classification"]["overall"] == "EDGE"


def _fake_edge_gates(monkeypatch):
    """把双门换成恒 EDGE 的桩（供 anti/conservative/台账类用例复用）。"""

    def fake_run_sg(pairs, **kwargs):
        return {"verdict": "EDGE_DETECTED", "fdr_edge": True,
                "perm": {"perm_passed": True, "p_perm": 0.001},
                "coverage": 0.3, "n_periods": 198, "n_cells": 5,
                "flagged_hit_rate": 0.95, "baseline": 0.80,
                "best_cell": {"position": "wan", "threshold": 0.6, "n": 59, "adj_p": 0.001}}

    def fake_adjudicate(backtest):
        return ("EDGE_DETECTED", {"p_perm": 0.001, "n": 100, "n_perm": 2000,
                                 "paired_diff": 0.05, "fdr_q": 0.01})

    monkeypatch.setattr(oc_control, "_import_gates",
                        lambda: (fake_run_sg, "EDGE_DETECTED", fake_adjudicate))


def test_gate_health_conservative_and_anti_mapping(tmp_path, monkeypatch):
    """§F 全交叉映射：gate_health 显式给出时——conservative 不得判 NO_ACTIONABLE，
    anti_conservative 走硬门（即便双门通过也不写台账）。"""
    repo = tmp_path / "repo"
    (repo / "logs").mkdir(parents=True)
    _fake_edge_gates(monkeypatch)
    # ADR-05：显式 apply_enabled=True 只是「请求」，仍需全局闸门同意 ⇒ 测试须显式开闸
    monkeypatch.setattr(oc_control, "OC_APPLY_ENABLED", True)
    effect = {"pairs": [(1, 0.9, {"0": 1})], "paired_diffs": [1.0, 1.0, 1.0]}

    # conservative：只读分类按保守分支（EDGE 仍随门通过而标 EDGE，此处校验标签落档）
    cons_res = apply_promotion(actuator="regime", effect_data=effect, repo_root=repo,
                               apply_enabled=True, gate_health="conservative")
    assert cons_res["detail"]["gate_health"] == "conservative"
    assert cons_res["detail"]["conservative"] is True
    assert cons_res["detail"]["anti_conservative"] is False
    assert cons_res["applied"] is True          # conservative 不是硬门，放行不受影响

    # anti_conservative（经 gate_health 声明）：硬门，恒不写台账
    repo2 = tmp_path / "repo2"
    (repo2 / "logs").mkdir(parents=True)
    anti_res = apply_promotion(actuator="regime", effect_data=effect, repo_root=repo2,
                               apply_enabled=True, gate_health="anti_conservative")
    assert anti_res["anti_conservative"] is True
    assert anti_res["applied"] is False
    assert not (repo2 / "logs" / "oc_promotion_ledger.jsonl").exists()
    assert anti_res["detail"]["classification"]["overall"] == "INCONCLUSIVE_LOW_POWER"

    # 未知标签：既不判 conservative 也不判 anti（不得"兜底成保守"或"兜底成放行"）
    unk = apply_promotion(actuator="regime", effect_data=effect, repo_root=repo,
                          apply_enabled=False, gate_health="something_new")
    assert unk["detail"]["gate_health"] == "something_new"
    assert unk["detail"]["conservative"] is False
    assert unk["detail"]["anti_conservative"] is False


def test_ledger_record_carries_schema_version(tmp_path, monkeypatch):
    """台账硬化：追加行须带 schema_version（读者据此分派，勿靠"缺键=损坏"猜）。"""
    repo = tmp_path / "repo"
    (repo / "logs").mkdir(parents=True)
    _fake_edge_gates(monkeypatch)
    # ADR-05：显式 apply_enabled=True 只是「请求」，仍需全局闸门同意 ⇒ 测试须显式开闸
    monkeypatch.setattr(oc_control, "OC_APPLY_ENABLED", True)
    res = apply_promotion(actuator="regime",
                          effect_data={"pairs": [(1, 0.9, {"0": 1})], "paired_diffs": [1.0, 1.0]},
                          repo_root=repo, apply_enabled=True)
    assert res["applied"] is True
    ledger = repo / "logs" / "oc_promotion_ledger.jsonl"
    lines = [ln for ln in ledger.read_text(encoding="utf-8").splitlines() if ln.strip()]
    assert len(lines) == 1
    rec = json.loads(lines[0])
    assert rec["schema_version"] == 1
    assert rec["written"] is True and rec["actuator"] == "regime"


def test_classify_three_state():
    from src.core.observability.oc_control import (
        _classify, _CLASS_EDGE, _CLASS_NO_ACTIONABLE, _CLASS_INCONCLUSIVE,
    )
    assert _classify("EDGE_DETECTED", 999.0, 0.02) == _CLASS_EDGE
    assert _classify("BELOW_GATE", 0.001, None) == _CLASS_INCONCLUSIVE   # SEA 未注册
    assert _classify("BELOW_GATE", None, 0.02) == _CLASS_INCONCLUSIVE    # 无 MDE
    assert _classify("BELOW_GATE", 0.01, 0.02) == _CLASS_NO_ACTIONABLE   # MDE<=SEA
    assert _classify("BELOW_GATE", 0.05, 0.02) == _CLASS_INCONCLUSIVE    # MDE>SEA
    # anti_conservative：均不得出 EDGE
    assert _classify("EDGE_DETECTED", 0.0, 0.02, anti_conservative=True) == _CLASS_INCONCLUSIVE


def test_gate_mde_helpers():
    from src.core.observability.oc_control import _gate1_mde, _gate2_mde_raw
    assert _gate1_mde(0) is None and _gate1_mde(None) is None
    assert _gate1_mde(3136) is not None
    assert _gate1_mde(3136) > _gate1_mde(31360)          # 大 n -> 更小 MDE
    mde, nz, _sig = _gate2_mde_raw([0.0, 0.0, 0.0])       # 全零 -> 无有效样本
    assert mde is None and nz == 0
    mde2, nz2, sig2 = _gate2_mde_raw([1.0, -1.0, 0.0, 1.0])
    assert nz2 == 3 and mde2 is not None and sig2 is not None


def test_apply_promotion_detail_has_classification(tmp_path, monkeypatch):
    """apply_promotion 的 detail 必须带 ADR-01 三态标注（只读，不改放行）。"""
    repo = tmp_path / "repo"
    (repo / "logs").mkdir(parents=True)

    def fake_run_sg(pairs, **kwargs):
        return {"verdict": "EDGE_DETECTED", "fdr_edge": True, "perm": {"perm_passed": True},
                "coverage": 0.3, "n_periods": 198}

    def fake_adjudicate(backtest):
        return ("EDGE_DETECTED", {"p_perm": 0.001, "n": 100})

    monkeypatch.setattr(oc_control, "_import_gates",
                        lambda: (fake_run_sg, "EDGE_DETECTED", fake_adjudicate))
    res = apply_promotion(
        actuator="regime",
        effect_data={"pairs": [(1, 0.9, {"0": 1})], "paired_diffs": [0.1] * 100},
        repo_root=repo, apply_enabled=False,
    )
    d = res["detail"]
    assert d["classification"]["overall"] == "EDGE"
    assert d["sea"] == 0.02
    assert d["power"]["n_nonzero"] == 100


def test_null_provider_fail_closed():
    from src.core.observability import NullEffectDataProvider, load_effect_data_provider
    p = NullEffectDataProvider()
    assert p.pairs("regret") == [] and p.paired_diffs("regret") == []
    assert isinstance(load_effect_data_provider("."), NullEffectDataProvider)


def test_file_provider_fail_closed_without_deps(tmp_path):
    from src.core.observability import FileBackedEffectDataProvider
    p = FileBackedEffectDataProvider(tmp_path)  # 无 evaluator/df/features
    assert p.paired_diffs("regret") == []
    assert p.pairs("regret") == []              # 无数据仓库 -> 优雅 []


def test_file_provider_uses_injected_evaluator(tmp_path):
    from src.core.observability import FileBackedEffectDataProvider
    (tmp_path / "logs").mkdir()
    (tmp_path / "logs" / "regret_weights.json").write_text(
        json.dumps({"weights": {"stacking": 0.5, "hmm": 0.5}}), encoding="utf-8")

    class _FakeEval:
        def __init__(self):
            self.calls = []

        def backtest_paired_diffs(self, cand, base, df_raw, feature_cols, window):
            self.calls.append((cand, base, window))
            return [1.0, -1.0, 0.0, 1.0]

    ev = _FakeEval()
    p = FileBackedEffectDataProvider(tmp_path, evaluator=ev, df_raw=object(),
                                     feature_cols=["x"], test_window=7)
    assert p.paired_diffs_full("regret") == [1.0, -1.0, 0.0, 1.0]
    assert ev.calls and ev.calls[0][2] == 7
    assert p.paired_diffs_full("experience_replay") == []   # 无候选权重来源 -> 空


def test_build_production_provider_wires_and_failclosed(tmp_path):
    from src.core.observability import (
        build_production_effect_data_provider, FileBackedEffectDataProvider,
        NullEffectDataProvider,
    )

    class _FakeCollector:
        @staticmethod
        def load_processed_data():
            return object()

    class _FakeEv:
        collector = _FakeCollector()
        prediction_feature_cols = ["f1", "f2"]

        def backtest_paired_diffs(self, cand, base, df_raw, feature_cols, window):
            return [1.0, -1.0, 0.0]

    (tmp_path / "logs").mkdir()
    (tmp_path / "logs" / "regret_weights.json").write_text(
        json.dumps({"weights": {"stacking": 0.5, "hmm": 0.5}}), encoding="utf-8")

    p = build_production_effect_data_provider(tmp_path, evaluator_factory=_FakeEv)
    assert isinstance(p, FileBackedEffectDataProvider)
    assert p.paired_diffs_full("regret") == [1.0, -1.0, 0.0]

    # evaluator 构造抛异常 → fail-closed Null
    def _boom():
        raise RuntimeError("no evaluator")

    assert isinstance(build_production_effect_data_provider(tmp_path, evaluator_factory=_boom),
                      NullEffectDataProvider)

    # df_raw 为空 → fail-closed Null
    class _NoData(_FakeEv):
        class collector:  # type: ignore[no-redef]
            @staticmethod
            def load_processed_data():
                return None

    assert isinstance(build_production_effect_data_provider(tmp_path, evaluator_factory=_NoData),
                      NullEffectDataProvider)


def test_heavy_window_guard():
    from datetime import datetime
    from src.core.observability.oc_window_guard import in_heavy_block, should_defer
    # 禁止窗 [22:30, 07:00)
    assert in_heavy_block(datetime(2026, 10, 14, 23, 0)) is True
    assert in_heavy_block(datetime(2026, 10, 15, 6, 0)) is True
    assert in_heavy_block(datetime(2026, 10, 14, 22, 30)) is True
    assert in_heavy_block(datetime(2026, 10, 14, 22, 29)) is False
    assert in_heavy_block(datetime(2026, 10, 14, 7, 0)) is False
    assert in_heavy_block(datetime(2026, 10, 14, 14, 45)) is False
    # should_defer
    assert should_defer(datetime(2026, 10, 14, 14, 45), lock=False) == (False, "ok")
    assert should_defer(datetime(2026, 10, 14, 23, 0))[0] is True
    assert should_defer(datetime(2026, 10, 14, 14, 45), lock=True)[0] is True
    assert should_defer(datetime(2026, 10, 14, 23, 0), force=True) == (False, "force")


def test_classify_conservative_flags():
    """§F：样本不足 / 结构性不可达 / 非门 verdict ⇒ 不得出 NO_ACTIONABLE_EDGE。"""
    from src.core.observability.oc_control import (
        _classify, _CLASS_NO_ACTIONABLE, _CLASS_INCONCLUSIVE,
    )
    # MDE 很小（若单看 MDE 会判 NO_ACTIONABLE）但样本不足 ⇒ 必须保守
    assert _classify("BELOW_GATE", 0.001, 0.02, insufficient_sample=True) == _CLASS_INCONCLUSIVE
    assert _classify("BELOW_GATE", 0.001, 0.02, structurally_unreachable=True) == _CLASS_INCONCLUSIVE
    # NO_DATA / ERROR / 未知 verdict 一律不可判"无效应"
    assert _classify("NO_DATA", 0.001, 0.02) == _CLASS_INCONCLUSIVE
    assert _classify("ERROR", 0.001, 0.02) == _CLASS_INCONCLUSIVE
    assert _classify("NO_EDGE", 0.001, 0.02) == _CLASS_INCONCLUSIVE
    # 唯一允许出 NO_ACTIONABLE_EDGE 的组合
    assert _classify("BELOW_GATE", 0.001, 0.02) == _CLASS_NO_ACTIONABLE


def test_annotation_flags_direction_and_mde_source(tmp_path, monkeypatch):
    """功效标注须带：按门来源、power_sufficient、方向（含符号），且缺样本时强制保守。"""
    repo = tmp_path / "repo"
    (repo / "logs").mkdir(parents=True)

    def fake_run_sg(pairs, **kwargs):
        return {"verdict": "BELOW_GATE", "fdr_edge": False,
                "perm": {"perm_passed": False, "p_perm": 0.83},
                "coverage": 0.3, "n_periods": 198, "n_cells": 10,
                "flagged_hit_rate": 0.695, "baseline": 0.80,
                "best_cell": {"position": "wan", "threshold": 0.6, "n": 59, "adj_p": 0.9}}

    def fake_adjudicate(backtest):
        # n=20 < N_MIN(50) ⇒ insufficient_sample → 强制 BELOW_GATE（真门语义）
        return ("BELOW_GATE", {"p_perm": 0.5, "n": 20, "n_perm": 2000,
                              "paired_diff": -0.05, "insufficient_sample": True})

    monkeypatch.setattr(oc_control, "_import_gates",
                        lambda: (fake_run_sg, "EDGE_DETECTED", fake_adjudicate))
    res = apply_promotion(
        actuator="regime",
        effect_data={"pairs": [(1, 0.9, {"0": 1})], "paired_diffs": [1.0, -1.0, 0.0]},
        repo_root=repo, apply_enabled=False,
    )
    d = res["detail"]
    # 方向必须带符号保留（不得只取绝对值）
    assert d["direction"]["gate1_excess"] == pytest.approx(0.695 - 0.80)
    assert d["direction"]["gate2_paired_diff"] == pytest.approx(-0.05)
    # MDE 来源按门分锚标注
    assert "closed_form_binomial" in d["power"]["mde_source"]["gate1"]
    assert "n_nonzero" in d["power"]["mde_source"]["gate2"]
    # 样本不足 ⇒ gate2 功效恒不足 + 分类保守（即便 MDE 数值很小）
    assert d["power"]["insufficient_sample"] is True
    assert d["power"]["gate2_power_sufficient"] is False
    assert d["classification"]["gate2"] == "INCONCLUSIVE_LOW_POWER"
    assert d["classification"]["overall"] == "INCONCLUSIVE_LOW_POWER"


def test_run_oc_apply_cli_cannot_bypass_global_switch():
    """红线：--apply 只能叠加在 OC_APPLY_ENABLED 之上，不得成为绕过开关的后门。

    【2026-11-07 ADR-05 修订】全局开关默认开（客户令打通，env=0 熔断）；
    红线语义不变：effective = 全局 AND CLI 请求，CLI 单独 True 永不绕过全局关。
    """
    import scripts.run_oc_apply as probe

    probe.OC_APPLY_ENABLED = False
    assert probe.resolve_apply_enabled(True) is False   # 开关 OFF 时 CLI 无效
    assert probe.resolve_apply_enabled(False) is False
    try:
        probe.OC_APPLY_ENABLED = True
        assert probe.resolve_apply_enabled(True) is True
        assert probe.resolve_apply_enabled(False) is False
    finally:
        probe.OC_APPLY_ENABLED = True


def test_fuse_and_top8_helpers():
    from src.core.observability.oc_effect_data import _fuse_dists, _top8
    dists = {"a": [1.0] + [0.0] * 9, "b": [0.0, 1.0] + [0.0] * 8}
    f = _fuse_dists(dists, {"a": 1.0, "b": 1.0})
    assert f[0] == 0.5 and f[1] == 0.5
    # 缺任一模型 → None（fail-closed）
    assert _fuse_dists({"a": [1.0] + [0.0] * 9}, {"a": 1.0, "b": 1.0}) is None
    # top8 取前 8 索引（并列按索引序）
    t = _top8([1.0] + [0.0] * 9)
    assert 0 in t and 9 not in t and len(t) == 8


def test_paired_diffs_raw_recombination(tmp_path, monkeypatch):
    """廉价门二：raw_model_scores 逐期 6 模型分布按 base/cand 权重重组 → 命中差。"""
    from src.core.adaptive import signal_gate as SG
    (tmp_path / "raw").mkdir()
    (tmp_path / "archive").mkdir()
    (tmp_path / "logs").mkdir()
    lines = []
    for p, digs in ((100, [0, 1, 2, 3, 4]), (101, [5, 6, 7, 8, 9])):
        lines.append(f"{p} 2026010 " + " ".join(str(d) for d in digs))
    (tmp_path / "raw" / "pl5_history.txt").write_text("\n".join(lines), encoding="utf-8")
    recs = []
    for p in (100, 101):
        for pos in SG.POSITIONS:
            rec = {"period": p, "position": pos}
            for k in ("stacking", "hmm", "copula", "bsts", "mamba", "itransformer"):
                rec["p_" + k] = [0.1] * 10
            recs.append(json.dumps(rec))
    (tmp_path / "archive" / "raw_model_scores.jsonl").write_text("\n".join(recs), encoding="utf-8")
    # cand 权重 == DEFAULT_MODEL_WEIGHTS → 融合相同 → 命中差恒 0
    from src.core.self_learn_guidance.constants import DEFAULT_MODEL_WEIGHTS
    (tmp_path / "logs" / "regret_weights.json").write_text(
        json.dumps({"weights": dict(DEFAULT_MODEL_WEIGHTS)}), encoding="utf-8")

    monkeypatch.setattr(SG, "DATA_DIR", str(tmp_path))
    from src.core.observability import FileBackedEffectDataProvider
    p = FileBackedEffectDataProvider(tmp_path)
    diffs = p.paired_diffs("regret")
    assert len(diffs) == 10                     # 2 期 × 5 位
    assert all(d == 0.0 for d in diffs)         # cand==base → 无差异
    assert all(d in (-1.0, 0.0, 1.0) for d in diffs)
    # 无候选权重来源的执行器 → fail-closed []
    assert p.paired_diffs("orientation_head") == []
