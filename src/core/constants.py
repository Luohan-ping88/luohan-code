#!/usr/bin/env python3
"""
PL5 审计收敛常量（2026-08-27 落地）

目的：集中本轮代码审计修复涉及的「审计关键魔法数字」，避免字面量在多处漂移、
形成隐性双源。仅收纳在本轮修复中被明确识别、且语义稳定可命名的常量。

设计纪律：
  - 不收纳「会随实验/配置变化的调参」——那些仍由 config / CONTRACT_LOCK 管理。
  - 不重复已在其他模块定义的常量：i.i.d. 数学基线 IID_BASELINE
    (top1=0.10/top3=0.30/top5=0.50/top8=0.80) 已在
    `src/core/feedback_learning.py::IID_BASELINE` 定义，此处不复制，避免双源。
    若未来需单一来源，再统一迁移到本模块并改两个引用点。
  - 全部为模块级纯字面量，导入零副作用（无 IO / 无 import 副作用）。
"""

# ── 反饥饿校正（enhanced_predictor 方案A+，见 predictor.py ~L2334）────
# itransformer 主导融合时系统性饿死特定数字；触发后再校正仅影响退化位，健康位零失真。
STACKING_MIN_PROB = 0.04    # 融合后某数字最低概率下限；低于此视为「饿死」
STACKING_MIN_RATIO = 0.30   # 最低/最高概率比下限；低于此视为分布过度倾斜

# ── 经验回放多部署护栏（experience_replay.merit_ledger）──────────────
# by_model 维度以「部署(预测期)」为独立样本单位计数；
# 达到该部署数才判 credible，恢复「跨多次部署真实战绩」的多重比较护栏。
MIN_DEPLOYMENTS = 3
DEFAULT_TOP_K = 8           # 默认 Top-k；零假设参照下 top8 命中率检验基线 = 0.80

# ── 影子赛道（Shadow Track）基础设施常量 ──────────────────────────────
# 范式：把「硬闸门 true/false」替换为「预测效用竞争」——检测器报阳性但被主张为伪信号时，
# 不预判决，开一条并行影子赛道做预测，与主张信号比较可靠性；预注册 + 多重比较校正。
# 全部 default OFF：只有 shadow_gate_registry 显式 enable 后才生效，不触碰生产主路径。
# 设计参数（FPR/功效/E[N]）由 scripts/validate_shadow_track_design.py 精确复算并断言。
SHADOW_HIT_TOP_K = 5            # 命中定义：前 N 位预测中须含开奖号
SHADOW_HIT_POSITIONS = 4        # 命中须覆盖的位数（前四位全中）
SHADOW_BASELINE_P0 = 0.5 ** 4  # 0.0625：前四位各在 Top-5 内（i.i.d. 伯努利基线）
SHADOW_LOOKS = (10, 20, 30)    # 组序贯 Look 点（累计期数）
SHADOW_CRIT_A05 = (3, 5, 5)    # α=0.050 档（并发 M=1）临界值：累计命中数
SHADOW_CRIT_A025 = (4, 5, 6)   # α=0.025 档（并发 M=2）临界值
SHADOW_CRIT_A01 = (5, 6, 6)    # α=0.010 档（并发 M=5）临界值
SHADOW_MAX_CONCURRENT_TRACKS = 5  # 单 site 最多 1 条在跑；全局并发上限（溢出排队）

# ── 融合默认权重（6 模型契约唯一真源，2026-11-14）─────────────────────
# 此前同一份权重在 4 处各写一份字面量，因各份归一化和都恰为 1.0，**单看任何一份都自洽**，
# 只有互相比对才暴露漂移（曾 hmm 0.10 vs 0.15、mamba 0.20 vs 0.15 各偏 5pp）：
#   enhanced_predictor.EnhancedPL5Predictor.DEFAULT_WEIGHTS  regret 失效时的兜底
#   online_regret_weights.DEFAULT_WEIGHTS                    阻尼收缩锚点 + 样本不足回退
#   adaptive/regime_router._IID_WEIGHTS                      IID 态建议权重（仅报告/不落生产）
#   self_learning._generate_strategy_suggestions 内的 base    策略建议的再平衡基准
# 现统一从此处取**副本**（dict(...)），禁止原地修改本常量。
# ⛔ 数值方向不是偏好：反向改到 hmm=0.10/mamba=0.20 实测 update_from_archive 的
#   dw_linf 由 7.710e-05 跳到 1.499e-02（194 倍）越过 decision_floor=1e-4 ⇒ 真的写盘
#   覆盖生产权重（hmm→0.13518、mamba→0.164246）。改动须先重跑 187 期影子回放
#   （命中率 0.7351 vs 均匀锚点 0.7297）并同步 results/regret_weights_contract_20261114.md。
FUSION_DEFAULT_WEIGHTS = {
    "stacking": 0.25,
    "hmm": 0.15,
    "copula": 0.15,
    "bsts": 0.10,
    "mamba": 0.15,
    "itransformer": 0.20,
}
