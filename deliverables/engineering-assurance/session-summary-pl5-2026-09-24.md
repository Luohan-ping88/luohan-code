# PL5 工程保障会话总结 — 2026-09-24

> 适用范围：`F:/PL5` 排列五科研平台。本文档记录本会话（2026-09-24）日循环复检结论、遗留技术债决策与实施留痕、以及纪律约束。
> 写作口径：**已发生的事实照实填写；尚未产生结果的项一律标「待填充」，禁止预填。**
> 截至定稿：§3.2 / §4.4 / §5 已回填为**实测定稿**；仍处 ⏳ 的项（O-5 埋点重做、O-9 批次 C/D、O-12 Phase 1、O-13/O-15 观察）状态如实标注，未编造验证结果。

---

## 0. 术语约定（全文统一）

| 术语 | 定义 | 本会话取值 |
|---|---|---|
| **数据末尾期号** | `F:/PL5/data/raw/pl5_history.txt` 末行期号 | **2026256**（2026-09-23 开奖，训练截止期，7730 行） |
| **预测目标期号** | 数据末尾期号 + 1 | **2026257**（本轮产出预测期） |
| 报告命名 | 沿用**数据末尾期号**（与历史 `recheck_*.md` 一致） | `recheck_2026256_20260924.md` |
| 周期日期 | 主链 `cycle_date`，等于数据末尾期号对应开奖日 | 2026-09-23 |

⛔ **禁止**用「预测目标期号」命名复检报告；⛔ 禁止把两者混写导致差值 ≠ 1 的假阳性。

---

## 1. 会话时间线

| 时刻 | 事件 | 产出/证据 |
|---|---|---|
| 2026-09-23 21:58:00 | 预启动审计门开跑 | `logs/pre_cycle_audit_run_20260923.log` 抬头 |
| 2026-09-23 22:20:18 | 审计门放行 GATE_PASS（窗口 22.3min） | `logs/pre_cycle_audit_exit.json` exit_code=0 |
| 2026-09-23 22:20:24 | 主链日循环拉起 | `logs/daily_cycle_run_PROD_20260923.log` 首行 |
| 2026-09-24 05:25:03 | 预测 2026257 落盘 | `data/archive/prediction_archive.json` `predicted_at` |
| 2026-09-24 05:25:12 | 主链收官「单次流程执行成功」（L223295） | 末行时间戳 |
| **2026-09-24 06:20** | **自动化日循环复检执行**（automation `63f247f2-4a2a-4646-b6ff-c9136235e284`） | `F:/PL5/logs/recheck_2026256_20260924.md` |
| 06:20 后 | 复检结论：7 项全 ✅，零自动修复 | 同上报第 0 节 |
| 同日 | **用户拍板**：按建议方案实施遗留技术债（O-5 / O-8 / O-9 / O-12），O-13 保持观察 | 本文 §3 |
| 同日 | **用户追加要求**：技能条目须写进本次会话总结文档，以供调用参考 | 本文 §8 |
| 同日 | 工程保障团队分派：O-5 ADR（architect）/ O-9 全仓扫描（code-reviewer）/ O-12 处置（sre-engineer）/ 文档（tech-writer） | 本文 §3 表格 |

---

## 2. 复检结论摘要

**综合结论：预测目标期号 2026257 期日循环复检通过（7/7 ✅，零自动修复）。**

| # | 核查项 | 判定 | 关键证据 |
|---|--------|------|---------|
| 1 | 主链结束状态 | ✅ | `workflow_state.json` 20/20 completed（cycle_date 2026-09-23）；日志 L223295「单次流程执行成功」@05:25:12；进程表无 pipeline |
| 2 | 产出齐全性 | ✅ | `prediction_archive.json` 键 2026257 五位置各 8 码（ΣP 0.8272–0.8421）+ `email_2026257.html`(59,808B) + lock `status=sent` + L223215「邮件发送成功」 |
| 3 | 数据新鲜度 B+H | ✅ | 末行 2026256；日志 11 处「截止期号: 2026256 / 预测目标期: 2026257」一致，差值 = 1 |
| 4 | 错误扫描 | ✅ | Traceback / ERROR / CRITICAL / FAILED / Exception /「任务不存在」全 0；WARNING 9 条全良性 |
| 5 | 自愈层 | ✅ | guard PID 9616、keepalive PID 11112 存活；`keep-alive alive` 末次 06:21:36；本周期 guard ERROR/WARNING=0；`restart_cap.json`={09-23, count 1} |
| 6 | 审计门与告警消费 | ✅ | `pre_cycle_audit_exit.json`=finished/exit 0 @22:20:18；`results/pre_cycle_audit_20260923.md` L5「GATE_PASS」；ALERT_PARAM_NOT_PERSISTED 近 48h=0 |
| 7 | 自动修复 | ✅（零动作） | 三闸门全开，白名单体检全绿 → 无可修项；会话临时文件 1 个已清理 |

**周期耗时（O-5 硬证据）**：22:20:24 → 05:25:12 = **25488s ≈ 7h04m48s**，再创新高。
趋势：6h37m(09-19) → 6h57m(09-21) → 7h03m28s(09-22) → **7h04m48s(09-23)**。
瓶颈：`deep_strategy_optimization` 02:03:50→04:40:59 = **157.15min**，占全周期 37%；`auto_scheduler_v8.py:6589/6615` 5 窗口串行固定开销。

**自愈层基线（不可破坏）**：guard `F:/PL5/monitor/pl5_guard.py`、keepalive `F:/PL5/monitor/pl5_keepalive.py` 常驻跨周期，**禁止 kill**；判活看 CPU 增量而非日志时间戳。

---

## 3. 技术债决策与实施记录

### 3.1 已闭环（本轮零改动关闭）

| 项 | 决策 | 备份路径 | 改动 | 复检结果 | 状态 |
|---|---|---|---|---|---|
| O-1 审计开跑空档 | 关闭 | — | 零改动 | ✅ 连续 3 轮 ≤25min（2.3 / 22.8 / 22.3） | ✅ 已闭环 |
| O-10 system.log 轮转 | 关闭 | — | 零改动 | ✅ 主文件 1.63MB（<10MB×5 阈值），证明 rollover 生效 | ✅ 已闭环 |
| O-11 PreLaunch_FreeMemory | 关闭 | — | 零改动 | ✅ schtasks 上次运行 09-23 21:55:00，结果 0 | ✅ 已闭环 |
| O-9 双点修复（signal_gate.py:551-556 / experience_replay.py:665-669） | 部分关闭 → L0 观察一轮 | — | 零改动 | ✅ 本轮「静默异常已留痕」0 条，无复现 | ✅ 双点已闭环 |

### 3.2 已实施并验证（实测定稿）

> 以下为**已发生并经实测验证**的结果。全部提交位于分支 `fix/dtz-stage1-nonhotpath`，**仅本地，未 push**（遵守 G-2）。

| 项 | 决策 | 备份路径 | 改动 | 复检结果 | 状态 |
|---|---|---|---|---|---|
| **O-8** git 存量未提交 | 本地提交建回滚点；⛔ 禁 push | — | 存量 **59 文件** → `fb87909` | ✅ 提交成功，HEAD 自 `5cef8b1` 推进 | ✅ 已实施 |
| **O-9 批次 A** except 块 stderr-print → logging | 改 logging + 失败标记；**零行为变更** | `backups/20260924_064720_*`（5 文件） | **5 文件 6 处** → `e7004cc` | ✅ py_compile OK；ruff 只读 **5→3→2（净 −3，新增 0）**；AST 等价性 DIFF:0 | ✅ 已实施 |
| **O-9 批次 B** 同批次续作 | 同上 | `backups/20260924_065502_*`（4 文件） | **4 文件 7 处** → `9a05e75` | ✅ py_compile OK；ruff **基线即全绿，新增 0**；AST 等价性 DIFF:0 | ✅ 已实施 |
| 提交链修正 | 移除误提交的一次性脚本；归位 import | — | `525d23e`（移除）→ `ed027dc`（`pl5_proc_utils` import 归位，**I001→0**） | ✅ ruff I001 归零 | ✅ 已实施 |
| **O-12 Phase 0** 115MB 历史大文件 | 先备份，rename 排入安全窗口 | `backups/20260924_065724_system.log.1`（**115,095,567B**） | 仅备份，**未改动原文件** | ✅ 备份完成 | ⏳ Phase 1 待 20:20 自动化执行 |

**提交链（仅本地）**：`fb87909`（O-8 存量 59 文件）→ `e7004cc`（批次A 5 文件 6 处）→ `525d23e`（移除误提交一次性脚本）→ `9a05e75`（批次B 4 文件 7 处）→ `ed027dc`（import 归位，I001→0）。

**批次 A 改动明细**：`src/utils/pl5_process_identity.py`(171/183/283) · `src/core/learning/counterfactual_ledger.py`(540) · `src/utils/pl5_process_manager.py`(68) · `src/core/config.py`(582) · `monitor/pl5_proc_utils.py`(115)

**批次 B 改动明细**：`src/core/utils/atomic_io.py`(49/79/127) · `src/ai/memory/long_term_memory.py`(31/57) · `src/ai/performance.py`(629) · `src/ai/orchestrator.py`(148)

**O-9 验证三件套实测结果**：

| 套件 | 结果 |
|---|---|
| 编译 | ✅ `py_compile` **9 文件全 OK** |
| 静态 | ✅ ruff 只读检查：批次A **5→3→2（净 −3，新增 0）**；批次B 基线即全绿、新增 0 |
| 等价性 | ✅ AST 等价性比对 **9/9 站点级 DIFF:0**（工具 `scripts/verify_o9_equivalence.py`，Tessa 设计 v0.1 / 升级 v0.2） |
| 冒烟 | ✅ `atomic_io` 真实写盘冒烟 OK |
| 回归 | ✅ `tests/unit/test_restart_cap.py` **12 passed**；`tests/test_p0_zero_change.py` **7 passed**；`tests/unit/test_recency_governance.py` **8 passed** |
| 生产健康 | ✅ guard 两次 self-restart（06:50:34 / 06:59:21）→ sentinel 06:54:05 拉起 pid=**15952**；keepalive **11112** 始终单实例；`restart_cap`=**(0, '2026-09-24')** |

**白名单例外（保留不改）**：`src/utils/pl5_process_identity.py:335` 的 `print` 属 `__main__` CLI 降级输出，同一 except 内 :331 已有 logging 留痕 → 按 Cody 判据保留（改 logger 会重复留痕且用户看不到）。

### 3.3 观察中（不改）

| 项 | 级别 | 本轮证据 | 决策 | 状态 |
|---|---|---|---|---|
| **O-13** 策略驱动 default 未过注入门 | L0 观察 | 日志 L222811/222850/222896/222937/223042/223083 ×6，`robust=False, margin_robust=False, windows=5`；结果驱动非致命 | 只观察；**连续 2 轮复现则升级评估** | ⏳ 观察中（09-20=6 / 09-22=0 / 09-23=0 / 09-24=6） |

**O-13 根因定位（主线程实测，已完成）**：**设计内正确行为，非故障。**

| 项 | 值 | 证据 |
|---|---|---|
| 门槛代码 | `src/app/auto_scheduler_v8.py:2057` `if not (robust and margin_robust and n_windows >= 2)` → `return None`（回退默认动态权重） | 代码原文 |
| robust 判据 | `auto_scheduler_v8.py:6434` `robust = winner["wins"] >= min_wins`，`min_wins = (5+1)//2 = 3`（:6383） | 代码原文 |
| margin 判据 | `auto_scheduler_v8.py:6433` `margin_robust = margin >= eps`，`eps = 0.005`（:6384） | 代码原文 |
| 本轮实测 | `logs/deep_strategy_optimization.json`：`best_strategy=default`、`robust=False`、`margin_robust=False`、`selection_basis=no_consensus_consensus_winner`、`n_windows=5` | JSON 实测 |
| 胜出分布 | per_window_winner = {15:default, 20:stacking_dominant, 25:default, 30:stacking_dominant, 35:voting_ensemble} → default 仅 **2/5 < 3** → robust=False | JSON 实测 |
| 差值 | default 均值 0.8476 vs 次者 0.8469 → margin=**0.0007 < 0.005** → margin_robust=False | JSON 实测 |
| 判定 | 门控拒绝注入 → 回退默认权重，**属设计内正确行为**；6 条 WARNING 系同一份 json 被 6 个预测步骤各读一次所致 | 结论 |
| 次级发现 | 5 个候选中 4 个分窗得分**完全相同**（0.88/0.82/0.848/0.8467/0.84）→ top8 评估对权重型策略不敏感，与 i.i.d. 数学上限一致 | 建议列入观察 |

### 3.4 观察项分级处置口径（L0 / L1 / L2）

| 级别 | 定义 | 处置 |
|---|---|---|
| **L0** | 无硬证据 / 间歇性 / 已修复待观察 | 只记录，零改动；≥1 轮无复现 → 关闭移入已闭环索引 |
| **L1** | 有证据但影响可控、需方案论证 | 记入待办，产出方案，等拍板 |
| **L2** | 有硬证据且持续恶化（耗时、磁盘、未提交累积） | 强制产出方案 + 备份路径 + 复检命令，用户拍板后实施 |

---

## 4. 验证三件套结果

> 命令一律用真 venv 解释器绝对路径 `F:/PL5/venv/Scripts/python.exe`。
> ⛔ 禁止使用 workbuddy managed env（`...\python\envs\default`，无 numpy，必 ModuleNotFoundError）。

### 4.1 编译

```bash
export PATH="/e/Users/Administrator/.workbuddy/binaries/PortableGit/versions/1.2.0/usr/bin:$PATH"
PY="F:/PL5/venv/Scripts/python.exe"
cd /f/PL5
"$PY" -m py_compile <改动文件绝对路径>          # 逐文件；rc=0 且无输出=通过
"$PY" -m ruff check <路径>                      # ⛔ 只 check，绝不加 --fix
```

### 4.2 回归（必须干净 env）

```python
# tmp/run_targeted_regression.py
import sys; sys.path.insert(0, r"F:/PL5"); sys.path.insert(0, r"F:/PL5/scripts")
from run_audit_clean import build_clean_env
env = build_clean_env(); env["PYTHONDONTWRITEBYTECODE"] = "1"
subprocess.run([r"F:/PL5/venv/Scripts/python.exe","-m","pytest","-q","-p","no:cacheprovider", *TARGETS],
               cwd=r"F:/PL5", env=env, ...)
```

- ⛔ 会话 env 直跑 pytest 会因 safe-delete 守卫产生「N failed」**伪影** → 必须 `build_clean_env()`。
- 顺序：`py_compile` 全部改动文件 → 自检 harness（`tmp/test_<topic>_<date>.py`，须 monkeypatch 隔离生产文件）→ 定向 pytest。
- 必跑零行为变更硬闸门：`tests/test_p0_zero_change.py`。

### 4.3 生产健康（收尾必做）

```bash
L=$(ls -t logs/daily_cycle_run_*.log | head -1); tail -25 "$L"   # 看「单次流程执行成功 / N/M 成功」
```

- 判「全步完成」只读 `workflow_state.json` 的 `tasks[].status=completed`；⛔ **别信日志末尾 SKIP 摘要**（本轮 SKIPPED 15 条：13 条 TASK-MUTEX + 2 条续跑，全良性）。
- 进程判活用 `psutil.process_iter` 或 `wmic process where name='python.exe' get ProcessId,CommandLine`。
- 空窗期（无 pipeline 进程 + 距 22:00 尚远）才可放心跑重活。

### 4.4 本会话实际执行结果

| 套件 | 本会话是否执行 | 结果 |
|---|---|---|
| 编译（`py_compile`） | 是（O-9 批次 A+B 共 9 文件） | ✅ **9/9 OK** |
| 静态（ruff 只读 `check`） | 是 | ✅ 批次A **5→3→2（净 −3，新增 0）**；批次B 基线全绿新增 0；`ed027dc` 后 **I001=0** |
| 等价性（AST 站点级比对） | 是 | ✅ **9/9 DIFF:0**（`scripts/verify_o9_equivalence.py`） |
| 冒烟 | 是 | ✅ `atomic_io` 真实写盘 OK |
| 回归（干净 env） | 是（定向） | ✅ `test_restart_cap.py` 12 passed / `test_p0_zero_change.py` 7 passed / `test_recency_governance.py` 8 passed |
| 生产健康 | 是 | ✅ 20/20 completed、产出齐全；guard self-restart ×2 → sentinel 拉起 pid 15952；keepalive 11112 单实例；restart_cap=(0,'2026-09-24') |
| O-5 三件套 | 否 | N/A —— 本轮**不改代码**（ADR 根因经实测不成立，见 §5.1） |
| O-12 三件套 | 部分 | Phase 0 备份完成；Phase 1 rename 待 20:20 自动化执行 |

---

## 5. 遗留待办

### 5.1 未实施·等拍板

| # | 事项 | 级别 | 决策与阻塞 | 状态 |
|---|------|------|-----------|------|
| 1 | **O-5** 周期耗时 7h04m48s 治理 | L2 | **本轮不改代码**。ADR 根因经主线程实测**不成立**：所引 `run_deep_optimization_with_wfo` / `evaluate_strategy_config` 全仓 grep **零命中**，`auto_scheduler_v8.py:6553` 实为融合返回语句。真实结构：`task_deep_strategy_optimization`(:6568) → `test_windows=[15,20,25,30,35]` 循环 → `evaluator.evaluate_all_strategies(test_window=window)`(:6592)；注释 **:6606-6609 明载「耗时主体是每窗口重复加载特征（约 38 次/窗口），与窗口期数无关，属方案 C 跨窗共享特征缓存范围，须单独立项」**。ADR 结论方向保留（不直接改窗口数、先观测），但**埋点位置须按真实结构重做** | ⏳ 待重做埋点方案 |
| 2 | **O-9 剩余 10 处**（批次 C/D） | L2 | 见 §5.2 明细；须分批 + 零行为变更 + AST 等价性复核 | ⏳ 待拍板批次排期 |
| 3 | **O-12** Phase 1 rename | L2 | Rex 判定生产黑窗实为 **22:00 → 次日 20:15**（比客户给的 22:00–05:30 宽得多），当前 06:50 为 **NO-GO**；已按方案 D 建一次性自动化 **`d95fd37c-abe2-441b-8096-22888d2c44d5`（今日 20:20）**执行 rename → `logs/archive/system.log.20260923_100844.bak`。⛔ **必须用 `.bak` 后缀**：`scripts/maintain_compress_logs.py:21` 按 `.log` 后缀识别，误用会被压缩/删除 | ⏳ 待 20:20 窗口自动执行 |
| 4 | **O-13** 策略驱动 default 未过注入门 | L0 | 已定位为**设计内行为**，只观察；连续 2 轮复现 → 升级 L1 | ⏳ 观察中 |
| 5 | **O-15** `logs/system.json.log` 无轮转配置（1.89MB，纯增长） | L0 | Rex 本轮新增登记，观察 | ⏳ 观察中 |
| 6 | `deliverables/` 未纳入版本控制 | — | 使 `git status --porcelain` 计数 55→56；提交或加 `.gitignore`，否则持续挂未提交清单 | ⏳ 待定 |
| 7 | 分支 `fix/dtz-stage1-nonhotpath` 处置 | — | 5 个本地提交未合并、未 push；⛔ 禁 push，合并策略待拍板 | ⏳ 待定 |

### 5.2 O-9 剩余 10 处（批次 C/D 明细）

| 文件 | 处数 | 风险备注 |
|---|---|---|
| `src/core/utils/log_manager.py` | 7 | logging 基建自身，有**初始化顺序与 handler 递归风险** |
| `monitor/agent_monitor.py` | 6 | — |
| `monitor/alert_system.py` | 3 | — |
| `src/tools/infrastructure.py` | 3 | — |
| `src/ai/memory/vector_memory.py` | 2 | **用异常做控制流**，应重构而非仅换级别 |
| `monitor/stop_stale_cycle.py` | 2 | — |
| `src/ai/models/local.py` | 2 | — |
| `src/ai/async_support.py:115` | 1 | `__del__` 内，**解释器关闭期风险** |
| `src/research/continuous_review.py` | 1 | — |
| `src/research/rolling_window_monitor.py` | 1 | — |

---

## 6. 纪律与硬约束清单

> ⛔ 以下为项目硬约束，违反即视为事故。

### 6.1 环境与解释器

| # | 约束 |
|---|---|
| E-1 | 解释器恒用真 venv：`F:/PL5/venv/Scripts/python.exe`（Py3.12.9 + numpy 2.4.4）。⛔ 禁用 managed env。 |
| E-2 | ⛔ numpy 2.4.4 环境下**禁止**安装/引入 TF / torch（ABI 冲突）。 |
| E-3 | Bash shim 会间歇退化 → 先 `export PATH="/e/Users/Administrator/.workbuddy/binaries/PortableGit/versions/1.2.0/usr/bin:$PATH"`，再用绝对路径。 |
| E-4 | Git Bash 无 gzip / bc / sleep / du / /tmp；`rm` 走 safe-delete 可能失败 → 用 Python `os.remove`。 |

### 6.2 契约与数据

| # | 约束 |
|---|---|
| C-1 | 契约真源 = pkl `state["feature_cols"]` **171 列**。 |
| C-2 | 契约**只可叠加、禁止弱化**（删列/改序即违约）。 |
| C-3 | 无前缀不变性：**前视偏差严禁**（特征不得使用目标期之后信息）。 |
| C-4 | 零行为变更类改动：新增字段只走 `extra` / `setdefault`，**不覆盖既有键值**。 |

### 6.3 代码与提交

| # | 约束 |
|---|---|
| G-1 | ruff **只跑 read-only `check`**，⛔ 绝不用 `--fix`。 |
| G-2 | git **只本地提交，严禁 push**。 |
| G-3 | ⛔ git ref 写入在 Bash shim 下静默失效 → 提交用 plumbing（`write-tree` + `commit-tree` + Python 直写 40-char SHA），勿信 `git commit` rc=0。 |
| G-4 | 未提交 = 无回滚点；但工作区常含他人改造 → **不擅自 commit**，只列清单请用户拍板。 |
| G-5 | 改动 `.py` 默认**下一周期 22:00 生效**（不在本周期中途改主链）。 |

### 6.4 运行时窗口与自愈层

| # | 约束 |
|---|---|
| R-1 | 生产周期窗口 **22:00–05:30 禁止批量 IO**（含大文件归档、全仓扫描写入）。 |
| R-2 | 三层自愈常驻跨周期，**禁止 kill**：guard `F:/PL5/monitor/pl5_guard.py`、keepalive `F:/PL5/monitor/pl5_keepalive.py`。 |
| R-3 | 判活看 **CPU 增量**（evaluation / deep_strategy 可静默 7+ 分钟），不看日志时间戳。 |
| R-4 | ⛔ 探针跨午夜必须带 `--anchor "<本轮主链拉起时刻>"`；默认锚点=22:00 会误扫审计段（全良性）导致误报。 |
| R-5 | 进程清理按命令行精确匹配 `F:\PL5\`；⛔ 禁止裸 `taskkill python.exe`。 |
| R-6 | 上周期日循环若在本周期 22:00 锚点前未完成**必须停掉**，否则两周期抢 `workflow_state` / `latest.json` / pkl。 |

### 6.5 自动修复白名单（复检第 7 项）

| # | 约束 |
|---|---|
| F-1 | 三闸门全开才允许修复：① `workflow_state` 全 completed ② 进程表无 pipeline ③ 距 21:55/22:00 有充足缓冲。 |
| F-2 | 白名单体检项：模型 pkl 可加载 / 关键 JSON 可解析 / `scheduler_v8_status.last_failed_tasks` / 模型权重 vs DEFAULT / `.tmp_*`。 |
| F-3 | 模型权重 ≠ DEFAULT 但 sum=1.0 且六键含 bsts → 属自学习演化，**不回滚**（合规）。 |
| F-4 | `backups/` 约 1GB 属项目备份，非临时缓存 → **不擅自清理**。 |
| F-5 | 临时探针脚本 `scripts/_probe_*.py` 用完必须 `os.remove`，否则计入文件数污染仓库。 |

---

## 7. 经验教训（trust-but-verify）

> 口径：**不信声明，只信真实产物 + 行号证据。** 下列为本会话/历史已验证的翻车点。

| # | 陷阱 | 反例（曾发生） | 正确做法 |
|---|---|---|---|
| V-1 | 工具报成功 ≠ 内容已落盘 | Edit 工具回「成功」但磁盘未变（偶发） | **Edit 后必须 Read / Grep 复核落盘**；不落盘则用 Python 兜底写 |
| V-2 | 命令报错 ≠ 目标不存在 | `tasklist //FI` 在 Git Bash 被转义成非法参数，回「空」被误读为「无进程」→ 误判审计已死 | 判进程改用 `wmic process where name='python.exe' ...` 或 psutil，并 try/except 跳过 AccessDenied |
| V-3 | 日志「冻结」 ≠ 卡死 | `pre_cycle_audit_run_<date>.log` 中间态只有 3 行，最终汇总表在审计结束一次性写出 | 判审计活着看**进程 + `pre_cycle_audit.lock` + `pre_cycle_audit_exit.json`** 三者一致 |
| V-4 | Spec 的行号/字段断言不可信 | F4 假设快照有 `fused_probs`，实际只有 `per_strategy_topk.ensemble` | 每条必读真实产物核验（`tail -n 2` + 打印 `sorted(rec.keys())`）；**核验前因，别核验行号** |
| V-5 | 会话 env 跑 pytest 出伪影 | safe-delete 守卫导致「N failed」实为环境噪声 | 必须 `build_clean_env()` + `-p no:cacheprovider` |
| V-6 | 「统一口径」式覆盖是行为变更 | 把 `probabilities` 改为由 `fused_probs` 派生，覆盖掉主链锐化/混合行为 | **只增字段不覆盖**（`setdefault` / `overwrite_*=False` 默认） |
| V-7 | 日志末尾 SKIP 摘要不可信 | 本轮 SKIPPED 15 条，实为 13 条 TASK-MUTEX + 2 条续跑全良性 | 判全步完成只读 `workflow_state.json` |
| V-8 | 默认锚点会误扫 | 探针默认锚点 22:00，审计把主链推迟到 22:1x–22:2x → 误报 | 跨午夜探针必带 `--anchor` |
| V-9 | 无人值守下技能不可用 | `oracle` 需 API/浏览器交互；`grill-me` 需连续提问 | 用「workflow_state + 日志原文 + 进程表 + 文件系统」**四路交叉核对**替代 |
| V-10 | 反引号被 shell 命令替换 | `python -c "..."` 写 Markdown 反引号内容被静默吞掉 | 写文件走 Write/Edit（不经 shell），或存为 `.py` 脚本执行 |
| **V-11** | **子代理结论也必须实测复核才能落地** | O-5 ADR 引用的 `run_deep_optimization_with_wfo` / `evaluate_strategy_config` 在全仓 grep **零命中**；所引 `auto_scheduler_v8.py:6553` 实为融合返回语句 → ADR 根因**不成立**，埋点方案须按真实结构（:6568 任务 → :6592 每窗 `evaluate_all_strategies`）重做 | **成员产出 = 待验假设，非既定事实**：落地前必做「函数/行号全仓 grep 命中 + 读代码原文」二连验。ADR 的**结论方向**可保留，**证据链**必须重取 |

---

## 8. 可复用技能索引

> 本次会话沉淀/引用的技能条目。触发即用，路径可直接 Read。

| 名称 | 触发场景 | 一句话用法 | SKILL.md 路径 |
|---|---|---|---|
| `pl5-daily-cycle-launch-sop` | 执行/核验 PL5 日循环、排查未启动或疑似双开、写启动/核验报告 | 启动前五层体检链 + 22:00 锚点对齐 + 启动后四路验证链 | `C:/Users/Administrator/.workbuddy/skills/pl5-daily-cycle-launch-sop/SKILL.md` |
| `pl5-selfheal-monitor-edit` | 改 `monitor/` 自愈层多文件（proc_utils / guard / sentinel / keepalive） | 「依赖先落盘 + 指纹翻转留到最后」写序纪律 | `C:/Users/Administrator/.workbuddy/skills/pl5-selfheal-monitor-edit/SKILL.md` |
| `pl5-spec-verify-implement` | 拿到一份 Spec 要求「逐条复验 / 全面实施 / 零行为变更落地」 | 不信 Spec 断言 → 读真实产物 → 防御式接线 → 干净 env 回归 | `C:/Users/Administrator/.workbuddy/skills/pl5-spec-verify-implement/SKILL.md` |
| `pl5-signal-null-verification` | 新增/修改任一「信号检测器」，或怀疑检测器几乎总报阳性 | 用 i.i.d. 均匀随机数喂真实生产函数，实测误报率对比声称值 | `C:/Users/Administrator/.workbuddy/skills/pl5-signal-null-verification/SKILL.md` |
| `pl5-state-conditional-streak` | 分析「已连出 k 期某状态，下一期继续概率」类问题 | 用滑动窗口条件概率 C(k)，避开边际自转移率/极大游程同义反复 | `C:/Users/Administrator/.workbuddy/skills/pl5-state-conditional-streak/SKILL.md` |
| `iid-gain-test-trap` | 设计/解读任何「预测增益检验」、纠结「检验未过门」 | i.i.d. 上真效应≡0，拒绝率恒=α 且与 N 无关；**门锁住是正确稳态** | `C:/Users/Administrator/.workbuddy/skills/iid-gain-test-trap/SKILL.md` |
| `hpo-iid-stability` | HPO 每周期配置不稳定、`best_cv_score` 贴近随机基线 | 无信号 CV 下用正则优先 + 最简锚点收敛，警惕 stale-best 文件收窄搜索 | `C:/Users/Administrator/.workbuddy/skills/hpo_iid_stability/SKILL.md` |
| `windows-venv-process-diag` | Windows 上 venv 疑似「双开进程」、或测试失败实为测试预期 bug | 查 venv redirector shim + `pyvenv.cfg`；「找真源」三分支定位 | `C:/Users/Administrator/.workbuddy/skills/windows-venv-process-diag/SKILL.md` |
| **`pl5-daily-recheck`（草稿，待主线程决定是否建）** | PL5 日循环复检 + 遗留技术债分阶段处置 | 7 项判据 + 三闸门白名单 + L0/L1/L2 分级 + 验证三件套 | 草稿正文：`F:/PL5/deliverables/engineering-assurance/skill-draft-pl5-daily-recheck.md` |

---

## 9. 附：本会话产出清单

| 路径 | 类型 | 说明 |
|---|---|---|
| `F:/PL5/logs/recheck_2026256_20260924.md` | 既有 | 06:20 自动化复检报告（7/7 ✅） |
| `F:/PL5/deliverables/engineering-assurance/session-summary-pl5-2026-09-24.md` | 本文 | 会话总结（§3.2 / §4.4 / §5 为实测定稿） |
| `F:/PL5/deliverables/engineering-assurance/skill-draft-pl5-daily-recheck.md` | 新增 | 可复用 Skill 草稿正文（**未创建 skill 文件**） |
| `F:/PL5/scripts/verify_o9_equivalence.py` | 新增工具 | AST 控制流等价性比对器（Tessa 设计 v0.1 / 升级 v0.2），O-9 零行为变更硬闸门 |
| `F:/PL5/backups/20260924_064720_*` | 备份 | O-9 批次A 5 文件 |
| `F:/PL5/backups/20260924_065502_*` | 备份 | O-9 批次B 4 文件 |
| `F:/PL5/backups/20260924_065724_system.log.1` | 备份 | O-12 Phase 0（115,095,567B） |

**改动范围声明**：本会话改动仅限 O-9 批次 A+B 共 **9 个 `.py` 文件 13 处**（except 块 stderr-print → logging，零行为变更，AST 9/9 DIFF:0），
全部经备份 + 编译 + 静态 + 等价性 + 冒烟 + 回归 + 生产健康七道验证（见 §3.2 / §4.4）。
提交 5 个（`fb87909`/`e7004cc`/`525d23e`/`9a05e75`/`ed027dc`）位于分支 `fix/dtz-stage1-nonhotpath`，**仅本地，未 push**（遵守 G-2），
按 G-5 于**下一周期 22:00 生效**。除上述外未改动任何生产配置。
