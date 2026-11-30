#!/usr/bin/env python3
"""
近期权重 A/B 对照门控脚本（2026-09-16 · Q-26 配套 · 补 ab_time_weight_experiment.json 写入方）

背景:
    enhanced_predictor._recency_ab_active() 只读 logs/ab_time_weight_experiment.json
    （status == "running" 才允许 treatment alpha=0.6 进入生产训练），此前该文件
    **无写入方**（A/B 只有读开关，实验永远无法注册/启动）。本脚本补齐生命周期
    写入侧，模式与 scripts/phase2_ab_gate.py 同构。

与 phase2 的关键差异:
    - treatment 不是按期号分流：_recency_ab_active 是训练层全局门——RUNNING 时
      全部训练用 alpha=0.6。因此对照是**时间分区**（start 前记录 = control 臂，
      start 后记录 = treatment 臂），评估即 30 天样本外前后对照。
    - register 默认落盘 status="planned"（**不激活** treatment）：生产训练行为
      逐位不变；须显式 `start` 才切 running（客户批准的 30 天样本外对照就绪后）。
    - 指标口径：每期 Top-8（5 位并集覆盖率）写入 logs/recency_ab_metrics.jsonl，
      variant 由记录时刻实验状态自动归臂（running=treatment，否则 control）。

护栏语义:
    - 本脚本只负责"实验生命周期 + 指标 + 晋级建议"，不直接改写生产 config。
    - promote 动作由人工/调度在确认后显式调用；晋级后把 time_weight_alpha
      固化为 treatment 值属于 config 变更，另行评审。
    - 【P-6 生命周期】TTL_DAYS=21 天超龄自动 paused，防"永久 running"。

用法:
    python scripts/recency_ab_gate.py register            # 注册实验（幂等，status=planned，不激活）
    python scripts/recency_ab_gate.py start               # 显式启动 treatment（30 天对照就绪后）
    python scripts/recency_ab_gate.py status              # 查看实验状态与累计指标
    python scripts/recency_ab_gate.py record <period> <top8_accuracy>   # 记录当期指标（自动归臂）
    python scripts/recency_ab_gate.py evaluate            # 持续跟踪评估（输出晋级建议）
    python scripts/recency_ab_gate.py promote             # 晋级建议确认（需 evaluate 通过）
    python scripts/recency_ab_gate.py pause               # 暂停实验（回退 control）
"""
from __future__ import annotations

import json
import logging
import random
import sys

# [P0-bootstrap 2026-10-04] O-32 批次在独立脚本新增 src 导入，须先引导项目根
# （`python <脚本>.py` 启动时 sys.path[0]=脚本目录，src 不可达 -> ModuleNotFoundError）
import sys as _p5_sys
from datetime import datetime
from pathlib import Path
from pathlib import Path as _p5_Path

_p5_root = _p5_Path(__file__).resolve().parents[1]  # F:\PL5
if str(_p5_root) not in _p5_sys.path:
    _p5_sys.path.insert(0, str(_p5_root))

from src.core.utils.logger import get_logger  # O-32 补全：统一 PL5 命名空间  # noqa: E402

logger = get_logger(__name__)

# 实验常量（与 enhanced_predictor._recency_ab_active / 消费端逐字段对齐）
EXP_ID = "time_weight_recency"
TREATMENT_ALPHA = 0.6
CONTROL_ALPHA_DEFAULT = 0.2
MIN_DAYS_PER_ARM = 30   # 每臂最小起始样本量（30 天样本外对照，客户口径）
RECENT_WINDOW = 10      # 近期趋势稳定判定窗口（最近 N 期）
MIN_LIFT_PP = 0.5       # 最小相对增益（百分点，Top-8 命中率）
PROMOTE_P = 0.05        # 置换检验显著性阈值
TTL_DAYS = 21           # 【P-6】实验最长连续运行天数，超龄自动 paused

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
METRIC_LOG = ROOT / "logs" / "recency_ab_metrics.jsonl"
EXP_STATE_FILE = ROOT / "logs" / "ab_time_weight_experiment.json"  # 与读开关同文件

_VALID_STATUSES = ("planned", "running", "paused", "completed")


def _read_state() -> dict:
    """读磁盘实验状态（跨进程一致）。未注册返回 {'status': 'not_registered'}。"""
    if not EXP_STATE_FILE.exists():
        return {"status": "not_registered"}
    try:
        return json.loads(EXP_STATE_FILE.read_text(encoding="utf-8"))
    except Exception as exc:
        logger.warning("[recency_ab_gate] 实验状态文件读取失败, 视为未注册(安全默认): %s", exc)
        return {"status": "not_registered"}


def _read_exp_status() -> str:
    return str(_read_state().get("status", "not_registered"))


def _write_state(status: str, *, preserve_started_at: bool = True) -> None:
    """原子落盘实验状态。schema 与 _recency_ab_active 消费端对齐（status 小写）。"""
    if status not in _VALID_STATUSES:
        raise ValueError("非法实验状态: %s" % status)
    old = _read_state() if EXP_STATE_FILE.exists() else {}
    started_at = old.get("started_at") if preserve_started_at else None
    if status == "running" and not started_at:
        started_at = datetime.now().isoformat(timespec="seconds")
    payload = {
        "experiment_id": EXP_ID,
        "status": status,  # 消费端判据：== "running"（小写，逐字对齐）
        "treatment_alpha": TREATMENT_ALPHA,
        "control_alpha": _read_control_alpha(),
        "registered_at": old.get("registered_at") or datetime.now().isoformat(timespec="seconds"),
        "started_at": started_at,
        "updated_at": datetime.now().isoformat(timespec="seconds"),
        "ttl_days": TTL_DAYS,
        "min_days_per_arm": MIN_DAYS_PER_ARM,
        "note": (
            "register 默认 planned 不激活 treatment；start 后训练层 alpha=0.6"
            "（_recency_ab_active 判 status=='running'）。"
        ),
    }
    from src.core.utils.atomic_io import atomic_write_json

    atomic_write_json(EXP_STATE_FILE, payload)


def _read_control_alpha() -> float:
    """从 model_config.yaml 读 control 口径 alpha（缺失用默认 0.2）。"""
    try:
        import yaml

        cfg = yaml.safe_load((ROOT / "config" / "model_config.yaml").read_text(encoding="utf-8"))
        return float(cfg.get("time_weight_alpha", CONTROL_ALPHA_DEFAULT))
    except Exception as exc:
        logger.warning("[recency_ab_gate] control alpha 读取失败用默认: %s", exc)
        return CONTROL_ALPHA_DEFAULT


def register() -> bool:
    """幂等注册实验（status=planned，不激活 treatment；running/paused 不覆写）。"""
    cur = _read_exp_status()
    if cur == "running":
        logger.info("[register] 实验已 running，不覆写: %s", EXP_ID)
        return True
    if cur in ("planned", "paused", "completed"):
        logger.info("[register] 实验已注册（status=%s），幂等跳过", cur)
        return True
    _write_state("planned", preserve_started_at=False)
    logger.info(
        "[register] 实验已注册（status=planned，treatment 未激活，生产训练逐位不变）: %s "
        "(control alpha=%.2f, treatment alpha=%.2f)", EXP_ID, _read_control_alpha(), TREATMENT_ALPHA,
    )
    return True


def start() -> bool:
    """显式启动 treatment（30 天对照就绪并评审后调用）。"""
    cur = _read_exp_status()
    if cur == "running":
        logger.info("[start] 实验已 running")
        return True
    if cur == "not_registered":
        logger.error("[start] 实验未注册，请先 register（禁止直接启动）")
        return False
    _write_state("running")
    logger.warning(
        "[start] 实验 %s 已启动 treatment（训练层 alpha=%.2f）——生产训练行为已变更，"
        "TTL %d 天后自动暂停，评估用 evaluate", EXP_ID, TREATMENT_ALPHA, TTL_DAYS,
    )
    return True


def pause() -> bool:
    """暂停实验（回退 control）：立即使 _recency_ab_active 返回 False。"""
    cur = _read_exp_status()
    if cur == "not_registered":
        logger.info("[pause] 实验本就未注册，无需暂停")
        return True
    _write_state("paused")
    logger.info("[pause] 实验 %s 已暂停 => 训练回退 control（配置 alpha）", EXP_ID)
    return True


def record(period: int, top8_accuracy: float) -> bool:
    """记录某期 Top-8 指标：running 时归 treatment 臂，否则归 control 臂。"""
    variant = "treatment" if _read_exp_status() == "running" else "control"
    METRIC_LOG.parent.mkdir(parents=True, exist_ok=True)
    row = {
        "period": int(period),
        "variant": variant,
        "top8_accuracy": round(float(top8_accuracy), 6),
        "ts": datetime.now().isoformat(timespec="seconds"),
    }
    with METRIC_LOG.open("a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")
    return True


def _load_metrics() -> list[dict]:
    if not METRIC_LOG.exists():
        return []
    out = []
    for line in METRIC_LOG.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            out.append(json.loads(line))
    return out


def status() -> dict:
    """实验状态 + 双臂累计指标摘要。"""
    metrics = _load_metrics()
    by_var: dict[str, list[float]] = {"control": [], "treatment": []}
    for m in metrics:
        if m.get("variant") in by_var:
            by_var[m["variant"]].append(float(m["top8_accuracy"]))
    return {
        "experiment_id": EXP_ID,
        "status": _read_exp_status(),
        "control_n": len(by_var["control"]),
        "treatment_n": len(by_var["treatment"]),
        "control_mean_top8": (
            round(sum(by_var["control"]) / len(by_var["control"]), 6) if by_var["control"] else None
        ),
        "treatment_mean_top8": (
            round(sum(by_var["treatment"]) / len(by_var["treatment"]), 6)
            if by_var["treatment"] else None
        ),
        "treatment_alpha": TREATMENT_ALPHA,
        "control_alpha": _read_control_alpha(),
        "ttl_days": TTL_DAYS,
    }


def _permutation_test(control: list[float], treatment: list[float], n_perm: int = 2000) -> float:
    """置换检验：treatment 均值 - control 均值 是否显著 > 0。返回经验 p 值。"""
    if not control or not treatment:
        return 1.0
    obs_diff = (sum(treatment) / len(treatment)) - (sum(control) / len(control))
    if obs_diff <= 0:
        return 1.0
    pooled = control + treatment
    n_t = len(treatment)
    count = 0
    rng = random.Random(20260916)
    for _ in range(n_perm):
        rng.shuffle(pooled)
        perm_t = pooled[:n_t]
        perm_c = pooled[n_t:]
        if (sum(perm_t) / len(perm_t)) - (sum(perm_c) / len(perm_c)) >= obs_diff:
            count += 1
    return count / n_perm


def _maybe_ttl_pause() -> dict | None:
    """【P-6】running 超过 TTL_DAYS 自动 paused（防永久 running）。超龄返回事件 dict。"""
    st = _read_state()
    if st.get("status") != "running":
        return None
    started = st.get("started_at")
    if not started:
        return None
    try:
        age_days = (datetime.now() - datetime.fromisoformat(str(started))).total_seconds() / 86400.0
    except Exception as exc:
        logger.warning("[evaluate] 实验年龄计算失败(按未超龄处理): %s", exc)
        return None
    if age_days > TTL_DAYS:
        try:
            _write_state("paused")
            logger.warning(
                "[evaluate] 实验 %s 已运行 %.1f 天 > TTL %d 天，自动暂停；如需继续请人工重新 start",
                EXP_ID, age_days, TTL_DAYS,
            )
        except Exception as exc:
            logger.warning("[evaluate] TTL 自动暂停写状态失败(忽略): %s", exc)
        return {"verdict": "auto_paused_ttl", "promote": False,
                "age_days": round(age_days, 2), "ttl_days": TTL_DAYS,
                "reason": "auto_paused: TTL exceeded"}
    return None


def evaluate() -> dict:
    """持续跟踪评估：双臂各 >= MIN_DAYS_PER_ARM 后做增益 + 置换 + 近期趋势三重判定。"""
    ttl_event = _maybe_ttl_pause()
    if ttl_event:
        return ttl_event
    if _read_exp_status() != "running":
        return {"verdict": "experiment_not_running", "promote": False,
                "reason": "实验未注册或未启动（treatment 未激活，无样本外对照）"}
    metrics = _load_metrics()
    by_var: dict[str, list[float]] = {"control": [], "treatment": []}
    periods: set[int] = set()
    for m in metrics:
        if m.get("variant") in by_var:
            by_var[m["variant"]].append(float(m["top8_accuracy"]))
            periods.add(int(m["period"]))
    n_c, n_t = len(by_var["control"]), len(by_var["treatment"])
    if n_c < MIN_DAYS_PER_ARM or n_t < MIN_DAYS_PER_ARM:
        return {
            "verdict": "accumulating", "promote": False,
            "control_n": n_c, "treatment_n": n_t,
            "min_days_per_arm": MIN_DAYS_PER_ARM,
            "reason": "持续跟踪中: 每臂样本 %d/%d < 最小起始 %d（30 天样本外对照未满）"
                      % (n_c, n_t, MIN_DAYS_PER_ARM),
        }
    c_mean = sum(by_var["control"]) / n_c
    t_mean = sum(by_var["treatment"]) / n_t
    lift_pp = (t_mean - c_mean) * 100.0
    p = _permutation_test(by_var["control"], by_var["treatment"])
    recent_c = by_var["control"][-RECENT_WINDOW:]
    recent_t = by_var["treatment"][-RECENT_WINDOW:]
    n_recent = min(len(recent_c), len(recent_t))
    stable = True
    if n_recent >= 3:
        lifts = [t - c for t, c in zip(recent_t[-n_recent:], recent_c[-n_recent:])]
        positive_rate = sum(1 for x in lifts if x >= 0) / len(lifts)
        stable = (positive_rate >= 0.70) and (sum(lifts) / len(lifts) >= 0)
    promote = (lift_pp >= MIN_LIFT_PP) and (p < PROMOTE_P) and stable
    return {
        "verdict": "promote" if promote else "keep_experimenting",
        "promote": promote,
        "control_n": n_c, "treatment_n": n_t,
        "control_mean_top8": round(c_mean, 6),
        "treatment_mean_top8": round(t_mean, 6),
        "lift_pp": round(lift_pp, 4),
        "min_lift_pp": MIN_LIFT_PP,
        "perm_p": round(p, 4),
        "promote_p": PROMOTE_P,
        "recent_trend_stable": stable,
        "reason": (
            "treatment 达成最小增益 + 置换显著 + 近期趋势稳定，建议晋级（晋级后固化 alpha 属 config 变更，另行评审）"
            if promote else "未同时达成增益/显著性/趋势稳定，维持实验持续跟踪"
        ),
    }


def promote() -> dict:
    """晋级确认：仅在 evaluate 通过后调用（人工/调度显式）。"""
    ev = evaluate()
    if not ev.get("promote"):
        return {"ok": False, "message": "未达晋级条件，维持实验: %s" % ev.get("reason")}
    _write_state("completed")
    return {
        "ok": True,
        "message": (
            "实验标记 completed（treatment 胜出）。固化 treatment alpha=%.2f 到 "
            "model_config.time_weight_alpha 属 config 变更，须另行评审后实施" % TREATMENT_ALPHA
        ),
    }


def main(argv: list[str]) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    cmd = (argv[1] if len(argv) > 1 else "status").lower()
    if cmd == "register":
        return 0 if register() else 1
    if cmd == "start":
        return 0 if start() else 1
    if cmd == "pause":
        return 0 if pause() else 1
    if cmd == "status":
        print(json.dumps(status(), ensure_ascii=False, indent=2))
        return 0
    if cmd == "evaluate":
        print(json.dumps(evaluate(), ensure_ascii=False, indent=2))
        return 0
    if cmd == "promote":
        print(json.dumps(promote(), ensure_ascii=False, indent=2))
        return 0
    if cmd == "record" and len(argv) >= 4:
        return 0 if record(int(argv[2]), float(argv[3])) else 1
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
