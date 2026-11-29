# PL5 系统深度分析报告

> 报告日期：2026-11-13  
> 代码快照：`029a0be chore(models): 学习产物自动入库 2026302`  
> 分析对象：`f:\PL5` 全仓库（生产主链 + 核心引擎 + 智能学习模型 + 治理体系）  
> 证据口径：代码静态分析 + 配置/状态文件 + 运行台账；未重新执行全量回测与 pytest  
> 配套文档：[Code Wiki 索引](README.md)

---

## 执行摘要

PL5 是一套**运行成熟、治理完备，但预测边际尚未被统计证实**的单机排列五分析与预测系统。

### 运行面

- 最近一个日循环 **26/26 任务成功**，`last_run_success=true`，无 FAILED/BLOCKED
  （`logs/scheduler_v8_status.json`）。
- 健康快照 `overall=degraded`，四维 SLO 综合 95.5；可用性/数据新鲜度/模型质量均为 100，
  治理维 70（`models/system_health.json`）。
- 周期终态不变量 6 项全过（`logs/cycle_invariants.json`）。
- 这说明：**工程执行链路是健康的，问题主要在模型有效性与治理口径，而不是“跑不起来”**。

### 模型面

- 特征契约 171 列、21 组特征；六模型融合（stacking/hmm/copula/bsts/mamba/itransformer）。
- 真正端到端利用 171 维特征的只有 **Stacking（RF + LightGBM + Logistic 元学习）**。
- `bsts` 自 2026-09-06 起实际是 **Dirichlet-多项式频率后验**；`copula` 在 ρ≈0 时常输出
  均匀分布并被弃权；`mamba`/`itransformer` 为纯 numpy 实现，**只训练分类头，block 参数冻结**。
- 最新准确率台账：全体 Top-8 = **0.7842**（950 期位，z=-1.22）；万位 0.7316（z=-2.36，ACTION）。
- 最近一次评估反馈：Top-8=0.833、Top-3=0.34、策略 `default`（单期读数，不足以推断总体）。

### 学习闭环面

- 已落盘 67 条统一学习契约：`validate_signal` 38、`full_retrain` 24、`collect_more_data` 5。
- 其中 `auto_apply_allowed=true` 为 **0 条**；`signal` 门通过 **0 次**；`risk` 门通过 22 次。
- 最新信号门：`BELOW_GATE`，`p_max=0.766`，`max_stat=0.886`，MDE=**10.37pp**；
  被标记子集命中率 0.837、覆盖率 0.4035——**方向性观察，不显著**。
- 最新结构突变：`breakout_detected=true`、`n_primary_significant=0`、`structure_level_consensus=true`；
  千/百/十位为 high。它是**结构观测**，不是已确认的统计信号。
- 结论：学习契约主要在“记录与建议”，尚未形成“自动提升模型”的闭环。

### 工程面

- `src/` 329 个 Python 文件、约 120,643 行、5.8 MB；5 个文件 >100 KB，16 个 >50 KB。
- 模块清单 298 个：production 155、experimental 98、archive 10、unclassified 35；
  零扇入模块 50 个（其中 production 21 个）。
- 测试 247 个文件、2,838 个 `test_` 函数；但 marker 覆盖不均（unit 132、integration 16、e2e 7）。
- 静态计数 `except Exception` 1,271 处；多数带日志留痕，但异常处理面广、审计成本高。
- 43 个状态文件已登记；配置存在双源（`signal_gate`、23:01 vs 23:16）。

### 总体判断

> 系统已经具备“可运行、可观测、可回滚、可审计”的工程底座；
> 当前最大的不确定性不是工程，而是**模型是否真的提供了超过零假设参照的预测信息**。
> 升级的第一优先级应是**测量、校准与选择性预测**，而不是继续堆叠更复杂的模型。

---

## 1. 分析范围与方法

### 1.1 范围

| 层面 | 覆盖内容 |
|---|---|
| 入口/运行 | `main.py`、`pl5_daily.py`、`pl5_launcher.py`、`monitor/`、Windows 计划任务 |
| 调度/编排 | `AutoSchedulerV8`、`tasks/*`、`IntelligentWorkflowOrchestrator` |
| 数据/特征 | `PL5DataCollectorV8`、`FeatureEngineerV9`、契约/去相关/漂移 |
| 模型 | `EnhancedPL5Predictor`、Stacking、HMM、Copula、BSTS、Mamba、iTransformer |
| 学习 | `SelfLearningSystem`、`SuperLearningCoordinator`、`SelfEvolutionEngine`、经验回放、反事实 |
| 治理 | 配置单源、状态注册表、告警、健康、周期不变量、审计门 |
| 质量 | 文件规模、异常处理、模块扇入、测试、文档、配置一致性 |

### 1.2 方法

1. **代码优先**：以实际实现为准，不把设计文档中的愿景当作已实现能力。
2. **运行证据**：读取 `models/`、`logs/`、`results/` 中的最新台账；
   不重新训练、不重新回测，避免污染生产状态。
3. **横向对照**：同一指标尽量给出全窗/近窗/契约锁后多个口径。
4. **风险分级**：P0（影响判断有效性）/ P1（影响可维护性/可复现性）/ P2（治理与文档）。
5. **可回退**：所有建议都要求开关、影子期与回滚路径。

### 1.3 局限

- 未执行全量 pytest 与全量 walk-forward 回测；测试与性能结论以静态计数和现有台账为准。
- 未对 7,700+ 期数据重新做独立的平稳性/均匀性检验；引用系统已有的统计结论并标注来源。
- 部分历史审计文档带日期，结论可能已过时；本报告优先采用代码与最新状态。

---

## 2. 系统全景

### 2.1 分层与运行链路

```
Windows 计划任务 / 守护链路
  PL5_PreCycleAuditGate 22:45
  PL5_PreLaunch_FreeMemory 22:50
  PL5_DailyCycle 23:20 幂等兜底（ensure_cycle_launch.py → guard._maybe_restart）
  WB_DataCycleSentinel 每 5 分钟
        ↓
pl5_launcher.py → pl5_daily.py → main.py
        ↓
AutoSchedulerV8.run_full_pipeline()  【唯一执行器】
        ↓
26 步主链（基础 16 + 当前配置动态 10）
  data_fetch → process_monitor → reconcile_archive → continuous_review
  → evaluation → optimization → training → self_evolve → incremental_training
  → 三次预测验证 → deep_strategy → preview → final → final_verification
  → pre_sale → research_sweep → send_report
  → signal_gate → horizon_drift → oc_decision → direction_admission
  → learning_artifact → learning_contract → observability_center
```

> **任务计数口径**：`workflow_state.tasks` / `active_tasks` = **26**（本轮实际登记执行步数，= 基础 16 + 当前配置动态 10）；主链处理器解析数 `task_map` = **30**；配置自定义任务列表 `custom_tasks` = **19**。三者分别是执行态 / 注册态 / 配置态，⛔ 不可互替。

### 2.2 执行语义

- **单一执行器**：回调链默认关闭，避免双执行器竞争。
- **依赖门控**：上游 FAILED/BLOCKED → 下游 BLOCKED，不静默继续。
- **运行锁 + 任务槽位**：防重叠、防同一任务被双跑。
- **成功判定**：`success_count == total_executed` 才刷新 `last_successful_run`。
- **周期终态**：`orchestrator.finalize_cycle()` + `cycle_invariants` 验真。

### 2.3 运行健康证据

| 指标 | 读数 | 来源 |
|---|---|---|
| 最近周期任务 | 26/26 成功 | `logs/scheduler_v8_status.json` |
| 最近运行时间 | 2026-11-13 01:27:05 | 同上 |
| FAILED / BLOCKED | 无 | 同上 |
| 健康总体 | degraded | `models/system_health.json` |
| SLO 综合 | 95.5 | 同上 |
| 治理维 | 70 | 同上 |
| 周期不变量 | 6/6 通过 | `logs/cycle_invariants.json` |
| active alerts | 4（critical 0） | 同上 |

> 运行健康与模型有效性要分开看：**26/26 成功只说明流程跑完，不说明预测有边缘**。

---

## 3. 工程质量分析

### 3.1 规模与集中度

| 指标 | 读数 |
|---|---:|
| Python 文件 | 329 |
| 代码行 | 约 120,643 |
| 代码体积 | 约 5.8 MB |
| >100 KB 文件 | 5 |
| >50 KB 文件 | 16 |
| >20 KB 文件 | 67 |
| 测试文件 | 247 |
| `test_` 函数 | 2,838 |
| 文档（Markdown） | 93 |
| 状态文件登记 | 43 |
| Git commits | 346 |
| 近 30 天 commits | 198 |

### 3.2 复杂度热点

| 文件 | 体积 | 职责 | 风险 |
|---|---:|---|---|
| `auto_scheduler_v8.py` | ~456 KB | 调度、30 任务、锁/重试/告警 | 单文件承载主链全部编排，回归半径大 |
| `enhanced_predictor.py` | ~318 KB | 6 模型、融合、权重、持久化 | 训练/推理/权重/校准耦合 |
| `self_learning.py` | ~298 KB | 诊断、建议、应用/回滚 | 规则与副作用集中 |
| `engineer.py` | ~156 KB | 21 组特征、契约、缓存 | 特征逻辑与治理耦合 |

评价：

- 这些文件是“可运行的单体”，不是“可组合的模块”。
- 任何一处改动都可能影响主链数值；现有黄金回放/契约测试是必要护栏。
- 建议先加接口与黄金测试，再拆分；不要一次性重写。

### 3.3 异常处理

- 静态 `except Exception` 计数 **1,271** 处。
- 多数已配套 `logger.warning/exception`（项目中可见 `[silent-except]`、`[静默异常留痕]` 等约定）。
- 风险不在“有没有 catch”，而在：
  1. 宽泛捕获可能掩盖真实失败；
  2. 失败与降级在返回值上不可区分；
  3. 审计时需要逐处判断是否 fail-open/fail-closed。

建议：

- 为关键路径定义明确的异常类型与 `status` 字段；
- 对“必须失败”的路径（契约、预测、训练）禁止宽泛 catch；
- 对“旁路/观测”路径保留 fail-open，但必须带结构化原因。

### 3.4 模块扇入与归档

`deliverables/module_inventory_summary.json`：

| 分类 | 总数 | 零扇入 |
|---|---:|---:|
| production | 155 | 21 |
| experimental | 98 | 20 |
| archive | 10 | 2 |
| unclassified | 35 | 7 |
| **合计** | **298** | **50** |

含义：

- 50 个零扇入模块中，21 个仍标为 production；它们可能由动态导入/脚本/测试引用，
  但静态上无消费者，增加维护成本。
- 归档计划当前 `archive_candidates=[]`，说明“零扇入”并不等于“可安全删除”；
  需要逐个确认运行时/测试/入口引用。

建议：

- 对 21 个 production 零扇入模块建立“保留依据/消费者/验收用例”清单；
- 无消费者的模块标记 `observation` 或归档，不再作为“能力”宣传。

### 3.5 测试

| 指标 | 读数 |
|---|---:|
| 测试文件 | 247 |
| `test_` 函数 | 2,838 |
| `@pytest.mark.unit` | 132 |
| `@pytest.mark.integration` | 16 |
| `@pytest.mark.e2e` | 7 |

观察：

- 测试数量充足，但 marker 覆盖不均，难以按层运行与定位；
- 大量测试可能依赖真实生产状态/滚动数据，需确认隔离；
- 已有契约测试、审计修复回归、黄金锚点等高质量测试。

建议：

- 给核心测试补齐 marker；
- 建立“生产零写入”哨兵（已有 `O-8` 相关机制）；
- 对关键不变量（概率和、Top-8 唯一、特征列数）加属性测试。

### 3.6 配置与文档一致性

| 问题 | 证据 | 影响 |
|---|---|---|
| 时间锚点不一致 | README/guard 23:01；`create_scheduled_tasks.ps1` 23:16；实际任务 23:01 且 Disabled | 运维误判“任务没跑” |
| `signal_gate` 双源 | `model_config.yaml` 与 `scheduler_config_v8.json` 均有；生产只读后者 | 改错文件不生效 |
| 旧 Code Wiki 滞后 | 2026-10-30 版部分数字已过时 | 新成员理解偏差 |
| Docker 非生产 | `CMD` 指向归档 `src/ai/api.py`；`HEALTHCHECK` 依赖缺失 `curl` | 误用于部署 |
| 特征组双源 | `model_config.yaml` 与 `models/feature_config_v9.json` | 开关语义可能冲突 |

### 3.7 工程优点（应保留）

- 单执行器 + 依赖门控 + 续跑语义；
- 特征契约锁 + 缺失补 0 + 拒绝静默回退；
- 证据新鲜度守卫（`EvidenceGuard`）与学习契约幂等；
- 状态注册表、四维 SLO、告警生命周期、周期不变量；
- 原子 IO、备份/回滚、模型版本管理；
- 大量审计/事故复盘文档与纪律检查脚本。

> 这些是系统的“治理资产”，升级时不应推翻，而应作为新模型的门控基础设施。

---

## 4. 智能学习模型分析

### 4.1 任务与指标

- 5 位置 × 10 类，逐位置输出 Top-8。
- Top-8 的零假设参照：**若 i.i.d. 工作假设成立则为 0.80**（10 选 8）。该值只用于计算 p 值/效应量，不是能力上限；当前 n=7762 下 50 格 BH 0 拒绝、CI 半宽 ±0.70pp，MDE≈0.95pp。
- 真正要学的是“排除哪 2 个数字”：若 8 码集合真实覆盖率为 `1-q`，则 Top-8 命中 = `1-q`。
- 现有主指标 Top-8 方差大；建议补充 log loss、Brier、ECE、排除精度。

### 4.2 特征系统

- 21 组特征，生产配置除 `deep_learning` 外全部启用。
- 契约 171 列，`v20261113_001810_3b467893`，292 份历史版本。
- 契约锁在 RFE 之前执行；`swb_*` 25 列先注入；R8 遗漏池 15 列被剔除。
- 预测期缺失 >20% 直接抛 `FeatureContractError`，不允许静默回退均匀分布。

风险：

| 风险 | 说明 |
|---|---|
| 维度/样本比 | 171 特征 × 5 位置，样本数千；树模型容易拟合噪声 |
| 特征选择偏差 | RFE 在全量数据上选择，再用于 OOS；独立验证模型只能部分缓解 |
| 组间高相关 | 滚动统计/动量/极值/质心高度相关；去相关只剪枝部分 |
| 双源开关 | `model_config.yaml` 与 `feature_config_v9.json` 可能不一致 |
| 遗漏池污染 | 已有单一真源剔除；新增类似列必须遵守 R8 纪律 |

### 4.3 六模型的真实有效成分

| 模型 | 实际训练 | 实际作用 | 评价 |
|---|---|---|---|
| Stacking | RF + LightGBM + Logistic，TimeSeriesSplit OOF | 唯一端到端使用 171 维特征 | 有效，但高维弱信号易过拟合 |
| HMM | GMM-HMM，EM，BIC 选状态 | 数字序列 regime | 信息量有限；序列短 |
| Copula | Kendall τ + 参数拟合 | 跨位置联合依赖 | ρ≈0 时常均匀并弃权；有结构性斜坡伪信号 |
| BSTS | 2026-09-06 起 Dirichlet 后验 | 历史频率平滑 | 命名与实现不符；接近均匀 |
| Mamba | 纯 numpy，仅训练分类头 | 随机 SSM 特征 + 线性头 | 不是“训练好的深度模型” |
| iTransformer | 纯 numpy，仅训练分类头 | 随机注意力特征 + 线性头 | 不是“训练好的深度模型” |

结论：

> 融合的实际信息主要来自 Stacking；其余模型更多提供“多样性/稳定性”，
> 而不是独立的有效预测信号。当前六模型固定权重的契约，需要按这个事实重新评估。

### 4.4 融合数学

**加权模式**（`PL5_FUSION_MODE=weighted`）：

```
p_fused = Σ w_i p_i / Σ w_i           (弃权模型 w_i=0)
p_scaled = softmax(log(p_fused)/T)     (T=0.5+1.5*H_norm)
p_voted  = top-k voting (k=10)
p_final  = normalize(0.65*p_scaled + 0.25*p_voted)
```

注意：

- 0.65+0.25=0.90，归一化后真实权重约 0.722/0.278；
- `consistency` 分量已于 2026-10-24 剔除（名义 0.10、实际占比 ~39%，破坏概率语义）；
- `T` 随熵增大而增大：高熵→平滑，低熵→锐化，方向正确。

**共识模式**（默认）：

```
score[d] = cnt[d]*10 + (9 - avg_rank[d])
p_final = score / Σ score
```

实测（345 位次/69 期）：weighted 0.7594、纯 voting 0.7594、consensus **0.8029**；
McNemar p=0.1006，未显著，属方向性证据。

**其他护栏**：

- 反饥饿：只抬最低概率 digit，再从健康位按比例扣减；
- top3_gap：当前温度 1.0，实际无操作；
- SWB：α≤0.20，仅变化期混入；
- 人工校正：幅度封顶 0.05，30 期过期。

### 4.5 权重来源与落地程度

预测前 `self.weights` 可能被以下来源覆盖：

1. `regret_weights.json`（在线 regret）；
2. `regime_state.json`（制度路由）；
3. `applied_strategy_weights.json`（仅 A/B RUNNING）；
4. `experience_replay_policy.json`（经验回放提权/降权）。

融合仲裁 `fusion_arbitration.json`：

- 当前 `enabled=true, mode=strategy_override`；
- `strategy_override` 是 identity passthrough，数值与 legacy 基线逐位一致；
- 其余候选只入台账，不改变最终权重；
- 台账 `logs/fusion_weight_arbitration_<cycle>.jsonl`。

含义：

> “学习出来的权重”并不等于“生产实际使用的权重”。
> 当前真正改变预测的，主要是 `self.weights` 的覆盖链与 `strategy_weights`。

### 4.6 学习闭环的真实状态

#### 学习契约历史（67 条）

| 动作 | 次数 |
|---|---:|
| `validate_signal` | 38 |
| `full_retrain` | 24 |
| `collect_more_data` | 5 |
| `auto_apply_allowed=true` | **0** |
| `signal` 门通过 | **0** |
| `risk` 门通过 | 22 |
| `context_fresh=false` | 5 |

解读：

- 信号门从未通过 → 没有任何一条契约能以“信号确认”为前提自动落地；
- 24 条 `full_retrain` 主要来自结构突变 `severe` 分支，而非信号门；
- `auto_apply=false` + `canary_passed=false` → 所有重训建议仅记录；
- 这套设计是**保守且可审计的**，但也意味着“学习”尚未转化为生产提升。

#### 最新信号门

| 字段 | 值 |
|---|---|
| verdict | `BELOW_GATE` |
| gate_mode | `max` |
| p_max | 0.7664 |
| max_stat | 0.8862 |
| MDE | 10.37pp |
| coverage | 0.4035 |
| flagged_hit_rate | 0.8370 |
| baseline | 0.80 |

解读：

- 被标记子集命中 0.837 > 0.80，但 `p_max=0.766` 不显著；
- MDE 10.37pp 说明当前样本量下只能可靠检测“很大”的效应；
- 这是**值得继续跟踪的方向性观察**，不能当作已确认边缘。

#### 最新结构突变

```
breakout_detected=true
n_primary_significant=0
structure_level_consensus=true
qian: high, S=0.593, over=2,7,9
bai:  high, S=0.593, over=0,1,7
shi:  high, S=0.724, over=2
```

解读：

- 结构观测存在，但“主要显著项”为 0；
- SWB 会以 α≤0.20 做有界混合，属于“变化感知”，不是“确认信号”；
- 学习契约把 `breakout+consensus` 判为 `severe`，这是**结构严重度**，不是统计显著性。

#### 多视界漂移

`horizon_drift_state.json`：

> 未检测到可用信号：多视界近因命中率均≈0.80 基线，高漂移子集亦未突破；
> 分布漂移在此数据上不构成可 exploit 的预测信号，机制已活，未来出现 FDR 通过边缘会自动动作。

这与信号门结论一致：当前没有可拒绝零假设的稳定边缘。

### 4.7 模型有效性诊断

#### 为什么 Top-8 跑不赢 0.80？

1. **信息不足**：融合分布熵≈0.995，接近均匀；Top-8 边界 margin 常为 1e-3 量级。
2. **模型错配**：高维树模型 + 随机深度特征，容易学到噪声；HMM/BSTS/Copula 信息量低。
3. **选择偏差**：特征选择、超参搜索、策略选择共享历史，存在“看起来更好”的风险。
4. **指标噪声**：单期 Top-8 方差大；需要多窗口/置信区间/配对检验。
5. **位置差异**：万位 z=-2.36，说明至少一个位置存在**观测到的**（观测/待证，非机制归因）排除偏差。

#### 为什么学习闭环没有提升？

1. `auto_apply=false`：重训/调参建议不落地；
2. 信号门 `BELOW_GATE`：没有可确认信号，动作停在验证/补数据；
3. 学习契约 `confidence` 常为先验常量，不是证据强度；
4. 经验回放权重作用于融合，但各模型接近均匀时，改权重对 Top-8 影响有限；
5. 多轮选择共享数据，弱信号难以稳定复现。

#### 哪些是“真问题”，哪些是“设计选择”？

| 现象 | 性质 | 说明 |
|---|---|---|
| 26/26 成功但准确率 WARNING | 真问题（模型） | 流程成功 ≠ 预测有效 |
| `auto_apply=false` | 设计选择 | 保守治理，避免自动放大错误 |
| 信号门从未通过 | 数据事实 + 功效问题 | 不能推断“永远不存在边缘” |
| 结构突变 severe 但 n_sig=0 | 口径问题 | 严重度≠显著性，报告需区分 |
| 万位 ACTION | 真问题（位置） | 需要专项诊断/校准 |
| 手写深度模型头-only | 实现限制 | 不应占用固定融合权重 |
| BSTS 实为频率后验 | 命名/口径问题 | 需正名或实现真 BSTS |
| Copula 常弃权 | 已知退化 | 已有弃权逻辑，应显式审计 |

---

## 5. 关键问题清单

### P0（影响判断有效性，优先处理）

| # | 问题 | 证据 | 建议 |
|---|---|---|---|
| P0-1 | 预测边际未被统计证实 | 0.7842、signal gate p=0.766、horizon 无信号 | 先建立统一指标/lockbox，再做模型升级 |
| P0-2 | 万位**观测到的**（观测/待证，非机制归因）偏差 | 0.7316、z=-2.36、ACTION | 位置专项校准 + 特征组消融 |
| P0-3 | 深度模型头-only | Mamba/iTransformer 只更新 head | 真训练或降级为 challenger |
| P0-4 | BSTS 名实不符 | Dirichlet 后验，非趋势/季节 | 正名为 frequency 或实现真 BSTS |
| P0-5 | Copula 结构性伪信号 | ρ≈0 时 top8 单调斜坡 | 显式弃权 + 审计字段 |
| P0-6 | 评估口径单一 | 主要看 Top-8 | 加 log loss/Brier/ECE/排除精度 |
| P0-7 | 学习动作不落地 | 67 条契约 0 条 auto apply | 分阶段放开 canary，不是直接全开 |

### P1（影响可维护性/可复现性）

| # | 问题 | 证据 | 建议 |
|---|---|---|---|
| P1-1 | 4 个超大文件 | 456/318/298/156 KB | 接口化 + 分步拆分 + 黄金测试 |
| P1-2 | 50 个零扇入模块 | 21 个 production | 建立消费者/保留依据清单 |
| P1-3 | 1,271 处宽泛异常 | 静态计数 | 关键路径明确异常类型；旁路 fail-open 带原因 |
| P1-4 | 测试 marker 不均 | unit 132/integration 16/e2e 7 | 补齐 marker 与分层运行 |
| P1-5 | 配置双源 | signal_gate、特征组开关 | 启动冲突校验 + 单一真源 |
| P1-6 | 时间锚点不一致 | 23:01 vs 23:16 | 统一脚本/README/guard |
| P1-7 | 特征选择偏差 | RFE 全量选择 | 嵌套 CV / lockbox / 预注册 |

### P2（治理与文档）

| # | 问题 | 建议 |
|---|---|---|
| P2-1 | 旧 Code Wiki 滞后 | 已加导航；持续同步 |
| P2-2 | Docker 非生产 | 明确“实验路径”或移除 |
| P2-3 | `src/ai` 归档层 | CI 加导入白名单 |
| P2-4 | `src/agents` 实验态 | 不纳入生产叙事 |
| P2-5 | 单机单实例 | 明确边界；如需扩展先拆有状态服务 |
| P2-6 | 报告口径混淆 | 报告必须标注“观测/显著/可落地” |

---

## 6. 根因分析

### 6.1 数据生成过程

在现有检验功效下，开奖序列与 i.i.d. **不可区分**（未拒绝均匀，而非「已证均匀」）。**机制前提**：换球是「观测到集中」触发的反馈控制环，全期齐性/均匀性检验含截断，其「不拒绝」无反驳力；涉及分布结论须同时给全期与分片两口径。长期均匀不等于每期均匀；短期可能存在局部偏离，
但系统已有的统计证据在**当前窗口**显示：偏振可测、序列记忆与回复力**未检出**（全期检验含截断 ⇒ 无反驳力，不等于「球无记忆」）；多视界漂移未检出可用信号（未检出 ≠ 不存在）。
因此，**任何模型升级都必须把“发现真实短期结构”与“拟合噪声”分开**。

### 6.2 模型容量与样本量

- 171 维特征、数千样本、5 个 10 分类任务；
- 树模型在高维弱信号上容易过拟合；
- 手写深度模型没有端到端训练，表征能力有限；
- 融合层把多个弱模型混在一起，接近均匀，Top-8 排序接近噪声。

### 6.3 评估与选择偏差

- 特征选择、超参搜索、策略选择、权重调整都在同一段历史上进行；
- 虽然有 OOS/置换/FDR，但“多轮选择”仍会抬高乐观偏差；
- Top-8 单指标方差大，容易“看到想看的”。

### 6.4 治理保守性

- `auto_apply=false`、信号门严格、canary 未通过；
- 这是**正确的安全设计**，但也导致学习闭环“只记录不提升”；
- 需要在不放松门控的前提下，建立**分阶段 canary** 与**可回滚的自动动作**。

### 6.5 工程耦合

- 巨型文件让实验迭代慢、回归风险高；
- 双配置源/文档口径不一致增加误操作；
- 零扇入模块与历史层增加认知负担。

---

## 7. 升级建议

> 详细技术选型与阶段见 [08-upgrade-plan.md](08-upgrade-plan.md)。本节给出报告级结论。

### 7.1 目标架构

```
决策层: 选择性预测 + 风险控制 + 共形(ACI)
聚合层: 在线专家聚合(Hedge/EXP3) + 变化点(BOCPD/PELT) + 层次贝叶斯收缩
基模型层: Champion(校准 Stacking/层次 Dirichlet) + Challengers(TabPFN v2/TabM/CatBoost/真训练 Mamba-2)
```

### 7.2 优先级矩阵

| 优先级 | 动作 | 影响 | 风险 |
|---|---|---|---|
| P0 | 统一指标 + lockbox + 排除精度 | 高 | 低 |
| P0 | 按位置校准 + 无信号收缩 | 高 | 低 |
| P0 | Mamba/iTransformer 冻结权重 shadow 对比 | 中高 | 低 |
| P1 | BSTS 正名/Copula 显式弃权 | 中 | 低 |
| P1 | TabPFN v2/TabM/CatBoost challenger | 高 | 中 |
| P1 | 特征组 OOS 消融 + 层次收缩 | 高 | 中 |
| P2 | 真训练 Mamba-2/iTransformer（隔离 venv） | 中 | 高 |
| P2 | Hedge/EXP3 + BOCPD + ACI | 高 | 中 |
| P2 | MLflow/DVC/Optuna/ONNX | 中 | 中 |

> **版本注记（2026-11-13）**：本表 P0 首项「统一指标 + lockbox + 排除精度」与第三项「Mamba/iTransformer 冻结权重 shadow 对比」的部分支撑代码已于 **08:33–09:07** 进入实施（23 个新增 `.py` + 2 处生产/测试改动 + `scheduler_config_v8.json:43` 开关）。该批次**未提交、未评审、未过门、属实验态**，⛔ 不计入本报告 08:25 静态快照的结论，也不代表生产已具备对应能力。

### 7.3 验收门槛

| 门槛 | 标准 |
|---|---|
| 概率质量 | OOS log loss 配对 bootstrap 95% CI 上界 < 0 |
| 校准 | ECE ≤ 0.05 |
| 产品非劣 | Top-8 不低于当前 champion（非劣界 1pp） |
| 排除质量 | 被排除 2 数字真实概率和下降 |
| 统计显著 | 若宣称 Top-8 更优，McNemar p<0.05 |
| 稳健性 | 至少 3 个时间窗/2 个位置方向一致 |
| 可回退 | 开关 + 旧模型保留 + 一键回滚 |
| 过程 | 预注册、lockbox、FDR、shadow ≥ 预定义期数 |

### 7.4 不建议的做法

- 不要直接加大模型/加层数来“提升命中率”；
- 不要把**未达门信号**当作已确认信号，绕过信号门；
- 不要在未做校准的情况下继续调融合权重；
- 不要一次性重写巨型文件；
- 不要把 `auto_apply` 直接打开到全量；
- 不要把 TabPFN/Chronos 等基础模型当作“保证提升”的答案。

---

## 8. 结论

1. **工程底座成熟**：26/26 任务成功、依赖门控、契约锁、证据守卫、健康/不变量、回滚体系均已落地。
2. **模型有效性不足**：Top-8 0.7842、信号门从未通过、万位 ACTION；有效信息主要来自 Stacking。
3. **学习闭环保守**：67 条契约 0 条自动落地；这不是 bug，而是安全设计；需要分阶段 canary。
4. **最大风险是“误把流程成功当模型成功”**：健康 degraded、治理维 70、准确率 WARNING 已给出信号。
5. **升级顺序**：测量/校准 → 低方差 challenger → 在线聚合/选择性预测 → 真训练深度模型 → MLOps。
6. **治理资产应保留**：四重门、证据守卫、学习契约、经验回放、反事实台账是新模型的基础设施，不应推翻。

> 一句话：**先把概率校准诚实，再让低方差模型竞争，最后在非平稳中学会“何时相信模型”。**

---

## 附录 A：关键证据索引

| 证据 | 路径 |
|---|---|
| 调度状态 | `logs/scheduler_v8_status.json` |
| 健康快照 | `models/system_health.json` |
| 周期不变量 | `logs/cycle_invariants.json` |
| 准确率台账 | `logs/accuracy_control_latest.md` |
| 学习契约 | `models/super_learning_state.json` |
| 信号门 | `models/signal_gate_state.json` |
| 结构突变 | `models/structural_break_state.json` |
| 多视界漂移 | `models/horizon_drift_state.json` |
| 评估反馈 | `models/evaluation_feedback.json` |
| 特征契约 | `models/feature_versions/latest.json` |
| 模块清单 | `deliverables/module_inventory_summary.json` |
| 归档计划 | `deliverables/module_archive_summary.json` |
| 配置 | `config/model_config.yaml`、`config/scheduler_config_v8.json`、`config/fusion_arbitration.json` |
| 审计门收口 | `results/pre_cycle_audit_20261112.md`（8,324B，GATE_PASS / 阻塞门未过项 0 / RVR 修复0·债1·阻塞0）；`logs/pre_cycle_audit_exit.json`（exit_code=0, mode=real）；`logs/pre_cycle_audit.lock`（**已释放，文件不存在；以 `audit_gate_lock.py status` 的 `lock_exists=False` 为证**）；`.tmp/_gate_watcher_20261113.log`（12 BEAT 全 alive） |

## 附录 B：指标定义

| 指标 | 定义 | 参照 |
|---|---|---|
| Top-8 | 实际号码在 8 码池内 | 0.80（条件于 i.i.d. 工作假设；须附 MDE/CI） |
| Top-3 | 实际号码在前 3 | 0.30 |
| Top-1 | 实际号码在首位 | 0.10 |
| log loss | `-log p(actual)` | `ln 10≈2.3026` |
| Brier | 多分类 Brier | 0.9（均匀） |
| ECE | 期望校准误差 | 越低越好 |
| MDE | 最小可检测效应 | 当前 10.37pp |
| coverage | 被标记子集占比 | 与命中率共同看 |

## 附录 C：术语

- **契约**：训练时锁定的特征列集合。
- **学习契约**：每周期唯一的统一学习决策记录。
- **影子/旁路**：只写观测台账、不改变预测数值。
- **fail-closed**：证据不足/异常时拒绝动作。
- **fail-open**：异常时沿用旧行为。
- **SWB**：短窗结构突变。
- **OC**：可观测中心/决策面。
- **MDE**：最小可检测效应。
