# PL5 排列五日循环复检报告（2026-09-29）

**日期**：2026-09-29
**工作流**：工作流 4（部署前检查 Go/No-Go）+ 工程保障团队日循环复检
**参与成员**：Cody（代码审查师，只读交叉复核）、Zhen（工程督导，主编排 + 主线程核查/实施）

**期号术语（2026-09-23 客户更正）**
- **数据末尾期号** = `data/raw/pl5_history.txt` 末行 = **2026261**（2026-09-28 开奖 5 3 8 5 9）
- **预测目标期号** = 数据末尾期号 + 1 = **2026262**（本轮产出预测期）
- 本报告文件名沿用数据末尾期号命名（与历史 `recheck_*` 惯例一致）

**审计对象**：`F:/PL5/logs/daily_cycle_run_PROD_20260928.log`（212,326 行，16.16MB，单段，抬头 L2 @22:21:10）

---

## 📌 TL;DR（执行摘要）

- **整体结论：第 1–7 项全部 ✅ → 复检通过**。预测目标期号 **2026262** 期日循环复检通过（数据末尾期号 **2026261**，报告文件沿用数据末尾期号命名）。
- **严重度分布**：🔴严重 0 / 🟠高 0 / 🟡中 1（D3 熔断空转告警，**本轮已修复**）/ 🟢低 0。
- **阻塞项：0**。唯一 ⚠️ 项（O-25 P2 D3 熔断）经定位为「阈值滞后于窗口配置」的噪声告警，已在空窗期修复并复检全绿。
- **本轮落地 4 项升级**（客户 2026-09-25 全权授权，第 7 条）：D3 熔断告警分级、O-29 形态耗散可观测性、O-23 E 门注释更正 + 失效留痕、修复 2 个被 O-29 v2 暴露的过时测试。本地 commit `78b7ea6`，**未 push**。

---

## 🎯 核心结论卡片

| 项目 | 内容 |
|------|------|
| 整体评级 | 🟢 通过 |
| 阻塞项数量 | 0 |
| 周期耗时 | 22:21:10 → 04:15:56 = **21285.1s ≈ 5h54m45s**（上轮 6h01m48s，**-7.1min**） |
| deep_strategy | 01:56:08 → 03:33:57 = **97.82min**（上轮 100.3min，-2.5min） |
| 关键行动项 | 4 项（均已实施并复检通过） |
| 建议下一步 | 下轮验证 D3 告警降为 INFO、O-29 PATTERN-SCAN 日志出现；O-28 已由本轮复核关闭 |

---

## ✅ 核查结果逐项（Go/No-Go 清单）

| # | 核查项 | 结论 | 关键证据 |
|---|--------|------|---------|
| 0 | 前置自检（防上下文漂移） | ✅ | `git rev-parse --abbrev-ref HEAD` = `fix/dtz-stage1-nonhotpath`；HEAD 提交前 `9643923`；`git remote -v` **为空**（无远端，禁 push 天然成立）；仓库路径 F:/PL5 ✅ |
| 1 | 主链结束状态 | ✅ | `workflow_state.json`：`workflow_status=completed`、`cycle_date=2026-09-28`、**tasks 20/20 completed**、`start_time` 缺失 0 项；pipeline 进程 **0**；末行 L212326 `[04:15:56] [INFO] 单次流程执行成功`；摘要 L212304 `完整流程执行完毕: 20/20 成功, 耗时 21285.1s`；13 条 `[TASK-MUTEX]` 良性续跑；日志单段（抬头仅 L2，无多段混淆） |
| 2 | 产出齐全性 | ✅ | archive `2026262` 五位置 8 码齐全（ΣP：wan 0.8350 / qian 0.8558 / bai 0.8153 / shi 0.8435 / ge 0.8348）；**top_k ≡ argsort(-fused_probs)[:8] 五位置全 True，probabilities ≡ round(fused,4) 逐位 maxdiff = 0**；`email_2026262.html` 43,439B；`email_send_lock.json` = `{period: 2026262, status: sent}`；L212246 `[04:15:48] 邮件发送成功: lhp871096134@qq.com`；**O-25 P1 生效**：L211970 `[归档前置] 已提前归档第2026262期预测到 data/archive/(source=final_prediction, 幂等)` @04:14:08 → 最终 `source=email`；2026261 已对账 `reconciled=True`（实际 5/3/8/5/9，Top-8 命中 4/5） |
| 3 | 数据新鲜度 B+H 闸门 | ✅ | 严格配对串「截止期号: X，预测目标期: Y」**9/9 全为 (2026261, 2026262)**，相差恰为 1；数据末尾 2026261 = 2026-09-28 开奖 = 昨日 ✅。**台账连续性脚本 exit=1（5 期断号）**：`[2026190, 2026202, 2026203, 2026224, 2026233]` = **已知基线，未增加**；台账最新预测期号 2026262，无落后；data_fetch 后无缺号新增告警 |
| 4 | 错误扫描 | ⚠️→✅已修 | Traceback **0** / ERROR **0** / CRITICAL **0** / FAILED **0** / Exception **0** / 静默异常已留痕 **0**（连续第 8 轮全零）。平台级 WARNING **3**：①`[重列名]` 15 个重复列（O-17 已关闭，良性）②知识图谱反推跳过（良性）③**`[O-25 P2][熔断] 任务9总耗时超预算(90min)，已完成 3/3 个窗口`**（L205285，⚠️ 见下 §1）。`[LightGBM]` 第三方噪声本轮 0 |
| 5 | 自愈层 | ✅ | guard **2740** / keepalive **9508**（均 2026-09-28 11:07 启动，cmdline 精确复核为**单实例**）；guard 持续 `keep-alive alive` + `today's cycle already succeeded -> skip restart`；`restart_cap.json` = `{2026-09-28, count 1}` ≤ 6；本周期 guard ERROR **0** / WARNING **1**（22:12:52 审计锁持锁 931s > 900s → O-22 升级的设计行为） |
| 6 | 审计门与告警消费 | ✅ | `pre_cycle_audit_exit.json` = `{status: finished, exit_code: 0, updated_at: 2026-09-28T22:20:14}`；`results/pre_cycle_audit_20260928.md` L5 `**放行判定**: GATE_PASS — 放行启动日循环`（审计 21.2min）；run log 末行 `[audit-gate] 锁已释放`；`ALERT_PARAM_NOT_PERSISTED` 近 48h **0**（全文件仅 2026-09-14 两条 SUG-TEST） |
| 7 | 授权范围内的修复/升级 | ✅ | 三闸门全开（20/20 completed + pipeline 0 + 06:20 空窗期），落地 4 项，见 §1–§4 |

---

## 🔍 审查发现与修复明细

### §1 O-25 P2 D3 熔断 —— 空转告警（🟡 中，已修复）

**现象**：L205285 `[03:33:56] [WARNING] [O-25 P2][熔断] 任务9总耗时超预算(90min)，已完成 3/3 个窗口，停止后续窗口`

**根因（Cody 独立复核 + 主线程 trust-but-verify 一致）**：

| 事实 | 证据 |
|------|------|
| 预算硬编码 90min，且 config **无** `deep_strategy_budget_min` 键 → 生产恒走默认 90 | `auto_scheduler_v8.py:6929-6939`；`config/scheduler_config_v8.json` 全文件无该键 |
| 计划窗口 3 个（O-5 方案 A 5→3 后），实测逐窗 34.45 / 31.63 / 31.72min，均值 **32.6min/窗** | L186147→L192663→L205284（Cody 实测） |
| 3 窗总耗时 **97.80min > 90min** → deadline 恒在第 3 窗后被越过 | deadline = 01:56:08 + 90min = 03:26:08 |
| **break 位于循环末尾**（第 3 窗 append 之后），未截断任何窗口 | `6969` 在 `6946 evaluate` + `6947 append` 之后；L205284「完成 (3/3)」与 L205285 同秒 |
| 下游 `_select_strategy_cross_window` 收到 `[15,25,35]` 全窗口，与未熔断逐位一致 | L205286 `一致胜出=voting_ensemble (胜出窗口 2/3…稳健=True)`；L212251 `采用策略: fused_multiwindow（集成=voting, 特征=all）` |

**量化结论**：3 窗配置下要截断哪怕 1 窗需「前 2 窗 > 90min」即 ≥45min/窗 = 实测的 **+38%**，历史观测无一逼近 ⇒ **默认配置下熔断永不改变窗口数**，是纯噪声告警。（但 5 窗回退场景熔断是活的：第 3 窗末即 97.8min > 90 → 真截断 2 窗。）

**处置（采纳 Cody 推荐方案，零数值改动）**：`auto_scheduler_v8.py:6967-6994` 告警分级 —— 仅当**真有窗口被截断**（`i+1 < 计划窗口数`）才 WARNING；最后一窗完成后超预算降 INFO 并显式标注「全部计划窗口已完成，无窗口被截断」。`break` 语义一字未动。

> **未采纳**「预算按窗数联动 (33×n)」：33×5=165min 会让 5 窗场景允许 4/5 而非 3/5，**削弱保护**且改变 `all_results` 长度 → 触发 `_select_strategy_cross_window` 数值路径变更。如需调整，单独立项走 A/B 门。

### §2 O-29 形态耗散 v2 —— 可观测性缺口（🟡 中，已修复）

**现象**：本轮主链日志与 `system.log` 中 `pattern_exhausted` / 耗散 / 回文 **均为 0 条**，无法区分「真的 0 触发」与「检测器未执行」。

**证据链（Cody 只读实测）**：`models/structural_break_state.json` 末条含 `"pattern_exhausted": false`（wan/qian/shi 三位置）；`logs/structural_break_ledger.jsonl` 71 个位置条目中 true **0 条** ⇒ 检测器**确实在跑**且本轮 0 触发（触发率约每 21 期 1 个位置，符合罕见预期）。
⚠️ **边界隐患**： η `consensus_breakout=False` 时整段 skipped，键完全不出现 —— 届时「0 触发」与「未执行」**不可区分**。

**处置**：`structural_break_monitor.py:349-360`（变量初始化）+ `:386-409`（触发明细 + 汇总）新增两条**纯 INFO**（修正前生产路径上 logger 零命中）：
- `[O-29][PATTERN-EXHAUSTED]`：触发才打（极低噪声），记录 pos / kind / digits；
- `[O-29][PATTERN-SCAN]`：每轮一条，记录 `consensus_breakout` / 扫描位置数 / 触发数 / 触发列表。

零数值路径改动；`pattern_exhaustion.py` 保持纯函数。

### §3 O-23 E 门 —— 注释与代码事实不符（🟡 中，已修复）

**发现（Cody 独立复核）**：`enhanced_predictor.py:139` 的开启流程注释声称「copula_tau_sig 已随训练写入」，但**代码事实相反**：
- `save_models` 的 `save_data` 白名单（4561-4591 逐键枚举）**无此键**；`load_models` 无回填路径；
- 实测 `models/enhanced_predictor_v10.pkl`（6,455,974B）字节扫描 `b'copula_tau_sig'` 命中 **0**（对照 `b'copula_model'` 命中 1）；
- ⇒ `getattr(self, "copula_tau_sig", None)` 跨进程恒 None，**若按原注释置 True，门将静默 fail-open 永不生效**（日志上看起来开了、实际一次都不降级）。

当前 `_O23_E_GATE_ENABLED=False` ⇒ **零生产影响**，风险是「未来误启用」。

**处置**（零数值改动，不动开关）：
- `:138-146` 注释更正为事实，并写入「开启前必须先补持久化」的前置条件；
- `:2656-2685` 调用点新增守卫：启用但未降级时打 WARNING 明确留痕，使「开了但没生效」立刻可见（当前 False ⇒ 零触发）。

### §4 两个被 O-29 v2 暴露的过时测试（🟡 中，已修复）

`tests/unit/test_pattern_exhaustion.py` 定向运行出现 **2 failed**（**由 commit `9643923` 形态族 2→5 引入，非本轮改动所致** —— 本轮未触碰 `pattern_exhaustion.py`）：

| 用例 | 失败原因 |
|------|---------|
| `test_real_qian_palindrome_exhausted` | **数据漂移脆弱断言**：硬断言真实千位尾段必为回文，但该回文是 2026258 边界的瞬时形态，后续开奖已打破（09-26 复检即记录「qian 已非 breakout」）。历史文件每日递增 ⇒ 必然失效 |
| `test_random_no_exhaustion` | **用例误设**：名为 random 却喂确定性连续递增 ramp `[0..9,0..5]`；v2 新增「严格单调」族后尾 6 位 `[0,1,2,3,4,5]` 被**正确**判为已走完形态（v2 `test_monotonic_exhaustion_when_over_inside` 已锁定该语义） |

**处置**（保留原意图、消除脆弱性）：
- 真实千位用例拆为：①`test_real_history_detector_runs_and_is_wellformed`（真实历史五位置冒烟 + 不变量断言，不随数据漂移）②`test_synthetic_realistic_palindrome_exhausted`（固定序列固化原回文语义）；
- `test_random_no_exhaustion` 改用真随机（固定种子 20260929，n=3000，误报率 <2% 与 v2 同口径 —— 注意 i.i.d. 下误报率**非零但极低**，硬断言 0 命中不成立）；
- 新增 `test_deterministic_ramp_is_exhausted_by_monotonic_family` 显式锁定「ramp 被单调族捕获」，防后续误当缺陷削弱判据。

---

## 🔬 O-28 独立复核（统计纪律：给区间估计，禁用重叠窗 z 值）

按第 7 条「统计判定纪律」，对 O-28「形态频率 z=2.72 表面超出区间」做**非重叠窗口重估**（工具：`experiments/o28_pattern_freq_nonoverlap.py`，只读）：

| 口径 | 真实历史 | 零假设（i.i.d. 均匀，N 对齐 7736，R=20） | z | 结论 |
|------|---------|----------------------------------------|---|------|
| 重叠（步长 1，原口径） | 238/38635 = **0.6160%** | — | 原报告 z=2.72 | 窗间重叠 9/10 → 方差低估、z 高估 |
| **非重叠（步长 10，本轮）** | 14/3865 = **0.3622%** | mean **0.5485%** ± 0.1044%，95% 经验区间 **[0.3622%, 0.7245%]** | **-1.78** | ✅ **落在零假设 95% 区间内** |

**结论：O-28 关闭**。非重叠重估后真实值不仅不超出，反而**低于**零假设均值（z=-1.78），与 i.i.d. 完全相容。**不得据此主张数据非 i.i.d.**。
⚠️ 已知局限：非重叠口径下命中仅 14 次，样本极稀疏，统计功效低 —— 保守表述为「与 i.i.d. 不可区分」，而非「证明 i.i.d.」。

---

## 📦 本轮实施台账（第 7 条护栏逐项）

| # | 改动 | 文件:行 | 备份 | 复检结果 |
|---|------|---------|------|---------|
| 1 | D3 熔断告警分级（截断才 WARNING） | `src/app/auto_scheduler_v8.py:6967-6994` | `backups/20260929_0645_auto_scheduler_v8.py` | ✅ |
| 2 | O-29 形态耗散可观测性（2 条纯 INFO） | `src/core/analysis/structural_break_monitor.py:349-360, 386-409` | `backups/20260929_0645_structural_break_monitor.py` | ✅ |
| 3 | O-23 E 门注释更正 + 失效留痕 WARNING | `src/core/models/enhanced_predictor.py:138-146, 2656-2685` | `backups/20260929_0645_enhanced_predictor.py` | ✅ |
| 4 | 修复 2 个过时形态测试 + 新增 2 个锁定用例 | `tests/unit/test_pattern_exhaustion.py` | `backups/20260929_0645_test_pattern_exhaustion.py` | ✅ |

**复检三件套**：
- **编译**：`py_compile` 3 文件 OK；
- **ruff**（只读 check，绝不用 `--fix`）：逐文件与备份基线**逐码一致**（auto_scheduler 1×F401+1×I001、structural_break 0、enhanced_predictor 3×E402+2×F401、test 2 项），**零新增**；
- **定向测试**：形态/O-23/O-25/策略共 **84 passed**；关联回归 `test_enhanced_predictor_pure` **10 passed**；
- **生产健康**：guard 1 实例（2740）/ keepalive 1 实例（9508）/ pipeline **0** → `HEALTH OK`。

**Git**：本地 commit **`78b7ea6`**（`9643923 → 78b7ea6`），分支 `fix/dtz-stage1-nonhotpath`，**未 push**（无远端）。
> ⚠️ 踩坑复核：首次 psutil 扫描报「4 个 guard」，经 **排除非 python 父进程 + cmdline 尾部精确匹配**二次复核证实为 bash.exe 携带 `python -c` 脚本文本自匹配伪影，实际 1 个（已知坑，已按纪律复核）。

---

## 📈 观察项翻转

| ID | 状态变化 | 依据 |
|----|---------|------|
| **O-18** | 🟢 **关闭** | 本周期 `[O-15][TOPK-MARGIN]` **5 条**（目标 ≤10、预期 ≤5），进程级去重生效（上轮 93 条） |
| **O-28** | 🟢 **关闭** | 非重叠重估 z = **-1.78**，落在零假设 95% 区间 [0.3622%, 0.7245%] 内，与 i.i.d. 相容 |
| **O-24** | 🟢 **关闭** | `workflow_state` 全 20 任务 `start_time` 均非空，pending→强制完成未见产出缺失 |
| **O-25** | 🟡→🟢 **P0/P1/P2 全绿** | P0 断号恒 5 期基线；P1 前置归档已生效；P2 D3 空转告警本轮修复 |
| **O-29** | 🟡 保持观察（已补可观测性） | 本轮 0 触发（符合罕见预期）；下轮起可从日志直接读取 |
| **O-23** | 🟠 保持（影子已上，E 默认 off） | 本周期 `[O-23][COPULA-RAMP]` 5 条（设计上限）；本轮新发现 sig 未持久化 → 已注释更正 + 失效留痕 |
| **O-26 / O-13** | 🟢 稳定 | 采用策略恒 `fused_multiwindow`；「default 未过注入门」本轮 **0 次** |

---

## ✅ 行动清单

| # | 行动 | 负责角色 | 紧急度 | 状态 |
|---|------|---------|--------|------|
| 1 | 下轮验证 D3 熔断日志降为 INFO（未截断），且不再产生 WARNING | Zhen（复检自动化） | P1 | 待下轮 06:20 自动核查 |
| 2 | 下轮验证 `[O-29][PATTERN-SCAN]` 日志出现，读取实际扫描位置数与触发数 | Zhen（复检自动化） | P1 | 待下轮 |
| 3 | O-23 E 门持久化（save_data 白名单 + load 回填）单独立项，走 A/B 门后再考虑启用开关 | Cody / Zhen | P2 | 已登记，未启用 |
| 4 | 21:25 开奖后对账 2026262（预期 reconciliation 下轮自动完成） | 日循环主链 | P1 | 自动进行 |
| 5 | 「预算按窗数联动」如需调整 → 单独立项走 A/B 门（不得直接改默认） | Archi / Cody | P3 | 已否决于本轮 |

---

## ⚠️ 待完善 / 已知局限

- O-28 非重叠口径下真实命中仅 **14 次**，样本极稀疏，结论为「与 i.i.d. 不可区分」而非「证明 i.i.d.」；如需更强结论须跨越数十年期的更多数据，i.i.d. 前提下不会改善。
- O-29 触发率罕见，形态耗散的**实际收益**（被抑制位置的 8 码 churn）仍未获得生产样本；可观测性已补，需多周期累积。
- `experiments/` 被 `.gitignore` 覆盖，本次新增的 O-28 复核工具 `experiments/o28_pattern_freq_nonoverlap.py` **未入库**（不影响调用，需保留时注意备份）。
- 本次复检未挂载 skill：oracle 需交互 / grill-me 需提问（无人值守不可用）→ 改由 Cody 只读子代理做四路交叉核对替代；github 仅只读 `rev-parse` / `status` / `commit`（本地）。

---

## 📚 数据来源 & 成员产出索引

- 主证据：`logs/daily_cycle_run_PROD_20260928.log`（212,326 行）、`logs/workflow_state.json`、`logs/system.log`（3.25MB）、`logs/pl5_guard.log`、`logs/restart_cap.json`、`logs/pre_cycle_audit_exit.json`、`results/pre_cycle_audit_20260928.md`、`data/archive/prediction_archive.json`、`data/archive/reports/email_2026262.html`、`logs/self_learning_param_changes.jsonl`
- **Cody（代码审查师）原始产出**：§1 D3 熔断三层结论（break 无截断 / 90min 对 3 窗必响但恒不截断 / 两方案取舍），§2 生产路径 logger 零命中 + `structural_break_ledger.jsonl` 71 条目实测，§3 `copula_tau_sig` 未持久化三项证据（白名单枚举、pkl 字节扫描命中 0、无 load 回填）。全程只读，未修改任何文件。
- 工具产物：`experiments/o28_pattern_freq_nonoverlap.py`（O-28 非重叠复核，只读）

---

**结论（按第 1–7 项全部 ✅ 的约定表述）**：
> 预测目标期号 **2026262** 期日循环复检通过（数据末尾期号 **2026261**，报告文件沿用数据末尾期号命名）。

---

> 本报告由工程保障团队 AI 协作生成，关键决策请由人类工程负责人复核。
