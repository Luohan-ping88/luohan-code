"""特征契约守卫：171 契约锁定、探索结果隔离、状态修复。

背景（2026-12-28 观测审计）
--------------------------
生产契约由「特征版本 + 契约锁」决定，``models/best_feature_config.json`` 只是
契约的**声明副本**。但训练前的动态特征验证（``select_top`` 候选 50/100）会把
探索结果直接写回该文件，导致：

1. 契约声明从 171 变成 50（``test_feature_config_validation`` 失败）；
2. 若按 50 重训落盘 pkl，推理契约也缩水（``test_omission_pool_features`` 失败）；
3. OC 自动晋升清单里还包含该文件，双门通过后可在无人工确认时覆盖契约。

本模块提供唯一入口：

- :func:`resolve_contract_config` —— 从特征版本（权威）或默认 171 解析契约配置，
  **不信任** ``best_feature_config.json`` 里可能被探索值污染的数字；
- :func:`validate_contract_config` / :func:`is_contract_aligned` —— 契约校验；
- :func:`save_contract_config` —— 带来源/审批人溯源、``.ocbak`` 备份的契约写；
- :func:`write_exploration_result` —— 探索候选写独立文件，永不碰契约文件；
- :func:`repair_contract_state` —— 运行态已被写成 50 时的一键修复（带备份）。

设计原则：契约文件只允许「特征版本晋升」或「契约修复」写入；探索候选只能进
``models/feature_exploration.json``。
"""
from __future__ import annotations

import json
import os
import shutil
from pathlib import Path
from typing import Any, Mapping

from src.core.config import LOGS_DIR, MODELS_DIR
from src.core.utils.time_utils import now_utc8

#: 生产契约的默认列数。历史事故中该值被写成 50/100/150/785 均属违约；
#: 这里作为「没有特征版本时的唯一权威」。
DEFAULT_CONTRACT_SELECT_TOP = 171
CONTRACT_METHOD = "rfe"

EXPLORATION_FILENAME = "feature_exploration.json"

#: 允许写契约文件的来源。任何其它来源一律降级为探索结果。
ALLOWED_CONTRACT_SOURCES = frozenset(
    {"feature_version_promotion", "contract_lock", "contract_repair"}
)


def _feature_versions_dir(models_dir: Path | str | None = None) -> Path:
    return Path(models_dir or MODELS_DIR) / "feature_versions"


def load_contract_feature_count(models_dir: Path | str | None = None) -> int | None:
    """从最新特征版本读取契约列数（权威来源）。读不到返回 ``None``。"""
    latest = _feature_versions_dir(models_dir) / "latest.json"
    if not latest.exists():
        return None
    try:
        data = json.loads(latest.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, UnicodeDecodeError):
        return None
    if not isinstance(data, Mapping):
        return None
    count = data.get("feature_count")
    cols = data.get("feature_cols")
    if isinstance(cols, (list, tuple)) and cols:
        # 版本登记列是最终事实：列数优先于可能失真的 feature_count
        return len(cols)
    try:
        return int(count) if count else None
    except (TypeError, ValueError):
        return None


def resolve_contract_config(models_dir: Path | str | None = None) -> dict[str, Any]:
    """解析当前应使用的契约配置（只读）。

    优先级：特征版本 ``feature_cols`` > 默认 171。**绝不**采信
    ``best_feature_config.json`` 的 ``select_top`` —— 它可能已被探索值覆盖，
    正是 2026-12-28 事故的根因。
    """
    count = load_contract_feature_count(models_dir)
    source = "feature_version" if count else "default_contract"
    return {
        "select_top": int(count or DEFAULT_CONTRACT_SELECT_TOP),
        "feature_selection_method": CONTRACT_METHOD,
        "feature_groups": {},
        "contract_feature_count": int(count or DEFAULT_CONTRACT_SELECT_TOP),
        "source": source,
    }


def expected_contract_count(models_dir: Path | str | None = None) -> int:
    """返回期望契约列数（特征版本优先，否则 171）。"""
    return int(load_contract_feature_count(models_dir) or DEFAULT_CONTRACT_SELECT_TOP)


def validate_contract_config(
    config: Mapping[str, Any] | None,
    expected: int | None = None,
) -> list[str]:
    """校验配置是否满足契约；返回错误列表（空表示合规）。"""
    if not isinstance(config, Mapping):
        return ["配置不是映射(dict)"]
    errors: list[str] = []
    want = int(expected or expected_contract_count())
    select_top = config.get("select_top")
    if select_top is None:
        errors.append("select_top=None 不是持久化契约值（版本模式由 feature_cols 决定）")
    else:
        try:
            got = int(select_top)
        except (TypeError, ValueError):
            errors.append(f"select_top 非整数: {select_top!r}")
            return errors
        if got != want:
            errors.append(f"select_top={got} 与契约列数 {want} 不一致")
    declared = config.get("contract_feature_count")
    if declared is not None:
        try:
            if int(declared) != want:
                errors.append(f"contract_feature_count={declared} 与契约列数 {want} 不一致")
        except (TypeError, ValueError):
            errors.append(f"contract_feature_count 非整数: {declared!r}")
    method = config.get("feature_selection_method")
    if method not in (CONTRACT_METHOD, "contract_aligned", None):
        errors.append(f"feature_selection_method={method!r} 不是契约方法 {CONTRACT_METHOD}")
    return errors


def is_contract_aligned(
    config: Mapping[str, Any] | None,
    expected: int | None = None,
) -> bool:
    return not validate_contract_config(config, expected)


def _atomic_write_json(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, default=str),
        encoding="utf-8",
    )
    os.replace(str(tmp), str(path))


def _backup(path: Path) -> Path | None:
    if not path.exists():
        return None
    bak = path.with_suffix(path.suffix + ".ocbak")
    shutil.copy2(path, bak)
    return bak


def write_exploration_result(
    candidate: Mapping[str, Any],
    *,
    report: Mapping[str, Any] | None = None,
    source: str = "dynamic_feature_validation",
    models_dir: Path | str | None = None,
) -> Path:
    """把探索候选写入独立文件（永不写契约文件）。"""
    path = Path(models_dir or MODELS_DIR) / EXPLORATION_FILENAME
    payload = {
        "schema": "pl5.feature_exploration/1.0",
        "last_updated": now_utc8().isoformat(),
        "source": source,
        "candidate": dict(candidate or {}),
        "contract_feature_count": expected_contract_count(models_dir),
        "note": "探索候选仅供影子/报告；生产契约只由特征版本晋升或契约修复写入",
    }
    if report:
        payload["report"] = dict(report)
    _atomic_write_json(path, payload)
    return path


def save_contract_config(
    config: Mapping[str, Any],
    *,
    source: str,
    promoted_by: str = "",
    models_dir: Path | str | None = None,
    logs_dir: Path | str | None = None,
    backup: bool = True,
) -> dict[str, Any]:
    """写契约文件（带来源/审批人溯源与 ``.ocbak`` 备份）。

    Returns:
        ``{"saved": bool, "paths": [...], "errors": [...], "exploration_path": str|None}``

    非白名单来源或校验不通过时：写探索文件并返回 ``saved=False``，绝不覆盖契约。
    """
    md = Path(models_dir or MODELS_DIR)
    ld = Path(logs_dir or LOGS_DIR)
    result: dict[str, Any] = {
        "saved": False,
        "paths": [],
        "errors": [],
        "exploration_path": None,
    }
    if source not in ALLOWED_CONTRACT_SOURCES:
        result["errors"].append(f"来源 {source!r} 不允许写契约文件")
        p = write_exploration_result(
            config, source=f"rejected:{source}", models_dir=md
        )
        result["exploration_path"] = str(p)
        return result

    expected = expected_contract_count(md)
    errors = validate_contract_config(config, expected)
    if errors:
        result["errors"].extend(errors)
        p = write_exploration_result(
            config, source=f"rejected:{source}", models_dir=md
        )
        result["exploration_path"] = str(p)
        return result

    best_config = dict(config)
    best_config["contract_feature_count"] = expected
    best_config["source"] = source
    if promoted_by:
        best_config["promoted_by"] = promoted_by
    payload = {"best_config": best_config, "last_updated": now_utc8().isoformat()}

    for directory in (md, ld):
        target = directory / "best_feature_config.json"
        if backup:
            _backup(target)
        _atomic_write_json(target, payload)
        result["paths"].append(str(target))
    result["saved"] = True
    return result


def read_best_config(models_dir: Path | str | None = None) -> dict[str, Any] | None:
    """读取契约声明文件里的 ``best_config``（只读；不做修复）。"""
    path = Path(models_dir or MODELS_DIR) / "best_feature_config.json"
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, UnicodeDecodeError):
        return None
    if not isinstance(data, Mapping):
        return None
    best = data.get("best_config")
    return dict(best) if isinstance(best, Mapping) else None


def repair_contract_state(
    *,
    models_dir: Path | str | None = None,
    logs_dir: Path | str | None = None,
    reason: str = "contract_repair",
) -> dict[str, Any]:
    """把被污染或缺失的契约文件修复为契约值（带 ``.ocbak`` 备份）。

    Returns:
        ``{"repaired": bool, "before": dict|None, "after": dict, "backup": [...],
        "exploration_path": str|None}``
    """
    md = Path(models_dir or MODELS_DIR)
    ld = Path(logs_dir or LOGS_DIR)
    before = read_best_config(md)
    contract = resolve_contract_config(md)
    if before and is_contract_aligned(before):
        return {
            "repaired": False,
            "before": before,
            "after": before,
            "backup": [],
            "exploration_path": None,
        }

    backups: list[str] = []
    for directory in (md, ld):
        target = directory / "best_feature_config.json"
        bak = _backup(target)
        if bak is not None:
            backups.append(str(bak))

    # 被替换下来的探索值留档，避免静默丢弃
    exploration_path = None
    if before and not is_contract_aligned(before):
        exploration_path = str(
            write_exploration_result(
                before, source="repaired_out_of_contract", models_dir=md
            )
        )

    saved = save_contract_config(
        contract,
        source="contract_repair",
        promoted_by=reason,
        models_dir=md,
        logs_dir=ld,
        backup=False,  # 上面已备份
    )
    return {
        "repaired": bool(saved.get("saved")),
        "before": before,
        "after": read_best_config(md),
        "backup": backups,
        "exploration_path": exploration_path,
        "errors": saved.get("errors", []),
    }


__all__ = [
    "DEFAULT_CONTRACT_SELECT_TOP",
    "CONTRACT_METHOD",
    "ALLOWED_CONTRACT_SOURCES",
    "EXPLORATION_FILENAME",
    "load_contract_feature_count",
    "resolve_contract_config",
    "expected_contract_count",
    "validate_contract_config",
    "is_contract_aligned",
    "write_exploration_result",
    "save_contract_config",
    "read_best_config",
    "repair_contract_state",
]
