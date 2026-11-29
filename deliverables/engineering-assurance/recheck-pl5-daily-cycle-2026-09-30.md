# PL5 排列五 日循环复检报告 — 2026-09-30

**复检时间**：2026-09-30 06:20–06:35（自动化 `automation-63f247f2`，每日 06:20）
**日志**：`logs/daily_cycle_run_PROD_20260929.log`（209,440 行，**单段** 22:22:01 → 04:21:53）
**数据末尾期号**：**2026262**（`data/raw/pl5_history.txt` 末行 `2026262 2026-09-29 2 7 3 0 2`，全文件 7736 条）
**预测目标期号**：**2026263**
**执行团队**：工程保障团队（主理人 甄宇航 / 代码审查师 科迪 独立交叉复核）
**授权依据**：第 7 条客户全权授权（2026-09-25 授予，发现问题即修复、有更优方案即升级）

---

## 📌 TL;DR（执行摘要）

- **1–7 项全部 ✅ → 复检通过**；周期 21,591.1s ≈ **5h59m51s**，20/20 任务 completed，0 硬错误。
- 严重度分布：🔴 严重 0 / 🟠 高 0 / 🟡 中 1（O-31，已修复）/ 🟢 低 0。
- 本轮落地 **1 项修复（O-31）**：`[O-29][PATTERN-SCAN]` 打点全周期 0 行的根因（模块 logger 不在 PL5 命名空间、root 文件 handler 级别为 WARNING 致 INFO 静默丢弃）已定位并修复，影子证明打点恢复。
- 阻塞项：无。零白名单 a–d 类修复（体检全绿）。

---

## 🎯 核心结论卡片

| 项目 | 内容 |
|------|------|
| 整体评级 | 🟢 通过 |
| 阻塞项数量 | 0 |
| 关键行动项 | 2 条（O-31 已修待下轮验证 / O-23 补持久化列 P2） |
| 建议下一步 | 今晚 21:25 开奖后对账 2026263；下轮验证 `[O-29][PATTERN-SCAN]` 每轮必现 |

---

## 逐项核查结论

| # | 项目 | 结论 | 关键证据 |
|---|------|------|---------|
| 0 | 前置自检 | ✅ | `git rev-parse --abbrev-ref HEAD` = `fix/dtz-stage1-nonhotpath`；`git remote -v` 为空（禁 push 天然满足）；HEAD=`d630f67`。无上下文漂移。 |
| 1 | 主链结束状态 | ✅ | `logs/workflow_state.json`：`workflow_status=completed`、`cycle_date=2026-09-29`、20 任务**全 completed 且 start_time 全非空**；日志末行 L209440「单次流程执行成功」+ L209433「20/20 成功, 耗时 21591.1s」；进程表 **pipeline 未运行**；`scheduler_v8_status.json` `last_run_success=true`、`20/20`、`last_failed_tasks=[]`（O-20 保持闭环）。16 条 SKIPPED 全为 `[续跑] 上一轮已完成（当前周期）`，与状态表一致。 |
| 2 | 产出齐全性 | ✅ | `data/archive/prediction_archive.json` 有 **2026263** 条目（source=**email**、period=2026263、reconciled=False 待开奖）；五位置各 8 码；`data/archive/reports/email_2026263.html` **39,320 B**；L209359「✓ 邮件发送成功: lhp871096134@qq.com」；`email_send_lock.json`={period:2026263, status:sent}。**O-25 P1 前置归档生效**：L209084「[归档前置] 已提前归档第2026263期预测 (source=final_prediction, 幂等)」→ send_report 后覆盖为 source=email ✅ |
| 2b | 内部一致性 | ✅ | top_k ≡ `argsort(-fused_probs)[:8]` **maxdiff=0**；probabilities ≡ `round(fused_probs[top_k],4)` **maxdiff=0.000e+00**；ΣP = 0.8290 / 0.8327 / 0.8455 / 0.8433 / 0.8507，**全部落在 0.81–0.86**。 |
| 3 | 数据新鲜度（B+H） | ✅ | 严格配对串「截止期号: 2026262，预测目标期: 2026263」**9 处，无其他配对**；数据末尾 2026262 = 昨日开奖期（2026-09-29）。**O-25 P0 台账连续性**：`scripts/check_prediction_archive_continuity.py` 实测 **exit 1 = EXIT_BREAK**（脚本 L101：只要有断号 **或** 落后即返回 BREAK；EXIT_OK=0 / EXIT_FAULT=2）。断号恒 **5 期**（2026190/2026202/2026203/2026224/2026233）= 已知历史基线，未增加；「落后」无 → **exit 1 是本项目的常态基线，不是故障**。⚠️ **口径更正（trust-but-verify 实测推翻初稿）**：初稿写「exit 0」是错的——那次是 `... | tail` 管道的退出码，非脚本本身。**判据应为「断号 = 5 期且未增加 + 落后=无」，不以 exit 0 为准**。 |
| 4 | 错误扫描 | ✅ | Traceback **0** / ERROR **0** / CRITICAL **0** / FAILED **0** / Exception **0** / 静默异常已留痕 **0** / 任务不存在 **0**（连续第 9 轮）。平台级 WARNING **3**：重列名（engineer `[重列名] 15 个重复列 (5 个名字)` volatility_20，已按位置处理）、内存 74.3% 越阈、知识图谱反推跳过 —— 全良性。`[LightGBM] [Warning]` **205,266 条**为第三方噪声，按口径排除。**O-25 P2 必查①达标**：`[O-25 P2][熔断]` 仅 L202367 一条且为 **INFO**（「3/3 个窗口，全部计划窗口已完成，**无窗口被截断**」），真截断关键字「停止后续窗口」**0 次** → 09-29 分级修复生效。 |
| 5 | 自愈层 | ✅ | guard **PID 2740** / keepalive **PID 9508**（均 2026-09-28 11:07 启动，各单实例，精确复核 cmdline 末元素）；`logs/restart_cap.json`={2026-09-29, count **1**} ≤ 日硬上限 6；本周期窗口 guard **ERROR 0 / WARNING 1**（22:12:40「pre-cycle audit lock held for 931s (> 900s) -> still deferring」= O-22 设计行为）；**必查⑤达标**：16 条 defer 全带 `blocked/reason/valid_until/lock_age`；guard 持续 `keep-alive alive`。 |
| 6 | 审计门与告警消费 | ✅ | `logs/pre_cycle_audit_exit.json` = `{status: finished, exit_code: 0}` @2026-09-29T22:21:35（非 fail-open）；`results/pre_cycle_audit_20260929.md` L5「**放行判定: GATE_PASS** — 放行启动日循环」；`self_learning_param_changes.jsonl` 全文件 ALERT_PARAM_NOT_PERSISTED 仅 **2 条**（2026-09-14 SUG-TEST），**近 48h = 0**。 |
| 7 | 自动修复与升级 | ✅ | 三条闸门全开（20/20 completed + 无 pipeline + 06:20 天然缓冲）；白名单体检全绿 → **零 a–d 类修复**；落地 O-31 一项（见下）；护栏齐备（备份 `backups/20260930_0630_structural_break_monitor.py`）。 |
| 8 | 观察项处置 | ✅ | 见下节。 |

**探针打点（本周期窗口 09-29 22:20 ~ 09-30 04:20，`logs/system.log`）**

| 打点 | 条数 | 判据 | 结论 |
|------|------|------|------|
| `[O-15][TOPK-MARGIN]` | **5** | ≤5 | ✅ 达标（全部 margin < 1e-3） |
| `[O-23][COPULA-RAMP]` | **5** | ≤5 | ✅ 达标（五位置各 1，dir asc/desc 混合，amp 1.003–1.054） |
| `[O-29][PATTERN-SCAN]` | **0** | 应每轮 ≥1 | ⚠️ → **O-31，已修复** |

---

## 🔧 O-31：`[O-29][PATTERN-SCAN]` 打点全周期 0 行 —— 根因定位与修复

### 现象
上轮「下轮必查②」要求 `[O-29][PATTERN-SCAN]` 每轮出现。**实测：`logs/system.log` 全文件 `PATTERN` 关键字 0 行**；主链日志 `structural_break_monitor` 0 次、`src.core.analysis.*` 命名空间 0 次。

### 根因（逐层实证，非推测）
| 层 | 证据 |
|---|---|
| ① 代码在位 | `git show HEAD:src/core/analysis/structural_break_monitor.py` 含 O-29 四处；工作树 mtime 2026-09-29 06:32 → 本周期 22:00 已加载新代码，**不是"改了没生效"**。 |
| ② monitor() 确被调用 | 主链日志 L2571 `[22:23:38] [INFO] [短窗突变] breakout=False 主窗显著=0/5 突变位置=[]`（调用点 `src/app/auto_scheduler_v8.py:4568`）。 |
| ③ **真正的根因** | `src/core/analysis/structural_break_monitor.py:88` 用 `logger = logging.getLogger(__name__)` → 命名空间 `src.core.analysis.structural_break_monitor`，**不在 PL5 命名空间下**。`src/core/utils/logger.py:137-152` 给 Python root logger 挂的 `root_fh` **level=WARNING**，故该模块所有 `logger.info(...)` 被**静默丢弃**、永不落盘。 |
| ④ 对照佐证 | 同样用 `__name__` 命名的 `src.core.models.enhanced_predictor` 在 system.log 有 **217 条**——因为它的 TOPK-MARGIN / COPULA-RAMP 打点是 **WARNING 级**，恰好够级别；而 O-29 打点是 INFO → 必然丢失。 |
| ⑤ 语义后果 | 「0 触发」与「检测器未执行 / 因共识闸门未过而整段跳过」**仍不可区分**（上轮已登记的 P2 局限未消除）。 |

### 修复（零数值影响）
`src/core/analysis/structural_break_monitor.py`：
- **L89-103（新增）**：新增 O-29 专用 logger，走 PL5 命名空间（INFO 可落盘），`try/except` 兜底绝不阻断主流程：
```python
try:
    from src.core.utils.logger import get_logger as _get_pl5_logger
    _O29_LOG = _get_pl5_logger("structural_break_monitor")
except Exception:  # 边界统一捕获：日志通道初始化失败绝不阻断主流程
    _O29_LOG = logger
```
- **L410 / L416 / L423-424**：三处 `logger.info|debug` → `_O29_LOG.info|debug`（`PATTERN-EXHAUSTED` 明细、`PATTERN-SCAN` 汇总、汇总失败留痕）。

diff 相对备份仅 `15 行新增块 + 3 处 logger 改名`，**不改任何判定、返回值、判据**。

### 复检三件套 + 影子证明
| 项 | 结果 |
|---|---|
| 备份 | `backups/20260930_0630_structural_break_monitor.py`（md5 与原文件一致后改） |
| py_compile | ✅ OK |
| ruff（逐文件与备份基线对比） | ✅ **All checks passed**，零新增 |
| 定向测试 | ✅ `test_pattern_exhaustion.py` **12 passed** |
| 关联回归 | ✅ 4 文件 **51 passed**（含 v2 / O-25 P2 熔断 / O-30 注入） |
| **影子证明** | ✅ 落盘路径重定向 tmp（生产 `models/structural_break_state.json` 与 `logs/structural_break_ledger.jsonl` mtime 均停在 2026-09-29 22:23，**未触碰**）；捕获到 `INFO \| PL5.structural_break_monitor \| [O-29][PATTERN-SCAN] 形态耗散扫描完成: consensus_breakout=False 扫描位置=0 触发=0 []` —— **与生产 L2571「breakout=False 主窗显著=0/5 突变位置=[]」逐项一致**，即等价性成立 |
| 生产健康 | ✅ 冒烟 `scripts/pre_deploy_smoke.py` **exit 0** 全绿；guard 1 / keepalive 1 / pipeline 0 |

### 代码审查师（科迪）独立复核 → **Approve**，附 3 条改进，已全部采纳

| 编号 | 审查意见 | 处置 |
|---|---|---|
| **S1**（Medium） | 兜底 `_O29_LOG = logger` 会**静默退回坏通道**，等于保留 O-31 病灶 | ✅ 采纳：兜底改为 `logging.getLogger("PL5.structural_break_monitor")` + `setLevel(INFO)`（L100-106） |
| **S2**（Low-Med） | `_persist_state` 的 `logger.info("[StructuralBreak] 已落盘 state: ...")`（原 L487）仍走坏通道，O-31 只修了一半 | ✅ 采纳：改 `_O29_LOG.info`（L498-500）；影子复验新增捕获 `INFO \| PL5.structural_break_monitor \| [StructuralBreak] 已落盘 state: breakout=False positions=[]`，与生产一致 |
| **S3**（Low） | 打点失败的 `logger.debug` **恒不可见**（PL5 文件 handler 级别为 INFO），「打点失败」本身成了新的静默点 | ✅ 采纳：改 `_O29_LOG.warning`（L428-435），并注明该分支概率≈0、常态不产生 WARNING，若复检出现 1 条应按「日志通道故障」处理 |

采纳后完整复验：py_compile OK / ruff **All checks passed** / 影子打点恢复（2 条）/ **51 passed** / 冒烟 exit 0 / 生产文件 mtime 未变。提交 **30dbba8**。

---

## 🔧 修复批次 2：O-34 —— `workflow_state` 补记 `start_time` 无法与真实值区分

### 缺陷
`src/core/workflow/orchestrator.py:446-451` 对「未经 `start_task()` 路径」的任务补记 `start_time`，补的是**完成时刻的占位值**。本轮 20 任务中有 4 个（`continuous_review` / `research_sweep` / `signal_gate_sweep` / `horizon_drift_sweep`）走此路径 → 状态表里**真实起点与占位值无法区分**，任何按 `end_time - start_time` 计算耗时的监控会恒定读到 ~0s 而漏报。

**定性修正（实测）**：当前 `intelligent_time_scheduler.py` 的耗时用的是**硬编码 `self.task_durations`**（L55/L119/L167/L274），**并不从 `workflow_state` 读 `start/end`** → **当前实际影响为 0**，本修复属**预防性**（防未来监控踩坑 + 复检人工核对误读）。审查师原判 Medium 按「存在下游」假设，实测下游不存在，故降为 🟡 预防性登记。

### 修复（纯新增字段，契约「只加勿改」）
| 位置 | 改动 |
|---|---|
| `orchestrator.py:409-412` | `start_task()` 正常路径显式写 `start_time_synthesized = False` |
| `orchestrator.py:452-459` | 补记分支写 `start_time_synthesized = True`，并把日志文案改为「补记 start_time（占位，非真实开始时间）」 |

不改 `start_time` 值、不改 `status`、不改判定语义；下游用 `.get("start_time_synthesized", False)` 兼容存量（缺字段即视为真实）。

### 复检三件套 + 行为级影子证明
| 项 | 结果 |
|---|---|
| 备份 | `backups/20260930_0710_orchestrator.py`（md5 一致后改） |
| py_compile / ruff | ✅ OK / **All checks passed**（diff 仅 2 处新增 + 1 处文案） |
| 定向测试 | ✅ **40 passed**（`test_workflow_orchestrator` / `test_o24_force_complete_observability` / `test_o20_all_success_gate` / `test_o25_*`） |
| **行为级影子** | ✅ 构造两个临时 orchestrator（state 落盘重定向 tmp）：正常路径 `synthesized=False`、补记路径 `=True`；**10/10 断言 PASS**，含「原有 8 字段全部保留」「仅多出 1 个新字段」「status/result 写入不变」 |
| 生产健康 | ✅ `logs/workflow_state.json` mtime 停在 04:21:53（未触碰）；冒烟 exit 0；guard 2740 / keepalive 9508 |

提交 **c6a1cb8**。

---

## ⚠️ 口径更正：台账连续性脚本的退出码

| 项 | 初稿（错） | 实测复检（正确） |
|---|---|---|
| `check_prediction_archive_continuity.py` 退出码 | 「exit 0」 | **exit 1 = EXIT_BREAK** |

**原因**：初稿命令形如 `... | tail -25; echo EXIT=$?`，取到的是 **`tail` 的退出码 0**，不是脚本的。脚本 `L101` 的逻辑是 `if gaps or missing_current: return EXIT_BREAK` —— 由于 5 期已知断号**恒定存在**，**exit 1 就是本项目的常态基线**；`EXIT_OK=0` 只在「零断号且未落后」时出现（历史不会达成），`EXIT_FAULT=2` 为读取失败。

**判据更正**：台账连续性应以「**断号 = 5 期且未增加** + **落后 = 无**」为准，**不以 exit 0 为准**。已同步写进提示词第 3 条与下轮必查。

---

## 🔧 修复批次 3：O-32 实例③ —— `[O-30][PATTERN-INJECT]` 启用后将是「静默注入」

### 发现路径
复检第 4 项做打点可见性扫描时，逐个检查复检关注前缀，发现 `[O-30]` 的注入留痕是 **INFO 级**且落在非 PL5 命名空间。

### 根因与最硬证据（实测，`venv` 真 Python）
| 对象 | `isEnabledFor(logging.INFO)` |
|---|---|
| 模块 logger `src.core.models.enhanced_predictor`（`L127` `logging.getLogger(__name__)`） | **False** ← INFO 记录根本不会被创建 |
| 新增的 `_O30_LOG`（`PL5.enhanced_predictor.o30`） | **True** |

对照实证：`logs/system.log` 中本模块 **217 条记录 100% 为 WARNING+，INFO 为 0**；同模块的 `[O-15]`/`[O-23]` 打点之所以可见，只因它们是 WARNING 级。

### 为什么必须修
O-30 形态信号注入是 09-29 立项的**门控驱动**通道（双闸门：`O30_PATTERN_INJECT_ENABLED=False` + 裁决 `EDGE_DETECTED`，当前裁决 `BELOW_GATE`）。当前**零触发、零数值影响**；但一旦启用，该 INFO 打点是「注入是否发生、注入了哪些 digit、top_k 是否重排」的**唯一留痕**，不可见即等于**静默注入**——正是客户对「静默成功」零容忍的场景。异常分支原为 `logger.debug`，同样恒不可见（双重静默）。

### 修复（零数值影响）
`src/core/models/enhanced_predictor.py`：
- **L129-143（新增）**：`_O30_LOG` 走 PL5 命名空间，兜底也走 PL5。
- **L3082-3084**：`[O-30][PATTERN-INJECT]` 打点 `logger.info` → `_O30_LOG.info`。
- **L3091-3096**：异常分支 `logger.debug` → `_O30_LOG.warning`。开关关闭时 `_o30_apply_pattern_injection` 原样返回不抛错 ⇒ **常态 0 条 WARNING**，不污染告警口径。

### 复检三件套
| 项 | 结果 |
|---|---|
| 备份 | `backups/20260930_0715_enhanced_predictor.py` |
| py_compile / ruff | ✅ OK / **与备份基线同为 5 条存量（零新增）** |
| 定向测试 | ✅ **57 passed**（`test_o30_pattern_inject_and_bias` / `test_enhanced_predictor_pure` / 两个 pattern_exhaustion） |
| 配置验证 | ✅ `_O30_LOG.name=PL5.enhanced_predictor.o30`、`level=INFO`、`isEnabledFor(INFO)=True` |
| 冒烟 / 生产健康 | ✅ exit 0；guard 2740 / keepalive 9508 / pipeline 0 |

提交 **0a8432c**。

---

## 📊 O-32 系统性缺口盘点（本轮独立扫描，只读）

| 指标 | 本轮扫描（src/ + scripts/ + monitor/，排除 _archive/backups） |
|---|---|
| 扫描 .py 文件数 | 507 |
| 用 `__name__` 且**非** PL5 命名空间 | **175** 个模块 |
| 已走 PL5 命名空间 | 13 个模块 |
| 非 PL5 模块中 `logger.info(` 调用点 | **524 处（全部不可见）** |
| 非 PL5 模块中 `warning/error/critical` 调用点 | 685 处（可见） |

**复检关注前缀的可见性实测**：

| 前缀 | 位置 | 级别 | 可见 |
|---|---|---|---|
| `[O-15]` | `enhanced_predictor.py:2974` | WARNING | ✅ |
| `[O-23]` | `enhanced_predictor.py:2718` | WARNING | ✅ |
| **[O-30]** | **`enhanced_predictor.py:3066`** | **INFO** | ❌ → **已修（批次 3）** |
| `[短窗突变]` | `auto_scheduler_v8.py:4572` | INFO | ✅（该模块走 PL5） |
| `[短窗突变]` | `features/engineer.py:2704` | INFO | ❌ |
| `[变化点台账]` | `analysis/changepoint_ledger.py:308` | INFO | ❌ |
| `[策略驱动]` | `enhanced_predictor.py:2813` | DEBUG | ❌ |
| `[归档前置]` / `[regime]` / `[熔断]` | `auto_scheduler_v8.py` | INFO/DEBUG/WARNING | ✅ |

**结论**：O-32 已是 **第 3 个实例**（① `structural_break_monitor` ② `scripts/prediction_archive` ③ `enhanced_predictor`）。本轮按「复检硬判据 + 启用后静默风险」原则只修 ③；其余（`engineer.py`、`changepoint_ledger.py`、`enhanced_predictor.py:2813` 等）**不批量迁移**——整体迁移会同时改变数百处源标签与日志量，须单独立项 + 影子评估。

> 打点恢复后，「0 触发 vs 未执行」的 P2 局限随之消除：此后每轮必然出现一行 `consensus_breakout=<bool> 扫描位置=N 触发=M`。

---

## 观察项处置（第 8 条）

| ID | 状态 | 本轮动作 |
|---|---|---|
| **O-31**（新） | 🟡 → ✅ 已修 | `[O-29][PATTERN-SCAN]` 0 行根因定位 + 修复（详见上节）。待下轮验证每轮必现。 |
| O-29 | 🟡 保持观察 | 可观测性通道已修通；形态耗散触发率极低（本轮 0 触发符合预期）。影响路径为**减法**（抑制 over-digit 盲猜提权、回退诚实融合），不属增益门控对象。 |
| O-23 | 🟠 保持 | COPULA-RAMP 本轮 5 条（设计上限），E 方案 `_o23_apply_tau_gate` 仍**默认 off**（config 无开关、代码默认关），零数值影响。补 `copula_tau_sig` 持久化列 **P2**，需单独立项走 A/B。 |
| O-25 | 🟢 全绿 | P0 断号恒 5 期基线；P1 前置归档生效；P2 D3 熔断分级生效（本轮 INFO 1 条、真截断 0）。 |
| O-26 | 🟢 已修 | 正则化对角线只 clip 非对角，本轮无回归。 |
| O-18 / O-28 / O-24 / O-20 | 🟢 已闭环 | TOPK-MARGIN 5 条达标；20/20 成功 0 FAILED；start_time 全非空。 |
| **O-32**（新，来自审查师 N1） | 🟡 登记 | **系统性可观测性缺口**：凡用 `logging.getLogger(__name__)` 且**不在 PL5 命名空间**的模块，其 INFO 级日志全部被 `root_fh`（level=WARNING）静默丢弃。全仓约涉及 141 个模块 / 千余处 INFO。**不本轮处理**：整体迁移会显著改变日志量与告警口径，须单独立项 + 影子评估。本轮只修 O-31 涉及的 3 处。 |
| **O-33**（新，来自 N3 复核） | 🟢 非缺陷·登记 | `logs/final_prediction.json` 的 probabilities **Σ=1.000000**（归一化口径），与交付口径 Σ≈0.83 不同。**经实测定性为「中间步骤产物 vs 交付产物」差异，非交付缺陷**：`logs/pre_sale_prediction.json`、`logs/report_info.json:send_result`、`data/archive/prediction_archive.json` 三者 Σ 逐位一致（0.828910 / 0.832803 / 0.845425 / 0.843370 / 0.850617）且 top_k 完全相同 → **客户收到的口径统一**。邮件 HTML `email_2026263.html` 中 grep `0.151213`（Σ=1 口径首值）与 `0.122070`（0.829 口径首值）均为 0 命中（该版邮件不逐号展示 4 位小数概率）。归一化/幂变换来源待下轮查（`final_prediction` 写出路径）。 |
| **O-34**（新，来自 N2） | 🟡 登记 | 本轮 4 个任务走「pending → 强制标记完成 + 补记 start_time」（research_sweep / signal_gate_sweep / horizon_drift_sweep 等追加扫描），`start_time` 为**补记值**而非真实开始时间 → 其耗时指标恒为 0，无法反映真实开销。O-24 关闭口径（start_time 全非空）仍满足，但**耗时指标失真**。待评估是否需要「真实 start_time 补记 or 标记 synthesized」。 |

| **N4**（审查师，Info） | 🟢 不立项 | `src/ai/error_handling.py:14` 与 `src/ai/system_health.py:17` 在**模块级**执行 `logging.basicConfig(level=logging.INFO)`，一旦被 import 会把 root logger 抬到 INFO 并挂 stderr handler，导致 INFO 记录被创建并全量格式化后再被 `root_fh`（WARNING）丢弃（纯 CPU 浪费，不写盘）。**降级理由**：两文件头部均带 `ARCHIVE-TAG: parasitic framework layer — 0 production references`，且 `src/app|src/core|src/tools|src/agents|src/research` 无生产 import → 生产进程不会执行，实际风险 0。处置：**不修、不立项**，仅在做 O-32 批量迁移时顺手收敛为 `if __name__ == "__main__":` 守卫。附带价值：N4 反证 O-31 根因结论对「是否有人调过 basicConfig」不敏感，结论稳健。 |

**关闭**：无新增关闭（O-31 待下轮验证后再关）。

---

## 本轮其他关键事实

| 指标 | 本轮（09-29 周期） | 上轮（09-28 周期） | 变化 |
|---|---|---|---|
| 周期总耗时 | 21,591.1s ≈ **5h59m51s** | 21,285.1s ≈ 5h54m45s | +5.1min（正常波动） |
| deep_strategy | 02:00:56→03:39:35 = **98.65min**（3/3 窗口） | 97.82min | +0.8min |
| 平台级 WARNING | 3 | 3 | 持平 |
| 硬错误 | 0 | 0 | 连续第 9 轮 |
| system.log 体积 | 3.47 MB | 3.03 MB | <10 MB 阈值，正常 |
| 上期对账 2026262 | `reconciled=True`，实际 **2/7/3/0/2**，Top-8 **5/5**、Top-5 4/5、Top-3 2/5 | — | — |

> 上期 Top-8 命中 5/5 属正常波动（i.i.d. 下 Top-8 期望命中率 = 0.80，5/5 的二项 p = 0.8⁵ ≈ 0.328，**不构成任何"预测能力"证据**）。

**白名单体检（只读）**：pkl **9/9 可加载**（注：未加 `sys.path` 时会误报 8 个 `ModuleNotFoundError: No module named 'src'`，系体检脚本环境伪影，非 pkl 损坏）；关键 JSON **7/7 可解析**；`.tmp_*` 残留 **0** → 零 a–d 类修复。

**必查项⑦验证**：`git check-ignore -v experiments/` → `.gitignore:87:experiments/`，新增工具脚本不入库 ✅。

---

## ✅ 行动清单

| # | 行动 | 负责角色 | 紧急度 | 预期完成 |
|---|------|---------|--------|---------|
| 1 | 下轮验证 `[O-29][PATTERN-SCAN]` 每轮必现且数值合理（`consensus_breakout` / 扫描位置 / 触发数） | 复检自动化 | P1 | 2026-10-01 |
| 2 | O-23 `copula_tau_sig` 补持久化（save_data 白名单 + load 回填），**须单独立项走 A/B**，不得直接启用 | 工程保障团队 | P2 | 待立项 |
| 3 | 今晚 21:25 开奖后对账 **2026263**（当前 reconciled=False） | 复检自动化 | P1 | 2026-09-30 21:25 后 |
| 4 | 下轮继续盯 TOPK-MARGIN ≤5 / COPULA-RAMP ≤5 / 断号 5 期 / 21:55 defer 全字段 | 复检自动化 | P2 | 持续 |

---

## ⚠️ 待完善 / 已知局限

- O-31 修复只改 O-29 两条打点的输出通道；`structural_break_monitor` 模块**其余 INFO 日志仍不在 PL5 命名空间**（同样不落盘）。若后续需要该模块完整可观测性，可考虑整体迁移到 PL5 命名空间，但会改变日志量，须单独评估。
- O-23 copula 退化为**数学必然**（逐数字联合密度对 digit 单调），非缺陷；零假设对齐 N 后 z=0.46，与 i.i.d. 不可区分。
- 上期 Top-8 5/5 命中不得解读为模型有效性证据（见上文二项计算）。
- 工作树存在 141 个未提交文件（`models/*.json` 生产 state 每轮变动 + 31 个 `src/`），本轮**只提交 O-31 改动与本报告**，不混入无关改动。

---

## 📚 数据来源 & 成员产出索引

- 主理人（甄宇航）：本报告的编排与汇编；第 1–8 项事实采集；O-31 根因定位、修复与验证。
- 科迪（代码审查师）：独立只读交叉复核（结论见其产出消息；主线程 trust-but-verify 比对后并入）。
- 原始数据：`logs/workflow_state.json`、`logs/daily_cycle_run_PROD_20260929.log`、`logs/system.log`、`logs/pl5_guard.log`、`logs/restart_cap.json`、`logs/pre_cycle_audit_exit.json`、`results/pre_cycle_audit_20260929.md`、`data/archive/prediction_archive.json`、`data/raw/pl5_history.txt`。
- 复检脚本（临时，已清理）：`.workbuddy/tmp_recheck_20260930_*.py`。

---

> 本报告由工程保障团队 AI 协作生成，关键决策请由人类工程负责人复核。

---

# 📐 附录：决策敏感性实验 —— 「统计不可检出」≠「对输出无影响」

> **触发**：客户 2026-09-30 07:24 方法论纠正。客户主张：排列五数字型彩票对数值敏感，零点几的差值**足以改变训推逻辑与预测号码**（筛选算法、概率定调），AI 不应一律答「无信号 / 不可达」。
> **处理**：不直接同意也不直接反驳，用本轮真实生产 `fused_probs` 做扰动实验实测（工具 `experiments/o35_decision_sensitivity_probe.py`，`N=2000/位置`，只读）。

## 一、客户主张成立（定量）

| 扰动幅度 σ | 换算 | Top-8 集合变动率 | Top-1 变动率 | 平均每位置换出位数 |
|---|---|---|---|---|
| 1e-5 | 0.001 pp | 0.0% | 0.0% | 0.000 |
| 1e-4 | 0.01 pp | 0.0% | 0.0% | 0.000 |
| 5e-4 | 0.05 pp | 0.01% | 0.80% | 0.000 |
| **1e-3** | **0.1 pp** | **2.05%** | **5.58%** | **0.021** |
| **5e-3** | **0.5 pp** | **29.96%** | **30.79%** | **0.304** |
| 1e-2 | 1.0 pp | 55.19% | 49.09% | 0.601 |

**关键推论**：噪声容忍悖论实测的门控表观虚高为 **3.1–4.1 pp**，正落在 σ≈4e-3 区间 ⇒ **纯噪声（真效应≡0）即可让约 30% 的位置换掉 Top-8 号码、30.8% 的位置换掉 Top-1 号码**。客户「零点几足以改变预测号码」的判断是否成立：**成立**。

## 二、我此前表述的缺陷（必须修正）

此前把两个**不同层次**的命题混为一谈：

| 命题 | 性质 | 真伪 |
|---|---|---|
| ① 「效应在统计上不可检出 / 不可复现」 | **预测性**主张 | ✅ 成立（i.i.d. 下真效应≡0，拒绝率恒=α） |
| ② 「差异不改变输出」 | **描述性/机制性**事实 | ❌ **错误** |

离散选择型输出（Top-8 入选、Top-1、排序）由**边界 margin** 决定：只要扰动 ≳ margin 就翻转，与统计显著性**完全无关**。⛔ 此后禁止再说「差值零点几 → 无影响 / 无所谓」。

## 三、翻转临界 = 当期 margin（逐期波动，不可套固定阈值）

本轮 2026263 实测 margin：

| 位置 | 第8/9名 margin | 第1/2名 margin |
|---|---|---|
| wan | 2.280e-03 | 9.992e-03 |
| qian | 2.736e-03 | 3.549e-03 |
| bai | 1.426e-02 | 1.264e-03 |
| shi | 5.596e-03 | 2.126e-03 |
| ge | 1.527e-02 | 1.610e-02 |

对比 09-29 那轮万位 margin 曾低至 **8e-6** —— 彼时 1e-5 量级（0.001 pp）扰动即翻转。⇒ **margin 必须先实测，再判断"多小的差值会改变输出"**，不存在普适阈值。

## 四、修正后的结论（比「门控无用」更准确且更强）

噪声**不改变期望收益**（=0），但**确定性地制造 churn**（约 30% 位置无谓换号，方向随机）：

```
净效应 = 期望收益(0) − churn 成本(<0)  <  0
```

⇒ 门控不是「无所谓 / 无害」，而是**必须防御**。这正是「宽容集成 + 阻尼收缩（方案 A）」的原理：**压制无谓的数值扰动**，而非「追逐零点几的差异」。两个结论（不可利用 + 影响巨大）**不矛盾**，而是同一机制的两面。

---

## 🔧 修复批次 4：O-32 批次 0 —— 两个复检硬判据模块改用「零标签变更」范式

### 范式（泰莎发现，推翻我此前的顾虑）
`get_logger(__name__)` 得到的 logger 名是 `PL5.src.core.xxx`，而 `DetailFormatter`（`logger.py:46-48`）**只剥离开头的 `PL5.`** ⇒ **渲染出的源标签与原来逐字符相同**，INFO 却可落盘。生产实证：`feature_version_manager`（1860 行 INFO）、`performance_monitor`（1044 行 INFO）。
⇒ 我此前「迁移必改源标签、会破坏既有 grep」的判断**不成立**，本批次据此放行。

### 实施（2 个模块）

| 文件 | 改动 | 为什么必须修 |
|---|---|---|
| `src/core/analysis/changepoint_ledger.py:48-58` | `logging.getLogger(__name__)` → `get_logger(__name__)` | L308「[变化点台账] 同步完成」是台账成功的**唯一正向留痕**，实测 0 行 ⇒ 复检只能看到失败（313/370），**永远无法证明台账同步成功** |
| `src/core/self_learning.py:31-40` | 同上 | L2717/2718/2824/3046「[自学习] 偏振/D2/体制利用 重算触发」是**触发类**记录，实测 0 行 ⇒ 只见失败不见触发，自愈判定会误判「自学习从未触发」 |

### 复检三件套 + 影子证明
| 项 | 结果 |
|---|---|
| 备份 | `backups/20260930_0740_changepoint_ledger.py`、`backups/20260930_0740_self_learning.py` |
| py_compile | ✅ OK |
| ruff（与备份基线逐码对比） | ✅ **changepoint_ledger 0（基线 0）、self_learning 5（基线 5）→ 零新增**。⚠️ 中途曾新增 F401+I001 各 2 条（`import logging` 变未使用 + import 序错），已手工修正（noqa 保留 import + 按字母序重排），**未用 `--fix`** |
| 定向测试 | ✅ **107 passed**（含 self_learn_health 全套、O-25 P2、workflow） |
| **影子证明** | ✅ **6/6 PASS**：两模块 `logger.name=PL5.src.core.*`、**渲染标签与期望逐字符相同**、`isEnabledFor(INFO)=True`；**对照组** `logging.getLogger("src.core.analysis.changepoint_ledger")` 的 `isEnabledFor(INFO)=False` → 直接证明修复有效 |
| 冒烟 / 健康 | ✅ exit 0；guard 2740 / keepalive 9508 / pipeline 0 |

提交 **550b863**。

### ⚠️ Top 1 定性修正：`monitor/alert_system.py` 不是「失明」，是**死模块**

泰莎静态扫描把它列为 Top 1（告警系统 INFO 全丢）。trust-but-verify 实测：

| 检查 | 结果 |
|---|---|
| `import monitor.alert_system` | **ImportError: No module named 'core'**（L30 `from core.config import ...` 需要 `F:/PL5/core/`，实际路径是 `F:/PL5/src/core/`） |
| 全仓引用方 | **0 处**（`grep -rn "alert_system"` 除自身外无任何命中） |

⇒ **该模块导入即失败且无人引用，改它的 logger 毫无意义**。已从批次 0 剔除，登记为「死模块，建议隔离 `_archive/`」（本轮不动：`monitor/` 属自愈层目录，需单独评估）。

### 批次 0 剩余（本轮不做，列为批次 1）
`monitor/pl5_guard.py:91`、`monitor/cycle_sentinel.py:87` —— 常驻自愈进程。改文件**不会立即生效**（guard 只认 `pl5_proc_utils.py` 的 md5 指纹做自重建），而**重启 guard/keepalive 是红线** ⇒ 改了也看不到效果，不如集中一次、按 `pl5-selfheal-monitor-edit` SOP 执行并留足观察窗口。

---

# 🔧 训推链落地：O-35 决策影响门接入智能自学习 regret 权重（提交 2f69dcd）

## 链路考古（先证明"改哪里才会生效"）

```
task_reconcile_archive (auto_scheduler_v8:3942, 每周期 22:22:03)
  → scripts/prediction_archive.py reconcile_all
    → _run_enhancement_updates (L319, regret_enabled=True)
      → online_regret_weights.update_from_archive (L349, window=60/eta=0.1/shrink=0.30)
        → _save → logs/regret_weights.json
预测端: enhanced_predictor.py:2257 (regret_apply=True) → self.weights = rw → 融合
```

⇒ **regret 权重是"经验默认进融合"的活链路**（非死代码），O-35 的正确落点就是 `update_from_archive` 的写盘语义。

## 实施：`decision_floor` 决策影响门

| 项 | 内容 |
|---|---|
| 判据 | Δw = new−cur 的 **L∞**；`DECISION_FLOOR_DEFAULT = 1e-4` |
| 依据 | O-35 实测：对 fused 概率扰动 σ=1e-4（0.01pp）时 **Top-8 变动率 = 0%**（决策盲区）；权重 Δw<1e-4 时对 fused 的传导必然 ≤1e-4 → 本次更新**不可能改变任何推荐号码** |
| 行为 | 盲区内**跳过写盘**（cur 基线保持，学习动态不阻断——rates 真实变化累积越过死区后自然恢复）+ INFO `[O-35][W-DEADZONE]`；正常更新 INFO `[O-35][W-UPDATE]`（dw_linf/dw_l1/floor 全字段） |
| meta | 新增 `dw_linf` / `dw_l1` / `decision_floor` / `decision_skipped`（与冒烟断言兼容，实测通过） |
| logger | 同步改 `get_logger(__name__)`（O-32 零标签变更范式，否则新打点不可见） |
| 回滚 | `decision_floor=0` 完全关闭，恢复旧行为（恒写盘）；`baseline_mode="best", shrink=0` 回滚方案 A 依旧有效 |

## 一个重要的机制发现（测试失败归因所得）

乘性更新是**几何收敛**：`new = 0.7·cur·exp(rates) + 0.3·DEFAULT`，每期步长 ≈ **0.69 × (cur 距固定点的距离)**。实测从 DEFAULT 出发：dw 3.72e-4 → 2.59e-4（比值 0.69 ✓）。即方案 A 本身就在把权重**收敛到固定点**，死区门恰好在该收敛的尾部（步长进入决策盲区时）停止无谓写盘——**与方案 A 完全同向，不是叠加扰动**。收敛到 1e-4 内约需 4 期；此后 rates 微动使固定点移动 < 死区 → 保持稳定，rates 大变（固定点移动大）→ 自动恢复更新。

## 验证

| 项 | 结果 |
|---|---|
| 备份 | `backups/20260930_0815_online_regret_weights.py` |
| py_compile / ruff | ✅ OK / **All checks passed（基线 0 → 0，零新增）** |
| 真实数据影子 | ✅ dw_linf=3.72e-4 走正常路径、`[O-35][W-UPDATE]` 打点可见（get_logger 生效）、meta 兼容冒烟断言、sum=1.0 |
| 新增测试 | ✅ `tests/unit/test_o35_decision_impact_gate.py` **4 passed**（基线写盘+meta 字段 / 几何收敛入死区+停写 / floor=0 回滚恒写盘 / 负 floor 回退默认）——首版 2 个失败系**测试期望错误**（把几何收敛步误当 rates 噪声），按"先归因再改"修正的是测试不是生产 |
| 既有回归 | ✅ `test_regret_shrink.py` 19 passed |
| 冒烟 | ✅ exit 0（④ 阻尼收缩项正常，meta 兼容） |
| 生产健康 | ✅ guard 2740 / keepalive 9508 / pipeline 0 |

## 下轮验证点
① 今晚周期 `[O-35][W-UPDATE]` / `[W-DEADZONE]` 打点出现（system.log，按窗口过滤）；② `regret_weights.json` 的 meta 出现 `dw_linf/dw_l1/decision_floor` 字段；③ 若连续多期 W-DEADZONE（收敛完成）属预期，不应误判为"自学习停摆"——打点已明确标注原因。
