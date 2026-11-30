"""有效配置快照（单一真源解析层）。

背景（审计 H5）：
  - `config/model_config.yaml`、`config/scheduler_config_v8.json`、
    `config/workflow_config.json` 对同名开关存在互相矛盾的定义；
  - 实际行为由“哪段代码读哪个文件”决定，运维无法从单一文件判断“到底生效了什么”。

本模块不删除既有文件，而是建立唯一解析规则：
  - 运行开关（enabled / gate_mode / 阈值 / 任务时刻）以 scheduler 为准；
  - 模型/训练开关（auto_apply / 结构参数 / 超参）以 model 为准；
  - 工作流策略以 workflow 为准；
  - 解析结果落盘 `logs/effective_config.json`，并计算 config_hash 供每周期审计。

所有消费方可逐步改为 `get_effective_config()`；未迁移的旧代码行为不变。
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import yaml

from src.core.runtime_config import merge_scheduler_overrides
from src.core.utils.atomic_io import atomic_write_json
from src.core.utils.logger import get_logger

logger = get_logger(__name__)

ROOT = Path(__file__).resolve().parents[2]
_TZ = timezone(timedelta(hours=8))

MODEL_CONFIG_PATH = ROOT / "config" / "model_config.yaml"
SCHEDULER_CONFIG_PATH = ROOT / "config" / "scheduler_config_v8.json"
WORKFLOW_CONFIG_PATH = ROOT / "config" / "workflow_config.json"
# 可选配置：仓库已包含该文件；若未来缺失，按空 dict 处理，不阻断启动/快照。
SYSTEM_CONFIG_PATH = ROOT / "config" / "system_config.json"
EFFECTIVE_CONFIG_PATH = ROOT / "logs" / "effective_config.json"

# 同名键的归属：显式声明“谁说了算”，避免隐式后写覆盖。
_OWNERSHIP: dict[tuple[str, str], str] = {
    ("signal_gate", "enabled"): "scheduler",
    ("signal_gate", "gate_mode"): "scheduler",
    ("signal_gate", "max_stat_gate"): "scheduler",
    ("signal_gate", "threshold_grid"): "scheduler",
    ("signal_gate", "min_n"): "scheduler",
    ("signal_gate", "baseline"): "scheduler",
    ("signal_gate", "permutation"): "scheduler",
    ("signal_gate", "auto_apply"): "model",
    ("signal_gate", "high_signal_threshold"): "model",
    ("signal_gate", "low_signal_threshold"): "model",
    ("signal_gate", "sharpen_gamma"): "model",
    ("signal_gate", "k"): "model",
    ("horizon_drift", "enabled"): "scheduler",
    ("horizon_drift", "horizons"): "scheduler",
    ("horizon_drift", "permutation"): "scheduler",
    ("horizon_drift", "drift_short"): "scheduler",
    ("horizon_drift", "drift_long"): "scheduler",
    ("horizon_drift", "drift_quantile"): "scheduler",
    ("horizon_drift", "auto_apply"): "model",
    ("horizon_drift", "baseline"): "scheduler",
    ("horizon_drift", "k"): "model",
    ("horizon_drift", "min_hist"): "model",
}

_SECTIONS = ("signal_gate", "horizon_drift", "super_learning", "adaptive_learning")

# 【P1-7】已废弃配置键：键本身无消费者，若被重新加回须在有效配置快照里显式告警，
# 避免下一位维护者误以为某项行为仍可配置。
_DEPRECATED_KEYS: dict[str, str] = {
    "workflow.time_window": "无消费者，2026-11 已删除；取数与发报时段以 scheduler_config_v8 为准",
    "workflow.tasks": "已删除；主链以 auto_scheduler_v8.custom_tasks + task_dependencies 为唯一真源",
    "workflow.tasks_note": "随 workflow.tasks 一并废弃",
}

_cache: dict[str, Any] | None = None


def _load_json(path: Path, optional: bool = False) -> dict[str, Any]:
    if not path.exists():
        if not optional:
            logger.warning(f"[effective_config] 配置不存在: {path.name}")
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else {}
    except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
        logger.warning(f"[effective_config] 读取失败 {path.name}: {exc!r}")
        return {}


def _load_yaml(path: Path) -> dict[str, Any]:
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        return raw if isinstance(raw, dict) else {}
    except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
        logger.warning(f"[effective_config] 读取失败 {path.name}: {exc!r}")
        return {}


def _source_fingerprint(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {"path": str(path.relative_to(ROOT)), "exists": False}
    data = path.read_bytes()
    return {
        "path": str(path.relative_to(ROOT)),
        "exists": True,
        "sha256": hashlib.sha256(data).hexdigest(),
        "size": len(data),
        "mtime": datetime.fromtimestamp(path.stat().st_mtime, tz=_TZ).isoformat(),
    }


def _mode(enabled: bool, auto_apply: bool) -> str:
    if not enabled:
        return "off"
    return "apply" if auto_apply else "observe"


def _merge_section(
    name: str,
    model: dict[str, Any],
    scheduler: dict[str, Any],
    conflicts: list[dict[str, Any]],
) -> dict[str, Any]:
    m = model.get(name) or {}
    s = scheduler.get(name) or {}
    if not isinstance(m, dict):
        m = {}
    if not isinstance(s, dict):
        s = {}

    resolved: dict[str, Any] = {}
    for key in set(m) | set(s):
        owner = _OWNERSHIP.get((name, key), "scheduler" if key in s else "model")
        resolved[key] = s.get(key) if owner == "scheduler" and key in s else m.get(key)
        if key in m and key in s and m.get(key) != s.get(key):
            conflicts.append(
                {
                    "section": name,
                    "key": key,
                    "model": m.get(key),
                    "scheduler": s.get(key),
                    "owner": owner,
                    "resolved": resolved[key],
                }
            )
    return resolved


def build_effective_config() -> dict[str, Any]:
    """解析三套配置，返回可审计的有效配置快照。"""
    model = _load_yaml(MODEL_CONFIG_PATH)
    # 模板 + 运行态覆盖：config/ 只读，运行期变更落在 data/runtime/。
    scheduler = merge_scheduler_overrides(_load_json(SCHEDULER_CONFIG_PATH))
    workflow = _load_json(WORKFLOW_CONFIG_PATH)
    system = _load_json(SYSTEM_CONFIG_PATH, optional=True)

    conflicts: list[dict[str, Any]] = []
    resolved: dict[str, Any] = {}
    for section in _SECTIONS:
        resolved[section] = _merge_section(section, model, scheduler, conflicts)

    resolved["prediction_enhancements"] = dict(
        scheduler.get("prediction_enhancements") or {}
    )
    resolved["workflow"] = dict(workflow)
    # 【修复】system_config.json 为可选配置；存在时必须进入有效配置快照，
    # 否则会出现“文件存在但 system 部分为空”的假象。
    resolved["system"] = dict(system)
    resolved["pipeline"] = {
        "enabled": bool(scheduler.get("enabled", True)),
        "monitoring_enabled": bool(scheduler.get("monitoring_enabled", True)),
        "data_fetch_time": scheduler.get("data_fetch_time"),
        "email_send_time": scheduler.get("email_send_time"),
        "last_completed_period": scheduler.get("last_completed_period"),
    }

    # 运行模式（“开启”与“生效”分离，避免 enabled=true 被误解为已接入生产）
    resolved["signal_gate"]["mode"] = _mode(
        bool(resolved["signal_gate"].get("enabled", False)),
        bool(resolved["signal_gate"].get("auto_apply", False)),
    )
    resolved["horizon_drift"]["mode"] = _mode(
        bool(resolved["horizon_drift"].get("enabled", False)),
        bool(resolved["horizon_drift"].get("auto_apply", False)),
    )
    resolved["super_learning"]["mode"] = _mode(
        bool(resolved["super_learning"].get("enabled", False)),
        bool(resolved["super_learning"].get("auto_apply", False)),
    )
    resolved["adaptive_learning"]["mode"] = _mode(
        bool(resolved["adaptive_learning"].get("enabled", False)),
        bool(resolved["adaptive_learning"].get("auto_apply", False)),
    )

    warnings: list[str] = []
    for key in workflow or {}:
        reason = _DEPRECATED_KEYS.get(f"workflow.{key}")
        if reason:
            warnings.append(f"废弃键 workflow.{key} 仍存在: {reason}")
    for section in ("signal_gate", "horizon_drift", "super_learning", "adaptive_learning"):
        if resolved[section].get("mode") == "observe":
            warnings.append(f"{section}: enabled=true 但 auto_apply=false → 仅观测，不进入生产决策")
        if resolved[section].get("mode") == "off" and scheduler.get(section, {}).get("enabled"):
            warnings.append(f"{section}: scheduler enabled=true 但 effective mode=off")

    sources = [
        _source_fingerprint(MODEL_CONFIG_PATH),
        _source_fingerprint(SCHEDULER_CONFIG_PATH),
        _source_fingerprint(WORKFLOW_CONFIG_PATH),
        _source_fingerprint(SYSTEM_CONFIG_PATH),
    ]
    basis = json.dumps(
        {"resolved": resolved, "sources": sources, "conflicts": conflicts},
        ensure_ascii=False,
        sort_keys=True,
        default=str,
    )
    return {
        "schema": "pl5.effective_config/1.0",
        "generated_at": datetime.now(_TZ).isoformat(),
        "config_hash": hashlib.sha256(basis.encode("utf-8")).hexdigest()[:16],
        "sources": sources,
        "precedence": {
            "runtime_switches": "scheduler_config_v8.json",
            "model_and_training": "model_config.yaml",
            "workflow_policy": "workflow_config.json",
            "explicit_key_ownership": {
                f"{k[0]}.{k[1]}": v for k, v in _OWNERSHIP.items()
            },
        },
        "resolved": resolved,
        "conflicts": conflicts,
        "warnings": warnings,
    }


def snapshot_effective_config() -> dict[str, Any]:
    """生成并原子落盘有效配置快照；失败不影响主流程。"""
    cfg = build_effective_config()
    try:
        EFFECTIVE_CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_json(EFFECTIVE_CONFIG_PATH, cfg, indent=2)
    except Exception as exc:  # 边界统一捕获异常并记录（含异常对象）
        logger.warning(f"[effective_config] 快照落盘失败(非阻断): {exc!r}")
    return cfg


def get_effective_config(refresh: bool = False) -> dict[str, Any]:
    """进程内缓存版；refresh=True 强制重读。"""
    global _cache
    if _cache is None or refresh:
        _cache = build_effective_config()
    return _cache


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(description="PL5 有效配置快照")
    parser.add_argument("--write", action="store_true", help="写入 logs/effective_config.json")
    parser.add_argument("--json", action="store_true", help="输出完整 JSON")
    args = parser.parse_args(argv)

    cfg = snapshot_effective_config() if args.write else build_effective_config()
    if args.json:
        print(json.dumps(cfg, ensure_ascii=False, indent=2))
    else:
        print(f"[effective_config] hash={cfg['config_hash']} conflicts={len(cfg['conflicts'])} warnings={len(cfg['warnings'])}")
        for w in cfg["warnings"]:
            print(f"  WARN {w}")
        for c in cfg["conflicts"]:
            print(
                f"  CONFLICT {c['section']}.{c['key']}: "
                f"model={c['model']!r} scheduler={c['scheduler']!r} "
                f"→ {c['resolved']!r} (owner={c['owner']})"
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
