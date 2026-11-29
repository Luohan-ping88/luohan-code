# PL5 日循环复检报告 — 2026-11-27（目标期号 2026317）

🟢 **通过（有条件）** —— 29/29 全终态、产出齐全、审计一次 GATE_PASS（连续 16 轮）、0 崩溃、0 回归；**0 代码修复 / 0 生产 .py 改动**（复检自身）；A 类入库 `83cea39`（4 JSON 未 push）。跨 1 期（末行 2026315→2026316→目标 2026317）。**本轮首要取证**：drift exit **2** —— 4 个生产 .py 的 data_fetch 去重改造（mtime 11-26 08:52–08:53，早于主链启动 23:16）未提交但已被本轮加载并正常运行，按红线不代提交、不回滚，只登记待客户裁决。

| 项 | 结论 | 关键证据 |
|---|---|---|
| 分支 / remote | `fix/dtz-stage1-nonhotpath` / 空（禁 push） | git 实测 |
| 漂移 | exit **2**（4 生产 .py 未提交、已进入本轮生产；34 M 已跟踪、19 未跟踪） | `_recheck_worktree_drift.py --launch "2026-11-26 23:16"`；git reflog -3 HEAD=`778a862` 未变 |
| 主链窗口 | banner 23:16:16 × start_time 23:16:18（差 ~2s）；finalize 01:40:51 | wall **8672.9s**（带内 7500–9000） |
| 主链终态 | tasks **29/29** 全 completed、workflow_status=completed、finalize `pending_or_failed=[]`、末段全 SUCCESS、Z/W 未出现、INNER 0/0 | workflow_state.json + 日志 :183294/:183325 |
| cycle_invariants | generated_at 01:40:50.52、passed=True、6/6 checks True | logs/cycle_invariants.json |

## §0 首要取证：data_fetch 去重改造（drift exit 2）

工作树 4 个生产 .py + 1 个新测试 `tests/unit/test_datafetch_dedup.py` 未提交，mtime 11-26 08:52:52–08:53:28（**早于**本轮主链 23:16:16 启动），drift 判「已进入生产」。git reflog -3 确认 HEAD 仍 `778a862`（无新提交吞掉改动），属**并行会话白天遗留改动**，非本复检会话所为。

| 文件 | 改动 | 性质 |
|---|---|---|
| `src/core/data/collector.py` | +116/−16：删实例缓存；新增 `is_fresh_data_for_cycle()`(:644) + `get_data_for_cycle(force)`(:731) | 链首 force 重拉、下游判据命中读盘否则 fail-safe 回退 |
| `src/app/auto_scheduler_v8.py` | +4/−2：data_fetch 链首 `get_data_for_cycle(force=True)`、增量训练 `get_data_for_cycle()` | 调用点接线 |
| `src/app/tasks/training.py` | +2/−2：训练取数改 `get_data_for_cycle()` | 调用点接线 |
| `src/app/analyze_and_send.py` | +2/−1：分析取数改 `get_data_for_cycle()` | 调用点接线 |

**trust-but-verify 结论**：本轮日志 7 条痕迹实证改造已生效且行为正确 —— 23:16:19 链首 `force=True → update_data()` 联网重拉；23:48/00:34/01:39 三次下游「判据命中 → load_processed_data() 复用落盘数据」（latest_period=2026316），data_fetch 任务 SUCCESS、29/29 全绿、审计 P1 全 PASS。判据设计为只读（不写 workflow_state/data_version），新增测试含六类判据+反向用例（禁网哨兵）。**未见缺陷**。按 §7 红线「自动化定时 commit 工作树」（唯一例外 §3.6 A 类 JSON）与「未拿人工确认不 commit/不回滚」——**本复检不代提交、不回滚，只登记，待客户裁决**（与上轮清单第 2/8 条一致）。

## §1 主链终态 / §2 产出齐全性

| 项 | 实测 | 判定 |
|---|---|---|
| prediction_archive 目标条目 | 2026317 在库（predicted_at 01:38:10、source=precomputed_reuse、reconciled=False） | ✅ |
| top_k ≡ argsort(-fused_probs)[:8] | wan/qian/bai/shi/ge **5/5 精确** | ✅ |
| 归档比对 probabilities[i] vs round(fp[top_k[i]],4) | maxdiff **0.00e+00**（硬门 1.5e-4） | ✅ |
| ΣP（8 probabilities 之和） | wan .8661 / qian .8631 / **bai .8861 越上界** / shi .8501 / **ge .8806 越上界** | ⚠ O-132 |
| 邮件 HTML | `data/archive/reports/email_2026317.html` 存在，section **5/5**、div **237/237**、footer 无 datetime/None/{{、「覆盖保证说明」在位 | ✅ |
| 邮件双证据 | system.log「✓ 邮件发送成功」01:39:59 + email_send_lock.json period=2026317 status=sent | ✅ |
| 契约真源 | models/enhanced_predictor_v10.pkl 顶层 feature_cols **171** | ✅ |
| 模型层状态 | `_recheck_model_layer_state.py` exit 0（ΣP top8 .8501–.8861，SP_BAND :37 / 判据 :134 未动） | ✅ |
| fusion_trace | 2026317 数字型期号 **+5 行** | ✅ |

**O-132（只登记不改门限）**：本轮 **2 位 ΣP 越上界 bai=0.8861 / ge=0.8806**（上轮 1 位越 bai .8705）；恒等式 Σfused≈1.0000、`p_after_swb → p_final |Δ|=0`（5/5 位，fusion_trace 实测）证明越界源自 fused 分布本身、**非后处理扰动**。根因行号第二命令实测：`src/core/models/enhanced_predictor.py:3383`(:_snap_after_swb) / `:3675`(trace) / `:3550`(probabilities)，与上轮一致未漂移。属展示判据需重定稿，复检轮不改门限。

## §3 数据新鲜度 / 统计探针

| 项 | 实测 | 判定 |
|---|---|---|
| 配对串 | 截止 2026316 / 目标 2026317，差恰 1 | ✅ |
| continuity | exit 0；断号恒 **5 期** `[2026190,2026202,2026203,2026224,2026233]` 未增加，落后=无 | ✅ |
| 任务22 | 【任务22】在日志、history 每轮+1（ts 2026-11-27T01:40:28、period 2026316，落本轮窗口） | ✅ |
| verdict_history | 本轮按 cycle 追加 1 条（cycle 2026316，ts 01:40:49），现 3 条 | ✅ |
| pvoted | n=**99** / p_fwer=**0.24034** / periods_needed=592（上轮 98/0.24269）；n<100 不立项 | ✅ |
| data_quality_gate | exit 0、severity=ok、reasons=[] | ✅ |

**信息哨兵（只报主臂）**：n=**93**、σ̂=0.008460、主臂 LLR(H1=.105)=**−14.598** NO_INFORMATION、BF01≈**22.5**、σ suspected=**False**(ratio 0.8382)、alert=False。LLR 变化 −13.729→−14.598 = **−0.869**（跨 1 期，新增 2026316 + σ̂ 0.008375→0.008460 全序列重算），非跳变。次级位置 ge 的 INFORMATION_DETECTED 未做多重比较、不告警、不占 α、不宣称发现信号。

**统计口径复算**（禁「命中 X/5」下结论，可比期＝有 fused+有开奖；逐位精确复现上轮）：

| 窗口 | 实测 | 归因 / 复现 |
|---|---|---|
| 上轮全部可比期（end2026314） | 2026222–2026314 / 91期 / 455观测 / 353命中 / p̂=0.775824 / z=−1.2892 / 名次 5.4593 / MDE80=0.052536 | 与上轮报告逐位精确复现 ✅ |
| **上轮全部可比期（end2026315）** | 2026222–2026315 / 92期 / 460观测 / 356命中 / p̂=0.773913 / z=−1.3988 / 名次 5.4674 / MDE80=0.052250 | 与上轮报告逐位精确复现 ✅ |
| **本轮全部可比期（end2026316）** | 2026222–2026316 / **93期 / 465观测 / 358命中 / p̂=0.769892 / z=−1.6231 / 名次 5.4882 / MDE80=0.051968** | +1 期 5 观测 2 命中（2026316 新增开奖）；结论不变（与 i.i.d. 不可区分） |
| 本轮末 85 期（end2026316） | 2026232–2026316 / 425 / 328 / p̂0.771765 / z−1.4552 / rank5.4824 / MDE80 0.054359 | 同窗滑 1 期 |

## §4 错误扫描（两种口径不可混）

| 口径 | 实测 | 判定 |
|---|---|---|
| ①主链文件内切轮（daily_cycle_run_PROD_20261126.log，183326 行） | Traceback 0 / CRITICAL 0 / ERROR 0；GBK 严格 UTF-8 **0 行**混入 | ✅ |
| ②完整探针窗 22:20–07:05（system.log，in-window 34542） | ERROR 0 / CRITICAL 0 / INNER-FAILED 0 / INNER-DEGRADED 0；WARNING 30 全为设计态（agent_framework 可选缺失、审计 defer、TOPK-MARGIN 5、COPULA-RAMP 5、O35/SSWITCH 等） | ✅ |

设计态留痕非缺陷：COPULA-RAMP、TOPK-MARGIN、FUSION-ARB 硬契约回退锚（`src/core/fusion/weight_arbiter.py:1356` 实测，旧 :1198/:1224 作废）、degenerate_shadow、PyTorch 导入失败、实验 retired。

## §5 自愈层

| 项 | 实测 | 判定 |
|---|---|---|
| guard / keepalive 唯一性（精确匹配独立参数结尾） | guard pid 7080 ×1、keepalive pid 10124 ×1（均 11-24 16:11 启动） | ✅ |
| pipeline 进程 | 0（psutil 排除 --task/--wake-only/--status，主链已终态） | ✅ |
| selfheal freshness | exit **0**（新鲜，两进程均晚于 monitor/*.py；O-62 红线不重启） | ✅ |
| restart_cap | restart_day 2026-11-26、restart_count **1/6**、last_restart 23:16:16（跨零点未翻） | ✅ |
| defer 日志 | 审计期 defer（blocked=False reason=pre-cycle audit running lock_pid=2616 lock_age 1→8s），主链 GATE_PASS 后 23:16 拉起 | ✅ |
| 计划任务 | **8 项**全 Ready/RC0：DailyCycle 23:20、DataQualityGate 06:25、ShapeReport 06:35、ObservabilityCenter 07:05、PreCycleAuditGate 22:45、PreLaunch_FreeMemory 22:50、WB_DataCycleSentinel、WB_WorkflowSnapshot | ✅（FreeMemory 22:50 三方不一致待放行） |

## §6 审计门

| 项 | 实测 | 判定 |
|---|---|---|
| pre_cycle_audit_exit.json | status=finished、exit_code=0（GATE_PASS）、updated 23:16:06、mode=real | ✅ |
| 审计 md | `results/pre_cycle_audit_20261126.md` mtime 23:16:01 早于主链 23:16:18；放行判定 **GATE_PASS**（连续 16 轮）、单轮无 BLOCK 无 defer 误判 | ✅ |
| daily_check 关键节 | `reports/daily/daily_check_2026-11-26.md`：过程监控 pass（process_status=normal、违规=0、KL 五位置 ok、PSI 五位置全 ok）；数据面体检 severity=ok rows=7790 gaps=0 dup=0 越界=0；Git warn 常态 | ✅ |
| BUG 模式检测 | fail 14 项，连续 **19** 轮 DEBT 白名单（P3 WARN 不阻塞），非本轮新缺陷 | ⚠ DEBT |
| edge_promote_gate | INSUFFICIENT_DATA（影子语料积累期 1/30，非缺陷） | ✅ |
| mechanism_events | 2 事件、confirmed **0**（全 suspected，无 confirmed 状态事件） | ✅ |

## §7 修复护栏裁决

**闸门判定**：workflow completed + 29/29 + finalize[] + 无 pipeline ✓；但**漂移 exit 2**（4 生产 .py 未提交已进生产）⇒ 严格意义上修复闸门未全绿。本轮检出的唯一实质项是 data_fetch 去重改造（§0），其为并行会话合法优化、运行正常、无缺陷，且按红线不代提交/不回滚——**0 代码修复、0 生产 .py 改动**。其余检出项（O-132 判据类、BUG fail DEBT、FreeMemory 待放行、σ 内置诊断）全落「只登记」。无红线触碰。

## §8 测试验证与 A 类入库

| 项 | 实测 | 判定 |
|---|---|---|
| 全量 pytest（tests/unit --basetemp） | **3186 passed / 4 skipped / 287 warnings / EXIT=0**（591.31s，较上轮 3166 **+20** 零回归） | ✅ |
| 全量窗口 O-8 | 硬失败 1 = `logs/data_quality.json`（06:25 外部 DataQualityGate 写，环境坑 11-25 已载；EXIT=0 为警告级，非测试写生产） | ⚠ 归因明确 |
| 总闸（干净窗口、独立 basetemp、退出码直取） | `test_production_write_isolation.py` **66 passed / EXIT=0**（10.28s）→ 证伪 | ✅ |
| 定向锁 5 文件 | **66 passed / EXIT=0**（`test_o126_review_kb_reconciled` / `test_o37_logger_namespace` / `test_evolution_discipline` / `test_iid_wording_source_lock` / `test_action_verifier`） | ✅ |
| smoke | `pre_deploy_smoke.py` exit 0（"今晚 23:01 可安全加载新代码"） | ✅ |
| A 类入库 | `commit_learning_artifacts.py --apply` → **`83cea39`**（4 JSON：best_feature_config / best_hyperparams / data_version record_count 7790→7791 / strategy_combo_weights；禁 push） | ✅ |

**验证过程事故（非缺陷，已证伪）**：首轮总闸因与全量 pytest 复用同一 `--basetemp` 目录触发 66 errors（Errno 53/64 文件争用），且退出码经 `| tail` 管道误取为 0。按环境坑「Errno 53 属文件争用、隔 1–2min 复跑」，改用两个全新独立 basetemp + 退出码写文件直取重跑：总闸 66 passed/EXIT=0、定向锁 66 passed/EXIT=0，证伪成立。

## §9 观察项与已登记未做（禁当新缺陷）

- **O-132**：本轮 2 位越（bai .8861 / ge .8806）；判据/展示语义类只登记根因+候选 patch，不改门限。
- **GBK 混入**：本轮 **0 行**（183326 行 UTF-8 全通过），写者链未改、未达连续 3 轮，只登记不实施不造号，勿读成「已修复」。
- **BUG 模式 fail** 连续 19 轮 DEBT；**σ suspected=False** 属内置诊断、alert=False 不占 α；**FUSION-ARB/TOPK-MARGIN/COPULA-RAMP/degenerate_shadow** 设计态。
- **成本**：真特征工程 1460.9s = **16.8%**（`cycle_cost_audit.py --log`，稳态 17–19% 略低非退化），wall 8672.9s 带内。
- **data_fetch 去重改造（§0）**：4 生产 .py + 1 测试未提交已进生产，运行正常、无缺陷，按红线不代提交/不回滚，待客户裁决。
- 已闭环勿再当待办：`83cea39`(本轮 A 类)、`778a862`、`77fd22e`/`3f03677`/`43e0a10`（11-24 新提交已在生产）、`bc07418`(C67)、`428cfc1`+`05c8d29`+`6200668`、`cdaabee`、`fbdb5c3`、`20838bd`、`e0eb941`、`38ab5ab`、`eb220a2`、`14a9699`、`6b6f5c6`。
- 已登记未做：O-128c、O-126d、ai_instruction_ledger 三件套、guard 烧满配额、提交前 ruff 守门缺口、O-132 判据重定稿、O-62 授权重启、FreeMemory 触发时间迁移（待放行）、data_fetch 去重改造提交裁决。本轮不造新编号（最大 O-132）。

---

## §10 客户裁决补记（2026-11-27 08:09）

客户在复检报告交付后明确指令「修复并全部提交」⇒ §0 的 data_fetch 去重改造（4 生产 .py + 1 新测试）由「待客户裁决」正式转为**已提交入库**：

| 项 | 裁决前 | 裁决后 |
|---|---|---|
| 4 生产 .py + 1 新测试 | 待客户裁决（红线不代提交） | **已提交 `afdeec1`**（客户明确授权，非自动化定时 commit） |
| 工作树 | 34 M + 25 未跟踪 | **干净**（STATUS_COUNT=0） |
| drift | exit 2 | **exit 0**（无漂移） |

- 提交内容：59 文件 = 4 生产 .py + 1 新测试 + config + 28 models JSON + 23 deliverables + 3 历史审计 pyc；+58457/−31032。
- 护栏：显式 `git add` 分组（禁 `add -A`）、`commit -F`、**未 push**（remote 空）、回滚点 `83cea39`。
- 提交前验证：py_compile 0 / 全量 pytest 3186 passed / 总闸 66 / 定向锁 66 / smoke 0 / 无 pipeline 进程。
- 环境坑（basetemp 复用、退出码经管道误取）无代码落点，已固化于 automation prompt §【环境坑】11-27 条，非本次提交范围。
- **勿再报待裁决**：`afdeec1` 已闭环，下轮复检不得再把 data_fetch 改造列为待客户裁决/待办。

---
*生成：2026-11-27 06:52 · 裁决补记 08:09 · 分支 `fix/dtz-stage1-nonhotpath` · 复检窗口 22:20–07:05 · 全部 file:line 经第二命令实测*
