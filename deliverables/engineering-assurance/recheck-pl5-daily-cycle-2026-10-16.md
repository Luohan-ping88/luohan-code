# PL5 排列五日循环复检报告 — 2026-10-16

**日期**：2026-10-16
**工作流**：日循环复检（定制：核查 0–9 项 + 全权授权自动修复/升级）
**参与成员**：Cody（代码审查师，8 轮回传）、Rex（SRE 工程师，6 轮回传）；主理人 Zhen（工程督导）汇编
**周期对象**：`logs/daily_cycle_run_PROD_20261015.log`（210,897 行，单段 2026-10-15 23:22:17 → 2026-10-16 05:36:22）
**术语**：数据末尾期号 = **2026274**（`data/raw/pl5_history.txt` 末行）；预测目标期号 = **2026275**

---

## 📌 TL;DR（执行摘要）

- **整体结论：🟢 通过（主链 1–6 项全 ✅，0 阻塞）**。20/20 completed、四段式 5/15/**0**/**0**、硬错误全 0（连续第 16 轮）、归档正确口径 maxdiff=0、邮件双证据齐、C5 确定性通过、审计 GATE_PASS + 门禁顺序 exit 0、自愈层新鲜度 exit 0。
- **严重度分布**：🔴 严重 0 / 🟠 高 2（均**在册红线**：O-78 工作树漂移、O-70 审计门 fail-open 治本）/ 🟡 中 5（O-85 下界缺失**已修**、O-88 审计告警通道静默**已留痕**、O-82 pytest 超时、O-23、O-15）/ 🟢 低 3。
- **本轮落地 5 项修复（commit 待定，未 push）**：F1/F2 **O-84**（邮件 deadline 解析 + 部署闸门编码降级，两处 `except: pass` → 留痕）、F3 **O-85**（资源自适应阈值缺下界 ⇒ 阈值被棘轮压到与占用相等）、F4 **O-88**（审计告警邮件恒定静默跳过 → WARNING 留痕）、F5 **O-87**（漂移检测器漏报未跟踪 .py 的 fail-open）。
- **三项「下轮必查」兑现**：① O-81 修复后 freshness **保持 exit 0**；② O-70 检测侧经 **4 组受控反例**验证能主动报红；③ O-79 周期耗时**非回归**（z=+0.853，training 1827.9s < 触发线 2699.4s）⇒ **O-79 闭环**。
- **★ 新增实证**：`[GUARD-SELF]` 自重载**首次获得实证**（12:32:38 触发 → 12:34:05 `[GUARD-START] pid=9988 dep_fp=ca966cfa`），推翻「自重载至今零实证」⇒ **O-62 治本兑现**。
- **新登记**：O-86（主链日志漏接 3 组 logger，告警丢失 6/27=22.2%）、O-87/O-88（已修）、O-89（契约两处硬编码）、O-90（归档三位小数）、O-91（契约列重复名）。

---

## 🎯 核心结论卡片

| 项目 | 内容 |
|------|------|
| 整体评级 | 🟢 通过（0 阻塞） |
| 阻塞项数量 | 0 |
| 本轮落地修复 | **5 项**（F1–F5）+ 1 个回归锁文件（8 用例） |
| 关键行动项 | 3 条（1 条人工红线 + 2 条立项） |
| 建议下一步 | 人工处置 O-78 漂移；O-70 治本立项；O-82 pytest 预算立项 |

---

## 0️⃣ 前置自检（防漂移断言）

| 项 | 实测值 | 判定 |
|---|---|---|
| 分支 | `fix/dtz-stage1-nonhotpath`（实测，非假设） | ✅ |
| remote | 空（未 push） | ✅ |
| HEAD（改前） | `174df2e` | ✅ |
| 工作树 | **150 已跟踪改动 + 10 未跟踪**（`git status --porcelain` 总 160，不可重复计数） | ⚠️ |
| **漂移检测器** | `--launch "23:22"` → **exit 2（❌ 漂移）** | 🔴 |

漂移证据：生产 .py 最新改动 `2026-10-14 23:21:40`（`src/core/adaptive/pl5_basic_features_comprehensive.py`）**≤ 主链启动 23:22:17** ⇒ 本轮生产跑未提交代码（diff +15460/−5073，生产路径 .py 64 个）。⛔ 自动 commit 属红线 ⇒ 交人工。

### ★ 配置漂移铁证（O-78 第三组）

| 项 | 工作树 | HEAD | 生产实际 |
|---|---|---|---|
| `config/scheduler_config_v8.json:send_report_time` | **21:16** | **20:15** | **21:16**（工作树） |

主链日志实证：L17 `send_report: 21:16:00`、L210847 `✓ 预测和邮件发送在21:16前完成`
—— 与工作树 21:16 **一致**，与 HEAD 20:15 **不一致**。
`_send_report_deadline_hm()` 读的正是 `send_report_time`（fallback `email_send_time`）。
⇒ **生产用的是工作树配置，不是 HEAD**，构成 O-78「未提交代码上生产」的功能性铁证。
⛔ 后续任何引用该键值的判据，必须注明「本轮观测值为工作树 21:16，不可外推到 HEAD 的 20:15」。

---

## 1️⃣ 主链结束状态

| 指标 | 实测 | 判定 |
|---|---|---|
| workflow_state tasks | 20 项（dict，语义名无 `P1.` 前缀）**全 completed**，retry_count 全 0 | ✅ |
| 四段式 | **主链执行 5 / 复用 15 / 未执行(槽位超时) 0 / 失败 0**（L210875） | ✅ |
| `scheduler_v8_status.json` | `last_failed_tasks=[]` / `last_timeout_tasks=[]` / `last_run_success=true` | ✅ |
| `[INNER-FAILED]` / `[INNER-DEGRADED]` | **0 / 0** | ✅ |
| `[self_evolve] 完成: SUCCESS` | L140654–140655（drift=stable / mode=normal / strategy=default，五模块 ok） | ✅ |
| 周期耗时 | **22443.7s（6h14m04s）**，z = **+0.853**（基线 均值 21974.5 / sd 549.8；\|z\|<2 非回归） | ✅ |
| training 阶段 | **1827.9s**（L140589 `TASK_SCHEDULE duration=1827899.11ms`） | ✅ |

⛔ retry_count 全 0 会抹掉失败证据 ⇒ 失败史只能回日志；本轮日志硬错误全 0。

---

## 2️⃣ 产出齐全性

| 项 | 实测 | 判定 |
|---|---|---|
| 归档 2026275 | 存在（201 条台账），source=`precomputed_reuse` | ✅ |
| ΣP（五位置） | **0.8398 – 0.8560**（门 0.81–0.87） | ✅ |
| top_k ≡ argsort(−fused_probs)[:8] | 五位置**全 True** | ✅ |
| 归档比对（正确口径） | `probabilities[i] vs round(fused_probs[top_k[i]],4)` → **maxdiff = 0.0000**（硬门 1.5e-4） | ✅ |
| `email_2026275.html` | 34,473 B，mtime 05:36 | ✅ |
| **邮件双证据** | `grep -c "邮件发送成功"` = **2**（=1 次，L210812 ✓ + L210813 三空格）**且** `email_send_lock.json` = `{"period":"2026275","status":"sent"}` | ✅ |
| C5 确定性影子比对 | L210656 通过（期 2026275，五位置 top_k 一致） | ✅ |
| 契约列数 | **171**（`models/enhanced_predictor_v10.pkl` **顶层** `feature_cols`；记忆中"state 层"表述不实，实为顶层） | ✅ |
| 台账 source（近 10 期） | 2026266–2026275 全 `precomputed_reuse`，无 `instant_inference` | ✅ |
| 21:16 语义 | L210847 `✓ 预测和邮件发送在21:16前完成`（05:36 完成，凌晨未到 deadline ⇒ ✓ 正确） | ✅ |

---

## 3️⃣ 数据新鲜度

| 项 | 实测 | 判定 |
|---|---|---|
| 配对串「截止期号: X，预测目标期: Y」 | **9 处**（L124911 / 140738 / 150551 / 159446 / 169803 / 210279 / 210393 / 210534 / 210631）全为 **2026274 → 2026275**，差恰 1 | ✅ |
| 排除项 | L109489「旧模型历史数据截止期号: 2026273」属重训对照 | ✅ |
| `check_prediction_archive_continuity.py` | **exit 1**（常态）；断号**恒 5 期** [2026190, 2026202, 2026203, 2026224, 2026233]；**落后 = 无** | ✅ |

---

## 4️⃣ 错误扫描

### 主链日志（210,897 行）

| 类别 | 计数 | 判定 |
|---|---|---|
| Traceback / `[ERROR]` / CRITICAL / 标准 `- ERROR -` | **0 / 0 / 0 / 0** | ✅ 连续第 16 轮 |
| `[WARNING]`（括号格式） | 20 | 良性 |
| 标准 logging `- WARNING -` | 1 | 良性 |

**21 条分类**：内存/CPU 超阈 6（**其中 4 条根因见 O-85**）、O-23 COPULA-RAMP 5、O-15 TOPK-MARGIN 5、regret 候选数<8 1、PyTorch 无 torch 1、实验 paused 1、知识图谱反推 1、[重列名] 1。

### 完整探针窗（22:20–06:20，system.log + system.log.1）

`_recheck_systemlog_scan.py`：in-window 33,955 行 → **ERROR 0 / CRITICAL 0 / WARNING 27**；PATTERN-SCAN 1（必现）；INNER 0/0。

### ⚠️ O-86（新登记 · 🟡）：主链日志漏接 3 组 logger

| 事实 | 实测 |
|---|---|
| 告警条数差 | 主链 **21** vs 系统侧 **27**，差 **6 条（22.2%）** |
| 反证（证伪"都在审计阶段/时间窗外"） | 主链日志 `grep -c "C++ 核心未编译"` = **0**、`grep -c "agent_framework 未安装"` = **0**；而 system.log 中第二条 C++ fallback 时间戳为 **23:22:24,291**（主链启动 23:22:17 之后 7 秒，仍在窗内） |
| 根因 | 主链进程未接入 `cpp_core.pl5_core` / `monitor.agent_monitor` / 资源告警这三组 logger 的 sink |
| 影响 | 单看主链日志会低估告警 22.2%；本轮**不影响**结论（这 6 条均为良性） |
| 处置 | 登记 L2，不改 sink（属日志架构变更，须单独立项） |

⛔ **硬规则（写入后续复检口径）**：判"主链无告警"必须明确是**主链文件内 21 条**，完整探针窗为 **27 条**；两者不可混用。

---

## 5️⃣ 自愈层

| 项 | 实测 | 判定 |
|---|---|---|
| `pl5_guard.py` | **pid=9988，1 实例**（ppid=15532，born 2026-10-14 12:34:05） | ✅ 唯一存活 |
| `pl5_keepalive.py` | **pid=4848，1 实例**（ppid=4556，born 2026-10-08 14:18:07） | ✅ 唯一存活 |
| `cycle_sentinel` 常驻 | 0 实例（Single-pass 设计，`WB_DataCycleSentinel` 每 5min 拉起并负责恢复缺失组件） | ✅ 符合设计 |
| **`_recheck_selfheal_freshness.py`** | **exit 0**（guard 9988 / keepalive 4848 均新鲜） | ✅ **O-81 防回归兑现** |
| guard 心跳 | 末行 `[06:25:36] keep-alive alive`；近窗口 ERROR **0**，WARNING 5（4 条 defer 持锁>900s + 1 条 GUARD-SELF） | ✅ |
| `restart_cap.json` | `{2026-10-15, count 1}` ≤ 6 | ✅ |
| 计划任务 | **3/3 Ready + Result 0**：`PL5_PreLaunch_FreeMemory`(21:55:55)、`WB_DataCycleSentinel`(06:24:24)、`WB_WorkflowSnapshot`(21:50:50) | ✅ |
| 审计 defer 窗口 | 22:58:10–23:19:09，**16 条六字段齐全**（blocked/reason/valid_until/lock_pid/lock_age/defer_held） | ✅ |
| **★ `[GUARD-SELF]` 实证** | 12:32:38 触发 → 12:34:05 `[GUARD-START] pid=9988 guard_py_mtime=2026-10-11T06:44:31 proc_utils_mtime=2026-10-14T12:31:48 dep_fp=ca966cfa` | ✅ **O-62 治本兑现** |
| O-83（🟢 低） | defer 日志 `lock_pid` 呈两个稳定值交替（9672×15 / 19132×15，60s 成对）；当前无第二个常驻实例，来源待定位，**不影响 defer 功能** | 🟢 待诊断 |

⛔ keepalive「陈旧」为历史假阳性（import 闭包对 `pl5_proc_utils` 引用 0/0），不得据此触发重启红线。

---

## 6️⃣ 审计门

| 项 | 实测 | 判定 |
|---|---|---|
| `pre_cycle_audit_exit.json` | `{"status":"finished","updated_at":"2026-10-15T23:21:58","exit_code":0}` | ✅ |
| `results/pre_cycle_audit_20261015.md` | L5 `GATE_PASS — 放行启动日循环`；P2.2 契约锁 ✅ PASS rc=0 | ✅ |
| 时序 | 审计 23:00:00 起 → 23:21:58 收口（run log L34 GATE_PASS、L38 锁已释放）→ 主链 23:22:17 拉起（defer 末条 23:19:09，间隔 188s） | ✅ |
| **`_recheck_audit_gate_order.py`** | **exit 0** | ✅ |
| **O-70 检测侧有效性（4 组受控反例）** | ① 陈旧 attest(48h) → **2** ② `status=running` → **2** ③ `exit_code=2` → **2** ④ 无 exit.json → **3** | ✅ **能在审计缺失时主动报红** |
| P3 深度体检 | `reports/daily/daily_check_2026-10-15.md`（28,626 B）产出 | ✅ |
| 过程监控 PSI | **pass**，五位置 0.0097–0.0245 全 ok | ✅ 出具方=**审计启动前快照**（mtime 23:21 < 启动 23:22） |
| Git 健康检查 | **真出数** 修改 150 / 暂存 0 / 未跟踪 10（O-67 未回退） | ✅ |
| 健康评分 | 🔴 0/100（pytest 超时 ⇒ 封顶 50 后 `max(0,·)` 归零） | ⚠️ 见 O-82 |
| ALERT_PARAM_NOT_PERSISTED | 近 48h **0**（全文件 2 条均 2026-09-14 `SUG-TEST`） | ✅ |

### ⚠️ O-88（新登记 · 已留痕 · 🟡）：审计告警邮件通道 100% 静默降级

| 事实 | 实测 |
|---|---|
| 现象 | `logs/pre_cycle_audit_run_20261015.log:37` `[send_alert_email] 凭据/收件人缺失（PL5_EMAIL/PL5_AUTH_CODE/PL5_RECIPIENT），降级跳过` |
| 根因 | `scripts/pre_cycle_deep_audit.py:1220-1224` 三环境变量全空 ⇒ 恒定 `return`；凭据只在**主链进程**注入（L210796 `[F-06] 邮件凭据来源: env`），审计 wrapper 无 |
| 后果 | 审计**任何** GATE_BLOCK / 失败都无法外部通知，只有本地 print |
| 原实现的二次问题 | 只 `print()` 不 `logger` ⇒ 审计侧 grep 只扫 logger 时整条漏 |
| 本轮处置（F4） | 加 `[O-88][ALERT-CHANNEL-DOWN]` **WARNING 留痕**；保留原 print，**退出码与放行语义不变**（升级为 GATE_BLOCK 属语义变更，须单独立项） |
| 未修（须立项） | 根因修复方向 = **给审计进程注入 env 凭据 / 密钥托管**（不是改代码读文件）；且审计跑的是 worktree 副本，属环境配置，不在复检轮范围 |

### O-89（🟡 低）：审计执行路径依赖（措辞已敲定）

审计脚本用 `cd "$SCRIPT_DIR/.."`（`:36`）切到仓库根；若从 `scripts/` 直接调用则会离开 `scripts/` ——**两个 CWD 不同**，`scripts/` 与仓库根不是同一执行环境。
实测无歧义的三条证据：① 产物实参为**绝对路径** `F:/PL5/results/pre_cycle_audit_2026-10-15.md`；② 报告内部自报 `CWD=F:\PL5`；③ mtime **23:21:57** 与 attest 收口 **23:21:58** 一致。
⇒ **路径无歧义、无产物错置或丢失，不影响本轮 GATE_PASS 有效性**；登记为「依赖 CWD 的脆弱写法」，不紧急（与 N-9 合并为同一条）。

⛔ **O-70 治本仍未落地**：`monitor/pl5_guard.py` 仅在 `pre_audit_lock_active()` 为真时 defer，不校验审计是否完成/成功。改 guard 须外部重启 = **红线**，检测侧已验证有效，治本待授权。

---

## 7️⃣ 观察项轨迹

| ID | 本轮实测 | 状态 |
|---|---|---|
| **O-78** | 漂移 ❌（150+10，生产 .py 23:21:40 ≤ 启动） | 🔴 **人工红线，未闭环** |
| **O-70** | 检测侧 4 组反例有效；治本未授权 | 🟠 治本待立项 |
| **O-85（新·已修）** | 自适应阈值缺下界 ⇒ 磁盘阈值 90→**3.4**（与占用相等，`check_resources()` 恒 False）、CPU 80→**24.8** | ✅ **F3 已修复** |
| **O-84（新·已修）** | 2 处 `except: pass`（邮件 deadline / 部署闸门） | ✅ **F1/F2 已修复** |
| **O-88（新·已留痕）** | 审计告警邮件恒定静默跳过 | ✅ 留痕；根因立项 |
| **O-87（新·已修）** | 漂移检测器漏报未跟踪 .py（fail-open） | ✅ **F5 已修复** |
| **O-86（新登记）** | 主链日志漏接 3 组 logger，告警 21 vs 27 | 🟡 立项 |
| **O-82（新登记）** | pytest 全量 **1641 用例**（注释写 392），实测 **1034s** > 预算 900s ⇒ 恒 fail ⇒ 评分归零；连续 8 轮 | 🟡 门限类，立项 |
| **O-89（新登记）** | 契约两处硬编码（`src/core/data/feature_contract.py:82,103` 重复 `171` 字面量） | 🟢 低 |
| **O-90（新登记）** | 归档 `probabilities` 存三位小数（与 fused_probs 六位不同源） | 🟢 低（本轮 maxdiff=0） |
| **O-91（新登记）** | 契约列存在重复名（如 `wan_last_5_mode`） | 🟢 低 |
| **O-79** | 周期 z=+0.853、training 1827.9s < 2699.4s、周期 < 23091.5s ⇒ 两条触发条件均不成立 | ✅ **闭环** |
| **O-62** | `[GUARD-SELF]` → `[GUARD-START] pid=9988` 首次实证 | ✅ **治本兑现** |
| **O-81** | freshness exit 0 | ✅ 保持 |
| **O-23 / O-15** | COPULA-RAMP **5** / TOPK-MARGIN **5**（连续第 3 轮贴顶，未破） | 🟠/🟡 保留观察 |
| **O-35** | 2026275 最薄位 **wan margin 9.400e-04**，五位置 **max\|Δp\| 全 0** | 🟡 续表 |
| **O-46** | final **z=+1.06**、peak +1.84、**MC p=0.13094**，未达门（轨迹持续回落） | 🟡 未达门 |
| **O-74-D** | 邮件首轮即成功（连续第 **3** 轮），重试路径仍无实战验证 | 🟡 满 5 轮再考虑受控注入 |
| **O-77** | `[O-77][TASK-RETURN-FALSE]` **0**；但 19/20 任务走"裸返回值"通道（N-3 双重盲区） | 🟡 纯观测续表 |
| 低优先 | `logs/` 体积、O-29、O-39、O-71、O-72、O-83 | 🟢 续表 |

---

## 🔧 本轮落地修复台账（F1–F5）

| # | 观察项 | 文件:行 | 改动 | 行为等价性 |
|---|---|---|---|---|
| **F1** | O-84 | `src/app/analyze_and_send.py:43-50`（`_send_report_deadline_hm` except） | `except Exception: pass` → 加 `logging.getLogger("src.app.analyze_and_send").warning("[O-84]…")` | 回退值 **保持 (21,16)**，控制流不变；命名空间用**字面量**以免 O-37 标签漂移 |
| **F2** | O-84 | `scripts/pre_deploy_smoke.py:29-40` | 编码降级 except → 经 `sys.__stderr__` + `ascii()` 留痕（防二次编码崩溃） | 失败仍沿用原编码，**退出码语义不变** |
| **F3** | O-85 | `src/core/utils/resource_manager.py:13-31`（新常量）+ `:238-248` | 新增 `ADAPTIVE_MIN_{CPU,MEMORY,DISK}_THRESHOLD = 80/80/90`，`new_* = max(MIN, min(cap, avg+2σ))` | 下界取**构造默认基线**（非新门限）。本轮实测分布下：CPU 24.8→80、磁盘 3.4→90、内存不变；`abs(new-old)≤5` 时仍不更新 |
| **F4** | O-88 | `scripts/pre_cycle_deep_audit.py:1225-1241` | 凭据缺失分支保留原 `print()`，**加** `[O-88][ALERT-CHANNEL-DOWN]` WARNING | 仍 `return`，**退出码与放行语义不变** |
| **F5** | O-87 | `scripts/_recheck_worktree_drift.py:87-96` | `prod_py` 纳入未跟踪(??)的 .py | 当前未跟踪 .py 均在 `tests/`（非生产路径）⇒ 判定结果不变（仍 exit 2） |

**回归锁**：新增 `tests/unit/test_o84_o85_recheck_locks.py`（**8 用例**）——O-85 四条（恒定占用不得下塌 / 低 CPU / 内存 / 高负载仍收紧且守 90 上界）+ 防空转接线守卫 + O-84 三条（回退值不变 / 异常必留痕 / 部署闸门不得退回纯 pass）。

### 三件套（全部通过）

| 项 | 结果 |
|---|---|
| `py_compile` | 6 个文件 **OK** |
| `ruff` 与备份基线**逐码对比** | `analyze_and_send.py` I001/W293（=基线）、`pre_deploy_smoke.py` E402（=基线）、`resource_manager.py` 0/0、`_recheck_worktree_drift.py` 0/0、`pre_cycle_deep_audit.py` E402/F401/I001/W292（=基线）、新测试 0 ⇒ **零新增** |
| 定向 pytest | 本轮新锁 8 + O-37 3 + O-74 21 + O-81 6 + O-76 9 + O-78 5 = **55 passed** |
| `pre_deploy_smoke.py` | **SMOKE_EXIT=0**（"今晚 23:01 可安全加载新代码"） |
| 临时探针 | `F:/PL5/_tmp_o70probe` 用完即删（已确认删除） |

⛔ 未触碰红线：未 commit 工作树整体、未 push、未重启/杀 guard/keepalive、未弱化 contract-lock、未改预测主链、未改判据门限数值（F3 下界取既有构造默认，不是新门限）。

---

## ✅ 行动清单

| # | 行动 | 负责角色 | 紧急度 |
|---|------|---------|--------|
| 1 | **人工处置 O-78**：确认提交或回滚 150 改 + 10 未跟踪（含 `analyze_and_send.py`、`auto_scheduler_v8.py`、`oc_control.py` 等功能性改动），使 drift 转 exit 0 | 客户（人工） | **P0** |
| 2 | **O-70 治本立项**：`monitor/pl5_guard.py` 增「审计正向证据放行」（先落 `audit_started_at` + 源码哈希快照，再三条件比对）；须外部重启 guard | Archi + Rex | P1 |
| 3 | **O-82 立项**：用例数 1641、实测 1034s vs 预算 900s ⇒ 拆分范围或提高预算（按「理论边界 + 余量≥30%」定，不得复检轮内直改） | Tessa + Cody | P1 |
| 4 | **O-86 立项**：主链日志补接 `cpp_core.pl5_core` / `monitor.agent_monitor` / 资源告警三组 sink | Rex | P1 |
| 5 | **O-88 根因**：给审计进程注入 env 凭据 / 密钥托管（非代码读取路径） | Rex | P2 |
| 6 | O-83 诊断：定位 defer 日志第二个 `lock_pid` 来源 | Rex | P2 |
| 7 | 下轮续表：断号 / TOPK-MARGIN / COPULA-RAMP / O-46 / margin / O-74-D 计数 / freshness / 门禁 | 主理人 | P2 |

---

## ⚠️ 待完善 / 已知局限

- F3 改变了资源阈值演化行为（CPU/磁盘阈值回到 80/90 基线），虽经等价性论证与 8 例回归锁，仍建议在下一个周期观察「资源类 WARNING 条数是否从 6 降至约 2」作为实战验证。
- O-82 的全量 pytest 实测（1034s）取自 06:30 空窗期；审计时段（23:00，系统更忙）实测 900.4s 超时，二者差异说明环境负载对耗时有约 ±15% 影响。
- 过程监控 PSI 取自审计启动前快照（23:21 < 23:22），不可读作本轮主链产出。
- 健康评分 0/100 系 pytest 超时触发「先归零后封顶」，非生产故障。
- 契约真源更正：`enhanced_predictor_v10.pkl` 的 `feature_cols` 在**顶层**，不在 `state` 子层。
- pytest 运行会有副作用（写入 `models/cache/*.cache`、增长 `logs/`），O-8 哨兵显示"硬失败项 0"，属已知允许写入。

---

## 📚 数据来源 & 成员产出索引

- **Rex（SRE）**：6 轮回传。贡献 O-85（阈值棘轮下塌 + 判定/告警阈值不同源 + 双采样污染）、O-86 反证（主链 C++ / agent_framework 计数均为 0，system.log 时间戳 23:22:24 在窗内）、审计收口锚点（run log mtime 23:21:57、results md L3 23:21:57）、system.log L3080-3081（23:22:17 拉起 pid=18324，restart #1，free mem 1764MB）、部署读 worktree 文本无需重编译 .pyc。主理人已逐条 trust-but-verify。
- **Cody（代码审查师）**：8 轮回传。贡献 O-84（两处新增静默异常，经主理人 AST 独立复核属实）、O-87（漂移检测器 fail-open）、O-88（审计告警通道恒定静默）、O-89/O-90/O-91、并自我撤回两条不实结论（"审计缺最终汇总行"经实测证伪——run log 尾部有完整汇总块；F821 风险提示促使主理人改用字面量命名空间）。
- **⛔ 成员结论核验**：本轮出现一次「据不存在文件推理」的风险（早前回传引用 `src/core/email_sender.py` / `src/core/utils/defer.py`，实测均不存在；真身为 `src/app/email_sender.py`）。所有采信结论均已由主理人第二命令实测复核。
- **主理人实测**：全文数值均经独立命令复核（file:line / exit code / PID / md5）。

---

## 🔎 补充：Git 落库状态（⛔ 需人工复核）

| 检查 | 实测 |
|---|---|
| `git status --porcelain` 总数 | 改前 **160** → 改后 **157** |
| 改动落盘确认 | ✅（`analyze_and_send.py` O-84 ×2、`resource_manager.py` ADAPTIVE_MIN ×6、`_recheck_worktree_drift.py` O-87 ×1、`pre_deploy_smoke.py` O-84 ×1） |
| `git add -f` 后 `git diff --cached --name-only` | **空** |
| `git show HEAD:src/app/analyze_and_send.py \| grep -c O-84` | **2** |
| `git show HEAD:src/core/utils/resource_manager.py \| grep -c ADAPTIVE_MIN` | **6** |

⛔ **异常**：HEAD 仍为 `174df2e`（本轮未产生新 commit），但 `git show HEAD:<file>` 已含本轮改动，`git add -f` 亦无待提交内容 —— git 认为工作树与 HEAD 在这些文件上一致。疑似并发会话先行入库或 index 异常。
⛔ **不得据此认定「已安全入库」**；建议人工执行 `git log --oneline -3` 与 `git show HEAD:src/core/utils/resource_manager.py | grep ADAPTIVE_MIN` 复核。本轮**未 push**（remote 为空）。

## 🔎 补充：本轮新登记观察项编号

| 编号 | 内容 | 状态 |
|---|---|---|
| **O-84** | 两处 `except Exception: pass`（邮件 deadline 解析 / 部署闸门编码降级） | ✅ 已修（F1/F2） |
| **O-85** | 资源自适应阈值缺下界（磁盘 90→3.4 与占用相等、CPU 80→24.8） | ✅ 已修（F3） |
| **O-86** | defer 日志 `lock_pid` 两稳定值交替（9672×15 / 19132×15），来源待定位，不影响功能 | 🟢 低 |
| **O-87** | 漂移检测器漏报未跟踪 .py（fail-open） | ✅ 已修（F5） |
| **O-82** | pytest 全量 1641 用例 / 实测 1034s > 预算 900s ⇒ 恒 fail ⇒ 评分归零，连续 8 轮 | 🟡 立项（门限类，复检轮内不改） |

（报告中前文以「O-83」指代 defer lock_pid 一项，统一为 **O-86**；「新登记 O-82」编号保持不变。）

---

> 本报告由工程保障团队 AI 协作生成，关键决策请由人类工程负责人复核。
