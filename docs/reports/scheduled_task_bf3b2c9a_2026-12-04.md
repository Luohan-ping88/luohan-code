# 定时任务 bf3b2c9a 执行报告（2026-12-04）

> 任务名称：PL5 项目运行与代码质量改进建议（云端副本自主迭代）
> 任务 ID：`bf3b2c9a`
> 计划：每天 00:00（Asia/Shanghai）
> 工作副本：`F:\cloud\luohan-code`（GitHub `Luohan-ping88/luohan-code`，`main`）
> 本地 `F:\PL5` 状态：只读、未启动、未修改（本轮未执行任何本地项目命令）
> 报告口径：时间取自本机命令输出时间戳；提交/改动取自 `git log`/`git show`；业务数据取自仓库运行态文件。无数据处标注"未采集/无记录"，不做估算。

## 一、结论摘要

- 本轮执行 **成功**，全程约 6 分钟（00:01:19 起，报告生成 00:06:47）。
- 主产出：修复 **P2-12 不确定性三分量归档留痕断点**（`uncertainty_detail` 实测 1225 个位置槽 0 条落盘 → 生产已计算、归档全丢弃），使该长期跟踪项从"永远达不成样本门槛"变为"自本周期起自动积累"。
- 证据：用归档既有 `fused_probs + model_top_k` 纯函数重算，当前可评估 **480** 位置样本（门槛 2500，未达）；三分量与 top8 命中相关性 |r| ≤ 0.0505（1.11SE，置换 p=0.276），**全部不显著**，维持"仅观察、不接门控"。
- 结构性问题（本轮记录、下轮治理）：`save_prediction` 硬编码字段白名单已**两次**静默丢弃上游附加元数据（`conformal_*` 第十六轮、`uncertainty_detail` 本轮）。
- 代码提交 `c68fefd`（3 文件，+161/−2）；报告单独提交后一并推送 `main`。
- 日循环对照：`PL5_Cloud_DailyCycle` 当日（2026-12-04）截至报告生成时刻**尚未启动**（无 00:00 之后记录）；上一轮 2026-12-03 00:10→04:25 已完成 29/29。

## 二、执行概览

| 项 | 值 | 证据来源 |
|---|---|---|
| 触发时间 | 2026-12-04 00:01:19（本轮首条取证命令输出时间戳） | 命令输出 `now_local` |
| 完成时间 | 2026-12-04 00:06:47（报告生成时刻） | 命令输出时间戳 |
| 总耗时 | 约 5 分 28 秒 | 上述两者之差 |
| 执行状态 | **成功** | 本报告 |
| 工作分支 / 起点 | `main` @ `85a7e70`（第十六轮） | `git log` |
| 推送结果 | 见第七节（报告提交后推送） | `git rev-list --left-right --count` |

## 三、实际执行步骤与关键命令（按顺序）

1. **核对仓库状态与交付物目录**
   - `git log --oneline -6`、`git status --short`、`git check-ignore -v docs/reports/`（退出码 1 = 未被忽略）
   - 结果：起点 `85a7e70`，仅 4 个未跟踪运行态产物（`deliverables/supervisory/supervisor_2026120{1,2,3}.md`、`models/pl5_morphology_features_oos_state.json`），按铁律不入库。
2. **读取上一份报告格式**：`docs/reports/scheduled_task_bf3b2c9a_20261130-20261202.md`（章节与口径对齐）。
3. **读取日循环证据**：`logs/cloud_daily_cycle_history.jsonl`、`logs/scheduler_v8_status.json`、`logs/cycle_timing.json`（详见第八节）。
4. **盘点队列项 14（P2-12）前提**：`grep uncertainty_decomposition` → 生产链路 `src/app/tasks/prediction.py` 已逐位置附加 `uncertainty_detail`；配置 `prediction_enhancements.uncertainty_decomposition.enabled=true`。
5. **核对归档字段可用性**（只读脚本 `python -c`）：245 期 1225 槽，`uncertainty_detail` **0/1225**、`conformal_set` 0/1225、`fused_probs` 550/1225、`model_top_k` 480/1225。
6. **定位断点**：`save_prediction()`（`scripts/prediction_archive.py`）硬编码字段白名单未包含 `uncertainty_detail`。
7. **落地修复**：新增 `UNCERTAINTY_DETAIL_KEYS` 白名单并透传 `uncertainty_detail`（缺失/畸形写 `None`，不改 `top_k`/`probabilities`/`uncertainty`）。
8. **新增单测**：`tests/unit/test_uncertainty_detail_archive.py`（3 项）。
9. **取证（只读回放）**：`F:\cloud\_sync\p2_12_uncertainty_evidence.py` —— 从归档 `fused_probs + model_top_k` 用 `from_record` 重算三分量，计算与 top8 命中的相关性、置换检验（5000 次）、四分位命中差；**不修改任何文件**。
10. **验证**：`pytest`（定向 + golden/跨期 + e2e）、`ruff check --fix`、`python scripts/lint/big_file_gate.py --check`。
11. **文档**：分析文档新增 7.19 节；队列项 14 更新；新增 P0-5/P1-4 两项建议。
12. **提交/推送**：`git add` 意图文件 → `git commit -F` → DNS 旁路 `push origin main`。

## 四、测试明细

| 测试集 | 结果 | 说明 |
|---|---|---|
| `tests/unit/test_uncertainty_detail_archive.py`（新增 3） | passed | 白名单透传 / 缺失 None / 畸形 fail-safe |
| `tests/unit/test_conformal_archive_passthrough.py`（2） | passed | 上轮保形透传回归 |
| `tests/unit/test_uncertainty_decomposition.py`（34） | passed | 三分量定义与边界 |
| `tests/unit/test_prediction_archive_timestamp.py`（9） | passed | 归档时间语义回归 |
| **以上合计** | **48 passed / 0 failed / 0 skipped**（5.33s） | 命令：`python -m pytest <4 files> -q` |
| `tests/golden/test_fusion_determinism.py` + `tests/test_cross_period_state.py` | **16 passed / 0 failed / 0 skipped**（1.94s） | 融合确定性与跨期状态 |
| `tests/e2e/test_full_pipeline.py` | **7 passed / 0 failed / 0 skipped**（120.09s） | 端到端主链 |
| `ruff check --fix`（改动文件） | All checks passed | `scripts/prediction_archive.py`、新测试 |
| `big_file_gate --check` | PASS（no growth, no new giants） | 改动文件均不在 6 个监控清单 |

**合计：71 passed / 0 failed / 0 skipped。**

**覆盖率：未执行/未采集。** 原因：本轮为定向回归 + 归档透传小改动，未触发全量 CI 与覆盖率采集；最近一次测量仍是 2026-12-01 在 `022b743` 上的 3570 passed / 22 skipped / **45.15%**（棘轮基线，目标 80%），本轮未重测，不虚填新数值。

## 五、提交清单与改动摘要

| 提交 | 时间（CST） | 改动规模 | 内容 |
|---|---|---:|---|
| `c68fefd` | 2026-12-04 00:06:35 | 3 文件；+161 / −2 | `scripts/prediction_archive.py`：新增 `UNCERTAINTY_DETAIL_KEYS` 白名单 + `save_prediction` 透传 `uncertainty_detail`（29 行）；新增 `tests/unit/test_uncertainty_detail_archive.py`（88 行，3 项）；分析文档 7.19 节 + 队列项 14 更新 + P0-5/P1-4（46 行） |
| （本报告） | 报告提交时刻 | 1 文件 | 新增 `docs/reports/scheduled_task_bf3b2c9a_2026-12-04.md` |

**改动摘要**：纯附加字段透传，预测路径零改动；归档 schema 新增 `uncertainty_detail`（8 个白名单键），旧消费方 `.get` 语义兼容 `None`；可一键回滚（`git revert c68fefd`）。

## 六、关键指标前后对比

| 指标 | 修复前 | 修复后 | 口径/证据 |
|---|---:|---:|---|
| `uncertainty_detail` 归档留痕 | **0 / 1225** 位置槽 | 自下一期预测起 100%（历史不可回填） | 归档字段计数；epistemic 需逐模型 top1，历史无法重建 |
| 可评估三分量位置样本 | 480 | 480（未来自动增长） | `fused_probs ∩ model_top_k ∩ actual` |
| 2500 样本门槛 | 未达 | 未达（480/2500 = 19.2%） | 队列项 14 口径 |
| corr(aleatoric, top8_hit) | -0.0174（0.38SE，p=0.696） | 不变（数值未改） | n=480，置换 5000 次 |
| corr(boundary_risk, top8_hit) | -0.0298（0.65SE，p=0.527） | 不变 | 同上 |
| corr(epistemic, top8_hit) | -0.0505（1.11SE，p=0.276） | 不变 | 同上 |
| corr(combined, top8_hit) | -0.0275（0.60SE，p=0.534） | 不变 | 同上 |
| top8 全局命中率 | 0.7667（n=480，SE≈1.83pp） | 不变 | 随机基线 0.80，-1.8σ，噪声内 |
| 预测输出（top_k / 概率 / uncertainty） | — | **零变化** | 本轮不改预测数值 |

## 七、问题、失败原因与遗留项

**本轮发现的问题**

| 分类 | 问题 | 状态 |
|---|---|---|
| 代码 | 归档字段白名单静默丢弃 `uncertainty_detail`，P2-12 无法积累样本 | **已修复**（`c68fefd`） |
| 代码（结构性） | 同一模式已发生 2 次（`conformal_*` 第十六轮、`uncertainty_detail` 本轮），白名单靠人工记得加 | 记录，转下轮 P0-5 |
| 数据缺失 | 245 期归档字段覆盖不均：`fused_probs` 110 期、`model_top_k` 96 期、`cal_top8_*` 0 期 | 历史不可回填（`cal_top8_*` 待重拟合校准矩阵，P2-2 已记录） |
| 性能 | 日循环 `training` 10178.1s 占总 15346.8s 的 66.3%，`incremental_training` 仅 6.2s | 记录，转下轮 P1-4（先取证后改） |

**失败原因分类**：本轮无失败。不存在环境/权限/超时失败；数据缺失项为历史产物限制，非本轮引入。

**代码质量与结构改进建议（架构 / 性能 / 可维护性）**

1. **可维护性（P0-5，优先）**：把归档"附加元数据"集中为 `ATTACHED_METADATA_KEYS` 登记表，并加契约测试——比对预测器输出键与登记表并集，出现未登记的新附加字段即失败。可根治"上游加了字段、归档静默丢弃"这一类重复缺陷（已浪费两轮）。
2. **性能（P1-4）**：训练占总时长 66.3%、增量训练仅 6.2s（差 1642×），提示每日可能全量重训。建议先只读取证（哪些子模型可期级增量、降频/增量后 top-k 与 NLL 等价性），证明差异在噪声内再改调度，保留开关与一键回滚；**禁止**未取证直接改训练频率。
3. **数据治理**：任何依赖归档的长期跟踪项，开工前先报告字段可用样本量（本轮教训：门槛 2500 vs 实际留痕 0）。
4. **边界清晰（已遵守）**：`data/`、`models/`、`logs/`、`deliverables/` 运行态产物一律不入库，本轮提交前执行了 `git restore --worktree -- data models logs`。

**遗留项**

- P2-12：待 n≥2500（约新增 500 期）按同口径复算；在此之前禁止接入门控或调 rank。
- P0-5 归档附加元数据登记表 + 契约测试（下轮候选）。
- P1-4 日循环训练耗时治理（下轮候选，先证据）。
- 队列项 17（P2-10 低频观察）：数据自 2026-12-03 08:31 起未更新（`pl5_history.txt` 7794 行未变），本轮无新数据，未重跑。

## 八、与云端日循环任务 PL5_Cloud_DailyCycle 的当日对照

**证据文件（全部实际读取）**

| 文件 | 关键内容 |
|---|---|
| `logs/cloud_daily_cycle_history.jsonl` | 共 4 条记录（2 个完整周期）：12-02 08:39:11→13:00:38（15687.1s，exit 0，29/29）；12-03 00:10:02→04:25:50（15348.1s，exit 0，29/29）。**无 2026-12-04 记录** |
| `logs/scheduler_v8_status.json` | `last_run=2026-12-03T00:10:04`，`last_successful_run=2026-12-03T04:25:49`，`last_run_success=true`，`last_run_success_count=29/29`，`last_failed_tasks=[]`，`last_timeout_tasks=[]`，`current_task=可观测中心` |
| `logs/cycle_timing.json` | `cycle=2026-12-03`，`total_sec=15346.8`；`training=10178.1`、`evaluation=1113.0`、三次预测验证 997.7/873.1/885.7、`deep_strategy_optimization=941.8`、`incremental_training=6.2`、`observability_center_sweep=1.0` |
| `data/archive/prediction_archive.json` | 245 条记录（全部 `reconciled=true`），期号 2026070–2026319；最新归档期 2026319（`predicted_at=2026-11-29T01:24:20`） |
| 当日邮件/报告产物 | `data/archive/reports/` 最新为 `email_2026323.html`、`prediction_2026323.html`（2026-12-03 04:24:59）；**无 2026-12-04 产物**；`deliverables/` 下无 2026-12-04 新文件 |

**判定（2026-12-04）**

| 问题 | 结论 | 依据 |
|---|---|---|
| 当日日循环是否启动 | **尚未启动**（截至报告生成 00:06:47） | history 无 2026-12-04 的 `event=start`；上轮启动时刻为 00:10:02，判定为未到启动点而非异常 |
| 是否完成 | 未完成（未启动） | 同上 |
| 训练/推理/预测/报告是否形成 | 当日均**未形成**；上一轮（12-03）全链完成：训练 `training` 10178.1s、`final_prediction` 12.4s、`send_report` 20.0s，外部产物 `email_2026323.html` | `cycle_timing.json` + `data/archive/reports/` |
| 当前阶段 | 等待调度启动（预计 00:10 左右）；启动后首任务 `data_fetch` | `scheduler_v8_status.json` 任务链首项 + 上轮时间 |
| 待对账期 | 2026320–2026323 已出预测/邮件但未对账（归档仅到 2026319 且 `reconciled=true`） | 归档最新期 vs 邮件产物期号 |

## 九、证据来源索引

- 时间：本轮各 `Shell` 命令输出中的 `now_local` / 时间戳行（00:01:19、00:06:47）。
- 测试：`python -m pytest ... -q` 汇总行（48 / 16 / 7 passed）。
- 提交：`git log -1 --format="%H|%h|%ad|%s"`、`git show --stat`（`c68fefd`，2026-12-04 00:06:35，3 files，+161/−2）。
- 归档与日循环：`data/archive/prediction_archive.json`、`logs/cloud_daily_cycle_history.jsonl`、`logs/scheduler_v8_status.json`、`logs/cycle_timing.json`、`data/archive/reports/` 文件列表。
- 三分量取证：`F:\cloud\_sync\p2_12_uncertainty_evidence.py` 输出（n=480；corr 与 perm_p 表）。

---

**诚实声明**：本轮修复的是长期跟踪项的**数据留痕断点**，未改模型、未改概率、未改推荐号码；三分量在当前 480 样本下全部不显著，禁止据此调整 rank 或对外宣称预测优势。PL5 近 IID，可预测信号上限约 +0.4~0.8pp top1。

---

## 十、第十八轮追加（2026-12-04，同日第二次迭代）

### 10.1 关于"同一天两份报告"的澄清

本文件（第十七轮，00:07 生成）与监控快照（02:23）看似矛盾，实则描述**两个独立定时任务在不同时刻**的状态，时间线完全自洽：

| 来源 | 时刻 | 对象 | 断言 | 核实 |
|---|---|---|---|---|
| 本报告第十七轮 | 00:07 | **迭代任务 `bf3b2c9a`** | "定时任务执行完成" + "日循环尚未启动" | ✅ 日循环 `start` 记录为 00:10:02，00:07 确未到点 |
| 监控快照 | 02:23 | **生产日循环 `PL5_Cloud_DailyCycle`** | 00:10 启动、training 中、未 finish | ✅ 训练途中间态 |
| 本轮核实 | 04:07 后 | 同上 | 已完成 | ✅ `finish` 04:07:06，29/29，exit 0 |

根因：报告标题"定时任务执行完成"未点名任务，易与生产日循环混淆。**改进**：后续迭代报告标题显式标注 `bf3b2c9a`（迭代任务），与生产日循环区分。

### 10.2 本轮修复：P2-12 留痕断点上游根治（队列项 14）

**发现**：第十七轮修了 `save_prediction` 白名单丢弃后，12-04 日循环跑完归档仍 **`uncertainty_detail` 1230 槽 0 条非空**，而同批 `conformal_*` 已 5 条非空——证明透传层正常，断点在**更上游**。

**根因**：`run_final_prediction`（`src/app/tasks/prediction.py`，活路径）把 `uncertainty_detail` 附加放在**经验回放块内（写 `final_prediction.json` 之后）**，导致该键只进快照、不进归档/邮件。实测 `final_prediction.json`（期 2026324）wan 位有 `conformal_set` 但无 `uncertainty_detail`。配置 `enabled=true`，非开关关闭。

**落地**：抽 `attach_uncertainty_detail(enh_cfg, prediction)`，在写 `final_prediction.json` **之前**调用；移除下游冗余块。**纯元数据，不改 top_k/probabilities/uncertainty/weights**。新增 5 项契约单测。

**取证（只读）**：
- 归档字段覆盖（修复前快照，246 期）：`conformal_*` 非空 5 / `uncertainty_detail` 非空 **0**。
- `summary_from_record` 探测：真实形状输入返回完整 8 键 dict，且 top_k/prob/uncertainty 附加前后字节一致；`enabled=false`→None。
- 自 2026-12-05 循环起 `uncertainty_detail` 开始真实积累；待 n≥2500 复算，在此之前**不接门控、不调 rank**。

### 10.3 日循环对照（PL5_Cloud_DailyCycle，更新）

- 12-04 循环：`start` 00:10:02 → `finish` 04:07:06，29/29，exit 0，duration 14224.5s。
- 归档从 245 期 → **246 期**（新增 2026320–2026324，2026324 待对账，正常）。
- `data/raw/pl5_history.txt`：7798 行（+4），最新期 2026323。
- `conformal_set` 留痕 5 条（2026320–2026324）= P2-11 透传修复生效的直接证据；`uncertainty_detail` 仍 0 = 本轮修复对象（12-05 起增长）。

### 10.4 测试与提交

- 新增 5 项单测全过；相邻归档透传（uncertainty_detail 3 + conformal 2）全过；golden/跨期/e2e **23 passed**；全量 unit **3294 passed / 10 failed / 17 skipped**——10 失败均为预存无关项（feature_config / gate_api 扇入31 / o37 / o67 无 git / omission_pool），**0 新增失败**。
- `ruff` All checks passed；`big_file_gate` PASS（监控 6 文件无增长）。
- 覆盖率未采集（定向轮次）；基线仍 45.15% @ `022b743`。
- 提交：`<待推送>`（`src/app/tasks/prediction.py` + 新增单测 + 分析文档 7.20 + 本报告追加）。

### 10.5 诚实声明

本轮修复的是**留痕断链（可观测性/正确性）**，未改模型、未改概率、未改推荐号码；三分量在 480 样本下全不显著，禁止据此调 rank 或宣称预测优势。PL5 近 IID，信号上限仍 ~+0.4–0.8pp top1。

---

## 十一、第十九轮追加（2026-12-04，队列项 18 / P0-5）

### 11.1 目标与问题

`save_prediction` 用硬编码白名单重建每位置记录，上游新增附加字段未登记即被**静默丢弃**（已两次：`conformal_*` 第十六轮、`uncertainty_detail` 第十七/十八轮）。本轮建立登记表 + 契约测试，从结构上杜绝第三次。

### 11.2 落地

- `prediction_archive.py` 新增三张登记表：
  - `ARCHIVED_VALUE_KEYS`（6 个预测数值键）；
  - `ATTACHED_METADATA_REGISTRY`（4 个附加元数据键，每条带 source/purpose）；
  - `UNARCHIVED_DIAGNOSTIC_KEYS`（17 个诊断键，每条带不归档原因）。
- `ARCHIVED_PER_POSITION_KEYS` = 值键 + 附加元数据（10 键），作为归档 schema 唯一契约。
- `classify_producer_keys` 四分类（values/metadata/diagnostic/unknown）。
- `save_prediction` 写入前调用 `_warn_unregistered_keys`：检出未登记键 → WARNING 留痕（只告警不写盘）。
- 新增 `tests/unit/test_archive_metadata_registry.py` 7 项契约单测。

### 11.3 探测数据（生产者键快照）

`logs/final_prediction.json`（2026-12-04，期 2026324）五位置并集 **25 键**；另加 `uncertainty_detail`（12-05 起）与 `fallback`（兜底路径），共 **27 键**，全部可分类，`unknown == []`。

### 11.4 验证与提交

- 定向 17 passed（登记表 7 + 三分量 5 + 归档透传 3 + 保形 2）；聚焦回归（归档时间戳 + golden + 跨期 + e2e）**44 passed**。
- `ruff` All checks passed；`big_file_gate` PASS。
- 覆盖率未采集（定向轮次）；基线仍 45.15% @ `022b743`。
- 提交：`<待推送>`（`scripts/prediction_archive.py` + 新增契约单测 + 分析文档 7.21 + 本报告追加）。

### 11.5 诚实声明

本轮为可维护性治理，**零预测数值影响**，不改模型、概率、推荐号码；PL5 近 IID，信号上限仍 ~+0.4–0.8pp top1。
