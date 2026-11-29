# 待决策项全量处置（2026-10-21，客户「完全授权」后执行）

> 执行前提：客户 2026-10-21 已明确「完全授权做待决策项」。
> 本文对上一轮收尾报告列出的 8 项逐项给出 **预注册判据 → 实测值 → 结论 → 依据**。
> ⛔ 全程遵守第一设计原则「敌不动我不动」：**没有「敌动了」的证据，默认动作 = 不变**；
> 「已评估、结论=不动」同样是交付物（`评估结果 + 结论 + 依据` 落盘）。

---

## 0. 结论总表

| # | 事项 | 结论 | 一句话依据 |
|---|---|---|---|
| ① | A 类学习产物自动入库 | ✅ 运行中，无变化 | 脚本 exit 0「无变化」 |
| ② | O-99 consistency 归一化 | **不做（实测为恒等变换）** | 生产 `mix_weights.consistency = 0.0`，ΔH ≡ 0、top8 集合 5/5 完全一致 |
| ③ | 写回通道四门 | **保持关闭** | `landable_any=False`，4 候选全 `BLOCKED_NOT_REGISTERED` |
| ④ | itransformer 降权/剔除 | **不做** | 剔模配对差 −0.000228，置换 **p=0.0934 > 0.05**，未达门 |
| ⑤ | λ 收缩 | **不做（<100 期）** | 56 期，`INSUFFICIENT_PERIODS`，MDE 0.000661 > 观测 Δ0.000355 |
| ⑥ | 特征工程缓存复用 | **不做（内存不可行）**，改记录磁盘缓存候选方案 | 拿满收益需 **4.06GB** 常驻；LRU=20 也要 2.08GB |
| ⑦ | O-97 双缺口 | ✅ **已修（实际是三个缺口）** | 见 §2，16 条新锁 + 既有 95 条全过 |
| ⑧ | `auto_feature_discovery` | **保持关闭** | 三门（FDR-BH/置换/OOS）未过，开启即引入未验证特征 |

**本轮真正的产出来自两处「原结论是错的」**：⑥ 的成本归因（70.6% → 27.6%）与 ②（O-99 是恒等变换）。
其余四项的「不做」不是懒惰，是**有判据的定论**。

---

## 1. ⑥ 特征工程缓存复用：三个归因错误，全部订正

### 1.1 订正一：`FEATURE_ENGINEERING` 打点其实是「训练整段」

```
[OPERATION_SUCCESS] FEATURE_ENGINEERING | duration=835083.71ms
  | result={'positions_trained': 5, 'models': ['stacking','hmm','copula','bsts','mamba','itransformer'], ...}
```

`result` 里写着 `positions_trained` + 6 个模型 ⇒ 这个 OPERATION 包住的是
**「训练 6 模型 × 5 位置」整段**，不是特征工程本身。

| 口径 | 值 | 性质 |
|---|---|---|
| 旧结论「特征工程 = 20 次 × 835s = 16550s = **70.6% wall**」 | ❌ | 把训练成本记到了特征工程头上 |
| 实测真特征工程（`V10.0 特征工程完成` 打点） | **229 次调用 / 217 次全量 / 12 次命中 = 6566.0s = 27.6% wall** | 单次 p50 **30.0s** |

**已修**：`scripts/cycle_cost_audit.py` 新增 `real_feature_engineering`（只认 engineer 完成打点）
与 `label_suspect` 标记 + `label_warnings`；`note` 里固化「不得用 OP 标签反推特征工程成本」。

### 1.2 订正二：上一轮「同指纹去重可省 68.4%」是我算错的

第一版统计把 229 条 `[FE-FP]` 与仅 20 条 duration 打点**错位配对**，得出「19 次调用、6 个唯一指纹、
可省 10863.9s（68.4%）」。真实情况：

| 事实 | 值 |
|---|---|
| `[FE-FP]` 打点 | **229 条**（= 217 全量 + 12 命中，与完成打点精确对账 ✅） |
| 唯一完整指纹（rows+last+draw+top+method+contract） | **39 个** |
| 唯一 `rows` 数 | **36 个**（7719→7754 单调递增 ⇒ 每次是**不同数据切片**） |

⇒ 跨调用重复**真实存在**（229→39），但不是我此前说的 68.4%。

### 1.3 订正三：单日志含两轮，整文件口径会把两轮相加

按调度器 banner 切段（O-96）：本文件检出 **2 轮**（`00:19:57` 与 `23:29:37`）。
整文件算得 458 次 / 12972.9s，是**两轮之和**；本轮正确值是 229 次 / 6566.0s。
**已修**：`cycle_cost_audit.py` 新增 `cycles_detected` 与 `last_cycle`，输出默认取本轮。

### 1.4 缓存复用的定量结论：**内存不可行**

按真实 229 次调用序列模拟 LRU（单条 1694 列 × 7724 行 float64 ≈ **0.104GB**）：

| LRU 容量 | 命中 | 节约 | 占特征工程 | 占 wall | 常驻内存 |
|---|---|---|---|---|---|
| 2 / 4 / 6 / 8 | 15 | 450s | 6.9% | 1.9% | 0.21–0.83GB |
| **10（当前 max_size）** | 17 | 510s | 7.8% | 2.1% | **1.04GB** |
| 20 | 63 | 1890s | 29.0% | 7.9% | 2.08GB |
| **39（拿满收益）** | **190** | **5700s** | **87.5%** | **24.0%** | **4.06GB** |

本机 **7907MB**，内存门 **>80% 降级 / >88% 跳过**（4.06GB = 51% RAM，且是**跨任务常驻不释放**）。

> ⇒ **进程内跨任务共享缓存否决。** 现存的实例级缓存已贡献 12 次命中（0.8s），保留不动。

### 1.5 唯一可行的替代（记录为候选，本轮不实施）

**磁盘 parquet 缓存**：内存只留 1 条，其余落盘。
- 预估收益 ≈ 190 × (30 − 2)s ≈ **5320s ≈ 22% wall**
- 内存增量 ≈ 0；磁盘 ≈ 39 × 40–60MB ≈ **2GB**
- ⚠️ 风险点：float64 往返保真、磁盘 IO 与主链争用、陈旧缓存（须把 data_hash 纳入文件名）
- ⛔ **未实施**：这是改预测主链（换特征来源），按红线须先拿**等价性证明 + 一轮影子 A/B**。
  预注册条件：① 同输入 parquet 回读与现算 `max|Δvalue| = 0`（逐列逐值）② 跑一轮影子缓存命中率 ≥ 80%
  ③ 主链 wall 下降 ≥ 15% ④ 内存增量 < 500MB。**四条全过才谈接线。**

---

## 2. ⑦ O-97 阻塞门：实际是**三个**缺口，已全部修复

原以为两个缺口，实施期被测试抓到第三个。

| 缺口 | 现象 | 根因 | 修法 |
|---|---|---|---|
| **A** 失败用例名蒸发 | P3 报告摘要写「失败: N」，明细段固定输出「无发现问题」 | `check_pytest` / `check_pytest_critical` 只给 `errors>0` 兜底，**没给 `failed>0` 兜底** | 两处各加对称分支：`failed>0 and not failed_tests` ⇒ 落 P0 finding + 原始输出尾段 |
| **B** 复检没跑起来被当成测试失败 | `logs/audit_recheck_pytest_stdout.log` = `exit_rc=2 / ERROR: file or directory not found: tests` | `_recheck_pytest_full` 只用 `cwd=ROOT` + 相对路径 `tests`，ROOT 异常时 rc=2 被当作「测试失败」⇒ GATE_BLOCK | ① 前置断言 `ROOT/tests` 存在，否则判 `INCONCLUSIVE` ② `rc==4` 或 `file or directory not found` ⇒ `INCONCLUSIVE` |
| **C**（新发现）标题行被当成统计条 | `pytest -q` 有失败时先打 `=== short test summary info ===`，该行也以 `=` 包裹；而 `-q` 的末行统计**不带 `=`** ⇒ 旧实现把标题行当统计条 ⇒ 计数全归零 ⇒ 误判「收集到 0 个测试」P0 | `_pytest_final_summary_line` 只看「以 = 包裹」 | 统计条**必须含数字**（`re.search(r"\d", inner)`），否则跳过往上找 |

**顺带增益**：复检失败时把 `FAILED` 节点 ID 写进消息 ⇒ 落进 `Issue.notes` ⇒ 下次 GATE_BLOCK 能直接看到「哪几个用例挂了」。

### 2.1 门限语义：**默认非阻塞**（客户 2026-10-21 拍板，本节为最终态）

`INCONCLUSIVE` 与「测试真失败」严格区分，且**默认按非阻塞处理**：

```
PL5_AUDIT_INCONCLUSIVE_NONBLOCK   默认 "1"（未设置即非阻塞）
                                  = 「复检没跑起来」→ INCONCLUSIVE → 入 DEBT 台账 + 强制告警
                                  置 "0"/"false"/"off"/"no" 可退回旧的一律 BLOCK
```

**为什么放宽**（不是图省事，是代价错配）：

| 事实 | 值 |
|---|---|
| GATE_BLOCK 爆炸半径 | `valid_until` 归整到**次日 22:01** ⇒ ≈**23h**，整轮日循环跳过 |
| 历史三次触发 | 10-17 **7h22m** / 10-19 **5593s** / 10-21 **44min** |
| 这三次的性质 | 「复检没跑起来」（ROOT 解析错误 / `rc==4` 用法错误），**不是测试真失败** |

拿一整轮日循环去惩罚「审计环境坏了」，代价与风险严重错配。

**⛔ 零放宽的部分（三条硬约束，均有反向锁）**：

1. `verdict == "FAIL"`（真失败）**恒 BLOCK**，不受开关影响（锁 c6/c7）。
2. INCONCLUSIVE **必须进 `G_ALERTS`**（复用告警邮件链路）——「非阻塞 ≠ 静默」，
   否则就是「验证没做却零通知」，与 O-70 fail-open 同族（锁 c14/c15）。
3. 落 `DEBT` 台账，审计报告 `P5 RVR` 段与 `output_tail` 均可见（锁 c10/c13）。

**回滚方式**（一条命令，无需改代码）：

```bash
set PL5_AUDIT_INCONCLUSIVE_NONBLOCK=0
```

### 2.2 验证

| 项 | 结果 |
|---|---|
| 新增锁 `tests/unit/test_o97_audit_block_visibility.py` | **19 passed**（c1–c15，含「真失败恒 BLOCK」「显式 0 退回严格」「INCONCLUSIVE 必须告警」三条反向锁） |
| 既有审计测试 | `test_pre_cycle_rvr` / `test_o95_pre_cycle_audit_hardening` / `test_daily_check_split` / `test_daily_check_str_findings` 共 **79 passed** |
| 3 个旧测试已适配 3 元返回 | `test_recheck_*` 4 条同步加 verdict 断言（其中「file not found」一条语义改为 INCONCLUSIVE 并注明原因） |
| py_compile / ruff | OK / 与基线逐码**零新增**（6→6、9→9、3→3） |

---

## 3. ② O-99 consistency 归一化：**实测为恒等变换，不做**

首次拿到真实 `fusion_trace`（2026-10-21 05:39，5 条 = 1 期 × 5 位置，`p_after_mix_norm` 5/5 落盘 ✅）。

```
mix_weights = {'fused': 0.35, 'voted': 0.65, 'consistency': 0.0}
```

| 位置 | H(prod) | H(norm) | ΔH | top8 同集合 | 重叠 |
|---|---|---|---|---|---|
| wan | 0.9967 | 0.9967 | **+0.0000** | 是 | 8/8 |
| qian | 0.9931 | 0.9931 | **+0.0000** | 是 | 8/8 |
| bai | 0.9941 | 0.9941 | **+0.0000** | 是 | 8/8 |
| shi | 0.9907 | 0.9907 | **+0.0000** | 是 | 8/8 |
| ge | 0.9951 | 0.9951 | **+0.0000** | 是 | 8/8 |

⇒ `consistency_weight = 0` ⇒ 归一化它等于没归一化。**`same_set_ratio = 5/5 = 1.000`**。

**同时订正**：此前「consistency 有效权重 37.9%（名义 10%）」是基于**假定权重 0.65/0.25/0.10** 推算的；
生产实际权重是**动态的**（本期 0.35/0.65/0.0）。该结论在 `consistency_weight=0` 时无意义。

**结论：不接线。** 预注册开闸条件（三条全满足才重新评估）：
1. 连续 ≥100 期 `fusion_trace` 中 `mix_weights.consistency > 0` 的期数 ≥ 30；
2. 这些期上 `same_set_ratio < 0.95`（说明它真能改排序，不是恒等）；
3. 配对 Brier 差通过置换门（p<0.05）。

---

## 4. ③ 写回通道：**保持关闭**

```
learning_artifacts.writeback.landable_any = False
strategy_combo_weights     → BLOCKED_NOT_REGISTERED
best_hyperparams           → BLOCKED_NOT_REGISTERED
best_feature_config        → BLOCKED_NOT_REGISTERED
weight_set_recommendation  → BLOCKED_NOT_REGISTERED
```

四门（`LEARNING_WRITEBACK_ACTUATORS` 白名单 / `SEA_REGISTRY` 预注册 / `OC_LEARNING_WRITEBACK` / `OC_APPLY_ENABLED`）
**一格未动**。理由不变：写回是唯一会改生产预测的通道，SEA 预注册属门限设计，须客户拍板；
且当前**无可检出信息**（BF01≈17.8），此时允许自学习改权重 = 在噪声上改策略。

---

## 5. ④ itransformer：**不做**（未达门）

| 模型 | Brier | ΔBrier | p_max | 归一熵 | Top-1 |
|---|---|---|---|---|---|
| bsts（最好） | 0.08999 | −0.00001 | 0.1113 | 0.9976 | 0.138 |
| stacking | 0.09014 | +0.00014 | 0.1071 | 0.9997 | 0.074 |
| **itransformer（最差）** | **0.09935** | **+0.00935** | **0.3000** | **0.8451** | **0.068** |

剔模对照：六模型 0.09028 → 五模型 0.09005，配对差 **−0.000228**，
**t=−1.34, p=0.1791，置换 p=0.0934 > 0.05** ⇒ 未达门。

⇒ **不做**。它确实是负贡献（Brier 最差 + p_max 0.30 的假锐度 + Top-1 低于随机），
但「看起来最差」不等于「剔除可测地更好」。预注册开闸：置换 p<0.05 且连续 2 轮复现。

---

## 6. ⑤ λ 收缩：**不做**（<100 期）

`calibration_verdict = INSUFFICIENT_PERIODS`；n_period = **56**，MDE 0.000661 > 观测 Δ 0.000355。
按 `MIN_PERIODS_FOR_VERDICT=100` 拒绝给方向，与 §3 同一把尺子。

---

## 7. ① A 类学习产物 & ⑧ auto_feature_discovery

- ① 脚本实跑：`[LA] A 类学习产物：无变化`，exit 0。机制正常，无需动作。
- ⑧ 保持关闭：`auto_feature_discovery=false` / `feature_experiments.auto_apply=false`。
  候选特征须过 **FDR-BH + 置换 + OOS 三门**才落地；当前无证据支持开启。

---

## 8. 本轮改动清单

| 文件 | 改动 | 性质 |
|---|---|---|
| `scripts/pre_cycle_deep_audit.py` | `_pytest_failed_nodeids` / `_dump_pytest_diag` / `_inconclusive_nonblock` / `_alert_inconclusive` / `_norm_recheck` / `_verdict_to_status` 新增；`_recheck_pytest_full` 改 3 元返回 + 前置断言；`_pytest_final_summary_line` 加数字守卫；闭环支持 INCONCLUSIVE 且**默认非阻塞 + 强制告警** | 修 O-97 缺口 B/C + 可诊断性 + 门限按客户拍板放宽 |
| `scripts/daily_check.py` | `check_pytest` / `check_pytest_critical` 各加 `failed>0` 对称兜底；`_pytest_final_summary_line` 加数字守卫 | 修 O-97 缺口 A/C |
| `scripts/cycle_cost_audit.py` | `_aggregate` / `_fe_stats` 拆分；`real_feature_engineering`；`label_suspect` + `label_warnings`；`cycles_detected` / `last_cycle` | 修成本归因三错 |
| `tests/unit/test_o97_audit_block_visibility.py` | 新增 **19** 条锁 | 回归锁 |
| `tests/unit/test_pre_cycle_rvr.py` | 4 条适配 3 元返回 | 回归锁 |
| `tests/unit/test_cycle_cost_audit.py` | +3 条（标签纠错 / 真 FE / 周期切分）→ 9 passed | 回归锁 |

⛔ 未改任何预测逻辑、未改任何门限阈值、未碰 `models/*.json` 产物、未 push。

---

## 9. 生效与下轮必查

- 改的是 `scripts/*.py`：**每日 22:45 的 `PL5_PreCycleAuditGate` 直接跑工作树** ⇒ **今晚即生效**（无需等 23:01）。
- 下轮必查新增：
  1. `audit_recheck_pytest_stdout.log` 若再出现 `file or directory not found: tests` ⇒ 复检判 `INCONCLUSIVE`，
     消息自解释（不再误导人工去查测试）；**默认不阻塞**，但必进告警邮件 + `DEBT` 台账。
     ⛔ 收到该告警时的正确动作 = 查审计环境（ROOT/路径/解释器），**不是**去改测试。
     若要临时恢复「一律 BLOCK」：`set PL5_AUDIT_INCONCLUSIVE_NONBLOCK=0`。
  2. P3 报告若出现「失败: N」⇒ 明细段必须有 P0 finding 且带用例名/输出尾段。
  3. `cycle_cost_audit.py` 输出必须含「真·特征工程（本轮）」行；数值应 ≈ 6566s / 27.6%，**不再出现 70.6%**。
  4. `fusion_trace.jsonl` 每期 +5 行（5 位置），且 `mix_weights.consistency` 若从 0 变正 ⇒ 触发 ② 的重新评估。

---

## 10. 2026-10-24 追加：逐模型校准层落点 + `p_voted` 预注册（复检轮必读）

### 10.1 逐模型推理校准层（已启用，客户拍板）

| 项 | 现状 | 复检时怎么核 |
|---|---|---|
| 配置 | `config/model_inference_strategy.json`：`enabled=true`，**仅** `itransformer: shrink 0.95`，其余 `as_is` | 读文件，报告写「enabled + 生效签名」；签名应恰为 `{itransformer:{strategy:shrink,param:0.95}}` |
| 落点 | `enhanced_predictor.py`：快照 raw → **校准** → 权重派生 → 融合（校准已上移到权重之前，F-11） | 若 `_get_dynamic_weights` 又跑在 `calibrate_set` 之前 ⇒ F-11 复发 |
| 落盘 | `fusion_trace.jsonl` 每行应含 `calib`；`raw_model_scores.jsonl` 每行 `p_itransformer` 必须是**校准前**值 | trace 无 `calib` ⇒ 校准未生效或白名单被改；raw 行的 `p_itransformer` 若 `max≈0.11`（而非 ≈0.30）⇒ 写成了校准后值（F-1 复发） |
| ΣP 带位 | 校准后展示层 ΣP(top-8) 预计 **0.82–0.83**（下沿 0.81）；weighted 分支约 **0.813** | 仍按 0.81–0.87 判；跌破 0.81 记「展示判据需重定稿」，**不在复检轮改门限** |
| 关闭方式 | `config:enabled=false` 或 `env PL5_MODEL_CALIB=0`（两者任一即全关，且 `active_signature()` 同步返回空） | 若签名非空但 env=0 ⇒ 开关不同步（已修，勿回退） |

### 10.2 `p_voted` 降权假设——**已预注册，等样本外**

- **假设**：**H1 = 把 `p_voted` 权重从 0.65 降到 0 会降低 NLL**（即该分量是净损害）。
- **本轮检验（2026-10-24）**：
  - 单检验（12 候选里挑最优）ΔNLL = **0.010353**，p = 0.0480 —— **不可直接采信**（选择偏差）。
  - **家族最大统计量 FWER 校正**（联合符号翻转，n_perm=20000）：**p_fwer = 0.0583 > 0.05 ⇒ 未达门**。
  - 功效：MDE80 = **0.017286** > 观测 0.010353 ⇒ 欠功效；达到 80% 功效需 **≈190 期**（现有 68 期）。
- **判定**：按 KEEP-3 **保留**，不降权。
- **复检规则（下轮起自动执行）**：
  1. 跑 `venv python scripts/_recheck_pvoted_single_hypothesis.py`
     （0 = 未达门保留 / 2 = 达门需影子后降权 / 3 = 无法判定）。
  2. 只有 `p_fwer < 0.05` **且** n_period ≥ 100 **且** 方向在样本外复现，才可提出降权；
     届时须先影子（同 68 期以上的 ΔNLL/ΔBrier/ΔΣP）再动主链。
  3. ⛔ 不得再引用「单检验 p=0.048」作为证据——那是 12 选 1 的产物。
