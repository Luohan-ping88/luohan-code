# 06 项目运行方式

## 6.1 环境准备

### 要求

- Windows（生产部署形态为 Windows 计划任务 + 本地 venv）。
- Python 3.10–3.12（`pyproject.toml`/`pytest.ini` 口径）。
- 建议使用仓库自带 `venv/`，或新建虚拟环境。

### 安装

```powershell
cd f:\PL5
python -m venv venv
.\venv\Scripts\python.exe -m pip install -r requirements.txt
```

可选/重型依赖不要在生产环境安装：

```text
requirements-optional.txt 中 torch / xgboost / openai / llama-cpp / bs4 均为注释状态
```

> `numpy==2.4.4` 与 TensorFlow 不兼容；安装 TF/torch 可能破坏 LightGBM/sklearn 运行环境。
> 如需深度模型实验，请使用独立 venv（见 08 升级方案）。

## 6.2 常用命令

| 命令 | 作用 |
|---|---|
| `python main.py status` | 查看数据版本、训练信息、模型文件 |
| `python main.py train` | 全量训练（默认并行） |
| `python main.py train --sequential` | 顺序训练（不使用并行） |
| `python main.py train --force` | 允许覆盖生产模型（先备份 `models/_backup_<ts>/`） |
| `python main.py predict` | 加载模型预测下一期；无模型则即时训练 |
| `python main.py predict --force` | 即时训练时允许覆盖生产模型 |
| `python main.py analyze` | 分析并发送邮件 |
| `python main.py schedule --once` | 执行单次完整日循环后退出 |
| `python main.py schedule` | 启动定时调度模式 |
| `python pl5_launcher.py` | 启动 keepalive + watchdog + pipeline |
| `python start_sentinel.py` | 启动日循环哨兵 |

`schedule --once` 结束时会显式释放 run lock 与 loky 执行器，然后 `os._exit`，
避免非 daemon 线程导致进程挂起（[main.py:320-359](../../main.py#L320)）。

## 6.3 计划任务与守护

### 当前机器实际任务

| 任务 | 状态 | 时间 | 说明 |
|---|---|---|---|
| `PL5_PreCycleAuditGate` | Ready | 22:45 | 启动前审计门 |
| `PL5_PreLaunch_FreeMemory` | Ready | 22:50 | 预启动内存清理 |
| `PL5_DailyCycle` | Ready | 23:20 | 幂等兜底：`scripts/ensure_cycle_launch.py` → `guard._maybe_restart`；主链在跑/本周期已完成则空转退出 |
| `PL5_DataQualityGate` | Ready | 06:25 | 数据质量 |
| `PL5_ObservabilityCenter` | Ready | 07:05 | OC 独立刷新 |
| `WB_DataCycleSentinel` | Ready | 每 5 分钟 | 哨兵 |

查询命令：

```powershell
Get-ScheduledTask -TaskName "PL5_*" | Select TaskName,State
Get-ScheduledTask -TaskName "PL5_*" | Get-ScheduledTaskInfo |
  Select TaskName,LastRunTime,LastTaskResult,NextRunTime
```

### 重新注册计划任务

```powershell
powershell -ExecutionPolicy Bypass -File scripts\create_scheduled_tasks.ps1
```

注意：该脚本中 `PL5_DailyCycle` 描述为 23:16，而实际任务/README 为 23:01；
执行前先确认目标口径。

### 守护链路

```
WB_DataCycleSentinel (每 5 分钟)
  └─ 发现今日未成功且管线不在
       └─ pl5_guard.py
            └─ pl5_daily.py schedule --once
                 └─ main.py → AutoSchedulerV8.run_full_pipeline()
```

- `monitor/pl5_proc_utils.py` 是「今日是否已完成」「重启配额」「安全环境」的唯一真源。
- `pl5_guard.py` 会在自身或 `pl5_proc_utils.py` 变更后自重启，加载新版本。
- `pl5_launcher.py` 启动前会把旧 `workflow_state.pkl/json` 改名备份，强制新周期。

## 6.4 配置修改指引

| 想改什么 | 改哪里 | 注意 |
|---|---|---|
| 模型超参/权重 | `config/model_config.yaml` | 6 模型权重缺失键会用默认值补齐后归一化 |
| 任务时间/开关 | `config/scheduler_config_v8.json` | `enabled` 决定任务是否动态插入主链 |
| 重试/回调链 | `config/workflow_config.json` | `callback_chain_enabled` 默认 false，不建议开启 |
| 融合仲裁 | `config/fusion_arbitration.json` | `mode=strategy_override` 时数值与原基线逐位一致 |
| 特征组开关 | `config/model_config.yaml` 的 `feature_engineering.feature_groups` | 与 `models/feature_config_v9.json` 可能双源，改前确认 |
| 信号门参数 | `config/scheduler_config_v8.json` 的 `signal_gate` | 唯一真源；`model_config.yaml` 同名段不是消费者 |
| 学习契约 | `config/scheduler_config_v8.json` 的 `learning_contract` | 关闭仅用于紧急回滚 |
| 状态文件登记 | `config/state_registry.yaml` | 新增状态必须登记 |

## 6.5 环境变量

| 变量 | 默认 | 作用 |
|---|---|---|
| `PL5_FUSION_MODE` | `consensus` | `consensus`（共识优先）或 `weighted`（0.65 概率 + 0.25 投票） |
| `PL5_FUSION_ARB` | `1` | `0` 强制走 legacy 权重解析（代码级回滚） |
| `PL5_FIX_SEED_FOR_PREDICTION` | `0` | `1` 时按 `(period, 特征维度)` 固定随机种子 |
| `PL5_PREDICT_WORKERS` | `1` | 仅兼容保留；预测热路径已串行 |
| `PL5_REVIEW_AFTER_DATA` | `1` | `0` 把 `continuous_review` 恢复到 `send_report` 之前 |
| `PL5_TASK_TIMEOUT_BLOCKS_SUCCESS` | `0` | `1` 时槽位超时任务不计入成功，可阻断 `all_success` |
| `PL5_ADAPTIVE_SELECT_TOP` | `0` | `1` 启用自适应特征数 |
| `PL5_RL_EXPERIMENTAL` | 未设 | `true` 启用实验性 RL 权重优化 |
| `PL5_SSL_PRETRAIN` | `0` | `1` 启用离线自监督预训练对照 |
| `PL5_CROSS_VALIDATION` | `enforce` | `enforce/report/off` 数据源交叉校验模式 |
| `PL5_NUM_THREADS` | 由 `build_safe_env()` 决定 | 内存安全并行度；`1` 恢复单线程保守模式 |

## 6.6 测试

```powershell
.\venv\Scripts\python.exe -m pytest
.\venv\Scripts\python.exe -m pytest tests\unit\test_feature_engineering.py -q
.\venv\Scripts\python.exe -m pytest -m "not slow"
```

- 配置：[pytest.ini](../../pytest.ini)
- `testpaths=tests`；`norecursedirs=scripts results _archive`
- 标记：`unit/integration/e2e/performance`、`data/model/validation`、`slow/fast`
- 当前测试文件 247 个。
- 额外质量门：
  - `scripts/check_evolution_discipline.py`（模型进化纪律）
  - `scripts/check_feature_contract.py`（特征契约）
  - `scripts/audit_gate_lock.py`（审计门锁）
  - `scripts/check_prediction_archive_continuity.py`（预测归档连续性）

> 本文档生成过程中**未执行**全量 pytest；运行结果以实际命令输出为准。

## 6.7 运维排障

| 症状 | 优先检查 | 关键文件/命令 |
|---|---|---|
| 日循环没跑 | 审计门是否 PASS、guard 是否存活、今日是否已成功 | `PL5_PreCycleAuditGate`、`pl5_guard.log`、`logs/scheduler_v8_status.json` |
| 任务大量 BLOCKED | 上游是否 FAILED | `scheduler_v8_status.json` 的 `last_failed_tasks/last_blocked_tasks` |
| 数据陈旧 HOLD | 网络抓取/本地回退 | `data_version.json`、`data/processed/pl5_processed.csv`、`collector` 日志 |
| 预测契约失败 | 特征列数是否匹配 171 | `FeatureContractError`、`feature_versions/latest.json` |
| 模型加载失败 | sklearn/numpy 版本、pkl 损坏、186 维隔离文件 | `models/*.pkl`、`model_version_log.json` |
| 内存高/OOM | 并行度、模型栈、loky | `PL5_NUM_THREADS=1`、`PL5_PREDICT_WORKERS=1`、`cycle_timing.json` |
| 邮件未发 | 凭据、发送锁、去重 | `config/email_config.json`、`email_send_lock.json`、`analyze_and_send` 日志 |
| 健康 degraded | 四维 SLO 哪个维低 | `models/system_health.json` 的 `slo/components` |
| 周期不变量失败 | 6 项检查 | `logs/cycle_invariants.json` |
| 学习契约重复/矛盾 | 是否同周期多次 evaluate | `models/super_learning_state.json`、`learning_contract` 日志 |
| 扫描任务报错但不影响交付 | 旁路失败是预期 | 对应 `*_state.json` 与日志 |

### 常用诊断命令

```powershell
# 健康快照
Get-Content models\system_health.json -Raw | ConvertFrom-Json | ConvertTo-Json -Depth 4

# 周期不变量
Get-Content logs\cycle_invariants.json -Raw | ConvertFrom-Json

# 最新学习契约
Get-Content models\super_learning_state.json -Raw | ConvertFrom-Json |
  Select-Object -ExpandProperty last

# 调度状态
Get-Content logs\scheduler_v8_status.json -Raw | ConvertFrom-Json

# 最近任务耗时
Get-Content logs\cycle_timing.json -Raw | ConvertFrom-Json
```

## 6.8 产物与日志

| 位置 | 内容 |
|---|---|
| `logs/daily_cycle_run_PROD_*.log` | 日循环 stdout/stderr |
| `logs/pl5_guard.log` / `pl5_launcher.log` / `cycle_sentinel.log` | 守护日志 |
| `logs/task_history_v8.pkl` | 任务历史 |
| `logs/scheduler_v8_status.json` | 最近运行状态/失败/阻断 |
| `logs/workflow_state.pkl` | 编排器状态（续跑） |
| `logs/effective_config.json` | 有效配置快照 |
| `logs/cycle_timing.json` | 逐任务耗时 |
| `logs/cycle_invariants.json` | 终态验真 |
| `models/system_health.json` | 健康快照 |
| `results/prediction_<period>.json` | 预测结果 |
| `logs/prediction_archive.json` | 预测归档 |
| `logs/experience_replay/` | 经验回放台账 |
| `logs/oc_decisions/` | OC 决策/影子 |

## 6.9 安全与凭据

- `config/email_config.json`、`config/.jwt_secret`、`config/.secrets_salt` 属敏感配置，
  不应提交；仓库只保留 `config/email_config.example.json` 模板。
- `config/model_config.yaml` 中仍可见 `auth_code`/`email`/`recipient` 字段（历史遗留），
  部署前应迁移到环境变量或 `.env`。
- `src/ai/`、`src/tools/api_layer.py` 涉及 FastAPI/JWT/用户库（`data/users.db`），
  但不在生产主链；不要在生产环境启动 `python -m src.ai.api`。

## 6.10 Docker 说明

`Dockerfile`/`docker-compose.yml` 是**实验路径，不是生产部署物**：

- 镜像 `CMD` 指向已归档的 `src/ai/api.py`；
- `HEALTHCHECK` 依赖 `python:3.12-slim` 未安装的 `curl`；
- `.dockerignore` 与 compose 的 `volumes: .:/app` 口径不一致。

在明确「保留并修复」或「移除」之前，不要把 Docker 写入生产部署链路。
