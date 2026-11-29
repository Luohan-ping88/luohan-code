# PL5 Code Wiki（2026-11-13 代码快照）

> 本目录是对 `f:\PL5` 仓库的**代码级**结构化梳理，覆盖整体架构、模块职责、关键类与函数、
> 依赖关系、运行方式，以及对智能学习模型的深度分析与升级建议。
>
> 事实优先级：**运行代码 > 配置/状态文件 > 活性文档（README/本 Wiki）> 带日期的历史设计/审计文档**。
> 本 Wiki 中出现的行号均以 2026-11-13 工作区为准；代码继续演进后行号可能漂移。

---

## 文档地图

| 文档 | 内容 | 适合读者 |
|---|---|---|
| [01-overview.md](01-overview.md) | 项目定位、关键事实、业务闭环、目录结构、术语表 | 第一次接触本项目 |
| [02-architecture.md](02-architecture.md) | 分层架构、运行时拓扑、26 步日循环、执行语义、配置与状态治理 | 架构/运维 |
| [03-modules.md](03-modules.md) | `src/`、`monitor/`、`scripts/` 等模块职责总表 | 开发者 |
| [04-key-classes.md](04-key-classes.md) | 关键类/函数签名、输入输出、副作用、调用关系 | 开发者/评审 |
| [05-dependencies.md](05-dependencies.md) | 外部依赖、内部依赖图、数据/状态产物、配置依赖、耦合风险 | 架构/维护 |
| [06-runtime.md](06-runtime.md) | 安装、命令、计划任务、环境变量、测试、排障、产物位置 | 运维/新成员 |
| [07-intelligent-learning.md](07-intelligent-learning.md) | 智能学习模型深潜：特征、六模型、融合、自学习闭环、门控、实证读数 | 算法/研究 |
| [08-upgrade-plan.md](08-upgrade-plan.md) | 结合前沿技术的可落地升级方案、阶段、验收门槛、风险 | 决策/算法/工程 |
| [09-detailed-analysis-report.md](09-detailed-analysis-report.md) | **独立深度分析报告**：执行摘要、工程/模型诊断、问题分级、根因、结论 | 决策/评审/管理层 |
| [10-implementation-roadmap.md](10-implementation-roadmap.md) | **实施路线图与验收标准**：M0–M5 里程碑、任务清单、统计/工程/运行门禁、回滚 | 项目/算法/工程/运维 |

---

## 30 秒看懂

```
数据采集(乐彩/本地/备份)
  -> 特征工程(21 组, 契约锁 171 列)
  -> EnhancedPL5Predictor(6 模型逐位融合, Top-8)
  -> 预测归档/对账/评估
  -> 自学习闭环(信号门/漂移/经验回放/统一学习契约)
  -> 报告邮件 + 可观测中心/健康快照/周期不变量
```

- **统一入口**：[main.py](../../main.py)
- **唯一执行器**：[AutoSchedulerV8](../../src/app/auto_scheduler_v8.py#L93)
- **主预测器**：[EnhancedPL5Predictor](../../src/core/models/enhanced_predictor.py#L1082)
- **特征工程**：[FeatureEngineerV9](../../src/core/features/engineer.py#L939)
- **自学习决策**：[SelfLearningSystem](../../src/core/self_learning.py#L498) + [SuperLearningCoordinator](../../src/core/adaptive/super_learning.py#L39)
- **任务编排**：[IntelligentWorkflowOrchestrator](../../src/core/workflow/orchestrator.py#L69)

---

## 快照事实

| 项 | 读数 | 来源 |
|---|---|---|
| 代码快照 | `029a0be chore(models): 学习产物自动入库 2026302` | `git log -5` |
| `src/` Python 文件 | 329 个，约 120,643 行 | 工作区统计（排除 `__pycache__`） |
| 测试文件 | 247 个 `test_*.py` | `tests/` 递归统计 |
| Markdown 文档 | 93 个 | `docs/` 递归统计 |
| 特征契约 | 171 列，`v20261113_001810_3b467893` | [models/feature_versions/latest.json](../../models/feature_versions/latest.json) |
| 主链任务 | 基础 16 步；当前配置动态插入后 26 步 | [auto_scheduler_v8.py](../../src/app/auto_scheduler_v8.py#L519) |
| 任务映射 | 30 项（含未挂主链的 `signal_pool` / `param_bank` / `learning_digest` 等） | 同上 |
| 模型组合 | stacking / hmm / copula / bsts / mamba / itransformer | [enhanced_predictor.py](../../src/core/models/enhanced_predictor.py#L1095) |
| 运行环境 | Python 3.10–3.12；numpy 2.4.4；LightGBM 4.6.0；无生产 torch/TF | [requirements.txt](../../requirements.txt) |
| 最新健康快照 | `overall=degraded`，SLO 综合 95.5（治理维 70） | [models/system_health.json](../../models/system_health.json) |
| 最新周期不变量 | `passed=true`；6 项检查全过 | [logs/cycle_invariants.json](../../logs/cycle_invariants.json) |
| 最新准确率台账 | 全体 Top-8 = 0.7842（950 期位）；万位 0.7316，判定 ACTION | [logs/accuracy_control_latest.md](../../logs/accuracy_control_latest.md) |

> 说明：0.80 是「10 选 8」的**零假设参照**，不是能力上限；低于它说明当前周期/窗口未跑赢随机基线，
> 高于它也不等于已到顶。本项目在 [MODEL_EVOLUTION_DISCIPLINE.md](../MODEL_EVOLUTION_DISCIPLINE.md)
> 中已把这条语义固化为纪律（D1/D2/D3）。

---

## 已知口径差异（阅读时务必注意）

1. **23:01 vs 23:20**：周期锚点仍是 23:01（由 `monitor/pl5_guard.py` 在 22:45 审计门放行后拉起）；
   计划任务 `PL5_DailyCycle` 已由「Disabled + 23:16 直连 `pl5_daily.py schedule --once`」改为
   **Ready + 23:20 + `scripts/ensure_cycle_launch.py`**（幂等兜底，复用 guard 的全部护栏；
   主链在跑或本周期已完成则空转退出）。`scripts/create_scheduled_tasks.ps1` 已同步，重装任务表不会回滚。
   以「实际计划任务 + guard」为准。
2. **`docs/CODE_WIKI.md` 为旧版整合文档**（2026-10-30），部分数字（如 23:16、任务数口径）已落后；
   本目录是 2026-11-13 重新按代码核对后的版本。
3. **`Dockerfile`/`docker-compose.yml` 不是生产部署物**：镜像 `CMD` 指向已归档的 `src/ai/api.py`，
   `HEALTHCHECK` 依赖镜像内不存在的 `curl`；生产是 Windows 计划任务 + 本地 venv。
4. **`src/ai/` 是已归档寄生框架层**，生产代码零引用；`src/agents/` 为实验态，未接入主链。

---

## 阅读约定

- 路径默认相对仓库根 `f:\PL5`。
- 「主链」= `AutoSchedulerV8.custom_tasks` 实际执行的顺序。
- 「契约」= `models/feature_versions/latest.json` 中的 `feature_cols`（当前 171 列）。
- 「旁路/影子」= 只写观测台账、不改变预测数值的模块。
- 「fail-closed」= 证据不足/异常时拒绝动作；「fail-open」= 异常时沿用旧行为。
