# PL5 日循环复检报告（2026-10-13）

**日期**：2026-10-13
**工作流**：综合复检（工作流 1 变体：日循环健康检查 + 事故响应）
**参与成员**：甄宇航（主理人·编排与汇编）、科迪（Cody，代码审查师·只读独立交叉复核）
**数据末尾期号**：2026271（2026-10-12 开奖）
**预测目标期号**：2026272（2026-10-13 开奖）
**日循环日志**：`logs/daily_cycle_run_PROD_20261012.log`（261,432 行，单段 23:20:29 → 05:26:39）

---

## 📌 TL;DR（执行摘要）

- **整体结论：🟡 有条件通过。** 主链 20/20 completed、四段式 `0/0`、契约 171、归档与台账对齐 maxdiff=0、审计 GATE_PASS、自愈层稳定 —— 7 项核查中 6 项 ✅。
- **但第 2 项「产出齐全性」实质失败**：本周期**邮件从未送达客户**（`grep -c "邮件发送成功"` = 0），却被全链路打成 SUCCESS。这是本轮唯一 🔴 项，已定位三重根因、修复、补发并锁回归。
- 严重度分布：🔴 严重 1 项（邮件静默丢失） / 🟠 高 0 项 / 🟡 中 5 项（均为既有观察项） / 🟢 低 2 项。
- **阻塞/非阻塞**：非阻塞（主链与数据链路健康），但**交付链路曾中断** —— 已于 06:36:37 人工补发 2026272 报告至客户邮箱，锁写回 `sent`。

---

## 🎯 核心结论卡片

| 项目 | 内容 |
|------|------|
| 整体评级 | 🟡 有条件通过（数据/主链 ✅，交付链路 🔴→已修复并补发） |
| 阻塞项数量 | 0（数据链路无阻塞） |
| 关键行动项 | 3 条（O-74 三段修复已落地 / O-77 待影子 / O-62 红线待授权） |
| 周期耗时 | 21,968.9s ≈ **6h06m09s**（上轮 6h06m30s，-21s，稳态） |
| 未执行(槽位超时) Z | **0** |
| 失败 W | **0**（⚠️ 口径缺陷：send_report 实际失败 3 次未计入，见 O-77） |
| 建议下一步 | 23:01 后验 O-74 三件套；O-77 走影子对照后再定是否改 `execute_with_retry` |

---

## 1️⃣ 主链结束状态

| 判据 | 实测 | 结论 |
|------|------|------|
| `workflow_state.json` tasks | dict，len=20，**status counter = {completed: 20}** | ✅ |
| cycle_date | 2026-10-12 | ✅ |
| 日志段数 | 「PL5 V10.3 自动调度器」抬头仅 L2 出现 1 次 ⇒ 单段 | ✅ |
| 四段式（L261410） | 主链执行 **6** / 复用回调链结果 **14** / 未执行(槽位超时) **0** / 失败 **0** | ✅ Z=W=0 |
| `scheduler_v8_status.json`（真源） | `last_failed_tasks=[]`、`last_timeout_tasks=[]`、`last_run_success=true` 20/20 | ✅ |
| `[INNER-FAILED]` / `[INNER-DEGRADED]` | **0 / 0** | ✅ |
| 20 任务 start_time | **无缺失**；4 个为 `start_time_synthesized=true` 占位（continuous_review / research_sweep / signal_gate_sweep / horizon_drift_sweep，与「pending 强制标记完成」一一对应，有标记可追溯） | ✅ O-24 无回归 |

⚠️ **口径缺陷（O-77）**：workflow_state 的 20 个任务 `retry_count` **全为 0**，而 send_report 实际失败 3 次（成功后被 reset 归零）⇒ 状态文件抹掉了首次失败证据，审计只能回日志。

## 2️⃣ 产出齐全性 —— 🔴 本轮唯一严重项

| 检查项 | 实测 | 结论 |
|------|------|------|
| `data/archive/prediction_archive.json` 含 2026272 | ✅（198 条，max key 2026272） | ✅ |
| 五位置 top_k 与 `argsort(-fused_probs)[:8]` | 逐位一致 | ✅ |
| ΣP 范围 | 0.8362（shi）～0.8577（ge），全在 0.81–0.87 | ✅ |
| 对齐 `probabilities[i] vs round(fused_probs[top_k[i]],4)` | **maxdiff = 0.000e+00**（五位置全 0，硬门 1.5e-4 内） | ✅ |
| `email_2026272.html` | 34,365 B @05:26 | ✅ 落盘 |
| `logs/email_send_lock.json` | **事故前停在 `status=sending`**（10-13 06:3x 仍未变） | 🔴 |
| 日志「邮件发送成功」 | **0 次命中** | 🔴 **邮件从未发出** |
| 台账 source | `final_prediction` → 覆盖为 `precomputed_reuse`（正常） | ✅ |

### 🔴 O-74 事故链（时间线，全部实测）

| 时刻 | 事件 | 行号 |
|------|------|------|
| 05:25:24 | send_report 首次执行，进入 `analyze_and_send` | L261059 |
| 05:25:58 | `smtplib.SMTP_SSL()` **握手阶段**抛 `[SSL: WRONG_VERSION_NUMBER]`（login/sendmail 未发生 ⇒ 邮件确未发出） | L261183 |
| 05:25:58 | 锁已预写 `status=sending`；**失败路径无回滚** | — |
| 05:25:58 | 仍打印「✓ 预测和邮件发送在20:15前完成」（静默成功） | L261221 |
| 05:25:59 | 外层诚实判定 → ERROR + 任务标 FAILED + `return False` | L261227/L261241 |
| 05:26:07 | WorkflowOrchestrator 重试（间隔 9s） | L261258 |
| 05:26:36 | `[去重] 第2026272期邮件已在 38s 前发送/发送中(sending)，本次跳过重复发送` ⇒ **重试被吞** | L261350 |
| 05:26:36 | `[OPERATION_SUCCESS] EMAIL_SEND`（内部 `email_sent=False / email_attempted=False`） | L261397 |
| 05:26:39 | 「单次流程执行成功」20/20、四段式「失败 0」 | L261410 |

**三重根因（逐条已修）**：

| # | 根因 | file:line | 修复 |
|---|------|-----------|------|
| A | `ssl.SSLError` 是 `OSError` 子类、**不是** `SMTPException` 子类 ⇒ 落入通用 `except Exception` 直接 `break`，内层 3 次重试（5/15/30s）形同虚设 | `src/app/analyze_and_send.py` except 链（原 1318–1330） | 改为 `except (smtplib.SMTPException, ssl.SSLError)` 走重试分支；`SMTPAuthenticationError` 分支在前不受影响 |
| B | 防重锁预写 `status=sending` 后**失败路径从未回滚**；去重窗口对 `sending` 有 10 min 拦截 ⇒ 2s/4s 级外层重试必被吞 | `analyze_and_send.py` 1072–1080（判定）/ 1086–1096（预写） | 新增：失败且 `email_attempted` 时回滚为 `{'ts':0.0,'status':'failed'}`（`failed` 不匹配任一窗口 + ts 归零双保险） |
| C | 完成打点只看 `tm_hour`、不看 `email_sent` ⇒ 邮件失败仍打 ✓ | `analyze_and_send.py` 1405 起 | 按 `email_sent` / `email_attempted` 三档分流，失败必出 WARNING |

**附带修复（fail-open）**：`auto_scheduler_v8.py` `result.get("email_sent", True)` 缺省 True ⇒ 返回结构缺键即"认为已发"。改 `False`。`analyze_and_send()` 恒返回该键（返回体末两键），**正常路径逐位不变**。

**补发**：`scripts/_o74_resend_2026272.py`（一次性，幂等闸门：锁为 sent 且 6h 内则跳过）→ **06:36:37 补发成功**（`✓ 邮件发送成功: lhp871096134@qq.com`），锁写回 `sent`。补发同时**反证 SMTP 通道本身健康**，05:25:58 的 SSL 错误确为对端瞬时抖动。

## 3️⃣ 数据新鲜度（B+H 闸门）

| 项 | 实测 | 结论 |
|------|------|------|
| 配对串 | 「截止期号: 2026271」×10 / 「预测目标期: 2026272」×9，差恰 1 | ✅ |
| 对照串 | 「截止期号: 2026270」×1 + 「旧模型历史数据截止期号: 2026270」×1 —— 重训对照，按约定排除 | ✅ |
| `check_prediction_archive_continuity.py` | exit 1（常态）；断号 **5 期**：2026190 / 2026202 / 2026203 / 2026224 / 2026233 —— **未增加**；「落后=无」 | ✅ |
| 台账范围 | 2026070–2026272，198 条 | ✅ |

## 4️⃣ 错误扫描（窗口 22:20–次日 05:30，system.log + system.log.1）

| 类别 | 计数 | 判定 |
|------|------|------|
| Traceback / CRITICAL | **0 / 0** | ✅ 连续第 14 轮零硬错误 |
| ERROR | **4**（4 条同一事故） | 🔴→O-74 已修复 |
| `[INNER-FAILED]` / `[INNER-DEGRADED]` | **0 / 0** | ✅ |
| 平台级 WARNING | **23**，全良性 | ✅ |
| `[LightGBM]` 第三方噪声 | 224,659 条（已排除，不计平台告警） | — |

WARNING 23 分类（实测）：TOPK-MARGIN 5 ✅达标 / COPULA-RAMP 5 ✅达标 / agent_framework 未安装 2 / C++ 核心未编译回退 2 / 审计锁 defer 1（持锁 932s>900s，O-22 设计行为）/ regret 候选数<8 截断 1（白名单）/ PyTorch 无 torch 1 / 实验 paused 防 TTL 复活 1 / 重列名 1 / 知识图谱反推 1 / send_report 重试相关 3（O-74）。

必查打点全部达标：`[O-29][PATTERN-SCAN]` **1 条必现**（consensus_breakout=True 扫描位置=3 触发=0）；`[O-25 P2][熔断]` 真截断 0。

## 5️⃣ 自愈层

| 项 | 实测 | 结论 |
|------|------|------|
| guard / keepalive | pid **3768** / **4848**，各 1 实例（托孤 parent=4556，按规则放行） | ✅ |
| guard 心跳 | 06:22:48 `keep-alive alive` + `today's cycle already succeeded -> skip restart` 持续 | ✅ |
| `restart_cap.json` | {2026-10-12, count **1**} ≤ 6 | ✅ |
| 计划任务（全量，禁用 `-like "*PL5*"`） | `PL5_PreLaunch_FreeMemory` Ready rc=0 / `WB_DataCycleSentinel` Running rc=267009（每 5min）/ `WB_WorkflowSnapshot` Ready rc=0 | ✅ 3/3 |
| `_recheck_selfheal_freshness.py` | **exit 2**（guard pid 3768 启动 2026-10-08 14:18 早于 `pl5_guard.py` 改动 ⇒ 陈旧） | 🟡 O-62 已知，红线待授权 |
| monitor 子模块导入（O-65 验真） | `pl5_proc_utils` / `cycle_sentinel` / `agent_monitor` 均 OK | ✅ 生产无回退 |

⛔ **defer 尾部静默 439s 是上界**（终点取主链启动时刻，含锁释放→内存/配额→拉起延迟），阈值判据冻结，不引作定量结论。

⚠️ **新登记 O-76**：`import monitor.pl5_keepalive` 会在导入期直接进入「防止睡眠模式」主循环（打印「按 Ctrl+C 停止」并挂住），与已知 `monitor.pl5_guard` 的 `basicConfig` + `[GUARD-START]` 幻影记录同类 —— monitor 包子模块**均不可被脚本随便 import**。

## 6️⃣ 审计门（P-6c/O-4）

| 项 | 实测 | 结论 |
|------|------|------|
| `pre_cycle_audit_exit.json` | `finished` / `exit_code 0` @2026-10-12 23:20:08 | ✅ |
| `results/pre_cycle_audit_20261012.md` L5 | `GATE_PASS — 放行启动日循环`；P2.2 契约锁严格校验 **PASS**（rc=0，O-48 验真） | ✅ |
| `_recheck_audit_gate_order.py` | **exit 0** —— 审计 22:59:00→23:20:08 先收口，主链 23:20:29 后启动 | ✅ O-52 验真 |
| ALERT_PARAM_NOT_PERSISTED（权威台账 jsonl） | 全文件仅 2 条，均为 **2026-09-14** ⇒ 近 48h = **0** | ✅ |
| P3 报告 `reports/daily/daily_check_2026-10-12.md` | 存在；**过程监控 ✅ pass**，PSI 五位置 wan 0.0135 / qian 0.0151 / bai 0.0093 / shi 0.0248 / ge 0.0149 全 ok | ✅ O-56 验真 |
| **Git 健康检查节（O-67 验真）** | **修改: 29, 暂存: 0, 未跟踪: 2** —— 真出数，不再「0/0/0」、不再 rc=-2 | ✅ **O-67 闭环** |

⛔ 口径：P3 报告 mtime 23:20 早于主链启动 ⇒ 属**启动前快照**，非本轮日循环产出。

## 🔧 本轮落地（第 7 条全权授权，commit `c4ba1a0`，**未 push**）

| # | 改动 | 文件 | 验证 |
|---|------|------|------|
| 1 | O-74-A SSL 错误纳入重试 | `src/app/analyze_and_send.py` | 15 passed（含 A/B：旧链 1 次 vs 新链 3 次） |
| 2 | O-74-B sending 锁失败回滚 | 同上 | 15 passed（含事故复现：sending+38s ⇒ 跳过；failed ⇒ 放行） |
| 3 | O-74-C 完成打点分档（去静默成功） | 同上 | 15 passed |
| 4 | O-74-E `email_sent` 缺省 True→False（fail-open） | `src/app/auto_scheduler_v8.py` | 66 passed |
| 5 | 回归锁 | `tests/unit/test_o74_email_retry.py`（新，15 用例） | AST 抽取生产源码片段执行，非复刻 |
| 6 | 补发工具 | `scripts/_o74_resend_2026272.py`（新） | 06:36:37 补发成功，锁写回 sent |

**三件套**：py_compile 2/2 OK；ruff 与备份基线**逐码一致**（`analyze_and_send.py` I001@5:1、`auto_scheduler_v8.py` 4 条存量，零新增）；定向 **66 passed**；`pre_deploy_smoke.py` **exit 0**；生产健康 guard 1 / keepalive 1 / pipeline 0。
**护栏**：编辑前备份 `backups/20261013_062812_analyze_and_send.py`、`backups/20261013_063549_email_send_lock.json`、`backups/20261013_064345_auto_scheduler_v8.py`；改动 23:01 生效。

### ⛔ 本轮误改并已撤回（trust-but-verify 实例）

Cody 报 P1「20:15 判据只看 tm_hour 不看日期 ⇒ 次日凌晨误报『提前完成』」。主理人一度改为「与当日 20:15 绝对 deadline 比较」，**实测证伪**：日循环 T 日 23:20 启动、T+1 日 05:26 收尾，产出供 **T+1 日 21:25 开奖**使用 ⇒ 20:15 指"完成时刻所在日"的 20:15，凌晨 05:26 尚未到 ⇒ 原判 ✓ **是正确的**；改动会把每轮正常的 ✓ 全翻成 WARNING。**已撤回**并改写为语义守卫用例 `test_completion_banner_cross_midnight_stays_ok`，防后人重复误改。

## ✅ 行动清单（按优先级）

| # | 行动 | 负责角色 | 紧急度 | 预期完成 |
|---|------|---------|--------|---------|
| 1 | 23:01 后验 O-74 三件套生效：SSL 瞬时错误日志出现「SMTP/SSL错误第N次…重试」而非直接失败；失败时锁回滚为 `failed`；打点不再静默 ✓ | 主理人（下轮复检） | P0 | 2026-10-14 |
| 2 | **O-77**：`execute_with_retry`（`auto_scheduler_v8.py:1301-1310`）把 `return False` 当成功 —— 先做只读影子对照（统计各任务返回 False 的频率与影响面），再定是否改判定 | Cody + Tessa | P1 | 立项后 1 轮 |
| 3 | **O-62/O-73**：guard 陈旧（pid 3768）须外部重启才生效 —— **红线，等客户授权**；窗口避开 22:56–23:25，要求 WB_DataCycleSentinel 在线 | Rex / 客户 | P1 | 待授权 |
| 4 | **O-76**：monitor 子模块导入副作用（`pl5_guard` 幻影记录、`pl5_keepalive` 导入即进主循环）—— 补文档禁令 + 回归锁 | Cody | P2 | 下轮 |
| 5 | 21:25 开奖后对账 2026272（本期未发邮件但预测已归档，命中口径不受影响） | 主理人（下轮） | P2 | 2026-10-14 |

## ⚠️ 待完善 / 已知局限

- **O-74 补发的副作用未量化**：若客户在 06:36 前后已通过其他渠道获取预测，存在一次重复触达；已确认 SSL 失败发生在握手阶段（未 login/sendmail），不存在"服务器已收信"的重复风险。
- **O-77 未修**：四段式「失败 0」与「20/20 完成」在邮件实际失败 3 次的情况下仍成立，本轮修复**未触及**该口径（只修了内层重试与锁）。真正的「诚实失败」需改 `execute_with_retry`，属全局行为变动，须影子。
- **`_recheck_selfheal_freshness.py` 的 defer 静默 439s 为上界**，不得作定量结论。
- Cody 提出的 P2 项（4 个 pending 任务无真实 start_time、TOPK-MARGIN 打点 `period=None` 无法归因、copula 退化技术债）本轮**未处理**，登记在册。
- 本次复检未运行 `pytest` 全量（>900s 超时，P3 已记），仅跑定向 + 关联回归 66 passed。

## 📚 数据来源 & 成员产出索引

- 主理人实测：`logs/daily_cycle_run_PROD_20261012.log`（261,432 行）、`logs/workflow_state.json`、`logs/scheduler_v8_status.json`、`data/archive/prediction_archive.json`、`logs/email_send_lock.json`、`logs/pre_cycle_audit_exit.json`、`results/pre_cycle_audit_20261012.md`、`reports/daily/daily_check_2026-10-12.md`、`logs/system.log`(+`.1`)、`logs/pl5_guard.log`、`logs/restart_cap.json`。
- 工具：`scripts/_recheck_systemlog_scan.py`、`scripts/_recheck_audit_gate_order.py`、`scripts/_recheck_selfheal_freshness.py`、`scripts/check_prediction_archive_continuity.py`、`scripts/o46_rank_signal_monitor.py`、`scripts/o35_decision_margin_report.py`、`scripts/pre_deploy_smoke.py`。
- **Cody（代码审查师）独立只读交叉复核**：P0 sending 锁无回滚（**属实，已修**）、P1 `email_sent` 缺省 True（**属实，已修**）、P1 `return False` 当成功（**属实，登记 O-77**）、P1 20:15 判据不看日期（**实测证伪，已撤回**）、start_time 无缺失（**属实**）。其对 `analyze_and_send.py` except 链行号与 `ssl.SSLError` 继承关系的判定与主理人逐项一致。
- skill 处置：`oracle` 需交互 / `grill-me` 需提问 ⇒ 无人值守不可用，改由 code-reviewer 子代理四路交叉核对；`github` 仅只读 + 本地 commit `c4ba1a0`，**remote 为空，未 push**。

---

> 本报告由工程保障团队 AI 协作生成，关键决策请由人类工程负责人复核。
