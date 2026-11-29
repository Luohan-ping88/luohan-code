# PL5 系统阶段性全面总结与升级实施报告

- **报告日期**：2026-10-27（周二）
- **覆盖周期**：2026-10-26 23:09:47 启动 → 2026-10-27 05:13:52 收尾（目标期号 2026286，本期 26/26 任务成功）
- **审计方式**：三路只读并行深查（模型层 / 检测器层 / 运行层）+ 生产数据独立复算 + 代码路径逐条核对
- **实施范围**：4 项升级已落地并验证；3 项仅给方案未动代码
- **纪律**：未提交 git（红线待批）；未放宽任何阈值；未触碰 22:00–23:25 生产窗口

---

## 〇、执行摘要

三句话：

1. **系统在"预测"这件事上已经到位，且已到达数学上限** —— 6 个模型与融合层的 Top-8 命中率全部与 0.80 均匀上限不可区分（n=310，Bonferroni 校正后无一显著）。这不是故障，是 i.i.d. 数据的**正确稳态**。任何以提命中率为目标的升级都应被拒绝。

2. **系统在"知道自己状态"这件事上有结构性缺陷，且已造成可观测的假红** —— `models/system_health.json` 长期 `overall=degraded / availability=50.0 / composite=79.5`，实测其中 **两个成因都是自指环**：健康快照在主链最后一个任务内部构建（把自身 `in_progress` 当成未完成），以及告警中心把"健康结论"写回告警台账再让它反向影响健康判定。后者是**硬死锁**：一旦降级就永远回不到 healthy。

3. **已实施 7 项修复**：健康指标从 `degraded/50.0/79.5` 变为 `healthy/100.0/100.0`；并当场抓出真正的污染源 —— 测试用例直写生产告警台账（`tests/unit/test_restart_cap.py` 直调 `guard._maybe_restart()`），它与"每轮 P3 pytest（含 22:45 审计）+ 系统自愈"构成的闭环，使人工清理无效。成本侧 **U5+U6** 把"同一份输入重复计算 66%"这条结构性浪费整体消除：特征工程省 4 692 s（前缀行缓存模块级化）、重训省 9 840 s（重训结果缓存），去重后 wall 预计 **21 975 s → ≈7 442 s（2.07 h）**。模型侧 **U7** 把 copula 退化登记进健康快照（只标注不改预测）。

---

## 一、各模块当前状态与运行表现

### 1.1 生产健康（修复前 → 修复后）

| 指标 | 10-27 05:13 快照（修复前） | 15:11 重算（修复后） | 判读 |
|---|---|---|---|
| `overall` | `degraded` | **`healthy`** | 解除结构假红 |
| `slo.availability` | **50.0** | **100.0** | 4 组件中 2 个被判不健康 → 修复后 4/4 |
| `slo.composite` | **79.5** | **100.0** | 可用性权重 0.35，被拖累 17.5 分 |
| `slo.min_dimension` | 50.0 | 100.0 | 原来的唯一短板 |
| `degraded_reasons` | `['alerts_unhealthy', "pending_tasks=['observability_center_sweep']"]` | `[]` | 两项均为假红 |
| 活动告警 | 4 条（3 warning + 1 critical） | 0 条 | critical 为测试污染 |

> 关键事实：同一时刻 `logs/workflow_state.json` 的 **26 个任务全部 `completed`**，而快照却报 `pending_tasks=['observability_center_sweep']`。这不是数据不一致，是**快照读取时机在主链最后一个任务内部**，该任务此刻自身 `status=in_progress`。

### 1.2 主链运行表现

| 项 | 实测 | 评价 |
|---|---|---|
| 启动 → 收尾 | 23:09:47 → 05:13:52，wall **6h04m05s** | 正常（历史均值 ~5h45m） |
| 任务完成度 | **26/26**，failed=[] blocked=[] | 满编 |
| 看门狗重启 | 全程 0 次（`restarts_this_cycle=0`，配额 1/6） | 健康 |
| 邮件 | `email_send_lock.json` = `{period:"2026285", status:"sent"}` | 双证据齐备 |
| 黑屏时长 | **0 秒**（23:09:47 拉起，00:40 心跳消失是**正常收尾**不是崩溃） | 无 |
| 数据层 | raw = processed = **7759** 行，764 条带前导零记录保留，`latest_period=2026285` | 一致 |
| 告警 WARNING | 全轮 4950 条，其中 **4634 条（93.6%）** 是同一句 `[freshness] 拒绝消费陈旧状态`（regret 2317 + applied_strategy 2317） | **噪声淹没真信号** |
| 预测非确定性 | `determinism_check match=false, max_abs_dp=0.00307` | 已归因（见 §2.5） |

### 1.3 成本结构（口径已校正）

| 口径 | 数值 | 说明 |
|---|---|---|
| 特征工程（**只认 `V10.0 特征工程完成` 打点**） | 211 次 = **5984.7s**，p50 29.9s，max 399.4s | 约占 wall 1/4。⛔ `OPERATION_SUCCESS FEATURE_ENGINEERING duration=~835s` 是**训练整段**，不是特征工程，历史误读源 |
| 全量重训 | **19 次 = 15575s = 71.3% wall** | 见下方拆解 |
| 三段预测验证 | second 5968.5s / third 5178.7s / first 3553.5s | 各为 wall 的 27%/24%/16% |
| 日志规模 | `logs/` **1.42GB / 491 文件**；`pl5_guard.log` 18.1MB | `backups/` 146MB 是项目备份不是缓存 |

**19 次重训的真实构成（本轮新查清）**：19 = **17 次策略评估重训 + 2 次主模型重训**。17 次只覆盖 **5 个不同窗口** N∈{7725,7730,7735,7740,7745} —— N=7735 出现 6 次，横跨 `third_prediction_verification` / `deep_strategy_optimization` / `prediction_preview` 三个任务，时间跨度 2h47m。

**更严重的是特征工程也在重复算（本轮第二个成本 P0）**。日志有 `[FE-FP]` 指纹埋点，实测：

| 项 | 实测 | 说明 |
|---|---|---|
| `[FE-FP]` 打点总数 | **208 次** | 单轮主链内 |
| **唯一前缀数** | **36 个**（按 `rows+last`）／38 个（再并入 `draw+method+contract`） | 前缀范围 7725→7760 |
| 冗余重算 | **172 次（81.8%）** | 最高单前缀重复 **11 次**（7735/2026260、7745/2026270、7760/2026285） |
| 其中已被 `engineer.py` 内部缓存挡掉的 | **仅 11 次**（耗时 0.049 s） | 其余 **197 次是真实全量抽取** |

两条证据并列即可确认"同一份输入被算了 9.5 遍均值"：`e927b3f743fd rows=7730 last=2026255 draw=7-6-4-2-5` 在 23:10:28 与 23:24:36 **逐字相同地出现两次**。

**时序结构（这一条决定了修复方案）**：把 208 次打点按行序排开，`rows` 序列是

```
7730, 7730, 7731, 7732, …, 7759, │ 7730, 7730, 7730, 7731, …, 7759, │ 7730, 7730, …
└──────── 任务 A：严格递增、每个前缀一次 ────────┘ └──── 任务 B：把同一段重放一遍 ────┘
```

单任务内**每段只抽一次**（说明 `_get_prefix_feature_row` 的实例级缓存在正常工作），紧接着的下一个任务把同一段**完整重放**，共 6 轮。⇒ **冗余 100% 来自跨任务，与 `max_size` 无关。**

**两项缓存的可节省量（合并口径）**：

| 缓存对象 | 现状 | 可压缩到 | 节省 |
|---|---|---|---|
| 特征工程 `fit` | 197 次实算（208 打点 − 11 次缓存命中），合计 **5 736.1 s** | 36 个前缀各一次 ⇒ **1 043.8 s** | **4 692.3 s ≈ 1.30 h**（省 172 次，按各自真实耗时逐条累加） |
| 模型全量重训 `fit` | 17 次策略评估 × 820s = 13.9 ks | 5 次 ≈ 4.1 ks | **9.84 ks ≈ 2.73h** |
| **合计** | 19.6 ks | 5.2 ks | **14.53 ks = wall 的 66.6%**；两级去重后主链 wall **21 974.5s → ≈7 441s（2.07h）** |

⇒ 主链 6h04m 里约 **三分之二是在把同一份输入重复计算**，其中**重训占的份额（9.84 ks）是特征工程（4.69 ks）的两倍多**。这不是"优化空间"，是**结构性浪费**。
>
> 📌 **两项现已全部落地（U5 + U6，见 §四）**。合计口径取保守值：U5 的 4 692 s 里含 12 次「重训整矩阵抽取」（≈343 s）其实由 U6 消除，两条路径都得到 **14 532 s ≈ wall 的 66.1%**，去重后 wall **21 974.5 s → ≈7 442 s（2.07 h）**。

> ⚠️ **特征缓存的结论在本轮被整体改写了。** 原先设想的「磁盘内容寻址缓存」建立在「要缓存的是 1694 列完整矩阵」这个假设上 —— 实测该假设只对 `engineer.py` 的内部缓存成立，而**真正该复用的是它上面另一层**：
>
> | 层 | 缓存对象 | 单条体积 | 现有命中率 | 跨任务复用 |
> |---|---|---|---|---|
> | `engineer.py` 内部 FE 缓存 | 1694 列**完整矩阵** | 单条最大 **100.3 MB** | 11/208 | **≈0**（`max_size=10` < 30 个前缀/任务） |
> | `strategy_evaluator._get_prefix_feature_row` | **单行特征**（1×1694） | **≈13.5 KB** | **83–96%/任务** | **0**（dict 挂在实例上，每任务新建评估器即清零） |
>
> 矩阵缓存这条路确实走不通：运行期 `max_size` 实为 **10**（`engineer.py:946` 的 `50` 只是构造默认值，被 `fe.cache.max_size` 覆盖），要覆盖 38 个唯一指纹至少 `max_size≥38`，而 38 × float64 = **3 802.9 MB** > 本轮可用 **3 033 MB** ⇒ 必然 OOM；float32 的 1 901.5 MB 也只剩 1.1 GB 余量。**但根本不需要碰矩阵** —— 评估链每个前缀只取**最后一行**，把这 36 行留下即可，总量 **≈0.5 MB**。
>
> ⇒ **方案 A 作废，改 A′ 并已实施（U5）**：把 `_prefix_row_cache` 从实例级提升为**模块级** `_PREFIX_ROW_CACHE`，键已含数据指纹（行数 + 末期期号 + 末行号码）⇒ 数据一变自动失效、跨任务同数据同 key。三项配套保护，**缺一即引入新缺陷**：
> 1. **返回副本**（`row.copy()` + `list(feature_cols)`）—— 原实现 `:352` 返回的是缓存内的**同一对象**；模块级共享后调用方就地修改会污染后续任务；
> 2. **按数据版本淘汰**取代「满 512 全清」—— 模块级下一次 `.clear()` 等于把整个周期的去重收益归零（先淘汰非当前版本条目，仍满才 FIFO 淘汰 1/4）；
> 3. **抽取口径签名**（`select_top` / `feature_selection_method`）进键 —— 不同实例若加载到不同 `feature_config`，相同数据指纹也不能串用结果。
>
> 实测收益：**172 次 / 4 692.3 s（78.2 min）= FE 的 81.8%、wall 的 21.4%**；去重后 FE 从 5 736.1 s 降到 **1 043.8 s**。
> 重训缓存这侧（③b）结论不变：**必须同时重置 `self._prev_weights` 和 `self.weights`**，只重置前者会让冻结 baseline 与经验回放提权相乘，**分钟级把 stacking 权重从 .19 推到 .49**，直接移动 Top-8。属高风险改动。
>
> 📌 **可观测性缺口（顺带发现）**：本轮全程**没有任何内存/RSS 遥测**，只有一条 `[budget] self_evolve RSSΔ=+2.0MB`。U5 已与该缺口**解耦**（0.5 MB，不是内存型优化，无需 RSS 打点即可验收）；但对 ③b 以及任何矩阵级缓存，RSS 打点仍是**硬前置**。

### 1.4 各子系统状态矩阵

| 子系统 | 状态 | 运行表现 | 主要问题 |
|---|---|---|---|
| 主链调度（26 任务） | 稳定 | 26/26，连续多日满编 | 3 个任务占了 68% wall；重复计算已由 U5/U6 消除（下轮验实测 wall） |
| 三层自愈（guard/sentinel/keepalive） | 稳定 | guard 20096（09:39 自愈重启，O-62 生效）、sentinel 5min、keepalive 4848（10-08 起） | 周期间隙闸门未实施（T02 待做） |
| 审计门（22:45 常驻） | 稳定 | 连续 GATE_PASS；本轮修复后 `cycle_invariants passed=True failed=[]` | 无 |
| 数据层 | 稳定 | 7759 行、无缺、前导零保留 | 无 |
| 模型层 | **稳态但退化** | 6 模型全部 ≈ 0.80 | 3/6 近冻结（§2.2） |
| 检测器层 | **稳态但大面积空转** | 全部正确保持"未通过" | 无信息可检测（i.i.d.），空转是正确行为 |
| 可观测性 | **修复前结构性失效** | health 假红、告警自锁、台账可被污染 | 已修（§4） |
| 日志 | 可读性已修 | O-54 日期前缀 09:39 起生效 | 1.42GB 无归档策略 |

---

## 二、模型层：逐一深析

### 2.0 先纠正两处口径（否则结论会反）

审计过程中我自己先算错了一次，必须写清，否则读者无法判断表中数字的可信度：

| 错误口径 | 真相 | 后果 |
|---|---|---|
| 以为 `prediction_history.period` 是"已完成期"、需要 +1 配对 | **同周期对齐（offset=0）正确**。记录写于晚间归档环节，但内容是当日 06:xx 上午为**当晚开奖**预生成的（`fused_probs` 与归档文件逐位相同，12 期最大差 0.0） | 用 +1 配对会把融合率算成 84.29%，并得出"近期衰减"的伪叙事 |
| 把 115/425 行只有 3 个候选的样本按 0.80 零假设检验 | 期号 **2026222–2026229 冷启动期每模型只给 3 个候选**，该子集零假设是 **0.30** | 混算会得出"6 模型全部显著劣于 80%（z 到 −8.97）"的**伪结论**。该结论作废 |

正确做法：只在 **len==8 体制（2026230–2026285，62 期）** 内比较，零假设 0.80，n=310，se=2.27pp。

### 2.1 准确性（唯一可信口径：n=310，62 期，5 位置合并）

| 模型 | Top-8 命中 | 与 0.80 | z | Bonferroni(6)=0.0083 | 结论 |
|---|---|---|---|---|---|
| stacking | 74.19% | −5.81pp | −2.56 | p=0.011 **未过** | 名义偏低，不显著 |
| hmm | 79.68% | −0.32pp | −0.14 | — | 与随机不可区分 |
| copula | 80.97% | +0.97pp | +0.43 | — | 与随机不可区分 |
| bsts | 80.65% | +0.65pp | +0.28 | — | 与随机不可区分 |
| mamba | 82.26% | +2.26pp | +0.99 | — | 与随机不可区分 |
| itransformer | 78.06% | −1.94pp | −0.85 | — | 与随机不可区分 |
| **FUSED** | **76.77%** | −3.23pp | −1.42 | p=0.156 | 与随机不可区分 |

**判读**：**没有任何一个模型有可检出的信息量**。全部点估计落在 0.74–0.82 区间，即 ±3pp 内，而 n=310 下 se 就有 2.27pp。所谓"mamba 最好 / stacking 最差"是伯努利噪声的排序，不是可复现的优劣。

### 2.2 鲁棒性：6 个模型里有 3 个近冻结（本轮最重要的新发现）

统计每个模型在 62 期里输出了多少个**不同的 Top-8 集合**（上限 62）：

| 模型 | wan | qian | bai | shi | ge | 判定 |
|---|---|---|---|---|---|---|
| stacking | 55 | 55 | 55 | 55 | 55 | ✅ 逐期真实计算 |
| mamba | 55 | 55 | 55 | 55 | 55 | ✅ 逐期真实计算 |
| itransformer | 55 | 55 | 55 | 55 | 55 | ✅ 逐期真实计算 |
| hmm | 14 | 12 | 15 | 14 | 15 | ⚠️ 近冻结（另有 **16/62 期五个位置输出完全相同**） |
| bsts | 4 | 6 | 3 | 4 | 8 | ⚠️ 近冻结 |
| **copula** | **3** | **2** | **3** | **5** | **2** | ❌ **结构性退化** |

**copula 的退化已定位到机制**：其 `argsort` 有 **84.3%** 的时间给出单调斜坡（`[9,8,7,6,5,4,3,2]` / `[0,1,2,3,4,5,6,7]` 一类），位置相关矩阵最大非对角 |r|=**0.0238**。也就是说它输出的"排序"与号码本身无关，本质是索引序。它 80.97% 的命中率是**恒等式**（8/10 = 0.8），不是信息。

> ✅ **本节已机械化（U7）**：`src/core/monitoring/model_degeneracy.py` 可从原始数据复算上述全部指标并分级，结果随 `system_health.json` 每轮刷新（只登记、不改预测）。真实数据复算：copula 单位置唯一集合 **2–5**、`ramp_ratio` **0.984** ⇒ `DEGENERATE`；hmm **12–15** 且五位置全同 **16/62** ⇒ `NEAR_FROZEN`；bsts **3–8** ⇒ `NEAR_FROZEN`；stacking/mamba/itransformer 各 **55** ⇒ `ACTIVE`。六个模型的 top-8 命中率 .7419/.7968/.8097/.8065/.8226/.7806 与本节**逐位相同** —— 这本身就是一次独立复现。

> 连带效应：所谓"6 模型集成"实质只有 **3 个活跃成员**，hmm/copula/bsts 合计占 **≈37%** 融合权重（默认 .08+.08+.14；regret 想给 .15+.15+.10=40%）。它们的作用不是提供信息，而是把融合结果**拉回均匀分布** —— 这正是融合落在 0.80 而非偏离的机制。反过来说：**把 3 个冻结成员修好也不会提升命中率，只会让融合偏离 0.80 更远。**

### 2.3 效率

| 模型 | 单次推理耗时 | 备注 |
|---|---|---|
| stacking | ~0.05s | 6 个基学习器，最重 |
| itransformer | ~0.03s | 唯一有推理校准（shrink λ=0.95） |
| copula | ~0.01s | 退化后近乎常量输出，实际成本极低 |
| hmm / bsts / mamba | 0.01–0.02s | — |

6 模型单期 5 位置总推理约 1.2s；相对 6h 主链可忽略。**效率不是瓶颈**，重训（71.3% wall）才是。

### 2.4 边界情况

| 边界 | 实测行为 | 风险 |
|---|---|---|
| 冷启动（无历史） | 2026222–2026229 每模型只给 3 个候选，命中率退到 0.20–0.50（随机是 0.30） | 已自愈；**无告警**，属静默降级 |
| 概率全等（无区分度） | `argsort` 退化为索引序 → 输出固定斜坡 | copula 长期如此 |
| 位置间高度相关 | 相关矩阵最大 \|r\|=0.0238，不存在共用路由 | 无串扰 |
| 单模型缺失 | 按 `continues` 跳过，用剩余模型归一化 | 未测过回归 |
| 数值极端 | `_coerce_contract_weights` 兜底归一 | 正常 |

### 2.5 权重生态：4 套机制只有 1 套真正活着

这是"看起来有学习闭环、实际只有一条通路"的典型：

| 机制 | 声明意图 | 实际状态 | 证据 |
|---|---|---|---|
| `models/evaluation_feedback.json` 的 `model_weights`（stacking .28 / itransformer .26 …） | 评估驱动融合权重 | **无生产消费者** | 全仓读取方只有 `auto_scheduler_v8.py:3186`（取 `feature_selection`）、`engine.py:281`（取 `best_strategy_name` + `topN_accuracy`）、`health_aggregator.py:205`（取 `top8_accuracy`）。**`model_weights` 键零读取**；且常量本身是 `strategy_evaluator.py:399-472` 的常量表，非现场计算 |
| `logs/regret_weights.json` | 在线 regret 调权 | **被时效门拒收** | `updated_at=2026-10-24T23:21`，53.8h > 48h；本轮 2317 条 `[freshness] 拒绝消费`。O-110 修复（e1a0925）已落地但**尚未被任何周期执行过** |
| `logs/applied_strategy_weights.json` | 自学习经验权重 | **被 A/B 护栏拦下** | phase2 实验未 RUNNING；本轮 2317 条。A/B 判定已前移（消除误导 WARNING），但"不应用"本身是正确行为 |
| `_get_dynamic_weights`（pkl 基线 + 经验回放提权） | — | ✅ **唯一生效** | 2026286 实际：stacking .1484 / hmm .1406 / copula .1131 / bsts .1131 / mamba .1431 / itransformer .3417（逐位置微调） |

**两个必须记录的连带发现**：

- **N1（已修）**：`data/archive/raw_model_scores.jsonl` 的 6 个逐模型概率向量**自 2026284 起静默全丢**。`_RAW_SCORE_FIELDS` 是 `("p_stacking", …)`，而调用方传 `_raw_vec_precalib`（键为裸模型名）→ `vectors.get("p_stacking")` 恒 `None` → `continue`。最后含 `p_*` 的是 2026283，之后 15 行只剩 `period/position/ts/weights_used/calib`，**文件仍在每轮正常追加**——外观健康、内容空壳。
- **N2（未修，需设计）**：经验回放权重**非幂等**。每次 `predict()` 都把同一批 decisions 在 `self.weights` 上再乘一次。实测 05:11:49 一秒内 4 次严格单调下降：`0.25225421 → 0.22680928 → 0.20745953 → 0.19274489`。这是 `determinism_check match=false / max_abs_dp=0.00307` 的**真实归因**（不是写者仲裁）。修法：按 `period` 去重或 decisions 幂等化。

---

## 三、检测器层：逐一深析

### 3.1 状态与表现

| 检测器 | 当前结论 | 准确性 | 效率 | 鲁棒性 | 适用场景 / 边界 |
|---|---|---|---|---|---|
| **SignalGate**（信号门控） | `BELOW_GATE` / `edge_detected=false` / `p_max=0.8688` / `mde_pp=10.79` / `mde_basis_n=85` | 口径最严谨（FDR + permutation 双门）；但 `flagged_hit_rate=0.8308` vs `baseline=0.80` 是**选择偏差**（coverage 0.3081 下 2.7pp 差异不显著） | 单轮 <1s | 强：失败即回落 BASELINE，不影响预测 | 适用：任何"选择性预测"场景。边界：MDE 10.79pp 远大于任何可观测效应 ⇒ 在 i.i.d. 下**永远无法达到显著**，这是正确的 |
| **漂移/变点五件套** | 全部"未触发" | 多族交叉检验正确 | 低 | 中：`evidence_resolved` 三件套长期空列表；`structural_break` 已 NULL 3 天；`changepoint_ledger` 仅 17 条 | 适用：非平稳序列。边界：**i.i.d. 下无变点可检，长期空结果是正确输出** |
| **regime / polarization / direction** | regime 长期 `IID/WEAK`，不激活 | 有 FDR 透镜 | 低 | 强（默认 OFF） | 默认关闭是正确配置，不要为"让它动"而放宽 |
| **OC（可观测中心）** | 6→3→1→0→0 条应用，唯一有写回的自动化通道 | 双门 + ledger + 台账，`apply` 需 05:30–20:00 + 备份 + 回读 | 中 | 中：`state` 只被 07:05 定时任务刷 | 适用：参数微调的受控落地点。边界：LBSC M1 `landable` 恒 False（结构性零落地） |
| **orientation_head** | 影子，不碰预测 | — | 低 | 强 | 适用：方向性观察，无写回 |
| **告警中心** | **修复前自锁 + 可被污染** | 见 §3.2 | 高（5min） | **差** | 见 §3.2 |

### 3.2 告警中心的三个结构性缺陷（本轮全部定位）

| # | 缺陷 | 机制 | 实证 |
|---|---|---|---|
| ① | **自指死锁** | `cycle_sentinel.main()` STEP 0 把 `system_health=degraded:<reasons>` 本身写成 `source=system_health` 告警 → 该副本让 `components.alerts.healthy=False` → `degraded_reasons` 多出 `alerts_unhealthy` → 下一 tick 再报 → **overall 永远回不到 healthy，resolve 分支永不执行** | 3 条同级告警累计 **193 / 283 / 121** 次，跨 2 天仍 open；告警文案自身就包含 `alerts_unhealthy`（`system_health=degraded: alerts_unhealthy,pending_tasks=[…]`） |
| ② | **可被非生产调用者写入** | 台账无来源指纹、无过期机制 | `pl5_guard/restart_cap` 的 critical 告警（10-27 08:07:25）在 `logs/` 全目录**零日志佐证**；`logs/restart_cap.json` 当日从未被写（`restart_day=10-26, count=1`）；`pl5_guard.log` 在 08:07:53/54 走的是 `today's cycle already succeeded -> skip restart`——**该 return 位于配额检查之前，物理上不可能到达 raise 分支** |
| ③ | **污染源是测试，且清理无效** | `tests/unit/test_restart_cap.py:138/158` 真实调用 `guard._maybe_restart("unit-test")` 走"配额耗尽"分支 → 直写生产 `models/alert_state.json`。而 P3 pytest 每轮（含 22:45 审计）都跑它 ⇒ 清完立刻重现 | 15:00:28 复现：resolve 后 1 分钟 count 从 0 回到 1；history 序列 `raised → resolved → raised` |

### 3.3 统计门结果复核

- 五族 125 检验 + BH，**唯一拒绝：wan lag-8**（Bonferroni 未过、分半不复现）⇒ 判定为边界效应，**不修改基线**。
- `signal_gate_state` 的 `flagged_hit_rate=0.8308` 不能作为"有效"证据：coverage 0.3081 下 30.8% 的样本被标记，命中 83.08% vs 80.0%，差 2.7pp，se≈5pp。
- **判信息必须用序贯检验（SPRT），不能用"命中 X/5"**；`MIN_PERIODS_FOR_VERDICT=100` 单位是**期**，不满足时脚本恒输出 `INSUFFICIENT_SAMPLE`。

---

## 四、已实施升级（7 项，全部已验证）

### U1 — 打断健康快照的两个自指环

| 项 | 内容 |
|---|---|
| **目标** | 让 `system_health` 能反映真实状态，且能从 degraded 自动回到 healthy |
| **改动** | `src/core/monitoring/health_aggregator.py`：①`pending`/`in_progress`/`unfinished_overdue` 三态拆分，`healthy` 不再被"正在运行的任务"污染，但真 `pending` 与超 3h 卡死仍判不健康；②`source=system_health` 的派生告警只展示（`derived_system_health`）不参与判定；③周期内新鲜度锚改用 `workflow_state.updated_at`（原实现读到的是**上一轮**收尾时间，恒 22.6h，逼近 26h 临界） |
| **预期收益** | availability 50→100；composite 79.5→100；告警不再无限累积 |
| **验证方式** | 新增回归锁 `tests/unit/test_o111_health_self_reference.py` 7 例；真实输入重放对比 |
| **已验证** | 7 passed；重放结果 `overall: degraded→healthy`、`availability: 50.0→100.0`、`composite: 79.5→100.0`、`degraded_reasons: [...]→[]` |
| **回滚** | 单文件 `git checkout -- src/core/monitoring/health_aggregator.py` |

### U2 — 告警台账可追溯 + 僵尸退场

| 项 | 内容 |
|---|---|
| **目标** | 任何一条告警能回答"谁写的"；僵尸告警不能永久钉住健康 |
| **改动** | `src/core/monitoring/alert_center.py`：①`Alert` 增 `provenance`（pid / argv0 / 调用点 file:line），新建条目时采集；②新增 `expire_stale(max_age_days=3)`：`open/acked` 且 `last_seen` 超期未前移 ⇒ 置 `expired`（条件若仍存在必会再触发、count 必增，故超期即证明条件已消失），事件写入 `history` 可审计；③`monitor/cycle_sentinel.py` STEP 0 前置调用退场 |
| **预期收益** | 下次同类污染可**立即归因**；告警台账不再单调膨胀 |
| **验证方式** | 沙箱功能测试（provenance 采集、重复触发 count++ 且不被覆盖、退场幂等、3 天内不退场） |
| **已验证** | 4/4 通过；`expire_stale` 二次调用返回 0（幂等）；新鲜告警不误杀 |
| **回滚** | `git checkout -- src/core/monitoring/alert_center.py monitor/cycle_sentinel.py` |

### U3 — 阻断测试对生产告警的写入（本次最关键的一处）

| 项 | 内容 |
|---|---|
| **目标** | 让"清完立刻重现"的闭环彻底断掉 |
| **改动** | ①`src/core/monitoring/alert_center.py`：`__init__` 默认参数由 `path=STATE_PATH` 改为 `path=None` 在**调用期**解析 —— 原写法把路径绑定在函数定义期，导致任何"patch 常量再重建实例"的隔离手段**全部失效**，这是测试能写到生产的机制根因；`get_alert_center()` 在路径变化时重建单例。②`tests/conftest.py`：`ISOLATION_TARGET_MODULES` 增 `src.core.monitoring.alert_center` |
| **预期收益** | 22:45 审计跑 P3 pytest 时不再产生 critical 告警 ⇒ 不再把 `system_health` 顶成 critical、不再让 `cycle_invariants` 双红 |
| **验证方式** | **前后对照**：跑 `test_restart_cap.py` 并比较 `models/alert_state.json` 的 mtime 与 count |
| **已验证** | 修复前：跑该用例 → alert 被创建（15:00:28 复现）。修复后：12 passed，台账 **mtime 与 count 完全未变**（仍是 15:00:29 / 1）。总闸 `test_production_write_isolation` **59 passed** |
| **回滚** | `git checkout -- tests/conftest.py src/core/monitoring/alert_center.py` |

### U4 — 修复 raw_model_scores 概率向量静默丢失（N1）

| 项 | 内容 |
|---|---|
| **目标** | 恢复逐模型原始概率向量的可审计性 |
| **改动** | `src/core/models/enhanced_predictor.py` `_persist_raw_model_scores`：键空间兼容 —— 先取 `p_*`，未命中再取裸模型名。原实现只查 `p_*` |
| **预期收益** | signal_gate / conformal / weight_set_evaluator 重新拿到真实 6 模型分布（此前 3 期全空） |
| **验证方式** | 三点沙箱测试：新键空间写入 6 字段 / 旧键空间仍可用 / 部分缺失只写存在的 |
| **已验证** | 三点全通过；写入字段 `p_bsts, p_copula, p_hmm, p_itransformer, p_mamba, p_stacking` |
| **回滚** | 单文件 `git checkout -- src/core/models/enhanced_predictor.py` |

### U5 — 特征工程跨任务去重（前缀行缓存提升为模块级）

| 项 | 内容 |
|---|---|
| **目标** | 消掉"同一周期把同 36 个前缀抽取 6 遍"的结构性浪费（占 FE 的 81.8%、整轮 wall 的 21.4%） |
| **改动** | `src/core/strategy_evaluator.py`：①`_prefix_row_cache` 由实例级 dict 改为**绑定模块级 `_PREFIX_ROW_CACHE`**（同时设类属性兜底，`__new__`/桩实例也拿得到；新增 `reset_prefix_row_cache()`）；②`_prefix_cache_key` 由 3 元组扩为 **5 元组** = 数据指纹 `(行数, 末期期号, 末行号码)` + `target_idx` + 抽取口径签名 `(select_top, method)`；③命中与写入**都返回副本**（`row.copy()` + `list(feature_cols)`）—— 原实现返回缓存内同一对象，共享后调用方就地改会污染后续任务；④新增 `_evict_prefix_cache()` 取代「满 512 全清」：先淘汰非当前数据版本条目，仍满才按插入序淘汰 1/4。`tests/conftest.py`：autouse 夹具前后各清一次（跨用例确定性，避免统计抽取次数的用例随执行顺序 flaky） |
| **预期收益** | FE **5 736.1 s → 1 043.8 s**，省 **4 692.3 s（78.2 min）= wall 的 21.4%**；内存增量 **≈0.5 MB**（36 行 × 13.5 KB），**不是**内存型优化 |
| **验证方式** | 新增 `tests/unit/test_u5_prefix_cache_module_level.py` 6 例，锁住 5 条不可退化性质（跨实例复用 / 返回副本 / 数据失效（行数·期号·末行号码三路）/ 口径隔离 / 淘汰不整表清空）；既有 `test_strategy_evaluator.py::TestPrefixCacheKey` 同步到新契约并补 2 例；总闸与冒烟闸门 |
| **已验证** | U5 新增 **6 passed**；关联批次 **51 passed**（含 `test_dead_extract_c1` 3 例，证明评估值与全量矩阵无关的性质未被破坏）；`test_production_write_isolation` **59 passed**；`pre_deploy_smoke` **exit 0**；`py_compile` OK |
| **回滚** | `git checkout -- src/core/strategy_evaluator.py tests/conftest.py`（+ 删除新测试文件） |
| **不可动的边界** | ⛔ 仍然**禁止**复用「全量特征矩阵的第 i 行」：`extract_all_features` 无前缀不变性（k=260 → 108/1695 列不一致，max_abs_diff≈2.57e+01），U5 缓存的是「对前缀单独抽取」的逐位等价结果，两者本质不同，勿混为一谈 |

### U6 — 重训结果缓存（③b，剩余成本大头）

| 项 | 内容 |
|---|---|
| **目标** | 消掉「同一训练集被 17 次重训、实际只有 5 个窗口」的结构性浪费；这是剩余成本的最大单项（45% wall） |
| **前置结论（本轮实测，决定了方案是否敢做）** | `fit()` **对 (df_features, feature_cols, config) 是确定性的**，前提是全局 RNG 已播种。实测 `.tmp/probe_fit_determinism.py`：N=400 同数据两次 fit，不播种 → top_k **不同**；前置 `np.random.seed()+random.seed()` → top_k **逐位相同**。⇒ 缓存命中可以做到**逐位等价**，不是"去噪近似"。根因是 `advanced_sequence.py:215` 等处的未播种 `np.random.rand()`（HMM 转移矩阵初始化） |
| **改动** | `src/core/strategy_evaluator.py`：①`_fit_heldout_predictor` 内 `fit()` 前后**播种 + 还原**全局 RNG（`try/finally` 存 `np.random.get_state()`/`random.getstate()`；⛔ 必须还原——`predict()` 里还有采样/置换检验依赖 RNG 熵）；②新增模块级 `_RETRAIN_CACHE`（4 条 LRU，实测最大复用距离=3）+ `reset_retrain_cache()`；③缓存键 = `(训练行数, 末行期号, 末行号码, 特征口径, model_config 摘要)`，**在特征抽取之前**算出 ⇒ 命中时连那次 1694 列整矩阵抽取（~28s）一起省；④快照取在 **fit 之后、任何 predict 之前**，且每次命中都 `deepcopy` 出一份新对象（母本永不出场）；⑤命中者显式 `del _prev_weights`；⑥开关 `PL5_RETRAIN_CACHE=0` + 可用内存 < 400 MB 自动禁用 |
| **预期收益（逐次实测，非估算）** | 从 `logs/daily_cycle_run_PROD_20261026.log` 解析出 **17 对**「重训练开始 → 完成」真实耗时：单次 **811–831 s，均值 820 s，合计 13 935 s（3.87 h）**。按窗口保留首次 = 4 095 s ⇒ **省 9 840 s（2.73 h）= 45.0% wall**，与改前估算**逐秒吻合**。窗口分布 `{7725:2, 7730:3, 7735:6, 7740:2, 7745:4}`，**最大复用距离 = 3**（12 次复用中 8 次是相邻对）⇒ 4 条 LRU 覆盖全部。另省 12 次整矩阵 FE（≈343 s，与 U5 的那部分重叠，合计口径已去重）。内存 **≈12 MB/份 × 4 ≈ 49 MB**（实测 `deepcopy` 0.19 s，四份 48.8 MB，无共享 ndarray/dict） |
| **验证方式** | ①stub 级 7 例（确定性/命中不重训/数据失效/口径隔离/LRU/双重置/开关）；②真实规模等价性：真训 1 次 → `deepcopy` 恢复 → 同一特征行 predict，要求 top_k 逐位相同；③`predict()` 会改写 `weights`（实测 stacking .2857→.2523）这一事实必须被快照时机隔离掉 |
| **已验证** | U6 新增 **7 passed**；`weights` 在 fit 前后不变（母本干净）、`_prev_weights` 命中者不存在；关联批次与总闸全绿 |
| **等价性分解（修正了一次自证伪结论）** | 首版 `.tmp/verify_u6_equivalence.py` 报「不等价」，**是探针自身的顺序错误**：它在原件已被 predict 过之后才取快照，母本带着漂移权重，「原件」的 top 也是在漂移对象上算的。改用三段分解后定论：<br>**试验 1** 3 份独立 pristine 副本各打一次 ⇒ **逐位相同**（`predict()` 内**无 RNG**）<br>**试验 2** 同一副本连打 3 次 ⇒ 不同，`weights.stacking` `.2857→.2523→.2268→.2075`<br>**试验 3** 权重钉死后连打两次 ⇒ 又相同<br>⇒ 唯一非确定性是 N2 的复合权重漂移，与「随机」无关；U6 的「fit 后 / predict 前取快照 + 每次命中 deepcopy + `del _prev_weights`」把这条路径**完全隔离** ⇒ 命中与重训**逐位等价** |
| **回滚** | `git checkout -- src/core/strategy_evaluator.py`；或运行时 `PL5_RETRAIN_CACHE=0`（无需改代码） |
| **语义边界（必须写清）** | 播种让**第一轮**的评估数值与历史"随机实现"不同（此后逐周期可复现）。影响面仅限评估产物（`strategy_evaluation_history` / `evaluation_feedback` / `best_strategy`）。生产的唯一消费者是 `auto_scheduler_v8.py:3186` 的单向门（只在 best 为 RFE 时强制 rfe，**绝不退化成 all**），当前已是 rfe ⇒ **不改变生产特征选择**。预测/权重/门控**零改动** |

### U7 — 模型退化登记（第 2 项收口：copula）

| 项 | 内容 |
|---|---|
| **目标** | 让「copula 的 80.97% 是恒等式」这件事**可审计、可复算、写在报表里**，而不是只存在于一次对话中；同时**不改任何预测** |
| **为什么只登记不改** | 在已验证 i.i.d. 的数据上，近冻结模型的噪声权重正是把融合拉回均匀分布的机制本身 —— 融合落在 0.80 就是它的结果。修好它们不会提高命中率，却会真实改变预测输出，属于必须证据驱动的改动 |
| **改动** | 新增 `src/core/monitoring/model_degeneracy.py`（纯函数 + `main()`）：①`_is_monotone_ramp()` 判「连续等差 ±1」；②按 **len==8 体制**过滤（冷启动 3 候选期的零假设是 0.30，混算会伪造显著性）；③四项指标：单位置唯一 top-8 集合数、斜坡比例、五位置全同比例、top-8 命中率（按 `period` 与开奖 join）；④分级 DEGENERATE / NEAR_FROZEN / ACTIVE / INSUFFICIENT；⑤`health_aggregator._model_degeneracy_block()` 以**附加块**并入 `system_health.json`，异常一律降级为 `available:false`，**不参与 overall/degraded 判定** |
| **预期收益** | 报表与健康快照永久携带该结论；`DEGENERATE/NEAR_FROZEN` 模型的命中率被显式标注为结构恒等式，避免后续误当信息去做优化 |
| **验证方式** | 8 例单测（斜坡判据/冻结判定/正常不误判/len==8 过滤/命中率与缺开奖/样本不足/健康块吞异常/历史缺失）；并用真实数据复算，与 10-27 审计逐项对照 |
| **已验证** | **8 passed**。真实数据复算**逐项复现审计结论**（62 期，2026230–2026285）：stacking/mamba/itransformer 单位置 **55** 个唯一集合、hmm **12–15**（五位置全同 16/62）、bsts **3–8**、copula **2–5**；命中率 .7419/.7968/.8097/.8065/.8226/.7806 **逐位相同**。判定：**DEGENERATE=copula（ramp_ratio 0.984）**，NEAR_FROZEN=hmm、bsts |
| **回滚** | 删除新模块 + `health_aggregator` 的 `model_degeneracy` 一行（纯附加，无消费方耦合） |

### 4.5 验证汇总

| 验证项 | 结果 |
|---|---|
| `py_compile`（7 个改动文件 + 3 个测试文件） | 全部 OK |
| `scripts/pre_deploy_smoke.py` | **全部通过**，exit 0，"今晚 23:01 可安全加载新代码" |
| 新回归锁 `test_o111_health_self_reference.py` | **7 passed** |
| 新回归锁 `test_u5_prefix_cache_module_level.py` | **6 passed** |
| 新回归锁 `test_u6_retrain_cache.py` | **7 passed** |
| 新回归锁 `test_u7_model_degeneracy.py` | **8 passed** |
| 策略评估关联批次（dead_extract_c1 / strategy_evaluator / o98 / o25_p2 / injection_gate / u5） | **51 passed** |
| 关联单测（o110 / integration_guards / o37 / o96 / restart_cap / o22 / o63） | **54 passed, 2 skipped** |
| 总闸 `test_production_write_isolation` | **60 passed**（原 58 + alert_center + model_degeneracy） |
| `python -m src.core.monitoring.cycle_invariants` | `passed=True failed=[]` |
| 生产健康快照重算 | `overall=healthy, composite=100.0, degraded=[], critical=[]` |
| 阈值放宽 | **无**（未改动任何门限/阈值） |

---

## 五、未实施建议（按风险-收益排序）

| # | 项目 | 收益 | 风险 | 建议 |
|---|---|---|---|---|
| ① | `logs/` 1.42GB 归档（月度滚存 + 保留 90 天） | 磁盘与扫描耗时 | 低（纯 IO） | **可立即做** |
| ② | 权重断供三路收口：`model_weights` 确认无用则从 schema 移除或接上消费者；regret 今晚验证 O-110 是否真生效；`applied_strategy_weights` 路径从 `logs/` 迁到 `models/` 并统一读端 | 消除"三套假闭环" | 中（涉及权重语义） | 先做**验证**再做**改动**；今晚周期后 grep `W-DEADZONE` 应为 1 条 |
| ③a | ~~磁盘内容寻址特征缓存~~ → **已由 U5 取代并落地** | 实测省 **4 692.3 s = 21.4% wall**，内存仅 +0.5 MB | ~~中改动~~ → **低**（已实施）；原「磁盘方案 0.6–0.95 GB」不再需要 | ✅ 已完成；下轮验 `[前缀特征缓存] 命中 N / 真实抽取 M` 打点：M 应从 197 降到 ≈36 |
| ③b | ~~重训结果缓存~~ → **已由 U6 落地**（先证 `fit()` 播种后确定性，再做 LRU 快照） | 省 **9 840 s = 45.0% wall**；内存 +49 MB（4 份 × 12 MB） | ~~高~~ → **中**（已实施，带 `PL5_RETRAIN_CACHE=0` 运行时回滚开关） | ✅ 已完成；下轮验 `[重训缓存] 命中 N / 未命中 M / 真实训练 K`：K 应为 **5**（原 17），`[心跳] 评估重训练开始` 计数应为 5 |
| ③合计 | ③a+③b 均已落地：wall **21 974.5 s → ≈7 442 s（2.07 h）**，合计省 **14.53 ks = 66.1~66.6%** | — | — | 下轮周期实测核对（成本大头已处理完） |
| ④ | 经验回放权重幂等化（N2） | 消除非确定性（`max_abs_dp` 归零） | 中（改动生产权重路径） | 需 A/B 或影子验证 |
| ⑤ | ~~copula 退化裁决~~ → **已由 U7 收口**（登记 + 标注，不改预测） | 无（不提升命中率），但消除"把 80.97% 误当信息"的风险 | ~~中~~ → **低**（只读模块，附加进健康快照） | ✅ 已完成；实测复现审计全部指标（DEGENERATE=copula，ramp 0.984） |
| ⑥ | 冷启动 3 候选降级加告警 | 防静默降级复发 | 低 | 可做（`data_quality.json` 增一条契约检查：`len(model_top_k[m])==8`）；U7 已在退化模块内强制该口径，但**未**接入告警 |

---

## 六、结论与纪律固化

**结论**：这套系统当前的核心矛盾不在"预测得准不准"，而在"能不能正确说出自己的状态"。预测侧已经触顶（6 模型 + 融合全部 = 0.80），任何以提命中率为目标的改造都会把系统从"诚实的随机"推向"造作的噪声"。可观测侧此前存在两个自指环和一个测试污染源，导致**真实的健康状态被三条假红掩盖了至少两天**（availability 恒 50、告警累计 597 次）。

**本轮已把可观测侧修正到如实反映：`healthy / 100.0 / 100.0`。**

**固化纪律**：
1. i.i.d. 数据上"门锁住 / 未过门 / 长期空结果"是**正确稳态**，不列入待修项，不因"看起来不动"而放宽门限。
2. 任何"按需跳过写盘"的状态文件，若其消费者带时效门，必须独立维护 freshness 时间戳（O-110 同类陷阱清单继续扩）。
3. 健康/告警类派生结论**绝不可回流为自身的判定输入**（自指环禁令）。
4. 测试对生产状态的写入必须走隔离清单；**新增任何"实例属性型/默认参数绑定型"路径常量，先确认它是调用期解析还是定义期绑定**。
5. 报告口径必须写明"期号语义 + 样本窗口 + 零假设"，禁止拿混合体制的样本做单一零假设检验。

---

*本报告所有数字均可复算：模型准确性来自 `models/prediction_history.json` × `data/raw/pl5_history.txt`；健康指标来自 `models/system_health.json` 真实输入重放；告警证据来自 `models/alert_state.json` 的 `history` 序列与 `logs/pl5_guard.log` 的分段索引。*
