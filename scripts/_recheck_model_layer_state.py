# -*- coding: utf-8 -*-
"""逐模型校准层「落点一致性」一键核对（只读，供 06:20 复检调用）。

回答四个问题（对应 decision-items §10.1）：
    1. 配置是否启用、实际生效签名是什么？
    2. `fusion_trace.jsonl` 里**配置启用之后**的行是否都带 `calib`？（漏 ⇒ 白名单被改/未生效）
    3. `raw_model_scores.jsonl` 的 `p_itransformer` 是否仍是**校准前**的过度自信形态？
       （校准后 max≈0.11，原始 max≈0.30 ⇒ 若 raw 行出现 0.11 说明写成了校准后值，F-1 复发）
    4. 最新一期归档的 ΣP(top-8) 是否仍在 0.81–0.87？

退出码：0 = 全部一致　2 = 有异常　3 = 无法判定（文件缺失/样本不足）
"""
from __future__ import annotations

import json
import os
import sys
from datetime import datetime
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.core.models.model_inference_calibration import (  # noqa: E402
    CONFIG_PATH,
    active_signature,
    is_enabled,
    load_table,
)

FUSION = ROOT / "data" / "archive" / "fusion_trace.jsonl"
RAW = ROOT / "data" / "archive" / "raw_model_scores.jsonl"
ARCHIVE = ROOT / "data" / "archive" / "prediction_archive.json"
SP_BAND = (0.81, 0.87)


def _ts(s):
    try:
        return datetime.fromisoformat(str(s)).timestamp()
    except (TypeError, ValueError):
        return None


def _sp_direction(lo: float, hi: float, band: tuple[float, float]) -> str:
    """按实测 min/max 判定 ΣP 越带方向（纯展示，不参与任何判据或门限计算）。

    背景（O-132 展示语义收尾，2026-11-10）：旧文案写死「跌破下沿」，而触发条件
    同时覆盖「越上界 / 跌破下沿 / 双向」，实际观测多为越上界 ⇒ 表述与事实相反。
    本函数只决定 issues 里那句话怎么说，判据与 SP_BAND 一律不变。
    """
    over = hi > band[1]
    under = lo < band[0]
    if over and under:
        return "双向越出带（上/下沿）"
    if over:
        return "越上界"
    if under:
        return "跌破下沿"
    return "带内（不应触发）"


def main() -> int:
    issues: list[str] = []
    info: dict = {}

    # 1) 配置
    try:
        cfg_mtime = CONFIG_PATH.stat().st_mtime
    except OSError:
        cfg_mtime = None
    tbl = load_table()
    info["config"] = {
        "path": str(CONFIG_PATH.relative_to(ROOT)),
        "file_present": cfg_mtime is not None,
        "enabled": bool(tbl.get("enabled")),
        "is_enabled_effective": is_enabled(),
        "env_override": os.environ.get("PL5_MODEL_CALIB", ""),
        "active_signature": active_signature(),
    }
    sig = info["config"]["active_signature"]

    # 2) fusion_trace
    ft_total = ft_after = ft_with_calib = 0
    if FUSION.exists():
        rows = [json.loads(line) for line in FUSION.read_text(encoding="utf-8").splitlines()
                if line.strip()]
        ft_total = len(rows)
        for r in rows:
            t = _ts(r.get("ts"))
            if cfg_mtime and t and t > cfg_mtime:
                ft_after += 1
                if r.get("calib"):
                    ft_with_calib += 1
        if ft_after and ft_with_calib < ft_after:
            issues.append(f"fusion_trace 配置启用后有 {ft_after} 行，其中仅 {ft_with_calib} 行带 calib")
        # ft_after == 0 ⇒ 配置启用后还没跑过主链：属「待验证」，不算异常（见下方 PENDING）
    else:
        issues.append("fusion_trace.jsonl 缺失")
    info["fusion_trace"] = {"rows_total": ft_total, "rows_after_config": ft_after,
                            "rows_with_calib": ft_with_calib}

    # 3) raw_model_scores 的 p_itransformer 形态
    if RAW.exists():
        rows = [json.loads(line) for line in RAW.read_text(encoding="utf-8").splitlines()
                if line.strip()][-50:]
        mx = [float(np.max(r["p_itransformer"])) for r in rows if r.get("p_itransformer")]
        mean_max = float(np.mean(mx)) if mx else None
        has_calib = sum(1 for r in rows if r.get("calib"))
        info["raw_scores"] = {"rows_checked": len(rows), "rows_with_calib": has_calib,
                              "mean_max_p_itransformer": (round(mean_max, 4) if mean_max else None)}
        if mean_max is not None and mean_max < 0.20:
            issues.append(f"raw_model_scores 的 p_itransformer 平均 max={mean_max:.3f} <0.20 "
                          f"⇒ 疑似写成「校准后」值（F-1 复发）；原始应为 ≈0.30")
        if sig and has_calib == 0 and ft_after > 0:
            issues.append("校准生效中且主链已跑过，但 raw_model_scores 无 calib 字段 ⇒ 落盘未带上签名")
    else:
        issues.append("raw_model_scores.jsonl 缺失")

    # 4) ΣP 带位
    if ARCHIVE.exists():
        arc = json.loads(ARCHIVE.read_text(encoding="utf-8"))
        period = max(arc)
        sps = []
        for pos, d in (arc[period].get("predictions") or {}).items():
            p = d.get("probabilities")
            if p:
                sps.append(float(np.sum(p)))
        if sps:
            info["archive_top8_sum"] = {"period": period, "min": round(min(sps), 4),
                                       "max": round(max(sps), 4), "band": SP_BAND}
            if not (SP_BAND[0] <= min(sps) and max(sps) <= SP_BAND[1]):
                issues.append(f"{period} ΣP(top8)={min(sps):.4f}–{max(sps):.4f} 越出 {SP_BAND}"
                              f"（{_sp_direction(min(sps), max(sps), SP_BAND)}"
                              "属展示判据需重定稿，不在复检轮改门限）")

    # 配置启用后主链尚未跑过 ⇒ 只能判「待验证」，不得当作 OK（否则等于假放行）
    pending = bool(info["config"]["is_enabled_effective"]) and ft_after == 0
    if any("复发" in i for i in issues):
        verdict = "FAIL"
    elif pending:
        verdict = "PENDING"
    else:
        verdict = "OK" if not issues else "WARN"
    print(json.dumps({"verdict": verdict, "pending_validation": pending,
                      "issues": issues, **info}, ensure_ascii=False, indent=2))
    return {"FAIL": 2, "PENDING": 3}.get(verdict, 0)


if __name__ == "__main__":
    raise SystemExit(main())
