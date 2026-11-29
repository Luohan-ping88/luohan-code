# PL5 日循环复检报告 — 2026-10-19

| 项 | 值 |
|---|---|
| 数据末尾期号 | **2026277**（2026-10-18 开奖 `2 7 8 5 5`） |
| 预测目标期号 | **2026278** |
| 本轮主链日志 | `logs/daily_cycle_run_PROD_20261018.log`（504426 行，**单文件含 2 轮**） |
| 本轮周期 | **2026-10-18 23:56:01 → 2026-10-19 06:16:04**（22802.4s ≈ 6h20m02s） |
| 白天补跑（前一轮补跑） | 2026-10-18 06:07:57 → 12:26:17（22698.9s） |
| 周期耗时判据 | 均值 21974.5 / sd 549.8 ⇒ **z = +1.51，非回归**；历史 max 23093s（20261005，zcat 现取）未破 |
| 分支 / remote | `fix/dtz-stage1-nonhotpath` / **空**（未 push） |
| 总体结论 | 🟡 **有条件通过** —— 主链与交付链路 7 项全绿、0 阻塞；但 **10-17 夜 GATE_BLOCK 冻结主链 7h22m**（事故级），本轮为白天补跑 + 夜间正式轮**双轮同文件** |

---

## 0. 首屏：漂移与观察项（按优先级）

| ID | 级别 | 事项 | 本轮状态 |
|---|---|---|---|
| **O-96** | 🟠 新登记·本轮已修 | **单日志多轮 ⇒ 启动锚点错取首轮**：两个只读检测器同时误报（门禁顺序 exit 2 假 FAIL / 新鲜度伪造 22503s 静默告警） | ✅ 已修复，exit 2→0、假告警消失，9 passed 回归锁 |
| **O-97** | 🟠 新登记·立项 | **阻塞门把「测试环境瞬时故障」当生产缺陷**：P3/pytest 子进程被 OOM 杀 ⇒ GATE_BLOCK ⇒ 主链冻结 7h22m、整轮推迟到白天 | ⛔ 门限/判据类，**复检轮内不直改**，已出方案 |
| **O-78** | 🟠 治理·第 5 轮 | 工作树漂移：61 已跟踪改动 + 50 未跟踪；**15 个生产 .py 在 23:56 启动前已改动 = 已被本轮生产加载** | ⛔ 红线，须人工提交/回滚（已交人工） |
| **O-70** | 🟠 fail-open | 本轮**未**走 fail-open（审计 Run2 GATE_PASS 后才拉起） | ✅ 顺序 exit 0 |
| **O-82** | 🟡 立项 | 健康评分 **0/100（连续第 10 轮）**；但本轮 pytest 实为 **1919 收集 / 1917 通过 / 0 失败** | 立项，不改门限 |
| **O-86** | 🟡 | 告警口径①15 vs 口径②34（差 19 条 / 55.9%，比上轮 21.1% 扩大） | 立项项 O-95② |
| **O-23** | 🟠 E 默认 off | COPULA-RAMP 5 / TOPK-MARGIN 5，**连续第 5 轮双双贴顶**（5 = 五位置各 1 条，结构性上限） | 保留观察不处置 |
| **O-35** | 🟡 判据级 | 最薄位 **wan 2.602e-04**；C5 双推理五位置 top_k 全一致 | 观察 |
| **O-46** | 🟡 预注册 | final z=**+0.97** / peak +1.84 / MC p=**0.15124**，未达门（较上轮 +1.24 回落） | 观察 |
| **O-74-D** | 🟡 已落地·待实战 | 邮件**首轮即成功**，重试路径**连续第 5 轮**未获实战验证 | 满 5 轮 ⇒ 建议人工受控故障注入 |
| **O-88** | 🟡 → ✅ | 审计告警邮件凭据已注入 `_KEEP_ENV_KEYS`（工作树未提交），**10-18 夜首次真实发出** | 建议人工 commit 固化 |

---

## 1. 主链结束状态 ✅

| 项 | 值 | 判据 |
|---|---|---|
| workflow_state tasks | **dict，len=21**（⚠️ 提示词写 20，实际已增至 21）全部 `completed` | `logs/workflow_state.json` |
| workflow_status / cycle_date | `completed` / 2026-10-18 | 同上 |
| 四段式 | **主链执行 6 / 复用回调链结果 15 / 未执行(槽位超时) 0 / 失败 0** | 日志 06:16:04 行 |
| last_timeout_tasks / last_failed_tasks | `[]` / `[]`（真源 `logs/scheduler_v8_status.json`，21/21 成功） | ✅ |
| `[INNER-FAILED]` / `[INNER-DEGRADED]` | **0 / 0** | ✅ |
| Traceback / ERROR | **0 / 0**（连续第 17 轮硬性错误为零） | ✅ |
| 告警（口径① 主链文件内） | **15**（14 × `[WARNING]` + 1 × 标准 logging） | 见 §4 |

## 2. 产出齐全性 ✅

| 项 | 结果 |
|---|---|
| 归档条目 | `data/archive/prediction_archive.json` 含 **2026278**（`predicted_at 2026-10-19T06:15:56`，`source=precomputed_reuse`） |
| top_k ≡ argsort(-fused_probs)[:8] | **五位置全 True** |
| ΣP（硬门 0.81–0.87） | wan 0.8336 / qian 0.8239 / bai 0.8346 / shi 0.8327 / ge 0.8349 ✅ |
| 归档比对（正确口径 `probabilities[i] vs round(fused_probs[top_k[i]],4)`，硬门 1.5e-4） | **maxdiff = 0.00e+00（五位置全 0）** ✅ |
| 邮件 HTML | `data/archive/reports/email_2026278.html`（06:15，33801 B）✅ |
| 邮件双证据 | `grep -c "邮件发送成功"` = **2 行（=1 次发送）** ✅ **且** `logs/email_send_lock.json` = `{"period":"2026278","status":"sent"}` ✅ |
| 配对串 | `截止期号: 2026277，预测目标期: 2026278`（差恰 1）✅ |
| 契约真源 | `models/enhanced_predictor_v10.pkl` **顶层** `feature_cols` = **171** ✅ |
| 配置漂移 | `config/scheduler_config_v8.json` 里**键名是 `email_send_time`（不是 `send_report_time`）**：工作树 **21:16** vs HEAD **20:15**；同批整体 +1h（data_fetch 22:15→23:16 等）。**生产用工作树值** |

> ⛔ 提示词订正：第 2 条中的 `send_report_time` 实际键名为 **`email_send_time`**。

## 3. 数据新鲜度 ✅

`scripts/check_prediction_archive_continuity.py` → **exit 1（常态）**

```
台账期号范围: 2026070–2026278（204 条）
开奖末行期号: 2026277｜台账最新预测期号: 2026278
[断号] 区间内缺失 5 期: [2026190, 2026202, 2026203, 2026224, 2026233]
[落后] 无（本轮预测已入库）
```

断号恒 5 期未增加 ✅、落后=无 ✅。

对账：2026277 `reconciled=True`，actual `2 7 8 5 5`，**Top-8 命中 3/5**（wan/bai/shi 命中；Top-5 2/5，Top-3 2/5）。低于 4/5 期望但在伯努利噪声内（P(hit)=0.8，n=5，se≈0.57）。

## 4. 错误/告警扫描 ✅（两种口径分列）

**口径①（主链文件内，本轮段）＝ 15 条，全部已知良性：**

| 条数 | 类别 |
|---|---|
| 5 | `[O-15][TOPK-MARGIN] thin margin`（wan 2.602e-04 / bai 4.261e-04 / ge 5.644e-04 / qian 5.904e-04 / shi 8.906e-04）|
| 5 | `[O-23][COPULA-RAMP]` 单调斜坡 |
| 1 | PyTorch 缺 `torch`（NumPy RL 回退） |
| 1 | `[register]` 实验 paused（防 TTL 复活） |
| 1 | `[regret]` 跳过 35 个候选数<8 截断记录（契约设计） |
| 1 | `[知识图谱致用] 反推跳过(非致命): 0` |
| 1 | `[重名列]` 特征矩阵 15 个重复列（5 个 volatility_20 名），已按位置处理 |

**口径②（探针窗 22:20–06:20，`_recheck_systemlog_scan.py`）＝ ERROR 0 / CRITICAL 0 / WARNING 34 / INNER 0-0**

| 条数 | 来源 |
|---|---|
| 11 | guard `pre-cycle audit lock held`（本轮审计 Run1+Run2 持锁期的正常 defer） |
| 5 / 5 | COPULA-RAMP / TOPK-MARGIN |
| 4 | `monitor.agent_monitor` agent_framework 未安装（可选依赖） |
| 3 | `cpp_core` C++ 核心未编译（Python 回退） |
| 2 | `[regret]` 跳过截断 |
| 1×3 | 重名列 / 知识图谱 / PyTorch |
| 1 | `[register]` 实验 paused |

**口径差 19 条（55.9%，上轮 21.1%）** —— O-86（主链漏接 3 组 logger）叠加「本轮多了一整个 defer 窗口」，仍属立项观察，不构成本轮阻塞。

## 5. 自愈层 ✅

| 项 | 值 |
|---|---|
| guard | pid **9988**（2026-10-14 12:34:05 起，单实例，ppid=15532 托孤放行）|
| keepalive | pid **4848**（2026-10-08 14:18:07 起，单实例）|
| cycle_sentinel | 常驻 0 实例（设计）✅ |
| restart_cap | `{restart_day 2026-10-18, count 2, last 23:56:01}` ≤ 6 ✅（2 次＝白天补跑 + 夜间正式轮）|
| 新鲜度 | `_recheck_selfheal_freshness.py` **exit 0**（guard/keepalive 均新鲜；defer 尾部静默 **187s < 300s** 复述间隔）|
| 计划任务（4 项） | `PL5_PreCycleAuditGate` 22:45 Ready（LastRC=2，见 §6）/ `PL5_PreLaunch_FreeMemory` 21:55 Ready / `WB_DataCycleSentinel` Ready / `WB_WorkflowSnapshot` Ready；一次性 `PL5_PreCycleAudit` **已删除** ✅ |
| defer 窗口 | 本轮 23:32–23:55（属 22:57–23:13 之外的**延长持锁**，因 Run1 阻塞后 Run2 复检），字段含 blocked/reason/valid_until/lock_pid/lock_age/defer_held ✅ |

## 6. 审计门 ✅（顺序合规，但过程有事故）

`logs/pre_cycle_audit_exit.json`：

```json
{"status":"finished","updated_at":"2026-10-18T23:55:28","exit_code":0,"mode":"real"}
```

**`mode=real`** ⇒ 幂等守卫口径正确（O-93 R2 生效）；非 dry-run。

| 轮次 | 时间 | 结果 | 阻塞项 |
|---|---|---|---|
| Run1 | 22:46:00 → 23:25:47（39.7min） | **GATE_BLOCK exit=2** | `P3/pytest` 1 failed（1916 passed）— `test_o93_audit_duplicate_guard.py::test_c14_...`（测试隔离缺陷，非生产缺陷） |
| Run2 | 23:32:00 → 23:55:28（23.4min） | **GATE_PASS exit=0** | 无（债 2 / 阻 0） |

- ✅ **R1 修复（14e5422）首次实战验真**：Run2 日志首行 `[audit-gate] 继承未过期 GATE_BLOCK（不降级为排查锁）` —— 未过期 BLOCK 被继承而非降级放行。
- ✅ 门禁顺序：审计 23:55:28 收口 → 主链 **23:56:01** 拉起（间隔 33s）。`_recheck_audit_gate_order.py` **exit 0 合规**。
- ✅ **O-88 首次实战验真**：`pre_cycle_audit_run_20261018.log:38-39` 出现 `✓ 邮件发送成功` + `[send_alert_email] 已发送告警邮件 -> lhp871096134@qq.com（2 项）`。凭据已注入 `run_audit_clean.py:_KEEP_ENV_KEYS:86`（**工作树未提交**，建议人工 commit）。
- P3 报告 `reports/daily/daily_check_2026-10-18.md` mtime **23:55:19**，早于主链启动 23:56:01 ⇒ **恢复为「启动前快照」**（上轮 10-17 的并发快照问题已消失）✅
  - 过程监控 ✅ pass，PSI 五位置出数：wan 0.0133 / qian 0.0140 / bai 0.0100 / shi 0.0252 / ge 0.0142（全 ok）
  - Git 节真出数：修改 58 / 暂存 0 / 未跟踪 35 ⚠️
  - 评分 🔴 **0/100**：`100 −(P1 6×3 + P2 50×1 + P3 147×0.5) = −41.5 → max(0,…) = 0`（先归零后封顶，口径正确）
- ALERT 权威台账 `logs/self_learning_param_changes.jsonl`：`ALERT_PARAM_NOT_PERSISTED` 仅 2 条，最大 ts **2026-09-14** ⇒ 本轮 0 新增 ✅

### ★ 事故：10-17 夜 GATE_BLOCK 冻结主链 7h22m（O-97）

时间线（guard log 行号 245875–246337，逐条实测；**已由运维子代理 Rex 独立复核**）：

| 时刻 | 事件 |
|---|---|
| 10-17 22:45:47 | 常驻任务 `PL5_PreCycleAuditGate` 建锁（首帧 pid **10424**，其后 **20636**），guard 开始 defer |
| 10-17 23:28 | 首轮审计 **GATE_BLOCK**（`results/pre_cycle_audit_20261017.md`），阻塞项 `P3/pytest` 失败 4 项（1919 收集/1913 通过），`valid_until=2026-10-18T22:01` |
| 10-18 01:31:34 | 锁被 **pid 21072** 重写，`valid_until` 延长为 **2026-10-19T22:01**（复检仍 BLOCK）|
| 10-18 03:18 起 | 锁转由 **pid 9772** 持有，defer 持续（`defer_held` 单调递增）|
| 10-18 06:05:51 | 末条 defer WARNING（`defer_held=26404s`）；**defer 总时长 = 26530s = 7h22m10s** |
| **10-18 06:07:57** | guard 拉起补跑 `pl5_daily.py pid=12340` → `daily_cycle_run_PROD_20261018.log`（restart #1）|
| 10-18 12:26:17 | 补跑完成，产出 2026277 预测并发出邮件（`email_2026277.html` mtime 12:26）|

**两处订正（Rex 复核后）**：
- 锁释放在 guard log 里**没有显式 release 行** —— 是审计进程（pid 9772）退出后锁随之消失（与 10-18 会话记忆「Run4 GATE_PASS 06:06:59 收口、锁已释放」一致）。⇒ 释放是**副作用**而非显式交接，存在「审计进程异常退出即意外放行」的旁路。
- 审计本身只占用了 **42min**，7h22m 里有约 **6h40m 是纯持锁空转**（无审计在跑、也无主链）。真正的损失窗口是这段空转，不是审计耗时。

根因链：**满负荷全量 pytest 下派生子进程被 OOM/信号杀死** ⇒ 测试看似失败 ⇒ RVR 判 BLOCK。**真实生产代码零缺陷**（本轮离线复跑 1917 全通过）。

代价评估（对应提示词第 6 条「GATE_BLOCK 爆炸半径 = 整周期」）：
- 当晚周期**未跳过**（次日 06:07 补跑），2026277 预测于 12:26 交付，仍在 20:30 开奖前 ⇒ **无对外服务损失**；
- 但整轮推迟约 **7h**，白天占用资源，且**阻塞门把「测试环境瞬时故障」当作生产缺陷**——这类误触发每发生一次即冻结一整晚，属系统性风险。

## 7. 本轮修复落地（F1 = O-96）

修复前**先备份** `backups/20261019_064237__*.py`（3 个脚本，经 `diff` 验证编辑前 == HEAD，故本次 diff 100% 属本轮改动）。

| 文件 | 改动 |
|---|---|
| `scripts/_recheck_audit_gate_order.py` | 新增 `CYCLE_BANNER` 正则 + `_last_launch_ts()`（取**最后一个**调度器 banner）+ `_resolve_day()` 抽出 + `_workflow_state_start()` 交叉校验；多轮时打印段数提示；docstring 判据更新 |
| `scripts/_recheck_selfheal_freshness.py` | 同口径 `_last_launch_ts()` / `_resolve_day()` / `CYCLE_BANNER`；调用点由 `_first_log_ts` 改 `_last_launch_ts` |
| `scripts/_recheck_worktree_drift.py` | `--launch` 兼容 `HH:MM`（自动锚到不晚于当前时刻的一天）；**解析失败改为显式 exit 3**（原静默吞掉 ⇒ 守卫失败不可感知）|
| `tests/unit/test_o96_cycle_log_anchor.py` | 新增回归锁（10 用例）|

**缺陷面已收口（代码子代理 Cody 全仓复核）**：`_first_log_ts` 类锚点**只有这 2 处**调用点（`scripts/` 下，含 tests 也无第三处），无遗漏；历史 100 个压缩日志 banner 命中率 **100/100（469 条）**，无「banner 缺失」样本；但 **26/100 文件含 ≥2 个 banner**（崩溃重拉/多次运行），故「取最后一个」是正确默认。

**残余边界（已加固）**：若末段 banner 属于一次**秒退的崩溃轮**，last-banner 仍会错锚。故新增**第二证据交叉校验** —— 与 `logs/workflow_state.json:start_time` 比对，偏差 >120s ⇒ **直接转 exit 3「无法判定」**并打印不一致原因（绝不静默挑一个继续判，符合「守卫失败必须可感知」）。回归锁 C4b 锁定该行为。

**效果（修复前 → 修复后）**

| 检测器 | 修前 | 修后 |
|---|---|---|
| `_recheck_audit_gate_order.py` | ❌ exit 2「FAIL-OPEN 陈旧 6.2h」 | ✅ **exit 0 合规**（主链启动 2026-10-18 23:56:01，审计 23:55:28 收口，attest 属本轮）|
| `_recheck_selfheal_freshness.py` | ⚠ 伪造「静默 22503s / O-60 可能未生效」 | ✅ exit 0，静默 **187s < 300s**，假告警消失 |
| `_recheck_worktree_drift.py --launch "23:56"` | 静默忽略（无「本轮主链启动」行） | ✅ 正确锚定 2026-10-18 23:56，并给出「启动前已改动 15 个生产 .py」|

**三件套验证**（改一个文件就立刻跑，未攒到最后）：`py_compile` 3/3 OK ✅ / `ruff` 与备份基线**均为 All checks passed（逐码零新增）** ✅ / 定向测试 **10 + 36 = 46 passed** ✅ / `pre_deploy_smoke.py` **SMOKE_EXIT=0**「今晚 23:01 可安全加载新代码」✅

**收尾环境检查**：`logs/pre_cycle_audit.lock` 不存在 ✅ / 一次性任务 `PL5_PreCycleAudit` 已删除 ✅ / `exit.json` 未被覆盖（mtime 23:55:28）✅ / 生产状态文件（archive、email lock、workflow_state、scheduler_status、restart_cap）mtime 均仍为本轮值，**未被测试污染** ✅

## 8. 观察项处置与立项建议

| ID | 处置 |
|---|---|
| **O-97（新·🟠 立项）** | **阻塞门误触发防护**：建议 ① pytest 失败先做一次**低负载复跑**确认（与 10-17/10-18 的「离线复跑即全通过」同形），仅「复跑仍失败」才判 BLOCK；② 或把 `P3/pytest` 从阻塞门降级为「强 WARN + 次日人工复核」。**属判据/门限设计，不在复检轮内直改**（第 8 条纪律）|
| **O-78（🟠 红线）** | 未自动 commit。本轮新增铁证：**15 个生产 .py 在启动前已改动**，含 `src/core/models/model_adapters.py`（23:54:45，启动前 76 秒）。⚠️ 另发现**并行会话正在编辑生产 .py**（10-19 06:19–06:25 改 `conformal.py`/`uniform_reference.py`/`weight_set_evaluator.py` + 3 个测试）⇒ 人工提交前须先与该会话对齐，避免把半成品入库 |
| **O-82（🟡 立项）** | 本轮 pytest 已恢复全绿，但评分仍 0/100（第 10 轮），根因现为**扣分层算术**（P2 50 + P3 147 × 0.5 = 173.5 > 100），非 pytest。建议单独立项评估扣分权重/分层上限 |
| **O-74-D（🟡）** | 已达连续 **5** 轮首轮即成功，重试路径零实战验证。建议**人工**在受控窗口做一次故障注入（不在无人值守自动化内执行，避免污染生产邮件通道）|
| **O-88** | 治本修复已在工作树并实战验真，仅差**人工 commit 固化** |
| O-23 / O-35 / O-46 | 保留观察，不处置 |

## 9. 未修与遗留

- O-78（红线）、O-82 / O-86 / O-97（立项）、O-74-D（需受控故障注入）——均需人工或单独立项。
- 提示词两处订正已纳入第 9 条滚动更新：① `tasks` len=**21**（非 20）；② 配置键名 `email_send_time`（非 `send_report_time`）；③ `--launch` 实参格式为 `YYYY-MM-DD HH:MM`（现也兼容 `HH:MM`）。
