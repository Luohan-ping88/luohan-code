# PL5 日循环遗留技术债评估与分阶段实施

**日期**：2026-09-24
**工作流**：工作流 5（技术债评估）+ 分阶段落地
**参与成员**：Cody（代码审查师）、Archi（架构师）、Rex（SRE）、Tessa（测试专家）、Docu（技术文档师）

---

## 📌 TL;DR

- **O-9（静默异常留痕）收口完成（09-24 08:17，commit `c29a0ac`）**：三批共 18 处 + 收口批次 9 处（agent_monitor×5 / stop_stale_cycle×1 / local×1 / vector_memory 消除异常控制流×2）全迁 `_LOGGER`，零行为变更（fail-open/fail-closed 不变）；权威扫描现状 = print-in-except 16 = EXEMPT 7（`log_manager` 看板递归风险禁改）+ 评审保留 9（信号处理器 KeyboardInterrupt / ImportError-FATAL / `__del__` / fallback-logger / 用户可见降级输出），**非未决债**，verifier「目标 0」不得强行追。
- **O-8（git 本地提交）已闭环**：55 项存量 + 本次交付物入库，工作树干净，未 push。
- **O-5（周期 7h04m48s）未实施**：Archi 的 ADR 根因经实测**部分不成立**（引用的函数名全仓零命中），修订后的根因（每窗口 8 次重训）虽已核实代码结构，但**所有优化方案都会改变评估语义** → 按 ADR 自身结论「先观测再优化」转为待拍板。
- **O-12（115MB 日志）已执行（09-24 08:45，用户授权空窗期）**：atomic rename→`logs/archive/system.log.20260923_100844.bak`（115,095,567B，大小对齐 Phase 0 备份），`system.log.1` 已消失；主 `system.log`（1.6MB）未受影响，自愈层（keepalive/watchdog）零扰动。释放 ~110MB。
- 严重度分布：🔴 3（已修）/ 🟠 7（已修 6，余 1 排期）/ 🟡 7（已修 4）/ 🟢 21（已修 5，余 16 登记）
- **阻塞项**：0。仅 O-5 优化取舍待拍板；O-9「剩余 16 处批次 D」经复核为 EXEMPT 7 + 评审保留 9，**非未决债**，无需客户拍板。

---

## 🎯 核心结论卡片

| 项目 | 内容 |
|------|------|
| 整体评级 | 🟢 通过（生产健康已闭环：guard 12364 / keepalive 11112 单实例） |
| 阻塞项数量 | 0 |
| 关键行动项 | 5 条（见行动清单） |
| 建议下一步 | 今晚 22:00 周期后复检 O-9 改动在真实负载下的日志输出；O-5 待拍板后再动 |

---

## 🔍 债务清单与优先级

优先级 = (Impact + Risk) × (6 − Effort)，各维 1–5。

| ID | 债务 | 实测证据 | Impact | Risk | Effort | Priority | 状态 |
|---|------|---------|--------|------|--------|----------|------|
| O-9 | 38 处 print 变体 hack（101 标记点中的真债） | Cody 实测复核属实 | 5 | 5 | 2 | **40** | ✅ 已修 18 处 |
| O-8 | git 本地 55 项未提交 | `git status --porcelain` | 3 | 2 | 1 | **25** | ✅ 已提交 |
| O-12 | `logs/system.log.1` 115,095,567B | `ls -l` 实测 | 2 | 2 | 1 | 20 | ✅ 已归档（09-24 08:45） |
| O-13 | 策略驱动 default 未过注入门 ×6 | 见 §O-13 | 1 | 1 | 1 | 10 | ✅ 判为设计内行为 |
| O-5 | 周期 7h04m48s / deep_strategy 157.15min | 日志时间戳 | 3 | 4 | 4 | **14** | ⏳ 待拍板 |

---

## 📊 成员产出与处置

### Cody（代码审查师）— O-9 代码债

**trust-but-verify 实测口径**：38 处 print 变体**属实**（限定 live 目录，排除 `_archive/ backups/ results/`）；另有 63 处 logger 变体（风格债）、11 处未标记残留。
**重要订正**：注入字符串里的 `Lnnn` **30/38 处与真实行号不符**（`atomic_io.py:L50` 实为 49、`config.py:L440` 实为 457）→ 按 grep 真实行号定位。

| 严重度 | 处数 | 代表位置 |
|---|---|---|
| 🔴 Critical | 3 | `counterfactual_ledger.py:540`、`pl5_process_identity.py:283`（**回归**：批量 noqa 注入覆盖了 09-09 人工 logging 修正）、`pl5_proc_utils.py:115` |
| 🟠 High | 7 | `atomic_io.py:49/79/127`、`pl5_process_manager.py:68`、`config.py:582`、`long_term_memory.py:31/57`、`pre_deploy_check.py:292`、`rollback.py:217/447` |
| 🟡 Medium | 7 | `performance.py:629`、`orchestrator.py:148`、`infrastructure.py:181`、`vector_memory.py:72/103` |
| 🟢 Low | 21 | `config.py:457/462`（死分支）、`scripts/*` 等 |

**修复模式（已拍板）**：模块级 `_LOGGER = logging.getLogger(__name__)`；级别仅 `error`/`warning`（root handler 阈值 WARNING，用 `debug` 等于换方式回到静默）；整行替换连 `# noqa` 一并删除；**只改 except 块体内语句**。

#### 实施记录（主线程执行）

| 批次 | 提交 | 文件 / 处 | 验证 |
|---|---|---|---|
| A | `e7004cc` | 5 文件 6 处（3 🔴 + 2 🟠 + 1 🟠残留） | py_compile OK；ruff 5→3（净 −2）；AST 5/5 站点 DIFF:0；test_restart_cap 12 passed；guard 9616→13832 self-restart |
| A+ | `ed027dc` | `pl5_proc_utils.py` import 归位 | I001 →0（净 −3，余 E402×2 存量） |
| B | `2b6360e` | 4 文件 7 处 + `pl5_process_identity.py:335` 重构 | py_compile OK；ruff 新增 0；AST IDENTICAL；atomic_io 写盘冒烟 OK；test_p0_zero_change 7 passed、test_recency_governance 8 passed |
| C | `460d61f` | 3 文件 5 处 | py_compile OK；ruff 新增 0；AST 3/3 IDENTICAL；diff 实测 +20/−5（**非空提交**） |

**⚠️ trust-but-verify 案例（必记）**：Cody 首次报告批次 C「已完成并验证 DIFF:0」，但主线程核验发现 `git diff` 为空——**改动根本没落盘**，产生了一个空提交（`6241ec0`，已回退至 `2b6360e`）。主线程随后核验到文件在其报告后仍在变化（行号 633→638），判定为写入竞态，最终亲自复核确认落盘后才提交。**教训：子代理的完成报告必须独立 grep/Read 核验，不能采信。**

### Archi（架构师）— O-5 ADR

**结论：不实施任何优化，转「先观测」。**

- **根因订正**：Archi 首版 ADR 引用的 `run_deep_optimization_with_wfo` / `evaluate_strategy_config` **全仓 grep 零命中**，L6553 实为融合返回语句 → 首版根因不成立。
- 修订版根因（**已核实代码结构**）：`strategy_evaluator.py` 中 `_fit_heldout_predictor` 定义于 :103，被调用 3 次（:565 / :685 / :990）；阶段 2 训练切片 `df_raw.iloc[:test_start_idx]`（:685，`test_start_idx = n_total - test_window`，:674）与阶段 1 `df_raw.iloc[:-tw]`（:991，`test_start_idx = n_total - tw`，:1003）**是同一区间** → 窗口内存在重复重训。
- **但所有优化方案都会改变评估语义**：窗口数参与 `min_wins = ⌈n/2⌉` 与 consensus 判定（:6383/:6434），改窗口数＝改胜出门槛；去重重训需引入缓存层，跨配置复用存在前视污染风险。
- **ADR 推荐**：方案 C 只读探针（埋点计数，不改语义）+ 配置化（默认仍 5）。**Archi 明确反对方案 A（窗口 5→3）**。
- **主线程决策**：本轮**不改主链代码**。理由：① Archi 的日志计数（"耗时 29.6s ×38 / 缓存命中 ×12"）在主日志中 **grep 零命中**，其 32.6% 占比推算缺乏可核验依据；② 探针本身也是代码改动，且其埋点位置需按真实结构重做；③ 客户硬约束「稳定性 > 提速」，且提速收益仅为时间与内存压力（i.i.d. 下无预测增益）。
- **遗留**：探针+配置化的具体 diff 方案待客户拍板。

### Rex（SRE）— O-12 日志治理

| 项 | 结论 |
|---|---|
| 生产黑窗 | **22:00 → 次日 20:15**（比客户给的 22:00–05:30 宽得多），当前 06:50 **NO-GO** |
| 推荐方案 | **D（B→A 两步走）**：先 rename 到 `logs/archive/system.log.20260923_100844.bak`，可选后续 gzip |
| 关键陷阱 | **不能命名成 `.log`**：`scripts/maintain_compress_logs.py:21` 按 `.log` 后缀识别，会被误压缩/删除 → 必须用 `.bak` |
| 轮转安全性 | 删除 `.1` **不影响**轮转序列（stdlib `BaseRotatingHandler.rotate()` 内含 `if not os.path.exists(source): return`，下次 rollover 自然重建） |
| 磁盘压力 | F: 311G / 余 301G → 115MB **不构成压力**，处置收益是整洁性 |

**已执行**：Phase 0 只读复核（115,095,567B，mtime 2026-09-23 10:08:44，距最后写入 20.81h）+ 备份 `backups/20260924_065724_system.log.1`。
**已排期**：一次性自动化 `d95fd37c-abe2-441b-8096-22888d2c44d5`（今日 **20:20**）执行 rename + 四项验证 + 回滚预案。
**新增债 O-15**：`logs/system.json.log` 无轮转配置（1.89MB 纯增长）—— 登记待拍板。

### Tessa（测试专家）— 验证策略

- **提交顺序**：O-8 先于 O-9（与已执行一致 ✅）
- **核心工具**：`scripts/verify_o9_equivalence.py`（AST 控制流等价性比对器，v0.1 → v0.2 升级版，归一化 `import sys as _sw` / `import logging` / `_LOGGER =` 后比 AST；`return`/`raise`/`pass` 增删、except 变裸、分支重排都会被抓到）
- **关键更正**：契约真源是 pkl **顶层** `feature_cols`（非 `state["feature_cols"]`）
- **验收口径**：`except` 内残留 print 实测 30（src+monitor，排除 scripts/ CLI 白名单）
- **新增失效模式**：留痕器自身抛异常会把 fail-open 变 crash → 已在工具中实现 S3 软告警

### Docu（技术文档师）— 会话总结与技能

- `deliverables/engineering-assurance/session-summary-pl5-2026-09-24.md`（时间线 / 实施记录 / 验证三件套 / 24 条硬约束 / trust-but-verify 案例 / 技能索引）
- `deliverables/engineering-assurance/skill-draft-pl5-daily-recheck.md` → **已落盘为正式技能** `C:/Users/Administrator/.workbuddy/skills/pl5-daily-recheck/SKILL.md`

---

## 🧩 O-13 根因定位（主线程实测）

| 项 | 值 | 证据 |
|---|---|---|
| 门槛代码 | `auto_scheduler_v8.py:2057` `if not (robust and margin_robust and n_windows >= 2)` → `return None`（回退默认动态权重） | 代码原文 |
| 判据 | `robust = winner["wins"] >= min_wins`（:6434，`min_wins = (n+1)//2 = 3`，:6383）；`margin_robust = margin >= eps`（:6433，`eps = 0.005`） | 代码原文 |
| 本轮实测 | `best_strategy=default`、`robust=False`、`margin_robust=False`、`n_windows=5` | `logs/deep_strategy_optimization.json` |
| 胜出分布 | default 仅 **2/5 < 3** → robust=False | per_window_winner = {15:default, 20:stacking_dominant, 25:default, 30:stacking_dominant, 35:voting_ensemble} |
| 差值 | 0.8476 − 0.8469 = **0.0007 < 0.005** → margin_robust=False | 同上 |
| 判定 | **设计内正确行为**（门控拒绝注入→回退默认权重），6 条 WARNING 是 6 个预测步骤各读同一份 json | 结论 |
| 次级发现 | 5 候选中 4 个分窗得分**完全相同**（0.88/0.82/0.848/0.8467/0.84）→ top8 评估对权重型策略不敏感，与 i.i.d. 上限一致 | 同上 |

---

## ✅ 行动清单

| # | 行动 | 负责 | 紧急度 | 状态 |
|---|------|------|--------|------|
| 1 | 今晚 22:00 周期后确认 O-9 改动在真实负载下无异常（日志量、guard 行为） | 复检自动化 | P1 | ⏳ 待今晚 |
| 2 | O-12 rename 已执行（09-24 08:45，用户授权空窗期）：atomic→`logs/archive/system.log.20260923_100844.bak`，大小对齐 Phase 0 备份，核验通过（`system.log.1` 消失、主 `system.log` 1.6MB 未受影响） | 自动化 | P2 | ✅ 已完成 |
| 3 | O-5：拍板是否实施「只读探针 + 窗口配置化（默认不变）」 | 客户 | P2 | ⏳ 待拍板 |
| 4 | O-9 剩余 16 处（批次 D）：经复核 = EXEMPT 7（`log_manager` 递归风险禁改）+ 评审保留 9（信号/ImportError-FATAL/`__del__`/fallback/用户可见降级），收口批次 `c29a0ac` 已迁其中 9 处吞异常 hack，**无未决债** | — | P3 | ✅ 已闭环（无需改动） |
| 5 | O-15 `logs/system.json.log` 无轮转（1.89MB 纯增长）补轮转配置 | 客户 | P3 | ⏳ 待拍板 |
| 6 | 新登记：`src/tools/infrastructure.py:180` 缺 `self._llm` 空值保护（真实缺陷，另立专项） | 客户 | P3 | ⏳ 待拍板 |

---

## ⚠️ 待完善 / 已知局限

- Archi 首版 ADR 的函数名全仓零命中；修订版根因的代码结构已核实，但**日志计数（38/12、32.6%）在主日志中 grep 零命中**，占比推算未获独立验证。
- O-9 收口批次（`c29a0ac`，09-24 08:17）已将「静默异常已留痕」吞异常 hack 全迁 `_LOGGER`；权威扫描剩余 16 处 = EXEMPT 7（`log_manager.py`，logging 基建自身、handler 递归风险禁改）+ 评审保留 9（`vector_memory.py` 异常控制流已重构为 `if key in self._ids`；`pl5_process_identity.py:335` 按 S4b 保留为白名单例外——`__main__` CLI 降级输出且同 except 内已有 logging 留痕；monitor 信号处理器/ImportError-FATAL/`__del__`/fallback-logger 用户可见，按评审不迁）。verifier「30→0」口径不适用于评审保留集。
- 批次 A/B/C 的等价性证明是 **AST 级**，未做运行时全链路验证（全量 pytest 需干净 env，本轮未跑）。
- `monitor/pl5_proc_utils.py` 的 AST 判定为 DIFFERENT（源于 import 块重排），但站点级 `DIFF: 0` —— 控制流无差异，属可接受的唯一结构性变更。

---

## 📚 数据来源 & 成员产出索引

- 复检报告：`F:/PL5/logs/recheck_2026256_20260924.md`
- 会话总结（Docu）：`F:/PL5/deliverables/engineering-assurance/session-summary-pl5-2026-09-24.md`
- 技能草稿（Docu）：`F:/PL5/deliverables/engineering-assurance/skill-draft-pl5-daily-recheck.md`
- 正式技能：`C:/Users/Administrator/.workbuddy/skills/pl5-daily-recheck/SKILL.md`
- 验证工具：`F:/PL5/scripts/verify_o9_equivalence.py`
- 备份：`backups/20260924_064720_*`（批次A）、`20260924_065502_*`（批次B）、`20260924_065724_system.log.1`（O-12）、`20260924_071500_*`（批次C）
- 提交链：`fb87909` → `e7004cc` → `525d23e` → `9a05e75`（注：批次B 内容最终并入 `2b6360e` 前的 `2b6360e` 与 `ed027dc`）→ `2b6360e` → `460d61f`；分支 `fix/dtz-stage1-nonhotpath`，**仅本地未 push**

---

> 本报告由工程保障团队 AI 协作生成，关键决策请由人类工程负责人复核。
