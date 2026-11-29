# -*- coding: utf-8 -*-
"""SSL 产物桥接层：训练 / 预测同口径、默认关闭、可回退、异常显式。

设计约束（2026-11-07 客户拍板「完善并收口自监督预训练产物接入主链」）：

* 顶层**不 import 任何重模块**（numpy / pandas / sklearn / pickle），保证默认关闭路径零副作用。
* ``PL5_SSL_BRIDGE`` 是唯一运行期启用总开关；``config/ssl_bridge.json`` 是唯一参数真源。
  两者冲突（env 启用但 config.enabled=false）时**显式抛错**，⛔ 绝不静默降级。
* 启用态读取离线产物并校验 schema / report_version / verdict 白名单 / 可选字节 sha256；
  任何缺失、损坏、不兼容一律抛 :class:`SSLBridgeError`，带 phase / artifact_path / reason，
  便于定位（客户对「静默成功」零容忍）。
* ``build_ssl_context("train")`` 与 ``build_ssl_context("predict")`` 共用同一实现、同一配置、
  同一产物；除 phase 外所有字段必须逐位一致，由 :func:`assert_consistent` 钉死。
* 产物终态 ``NOT_ADMITTED`` 未准入 ⇒ ``apply_to_prediction=false`` 恒定：参数**只用于一致性
  守护与审计留痕，不参与任何预测数值计算**（D6 未验证不进生产 / 171 列契约锁定）。
* 关掉总开关即恢复逐字节等价（D5 可回退）；本模块只读，绝不写 logs/ models/ data/
  health/ config/ 等生产哨兵根。
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any, Mapping

__all__ = [
    "SSLBridgeError",
    "SSLBridgeConfig",
    "SSLContext",
    "ENV_SWITCH",
    "SCHEMA_VERSION",
    "build_ssl_context",
    "assert_consistent",
    "describe",
    "load_config",
]

# src/core/ssl_pretrain/bridge.py -> parents[3] == 仓库根 F:/PL5
ROOT: Path = Path(__file__).resolve().parents[3]
CONFIG_PATH: Path = ROOT / "config" / "ssl_bridge.json"

ENV_SWITCH = "PL5_SSL_BRIDGE"
SCHEMA_VERSION = "1.0"
DISABLED_VALUES = frozenset({"", "0", "false", "off", "no"})
ENABLED_VALUES = frozenset({"1", "true", "on", "yes"})
VALID_PHASES = frozenset({"train", "predict"})

# O-37 命名空间锁：字面量必须等于 PL5 + 完整模块路径，否则日志渲染标签会漂移。
logger = logging.getLogger("PL5.src.core.ssl_pretrain.bridge")

_REQUIRED_CONFIG_KEYS = (
    "enabled", "schema_version", "artifact_path", "artifact_sha256",
    "expected_report_version", "verdict_allowlist", "require_contract_cols",
    "feature_contract_source", "apply_to_prediction", "on_error",
)
_REQUIRED_ARTIFACT_KEYS = (
    "report_version", "generated_at", "final_verdict", "snapshot_sha256",
    "online_delta_s", "config_snapshot",
)


class SSLBridgeError(RuntimeError):
    """桥接失败：任何失败都必须显式抛出并留痕，⛔ 禁止静默降级。

    Attributes:
        phase: ``train`` / ``predict`` / ``config`` / ``unknown``。
        artifact_path: 相关产物路径（配置阶段为配置路径）。
        reason: 可直接定位的失败原因。
    """

    def __init__(self, phase: str, artifact_path: str, reason: str) -> None:
        self.phase = phase
        self.artifact_path = artifact_path
        self.reason = reason
        super().__init__(f"[ssl_bridge] phase={phase} artifact={artifact_path!r} reason={reason}")


def _fail(phase: str, path: str, reason: str) -> None:
    """统一记录 ERROR 后抛出，绝不吞异常。"""
    logger.error("[ssl_bridge] phase=%s artifact=%r reason=%s", phase, path, reason)
    raise SSLBridgeError(phase, path, reason)


@dataclass(frozen=True)
class SSLBridgeConfig:
    """``config/ssl_bridge.json`` 的解析结果（唯一参数真源）。"""

    enabled: bool
    schema_version: str
    artifact_path: str
    artifact_sha256: str
    expected_report_version: str
    verdict_allowlist: tuple[str, ...]
    require_contract_cols: int
    feature_contract_source: str
    apply_to_prediction: bool
    on_error: str


def _load_config() -> SSLBridgeConfig:
    """读取并校验配置；任何缺失 / 类型错误 / 不兼容一律显式抛错。"""
    try:
        raw = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    except FileNotFoundError:
        _fail("config", str(CONFIG_PATH.relative_to(ROOT)), "配置文件不存在")
    except (OSError, ValueError) as exc:
        _fail("config", str(CONFIG_PATH.relative_to(ROOT)), f"配置读取/解析失败: {exc!r}")
    if not isinstance(raw, dict):
        _fail("config", str(CONFIG_PATH.relative_to(ROOT)), "配置根节点必须是 JSON 对象")
    missing = [k for k in _REQUIRED_CONFIG_KEYS if k not in raw]
    if missing:
        _fail("config", str(CONFIG_PATH.relative_to(ROOT)), f"配置缺少必需键: {missing}")

    schema = str(raw["schema_version"])
    if schema != SCHEMA_VERSION:
        _fail("config", str(CONFIG_PATH.relative_to(ROOT)),
              f"schema_version 不匹配: 期望 {SCHEMA_VERSION!r}, 实际 {schema!r}")
    if raw["on_error"] != "raise":
        _fail("config", str(CONFIG_PATH.relative_to(ROOT)),
              f"on_error 必须为 'raise'（禁静默降级）, 实际 {raw['on_error']!r}")
    if bool(raw["apply_to_prediction"]) is not False:
        _fail("config", str(CONFIG_PATH.relative_to(ROOT)),
              "apply_to_prediction 必须为 false：NOT_ADMITTED 未准入，参数不得参与预测数值计算")
    try:
        cols = int(raw["require_contract_cols"])
        allow = tuple(str(x) for x in raw["verdict_allowlist"])
    except (TypeError, ValueError) as exc:
        _fail("config", str(CONFIG_PATH.relative_to(ROOT)), f"配置值类型错误: {exc!r}")
    if cols != 171:
        _fail("config", str(CONFIG_PATH.relative_to(ROOT)),
              f"require_contract_cols 必须锁定 171（契约禁弱化）, 实际 {cols}")
    if not allow:
        _fail("config", str(CONFIG_PATH.relative_to(ROOT)), "verdict_allowlist 不得为空")

    return SSLBridgeConfig(
        enabled=bool(raw["enabled"]),
        schema_version=schema,
        artifact_path=str(raw["artifact_path"]),
        artifact_sha256=str(raw["artifact_sha256"] or ""),
        expected_report_version=str(raw["expected_report_version"]),
        verdict_allowlist=allow,
        require_contract_cols=cols,
        feature_contract_source=str(raw["feature_contract_source"]),
        apply_to_prediction=False,
        on_error="raise",
    )


def load_config() -> SSLBridgeConfig:
    """公开的配置读取入口（供测试 / 运维核查单一真源）。"""
    return _load_config()


def _safe_relpath(raw: str) -> str:
    """拒绝绝对路径 / 盘符 / `..` 逃逸，返回规范化 posix 相对路径。"""
    text = str(raw).strip().replace("\\", "/")
    parts = tuple(p for p in PurePosixPath(text).parts if p not in ("", "."))
    if not parts or PurePosixPath(text).is_absolute() or ".." in parts:
        _fail("config", str(raw), "产物路径必须是仓库内相对路径，且不得含 '..' 逃逸")
    return str(PurePosixPath(*parts))


@dataclass(frozen=True)
class SSLContext:
    """训练 / 预测共用的只读上下文（除 phase 外必须逐位一致）。"""

    phase: str
    schema_version: str
    artifact_path: str
    artifact_sha256: str
    report_version: str
    generated_at: str
    verdict: str
    online_delta_s: float
    contract_cols: int
    apply_to_prediction: bool
    parameters_json: str
    feature_policy_json: str

    def parameters(self) -> dict[str, Any]:
        """预训练参数（稳定传递，只读）。"""
        return json.loads(self.parameters_json)

    def feature_policy(self) -> dict[str, Any]:
        """特征契约策略（171 列锁定，禁叠加、禁弱化）。"""
        return json.loads(self.feature_policy_json)

    def fingerprint(self) -> str:
        """除 phase 外的稳定指纹，用于训练 / 预测口径一致性校验。"""
        payload = {
            "schema_version": self.schema_version,
            "artifact_path": self.artifact_path,
            "artifact_sha256": self.artifact_sha256,
            "report_version": self.report_version,
            "generated_at": self.generated_at,
            "verdict": self.verdict,
            "online_delta_s": self.online_delta_s,
            "contract_cols": self.contract_cols,
            "apply_to_prediction": self.apply_to_prediction,
            "parameters": self.parameters(),
            "feature_policy": self.feature_policy(),
        }
        blob = json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
        return hashlib.sha256(blob).hexdigest()


def _load_artifact(cfg: SSLBridgeConfig, phase: str) -> dict[str, Any]:
    rel = _safe_relpath(cfg.artifact_path)
    path = ROOT / rel
    try:
        raw_bytes = path.read_bytes()
    except FileNotFoundError:
        _fail(phase, rel, "产物文件不存在；请先运行 scripts/ssl_bridge_prepare.py 固化离线产物")
    except OSError as exc:
        _fail(phase, rel, f"产物读取失败: {exc!r}")
    if cfg.artifact_sha256:
        actual = hashlib.sha256(raw_bytes).hexdigest()
        if actual != cfg.artifact_sha256:
            _fail(phase, rel,
                  f"产物字节 sha256 不匹配: 期望 {cfg.artifact_sha256}, 实际 {actual}")
    try:
        data = json.loads(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        _fail(phase, rel, f"产物 JSON 解析失败: {exc!r}")
    if not isinstance(data, dict):
        _fail(phase, rel, "产物根节点必须是 JSON 对象")
    missing = [k for k in _REQUIRED_ARTIFACT_KEYS if k not in data]
    if missing:
        _fail(phase, rel, f"产物缺少必需键: {missing}")
    if str(data["report_version"]) != cfg.expected_report_version:
        _fail(phase, rel,
              f"report_version 不匹配: 期望 {cfg.expected_report_version!r}, "
              f"实际 {data['report_version']!r}")
    if str(data["final_verdict"]) not in cfg.verdict_allowlist:
        _fail(phase, rel,
              f"final_verdict={data['final_verdict']!r} 不在白名单 {cfg.verdict_allowlist}；"
              f"未准入产物禁止接入主链")
    snapshot = str(data["snapshot_sha256"])
    if len(snapshot) != 64:
        _fail(phase, rel, f"snapshot_sha256 非法（应为 64 位 hex）: {snapshot!r}")
    if not isinstance(data["config_snapshot"], dict):
        _fail(phase, rel, "config_snapshot 必须是对象")
    return data


def build_ssl_context(phase: str, *, env: Mapping[str, str] | None = None) -> SSLContext | None:
    """构建训练 / 预测共用的 SSL 上下文。

    Args:
        phase: ``train`` 或 ``predict``。
        env: 可注入的环境映射（测试用）；默认读 ``os.environ``。

    Returns:
        ``None`` —— 总开关关闭（**零文件 I/O、零重模块 import、零日志写入**）；
        否则返回只读 :class:`SSLContext`。

    Raises:
        SSLBridgeError: 开关值非法、配置冲突、产物缺失/损坏/不兼容。
            ⛔ 启用态绝不静默降级。
    """
    if phase not in VALID_PHASES:
        _fail("unknown", "-", f"非法 phase={phase!r}，只允许 {sorted(VALID_PHASES)}")
    src = os.environ if env is None else env
    raw = str(src.get(ENV_SWITCH, "")).strip().lower()
    if raw in DISABLED_VALUES:
        return None
    if raw not in ENABLED_VALUES:
        _fail(phase, "-", f"{ENV_SWITCH}={raw!r} 非法；启用值 {sorted(ENABLED_VALUES)}，"
                          f"关闭值 {sorted(DISABLED_VALUES - {''})} 或留空")

    cfg = _load_config()
    if not cfg.enabled:
        _fail(phase, str(CONFIG_PATH.relative_to(ROOT)),
              f"{ENV_SWITCH}=1 但 config.enabled=false：两级开关冲突，拒绝静默降级")
    rel = _safe_relpath(cfg.artifact_path)
    data = _load_artifact(cfg, phase)
    snap = data["config_snapshot"]
    parameters = {
        "objective": snap.get("objective"),
        "drift_lambda": snap.get("drift_lambda"),
        "perturb_profile": snap.get("perturb_profile"),
        "seed": snap.get("seed"),
        "ab_arm": snap.get("ab_arm"),
        "offline_only": snap.get("offline_only"),
        "repeats": snap.get("repeats"),
        "snapshot_sha256": data["snapshot_sha256"],
        "final_verdict": data["final_verdict"],
    }
    feature_policy = {
        "contract_cols": cfg.require_contract_cols,
        "contract_source": cfg.feature_contract_source,
        "allow_feature_addition": False,
        "allow_feature_weakening": False,
        "apply_to_prediction": False,
        "note": "171 列契约锁定；SSL 产物只做一致性守护与审计留痕，不新增/不弱化任何特征",
    }
    ctx = SSLContext(
        phase=phase,
        schema_version=SCHEMA_VERSION,
        artifact_path=rel,
        artifact_sha256=hashlib.sha256((ROOT / rel).read_bytes()).hexdigest(),
        report_version=str(data["report_version"]),
        generated_at=str(data["generated_at"]),
        verdict=str(data["final_verdict"]),
        online_delta_s=float(data["online_delta_s"]),
        contract_cols=cfg.require_contract_cols,
        apply_to_prediction=False,
        parameters_json=json.dumps(parameters, sort_keys=True, ensure_ascii=False),
        feature_policy_json=json.dumps(feature_policy, sort_keys=True, ensure_ascii=False),
    )
    logger.info("[ssl_bridge] phase=%s artifact=%s sha256=%s report_version=%s "
                "verdict=%s contract_cols=%d apply_to_prediction=False fingerprint=%s",
                phase, rel, ctx.artifact_sha256[:16], ctx.report_version,
                ctx.verdict, ctx.contract_cols, ctx.fingerprint()[:16])
    return ctx


def assert_consistent(train: SSLContext | None, predict: SSLContext | None) -> None:
    """钉死训练 / 预测接入口径一致；不一致或单边启用一律显式抛错。"""
    if train is None and predict is None:
        return
    if train is None or predict is None:
        _fail("predict", "-" if predict is None else predict.artifact_path,
              f"训练/预测单边启用：train={'on' if train else 'off'}, "
              f"predict={'on' if predict else 'off'}；接入口径必须一致")
    if train.phase != "train" or predict.phase != "predict":
        _fail("predict", predict.artifact_path,
              f"phase 标注错误: train={train.phase!r}, predict={predict.phase!r}")
    a, b = train.fingerprint(), predict.fingerprint()
    if a != b:
        _fail("predict", predict.artifact_path,
              f"训练/预测产物指纹不一致: train={a}, predict={b}（禁止训练预测使用不同份产物）")


def describe(ctx: SSLContext | None) -> dict[str, Any]:
    """审计留痕用的结构化快照（不含任何可写生产字段）。"""
    if ctx is None:
        return {"enabled": False, "phase": None, "fingerprint": None}
    return {
        "enabled": True,
        "phase": ctx.phase,
        "artifact_path": ctx.artifact_path,
        "artifact_sha256": ctx.artifact_sha256,
        "report_version": ctx.report_version,
        "generated_at": ctx.generated_at,
        "verdict": ctx.verdict,
        "online_delta_s": ctx.online_delta_s,
        "contract_cols": ctx.contract_cols,
        "apply_to_prediction": ctx.apply_to_prediction,
        "fingerprint": ctx.fingerprint(),
    }
