"""配置结构门（config schema 棘轮）的单元测试。

覆盖：schema 推导形态、缺键/类型漂移/新增键三态、数组不下钻、手写不变量。
O-8 纪律：全部用 ``tmp_path``，不写 config/ models/ logs/。
"""

from __future__ import annotations

import json
from pathlib import Path

from scripts.lint import config_schema_gate as gate
from src.core.utils import config_schema as cs


def test_derive_schema_shape_for_object():
    schema = cs.derive_schema({"a": 1, "b": True, "c": {"d": "x"}})
    assert schema["kind"] == "object"
    assert schema["required"] == ["a", "b", "c"]
    assert schema["types"] == {"a": "int", "b": "bool", "c": "object"}
    assert schema["children"]["c"]["required"] == ["d"]


def test_derive_schema_does_not_descend_arrays():
    schema = cs.derive_schema({"items": [{"x": 1}, {"y": 2}]})
    assert schema["children"]["items"] == {"kind": "array", "required": [], "types": []} or (
        schema["children"]["items"]["kind"] == "array"
        and "children" not in schema["children"]["items"]
    )


def test_missing_key_is_error():
    schema = cs.derive_schema({"a": 1, "b": 2})
    errors, _notes = cs.validate({"a": 1}, schema, name="c.json")
    assert any("缺少必需键" in e and "b" in e for e in errors)


def test_type_drift_is_error():
    schema = cs.derive_schema({"enabled": True, "n": 3})
    errors, _notes = cs.validate({"enabled": "true", "n": 3}, schema, name="c.json")
    assert any("enabled" in e and "类型" in e for e in errors)


def test_new_key_is_notice_not_error():
    schema = cs.derive_schema({"a": 1})
    errors, notes = cs.validate({"a": 1, "b": 2}, schema, name="c.json")
    assert errors == []
    assert any("新增键" in n for n in notes)


def test_number_accepts_int():
    schema = {"kind": "number"}
    errors, _ = cs.validate(3, schema, name="c.json")
    assert errors == []


def test_enum_and_range_constraints():
    schema = {"kind": "object", "required": [], "types": {},
              "enum": {"mode": ["a", "b"]}, "range": {"x": [0, 10]}}
    errors, _ = cs.validate({"mode": "c", "x": 11}, schema, name="c.json")
    assert any("允许集合" in e for e in errors)
    assert any("超出区间" in e for e in errors)


def test_invariant_requires_hhmm_and_stage_budgets():
    payload = {
        "data_fetch_time": "23:16",
        "evaluation_time": "bad",
        "stage_budgets": {"evaluation": {"target_minutes": 45}},
    }
    errs = gate.invariant_errors("scheduler_config_v8.json", payload)
    assert any("evaluation_time" in e for e in errs)
    assert any("feature_experiments" in e for e in errs)


def test_gate_roundtrip_on_tmp_configs(tmp_path: Path, monkeypatch):
    """基线 → 破坏 → 检出：用 tmp 目录替换 ROOT/config 与基线路径。"""
    cfg = tmp_path / "config"
    cfg.mkdir()
    (cfg / "demo.json").write_text(json.dumps({"enabled": True, "n": 2}), encoding="utf-8")
    baseline = tmp_path / "baseline.json"
    monkeypatch.setattr(gate, "ROOT", tmp_path)
    monkeypatch.setattr(gate, "CONFIG_DIR", cfg)
    monkeypatch.setattr(gate, "BASELINE", baseline)

    assert gate.snapshot() == 0
    assert gate.check() == 0

    (cfg / "demo.json").write_text(json.dumps({"enabled": True}), encoding="utf-8")
    assert gate.check() == 1  # 缺键必须被检出

    (cfg / "demo.json").write_text("{not json", encoding="utf-8")
    assert gate.check() == 1  # 解析失败必须被检出
