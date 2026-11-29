# PL5 日循环复检报告 · 2026-11-12（预测目标期号 2026302）

> 执行方式：全自动化无人值守｜客户全权授权 MVP 开发专家团（发现问题即修复 / 有更优方案即升级优化），红线见本报告 §7
> 工作目录 `F:/PL5`｜分支 **`fix/dtz-stage1-nonhotpath`**（实测，非 master）｜remote 恒空、未 push
> 数据末尾期号 `2026301`（`data/raw/pl5_history.txt` 末行）→ 预测目标期号 **`2026302`**
> 本轮日志 `logs/daily_cycle_run_PROD_20261111.log`（225581 行 / 19,267,306 B，单 banner）
> 主链窗口 `2026-11-11 23:14:09` → `2026-11-12 01:42:19`（wall 8889.6s，落在 7500–9000s 正常带）

## 结论

**通过（有条件）** —— 26/26 全终态、产出齐全、审计一次 GATE_PASS（连续 4 轮）、0 崩溃、0 回归；
**本轮 0 代码修复**（闸门虽全绿，但检出项全部落在客户 §7 定义的「只登记」类别，详见 §7.2）；
A 类学习产物入库 **`c15516a`**（4 JSON，未 push）；5 项观察项只登记，1 项新归因给出完整候选 patch 不实施。

| # | SOP 项 | 判定 | 关键实测 |
|---|--------|------|----------|
| 0 | 前置自检 / 漂移 | 通过 | 分支/remote/log-3 实测；`_recheck_worktree_drift.py --launch "2026-11-11 23:14"` **exit 0**；31 个已跟踪改动全为 `.json`，生产路径 `.py` **0**，未跟踪 0；banner×`start_time` 差 **1.79s** |
| 1 | 主链终态 | 通过 | `workflow_status=completed` + `tasks`(dict,26) 全 completed + `pending_or_failed=[]`；四段式 26/0/0/0/0；Z=W=0；INNER-FAILED/DEGRADED **0/0** |
| 2 | 产出齐全性 | 通过（O-132 只登记） | 归档/邮件 HTML/双证据齐；`top_k` **5/5 精确一致**、归档 maxdiff **0**、契约 **171** 列、trace **+5**（int 型）、HTML **5/5 + 232/232** |
| 3 | 数据新鲜度 + 3.5–3.9 | 通过 | 配对差 1；断号恒 5 期未增加、落后=无；哨兵/ pvoted / dq / 任务22 / A 类 / 边缘门全跑 |
| 4 | 错误扫描两口径 | 通过 | 口径① Traceback/ERROR/CRITICAL/裸 except(AST) **全 0**；口径② ERROR **1**（guard 自愈留痕）、CRITICAL **0** |
| 5 | 自愈层 | 通过（O-62 红线） | guard 3824 / keepalive 3552 均唯一存活；cap 1/6、23:01 翻转、跨零点未翻；defer 五字段齐；7 计划任务齐 |
| 6 | 审计门 | 通过 | `GATE_PASS`（exit_code=0，一次通过无 pass1）；md mtime 23:13:52 **早于**主链 23:14:09；daily_check 过程监控 pass / PSI 五位 / 数据面体检 severity=ok |
| 7 | 修复护栏与闸门 | 通过（0 修复） | 闸门 6 项全绿；分级后无「真缺陷」可执行项；全量 pytest **2799 passed / 3 skipped / EXIT=0** |
| 8 | 观察项 | 只登记 | O-132 收敛至 **1 位越**；pvoted n=84 / p_fwer=0.12344；O-35 margin=0 并列位；O-62；新增日志编码归因 |
| 9 | 收尾 | 通过 | 本报告入库 + `logs/recheck_2026302_20261112.md` 同源副本；file:line 全部第二命令实测 |

---

## 0 前置自检

| 项 | 实测 |
|---|---|
| 分支 | `fix/dtz-stage1-nonhotpath` |
| remote | 空（`git remote -v` 无输出），全程未 push |
| `git log -3`（起点） | `3b709b4` docs(recheck) 补记 fbdb5c3 / `fbdb5c3` 冻结锚点根治 / `1afc134` A 类入库 2026300 |
| 漂移检测 | `--launch "2026-11-11 23:14"` → **REAL_EXIT=0**；「已进入生产：否」；未提交 diff +17194/−6393 行全部为 JSON 状态文件 |
| 切轮 | 全文件仅 **1** 个 `PL5 V10.3 自动调度器` banner（L2 / 23:14:08），单轮日志；头部无昨日已闭环轮的 `finalize failed` 行 |
| banner × start_time | 23:14:08 vs `2026-11-11T23:14:09.791141+08:00` → **1.79s ≪ 120s**，无需判 3 |
| 并行会话 | `git status` 31 个 `M` 全为 `config/scheduler_config_v8.json` + `models/*.json`（主链自写，23:14/01:42），`.py` 改动计数 **0**；A 类提交后 `git diff HEAD -- "*.py"` 为空 |
| 探针输出 | 全部落 `%TEMP%`（`C:/Users/Administrator/AppData/Local/Temp/`）；`logs/` 内本次探针临时文件 **0**（零写入哨兵硬失败 0） |

## 1 主链终态

| 证据 | 值 |
|---|---|
| `logs/workflow_state.json` | `workflow_status=completed`、`cycle_date=2026-11-11`、`start_time=23:14:09.791141`、`end_time=01:42:19.987918`、`missed_tasks=[]`、`current_task=None`；`tasks` 为 **dict / 26**，状态计数 `{'completed': 26}` |
| finalize 日志（L225580） | `finalize_cycle: status=completed completed=26/26 pending_or_failed=[]` |
| 四段式末段（L225552） | `26/26 完成, 耗时 8889.6s（主链执行 26 / 复用回调链结果 0 / 未执行(槽位超时) 0 / 失败 0 / 依赖阻断 0）` → **Z=0 / W=0**，无需触发 scheduler 复核分支；仍核了 `scheduler_v8_status.json`：`last_run_success=True`、26/26、`last_failed_tasks=[]`、`last_timeout_tasks=[]`、`last_blocked_tasks=[]` |
| `✓ SUCCESS` 块 | 26 条逐任务 SUCCESS，末行 `单次流程执行成功` |
| INNER 扫描 | `[INNER-FAILED]` **0** / `[INNER-DEGRADED]` **0** |
| retry_count | 日志多处「任务重试次数已重置」为生产自写设计态；复检未清零任何计数（客户禁令） |

## 2 产出齐全性

### 2.1 归档与邮件

| 项 | 实测 | 判定 |
|---|---|---|
| `data/archive/prediction_archive.json` | 228 键，末 5 = `2026298…2026302`；含目标期；`predicted_at=2026-11-12T01:39:49`、`archived_at=01:41:32`、`source=precomputed_reuse` | 通过 |
| `data/archive/reports/email_2026302.html` | 43,368 B | 通过 |
| 邮件双证据 | `logs/system.log`「✓ 邮件发送成功」**1** 次 > 0；`logs/email_send_lock.json` = `{"period":"2026302","status":"sent"}` | 通过 |
| HTML 结构 | `section` **5/5**、`div` **232/232**（`grep -o \| wc -l` 口径）；「覆盖保证说明」**1** 处；footer 尾部无 `datetime` / `None` / `{{` 残留 | 通过 |
| 契约真源 | `models/enhanced_predictor_v10.pkl` 顶层 `feature_cols` **171** 列（首 `wan_gv_swing_high_5`，末 `swb_ge_maxdev10`） | 通过 |
| `_recheck_model_layer_state.py` | `verdict=WARN`，issue 方向词 `_sp_direction()` 动态给出「越上界」；判据 `:134` 与 `SP_BAND=(0.81,0.87)` `:37` 逐字未动 | 通过 |
| `fusion_trace.jsonl` | 目标期 **+5 行**，`period` 类型 **int**（禁字符串 grep），positions = wan/qian/bai/shi/ge | 通过 |
| `cycle_invariants.json` 影子证明 | `schema=pl5.cycle_invariants/1.0`、`generated_at=2026-11-12T01:42:18.948271+08:00`、`passed=True`、`failed_checks=[]`；`checks[]` 6 项全 True；`workflow_terminal.detail` 含 `excluded_self=observability_center_sweep` | 通过 |

### 2.2 top_k / 归档精度 / O-132 ΣP

`top_k ≡ argsort(-fused_probs)[:8]` 五位全等；`probabilities[i]` vs `round(fused_probs[top_k[i]],4)` maxdiff **0.00e+00**（硬门 1.5e-4）。
判「top_k 不一致」前先量 Δp（O-130）：**shi 第 8/9 名 Δp=0.000000 精确并列**（ties `[0,8]`），其余位边界 Δp 0.00047–0.01218；归档 `top_k` 与期望逐位全等 ⇒ 并列未造成不一致，非缺陷。

| 位 | ΣP | 带内 | 恒等式 `1−p_min1−p_min2` | \|Δ\| | `p_after_swb` 逐位 max\|Δ\| |
|---|---|---|---|---|---|
| **wan** | **0.8915** | **越上界** | 0.891500 | 1.11e-16 | 3.0e-06 |
| qian | 0.8672 | IN | 0.867210 | 1.00e-05 | 5.0e-06 |
| bai | 0.8377 | IN | 0.837640 | 6.00e-05 | 4.0e-06 |
| shi | 0.8478 | IN | 0.847790 | 1.00e-05 | 4.0e-06 |
| ge | 0.8516 | IN | 0.851660 | 6.00e-05 | 4.0e-06 |

**O-132 收敛轨迹**：11-09 三位越 → 11-10 两位越（wan/bai）→ 11-11 两位越（wan .8913 / ge .8730）→ **本轮 1 位越（wan .8915）**；qian .8672 / bai .8377 / shi .8478 / ge .8516 全 IN。
恒等式逐位吻合（|Δ|≤6e-5），`fusion_trace.p_after_swb` 逐位吻合（|Δ|≤5e-6，优于上轮 ≤1.24e-4），越界位随 SWB 窗口轮换 ⇒ **不是计算缺陷**。
按客户「ΣP 0.81–0.87 越界只记录『展示判据需重定稿』、复检轮不改门限」：**只登记，不改门限、不实施候选 patch**。

## 3 数据新鲜度与专项门

| 项 | 实测 | 判定 |
|---|---|---|
| 配对串 | L157628 / 189175 / 195593 / 200940 / 207713 / 224792 均「截止期号: 2026301，预测目标期: 2026302」→ **差恰 1** | 通过 |
| `check_prediction_archive_continuity.py` | **exit 1 为常态**；台账 2026070–2026302（228 条）；断号恒 **5 期** `[2026190, 2026202, 2026203, 2026224, 2026233]` 未增加；落后 **无** | 通过 |
| §3.5 `information_sentinel.py`（只读，venv） | `n_period=78`、`σ̂=0.008406`、期均 `p_actual=0.100140`、**主臂 H1=.105 LLR=−13.024 NO_INFORMATION**、`BF10=0.0467`（BF01≈21.4）、触界期 3、**exit 0**；未做多重比较，**不宣称发现信号**；σ 漂移 ratio **0.7041** 属 `information_sentinel.py:113/:198/:279` 内置诊断，只观察 | 通过 |
| §3.6 A 类入库 | dry-run exit 2 检出 4 个 A 类 JSON；前置 `workflow` 全终态 + `PIPELINE_ACTIVE=0`（psutil 仅数 python 进程，排除自身 bash 命令行）→ `--apply` **exit 0** → **`c15516a`**（`best_feature_config` / `best_hyperparams` / `data_version` / `strategy_combo_weights`），`commit -F`、**未 push** | 通过 |
| §3.7 任务22 四项 | 日志含「【任务22】」；`[LAO] 采集 A=5(有效 5) B=27 M=2 period=2026301` **UTF-8 strict 通过、无乱码**；`logs/oc_learning_artifacts_history.jsonl` 25 行、每轮 +1（ts 11-03→11-12 逐日一条），本轮 `ts=2026-11-12T01:42:01` 在窗口内 | 通过 |
| §3.8 `_recheck_pvoted_single_hypothesis.py` | `n_periods=84`、`best=fused_only`、`p_single=0.080646`、**`p_fwer=0.12344`**、`mde80=0.015183`、`periods_needed=336`、verdict「未达门」；n<100 且 p_fwer≥0.05 ⇒ **维持不立项** | 只登记 |
| §3.9 `data_quality_gate.py` | exit 0；`logs/data_quality.json` `severity=ok`、`reasons=[]`、rows 7776、gaps 0、dup 0、数字越界 0、缺失率 0 | 通过 |

## 4 错误扫描（两口径不可混）

| 口径 | 范围 | 结果 |
|---|---|---|
| ① 主链文件按本轮时间戳切轮 | 单 banner，全文件 23:14:08–01:42:19 | `Traceback` **0** / `[ERROR]` **0** / `[CRITICAL]` **0** / 裸 `except` **0**（AST 实测，非注释/docstring 命中）；8 条 "error" 关键词全为 `error_count=0` / `errors_count=0` 字段名，非缺陷 |
| ② 完整探针窗 22:20–次日 07:05 | `_recheck_systemlog_scan.py --since "2026-11-11 22:20" --until "2026-11-12 07:05"` → in-window 34,525 行 | `ERROR` **1**：`23:14:08 pipeline DOWN -> restarting (restart #1 today, free mem 2481MB)` = guard 自愈拉起留痕（历史 11-09 轮同型），非缺陷；`CRITICAL` **0**；`INNER-FAILED/DEGRADED` **0/0** |

设计态留痕（每类最多 3 条样本，均非缺陷）：
`COPULA-RAMP` WARNING 5、`[O-35][TOPK-MARGIN]` 5、`[O-35][S-SWITCH]` 74 / O35-MARGIN 75、`PATTERN-SCAN` 1、
`FUSION-ARB`「硬契约校验失败 ⇒ fail-closed 回退锚」主链日志 5 次，翻归档 `logs/system.log.1/.2/.3` 分别 10/5/10 次 ⇒ 每轮常态（`src/core/fusion/weight_arbiter.py:1198` `VIOLATES_MIN_WEIGHT_FLOOR`、`:1224` `logger.warning(...)` 实测）、
PyTorch 导入失败 1、实验 `retired` 1、`[!] SHARPEN_DRIFT(sum p² 连续 7 期上升)` 1（历史 11-09/11-10 各 1 次，属 `[LAO]` 描述性收敛诊断，非告警）。

## 5 自愈层

| 项 | 实测 |
|---|---|
| 进程 | `pl5_guard.py` **pid 3824**、`pl5_keepalive.py` **pid 3552**，各 **1** 个（唯一）；`pl5_daily.py` / `auto_scheduler_v8` python 进程 **0** ⇒ `PIPELINE_ACTIVE=0` |
| `_recheck_selfheal_freshness.py` | **exit 2**（O-62 再现）：guard/keepalive 仍 2026-10-31 10:24 启动，早于 `src/core/utils/logger.py` / `alert_center.py` 改动；联合指纹在旧 guard 字节码里没有 ⇒ 唯一破局=外部重启（**红线，未获人工授权，不重启**）；defer 尾部静默 175s 属上界、阈值判据冻结 |
| `restart_cap.json` | `restart_day=2026-11-11`、`restart_count=1/6`、`corrupt_events=0`、`last_restart_at=23:14:08` ⇒ 23:01 翻转、**跨零点未翻** |
| defer 五字段 | 末条 23:11:13 含 `blocked=False` / `reason=pre-cycle audit running` / `lock_pid=19424` / `lock_age=1150.7s` / `defer_held=1555s`，齐 |
| 计划任务（PowerShell 逐项 `-TaskName/-TaskPath`） | **7 项**：`PL5_DailyCycle` Disabled / 267011（预期旧锚点）、`PL5_DataQualityGate` Ready 0、`PL5_ObservabilityCenter` Ready 0、`PL5_PreCycleAuditGate` Ready **0**、`PL5_PreLaunch_FreeMemory` Ready 0（仍 21:55，迁移待放行）、`WB_DataCycleSentinel` Ready 0、`WB_WorkflowSnapshot` Ready 0 |
| 启动口径 | 主链 23:14:08–23:14:09 由 guard 在审计 GATE_PASS 后拉起；**23:01 是 Disabled 旧锚点，非真实启动** |

## 6 审计门

| 项 | 实测 |
|---|---|
| `logs/pre_cycle_audit_exit.json` | `status=finished`、`exit_code=0`（GATE_PASS）、`mode=real`、`updated_at=23:13:55` |
| `results/pre_cycle_audit_20261111.md` | L5 `**放行判定**: GATE_PASS — 放行启动日循环`；P0 / P-SL / P1.1–P1.5 / P2.1 / P2.2 / P4 全 PASS；`ALL_SELFCHECK_PASS`；`RESULT: 41 PASS / 0 FAIL`；**一次通过无 pass1，连续 4 轮** |
| mtime 顺序 | md `23:13:52.083` / exit.json `23:13:55.949` 均 **早于** 主链 `23:14:09` |
| `rc=0 ≠ 真出数` | `reports/daily/daily_check_2026-11-11.md`：过程监控 **pass**（L25/L200）、PSI 五位置 all ok（wan .0153 / qian .0157 / bai .0101 / shi .0277 / ge .0124，L207）、「数据面体检:」`severity=ok rows=7775 gaps=0 dup=0 数字越界=0 缺失率=0.0000%`（L208）、Git 节 ⚠️ warn（27 个未提交，历史良性，L13/L44） |
| INCONCLUSIVE / FAIL | 两份报告均无 `INCONCLUSIVE`，无 `verdict==FAIL` ⇒ 无 DEBT 新增、无 BLOCK |
| BUG 模式 fail | **连续 6 轮**「16 个 BUG 模式 / 4 个文件语法错误」（11-08~11-11 四份 daily_check 计数恒 16）；根因 = 4 个 `src/app/tasks/*.py` 带 UTF-8 BOM，`daily_check.py:1298` 用 `read_text(encoding="utf-8")` 后 `ast.parse` 报 `U+FEFF`（`utf-8-sig` 下 AST 全 OK）+ 10 处 `except Exception: pass` + 2 处 `globals()`。**客户 §6 明确定性 DEBT 白名单历史常态（P3 WARN 不阻塞），非本轮新缺陷；属判据类，只登记** |
| `_recheck_edge_promote_gate.py` | `INSUFFICIENT_DATA`（1/30 条有效裁决、剔除 9 条回退污染）＝影子语料积累期，非缺陷 |
| `config/mechanism_events.json` | 2 条事件，真字段 `confidence` 全 **`suspected`**（不是 `status`；文档串里的 `confirmed` 字样不算）⇒ 无 confirmed 事件 |

## 7 修复护栏与闸门决策

### 7.1 闸门实测（客户 11-10 明令）

| 条件 | 实测 |
|---|---|
| `workflow_status=completed` | 是 |
| `tasks`(26) 全 completed | 是 |
| finalize `pending_or_failed=[]` | 是 |
| 无 pipeline 进程 | 是（`PIPELINE_ACTIVE=0`） |
| 距 21:55 / 23:01 充足缓冲 | 是（复检时点 06:2x–06:4x，缓冲 ≥14h） |
| 漂移 exit 0 | 是（起点与收尾均 0） |

⇒ **闸门全绿，具备修复资格**。

### 7.2 先根因后分级 → 本轮 0 代码修复

| 检出项 | 根因（查真源/写者/mtime/判据原文） | 分级 | 动作 |
|---|---|---|---|
| wan ΣP 0.8915 越上界 | SWB 窗口轮换，`enhanced_predictor.py:2594/:3358/:3367/:3621` 实测未漂移；恒等式与 `p_after_swb` 逐位吻合 | **判据/门限类**（O-132） | 只登记，不改 0.81–0.87、不实施 3 条候选 patch |
| pvoted `p_fwer=0.12344` / n=84 | 预注册单假设检验，样本量不足 | **判据/门限类** | 只登记，n<100 维持不立项 |
| daily_check「BUG 模式 fail」16 项 | BOM + 静默异常 + globals，连续 6 轮 | **DEBT 白名单** | 只登记；修 `daily_check.py` 扫描器编码 = 改判据，客户明令不改 |
| O-62 selfheal exit 2 | guard 字节码陈旧，唯一破局=外部重启 | **红线内** | 只登记，不重启 |
| FreeMemory 21:55→23:05 | `schtasks /change` 被安全黑名单拦截，未重试未绕过 | **红线内 / 待放行** | 只登记，XML 备份已在 `backups/20261110_081200_PreLaunch_FreeMemory_task.xml` |
| 口径② 唯一 ERROR | guard 自愈 `pipeline DOWN -> restarting` 留痕 | 设计态留痕 | 只登记 |
| FUSION-ARB 硬契约回退 | `weight_arbiter.py:1198/:1224` fail-closed 设计态，归档 .1/.2/.3 均有 | 设计态留痕 | 只登记 |
| 日志 22 行 GBK 混入（新，见 §8.4） | 子进程 stdout 继承 GBK 控制台，中文以 GBK 字节写入 UTF-8 日志流 | **首现展示/编码类**，未达「连续 ≥3 轮 + 只读影子证明」门槛 | 只登记根因 + 完整候选 patch（§8.4），**不实施** |
| 冻结锚点确定性误报（上轮 `fbdb5c3` 根治） | 本轮全量 pytest **0 failed**，`test_strict_scoring_anchor_freeze.py` **4 passed** | 已闭环 | 生产验真通过，无回归 |

按客户 §7「**真缺陷（确定性误报、文案违规、矛盾注释、触发器错配）才修**」+ §8「判据/门限/展示语义类改动不在复检轮仓促定稿」：本轮无满足「可实施真缺陷」的项 ⇒ **0 个 `.py` 改动、0 次备份/编译/ruff/定向修复、0 个工作树 commit**（除 §3.6 唯一例外），未触碰任何红线。

### 7.3 收尾验证

| 验证 | 结果 |
|---|---|
| `pytest tests/unit --basetemp <真实绝对路径>` | **2799 passed / 3 skipped / 287 warnings / 461.88s / EXIT=0**（与上轮 2799 持平，**零回归**）；`CODEBUDDY_SAFE_DELETE_BULK_THRESHOLD=100000` |
| 定向三锁 | `test_o59*` + `test_o81*` + `test_production_write_isolation.py` **72 passed**；`test_o59_archive_field_consistency.py` 六锁 **6 passed** |
| 六锁逐项 | I-001 措辞锁 **6** / 方向锁 **7** / delta0 基线 **4** / 冻结锚点新锁 **4** / OC 编码锁 **3** / 生产隔离总闸 **60** —— 全 passed |
| I-001 全库复扫 | 仅 3 处命中，全在 `test_iid_wording_source_lock.py:5/:88/:122` 自身的反向用例（豁免设计态），源码 0 违规 |
| `pre_deploy_smoke.py` | **exit 0** |
| ruff 对比 HEAD | 本轮 0 个 `.py` 改动 ⇒ 零新增 |
| 零写入哨兵 | `logs/` 内本次探针临时文件 0；窗口内新增文件全为系统自身产物（`data_quality.json` / `information_sentinel*.json` / `pvoted_single_hypothesis.json` / `cycle_cost_audit.json` / `learning_artifact_commit.json` / 常驻日志） |
| 成本（只认 `cycle_cost_audit.py --log` 的 `real_feature_engineering`） | `wall=8892s`；真特征工程 **1496.1s = 16.8%**（稳态 17–19%，本轮低 0.2–2.2pp，只记录不改门限）；⛔ `FEATURE_ENGINEERING 6739.7s/75.8%` 为训练整段标签，非特征工程 |
| A 类入库 | `c15516a`，HEAD 复核；`git remote -v` 复核恒空 |

## 8 观察项（只登记，不造新编号；§0/§1 最大 O-132）

| # | 项 | 本轮实测 | 动作 |
|---|---|---|---|
| ① | **O-132** ΣP 越上界 | 11-09 三位 → 11-10 两位 → 11-11 两位 → **本轮 1 位（wan .8915）**；恒等式 \|Δ\|≤6e-5、`p_after_swb` \|Δ\|≤5e-6；根因行号**未漂移**；基线真路径 `deliverables/engineering-assurance/baselines/predict-delta0.json`（**非** `baselines/`） | 只登记，不改门限、不实施 |
| ② | pvoted | `n=84 / p_fwer=0.12344`（上轮 83 / 0.083），`periods_needed=336` | n<100 维持不立项 |
| ③ | O-129 | 已关闭 | 未再查 |
| ④ | test_o59 六锁 | 定向三锁 **72** / 全量 **2799** / 冻结锚点新锁 **4** / 方向锁 7 / I-001 6 / delta0 4 / OC 编码 3 / 总闸 60 | 通过 |
| ⑤ | O-35 | C5 影子自检期号 **2026302**、`n_matched=5/5`、整体 **max\|Δp\|=0.0**、最薄 **shi `margin=0.000e+00`**（第 8/9 名精确并列 Δp=0，O-130 非缺陷）；2026301 非 C5 期最薄 shi 1.910e-03、2026300 非 C5 期最薄 qian 4.700e-04；**本轮出现 margin=0 并列位**（上轮无），但 `top_k` 5/5 全等、归档 maxdiff 0 ⇒ 无影响 | 只登记 |
| ⑥ | restart_day / 计划任务 | 23:01 翻转 cap **1/6**、跨零点未翻；7 任务齐（PreCycleAuditGate Result=0，连续 **4** 轮一次 GATE_PASS 无 pass1） | 通过 |
| ⑦ | A 类 commit | 只认 `models/` 显式 JSON，本轮 **`c15516a`**（4 JSON，未 push） | 通过 |
| ⑧ | Top-8 fused | **78 期 / 390 观测 / 298 命中 / p̂ 0.764103 / z=−1.7723 / 平均名次 5.5154 / MDE80 0.056746**；上轮窗口（终点 2026300）反算 77/76/75/74/73 期逐位精确复现，其中 **PREV77 = 293/385/0.761039/−1.9112/5.5299/0.057113 与 11-11 报告完全一致**；新增期 2026301 命中 5/5 故 +5 命中；平均名次右移差 0.0145 源于窗口右移 + 新增全中期，非统计结论变化。禁用「命中 X/5」下结论 | 只登记 |
| ⑨ | 哨兵 | `n=78`、主臂 LLR **−13.024**（上轮 −13.823）回升 **+0.799**；根因=新增期 2026301 命中 5/5 的单步 LLR 正向更新（`information_sentinel_history.jsonl` 序列 72→78 单调区间后单步反转），**非跳变**；σ 漂移疑似 ratio **0.7041** 属 `information_sentinel.py:113/:198/:279` 内置诊断 | 只观察，不宣称信号 |
| ⑩ | **O-62** | selfheal **exit 2** 再现（guard 3824 / keepalive 3552 仍 10-31 启动、未获人工授权） | 红线不重启 |

### 8.1 O-132 本轮详细取证

`ΣP` 越上界不是计算缺陷：归档 `fused_probs` 精确值算得 `wan 0.89150 = 1−0.05187−0.05663`，
`fusion_trace.p_after_swb` 五位逐位吻合（|Δ| ≤ 5e-6，远在归档硬门 1.5e-4 内）。
越界位随 `_apply_short_window_break_blend`（`enhanced_predictor.py:2594`）/ `swb_alpha_max`（`:3358`）/ `p_after_swb` 快照（`:3367`、`:3621`）窗口轮换 —— 四处均由 `sed -n` 第二命令实测，与 11-11 报告行号一致、未漂移。
按客户「判据/门限类改动不在复检轮仓促定稿」：**不改 0.81–0.87 门限、不实施 3 条候选 patch**。

### 8.2 Top-8 反算的窗口口径（trust-but-verify）

以「上轮窗口终点 = 2026300」反算，逐位复现 11-11 报告；本轮窗口终点 = 2026301（新增一期已对账）：

| 窗口 | 期数 | 观测 | 命中 | p̂ | z | 平均名次 | MDE80 |
|---|---|---|---|---|---|---|---|
| PREV73 | 73 | 365 | 279 | 0.764384 | −1.7011 | 5.5178 | 0.058657 |
| PREV74 | 74 | 370 | 284 | 0.767568 | −1.5596 | 5.4946 | 0.058259 |
| PREV75 | 75 | 375 | 285 | 0.760000 | −1.9365 | 5.5307 | 0.057869 |
| PREV76 | 76 | 380 | 289 | 0.760526 | −1.9237 | 5.5263 | 0.057487 |
| **PREV77** | **77** | **385** | **293** | **0.761039** | **−1.9112** | **5.5299** | **0.057113** |
| CUR77 | 77 | 385 | 294 | 0.763636 | −1.7838 | 5.5117 | 0.057113 |
| **CUR78** | **78** | **390** | **298** | **0.764103** | **−1.7723** | **5.5154** | **0.056746** |

`MDE80` 逐位精确复现（0.058657 / 0.058259 / 0.057869 / 0.057487 / 0.057113），`PREV77` 六项与上轮报告全等。
2026301 `actual={'wan':5,'qian':4,'bai':4,'shi':6,'ge':3}`、`hits.top8` 五位全 1 ⇒ 命中 +5、观测 +5。

### 8.3 本轮结论（禁当新缺陷）

1. **冻结锚点确定性误报真缺陷已持续闭环**（`fbdb5c3` + `3b709b4`）：本轮全量 pytest **0 failed**、冻结锚点新锁 4 passed，上轮 22 failed 未再现。
2. FUSION-ARB「硬契约校验失败 ⇒ fail-closed 回退锚」翻 `system.log` 及 `.1/.2/.3` 均常态设计态。
3. daily_check「BUG 模式 fail」连续 **6** 轮 DEBT 白名单；口径① 8 条 "error" 全是 `error_count=0` 字段名、口径② ERROR 1 条为 guard 自愈留痕 / CRITICAL 0。
4. `system_health overall=degraded degraded=['alerts_unhealthy']`、`state_registry missing=0`、产物台账 `orphan_or_absent`、`effective_config conflicts=3 warnings=4`（10-25~10-30 六轮同值）均历史良性。
5. `[!] SHARPEN_DRIFT(sum p² 连续 7 期上升)`：`oc_learning_artifacts_history.jsonl` 末段 `sum_p2` 连续 8 期上升（0.103917→0.104018，幅度 1e-4 量级，落在噪声带宽内），11-09/11-10 各出现 1 次 ⇒ 描述性收敛诊断，非告警、非信号。

### 8.4 新归因：本轮日志 22 行 GBK 字节混入 UTF-8 日志流（首现，只登记 + 候选 patch）

**现象**：`logs/daily_cycle_run_PROD_20261111.log` **L225446–L225474** 共 **22 行** UTF-8 strict 解码失败；GBK 解码后语义完整，例如：

```
L225446: [horizon_drift] 数据 N=7776 期 (2004001..2026301)
L225451: [horizon_drift] VERDICT: 未检测到可用信号: 多视界近因命中率均≈0.80 基线 ... 不构成可 exploit 的预测信号, 建议维持随机基线, 任何边缘须过 FDR 置换双门
L225453: OC 真实 apply 闭环离线巡检
L225470: 学习执行器总数 : 6
L225474: \u2139\ufe0f --apply 模式：双门通过者自动生效 ... [01:41:59] [INFO] ...
```

**根因链（查真源/写者/mtime）**：
- 写者① `src/core/adaptive/horizon_drift.py:469` 裸 `print(f"[horizon_drift] 数据 N=...")`（及 `:551/:555/:558/:559/:560`）。
- 写者② `scripts/run_oc_apply.py:153` `_emit()`；其 `:165-170` 的 `except UnicodeEncodeError` 回退**只对不可编码字符做 backslashreplace**（11-09 修 emoji 崩溃的方案），GBK 控制台下**可编码的中文仍原样以 GBK 字节写出**。
- 载体：`horizon_drift_sweep` / `oc_decision_sweep` 任务将子进程 stdout 合并进 UTF-8 主链日志流，未固定 `PYTHONIOENCODING=utf-8` + `PYTHONUTF8=1`（客户 §7 环境坑已列此纪律）。
- **历史对比**：11-04/05/07/08/09/10 六份 `.gz` 严格 GBK 行计数 **全 0**，`[horizon_drift]` print 输出 **0 行**、`OC 真实 apply` banner **0 行**；本轮首次出现 6 行 horizon print + 全套 OC banner ⇒ **本轮首现（1/3 轮），触发条件未稳定复现**。

**影响边界（已逐项实测，均未受影响）**：
`[LAO]` 行 UTF-8 strict 通过、无乱码（满足 §3.7 判据）；finalize / `✓ SUCCESS` 块 UTF-8 strict 通过；26/26 全终态；任务 17 `horizon_drift_sweep` 与任务 20 `oc_decision_sweep` 均 SUCCESS（L225573/L225574）；归档/邮件/统计/HTML/契约全部通过；口径① Traceback/ERROR/Exception 在该段 **0**。⇒ 纯日志可读性问题，不触碰任何判据或交付物。

**分级与动作**：客户 §8「判据/门限/展示语义类改动不在复检轮仓促定稿，只登记根因 + 候选 patch；连续 ≥3 轮复现且有只读影子证明才按真缺陷根治」⇒ **本轮只登记，不实施**；下轮若再现（2/3）继续只登记，第 3 轮复现且拿到只读影子证明后再按真缺陷根治并留反向用例。

**候选 patch（完整 diff，供下轮落地，本轮不执行）**

方案 A（推荐，零业务改动、覆盖全部写者）—— 在拉起子进程处固定编码环境变量：

```diff
--- a/src/app/auto_scheduler_v8.py
+++ b/src/app/auto_scheduler_v8.py
@@ def task_horizon_drift_sweep(self):   # 同法用于 task_oc_decision_sweep
     env = os.environ.copy()
+    # [复检 2026-11-12] 子进程 stdout 合并进 UTF-8 主链日志流；
+    # 不固定编码时 Windows GBK 控制台会把中文写成 GBK 字节 ⇒ 日志乱码。
+    env["PYTHONIOENCODING"] = "utf-8"
+    env["PYTHONUTF8"] = "1"
     ...
-    subprocess.run(cmd, ...)
+    subprocess.run(cmd, env=env, ...)
```

方案 B（只修 `scripts/run_oc_apply.py`，覆盖 OC banner，但不含 horizon_drift）：

```diff
--- a/scripts/run_oc_apply.py
+++ b/scripts/run_oc_apply.py
@@ def _emit(*args, **kwargs) -> None:
+    # 控制台可能是 GBK；统一按 UTF-8 写出，避免中文以 GBK 字节混入 UTF-8 日志流。
+    _force_stdout_utf8()
     try:
         _RAW_PRINT(*args, **kwargs)
     except UnicodeEncodeError:
```

```python
def _force_stdout_utf8() -> None:
    """幂等；仅在流可重配且当前非 UTF-8 时生效，不改任何业务逻辑/退出码/判据。"""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None and (getattr(stream, "encoding", "") or "").lower().replace("-", "") != "utf8":
            try:
                reconfigure(encoding="utf-8", errors="backslashreplace")
            except (OSError, ValueError, AttributeError):
                pass
```

方案 C（根治展示层，覆盖 horizon_drift）：把 `horizon_drift.py:469/:551/:555/:558/:559/:560` 的裸 `print` 换成 `logger.info`（走 UTF-8 文件 handler），或为其补同样的 `_force_stdout_utf8()`。

**验收用例（下轮实施时必须同时具备）**：
- 反向用例（证明未削判据）：构造纯 ASCII 控制台输出，断言 `_emit` 前后 `sys.stdout` 内容逐字不变、退出码/写盘/双门判据全等；断言 `horizon_drift` 的 `EDGE` / `PartA~C` 数值与 `VERDICT` 文案逐字未改。
- 正向用例（防误杀）：在 `encoding='gbk'` 的替身流上调用 `_emit("中文")`，断言写出字节为 UTF-8（`b'\\xe4\\xb8\\xad\\xe6\\x96\\x87'`）；断言含 emoji 时 `backslashreplace` 回退仍生效且不抛 `UnicodeEncodeError`（保住 11-09 修复）。
- 端到端：合成 tmp_path 日志流，跑一次任务级 stdout 合并，断言全文 `decode('utf-8','strict')` 通过、GBK 行计数 0。
- 静态锁：tokenize 剥注释 + AST 剥 docstring 后断言 `PYTHONIOENCODING` / `reconfigure(encoding="utf-8")` 仍在源码中，并补正向断言。

### 8.5 已登记未做（禁当新缺陷）

O-128c、O-126d、`ai_instruction_ledger` 三件套、guard 烧满配额、提交前 ruff 守门缺口、O-132 判据重定稿、O-62 授权重启、FreeMemory 触发时间迁移（21:55 → **23:05**，`schtasks /change` 被安全黑名单拦截未绕过，XML 备份 `backups/20261110_081200_PreLaunch_FreeMemory_task.xml`，**勿再照搬 22:50**）。

## 9 收尾

- 报告入库：`deliverables/engineering-assurance/recheck-pl5-daily-cycle-2026-11-12.md`；同源副本 `logs/recheck_2026302_20261112.md`。
- 引用的 `file:line` 全部由 `sed -n` / `grep -n` 第二命令实测，未用 diff hunk 起点推算：
  `enhanced_predictor.py:2594/:3358/:3367/:3621`、`src/core/fusion/weight_arbiter.py:1198/:1224`、
  `scripts/_recheck_model_layer_state.py:37/:47/:134`、`scripts/information_sentinel.py:113/:198/:279`、
  `scripts/pre_cycle_deep_audit.py:354/:370`、`scripts/daily_check.py:232/:1298/:1299/:1302/:1322`、
  `src/core/adaptive/horizon_drift.py:469`、`scripts/run_oc_apply.py:153/:165/:168`、
  `results/pre_cycle_audit_20261111.md:5`、`reports/daily/daily_check_2026-11-11.md:13/:20/:25/:133/:139-142/:200/:208`。
- 提示词按 §9 只重写 prompt，机械回读校验 1–9 条结构与第 7 条授权/红线原文仍在，清单 10 条、净增 ≤500 字。
