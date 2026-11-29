"""P-1 根因回归 + 单真源契约：platform_bus.research_lock_enabled 缺失 → 累计超参每轮被 tuner 重置。

根因回顾（auto_scheduler_v8._load_or_run_hyperparams ~:2565-2588）：
  调度器读取 `self.config["platform_bus"]["research_lock_enabled"]`，其中 self.config =
  config/scheduler_config_v8.json（自 2026-08-17 起为唯一生产真源）。历史上生产配置缺
  platform_bus 段 → 恒 False → 科研锁合并分支永不执行 → tuner 结果（默认
  stacking.base_config.n_estimators=100）每轮覆盖累计值（如 120）。该根因已于 08-17
  在 scheduler_config_v8.json 补入 platform_bus.research_lock_enabled=true 修复。

双真源归并（delivery_v6 第 5 节残留风险）：model_config.yaml 曾另存一份 platform_bus 段
仅供本契约测试读取，与生产 scheduler_config_v8.json 形成双真源（改一个测试绿、另一个生产
关）。现已将 platform_bus 合并为 scheduler_config_v8.json 单真源，并从 model_config.yaml
删除该段，杜绝遮蔽。

本测试文件职责：
  1. 锁定 gating 契约（tmp yaml，源无关，永远成立）：platform_bus 段缺失/False 时，
     gating 判 False 且 tuner 应用后累计值被重置为默认；一旦有人无意改变该路径行为立即报警。
  2. 生产真源契约（scheduler_config_v8.json）：research_lock_enabled 必须为 True；
     若为 False 立即报警（与生产 gating 同构读取）。
  3. 单真源锁定：model_config.yaml 不得再含 platform_bus 段，防双真源回潮。
  4. 机制验证（tmp 隔离）：lock 启用时经真实 research_to_training_bridge.load_research_lock
     + 调度器同款合并循环，累计值得以保留——证明开关打开即可生效。

全部用 monkeypatch + tmp 文件 / 只读加载生产配置；不 import auto_scheduler_v8（太重）。
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import json
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import yaml

from src.core.config import ModelConfig
from src.core.training.hyperparam_tuner import apply_hyperparams_to_config
from src.platforms import artifact_bus
from src.research import research_to_training_bridge as bridge

DEFAULT_N_ESTIMATORS = 100  # tuner 默认值（ModelConfig 内置默认亦为 100）
ACCUMULATED_N_ESTIMATORS = 120  # 假设的累计值（self-learning 多轮累积的目标超参）
HP_KEY = "stacking.base_config.n_estimators"

# 镜像 auto_scheduler_v8._load_or_run_hyperparams ~:2566-2569 的 gating 读取方式：
# `bool((_bus_cfg if hasattr(self,'config') else {}).get("platform_bus", {}).get("research_lock_enabled", False))`
# 对 ModelConfig 而言等价于按嵌套段读取；此处以原始 dict 语义复刻（段缺失 → False）。


def _scheduler_gating_by_raw(cfg_raw: dict) -> bool:
    """与调度器完全同构的 raw-dict 读取：platform_bus 段缺失 → research_lock_enabled=False。"""
    return bool((cfg_raw.get("platform_bus", {}) or {}).get("research_lock_enabled", False))


def _write_yaml(tmp_path: Path, data: dict) -> Path:
    p = tmp_path / "model_config.yaml"
    p.write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")
    return p


def _base_cfg(n_estimators: int = ACCUMULATED_N_ESTIMATORS) -> dict:
    return {"stacking": {"base_config": {HP_KEY.split(".")[-1]: n_estimators}}}


def _make_mc(tmp_path: Path, with_lock: bool, n_estimators: int = ACCUMULATED_N_ESTIMATORS) -> ModelConfig:
    """构造 tmp ModelConfig：含累计超参；with_lock=True 时带 platform_bus 段。"""
    data = _base_cfg(n_estimators)
    if with_lock:
        data["platform_bus"] = {"research_lock_enabled": True}
    return ModelConfig(config_path=_write_yaml(tmp_path, data))


def _tuner_best_default() -> dict:
    """模拟 tuner 产物：无有效缓存/默认输出 → n_estimators=100。"""
    return {"best_config": {"stacking": {"base_config": {"n_estimators": DEFAULT_N_ESTIMATORS}}}}


# ── 1. 当前契约锁定（tmp 隔离，修复前后都必须成立）─────────────────────────
def test_current_contract_missing_section_gating_false(tmp_path) -> None:
    """当前契约：yaml 无 platform_bus 段 → gating 恒 False（根因复现锁定）。"""
    mc = _make_mc(tmp_path, with_lock=False)
    assert "platform_bus" not in mc.raw  # 段确实不存在（根因本体）
    assert _scheduler_gating_by_raw(mc.raw) is False
    # ModelConfig 嵌套读取语义一致：默认 False
    assert bool(mc.get("platform_bus.research_lock_enabled", False)) is False


def test_current_contract_lock_false_gating_false(tmp_path) -> None:
    """当前契约：段存在但 research_lock_enabled=False → gating 仍为 False。"""
    mc = _make_mc(tmp_path, with_lock=False)
    mc.set("platform_bus.research_lock_enabled", False)
    assert _scheduler_gating_by_raw(mc.raw) is False


def test_current_contract_tuner_resets_accumulated_param(tmp_path) -> None:
    """当前契约（缺陷锁定）：gating False → 不合并科研锁 → tuner 应用后累计值被重置为默认 100。

    这就是 P-1 的"buggy"契约：每轮训练 n_estimators 120 → 100。锁定它以侦测回归；
    修复落地后此路径行为不变（开关默认仍关），故本测试在修复后依然成立。
    """
    mc = _make_mc(tmp_path, with_lock=False)  # 无 platform_bus 段（生产现状）
    assert _scheduler_gating_by_raw(mc.raw) is False  # → 合并分支被跳过
    # 调度器随后应用 tuner 结果（真实生产函数）
    apply_hyperparams_to_config(mc, _tuner_best_default())
    assert mc.get(HP_KEY) == DEFAULT_N_ESTIMATORS  # 累计值 120 被覆盖为 100


# ── 2. 生产真源契约（scheduler_config_v8.json）：research_lock_enabled 须 True ──
def test_postfix_production_yaml_enables_research_lock() -> None:
    """生产真源契约：scheduler_config_v8.json 的 platform_bus.research_lock_enabled 必须为
    True（与生产 auto_scheduler_v8 同构读取 self.config["platform_bus"]）。只读加载，不写。

    这是 P-1 根因的直接生产断言：若该键为 False/缺失，生产 gating 判 False → 科研锁合并分支
    永不执行 → tuner 每轮把累计超参重置为默认（n_estimators 120→100）。
    """
    sched_path = Path(__file__).resolve().parent.parent / "config" / "scheduler_config_v8.json"
    assert sched_path.exists(), f"生产调度配置缺失: {sched_path}"
    with sched_path.open(encoding="utf-8") as fh:
        sched_cfg = json.load(fh)
    assert _scheduler_gating_by_raw(sched_cfg) is True, (
        "scheduler_config_v8.json.platform_bus.research_lock_enabled 必须为 True；"
        "否则生产 gating 判 False → 科研锁合并分支永不执行 → tuner 每轮重置累计超参（P-1 回潮）"
    )


# ── 3. 单真源锁定：model_config.yaml 不得再含 platform_bus 段（防双真源回潮）──
def test_single_source_model_config_has_no_platform_bus() -> None:
    """单真源锁定：model_config.yaml 不得含 platform_bus 段。

    双真源根因（delivery_v6 第5节残留风险）：model_config.yaml 曾另存一份 platform_bus 仅供
    契约测试读取，与 scheduler_config_v8.json 形成双真源（改一个测试绿、另一个生产关）。现已
    归并为 scheduler_config_v8.json 单真源。此测试锁死：任何回潮（重新往 model_config.yaml
    加 platform_bus）都会立即失败，逼出显式决策而非静默遮蔽。
    """
    yaml_path = Path(__file__).resolve().parent.parent / "config" / "model_config.yaml"
    assert yaml_path.exists(), f"生产模型配置缺失: {yaml_path}"
    with yaml_path.open(encoding="utf-8") as fh:
        cfg_raw = yaml.safe_load(fh) or {}
    assert "platform_bus" not in cfg_raw, (
        "model_config.yaml 不得含 platform_bus 段（双真源已归并到 scheduler_config_v8.json）；"
        "若需此段，必须先显式决策双真源方案而非静默遮蔽"
    )


# ── 4. 机制验证（tmp 隔离）：开关打开后累计值经真实桥接得以保留 ────────────
def _make_research_lock_file(tmp_path: Path, hyperparams: dict) -> None:
    lock_path = tmp_path / "research_lock.json"
    lock_path.write_text(
        __import__("json").dumps(
            {
                "schema_version": "1.0",
                "published_at": "t",
                "producer": "research_to_training_bridge",
                "data": {"generated_at": "t", "applied": True, "hyperparams": hyperparams},
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    return lock_path


def test_postfix_lock_merge_preserves_accumulated_param(tmp_path, monkeypatch) -> None:
    """机制验证：research_lock_enabled=True 时，真实 load_research_lock + 调度器同款
    合并循环把累计值（120）保留在 tuner 默认（100）之上。"""
    mc = _make_mc(tmp_path, with_lock=True)  # tmp yaml：platform_bus.research_lock_enabled=true
    assert _scheduler_gating_by_raw(mc.raw) is True
    # 科研锁产物重定向到 tmp（真实 artifact_bus + bridge 代码路径）
    lock_file = _make_research_lock_file(
        tmp_path, {HP_KEY: ACCUMULATED_N_ESTIMATORS}
    )
    monkeypatch.setitem(artifact_bus.PLATFORM_ARTIFACTS["research_lock"], "path", str(lock_file))
    # 复刻调度器 _load_or_run_hyperparams 的执行序：先 tuner 覆盖，再（开关开启时）合并科研锁
    apply_hyperparams_to_config(mc, _tuner_best_default())
    assert mc.get(HP_KEY) == DEFAULT_N_ESTIMATORS  # tuner 先重置为 100（与生产一致）
    _lock = bridge.load_research_lock()
    assert _lock.get(HP_KEY) == ACCUMULATED_N_ESTIMATORS  # 真实桥接取到累计值
    for _k, _v in _lock.items():  # 与调度器 ~:2576-2581 同款合并循环
        mc.set(_k, _v)
    assert mc.get(HP_KEY) == ACCUMULATED_N_ESTIMATORS  # 修复机制：累计值被保留


def test_load_research_lock_whitelist_filters_non_allowed_keys(tmp_path, monkeypatch) -> None:
    """白名单护栏：科研锁中非白名单键被真实 bridge 过滤，不越权进入训练配置。"""
    lock_file = _make_research_lock_file(
        tmp_path, {HP_KEY: ACCUMULATED_N_ESTIMATORS, "evil.key.arbitrary": 1}
    )
    monkeypatch.setitem(artifact_bus.PLATFORM_ARTIFACTS["research_lock"], "path", str(lock_file))
    lock = bridge.load_research_lock()
    assert HP_KEY in lock
    assert "evil.key.arbitrary" not in lock
