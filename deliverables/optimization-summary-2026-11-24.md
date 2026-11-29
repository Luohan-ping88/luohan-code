# PL5 监督子系统：运行优化总结与升级换代技术方案（客户审阅版 / 待决策）

> 生成日期：2026-11-24
> 分支：`fix/dtz-stage1-nonhotpath`（最新提交 `98001a6`）
> 证据范围：`deliverables/supervisory/supervisor_20261122~20261124.md`、`logs/supervisor_snapshot.json`、`models/auto_action_state.json`、`models/auto_action_verify_state.json`、`logs/auto_action_*ledger.jsonl`，以及提交 `182a49e` / `56aa404e` / `2bf4208` / `98001a6` 的代码与测试。
>
> ⚠️ **本文档为「方案审阅」，不含任何实施动作。** 文中第 5 节的升级方案均为建议，是否实施、实施哪些，由客户在第 7 节决策点拍板后再行启动。

---

## 1. 一页结论（Executive Summary）

1. **监督子系统已上线并稳定运转**：六维只读监督每周期产出报告与结构化快照；闭环动作仲裁—执行—验证回灌（Verify+Learn）—熔断全链路已落地（提交 `182a49e`，2026-11-22），随后修复了熔断空转 / no_edge 判定 / pending 计时三类缺陷（提交 `56aa404e`）。全量单元回归 **3108 passed / 4 skipped / 0 failed**，O-8 生产零写入哨兵硬失败 **0**。
2. **闭环动作回路当前处于「健康阻断下的正确空转」**：生产 `mode=apply` 已开启，但近 2 个周期（2026312、2026313）六维 `overall=FAIL`，仲裁器按设计阻断一切训练动作 → 连续 2 次 `decision=blocked`，`tracking` 中只有 `observe`，**尚未积累到任何真实动作的验证样本**。这是 fail-closed 的正确行为，但也意味着验证/熔断阈值（`no_edge_threshold=3`、`failure_threshold=3`、`pending_max_cycles=2`、`cooldown_cycles=1`）全部仍为出厂先验值，无数据可用于调优。
3. **存在 3 个持续性异常，监督已观测但闭环尚未对其采取动作**：
   - ① 训练维 `FAIL`：`workflow_status=running` 但 `train_tasks` 全部 `completed`，疑似 workflow 状态机未正常收口（连续 11-23、11-24 两天）。
   - ④ 函数应用维 `WARN` 连续 3 天：20 项特征 **0 项过门**、5 项结构不可达、`feature_coverage=0.0`。
   - 模型退化登记持续：`copula` DEGENERATE、`hmm`/`bsts` NEAR_FROZEN（窗口 2026230~2026312，90 期）。
4. **核心决策请求**：是否授权启动升级换代？建议优先推进 **方案 A（健康阻断分级、只读动作豁免）** 与 **方案 D（闭环统计并入报告）**——两者低风险、可快速打破「无样本→无法调参」的死锁；其余方案（扩展动作白名单、阈值数据驱动调优、六维判定精度升级）在 A 积累样本后再排期。

---

## 2. 最近运行状态总结

### 2.1 六维态势三日趋势

数据来源：`deliverables/supervisory/supervisor_20261122.md`、`supervisor_20261123.md`、`supervisor_20261124.md` 与 `logs/supervisor_snapshot.json`（schema `pl5.supervisor/1.1`）。

| 维度 | 11-22 | 11-23 | 11-24 | 趋势/备注 |
| --- | --- | --- | --- | --- |
| 总览 overall | 🟡 WARN | 🔴 FAIL | 🔴 FAIL | 11-23 起因训练维转 FAIL 而整体 FAIL |
| ① 训练推理运行态 | WARN | **FAIL** | **FAIL** | 11-23 起 `workflow_status=running` 但子任务全 completed |
| ② 逻辑策略 | PASS | PASS | PASS | 信息哨兵 87→89 期、无告警，信号门 `BELOW_GATE` 无 edge |
| ③ 智能学习回灌 | PASS | PASS | PASS | 最近动作 `logic_adjustment_and_validation`，置信度 0.5；锁箱 11 期、0 断档 |
| ④ 函数的应用 | **WARN** | **WARN** | **WARN** | 连续 3 天 20 项特征 0 过门、5 项结构不可达、coverage=0.0 |
| ⑤ 超参数激活 | PASS | PASS | PASS | `best_hyperparams_applied=True`，选中 `stacking`，6 组策略 |
| ⑥ 链路闭环态 | WARN | WARN | WARN | 周期不变量 6/6 通过；`system_health=degraded`（1 项）；调度 29/29 成功 |

### 2.2 闭环动作回路运行实况

数据来源：`models/auto_action_state.json`（schema `pl5.auto_action/1.2`）、`models/auto_action_verify_state.json`（schema `pl5.auto_action_verify/1.0`）、`logs/auto_action_ledger.jsonl`、`logs/auto_action_verify_ledger.jsonl`。

| 项 | 实况 | 证据 |
| --- | --- | --- |
| 运行模式 | `apply`（真实执行已开启） | `auto_action_state.json: mode` |
| 决策周期数 | `decision_count = 2`（2026312、2026313） | `auto_action_state.json` |
| 最近两次决策 | 均 `decision=blocked`、`final_action=observe`、`will_execute=false` | `logs/auto_action_ledger.jsonl` 末 2 行 |
| 阻断原因 | 「链路不健康(overall=FAIL, closed_loop=WARN)，阻断训练」 | 仲裁器 `action_arbiter.py` L79-82 健康阻断分支 |
| 熔断状态 | `breaker` 全部关闭，`trip_count=0`；`guard.all_closed=true` | `auto_action_verify_state.json` |
| 真实动作执行样本 | **0**（`tracking` 仅含 `observe`，`verified/failed/ineffective` 全 0） | `auto_action_verify_state.json: tracking` |
| 仲裁置信度 | 0.7662（`super_learning` 建议为 `validate_signal`） | `auto_action_state.json: last_decision` |

> 解读：闭环回路「活着且在正确地拒绝动作」——当 `overall=FAIL` 时 `action_arbiter.arbitrate()`（[action_arbiter.py](file:///f:/PL5/src/core/supervisor/action_arbiter.py) L80-82）将一切训练动作降级为 `blocked`，这是设计内的安全护栏。但代价是：**自上线以来没有一个 `validate_signal` / `collect_more_data` / `incremental_retrain` 在 apply 模式下真正跑过**，Verify+Learn 回路因此拿不到样本，无法验证阈值标定是否合理，也无法触发一次真实的熔断开/合循环。这是当前最核心的「可观测但不可闭环」瓶颈。

### 2.3 持续性异常清单（监督已观测，闭环尚未动作）

| # | 异常 | 证据位置 | 持续 | 闭环当前反应 |
| --- | --- | --- | --- | --- |
| A1 | 训练 workflow `running` 未收口（子任务全 completed） | `logs/supervisor_snapshot.json: dimensions.training_runtime` | 11-23、11-24 | 触发 `overall=FAIL` → 健康阻断一切动作（含本应排查的只读动作） |
| A2 | 特征 0/20 过门、coverage=0.0、5 项结构不可达 | `function_application` 维 | 11-22 ~ 11-24 连续 3 天 | 仅报告，无对应闭环动作 |
| A3 | 模型退化：`copula` DEGENERATE、`hmm`/`bsts` NEAR_FROZEN | `training_runtime.evidence.model_degeneracy` | 窗口 90 期 | 仅报告 P0 建议，未联动降权/回退 |

---

## 3. 最近技术更新实况（2026-11-22 ~ 2026-11-24）

### 3.1 `182a49e` feat(supervisor)：六维监督 + 闭环三阶段落地
- 20 个文件，+3022 / -8；新增 `scripts/supervisor/{build_supervisor_report,run_auto_action}.py`、`src/core/supervisor/{action_arbiter,action_executor,action_verifier}.py`，并在 [auto_scheduler_v8.py](file:///f:/PL5/src/app/auto_scheduler_v8.py) 挂载 `task_supervisor_sweep`（任务 28）与 `task_auto_action_sweep`（任务 29），锚定 OC 快照之前、异常非阻断。
- 详见既有交付件 [optimization-summary-2026-11-22.md](file:///f:/PL5/deliverables/optimization-summary-2026-11-22.md)。

### 3.2 `56aa404e` fix(supervisor)：熔断空转 / no_edge 字段 / OC 依赖边（+482 / -25）
1. **熔断空转修复** — [action_verifier.py](file:///f:/PL5/src/core/supervisor/action_verifier.py) 的 `cycle_gap()`：当期号无法解析为整数时，退化为按 ISO 时间戳整日差近似周期数，避免畸形值令 `reset_after_cycles` 永不触发、熔断永远打不开/合不上。
2. **no_edge 判定量修正** — `validate_signal` 验证的真正判定量由 `fdr_edge`（25 格 FDR-BH 诊断量）改为 `edge_detected`；老状态文件缺 `edge_detected` 时回退 `fdr_edge` 保持兼容，`no_edge_streak` 改消费 `edge_detected`。
3. **pending 计时连续** — 同一动作连续执行且上一条仍 `pending` 时沿用其 `pending_since`，避免 `cooldown=1` 下每周期重置、`gap` 恒为 1 导致 `pending` 永不升级为 `ineffective`。
4. **OC 依赖边修正** — `auto_scheduler_v8.py` 中 OC 对监督任务的依赖声明补齐，防止 OC 取到未就绪快照。

### 3.3 `2bf4208` test(o116)：修复 O-116 哨兵 flaky 测试
- 与监督子系统无生产交集，但它是此前全量回归唯一失败项；改为效应强度区间扫描后转绿，使监督子系统所处的回归基线达到 **0 failed**。

### 3.4 `98001a6` feat(report)：自学习方向指导与科研摘要反映最新策略状态
- 2026-11-24；`src/app/email_sender.py`、`src/app/tasks/reporting.py`（+75 / -2）。让邮件报告中的自学习方向指导与科研摘要反映最新策略状态——与监督子系统「把闭环统计并入报告」的演进方向一致，可作为方案 D 的既有基础设施。

### 3.5 当前测试基线
- 聚焦回归（监督 + 报告模块，`-k "supervisor or action_ or auto_action or report"`）：**198 passed / 0 failed**。
- 最近一次全量单元回归（O-116 修复后）：**3108 passed / 4 skipped / 0 failed**；`O-8 生产零写入哨兵` 硬失败 **0**。
- 监督子系统相关测试文件：`test_supervisor_report.py`、`test_supervisor_sweep_wiring.py`、`test_action_arbiter.py`、`test_action_executor.py`、`test_action_verifier.py`、`test_auto_action_shadow.py`、`test_auto_action_sweep_wiring.py`、`test_lockbox_sweep_correctness.py`（覆盖点见 [optimization-summary-2026-11-22.md §7](file:///f:/PL5/deliverables/optimization-summary-2026-11-22.md)）。

---

## 4. 已完成优化总结与遗留

### 4.1 已完成
- 六维只读监督态势感知 + 结构化快照 + 行动建议（P0/P1/P2）。
- 闭环监督三阶段：影子仲裁（纯函数决策矩阵）→ 白名单真实执行（带冷却/逐动作开关/非阻断护栏）→ Verify+Learn 回灌与逐动作独立熔断。
- 接入主水线（任务 28/29），异常非阻断，不影响主链训练与预测。
- 修复熔断空转、no_edge 判定、pending 计时三类闭环缺陷；回归基线清零。

### 4.2 遗留（驱动本次升级方案）
1. **无真实执行样本** → 验证/熔断阈值全为先验，未经验证（§2.2）。
2. **健康阻断「全有全无」** → 链路不健康时连只读排查动作（`validate_signal`）也被一刀切阻断，反而失去排查机会（A1）。
3. **动作白名单窄** → 只有 3 个通用动作，无针对「特征 0 过门 / 模型退化 / workflow 卡死」的专用动作（A2、A3、A1）。
4. **闭环统计未进主报告** → 验证计数/熔断状态只在 `models/auto_action_verify_state.json` 与台账 jsonl 中，需人工翻文件，OC/邮件不可见。
5. **六维判定精度待升** → `training_runtime` 把「子任务完成但 workflow 未收口」直接判 FAIL 但 P0 建议较粗；`function_application` 连续 WARN 未分级/未联动。

---

## 5. 升级换代技术方案（建议菜单 · 待客户决策）

> 每条方案给出：背景证据 / 方案 / 价值 / 工作量与风险 / 依赖 / 推荐度。所有方案默认**先影子（shadow）验证、再 apply 灰度**，保留一键回退开关（见 §6.3）。

### 方案 A：健康阻断分级 + 只读动作豁免 【推荐·优先】
- **背景**：`action_arbiter.arbitrate()` L80-82 对 `overall=FAIL` 一刀切阻断；导致 A1 场景下连 `validate_signal` 这种只读重评估都被阻断，闭环拿不到样本（§2.2）。
- **方案**：在仲裁矩阵中按动作风险分级——把 `AUTO_EXECUTABLE_NON_RETRAIN` 中的只读类（`validate_signal`）标记为「健康阻断豁免」，即 `overall=FAIL` 时仍可执行只读排查动作；`collect_more_data`（写指令）与重训类仍受健康阻断。新增配置 `health_block.exempt_readonly`（默认 false，影子验证后再开）。
- **价值**：打破「无样本→无法调参」死锁；让链路不健康时监督能主动重评估信号门，加速 A1 排查；对生产零写入（validate_signal 只读）。
- **工作量**：中（改仲裁器 + 配置 + 测试矩阵扩充，约 1 处分支 + 1 配置段 + 回归用例）。
- **风险**：低（仅放开只读动作；可一键关回）。
- **依赖**：无。
- **推荐度**：★★★★★ —— 低风险、是其余方案的样本前提。

### 方案 B：闭环动作白名单扩展（专用动作）【中期】
- **背景**：当前 `ALLOWED_ACTIONS`（[action_arbiter.py](file:///f:/PL5/src/core/supervisor/action_arbiter.py) L19-26）只有 super_learning 既有 6 类；对 A2（特征 0 过门）、A3（模型退化）、A1（workflow 卡死）无专用动作。
- **方案**：在不破坏 super_learning 动作契约的前提下，为监督侧新增「只读诊断类」动作（不写生产权重）：
  - `feature_gate_recheck`：复核 `feature_gate` 阈值与 `best_feature_config.feature_selection_method`，输出诊断（对应 A2，连续 3 天 0 过门）。
  - `degeneracy_downgrade_suggest`：生成退化模型降权/回退建议（写指令，不直接改权重，对应 A3）。
  - `workflow_reconcile`：检测并报告「子任务完成但 workflow 未收口」，触发状态机收口诊断（对应 A1）。
  先以 `would_execute` 影子台账形式落地，不进入真实执行。
- **价值**：把持续性异常从「仅报告」推进到「可诊断/可下指令」。
- **工作量**：中—大（每个动作需定义执行语义、验证口径、回灌字段，并补测试）。
- **风险**：中（新增动作面；需先影子跑通验证口径，避免误报）。
- **依赖**：建议在方案 A 积累样本后启动；degeneracy 降权需与主链 `auto_apply` 协商，**待确认**是否授权触碰权重。
- **推荐度**：★★★★。

### 方案 C：验证与熔断阈值数据驱动调优 【中期·依赖样本】
- **背景**：`closed_loop_auto_action.breaker.failure_threshold=3`、`verify.no_edge_threshold=3`、`pending_max_cycles=2`、`cooldown_cycles=1`（[scheduler_config_v8.json](file:///f:/PL5/config/scheduler_config_v8.json) 监督配置段）均为先验值，当前 0 样本无法标定。
- **方案**：① 先用方案 A 放开只读动作积累 N（建议 ≥20）个周期的 `verified/failed/ineffective/no_edge_streak` 样本；② 离线统计逐动作有效率与无 edge 分布，用分位数重标定阈值；③ 阈值变更走配置 + 回归 + 影子对比，保持可回退。
- **价值**：让熔断真正「按数据」开合，避免先验过敏（频繁阻断）或迟钝（漏报）。
- **工作量**：中（主要是等样本 + 一次标定分析 + 配置变更）。
- **风险**：低（调参，不改逻辑；变更留档）。
- **依赖**：强依赖方案 A 的样本积累。
- **推荐度**：★★★★（但必须排在 A 之后）。

### 方案 D：闭环验证统计/熔断摘要并入 OC 快照与邮件报告 【推荐·低成本】
- **背景**：`98001a6` 已让报告反映最新策略状态；但闭环的 `verified/failed/ineffective` 计数、`breaker` 开合、`guard` 仍只在 `models/auto_action_verify_state.json` 与 `logs/auto_action_verify_ledger.jsonl` 中，OC 与邮件不可见（[optimization-summary-2026-11-22.md §10.2](file:///f:/PL5/deliverables/optimization-summary-2026-11-22.md) 已列为后续建议）。
- **方案**：把 verify_state 的摘要（逐动作计数、breaker 状态、guard）作为一维并入六维快照或 OC payload，并在 `reporting.py`/`email_sender.py` 中渲染。
- **价值**：减少人工翻台账；让「闭环是否在动、是否熔断」进入日常可见范围。
- **工作量**：小—中（快照聚合 + 报告渲染 + 测试）。
- **风险**：低（只读聚合，不改判定）。
- **依赖**：可复用 `98001a6` 新增的报告接线。
- **推荐度**：★★★★★ —— 低成本高可见性，与 A 并列优先。

### 方案 E：六维判定精度升级 【中期】
- **背景**：A1（`workflow running` 但子任务全 completed）被简单判 FAIL；A2（特征 0 过门）连续 WARN 未分级。
- **方案**：
  - `training_runtime`：新增「子任务全 completed 但 workflow 未收口」子判定，区分「真失败」与「状态机未收口」，P0 建议指向收口而非笼统重跑。
  - `function_application`：连续 N 周期（如 3）0 过门 → 从 WARN 升为 FAIL 并触发方案 B 的 `feature_gate_recheck`；引入「持续性异常计数」字段。
- **价值**：让态势更可操作，减少误报/漏报。
- **工作量**：中（改判定规则 + 快照 schema 升版 + 回归）。
- **风险**：低—中（改判定会改变 overall，需影子对比新旧 verdict）。
- **依赖**：与方案 B 联动。
- **推荐度**：★★★。

### 方案 F：super_learning 低置信度场景的动作降级策略 【远期·观察】
- **背景**：近 3 天 `last_learning_confidence=0.5`，低于重训执行门槛 `MIN_CONFIDENCE=0.65`（[action_arbiter.py](file:///f:/PL5/src/core/supervisor/action_arbiter.py) L33），重训类动作会被恒降级为 `monitor_and_validate`。
- **方案**：先观察置信度分布（并入方案 D 的报告），确认是常态还是暂态；若为常态，评估是否引入「低置信度下的观察性动作序列」而非简单降级。**本阶段不建议改逻辑，仅先观测**。
- **推荐度**：★★（先观察，待数据）。

---

## 6. 推荐实施路线与回退

### 6.1 分阶段建议
- **阶段一（立即，低风险）**：方案 A + 方案 D。先影子验证仲裁器只读豁免分支与报告渲染，确认不改变既有判定后，灰度开启 `health_block.exempt_readonly`，开始积累验证样本。
- **阶段二（中期，依赖样本）**：方案 C（基于阶段一积累的 ≥20 周期样本标定阈值）+ 方案 E（六维判定精度，影子对比）。
- **阶段三（按需）**：方案 B（专用动作，先影子台账）。
- **持续观察**：方案 F。

### 6.2 每阶段准入条件
- 聚焦回归全绿、ruff 干净、O-8 硬失败 0。
- 影子模式下新旧 verdict/决策对比无回归，再切 apply。
- 阈值/判定变更必须先在影子跑 ≥5 个周期对比。

### 6.3 回退开关（均已存在或新增配置，不回滚代码）
- 整体关闭闭环动作：`closed_loop_auto_action.enabled=false`。
- 退回影子：`closed_loop_auto_action.mode="shadow"`。
- 关闭方案 A 只读豁免：`health_block.exempt_readonly=false`（新增，默认 false）。
- 单独关闭某动作：`closed_loop_auto_action.execute_actions.<action>=false`。
- 关闭六维监督：`supervisory_subsystem.enabled=false`。
- 手动复位熔断：`python scripts/supervisor/run_auto_action.py --mode shadow --reset-breaker`。

---

## 7. 决策请求（请客户审阅后拍板）

1. **是否授权启动升级换代？** 若授权，建议先批准「阶段一 = 方案 A + 方案 D」的影子验证与灰度。
2. **方案 A 的只读豁免**：是否同意在 `overall=FAIL` 时仍允许 `validate_signal` 只读重评估？（不写生产权重，风险低）
3. **方案 B 中 `degeneracy_downgrade_suggest`**：是否授权后续评估「退化模型降权/回退」接线？该动作可能触碰模型权重，需单独授权（当前建议仅生成指令、不直接改）。
4. **样本积累等待**：方案 C 需 ≥20 个周期样本，是否接受在阶段一开启后等待观察再标定阈值？
5. **是否需要在阶段一同时把 `incremental_retrain` 从「只写指令」推进到「真实自动重训」？**（当前不建议，风险较高，需主链 `auto_apply` 配合，**待确认**）

> 客户在以上决策点确认后，再启动对应实施；实施完成后会另行提交带回归证据的交付件。

---

## 8. 附录：证据索引与可追溯性说明

### 8.1 文件 / 符号 / 提交索引（均已在仓库验证存在）
- 核心模块：`src/core/supervisor/action_arbiter.py`（`ALLOWED_ACTIONS`、`RETRAIN_ACTIONS`、`AUTO_EXECUTABLE_NON_RETRAIN`、`MIN_CONFIDENCE=0.65`、`arbitrate()`）、`action_executor.py`、`action_verifier.py`（`verify_and_learn`、`cycle_gap`、`no_edge_streak`、`pending_since`）。
- 脚本：`scripts/supervisor/build_supervisor_report.py`、`scripts/supervisor/run_auto_action.py`（`--mode/--state-path/--reset-breaker`）。
- 调度接线：`src/app/auto_scheduler_v8.py`（`task_supervisor_sweep`、`task_auto_action_sweep`，插入顺序与依赖声明）。
- 配置：`config/scheduler_config_v8.json`（`supervisory_subsystem`、`closed_loop_auto_action`）；`config/state_registry.yaml`（observation 状态登记）。
- 运行态：`deliverables/supervisory/supervisor_2026112{2,3,4}.md`、`logs/supervisor_snapshot.json`（`pl5.supervisor/1.1`）、`models/auto_action_state.json`（`pl5.auto_action/1.2`）、`models/auto_action_verify_state.json`（`pl5.auto_action_verify/1.0`）、`logs/auto_action_ledger.jsonl`、`logs/auto_action_verify_ledger.jsonl`。
- 提交：`182a49e`、`56aa404e`、`2bf4208`、`98001a6`。

### 8.2 事实分层（避免猜测）
- **已确认（代码/状态文件可定位）**：§2 全部运行数据、§3 全部提交与代码改动、§4 遗留项。
- **待确认（仓库无对应配置/授权）**：方案 B 中退化模型降权是否授权触碰权重；方案 F 的置信度常态性（需先观测）；阶段一是否同步推进 `incremental_retrain` 真实重训。这些在文档中均已标注「待确认」，未作断言。

### 8.3 范围声明
- 本文档仅新增 `deliverables/optimization-summary-2026-11-24.md` 一个文件；不修改任何生产代码、不提交运行态产物（`models/*.json`、`logs/*`、`deliverables/supervisory/*`）。
- 文档中标注的所有升级方案均**未实施**，待客户决策。
