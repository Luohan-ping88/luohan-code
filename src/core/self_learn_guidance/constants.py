"""src/core/self_learn_guidance/constants.py

P0 方向指导能力共享常量（集中定义，散点文件禁止硬编码）。

仅依赖标准库，可被任意生产模块安全 import（无副作用、无重型依赖）。
所有阈值/词表的定义真源都在此文件，便于审计与一处修改。
"""
from __future__ import annotations

# ---------------------------------------------------------------------------
# 偏置预算（L1 软偏置，P0 默认 OFF）
# ---------------------------------------------------------------------------
EPS_CARD: float = 0.05   # 单卡 ‖Δ‖₁ 上限
EPS_CYCLE: float = 0.10  # 单周期全卡合计 ‖Δ‖₁ 上限

# ---------------------------------------------------------------------------
# 准入闸门（P1）样本量 / 置换轮数（集中定义，禁止散点硬编码）
# ---------------------------------------------------------------------------
N_PERM_MIN: int = 200    # 置换轮数下限（n_perm < 此值 -> insufficient_sample 强制 BELOW_GATE）
N_MIN: int = 50          # 配对样本量下限
FDR_ALPHA: float = 0.05  # FDR-BH 显著性水平

# ---------------------------------------------------------------------------
# 【2026-09-16·Q-24 四重门可达性修复】置换轮数运行档 + FDR 族分组键
# ---------------------------------------------------------------------------
# 闭式依据（不依赖运行数据即可证明）：置换 p 分辨率下限 = 1/(n_perm+1)。
# 全量 L1 候选 m 张做全局 BH 时，最强候选需 p < alpha/m；若
#   m / (n_perm + 1) >= alpha   (即 m >= alpha*(n_perm+1))
# 则 EDGE 数学上不可达（结构性死门）。旧运行档 n_perm=200 时阈值 m>=11 ——
# 09-15 实测 m=104 全拒即此因（客户观察"假设越多越过不了"成立）。
# 修复组合：① 运行档提升至 2000（p_min=1/2001）；② FDR 族按
# (knob, direction.category) 分组（组内 m' 小），二者叠加恢复可达性。
N_PERM_RUN: int = 2000  # 运行档置换轮数（adjudicate 缺省值；MIN 仅保留下限校验语义）
# FDR 族分组键字段：同族假设才互校正。跨族全局 BH 会把异质候选当同族惩罚
# （m 被无关候选放大 -> 最强 q 恒超 alpha），等价于给"假设多样性"上死顶。
FDR_FAMILY_KEY_FIELDS: tuple[str, ...] = ("knob", "category")


# ---------------------------------------------------------------------------
# 有效期
# ---------------------------------------------------------------------------
VALIDITY_HOURS: int = 26  # 跨下一 22:00 周期（L0 观察卡也带有效期，过期不参与落地）

# ---------------------------------------------------------------------------
# by_model 维度门控基线（SG-17 修复：同量纲 i.i.d. 期望）
# 5 位中至少 1 位命中；单位置 Top-8 覆盖 8/10 -> p=BY_MODEL_P -> 期望 1-(1-p)^5
# ---------------------------------------------------------------------------
BY_MODEL_P: float = 0.80
BY_MODEL_BASELINE: float = 1.0 - (1.0 - BY_MODEL_P) ** 5  # ≈ 0.99968

# ---------------------------------------------------------------------------
# 旋钮白名单（DirectionCard 只允许引用 K1~K5）
# ---------------------------------------------------------------------------
KNOB_WHITELIST: tuple[str, ...] = ("K1", "K2", "K3", "K4", "K5")

# 推理侧软偏置的「基线权重」（K1 六模型）。与 strategy_evaluator.define_strategies()
# 的 "default" 策略 model_weights 保持逐值一致（集中定义，避免散点漂移）。
# 软偏置只在该基线上叠加有界 delta；OFF 时偏置函数返回 None，predict 不收显式权重
# （沿用既有 applied_strategy_weights，行为零变化）。
DEFAULT_MODEL_WEIGHTS: dict[str, float] = {
    "stacking": 0.28,
    "hmm": 0.08,
    "copula": 0.08,
    "bsts": 0.14,
    "mamba": 0.16,
    "itransformer": 0.26,
}

# 模型键固定顺序（predict(model_weights=list) 要求顺序稳定）
MODEL_KEY_ORDER: tuple[str, ...] = (
    "stacking",
    "hmm",
    "copula",
    "bsts",
    "mamba",
    "itransformer",
)

# K5 训练侧样本权重乘子有界区间
K5_SAMPLE_WEIGHT_MIN: float = 0.80
K5_SAMPLE_WEIGHT_MAX: float = 1.25
# K5 训练窗口调整幅度上限（±15%）
K5_TRAIN_WINDOW_MAX_PCT: float = 0.15

# ---------------------------------------------------------------------------
# 强度档（L2_HARD_SET 本期禁用，hard_set_enabled 代码级恒 false）
# ---------------------------------------------------------------------------
STRENGTH_L0: str = "L0_OBSERVE"
STRENGTH_L1: str = "L1_SOFT_BIAS"
STRENGTH_L2: str = "L2_HARD_SET"

# ---------------------------------------------------------------------------
# 受控 thought_tags 词表（rationale.thought_tags 必须在此表内）
# ---------------------------------------------------------------------------
THOUGHT_TAGS: tuple[str, ...] = (
    "short_window_deviation",   # 短窗结构偏离
    "regime_persistence",       # 体制持续
    "direction_consensus",      # 方向一致性
    "kinetic_high_band",        # 动能高位带
    "changepoint_event",        # 变化点事件
    "polarization_memory",      # 偏振记忆性
    "knowledge_consensus_low_coverage",  # 知识共识低覆盖
    "iid_consistent_no_edge",   # 与 i.i.d. 一致、未达准入门
)

# ---------------------------------------------------------------------------
# 禁用词表（SG-07 措辞校验）：命中即拒收 / 报告构建失败
# ---------------------------------------------------------------------------
FORBIDDEN_WORDS: tuple[str, ...] = (
    "证伪",
    "判为噪声",
    "伪信号",
    "收手",
    "已证",
    "已证否",
    "已证实",
    "符合 i.i.d. 预期",
    "不可预测",
)

# ---------------------------------------------------------------------------
# 白名单放行句式（SG-07）：诚实报告固定句式，校验时必须通过
# ---------------------------------------------------------------------------
WHITELIST_PHRASE: str = "与 i.i.d. 检验基线一致：未显出可拒绝 i.i.d. 的证据"

# ---------------------------------------------------------------------------
# BELOW_GATE 固定呈现句式（SG-03 / 诚实报告）
# ---------------------------------------------------------------------------
BELOW_GATE_PHRASE: str = "未达准入门（不提权/不纳入可信集/不锐化）"

# ---------------------------------------------------------------------------
# 【ADR-01 / P0-2】最小可关心效应（SEA）注册真源 —— 客户预注册，禁在判定处硬编码
# ---------------------------------------------------------------------------
# SEA = 业务上「值得提权」的最小提升。ADR-01 的 power_sufficient := MDE_{power=0.8}(n) ≤ SEA。
# 判定侧 must 经 get_sea() 读取；签名不得内联 SEA 字面量默认值。
# 未注册的执行器 → 调用方须保守处理（不得出 NO_ACTIONABLE_EDGE）。
# 口径（客户 2026-10-14 拍板）：统一用「命中率绝对差(pp)」——门一为二项解析式；
#   门二标准化效应经经验 σ 还原为原始单位 MDE_2raw = 2.80·σ/√n_nonzero，两门同尺度可比。
# 初值 0.02（2pp），与 noninferiority_gate.DEFAULT_MARGIN 一致。
# 【ADR-D 2026-10-17】客户全权授权预注册 LBSC 5 供给执行器 @0.02
# （对齐 ADR-01 预注册纪律）。注册≠解锁：落地还须 mode∈{gray,enforce}
# （现被 supply_controller.load_supply_config 恒回退 shadow）
# + supply_controller 的 landing_enabled 双钥匙（默认 false）。
SEA_REGISTRY: dict[str, float] = {
    "experience_replay": 0.02,
    "regret": 0.02,
    "ensemble_weights": 0.02,
    "regime": 0.02,
    "orientation_head": 0.02,
    # —— LBSC 供给执行器（supply_contract.LBS_ACTUATORS）——
    "soft_bias": 0.02,
    "training_guidance": 0.02,
    "replay_weight": 0.02,
    "lr_schedule": 0.02,
    "freeze_auto_apply": 0.02,
    # —— OC 学习写回候选产物（2026-11-07 客户令「打通剩余两条断链」预注册；
    #     与 oc_learning_writeback.CANDIDATE_ARTIFACTS 一一对应，SEA 同 0.02 阈）——
    "strategy_combo_weights": 0.02,
    "best_hyperparams": 0.02,
    "best_feature_config": 0.02,
    "weight_set_recommendation": 0.02,
}


def get_sea(actuator: str) -> float | None:
    """返回该执行器的预注册 SEA；未注册返回 None（调用方须保守处理，不出 NO_ACTIONABLE_EDGE）。"""
    return SEA_REGISTRY.get(str(actuator))
