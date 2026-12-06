# 2026-12-07 定时任务 bf3b2c9a 执行报告

> 唯一工作副本：`F:\cloud\luohan-code`（GitHub `Luohan-ping88/luohan-code`，`main`）。
> 本地 `F:\PL5` 本轮未读取、未修改、未执行任何命令。
> 口径：所有数值来自调度日志 / 测试输出 / git log / 状态文件；缺失项如实标注「未采集 / 无记录」。

## 一、运行摘要

| 项 | 值 | 证据来源 |
|---|---|---|
| 触发时间 | 2026-12-07（调度触发；秒级未打点，首个提交 00:06:16 为可核实下界） | git log |
| 完成时间 | 本报告提交时刻（见第四节） | git log |
| 总耗时 | 未采集（运行脚本未打点） | — |
| 执行状态 | 成功 | 测试 / 提交 / 推送全部成功 |

## 二、执行步骤与关键命令（按顺序）

0. **工作目录校验（第一步）**：`cd F:\cloud\luohan-code` 后执行 `git rev-parse --show-toplevel` → 输出 `F:/cloud/luohan-code`，`rev_exit=0`；`pwd` 同为 `F:\cloud\luohan-code`。**校验通过**。
1. 仓库状态：`git log --oneline -4`、`git rev-list --left-right --count origin/main...HEAD`（0/0）、`git status -s`。起始 HEAD `ddd2aea`；工作树有 `data/` 运行态改动（日循环写入，**不回滚、不提交**）。
2. 读取日循环证据：`logs/cloud_daily_cycle_history.jsonl`、`logs/scheduler_v8_status.json`、`logs/cycle_timing.json`、`data/archive/prediction_archive.json`（仓库外只读脚本 `F:\cloud\_sync\r22_evidence.py`）。
3. 验证上一轮修复：归档 `uncertainty_detail` **0 → 5**（期 2026326），`conformal_*` 10 槽。
4. 审查 2026-12-06 新增的断号闸门（`check_archive_gap`）与其单测，发现**内部空洞盲区**。
5. 实测真实归档内部空洞：`F:\cloud\_sync\r22_gap_proof.py` → 10 个内部空洞（含 2026320–2026324），旧逻辑 `ok=True missing=[]`。
6. 代码修复：`check_archive_gap` 新增 `internal_missing`；`reconcile_all` 输出 `internal_gaps` 并 WARNING 留痕；新增 `tests/unit/test_archive_internal_gap.py`（5 项）。
7. 验证：`pytest` 归档相关 **36 passed**；聚焦回归 **23 passed**；`ruff` 通过；`big_file_gate` PASS；`workdir_boundary` `ok=true`。
8. 文档：分析文档 7.24 节、队列项 22/23；提交 `271d817`。
9. 生成本报告并随改动提交、DNS 旁路推送 `main`。

## 三、测试明细

| 套件 | 命令 | 结果 |
|---|---|---|
| 归档相关（4 文件） | `pytest tests/unit/test_archive_internal_gap.py tests/unit/test_archive_gap_and_write_verify.py tests/unit/test_uncertainty_detail_fallback.py tests/unit/test_archive_metadata_registry.py -q` | **36 passed / 0 failed / 0 skipped** |
| 聚焦回归 | `pytest tests/golden/test_fusion_determinism.py tests/test_cross_period_state.py tests/e2e/test_full_pipeline.py -q` | **23 passed / 0 failed / 0 skipped** |
| 全量 unit | 未执行 | 本轮改动集中在归档断号校验与单测；为控制耗时未跑全量（最近一次全量 2026-12-04：3294 passed / 10 failed / 17 skipped，10 项均为预存无关失败） |
| 覆盖率 | 未采集 | 未跑 coverage；棘轮基线 45.15% @ `022b743` 未验证 |

静态检查：`ruff` All checks passed；`big_file_gate` PASS（no growth, no new giants）；`workdir_boundary` `{"ok": true, ..., "errors": []}`（提交前 staged_count=3）。

## 四、提交清单与改动摘要

| SHA | 时间（+08:00） | 文件数 | 行数 | 摘要 |
|---|---|---:|---|---|
| `271d817` | 2026-12-07 00:06:16 | 3 | +93 / −2 | 断号闸门补内部空洞检测 + 5 项单测 + 分析文档 7.24 |
| 本报告提交 | 见 `git log -1` | 1 | 新增本文件 | `docs/reports/scheduled_task_bf3b2c9a_2026-12-07.md` |

改动摘要：
- `scripts/prediction_archive.py`：`check_archive_gap` 返回新增 `internal_missing`（`[min_period, archive_max)` 内空洞，上限 1000）；`reconcile_all` 输出 `internal_gaps` 并对内部断号 WARNING 留痕；**尾部 `ok` 语义不变**（不阻断日循环）。
- `tests/unit/test_archive_internal_gap.py`（新增）：5 项（内部空洞可见但不 fail / 无空洞 / 多空洞排序 / 尾部缺口仍 fail / 空归档）。
- `docs/analysis/PL5_CLOUD_REVIEW_20261130.md`：新增 7.24 节，队列项 22（完成）/ 23（下轮）。

说明：HEAD 上另有非本轮的自动化提交（`ae33ffd` / `5cee51a` / `1ad4a26` / `ddd2aea`），本轮在其之上继续，未修改其逻辑。

## 五、关键指标前后对比

| 指标 | 上一轮口径 | 本轮实测 | 口径 / 来源 |
|---|---|---|---|
| 12-06 日循环 | — | `start` 2026-12-06T01:00:05 → `finish` 2026-12-06T05:03:57，**29/29**，exit 0，total **14635.3s** | `logs/cloud_daily_cycle_history.jsonl`、`logs/cycle_timing.json` |
| 训练耗时 | 12-05：9554.6s / 14752.4s = 64.8% | 12-06：**9570.6s / 14635.3s = 65.4%** | `logs/cycle_timing.json` |
| 增量训练 | 12-05：6.1s | 12-06：**5.2s** | 同上 |
| 三次预测验证 | 12-05：2727.1s | 12-06：942.3 + 866.0 + 893.9 = **2702.2s（18.5%）** | 同上 |
| 归档期数 | 246 期（2026070–2026325） | **247 期（2026070–2026326）**，246/247 reconciled | `data/archive/prediction_archive.json` |
| `uncertainty_detail` 非空 | 0 / 1230 | **5 / 1235（期 2026326）** ← 上一轮兜底修复生效 | 归档统计脚本 |
| `conformal_*` 非空 | 10 / 1230 | **10 / 1235** | 同上 |
| 归档内部空洞 | 闸门不可见（`missing=[]`） | **检出 10 个**：`2026190/2026202/2026203/2026224/2026233/2026320–2026324` | `check_archive_gap.internal_missing` |
| 预测 / 模型 / 门禁数值 | — | 本轮**未改**，未采集新数值 | — |

## 六、发现的问题、失败原因分类与遗留

### 6.1 本轮发现（正确性：断号闸门盲区）

2026-12-06 新增的 `check_archive_gap` 只校验「最新预测期 − 归档最大期 ≤ 1」与「最新预测期在档」，对**低于最大期的内部空洞**不可见。实测真实归档 247 期（2026070–2026326）存在 10 个内部空洞，其中 2026320–2026324 正是客户最初投诉的未入档缺口；一旦更晚期次写入，现有闸门将永远返回 `ok=True`。

**处置**：新增 `internal_missing` 并 WARNING 留痕（只报告不 fail，避免历史空洞阻断日循环）。证据（真实归档只读）：

```
OLD: ok=True  missing=[]                 （10 个内部空洞不可见）
NEW: ok=True  internal_missing(10)=[2026190, 2026202, 2026203, 2026224,
     2026233, 2026320, 2026321, 2026322, 2026323, 2026324]
```

零预测数值影响，`git revert 271d817` 可回滚。

### 6.2 失败原因分类

| 类别 | 结果 |
|---|---|
| 代码失败 | 0（归档 36 passed、聚焦回归 23 passed） |
| 环境失败 | 0（工作目录校验通过） |
| 权限失败 | 0 |
| 超时 | 0 |
| 数据缺失 | 10 个归档内部空洞（5 个为 12-04 回滚永久丢失 2026320–2026324，5 个待查） |

### 6.3 遗留项

1. **内部空洞清理**（队列项 23）：2026320–2026324 永久丢失；`2026190/2026202/2026203/2026224/2026233` 待查是否为合法空期；解释清楚后再评估把 `internal_missing` 升级为 fail，禁止未解释前直接 fail 或估算回填。
2. **P1-4 训练耗时治理**（队列项 19）：训练仍占 65.4%（9570.6s），增量 5.2s；先做只读等价性实验再改调度。
3. **运行态 untrack 可行性**（队列项 21）：`git rm --cached` 评估，前置证明全新 clone 可运行；只读取证优先。
4. **P2-12 样本**：自 2026-12-06 起累积（当前 5 槽），待 n≥2500 同口径复算，在此之前不接门控、不调 rank。

### 6.4 诚实声明

本轮为**断号可观测性/正确性修复**，未改模型、未改概率、未改推荐号码。PL5 近 IID，可预测信号上限仍约 +0.4~0.8pp top1，不得对外宣称预测优势。空洞不伪造、不估算回填。

## 七、与云端日循环 PL5_Cloud_DailyCycle 的当日对照

| 检查项 | 结果 | 证据 |
|---|---|---|
| 日循环是否启动（12-07） | **未启动**（截至报告时刻 00:06，无 `start` 记录；历史启动点 00:10/01:00，属未到点） | `logs/cloud_daily_cycle_history.jsonl` |
| 最近一轮是否完成（12-06） | **完成**：`start` 2026-12-06T01:00:05 → `finish` 2026-12-06T05:03:57，29/29，exit 0，total 14635.3s | `logs/cloud_daily_cycle_history.jsonl`、`logs/cycle_timing.json` |
| 调度状态 | `last_run` 2026-12-06T01:00:05，`last_successful_run` 2026-12-06T05:03:57，`last_run_success=true`，`last_run_success_count=29`，`last_failed_tasks=[]`，`last_timeout_tasks=[]` | `logs/scheduler_v8_status.json` |
| 训练 / 推理 / 预测 / 报告是否形成（12-06） | **全部形成**：training 9570.6s、prediction_preview 34.1s、final_prediction 12.9s、pre_sale_prediction 11.6s、send_report 20.9s；邮件 `email_2026326.html`（43,321 B，05:03:01）；监督报告 `supervisor_20261206.md`（5,396 B，05:03:56） | `logs/cycle_timing.json`、`data/archive/reports/`、`deliverables/supervisory/` |
| 归档对账 | 247 期，2026070–2026326，**246/247 reconciled**（2026326 为 12-06 预归档待对账） | `data/archive/prediction_archive.json` |
| 12-07 产物 | **无**（文件名含 20261207 的产物 0 个） | `deliverables/` 扫描 |

**结论**：12-06 日循环完整成功（取数→训练→预测→对账→邮件→报告），`uncertainty_detail` 留痕已生效（0→5）；12-07 截至报告时刻尚未到启动点，无异常。本轮补齐断号闸门的内部空洞盲区，使 2026320–2026324 这类缺口今后可见（仅告警，暂不阻断）。
