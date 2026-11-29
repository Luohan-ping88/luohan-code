# PL5 日循环复检报告 — 2026-10-27 06:20

> 工作目录 `F:/PL5`｜分支 `fix/dtz-stage1-nonhotpath`（实测）｜remote **空**｜**未 push**
> 数据末尾期号 **2026285**（`data/raw/pl5_history.txt` 末行）⇒ 预测目标期号 **2026286**
> 日志 `logs/daily_cycle_run_PROD_20261026.log`（唯一调度器 banner 23:09:48）
> 提交链（均未 push）：`01b1950`（本轮 A 类入库）← `cc350dd` ← `e821185`

## 总判：🟠 有条件通过

交付 9/9 全绿、**26/26 completed + workflow_status=completed（O-109 生产验真通过）**、无不含数据的新崩溃、restart_cap 仅 1/6。
**唯一新发现（本轮首现、非崩溃）：O-110 — `logs/regret_weights.json` 首破 48h 时效 ⇒ 全轮拒绝消费 ⇒ regret 权重链静默退出融合。** 未擅自改（触碰等于改预测主链，红线要求影子证明）。

---

## 0. 前置自检

| 项 | 实测 |
|---|---|
| 分支 | `fix/dtz-stage1-nonhotpath` |
| remote | 空（`git remote -v` 无输出） |
| 前置提交 | `cc350dd` / `e821185` / `b370fb2` |
| drift（`_recheck_worktree_drift.py --launch "2026-10-26 22:00"`） | **exit 0 ✅** 已跟踪改动 28（.py 1，**生产路径 .py 0**）、未跟踪 16、diff +23562/−4821、判定「✅ 无漂移」 |
| O-96 单日志多轮 | banner **1 条**（23:09:48）↔ `workflow_state.start_time` 23:09:49.319，**Δ1.3s < 120s ✅** |
| 主链进程 | 已全终态（无 pipeline 进程；仅 guard 20604 / keepalive 4848） |

> drift 的 1 个 `.py` 改动不在生产路径，本轮**未**按工作树代码复查任何主链文件；A 类入库后 `git status --porcelain` 共 40 项（24 改 + 16 未跟踪）。

## 1. 主链结束状态

| 项 | 实测 | 判定 |
|---|---|---|
| `workflow_state.workflow_status` | **completed** | ✅ |
| `tasks` len / 状态分布 | **26 / 26 completed** | ✅ |
| `finalize_cycle` 行 | `status=completed completed=26/26 pending_or_failed=[]` | ✅ **O-109 修复生产验真通过** |
| 四段式 | **主链 26 / 复用 0 / 未执行(槽位超时) 0 / 失败 0 / 依赖阻断 0** | ✅ Z=0 W=0 |
| `[INNER-FAILED]` / `[INNER-DEGRADED]` | **0 / 0** | ✅ |
| Traceback | **0** | ✅ |
| 编排器记账 | `任务已启动:` **16** / `任务已完成:` **26**；`补记 start_time（占位）` **10** | ⚠ 见观察项 A |
| `scheduler_v8_status.json` | `last_run_success=true`、`26/26`、`last_failed_tasks=[]`、`last_timeout_tasks=[]`、`last_blocked_tasks=[]` | ✅ |
| 主链起点 / 终态 | **2026-10-26 23:09:49 → 2026-10-27 05:13:52** | — |
| 起点来源 | guard **自拉 restart #1**（`restart_cap.last_restart_at=23:09:47`）；`PL5_DailyCycle` 仍 **Disabled** | 符合 23:01 后自拉口径 |

**观察项 A（结构性，未改）**：26 个槽位中 10 个（`learning_artifact_sweep` / `learning_contract` / `observability_center_sweep` / `signal_gate_sweep` / `horizon_drift_sweep` / `oc_decision_sweep` / `direction_admission_shadow` / `research_sweep` / `process_monitor` / `continuous_review`）不走 `start_task()`，靠编排器「任务状态为 pending，强制标记完成」兜底。与 O-109 同源但已被兜底，**不产生假红**；建议下个专项统一接线（本轮不动）。

**已知结构性假红（T03 半边未做）**：05:13:51 `cycle_invariants passed=False failed=['workflow_terminal']`、`system_health overall=degraded degraded=['alerts_unhealthy', "pending_tasks=['observability_center_sweep']"]` —— 该 invariant 在**最后一个任务完成前 1s** 求值，属时序假红，非真失败。

## 2. 产出齐全性

| 项 | 实测 | 判定 |
|---|---|---|
| `prediction_archive.json[2026286]` | 存在（台账 212 期，2026070–2026286） | ✅ |
| `top_k ≡ argsort(-fused)[:8]` | **5/5 位一致** | ✅ |
| `probabilities[i] vs round(float(fused[top_k[i]]),4)` | **40/40 元素 maxdiff = 0** | ✅（2026286 > 2026271，新双舍入代码） |
| ΣP（8 个 `probabilities` 之和） | **0.8114 – 0.8162**（wan .8155 / qian .8114 / bai .8126 / shi .8162 / ge .8147） | ✅ 在 0.81–0.87；⚠ qian 距下沿仅 +0.0014 |
| `data/archive/reports/email_2026286.html` | 52853 B，05:13:31 | ✅ |
| 邮件双证据 | 「邮件发送成功」**2 行**（=1 次）+ `logs/email_send_lock.json` `status=sent` `period=2026286` | ✅ |
| HTML 未破版 | `<section>` **5/5**，`<div>` **307/307** | ✅ |
| 覆盖保证说明 | 在（80% / 32.77% / 「与模型/算法无关」原文齐） | ✅ |
| 契约列数 | `models/enhanced_predictor_v10.pkl` 顶层 `feature_cols` = **171** | ✅ |
| 配对串 | 「截止期号: 2026285，预测目标期: 2026286」差 **1** | ✅ |
| N-1 校准层 | `_recheck_model_layer_state.py` **exit 0 / OK**：`fusion_trace` 15/15 行含 `calib`；`p_itransformer` 均值 max **0.293**（阈值 ≥0.20） | ✅ |
| mix_weights（2.1） | `fused 0.65 / voted 0.25 / consistency 0.0` —— 较 10-26 的 `.35/.65` **回摆** | 行为观察，见 §2.1 |

### 2.1 mix_weights 回摆（观察，非缺陷）

10-25 `.65/.25` → 10-26 `.35/.65` → 10-27 `.65/.25`。三期两态交替 ⇒ **不是配置被回改，而是按期动态**。与 ΣP 严格同向：voted 主导期 ΣP 0.8227–0.8540（10-26），fused 主导期 0.8114–0.8162（本轮）。**不回改**，只在报告登记。

## 3. 数据新鲜度 / 哨兵 / A 类 / 任务22 / 决策项 / 数据面

| 节 | 结果 | 判定 |
|---|---|---|
| §3 连续性 `check_prediction_archive_continuity.py` | **exit 1**（常态）：断号恒 **5 期**（2026190/2026202/2026203/2026224/2026233）**未增加**；落后=**无** | ✅ |
| §3.5 信息哨兵 | **exit 0**｜n_period=**62** / σ̂=**0.008757** / LLR(μ1=.110)=**−36.697** / **NO_INFORMATION** / BF01≈**18.5** / watching_positions=**[]** / `sigma_drift_suspected=false` / `alert_reason=null` | ✅ 无告警 |
| §3.6 A 类入库 | **`01b1950`**（5 文件：best_feature_config / best_hyperparams / data_version / strategy_combo_weights；未 push） | ✅ |
| §3.7 任务22 | exit_code=**0**；`[LAO] 采集 A=5(有效 5) B=27 M=2 period=2026285`（中文无乱码）；history **10 行（+1）**；`generated_at=2026-10-27T05:13:47` 在本轮窗内 | ✅ 四项过 |
| §3.7 收敛 | DRIFTING｜w_L1=**0.26534**（触发 `W_L1_SINGLE_EXCEEDED 0.265>0.25` 与 `W_L1_RATE_EXCEEDED 0.265>0.1`）｜sum_p2=**0.104158**｜brier=0.090324｜Brier_rollsd=2.2e-05 | 只判稳定，**不判好坏** |
| §3.7 `writeback.landable_any` | ⚠ **字段在本轮产物中不存在**（`oc_learning_artifacts.json` 顶层仅 schema/generated_at/period/n_artifacts/n_valid/inventory_summary/artifacts/inventory/quality_snapshot/convergence/sources_missing；`grep landable` = 0 命中） | 判据需重定稿（见观察项） |
| §3.8② O-99 | 累计 **1/30**（consistency 恒 0.0，不计数） | 不做 |
| §3.8③ 写回通道 | `OC_APPLY_ENABLED = False`（`src/core/observability/oc_control.py:140`）；`enabled_actuators` 文件本体不存在（默认空） | 保持关闭 ✅ |
| §3.8 N-3 p_voted | n=**69** / p_fwer=**0.0722** / MDE80 **0.0171** > 观测 0.0098 / 需 ≈**211** 期 ⇒ **未达门** | 保留观察 |
| §3.8 θ others | ④ itransformer 不做（p=0.0934）｜⑤ λ 收缩不做（n=62<100）｜⑥ 特征缓存不做（4.06GB/7907MB） | 不变 |
| §3.9 数据面体检 | **exit 0**，`severity=ok`：rows **7760**（prev 7759，+1）/ gaps **0** / dup **0** / 数字越界 **0** / 缺失率 **0.0000%** / stale_days **1** / outlier(仅提示) **193** | ✅ ok |

## 4. 错误扫描（两口径不可混用）

| 口径 | ERROR | WARNING | CRITICAL | Traceback |
|---|---|---|---|---|
| ① 主链文件本轮范围 | **0** | **4653** | **0** | **0** |
| ② 完整探针窗 22:20–07:05 | **0** | **4660** | **0** | — |

- 三种格式全查：`[ERROR]`=0、` - ERROR - `=0、`| ERROR`=0、`[CRITICAL]`=0。**本轮 ERROR 归零**（上轮 1 条为 O-101 诚实标记，本轮该机制改走 INFO：`[adaptive_tuning] 检出真实退化(Top-8 滚动=0.7533 < 警示线 0.77): 已自动调参 applied=8 skipped=23`）。
- ①/② 差 7 条 = O-86 三组 logger 未接主链（已知）。
- **WARNING 结构骤变**：4634 条为 `[freshness]`（2317 × 2 个文件），1 条 `[regret]` 截断提示、1 条 `[register]`，其余 17 条为其他括号格式。

## 5. 自愈层

| 项 | 实测 |
|---|---|
| guard / keepalive | `pl5_guard.py` **pid 20604**（10-25 18:19:06 起）｜`pl5_keepalive.py` **pid 4848**（10-08 14:18:07 起），各 **1 个**，argv basename 精确匹配 ✅ |
| `_recheck_selfheal_freshness.py` | **exit 0** 判定「✅ 新鲜（所有常驻进程均晚于 `monitor/*.py`）」 |
| `restart_cap.json` | `restart_day=2026-10-26`、**count=1/6**、`last_restart_at=23:09:47` ⇒ **当日仅用 1 次** ✅（下轮必查③达成） |
| cap 族日志 | `restart cap` / `cap reached` **0 条** ✅ |
| 审计 defer 窗口 | 22:45:57 → 23:09:08 ≈ **23.2 min**（预算内）；末条 `lock held for 1242s (>900s)` 属预期 |
| defer 日志字段 | `blocked=False reason=pre-cycle audit running valid_until=- lock_pid=14044 lock_age=... defer_held=...` 齐全 ✅ |
| 计划任务（PL5_* + WB_*） | **7 项**：PL5_DailyCycle **Disabled**、PL5_DataQualityGate(10-26 06:25,0)、PL5_ObservabilityCenter(10-26 07:05,0)、PL5_PreCycleAuditGate(10-26 22:45:45,0)、PL5_PreLaunch_FreeMemory(10-26 21:55,0)、WB_DataCycleSentinel(10-27 06:19,0)、WB_WorkflowSnapshot(10-26 21:50,0) —— **6 项启用 + 1 项 Disabled，无缺失** ✅ |
| 残留锁 | `logs/pre_cycle_audit.lock` **不存在** ✅ |
| 环境洁净 | 未创建一次性计划任务、未覆盖 `exit.json`、未在 `logs/` 落临时文件（全部走 %TEMP%） ✅ |

## 6. 审计门

| 项 | 实测 | 判定 |
|---|---|---|
| `logs/pre_cycle_audit_exit.json` | `status=finished`、`exit_code=0`、`mode=real`、`updated_at=2026-10-26T23:09:11`（`note` 缺省，按需写入，非缺陷） | ✅ |
| 报告 | `results/pre_cycle_audit_20261026.md`（23:09:08）「**GATE_PASS — 放行启动日循环**」，总耗时 **23.1 min**（预算 90） | ✅ |
| 门禁明细 | FAIL=0、WARN=1（表内 2 行：过程完整性闸门 WARN + P5 RVR WARN）、DEBT=**2**（ruff_debt 74 / bandit_low 23，白名单） | ✅ |
| O-108 验真 | 本轮**仅一轮**审计 ⇒ 无 `_pass1` 副本、无 `logs/pre_cycle_audit_blockers.jsonl`（`NOT FOUND`）。`LastTaskResult=0` 与 `exit.json=0` 一致 | ⏳ 待「同日两轮」再现时验真 |
| O-97 验真 | 报告内 **pytest 条目 0 条** ⇒ **无触发点第 5 轮**，只记「待下次真失败验真」 | ⏳ |
| P3 `daily_check_2026-10-26.md` | mtime **23:09:02 < 主链 23:09:48** ⇒ **启动前快照** ✅；「过程监控」**pass** 且含 PSI 五位置（wan .0142 / qian .0144 / bai .0105 / shi .0262 / ge .0144，全 ok）；「**数据面体检: severity=ok rows=7759 gaps=0 dup=0 数字越界=0 缺失率=0.0000% 异常(仅提示)=193**」行仍在（**O-107 验真 ✅**）；Git 节真出数（修改 24 / 未跟踪 38） | ✅ |
| 评分口径 | 项目健康 **40/100**（新正常基线）、增量 **100/100**（无新增） | ✅ |

## 7. 成本口径（真·特征工程）

| 项 | 实测 |
|---|---|
| 真特征工程 | **208 次（全量 197 / 缓存命中 11）= 5736.1s = 26.3% wall，p50 29.0s** |
| `FEATURE_ENGINEERING` OP | 19 次 / 15574.0s / 单次 819.68s（= 训练 6 模型×5 位置整段，**不是特征工程**，脚本已自动纠错标注） |
| wall | 21844s（脚本口径）/ 21842.9s（state 口径） |
| 交付耗时（启动→send_report 结束） | **21822.2s**，z=**−0.28** ⇒ 非回归 |
| 全流程耗时 | **21842.9s**，z=**−0.24** ⇒ 非回归（本轮 tasks=26 仍短于基线均值） |

## 8. 本轮新发现：O-110（首现，静默行为变动，未改代码）

**现象**：23:24:37 起，每次预测调用输出
```
[WARNING] [freshness] 拒绝消费陈旧状态 logs/regret_weights.json: stale:48.1h>48.0h (age=48.059 h, period=None)
```
全轮 **2317 次**（= PREDICTION 调用数），加 `logs/applied_strategy_weights.json`（1153.1h > 720h）同为 2317 次，合计 **4634 条**，占本轮 WARNING 的 99.6%。

**是否新引入（已取证）**：`logs/daily_cycle_run_PROD_20261023/24/25.log.gz` 中同款告警 **均为 0 条** ⇒ **本周期首次触发**。

**根因链（file:line 实测）**：
1. `logs/regret_weights.json` `updated_at=2026-10-24T23:21:04`，此后 10-25 / 10-26 两轮均未写盘；
2. 未写盘原因 = O-35 决策死区：本轮日志 `[增强] regret权重更新: {... 'skipped': True, 'reason': 'decision_deadzone' ... 'dw_linf': 7.958e-05, 'decision_floor': 0.0001}`，`src/core/models/online_regret_weights.py:329-333` 判定 Δw 落在死区**跳过写盘**（该处注释明示「死区常态化跳过写盘…系正确稳态，非缺陷」）；
3. 死区跳过 ⇒ `updated_at` 永不刷新 ⇒ 文件 age 于 10-26 23:21 越过 48h；
4. `src/core/models/enhanced_predictor.py:2388` `if cfg.get("regret_apply") and self._is_evidence_fresh("logs/regret_weights.json", 48):` —— `regret_apply=true`（`config/scheduler_config_v8.json:53`），时效判定 False ⇒ **整轮不应用 regret 权重**；
5. 回落默认：本轮 23:24:36 `[O-35][S-SWITCH] 首次设置策略权重: [0.28, 0.08, 0.08, 0.14, 0.16, 0.26]`（= `DEFAULT_MODEL_WEIGHTS`），而 regret 文件为 stacking .2482 / hmm .1504 / copula .1505 / bsts .1003 / mamba .1505 / itrans .2000 ⇒ **L∞ 差 ≈0.07 ≫ decision_floor 1e-4**。

**定性**：设计内的 fail-visible 保护（而非崩溃），但**效果是「一次合法的空操作写」累积成「整条学习链静默退出」**，且该退出没有独立告警通道（仅靠 2317 条 WARNING 重复刷屏）。属「静默降级」类缺陷。

**为何本轮不修**：① 触碰 regret 权重 = 改预测主链，红线要求先有只读影子/等价性证明；② 属时效门限/语义类，按 §8 不在复检轮定稿。

**候选 patch（下轮立项，二者任选，均需等价性证明）**：
- W1（writer 侧，推荐）：`online_regret_weights.py` 在 `decision_skipped=True` 分支仍以**内容完全不变**的 payload 刷新 `updated_at`/落盘时间戳（语义 = 「当前基线仍为最新决策」），使时效不再被空操作写饿死；
- W2（consumer 侧）：`enhanced_predictor.py:2388` 对 `reason=decision_deadzone` 的 state 延长/豁免时效（等价于给死区态独立 TTL）。
- 附带（零行为变化）：`applied_strategy_weights.json` 的 2317 条告警属纯噪声——`_phase2_ab_active()` 为 False 时即使新鲜也不会应用（`:2428-2436`），可把 A/B 判定前移到新鲜度判定之前；但该 WARNING 目前是唯一「链未生效」证据，**不建议**改为静默。

## 9. 观察项（本轮状态）

| 项 | 本轮实测 | 趋势 |
|---|---|---|
| **O-110（新）** | regret 48h 时效首破 ⇒ 链退出；2317×2 条 freshness WARNING | 🟠 待立项 |
| O-106① | `monitor/pl5_guard.py:153` 仅 `stdout=f`，**无 `-u`/`PYTHONUNBUFFERED`** | 🟡 待定稿（未改） |
| O-106② | `models/observability_center_state.json` mtime **05:13:51**（已刷新）但 `period=None` / `generated_at=None` | 小项仍在 |
| O-103 | 邮件「覆盖=112% / 平均 102%」**第 4 轮未复现**（`grep` 0 命中） | 🟡 待定稿 |
| O-101 | 影子臂≡基线，累计剔除 **5 条 invalid**，有效裁决 **1/30** | 🟡 待立项（禁造偏置） |
| O-97 | 无触发点第 5 轮 | 🟢 |
| O-82 + O-95 | 健康 40/100（增量 100/100）第 17 轮；O-95 九项未动 | 🟡 立项 |
| O-23 | COPULA-RAMP **5/5 位置**全贴顶（第 13 轮） | 🟠 |
| O-35 | 最薄 **shi 1.157e-04**（wan 7.093e-04 / qian 1.378e-04 / bai 6.058e-04 / ge 7.661e-04）⇒ 较上轮 ge 7.400e-04 **恶化约 6.4×**；另本轮自学习按「Top-8 滚动 0.7533 < 警示线 0.77」判「真实退化」并自动调参 `applied=8 skipped=23` | 🟡 判据级（0.77 是固定阈值非统计检验；OI 期滚动 sd≈0.05，0.7533 仅 ≈−0.9σ） |
| O-46 | 手动探针 `n=310 / 62 期（2026222~2026285）`，平均名次 **5.481**、Top-5 .5355、Top-8 **.7645**、轨迹 z=**+1.25** MC p=**0.0955** ⇒ **未达准入门**（锁住=正确稳态） | 🟢 口径已订正 |
| mix 回摆 | fused .65 / voted .25（按期动态，与 ΣP 同向） | 🟡 观察·非缺陷 |

## 10. 待决策项（未达门，一行）

- **② O-99**：1/30（不做）｜**③ 写回通道**：`OC_APPLY_ENABLED=False` 保持关闭｜**④ itransformer**：p=0.0934 不做｜**⑤ λ 收缩**：n=62<100 不做｜**⑥ 特征缓存**：4.06GB/7907MB 不做｜**N-3 p_voted**：n=69 / p_fwer=0.0722 / MDE80 0.0171 / 需 211 期 ⇒ 保留观察。

## 11. 本轮无代码改动

- 未修改任何 `.py`；未创建一次性计划任务；未覆盖 `exit.json`；`logs/` 下仅落本报告副本（指定产物），无临时文件。
- 唯一写动作 = §3.6 A 类入库 `01b1950`（脚本授权路径，未 push）+ 本报告落盘。

## 12. 下轮必查（12 条）

1. **O-110**：`logs/regret_weights.json` 是否仍 >48h（若 Δw 越过死区写盘则自动恢复）；freshness WARNING 是否仍 2317×2。
2. `finalize_cycle: status=completed 26/26`，且 10 个尾/侧任务的「强制标记完成」兜底是否仍为 10。
3. `restart_cap` 当日用量（本轮 1/6）。
4. drift 是否仍 exit 0（A 类入库后复测）。
5. ΣP 是否仍在 0.81–0.87；`mix_weights` 本期是 fused 还是 voted 主导（记录，不回改）。
6. O-106① guard `-u`（`pl5_guard.py:153`）。
7. OC 状态文件 `period` 是否仍 None。
8. 哨兵 LLR 是否继续下行（本轮 −36.697 较上轮 −35.999 更负）+ `watching_positions` 是否仍空。
9. 任务22 四项 + **`writeback.landable_any` 字段是否存在**（本轮缺失 ⇒ 判据重定稿）。
10. 真·特征工程占比是否仍 ≈26%。
11. `daily_check_<date>.md` 是否仍有「数据面体检:」行。
12. O-46 按新口径手动跑一次；O-35 最薄位是否继续变薄。

---

## 13. 追加轮：O-110 修复（08:00–08:12，提交 `e1a0925`，未 push）

> 用户指令「请修复新发现」触发；本轮已在**红线内**按「writer 侧语义修复 + 只读等价性证明」路径落地，未触碰权重数值。

### 13.1 改了什么（file:line 实测）

| # | 文件 | 位置 | 改动 |
|---|---|---|---|
| A | `src/core/models/online_regret_weights.py` | `:330-348`（死区分支） | 死区改为「**不改权重、仍落盘**」：`_save(cur, meta)` 刷新 `updated_at`；`meta.deadzone_touch=True` 留痕；日志改为「保持权重不变并刷新状态时间戳」 |
| A' | 同上 | `:142-145`（模块注释） | 订正「死区=跳过写盘」的旧表述 |
| B | `src/core/models/enhanced_predictor.py` | `:2428-2447` | A/B 护栏**前移**到新鲜度判定之前：`if _swp.exists() and not self._phase2_ab_active(): debug ... elif _swp.exists() and self._is_evidence_fresh(...): apply` |
| 锁 | `tests/unit/test_o110_evidence_age_regression.py` | 新增 4 例 | 死区刷新 `updated_at` 且权重逐位不变 / `EvidenceGuard` 恢复 fresh / A/B 未激活不探测 / A/B 激活仍探测 |
| 锁 | `tests/unit/test_o35_decision_impact_gate.py` | `:56` 等 | 用例改名 `test_deadzone_skips_weight_change` + 语义订正（跳过的是「权重变更」不是「写盘」） |

### 13.2 为什么这样改（等价性论证）

1. **权重零漂移**：死区分支写盘内容是 `cur` 本身，`_round_normalized(cur)` 对已 6 位量化的 `cur` 是恒等映射 ⇒ 落盘 `weights` 与改前**逐位相同**（实测 `weights identical: True`）。决策层完全等价，不产生换号 churn。
2. **只修「时效语义」**：`updated_at` 的语义由「上次权重变更」修正为「最近一次评估」——因为 `meta.rates`/`n_records` 本来就每轮在变，文件内容确实被更新，旧语义才是错的。
3. **B 段零行为差**：原逻辑 `freshness and (not A/B → skip)`，即 A/B 未激活时结果恒为「不应用」。新逻辑先判 A/B，结论相同，只省掉一次文件时间戳解析与一条误导 WARNING。

### 13.3 生产态等价性证明（只读，生产文件未变）

把真实 `logs/regret_weights.json`（mtime 2026-10-24 23:21:04，md5 `e9de1504…`）复制到 `%TEMP%` 后跑 `update_from_archive`：

| 项 | 改前 | 改后 |
|---|---|---|
| `updated_at` | 2026-10-24T23:21:04 | **2026-10-27T08:10:01** |
| `EvidenceGuard(48h)` | `stale:56.8h>48.0h` → **fresh=False** | `ok` → **fresh=True** |
| `weights` | stacking .248205 / hmm .150422 / copula .150506 / bsts .100311 / mamba .150518 / itransformer .200038 | **完全相同** |
| `deadzone_touch` | — | True |
| 生产文件 | md5 `e9de1504a8c08da0d1abeb8421f5c29b`、mtime 10-24 23:21:04 | **一致（未被触碰）** |

### 13.4 验证矩阵

| 检查 | 结果 |
|---|---|
| `py_compile` ×2 | OK |
| ruff（与备份基线**逐码**对比） | 两文件 finding 集**完全一致**（enhanced_predictor 8 条历史 DEBT 不变；新测试文件 All checks passed） |
| 定向测试 | **71 passed**（O-35 / regret_shrink / regret_topk_guard / O-110 ×4 / oc_decision / phase2_ab_ttl / self_learning_decision） |
| `pre_deploy_smoke` | **exit 0**（"今晚 23:01 可安全加载新代码"） |
| 全量 `pytest tests/unit --basetemp`（新目录） | **1997 passed / 3 skipped / 352.65s**（基线 1993 + 新增 4，无失败） |
| drift 复跑 | 提交后 **exit 0**（改前因未提交曾短暂 exit 2） |
| 生产状态文件 | `logs/regret_weights.json` md5 与 mtime 均未变；`logs/applied_strategy_weights.json` 未变 |
| 环境 | 无 `pre_cycle_audit.lock` 残留；无一次性计划任务；临时文件全部落 `%TEMP%` |

### 13.5 生效时点与下轮验真

- 改动**下周期 22:00** 新进程加载生效（当前已完成的 2026286 轮仍跑旧代码，其归档不受影响）。
- 下一轮 23:10 左右 `update_from_archive` 写盘即自动恢复新鲜，23:24 起的预测将重新消费 regret 权重；**若下轮 `[dynamic_weights] 应用 regret 权重` 出现且 freshness WARNING 归零 ⇒ 修复验真通过**。
- 若下轮仍见该 WARNING ⇒ 说明 `updated_at` 未被刷新（回退点=`backups/20261027_075834_online_regret_weights.py`）。
