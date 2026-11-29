# PL5 日循环复检报告 — 2026-09-26

**日期**：2026-09-26 06:20（无人值守自动化）
**工作流**：工程保障团队 · 日循环复检（生产健康 Go/No-Go 核验）
**参与成员**：主理人（甄宇航，编排 + 主线程取证）／科迪 Cody（代码审查师，独立只读交叉复核）

**术语**：**数据末尾期号 = 2026258**（`data/raw/pl5_history.txt` 末行，2026-09-25 已开奖）；**预测目标期号 = 2026259**（本轮产出预测期，2026-09-26 21:25 开奖）。本报告文件名沿用数据末尾期号。

---

## 📌 TL;DR

- **整体结论：1–7 项全部 ✅，复检通过。** 主链 20/20 completed、空窗期、产出齐全、B+H 闸门一致、零致命错误、自愈层健康、审计门 GATE_PASS。
- **严重度分布**：🔴 0 / 🟠 1（O-20：主链成功判定恒真，**本轮已修复**）/ 🟡 1（O-15 打点噪音，**已升级修复为 O-18**）/ 🟢 3。
- **周期耗时大幅回落**：22149.8s = **6h09m10s**（上轮 7h09m33s，**-60.4min**）；deep_strategy **99.17min**（上轮 154.07min，**-54.9min**）——上轮 O-5 方案 A（窗口 5→3）首次生产验证成功。
- **本轮实施 2 项升级优化**：O-18（打点降噪，8830→6 条/周期）+ **O-20（修复 `all_success` 恒真：FAILED 曾被排除在分母外，「单次流程执行成功」是恒真假阳性）**。
- **阻塞项：0**。

---

## 🎯 核心结论卡片

| 项目 | 内容 |
|------|------|
| 整体评级 | 🟢 通过 |
| 阻塞项数量 | 0 |
| 关键行动项 | 2（O-18 / O-20 均已实施，下轮验证） |
| 本地 git | `ae62dbc` → `74872cc` → **`366c007`**（4 文件），**未 push** |
| 建议下一步 | 22:00 新周期加载 O-18/O-20 bytecode；下轮核对四项必查（见 §8） |

---

## 1. 主链结束状态 ✅

| 判据 | 证据 | 结论 |
|------|------|------|
| workflow_state | `logs/workflow_state.json`：`workflow_status=completed`，`cycle_date=2026-09-25`，**tasks 20/20 全部 completed** | ✅ 权威判据 |
| 日志结束标记 | `daily_cycle_run_PROD_20260925.log` **L225311** `[04:29:24] 单次流程执行成功` | ✅ |
| 流程摘要 | **L225289** `完整流程执行完毕: 18/18 成功, 耗时 22149.8s` | ✅ |
| pipeline 进程 | 精确扫描（排除探针自身 PID）：`pl5_daily.py` / `auto_scheduler_v8.py` **无进程** | ✅ 已退出 |
| SKIPPED 交叉核对 | 15 条 SKIPPED = **13 条 `[TASK-MUTEX]`** + 2 条续跑（L225286「上一轮已完成（当前周期）」），与 workflow_state 20/20 一致 | ✅ 良性 |

**周期时长**：22:20:14 → 04:29:24 = **22149.8s ≈ 6h09m10s**（上轮 7h09m33s，**↓ 60.4min**）。

---

## 2. 产出齐全性 ✅

| 产出 | 证据 | 结论 |
|------|------|------|
| 预测条目（预测目标期号 2026259） | `prediction_archive.json` 键 `2026259`，五位置各 8 码 + probabilities + fused_probs + model_top_k；`predicted_at=2026-09-26T04:29:16` | ✅ |
| 五位置 ΣP(8码) | wan 0.8446 / qian 0.8547 / bai 0.8312 / shi 0.8286 / ge 0.8357 | ✅ 正常 |
| 最终报告 | `data/archive/reports/email_2026259.html` **59949 B** | ✅ |
| 发送锁 | `logs/email_send_lock.json` = `{"period":"2026259","status":"sent"}` | ✅ |
| 邮件原文 | **L225231** `✓ 邮件发送成功: lhp871096134@qq.com` | ✅ |
| 归档回执 | **L225271** `[归档] 已保存第2026259期预测到 data/archive/` | ✅ |

**附带澄清（🟢 非缺陷）**：`prediction_2026259.html` 4348 B < 上期 5280 B。逐行 diff 证实差异仅为「开奖对账」区块 —— 上期已开奖显示对账表，本期待开奖显示 `⏳ 第2026259期尚未开奖…待 reconcile_archive 自动对账`。**正常时序差异。**

---

## 3. 数据新鲜度（B+H 闸门）✅

| 项 | 值 |
|----|-----|
| 本地数据末尾期号 | `pl5_history.txt` 末行 `2026258 2026-09-25 1 3 7 4 1 …` ✅ |
| 日志「截止期号」 | **7 处一致为 2026258**（L135592 / L150965 / L181749 / L187078 / L193557 / L200220 / L224868） |
| 日志「预测目标期」 | **7 处一致为 2026259** |
| 差值 | 2026259 − 2026258 = **1** ✅ |
| 学习决策 | L135591 `旧模型截止期号 2026257 → 当前最新期号 2026258`；L150965 `全量训练完成(截止期号 2026258, 预测目标期 2026259)` |

---

## 4. 错误扫描 ✅

主链日志 `daily_cycle_run_PROD_20260925.log`（225311 行）：

| 关键词 | 计数 | 判定 |
|--------|------|------|
| Traceback | **0** | ✅ |
| ERROR | **0** | ✅（连续第 6 轮为 0） |
| CRITICAL | **0** | ✅ |
| FAILED | **0** | ✅ |
| Exception | **0** | ✅ |
| 静默异常已留痕 | **0**（主链日志） | ✅ |
| 任务不存在（sweep 瞬态） | **0** | ✅ |
| TASK-MUTEX | 13 | ✅ 良性 |
| SKIPPED | 15 | ✅ 与状态表一致 |
| WARNING | 4 | ✅ 全良性 |

**WARNING 4 条**：内存超阈 72.6% / 72.3%（>71.92%）×2、知识图谱反推跳过 ×1、`[重名列]`（O-17 已澄清：契约 171 列无重名，零影响）×1。

**（口径修正）** 探针/打点类日志写入 `logs/system.log` 而非主链日志。补充扫描：

| system.log 项 | 本周期 | 判定 |
|---------------|--------|------|
| `[O-15][TOPK-MARGIN]` | 8830 | 🟡 阈值错配噪音 → **已修（O-18）** |
| `静默异常已留痕`（`adaptive_lr.py:L120/L135` PermissionError WinError32） | 6 | 🟢 **良性**：3 次退避重试内保存始终成功（全文件「状态保存失败」= **0** 条、「WinError 32 重试后仍被占用」= **0** 条），噪音仅来自 `.tmp` 清理争用，无数据丢失 |

---

## 5. 自愈层 ✅

| 项 | 证据 |
|----|------|
| keepalive | `monitor/pl5_keepalive.py` **PID 11112** 存活（与上轮一致） |
| guard | `monitor/pl5_guard.py` **PID 12364** 存活（与上轮一致，**O-14 无复现**） |
| 心跳 | `pl5_guard.log` 持续 `keep-alive alive` + `today's cycle already succeeded -> skip restart`（最新 06:40:08） |
| guard ERROR/WARNING | 本周期窗口（3523 行）**ERROR 0 / WARNING 0 / CRITICAL 0** |
| restart cap | `logs/restart_cap.json` = `{2026-09-25, count 1}`，远低于日硬上限 6 |
| `sentinel_state.json` | 已按 09-23 决议移除，不再作为判据 ✅ |

---

## 6. 审计门与告警消费（P-6c/O-4）✅

| 项 | 证据 |
|----|------|
| `pre_cycle_audit_exit.json` | `{"status":"finished","updated_at":"2026-09-25T22:19:25","exit_code":0}` → **GATE_PASS，未 fail-open** |
| `results/pre_cycle_audit_20260925.md` | **L5 `**放行判定**: GATE_PASS — 放行启动日循环`** ✅ |
| `pre_cycle_audit_run_20260925.log` | 2534 B，末行 `[audit-gate] 锁已释放 -> guard/sentinel 恢复常规自愈` ✅ |
| 审计窗口 | 22:19:25 放行 → 22:20:14 主链拉起，**O-1 空档项未复现** |
| `ALERT_PARAM_NOT_PERSISTED` 近 48h | **0 条**（全文件 77 行中仅 09-14 两条 `SUG-TEST` 历史样本）✅ |

---

## 7. 自动修复与升级优化（客户 2026-09-25 全权授权）

**前置闸门三条全开**：① 20/20 completed ✅；② 空窗期（无 pipeline 进程）✅；③ 06:20 运行，距 21:55 审计门 15h 缓冲 ✅。

### 7.1 白名单体检（a–d 类）

pkl 可 load **bad = 0**；关键 JSON 7/7 可解析；`.tmp_*` = 0；权重未漂移（六键 sum=1.0）→ **白名单内零修复动作。**

### 7.2 升级优化台账（本轮 2 项）

| # | 动作 | 风险 | 预期收益 | 影子／等价性证明 | 复检 | 状态 |
|---|------|------|---------|------------------|------|------|
| **O-18** | `src/core/models/enhanced_predictor.py:2645-2691`：`[O-15] TOPK-MARGIN` 打点**判据收敛** —— ① `min_gap_in` 退为附带字段（不再参与触发）；② 判据只保留「第 k 名 vs 第 k+1 名」`margin < 1e-3`；③ 同 `(period,pos,k)` 进程内去重 + 512 容量护栏 | 🟢 低（纯只读打点，`try/except` fail-open 语义不变） | 告警 **8830 → 6 条/周期**；`system.log` 增速下降 | **真实生产数据回放**：本周期 8830 条真实告警跑新旧判据 → 旧 8830 / 新 **6**（**-99.93%**），保留的 6 条 margin 均 <1e-3（含 `period=2026259 pos=bai margin=5.529e-04`）；**diff 单 hunk**，仅 `try` 块内日志分支，未触碰 `p_final`/`top_indices`/`pos_result` | py_compile OK；ruff **零新增**；`test_enhanced_predictor_pure.py` **10 passed**；生产健康无扰动 | ✅ 已实施，22:00 生效 |
| **O-20** | `src/app/auto_scheduler_v8.py:5017-5036`：修复主链成功判定 `all_success` **恒真** —— 分母改 `len(results)`（原为同一谓词过滤，致 FAILED 被排除在分母外）；`_counted_as_done` 扩展为 `SUCCESS/SUCCESS_WITH_WARNING/SKIPPED`（保留 SKIPPED 宽容语义） | 🟡 中（影响「单次流程执行成功」与 `last_run_success` 判定；已核查 guard/keepalive **不读取**该字段，无自愈层影响） | FAILED 不再被吞：「N/N 成功」「单次流程执行成功」「last_run_success」如实反映失败 | **等价性**：本轮真实构成（20 项 / 0 FAILED）新旧结论均 `True`；**修复性**：注入 1 个 FAILED → 旧 `True`（假阳性缺陷证据）／新 `(19,20) → False`（正确）。新增 `tests/unit/test_o20_all_success_gate.py` **直接 exec 生产源码片段**（非复刻） | py_compile OK；ruff **零新增**（2 项 F401 为存量）；**8 passed**；关联回归 `test_audit_fixes_regression` + `test_restart_cap` **16 passed**；guard/keepalive 存活、新增 ERROR/WARNING **0** | ✅ 已实施，22:00 生效 |

**O-18 根因**：触发条件原为 `margin<1e-3 **or** min_gap_in<1e-3`。`min_gap_in` 是 Top-K **内部**相邻间隔，10 选 8 下天然 1e-4 量级，与 1e-3 比较属**阈值错配**——实测 8830 条中 **6785 条（76.8%）** 是 margin 健康（如 `margin=7.581e-03`）却仅因 `min_gap_in=2.783e-04` 误触发。

**O-20 根因**：原实现 `success_count` 与 `total_executed` 共用**同一谓词** `_counted_as_done`，二者恒等 ⇒ `all_success` 退化为 `total_executed > 0` 恒真。只要有任何任务完成，无论是否存在 FAILED，都会打印「N/N 成功」+「单次流程执行成功」并写 `last_run_success=True`。这是 2026-09-02「P1 配套」修复（让 mutex-SKIPPED 计入成功）时引入的回归。

**护栏执行**：备份 `backups/20260926_0630_enhanced_predictor.py`、`backups/20260926_0650_auto_scheduler_v8.py`（`cp -p`）→ 改 → 复检全绿。本地 commit **`74872cc`**（O-18）、**`366c007`**（O-20），**未 push**。

### 7.3 红线遵守

未触碰：开奖数据与已落盘预测、`backups/`、git push 远端、21:55 审计窗口文件、guard/keepalive/审计进程、contract-lock（171 列未动）。

> **执行副作用与纠正（如实记录）**：首次提交时误将 commit 写入 `.git/refs/heads/master`。经 mtime 取证（06:28:21，本轮新创建）＋ `.git/logs/refs/heads/` 无 master reflog，确认 **master 分支原不存在**，已删除该误建引用；`git branch` 恢复为 `fix/dtz-stage1-nonhotpath` + `main`，对象 `git cat-file -t` 校验完好。已沉淀为 Git 操作纪律并写回提示词第 4 条与项目记忆。

---

## 8. 观察项处置

| ID | 上轮状态 | 本轮证据 | 处置 | 新状态 |
|----|---------|---------|------|--------|
| **O-5** | L2 方案A待验证 | **L218209 `测试窗口 35期 完成 (3/3)`** → 窗口确为 3；deep_strategy **99.17min**（上轮 154.07min，-54.9min）；周期 **6h09m10s**（-60.4min，预期 -63min 达成 96%） | L0 关闭（待连续 2 轮确认） | ✅ **关闭** |
| **O-13** | L2 B1 影子对照中 | **L225237 `采用策略: fused_multiwindow（集成=voting, 特征=all）`**；**L218213 `[门槛影子·B1] 现行通过=True, 旧判据会通过=True, B1会通过=True, margin=0.0716`**；注入门槛告警 **0 条**（上轮 6 条） | L0 关闭 | ✅ **关闭** |
| **O-14** | L0 guard PID 观察 | guard **12364 未变**，ERROR/WARNING=0 | 无复现，关闭 | ✅ **关闭** |
| **O-15** | L2 待观察 | 打点生效（`system.log` 8830 条）但判据错配 → 76.8% 误报 | 升级为 O-18 并实施 | 🔄 **转 O-18** |
| **O-16** | L2 已收口 | 主链日志 **utf8 解码失败行 = 0**（225312 行全 UTF-8 可解） | 零遗漏确认，关闭 | ✅ **关闭** |
| **O-20** | — | 新增：主链成功判定恒真（🔴 若某轮真有 FAILED，复检第 1 项会被误导） | **已修复**（§7.2） | 🆕 **已实施待验证** |
| **O-18** | — | 新增：打点降噪已实施 | 已实施 | 🆕 **活跃** |
| **O-19** | — | 新增：`logs/system.log` **7.2 MB**（O-15 噪音主贡献；O-10 轮转阈值 10 MB） | L0 观察 | 🆕 **活跃** |

**下轮必查（4 项）**：① `system.log` 中 `TOPK-MARGIN` ≤10 条/周期且全部 `margin<1e-3`；② `system.log` 体积回落（O-19）；③ 周期耗时连续 2 轮 ~6h（O-5 正式闭环）；④ 新周期摘要仍为「N/N 成功」且 O-20 未误报失败（本轮预期 20/20）。

---

## 9. 代码审查师独立交叉复核（科迪 Cody）

审查师对本轮三项上轮改动做了独立复测，与主线程结论一致性如下：

| 复核项 | 审查师结论 | 主线程核验 | 一致 |
|--------|-----------|-----------|------|
| O-5 窗口 5→3（3 窗口、无行为退化） | 一致 | L218209「3/3」，稳健=True 差值稳健=True | ✅ |
| O-13 B1 切生产（判据一致、告警消失） | 一致 | L225237 采用策略生效；注入门槛告警 0 | ✅ |
| O-15 打点是否生效 | 一致（打点在 `system.log`） | 8830 条，判据错配 → 升级 O-18 | ✅ |
| 本轮 18/18 与 20/20 任务一致性 | 一致 | 20 项 = 5 SUCCESS + 15 SKIPPED（13 mutex + 2 续跑）；旧口径打印 18/18 | ✅ |
| **🟠 `all_success` 恒真** | **发现既有缺陷** | **已 trust-but-verify 复核属实 → 修复为 O-20** | ✅ |
| 🟡 `adaptive_lr` WinError32（审查师评「写盘静默失败」） | 建议加退避清理 | **实测降级为 🟢 良性**：全文件「状态保存失败」= **0**、「重试后仍被占用」= **0** ⇒ 3 次退避内始终保存成功，噪音仅来自 `.tmp` 清理争用，**无数据丢失** | ⚠️ 评级下调 |
| 🟡 窗口 `min_wins=(n+1)//2` 偶数窗口非严格多数 | 记录建议 | 当前 3 窗口（奇数）无影响 | 记录 |
| 🟡 B1 布尔字段无语义版本 | 记录建议 | 影子已含 `legacy_would_pass` 对照 | 记录 |
| 🟢 窗口耗时无 duration／诊断文案过时 | 记录建议 | 低优先 | 记录 |

**未采纳项说明**：`adaptive_lr` 因实测无实际故障（保存 0 失败），本轮**不改动代码**——避免在已评审的 O-9 边界上做低收益变更；若后续要求彻底消除噪音，更优方案是 tmp 文件名唯一化（`f"{_STATE_PATH}.{os.getpid()}.tmp"`）而非降级告警，留待下轮。

---

## ✅ 行动清单

| # | 行动 | 负责角色 | 紧急度 | 预期完成 |
|---|------|---------|--------|---------|
| 1 | 下轮核对 O-20 未误报：新周期摘要应为「N/N 成功」且 `last_run_success=true`；若某轮真出现 FAILED，摘要与 `last_failed_tasks` 应如实体现失败 | 主理人（自动化下轮） | P1 | 2026-09-27 06:20 |
| 2 | 下轮核对 O-18：`system.log` 中 `TOPK-MARGIN` ≤10 条/周期且全 `margin<1e-3`；`system.log` 体积回落 | 主理人 | P1 | 2026-09-27 06:20 |
| 3 | 本轮 commit `74872cc` / `366c007` 保持本地不 push（客户红线） | 主理人 | P0（持续） | 已完成 |
| 4 | O-5 耗时需连续 2 轮 ~6h 才正式闭环（单轮达标不作结论） | 主理人 | P2 | 2026-09-27 |

---

## ⚠️ 待完善 / 已知局限

- O-5 耗时改善仅 **1 轮**达标；样本量变化亦可能影响耗时，需连续 2 轮确认。
- O-18 降噪率 99.93% 系本周期真实告警回放得出；若未来预测分布改变（margin 普遍变薄），告警量会回升，属预期行为。
- O-20 修复后，「存在 FAILED 时主链报失败」是**新行为**（此前恒真）。已核查 guard/keepalive 不消费 `last_run_success`，自愈层不受影响；但 `scheduler_v8_status.json` 的 `last_run_success` 语义从此变为真实可信，历史值可能为假阳性。
- `deep_strategy_test_windows` 被生产写回时由单行数组变为多行数组（内容 `[15,25,35]` 未变），仅序列化差异。
- 审查师提出的 🟡/🟢 级建议（`min_wins` 严格多数、B1 版本标记、窗口 duration、诊断文案）本轮仅记录，未实施。

---

## 📚 数据来源 & 成员产出索引

- **主线程取证**：`logs/workflow_state.json`、`logs/daily_cycle_run_PROD_20260925.log`（225311 行）、`data/archive/prediction_archive.json`、`data/archive/reports/email_2026259.html`、`logs/email_send_lock.json`、`logs/pl5_guard.log`、`logs/restart_cap.json`、`logs/pre_cycle_audit_exit.json`、`results/pre_cycle_audit_20260925.md`、`logs/self_learning_param_changes.jsonl`、`logs/strategy_gate_shadow.jsonl`、`logs/system.log`
- **科迪 Cody（代码审查师）**：独立只读交叉复核，产出见 §9
- **备份**：`backups/20260926_0630_enhanced_predictor.py`、`backups/20260926_0630_o15_before.txt`、`backups/20260926_0650_auto_scheduler_v8.py`
- **提交**：`74872cc`（O-18）→ `366c007`（O-20），分支 `fix/dtz-stage1-nonhotpath`，**未 push**

---

> 本报告由工程保障团队 AI 协作生成，关键决策请由人类工程负责人复核。
