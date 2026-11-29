# PL5 日循环复检报告 — 2026-11-24（目标期号 2026314）

> 复检时间：2026-11-24 06:20–06:35 CST｜本轮日志：`logs/daily_cycle_run_PROD_20261123.log`（170133 行，单 banner 23:16:26）｜数据末行 2026313 → 目标 2026314（差 1）
> 分支 `fix/dtz-stage1-nonhotpath`（remote 恒空，未 push）｜HEAD 起点 `eb220a2`，收尾 `14a9699`
> 结论：🟢 **通过（有条件）** — 29/29 全终态、产出齐全、审计 GATE_PASS（连续 13 轮）、0 崩溃、0 回归；**0 代码修复**。

## 0 前置自检

| 项 | 实测 | 判定 |
|---|---|---|
| 分支/remote | `fix/dtz-stage1-nonhotpath`；`git remote -v` 空 | ✅ |
| git log -3（起点） | `eb220a2` A 类入库 / `2bf4208` O-116 flaky / `56aa404` fix(supervisor) | ✅ |
| 漂移检测（launch 23:16） | **exit 0**；31 M（.py 0，生产 .py 0）、14 未跟踪、+51540/−30747；已进入生产=否 | ✅ |
| banner × start_time | 日志 23:16:26 banner；workflow_state start_time 23:16:27.5（差 ~1s）；单 banner 无多轮 | ✅ |

## 1 主链终态

| 项 | 实测 | 判定 |
|---|---|---|
| workflow_state.tasks | dict **29** 个（含新增 `observability_center_sweep`），全 completed，not_completed=[] | ✅ |
| workflow_status | completed；finalize `pending_or_failed=[]`；retry 全 0 | ✅ |
| 四段式末段 | `29/29 完成，耗时 7831.3s`，29 个 ✓ 全 SUCCESS，失败 0/依赖阻断 0 | ✅ |
| wall | 23:16:27 → 01:26:58 = **7831.3s**（7500–9000 带内） | ✅ |
| INNER-FAILED/DEGRADED | 0 / 0；无 Z/W blocked 提示 | ✅ |
| cycle_invariants | generated_at 01:26:58.35、passed=True、failed=[]（6 项，含 workflow_terminal excluded_self） | ✅ |

## 2 产出齐全性

| 项 | 实测 | 判定 |
|---|---|---|
| prediction_archive | 含 2026314；predicted_at 01:24:20、archived_at 01:26:06；5 位 predictions；reconciled=False（未开奖） | ✅ |
| top_k 校验 | wan/qian/bai/shi/ge **5/5 精确=argsort**；归档 probabilities maxdiff=**0**；p8−p9 最小 0.00476 | ✅ |
| ΣP（8 号概率和） | wan .8518 / qian .8726 / bai .8666 / shi .8645 / ge .8647（全在 0.81–0.87 带内） | ✅ |
| 契约 feature_cols | `enhanced_predictor_v10.pkl` 顶层 **171** 列 | ✅ |
| _recheck_model_layer_state | exit 0；trace rows_after_config=155；archive_top8_sum band[0.81,0.87] | ✅ |
| fusion_trace.jsonl | 每期 +5（数字型期号）；2026311–2026314 各 5 行 | ✅ |
| 邮件 HTML | `data/archive/reports/email_2026314.html` 39773B；section 5/5、div 202/202、覆盖保证说明 1、footer 残留 0 | ✅ |
| 邮件双证据 | system.log「✓ 邮件发送成功」5 条；email_send_lock.json status=sent period=2026314 | ✅ |

**O-132**：本轮 **5 位 ΣP 全落带内**（.8518–.8726，上轮 wan .8924+qian .8787 两位越）。恒等式/p_after_swb |Δ|=0；根因行号 grep 实测 `enhanced_predictor.py:3381`(_snap_after_swb) / `:3673`(trace) / `:3548`(展示 probabilities)，**未漂移**。不改门限、不实施。

## 3 数据新鲜度与统计探针

| 项 | 实测 | 判定 |
|---|---|---|
| 配对串 | 截止 2026313 / 目标 2026314，差恰 1 | ✅ |
| 归档连续性 | exit 1（常态）；断号恒 5 期 [2026190/2026202/2026203/2026224/2026233] 未增加、落后=无 | ✅ |
| 信息哨兵 | n=**90**（+1），σ̂=0.008158，期均 p_actual=0.100258，主臂 LLR(H1=.105)=**−15.161** NO_INFORMATION，BF01≈22.9，触界期 3，alert=False | 非信号 |
| pvoted | n=**96** / p_fwer=**0.14919** / periods_needed=412 / best=fused_only | n<100 不立项 |
| data_quality_gate | exit 0；severity=ok reasons=[] | ✅ |
| 任务22 | 日志【任务22】；history 37 行、末行 ts=2026-11-24T01:26:37（本轮窗口内）、period 2026313；[LAO] 无乱码 | ✅ |

**哨兵 LLR 变化**：−15.876 → −15.161，变化 **+0.715**（跨 1 期，新增 2026313 + σ̂ 0.008129→0.008158 全序列重算）。σ suspected=True（drift_ratio 0.6519）属内置诊断、alert=False、不占 α，非信号非缺陷。只报主臂，未做多重比较不宣称发现信号。

**统计口径复算（禁「命中 X/5」下结论，可比期 = 有 fused+有开奖；纯标准库只读脚本复算，口径逐位精确复现上轮）**：

| 窗口 | 实测 | 归因 / 复现 |
|---|---|---|
| 上轮全部可比期（end2026312） | 2026222–2026312 / 89 期 / 445 观测 / 344 命中 / p̂=0.773034 / z=−1.4221 / 名次 5.5079 / MDE80=0.053123 | 与上轮报告逐位精确复现 ✅ |
| 上轮末 85 期（end2026312） | 425 / 330 / p̂0.776471 / z−1.2127 / rank5.4965 / MDE80 0.054359 | 复现 ✅ |
| **本轮全部可比期（end2026313）** | 2026222–2026313 / **90 期 / 450 观测 / 348 命中 / p̂=0.773333 / z=−1.4142 / 名次 5.5000 / MDE80=0.052827** | +1 期 5 观测 +4 命中；结论不变（与 i.i.d. 不可区分） |
| 本轮末 85 期（end2026313） | 2026228–2026313 / 425 / 329 / p̂0.774118 / z−1.3339 / rank5.4941 / MDE80 0.054359 | 同窗滑 1 期 |

| O-35 | C5 影子自检期 **2026314**、5 位 max\|Δp\|=**0.0**（双推理逐位一致）；最薄 **bai margin=4.270e-03** | n_matched=5/5 |

## 4 错误扫描（两口径不可混）

| 口径 | 实测 | 判定 |
|---|---|---|
| ①主链日志（单 banner 切轮后） | Traceback 0 / CRITICAL 0 / [ERROR] 0 / bare except 0 / INNER 0/0 | ✅ |
| ②完整探针窗 22:20–07:05 | ERROR **0** / CRITICAL **0** / INNER 0/0；WARNING 28（agent_framework 可选依赖回退、C++ 核心未编译回退） | ✅ |
| 设计态留痕 | FUSION-ARB 硬契约回退常态化（`src/core/fusion/weight_arbiter.py:1356` 实测）/ COPULA-RAMP 5 / TOPK-MARGIN 5 / O35-MARGIN 75 / SSWITCH 74 | 非缺陷 |

## 5 自愈层 / 计划任务

| 项 | 实测 | 判定 |
|---|---|---|
| guard/keepalive 唯一性（独立参数 .py 结尾精确匹配） | guard pid 3824 ×1 / keepalive pid 3552 ×1 | ✅ |
| _recheck_selfheal_freshness | **exit 2**（O-62 再现）：guard/keepalive 仍 10-31 启动，早于 `alert_center.py`/`logger.py` 改动 | 红线不重启，只登记 |
| defer 日志 | 尾部静默 312s（上界，含锁释放→拉起延迟），带 blocked/reason/lock_pid | ✅ |
| restart_cap | restart_day 2026-11-23、count 1/6、跨零点未翻（last 23:16:26） | ✅ |
| 计划任务 | 8 项全 Ready/RC0：DailyCycle 23:20 / DataQualityGate 06:25 / ShapeReport 06:35 / ObservabilityCenter 07:05 / PreCycleAuditGate 22:45 / PreLaunch_FreeMemory **22:50** / WB_DataCycleSentinel / WB_WorkflowSnapshot | ✅ |
| FreeMemory 触发时间 | 三方不一致（XML 21:55 / 定稿 23:05 / 实际 22:50），待放行；schtasks /change 拦截禁重试 | 观察项，只登记 |

## 6 审计门

| 项 | 实测 | 判定 |
|---|---|---|
| pre_cycle_audit_exit.json | status=finished、exit_code=0（GATE_PASS）、mode=real、updated 23:15:46 | ✅ |
| results/pre_cycle_audit_20261123.md | GATE_PASS；mtime 23:15:44 早于主链 23:16:27；过程完整性闸门 PASS（n=7787，全族系 α_fam=0.00200，5×5 未越界，i.i.d. 仅工作假设） | ✅ |
| daily_check_2026-11-23.md | 过程监控 pass、PSI 五位置 ok、数据面体检 severity=ok rows=7787、Git warn、BUG 模式 fail（连续 **16** 轮 DEBT） | ✅ |
| _recheck_edge_promote_gate | INSUFFICIENT_DATA（影子语料积累期 1/30，剔除 13 条回退污染） | 非缺陷 |
| mechanism_events.json | 2 事件，全 suspected，confirmed=0 | ✅ |

## 7 修复判定（§7 闸门）

闸门六项全绿（workflow completed + 29/29 + finalize[] + 无 pipeline + 距 21:55 充足缓冲 + 漂移 exit 0）。**检出项全部落「只登记」类别，本轮 0 代码修复**：

- ΣP 由 2 位越回弹为 5 位全落带内（O-132）＝判据/展示语义类，只登记根因+行号，不改 0.81–0.87 门限；
- O-62 selfheal exit 2＝红线（重启 guard 须人工授权），只登记；
- GBK 混入＝本轮 **0 行**（170133 行 strict UTF-8 全通过），写者链未改、未达连续 3 轮，只登记不实施不造号，⛔ 不得读成「已修复」；
- daily_check BUG 模式 fail＝连续 16 轮 DEBT 白名单（P3 WARN 不阻塞）；
- FreeMemory 22:50 三方不一致＝外部配置待放行，schtasks /change 拦截禁重试；
- 本轮全量 pytest 窗口 EXIT=0、无 O-8 硬失败（探针自写 logs 未触发）；A 类 dry-run/apply 严格排在 pytest 之后，干净窗口总闸 66 passed/硬失败 0 二次证伪。

## 8 验证

| 项 | 实测 |
|---|---|
| 全量 pytest tests/unit --basetemp | **3108 passed / 4 skipped / 287 warnings / EXIT=0**（493.81s，与上轮 3108 持平，零回归） |
| 总闸（干净窗口 ×2） | 66 passed / 硬失败 0（pytest 后 + A 类 apply 后各一次） |
| 定向锁（5 文件） | 66 passed |
| pre_deploy_smoke | exit 0（✅ 今晚 23:01 可安全加载新代码） |
| A 类 commit | `14a9699`（4 models JSON，commit -F，未 push；与 pytest 严格错峰） |

## 9 观察项状态

本轮不造新编号（最大 O-132）。已闭环勿再当待办：`bc07418`(C67)、`20838bd`(perf)、`e0eb941`(拆分门)、`eb220a2`(上轮 A 类)、并行会话 supervisor 体系 `182a49e`/`56aa404`/`2bf4208`（均合法入 HEAD 并进入生产）。已登记未做：O-128c、O-126d、ai_instruction_ledger 三件套、guard 烧满配额、提交前 ruff 守门缺口、O-132 判据重定稿、O-62 授权重启、FreeMemory 触发时间迁移（待放行）。
