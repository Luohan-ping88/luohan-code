"""T01 · 基础设施与共享约定验收（src/core/self_learn_health 包骨架）。

验收判据（DESIGN §5 T01）：
  ① 包可 import 且 ``load_config()`` 默认 ``enabled=false``；
  ② 本文件（schema 单测）全绿；
  ③ conftest 隔离生效断言——新包全部 ``_PATH``/``_DIR`` 常量被重定向到 tmp
     （测试后 logs/ 无新增文件）；
  ④ 旧记录缺键解析返回 ``LEGACY_UNCLASSIFIED`` 且不抛异常。

注意：本文件**只读**生产台账（learning_decision_history.json），绝不写入。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from src.core.self_learn_health import (  # noqa: E402
    SELF_LEARN_HEALTH_KEY,
    SelfLearnHealthConfig,
    STATE_BUCKETS_PATH,
    feature_enabled,
    load_config,
)
from src.core.self_learn_health import paths as health_paths  # noqa: E402
from src.core.self_learn_health import schema as health_schema  # noqa: E402

_REAL_CONFIG = Path(__file__).resolve().parents[2] / "config" / "scheduler_config_v8.json"
_REAL_DECISIONS = Path(__file__).resolve().parents[2] / "models" / "learning_decision_history.json"


def test_package_imports_and_defaults_disabled() -> None:
    """① 包可 import；``load_config()`` 在配置不可达时（测试内 _CONFIG_PATH 被隔离）
    必须 fail-closed 回退全 OFF。"""
    cfg = load_config()
    assert isinstance(cfg, SelfLearnHealthConfig)
    assert cfg.enabled is False
    assert cfg.bucket_registry_enabled is False
    assert cfg.entropy_enabled is False
    assert cfg.calibration_enabled is False
    assert cfg.stationarity_enabled is False
    assert cfg.overfit_ratio_enabled is False
    assert cfg.pattern_shadow_enabled is True
    assert cfg.min_periods == 60
    assert cfg.entropy_window == 20


def test_real_config_section_defaults_off() -> None:
    """①（续）显式读生产配置节：新增节存在、默认 OFF，且不破坏既有键。"""
    if not _REAL_CONFIG.exists():
        pytest.skip("生产配置缺失")
    data = json.loads(_REAL_CONFIG.read_text(encoding="utf-8"))
    assert SELF_LEARN_HEALTH_KEY in data
    # 既有键一个都不能少（只加不改）
    for key in ("data_fetch_time", "enabled", "process_governance", "direction_guidance"):
        assert key in data, f"既有键被破坏: {key}"
    cfg = load_config(_REAL_CONFIG)
    assert cfg.enabled is False
    assert cfg.pattern_shadow_enabled is True
    assert cfg.merit_quality_enabled is True  # 只读标注常开（非动作通道）


def test_pattern_shadow_respects_config_true() -> None:
    """【2026-09-27 客户指令】解除强制关闭闸门：配置写 pattern_shadow_enabled=true 即生效。

    旧铁律（四重门未过代码级恒 false）已被客户指令推翻：i.i.d. 重新定位为长期均衡
    基线校正基准而非硬约束，形态影子观察位尊重配置、默认开启，供自学习感知/学习。
    """
    payload = {"self_learn_health": {"enabled": True, "pattern_shadow_enabled": True}}
    cfg = load_config(_REAL_CONFIG)  # 保证模块可用
    assert cfg is not None
    # 直接走 load_config 的内部解析：伪造配置节
    import tempfile

    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as fh:
        json.dump(payload, fh)
        tmp_cfg = fh.name
    try:
        enabled = load_config(tmp_cfg)
    finally:
        Path(tmp_cfg).unlink(missing_ok=True)
    assert enabled.pattern_shadow_enabled is True, "形态影子通道应尊重配置 true（闸门已解除）"


def test_feature_enabled_gated_by_master_switch() -> None:
    """总开关关闭时，任何细粒度能力一律 False（fail-closed）。"""
    cfg = SelfLearnHealthConfig(enabled=False, bucket_registry_enabled=True)
    assert feature_enabled("bucket_registry", cfg) is False
    cfg2 = SelfLearnHealthConfig(enabled=True, bucket_registry_enabled=True, entropy_enabled=False)
    assert feature_enabled("bucket_registry", cfg2) is True
    assert feature_enabled("entropy", cfg2) is False
    assert feature_enabled("nonexistent_feature", cfg2) is False


def test_state_buckets_json_is_valid_true_source() -> None:
    """桶定义真源：可解析、≥8 桶、覆盖 ≥5 源；影子族默认 OFF。"""
    if not STATE_BUCKETS_PATH.exists():
        pytest.skip("桶定义真源缺失")
    data = json.loads(Path(STATE_BUCKETS_PATH).read_text(encoding="utf-8"))
    buckets = data.get("buckets") or []
    assert len(buckets) >= 8, f"注册桶数不足: {len(buckets)}"
    sources = {b.get("source") for b in buckets}
    assert len(sources) >= 5, f"覆盖源不足: {len(sources)}"
    shadow = [b for b in buckets if b.get("source") == "SHADOW_DISCRETE_PATTERN"]
    assert shadow, "形态影子族未注册"
    assert all(b.get("enabled") is False for b in shadow), "影子族必须默认 OFF"
    ids = [b.get("bucket_id") for b in buckets]
    assert len(ids) == len(set(ids)), "bucket_id 必须全局唯一"


# ---------------------------------------------------------------------------
# ③ conftest 隔离生效断言
# ---------------------------------------------------------------------------


def test_all_path_constants_follow_conftest_reflection_naming(tmp_path: Path) -> None:
    """③-a 命名约定：全部落盘路径常量以 ``_`` 开头且以 ``_PATH``/``_DIR`` 结尾。

    ``dir(mod)`` 会混入从别处 import 进来的同名后缀符号（如 ``LOGS_DIR``），
    故断言走 paths 模块的**显式登记表** ``LEDGER_PATH_CONSTANT_NAMES``
    ——新增路径必须同步登记，漏登记即漏隔离。
    """
    registered = tuple(health_paths.LEDGER_PATH_CONSTANT_NAMES)
    assert len(registered) >= 4, f"落盘路径常量过少: {registered}"
    for attr in registered:
        assert attr.startswith("_"), f"未以 _ 开头，conftest 反射会漏隔离: {attr}"
        assert attr.endswith("_PATH") or attr.endswith("_DIR"), f"未以 _PATH/_DIR 结尾: {attr}"
        assert isinstance(getattr(health_paths, attr), Path), f"非路径常量: {attr}"
    # 登记表之外不得再出现"漏登记"的落盘路径常量（本模块自定义的 Path 符号）
    undocumented = [
        name
        for name, value in vars(health_paths).items()
        if (name.endswith("_PATH") or name.endswith("_DIR"))
        and isinstance(value, Path)
        and name not in registered
    ]
    assert not undocumented, f"存在未登记的落盘路径常量（conftest 会漏隔离）: {undocumented}"


def test_conftest_isolation_redirects_all_paths_to_tmp(tmp_path: Path) -> None:
    """③-b 隔离生效：新包两个命名空间的全部落盘路径都被重定向到 tmp 沙箱。

    这是本项目反复踩过的坑——漏登记会导致测试直写生产 logs/ 台账。
    """
    import src.core.self_learn_health as pkg
    from tests.conftest import ISOLATION_EXEMPT_CONSTANTS

    for mod in (pkg, health_paths):
        leaked = []
        for attr in dir(mod):
            if not (attr.startswith("_") and (attr.endswith("_PATH") or attr.endswith("_DIR"))):
                continue
            value = getattr(mod, attr)
            if not isinstance(value, Path):
                continue
            # 与 conftest 同一豁免真源：读角色常量（如 _CONFIG_PATH）允许指向生产
            if f"{mod.__name__}.{attr}" in ISOLATION_EXEMPT_CONSTANTS:
                continue
            if str(tmp_path) not in str(value):
                leaked.append(f"{mod.__name__}.{attr}={value}")
        assert not leaked, f"以下路径未被 conftest 重定向到 tmp（会写生产台账）: {leaked}"


def test_experience_replay_merit_file_isolated_to_tmp(tmp_path: Path) -> None:
    """③-e 回归：``_MERIT_FILE`` 以 ``_FILE`` 结尾，不在 conftest 的 ``_PATH``/``_DIR``
    反射规则内，必须由 conftest 单独重定向。

    2026-09-27 实测事故：漏隔离导致测试内 ``merit_ledger()`` 直接覆写生产
    ``logs/experience_replay/merit_ledger.json``（该文件为派生件，已用真实
    prediction_records 重算恢复）。此用例锁定该补漏。
    """
    from src.core.learning import experience_replay as er

    assert str(tmp_path) in str(er._MERIT_FILE), (
        f"_MERIT_FILE 未被隔离到 tmp（会覆写生产台账）: {er._MERIT_FILE}"
    )


def test_health_ledger_dir_is_not_production_logs(tmp_path: Path) -> None:
    """③-c 兜底断言：台账根绝不能指向生产 logs/ 目录。"""
    prod_logs = (Path(__file__).resolve().parents[2] / "logs").resolve()
    redirected = Path(health_paths._HEALTH_LEDGER_DIR)
    assert prod_logs not in redirected.parents and redirected != prod_logs


def test_append_jsonl_writes_into_sandbox_only(tmp_path: Path) -> None:
    """③-d append_jsonl 只写沙箱路径；不创建任何生产目录。"""
    target = health_paths.merit_quality_path()
    assert str(tmp_path) in str(target), f"沙箱外落盘: {target}"
    ok = health_paths.append_jsonl(target, {"probe": 1})
    assert ok is True
    assert target.exists()
    lines = [ln for ln in target.read_text(encoding="utf-8").splitlines() if ln.strip()]
    assert len(lines) == 1
    assert json.loads(lines[0])["probe"] == 1


# ---------------------------------------------------------------------------
# ④ 向后兼容解析
# ---------------------------------------------------------------------------


def test_resolve_legacy_missing_bucket() -> None:
    """④ 旧记录缺 state_bucket_id → LEGACY_UNCLASSIFIED，计入 n 但不计熵。"""
    out = health_schema.resolve_legacy({"action": "keep"})
    assert out["bucket_id"] == "LEGACY_UNCLASSIFIED"
    assert out["schema_version"] == "1.0-legacy"
    assert out["counted_in_entropy"] is False
    assert out["status"] == "LEGACY_UNCLASSIFIED"
    assert out["missing_reasons"]


def test_parse_decision_record_never_raises() -> None:
    """④（续）任何输入都不抛异常：None / 非 dict / 空串 / 类型错乱。"""
    for bad in (None, 0, "x", [], {}, {"state_bucket_id": ""}, {"state_bucket_id": 123}):
        out = health_schema.parse_decision_record(bad)
        assert out["status"] in health_schema.ALL_STATUSES
        assert out["missing_reasons"], f"缺数必须登记 missing_reason: {bad!r}"
    legacy = health_schema.parse_decision_record({"state_bucket_id": ""})
    assert legacy["state_bucket_id"] == "LEGACY_UNCLASSIFIED"
    assert legacy["counted_in_entropy"] is False
    # 缺数不补零：值字段为 None 而非 0 / "" / []
    assert legacy["reason_codes"] is None
    assert legacy["gate_verdicts"] is None
    assert legacy["input_feature_hash"] is None


def test_parse_decision_record_with_new_fields() -> None:
    """新字段齐全时 status=OK 且计入熵。"""
    rec = {
        "state_bucket_id": "SWB_BREAKOUT_MULTI",
        "schema_version": "1.0",
        "reason_codes": ["breakout"],
        "gate_verdicts": {"fdr": "pass"},
        "input_feature_hash": "abc123",
    }
    out = health_schema.parse_decision_record(rec)
    assert out["status"] == "OK"
    assert out["counted_in_entropy"] is True
    assert out["state_bucket_id"] == "SWB_BREAKOUT_MULTI"
    assert out["reason_codes"] == ["breakout"]
    assert out["gate_verdicts"] == {"fdr": "pass"}


def test_real_decision_history_parses_without_exception() -> None:
    """④（续）现有 53 条历史决策反序列化**无异常**，且全部落 LEGACY_UNCLASSIFIED。"""
    if not _REAL_DECISIONS.exists():
        pytest.skip("生产决策台账缺失")
    records = json.loads(_REAL_DECISIONS.read_text(encoding="utf-8"))
    if isinstance(records, dict):
        records = records.get("records") or records.get("decisions") or []
    assert len(records) >= 1
    legacy_count = 0
    for rec in records:
        out = health_schema.parse_decision_record(rec)  # 绝不抛异常
        assert out["status"] in health_schema.ALL_STATUSES
        if out["state_bucket_id"] == "LEGACY_UNCLASSIFIED":
            legacy_count += 1
    # 改造前写入的历史记录必然缺 state_bucket_id（LEGACY）；【2026-09-27 修正】
    # T03 接线后新决策带 state_bucket_id（走新 schema 路径）——故断言改为：
    # ① 全部记录解析不抛异常（本意）；② 非 LEGACY 记录必须携带新 schema 标识，
    # 且 LEGACY 与新 schema 两条解析路径互斥覆盖全部记录（不丢不漏）。
    legacy_count = 0
    new_schema_count = 0
    for rec in records:
        out = health_schema.parse_decision_record(rec)  # 绝不抛异常
        assert out["status"] in health_schema.ALL_STATUSES
        if out["state_bucket_id"] == "LEGACY_UNCLASSIFIED":
            legacy_count += 1
        elif rec.get("state_bucket_id"):
            new_schema_count += 1
        else:
            pytest.fail(f"记录既非 LEGACY 也无新 schema 标识: {str(rec)[:120]}")
    assert legacy_count + new_schema_count == len(records)
    assert new_schema_count >= 1  # T03 接线已生效（至少 1 条带桶字段的决策）


def test_legacy_value_does_not_treat_zero_as_missing() -> None:
    """缺数不补零：0 / 0.0 / False / [] 是合法观测值，不得判为缺失。"""
    assert health_schema.legacy_value(0, default=None) == 0
    assert health_schema.legacy_value(0.0, default=None) == 0.0
    assert health_schema.legacy_value(False, default=None) is False
    assert health_schema.legacy_value([], default=None) == []
    assert health_schema.legacy_value(None, default=None) is None
    assert health_schema.legacy_value("", default=None) is None
    nan = float("nan")
    assert health_schema.legacy_value(nan, default=None) is None
