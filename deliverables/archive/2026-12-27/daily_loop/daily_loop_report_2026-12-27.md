# PL5 V10.4 日循环实跑取证报告（2026-12-27 夜间轮）

- 取证对象：云端副本运行目录 `/home/trae/pl5-run-20261227/repo`，基线 `main = 3cb8d96159a746af3380bcd21ee366fab6cca04b`（运行期间未改源码）
- 运行窗口：2026-12-27 23:13:51 → 2026-12-28 03:22:26（Asia/Shanghai），总耗时 **14,915 s（4h08m35s）**
- 运行形态：单机单实例、非容器化；独立 session（`setsid`）后台运行；venv `/home/trae/pl5-run/venv`（Python 3.13.5）
- 结论一句话：**主链 29/29 任务全部 completed，退出码 0；预测 2026348 已归档，三次佐证 top-8 逐位一致；邮件按预期熔断（无凭据，未外发）；健康终态 `degraded`（无 critical），SLO composite 67.5**
- 约束遵守：未改 `src/`、`config/`、`main.py`、`monitor/`；未创建 `.env`、未接触/写入任何凭据；未访问 `F:\PL5` 与 `F:\cloud\luohan-code`

---

## 1. 前置与基线

| 项 | 实测 |
|---|---|
| 仓库副本 | `/home/trae/pl5-run-20261227/repo`（`git clone --branch main` 自云端工作树） |
| HEAD / 分支 | `3cb8d96159a746af3380bcd21ee366fab6cca04b` / `refs/heads/main` |
| 入口 | `python main.py schedule --once` → `AutoSchedulerV8.run_full_pipeline()` |
| 运行时 | Python 3.13.5（项目声明 3.10–3.12，CI 3.12；沙箱仅 3.13.5） |
| 依赖 | `/home/trae/pl5-run/venv`（requirements 全量，含 lightgbm 4.6.0 / scikit-learn 1.8.0 / pandas 2.3.3 / numpy 2.4.4 / scipy 1.17.1 / pyyaml） |
| 上游数据源 | `https://data.17500.cn/pl5_asc.txt`（Chrome UA）HTTP 200，367,085 bytes，最新 **2026347（2026-12-27）** |
| 冷启动状态 | 半冷启动：`data/raw/pl5_history.txt` 7,793 行（至 2026319）→ 运行后 **7,822 行（至 2026347）**；`data/processed/pl5_processed.csv` 7,794 数据行 → **7,822 数据行**；`models/` 49 → 55 个文件 |
| 初始缺失产物 | `models/enhanced_predictor_v10.pkl`（02:24 生成，6,355,726 B）、`models/feature_versions/latest.json`（02:24 生成，版本 `v20261228_022439_a73546c0`，89 特征）、`logs/data_quality.json`（**全程缺失**） |
| 锁 | 启动时无陈旧锁冲突；结束（03:22:25）后 `logs/.scheduler_run_lock` 已释放 |

---

## 2. 任务链与时间线（29/29 completed）

| 任务 | 状态 | 耗时(s) | 起止（+0800） |
|---|---|---|---|
| data_fetch | completed | 7.7 | 23:13:56 → 23:14:04 |
| reconcile_archive | completed | 4.9 | 23:14:11 → 23:14:16 |
| process_monitor | completed | 0.0 | 23:14:11 |
| continuous_review | completed | 0.0 | 23:14:36 |
| evaluation | completed | 1,966.5 | 23:14:36 → 23:47:23 |
| optimization | completed | 253.3 | 23:47:23 → 23:51:36 |
| **training** | completed | **9,202.4** | 23:51:36 → 02:24:59 |
| self_evolve | completed | 39.1 | 02:24:59 → 02:25:38 |
| incremental_training | completed | 10.8 | 02:25:38 → 02:25:49 |
| first_prediction_verification | completed | 849.3 | 02:25:49 → 02:39:59 |
| second_prediction_verification | completed | 756.7 | 02:39:59 → 02:52:36 |
| third_prediction_verification | completed | 787.3 | 02:52:36 → 03:05:43 |
| deep_strategy_optimization | completed | 866.4 | 03:05:43 → 03:20:10 |
| prediction_preview | completed | 47.9 | 03:20:10 → 03:20:58 |
| final_prediction | completed | 12.7 | 03:20:58 → 03:21:11 |
| final_prediction_verification | completed | 11.8 | 03:21:11 → 03:21:23 |
| pre_sale_prediction | completed | 11.8 | 03:21:23 → 03:21:35 |
| send_report | completed | 4.3 | 03:21:37 → 03:21:41 |
| research_sweep / signal_gate_sweep / horizon_drift_sweep / oc_decision_sweep / direction_admission_shadow / learning_artifact_sweep / lockbox_sweep / learning_contract / supervisor_sweep / auto_action_sweep / observability_center_sweep | completed | <0.1 each | 03:21:37 → 03:22:25 |

- `status_counts = {'completed': 29}`，无 `failed` / `blocked`；`state_contract` 校验 `ok=True tasks=29 violations=0 warnings=0`。
- 与 2026-12-26 轮次对比：上一轮 `horizon_drift_sweep` 因沙箱 FUSE `ESTALE` 失败并连带阻断 2 个下游、退出码 1；本轮同一位置 **completed**（未复现环境故障）。
- 耗时结构：training 占 61.7%（9,202.4 s，其中模型训练 `report_info.training_time=9202.37 s`），evaluation 13.2%，deep_strategy 5.8%，三次验证合计 2,393.3 s（16.0%）。
- 预算：应用预算 7,200 s，本轮 **14,915 s = 2.07×**，触发 open 告警（`周期总耗时 14909s 超预算 7200s`）。

---

## 3. 数据与预测产物

- 采集：`data_fetch` 成功，`record_count=7822`，`latest_period=2026347`（较基线新增 2026320–2026347 共 28 期）。
- 训练：`report_info`：`training_status=SUCCESS`、`feature_count=89`、`data_count=7822`、`model_version=V10.4`（pkl 元数据 `V10.0`，89 特征）。
- 预测归档 `data/archive/prediction_archive.json`：246 条，最新 **2026348**（`source=precomputed_reuse`，`archived_at=2026-12-28T03:21:41`，`strategy=null`）。

| 位置 | top-8 | 最大概率 | uncertainty_detail（aleatoric / epistemic / boundary_risk / agreement） |
|---|---|---|---|
| wan | [3, 5, 4, 6, 2, 0, 8, 7] | 0.1026 | 0.999905 / 0.8 / 0.193891 / 0.333333 |
| qian | [7, 4, 2, 1, 3, 8, 5, 6] | 0.1025 | 0.999920 / 0.8 / 0.195124 / 0.333333 |
| bai | [4, 3, 9, 1, 2, 5, 6, 7] | 0.1021 | 0.999913 / 0.8 / 0.193482 / 0.333333 |
| shi | [4, 5, 3, 2, 8, 1, 7, 0] | 0.1019 | — |
| ge | [3, 7, 2, 5, 4, 6, 1, 8] | 0.1030 | — |

- 概率接近均匀（max_p ≈ 0.102–0.103，均匀 0.100），`no_signal_gate=null`，`selected_strategy=None`，符合「无信号」现状。
- 三次佐证一致性：first/second/third 的 top-8 **逐位置完全相同**（wan `[3,5,4,2,6,0,8,7]` 等 5 位全部 `identical=True`）；`final_prediction.verification_consistency.overall=1.0`（5 位置均 1.0，`verification_count=3`）。
  - 说明：`prediction_preview` 日志的「与首次佐证一致性 0.80」是按首次佐证 top-10 与 preview top-8 的重合比例计算（8/10），不是不一致。
- 报告产物：`results/prediction_2026348_report.html`（32,572 B）、`results/prediction_2026348_report.txt`（12,502 B）；`logs/final_prediction.json`（69,948 B）。
- 融合权重（归档）：stacking 0.172 / hmm 0.310 / copula 0.112 / bsts 0.112 / mamba 0.149 / itransformer 0.144（wan 位置；其余位置相近）。

---

## 4. 邮件环节（按预期熔断，未外发）

```
[03:21:41] [WARNING] 未找到任何邮件凭据来源(环境变量/config/*.json)。
候选路径: .../config/email_config.prod.json, .../config/email_config.json, .../email_config.json
[03:21:41] [ERROR]   [F-06] 邮件凭据无效(占位符或空缺)，已阻断发送。
[03:21:41] [INFO]   [F-06] 邮件凭据来源: env (env覆盖优先)
[03:21:41] [WARNING]   [熔断] send_email=False，已阻断邮件发送（预测仍归档，不做基于退化模型的动作）
[03:21:41] [INFO] ✓ 预测在21:16前完成（本轮未请求发送邮件）
```

- 未创建 `.env`、未写入任何凭据；`send_report` 返回成功（完成报告生成与归档），但 `send_email=False`，无任何外发连接。
- 日志与归档已做脱敏（邮箱/凭据模式替换为 `<email>` / `<redacted>`），归档内无 token/凭据。

---

## 5. 健康终态与告警

`models/system_health.json`（generated_at 2026-12-28T03:22:25）：

- `overall = degraded`；`critical_reasons = []`；`degraded_reasons = ["alerts_unhealthy", "data_quality_unhealthy"]`
- SLO：`composite = 67.5`，`availability = 70.0`，`data_freshness = 30.0`，`model_quality = 100.0`（top8 命中率 0.80 = 基线），`governance = 70.0`，`min_dimension = 30.0`，`status = critical`
- 分量：`pipeline.healthy=false`（`last_run_success=null`，快照在最后任务内生成，scheduler 状态尚未回写；`failed_tasks=[]`、`blocked_tasks=[]`、`pending_tasks=[]`）；`data_quality.healthy=false`（`severity=unknown`、`generated_at=null`、文件缺失）；`alerts.healthy=false`（active 3，all_active 4）；`observability_center.healthy=true`；`restart_cap.healthy=true`（count 0）；`model_quality.healthy=true`
- 告警（`models/alert_state.json`）：`open` 5 条 = 1 条 `system_health=degraded: alerts_unhealthy` + 4 条 `周期总耗时超预算 7200s`（7,779 / 8,156 / 8,673 / 14,909 s；含本轮 14,909 s）；`expired` 19、`resolved` 7
- `gate_v2` 影子双写：`logs/gate_v2_shadow.jsonl` 存在，**24 条记录**（76,296 B），最后一条为 `third_prediction_verification / voting_ensemble`（旧 HOLD ↔ 新 INCONCLUSIVE，`v2_underpowered_not_hold`，`decision_authority=legacy`、`applied=false`）→ 影子接线正常，前一轮遗留的「未见产物」疑虑解除。
- `logs/data_quality.json` 仍缺失（与 `health_aggregator` 契约断裂，见质量报告 P1-1）。

---

## 6. 运行稳定性观察

- 无死锁：training 期间多次 10–30 min 静默（特征选择/多模型训练），进程持续占 CPU 80%+，最终正常完成。
- 全链 29 任务零失败、零阻断；未出现上一轮的 FUSE `ESTALE`。
- 结束无残留锁；`workflow_status=completed`；退出码 0。
- 冷启动成本依旧显著：training 9,202 s 占 61.7%；evaluation 1,967 s 占 13.2%。

---

## 7. 留证文件（本目录）

| 文件 | 内容 |
|---|---|
| `00_baseline_files.txt` | 运行副本 HEAD/分支/脏文件统计/起止元信息 |
| `01_cycle_log_desensitized.txt` | 完整运行 stdout 日志（261,195 行，22.1 MB，已脱敏） |
| `02_task_chain_and_timeline.txt` | 29 任务状态、起止时间、错误与计数 |
| `03_health_terminal.json` | 终态健康快照（models/system_health.json 副本） |
| `04_prediction_evidence.txt` | 预测归档 2026348 摘要、三次佐证一致性、报告产物 |
| `05_environment_and_baseline.txt` | Python/venv、数据行数、模型/契约/影子/锁状态 |
| `06_pyspy_stack_samples.txt` | 本轮未用 py-spy 采样（以进程 CPU 与日志进度判活） |
| `07_alerts_active.txt` | `models/alert_state.json` 副本 |
| `08_artifacts_check.txt` | 关键产物存在性与大小 |
| `09_system_log_snapshot.txt` | `logs/system.log` 快照（42,329 行，7.7 MB，已脱敏） |
| `daily_loop_report_2026-12-27.md` | 本报告 |

> 完整 22 MB 日志只保存在共享归档 `/home/trae/pl5-archive/2026-12-27/daily_loop/`；仓库内 `deliverables/archive/2026-12-27/daily_loop/` 保存本报告、结构化留证与关键日志摘录（见 `key_log_extract.txt`）。
