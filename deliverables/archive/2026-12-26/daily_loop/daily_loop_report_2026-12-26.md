# PL5 V10.4 日循环实跑取证报告（2026-12-26 夜间轮）

- 取证对象：云端副本 `/workspace/luohan-code-odomzsw8`，`main = 259c69af86c8f39607149fb75451d460337258ac`（V10.4）
- 运行窗口：2026-12-26 23:20:15 → 2026-12-27 03:35:32（Asia/Shanghai）
- 运行形态：单机单实例、非容器化；本沙箱内以独立 session 后台运行
- 结论一句话：**主链跑完（26/29 任务成功），预测已归档、邮件按预期熔断；健康终态 `degraded`，退出码 1，1 个任务失败（ESTALE）+ 2 个下游被依赖门禁阻断**
- 约束遵守：未改任何源码/配置（`git status` 中 `src/`、`config/`、`main.py`、`monitor/` 零改动）、未 push、未接触 `F:\PL5`、未创建 `.env`、未发送真实邮件

---

## 1. 前置确认（入口 / 版本 / 冷启动核对）

| 项目 | 实测结果 |
|---|---|
| 仓库根目录 | `/workspace/luohan-code-odomzsw8`（`git symbolic-ref` = `refs/heads/trae/agent-6f9d4ec1919d2c28`，非 detached HEAD） |
| HEAD | `259c69af86c8f39607149fb75451d460337258ac`，提交说明 `docs(sync): 更新文档总索引为全量 577 文件` |
| SYSTEM_VERSION | `V10.4`（`src/__init__.py`：`__version__="10.4.0"` → `SYSTEM_VERSION="V10.4"`） |
| 日循环入口 | `python main.py schedule --once` → `cmd_schedule` → `AutoSchedulerV8.run_full_pipeline()`（`main.py:335`、`src/app/auto_scheduler_v8.py:4311`）。`pl5_daily.py schedule --once` 是同一入口的 runpy 隐身包装（等价），本次用 `main.py` 直跑 |
| 运行时 | Python 3.13.5（项目声明 3.10–3.12，CI 固定 3.12；沙箱仅有 3.13.5），venv 置于仓库外 `/home/trae/pl5-run/venv` |
| 依赖 | `requirements.txt` 安装成功，唯一偏差：`uvicorn==0.45.0` 索引不可得，实装 `0.44.0`（仅 Web 侧，日循环不加载）；另补 `pyyaml 6.0.3`（未装时 `effective_config` 启动快照失败） |

**冷启动核对结论：`data/`、`models/` 并非空目录，属"半冷启动"。**

- `data/` 386 个文件、12 MB；`models/` 49 个文件、3.4 MB（均随仓库提交，`git ls-files` 可查）。
- `data/raw/pl5_history.txt` 7793 行，最新期号 **2026319（2026-11-29）**。
- `models/` 内只有 49 个 JSON 状态文件（self_learning / observability / prediction_history 等），**零个已训练模型产物**。
- 三个关键产物初始缺失，全部在冷启动路径上被真实命中：
  - `models/enhanced_predictor_v10.pkl` → 首轮 `[OPERATION_FAILURE] MODEL_LOAD: Model file not found`（23:30:10、23:32:24 各一次），训练后于 02:24 生成（4.99 MB）。
  - `models/feature_versions/latest.json` → `[特征版本] 版本文件不存在`（多次），本轮 02:37 首次生成（`v20261227_023710_894a39ef`）。
  - `logs/data_quality.json` → 全程缺失（见 §5）。

**上游数据源探测（`https://data.17500.cn/pl5_asc.txt`）**

- 带 Chrome UA（`Mozilla/5.0 ... Chrome/120.0.0.0 Safari/537.36`）：HTTP 200，367036 bytes，7820 行，最新 **2026346（2026-12-26）**。
- 空 UA：本沙箱同样 HTTP 200、同样 367036 bytes，**未复现 429**（如实记录）；代码默认就带 Chrome UA（`src/core/data/collector.py:343`），无需额外干预。

---

## 2. 运行过程与"重启一次"的必要说明

### 2.1 两次启动（第 1 次被沙箱回收，不是应用 3 小时上限）

| 轮次 | 启动 | 终止 | 终止原因 | 已完成的活 |
|---|---|---|---|---|
| 第 1 次 | 23:20:15 | ≈23:28（日志止于 23:20:28） | **沙箱在工具调用返回时回收后台子进程**（`nohup &` 未脱离进程组，非应用自身 3h 上限、非锁冲突） | `data_fetch` 成功（12.07 s，7821 条），`process_monitor` 起始 |
| 第 2 次 | 23:29:33 | 03:35:32 | 自然结束 | 全链 29 任务 |

### 2.2 幂等重启是否安全（实测）

- 第 1 次退出后遗留 `logs/.scheduler_run_lock`（内容 `{"pid": 1581, ...}`）。
- 重启时 `_acquire_run_lock()` 走"JSON pid 判活 → 进程已死 → 陈旧锁抢占"分支，**自动接管**，未出现 `已有调度实例运行中` 中止；`.scheduler_run_lock.oslock` 未残留。
- 本轮结束（03:35:32）后锁文件已释放：`logs/.scheduler_run_lock` 与 `.scheduler_run_lock.oslock` 均不存在。
- 第 2 次的 `data_fetch` 被编排器判为 `SKIPPED:completed_by_other_executor`（第 1 次已完成、期号未变）：**未重复抓取落盘**；该状态在收口统计中计入 `success_count`，故 26 = 25 个真执行成功 + 1 个跳过。
- 第 2 次为避免被再次回收，改用 `setsid nohup` 独立 session 运行（sid=1712），存活到自然结束。

### 2.3 长静默期是否死锁（用 py-spy 证伪）

`training`（9062 s）与 `first_prediction_verification`（868 s）过程中出现多次 20–45 min 无日志的静默段。采样栈显示均在计算中：

- 02:40 采样：`lightgbm train (engine.py:322) ← fit (sklearn.py:1049)`，同期日志 `[HPO] 迭代 8/10`。
- 00:35 / 03:26 采样：`validate_feature_combination → find_best_feature_combination`（特征组合搜索）、`strategy_evaluator._fit_heldout_predictor → mamba_predictor.fit:1592`（Mamba 前向/层归一化）。
- 进程 utime 两次 30 s 采样增长约 3000 ticks（≈满核 30 s CPU），确认非死锁、非 IO 挂起。

---

## 3. 汇总：退出码、任务成败、耗时

### 3.1 退出码与周期口径

- **退出码 = 1**（`main.main()` 返回 1 → `单次流程执行失败`；落盘于 `/home/trae/pl5-run/exit_code.txt`）。
- 周期耗时 **14758.42 s（4 h 05 min 58 s）**，`finalize_cycle: status=failed completed=26/29`。
- 应用自带预算 7200 s（2 h），本轮 **超预算 2.05 倍**，触发 `周期总耗时 14758s 超预算 7200s` 告警。

### 3.2 任务成败统计（29 个主链任务）

| 类别 | 数量 | 明细 |
|---|---|---|
| 成功 | **26** | 含 `data_fetch`（第 2 次以 `SKIPPED:completed_by_other_executor` 计入成功） |
| 失败 | **1** | `horizon_drift_sweep`（`[Errno 116] Stale file handle`，重试 1 次后仍失败） |
| 阻塞 | **2** | `oc_decision_sweep`（上游 horizon_drift_sweep）、`direction_admission_shadow`（上游 oc_decision_sweep）——`[DEP-GATE]` 阻断，未执行 |
| 超时 | **0** | 无任务级超时 |

### 3.3 各任务耗时（`OPERATION_SUCCESS] TASK_SCHEDULE` 实测）

| 任务 | 耗时 | 任务 | 耗时 |
|---|---|---|---|
| data_fetch | 12.07 s（第 1 次） | deep_strategy_optimization | 873.59 s（14 m 34 s） |
| process_monitor | 6.32 s | prediction_preview | 44.66 s |
| reconcile_archive | 9.62 s | final_prediction | 12.01 s |
| continuous_review | 19.56 s | final_prediction_verification | 11.66 s |
| **evaluation** | **1922.79 s（32 m 03 s）** | pre_sale_prediction | 11.64 s |
| optimization | 251.56 s（4 m 12 s） | send_report | 12.48 s（其中 EMAIL_SEND 4.34 s） |
| **training** | **9062.21 s（2 h 31 m 02 s）** | research_sweep | 2.05 s |
| self_evolve | 30.95 s | signal_gate_sweep | 1.27 s |
| incremental_training | 10.12 s | horizon_drift_sweep | 0.076 s（失败） |
| first/second/third_prediction_verification | 868 / 775 / 808 s | learning_artifact / lockbox / contract / supervisor / auto_action / OC | 16.73 / 5.6 / 0.3 / 0.4 / 0.3 / 0.5 s |

### 3.4 `training` 为什么是 2.5 小时（冷启动根因）

- 无特征契约锁（`models/feature_versions/CONTRACT_LOCK.json` 缺失）→ `find_best_feature_combination` 跑满 8 个组合（4 特征组 × rfe top50/100），每组合约 840 s：
  - `baseline_rfe_50/100`、`info_chaos_rfe_50/100`、`vol_causality_rfe_50/100`、`cross_rfe_50/100`
  - 准确率：`vol_causality_rfe_100 = 0.8400`（最佳）、`cross_* = 0.8100`…
  - 择优：**`vol_causality_rfe_100`，129 个特征**（确定性择优：准确率降序 + 特征数升序）
- 其后主训练 + HPO 10 轮（LightGBM）+ 五位置 Mamba/Stacking/Copula/BSTS/HMM 全量冷训练 → 02:37 完成，产出 `enhanced_predictor_v10.pkl`。

---

## 4. 数据采集、训练/评估、预测与归档

### 4.1 数据采集

- 采集结果：**7821 条**（`record_count=7821`，`source=lecai`，`errors_count=0`，`fallback_used=False`）。
- 最新期号：**2026346**（2026-12-26），`last_completed_period` 同步更新为 2026346。
- 增量：本地 7793 行（至 2026319）→ 7820 行（至 2026346），**新增 27 期**；`[R1] 交叉校验通过: match=7794 primary_only(新期)=27 secondary_only=0`。
- 落盘：`data/raw/pl5_history.txt`（7820 行）、`data/processed/pl5_processed.csv`（7822 行＝表头+7821）、`data/raw/backups/pl5_backup.csv`、`models/data_version.json`（`20261226.232027`）。

### 4.2 训练与评估耗时

| 阶段 | 耗时 | 关键产出 |
|---|---|---|
| evaluation | 1922.79 s | 冷训练各基模型 + `data/quality/cross_validation_report.json` 刷新 |
| optimization | 251.56 s | `models/best_hyperparams.json`、`models/strategy_evaluation_history.json` |
| training | 9062.21 s | 特征搜索 8 组合 + HPO 10 轮 + 五位置模型 → `models/enhanced_predictor_v10.pkl`（4.99 MB，02:24）+ 特征契约 `v20261227_023710_894a39ef`（90 特征，02:37） |
| self_evolve / incremental_training | 30.95 s / 10.12 s | 自学习状态与增量更新（冷启动无增量基线，快速返回） |
| 三次预测验证 | 868 / 775 / 808 s | `first/second/third_prediction_verification.json`，三次一致性 1.0 |
| deep_strategy_optimization | 873.59 s | `deep_strategy_optimization.json` |

### 4.3 预测与归档（本轮唯一新增期号 2026347）

- `logs/final_prediction.json`（70 KB，03:34:28）：`latest_period=2026346` → `next_period=2026347`；`verification_consistency.overall=1.0`（3 次验证全一致）；`selected_strategy=None`（策略门未选出，`strategy_driven=false`）。
- `data/archive/prediction_archive.json`：**246 期**（2026070 → 2026347），本轮新增 `2026347`，`source=precomputed_reuse`。

| 位置 | Top-3 | 对应概率 |
|---|---|---|
| 万位 wan | **5, 2, 8** | 0.1027 / 0.1025 / 0.1025 |
| 千位 qian | **7, 8, 4** | 0.1029 / 0.1026 / 0.1023 |
| 百位 bai | **2, 4, 3** | 0.1028 / 0.1021 / 0.1020 |
| 十位 shi | **4, 2, 7** | 0.1022 / 0.1019 / 0.1013 |
| 个位 ge | **3, 4, 1** | 0.1026 / 0.1018 / 0.1012 |

- 其余归档文件：`data/archive/reports/prediction_2026347.html`（4370 B）、`data/archive/reports/email_2026347.html`（32450 B）、`results/prediction_2026347_report.txt`（12458 B）、`results/prediction_2026347_report.html`（32450 B，邮件熔断后的本地兜底）。
- 熵值观察：`[R4] 平均归一化熵=0.9913`（均匀基线 1.0，n=60）→ 分布接近均匀，符合"排列五无可用结构性信号"的既有结论；校准评估 `n=60 覆盖=0.7733 ECE=0.041 halt=False`，未触发校准熔断。

### 4.4 邮件：按预期熔断，未发送真实邮件

```
03:34:58 WARNING main  未找到任何邮件凭据来源(环境变量/config/*.json)。
        候选路径: config/email_config.prod.json, config/email_config.json, email_config.json
03:34:58 ERROR   main  [F-06] 邮件凭据无效(占位符或空缺)，已阻断发送。
03:34:58 INFO    main  [F-06] 邮件凭据来源: env (env覆盖优先)
03:34:58 WARNING main  [熔断] send_email=False，已阻断邮件发送（预测仍归档，不做基于退化模型的动作）
```

- `EMAIL_SEND` 操作耗时 4339.23 ms，任务级记为 SUCCESS（合规不发送不算失败，`src/app/tasks/reporting.py:369/397`），但**未建立任何 SMTP 连接、未外发**。
- 报告转存本地：`results/prediction_2026347_report.txt|html`。

---

## 5. 健康终态与缺失产物

### 5.1 健康终态（`models/system_health.json`，2026-12-27T03:35:31）

```json
overall: "degraded"
critical_reasons: []
degraded_reasons: ["alerts_unhealthy", "data_quality_unhealthy",
                   "pending_tasks=['horizon_drift_sweep','oc_decision_sweep','direction_admission_shadow']"]
slo: {availability: 50.0, data_freshness: 30.0, model_quality: 100.0, governance: 70.0,
      composite: 60.5, min_dimension: 30.0, status: "critical"}
```

- 无 critical 原因；`model_quality=100`（模型产物齐全）、`governance=70`。
- `availability=50`：本轮失败+阻塞任务拉低；`data_freshness=30`：`data_freshness` 取 `workflow_state.updated_at` 与数据质量产物综合，`data_quality` 缺失拉低。

### 5.2 缺失产物与原因

| 产物 | 状态 | 原因（已核实） |
|---|---|---|
| `logs/data_quality.json` | **缺失** | 由独立运维脚本 `scripts/data_quality_gate.py` 产出，**不在 `main.py schedule --once` 主链内**；`health_aggregator` 读不到即判 `data_quality_unhealthy`。属入口口径差异，非本轮缺陷 |
| `models/feature_versions/latest.json` | **本轮已生成** | 02:37 由 `feature_version_manager` 首次写入，软链 → `v20261227_023710_894a39ef.json`（2607 B，90 特征）；报告期已加载成功 |
| `logs/horizon_drift_ledger.jsonl` | **缺失** | `horizon_drift_sweep` 因 ESTALE 失败，未落盘（`models/horizon_drift_state.json` 仍是仓库旧文件，mtime 23:13） |
| `logs/.scheduler_run_lock` | 已释放 | 周期结束时正常释放，无残留锁 |

### 5.3 活动告警（本轮新增 2 条 + 3 条历史未销）

本轮新增：

1. `WARNING auto_scheduler_v8` — `周期总耗时 14758s 超预算 7200s；最慢任务: training 9062.3s / evaluation 1922.8s / deep_strategy_optimization 873.6s`（03:35:32）
2. `ERROR scheduler` — `任务因上游失败被阻断: oc_decision_sweep, direction_admission_shadow`（03:35:32）

`status=open` 合计 6 条，其余 4 条为历史遗留（非本轮产生）：3 条 `周期总耗时 ... 超预算 7200s`（8673 s / 8156 s / 7779 s）+ 1 条 `system_health=degraded: alerts_unhealthy` 自指告警。

### 5.4 唯一的任务失败：`horizon_drift_sweep` 的 ESTALE

```
03:35:08 INFO  【任务17】多视界分布漂移扫描 (horizon_drift_sweep)
03:35:08 ERROR 分布漂移扫描异常(非阻断): [Errno 116] Stale file handle
03:35:08 WARN  [O-77][TASK-RETURN-FALSE] task=horizon_drift_sweep 返回 False 但被判定为成功（纯观测留痕）
03:35:08 ERROR [DEP-GATE] 任务 oc_decision_sweep 被阻断：上游未成功 ['horizon_drift_sweep']
03:35:08 ERROR [DEP-GATE] 任务 direction_admission_shadow 被阻断：上游未成功 ['oc_decision_sweep']
```

- `Errno 116 / ESTALE` 是 FUSE 挂载句柄失效，属**环境层**问题，不是业务逻辑异常；同一窗口内另一并行 Team 任务正在改写本沙箱的共享存储（见 §6 事故 1），高度吻合。
- 该任务自身设计为"非阻断"（`task_horizon_drift_sweep` 只 `logger.exception` + 返回 False），但下游 `oc_decision_sweep` 走 `[DEP-GATE]` 硬门禁，进而连带阻断 `direction_admission_shadow`；这是本轮 `status=failed` 与退出码 1 的**唯一**直接原因。
- **堆栈缺失原因**：`logger.exception` 的 traceback 走 stderr，而 stderr 被重定向到被并行任务删除的日志文件（§6 事故 1），故应用侧仅留错误消息、无 traceback。可复核的证据是 `models/horizon_drift_state.json` 未被更新（仍是 23:13 的旧版本）。

---

## 6. 环境事故与如实披露

1. **共享盘被并行任务清理（证据保全已做）**：23:32 另一 Team 任务把 `/home/trae/pl5-archive/2026-12-26/` 重组为 `engineering/`、`research/` 并删除本轮的 `daily_loop/` 子目录，导致进程 stdout/stderr 落到了已 unlink 的 inode（`/proc/<pid>/fd/1` 已失效、write-only 不可回读）。**结构化日志未丢**：应用自身的 `logs/system.log`（7.6 MB、41839 行）完整记录整个周期，本报告的取证文件均基于它重建；后续将证据副本放于 `/home/trae/pl5-run/loop-evidence/` 再归档。
2. **Python 3.13 与声明范围不符**：项目声明 3.10–3.12（CI 3.12），本沙箱只有 3.13.5。所有依赖均有 3.13 wheel，主链跑通，但**不等于 CI 口径验证**。
3. **`uvicorn` 版本降级**：`requirements.txt` 钉 `0.45.0`，当前索引最高 `0.44.0`，实装 0.44.0；该包仅 FastAPI Web 侧使用，本次日循环未导入。
4. **`pyyaml` 缺失**：首次导入即报 `ModuleNotFoundError: yaml`（`effective_config` 启动快照失败，非阻断），补装 6.0.3 后正常；说明 `requirements.txt` 未声明该运行时依赖（`requirements-lock.txt` 内有）。
5. **`learning_artifact_sweep` 的 SSL 离线表征训练 exit=3**（非阻断）：`statsmodels.stats.multitest.multipletests（缺失项=method='fdr_bh' 校正器）`；脚本主动拒绝静默降级。
6. **状态陈旧告警**：`[短窗突变] state 已陈旧(651.9h > 36.0h, generated_at=2026-11-29T23:27:09)`（冷启动距今 27 天）；`[台账连续性][断号成型]` 第 2026346 期无预测记录（该周期在 final_prediction 之前中断，后续不回补）——两者均为冷启动的预期后果。

---

## 7. 归档清单

归档根目录：`/home/trae/pl5-archive/2026-12-26/daily_loop/`

| 文件 | 内容 |
|---|---|
| `daily_loop_report_2026-12-26.md` | 本报告 |
| `01_cycle_log_desensitized.txt` | 全周期脱敏日志（41839 行 / 7.6 MB，来源 `logs/system.log`；已屏蔽 email 形态串，密码/APIKey/Secret 关键词命中 0） |
| `02_task_chain_and_timeline.txt` | 任务级 SUCCESS/DEP-GATE/失败/finalize_cycle 事件与耗时 |
| `03_health_terminal.json` | `models/system_health.json` 终态快照 |
| `04_prediction_evidence.txt` | 2026347 预测归档取证（246 期、Top-3、一致性、产物大小/mtime） |
| `05_environment_and_baseline.txt` | 仓库/版本/运行时/冷启动基线/上游探测 |
| `06_pyspy_stack_samples.txt` | 长静默期 py-spy 栈样本（证明非死锁） |
| `07_alerts_active.txt` | 活动告警快照（6 条，标注本轮新增 vs 历史） |
| `08_artifacts_check.txt` | 关键产物存在性核对（含 data_quality/latest.json/ledger 结论） |
| `00_baseline_files.txt` | 运行前 `data/`+`models/` 基线：435 个文件（data 386 / models 49）。原始逐文件清单随被删目录丢失，此处按 `git HEAD=259c69af` 树重建，并附运行前实测计数与关键文件 md5 |
| `09_system_log_snapshot_0025.txt` | 运行中途快照（23:38 抓取，1.8 MB），用于交叉验证日志未丢 |

工作副本（可复用、未归档）：`/home/trae/pl5-run/`（venv、run_daily.sh、loop-evidence）。

---

## 8. 复核建议（不改代码，仅结论）

1. `horizon_drift_sweep` 的 `[DEP-GATE]` 硬门禁与自身"非阻断"语义冲突：单点环境抖动即可让整轮 `status=failed`、退出码 1，并连带阻断 2 个纯观测任务。建议由架构师评估把该任务（及其下游影子任务）改为"失败不参与门禁"。
2. 冷启动缺 `CONTRACT_LOCK` 时动态特征搜索固定 8 组 ×≈840 s ≈ 112 min，占本轮 4 h 里的近半；是否在冷启动路径上限制组合数或加时间上限，值得评估。
3. `logs/data_quality.json` 的产出不在日循环主链，导致每轮 `data_quality_unhealthy` 常驻；建议明确由调度器串接 `scripts/data_quality_gate.py`，或由健康聚合器区分"未接入"与"数据质量差"。
4. 邮件凭据缺失时的 `EMAIL_SEND` 记为 SUCCESS（含 `send_result` 全量预测体），若下游以该状态统计"发送成功率"会失真；建议增加显式 `email_skipped` 标记。
