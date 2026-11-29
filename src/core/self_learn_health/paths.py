"""src/core/self_learn_health/paths.py

【S4 旁路观测面】自学习健康度量族的全部落盘路径常量**真源**。

命名约定（设计 §3.4 与共享知识 §7，务必遵守）：
  * 所有落盘路径常量**一律**以 ``_`` 开头、以 ``_PATH`` 或 ``_DIR`` 结尾。
    原因：``tests/conftest.py::_isolate_selflearn_ledgers`` 用反射循环
    ``attr.startswith("_") and (attr.endswith("_PATH") or attr.endswith("_DIR"))``
    把命中的常量 monkeypatch 到 tmp 沙箱；不满足该命名即**漏隔离**，
    测试会直接写生产台账（本项目已反复踩过此坑）。
  * 新增路径必须在此文件登记，禁止在业务模块里散点硬编码落盘路径。

落盘纪律：台账根 logs/self_learn_health/ 为**只 append 不 rewrite** 目录；
观察类输出绝不进 apply（零变更铁律 #5）。
"""
from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from src.core import config as _core_config

_LOGGER = logging.getLogger("PL5.src.core.self_learn_health.paths")

_LOG_PREFIX = "[self-learn-health]"

# ---------------------------------------------------------------------------
# 台账根（唯一目录常量）
# ---------------------------------------------------------------------------
# 刻意用 ``_core_config.LOGS_DIR`` 而非 ``from ... import LOGS_DIR``：后者会把
# ``LOGS_DIR`` 带进本模块命名空间，与本模块"落盘路径登记表"的自检语义混淆
# （它不是本包的台账路径，也不应被 conftest 反射当作台账重定向）。
_HEALTH_LEDGER_DIR: Path = _core_config.LOGS_DIR / "self_learn_health"

# ---------------------------------------------------------------------------
# 各台账文件（设计 §3.4 表）
# ---------------------------------------------------------------------------
# 健康快照：logs/self_learn_health/health_<period>.json
# 以 ``{period}`` 占位，由 :func:`health_snapshot_path` 在调用时格式化
# —— 格式化发生在**调用时**（非 import 时），故 conftest 的 monkeypatch 仍然生效。
_HEALTH_SNAPSHOT_PATH: Path = _HEALTH_LEDGER_DIR / "health_{period}.json"

# 状态桶命中流
_BUCKET_HITS_PATH: Path = _HEALTH_LEDGER_DIR / "bucket_hits.jsonl"

# merit 判别力质量（R3）
_MERIT_QUALITY_PATH: Path = _HEALTH_LEDGER_DIR / "merit_quality.jsonl"

# 门控可达性体检（R2）
_GATE_REACHABILITY_PATH: Path = _HEALTH_LEDGER_DIR / "gate_reachability.jsonl"

# 形态影子观察位（与 self_learning 共用统一观测台账，category=pattern_shadow）
_PATTERN_SHADOW_OBSERVATIONS_PATH: Path = _core_config.LOGS_DIR / "self_learning_observations.jsonl"

# ---------------------------------------------------------------------------
# 路径常量登记表（供自检 / 单测断言：新增路径必须同步登记，漏登记即漏隔离）
# ---------------------------------------------------------------------------
LEDGER_PATH_CONSTANT_NAMES: tuple[str, ...] = (
    "_HEALTH_LEDGER_DIR",
    "_HEALTH_SNAPSHOT_PATH",
    "_BUCKET_HITS_PATH",
    "_MERIT_QUALITY_PATH",
    "_GATE_REACHABILITY_PATH",
    "_PATTERN_SHADOW_OBSERVATIONS_PATH",
)


def health_snapshot_path(period: str | int) -> Path:
    """按期号解析健康快照落盘路径（调用时格式化，兼容 monkeypatch 重定向）。

    Args:
        period: 期号（如 ``"20260926"`` 或 ``20260926``）。

    Returns:
        Path：快照文件路径（父目录不保证已存在，写盘前先调 :func:`ensure_ledger_dir`）。
    """
    return Path(str(_HEALTH_SNAPSHOT_PATH).format(period=str(period)))


def ensure_ledger_dir() -> Path:
    """确保台账根目录存在（幂等，失败仅告警不抛出——全旁路非阻断）。

    Returns:
        Path：台账根目录（创建失败时仍返回原路径，由调用方自行 fail-closed）。
    """
    try:
        _HEALTH_LEDGER_DIR.mkdir(parents=True, exist_ok=True)
    except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
        _LOGGER.warning("%s 台账目录创建失败(降级为不落盘): dir=%s err=%s", _LOG_PREFIX, _HEALTH_LEDGER_DIR, exc)
    return _HEALTH_LEDGER_DIR


def append_jsonl(path: Path, record: dict[str, Any]) -> bool:
    """append-only 写一条 JSONL 台账记录（绝不 rewrite 既有内容）。

    Args:
        path: 目标 .jsonl 路径。
        record: 待写入的字典（须可 JSON 序列化）。

    Returns:
        bool：True 写入成功 / False 写入失败（已留痕告警，调用方不得据此改变主链行为）。
    """
    try:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False, sort_keys=False, default=str))
            fh.write("\n")
        return True
    except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
        _LOGGER.warning("%s 台账 append 失败(非阻断): path=%s err=%s", _LOG_PREFIX, path, exc)
        return False


def bucket_hits_path() -> Path:
    """取状态桶命中流台账路径（**调用时**读取，兼容 monkeypatch 重定向）。"""
    return Path(_BUCKET_HITS_PATH)


def merit_quality_path() -> Path:
    """取 merit 判别力质量台账路径（**调用时**读取，兼容 monkeypatch 重定向）。"""
    return Path(_MERIT_QUALITY_PATH)


def gate_reachability_path() -> Path:
    """取门控可达性体检台账路径（**调用时**读取，兼容 monkeypatch 重定向）。"""
    return Path(_GATE_REACHABILITY_PATH)


def pattern_shadow_observations_path() -> Path:
    """取形态影子统一观测台账路径（**调用时**读取，兼容 monkeypatch 重定向）。"""
    return Path(_PATTERN_SHADOW_OBSERVATIONS_PATH)


__all__ = [
    "LEDGER_PATH_CONSTANT_NAMES",
    "LOG_PREFIX",
    "_BUCKET_HITS_PATH",
    "_GATE_REACHABILITY_PATH",
    "_HEALTH_LEDGER_DIR",
    "_HEALTH_SNAPSHOT_PATH",
    "_MERIT_QUALITY_PATH",
    "_PATTERN_SHADOW_OBSERVATIONS_PATH",
    "append_jsonl",
    "bucket_hits_path",
    "ensure_ledger_dir",
    "gate_reachability_path",
    "health_snapshot_path",
    "merit_quality_path",
    "pattern_shadow_observations_path",
]

# 日志前缀对外暴露（与模块内 _LOG_PREFIX 同值，供调用方拼接文案）
LOG_PREFIX: str = _LOG_PREFIX
