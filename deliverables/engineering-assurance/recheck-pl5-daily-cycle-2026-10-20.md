# PL5 日循环复检报告 — 2026-10-20（数据末尾 2026278 / 预测目标 2026279）

> 复检时点：2026-10-20 06:20–07:05（本机本地时间）
> 主链日志：`logs/daily_cycle_run_PROD_20261020.log`（18.8 MB / [00:19:57] → [06:50:36]）
> 防漂移断言：仓库 `F:/PL5` ✅ / 分支 `fix/dtz-stage1-nonhotpath`（实测，非假设）/ remote 恒空 ✅ / 未 push ✅
> 期号口径：数据末尾期号=**2026278**（`data/raw/pl5_history.txt` 末行，现算）→ 预测目标期号=**2026279**

## 结论：🟠 有条件通过 — 交付链路 7 项全绿，但**发现并修复 1 个 P1 级静默伪造（O-98）**

| 维度 | 结论 |
|---|---|
| 主链 | ✅ 23/23 completed，四段式 **8-15-0-0**，`[INNER-FAILED]/[INNER-DEGRADED]` **0/0**，Traceback **0** |
| 交付 | ✅ 归档 2026279 + `email_2026279.html` + **邮件双证据**（2 行「邮件发送成功」× `email_send_lock.json` status=sent/period=2026279） |
| 数据新鲜度 | ✅ 配对串「截止期号 2026278，预测目标期 2026279」相差恰 1；断号恒 **5 期**未增加；落后=无 |
| 数据 | ⚠️ 硬错误 **200** 条（**全部**来自新增任务 `direction_admission_shadow`，根因已定位+已修，见 §7 O-98） |
| 自愈层 | ✅ guard 9988 / keepalive 4848，restart_cap 1/6，计划任务 4 项 Ready，freshness exit 0 |
| 审计门 | ⚠️ 22:45 首跑 **GATE_BLOCK** → RVR 复检 → 00:19:36 **GATE_PASS**（`mode=real`）；guard defer **5593s = 1h33m13s** |

---

## 0. 前置自检（漂移检测）

| 项 | 值 |
|---|---|
| `_recheck_worktree_drift.py --launch "2026-10-20 00:19"` | **exit 2（❌ 漂移）** |
| 已跟踪改动 / 未跟踪 | **62 / 50**（`git status --porcelain` 总 112 = 62+50，未重复计数） |
| 未提交 diff 规模 | +18984 / −5108 行 |
| 生产 .py 最新改动 | `src/app/auto_scheduler_v8.py` 2026-10-19 23:38:03（**本轮 06:54 复检又改了一次，下周期生效**） |
| 启动前已改动（已被本轮加载） | **16 个生产 .py**（`oc_exploration.py` / `uniform_reference.py` / `weight_set_evaluator.py` …） |
| 处置 | ⛔ **O-78 红线未处置**：自动 commit 工作树属红线，须人工确认后提交或回滚。⚠️ 有并行会话正在编辑生产 .py，人工提交前须先对齐 |

`git log -3`（提交链，均未 push）：`1f952ae`（docs 2026-10-19 六件套）← `2f9e986`（i.i.d. 表述中性化）← `a96b5de`（OC 决策链 + M2 影子准入主链接线 + edge_promote 检测器）。

---

## 1. 主链结束状态 ✅

| 项 | 值 | 判据 |
|---|---|---|
| workflow_state tasks | **dict，len=23**（⚠️ 提示词写 21，实际已增至 **23**）全部 `completed` | `logs/workflow_state.json` |
| workflow_status / cycle_date | `completed` / 2026-10-20 | 同上 |
| 四段式 | **主链执行 8 / 复用回调链结果 15 / 未执行(槽位超时) 0 / 失败 0** | 日志 06:50:36 收尾块（8 = data_fetch/process_monitor/continuous_review + research_sweep/signal_gate_sweep/horizon_drift_sweep/**oc_decision_sweep**/**direction_admission_shadow**） |
| last_timeout_tasks / last_failed_tasks | `[]` / `[]`（真源 `logs/scheduler_v8_status.json`） | ✅ |
| `[INNER-FAILED]` / `[INNER-DEGRADED]` | **0 / 0** | ✅ |
| Traceback | **0** | ✅ |
| **ERROR** | **200** ⚠️ 全部为 `[EnhancedPredictor] 位置 X 预测异常: float() argument must be a string or a real number, not 'dict'`（06:41:14 起，40 轮×5 位） | 见 §7 O-98 |
| CRITICAL | **0** | ✅ |
| 告警 口径①（主链文件内） | **19**（18 × `[WARNING]` + 1 × 标准 logging） | 见 §4 |
| 告警 口径②（探针窗 22:20–06:20） | **40**（含审计期） | O-86 口径差 |

⛔ **口径声明**：「主链无告警」指**口径①**。口径①19 vs 口径②40 的差来自 O-86 主链漏接 3 组 logger（cpp_core.pl5_core / monitor.agent_monitor / 资源告警），非告警新增。

## 2. 产出齐全性 ✅

| 项 | 结果 |
|---|---|
| 归档条目 | `data/archive/prediction_archive.json` 含 **2026279**（`predicted_at 2026-10-20T06:26:46`，`source=precomputed_reuse`，`feature_count=171`） |
| top_k 自洽 | 五位置 `top_k ≡ argsort(-fused_probs)[:8]` **全 True** |
| ΣP（0.81–0.87） | wan 0.8530 / qian 0.8493 / bai 0.8621 / shi 0.8528 / ge 0.8724 ✅ |
| 归档硬门 | `probabilities[i]` vs `round(fused_probs[top_k[i]],4)` **maxdiff = 0**（远低于 1.5e-4）✅ |
| 报告文件 | `data/archive/reports/email_2026279.html`（43 KB，06:26）✅ |
| 邮件**双证据** | `grep -c "邮件发送成功"` = **2**（= 1 次发送）**且** `logs/email_send_lock.json` = `{"period":"2026279","status":"sent"}` ✅ |
| 特征契约 | **171 列**，`models/enhanced_predictor_v10.pkl` **顶层** `feature_cols`（非 state 子层）✅ |
| 配置键名提醒 | `config/scheduler_config_v8.json` 工作树 **21:16** vs HEAD **20:15**，生产用工作树值（引用须注明） |

⛔ 未采纳的伪证据：四段式 / 21-21 / `[OPERATION_SUCCESS] EMAIL_SEND` / `✓ send_report` 均不作为送达依据（本轮仍采双证据）。
⛔ O-74-D：邮件**首轮即成功**已达**连续第 6 轮** ⇒ **重试路径仍未获实战验证**，建议人工受控故障注入。

## 3. 数据新鲜度 ✅

| 项 | 值 |
|---|---|
| 配对串 | `截止期号: 2026278，预测目标期: 2026279`（相差恰 1）✅ |
| `check_prediction_archive_continuity.py` | **exit 0**（台账 2026070–2026279，205 条） |
| 断号 | 恒 **5 期**：2026190 / 2026202 / 2026203 / 2026224 / 2026233（**未增加**）✅ |
| 落后 | **无**（本轮预测已入库）✅ |
| 对账 2026278（开奖 5 8 3 8 3） | **Top-8 命中 4/5**（wan 0；qian/bai/shi/ge 各 1；bai 亦中 Top-5）。上轮 3/5 |

## 4. 错误扫描（两种口径不可混用）

**口径① 主链文件内 `daily_cycle_run_PROD_20261020.log`**

| 类别 | 条数 | 样本（每类 ≤3） |
|---|---|---|
| `[WARNING]`（括号格式） | 18 | `[regret] 跳过 35 个候选数<8 的截断…`（良性，契约内）；`PyTorch模块导入失败…No module named 'torch'`（已知，NumPy 回退）；`[process_governance] 过程监控证据过期(STALE_EVIDENCE): latest=20261018 age=2天`（**观察项，非致命**） |
| 标准 logging `WARNING` | 1 | `src.core.features.engineer - [重列名] 特征矩阵存在 15 个重复列…已按位置处理`（良性） |
| ERROR | **200** | **全部** `[EnhancedPredictor] 位置 X 预测异常: float() argument…not 'dict'` → 见 §7 |
| Traceback / CRITICAL | 0 / 0 | — |

**口径② 完整探针窗 22:20–06:20（`_recheck_systemlog_scan.py`）**

| 类别 | 条数 |
|---|---|
| ERROR / CRITICAL | **0 / 0** |
| WARNING | **40** |
| TOPK-MARGIN / COPULA-RAMP | **5 / 5**（双双贴顶，连续第 **6** 轮，结构性上限 E 默认 off ⇒ 保留观察不处置） |
| O35-MARGIN / SSWITCH | 63 / 61（INFO 级策略权重切换，正常） |
| INNER-FAILED / INNER-DEGRADED | **0 / 0** |

⛔ 三种日志格式并存（`| ERROR    | 名 |`、`名 - ERROR - `、`...,123 |  WARNING | `）——本轮三类均已分别统计，未互相污染。

## 5. 自愈层 ✅

| 项 | 值 |
|---|---|
| guard / keepalive | pid **9988**（born 2026-10-14 12:34:05）/ pid **4848** —— 各 1 实例，唯一 ✅ |
| `_recheck_selfheal_freshness.py` | **exit 0**（两者均「新鲜」；defer 尾部静默 64s 上界，阈值判据冻结）✅ |
| restart_cap | `{"restart_day":"2026-10-20","restart_count":1,"last_restart_at":"2026-10-20T00:19:57"}`（≤6）✅ |
| 计划任务 | `PL5_PreCycleAuditGate`(22:45) / `PL5_PreLaunch_FreeMemory` / `WB_DataCycleSentinel` / `WB_WorkflowSnapshot` —— **4 项全 Ready**；一次性 `PL5_PreCycleAudit` 已删除 ✅ |
| 审计 defer（guard log） | 末条 `[00:18:53] … blocked=True reason=GATE_BLOCK valid_until=2026-10-20T22:01:00 lock_pid=13092 lock_age=935.0s defer_held=5593s` —— 六要素齐全 ✅ |

⛔ keepalive「陈旧」是检测器假阳性 ⇒ 未据此触发重启（**本轮零重启**）。

## 6. 审计门（O-93 / O-70 / O-97）

| 项 | 值 |
|---|---|
| `logs/pre_cycle_audit_exit.json` | `{status: finished, exit_code: 0, mode: real, updated_at: 2026-10-20T00:19:36}` ✅（mode=real ⇒ 幂等守卫口径正确） |
| 报告 | `results/pre_cycle_audit_20261019.md`（23:25，**GATE_BLOCK**：P5 RVR 修复 0 / 债 2 / **阻塞 2**）→ `results/pre_cycle_audit_20261020.md`（00:19，**GATE_PASS**：RVR 修复并复检 1 = P3/pytest） |
| `_recheck_audit_gate_order.py` | **exit 0**（审计 23:41→00:19:36 先收口，21s 后主链 00:19:57 启动；attest `status=finished exit_code=0`）✅ |
| 时间线 | 22:45 建锁 → 23:25 GATE_BLOCK（valid_until 归整次日 22:01）→ 23:41 RVR 复检 → 00:19:34 告警邮件已发出（O-88 凭据沿用有效）→ 00:19:36 GATE_PASS 收口释放 → 00:19:57 主链拉起 |
| 影响 | guard defer **5593s = 1h33m13s**（对比 10-17 的 7h22m10s：**收敛 79%**，未出现跨夜冻结） |

**O-97 第二次兑现但被 RVR 兜住**：阻塞门仍在「P3/pytest」上触发（与 10-17 同源：满负荷下子进程失败），但本轮**在审计预算内修复并复检通过**，未演变成整周期冻结。⛔ 门限类（「pytest 失败先低负载复跑确认再判 BLOCK」）**不在复检轮内直改**，维持立项·最高优先。

P3 深度体检（`reports/daily/daily_check_2026-10-19.md`，mtime **00:03 早于主链启动 00:19:58 ⇒ 确为「启动前快照」**，出具方 = pre_cycle_audit）：
- 过程监控 **pass**，PSI 五位置真出数：wan 0.0139 / qian 0.0143 / bai 0.0101 / shi 0.0261 / ge 0.0142（全 ok）✅
- Git 节真出数：修改 58 / 未跟踪 48 ✅
- 健康评分 **0/100**（连续第 **11** 轮，O-82：根因为扣分层算术 P2 50 + P3 147×0.5 = 173.5 > 100，非 pytest）🟡
- 静默异常 `except Exception: pass` 6 处（清单在报告 221–226 行）🟡
- `ALERT_PARAM_NOT_PERSISTED` 权威台账 `logs/self_learning_param_changes.jsonl` 末条仍为 2026-09-14 ⇒ **本轮无新增** ✅

## 7. 🔴 本轮核心发现与修复 — O-98（P1 静默伪造，已落地）

### 现象
06:41:14 起主链冒出 **200 条** `[ERROR] [EnhancedPredictor] 位置 {wan…ge} 预测异常: float() argument must be a string or a real number, not 'dict'`，全部发生在**新增任务 22 `direction_admission_shadow`**（10-19 提交 `a96b5de` 首次上生产）的 walk-forward 回测期间。任务最终仍报 **SUCCESS**，并写出 1 条影子裁决：

```json
{"schema_version":"oc.m2_admission_shadow/1.0","card_id":"DC-20261020-K1-46be49ba",
 "n_paired":100,"gate_verdict_shadow":"BELOW_GATE","paired_diff":0.0,"p_perm":1.0,"fdr_q":1.0}
```

### 根因（`file:line` 均已第二命令实测）
- `src/core/strategy_evaluator.py:598-605`（原）：把 **`{模型名: 权重}` dict** 直接下传 `predictor.predict(..., model_weights=...)`；
- `src/core/models/enhanced_predictor.py:2835`：`weights = np.asarray(model_weights, dtype=float)` —— 该处契约是 **6 元有序 list**（见同函数 2842-2844 行的 `weights[0]=stacking … [5]=itransformer` 日志，与 `MODEL_KEY_ORDER` 完全一致）；
- 传 dict ⇒ `TypeError: float() argument must be a string or a real number, not 'dict'`（已用独立命令复现，异常串逐字一致）⇒ 五位置全部命中 `enhanced_predictor.py:3216` 的 HIGH-4 回退（`top_k=[0..7]`、`p=0.1`）⇒ 候选侧与基线侧**回退结果恒等** ⇒ 配对差恒 0 ⇒ `p_perm=1.0 / fdr_q=1.0 / BELOW_GATE`。

**性质 = fail-open**：「无数据」被静默读成「无信号」，且被计入 edge_promote 门控语料（R1 1/30）。若不修，约 30 个周期后可能据**全伪造语料**作出开闸判定。

### 修复 F1（3 文件 + 1 回归锁；**未触碰预测主链**）

| # | 文件 | 改动 | 性质 |
|---|---|---|---|
| 1 | `src/core/strategy_evaluator.py` | `backtest_paired_diffs` 内新增 `_as_ordered_list()`：按 `MODEL_KEY_ORDER` 把 dict 规约为 6 元有序 list 再下传；`None` 原样透传 | 契约对齐，零行为副作用 |
| 2 | `src/core/strategy_evaluator.py` | 新增 `self.last_backtest_fallback_hits` 计数 + 命中回退段时 `logger.error`（**不再静默**） | fail-closed 可观测 |
| 3 | `src/app/auto_scheduler_v8.py`（4959 起） | 复位 `contract_failure` → 回测后判 `_invalid` → 写 `backtest_status:"invalid"`+`n_fallback`，`gate_verdict_shadow="INVALID_BACKTEST"`，**计入 `n_failed` 而非 `n_judged`**（不进 R1），且不触发晋升通道 | 防腐烂 |
| 4 | `scripts/_recheck_edge_promote_gate.py` | `load_shadow_rows` 返回 3 元组，剔除 `backtest_status=invalid` / `INVALID_BACKTEST`，并打印「⛔ 剔除 N 条」 | 门控 fail-closed（**阈值 30/50/0.05/2 周期/7 天/10 条一律未改**；旧记录无该字段按有效，向后兼容） |
| 5 | `tests/unit/test_o98_shadow_backtest_contract.py`（新） | **9 passed**：c1 dict→list / c1b 顺序对齐 / c1c None 透传 / c2 回退可计数 / c2b 无误报 / c3 剔除+可数 / c3b 缺目录 / c4 根因冻结 / c4b list 形式 | 回归锁 |
| 6 | `tests/unit/test_edge_promote_gate.py` | 仅机械解包适配 `(rows, errors, n_invalid)`，断言未改 | — |
| 7 | `logs/oc_decisions/admission_shadow/20261020.jsonl` | 首条记录**只增不改裁决字段**：补 `backtest_status=invalid` / `n_fallback=100` / `retracted_reason`（原文裁决保留作证据） | 数据治理 |

### 验证（三件套，逐项即时跑）
- `py_compile`：3 个 .py 全 OK
- `ruff check`：与备份基线**逐码对比**——`strategy_evaluator.py` 改前 All passed / 改后 All passed；`auto_scheduler_v8.py` 改前 4 项 / 改后 **同样 4 项**（均为历史项，零新增）；`_recheck_edge_promote_gate.py` 前后 All passed；新测试 All passed
- 定向测试：`test_o98` **9 passed**；`-k "edge_promote or strategy or admission or shadow"` **135 passed**；`test_observability_center + test_o96` **48 passed / 2 skipped**
- `pre_deploy_smoke.py`：**SMOKE_EXIT=0**（「今晚 23:01 可安全加载新代码」）
- 修复后复跑开闸判定：`⛔ 剔除 1 条回退污染裁决` → 影子台账 **0 条有效** → **INSUFFICIENT_DATA / exit 0**（诚实回归到冷启动态）

### 环境未被污染（护栏⑦ 收尾）
`logs/pre_cycle_audit.lock` **不存在** ✅；一次性任务 `PL5_PreCycleAudit` **已删除** ✅；`pre_cycle_audit_exit.json` **未被覆盖**（仍 00:19:36 / mode=real）✅；无残留 pipeline 进程 ✅；guard 9988 / keepalive 4848 未被扰动 ✅。

## 8. 其余观察项

| ID | 级别 | 本轮状态 | 处置 |
|---|---|---|---|
| **O-98** | 🔴→✅ | 影子回测权重契约错配导致 **200 ERROR + 伪造裁决** | **已修（F1），见 §7** |
| O-97 | 🟠 立项·最高优先 | 阻塞门**第 2 次**触发（P3/pytest），本次 RVR 兜住，defer 1h33m（收敛 79%） | 门限类，**禁复检轮内直改**；维持立项 |
| O-78 | 🟠 治理·第 6 轮 | 62 改 + 50 未跟踪；**16 个生产 .py 启动前改动已上生产**；有并行会话在编辑生产 .py | ⛔ 红线，须人工提交/回滚 |
| O-82 | 🟡 立项 | 健康评分 **0/100 连续第 11 轮**（扣分层算术，非 pytest） | 立项（不属复检轮） |
| O-95 | 🟡 立项 | ① O-88 凭据待人工 commit ② O-86 补 logger ③ guard 正向审计证据 ④–⑨ 静默 print / 超时 / 锁释放 | 维持 |
| O-86 | 🟡 | 口径①19 vs 口径②40（差 21 条 / 52.5%，较上轮 55.9% 略收窄） | 立项 O-95② |
| O-23 | 🟠 E 默认 off | TOPK-MARGIN 5 / COPULA-RAMP 5，**连续第 6 轮双双贴顶**（5 = 五位置各 1，结构性上限） | 保留观察不处置 |
| O-35 | 🟡 判据级 | 2026278 最薄位 **ge 4.700e-04**（margin 8/9）；C5 双推理五位置 **max\|Δp\| = 0** | 观察 |
| O-46 | 🟡 预注册 | n=275 / 55 期；final **z=+0.78** / peak +1.84 / MC **p=0.19838**（较上轮 +0.97 / 0.15124 回落），未达门 | 观察 |
| O-74-D | 🟡 已落地·待实战 | 邮件首轮即成功，**连续第 6 轮**，重试路径仍未实战 | 建议人工受控故障注入 |
| O-88 | 🟡→✅ | 凭据 `_KEEP_ENV_KEYS` 本轮告警邮件（00:19:34）**再次真发出** | 功能验真；**差人工 commit** |
| O-25/ALERT_PARAM | — | 台账末条仍 2026-09-14，本轮无新增 | ✅ |

## 9. 周期耗时判基线（⛔ 须双口径，防误判回归）

| 口径 | 起止 | 时长 | z（μ=21974.5，σ=549.8） | 判定 |
|---|---|---|---|---|
| **交付口径**（启动→`send_report` 完成，与上轮同口径） | 00:19:58 → 06:26:46 | **22008.6 s** | **+0.06** | ✅ **非回归**（\|z\|<2） |
| **全流程口径**（含新增 2 个尾任务至 `单次流程执行成功`） | 00:19:57 → 06:50:36 | **23439 s** | +2.66 | ⚠️ **不可直接判回归**——增量 ≈1430s 全部来自**本期新增**的 `direction_admission_shadow`（单卡 ~24min 全量重训回测）；历史基线（20261005–1014）不含该任务 |

⛔ 历史值须 `gzip -cdf` 现取（本轮已用 `daily_cycle_run_PROD_20261018.log.gz` 校验上轮 6-15-0-0 口径，**禁 `gzip -dc`**）。
⛔ 尾任务耗时风险：新增影子任务 ~24min/卡（注释标称单卡 1658s，`max_cards=1`、`time_budget_s=900` 只拦第 2 卡，第 1 卡不可中断）。若后续 `max_cards` 上调，须重算是否挤压 20:30 开奖窗口 ⇒ 列入 O-98 后续观察。

## 10. 下轮必查（11 条）

1. **O-98 修复是否真实生效**：修复后首个周期的 `direction_admission_shadow` 应 **0 条 `[ERROR] 位置 X 预测异常`**，且台账 `backtest_status=ok`、R1 计 1/30。
2. 影子任务是否仍 24min/卡、日志是否仍长时静默（可观测性缺口，候选立项）。
3. O-97 是否再度触发（P3/pytest），defer 时长是否仍 < 2h；**门限改动须客户拍板**。
4. O-78 是否人工处置（提交/回滚）；提交前先对齐并行会话对生产 .py 的编辑。
5. 对账 **2026279**（开奖后）。
6. 断号是否仍恒 5 期（2026190/2026202/2026203/2026224/2026233）。
7. 过程监控 PSI + 快照时点是否仍早于主链启动（「启动前」）。
8. O-46 轨迹 + 新期 maxdiff；O-35 最薄位是否仍 ≥ 1e-4 量级。
9. freshness **exit 0** + 计划任务 4 项 Ready（防 O-81/O-93 回归）。
10. O-88 凭据是否已人工 commit 固化。
11. TOPK-MARGIN / COPULA-RAMP 是否仍双双贴顶 5；O-74-D 是否已做受控故障注入。

---

## 附：本轮改动文件清单（待本地 commit，**严禁 push**）

```
src/core/strategy_evaluator.py                    （F1 契约对齐 + 回退计数）
src/app/auto_scheduler_v8.py                      （F1 fail-closed 哨兵）
scripts/_recheck_edge_promote_gate.py             （F1 剔除无效裁决）
tests/unit/test_o98_shadow_backtest_contract.py   （新，9 passed）
tests/unit/test_edge_promote_gate.py              （解包适配）
logs/oc_decisions/admission_shadow/20261020.jsonl （首条标注 invalid）
deliverables/engineering-assurance/recheck-pl5-daily-cycle-2026-10-20.md（本报告）
```
备份（编辑前 `cp -p`）：`backups/20261020_065313_{strategy_evaluator,auto_scheduler_v8,_recheck_edge_promote_gate,test_edge_promote_gate}.py`、
`backups/20261020_065313_admission_shadow_20261020.jsonl`。
冻结 md5（改前）：`strategy_evaluator.py` e3825d7c… / `auto_scheduler_v8.py` 4bcfcb5c… / `_recheck_edge_promote_gate.py` 4691559e…。
