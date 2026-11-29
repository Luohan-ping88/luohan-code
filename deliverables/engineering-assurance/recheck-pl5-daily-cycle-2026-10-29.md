# PL5 日循环复检报告 — 2026-10-29

> 数据末尾期号 **2026287**（2026-10-28）｜预测目标期号 **2026288**
> 主链日志 `logs/daily_cycle_run_PROD_20261028.log`（本轮唯一，1 个 banner）
> 结论：**🟠 有条件通过** —— 交付 9/9 全绿、0 崩溃、0 独立新故障；**两项真缺陷已修复并入库**（O-114 / O-115）。

---

## 0. 前置自检

| 项 | 实测 | 判定 |
|---|---|---|
| 分支 | `fix/dtz-stage1-nonhotpath` | ✅（未假设 master） |
| remote | 空 | ✅ |
| `git log -3` | `31d2ac7` / `46b0670` / `24a5bf1` | — |
| 工作树漂移 `_recheck_worktree_drift.py --launch "2026-10-28 23:01"` | **exit 2** | ⚠️ 见下 |
| `git status --porcelain` 总数 | 47 = 36 已改 + 11 未跟踪（复检后 44） | — |

**漂移明细（首屏列出）**：7 个生产路径 `.py` 未提交 —— `monitor/{cycle_sentinel,pl5_guard,pl5_proc_utils,stop_stale_cycle}.py`、`src/core/monitoring/{health_aggregator,state_contract}.py`、`src/core/adaptive/gate_api.py`。
其中 **3 个在本轮启动前已改动并被加载**（`pl5_proc_utils.py` 10-28 15:44、`state_contract.py` 15:21、`health_aggregator.py` 15:21）⇒ 该批缺陷按「工作树代码」查。
⛔ 红线：自动 commit 工作树属禁止项，仅登记、待人工确认。

---

## 1. 主链终态

| 项 | 实测 | 判定 |
|---|---|---|
| 日志 banner 数 | 1（O-96 单轮，无需切轮） | ✅ |
| banner 起点 / `workflow_state.start_time` | 23:11:21 / 23:11:31.4 → **Δ=10.4s < 120s** | ✅（非 exit 3） |
| 终态 | 2026-10-29 01:22:45 | — |
| `workflow_status` | `completed` | ✅ |
| `tasks` | dict，**len=26**，status 计数 `{completed: 26}`，non-completed `[]` | ✅ |
| `pending_or_failed` | 空（O-109 已闭环，连续 3 轮维持） | ✅ |
| 四段式末段 | `✓ ×26` 全 SUCCESS，**Z=0 / W=0** | ✅ |
| 取证：任务已启动 / 已完成 / 强制标记完成 | **16 / 26 / 10**（10 个尾/侧任务走兜底，非缺陷） | ✅ |
| `[INNER-FAILED]` / `[INNER-DEGRADED]` | **0 / 0** | ✅ |
| Traceback | **0** | ✅ |
| wall | 23:11:31 → 01:22:45 = **7874.4s** | ✅ 新基线 7500–9000s 带内（第 2 轮稳态） |
| `cycle_invariants` | `passed=False failed=['workflow_terminal']` | ⚪ 末任务完成前 1s 求值，T03 半边未做的时序假红 |

---

## 2. 产出齐全性

| 项 | 实测 | 判定 |
|---|---|---|
| 配对串 | 「截止期号: **2026287**，预测目标期: **2026288」**（11 处，差恰 1） | ✅ |
| `prediction_archive.json` 目标期条目 | 有（214 键，末位 `2026288`） | ✅ |
| 契约列数 | `models/enhanced_predictor_v10.pkl` 顶层 `feature_cols` = **171** | ✅ |
| `top_k ≡ argsort(-fused_probs)[:8]` | **5/5 全等** | ✅ |
| ΣP（8 个 `probabilities` 之和） | wan .8283 / qian .8305 / bai .8562 / shi .8478 / ge .8252 → **0.8252–0.8562** | ✅ 0.81–0.87 带内 |
| 归档比对 maxdiff（`probabilities[i]` vs `round(float(fused_probs[top_k[i]]),4)`） | **0**（硬门 1.5e-4） | ✅ |
| 邮件双证据 | 日志「邮件发送成功」**2 行 = 1 次** + `logs/email_send_lock.json` `status=sent / period=2026288` | ✅ |
| 邮件 HTML 结构 | `data/archive/reports/email_2026288.html`：`section` **5/5**、`div` **307/307** | ✅ |
| 覆盖保证说明 | 原文「…单位置 80%、五位 32.77%…**与模型/算法无关**；任何 8 码方案的期望覆盖完全相同」完整在 | ✅ |
| N-1 校准层 `_recheck_model_layer_state.py` | **exit 0 / verdict OK**；fusion_trace 25/25 带 `calib`；`mean_max_p_itransformer=0.2919`（≥0.20） | ✅ |
| O-113 不回退 | `data/archive/raw_model_scores.jsonl` 2026288 **5/5** 行带 `p_stacking/p_hmm/...` + `calib` | ✅ |
| O-110 不回退 | 主链「应用 regret 权重」**2466 次**；`[freshness]` WARNING **0**（原 4634） | ✅ |

### 2.1 ΣP 越界自查（登记，不回改）

`fusion_trace.jsonl` 2026288 五位置 `mix_weights` = **fused .35 / voted .65 / consistency 0.0**（五位置一致）。
⚠️ 观察：`mix` 原记为「按期交替」，本轮为**连续第 2 轮 .35/.65**（10-26 .35/.65 → 10-27 .65/.25 → 10-28 .35/.65 → 本轮 .35/.65），与 ΣP 同向（voted 主导 ⇒ ΣP 上移到 0.82–0.86 档）。非缺陷，登记。

### O-35 最薄 margin（第 15 轮）

| 位置 | 8th−9th margin |
|---|---|
| wan | 3.440e-03 |
| qian | 6.500e-04 |
| bai | 6.420e-03 |
| **shi** | **4.900e-04（最薄）** |
| ge | 9.900e-04 |

上轮最薄 ge 4.444e-04 ⇒ 本轮 4.900e-04，**基本持平（≈1.1×）**。
另有 `[adaptive_tuning] 检出真实退化(Top-8 滚动=0.7600 < 警示线 0.77) applied=8 skipped=23` —— 0.77 是固定阈值非统计检验，判据级，**禁在复检轮改**。
逐位 Top-8 滚动命中率（n=30）：wan .70 / qian .833 / bai .733 / shi .767 / ge .767，均值 .7600。⛔ Top-8 期望命中是数学恒等 0.80，不得据「命中 X/5」下结论。

---

## 3. 数据新鲜度 / 哨兵 / 入库 / 体检

| 项 | 实测 | 判定 |
|---|---|---|
| 配对串 | 见 §2 | ✅ |
| `check_prediction_archive_continuity.py` | **exit 1**（常态）；断号恒 **5 期**（2026190/2026202/2026203/2026224/2026233）**未增加**；落后=无 | ✅ |
| 信息哨兵 `information_sentinel.py` | **exit 0**；n=**64** / σ̂=**0.008725** / LLR(μ1=.110)=**−36.768** / **NO_INFORMATION** / BF01≈**17.4** / `watching_positions` **[]** | ✅ 未触上界 |
| A 类入库 `commit_learning_artifacts.py --apply` | **exit 0 → `1882a52`**（4 文件：best_feature_config / best_hyperparams / data_version 7761→7762 / strategy_combo_weights）；**未 push** | ✅ |
| 数据面体检 `data_quality_gate.py` | exit 0；`severity=ok` / rows **7762** / gaps 0 / dup 0 / 数字越界 0 / 缺失率 0 / stale_days 1 / outlier 193 | ✅ |

### 3.7 任务 22 `learning_artifact_sweep`（只读）

| 检查 | 实测 |
|---|---|
| ① 日志含 `【任务22】学习产物观测` + `[LAO]` 中文无乱码 | ✅（`01:22:43` / `01:22:44`） |
| ② `tasks['learning_artifact_sweep'].result.exit_code` | **0** |
| ③ `oc_learning_artifacts_history.jsonl` 每轮 +1 | ✅ 12 行，末行 `2026-10-29T01:22:44 period=2026287 n_period=64` |
| ④ `oc_learning_artifacts.json:generated_at` 在本轮窗口 | ✅ `2026-10-29T01:22:44` |

一行摘要：**exit=0 / A=5 B=27 M=2 / 校准 INSUFFICIENT_PERIODS / SPRT NO_INFORMATION(LLR −36.768) / 收敛 STABLE / sum_p2=0.104098 / landable_any=?**
⚠️ **`writeback.landable_any` 字段连续第 3 轮不存在**（顶层仅 schema/generated_at/period/n_artifacts/n_valid/inventory_summary/artifacts/inventory/quality_snapshot/convergence/sources_missing）⇒ 该判据**需重定稿**，缺失不算失败但须记录。

### 3.8 待决策开闸判据

| 项 | 状态 |
|---|---|
| ② O-99 | **不做**：累计有效裁决仍 **1/30** |
| ③ 写回通道 | 保持关闭（`OC_APPLY_ENABLED=False`） |
| ④ itransformer / ⑤ λ 收缩 / ⑥ 特征工程缓存 | 均**不做**（n<100 / 4.06GB vs 7907MB） |
| N-3 p_voted `_recheck_pvoted_single_hypothesis.py` | **exit 0 未达门**：n=**70**（上轮 69）、p_fwer=**0.11719**（上轮 0.0722，**变差属正常波动**）、MDE80=0.0172、需 **281 期** ⇒ 保留观察 |
| `edge_promote` `_recheck_edge_promote_gate.py` | **exit 0 / INSUFFICIENT_DATA**；有效裁决 **1/30**，累计剔除 invalid **6** 条 |

---

## 4. 错误扫描（两种口径不可混）

| 口径 | ERROR | WARNING | CRITICAL | Traceback | INNER-FAILED / DEGRADED |
|---|---|---|---|---|---|
| ① 主链文件内（banner 切本轮） | **0** | 21 | 0 | 0 | 0 / 0 |
| ② 探针窗 10-28 22:20 – 10-29 07:05 | **0** | 28 | 0 | 0 | 0 / 0 |

口径① < ② 为 O-86 已知（主链漏接 3 组 logger）。WARNING 样本（各 3 条内）：
- `agent_framework 未安装(可选依赖)` → 回退 `src.agents.orchestrator`
- `C++ 核心未编译，已回退到 Python 实现（性能降级）`
- `[O-15][TOPK-MARGIN] thin margin`（5 条）/ `[O-23][COPULA-RAMP]`（**5 位置全贴顶，第 15 轮**）

**无独立故障**；`restart cap` 族本月 0 条。

---

## 5. 自愈层

| 项 | 实测 | 判定 |
|---|---|---|
| `pl5_guard.py` | pid **5256**，启动 2026-10-28 15:49:10，字节码**新鲜** | ✅（上轮「guard 陈旧」已自然消除） |
| `pl5_keepalive.py` | pid **4848**，启动 2026-10-08，各 1 实例、唯一 | ✅ |
| pipeline 进程 | 无（主链已终态） | ✅ |
| 当日 restart_cap | **1/6**（`2026-10-28 23:11:20 restart #1`），其后无 cap 行 | ✅ **无黑屏** |
| `_recheck_selfheal_freshness.py` | **exit 2**；陈旧方为 **keepalive**（检测器假阳性，脚本自释），**guard 新鲜** ⇒ ⛔ 不得据此重启 guard | ⚪ |
| 计划任务 | **7 项**（6 启用 + `PL5_DailyCycle` Disabled），LastTaskResult 全 0 | ✅ |
| 审计 defer | ≈**25.6 min**（22:45:45 → 23:11:20）；日志带 `blocked/reason/valid_until/lock_pid/lock_age/defer_held` 全字段 | ✅ |

---

## 6. 审计门

| 项 | 实测 | 判定 |
|---|---|---|
| `logs/pre_cycle_audit_exit.json` | `status=finished / exit_code=0 / mode=real` | ✅ **GATE_PASS** |
| `results/pre_cycle_audit_20261028.md` | **GATE_PASS 24.6min / DEBT 2 / WARN 1 / FAIL 0 / PASS 41**（`总耗时 24.6 分钟（预算 90 分钟）`） | ✅ |
| `_pass1` 轮转 | 本轮**无**（首轮即 PASS） | ✅ |
| `logs/pre_cycle_audit_blockers.jsonl` | 仍仅 1 条（10-27），本轮无阻断 | ✅ |
| P3 `reports/daily/daily_check_2026-10-28.md` | mtime 10-28 23:10 **早于主链启动 23:11:21**（启动前快照）；过程监控 **pass**；PSI 五位置 wan .0147 / qian .0146 / bai .0112 / shi .0263 / ge .0138 全 ok；「数据面体检:」行在；Git 节在 | ✅ |
| 健康评分 | 存量 **40/100**（新正常基线） | ✅ |
| **增量评分** | **84/100（较 10-27：P0 +0 / P1 +3 / P2 +6 / P3 +2）🔴 退步** | ⚠️ 归因见下 |
| 锁/环境 | `pre_cycle_audit_run.lock` 0B 残留（正常）；`exit.json` 未被覆盖 | ✅ |
| O-97 三缺口验真 | 本轮 **FAIL=0、无失败条目** ⇒ 第 7 轮「待下次真失败验真」 | ⚪ |

**增量评分退步归因**：10-27 94 → 本轮 84。P1/P2/P3 增量全部来自**未提交工作树**新增的 ruff/bandit 债（7 个生产 .py + `gate_api.py` / `state_contract.py` 等新文件），**不代表生产缺陷**；与 §0 漂移同源。

---

## 7. 成本口径

`cycle_cost_audit.py --log logs/daily_cycle_run_PROD_20261028.log`

| 口径 | 实测 |
|---|---|
| wall | **7884s（2.19h）** |
| **真·特征工程**（`real_feature_engineering`） | 调用 **51** 次（全量 49 / 命中 2）= **1469.2s = 18.6% wall**，p50 29.3s |
| 对照（10-28） | 1460.0s / 18.5% ⇒ **缓存稳态保持** |
| ⛔ 不可引用 | `FEATURE_ENGINEERING 7 次 5833.0s = 74.0%` 是「训练 6 模型×5 位置」整段（脚本已自带标签纠错） |

**周期耗时判基线**：7874.4s 落在 **7500–9000s 新带内**（旧基线 21974.5s/sd 549.8 已失效）。缓存未被禁，重训窗口/命中数维持。

---

## 8. 本轮修复（客户 2026-09-25 全权授权）

前置闸门已满足：① workflow 全终态 ② 无 pipeline 进程 ③ 06:20 天然缓冲。
两个提交均**未 push**；回退点：
`backups/20261029_070135_{evidence_guard,auto_scheduler_v8}.py`、`backups/20261029_072025_test_strict_scoring.py`。

### 8.1 O-114 — 学习契约证据周期判据恒假（真缺陷，连续 4 轮复现）

**根因**：`src/core/evidence_guard.py` 的 `check()` 在调用方未逐源传 `expected_period` 时**回退到构造器默认值**。而 `auto_scheduler_v8.py:4858` 用 `EvidenceGuard(expected_period=latest_period)` 构造，只对 `signal_gate_state` / `horizon_drift_state` 逐源显式传值 ⇒ 其余 6 源被全局值兜底。
其中 5 源（`evaluation_feedback` / `self_evolution_log` 是 list / `oc_decisions` / `adaptive_lr_state` / `strategy_combo_weights`）**结构上无 period 字段** ⇒ 恒判 `period_missing`。

**只读影子取证（生产文件实跑，不写盘）**

| source | period | age_h | 修复前 | 修复后 |
|---|---|---|---|---|
| signal_gate_state | 2026287 | 5.7 | ok | ok |
| horizon_drift_state | 2026287 | 5.7 | ok | ok |
| structural_break_state | 2026287 | 7.9 | ok | ok |
| evaluation_feedback | — | 7.4 | **period_missing** | ok |
| self_evolution_log | — | 6.8 | **period_missing** | ok |
| oc_decisions | — | 5.7 | **period_missing** | ok |
| adaptive_lr_state | — | 6.0 | **period_missing** | ok |
| strategy_combo_weights | — | 6.8 | **period_missing** | ok |

⇒ `context_fresh`：False → **True**；等效后果：action 不再被强制降级 `collect_more_data`，且**审计 H4「不再只写不读」的回退读取（`strategy_report` / `lr_recommendation`）第一次真正拿得到数据**。
判据本身携带零信息（恒假谓词）⇒ 修掉它不是「放宽门控」。

**改动**
| 文件 | 行 | 说明 |
|---|---|---|
| `src/core/evidence_guard.py` | 30–39 | 新增 `_UNSET` 哨兵 + 语义注释 |
| `src/core/evidence_guard.py` | 111–118（`_resolve_expected`）、120（`check` 签名） | 三态解析：未传→构造器默认；显式 `None`→不做周期校验；有值→`str()` |
| `src/core/evidence_guard.py` | 129 / 143 / 148–152 | 三处 `expected_period=` 统一走 `_resolve_expected()` |
| `src/core/evidence_guard.py` | 197–209 | `check_many` 改 `s.get("expected_period", _UNSET)` + docstring |
| `src/app/auto_scheduler_v8.py` | 4878–4906 | 5 源显式 `"expected_period": None` + 注释 |

**零爆炸半径证明（AST/调用图）**：`EvidenceGuard(expected_period=...)` 全仓仅 `auto_scheduler_v8.py:4858` 一处构造；`check_state()` 唯一调用点 `enhanced_predictor.py:2419` 不传 `expected_period`（原/新语义同为 `None`）⇒ 行为不变。

### 8.2 O-115（新增 P1）— 冻结锚点喂活生产数据，全量 pytest 恒红

**现象**：全量 `pytest tests/unit` = **2256 passed / 24 failed**，失败全部集中在 `tests/unit/test_strict_scoring.py`（`assert 63 == 62`、`assert 315 == 310`、`assert 87 == 86`、log-score/Brier 锚点漂移）。

**归属 A/B**：单独复跑该文件 → **同样 24 failed**；该文件只 import `src.core.evaluation.strict_scoring`，与 8.1 改动无交集 ⇒ **先于本轮存在、由数据增长触发**。

**根因**：锚点注释明写「**62 期去重口径（团队基线，禁止修改以迁就实现）**」（86 条原始记录 / 62 期 / 310 观测），但夹具直接喂活的 `models/prediction_history.json`——它每周期追加 1 期，本轮已 **63 期 / 87 条 / 315 观测** ⇒ 锚点整体偏一期并**永久红下去**。
⚠️ 影响面：`scripts/daily_check.py:619` 的「Pytest 测试」跑的是 `pytest tests/`（全量），`failed>0 ⇒ status=fail ⇒ P0 findings`，会污染 22:45 审计门。

**修法**：**锚点一字未改**，改为把**输入窗口钉死**在锚定口径——新增 module 级 `autouse` fixture `_frozen_anchor_window`，把生产 history 裁到「前 62 个不同期号」、draws 裁到「≤ 窗口末期号」后写入 `tmp_path` 副本，并指向该副本。
**取证据明**：裁剪后 `n_records_raw=86 / n_periods=62 / n_observations=310 / mean_log_score=2.318924 / mean_brier=0.903034 / rank_histogram=[31,34,35,24,42,25,21,24,40,34] / chi2=15.161 / p=0.0865998 / period_delta(t=1.4825, p=0.1434) / post_draw(n=22, clusters=18)` —— **与全部冻结锚点逐项吻合**。

### 8.3 验证三件套

| 闸门 | 结果 |
|---|---|
| `py_compile` | OK |
| `ruff check` 与备份基线**逐码**对比 | 无新增（存量 5 项 DEBT 不变） |
| `pre_deploy_smoke.py` | **exit 0** |
| 定向测试（O-114 回归锁 5 + `test_integration_guards` 8 + `test_o110` 3） | **16 passed**，O-8 生产零写入哨兵 **硬失败 0** |
| `test_strict_scoring.py` | 84 passed+24 failed → **108 passed** |
| **全量 `pytest tests/unit --basetemp`** | **2280 passed / 3 skipped / EXIT=0** |
| 漂移复跑 | exit 2（剩余 7 个生产 .py 属并行会话，红线不自动 commit） |

提交：`1882a52`（A 类入库）、**`69c22f9`（O-114 + O-115，4 文件 +196/−10）**，均未 push。

---

## 9. 观察项 / 下轮必查

### 活跃观察项清单（10 条）

| ID | 状态 | 要点 |
|---|---|---|
| **O-115** | ✅ 本轮已修 | 冻结锚点喂活数据 ⇒ 全量恒红；已钉输入窗口 |
| **O-114** | ✅ 本轮已修 | 证据周期判据恒假；连续 4 轮后根治 |
| N-4 | 🟡 待重定稿 | 周期耗时基线：本轮 7874.4s，**连续 2 轮落在 7500–9000s 带内**；再等 3 轮稳态后定 mean/sd |
| 增量评分退步 | 🟡 观察 | 94 → **84/100**（P1+3/P2+6/P3+2），归因未提交工作树，非生产缺陷 |
| O-106① | 🟡 待定稿 | guard `_launch` 无 `-u`/`PYTHONUNBUFFERED` |
| O-103 | 🟡 待立项 | 邮件「覆盖 112%」根因 `auto_scheduler_v8.py:8073-8074`；**连续 6 轮未复现** |
| O-101 | 🟡 立项 | 影子臂≡基线 ⇒ invalid 不计 R1（1/30，累计剔除 6） |
| O-97 | 🟢 无触发点 7 轮 | 三缺口 + 兜底 + 时间戳副本；真失败恒 BLOCK |
| O-23 | 🟠 第 15 轮 | COPULA-RAMP 五位置全贴顶 + TOPK-MARGIN 同步薄 |
| O-35 | 🟡 判据级 | 最薄 **shi 4.900e-04**（与上轮持平）；0.77 固定阈值非统计检验 |
| **任务22 `landable_any`** | 🟡 需重定稿 | **连续第 3 轮字段不存在**；四项主判据全过，缺失不算失败 |
| mix 连续同值 | 🟡 观察·非缺陷 | 连续 2 轮 fused .35/voted .65，「按期交替」规律不再成立 |
| O-46 | 🟢 误报·口径已订正 | 手动跑：n=**320**/64 期、平均名次 **5.463**、Top-8 **0.7656**、轨迹 z=**+1.34**、MC p=**0.08140** ⇒ 未达准入门（上轮 z=+1.30 p=0.08834） |

### 下轮必查（12 条）

1. **O-114 不回退**：日志是否仍出现「必需证据不新鲜/周期不匹配」；学习契约 `context_fresh` 与 action 是否不再恒降级
2. **O-115 不回退**：22:45 审计「Pytest 测试」全量项是否 failed=0（`pytest tests/` 全量是否仍绿）
3. **O-110 不回退**：regret `updated_at` <48h 且「应用 regret 权重」仍出现
4. **O-113 不回退**：`raw_model_scores.jsonl` 新期 5/5 带 `p_*`
5. `finalize_cycle: completed 26/26` +「强制标记完成」是否仍 10
6. `restart_cap` 当日用量（本轮 1/6）
7. drift 是否仍 exit 2 / 7 个生产 .py 是否已提交
8. ΣP 是否仍 0.81–0.87 + `mix_weights` 本期归属（是否仍 .35/.65）
9. **缓存稳态**：wall 是否在 7500–9000s（回 ≈22000s ⇒ 缓存被禁）
10. 哨兵 LLR 是否继续下行（−36.768）+ `watching_positions` 是否仍空
11. 任务22 四项 + `landable_any` 是否仍缺；真·特征工程是否仍 ≈18–26%
12. `daily_check_<date>.md` 是否仍有「数据面体检:」行；增量评分是否回到 ≥94
