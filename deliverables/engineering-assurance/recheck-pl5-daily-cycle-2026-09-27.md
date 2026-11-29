# PL5 日循环复检报告（数据末尾期号 2026259 / 预测目标期号 2026260）

**复检时间**：2026-09-27 06:20（自动化 06:00 定时任务）
**周期状态**：⏳ 进行中（非空窗，run #2 恢复运行）
**结论**：第 1–3、7、8 项因主链未结束而 ⏳/只记录；第 4–6 项全部 ✅（日志零致命错误）。**本轮为 interim 报告，待主链结束后下一轮复检闭环。**
**运行身份**：工程保障团队（全权授权：发现问题即修复、有更优方案即升级，红线保留）

---

## 一、8 项核查结论总表

| # | 核查项 | 结论 | 关键证据 |
|---|--------|------|----------|
| 1 | 主链结束状态 | ⏳ 进行中 | `workflow_state.json`: `workflow_status=running`, `cycle_date=2026-09-26`；pipeline PID 10308 存活；日志 `daily_cycle_run_PROD_20260927.log` 活跃写入至 `06:23:58 [全量训练完成]` 之后 |
| 2 | 产出齐全性 | ⏳ 未生成 | `prediction_archive.json` 无 2026260 条目；`data/archive/reports/email_2026260.html` 不存在（周期未完成，时序未到） |
| 3 | 数据新鲜度 B+H 闸门 | ✅ | 数据末尾期号=**2026259**（`pl5_history.txt` 末行 `2026259 2026-09-26 3 7 9 0 2`，=昨日开奖）；预测目标期号=**2026260**（末尾+1）；日志 `L150461` `全量训练完成 (截止期号: 2026259，预测目标期: 2026260)` 二者差恰为 1 ✅ |
| 4 | 错误扫描 | ✅（日志零错误）⚠️+观察 | run#1(`PROD_20260926.log`)+run#2(`PROD_20260927.log`) 均 **0 Traceback/ERROR/CRITICAL/FAILED/Exception**；但 run#1 **静默死亡@23:02:22**（详见第三节异常观察） |
| 5 | 自愈层 | ✅ | guard **PID 12364** + keepalive **PID 11112** 存活；`pl5_guard.log` 持续 `keep-alive alive` + `pipeline alive pid=10308`；`restart_cap.json`={2026-09-27, count **1**}（≤硬上限6）；本窗口 guard ERROR/WARNING=0 |
| 6 | 审计门与告警消费 | ✅ | `pre_cycle_audit_exit.json`: `status=finished, exit_code=0` @22:33:16（GATE_PASS）；`results/pre_cycle_audit_20260926.md` L5 `放行判定: GATE_PASS`；`self_learning_param_changes.jsonl` 近48h `ALERT_PARAM_NOT_PERSISTED`=**0** |
| 7 | 自动修复与升级优化 | ⏸ 只记录（非空闲窗口） | 前置闸门未开：① workflow_state 非 16/16（running）② 进程表有 pipeline PID 10308 → 零修复、零变更 |
| 8 | 观察项处置 | ⏸ 只记录（非空闲窗口） | 同上，主链未结束 → 降级只记录 |

> 说明：第 4 项"日志错误扫描"按 SOP 计 ✅（无 Traceback/ERROR/FAILED）。run#1 静默死亡非日志错误，单列异常观察（第三节），不计入"错误扫描失败"。

---

## 二、白名单只读体检（非空闲窗口，仅观察，零变更）

| 体检项 | 结果 |
|--------|------|
| pkl 可加载 | ok 11 / bad 0 |
| 关键 JSON 解析（`workflow_state/scheduler_v8_status/restart_cap/email_send_lock/scheduler_config_v8`） | 失败 0 / 5 |
| `.tmp_*` 残留（logs/） | 0 |
| `ALERT_PARAM_NOT_PERSISTED` 近48h | 0 |
| 结论 | **全绿，无 a–d 类修复需求**（且非空闲窗口，本就不允许修复） |

---

## 三、异常观察（⚠️ 待空闲窗口根因定位）

### O-22【⚠️ 新发】run#1 静默死亡 + guard 重拉延迟 ~5h45m
- **现象**：run#1 日志 `daily_cycle_run_PROD_20260926.log` 启动 `[22:33:33]`（审计刚过门），**最后写入 `2026-09-26 23:02:22`** 即止于 LightGBM 训练中，无完成标记、无 Traceback/ERROR、内存仅 71%（非 OOM）、guard 日志**无 kill 记录**（最近 kill 记录在 2026-07）。进程在 ~29min 后消失。
- **guard 重拉**：`pl5_guard.log` 04:20–04:47 持续 `pre-cycle audit lock held -> defer pipeline launch`，至 `04:48:21 launched pl5_daily.py pid=10308 ... pipeline restarted (pipeline missing); restart #1`。即从 run#1 死亡(23:02)到 run#2 拉起(04:48) 间隔 **~5h45m**，远超审计放行约定"60s~5min 内拉起主链"。
- **根因推断（待证实，非"可能是"式猜测）**：
  1. run#1 死亡：日志零错误、非 OOM、非 guard-kill → **高度疑似外部 SIGKILL/进程树被回收**（如 Windows 维护、备份、或某 23:02 定时动作）；非代码路径异常。
  2. guard 滞后重拉：run#1 死后其运行锁（`.scheduler_run_lock` 残留 stale pid）未释放，guard 误判"有实例在跑"而 defer；直至 04:48 才确认 pid 死亡并重拉。属 **guard stale-pid TTL 过长** 行为缺陷。
- **影响**：本轮预测产出延后至 ~10:00–12:00（仍远早于 21:25 开奖，无业务风险）；自愈层最终成功恢复（run#2 经 TASK-MUTEX 续跑已完成任务，当前 0 错误）。
- **处置建议（记项，待空闲窗口）**：① 空闲窗口查 Windows 事件日志/Process Monitor 定位 23:02 外部杀进程源；② guard 加"pid 真实存活二次确认 + 死亡即 60s 内重拉"，缩短 stale-pid TTL。

### O-18 观测更新（L2·已实施待验证）
- `system.log` 本周期 TOPK-MARGIN **15 条**（全 dated 09-27），**全部 `margin<1e-3`**（判据正确、较旧代码 8830 条降 -99.8% ✅），但**超过 ≤10 目标**；样本见 `period=None pos=shi k=8 margin=9.280e-04` 等。
- **疑因**：去重键 `(period,pos,k)` 中 `period` 在生产调用恒为 `None` → 跨多次预测调用不去重，每条 `(pos,k)` 各发一次。
- **待办**：周期结束后复核终值；若仍 >10，改 `(pos,k)` 全局去重或加"预测阶段"维度。

### O-19 观测更新（L0）
- `system.log` 体积 **2.6MB**（上轮 7.2MB，阈值 10MB）→ **显著回落 ✅**，与 O-18 降噪一致。

### O-20 / O-5 待验证（周期未完成，暂不可证）
- O-20（`all_success` 闸门修复）：本轮摘要未生成 → 下轮必查"N/N 成功"是否如实、O-20 未误报失败。
- O-5（方案A 窗口5→3）：本轮因恢复续跑、耗时不可比 → 下轮必查连续 2 轮 ~6h。

---

## 四、自动修复与升级台账（第 7 条）

| 动作 | 类型 | 前置闸门 | 结果 |
|------|------|----------|------|
| （无） | — | ①workflow_state 非16/16 ②pipeline 存活 → 闸门未开 | **只记录，零修复零变更** |

> 红线守护：未篡改开奖/预测数据、未删 backups/、未 git push、未在 21:55 窗口动审计文件、未动 guard/keepalive/审计进程、未弱化 contract-lock。

---

## 五、行动清单（按优先级）

| # | 行动 | 负责 | 紧急度 | 预期 |
|---|------|------|--------|------|
| 1 | 空闲窗口定位 run#1 静默死亡根因（23:02 外部 SIGKILL/锁残留），Process Monitor + Windows 事件日志 | 工程保障 | P1 | 下次空闲窗口 |
| 2 | guard 缩短 stale-pid TTL：pid 死亡即 60s 内重拉（替代 ~5h45m defer） | 工程保障 | P1 | 下一空闲窗口改 .py，22:00 生效 |
| 3 | O-18 去重键增强（period=None 致跨调用不去重，本周期15>10） | 工程保障 | P2 | 周期终值复核后 |
| 4 | 次日 06:00 复检闭环：run#2 16/16、产出2026260齐全、O-20/O-5 验证 | 自动化 | P3 | 2026-09-28 |

---

## 六、数据来源索引
- 主链日志：`F:/PL5/logs/daily_cycle_run_PROD_20260927.log`（run#2, 165668 行）、`daily_cycle_run_PROD_20260926.log`（run#1, 6773 行, 止于 23:02:22）
- 状态：`F:/PL5/logs/workflow_state.json`、`F:/PL5/logs/restart_cap.json`、`F:/PL5/logs/.scheduler_run_lock`
- 数据：`F:/PL5/data/raw/pl5_history.txt`（末行 2026259）
- 审计：`F:/PL5/logs/pre_cycle_audit_exit.json`、`F:/PL5/results/pre_cycle_audit_20260926.md`、`F:/PL5/logs/pre_cycle_audit_run_20260926.log`
- 自愈：`F:/PL5/logs/pl5_guard.log`、`F:/PL5/monitor/pl5_guard.py`(12364)、`F:/PL5/monitor/pl5_keepalive.py`(11112)
- 告警：`F:/PL5/logs/self_learning_param_changes.jsonl`（近48h ALERT=0）
- 打点：`F:/PL5/logs/system.log`（2.6MB, TOPK-MARGIN 15）

> 本报告由工程保障团队 AI 协作生成（无人值守自动化），关键决策请由人类工程负责人复核。
