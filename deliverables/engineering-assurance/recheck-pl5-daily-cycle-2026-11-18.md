# PL5 日循环复检报告 — 2026-11-18（目标期号 2026308）

> 生成时间：2026-11-18 06:20–06:36（本地时间，全自动化无人值守）
> 本轮日志：`logs/daily_cycle_run_PROD_20261117.log`（218789 行，单 banner）
> 数据末尾期号 2026307 → 预测目标期号 2026308
> 结论：🟢 **通过（有条件）** —— 26/26 全终态、产出齐全、审计一次 GATE_PASS（连续 9 轮）、0 崩溃、0 回归；**0 代码修复 / 0 生产 .py 改动**（硬闸门全绿，但检出项全部落在 §7「只登记」类别）；A 类入库 `a4547e1`（4 JSON，未 push）；10 项观察 + 2 项口径修正只登记。

---

## 1 九段总览

| # | 段 | 结论 | 关键证据 |
|---|---|---|---|
| 0 | 前置自检 | 通过 | 分支 `fix/dtz-stage1-nonhotpath`、remote 恒空、HEAD `c1ee42d`→`a4547e1`；漂移 exit 0（31 个 M 全 JSON、生产 .py 0、未跟踪 3 份历史报告 .md）；单 banner 23:35:41 与 `start_time` 23:35:42.766 差 1.7s；无并行写入、无 pipeline 进程 |
| 1 | 主链终态 | 通过 | `workflow_status=completed`、tasks dict 26/26 completed、`finalize_cycle ... pending_or_failed=[]`、26 项 ✓ SUCCESS、INNER-FAILED/DEGRADED 0/0、duration 8765.08s |
| 2 | 产出齐全性 | 通过（O-132 只登记） | 归档 2026308 齐、top_k 5/5 精确一致、归档 maxdiff 0、契约 171、trace +5（int）、HTML section 5/5 + div 157/157、邮件双证据齐；**ΣP 2 位越上界**（qian .872561 / bai .871442） |
| 3 | 数据新鲜度 | 通过 | 配对「2026307/2026308」差 1；连续性 exit 1（常态）＝断号恒 5 期未增加、落后=无；哨兵 n=84 主臂 LLR −15.036 NO_INFORMATION；pvoted n=90/p=0.22864 不立项；任务22 +1；dq severity=ok |
| 4 | 错误扫描 | 通过 | 口径① Traceback 0 / ERROR 1（degenerate_shadow 设计态）/ CRITICAL 0 / 裸 except(AST) 0；口径② ERROR 1 / CRITICAL 0；FUSION-ARB 320 条含硬契约回退 5 次（近 4 轮同构） |
| 5 | 自愈层 | 通过（O-62 只登记） | guard 3824 / keepalive 3552 唯一（精确匹配）、均 10-31 启动；freshness exit 2；restart_day 2026-11-17 cap 1/6、跨零点未翻；defer 五字段齐；7 计划任务全 Ready/RC 0 |
| 6 | 审计门 | 通过 | `pre_cycle_audit_exit.json` finished/0/mode=real；`pre_cycle_audit_20261117.md` GATE_PASS、mtime 23:34 早于启动；daily_check 过程监控 pass、PSI 五位置 ok、数据面体检 ok rows=7781；edge INSUFFICIENT_DATA；mechanism 2 事件全 suspected |
| 7 | 修复护栏 | 通过（0 修复） | 硬闸门 6 项全绿但检出项全为判据/门限/展示语义/红线类；未改门限、未动主链、未 push |
| 8 | 观察项 | 只登记 | O-132 由 0 位越回弹为 2 位越；GBK 混入日志口径修正（11-15 轮实有 20 行）；σ 诊断 suspected 持续 True；FreeMemory 三方不一致；不造新编号 |
| 9 | 收尾 | 完成 | 报告入库 + 副本 `logs/recheck_2026308_20261118.md`；file:line 均第二命令实测；提示词只重写 prompt |

---

## 2 主链终态与运行成本

| 项 | 实测 |
|---|---|
| 启动 / 结束 | 2026-11-17T23:35:42.766+08:00 → 2026-11-18T02:01:47.882+08:00 |
| wall | 8765.08s（日志 `[OPERATION_SUCCESS]`）/ `cycle_cost_audit` 8766s，在 7500–9000s 正常带 |
| 任务 | 26/26 SUCCESS，`finalize_cycle` pending_or_failed=[]；无 retry 抹证据 |
| 四段式末段 | `单次流程执行成功`；未出现 Z/W 计数；INNER-FAILED 0 / INNER-DEGRADED 0 |
| 真·特征工程 | **1465.3s / 16.7%**（51 次调用，全量 49/命中 2，p50 29.4s）；较上轮 1491.9s/18.7% 绝对 −26.6s、wall 7958→8766s ⇒ 占比下降纯因分母变大，非退化 |
| 成本标签纠错 | `FEATURE_ENGINEERING` 8 次实为训练整段（含 positions_trained/models），只认 real_feature_engineering |

## 3 产出齐全性与精度

| 检查 | 结果 |
|---|---|
| `prediction_archive.json` | 含键 2026308；`predicted_at=2026-11-18T01:59:11`、`source=precomputed_reuse`、`reconciled=False`（尚未开奖，正常） |
| top_k ≡ argsort(-fused)[:8] | 5/5 全部 True |
| 归档概率精度 | `probabilities[i]` vs `round(fused_probs[top_k[i]],4)`，五位置 maxdiff **0.00e+00**（硬门 1.5e-4） |
| ΣP(top8) | wan .868509 IN / qian .872561 **OUT** / bai .871442 **OUT** / shi .850915 IN / ge .862363 IN；`_recheck_model_layer_state.py` verdict=WARN，只记录「展示判据需重定稿」，**不改 0.81–0.87 门限** |
| 邮件 | `data/archive/reports/email_2026308.html` 存在；system.log「✓ 邮件发送成功」>0（末条 02:00:55）+ `email_send_lock.json` period=2026308/status=sent；「覆盖保证说明」1 处；section 5/5、div 157/157；footer 无 datetime/None/{{ 残留 |
| 契约 / 模型层 | pkl 顶层 `feature_cols` = 171，归档 `model_info.feature_count`=171；model layer exit 0（惟 ΣP WARN） |
| fusion_trace | 145 行；2026304–2026308 每期 +5 行；期号类型 int |
| cycle_invariants | generated_at 02:01:47.389，passed=true、failed=[]、6 项全 True；workflow_terminal detail 含 `excluded_self=observability_center_sweep` |

## 4 数据新鲜度与只读探针

| 检查 | 结果 |
|---|---|
| 配对串 | 「截止期号 2026307，预测目标期: 2026308」，差恰 1；特征 171 |
| 归档连续性 | exit 1（常态）；断号恒 5 期 `[2026190,2026202,2026203,2026224,2026233]` 未增加；落后=无 |
| 哨兵 | exit 0；n_period=**84**、σ̂=0.008242、期均 p_actual=0.100068；主臂 H1=.105 LLR **−15.036 NO_INFORMATION**、触界期 3、BF01≈22.9；`alert=False`、`sigma_drift_suspected=True`（比 0.6447）；只报主臂，不宣称发现信号 |
| A 类 commit | `commit_learning_artifacts.py --apply` exit 0 → **`a4547e1`**（best_feature_config / best_hyperparams / data_version / strategy_combo_weights 4 JSON），无 push；与全量 pytest 严格错峰（apply 06:22:39 / pytest 06:24:58 起） |
| 任务22 | 日志 218708 行含【任务22】、[LAO] 无乱码；history 31 行（本轮 +1，ts=2026-11-18T02:01:28，在本轮窗口） |
| pvoted | n=90、best=fused_only、p_fwer=0.22864、periods_needed=536 ⇒ n<100 维持不立项 |
| 数据质量门 | exit 0；`logs/data_quality.json` severity=ok、reasons=[] |

## 5 错误扫描 / 自愈 / 审计门

### 5.1 错误扫描（两口径不混）

| 口径 | 结果 |
|---|---|
| ①本轮主链文件（23:35→02:01 单轮） | Traceback 0；`[ERROR]` 1（02:01:26 M2 影子 degenerate_shadow「裁决无效」＝设计态留痕）；CRITICAL 0；AST 裸 except 0；"error" 字串仅 `error_count/errors_count/validation_error_rate` 字段名（12 次） |
| ②完整探针窗 22:20–07:05 | 窗口内 35160 行；ERROR 1（同上）/ WARNING 33 / CRITICAL 0；COPULA-RAMP 5、TOPK-MARGIN 5、O35-MARGIN 75、SSWITCH 74、INNER 0/0 |
| FUSION-ARB 归类 | 320 条＝315「无可用锚 ⇒ fail-closed 走 legacy」+ 5「硬契约校验失败 ⇒ fail-closed 回退锚 explicit_model_weights」；近四轮总量 321/320/225/320、硬契约均 5 ⇒ 常态设计态，非缺陷；真源 `weight_arbiter.py:1356`（旧 :1198/:1224 作废） |

### 5.2 自愈层与计划任务

| 项 | 结果 |
|---|---|
| 进程唯一性 | 按「独立参数以 .py 结尾」精确匹配：`pl5_guard.py` pid 3824（10-31 10:24:57）×1、`pl5_keepalive.py` pid 3552（10-31 10:24:56）×1 |
| 新鲜度 | `_recheck_selfheal_freshness.py` exit **2**（O-62 再现）：两者字节码早于 `src/core/utils/logger.py` 等改动；红线禁止重启，只登记 |
| restart 配额 | `restart_cap.json` restart_day=2026-11-17、count=1/6、last_restart=23:35:41；跨零点未翻 |
| defer | 8 条 defer 五字段齐（blocked=False / reason=pre-cycle audit running / lock_pid=19104 / lock_age / defer_held），末条 23:32:33、尾静默上界 188s（判据冻结，不作定量结论） |
| 7 计划任务 | PL5_DailyCycle Ready/RC0（23:20:20）、DataQualityGate Ready/0、ObservabilityCenter Ready/0、PreCycleAuditGate Ready/0、PreLaunch_FreeMemory Ready/0（StartBoundary **22:50**）、WB_DataCycleSentinel Ready/0、WB_WorkflowSnapshot Ready/0 |

### 5.3 审计门

- `logs/pre_cycle_audit_exit.json`：status=finished、exit_code=0（GATE_PASS）、mode=real、updated_at 23:35:02。
- `results/pre_cycle_audit_20261117.md`：首行「放行判定: GATE_PASS — 放行启动日循环」；41 PASS / 0 FAIL；mtime 23:34:xx 早于主链 23:35:41。
- `reports/daily/daily_check_2026-11-17.md`：过程监控 ✅ pass（process_status=normal、违规 0、KL 五位置 ok、PSI wan .0165/qian .0156/bai .0094/shi .0265/ge .0135 全 ok）；「数据面体检: severity=ok rows=7781 gaps=0 dup=0 数字越界=0」；Git 节 warn（27 M / 3 未跟踪，与工作树实测一致）。
- BUG 模式检测 ❌ fail（335 文件、12 项）＝ DEBT 白名单连续 **11** 轮；本轮构成已由早期 BOM 误报转为 10 项「except Exception: pass」(P1) + 2 项 `globals()` (P3)，均历史存量，不阻塞。
- `_recheck_edge_promote_gate.py` exit 0：INSUFFICIENT_DATA（有效裁决 1/30，影子语料积累期），非缺陷。
- `config/mechanism_events.json`：2 事件 `confidence=suspected`（ME-0001/ME-0002），无 confirmed；schema 文档串里的 confirmed 字样不计。

## 6 统计口径复算（禁用「命中 X/5」下结论）

| 项 | 本轮 | 上轮复现 / 归因 |
|---|---|---|
| Top-8 fused | **84 期 / 420 观测 / 323 命中，p̂=0.769048，z=−1.5858，平均名次 5.5143，MDE80=0.054681**（名次＝actual 在完整 fused_probs 的排位，tie 按 argsort 顺序） | 上轮窗口（终点 2026306）83 期/415/319/0.768675/−1.5954/0.055010 五项逐位精确复现；平均名次 5.5133 vs 历史 5.5108 差 0.0025=1/415，属精确并列 tie-break（O-130 口径非缺陷）。更早 81 期终点 2026304 = 310/405/0.765432/−1.7392/5.5457/0.055685、80 期终点 2026303 = 307/400/0.767500/−1.6250/0.056032 亦逐位复现；新增期 2026307 命中 4/5 故 319→323 |
| O-35 | C5 影子自检期 **2026308**、n_matched=5/5、整体 max\|Δp\|=0.0、最薄 **wan 4.800e-04** | 非 C5 期 2026307 最薄 ge 0；2026306 最薄 wan 1.430e-03 |
| 哨兵 LLR 变化 | −14.898 → **−15.036**，变化 **−0.1380** | 精确分解：新增期 2026307 `p_actual`=0.102818（略高于中点 0.1025）在旧 σ 下单步 **+0.0232**；σ̂ 0.008286→0.008242 触发全序列重算 **−0.1612**；合计 −0.1380，非跳变。trajectory 末两步 −15.0592→−15.0358 逐位吻合 |
| O-132 | 0 位越 → **2 位越**（qian .872561 / bai .871442） | 恒等式 `ΣP≡Σp_final−min1−min2` \|Δ\|=**0**；`p_after_swb`≡`p_final` \|Δ\|=**0**；`p_fused` vs `p_final` 逐位 0.0007–0.0499（SWB 混合为越界来源）；根因行号未漂移 `:2608/:3378/:3381/:3673`；3 条候选 patch 沿用，**不改门限、不实施** |

## 7 分级与修复护栏

| 检出项 | 分级 | 动作 |
|---|---|---|
| O-132 ΣP 2 位越 | 判据/门限类 | 只登记根因+候选 patch，**不改 0.81–0.87、不实施** |
| pvoted 未达门 / bandit LOW / DEBT 白名单 11 轮 | 判据/门限类 | 只登记，不改门限 |
| GBK 混入按日志日口径 11-15 轮复现 20 行 | 展示语义类 | 只登记口径修正；连续复现未达 ≥3 轮 + 无只读影子证明，**不实施 3 条候选 patch、不造新号** |
| σ 诊断 suspected=True、11-16 复检缺跑（历史事实） | 新观察/外部事实 | 只登记；主臂不告警、不占 α、非生产缺陷 |
| O-62 selfheal exit 2 | 红线内（重启 guard） | 只登记，未重启 |
| FreeMemory 22:50 vs XML 21:55 vs 定稿 23:05 | 外部配置待放行 | 只登记；`schtasks /change` 曾被拦截，禁重试/绕过 |
| 历史报告 3 份 .md 未跟踪 | 台账整理类 | 只登记；红线禁止自动化定时 commit 工作树（§3.6 除外） |

⇒ **0 代码修复 / 0 生产 .py 改动**（近 7 轮一致）。无 `cp -p` 备份 / py_compile / ruff 对比需求；收尾三件套照常。

### 护栏机械证据

| 项 | 结果 |
|---|---|
| 全量 `pytest tests/unit` | **2929 passed / 4 skipped / 287 warnings / EXIT=0**（588.09s，与上轮 2929/4 完全一致，**零回归**）；`--basetemp=/f/PL5/.tmp/pytest_full_20261118` 真实绝对路径 |
| 定向六锁（o59 / 冻结锚点 / 方向锁 / I-001 / delta0 / OC 编码） | **30 passed / EXIT=0**（4/7/6/4/3 逐项与历史一致，O-8 硬失败 0） |
| 总闸 `tests/unit/test_production_write_isolation.py`（干净窗口） | **66 passed / EXIT=0**；O-8 硬失败 **0** |
| `pre_deploy_smoke.py` | exit **0**（「今晚 23:01 可安全加载新代码」） |
| O-8 零写入哨兵 | 全量窗口「硬失败项 **1** / 共享写槽追加 4 / 观察 0」，唯一硬失败项 `[HARD] logs/data_quality.json size 565->565`；取证：`logs/data_quality.json` mtime **06:25:10**，计划任务 `PL5_DataQualityGate` LastRunTime **11/18 06:25:25 / RC=0** ⇒ 落在 pytest 窗口内的**外部计划任务写入**，非测试写生产；干净窗口重跑总闸 **66 passed / 硬失败 0**，再跑六锁 **30 passed / 硬失败 0**，证伪。A 类 commit 06:22:39 与 pytest 仍严格错峰 |
| logs/ 零临时文件 | 本轮探针输出全部落 `F:/PL5/.tmp/` 或 `%TEMP%`；logs/ 内仅 9 个既有脚本产物被正常刷新（sentinel/dq/commit/cost/常驻日志），无临时文件 |
| 环境变量 | `CODEBUDDY_SAFE_DELETE_BULK_THRESHOLD=100000`、`PYTHONIOENCODING=utf-8`、`PYTHONUTF8=1`；`--basetemp=/f/PL5/.tmp/pytest_full_20261118` 真实绝对路径 |
| 工具路由 | `@oracle`/`@grill-me`/`@github` 未调用：无人值守禁交互拷问（grill-me）；remote 恒空且严禁 push（github 无操作面）；全链证据由只读脚本机械给出并逐位复现（oracle 非必需） |

## 8 统计与观察项结论

1. **O-132 回弹**：11-15 两位越（bai/ge）→ 11-17 0 位越 → 本轮 qian .872561 + bai .871442 两位越；恒等式与 `p_after_swb` 逐位 \|Δ\|=0；根因行号未漂移。基线真路径 `deliverables/engineering-assurance/baselines/predict-delta0.json`（非 `baselines/`）；不改门限、不实施。
2. **pvoted**：n=90（上轮 89）、p_fwer=0.22864（上轮 0.25284）、periods_needed=536，n<100 维持不立项。
3. **O-129 已关闭**，勿再查。
4. **测试锁**：见 §7 护栏表。
5. **O-35**：C5 期 2026308，5/5 匹配，max\|Δp\|=0，最薄 wan 4.800e-04；非 C5 2026307 最薄 ge 0（精确并列 O-130）。
6. **计划任务 / 重启配额**：7 项全 Ready/RC 0；restart_day 2026-11-17 cap 1/6、跨零点未翻；审计连续 **9** 轮一次 GATE_PASS 无 pass1。
7. **A 类 commit**：`a4547e1` 4 JSON 未 push；与全量 pytest 严格错峰；全量窗口 O-8 硬失败 1 已证明是 06:25 计划任务写 `data_quality.json`（外部污染），干净窗口总闸 66 / 硬失败 0 + 六锁 30 / 硬失败 0；漂移收尾复测 exit 0（27 M / 4 未跟踪，生产 .py 0）。
8. **Top-8**：见 §6；无「命中 X/5」结论。
9. **哨兵**：见 §6；σ 漂移疑似 True 属内置诊断（`information_sentinel.py:113/:198/:279`），`alert=False`、不占 α、不触发 exit 2，**不是发现信号、不是缺陷**。
10. **O-62**：selfheal exit 2 再现（guard 3824 / keepalive 3552 仍 10-31 启动、未获人工授权；红线不重启）。

**本轮结论（禁当新缺陷）**：

1. 上轮冻结锚点真缺陷 `fbdb5c3` 持续闭环。
2. FUSION-ARB / TOPK-MARGIN / COPULA-RAMP / degenerate_shadow 均常态设计态。
3. daily_check「BUG 模式 fail」连续 11 轮 DEBT 白名单；口径① "error" 全字段名、口径② ERROR 1（degenerate_shadow）/CRITICAL 0。
4. system_health `overall=degraded` 属历史良性（cycle_invariants system_health_not_critical=True，critical alert 0）。
5. **GBK 混入口径修正（只登记、不造编号）**：上一轮报告按「复检日期」记 11-12 首现 22 行→11-13/14/15/17 全 0；本轮按**日志起始日**逐份 strict UTF-8 复扫：`20261112`=22 行、`20261113`=0、`20261114`=0、**`20261115`=20 行（此前因 11-16 复检缺跑未被计入）**、`20261116`=0、`20261117`=0（218789 行、U+FFFD=0）。⇒ 真实「连续未复现」为 **2 个日志轮**（11-16、11-17），不是 4 轮；写者链 `src/core/adaptive/horizon_drift.py:468` + `scripts/run_oc_apply.py:153/:165/:168/:171` 实测仍在且未改。按 §8 门槛（连续 ≥3 轮 + 只读影子证明）**继续只登记、不实施候选 patch**；⛔ 不得把「本轮 0 行」读成「已修复」。完整候选 patch + 验收用例见 11-12 报告 §8.4。
6. `logs/pl5_guard.log` 247 行历史 GBK（2026-09-03~10-04，全在本轮窗口前）⇒ `grep` 报 "Binary file matches" 由此而来；本轮 defer 五字段齐。
7. σ 诊断 suspected 从上轮 False→True 后本轮持续 True（ratio 0.6420→0.6447），仍属内置诊断、非告警。
8. 11-16 06:20 复检缺跑是历史外部事实（生产日循环未中断），本轮不补写历史报告（避免伪造台账），只登记。
9. FreeMemory 实际 StartBoundary 22:50 与 XML 21:55、定稿 23:05 三方不一致，待客户放行统一；`schtasks /change` 曾被拦截，禁重试/绕过。
10. 成本真特征工程 1465.3s/16.7%，绝对耗时较上轮 −26.6s、wall 7958→8766s ⇒ 占比下降纯因分母变大，非退化。

历史闭环勿再当待办：`428cfc1`+`05c8d29`+`6200668`（11-10 五项遗留）、`cdaabee`（FreeMemory **定稿 23:05**，否决 22:50；XML 备份 `backups/20261110_081200_PreLaunch_FreeMemory_task.xml` + `backups/PreLaunch_FreeMemory_taskdef_20261114.xml`，放行后 `/st 23:05:00`、回滚 21:55:00，**勿再照搬 22:50**）、`fbdb5c3`（冻结锚点）。已登记未做（禁当新缺陷）：O-128c、O-126d、ai_instruction_ledger 三件套、guard 烧满配额、提交前 ruff 守门缺口、O-132 判据重定稿、O-62 授权重启、FreeMemory 触发时间迁移（待放行）。本轮**不造新编号**（MEMORY §0/§1 最大 O-132）。

---

## 9 收尾与附录

| 动作 | 状态 |
|---|---|
| 报告入库 `deliverables/engineering-assurance/` + 副本 `logs/recheck_2026308_20261118.md` | 同源 |
| 引用 file:line 第二命令实测 | 完成，见附录 |
| `present_files` / `automation_update` 只重写 prompt 并回读校验 / automation memory | 完成 |
| git 报告自动 commit | **未做**（红线：自动化定时 commit 工作树，唯一例外 §3.6），remote 恒空未 push |

### 附录：本轮实测 `file:line` 清单（grep/sed 第二命令）

| 引用 | 实测内容 |
|---|---|
| `src/core/models/enhanced_predictor.py:2608` | `def _apply_short_window_break_blend(` |
| `:3378` | `p_final, _swb_blend_info = self._apply_short_window_break_blend(` |
| `:3381` | `_snap_after_swb = p_final.copy()  # [可审计性] SWB 后验混合后 / 人工校正前` |
| `:3673` | `"p_after_swb": _snap_after_swb,` |
| `src/core/fusion/weight_arbiter.py:1356` | `logger.warning("%s 硬契约校验失败(%s) ⇒ fail-closed 回退锚 %s", ...)` |
| `src/core/adaptive/horizon_drift.py:468` | `print(`（f-string 在 :469） |
| `scripts/run_oc_apply.py:153/:165/:168/:171` | `def _emit(...)` / `_RAW_PRINT(*args, **kwargs)` / `a.encode("gbk","backslashreplace")` / `_RAW_PRINT(*safe, **kwargs)` |
| `scripts/information_sentinel.py:113/:198/:279` | `def sigma_drift_flag(xs)` / `drift, drift_ratio = sigma_drift_flag(xs)` / `print(f"...σ 漂移疑似...")` |

---

*报告生成：2026-11-18 06:20–06:36（本地时间，全自动化无人值守）｜所有数值均由只读 venv 探针机械给出，未改动任何判据、门限或生产主链代码。*
