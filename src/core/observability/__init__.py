"""PL5 可观测中心（Observability Center）v1 — 只读聚合面。

整合智能自学习层（观察/影子/结构突变/变点）与门控层（contract/审计/B+H/SignalGate/O-74）
为单一观测总线 + 状态登记 + 全链路轨迹。

v1 纯只读、零行为变更、完全叠加（不碰 pkl / contract-lock / 生产主链）。
严禁 import monitor.pl5_guard / monitor.pl5_keepalive。
"""
from .oc_bus import EVENT_SCHEMA_VERSION, OcBus
from .oc_collectors import (
    collect_changepoint,
    collect_detection,
    collect_learning_artifacts,
    collect_observations,
    collect_rechecks,
    collect_shadow,
    collect_signal_gate,
    collect_subsystem_states,
)
from .oc_control import (
    OC_APPLY_ENABLED,
    apply_promotion,
    collect_learning_actuators,
    propose_promotion,
)
from .oc_effect_data import (
    EffectDataProvider,
    FileBackedEffectDataProvider,
    Gate2Status,
    NullEffectDataProvider,
    build_production_effect_data_provider,
    load_effect_data_provider,
)
from .oc_runtime import OC_RUNTIME_ENABLED, emit_span
from .oc_state import STATE_SCHEMA_VERSION, OcStateBuilder
from .oc_trajectory import build_trajectory
from .oc_window_guard import in_heavy_block, pre_audit_lock_active, should_defer

__all__ = [
    "OcBus", "EVENT_SCHEMA_VERSION",
    "OcStateBuilder", "STATE_SCHEMA_VERSION",
    "collect_observations", "collect_subsystem_states", "collect_shadow",
    "collect_changepoint", "collect_signal_gate", "collect_rechecks",
    "collect_detection",
    "collect_learning_artifacts",
    "build_trajectory",
    "OC_RUNTIME_ENABLED", "emit_span",
    "collect_learning_actuators", "propose_promotion",
    "apply_promotion", "OC_APPLY_ENABLED",
    "EffectDataProvider", "NullEffectDataProvider",
    "FileBackedEffectDataProvider", "Gate2Status", "load_effect_data_provider",
    "build_production_effect_data_provider",
    "in_heavy_block", "pre_audit_lock_active", "should_defer",
]
