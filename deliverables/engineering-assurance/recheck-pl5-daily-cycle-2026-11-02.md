# PL5 日循环复检报告 — 2026-11-02（目标期号 2026292）

- 数据末尾期号：**2026291**（`data/raw/pl5_history.txt` 末行）｜预测目标期号：**2026292**
- 本轮日志：`logs/daily_cycle_run_PROD_20261102.log`（单 banner `00:10:16`，与 `logs/workflow_state.json:start_time=2026-11-02T00:10:17` 交叉校验 Δ=1s < 120s ⇒ **3，判定成立**）
- 分支实测：`fix/dtz-stage1-nonhotpath`｜remote：空｜HEAD：`f71f3fe`（O-126/127/128）

## 结论：✅ 通过（26/26 全绿、产出齐全、审计 GATE_PASS、0 崩溃）

O-126 / O-127 / O-128（11-02 入库 `f71f3fe`）**本轮生产验真全部生效**，无回退。
新增 1 项观察 **O-129**（首轮 pipeline 静默终止 + 审计锁持锁来源未定），已登记根因，未动生产代码。

---

## 0 前置自检

| 项 | 读数 | 判定 |
|---|---|---|
| `_recheck_worktree_drift.py --launch "2026-11-02 00:10"` | exit **0**；已跟踪 34（.py 1，生产路径 .py **0**）、未跟踪 29、已进入生产=**否** | ✅ 无漂移 |
| 分支 / remote | `fix/dtz-stage1-nonhotpath` / 空 | 未 push ✅ |
| `git log -3` | `f71f3fe`(O-126+127+128) / `4d17140` / `2f88996` | — |

⚠ 备注：`src/app/auto_scheduler_v8.py` mtime `2026-11-01 23:55:38`（并行会话回写），但 `git diff --numstat HEAD` **无差异** ⇒ 内容同 HEAD，**不算漂移**，本轮加载字节码 = HEAD。

## 1 主链终态

| 项 | 读数 |
|---|---|
| 窗口 | 00:10:17 → 02:19:19，wall **7742.3s**（新带 7500–9000s，**带内第 6 轮**） |
| `workflow_state.tasks` | dict，len **26**，status=completed **26/26**，非 completed **0** |
| `workflow_status` / finalize | `completed` / `pending_or_failed=[]` |
| 四段式末段 | 主链执行 26 / 复用 0 / 未执行 0 / 失败 0 / 依赖阻断 0 ⇒ **Z=0 W=0** |
| `scheduler_v8_status` | last_run_success=True、26/26、failed=[]、timeout=[]、blocked=[] |
| INNER-FAILED / INNER-DEGRADED | **0 / 0** |
| retry_count | max **0**（全部归零，无次生爆炸半径） |

## 2 产出齐全性

| 项 | 读数 | 判定 |
|---|---|---|
| `prediction_archive.json["2026292"]` | 存在，predicted_at 2026-11-02T02:18:51 | ✅ |
| ΣP（五位置） | wan **0.8157** / qian 0.8368 / bai 0.8161 / shi 0.8364 / ge **0.8377** | ✅ 均在 0.81–0.87 |
| top_k ≡ `argsort(-fused_probs)[:8]` | **5/5** | ✅ |
| 归档比对 max\|Δ\| | **0.00e+00**（硬门 1.5e-4） | ✅ |
| 契约真源 | `models/enhanced_predictor_v10.pkl` 顶层 `feature_cols` = **171** | ✅ |
| 邮件 HTML | `data/archive/reports/email_2026292.html` 38668B；section **5/5**、div **232/232**、覆盖保证说明 **1** | ✅ |
| 邮件双证据 | 「邮件发送成功」**2** 次 且 `logs/email_send_lock.json.status=sent` | ✅ |
| `_recheck_model_layer_state.py` | verdict **OK**（pending_validation=false，issues=[]） | ✅ |
| O-113 真源 | `data/archive/raw_model_scores.jsonl` 末行 period=2026292（02:17:07） | ✅ |
| fusion_trace | `data/archive/fusion_trace.jsonl` 2026292 **+5 行**；mix_weights 和 0.9（设计态，非缺陷） | ✅ |

## 3 数据新鲜度 / 哨兵 / 门控

| 项 | 读数 |
|---|---|
| 配对串 | 「截止期号: 2026291，预测目标期: 2026292」差 **1**（4 处一致）✅ |
| `check_prediction_archive_continuity.py` | exit **1**（常态）；断号 **5 期未增加** `[2026190,2026202,2026203,2026224,2026233]`；落后=**无** |
| 3.5 哨兵（只读） | n=**68**｜σ̂=**0.008580**｜**主臂 H1=0.105 LLR=−10.015 NO_INFORMATION**｜BF01≈**18.8**｜exit **0**｜watching=[] ⇒ 只报主臂，未做多重比较，**不宣称发现信号** |
| 3.7 任务22 | 日志含【任务22】✅｜`[LAO] 采集 A=5(有效5) B=27 M=2 period=2026291` 无乱码✅｜收敛 **STABLE**，`SPRT=NO_INFORMATION(LLR -10.015)` = 主臂（O-124 验真）✅｜`oc_learning_artifacts_history.jsonl` 16 行、末行 ts **2026-11-02T02:19:18**（本轮 +1）✅｜`landable_any=**False**`（期望态）✅ |
| 3.8 pvoted | p_fwer **0.07**（>0.05，n=74<100）⇒ 未达门 |
| 3.9 data_quality_gate | exit 0；`logs/data_quality.json` severity=**ok** / reasons=[] |
| `_recheck_edge_promote_gate.py` | **INSUFFICIENT_DATA**（有效裁决 1/30，影子语料积累中；⛔ 剔除 7 条回退污染裁决） |
| 3.6 A 类入库 | `7e0032e`（**仅 models/ 4 个 JSON**，0 个 .py，**未 push**）✅ |

## 4 错误扫描（两种口径分列）

| 口径 | ERROR | CRITICAL | Traceback | 裸 except 留痕 | WARN |
|---|---|---|---|---|---|
| ① 本轮日志（banner 切分） | **1** | 0 | **0** | **0** | — |
| ② 完整探针窗 22:20→07:05 | **1** | **0** | 0 | 0 | 42 |

- 唯一 ERROR：`[M2影子] 卡 DC-20261102-K1-dfe2db52 裁决无效(degenerate_shadow(max|Δw|=0.0e+00)) ⇒ 标记 invalid, 不计入门控语料`。
  经查为 **O-101（2026-10-21）fail-closed 设计哨兵**（`src/app/auto_scheduler_v8.py:5616` 注释块、`:5623-5636` 退化检测 `_degenerate = _deg_gap < 1e-12`、`:5647` `_invalid = _fb_hits > 0 or _cf or _degenerate`、`:5662-5664` ERROR 留痕）：
  L0 卡 direction 无 `model_weights` 键 ⇒ 影子臂≡基线 ⇒ 配对差结构性恒 0 ⇒ 必须记 invalid 防伪语料。
  ⇒ **非缺陷，属设计态**；其 ERROR 级留痕是否降为 WARNING 属展示语义，**按 §8 不在复检轮定稿**，仅登记候选 patch。
- 其余 WARNING 族：pre-cycle audit defer（2，见 O-129）、PyTorch 未装走 numpy RL（1，已知良性）、TOPK-MARGIN 10、COPULA-RAMP 10、O-35 S-SWITCH/W-UPDATE（正常学习行为）。

## 5 自愈层

| 项 | 读数 |
|---|---|
| guard / keepalive | pid **3824** / **3552**，唯一且存活，60s 心跳持续到 06:20:52 |
| `_recheck_selfheal_freshness.py` | exit **0** ⇒ 常驻字节码**新鲜**（均晚于 monitor/*.py） |
| restart_cap | `logs/restart_cap.json`：day=2026-11-01、count=**2**（≤6）、last_restart_at **2026-11-02T00:10:16** |
| defer 日志字段 | blocked / reason / valid_until / lock_pid / lock_age / defer_held **齐全** |
| 计划任务（PL5_* + WB_*） | **7 项全在**；LastResult=**0**（`PL5_DailyCycle` Disabled、LastResult 267011 属预期） |

## 6 审计门

| 项 | 读数 |
|---|---|
| `logs/pre_cycle_audit_exit.json` | status=**finished**、exit_code=**0** ⇒ **GATE_PASS**（非 5，非幂等跳过） |
| `results/pre_cycle_audit_20261101.md` | 「**放行判定**: GATE_PASS — 放行启动日循环」；结论 FAIL=**0** WARN=**1** DEBT=**2**（ruff 77 / bandit 29，白名单不阻塞）PASS=**41** |
| rc=0 之外真出数核验 | `reports/daily/daily_check_2026-11-01.md` mtime **11-01 23:09 < 主链启动 00:10** ✅；过程监控 **pass**（违规 0、KL 5 位置全 ok、PSI 5 位置 0.0102–0.0273 全 ok）；数据面体检 `severity=ok rows=7765 gaps=0 dup=0` ✅；Git 节 warn（未提交工作树，红线不自动 commit） |
| INCONCLUSIVE | 无（本轮无） |

⛔ 已核 `config/mechanism_events.json` 新增条目 confidence 仍为 **suspected**，无 confirmed 晋升 ⇒ 22 年基座未被截断。

## 7 统计纪律（禁用「命中 X/5」下结论）

| 指标 | 读数 |
|---|---|
| 期数 / 观测 | **217 期 / 340 观测**（对账后归档全量） |
| Top-8 命中率 | **0.7588**（258/340），z = **−1.898**，**未越 ±1.96** ⇒ 不立专项 |
| 平均名次 | **5.5147**（等概率期望 5.5） |
| Brier / LogLoss | **0.903293** / **2.320151** |
| MDE80 | **0.0607** |
| O-35 margin（2026292） | 最薄位 **shi 5.000e-04**（> 1e-5，上轮 1.0e-05 未复现）；五位置双推理 **max\|Δp\| = 0.000e+00** ⇒ 确定性成立 |

## 8 下轮必查（O-126/127/128 验真）—— 全部通过

| # | 判据 | 实测 | 判定 |
|---|---|---|---|
| ① | `kg_attribution.json.generated_at` 为 2026-11-02 且日志出现「[知识图谱致用] capability2/4 已反推复盘知识库」 | generated_at=**2026-11-02T02:19:02**；日志 `02:19:02 [知识图谱致用] capability2/4 已反推复盘知识库`；「反推跳过」计数 **0** | ✅ **O-128 真修** |
| ② | research_sweep 首次消费复盘假设 | `02:18:17 [平台总线] 复盘候选假设就绪: 1 条，开始科研四重门复核` → `复核完成: 0 条通过`（ledger 无新增属「0 过门」，非缺陷） | ✅ **O-127 生效** |
| ③ | reconciled=False 恒 0 / 整体 top-8≈0.78 / causal BH q<0.05 恒 0 / proposals 0 | KB `n_inferences=217 / n_reconciled=**217**` ⇒ 未对账 **0**；整体 top-8 **0.7825 (849/1085)**；causal 显著 **0/71**；proposals **0** | ✅ **O-126c 生效** |
| ④ | continuous_review 幂等 | `[复盘] 新增推理 0 条, 回补 0 条, 数据变化 0 条` | ✅ **O-126b 生效** |
| ⑤ | cycle_invariants passed 由 False 转 True，detail 含 excluded_self 且 other_pending=[] | `passed=**true**`，detail `status=running, pending_or_in_progress=['observability_center_sweep'], excluded_self=observability_center_sweep, other_pending=[]` | ✅ **O-125+O-126 生效**（影子证明取 `logs/cycle_invariants.json` 检查时刻 detail） |
| ⑥ | 哨兵只报主臂 −9.x 级 | 主臂 **−10.015**（次级 −43.121 / −178.610 **不引用**） | ✅ |
| ⑦ | O-35 shi 位 8/9 margin 是否跌破 1e-5 | **5.000e-04** > 1e-5 | ✅ |
| ⑧ | Top-8 命中 z 是否越 −1.96 | **−1.898** 未越 | ✅ |
| ⑨ | drift 口径 + cap ≤6 + 计划任务 7 项 | drift **0**（已进入生产=否）｜cap **2/6**｜**7/7** | ✅ |
| ⑩ | A 类 commit 只认 models/ JSON | `7e0032e`：4 个 models/*.json，0 .py，未 push | ✅ |

## 9 新增观察项

### O-129（观察·未修）：首轮 pipeline 静默终止 + 审计锁持锁来源未定

| 项 | 事实 |
|---|---|
| 现象 | 23:10:13 guard「restart #1」拉起 pid **12560** → 其日志 `daily_cycle_run_PROD_20261101.log` **23:45:42 戛然而止**（末行=位置 ge BSTS/Copula 训练正常输出）；无 Traceback / 无 ERROR / 无 CRITICAL；guard 23:47:28 仍报 alive，23:48:30 起报「pipeline missing」 |
| 次生 | 23:47:35–00:10:16 `logs/pre_cycle_audit.lock` 被持有（两 PID：**15164** → **12900**），guard 全程 defer；**但该窗口无任何审计日志产出**，`pre_cycle_audit_exit.json` 仍停在 23:09:24（未更新）、无第二份 `pre_cycle_audit_*.md` ⇒ **持锁者身份无法从产物反推**（guard/scheduler 代码均只读取锁、不创建锁；创建方为 `pre_cycle_deep_audit.py` 或人工 `audit_gate_lock.py create`） |
| 处置 | guard 按设计在 00:10:16 以 **restart #2** 拉起 pid 4836，完整跑完 26/26（02:19:19 终态）。**净影响 = 主链启动延迟 25min，产出/终态/审计均未受损** |
| 分级 | 观察（不修）：① 无证据指向代码缺陷（无异常串、无 OOM 记录，疑似外部终止或内存压力）；② 持锁来源未定，需并行会话自证；③ 修复属门限/自愈策略设计，按 §8 不在复检轮定稿 |
| 下轮判据 | 若连续 ≥3 轮再现「首轮 log 静默截断 + 无审计产物的持锁」⇒ 升级为真缺陷并立项；本轮只登记 |

### 已登记未做（沿用，禁当新缺陷）
- O-128c：`PARKED_FOR_REPLAY` 4865 条只进不出（需独立专项）
- O-126d：逐位 `None`（有意不做，记录级已等效）
- 复盘「为什么这个号没进 Top-8」的物理因果归因（需反事实重跑专项）
- `scripts/ai_instruction_ledger.py` + 16 测试 + `config/client_instruction_ledger.json`：并行会话未接线产物，留人工决定

## 9.2 O-130（真缺陷·已修）：归档一致性锁 `top_k` 判据无法容纳**精确并列**

| 项 | 内容 |
|---|---|
| 现象 | 全量 `pytest tests/unit` 唯一失败：`test_o59_archive_field_consistency.py::test_2_topk_equals_argsort_of_fused` — `('2026285','shi', [4,8,5,0,2,6,3,1], [4,8,5,0,2,6,1,3])` |
| 取证（只读全量扫描，基线区间 ≥2026224，67 条） | 2026285/shi 的 digit **1 与 3 的 `fused_probs` 均为 0.0875100000，Δ = **0.000e+00**；最小相邻差 **0.000e+00**（严格非增）；界外最大 − 界内最小 **−6.9e-03**（界外号不可能挤入）⇒ **纯并列互换**；全区间**真逆序 0 条、集合不同 0 条** |
| 根因 | 判据用「`top_k` 列表 == `argsort(-fused_probs)[:8]` 列表」的**逐位严格相等**。并列时顺序由排序实现的稳定次序决定，属**合法**；而复检 §2 明文「并列位互换非缺陷」⇒ 该锁断言了**比物理不变量更强**的性质，是过严判据（结构性假红） |
| 修法（仅测试文件，**不触生产路径**） | `tests/unit/test_o59_archive_field_consistency.py`：新增 `TIE_EPS = 1e-9` 与 `_tie_tolerant_ok(fp, tk)`，判据改为**三条并列容差**：① 成员集合相同 ② 按 fused 概率非增（容差 TIE_EPS）③ 界外最大 ≤ 界内最小 + TIE_EPS；`test_2` 与 `test_4`（当期自洽）统一走该 helper |
| 防削判据（O-124 教训） | 新增 **`test_6_tie_tolerance_must_not_swallow_real_inversion`** 正向断言：①并列互换两种次序均判合法 ②**真逆序必须判失败** ③**界外号挤进 Top-8 必须判失败** |
| 护栏 | `cp -p` 备份 `backups/20261102_test_o59_archive_field_consistency.py`；`py_compile` OK；`ruff` 全过；定向 **6 passed**；`pre_deploy_smoke` exit **0**；`git diff --numstat` = **+52/−7**；改动在 `tests/unit`（非生产路径）⇒ **drift 仍 exit 0**；⛔ **未 commit**（红线：仅 A 类 models JSON 可自动入库） |
| 爆炸半径 | 零：仅影响回归锁判定，不进生产主链、不改预测/归档/门限 |

## 10 验证与收尾

| 动作 | 结果 |
|---|---|
| `pre_deploy_smoke.py` | exit **0**（「今晚 23:01 可安全加载新代码」） |
| A 类入库 | `7e0032e`（未 push） |
| 生产 .py 改动 | **0**（本轮未修生产 .py；仅改 `tests/unit` 一个测试，见 O-130；drift 修复后仍 exit **0**） |
| 零写入哨兵 | 复检全程输出走 %TEMP% / `.tmp/`，`logs/` 零写入（除生产自身）✅ |

## 11 全量回归

| 轮次 | 结果 |
|---|---|
| 修复前 | **1 failed / 2454 passed / 3 skipped**（唯一失败=O-130，见 §9.2） |
| 修复后（O-130 落地） | **2456 passed / 3 skipped / EXIT=0**（`--basetemp` 真实绝对路径、输出落 %TEMP%） |

> ⛔ 统计口径声明：i.i.d. 是**工作假设**不是已证事实。本轮所有「未拒绝 / NO_INFORMATION / 未达门」均按此口径表述；
> Top-8 ≈ 0.80 为**条件陈述**（若 i.i.d. 成立），实测 0.7588（z=−1.90）与条件值不可区分。
> 本节不得由「命中 258/340」下任何结论——Top-8 期望命中恒等 0.80，判信息只认 SPRT/等价性检验。

---

> 统计口径声明：i.i.d. 是**工作假设**不是已证事实。本轮所有「未拒绝 / NO_INFORMATION / 未达门」均按此口径表述；
> Top-8 ≈ 0.80 为**条件陈述**（若 i.i.d. 成立），实测 0.7588（z=−1.90）与条件值不可区分。
