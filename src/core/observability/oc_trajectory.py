"""OC 全链路轨迹追踪（看得透）。

v1（离线事后聚合）：按 period 把观察事件与预测档案归组，重建每期轨迹。
不依赖主链埋点。纯 stdlib。
"""
from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path
from typing import Optional


def build_trajectory(
    observations_path: Path,
    archive_path: Optional[Path] = None,
    tail: int = 20000,
) -> dict:
    """按 period 归组观察，并标注该期是否有预测档案覆盖。"""
    periods: dict[str, dict] = defaultdict(lambda: {"observations": [], "categories": []})
    if Path(observations_path).exists():
        try:
            lines = Path(observations_path).read_text(encoding="utf-8").splitlines()[-tail:]
        except Exception:
            lines = []
        for raw in lines:
            raw = raw.strip()
            if not raw:
                continue
            try:
                rec = json.loads(raw)
            except Exception:
                continue
            _p = rec.get("period")
            p = str(_p) if _p is not None else "unknown"
            cat = rec.get("category", "unknown")
            periods[p]["observations"].append({
                "ts": rec.get("ts"),
                "category": cat,
                "payload_keys": list((rec.get("payload") or {}).keys()),
            })
            if cat not in periods[p]["categories"]:
                periods[p]["categories"].append(cat)

    predicted: set[str] = set()
    # 【O-78】档案可读性三态：readable / error / not_given。
    # 原实现在解析失败时静默 pass ⇒ predicted 恒为空集 ⇒ 与「未提供档案」「档案为空」
    # 无法区分，`has_prediction` 一律退化为 None（等价于"覆盖未知"）——本质是把
    # **档案损坏**伪装成**未做覆盖**，OC 覆盖率指标被静默压低且调用方零提示。
    # 这里保留原降级语义（不抛异常、不伪造 True/False），只把失败**显式可见**。
    archive_source: dict = {
        "path": str(archive_path) if archive_path else None,
        "given": bool(archive_path),
        "readable": None,
        "error": None,
    }
    if archive_path and Path(archive_path).exists():
        try:
            arch = json.loads(Path(archive_path).read_text(encoding="utf-8"))
            if isinstance(arch, list):
                predicted = {str(e.get("period")) for e in arch if isinstance(e, dict)}
            elif isinstance(arch, dict):
                predicted = {str(k) for k in arch.keys()}
            archive_source["readable"] = True
        except Exception as exc:
            archive_source["readable"] = False
            archive_source["error"] = f"{type(exc).__name__}: {exc}"[:300]

    out: dict[str, dict] = {}
    for p, v in periods.items():
        out[p] = {
            "observation_count": len(v["observations"]),
            "categories": v["categories"],
            "has_prediction": (p in predicted) if predicted else None,
        }
    return {
        "schema_version": "oc.trajectory/1.0",
        "periods_covered": len(out),
        "periods": dict(sorted(out.items())),
        # 档案可读性状态（O-78）：调用方须先判 archive_source.readable is not False，
        # 否则 has_prediction=None 不可解释为"该期未预测"。
        "archive_source": archive_source,
    }
