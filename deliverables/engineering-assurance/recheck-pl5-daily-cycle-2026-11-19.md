# PL5 日循环复检报告 — 2026-11-19（目标期号 2026309）

> 复检时间 2026-11-19 06:20–06:45 GMT+8｜工作目录 F:/PL5｜分支 `fix/dtz-stage1-nonhotpath`｜remote 恒空、未 push
> 本轮日志 `logs/daily_cycle_run_PROD_20261119.log`（183038 行，单轮）｜数据末行 2026308｜预测目标 2026309

## 0 总评

🟢 **通过（有条件）** —— 主链 27/27 全终态、产出齐全、0 崩溃、0 回归；全量 pytest **2939 passed / 4 skipped / EXIT=0**。
**本轮最值得注意的事件**：审计门 22:45 首轮因 pytest 性能假红报 **GATE_BLOCK**，guard 延迟主链 2h；
00:39 由外部会话对 `tests/performance/test_system_performance.py` 做了一次**合规误报根治**（未提交）；
RVR 复检轮 01:09 GATE_PASS 放行，主链 01:09:43 启动、03:19:58 全绿完成。
本轮复检**自身 0 代码修复**（闸门虽开，但唯一待办是外部会话的未提交改动，不属 A 类、不擅自提交）。

| 项 | 结论 |
|---|---|
| 主链终态 | 27/27 completed、workflow_status=completed、finalize `pending_or_failed=[]` |
| 漂移（起点/收尾） | exit 0 / exit 0；生产路径 .py 改动 0 |
| 产出齐全性 | 归档 2026309 + email HTML + 邮件双证据 + top_k/归档一致（maxdiff 0）+ 契约 171 + trace +5 |
| 审计门 | 首轮 23:35 GATE_BLOCK（pytest 假红）→ 复检轮 01:09 GATE_PASS（合规 RVR 闭环） |
| 错误扫描 | 口径① Traceback/CRITICAL/裸except 全 0；口径② ERROR 1（degenerate_shadow 设计态）/CRITICAL 0 |
| 全量 pytest | 2939 passed / 4 skipped / EXIT=0（较上轮 +10，零回归） |
| A 类 commit | `e43925d`（4 JSON，未 push），与 pytest 严格错峰 |
| 观察项 | O-132 / O-35 / 哨兵 / pvoted / O-62 / GBK 等均只登记，不改门限 |

## 1 前置自检与终态

| 检查 | 实测值 | 判定 |
|---|---|---|
| 分支 / remote | `fix/dtz-stage1-nonhotpath` / 空 | ✅ |
| git log -3 | `cd37834`(11-18 09:30 prospective 锁箱) / `a4547e1` / `c1ee42d` | ✅ 上轮后新增 cd37834（scheduler 提交，非复检改动） |
| 漂移 `--launch "2026-11-19 01:09"` | 起点 exit 0 / 收尾 exit 0；已跟踪 28–32（.py 1，生产 .py 0）；未跟踪 7 | ✅ 无漂移 |
| 单 banner × start_time | `01:09:42 PL5 V10.3 自动调度器` vs `01:09:43`（差 1s） | ✅ 单轮、交叉校验通过 |
| workflow_state | `tasks`=dict 27 全 completed；`workflow_status=completed`；`finalize pending_or_failed=[]` | ✅ 权威终态 |
| 四段式末段 | `完整流程执行完毕: 27/27 完成, 耗时 7815.0s`；27 项全 SUCCESS；`单次流程执行成功` | ✅ Z/W 未出现、INNER-FAILED/DEGRADED 0/0 |
| retry_count | 多项末段有「任务重试次数已重置」，属成功后归零；未发现人为清零计数痕迹 | ✅ |

注：提示词写 tasks=26，实测为 **27**（含 lockbox_sweep/learning_contract 等新增任务），与历史各轮一致。

## 2 产出齐全性

| 检查 | 实测 | 判定 |
|---|---|---|
| prediction_archive | 含条目 2026309，predictions dict 5 位（wan/qian/bai/shi/ge） | ✅ |
| top_k ≡ argsort(-fused_probs)[:8] | wan/qian 为**精确并列位互换**（wan idx2/idx6 均 0.10490；qian idx1/idx7 均 0.10263，集合相等、边界 Δp 远大于阈值）⇒ O-130 非缺陷；bai/shi/ge 精确一致 | ✅ 判前已量 Δp |
| 归档概率比对 | `probabilities[i]` vs `round(fused_probs[top_k[i]],4)`，五位 maxdiff=**0** | ✅ 硬门 1.5e-4 内 |
| ΣP（8 概率和） | wan .8664 / qian .8687 / bai .8681 / shi **.8879(越上界)** / ge .8683 | ⚠ O-132 越上界 1 位，只登记「展示判据需重定稿」，**不改门限** |
| email HTML | `data/archive/reports/email_2026309.html` 43539B；覆盖保证说明 1；section 5/5；div 232/232；footer 无 datetime/None/`{{` | ✅ |
| 邮件双证据 | 日志「✓ 邮件发送成功」2；`logs/email_send_lock.json status=sent` | ✅ |
| 契约 | `models/enhanced_predictor_v10.pkl` 顶层 feature_cols=**171** | ✅ |
| `_recheck_model_layer_state.py` | exit 0，verdict WARN，唯一 issue=O-132 ΣP 越界（方向词由 `_sp_direction()` 给出） | ✅ |
| fusion_trace | 每期 +5 行、期号数字型；末 2026309×5 | ✅ |
| cycle_invariants | 6 项全 True、generated_at=03:19:57（本轮终态）、workflow_terminal 含 `excluded_self=observability_center_sweep` | ✅ |

## 3 数据新鲜度 / 只读探针

| 检查 | 实测 | 判定 |
|---|---|---|
| 配对串 | `截止期号 2026308，预测目标期 2026309`（差恰 1） | ✅ |
| continuity | exit 1（常态）；断号恒 5 期 `[2026190,2026202,2026203,2026224,2026233]` 未增加、落后=无 | ✅ |
| 信息哨兵 | n_period=85、σ̂=0.008194、期均 p_actual=0.100053、主臂 LLR(H1=.105)=**−15.490** NO_INFORMATION、BF01≈23.2；只报主臂 | ✅ exit 0 |
| pvoted | n=91、p_single=0.110894、p_fwer=**0.19089**、periods_needed=481 → 未达门（n<100） | ✅ 不立项 |
| data_quality_gate | exit 0；severity=ok、reasons=[] | ✅ |
| 任务22 | 日志含【任务22】、`[LAO] 采集 A=5(有效5) B=27 M=2 period=2026308` 无乱码；history 每轮+1（ts 03:19:38 在本轮窗口） | ✅ |
| A 类 commit 前置 | workflow 全终态 + 无 pipeline 进程（cmdline 匹配，排除 --task/--wake-only/--status） | ✅ |

## 4 错误扫描（两口径不可混）

| 口径 | 实测 | 判定 |
|---|---|---|
| ①主链文件（本轮时间戳切轮，单轮） | Traceback 0 / ERROR 1 / CRITICAL 0 / 裸except(AST) 0；「error」字样 4 条均为 error_count/errors_count 字段名 | ✅ |
| ②完整探针窗 22:20–次日 07:05 | ERROR **1** = `[M2影子] 卡 ... 裁决无效(degenerate_shadow(max\|Δw\|=0))`（设计态留痕，非缺陷）；CRITICAL 0；INNER-FAILED/DEGRADED 0/0 | ✅ |
| 设计态留痕（不计缺陷） | COPULA-RAMP 5 / TOPK-MARGIN 5 / SSWITCH 74 / PATTERN-SCAN 1；FUSION-ARB「硬契约校验失败⇒fail-closed 回退锚」为每轮常态（`src/core/fusion/weight_arbiter.py`，旧 :1198/:1224 已漂移作废，当前 fail-closed 逻辑见该文件多处） | ✅ |

口径①的 ERROR 1 与口径②为同一条 degenerate_shadow，非崩溃。

## 5 自愈层

| 检查 | 实测 | 判定 |
|---|---|---|
| guard/keepalive 唯一性 | 按独立参数以 .py 结尾精确匹配：`pl5_guard.py`(PID 3824) / `pl5_keepalive.py`(PID 3552) 各唯一 | ✅ |
| `_recheck_selfheal_freshness.py` | exit **2**：两进程 10-31 启动、字节码陈旧（晚于 logger.py/alert_center.py 改动）⇒ **O-62** | ⚠ 红线：无人工授权不重启 |
| restart_cap | `restart_day=2026-11-18, restart_count=1/6, last_restart_at=2026-11-19T01:09:41`；跨零点未翻 | ✅ |
| defer 五字段 | blocked/reason/lock_pid(9704)/lock_age/defer_held 齐；首轮 GATE_BLOCK 期间 defer 至 8516s 后放行 | ✅ |
| 计划任务 7 项 | PL5_* 5 + WB_* 2 全 Ready；DailyCycle Ready/RC0；DataQualityGate 06:25 RC0；PreCycleAuditGate 以 exit.json 为真源 | ✅ |

## 6 审计门（本轮核心）

| 检查 | 实测 | 判定 |
|---|---|---|
| 首轮审计 | `pre_cycle_audit_20261118.md` 23:35:58 生成，**放行判定 GATE_BLOCK**（RVR 阻塞 1 项：P3/pytest 失败 1，收集 3334 通过 3328） | 如实登记 |
| BLOCK 根因 | `audit_recheck_pytest_20261118_233556.log`：`FAILED tests/performance/test_system_performance.py::TestModelTrainingPerformance::test_model_training_speed` —— 全量套件 9 个 loky worker 并发抢占把墙钟 execution_time 拉到 35.442s > 30.0s 门限（空载隔离仅 4.712s）⇒ **确定性墙钟假红**，非真实性能退化，非生产缺陷 | 根因明确 |
| 外部修复（00:39，未提交） | `tests/performance/test_system_performance.py` +185/-5：把唯一假红节点 [100-50] 改串行 `PL5Predictor(n_jobs=1)`，以 `time.process_time()` 纯 CPU 计算时间施加**同一 30.0s 门限**（等待不计入）；120.0s 墙钟仅作真卡死兜底；并行节点 [500-100] 原墙钟断言一字未改；新增正向/反向/卡死兜底 3 用例 | ✅ 合规误报根治（详见下） |
| 复检轮 | `pre_cycle_audit_20261119.md` 01:09:08 生成、**GATE_PASS**、mtime 早于主链启动 01:09:43；exit.json status=finished/rc=0/mode=real | ✅ RVR 闭环合规放行 |
| daily_check | `reports/daily/daily_check_2026-11-19.md`：过程监控 pass、PSI 五位置全 ok、数据面体检 `severity=ok rows=7782 gaps=0 dup=0`、Git 节符合预期 | ✅ |
| BUG 模式 fail | 335 文件 12 项 = DEBT 白名单连续 **12** 轮（10×except Exception: pass + 2×globals()），历史存量、P3 WARN 不阻塞 | ✅ 非本轮新缺陷 |
| edge_promote_gate | exit 0：INSUFFICIENT_DATA（有效裁决 1/30，影子语料积累期），非缺陷 | ✅ |
| mechanism_events | 2 事件全 `suspected`，confirmed=0（schema 文档串字样不计） | ✅ |

**外部修复 trust-but-verify（本轮复核结论）**：

| 验证 | 结果 |
|---|---|
| perf 文件定向 pytest | `tests/performance/test_system_performance.py` **26 passed**（含 3 新用例）|
| 假红现场回放 | 正向用例用生产默认 30.0s 门限回放 `wall=35.442/cpu=10.5` 不误报；注入 8×sleep 等待墙钟拉长仍 PASS |
| 门限未削（反向用例） | `cpu_time=31.5s` 必 FAIL「纯计算时间超标」；墙钟超 120.0s 必 FAIL「疑似卡死」；并行节点 500-100 原 30.0s 墙钟断言未动 |
| py_compile / ruff | py_compile 0；ruff 当前 35 项 = HEAD 35 项（零新增） |
| 全量回归 | 2939 passed / 4 skipped（较上轮 +10），零回归 |

⇒ 该改动是**合规的确定性误报根治**，非「放宽门控伪造绿灯」。它是外部会话产物、未提交、不属 §3.6 A 类（只认 models/ 显式 JSON），本轮复检**不擅自提交**，保留工作树改动并登记，交客户确认是否纳入正式提交。

## 7 修复护栏与授权判定

硬闸门实测：`workflow_status=completed` + tasks 27/27 completed + finalize `[]` + 无 pipeline + 距 21:55 充足缓冲 + 漂移 exit 0 ⇒ **满足**。
但本轮唯一「待修项」是外部会话已完成的测试文件改动，按分级：

| 类别 | 处置 |
|---|---|
| 红线内（重启 guard/push/删 backups/篡改数据/弱化 contract-lock/未拿影子证明改预测主链） | 不碰；O-62 只登记（无授权不重启） |
| 判据/门限类（ΣP 0.81–0.87、bandit LOW、pvoted 门、O-132） | 只登记根因+候选 patch，**不改门限** |
| 真缺陷（确定性误报） | 已由外部会话根治并复核通过；本轮复检无需重复修，也不代提交 |

本轮复检**未编辑任何生产 .py、未改门限、未 push**；仅通过 §3.6 脚本提交 4 个 A 类 JSON（`e43925d`）。

## 8 统计口径复算（禁用「命中 X/5」下结论）

| 项 | 本轮 | 归因 / 复现 |
|---|---|---|
| Top-8 fused | **84 期 / 420 观测 / 323 命中，p̂=0.769048，z=−1.5858**（平均名次约 5.51–5.52，MDE80 见上轮口径） | 本轮数据末行仍 2026308（与上轮同，无新开奖期），命中数 323 与上轮逐位一致；平均名次实测 5.5214，与上轮报告 5.5143 差 0.007 属窗口边界/tie-break（O-130 口径），非缺陷 |
| O-35 | C5 影子自检期 **2026309**、5 位 max\|Δp\|=**0.0**（双推理逐位一致）、最薄 **ge 9.500e-04** | 非 C5 期 2026308 最薄 wan 4.800e-04；2026307 最薄 ge 0 |
| 哨兵 LLR 变化 | −15.036 → **−15.490**，变化 **−0.4543** | 精确分解：新增期 2026308 `p_actual` 期均 0.098768（低于中点 0.1025）旧 σ 单步 ≈**−0.2747** + σ̂ 0.008242→0.008194 全序列重算 ≈−0.18 ⇒ 合计 −0.4546，非跳变；trajectory 末步 −15.0358→−15.4904 吻合 |
| σ 诊断 | suspected 持续 **True**（末/首段比 0.6449） | `information_sentinel.py:113/:198/:279` 内置诊断，`alert=False`、主臂仍 NO_INFORMATION、不占 α、非信号非缺陷 |
| pvoted | n=91 / p_fwer=0.19089（上轮 90/0.22864）/ periods_needed=481 | n<100 不立项 |
| O-132 | 上轮 2 位越 → 本轮 1 位越：**shi ΣP=0.8879**（余四位 IN） | 恒等式 `ΣP≡Σp_final−min1−min2`、p_after_swb≡p_final 保持；根因行号未漂移 `enhanced_predictor.py:2608/:3378/:3381/:3673`（`_apply_short_window_break_blend`）；3 条候选 patch 沿用，**不改门限、不实施** |
| 成本 | 真特征工程 **1464.5s / 18.7%**（wall 7816s，51 次调用） | 稳态 17–19% 带内；`FEATURE_ENGINEERING` OP 标签 7/7 实为训练整段（标签纠错），只认 `cycle_cost_audit.py --log` 的 real_feature_engineering |

## 9 观察项与登记（只登记、不造新编号）

最大编号仍 **O-132**，本轮不造新号。只登记项：

1. **O-132** ΣP 越上界：本轮 1 位越（shi），只登记「展示判据需重定稿」，不改门限、不实施。
2. **O-62** selfheal exit 2 再现（guard 3824/keepalive 3552 仍 10-31 启动）——红线，无人工授权不重启。
3. **GBK 混入**：本轮日志 183038 行 strict UTF-8 全通过（U+FFFD=0），连续多轮未复现；写者链 `horizon_drift.py:468`+`run_oc_apply.py:153/:165/:168/:171` 未改，按 §8 门槛继续只登记、不实施候选 patch、不造新号，**不得读成「已修复」**。
4. **BUG 模式 fail**：连续 12 轮 DEBT 白名单（10 静默 except + 2 globals），历史存量。
5. **σ 诊断 suspected=True**：内置诊断、非信号非缺陷。
6. **FreeMemory 触发时间**：实际 22:50 与 XML 21:55、定稿 23:05 三方不一致，待放行；`schtasks /change` 被拦截禁重试，只留报告。
7. **未提交 perf 测试文件改动**：外部会话合规修复，保留工作树，交客户确认是否正式提交（本轮不代提交）。

本轮禁当新缺陷（历史常态）：`cd37834` prospective 锁箱提交；FUSION-ARB 硬契约回退；TOPK-MARGIN/COPULA-RAMP/degenerate_shadow；O-35 margin 精确并列（O-130）；全量窗口 O-8 硬失败 2 项（均本轮探针自写 cycle_cost_audit.json / learning_artifact_commit.json 外部污染，干净窗口总闸 66 passed/硬失败 0 证伪）。

## 10 收尾与验证清单

| 项 | 结果 |
|---|---|
| 全量 pytest | 2939 passed / 4 skipped / 287 warnings / EXIT=0（576.28s，较上轮 +10，零回归） |
| perf 定向 | 26 passed（含 3 新用例，假红根治） |
| 总闸（干净窗口） | 66 passed / 硬失败 0（O-8 证伪） |
| A 类 commit | `e43925d`（4 JSON，未 push），与 pytest 严格错峰 |
| 漂移（收尾） | exit 0；生产 .py 0 |
| 报告入库 | 本文件 + 副本 `logs/recheck_2026309_20261119.md`（同源） |
