"""
科研 → 训练 桥接（GATED · 验证后覆盖，修复影子配置陷阱）
=========================================================

读取科研台账 research_ledger.jsonl 中 **edge_detected=True** 的记录（已通过
walk-forward OOS + 二项 + FDR-BH + 置换零分布 四重门），产出：

  - feature_strategy_manifest.json：科研验证过的特征策略清单（供训练启用）
  - research_lock.json：科研验证后的超参/特征锁（仅限白名单键），训练在 tuner 结果之上合并

关键：这直接修复「self-learning 写 model_config.yaml 被 tuner 每轮覆盖成影子配置」的陷阱——
科研锁是**唯一合法、经四重门验证**的覆盖通道，且默认关闭（安全默认）。

纪律
----
  * 仅 edge_detected=True 才晋升；否则诚实留白。
  * research_lock_enabled=False 时 emit_training_manifests 只做体检(dry-run)，不写任何锁。
  * 超参键受白名单约束，防止越权破坏训练稳定性。
"""

from __future__ import annotations

import json
import logging
from pathlib import Path

# 历史兼容：ledger 中可能残留旧值 "NO_EDGE"（2026-09-10 退役为 "BELOW_GATE"），
# 判定用途一律经 normalize_verdict() 归一。
from src.core.adaptive.signal_gate import (
    VERDICT_EDGE,
    normalize_verdict,
)
from src.core.utils.time_utils import now_utc8
from src.platforms.artifact_bus import PLATFORM_ARTIFACTS

_LEDGER = Path(PLATFORM_ARTIFACTS["research_ledger"]["path"])
_LOCK_NAME = "research_lock"
_MANIFEST_NAME = "feature_strategy_manifest"

# 允许科研锁覆盖的超参键（白名单，防止越权破坏训练）
_ALLOWED_HP_KEYS = {
    "stacking.base_config.n_estimators",
    "stacking.base_config.max_depth",
    "stacking.base_config.learning_rate",
    "stacking.base_config.num_leaves",
    "stacking.base_config.subsample",
    "stacking.base_config.colsample_bytree",
    "stacking.base_config.min_child_weight",
    "stacking.base_config.reg_alpha",
    "stacking.base_config.reg_lambda",
}


def _load_ledger_edges() -> list:
    if not _LEDGER.exists():
        return []
    edges = []
    for line in _LEDGER.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            r = json.loads(line)
        except Exception:
            logging.getLogger("PL5.src.research.research_to_training_bridge").warning('[silent-except] src/research/research_to_training_bridge.py:L58 in _load_ledger_edges: Exception 异常被静默吞掉，已留痕', exc_info=True)
            continue
        if r.get("edge_detected") or normalize_verdict(r.get("verdict")) == VERDICT_EDGE:
            edges.append(r)
    return edges


def emit_training_manifests(enabled: bool = False, run_logger=None) -> dict:
    """enabled=False 时只做体检(dry-run)，不写 manifest/lock。"""
    edges = _load_ledger_edges()
    manifest = {
        "generated_at": now_utc8().isoformat(timespec="seconds"),
        "source": "research_ledger",
        "n_edges": len(edges),
        "applied": False,
        "feature_strategies": [],
    }
    lock = {
        "generated_at": now_utc8().isoformat(timespec="seconds"),
        "source": "research_ledger(edge_detected=True)",
        "applied": False,
        "hyperparams": {},
        "note": "仅在 platform_bus.research_lock_enabled=True 且记录含可锁超参时才写入非空锁",
    }
    for r in edges:
        manifest["feature_strategies"].append(
            {
                "logic": r.get("logic"),
                "feature_combo": r.get("feature_combo"),
                "k": r.get("k"),
                "oos_hit_rate": r.get("oos_hit_rate"),
                "p_perm": r.get("p_perm"),
                "edge_detected": True,
            }
        )
        hp = r.get("validated_hyperparams") or {}
        for k, v in hp.items():
            if k in _ALLOWED_HP_KEYS:
                lock["hyperparams"][k] = v

    if enabled:
        from src.platforms.artifact_bus import publish

        publish(_MANIFEST_NAME, manifest, run_logger=run_logger)
        if lock["hyperparams"]:
            lock["applied"] = True
            publish(_LOCK_NAME, lock, run_logger=run_logger)
            return {
                "edges": len(edges),
                "manifest_written": True,
                "lock_keys": list(lock["hyperparams"].keys()),
                "note": "已正式产出 manifest/lock（research_lock_enabled=True）",
            }
        if run_logger:
            run_logger.info("[科研→训练] 无已验证超参可锁（诚实：本轮无 edge 通过或无可锁键）")
        return {
            "edges": len(edges),
            "manifest_written": True,
            "lock_keys": [],
            "note": "已写 manifest；无已验证超参可锁（诚实留白）",
        }

    return {
        "edges": len(edges),
        "manifest_written": False,
        "lock_keys": [],
        "note": (
            f"体检完成：发现 {len(edges)} 条 edge；research_lock_enabled=False，"
            f"未写锁（安全默认）"
        ),
    }


def load_research_lock(run_logger=None) -> dict:
    """训练加载器调用：返回白名单内的已验证超参锁（空 dict 表示无锁）。"""
    try:
        from src.platforms.artifact_bus import consume

        d = consume(_LOCK_NAME, default=None, run_logger=run_logger)
        if not d:
            return {}
        hp = d.get("hyperparams", {})
        return {k: v for k, v in hp.items() if k in _ALLOWED_HP_KEYS}
    except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
        if run_logger:
            run_logger.warning(f"[科研→训练] 锁加载失败(忽略): {e}")
        return {}


if __name__ == "__main__":
    import pprint

    pprint.pprint(emit_training_manifests(enabled=False))
