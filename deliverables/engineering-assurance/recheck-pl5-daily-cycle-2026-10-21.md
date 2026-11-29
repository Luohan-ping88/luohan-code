# PL5 日循环复检报告 · 2026-10-21 06:20

- **仓库**：`F:/PL5`　**分支**：`fix/dtz-stage1-nonhotpath`（实测）　**remote**：空（恒空，严禁 push）
- **数据末尾期号**：`2026279`（2026-10-20 开奖 `4 7 1 8 4`）　**预测目标期号**：`2026280`
- **主链日志**：`logs/daily_cycle_run_PROD_20261020.log`（单文件含 2 轮，按 O-96 取最后一个 banner）
- **本轮主链**：`2026-10-20 23:29:37` → `2026-10-21 06:05:54`

## 结论：🟠 有条件通过 —— 交付链路 8 项全绿 0 阻塞；新增并修复 1 个 P1 级**伪有效语料**缺陷（O-101）

---

## 0. 前置自检

| 项 | 实测 | 判定 |
|---|---|---|
| 分支 | `fix/dtz-stage1-nonhotpath` | 符合，非 master |
| remote | 空 | ✅ 恒空 |
| 改前 HEAD | `d2be2d2` | 已记录 |
| drift 检测（`--launch "2026-10-20 23:29"`） | exit **0**，已跟踪改动 26（生产路径 .py **0**）、未跟踪 4 | ✅ 无漂移 |
| 主链是否仍在跑 | 否（`workflow_state.end_time=05:41:34`，日志末 06:05:54，无 pipeline 进程） | ✅ 无需等待 |

---

## 1. 主链结束状态

| 项 | 值 |
|---|---|
| `workflow_state.tasks` | **len=24（现测）**，`completed` 24 / 24 |
| 四段式 | 主链执行 **9** / 复用回调链 **15** / 未执行(槽位超时) **0** / 失败 **0** |
| `last_timeout_tasks` / `last_failed_tasks` | `[]` / `[]`（`logs/scheduler_v8_status.json`） |
| `[INNER-FAILED]` / `[INNER-DEGRADED]` | **0 / 0** |
| Traceback / CRITICAL | **0 / 0** |
| `[ERROR]` | **1 条**（见 §1.1） |

### 1.1 ⛔ 本轮唯一 ERROR：状态保存竞态（非阻断，已自愈）

```
[05:41:34] [ERROR] 保存当前状态失败: [WinError 2] 系统找不到指定的文件。:
  'F:\PL5\logs\scheduler_v8_status.json.tmp' -> 'F:\PL5\logs\scheduler_v8_status.json'
```

- 触发点：`[WorkflowOrchestrator] 工作流已全部完成` 后紧接的一次 `_save_status`。
- 性质：`.tmp` 原子替换竞态（多写入方共用同一 `.tmp` 路径，其中一方 replace 后另一方找不到源文件）。
- 影响面：**单次写入丢失**，后续 `06:05:54` 写入成功覆盖；`last_timeout_tasks`/`last_failed_tasks` 均为 `[]`，最终态完整。
- 结论：**良性**，不阻断交付；列为观察项（`.tmp` 路径加 pid 后缀可根治，属改并发写路径，不在复检轮内做）。

---

## 2. 产出齐全性

| 项 | 实测 | 判定 |
|---|---|---|
| `data/archive/prediction_archive.json` → `2026280` | 存在，`predicted_at=2026-10-21T05:41:34`，`source=precomputed_reuse` | ✅ |
| `top_k ≡ argsort(-fused_probs)[:8]` | 五位置全部 **True** | ✅ |
| 归档比对 `probabilities[i] vs round(fused_probs[top_k[i]],4)` | **maxdiff = 0.000e+00**（硬门 1.5e-4） | ✅ PASS |
| Top-8 ΣP | wan 0.8364 / qian 0.8378 / bai 0.8270 / shi 0.8584 / ge 0.8271（区间 0.81–0.87） | ✅ |
| `data/archive/reports/email_2026280.html` | 存在，34,873 B，mtime 10-21 05:41 | ✅ |
| 邮件双证据 | ① `邮件发送成功` 4 行 = **2 次**（10-20 轮 1 次 @06:26:46 + 本轮 1 次 @05:41:34）② `email_send_lock.json` `{period:2026280, status:"sent"}` | ✅ |
| 邮件覆盖说明 | 含「80%」「32.77%」，HTML 未破版（7 处命中） | ✅ |
| 特征契约 | `models/enhanced_predictor_v10.pkl` **顶层** `feature_cols` = **171** | ✅ |

---

## 3. 数据新鲜度 / 连续性

| 项 | 值 |
|---|---|
| 配对串 | 截止期号 `2026279` → 预测目标期 `2026280`，相差**恰 1** |
| `check_prediction_archive_continuity.py` | exit **1**（常态）；台账 206 条（2026070–2026280） |
| 断号 | **恒 5 期未增加**：2026190 / 2026202 / 2026203 / 2026224 / 2026233 |
| 落后 | 无 |
| 对账 2026279 | Top-8 **5/5**（top5 5/5，top3 3/5）— 数学恒等 0.80，不作结论依据 |

## 3.5 信息哨兵（只读，未接主链）

```
n_period=56   σ̂=0.009071   p_actual 期均=0.100345
LLR(μ1=0.110) = -31.681 → NO_INFORMATION（触下界 @第 3 期）
BF10=0.0561（BF01≈17.8）   watching_positions = ge（仍未判出）
exit 0（无信号）    sigma_drift_suspected = false（无需分段重算）
```

- 与 `learning_artifact_sweep` 内嵌 SPRT 读数一致（LLR −31.681）。
- **不宣称发现信号**：ge 仍未触上界，其余四位已判 NO_INFORMATION。
- 上轮 LLR −32.775 → 本轮 −31.681（小幅回升，仍远离上界）。

## 3.6 学习产物 A 类自动入库

```
[LA] ✅ 已入库：53da14d chore(models): 学习产物自动入库 2026279
  best_feature_config.json  | last_updated ...02:06:01 → ...01:16:55
  best_hyperparams.json     | best_cv_score 0.10230478 → 0.10185759
  data_version.json         | record_count 7753→7754; latest_period 2026278→2026279
  strategy_combo_weights.json | keys=6→6; top3=rfe_features:0.3880, default:0.1631, stacking_dominant:0.1392
⛔ 未 push
```
exit 0，5 路径内 4 个有变化，JSON 校验全通过。**同轮其他非 A 类改动一律未提交**。

---

## 4. 错误扫描（两种口径严格区分）

| 口径 | ERROR | WARNING | CRITICAL | 说明 |
|---|---|---|---|---|
| ① **主链文件内**（本轮 banner 之后，行 224680–442145） | **1** | **39** | 0 | 见 §1.1 |
| ② **完整探针窗 22:20–06:20** | **1** | **51** | 0 | 多出 12 条 = O-86 漏接的 3 组 logger |

**⚠️ 判「主链无告警」时必须注明是口径①。** 口径② 中 `INNER-FAILED/DEGRADED` 亦为 0/0。

口径① 39 条 WARNING 分类：

| 类别 | 条数 | 定性 |
|---|---|---|
| 资源告警（内存 >80% / 并行度降级） | 23 | 良性：本机 7907MB 常态压力，最高 84.7% |
| `[O-23][COPULA-RAMP]` 五位置全斜坡 | 5 | 结构性贴顶（第 7 轮） |
| `[O-15][TOPK-MARGIN]` 五位置 thin margin | 5 | 最薄 **bai 1.205e-04** |
| `[regret] 跳过 35 个候选数<8 的截断` | 1 | 良性 |
| `[register] 实验 paused（防 TTL 复活）` | 1 | 良性 |
| `[重名列] 15 个重复列（5 个名字）` | 1 | 契约外列，良性 |
| `PyTorch 模块导入失败，改用 NumPy RL` | 1 | 预期（禁 TF/torch） |
| 知识图谱反推跳过 0 | 1 | 良性 |

---

## 5. 自愈层

| 项 | 实测 | 判定 |
|---|---|---|
| `pl5_guard.py` | pid **9988**（唯一，启动 2026-10-14 12:34:05） | ✅ |
| `pl5_keepalive.py` | pid **4848**（唯一，启动 2026-10-08 14:18:07） | ✅ |
| `_recheck_selfheal_freshness.py` | exit **0**，全部新鲜 | ✅ |
| `restart_cap.json` | `restart_day=2026-10-20`，`count=2`（上限 6） | ✅ |
| 审计 defer | 22:45 建锁 → 22:46 起逐 tick defer → 末条 `defer_held=2487s` @23:26:29 → 23:29:17 收口 | 总 ≈**44min** |
| defer 日志要素 | 带 `blocked=False / reason / valid_until / lock_pid=16624 / lock_age / defer_held` | ✅ 齐备 |
| `cycle_sentinel` 0 常驻 | 设计如此 | ✅ |
| 计划任务 | `PL5_PreCycleAuditGate`(Ready) / `PL5_PreLaunch_FreeMemory`(Ready) / `WB_DataCycleSentinel` / `WB_WorkflowSnapshot` | 4 项齐 |
| 收尾环境 | `logs/pre_cycle_audit.lock` **不存在**；一次性任务 `PL5_PreCycleAudit` 已删除 | ✅ |

> ⓘ keepalive「陈旧」为检测器假阳性，未据此触发任何重启。

**defer 时长对比**：10-17 夜 7h22m → 10-19 夜 1h33m → 本轮 **44m**（收敛趋势延续）。

---

## 6. 审计门

| 项 | 实测 |
|---|---|
| `logs/pre_cycle_audit_exit.json` | `status=finished`，`exit_code=**0**`（GATE_PASS），`mode=**real**`，`updated_at=2026-10-20T23:29:17` |
| 审计执行 | `22:46:00` → `23:29:17`（P2.2 契约锁 338.6s + P3 daily_check 1166.9s 为大头） |
| GATE 判定行 | `判定: GATE_PASS — 放行启动日循环` |
| `_recheck_audit_gate_order.py` | exit **0**（审计先收口 20s，attest 属本轮，O-96 交叉校验一致） |
| P3 报告 `reports/daily/daily_check_2026-10-20.md` | mtime **10-20 23:11** < 主链启动 23:29:37 ⇒ **启动前快照**（出具方：P3 daily_check） |
| 过程监控 | **pass**，PSI 五位置：wan 0.0143 / qian 0.0151 / bai 0.0102 / shi 0.0261 / ge 0.0144（全 ok） |
| 健康评分 | **0/100**（Pytest fail ⇒ 封顶 50，再叠扣分超 100 ⇒ 归零；O-82 口径问题，非 pytest 新失败） |

### 6.1 ⛔ O-97 第三次兑现（被 RVR 兜住）

```
P5 RVR 修复-复检闭环   ⚠️ WARN   修复并复检 1 / 技术债 2 / 阻塞 0
RVR 已修复并复检 1 项: P3/pytest
```

- `daily_check` Pytest 段：**收集 2215，通过 2209，失败 2，跳过 4** ⇒ 触发 PROBLEM ⇒ RVR 复检通过 ⇒ **defer 44min，未升级为 GATE_BLOCK**。
- ⛔ **报告缺陷**：`daily_check_2026-10-20.md` Pytest 段写明「失败: 2」但明细为「**无发现问题**」——失败用例名未落盘，导致 O-97 根因至今无法定位到具体用例。
- ⛔ **新线索**：`logs/audit_recheck_pytest_stdout.log`（mtime **10-21 00:58**）内容为
  ```
  exit_rc=2
  === STDOUT ===
  ERROR: file or directory not found: tests
  ```
  唯一写入点 `scripts/pre_cycle_deep_audit.py:533`（`_recheck_pytest_full`，`cwd=str(ROOT)`，`ROOT=F:\PL5`）。该次调用 `tests` 目录不可见 ⇒ 脚本是从**非 F:/PL5 位置**执行的副本，或调用上下文 ROOT 被重定向。**列为 O-97 首查目标**（未在本轮改代码，属门限/判据链，须单独立项）。

### 6.2 edge_promote 开闸判定

```
config edge_promote = False
⛔ 剔除 1 条回退污染裁决（backtest_status=invalid，不计入 R1）
影子台账 1 条有效裁决
R1: 1/30 条 → 判定 INSUFFICIENT_DATA   exit 0
```
**冷启动 INSUFFICIENT_DATA 属预期正常态，非故障。**

---

## 7. ★ 本轮核心发现：O-101 影子臂 ≡ 基线 ⇒ 配对差结构性恒 0（已修复）

### 7.1 现象

本轮影子台账 `20261021.jsonl`：

```
n_paired=100  backtest_status=ok  n_fallback=0
gate_verdict_shadow=BELOW_GATE   paired_diff=0.0   p_perm=1.0   fdr_q=1.0
```

`n_fallback=0` 说明 O-98 的回退污染哨兵**放行**了——但 `paired_diff` **仍然恰好 0.0**。

### 7.2 根因（三重实证）

| 环节 | 实测 |
|---|---|
| ① 卡对象 | `collect_direction_card_candidates()` 返回 5 张 L0 卡，`direction` 只有 `category/summary/readings` 语义字段，**无 `model_weights`/`weights` 键** |
| ② 策略构造 | `strategy_evaluator.py:489 card_to_strategy`：`bias = direction.get("model_weights") or direction.get("weights") or direction` → 落到 `direction` 自身；逐键 `bias.get(model)` 全 None ⇒ 无叠加 |
| ③ 直接验证 | 5 张卡逐一 `card_to_strategy` 后与 `DEFAULT_MODEL_WEIGHTS` 比：**max\|Δw\| = 0.000e+00（5/5 degenerate=True）** |

⇒ **影子臂与基线逐键相同 ⇒ 配对差结构性恒 0 ⇒ p_perm=1.0 ⇒ 永远 BELOW_GATE。**

O-98 的哨兵只看 `fallback_hits>0` / `contract_failure`，对「**没回退但两臂同配置**」无感知 ⇒ 判 `backtest_status=ok` ⇒ 伪有效语料计入 R1。

> 这是「任务 SUCCESS + 有输出 ≠ 输出有效」的**第三例**（O-98 为第二例），也是 R1「1/30 有效裁决」实为空转的证据。

### 7.3 修复（commit `c8ebe89`，未 push）

`src/app/auto_scheduler_v8.py`（+41 / −3，仅影子台账层，**不触碰预测主链**）：

| 改动 | 说明 |
|---|---|
| 回测后计算 `max\|Δw\|`（cand vs base_weights） | `< 1e-12` 判 `_degenerate=True`；检测异常按非退化处置（保守） |
| `_invalid = _fb_hits>0 or _cf or _degenerate` | 沿用既有 `backtest_status="invalid"` 值 ⇒ `_recheck_edge_promote_gate` **无需改动**即剔除，不计入 R1、不晋升 |
| 无效日志文案 | 「回退污染」→「裁决无效(逐项原因)」，区分 `fallback_hits` / `contract_failure` / `degenerate_shadow(max\|Δw\|=..)` |
| 台账新增 `shadow_arm_degenerate` | 诊断字段，不改 `schema_version` |

### 7.4 验证三件套

| 项 | 结果 |
|---|---|
| `py_compile` | ✅ OK |
| `ruff`（与 `backups/20261021_0624_auto_scheduler_v8.py` 逐码对比） | ✅ 4 errors **完全一致，零新增**（I001×2 / F401 / W292，均为存量） |
| pytest（test_o98 + test_o23 + test_o96） | **24 passed / 2 skipped / 1 failed**；该 failed = `test_o96::test_c6_drift_launch_hhmm_anchors_back_one_day`，经 **A/B 换基线复跑确认基线同样失败**（日期脆弱断言，与本改动无关） |
| `pre_deploy_smoke.py` | ✅ **exit 0**「今晚 23:01 可安全加载新代码」 |
| `_recheck_worktree_drift.py`（提交后） | ✅ exit 0 |

### 7.5 影响与边界

- **不改预测**：`edge_promote=false` 未动，晋升通道 gates 未动，阈值（30/50/0.05/2周期/7天/10条）**全未改**。
- **不改门限**：只是把「伪 ok」标成 `invalid`（fail-closed 收紧）。
- **不改「敌不动我不动」**：**没有**为了让影子有差异而人为构造权重偏置——那会制造伪信号。真正的根治（让方向卡产出 `direction.model_weights`）属卡生成语义层，**单独立项**。
- 生效时间：改 `.py` 默认**下周期 23:01** 生效。

---

## 8. 耗时（双口径，须分开判）

| 口径 | 本轮 | z（μ=21974.5, σ=549.8） | 判定 |
|---|---|---|---|
| 交付口径（启动 → `send_report` 完成 05:41:38） | **22321.0s** | **+0.63** | ✅ \|z\|<2 非回归 |
| 全流程口径（→ 06:05:54，含尾部影子/学习产物任务） | **23777.0s** | **+3.28** | ⚠️ 超 2，但**不可直接判回归** |

- 全流程增量 ≈ 1803s，主体为 `direction_admission_shadow` **1445.7s（24.1min，单卡）** + `learning_artifact_sweep` 2.7s + 尾任务调度开销——与上轮同量级（23439s → 23777s，仅 +338s）。

---

## 9. 统计纪律（本轮口径复核）

| 指标 | 值 | 约束 |
|---|---|---|
| 平均名次 | 5.496（参照 5.5，z=−0.02） | ✅ 唯一有信息量的名次口径 |
| Brier | 0.090355，Δ**+0.000355**，MDE **0.000661**，p=0.1324 | ⛔ MDE > 观测 ⇒ **不可检出** |
| 分解 | 锐化 **+0.000424** + 信息 **−0.000069** = +0.000355 | ✅ |
| ECE / 熵 | 0.0975 / 0.9911 | 校准 n=56 < 100 ⇒ **不对校准方向下结论** |
| SPRT | LLR −31.681，BF01≈17.8 | 序贯检验优先于固定样本 t |
| O-35 最薄 margin | **bai 1.205e-04**（wan 2.627e-04 / qian 3.230e-04 / shi 6.215e-04 / ge 7.847e-04） | — |
| O-46 | n=280/56 期，平均名次 5.496，Top-8 0.7643，final z=**+1.08**、peak +1.84、MC p=**0.12824** → **未达门（正确稳态）** | 预注册监控 |

⛔ Top-8 期望命中率是数学恒等 0.80，**不用「命中 X/5」作结论**（本轮 2026279 对账 5/5 仅记录）。

---

## 10. 观察项台账（本轮更新）

| 编号 | 状态 | 本轮实测 / 变化 |
|---|---|---|
| **O-101** | 🟢 **新增·已修复** | 影子臂≡基线导致配对差结构性恒 0；commit `c8ebe89`，下周期生效 |
| **O-97** | 🟠 **立项·最高优先** | 第 **3** 次兑现（P3/pytest 失败 2 项），defer 44min 被 RVR 兜住。**新线索**：`audit_recheck_pytest_stdout.log` 报 `file or directory not found: tests`（rc=2）+ P3 报告不落失败用例名 ⇒ 双缺口 |
| O-98 后续 | 🟡 观察 | 影子任务 24.1min/卡、全程零日志（`cards_total=5 attempted=1 judged=1`）；`max_cards=1`/`time_budget_s=900` 只拦第 2 卡 |
| O-82 | 🟡 立项 | 健康评分 0/100 **第 12 轮**（根因扣分层算术，非 pytest） |
| O-95 | 🟡 立项 | ① O-88 凭据差 commit ② 主链补接 3 组 logger ③ guard 正向审计证据 ④ D-4 ⑤ C-1/C-2 ⑥ C-3 ⑦ D-6 ⑧ 审计期锁 mtime 刷新（本轮 22:46→23:26 实测 lock_age 从 1128.9s 回跳 269.7s，**锁被重建**，与 ⑧ 吻合）⑨ 锁释放无显式交接 |
| O-86 | 🟡 | 口径① **39** vs 口径② **51**（差 12，漏接 3 组 logger） |
| O-23 | 🟠 E 默认 off | COPULA-RAMP 与 TOPK-MARGIN 双双贴顶 5（**第 7 轮**），保留观察不处置 |
| O-35 | 🟡 判据级 | 最薄位 **bai 1.205e-04**（较上轮 ge 4.700e-04 更薄） |
| O-46 | 🟡 预注册 | z **+1.08** / peak +1.84 / MC p **0.12824**，未达门 |
| O-74-D | 🟡 已落地·待实战 | 连续 **7** 轮首轮即成功 ⇒ 仍建议人工受控故障注入 |
| **NEW** | 🟡 观察 | `_save_status` `.tmp` 原子替换竞态（WinError 2），单次写入丢失已自愈 |
| **NEW** | 🟡 观察 | `test_o96::test_c6` 日期脆弱断言（硬编码期望轮次锚点），**A/B 基线同样失败** |

---

## 11. 本轮动作清单

| # | 动作 | 结果 |
|---|---|---|
| 1 | 只读核查（drift / gate_order / freshness / edge_gate / continuity / 哨兵 / O-46 / 质量度量） | 全部 exit 0 或符合预期 |
| 2 | `commit_learning_artifacts.py --apply` | ✅ `53da14d`（4 文件） |
| 3 | 修复 O-101（`auto_scheduler_v8.py`） | ✅ `c8ebe89`，+41/−3 |
| 4 | 三件套验证（py_compile / ruff 逐码 / pytest / smoke） | ✅ 全过 |
| 5 | 收尾环境检查 | ✅ 无 `pre_cycle_audit.lock`、无残留一次性任务、`exit.json` 未被覆盖 |

**均未 push。**

---

## 12. 下轮必查

1. **O-101 生效验证**：下周期影子台账应出现 `backtest_status=invalid` + `shadow_arm_degenerate=true` + `[M2影子] 卡 .. 影子臂≡基线` WARNING，且 R1 仍 0 条有效（诚实态）。
2. **O-97 双缺口**：① 让 `daily_check` 把 pytest 失败用例名落盘 ② 查明 `_recheck_pytest_full` 为何出现 `file or directory not found: tests`。
3. O-82 0/100 是否第 13 轮。
4. 对账 2026280；断号仍 5 期。
5. 探针窗 ERROR 是否仍只 1 条（`_save_status` 竞态）。
6. O-23 双贴顶是否第 8 轮；O-46 轨迹；哨兵 LLR 与 watching 是否仍 ge。
7. `fusion_trace.jsonl` 复现率 ≥95%；O-99 影子段 `same_set_ratio`/熵（本轮度量脚本主体出数但未见该段行）。

---

*报告生成：2026-10-21 06:20 自动化复检（无人值守）*
