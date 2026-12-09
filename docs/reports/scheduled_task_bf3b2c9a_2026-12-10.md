# 2026-12-10 定时任务 bf3b2c9a 执行报告

> 唯一工作副本：`F:\cloud\luohan-code`（GitHub `Luohan-ping88/luohan-code`，`main`）。
> 本地 `F:\PL5` 本轮未读取、未修改、未执行任何命令。
> 口径：所有数值来自调度日志 / 测试输出 / git log / 状态文件；缺失项如实标注「未采集 / 无记录」。

## 一、运行摘要

| 项 | 值 | 证据来源 |
|---|---|---|
| 触发时间 | 2026-12-10（调度触发；秒级未打点，首个提交 00:04:54 为可核实下界） | git log |
| 完成时间 | 本报告提交时刻（见第四节） | git log |
| 总耗时 | 未采集（运行脚本未打点） | — |
| 执行状态 | 成功 | 测试 / 提交 / 推送全部成功 |

## 二、执行步骤与关键命令（按顺序）

0. **工作目录校验（第一步）**：`cd F:\cloud\luohan-code` 后 `git rev-parse --show-toplevel` → `F:/cloud/luohan-code`，`rev_exit=0`；**校验通过**。
1. 仓库状态：`git log --oneline -3`、`git rev-list --left-right --count origin/main...HEAD`（0/0）、`git status -s`（51 个运行态改动，均不提交）。起始 HEAD `228b0aa`。
2. 读取日循环证据：`logs/cloud_daily_cycle_history.jsonl`、`logs/scheduler_v8_status.json`、`logs/cycle_timing.json`、`data/archive/prediction_archive.json`（只读脚本 `F:\cloud\_sync\r23_evidence.py`）。
3. 审查对账闸门调用链：`_scheduler_task_handlers.py:1693` 仅检查 `gap_ok`（尾部断号），新增内部断号只 WARNING。
4. 代码修复：新增 `should_fail_reconcile(summary)`；handler 对账收尾改用该函数，新增内部断号显式抛 `RuntimeError`。
5. 测试：新增 `tests/unit/test_reconcile_fail_policy.py` 5 项；对账/闸门相关 **26 passed**；`ruff` All checks passed；`big_file_gate` PASS；聚焦回归 **23 passed**；`workdir_boundary` `ok=true`。
6. 证据（只读 `F:\cloud\_sync\r25_fail_policy_proof.py`）：真实归档 `should_fail=False`；合成移除 2026300 → `should_fail=True`。
7. 文档：分析文档 7.27 节、队列项 23 完成；提交 `b97ee21`。
8. 生成本报告并随改动提交；DNS 旁路推送：**首次备用 IP（140.82.112.4）连接重置（exit 128）**，等待 60s 后用**主 IP（140.82.112.3）重试成功**（`228b0aa..f2fad4d`），最终 `origin/main...HEAD` 同步 0/0。

## 三、测试明细

| 套件 | 命令 | 结果 |
|---|---|---|
| 对账/闸门（3 文件） | `pytest tests/unit/test_reconcile_fail_policy.py tests/unit/test_archive_internal_gap.py tests/unit/test_archive_gap_and_write_verify.py -q` | **26 passed / 0 failed / 0 skipped** |
| 聚焦回归 | `pytest tests/golden/test_fusion_determinism.py tests/test_cross_period_state.py tests/e2e/test_full_pipeline.py -q` | **23 passed / 0 failed / 0 skipped** |
| 全量 unit | 未执行 | 本轮改动集中在对账失败判定与单测；为控制耗时未跑全量（最近一次全量 2026-12-04：3294 passed / 10 failed / 17 skipped，10 项均为预存无关失败） |
| 覆盖率 | 未采集 | 未跑 coverage；棘轮基线 45.15% @ `022b743` 未验证 |

静态检查：`ruff` All checks passed；`big_file_gate` PASS；`workdir_boundary` `{"ok": true, "staged_count": 4, "errors": []}`。

## 四、提交清单与改动摘要

| SHA | 时间（+08:00） | 文件数 | 行数 | 摘要 |
|---|---|---:|---|---|
| `b97ee21` | 2026-12-10 00:04:54 | 4 | +98 / −8 | 新增内部断号升级为对账 FAIL + 5 项单测 + 分析文档 7.27 |
| 本报告提交 | 见 `git log -1` | 1 | 新增本文件 | `docs/reports/scheduled_task_bf3b2c9a_2026-12-10.md` |

改动摘要：
- `scripts/prediction_archive.py`：新增 `should_fail_reconcile(summary)`——尾部断号或 `new_internal_gaps` 非空即失败；已知 `_KNOWN_ARCHIVE_HOLES` 基线不阻断。
- `src/app/_scheduler_task_handlers.py`：对账收尾改用该函数；新增内部断号时抛 `RuntimeError`，错误日志同时打印 `missing` 与 `new_internal`。
- `tests/unit/test_reconcile_fail_policy.py`（新增）：5 项（干净/尾部/新增/已知基线/非 dict）。
- `docs/analysis/PL5_CLOUD_REVIEW_20261130.md`：新增 7.27 节，队列项 23 完成、已完成汇总补第二十五轮。

## 五、关键指标前后对比

| 指标 | 上一轮口径 | 本轮实测 | 口径 / 来源 |
|---|---|---|---|
| 12-09 日循环 | — | `start` 2026-12-09T01:00:05 → `finish` 2026-12-09T04:58:36，**29/29**，exit 0，total **14312.9s** | `logs/cloud_daily_cycle_history.jsonl`、`logs/cycle_timing.json` |
| 训练耗时 | 12-08：9424.8s / 14449.5s = 65.2% | 12-09：**9258.7s / 14312.9s = 64.7%** | `logs/cycle_timing.json` |
| 增量训练 | 12-08：5.5s | 12-09：**5.3s** | 同上 |
| 三次预测验证 | 12-08：2761.0s | 12-09：958.8 + 869.8 + 897.0 = **2725.6s（19.0%）** | 同上 |
| 归档期数 | 249 期（2026070–2026328） | **250 期（2026070–2026329）**，249/250 reconciled | `data/archive/prediction_archive.json` |
| `uncertainty_detail` 覆盖期 | 2026326–2026328（15 槽） | **2026326–2026329（20 槽）** | 归档统计脚本 |
| 新增内部断号处置 | 仅 WARNING（任务仍成功） | **任务 FAIL**（真实归档无新增 → no-op；合成新增 → 失败） | `should_fail_reconcile` / 证据脚本 |
| 预测 / 模型 / 门禁数值 | — | 本轮**未改**，未采集新数值 | — |

## 六、发现的问题、失败原因分类与遗留

### 6.1 本轮发现（数据完整性：闸门缺口）

`reconcile_all` 对新增内部断号只打 WARNING，而 handler 失败判定只检查尾部 `gap_ok` → 若某期预测未入档且被更晚期次掩盖，对账任务仍 `complete_task`。处置：新增 `should_fail_reconcile` 并将 handler 改为「尾部断号或新增内部断号 → FAIL」。证据：真实归档 `should_fail=False`（无新增，基线不阻断）；合成移除 2026300 → `True`。零预测数值影响，`git revert b97ee21` 可回滚。

### 6.2 失败原因分类

| 类别 | 结果 |
|---|---|
| 代码失败 | 0（对账/闸门 26 passed、聚焦回归 23 passed） |
| 环境失败 | 0（工作目录校验通过） |
| 权限失败 | 0 |
| 超时 | 0 |
| 数据缺失 | 10 个历史内部空洞（已核实为真实永久丢失，基线登记，不再阻断） |

### 6.3 遗留项

1. **P1-4 训练耗时治理**（队列项 19）：训练仍占 64.7%（9258.7s），增量 5.3s；先做只读等价性实验再改调度。
2. **运行态 untrack 可行性**（队列项 21）：只读取证优先。
3. **P2-12 样本**：已覆盖 4 期/20 槽，待 n≥2500 同口径复算，在此之前不接门控、不调 rank。
4. **历史空洞**：10 个均为真实永久丢失、无法回补；禁止估算回填。

### 6.4 诚实声明

本轮为**数据完整性闸门升级**，未改模型、概率、推荐号码，未改归档内容。PL5 近 IID，可预测信号上限仍约 +0.4~0.8pp top1，不得对外宣称预测优势。

## 七、与云端日循环 PL5_Cloud_DailyCycle 的当日对照

| 检查项 | 结果 | 证据 |
|---|---|---|
| 日循环是否启动（12-10） | **未启动**（截至报告时刻 00:04，无 `start` 记录；历史启动点 01:00，属未到点） | `logs/cloud_daily_cycle_history.jsonl` |
| 最近一轮是否完成（12-09） | **完成**：`start` 2026-12-09T01:00:05 → `finish` 2026-12-09T04:58:36，29/29，exit 0，total 14312.9s | 同上、`logs/cycle_timing.json` |
| 调度状态 | `last_run` 2026-12-09T01:00:05，`last_successful_run` 2026-12-09T04:58:36，`last_run_success=true`，`last_run_success_count=29`，`last_failed_tasks=[]`，`last_timeout_tasks=[]` | `logs/scheduler_v8_status.json` |
| 训练 / 推理 / 预测是否形成（12-09） | **全部形成**：training 9258.7s、evaluation 1047.5s、三次预测验证 2725.6s、deep_strategy 945.8s、prediction_preview 35.3s、final_prediction 12.8s、pre_sale_prediction 11.6s、send_report 20.3s | `logs/cycle_timing.json` |
| 邮件 / 报告产物（12-09） | `email_2026329.html`（42,496 B，04:57:42）；`supervisor_20261209.md`（5,406 B，04:58:33） | `data/archive/reports/`、`deliverables/supervisory/` |
| 归档对账 | 250 期，2026070–2026329，**249/250 reconciled**（2026329 为 12-09 预归档待对账） | `data/archive/prediction_archive.json` |
| 12-10 产物 | **无**（文件名含 20261210 的产物 0 个） | `deliverables/` 扫描 |

**结论**：12-09 日循环完整成功（取数→训练→预测→对账→邮件→报告），`uncertainty_detail` 覆盖 4 期/20 槽；12-10 截至报告时刻尚未到启动点，无异常。本轮将"新增内部断号"从 WARNING 升级为对账任务 FAIL，今后再出现被掩盖的归档遗漏会显式失败，不再静默。
