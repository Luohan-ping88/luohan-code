# PL5 排列五日循环复检报告 — 2026-10-15

**日期**：2026-10-15
**工作流**：工作流 4（部署前检查 Go/No-Go 变体 · 日循环复检）
**参与成员**：Cody（代码审查师）、Rex（SRE 工程师）、甄宇航（工程督导·汇编）
**对象**：最近一轮日循环 `logs/daily_cycle_run_PROD_20261014.log`（242710 行，单段 23:22:00 → 05:42:47）
**术语**：数据末尾期号 **2026273**（`data/raw/pl5_history.txt` 末行）｜预测目标期号 **2026274**

---

## 📌 TL;DR（执行摘要）

- **整体结论：🟢 通过（主链 1–6 项全绿，0 阻塞）** —— 20/20 completed、四段式 **5/15/0/0**、INNER 失败/降级 **0/0**、2026274 归档 ΣP 0.8193–0.8505 且正确口径 **maxdiff=0**、邮件双证据成立、审计 GATE_PASS 且顺序合规、自愈层单实例存活。
- **严重度分布**：🔴 0（阻塞）｜🟠 2（O-78 工作树漂移 **治理**；O-70 审计门 **fail-open**，由 Rex 揭示）｜🟡 3（O-74-D 未实战验证 / 周期 6h20m 偏长但**非回归** / keepalive 陈旧判定为**假阳性**）｜🟢 若干
- **⚠️ 本轮最重大发现（O-78·🟠）**：**本轮生产跑的不是 HEAD 代码**。另有会话留下 **161 个未 tracking 文件（151 改 + 10 未跟踪，其中 123 个 .py、65 个在生产路径）**，其中 **64 个 .py 的改动时间 ≤ 主链启动时刻 23:22（含 23:21:40 的 109 文件批量编辑）⇒ 已被本轮加载**。实测证据：主链日志 L242660 `✓ 预测和邮件发送在21:16前完成`（该文案只存在于**未提交**的 `_send_report_deadline_hm()`，HEAD=67ba7b1 版本硬编码「在20:15前完成」）。
- **处置**：按第 7 条红线「**不得自动化定时 commit 工作树**」，**未代客提交**；仅新增只读检测器 `scripts/_recheck_worktree_drift.py`（exit 2）并登记 O-78。
- **本轮落地 1 项修复**（commit `ccf084f`，未 push）：O-78a `oc_trajectory.py:53` 档案解析失败静默 `pass` → 三态留痕。

---

## 🎯 核心结论卡片

| 项目 | 内容 |
|------|------|
| 整体评级 | 🟢 通过（Go） |
| 阻塞项数量 | 0 |
| 关键行动项 | 4 条（见文末行动清单） |
| 建议下一步 | 客户人工确认并提交 161 个未落盘文件（或明确回滚），为本轮已在生产运行的未审阅代码补回滚锚点 |

---

## 1. 主链结束状态 ✅

| 检查项 | 实测 | 判据 | 结论 |
|--------|------|------|------|
| `workflow_state.json` tasks | dict len=**20**，status 全 `completed` | 20/20 | ✅ |
| 四段式（L242688） | 主链执行 **5** / 复用 **15** / 超时 **0** / 失败 **0** | Z=0 且 W=0 | ✅ |
| `scheduler_v8_status.json`（真源） | `last_run_success=true`、`last_failed_tasks=[]`、`last_timeout_tasks=[]`、`last_run_success_count=20/20` | — | ✅ |
| `[INNER-FAILED]` / `[INNER-DEGRADED]` | **0 / 0** | 须 0/0 | ✅ |
| `[self_evolve] 完成: SUCCESS`（L174969） | 五模块 ok（drift/adaptive_lr/strategy/super_learning/interpreter），cycle=2026273 drift=stable | — | ✅ |
| C5 确定性影子比对（L242469） | 五位置 top_k 一致（期 2026274） | — | ✅ |
| 周期耗时 | **22845.8s ≈ 6h20m46s** | 见 §7 周期耗时专章 | 🟡 **非回归**（+1.5σ），⚠️ 但距含降级样本上界 23091.5s 仅剩 **245.7s（4.1min）**，干净周期上界无可靠样本 |

⛔ 注：`retry_count` 成功后 reset 归零 ⇒ 状态文件抹掉首次失败证据；本轮 W=0 已由 INNER 扫描与日志交叉验证。

## 2. 产出齐全性 ✅

| 检查项 | 实测 | 结论 |
|--------|------|------|
| `data/archive/prediction_archive.json` 条目 **2026274** | 存在，`predicted_at=2026-10-15T05:42:39` | ✅ |
| 五位置 ΣP | wan 0.8360 / qian 0.8293 / bai 0.8505 / shi 0.8193 / ge 0.8274 | ✅ 全在 0.81–0.87 |
| `top_k ≡ argsort(-fused_probs)[:8]` | 5/5 全 True | ✅ |
| 归档概率对齐（正确口径 `probabilities[i]` vs `round(fused_probs[top_k[i]],4)`） | **maxdiff = 0.00e+00**（硬门 1.5e-4） | ✅ |
| `data/archive/reports/email_2026274.html` | 33801 B @10-15 05:42 | ✅ |
| 邮件双证据 | 主链日志「邮件发送成功」**2 行**（= 1 次发送）**且** `logs/email_send_lock.json` = `{period:2026274, status:sent}` | ✅ |
| 契约 171 列 | `models/enhanced_predictor_v10.pkl` `feature_cols` len = **171** | ✅ |
| 台账 `source` | `precomputed_reuse`（先 `final_prediction` 后覆盖，正常），非 `instant_inference` | ✅ |

## 3. 数据新鲜度 ✅

| 检查项 | 实测 | 结论 |
|--------|------|------|
| B+H 配对串 | 9 处全为「截止期号: **2026273**，预测目标期: **2026274**」，相差恰 1 | ✅ |
| `scripts/check_prediction_archive_continuity.py` | **exit 1**（常态）：断号恒 **5 期** [2026190/2026202/2026203/2026224/2026233]、落后=无、台账 200 条 2026070–2026274 | ✅ 基线未变 |
| 2026273 对账 | `reconciled=True`，actual {wan:7,qian:0,bai:3,shi:6,ge:7}，Top-8 命中 **4/5**（0+1+1+1+1） | ✅ 已兑现上轮必查② |

> 「旧模型历史数据截止期号 2026272，当前最新期号 2026273」（L142541）属重训对照，不参与配对校验。

## 4. 错误扫描 ✅（连续第 15 轮零硬错误）

| 范围 | ERROR | CRITICAL | Traceback | FAILED | Exception | INNER-F | INNER-D |
|------|-------|----------|-----------|--------|-----------|---------|---------|
| 主链日志 | **0** | **0** | **0** | **0** | **0** | 0 | 0 |

**主链 WARNING = 27**（须两种格式都扫：`[WARNING]` 括号式 **26** + 标准 logging 式 **1** `[重列名]`）。
**system.log(+.1) 窗口 2026-10-14 22:20 → 2026-10-15 06:20**：ERROR **0**、CRITICAL **0**、WARNING **33**，全部良性：

| 数量 | 来源 | 性质 |
|------|------|------|
| 10 | `enhanced_predictor` | TOPK-MARGIN **5** + COPULA-RAMP **5**（观察项，均未破 5） |
| 8 | `enhanced_predictor` / `main` | CPU/内存超阈 ×4 组（自适应调并行度） |
| 2 | `cpp_core.pl5_core` | C++ 核心未编译回退 |
| 2 | `monitor.agent_monitor` | agent_framework 未安装 |
| 2 | `__main__` | defer 持锁 >900s（设计行为，见 §5） |
| 1 | `scheduler` | 知识图谱反推跳过 |
| 1 | `online_regret_weights` | regret 候选数<8 跳过 |
| 1 | `src.core.rl` | 无 torch |
| 1 | `phase2_ab_gate` | 实验 paused |
| 1 | `features.engineer` | [重列名] 15 个重复列 |

## 5. 自愈层 ⚠️（keepalive 陈旧，非阻塞）

| 检查项 | 实测 | 结论 |
|--------|------|------|
| `pl5_guard.py` | pid=**9988**，启动 2026-10-14 12:34:05 → **新鲜**（10-14 授权后已外部重启，O-62 治本部分兑现） | ✅ |
| `pl5_keepalive.py` | pid=**4848**，启动 2026-10-08 14:18:07 → 被 freshness 判为「陈旧」 | 🟡 **假阳性**（见 §7 keepalive 专章） |
| 实例唯一性 | `pl5_guard.py` 1 / `pl5_keepalive.py` 1 / `cycle_sentinel.py` 0（Single-pass 设计） | ✅ |
| `pl5_guard.log` | keep-alive alive 持续到 06:4x；`2026-10-1[45]` 段 ERROR **0** | ✅ |
| `restart_cap.json` | {restart_day: 2026-10-14, count: **1**}（日上限 6） | ✅ |
| 计划任务 | `PL5_PreLaunch_FreeMemory` / `WB_DataCycleSentinel` / `WB_WorkflowSnapshot` = **3/3 Ready**（禁用 `-like "*PL5*"` 单一过滤） | ✅ |
| defer 日志（guard.log L237516–237542） | 23:03:20–23:18:53，字段齐全 `blocked/reason/valid_until/lock_pid=9672/lock_age/defer_held` | ✅ |
| defer 尾部静默 | **187 s**（末条 WARNING 23:18:53 → 主链启动 23:22:00），复述间隔 300s | ✅ 属**上界**，判据冻结 |
| `_recheck_selfheal_freshness.py` | **exit 2**（判据：keepalive 早于 `pl5_proc_utils.py`） | 🟡 判据口径待立项（R2/R3） |

⛔ 红线遵守：本轮**未**重启/杀 guard、keepalive、任何 schtask。

## 6. 审计门 ✅

| 检查项 | 实测 | 结论 |
|--------|------|------|
| `logs/pre_cycle_audit_exit.json` | `{status: finished, exit_code: 0, updated_at: 2026-10-14T23:21:48}` | ✅ GATE_PASS |
| `results/pre_cycle_audit_20261014.md` L5 | `**放行判定**: GATE_PASS — 放行启动日循环` | ✅ |
| `scripts/_recheck_audit_gate_order.py` | **exit 0**：审计开始 23:00:00 / 结束 23:21:48 → 主链启动 23:22:00 | ✅ 合规 |
| P3 过程监控 | `reports/daily/daily_check_2026-10-14.md` 状态 **pass**，KL 五位置全 ok，PSI wan 0.0134 / qian 0.0151 / bai 0.0093 / shi 0.0249 / ge 0.0148 全 ok | ✅ 出数（**出具方=审计启动前快照**，mtime 23:21 < 主链启动 23:22） |
| Git 健康检查节 | 「修改: 48, 暂存: 0, 未跟踪: 9」真出数（O-67 未回退） | ✅ |
| `ALERT_PARAM_NOT_PERSISTED` | `logs/self_learning_param_changes.jsonl` mtime 2026-09-14 ⇒ 近 48h **0** | ✅ |
| **审计门语义（O-70）** | `monitor/pl5_guard.py:373-379`：`if pre_audit_lock_active(): _log_audit_defer(); return` —— **只看锁存不存在，不校验审计是否已完成/成功**。审计由 WorkBuddy 自动化单点拉起，若其不触发 ⇒ 无锁 ⇒ 无 defer ⇒ 主链**未经审计直接启动且无任何告警** | 🟠 **fail-open**（非阻塞，但为根因级） |
| 白名单体检 | pkl **26/26** OK、json **53/53** OK、`.tmp_*` **0** | ✅ 零 a–d 修复 |

⚠️ 注意：`daily_check` Pytest 节仍报 **fail「pytest 执行超时（>900s）」**；评分实测路径为
`score = 100 - p0*10 - p1*3 - p2*1 - p3*0.5 → max(0, int(score)) → (pytest 未通过) min(score, 50)`
⇒ 原始分 **-51.0** 先被 `max(0,·)` 归零，最后的 `min(·,50)` 已无关（此点与 10-14 报告口径不同，**以本次为准**）。
调整 900s 超时属判据/门限设计，**按第 8 条不在复检轮内改动**。

---

## 7. 本轮发现与落地修改

### 周期耗时：初稿「近期新高」经 Rex 复核**证伪**，降级为 🟡 非回归

主理人初稿把 8 轮的历史时长**按日志文件名错位一行**（把 5h54m02s 归给了 20261010，实为 20261009）。压缩档实测订正（这份表和旧报告表格冲突时**以这份为准**）：

| 周期(log 名) | 耗时 s | 换算 | 周期(log 名) | 耗时 s | 换算 |
|---|---|---|---|---|---|
| 20261005 | **23091.5** | 6h24m52s ← 历史窗口最大 | 20261010 | 21895.3 | 6h04m55s |
| 20261006 | 21757.7 | 6h02m38s | 20261011 | 21990.4 | 6h06m30s |
| 20261007 | 22343.2 | 6h12m23s | 20261012 | 21968.9 | 6h06m09s |
| 20261008 | 22161.8 | 6h09m22s | 20261013 | 21320.6 | 5h55m21s |
| 20261009 | 21241.4 | 5h54m02s ← 最小 | **20261014（本轮）** | **22845.8** | 6h20m46s |

**⚠️ 上界来源订正（Cody 第三轮 + Rex 反向取证）**：历史信封上界 **23091.5s** 来自 **10-05 的降级周期** —— 该轮日志为 `12/20 完成 … 失败 8`。它与本轮（`20/20 完成 … 失败 0`）**不同质**。⇒ 本轮 22845.8s 距该上界**只剩 245.7s（4.1 分钟）**。
- 含降级周期上界：23091.5s（10-05，失败 8）
- **干净周期上界：暂无可靠样本**（本轮 22845.8s 是被判对象本身，不能当基线）
- 本轮 `training = 2699.1s`，已**超过**既往所有高模样本（历史 max 2685.2 @10-05），是高模内的最大值。

**判据改订（采纳 Rex）**：周期是否回归，**不得再用「快照 Σ 的 z 值」**（该数据源有静默丢时长先例：10-05 的 `dso=0.0`，且存在休市期 7 次重复序列化）。改为**信封式判据** —— 只取主链日志内嵌的 `完整流程执行完毕 耗时` 计数器，与外部时间戳天然互证（实测偏差 <1.5s）。按此判据，本轮 **非回归、不立项**。

均值 **21974.5s**、标准差 **549.8s** ⇒ 本轮 **z ≈ +1.5σ**，且**仍低于 20261005 的 23091.5s**。
⇒ **判定：非回归、非极端值**。周期分布本身呈平台、无均值漂移，深挖 25 分钟无收益；deep_strategy 101.3min > 90min 预算属**常态**。 **90min 预算不得在复检轮内调整**（第 8 条）。原「O-79 周期创新高」条目**降级**。

### keepalive「陈旧」= 检测器假阳性（R2/R3，🟡 待立项）

| 观测 | 实测 |
|---|---|
| `monitor/pl5_keepalive.py` 顶层 import | 仅 `runpy / sys / pathlib` |
| `monitor/prevent_sleep.py` 顶层 import | `ctypes / logging / sys / time / datetime / pathlib` + `src.core.utils.logger` |
| 两者对 `pl5_proc_utils` 的引用次数 | **0 / 0** |
| 但 `scripts/_recheck_selfheal_freshness.py:213-217` 的依赖模型 | `deps = {f for f in mtimes if f in (name, "pl5_proc_utils.py", "__init__.py")}` —— 对**所有**常驻进程一律并上 `pl5_proc_utils.py` |

⇒ keepalive 的「陈旧」是**检测器口径过宽导致的假阳性**；guard 的确依赖它（`[GUARD-SELF]` md5 指纹），keepalive 并不依赖。
⚠️ 该脚本的处置提示还是**无条件**打印「自愈层已无法自愈（鸡生蛋僵局）… 唯一破局=外部重启 guard（红线）」——**会诱导运维去做红线动作**。

**本轮不修**（理由见行动清单 A3）：收紧依赖集合属「降噪类」改动，若将来 keepalive 真引入了共享依赖，会把真陈旧判成新鲜 ⇒ **引入 fail-open**；且其收益依赖已被退回的方案。正确做法是**按脚本实际 import 闭包动态求出依赖**，属设计改动，须单独立项 + 影子对照（第 8 条）。

### ⚠️ O-81 反向风险：检测器**假阴性**比假阳性更危险（Cody 补充，实测属实）

只修 dynXY 集合还不够，还有一个**方向相反、后果更大**的漏洞：

| 观测 | 实测 |
|------|------|
| `scripts/_recheck_selfheal_freshness.py:99-103` `_monitor_mtimes()` | `glob.glob(os.path.join(MONITOR, "*.py"))` —— **只采集 `monitor/` 目录** |
| ⇒ `prevent_sleep.py` 是否在依赖里 | **不在**。`deps` 只有 `(自身, pl5_proc_utils.py, __init__.py)` |
| ⇒ `src/core/utils/logger.py` 是否可能进入 | **绝无可能**（跨目录，不在采集范围）。但它已在 keepalive 依赖链上（`prevent_sleep.py` 第 17 行导入） |
| ⇒ 实际效果 | 改 `prevent_sleep.py` 后重跑检测器，keepalive 仍报 ✅ 新鲜；改 `src/core/utils/logger.py`（含 root FileHandler 配置）同理 |

**更要命的是自愈能力不对称（实测）**：

| 进程 | 自重载机制（md5 / hashlib / self-restart / GUARD-SELF 计数） | 行数 |
|------|------|------|
| `monitor/pl5_guard.py` | **4** —— 有 `[GUARD-SELF]` 联合指纹，改 `pl5_proc_utils.py` 会自重建 | — |
| `monitor/pl5_keepalive.py` | **0** | 26 |
| `monitor/prevent_sleep.py` | **0** | 54 |

⇒ **guard 能自愈，keepalive/prevent_sleep 完全不能**。即使检测器把它们正确标红，也没有自动修复路径。这正好解释了为什么 pid 4848 能一直停留在 2026-10-08 的字节码上 —— 不是没人发现，是**发现了也只能外部重启**。

**误导性提示（Cody 定级 🟠）**：该脚本第 281-284 行的处置提示位于 `if stale:` 分支内却**不区分是谁陈旧** —— 只要 keepalive 陈旧也会打印「自愈层已无法自愈（鸡生蛋僵局）… 唯一破局=**外部重启 guard**」，可能诱导运维去重启一个**健康且新鲜**的 guard。这正是第 7 条红线禁止的变相重启。
⇒ **多centering结论**：本轮已据此**撤回**基于 keepalive 陈旧的重启动议；O-81 立项范围需同时覆盖「假阳性（依赖集过宽）+ 假阴性（跨目录依赖盲区）+ 误导提示」三处。

### O-70 升级 🟠：审计门 fail-open + 审计后源码仍可改（R9 TOCTOU）

**① 门是 fail-open（R7）**：`monitor/pl5_guard.py:373-379` 只在**锁存在**时 defer。审计由 WorkBuddy `automation-1783408385184` 单点拉起；一旦不触发，**锁不存在 ⇒ 不 defer ⇒ 无告警 ⇒ 主链未经审计直接启动**。
- 与 2026-09-27 的 O-22 **不是同一处**：O-22 修的是「持锁时看不到 `lock_age`/持锁时长」（可观测性）；R7 指的是「**根本没锁**时无人拦也无人报」。两条代码路径不同，故 R7 成立且不复用 O-22 编号。

**② 审计放行后源码仍可被改，且放行只做「记名」不做「记内容」（R9）**：

| 观测 | 实测 |
|------|------|
| `logs/pre_cycle_audit_exit.json` 内容 | 仅 `{status, updated_at, exit_code}` —— **无任何哈希/内容指纹**，只记"谁跑完"不记"跑的是什么内容" |
| `results/pre_cycle_audit_20261014.md` mtime | **23:21:41.122** |
| 批量源码改动 mtime | `daily_check.py` **23:21:40.707**、`audit_gate_lock.py`/`_a2_higher_order.py` **23:21:40.691** |
| P3 深度代码体检耗时 | **935.3s**（倒推约 23:05:46 起跑） |

⇒ 审计报告落盘与源码改动**仅差 0.42s**；体检跑了 15.6 分钟，那批改动落在体检窗口的**最末一瞬**，几乎可以确定**未被本次体检扫到**，却拿到了 GATE_PASS。锁释放（23:21:48）→主链拉起（23:22:00）之间 **12 秒**是无人看管的窗口。

**⚠️ 证据强度分级（防过度解读）**：O-78 的「未提交代码已进入生产」由**直接证据**支撑（日志实际输出了只存在于新代码的「21:16」文案，不是推理）；但**mtime 先后只能证明"加载时已存在"，不能证明"报告产出后无人再改"** —— 后者需要哈希/指纹，当前不具备。

### ★ 主理人裁决（两位成员在三条上出现分歧，已裁定）

| 分歧点 | Cody | Rex | **裁定** |
|---|---|---|---|
| keepalive pid 4848 是否真的陈旧 | 报「陈旧」 | 反证：**不陈旧** | **采信 Rex**：其 import 闭包对 `pl5_proc_utils` 引用 0/0；依赖闭包 mtime 全部早于 born 2026-10-08 14:18:07 ⇒ 检测器**假阳性** |
| 我的「判决实验」是否可判 | — | — | **采纳 Cody 的批评：该实验不可判**。R1（不含指纹）与 R2（从未实现）**都预测"4848 不会自退"** ⇒ 无重启是**共同结论**，无区分力。定谳依据是**静态取证**：`grep -c "proc_utils" → 0/0`，直接证明 R1；R2 由 `md5|hashlib|self-restart|GUARD-SELF` 计数 0 独立证明。**两者相容且各自成立，无冲突。** |
| 是否需执行红线动作（重启） | 建议依提示重启 | **零重启**（提示措辞误导，会让运维误伤健康的 guard） | **采信 Rex**：本轮**零重启**，且 `restart_cap.json` 为 `{10-14, count 1}`、guard 9988 born 2026-10-14 12:34:05 全程未变 ⇒ **根本不存在重启需求** |
| 定级 | 🟠 | 🟠（最大） | **维持 🟠，不升 P0**（P0=阻断/已致损；当前生产健康，属潜伏缺陷） |

**条件升级规则（新增）**：出现下列任一情形立即无条件升 P0 并转事故流程 ——(a) 有人引用该误导提示实际重启了 guard/keepalive；(b) 22:56–23:25 窗口内出现非授权 restart；(c) 某周期因未经审计直接拉起而产出被污染结果。

### 遗留脚本处置（R10，🟢 不编号新 O）

| 观测 | 实测 |
|------|------|
| `scripts/create_scheduled_tasks.ps1` 是否含 `PreLaunch_FreeMemory` | **0 处**（`PL5_PreLaunch_FreeMemory` 由 `scripts/prelaunch_free_memory.ps1` 定义，已入库） |
| 该 ps1 会 Unregister 的任务 | `$allTaskNames` 7 个 `PL5_*` 旧任务（OS 上本就不存在） |
| `PL5_Watchdog` 设计周期 | `-RepetitionInterval (New-TimeSpan -Minutes 5)` |

⇒ 运行它会**净删除 7 个已不存在的旧任务**，不会杀在线的 guard/keepalive/sentinel；且它**不会**重建 `PL5_PreLaunch_FreeMemory`。**但它同时是"已注册"幻觉的来源**（`git ls-files` 可查、OS 查不到）。
**处置**：不编号新 O，登记为 O-78 待提交文件风险清单备注 —— ⛔ **任何人不得在生产机上执行 `scripts/create_scheduled_tasks.ps1`**（当前唯一在册的 `PL5_PreLaunch_FreeMemory` 由 `scripts/prelaunch_free_memory.ps1` 维护，该脚本不负责它）。
⛔ 修不动且不修：任何 `pl5_guard.py` 改动都要等 guard 下次外部重启才生效（红线）；正确做法是把「审计完成/成功」做成**正向证据校验**（详见行动清单 A2）。

### ★ O-78（🟠 治理·非阻塞）工作树漂移：本轮生产运行的是未提交代码

| 维度 | 实测 |
|------|------|
| **源码/配置口径（本报告统一采用）** | **110 个 .py** = src 58 + scripts 51 + workflows 1 |
| 全部 .py（含 tests） | 123（= 源码 110 + tests 13） |
| `git status --porcelain` 总行数 | 161 = 151 已改 + 10 未跟踪 |
| 未提交 diff 规模 | **+14404 / -5150 行** |
| 启动前（≤23:22）已改动的生产 .py | **64 个**（含 23:21:40 的 109 文件批量编辑批次） |
| 生产实锤 | 主链 L242660 `✓ 预测和邮件发送在21:16前完成` ← 仅存在于未提交的 `_send_report_deadline_hm()` |

**构成拆解**（非「仅注释级」，Cody 复核补充）：

| 类别 | 代表 | 规模 |
|------|------|------|
| 注释级（移除多余 `# noqa: F401`） | ~109 个文件 mtime 2026-10-14 23:21:40 | 1/1 行 ×N |
| **功能性·未提交** | `src/core/observability/oc_control.py` | +200/-28 |
| | `tests/conftest.py`（O-8 生产写路径隔离增强） | +145/-53 |
| | `scripts/create_scheduled_tasks.ps1` | +62/-51 |
| | `scripts/run_oc_apply.py` | +34/-11 |
| | `src/app/auto_scheduler_v8.py` | +16/-2 |
| | `src/app/analyze_and_send.py`（20:15 → 配置驱动 21:16） | +45/-12 |
| | `src/ai/api.py`（时间表缺省值 13:00→14:01、15:00→16:01） | +4/-4 |

⛔ **未自动提交** —— 第 7 条红线明确「不得自动化定时 commit 工作树」。已改为：新增**只读**检测器 + 登记，交客户人工确认。

### 落地修改（commit `ccf084f`，未 push）

| # | 改动 | file:line | 说明 |
|---|------|-----------|------|
| 1 | **O-78a**：`build_trajectory` 预测档案解析失败改为三态留痕 | `src/core/observability/oc_trajectory.py:44-64, 73-81` | 原 `except Exception: pass` ⇒ `predicted` 恒空 ⇒ `has_prediction` 一律退化为 `None`，**档案损坏**与**未提供档案/空档案**不可区分，OC 覆盖率被静默压低且调用方零提示。改为新增 `archive_source: {path, given, readable, error}`；**`has_prediction` 计算式一字未动**（True/False/None 语义不变） |
| 2 | **O-78b**：新增只读检测器 | `scripts/_recheck_worktree_drift.py`（新文件） | 按 porcelain 严格 `XY<space>path` 解析；区分「生产路径 .py」「启动前已改动」；exit 0/2/3；**只检测不修** |
| 3 | 回归锁 | `tests/unit/test_o78_oc_trajectory_archive_visible.py`（新文件，5 用例） | 断言**行为**非文本：损坏⇒readable=False+error 非空；未提供⇒None；空档案⇒True；旧三键仍在（向后兼容） |

**等价性证明（A/B，旧版经 `spec_from_file_location` 从 `backups/20261015_063935_oc_trajectory.py` 加载）**

| case | old == new（去新键） | new archive_source |
|------|---------------------|--------------------|
| 字典档案 | **True** | readable=True / error=None |
| 列表档案 | **True** | readable=True / error=None |
| 空档案 | **True** | readable=True / error=None |
| 损坏档案 | **True** | readable=**False** / `JSONDecodeError: Expecting property name...` |
| 未提供档案 | **True** | readable=**None** |

**复检三件套**：`py_compile` OK；`ruff` 三文件 **All checks passed**；定向 **5 passed** + 关联 **40 passed**（`test_observability_center.py`）；`pre_deploy_smoke` **exit 0**；产后 guard 9988 / keepalive 4848 存活、无 pipeline 进程。

### 计划任务与自愈兜底（成员 S1/S5 复核结论）

| 项 | 实测 | 判定 |
|----|------|------|
| `scripts/create_scheduled_tasks.ps1` 定义 14 个 `PL5_*` 任务（`$TaskNamePrefix="PL5_"` + DataFetch/Evaluate/Optimize/Train/SendReport/Monitor/Watchdog 等） | OS 实际仅 `PL5_PreLaunch_FreeMemory` 1 个 | 🟢 **历史漂移**：现架构为「scheduler v8 单日循环 + guard/sentinel 自愈」，不再按步骤拆任务。仅文档/脚本过时，非缺陷 |
| guard 是否有兜底拉起 | **有** —— `WB_DataCycleSentinel`（每 5min，`python monitor/cycle_sentinel.py`）docstring 明确「Restores whichever component is missing (keepalive / guard / pipeline)」；`PL5_PreLaunch_FreeMemory` 与 `WB_WorkflowSnapshot` 不承担 | ✅ 非单点 |
| keepalive 仍为 4848 的原因 | 它**未缺失**，sentinel 只补缺失组件，不会主动重启存活进程 | ✅ 设计行为 |
| 测试是否污染生产 span 日志（成员 S3） | 备份 `backups/20261015_064612_oc_bus_runtime.jsonl` → 跑 `tests/unit/test_o77_task_return_false_shadow.py`（6 passed）→ md5 **63fefaa6… 前后一致** | ✅ O-8 隔离**当前有效**；⚠️ 但该隔离实现位于**未提交的 `tests/conftest.py`**，随 O-78 一并需人工落盘 |

### 下阶段再查：其余静默异常（**本轮不修**）

| # | 位置 | 归属 | 本轮判定 |
|---|------|------|---------|
| 1 | `src/app/analyze_and_send.py:42` | **未提交 WIP** | 不在 committed 代码；如不由 owning session 修，易被误认定为误报。**登记待议** |
| 2 | `src/app/auto_scheduler_v8.py:1301`（`_oc_emit_span`） | 已提交（4430b01 OC v2） | **不建议降级为一律 logger.exception**：`_oc_emit_span` 在 16 步 chokepoint 内，观测打点异常若抛出会污染主链控制流。**设计回路 ≈ 专家反馈的 `_oc_emit_span` 组内消化** |
| 3 | `src/core/observability/oc_runtime.py:47` | 已提交 | 降级日志兜底内的最内层 `pass`，进程内已有 `_DEGRADED_COUNT` 计数凭证（非全静默） |
| 4 | `src/core/observability/oc_trajectory.py:53` | 已提交 | **已修**（本轮 O-78a） |

---

## 8. 观察项清单更新（2026-10-15 终版）

| 编号 | 状态 | 摘要 |
|------|------|------|
| **O-78** | 🟠 **新登记** | 工作树漂移：161 未 tracking 文件，64 个生产 .py 在启动前改动且**已进生产**；治理动作=人工提交或回滚。只读检测器已落地 |
| **O-79** | 🟡 **观察项（初稿「近期新高」已证伪，但不降格为「仅记账」）** | 周期 **6h20m46s**：9 轮均值 21974.5s / sd 549.8s ⇒ **z ≈ +1.5σ，非回归**。但⚠️ **余量偏薄**：含降级样本上界 23091.5s（10-05，失败 8）距本轮仅 **245.7s（4.1min）**；**干净周期上界无可靠样本**。⇒ 保留触发条件，不降格。 **触发即转立项**：(a) 下一轮 training 仍落高模**且** > 2699.4s；或 (b) 周期总时长突破 **23091.5s**。 |
| O-74-D | 🟡 待实战验证 | 连续**第 2 轮**首轮即成功 ⇒ 重试分支日志恒 0、锁回滚恒 0。**「无错误日志」不可读作「已验证」**。计至连续 5 轮再考虑维护窗口内受控故障注入 |
| O-62 | 🟡 **部分兑现 + 假阳性** | guard 已获授权重启（**9988 新鲜**，O-62 治本对 guard 已兑现）；keepalive 4848 的「陈旧」经实测为**检测器假阳性**（其 import 闭包不含 `pl5_proc_utils`，引用数 0/0）⇒ 针对 keepalive 的**红线重启需求不成立**。检测器口径修正列为 O-81 立项项 |
| O-73 | 🟡 已兑现 | 两项收益（常量下沉消「第二真源」、defer 冷却可见性）**均已随 guard 9988 生效**：实测 defer 日志带 `defer_held` 字段、间隔 60s、冷却 5min |
| O-77 | 🟡 频次 0 | `[O-77][TASK-RETURN-FALSE]` 本轮 **0 条**（无任务返回 False），保持纯观测不改判定 |
| O-46 | 🟡 未达门 | z=**+1.26** / peak +1.84 / MC p=**0.09284**（上轮 +1.34/0.0793），判据冻结 |
| O-35 | 🟡 判据级 | 2026274 最薄位 **qian margin 1.500e-04**（历史最薄，上轮 9.9e-4）；max\|Δp\| 五位置全 **0.000e+00** |
| O-23 / O-15 | 🟡 贴顶 | COPULA-RAMP **5**（5/5 全位置命中）、TOPK-MARGIN **5**，连续第 2 轮贴顶未破 |
| **O-70** | 🟠 **升级** | 审计门 **fail-open**：`pl5_guard.py:373-379` 只看锁存不存在、不校验审计是否完成/成功；审计自动化不触发 ⇒ 无锁 ⇒ 无 defer ⇒ **主链未经审计直接启动且零告警**。修 guard 须外部重启（红线）⇒ 改为「正向证据校验」单独立项（见行动清单 A2） |
| **O-81** | 🟡 **新登记** | `_recheck_selfheal_freshness.py` 依赖集合硬编码（对所有常驻进程一律并上 `pl5_proc_utils.py`）⇒ keepalive 假阳性；且处置提示无条件打印「唯一破局=外部重启 guard」会诱导红线动作。应改为**按脚本实际 import 闭包动态求依赖**并做影子对照 |
| 磁盘/归档 R7 | 🟢 低优先 | `logs/` 占用 **317MB**；`main.log`、`pl5_keepalive.log` 未压缩（多数日志有 `.gz`，这两个没有）。长期观察项 |
| O-59 残留 | 🟢 不立项 | 149/200 期 `fused_probs` 为空（全部为历史早期），**近 10 期无一受影响** |
| O-39 / O-71 / O-72 / O-29 | 🟢 低优先 | 维持原状 |

## 9. 上轮 10 条必查兑现情况

| # | 必查项 | 结果 |
|---|--------|------|
| ① | O-74-D 实战验证 | ❌ **未获验证**（首轮即成功，连续第 2 轮） |
| ② | 对账 2026273 | ✅ reconciled，Top-8 4/5 |
| ③ | O-62/O-73 是否获授权 | 🟡 guard 已重启（9988）部分兑现；keepalive 未兑现 |
| ④ | TOPK-MARGIN/COPULA-RAMP 是否破 5 | ✅ 均 = 5，未破 |
| ⑤ | `[O-77][TASK-RETURN-FALSE]` 频次 | ✅ 0 条 |
| ⑥ | 门禁顺序 exit 0 | ✅ |
| ⑦ | 断号仍 5 期 | ✅ |
| ⑧ | 过程监控 PSI 出数 | ✅（注明出具方=审计启动前快照） |
| ⑨ | O-46 轨迹 | ✅ z=+1.26 / peak +1.84 / MC p=0.09284，未达门 |
| ⑩ | 新期 maxdiff 是否回 0 | ✅ 0.00e+00 |

**10/10 已核对**（其中 ① 为未获外部触发，非系统缺陷）。

---

## 🔧 本轮修复落地（F1/F2，commit `ef32d7e`）

> 触发：客户指令「**修复检查出的问题**」。按「低风险先做、红线留给人工」原则，本轮**只修可安全落地的检测器缺陷**，凡涉红线（改 guard 须外部重启 / 自动 commit 工作树）一律**不落代码、只升级检测能力**。

### F1 — O-81 自愈新鲜度检测器三重缺陷（`scripts/_recheck_selfheal_freshness.py`）

| 缺陷 | 修法 | 证据 |
|------|------|------|
| **① 假阳性**：依赖集合硬编码，对**所有**常驻进程一律并上 `pl5_proc_utils.py` ⇒ keepalive 被误判陈旧 | 新增 `PROC_DEPS` **显式依赖表**（按各脚本真实 import 分别登记）+ `_source_mtimes()`（覆盖 `monitor/` 与 `src/`） | 修后 exit **2 → 0**，输出「pl5_guard.py … 新鲜 / pl5_keepalive.py … 新鲜」 |
| **② 假阴性**：跨目录依赖盲区（`src/core/utils/logger.py` 等未纳入 mtime 比对） | `_is_local_dep()` + `_dep_covered()` + `_check_deps_coverage()` **AST 防漏登记自检** | 自检立即抓到首次漏登记的 `logger.py` ⇒ 补登记后缺口清零（**防 fail-open 机制当日生效实证**） |
| **③ 误导提示**：无条件打印「唯一破局=外部重启 guard」，会诱导运维误伤**健康**的 guard | 处置提示改为**按陈旧方动态生成**：仅 guard 自身陈旧才提重启；否则打印「⚠️ 陈旧方为 X，**不是 guard** ⇒ **不得据此重启 guard**」 | 见测试 c4（最高优先级用例） |

**新增回归锁** `tests/unit/test_o81_selfheal_freshness_deps.py`（**6 passed**，monkeypatch 注入 procs/mtimes）：
- c1 消除假阳性（仅 `pl5_proc_utils` 更新时 keepalive 不得判陈旧）
- c2 / c2b 消除假阴性（`prevent_sleep.py` / `logger.py` 更新必须被检出）
- c3 不退化（guard 真陈旧仍须检出）
- **c4（最高优先）** 陈旧方为 keepalive 时，输出不得含「外部重启 guard」
- c5 `PROC_DEPS` 覆盖自检必须干净

### F2 — O-70 审计门 fail-open 的**检测侧**补强（`scripts/_recheck_audit_gate_order.py`）

> ⚠️ **这不是 O-70 的治本修复**。fail-open 的根因在 `monitor/pl5_guard.py:373-379`（只看锁存不存在），修它须**外部重启 guard = 红线**。本轮改为**正向证据校验**，让复检能**主动揪出** fail-open 场景。

| 项 | 修法 |
|----|------|
| 旧判据 | 仅 `t_audit_exit <= t_launch`（**只证"审计先于主链"，不证"审计成功"**） |
| 新判据 | 扩为**三个正向条件**：①摘要属本轮窗口（`AUDIT_MAX_AGE_SEC = 6h`）②`status==finished && exit_code==0` ③输出新增 `审计 attest : status=… exit_code=…` 行 |
| 修后实测 | exit **0**，输出「审计 attest : status=finished exit_code=0 / 判定: ✅ 合规（审计先收口 12s + attest 属本轮 + 状态/退出码正常）」 |

### 落地验证（主理人实测，全部通过）

| 检查 | 结果 |
|------|------|
| `py_compile` 两脚本 | OK |
| `ruff`（只读，未 `--fix`） | All checks passed |
| F1 freshness | **exit 2 → 0**（假阳性消除） |
| F2 audit_gate_order | **exit 0** + 新增 attest 行 |
| `pytest test_o81_…` | **6 passed** |
| `pre_deploy_smoke.py` | **SMOKE_EXIT=0**（"✅ 全部通过：今晚 23:01 可安全加载新代码"） |
| `git commit` | **`ef32d7e`**（本地，未 push） |

### 本轮**未**落代码的红线项（留人工）

| 项 | 为何不落 |
|----|---------|
| O-70 治本（改 `pl5_guard.py` 加正向门） | 改 guard 须**外部重启**才能生效 = 红线；且须 A/B + 窗口避让（22:56–23:25） |
| O-78 工作树漂移（161 文件） | ⛔ **禁止自动 commit 工作树**；须人工确认提交或回滚，本脚本只检测不改 |

---

## ✅ 行动清单（按优先级）

| # | 行动 | 负责角色 | 紧急度 | 预期完成 |
|---|------|---------|--------|---------|
| **A1** | **人工确认并提交（或回滚）161 个未 tracking 文件**，为本轮已在生产运行的未审阅代码补回滚锚点；提交后重跑 `_recheck_worktree_drift.py` 验 exit 0 | 客户 / 工程督导 | **P0** | 下轮前 |
| **A2** | **O-70 fail-open 立项**：把审计完成/成功做成**正向证据校验** —— 新增只读校验器：主链拉起前以 `logs/pre_cycle_audit_exit.json` 的 `status=finished&&exit_code=0&&updated_at 在窗口内` 作为放行证据，缺失即**主动 defer + 升级告警**；替代「只看锁存不存在」 | 客户（授权）/ Rex / Tessa | **P1** | **🟡 检测侧已落地**（F2 `_recheck_audit_gate_order.py` 正向三条件）；**治本须改 guard=红线**，待授权单独立项 |
| **A3** | **O-81 立项**：`_recheck_selfheal_freshness.py` 依赖集合改为**按各脚本实际 import 闭包动态求解**，先影子对照新旧判定；同步把「唯一破局=外部重启 guard」的无条件提示改为**仅在 guard 自身陈旧时**打印 | Tessa / Cody | P1 | **✅ 已落地**（F1，commit `ef32d7e`）：PROC_DEPS 动态依赖 + AST 覆盖自检 + 动态处置提示 + 6 用例回归锁 |
| A4 | 复检流程固化：每轮先跑 `scripts/_recheck_worktree_drift.py --launch "<主链启动时刻>"` 并写入双证据链 | 工程督导 | P1 | 下轮起 |
| A5 | 补支 `_recheck_worktree_drift.py` 单测：`_git()` 注入假 porcelain 输出锁定 0/2/3 三态（尤其 `?"..."` 非 ASCII 路径与 `git` 缺失 rc=-2/超时 rc=-3 分支） | Tessa | P2 | 下轮起 |
| A6 | 周期耗时表**以本报告 §7 订正版为准**，后续每轮追加；不再单独立项（已判定非回归） | Rex | P2 | 常态 |
| A7 | `analyze_and_send.py:42` 静默异常：由 owning session 补 WARNING 留痕（语义不得改） | 待定 | P2 | 下轮确认 |
| A8 | ~~keepalive 重启~~ **撤回** —— 经实测为检测器假阳性，keepalive 不依赖 `pl5_proc_utils`，**不构成红线重启理由** | — | — | 已撤回 |
| A9 | 日志归档：`logs/` 317MB，`main.log` / `pl5_keepalive.log` 未压缩 | Rex | P3 | 观察 |

---

## ⚠️ 待完善 / 已知局限

- ** healing tip**：Git 健康检查 `dirty` 计数为**所有**文件，`_recheck_worktree_drift.py` 只统计生产路径 `.py` ⇒ **Git 健康检查会先于漂移检测器报警**，本轮先行 goal 未被 D-2 采纳（避免把检查器降级）。
- `_recheck_worktree_drift.py` 未做单元测试；`?"..."` 非 ASCII 路径（如 `PL5代码审查报告与优化建议方案_20261005.docx`）依赖 `path.startswith/endswith('"')` 判断，未用 `git config core.quotepath` 校验。
- git 不可用退化为 exit 3；subprocess 硬超时 30s，`git status` 在 dirty worktree 上若超 30s 会被误判为失败。
- O-74-D 重试路径仍未实战验证 ⇒ 现有 5 类瞬时故障 coverage 为**静态保证**，非运行期证据。
- 电极 tip：`_recheck_selfheal_freshness.py` 的 keepalive 陈旧判定基于 mtime 比较，keepalive 是否**真正依赖**被改动的 `pl5_proc_utils.py` 内容尚未做依赖分析（属下一轮立项）。
- 本报告数字均为主理人实测；成员结论经第二命令 trust-but-verify 复核后才写入。

---

## 📚 数据来源 & 成员产出索引

- **Cody（代码审查师）产出**（已收到并逐条 trust-but-verify）：独立复核主理人三条发现（工作树漂移 / 静默异常 / pytest 超时）**全部属实**，并完成 4 处修正或扩充：
  1. **统计口径修正**：未 tracking 应记 **161**（151 改 + 10 未跟踪），主理人初稿的「151 未提交 + 10 未跟踪」属重复计数 —— **已采纳**。
  2. **评分公式顺序修正**：实测 `scripts/daily_check.py:187-191` 为 `score = 100 - …` → `max(0, int(score))` → `(not pytest_ok) min(score, 50)`；即**先归零后封顶**，与 10-14 报告所述「先封顶 50 再压到 0」不同 —— **已采纳，本报告以此为准**。
  3. **静默异常归属修正**：`auto_scheduler_v8.py:1301` / `oc_runtime.py:47` / `oc_trajectory.py:53` 均已在**已提交** ROM（`67ba7b1` 等 OC 系列）中存在，与 10-13 报告的差异来自审计扫描面扩大（294→303 文件），**不是本轮新增**；真正由未提交 WIP 引入的只有 `analyze_and_send.py:42` —— 主理人已用 `git show <rev> | ast` 双命令复核属实。
  4. **漂移构成补充**：除 23:21:40 的注释级批次外，还有 `oc_control.py +200/-28`、`tests/conftest.py +145/-53`、`create_scheduled_tasks.ps1 +62/-51`、`run_oc_apply.py +34/-11`、`auto_scheduler_v8.py +16/-2` 等**功能性未提交改动** —— 已逐个 `git diff --numstat` 复核属实并补进 §7 表格。
  - Cody 另提 3 条新发现：**均已复核但降级** —— ① `create_scheduled_tasks.ps1` 14 个 `PL5_*` 任务 vs OS 仅 1 个 → 经查 `WB_DataCycleSentinel` 承担 missing 组件恢复，**历史漂移非缺陷（🟢）**；② 测试污染生产 span 日志 → md5 比对证伪当前污染，但保护实现在未提交 `conftest.py`（已并入 O-78 提示）；③ 临时探针 `scripts/_recheck_tmp_procscan.py` 误入库 → 主理人在 Cody 报告前已删除（`ls` 报错 no such file），**D-2 按 diff：不采纳**（保留 Guard 现有 calc）。
- **Rex（SRE 工程师）产出**（已收到，8 条建议，**4 条属实并推翻主理人初稿，2 条证伪撤回，2 条改登记**）：
  - **R1 已实施**：补 `_recheck_worktree_drift.py` 单测 + `--launch` 参数（`-1` 哨兵兼容），并加入每轮必跑 —— 已采纳写入 A4/A5。
  - **R2/R3（★ 推翻初稿）**：keepalive「陈旧」是**检测器假阳性** —— `pl5_keepalive.py` 顶层仅 import `runpy/sys/pathlib`、`prevent_sleep.py` 仅 `ctypes/logging/sys/time/datetime/pathlib`+`src.core.utils.logger`，**两者对 `pl5_proc_utils` 引用数 0/0**；而 `scripts/_recheck_selfheal_freshness.py:213-217` 对**所有**常驻进程一律并上 `pl5_proc_utils.py`。**主理人已用 grep 双向复核属实** ⇒ O-62 keepalive 红线重启理由**不成立，已撤回**。
  - **R4（★ 推翻初稿）**：周期耗时初稿把 8 轮历史**按日志文件名错位一行**（5h54m02s 实为 20261009 而非 20261010）；历史窗口最大是 **20261005 的 23091.5s（6h24m52s）**，本轮 22845.8s 仅 **z ≈ +1.5σ** 且低于该值 ⇒ **O-79「近期新高」判定证伪，降级为非回归**，周期亦无均值漂移趋势。压缩档数据已逐个 `zcat` 复核。
  - **R5**：O-73 收益实测**已兑现** —— defer 日志带 `defer_held`、间隔 60s、冷却 5min。**主理人复核属实**。
  - **R6**：职责栅栏 —— 尘埃定时作业号与 Mission 计时分离。**未采纳**（当前职责边界已清晰，新增约定收益 < 认知成本）。
  - **R7（★ 重大）**：O-70 **fail-open** —— `monitor/pl5_guard.py:373-379` 只在锁存在时 defer，**若审计自动化不触发则无锁、无 defer、无告警，主链未经审计直接启动**。主理人已读源码复核属实 ⇒ O-70 由 🟡登记 **升级为 🟠**（行动 A2）。
  - **R8**：`[GUARD-START]` 启动留痕缺失问题 —— 实测 10-14 15:24:05 / 15:24:34 / 15:24:58 / 10-15 01:11:05 共 **4 次启动记录**，实为**误报**（留痕仅在启动时刻晚于 `monitor/` mtime 时输出）。已降级为低优先登记，**不立项**。
- 本轮 dispatcher 流程 tee Cookbook：Cody 与 Rex 并行后台只读交叉复核；**成员结论全部经第二命令 trust-but-verify 后方写入**（本轮纠偏 4 处：161 计数、评分公式、静默异常归属、周期耗时错位 + 新增 O-70 fail-open）。

---

> 本报告由工程保障团队 AI 协作生成，关键决策请由人类工程负责人复核。
