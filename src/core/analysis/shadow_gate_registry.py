#!/usr/bin/env python3
"""
shadow_gate_registry.py — 影子赛道启用开关登记表（DEFAULT OFF）
================================================================

所有 site 默认 **关闭**。影子赛道范式只在显式 enable 后才生效，绝不触碰生产主路径。
本文件是「总闸」：shadow_track_adapters 在每次 gate 决策前先查 is_shadow_enabled(site_id)。

site 清单（覆盖系统中全部「硬闸门」检测逻辑，见 results/shadow_track_impl_20260909.md）：
  - direction_arbiter_d2   : D2 方向仲裁（决策重算）
  - regime_exploiter_d5    : D5 机制利用（与 D2 共享同一条 track，避免 M 双计）
  - signal_gate            : 信号门控（FDR + 置换双门控）
  - experiment_runner      : 实验运行器（在册但不计入 M，除非实际在跑）
Wilson 闸门外 excluded（用户决策 #4）。
"""
from __future__ import annotations

import json
import logging  # noqa: F401  # 保留：改动前供 logging.getLogger 使用，避免删除引入未知依赖
import os

from src.core.utils.logger import get_logger

_CONFIG_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))),
    "config", "shadow_gate_config.json",
)

# 全部 site（默认关闭）
ALL_SITES = (
    "direction_arbiter_d2",
    "regime_exploiter_d5",
    "signal_gate",
    "experiment_runner",
)

# 共享同一条 track 的 site 组（避免并发 M 双计）。D2 与 D5 共享。
SHARED_TRACK_GROUPS = {
    "grp_d2_d5": ["direction_arbiter_d2", "regime_exploiter_d5"],
}


def _default_config() -> dict[str, bool]:
    return {s: False for s in ALL_SITES}


def _load() -> dict[str, bool]:
    cfg = _default_config()
    if os.path.exists(_CONFIG_PATH):
        try:
            with open(_CONFIG_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
            for k, v in data.items():
                if k in cfg:
                    cfg[k] = bool(v)
        except Exception:
            # 【O-32 A-03 2026-09-30】迁移至 PL5 命名空间：原 __name__ logger 的 INFO
            # 被 root handler（WARNING 级）静默丢弃；DetailFormatter 剥离 "PL5." 前缀后
            # 渲染标签与本迁移前逐字符相同。
            get_logger(__name__).warning(
                "[shadow_gate_registry] _load 读取 %s 失败(回退默认全 OFF，已留痕)",
                _CONFIG_PATH,
                exc_info=True,
            )
    return cfg


def _save(cfg: dict[str, bool]) -> None:
    os.makedirs(os.path.dirname(_CONFIG_PATH), exist_ok=True)
    tmp = _CONFIG_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
    os.replace(tmp, _CONFIG_PATH)


# 进程内缓存（配置是 admin 动作，变更稀少；首次加载后缓存，避免每次 gate 决策都读盘）
_cfg_cache: dict[str, bool] = _load()


def is_shadow_enabled(site_id: str) -> bool:
    """总闸查询。默认 False（关闭）。"""
    return bool(_cfg_cache.get(site_id, False))


def enable_site(site_id: str, persist: bool = True) -> None:
    if site_id not in _cfg_cache:
        raise KeyError(f"未知 site_id: {site_id}")
    _cfg_cache[site_id] = True
    if persist:
        _save(_cfg_cache)


def disable_site(site_id: str, persist: bool = True) -> None:
    if site_id not in _cfg_cache:
        raise KeyError(f"未知 site_id: {site_id}")
    _cfg_cache[site_id] = False
    if persist:
        _save(_cfg_cache)


# ── 写回(apply)开关：独立于「观察(observe)开关」，默认 OFF ──
# observe 开关(is_shadow_enabled)控制是否采集影子赛道的观测证据；
# apply 开关(is_shadow_apply_enabled)控制裁决(PROMOTE)是否允许写回生产决策。
# 两者均默认 OFF：即便存在 PROMOTE 证据，未显式 enable_apply 也绝不改生产行为（warn-only 前置闸）。
_APPLY_CONFIG_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))),
    "config", "shadow_apply_config.json",
)


def _default_apply_config() -> dict[str, bool]:
    return {s: False for s in ALL_SITES}


def _load_apply() -> dict[str, bool]:
    cfg = _default_apply_config()
    if os.path.exists(_APPLY_CONFIG_PATH):
        try:
            with open(_APPLY_CONFIG_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
            for k, v in data.items():
                if k in cfg:
                    cfg[k] = bool(v)
        except Exception:
            get_logger(__name__).warning(
                "[shadow_gate_registry] _load_apply 读取 %s 失败(回退默认全 OFF，已留痕)",
                _APPLY_CONFIG_PATH,
                exc_info=True,
            )
    return cfg


def _save_apply(cfg: dict[str, bool]) -> None:
    os.makedirs(os.path.dirname(_APPLY_CONFIG_PATH), exist_ok=True)
    tmp = _APPLY_CONFIG_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
    os.replace(tmp, _APPLY_CONFIG_PATH)


_apply_cache: dict[str, bool] = _load_apply()


def is_shadow_apply_enabled(site_id: str) -> bool:
    """写回(apply)开关查询。默认 False（关闭）。"""
    return bool(_apply_cache.get(site_id, False))


def enable_apply(site_id: str, persist: bool = True) -> None:
    if site_id not in _apply_cache:
        raise KeyError(f"未知 site_id: {site_id}")
    _apply_cache[site_id] = True
    if persist:
        _save_apply(_apply_cache)


def disable_apply(site_id: str, persist: bool = True) -> None:
    if site_id not in _apply_cache:
        raise KeyError(f"未知 site_id: {site_id}")
    _apply_cache[site_id] = False
    if persist:
        _save_apply(_apply_cache)


def list_sites() -> list[str]:
    return list(_cfg_cache.keys())


def reload() -> None:
    global _cfg_cache
    _cfg_cache = _load()
