"""运行态配置覆盖层。

设计约束（2026-11-30 配置/运行态分离）：
- ``config/`` 下被 Git 跟踪的配置是**只读模板**，运行期不得回写；
- 所有运行期变更写入 ``data/runtime/``（已被 .gitignore 排除），启动时叠加到模板上；
- 读取方统一通过 :func:`merge_scheduler_overrides` 获取「模板 + 运行态覆盖」的有效值。

这样 ``git status`` 不再因定时任务更新 ``last_completed_period`` 而变脏，
滚动升级也不会被运行态产物覆盖。
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent.parent

# 可用 PL5_RUNTIME_DIR 指向沙箱目录（tests/conftest.py 的 O-8 隔离会自动重定向本常量）。
DEFAULT_RUNTIME_DIR = ROOT / "data" / "runtime"
SCHEDULER_OVERRIDES_FILENAME = "scheduler_config_v8.overrides.json"


def runtime_dir() -> Path:
    """返回运行态目录（环境变量优先，便于测试沙箱）。"""
    return Path(os.environ.get("PL5_RUNTIME_DIR", str(DEFAULT_RUNTIME_DIR)))


def scheduler_overrides_path() -> Path:
    """scheduler_config_v8.json 的运行态覆盖文件路径。"""
    return runtime_dir() / SCHEDULER_OVERRIDES_FILENAME


def load_scheduler_overrides() -> dict[str, Any]:
    """读取运行态覆盖；文件缺失/损坏时返回空 dict（fail-open，不阻断启动）。"""
    path = scheduler_overrides_path()
    try:
        if not path.exists():
            return {}
        raw = json.loads(path.read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else {}
    except Exception:  # 运行态文件损坏不应阻断调度器启动
        return {}


def deep_merge(base: dict[str, Any], overlay: dict[str, Any]) -> dict[str, Any]:
    """递归合并 dict；overlay 优先，非 dict 值直接覆盖。"""
    merged = dict(base)
    for key, value in overlay.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = deep_merge(merged[key], value)
        else:
            merged[key] = value
    return merged


def merge_scheduler_overrides(base: dict[str, Any]) -> dict[str, Any]:
    """把运行态覆盖叠加到 Git 跟踪的模板配置上，返回有效配置。"""
    return deep_merge(base, load_scheduler_overrides())


def save_scheduler_overrides(data: dict[str, Any]) -> Path:
    """原子写入运行态覆盖文件，绝不写 config/ 模板。"""
    path = scheduler_overrides_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)
    return path
