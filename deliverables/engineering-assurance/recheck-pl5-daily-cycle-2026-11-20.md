# PL5 日循环复检报告 — 2026-11-20

> 复检目标期号 **2026310**（数据末行 2026309，本轮新增一期开奖）
> 本轮日志 `logs/daily_cycle_run_PROD_20261119.log`
> 结论：🟢 **通过（有条件）** — 27/27 全终态、产出齐全、审计一次 GATE_PASS（连续 10 轮）、0 崩溃、0 回归、**0 代码修复**

---

## 0 前置自检

| 项 | 实测 | 判定 |
|---|---|---|
| 分支 | `fix/dtz-stage1-nonhotpath` | 实测非假设 |
| remote | 空（无输出） | 恒空，未 push ✅ |
| git log -3 | `38ab5ab`(A类本轮) / `20838bd`(perf补提交) / `e0eb941`(拆分门) | 上轮外部 perf 修复已正式提交 |
| 漂移检查 | exit **0**，31 个已跟踪改动全 JSON、生产 .py **0**，未跟踪 5（历史复检报告） | ✅ 无漂移 |
| 日志切轮 | 单 banner L183039（23:23:34），start_time 23:23:36，差 2s | 本轮唯一 banner，交叉校验通过 |
| 主链终态 | `workflow_status=completed`、tasks **27**/27 全 completed、finalize `pending_or_failed=[]` | ✅ 权威终态 |

## 1 主链终态与耗时

- 主链 **23:23:34 → 01:35:16**，wall **7900.2s**（成本脚本切轮实测 7902s，7500–9000s 正常带内）。
- 27 任务全 SUCCESS，四段式末段无 Z/W 出现；INNER-FAILED/DEGRADED **0/0**；retry 计数未清零。
- `cycle_invariants.json` generated_at **01:35:15**（与 finalize 吻合）、passed=True、6/6 检查全 True（workflow_terminal / scheduler_consistency / learning_contract_single_record / learning_contract_current_period / system_health_not_critical / no_active_critical_alert）。

## 2 产出齐全性

| 项 | 实测 | 判定 |
|---|---|---|
| 归档目标期 | `prediction_archive.json` 含 2026310，5 位 predictions | ✅ |
| top_k | 5/5 精确一致 `argsort(-fused_probs)[:8]` | ✅ |
| 归档比对 | probabilities[i] vs round(fused_probs[top_k[i]],4) maxdiff **0** < 1.5e-4 | ✅ |
| ΣP(top8) | wan .8517 / qian .8576 / **bai .8922 越上界** / shi .8334 / **ge .8777 越上界** | O-132（2 位越），只登记 |
| 契约 | `enhanced_predictor_v10.pkl` 顶层 feature_cols = **171** | ✅ |
| 模型层脚本 | exit 0，verdict WARN（仅 O-132 展示判据，非缺陷） | ✅ |
| fusion_trace | 期号 2026310 恰 **+5 行**（数字型） | ✅ |
| 邮件 HTML | `data/archive/reports/email_2026310.html` 存在；覆盖保证说明 1；section 5/5、div 382/382；footer datetime/None/{{ 残留 0 | ✅ |
| 邮件双证据 | system.log「✓ 邮件发送成功」>0（01:34:19）+ `email_send_lock.json` status=**sent** | ✅ |

**O-132**：由上轮 1 位越（shi）回弹为 **2 位越**（bai 0.8922 + ge 0.8777）。恒等式 `ΣP≡Σp_final−min1−min2`、`p_after_swb≡p_final` |Δ|=0（trace 5 行逐位）、`p_fused`Σ=1.0 保持。根因行号二次实测未漂移：`enhanced_predictor.py:2608`（`_apply_short_window_break_blend` def）/`:3378`（SWB 混合）/`:3381`（snap）/`:3673`（trace）。**不改门限、不实施**。

## 3 数据新鲜度与统计探针

| 项 | 实测 | 判定 |
|---|---|---|
| 配对串 | 截止 2026309 / 目标 2026310，差恰 1 | ✅ |
| 归档连续性 | exit 1（常态）；断号恒 5 期 [2026190/2026202/2026203/2026224/2026233] 未增加、落后=无 | ✅ |
| 信息哨兵 | n=**86**，σ̂=0.008198，主臂 LLR **−16.296** NO_INFORMATION，BF01≈**23.3**，触界期 3 | 非信号 |
| pvoted | n=**92** / p_fwer=**0.16069** / periods_needed=435（上轮 91/0.19089/481） | n<100 不立项 |
| data_quality_gate | exit 0；`data_quality.json` severity=**ok** reasons=[] | ✅ |
| 任务22 | 日志【任务22】01:34:52 period=2026309；history 33 行、ts 末行本轮；[LAO] 无乱码 | ✅ |

**哨兵 LLR 变化**：−15.490 → −16.296，变化 **−0.806**。trajectory 末步 −15.474→−16.2962（倒数第二步 −15.474）。σ̂ 几乎不变（0.008194→0.008198），故下降主因为新增期 2026309（开奖 0 3 3 0 9）负向单步 ≈ −0.82，**非跳变**。σ suspected=True（末/首段比 0.6562）属 `information_sentinel.py:123/:124/:198/:279` 内置诊断，alert=False、不占 α、非信号非缺陷。只报主臂，未做多重比较不宣称发现信号。

**统计口径复算（禁用「命中 X/5」下结论，可比期 = 有 fused+有开奖，末 N 期）**：

| 项 | 本轮 | 归因 / 复现 |
|---|---|---|
| Top-8 fused | **85 期 / 425 观测 / 325 命中，p̂=0.764706，z=−1.8190，平均名次 5.5294，MDE80=0.054359**（名次＝actual 在完整 10 维 fused_probs 的 argsort 排位，tie 按 argsort 顺序） | 上轮口径精确复现（end2026308 取末 84 期＝2026223–2026308/420/323/p̂0.769048/z−1.5858/rank5.5190）；本轮新增 2026309（命中 2）+ 滑窗剔除 2026223(命中4)、补入 2026225(命中1) ⇒ 323→325；名次差 0.0104 属窗口滑动+tie-break（O-130），非缺陷 |
| O-35 | C5 影子自检期 **2026310**、5 位 max\|Δp\|=**0.0**（双推理逐位一致）、最薄 **shi margin=0**（精确并列 O-130）；次薄 wan 9.500e-04 | n_matched=5/5 |
| σ 诊断 | suspected=True（比 0.6562），alert=False | 内置诊断、非信号非缺陷 |

## 4 错误扫描（两口径不可混）

| 口径 | 实测 | 判定 |
|---|---|---|
| ① 主链文件本轮段（L183039-end） | Traceback **0** / CRITICAL **0**；"error" 串均 error_count 等字段名 | ✅ |
| ② 完整探针窗 22:20–次日 07:05（`_recheck_systemlog_scan.py`） | in-window 34042；ERROR **0** / CRITICAL **0** / INNER-FAILED **0** / INNER-DEGRADED **0** | ✅（上轮 ERROR 1=degenerate_shadow 本轮 0） |
| 设计态留痕（非缺陷） | TOPK-MARGIN 5 / COPULA-RAMP 5 / O-35 S-SWITCH 74 / O35-MARGIN 75 / PATTERN-SCAN 1；均历史常态 | 非缺陷 |

**GBK 混入（只登记）**：本轮段 strict UTF-8 失败、混入 **9 行**（L385449/385454 `horizon_drift`、`run_oc_apply` L385456-459 `[OC 真实 apply]`）。写者链 `horizon_drift.py:468/:560` 裸 print + `run_oc_apply.py:153` `_emit` 回退最近改动 `428cfc1`（11-10），本轮未再改。影响边界实测全通过（[LAO] 无乱码、finalize/SUCCESS 块 UTF-8 OK、27/27、产出/统计全过）。按 §8「展示语义类不在复检轮定稿、连续≥3 轮+只读影子证明才根治」：11-15 曾 20 行、其后连续未复现，本轮**再现但未达连续 3 轮**，只登记、不实施候选 patch、不造新号，**不得读成「已修复」**。

## 5 自愈层 / 计划任务 / 审计门

| 项 | 实测 | 判定 |
|---|---|---|
| guard/keepalive 唯一性 | guard **[3824]** / keepalive **[3552]**（按独立参数以 .py 结尾精确匹配，各 1） | ✅ 唯一 |
| selfheal 新鲜度 | exit **2**：两进程仍 10-31 启动、陈旧（**O-62**） | 红线，无人工授权不重启 |
| defer 日志 | 尾部静默 126s（上界），五字段齐（blocked/reason/lock_pid/lock_age/defer_held） | ✅ |
| restart_cap | restart_day 2026-11-19、count **1/6**、last_restart 23:23:34（本轮拉起），跨零点未翻 | ✅ |
| 计划任务 | 8 项全 Ready/RC0（DailyCycle 23:20 / DataQualityGate 06:25 / ShapeReport 06:35 / ObservabilityCenter 07:05 / PreCycleAuditGate 22:45 / PreLaunch_FreeMemory 22:50 / WB_DataCycleSentinel / WB_WorkflowSnapshot） | ✅ |
| 审计门 | `pre_cycle_audit_exit.json` status=finished、exit_code=**0**（GATE_PASS）、updated_at 23:23:26 早于主链启动 23:23:34；`results/pre_cycle_audit_20261119.md` GATE_PASS；连续 10 轮 | ✅ |
| daily_check | 过程监控 pass、PSI 五位置全 ok、数据面体检 severity=ok（rows 7783 gaps 0 dup 0）、Git 节正常 warn | ✅ |
| BUG 模式 fail | 12 个 BUG 模式（10 静默 except + 2 globals），连续 **13** 轮 DEBT 白名单 | 历史存量，非本轮新缺陷 |
| 边缘门 | INSUFFICIENT_DATA（影子语料 1/30、剔除 11 条回退污染裁决） | 积累期，非缺陷 |
| mechanism_events | 2 事件全 confidence=suspected、confirmed 事件 **0**（confirmed 字样仅 schema/discipline 文档串） | ✅ |

> 注：`results/pre_cycle_audit_20261119_pass1.md` 是昨日（11-19 凌晨 01:09）RVR 复检轮，与上一轮 BLOCK→RVR PASS 历史吻合，**非本轮 BLOCK**。本轮一次 GATE_PASS。

## 6 测试门禁与 A 类提交

| 项 | 实测 | 判定 |
|---|---|---|
| 全量 pytest | `pytest tests/unit --basetemp=F:/PL5/.tmp/pytest_basetemp_20261120` **2998 passed / 4 skipped / 287 warnings / EXIT=0**（531.91s，较上轮 2939 **+59** 零回归） | ✅ |
| O-8 全量窗口硬失败 2 | `logs/short_slice_shape_20261120.json` 新增 + `short_slice_shape_latest.json` size 40783→40801，mtime **06:35:41** 落在 pytest 窗口（06:28–06:37），恰为 **ShapeReport 06:35:35** 外部写入 | 证伪为外部污染 |
| 干净窗口总闸 | `test_production_write_isolation.py` **66 passed / 硬失败 0**（重跑于 pytest 结束后） | ✅ 证伪外部污染 |
| 定向锁 | 5 文件 **32 passed**（o37/iid_wording/strict_scoring_anchor/evolution_discipline/delta0_baseline） | ✅ |
| smoke | `pre_deploy_smoke.py` exit 0「今晚 23:01 可安全加载新代码」 | ✅ |
| A 类提交 | `38ab5ab`（4 JSON：best_feature_config / best_hyperparams / data_version / strategy_combo_weights），**未 push** | ✅ §3.6 合规 |
| 成本 | 本轮 wall **7902s**；真特征工程 **1492.7s / 18.9%**（51 次调用，全量 49/命中 2，p50 29.7s） | 稳态 17–19% 带内 |

> 全量 pytest 与 A 类 commit 严格错峰（A commit 06:28:xx 先完成、pytest 06:28–06:37）；O-8 2 项硬失败经干净窗口总闸 66 passed/硬失败 0 证伪为 06:35 ShapeReport 外部写 logs/（非测试写生产、非缺陷）。此为本轮新增外部写者（既往为 A commit / DataQualityGate / 探针自写），记入环境坑。

## 7 修复与授权

本轮**未编辑任何生产 .py、未改门限、未 push**。唯一待办（上轮外部会话 perf 测试文件改动）已由客户正式提交 `20838bd`，本轮 trust-but-verify 复核通过（全量 2998 passed 含 perf、零回归），无需重复修、不代提交。

闸门本虽全绿（27/27 + finalize[] + 无 pipeline + 缓冲充足 + 漂移 0），但检出项全部落在 §7「只登记」类别：

1. **O-132** ΣP 2 位越（bai/ge）——展示判据需重定稿，不改门限、不实施。
2. **O-62** selfheal exit 2——红线，无人工授权不重启。
3. **GBK 混入** 9 行——展示语义类、未达连续 3 轮、无影子证明，只登记。
4. **BUG 模式 fail / σ suspected / FreeMemory 22:50 三方不一致 / O-35 margin 并列 / FUSION-ARB 硬契约回退 / TOPK-MARGIN / COPULA-RAMP / degenerate_shadow**——历史常态或内置诊断，非缺陷。

最大编号仍 **O-132**，本轮不造新号。

## 8 结论

🟢 **通过（有条件）**。主链 27/27 全终态、产出齐全、审计连续 10 轮 GATE_PASS、0 崩溃、0 回归；全量 pytest 2998 passed（+59）零回归、总闸干净窗口 66 passed、smoke exit 0、A 类 `38ab5ab` 未 push。O-132 回弹 2 位越、GBK 混入再现 9 行、O-62 陈旧均为登记项，不改门限、不实施、不造新号。下轮关注：O-132 演化、GBK 是否连续 3 轮、69→ 全量回归趋势、σ suspected 演化。
