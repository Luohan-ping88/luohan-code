# 01 项目总览

## 1.1 项目定位

PL5 是一套面向中国体育彩票「排列五」的单机自动化分析与预测系统。核心任务：

- 对下一期开奖的 **5 个位置**（万 `wan` / 千 `qian` / 百 `bai` / 十 `shi` / 个 `ge`）分别输出
  **0–9 的概率分布**与 **Top-8 号码池**；
- 每个日循环完成：数据采集 → 特征工程 → 训练 → 样本外验证 → 预测 → 对账评估 →
  自学习决策 → 报告邮件 → 可观测/健康验真；
- 所有「学习」动作必须可审计、可回滚、有证据门控，默认不自动改生产。

### 业务约束

| 约束 | 含义 | 代码体现 |
|---|---|---|
| 5 位置独立建模 | 逐位置 10 分类 | `POSITIONS = ["wan","qian","bai","shi","ge"]` |
| Top-8 交付 | 每位给 8 个候选 | `predict(..., top_k=8)` |
| 零假设参照 | 10 选 8 随机命中期望 0.80 | `_TOP8_BASELINE = 0.80` |
| 禁止未来数据 | 特征只能用开奖前可见信息 | `honor_contract`、因果特征、`_add_*_causal` |
| 未验证不进生产 | 新特征/新策略须过 OOS + 统计门 | 四重门、A/B、`auto_apply=false` 默认 |

## 1.2 关键事实快照

| 维度 | 事实 |
|---|---|
| 入口 | [main.py](../../main.py)，子命令 `train / predict / analyze / schedule [--once] / status` |
| 唯一执行器 | [AutoSchedulerV8](../../src/app/auto_scheduler_v8.py#L93) |
| 日循环锚点 | README/guard 口径 23:01；配置 `data_fetch_time=23:16`；实际计划任务 `PL5_DailyCycle` 当前 Disabled，由哨兵/guard 自愈拉起 |
| 主链 | 基础 16 步；当前配置动态插入 10 步后为 26 步 |
| 任务映射 | 30 项（`task_map`），含不挂主链的处理器 |
| 特征 | 21 组特征函数；契约 171 列；版本快照 292 份 |
| 模型 | 6 模型融合：stacking / hmm / copula / bsts / mamba / itransformer |
| 训练框架 | scikit-learn + LightGBM + hmmlearn；深度模型为**纯 numpy 手写**，生产未安装 torch/TF |
| 状态治理 | `config/state_registry.yaml` 登记 owner/writer/reader/cadence/新鲜度 |
| 配置单源 | `src/core/config_effective.py` 合并 4 份配置，落 `logs/effective_config.json` |
| 健康 | 四维 SLO：availability / data_freshness / model_quality / governance |
| 部署 | Windows 计划任务 + 本地 venv，单机单实例，`.scheduler_run_lock` 防并发 |

### 规模读数（2026-11-13）

- `src/` 329 个 Python 文件，约 120,643 行；
- 最大的几个文件：
  - [auto_scheduler_v8.py](../../src/app/auto_scheduler_v8.py) 约 456 KB
  - [enhanced_predictor.py](../../src/core/models/enhanced_predictor.py) 约 318 KB
  - [self_learning.py](../../src/core/self_learning.py) 约 298 KB
  - [engineer.py](../../src/core/features/engineer.py) 约 156 KB
- 测试 247 个文件；文档 93 个 Markdown。

> 规模本身是风险信号：四个超大文件承担了调度、融合、自学习、特征四条主链的核心逻辑，
> 修改时的回归半径很大。升级方案中会把「拆分与接口化」列为工程前置项。

## 1.3 业务闭环

```
                   ┌──────────────────────────────┐
                   │ 数据源: 乐彩网 / 本地 CSV / 备份 │
                   └──────────────┬───────────────┘
                                  v
                   PL5DataCollectorV8.update_data()
                   交叉校验 / 版本 / 备份 / 落盘
                                  v
        FeatureEngineerV9.extract_all_features(honor_contract=True)
        21 组特征 + swb + cyclic + decorrelate + NaN 护栏
        契约锁: models/feature_versions/latest.json (171 列)
                                  v
        EnhancedPL5Predictor.fit()  (逐位置训练 6 模型)
        stacking / hmm / copula / bsts / mamba / itransformer
                                  v
        EnhancedPL5Predictor.predict(top_k=8)
        权重仲裁 -> 加权/共识融合 -> 反饥饿 -> SWB 混合 -> 人工校正 -> Top-8
                                  v
        results/prediction_<period>.json + prediction_archive
                                  v
        开奖后: 对账/评估/三次佐证/最终验证
                                  v
        自学习闭环:
          FeedbackLearning / SelfLearningSystem / SuperLearningCoordinator
          signal_gate / horizon_drift / structural_break / experience_replay
          counterfactual_ledger / OC decision (shadow)
                                  v
        send_report (邮件) -> observability_center_sweep
        -> system_health.json + cycle_invariants.json
```

## 1.4 目录结构

```
f:\PL5
├─ main.py                      统一 CLI 入口
├─ pl5_daily.py                 stealth 入口（runpy 运行 main.py）
├─ pl5_launcher.py              日循环守护启动器（keepalive + watchdog + pipeline）
├─ start_sentinel.py            哨兵入口
├─ start_*.bat / stop_service.bat
├─ config/                      配置与治理清单
│  ├─ model_config.yaml         模型超参
│  ├─ scheduler_config_v8.json  调度/任务开关/门控参数
│  ├─ workflow_config.json      工作流/回调链开关
│  ├─ state_registry.yaml       状态文件契约
│  ├─ fusion_arbitration.json   融合权重仲裁
│  └─ module_policy.yaml        模块归档策略
├─ src/
│  ├─ app/                      应用/调度/邮件
│  ├─ core/                     核心引擎（数据/特征/模型/学习/治理）
│  ├─ agents/                   多 Agent（实验态）
│  ├─ ai/                       已归档寄生框架层（禁止生产导入）
│  ├─ research/                 科研验证平台
│  ├─ platforms/                产物总线
│  ├─ tools/                    工具层（大量历史/实验代码）
│  └─ utils/                    进程身份/管理
├─ monitor/                     进程守护（guard/sentinel/keepalive）
├─ cpp_core/                    C++ 特征加速（可选）
├─ scripts/                     部署/诊断/维护/研究脚本（231 个）
├─ tests/                       测试（247 个文件）
├─ models/                      模型 pkl + 状态 JSON + 特征版本
├─ data/                        原始/处理后数据
├─ results/                     预测结果/报告/审计
├─ logs/                        运行日志/台账/健康/不变量
├─ docs/                        架构/审计/设计/本 Wiki
├─ frontend/                    dashboard.html / login.html
├─ workflows/                   编排器持久化 JSON
└─ knowledge_graph/             知识图谱 graph.db
```

## 1.5 核心术语

| 术语 | 定义 | 关键位置 |
|---|---|---|
| 契约 / 特征契约 | 训练时锁定的特征列集合，预测时严格对齐、缺失补 0、多余丢弃 | [feature_version_manager.py](../../src/core/features/feature_version_manager.py#L49) |
| 佐证链 | 三次预测验证 + 深度策略 + 预览 + 最终预测 + 售前预测 | `custom_tasks` |
| 学习契约 | 每周期末尾单点评估的统一学习决策（`action` + `gates` + `confidence`） | [super_learning.py](../../src/core/adaptive/super_learning.py#L93) |
| 信号门 | 判断「本期是否有可拒绝零假设的信号」的准入闸门 | [signal_gate.py](../../src/core/adaptive/signal_gate.py#L606) |
| SWB | 短窗结构突变（short-window break）特征与后验混合 | [structural_break_monitor.py](../../src/core/analysis/structural_break_monitor.py#L190) |
| 影子 / 旁路 | 只写观测台账、不改变生产数值的模式 | `mode: observation` |
| OC | Observability Center，可观测中心/决策面 | `src/core/observability/` |
| 四重门 | OOS + 二项 + FDR-BH + 置换零分布 | `src/research/experiment_runner.py` |
| 反饥饿 | 融合后最低概率过低时的按位抬升校正 | [enhanced_predictor.py](../../src/core/models/enhanced_predictor.py#L3304) |
| 共识融合 | Top-8 先按「被几个模型选中」排序，再按平均名次 | [enhanced_predictor.py](../../src/core/models/enhanced_predictor.py#L3256) |

## 1.6 建议阅读路径

1. **新成员**：本文件 → [02 架构](02-architecture.md) → [06 运行](06-runtime.md)。
2. **要改预测/训练**：[07 智能学习](07-intelligent-learning.md) → [04 关键类](04-key-classes.md) 中 `EnhancedPL5Predictor` 与 `FeatureEngineerV9`。
3. **要改调度/运维**：[02 架构](02-architecture.md) 的任务链与执行语义 → [06 运行](06-runtime.md)。
4. **要做算法升级**：[07 智能学习](07-intelligent-learning.md) 的实证读数与限制 → [08 升级方案](08-upgrade-plan.md)。
