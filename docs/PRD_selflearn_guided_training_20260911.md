# PRD · 智能自学习为日循环主链提供训练/推理方向指导（增量）

- **文档 ID**：PRD_selflearn_guided_training_20260911
- **Language**：中文
- **Programming Language**：Python 3.12（沿用 F:\PL5 现有技术栈，不引入新框架）
- **Project Name**：`selflearn_guided_training`
- **作者 / 角色**：许清楚（Xu）· 产品经理
- **日期**：2026-09-11
- **状态**：待架构设计（客户已完全授权，过程不再征询）

---

## 0. 原始需求（客户逐字）

> 「关于训练推理阶段的智能自学习模型为主链任务提供建议和指导方向：智能自学习模型依据开奖数据变化的特征，为日循环主链提供基于策略化和思路的主要训练推理数据模式应用方向，这一点可能需对主链进行重大重构，客户已经完全授权软件开发团队，过程不需要再征得客户意见。」

**产品解读（一句话）**：把智能自学习子系统已有的「变化感知读数」从**只生成不消费**的悬挂状态，改造成一条**可落盘、可回滚、可被配对回测裁决**的结构化「方向卡」通道，让它对主链的训练与推理旋钮产生**有界、可观测、默认关闭**的方向指导。

---

## 1. 事实核实表（写 PRD 前实测，禁止拿记忆当现状）

核实时间 2026-09-11，一切以磁盘当前内容为准。

| # | 简报/记忆中的说法 | 实测结论 | 证据（文件:行） |
|---|---|---|---|
| 1 | `src/core/learning/self_learning.py` | ❌ **路径错误**。该目录仅有 `counterfactual_ledger.py` / `experience_replay.py`。自学习主体在 `src/core/self_learning.py` | `src/core/self_learning.py`（存在）；`src/core/learning/` 仅 2 文件 |
| 2 | `src/core/*/research_to_training_bridge.py` | ❌ **路径错误**，实际在 `src/research/research_to_training_bridge.py` | `src/research/research_to_training_bridge.py:73,139` |
| 3 | `_apply_strategy_config()` 是空壳待补全 | ✅ **简报正确（已补全）**：现真正写入 `model_weights` + `ensemble_method` + `feature_selection` 三维度；接线于 L558 / L955 | `src/core/strategy_evaluator.py:624-644` |
| 4 | 第 1~13 类建议存在 | ✅ **已核实**，13 类聚合于 `generate_structured_suggestions`，L1858-1872 合并 | `src/core/self_learning.py:1792-1898` |
| 5 | 第 13 类 `local_state_kinetics` 永不 auto_apply | ✅ **已核实**（源码注释 + 无落地分支） | `src/core/self_learning.py:1852-1856, 2641` |
| 6 | `NO_EDGE` 常量值不可改 | ⚠️ **已过期**。2026-09-10 已重命名 `NO_EDGE` → `BELOW_GATE`，新常量 `VERDICT_BELOW_GATE="BELOW_GATE"`，并提供 `normalize_verdict()` 历史兼容层（裸值 / 带括号历史值均归一） | `src/core/adaptive/signal_gate.py:52-85` |
| 7 | 影子赛道 / 平台总线默认全 OFF | ⚠️ **部分不符**。`platform_bus.research_lock_enabled=true`、`kg_loop_enabled=true`、`signal_gate.enabled=true`、`horizon_drift.enabled=true` 均**已开启** | `config/scheduler_config_v8.json:113-167` |
| 8 | `retrieve_for_self_learning()` 未接生产决策 | ✅ **已核实为悬挂**：仅被 `scripts/test_tech_collection_retrieval.py` 与文档引用，`src/` 生产代码零调用 | `src/core/knowledge_graph.py:702`；全库 grep 无生产调用 |
| 9 | 特征契约锁定 + 运行时校验 | ✅ **已核实** `set(feature_names)==set(self.feature_cols)` 校验存在 | `src/core/models/enhanced_predictor.py:1789, 1803` |
| 10 | 无前缀不变性 / 禁止复用全量行 | ✅ **已核实**且已在代码注释中被列为「禁止复活」 | `src/core/strategy_evaluator.py:662-669, 688-690` |
| 11 | `feature_strategy_manifest.json` 有消费方 | ❌ **未核实到消费方**：`emit_training_manifests` 产出后，`src/` 内无任何读取该 manifest 的生产代码（仅 `continuous_review.py:97` 文档字符串提及形态） | `src/research/research_to_training_bridge.py:39,109` |

### 1.1 关键缺口实测（本 PRD 的存在理由）

`apply_suggestion()` 中**有落地分支**的建议类别只有 4 个；其余「变化感知器」类**只生成、只落 `models/suggestion_history.json`，对训练/推理零影响**。

| 建议类别 | 类号 | 有落地通道？ | 落地目标 | 证据 |
|---|---|---|---|---|
| `ensemble_weights` | 4 | ✅ | `logs/applied_strategy_weights.json` → `apply_strategy_weights` | `self_learning.py:3433-3470` |
| `feature_action` | 5 | ✅ | `logs/feature_policy.json` → `engineer` | `self_learning.py:3479` |
| `fusion_action` | 6 | ✅ | 落地分支存在 | `self_learning.py:3529` |
| `experience_replay` | 8 | ✅ | 落地分支存在 | `self_learning.py:3588` |
| `short_window_break` | 7 | ❌ **悬挂** | 无 | `apply_suggestion` 无 `cat` 分支 |
| `changepoint_insight` | 9 | ❌ **悬挂** | 无 | 同上 |
| `polarization_state` | 10 | ❌ **悬挂** | 无 | 同上 |
| `direction_arbiter` | 11 | ❌ **悬挂** | 无 | 同上 |
| `regime_exploiter` | 12 | ❌ **悬挂** | 无 | 同上 |
| `local_state_kinetics` | 13 | ❌ 设计即只读 | 无（合规，非缺陷） | `self_learning.py:2641` |
| 参数/模型类 8 种 | 1~3 | ⚠️ 仅限 6 个超参键 | `_PARAM_KEY_MAP` → `model_config.yaml` | `self_learning.py:3646-3653` |

> **结论**：**5 类感知建议（7/9/10/11/12）是纯悬挂能力**——客户诉求「自学习为主链提供训练推理方向指导」目前在代码层**没有任何实现通道**。本 PRD 就是补这条通道。

### 1.2 追加核实（2026-09-11 二轮，对应 team-lead 第三批补充）

| # | 待核实项 | 实测结论 | 证据 |
|---|---|---|---|
| 12 | `by_model` 命中定义 | ✅ **确认为「5 位中至少 1 位命中」**：`hits+=本部署是否至少命中 1 位置`，按**部署**计数。该指标 i.i.d. 期望 = `1-(1-p)^5`；p=0.8（单位置 Top-8 覆盖 10 选 8）→ **0.99968** | `src/core/learning/experience_replay.py:373-399` |
| 13 | 门控基准 0.80 | ✅ **确认为量纲错配**：`sync_experience_replay_policy(baseline=0.80)`，0.80 是**单位置单 digit** Top-8 基线，与「5 位并集」指标不同量纲 | `experience_replay.py:490-492, 513, 518` |
| 14 | Wilson 点火点 | ✅ **独立复算吻合**：`_wilson`(z=1.96) 下，n=11→lower **0.7412**｜n=15→**0.7961**｜n=16→**0.8064 > 0.80 点火** | `experience_replay.py:83-91` 复算；与 `logs/experience_replay/merit_ledger.json:249` 的 0.7412 逐位吻合 |
| 15 | 当前台账状态 | ✅ **确认**：六模型全部 `deployments=11, hits=11, credible=true, wilson_upper=1.0`（`min_deployments=3` 早已满足）→ **再约 5 个周期即 n=16 点火** | `merit_ledger.json:244-266` |
| 16 | `degrade` 结构性永不触发 | ✅ **确认**：`degrade` 需 `wilson_upper < 0.80`，而该指标期望≈1.0（实测 upper=1.0）→ **单向偏置，结构上永不触发** | `experience_replay.py:518`；`merit_ledger.json:250` |
| 17 | 推理侧融合权重出口已被抢占 | ✅ **确认**：段 3（自学习权重，`enhanced_predictor.py:1929-1947`）→ `apply_strategy_weights()` 置 `_strategy_weights`；`predict()` 中 `elif self._strategy_weights is not None`（`:2319`）**短路** → 段 4（经验回放，`:1951-1996` 写 `self.weights`）的结果**根本不会被读到** | `enhanced_predictor.py:1929-1947, 2315-2321, 1951-1996, 2340` |
| 18 | 存在"不改全局状态"的推理侧通道 | ✅ **确认**：`predict()` 有显式 `model_weights` / `ensemble_method_override` 参数（`:2074-2075`），且 `model_weights is not None` 时**跳过** `_apply_dynamic_weights_if_enabled()`（`:2081-2082`）→ 天然可 A/B | `enhanced_predictor.py:2065-2082` |
| 19 | 训练侧注入点 | ✅ **确认**：`auto_scheduler_v8.py:2749-2752` = 「超参/训练配置已定（`mc`）、训练未开始」的窗口 | `auto_scheduler_v8.py:2747-2752` |
| 20 | `contract_failure` 拦截覆盖 | ✅ **确认缺口**：全库仅 **2 处**检查（`:4997` final / `:5421` pre_sale）；`prediction_preview`（`:6454` 调 predict）**无检查** | `auto_scheduler_v8.py` grep `contract_failure` 仅 2 命中 |
| 21 | 旧预测回退行为 | ✅ **确认**：`predict()` 异常 → `prediction_cache.get_latest()` 返回**上一期**预测，`:2764` 才置 `contract_failure` | `enhanced_predictor.py:2757-2773` |

---

## 2. 核心概念定义（本 PRD 最关键部分）

需求原文抽象，此节把它翻译成**可执行、可测试**的产品语义。三个术语一一落定。

### 2.1 「开奖数据变化的特征」= 状态签名 StateSignature

**它不是 171 列生产特征**（那是模型输入契约，锁定不动）。它是**当期状态的描述子集合**，由主链**已有的感知模块**产出，只回答「现在处于什么状态」，不回答「下一期是什么」。

| 维度 | 来源模块（已核实存在） | 读数示例 | 语义 |
|---|---|---|---|
| 短窗结构偏离 | `StructuralBreakMonitor` → 第 7 类 | 10 期窗内某位置 digit 频率对均匀的偏离方向/幅度 | 长期均匀 ≠ 短期均匀 |
| 变化点事件 | `changepoint_ledger` → 第 9 类 | 位置级 open_events、breakthrough_candidates | 事件级台账 |
| 偏振状态 | `polarization_state.json`（Layer D: D3 记忆 / D4 回复力） → 第 10 类 | `vr_q10` / `hurst` / `memory` | 记忆性与回复力 |
| 方向裁决 | `direction_arbiter.json`（D2 三方向） → 第 11 类 | 三方向 verdict | 方向一致性 |
| 体制状态 | `regime_exploiter.json`（D5，门控休眠） → 第 12 类 | regime state | 体制切换 |
| 局部条件动能 | `src/core/analysis/local_state_kinetics.py` → 第 13 类 | `parity`/`size` 连长档、动能分位 `percentile_rank`、波动带 `band_of`、`forward_ratio` | **条件类比**，只测波动范围 |
| 多视界漂移 | `horizon_drift`（config `enabled=true`） | short/medium/long/ultra 分布漂移量 | 视界一致性 |
| 一致性快照 | `knowledge_graph.retrieve_for_self_learning()`（当前悬挂） | 逐位 `consensus_8code` / consistency / coverage | O(1) 只读上下文 |

**StateSignature 契约（硬约束）**

| 约束 | 内容 | 验收方式 |
|---|---|---|
| S-1 因果闭合 | 签名在期 `t` 的取值只允许依赖 `df.iloc[:t]`（**不含 t**） | 契约测试：`sig(df[:t])` 与 `sig(df[:N])[t]` 不得混用；只允许前缀式计算 |
| S-2 无前视 | **禁止**从全量特征矩阵取第 `i` 行复用（已实测 k=260 时 108/1695 列不一致，max_abs_diff 25.7） | 见 SG-06 |
| S-3 只读 | 计算 StateSignature 不得写任何生产 pkl / 不得改 171 列契约 | 代码审查 + 契约测试 |
| S-4 可序列化 | 必须能完整序列化为 JSON（含来源模块、生成时刻、数据指纹） | schema 校验 |

### 2.2 「训练推理数据模式应用方向」= 方向卡 DirectionCard

**「应用方向」= 对主链既有可调旋钮的一个有界取值建议 + 证据 + 强度 + 有效期。**
它**不是**新特征、**不是**新模型、**不是**新预测。

#### 2.2.1 可作用旋钮白名单（只允许作用于已存在且已核实接线的旋钮）

| 旋钮 ID | 旋钮 | 取值域 | 现有落地通道（已核实） | 影响阶段 | 本 PRD |
|---|---|---|---|---|---|
| `K1` | `model_weights`（6 模型融合权重） | 6 维单纯形 | `logs/applied_strategy_weights.json` → `enhanced_predictor.apply_strategy_weights` (`enhanced_predictor.py:3088`) | 推理 | P0 只读 / P1 软偏置 |
| `K2` | `ensemble_method` | `weighted_average` \| `voting` | `apply_strategy_weights` (`:3128`) | 推理 | P0 只读 / P1 软偏置 |
| `K3` | `feature_selection` | `all` \| `rfe` | `apply_strategy_weights` (`:3137`) + 抽取阶段 `feat_setup` | 训练+推理 | P0 只读 / P1 软偏置 |
| `K4` | 超参锁（白名单 9 键） | `_ALLOWED_HP_KEYS` | `research_lock` → `mc.set()` (`auto_scheduler_v8.py:2570-2583`) | 训练 | P1（复用现有闸门） |
| `K5` | 训练样本权重 / 训练窗口 | 有界 | ❌ **当前无通道** | 训练 | P1 新建（默认 OFF） |
| `K6` | 预测锐化 / top-k 选择性输出 | 有界 | `signal_gate` 现有闸门 | 推理 | **P2，不在本期** |

> ⛔ **旋钮白名单是硬约束**：DirectionCard 只能引用 `K1~K5`。引用白名单外旋钮的卡必须被 schema 校验拒绝并记入台账，**不得静默丢弃**。

> ⛔ **推理侧融合权重出口已被占满，本期不得复用**（实测：段 3 自学习权重 `enhanced_predictor.py:1929-1947` 经 `apply_strategy_weights()` 置 `_strategy_weights`，而 `predict()` 的 `elif self._strategy_weights is not None`（`:2319`）**短路** → 段 4 经验回放写入的 `self.weights`（`:1951-1996`）**根本不会被读到**，详见 §6.0）。
> 故 **K1/K2/K3 的推理侧落地只允许走 `predict()` 显式传参**（`model_weights` / `ensemble_method_override`，`:2074-2075`；`model_weights is not None` 时自动跳过动态权重叠加 `:2081-2082`），**禁止**再写 `_strategy_weights` / `self.weights` 等全局状态。

#### 2.2.2 DirectionCard 字段（产品级 schema，字段名由架构师定稿）

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `card_id` | str | ✅ | 稳定 ID（可去重、可 JOIN 战绩） |
| `generated_at` | ISO8601 | ✅ | 生成时刻 |
| `data_fingerprint` | str | ✅ | 依据的数据前缀指纹（用于无前视审计） |
| `state_signature` | obj | ✅ | 见 2.1，含各感知源读数 |
| `knob` | enum | ✅ | `K1`…`K5`，白名单外拒收 |
| `direction` | obj | ✅ | 建议取值或**偏置方向+幅度**（如 `{"stacking": +0.03, "hmm": -0.03}`） |
| `strength` | enum | ✅ | `L0_OBSERVE` \| `L1_SOFT_BIAS` \| `L2_HARD_SET`（L2 本期禁用） |
| `bound` | float | ✅ | 该卡实际占用的偏置预算（‖Δ‖₁） |
| `gate_verdict` | enum | ✅ | `EDGE_DETECTED` \| `BELOW_GATE`（须经 `normalize_verdict()`） |
| `evidence` | obj | ✅ | walk-forward 配对差值、p_perm、FDR q、样本量 n、置换轮数 |
| `rationale` | obj | ✅ | 见 2.3（`thought_tags` / `evidence_refs` / `counter_evidence`） |
| `valid_until` | ISO8601 | ✅ | 有效期（过期即失效，不得沉淀为永久偏置） |
| `applied` | bool | ✅ | 是否真的落地（未落地也必须留卡） |
| `rollback_token` | str | ✅ | 一键回滚句柄 |

#### 2.2.3 「如何影响训练与推理」——强度三档（**产品最核心决策**）

| 档 | 名称 | 对主链的作用 | 准入前提 | 默认 | 回滚 |
|---|---|---|---|---|---|
| **L0** | `OBSERVE` 只读建议 | **零影响**。仅落盘台账 + 进 `send_report` 章节 + 进知识简报 | 无（永远允许产出） | **ON** | 无需（本就无影响） |
| **L1** | `SOFT_BIAS` 有界软偏置 | 对 `K1~K5` 施加**有界**偏置：单卡 ‖Δ‖₁ ≤ `ε_card`（默认 0.05），单周期全卡合计 ≤ `ε_cycle`（默认 0.10）；`K2/K3` 为离散旋钮，软偏置表现为「同分时倾向该取值」，不得直接翻转 | 必须 `gate_verdict == EDGE_DETECTED`（walk-forward 配对 + FDR-BH + 置换双门） | **OFF** | 单周期回滚（下一轮 22:00 自动失效，除非重新过闸门） |
| **L2** | `HARD_SET` 硬覆盖 | 直接设定旋钮取值 | — | **OFF 且本期不实现** | — |

**默认产品决策**：本期只交付 **L0 全量 + L1 通道就绪但开关 OFF**。理由：L0 已经 100% 满足「为主链提供建议和指导方向」的字面诉求且零生产风险；L1 让指导**真的可作用**，但必须先积累闸门证据才允许开启。**L2 不做**（见 §6）。

### 2.3 「策略化和思路」

两层，必须分开，不得混淆。

| 层 | 名称 | 定义 | 机器可读？ | 参与数值计算？ | 验收 |
|---|---|---|---|---|---|
| **策略化** | strategy-ization | 把 StateSignature 映射为**已注册策略对象**：DirectionCard 必须能被转成一个可命名策略（复用 step9 `define_strategies` 的策略体系），从而被 `strategy_evaluator._apply_strategy_config()`（已核实可用，`:624`）在 held-out 窗口上**配对回测**出与 baseline 的差值 | ✅ | ✅ | 每张 L1 候选卡必须有 `strategy_name`，且能被 `evaluate_strategy` 跑出 `overall` 指标 |
| **思路** | rationale | `thought_tags`（受控词表，如 `short_window_deviation` / `regime_persistence` / `direction_consensus` / `kinetic_high_band`）+ `evidence_refs`（指向具体台账行）+ `counter_evidence`（反证，必填，可为「无」） | ✅ | ❌ **绝不参与数值** | schema 校验：`thought_tags` 必须在受控词表内；`counter_evidence` 字段不得缺失 |

> **为什么必须要 `counter_evidence`**：诚实报告纪律要求同时呈现「支持」与「不支持」的读数，避免报告变成单边叙事。

### 2.4 语义边界：什么**不是**指导（评估范式铁律的产品化）

| 铁律 | 产品化表述 | 违规示例（禁止出现在任何 DirectionCard / 报告中） |
|---|---|---|
| L1 不否决 | `BELOW_GATE` **只能**读作「未达准入门（不提权、不纳入可信集、不锐化）」 | ❌「该信号=噪声」「伪信号」「不可预测」「已证否」 |
| L2 不回溯裁决 | 全局 FDR/置换/walk-forward **只作准入闸门**，不得回溯否决当前局部模式 | ❌「历史检验已排除该模式」 |
| L3 回溯只测波动范围 | 历史对照 = 同状态签名的**条件类比** → 条件分布 + 极值 + 波动带 + 当前分位，回答「当下动能是否仍具延续条件」 | ❌「历史上该模式无法预测」 |
| i.i.d. 用途 | i.i.d. 仅作**近期表现效验基线**，**禁止**作推理硬顶、**禁止**否决任何判据/架构/特征 | ❌「符合 i.i.d. 预期，故不必优化」 |
| 措辞 | 只用证据型措辞：「与 i.i.d. 检验基线一致：未显出可拒绝 i.i.d. 的证据」 | ❌「已证 / 已证否 / 已证实 / 符合 i.i.d. 预期 / 收手」 |

---

## 3. 产品目标

**一句话**：让智能自学习的「变化感知」不再悬空，而是以**有界、可观测、可回滚、可被配对回测裁决**的方向卡形式，为日循环主链的训练与推理旋钮提供方向指导。

| # | 目标 | 可验证判据 |
|---|---|---|
| G1 | **指导可观测** | 每个周期产出的每一张 DirectionCard（含**未落地**的）都必须落盘到台账并可被 `send_report` 呈现；抽查任一周期，台账卡数 == 报告呈现卡数 |
| G2 | **指导可回滚** | 所有 L1 能力默认 OFF；开启后任一 `card_id` 可凭 `rollback_token` 在 1 步内撤回，且下一周期 22:00 自动失效（不沉淀永久偏置） |
| G3 | **指导之无效性可被证伪** | 每张卡的采纳/未采纳都进反事实台账，可与真实开奖战绩 JOIN，用配对差值 + RDD 检验「这条指导是否真的带来增益」；**允许结论是「未达准入门」** |
| G4 | **零生产中断** | 改造只改 `.py` 与新增 JSON 台账；默认下一周期 22:00 生效；171 列特征契约 `set(feature_names)==set(feature_cols)` 校验持续通过；不触碰运行中进程读写的 pkl |
| G5 | **零前视偏差** | 契约测试证明 StateSignature 与 DirectionCard 的每个字段只依赖 `df.iloc[:t]`；禁止复用全量特征矩阵行 |
| G6 | **成本受控** | 新增常驻内存 ≤ 80MB；日循环总时长增量 ≤ 8 分钟（相对 5h45m 基线 ≤ +2.3%） |

---

## 4. 用户故事

客户 = 单人运维 + ML 工程师，长期维护 24/7 自愈生产系统。

| # | 用户故事 | 满足的需求 |
|---|---|---|
| U1 | 作为运维工程师，我想**每天早上在报告里看到「系统今天认为该往哪个方向调」以及它的证据和反证**，这样我能在 5 分钟内判断要不要人工介入 | SG-03 |
| U2 | 作为 ML 工程师，我想知道**哪些感知读数根本没有影响过任何东西**，这样我不会误以为系统在「自适应」而实际上它只是在写日志 | SG-05 + §1.1 |
| U3 | 作为 ML 工程师，我想让**同一张方向卡能被 held-out walk-forward 配对回测**，这样我看到的增益是配对差值而不是重训随机噪声 | SG-10 / SG-11 |
| U4 | 作为运维工程师，我想让所有新能力**默认关闭**，我自己决定何时开、开哪一档，并且**一步能关回去** | SG-04 / SG-12 |
| U5 | 作为 ML 工程师，我想让「未达准入门」的方向卡**照样留在台账里**而不是被丢弃，这样我以后能回来检验它 | SG-02 / SG-15 |
| U6 | 作为 ML 工程师，我**绝不接受**报告里出现「该信号是噪声/伪信号/已证否」这类定性否决措辞，因为那是把闸门当真伪裁决 | SG-07 |
| U7 | 作为运维工程师，我需要确认这套东西**不会把 7907MB 内存吃满、不会把日循环拖到早上 8 点还没跑完** | SG-16 |
| U8 | 作为 ML 工程师，我想让知识图谱的 O(1) 上下文快照**真的被自学习用上**，而不是只有一个测试脚本在调它 | SG-14 |

---

## 5. 需求池

优先级：**P0 = 必须有（最小闭环）** / **P1 = 应该有（准入闸门与软偏置）** / **P2 = 可以有**。
风险等级：**高**（触碰生产推理路径） / **中**（新增旁路，默认 OFF） / **低**（纯只读/纯落盘）。

### 5.1 P0 —— 自学习产出 → 训练/推理方向指导的最小闭环（**不改主链结构**）

> P0 的全部产出都是 **L0_OBSERVE**：只读、只落盘、只进报告。**P0 完成后主链数值行为必须与改造前逐位一致（bit-level 可比）。**

| ID | 描述 | 验收标准（QA 可直接写用例） | 风险 |
|---|---|---|---|
| **SG-01** | 新增 **StateSignature 聚合器**：只读汇聚 §2.1 的 8 类感知读数为单一 JSON 状态签名；缺源时留白（写 `null` + `missing_reason`），**不得伪造** | ① 给定某周期已有台账，聚合器输出含全部 8 个 source 键；缺失源的值为 `null` 且 `missing_reason` 非空。② 聚合器不写任何 `.pkl`、不改 `model_config.yaml`（用文件 mtime 断言）。③ 单次调用耗时 < 5s | 低 |
| **SG-02** | 新增 **DirectionCard 产出器 + 台账**（`logs/direction_cards/<date>.jsonl` + 汇总 `logs/direction_cards_latest.json`），字段见 §2.2.2；**未落地的卡同样必须留档** | ① schema 校验：13 个必填字段缺一即拒收并记 `rejected` 行。② `knob` 不在 `K1~K5` 白名单时拒收且台账留 `rejected` 记录（不得静默丢弃）。③ 同 `card_id` 重复产出只保留一条（内容级去重）。④ 原子写（复用 `src/core/utils/atomic_io.atomic_write_json`），进程中途 kill 不产生半截 JSON | 低 |
| **SG-03** | **方向卡进 `send_report`** 新增章节：逐位呈现「当前状态签名 / 建议方向 / 强度档 / 闸门结论 / 证据 / 反证 / 有效期」 | ① 报告章节卡数 == 当日台账 `accepted` 卡数。② 每张卡必须同时呈现 `evidence` 与 `counter_evidence`。③ `gate_verdict=BELOW_GATE` 的卡呈现文案必须为「未达准入门（不提权/不纳入可信集/不锐化）」句式 | 低 |
| **SG-04** | **开关与守卫**：新增 config 节（建议 `direction_guidance`），`observe_enabled` 默认 `true`，`soft_bias_enabled` 默认 `false`，`hard_set_enabled` 恒为 `false` 且**代码级拒绝置 true** | ① 全新 checkout 后不改配置，`soft_bias_enabled==false`。② 手工把 `hard_set_enabled` 改成 `true`，启动时必须告警并强制回退 `false`（不得生效）。③ `observe_enabled=false` 时 SG-01~03 完全不执行且不报错 | 中 |
| **SG-05** | **修复 5 类悬挂感知建议的消费缺口**：`short_window_break`(7) / `changepoint_insight`(9) / `polarization_state`(10) / `direction_arbiter`(11) / `regime_exploiter`(12) 全部接入 DirectionCard 产出（L0 档）。第 13 类 `local_state_kinetics` 也接入，但**强制钉死 L0，永不可升档** | ① 给定这 5 类各有 ≥1 条 pending 建议的 `suggestion_history.json`，运行后台账出现对应 `state_signature.source` 的卡。② 第 13 类产出的卡 `strength` 恒为 `L0_OBSERVE`；即使 `soft_bias_enabled=true` 也不得升档（负向用例必须失败于校验而非静默升档）。③ 改造后 `apply_suggestion()` 对这 6 类的行为不变（仍无参数写入） | 中 |
| **SG-06** | **无前视自证契约测试**：证明 StateSignature / DirectionCard 每个数值字段只依赖 `df.iloc[:t]` | ① 对同一 `t`，`build_signature(df[:t])` 与 `build_signature(df[:t+50])` 截到 `t` 的结果必须**逐字段相等**（浮点 `atol=1e-9`）。② 显式负向用例：任何从全量矩阵取第 `i` 行的实现必须使该测试**失败**（即测试对前视敏感）。③ 至少覆盖 `t ∈ {260, 600, 1200}` 三点 | 高（正确性） |
| **SG-07** | **术语/措辞校验器**：对 DirectionCard 的 `rationale`、报告章节文案做禁用词扫描 | ① 禁用词表至少含：`证伪`/`判为噪声`/`伪信号`/`收手`/`已证`/`已证否`/`已证实`/`符合 i.i.d. 预期`/`不可预测`。② 命中禁用词 → 该卡拒收 + 台账记 `rejected(wording)`；报告构建阶段命中 → 构建失败并告警（不得带病发出）。③ 白名单句式「与 i.i.d. 检验基线一致：未显出可拒绝 i.i.d. 的证据」必须通过 | 低 |
| **SG-08** | **`BELOW_GATE` 归一化强制**：本项新增代码中所有 verdict 判定必须经 `normalize_verdict()`；新代码一律写 `VERDICT_BELOW_GATE`，**不得**新增裸字符串 `"NO_EDGE"`；历史落盘裸值与存档键**不改写** | ① 静态扫描：新增文件中不出现字面量 `"NO_EDGE"`。② 喂入历史裸值 `"NO_EDGE"` 与 `"NO_EDGE (consistent with i.i.d.)"`，判定结果均等于 `VERDICT_BELOW_GATE`。③ 已落盘 state 文件与历史存档键在改造前后逐字节一致 | 高（兼容性） |
| **SG-09** | **P0 行为零变化回归**：P0 全部合入后，在 `soft_bias_enabled=false` 下主链数值输出与改造前一致 | ① 固定随机种子跑一轮 dry-run，`final_prediction` 的逐位 top-8 与改造前**完全一致**。② `set(feature_names)==set(self.feature_cols)` 校验通过。③ 日循环 16 步全部 SUCCESS，无新增异常 | 高 |
| **SG-17** | 🔴 **修复经验回放 `by_model` 基线量纲错配**（缺陷修复，**不是换判据**）：该维度命中定义为「5 位中至少 1 位命中」（i.i.d. 期望 `1-(1-p)^5`≈0.99968），门控却用单位置基线 `0.80`（`experience_replay.py:492`）→ **两个不同量纲的概率被放在一起比较**。实测 n=16 全胜时 `wilson_lower=0.8064 > 0.80` **点火**；当前台账六模型已 n=11 **再约 5 个周期即触发**，届时第 8 类会在纯 i.i.d. 下产出「经验证据支持提权」的伪结论 | 见下方 SG-17 验收细则（7 条） | 中 |
| **SG-18** | **`prediction_preview` 补 `contract_failure` 拦截**：`predict()` 异常会 fallback 到 `prediction_cache.get_latest()` 返回**上一期旧预测**（`enhanced_predictor.py:2757-2764`），而全库仅 final(`:4997`)/pre_sale(`:5421`) 两处有拦截，**preview（`:6454`）没有** → 本期新能力若污染预测路径，preview 会**静默吃下旧预测** | 见下方 SG-18 验收细则（4 条） | 中 |

##### SG-17 验收细则（定稿）

> ⚠️ **定性前提**：修正「量纲错配」是**缺陷修复**——两个不同定义的概率被放在一起比较。**这不等同于更换判据**；后者按铁律须过 walk-forward 配对 + FDR/置换双门。
> **不能借铁律回避修 bug，也不能借修 bug 之名擅自换判据。**

| # | 验收标准 |
|---|---|
| 1 | **口径对齐**：`by_model` 维度门控基准**不得再硬编码 0.80**。须显式记录该维度命中定义与基线口径（`baseline_scope`），基线按同量纲 i.i.d. 期望计算 `1-(1-p)^5`（p = 单位置 Top-8 覆盖率，默认 0.80 可配置）；`boost`(`:513`) 与 `degrade`(`:518`) 判定**同步**使用同口径基线 |
| 2 | **负向用例（核心）**：构造 `by_model` 的 n=16 全胜（hits=16）战绩，修复后 `sync_experience_replay_policy()` 产出的 `decisions` 中**不得**出现 `action="boost"` |
| 3 | **单调性回归基线**：把 n=11→`0.7412`／n=15→`0.7961`／n=16→`0.8064` 三条 `wilson_lower` 作为断言写入测试，防止基线口径再次漂移 |
| 4 | **`degrade` 单向偏置必须显式处置**：要么给出该维度 i.i.d. 期望下**可达**的触发条件并证明，要么在代码/台账中显式声明 `by_model` 不适用 degrade 并写明理由 + 落盘 `degrade_not_applicable_reason`。**不得**保留「结构上永不触发」的静默分支 |
| 5 | **巧合保护转为必然**：六模型战绩相同时（`deployments`/`hits` 全等），落地净偏置必须为 0 —— 修复后 `self.weights` 与修复前**逐项相等**（不依赖「`_adj` 相同 + 归一化后巧合抵消」） |
| 6 | **判据结构不变**：diff **不得**修改 `experience_replay.py:505-523` 的 `if/elif` 判定结构本身（只改基线口径取值与来源）。以 git diff + 代码审查断言 |
| 7 | **可解释留痕**：修复后 `merit_ledger` 须记录 `baseline_scope` 与 `baseline_value`，使历史存档可解释；**历史存档键与已落盘 state 文件不改写** |

##### SG-18 验收细则（定稿）

| # | 验收标准 |
|---|---|
| 1 | 在 `prediction_preview`（`auto_scheduler_v8.py:6454` 调 `predict()` 之后）补 `getattr(predictor, "contract_failure", False)` 检查，与 `:4997`/`:5421` **同构**；命中时**不得**把结果写入 preview 产物、**不得**记为成功预测，须告警并标记该步降级（**非阻断**主链） |
| 2 | **负向用例**：注入使 `predict()` 抛异常的故障（mock 异常），preview **不得**返回 `prediction_cache.get_latest()` 的旧预测内容；断言 preview 产物为空或已标记 `contract_failure` |
| 3 | **三处一致性**：final(`:4997`)／pre_sale(`:5421`)／preview(新增) 三处拦截逻辑与告警文本一致——参数化测试，同一份 fixture 跑三处 |
| 4 | **不改回退行为本身**：**不得**改动 `enhanced_predictor.py:2757-2768` 的缓存回退逻辑（只在消费侧加拦截） |

> **为什么 SG-18 定为 P0**：它是 SG-12（L1 软偏置触碰推理路径）的**前置安全网**。本 PRD 新增能力是第一个可能主动污染预测路径的调用方，缺此拦截则「silent 旧预测」会被记为成功。

### 5.2 P1 —— 准入闸门 + 有界软偏置（让指导真的可作用）

| ID | 描述 | 验收标准 | 风险 |
|---|---|---|---|
| **SG-10** | **DirectionCard → 策略对象注册**：每张 L1 候选卡可转为一个具名策略（复用 step9 `define_strategies` 体系），使其能被 `strategy_evaluator.evaluate_strategy()` 在 held-out 窗口回测；复用已核实可用的 `_apply_strategy_config()`（`strategy_evaluator.py:624`） | ① 任一 L1 候选卡能产出 `strategy_name` 并被 `evaluate_strategy` 跑出 `overall.top8_accuracy`。② 回测必须走 `_get_prefix_feature_row()` 前缀记忆化路径，**不得**复用全量特征矩阵行（代码审查 + SG-06 测试）。③ 与 baseline 策略**同窗口配对**，输出配对差值而非绝对命中率 | 高 |
| **SG-11** | **准入闸门裁决**：walk-forward 配对差值 + FDR-BH + 置换零分布双门；产出 `gate_verdict ∈ {EDGE_DETECTED, BELOW_GATE}` 与完整 `evidence`（配对差值、`p_perm`、FDR `q`、`n`、`n_perm`、seed） | ① `evidence` 六个字段齐全，缺一即 `gate_verdict` 强制 `BELOW_GATE`（**不得**因证据缺失而放行）。② 置换轮数 ≥ 200、`n ≥ 50`，不足则 `BELOW_GATE` 并写 `insufficient_sample`。③ **闸门只裁准入**：台账中不得出现对该卡的真伪定性字段（schema 层禁止 `is_noise` / `falsified` 一类键） | 高 |
| **SG-12** | **L1 SOFT_BIAS 有界落地**：仅 `gate_verdict==EDGE_DETECTED` 且 `soft_bias_enabled=true` 时，对 `K1~K3` 施加有界偏置；`K1` 单卡 ‖Δw‖₁ ≤ `ε_card`(0.05)、单周期合计 ≤ `ε_cycle`(0.10)；`K2/K3` 离散旋钮只允许「同分倾向」，不得直接翻转；落地写 `logs/applied_strategy_weights.json`（复用已有通道），偏置**单周期失效** | ① 构造 3 张卡合计请求 ‖Δ‖₁=0.25 → 实际落地被裁剪到 0.10，且台账记录裁剪量。② 落地后权重仍归一（`sum==1±1e-9`）且非负。③ 下一周期若卡未重新过闸门，`applied_strategy_weights.json` 自动回到无偏置基线（断言 mtime 更新且内容为基线）。④ `rollback_token` 一步撤回后，预测器下一次 `predict` 读到基线权重 | 高 |
| **SG-13** | **训练侧旋钮 K5 通道（新建，默认 OFF）**：样本权重 / 训练窗口建议的落地通道；有界（样本权重乘子 ∈ [0.8, 1.25]，训练窗口调整 ≤ ±15%） | ① 默认 OFF 时训练输入与改造前逐样本一致。② 开启后越界请求被裁剪并记账。③ 不得绕过 `_ALLOWED_HP_KEYS` 白名单去改超参（`K4` 仍走 `research_lock`） | 高 |
| **SG-14** | **接入 `knowledge_graph.retrieve_for_self_learning()`**（当前悬挂，`knowledge_graph.py:702`）作为 DirectionCard 的 `evidence_refs` 上下文来源；保持只读、O(1) 主键直查 | ① 生产代码出现真实调用（不再只有 `scripts/test_tech_collection_retrieval.py`）。② 调用为纯只读：调用前后知识图谱文件字节一致。③ 快照缺键时留白不报错 | 中 |
| **SG-15** | **反事实台账扩展**：方向卡的采纳/未采纳**均**记账（复用 `src/core/learning/counterfactual_ledger.py`），含当时生效阈值快照，可与真实开奖战绩 JOIN 做 RDD | ① 一轮内 N 张卡 → 台账新增 N 条决策记录（含 `skipped`）。② 记录含 `ε_card`/`ε_cycle`/闸门阈值快照。③ 提供一条 JOIN 查询脚本，能输出「采纳组 vs 未采纳组」的配对战绩对比 | 低 |
| **SG-16** | **成本预算守卫**：常驻内存增量 ≤ 80MB、日循环时长增量 ≤ 8min；超预算则自动降级到 L0 并告警 | ① 压测：开启 L1 全量，RSS 峰值增量 ≤ 80MB（本机 7907MB 上限）。② 单轮耗时增量 ≤ 8min。③ 人为注入超时 → 自动降级 L0，主链仍 SUCCESS（非阻断） | 中 |

### 5.3 P2 —— 增强

| ID | 描述 | 验收标准 | 风险 |
|---|---|---|---|
| **SG-20** | 方向卡**有效期与衰减**：`valid_until` 到期自动失效；连续未过闸门 M 轮则冷却 | 过期卡不参与任何落地；冷却状态在报告中可见 | 低 |
| **SG-21** | **影子赛道对照**：L1 卡在影子赛道并行记录「若采纳会怎样」，不影响生产 | 影子结果与生产结果分账落盘，生产数值零变化 | 低 |
| **SG-22** | 报告**动能分位带可视化**：呈现第 13 类的条件分布 + 极值 + 波动带 + 当前分位（L3 语义：只测波动范围） | 图文中不得出现「历史上能否预测」类表述 | 低 |
| **SG-23** | 打通 `feature_strategy_manifest.json` 消费闭环（§1 核实 #11：当前**只产不消费**） | 生产代码出现真实读取；默认 OFF | 中 |

---

## 6. 挂链位置

16 步日循环：`data_fetch → reconcile_archive → evaluation → optimization → training → self_evolve → incremental_training → 三次佐证(3步) → deep_strategy_optimization → prediction_preview → final_prediction → final_prediction_verification → pre_sale_prediction → send_report`

### 6.0 落点决策：以**训练侧**为主要落点（本期最关键的结构性决策）

> **结论：本期以训练侧 `auto_scheduler_v8.py:2749-2752` 为主要落点；推理侧只走 `predict()` 显式传参，不复用已被占满的融合权重出口。**

实测依据（已核实，见 §1.2 #17/#18/#19）：

| 观察 | 证据 |
|---|---|
| 现有自学习所有「方向性/策略性」产出走的都是**推理侧融合权重这一单一出口** | `logs/applied_strategy_weights.json` → `apply_strategy_weights()` |
| 该出口**已被段 3 抢占**：段 3（自学习权重，`enhanced_predictor.py:1929-1947`）→ `apply_strategy_weights()` 置 `_strategy_weights` | `:1929-1947` |
| `predict()` 中 `elif self._strategy_weights is not None`（`:2319`）**短路** → 段 4（经验回放写 `self.weights`，`:1951-1996`）的结果**根本不会被读到** | `:2315-2321` vs `:2340` |
| 存在"不改全局状态"的推理侧通道：`predict()` 显式 `model_weights` / `ensemble_method_override`（`:2074-2075`），且传 `model_weights` 时自动跳过动态权重叠加（`:2081-2082`） | `:2065-2082` |
| 训练侧存在「配置已定、训练未开始」的干净窗口 | `auto_scheduler_v8.py:2747-2752` |

**因此**：

| 落点 | 定位 | 通道 | 约束 |
|---|---|---|---|
| **训练侧** `auto_scheduler_v8.py:2749-2752` | ✅ **主落点** | `mc`（训练配置）已定、训练未开始 → 在此注入 K4/K5 方向指导 | 默认 OFF；注入后训练产物可解释、可对照 |
| **推理侧** `predict()` 显式参数 | ⚠️ 次落点 | `model_weights` / `ensemble_method_override`（`:2074-2075`） | **不改全局状态**、天然可 A/B；**绝不复用** `_strategy_weights` / `self.weights` 出口 |

### 6.1 各能力挂链建议（供架构师参考，非最终设计）

| 能力 | 建议挂链步 | 理由 |
|---|---|---|
| SG-01 StateSignature 聚合 | `self_evolve`（步 6，`task_self_evolve`，已核实**永远返回 True** 故障隔离） | 感知台账此时已齐；该步已是非阻断隔离区 |
| SG-02 DirectionCard 产出 | `self_evolve`（紧随 SG-01） | 同上 |
| SG-10/SG-11 闸门裁决 | `deep_strategy_optimization`（步 11） | 该步已有 `strategy_evaluator` + held-out 回测基础设施 |
| SG-13 L1 落地（训练侧 K4/K5） | **`training`（步 5）/ `incremental_training`（步 7），注入点 `auto_scheduler_v8.py:2749-2752`** | ★ **主落点**（§6.0） |
| SG-12 L1 落地（推理侧 K1~K3） | `prediction_preview` / `final_prediction`，**只走 `predict()` 显式 `model_weights` / `ensemble_method_override` 参数**（`enhanced_predictor.py:2074-2075`） | ★ 次落点；**不复用** `_apply_selected_strategy_to_predictor` / `applied_strategy_weights.json` 等已被占满的融合权重出口（§6.0）。亦可复用现有接线点做**只读**校验，但不得写入全局权重 |
| SG-18 preview 拦截 | `prediction_preview`（`:6454` 调 `predict()` 之后） | 与 final(`:4997`)/pre_sale(`:5421`) 同构 |
| SG-17 基线口径修复 | `sync_experience_replay_policy` 调用点（第 8 类链路） | 只改基线口径取值与来源，不动 `:505-523` 判据结构 |

> **本 PRD 立场：不做「主链重大重构」。** 客户原文提到「可能需对主链进行重大重构」——经实测，全部 6 个挂链点均可在**现有步骤内以非阻断旁路**实现，无需重排 16 步、无需改步骤依赖图。若架构师在设计阶段发现必须重构，请以证据形式回报，不要默认重构。

---

## 7. 非功能需求

| 类别 | 要求 | 可验证判据 |
|---|---|---|
| **可观测性** | 所有指导必须落盘可查：`logs/direction_cards/<date>.jsonl`（逐卡）+ `logs/direction_cards_latest.json`（当轮汇总）+ 反事实台账。**被拒收的卡也必须留 `rejected` 行及原因** | 抽查任一周期：产出卡数 = accepted + rejected，无静默丢弃 |
| **可回滚** | 新能力默认 OFF（`soft_bias_enabled=false`，`hard_set_enabled` 恒 false）；每卡 `rollback_token` 一步撤回；L1 偏置**单周期失效**，不沉淀 | 见 SG-04 / SG-12 验收 |
| **性能（内存）** | 常驻内存增量 ≤ 80MB（本机仅 7907MB，内存是常态约束）；聚合器不得常驻大 DataFrame，用完即释放 | RSS 峰值压测 |
| **性能（时长）** | 日循环总时长增量 ≤ 8min（≤ +2.3%）；单步超时自动降级 L0 | 单轮计时 + 注入超时用例 |
| **零中断** | 只改 `.py` + 新增 JSON；默认下一周期 22:00 生效；**不触碰运行中进程读写的 pkl**；所有落盘走 `atomic_write_json` | 进程中途 kill 不产生半截文件；`models/*.pkl` mtime 不变 |
| **特征契约** | **171 列生产特征契约锁定**（真源 `models/enhanced_predictor_v10.pkl` 内 `state["feature_cols"]`）。**禁止弱化，仅可叠加**；StateSignature **不进** 171 列 | 运行时 `set(feature_names)==set(self.feature_cols)` 校验通过（`enhanced_predictor.py:1789,1803`） |
| **无前视** | 严守特征无前缀不变性：**禁止**复用全量特征矩阵第 `i` 行（k=260 时 108/1695 列不一致，max_abs_diff 25.7） | SG-06 契约测试 |
| **常量兼容** | 新代码用 `VERDICT_BELOW_GATE`；一切 verdict 读取经 `normalize_verdict()`；历史裸值 `"NO_EDGE"` 与历史存档键**不改写** | SG-08 验收 |
| **故障隔离** | 本能力全链非阻断：任何异常仅 WARNING + 降级 L0，**绝不**影响 16 步成功率统计 | 注入异常用例：主链仍 SUCCESS |
| **诚实报告** | `BELOW_GATE` 呈现文案固定为「未达准入门（不提权 / 不纳入可信集 / 不锐化）」；每卡必须同时呈现 `evidence` 与 `counter_evidence`；禁用词零命中 | SG-07 验收 |
| **并发安全** | 台账写入需容忍 scheduler 多 logger 交错写共享 JSON 的既有情形（参考 `auto_scheduler_v8.py:895` 注释） | 并发写压测无 JSON 损坏 |

---

## 8. 明确不做（Out of Scope）

| # | 不做的事 | 原因 |
|---|---|---|
| O1 | **L2 `HARD_SET` 硬覆盖** | 硬覆盖 = 让未经充分战绩验证的感知读数直接接管生产推理，风险收益比不成立。`hard_set_enabled` 代码级恒 false |
| O2 | **16 步日循环重排 / 步骤依赖图重构** | 经实测 6 个挂链点均可在现有步骤内旁路实现（§6）。「重大重构」不作为本期前提 |
| O3 | **新增 / 修改 171 列生产特征** | 特征契约锁定，禁止弱化；StateSignature 走独立台账，不进模型输入 |
| O4 | **新模型 / 新架构引入**（新网络、新集成器） | 本 PRD 只做「方向指导通道」，不做建模能力扩张 |
| O5 | **修改 `NO_EDGE` / `BELOW_GATE` 常量值、改写历史存档键** | 4 处下游硬编码比较 + 10 个已落盘 state 文件；只用兼容层 |
| O6 | **补全 `_apply_strategy_config()`** | ✅ 已于 2026-08-22 补全并接线（实测 `strategy_evaluator.py:624-644`），非本期需求 |
| O7 | **对任何信号做真伪/噪声定性裁决** | 违反评估范式铁律 L1/L2；闸门只裁准入 |
| O8 | **把 i.i.d. 基线用作推理硬顶或否决依据** | i.i.d. 仅作近期表现效验基线 |
| O9 | **`K6` 预测锐化 / top-k 选择性输出改造** | 直接改动最终输出，风险最高，留 P2 之后单独立项 |
| O10 | **竞品分析 / 市场研究** | 客户未要求；本系统为单人自用科研平台 |

---

## 9. 待确认问题（≤3 条，每条附默认建议）

> 客户已完全授权。以下 3 条为**真正需要客户拍板**的项，其余全部按本 PRD 默认决策执行。**若客户不回应，即按「默认建议」执行。**

| # | 问题 | 影响面 | **默认建议（无回应即执行）** |
|---|---|---|---|
| **Q1** | **L1 软偏置的偏置预算上限取多少？** 单卡 `ε_card` 与单周期 `ε_cycle`（作用于 `K1` 六模型权重的 ‖Δw‖₁） | 直接决定「指导」能对推理产生多大实际影响。取太小=形同 L0；取太大=用未充分验证的读数动生产 | `ε_card = 0.05`、`ε_cycle = 0.10`。理由：6 模型权重下 0.10 约等于把 1 个模型的权重挪动 10 个百分点，量级上可被配对回测检出，同时单周期失效 + 一步回滚兜底。可后续按战绩台账（SG-15）用 RDD 检验该上限本身是否合理 |
| **Q2** | **P1（准入闸门 + 软偏置通道）是否本期一并交付，还是先只交付 P0 观察 N 个周期？** | 决定本期工作量与上线节奏 | **本期一并交付 P1 代码，但 `soft_bias_enabled` 保持 `false`**，先跑 ≥ 20 个周期积累 DirectionCard 台账与闸门证据，再由客户手工开启。理由：通道就绪但不生效，风险等于 P0，却省去二次开发与二次回归 |
| **Q3** | **第 13 类 `local_state_kinetics`（局部条件动能）是否永久钉死在 L0，不允许任何升档路径？** | 决定 L3「回溯只测波动范围」纪律是代码强制还是配置可绕 | **永久钉死 L0，代码级拒绝升档**（即使 `soft_bias_enabled=true`）。理由：该类的语义是「条件类比 → 波动范围」，本身不产生可执行动作；若允许它软偏置，等于把「回溯只测波动」偷偷变成「回溯做预测」，直接违反 L3 铁律 |

---

## 10. 交付物清单

| 类型 | 交付物 | 归属需求 |
|---|---|---|
| 代码 | StateSignature 聚合器（新文件） | SG-01 |
| 代码 | DirectionCard 产出器 + schema 校验 + 术语校验器（新文件） | SG-02 / SG-07 |
| 代码 | `self_learning.py` 接入：5+1 类悬挂感知 → DirectionCard | SG-05 |
| 代码 | `send_report` 新增方向卡章节 | SG-03 |
| 配置 | `config/scheduler_config_v8.json` 新增 `direction_guidance` 节（默认 L0 ON / L1 OFF） | SG-04 |
| 代码 | 闸门裁决器（walk-forward 配对 + FDR-BH + 置换） | SG-11 |
| 代码 | DirectionCard → 策略对象注册 + `strategy_evaluator` 配对回测接线 | SG-10 |
| 代码 | L1 有界软偏置落地（复用 `applied_strategy_weights.json` 通道） | SG-12 |
| 代码 | K5 训练侧旋钮通道（默认 OFF） | SG-13 |
| 代码 | `retrieve_for_self_learning()` 生产接入 | SG-14 |
| 代码 | 反事实台账扩展 + RDD JOIN 脚本 | SG-15 |
| 测试 | 无前视契约测试（`t ∈ {260,600,1200}`） | SG-06 |
| 测试 | P0 行为零变化回归（逐位 top-8 一致性） | SG-09 |
| 测试 | 禁用词扫描、白名单越权、预算守卫、并发写压测 | SG-07/02/16 |
| 台账 | `logs/direction_cards/<date>.jsonl` + `logs/direction_cards_latest.json` | SG-02 |

---

## 11. 风险登记

| 风险 | 等级 | 缓解 |
|---|---|---|
| 前视偏差从 StateSignature 侧偷偷进来（历史上已在特征侧出现过） | **高** | SG-06 契约测试 + 强制走 `_get_prefix_feature_row()` 前缀路径 + 代码审查禁止全量矩阵取行 |
| L1 偏置沉淀成永久权重漂移 | **高** | 单周期失效 + `ε_cycle` 硬上限 + 归一化校验 + 一步回滚 |
| 措辞退化成定性否决，违反评估范式铁律 | **中** | SG-07 禁用词校验器（拒收 + 报告构建失败） |
| 内存超预算触发 OOM（本机 7907MB） | **中** | SG-16 预算守卫 + 用完即释放 + 超预算自动降级 L0 |
| 台账文件无限增长 | **中** | 按日分文件 + 容量上限（参考现有 `max_suggestion_records: 500` 惯例） |
| 新增旁路拖长日循环，撞到早间增量训练窗口（08:00） | **中** | 时长增量 ≤ 8min 硬预算 + 超时降级非阻断 |
| 历史存档键/常量被误改导致 10 个已落盘 state 文件失效 | **高** | SG-08：新代码禁写裸 `"NO_EDGE"`；改造前后存档键逐字节比对 |

---

*PRD 结束。核实时间 2026-09-11，所有引用的文件:行均以磁盘当前内容为准；标注「未核实」处未做实测。*
