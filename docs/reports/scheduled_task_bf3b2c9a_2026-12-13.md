# 2026-12-13 定时任务 bf3b2c9a 执行报告

> 唯一工作副本：`F:\cloud\luohan-code`（GitHub `Luohan-ping88/luohan-code`，`main`）。
> 本地 `F:\PL5` 本轮未读取、未修改、未执行任何命令。
> 口径：所有数值来自调度日志 / 测试输出 / git log / 归档与原始分数；缺失项如实标注「未采集 / 无记录」。

## 一、运行摘要

| 项 | 值 | 证据来源 |
|---|---|---|
| 触发时间 | 2026-12-13 00:00:22（+08:00） | `Get-Date` 实测 |
| 完成时间 | 本报告提交时刻（见第四节） | git log |
| 总耗时 | 未采集（运行脚本未打点；首末提交差可作下界） | — |
| 执行状态 | 成功 | 测试 / 提交 / 推送均成功 |

## 二、执行步骤与关键命令（按顺序）

0. **工作目录校验（第一步）**：`cd F:\cloud\luohan-code` 后 `git rev-parse --show-toplevel` → `F:/cloud/luohan-code`，`rev_exit=0`；**校验通过**。起始 HEAD `b8e0906`，`origin/main...HEAD` = 0/0。
1. 日循环健康检查：`python .trae/skills/pl5-autonomous-solver/scripts/daily_evidence.py`（只读）。
2. **P2-2（第一优先）**：定位校准环节实现/配置/调用点（`predictor_runtime`、`digit_bias_recalibration`、`calibration_matrix`、`conformal_set_builder`、`calibration_loop`），确认启用状态与样本来源。
3. 执行重拟合：`python F:\cloud\_sync\r30c_refit_run.py` → `refit_default()` 成功，5/5 位置、103 期、5150 样本；记录 before/after meta 与 knots。
4. 统一评估：`r30_calibration_eval.py`（base/shrink/digit 的 NLL/Brier/ECE/Top-k + 配对 ΔNLL）、`r30b_coverage_calib.py`（per-digit vs 期级覆盖校准）、`r30d_joint_coverage.py`（joint isotonic）、`r30e_kappa.py`（滚动 κ）——均为步行前推、无未来泄漏。
5. 代码改进：`refit_default` 增加健康自检 `_diagnostics`，把期级连乘过度自信写入 `meta.diag` 并在 >10pp 时 WARNING；`period_confidence` 文档注明保守口径。
6. 测试：`tests/unit/test_calibration_matrix.py` **20 passed**（新增 1 项诊断用例）；聚焦回归 **23 passed**；`ruff` 通过；`big_file_gate` PASS；`workdir_boundary` `ok=true`。
7. 文档：分析文档 7.32 节 + 队列项 P2-2 完成；提交 `1b0643c`。
8. 生成本报告并随改动提交、DNS 旁路推送 `main`。

## 三、测试明细

| 套件 | 命令 | 结果 |
|---|---|---|
| 校准矩阵 | `pytest tests/unit/test_calibration_matrix.py -q` | **20 passed / 0 failed / 0 skipped** |
| 聚焦回归 | `pytest tests/golden/test_fusion_determinism.py tests/test_cross_period_state.py tests/e2e/test_full_pipeline.py -q` | **23 passed / 0 failed / 0 skipped**（927 warnings，123.34s） |
| 全量 unit | 未执行 | 改动限于校准诊断，全量耗时长；最近一次完整全量 2026-12-04：3294 passed / 10 failed / 17 skipped（10 项预存无关） |
| 覆盖率 | 未采集 | 未跑 coverage；棘轮基线 45.15% @ `022b743` 未验证 |

静态检查：`ruff` All checks passed；`big_file_gate` PASS；`workdir_boundary` `{"ok": true, "staged_count": 3, "errors": []}`。

## 四、提交清单与改动摘要

| SHA | 时间（+08:00） | 文件数 | 行数 | 摘要 |
|---|---|---:|---|---|
| `1b0643c` | 2026-12-13 00:06:58 | 3 | +164 / −2 | 校准重拟合健康自检 + 1 项用例 + 分析文档 7.32 |
| 本报告提交 | 见 `git log -1` | 1 | 新增本文件 | `docs/reports/scheduled_task_bf3b2c9a_2026-12-13.md` |

## 五、关键指标前后对比（含 P2-2 校准矩阵重拟合）

### 5.1 校准矩阵重拟合（2026-12-13 00:04:01）

| 指标 | 重拟合前 | 重拟合后 |
|---|---|---|
| 状态 | ready（12-12 自动重拟合） | ready |
| 训练期数 / 样本 | 103 期 / 5150 | **103 期 / 5150** |
| knots（wan/qian/bai/shi/ge） | 14/8/10/10/13 | **14/8/10/10/13（不变）** |
| `meta.diag` | 无 | `{ece_top1_cal: 0.0330, joint_mean_q: 0.3872, joint_hit: 0.2524, joint_overconf: 0.1348}` |
| 日志 | 无自检 | WARNING「期级 Top8 连乘过度自信 0.1348」 |

### 5.2 概率链路（walk-forward，49 期 ×5 = 245 样本）

| 口径 | NLL | Brier | ECE(top1) | Top1 | Top3 | Top5 | Top8 |
|---|---|---|---|---|---|---|---|
| base | 2.30531 | 0.90029 | 0.0351 | 12.65% [9.1,17.4] | 33.88% | 54.29% | 82.86% |
| +shrinkage | **2.29937** | 0.89932 | 0.0209 | 12.65% | 33.88% | 54.29% | 82.86% |
| +shrinkage+digit | 2.30008 | 0.89946 | **0.0119** | 12.65% | 33.88% | 52.24% | 84.90% |
| i.i.d. 基线 | — | — | — | 10% | 30% | 50% | 80% |

配对 ΔNLL：`base-shrink +0.00594±0.02958`、`base-digit +0.00523±0.03269`、`shrink-digit -0.00071±0.01176`，**均噪声内**。

### 5.3 calibration_matrix（OOS 43 期 ×5 = 215）

| 口径 | Brier | NLL(命中) | ECE | mean_q | 实际命中 |
|---|---|---|---|---|---|
| raw Top8 概率和 | 0.17008 | **0.53033** | 0.0548 | 0.8455 | 79.07% |
| per-digit isotonic | **0.16466** | 0.56243 | **0.0251** | 0.8158 | 79.07% |
| 期级直接校准（per-pos） | 0.19961 | 1.05603 | 0.1240 | 0.7475 | 79.07% |
| 池化校准 | 0.17539 | 0.59783 | 0.0681 | 0.7633 | 79.07% |

### 5.4 期级联合覆盖（新发现）

| 指标 | 全样本（103 期） | OOS（43 期） |
|---|---|---|
| `cal_top8_all5` 均值 | 0.3872 | 0.3617 |
| 实际五位置全中 | 0.2524 | 0.2791 |
| 过度自信 | **+13.48pp** | +8.26pp |
| i.i.d. 参照 0.8⁵ | 0.3277 | — |

滚动 κ 修正 OOS ΔBrier `+0.00535 ± 0.00880`，无改善 → 不做数值修正，仅诊断+告警。

### 5.5 日循环（12-12）

| 指标 | 12-11 | 12-12 |
|---|---|---|
| total | 14959.5s | **14782.3s** |
| training | 9717.7s（65.0%） | **9576.8s（64.8%）** |
| 三次预测验证 | 2836.4s | **2752.4s**（918.2+911.6+922.6） |
| 归档期数 | 252 | **253（2026070–2026332）** |
| reconciled | 251/252 | **252/253** |
| `uncertainty_detail` | 6 期/30 槽 | **7 期/35 槽** |
| 当日 ERROR | 0 | **0** |

## 六、发现的问题、失败原因分类与遗留

### 6.1 P2-2 结论（客户要求明确回答）

| 环节 | 结论 | 理由 |
|---|---|---|
| `probability_shrinkage` | **保持启用** | ECE 0.0351→0.0209；NLL 改善在噪声内；严格单调、排序不变 |
| `digit_bias_recalibration` | **保持启用（strength=0.25）** | ECE 最优 0.0119；Top8 +2.04pp / Top5 −2.05pp 均在噪声内，不宣称增益 |
| `calibration_matrix` | **保持启用** | per-digit Top8 ECE 0.0548→0.0251；但 `cal_top8_all5` 仅作上限参考，保守用 `cal_top8_min_pos` |
| 期级直接/池化校准 | **不采用** | OOS Brier/ECE 均更差（0.1996/0.1240、0.1754/0.0681） |
| `conformal` | **本轮未评估** | 属集合覆盖口径，需单独评估覆盖率与集合宽度；不改配置 |
| `calibration_loop`（温度） | **未接入生产** | 旁路批处理，仅 `scripts/run_calibration_loop.py` 手动触发 |

### 6.2 发现的问题

1. **期级独立连乘过度自信**（正确性/口径）：`cal_top8_all5` 预测 0.3872 vs 实际 0.2524（103 期），Wilson CI 上限约 0.346，预测值落在区间外。已量化入 `meta.diag` 并 WARNING，消费口径改为 `cal_top8_min_pos`。
2. **样本量不足**：可用 raw scores 113 期、已对账且有 fused_probs 103 期；Top1 95% CI [9.1,17.4] 仍覆盖 10%，**不能判定优于 i.i.d.**。

### 6.3 失败原因分类

| 类别 | 结果 |
|---|---|
| 代码失败 | 0（20 + 23 passed） |
| 环境失败 | 0（工作目录校验通过） |
| 权限失败 | 0 |
| 超时 | 0 |
| 数据缺失 | raw scores 仅 113 期；103 期可训练；不足以做 Top1 显著性判定 |

### 6.4 遗留项

1. **conformal 覆盖率评估**：需单独做 target=0.85 的实测覆盖率与集合宽度对比，本轮未做。
2. **样本积累**：待已对账期数 ≥380 后再做 Top1 显著性复算；此前不接门控、不调 rank。
3. **运行态 untrack**：需先证明全新 clone 可运行。
4. **历史空洞**：10 个均为真实永久丢失，禁止估算回填。

### 6.5 诚实声明

校准改善的是概率口径（ECE），**不是预测能力**；Top-k 差异均在噪声内。PL5 近 IID，信号上限仍约 +0.4~0.8pp top1，不对外宣称预测优势。本轮未改概率数值、top-k 排序、推荐号码与门控。

## 七、与云端日循环 PL5_Cloud_DailyCycle 的当日对照

| 检查项 | 结果 | 证据 |
|---|---|---|
| 日循环是否启动（12-13） | **未启动**（截至 00:07，无 `start` 记录；历史启动点 01:00，未到点） | `logs/cloud_daily_cycle_history.jsonl` |
| 最近一轮是否完成（12-12） | **完成**：`start` 2026-12-12T01:00:05 → `finish` 2026-12-12T05:06:25，29/29，exit 0，total 14782.3s | 同上、`logs/cycle_timing.json` |
| 调度状态 | `last_run` 2026-12-12T01:00:05，`last_successful_run` 2026-12-12T05:06:25，`last_run_success=true`，`last_run_success_count=29`，`last_failed_tasks=[]`，`last_timeout_tasks=[]` | `logs/scheduler_v8_status.json` |
| 训练 / 推理 / 预测是否形成 | **全部形成**：training 9576.8s、evaluation 1101.3s、三次预测验证 2752.4s、deep_strategy 957.6s、reconcile 1.9s、send_report 22.0s | `logs/cycle_timing.json` |
| 邮件 / 报告产物（12-12） | `email_2026332.html`（43,069 B，05:05:26）；`supervisor_20261212.md`（5,418 B，05:06:23） | `data/archive/reports/`、`deliverables/supervisory/` |
| 归档对账 | 253 期，2026070–2026332，**252/253 reconciled**（2026332 待对账）；内部空洞 10 期均为已知基线 | `data/archive/prediction_archive.json` |
| 12-13 产物 | **无**（文件名含 20261213 的产物 0 个） | `deliverables/` 扫描 |

**P2-2 复现命令**：`python F:\cloud\_sync\r30_calibration_eval.py`；`r30b_coverage_calib.py`；`r30d_joint_coverage.py`；`r30e_kappa.py`；`r30c_refit_run.py`。
