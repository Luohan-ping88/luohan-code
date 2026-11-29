# -*- coding: utf-8 -*-
"""配置解析与契约校验（轻量模块，⛔ 顶层不 import 任何重依赖）。

8 个 ``PL5_SSL_*`` 开关键默认全关 / 全为保守值；启用语义沿用
``src/app/auto_scheduler_v8.py:3563`` 的 ``os.environ.get`` 范式：
值**不在** ``("0","false","off","no","")`` 才算启用。

产物目录必须落在 ``.tmp/`` 白名单内；拒绝 ``logs/`` ``models/``
``data/`` ``config/`` 等哨兵根，否则抛 :class:`SSLContractViolation`。
别名收敛：``PL5_SSL_OFFLINE_ONLY`` 与 ``PL5_SSL_PRETRAIN_OFFLINE_ONLY``
双键映射同一设置；显式给出的多个取值按「全部启用才算离线」保守收敛。
"""
from __future__ import annotations

import math
import os
import re
from dataclasses import asdict, dataclass
from pathlib import Path, PurePosixPath
from typing import Mapping

__all__ = [
    "SSLConfig",
    "SSLStageError",
    "SSLContractViolation",
    "resolve_config",
    "DISABLED_VALUES",
    "PROJECT_ROOT",
]

# src/core/ssl_pretrain/config.py -> parents[3] == 仓库根 F:/PL5
PROJECT_ROOT: Path = Path(__file__).resolve().parents[3]

DISABLED_VALUES: tuple[str, ...] = ("0", "false", "off", "no", "")

DEFAULT_ENV: dict[str, str] = {
    "PL5_SSL_PRETRAIN": "0",
    "PL5_SSL_OBJECTIVE": "f1_masked_denoise",
    "PL5_SSL_DRIFT_LAMBDA": "0.0,0.05,0.10,0.20",
    "PL5_SSL_PERTURB_PROFILE": "all",
    "PL5_SSL_SEED": "20261106",
    "PL5_SSL_AB_ARM": "both",
    "PL5_SSL_REPORT_DIR": ".tmp/ssl_pretrain_20261106/",
    "PL5_SSL_OFFLINE_ONLY": "1",
}

OFFLINE_ONLY_KEYS: tuple[str, ...] = (
    "PL5_SSL_OFFLINE_ONLY",
    "PL5_SSL_PRETRAIN_OFFLINE_ONLY",
)

_FORBIDDEN_ROOTS = frozenset(
    {
        "logs",
        "models",
        "data",
        "config",
        "health",
        "results",
        "src",
        "scripts",
        "tests",
        "monitor",
        "backups",
        "_archive",
    }
)
_ALLOWED_OBJECTIVES = frozenset({"f1_masked_denoise", "f1"})
_ALLOWED_PROFILES = frozenset({"all", "distribution", "pattern", "noise", "incomplete"})
_ALLOWED_ARMS = frozenset({"off", "on", "both"})


class SSLStageError(RuntimeError):
    """阶段执行失败：任何失败都必须显式抛出并留痕，⛔ 禁止静默降级。"""


class SSLContractViolation(SSLStageError):
    """契约违规（配置 / 目录白名单 / 依赖边界）。对应 CLI 退出码 3。"""


def _is_enabled(value: object) -> bool:
    """沿用既有范式：值不在关闭集合里才算启用。"""
    return str(value).strip().lower() not in DISABLED_VALUES


def _validate_report_dir(raw: str) -> str:
    """校验报告目录必须落在 ``.tmp/`` 下，返回规范化相对 posix 路径。

    Raises:
        SSLContractViolation: 绝对路径、盘符、``..`` 逃逸、非 ``.tmp`` 根、
            命中被拒根、或解析后不在 ``<ROOT>/.tmp`` 内。
    """
    text = str(raw).strip().replace("\\", "/")
    if not text:
        raise SSLContractViolation("PL5_SSL_REPORT_DIR 不得为空；必须落在 .tmp/ 下")
    if re.match(r"^[A-Za-z]:", text) or text.startswith("/"):
        raise SSLContractViolation(
            f"PL5_SSL_REPORT_DIR 必须为仓库内相对路径，实际={text!r}"
        )
    parts = tuple(p for p in PurePosixPath(text).parts if p not in ("", "."))
    if not parts or ".." in parts:
        raise SSLContractViolation(
            f"PL5_SSL_REPORT_DIR 含非法路径段或 '..' 逃逸，实际={text!r}"
        )
    if parts[0] != ".tmp":
        raise SSLContractViolation(
            f"PL5_SSL_REPORT_DIR 必须以 .tmp/ 开头（哨兵白名单），实际={text!r}；"
            "拒绝 logs/ models/ data/ config/ 等生产根"
        )
    bad = [p for p in parts[1:] if p.lower() in _FORBIDDEN_ROOTS]
    if bad:
        raise SSLContractViolation(
            f"PL5_SSL_REPORT_DIR 命中被拒目录段 {bad}，实际={text!r}；产物只落 .tmp/"
        )
    resolved = (PROJECT_ROOT / Path(*parts)).resolve()
    tmp_root = (PROJECT_ROOT / ".tmp").resolve()
    if not resolved.is_relative_to(tmp_root):
        raise SSLContractViolation(
            f"PL5_SSL_REPORT_DIR 解析后越过 .tmp 白名单：{resolved}"
        )
    return str(PurePosixPath(*parts))


@dataclass(frozen=True)
class SSLConfig:
    """8 个 ``PL5_SSL_*`` 开关的解析结果 + 1 个 CLI 注入的重复次数。

    Attributes:
        pretrain_enabled: 总开关是否启用（关闭时 ``is_active()`` 为 False）。
        objective: 预注册目标族，P0 仅 F1。
        drift_lambda: 合成漂移 λ0–λ3 四档，⛔ 不事后挑档。
        perturb_profile: 四类扰动 profile 选择。
        seed: A/B 同种子，⛔ 不按结果挑种子。
        ab_arm: 报告主臂标识（A/B 两臂始终同窗同数据同种子计算）。
        report_dir: 规范化后的 ``.tmp/`` 相对目录。
        offline_only: 是否仅作独立离线阶段（在线增量恒 0 秒）。
        offline_only_aliases: 本次生效的离线别名键（用于留痕）。
        repeats: 阴性对照 / 阳性对照 MC 次数，由 CLI ``--repeats`` 注入，非 env 开关。
    """

    pretrain_enabled: bool = False
    objective: str = "f1_masked_denoise"
    drift_lambda: tuple[float, ...] = (0.0, 0.05, 0.10, 0.20)
    perturb_profile: str = "all"
    seed: int = 20261106
    ab_arm: str = "both"
    report_dir: str = ".tmp/ssl_pretrain_20261106"
    offline_only: bool = True
    offline_only_aliases: tuple[str, ...] = ()
    repeats: int = 2000

    def is_active(self) -> bool:
        """总开关启用判定；关闭时阶段立即返回，不读数据、不 import 重模块。"""
        return bool(self.pretrain_enabled)

    def report_root(self) -> Path:
        """返回校验后的绝对报告目录（保证位于 ``.tmp/`` 下）。"""
        return _resolve_report_root(self.report_dir)

    def to_dict(self) -> dict:
        """JSON 友好的配置快照（含派生字段）。"""
        payload = asdict(self)
        payload["drift_lambda"] = [float(v) for v in self.drift_lambda]
        payload["offline_only_aliases"] = list(self.offline_only_aliases)
        payload["is_active"] = self.is_active()
        payload["report_root"] = str(self.report_root())
        return payload


def _resolve_report_root(report_dir: str) -> Path:
    """复核目录白名单并返回绝对路径（供 stage / report 写入前二次校验）。"""
    normalized = _validate_report_dir(report_dir)
    return (PROJECT_ROOT / normalized).resolve()


def resolve_config(env: Mapping[str, str] | None = None) -> SSLConfig:
    """解析 8 个 ``PL5_SSL_*`` 开关键。

    Args:
        env: 环境变量映射；``None`` 表示读取 ``os.environ``。传入空 dict 表示全默认。

    Returns:
        SSLConfig: 已通过契约校验的冻结配置。

    Raises:
        SSLContractViolation: 开关取值非法、目录越界、强度档数量/取值非法。

    Note:
        **回滚契约（总开关优先）**：``PL5_SSL_PRETRAIN`` 判定为关闭时，
        ``PL5_SSL_OBJECTIVE`` / ``PL5_SSL_DRIFT_LAMBDA`` /
        ``PL5_SSL_PERTURB_PROFILE`` / ``PL5_SSL_AB_ARM`` 是**启用态专属开关**，
        其取值不再解释、不再校验，直接返回 dormant 配置（安全默认值）。
        否则总开关已关、只要上述任一变量被写成非法值仍会抛错，
        回滚开关形同虚设（实测 ``PL5_SSL_PRETRAIN='0'`` + ``PL5_SSL_OBJECTIVE=''``
        会抛 :class:`SSLContractViolation`）。
        ``PL5_SSL_SEED`` 与 ``PL5_SSL_REPORT_DIR`` 不属启用态专属开关
        （前者要进 dormant 配置快照，后者是产物目录白名单），仍无条件校验。
    """
    source: dict[str, str] = (
        {str(k): str(v) for k, v in os.environ.items()}
        if env is None
        else {str(k): str(v) for k, v in env.items()}
    )

    def raw(key: str) -> str:
        return source.get(key, DEFAULT_ENV[key])

    pretrain_enabled = _is_enabled(raw("PL5_SSL_PRETRAIN"))

    # 启用态专属开关的安全默认值：总开关关闭时原样返回，不解释外部取值。
    objective = "f1_masked_denoise"
    drift_lambda: tuple[float, ...] = (0.0, 0.05, 0.10, 0.20)
    profile = "all"
    arm = "both"

    if pretrain_enabled:
        objective_raw = raw("PL5_SSL_OBJECTIVE").strip().lower()
        if objective_raw not in _ALLOWED_OBJECTIVES:
            raise SSLContractViolation(
                f"PL5_SSL_OBJECTIVE 非法：{objective_raw!r}；P0 预注册仅允许 "
                f"{sorted(_ALLOWED_OBJECTIVES)}，⛔ 禁止预注册后换目标族"
            )
        objective = "f1_masked_denoise"

        lambda_text = raw("PL5_SSL_DRIFT_LAMBDA")
        chunks = [c.strip() for c in lambda_text.split(",") if c.strip()]
        try:
            drift_lambda = tuple(float(c) for c in chunks)
        except ValueError as exc:
            raise SSLContractViolation(
                f"PL5_SSL_DRIFT_LAMBDA 必须是以逗号分隔的数值，实际={lambda_text!r}"
            ) from exc
        if len(drift_lambda) != 4:
            raise SSLContractViolation(
                f"PL5_SSL_DRIFT_LAMBDA 必须恰好给出 λ0–λ3 四档，"
                f"实际 {len(drift_lambda)} 档：{drift_lambda}；⛔ 不事后挑档"
            )
        if any((not math.isfinite(v)) or v < 0.0 for v in drift_lambda):
            raise SSLContractViolation(
                f"PL5_SSL_DRIFT_LAMBDA 含非有限值或负值：{drift_lambda}"
            )
        if any(drift_lambda[i] > drift_lambda[i + 1] for i in range(3)):
            raise SSLContractViolation(
                f"PL5_SSL_DRIFT_LAMBDA 必须按强度单调不减预注册，实际={drift_lambda}"
            )

        profile = raw("PL5_SSL_PERTURB_PROFILE").strip().lower()
        if profile not in _ALLOWED_PROFILES:
            raise SSLContractViolation(
                f"PL5_SSL_PERTURB_PROFILE 非法：{profile!r}；"
                f"允许 {sorted(_ALLOWED_PROFILES)}"
            )

    # 种子：始终校验（要进 dormant 配置快照，与总开关无关）。
    try:
        seed = int(raw("PL5_SSL_SEED").strip())
    except ValueError as exc:
        raise SSLContractViolation(
            f"PL5_SSL_SEED 必须为整数，实际={raw('PL5_SSL_SEED')!r}"
        ) from exc

    if pretrain_enabled:
        arm = raw("PL5_SSL_AB_ARM").strip().lower()
        if arm not in _ALLOWED_ARMS:
            raise SSLContractViolation(
                f"PL5_SSL_AB_ARM 非法：{arm!r}；允许 {sorted(_ALLOWED_ARMS)}"
            )

    # 产物目录白名单：始终校验（有安全默认，且关闭态也须拒绝生产根）。
    report_dir = _validate_report_dir(raw("PL5_SSL_REPORT_DIR"))

    # 别名收敛：双键映射同一设置；显式给出的多个取值按保守方式收敛。
    present = [(key, source[key]) for key in OFFLINE_ONLY_KEYS if key in source]
    if present:
        offline_only = all(_is_enabled(value) for _, value in present)
        aliases = tuple(key for key, _ in present)
    else:
        offline_only = _is_enabled(DEFAULT_ENV["PL5_SSL_OFFLINE_ONLY"])
        aliases = ()

    return SSLConfig(
        pretrain_enabled=pretrain_enabled,
        objective=objective,
        drift_lambda=drift_lambda,
        perturb_profile=profile,
        seed=seed,
        ab_arm=arm,
        report_dir=report_dir,
        offline_only=offline_only,
        offline_only_aliases=aliases,
        repeats=2000,
    )
