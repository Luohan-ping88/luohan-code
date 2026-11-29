# OC「可决策」子模型 · 决策菜单

> 需求原文：「请为"可观测中心"主模型加入"可决策"子模型，为智能自学习提供侧供支持，以纠正方向逻辑和自监督学习的支持。」
> 性质：**架构级需求，触及主链学习契约**。本文档只呈报事实与方案菜单，**未动任何生产代码**，待客户拍板后实施。
> 取证时点：2026-10-19（本轮全部结论均经 `file:line` 实测，非转引）。

---

## 📌 实施状态（2026-10-19 09:05 更新）

客户已指令「整合今日问题与优化建议，进行一次性全面修复」。**安全部分已实施完毕**（详见
`comprehensive-fix-oc-decision-core-2026-10-19.md`）：

| 项 | 状态 |
|---|---|
| A1/A2 OC Decision Core（artifact + 证据聚合 + admission 对照） | ✅ 已实施（新文件，纯影子） |
| A3 越狱层（4 站点 observe 开 / **apply 关** + 假设池） | ✅ 已实施 |
| A4 大范围探索引擎（三维搜索 + 元层评分黑名单闸门） | ✅ 已实施（仅 OC 离线层） |
| R2 调度贯通（`oc_decision.enabled` 配置门 + 离线入口） | ✅ 脚手架已留（默认 false，主链 sweep 待并行会话提交后接） |
| 硬边界（direction_cards 零写回 / 无 gate_verdict / OC_APPLY_ENABLED / 禁预测指标） | ✅ 全部代码级落地 + 回归锁 |
| 三件套（编译 / pre_deploy_smoke exit 0 / 123 passed / 生产零写入） | ✅ 全过 |
| R1/R3 主链贯通接线 | ⏸ 延后（并行会话正编辑 `auto_scheduler_v8.py`，避冲突） |
| 方案 B（准入门升 L1） | ⏸ M2（须客户授权 + baseline 修复 + 影子对照） |

**以下决策点（D1–D14）仍待客户正式拍板**——已实施部分是「安全面」，D8–D14 越界部分未动。

---

## 0. 结论先行

| # | 实测结论 | 证据 |
|---|---|---|
| C1 | OC 当前是**纯可观测层**，其"决策"只到一张**从未被创建的审计账本** | `logs/oc_promotion_ledger.jsonl` 不存在；`oc_control.py:140 OC_APPLY_ENABLED=False`；`pre_deploy_smoke.py:186-208` 四条断言锁死（含"不得留下台账"） |
| C2 | 该账本**零消费者**——没有任何代码读取它；读者仅 3 处非消费性存在性检查 | `grep -rn oc_promotion_ledger` 全仓 |
| C3 | **OC 根本没有每日自动运行入口**——`scheduled tasks` 清单无 OC，仅 `scripts/build_observability_center.py` 手动跑 | Cody §2 实测 |
| C4 | 「方向逻辑」是一条**四段全空转的管道**，自上线零次闭环 | 见 §2 因果链 |
| C5 | 12 条学习决策通道中，真正改动生产预测数值的只有 2 条（experience_replay + **regret**），2 条在跑但恒不改动，8 条 OFF/空转/零触发 | 见 §3 基线表 |
| C6 | **regret 已在暗处真实改变生产融合权重**（hmm/copula 权重较默认 +87%/+88%），而其 docstring 声称「纯观测零行为改动」——描述失实 | `enhanced_predictor.py:2246-2263` docstring vs `logs/regret_weights.json` 实测，见 §3.5 |
| C7 | `soft_bias_enabled=true` 是**唯一开启的、尚未生效的执行通道**——一旦新子模型产出 EDGE_DETECTED 卡，软偏置**立即真实生效于生产预测** | `config/scheduler_config_v8.json` direction_guidance；`guidance_bridge.py:452-481`；`enhanced_predictor.py:2485-2487` |
| C8 | 该通道一旦生效，会**旁路 regret/regime/experience_replay 等全部动态权重叠加**（显式传参即跳过），且其 baseline 是 `DEFAULT_MODEL_WEIGHTS` 而非 regret 权重 ⇒ **regret 的学习成果会被抹掉** | `enhanced_predictor.py:2485-2487` `if model_weights is None:` 守卫 + `guidance_bridge.py:474` `bw = baseline_weights or DEFAULT_MODEL_WEIGHTS` |

**因此：「可决策子模型」的正确定位是"决策证据与裁决对照的生产者"，而不是"第 9 条执行通道"。**

> 另需客户注意：本文档呈报期间**未修改任何生产代码**；两处纯注释级修正建议（§3.5 regret docstring 失实、§8 子代理订正）已列入决策点 D6，待拍板。

---

## 1. 需求解构

用户原话含三个可执行子目标：

| 子目标 | 解读 | 对应方案 |
|---|---|---|
| ① 为 OC 加入「可决策」子模型 | 新增一个 decision 面，把 OC 已聚合的多源证据转成结构化决策 artifact | 方案 A（主体） |
| ② 为智能自学习提供**侧供**支持 | 侧供 = lateral supply，即"供给"而非"裁决"；供给对象是自学习的方向逻辑与自监督原语 | 方案 A（artifact 作为侧供面） |
| ③ 纠正方向逻辑 + 支持自监督学习 | 修方向逻辑的空转（C4）；给自监督原语（orientation_head/regret/super_learning/signal_gate）提供可观测的效果面 | 方案 A（证据面）+ 方案 B（M2 才动执行） |

---

## 2. 根因：方向逻辑四段全空转（C4 展开）

```
① 产卡    self_learning.py:2136 produce_direction_cards(suggestions)
          → direction_card.py:254 build_card_from_suggestion 硬编码
            gate_verdict=VERDICT_BELOW_GATE / strength=L0_OBSERVE / applied=False
          → :206-209 对升档请求 warning 拒绝（local_state_kinetics 恒 L0）
          → card_ledger 落盘
          实测 logs/direction_cards/20261019.jsonl = JSON 数组 5 条，
          5/5 L0_OBSERVE + BELOW_GATE + applied=False（knob: K1×2/K2/K3/K5）

② 裁决    guidance_bridge.py:697 run_admission_for_cards
          → :729 仅对 strength==L1_SOFT_BIAS 的卡跑 walk-forward 配对 + 族内 FDR + 置换双门
          → 生产零调用点（仅 __all__:909 导出 + oc_effect_data.py:271 注释引用）
          ⇒ 准入闸门从未被调用过一次

③ 消费    guidance_bridge.py:468 _load_cards_by_knob(("K1","K2","K3"))
          → :247 只筛 normalize_verdict(gate_verdict)==VERDICT_EDGE
          → :452-481 soft_bias_for_inference / :549-557 apply_training_guidance 恒拿到空 cards
          → 恒返回 (None, None) / 零 applied

④ 记账    guidance_bridge.py:865 _log_bias → logs/guidance/soft_bias_ledger.jsonl
          ⇒ logs/guidance/ 目录不存在 ⇒ 三个台账文件从未创建
```

**这不是 bug，是设计上的诚实 fail-closed**（`direction_card.py:6` docstring 明言"P0 阶段所有卡恒为 L0_OBSERVE 强度档、BELOW_GATE 闸门（诚实报告）"）。但它意味着：**方向逻辑目前没有任何机制把外部证据转化为门裁决输入**——卡生产时只带 suggestion 自身证据，不接入 OC 已聚合的跨子系统证据（signal_gate / changepoint / shadow / rechecks）。这正是客户所说"纠正方向逻辑"的真实缺口。

---

## 3. 生产学习决策通道基线（C5 展开，2026-10-19 实测）

| # | 通道 | 落地点 | 当前开关/状态 | 是否真实生效 |
|---|---|---|---|---|
| 1 | experience_replay | `logs/experience_replay_policy.json` → `enhanced_predictor.py:2330+` 第 4 步 | 无条件 REAL | **✅ 生效**（无条件通道） |
| 2 | applied_strategy_weights（经验再平衡） | 写 `self_learning.py:4772-4783` → 读 `enhanced_predictor.py:2300` | 文件在（2026-09-08 写，6 维权重），但 `logs/phase2_ab_experiment.json` 不存在 ⇒ `_phase2_ab_active()` False | ❌ 不生效 |
| 3 | regret（在线遗憾权重） | `logs/regret_weights.json` → `enhanced_predictor.py:2259-2263` | **regret_apply=true + regret_enabled=true + 文件在（6 键完整）** | **✅ 真实生效** ⚠️ 见 §3.5 |
| 4 | regime | `models/regime_exploiter_state.json` | regime_apply=true 但 `active: false`（D2 drift FDR 0/45 未过门，D5 休眠） | ❌ 不生效 |
| 5 | orientation_head | `auto_scheduler_v8.py:5126-5134` 影子 + `:6092-6118` apply | **enabled=true + apply_weight=0.0** ⇒ 真影子运行（主链日志 4 处痕迹） | ⚠️ **影子产出真实在跑**（写 `logs/shadow/orientation_head/` + observations.jsonl），但不改预测 |
| 6 | 方向逻辑·推理侧软偏置 | `guidance_bridge.py:452` → predict 显式传参 | **soft_bias_enabled=true** 但恒无 EDGE 卡 | ❌ 空转 |
| 7 | 方向逻辑·训练侧 K5 | `guidance_bridge.py:549` | k5_training_enabled=false | ❌ OFF |
| 8 | LBSC 侧边界供给 | `supply_controller.py`（任务 19 `lateral_supply`） | enabled=false + mode=shadow + `landing_allowed` 三模式恒 False | ❌ 结构性零落地 |
| 9 | signal_gate sweep | `auto_scheduler_v8.py:606-616` 插入主链（任务 16） | **enabled=true** ⇒ sweep 在跑（主链日志 30 处痕迹），`signal_gate_state.json` updated_at=2026-10-19T06:15:55 verdict=BELOW_GATE | ⚠️ **产出真实在跑**，但裁决恒 BELOW_GATE（i.i.d. 无信号） |
| 10 | OC apply | `oc_control.py:676` → `logs/oc_promotion_ledger.jsonl` | OC_APPLY_ENABLED=False + 账本从未创建 | ❌ 零触发 |
| 11 | OC 批处理本身 | `scripts/build_observability_center.py` | **无每日自动运行入口**（scheduled tasks 清单无 OC） | ❌ 仅手动 |
| 12 | super_learning | `auto_scheduler_v8.py:3194` evaluate | auto_apply=false；drift 真源 `structural_break_state.json` 映射 {stable/moderate/severe} | ❌ 只产 action 不落地（docstring 自认"死建议"） |

**读数：12 条学习决策通道中，真正改动生产预测数值的有 2 条（experience_replay + regret），2 条真实在跑但恒不改动（orientation_head 影子、signal_gate sweep），其余 8 条为 OFF/空转/零触发。** 客户要补的不是执行能力，是**让空转的通道变成"可观测、可裁决、可人工拍板"**。

---

## 3.5 本轮最重要发现：regret 通道在暗处真实改变生产权重，且其 docstring 声称"零行为改动"

`enhanced_predictor.py:2246-2263` `_apply_dynamic_weights_if_enabled()` 的 docstring 写道：

> 「稳态(i.i.d. 无信号)下 regret/regime 状态文件为空或处于 IID 态，权重 == 默认 6 键，融合与改造前完全等价(经验权重与默认权重在稳态下等价, **纯观测零行为改动**)」

**实测与该声称矛盾**（`logs/regret_weights.json`，updated_at 2026-10-13T23:20:40）：

| 模型 | DEFAULT_MODEL_WEIGHTS | regret 实际权重 | 偏离 |
|---|---|---|---|
| stacking | 0.280000 | 0.247437 | **−11.6%** |
| hmm | 0.080000 | 0.150186 | **+87.7%** |
| copula | 0.080000 | 0.150660 | **+88.3%** |
| bsts | 0.140000 | 0.100279 | −28.4% |
| mamba | 0.160000 | 0.150732 | −5.8% |
| itransformer | 0.260000 | 0.200706 | −22.8% |

调用链：`:2488` predict 内 `if model_weights is None:` → `_apply_dynamic_weights_if_enabled()` → `:2259 cfg.get("regret_apply")`（实为 True）→ `load_regret(apply=True)` 6 键完整 → `:2263 self.weights = rw` ⇒ **每期 predict 的融合权重已被 regret 覆盖，hmm/copula 权重接近翻倍**。

**这对客户需求的影响是决定性的**：
- 系统里已经有一条**在暗处改变生产权重的通道**，而它的文档声称"零行为改动"；
- 在开任何新执行通道（方案 B）之前，**第一优先级是把这条已在生效的通道纳入可观测**；
- 这也修正了"系统只有 1 条通道生效"的旧认知——真实是 2 条，且第二条的文档描述失实。

> 附带订正（子代理结论复核）：`regime_apply=true` 同为真，但 `models/regime_exploiter_state.json` 的 `active: false`（D2 drift FDR 0/45 未过门）⇒ regime 实际不生效，仅 regret 生效。

---

## 3.6 策略调整：OC 主模型的 i.i.d. 豁免与「越狱」学习（客户 2026-10-19 指令）

**客户指令原文**：「可观测中心」主模型不受 i.i.d. 约束影响，需完全具备「越狱」学习方式。

### 3.6.1 指令的技术正确性（有代码内证，非比喻）

「i.i.d. 锁住的是**预测类改动**，不是元层学习」——这一判断在代码中有精确内证（`src/core/self_learn_guidance/noninferiority_gate.py:1-30` docstring）：

> 排列五在全部零假设检验中未显出可拒绝的证据（7728 期，卡方/自相关/跨位相关），因此**任何预测类改动的真效应恒为 0**。在真效应 ≡ 0 的前提下：优效假设（μ>0）恒不为真 ⇒ 门的合法产出只有 **α 比例的假阳**；治理型规则（漂移窗口冻结/样本降权/归因屏蔽）**不产生预测增益**，其价值是「不使基线变差」。用优效门裁决它们 = **结构性死门**。

由此推出三层区分：

| 层 | 学习对象 | 真效应 | 适用判据 |
|---|---|---|---|
| 预测模型（6 模型） | 开奖号码序列（i.i.d.） | 恒 0（数学上限 Top-8≈0.80） | superiority 门（结构性死门，诚实报告无信号） |
| **OC 主模型（新定位）** | **系统自身行为轨迹**（非 i.i.d.，有真实状态结构） | **不恒 0**（模型退化/配置漂移/门控失效/通道空转都是真实可检测事件） | **非劣效 + 描述性学习** |

**OC 学的是元层，元层数据不是 i.i.d. 的**——905 行 observations + 212 行 oc_bus 事件 + 影子层语料 + 各子系统 state 构成的行为轨迹，有真实的时间依赖与状态结构。客户指令成立。

### 3.6.2 「越狱」的现成基础设施（已建成，从未启用）

系统内**已经有一套专为「记录被否决提案并事后裁决」而建的影子赛道设施**，设计哲学与「越狱」完全一致，但 `config/shadow_gate_config.json` **不存在 ⇒ 全站点默认 OFF，自建成起零调用**：

| 组件 | 能力 | 状态 |
|---|---|---|
| `shadow_gate_registry.py` | 4 站点总闸：`direction_arbiter_d2` / `regime_exploiter_d5` / `signal_gate` / `experiment_runner` | 全 OFF（config 缺失） |
| `shadow_track_adapters.py:shadow_propose` | **在 gate 判定「该信号要被否决」时记录这个被否决的提案** | 已挂钩，零触发 |
| `shadow_track_adapters.py:shadow_record_outcome` | 开奖后按命中定义抽 hit，追加赛道并触发裁决 | 已挂钩，零触发 |
| `shadow_track_adjudicator.py` | 组序贯裁决（PROMOTE/DEMOTE/CONTINUE）+ α 随并发赛道数 M 收紧（M=1→0.05 / M=2→0.025 / M≥5→0.01）+ M>5 时 BH 校正 | 零调用 |
| `is_shadow_enabled` / `is_shadow_apply_enabled` | **observe / apply 双开关分离**：「即便存在 PROMOTE 证据，未显式 enable_apply 也绝不改生产行为」 | 双 OFF |
| `noninferiority_gate.py:adjudicate_non_inferiority` | 治理类主张的非劣效判据（真效应=0 时门**数理可达**，误判率=α 可测） | **生产零调用** |
| `noninferiority_gate.py:calibrate_gate_null` | 闸门自校准诊断（gate_health ∈ structurally_unreachable / anti_conservative / conservative / calibrated） | 仅注释引用 |
| `oc_trajectory.py:build_trajectory` | 元层语料聚合（observations 按 period 归组 + 档案覆盖三态） | 已在产 |

### 3.6.3 「越狱」的三层边界（本策略调整的核心，须客户确认）

| 层 | 约束域 | 越狱内容 |
|---|---|---|
| **L1 自由学习层** | **无 i.i.d. 约束、无 superiority 门、无预注册** | 记录被否决提案、跨子系统关联搜索、反事实推断、自主探索、开放假设空间 |
| **L2 决策 artifact 层** | 有结构 + 可追溯 + 非劣效判据 + 组序贯裁决 | OcDecision artifact、假设池、admission 对照 |
| **L3 生产输出层** | **不越狱**：ADR-05 唯一写回点 / `OC_APPLY_ENABLED=False` / signal_gate 双门 / 人工拍板 | 候选池 → 人工 → （M2）既有闸门 |

**核心原则：越狱学在 L1，守门用在 L3。** 学习自由，输出守门。

### 3.6.4 不可越狱的诚实边界（必须明确，否则不拍板）

**OC 越狱学习的成果不能直接变成「预测增益」**：
- OC 学的是系统行为 ⇒ 其价值在「让系统更健康 / 更少空转 / 更可观测」，**不在「提高中奖率」**；
- OC 的学习成果若作用于生产，只能走「治理类」（非劣效）路径，**不能走「预测类」（优效）路径宣称增益**；
- 假设池中每条假设须**自标注 claim_type**（`superiority` / `non_inferiority`），前者仍走既有 `adjudicate`（真效应=0 时结构性死门，诚实报告），后者走 `adjudicate_non_inferiority`。

一句话：**OC 可以越狱地学「如何让系统更好」，不能越狱地宣称「我们能预测开奖」。**

---

## 3.7 策略调整：OC 的大范围探索 → 长期实战 → 收敛（客户 2026-10-19 指令）

**客户指令原文**：「可观测中心」需先做大范围训练参数、学习率、逻辑组合电路，再经过长期实战，逐步完善收敛到更佳策略组合。

### 3.7.1 指令的技术内涵：explore → validate → converge

这是一个经典的三阶段策略，与系统当前「exploit 优先」的哲学正好互补：

| 阶段 | 客户原话 | 技术动作 | 当前系统的对应物 |
|---|---|---|---|
| **① 大范围探索** | 大范围训练参数、学习率、逻辑组合电路 | 在**三维搜索空间**中广采样，不求最优，求覆盖 | `hyperparam_tuner.py` 已存在但**空间被收紧 + 自适应收窄**（exploit 型） |
| **② 长期实战** | 经过长期实战 | 每个候选在多周期影子层并行运行，积累长期战绩 | 影子赛道（4 站点，全 OFF）+ `experience_replay` Wilson 下界 |
| **③ 收敛** | 逐步完善收敛到更佳策略组合 | 按长期战绩排序，经闸门晋升，收敛到更佳组合 | `compute_quota.allocate_quota` + 组序贯裁决 |

### 3.7.2 三维搜索空间（「大范围」的精确含义）

| 维度 | 当前状态（实测） | 大范围探索的定义 |
|---|---|---|
| **训练参数** | `best_hyperparams.json` 实况：n_estimators [100,150,200]、max_depth [4,6,8]、learning_rate [0.056,0.08]、reg_alpha [0.35,0.5,0.7] —— **极窄邻域**（2026-07-13 OOM 后收紧 + 自适应收窄） | 放宽到静态空间之外（含正则化两极 + subsample/colsample 全网格），**但仅在 OC 离线层跑** |
| **学习率** | `adaptive_lr_state.json` 单点推荐（base_lr + schedule_type，按 oof_val_score/train_val_gap 反馈） | base_lr × schedule_type 的**网格**，按 genome 分档长期对照 |
| **逻辑组合电路** | `decision_router.py` 已建成 5-way 路由（fallback/observe/gray/review/apply）但**未接线**（09-19 回测 AUC≈0.5 平坦，与 i.i.d. 一致）；`self_learn_loop/` 12 个模块是 M2 脚手架 | **这是全新维度**：把「哪些 gate 接哪些 coordinator、knob 组合、路由优先序」定义为可搜索的拓扑变体 |

### 3.7.3 关键设计决策：大范围探索**不能**在生产训练路径跑

这是本策略的生死线，理由是三条硬约束（全部实测）：

1. **内存**：本机仅 7907MB，2026-07-13 曾因 HPO 选 n_estimators=400 + 外来进程争内存导致流水线被误杀 ⇒ `hyperparam_tuner.py:60-66` 刻意收紧上限（n_estimators≤200 生产≤100、max_depth≤8 生产≤4、num_leaves≤31）。
2. **时间**：生产 HPO 已有 15min 硬预算（`hyperparam_tuner.py:299/340`），周期总长 5h45m；大范围网格会轻易超预算。
3. **职责**：生产训练路径的哲学是「exploit 收窄 + 内存安全」，与「大范围 explore」本质冲突。

**⇒ 正确分工：生产 HPO 继续收窄（exploit），OC 承担大范围探索（explore），两者经候选池衔接。** OC 的离线层不受生产内存/时间预算约束（可调度到低负载窗口，如 21:55 PreLaunch_FreeMemory 之后、审计门开启前的空档）。

### 3.7.4 三阶段落地设计

```
① 大范围探索（OC 离线层，L1 越狱域）
   三维空间：训练参数网格 × 学习率网格 × 逻辑拓扑变体
   → 采样产出「策略基因组」（strategy genome）候选池
   → 每条 genome 带：参数集 / LR 档 / 拓扑描述 / 元层假设 / claim_type 自标注

② 长期实战（影子层并行，L2）
   每条 genome 在影子层与生产并行运行（不接生产预测）
   → 每周期积累：系统健康度指标（空转率/闸门健康/协调时延/降级次数）
   → experience_replay Wilson 下界 + 影子赛道组序贯裁决（α 随并发 M 收紧）
   → 明确不用预测增益评分（i.i.d. 诚实纪律，§3.6.4）

③ 收敛（L3 守门）
   按长期系统健康度排序 → 前 N 名进候选池 → 人工拍板
   → 晋升仅经既有闸门（ADR-05 / OC_APPLY_ENABLED / signal_gate 双门）
   → 收敛产物 = 「更佳策略组合」（genome 档案 + 其长期战绩证据）
```

### 3.7.5 与既有设施的对齐（不新造机制）

| 客户要的 | 既有设施 | 差距 |
|---|---|---|
| 大范围训练参数 | `hyperparam_tuner.py`（`_STATIC_SEARCH_SPACE` + 随机搜索 + TimeSeriesSplit CV） | 需新增「大范围模式」开关：放宽空间 + 改在 OC 离线层跑（生产模式不变） |
| 学习率网格 | `adaptive_lr_state.json` 反馈闭环 | 需把单点推荐扩展为按 genome 分档的网格对照 |
| 逻辑组合电路 | `decision_router.py`（5-way 纯函数路由，已建成未接线）+ `self_learn_loop/` 12 模块 | 需把「路由拓扑」提升为 genome 的一个维度；**接线仍守 M2 评审**（AUC≈0.5 说明其对预测无增益，但对系统协调可能有价值） |
| 长期实战 | 影子赛道 4 站点（全 OFF）+ `experience_replay` Wilson + 组序贯裁决 | 需启用 observe 开关（apply 保持 OFF） |
| 收敛 | `compute_quota.allocate_quota` + `apply_fdr_grouped` | 需接入 genome 长期战绩排序 |

### 3.7.6 收敛判据（必须用系统健康度，不能用预测增益）

genome 的评分函数只能包含**元层指标**：

| 指标 | 来源 | 含义 |
|---|---|---|
| 通道空转率 | `collect_learning_actuators` + 方向卡台账 | 多少学习通道处于空转（越少越好） |
| 闸门健康度 | `noninferiority_gate.calibrate_gate_null` 的 `gate_health` | 门是否 calibrated（非结构性死门） |
| 协调时延 | `oc_bus_runtime.jsonl` span duration_ms | 统一契约协调开销 |
| 降级/失败率 | `oc_runtime_degraded.log` + span ok=False 计数 | 系统稳健性 |
| 被否决提案的后续战绩 | 影子赛道 PROMOTE/DEMOTE 统计 | 越狱学习的长期价值 |

**明令禁止**：把「Top-8 命中率」之类预测指标纳入 genome 评分——那会直接把 i.i.d. 无信号的事实伪装成学习信号（§3.6.4 纪律）。

---

## 4. 方案菜单

### 方案 A（升级为 A+）：OC Decision Core + 越狱学习层 + 大范围探索引擎

**形态**：新增 `src/core/observability/oc_decision.py`，把 OC 已聚合的多源证据 + 当日方向卡候选 → 聚合成结构化 `OcDecision` artifact；并新增 L1 自由学习层承载「越狱」能力与大范围探索引擎（§3.7）。

**探索引擎（ExplorationEngine）职责**：在 OC 离线层运行三维搜索（训练参数 × 学习率 × 逻辑拓扑），产出「策略基因组」候选池；每条 genome 带元层健康度评分与 `claim_type` 自标注。**不接生产训练路径，不改生产 HPO 的收窄模式。**

**OcDecision artifact 字段设计**：

| 字段 | 含义 | 为什么需要 |
|---|---|---|
| `decision_id` / `created_at` | 决策身份 | 台账可追溯 |
| `knob` / `direction` | 候选旋钮（K1~K5）与方向 | 与 DirectionCard 对齐 |
| `oc_evidence.sources_supporting` / `sources_contradicting` / `n_sources` | OC 侧多源一致性计数 | 「侧供」的实体：把 signal_gate / changepoint / shadow / observations / rechecks 的**一致性**量化 |
| `oc_evidence.signal_gate_state` / `changepoint_state` | 两个关键子系统快照摘要 | 复用 `oc_state.py` 既有聚合 |
| `suggested_strength` | OC 侧建议强度档（L0/L1/L2） | 仅**建议**，非裁决 |
| `suggested_verdict` | OC 侧建议门裁决 | 仅**建议**；最终 `gate_verdict` 仍只能由 `run_admission_for_cards` 的 signal_gate 产出 |
| `admission` | **离线准入对照结果**（真实跑 `run_admission_for_cards` 的 verdict + evidence） | 让"OC 建议"与"真实门裁决"可并排比对，这是"可决策"的核心价值 |
| `confidence` | 置信度分级（由 n_sources / supporting 比例闭式给出） | 人工优先级排序 |
| `self_supervision_hint` | 哪个自监督原语可观测该 knob 的效果（orientation_head / regret / experience_replay / super_learning） | 「支持自监督学习」：给效果观测做路由，**不启用任何原语** |
| `rollback_token` | 回滚令牌（复用 DirectionCard 同款） | 与既有回滚范式一致 |

**落点**：
- `logs/oc_decisions/<date>.jsonl`（每日 artifact 台账，append）
- `models/observability_center_decisions.json`（latest 汇总，原子写，复用 `oc_state.py:write` 的 atomic_write_json 范式）
- `oc_bus.emit(source="oc_decision", kind="decision_card", ...)`（schema `oc.bus/1.0`）

**接线**：`scripts/build_observability_center.py` 末尾追加一次调用（离线批处理），**不进主链 16 步**；另提供 `scripts/run_oc_decision.py` 独立离线入口（dry-run 默认，`--date` 回溯）。

**L1 越狱学习层的四个能力（对应 §3.6.3，全部复用既有设施，不新造机制）**：

| 能力 | 实现 | 复用的既有设施 | 约束 |
|---|---|---|---|
| ① 否决提案捕获 | 启用 4 站点影子 **observe** 开关（`enable_site(site, persist=True)`），OC 成为被否决提案的学习者 | `shadow_track_adapters.shadow_propose` + `shadow_gate_registry` | **apply 开关保持 OFF**（`is_shadow_apply_enabled` 不动） |
| ② 元层关联搜索 | 在 observations（905 行）+ oc_bus（212 行）+ 影子层语料 + 各 state 上自由搜索跨子系统关联 | `oc_trajectory.build_trajectory` 语料 | 描述性学习，不惧多重比较；**不得据此宣称预测增益** |
| ③ 反事实推断 | 用影子层数据问「如果当时…会怎样」 | 影子层语料 + `oc_trajectory` | 纯离线推断，零生产写入 |
| ④ 假设池（开放空间） | 假设进入开放池，每条带 `claim_type` 自标注 + 元层证据 + 状态机（observing/testing/validated/rejected/parked） | `noninferiority_gate.adjudicate_claim` 按 claim_type 路由 | `superiority` 走既有 `adjudicate`（死门，诚实报告）；`non_inferiority` 走 `adjudicate_non_inferiority`（数理可达） |

**硬边界（不论客户选哪个方案都成立）**：
1. **绝不写 `logs/direction_cards/` 台账的 `gate_verdict`** —— `guidance_bridge.py:196` 铁律"保留原 BELOW_GATE 裁决，绝不伪造 EDGE_DETECTED"。
2. **绝不改** `DEFAULT_MODEL_WEIGHTS` / `applied_strategy_weights.json` / 任何 pkl。
3. **`OC_APPLY_ENABLED` 保持 False**（`pre_deploy_smoke.py:189` 断言锁死）。
4. 新增配置节 `oc_decision.enabled=false` 默认 OFF；`run_oc_decision.py` dry-run 默认零变更。
5. 新路径常量按 `_PATH` 后缀命名并登记 `tests/conftest.py:322 ISOLATION_TARGET_MODULES`（哨兵反射，防测试写生产）。
6. 不自动 commit、不重启 guard/keepalive/schtasks。

**越狱专属硬边界（§3.6.3 L1→L3 不可逾越）**：
7. **影子 observe 可开，apply 绝不开**：`is_shadow_apply_enabled` 恒 False——「即便存在 PROMOTE 证据，未显式 enable_apply 也绝不改生产行为」是既有 warn-only 前置闸，OC 不得绕过。
8. **假设池的 PROMOTE 只进候选池**，供人工拍板；不直接写任何生产决策。
9. **不宣称预测增益**：OC 的越狱产出只允许「让系统更健康/更少空转/更可观测」的主张；`superiority` 类主张仍走既有死门并诚实报告无信号（§3.6.4）。
10. **越狱不改变 i.i.d. 结论本身**：OC 豁免的是「用 superiority 门裁决元层学习」，不是「宣称排列五可预测」。

**工作量**：约 350 行（模块）+ 120 行（脚本）+ 15 用例测试 + conftest 登记。
**风险**：**极低**。纯新增 + 默认 OFF + 离线 + 只读聚合。对生产主链零行为改动（连 import 都不进主链路径）。
**满足度**：①✅ ②✅ ③部分（证据面与对照面有了，但执行链仍未通）。

---

### 方案 B：接进入准闸门（让 L0 卡有路径过 L1 门）—— **M2，须客户显式授权 + 影子对照前置**

**形态**：在 A 的 artifact 基础上，把 OC 证据面接入 `run_admission_for_cards`（作为 `paired_diffs_provider` 的补充证据源或 evaluator 旁路），并给 `produce_direction_cards` 增加"OC 证据充分时升 L1"的配置门控路径。

**这是真正"纠正方向逻辑"的一步**——但它直接触发生效链：

```
OC 建议 L1 + run_admission_for_cards 裁决 EDGE_DETECTED
  → direction_cards 台账出现 EDGE 卡
  → soft_bias_for_inference 拿到卡（soft_bias_enabled 已为 true！）
  → predict 收非 None model_weights
  → enhanced_predictor.py:2485-2487「显式传参即跳过全部动态权重叠加」
  → 旁路 regret（已生效，hmm/copula 权重 +87%/+88%）/ regime / experience_replay
  → 且 compute_biased_weights 的 baseline 是 DEFAULT_MODEL_WEIGHTS，
    不是 regret/applied 权重 ⇒ regret 与 experience_replay 的学习成果被整体抹掉
```

**前置条件（缺一不可）**：
1. **先修 baseline 口径**：让软偏置以当前 applied 权重（regret 覆盖后的 `self.weights`，或 `applied_strategy_weights.json`）为 baseline，而非 `DEFAULT_MODEL_WEIGHTS`——否则启用即回退 regret/experience_replay 的全部学习结论（§3.5 的偏离幅度即为回退幅度）。
2. **影子对照 N 周期**：在 `soft_bias_enabled=false` 下影子跑，统计 EDGE 卡产出率 + walk-forward 配对增益 + L1 距离，与零偏置基线做置换检验。
3. **客户显式授权**改 `direction_card.py:254` 的恒 L0 硬编码（这是 Q3 铁律所在）。
4. 复核 `enhanced_predictor.py:2485-2487` 的旁路语义，决定软偏置是否应该与 experience_replay **叠加**而非旁路。

**风险**：**高**。触及生产预测数值路径；爆炸半径 = 每一期预测。
**满足度**：①✅ ②✅ ③✅（执行链打通）。
**定位**：M2 决策，本文档只立项，不在本轮实施。

---

### 方案 C：最小闭环修复（不新增子模型，只修空转）

**形态**：不新增 OC 子模型，只把 `run_admission_for_cards` 接入每日自学习流程——对当日 L0 卡离线跑一次准入，把真实裁决写回台账。

**风险**：中。改动 `self_learning.py` 主链调用点；但准入本身 fail-closed（产出 BELOW_GATE 则零影响，且当前证据下大概率全 BELOW_GATE）。
**满足度**：①❌（不满足"加入子模型"的显式请求）②❌ ③部分。
**评价**：价值可被方案 A 完全覆盖（A 的 `admission` 字段就是离线准入对照结果，且**不写回生产台账**，比 C 更保守）。**不建议单独做**。

---

## 5. 明确建议

**建议：方案 A+ 先行（含 A3 越狱学习层，分批 A1→A2→A3），B 立项为 M2，C 不做。**

理由：

1. **用户的显式要求是"加入子模型"** ⇒ 必须新增（只有 A 满足），但新增的必须是**生产者**而非**执行者**。
2. **系统最缺的是可观测性而非执行能力**。在 8 条空转/OFF 通道没有任何一条被观测清楚之前，再开一条执行通道（B）是在盲飞。
3. **B 的爆炸半径已被实测证实**（C7/C8）：`soft_bias_enabled=true` 是唯一开启的未生效执行通道，一旦 EDGE 卡出现立即真实生效，且会**旁路 regret 已产生的权重学习成果**（baseline 是 DEFAULT 而非 regret 权重）。这个通道必须在**影子对照 + baseline 口径修复**之后才敢开。
4. **本轮最重要的发现是 regret 已在暗处生效且文档失实（§3.5）**——因此 A 的第一个观测对象不应该是空转的方向逻辑，而是**已经在改生产权重的 regret 与 experience_replay**。先让它们可见，再谈新通道。
5. **「越狱」不需要新造机制，只需要打开已建成的开关**（§3.6.2）：影子赛道 4 站点 + 组序贯裁决 + observe/apply 双开关 + 非劣效判据全部已建成且零调用；`config/shadow_gate_config.json` 不存在 ⇒ 全 OFF。A3 的本质是**启用 observe（绝不启用 apply）+ 让 OC 成为这些设施的学习者**，风险与 A1/A2 同级。
6. **A 天然是 B 的前置**：A 产出的 `admission` 对照字段正是 B 所需的影子证据。先跑 A 数个周期，用数据决定 B 是否值得开。
7. **A 同时满足"支持自监督学习"**：`self_supervision_hint` 字段给 orientation_head / regret / super_learning 的效果观测做路由，不启用任何原语，零风险。
8. **越狱的边界已由三层架构锁定**（§3.6.3）：L1 自由学习（无 i.i.d. 约束）→ L2 决策 artifact（非劣效判据 + 组序贯）→ L3 生产守门（ADR-05 + OC_APPLY_ENABLED + 人工）。越狱学在 L1，守门用在 L3。
9. **「大范围→实战→收敛」的正确落地是 OC 离线层探索 + 影子层实战 + 闸门收敛**（§3.7）：生产 HPO 的收窄模式（07-13 内存教训）**不动**，OC 在离线层跑三维大范围搜索，两条线只经候选池单向衔接。这既满足客户「大范围」的诉求，又不重演 OOM 风险。
10. **收敛判据只能是元层健康度**（§3.7.6）：空转率 / 闸门健康 / 协调时延 / 降级率 / 被否决提案战绩。预测指标（Top-8 命中率）**明令禁止**入 genome 评分——否则 i.i.d. 伯努利噪声会主导收敛方向。

**A 的接线范式（复用既有 task_lateral_supply_sweep，不新造机制）**：

| 维度 | 既有范式 | A 的对应 |
|---|---|---|
| 主链插入 | `auto_scheduler_v8.py:4395-4533` `task_lateral_supply_sweep`：config-gated（`is True` 严格比较）+ 非阻断 + 异常仅告警 | 同款新增 `oc_decision_sweep`，配置节 `oc_decision.enabled=false` |
| 顺序锚点 | `:551-560` `_idx` 定位 `send_report`，`config-gated insert` 范式 | 插在 `signal_gate_sweep` 之后、`send_report` 之前（顺序钉死） |
| 任务注册 | `:4422-4430` 三元组登记 | 同款登记（注意：`custom_tasks` 任务名字面量 16 项，勿漏同步） |
| 落盘 | LBSC 双账本（`card_ledger.py:51-71` SG-02 原子写 / `supply_controller.py:259-265` append） | 复用同款范式写 `logs/oc_decisions/<date>.jsonl` |
| 总线 | `oc_bus.emit` 的 `kind` 是自由字符串，无白名单 | `kind="decision_card"` 即可 |
| OC 状态 | `OcStateBuilder.gates` 是自由 dict，无预注册 schema | `builder.set_gate("oc_decisions", {...})` 即可 |
| 测试隔离 | `tests/conftest.py:311-322` `ISOLATION_TARGET_MODULES`：凡新增 `_PATH` 常量模块必须登记 | 新模块的路径常量必须登记（防测试写生产） |

**建议的实施批次（A 内部再分两批，低风险先做）**：

| 批次 | 内容 | 验收点 |
|---|---|---|
| A1 | `oc_decision.py` 的 artifact 数据结构 + 证据聚合。**首批观测对象 = regret / experience_replay / orientation_head 影子 / signal_gate sweep 这 4 条"在跑"通道**（而非空转的方向逻辑），只读各自 state 文件 + `direction_cards` 台账 | 15 用例 passed；对 20261019.jsonl 的 5 张真实 L0 卡 + regret/experience_replay 实测量跑出 artifact；`pre_deploy_smoke` exit 0 |
| A2 | `admission` 离线对照（调 `run_admission_for_cards`）+ `scripts/run_oc_decision.py` + oc_bus 广播 + conftest 登记 + config-gated sweep 接线 | dry-run 零变更；回溯 `--date 2026-10-19` 产出带 `admission` 的 artifact；`test_production_write_isolation` passed；`oc_decision.enabled=false` 时主链逐位不变（`sweep` 不插入） |
| **A3** | **越狱学习层**：启用 4 站点影子 **observe** 开关（apply 保持 OFF）+ 假设池（开放空间 + `claim_type` 自标注）+ `adjudicate_claim` 路由 + 组序贯裁决消费 | `is_shadow_apply_enabled` 恒 False（断言锁）；假设池产出带 claim_type；`noninferiority_gate` 三个函数首次被生产代码调用（当前零调用）；影子赛道开始积累被否决提案语料；`calibrate_gate_null` 对 4 站点各产出一份 gate_health 基线 |
| **A4** | **大范围探索引擎**（§3.7）：三维搜索空间（训练参数 × 学习率 × 逻辑拓扑）→ 策略基因组候选池 → 元层健康度评分；**仅在 OC 离线层运行**，生产 HPO 收窄模式不变 | 大范围模式开关默认 OFF；genome 评分函数**不含任何预测指标**（断言锁：禁 Top-8 命中率入评分）；回溯跑出 ≥20 条 genome 的健康度分布；`hyperparam_tuner` 生产路径逐位不变（diff 验证） |

---

## 6. 待客户拍板的决策点

| # | 决策点 | 我的建议 | 不拍板的后果 |
|---|---|---|---|
| D1 | 是否按方案 A 实施（A1+A2 两批）？ | **是** | 方向逻辑继续空转，OC 继续无可决策面 |
| D2 | 方案 B 是否立项为 M2（记入 memory，本轮不实施）？ | **是** | B 的风险无登记，未来可能被无意触发 |
| D3 | A 的 `admission` 对照是否允许调 `run_admission_for_cards`（只读卡片对象、不写回生产台账）？ | **允许**（这是 A 的核心价值） | A 退化为纯证据摘要，"可决策"名不副实 |
| D4 | `oc_decision.enabled` 默认值？ | **false**（与 `lateral_supply` 同款 shadow 范式） | 默认开启即违背影子先行纪律 |
| D5 | B 的 baseline 口径修复（软偏置 baseline 从 `DEFAULT_MODEL_WEIGHTS` 改为 regret/applied 权重）是否提前到本轮做？ | **否**，随 B 一并做（单独改它会改变软偏置语义而软偏置尚未启用，属无谓风险） | — |
| D6 | §3.5 的 regret docstring 失实（声称"纯观测零行为改动"但权重已偏离默认 +87%/+88%）是否本轮就修文档，还是连同 A1 的 regret 观测一并处理？ | **本轮只修 docstring**（纯注释改动，零代码风险，`pre_deploy_smoke` 可验）；权重偏离本身是否可接受由 A1 观测数据回答 | 失实文档会持续误导后续所有决策 |
| D7 | A1 首批观测对象是否按我的建议设为「在跑的 4 条通道（regret/experience_replay/orientation_head 影子/signal_gate sweep）」而非空转的方向逻辑？ | **是**（先让已生效的可见，再谈空转的） | A 会重复生产"空转通道清单"，而这正是 OC 的 collect_learning_actuators 已覆盖的面 |
| D8 | 「越狱」三层边界（§3.6.3：L1 自由学习 / L2 决策 artifact / L3 生产守门）是否认可？特别是 **L3 不越狱**（输出仍走 ADR-05 + OC_APPLY_ENABLED + 人工拍板） | **认可才实施 A3** | 若 L3 也越狱，等于开一条绕过全部既有闸门的新执行通道，爆炸半径不可控 |
| D9 | 越狱的诚实边界（§3.6.4：OC 不得宣称预测增益，只能主张「系统更健康/更少空转/更可观测」）是否认可？ | **认可**（这是不可越狱的纪律） | 不认可则 OC 产出会被误读为"发现预测信号"，违背 i.i.d. 实证结论 |
| D10 | A3 是否本轮做，还是等 A1/A2 影子数据跑数周期后再做？ | **建议 A3 随 A 本轮一并立项、分批实施**（A1→A2→A3），因 A3 只是"打开已建成的 observe 开关"，不改任何门控逻辑，风险与 A1/A2 同级 | 越狱能力延后，则"被否决提案"语料继续零积累——每延一天，组序贯裁决就少一天样本 |
| D11 | 大范围探索的**运行位置**是否确认为「OC 离线层」（不在生产训练路径）？ | **是**（§3.7.3 三条硬约束：内存 7907MB/OOM 史、15min 时间预算、exploit/explore 职责冲突） | 若在生产路径跑大范围网格，重演 2026-07-13 被误杀风险 |
| D12 | 「逻辑组合电路」的搜索空间是否按 §3.7.2 定义为「gate 接线拓扑 + knob 组合 + 路由优先序」三维度？`decision_router` 的接线是否仍守 M2 评审（因其回测 AUC≈0.5）？ | **是**（拓扑作为 genome 维度可搜索，但接线须单独评审） | 不定义则"大范围"无边界；擅自接线等于把未评审组件推上生产 |
| D13 | 收敛判据是否确认为「元层健康度指标」（§3.7.6：空转率/闸门健康/协调时延/降级率/被否决提案战绩），**明令禁止预测指标入评分**？ | **是**（这是 i.i.d. 诚实纪律在 OC 策略层的落点） | 若允许预测指标入评分，genome 排序会被伯努利噪声主导，收敛到伪最优 |
| D14 | 生产 HPO 与 OC 探索引擎的关系是否确认为「生产继续收窄（exploit）+ OC 大范围探索（explore）+ 候选池衔接」？ | **是**（两者不互相改写，只经候选池单向衔接） | 若让 OC 探索直接改写生产 HPO 空间，等于绕过 07-13 内存教训 |

---

## 7. 附：本轮实测证据索引

| 事实 | file:line |
|---|---|
| OC apply 硬闸 OFF | `src/core/observability/oc_control.py:140` |
| OC 唯一写回点 | `src/core/observability/oc_control.py:625` |
| OC 双门 + 分类 | `src/core/observability/oc_control.py:676` / `:207` |
| OC 冒烟四断言 | `scripts/pre_deploy_smoke.py:186-208` |
| OC 状态聚合 7 类 | `src/core/observability/oc_state.py:66-112` |
| OC 总线 schema | `src/core/observability/oc_bus.py:17-23` |
| 卡恒 L0/BELOW_GATE | `src/core/self_learn_guidance/direction_card.py:254` |
| 升档拒绝 | `src/core/self_learn_guidance/direction_card.py:206-209` |
| 只认 EDGE_DETECTED | `src/core/self_learn_guidance/guidance_bridge.py:247` |
| 软偏置入口 | `src/core/self_learn_guidance/guidance_bridge.py:452-481` |
| K5 训练入口 | `src/core/self_learn_guidance/guidance_bridge.py:549-557` |
| 准入闸门（零调用） | `src/core/self_learn_guidance/guidance_bridge.py:697-772` |
| 软偏置记账 | `src/core/self_learn_guidance/guidance_bridge.py:865` |
| 绝不伪造 EDGE 铁律 | `src/core/self_learn_guidance/guidance_bridge.py:196` |
| 主链软偏置调用点×3 | `src/app/auto_scheduler_v8.py:5976 / 6746 / 8007` |
| 主链 K5 调用点 | `src/app/auto_scheduler_v8.py:3068-3074` |
| 显式传参旁路动态权重 | `src/core/models/enhanced_predictor.py:2485-2487` |
| applied_strategy_weights 读入 | `src/core/models/enhanced_predictor.py:2300` |
| applied_strategy_weights 写出 | `src/core/self_learning.py:4772-4783` |
| phase2 A/B 护栏 | `src/core/models/enhanced_predictor.py:2114-2127` |
| drift_level critical 死代码 | `src/core/adaptive/super_learning.py:174-175 / :200` |
| DriftLevel 枚举（无 CRITICAL） | `src/core/adaptive/drift_detector.py:38-41` |
| drift 真源（structural_break 映射） | `src/app/auto_scheduler_v8.py:3138-3157`（⇒ 可达 {stable/moderate/severe}，**moderate 是门控未覆盖中间态**） |
| super_learning 主链调用 | `src/app/auto_scheduler_v8.py:3194-3207`（strict_context=True，任一上下文缺失 ⇒ context 门 False） |
| super_learning action 真落地 | `src/core/adaptive/engine.py:206-212`（仅 lr.auto_apply ∧ auto_apply_allowed）；`auto_scheduler_v8.py:3237-3248` |
| LBSC 任务注册（范式模板） | `src/app/auto_scheduler_v8.py:4395-4533` |
| LBSC 顺序锚点 insert 范式 | `src/app/auto_scheduler_v8.py:551-560` |
| LBSC 三模式零落地 | `src/core/self_learn_guidance/supply_contract.py:352` |
| SEA_REGISTRY 10 项（含 ADR-D 预注册 LBSC 5 执行器） | `src/core/self_learn_guidance/constants.py:144-156` |
| supply_contract stale 注释 | `src/core/self_learn_guidance/supply_contract.py:61-67`（称"无一在 SEA_REGISTRY"，与 constants 矛盾） |
| 测试隔离登记 | `tests/conftest.py:311-322` |
| **regret 配置开启** | `config/scheduler_config_v8.json` `prediction_enhancements.regret_apply=true` / `regret_enabled=true` |
| **regret 真实覆盖 self.weights** | `src/core/models/enhanced_predictor.py:2246-2263`（`:2488` 调用，`:2263 self.weights = rw`） |
| **regret 权重偏离默认** | `logs/regret_weights.json`（hmm 0.08→0.150186 / copula 0.08→0.150660）vs `constants.py DEFAULT_MODEL_WEIGHTS` |
| regret 权重加载（apply 语义） | `src/core/models/online_regret_weights.py:57-76` |
| regime 休眠 | `models/regime_exploiter_state.json` `active:false`（D2 drift FDR 0/45） |
| orientation_head 影子调用 | `src/app/auto_scheduler_v8.py:5126-5134`（`run_shadow` → `logs/shadow/orientation_head/`） |
| orientation_head apply 调用 | `src/app/auto_scheduler_v8.py:6092-6118`（`apply_weight>0` 才改写 prediction） |
| signal_gate sweep 插入主链 | `src/app/auto_scheduler_v8.py:606-616`（`signal_gate.enabled=true`） |
| signal_gate 第 5 消费方（predictor 锐化） | `src/core/models/enhanced_predictor.py:3284-3315`（`signal_fdr_edge ∧ signal_perm_passed` 双通过才锐化） |
| direction_cards 台账写入 | `src/core/self_learn_guidance/card_ledger.py:51-71`（SG-02 原子写范式） |
| OC 账本逐事件 fsync 范式 | `src/core/observability/oc_control.py:698-703` |
| **i.i.d. 锁死门的内证** | `src/core/self_learn_guidance/noninferiority_gate.py:1-30`（「被长期 i.i.d. 均匀锁住」+ 真效应恒 0 ⇒ 优效门结构性死门） |
| 非劣效判据（治类型） | `src/core/self_learn_guidance/noninferiority_gate.py` `adjudicate_non_inferiority` / `adjudicate_claim` |
| 闸门自校准诊断 | `src/core/self_learn_guidance/noninferiority_gate.py` `calibrate_gate_null` |
| **影子赛道 4 站点总闸** | `src/core/analysis/shadow_gate_registry.py:33-41`（`ALL_SITES`）+ `:79-81`（`is_shadow_enabled` 默认 False） |
| 影子 observe/apply 双开关 | `src/core/analysis/shadow_gate_registry.py:100-103`（apply 独立开关，warn-only 前置闸） |
| 否决提案捕获挂钩 | `src/core/analysis/shadow_track_adapters.py` `shadow_propose` / `shadow_record_outcome` |
| 组序贯裁决 + α 档位 | `src/core/analysis/shadow_track_adjudicator.py:17-45`（M=1→0.05 / M=2→0.025 / M≥5→0.01 + BH） |
| 影子配置缺失（全 OFF 实证） | `config/shadow_gate_config.json` **不存在** ⇒ `_default_config()` 全 False |
| 元层语料聚合 | `src/core/observability/oc_trajectory.py:22-89`（observations 按 period 归组 + 档案三态） |
| 元层语料规模（实测） | `logs/self_learning_observations.jsonl` 905 行 / `logs/oc_bus_runtime.jsonl` 212 行 / `logs/shadow/orientation_head/` 13 行 |
| signal_gate 影子 Leg B 挂钩 | `src/core/adaptive/signal_gate.py:297-304`（`shadow_propose`，DEFAULT OFF） |
| **HPO 生产接线（exploit 型）** | `src/core/training/hyperparam_tuner.py:299/340`（15min 预算）+ `auto_scheduler_v8.py:2813-2831`（load+apply） |
| **HPO 空间收紧（OOM 教训）** | `src/core/training/hyperparam_tuner.py:60-66`（n_estimators≤200 生产≤100、max_depth≤8 生产≤4、num_leaves≤31） |
| HPO 实况搜索空间（极窄邻域） | `models/best_hyperparams.json` `search_space`：n_estimators [100,150,200]、lr [0.056,0.08]、reg_alpha [0.35,0.5,0.7] |
| 学习率反馈闭环 | `models/adaptive_lr_state.json`（base_lr + schedule_type + oof_val_score/train_val_gap） |
| **5-way 逻辑路由（未接线）** | `src/core/self_learn_loop/decision_router.py`（fallback/observe/gray/review/apply；主链接线属 M2 后续批次） |
| 路由回测无预测力（与 i.i.d. 一致） | `auto_scheduler_v8.py:6251` 注释（decision_router τ 门 09-19 回测 AUC≈0.5 平坦） |
| LBSC 配额分配 | `src/core/self_learn_guidance/compute_quota.py:117` `allocate_quota` |

---

## 8. 子代理结论订正记录（trust-but-verify）

两个只读子代理（Cody / Rex）的报告经逐条实测复核，以下结论被订正（防止错误结论流入后续实施）：

| 子代理原结论 | 实测 | 处置 |
|---|---|---|
| Rex：`super_learning` action 含 `explore` | `grep "explore" super_learning.py` **零命中**；action 全集仅 6 种（:197/199/201/203/205/207） | 已订正，本文档采用 6 种 |
| Rex：orientation_head「全链仅 config.get，从不实例化」 | `auto_scheduler_v8.py:5126/5129`（`run_shadow`）与 `:6092/6095`（`apply_correction`）**确有调用**，主链日志 4 处痕迹 | 已订正 |
| Rex：signal_gate 已关闭、`signal_gate_state.json` 停更多期 | `signal_gate.enabled=true`，sweep 在跑（主链日志 30 处痕迹），文件 `updated_at=2026-10-19T06:15:55` | 已订正 |
| Rex：signal_gate 第 5 消费方是 `independent_verification.py:1168-1171` | 该文件**不存在**（`find` 零命中）；真实第 5 消费方是 `enhanced_predictor.py:3284-3315` selective_sharpen | 已订正 |
| Rex：`drift_history.json` 不存在 | 文件存在（200 条，Oct 19 01:53）；且它**不是** super_learning 的 drift 真源（真源是 `structural_break_state.json`） | 已订正 |
| Rex（早前）：`regret_apply=false` | **`regret_apply=true`**（早前与我的初读均错，实测配置后订正） | 已订正，并上升为 §3.5 核心发现 |
| Cody：`enhanced_predictor` 读取方在 `src/app/` | 实际在 `src/core/models/enhanced_predictor.py:2300` | 已订正 |
| Cody：「`oc_control._write_back_actuator` 是全仓唯一写回点」 | 表述过强：`self_learning.py:4772-4783`（applied_strategy_weights）与 `feature_policy.json` 是体系外既有生产写回入口 | 已限定为「OC 体系内唯一写回点」 |

> 方法论备忘：子代理的 file:line 结论**未经主线程实测不得写入客户文档**。本轮 8 处订正中，有 2 处（regret_apply、independent_verification）若直接采信将导致基线表错误。

---

*本文档为决策呈报，未修改任何生产代码。待客户对 §6 决策点拍板后实施。*
