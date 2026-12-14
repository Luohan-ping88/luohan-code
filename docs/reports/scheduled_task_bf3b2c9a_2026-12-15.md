# 2026-12-15 定时任务 bf3b2c9a 执行报告

> 唯一工作副本：`F:\cloud\luohan-code`（GitHub `Luohan-ping88/luohan-code`，`main`）。
> 本地 `F:\PL5` 本轮未读取、未修改、未执行任何命令。
> 所有数值来自调度日志 / 测试输出 / git log / 归档与原始分数；缺失项如实标注「未采集 / 无记录」。

## 一、运行摘要

| 项 | 值 | 证据来源 |
|---|---|---|
| 触发时间 | 2026-12-15 00:00:18（+08:00） | `Get-Date` 实测 |
| 完成时间 | 见第四节提交时间 | git log |
| 总耗时 | 约 25 分钟（00:00:18 → 首末提交差；含两次 walk-forward 评估） | git log − 触发时间 |
| 执行状态 | 成功 | 测试 / 提交 / 推送均成功 |

## 二、执行步骤与关键命令（按顺序）

0. **工作目录校验（第一步）**：`git rev-parse --show-toplevel` → `F:/cloud/luohan-code`，`rev_exit=0`；**校验通过**。起始 HEAD `8f862ab`，`origin/main...HEAD` = 0/0，计划任务 `Ready`。
1. 健康检查：`python .trae/skills/pl5-autonomous-solver/scripts/daily_evidence.py`（只读）。
   - 12-14 日循环（手动补跑）：`last_run 07:56:57` → `last_successful_run 11:51:41`，29/29，失败/超时均为空。
   - `cycle_timing`：total **14086.4s**；training **9165.9s（65.1%）**、evaluation 1026.1s、三次预测验证 **2613.0s**（871.1+869.0+872.9）、deep_strategy 921.3s、reconcile 1.9s、data_fetch 102.9s、send_report 21.0s。
   - 归档：255 期（2026070–2026334），**254/255 reconciled**；内部空洞 10 期均为已知基线；`uncertainty_detail` 8 期（2026327–2026334）。
2. **P2-2（第一优先）**：`r30c_refit_run.py` 重拟合 → 105 期 / 5250 样本；`r30_calibration_eval.py` 概率链路复检（255 样本）；`r31_smooth_iso.py` isotonic 稳定性复核（225 样本）。
3. 顺带修复评估脚本标签泄漏：`r30_calibration_eval.py` 训练行改用**每期自身 actual**（原用当期 actual），其 isotonic 段数字与 `r31` 一致。
4. 日志体检（12-14）：`| ERROR |` = **0**；WARNING 4 条 = M2 影子退化 2 条（一条无效裁决、一条影子臂≡基线）、熔断 1 条（validate_signal 无 edge）、O-35 策略权重被清空 1 条（11:50:08）。
5. 修复：O-35 清空告警附 `caller=函数@文件:行`（原只有「调用方应排查」无法定位）；新增用例。
6. 测试与静态检查：`test_o42_predictor_snapshot_restore + test_no_silent_except` **9 passed**；聚焦回归 **23 passed**；`ruff` 通过；`big_file_gate` PASS；`workdir_boundary` `ok=true`。
7. 文档：分析文档 7.36 + 提交；生成当日报告并提交；DNS 旁路推送。

## 三、测试明细

| 套件 | 命令 | 结果 |
|---|---|---|
| 权重还原 + 静默异常守护 | `pytest tests/unit/test_o42_predictor_snapshot_restore.py tests/unit/test_no_silent_except.py -q` | **9 passed / 0 failed / 0 skipped** |
| 聚焦回归 | `pytest tests/golden/test_fusion_determinism.py tests/test_cross_period_state.py tests/e2e/test_full_pipeline.py -q` | **23 passed / 0 failed / 0 skipped**（928 warnings，130.61s） |
| 全量 unit | 未执行 | 本轮改动仅日志文本与用例；全量耗时约 18 分钟，未纳入本轮 |
| 覆盖率 | 未采集 | 未跑 coverage；棘轮基线 45.15% @ `022b743` 未验证；覆盖率专项由独立任务负责 |

静态检查：`ruff` All checks passed；`big_file_gate` PASS（无增长、无新巨文件）；`workdir_boundary` `{"ok": true, "staged_count": 3, "errors": []}`。

## 四、提交清单与改动摘要

| SHA | 时间（+08:00） | 文件数 | 行数 | 摘要 |
|---|---|---:|---|---|
| `HEAD^` | 见 git log | 3 | +27 / −5 | O-35 清空告警附 caller + 用例 + 分析文档 7.36 |
| `HEAD` | 见 git log | 1 | 新增本文件 | `docs/reports/scheduled_task_bf3b2c9a_2026-12-15.md` |

## 五、关键指标前后对比（含 P2-2 校准矩阵重拟合）

### 5.1 校准矩阵重拟合（00:00:37）

| 指标 | 12-14 | 12-15（本轮） |
|---|---|---|
| 训练期数 / 样本 | 104 / 5200 | **105 / 5250** |
| knots（wan/qian/bai/shi/ge） | 14/8/10/10/12 | **12/8/10/12/13** |
| `diag.ece_top1_cal` | 0.0337 | **0.0324** |
| `diag.joint_mean_q` | 0.3871 | **0.3858** |
| `diag.joint_hit` | 0.2596 | **0.2571** |
| `diag.joint_overconf` | 0.1275 | **0.1286**（>10pp，WARNING 已触发） |

### 5.2 概率链路（walk-forward，51 期 ×5 = 255 样本）

| 口径 | NLL | Brier | ECE(top1) | Top1 | Top3 | Top5 | Top8 |
|---|---|---|---|---|---|---|---|
| base | 2.30636 | 0.90058 | 0.0351 | 12.55% [9.0,17.2] | 33.33% [27.8,39.3] | 54.12% [48.0,60.1] | 82.75% [77.6,86.9] |
| +shrinkage | **2.29957** | 0.89937 | 0.0199 | 同上 | 同上 | 同上 | 同上 |
| +shrinkage+digit | 2.30168 | 0.89977 | **0.0109** | 同上 | 同上 | 同上 | 同上 |
| i.i.d. | — | — | — | 10% | 30% | 50% | 80% |

配对 ΔNLL：`+0.00678±0.02858`、`+0.00468±0.03150`、`-0.00210±0.01154`，均**噪声内**；三口径 Top-k 逐位相同（校准不改排序）。

### 5.3 校准矩阵 OOS（45 期 ×5 = 225；标签修正后）

| 口径 | Brier | ECE | mean_q |
|---|---|---|---|
| raw Top8 概率和 | 0.16692 | 0.0483 | 0.8439 |
| per-digit PAV（现行） | 0.16198 | **0.0195** | 0.8150 |
| quantile20 + PAV | 0.16103 | 0.0239 | 0.8172 |
| quantile10 + PAV | 0.16037 | 0.0404 | 0.8151 |

实测 Top8 命中 79.56%，与 i.i.d. 80% 一致；校准只改善概率口径（ECE），不改命中能力。

### 5.4 O-35 清空告警

| 指标 | 前 | 后 |
|---|---|---|
| 告警内容 | 「调用方应排查为何传 model_weights=None」（无来源） | 追加 **`caller=函数@文件:行`** |
| 判定 / 行为 | 清空并回落动态权重 | 不变（用例锁定 `_strategy_weights is None`） |
| 12-14 出现次数 | 1 次（11:50:08，无法定位） | — |

### 5.5 日循环

| 指标 | 12-13 | 12-14（手动补跑） |
|---|---|---|
| 启动 → 完成 | 01:00:04 → 04:58:08 | **07:56:57 → 11:51:41** |
| total | 14285.4s | **14086.4s** |
| training | 9310.8s（65.2%） | **9165.9s（65.1%）** |
| 三次预测验证 | 2713.0s | **2613.0s** |
| 归档 | 254（253 已对账） | **255（254 已对账）** |
| `uncertainty_detail` | 8 期 | 8 期 |
| 当日 ERROR | 0 | **0** |

## 六、发现的问题、失败原因分类与遗留

### 6.1 P2-2 结论（客户指定第一优先）

| 环节 | 结论 | 理由 |
|---|---|---|
| `probability_shrinkage` | **保持启用** | ECE 0.0351→0.0199；ΔNLL 噪声内；排序不变 |
| `digit_bias_recalibration` | **保持启用（0.25）** | ECE 最优 0.0109；Top-k 与 base 逐位相同 |
| `calibration_matrix` | **保持启用（per-digit PAV）** | Top8 ECE 0.0483→0.0195；分箱平滑更差，不采纳 |
| `cal_top8_all5` | **仅上限参考** | 预测 0.3858 vs 实际 0.2571，过度自信 12.86pp |
| `conformal` | 本轮未评估 | 集合覆盖口径，需单独评估覆盖率/宽度 |

### 6.2 发现的问题

1. **O-35 告警不可定位**：12-14 出现 1 次清空策略权重，告警无调用方信息 → 已补 `caller`。
2. **评估脚本标签泄漏（我方工具）**：`r30_calibration_eval.py` 训练行误用当期 actual → 已修，isotonic 段与 `r31` 对齐。
3. **样本不足**：OOS 45 期，Top1 95% CI [9.0,17.2] 覆盖 10%，不能判定优于 i.i.d.。

### 6.3 失败原因分类

| 类别 | 结果 |
|---|---|
| 代码失败 | 0 |
| 环境失败 | 0（工作目录校验通过；12-14 触发器已在上轮重建并补跑成功） |
| 权限失败 | 0 |
| 超时 | 0（本轮两次评估各约 2 分钟） |
| 数据缺失 | 2026 年早期 raw scores 缺失，OOS 无法扩大；可用 105 期 |

### 6.4 遗留项

1. 待 OOS 期数 ≥380 再判 Top1 显著性；此前不接门控、不调 rank。
2. `conformal`（target 0.85）覆盖率/宽度评估。
3. `enhanced_predictor.py` / `auto_scheduler_v8.py` 两处登记静默点专项处理。
4. 全量 unit 与覆盖率本轮未采集（专项由独立任务负责）。

### 6.5 诚实声明

校准改善的是概率口径（ECE），不是预测能力；Top-k 三口径逐位相同。PL5 近 IID，信号上限仍约 +0.4~0.8pp top1。本轮未改概率数值、排序、权重与门控。

## 七、与云端日循环 PL5_Cloud_DailyCycle 的当日对照

| 检查项 | 结果 | 证据 |
|---|---|---|
| 日循环是否启动（12-15） | **未启动**（截至 00:00，早于 01:00 触发点；看门狗判 `pending`） | `logs/cloud_daily_cycle_history.jsonl`、`cycle_trigger_watchdog.py` |
| 最近一轮是否完成（12-14） | **完成**：07:56:57 → 11:51:41（手动补跑，因计划任务曾丢失），29/29，exit 0，total 14086.4s | history、`logs/cycle_timing.json` |
| 调度状态 | `last_run 2026-12-14T07:56:57`，`last_successful_run 2026-12-14T11:51:41`，`last_run_success=true`，`last_run_success_count=29`，失败/超时空 | `logs/scheduler_v8_status.json` |
| 训练 / 推理 / 预测是否形成 | **全部形成**：training 9165.9s、evaluation 1026.1s、三次预测验证 2613.0s、deep_strategy 921.3s、reconcile 1.9s、send_report 21.0s | `logs/cycle_timing.json` |
| 邮件 / 报告产物（12-14） | `email_2026334.html`（43,128 B，11:50:42）；`supervisor_20261214.md`（5,426 B，11:51:39） | `data/archive/reports/`、`deliverables/supervisory/` |
| 归档对账 | 255 期（2026070–2026334），**254/255 reconciled**（2026334 待对账）；空洞 10 期均为已知基线 | `data/archive/prediction_archive.json` |
| 12-15 产物 | **无**（文件名含 20261215 的产物 0 个） | `deliverables/`、`data/archive/reports/` 扫描 |
| 下次自动触发 | 2026-12-15 01:00（任务 `Ready`，`StartWhenAvailable`） | `Get-ScheduledTaskInfo` |

**P2-2 复现命令**：`python F:\cloud\_sync\r30c_refit_run.py`；`F:\cloud\_sync\r30_calibration_eval.py`；`F:\cloud\_sync\r31_smooth_iso.py`（仓库外只读脚本）。
