# PL5 排列五高阶数理分析预测系统 — 架构文档

> **阅读指引（2026-10-30 核实）**：本文档分两部分。
> §「当前生产架构」描述**实际运行**的系统（2026-10-25 整合重构后口径）；
> §「V8.0 架构升级要点」及以下至「变化感知语义」之前的章节为 **2026-04-03 的历史设计稿**
> （智能体/向量数据库/RAG/MCP/免疫系统为当时的设计愿景，其中 FAISS/RAG 在生产代码中
> 零引用、`immune_system.py` 未落地，**不代表当前形态**），保留作设计溯源。
> 当前形态的事实单源是 [docs/CODE_WIKI.md](../CODE_WIKI.md) 与 `config/state_registry.yaml`。

## 当前生产架构（2026-10-25 整合重构后）

```
Windows 计划任务 PL5_DailyCycle（每日 23:16）
   └─ pl5_daily.py schedule --once
        └─ main.py → src/app/auto_scheduler_v8.py  AutoSchedulerV8【唯一执行器】
             │   按 26 任务依赖图顺序执行；上游失败/超时 → 下游 BLOCKED（依赖门控）
             │   回调链默认关闭（config/workflow_config.json）
             ▼
   data_fetch → 训练 → 验证 → 预测 → send_report（邮件）
        → 影子扫描（signal_gate / horizon_drift / direction_admission / oc_decision）
        → task_learning_contract（每周期单点学习契约，幂等，供下一周期消费）
        → observability_center_sweep（OC 聚合 + system_health 四维 SLO + cycle_invariants 验真）
```

- **特征契约**：训练期保存特征列（171 列，快照真源 `models/feature_versions/`），预测/验证按契约对齐补零，禁止当期值泄漏
- **学习闭环**：`super_learning` 综合漂移/信号/策略/LR 上下文输出 `incremental_retrain` /
  `full_retrain` / `validate_signal`；证据新鲜度由 `src/core/evidence_guard.py` 守卫
- **配置单源**：`src/core/config_effective.py` 合并 scheduler/model/workflow/system 配置，
  快照落 `logs/effective_config.json`
- **可观测**：`models/system_health.json`（availability / data_freshness / model_quality /
  governance 四维 SLO）、`logs/cycle_invariants.json`（终态验真）、`models/alert_state.json`
  （告警生命周期：产生→确认→恢复）
- **状态契约**：全部状态文件登记于 `config/state_registry.yaml`（owner/writer/reader/cadence/原子性）

## 版本: V8.0 (2026-04-03)【历史设计稿】

### V8.0 架构升级要点

| 模块 | V7.0 | V8.0 |
|------|------|------|
| **系统架构** | 分层架构 | 智能体架构 + 向量数据库 |
| **数据层** | 传统文件存储 | 向量数据库（FAISS）+ RAG检索系统 |
| **智能体** | 无 | Data Agent、Research Agent、Training Agent、Evaluation Agent、Optimization Agent |
| **协议层** | 无 | MCP协议，标准化工具调用 |
| **协作层** | 无 | 多Agent协同决策框架 |
| **监控层** | 基础监控 | 免疫系统，实时监控系统性能 |
| **集成模型** | RF+GBM+ET+AdaBoost 4基模型 | 保留基础模型，增加智能体决策 |

## 系统架构

### 分层架构

```
┌─────────────────────────────────────────────────────────────────┐
│                        应用层 (Application)                      │
│  ┌──────────────┐  ┌──────────────┐  ┌──────────────┐          │
│  │AutoScheduler │  │Analyze & Send│  │Email Sender  │          │
│  │  定时调度器   │  │ 分析发送模块 │  │ 邮件发送模块 │          │
│  └──────────────┘  └──────────────┘  └──────────────┘          │
├─────────────────────────────────────────────────────────────────┤
│                        智能体层 (Agents)                         │
│  ┌──────────┐ ┌──────────┐ ┌──────────┐ ┌──────────┐ ┌──────────┐│
│  │Data      │ │Research  │ │Training │ │Evaluation│ │Optimization││
│  │Agent     │ │Agent     │ │Agent    │ │Agent     │ │Agent      ││
│  │数据智能体 │ │研究智能体 │ │训练智能体 │ │评估智能体 │ │优化智能体  ││
│  └──────────┘ └──────────┘ └──────────┘ └──────────┘ └──────────┘│
├─────────────────────────────────────────────────────────────────┤
│                        核心层 (Core)                             │
│  ┌──────────┐ ┌──────────┐ ┌──────────┐ ┌──────────┐          │
│  │Data      │ │Feature   │ │Models    │ │Self      │          │
│  │Collector │ │Engineer  │ │Predictor │ │Learning  │          │
│  │数据采集  │ │特征工程  │ │预测模型  │ │自学习    │          │
│  └──────────┘ └──────────┘ └──────────┘ └──────────┘          │
├─────────────────────────────────────────────────────────────────┤
│                        数据层 (Data)                             │
│  ┌─────────────────────────────────────────────────────────┐   │
│  │       Vector Database (FAISS) + RAG Retrieval          │   │
│  │              向量数据库 + 检索增强生成                 │   │
│  └─────────────────────────────────────────────────────────┘   │
├─────────────────────────────────────────────────────────────────┤
│                        监控层 (Monitor)                          │
│  ┌──────────┐ ┌──────────┐ ┌──────────┐ ┌──────────┐          │
│  │System    │ │Perfect   │ │Prevent   │ │Immune    │          │
│  │Monitor   │ │Monitor   │ │Sleep     │ │System    │          │
│  │系统监控  │ │完美监控  │ │防睡眠    │ │免疫系统  │          │
│  └──────────┘ └──────────┘ └──────────┘ └──────────┘          │
├─────────────────────────────────────────────────────────────────┤
│                        加速层 (Acceleration)                     │
│  ┌─────────────────────────────────────────────────────────┐   │
│  │              C++ Core (Feature Calculator)              │   │
│  │                 C++ 特征计算加速模块                    │   │
│  └─────────────────────────────────────────────────────────┘   │
└─────────────────────────────────────────────────────────────────┘
```

### 目录结构（2026-10-30 修正版，与仓库一致）

```
PL5/
├── main.py                 # 统一入口（train/predict/analyze/schedule/status）
├── pl5_daily.py            # 日循环 stealth 启动（runpy 运行 main.py）
├── pl5_launcher.py         # 日循环守护启动器
├── src/                    # 源代码目录
│   ├── app/                # 应用调度层（auto_scheduler_v8 / analyze_and_send / email_sender）
│   ├── core/               # 核心算法层（config/data/features/models/adaptive/workflow/monitoring...）
│   ├── agents/             # 智能体模块（实验态，未接入生产主链）
│   ├── research/           # 研究验证平台
│   ├── platforms/          # 平台产物总线
│   ├── tools/              # 工具层
│   ├── ai/                 # 【已归档声明】寄生框架层，禁止生产导入
│   └── utils/              # 进程身份/管理/守护
├── monitor/                # 进程守护监控层
│   ├── pl5_guard.py        # 守护 + 重启配额
│   ├── cycle_sentinel.py   # 日循环哨兵（start_sentinel.py 入口）
│   ├── stop_stale_cycle.py # 超时停滞清理
│   ├── system_monitor.py / system_checker.py / agent_monitor.py
│   └── performance_monitor.py / perfect_monitor.py / prevent_sleep.py / alert_system.py（遗留）
├── models/                 # 模型与状态持久化（43+ 状态 JSON，契约见 config/state_registry.yaml）
├── data/                   # 历史数据
├── results/                # 预测结果
├── logs/                   # 运行日志与周期产物
├── config/                 # 配置与治理清单（model/scheduler/workflow/state_registry/...）
├── scripts/                # 部署/诊断/维护/研究脚本
└── docs/                   # 架构/审计/部署/性能/测试文档
```

## 智能体架构

### 智能体职责

| 智能体 | 职责 | 核心功能 |
|--------|------|----------|
| **Data Agent** | 数据采集与处理 | 从乐彩网获取数据，清洗、预处理 |
| **Research Agent** | 研究分析 | 特征分析、模式识别、趋势研究 |
| **Training Agent** | 模型训练 | 多模型训练、超参数优化、模型选择 |
| **Evaluation Agent** | 模型评估 | 多维度评估、性能分析、结果验证 |
| **Optimization Agent** | 策略优化 | 权重调整、策略改进、持续优化 |

### 多Agent协同决策流程

```
Data Agent → 数据采集与处理 → Research Agent → 研究分析 → Training Agent → 模型训练
                                                                 ↓
Evaluation Agent ← 模型评估 ← Optimization Agent ← 策略优化
     ↑                                                     ↑
     └─────────────────────────────────────────────────────┘
```

## 数据层架构

### 向量数据库
- **存储**: FAISS 向量索引
- **功能**: 高效相似性搜索、模式识别、历史数据检索
- **应用**: 特征向量存储、模型预测结果存储、历史模式匹配

### RAG检索系统
- **功能**: 检索增强生成，结合历史数据和模型预测
- **应用**: 智能推荐、模式分析、决策支持

## 模型链路

```
数据采集 → 特征工程(700+维) → 智能体分析 → Stacking集成(RF+GBM+ET+Ada)
                                    ↓
                              LogisticRegression元学习器
                                    ↓
                              贝叶斯权重融合 + 智能体决策
                                    ↓
                              HMM状态调整 → Copula联合调整 → BSTS趋势 → EVM极值
                                    ↓
                              向量数据库检索 → RAG增强 → 最终推荐
                                    ↓
                              归一化 → Top-8 推荐号码
```

## V8.0 新增特性

1. **智能体架构** — 多智能体协同工作，提高系统智能化水平
2. **向量数据库** — FAISS 向量索引，支持高效相似性搜索
3. **RAG检索系统** — 检索增强生成，结合历史数据和模型预测
4. **MCP协议** — 标准化工具调用，提高系统可扩展性
5. **免疫系统** — 实时监控系统性能，自动处理异常
6. **多Agent协同决策** — 智能体之间相互协作，共同决策

## 自学习闭环

```
预测 → 开奖 → 命中评估 → 记录历史 → 智能体分析 → 性能评估
                                    ↓
                    性能下降/连续下滑 → 触发重训练 → 智能体优化 → 下次预测
```

## 变化感知语义（2026-09-16 固化 · SDD 整合方案 Q-27）

**铁律（近期权重的唯一合法触发路径）**：平静期以历史长基线为准；**仅当结构突变被
双门确认（FDR-BH + 置换）后，最近的数据变化模式才获得有界决定权**。禁止任何
无条件近因偏置——i.i.d. 假设下近期模式多数为噪声，无条件加权等于放大噪声
（实测稳态 Top-8≈0.75 ≈ 理论 0.80，无明显可利用边缘）。

### 分层语义

| 层 | 语义 | 机制 | 默认 |
|----|------|------|------|
| 检测层 | 可观测上报（无门槛） | StructuralBreakMonitor 短窗(10)卡方+分位 | 常开，检出未确认 → `observed_not_confirmed` 归观测台账 |
| 准入层 | 双门确认 | 族内 FDR-BH(knob×category 分组) + 置换(n_perm=2000) | 四重门（n≥50 / n_perm≥200 / p / q）；族内 m/(n_perm+1)≥α 时 fail-closed 告警 |
| 决定权 | 有界近期影响 | 短窗 blend α≤`model_config.swb_alpha_max`(默认 0.20) | 平静期 α=0 诚实长基线 |
| 训练层 | 温和近期权重 | `time_weight_alpha`(默认 0.2 斜坡) + `rolling_train_window`(默认 0=关) | treatment 须经 A/B 实验 `time_weight_recency` RUNNING 才生效 |
| 战绩层 | 近期战绩裁决 | merit `by_model_recent`(最近 100 期 Wilson) 优先消费 | 近期可信臂不足回退全历史（留痕 `recency_source`） |

### 完整闭环

```
平静期: 长基线主导（α=0, time_weight 0.2 温和, 全历史战绩）
   │ 结构突变发生（监测器短窗检出）
   ▼
双门确认（族内 FDR + 置换, 可达性校验守卫）
   │ EDGE_DETECTED
   ▼
变化期: 近期决定权生效（短窗 blend α≤α_max / 软偏置有界 / 近期战绩裁决）
   │ 突变消退
   ▼
回到平静期（自动回退长基线, 每周期重算无陈旧残留）
```

依据：`docs/audit/self_learning_audit_20260913.md` §11（四重门闭式死锁）与 §12
（历史/近期权重 0.28% 量化）；实现：Task-18/19（SDD 整合方案 2026-09-16）。
