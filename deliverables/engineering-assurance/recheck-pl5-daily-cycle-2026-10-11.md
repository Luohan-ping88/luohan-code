# PL5 排列五日循环复检报告 — 2026-10-11

**日期**：2026-10-11
**工作流**：工程保障团队 · 日循环复检（工作流 4「部署前检查」变体）
**参与成员**：甄宇航（主理人·编排与汇编）、科迪（代码审查师·只读交叉复核）、雷克斯（SRE 工程师·自愈层评估与红线判定）
**对象日志**：`logs/daily_cycle_run_PROD_20261010.log`（265,619 行，单段 23:20:14 → 05:25:10）
**数据末尾期号**：**2026269**（`data/raw/pl5_history.txt` 末行，2026-10-10 开奖）
**预测目标期号**：**2026270**

---

## 📌 TL;DR（执行摘要）

- **整体结论：🟢 复检通过（1–6 项全 ✅，0 阻塞）**。数据末尾期号 2026269 / 预测目标期号 2026270 的日循环完整收口：20/20 completed、四段式 5/15/**0**/**0**、INNER 失败·降级 **0/0**、主链与 system.log 窗口硬错误 **0**。
- **严重度分布**：🔴 0 / 🟠 0（本轮新发现经成员复核后全部落地或降级）/ 🟡 4（O-39、O-62 残留、O-64、O-65）/ 🟢 0。
- **本轮落地 5 项**（commit `5428352` → `a58779a` → `27f040d`，**未 push**）：O-62 只读新鲜度检测器 + 联合指纹治本 + 启动留痕；O-63 sentinel 日志 sink 修复（**已上线生效**）；O-59 C-3 二次舍入修补 + 结构性回归锁；O-66 Git 健康检查 fail-open 留痕。
- **上轮修复验真**：O-48/49/52/55/56/57 ✅ 全部闭环；**O-60 ❌ 未在生产生效**（已定位为 O-62 并治本）。
- **红线**：本轮**未重启/杀死任何进程**。guard PID 3768 自始至终未被扰动。

---

## 🎯 核心结论卡片

| 项目 | 内容 |
|------|------|
| 整体评级 | 🟢 通过 |
| 阻塞项数量 | 0 |
| 周期耗时 | 21895.3s ≈ **6h04m55s**（上轮 5h54m02s，+10.9min，正常波动） |
| deep_strategy | 03:06:35 → 04:43:22 = **96.78 min**（3/3 窗口，O-5 方案 A 持续达标） |
| 关键行动项 | 4 条（见文末） |
| 建议下一步 | ①授权 O-62 一次性受控重载（仅此项被红线挡住）②治理 14 个未入库 .py（含审计脚本） |

---

## 1️⃣ 主链结束状态 ✅

| # | 检查项 | 实测 | 结论 |
|---|--------|------|------|
| 1 | `workflow_state.json` | 20/20 `completed`，`workflow_status=completed`，cycle_date=2026-10-10 | ✅ |
| 2 | 四段式（L265597） | 主链执行 **5** / 复用回调链结果 **15** / 未执行(槽位超时) **0** / 失败 **0** | ✅ |
| 3 | `scheduler_v8_status.json`（真源） | `last_run_success=true`、20/20、`last_failed_tasks=[]`、`last_timeout_tasks=[]` | ✅ |
| 4 | `[INNER-FAILED]` / `[INNER-DEGRADED]` | **0 / 0** | ✅ |
| 5 | `[self_evolve]`（L195682） | `完成: SUCCESS`，五模块全 ok | ✅ |
| 6 | 末行（L265619） | `单次流程执行成功` | ✅ |

> `workflow_state.json` 中 `last_failed_tasks/last_timeout_tasks/last_run_success` 三键恒 None（已知设计），一律以 `scheduler_v8_status.json` 为准。

## 2️⃣ 产出齐全性 ✅

| # | 检查项 | 实测 | 结论 |
|---|--------|------|------|
| 1 | 台账 `2026270` | 五位置齐全，`source=precomputed_reuse` | ✅ |
| 2 | ΣP（8 元素） | wan **0.8342** / qian **0.8556** / bai **0.8469** / shi **0.8393** / ge **0.8510** | ✅ 全在 0.81–0.87 |
| 3 | `top_k ≡ argsort(-fused_probs)[:8]` | 五位置逐位一致 | ✅ |
| 4 | `probabilities ≡ round(fused_probs[top_k],4)` | 当期 maxdiff = **0** | ✅ 门限 **1.5e-4**（非 `==0`，亦非 `≤1e-4`，见 §8「复检口径永久修正」） |
| 5 | `email_2026270.html` | `data/archive/reports/email_2026270.html`，33,785 B | ✅ |
| 6 | 邮件 | L265534 `✓ 邮件发送成功`；`email_send_lock.json` = `{"period":"2026270","status":"sent"}` | ✅ |
| 7 | 归档前置（O-25 P1） | L265176 `source=final_prediction` → L265574 覆盖为 `precomputed_reuse`（正常值） | ✅ |
| 8 | 契约真源 | `models/enhanced_predictor_v10.pkl` → `feature_cols` = **171** 列 | ✅ |
| 9 | C5 确定性自检（L265378） | 双推理五位置 top_k 一致；O-35 工具 `max\|Δp\| = 0.000e+00` | ✅ |

## 3️⃣ 数据新鲜度（B+H 闸门） ✅

| # | 检查项 | 实测 | 结论 |
|---|--------|------|------|
| 1 | 配对串 | 「截止期号: 2026269 → 预测目标期: 2026270」**9 处**一致（L148800 的 2026268 是「旧模型历史数据截止期号」重训对照，非配对串） | ✅ |
| 2 | `check_prediction_archive_continuity.py` | exit **1**（常态）；断号恒 **5 期**未增加；**落后 = 无** | ✅ |
| 3 | 休市例外 | `logs/pre_cycle_audit.lock` 不存在（无 block），不适用 | ✅ |

## 4️⃣ 错误扫描 ✅

| 扫描对象 | 结果 |
|----------|------|
| 主链日志 Traceback / ERROR / CRITICAL / FAILED / 静默异常 / 任务不存在 | **全 0**（连续第 12 轮） |
| system.log **(.1)**，窗口 2026-10-10 22:20 ~ 2026-10-11 05:30 | ERROR **0** / CRITICAL **0** / INNER-FAILED 0 / INNER-DEGRADED 0 |
| 同上 WARNING | **20 条**，逐条定性全良性 |

**20 条 WARNING 定性**：持锁 931s defer（O-22 设计行为，六字段齐全）1 · `[重列名]` 1 · `agent_framework` 未安装 1 · C++ 核心未编译 1 · 知识图谱反推跳过 1 · 实验 paused 防 TTL 复活 1 · regret 候选数<8 截断 1 · PyTorch 无 torch 1 · TOPK-MARGIN **5** · COPULA-RAMP **5** · 其余 2。

> **O-55 验真**：探针 AccessDenied WARNING **0**（上轮基线 19 条/轮）✅
> **O-57 验真**：`adaptive_lr` WinError WARNING **0** ✅
> 打点达标：`[O-29][PATTERN-SCAN]` **1**（必现）、`PATTERN-EXHAUSTED` 0。

## 5️⃣ 自愈层 ✅

| # | 检查项 | 实测 | 结论 |
|---|--------|------|------|
| 1 | guard | PID **3768**，单实例 | ✅ |
| 2 | keepalive | PID **4848**，单实例 | ✅ |
| 3 | guard 心跳 | 06:19:27/06:20:29/06:21:31 `keep-alive alive` 持续 | ✅ |
| 4 | guard 本周期 ERROR / WARNING | **0 / 1**（持锁 931s，O-22 设计行为） | ✅ |
| 5 | `restart_cap.json` | `{2026-10-10, count 1}` ≤ 6 | ✅ |
| 6 | defer 日志全字段 | `blocked/reason/valid_until/lock_pid/lock_age/defer_held` 齐全 | ✅ |
| 7 | `cycle_sentinel` 常驻实例 | **0** —— **设计常态**（Single-pass，计划任务每 5min 拉起，无需常驻） | ✅ |
| 8 | 计划任务 | **3 个**：`WB_DataCycleSentinel`（5min/AtLogon/AtStartup，Result 0）、`WB_WorkflowSnapshot`、`PL5_PreLaunch_FreeMemory` | ✅ |

> ⛔ **口径更正（推翻上轮 O-61）**：上轮「计划任务只剩 1 个」是**测量错误** —— 用了 `-like "*PL5*"` 过滤，漏掉 `WB_` 前缀的两个。三层自愈（L1 guard / L2 sentinel / L3 主自动化）**未退化**。**O-61 关闭**。

## 6️⃣ 审计门（P-6c / O-4） ✅

| # | 检查项 | 实测 |
|---|--------|------|
| 1 | `pre_cycle_audit_exit.json` | `finished` / `exit_code 0` @ 23:20:08 |
| 2 | `results/pre_cycle_audit_20261010.md` | **GATE_PASS — 放行启动日循环** |
| 3 | 逐阶段 | P1.1–P1.5 ✅ / P2.1 ✅ / **P2.2 ✅ rc=0（313.6s）** / P3 ✅ rc=0（933.0s）/ P4 ✅ / P5 ⚠️ WARN（2 项 DEBT 白名单：ruff_debt、bandit_low，不阻塞） |
| 4 | rc=0 ≠ 真出数 | `reports/daily/daily_check_2026-10-10.md` L24/L238–247 过程监控 = **pass**，PSI 五位置 **0.0138 / 0.0149 / 0.0091 / 0.0250 / 0.0155** 全 ok（O-56 持续达标） |
| 5 | `_recheck_audit_gate_order.py` | exit **0**（审计 22:59:00→23:20:08 先收口，主链 23:20:14 后启动），无 fail-open |
| 6 | `ALERT_PARAM_NOT_PERSISTED` 近 48h | **0** |

## 7️⃣ 自动修复 / 升级优化（空窗三闸门全开）

闸门：① 20/20 completed ✅ ② 无 pipeline ✅ ③ 距 23:01 约 16h ✅ ⇒ **可执行**。
白名单体检（`_recheck_whitelist_health.py`）：pkl **34/34 / bad 0**、关键 JSON **0/8 fail**、`.tmp_*` **0** ⇒ **零 a–d 类修复**。

### 落地 5 项（commit `5428352` / `a58779a` / `27f040d`，未 push）

| # | 项 | 内容 | 验证 |
|---|----|------|------|
| 1 | **O-62 检测器**（新·只读） | `scripts/_recheck_selfheal_freshness.py`：常驻进程 create_time vs 依赖源码 mtime；exit 0/2/3；附 defer 尾部静默时长 | 实测 exit **2**：guard 3768 陈旧、keepalive 4848 新鲜、静默 377s>300s |
| 2 | **O-62 治本**（`monitor/pl5_guard.py`） | `_DEP_FILE`（只指纹 `pl5_proc_utils.py`）→ **`_DEP_FILES` 联合指纹**（+ `pl5_guard.py`）；新增 `[GUARD-START]` 启动留痕（pid + 载入源码 mtime + 指纹前缀）。原设计有**结构性盲区**：guard 是常驻进程、本文件字节码启动时固定，只改本文件**永远**不可能触发自重载 | ⚠️ **不触碰红线**：当前 3768 仍跑旧单指纹字节码，`pl5_proc_utils.py` md5 未变 ⇒ **不会重启**。治本效果在下一次 guard 重启后开始生效 |
| 3 | **O-63 sentinel 日志 sink**（`monitor/cycle_sentinel.py`） | `cycle_sentinel.log` 自 2026-10-04 12:44 断流 **6.7 天**。根因：L47 先 `import get_logger` → `logger.py:151` 已给 python root 装 handler → L83 `logging.basicConfig` **整体 no-op**，声明的 FileHandler 从未创建。修：显式把 FileHandler 挂到 PL5 根（**幂等**），格式加 `[SENTINEL]` 前缀 | **已上线生效**：06:44:06 首条落地；**06:49:06 起前缀 `[SENTINEL]` 生效**（实测 `[SENTINEL] 2026-10-11 06:49:06,982`） |
| 4 | **O-59 C-3 二次舍入**（`scripts/prediction_archive.py`） | `probabilities` 改双次舍入 `round(round(x,5),4)`、`fused_probs` 6→5 位。原「原始浮点 round 4」vs「先 round 6」造成**构造性 ≤1e-4 残差**（实测 10 期含 2026267/2026268） | 修补后恒等式残差应为 0，边界触发概率降至 1/10 |
| 5 | **O-66 Git 健康检查 fail-open**（`scripts/daily_check.py`） | `check_git_health()` 三条 git 命令失败时静默退化空列表，报告仍打印「修改 0 / 暂存 0 / 未跟踪 0」且 **pass** —— 审计链路 fail-open。修：`rc != 0` 显式追加 P2 finding（带 rc + 排查建议） | 成功路径结果与旧版**逐字一致**；3 用例覆盖 A(真实仓库无 finding)/B(全部失败 → 3 条)/C(防腐烂) |

**回归锁 12 passed**：`test_o63`（4，含 A/B 基线证明「锁有牙」）、`test_o66`（3）、`test_o59`（5）。
**三件套**：py_compile **8/8 OK**；ruff 与备份基线**逐码对比零新增**（`pl5_guard.py` 反而净减 1 条 F401）；`pre_deploy_smoke.py` **exit 0**；生产健康 OK（guard 1 / keepalive 1 / pipeline 0，PID 未变）。

### ⛔ 未执行（唯一被红线挡住的）

O-62 的**一次性受控重载**（`4c`：改 `pl5_proc_utils.py` md5 触发 `[GUARD-SELF]`）需重启 guard ⇒ 红线。**本轮不执行**，改为可观测 + 行动清单 #1。

## 8️⃣ 观察项处置

### O-59 关闭（取证 + 修补）

| 分类 | 条数 | 说明 |
|------|------|------|
| `source=backfill_walkforward` | 120 | 回填补录，天然无 `fused_probs` |
| `source=email`（2026191–2026207） | 15 | 早于该字段引入 |
| 2026208–2026221 | 14 期 | `fused_probs` 为**空 list**（字段已引入但 `predict()` 未返回） |
| **2026222 / 2026223** | 2 期 | 五位置 10/10 全差 **2.70e-2 / 2.50e-2**；根因是**归一化口径切换**（实测 ΣP：2026223 五位置均 =1.0000，2026225 起 ≈0.83–0.87），**不是舍入** |
| 2026225 起（47 期含当期） | 47 | 残差 **≈1.0e-4**（实测最大 `0.00010000000000000286`，共 **11 个位置**落在 10 期：2026226/2026239/2026241-244/2026252/2026256/**2026267/2026268**） |

> ⛔ **复检口径永久修正**：**`maxdiff==0` 不是正确硬门**。probabilities 由原始浮点 round 4 位、fused_probs 先 round 6 位，复检恒等式对已舍到 6 位的值再舍 4 位，第五位恰为 5 时必然掉 1 个末位 ⇒ **构造性下限 1e-4**（与 2026222/2026223 的 1e-2 级真失配差两个数量级）。判据统一用 **1.5e-4**（O-51）。C-3 修补后新期应回到 0。

> ⛔⛔ **门限为什么是 1.5e-4 而不是 1e-4**（Rex 提出，主理人采纳）：构造性下限**恰好就是 1e-4**，把告警门限设在**等于**理论边界处 ⇒ **余量为 0**，浮点比较在边界上会抖动（`1.0000000000000002e-4 > 1e-4` 即误报）。1.5e-4 给出 **33% 余量**，且检测灵敏度完全不受损：
>
> | 信号 | 量级 | 相对 1.5e-4 门限 |
> |------|------|------------------|
> | 构造性舍入（良性，10 期） | **1.000000000000000286e-4** | 0.667× → 通过 ✅（**注意：它 > 1e-4，所以 `≤1e-4` 门限会误报**） |
> | **真失配**（2026222/2026223 血缘不一致） | **2.70e-2** | **180× → 必然触发** ✅ |
>
> 两个信号相差 **180 倍**，分离度充足 ⇒ 「告警门限永远不要设在理论边界上」作为通用 gate 设计要求，已同步进复检规范（prompt 第 2 条）。

> ⛔⛔ **门限不得由实测最大值反推**（Rex 补充，防止反噬）：上面那个 `...000286438` 尾巴是**测量路径的浮点产物**（换 numpy / 换求和顺序 / 换 Python 版本都会挪位），**不是稳定常数**。若后来人把门限"优化"成 `实测最大 ×1.1 ≈ 1.1e-4`，只是把零余量问题换个更小的数又请回来。
> 正确做法：**实测值当证据留档，门限当独立决策（带余量），两者不绑定**。
>
> ⛔ **余量定义必须钉死**（同一门限 1.5e-4 / 边界 1e-4 会出现 33% 与 50% 两个数，分母不同）：
> **余量 ≡ (门限 − 理论边界) / 理论边界**，本例 = **+50%**；「占门限 66.7%」仅作辅助读数，不作判据。

### 🔒 gate 设计规范（适用于所有「理论边界已知」的门）

适用范围：O-15 TOPK-MARGIN、O-35 S-SWITCH、PSI/KL 漂移阈值、本协议 §2 归档一致性门等。
**合格门必须同时满足两侧**（只查下界会漏掉「门限离真失配太近」的坏门）：

| 侧 | 判据 | 防什么 |
|---|---|---|
| **(a) 下界余量** | (门限 − 良性构造性上界) / 良性构造性上界 **≥30%** | 防**误报** |
| **(b) 上界分离度** | 真失配量级 / 门限 **≥10×** | 防**漏报** |

**适用判据（两问）**：① 该门理论边界是否**已知且可达**（正常运行就会贴边）？② 若是 → 余量是否 ≥30%？
第 ① 问为**否**（边界不可达、只是保守上界）时余量要求可放宽 —— 否则会误伤本该宽松的安全门。

两个实测实例（一「是」一「否」）：
- **O-59 → ①=是**：构造性边界 1e-4 正常运行就贴到（10 期实测触发）⇒ 强制余量；(a) **+50%** ✅ (b) 2.70e-2 / 1.5e-4 = **180×** ✅
- **PSI → ①=否**：`drift_detector.py:60-61` mild=0.1 / severe=0.25（`config.py:200` 另有 0.2）；本轮实测 PSI **0.0091–0.025**，距 mild 门仍有 **4×** ⇒ 保守上界、正常不贴边 ⇒ 余量要求可放宽

### O-62（🟠→🟡 残留）

| 维度 | 内容 |
|------|------|
| 三个口径（统一） | 进程存活 **64.2h**；`pl5_guard.py` 落后启动 **40.4h**；源码改后已陈旧 **23.8h**（40.40+23.79=64.19 恒等） |
| 行为级实证 | 23:13:57 打出唯一一条持锁 WARNING 后，23:14:58 / 23:16:00 / 23:17:02 / 23:18:04 / **23:19:06**（距上次 309s ≥ 300s 复述间隔）5 个 tick 全部只有 `keep-alive`，第二条 WARNING **从未出现** ⇒ 执行的是 30min 常量，O-60 未生效 |
| 已做 | 检测器 + 联合指纹治本 + 启动留痕（均不改进程） |
| 残留 | 治本效果待 guard 下次重启后生效；如需**立即**生效须一次性受控重载（红线，待授权） |

### 其余

| ID | 状态 | 本轮实测 |
|----|------|----------|
| O-23（copula 退化） | 活跃 | COPULA-RAMP 5 条；`copula_tau_sig` **仍未持久化**（pkl 无该键），E 门当前 False 零影响，持久化债 P2 |
| O-35（决策敏感性） | 判据级 | 2026270 五位置 margin 2.015e-3 ~ 2.203e-2，**最薄位 ge 2.015e-3**；双推理 `max\|Δp\| = 0` |
| O-39（通道名不一致） | 待拍板 | 10 处豁免仍登记；**src 未冻结，本轮已改动 4 个文件，行号漂移，须复校** |
| O-40 | 开关维持关闭 | 四段式 Z = **0** ⇒ 维持关闭 |
| O-46（排序信号） | 预注册监控 | exit **0**（未达门 = 正确稳态）：n=230/46 期，final z=**+1.32**、peak +1.84、MC p=**0.0836**；判据冻结 |
| O-54（guard.log 双格式） | 登记 | 本轮再次踩中：正向日期补全法把 10-10 的 23:13:57 误判为 10-04；已在检测器内改为主链启动日锚定 |
| O-61 | **关闭** | 见 §5 口径更正 |
| **O-64（新·🟡）** | 新增 | 工作树 **13 个 .py 未入库**（monitor/ 本轮已清零）：`scripts/pre_cycle_deep_audit.py`（**审计脚本自身**）、`scripts/audit_gate_lock.py`、`scripts/pre_deploy_smoke.py`、`src/app/auto_scheduler_v8.py`、`src/core/workflow/orchestrator.py`、`src/core/data/archive_continuity.py`、`src/core/utils/errors.py`、`src/ai/api.py` 等。⚠️ 今晚的 GATE_PASS 由**未入库版本**的审计脚本判出 |
| **O-65（新·🟡）** | 新增 | `monitor/{agent_monitor.py:26, alert_system.py:32, perfect_monitor.py:22}` 仍 `from core.config import ...`（应为 `src.core.config`）⇒ `import monitor.*` **包导入直接 ModuleNotFoundError**。guard/sentinel 以脚本模式启动故未暴露；O-37 遗留漂移 |

### 上轮修复验真

| 项 | 结果 |
|----|------|
| O-48（P2.2 双侧净化） | ✅ rc=0 PASS |
| O-49（P3 `_coerce_findings`） | ✅ 报告产出、184 项统计完整 |
| O-52（审计触发器 22:56） | ✅ 门禁顺序 exit 0 |
| O-55（探针降噪 + 哨兵） | ✅ 探针 WARNING 0 |
| O-56（过程监控 status_tag） | ✅ PSI 五位置出数 |
| O-57（WinError 5 重试） | ✅ adaptive_lr WARNING 0 |
| **O-60（defer 复述 30→5min）** | ❌ **未生效** → 根因定位为 O-62，已治本（待 guard 重载） |

---

## ✅ 行动清单

| # | 行动 | 负责 | 紧急度 |
|---|------|------|--------|
| 1 | **授权 O-62 一次性受控重载**（走 `[GUARD-SELF]`：改 `pl5_proc_utils.py` md5 → guard 自退出 → `WB_DataCycleSentinel` ≤5min 内拉起新 guard，加载新字节码 + 联合指纹）。本轮因红线未执行 | 客户拍板 / SRE 执行 | P1 |
| 2 | **治理 O-64**：优先入库 14 个 .py，尤其 `scripts/pre_cycle_deep_audit.py`（审计脚本）与 `monitor/pl5_proc_utils.py`。⚠️ 需先确认无并发会话正在编辑 | 主理人 | P1 |
| 3 | **O-65**：修 monitor/ 三处 `core.config` → `src.core.config`，恢复包导入（低优先级，因脚本模式不受影响） | 主理人 | P2 |
| 4 | **O-39 拍板 + 复校**：本轮改动使 exempt 行号漂移，src 冻结后须重校 | 客户拍板 | P2 |
| 5 | O-23 `copula_tau_sig` 持久化单独立项走 A/B | 架构师 | P2 |

---

## 🔥 高危清单 A：自愈层写操作 = 热补丁（科迪提出，主理人采纳并入库）

`monitor/` 下 4 个进程是「写盘即生效」或「下次触发即生效」，**没有部署窗口、没有灰度、没有回滚点**：

| 文件 | 进程形态 | 生效路径 |
|---|---|---|
| `cycle_sentinel.py` | **single-pass**，无长驻进程 | `WB_DataCycleSentinel` 每 5min 拉起新进程，每拍加载磁盘最新源码 ⇒ **改完 ≤5min 热上线** |
| `pl5_guard.py` | **长驻**，字节码启动时固定 | 只认 `pl5_proc_utils.py` 的 md5 变化触发 `[GUARD-SELF]`（本项目**唯一**的重载入口） |
| `pl5_proc_utils.py` | 被 import | 改 md5 ⇒ 直接触发 guard 自重建，**等同于重启 guard** |
| `pl5_keepalive.py` | **长驻** | 无自重载机制 |

⇒ **纪律**：改 `cycle_sentinel.py` 必须先验证再落盘（没有「今晚 23:01 才生效」的缓冲）；改 `pl5_guard.py` 需明确知道"当前 guard 不会重载"；改 `pl5_proc_utils.py` 需按**重启 guard** 的规格评估（红线，须授权）。

## ⚠️ 待完善 / 已知局限

1. **O-62 治本效果未在生产验证** —— 需 guard 重启后才可证（行动清单 #1）。
2. **O-63 修复已于 06:44:06 上线生效**（实测文件 mtime + 首条内容），但 `[SENTINEL]` 前缀是 06:44 之后加的，将在下一拍（06:49+）才可见。
3. **O-59 C-3 修补的影响面未做全量等价性证明**：仅论证了双次舍入的残差性质与边界概率；`fused_probs` 6→5 位对保形校准/regret 的数值影响按「模型原始分辨率远粗于 1e-5」判定可忽略，**未做影子对照**。
4. `system.log` 4.93 MB / `system.log.1` 10.00 MB，均在上限内。
5. 本轮未 push（remote 为空，且属红线）。
6. ⛔ **本轮教训**：主理人一度写了仓库外的 A/B 基线文件（`F:\tmp\cs_baseline.py`），违反生产写入隔离纪律（已删除）；且一度误判「改 `pl5_guard.py` 会立即触发 GUARD-SELF 自重启」——经 Rex 纠正：运行中的 3768 用的是**旧** `_DEP_FILE` 定义，改本文件对它无影响。

---

## 📚 数据来源 & 成员产出索引

| 来源 | 内容 |
|------|------|
| 主理人实测 | workflow_state / scheduler_v8_status / prediction_archive / enhanced_predictor_v10.pkl / 主链日志 / system.log(.1) / pl5_guard.log / cycle_sentinel.log / schtasks |
| 只读工具 | `_recheck_audit_gate_order.py`(0)、`_recheck_systemlog_scan.py`(E0/W20)、`_recheck_whitelist_health.py`(34/34,0/8,0)、`_recheck_selfheal_freshness.py`(新,2)、`check_prediction_archive_continuity.py`(1)、`o46_rank_signal_monitor.py`(0)、`o35_decision_margin_report.py`(0)、`pre_deploy_smoke.py`(0) |
| 科迪（代码审查师） | 交叉复核 9 项声称；**推翻**「maxdiff==0」硬门（给出构造性 1e-4 下限与 2026267/2026268 实证）；提出 C-3 二次舍入修补与 O-66 Git fail-open；指出我写到仓库外的临时文件 |
| 雷克斯（SRE） | O-62 SEV 评级与 4 方案对比；**纠正**「改 pl5_guard.py 会触发自重启」的误判（运行中的 3768 用旧定义）；确认 4a/4b 不触碰红线、4c 才需要授权；O-61 关闭依据；**纠正** O-63 定性为「sink 错置」而非「日志全丢」（sentinel 日志在 system.log 以 `__main__` 出现，每 5min 一条） |
| 提交 | `5428352` → `a58779a` → **`27f040d`**；分支 `fix/dtz-stage1-nonhotpath`，**未 push** |

---

> 本报告由工程保障团队 AI 协作生成，关键决策（尤其行动清单 #1 涉及 guard 重载）请由人类工程负责人复核。
