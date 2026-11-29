"""生产预测归档的数据集与基线工具（只读，供实验脚本复用）。

本模块不做预测、不训练、不写生产状态；只负责：

* 读取 ``data/archive/prediction_archive.json``；
* 抽取「已对账 + actual 完整 + 10 维 fused_probs」的记录；
* 构造严格扩展窗口的频率基线；
* 计算 log loss/Brier/ECE/Top-8/排除集指标；
* 配对 bootstrap。

把这段逻辑集中在一处，避免 ``run_baseline_report.py`` 与校准实验脚本各写一份。
"""

from __future__ import annotations

import hashlib
import json
import subprocess
from pathlib import Path
from typing import Any

import numpy as np

from src.core.evaluation.exclusion_metrics import summarize_exclusion
from src.core.evaluation.strict_scoring import log_score, summarize

POSITIONS = ["wan", "qian", "bai", "shi", "ge"]


def sha256_file(path: Path) -> str:
    """文件 SHA256。"""
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def git_commit(root: Path) -> str:
    """当前 git 短哈希；失败返回 ``unknown``。"""
    try:
        return subprocess.check_output(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=str(root),
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip()
    except Exception:
        return "unknown"


def load_archive(path: Path) -> dict[str, Any]:
    """读取 prediction_archive（period -> record）。"""
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError(f"prediction_archive 必须是 period->record 的 object: {path}")
    return raw


def extract_archive_records(
    archive: dict[str, Any],
    k: int = 8,
) -> tuple[list[int], np.ndarray, np.ndarray, int]:
    """抽取已对账且含 10 维 ``fused_probs`` 的记录。

    Returns:
        ``(periods, P, Y, skipped)``，其中 ``P`` 形状 ``(n, 5, 10)``，
        ``Y`` 形状 ``(n, 5)``；按 period 升序。
    """
    rows: list[tuple[int, np.ndarray, np.ndarray]] = []
    skipped = 0
    for key, rec in archive.items():
        try:
            period = int(key)
        except (TypeError, ValueError):
            skipped += 1
            continue
        if not isinstance(rec, dict) or not rec.get("reconciled"):
            skipped += 1
            continue
        actual = rec.get("actual") or {}
        predictions = rec.get("predictions") or {}
        if not isinstance(actual, dict) or not isinstance(predictions, dict):
            skipped += 1
            continue
        probs = []
        targets = []
        ok = True
        for pos in POSITIONS:
            entry = predictions.get(pos) or {}
            if not isinstance(entry, dict):
                ok = False
                break
            fused = entry.get("fused_probs")
            if not isinstance(fused, (list, tuple)) or len(fused) != 10:
                ok = False
                break
            try:
                probs.append([float(x) for x in fused])
                targets.append(int(actual[pos]))
            except (KeyError, TypeError, ValueError):
                ok = False
                break
        if not ok:
            skipped += 1
            continue
        p_arr = np.asarray(probs, dtype=np.float64)
        y_arr = np.asarray(targets, dtype=np.int64)
        try:
            summarize_exclusion(p_arr, y_arr, k=k)
        except ValueError:
            skipped += 1
            continue
        rows.append((period, p_arr, y_arr))

    rows.sort(key=lambda x: x[0])
    periods = [r[0] for r in rows]
    P = np.stack([r[1] for r in rows], axis=0) if rows else np.empty((0, len(POSITIONS), 10))
    Y = (
        np.stack([r[2] for r in rows], axis=0)
        if rows
        else np.empty((0, len(POSITIONS)), dtype=np.int64)
    )
    return periods, P, Y, skipped


def load_history(path: Path) -> tuple[np.ndarray, np.ndarray]:
    """读取 processed CSV，返回按 period 升序的 ``(periods, digits)``。"""
    import pandas as pd

    df = pd.read_csv(path, usecols=["period", *POSITIONS])
    if df.empty:
        raise ValueError(f"processed 数据为空: {path}")
    df["period"] = pd.to_numeric(df["period"], errors="coerce")
    df = df.dropna(subset=["period"]).astype(
        {"period": "int64", **{p: "int64" for p in POSITIONS}}
    )
    df = df.drop_duplicates(subset=["period"], keep="last").sort_values("period")
    return df["period"].to_numpy(), df[POSITIONS].to_numpy()


def frequency_baseline(
    archive_periods: list[int],
    history_periods: np.ndarray,
    history_digits: np.ndarray,
) -> np.ndarray:
    """严格扩展窗口频率基线：每期只用 ``period < target`` 的历史。"""
    counts = np.ones((len(POSITIONS), 10), dtype=np.float64)  # Dirichlet(1)
    out = np.empty((len(archive_periods), len(POSITIONS), 10), dtype=np.float64)
    ptr = 0
    for i, target in enumerate(archive_periods):
        while ptr < len(history_periods) and int(history_periods[ptr]) < int(target):
            for j in range(len(POSITIONS)):
                counts[j, int(history_digits[ptr, j])] += 1.0
            ptr += 1
        probs = counts / counts.sum(axis=1, keepdims=True)
        out[i] = probs
    return out


def recency_frequency_baseline(
    archive_periods: list[int],
    history_periods: np.ndarray,
    history_digits: np.ndarray,
    half_life: float = 500.0,
    max_window: int = 2000,
    prior: float = 1.0,
) -> np.ndarray:
    """近因加权频率基线：只用 ``period < target`` 的历史，按半衰期指数衰减。

    Args:
        archive_periods: 目标期列表。
        history_periods: 历史期号（升序）。
        history_digits: 历史数字，形状 ``(n, 5)``。
        half_life: 半衰期（期数）；越大越接近全历史频率。
        max_window: 最多回看多少期，控制计算量。
        prior: Dirichlet 先验强度（每类）。

    Returns:
        概率矩阵，形状 ``(len(archive_periods), 5, 10)``。
    """
    if half_life <= 0:
        raise ValueError(f"half_life 必须为正，实际={half_life}")
    if max_window <= 0:
        raise ValueError(f"max_window 必须为正，实际={max_window}")
    hp = np.asarray(history_periods, dtype=np.int64)
    hd = np.asarray(history_digits, dtype=np.int64)
    out = np.empty((len(archive_periods), len(POSITIONS), 10), dtype=np.float64)
    decay = np.log(0.5) / float(half_life)
    for i, target in enumerate(archive_periods):
        lo = int(target) - int(max_window)
        mask = (hp < int(target)) & (hp >= lo)
        if not np.any(mask):
            out[i] = 1.0 / 10.0
            continue
        ages = int(target) - hp[mask]
        weights = np.exp(decay * ages.astype(np.float64))
        digits = hd[mask]
        counts = np.full((len(POSITIONS), 10), float(prior), dtype=np.float64)
        for j in range(len(POSITIONS)):
            np.add.at(counts[j], digits[:, j], weights)
        out[i] = counts / counts.sum(axis=1, keepdims=True)
    return out


def metrics(P: np.ndarray, Y: np.ndarray, k: int = 8) -> dict[str, Any]:
    """统一指标：log loss/Brier/ECE + Top-8/排除集。"""
    strict = summarize(P, Y)
    exclusion = summarize_exclusion(P, Y, k=k)
    return {
        "n_observations": int(strict["n_observations"]),
        "log_loss": float(strict["mean_log_score"]),
        "brier": float(strict["mean_brier"]),
        "ece": float(strict["ece"]),
        "top8": float(exclusion["topk_hit_rate"]),
        "top3": float(exclusion["top3_rate"]),
        "top1": float(exclusion["top1_rate"]),
        "chi2_p": float(strict["p_value"]),
        "exclusion": exclusion,
    }


def paired_bootstrap(
    P_a: np.ndarray,
    P_b: np.ndarray,
    Y: np.ndarray,
    n_boot: int = 2000,
    seed: int = 20261113,
) -> dict[str, Any]:
    """配对 log loss 差值（A - B）的 bootstrap 95% CI。"""
    a = log_score(P_a, Y).reshape(-1)
    b = log_score(P_b, Y).reshape(-1)
    diff = a - b
    if diff.size == 0:
        return {
            "mean_diff": float("nan"),
            "ci95_low": float("nan"),
            "ci95_high": float("nan"),
            "n": 0,
            "n_boot": n_boot,
        }
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, diff.size, size=(int(n_boot), diff.size))
    means = diff[idx].mean(axis=1)
    return {
        "mean_diff": float(diff.mean()),
        "ci95_low": float(np.percentile(means, 2.5)),
        "ci95_high": float(np.percentile(means, 97.5)),
        "n": int(diff.size),
        "n_boot": int(n_boot),
    }
