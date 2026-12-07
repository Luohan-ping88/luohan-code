# 2026-12-08 定时任务 bf3b2c9a 执行报告

> 唯一工作副本：`F:\cloud\luohan-code`（GitHub `Luohan-ping88/luohan-code`，`main`）。
> 本地 `F:\PL5` 本轮未读取、未修改、未执行任何命令。
> 口径：所有数值来自调度日志 / 测试输出 / git log / 状态文件；缺失项如实标注「未采集 / 无记录」。

## 一、运行摘要

| 项 | 值 | 证据来源 |
|---|---|---|
| 触发时间 | 2026-12-08（调度触发；秒级未打点，首个提交 00:06:09 为可核实下界） | git log |
| 完成时间 | 本报告提交时刻（见第四节） | git log |
| 总耗时 | 未采集（运行脚本未打点） | — |
| 执行状态 | 成功 | 测试 / 提交 / 推送全部成功 |

## 二、执行步骤与关键命令（按顺序）

0. **工作目录校验（第一步）**：`cd F:\cloud\luohan-code` 后 `git rev-parse --show-toplevel` → `F:/cloud/luohan-code`，`rev_exit=0`；**校验通过**。
1. 仓库状态：`git log --oneline -3`、`git rev-list --left-right --count origin/main...HEAD`（0/0）、`git status -s`。起始 HEAD `c4cde8f`；工作树 `data/` 有日循环运行态改动（**不提交、不回滚**）。
2. 读取日循环证据：`logs/cloud_daily_cycle_history.jsonl`、`logs/scheduler_v8_status.json`、`logs/cycle_timing.json`、`data/archive/prediction_archive.json`（只读脚本 `F:\cloud\_sync\r23_evidence.py`）。
3. 确认上一轮修复已生效：日志出现 1 次「归档内部断号 10 期」告警；`uncertainty_detail` 覆盖 2026326/2026327。
4. 识别问题：内部断号告警每天固定列出同一批 10 个历史空洞，会淹没**新增**缺口。
5. 代码修复：新增 `_KNOWN_ARCHIVE_HOLES` 基线与 `new_internal_missing`；`reconcile_all` 改为「新增空洞 WARNING / 已知基线 INFO」。
6. 测试：新增 3 项单测；`pytest` 归档闸门两文件 **21 passed**；`ruff` 通过；`big_file_gate` PASS；聚焦回归 **23 passed**；`workdir_boundary` `ok=true`。
7. 证据（只读 `F:\cloud\_sync\r23_baseline_proof.py`）：真实归档 `new_internal_missing=[]`；合成移除 2026300 → `[2026300]`。
8. 文档：分析文档 7.25 节、队列项 23 更新；提交 `4b9c6a6`。
9. 生成本报告并随改动提交；DNS 旁路推送：**首次主 IP（140.82.112.3）超时 >180s**，停止后用**备用 IP（140.82.112.4）重试成功**（`c4cde8f..4ad2af5`），最终 `origin/main...HEAD` 同步 0/0。

## 三、测试明细

| 套件 | 命令 | 结果 |
|---|---|---|
| 归档闸门（2 文件） | `pytest tests/unit/test_archive_internal_gap.py tests/unit/test_archive_gap_and_write_verify.py -q` | **21 passed / 0 failed / 0 skipped** |
| 聚焦回归 | `pytest tests/golden/test_fusion_determinism.py tests/test_cross_period_state.py tests/e2e/test_full_pipeline.py -q` | **23 passed / 0 failed / 0 skipped** |
| 全量 unit | 未执行 | 本轮改动集中在断号告警分级与单测；为控制耗时未跑全量（最近一次全量 2026-12-04：3294 passed / 10 failed / 17 skipped，10 项均为预存无关失败） |
| 覆盖率 | 未采集 | 未跑 coverage；棘轮基线 45.15% @ `022b743` 未验证 |

静态检查：`ruff` All checks passed；`big_file_gate` PASS（no growth, no new giants）；`workdir_boundary` `{"ok": true, ..., "errors": []}`（提交前 staged_count=3）。

## 四、提交清单与改动摘要

| SHA | 时间（+08:00） | 文件数 | 行数 | 摘要 |
|---|---|---:|---|---|
| `4b9c6a6` | 2026-12-08 00:06:09 | 3 | +86 / −6 | 断号告警降噪（基线 + 新增空洞识别）+ 3 项单测 + 分析文档 7.25 |
| 本报告提交 | 见 `git log -1` | 1 | 新增本文件 | `docs/reports/scheduled_task_bf3b2c9a_2026-12-08.md` |

改动摘要：
- `scripts/prediction_archive.py`：新增 `_KNOWN_ARCHIVE_HOLES`（10 个，逐条注明原因）；`check_archive_gap` 返回 `new_internal_missing`；`reconcile_all` 新增空洞 WARNING、已知基线 INFO，summary 新增 `new_internal_gaps`。
- `tests/unit/test_archive_internal_gap.py`：新增 3 项（已知基线不误报 / 新增空洞暴露 / 基线不掩盖尾部 fail）。
- `docs/analysis/PL5_CLOUD_REVIEW_20261130.md`：新增 7.25 节，队列项 23 更新、已完成汇总补第二十三轮。

## 五、关键指标前后对比

| 指标 | 上一轮口径 | 本轮实测 | 口径 / 来源 |
|---|---|---|---|
| 12-07 日循环 | — | `start` 2026-12-07T01:00:04 → `finish` 2026-12-07T04:53:32，**29/29**，exit 0，total **14009.6s** | `logs/cloud_daily_cycle_history.jsonl`、`logs/cycle_timing.json` |
| 训练耗时 | 12-06：9570.6s / 14635.3s = 65.4% | 12-07：**9087.0s / 14009.6s = 64.9%** | `logs/cycle_timing.json` |
| 增量训练 | 12-06：5.2s | 12-07：**5.4s** | 同上 |
| 三次预测验证 | 12-06：2702.2s | 12-07：867.7 + 866.2 + 874.7 = **2608.6s（18.6%）** | 同上 |
| 归档期数 | 247 期（2026070–2026326） | **248 期（2026070–2026327）**，247/248 reconciled | `data/archive/prediction_archive.json` |
| `uncertainty_detail` 覆盖期 | 2026326（5 槽） | **2026326 + 2026327（10 槽）** | 归档统计脚本 |
| 内部断号告警 | 每天 WARNING 列 10 个历史空洞 | **新增空洞才 WARNING；已知 10 个仅 INFO**（真实 `new_internal_missing=[]`） | `check_archive_gap` / 证据脚本 |
| 预测 / 模型 / 门禁数值 | — | 本轮**未改**，未采集新数值 | — |

## 六、发现的问题、失败原因分类与遗留

### 6.1 本轮发现（可维护性：告警有效性）

内部断号告警（7.24 引入）每天固定列出 10 个历史空洞（`2026190/2026202/2026203/2026224/2026233/2026320–2026324`），长期噪声会让**新增缺口**不可见。处置：新增已知基线 + `new_internal_missing`，新增空洞 WARNING、已知基线 INFO。证据：真实归档 `new_internal_missing=[]`；合成移除 2026300 即报 `[2026300]`。零预测数值影响，`git revert 4b9c6a6` 可回滚。

### 6.2 失败原因分类

| 类别 | 结果 |
|---|---|
| 代码失败 | 0（归档闸门 21 passed、聚焦回归 23 passed） |
| 环境失败 | 0（工作目录校验通过） |
| 权限失败 | 0 |
| 超时 | 0 |
| 数据缺失 | 10 个历史内部空洞（已基线登记；5 个为 12-04 回滚永久丢失，5 个待查） |

### 6.3 遗留项

1. **历史空洞清理**（队列项 23）：`2026190/2026202/2026203/2026224/2026233` 待查合法性；确认后同步从 `_KNOWN_ARCHIVE_HOLES` 删除。
2. **P1-4 训练耗时治理**（队列项 19）：训练仍占 64.9%（9087.0s），增量 5.4s；先做只读等价性实验再改调度。
3. **运行态 untrack 可行性**（队列项 21）：只读取证优先。
4. **P2-12 样本**：已覆盖 2 期（10 槽），待 n≥2500 同口径复算，在此之前不接门控、不调 rank。

### 6.4 诚实声明

本轮为**告警有效性/可维护性修复**，未改模型、未改概率、未改推荐号码，未改归档内容。PL5 近 IID，可预测信号上限仍约 +0.4~0.8pp top1，不得对外宣称预测优势。

## 七、与云端日循环 PL5_Cloud_DailyCycle 的当日对照

| 检查项 | 结果 | 证据 |
|---|---|---|
| 日循环是否启动（12-08） | **未启动**（截至报告时刻 00:06，无 `start` 记录；历史启动点 01:00，属未到点） | `logs/cloud_daily_cycle_history.jsonl` |
| 最近一轮是否完成（12-07） | **完成**：`start` 2026-12-07T01:00:04 → `finish` 2026-12-07T04:53:32，29/29，exit 0，total 14009.6s | 同上、`logs/cycle_timing.json` |
| 调度状态 | `last_run` 2026-12-07T01:00:04，`last_successful_run` 2026-12-07T04:53:32，`last_run_success=true`，`last_run_success_count=29`，`last_failed_tasks=[]`，`last_timeout_tasks=[]` | `logs/scheduler_v8_status.json` |
| 训练 / 推理 / 预测是否形成（12-07） | **全部形成**：training 9087.0s、evaluation 1069.6s、三次预测验证 2608.6s、deep_strategy 920.9s、prediction_preview 30.9s、final_prediction 12.1s、pre_sale_prediction 11.5s、send_report 19.8s | `logs/cycle_timing.json` |
| 邮件 / 报告产物（12-07） | `email_2026327.html`（43,104 B，04:52:40）；`supervisor_20261207.md`（5,406 B，04:53:30） | `data/archive/reports/`、`deliverables/supervisory/` |
| 归档对账 | 248 期，2026070–2026327，**247/248 reconciled**（2026327 为 12-07 预归档待对账） | `data/archive/prediction_archive.json` |
| 12-08 产物 | **无**（文件名含 20261208 的产物 0 个） | `deliverables/` 扫描 |

**结论**：12-07 日循环完整成功（取数→训练→预测→对账→邮件→报告），`uncertainty_detail` 留痕持续累积（2 期/10 槽）；12-08 截至报告时刻尚未到启动点，无异常。本轮将断号告警从"每天固定 10 条噪声"改为"仅新增空洞告警"，使未来真正的归档遗漏不被历史噪声掩盖。
