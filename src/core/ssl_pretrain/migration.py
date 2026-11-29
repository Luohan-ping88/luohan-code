# -*- coding: utf-8 -*-
"""SSL 先验 → 主链证据空间 迁移层（v1 = 影子对照，纯函数、只读、只算不写）。

**晋升路径（2026-11-08 客户令「一切按照智能决策为主，无需经过客户拍板」自动化）**：
* v1 的唯一合法消费场景是**影子对照**——把 SSL 学到的位置边际数字先验
  （``ssl_representation.json`` 的 ``position_priors``，来源
  ``data_window_marginal``）与生产融合分布（``data/archive/fusion_trace.jsonl``
  最近一条记录的 ``p_final``）做逐位置 L1 距离 + top8 集合重合的**离线度量**，
  结果只写 ``results/``（影子报告），不进入任何预测数值热路径，
  不改 171 列特征契约，不写 logs/ models/ data/ config/ 等生产哨兵根。
* 晋升（``apply_weight>0`` 或把本产物用作训练 init 消费）的唯一前置：
  **SSL 门（M1-M6）过门——``final_verdict=PASS`` 即自动准入，无人工批准环节**
  （``admission_status()`` 为唯一裁决读取口）。NOT_ADMITTED 判定逻辑本身
  不得更改；门未过（NOT_ADMITTED/UNKNOWN）时，任何代码路径不得消费本模块
  返回的先验做加权 / 替换 / 注入（影子对照度量不受限）。

加载侧全部 fail-closed：产物缺失 / schema 不符 / 指纹缺失 / 超过 48h 新鲜度
窗口一律返回 ``None``，调用方（影子脚本）以 ``ssl_artifact_absent`` 收场，
exit 0 不报错。
"""
from __future__ import annotations

import json
import os
from pathlib import Path

import numpy as np

from .artifact_export import load_artifact
from .config import DEFAULT_ENV

__all__ = [
    "ARTIFACT_NAME",
    "MAX_ARTIFACT_AGE_HOURS",
    "admission_status",
    "artifact_path",
    "load_ssl_priors",
    "priors_for_position",
    "compare_with_fused",
]

# 产物文件名与新鲜度窗口（与 stage.REPORT_FILE_WHITELIST 登记名一致）。
ARTIFACT_NAME = "ssl_representation.json"
MAX_ARTIFACT_AGE_HOURS = 48.0
# 位置名真源在 data.POSITIONS（"wan"/"qian"/"bai"/"shi"/"ge"）；
# 本模块为保持轻量不 import data（避免连带 pandas），键名以字符串约定钉死。
_KNOWN_POSITIONS = ("wan", "qian", "bai", "shi", "ge")
_NORM_TOL = 1e-6


def artifact_path(repo_root: str | Path) -> Path:
    """SSL 表征产物路径：``<root>/<PL5_SSL_REPORT_DIR 或默认>/ssl_representation.json``。

    报告目录与 stage 实际落盘位置同源（``PL5_SSL_REPORT_DIR`` env →
    ``config.DEFAULT_ENV`` 默认值 ``.tmp/ssl_pretrain_20261106/``）。
    """
    root = Path(repo_root)
    report_dir = os.environ.get("PL5_SSL_REPORT_DIR", "").strip() or str(
        DEFAULT_ENV["PL5_SSL_REPORT_DIR"]
    ).strip()
    return root / report_dir.replace("\\", "/") / ARTIFACT_NAME


# ── SSL 门终态语义（2026-11-08 客户令「智能决策为主，无需客户拍板」）────────
# PASS ⇒ 自动准入（apply/init 消费解锁）；NOT_ADMITTED ⇒ 只许影子对照；UNKNOWN ⇒ fail-closed。
ADMISSION_PASS = "ADMITTED"  # nosec B105 - 状态常量非口令
ADMISSION_NOT_PASS = "NOT_ADMITTED"  # nosec B105 - 状态常量非口令
ADMISSION_UNKNOWN = "UNKNOWN"


def admission_status(repo_root: str | Path) -> str:
    """SSL 门终态**唯一裁决读取口**（自动准入，无人工环节）。

    读与表征产物同目录的 ``control_report.json`` 的 ``final_verdict``
    （SSL 离线评估 M1-M6 的自动裁决）：

    - ``"PASS"``         ⇒ ``ADMITTED``（门过即自动准入，未来 apply/init 消费解锁）
    - ``"NOT_ADMITTED"`` ⇒ ``NOT_ADMITTED``（未过门，只许影子对照度量）
    - 其余 / 缺失 / 损坏 ⇒ ``UNKNOWN``（fail-closed：一律按未准入处理）

    未来任何 apply/init 消费点（apply_weight>0、训练 init）必须以本函数返回
    ``ADMITTED`` 为唯一放行条件——门是实时读的，不接受转述的准入结论。
    """
    report = artifact_path(repo_root).parent / "control_report.json"
    try:
        data = json.loads(report.read_text(encoding="utf-8"))
        verdict = str((data or {}).get("final_verdict") or "").strip().upper()
    except (OSError, UnicodeDecodeError, ValueError):
        return ADMISSION_UNKNOWN
    if verdict == "PASS":
        return ADMISSION_PASS
    if verdict == "NOT_ADMITTED":
        return ADMISSION_NOT_PASS
    return ADMISSION_UNKNOWN


def load_ssl_priors(repo_root: str | Path) -> dict | None:
    """加载并校验 SSL 表征产物（schema/指纹/新鲜度 fail-closed）。

    Returns:
        dict: 合法产物；任何不满足（含文件缺失）返回 ``None``，⛔ 不抛异常。
    """
    try:
        return load_artifact(artifact_path(repo_root), max_age_hours=MAX_ARTIFACT_AGE_HOURS)
    except Exception:  # fail-closed：任何意外一律视为「产物不可用」
        return None


def priors_for_position(priors: dict, pos: str) -> np.ndarray | None:
    """取某位置的 10 维边际先验并校验归一化（sum≈1、非负、有限）。

    Returns:
        np.ndarray | None: 校验通过返回 float64 向量，否则 ``None``。
    """
    if not isinstance(priors, dict):
        return None
    vec = priors.get(pos)
    if not isinstance(vec, (list, tuple)) or len(vec) != 10:
        return None
    try:
        arr = np.asarray(vec, dtype=np.float64)
    except (TypeError, ValueError):
        return None
    if arr.shape != (10,) or not bool(np.all(np.isfinite(arr))) or bool(np.any(arr < 0.0)):
        return None
    total = float(arr.sum())
    if not np.isfinite(total) or abs(total - 1.0) > _NORM_TOL:
        return None
    return arr


def compare_with_fused(priors: dict, fused_probs: dict) -> dict:
    """逐位置比较 SSL 先验与融合分布：L1 距离 + top8 集合重合数。**只算不写**。

    Args:
        priors: ``position_priors``（pos -> 10 维归一化 list）。
        fused_probs: pos -> 10 维融合分布（如 fusion_trace 的 ``p_final``）；
            防御性归一化（和>0 即可，不假定严格 sum=1）。

    Returns:
        dict: ``{"per_position": {pos: {"l1_distance", "top8_overlap",
        "top8_prior", "top8_fused"}}, "n_positions_compared": int,
        "skipped": {pos: reason}}``。先验或融合向量非法的位置进 ``skipped``
        并继续其余位置，⛔ 不抛异常、不静默给 0 值假数据。
    """
    per_position: dict[str, dict] = {}
    skipped: dict[str, str] = {}
    for pos, fused in dict(fused_probs).items():
        prior = priors_for_position(priors, pos)
        if prior is None:
            skipped[str(pos)] = "prior_invalid_or_missing"
            continue
        try:
            fused_arr = np.asarray(fused, dtype=np.float64).ravel()
        except (TypeError, ValueError):
            skipped[str(pos)] = "fused_not_numeric"
            continue
        if fused_arr.shape != (10,) or not bool(np.all(np.isfinite(fused_arr))):
            skipped[str(pos)] = "fused_shape_or_finite_invalid"
            continue
        if bool(np.any(fused_arr < 0.0)):
            skipped[str(pos)] = "fused_negative"
            continue
        fused_sum = float(fused_arr.sum())
        if not np.isfinite(fused_sum) or fused_sum <= 0.0:
            skipped[str(pos)] = "fused_sum_nonpositive"
            continue
        fused_norm = fused_arr / fused_sum
        # top8：argsort 降序取前 8 个数字下标（确定性：相同值按 numpy 稳定序）。
        top8_prior = set(np.argsort(prior)[::-1][:8].tolist())
        top8_fused = set(np.argsort(fused_norm)[::-1][:8].tolist())
        per_position[str(pos)] = {
            "l1_distance": float(np.abs(prior - fused_norm).sum()),
            "top8_overlap": int(len(top8_prior & top8_fused)),
            "top8_prior": sorted(int(i) for i in top8_prior),
            "top8_fused": sorted(int(i) for i in top8_fused),
        }
    return {
        "per_position": per_position,
        "n_positions_compared": len(per_position),
        "skipped": skipped,
        "known_positions": list(_KNOWN_POSITIONS),
    }
