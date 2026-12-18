"""E. 校准漂移熔断（安全网）。

监控两类退化信号，任一越界即置 halt=True，阻断当日预测邮件发送(防基于退化模型的动作):
1. 经验覆盖漂移: 近期已对账 Top-8 命中率 < 健康参考覆盖 - 容差
   (参考默认 0.80=i.i.d. 基线；若保形开启且目标更高，仍以 0.80 为保守下界)。
2. 概率校准误差(ECE): 若归档含 fused_probs，计算期望校准误差，超阈值即熔断。

评估入口 evaluate() 在每日对账后调用(防御式)，结果持久化到 logs/calibration_drift_state.json；
is_halt_active() 供 task_send_report 在发信前查询。
"""

from __future__ import annotations

import json
import logging
from pathlib import Path

import numpy as np

from src.core.utils.time_utils import now_utc8

logger = logging.getLogger("PL5.src.core.monitor.calibration_drift_guard")

ROOT = Path(__file__).resolve().parent.parent.parent.parent
STATE_PATH = ROOT / "logs" / "calibration_drift_state.json"
POSITIONS = ["wan", "qian", "bai", "shi", "ge"]


def _ece(probs_list: list[np.ndarray], labels: list[int], n_bins: int = 10) -> float:
    """期望校准误差: 按预测置信度分箱，比较准确率与平均置信度。"""
    all_p = np.vstack(probs_list)
    all_l = np.asarray(labels, dtype=int)
    conf = all_p.max(axis=1)
    correct = (all_p.argmax(axis=1) == all_l).astype(float)
    bins = np.linspace(0, 1, n_bins + 1)
    ece = 0.0
    tot = len(all_l)
    for i in range(n_bins):
        lo, hi = bins[i], bins[i + 1]
        mask = (conf > lo) & (conf <= hi) if i < n_bins - 1 else (conf > lo) & (conf <= hi + 1e-9)
        if mask.sum() == 0:
            continue
        acc = correct[mask].mean()
        conf_mean = conf[mask].mean()
        ece += (mask.sum() / tot) * abs(acc - conf_mean)
    return float(ece)


def _brier_score(probs_list: list[np.ndarray], labels: list[int]) -> float:
    """Brier Score: 预测概率分布与 one-hot 真实标签的均方误差(越小越准)。"""
    all_p = np.vstack(probs_list)
    all_l = np.asarray(labels, dtype=int)
    one_hot = np.zeros_like(all_p)
    one_hot[np.arange(len(all_l)), all_l] = 1.0
    return float(np.mean(np.sum((all_p - one_hot) ** 2, axis=1)))


def _log_loss(probs_list: list[np.ndarray], labels: list[int], eps: float = 1e-12) -> float:
    """LogLoss: 真实标签对应预测概率的负对数平均(越小越准，惩罚过度自信错误)。"""
    all_p = np.vstack(probs_list)
    all_l = np.asarray(labels, dtype=int)
    p_true = np.clip(all_p[np.arange(len(all_l)), all_l], eps, 1.0)
    return float(-np.mean(np.log(p_true)))


METRIC_HISTORY_PATH = ROOT / "logs" / "metric_history.jsonl"


def _append_metric_history(row: dict) -> None:
    """将一轮评估的 Brier/LogLoss/ECE/覆盖 追加写入 logs/metric_history.jsonl 持续追踪。

    纯观测、非阻断：写入失败仅告警，不影响主流程。
    """
    try:
        METRIC_HISTORY_PATH.parent.mkdir(parents=True, exist_ok=True)
        with METRIC_HISTORY_PATH.open("a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
        logger.warning(f"[drift_guard] 指标历史写入失败(非阻断): {e}")


def evaluate(
    archive_json: Path,
    window: int = 60,
    expected_coverage: float = 0.80,
    coverage_tolerance: float = 0.10,
    ece_threshold: float = 0.15,
    min_periods: int = 15,
    ece_min_samples: int = 15,
    conformal_state: dict | None = None,
    warn_ece: float | None = None,
    warn_coverage_floor: float | None = None,
    eprocess_state_path: Path | None = None,
) -> dict:
    """评估校准健康度，写 halt 状态。返回状态字典。

    【第八轮 2026-12-03 门控审计·影子预警带】
    warn_ece / warn_coverage_floor 是**非阻断**预警阈值：越过只置 state["warning"]=True
    并记录 reasons，不置 halt、不阻断邮件。用于在真正熔断前积累退化证据（下一轮据此
    决定是否收紧 halt 阈值或新增降级邮件）。二者默认 None=关闭，由配置开启。
    """
    try:
        arch = json.loads(archive_json.read_text(encoding="utf-8")) if archive_json.exists() else {}
    except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
        return {"ok": False, "reason": str(e), "halt": False}

    # 【对账有效性过滤 2026-11-07】剔除回溯补录期（predicted_at 晚于开奖），
    # 否则漂移熔断会把被补录抬高的覆盖当成"健康"。无标记默认有效。
    recs = [
        r
        for r in arch.values()
        if r.get("reconciled")
        and r.get("actual")
        and r.get("hits")
        and r.get("reconciliation", {}).get("valid", True) is not False
    ]
    recs.sort(key=lambda r: r.get("period", 0))
    recs = recs[-window:]
    n = len(recs)

    reasons: list[str] = []
    warnings: list[str] = []
    halt = False

    # 1. 经验覆盖(各位置 Top8 命中率，池化)
    if n >= min_periods:
        hits_total = 0
        hits_ok = 0
        for r in recs:
            for pos in POSITIONS:
                h = (r.get("hits", {}) or {}).get(pos)
                if h and "top8" in h:
                    hits_total += 1
                    hits_ok += h["top8"]
        emp_cov = (hits_ok / hits_total) if hits_total else None
        if emp_cov is not None and emp_cov < expected_coverage - coverage_tolerance:
            halt = True
            reasons.append(
                f"经验Top8覆盖 {emp_cov:.3f} < 参考 {expected_coverage:.2f} - 容差 {coverage_tolerance:.2f}"
            )
        elif (
            emp_cov is not None
            and warn_coverage_floor is not None
            and emp_cov < warn_coverage_floor
        ):
            # 影子预警带：覆盖低于预警线但未到熔断线 → 仅告警不阻断
            warnings.append(
                f"经验Top8覆盖 {emp_cov:.3f} 低于预警带 {warn_coverage_floor:.2f}（尚未熔断）"
            )
    else:
        emp_cov = None

    # 2. ECE（需 fused_probs）
    ece_val = None
    if n >= min_periods:
        probs_list, labels = [], []
        for r in recs:
            for pos in POSITIONS:
                fp = (r.get("predictions", {}).get(pos, {}) or {}).get("fused_probs")
                av = (r.get("actual", {}) or {}).get(pos)
                if isinstance(fp, list) and len(fp) == 10 and isinstance(av, int):
                    probs_list.append(np.asarray(fp, dtype=float))
                    labels.append(av)
        # 仅统计非空 fused_probs 的(期×位置)样本；历史期写入空列表不计入，
        # 故门槛按近期稳定产出（每期5个满维）设为 ece_min_samples=15。
        if len(labels) >= ece_min_samples:
            ece_val = _ece(probs_list, labels)
            if ece_val > ece_threshold:
                halt = True
                reasons.append(f"ECE {ece_val:.3f} > 阈值 {ece_threshold:.2f}")
            elif warn_ece is not None and ece_val > warn_ece:
                # 影子预警带：ECE 高于预警线但未到熔断线 → 仅告警不阻断
                warnings.append(f"ECE {ece_val:.3f} 超过预警带 {warn_ece:.2f}（尚未熔断）")

    # 3. 保形经验覆盖(若保形已启用且有状态)
    conf_cov = None
    if isinstance(conformal_state, dict):
        pos_states = conformal_state.get("positions", {})
        if pos_states:
            covs = [
                ps["empirical_coverage"] for ps in pos_states.values() if "empirical_coverage" in ps
            ]
            if covs:
                conf_cov = float(np.mean(covs))
                tgt = conformal_state.get("target_coverage", expected_coverage)
                if conf_cov < tgt - coverage_tolerance:
                    halt = True
                    reasons.append(
                        f"保形经验覆盖 {conf_cov:.3f} < 目标 {tgt:.2f} - 容差 {coverage_tolerance:.2f}"
                    )

    # 4. Brier Score / LogLoss（评估体系持续追踪，纯观测）
    #    复用第2步已收集的 (probs_list, labels)；样本不足时记 None 不写历史数值行。
    brier_val = None
    logloss_val = None
    if len(labels) >= ece_min_samples:
        try:
            brier_val = _brier_score(probs_list, labels)
        except Exception as _be:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[drift_guard] Brier 计算失败(非阻断): {_be}")
        try:
            logloss_val = _log_loss(probs_list, labels)
        except Exception as _le:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[drift_guard] LogLoss 计算失败(非阻断): {_le}")

    # 5. 顺序校准 e-process（SAVCE，2026-12-18 新增；**纯观测，不参与 halt**）
    #    固定阈值在「每日重复看同一窗口」下没有误报保证；e-process 提供 Ville 保证的
    #    任意时点告警水平（α=0.05 ⇒ 阈值 20）。仅在调用方显式给出状态路径时运行，
    #    避免单元测试/只读调用产生隐式落盘。
    eproc_state = None
    if eprocess_state_path is not None:
        try:
            from src.core.monitoring.calibration_eprocess import update_from_archive

            eproc_state = update_from_archive(archive_json, Path(eprocess_state_path))
            if eproc_state.get("rejected_once"):
                logger.warning(
                    "[drift_guard] 顺序校准 e-process 曾越过阈值: "
                    f"log10e={eproc_state.get('log10_e')} steps={eproc_state.get('steps')} "
                    f"(仅观测，不阻断发信)"
                )
        except Exception as _ee:  # 边界统一捕获异常并记录（含异常对象）
            logger.warning(f"[drift_guard] 校准 e-process 更新失败(非阻断): {_ee}")
            eproc_state = {"error": str(_ee)}

    state = {
        "evaluated_at": now_utc8().isoformat(timespec="seconds"),
        "halt": halt,
        "n_records": n,
        "empirical_coverage": round(emp_cov, 4) if emp_cov is not None else None,
        "ece": round(ece_val, 4) if ece_val is not None else None,
        "brier": round(brier_val, 4) if brier_val is not None else None,
        "logloss": round(logloss_val, 4) if logloss_val is not None else None,
        "conformal_empirical_coverage": round(conf_cov, 4) if conf_cov is not None else None,
        "eprocess": eproc_state,
        "expected_coverage": expected_coverage,
        "reasons": reasons,
        "warning": bool(warnings),
        "warnings": warnings,
        "window": window,
    }
    try:
        STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
        STATE_PATH.write_text(json.dumps(state, indent=2, ensure_ascii=False), encoding="utf-8")
    except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
        logger.warning(f"[drift_guard] 持久化失败: {e}")

    # 【P2-9 2026-12-03 活证据可观测性】每轮评估都写一行历史（含 halt/warning 决策），
    # 便于上线后回溯统计实际触发频次。ECE/Brier/LogLoss 在样本不足时为 None，
    # 但决策仍须留痕——覆盖类熔断在早期窗口可能无 fused_probs（ece=None），
    # 若仅样本充足才写行，这类熔断会从历史中消失，无法判断"没触发"是真健康还是链路断。
    _append_metric_history(
        {
            "evaluated_at": state["evaluated_at"],
            "n_samples": len(labels),
            "empirical_coverage": state["empirical_coverage"],
            "ece": state["ece"],
            "brier": state["brier"],
            "logloss": state["logloss"],
            "conformal_empirical_coverage": state["conformal_empirical_coverage"],
            "eprocess_log10e": (eproc_state or {}).get("log10_e"),
            "eprocess_rejected": bool((eproc_state or {}).get("rejected_once", False)),
            "halt": state["halt"],
            "warning": state["warning"],
            "reasons": state["reasons"],
            "warnings": state["warnings"],
        }
    )
    if halt:
        logger.warning(f"[drift_guard] 熔断触发: {reasons}")
    return state


def is_halt_active() -> bool:
    try:
        if STATE_PATH.exists():
            d = json.loads(STATE_PATH.read_text(encoding="utf-8"))
            return bool(d.get("halt", False))
    except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
        logger.warning(f"[calibration_drift_guard.py:L218] 静默异常已留痕: {e!r}")
    return False


def get_state() -> dict:
    try:
        if STATE_PATH.exists():
            return json.loads(STATE_PATH.read_text(encoding="utf-8"))
    except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
        logger.warning(f"[calibration_drift_guard.py:L227] 静默异常已留痕: {e!r}")
    return {}


def clear_halt() -> None:
    try:
        if STATE_PATH.exists():
            d = json.loads(STATE_PATH.read_text(encoding="utf-8"))
            d["halt"] = False
            d["cleared_at"] = now_utc8().isoformat(timespec="seconds")
            STATE_PATH.write_text(json.dumps(d, indent=2, ensure_ascii=False), encoding="utf-8")
    except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
        logger.warning(f"[calibration_drift_guard.py:L239] 静默异常已留痕: {e!r}")
