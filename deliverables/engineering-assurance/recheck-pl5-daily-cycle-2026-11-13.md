# PL5 日循环复检报告 — 2026-11-13（目标期号 2026303）

> 自动化轮（06:20 触发）｜工作目录 `F:/PL5`｜分支 `fix/dtz-stage1-nonhotpath`｜remote 恒空、未 push
> 数据末尾期号 `2026302`（2026-11-12，9 8 2 9 2）→ 预测目标期号 `2026303`
> 本轮日志 `logs/daily_cycle_run_PROD_20261112.log`（单 banner 23:13:47 → 01:27:06，16.8 MB / 193094 行）

## 结论

🟢 **通过（有条件）** —— 26/26 全终态、产出齐全、审计一次 GATE_PASS（连续 5 轮）、0 崩溃、0 回归；
**0 代码修复**（闸门 6 项全绿，但检出项全部落在 §7「只登记」类别）；A 类入库 `029a0be`（4 JSON，未 push）；10 项观察项只登记。

| 项 | 结果 |
|---|---|
| 主链 | 23:13:48→01:27:05，wall **7996.8s**（带内），26/26 SUCCESS，失败/依赖阻断/槽位超时全 0 |
| 漂移 | 起点 exit 0 / 收尾 exit 0；31 个已跟踪改动全 JSON、生产 `.py` **0** |
| 回归 | 全量 **2799 passed / 3 skipped / EXIT=0**（与上轮持平，零回归）；定向七锁 93 passed；smoke exit 0 |
| 修复 | **0 个 `.py` 改动**（判据/门限/红线/DEBT 白名单/设计态留痕，无「可实施真缺陷」） |
| 唯一 commit | §3.6 A 类 `029a0be`，仅 4 个 `models/` 显式 JSON |

## 0 前置自检

| 检查 | 实测 |
|---|---|
| 分支 / remote | `fix/dtz-stage1-nonhotpath` / `git remote -v` 空（**未假设 master**） |
| `git log -3` | `c15516a` / `3b709b4` / `fbdb5c3` |
| 起点漂移 `--launch "2026-11-12 23:13"` | `REAL_EXIT=0`：已跟踪 31（`.py` 0，生产路径 `.py` 0）、未跟踪 1、已进入生产=否 |
| 收尾漂移 `--launch "2026-11-13 06:20"` | `REAL_EXIT=0`，与 HEAD 一致 |
| banner × `start_time` | 单 banner（计数 1）23:13:47 vs `2026-11-12T23:13:48.404708+08:00`，差 **1.4s** < 120s ⇒ 可判定 |
| 并行会话摸底 | `git status --short`：31 个 M 全为 `models/*.json` + `config/scheduler_config_v8.json`（B 类运行态），未跟踪 1 = 上轮报告 md；无并行 `.py` 写入 |

## 1 主链终态

| 判据 | 实测 |
|---|---|
| `workflow_status` | `completed`；`tasks`(dict, **26**) 全 `completed`；`missed_tasks=[]`、`current_task=None` |
| finalize | `finalize_cycle: status=completed completed=26/26 pending_or_failed=[]` |
| 四段式末段 | `26/26 完成 … 失败 0 / 依赖阻断 0 / 未执行(槽位超时) 0`；末段无 Z>0 / W>0 |
| INNER | `[INNER-FAILED]` **0** / `[INNER-DEGRADED]` **0** |
| `scheduler_v8_status.json` | `last_run_success=true`、`last_failed_tasks=[]`、`last_timeout_tasks=[]`、`last_blocked_tasks=[]` |
| 切轮 | 日志头部为 23:13:47 本轮 banner，无昨日已闭环轮 finalize failed 行混入 |

`retry_count` 归零属成功后重置（日志多处「任务重试次数已重置」），按纪律**绝不清零计数**；本报告只以 finalize + 26/26 + INNER 为权威。

## 2 产出齐全性

### 2.1 归档与邮件

| 项 | 实测 |
|---|---|
| `prediction_archive.json` | 229 键，末 5 = `2026299…2026303`；含目标期；`predicted_at=2026-11-13T01:24:31.600219`、`source=precomputed_reuse`、`reconciled=False`（目标期未开奖，正常） |
| `fused_probs` 挂载 | 直挂 `predictions[pos]`（wan/qian/bai/shi/ge），非嵌套 |
| 邮件 HTML | `data/archive/reports/email_2026303.html`（44,279 B）；「覆盖保证说明」**1** 处；`<section>` **5/5**、`</div>` **232/232**；footer 无 `datetime`/`None`/`{{` 残留 |
| 邮件双证据 | `system.log`「✓ 邮件发送成功」3 条（本轮 `2026-11-13 01:26:17`）+ `email_send_lock.json` `{"period":"2026303","status":"sent"}`（ts→01:26:17.985） |
| 契约 | `models/enhanced_predictor_v10.pkl` 顶层 `feature_cols` = **171** |
| `_recheck_model_layer_state.py` | `verdict=WARN`，唯一 issue 为 ΣP 越界；方向词由 `_sp_direction()` 动态给出，判据 `:134` 与 `SP_BAND :37` 未动 |
| `fusion_trace.jsonl` | 2026303 **+5 行**，`period` 为 **int** 型（按数值解析，非字符串 grep） |
| `cycle_invariants.json` | `generated_at=2026-11-13T01:27:04.826231+08:00`、`passed=true`、`failed_checks=[]`、6 项全 True；`workflow_terminal` detail 含 `excluded_self=observability_center_sweep` |

### 2.2 top_k / 归档精度 / O-132 ΣP

| 位 | top_k ≡ argsort | 归档 maxdiff (硬门 1.5e-4) | ΣP | 0.81–0.87 |
|---|---|---|---|---|
| wan | 精确一致（tie 0） | 0 | 0.8334 | IN |
| qian | 精确一致（tie 0） | 0 | **0.8866** | **OUT（越上界）** |
| bai | 精确一致（tie 0） | 0 | 0.8331 | IN |
| shi | 精确一致（tie 0） | 0 | 0.8690 | IN |
| ge | 精确一致（tie 0） | 0 | 0.8443 | IN |

5/5 稳定序逐位全等、并列位 0 组（无需启用 O-130 的 Δp 裁决）；归档 `probabilities[i]` vs `round(fused_probs[top_k[i]],4)` 全局 maxdiff **0**。
ΣP 越上界仅记「展示判据需重定稿」，**复检轮不改门限**（O-132，见 §8.1）。

## 3 数据新鲜度与专项门

| 项 | 实测 |
|---|---|
| 配对串 | 多处「截止期号 2026302，预测目标期 2026303」，差 **恰 1** |
| `check_prediction_archive_continuity.py` | `EXIT=1`（常态）；断号恒 **5 期** `[2026190, 2026202, 2026203, 2026224, 2026233]` **未增加**，落后=无 |
| §3.5 信息哨兵（只读/venv） | `n_period=79`、`σ̂=0.008402`、期均 `p_actual=0.100037`、**主臂 H1=.105 LLR=−13.780 NO_INFORMATION**、`BF10=0.0458`（BF01≈21.8）、触界期 3、**exit 0**；未做多重比较，**不宣称发现信号** |
| §3.6 A 类入库 | 闸门前置（全终态 + `PIPELINE_ACTIVE=0`）成立 → `--apply` exit 0 → **`029a0be`**（`best_feature_config` / `best_hyperparams` / `data_version` / `strategy_combo_weights`），`commit -F`、**未 push** |
| §3.7 任务22 | 日志含【任务22】×1；`[LAO]` 无乱码；`oc_learning_artifacts_history.jsonl` 每轮 +1（末条 `ts=2026-11-13T01:26:48`、`period=2026302`、`n_period=79`，在本轮窗口内） |
| §3.8 pvoted | `n=85`、`best=fused_only`、`p_fwer=0.16619`、`periods_needed=419` → 未达门（须 p_fwer<0.05 且 n≥100 且样本外复现），维持不立项 |
| §3.9 `data_quality_gate.py` | `EXIT=0`；`logs/data_quality.json` `severity=ok` / `reasons=[]` / rows 7776 / gaps 0 |
| 归档对账（107 期口径） | Top-8 410/535=0.7664，期级聚类 SE 0.0171，t=−1.97；只作背景，不用于下结论 |

## 4 错误扫描（两口径不可混）

| 口径 | Traceback | ERROR | CRITICAL | 裸 except | 说明 |
|---|---|---|---|---|---|
| ① 主链文件本轮（23:13:47–01:27:06） | 0 | 0 | 0 | 0 | WARNING 18；8 条 `"error"` 字面量全为 `error_count=0` / `errors_count=0` 字段名 |
| ② 完整探针窗 22:20→07:05（34037 行） | 0 | **0** | **0** | — | WARNING 28 / TOPK-MARGIN 5 / COPULA-RAMP 5 / O35-MARGIN 75 / SSWITCH 74 / INNER 0/0 |

设计态留痕（非缺陷）：COPULA-RAMP 退化为单调斜坡 ×5、`[O-15][TOPK-MARGIN]` 薄边际 ×5、FUSION-ARB「硬契约校验失败 ⇒ fail-closed 回退锚」×5、PyTorch/agent_framework/C++ 核心可选依赖回退、`[O-29][PATTERN-SCAN]`。
口径② 上轮 ERROR 1（guard 自愈留痕）本轮 **0**。

## 5 自愈层

| 项 | 实测 |
|---|---|
| 常驻进程 | `pl5_guard.py` **pid 3824**、`pl5_keepalive.py` **pid 3552**，各 **1**（唯一；另 4 个是 bash 命令行含关键词，非 python 进程，已排除） |
| pipeline | `pl5_daily.py` / `auto_scheduler_v8` python 进程 **0** ⇒ `PIPELINE_ACTIVE=0` |
| `_recheck_selfheal_freshness.py` | **exit 2**（O-62：guard/keepalive 仍 10-31 启动、早于 `logger.py` 改动）；唯一破局=外部重启，**红线内，只登记不重启** |
| `restart_cap.json` | `restart_day=2026-11-12`、`count=1/6`、`corrupt_events=0`、`last_restart_at=23:13:47`；23:01 翻转、**跨零点未翻** |
| defer 日志 | 五要素齐：`blocked=False` / `reason=pre-cycle audit running` / `lock_pid=16024` / `lock_age=…` / `defer_held=…` |
| 7 项计划任务 | `PL5_DailyCycle` Disabled / 267011（预期）；`PL5_DataQualityGate` 06:25 Result=0；`PL5_ObservabilityCenter` 07:05 Result=0；`PL5_PreCycleAuditGate` 22:45 Result=0；`PL5_PreLaunch_FreeMemory` 21:55 Result=0；`WB_DataCycleSentinel` / `WB_WorkflowSnapshot` Result=0 |
| 启动锚点 | guard 在 GATE_PASS 后 23:13:47 拉起主链；23:01 是 Disabled 旧锚点，非真实启动 |

## 6 审计门

| 判据 | 实测 |
|---|---|
| `pre_cycle_audit_exit.json` | `status=finished`、`exit_code=0`（GATE_PASS）、`updated_at=23:13:29`，mtime **早于**主链启动 23:13:47 |
| `results/pre_cycle_audit_20261112.md:5` | **放行判定: GATE_PASS — 放行启动日循环**；`FAIL=0 WARN=1 可以启动日循环`；`RESULT: 41 PASS / 0 FAIL`；mtime 23:13:25 早于启动；连续 **5** 轮一次 GATE_PASS 无 pass1（末次 pass1 文件为 11-08） |
| `daily_check_2026-11-12.md` | 「过程监控」**pass**（process_status=normal、数据审计违规=0）；KL 五位置全 ok；PSI 五位置全 ok（0.0095–0.0279）；「数据面体检:」`severity=ok rows=7776 gaps=0`；Git 节 warn（27 修改 / 1 未跟踪）——真出数已核 |
| INCONCLUSIVE / verdict FAIL | 本轮 0 处 INCONCLUSIVE；GATE_PASS、无 FAIL ⇒ 不触发 BLOCK |
| BUG 模式检测 fail | 连续 **7** 轮（11-08~11-12 恒「16 个 BUG 模式 / 4 个文件有语法错误」）；根因 = 4 个 `src/app/tasks/*.py` 带 UTF-8 BOM，`daily_check.py:1298` 用 `read_text(encoding="utf-8", errors="replace")` 后 `ast.parse` 报 `U+FEFF`；**DEBT 白名单历史常态（P3 WARN 不阻塞），属判据类，只登记** |
| `_recheck_edge_promote_gate.py` | `INSUFFICIENT_DATA`（剔除 9 条 `invalid` 回退污染，有效裁决 1/30）——影子语料积累期非缺陷 |
| `mechanism_events.json` | 2 条事件 `confidence=suspected`，**无 confirmed 状态事件**（schema 文档串里的 `confirmed` 字样不计） |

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
| qian ΣP 0.8866 越上界 | SWB 窗口轮换（越界位 wan→qian），`enhanced_predictor.py:2594/:3358/:3367/:3621` 实测未漂移；恒等式及 `p_after_swb` 逐位 \|Δ\|≤5e-6 | **判据/门限类**（O-132） | 只登记，不改 0.81–0.87、不实施 3 条候选 patch |
| pvoted `p_fwer=0.16619` / n=85 | 预注册单假设检验，样本量不足 | **判据/门限类** | 只登记，n<100 维持不立项 |
| daily_check「BUG 模式 fail」连续 7 轮 | BOM + 静默异常 + globals，历史常量 | **DEBT 白名单** | 只登记；改扫描器编码=改判据，客户明令不改 |
| O-62 selfheal exit 2 | guard 字节码陈旧，唯一破局=外部重启 | **红线内** | 只登记，不重启 |
| FreeMemory 21:55→23:05 | `schtasks /change` 被安全黑名单拦截，未重试未绕过 | **红线内 / 待放行** | 只登记，XML 备份 `backups/20261110_081200_PreLaunch_FreeMemory_task.xml` |
| 上轮 22 行 GBK 混入（§8.4） | 子进程 stdout 继承 GBK 控制台；**本轮 0 行，未复现** | **首现展示/编码类**，未达「连续 ≥3 轮 + 只读影子证明」门槛 | 只登记，不实施候选 patch |
| FUSION-ARB 硬契约回退 | `weight_arbiter.py:1198/:1224` fail-closed 设计态，归档 .1/.2/.3 均有 | 设计态留痕 | 只登记 |
| 口径② WARNING | 可选依赖回退 / TOPK-MARGIN / COPULA-RAMP / O35 描述性诊断 | 设计态留痕 | 只登记 |
| 冻结锚点确定性误报（`fbdb5c3` 根治） | 本轮全量 pytest **0 failed**、`test_strict_scoring_anchor_freeze.py` **4 passed** | 已闭环 | 生产验真通过，无回归 |

按客户 §7「**真缺陷（确定性误报、文案违规、矛盾注释、触发器错配）才修**」+ §8「判据/门限/展示语义类改动不在复检轮仓促定稿」：本轮无满足「可实施真缺陷」的项 ⇒ **0 个 `.py` 改动、0 次备份/编译/ruff/定向修复、0 个工作树 commit**（除 §3.6 唯一例外），未触碰任何红线。

### 7.3 收尾验证

| 验证 | 结果 |
|---|---|
| `pytest tests/unit --basetemp <真实绝对路径>` | **2799 passed / 3 skipped / 287 warnings / 495.96s / EXIT=0**（与上轮 2799 持平，**零回归**）；`CODEBUDDY_SAFE_DELETE_BULK_THRESHOLD=100000`；零写入哨兵「硬失败项 0 / 共享写槽追加 4 / 观察 0」 |
| 定向三锁 | `test_o59*` + `test_o81*` + `test_production_write_isolation.py` **72 passed**；定向七锁 **93 passed** |
| 六锁逐项 | I-001 措辞锁 **6** / 方向锁 **7** / delta0 基线 **4** / 冻结锚点新锁 **4** / OC 编码锁 **3** / 生产隔离总闸 **60** / o59 归档字段 **6** —— 全 passed |
| I-001 全库复扫 | 仅 3 处命中，全在 `test_iid_wording_source_lock.py:5/:88/:122` 自身反向用例（豁免设计态），源码 **0** 违规 |
| `pre_deploy_smoke.py` | **exit 0**（今晚 23:01 可安全加载新代码） |
| ruff 对比 HEAD | 本轮 0 个 `.py` 改动 ⇒ 零新增 |
| 零写入哨兵 | `logs/` 内本次探针临时文件 **0**（全部输出走 `%TEMP%`）；窗口内新增文件全为系统自身产物 |
| 成本（只认 `cycle_cost_audit.py --log` 的 `real_feature_engineering`） | `wall=7999s`；真特征工程 **1522.5s = 19.0%**（稳态 17–19%，只记录不改门限）；⛔ `FEATURE_ENGINEERING 5874.4s/73.4%` 为「训练 6 模型×5 位置」整段标签，非特征工程 |
| A 类入库 | `029a0be`，HEAD 复核；`git remote -v` 复核恒空 |

## 8 观察项（只登记，不造新编号；§0/§1 最大 O-132）

| # | 项 | 本轮实测 | 动作 |
|---|---|---|---|
| ① | **O-132** ΣP 越上界 | 11-09 三位 → 11-10 两位 → 11-11 两位 → 11-12 wan 一位 → **本轮 qian .8866 一位**（越界位轮换）；恒等式 \|Δ\|≤5e-6、`p_after_swb`/`p_final` 逐位 \|Δ\|≤5e-6；根因行号**未漂移**；基线真路径 `deliverables/engineering-assurance/baselines/predict-delta0.json`（**非** `baselines/`） | 只登记，不改门限、不实施 |
| ② | pvoted | `n=85 / p_fwer=0.16619`（上轮 84 / 0.12344），`periods_needed=419` | n<100 维持不立项 |
| ③ | O-129 | 已关闭 | 未再查 |
| ④ | test_o59 六锁 | 定向三锁 **72** / 全量 **2799** / 冻结锚点新锁 **4** / 方向锁 7 / I-001 6 / delta0 4 / OC 编码 3 / 总闸 60 | 通过 |
| ⑤ | O-35 | C5 影子自检期号 **2026303**、`n_matched=5/5`、整体 **max\|Δp\|=0.0**、最薄 **wan margin=4.700e-04**（本轮无 margin=0 精确并列）；2026302 非 C5 最薄 shi `0.000e+00`、2026301 非 C5 最薄 shi 1.910e-03 | 只登记 |
| ⑥ | restart_day / 计划任务 | 23:01 翻转 cap **1/6**、跨零点未翻；7 任务齐（PreCycleAuditGate Result=0，连续 **5** 轮一次 GATE_PASS 无 pass1） | 通过 |
| ⑦ | A 类 commit | 只认 `models/` 显式 JSON，本轮 **`029a0be`**（4 JSON，未 push） | 通过 |
| ⑧ | Top-8 fused | **79 期 / 395 观测 / 303 命中 / p̂ 0.767089 / z=−1.6353 / 平均名次 5.5215 / MDE80 0.056385**；上轮窗口 PREV78 = 298/390/0.764103/−1.7723/5.5154/0.056746 **逐位精确复现**；新增期 2026302 命中 5/5 故 +5。禁用「命中 X/5」下结论 | 只登记 |
| ⑨ | 哨兵 | `n=79`、主臂 LLR **−13.780**（上轮 −13.024）**下降 −0.756**；精确归因见 §8.3 ⇒ **单步 LLR 负向更新，非跳变，且与「命中 5/5」不矛盾**；σ 漂移 ratio **0.6684**（`suspected=False`）属 `information_sentinel.py:113/:198/:279` 内置诊断 | 只观察，不宣称信号 |
| ⑩ | **O-62** | selfheal **exit 2** 再现（guard 3824 / keepalive 3552 仍 10-31 启动、未获人工授权） | 红线不重启 |

### 8.1 O-132 本轮详细取证

`ΣP` 越上界不是计算缺陷：归档 `fused_probs` 精确值 `qian 0.8866 = 1 − 0.045109 − 0.068281`（两个最小位），
`fusion_trace.p_after_swb` 与 `p_final` 五位逐位吻合（`|Δ| ≤ 5e-6`，远在归档硬门 1.5e-4 内）。
越界位随 `_apply_short_window_break_blend`（`enhanced_predictor.py:2594`）/ `swb_alpha_max`（`:3358`）/ `p_after_swb` 快照（`:3367`、`:3621`）窗口轮换 —— 四处均由 `sed -n` 第二命令实测，与 11-11/11-12 报告行号一致、未漂移。
**趋势**：11-09 三位 → 11-10 两位 → 11-11 两位 → 11-12 一位 → 11-13 一位（越界位轮换 wan→qian），维持「1 位越」。
按客户「判据/门限类改动不在复检轮仓促定稿」：**不改 0.81–0.87 门限、不实施 3 条候选 patch**。

### 8.2 Top-8 反算的窗口口径（trust-but-verify）

以「上轮窗口终点 = 2026301」反算，逐位复现 11-12 报告；本轮窗口终点 = 2026302（新增一期已对账）：

| 窗口 | 期数 | 观测 | 命中 | p̂ | z | 平均名次 | MDE80 |
|---|---|---|---|---|---|---|---|
| PREV73 | 73 | 365 | 279 | 0.764384 | −1.7011 | 5.5096 | 0.058657 |
| PREV74 | 74 | 370 | 284 | 0.767568 | −1.5596 | 5.5027 | 0.058259 |
| PREV75 | 75 | 375 | 289 | 0.770667 | −1.4201 | 5.4800 | 0.057869 |
| PREV76 | 76 | 380 | 290 | 0.763158 | −1.7955 | 5.5158 | 0.057487 |
| PREV77 | 77 | 385 | 294 | 0.763636 | −1.7838 | 5.5117 | 0.057113 |
| **PREV78** | **78** | **390** | **298** | **0.764103** | **−1.7723** | **5.5154** | **0.056746** |
| **CUR79** | **79** | **395** | **303** | **0.767089** | **−1.6353** | **5.5215** | **0.056385** |

`PREV78` 六项与 11-12 报告 **全等**，`MDE80` 73–78 期逐位复现。
2026302 `actual={'wan':9,'qian':8,'bai':2,'shi':9,'ge':2}`、`hits.top8` 五位全 1 ⇒ 命中 +5、观测 +5。
平均名次右移 0.0061、z 上移 0.1370 均源于窗口右移 + 新增全中期，**不构成统计结论变化**。

### 8.3 哨兵 LLR 下降的精确归因（禁用「命中 X/5」下结论）

上轮回升 +0.799、本轮下降 −0.756，方向反转但**均为单步 LLR 更新，非跳变**。哨兵统计量是
`p_actual = 归一化 fused_probs 落在真实开奖号上的概率`（`information_sentinel.py:100-105`），**不是 top-8 命中数**：

| 期 | p_actual 期均 | H1/H0 中点 0.1025 | 单步 LLR | top8 命中 |
|---|---|---|---|---|
| 2026301 | 0.111558 | 高于 | **+0.6415** | 5/5 |
| 2026302 | **0.091995** | 低于 | **−0.7439** | 5/5 |

`trajectory` 末 6 步增量 `[0.0283, −0.1044, −0.3547, −0.737, 0.6415, −0.744]` 与上表逐位吻合 ⇒
本轮下降 = 新增期 `2026302` 的 `p_actual` 低于判别中点，**尽管 top8 命中 5/5**。这正是客户统计纪律
「禁用命中 X/5 下结论、须给平均名次 + 期数 + z 值 + MDE」的实证反例：命中数与 p_actual 是两个不同量。
主臂 verdict 仍 `NO_INFORMATION`、BF01≈21.8、触界期 3；不宣称发现信号，不立项。

### 8.4 上轮新归因（GBK 混入）本轮未复现 —— 只登记、不实施、不造新号

| 项 | 11-12 轮（首现 1/3） | 本轮 11-13 |
|---|---|---|
| 严格 UTF-8 解码失败行 | 22 行（L225446–L225474） | **0 行**（193094 行全通过） |
| U+FFFD 替换符 / `锟斤拷` | 有 / 有 | **0 / 0** |
| `[LAO]` / finalize / SUCCESS 块 | 均正常 | 均正常 |

写者链（`src/core/adaptive/horizon_drift.py:469` 裸 `print`、`scripts/run_oc_apply.py:153/:165-170` `_emit` 回退只处理不可编码字符）本轮实测仍在，未改动。
⇒ 触发条件**未稳定复现**，连续复现计数回落，按 §8「展示语义类不在复检轮定稿、连续 ≥3 轮 + 只读影子证明才根治」：
**继续只登记，不实施 3 条候选 patch（A 固定 `PYTHONIOENCODING=utf-8`+`PYTHONUTF8=1` / B `_force_stdout_utf8` / C 换 logger）**；
完整 diff 与反向/正向/端到端/静态锁验收用例见 `recheck-pl5-daily-cycle-2026-11-12.md` §8.4，本轮不重复展开。
⛔ 不得把「本轮 0 行」误读成「已修复」——写者链未变，仅触发条件未命中。

### 8.5 本轮结论（禁当新缺陷）

1. **冻结锚点确定性误报真缺陷持续闭环**（`fbdb5c3` + `3b709b4`）：全量 pytest 0 failed、新锁 4 passed。
2. FUSION-ARB「硬契约校验失败 ⇒ fail-closed 回退锚」5 次为每轮常态设计态（`weight_arbiter.py:1198/:1224`）。
3. daily_check「BUG 模式 fail」连续 **7** 轮 DEBT 白名单；口径① 8 条 "error" 全为 `error_count=0` 字段名；口径② ERROR **0** / CRITICAL **0**（上轮 ERROR 1 为 guard 自愈留痕）。
4. `system_health overall=degraded degraded=['alerts_unhealthy']`、`state_registry total=43 missing=0`、`effective_config conflicts=3 warnings=4` 均历史良性。
5. `[!] SHARPEN_DRIFT(sum p² 连续 8 期上升)`、`[O-15][TOPK-MARGIN]` 薄边际、`O35-MARGIN`/`SSWITCH` 均描述性诊断，非告警、非信号。
6. `learning_contract` 建议 `full_retrain` 但 `auto_apply=False`、双门 signal=False/risk=False ⇒ 仅记录不落地（设计态）。

### 8.6 已登记未做（禁当新缺陷）

O-128c、O-126d、`ai_instruction_ledger` 三件套、guard 烧满配额、提交前 ruff 守门缺口、O-132 判据重定稿、O-62 授权重启、FreeMemory 触发时间迁移（21:55 → **23:05**，`schtasks /change` 被安全黑名单拦截未绕过，XML 备份 `backups/20261110_081200_PreLaunch_FreeMemory_task.xml`，**勿再照搬 22:50**）。
历史闭环勿再当待办：`428cfc1` + `05c8d29` + `6200668`（11-10 五项遗留）、`cdaabee`（FreeMemory 定稿 23:05）、`fbdb5c3` + `3b709b4`（冻结锚点）、`029a0be`（本轮 A 类）。

## 9 收尾

- 报告入库：`deliverables/engineering-assurance/recheck-pl5-daily-cycle-2026-11-13.md`；同源副本 `logs/recheck_2026303_20261113.md`。
- 引用的 `file:line` 全部由 `sed -n` / `grep -n` 第二命令实测，未用 diff hunk 起点推算：
  `enhanced_predictor.py:2594/:3358/:3367/:3621`、`src/core/fusion/weight_arbiter.py:1198/:1224`、
  `scripts/_recheck_model_layer_state.py:37/:134`、`scripts/information_sentinel.py:113/:198/:279`、
  `src/core/adaptive/horizon_drift.py:469`、`scripts/run_oc_apply.py:153/:165-170`、`scripts/daily_check.py:1298`、
  `results/pre_cycle_audit_20261112.md:5/:70/:99`、`reports/daily/daily_check_2026-11-12.md:13/:20/:25/:204/:206/:214`。
- 提示词按 §9 只重写 prompt，机械回读校验 1–9 条结构与第 7 条授权/红线原文仍在，清单 10 条、净增 ≤500 字。
