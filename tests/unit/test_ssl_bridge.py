# -*- coding: utf-8 -*-
"""SSL 产物桥接层回归锁（2026-11-07）。

覆盖：默认关闭零文件 I/O、启用态正常返回、训练/预测同口径、产物与配置各类
损坏均显式抛 SSLBridgeError（禁静默降级）、生产配置默认关闭、零生产写入。

⛔ 全部在 tmp_path 沙箱内运行；不写 logs/ models/ data/ health/ config/。
⛔ 本文件不加入 daily_check.PYTEST_CRITICAL_FILES（新增测试无需同步加载期清单）。
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from src.core.ssl_pretrain import bridge

_MIN_ARTIFACT = {
    "report_version": "1.0.0",
    "generated_at": "2026-11-06T16:13:36",
    "final_verdict": "NOT_ADMITTED",
    "snapshot_sha256": "a" * 64,
    "online_delta_s": 0.0,
    "config_snapshot": {
        "objective": "f1_masked_denoise",
        "drift_lambda": [0.0, 0.05, 0.10, 0.20],
        "perturb_profile": "all",
        "seed": 20261106,
        "ab_arm": "both",
        "offline_only": True,
        "repeats": 200,
    },
}

_BASE_CONFIG = {
    "enabled": True,
    "schema_version": "1.0",
    "artifact_path": ".tmp/ssl_bridge/active.json",
    "artifact_sha256": "",
    "expected_report_version": "1.0.0",
    "verdict_allowlist": ["NOT_ADMITTED"],
    "require_contract_cols": 171,
    "feature_contract_source": "models/enhanced_predictor_v10.pkl",
    "apply_to_prediction": False,
    "on_error": "raise",
}


@pytest.fixture
def sandbox(tmp_path, monkeypatch):
    """把 bridge 的根与配置路径重定向到 tmp_path，返回配置/产物构造器。"""

    def build(*, artifact=None, config=None, write_artifact=True):
        (tmp_path / "config").mkdir(parents=True, exist_ok=True)
        (tmp_path / ".tmp" / "ssl_bridge").mkdir(parents=True, exist_ok=True)
        art_path = tmp_path / ".tmp" / "ssl_bridge" / "active.json"
        if write_artifact:
            art_path.write_text(
                json.dumps(_MIN_ARTIFACT if artifact is None else artifact, ensure_ascii=False),
                encoding="utf-8",
            )
        cfg = dict(_BASE_CONFIG)
        if config:
            cfg.update(config)
        cfg_path = tmp_path / "config" / "ssl_bridge.json"
        cfg_path.write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
        monkeypatch.setattr(bridge, "ROOT", tmp_path)
        monkeypatch.setattr(bridge, "CONFIG_PATH", cfg_path)
        monkeypatch.delenv(bridge.ENV_SWITCH, raising=False)
        return cfg_path, art_path

    return build


def _env(value: str | None = "1") -> dict[str, str]:
    return {} if value is None else {bridge.ENV_SWITCH: value}


# ── 默认关闭：零文件 I/O、零副作用 ────────────────────────────────────────


def test_default_off_zero_file_io(sandbox, monkeypatch):
    sandbox()
    original_bytes, original_text = Path.read_bytes, Path.read_text
    calls: list[str] = []

    def spy_bytes(self, *a, **k):
        calls.append(str(self))
        return original_bytes(self, *a, **k)

    def spy_text(self, *a, **k):
        calls.append(str(self))
        return original_text(self, *a, **k)

    monkeypatch.setattr(Path, "read_bytes", spy_bytes)
    monkeypatch.setattr(Path, "read_text", spy_text)
    assert bridge.build_ssl_context("train", env=_env(None)) is None
    assert bridge.build_ssl_context("predict", env=_env(None)) is None
    assert calls == [], f"默认关闭态不得读任何文件，实际 {calls}"


@pytest.mark.parametrize("value", ["", "0", "false", "off", "no", "FALSE", " Off ", "NO"])
def test_disabled_values_return_none(sandbox, value):
    sandbox()
    assert bridge.build_ssl_context("train", env=_env(value)) is None


@pytest.mark.parametrize("value", ["maybe", "2", "enable", "-1"])
def test_invalid_switch_raises_with_phase_and_reason(sandbox, value):
    sandbox()
    with pytest.raises(bridge.SSLBridgeError) as ei:
        bridge.build_ssl_context("train", env=_env(value))
    assert ei.value.phase == "train"
    assert "非法" in ei.value.reason


def test_invalid_phase_raises(sandbox):
    sandbox()
    with pytest.raises(bridge.SSLBridgeError) as ei:
        bridge.build_ssl_context("eval", env=_env(None))
    assert ei.value.phase == "unknown"


# ── 启用态：正常返回 + 训练/预测同口径 ────────────────────────────────────


def test_enabled_returns_readonly_context(sandbox):
    _, art = sandbox()
    ctx = bridge.build_ssl_context("train", env=_env("1"))
    assert ctx is not None
    assert ctx.phase == "train"
    assert ctx.verdict == "NOT_ADMITTED"
    assert ctx.contract_cols == 171
    assert ctx.apply_to_prediction is False
    assert ctx.report_version == "1.0.0"
    assert ctx.parameters()["objective"] == "f1_masked_denoise"
    assert ctx.parameters()["drift_lambda"] == [0.0, 0.05, 0.10, 0.20]
    assert ctx.feature_policy()["allow_feature_addition"] is False
    assert ctx.feature_policy()["allow_feature_weakening"] is False
    assert ctx.artifact_sha256 == hashlib.sha256(art.read_bytes()).hexdigest()


def test_train_predict_contexts_are_consistent(sandbox):
    sandbox()
    train = bridge.build_ssl_context("train", env=_env("1"))
    predict = bridge.build_ssl_context("predict", env=_env("1"))
    assert train is not None and predict is not None
    assert train.fingerprint() == predict.fingerprint()
    assert train.parameters() == predict.parameters()
    assert train.feature_policy() == predict.feature_policy()
    assert bridge.assert_consistent(train, predict) is None


def test_both_off_is_consistent(sandbox):
    sandbox()
    assert bridge.assert_consistent(None, None) is None


def test_single_side_enabled_raises(sandbox):
    sandbox()
    ctx = bridge.build_ssl_context("train", env=_env("1"))
    with pytest.raises(bridge.SSLBridgeError) as ei:
        bridge.assert_consistent(None, ctx)
    assert ei.value.phase == "predict"
    assert "单边启用" in ei.value.reason


def test_fingerprint_mismatch_raises(sandbox):
    # 训练读旧产物，预测读新产物（generated_at 不同）=> 必须显式拒绝
    sandbox()
    train = bridge.build_ssl_context("train", env=_env("1"))
    newer = dict(_MIN_ARTIFACT, generated_at="2026-11-07T01:00:00")
    (bridge.ROOT / ".tmp" / "ssl_bridge" / "active.json").write_text(
        json.dumps(newer, ensure_ascii=False), encoding="utf-8")
    predict = bridge.build_ssl_context("predict", env=_env("1"))
    with pytest.raises(bridge.SSLBridgeError) as ei:
        bridge.assert_consistent(train, predict)
    assert "指纹不一致" in ei.value.reason


def test_describe_is_structured(sandbox):
    sandbox()
    ctx = bridge.build_ssl_context("train", env=_env("1"))
    snap = bridge.describe(ctx)
    assert snap["enabled"] is True and snap["phase"] == "train"
    assert snap["fingerprint"] == ctx.fingerprint()
    assert snap["apply_to_prediction"] is False
    assert bridge.describe(None) == {"enabled": False, "phase": None, "fingerprint": None}


# ── 产物异常：全部显式抛错，禁静默降级 ────────────────────────────────────


def test_missing_artifact_raises(sandbox):
    sandbox(write_artifact=False)
    with pytest.raises(bridge.SSLBridgeError) as ei:
        bridge.build_ssl_context("train", env=_env("1"))
    assert ei.value.phase == "train"
    assert "不存在" in ei.value.reason
    assert "ssl_bridge_prepare" in ei.value.reason


def test_broken_json_raises(sandbox):
    _, art = sandbox()
    art.write_text("{not json", encoding="utf-8")
    with pytest.raises(bridge.SSLBridgeError) as ei:
        bridge.build_ssl_context("predict", env=_env("1"))
    assert ei.value.phase == "predict"
    assert "JSON 解析失败" in ei.value.reason


def test_missing_artifact_key_raises(sandbox):
    bad = dict(_MIN_ARTIFACT)
    del bad["config_snapshot"]
    sandbox(artifact=bad)
    with pytest.raises(bridge.SSLBridgeError) as ei:
        bridge.build_ssl_context("train", env=_env("1"))
    assert "缺少必需键" in ei.value.reason


def test_report_version_mismatch_raises(sandbox):
    sandbox(artifact=dict(_MIN_ARTIFACT, report_version="9.9.9"))
    with pytest.raises(bridge.SSLBridgeError) as ei:
        bridge.build_ssl_context("train", env=_env("1"))
    assert "report_version 不匹配" in ei.value.reason


def test_verdict_not_allowlisted_raises(sandbox):
    sandbox(artifact=dict(_MIN_ARTIFACT, final_verdict="ADMITTED"))
    with pytest.raises(bridge.SSLBridgeError) as ei:
        bridge.build_ssl_context("train", env=_env("1"))
    assert "白名单" in ei.value.reason


def test_invalid_snapshot_sha_raises(sandbox):
    sandbox(artifact=dict(_MIN_ARTIFACT, snapshot_sha256="short"))
    with pytest.raises(bridge.SSLBridgeError) as ei:
        bridge.build_ssl_context("train", env=_env("1"))
    assert "snapshot_sha256 非法" in ei.value.reason


def test_artifact_sha256_mismatch_raises(sandbox):
    sandbox(config={"artifact_sha256": "0" * 64})
    with pytest.raises(bridge.SSLBridgeError) as ei:
        bridge.build_ssl_context("train", env=_env("1"))
    assert "字节 sha256 不匹配" in ei.value.reason


def test_artifact_sha256_match_ok(sandbox):
    _, art = sandbox()
    digest = hashlib.sha256(art.read_bytes()).hexdigest()
    sandbox(config={"artifact_sha256": digest})
    assert bridge.build_ssl_context("train", env=_env("1")) is not None


def test_path_escape_rejected(sandbox):
    sandbox(config={"artifact_path": "../outside.json"})
    with pytest.raises(bridge.SSLBridgeError) as ei:
        bridge.build_ssl_context("train", env=_env("1"))
    assert "逃逸" in ei.value.reason or "相对路径" in ei.value.reason


# ── 配置异常：单一真源、冲突显式、绝不静默 ────────────────────────────────


def test_config_conflict_env_on_but_config_off_raises(sandbox):
    sandbox(config={"enabled": False})
    with pytest.raises(bridge.SSLBridgeError) as ei:
        bridge.build_ssl_context("train", env=_env("1"))
    assert "两级开关冲突" in ei.value.reason
    assert ei.value.phase == "train"


@pytest.mark.parametrize(
    "overrides, fragment",
    [
        ({"on_error": "warn"}, "on_error"),
        ({"apply_to_prediction": True}, "apply_to_prediction"),
        ({"require_contract_cols": 170}, "require_contract_cols"),
        ({"schema_version": "0.9"}, "schema_version"),
        ({"verdict_allowlist": []}, "verdict_allowlist"),
    ],
)
def test_invalid_config_raises(sandbox, overrides, fragment):
    sandbox(config=overrides)
    with pytest.raises(bridge.SSLBridgeError) as ei:
        bridge.build_ssl_context("train", env=_env("1"))
    assert fragment in ei.value.reason


def test_config_missing_key_raises(sandbox):
    cfg_path, _ = sandbox()
    data = json.loads(cfg_path.read_text(encoding="utf-8"))
    del data["artifact_path"]
    cfg_path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(bridge.SSLBridgeError) as ei:
        bridge.build_ssl_context("train", env=_env("1"))
    assert "缺少必需键" in ei.value.reason


def test_production_config_is_closed_by_default():
    """真源体检：生产配置必须默认关闭且禁改预测数值。

    【2026-11-08 客户令「智能决策为主，无需客户拍板」】verdict 白名单 = SSL 门
    自动裁决的两态（NOT_ADMITTED 未过门 / PASS 过门即自动准入）。
    """
    prod = json.loads(
        (Path(__file__).resolve().parents[2] / "config" / "ssl_bridge.json").read_text(
            encoding="utf-8"))
    assert prod["enabled"] is False
    assert prod["apply_to_prediction"] is False
    assert prod["on_error"] == "raise"
    assert prod["require_contract_cols"] == 171
    assert prod["verdict_allowlist"] == ["NOT_ADMITTED", "PASS"]
    assert prod["schema_version"] == bridge.SCHEMA_VERSION


def test_pass_verdict_artifact_is_auto_admitted(sandbox):
    """阳性对照：SSL 门 PASS（自动准入终态）的产物可被桥接层加载，无需人工批准。"""
    sandbox(artifact=dict(_MIN_ARTIFACT, final_verdict="PASS"),
            config={"verdict_allowlist": ["NOT_ADMITTED", "PASS"]})
    ctx = bridge.build_ssl_context("train", env=_env("1"))
    assert ctx.verdict == "PASS"


def test_enabled_path_writes_no_production_roots(sandbox, monkeypatch):
    """启用态只读：不得打开任何生产哨兵根下的文件做写操作。"""
    sandbox()
    opened: list[str] = []
    original_open = Path.open

    def spy_open(self, mode="r", *a, **k):
        if any(ch in mode for ch in "wax+"):
            opened.append(f"{self}:{mode}")
        return original_open(self, mode, *a, **k)

    monkeypatch.setattr(Path, "open", spy_open)
    assert bridge.build_ssl_context("train", env=_env("1")) is not None
    assert bridge.build_ssl_context("predict", env=_env("1")) is not None
    assert opened == [], f"启用态不得写任何文件，实际 {opened}"


def test_main_chain_hooks_are_symmetric_and_readonly():
    """AST 语义锁：fit()/predict() 接线对称、同口径、函数内 import。

    ⛔ 采用语义断言而非逐字锁（客户铁律）：验证调用点、phase 常量、
       一致性断言与 import 位置；并做反向注入验证锁本身有牙齿。
    ⚠ 2026-12-29 重构：fit() 的桥接段抽为子步骤 `_bind_ssl_train_context`，
       故"钩子"= 入口函数 + 其 SSL 子步骤；只盯 fit 函数体会变成假红。
    """
    import ast

    path = (Path(__file__).resolve().parents[2]
            / "src" / "core" / "models" / "enhanced_predictor.py")
    source = path.read_text(encoding="utf-8")
    tree = ast.parse(source)
    cls = next(n for n in tree.body
               if isinstance(n, ast.ClassDef) and n.name == "EnhancedPL5Predictor")
    funcs = {n.name: n for n in cls.body if isinstance(n, ast.FunctionDef)}

    def _calls(fn, name):
        return [
            c for c in ast.walk(fn)
            if isinstance(c, ast.Call)
            and ((isinstance(c.func, ast.Name) and c.func.id == name)
                 or (isinstance(c.func, ast.Attribute) and c.func.attr == name))
        ]

    def _phases(fn):
        return [c.args[0].value for c in _calls(fn, "build_ssl_context")
                if c.args and isinstance(c.args[0], ast.Constant)]

    # fit 侧 SSL 子步骤名（重构后桥接实现在此；入口必须调用它）
    FIT_SSL_STEP = "_bind_ssl_train_context"

    def _hooks(fname):
        """入口函数 + 其 SSL 子步骤（仅当入口确实调用了该子步骤）。"""
        nodes = [funcs[fname]]
        step = FIT_SSL_STEP if fname == "fit" else None
        if step and _calls(funcs[fname], step):
            nodes.append(funcs[step])
        return nodes

    def _phases_of(fname):
        return [p for node in _hooks(fname) for p in _phases(node)]

    def _calls_of(fname, name):
        return [c for node in _hooks(fname) for c in _calls(node, name)]

    assert "fit" in funcs and "predict" in funcs
    for fname in ("fit", "predict"):
        imports = [n for node in _hooks(fname) for n in ast.walk(node)
                   if isinstance(n, ast.ImportFrom) and n.module
                   and n.module.endswith("ssl_pretrain.bridge")]
        assert imports, f"{fname}() 缺少函数内桥接层 import（禁止改文件顶部）"
    assert _calls(funcs["fit"], FIT_SSL_STEP), \
        f"fit() 未调用 {FIT_SSL_STEP}()：SSL 训练侧钩子被架空"
    assert _phases_of("fit") == ["train"]
    assert _phases_of("predict") == ["predict"]
    assert _calls_of("predict", "assert_consistent"), "predict() 必须钉死口径一致"
    assert _calls_of("fit", "SSLBridgeError")
    assert _calls_of("predict", "SSLBridgeError")

    # 反向验证：篡改 predict 的 phase 后本锁必须能抓到
    corrupted = source.replace('build_ssl_context("predict")',
                               'build_ssl_context("train")', 1)
    assert corrupted != source, "反向注入未生效"
    bad = ast.parse(corrupted)
    bad_cls = next(n for n in bad.body
                   if isinstance(n, ast.ClassDef) and n.name == "EnhancedPL5Predictor")
    bad_predict = next(n for n in bad_cls.body
                       if isinstance(n, ast.FunctionDef) and n.name == "predict")
    assert _phases(bad_predict) != ["predict"], "AST 锁无牙齿：抓不到 phase 篡改"
