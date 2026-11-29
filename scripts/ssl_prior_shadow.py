#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""SSL 先验影子对照脚本（v1 = 只算不写生产；产物只落 results/）。

读取（全部只读）：
  1. SSL 表征产物 ``<PL5_SSL_REPORT_DIR 或默认 .tmp/ssl_pretrain_20261106/>/
     ssl_representation.json``（由 stage.py 评估后落盘；经 ``load_ssl_priors``
     做 schema / 指纹 / 48h 新鲜度 fail-closed 校验）；
  2. 生产融合分布真源 ``data/archive/fusion_trace.jsonl``：取每个位置**最近一条**
     含 ``p_final``（10 维）的记录。

输出：``results/ssl_prior_shadow/ssl_prior_shadow_<ts>.json``
（逐位置 L1 距离、top8 集合重合数、时间戳、产物 fingerprint、skipped 原因）。

边界（⛔ 纪律红线）：
* 纯影子对照：不改 predict 数值热路径、不改 171 列特征契约、
  不写 logs/ models/ data/ config/ 等生产哨兵根；
* SSL 产物缺失 / 过期时输出 ``{"status":"ssl_artifact_absent"}`` 并 exit 0
  （不报错——影子对照的前提是 SSL 产物可用，缺产物属正常稳态）；
* 晋升路径预注册见 ``src/core/ssl_pretrain/migration.py`` 模块 docstring。

用法：venv/Scripts/python.exe scripts/ssl_prior_shadow.py [--repo-root F:/PL5]
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.core.ssl_pretrain.migration import (  # noqa: E402  （sys.path 注入后置导入）
    admission_status,
    compare_with_fused,
    load_ssl_priors,
)

FUSION_TRACE = ROOT / "data" / "archive" / "fusion_trace.jsonl"
TZ8 = timezone(timedelta(hours=8))


def latest_fused_probs(trace_path: Path) -> dict:
    """解析 jsonl，取每个位置最近一条含 10 维 ``p_final`` 的记录（后行覆盖前行）。"""
    fused: dict[str, list] = {}
    try:
        text = trace_path.read_text(encoding="utf-8")
    except OSError:
        return {}
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if not isinstance(rec, dict):
            continue
        pos = rec.get("position")
        vec = rec.get("p_final")
        if not isinstance(pos, str) or not isinstance(vec, list) or len(vec) != 10:
            continue
        fused[pos] = vec
    return fused


def _write_report(root: Path, payload: dict, ts_compact: str) -> Path:
    """把影子报告写到 ``<root>/results/ssl_prior_shadow/``（results 是允许的输出根）。"""
    out_dir = root / "results" / "ssl_prior_shadow"
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"ssl_prior_shadow_{ts_compact}.json"
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return path


def main() -> int:
    ap = argparse.ArgumentParser(
        description="SSL 先验 vs 生产融合分布影子对照（只算不写生产）"
    )
    ap.add_argument("--repo-root", default=str(ROOT), help="仓库根（默认脚本所在仓库）")
    args = ap.parse_args()
    root = Path(args.repo_root).resolve()

    now = datetime.now(TZ8)
    ts = now.isoformat(timespec="seconds")
    ts_compact = now.strftime("%Y%m%d_%H%M%S")

    priors_artifact = load_ssl_priors(root)
    if priors_artifact is None:
        # fail-closed 的正常稳态：无可用 SSL 产物 → 出缺席报告，exit 0。
        payload = {
            "status": "ssl_artifact_absent",
            "generated_at": ts,
            "note": "SSL 表征产物缺失/过期/schema 不符；影子对照未执行，属正常稳态",
        }
        path = _write_report(root, payload, ts_compact)
        print(json.dumps(payload, ensure_ascii=False))
        print(f"[ssl_prior_shadow] {path}")
        return 0

    fused = latest_fused_probs(FUSION_TRACE)
    if not fused:
        payload = {
            "status": "fusion_trace_absent",
            "generated_at": ts,
            "note": "fusion_trace.jsonl 缺失或无有效 p_final 记录；影子对照未执行",
        }
        path = _write_report(root, payload, ts_compact)
        print(json.dumps(payload, ensure_ascii=False))
        print(f"[ssl_prior_shadow] {path}")
        return 0

    comparison = compare_with_fused(priors_artifact.get("position_priors", {}), fused)
    payload = {
        "status": "ok",
        "generated_at": ts,
        "artifact_fingerprint": priors_artifact.get("fingerprint"),
        "artifact_generated_at": priors_artifact.get("generated_at"),
        "priors_source": priors_artifact.get("priors_source"),
        # SSL 门自动裁决终态（2026-11-08 客户令：PASS 即自动准入，无人工环节）
        "admission_status": admission_status(root),
        "fusion_trace": "data/archive/fusion_trace.jsonl",
        **comparison,
    }
    path = _write_report(root, payload, ts_compact)
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    print(f"[ssl_prior_shadow] {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
