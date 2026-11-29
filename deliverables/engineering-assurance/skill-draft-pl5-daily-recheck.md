# 技能草稿：`pl5-daily-recheck`（PL5 日循环复检 + 遗留技术债分阶段处置）

> ⛔ **本文件是草稿正文，尚未创建为 skill 文件。** 是否落盘为
> `C:/Users/Administrator/.workbuddy/skills/pl5-daily-recheck/SKILL.md`
> 由主线程决定。落盘时：取下方 §1 的 frontmatter + §2 起的正文，去掉本文外层标题与说明块。

---

## 1. Frontmatter（落盘时原样置于文件首）

```markdown
---
name: pl5-daily-recheck
description: PL5 排列五科研平台（F:\PL5）日循环复检 + 遗留技术债分阶段处置 SOP。每日 06:20
  复检槽、或人工要求「复检昨天日循环」「核验预测是否产出/邮件是否发送」「处理 O-x 观察项」时使用。
  覆盖：术语约定（数据末尾期号 vs 预测目标期号）、核查 7 项判据、修复三闸门与白名单、
  观察项 L0/L1/L2 分级处置、验证三件套（编译·回归·生产健康）命令、以及 Windows/Git Bash
  环境常见坑（Bash shim PATH 退化、PowerShell stdout 空、Edit 报成功未落盘、git ref 写入 shim 失效、
  pytest 须干净 env）。触发词：日循环复检、复检报告、预测目标期号、数据末尾期号、观察项、O-x、
  workflow_state 20/20、guard/keepalive 存活、验证三件套。
agent_created: true
---
```

---

## 2. 术语约定（第一条铁律）

| 术语 | 定义 | 取值方式 |
|---|---|---|
| **数据末尾期号** | `F:/PL5/data/raw/pl5_history.txt` **末行**期号（训练截止期） | 读文件末行 |
| **预测目标期号** | 数据末尾期号 **+ 1**（本轮产出预测期） | 末行 + 1 |
| 报告命名 | 沿用**数据末尾期号**，与历史 `recheck_*.md` 一致 | `logs/recheck_<数据末尾期号>_<YYYYMMDD>.md` |
| 周期日期 | 主链 `cycle_date` = 数据末尾期号对应开奖日 | `logs/workflow_state.json` |

- ✅ 健康判据：预测目标期号 − 数据末尾期号 **恰为 1**。
- ⛔ 禁止用「预测目标期号」命名复检报告。
- ⛔ 禁止混写两者制造差值 ≠ 1 的假阳性。

---

## 3. 核查 7 项判据（简版）

| # | 核查项 | 通过判据 | 主证据源 |
|---|---|---|---|
| 1 | 主链结束状态 | `workflow_state.json` 全部 `tasks[].status=completed`（典型 20/20）；日志末行「单次流程执行成功」；进程表无 pipeline | `logs/workflow_state.json` + 当日 `logs/daily_cycle_run_PROD_<YYYYMMDD>.log` + `wmic process` / psutil |
| 2 | 产出齐全性 | `prediction_archive.json` 含预测目标期号键、五位置各 8 码；邮件 HTML 存在且 lock `status=sent`；日志「邮件发送成功」 | `data/archive/prediction_archive.json`、`data/archive/reports/email_<期号>.html`、`logs/email_send_lock.json` |
| 3 | 数据新鲜度 B+H | 末行期号 == 日志「截止期号」多处一致；「预测目标期」== 末行+1；差值==1 | `data/raw/pl5_history.txt` + 日志 grep |
| 4 | 错误扫描 | Traceback / `[ERROR]` / CRITICAL / FAILED / Exception /「任务不存在」全 **0**；WARNING 逐条判良性 | 当日主日志 |
| 5 | 自愈层 | guard + keepalive PID 存活；`keep-alive alive` 心跳持续；本周期 guard ERROR/WARNING=0；`restart_cap.json` 未触顶（硬上限 6） | `logs/pl5_guard.log`、`logs/restart_cap.json` |
| 6 | 审计门与告警消费 | `pre_cycle_audit_exit.json` = finished / exit_code 0；审计报告含「GATE_PASS」；ALERT_PARAM_NOT_PERSISTED 近 48h = 0 | `logs/pre_cycle_audit_exit.json`、`results/pre_cycle_audit_<YYYYMMDD>.md` |
| 7 | 自动修复 | 三闸门全开 + 白名单体检 → 无可修项则**零动作**；每项修复必留「备份路径 / 改动 / 复检结果」三元组 | 见 §4 |

**输出纪律**：结论速览表置顶，每项判定均可回溯到**文件路径 + 行号**。

---

## 4. 修复三闸门与白名单

### 4.1 前置闸门（任一不满足 → 禁止任何修复动作）

| 闸门 | 判据 |
|---|---|
| ① 主链全 completed | `workflow_state.json` 全 `completed` |
| ② 进程空窗 | 进程表无 `pl5_daily.py` / `main.py` / pipeline |
| ③ 时间缓冲 | 距 21:55 / 22:00 有充足缓冲（06:20 复检槽天然满足） |

### 4.2 白名单体检（只读）

| 体检项 | 判据 |
|---|---|
| 模型 pkl 可加载 | 全部 pkl（含备份、weekly、vector_index/metadata）逐个 load 成功 |
| 关键 JSON 可解析 | workflow_state / scheduler_v8_status / email_send_lock / restart_cap / scheduler_config_v8 / workflow_config / prediction_archive / pre_cycle_audit_exit |
| `scheduler_v8_status.last_failed_tasks` | `[]` |
| 模型权重 vs DEFAULT | 不等但 `sum=1.0` 且六键含 bsts → **自学习演化，不回滚**（合规） |
| `.tmp_*` | 0（会话自身临时文件须先清理） |

### 4.3 修复台账（必填三元组）

| # | 问题 | **备份路径** | **改动内容** | **复检结果** |
|---|---|---|---|---|

⛔ 无备份不改动；⛔ 无复检结果不算完成。

**不在白名单的项**（需人工拍板，禁止自动处置）：`backups/`（约 1GB，项目备份非缓存）、
`logs/system.log.*`（受 `SafeRotatingFileHandler` 管理，有读写方）、他人未提交的工作区改动。

---

## 5. 观察项分级处置（L0 / L1 / L2）

| 级别 | 定义 | 处置 | 关闭条件 |
|---|---|---|---|
| **L0** | 无硬证据 / 间歇性 / 已修复待观察 | **只记录，零改动** | ≥1 轮无复现 → 关闭，移入已闭环索引 |
| **L1** | 有证据但影响可控、需方案论证 | 记入待办，产出方案，**等拍板** | 拍板后转实施，复检通过即关闭 |
| **L2** | 有硬证据且持续恶化（耗时连涨、磁盘占用、未提交累积） | 强制产出：方案 + 备份路径 + 复检命令，**用户拍板后实施** | 实施 + 复检通过 + 留痕齐全 |

**升级规则**：L0 连续 **2 轮**复现 → 升级 L1 评估；L1 出现持续恶化趋势 → 升 L2。
**降级规则**：L2 修复后先降 L0 观察一轮，再关闭。

**观察项台账字段**：`ID / 级别 / 根因硬证据（含行号）/ 备份路径 / 处置 / 复检结果`。

---

## 6. 验证三件套（编译 · 回归 · 生产健康）

> 解释器恒用真 venv 绝对路径。
> ⛔ 禁用 workbuddy managed env（`...\python\envs\default`，无 numpy，必 ModuleNotFoundError）。

### 6.1 编译

```bash
export PATH="/e/Users/Administrator/.workbuddy/binaries/PortableGit/versions/1.2.0/usr/bin:$PATH"
PY="F:/PL5/venv/Scripts/python.exe"
cd /f/PL5
"$PY" -m py_compile <改动文件绝对路径>     # rc=0 且无输出 = 通过
"$PY" -m ruff check <路径>                  # ⛔ 只 check，绝不加 --fix
```

### 6.2 回归（**必须干净 env**）

```python
# tmp/run_targeted_regression.py
import sys; sys.path.insert(0, r"F:/PL5"); sys.path.insert(0, r"F:/PL5/scripts")
from run_audit_clean import build_clean_env
env = build_clean_env(); env["PYTHONDONTWRITEBYTECODE"] = "1"
subprocess.run([r"F:/PL5/venv/Scripts/python.exe","-m","pytest","-q","-p","no:cacheprovider", *TARGETS],
               cwd=r"F:/PL5", env=env, ...)
```

- 顺序：`py_compile` 全部改动文件 → 自检 harness（`tmp/test_<topic>_<date>.py`）→ 定向 pytest。
- 自检 harness 模式：`check(name, cond)` 累加 `ok`，末尾 `print("ALL_OK"/"HAS_FAIL")` + `sys.exit(0/1)`。
- **隔离生产文件**：写 `logs/experience_replay/*.jsonl` 之类必须先 monkeypatch 模块级路径，try/finally 还原。
- 零行为变更硬闸门：必跑 `tests/test_p0_zero_change.py`。

### 6.3 生产健康（收尾必做）

```bash
L=$(ls -t logs/daily_cycle_run_*.log | head -1); tail -25 "$L"   # 看「单次流程执行成功 / N/M 成功」
```

- 判「全步完成」只读 `workflow_state.json` 的 `tasks[].status=completed`；
  ⛔ **别信日志末尾 SKIP 摘要**（典型 15 条 SKIPPED = 13 条 TASK-MUTEX + 2 条续跑，全良性）。
- 进程判活：`psutil.process_iter` 或 `wmic process where name='python.exe' get ProcessId,CommandLine`。
- 空窗期（无 pipeline + 距 22:00 尚远）才可跑重活。

---

## 7. 常见坑（trust-but-verify 清单）

| # | 坑 | 现象 | 规避 |
|---|---|---|---|
| K-1 | **Bash shim PATH 退化** | `cd: null directory` / `dirname: command not found` 间歇出现 | 先 `export PATH="/e/Users/Administrator/.workbuddy/binaries/PortableGit/versions/1.2.0/usr/bin:$PATH"`，再用绝对路径 |
| K-2 | **PowerShell 工具 stdout 常空** | `Get-ScheduledTask` / `Get-CimInstance` 结果整体丢失，被误读为「不存在」 | `... \| Set-Content -Encoding ASCII <tmp>` 落盘，再用 Read 读文件；进程核验优先 psutil 脚本 |
| K-3 | **Edit 报成功但未落盘** | 工具回 success，磁盘内容未变 | **Edit 后必须 Read / Grep 核验落盘**；不落盘则用 Python 兜底写（`os.remove` + 重写） |
| K-4 | **git ref 写入 shim 失效** | `git commit` 返 rc=0 但 ref 未推进 | 用 plumbing：`write-tree` + `commit-tree` + Python 直写 40-char SHA；提交后 `rev-parse HEAD` 复核 |
| K-5 | **pytest 全量须干净 env** | 会话 env 直跑产生 safe-delete 守卫「N failed」**伪影** | `build_clean_env()` + `-p no:cacheprovider`；全量收集用 skip-with-stub + `--ignore` 处理失效模块 |
| K-6 | **反引号被 shell 命令替换** | `python -c "..."` 写含 Markdown 反引号的文本，内容被静默吞掉，stderr 冒 `command not found` | 写文件走 Write/Edit（不经 shell）；或存为 `.py` 脚本执行 |
| K-7 | **`tasklist //FI` 被转义** | 回「错误: 无效参数/选项 - '//FI'」，返回的「空」是**命令报错，不是无进程** | 改用 `wmic process where name='python.exe' get ProcessId,CommandLine`（须 try/except 跳过 `System Idle Process`/`smss`/`csrss`/`Registry` 的 AccessDenied）或 psutil |
| K-8 | **日志冻结 ≠ 卡死** | `pre_cycle_audit_run_<date>.log` 中间态只有 3 行，汇总表在审计结束一次性写出 | 判审计活着看**进程 + `pre_cycle_audit.lock` + `pre_cycle_audit_exit.json`** 三者一致 |
| K-9 | **探针默认锚点误扫** | 默认锚点 22:00，审计把主链推迟到 22:1x–22:2x → 误报 DANGER | 跨午夜探针必带 `--anchor "<本轮主链拉起时刻>"` |
| K-10 | **判活看时间戳** | evaluation / deep_strategy 可静默 7+ 分钟，日志无更新被误判死亡 | **判活看 CPU 增量**，不看日志时间戳 |
| K-11 | **Spec 断言不可信** | 假设字段存在（如 `fused_probs`）实际没有；行号漂移常态 | 每条读真实产物核验；**核验前因，别核验行号** |
| K-12 | **「统一口径」式覆盖** | 把 `probabilities` 改为由 `fused_probs` 派生，覆盖主链锐化/混合行为 | **只增字段不覆盖**（`setdefault` / `overwrite_*=False` 默认） |
| K-13 | **无人值守下技能不可用** | `oracle` 需 API/浏览器交互；`grill-me` 需连续提问 | 用「workflow_state + 日志原文 + 进程表 + 文件系统」**四路交叉核对**替代；决策菜单写入报告等拍板 |

---

## 8. 项目硬约束（复检时同步校验）

| 域 | 约束 |
|---|---|
| 解释器 | 恒用 `F:/PL5/venv/Scripts/python.exe`（Py3.12.9 + numpy 2.4.4）；⛔ numpy 2.4.4 禁 TF/torch |
| 契约 | 真源 = pkl `state["feature_cols"]` **171 列**；**只可叠加、禁止弱化**；无前缀不变性（前视偏差严禁） |
| 代码 | ruff **只 check，绝不 `--fix`**；git **只本地提交，严禁 push** |
| 生效 | 改动 `.py` 默认**下一周期 22:00 生效** |
| 窗口 | 生产周期 **22:00–05:30 禁止批量 IO** |
| 自愈层 | guard `F:/PL5/monitor/pl5_guard.py`、keepalive `F:/PL5/monitor/pl5_keepalive.py` 常驻跨周期，**禁止 kill** |
| 判活 | 看 **CPU 增量**；⛔ 探针跨午夜须 `--anchor` |
| 清理 | 临时探针 `scripts/_probe_*.py` 用完 `os.remove`；`backups/` 不擅自清理；⛔ 禁止裸 `taskkill python.exe` |

---

## 9. 报告与记忆落盘

- 复检报告：`F:/PL5/logs/recheck_<数据末尾期号>_<YYYYMMDD>.md`
- 结构固定：`术语 / 结论速览 / 7 项详查 / 修复台账 / 观察项处置 / 规则变更提案 / 待办清单（人工拍板）/ 技能处理说明`
- 工作区记忆：追加 `F:/PL5/.workbuddy/memory/<YYYY-MM-DD>.md`（append-only）；长期事实写 `MEMORY.md`

**诚实纪律**：⛔ 不得声称「整轮已完成」除非 `workflow_state` 全 completed；
⛔ 待拍板事项必须出现在「待办清单（人工拍板）」，不得自行实施；
⛔ 未产生的结果一律标「待填充」，禁止编造。
