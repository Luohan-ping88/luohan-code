# 2026-12-14 定时任务 bf3b2c9a 执行报告

> 唯一工作副本：`F:\cloud\luohan-code`（GitHub `Luohan-ping88/luohan-code`，`main`）。
> 本地 `F:\PL5` 本轮未读取、未修改、未执行任何命令。
> 口径：所有数值来自调度日志 / 测试输出 / git log / 归档与原始分数；缺失项如实标注「未采集 / 无记录」。

## 一、运行摘要

| 项 | 值 | 证据来源 |
|---|---|---|
| 触发时间 | 2026-12-14 00:00:19（+08:00） | `Get-Date` 实测 |
| 完成时间 | 本报告提交时刻（见第四节） | git log |
| 总耗时 | 未采集（运行脚本未打点；首末提交差可作下界） | — |
| 执行状态 | 成功 | 测试 / 提交 / 推送均成功 |

## 二、执行步骤与关键命令（按顺序）

0. **工作目录校验（第一步）**：`git rev-parse --show-toplevel` → `F:/cloud/luohan-code`，`rev_exit=0`；**校验通过**。起始 HEAD `a0de178`，`origin/main...HEAD` = 0/0。
1. 日循环健康检查：`python .trae/skills/pl5-autonomous-solver/scripts/daily_evidence.py`（只读）；12-13 循环 29/29、14285.4s、归档 254 期、ud 8 期。
2. **P2-2（第一优先）**：`r30c_refit_run.py` 重拟合 → 104 期 / 5200 样本；`r30_calibration_eval.py` 概率链路复检（250 样本）；`r31_smooth_iso.py` 复核 isotonic 稳定性。
3. **勘误**：发现 7.32 的 isotonic OOS 数字因分析脚本标签泄漏（训练集误用当期 actual 打标）而失真，按逐期自身 actual 重建并作废旧数字。
4. 日志体检：12-13 `| ERROR |` = 0；WARNING 20 条，其中熔断 `reason` 将「无 edge」写成「验证未通过」，属可观测性误导。
5. 修复：`_apply_breaker` 按 `entry.status` 区分文案；新增/加强 2 处用例。
6. 测试：`test_action_verifier + test_auto_action_phase_wiring` **28 passed**；聚焦回归 **23 passed**；`ruff` 通过；`big_file_gate` PASS；`workdir_boundary` `ok=true`。
7. 文档：分析文档 7.33（含勘误）+ 提交 `09c028f`。
8. 生成本报告并随改动提交、DNS 旁路推送 `main`。

## 三、测试明细

| 套件 | 命令 | 结果 |
|---|---|---|
| 熔断/验证 | `pytest tests/unit/test_action_verifier.py tests/unit/test_auto_action_phase_wiring.py -q` | **28 passed / 0 failed / 0 skipped** |
| 聚焦回归 | `pytest tests/golden/test_fusion_determinism.py tests/test_cross_period_state.py tests/e2e/test_full_pipeline.py -q` | **23 passed / 0 failed / 0 skipped**（927 warnings，132.98s） |
| 全量 unit | 未执行 | 改动限于监督验证文案，全量耗时长；最近完整全量 2026-12-04：3294 passed / 10 failed / 17 skipped（10 项预存无关） |
| 覆盖率 | 未采集 | 未跑 coverage；棘轮基线 45.15% @ `022b743` 未验证 |

静态检查：`ruff` All checks passed；`big_file_gate` PASS；`workdir_boundary` `{"ok": true, "staged_count": 3, "errors": []}`。

## 四、提交清单与改动摘要

| SHA | 时间（+08:00） | 文件数 | 行数 | 摘要 |
|---|---|---:|---|---|
| `09c028f` | 2026-12-14 00:05:47 | 3 | +60 / −2 | 熔断文案区分 + 2 处用例 + 分析文档 7.33（含 P2-2 勘误） |
| 本报告提交 | 见 `git log -1` | 1 | 新增本文件 | `docs/reports/scheduled_task_bf3b2c9a_2026-12-14.md` |

## 五、关键指标前后对比（含 P2-2 校准矩阵重拟合）

### 5.1 校准矩阵重拟合（00:00:28）

| 指标 | 12-13 | 12-14（本轮） |
|---|---|---|
| 训练期数 / 样本 | 103 期 / 5150 | **104 期 / 5200** |
| knots（wan/qian/bai/shi/ge） | 14/8/10/10/13 | **14/8/10/10/12** |
| `meta.diag.joint_mean_q` | 0.3872 | **0.3871** |
| `meta.diag.joint_hit` | 0.2524 | **0.2596** |
| `meta.diag.joint_overconf` | 0.1348 | **0.1275**（>10pp，WARNING 已触发） |
| `ece_top1_cal` | 0.0330 | 0.0337 |

### 5.2 概率链路（walk-forward，50 期 ×5 = 250 样本）

| 口径 | NLL | Brier | ECE(top1) | Top1 | Top3 | Top5 | Top8 |
|---|---|---|---|---|---|---|---|
| base | 2.30772 | 0.90084 | 0.0373 | 12.40% [8.9,17.1] | 33.60% | 51.60% | 84.40% |
| +shrinkage | **2.29966** | 0.89938 | 0.0184 | 12.40% | 33.60% | 51.60% | 84.40% |
| +shrinkage+digit | 2.30107 | 0.89965 | **0.0094** | 12.40% | 33.60% | 51.60% | 84.40% |
| i.i.d. | — | — | — | 10% | 30% | 50% | 80% |

配对 ΔNLL：`+0.00806±0.02908`、`+0.00665±0.03206`、`-0.00142±0.01165`，均噪声内；Top-k 三口径逐位相同。

### 5.3 校准矩阵 OOS（44 期 ×5 = 220；勘误后正确口径）

| 口径 | Brier | NLL(命中) | ECE | mean_q |
|---|---|---|---|---|
| raw Top8 概率和 | 0.16706 | **0.52315** | 0.0492 | 0.8447 |
| per-digit PAV（现行） | 0.16187 | 0.55482 | **0.0199** | 0.8154 |
| quantile20 + PAV | 0.16104 | 0.50130 | 0.0246 | 0.8177 |
| quantile10 + PAV | **0.16035** | **0.49947** | 0.0379 | 0.8157 |

**勘误**：7.32 报出的 isotonic ECE 0.0251（12-14 复跑 0.0883）系分析脚本训练标签泄漏，作废；以本表为准。结论方向不变：per-digit PAV 的 Top8 ECE 优于 raw（0.0492→0.0199），**保持启用**；分箱平滑改善命中 NLL 但 Top8 ECE 更差且有额外超参，**不采纳**。

### 5.4 熔断文案

| 指标 | 前 | 后 |
|---|---|---|
| 无 edge 触发的 reason | 「连续 3 次验证未通过」 | **「连续 3 次动作无效（无 edge/未生效）」** |
| 真实 failed 触发 | 「验证未通过」 | 不变 |
| 判定/阈值/复位 | — | 不变 |

### 5.5 日循环（12-13）

| 指标 | 12-12 | 12-13 |
|---|---|---|
| total | 14782.3s | **14285.4s** |
| training | 9576.8s（64.8%） | **9310.8s（65.2%）** |
| 三次预测验证 | 2752.4s | **2713.0s**（951.8+873.4+887.8） |
| 归档期数 | 253 | **254（2026070–2026333）** |
| reconciled | 252/253 | **253/254** |
| `uncertainty_detail` | 7 期/35 槽 | **8 期/40 槽** |
| 当日 ERROR | 0 | **0** |

## 六、发现的问题、失败原因分类与遗留

### 6.1 P2-2 结论（客户指定第一优先）

| 环节 | 结论 | 理由 |
|---|---|---|
| `probability_shrinkage` | **保持启用** | ECE 0.0373→0.0184；NLL 改善噪声内；排序不变 |
| `digit_bias_recalibration` | **保持启用（0.25）** | ECE 最优 0.0094；Top-k 与 base 逐位相同 |
| `calibration_matrix` | **保持启用（per-digit PAV）** | Top8 ECE 0.0492→0.0199；Brier 改善噪声内 |
| 分箱平滑方案 | **不采纳** | NLL 更好但 Top8 ECE 0.0246/0.0379 更差，且多一个超参 |
| `cal_top8_all5` | **仅上限参考** | 预测 0.3871 vs 实际 0.2596，过度自信 12.75pp；保守用 `cal_top8_min_pos` |
| `conformal` | 本轮未评估 | 集合覆盖口径，需单独评估覆盖率/宽度 |

### 6.2 发现的问题

1. **分析脚本标签泄漏**（我方评估工具）：7.32 的 isotonic 数字失真；已勘误并给出正确口径。
2. **熔断文案误导**（可观测性）：无 edge 被判「验证未通过」，易误判为链路故障；已修复文案并加用例。
3. **样本不足**：OOS 仅 44 期，Top1 95% CI [8.9,17.1] 覆盖 10%，不能判定优于 i.i.d.。

### 6.3 失败原因分类

| 类别 | 结果 |
|---|---|
| 代码失败 | 0（28 + 23 passed） |
| 环境失败 | 0（工作目录校验通过） |
| 权限失败 | 0 |
| 超时 | 0 |
| 数据缺失 | OOS 仅 44 期；102 期之前 raw scores 缺失，无法扩大评估窗 |

### 6.4 遗留项

1. **conformal 覆盖率评估**：target=0.85 的实测覆盖率与集合宽度未做。
2. **样本积累**：待已对账期数 ≥380 再复算 Top1 显著性；此前不接门控、不调 rank。
3. **运行态 untrack**：需先证明全新 clone 可运行。
4. **历史空洞**：10 个均为真实永久丢失，禁止估算回填。

### 6.5 诚实声明

校准改善的是概率口径（ECE），不是预测能力；Top-k 三口径逐位相同，差异均在噪声内。PL5 近 IID，信号上限仍约 +0.4~0.8pp top1。本轮未改概率数值、排序、权重与门控。

## 七、与云端日循环 PL5_Cloud_DailyCycle 的当日对照

| 检查项 | 结果 | 证据 |
|---|---|---|
| 日循环是否启动（12-14） | **未启动**（截至 00:06，无 `start` 记录；历史启动点 01:00，未到点） | `logs/cloud_daily_cycle_history.jsonl` |
| 最近一轮是否完成（12-13） | **完成**：`start` 2026-12-13T01:00:04 → `finish` 2026-12-13T04:58:07，29/29，exit 0，total 14285.4s | 同上、`logs/cycle_timing.json` |
| 调度状态 | `last_run` 2026-12-13T01:00:04，`last_successful_run` 2026-12-13T04:58:07，`last_run_success=true`，`last_run_success_count=29`，失败/超时任务均为空 | `logs/scheduler_v8_status.json` |
| 训练 / 推理 / 预测是否形成 | **全部形成**：training 9310.8s、evaluation 1049.3s、三次预测验证 2713.0s、deep_strategy 935.1s、reconcile 1.6s、send_report 20.2s | `logs/cycle_timing.json` |
| 邮件 / 报告产物（12-13） | `email_2026333.html`（43,253 B，04:57:13）；`supervisor_20261213.md`（5,412 B，04:58:05） | `data/archive/reports/`、`deliverables/supervisory/` |
| 归档对账 | 254 期，2026070–2026333，**253/254 reconciled**（2026333 待对账）；内部空洞 10 期均为已知基线 | `data/archive/prediction_archive.json` |
| 12-14 产物 | **无**（文件名含 20261214 的产物 0 个） | `deliverables/` 扫描 |

**P2-2 复现命令**：`python F:\cloud\_sync\r30c_refit_run.py`；`r30_calibration_eval.py`；`r31_smooth_iso.py`（均为仓库外只读脚本）。

---

## 八、当日追加（07:57）：12-14 未启动根因定位、触发器重建与补跑

**根因（证据）**：12-14 无 `start` 记录、`scheduler_v8_status.json` 停在 12-13、`logs/` 在 01:00 前后零写入；机器未关机（LastBootUpTime 2026-12-13 08:28:02）；`schtasks /Query /TN PL5_Cloud_DailyCycle` 报「找不到指定文件」，`C:\Windows\System32\Tasks` 下无任何 PL5 任务文件（连本地 `PL5_DailyCycle` 也不存在）；无任何常驻进程指向 `run_cloud_daily_cycle.py`。**结论：01:00 触发器在本机已不存在，属于调度层失效，不是流水线/代码故障。** 任务被谁删除、何时删除无证据（Task Scheduler Operational 日志 `IsEnabled=False`）。

**处置（系统级变更，无仓库代码改动）**：

| 时间 | 动作 | 证据 |
|---|---|---|
| 07:56:41 | 重建 `PL5_Cloud_DailyCycle`：每日 01:00、`StartWhenAvailable`、执行上限 8h、RunLevel Highest、工作目录 `F:\cloud\luohan-code` | `Register-ScheduledTask` 返回 OK；`State=Ready`；`NextRunTime=2026-12-15 01:00` |
| 07:56:52 | `Start-ScheduledTask` 手动补跑 12-14 | history 新增 `{"event":"start","started_at":"2026-12-14T07:56:52","pid":12360,"entry":"scripts/run_cloud_daily_cycle.py"}`；任务 `State=Running` |

**预期与核验**：历史单轮约 3.96h，预计 11:50–12:00 完成；本轮为手动补跑，**完成状态、29 任务成败、邮件/报告产物需在结束后复核**（本报告提交时仍在运行，不预判结果）。

**遗留（调度可靠性）**：① 开启 Task Scheduler Operational 日志，保留触发审计；② 健康检查增加硬告警——01:10 仍无 `start` 即判「触发器失效」，不再写成「未到启动点」；③ 排查 PL5 任务消失的环境原因（如系统还原/镜像重建）。

---

## 九、当日追加（08:05）：审计日志开启 + 触发器看门狗落地

| 项 | 结果 | 证据 |
|---|---|---|
| Task Scheduler Operational 日志 | **已开启**（`wevtutil sl ... /e:true` 退出码 0，`IsEnabled=True`，RecordCount=0） | `Get-WinEvent -ListLog` 实测 |
| 触发器看门狗 | 新增 `scripts/guard/cycle_trigger_watchdog.py`（只读；默认 01:00+10 分钟宽限；`trigger_failure` 退出码 3） | CLI 实测 `{"status":"ok","started_at":"2026-12-14T07:56:52","deadline":"2026-12-14T01:10:00"}`，退出码 0 |
| 健康检查集成 | `daily_evidence.py` 新增 `trigger watchdog` 段，输出 status/started_at/deadline | 实跑输出 `status=ok` |
| 单测 | 新增 `tests/unit/test_cycle_trigger_watchdog.py` **8 passed**（已启动/未到点/超时失效/文件缺失/finish 不掩盖/坏行跳过/自定义阈值/CLI 退出码） | pytest 输出 |
| 静态与护栏 | `ruff` All checks passed；`big_file_gate` PASS；`workdir_boundary` ok=true | 本轮命令输出 |

**行为口径变化**：此后「01:10 仍无 start」直接判**触发器失效**（含检查计划任务名的指引），不再写成「未到启动点」；手动补跑产生的当天 `start` 记录会被识别为已启动，不误报。

**影响**：新增只读脚本与测试，未改日循环、模型、概率与门控；补跑仍在运行（`State=Running`）。

---

## 十、当日追加（08:25）：代码质量巡检——静默吞异常治理

**运行状况**：补跑进行中（07:56 启动），12-14 `| ERROR |` = **0**；WARNING 10 条均为既有结构性观察（O-15 thin margin ×5、O-23 copula ramp ×5），无新增异常；归档 254 期、254/254 已对账、ud 8 期。

**修复**：6 处 `except Exception: pass` 改为 `[silent-except]` debug 留痕（`_scheduler_task_handlers`×2、`fusion/ledger`、`_predictor_weight_mixin`、`replay_gate`、`experience_replay`），行为与返回值不变。

**前后对比**：

| 指标 | 前 | 后 |
|---|---|---|
| 裸静默吞异常 | 9 处 | **3 处（全部登记/注释）** |
| 无注释且无登记 | 8 处 | **0 处** |
| 防回归 | 无 | 新增守卫测试 2 项（未登记即失败、白名单有界） |

**验证**：守卫 **2 passed**；相关模块 **173 passed**；聚焦回归 **23 passed**（125.41s）；`ruff` All checks passed；`big_file_gate` PASS；`workdir_boundary` `ok=true`。

**遗留**：`enhanced_predictor.py` / `auto_scheduler_v8.py` 两处静默点因属 big_file_gate 监控巨文件而登记保留，后续专项处理；全量 unit 与覆盖率本轮仍未采集。
