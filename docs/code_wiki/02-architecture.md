# 02 整体架构

## 2.1 架构原则

从代码与治理文档中可提炼出 7 条硬约束，它们决定了系统的形态：

1. **单一执行器**：`AutoSchedulerV8.run_full_pipeline()` 是唯一主链执行器；旧的「完成即触发下一任务」
   回调链默认关闭（`workflow_config.intelligent_scheduling.callback_chain_enabled=false`）。
2. **依赖门控**：每个任务执行前检查上游是否失败/阻断；命中即记 `BLOCKED`，下游不再执行。
3. **契约锁**：训练/预测共用同一特征列集合；预测期缺失列补 0，多余列丢弃；严重失配直接抛
   `FeatureContractError`，禁止静默回退均匀分布。
4. **观测旁路**：扫描/影子任务只写独立台账，不改变 `fused_probs`/权重/pkl；失败不阻断交付。
5. **未验证不进生产**：新特征、新策略、新权重必须先过 OOS + 统计门 + A/B；
   `auto_apply` 默认关闭。
6. **可回退**：影响预测数值的口径必须留开关（如 `PL5_FUSION_MODE`、`fusion_arbitration.enabled`），
   并落盘说明本次用的是哪套。
7. **周期终态验真**：主链结束后由 `cycle_invariants` 检查工作流终态、调度一致性、
   学习契约单记录、健康非 critical 等不变量。

## 2.2 分层架构

```
┌────────────────────────────────────────────────────────────────────┐
│ 入口层      main.py · pl5_daily.py · pl5_launcher.py · start_*.bat   │
├────────────────────────────────────────────────────────────────────┤
│ 应用/调度层 src/app/  AutoSchedulerV8 · analyze_and_send · email     │
│             src/app/tasks/  training · prediction · reporting · feedback │
├────────────────────────────────────────────────────────────────────┤
│ 核心引擎层 src/core/                                               │
│   data → features → models → adaptive/analysis → evaluation        │
│   self_learning/feedback_learning → learning/experience_replay      │
│   workflow/orchestrator → monitoring/observability → governance     │
├────────────────────────────────────────────────────────────────────┤
│ 平台/研究层 src/research/（四重门）· src/platforms/artifact_bus     │
│             src/tools/（工具/API）· src/agents/（实验态）            │
├────────────────────────────────────────────────────────────────────┤
│ 守护层      monitor/  pl5_guard · cycle_sentinel · keepalive        │
│ 加速层      cpp_core/（可选 C++ 特征计算）                           │
└────────────────────────────────────────────────────────────────────┘
```

### 依赖方向

- `app` 依赖 `core`；`core` 不反向依赖 `app`（少数任务通过薄壳回调，见 `task_train`）。
- `core.models` 依赖 `core.features`/`core.adaptive`/`core.fusion`；
  `core.adaptive` 依赖 `core.analysis`/`core.evaluation`/`monitoring`；
  `scripts` 可依赖所有层，但不应被生产导入。
- `src/ai` 是孤立归档层，生产零引用；`src/agents` 未接入主链。

## 2.3 运行时拓扑

### 实际计划任务（本机 2026-11-14 15:00 查询）

| 任务 | 状态 | 时间 | 作用 |
|---|---|---|---|
| `PL5_PreCycleAuditGate` | Ready | 22:45 | 启动前审计门；通过后放行日循环 |
| `PL5_PreLaunch_FreeMemory` | Ready | 22:50 | 预启动内存清理 |
| `PL5_DailyCycle` | Ready | 23:20 | 幂等兜底：动作是 `scripts/ensure_cycle_launch.py`（→ `guard._maybe_restart`，护栏一条不少）；主链在跑/本周期已完成则立即空转退出 |
| `PL5_DataQualityGate` | Ready | 06:25 | 数据质量闸门 |
| `PL5_ObservabilityCenter` | Ready | 07:05 | 可观测中心独立刷新 |
| `WB_DataCycleSentinel` | Ready | 每 5 分钟 | 哨兵，负责发现停滞并重拉 |

> 口径风险：`scripts/create_scheduled_tasks.ps1` 把 `PL5_DailyCycle` 描述为 23:16，
> 而实际任务 `NextRunTime=23:01`、README/guard 也写 23:01。部署前应以实际任务为准，
> 并统一脚本、README、guard 注释三处口径。

### 启动链路

```
22:45 PL5_PreCycleAuditGate
   └─ 判定 GATE_PASS
        └─ guard / keepalive / sentinel 自愈链路
             └─ pl5_launcher.py
                  ├─ keep-alive (monitor/pl5_keepalive.py)
                  ├─ watchdog   (monitor/pl5_guard.py)
                  └─ pipeline   (pl5_daily.py schedule --once)
                       └─ runpy 运行 main.py
                            └─ AutoSchedulerV8.run_full_pipeline()
```

- [pl5_launcher.py](../../pl5_launcher.py) 是幂等启动器：已运行则跳过，避免双开。
- [pl5_daily.py](../../pl5_daily.py) 用 `runpy` 运行 `main.py`，命令行不出现 `main.py`，
  用于规避同机另一个工作区的全局进程扫描器。
- [pl5_guard.py](../../monitor/pl5_guard.py) 负责「管线不在且今日未成功 → 重拉」，
  并受每日重启配额约束。

## 2.4 日循环主链（26 步）

### 基础 16 步（`custom_tasks` 字面量）

| # | 任务 | 处理器 | 主要职责 |
|---|---|---|---|
| 1 | `data_fetch` | [task_fetch_data](../../src/app/auto_scheduler_v8.py#L1636) | 采集/更新数据、写 `data_version`、触发闭环反馈 |
| 2 | `reconcile_archive` | [task_reconcile_archive](../../src/app/auto_scheduler_v8.py#L5066) | 预测归档与开奖对账 |
| 3 | `evaluation` | [task_evaluate](../../src/app/auto_scheduler_v8.py#L1702) | 评估上期预测、生成反馈 |
| 4 | `optimization` | [task_optimize](../../src/app/auto_scheduler_v8.py#L1857) | 策略优化/参数建议 |
| 5 | `training` | [task_train](../../src/app/auto_scheduler_v8.py#L3233) → [run_train](../../src/app/tasks/training.py#L23) | 深度训练（含 HPO、候选校验） |
| 6 | `self_evolve` | [task_self_evolve](../../src/app/auto_scheduler_v8.py#L3239) | 自进化：漂移/自适应 LR/策略/解释器 |
| 7 | `incremental_training` | [task_incremental_train](../../src/app/auto_scheduler_v8.py#L2883) | 模型校验或全量兜底 |
| 8 | `first_prediction_verification` | 薄壳 | 首次预测验证 |
| 9 | `second_prediction_verification` | 薄壳 | 二次验证 |
| 10 | `third_prediction_verification` | 薄壳 | 三次验证 |
| 11 | `deep_strategy_optimization` | [task_deep_strategy_optimization](../../src/app/auto_scheduler_v8.py#L7534) | 跨窗口策略选择/融合 |
| 12 | `prediction_preview` | [task_prediction_preview](../../src/app/auto_scheduler_v8.py#L7714) | 预测预生成 |
| 13 | `final_prediction` | [task_final_prediction](../../src/app/auto_scheduler_v8.py#L6317) | 最终预测（读取佐证一致性） |
| 14 | `final_prediction_verification` | [task_final_prediction_verification](../../src/app/auto_scheduler_v8.py#L6323) | 最终预测验证 |
| 15 | `pre_sale_prediction` | [task_pre_sale_prediction](../../src/app/auto_scheduler_v8.py#L6466) | 售前最终预测 |
| 16 | `send_report` | [task_send_report](../../src/app/auto_scheduler_v8.py#L3347) → [run_send_report](../../src/app/tasks/reporting.py) | 生成/发送报告 |

### 当前配置动态插入的 10 步

| 插入位置 | 任务 | 开关 | 作用 |
|---|---|---|---|
| `data_fetch` 之后 | `process_monitor` | `process_monitor.enabled=true` | 过程监控证据（治理门消费） |
| `reconcile_archive` 之后 | `continuous_review` | `continuous_review.enabled=true` | 自动化复盘（读已对账归档） |
| `send_report` 之前 | `research_sweep` | `research_sweep.enabled=true` | 科研四重门扫描 |
| `send_report` 之后 | `signal_gate_sweep` | `signal_gate.enabled=true` | 逐期信号门控 |
| 链尾 | `horizon_drift_sweep` | `horizon_drift.enabled=true` | 多视界漂移 |
| 链尾 | `oc_decision_sweep` | `oc_decision.enabled=true` | OC 决策面（影子） |
| 链尾 | `direction_admission_shadow` | `direction_admission_shadow.enabled=true` | 方向卡准入影子 |
| 链尾 | `learning_artifact_sweep` | 默认 true | 学习产物观测 |
| 链尾 | `learning_contract` | `learning_contract.enabled=true` | 统一学习契约（每周期唯一） |
| 最后 | `observability_center_sweep` | `observability_center.enabled=true` | OC 快照 + `system_health` |

**当前实际顺序**：

```
data_fetch
→ process_monitor
→ reconcile_archive
→ continuous_review
→ evaluation
→ optimization
→ training
→ self_evolve
→ incremental_training
→ first_prediction_verification
→ second_prediction_verification
→ third_prediction_verification
→ deep_strategy_optimization
→ prediction_preview
→ final_prediction
→ final_prediction_verification
→ pre_sale_prediction
→ research_sweep
→ send_report
→ signal_gate_sweep
→ horizon_drift_sweep
→ oc_decision_sweep
→ direction_admission_shadow
→ learning_artifact_sweep
→ learning_contract
→ observability_center_sweep
```

> `signal_pool`（任务25）和 `param_bank`（任务26）已在 `task_map` 注册，但**未加入
> `custom_tasks`**，因此不随主链执行；它们由脚本/离线流程调用。

### 依赖图（代码中的 `task_dependencies`）

```
data_fetch
├─ process_monitor
├─ continuous_review
└─ reconcile_archive
   ├─ learning_digest (未挂主链)
   └─ evaluation
      ├─ optimization → training → self_evolve → incremental_training
      │  → first → second → third → deep → preview → final
      │  → final_verification → pre_sale
      │     ├─ research_sweep
      │     └─ send_report
      │        ├─ signal_gate_sweep → horizon_drift_sweep → oc_decision_sweep
      │        │  → direction_admission_shadow → learning_artifact_sweep
      │        │  → learning_contract
      │        └─ observability_center_sweep
      └─ learning_contract (依赖 self_evolve + evaluation)
```

- `learning_contract` 的依赖只写 `self_evolve/evaluation`，但位置在链尾，确保吃到本周期
  signal/horizon/structural_break/feedback 等全部证据；若上游证据陈旧，
  `EvidenceGuard` 会把 `context_fresh` 置 False，动作降级为 `collect_more_data`。
- 扫描任务挂在 `send_report` 之后，保证「即使扫描失败也不阻断交付」。

## 2.5 执行语义

### 运行锁与任务互斥

| 机制 | 位置 | 行为 |
|---|---|---|
| 周期运行锁 | `.scheduler_run_lock` / OS 锁 | 已有实例运行时直接退出，防重叠 |
| 任务槽位 | `_task_slot_wait/_task_slot_release` | 同一任务被其他执行体占用时等待，最长 6h |
| 重试 | `TaskRetryManager` | 指数退避，`max_retries=3` |
| 续跑 | orchestrator `completed` 状态 | 除 `data_fetch` 外，已完成任务跳过 |
| 内存回收 | `gc.collect()` | 每个任务结束后回收模型栈 |

### 失败传播

- 任务返回 False / 抛异常 → `FAILED`；
- 下游依赖命中 `FAILED`/`BLOCKED` → 记 `BLOCKED`，继续遍历但不执行；
- `SKIPPED` 分三类：
  - 良性：`already_completed_in_current_cycle` / `completed_by_other_executor`；
  - 异常：`task_slot_timeout`（6h 未执行）；
  - 缺陷：`no handler`（启动自检会提前 raise）。
- `all_success = success_count == total_executed`；只有全部完成才刷新 `last_successful_run`。
- 结束后调用 `orchestrator.finalize_cycle(results)` 裁决周期终态。

### 成功判定

- `SUCCESS` / `SUCCESS_WITH_WARNING` 计入成功；
- 良性 `SKIPPED` 计入成功；
- `FAILED` / `BLOCKED` / 异常 `SKIPPED`（默认仍计入成功，可通过
  `PL5_TASK_TIMEOUT_BLOCKS_SUCCESS=1` 改为阻断）不计入成功。

## 2.6 配置单源

| 文件 | 内容 | 消费者 |
|---|---|---|
| [config/model_config.yaml](../../config/model_config.yaml) | 模型超参、特征组开关、自学习阈值、RL、门控参数 | `ModelConfig` |
| [config/scheduler_config_v8.json](../../config/scheduler_config_v8.json) | 时间表、任务开关、signal/horizon/OC/学习契约参数 | `AutoSchedulerV8` |
| [config/workflow_config.json](../../config/workflow_config.json) | 重试、回调链、状态持久化 | `IntelligentWorkflowOrchestrator` |
| [config/fusion_arbitration.json](../../config/fusion_arbitration.json) | 融合权重仲裁模式/边界/台账 | `FusionWeightArbiter` |

启动时 [config_effective.py](../../src/core/config_effective.py#L153) 合并四份配置，
校验冲突并落盘 `logs/effective_config.json`（含 `config_hash` / `conflicts` / `warnings`）。
`main.py` 与 `AutoSchedulerV8.__init__` 都会生成快照。

> 已知双源风险：`model_config.yaml` 里的 `signal_gate` 块与
> `scheduler_config_v8.json` 的 `signal_gate` 块同时存在，但生产消费者只读后者；
> `model_config.yaml` 中该段已注明「唯一真源是 scheduler」。修改时不要改错文件。

## 2.7 状态治理

### 状态注册表

[config/state_registry.yaml](../../config/state_registry.yaml) 是状态文件的唯一清单，字段：

- `owner` / `writers` / `readers`；
- `cadence`（daily/periodic）；
- `max_age_days`（允许被生产消费的最大年龄）；
- `atomic`（是否原子写）；
- `mode`：`production_input` / `production_state` / `observation` / `archive`。

`src/core/state_registry.py` 提供 `check_registry()`，CI/巡检会检查未登记状态、缺失目录、
过期生产输入等。

### 健康与告警

- [health_aggregator.py](../../src/core/monitoring/health_aggregator.py#L168) 生成四维 SLO：
  - `availability`（0.35）
  - `data_freshness`（0.25）
  - `model_quality`（0.25）
  - `governance`（0.15）
  - 另输出 `composite` / `min_dimension`。
- [alert_center.py](../../src/core/monitoring/alert_center.py#L81) 负责告警生命周期：
  `raise_alert → ack → resolve → expire_stale`，带指纹去重与锁。
- [cycle_invariants.py](../../src/core/monitoring/cycle_invariants.py#L48) 在主链末尾验真：
  工作流终态、调度一致性、学习契约单记录、契约周期匹配、健康非 critical、无 active critical 告警。

最新读数（2026-11-13 01:27）：

- `system_health.overall=degraded`，SLO 95.5；治理维 70，其余三维 100；
- `cycle_invariants.passed=true`；6 项检查全过；
- `active alerts=4`，`critical=0`。

## 2.8 数据与产物路径

| 路径 | 内容 |
|---|---|
| `data/raw/` | 原始抓取文本/历史文件 |
| `data/processed/pl5_processed.csv` | 清洗后训练数据（不含派生 `full_number`） |
| `models/feature_versions/` | 特征契约快照（当前 292 份） |
| `models/*.pkl` / `*.joblib` | 生产模型与备份 |
| `results/prediction_<period>.json` | 每期预测结果 |
| `logs/prediction_archive.json` | 预测归档（对账/评估输入） |
| `logs/experience_replay/` | 训练/预测/merit 台账 |
| `logs/signal_gate_ledger.jsonl` | 信号门台账 |
| `logs/fusion_weight_arbitration_<cycle>.jsonl` | 融合权重仲裁台账 |
| `logs/oc_decisions/` | OC 决策/影子产物 |
| `models/system_health.json` | 统一健康快照 |
| `logs/cycle_invariants.json` | 周期终态验真 |

## 2.9 架构风险清单

| 风险 | 证据 | 影响 |
|---|---|---|
| 超大文件 | 4 个文件 >150KB，最大 456KB | 修改回归半径大，评审困难 |
| 多套监控目录 | `monitor/`、`core/monitoring/`、`core/observability/` | 职责边界靠 `state_registry.monitoring_layers` 约束，仍有认知成本 |
| 历史遗留层 | `src/ai` 归档、`src/agents` 实验、`src/tools` 混杂 | 误导入/误运行风险 |
| 手写深度模型 | Mamba/iTransformer 仅训练分类头 | 表征能力与算力利用受限 |
| 单机单实例 | Windows 计划任务 + venv | 无横向扩展/容灾 |
| 口径分散 | 23:01 vs 23:16；两份 `signal_gate` 配置 | 运维误判 |
| 文档滞后 | 旧 `CODE_WIKI.md` 与代码不一致 | 新成员理解成本 |
