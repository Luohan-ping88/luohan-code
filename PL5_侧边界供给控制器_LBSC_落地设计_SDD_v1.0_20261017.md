# PL5 侧边界供给控制器（LBSC）落地设计 · SDD v1.0

> **版本**：v1.0（诊断 + 落地设计，不改代码）
> **日期**：2026-10-17
> **范围**：`f:/PL5` 单机主链（`auto_scheduler_v8`）
> **客户指定切入点**：
> ① 漂移窗口的有界纠偏通道（解"耦合倒置"）
> ② 算力配额与验证边界（治 O-82）
> ③ 治理门 `shadow → enforce` 升级路径
> **不做什么**：不新建漂移探测器、不新建统计门、不推翻既有"影子 → 灰度 → 生效"纪律，全部新能力默认 OFF/shadow、可回滚、主链数值逐位可比。

---

## 0. 术语约定

| 术语 | 本方案定义 |
|---|---|
| **感知层** | 只产出统计结论的模块：漂移检测、结构突变、统计门控、过程监控 |
| **供给层** | 把感知结论转化为**有界、可回滚、按预算分配**动作的中间层（本方案补齐的对象） |
| **执行层** | 真正影响训练/推理数值的落地点：模型权重、样本权重、训练窗口、学习率、auto_apply 冻结 |
| **供给动作（Action）** | 供给层向执行层下发的单条有界修正指令 |
| **零变更铁律** | 仓库既有纪律（`scheduler_config_v8.json` 多处注明）：新能力默认 OFF 时主链数值须与改造前逐位一致 |

---

## 1. 结论摘要（先看这一节）

**根因不是"漂移没被检测到"，而是"感知 → 供给 → 执行"这条链断在中间。**

- 感知层**活跃且在跑**：`logs/self_learning_observations.jsonl` 已累积 821 条、11 类观察，最新写入 2026-10-16 23:50。
- 供给层**缺位**：仓库中不存在把感知结论统一转成有界动作的模块；感知结论的消费方式是"读回作元数据标注"。
- 执行层**休眠**：软偏置最后写入 2026-09-14（33 天前）；治理门仅 `shadow`；`auto_apply=false`；`hard_set`/`k5`/`mc_uncertainty`/`self_learn_health` 全部 OFF。

**因此当前"偏移"不是被观测到的分布漂移，而是结构性缺陷：一旦发生漂移，系统按构造无法纠正它。**

关键机制性缺陷（本方案的三条主线）：

1. **耦合倒置**：修正通道的开启条件是 `gate_verdict == EDGE_DETECTED`；而漂移抑制通道（治理门冻结 `auto_apply`）是 `shadow`。于是在漂移窗口内——**既不纠正，也不抑制，只记录**。
2. **算力边界是总量式、只降不换**：`BudgetGuard` 内存 80MB / 时长 8min 超限即整体降级 L0；验证侧（pytest）直接跑不完（O-82，健康分 0/100 连续 9 轮），**正确性边界本身失能**。
3. **治理门读的是过期证据**：`process_governance` 只读 `results/process_monitor_*.json`，该文件最新为 **2026-09-22**（25 天前）；治理台账仅 12 条、最后 2026-10-10，未按周期连续累积。影子期证据因此无效，无法支撑 promote。

**最高性价比的第一刀（最小、最安全）**：`DriftDetector.recommend_learning_mode()` 已经算出了具体的训练侧调整（`regularization_multiplier` / `train_window_scale` / `enable_incremental`），但**全仓库无任何消费方**——只被写进 telemetry、日志和 HTML 报告。把它按既有 K5 白名单 + 有界裁剪范式接入训练侧，是"供给层"最经济的第一步。

---

## 2. 现状诊断（证据链，全部取自运行产物）

### 2.1 三层结构实测

| 层 | 证据文件 | 读数 | 判定 |
|---|---|---|---|
| 感知 | [self_learning_observations.jsonl](file:///f:/PL5/logs/self_learning_observations.jsonl) | 821 条 / 11 类（changepoint 214、kinetics 172、window_drift 88、polarization 58、direction_arbiter 58…），最新 2026-10-16 23:50 | **活跃** |
| 感知 | [horizon_drift_state.json](file:///f:/PL5/models/horizon_drift_state.json) | N=7750、n_perm=300、elapsed 8.79s，每周期落盘 | **活跃** |
| 供给 | — | 无统一供给模块 | **缺位** |
| 执行 | [soft_bias_ledger.jsonl](file:///f:/PL5/logs/guidance_bridge/soft_bias_ledger.jsonl) | 仅 76 条，最后写入 **2026-09-14 11:39** | **休眠（33 天）** |
| 执行 | [process_governance_decisions.jsonl](file:///f:/PL5/logs/process_governance_decisions.jsonl) | 仅 12 条，最后 `2026-10-10`，全部 `blocked=false` / `mode=shadow` | **休眠** |
| 执行 | [super_learning_state.json](file:///f:/PL5/models/super_learning_state.json) | `action=validate_signal`、`gates.signal=false`、`auto_apply_allowed=false`、`cooldown=false` | **休眠** |
| 执行 | [adaptive_lr_state.json](file:///f:/PL5/models/adaptive_lr_state.json) | `feedback_history` 中 `base_lr` 恒为 `0.1`，从未被改写 | **休眠** |

配套开关（[scheduler_config_v8.json](file:///f:/PL5/config/scheduler_config_v8.json#L173-L240)）：`observe_enabled=true`；`soft_bias_enabled=true`（**唯一开启的执行通道**）；`hard_set_enabled=false`（代码级恒 false，配置写 true 会告警回退）；`k5_training_enabled=false`；`mc_uncertainty.enabled=false`；`self_learn_health.enabled=false`；`orientation_head` `mode=shadow` 且 `apply_weight=0.0`；`process_governance` `mode=shadow`。

### 2.2 已定位的三个断点

**断点 A · 感知结论只作元数据（读而不写）**
[enhanced_predictor.py](file:///f:/PL5/src/core/models/enhanced_predictor.py#L3326-L3357) 明确注释：漂移/信号门/短窗突变结论**只读回作 `_runtime_conclusions` / `_short_window_break` 元数据标注，"不改变 top_k/概率/权重，不改任何既有预测逻辑"**。

**断点 B · 漂移学习模式算出却不消费**
[drift_detector.py](file:///f:/PL5/src/core/adaptive/drift_detector.py#L280-L318) 的 `recommend_learning_mode()` 在 `mild` 档输出 `regularization_multiplier=1.2 / train_window_scale=0.85 / enable_incremental=True`，在 `severe` 档输出 `1.5 / 0.6 / True`。全仓库检索 `regularization_multiplier` / `train_window_scale` / `enable_incremental` 仅有**定义处**命中，无任何消费方。消费侧只有：`engine.py:130-137` 存入 report、`auto_scheduler_v8.py:3551` 打日志、`integration.py:126` 记 mode 字符串、`interpreter.py:371` 渲染 HTML。

**断点 C · 唯一有强制力的边界 fail-open**
2026-10-16 生产实测：启动前审计门 fail-open（O-70）**首次在真实生产兑现**，带病放行；同时健康评分 0/100 连续 9 轮，原因为 pytest 超时 >900s（O-82）。

### 2.3 当前并无实测漂移（重要，避免误判）

- 多视界扫描 PartA：`short` 窗命中率 **0.8005**，基线 0.8，`p=0.8236`（不显著）。
- 特征侧 PSI：`wan .0135 / qian .0138 / bai .0103 / shi .0246 / ge .0139`，远低于 `psi_threshold_mild=0.1`。
- 主链健康：20/20 completed、INNER 失败/降级 0/0、契约 171 列、`ΣP` 五位置 0.826–0.859、`top_k≡argsort` maxdiff=0；周期耗时 22712.0s（z=+1.341）。

**结论**：问题不在"正在漂移"，而在"漂移发生时没有可用的纠偏通道"。这也是为什么本方案把重点放在**供给层与执行层的接通**，而非再造探测器。

### 2.4 已修好、不应重复修的资产

- 四重门结构性死锁**已修**：方向卡准入路径的置换轮数已由 `N_PERM_MIN(200)` 提升至 `N_PERM_RUN(2000)`（[guidance_bridge.py](file:///f:/PL5/src/core/self_learn_guidance/guidance_bridge.py#L697-L772)），FDR 改为按 `(knob, category)` 族分组（[admission_gate.py](file:///f:/PL5/src/core/self_learn_guidance/admission_gate.py#L204-L260)）。
  - 注意区分：config 中 `n_perm=200/300/500` 属于 `research_sweep` / `continuous_review` / `signal_gate` / `horizon_drift` / `hyperparam_validation` **各自独立的门**，与方向卡准入门不是同一口径，**不可混为一谈**。
- 学习通道熔断**已有**：[replay_gate.py](file:///f:/PL5/src/core/learning/replay_gate.py) 30 期滚动覆盖率必须 ==100%，连续 FAIL ≥3 天→学习通道熔断观察。

### 2.5 现成可复用资产清单（LBSC 一律复用，不造新轮子）

| 资产 | 位置 | 用途 |
|---|---|---|
| `EPS_CARD=0.05` / `EPS_CYCLE=0.10` | [constants.py](file:///f:/PL5/src/core/self_learn_guidance/constants.py#L13-L14) | 单卡/单周期有界预算 |
| `SEA_REGISTRY` / `get_sea()` | [constants.py](file:///f:/PL5/src/core/self_learn_guidance/constants.py#L140-L151) | 预注册最小可关心效应（初值 0.02），5 个执行器已注册 |
| `N_PERM_RUN` / `FDR_FAMILY_KEY_FIELDS` | [constants.py](file:///f:/PL5/src/core/self_learn_guidance/constants.py#L33-L36) | 可达性口径 |
| `K5_FIELD_WHITELIST` / `K5_SAMPLE_WEIGHT_MIN=0.80` / `MAX=1.25` / `K5_TRAIN_WINDOW_MAX_PCT=±15%` | [constants.py](file:///f:/PL5/src/core/self_learn_guidance/constants.py#L79-L83) | 训练侧有界注入白名单 |
| `VALIDITY_HOURS=26` | [constants.py](file:///f:/PL5/src/core/self_learn_guidance/constants.py#L42) | 动作有效期 |
| `compute_biased_weights()` / `soft_bias_for_inference()` / `apply_training_guidance()` / `rollback(card_id)` | [guidance_bridge.py](file:///f:/PL5/src/core/self_learn_guidance/guidance_bridge.py#L304-L483) | 权重有界偏置 / 推理侧传参 / 训练侧注入 / 一步撤回 |
| `BudgetGuard`（80MB / 8min） | [guidance_bridge.py](file:///f:/PL5/src/core/self_learn_guidance/guidance_bridge.py#L793-L859) | 算力预算（待升级为分项配额） |
| `SuperLearningCoordinator.evaluate()` 五门契约 | [super_learning.py](file:///f:/PL5/src/core/adaptive/super_learning.py#L93-L253) | 统一学习契约 |
| `process_governance.gate_auto_apply()` | [process_governance.py](file:///f:/PL5/src/core/self_learn_guidance/process_governance.py#L301-L340) | auto_apply 前置门（fail-open，待升级） |
| `adjudicate_claim()` / `gate_governance_rules()` / `check_reachability()` | [noninferiority_gate.py](file:///f:/PL5/src/core/self_learn_guidance/noninferiority_gate.py#L153-L366) | 非劣效门 + 可达性自检 |
| 受控错误码词表 | [error_codes.py](file:///f:/PL5/src/core/self_learn_guidance/../self_learn_loop/error_codes.py) | `reason_codes` 不得自由文本 |
| `counterfactual_ledger` | [counterfactual_ledger.py](file:///f:/PL5/src/core/learning/counterfactual_ledger.py) | 反事实评估（promote 判据用） |
| `atomic_io` | [atomic_io.py](file:///f:/PL5/src/core/utils/atomic_io.py) | 所有写路径 |

### 2.6 附带发现的口径不一致（需一并收口）

- `DriftLevel` 仅 `stable / mild / severe`（[drift_detector.py](file:///f:/PL5/src/core/adaptive/drift_detector.py#L38-L41)），但 [super_learning.py](file:///f:/PL5/src/core/adaptive/super_learning.py#L175-L201) 判定 `drift_level not in {"severe","critical"}` 与 `if drift_level in {"severe","critical"}`——**`critical` 永不出现，`mild` 永不被消费**。风险门与动作选择对 mild 档实际是"盲区"。

---

## 3. LBSC 定位与设计原则

**定位**：LBSC 是感知层与执行层之间的**唯一供给裁决点**，镜像仓库既有的"唯一裁决点"范式（`self_learn_loop/decision_router.py` 之于决策）。

**五条硬约束**（沿用仓库纪律，写入实现前置条件）：

1. **不新建探测器/统计门**：LBSC 只消费既有结论。
2. **默认 OFF / shadow**：`lateral_supply.mode` 缺省 `shadow`，主链数值逐位一致。
3. **有界**：每个动作必须带 `magnitude` 与 `epsilon_ref`（复用 `EPS_CARD` / `EPS_CYCLE`）。
4. **可回滚**：每个动作必须带 `rollback_ref`，且必须存在"一步撤回"路径（复用 `rollback()`）。
5. **算力可见**：每个动作必须声明并记账 `cost_quota`，为配额再分配提供依据。

**动作强度分层**（复用既有强度档词汇，`hard_set` 本期仍禁用）：

| 强度 | 语义 | 本期 |
|---|---|---|
| `L0_OBSERVE` | 只写台账 | 默认 |
| `L1_SOFT_BIAS` | 有界偏置/降权 | 灰度目标 |
| `L2_HARD_SET` | 硬覆盖 | **保持代码级禁用** |

---

## 4. 核心设计

### 4.1 供给契约 `SupplyContract`

落点：`src/core/self_learn_guidance/supply_contract.py`（新建，仅标准库 + 既有 constants，无副作用）。

| 字段 | 说明 | 复用 |
|---|---|---|
| `contract_id` / `trace_id` / `cycle` | 幂等与全链追踪 | `self_learn_loop/trace.py` |
| `actuator` | 受控枚举：`soft_bias` / `training_guidance` / `replay_weight` / `lr_schedule` / `freeze_auto_apply` | — |
| `trigger` | `{kind: drift｜edge｜governance, level, evidence_ref}` | — |
| `scope` | `{positions, models, feature_groups, period_ranges}` | — |
| `magnitude` | `{metric, requested, applied, epsilon_ref}` | `EPS_CARD` / `EPS_CYCLE` |
| `sea_ref` | `get_sea(actuator)`，未注册则**不得出动作** | `SEA_REGISTRY` |
| `ttl_hours` | 有效期，过期不参与落地 | `VALIDITY_HOURS=26` |
| `rollback_ref` | 撤回锚点 | `rollback(card_id)` |
| `cost_quota` | `{perception_ms, supply_ms, verify_s, mem_mb}` | 新 `compute_quota` |
| `mode` | `shadow｜gray｜enforce` | 对齐 `process_governance` |
| `reason_codes` | 受控词表，禁自由文本 | `self_learn_loop/error_codes.py` |

### 4.2 入口一：漂移窗口的有界纠偏通道（解耦合倒置）

**问题**：供给的开启条件与需求的条件**互斥**——供给要 `EDGE_DETECTED`（确认有边缘），纠偏需求出现在漂移期（通常无 EDGE）。

**设计：双触发源解耦。** 把"供给"的触发从单一 `EDGE_DETECTED` 拆成两条独立通道，各自有界、各自可回滚：

| 触发源 | 语义 | 动作 | 量级约束 |
|---|---|---|---|
| **源 A（既有，不动）** | `gate_verdict == EDGE_DETECTED` | 正向偏置：`compute_biased_weights` 权重微调、`selective_sharpen` | `‖Δ‖₁ ≤ EPS_CARD`；单周期 `≤ EPS_CYCLE` |
| **源 B（新增）** | `drift_level ∈ {mild, severe}`（**不要求 EDGE**） | ① 漂移窗样本降权（PR-R2 规格，现 `applied=False`）② 权重朝 `DEFAULT_MODEL_WEIGHTS` 收缩回拉（有界）③ 学习率衰减 ④ **训练窗口/正则按 `recommend_learning_mode` 输出真实落地** | 样本乘子 ∈`[0.80, 1.25]`、窗口调整 ≤`±15%`、LR 变化 ≤`max_parameter_change=0.2`、权重回拉 `≤ EPS_CYCLE` |

**关键接头（第一刀，优先级最高）**：把断点 B 接上——`recommend_learning_mode().adjustments` 走 **K5 白名单通道**注入 `mc`：

- 复用 `apply_training_guidance()`（[guidance_bridge.py](file:///f:/PL5/src/core/self_learn_guidance/guidance_bridge.py#L516-L603)）的裁剪与记账骨架；
- 复用 `K5_FIELD_WHITELIST` 的白名单纪律（非白名单键一律 `ignored` 记账，绝不触碰 `research_lock._ALLOWED_HP_KEYS`）；
- `train_window_scale` → 映射为 `train_window_adjust_pct`（越界裁剪至 ±15%）；
- `regularization_multiplier` 需先确认是否在 `K5_FIELD_WHITELIST` 内；**若不在，本期不落地该项**（避免扩白名单带来不可控面）。

**为什么先切训练侧**：影响面最小（不触碰推理输出），且天然有"逐位可比"的回归口径（同一 train_window 下重训结果可直接比对）。

**反例约束（必须守住）**：漂移期的纠偏方向是"收缩"（更保守），**不是"反向押注"**。所有源 B 动作只允许把模型推向更保守/更短的记忆，不允许放大任何方向性下注。

### 4.3 入口二：算力配额与验证边界（治 O-82）

**现状缺陷**：`BudgetGuard` 是**总量式**（单周期 RSSΔ≤80MB、时长Δ≤8min），超限即**整体降级 L0**——软偏置与 K5 一起短路。后果：算力紧张时，**验证与供给被同时牺牲**；而实测周期 22712s，pytest 直接超时 >900s，健康分 0/100 连续 9 轮。

**设计：三桶分项配额 `ComputeQuota`**

| 桶 | 内容 | 谁可占用 | 是否可被压缩 |
|---|---|---|---|
| `perception` | 漂移扫描、结构突变、观察族 | 感知层 | 可压缩（漂移期可降采样） |
| `supply` | 偏置计算、训练侧注入、配额记账 | LBSC | 可压缩（漂移期主动压缩，优先保保守动作） |
| `verify` | 契约测试、门控契约测试、零变更回归 | 验证链路 | **不可压缩（硬配额）** |

规则：

1. **verify 桶独立且回流不占**：供给动作不得挤占验证配额；验证失败 → 供给动作整体降级为 `L0_OBSERVE`。
2. **漂移等级 → 配额再分配**：`severe` 时 `supply` 配额下调、`perception` 降采样（如 `n_perm` 降档并显式标注 `INCONCLUSIVE_LOW_POWER`），`verify` 不变。
3. **治 O-82 的落法**：把验证拆为**关键子集门**（契约 / 门控可达性 / 漂移契约 / 幂等）+ 全量夜间。关键子集必须总时长有硬上限，保证每周期可完成；全量跑不完时明确标 `DEGRADED` 而**不再记 0/100**（0 分掩盖了"跑不完"与"跑失败"的区别）。
4. **配额账本**：`logs/lbsc_quota_ledger.jsonl`（原子写），每周期记录三桶实耗 → 用于回答"某次纠偏是否因算力被挤掉"。

### 4.4 入口三：治理门 `shadow → enforce` 升级路径

**现状**：`process_governance.mode=shadow`；其证据源 `results/process_monitor_*.json` **最新为 2026-09-22**（25 天前），而 `evaluate()` 明确"只读、不重算"→ 读不到新证据 → `in_drift` 判定长期基于陈数据 → **影子期证据本身无效**。

**因此 promote 的前置不是"等满 30 期"，而是先修证据供给。**

三步升级：

| 步 | 动作 | 出口条件 |
|---|---|---|
| **P1 证据供给修复** | `process_monitor` 必须按周期产出（在主链内接线或用计划任务），否则 `evaluate()` 一律记 `degraded=True` 并在台账标注 `STALE_EVIDENCE` | `process_monitor_*.json` 最新日期与当前周期差 ≤1 |
| **P2 反事实累积** | 每周期记录"若 enforce 会冻结哪些 auto_apply"，并用 `counterfactual_ledger` 做反事实评估（冻结是否会少拿到收益/是否避免了损失） | 累计 ≥`shadow_periods_required=30` 期且含非零 `in_drift_window` 周期 |
| **P3 promote** | 走 `noninferiority_gate.adjudicate_claim()`（SEA 已注册 0.02）判定非劣效 → 通过才切 `enforce` | 反事实无收益损失 + 非劣效门通过 |

**enforce 的 fail 方向必须有界**：切 `enforce` 后，冻结为 **fail-closed（有界）**——即"读不到证据即冻结"，但**最多连续冻结 N 个周期后自动解冻并强制告警**，避免误停僵死（对齐既有"宁可漏治不可误停"的教训，同时修掉"审计门 fail-open 带病放行"的对偶风险）。

### 4.5 fail 方向矩阵（目标态）

| 通道 | 现状 | 目标 | 理由 |
|---|---|---|---|
| 感知 → 供给（偏置/降权/注入） | fail-open（无证据静默不供给） | **fail-closed**（无证据即不供给）+ 强制告警 | 静默不供给等于"感知白干"；必须可观测 |
| 治理冻结 `auto_apply` | fail-open | **有界 fail-closed** | O-70 已在生产兑现 fail-open 的代价 |
| 预测主链 | 契约失败显性上抛（已 fail-closed） | 保持 | [auto_scheduler_v8.py](file:///f:/PL5/src/app/auto_scheduler_v8.py#L6447-L6465) 已有 |
| 学习通道 | `replay_gate` 覆盖率 fail-closed（已有） | 保持 + 补配额 | 已有熔断范式 |

### 4.6 与既有架构的一处必要改造

`enhanced_predictor.py` 目前对感知结论是"只读回"。接通后，**`decision` / 供给动作的写入点必须唯一**（对齐 SDD v2.1 §6.1 的"唯一裁决点"范式）：执行层只接受 LBSC 的 `SupplyContract`，不再各自解释感知结论，以消除"多处各自发明"的漂移源。

---

## 5. 文件落点与最小新增集

### 5.1 新增文件（严格最小）

| 职责 | 落点 | 验收测试 |
|---|---|---|
| 供给契约 | `src/core/self_learn_guidance/supply_contract.py` | `tests/unit/test_supply_contract.py`（新建） |
| 供给唯一裁决点 | `src/core/self_learn_guidance/supply_controller.py` | `tests/unit/test_supply_controller.py`（新建） |
| 三桶算力配额 | `src/core/self_learn_guidance/compute_quota.py` | `tests/unit/test_compute_quota.py`（新建） |
| 配置节 | `config/scheduler_config_v8.json` 新增 `lateral_supply`（`mode=shadow`，全 OFF） | `tests/unit/test_supply_config_guard.py`（新建，断言默认 OFF 与非法 mode 回退 shadow） |
| 文档 | `docs/lbsc_design.md`（本方案的落地裁剪版，可选） | — |

**不新建**：不新建 `src/adapter/`、不新建独立 worker、不引入 PG/Kafka/Prometheus（对齐 SDD v2.1 §1.1 一期边界）。

### 5.2 复用点（增强不重建）与接线位置

| 接线 | 位置 |
|---|---|
| 供给侧读取感知结论 | `auto_scheduler_v8.py` 任务链，`send_report` 之前（与 `horizon_drift_sweep`（任务17）同区段） |
| 推理侧传参 | `auto_scheduler_v8.py:6434-6445`（已有 `soft_bias_for_inference()` → `predict(model_weights=…)` 通路，无需新建） |
| 训练侧注入 | `auto_scheduler_v8.py` 的 `incremental_training` / `self_evolve` 步骤（复用 `apply_training_guidance`） |
| auto_apply 前置门 | `process_governance.gate_auto_apply()` 已有调用点 |

---

## 6. 验收（可执行）

### 6.1 门禁基线（必须先全绿）

```bash
ruff check src scripts
python -m pytest tests -q
python scripts/lint/big_file_gate.py --check
```

> 依 SDD v2.1 §5.1：本机直跑全量 pytest 有 safe-delete 伪影，须在干净 env 上下文执行（`scripts/run_audit_clean.build_clean_env()`）。

### 6.2 各模块验收

| 项 | 命令 |
|---|---|
| 供给契约 | `pytest tests/unit/test_supply_contract.py -q`（字段完备 / 有界 / 可回滚 / TTL 过期不落地） |
| 供给裁决 | `pytest tests/unit/test_supply_controller.py -q`（双触发源 A/B / shadow 不落地 / gray 只训练侧） |
| 算力配额 | `pytest tests/unit/test_compute_quota.py -q`（verify 桶不可压缩 / 漂移再分配 / 超额降 L0） |
| 零变更铁律 | 默认 OFF 下比对 `logs/daily_cycle_run_*.log` 关键指标：`ΣP` 五位置、`top_k≡argsort` maxdiff=0、契约 171 列逐位一致 |
| 回滚演练 | 注入一条 `L1_SOFT_BIAS` 动作 → `rollback(card_id)` → 断言下一周期回到基线 |

### 6.3 运行时账本断言

- `logs/lbsc_supply_ledger.jsonl`：每条动作含 `contract_id` / `actuator` / `magnitude.requested` vs `applied` / `mode` / `reason_codes`。
- `logs/lbsc_quota_ledger.jsonl`：三桶实耗，且 `verify` 桶超限时必须已触发供给降 L0。

---

## 7. 里程碑

| 里程碑 | 内容 | 出口条件 |
|---|---|---|
| **M0** | 证据供给修复（`process_monitor` 每周期产出 + 验证拆关键子集门） | 治理门不再读陈旧证据；关键子集门时长有硬上限、每周期可完成；**此阶段不落地任何供给动作** |
| **M1** | `SupplyContract` + 影子供给控制器 + 三桶配额 | `mode=shadow`，只算不落地，双账本落盘；零变更回归通过 |
| **M2** | 入口一灰度：漂移反向有界供给，**先只接训练侧**（`train_window` 白名单项） | gray 模式，逐位可比回归通过；漂移期动作可回滚 |
| **M3** | 入口三 promote：治理门切 `enforce`（有界 fail-closed） | P1/P2/P3 三条出口全满足 + 非劣效门通过 |
| **M4** | 终验：零变更回归 + 回滚演练 + 配额账本核对 | §6 全绿 |

---

## 8. 风险与对策

| 风险 | 对策 |
|---|---|
| 与"零变更铁律"冲突 | 全部默认 OFF/shadow；以 `ΣP`、`top_k≡argsort`、契约列数做逐位可比验收 |
| 训练侧改动风险最高 | 先只接白名单内字段；越界项直接 `ignored` 不落地；单动作可一步撤回 |
| 供给与感知口径不一致（`critical`/`mild` 盲区） | M0 内统一 `DriftLevel` 口径，明确 mild 档的动作映射，禁止引入未定义枚举 |
| 治理门 enforce 误停 | 有界 fail-closed（最多连续 N 周期）+ 强制告警 + 反事实前置评估 |
| 算力配额自身成为新瓶颈 | 配额账本可见；`verify` 桶硬配额但不挤占主链；超限只降供给不降验证 |
| promote 过早 | P1/P2/P3 三出口 + 反事实证据 ≥30 期，宁晚不早 |

---

## 9. 附录：证据原始出处

| 证据 | 路径 | 关键值 |
|---|---|---|
| 感知活跃 | `logs/self_learning_observations.jsonl` | 821 条 / 11 类 / 最新 2026-10-16 23:50 |
| 软偏置休眠 | `logs/guidance_bridge/soft_bias_ledger.jsonl` | 76 条 / 最后 2026-09-14 11:39 / `applied_l1=0.1`（`eps_cycle=0.10`） |
| 治理休眠 | `logs/process_governance_decisions.jsonl` | 12 条 / 最后 2026-10-10 / `blocked=false` |
| 治理证据过期 | `results/process_monitor_*.json` | 最新 2026-09-22 |
| 学习契约 | `models/super_learning_state.json` | `action=validate_signal` / `signal=false` / `auto_apply_allowed=false` |
| 学习率未变 | `models/adaptive_lr_state.json` | `base_lr` 恒 0.1 |
| 无实测漂移 | `models/horizon_drift_state.json` | `short hit_rate=0.8005` / `p=0.8236` / `n_perm=300` |
| 主链健康 | `logs/recheck_2026275_20261017.md` | 20/20 completed / 契约 171 / 周期 22712.0s（z=+1.341） |
| 审计门 fail-open | `logs/recheck_2026275_20261017.md` §一-6 | `_recheck_audit_gate_order.py` exit 2 FAIL-OPEN |
| 健康分失效 | `logs/recheck_2026275_20261017.md` §一-6 | 0/100（pytest >900s，O-82 连续第 9 轮） |

---

> **文档结束**
> 关联：`超智能自学习系统_SDD_Spec_v2.1_工程落地版_20260919.md`、`PL5_智能自学习系统优化整合方案_20260916.md`、`src/core/self_learn_guidance/constants.py`（阈值真源）
</content>
</invoke>
