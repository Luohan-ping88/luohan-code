# PL5 日循环复检报告 — 2026-10-28（数据末尾 2026286 / 预测目标 2026287）

**结论：🟠 有条件通过** —— 主链 26/26 全绿、交付 9/9 齐全、0 崩溃、0 独立新故障；
但 **① 周耗时腰斩 64%（已对账到 U5/U6 缓存，非回归）② 工作树漂移 exit 2（6 个生产 .py 已被本轮加载）③ guard 旧字节码（新鲜度 exit 2，红线不重启）** 三项须登记。

复检时间：2026-10-28 06:21–06:40（本机本地时间）｜仓库 `F:/PL5`｜分支实测 `fix/dtz-stage1-nonhotpath`｜remote 恒空｜未 push。

---

## 0 前置自检

| 项 | 实测 | 判 |
|---|---|---|
| `git rev-parse --abbrev-ref HEAD` | `fix/dtz-stage1-nonhotpath` | ✅ |
| `git remote -v` | 空 | ✅ |
| `git log -3`（改前） | 7aff024 / e1a0925 / 01b1950 | ✅ |
| `_recheck_worktree_drift.py --launch "2026-10-27 23:35"` | **exit 2**：已跟踪改动 35（.py 8 / 生产 .py 9）、未跟踪 28、diff +25616/−4719 | ⚠️ 漂移 |
| 启动前已改动生产 .py | **6 个（已被本轮加载）**：`cycle_sentinel.py` 14:56 / `alert_center.py` 14:56 / `health_aggregator.py` 15:42 / `model_degeneracy.py` 15:44 / `fusion/__init__.py` / `strategy_evaluator.py` 23:10 | ⚠️ 按工作树代码判 |
| 启动后追加 | `fusion/ledger.py` 05:45 / `fusion/weight_arbiter.py` 05:45 / `enhanced_predictor.py` **06:26**（并行会话仍在编辑） | 影响下一周期 |
| 单日志多轮 | 仅 **1** 个 banner（`[23:35:58] PL5 V10.3 自动调度器`）；`workflow_state.start_time=23:35:59.838` ⇒ Δ≈2s（阈值 120s） | ✅ O-96 通过 |

> ⛔ 漂移处置：自动 commit 工作树属红线，本轮**不改不提交**。本轮已用机械证据验其健康度：定向 46 例全绿、P3 全量 2369 passed / 0 failed（23:35）、本轮缓存命中与产出均符合预期。

---

## 1 主链终态

| 项 | 实测 | 判 |
|---|---|---|
| `workflow_state.json:tasks` | len=**26**（现测）、completed **26**、pending_or_failed `[]`、`workflow_status=completed` | ✅ |
| 起止 | 2026-10-27 **23:35:59.838** → 2026-10-28 **01:47:18.610**，wall **7878.9s** | ✅ |
| 四段式 | 主链 26 / 复用回调链 0 / 未执行(槽位超时) 0 / 失败 0 / 依赖阻断 0 | ✅ 26-26-0-0 |
| `✓ 名: SUCCESS` 块 | **26** 条，无 Z/W 标记 | ✅ |
| 取证条数 | `任务已启动` **16** / `任务已完成` **26**；`强制标记完成` **10**（尾/侧任务兜底，与 10-27 同为 10） | ✅ 非缺陷 |
| `[INNER-FAILED]` / `[INNER-DEGRADED]` | **0 / 0** | ✅ |
| `cycle_invariants` / `system_health` | `system_health.overall=degraded`，`degraded_reasons=["pending_tasks=['observability_center_sweep']"]`，snapshot 01:47:18.14 vs finalize 01:47:18.61（差 0.47s） | ⚠️ 已知 T03 时序假红 |
| `restart_cap` | 10-27 **1/6**（`restart #1` 23:35:58）；10-28 **0/6** | ✅ 未打满 |
| 黑屏时长 | **0**（无静默退出；22:45→23:35 为审计门 defer，非黑屏） | ✅ |

---

## 2 产出齐全性

| 项 | 实测 | 判 |
|---|---|---|
| `prediction_archive.json["2026287"]` | 在，5 位置齐；`predicted_at=2026-10-28T01:46:54`、`source=precomputed_reuse`、`actual=None`（未开奖，无泄漏） | ✅ |
| `top_k ≡ argsort(-fused_probs)[:8]` | **5/5 True** | ✅ |
| ΣP（8 个 `probabilities` 之和） | wan .8159 / qian .8410 / bai .8540 / shi .8522 / ge .8301（区间 **0.8159–0.8540**，下沿 +0.0059） | ✅ |
| 归档一致性 | `probabilities[i] vs round(float(fused_probs[top_k[i]]),4)` → `maxdiff = 0`（5 位置） | ✅ |
| `fused_probs` 10 位归一 | 0.99999–1.00001 | ✅ |
| 邮件 HTML | `data/archive/reports/email_2026287.html`（35 221 B，01:46）；section **5/5**、div **157/157** | ✅ |
| 邮件双证据 | 日志 `邮件发送成功` **2 行（=1 次）** + `logs/email_send_lock.json` `{period:2026287, status:sent}` | ✅ |
| 覆盖保证说明 | 「单位置 80%（=8/10）、五位 32.77%（=0.8⁵）…与模型/算法无关；任何 8 码方案期望覆盖完全相同」 | ✅ |
| 契约列数 | `enhanced_predictor_v10.pkl` 顶层 `feature_cols` = **171** | ✅ |
| N-1 校准层 | `_recheck_model_layer_state.py` **exit 0 / OK**：`fusion_trace` 20/20 带 calib；`p_itransformer` 均值 max **0.2906**（>0.20） | ✅ |
| 2.1 ΣP 越界自查 | `fusion_trace.jsonl` 本期 **+5 行**；`mix_weights = {fused 0.35, voted 0.65, consistency 0.0}` | ✅ 与 ΣP 同向（0.82–0.85 档） |

---

## 3 数据新鲜度 / 哨兵 / 学习产物 / 待决策 / 数据面

| 项 | 实测 | 判 |
|---|---|---|
| 配对串 | 截止期号 2026286 → 预测目标期 2026287，差 **1** | ✅ |
| `check_prediction_archive_continuity.py` | **exit 1**（常态）：断号恒 5 期 `[2026190, 2026202, 2026203, 2026224, 2026233]` 未增加；落后=无 | ✅ |
| 信息哨兵 | **exit 0**：n=**63** / σ̂=**0.008686** / LLR(μ1=.110)=**−37.956**（继续下行）/ NO_INFORMATION / BF01≈**18.8** / `watching_positions=[]` / `sigma_drift_suspected=false` | ✅ |
| A 类入库 | `commit_learning_artifacts.py --apply` → **`dd56eb6`**（4 文件，未 push）：best_feature_config / best_hyperparams / data_version(7760→7761, 2026285→2026286) / strategy_combo_weights | ✅ |
| 任务22 | **exit 0**；日志 `【任务22】学习产物观测` + `[LAO] A=5(有效 5) B=27 M=2 period=2026286`（中文无乱码）；`oc_learning_artifacts_history.jsonl` **+1 行（共 11）**；`generated_at=01:47:14` 在本轮窗口 | ✅ |
| 任务22 一行摘要 | `exit=0 / A=5 B=27 M=2 / calibration=INSUFFICIENT_PERIODS / sprt=NO_INFORMATION / w_L1(收敛判据)=STABLE / sum_p2=0.1041 / brier=0.090319 / landable_any=字段不存在` | ⚠️ 判据待重定稿（第 2 轮） |
| edge_promote | **exit 0**：INSUFFICIENT_DATA，有效裁决 **1/30**，剔除 **6** 条 invalid（上轮 5） | ✅ 禁凑 R1 |
| N-3 p_voted | **exit 0**（未达门）：n=**69**、p_fwer=**0.0722**、MDE80 0.0171、需 ≈**211** 期 | ✅ 保留观察 |
| 数据面体检 | **exit 0**：severity=**ok** / rows **7761**（+1）/ gaps 0 / dup 0 / 数字越界 0 / 缺失率 0.0000% / stale_days 1 / outlier 193 | ✅ |

---

## 4 错误扫描（两口径不可混）

| 口径 | ERROR | WARNING | CRITICAL | Traceback |
|---|---|---|---|---|
| ① 主链文件内（banner 切分） | **1** | **17** | 0 | 0 |
| ② 完整探针窗 22:20–07:05（`_recheck_systemlog_scan.py`） | **1** | **32** | 0 | 0 |

- ERROR（唯一）：`[M2影子] 卡 DC-20261028-K1-3005d296 裁决无效(degenerate_shadow max|Δw|=0)` ⇒ O-101 已知、标记 invalid 不计入 R1，**非故障**。
- WARNING 归类：O-23 COPULA-RAMP **5**、O-15 TOPK-MARGIN **5**、学习契约 **2**、知识图谱 1、regret 截断 1、实验注册 1、M2影子 1、PyTorch 回退 1（`No module named 'torch'`，设计内 NumPy 回退）。
- ①<② 符合 O-86（主链漏接 3 组 logger）；`restart cap` 族 **0** 条。

---

## 5 自愈层

| 项 | 实测 | 判 |
|---|---|---|
| guard / keepalive | pid **20096**（10-27 09:39）/ pid **4848**（10-08 14:18），各 **1 个**，argv basename 精确匹配 | ✅ 唯一 |
| `_recheck_selfheal_freshness.py` | **exit 2**：guard 早于 `alert_center.py`；keepalive 早于 `logger.py` | ⚠️ keepalive 属检测器假阳性，**guard 为真陈旧** |
| restart_cap 用量 | 10-27 **1/6**；10-28 **0/6** | ✅ |
| 审计 defer 窗口 | 22:45:45 → 23:35:58 拉起 ≈ **50 min**（首轮 BLOCK + 次轮 PASS 两轮） | ✅ 记录 |
| defer 日志字段 | `blocked / reason / valid_until / lock_pid / lock_age / defer_held` 全在（23:11 起 `blocked=True reason=GATE_BLOCK valid_until=2026-10-28T22:01:00`） | ✅ |
| cycle_sentinel | 0 常驻进程 = 设计；日志 06:24「today's cycle already succeeded -> nothing to do」 | ✅ |
| 计划任务 | **7 项 = 6 Ready + PL5_DailyCycle Disabled**（DataQualityGate 0 / ObservabilityCenter 0 / PreCycleAuditGate **2** / PreLaunch_FreeMemory 0 / WB_* 0） | ✅ 数量对；Result=2 见 §6 |

---

## 6 审计门

| 项 | 实测 | 判 |
|---|---|---|
| `pre_cycle_audit_exit.json` | `status=finished`、`exit_code=0`、`mode=real`、`updated_at=23:35:25` | ✅ GATE_PASS |
| 报告 | `results/pre_cycle_audit_20261027.md`：**GATE_PASS 22.4 min / PASS 41 / FAIL 0 / DEBT 2 / WARN 1** | ✅ |
| **O-108 生产验真（首次）** | 同日两轮：`_pass1` 23:09 **GATE_BLOCK**（`P3/bandit_high Bandit HIGH=1`）→ 23:35 **GATE_PASS**；`pre_cycle_audit_blockers.jsonl` **1 条**；`schtask Result=2` 与 `exit.json=0` 并存 | ✅ **闭环成立** |
| 阻断原因去向 | 23:09 命中 Bandit HIGH=1；23:10:31 `strategy_evaluator.py` 被改（并行会话）后次轮 HIGH 消失 | ⚠️ 记录（非本轮改动） |
| ALERT_PARAM_NOT_PERSISTED | 台账最新仍为 2026-09-14，本轮无新增 | ✅ |
| P3 报告 | `reports/daily/daily_check_2026-10-27.md`（mtime **23:35:18 < 主链启动**＝启动前快照）：过程监控 pass + PSI 五位置（0.0109–0.0267）、「数据面体检: severity=ok rows=7760…」行在、Git 节在；评分 **40/100**、增量 **94/100**（上轮 100/100，P1+1 / P2+3） | ✅ / ⚠️ 增量退步 |
| O-97 | Pytest 0 失败 ⇒ 无失败条目，**待下次真失败验真（第 6 轮）** | — |

---

## 7 成本与耗时（⚠ 本轮最大变化）

### 7.1 缓存对账（U5 前缀缓存 + U6 重训缓存，工作树未提交）

| 项 | 上轮 10-27 | 本轮 10-28 | Δ |
|---|---|---|---|
| 真·特征工程（`V10.0 特征工程完成` 打点） | 208 次（197 全量 / 11 命中）= **5736.1s** | 51 次（49 全量 / 2 命中）= **1460.0s**（18.5% wall，p50 29.4s） | **−4276.1s** |
| 真实重训（`[重训缓存] 已存快照`） | 17 次 = **13935s** | **5 次 = 4145s**（824/821/832/831/837） | **−9790s** |
| 重训缓存命中 | 0 | **14 次**（5 个唯一窗口：N=7726/2026251、7731/2026256、7736/2026261、7741/2026266、7746/2026271） | — |
| 合计 | 19671.1s | 5605.0s | **−14066.1s** |
| 实测 wall | 基线 21974.5s | **7878.9s** | **−14095.6s** |
| 残差 | — | **+29.5s（0.2%）** | ✅ 对账通过 |

> 结论：**wall 腰斩不是"少干活"，是缓存按设计生效**。预测收益（U5 4692s + U6 9840s = 14532s）与实测 14096s 差 **3.0%**，逐位吻合。
> z 值：`(7878.9 − 21974.5)/549.8 = **−25.64**`（旧基线已失效 ⇒ 见观察项 N-4）。
> 交付口径（至 send_report 01:46:54）= **7855s**，z=−25.68。

### 7.2 其它成本口径

- `cycle_cost_audit.py --log` 的 `FEATURE_ENGINEERING` OP = 7 次 / 5794.6s（**训练整段误贴标签**，非特征工程）；真特征工程见 7.1。
- 2599 次 `PREDICTION`（146.1s）、`EMAIL_SEND` 1 次 31.4s、`MODEL_LOAD` 20 次 4.6s。
- 训练任务窗口：00:07:40 → 00:39:30（1910s）；evaluation 23:37:54 → 00:06:40（1726s）。

---

## 8 观察项变化

| 编号 | 状态 | 本轮证据 |
|---|---|---|
| **O-110** regret 权重 48h 饿死 | ✅ **已闭环** | `logs/regret_weights.json` `updated_at=2026-10-27T23:37:54`（age ≈7h）；`[dynamic_weights] 应用 regret 权重` **2466 次**，权重 = stacking .2482 / hmm .1504 / copula .1505 / bsts .1003 / mamba .1505 / itransformer .2000（≠ DEFAULT）；`freshness` WARNING **0 条**（上轮 4634） |
| **O-113** 逐模型向量静默丢失 | ✅ **已闭环（生产验真）** | `data/archive/raw_model_scores.jsonl`：2026284–2026286 **3 期 p_* 全空**（各 5 行），2026287 **5/5 恢复** `p_stacking` + `calib` |
| **O-108** 审计证据覆盖 | ✅ **已闭环（生产验真）** | 见 §6：`_pass1` 副本 + `blockers.jsonl` 首条 + 两次 exit 并存 |
| **O-114（新）** 学习契约恒降级 | 🟡 待定稿 | 连续 3 轮（10-25/26/27）`必需证据不新鲜/周期不匹配: ['evaluation_feedback','self_evolution_log'] → action 降级 collect_more_data`。根因：`evidence_guard.py:158` 全局 `expected_period=latest_period`，而 `evaluation_feedback.json` 无 `period` 字段、`self_evolution_log.json` 是 **list**（`_extract` 返回 None）⇒ 恒 `period_missing`。候选 patch：两源显式传 `expected_period=None`（跳过周期校验、只留 26h 时效）。⛔ 判据级，禁在复检轮改 |
| **N-4（新·判据级）** 周耗时基线失效 | 🟡 待重定稿 | 21974.5s/sd 549.8 为「无缓存」基线；本轮 7878.9s（z=−25.6）。须等 ≥5 轮缓存稳态后重定基线，**不得**以旧基线判回归 |
| O-106① guard `_launch` 无 `-u` | 🟡 待定稿 | `pl5_guard.py:196-205` 仍只有 `stdout=f`；未加 `PYTHONUNBUFFERED` |
| O-106② OC 状态文件 | 🟢 小项遗留 | `models/observability_center_state.json` built_at **01:47:18**、`sources_missing=0`，但 `period=None` 仍在 |
| O-103 邮件「112%」 | 🟢 连续 5 轮未复现 | 本轮覆盖说明仅 80% / 32.77% |
| O-23 COPULA-RAMP | 🟠 第 14 轮 | 五位置全贴顶 + 单调斜坡 5/5（wan/qian asc，bai/shi/ge desc） |
| O-35 TOPK-MARGIN | 🟡 判据级 | 最薄 **ge 4.444e-04**（wan 6.830e-04 / qian 8.364e-04 / bai 5.748e-04 / shi 9.287e-04）⇒ 较上轮最薄 1.157e-04 **改善 ≈2.6×** |
| O-46 名次探针 | 🟢 手动跑 | n=**315/63 期**（2026222–2026286）、平均名次 **5.473**、Top-8 **0.7651**、轨迹 z=+1.30 / MC p=**0.08834** ⇒ 未达准入门（正确稳态） |
| O-101 影子臂≡基线 | 🟡 待立项 | 有效裁决 **1/30**，累计剔除 **6** 条 invalid |
| O-82/O-95 健康评分 | 🟡 立项 | 40/100（新基线）；增量 **94/100**（退步 6 分，P1+1/P2+3） |
| N2 经验回放非幂等 | 🟢 本轮未复现 | `health/determinism_check.json`：`max_abs_dp=**0.0**`、5/5 位置 match |
| mix 按期交替 | 🟡 观察 | 本期 fused **.35** / voted **.65**（上轮 .65/.25），与 ΣP 同向 |

---

## 9 本轮自动修复与升级

**无代码改动。** 逐项判定：

| 候选 | 结论 | 理由 |
|---|---|---|
| 漂移 8 个 .py | 不提交 | ⛔ 自动 commit 工作树属红线；且并行会话 06:26 仍在编辑，提交会互相覆盖 |
| guard 旧字节码 | 不重启 | ⛔ 红线（重启 guard 须人工授权），窗口亦不满足 |
| 学习契约恒降级（O-114） | 只登记 | 判据/门限类，§8 禁在复检轮定稿 |
| 周耗时基线（N-4） | 只登记 | 判据级，需 ≥5 轮稳态样本 |
| 增量评分 94/100 | 只登记 | 扣分项来自未提交工作树（ruff/BUG 模式），非生产缺陷 |

收尾环境核查：`logs/pre_cycle_audit.lock` 不存在 ✅；一次性任务未新增 ✅；`pre_cycle_audit_exit.json` 未被覆盖（仍 23:35:25）✅；复检未在 `logs/` 写临时文件（探针仅刷新各自设计内 JSON）✅。

---

## 10 下轮必查（12 条）

1. `regret_weights.json` 是否仍 <48h + `应用 regret 权重` 是否仍出现（O-110 不得回退）
2. `raw_model_scores.jsonl` 新期是否仍 5/5 带 `p_*`（O-113 不得回退）
3. `finalize_cycle: completed 26/26`、「强制标记完成」是否仍 10
4. `restart_cap` 当日用量（本轮 1/6）
5. drift 是否仍 exit 2 / 是否已有 .py 被提交
6. ΣP 是否仍在 0.81–0.87 + `mix_weights` 本期归属
7. 缓存稳态：wall 是否在 7500–9000s 带内（若回到 ≈22000s ⇒ 缓存被禁用，查 `PL5_RETRAIN_CACHE`）
8. 哨兵 LLR 是否继续下行（−37.956）+ `watching_positions` 是否仍空
9. 任务22 四项 + `landable_any` 字段是否存在（判据待重定稿）
10. 真·特征工程占比是否仍 ≈18–26%
11. `daily_check_<date>.md` 是否仍有「数据面体检:」行 + PSI 五位置
12. O-35 最薄位（本轮 ge 4.444e-4）+ O-46 手动跑一次 + O-114 是否仍降级

---

*报告落盘：`deliverables/engineering-assurance/recheck-pl5-daily-cycle-2026-10-28.md`；副本 `logs/recheck_2026287_20261028.md`。所有 file:line 均经第二命令实测。*
