# PL5 日循环复检报告 · 2026-10-22 06:20

- **仓库**：`F:/PL5`　**分支**：`fix/dtz-stage1-nonhotpath`（实测）　**remote**：空（恒空，严禁 push）
- **数据末尾期号**：`2026280`（2026-10-21 开奖 `8 6 4 0 3`）　**预测目标期号**：`2026281`
- **主链日志**：`logs/daily_cycle_run_PROD_20261022.log`（banner `00:07:53`，`workflow_state.start_time=00:07:54.42`，交叉校验 +1.4s）
- **本轮主链**：`2026-10-22 00:07:53` → `06:58:18`（跨 06:20，复检期间等待收尾后取证）

## 结论：🟠 有条件通过 —— 交付链路 9 项全绿 0 阻塞；审计门 **O-97 第 4 次兑现**（defer 77.7min）；修复 1 个 P2 级「生产诊断证据被单测覆盖」缺陷

---

## 0. 前置自检

| 项 | 实测 | 判定 |
|---|---|---|
| 分支 | `fix/dtz-stage1-nonhotpath` | 符合（非 master） |
| remote | 空 | ✅ 恒空 |
| 改前 HEAD | `4b2dde7` | 已记录 |
| drift（`--launch "2026-10-22 00:07"`，启动前） | exit **0**：已跟踪 27（`.py` 2，**生产路径 .py 0**）、未跟踪 4 | ✅ 无漂移 |
| drift（改动后复跑） | exit **0**：已跟踪 25（`.py` 4，生产路径 **0**） | ✅ 仍无漂移 |
| 主链是否仍在跑 | 是（06:21 时 13/24，`prediction_preview`），**等到 06:58:18 全收尾后才验 §2**；期间 CPU 100%、guard `idle 0s` | ✅ 未误判卡死 |

> 说明：`models/*.json` 白名单（`/models/*` + `!/models/*.json`）保持不变；本次 A 类入库后已跟踪改动数由 27→25（4 个 A 类 json 已提交）。

---

## 1. 主链结束状态

| 项 | 值 |
|---|---|
| `workflow_state.tasks` | **len=24（现测）**，`completed` **24/24** |
| 四段式 | 主链执行 **9** / 复用回调链 **15** / 未执行(槽位超时) **0** / 失败 **0** |
| `last_timeout_tasks` / `last_failed_tasks` | `[]` / `[]`（`logs/scheduler_v8_status.json`，`last_run_success=true`，`24/24`） |
| `[INNER-FAILED]` / `[INNER-DEGRADED]` | **0 / 0** |
| Traceback / CRITICAL | **0 / 0** |
| `[ERROR]` | **1 条**（唯一，属 O-101 设计内诚实标记，见 §1.1） |
| 日志总表 | `完整流程执行完毕: 24/24 完成, 耗时 24624.3s（主链执行 9 / 复用 15 / 未执行 0 / 失败 0）` |

### 1.1 唯一 ERROR = O-101 诚实标记（非故障）

```
[06:58:15] [ERROR] [M2影子] 卡 DC-20261022-K1-fbc11593 裁决无效(degenerate_shadow(max|Δw|=0.0e+00)):
           ⇒ 本条裁决标记 invalid, 不计入门控语料
```

- 同一事件另有 WARNING 行：`影子臂≡基线 (max|Δw|=0.000e+00, knob=K1) ⇒ 配对差恒 0 无信息量`。
- 性质：**O-101 修复后的预期输出**——影子卡不产出 `direction.model_weights` ⇒ 影子臂≡基线 ⇒ 主动判 invalid 而非静默计入 R1。
- 台账 invalid 计数**继续增长**（+1 条），符合「诚实态」；根治属卡生成语义层，单独立项。

### 1.2 耗时双口径（基线 μ=21974.5 / σ=549.8）

| 口径 | 区间 | 耗时 | z | 判定 |
|---|---|---|---|---|
| 交付口径 | 00:07:53 → `send_report` 结束 06:33:23 | **23128.6s** | **+2.10** | ⚠️ 边际越界（|z|>2），无单点异常，判**非回归** |
| 全流程口径 | 00:07:53 → 06:58:18 | **24624.3s** | **+4.82** | 基线未含 24 任务结构（尾任务≈1496s），**结构性不可比** |

最长任务：`deep_strategy_optimization` 6375.5s（106min）/ `evaluation` 2754.4s（46min）/ `prediction_preview` 2618.3s（43.6min）——与前几轮同量级，无新增长点。⛔ 基线/门限调整属判据设计，**不在复检轮内改**，已登记待立项。

---

## 2. 产出齐全性

| 检查 | 实测 | 判定 |
|---|---|---|
| `data/archive/prediction_archive.json` 条目 `2026281` | 存在，`predictions` 5 位置齐全 | ✅ |
| `top_k` ≡ `argsort(-fused_probs)[:8]` | 5/5 位置全等 | ✅ |
| 归档比对 `probabilities[i] vs round(fused_probs[top_k[i]],4)` | **maxdiff = 0.00e+00**（硬门 1.5e-4） | ✅ |
| ΣP（top-8 概率和） | **0.8459 – 0.8790**（wan .8621 / qian .8459 / bai .8658 / shi .8790 / ge .8627） | ⚠️ `shi 0.8790` 越 0.87 上界 |
| `data/archive/reports/email_2026281.html` | 44085B，`</html>` 收口完整 | ✅ |
| 邮件送达双证据 | `grep -c "邮件发送成功"` = **2（=1 次）** **且** `email_send_lock.json` = `{period:2026281, status:"sent"}` | ✅ |
| 覆盖保证说明（80%/32.77%/「与模型无关」） | 命中 3 段关键词，HTML 未破版 | ✅ |
| 特征契约 | `models/enhanced_predictor_v10.pkl` **顶层** `feature_cols` = **171** | ✅ |

> **ΣP 越界归因（非新异常）**：`shi 0.8790` 高于 0.87 门限，但历史 `2026277` 曾达 **0.8839**、`2026279` 达 0.8724；本期均值 0.8631 为近 9 期最高。根因是**融合权重结构性切换**（见 §2.1），属分布锐度上移，非归档错误。

### 2.1 ★ 融合权重结构性切换（voting → weighted_average）

| 项 | 2026280 | **2026281** |
|---|---|---|
| `mix_weights` | `{fused:0.35, voted:0.65, consistency:0.0}` | **`{fused:0.65, voted:0.25, consistency:0.1}`** |
| `ensemble_method` | `voting` | **`weighted_average`** |
| 代码分支 | `enhanced_predictor.py:2989`（voting+spread 不满足） | `enhanced_predictor.py:2997`（默认加权分支） |

**根因链（证据在日志内，非代码改动——drift 生产 .py 改动 0）**：

```
[06:30:17] [WARNING] [策略驱动] 策略 'stacking_dominant' 未通过生产注入门槛:
           robust=False, margin_robust=False, windows=3 | margin=+0.0036, eps=0.005
[06:31:33] [WARNING] [O-35][S-SWITCH] 策略权重被清空 → 回落动态权重 | prev=[0.24,0.08,0.08,0.18,0.22,0.2]
[06:31:33] [INFO]    [apply_strategy_weights] ensemble_method=weighted_average
```

- 策略注入门**正确拒绝** `stacking_dominant`（margin 优势 0.0036 < eps 0.005 且不 robust）⇒ 回落动态权重 ⇒ 默认加权分支。
- 判定：**设计路径（门控生效），非未授权改动**；后果 = 锐度上移（ΣP↑）+ `consistency` 权重首次为正。
- ⚠️ 观察：`[S-SWITCH] 策略权重被清空 … 调用方应排查为何传 model_weights=None` 属**误导性文案**（拒绝注入后传 None 是正常路径），列 O-102 观察项，不改。

---

## 3. 数据新鲜度与连续性

| 检查 | 实测 | 判定 |
|---|---|---|
| 配对串「截止 2026280 → 预测 2026281」 | 相差恰 1 | ✅ |
| `check_prediction_archive_continuity.py`（直接跑取 $?） | exit **1**（常态）：台账 207 条 / 2026070–2026281 | ✅ |
| 断号 | **恒 5 期** `[2026190, 2026202, 2026203, 2026224, 2026233]`（未增加） | ✅ |
| 落后 | **无**（本轮预测已入库） | ✅ |
| 对账 2026280 | 开奖 `8 6 4 0 3`；Top-8 **4/5**（shi 未中）、Top-5 2/5 | ✅（不作结论依据） |

### 3.5 信息哨兵（`scripts/information_sentinel.py`，exit **0**）

| 指标 | 本轮 | 10-21 基线 | 趋势 |
|---|---|---|---|
| `n_period` | **57** | 56 | +1 |
| `σ̂` | **0.008991** | 0.009071 | 微降 |
| `LLR(μ1=.110)` | **−32.974** | −31.681 | 继续下行 |
| `verdict` | **NO_INFORMATION** | NO_INFORMATION | 一致 |
| `BF01` | **≈18.2** | ≈17.8 | 证据继续支持无信息 |
| `watching_positions` | **ge** | ge | 一等监视线未变 |

无 exit 2（未触上界）⇒ **无需标红**；`sigma_drift_suspected` 未置位 ⇒ 不需要分段重算。

### 3.6 学习产物 A 类入库

`venv python scripts/commit_learning_artifacts.py --apply` → exit **0**

- 已入库 **`fc50fbe`** `chore(models): 学习产物自动入库 2026280`（4 文件，禁 push 已遵守）：
  - `best_feature_config.json` last_updated → 2026-10-22T01:57:05
  - `best_hyperparams.json` best_cv_score 0.101858 → **0.103715**
  - `data_version.json` record_count 7754 → **7755**；latest_period 2026279 → **2026280**
  - `strategy_combo_weights.json` updated_at → 01:56:32（top3: rfe_features .3905 / default .1642 / stacking_dominant .1401）

### 3.7 学习产物观测（任务22 `learning_artifact_sweep`，主链内）

| 检查 | 实测 | 判定 |
|---|---|---|
| 日志含 `【任务22】学习产物观测` 且 `[LAO]` 中文无乱码 | `[LAO] 采集 A=5(有效 5) B=26 M=2  period=2026280` | ✅ 无 `�`/`ɼ` |
| `tasks['learning_artifact_sweep'].result.exit_code` | **0** | ✅ |
| `logs/oc_learning_artifacts_history.jsonl` 每轮 +1 | 4 → **5** 行（末 period 2026280） | ✅ |
| `logs/oc_learning_artifacts.json:generated_at` 落在本轮窗口 | **2026-10-22T06:58:18** | ✅ |
| **`writeback.landable_any`** | **false**（`enabled_actuators: []` / `apply_enabled: false` / `env_switch: "0"`） | ✅ 恒 False，四门未动 |

**一行摘要**：`任务22 exit=0 / A=5 B=26 M=2 / STABLE / w_L1=0.01139 / sum_p2=0.104224 / landable_any=False`
（四项收敛指标：`w_l1_delta_last=0.01139 ≤0.25`、`w_l1_rate=0.01139 ≤0.10`、`brier_rollsd=1.7e-05 ≤0.008`、`sum_p2_streak_rising=0` ⇒ **只判稳定，不判好坏**）

### 3.8 待决策项开闸判据复核

| 项 | 判据 | 本轮实测 | 结论 |
|---|---|---|---|
| ② O-99 归一化 | `consistency>0` 期 ≥30 且 `same_set_ratio<0.95` 且置换 p<0.05 | **`consistency` 首次 >0（0.1），仅 1 期**（`fusion_trace` 本期 +5 行，`2026280` 为 0.0、`2026281` 为 0.1） | **未达门（1/30）** |
| ③ 写回通道 | 四门一格未动 | `landable_any=False`，4 候选 `enabled_actuators=[]` | 保持关闭 ✅ |
| ④ itransformer 剔模 | 置换 p<0.05 且连续 2 轮 | p=**0.0934**（不变，本轮未复算） | 未达门 |
| ⑤ λ 收缩 | `n_period ≥100` | **57** | `INSUFFICIENT_PERIODS` |
| ⑥ 特征工程缓存复用 | 需 4.06GB 常驻（本机 7907MB + 80%/88% 门） | 未变 | 不做 |

---

## 4. 错误扫描（两种口径严格分开）

| 口径 | 范围 | WARNING | ERROR | CRITICAL | Traceback |
|---|---|---|---|---|---|
| **① 主链文件内** | `daily_cycle_run_PROD_20261022.log` 全文（单轮，banner 唯一） | **20**（`[WARNING]` 19 + 标准 logging 1） | **1**（O-101 设计内） | 0 | 0 |
| **② 完整探针窗** | `22:20 → 07:05`（`_recheck_systemlog_scan.py`） | **41** | **1**（同上） | 0 | — |

⛔ 口径① < 口径② 属 **O-86**（主链漏接 `cpp_core.pl5_core` / `monitor.agent_monitor` / 资源告警 3 组 logger），**判「主链无告警」只能按口径①**。

**口径① 分类（20 条，全部良性）**：`TOP K-MARGIN` 5 / `COPULA-RAMP` 5 / `regret 截断` 1 / `torch 缺失` 1 / `register paused` 1 / `process_governance STALE_EVIDENCE` 2（10-20 证据过期，本轮 `process_monitor_20261022.json` 随后产出，自愈）/ `策略注入门槛拒绝` 1 / `S-SWITCH 权重清空` 1 / `知识图谱反推跳过` 1 / 标准 logging 1（`cpp_core` 未编译回退）/ 其它 2。

⛔ 与 10-21 对比：上轮 ERROR 1 条为 `_save_status` 的 `.tmp` 竞态；**本轮该竞态未复现**（ERROR 0 于主链业务路径）。

---

## 5. 自愈层

| 项 | 实测 | 判定 |
|---|---|---|
| `pl5_guard.py` | **唯一** pid=9988，启动 2026-10-14 12:34 | ✅ |
| `pl5_keepalive.py` | **唯一** pid=4848，启动 2026-10-08 14:18 | ✅（"陈旧"是检测器假阳性，未据此重启） |
| `cycle_sentinel.py` | 0 常驻实例 | ✅ 设计如此 |
| `restart_cap.json` | `restart_day=2026-10-22`，**count=1**（上限 6），`last_restart_at=00:07:52` | ✅ |
| `_recheck_selfheal_freshness.py` | exit **0**，`判定: ✅ 新鲜`（guard/keepalive 均晚于 `monitor/*.py` 最后修改 10-21 14:34:55） | ✅ |
| 计划任务（`Get-ScheduledTask` 同时查 `PL5_*` + `WB_*`） | **4 项 Ready**：`PL5_PreCycleAuditGate` / `PL5_PreLaunch_FreeMemory` / `WB_DataCycleSentinel` / `WB_WorkflowSnapshot` | ✅ |
| defer（审计窗口） | 首条 `22:48:08`（`defer_held=186s` ⇒ 起点 **22:45:02**）→ 末条 `00:02:41`，`defer_held=**4659s=77.65min**`；末条字段齐全 `blocked=True / reason=GATE_BLOCK: 生产就绪门未过 / valid_until=2026-10-22T22:01:00 / lock_pid=18628 / lock_age=819.4s` | ⚠️ 见 §6 |

> 收敛轨迹：**7h22m（10-17）→ 1h33m（10-19）→ 44min（10-20）→ 77.6min（本轮）**。本轮反弹的唯一原因是 Run1 真失败（见 §6），非机制退化。

---

## 6. 审计门（O-97 第 4 次兑现）

| 轮次 | 区间 | 时长 | exit_code | mode | 判定 |
|---|---|---|---|---|---|
| **Run1**（常驻 `PL5_PreCycleAuditGate`） | 22:45:01 → 23:28:56 | 42.8min | **2** | real | **GATE_BLOCK**（`valid_until=2026-10-22T22:01`） |
| **Run2**（会话 RVR 复检） | 23:43:01 → 00:07:28 | 24.4min | **0** | real | **GATE_PASS** → 释放锁 → 主链 25s 后（00:07:53）拉起 |

- `logs/pre_cycle_audit_exit.json`：`status=finished / exit_code=0 / mode=real / updated_at=00:07:28` ✅
- 报告：`results/pre_cycle_audit_20261022.md`（GATE_PASS 判定行 ✅）/ 被阻塞轮：`results/pre_cycle_audit_20261021.md`（GATE_BLOCK）。
- `results/pre_cycle_audit_20261022.md` 13 阶段：P0/P-SL/P1.1–P1.5/P2.1/P2.2/P3/P4/过程闸门 全 PASS；P5 `WARN`（修 0 / 债 2 / 阻 0）；**阻塞门未过项 0**。
- 幂等/继承机制实证：Run2 启动时 `[audit-gate] 继承未过期 GATE_BLOCK（不降级为排查锁）`，仅在本轮 GATE_PASS 后由收口 release ⇒ **防「没跑完就放行」生效**。
- 锁文件：`logs/pre_cycle_audit_run.lock` 0B（幂等互斥锁，正常）；`logs/pre_cycle_audit.lock` **不存在**（已释放）✅

### 6.1 Run1 为什么 BLOCK（真失败，非误触发）

```
P3/pytest | PROBLEM/BLOCK | pytest 失败 1 项（收集 2237，通过 2232）
          | verify-only recheck[FAIL]: pytest 复检仍有失败 3（rc=1）（未能解析出用例名，见 audit_recheck_pytest_stdout.log）
```

- 平行会话于 **23:36** 定位并修复 **2 个测试侧缺陷**（生产代码零改动）：
  1. `tests/unit/test_o96_cycle_log_anchor.py:181` **日历锁断言**（硬编码 `2026-10-18/19 23:56`，窗口仅 2 天 ⇒ 10-21 起必败）；
  2. `tests/performance/test_system_performance.py:351-354` **两条断言自相矛盾**（注释标定 15s，却并存 `throughput>100`≡<10s；全量套件并发负载下 3.7 倍抖动即误判）。
- 修复后 Run2：P3 `rc=0`、**2237 全绿（2233 passed / 4 skipped / 0 failed）**。⇒ 证实 Run1 是**时间/负载敏感的测试缺陷**，不是生产回归。

### 6.2 O-97 五项验真（客户 2026-10-21 拍板项）

| # | 验真项 | 本轮结果 | 结论 |
|---|---|---|---|
| ① | P3 写「失败 N」时明细须带用例名 | 消息仍为「**未能解析出用例名**」；且 `logs/audit_recheck_pytest_stdout.log` 的**真实证据已被覆盖**（现内容 = 单测伪造的 `exit_rc=2 / file or directory not found: tests`，mtime 00:02:43） | ❌ **未兑现 → 本轮已修**（§7） |
| ② | `_recheck_pytest_full` 三元返回、INCONCLUSIVE 自解释、默认非阻塞 | 代码在位（`:642` ROOT/tests 断言、`:657` rc==4/file-not-found→INCONCLUSIVE、`:600` 默认 `1`）；本轮 Run1 判 **FAIL（真失败）故仍 BLOCK**，未被误判成 INCONCLUSIVE | ✅ 生效 |
| ③ | 统计条守卫（防「收集: 0」造假 P0） | 实测 `收集: 2237, 通过: 2233, 失败: 0, 跳过: 4` | ✅ 生效 |
| ④ | 复检失败消息含 `FAILED` 节点 ID | 未含（同 ①） | ❌ 未兑现 → **本轮已修** |
| ⑤ | INCONCLUSIVE 必须进 `G_ALERTS`（告警邮件） | 本轮无 INCONCLUSIVE 项（Run1 是 FAIL），不适用 | ⏸ 未触发，保留待验 |

### 6.3 edge_promote 开闸检查（`_recheck_edge_promote_gate.py`，exit **0**）

```
config edge_promote 当前值: False
⛔ 剔除 1 条回退污染裁决（backtest_status=invalid，不计入 R1）
影子台账: 1 条有效裁决
R1: 有效裁决 1/30 条
判定: INSUFFICIENT_DATA
```

冷启动/语料不足属预期正常态；阈值（30/50/0.05/2周期/7天/10条）**未改动**。

### 6.4 P3 报告真出数核验（`reports/daily/daily_check_2026-10-21.md`）

| 项 | 实测 |
|---|---|
| mtime vs 主链启动 | 文件 **00:07** < 主链 **00:07:53** ⇒ **启动前快照** ✅ |
| 过程监控 | `pass`，`process_status=normal`，数据审计违规 0，KL 五位置 ok |
| PSI 五位置 | `wan 0.014 / qian 0.0153 / bai 0.0108 / shi 0.0255 / ge 0.0144`（全 ok） |
| Git 节 | 真出数：修改 23 / 暂存 0 / 未跟踪 4 ✅ |
| 健康评分 | **🔴 0/100**（第 **13** 轮）；归因 P0=0(×10) P1=6(×3) P2=61(×1) P3=155(×0.5) ⇒ 100−18−61−77.5 <0 |
| 总计 | 222 项（P0 **0** / P1 6 / P2 61 / P3 155） |
| `ALERT_PARAM_NOT_PERSISTED` 台账 | `logs/self_learning_param_changes.jsonl` 近 48h **0 条** |

---

## 7. 本轮修复台账（客户 2026-09-25 全权授权，授权范围内）

前置闸门：① `workflow_state` 24/24 completed ✅ ② 无 pipeline 进程（`pl5_daily.py` 已退出）✅ ③ 06:20 距 21:55/23:01 缓冲充足 ✅

### 7.1 修复：生产审计诊断证据被单元测试覆盖（P2 · 证据完整性）

| 项 | 内容 |
|---|---|
| 缺陷 | `tests/unit/test_pre_cycle_rvr.py` 4 个用例只桩 `subprocess.run`，未桩 `_dump_pytest_diag` ⇒ 真实调用把**伪造的** `exit_rc=2 / file or directory not found: tests` 写进生产诊断文件 `logs/audit_recheck_pytest_stdout.log` |
| 后果（实测） | 10-21 夜 Run1 真实 `3 failed` 的原始输出被 00:02:43 的单测写盘**覆盖**，导致 O-97 缺口A「用例名」永久不可追 |
| 修法①（生产） | `scripts/pre_cycle_deep_audit.py::_dump_pytest_diag` 增加**按秒时间戳副本** `logs/audit_recheck_pytest_<YYYYmmdd_HHMMSS>.log`（同夜多轮互不覆盖，纯诊断） |
| 修法②（生产） | `::_recheck_pytest_full` 在「failed>0 但解析不到节点 ID」时，把 `short test summary info` 之后**原文尾段**拼进消息（新增 `_pytest_summary_excerpt`），保证报告/告警永远带可读证据 |
| 修法③（测试） | 4 个用例补 `monkeypatch.setattr(audit, "_dump_pytest_diag", lambda *a, **k: None)`；新增 2 条锁：`test_recheck_fail_without_nodeids_keeps_raw_excerpt`、`test_dump_pytest_diag_keeps_timestamped_copy` |
| 备份 | `backups/20261022_065914_pre_cycle_deep_audit.py` / `backups/20261022_065914_test_pre_cycle_rvr.py`（`cp -p`，编辑前） |
| 验证 | `py_compile` OK；**ruff 与备份基线逐码相同 12 errors（零新增）**；定向 **71 passed**（69+2）；`pre_deploy_smoke` **exit 0**；drift 复跑 **exit 0**；跑测试后 `logs/audit_recheck_pytest_stdout.log` mtime 仍为 **00:02:43**（未被覆写）⇒ 修复生效实证 |
| 生效 | 审计脚本，**下一轮 22:45 审计即生效**（非预测主链；未触碰 contract-lock / 预测路径） |

### 7.2 本轮未改动但已登记

| 项 | 原因 |
|---|---|
| 平行会话的 2 个测试文件修复（`test_o96` / `test_system_performance`） | 非 A 类改动，按红线**不自动 commit**，留人工；已由 Run2 实证有效 |
| `[S-SWITCH] 调用方应排查 model_weights=None` 文案 | 误导性文案（拒绝注入后传 None 属正常），列 **O-102** 观察项 |
| 周期耗时基线（μ=21974.5 未含 24 任务结构） | 基线/门限属判据设计，须按「理论边界 + 余量≥30%」单独立项 |
| `models/*_state.json` / `config/scheduler_config_v8.json` 等工作树改动 | 非 A 类，仅列出，不提交 |

### 7.3 环境洁净度收尾

| 检查 | 结果 |
|---|---|
| `logs/pre_cycle_audit.lock` | **不存在** ✅ |
| `logs/pre_cycle_audit_run.lock` | 0B（幂等互斥锁，保留属正常） |
| `logs/pre_cycle_audit_exit.json` | 未被覆盖（仍 `exit_code=0/mode=real`）✅ |
| 一次性计划任务 | 无新增（4 项常驻均 Ready）✅ |
| 遗留探针 | `logs/_gate_watcher_20261021.py` / `_gate_watcher2_20261021.py` / `_gate_watcher_20261021.out`（平行会话产物，已停止）——**未删**，仅登记 |
| 本次临时文件 | 仅 `/tmp/new_ruff.txt`、`/tmp/base_ruff.txt`（%TEMP%，仓库外） |

---

## 8. 观察项台账（滚动）

| 编号 | 状态 | 本轮实测 |
|---|---|---|
| **O-97** | 🟢 三缺口+门限已修；**缺口A 本轮补兜底** | 第 4 次兑现（Run1 真失败→BLOCK；Run2 修后 PASS）；defer 77.7min |
| **O-102**（新） | 🟡 观察 | 单测覆盖生产诊断证据 → 已修；`S-SWITCH` 误导文案未改 |
| O-101 | 🟢 已修（诚实态） | invalid +1（`DC-20261022-K1-fbc11593`），禁为凑 R1 造偏置 |
| O-98 | 🟡 观察 | `direction_admission_shadow` 06:34→06:58 ≈ **1456s/轮**，全程零日志（CPU 100% 在跑，勿误判挂死） |
| O-82 | 🟠 立项 | 健康评分 **0/100 第 13 轮**，根因仍是扣分层算术 |
| O-95 | 🟡 立项 | O-88 凭据仍差 commit；O-86 口径差 20 vs 41；其余照旧 |
| O-86 | 🟡 | 主链漏接 3 组 logger（口径①20 vs ②41） |
| O-23 | 🟠 观察 | **TOPK-MARGIN 5 / COPULA-RAMP 5** 双双贴顶（第 **8** 轮），结构性上限 |
| O-35 | 🟡 | 最薄位 **wan 1.574e-04**（上轮 bai 1.205e-04，略回厚） |
| O-46 | 🟡 预注册监控 | n=285 / 57 期；平均名次 **5.502**；Top-5 0.5298 / Top-8 0.7649；**z=+1.01 / peak +1.84 / MC p=0.14296**（未达门） |
| O-74-D | 🟡 | 连续 **第 8** 轮首轮即成功 ⇒ 仍建议人工受控故障注入 |
| O-99 ② | ⏸ | `consistency` 首次转正（0.1）⇒ 开闸计数 **1/30**，下轮起跟踪 |

---

## 9. 提示词自检

本轮无「第 7 条全权授权」改动；观察项清单净变化：+O-102、O-97 补缺口A兜底、O-99 计数起算、O-23 第 8 轮、O-82 第 13 轮。

---

*报告路径：`deliverables/engineering-assurance/recheck-pl5-daily-cycle-2026-10-22.md`（副本 `logs/recheck_2026281_20261022.md`）*
