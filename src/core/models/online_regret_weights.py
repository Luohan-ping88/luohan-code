"""C. 在线 regret 最小化集成权重。

设计要点:
- 用「近期已对账预测」逐模型 Top-k 命中率，估计每个融合模型
  (stacking/hmm/copula/bsts/mamba/itransformer) 的滚动表现。
- 以「最佳模型命中率 - 该模型命中率」为负 regret，做乘性权重更新
  w_m <- w_m * exp(-eta * regret_m)，再归一化并夹地板，抑制劣势模型拖累、降低集成方差。
- 权重跨日持久化(logs/regret_weights.json)；样本不足时回退等权(不退化)。
- 与现有融合解耦：predictor 仅在 `prediction_enhancements.regret_apply=true` 时读取本模块
  产出权重覆盖 self.weights，否则仅用于报告观测；不改任何融合数学。

安全语义:
- 本模块永远只"更新并落盘"权重；是否"应用"由 predictor 端的开关决定。
- 【2026-11-14 更正文档漂移】开关真源 = `config/scheduler_config_v8.json` 的
  `prediction_enhancements.regret_apply`，生产实测为 **true**（不是本处原写的 false）。
  代码级 `DEFAULTS`（prediction_enhancements_config.py）不含该键 ⇒ 只有配置缺失或该键
  缺失时 `cfg.get("regret_apply")` 才为 None 而落回"不应用"；配置在则一律按配置值执行。
- 开启后仍有两道门：证据新鲜度 ≤48h（`_is_evidence_fresh`）、键完整匹配 6 模型；
  任一不满足即维持默认，绝不静默写废。
- 但「键匹配即覆盖」是真实生产语义——不看权重是否偏离默认。所以本模块的锚点值必须与
  predictor 的兜底权重同源，否则 regret 一失效权重就会静默跳变
  （唯一真源：src/core/constants.py::FUSION_DEFAULT_WEIGHTS）。

注意: 这是稳定性增益，不改变无信息基线；若某模型系统性失效，权重会自然下调。
当前数据未显出可拒绝零假设的证据、各模型 Top-8 无差异，regret 期望零增益 —— 但长期慢漂移可能
出现，故保持闭环持续观测。apply 已在生产开启，实际是否改写权重仍由 decision_floor 死区
（DECISION_FLOOR_DEFAULT=1e-4，禁下调）与证据新鲜度门共同决定。
（【2026-11-03】「无差异」是当前观测，不是「不可能有差异」的结论，不构成停止优化的依据。）
"""

from __future__ import annotations

import json
import logging  # noqa: F401  # 保留：改动前供 logging.getLogger 使用，避免删除引入未知依赖
from pathlib import Path

import numpy as np

from src.core.constants import FUSION_DEFAULT_WEIGHTS
from src.core.utils.logger import get_logger
from src.core.utils.time_utils import now_utc8

# 【O-32 批次0 2026-09-30】原 logging.getLogger(__name__) 不在 PL5 命名空间，INFO
# 被 root handler（WARNING）静默丢弃。本模块的 [O-35] 决策影响打点是 INFO 级，
# 必须可见；get_logger(__name__) 渲染标签逐字符不变（零台账 grep 风险）。
logger = get_logger(__name__)

ROOT = Path(__file__).resolve().parent.parent.parent.parent
STATE_PATH = ROOT / "logs" / "regret_weights.json"
# 对齐生产 6 模型契约(键序 = predictor._CONTRACT_6，使用 bsts 而非历史别名 bayesian)
MODELS = ["stacking", "hmm", "copula", "bsts", "mamba", "itransformer"]
# 【契约 TopK】逐模型 model_top_k 的候选数契约(与 enhanced_predictor 落盘 [:8] 对齐)。
# 2026-10-05 实测：期号 2026222/2026223/2026225~2026229 共 7 期，6 个模型的 model_top_k
# 均被截断为 3 个候选。旧守卫 len(s)>=1 会把这类记录照单全收，使其以 3/10=0.30 的基线
# 冒充 8/10=0.80 计入模型战绩 —— 系统性压低并污染 regret 权重。故此常量为硬契约下限。
CONTRACT_TOPK = 8
# 【2026-11-14 单一真源】唯一字面量在 src/core/constants.py::FUSION_DEFAULT_WEIGHTS。
# 取副本：本模块多处 `dict(DEFAULT_WEIGHTS)` 且历史上被当作可变默认，直接别名会与
# enhanced_predictor 类属性共享同一对象，任一处原地改动都会同时污染锚点与兜底值。
DEFAULT_WEIGHTS = dict(FUSION_DEFAULT_WEIGHTS)


def load_weights(apply: bool = False) -> dict[str, float] | None:
    """读取持久化 regret 权重。

    apply=False (默认): 仅返回权重字典供报告观测；不要求调用方替换。
    apply=True: 仍只返回权重字典(调用方自行决定是否覆盖 self.weights)，
               但本函数已确保键完整匹配 6 模型，否则返回 None 表示"不可用"。
    """
    try:
        if STATE_PATH.exists():
            d = json.loads(STATE_PATH.read_text(encoding="utf-8"))
            w = d.get("weights", {})
            if all(m in w for m in MODELS) and len(w) == len(MODELS):
                return {m: float(w[m]) for m in MODELS}
            logger.warning(
                f"[regret] 权重键不匹配(期望 {MODELS}, 实际 {list(w.keys())})，回退 None"
            )
            return None
    except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
        logger.warning(f"[regret] 读取失败: {e}")
    return None


def _round_normalized(weights: dict[str, float], ndigits: int = 6) -> dict[str, float]:
    """按 ndigits 位量化权重，并用「最大余数法」保证量化后 sum 精确为 1.0。

    直接 round(w, ndigits) 会给每项各自引入 ±0.5e-ndigits 的独立误差，6 项累积最大
    3e-6 —— 落盘权重 sum 实测 0.999999（偏差 -1.0e-6），破坏「权重归一化」契约
    (2026-10-01 O-36 复检暴露：pre_deploy_smoke 断言 |sum-1|<1e-6 在边界失败)。

    最大余数法先向下取整，再按小数部分降序把残差逐 1 补齐，使整数部分之和恰为
    10**ndigits，故量化后 sum 精确为 1.0（仅剩浮点表示误差 ~1e-16）。

    数值影响：相对旧 round 行为每项变化 <= 1e-6，远低于 O-35 决策翻转临界
    (当期 margin ~3.5e-3) 与 decision_floor(1e-4)，决策层等价。
    """
    scale = 10 ** ndigits
    vals = [max(0.0, float(weights[m])) for m in MODELS]
    total = sum(vals)
    if total <= 0:
        return dict(DEFAULT_WEIGHTS)
    quota = [v / total * scale for v in vals]
    floors = [int(q) for q in quota]
    remainder = scale - sum(floors)
    order = sorted(range(len(MODELS)), key=lambda i: quota[i] - floors[i], reverse=True)
    for i in range(remainder):
        floors[order[i % len(order)]] += 1
    return {m: floors[i] / scale for i, m in enumerate(MODELS)}


def _save(weights: dict[str, float], meta: dict) -> None:
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    out = {
        "weights": _round_normalized(weights),
        "updated_at": now_utc8().isoformat(timespec="seconds"),
    }
    out.update({k: meta[k] for k in meta})
    STATE_PATH.write_text(json.dumps(out, indent=2, ensure_ascii=False), encoding="utf-8")


# ── 阻尼收缩（2026-09-29 方案 A，客户批准）────────────────────────────────────
# 根因（审计 deliverables/engineering-assurance/audit-selflearn-not-converging）:
#   原实现 best = max(rates) 是**极值选择偏差的注入点**：零假设参照下 6 个模型的
#   命中率差异纯是伯努利噪声，而 max 系统性偏高（≈1.27 se），导致所有模型的
#   regret 都被噪声基准抬高；配合无收缩的乘法更新 cur*exp(-eta*regret)，
#   方差逐期累积放大 —— 实测权重方差后半/前半比值 27.21（发散，未收敛），
#   相邻期 L1 变化 0.109、88.8% 的期都在改，且调整与任何可测量量无关
#   （Δw vs 上期命中 r=+0.04，近似随机游走）。
#
# 影子回放（真实 archive 逐期模拟，187 期）结论：
#   基线 best → mean 在 λ=0 时即降震荡 40.5%、后半 sd 34.5%（消除选择偏差）；
#   λ=0.3 为拐点（震荡 -80.9%、后半 sd -95.9%，再增大收益递减）；
#   命中率 0.7297 → 0.7351（不劣化；差异 z≈0.37 不显著，零假设参照下本就不该变）。
#   anchor 用 DEFAULT_WEIGHTS 优于均匀（0.7351 vs 0.7297）。
BASELINE_MODE_DEFAULT = "mean"  # best(旧行为) / mean / fixed
SHRINK_DEFAULT = 0.30           # 阻尼收缩系数；0=不收缩（旧行为）
FIXED_BASELINE_DEFAULT = 0.80   # baseline_mode="fixed" 时的参照命中率

# ── 决策影响门（2026-09-30 O-35，客户方法论纠正的落地）──────────────────────
# 结论：离散选择输出（Top-8/Top-1）由边界 margin 决定，「统计不可检出」≠「对输出
# 无影响」。实测（experiments/o35_decision_sensitivity_probe.py，真实 fused_probs，
# N=2000/位置）：对 fused 概率扰动 σ=1e-4（0.01pp）时 Top-8 变动率=0%——即 1e-4
# 以下的概率扰动是**决策盲区**（不可能改变任何推荐号码）。
# 而权重 → fused 的传导满足 |Δfused_d| ≤ Σ_m|Δw_m|·max_m(p_{m,d}) ≤ L∞(Δw)·Σ_m p̄
# 的保守上界；Δw 的 L∞ < DECISION_FLOOR 时，其对 fused 的扰动必然落在决策盲区内
# ⇒ 这次更新**不可能改变任何推荐号码**，落盘只会制造无谓的 state churn。
# 因此：Δw 处于死区时**不改权重**（学习动态不受影响——cur 基线保持，rates 变化累积
# 超过死区后自然恢复更新），但仍落盘刷新 updated_at（O-110：否则 state 会在 48h 后
# 被 EvidenceGuard 判失效，regret 链静默退出融合），并打 INFO 留痕。
# decision_floor=0 可完全关闭（回滚）。
#
# 【反 churn 守卫·2026-10-04 修复】DECISION_FLOOR 是「决策盲区」门禁，不是可调旋钮。
# 它按 O-35 实测 fused 概率扰动盲区(1e-4) 设定，刻意保守。i.i.d. 下 regret≈0 ⇒
# Δw≈0 ⇒ 死区常态化跳过写盘（学习链近似空转，系正确稳态，非缺陷）。
# ⚠️ 严禁为「激活学习」将其下调至 8e-6 量级：那会使 i.i.d. 噪声 Δw 越过死区、制造
# 无谓换号 churn（噪声容忍悖论：σ=5e-3 扰动→Top-8 变动 30%、净效应<0）。
# 若确需调整，必须经 config 显式传入并从 O-35 盲区实测值标定，禁止硬编码下调。
DECISION_FLOOR_DEFAULT = 1e-4

# ── 可判定性：样本量是否足以分辨模型差异（2026-11-14）────────────────────────
# 用途：把「权重为什么不动」写进 meta，让「等」成为每期自证的可见状态。
# 公式（两比例检验，双侧 α=0.05、power=0.80，**独立样本保守上界**）：
#   MDE(n)         = sqrt( (z_{1-α/2}+z_{power})^2 · 2p(1-p) / n )
#   periods_needed = (z_{1-α/2}+z_{power})^2 · 2p(1-p) / (spread^2 · slots_per_period)
# ⚠️ 6 个模型预测同一批开奖 ⇒ 真实强相关，配对检验所需期数显著更少；故
#    meta.periods_for_power 读作「最坏情况上界」，不是精确计划值。
# ⛔ 本常量只参与 meta 计算，不参与任何权重更新；调它不会让学习"动起来"。
POWER_Z_SUM_SQ = (1.959963985 + 0.8416212336) ** 2  # ≈ 7.84888


def update_from_archive(
    archive_json: Path,
    window: int = 60,
    eta: float = 0.10,
    floor: float = 0.05,
    forgetting: float = 0.95,  # 【P2-10 2026-12-03 审计】函数体未引用(no-op/预留); 保留参数兼容调用点与配置, 实现前配置值无效
    min_periods: int = 5,
    baseline_mode: str = BASELINE_MODE_DEFAULT,
    shrink: float = SHRINK_DEFAULT,
    anchor: dict | None = None,
    decision_floor: float = DECISION_FLOOR_DEFAULT,
) -> dict:
    """读取已对账归档(含每位置每模型的 model_top_k + actual)，更新 regret 权重。

    要求归档记录含 predictions[pos]['model_top_k'][model] 与 actual[pos]，
    且 model_top_k 含全部 6 模型键(否则该记录跳过，自然累积)。
    样本不足或缺失时返回当前权重(不更新)。

    【2026-09-29 阻尼收缩】
      baseline_mode: regret 的参照基线。
        "best"  = max(rates)      —— 旧行为，含极值选择偏差，不推荐
        "mean"  = 各模型命中率均值 —— 默认，消除极值偏差
        "fixed" = 常数 0.80（i.i.d. 理论基线）
      shrink: 更新后向 anchor 收缩的强度 λ ∈ [0,1]，new=(1-λ)*updated+λ*anchor。
        0 等价于旧行为（无阻尼，方差累积）；默认 0.30。
      anchor: 收缩锚点，缺省 DEFAULT_WEIGHTS。
    三项均可由调用方覆盖，回滚只需传 baseline_mode="best", shrink=0.0。

    【2026-09-30 决策影响门（O-35，decision_floor）】
      权重更新后计算 Δw = new−cur 的 L∞/L1。若 L∞(Δw) < decision_floor（默认
      1e-4 = O-35 实测的决策盲区下界：该量级的 fused 扰动 Top-8 变动率为 0%），
      则本次更新**不可能改变任何推荐号码** → 跳过写盘（cur 基线保持，不阻断后续
      累积），打 INFO [O-35][W-DEADZONE]。正常更新打 INFO [O-35][W-UPDATE] 并在
      meta 记录 dw_linf/dw_l1/decision_floor。decision_floor=0 完全关闭（回滚）。
    """
    try:
        if not archive_json.exists():
            return {"ok": False, "reason": "archive 不存在", "weights": load_weights()}
        arch = json.loads(archive_json.read_text(encoding="utf-8"))
    except Exception as e:  # 边界统一捕获异常并记录（含异常对象）
        return {"ok": False, "reason": str(e), "weights": load_weights()}

    # 【对账有效性过滤 2026-11-07】剔除回溯补录期（predicted_at 晚于开奖），
    # 否则 regret 权重会在"看过开奖的回放记录"上累积错误信号。无标记默认有效。
    recs = [
        r
        for r in arch.values()
        if r.get("reconciled")
        and r.get("actual")
        and r.get("predictions")
        and r.get("reconciliation", {}).get("valid", True) is not False
    ]
    recs.sort(key=lambda r: r.get("period", 0))
    recs = recs[-window:]

    if len(recs) < min_periods:
        return {
            "ok": True,
            "skipped": True,
            "reason": f"样本不足 {len(recs)}<{min_periods}",
            "weights": load_weights(),
        }

    # 逐模型累计 (correct, total) —— 池化跨位置;
    # 仅统计 model_top_k 含全部 6 模型键的记录(缺失键的记录自然跳过)
    correct = {m: 0.0 for m in MODELS}
    total = {m: 0.0 for m in MODELS}
    n_short = 0
    for r in recs:
        actual = r["actual"]
        for pos in ("wan", "qian", "bai", "shi", "ge"):
            av = actual.get(pos)
            if av is None:
                continue
            mt = (r["predictions"].get(pos, {}) or {}).get("model_top_k") or {}
            if not all(m in mt for m in MODELS):
                continue  # 该位置缺模型键，跳过(历史旧格式)
            # 【契约守卫】候选数不足 CONTRACT_TOPK 的截断记录一律跳过：
            # 若计入，命中率基线由 8/10 降为 len(s)/10，会系统性压低所有模型战绩
            # 并注入噪声(各模型被截出的候选不同 ⇒ 相对排名被随机扰动)。
            if not all(
                isinstance(mt.get(m), list) and len(mt[m]) >= CONTRACT_TOPK
                for m in MODELS
            ):
                n_short += 1
                continue
            for m in MODELS:
                s = mt.get(m)
                if isinstance(s, list) and len(s) >= CONTRACT_TOPK:
                    total[m] += 1
                    if av in s[:CONTRACT_TOPK]:
                        correct[m] += 1
    if n_short:
        logger.warning(
            "[regret] 跳过 %d 个候选数<%d 的截断(模型,位置)记录(如 3 候选期段)；"
            "若计入，命中率基线将由 %d/10 降为实际候选数/10，"
            "系统性压低模型战绩并注入噪声",
            n_short, CONTRACT_TOPK, CONTRACT_TOPK,
        )

    rates = {}
    for m in MODELS:
        rates[m] = (correct[m] / total[m]) if total[m] > 0 else None

    valid = {m: r for m, r in rates.items() if r is not None}
    if len(valid) < 2:
        return {"ok": True, "skipped": True, "reason": "有效模型不足", "weights": load_weights()}

    # 【阻尼收缩】参照基线：best=max(含选择偏差) / mean=均值 / fixed=常数
    best = max(valid.values())
    if baseline_mode == "mean":
        ref = float(np.mean(list(valid.values())))
    elif baseline_mode == "fixed":
        ref = float(FIXED_BASELINE_DEFAULT)
    else:  # "best" 及任何未知值 -> 旧行为（保守）
        ref = best

    cur = load_weights() or dict(DEFAULT_WEIGHTS)
    new_w = {}
    for m in MODELS:
        if rates[m] is None:
            new_w[m] = cur[m]  # 缺数据保留旧权重
            continue
        # ── 非对称收缩（唯一实现点，语义见下，勿改）────────────────────────────
        # max(0.0, ·) 只计**落后量**，领先量不计。这不是「丢弃奖励」，而是把上行奖励
        # 压成下行惩罚的 1/19。三条实测（真实 archive n=60，最优模型 copula rate=0.8133，
        # ref(mean)=0.7900，eta=0.10，shrink=0.30，floor=0.05，同一 cur）：
        #   单边 clamp（本实现）  copula Δw=+9.838e-06  L∞(Δw)=7.721e-05 → 落在决策盲区
        #   去掉 clamp（允许负）  copula Δw=+1.900e-04  L∞(Δw)=1.900e-04 → 越 floor 写盘
        #   双侧 abs(ref-rate)    copula Δw=-1.701e-04  L∞(Δw)=1.701e-04 → 符号翻转！
        # 关键：单边与无 clamp 的 Δw **同号**（都奖励最优者，只差 19.3 倍），而双侧 abs
        # 会把最优模型**降权**——那是方向错误，不是「更严格的筛选」。
        # 方向上也与 2026-09-29 实测的噪声容忍悖论一致（SNR≲1 时严格筛选反而有害，
        # 宽容集成的方差更小）：单边 clamp 是隐性的多样性保护，不是待修的 bug。
        # ⛔ 禁止改成 abs(ref-rate)（惩罚最优者）或去掉 max(0,·)（越 O-35 盲区、制造
        #    无谓换号 churn）。语义由 tests/unit/test_regret_asymmetric_shrink.py 锁定。
        regret = max(0.0, ref - rates[m])  # 相对基线的负向 regret（单边，见上）
        new_w[m] = cur[m] * np.exp(-eta * regret)

    # 归一化 + 地板
    s = sum(new_w.values())
    if s <= 0:
        new_w = dict(DEFAULT_WEIGHTS)
    else:
        new_w = {m: w / s for m, w in new_w.items()}
    for m in MODELS:
        new_w[m] = max(new_w[m], floor)
    s = sum(new_w.values())
    new_w = {m: w / s for m, w in new_w.items()}

    # 【阻尼收缩】向锚点收缩，抑制无阻尼乘法更新导致的方差累积放大
    lam = 0.0
    try:
        lam = float(shrink)
    except (TypeError, ValueError):
        lam = 0.0
    if lam > 0:
        anc = dict(DEFAULT_WEIGHTS)
        if isinstance(anchor, dict) and all(m in anchor for m in MODELS):
            anc = {m: float(anchor[m]) for m in MODELS}
        if 0.0 < lam <= 1.0 and sum(anc.values()) > 0:
            anc = {m: anc[m] / sum(anc.values()) for m in MODELS}
            new_w = {m: (1.0 - lam) * new_w[m] + lam * anc[m] for m in MODELS}
            s = sum(new_w.values())
            if s > 0:
                new_w = {m: w / s for m, w in new_w.items()}

    # 【O-35 决策影响门】Δw 度量 + 死区判断（详见函数 docstring 与 DECISION_FLOOR_DEFAULT）
    dw_linf = max(abs(new_w[m] - cur[m]) for m in MODELS)
    dw_l1 = sum(abs(new_w[m] - cur[m]) for m in MODELS)
    try:
        _dfloor = float(decision_floor)
    except (TypeError, ValueError):
        _dfloor = DECISION_FLOOR_DEFAULT
    if _dfloor < 0:
        _dfloor = DECISION_FLOOR_DEFAULT

    # ── 可判定性字段（2026-11-14）：把「权重为什么不动」变成自证数据 ───────────
    # 若模型间命中率极差(spread) 小于当前样本量可分辨的最小差异(MDE)，则「谁更好」
    # 在这台仪器上不可判定 —— 此时权重不动是正确稳态，不是故障，也不该被当成
    # 「学习链坏了」去修。反向也一样：spread 一旦超过 MDE，就说明差异已可分辨。
    n_trials = int(max(total.values())) if total else 0
    rate_spread = (max(valid.values()) - min(valid.values())) if valid else 0.0
    mde = None
    periods_for_power = None
    awaiting_verdict = False
    if n_trials > 0 and 0.0 < ref < 1.0:
        _k = POWER_Z_SUM_SQ * 2.0 * ref * (1.0 - ref)
        mde = float(np.sqrt(_k / n_trials))
        slots_per_period = (n_trials / len(recs)) if recs else 5.0
        if rate_spread > 1e-12 and slots_per_period > 0:
            periods_for_power = int(np.ceil(_k / (rate_spread ** 2 * slots_per_period)))
        awaiting_verdict = bool(rate_spread < mde)

    meta = {
        "rates": {m: round(rates[m], 4) if rates[m] is not None else None for m in MODELS},
        "best_rate": round(best, 4),
        "n_records": len(recs),
        "eta": eta,
        "floor": floor,
        "baseline_mode": baseline_mode,
        "ref_rate": round(ref, 4),
        "shrink": round(lam, 4),
        "dw_linf": round(dw_linf, 8),
        "dw_l1": round(dw_l1, 8),
        "decision_floor": _dfloor,
        # 可判定性（只读观测，不参与权重计算）
        "n_trials": n_trials,
        "rate_spread": round(rate_spread, 6),
        "mde_pp": round(mde * 100, 2) if mde is not None else None,
        "periods_for_power": periods_for_power,
        "awaiting_verdict": awaiting_verdict,
    }

    if awaiting_verdict:
        logger.info(
            "[REGRET][AWAITING] 模型间差异尚不可判定: spread=%.2fpp < mde=%.2fpp "
            "(n_trials=%d, 现 %d 期, 按此极差需 %s 期) —— 权重不动是正确稳态，非故障",
            rate_spread * 100, (mde or 0.0) * 100, n_trials, len(recs),
            periods_for_power if periods_for_power is not None else "-",
        )

    if 0.0 < _dfloor and dw_linf < _dfloor:
        # 决策盲区：本次「权重变更」不可能改变任何 Top-8/Top-1，故**不改权重**。
        # 【O-110 修复 2026-10-27】但必须落盘刷新 updated_at ——「跳过写盘」与
        # 「证据失效」是两件事，早期实现把两者绑死，导致：
        #   EvidenceGuard 以 updated_at 为首选时间戳（evidence_guard._extract）
        #   → 死区长期空操作 ⇒ state 年龄无界增长 ⇒ 越过 consumer 的 48h 时效 ⇒
        #   enhanced_predictor._is_evidence_fresh 整轮拒绝消费 regret 权重（回落
        #   DEFAULT），即「一次合法空操作」累积成「整条学习链静默退出」。
        #   实证：2026-10-26 23:24:37 age=48.059h 首破，全轮 2317 次拒绝消费。
        # 现在：weights 保持 cur（逐位不变，决策层完全等价，不产生换号 churn），
        #       meta/rates/n_records 照常更新，updated_at 反映「最近一次评估时间」。
        meta["decision_skipped"] = True
        meta["deadzone_touch"] = True
        logger.info(
            "[O-35][W-DEADZONE] 权重变更落在决策盲区，保持权重不变并刷新状态时间戳: "
            "dw_linf=%.3e < decision_floor=%.1e, dw_l1=%.3e, n_records=%d",
            dw_linf, _dfloor, dw_l1, len(recs),
        )
        _save(cur, meta)
        return {"ok": True, "skipped": True, "reason": "decision_deadzone",
                "weights": _round_normalized(cur), "meta": meta}

    meta["decision_skipped"] = False
    logger.info(
        "[O-35][W-UPDATE] regret 权重更新: dw_linf=%.3e dw_l1=%.3e "
        "decision_floor=%.1e baseline=%s shrink=%.2f n_records=%d",
        dw_linf, dw_l1, _dfloor, baseline_mode, lam, len(recs),
    )
    _save(new_w, meta)
    return {"ok": True, "weights": _round_normalized(new_w), "meta": meta}
