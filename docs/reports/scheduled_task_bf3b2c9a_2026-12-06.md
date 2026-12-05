# 2026-12-06 定时任务 bf3b2c9a 执行报告

> 仓库：`Luohan-ping88/luohan-code`（云端副本 `F:\cloud\luohan-code`，`main`）
> 本地 `F:\PL5` 本轮未启动、未修改、未同步（严格单向）。
> 口径：所有数值来自调度日志 / 测试输出 / git log / 状态文件；缺失项如实标注「未采集 / 无记录」。

## 一、运行摘要

| 项 | 值 | 证据来源 |
|---|---|---|
| 触发时间 | 2026-12-06（调度触发；秒级未打点，首个提交 00:06:32 为可核实下界） | git log |
| 完成时间 | 本报告提交时刻（见第四节） | git log |
| 总耗时 | 未采集（运行脚本未打点） | — |
| 执行状态 | 成功 | 测试/提交/推送全部成功 |

## 二、执行步骤与关键命令（按顺序）

1. 盘点仓库：`git log --oneline -3`、`git status -s`、`git rev-list --left-right --count origin/main...HEAD` → 起始 HEAD `98218a3`，同步 0/0。注意：HEAD 上有**非本轮**提交 `0e577ca` / `c0b7d23` / `98218a3`（另一自动化流程产出），本轮在其之上继续。
2. 读取日循环证据：`logs/cloud_daily_cycle_history.jsonl`、`logs/scheduler_v8_status.json`、`logs/cycle_timing.json`、`data/archive/prediction_archive.json`。
3. 归档字段覆盖统计（仓库外只读脚本 `F:\cloud\_sync\r21_evidence.py`）。
4. 定位留痕缺口（`F:\cloud\_sync\r21_ud_gap.py`）：比对 archive 2026325 / `pre_sale_prediction.json` / `final_prediction.json` 的位置键集合与 `source`。
5. 代码修复：`scripts/prediction_archive.py` 新增 `_uncertainty_detail_for_position`（缺失时纯函数兜底重算）。
6. 测试：新增 `tests/unit/test_uncertainty_detail_fallback.py`（5 项）；更新 `test_uncertainty_detail_archive.py` 两项契约；`pytest` 归档相关 **30 passed**；`ruff` 通过；`big_file_gate` PASS；聚焦回归 **23 passed**。
7. 实数验证：`F:\cloud\_sync\r21_fallback_proof.py` 对真实 `pre_sale_prediction.json` 五位置调用新 helper → **5/5 产出 8 键 dict，数值不变**。
8. 文档：分析文档 7.23 节、队列项 14 更新；提交 `87a5919`。
9. 生成本报告并随改动提交、DNS 旁路推送 `main`。

## 三、测试明细

| 套件 | 命令 | 结果 |
|---|---|---|
| 归档相关（6 文件） | `pytest tests/unit/test_uncertainty_detail_fallback.py tests/unit/test_uncertainty_detail_archive.py tests/unit/test_archive_metadata_registry.py tests/unit/test_uncertainty_detail_attachment.py tests/unit/test_conformal_archive_passthrough.py tests/unit/test_runtime_restore_guard.py -q` | **30 passed / 0 failed / 0 skipped** |
| 聚焦回归 | `pytest tests/golden/test_fusion_determinism.py tests/test_cross_period_state.py tests/e2e/test_full_pipeline.py -q` | **23 passed / 0 failed / 0 skipped** |
| 全量 unit | 未执行 | 本轮改动仅归档写入层 + 测试，未触碰训练/融合/推理路径；为控制耗时未跑全量（上一轮 2026-12-04 全量 3294 passed / 10 failed / 17 skipped，10 项均为预存无关失败） |
| 覆盖率 | 未采集 | 未跑 coverage；棘轮基线 45.15% @ `022b743` 未验证 |

静态检查：`ruff` All checks passed；`big_file_gate` PASS（no growth, no new giants）。

## 四、提交清单与改动摘要

| SHA | 时间（+08:00） | 文件数 | 行数 | 摘要 |
|---|---|---:|---|---|
| `87a5919` | 2026-12-06 00:06:32 | 4 | +196 / −25 | 归档兜底重算 uncertainty_detail + 5 项新测 + 2 项契约更新 + 分析文档 7.23 |
| 本报告提交 | 见 `git log -1` | 1 | 新增本文件 | `docs/reports/scheduled_task_bf3b2c9a_2026-12-06.md` |

改动摘要：
- `scripts/prediction_archive.py`：新增 `_load_prediction_enhancements`（配置只读缓存）与 `_uncertainty_detail_for_position`（优先透传；缺失/畸形时 `summary_from_record(fused_probs + model_top_k)` 重算；仅白名单键；异常 None）；`save_prediction` 的 `uncertainty_detail` 字段改为调用该函数。
- `tests/unit/test_uncertainty_detail_fallback.py`（新增）：5 项（缺失重算 8 键 + 数值不变、透传优先、disabled→None、缺输入→None、白名单过滤）。
- `tests/unit/test_uncertainty_detail_archive.py`：两项契约由「缺失/畸形→None」改为「有融合输入→重算」。
- `docs/analysis/PL5_CLOUD_REVIEW_20261130.md`：新增 7.23 节，更新队列项 14/已完成汇总。

## 五、关键指标前后对比

| 指标 | 上一轮口径 | 本轮实测 | 口径 / 来源 |
|---|---|---|---|
| 12-05 日循环 | — | `start` 00:10:11 → `finish` 04:16:01，**29/29**，exit 0，total **14752.4s** | `logs/cloud_daily_cycle_history.jsonl`、`logs/cycle_timing.json` |
| 训练耗时 | 12-04：9235.4s / 14223.3s = 64.9% | 12-05：**9554.6s / 14752.4s = 64.8%** | `logs/cycle_timing.json` |
| 增量训练 | 12-04：5.2s | 12-05：**6.1s** | 同上 |
| 三次预测验证 | 12-04：2665.9s | 12-05：950.8 + 894.6 + 881.7 = **2727.1s（18.5%）** | 同上 |
| 归档期数 | 245 期（2026070–2026319） | **246 期（2026070–2026325）**，245/246 reconciled（2026325 待对账） | `data/archive/prediction_archive.json` |
| `conformal_*` 非空 | 0 / 1225 | **5 / 1230**（2026325 五位置） | 归档统计脚本 |
| `uncertainty_detail` 非空 | 0 / 1225 | **0 / 1230**（修复前；下一次归档起应 ≥5） | 归档统计脚本 |
| `final_prediction.json` 是否含 ud | 无记录 | **含**（wan 26 键，aleatoric=0.999629…） | `logs/final_prediction.json` |
| `pre_sale_prediction.json` 是否含 ud | 无记录 | **不含**（wan 23 键）——归档实际来源 | `logs/pre_sale_prediction.json`、archive `source=precomputed_reuse` |
| 预测 / 模型 / 门禁数值 | — | 本轮**未改**，未采集新数值 | — |

## 六、发现的问题、失败原因分类与遗留

### 6.1 本轮发现（P2-12 第三条断点，代码类）

12-05 日循环已让 `final_prediction.json` 带上 `uncertainty_detail`（8 键），但归档仍 0 留痕。证据链：
1. 归档 2026325：`source=precomputed_reuse`、`predicted_at=2026-12-05T04:14:36`，位置 10 键中 `uncertainty_detail=None`。
2. `logs/pre_sale_prediction.json` wan **23 键、无该字段**；`logs/final_prediction.json` wan **26 键、有**。
3. `src/app/analyze_and_send.py:298` 预计算加载顺序 `pre_sale_prediction.json` **优先于** `final_prediction.json` → 归档消费 pre_sale。
4. 第十八轮附加只在 `run_final_prediction`（final 路径）调用，pre_sale 不经过。

**处置**：`save_prediction` 增加纯函数兜底重算（证据：真实 pre_sale 五位置 5/5 产出 8 键，`top_k/probabilities/uncertainty` 前后一致）。零数值影响，`git revert 87a5919` 可回滚。

### 6.2 失败原因分类

| 类别 | 结果 |
|---|---|
| 代码失败 | 0（归档 30 passed、聚焦回归 23 passed） |
| 环境失败 | 0 |
| 权限失败 | 0 |
| 超时 | 0 |
| 数据缺失 | 1（2026325 归档槽 `uncertainty_detail` 仍为 None，修复自下一次归档生效） |

### 6.3 遗留项

1. **2026325 槽回补**：可从其归档内 `fused_probs+model_top_k` 确定性重算，但本轮不自动改写生产归档；如需回补另立只读工具轮。
2. **P1-4 训练耗时治理**（队列项 19）：12-05 训练仍占 64.8%（9554.6s），增量仅 6.1s；先做只读等价性实验再改调度，禁止盲改。
3. **运行态 untrack 可行性**（队列项 21）：`git rm --cached` 评估，前置证明全新 clone 可运行；只读取证优先。
4. **P2-12 样本**：自 2026-12-06 归档起累积，待 n≥2500 同口径复算，在此之前不接门控、不调 rank。

### 6.4 诚实声明

本轮为**留痕链路修复**，未改模型、未改概率、未改推荐号码。PL5 近 IID，可预测信号上限仍约 +0.4~0.8pp top1，不得对外宣称预测优势。

## 七、与云端日循环 PL5_Cloud_DailyCycle 的当日对照

| 检查项 | 结果 | 证据 |
|---|---|---|
| 日循环是否启动（12-06） | **未启动**（截至报告时刻 00:06，无 `start` 记录；按历史启动点 00:10 属未到点） | `logs/cloud_daily_cycle_history.jsonl` |
| 最近一轮是否完成（12-05） | **完成**：`start` 2026-12-05T00:10:11 → `finish` 2026-12-05T04:16:01，29/29，exit 0，total 14752.4s | `logs/cloud_daily_cycle_history.jsonl`、`logs/cycle_timing.json` |
| 调度状态 | `last_run` 2026-12-05T00:10:11，`last_successful_run` 2026-12-05T04:16:01，`last_run_success=true`，`last_run_success_count=29`，`last_failed_tasks=[]`，`last_timeout_tasks=[]`，`next_run=null` | `logs/scheduler_v8_status.json` |
| 训练 / 推理 / 预测 / 报告是否形成（12-05） | **全部形成**：training 9554.6s、prediction_preview 31.3s、final_prediction 12.4s、pre_sale_prediction 11.3s、send_report 20.1s；邮件 `email_2026325.html`（43,194 B，04:15:10）；监督报告 `supervisor_20261205.md`（5,397 B，04:15:59） | `logs/cycle_timing.json`、`data/archive/reports/`、`deliverables/supervisory/` |
| 归档对账 | 246 期，2026070–2026325，**245/246 reconciled**；2026325 为 12-05 预归档（待对账） | `data/archive/prediction_archive.json` |
| 12-06 产物 | **无**（文件名含 20261206 的产物 0 个） | `deliverables/` 扫描 |

**结论**：12-05 日循环完整成功（取数→训练→预测→对账→邮件→报告），且本轮确认其预测已携带 `uncertainty_detail`，但归档源为 pre-sale 导致未留痕——已在归档层兜底修复，自下一次归档起生效。12-06 截至报告时刻尚未到启动点，无异常。

## 八、补充运行：测试覆盖补齐（手动触发）

**触发**：客户要求“指向 Luohan-ping88/luohan-code 重新跑补充测试覆盖”，手动执行于 2026-12-06 07:04（Asia/Shanghai）。
**说明**：上一轮该任务曾因执行环境无代码而空跑；本轮先校验工作目录，再执行覆盖审查。

### 8.1 工作目录校验（第一步）

| 检查 | 结果 |
|---|---|
| `git rev-parse --show-toplevel` | `F:\cloud\luohan-code` |
| 远端 `origin` | `https://github.com/Luohan-ping88/luohan-code.git` |
| 起始 HEAD | `a50aa24`，`main` |
| 本地 `F:\PL5` | 未读写、未执行 git |

### 8.2 审查范围与结论

逐提交核对近 10 天源码改动是否带测试：

- 带测试：`87a5919`、`c0b7d23`、`89979d9`、`9858bfc`、`17e4b86`、`c68fefd` 等；
- 唯一缺测试的源码改动是 `0e577ca`（`_lingering_children`），已在上一轮补齐（`98218a3`，5 例）；
- 本轮发现 `87a5919` 虽带 5 例，但新增函数 `_load_prediction_enhancements` / `_uncertainty_detail_for_position` 的**配置读取与异常降级分支未覆盖**。

### 8.3 覆盖率缺口与补测

定向测量（仅相关测试，非全量）：

| 指标 | 补测前 | 补测后 |
|---|---|---|
| `scripts/prediction_archive.py` 行覆盖 | 25%（Stmts 584，Miss 439） | 26%（Miss 435） |
| 新增代码 184–215 行 | 部分分支未覆盖 | 全部覆盖（Missing 列表已不含该区间） |
| 该文件相关测试 | 8 passed | 14 passed |

新增 6 例（`tests/unit/test_uncertainty_detail_fallback.py`）：

1. 配置读取：真实 `scheduler_config_v8.json` 中 `uncertainty_decomposition.enabled=true`；
2. 缓存命中：不再触发文件 IO；
3. 配置不可读：降级为 `{}` 且异常结果同样缓存；
4. 重算异常：降级 `None`，不抛错；
5. 重算返回非 dict：降级 `None`；
6. 显式空 dict：按“已有字段”处理，不重算。

### 8.4 验证

| 项目 | 结果 |
|---|---|
| 定向测试（fallback + archive） | **14 passed** |
| 相关回归集（含护栏/回滚/归档/收尾 6 个文件） | **38 passed** |
| `ruff check` | All checks passed |
| 工作目录护栏 | `{"ok": true, "root": "F:\\cloud\\luohan-code", ...}` |
| 全量测试与全量覆盖率 | **未执行**（本轮按模块定向；棘轮基线 45.15% 未重新测量） |

### 8.5 生产侧实证（修复是否真的生效）

读取 `data/archive/prediction_archive.json`（247 期）：

| 期号 | 归档 source | 位置槽 | `uncertainty_detail` 非空 |
|---|---|---|---|
| 2026325 | `precomputed_reuse` | 5 | **0**（修复前） |
| 2026326 | `precomputed_reuse` | 5 | **5/5**（修复后） |

说明 `87a5919` 的兜底重算在真实日循环归档中已生效，且归档源正是 pre-sale 路径。

### 8.6 本轮提交

| SHA | 时间 | 改动 | 说明 |
|---|---|---|---|
| `980e699` | 2026-12-06 07:03:50 +08:00 | 1 文件 +55 | 新增 6 例降级路径测试 |

### 8.7 与日循环对照（12-06）

| 检查项 | 结果 | 证据 |
|---|---|---|
| 是否启动 | **已启动**：`start` 2026-12-06T01:00:00.330387+08:00，PID 9832，cwd 为云端仓库 | `logs/cloud_daily_cycle_history.jsonl` |
| 是否完成 | **已完成**：`finish` 2026-12-06T05:03:58，耗时 14637.8s，exit 0 | 同上 |
| 成功数 | **29/29**，`last_run_success=true`，无失败/超时任务 | finish 记录 `status` 字段 |
| 残留子进程 | 2 个，状态 `stopped`（仅留痕，未 kill） | finish 记录 `lingering_children` |
| 训练/推理/预测 | 已形成，归档 2026326 含 5/5 `uncertainty_detail` | `data/archive/prediction_archive.json` |

### 8.8 遗留项

1. 全量测试与全量覆盖率本轮未跑（按任务要求只做模块定向），棘轮基线状态沿用 45.15%，下一次定时轮应补测。
2. `2026325` 的历史留痕仍为空；如需回补需另立只读回填轮，本轮不改写生产归档。
