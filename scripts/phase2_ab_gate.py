"""
阶段2 自学习经验权重 A/B 对照门控脚本（2026-08-24）

目的:
    阶段2 让"自学习建议(ensemble_weights)"真正改变预测融合, 这是改变预测行为的高风险操作。
    用户要求: 持续跟踪评估(不卡死固定天数), 但只要证据充分即可晋级, 不得无依据裸奔。

职责(不侵入生产主路径, 由日循环可选调用或手动触发):
    1. 注册/确保 'phase2_self_learning_weights' 实验存在
       - control  = 默认融合(不应用 applied_strategy_weights.json)
       - treatment = 自学习经验权重融合(应用 applied_strategy_weights.json)
       - 50/50 流量分流(按预测期号哈希稳定分配, 保证同一期恒定落同一变体)
    2. 每日记录两变体的 Top-8 命中率到 logs/phase2_ab_metrics.jsonl
    3. 提供持续跟踪评估: 每次 evaluate 都输出 verdict(含累计指标 + 近期趋势)
       - 达成最小起始样本量(每变体 >= MIN_DAYS_PER_ARM 期, 仅保证统计有意义, 非硬卡死)
       - 相对增益 > min_lift(如 +0.5pp) 且经置换检验 p < 0.05(防伪信号)
       - 且近期窗口增益趋势稳定(recent 窗口 lift 持续 >= 0, 无显著衰减漂移)
       满足则建议晋级全量(promote), 否则维持实验持续跟踪。

护栏语义:
    - predictor._phase2_ab_active() 仅在实验 RUNNING 时允许 treatment 进生产 => 默认安全待命。
    - 本脚本只负责"实验生命周期 + 指标 + 晋级建议", 不直接改写生产 config。
    - promote 动作由人工/调度在确认后显式调用, 不在自动路径静默全量。
    - 取消"必须满 30 天才判"的硬门槛: 样本足够即允许晋级, 但要求近期趋势稳定, 持续跟踪而非等待固定天数。

用法:
    python scripts/phase2_ab_gate.py register            # 注册实验(幂等; 仅 not_registered 时启动)
    python scripts/phase2_ab_gate.py resume              # 人工恢复 paused/completed 实验(重新起算 TTL)
    python scripts/phase2_ab_gate.py status              # 查看实验状态与累计指标
    python scripts/phase2_ab_gate.py evaluate            # 持续跟踪评估(输出晋级建议 + 趋势)
    python scripts/phase2_ab_gate.py promote             # 晋级全量(需先 evaluate 通过, 人工确认)
    python scripts/phase2_ab_gate.py pause               # 暂停实验(回退 control)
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

# 实验常量
EXP_ID = "phase2_self_learning_weights"
CONTROL = "control_default_fusion"
TREATMENT = "treatment_self_learning_weights"
MIN_DAYS_PER_ARM = 10  # 每臂最小起始样本量(仅保证统计有意义, 非硬卡死天数; 持续跟踪评估)
RECENT_WINDOW = 10     # 近期趋势稳定判定窗口(最近 N 期)
MIN_LIFT_PP = 0.5      # 最小相对增益(百分点, Top-8 命中率)
PROMOTE_P = 0.05       # 置换检验显著性阈值
TTL_DAYS = 21          # 【P-6 生命周期】实验最长连续运行天数: 超龄自动 paused(防"永久 running"),
                       # 需人工/调度显式重新 register 才恢复(重新起算)。

# === 【F-03 裁决·2026-10-28】本实验已退役(retired)，不是"暂停待恢复" ===
# 裁决依据四条硬证据（均可复核，不是判断）：
#   ① `record_daily()` **零调用方** —— `grep -rn "record_daily" --include=*.py src/ scripts/ tests/`
#      只有定义本身。⇒ 指标日志 `logs/phase2_ab_metrics.jsonl` **从未存在过**（实测不存在）。
#   ② 因此 `evaluate()` 的 `metrics` 恒为空 ⇒ `n_days` 恒 0 ⇒ 任何 promote 判定不可达；
#      也就是说：**即使把状态改成 running，这个实验也永远产不出可裁决的证据**。
#   ③ `enhanced_predictor._phase2_ab_active()` 只认 running ⇒ treatment 从未进过生产，
#      对照组/treatment 组都没有真实观测。
#   ④ 而 `self_learning._phase2_ab_state()` 把 `paused` 也算作"实验进行中"⇒ 冻结
#      feature_action / fusion_action / 参数类建议的自动写盘。状态自 2026-10-06 起
#      一直是 paused（22 天）⇒ 自学习写盘被一个**不可能产出结论的实验**永久压制。
#      （已实证后果：models/suggestion_history.json 中 2026-09-28 有一条
#       parameter_n_estimators 建议带着 `deferred_reason="phase2 A/B 实验进行中..."` 挂到今天。）
# 结论：**退役**。不恢复（无数据、且采数通道本身不存在）、不采纳（无证据支持增益，
#       且已验证 i.i.d. 体制下权重类改动对 Top-8 的期望增益为 0）。
# 语义：`retired` 是**终态**——`register()` 必须拒绝自动复活（否则日循环每天调用一次
#       register 会把它复活，这正是 P-6b 当年给 paused/completed 打的那块补丁的同类风险）。
# 若要重启：必须显式改写状态文件并在记录里说明新证据来源，不允许走自动路径。
RETIRED_STATUS = "retired"
# 不可自动复活的终态集合（register 的唯一判据，也是 resume 之外的所有入口的共同前提）。
TERMINAL_STATUSES = ("paused", "completed", RETIRED_STATUS)

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
METRIC_LOG = ROOT / "logs" / "phase2_ab_metrics.jsonl"
EXP_STATE_FILE = ROOT / "logs" / "phase2_ab_experiment.json"  # 磁盘权威状态(跨进程)


def _fw():
    from src.core.modules.ab_test import (
        ExperimentStatus,
        Variant,
        get_global_ab_framework,
    )

    return get_global_ab_framework(), ExperimentStatus, Variant


def _read_exp_status() -> str:
    """从磁盘读实验状态(跨进程一致)。

    返回 'not_registered'|'running'|'paused'|'completed'|'retired'。
    `retired`（2026-10-28 F-03 裁决）为**终态**：见模块顶部注释，本实验已退役。
    """
    if not EXP_STATE_FILE.exists():
        return "not_registered"
    try:
        return json.loads(EXP_STATE_FILE.read_text(encoding="utf-8")).get("status", "not_registered")
    except Exception as _e:
        logger.warning(f"[phase2_ab_gate] 实验状态文件读取失败, 视为未注册(安全默认): {_e}")
        return "not_registered"


def _write_exp_status(status: str) -> None:
    EXP_STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    EXP_STATE_FILE.write_text(
        json.dumps({"experiment_id": EXP_ID, "status": status, "updated_at": datetime.now().isoformat()}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def _read_exp_updated_at() -> datetime | None:
    """从磁盘实验状态文件读 updated_at(用于 TTL 超龄判定)。缺失/损坏返回 None(按未超龄处理)。"""
    if not EXP_STATE_FILE.exists():
        return None
    try:
        raw = json.loads(EXP_STATE_FILE.read_text(encoding="utf-8")).get("updated_at")
        return datetime.fromisoformat(str(raw)) if raw else None
    except Exception as _e:
        logger.warning(f"[phase2_ab_gate] 实验状态 updated_at 解析失败, TTL 检查跳过: {_e}")
        return None


def _register_and_start() -> bool:
    """内存框架注册(缺则建) + 启动 + 落盘 running(running 段起点 = updated_at 锚)。"""
    fw, _Status, Variant = _fw()
    if fw.get_experiment(EXP_ID) is None:
        exp = fw.create_experiment(
            experiment_id=EXP_ID,
            name="阶段2 自学习经验权重融合对照",
            description=(
                "control=默认融合(不应用自学习经验权重); "
                "treatment=应用 applied_strategy_weights.json 的自学习经验权重。50/50 分流。"
            ),
            variants=[
                Variant(id=CONTROL, name="默认融合", description="维持现状融合", traffic_percentage=50.0, is_control=True),
                Variant(id=TREATMENT, name="自学习经验权重融合", description="应用自学习 ensemble_weights 建议", traffic_percentage=50.0, is_control=False),
            ],
            metrics=["top8_accuracy"],
            config={"min_days_per_arm": MIN_DAYS_PER_ARM, "min_lift_pp": MIN_LIFT_PP, "promote_p": PROMOTE_P},
        )
        if exp is None:
            logger.error("[register] 内存框架注册失败")
            return False
    fw.start_experiment(EXP_ID)
    _write_exp_status("running")
    logger.info(f"[register] 实验已注册并启动(running): {EXP_ID} (control/treatment 50/50)")
    return True


def register() -> bool:
    """幂等注册实验(磁盘状态 + 内存框架双写)。

    【P-6b 修复 2026-09-17】自动注册只覆盖 not_registered:
    - running: 幂等返回 True(不重写 updated_at, 不重置 TTL 时钟);
    - paused/completed/retired: 拒绝自动复活并返回 False —— 日循环每日无条件调用
      register(auto_scheduler_v8 ~:6258), 若允许复活, TTL 到期的自动暂停会被
      次日注册撤销, TTL 将永不生效(防死措施被架空);
    - 人工恢复唯一入口: python scripts/phase2_ab_gate.py resume (重新起算 TTL)。

    【F-03 2026-10-28】`retired` 加入拒绝集合：本实验已按证据退役，
    自动路径绝不允许把它拉回来（否则等于用日循环对抗一次显式裁决）。
    """
    _st = _read_exp_status()
    if _st == "running":
        logger.info(f"[register] 实验已 running: {EXP_ID}")
        return True
    if _st in TERMINAL_STATUSES:
        logger.warning(
            f"[register] 实验 {_st}: 拒绝自动注册(终态/暂停态，防自动复活); "
            "人工恢复: python scripts/phase2_ab_gate.py resume"
        )
        return False
    return _register_and_start()


def resume() -> bool:
    """人工恢复 paused/completed 实验(显式调用; 重启即重新起算 TTL)。

    【P-6b 修复 2026-09-17】自动路径(register)对 paused/completed 拒绝复活;
    仅本入口可显式重启, _write_exp_status("running") 将 updated_at 重写为 now
    => TTL 从恢复时刻重新起算(与 TTL_DAYS 注释语义一致)。
    """
    ok = _register_and_start()
    if ok:
        logger.info(f"[resume] 实验 {EXP_ID} 已人工恢复(running), TTL 已重新起算")
    return ok


def assign_variant(period: int) -> str:
    """按预测期号稳定分流(同一期恒定落同一变体, 跨进程一致)。

    不依赖 ab_test 内存单例(跨进程不可共享), 改用确定性哈希分流:
    period 哈希 % 100 < 50 => treatment, 否则 control。仅当实验 running 时才分流,
    否则全部 control(安全待命)。
    """
    if _read_exp_status() != "running":
        return CONTROL
    h = int(__import__("hashlib").md5(f"period-{period}".encode()).hexdigest(), 16)
    return TREATMENT if (h % 100) < 50 else CONTROL


def record_daily(period: int, top8_accuracy: float, variant: str | None = None) -> bool:
    """记录某期命中率到本地指标日志(与 ab_test 框架解耦, 便于离线统计)。

    ⛔【F-03 2026-10-28 事实登记】本函数**全仓零调用方**
      （`grep -rn "record_daily" --include=*.py src/ scripts/ tests/` 只命中本定义）
      ⇒ `logs/phase2_ab_metrics.jsonl` 从未被创建过。
      ⇒ 本 A/B 实验从设计上就不可能积累任何观测，`evaluate()` 的样本量恒为 0。
    本次**不补**这条采数链路：它要验证的假设（自学习经验权重能提升 Top-8 命中率）
    在已验证 i.i.d. 的号码分布下期望增益为 0（见 strict_scoring 62 期基线），
    补上只会产生一个「永远 p>0.05 的阴性结论」，却要新增一条写入生产 logs/ 的路径。
    保留本函数只为让调用方将来接入时不必重写（属可复用零件，不是死代码清理对象）。
    """
    if variant is None:
        variant = assign_variant(period)
    METRIC_LOG.parent.mkdir(parents=True, exist_ok=True)
    row = {
        "period": period,
        "variant": variant,
        "top8_accuracy": round(float(top8_accuracy), 6),
        "ts": datetime.now().isoformat(),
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
    """查看实验状态与累计指标。"""
    metrics = _load_metrics()
    by_var: dict[str, list[float]] = {CONTROL: [], TREATMENT: []}
    for m in metrics:
        if m["variant"] in by_var:
            by_var[m["variant"]].append(m["top8_accuracy"])
    summary = {
        "experiment_id": EXP_ID,
        "status": _read_exp_status(),
        "days_recorded": len({m["period"] for m in metrics}),
        "control_n": len(by_var[CONTROL]),
        "treatment_n": len(by_var[TREATMENT]),
        "control_mean_top8": round(sum(by_var[CONTROL]) / len(by_var[CONTROL]), 6) if by_var[CONTROL] else None,
        "treatment_mean_top8": round(sum(by_var[TREATMENT]) / len(by_var[TREATMENT]), 6) if by_var[TREATMENT] else None,
    }
    return summary


def _permutation_test(control: list[float], treatment: list[float], n_perm: int = 2000) -> float:
    """置换检验: treatment 均值 - control 均值 是否显著 > 0。返回经验 p 值。"""
    if not control or not treatment:
        return 1.0
    obs_diff = (sum(treatment) / len(treatment)) - (sum(control) / len(control))
    if obs_diff <= 0:
        return 1.0
    pooled = control + treatment
    n_t = len(treatment)
    count = 0
    rng = random.Random(20260824)
    for _ in range(n_perm):
        rng.shuffle(pooled)
        perm_t = pooled[:n_t]
        perm_c = pooled[n_t:]
        if (sum(perm_t) / len(perm_t)) - (sum(perm_c) / len(perm_c)) >= obs_diff:
            count += 1
    return count / n_perm


def evaluate() -> dict:
    """持续跟踪评估(不卡死固定天数): 每次调用都输出 verdict + 累计指标 + 近期趋势。

    【P-6 生命周期】实验超龄(now - updated_at > TTL_DAYS)时自动转 paused
    (经既有 _write_exp_status 落盘)并返回 auto_paused_ttl, 防止实验无 TTL 永久卡 running。
    """
    if _read_exp_status() != "running":
        return {"verdict": "experiment_not_running", "promote": False, "reason": "实验未注册或未启动"}

    # 【P-6 TTL 护栏】仅 running 状态才检查超龄; 状态写失败仅告警, 不阻断(评估继续走旧逻辑会
    # 因 status 已变而自然退出, 这里防御性吞错保证日循环安全)。
    _upd = _read_exp_updated_at()
    if _upd is not None:
        try:
            _age_days = (datetime.now() - _upd).total_seconds() / 86400.0
        except Exception as _age_err:
            logger.warning(f"[evaluate] 实验年龄计算失败(按未超龄处理): {_age_err}")
            _age_days = 0.0
        if _age_days > TTL_DAYS:
            _note = "auto_paused: TTL exceeded"
            try:
                _write_exp_status("paused")
                logger.warning(
                    f"[evaluate] 实验 {EXP_ID} 已运行 {_age_days:.1f} 天 > TTL {TTL_DAYS} 天, "
                    f"自动暂停({_note}); 如需继续请人工重新 register"
                )
            except Exception as _ttl_err:
                logger.warning(f"[evaluate] TTL 自动暂停写状态失败(忽略): {_ttl_err}")
            return {
                "verdict": "auto_paused_ttl",
                "promote": False,
                "ttl_days": TTL_DAYS,
                "age_days": round(_age_days, 2),
                "reason": _note,
            }

    metrics = _load_metrics()
    by_var: dict[str, list[float]] = {CONTROL: [], TREATMENT: []}
    periods: set[int] = set()
    for m in metrics:
        if m["variant"] in by_var:
            by_var[m["variant"]].append(m["top8_accuracy"])
            periods.add(m["period"])
    n_days = len(periods)
    n_c, n_t = len(by_var[CONTROL]), len(by_var[TREATMENT])

    # 最小起始样本门槛(仅保证统计有意义, 非硬卡死 30 天): 每臂达到即可进入评估
    if n_c < MIN_DAYS_PER_ARM or n_t < MIN_DAYS_PER_ARM:
        return {
            "verdict": "accumulating",
            "promote": False,
            "days": n_days,
            "control_n": n_c,
            "treatment_n": n_t,
            "min_days_per_arm": MIN_DAYS_PER_ARM,
            "reason": f"持续跟踪中: 每臂样本 {n_c}/{n_t} < 最小起始 {MIN_DAYS_PER_ARM}, 继续累积(不卡死天数)",
        }

    c_mean = sum(by_var[CONTROL]) / n_c
    t_mean = sum(by_var[TREATMENT]) / n_t
    lift_pp = (t_mean - c_mean) * 100.0
    p = _permutation_test(by_var[CONTROL], by_var[TREATMENT])

    # 近期趋势稳定判定: 最近 RECENT_WINDOW 期, treatment 相对 control 的逐期增益 >= 0 占比
    recent_c = by_var[CONTROL][-RECENT_WINDOW:]
    recent_t = by_var[TREATMENT][-RECENT_WINDOW:]
    n_recent = min(len(recent_c), len(recent_t))
    stable = True
    if n_recent >= 3:
        recent_lifts = [t - c for t, c in zip(recent_t[-n_recent:], recent_c[-n_recent:])]
        positive_rate = sum(1 for x in recent_lifts if x >= 0) / len(recent_lifts)
        # 趋势稳定 = 近期增益非负占比 >= 70% 且近期均值增益 >= 0(无显著衰减漂移)
        stable = (positive_rate >= 0.70) and (sum(recent_lifts) / len(recent_lifts) >= 0)

    promote = (lift_pp >= MIN_LIFT_PP) and (p < PROMOTE_P) and stable
    return {
        "verdict": "promote" if promote else "keep_experimenting",
        "promote": promote,
        "days": n_days,
        "control_n": n_c,
        "treatment_n": n_t,
        "control_mean_top8": round(c_mean, 6),
        "treatment_mean_top8": round(t_mean, 6),
        "lift_pp": round(lift_pp, 4),
        "min_lift_pp": MIN_LIFT_PP,
        "perm_p": round(p, 4),
        "promote_p": PROMOTE_P,
        "recent_window": RECENT_WINDOW,
        "recent_trend_stable": stable,
        "reason": (
            "treatment 相对 control 达成最小增益 + 置换检验显著 + 近期趋势稳定, 建议晋级"
            if promote
            else "未同时达成增益/显著性/趋势稳定, 维持实验持续跟踪"
        ),
    }


def promote() -> dict:
    """晋级全量: 仅在 evaluate 通过且人工确认后调用。"""
    ev = evaluate()
    if not ev.get("promote"):
        return {"ok": False, "message": f"未达晋级条件, 维持实验: {ev.get('reason')}"}
    # 晋级动作: 标记实验 COMPLETED(treatment 胜出), 由调度在确认后保留 applied_strategy_weights.json 常驻。
    fw, Status, _v = _fw()
    fw.end_experiment(EXP_ID)
    _write_exp_status("completed")
    logger.info(f"[promote] 实验 {EXP_ID} 晋级全量: treatment 胜出, 经验权重常驻生产融合")
    return {"ok": True, "message": "已晋级全量(treatment 常驻), 实验标记 COMPLETED"}


def pause() -> bool:
    """暂停实验(回退 control): 任何时刻可调用, 立即使 _phase2_ab_active 返回 False。"""
    fw, Status, _v = _fw()
    exp = fw.get_experiment(EXP_ID)
    if exp is None and _read_exp_status() == "not_registered":
        logger.info("[pause] 实验本就未注册, 无需暂停")
        return True
    if exp is not None:
        fw.pause_experiment(EXP_ID)
    _write_exp_status("paused")
    logger.info(f"[pause] 实验 {EXP_ID} 已暂停 => 阶段2 回退 control(默认融合)")
    return True


def main(argv: list[str]) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    cmd = (argv[1] if len(argv) > 1 else "status").lower()
    if cmd == "register":
        return 0 if register() else 1
    if cmd == "resume":
        return 0 if resume() else 1
    if cmd == "status":
        print(json.dumps(status(), ensure_ascii=False, indent=2))
        return 0
    if cmd == "evaluate":
        print(json.dumps(evaluate(), ensure_ascii=False, indent=2))
        return 0
    if cmd == "promote":
        print(json.dumps(promote(), ensure_ascii=False, indent=2))
        return 0
    if cmd == "pause":
        return 0 if pause() else 1
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
