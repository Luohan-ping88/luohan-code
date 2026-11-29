# PL5 日循环复检报告 — 2026-11-21

> 复检目标期号 **2026311**（数据末行 2026310，本轮新增一期开奖 2026310）
> 本轮日志 `logs/daily_cycle_run_PROD_20261120.log`
> 结论：🟢 **通过（有条件）** — 27/27 全终态、产出齐全、审计一次 GATE_PASS（连续 11 轮）、0 崩溃、0 回归、**0 代码修复**
> **本轮核心事件**：并行会话一处 C67 全族系 Bonferroni 判据收紧（`scripts/pre_cycle_deep_audit.py` +65/−9）已进入本轮审计生产（未提交、非 A 类）；复检 trust-but-verify 确认其为合规收紧（新测试 5/5、全量 +5 零回归），如实登记、不代提交。

---

## 0 前置自检

| 项 | 实测 | 判定 |
|---|---|---|
| 分支 | `fix/dtz-stage1-nonhotpath` | 实测非假设 |
| remote | 空（无输出） | 恒空，未 push ✅ |
| git log -3 | `38ab5ab`(上轮A类) / `20838bd`(perf补提交) / `e0eb941`(拆分门) | 本轮 A 类提交 `2139f39` 见 §6 |
| 漂移检查 | exit **0**，32 已跟踪改动（31 JSON + `scripts/pre_cycle_deep_audit.py`，生产路径 .py **0**）、未跟踪 7 | ✅ 无漂移（脚本判生产路径 .py=0；C67 改动详 §7） |
| 日志切轮 | 单 banner L2（23:42:34），start_time 23:42:35，差 **1s**（<120s） | 本轮唯一 banner，交叉校验通过 |
| 主链终态 | `workflow_status=completed`、tasks **27**/27 全 completed、finalize `pending_or_failed=[]` | ✅ 权威终态 |

## 1 主链终态与耗时

- 主链 **23:42:35 → 01:59:18**，wall **8202.6s**（成本脚本切轮实测 8204s，7500–9000s 正常带内）。
- 27 任务全 SUCCESS，四段式末段无 Z/W；INNER-FAILED/DEGRADED **0/0**；retry 计数未清零。
- `scheduler_v8_status.json`：last_run_success=true、27/27、failed/blocked/timeout 全空。
- `cycle_invariants.json` generated_at **01:59:17**（与 finalize 吻合）、passed=True、6/6 全 True（workflow_terminal 的 detail 含 excluded_self=observability_center_sweep / other_pending=[]；learning_contract current_period=2026310=data_latest；system_health overall=degraded/slo95.5；active alert 4/critical 0）。

## 2 产出齐全性

| 项 | 实测 | 判定 |
|---|---|---|
| 归档目标期 | `prediction_archive.json` 含 2026311，5 位 predictions | ✅ |
| top_k | 4/5 精确一致 `argsort(-fused_probs)[:8]`；**ge 位 5/6 精确并列 Δp=0 位互换**（p=0.12144 两位），集合一致 | O-130 非缺陷（判前已量 Δp=0） |
| 归档比对 | probabilities[i] vs round(fused_probs[top_k[i]],4) maxdiff **0**（5 位全 0）< 1.5e-4 | ✅ |
| ΣP(top8) | wan .8681 / **qian .8888 越上界** / bai .8401 / shi .8697 / **ge .8810 越上界** | O-132（2 位越），只登记 |
| 契约 | `enhanced_predictor_v10.pkl` 顶层 feature_cols = **171** | ✅ |
| 模型层脚本 | `_recheck_model_layer_state.py` exit 0；fusion_trace rows_total 160 / after_config 140 / with_calib 140；raw_scores 50/50 | ✅ |
| fusion_trace | 期号 2026311 恰 **+5 行**（数字型 int） | ✅ |
| 邮件 HTML | `data/archive/reports/email_2026311.html` 35066B；覆盖保证说明 1；section 5/5、div 157/157；footer datetime/None/{{ 残留 0 | ✅ |
| 邮件双证据 | system.log「✓ 邮件发送成功」1 次 + `email_send_lock.json` status=**sent**（period 2026311） | ✅ |

**O-132**：上轮 2 位越（bai .8922 + ge .8777）→ 本轮仍 **2 位越**（qian .8888 + ge .8810，越界位由 bai→qian 轮换）。恒等式 `ΣP≡Σp_final−min1−min2` 保持、`p_after_swb≡p_final` |Δ|=0（trace 逐位）。根因行号二次实测：`enhanced_predictor.py:3381`（`_snap_after_swb`）/`:3673`（trace `p_after_swb`）未漂移；展示 probabilities 出自 `:3548`。**不改门限、不实施**。

## 3 数据新鲜度与统计探针

| 项 | 实测 | 判定 |
|---|---|---|
| 配对串 | 截止 2026310 / 目标 2026311，差恰 1 | ✅ |
| 归档连续性 | exit 1（常态）；断号恒 5 期 [2026190/2026202/2026203/2026224/2026233] 未增加、落后=无 | ✅ |
| 信息哨兵 | n=**87**，σ̂=0.008179，期均 p_actual=0.100026，主臂 LLR **−16.084** NO_INFORMATION，BF01≈**23.5**，触界期 3 | 非信号 |
| pvoted | n=**93** / p_fwer=**0.16379** / periods_needed=439 / best=fused_only（上轮 92/0.16069/435） | n<100 不立项 |
| data_quality_gate | exit 0；severity=ok reasons=[] | ✅ |
| 任务22 | 日志【任务22】；history 34 行、末行 ts=2026-11-21T01:58:55（本轮窗口内）、period 2026310、n_period 87；[LAO] 无乱码 | ✅ |

**哨兵 LLR 变化**：−16.296 → −16.084，变化 **+0.212**（由上轮下降转为回升）。σ̂ 0.008198→0.008179 基本不变；新增期 2026310（开奖 1 6 2 6 9）期均 p_actual 相对 H0/H1 中点 0.1025 略偏 ⇒ 单步正向，非跳变。σ suspected=True（末/首段比 0.6664，恰在 1/1.5 边界）属 `information_sentinel.py` 内置诊断，alert=False、不占 α、非信号非缺陷。只报主臂，未做多重比较不宣称发现信号。

**统计口径复算（禁用「命中 X/5」下结论，可比期 = 有 fused+有开奖）**：

| 窗口 | 实测 | 归因 / 复现 |
|---|---|---|
| 上轮 85 期（end2026309） | 2026223–2026309 / 425 观测 / **325 命中 / p̂=0.764706 / z=−1.8190 / 名次 5.5294 / MDE80=0.054359** | 与上轮记忆逐位精确复现 ✅ |
| 上上轮 84 期（end2026308） | 2026223–2026308 / 420 / 323 / p̂0.769048 / z−1.5858 / rank5.5190 | 精确复现 ✅ |
| 本轮末 85 期（end2026310） | 2026225–2026310 / 425 / 326 / p̂0.767059 / z−1.6977 / rank5.5224 / MDE80 0.054359 | 同窗滑一期：剔除 2026223(命中4)、补入 2026310(命中5) ⇒ 325→326 |
| 本轮全部可比期 | 2026222–2026310 / **87 期 / 435 观测 / 334 命中 / p̂=0.767816 / z=−1.6781 / 名次 5.5218 / MDE80=0.05373** | 2026222 本轮起具备完整 fused+开奖纳入；结论不变（与 i.i.d. 不可区分） |

| O-35 | C5 影子自检期 **2026311**、5 位 max\|Δp\|=**0.0**（双推理逐位一致）；最薄 **bai margin=4.700e-04**；参照期 2026310 有 shi margin=0（精确并列 O-130） | n_matched=5/5 |

## 4 错误扫描（两口径不可混）

| 口径 | 实测 | 判定 |
|---|---|---|
| ① 主链文件本轮段 | Traceback **0** / CRITICAL **0**；"error" 串 4 条均 error_count/errors_count/error_rate 字段名 | ✅ |
| ② 完整探针窗 22:20–次日 07:05（`_recheck_systemlog_scan.py`） | in-window 34669；ERROR **1** / WARNING 43 / CRITICAL **0** / INNER-FAILED **0** / INNER-DEGRADED **0** | ✅ |
| ERROR 1 归因 | 01:58:52 scheduler `[M2影子] 裁决无效(degenerate_shadow(max\|Δw\|=0.0)) ⇒ 标记 invalid 不计入门控语料` | 设计态留痕，非缺陷 |
| 设计态留痕（非缺陷） | TOPK-MARGIN 5 / COPULA-RAMP 5 / O35-MARGIN 75 / SSWITCH 74 / PATTERN-SCAN 1 | 历史常态 |

**GBK 混入（只登记）**：本轮段 198390 行 strict UTF-8 复扫、混入 **17 行**（L197833/197838/197840-197850），写者链 = `horizon_drift.py:550/:560` 裸 print + `run_oc_apply.py:153` `_emit` 回退（:198-204 `[OC 真实 apply]` 段）。影响边界实测全通过（[LAO] 无乱码、finalize/SUCCESS 块 UTF-8 OK、27/27、产出/统计全过）。计数序列：11-15 首现 20 → 11-18(20) → 11-19(0) → 11-20(9) → 本轮(17)——**未达连续 3 轮**。按 §8「展示语义类不在复检轮定稿、连续≥3 轮+只读影子证明才根治」：只登记、不实施候选 patch、不造新号，**不得读成「已修复」**。

## 5 自愈层 / 计划任务 / 审计门

| 项 | 实测 | 判定 |
|---|---|---|
| guard/keepalive 唯一性 | guard **[3824]** / keepalive **[3552]**（独立参数以 .py 结尾精确匹配，各 1） | ✅ 唯一 |
| selfheal 新鲜度 | exit **2**：两进程仍 2026-10-31 10:24 启动、陈旧（**O-62**） | 红线，无人工授权不重启 |
| defer 日志 | 尾部静默 250s（上界）、末条 23:38:24 → 主链启动 23:42:34；blocked/reason/lock_pid/lock_age/defer_held 齐 | ✅ |
| restart_cap | restart_day 2026-11-20、count **1/6**、last_restart 23:42:34，跨零点未翻 | ✅ |
| 计划任务 | 8 项全 Ready/RC0（DailyCycle 23:20 / DataQualityGate 06:25 / ShapeReport 06:35 / ObservabilityCenter 07:05 / PreCycleAuditGate 22:45 / PreLaunch_FreeMemory 22:50 / WB_DataCycleSentinel / WB_WorkflowSnapshot） | ✅ |
| 审计门 | `pre_cycle_audit_exit.json` status=finished、exit_code=**0**（GATE_PASS）、updated_at 23:42:19 早于主链启动 23:42:34；`results/pre_cycle_audit_20261120.md` 「结论 FAIL=0 WARN=2 可以启动」「ALL_SELFCHECK_PASS」「RESULT 41 PASS/0 FAIL」；连续 **11 轮** | ✅ 一次过门无 BLOCK/defer |
| daily_check | `reports/daily/daily_check_2026-11-20.md`：过程监控 pass、PSI 五位置全 ok（0.0159/0.014/0.009/0.0268/0.0127）、数据面体检 ok、Git 节 warn（28 改/7 未跟踪）；P3/pytest 审计时刻 fail 1 经 verify-only recheck PASS 放行（见 §6 注） | ✅ |
| BUG 模式 fail | 12 个（10 静默 except + 2 globals），连续 **14** 轮 DEBT 白名单 | 历史存量，非本轮新缺陷 |
| 边缘门 | INSUFFICIENT_DATA（影子语料 1/30、剔除 12 条回退污染裁决） | 积累期，非缺陷 |
| mechanism_events | confirmed 事件 **0**（2 事件全 suspected；confirmed 字样仅出现在 schema/文档串） | ✅ |

> 注：`results/pre_cycle_audit_20261119.md` / `_pass1.md` 为昨日首轮 BLOCK→RVR PASS 历史，非本轮；本轮仅 `20261120.md` 一份，一次 GATE_PASS。审计 md 的「过程完整性闸门」detail 已显示 `全族系 α_fam=0.00200, 5位置×5尺度未越界` ⇒ C67 收紧改动已被本轮审计门加载生效（详见 §7）。

## 6 测试门禁与 A 类提交

| 项 | 实测 | 判定 |
|---|---|---|
| 全量 pytest | `pytest tests/unit --basetemp=F:/PL5/.tmp/pytest_basetemp_current -q` **3003 passed / 4 skipped / 287 warnings / EXIT=0**（737.17s，较上轮 2998 **+5** 零回归） | ✅ |
| +5 来源 | C67 新测试 `tests/unit/test_uniformity_family_gate.py` 5 用例全 PASSED（正向强漂移仍检出 / 反向缺数空结果不触发 / AST 接线锁） | 合规新增 |
| O-8 全量窗口 | EXIT=0，无硬失败；探针自写 `logs/information_sentinel.json` / `logs/o46_rank_signal.json` / 成本 `--json-out` 到 Temp 未触发哨兵 | ✅ |
| 干净窗口总闸 | `test_production_write_isolation.py` **66 passed / 硬失败 0** | ✅ |
| 定向锁 | 5 文件 **32 passed**（o37/iid_wording/strict_scoring_anchor_freeze/evolution_discipline/predict_delta0_baseline） | ✅ |
| smoke | `pre_deploy_smoke.py` exit 0「今晚 23:01 可安全加载新代码」 | ✅ |
| A 类提交 | `2139f39`（4 JSON：best_feature_config / best_hyperparams / data_version / strategy_combo_weights），**未 push** | ✅ §3.6 合规 |
| 成本 | 本轮 wall **8204s**；真特征工程 **1568.6s / 19.1%**（51 次调用，全量 49/命中 2，p50 30.5s）；`FEATURE_ENGINEERING` 标签 7 次实为训练整段（标签纠错） | 稳态 17–19% 带内 |

> 全量 pytest 与 A 类 commit 严格错峰（A commit 06:24:36 先完成、pytest 06:24:43–06:37:26）。daily_check 中 P3/pytest「收集 3401 通过 3395 失败 1」是审计时刻（22:45 前）的旧快照、且未解析出用例名，审计门已由 verify-only recheck rc=0 放行；本轮干净窗口全量 3003 passed 为权威，无回归。

## 7 修复与授权

本轮**未编辑任何生产 .py、未改门限、未 push、0 代码修复**。闸门本虽全绿（27/27 + finalize[] + 无 pipeline + 缓冲充足 + 漂移 0），但检出项全部落在 §7「只登记」类别：

1. **C67 全族系收紧改动（本轮核心，只登记不代提交）**：并行会话于 11-20 08:23 修改 `scripts/pre_cycle_deep_audit.py`（+65/−9，新增 `family_wise_drift` 纯函数，把跨 5 位置×5 尺度的 uniformity 扫描从单位置族内校正改为全族系 α/(P×K)，避免 i.i.d. 工作假设下 FWER≈22% 的周期性伪 WARN），配套未跟踪新测试 `tests/unit/test_uniformity_family_gate.py`。mtime 早于本轮启动、审计 md detail（`α_fam=0.00200, 5位置×5尺度未越界`）证实**已进入本轮审计生产**。trust-but-verify：新版只收紧误报不取消告警（强漂移仍检出正向用例通过）、缺数 fail-closed 到不触发、AST 接线锁确认生产调用方已接；全量 +5 零回归。**这是收紧而非放宽判据，合规**；但改动非 A 类 models/ JSON、属并行会话未提交工作树，按红线「自动化定时 commit 工作树（唯一例外 §3.6）」**不代为 commit**，登记并报告客户决定是否正式提交。
2. **O-132** ΣP 2 位越（qian/ge）——展示判据需重定稿，不改门限、不实施。
3. **O-62** selfheal exit 2——红线，无人工授权不重启。
4. **GBK 混入** 17 行——展示语义类、未达连续 3 轮、无影子证明，只登记。
5. **BUG 模式 fail / σ suspected / FreeMemory 22:50 三方不一致 / TOPK 并列 / degenerate_shadow / FUSION-ARB 硬契约回退 / COPULA-RAMP**——历史常态或内置诊断，非缺陷。

最大编号仍 **O-132**，本轮不造新号。

## 8 结论

🟢 **通过（有条件）**。主链 27/27 全终态、产出齐全、审计连续 11 轮 GATE_PASS、0 崩溃、0 回归；全量 pytest 3003 passed（+5）零回归、总闸干净窗口 66 passed、定向锁 32、smoke exit 0、A 类 `2139f39` 未 push。O-132 维持 2 位越、GBK 17 行、O-62 陈旧均为登记项，不改门限、不实施、不造新号。**唯一需客户拍板**：C67 全族系收紧改动已进入审计生产但未提交（非 A 类，复检不代提交）——请决定是否正式 commit。下轮关注：C67 是否提交、O-132 演化、GBK 是否连续 3 轮、全量回归趋势、σ suspected 演化。
