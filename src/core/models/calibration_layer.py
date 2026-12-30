"""校准层（P1）：均匀收缩 + 逐位置温度 + 无技能回退 + 在线慢更新。

背景（2026-12-28 观测审计 / 深度学习能力加强设计 §3 P1）
----------------------------------------------------------
现有生产模型在 96 期完整分布上 NLL=2.3224，**差于均匀** 2.3026；Top-1 先验
塌缩（ge 数字 2 占 22%，实际 9.4%），Top-8 0.7829 低于基线 0.80。结论是
「无技能 + 过度自信」，此时最确定的改进不是加深模型，而是把预测向均匀收缩。

本模块只做三件事，且都可独立开关/回滚：

1. **拟合**：从归档（唯一预测事实源）取 ``fused_probs`` 与实际开奖，按位置
   拟合均匀收缩 λ 与温度 T，并计算相对均匀的 NLL 增益；
2. **门控**：NLL 未显著优于均匀（ΔNLL ≥ -0.005）⇒ 登记 ``NO_SKILL``，
   生产输出强制 λ ∈ [0.5, 0.95]（校准后的收缩分布，而非伪信号）；
   λ 上限 0.95 保留少量模型偏离用于排序，避免拟合 λ=1.0 时精确均匀、
   argsort 并列按数字升序产出 01234567（2026350 缺陷）。
3. **应用/在线**：推理时把 ``fused_probs`` 变换后重算 ``probabilities`` 与
   ``top_k``；在线按指数遗忘慢更新 λ/T，并限制单期步长。

参数持久化到 ``models/calibration/active.json``（覆盖前 ``.ocbak`` 备份），
供训练/预测/报告共用；无 active 参数时推理零改动（fail-open）。
"""
from __future__ import annotations

import json
import math
import os
from pathlib import Path
from typing import Any, Mapping, Sequence

import numpy as np

from src.core.config import MODELS_DIR
from src.core.models.probability_calibration import (
    apply_shrinkage_per_position,
    apply_temperature_per_position,
    fit_shrinkage_per_position,
    fit_temperature_per_position,
)
from src.core.utils.logger import get_logger
from src.core.utils.time_utils import now_utc8

logger = get_logger(__name__)

POSITIONS: tuple[str, ...] = ("wan", "qian", "bai", "shi", "ge")
N_DIGITS = 10
DEFAULT_LAMBDA_FLOOR_NO_SKILL = 0.5
# 【2026350】拟合 λ=1.0 ⇒ 精确均匀 ⇒ argsort 并列按数字升序 ⇒ 假排序 01234567。
# 无技能期把**生产生效** λ 上限压到 0.95，保留少量模型偏离用于排序；
# 拟合 λ 与融合/特征逻辑不变（仅生效值封顶）。
DEFAULT_LAMBDA_CAP_NO_SKILL = 0.95
NO_SKILL_LABEL = "无信号、排序仅供参考"
DEFAULT_DELTA_NLL_EDGE = -0.005  # 相对均匀 NLL 至少改善 0.005 才算有技能
DEFAULT_TOP8_BASELINE = 0.80
CONFIG_FILENAME = "calibration_config.json"
ACTIVE_RELPATH = Path("calibration") / "active.json"
NO_SKILL_RELPATH = Path("calibration") / "no_skill_registry.json"

SKILL_EDGE = "EDGE"
SKILL_NO_SKILL = "NO_SKILL"
SKILL_INSUFFICIENT = "INSUFFICIENT_DATA"


# ---------------------------------------------------------------- 配置/路径


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[3]


def load_config(path: Path | str | None = None) -> dict[str, Any]:
    """读取校准配置（缺失/损坏一律返回安全默认：启用但无参数时不改变预测）。"""
    default = {
        "enabled": True,
        "min_periods": 60,
        "lambda_grid_step": 0.05,
        "lambda_floor_no_skill": DEFAULT_LAMBDA_FLOOR_NO_SKILL,
        "lambda_cap_no_skill": DEFAULT_LAMBDA_CAP_NO_SKILL,
        "delta_nll_edge_threshold": DEFAULT_DELTA_NLL_EDGE,
        "top8_baseline": DEFAULT_TOP8_BASELINE,
        "temperature_bounds": [0.2, 5.0],
        "online": {"enabled": True, "half_life": 150, "max_step": 0.1},
        "apply_in_production": True,
    }
    p = Path(path) if path else _repo_root() / "config" / CONFIG_FILENAME
    if not p.exists():
        return default
    try:
        data = json.loads(p.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, UnicodeDecodeError) as e:
        logger.warning("[校准层] 配置读取失败，使用默认: %s", e)
        return default
    if isinstance(data, dict):
        default.update(data)
    return default


def active_path(models_dir: Path | str | None = None) -> Path:
    return Path(models_dir or MODELS_DIR) / ACTIVE_RELPATH


# ---------------------------------------------------------------- 数据装配


def pairs_from_archive(archive: Mapping[str, Any]) -> tuple[np.ndarray, np.ndarray, list[str]]:
    """归档 → ``(proba (N,5,10), y (N,5), periods)``（只取 5 位置完整且有实际值）。"""
    probas: list[list[list[float]]] = []
    ys: list[list[int]] = []
    periods: list[str] = []
    for period, rec in sorted(
        archive.items(), key=lambda kv: int(kv[0]) if str(kv[0]).isdigit() else -1
    ):
        if not isinstance(rec, Mapping):
            continue
        actual = rec.get("actual") or {}
        preds = rec.get("predictions") or {}
        if len(actual) != 5:
            continue
        row_p: list[list[float]] = []
        row_y: list[int] = []
        ok = True
        for pos in POSITIONS:
            fused = (preds.get(pos) or {}).get("fused_probs")
            if not isinstance(fused, (list, tuple)) or len(fused) != N_DIGITS:
                ok = False
                break
            row_p.append([float(v) for v in fused])
            try:
                row_y.append(int(actual[pos]))
            except (KeyError, TypeError, ValueError):
                ok = False
                break
        if not ok:
            continue
        probas.append(row_p)
        ys.append(row_y)
        periods.append(str(period))
    if not probas:
        return np.zeros((0, 5, N_DIGITS)), np.zeros((0, 5), dtype=int), []
    return np.asarray(probas, dtype=float), np.asarray(ys, dtype=int), periods


def _nll(proba: np.ndarray, y: np.ndarray) -> float:
    flat_p = proba.reshape(-1, N_DIGITS)
    flat_y = y.reshape(-1)
    if flat_y.size == 0:
        return float("nan")
    p_true = flat_p[np.arange(flat_y.size), flat_y]
    return float(-np.mean(np.log(np.clip(p_true, 1e-15, None))))


def _top8_coverage(proba: np.ndarray, y: np.ndarray) -> float:
    hits = 0
    total = 0
    for i in range(proba.shape[0]):
        for j in range(proba.shape[1]):
            top8 = set(np.argsort(-proba[i, j])[:8].tolist())
            hits += int(int(y[i, j]) in top8)
            total += 1
    return hits / total if total else float("nan")


# ---------------------------------------------------------------- 拟合与门控


def _fit_vector_scaling_position(
    proba_pos: np.ndarray, y_pos: np.ndarray, *, l2: float = 1e-3, max_iter: int = 200
) -> dict[str, Any]:
    """逐位置向量缩放：``softmax(W*logit + b)``，W 向 1、b 向 0 做 L2 收缩。"""
    from scipy.optimize import minimize

    P = np.clip(proba_pos, 1e-12, 1.0)
    logits = np.log(P)
    n = len(y_pos)
    if n == 0:
        return {"w": [1.0] * N_DIGITS, "b": [0.0] * N_DIGITS, "nll": float("nan")}

    def unpack(theta):
        return theta[:N_DIGITS], theta[N_DIGITS:]

    def nll_of(theta) -> float:
        w, b = unpack(theta)
        z = logits * w[None, :] + b[None, :]
        z = z - z.max(axis=1, keepdims=True)
        e = np.exp(z)
        p = e / e.sum(axis=1, keepdims=True)
        p_true = np.clip(p[np.arange(n), y_pos], 1e-15, None)
        reg = l2 * (float(np.sum((w - 1.0) ** 2) + np.sum(b ** 2)))
        return float(-np.mean(np.log(p_true))) + reg

    theta0 = np.concatenate([np.ones(N_DIGITS), np.zeros(N_DIGITS)])
    try:
        res = minimize(nll_of, theta0, method="L-BFGS-B", options={"maxiter": max_iter})
        theta = res.x if res.success else theta0
    except (ValueError, RuntimeError):
        theta = theta0
    w, b = unpack(theta)
    return {
        "w": [round(float(v), 6) for v in w],
        "b": [round(float(v), 6) for v in b],
        "nll": round(float(nll_of(theta)), 6),
    }


def fit_vector_scaling(
    proba: np.ndarray, y: np.ndarray, *, min_obs: int = 1000, l2: float = 1e-3
) -> dict[str, Any] | None:
    """逐位置向量缩放（样本不足 <``min_obs`` 时返回 None，只用温度）。"""
    if proba.ndim != 3 or y.ndim != 2 or y.shape[0] < int(min_obs):
        return None
    out = [
        _fit_vector_scaling_position(proba[:, i, :], y[:, i], l2=l2)
        for i in range(proba.shape[1])
    ]
    return {"min_obs": int(min_obs), "positions": out}


def apply_vector_scaling(probs: np.ndarray, vs: Mapping[str, Any]) -> np.ndarray:
    """施加向量缩放（行归一化 softmax）；支持 ``(n,5,10)`` 与单样本 ``(5,10)``。"""
    P = np.clip(np.asarray(probs, dtype=float), 1e-12, 1.0)
    single = P.ndim == 2
    P3 = P[None, ...] if single else P
    logits = np.log(P3)
    out = np.zeros_like(logits)
    positions = vs.get("positions") or []
    for i in range(logits.shape[1]):
        spec = positions[i] if i < len(positions) else {
            "w": [1.0] * N_DIGITS, "b": [0.0] * N_DIGITS
        }
        w = np.asarray(spec.get("w") or [1.0] * N_DIGITS, dtype=float)
        b = np.asarray(spec.get("b") or [0.0] * N_DIGITS, dtype=float)
        z = logits[:, i, :] * w + b
        z = z - z.max(axis=-1, keepdims=True)
        e = np.exp(z)
        out[:, i, :] = e / e.sum(axis=-1, keepdims=True)
    return out[0] if single else out


def conformal_report(
    proba: np.ndarray, y: np.ndarray, *, levels: Sequence[float] = (0.85, 0.90)
) -> dict[str, Any]:
    """保形集合覆盖率报告（逐位置、目标覆盖水平；样本内经验覆盖）。"""
    report: dict[str, Any] = {}
    if proba.ndim != 3:
        return report
    for level in levels:
        sizes: list[int] = []
        hits = 0
        total = 0
        for i in range(proba.shape[0]):
            for j in range(proba.shape[1]):
                p = proba[i, j]
                order = np.argsort(-p)
                cum = np.cumsum(p[order])
                k = int(np.searchsorted(cum, level) + 1)
                k = min(max(k, 1), N_DIGITS)
                chosen = set(order[:k].tolist())
                hits += int(int(y[i, j]) in chosen)
                sizes.append(k)
                total += 1
        report[f"{level:.2f}"] = {
            "empirical_coverage": round(hits / total, 6) if total else None,
            "mean_set_size": round(float(np.mean(sizes)), 4) if sizes else None,
            "n_observations": total,
            "kind": "in_sample_adaptive_set",
        }
    return report


def fit_calibration(
    proba: np.ndarray,
    y: np.ndarray,
    *,
    config: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """拟合逐位置 λ/T 并给出门控判定（纯函数，不写盘）。"""
    cfg = dict(config or load_config())
    n = int(proba.shape[0]) if proba.ndim == 3 else 0
    if n == 0:
        return {
            "schema": "pl5.calibration/1.0",
            "skill": SKILL_INSUFFICIENT,
            "n_observations": 0,
            "reason": "无可对齐样本（需 5 位置 fused_probs + actual）",
        }
    step = float(cfg.get("lambda_grid_step", 0.05))
    grid = np.round(np.arange(0.0, 1.0 + 1e-9, step), 4)
    shrink = fit_shrinkage_per_position(proba, y, grid=grid)
    temps = fit_temperature_per_position(
        proba, y, bounds=tuple(cfg.get("temperature_bounds", [0.2, 5.0]))
    )
    lams = [float(s["lam"]) for s in shrink]
    ts = [float(t["temperature"]) for t in temps]

    calibrated = apply_temperature_per_position(
        apply_shrinkage_per_position(proba, lams), ts
    )
    # 向量缩放仅在大样本（≥1000 观测）时启用，否则只用温度（设计 §3 P1-3）
    vector_scaling = fit_vector_scaling(proba, y, min_obs=1000)
    if vector_scaling:
        calibrated = apply_vector_scaling(calibrated, vector_scaling)
    levels = tuple(cfg.get("conformal", {}).get("levels", [0.85, 0.90]))
    conformal = conformal_report(calibrated, y, levels=levels)
    uniform = np.full_like(proba, 1.0 / N_DIGITS)
    nll_model = _nll(proba, y)
    nll_cal = _nll(calibrated, y)
    nll_uniform = _nll(uniform, y)
    delta_vs_uniform = nll_cal - nll_uniform
    top8_model = _top8_coverage(proba, y)
    top8_cal = _top8_coverage(calibrated, y)

    threshold = float(cfg.get("delta_nll_edge_threshold", DEFAULT_DELTA_NLL_EDGE))
    min_periods = int(cfg.get("min_periods", 60))
    if n < min_periods:
        skill = SKILL_INSUFFICIENT
    elif delta_vs_uniform < threshold:
        skill = SKILL_EDGE
    else:
        skill = SKILL_NO_SKILL

    floor = float(cfg.get("lambda_floor_no_skill", DEFAULT_LAMBDA_FLOOR_NO_SKILL))
    cap = float(cfg.get("lambda_cap_no_skill", DEFAULT_LAMBDA_CAP_NO_SKILL))
    no_skill = skill == SKILL_NO_SKILL
    effective_lams = list(lams)
    if no_skill:
        # 【2026350】无技能期生效 λ 封顶 0.95：λ_fit=1.0 时不再输出精确均匀
        # （精确均匀的 argsort 会退化为数字升序 01234567，被误读为模型偏好）。
        effective_lams = [min(max(float(v), floor), cap) for v in lams]
    elif skill != SKILL_EDGE:
        effective_lams = [max(float(v), floor) for v in lams]

    return {
        "schema": "pl5.calibration/1.0",
        "generated_at": now_utc8().isoformat(),
        "method": "uniform_shrinkage+position_temperature",
        "n_observations": int(n),
        "positions": list(POSITIONS),
        "no_skill": no_skill,
        "lambda_fit": [round(v, 4) for v in lams],
        # ``lambda`` 为历史别名，与 ``lambda_effective`` 同值（生效分布口径）。
        "lambda": [round(v, 4) for v in effective_lams],
        "lambda_effective": [round(v, 4) for v in effective_lams],
        "temperature": [round(v, 4) for v in ts],
        "label": NO_SKILL_LABEL if no_skill else None,
        "vector_scaling": vector_scaling,
        "conformal": conformal,
        "skill": skill,
        "metrics": {
            "nll_model": round(nll_model, 6),
            "nll_uniform": round(nll_uniform, 6),
            "nll_calibrated": round(nll_cal, 6),
            "delta_nll_vs_uniform": round(delta_vs_uniform, 6),
            "top8_model": round(top8_model, 6),
            "top8_calibrated": round(top8_cal, 6),
            "top8_baseline": float(cfg.get("top8_baseline", DEFAULT_TOP8_BASELINE)),
        },
        "gate": {
            "threshold_delta_nll": threshold,
            "min_periods": min_periods,
            "verdict": skill,
            "note": (
                "NO_SKILL ⇒ 生产输出强制 λ ∈ [floor, cap]（cap=0.95 保留少量模型偏离"
                "用于排序，避免精确均匀退化为数字升序）；INSUFFICIENT_DATA ⇒ 只登记，不启用"
            ),
        },
        "online": dict(cfg.get("online") or {}),
        "apply_in_production": bool(cfg.get("apply_in_production", True)),
    }


def fit_from_archive(
    archive: Mapping[str, Any],
    *,
    config: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    proba, y, periods = pairs_from_archive(archive)
    payload = fit_calibration(proba, y, config=config)
    payload["period_range"] = [periods[0], periods[-1]] if periods else []
    return payload


# ---------------------------------------------------------------- 持久化


def _atomic_json(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, default=str),
        encoding="utf-8",
    )
    os.replace(str(tmp), str(path))


def save_active(
    payload: Mapping[str, Any],
    *,
    models_dir: Path | str | None = None,
    backup: bool = True,
) -> Path:
    """保存 active 参数（覆盖前 ``.ocbak``，D5 可回滚）。同时登记 NO_SKILL。"""
    target = active_path(models_dir)
    if backup and target.exists():
        bak = target.with_suffix(target.suffix + ".ocbak")
        bak.write_bytes(target.read_bytes())
    _atomic_json(target, payload)
    if payload.get("skill") == SKILL_NO_SKILL:
        registry = Path(models_dir or MODELS_DIR) / NO_SKILL_RELPATH
        _atomic_json(
            registry,
            {
                "schema": "pl5.no_skill_registry/1.0",
                "registered_at": now_utc8().isoformat(),
                "verdict": SKILL_NO_SKILL,
                "no_skill": True,
                "metrics": payload.get("metrics", {}),
                "lambda_fit": payload.get("lambda_fit"),
                "lambda_effective": payload.get("lambda_effective") or payload.get("lambda"),
                "position_lambda": payload.get("lambda"),
                "label": payload.get("label") or NO_SKILL_LABEL,
                "note": (
                    "walk-forward/OOS 未证明优于均匀；生产输出校准后的收缩分布，"
                    "λ_effective 上限 0.95（排序仅供参考）"
                ),
            },
        )
    return target


def load_active(models_dir: Path | str | None = None) -> dict[str, Any] | None:
    p = active_path(models_dir)
    if not p.exists():
        return None
    try:
        data = json.loads(p.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, UnicodeDecodeError):
        return None
    return data if isinstance(data, dict) else None


# ---------------------------------------------------------------- 推理应用


def effective_lambdas(
    params: Mapping[str, Any],
    *,
    lambda_cap: float | None = None,
) -> list[float]:
    """生产生效 λ（无技能期封顶 ``lambda_cap``）。纯函数，不改拟合值。"""
    raw = params.get("lambda_effective") or params.get("lambda") or [0.0] * 5
    lams = [float(v) if isinstance(v, (int, float)) else 0.0 for v in raw]
    if params.get("skill") == SKILL_NO_SKILL:
        cap = DEFAULT_LAMBDA_CAP_NO_SKILL if lambda_cap is None else float(lambda_cap)
        lams = [min(v, cap) for v in lams]
    return lams


def calibrate_probs(
    probs: Sequence[Sequence[float]] | np.ndarray,
    params: Mapping[str, Any],
    *,
    lambda_cap: float | None = None,
) -> list[list[float]]:
    """对 ``(5,10)`` 概率施加 active 参数的 λ 收缩 + 温度。"""
    P = np.asarray(probs, dtype=float)
    if P.shape != (5, N_DIGITS):
        raise ValueError(f"probs 形状必须为 (5,10)，实际 {P.shape}")
    sums = P.sum(axis=-1, keepdims=True)
    if np.any(~np.isfinite(sums)) or np.any(sums <= 0):
        raise ValueError("probs 含非法行和")
    P = P / sums
    lams = effective_lambdas(params, lambda_cap=lambda_cap)
    temps = params.get("temperature") or [1.0] * 5
    out = apply_temperature_per_position(
        apply_shrinkage_per_position(P[None, :, :], lams), temps
    )[0]
    vs = params.get("vector_scaling")
    if isinstance(vs, Mapping) and vs.get("positions"):
        out = apply_vector_scaling(out, vs)
    out = out / out.sum(axis=-1, keepdims=True)
    return [[float(v) for v in row] for row in out]


def apply_to_prediction(
    prediction: Mapping[str, Any],
    *,
    period: Any = None,
    models_dir: Path | str | None = None,
    config: Mapping[str, Any] | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """推理后应用校准层（fail-open：无参数/关闭/异常时原样返回）。

    Returns:
        ``(prediction, meta)``；meta 会以 ``calibration`` 键挂回每个位置。
    """
    cfg = dict(config or load_config())
    if not cfg.get("enabled", True) or not cfg.get("apply_in_production", True):
        return dict(prediction), {"applied": False, "reason": "disabled"}
    params = load_active(models_dir)
    if not params:
        return dict(prediction), {"applied": False, "reason": "no_active_params"}

    lambda_cap = cfg.get("lambda_cap_no_skill", DEFAULT_LAMBDA_CAP_NO_SKILL)
    lams_eff = effective_lambdas(params, lambda_cap=lambda_cap)
    lams_fit = [
        float(v) if isinstance(v, (int, float)) else None
        for v in (params.get("lambda_fit") or params.get("lambda") or [None] * 5)
    ]
    no_skill = bool(
        params.get("no_skill", params.get("skill") == SKILL_NO_SKILL)
    )
    label = params.get("label") or (NO_SKILL_LABEL if no_skill else None)

    try:
        probs = []
        for pos in POSITIONS:
            fused = (prediction.get(pos) or {}).get("fused_probs")
            if not isinstance(fused, (list, tuple)) or len(fused) != N_DIGITS:
                return dict(prediction), {"applied": False, "reason": "missing_fused_probs"}
            probs.append([float(v) for v in fused])
        calibrated = calibrate_probs(probs, params, lambda_cap=lambda_cap)
    except (ValueError, TypeError, KeyError) as e:
        logger.warning("[校准层] 应用失败(fail-open，保持原预测): %s", e)
        return dict(prediction), {"applied": False, "reason": f"error:{e}"}

    out = {k: dict(v) if isinstance(v, dict) else v for k, v in prediction.items()}
    changed = 0
    for pi, pos in enumerate(POSITIONS):
        if pos not in out or not isinstance(out[pos], dict):
            continue
        row = calibrated[pi]
        # 【2026350 一致性】top8 必须从**落盘值**（fused_probs 取整到 5 位）派生：
        # λ 封顶 0.95 后概率被压缩到 0.095~0.105 窄带，边界相邻差可小于 1e-5，
        # 取整会制造并列；若用未取整值选 top8，归档按落盘 fused 派生时会判失配
        # 并改写 top_k（原值仅留 top_k_delivered）⇒ 归档命中与客户实收不一致。
        row_r = [round(float(v), 5) for v in row]
        top8 = sorted(range(N_DIGITS), key=lambda i: (-row_r[i], i))[:8]
        before = list(out[pos].get("top_k") or [])
        out[pos]["fused_probs"] = row_r
        out[pos]["top_k"] = top8
        out[pos]["probabilities"] = [round(row_r[i], 4) for i in top8]
        if before != top8:
            changed += 1
        out[pos]["calibration"] = {
            "applied": True,
            "skill": params.get("skill"),
            "no_skill": no_skill,
            "lambda_fit": lams_fit[pi] if pi < len(lams_fit) else None,
            "lambda_effective": lams_eff[pi] if pi < len(lams_eff) else None,
            # 历史别名，保持既有消费方兼容
            "lambda": lams_eff[pi] if pi < len(lams_eff) else None,
            "temperature": (params.get("temperature") or [None] * 5)[pi],
            "label": label,
            "period": period,
        }
    meta = {
        "applied": True,
        "skill": params.get("skill"),
        "no_skill": no_skill,
        "lambda_fit": lams_fit,
        "lambda_effective": lams_eff,
        "label": label,
        "positions_changed": changed,
        "params_generated_at": params.get("generated_at"),
        "period": period,
    }
    logger.info(
        "[校准层] 已应用 period=%s skill=%s 变更位置=%d", period, meta["skill"], changed
    )
    return out, meta


# ---------------------------------------------------------------- 在线慢更新


def online_update(
    params: Mapping[str, Any],
    proba: np.ndarray,
    y: np.ndarray,
    *,
    config: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """指数遗忘的在线校准更新（限制单期步长，防单期噪声）。

    新观测的拟合 λ/T 以半衰期权重并入 active 参数；单次变化不超过 ``max_step``
    （λ 绝对步长 / T 相对步长）。样本不足时原样返回。
    """
    cfg = dict(config or load_config())
    online = cfg.get("online") or {}
    if not online.get("enabled", True):
        return dict(params)
    if proba.ndim != 3 or proba.shape[0] < int(cfg.get("min_periods", 60)):
        return dict(params)

    half_life = float(online.get("half_life", 150))
    max_step = float(online.get("max_step", 0.1))
    weight = 1.0 - math.exp(-proba.shape[0] * math.log(2) / max(half_life, 1.0))
    fresh = fit_calibration(proba, y, config=cfg)

    old_lam = list(params.get("lambda") or [0.0] * 5)
    new_lam = list(fresh.get("lambda") or old_lam)
    old_t = list(params.get("temperature") or [1.0] * 5)
    new_t = list(fresh.get("temperature") or old_t)

    upd_lam = []
    upd_t = []
    for a, b in zip(old_lam, new_lam):
        target = float(a) + weight * (float(b) - float(a))
        step = max(-max_step, min(max_step, target - float(a)))
        upd_lam.append(round(float(a) + step, 4))
    for a, b in zip(old_t, new_t):
        target = float(a) + weight * (float(b) - float(a))
        rel = max(-max_step, min(max_step, (target - float(a)) / max(float(a), 1e-6)))
        upd_t.append(round(float(a) * (1.0 + rel), 4))

    # 【2026350】无技能期生效 λ 同样封顶（旧 active 可能仍带历史 λ=1.0）。
    if fresh.get("skill") == SKILL_NO_SKILL:
        _cap = float(cfg.get("lambda_cap_no_skill", DEFAULT_LAMBDA_CAP_NO_SKILL))
        upd_lam = [min(float(v), _cap) for v in upd_lam]

    updated = dict(params)
    updated.update(
        {
            "lambda": upd_lam,
            "lambda_fit": fresh.get("lambda_fit"),
            "lambda_effective": upd_lam,
            "no_skill": fresh.get("skill") == SKILL_NO_SKILL,
            "label": (
                NO_SKILL_LABEL if fresh.get("skill") == SKILL_NO_SKILL else None
            ),
            "temperature": upd_t,
            # 指标/门控/保形报告以本次最新拟合为准，避免 active 元数据陈旧
            "metrics": fresh.get("metrics"),
            "skill": fresh.get("skill"),
            "conformal": fresh.get("conformal"),
            "n_observations": fresh.get("n_observations"),
            "period_range": fresh.get("period_range"),
            "gate": fresh.get("gate"),
            "generated_at": fresh.get("generated_at") or now_utc8().isoformat(),
            "online_updates": int(params.get("online_updates", 0)) + 1,
            "last_online_update": now_utc8().isoformat(),
            "last_online_n": int(proba.shape[0]),
        }
    )
    return updated


def fit_and_save_from_archive(
    archive: Mapping[str, Any],
    *,
    models_dir: Path | str | None = None,
    config: Mapping[str, Any] | None = None,
    online: bool = False,
) -> dict[str, Any]:
    """拟合 →（可选在线慢更新）→ 落盘 active。供脚本/训练任务调用。"""
    payload = fit_from_archive(archive, config=config)
    if payload.get("skill") == SKILL_INSUFFICIENT:
        logger.warning("[校准层] 样本不足，未写 active: %s", payload.get("reason"))
        return payload
    if online:
        prev = load_active(models_dir)
        if prev:
            proba, y, _ = pairs_from_archive(archive)
            payload = online_update(prev, proba, y, config=config)
    save_active(payload, models_dir=models_dir)
    return payload


__all__ = [
    "POSITIONS",
    "SKILL_EDGE",
    "SKILL_NO_SKILL",
    "SKILL_INSUFFICIENT",
    "load_config",
    "pairs_from_archive",
    "fit_calibration",
    "fit_from_archive",
    "fit_and_save_from_archive",
    "save_active",
    "load_active",
    "effective_lambdas",
    "calibrate_probs",
    "apply_to_prediction",
    "online_update",
]
