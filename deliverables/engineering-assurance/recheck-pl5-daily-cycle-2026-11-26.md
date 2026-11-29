# PL5 日循环复检报告 — 2026-11-26（目标期号 2026316）

🟢 **通过（有条件）** —— 29/29 全终态、产出齐全、审计一次 GATE_PASS（连续 15 轮）、0 崩溃、0 回归；**0 代码修复 / 0 生产 .py 改动**（闸门全绿但检出项全落 §7「只登记」）；A 类入库 `778a862`（4 JSON 未 push）。跨 1 期（末行 2026314→2026315→目标 2026316）。

| 项 | 结论 | 关键证据 |
|---|---|---|
| 分支 / remote | `fix/dtz-stage1-nonhotpath` / 空（禁 push） | git 实测 |
| 漂移 | exit **0**（34 M 已跟踪其中 .py 0、生产 .py 0；17 未跟踪） | `_recheck_worktree_drift.py --launch "2026-11-25 23:16"` |
| 主链窗口 | banner 23:16:29 × start_time 23:16:30.28（差 1.3s）；finalize 01:27:52 | wall **7882.2s**（带内 7500–9000） |
| 主链终态 | tasks **29/29** 全 completed、workflow_status=completed、finalize `pending_or_failed=[]`、末段全 SUCCESS、Z/W 未出现、INNER 0/0 | workflow_state.json + 日志 :202776 |
| cycle_invariants | generated_at 01:27:52、passed=True、6/6 checks True | logs/cycle_invariants.json |

## §2 产出齐全性

| 项 | 实测 | 判定 |
|---|---|---|
| prediction_archive 目标条目 | 2026316 在库（predicted_at 01:25:19，actual=None 未开奖） | ✅ |
| top_k ≡ argsort(-fused_probs)[:8] | wan/qian/bai/shi/ge **5/5 精确** | ✅ |
| 归档比对 probabilities[i] vs round(fp[top_k[i]],4) | maxdiff **0.00e+00**（硬门 1.5e-4） | ✅ |
| ΣP（8 probabilities 之和） | wan .8464 / qian .8453 / **bai .8705 越上界** / shi .8329 / ge .8509 | ⚠ O-132 |
| 邮件 HTML | `data/archive/reports/email_2026316.html` 存在，section **5/5**、div **237/237**、footer 无 datetime/None/{{、「覆盖保证说明」在位 | ✅ |
| 邮件双证据 | system.log「✓ 邮件发送成功」>0（01:27:03）+ email_send_lock.json status=sent | ✅ |
| 契约真源 | models/enhanced_predictor_v10.pkl 顶层 feature_cols **171** | ✅ |
| 模型层状态 | `_recheck_model_layer_state.py` 正常（ΣP top8 .8329–.8705，SP_BAND :37 / 判据 :134 未动） | ✅ |
| fusion_trace | 2026316 数字型期号 **+5 行** | ✅ |

**O-132（只登记不改门限）**：本轮 **1 位 ΣP 越上界 bai=0.8705**（上轮 4 位越 wan/qian/bai/shi）；恒等式 Σfused=1.0000、`p_after_swb → p_final |Δ|=0`（5/5 位，fusion_trace 实测）证明越界源自 fused 分布本身、**非后处理扰动**。根因行号第二命令实测：`src/core/models/enhanced_predictor.py:3383`(:_snap_after_swb) / `:3675`(trace) / `:3550`(probabilities)，与 `77fd22e` +2 后一致。属展示判据需重定稿，复检轮不改门限。

## §3 数据新鲜度 / 统计探针

| 项 | 实测 | 判定 |
|---|---|---|
| 配对串 | 截止 2026315 / 目标 2026316，差恰 1 | ✅ |
| continuity | exit 1 常态；断号恒 **5 期** `[2026190,2026202,2026203,2026224,2026233]` 未增加，落后=无 | ✅ |
| 任务22 | 【任务22】在日志、`[LAO]` A=5(有效5) B=29 M=2 无乱码、history 每轮+1（ts 2026-11-26T01:27:33） | ✅ |
| pvoted | n=**98** / p_fwer=**0.24269** / periods_needed=588（上轮 97/0.22854）；n<100 不立项 | ✅ |
| data_quality_gate | exit 0、severity=ok、reasons=[] | ✅ |

**信息哨兵（只报主臂）**：n=**92**、σ̂=0.008375、主臂 LLR(H1=.105)=**−13.729** NO_INFORMATION、BF01≈**21.1**、σ suspected=**False**、alert=False。LLR 变化 −13.044→−13.729 = **−0.685**（跨 1 期，新增 2026315 单步 + σ̂ 0.008390→0.008375 全序列重算），非跳变。次级位置 ge 的 INFORMATION_DETECTED 未做多重比较、不告警、不占 α、不宣称发现信号。

**统计口径复算**（禁「命中 X/5」下结论，可比期＝有 fused+有开奖；纯标准库只读脚本，逐位精确复现上轮）：

| 窗口 | 实测 | 归因 / 复现 |
|---|---|---|
| 上轮全部可比期（end2026313） | 2026222–2026313 / 90期 / 450观测 / 348命中 / p̂=0.773333 / z=−1.4142 / 名次 5.5000 / MDE80=0.052827 | 与上轮报告逐位精确复现 ✅ |
| **上轮全部可比期（end2026314）** | 2026222–2026314 / 91期 / 455观测 / 353命中 / p̂=0.775824 / z=−1.2892 / 名次 5.4571 / MDE80=0.052536 | 与上轮报告逐位精确复现 ✅ |
| **本轮全部可比期（end2026315）** | 2026222–2026315 / **92期 / 460观测 / 356命中 / p̂=0.773913 / z=−1.3988 / 名次 5.4674 / MDE80=0.052250** | +1 期 5 观测 3 命中（2026315：bai r1、ge r6 命中，wan/qian/shi 未中）；结论不变（与 i.i.d. 不可区分） |
| 本轮末 85 期（end2026315） | 2026230–2026315 / 425 / 330 / p̂0.776471 / z−1.2127 / rank5.4447 / MDE80 0.054359 | 同窗滑 1 期 |

## §4 错误扫描（两种口径不可混）

| 口径 | 实测 | 判定 |
|---|---|---|
| ①主链文件内切轮（daily_cycle_run_PROD_20261125.log，202777 行） | Traceback 0 / CRITICAL 0 / ERROR 0；GBK 严格 UTF-8 **0 行**混入 | ✅ |
| ②完整探针窗 22:20–07:05（system.log，in-window 34089） | ERROR 0 / CRITICAL 0 / INNER-FAILED 0 / INNER-DEGRADED 0；WARNING 30 全为设计态（agent_framework 可选缺失、C++ 未编译回退、TOPK-MARGIN 5、COPULA-RAMP 5、O35/SSWITCH 等） | ✅ |

设计态留痕非缺陷：COPULA-RAMP、TOPK-MARGIN、FUSION-ARB 硬契约回退锚（`src/core/fusion/weight_arbiter.py:1356` 实测，旧 :1198/:1224 作废）、degenerate_shadow、PyTorch 导入失败、实验 retired。

## §5 自愈层

| 项 | 实测 | 判定 |
|---|---|---|
| guard / keepalive 唯一性（精确匹配独立参数结尾） | guard pid 7080 ×1、keepalive pid 10124 ×1（均 11-24 16:11 启动） | ✅ |
| pipeline 进程 | 0（psutil 排除 --task/--wake-only/--status，主链已终态） | ✅ |
| selfheal freshness | exit **0**（新鲜，monitor/*.py 最新 11-24 15:25 早于两进程启动）；O-62 红线不重启 | ✅ |
| restart_cap | restart_day 2026-11-25、restart_count **1/6**、last_restart 23:16:29（跨零点未翻） | ✅ |
| defer 日志 | 审计期 defer（blocked=False reason=pre-cycle audit running lock_pid=8008 lock_age 851→1162s），主链 GATE_PASS 后 23:16 拉起 | ✅ |
| 计划任务 | **8 项**全 Ready/RC0：DailyCycle 23:20、DataQualityGate 06:25、ShapeReport 06:35、ObservabilityCenter 07:05、PreCycleAuditGate 22:45、PreLaunch_FreeMemory 22:50、WB_DataCycleSentinel、WB_WorkflowSnapshot | ✅（FreeMemory 22:50 三方不一致待放行） |

## §6 审计门

| 项 | 实测 | 判定 |
|---|---|---|
| pre_cycle_audit_exit.json | status=finished、exit_code=0（GATE_PASS） | ✅ |
| 审计 md | `results/pre_cycle_audit_20261125.md` mtime 23:15:24 早于主链 23:16:29；放行判定 **GATE_PASS**（连续 15 轮）、单轮无 BLOCK 无 defer 误判 | ✅ |
| daily_check 关键节 | 过程监控 pass（process_status=normal、违规=0、KL 五位置 ok、PSI 五位置全 ok）；数据面体检 severity=ok rows=7789 gaps=0 dup=0 越界=0；Git warn 常态；Pytest 全量 3559/3564 pass | ✅ |
| BUG 模式检测 | fail 14 项（10 静默 except + 4 其他），连续 **18** 轮 DEBT 白名单（P3 WARN 不阻塞），非本轮新缺陷 | ⚠ DEBT |
| edge_promote_gate | INSUFFICIENT_DATA（影子语料积累期 1/30，非缺陷） | ✅ |
| mechanism_events | 2 事件、confirmed **0**（全 suspected） | ✅ |

## §7 修复护栏裁决

**硬闸门全绿**（workflow completed + 29/29 + finalize[] + 无 pipeline + 漂移 exit 0 + 距 23:01 充足缓冲），但本轮检出项分级后全部落「只登记」：ΣP 越上界=判据类（O-132）、BUG 模式 fail=DEBT 白名单、Bandit LOW 45=门限类、FreeMemory 22:50=待放行、GBK 0 行=未达连续3轮——**无真缺陷需修，0 代码改动**。无红线触碰。

## §8 测试验证与 A 类入库

| 项 | 实测 | 判定 |
|---|---|---|
| 全量 pytest（tests/unit --basetemp） | **3166 passed / 4 skipped / 287 warnings / EXIT=0**（628.85s，与上轮持平零回归） | ✅ |
| 全量窗口 O-8 | 硬失败 1 = `logs/learning_artifact_commit.json 1447→1357`（**复检自身 dry-run 与 pytest 窗口重叠所致**，环境坑 11-23 已载；非测试写生产） | ⚠ 归因明确 |
| 总闸（干净窗口，A apply 后） | `test_production_write_isolation.py` **66 passed / 硬失败 0** → 证伪 ✅ | ✅ |
| 定向锁 5 文件 | **66 passed**（`test_o126_review_kb_reconciled` / `test_o37_logger_namespace` / `test_evolution_discipline` / `test_iid_wording_source_lock` / `test_action_verifier`） | ✅ |
| smoke | `pre_deploy_smoke.py` exit 0（"今晚 23:01 可安全加载新代码"） | ✅ |
| A 类入库 | `commit_learning_artifacts.py --apply` → **`778a862`**（4 JSON：best_feature_config / best_hyperparams / data_version record_count 7789→7790 / strategy_combo_weights；禁 push） | ✅ |

## §9 观察项与已登记未做（禁当新缺陷）

- **O-132**：本轮 1 位越（bai .8705）；判据/展示语义类只登记根因+候选 patch，不改门限。
- **GBK 混入**：本轮 **0 行**（202777 行 UTF-8 全通过），写者链未改、未达连续 3 轮，只登记不实施不造号，勿读成「已修复」。
- **BUG 模式 fail** 连续 18 轮 DEBT；**σ suspected=False** 属内置诊断、alert=False 不占 α；**FUSION-ARB/TOPK-MARGIN/COPULA-RAMP/degenerate_shadow** 设计态。
- **成本**：真特征工程 1468.5s = **18.6%**（`cycle_cost_audit.py --log`，稳态 17–19%），wall 7882s 带内。
- 已闭环勿再当待办：`77fd22e`/`3f03677`/`43e0a10`（11-24 新提交已在生产）、`bc07418`(C67)、`428cfc1`+`05c8d29`+`6200668`、`cdaabee`、`fbdb5c3`、`20838bd`、`e0eb941`、`38ab5ab`、`eb220a2`、`14a9699`、`6b6f5c6`。
- 已登记未做：O-128c、O-126d、ai_instruction_ledger 三件套、guard 烧满配额、提交前 ruff 守门缺口、O-132 判据重定稿、O-62 授权重启、FreeMemory 触发时间迁移（待放行）。本轮不造新编号（最大 O-132）。

---
*生成：2026-11-26 06:37 · 分支 `fix/dtz-stage1-nonhotpath` · 复检窗口 22:20–07:05 · 全部 file:line 经第二命令实测*
