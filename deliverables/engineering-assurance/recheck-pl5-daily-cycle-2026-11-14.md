# PL5 日循环复检报告 — 2026-11-14（目标期号 2026304）

> 执行：MVP开发专家团 / 大湾区靓仔（项目总监），全自动化无人值守 06:20 轮
> 仓库 `F:/PL5`｜分支 `fix/dtz-stage1-nonhotpath`（实测，非 master）｜`git remote -v` 恒空、未 push
> 本轮日志 `logs/daily_cycle_run_PROD_20261113.log`（170895 行，单轮）
> 数据末尾期号 2026303 / 预测目标期号 2026304

## 结论速览

🟢 **通过（有条件）** —— 26/26 全终态、产出齐全、审计**一次 GATE_PASS（连续 6 轮）**、0 崩溃、0 回归；
**0 代码修复 / 0 生产 .py 改动**（§7 闸门 6 项全绿，但检出项全部落在「判据门限类 / 红线内 / 展示语义类 / 外部污染」⇒ 只登记）；
A 类学习产物入库 `cbe4486`（4 JSON，未 push）；10 项观察项只登记。

| 维度 | 结果 |
|---|---|
| 主链 | 23:12:40 → 01:22:57，wall 7817s（2.17h，带内 7500–9000s）；BANNER=1、banner×start_time 差 1.1s |
| 终态 | `workflow_status=completed`、`tasks`(26) 全 completed、finalize `pending_or_failed=[]`、Z/W=0/0、INNER 0/0 |
| 漂移 | 起点 / 收尾 `_recheck_worktree_drift.py --launch "2026-11-13 23:12"` 均 **exit 0**；31 个 M 全 JSON、生产 .py 0 |
| 审计 | `exit.json` finished/0、`results/` GATE_PASS、md mtime 23:12:31 早于主链 23:12:41 |
| 回归 | 全量 `pytest tests/unit` **2846 passed / 3 skipped / EXIT=0**（较上轮 +47，零回归）；定向六锁 96；smoke exit 0 |
| 零写入 | `logs/` 内本次探针临时文件 0（输出全走 `%TEMP%` / `F:/PL5/.tmp/`）；总闸干净窗口硬失败 0 |

---

## 0 前置自检

| 项 | 实测 | 判定 |
|---|---|---|
| 分支 / remote | `fix/dtz-stage1-nonhotpath`；`git remote -v` 空 | ✅ |
| `git log -3` | `6921c48` 11-13 16:51 lint / `bc2f4d5` 15:15 台账 / `1eb1ad8` 14:10 oplock | ✅ |
| drift | `--launch "2026-11-13 23:12"` 真实退出码 **0**（独立捕获，未经管道）；已跟踪 31 全 JSON、.py 0、未跟踪 0、无「已进入生产」 | ✅ |
| banner 切轮 | `PL5 V10.3 自动调度器` 计数 **1**（L2 23:12:40）；`workflow_state.start_time=2026-11-13T23:12:41.100837+08:00` ⇒ 差 **1.1s** ≪120s | ✅ |
| 并行会话 | `git status -s` 31 个 M 全 `config/`+`models/` JSON，mtime 均本轮主链自写；无生产 .py 改动 | ✅ |

## 1 主链终态

- `logs/workflow_state.json`：`workflow_status=completed`、`start_time=2026-11-13T23:12:41+08:00`、`end_time=2026-11-14T01:22:57+08:00`、`tasks` dict **26 / 26 completed**（`non-completed={}`）。
- 四段式末段（L170856–170894）`26/26 完成 … 失败 0 / 依赖阻断 0` ⇒ **Z=0 / W=0**；`scheduler_v8_status.json` `last_run_success=true`、`last_run_success_count=26`。
- `INNER-FAILED=0` / `INNER-DEGRADED=0`（口径①②双检）。
- `logs/cycle_invariants.json`：`generated_at=2026-11-14T01:22:55.580608+08:00`、`passed=True`、`failed_checks=[]`、6 项 checks 全 True；`workflow_terminal` 的 detail 含 `excluded_self=observability_center_sweep`（影子证明按 generated_at 时刻取，正确）。
- 日志头部无昨日已闭环轮 finalize failed 残留；finalize 行 01:22:57 唯一。

## 2 产出齐全性

`prediction_archive.json` 目标期号 **2026304** 条目在（`predicted_at=2026-11-14T01:20:28`、`archived_at=01:22:13`、`source=precomputed_reuse`）。

| 位 | top_k（=argsort(-fused_probs)[:8]） | ΣP | 判据 0.81–0.87 | 归档 maxdiff | p_after_swb / p_final 逐位 |
|---|---|---|---|---|---|
| wan | `[4,2,6,0,3,5,8,1]` 精确一致 | 0.8522 | IN | 0（PASS） | ≤5e-6 |
| qian | `[7,8,4,3,5,6,2,9]` 精确一致 | 0.8570 | IN | 0（PASS） | ≤5e-6 |
| bai | `[3,4,2,5,8,9,1,7]` 精确一致 | 0.8559 | IN | 0（PASS） | ≤4e-6 |
| **shi** | `[8,5,6,9,4,3,2,7]` 精确一致 | **0.8705** | **越上界 0.0005** | 0（PASS） | ≤5e-6 |
| ge | `[2,3,7,4,6,5,1,9]` 精确一致 | 0.8697 | IN | 0（PASS） | ≤5e-6 |

- 五位 `exact_argsort=True`；归档比对 `probabilities[i] vs round(fused_probs[top_k[i]],4)` **maxdiff=0**（硬门 1.5e-4 PASS）。
- ΣP 恒等式 `1 − p_min1 − p_min2` 逐位吻合（|Δ|≤1.4e-4，纯舍入量级）；O-130 并列位：wan 第 8/9 位 `Δp=0.000e+00`、qian/bai 各 1 对并列 ⇒ 互换非缺陷，**判「top_k 不一致」前已量 Δp**。
- 邮件 HTML 真路径 `data/archive/reports/email_2026304.html`（43693B）：「覆盖保证说明」1 处、`<section>=5 / </section>=5`、`<div>=232 / </div>=232`、footer 无 `datetime/None/{{` 残留。
- 邮件双证据：`system.log`「✓ 邮件发送成功」=1 >0 且 `logs/email_send_lock.json={"period":"2026304","status":"sent"}`。
- 契约真源 `models/enhanced_predictor_v10.pkl` 顶层 `feature_cols` = **171**；`scripts/_recheck_model_layer_state.py` exit 0（`archive_top8_sum min .8522 / max .8705 / band [0.81,0.87]`，方向词由 `_sp_direction()` 动态给出）。
- `data/archive/fusion_trace.jsonl` 本轮 **+5 行**（`period` 为**数字型** 2026304，非字符串 grep）；总 125 行。

## 3 数据新鲜度与探针组

| 项 | 结果 | 判定 |
|---|---|---|
| 配对串 | L170324/170443/170539「截止期号 2026303，预测目标期 2026304，特征 171」差恰 **1** | ✅ |
| 归档连续性 | exit 1（常态）：断号恒 **5** 期 `[2026190,2026202,2026203,2026224,2026233]` 未增加、落后=无、台账最新 2026304 | ✅ |
| 3.5 哨兵 | `n=80 σ̂=0.008358 期均 p_actual=0.099993 主臂 H1=0.105 LLR=−14.354 NO_INFORMATION BF01≈22.1`，**exit 0**；只报主臂、未宣称信号 | ✅ |
| 3.6 A 类 commit | 闸门全绿→ `scripts/commit_learning_artifacts.py --apply` 入库 **`cbe4486`**（4 JSON：best_feature_config / best_hyperparams / data_version / strategy_combo_weights），`commit -F`、未 push | ✅ |
| 3.7 任务22 | 【任务22】1 次、`[LAO] 采集 A=5(有效 5) B=27 M=2 period=2026303` 无乱码；history 27 行每轮 +1，`ts=2026-11-14T01:22:41` 在本轮窗口 | ✅ |
| 3.8 pvoted | `n=86 / p_fwer=0.15944 / periods_needed=413 / 未达门`（上轮 85 / 0.16619）；n<100 维持不立项 | ✅ |
| 3.9 dq | `data_quality_gate.py` exit 0；`logs/data_quality.json` `severity=ok / reasons=[]` | ✅ |

## 4 错误扫描（两口径不混）

| 口径 | Traceback | ERROR | CRITICAL | 裸 except(AST) | 备注 |
|---|---|---|---|---|---|
| ① 本轮主链日志（单轮全文件） | 0 | 0 | 0 | 0（`src/` 全库 AST 扫描） | 8 条 "error" 串全是 `error_count=0` / `errors_count=0` 字段名 |
| ② 完整探针窗 22:20–07:05 | — | **0** | 0 | — | WARNING 28、INNER 0/0；窗口内 34038 行 |

- 设计态留痕非缺陷：口径② `[FUSION-ARB] 硬契约校验失败(['VIOLATES_MIN_WEIGHT_FLOOR']) ⇒ fail-closed 回退锚`（`weight_arbiter.py:1198` / `:1224` 实测）、`[O-15][TOPK-MARGIN] thin margin` 5、`[O-23][COPULA-RAMP]` 5、`[O-35][S-SWITCH]` 74、`[O-29][PATTERN-SCAN]` 1。
- 严格 UTF-8：本轮日志 170895 行 strict 解码失败 **0**、`U+FFFD=0`、`锟斤拷=0`。

## 5 自愈层与计划任务

- guard `PID 3824` / keepalive `PID 3552` **存活且唯一**；pipeline 主链进程 **0**（psutil cmdline 匹配 `pl5_daily.py` / `auto_scheduler_v8`，排除 `--task/--wake-only/--status`）。
- `_recheck_selfheal_freshness.py` **exit 2 = O-62 再现**（两进程仍 10-31 10:24 启动，晚于它们的 `logger.py` 改动；红线内，不重启）。
- `logs/restart_cap.json`：`restart_day=2026-11-13 / restart_count=1 / corrupt_events=0 / last_restart_at=23:12:39` ⇒ 23:01 翻转、跨零点未翻。
- defer 日志五字段齐：`blocked=False reason=pre-cycle audit running valid_until=- lock_pid=276 lock_age=1170.3s defer_held=1553s`。
- 7 项计划任务（独立 PowerShell，`Get-ScheduledTaskInfo` 逐项 -TaskName/-TaskPath）：

| 任务 | State | LastRun | Result |
|---|---|---|---|
| PL5_DailyCycle | Disabled | 1999/11/30 | 267011（预期） |
| PL5_DataQualityGate | Ready | 2026/11/14 06:25:25 | 0 |
| PL5_ObservabilityCenter | Ready | 2026/11/13 07:05:05 | 0 |
| **PL5_PreCycleAuditGate** | Ready | 2026/11/13 22:45:45 | **0** |
| PL5_PreLaunch_FreeMemory | Ready | 2026/11/13 21:55:55 | 0 |
| WB_DataCycleSentinel | Ready | 2026/11/14 06:24:24 | 0 |
| WB_WorkflowSnapshot | Ready | 2026/11/13 21:50:50 | 0 |

主链真实启动由 guard 在 GATE_PASS 后 23:12 拉起（23:01 为 Disabled 旧锚点）。

## 6 审计门

- `logs/pre_cycle_audit_exit.json`：`status=finished / exit_code=0 / mode=real / updated_at=2026-11-13T23:12:32`；`results/pre_cycle_audit_20261113.md` L5「**放行判定: GATE_PASS — 放行启动日循环**」，md mtime 23:12:31 **早于主链 23:12:41**；一次通过、无 pass1 / RVR（连续 6 轮）。
- `reports/daily/daily_check_2026-11-13.md`：L14–21 过程监控 6 项全 ✅pass（含 Pytest 收集 3221 / 通过 3217 / 失败 0）；L25 / L203 **过程监控 ✅pass** `process_status=normal 数据审计违规=0`；**PSI 五位置全 ok**（wan .0153 / qian .0167 / bai .0097 / shi .0273 / ge .0128）；L211「**数据面体检: severity=ok rows=7777 gaps=0 dup=0 数字越界=0 缺失率=0.0000%**」；L44 `## Git 健康检查` 节在。
- L20/L136「BUG 模式检测 ❌fail（335 文件 / 16 个 / 4 个语法错误）」= **连续 8 轮 DEBT 白名单**（根因 `src/app/tasks/*.py` 带 BOM，`scripts/daily_check.py:143` 以 utf-8 读取后 ast.parse 报 U+FEFF），P3 WARN 不阻塞，非本轮新缺陷。`INCONCLUSIVE` 出现 0 次。
- `scripts/_recheck_edge_promote_gate.py` → `INSUFFICIENT_DATA`（config edge_promote=False，剔除 9 条回退污染裁决后有效 1/30，影子语料积累期，非缺陷）。
- `config/mechanism_events.json` 2 条事件 `confidence` 集合 `{'suspected'}`，**confirmed 事件 0**（按事件本身判定，非 schema 文档串）。

## 7 修复护栏判定

**硬闸门 6 项实测全绿**：`workflow_status=completed` ✅ + `tasks`(26) 全 completed ✅ + finalize `pending_or_failed=[]` ✅ + 无 pipeline 进程 ✅ + 距 21:55/23:01 缓冲 ≥14h ✅ + drift exit 0 ✅。

| 检出项 | 根因取证 | 分级 | 动作 |
|---|---|---|---|
| ΣP shi 0.8705 越上界（O-132） | 恒等式 / `p_after_swb` / `p_final` 逐位吻合；越界位随 SWB 窗口轮换 | **判据/门限类** | 只登记，不改门限、不实施 |
| O-132 根因行号漂移 | 历史 `:2594/:3358/:3367/:3621` → 实测 `:2595/:3359/:3368/:3660`；`git diff --numstat` 空（与 HEAD 一致）；`git log` = `1602a8b` 11-13 14:07「行号契约校准」在本轮主链前插入代码 | **仅报告引用**，非生产缺陷 | 只登记，不修 |
| O-8 零写入哨兵 1 项硬失败 | `logs/learning_artifact_commit.json 1392→1446`，mtime `06:30:24.641609` = §3.6 入库时刻；写者 `scripts/commit_learning_artifacts.py:172` `--json-out`；**全量 pytest 后台窗口内并行 A 类 commit 造成** | **外部并发污染** | 干净窗口重跑总闸 **66 passed / 硬失败 0 / EXIT=0** ⇒ 非测试写生产、非缺陷 |
| O-62 selfheal exit 2 | guard/keepalive 字节码陈旧 | **红线内**（重启 guard 须人工授权） | 只登记 |
| BUG 模式 fail | BOM + utf-8 读取（DEBT 白名单，连续 8 轮） | 历史常态 | 只登记 |
| GBK 混入 | 本轮 0 行，连续 2 轮未复现 | 展示语义类，未达 ≥3 轮 | 只登记，不实施 3 条候选 patch、不造新号 |

⇒ **无「确定性误报 / 文案违规 / 矛盾注释 / 触发器错配」类真缺陷** ⇒ 本轮 **0 代码修复、0 生产 .py 改动、无 diff**。
验证链：`pre_deploy_smoke.py` exit 0；定向六锁 96 passed；总闸干净窗口 66 passed；全量 2846 passed / 3 skipped / EXIT=0；零写入哨兵 0；收尾 drift exit 0。

## 8 观察项（只登记，不造新编号；§0/§1 最大 O-132）

| # | 项 | 本轮实测 | 动作 |
|---|---|---|---|
| ① | **O-132** ΣP 越上界 | 11-09 三位→11-10 两位→11-11 两位→11-12 wan→11-13 qian .8866→**11-14 shi .8705**（保持 1 位越、越界位轮换）；恒等式 \|Δ\|≤1.4e-4、`p_after_swb`/`p_final` \|Δ\|≤5e-6；**根因行号本轮漂移**（详见 §7）；3 条候选 patch 沿用；基线真路径 `deliverables/engineering-assurance/baselines/predict-delta0.json` | 只登记，不改门限、不实施 |
| ② | pvoted | `n=86 / p_fwer=0.15944`（上轮 85 / 0.16619），`periods_needed=413` | n<100 维持不立项 |
| ③ | O-129 | 已关闭 | 未再查 |
| ④ | test_o59 六锁 | 定向六锁 **96 passed** / 全量 **2846** / 总闸干净窗口 **66**（硬失败 0）/ 冻结锚点 4 / 方向锁 7 / I-001 6 / delta0 4 / OC 编码 3 全 passed | 通过 |
| ⑤ | O-35 | C5 期 **2026304**、`n_matched=5/5`、整体 **max\|Δp\|=0.0**、最薄 **wan margin=0.000e+00**（精确并列 Δp=0，O-130 非缺陷）；2026303 非 C5 最薄 wan 4.700e-04、2026302 非 C5 最薄 shi 0.000e+00 | 只登记 |
| ⑥ | restart / 计划任务 | 23:01 翻转 cap **1/6**、跨零点未翻；7 任务齐（PreCycleAuditGate Result=0，连续 **6** 轮一次 GATE_PASS 无 pass1） | 通过 |
| ⑦ | A 类 commit | 只认 `models/` 显式 JSON，本轮 **`cbe4486`**（4 JSON，未 push） | 通过 |
| ⑧ | Top-8 fused | **80 期 / 400 观测 / 307 命中 / p̂ 0.767500 / z=−1.6250 / 平均名次 5.5300 / MDE80 0.056032**；CUR79 = 303/395/0.767089/−1.6353/5.5215/0.056385 **逐位精确复现**；新增期 2026303 命中 **4/5**（bai=6 未命中）故 +4 | 只登记，禁用「命中 X/5」下结论 |
| ⑨ | 哨兵 | `n=80`、主臂 LLR **−14.354**（上轮 −13.780）**变化 −0.5742**；精确归因见 §8.3 ⇒ 单步负向更新、非跳变；σ ratio **0.6694 / suspected=False** 属 `information_sentinel.py:113/:198/:279` 内置诊断 | 只观察，不宣称信号 |
| ⑩ | **O-62** | selfheal **exit 2** 再现（guard 3824 / keepalive 3552 仍 10-31 启动、未获人工授权） | 红线不重启 |

### 8.1 O-132 详细取证与行号漂移

`ΣP` 越上界不是计算缺陷：`shi 0.8705 = 1 − p_min1 − p_min2`，越界位随
`_apply_short_window_break_blend` / `swb_alpha_max` / `p_after_swb` 快照窗口轮换。
四处行号本轮由 `1602a8b`（11-13 14:07「行号契约校准」）平移，实测：
`enhanced_predictor.py:2595`（def）/ `:3359`（swb_alpha_max 读取）/ `:3368`（`_snap_after_swb`）/ `:3660`（`p_after_swb` 落 trace）。
`git diff --numstat -- src/core/models/enhanced_predictor.py` 为空 ⇒ 与 HEAD 一致、非未提交漂移；
旧行号仅对 11-13 及之前报告有效，**下轮引用须用本轮实测值**。按客户「判据/门限类改动不在复检轮仓促定稿」：不改 0.81–0.87 门限、不实施 3 条候选 patch。

### 8.2 Top-8 反算窗口口径（trust-but-verify）

固定起点 **2026222** 累积窗口；上轮窗口终点 2026302 反算：

| 窗口 | 期数 | 观测 | 命中 | p̂ | z | 平均名次 | MDE80 |
|---|---|---|---|---|---|---|---|
| PREV77 | 77 | 385 | 293 | 0.761039 | −1.9112 | 5.5299 | 0.057113 |
| **CUR79（上轮）** | **79** | **395** | **303** | **0.767089** | **−1.6353** | **5.5215** | **0.056385** |
| **CUR80（本轮）** | **80** | **400** | **307** | **0.767500** | **−1.6250** | **5.5300** | **0.056032** |

CUR79 六项与 11-13 报告 **逐位全等**。2026303 `actual={'wan':2,'qian':8,'bai':6,'shi':7,'ge':2}`，
`bai=6` 不在 top_k ⇒ 命中 +4、观测 +5。名次右移 0.0085、z 上移 0.0103 均源于窗口右移，不构成统计结论变化。

### 8.3 哨兵 LLR 变化的精确归因（禁用「命中 X/5」下结论）

哨兵统计量 `p_actual = 归一化 fused_probs 落在真实开奖号上的概率`（`information_sentinel.py:101-104`），**不是 top-8 命中数**：

| 期 | p_actual 期均 | H1/H0 中点 0.1025 | 单步 LLR | top8 命中 |
|---|---|---|---|---|
| 2026302（上轮） | 0.091995 | 低于 | −0.7439 | 5/5 |
| **2026303（本轮）** | **0.096516** | **低于** | **−0.4283** | **4/5** |

本轮新增期五位 `p_actual=[0.124109, 0.0835, 0.084209, 0.1012, 0.08956]`，期均 0.096516 < 0.1025；
理论单位置单步 `((mu1−mu0)/σ²)·(p_actual−中点) = −0.4283`，与 `primary_arm.trajectory` 末步增量
`−14.3542 − (−13.9259) = −0.4283` **精确吻合**；主臂总量 −13.780 → −14.354（−0.5742）另含 σ̂ 重估对历史步的轻微重算。
末 6 步 `[-12.7191, -13.0776, -13.8223, -13.1741, -13.9259, -14.3542]`，方向持续负向、**非跳变**。
verdict 仍 `NO_INFORMATION`、BF01≈22.1、触界期 3；不宣称发现信号、不立项。

### 8.4 GBK 混入：连续 2 轮未复现，继续只登记

| 项 | 11-12（首现 1/3） | 11-13 | **11-14（本轮）** |
|---|---|---|---|
| 严格 UTF-8 解码失败行 | 22（L225446–225474） | 0（193094 行全通过） | **0（170895 行全通过）** |
| U+FFFD / 锟斤拷 | — | 0 / 0 | **0 / 0** |

写者链 `horizon_drift.py:469` + `run_oc_apply.py:153/:165-170` 实测仍在且未改动 ⇒ 触发条件未稳定、
连续复现计数回落至 0。按 §8「展示语义类不在复检轮定稿、连续 ≥3 轮 + 只读影子证明才根治」
**继续只登记、不实施 3 条候选 patch、不造新号**；⛔ 不得把「本轮 0 行」误读成「已修复」。
完整候选 patch + 验收用例见 11-12 报告 §8.4。

### 8.5 本轮结论（禁当新缺陷）

- 上轮冻结锚点真缺陷 `fbdb5c3` 持续闭环（全量 0 failed / 新锁 4 passed）。
- FUSION-ARB 硬契约回退（`weight_arbiter.py:1198/:1224`）、TOPK-MARGIN / COPULA-RAMP / O35-MARGIN 均为每轮常态设计态留痕。
- daily_check「BUG 模式 fail」连续 **8** 轮 DEBT 白名单；口径① 8 条 "error" 全是 `error_count=0` 字段名、口径② ERROR **0** / CRITICAL 0。
- `system_health overall=degraded / alerts_unhealthy`、`effective_config conflicts=3 warnings=4` 属历史良性。
- **O-8 零写入哨兵 1 项硬失败 = 本次复检自身操作的外部并发污染**（§7 已证），非测试写生产；下轮应将 A 类 commit 与全量 pytest 错峰执行以免误报。
- 本轮不造新编号（§0/§1 最大 O-132）。

### 8.6 历史闭环 / 已登记未做（照抄口径，勿当待办）

历史闭环：`428cfc1` + `05c8d29` + `6200668`（11-10 五项遗留）、`cdaabee`（FreeMemory **定稿 23:05**，否决 22:50；任务仍 21:55，XML `backups/20261110_081200_PreLaunch_FreeMemory_task.xml`，放行后 `/st 23:05:00`，回滚 21:55:00，勿再照搬 22:50）。
已登记未做（禁当新缺陷）：O-128c、O-126d、ai_instruction_ledger 三件套、guard 烧满配额、提交前 ruff 守门缺口、O-132 判据重定稿、O-62 授权重启、FreeMemory 触发时间迁移（待放行）。

## 9 收尾

- 报告：本文 `deliverables/engineering-assurance/recheck-pl5-daily-cycle-2026-11-14.md`；副本 `logs/recheck_2026304_20261114.md`（同源）。
- 所有 `file:line` 均由 `grep -n` / `sed -n` 第二命令实测（§7 归因链、§8.1 行号、§8.5 写者）。
- `automation_update` 只重写 prompt（清单 10 条、净增 ≤500 字、1–9 条结构与第 7 条授权/红线回读在位），status/rrule/cwds 未变。
- 成本口径：`cycle_cost_audit.py --log` 的 `real_feature_engineering` = **1490.0s / 19.1%**（稳态 17–19% 上沿，只记录）；
  ⛔ `FEATURE_ENGINEERING 5850.1s / 74.8%` 是「训练 6 模型×5 位置」整段标签，非特征工程。
