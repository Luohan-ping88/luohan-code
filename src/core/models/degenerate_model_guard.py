"""退化模型守卫（Degenerate Model Guard）—— 默认影子模式，只观测不改输出。

背景（第七轮 2026-11-30 模型侧审计）
-------------------------------------
对 540 条历史逐模型概率（data/archive/raw_model_scores.jsonl）的分析发现：6 个集成模型
中只有 itransformer 输出显著非均匀（KL(vs 均匀)=0.371），mamba/hmm 很弱（0.01-0.03），
而 **stacking(KL=0.0008)、bsts(0.004)、copula(0.008) 近均匀退化**——它们参与加权融合
只会稀释 itransformer 的唯一弱信号。530 样本回测显示剔除它们 top8 略升但校准略降，
差异在噪声内，故本轮**不强行激活剔除**，改为影子观测：每轮记录各模型的 KL-均匀度，
积累活证据，待样本外证据充分再切 active（重归一化权重到非退化模型）。

设计
----
* 纯旁路：observe() 只写 logs/degenerate_guard/，不参与任何预测计算、不改 p_final。
* 任何异常 fail-open，绝不阻断预测。
* KL(p || uniform) = Σ pᵢ·log(pᵢ/0.1)；近均匀（KL < 阈值）视为退化候选。
* 始终保留至少 min_active 个模型（阈值触发也不把活跃集砍到 < min_active）。
* active 模式（未来启用）：把退化模型权重置 0 并在剩余模型间重归一化。
"""

from __future__ import annotations

import json
import os
import threading
from collections import deque
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[3]
DEFAULT_DIR = ROOT / "logs" / "degenerate_guard"
DEFAULT_WINDOW = 200
DEFAULT_KL_THRESHOLD = 0.01
DEFAULT_MIN_ACTIVE = 2
DEFAULT_REPORT_EVERY = 5  # 每 5 次 observe（≈ 1 个预测周期 5 位置）出一份报告

MODEL_NAMES = ["stacking", "hmm", "copula", "bsts", "mamba", "itransformer"]

_LOCK = threading.Lock()
_RING: deque = deque(maxlen=DEFAULT_WINDOW)
_CALLS = 0
_WARNED = False


def _warn_once(message: str) -> None:
    global _WARNED
    if _WARNED:
        return
    _WARNED = True
    import logging

    logging.getLogger("PL5.src.core.models.degenerate_model_guard").warning(message)


def _env_flag(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name, "").strip().lower()
    if raw in ("1", "true", "yes", "on"):
        return True
    if raw in ("0", "false", "no", "off"):
        return False
    return default


def is_enabled(config_enabled: bool = False) -> bool:
    raw = os.environ.get("PL5_DEGENERATE_GUARD", "").strip().lower()
    if raw in ("1", "true", "yes", "on"):
        return True
    if raw in ("0", "false", "no", "off"):
        return False
    return bool(config_enabled)


def guard_dir() -> Path:
    raw = os.environ.get("PL5_DEGENERATE_GUARD_DIR", "").strip()
    return Path(raw) if raw else DEFAULT_DIR


def _kl_uniform(p) -> float:
    import numpy as np

    arr = np.asarray(p, dtype=float).reshape(-1)
    arr = np.clip(arr, 1e-12, None)
    arr = arr / arr.sum()
    return float(np.sum(arr * np.log(arr / 0.1)))


def assess(
    records: list[dict[str, Any]],
    kl_threshold: float = DEFAULT_KL_THRESHOLD,
    min_active: int = DEFAULT_MIN_ACTIVE,
) -> dict[str, Any]:
    """对一组记录（每条含 model_probs: {name: [10 floats]}）评估退化状态。

    返回：{model: {kl_mean, uniform_frac, excluded}, active: [...], n_records}。
    排除规则：KL 均值 < 阈值 的模型标记 excluded，但保证活跃集 ≥ min_active。
    """
    if not records:
        return {"per_model": {}, "active": list(MODEL_NAMES), "n_records": 0}
    import numpy as np

    per: dict[str, dict[str, float]] = {}
    for name in MODEL_NAMES:
        kls, unf = [], 0.0
        for rec in records:
            mp = rec.get("model_probs", {})
            if name not in mp:
                continue
            p = mp[name]
            kl = _kl_uniform(p)
            kls.append(kl)
            if max(p) <= 0.101:  # 近均匀行
                unf += 1.0
        n = len(kls)
        per[name] = {
            "kl_mean": float(np.mean(kls)) if n else float("nan"),
            "uniform_frac": float(unf / n) if n else float("nan"),
            "n": n,
        }
    # 候选排除：KL < 阈值 且有足够样本
    candidates = [
        name for name in MODEL_NAMES
        if per[name]["n"] > 0 and per[name]["kl_mean"] < kl_threshold
    ]
    active = [m for m in MODEL_NAMES if m not in candidates]
    if len(active) < min_active:
        # 保留 KL 最高的候选直到满足 min_active
        kept = sorted(candidates, key=lambda m: per[m]["kl_mean"], reverse=True)[
            : min_active - len(active)
        ]
        active.extend(kept)
    excluded = [m for m in MODEL_NAMES if m not in active]
    for name in MODEL_NAMES:
        per[name]["excluded"] = name in excluded
    return {"per_model": per, "active": active, "excluded": excluded, "n_records": len(records)}


def apply_guard_to_weights(
    weights: dict[str, float], assessment: dict[str, Any]
) -> dict[str, float]:
    """active 模式：把退化模型权重置 0，在剩余模型间重归一化。证据充分后才调用。"""
    active = assessment.get("active", list(weights.keys()))
    out = {k: float(v) for k, v in weights.items()}
    for m in list(out):
        if m not in active:
            out[m] = 0.0
    tot = sum(out.values())
    if tot > 0:
        out = {k: v / tot for k, v in out.items()}
    return out


def observe(
    *,
    period: int | None,
    position: str,
    model_probs: dict[str, Any],
    config: dict[str, Any] | None = None,
) -> bool:
    """影子观测：记录一条逐模型概率，达到 report_every 时评估并落盘报告。

    绝不修改预测输出。config 含 kl_threshold / window / min_active / mode / report_every。
    """
    global _CALLS
    if not is_enabled(bool((config or {}).get("enabled", False))):
        return False
    if period is None and not _env_flag("PL5_DEGENERATE_GUARD_ALL", False):
        return False
    try:
        import numpy as np

        snap = {
            "period": int(period) if period is not None else None,
            "position": str(position),
            "ts": datetime.now().astimezone().isoformat(),
            "model_probs": {
                name: [float(x) for x in np.asarray(model_probs[name], dtype=float).reshape(-1)]
                for name in MODEL_NAMES
                if name in model_probs
            },
        }
        report_every = int((config or {}).get("report_every", DEFAULT_REPORT_EVERY))
        with _LOCK:
            _RING.append(snap)
            _CALLS += 1
            if _CALLS % report_every != 0:
                return False
            window = int((config or {}).get("window", DEFAULT_WINDOW))
            recs = list(_RING)[-window:]
            a = assess(
                recs,
                kl_threshold=float((config or {}).get("kl_threshold", DEFAULT_KL_THRESHOLD)),
                min_active=int((config or {}).get("min_active", DEFAULT_MIN_ACTIVE)),
            )
            mode = str((config or {}).get("mode", "shadow"))
            report = {
                "schema": "pl5.degenerate_guard/1.0",
                "timestamp": snap["ts"],
                "mode": mode,
                "n_records": a["n_records"],
                "window": window,
                "active": a["active"],
                "excluded": a["excluded"],
                "per_model": a["per_model"],
            }
            path = guard_dir() / f"degenerate_{datetime.now().strftime('%Y%m%d')}.jsonl"
            path.parent.mkdir(parents=True, exist_ok=True)
            with open(path, "a", encoding="utf-8") as f:
                f.write(json.dumps(report, ensure_ascii=False) + "\n")
        return True
    except Exception as exc:
        _warn_once(f"[degenerate_model_guard] 观测失败(非阻断): {exc!r}")
        return False


def generate_report_from_ledger() -> dict[str, Any]:
    """离线：读取 model_probs_ledger 最近 N 条，生成退化评估（不写盘，供分析）。"""
    from src.core.models import model_probs_ledger as _mpl

    ld = _mpl.ledger_dir()
    recs: list[dict[str, Any]] = []
    if ld.exists():
        files = sorted(ld.glob("model_probs_*.jsonl"), reverse=True)
        for fp in files[:2]:
            for line in fp.read_text(encoding="utf-8").splitlines():
                try:
                    recs.append(json.loads(line))
                except Exception:
                    continue
                if len(recs) >= DEFAULT_WINDOW:
                    break
            if len(recs) >= DEFAULT_WINDOW:
                break
    return assess(recs[-DEFAULT_WINDOW:])
