# 审计修复复核报告 · 2026-10-25

> 复核对象：`system-audit-fixes-2026-10-25.md` 的 10 项修复声称
> 复核方式：**逐项实测**（不采信声称值），命令与输出均落盘可复现
> 复核人：主理人 + 工程师/架构师（团队 `software-pl5-audit-fix`）
> 原则：只动能被验证的部分；重构类只出登记表等拍板

---

## 一、复核总表（实测 vs 声称）

| ID | 声称状态 | 声称证据 | **实测结论** | 判定 |
|---|---|---|---|---|
| **A1** | ✅ 已修 `f6c68a4` | 复用主链产物 0.1s；结论逐字段一致 | 复用路径成立：`check_process_monitor()` 实测 **0.30s**、`status=pass`、回归锁 **7 passed**。**但 CLI `process_monitor_report.py` 仍写同名 `process_monitor_<date>.json` 且不含 `history_last_period`** ⇒ 只要 CLI 在主链后跑一次就覆盖产物、让复用永久回退 | 🟡 **未修完**（已补，见 §3.1） |
| **A2** | ✅ 已修（新建计划任务） | `built_at` 10-20 → 10-25 09:00 | `built_at=2026-10-25T09:00:47.593528+08:00` ✅、`reports/daily/observability_center_2026-10-25.md` 已生成 ✅。任务 `PL5_ObservabilityCenter` 配置正确（Daily 07:05 / S4U / Highest / StartWhenAvailable / 10min 限时），但 `LastRunTime=1999-11-30`、`LastTaskResult=267011`(0x41303) ⇒ **从未运行过**，首次触发在 **10-26 07:05** | 🟡 **建成未验真**（待明日首次触发） |
| **A7** | ✅ 已修 `f6c68a4` | 存量 0→40；新增增量评分行 | `compute_health_score(0,6,62,155)=**40**` ✅；增量评分代码在 `daily_check.py:1476-1485` ✅；测试 **9 passed**。⚠️ 但声称「4 个 P0 ⇒ 0」**不准确**：实测 `(4,0,0,0)=**60**`，测试断言实为 `(4,6,62,155)==0`（**需叠加存量债满扣**） | ✅ 代码成立 / ⚠️ 措辞需纠正 |
| **A3** | 🟡 部分修复 | 过程监控 + OC 状态已接消费 | 过程监控已接 ✅（`daily_check.py:1750`）。**但 `models/observability_center_state.json` 全仓零读取方**——`oc_state.py` 只写、`learning_artifact_observatory.py:74` 只是排除它 ⇒ A3 的「OC 已接消费」**当时不成立** | 🟡 **未兑现**（已补，见 §3.3） |
| **A4** | 🟡 只出登记表 | CSV 324 行：活 163 / 孤立 94 / 仅测试 30 / 疑似动态 1 / 包入口 36 | CSV 确为 324 行、分类计数与声称一致 ✅。**但它就是审计勘误里被判「错」的首版**——同一份审计文末明确写「漏解析相对导入，修正后应为 活 247 / 孤立 41」，`disposal-plan-2026-10-25.md` 已按 41 编写 ⇒ **登记表与处置计划自相矛盾**；且生成脚本未落盘（全仓搜不到）⇒ **不可复现** | 🔴 **错表 + 不可复现**（已重做，见 §3.2） |
| **A8** | 🟡 只出登记表 | 278：被引用 81 / 探针 43 / 零引用 154 | 278 行、81/43/154 与声称一致 ✅。抽样 5 个「零引用」脚本，`.py` 层面确实零引用（多出的命中来自 `.md` 报告提及，非代码引用） | ✅ 成立 / ⚠️ 同样不可复现（无生成脚本） |
| **A5** | ⬜ 未修（需立项） | 22 个生产引用者 | 见 §4 立项表（架构师实测口径） | ⬜ 待拍板 |
| **A6** | ⬜ 未修（需立项） | CUSUM 6 / chi2 8 / SPRT 3 | 见 §4 立项表 | ⬜ 待拍板 |
| **A9** | ⬜ 未修 | 需改 workflow_state 结构 | 见 §4 立项表 | ⬜ 待拍板 |
| **A10** | ⬜ 未修 | 工程改造，非热修 | 见 §4 立项表 | ⬜ 待拍板 |

**一句话**：10 项里 **3 项完全成立**（A7 代码/A8 内容/A2 配置）、**3 项未修完或未兑现**（A1/A3/A4）、**1 项建成待验**（A2 首次触发）、**4 项仍待拍板**（A5/A6/A9/A10）。

---

## 二、复核中发现的新事实（声称里没有的）

### 2.1 A1 的毒化**已经真实发生过**，不是理论风险

扫描 `results/process_monitor_*.json` 共 **7 个**：

| 结果 | 数量 | 说明 |
|---|---|---|
| 含 `history_last_period` | 5 | 主链产物（`writer=pipeline`） |
| **缺 `history_last_period`** | **2** | `process_monitor_20260921.json` / `process_monitor_20260922.json`，`writer=None` |

⇒ CLI 覆盖主链产物的历史证据存在。若 `daily_check` 当时读到这两个文件，会直接判「产物缺 history_last_period」并静默回退重算——**A1 想省的时间白省，且无人知道**。

### 2.2 A7 的「4 个 P0 ⇒ 0」是省略了前提的表述

| 输入 | 实测分 | 说明 |
|---|---|---|
| `(P0=0, P1=6, P2=62, P3=155)` | **40** | 当前存量（封顶 60 生效） |
| `(P0=1, …同上存量…)` | **30** | 1 个 P0 扣 10 |
| `(P0=4, …同上存量…)` | **0** | ✅ 测试断言的场景 |
| `(P0=4, 无其他债)` | **60** | ⚠️ 单独 4 个 P0 只到 60，**不是 0** |

正确表述应为「**4 个 P0 叠加存量债满扣 ⇒ 0**」，而非「4 个 P0 ⇒ 0」。

### 2.3 10-24 报告仍是 0/100，不是回归

`reports/daily/daily_check_2026-10-24.md:36` = `🔴 0/100`，无「增量评分」行——因该报告生成于 **10-24 23:10**，早于 `f6c68a4`（**10-25 09:04**）。修复后的首个真实报告要等**今晚 P3**。
⇒ A7 的 40 分目前只在**公式 + 单测**层面验证，**尚无真实报告佐证**。

### 2.4 A3 剩余待接线清单（实测）

| 范围 | 总数 | 停更 >30 天 |
|---|---|---|
| `results/*.json` | 58 | **50** |
| `models/*_state.json` | 20 | **8**（7 个 `pl5_*` 对应已归档的 6 个模块 + `structural_dynamics`） |

### 2.5 昨日遗留项：O-104 **实战验真 PASS**

昨晚（10-24 23:20:57）那轮 `signal_gate_sweep` **`status=completed`、无 error**，且落了 `logs/signal_gate_ledger.jsonl`（10-25 06:29）+ `models/signal_gate_state.json`。
日志里 `05:46:32 FAILED` 属**修复前旧轮**（连败 6 次的最后一轮），非本轮。
⇒ `f6c68a4` 之前的 `1334b4d`（O-104）**已在真实周期中验证有效**。

---

## 三、本轮修复（可验证部分）

### 3.1 A1 补完：CLI 产物改名解耦

**文件**：`scripts/process_monitor_report.py`

| 改动 | 位置 | 内容 |
|---|---|---|
| 新增常量 | 约 `:44` | `OUTPUT_STEM = "process_monitor_report_%s"` |
| 产物改名 | `main()` | `process_monitor_<date>.{md,json}` → **`process_monitor_report_<date>.{md,json}`** |
| 说明 | 模块 docstring + `main()` docstring | 引用审计 A1，写明「同名双写会覆盖主链产物并丢掉 `history_last_period`，导致 daily_check 复用自毁」 |
| diff 规模 | — | `+40 / -5` |

**验收（主理人独立实测，非采信工程师自述）**：

| 检查 | 修复前 | 跑一次 CLI 后 | 结论 |
|---|---|---|---|
| `results/process_monitor_20261024.json` md5 | `480b3cf81bce70b1c74c5f050cd91b9b` | `480b3cf81bce70b1c74c5f050cd91b9b` | **未变** ✅ |
| 同上 mtime | `2026-10-24 23:22:47.788` | `2026-10-24 23:22:47.788` | **未变** ✅ |
| 新产物 | — | `results/process_monitor_report_20261025.{md,json}` | 新前缀 ✅ |
| CLI 自身结论 | — | `process_status = normal` | — |

⇒ 主链产物**物理上不再可能被 CLI 覆盖**，`history_last_period` 不会被抹掉，A1 的复用链路自毁风险解除。

#### ⚠️ 但改名只是把「覆盖」换成了「被 glob 误选」——第二轮修复

改名后我复查了消费侧，发现一个新漏洞（**已实证**）：

```python
# scripts/daily_check.py:1710
files = sorted(PROCESS_MONITOR_RESULTS_DIR.glob("process_monitor_*.json"))
payload = json.loads(files[-1].read_text(encoding="utf-8"))   # ← 取字典序最后一个
```

`glob("process_monitor_*.json")` 的通配符**会匹配新前缀** `process_monitor_report_20261025.json`；而 `sorted()` 是字典序，`"process_monitor_report_..."` > `"process_monitor_20261024"`（`'r' > '2'`）⇒ `files[-1]` **恒选中 CLI 报告**。实测：

```
glob 命中: [..., process_monitor_20261024.json, process_monitor_report_20261025.json]
sorted[-1] = results\process_monitor_report_20261025.json
该文件 history_last_period = None   writer = None
```

**后果**：只要 CLI 跑过一次（任意一天），`_reuse_process_monitor` 就**永久**返回 `None, "产物缺 history_last_period"` ⇒ 每轮回退重算 ~8s，**A1 收益归零且静默无告警**。

**修法**：排除 CLI 报告前缀，并补回归锁（含「目录里只有 report 文件时必须回退重算」）。

**全仓扫描结果——共 2 处代码消费者（其余均为注释/docstring 提及，无第三处）**：

| # | 位置 | 现状 | 处置 |
|---|---|---|---|
| 1 | `scripts/daily_check.py:1718` | ✅ `re.fullmatch(r"process_monitor_\d{8}", p.stem)` 白名单，回归 **9 passed** | 完成 |
| 2 | `src/core/self_learn_guidance/process_governance.py:144-147` | ✅ `if not p.stem.startswith("process_monitor_report_")` **前缀排除**（**非**白名单，原因见下），既有测试 **26 passed** | 完成 |

#### 🔻 方案演进：主理人的白名单方案被实测否决（记录在案）

我最初给出的统一修法是白名单 `re.fullmatch(r"process_monitor_\d{8}", p.stem)`。**直接套用到第 2 处会让 2 条既有守卫锁变红**：

```
2 failed, 24 passed
FAILED test_dirty_filename_treated_stale_without_raise
   assert 'STALE_EVIDENCE' in '未读到 process_monitor 报告(fail-open: 无过程证据即不冻结)'
FAILED test_shadow_never_blocks_regardless_of_freshness[None]
   assert d.in_drift_window is False is True
```

**原因**：`tests/test_process_governance.py:296-302` 是 M0-A 的既有语义——**「脏文件名（无 8 位日期）仍要被读出来，再按过期保守处理，不抛异常」**。白名单会让脏名文件**直接不可见**，`reason` 从 `STALE_EVIDENCE` 变成「无过程证据」，这是**行为变化**，超出"只修误选"的范围。

**正确修法（最小等价改动）**：只排 `process_monitor_report_` 前缀 —— CLI 报告被排除（bug 修掉），脏名文件仍被读取并按过期处理（既有语义保住）。`daily_check.py` 侧无此类锁，白名单无害，保持原样。

#### 严重性升级：旧代码是**结论级污染**，不只是新鲜度误判

工程师用 `git show HEAD:` 旧版做反证，实测：

| 版本 | 场景 | `process_status` | 选中的文件 |
|---|---|---|---|
| **HEAD（修复前）** | 主链 `watch` + CLI `normal` 并存 | **`normal`** ← CLI 报告把 `watch` **盖掉了** | `process_monitor_report_20261025.json` |
| 修复后 | 同上 | **`watch`** ✅ | `process_monitor_20261024.json` |
| **HEAD（修复前）** | 只有 CLI report | `normal`（直接拿人工报告当证据） | `process_monitor_report_*.json` |
| 修复后 | 同上 | `None` ✅ | `''` |

⇒ 旧代码不只是"选错文件"，而是**把真实漂移结论 `watch` 替换成 `normal`**，让治理链以为"无漂移"。定级应从「新鲜度误判」升为「**结论级污染**」。

**第二处构造性验证（主理人独立实测，tempfile，未碰生产 `results/`，针对最终实现）**：

| 场景 | 期望 | 实测 |
|---|---|---|
| 混合（主链 `_20261024` + CLI `_report_20261025`） | 选主链 | ✅ `process_monitor_20261024.json`，`history_last_period=2026283` |
| 只有 CLI report | `(None, "")` | ✅ `data=None path=''` |
| 只有主链 | 正常读取 | ✅ `process_monitor_20261023.json`，`period=2026282` |

**合并回归**：`pytest tests/ -k "process_monitor or process_governance or health_score or observability_center"` → **132 passed / 2252 deselected / 27.4s**；两处定向 **35 passed**。

> **第 2 处是我第一轮漏掉、由工程师主动指出的**：它是 `src/` 里的**生产模块**，被 `self_learning` 消费——CLI 报告会被当成「最新过程监控」**静默污染自进化治理证据**，比 `daily_check` 那条更该修。
>
> **教训一**：修「两个东西撞名」时，只改其中一方的名字往往不够——**所有按通配符/排序取文件的消费侧都要同步收紧**。否则等于把冲突从"显式覆盖"转移成"隐式误选"，后者的失败更安静。
> 进一步：**改名前应先 grep 全仓通配符消费侧**（`grep -rn "<前缀>_\*"`），而不是改完再查。
>
> **教训二（关于我自己）**：我给的是"看起来更严谨"的白名单，但它**扩大了行为变化面**，撞上 M0-A 的既有语义。**收紧条件前必须先把"谁依赖宽松条件"找出来**——否则修一个 bug 会造两个。这条已由既有测试挡住，说明回归锁的价值就在这里。

### 3.2 A4 重做：可复现的登记表生成器

**新增**：`scripts/module_registry.py`（只读 ast 扫描，解析相对导入 `level>=1`）
**覆盖**：`deliverables/engineering-assurance/module-registry-2026-10-25.csv`

**验收**：幂等（连跑两次输出一致）；**阳性对照** `src/agents/orchestrator.py`、`src/core/training/__init__.py` 的相对导入目标必须被判为「活模块」；分类计数与勘误目标（活 247 / 孤立 41 / 包入口 36）对照，差异如实报告不凑数。

**主理人独立复算（第二意见，不复用工程师代码）**：自写一次性 ast 脚本（解析 `level>=1` 相对导入），扫 `src/` 得：

| 口径 | 模块总数 | 活 | 孤立 | 包入口 | 仅测试 | 疑似动态 |
|---|---:|---:|---:|---:|---:|---:|
| 现 CSV（**首版/错**） | 324 | 163 | 94 | 36 | 30 | 1 |
| 审计勘误（称正确） | 324 | 247 | 41 | 36 | — | — |
| 主理人独立复算 | 319 | 246 | 35 | 37 | 0 | 1 |
| **新脚本实跑（最终）** | **318** | **247** | **35** | **36** | 15 | 2 |

**最终口径自洽解释（关键）**：新脚本扫 878 个 `.py`、登记 **318** 个 `src/` 模块；审计勘误的 **324** 是**归档前**快照。`318 + 6 已归档的 pl5_*`（commit `0b7cead` 09:22，批次 A）= **324**，且归档的 6 个**全部原属「孤立」** ⇒ 孤立 `41 − 6 = 35`，活模块 `247` 与勘误**一字不差**。
⇒ 新表正确，且**能解释**与勘误的差值，不是凑数。

**阳性对照（脚本内置 `--positive-control`，主理人实跑）**：
`src/agents/orchestrator.py` → 7 个相对导入目标全部 `class=活模块`；`src/core/training/__init__.py` → 3 个全部 `活模块`；输出 `阳性对照: PASS 相对导入未漏计`。

### 3.3 A3 接线：OC 状态补消费侧（只读、恒不阻塞）

**文件**：`scripts/daily_check.py`（`+85 / -0`）

| 项 | 内容 |
|---|---|
| 新增常量 | `OC_STATE_JSON`（`models/observability_center_state.json`）、`OC_STATE_MAX_AGE_H = 26.0` |
| 新增函数 | `check_observability_center_freshness(state_path=None, max_age_hours=26.0)` @ `:1803` |
| 挂载点 | `run_all_checks()` `:1916` `results.append(check_observability_center_freshness())` |
| 不做什么 | 不改 `compute_health_score()` 公式与 P0-P3 口径；warn 不产生 `Finding`（不进扣分）；不写任何生产文件 |

**独立复核（主理人亲自跑，四分支）**：

| 场景 | 状态 | 摘要 |
|---|---|---|
| 生产真实路径 | `pass` | `built_at=2026-10-25 09:00:47（距 0.6h）, sources_missing_count=0` |
| 过期 40h（tempfile） | `warn` | `已过期 40.0h（阈值 26h）… 请检查 PL5_ObservabilityCenter` |
| 文件缺失（tempfile） | `skip` | 静默跳过，不产生 finding |
| `built_at` 不可解析 | `warn` | 写明原文 `'not-a-date'` 与异常类型 |

---

## 四、A5/A6/A9/A10 立项登记表

> 完整方案见 `refactor-register-2026-10-25.md`（684 行）。**本轮零代码改动、零删除。**
> 架构师实测**推翻了审计的多数数字**——这些数字此前从未被复核过。

| ID | 审计声称 | **实测** | 一致 | 推荐方案 |
|---|---|---|:--:|---|
| **A5** | 扇入 36（生产 27）；7 个 `pl5_*` | **30 个真实 import 文件**（src 14 / scripts 7 / tests 9）、**生产 21**；现存 `pl5_*` **仅 1 个**（10-25 已归档 4 个） | ❌ | 只建 `gate_api.py` 薄转发层（2 新文件、0 改既有），**不拆实现** |
| **A6** | CUSUM 6 / chi2 8 / SPRT 3 | CUSUM **真 def 仅 2 个且算法不同**；chi2 真正同函数 **5 处**；SPRT **仅 1 个实现**；**审计漏报 BH/FDR 31 处、置换 15 处** | ❌ 严重 | 先登记表，再只合并 χ²(9) sf 5 处 + `bh_qvalues` 4 处（纯函数、可逐位验） |
| **A9** | 只有 status；邮件靠 grep 反推 | 顶层 9 key、每任务 **9 字段**含 `result`；邮件真伪**已在** `send_report.result.send_result.email_sent=true` | ❌ | **additive** 加可选 `artifacts`/`verdict`，先接 3 个样板；顺手把内嵌整份 HTML 摘要化（状态文件 871KB→<300KB） |
| **A10** | 180 文件注入；venv_tf 6200 文件 | **413 文件 / 567 次**（生产相关 222，低估 2.3×）；`venv_tf` 存在但 **0 处调用**（是有意沙箱） | ❌ | 立即做：修 venv 路径 + `start.bat` 解释器硬校验；`src` 包化只登记为 P2 |

### 4.1 架构师挖出的「正在发生」的缺陷（审计未定位到）

| 事实 | 实测 | 影响 |
|---|---|---|
| `venv/Scripts/activate.bat:11` | `set "VIRTUAL_ENV=E:\PL5\venv"` —— 仓库已迁 `F:` | 激活后 `VIRTUAL_ENV` 指向不存在路径；读该变量的工具会误判 |
| `venv/pyvenv.cfg` | `command = ... -m venv E:\PL5\venv` | 历史痕迹，仅记录不影响运行 |
| 6 个计划任务 | **全部用绝对路径** `F:\PL5\venv\Scripts\python.exe` | ✅ 生产安全 |
| `start.bat` | 4 处裸 `python` | ⚠️ 可能用错解释器（架构师建议加硬校验，属决策点） |

### 4.2 最重要的既有防线（任何 A5 方案必须保留）

`tests/unit/test_o104_signal_gate_none_fmt_lock.py` 与 `tests/unit/test_signal_gate_max_stat.py:89` 已锁住 `DEFAULT_GATE_MODE == "max"`（实测 `src/core/adaptive/signal_gate.py:228` 仍为 `GATE_MODE_MAX`）。

### 4.2b A9 补充实测（按更正后前提重做，架构师二轮）

| 发现 | 实测 | 为什么重要 |
|---|---|---|
| **4 个任务 4 种写法** | `process_monitor` → `{output: "<path>", status, period?}`；`send_report` → `{send_result: {...email_sent...}}` 内嵌整份 HTML；`signal_gate_sweep` → `{output: ...}`；**`reconcile_archive` → `result=null`（completed 但零产出证据）** | `result` 无契约的直接物证；`reconcile_archive` 正是「跑没跑 ≠ 产出可用」的真实样本 |
| **🔴 期号口径陷阱（新增）** | `process_monitor.result.output` 里的期号用**数据期号**（2026283 → `20261024.json`），**不是** `cycle_date`（2026-10-25） | 若契约按 `cycle_date` 推导文件名，**首跑即误报「产出缺失」**——假告警比无告警更糟 |
| **消费方** | 6 个代码消费方；前端模板 `grep` **0 命中**（加字段不破渲染 ✅） | 但 `skill-draft-pl5-daily-recheck.md` **三处硬写「只读 status=completed（典型 20/20）」** | 
| **⚠️ SOP 阻断风险** | 若把 `artifacts` 做成**阻断式校验**，会**破坏 06:30 人工复检**依赖的「20/20 completed」判据 | ⇒ 必须 **additive + 非阻断**（与 O-97 的 `PL5_AUDIT_INCONCLUSIVE_NONBLOCK` 同款思路） |

### 4.2c `results/` 当前并存两个写者（设计如此，但需在文档中声明）

| 文件 | 写者 | 含 `history_last_period` | 用途 |
|---|---|:--:|---|
| `process_monitor_20261024.json` | 主链 `task_process_monitor` | ✅ | **唯一真源**，供 `daily_check` 复用 |
| `process_monitor_report_20261025.json` | CLI `process_monitor_report.py` | ❌（`writer=None`） | 人工判读，**禁止**被复用逻辑选中 |

⇒ 这正是 4.1 漏洞的来源；收紧 glob 后两者可安全并存。

### 4.3 实施顺序（架构师建议）

| 批次 | 内容 | 风险 | 理由 |
|---|---|---|---|
| **第 0 批（半天）** | A10-A 修 venv 路径 + start.bat 校验；A5-B 建 facade | 零 | A10-A **必须最先**：否则后续人工验证可能用错解释器得出假绿 |
| 第 1 批（2–3 天） | A9-B additive + 3 样板；A6-C 登记表 | 低 | — |
| 第 2 批（2–3 天） | A6-B 合并 χ²(9) sf 5 处 + `bh_qvalues` 4 处 | 低–中 | 纯函数可逐位验证 |
| 第 3 批（待批） | A5-A 拆三包；A10-B 包化 | 高 | — |

**硬约束**：`A6-B` 不能与 `A5-A` 同批——`src/core/detection/framework.py` 同时是 A6 的实现者（`_chi2_p:151` / `bh_qvalues:137`）和 A5 facade 白名单成员。

---

## 五、结论与待拍板

（待成员回报后回填）
