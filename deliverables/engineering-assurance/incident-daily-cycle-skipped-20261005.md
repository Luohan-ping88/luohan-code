# PL5 日循环「15 个任务 SKIPPED」事故分诊与根因报告

**日期**：2026-10-05
**工作流**：工作流 3 · 事故响应
**参与成员**：Rex（SRE 工程师）/ Cody（代码审查师）/ 主理人甄宇航（独立复核与汇编）
**触发**：用户报「检查任务为什么执行失败了」（未指名具体对象，团队按证据最强面自主定向下钻）

---

## 📌 TL;DR（执行摘要）

- **这是假警报，不是故障**：2026-10-04 22:47 → 10-05 04:54 的日循环，**20 个任务全部真实执行并成功**，2026264 预测有效产出、已归档、邮件已发送。
- 汇总表里的 **15 条 `SKIPPED` 是标签语义缺陷**，不是任务缺失：系统存在「回调链执行体 + 主链执行体」双轨，回调链先跑完全部任务，主链随后追上、发现已完成即标记为跳过。
- **本轮现象评级 SEV4（无实际影响）**，不阻塞今晚 21:55 的日循环。
- ⬆️ **独立立项 SEV3（Cody 交叉复核追出，主理人已逐条实测复核）**：`task_slot_timeout` 被计为成功后会刷写 `last_successful_run`，进而让 **L1 guard / L2 sentinel 判定"本周期已完成"而整晚不再重拉** —— 零 ERROR、事后从 `scheduler_v8_status.json` 完全看不出来。**本轮未触发**（历史 `grep -c "槽位超时|无处理器"` = 0）。
- **用户所指的「任务执行失败」不在 PL5 主链**：主链全绿。今日 06:20 的 WorkBuddy 侧复检自动化在磁盘上**零执行痕迹**，才是真正的失败对象。

---

## 🎯 核心结论卡片

| 项目 | 内容 |
|------|------|
| 整体评级 | 🟡 有条件通过（生产健康；可观测性/告警语义待修） |
| 阻塞项数量 | 0 |
| 严重度分布 | 🔴0 / 🟠0 / 🟡2（①本轮标签语义 SEV4 ②缺陷 A「超时计成功压制自愈层」**SEV3·独立立项**）/ 🟢2（可观测性、自动化配置） |
| 关键行动项 | 7 条 |
| 建议下一步 | ① 确认 06:20 复检自动化的失败原因 ② **零行为变更止血：task_results 带 reason + 超时单独入 failed 列表** ③ 修 SKIPPED 标签语义 |

---

## 1️⃣ 事故时间线（精简版）

| 时间 | 事件 | 证据 |
|------|------|------|
| 10-04 22:20:26 | 主调度器启动；`_build_task_map` 报 `task_reconcile_archive` 未注册 | `system.log.1` ERROR |
| 10-04 22:25:21 | `[RUN-LOCK]` 判定 OS 锁为崩溃残留并清理（age=24.0h / 2.0h）；另 2 条「连续异常达阈值 → 降级放行，⚠本次未真正持锁」 | `system.log.1` ERROR/WARNING |
| 10-04 22:46:33 | 审计门 `pre_cycle_audit_exit.json` = `finished / exit_code 0`（GATE_PASS） | `logs/pre_cycle_audit_exit.json` |
| 10-04 22:47:29 | `执行单次完整流程 (run_full_pipeline)` 启动；`logs/daily_cycle_run_PROD_20261004.log:38` | 日志行 38 |
| 10-04 22:47:30 | `data_fetch` 成功（7738 条） | 日志行 67 |
| 10-04 22:47:31 → 23:32:29 | `evaluation`（回调链执行） | `workflow_state.json` |
| 10-04 22:47:33 | 回调链启动：`[智能依赖编排] 立即执行任务: 1-evaluation` | 日志行 165 |
| 10-04 23:32:29 → 10-05 00:01:52 | `optimization` | `workflow_state.json` |
| 10-05 00:01:53 → 00:32:39 | **`training` 真实执行 1846s**，`training_status: SUCCESS` | `workflow_state.json` + 报告 `training_info` |
| 10-05 00:32:39 → 00:33:48 | `self_evolve` | `workflow_state.json` |
| 10-05 00:34:20 → 02:29:45 | 三次预测验证（first/second/third） | `workflow_state.json` |
| 10-05 02:29:46 → 04:10:27 | `deep_strategy_optimization` | `workflow_state.json` |
| 10-05 04:10:28 → 04:51:38 | `prediction_preview` | `workflow_state.json` |
| 10-05 04:51:38 → 04:52:11 | **`final_prediction` 真实执行** | 日志行 245944-245952 |
| 10-05 04:52:45 → 04:53:17 | `pre_sale_prediction` | `workflow_state.json` |
| 10-05 04:53:17 → 04:53:53 | `send_report` 成功，`email_sent: True` | 报告 `send_result` |
| 10-05 04:53:52 → 04:54:01 | research_sweep / signal_gate_sweep / horizon_drift_sweep | `workflow_state.json` |
| **10-05 04:54:02** | 主链追上，输出 `完整流程执行完毕: 20/20 成功`（含 15 条 SKIPPED） | 日志行 246474 |
| 10-05 06:15 之后 | 磁盘上除 `pl5_guard.log`/`system.log` 心跳外**无任何写入** | `find -newermt` 实测 |

---

## 2️⃣ 影响范围

| 维度 | 结论 | 判据 |
|------|------|------|
| 2026264 预测是否真实产出 | ✅ 是 | `prediction_archive.json` 含 `2026264`，`source=email`（P1 前置归档后覆盖为 email，符合 O-25 预期） |
| 是否用了过期模型/数据 | ❌ 否 | `training` 真实执行 1846.8s，`data_count=7738`，`latest_period=2026263` |
| 每位置 8 号概率与 ΣP | ✅ 正常 | ΣP = 0.8205 / 0.8313 / 0.8335 / 0.8444 / 0.8325，全部落在 0.81–0.86 |
| final 与 pre_sale 一致性 | ✅ 5/5 位一致 | `health/determinism_check.json` `match=true` |
| 邮件报告 | ✅ 已生成 | `data/archive/reports/email_2026264.html`（04:53） |
| 台账连续性 | ✅ | 断号恒 5 期（2026190/2026202/2026203/2026224/2026233）、**落后=无**；`exit=1` 是常态基线非故障 |
| 自愈层 | ✅ | guard 10492、keepalive 9508 存活，心跳 60s 节奏正常 |
| 今晚 21:55 日循环 | ✅ 不阻塞 | 无代码改动、无状态污染、审计门锁已释放 |

---

## 3️⃣ SEV 评级

### 3.1 本轮现象 —— **SEV4**（无实际影响 / 可观测性缺陷）

- 无数据丢失、无预测缺失、无资金/业务影响、无需回滚。
- 升级条件：某日 `workflow_state.tasks[*].status != completed` 与汇总 `20/20` 同时出现。

### 3.2 缺陷 A（`task_slot_timeout` 洗白 → 压制自愈层）—— ⬆️ **SEV3，独立立项**

**这不是「日志难看」，是一条完整的静默失效链**（主理人逐行实测复核，全部属实）：

| 步骤 | 代码位置 | 实测内容 |
|---|---|---|
| ① 槽位等待超时 → 记成功 | `auto_scheduler_v8.py:5024-5029` | `if not _task_slot_wait(task_name, timeout_sec=21600, poll_sec=10.0):` … `results[task_name] = {"status": "SKIPPED", "reason": "task_slot_timeout"}` + `continue`（**不再回头复查**） |
| ② SKIPPED 一律计入成功分子 | `:5138-5145` | `_counted_as_done(r): return r.get("status") in ("SUCCESS","SUCCESS_WITH_WARNING","SKIPPED")` —— **不看 reason** |
| ③ 于是 `all_success=True` → 刷写成功时间戳 | `:5152-5156` | `all_success = total_executed > 0 and success_count == total_executed` … `if all_success: self.current_status["last_successful_run"] = now_utc8().isoformat()` |
| ④ 自愈层只读该时间戳判「本周期已完成」 | `monitor/pl5_proc_utils.py:225-253` | `def today_cycle_done(status_path, now=None)` → `ts = data.get("last_successful_run")`（**唯一输入**） |
| ⑤ L1 不再重拉 | `monitor/pl5_guard.py:337-339` | `if today_cycle_done(STATUS): log.info("today's cycle already succeeded -> skip restart"); return` |
| ⑥ L2 不再重拉 | `monitor/cycle_sentinel.py:178-180` | `if today_cycle_done(STATUS): log.info("pipeline not running, but today's cycle already succeeded -> nothing to do"); return 0` |
| ⑦ 事后不可发现 | `:5171` | `"task_results": {k: v["status"] for k, v in results.items()}` —— **只输出 status，`reason` 被丢弃**；`scheduler_v8_status.json` 呈现 `last_run_success=true / last_failed_tasks=[] / 20/20` |

> ⑤⑥ 的日志文本与今日 `logs/system.log` 中每 5 分钟重复出现的两条心跳**逐字吻合**（`today's cycle already succeeded -> skip restart` / `pipeline not running, but today's cycle already succeeded -> nothing to do`），证明这两条判定此刻正在生效。

**触发条件并非理论值** —— 代码注释自认可达：
```
auto_scheduler_v8.py:5020-5022
  # 【2026-09-02 P1修复】抢占本任务槽位。… 避免 deep_strategy_optimization 等重任务
  # 被同时跑两遍（实测步骤9 耗时 9.63h 主因之一）。
```
`9.63h > _task_slot_wait(timeout_sec=21600)` 的 **6h 阈值**。本轮 `deep_strategy_optimization` 仅跑 1h41m（02:29:46→04:10:27）才侥幸未触发。

**另两条触发方式**：
- 超时后 `continue` 且永不二次对账 → 若回调线程最终 `fail_task` 置 FAILED，`:5157` 的 `failed_tasks` 只收 `status == "FAILED"`（而该任务已被写成 SKIPPED）→ **真失败被完整吞掉、不可事后发现**。
- 回调线程挂死持槽不释放 → 主链空等 6h×N（20 任务最坏 120h），每超时一个洗白一个。

**历史实测**：全 `logs/` 目录 `grep -c "槽位超时|无处理器"` = **0**，缺陷 A 从未触发过。

**为何仍不阻塞今晚**：本轮 A 触发 0 次、全轮 `FAILED` 计数 0、20/20 真跑成功、`workflow_state` 20/20 completed。应在 `deep_strategy_optimization` 耗时回升到 6h 量级前修掉。

**Cody 另追的同类路径 `no handler`（`:5048-5052`）—— 判定为可排除**：`_get_task_handler`（`:4215-4219`）+ 启动自检（`:565-570`）会对 `custom_tasks` 缺失处理器直接 `raise RuntimeError` 禁止启动，生产中不可达。**不据此上调评级**。

---

## 4️⃣ 根因（5 Why）

1. **Why 汇总表出现 15 条 SKIPPED？** 主链在 04:54:02 逐个检查任务时，发现 `workflow_state` 中这些任务已是 `completed`，走了「续跑」分支。
2. **Why 这些任务已经 completed？** 22:47:33 主链 `data_fetch` 完成后，`_on_task_completed` 回调立即触发「智能依赖编排」，在**同一进程内**把整条链（evaluation → … → send_report）跑完了。回调链是真正的执行体。
3. **Why 主链还要再走一遍？** 主链的 while 循环此时仍持有旧的 `pending` 任务视图，它继续遍历、判定、记 `SKIPPED`，最后用 `len(results)=20` 报「20/20 成功」。**分母是任务总数，不是成功数**——所以「20/20」这个数字本身就误导。
4. **Why 两个执行体会并存？** 设计上「依赖编排」与「主循环调度」职责重叠，缺少单一执行权威（single execution authority），也没有「本轮是否已由回调链完成」的显式标记。
5. **Why 没人早点发现？** 因为 `results[t]='SKIPPED'` 与 `'SUCCESS'` 都被计入 `success_count`，告警只看 `failed` 列表为空；同时 04:54 的汇总把「跳过」和「成功」混排输出，肉眼极易误读为「只有 5 个任务真跑了」。

**Cody（代码审查师）判定**：属 **D 类缺陷（汇总统计口径/标签语义）**，非 A（跨日周期键错）、非 B（状态残留）、非 C（多进程并发）。关键佐证：`workflow_state.cycle_date = "2026-10-04"` 与 `start_time` 同日，跨日周期键无缺陷；`send_report` 的 `OPERATION_SUCCESS` 与 `SKIPPED` 相隔仅 1 秒，同进程同线程特征明确。

**Rex（SRE）补充的关键代码路径**：
- `auto_scheduler_v8.py:117` `_on_task_completed(self, task_name, success, result, ...)` → 每任务完成时触发依赖编排
- `auto_scheduler_v8.py:145/150` `if self.continuous_mode and self.dependency_manager:` → `self.dependency_manager.on_task_complete(task_name)` → `智能依赖编排` 内联执行
- `auto_scheduler_v8.py:5003-5014`（续跑分支）/ `:5031-5045`（TASK-MUTEX 分支） ← **本文现象的赋值点（主理人 10-05 实测行号）**

> ⛔ **行号复核结论（10-05 主理人实测，推翻 Rex 三条源码定位中的两条）**
> | Rex 报告位置 | 实测结果 | 判定 |
> |---|---|---|
> | `slot_duration:3262-3265`（"另一条同类超时路径"） | `slot_duration` 在 `src/ monitor/ scripts/` **全仓零命中**；3262 行实为 `training_info` 落盘 | ❌ **不存在，撤销** |
> | `:2479-2487` 4h 硬上限 `slot_duration = min(14400, T/4)` | `14400` 全仓零命中；2479-2487 实为 `incremental_training` 函数开头 | ❌ **不存在，撤销** |
> | `SKIPPED 赋值:3713-3715` | 3713-3715 实为 `task_research_sweep` docstring | ❌ 行号失效，真值见上 |
> ⇒ **超时路径只有缺陷 A 一条**（`:5024-5029`），无需"合并核实是否同源"，也不存在"只修一条留半截"的风险。
> **纪律复证**：子代理给出的 `file:line` 必须由主理人实测复核后方可写入结论 —— 本期 3 条定位中 3 条失效（含 1 条被我上一轮直接采信写进报告）。

---

## 5️⃣ 「任务执行失败」到底指什么（归属判定）

主链全绿，所以用户看到的失败**不在 PL5 系统内**。按证据排序：

| 候选 | 证据 | 判定 |
|------|------|------|
| **WorkBuddy 侧 06:20 复检自动化** | ① 06:15 后全盘零写入（`find -newermt` 仅命中 2 个心跳日志）② 今日无 `deliverables/engineering-assurance/recheck-*.md` 产出 ③ `.workbuddy/memory/automations/63f247f2…/memory.md` mtime 仍停在 **09-14**（prompt 第 9 条要求每轮追加执行摘要） | 🔴 **最可能的失败对象** |
| 休市期强化三班（07:00 / 23:00 / 03:00） | `validFrom=2026-09-30`、`validUntil=2026-10-03`，**均已过期**，今日不会触发 | 🟢 排除（但配置应清理） |
| PL5 主链日循环 | 20/20 真实执行，见第 2 节 | 🟢 排除 |
| 21:55 日循环自动执行自动化 | 10-04 22:46:33 审计门 GATE_PASS，主链正常启动 | 🟢 排除 |

**补充线索（待应用侧确认）**：06:20 复检的 prompt 以 `@skill:oracle @skill:grill-me @skill:github` 开头，其中 `oracle` 依赖 `npx -y @steipete/oracle`，实测本机 **oracle CLI 未安装**（`which oracle` → NOT FOUND，全局 npm 仅 slidep/corepack/npm）。若自动化启动阶段尝试解析/拉取该 CLI 且网络受限，会在第一步就中断，且不产生任何磁盘痕迹——与观测完全吻合。

---

## 6️⃣ 主理人独立复核（trust-but-verify，未采信任何单方结论）

| 项 | 我的实测 | 结果 |
|---|---|---|
| SKIPPED 计数 | `grep -o "↷ [a-z_]*:"` 逐条去重 = **15 条**；SUCCESS 5 条（data_fetch / continuous_review / research_sweep / signal_gate_sweep / horizon_drift_sweep） | ✅ 采信 Cody 的 15 条，**纠正我先前口算的 16 条** |
| 回调链规模 | `grep -c "\[智能依赖编排\] 立即执行任务"` = **15**；`grep -c "执行成功"` = 16；`grep -c "PL5 V10.3 自动调度器"` = **1**（单进程单实例） | ✅ 与双轨结论一致，排除多进程并发 |
| 任务真实起止 | `workflow_state.json` 20/20 `status=completed`，均有非空 start/end，时间轴首尾相接无空洞 | ✅ |
| **O-31 关闭验证** | `logs/system.log.1:25938` → `2026-10-04 22:49:44 \| INFO \| structural_break_monitor \| [O-29][PATTERN-SCAN] 形态耗散扫描完成: consensus_breakout=True 扫描位置=2 触发=0 []` | ✅ **O-31 可关闭**（休市后首个主链窗口即落盘，此前两轮因无主链无法验证）。注意本周期日志已轮转至 `system.log.1`（04:41 轮转），查本周期告警须扫 `.1` |
| 参数持久化告警 | `self_learning_param_changes.jsonl` 77 行，`ALERT_PARAM_NOT_PERSISTED` = **0** | ✅ |
| 本周期致命错误 | `daily_cycle_run_PROD_20261004.log`：`Traceback`=0、`[ERROR]`=0、`[CRITICAL]`=0 | ✅ |
| ~~启动前异常（新发现）~~ | `system.log.1` 22:22:28 / 22:25:21：`task_reconcile_archive` 未注册（×4）；`[RUN-LOCK]` 连续异常降级放行（×2） | ✅ **10-05 复核：两条均证伪 / 已自愈，详见第 9 节** |

---

## ✅ 行动清单（按优先级）

| # | 行动 | 负责角色 | 紧急度 | 预期完成 |
|---|------|---------|--------|---------|
| 1 | **查清 06:20 复检自动化的失败原因**：读应用侧任务运行记录；若为 `@skill:oracle` 解析失败，从 prompt 头部移除该 skill 引用或改为可选 | 主理人 + 用户确认 | P0 | ✅ **已修（10-05 07:3x）**：prompt 头部移除 `@skill:oracle`（本机 CLI 未安装，全局 npm 仅 slidep/corepack/npm）；同步补三条实测判据（SKIPPED 三态、日志轮转、自愈层 `last_timeout_tasks` 自洽）。次日 06:20 已正常排期 |
| 2 | 🩹**止血（零行为变更）**：`task_results` 带上 `reason`；`task_slot_timeout` 单独计入 `last_failed_tasks`，但**保留其计入 `success_count`** → guard/sentinel 行为完全不变，人工一眼可见 | Cody | P1 | ✅ **已完成（10-05 07:0x）** |
| 3 | **根治 A**：`task_slot_timeout` 不得再计入 `_counted_as_done`（按 reason 分流），使其能阻断 `all_success` → 不再刷写 `last_successful_run` → 自愈层恢复重拉能力。⚠️ **与重启配额有交互**（`pl5_guard.py:343` `MAX_RESTARTS`） | Cody + Rex | P1 | ✅ **已落地为默认关闭开关**（10-05 commit `00b73ca`）；**10-05 08:00 决策：维持 `=0` 先观察一轮**（用户确认，见第 11 节；生产环境无该变量、代码默认 0 ⇒ 确定关闭态） |
| 4 | 修 `:5003-5014` / `:5031-5045`（原报告误写 3713-3715）与汇总输出：区分「本轮真实执行 / 回调链已完成 / 真跳过」三态；`20/20` 改为「执行 X / 复用 Y / 跳过 Z」 | Cody | P1 | ✅ **已落地（10-05）**：`:5009-5017` 续跑文案更正；`:5193-5200` `task_results` 带 reason；汇总改四段式（commit `a933718` + `00b73ca`）。`:5031-5045` TASK-MUTEX 文案「另一执行体」经复核**属实**（回调线程确实在另一线程），仅日志措辞，不改 |
| 5 | ~~排查启动期 `task_reconcile_archive` 未注册 + `[RUN-LOCK]` 降级放行并发风险~~ | — | P2 | ✅ **已排查结案（10-05 07:2x，详见第 9 节）：两条均证伪/已自愈** |
| 6 | 清理三个已过期（validUntil=2026-10-03）的休市期强化自动化，避免配置债；`holiday_optimize_runner` 队列剩余 B-03 / E-01 转入常态队列或显式关闭 | 主理人 | P2 | ✅ **已完成（10-05 07:4x）**：5 个已失效自动化全部 **PAUSED**（非 DELETE，可逆）；队列收口 **10/11 done**（E-01 补登记结案，冻结期收口实锤），**B-03 → deferred** 转常态排期 |
| 7 | 将「本周期日志可能已轮转至 `system.log.1`」写入 06:20 复检 prompt（第 4 条错误扫描） | 主理人 | P3 | ✅ **已完成（10-05 07:3x）**：已写入复检 prompt 第 4 条 |
| 8 | **（本批新增）验证脚本日志隔离**：`scripts/test_run_lock_hardening.py` 的探针告警经模块级 logger 落进生产 `system.log`（实测 77 条），与生产路径混淆 | 主理人 | P2 | ✅ **已修并验证（10-05 07:5x）**：改用 `NullHandler` 隔离 logger + `finally` 还原；**41 PASS / 0 FAIL**，跑前后 `system.log` 行数不变、`RUN-LOCK` 新增 0、无锁文件残留 |

---

## ⚠️ 待完善 / 已知局限

- 无法直接读取 WorkBuddy 自动化的运行历史与失败原因，第 5 节的归属判定基于**间接证据**（零磁盘痕迹 + memory 未追加 + oracle CLI 缺失），需应用侧日志确认。
- ~~存在两条疑似同类的超时路径~~ → **已复核撤销**：`slot_duration` / `14400` 全仓零命中，超时路径仅缺陷 A 一条（见第 4 节行号复核表）。
- 止血项（第 2 项）已实施并通过三件套，第 3 项（根治 A）待下一窗口，详见第 8 节。
- 本次止血**未跑定向 pytest**：改动面为 `run_full_pipeline` 尾部的纯记账/日志块，无对应单测文件（`grep -rln "task_results\|last_timeout_tasks" tests/` 零命中）。验证以 `py_compile` + `pre_deploy_smoke.py` exit 0 + 隔离逻辑反例演练替代，属已知验证缺口。
- 行动第 3 项（根治 A）**与 guard 重启配额 `MAX_RESTARTS` 存在交互**：若任务只是慢而非坏，改为阻断 `all_success` 后会频繁触发重拉，可能白耗配额甚至撞日上限。必须先做第 2 项止血并观察一轮再决定。
- 未验证 `dependency_manager.on_task_complete` 在失败/重试分支下的行为（本轮全成功，无反例）。
- O-31 虽已验证落盘，但仅 1 个周期样本，建议连续 3 轮确认「每轮必现」后再正式关闭。

---

## 8️⃣ 止血实施记录（2026-10-05 07:0x，行动清单第 2 项）

**唯一改动文件**：`src/app/auto_scheduler_v8.py`（+41 / -3，纯记账与日志，无控制流变更）

| # | 位置（改后行号） | 改动 | 行为影响 |
|---|---|---|---|
| 1 | `:5009-5017` | 续跑日志文案「上一轮已完成（当前周期）」→「本周期已由智能依赖编排回调链完成」；加注释说明 `get_task_status()` 无周期维度 | 仅文本 |
| 2 | `:5164-5180` | 新增 `timeout_tasks` 提取；`failed_tasks = failed_tasks + timeout_tasks`；新增状态字段 `last_timeout_tasks` | **仍计入 `success_count`** ⇒ `all_success` / `last_successful_run` / guard / sentinel **零变更** |
| 3 | `:5193-5200` | `task_results` 输出带 `reason`，格式 `"STATUS:reason"`（无 reason 时为裸 status，保 `grep 'SKIPPED'` 口径） | 仅日志 |
| 4 | `:5209-5229` | 逐任务日志附加 `(reason)`；有 timeout 时补一条 `logger.error("[TASK-TIMEOUT] …")` | 仅日志（新增 ERROR 级硬证据） |
| 5 | `:5136-5143` | 更正 `_counted_as_done` 上方注释：原「SKIPPED 一律良性」不成立，标注 `task_slot_timeout` 例外 | 仅注释 |

**零行为变更的证明**：本轮 `timeout_tasks = []` ⇒ `last_failed_tasks` 仍为 `[]`，与 HEAD 输出逐字一致；`success_count` 计算式未触碰。

**验证三件套**
| 项 | 结果 |
|---|---|
| `py_compile` | ✅ OK |
| `pre_deploy_smoke.py` | ✅ exit 0（生产 pkl 兼容 / O-30 零影响 / 形态检测 / 阻尼收缩 / selection_bias 全绿） |
| `ruff check`（项目配置，非 `--isolated`） | ✅ 4 条全部落在 `:50 / :5632 / :5740 / :7719`，**改动区 5009–5230 零增量** |
| 隔离反例演练 | ✅ 构造含 `task_slot_timeout` 的 results → `last_failed_tasks=['training','deep_strategy_optimization']`、`last_timeout_tasks=['deep_strategy_optimization']`、`task_results` 带 reason；本轮无 timeout 时对账 `last_failed_tasks=[]` |

**已知取舍**：`no handler` 路径**未**纳入记账 —— Cody 已证其生产不可达（`_get_task_handler` + 启动自检 `:565-570` 会 `raise RuntimeError` 禁止启动）。

**生效时点**：改 `.py`，下一周期 21:55 后随新进程加载生效；常驻的 guard/keepalive 仍跑旧代码，**无需重启**。

---

## 9️⃣ 排查结案：两条启动前异常（2026-10-05 07:2x）

| 项 | 复核方法 | 实测结果 | 结论 |
|---|---|---|---|
| **`task_reconcile_archive` 未注册（×4）** | `grep -c "无处理器" <当轮日志>`；`grep -rn "task_reconcile_archive" src/` | 日志计数 **0**；代码侧定义完备（`def task_reconcile_archive` `:4001`，`task_map` 注册 `:500`，`task_order` 三处 `:361/404/476`）；本轮 `reconcile_archive` 有真实执行窗口 22:47:30.270→22:47:30.961 且 `status=completed` | ❌ **误报，撤销** |
| **`[RUN-LOCK]` 降级放行（×2）** | 抓 `system.log.1:25066-25071` 原文；`grep -rn "_on_run_lock_error"` 全仓 | 原文 stage=**「测试」**、异常对象为字符串 `x`；生产路径 stage 只有 **「加锁」（`:1031`）** 与 **「解析锁」（`:1107`）** 两种 ⇒ 调用者是 `scripts/test_run_lock_hardening.py:189/196/201/206/220` 的**验证探针**，非生产 | ❌ **非生产故障** |
| └ 连带风险：探针污染生产 | 查 `_run_lock_failcount_path()`（`:881-885`）；`grep -n "LOGS_DIR" src/app/auto_scheduler_v8.py:53`；`ls logs/.scheduler_run_lock*` | ⚠️ **主理人上一轮结论有误，此处更正**：`LOGS_DIR` 由 `:53 from src.core.config import LOGS_DIR` 导入，测试脚本 `:61 mod.LOGS_DIR = logs` 替换的是**模块全局名**，`_run_lock_failcount_path()` 函数体内查的正是这个全局 ⇒ **monkeypatch 生效，计数写在 tmp 目录，未污染生产**（`logs/.scheduler_run_lock*` 当前不存在）。**真实污染只有日志**：模块级 logger 属 `PL5` 命名空间、挂生产 `logs/system.log`（INFO 级落盘），且**不走 LOGS_DIR** ⇒ 探针告警实打实写进生产日志。实测分布 `system.log.1`：**09-27 / 09-28 / 09-29 各 15 条 + 10-04 32 条 = 77 条**（非"仅 10-04 一次"） | 🟡 **P2 技术债 → ✅ 本批已修**（见第 10 节） |

**根治 A 落地形态（本批追加，commit `00b73ca`）**：不做「阻断 or 不阻断」的二选一，改为**默认关闭的环境变量开关** `PL5_TASK_TIMEOUT_BLOCKS_SUCCESS`：

| 开关 | 正常轮（无超时） | 超时轮（DSO 6h 未执行） |
|---|---|---|
| `=0`（默认） | `success/total = 5/5`，`all_success=True` —— **与 HEAD 逐字一致** | `6/6`，`all_success=True` → 刷写 `last_successful_run`（历史行为，但已有 `[TASK-TIMEOUT]` ERROR + `last_timeout_tasks` 留痕） |
| `=1` | `5/5`，`all_success=True`（**不变**） | `5/6`，`all_success=**False**` → **不刷写** → guard/sentinel 恢复重拉 |

⚠️ 开启后与 `pl5_guard.py:343 MAX_RESTARTS` 配额交互（任务只是慢而非坏时会频繁重拉），**默认关闭，待人工评估后灰度**。

**配套：汇总行改四段式**（原「N/N 成功」把分母当成功数，且混淆良性跳过与真跳过 —— 本次已实际消耗一整轮事故分诊）：
```
完整流程执行完毕: 20/20 完成, 耗时 21992.8s
（主链执行 5 / 复用回调链结果 15 / 未执行(槽位超时) 0 / 失败 0）
```

---

## 🔟 第三批实施记录（2026-10-05 07:4x–07:5x）

### 10.1 P2：验证脚本日志隔离（行动项 8）

**问题（本批实测更正）**：`scripts/test_run_lock_hardening.py` 的验证探针把 `stage=「测试」` 的 `[RUN-LOCK]` 告警写进**生产** `logs/system.log`。

| 维度 | 实测 |
|---|---|
| 污染范围 | **仅日志，不含状态文件**。`LOGS_DIR` 由 `:53 from src.core.config import LOGS_DIR` 导入，测试 `:61 mod.LOGS_DIR = logs` 替换模块全局名 ⇒ `_run_lock_failcount_path()`（`:885`）写 tmp，生产 `logs/.scheduler_run_lock*` 当前不存在 |
| 为何日志未被隔离 | 模块级 logger 属 `PL5` 命名空间、挂生产 `system.log`（INFO 级），**不走 LOGS_DIR**，monkeypatch 覆盖不到 |
| 规模 | `system.log.1` 实测 **09-27 / 09-28 / 09-29 各 15 条 + 10-04 32 条 = 77 条**（`grep -c "测试异常" logs/system.log.1` = 15；按日聚合 15/15/15/32） |
| 危害 | 生产路径 stage 仅「加锁」(`:1031`) / 「解析锁」(`:1107`)，探针记录与真实告警混淆，干扰第 4 条错误扫描分诊 |

**修复**：`scripts/test_run_lock_hardening.py` 三处
| 位置 | 改动 |
|---|---|
| 顶部 import | 新增 `import logging` |
| `:60-76`（`mod.LOGS_DIR = logs` 之后） | 保存 `orig_logger`，替换为 `logging.getLogger("pl5_probe.test_run_lock_hardening")` + `NullHandler()` + `propagate=False`；附注释说明「状态文件已隔离、唯独 logger 不走该路径」 |
| `:245-247`（`finally`） | 新增 `mod.logger = orig_logger` 还原 |

**验证**：`py_compile` OK ／ **41 PASS / 0 FAIL**（exit 0）／ 跑前 `system.log` 2640 行 → 跑后 **仍 2640 行**，`RUN-LOCK` 新增 **0**，`logs/.scheduler_run_lock*` **无残留** ／ `ruff check` **All checks passed**。
> 用例只断言返回值与文件状态，不依赖任何日志输出 ⇒ 零行为变更。

### 10.2 P2：休市队列收口（行动项 6）

**真实进度实测**（状态源 `logs/holiday_program_state.json`，非 config —— config 内 `items[]` 无 status 字段）：done = **A-01/A-02/A-03/A-04/A-05/B-01/B-02/C-01/D-01** 共 9 项（A-03、A-04 各重复登记一次），剩 **B-03 / E-01**（D-01 已 done，此前记忆中的「剩 3 项」不准）。

| 项 | 处置 | 依据 |
|---|---|---|
| **E-01** 冻结期收口 | ✅ **done（补登记）** | 10-04 22:47:29 主链正常启动、20/20 completed、04:54:02 结束；零 Traceback、零 `FAILED`；产出 `next_period=2026264 / latest_period=2026263`、determinism 5/5 match、已归档发送；`models/` 10-05 后被写 17 个（checksum `09e75fd9`→`d287c4d3`）。冻结期内零破坏性写入 |
| **B-03** scripts/ 静默 except（151 处） | ⏸ **deferred 转常态排期** | ①休市窗口 10-04 22:00 已解锁，10-05 主链恢复常态，强化队列前提消失；②scope 在 `scripts/`（非生产主链），生产面已由 B-01(monitor/) + B-02(src 主链与自愈链路) 覆盖；③10-05 新证据表明 scripts/ 层风险首在「探针污染生产日志」，已优先修掉 |

**护栏执行**：改前备份 `backups/20261005_0740_holiday_program_state.json`（`cp -p`）。改后回读校验：done 10 项 / deferred 1 项 / records 13 条。

### 10.3 自动化清理（行动项 1、7）

| 动作 | 对象 | 方式 |
|---|---|---|
| 移除不可用 skill 引用 | `63f247f2`（06:20 每日复检） | prompt 头部 `@skill:oracle` → 删除（**本机 oracle CLI 未安装**，首步即中断 = 用户所见的"任务失败"）；保留 `@skill:grill-me @skill:github` |
| 补三条实测判据 | 同上 | ① SKIPPED 三态（良性二态 vs `task_slot_timeout` 真异常）+ 四段式口径；② 日志轮转（本周期已进 `system.log.1`）；③ 自愈层 `last_failed_tasks`/`last_timeout_tasks` 自洽核对 |
| 暂停已失效自动化 | 休市强化 晨间/夜班1/夜班2 + 2 个过期一次性（共 5 个） | **PAUSED（非 DELETE，可逆）** |

**排期核验**：次日 06:20 已正常排期 ✓

### 10.4 复核教训（主理人自身，须记账）

本报告第 9 节中「探针把 fail-open 计数写进生产文件」一条**经实测证伪**（monkeypatch 生效，计数落 tmp），属主理人未验证即采信自身推断。连同先前 Rex 三条 `file:line` 幻觉、Cody 一条误判，**本轮已累计 5 条未经实测的错误定位**。纪律重申：**任何进入报告/记忆的定位，必须 grep+sed 实测；零命中即撤销，不得以"待核实"挂账**。

---

## 1️⃣1️⃣ O-40 根治开关决策与观察计划（2026-10-05 08:00，用户确认）

### 决策

**`PL5_TASK_TIMEOUT_BLOCKS_SUCCESS` 维持默认 `=0`（关闭），先观察一轮止血留痕效果，不在本轮开启。**

| 验证项 | 实测 |
|---|---|
| 当前是否关闭 | ✅ 确定关闭。生产环境 `env | grep PL5_` 只有 `PL5_AUTH_CODE` / `PL5_EMAIL` / `PL5_RECIPIENT`，**无该键**；代码 `_timeout_blocks_success()` 默认取 `"0"` |
| 是否需要动作 | 无。无需设环境变量、无需改配置、无需重启进程 |

### 为什么不开（决策依据）

| 项 | 说明 |
|---|---|
| 开启后的收益 | 超时任务阻断 `all_success` ⇒ 不刷写 `last_successful_run` ⇒ L1 guard / L2 sentinel 恢复重拉能力 |
| 开启后的代价 | ⚠️ 与 `pl5_guard.py:343 MAX_RESTARTS`（日硬上限 6）交互：若任务**只是慢而非坏**（`:5020-5022` 注释自认「步骤9 实测 9.63h」），重拉会白耗配额甚至撞日上限 ⇒ 从"静默跳过"变成"空转重启风暴" |
| 当前风险水平 | 已由止血（commit `a933718`）降到**可发现**：超时会进 `last_failed_tasks` + 独立字段 `last_timeout_tasks` + `[TASK-TIMEOUT]` ERROR 硬留痕。**静默失效这一最坏性质已消除** |
| 结论 | 剩余风险「自愈层不重拉」是**保守方向**（宁可不拉也不空转），且历史 `grep -c "槽位超时"` = 0 从未触发 ⇒ 优先级低于配额安全 |

### 观察计划（已写入 06:20 复检 prompt）

| 观察信号 | 位置 | 判读 |
|---|---|---|
| 汇总四段式 `Z`（未执行·槽位超时） | 日循环日志末尾汇总行 | **Z 恒 = 0 ⇒ 维持关闭**；**Z > 0 出现 ⇒ 重新评估开启** |
| `[TASK-TIMEOUT]` ERROR 级日志 | `logs/system.log`（及轮转的 `.1`） | 出现即说明超时路径被真实触发 |
| `last_timeout_tasks` | `logs/scheduler_v8_status.json` | 非 null 即触发 |
| `last_failed_tasks` | 同上 | 超时任务会并入（触发 `run_history_persistence_check` L1-1b 告警） |

**告警门槛（已写入 prompt 第 1 条）**：`Z > 0` **或** `W(失败) > 0` ⇒ 立即计 ⚠️ 并交叉核对 `last_timeout_tasks` / `last_failed_tasks`；仅当 `Z=0 且 W=0` 才判本轮健康。

### 复评触发条件

满足任一即重开评估：① 任一轮 `Z > 0`；② `deep_strategy_optimization` 耗时回升到 6h 量级（接近 `:5020-5022` 自认的 9.63h）；③ 出现「`last_run_success=true` 但产出缺失」的自相矛盾状态。

---

## 📚 数据来源 & 成员产出索引

- **Rex（SRE）原始产出**：事故分诊报告（SEV4 评级、完整时间轴、影响范围、止损建议），源码级证据 `_on_task_completed:117` / `dependency_manager.on_task_complete:150` / `slot_duration:3262-3265` / `SKIPPED 赋值:3713-3715`，并指出 `auto_scheduler_v8.py:2479-2487` 的 4 小时硬超时上限（`slot_duration = min(14400, T/4)`）。
- **Cody（代码审查师）原始产出**：① 根因定位（D 类缺陷判定、15 条 SKIPPED 计数纠正、A/B/C 三假设排除、`workflow_state.cycle_date` 佐证跨日周期键无缺陷）② **交叉复核后追加的 SEV3 升级**：缺陷 A 不只是可观测性问题，它会经 `last_successful_run` → `today_cycle_done()` → guard/sentinel 双 skip 压制自愈层；并主动排除 `no handler` 路径（生产不可达，不据此上调）。
- **主理人独立复核**：`logs/workflow_state.json`（20 任务状态）、`logs/daily_cycle_run_PROD_20261004.log`（24.6 万行）、`logs/system.log` 与 `logs/system.log.1`、`logs/scheduler_v8_status.json`、`logs/pre_cycle_audit_exit.json`、`data/archive/prediction_archive.json`、`health/determinism_check.json`、`scripts/check_prediction_archive_continuity.py`（只读，exit=1 基线）、`automation_update view`（8 个自动化的 validFrom/validUntil 与 prompt）。

---

> 本报告由工程保障团队 AI 协作生成，关键决策请由人类工程负责人复核。
