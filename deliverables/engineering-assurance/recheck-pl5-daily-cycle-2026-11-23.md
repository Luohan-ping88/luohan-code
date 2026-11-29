# PL5 日循环复检报告 — 2026-11-23（目标期号 2026313）

> 复检时间：2026-11-23 06:20–06:35 CST｜本轮日志：`logs/daily_cycle_run_PROD_20261122.log`｜数据末行 2026312 → 目标 2026313（跨 2 期）
> 分支 `fix/dtz-stage1-nonhotpath`（remote 恒空，未 push）｜HEAD 起点 `2bf4208`，收尾 `eb220a2`
> 结论：🟢 **通过（有条件）** — 29/29 全终态、产出齐全、审计 GATE_PASS（连续 12 轮）、0 崩溃、0 回归；**0 代码修复**。

## 0 前置自检

| 项 | 实测 | 判定 |
|---|---|---|
| 分支/remote | `fix/dtz-stage1-nonhotpath`；`git remote -v` 空 | ✅ |
| git log -3（起点） | `2bf4208` test(o116) / `56aa404` fix(supervisor) / `182a49e` feat(supervisor) | 见下 |
| 漂移检测（launch 23:15） | **exit 0**；31 M（.py 0，生产 .py 0）、13 未跟踪、+50641/−30576；已进入生产=否 | ✅ |
| 单 banner × start_time | 日志 23:15:57 banner；workflow_state start_time 23:15:58.735（差 1.4s） | ✅ |

**新提交核实（3 个记忆外提交）**：`182a49e`（11-22 11:18，六维监督/闭环动作仲裁/Verify-Learn 熔断，+2463 行）/ `56aa404`（11-22 12:15，修熔断空转+no_edge+OC边）/ `2bf4208`（11-22 15:52，O-116 flaky 测试）。三者 mtime 均早于本轮主链 23:15 启动、已进入 HEAD、drift=0，属并行会话合法提交；本轮日志任务拓扑已含 `supervisor_sweep`/`auto_action_sweep`（29 任务，较上轮 27 +2），两者 SUCCESS。**非复检轮缺陷，不代回滚。**

## 1 主链终态

| 项 | 实测 | 判定 |
|---|---|---|
| workflow_state.tasks | dict **29** 个，statuses 全 completed，not_completed=[] | ✅ |
| workflow_status | completed；finalize `pending_or_failed=[]` | ✅ |
| 四段式末段 | `29/29 完成，耗时 8777.9s`，29 个 ✓ 全 SUCCESS，失败 0/依赖阻断 0 | ✅ |
| wall | 23:15:58 → 01:42:16 = **8777.9s**（7500–9000 带内） | ✅ |
| INNER-FAILED/DEGRADED | 0 / 0 | ✅ |
| cycle_invariants | generated_at 01:42:16.164524、passed=True、failed=[]（6 项） | ✅ |

## 2 产出齐全性

| 项 | 实测 | 判定 |
|---|---|---|
| prediction_archive | 含 2026313；predicted_at 01:39:40、archived_at 01:41:24；5 位 predictions | ✅ |
| top_k 校验 | wan/qian/bai/ge 精确=argsort；**shi 位 7/9 精确并列互换 Δp=0**（O-130 非缺陷，判前已量 Δp）；归档 probabilities maxdiff=0 | ✅ |
| ΣP（8 号概率和） | wan .8924 / qian .8787 / bai .8485 / shi .8700 / ge .8642 | O-132 只登记 |
| 契约 feature_cols | `enhanced_predictor_v10.pkl` 顶层 **171** 列 | ✅ |
| _recheck_model_layer_state | exit 0；trace rows_after_config=150；archive_top8_sum band[0.81,0.87] | ✅ |
| fusion_trace.jsonl | 170 行；2026311/2026312/2026313 各 +5；2026313 p_after_swb≡p_final \|Δ\|=0 | ✅ |
| 邮件 HTML | `data/archive/reports/email_2026313.html` 52467B；section 5/5、div 307/307、覆盖保证说明 1、footer 残留 0 | ✅ |
| 邮件双证据 | system.log「✓ 邮件发送成功」1 条；email_send_lock.json status=sent | ✅ |

**O-132**：本轮 **wan .8924 + qian .8787 两位越上界**（上轮 qian+ge，越界位轮换）；恒等式/p_after_swb |Δ|=0；根因行号**未漂移**，grep 实测 `enhanced_predictor.py:3381`(_snap_after_swb) / `:3673`(trace) / `:3548`(展示)。不改门限、不实施。

## 3 数据新鲜度与统计探针

| 项 | 实测 | 判定 |
|---|---|---|
| 配对串 | 截止 2026312 / 目标 2026313，差恰 1 | ✅ |
| 归档连续性 | exit 1（常态）；断号恒 5 期 [2026190/2026202/2026203/2026224/2026233] 未增加、落后=无 | ✅ |
| 信息哨兵 | n=**89**（+2），σ̂=0.008129，期均 p_actual=0.100142，主臂 LLR **−15.876** NO_INFORMATION，BF01≈23.6，触界期 3，alert=False | 非信号 |
| pvoted | n=**95** / p_fwer=**0.16004** / periods_needed=429 / best=fused_only | n<100 不立项 |
| data_quality_gate | exit 0；severity=ok reasons=[] | ✅ |
| 任务22 | 日志【任务22】；history 36 行、末行 ts=2026-11-23T01:41:54（本轮窗口内）、period 2026312、n_period 89；[LAO] 无乱码 | ✅ |

**哨兵 LLR 变化**：−16.084 → −15.876，变化 **+0.208**（跨 2 期，新增 2026311/2026312 单步合计向正 + σ̂ 0.008179→0.008129 全序列重算）。trajectory 末步 −16.2523→−15.8757（+0.3766）。σ suspected=True（drift_ratio 0.6519）属 `information_sentinel.py` 内置诊断，alert=False、不占 α、非信号非缺陷。只报主臂，未做多重比较不宣称发现信号。

**统计口径复算（禁「命中 X/5」下结论，可比期 = 有 fused+有开奖）**：

| 窗口 | 实测 | 归因 / 复现 |
|---|---|---|
| 上轮全部可比期（end2026310） | 2026222–2026310 / 87 期 / 435 观测 / **334 命中 / p̂=0.767816 / z=−1.6781 / 名次 5.5218 / MDE80=0.05373** | 与上轮记忆逐位精确复现 ✅ |
| 上轮末 85 期（end2026310） | 2026225–2026310 / 425 / 326 / p̂0.767059 / z−1.6977 / rank5.5224 / MDE80 0.054359 | 复现 ✅ |
| **本轮全部可比期** | 2026222–2026312 / **89 期 / 445 观测 / 344 命中 / p̂=0.773034 / z=−1.4221 / 名次 5.5079 / MDE80=0.053123** | +2 期各 5 观测 ≈ +10 命中；结论不变（与 i.i.d. 不可区分） |
| 本轮末 85 期（end2026312） | 2026227–2026312 / 425 / 330 / p̂0.776471 / z−1.2127 / rank5.4965 / MDE80 0.054359 | 同窗滑 2 期 |

| O-35 | C5 影子自检期 **2026313**、5 位 max\|Δp\|=**0.0**（双推理逐位一致）；最薄 **shi margin=9.500e-04** | n_matched=5/5 |

## 4 错误扫描（两口径不可混）

| 口径 | 实测 | 判定 |
|---|---|---|
| ①主链日志（203 行切轮后单 banner） | Traceback 0 / CRITICAL 0 / [ERROR] 0 / INNER-FAILED 0 / INNER-DEGRADED 0 / bare except 0 | ✅ |
| ②完整探针窗 22:20–07:05（34561 行） | ERROR **0** / CRITICAL **0**；WARNING 29（僵尸告警退场、O-35 S-SWITCH 权重回落） | ✅ |
| 设计态留痕 | FUSION-ARB 5（硬契约回退常态，`weight_arbiter.py:1356`）/ COPULA-RAMP 5 / TOPK-MARGIN 5 / degenerate_shadow 0 | 非缺陷 |

## 5 自愈层 / 计划任务

| 项 | 实测 | 判定 |
|---|---|---|
| guard/keepalive 唯一性（精确匹配 .py 结尾） | guard pid 3824 ×1 / keepalive pid 3552 ×1 | ✅ |
| _recheck_selfheal_freshness | **exit 2**（O-62 再现）：guard/keepalive 仍 10-31 启动，早于 `alert_center.py`/`logger.py` 改动 | 红线不重启，只登记 |
| defer 日志 | 尾部静默 250s（上界，含锁释放→拉起延迟），带 blocked/reason/lock_pid | ✅ |
| 计划任务 | 8 项全 Ready/RC0：DailyCycle 23:20 / DataQualityGate 06:25 / ShapeReport 06:35 / ObservabilityCenter 07:05 / PreCycleAuditGate 22:45 / PreLaunch_FreeMemory **22:50** / WB_DataCycleSentinel / WB_WorkflowSnapshot | ✅ |
| FreeMemory 触发时间 | 三方不一致（XML 21:55 / 定稿 23:05 / 实际 22:50），待放行；schtasks /change 拦截禁重试 | 观察项，只登记 |

## 6 审计门

| 项 | 实测 | 判定 |
|---|---|---|
| pre_cycle_audit_exit.json | status=finished、exit_code=0（GATE_PASS）、mode=real、updated 23:15:00 | ✅ |
| results/pre_cycle_audit_20261122.md | GATE_PASS；mtime 23:14:57 早于主链 23:15:58；过程完整性闸门 PASS（n=7786，全族系 α_fam=0.00200，5×5 未越界，i.i.d. 仅工作假设） | ✅ |
| daily_check_2026-11-22.md | 过程监控 pass、PSI 五位置 ok、数据面体检 severity=ok rows=7786、Git warn、BUG 模式 fail（连续 **15** 轮 DEBT） | ✅ |
| _recheck_edge_promote_gate | INSUFFICIENT_DATA（影子语料积累期 1/30，剔除 13 条回退污染） | 非缺陷 |
| mechanism_events.json | 2 事件，全 suspected，confirmed=0 | ✅ |

## 7 修复判定（§7 闸门）

闸门六项全绿（workflow completed + 29/29 + finalize[] + 无 pipeline + 距 21:55 充足缓冲 + 漂移 exit 0）。**检出项全部落「只登记」类别，本轮 0 代码修复**：

- ΣP 越界（O-132）＝判据/展示语义类，只登记根因+行号，不改 0.81–0.87 门限；
- O-62 selfheal exit 2＝红线（重启 guard 须人工授权），只登记；
- GBK 混入＝本轮 0 行（219847 行 strict UTF-8 全通过），写者链未改、未达连续 3 轮，只登记不实施不造号，⛔ 不得读成「已修复」；
- daily_check BUG 模式 fail＝连续 15 轮 DEBT 白名单（P3 WARN 不阻塞）；
- FreeMemory 22:50 三方不一致＝外部配置待放行，schtasks /change 拦截禁重试；
- 全量 pytest O-8 硬失败 1＝`logs/learning_artifact_commit.json 1447→1391`，系我复检探针 A 类 dry-run 与全量 pytest 窗口重叠所致（环境坑已记录）；干净窗口总闸 66 passed/硬失败 0 ⇒ **证伪，非测试写生产、非缺陷**。

## 8 验证

| 项 | 实测 |
|---|---|
| 全量 pytest tests/unit --basetemp | **3108 passed / 4 skipped / 287 warnings / EXIT=0**（496.59s，较上轮 3003 +105，零回归） |
| 总闸（干净窗口） | 66 passed / 硬失败 0 |
| 定向锁（5 文件） | 33 passed |
| pre_deploy_smoke | exit 0（✅ 今晚 23:01 可安全加载新代码） |
| A 类 commit | `eb220a2`（4 models JSON，commit -F，未 push；与 pytest 严格错峰） |

## 9 观察项状态

本轮不造新编号（最大 O-132）。已闭环勿再当待办：`bc07418`(C67)、`20838bd`(perf)、`e0eb941`(拆分门)、`cdaabee`/`fbdb5c3`/`38ab5ab`/`e43925d`/`2139f39`/`a4547e1` 等。新提交 `182a49e`/`56aa404`/`2bf4208` 属并行会话 supervisor 体系，已合法入 HEAD 并进入生产，非本轮缺陷。已登记未做：O-128c、O-126d、ai_instruction_ledger 三件套、guard 烧满配额、提交前 ruff 守门缺口、O-132 判据重定稿、O-62 授权重启、FreeMemory 触发时间迁移（待放行）。
