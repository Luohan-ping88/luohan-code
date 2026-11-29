# PL5 排列五科研平台 · 深度自主学习闭环 PRD

| 项 | 内容 |
|---|---|
| 文档编号 | PRD-PL5-DEEP-AUTOLEARN-2026-10-28 |
| 版本 / 日期 | v1.0 / 2026-10-28 |
| 作者 | 许清楚（产品经理） |
| Language | 中文 |
| Programming Language | Python 3.12（既有栈，`F:\PL5\venv\Scripts\python.exe`；numpy 2.4.4，**禁止引入 TensorFlow / torch**） |
| Project Name | `pl5_deep_autolearn` |
| 运行基线 | 周期 10-27（cycle_date=2026-10-27）23:35:58→01:47:18，7878.9s（2h11m），26/26 SUCCESS，失败 0；训练全量（incremental=False，data_rows=7731，feature_count=171，positions_trained=5，6 模型，823s）；预测目标期号 2026287，邮件 status=sent |
| 原始需求（逐字） | 「客户需要的是真正的深度自主学习，而且要被训推链完全消费。」 |
| 本 PRD 状态 | 待客户拍板（第 6 节 4 个待确认问题）后再进入架构与实现 |
| 本 PRD 范围 | 仅文档。**未修改任何生产代码**（`src/`、`scripts/`、`config/` 零改动），未执行 pytest / 主链 / 训练 / git 操作 |

---

## 1. 产品目标

**一句话界定**：在本系统中，「真正的深度自主学习闭环」**不等于提升命中率**，而是指——**每一个由学习侧产出的结论（regret 权重、经验回放权重、weight_set_recommendation、feature_policy、策略组合权重、OC 学习写回）在最终融合决策点都拥有可被审计、可被仲裁、可被回滚的真实决定权**：它的值要么被采纳（且采纳量可在台账中量化归因到具体产物、具体统计量），要么被显式拒绝（且拒绝原因、被拒时的权重值、被拒所依据的门限全部留痕）；**绝不允许出现「日志显示已应用 N 次、最终融合零贡献」的静默旁路形态**。

目标的三条判定线：

1. **可审计**：任何一次 `weights_used` 都与一份仲裁台账条目一一对应，台账含全部候选权重向量 + 采纳/拒绝原因。
2. **可仲裁**：多权重源冲突时由一个显式仲裁层按可配置策略裁决，而不是被隐式的 `if/elif` 优先级抢占。
3. **可回滚**：每个学习产物的启用都有独立开关 + 位等价（bit-level）回退路径，回退后主链数值行为与改造前逐位一致。

---

## 2. 现状痛点

### 2.1 【最重大】学习产物在融合点被 100% 旁路（静默丢弃）

融合权重是**四选一 `if/elif` 分支**，位于 `src/core/models/enhanced_predictor.py:3006-3033`：

| 行号 | 分支 | 运行时是否命中 |
|---|---|---|
| `:3006` | `if model_weights is not None`（显式权重） | 否 |
| `:3010` | `elif self._strategy_weights is not None`（策略权重） | **是（恒命中）** |
| `:3019` | `elif is_rl_experimental_enabled() and use_rl and ...` | 否（被 :3010 抢占） |
| `:3028` | `else: weights = self._get_dynamic_weights(...)` | **否（永不执行）** |

- `:3028` 分支内含 **pkl 基线 + regret + 经验回放(ERP) + 弱模型惩罚**，是本系统「学习改变融合」的唯一落地点，**当前永不执行**。
- 运行时实证：`logs/final_prediction.json` 与 `logs/pre_sale_prediction.json` 中 wan/qian/bai/shi/ge 五个位置的 `weights_used` **全部恒等**于 `selected_strategy_config.model_weights` = `{stacking 0.2933, hmm 0.08, copula 0.08, bsts 0.1533, mamba 0.1867, itransformer 0.2067}`，`strategy_driven=True`，`ensemble_method=voting`。
- 同期另两套学习权重互不相同且均未落盘：regret = `{stacking 0.2482, hmm 0.1504, copula 0.1505, bsts 0.1003, mamba 0.1505, itransformer 0.2000}`；ERP = `{stacking 0.2236, hmm 0.1496, copula 0.1587, bsts 0.1207, mamba 0.1413, itransformer 0.2061}`。
- 日志出现 **2466 次** `[dynamic_weights] 应用 regret 权重` 与 **2466 次** `应用经验回放权重调整`——`self.weights` 确实每轮被改写，但**在 `:3010` 被抢占，最终融合零贡献**。
- 计算发生在 `src/core/models/enhanced_predictor.py:3036-3043`（`p_fused` 加权和）。

> 这是「静默成功」的典型形态：日志、报告、台账全部显示成功，实际决策零变化。客户对此零容忍。

### 2.2 【第二重大】OC 观测层失真

| 失真点 | 证据 | 真相 |
|---|---|---|
| regret 状态谎报 | `src/core/observability/oc_control.py:70` 输出硬编码字符串 `"REAL(default OFF: regret_apply=false)"` | 真实配置 `config/scheduler_config_v8.json:53` 为 `"regret_apply": true`（同文件 `:54` `"regime_apply": true`）；OC 的 verdict 与真源相反 |
| regime 观测路径错位 | `src/core/observability/oc_control.py:83` → `models/regime_exploiter_state.json` | 生产实际读 `logs/regime_state.json`（`src/core/adaptive/regime_router.py:30` `STATE_PATH`；`src/core/models/enhanced_predictor.py:2418` 调用 `load_regime()`） |
| OC 自检缺位 | `reports/daily/observability_center_2026-10-28.md`：全程 3.5s，自述「v1 只读聚合，未改动任何既有文件 / 生产主链 / contract-lock」；3 个门控重检脚本 `exit=None (skipped)` | OC 无法发现「观测对象 ≠ 生产对象」这类失真，其结论不可作为验收依据 |

### 2.3 学习产物零消费 / 锁死清单

| 断点 | 证据（file:line） | 现状 |
|---|---|---|
| `models/weight_set_recommendation.json` | 产出 `src/core/evaluation/weight_set_evaluator.py:41`（`RECOMMENDATION_PATH`）、`:300`（`schema: weight_set_recommendation.v1`） | 含 8 个权重方案 + Brier/NLL/ECE/置换 p（例：`drop_itransformer` ΔNLL −0.0351、perm_p=0.0140）；**全仓零生产消费方**，mtime 停在 10-19 |
| `logs/feature_policy.json` | 写于 `src/core/self_learning.py:4875-4911` | `src/core/features/**` **无任何读方**；`:4875` 的 docstring 谎称「engineer.extract_all_features 读取应用」——**学习→特征层唯一通道，末端悬空且对外谎报** |
| `logs/applied_strategy_weights.json` | 读于 `src/core/models/enhanced_predictor.py:2434-2457` | **双死锁**：`:2443` `_phase2_ab_active()` 拦截（`logs/phase2_ab_experiment.json` status=`paused`）+ `:2448` `_is_evidence_fresh(..., 24*30)` 30 天新鲜度（文件 mtime 2026-09-08） |
| OC 学习写回 | `src/core/observability/oc_learning_writeback.py:41` `LEARNING_WRITEBACK_ACTUATORS: frozenset[str] = frozenset()`（空集）；`:74-86` `landable()` 四重锁 | 四重锁：白名单 ∧ `SEA_REGISTRY` ∧ `OC_LEARNING_WRITEBACK=1` ∧ `OC_APPLY_ENABLED`，结构性零落地；台账 `logs/oc_promotion_ledger.jsonl` 与 `logs/oc_decisions/learning_writeback_ledger.jsonl`（`:51` `LEDGER_REL`）**文件不存在** |
| `models/strategy_combo_weights.json` | 产出 `strategy_adaptor.py:34` | 仅 knowledge_graph 读，不进融合 |
| 融合温度 | `src/core/models/enhanced_predictor.py:4208`（`temperature = 0.5 + 1.5*entropy`，clip `[0.5, 2.0]`） | 硬编码，无学习产物可写 |
| 融合/投票混合系数 | `src/core/models/enhanced_predictor.py:3096-3099`（`fused_weight, voted_weight = 0.35, 0.65`） | 硬编码，无学习产物可写 |
| 投票秩权 | `src/core/models/enhanced_predictor.py:4243-4257`（`rank_weight = 0.5 / 0.35 ...`） | 硬编码，无学习产物可写 |
| 反饥饿下限 | `src/core/constants.py:19-20`（`STACKING_MIN_PROB = 0.04`、`STACKING_MIN_RATIO = 0.30`） | 硬编码，无学习产物可写 |
| signal_gate 选择性锐化 | `src/core/models/enhanced_predictor.py:3542`（`if _sg.get("auto_apply") and result`） | `config/scheduler_config_v8.json:135-150` signal_gate 段键为 `enabled / note / baseline / threshold_grid / min_n / gate_mode / max_stat_gate`，**无 `auto_apply` 键** ⇒ 恒 False；verdict 恒 `BELOW_GATE`（p_max=0.8593） |
| K5 训练指导 / L1 软偏置 | `config/scheduler_config_v8.json:181` `"k5_training_enabled": false`（`:178-180` `observe_enabled=true` / `soft_bias_enabled=true` / `hard_set_enabled=false`） | K5 训练侧通道 OFF；整包待命 |
| 科研超参锁 | `config/scheduler_config_v8.json:120` `"research_lock_enabled": true` | 配置已 ON，但下游消费方未核实（见 §6 Q4） |

### 2.4 特征层硬约束（新信号进特征层的门）

| 约束 | 证据 | 含义 |
|---|---|---|
| 契约锁 171 列禁动态覆写 | `src/app/auto_scheduler_v8.py:1962-1966`：`lock = load_contract_lock()` 存在时**直接 return** | 学习产物无法在训练侧改列 |
| 特征层只有重排+补 0，无 add-column | `src/core/features/engineer.py:2629-2711`（`if honor_contract:` 分支） | 新特征**无写入通道** |
| 列对齐双门 | 预测侧 `src/app/auto_scheduler_v8.py:2197-2307`（缺失 >20% → ModelError）；推理侧 `src/core/models/enhanced_predictor.py:2116-2186`（缺失 >0.2*dim → refused） | 列数变化会同时撞两道门 |
| 新特征三重门 | `src/core/features/auto_feature_learner.py:254`（三重门控 docstring：FDR-BH + 置换检验 + 样本外增益门）；阈值 `src/core/self_learn_guidance/constants.py:19-20`（`N_PERM_MIN=200`、`N_MIN=50`、`FDR_ALPHA=0.05`） | 门本身存在但 `config/scheduler_config_v8.json:64` `"auto_feature_discovery": false` **未启用** |

---

## 3. 用户故事

| # | 用户故事 |
|---|---|
| US-1 | 作为**运维者**，我希望看到学习产物对最终权重的影响被量化并留痕，而不是被静默丢弃——即 `final_prediction.json` 的 `weights_used` 能反向追溯到「哪几条学习结论、各贡献了多少 Δw」，否则我无法判断系统到底在不在学习。 |
| US-2 | 作为**运维者**，我希望当某个学习产物被拒绝应用时，日志给出**具体的拒绝原因**（未过 FDR / 样本外增益不稳 / 证据过期 / A/B 未 RUNNING），而不是只有一行 `维持 control(默认融合)` 的 `logger.debug`，否则我与「根本没跑」无法区分。 |
| US-3 | 作为**科研负责人**，我希望 OC 报告里写的 `regret_apply` / regime 状态直接来自配置真源与生产真读路径，而不是硬编码字符串，否则我据 OC 做决策等于据谎言做决策。 |
| US-4 | 作为**科研负责人**，我希望每一份学习产物都有明确的「消费者名单」；凡是没有生产消费方的产物，在报告中被明确标注为 `UNCONSUMED / SHADOW`，而不是被标成 `REAL` 让我误以为它已在生效。 |
| US-5 | 作为**客户（审计方）**，我希望任何一次学习驱动的权重/超参变更都能一键回滚到「与改造前逐位一致」的状态，且回滚不依赖重新训练。 |
| US-6 | 作为**运维者**，我希望融合超参（温度、混合系数、投票秩权、反饥饿下限）从代码常量升级为**可学习、可写回、可回滚**的参数对象，这样「学习」才不只是改 6 个模型权重而已。 |
| US-7 | 作为**客户（审计方）**，我希望系统的诚实性优先于指标好看：当 i.i.d. 数学上限决定了不可能有稳定增益时，系统应当明确报告「无增益、维持不变」，而不是通过放宽门控制造"在动"的假象。 |

---

## 4. 需求池（P0 / P1 / P2）

> 说明：P0 = Must have（本迭代必须）；P1 = Should have；P2 = Nice to have。
> 「违反红线风险」列对应第 5 节三条红线 R1（契约 171 列禁弱化）/ R2（i.i.d. 上限不可承诺）/ R3（敌不动我不动）。

### 4.1 P0 —— 消除静默旁路 + 观测去失真 + 打通第一条零消费产物

#### P0-1 融合权重仲裁层（Fusion Weight Arbiter）：消除静默旁路

| 项 | 内容 |
|---|---|
| **做什么** | 将 `src/core/models/enhanced_predictor.py:3006-3033` 的四选一 `if/elif` 重构为 `_resolve_fusion_weights(...)`：**收集全部候选权重源 → 按仲裁模式裁决 → 输出最终权重 + 仲裁台账**。候选源含：① 显式 `model_weights`（`:3006`）；② 策略权重 `self._strategy_weights`（`:3010`）；③ RL 权重（`:3019`）；④ `_get_dynamic_weights(...)`（`:3028`，含 pkl 基线 + regret + ERP + 弱模型惩罚）。仲裁模式：`strategy_override`（**默认，位等价现状**）/ `learned_delta`（策略权重为锚，叠加带 clip 的学习 delta）/ `arbitrated`（按证据打分择优）。 |
| **触及 file:line** | `src/core/models/enhanced_predictor.py:3006-3033`（重构分支体，对外行为不变）；`:3036-3043`（`p_fused` 计算保持不变）；新增台账写入 `logs/fusion_weight_arbitration_<cycle>.jsonl` |
| **验收标准** | ① 每周期台账条目数 = 位置数 × 每位置融合次数（基线期望 5 位置全覆盖，零缺条）；② 每条含 4 个候选权重向量 + 各自 `adopted/rejected` + `reject_reason`；③ 默认 `strategy_override` 模式下，`weights_used` 与 `selected_strategy_config.model_weights` 逐位相等（bit-level 零变化，可用 `final_prediction.json` 对拍）；④ 切 `learned_delta` 后 `weights_used` ≠ 策略权重，且 `Δw` 可分解归因到具体产物（regret / ERP / weight_set）及其统计量（ΔNLL、perm_p、q 值）。 |
| **违反红线风险** | R2：验收只看「可归因性/可审计性」，**不得以命中率提升为验收指标**；R3：默认模式必须位等价现状，不允许默认就改数；R1：不触碰 `feature_cols`，零风险。 |

#### P0-2 OC 观测去失真 + 观测源一致性自检

| 项 | 内容 |
|---|---|
| **做什么** | ① `src/core/observability/oc_control.py:70` 的硬编码 verdict 改为**读配置真源** `config/scheduler_config_v8.json:53`（`regret_apply`）/ `:54`（`regime_apply`）；② `:83` regime 观测路径改为 `logs/regime_state.json`（对齐 `src/core/adaptive/regime_router.py:30` 与 `src/core/models/enhanced_predictor.py:2418`），或同时报两条路径并标注 `production_source`；③ OC 新增 `source_consistency` 自检段：对每个 finding 给出 `observed_path` 与 `production_path`（后者从代码常量/配置解析），不一致即 verdict=`SOURCE_MISMATCH` 并计入报告首屏。 |
| **触及 file:line** | `src/core/observability/oc_control.py:70`、`:83`；新增 `source_consistency` 聚合段（OC 仍为只读，不写生产） |
| **验收标准** | ① OC 报告 `regret.verdict` 与 `config/scheduler_config_v8.json:53` 同值（`true` ⇒ 非 `default OFF`）；② `regime` 段路径 == `logs/regime_state.json`；③ `source_consistency` 覆盖现有全部 findings 键，覆盖率 100%，`SOURCE_MISMATCH` 数 = 0（修复后）；④ 三个门控重检脚本 `exit` 不再为 `None (skipped)`，或显式标注 skip 理由。 |
| **违反红线风险** | R3：OC 保持只读，仅修正"所见即所得"，不改变任何生产行为；零数值风险。 |

#### P0-3 学习产物消费台账（artifact → consumer 映射 + 谎报清零）

| 项 | 内容 |
|---|---|
| **做什么** | 建立并每周期产出 `logs/artifact_consumption_registry.json`：`{artifact, producer_file:line, consumer_file:line 或 null, consumed_at_fusion_point: bool, reported_status, truth_status}`。凡 `consumer == null` 或 `consumed_at_fusion_point == false` 的产物，其 `truth_status` 强制为 `UNCONSUMED / SHADOW`，**禁止在 OC / 日报中宣称 REAL/已生效**。首批纳入：`models/weight_set_recommendation.json`（`src/core/evaluation/weight_set_evaluator.py:41`）、`logs/feature_policy.json`（`src/core/self_learning.py:4875-4911`）、`logs/applied_strategy_weights.json`（`src/core/models/enhanced_predictor.py:2434-2457`）、`models/strategy_combo_weights.json`、OC 写回（`src/core/observability/oc_learning_writeback.py:41,74-86`）。同时**修正 `src/core/self_learning.py:4875` 的谎报 docstring**（宣称 engineer 会读，实际无读方）。 |
| **触及 file:line** | 新增台账产出（OC 侧或统一学习契约评估点，`config/scheduler_config_v8.json:289` 附近已有「统一学习契约唯一评估点」语义）；`src/core/self_learning.py:4875` docstring 更正 |
| **验收标准** | ① 台账覆盖上述 ≥5 个产物，每个含 `producer_file:line` 与 `consumer_file:line`（无消费方时显式 `null`）；② 全仓检索确认 `truth_status` 与真实读方一致（可用 grep 交叉验证）；③ 日报/OC 中不再出现「无消费方却标 REAL」的条目，谎报条目数 = 0。 |
| **违反红线风险** | R3：台账是观测改造，不改生产数值；R2：诚实标注优先级高于"好看"，符合"诚实报告优先于指标好看"。 |

#### P0-4 打通第一条零消费产物：`weight_set_recommendation` 影子接入 + 双门

| 项 | 内容 |
|---|---|
| **做什么** | 将 `models/weight_set_recommendation.json`（`src/core/evaluation/weight_set_evaluator.py:41,300`）接入 P0-1 仲裁层作为**候选源之一**，默认 `shadow` 模式：读取 → 与策略权重比对 → 输出 ΔNLL / Brier / ECE / perm_p / q 值到台账，**但不改变最终权重**。仅当同时满足 ① 配置 `weight_set_apply=true`（默认 false）；② 双重门（FDR-BH q<0.05 ∧ 样本外增益在 ≥2 个滚动窗口同向稳定）；③ 文件新鲜度 <30 天（当前 mtime 10-19，需产出方每周期刷新）时，才转入 `applied`。先修「产出方不刷新」问题。 |
| **触及 file:line** | `src/core/evaluation/weight_set_evaluator.py:41`（产出方，增加每周期刷新保证）；消费侧落在 P0-1 仲裁层（新增代码，不侵入 `src/core/models/enhanced_predictor.py:3036-3043`） |
| **验收标准** | ① 台账每周期出现 `weight_set_recommendation` 候选及其 gate 结论（pass/fail + 具体失败门）；② 默认 shadow 下 `weights_used` 与策略权重逐位相等；③ `weight_set_recommendation.json` mtime 在每周期收口后 <24h；④ 门控结论可复算（给定同一份输入文件，gate 判定可重放）。 |
| **违反红线风险** | R2：双门默认关闭，不放宽任何既有门限换"在动"；R3：默认影子零行为变化；R1：只影响融合权重，不触碰 171 列。 |

### 4.2 P1 —— 融合超参外置 + 其余通道接通

| # | 做什么 | 触及 file:line | 验收标准 | 违反红线风险 |
|---|---|---|---|---|
| **P1-1** | **解除 `applied_strategy_weights` 双死锁**：① `logs/phase2_ab_experiment.json` status=`paused` 的根因诊断与状态可见化（是重启实验，还是该通道改走别的门）；② `:2448` 30 天新鲜度与文件 mtime 2026-09-08 的冲突：要么产出方恢复刷新，要么明确该通道退役并注销（避免"存在但不生效"的第四类静默） | `src/core/models/enhanced_predictor.py:2434-2457`（`:2443`、`:2448`） | 该通道在台账中状态唯一确定（RUNNING-生效 / PAUSED-待命-已说明 / RETIRED-已注销），不存在"未定义态" | R3：解锁必须过门，不得为"在动"而动 |
| **P1-2** | **融合超参外置为可学习参数**：温度（`src/core/models/enhanced_predictor.py:4208`）、融合/投票混合系数（`:3096-3099`）、投票秩权（`:4243-4257`）、反饥饿下限（`src/core/constants.py:19-20`）迁入 `config` 参数对象 + 学习写回通道（带 clip 边界与逐参数开关） | `enhanced_predictor.py:4208 / :3096-3099 / :4243-4257`；`src/core/constants.py:19-20`；配置新增段 | ① 4 类超参全部可从配置读取（默认值 == 当前硬编码值，位等价）；② 每参数独立开关 + 上下界 clip；③ 写回留痕到台账，可回滚 | R3：默认值零变化；R2：超参寻优不得以命中率为目标，须以 NLL/Brier/ECE/校准为目标 |
| **P1-3** | **signal_gate 选择性锐化接通**：为 `config/scheduler_config_v8.json:135-150` signal_gate 段补 `auto_apply` 键（默认 false），使 `src/core/models/enhanced_predictor.py:3542` 的锐化分支可被显式启用；启用后每周期记录 `gate_verdict / p_max / 是否锐化 / 锐化幅度` | `config/scheduler_config_v8.json:135-150`；`enhanced_predictor.py:3542` | ① 默认 false 时行为与当前逐位一致（verdict 恒 BELOW_GATE）；② 启用后锐化事件 100% 留痕、可复算；③ 锐化后的覆盖率/ECE 变化可观测 | R2：i.i.d. 下期望 verdict 恒 BELOW_GATE；不得为了出现 PASS 而调低 α |
| **P1-4** | **OC 学习写回四重锁分级解锁**：对 `src/core/observability/oc_learning_writeback.py:41`（空白名单）、`:74-86`（四重锁）做分级：L0 只记台账（当前）、L1 白名单按产物逐个放行（`weight_set_recommendation` 优先）、L2 开启 ENV 开关、L3 全开；每级需客户书面批准；台账 `logs/oc_decisions/learning_writeback_ledger.jsonl`（`:51`）必须先真实产生 | `oc_learning_writeback.py:41`、`:51`、`:74-86` | ① L0 阶段台账条目数 > 0（当前文件不存在 = 0）；② 每级解锁有独立开关与回滚；③ `landable()` 返回的具体拒绝原因 100% 写入台账 | R3：默认仍全锁；R2：解锁不代表放宽统计门 |
| **P1-5** | **`logs/feature_policy.json` 接通特征层（只读列、不改列数）**：先打通 `drop_features` / 特征权重语义到 `src/core/features/**`，形成真实读方；同步更正 `src/core/self_learning.py:4875` docstring | 产出 `src/core/self_learning.py:4875-4911`；消费侧 `src/core/features/engineer.py:2629-2711` 附近（**仅在不违反 171 列契约前提下**） | ① 存在真实读方且可被 grep 验证；② 列数仍恒为 171，契约锁未弱化；③ 每次应用留痕 | **R1 高风险**：任何涉及列集合的改动必须过契约 171 列门禁，默认只允许"不减列"的权重型应用；否则维持 SHADOW |

### 4.3 P2 —— 特征层扩展与整包启用

| # | 做什么 | 触及 file:line | 验收标准 | 违反红线风险 |
|---|---|---|---|---|
| **P2-1** | **特征层 add-column 通道 + 三重门启用**：在 `src/core/features/engineer.py:2629-2711` 与 `src/app/auto_scheduler_v8.py:1962-1966` 设计"只增不减"的新列追加通道（既有 171 列顺序/取值零变化），并启用 `config/scheduler_config_v8.json:64` `auto_feature_discovery`；三重门按 `src/core/features/auto_feature_learner.py:254` 与 `src/core/self_learn_guidance/constants.py:19-20`（`N_PERM_MIN=200`/`N_MIN=50`/`FDR_ALPHA=0.05`）执行 | `engineer.py:2629-2711`；`auto_scheduler_v8.py:1962-1966`、`:2197-2307`；`enhanced_predictor.py:2116-2186`；`config:64` | ① 既有 171 列逐位不变；② 新列需过阶段A OOS lift ≥0.5pp → 阶段B 置换 p<0.01 → FDR-BH q<0.05；③ 两侧列对齐门（20% / 0.2*dim）均不触发 | **R1 直接相关**：这是全 PRD 中唯一触碰契约列集合的需求，**必须客户书面批准 + 独立分支 + 位等价回退**；R2：i.i.d. 下期望长期 0 个新特征过门，这是正确稳态而非失败 |
| **P2-2** | **K5 训练指导 / L1 软偏置接通**：`config/scheduler_config_v8.json:181` `k5_training_enabled`、`:178-180` `observe/soft_bias/hard_set` 的分级启用与消费验证 | `config/scheduler_config_v8.json:178-181` | 启用后主链数值行为变化 100% 留痕；`hard_set_enabled` 保持代码级恒 false | R3：默认不变；R2：不得以命中率验收 |
| **P2-3** | **科研超参锁闭环验证**：核实 `config/scheduler_config_v8.json:120` `research_lock_enabled: true` 的下游真实消费方，补齐"锁 → 训练 → 预测 → 复盘"的证据链；若无消费方，按 P0-3 降级为 SHADOW | `config/scheduler_config_v8.json:119-120`；训练侧消费方待定位 | 锁的每一条写入都有对应读取记录；或明确标注 UNCONSUMED | R3：仅观测与补链，不改变行为 |

---

## 5. 约束与红线

### 5.1 三条不可逾越的红线

| 编号 | 红线 | 在本 PRD 中的落实方式 |
|---|---|---|
| **R1** | **契约 171 列禁弱化**：真源 `models/enhanced_predictor_v10.pkl` 顶层 `feature_cols`；学习信号只能**叠加**，禁止改/删既有列，禁止弱化 contract-lock | P0 全部不触碰特征列；P1-5 限定为"只读列 / 权重型"；P2-1 是唯一触碰点，需独立批准 + 只增不减 + 位等价回退 |
| **R2** | **i.i.d. 数学上限不可承诺**：排列五完美 i.i.d.，Top-8≈0.80 是伯努利噪声上限（top1=10% / top8=80%）。**任何方案不得以提升命中率为验收指标**；改变权重/策略必须过 FDR + 样本外稳定增益双门，否则默认不应用。**诚实报告优先于指标好看** | 本 PRD 全部验收标准均为「可审计 / 可归因 / 可回滚 / 位等价」类，**无任何一条含命中率**；所有学习生效路径默认关闭，双门不放松 |
| **R3** | **敌不动我不动**：默认动作是不变；不得为了让指标"在动"而放宽门控——那等于伪造信号 | 所有 P0 默认模式均为「位等价现状 / 影子 / 只读」；任何"在动"都需要显式配置 + 门控通过 + 台账留痕 |

### 5.2 工程约束

| 约束 | 说明 |
|---|---|
| 内存 | 本机仅 7907MB；numpy 2.4.4，**禁止引入 TensorFlow / torch** |
| 生效时点 | 日循环每晚 22:00 起，改动只在下一周期 22:00 生效；禁止动生产主路径不变量 |
| 版本控制 | git 仅本地提交，不推远端（未经客户明确批准） |
| 自愈三层 | L1 guard 60s / L2 sentinel 5min / L3 22:00，任何改动不得破坏 |
| 契约列对齐 | 预测侧 `src/app/auto_scheduler_v8.py:2197-2307`（缺失 >20% → ModelError）；推理侧 `src/core/models/enhanced_predictor.py:2116-2186`（缺失 >0.2*dim → refused） |

### 5.3 非目标（Explicit Non-Goals）

1. **不追求命中率提升**——i.i.d. 下不存在可持续的提升手段（R2）。
2. **不重构 6 模型 / 不更换训练框架**——本迭代只做"学习产物的消费链路"。
3. **不启用 P2-1 的契约列变更**，除非客户书面批准。
4. **不把 OC 改造为可写层**，除非第 6 节 Q3 拍板。

---

## 6. 验收标准（总验收，全部可测量、不含命中率）

| # | 验收标准 | 测量方式 | 目标值 |
|---|---|---|---|
| **A1** | 融合权重可归因：`final_prediction.json` 中每个位置的 `weights_used` 与策略权重的差异（或"零差异"），可归因到具体学习产物与具体统计量 | 对拍 `logs/final_prediction.json` 与 `logs/fusion_weight_arbitration_<cycle>.jsonl` | 5/5 位置归因链路可复现 |
| **A2** | 静默旁路清零：不存在「日志记录『应用 N 次』但最终融合零贡献且无拒绝留痕」的产物 | 遍历台账，统计 `applied_in_log == true AND contributed Δw == 0 AND reject_reason == null` 的条目 | **= 0** |
| **A3** | 默认模式位等价：`strategy_override` 默认模式下，全链路数值输出与改造前逐位一致 | 用周期 10-27 的 `weights_used`（`{stacking 0.2933, hmm 0.08, copula 0.08, bsts 0.1533, mamba 0.1867, itransformer 0.2067}`）做回归基线对拍 | 差异 = 0（浮点逐位） |
| **A4** | OC 观测无失真：OC 报告的 verdict 与配置真源、生产真读路径一致 | 比对 `reports/daily/observability_center_*.md` 与 `config/scheduler_config_v8.json:53,54` 及 `logs/regime_state.json` | `SOURCE_MISMATCH` 数 = 0 |
| **A5** | 谎报清零：无任何学习产物在报告中被标为 REAL 却没有生产消费方 | 比对 `logs/artifact_consumption_registry.json` 与日报/OC | 谎报条目 = 0 |
| **A6** | 至少一条零消费产物被真实消费：`weight_set_recommendation` 进入仲裁候选并产生 gate 结论 | 台账中该候选条目数 | ≥ 1 / 周期（默认 shadow） |
| **A7** | 门控未被放松：所有统计门（FDR-BH q<0.05、置换 p<0.01、N_PERM_MIN=200、N_MIN=50）阈值与改造前一致 | 配置/常量 diff | diff = 0 |
| **A8** | 每周期回归不劣化：26/26 任务 SUCCESS、失败 0、总耗时不超过 10-27 基线 7878.9s × 1.15 | 日循环 summary | 满足 |
| **A9** | 回滚可用：每个已启用的学习通道均可在单一配置开关下回到位等价状态，且无需重训 | 回滚演练（配置改回 + 下一周期对拍 A3） | 100% 通道通过 |
| **A10** | **反向验收（诚实性）**：若某周期所有学习产物均未过门，系统必须明确输出「本周期无学习落地，维持不变」，不得输出任何"已应用/已优化"表述 | 日报与 OC 文案检查 | 表述与台账一致，100% |

---

## 7. 待确认问题（需客户拍板）

| # | 问题 | 备选方案 | 产品建议 |
|---|---|---|---|
| **Q1** | **学习权重与策略权重冲突时，谁优先？** 当前是策略权重在 `src/core/models/enhanced_predictor.py:3010` 恒命中，学习权重被 100% 旁路 | (a) 二选一：策略优先（现状，学习永不生效）；(b) 二选一：学习优先（策略被旁路，风险对称）；(c) **新增仲裁层**：策略权重为锚，学习产物以带界 delta 形式叠加，冲突时由仲裁器按证据裁决并留痕 | **建议 (c)**。二选一只是把静默旁路换到另一侧；仲裁层能把"谁赢了、为什么赢"变成可审计事实，符合客户"完全消费 + 可追责"的诉求 |
| **Q2** | **是否允许学习产物改变 top_k、温度（`enhanced_predictor.py:4208`）、混合系数（`:3096-3099`）、投票秩权（`:4243-4257`）、反饥饿下限（`src/core/constants.py:19-20`）等超参？** | (a) 只允许改 6 模型融合权重；(b) 允许改权重 + 温度/混合系数（有界）；(c) 允许改全部超参（含 top_k），每参数独立开关 + clip 上下界 | **建议 (b) 起步**：先开放"连续、有界、可 clip、不影响契约列"的参数；`top_k` 涉及输出集合规模，**建议单列 Q2.1 单独批准** |
| **Q3** | **OC 是否从「只读聚合」升级为「可写回的治理层」？若可，四重锁如何分级解锁？** 现状 `src/core/observability/oc_learning_writeback.py:41` 白名单空集 + `:74-86` 四重锁，台账文件根本不存在 | (a) 维持只读（OC 只做观测与谎报清零）；(b) L1 只放行 `weight_set_recommendation` 一个产物；(c) 按产物逐个放行；(d) 全开 | **建议先 (a) + 台账真实产出**，观察 ≥5 个周期后按产物逐个放行 (b)→(c)；**不建议 (d)**。四重锁是设计意图，应在 SEA 预注册完成后再逐级开，而不是一次性解开 |
| **Q4** | **分阶段落地还是一次性？每阶段的回滚方案？** 另需确认：`config/scheduler_config_v8.json:120` `research_lock_enabled: true` 但下游消费方未核实，是否纳入本次闭环核查范围？ | (a) 一次性全量（P0+P1+P2 同期上）；(b) **三阶段**：S1 = P0（观测与仲裁，默认位等价）→ S2 = P1（超参外置与通道接通）→ S3 = P2（特征层，需单独批准） | **建议 (b)**：S1 零行为变化、风险最低且直接回应"静默旁路"；S2 需 Q1/Q2 拍板；S3 触碰 R1，必须单独批准。每阶段以「配置开关 + 位等价回退」为回滚方案，无需重训 |
| **Q5**（补充） | `logs/applied_strategy_weights.json` 双死锁（A/B `paused` + mtime 2026-09-08 超 30 天）如何处理？ | (a) 重启 A/B 实验；(b) 该通道退役并注销（从台账移除）；(c) 换门（改由仲裁层统一管理） | **建议 (c)**：与 Q1 的仲裁层合并，避免再出现"存在但不生效"的第四类静默 |

---

## 8. 风险与回滚

| 需求 | 主要风险 | 触发信号 | 最小回滚路径（不重训、不改数据） |
|---|---|---|---|
| **P0-1 仲裁层** | 重构 `enhanced_predictor.py:3006-3033` 分支体时误改 `p_fused`（`:3036-3043`）语义 | A3 对拍出现非零差异；`weights_used` 与策略权重不相等（默认模式下） | 配置 `arbitration_mode=strategy_override`（默认）；若仍不等，回滚该文件至改动前版本——重构体对外行为等价，回滚无需重训 |
| **P0-2 OC 去失真** | 读取配置真源时路径/键名解析失败，导致 OC 段缺失 | OC 报告出现 `MISSING` / `SOURCE_MISMATCH` 激增 | OC 为只读旁路，直接恢复 `:70`/`:83` 原实现即可；不影响主链任何数值 |
| **P0-3 消费台账** | 台账覆盖不全，把"有消费方"误判为 `UNCONSUMED`，反向制造新的谎报 | A5 出现误判（grep 交叉验证失败） | 台账为观测产物，停产出即恢复原报告口径；不改生产读方 |
| **P0-4 weight_set 影子接入** | 门控被误开导致权重在证据不足时改变 | A7 门限 diff ≠ 0；A3 对拍非零差异 | 配置 `weight_set_apply=false`（默认）→ 立即回到 shadow，最终权重逐位回退；因 P0-1 默认 `strategy_override`，双重保险 |
| **P1-1 双死锁解除** | 解锁后引入未经 A/B 验证的行为变化 | 台账出现 `undefined` 状态 | 恢复 `_phase2_ab_active()` 拦截（`:2443`）；通道转 `RETIRED` 注销 |
| **P1-2 超参外置** | clip 边界设置不当导致分布退化（如温度越界使概率坍缩） | ECE / 覆盖率越界；反饥饿下限触发 | 逐参数开关回 false → 值回落到硬编码默认（`temperature` 公式、`0.35/0.65`、`rank_weight`、`0.04/0.30`），位等价 |
| **P1-5 feature_policy 接通** | **触碰 R1**：任何列集合变化破坏 171 列契约 | 契约锁校验失败；列对齐门（20% / 0.2*dim）触发 | 立即恢复 SHADOW；契约锁 `src/app/auto_scheduler_v8.py:1962-1966` 本身禁止动态覆写，构成天然回滚边界 |
| **通用** | 改动影响三层自愈（L1 60s / L2 5min / L3 22:00） | 日循环 26/26 变 FAIL；耗时超 7878.9s×1.15 | 全部改动走 22:00 下一周期生效；异常时回退配置开关 + 回滚文件，自愈链不受影响 |

---

## 9. 落地建议（供架构阶段参考，非本 PRD 承诺）

1. **先观测、后生效**：S1 阶段（P0 全套）默认位等价，先把"看得见"修对（A2/A4/A5），再谈"让它动"。
2. **一切学习生效路径默认关闭**，启用需显式配置 + 双门 + 台账，符合 R3。
3. **仲裁层是单点收敛口**：所有学习产物最终只通过 P0-1 一个出口影响融合，避免出现新的旁路分支。
4. **i.i.d. 稳态预期**：本系统长期正确状态很可能是「绝大多数周期无学习落地」（R2）。这应当被写成产品预期，而不是被当作缺陷修复。

---

*文档结束 · 全部引用均为 file path + line number 实证，无推测表述；本 PRD 未修改任何生产代码。*
