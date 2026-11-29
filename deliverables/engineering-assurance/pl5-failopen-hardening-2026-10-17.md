# PL5 空窗期「fail-open 归零」加固报告 · 2026-10-17

> 工作目录 `F:/PL5` ｜ 分支 `fix/dtz-stage1-nonhotpath`（无远端，**未 push**）｜ 窗口：2026-10-17 07:50 → 08:2x（上轮主链 10-16 23:01:37 锚定，下轮审计门 21:55）
> 授权依据：客户 2026-09-25 全面授权（可修复与升级，允许本地 commit，**禁止 push**）
> 本轮**未 commit**：所有改动留在工作树，等待人工确认后提交（含 O-78 漂移一并人工处置）

---

## 📌 TL;DR

空窗期集中清理上轮复检遗留的 **O-95 fail-open 欠债**，共落地 **8 类修复 / 3 个源文件 + 2 个新测试文件**，并**发现并处置一起由测试隔离缺陷导致的生产污染事件**。

- **独立复核（2 名专人，对抗式探针，共 2 轮）**：`verify-rac` → `run_audit_clean` 侧 **3/3 PROVEN**（含反竞态对抗）；`verify-audit` → `pre_cycle_deep_audit` 侧 **4/4 PROVEN**，二轮跟进 **F-A / F-B 亦 PROVEN**；两名复核者各自报出的残留项均在实施中被闭环。
- **统一闸门**：`py_compile` OK ｜ **114 passed** ｜ ruff **零新增 code** ｜ `pre_deploy_smoke` **exit 0** ｜ 生产 **零写入**。
- **红线项未动**：O-70（guard 治本，须授权+外部重启）、O-78（工作树漂移，不得自动 commit）、`monitor/pl5_proc_utils.py`（改动触发 guard 自重载）、O-82（门限类，须立项）。

---

## 一、为什么做这一轮

上轮复检（`recheck-pl5-daily-cycle-2026-10-17.md`）确认了 O-70「审计门 fail-open」的**首次真实兑现**，并顺带由代码审查列出若干**同族缺陷（O-95 欠债）**：门控链路上多处「失败只 print / 无证据却放行 / 通知通道断开」的静默失效点。本轮的判据只有一条：

> **判据**：门控链路上的每一个「降级/失败」事实，必须**机器可读可见**（写进 exit.json / 报告 / 告警邮件 / logger），且**不得因无证据而放行**。

---

## 二、本轮修复清单

| # | ID | 文件:行 | 问题（修复前） | 修复 | 独立验证 |
|---|----|---------|---------------|------|---------|
| 1 | **O-88** | `run_audit_clean.py:80-87` | `_KEEP_ENV_KEYS` 丢弃 `PL5_EMAIL/PL5_AUTH_CODE/PL5_RECIPIENT` → 逃逸审计进程 `os.environ.get` 恒为空 → **GATE_BLOCK 告警邮件永远发不出**（长期静默） | 白名单加回 5 个 `PL5_*` 凭据键 | verify-rac **PROVEN**（真实 env 枚举：保留键 ∩ 守卫向量 = ∅；运行时捕获 `env=` 同一对象，凭据到达子进程、`PYTHONPATH` 被剥离） |
| 2 | **D-6** | `run_audit_clean.py:493-509` | `_schtasks` 无 `timeout`/`encoding`/`except` → schtasks 挂起会**卡死整个 wrapper**（审计流程停摆） | 60s 超时 + GBK 解码 + 异常合成 `CompletedProcess(124/125)`，不抛 | verify-rac **PROVEN**（超时→124 / 异常→125 / happy path 透传 kwargs / 真实 `cmd /c echo` 返回 str） |
| 3 | **D-4** | `run_audit_clean.py:183-204, 546/551/575, 670-679, 683-692` | 逃逸创建失败 / kill-switch 回退 / 门锁创建失败**只 print**；且早退与超时分支**硬编码 note 覆盖**降级事实 | `_DEGRADED_NOTES` + `_note_degraded()` / `_degraded_note()` / `_note_with_degraded()`；所有收口路径（含超时）写入 exit.json | verify-rac **PROVEN**（含**反竞态**：任务上下文已写 `finished/0` 时超时不覆盖） |
| 4 | **C-1** | 同上 | 门锁创建失败只 print、未进 exit.json | `_gate_degraded` + note | verify-rac **PROVEN**（同上） |
| 5 | **E-1** | `pre_cycle_deep_audit.py:604-627, 649-657` | `blocking=True` 阶段**超时/异常硬编码降级 WARN** → `blocking_fail` 只筛 `FAIL` → **阻塞门静默 fail-open 放行** | 阻塞门超时/异常 → `FAIL`（非阻塞保持 WARN）；`fail_count` 提取失败仍 WARN 但补 `G_ALERTS` 留痕 | verify-audit **PROVEN** |
| 6 | **C-3** | `pre_cycle_deep_audit.py:781-800` | daily_check 报告**缺失/解析失败只追加 detail**，登记 0 项 → 审计「看起来全绿」 | 两个失败分支各登记 `DEBT` Issue（`P3/report-missing` / `P3/report-parse-failed`），进报告 + 告警邮件 | verify-audit **PROVEN**（追踪证明 DEBT **不会**被 RVR 转成 BLOCK） |
| 7 | **C-2** | `pre_cycle_deep_audit.py:1469-1473` | 锁处置失败只 `print`（无人值守任务上下文极易漏看） | 补 `logger.warning(..., exc_info=True)`，并去掉会持续漂移的硬编码行号 | verify-audit **PROVEN**（注入 unlink 失败捕获到告警原文） |
| 8 | **⑨** | `pre_cycle_deep_audit.py:80, 1335-1350, 154-158, 1411, 1552-1568+` | 门锁新鲜度按 **mtime** 判 45min，而审计**从不刷新**、预算 90min（实测 21-23min）→ 超 45min 时 guard **提前放行主链** | `_GATE_LOCK_OWNED` + `_refresh_gate_lock_mtime()`，在**阶段边界**与 **RVR 循环内每轮**刷新 mtime（无心跳线程） | verify-audit **PROVEN**（对**真实** `pre_audit_lock_active()` 断言：44min 旧+持锁刷新→True；50min 旧不刷新→False；非持锁→mtime 不变） |
| 9 | **F-A** | `pre_cycle_deep_audit.py:1245-1256, 1611` | `blocking_fail` 由 `Phase.status` 直驱 `code=2`，而 `send_alert_email` 只扫 `G_ALERTS/G_REPAIRS/G_ISSUES` → **阻塞门 FAIL 一条邮件都发不出** | 新增 `_alert_blocking_fail()`，在 `send_alert_email` 之前调用 | verify-audit **PROVEN**（AST 断言 1611<1659 且同函数；注入假 EmailSender 证明正文含「阻塞门未过」） |
| 10 | **F-C/F-D** | `pre_cycle_deep_audit.py:1469-1473, 1624-1631` | 过期行号文案；门决策处**未记录真实爆炸半径** | 改文案 + 补注释（**不改行为**） | verify-audit 确认 `@@ -1399 +1469,5 @@` / `@@ -1527,0 +1624,7 @@` 两个 hunk **零可执行语句变更** |
| 11 | **测试隔离** | `test_audit_clean_schtask.py:48-50` | fixture **未隔离** `LOG_DIR` / `_RUN_LOCK_PATH` / `create_gate_lock_at_entry` → 跑测试会**写生产 `logs/`** | 补 3 处重定向/桩 | verify-rac **PROVEN**（纳秒级 mtime 前后一致） |

---

## 三、🚨 本轮发现的生产污染事件（自查自纠）

### 3.1 现象
复核期间在空窗期发现**真实生产门锁**：

```
logs/pre_cycle_audit.lock  {pid:2776, created:2026-10-17T07:57:11,
                            blocked:false, reason:"pre-cycle audit running"}
logs/pl5_guard.log:  [07:57:49] [INFO] pre-cycle audit lock held -> defer pipeline launch:
                     ... lock_pid=2776 lock_age=37.4s
```

即 **guard 正在按一个测试残留的锁推迟主链**。

### 3.2 根因（verify-rac 用重定向实验定位）
`scripts/test_audit_clean_schtask.py`（上轮 O-93 引入，**不在 `pytest.ini` 的 `testpaths` 内**）的 `isolated` fixture 只 patch 了 `EXIT_FILE/_schtasks/time.sleep`，**漏隔离**三处：
- `rac.LOG_DIR` → `_run_inline` 会 `open logs/pre_cycle_audit_run_<date>.log`；
- `rac._RUN_LOCK_PATH` → `run_mutex` 会 `open logs/pre_cycle_audit_run.lock`；
- `create_gate_lock_at_entry` → `_dispatch` 会**真调 `write_audit_lock` 写生产门锁**（`reason` 与采集到的锁完全一致）。

### 3.3 影响与处置
- **实际影响 ≈ 0**：主链 23:01 才到期，陈旧锁本会在 08:42（45min 老化）被 guard 自行清除；不触碰任何生产数据。
- **处置**：确认持有者 `pid 2776` 已死 → 判定陈旧 → 清除门锁 + 0B 运行日志（guard 的 stale 清理语义完全一致）。**未删除任何真实运行日志**（真实 run log 均 ~3KB @22:xx）。
- **防复发**：`test_audit_clean_schtask.py:48-50` 补齐隔离；**并已实测复验**：字面跑该测试后 `logs/` **无新产物、无 mtime 变化**。

### 3.4 副产教训（已写入工作记忆）
> `git status --porcelain logs/` 对泄漏检测**完全无效**（`logs/` 被 `.gitignore` 忽略，恒为空）。检测生产写入必须用 **`ls -la` / `md5sum` 快照**（最好含纳秒 mtime）。

---

## 四、独立复核（对抗式，非自测）

两名复核者均为**全新视角**、使用自写 harness，且**只读**（未改仓库）。所有结论经主理人复算。

### 4.1 `verify-rac` → `run_audit_clean.py`（O-88 / D-6 / D-4+C-1）

| 项 | 判定 | 关键原始证据 |
|---|---|---|
| FIX1 O-88 | **PROVEN** | 真实 env 中 保留键集合 ∩ 守卫向量集合 = **∅**；`subprocess.call` 的 `env=` 与 `build_clean_env()` 返回**同一对象**；`PL5_EMAIL` 到达、`PYTHONPATH` 未到达 |
| FIX2 D-6 | **PROVEN** | 超时→`rc 124`、异常→`rc 125`、happy path `{'capture_output':True,'timeout':60,'encoding':'gbk','errors':'replace'}`；真实 `_schtasks(["cmd","/c","echo","hi"])`→`rc 0`、`type(stdout)=str`、`repr='hi\n'` |
| FIX3 D-4/C-1 | **PROVEN**（由 PARTIALLY 升级） | R1 `"note":"spawn failed: spawn ENOENT；GATE_DEGRADED_X"`；R2a `"venv python missing；GATE_DEGRADED_X"`；R2b `"audit script missing；GATE_DEGRADED_X"`；R3 `{"exit_code":4,"note":"AUDIT_WAIT_TIMEOUT…；AUDIT_GATE_DEGRADED…"}` |
| **反竞态护栏** | **PROVEN** | 构造「任务上下文已写 `finished/exit_code=0`」+ 强返超时 → exit.json **保留 0 未被改写**；对照「未写」→ 写出 4。二者对照证明 `_read_exit() is None` 判据真实生效 |
| 测试隔离 | **PROVEN** | 字面跑 `pytest scripts/test_audit_clean_schtask.py`（11 passed）→ 门锁/run-log 前后均不存在，`run.lock` mtime 恒 `06:52:48.974045200` |

### 4.2 `verify-audit` → `pre_cycle_deep_audit.py`（E-1 / C-3 / C-2 / ⑨）

| 项 | 判定 | 关键原始证据 |
|---|---|---|
| E-1 | **PROVEN** | 4 用例（blocking/non-blocking × 超时/异常）；`blocking_fail` 仅筛 `status=="FAIL"` 的语义确认 |
| C-3 | **PROVEN** | 端到端追踪 `run_rvr_loop`：`DEBT` 且无 repair/recheck → **直接落 `debts`，未变 BLOCK**；报告与告警邮件 items 均含该 DEBT |
| C-2 | **PROVEN** | 注入 `PermissionError` 捕获到 `[C-2][audit-gate] 门锁处置失败，依赖 45min 老化兜底自动清除: PermissionError(...)` |
| ⑨ | **PROVEN** | 对**真实** `pl5_proc_utils.pre_audit_lock_active()` 断言（非只看 mtime）：44min 旧 + 持锁刷新 → `True`(defer)；50min 旧 + 不刷新 → `False`(拉起)；`_GATE_LOCK_OWNED=False` → mtime 变化 0.000 |
| 对抗性「永锁」检查 | **PASS** | 全文件唯一 `threading` 是发信 daemon（与锁无关）；⑨ **无心跳线程** → 审计挂死/被杀后无人刷新 → 锁 ≤45min 老化 → guard 恢复。**无「永不拉起」风险** |

**第二轮跟进（F-A / F-B / F-C / F-D）复核结论**：

| 项 | 判定 | 关键证据 |
|---|---|---|
| F-A 阻塞门 FAIL 进邮件 | **PROVEN** | 接线顺序经核实：`_alert_blocking_fail` 定义 :1245 → `send_alert_email` 定义 :1257 → 调用点 :1611 → `send_alert_email(...)` 调用点 :1659（同一 `_audit_main_body` 内，登记先于发信）；`send_alert_email` 遍历 `G_ALERTS` 进 items 已由 4.2 表 C-3 行同源证明 |
| F-B RVR 循环内刷新 | **PROVEN** | 计数器法：2 轮 PROBLEM（第 1 轮 recheck 失败 / 第 2 轮通过）→ 计数 2；仅 DEBT（第 1 轮 `progressed=False` 提前 break）→ 计数 1 |
| F-B 纯度合约 | **PASS** | `_GATE_LOCK_OWNED=False`（测试态）下 `_refresh_gate_lock_mtime()` 首行即 return：`os.utime` 哨兵未被调用、无文件写入 → `run_rvr_loop`「不碰真实文件」合约仍成立（`test_pre_cycle_rvr.py` 全绿即实证） |
| F-C / F-D | **PASS** | 复核确认两处 hunk 为**纯注释 / 日志字符串**，零可执行语句变更 |
| 回归 | **PASS** | `pytest tests/unit/test_o95_pre_cycle_audit_hardening.py tests/unit/test_pre_cycle_rvr.py -q` → **51 passed** |

### 4.3 ⚠️ 复核推翻的一处既有认知（重要）

文件模块 docstring 称 GATE_BLOCK 只是「**推迟启动日循环（30-60 分钟）**」。`verify-audit` 实测（代码路径判定）：

> 阻塞门 FAIL ⇒ `code=2` ⇒ `main()` 写入 blocked 锁，`valid_until` 归整到**次日 22:01**（`main()` 的 `until=` 构造）⇒ guard/sentinel **本周期整天不放行**（≈23h，即**整整跳过一轮日循环**）。

**故 E-1 的语义收紧（fail-open → fail-closed）代价必须是知情的**：
- 6 个阻塞门实测余量 **≥20×**（最紧 P1.2 = 13.2s / 300s；要误超时需 >22× 减速）→ 误触发概率低；
- 但一旦触发代价 = **一轮日循环**（非 30-60min）；
- **恢复途径**：人工 `scripts/audit_gate_lock.py` 覆写/释放，或等次晚审计重新裁决。
- 已据此补 **F-A**（阻塞门 FAIL 进告警邮件，通知运维可干预）与 **F-D**（把上述爆炸半径写进注释，防止后来者按错误认知决策）。

---

## 五、统一闸门（冻结态）

| 闸门 | 命令 | 结果 |
|---|---|---|
| 编译 | `py_compile` × 5 改动文件 | **OK** |
| 定向回归 | `pytest test_o95×2 + test_o93 + test_o94 + test_pre_cycle_rvr + scripts/test_audit_clean_schtask` | **114 passed** |
| ruff（逐 code 对比基线） | 5 文件 | **零新增**：`{I001×2, F401×2, E402, W292}` = HEAD 基线 6 项（仅行号漂移）；新测试文件 `All checks passed!` |
| 部署前冒烟 | `scripts/pre_deploy_smoke.py` | **exit 0**（①pkl 兼容 ②O-30 零影响 ③形态检测 v2 ④阻尼收缩 ⑤selection_bias ⑥OC 双门不变量 全 ✅） |
| 生产零写入 | `ls -la` 前后快照 | **一致**：`pre_cycle_audit.lock` 不存在、`exit.json` 恒 `2026-10-16T23:37:40`、`run.lock` mtime 稳定 |

---

## 六、改动规模与冻结指纹

| 文件 | 变更 | mtime | md5（冻结态） | md5（HEAD 基线） |
|---|---|---|---|---|
| `scripts/run_audit_clean.py` | +75 / −14 | 08:07:07 | `bc267efde1d5e5e2fe979c99bca3a7b1` | `129c06dbf4d879cda1954dcc6b89d6a1` |
| `scripts/pre_cycle_deep_audit.py` | +117 / −14 | 08:09:31 | `29837c75b008e24379eda9a02d349c88` | `d278dfe6d4de515e16c5af61ed238708` |
| `scripts/test_audit_clean_schtask.py` | +6 / −0 | 08:07:14 | `d2fbd75bafa69fbe7a97b93ad6364236` | `95c158e6767db704f1e1baee732cce27` |
| `tests/unit/test_o95_run_audit_clean_hardening.py` | 新增 203 行 | 08:11:21 | （新文件） | — |
| `tests/unit/test_o95_pre_cycle_audit_hardening.py` | 新增 193 行 | 08:09:48 | （新文件） | — |

> ⛔ 冻结纪律：`run_audit_clean.py` 自 08:07、`pre_cycle_deep_audit.py` 自 08:09 起**一字未改**；两名实施者已关停。

---

## 七、⛔ 红线项：本轮**未执行**（附理由）

| 项 | 为什么不执行 | 需要什么才能动 |
|---|---|---|
| **O-70 治本**（guard 侧正向审计证据校验） | 改 `monitor/pl5_guard.py` 触发 `[GUARD-SELF]` 自重载；设计不当会导致「**永久不拉起主链**」（比 fail-open 更糟） | 先立项做 **bounded-defer + 超时放行** 设计；需客户授权 + 外部重启 + 避开 22:56–23:25 |
| **O-78 工作树漂移** | 47 改 + 19 未跟踪、`+15887/−4779`；生产 `.py` 最新改动 `2026-10-16 11:04:28` **早于** 主链启动 ⇒ **未提交代码已在生产运行** | **人工确认后提交或明确回滚**。本轮**只检测+上报，绝不自动 commit** |
| `monitor/pl5_proc_utils.py` | 属 guard `_DEP_FILES`，改动即触发 guard 自重载（同上风险） | 同上；本轮 ⑨ 已用「只在 `scripts/` 内操作」的方式绕开 |
| **O-82**（pytest 全量 1034s > 900s 预算 → 健康评分恒 0） | **门限类**变更，须按「理论边界 + 余量≥30%」单独立项 | 立项（不在复检/加固轮内直改） |

---

## 八、残留项与建议（诚实边界）

1. **[中·已决策保留] R1 — P1.2 `fail_count` 提取失败仍 WARN**
   与 E-1 哲学（无通过证据应 FAIL）不一致，但成因已文档化：审计若走**无逃逸回退路径**（kill-switch / 任务创建失败），安全删除守卫仍可能注入并杀掉 preflight 清理 → 提取不到结论行。本轮保留 WARN **并补 `G_ALERTS` 留痕**（进报告 + 邮件）。**收紧为 FAIL 属放行语义变更，需单独决策。**
2. **[低] ⑨ 的刷新是「阶段/轮次边界」而非心跳**：单次最长无刷新间隔 = 单阶段耗时（最大 P3 1200s < 2700s 窗口）。
   - verify-audit 一轮曾提出「`run_rvr_loop` 期间不刷新」的缺口（内部 2×1200s pytest 复检 > 2700s 窗）→ **已由 F-B 闭环**（循环内每轮刷新，且经纯度合约验证在测试态不碰文件）。
   - 仍存理论窗口：`build_report` + `send_alert_email`（发信 join 上限 30s）段无刷新 —— 两者量级 < 1min，远小于 2700s，**风险可忽略**。若未来单阶段耗时逼近 45min，需重新评估刷新粒度。
3. **[低·测试卫生] 已在实施中被顺手补掉**：`test_run_inline_missing_venv_keeps_degraded_note` 已补 `LOG_DIR` 隔离（防御性，防将来重排分支顺序）。
4. **[未验证] 本轮**未**做端到端实弹**：未跑完整 audit（避免真实持锁与长耗时）、未在真实高负载下复现子进程超时、未走真实 SMTP（仅注入假 `EmailSender` 验 items/正文）、未观测 guard 实际整晚 defer。
   → **建议今晚（10-17）22:45 观察 `PL5_PreCycleAuditGate` 首跑**，验收清单沿用上轮报告附录 3 条（其中终局判据：`_recheck_audit_gate_order.py <主链日志>` 必须 **rc=0**）。

---

## 九、数据来源 & 成员产出索引

- **源文件**：`scripts/run_audit_clean.py`、`scripts/pre_cycle_deep_audit.py`、`scripts/test_audit_clean_schtask.py`、`monitor/pl5_proc_utils.py`（只读）
- **新增测试**：`tests/unit/test_o95_run_audit_clean_hardening.py`、`tests/unit/test_o95_pre_cycle_audit_hardening.py`
- **关键证据**：`logs/pre_cycle_audit_exit.json`（`updated_at 2026-10-16T23:37:40`）、`logs/pl5_guard.log`（07:57:49 defer 行）、`logs/pre_cycle_audit.lock`（污染样本，已清除）、`results/pre_cycle_audit_2026101*.md`（阻塞门耗时统计）
- **实施**：`impl-rac`（run_audit_clean + 测试隔离，2 轮）、`impl-audit`（pre_cycle_deep_audit，2 轮）
- **独立复核**：`verify-rac`（O-88/D-6/D-4+C-1，含反竞态对抗）、`verify-audit`（E-1/C-3/C-2/⑨，含「永锁」对抗与爆炸半径裁决）
- **主理人自验**：源码逐行 diff 复核、ruff 逐 code 基线对比、`pre_deploy_smoke`、生产零写入快照、污染事件定位与清除
