# PL5 自监督预训练 · 决策简报（2026-11-07）

**用途**：客户拍板「做 / 不做、做哪一件」之前的**单一决策依据**。把主理人取证 + 两路独立只读复核（接线侧 / 训练链侧）合并为一版，避免在多份报告间对照时误读为矛盾。
**取证时间**：2026-11-07 08:14–08:5x；真源 `F:\PL5`，HEAD `31779f6`，`git remote -v` 空，主链 02:20:26 已收官（空载窗口）。
**本轮状态**：**分析已完成、零代码改动、未跑训练、未接线、未 commit / push、未动 `backups/`**。等客户给方向再执行。
**版本**：**v1.1（2026-11-07 09:09 客户纠偏后修订）** —— ⛔ 撤销 v1.0 两处错误外推：①「全期 i.i.d. ⇒ 短期无可压缩冗余结构」；②「i.i.d. ⇒ 现生产不用预训练是正确架构选择」。新增 §4.5（客户指令 `I-008` + 护栏 L1/L2/L3 + 短期实证）、重排决策菜单、改推荐项。三源接线与训练链取证事实**不变**，变的是对这些事实的**解释与外推边界**。

---

## 0 一页结论

| 项 | 结论 |
|---|---|
| **生产 6 模型是否有自监督预训练阶段** | ❌ **没有**。全部是「171 列手工特征 → 从零监督拟合 / 统计参数估计」，无「预训练 → 微调」两阶段 |
| **唯一 SSL 模块状态** | 存在、代码可运行、11-06 白天**多轮离线跑过**；但**默认关、未接线、未准入（`NOT_ADMITTED`）、零权重回灌、零推理改动** |
| **生产侧运行次数** | **0 次**（从未运行） |
| **17:47 之后** | 无新对照阶段执行；但代码改过、文档改过、**测试代码每天随 22:45 审计门全量 pytest 执行** |
| **更深一层** | 生产链**连「可学习表征」的承载位置都没有**——171 列手工特征 + 2 个冻结随机投影模型 + 统计估计 + 3 处影子/门控/死代码 |
| ⚠️ **客户纠偏 1（09:09）** | 「这个设计本身就存在问题，因为开奖数据并不是固定模式，它是变化的」⇒ **成立**：`model_config.yaml:14 rolling_train_window: 0`（全量历史、默认关）确使短期状态被长历史稀释，固定 171 列契约不随状态切换。详见 §4.5 |
| ⚠️ **客户纠偏 2（09:09）** | 「i.i.d. 不可区分是数字型彩票的**长期结构**，并不是短期结构」⇒ **成立**：全期检验只描述长期边际，⛔ 不得外推为「短期无可压缩冗余结构」。客户指令 `I-008`（ACTIVE）与护栏 L2/L3 明令禁止此类回溯否决。详见 §4.5 |
| **根因（v1.1 修正）** | ⛔ **撤销 v1.0 的「无冗余结构 ⇒ 前提不满足」外推**。正确：在**全期 / 长期尺度**下，掩码位最优预测 = 边缘 1/10、SCARF 式边缘抽样与真实样本不可区分 ⇒ 代理任务未检出可迁移信息；但**短期尺度须专门预注册检验**（滚动窗口 / 条件概率 / 块级依赖 / 变点），按 L1 只能记「未达准入门（不提权）」，⛔ 不得写「证伪 / 噪声 / 不存在」 |
| **建议（v1.1 改）** | **B′ 先做短期结构预注册检验（推荐）**；A 降为「维持现状但明确标注长历史稀释与不适配变化的风险」 |

---

## 1 证据链：三源收敛 + 五维闭合（零冲突）

| 证据维度 | 主理人 | `ssl-wiring-auditor`（接线侧） | `train-chain-auditor`（训练链侧） | 汇总结论 |
|---|---|---|---|---|
| 静态文本接线 | 全仓 7406 个 `.py` AST 扫描：`ssl_pretrain` import 15 处，**生产路径 0 / 动态 0** | 8 个生产入口 + `main.py` 逐个 `ast.parse` + `tokenize` 分 NAME/STRING/COMMENT，零 import；全库精确 Grep | 全仓 `src/ scripts/ monitor/ *.py` 精确 Grep，生产引用 0 | **三重排除**：静态 Grep + AST/tokenize + 动态接线 |
| 动态接线 | `DYNAMIC_HITS=0`；`pyproject.toml` 无 `entry_points/console_scripts`、无 `setup.py` | `importlib` / `__import__` / `find_spec` / `entry_points` / JSON-YAML 任务名 / `getattr` 动态解析全排查；`auto_scheduler_v8.py:637` 只解析 `task_*` 方法名 | 补充确认 `getattr` 非模块名解析 | **昨夜 `delivery:165` 自认「动态导入侧未审计」已闭环**（出处：`ssl-wiring-auditor`） |
| 主链结构 | `workflow_state.tasks` 26 键无 ssl；`config/` 零命中 | `auto_scheduler_v8.py:526-543` 16 步、`:550-624` 约 30 个 `task_*` 处理器、`:3163 task_train` 内无 ssl | `pl5_daily.py:41 runpy → main.py:272 run_full_pipeline → :526-543` 16 步；唯一训练入口 `task_train:3382` | 主链零挂载 |
| 配置 / 环境 | `PL5_SSL_PRETRAIN="0"`、`OFFLINE_ONLY="1"` 实测；当前 env 全 unset | 8 个开关仅本包 + 离线 CLI + 测试读取；`config/` 与 `models/*.json` 无生产开关 | 同上；另 `PL5_RL_EXPERIMENTAL=false`、`deep_learning.enabled=false` | 生产默认全关 |
| 运行态 / 产物 | 主链日志 0 命中；`models/` 无 SSL 产物；`.tmp/` 4 套报告 | 6 个主链日志 **~128 万行** gzip 流式逐行零命中；离线报告 mtime 白天 vs 主链窗口 23:10→02:20；`pretrain_enabled=True` 来自离线 CLI 进程内 env 注入 | 纯静态证据（运行态由接线侧补齐，已注明出处） | **静态代码 + 配置 + 运行态日志 + 环境 + 产物 全链闭合** |

**口径分工（避免误读为矛盾）**：
- 接线侧 → 写「**未接入自监督预训练，训练链对该模块零依赖**」（`ssl-wiring-auditor` + 主理人）。
- 训练方式侧 → 引用 `train-chain-auditor` 第 2 节逐模型总表（下表），**不依赖** SSL 模块审计结果。
- 两路在「**无任何自监督预训练阶段**」上完全一致。

---

## 2 生产训练链现状（训练链侧口径）

### 2.1 调用链

```
pl5_daily.py:41 runpy.run_path("main.py")
  → main.py:272 scheduler.run_full_pipeline()
  → auto_scheduler_v8.py:526-543 主链 16 步（data_fetch ... send_report，无 ssl/pretrain 步骤）
  → task_train (:3163) → :3382 predictor.fit(df_features, feature_cols, parallel=True, incremental=...)
  → :3349 training_action 默认 "full_retrain" → save_models()
```
旁路 `main.py:111-113 cmd_train` 也走**同一个** `EnhancedPL5Predictor.fit()`（`enhanced_predictor.py:1284`）。

### 2.2 六个生产模型训练方式

| 模型 | 训练方式 | 关键证据 |
|---|---|---|
| stacking | 从零监督 fit：sklearn 基学习器（GBDT/RF/LGBM/XGB/LR/SGD）+ 元学习器，`X[i]→y[i+1]` 时序对齐 | `enhanced_predictor.py:1725,1896,1928,449` |
| hmm | 统计参数估计：GaussianMixture 发射 + EM/BIC 选状态数 | `advanced_sequence.py:186,220`；`enhanced_predictor.py:2005` |
| copula | 统计参数估计：Kendall τ / 相关矩阵 | `advanced_sequence.py:727`；`enhanced_predictor.py:1479-1484` |
| bsts | 贝叶斯结构时序（趋势/季节/后验采样），无神经网络 | `advanced_sequence.py:1787`；`enhanced_predictor.py:2026` |
| **mamba** | **纯 numpy 随机投影 + 线性分类头**：`embedding`/`position_embedding`/MambaBlock 均 `np.random.randn` 随机初始化且 `fit()` 内**冻结**，只更新 `head_W/head_b`；交叉熵 + 手写 Adam，生产 `epochs=20` | `mamba_predictor.py:271-273,312,408`；`enhanced_predictor.py:1540-1548` |
| **itransformer** | 同上：`var_embedding_W`/attention `W_q,k,v,o`/FFN 冻结，只更新 `heads_W/heads_b`，生产 `epochs=20` | `itransformer_predictor.py:242,337,429`；`enhanced_predictor.py:1586-1595` |
| bayesian_quantifier（第 7 组件） | **`fit()` 从未被调用**（`calibrator.fitted` 恒 False）⇒ 未训练空壳 | `enhanced_predictor.py:1616,3644` |

⛔ **无 torch/tensorflow 生产训练、无 checkpoint 加载、无 `from_pretrained`、无两阶段、无 learned representation**。`enhanced_predictor_v10.pkl` 顶层键实测无 `pretrain/ssl/represent/embed/latent/encoder/checkpoint`。
`warm_start` 三处语义（sklearn SGD 构造参数 / incremental 分支加法训练 / `:3455` 明确不用）**均非迁移学习**。

### 2.3 171 列特征：手工构造，不是学习表征

`feature_cols` 实测长度 **171**，字符串列名；`feature_config_v9.json` 20 个手工特征族（`volatility_range / entropy / markov / chaos / fourier / cross_correlation / extreme / pattern / momentum / garch / granger / time_series / statistical / nonlinear / pattern_recognition / pl5_specific / cross_period_state / cross_period_dynamic / centroid / pl5_basic_patterns`）。样例：`wan_gv_swing_high_5`、`wan_ma_3`、`wan_ema_5`、`wan_std_10`、`wan_skew_20`、`wan_kurtosis_50`、`wan_trend_5`、`wan_volatility_5`、`swb_ge_z10`。
`engineer.py:2311-2335 _compute_feature_group` 是纯 dispatch 到 `_add_*_features` 确定性计算；**无任何 encoder/embedding 层**。
`deep_learning` 组（`enabled=false`）是 `LSTM(32)+Dense` **监督**预测下一期数值当一列特征，**契约外**（171 列内无），TF 未装即死路径 ⇒ 即使启用也不是自监督。

### 2.4 名字像「增量 / 学习」但不是

| 项 | 实质 |
|---|---|
| `task_incremental_train:2893` | 「增量训练阶段只做模型校验，不重复全量训练」，兜底仍 `:2898/:2909 predictor.fit(...)` **全量重训**，无 `partial_fit` |
| `src/core/rl/` DQN/PPO/MC-Dropout | `enhanced_predictor.py:304`「实验性死代码（fit_rl_online 无调用方，is_trained 恒 False）」，`PL5_RL_EXPERIMENTAL=false` |
| `orientation_head.py` | 手工 120 维取向特征 + **有监督**在线梯度（真实开奖 onehot 标签），影子旁路 `applied=False` / `enabled=false`，生产数值零改动 |
| `experience_replay.py` | append-only JSONL 战绩台账 + 检索过滤，零训练 |
| `regime_router.py` / `signal_gate.py` | if-else 三态硬编码权重 / 置换 + bootstrap 选择性预测（`:839 _reconstruct_dist` 是重构概率分布，**非**自编码器） |
| `iid_breakout_monitor.py` | 6 透镜统计检验 + BH-FDR，分布监控 |

### 2.5 四个同名 / 假阳性坑（宽 Grep 会命中，需提前排除）

1. `self_supervision_hint`（`auto_scheduler_v8.py:5069`、`oc_decision.py:217,258`、`models/observability_center_decisions.json` 等）= 观测中心决策的**提示性元数据字段**（字符串字面量 / JSON 值）。真实消费链实测：`:5069` 只读 `d.get("self_supervision_hint")` 组装 `oc_evidence` 字典 → `:5094` 作为 `oc_evidence=` 参数传入 `SuperLearningCoordinator.evaluate(...)`；**不触发任何模块加载、不激活任何组件**。生成侧 `scripts/run_oc_decision.py:217-225 _hint_for_knob()` 只是 `knob → 提示字符串` 的字典查表（值为 `orientation_head / regret / signal_gate / experience_replay` 四类**既有组件名**）。⛔ 客户文档**禁写「只做路由」**（该词出自 `:218` docstring 原话，易被误读为存在半接线）；与 `src/core/ssl_pretrain/` 零代码路径关联。
   ⚠️ **须如实区分**：`auto_scheduler_v8.py:6555-6560` 与 `:7608-7610` **确实存在** `from src.core.adaptive.orientation_head import is_enabled, run_shadow, apply_correction, get_apply_weight` 的函数内 import 与条件调用——但那是**另一个模块（Δ-head 影子）**的旁路接线，注释明写 `enabled=false` 零开销、`applied=false` 仅影子、输出只落 `logs/shadow/orientation_head/`、绝不改 `fused_probs`。**不改变 `ssl_pretrain` 零接线结论**，也不得写成「主链不存在任何影子组件 import」。
2. Python 标准库 `ssl`（`SMTP_SSL` / `SSLError`）、`pre_cycle_deep_audit.py:1431 compresslevel=9` 里的 "ssl" 子串。
3. `scripts/pre_cycle_deep_audit.py` 的 **P-SL** = 「智能自学习模型专项」(`phase_selflearn`)，既有另一套系统。
4. `config/module_policy.yaml:154-157` 已归档 `self_learn_loop.representation`（指向 `_archive/`）；`group_ablation.py:624 masked_now` 是特征组屏蔽，非 masked-token 预训练。

---

## 3 业界自监督预训练范式对照

统一结构：**无标签 pretext task → 训练 encoder → 下游 linear probe / fine-tune**。

| 范式 | 代表方法 | 代理任务 |
|---|---|---|
| 掩码/生成式重建 | BERT MLM、MAE；表格 **VIME / SubTab / SEFS / MET** | 遮住部分特征，用其余还原；VIME 另预测 mask 向量 |
| 对比式 | SimCLR / InfoNCE；表格 **SCARF / SAINT / STab / BYOL** | 构造正样本对（cutMix / 特征 dropout / 扰动）拉近、负样本推远 |
| 混合 / 目标感知 | ReConTab、LFR、hybrid / target-aware | 重建 + 对比，或引入标签信息 |

**成立前提**：pretext task 必须 exploit 数据**内在领域结构与冗余**（图像空间连续性、语言语义、基因共表达）。表格数据本就最难——综述明言「变量间无显式关系」，能 work 靠特征间相关/冗余；SCARF 论文自警 trivial solution（arXiv 2504.16109、STab / SCARF）。评估必须 linear probe / fine-tune **跑赢同期监督基线**。

**全期尺度下代理任务为何未检出可迁移信息**（⛔ **仅限长期边际口径，不得外推到短期**，见 §4.5）：7762+ 期与 i.i.d. 不可区分（**工作假设，非已证事实**，CI 半宽 ±0.70pp、MDE≈0.95pp，两个未过 FDR 门监控点持续观察）⇒
- 掩码位最优预测 = 边缘分布 1/10，重建任务在长期边际上不携带可迁移信息；
- SCARF 式「从经验边缘分布随机抽样替换特征」在长期边际上与真实样本不可区分 ⇒ 对比目标坍缩；
- PL5 SSL 模块的 F1 `masked_denoise` 是 VIME/SubTab 同款 pretext task，在该口径下只能测「对**注入合成扰动**的鲁棒性」。

⇒ `NOT_ADMITTED` 是**该预注册判据下的终态**，不是实现失败；但 ⛔ **不得**据全期 i.i.d. 写成「现生产不用预训练是正确架构选择」——那是拿长期结论为架构辩护，违反客户指令 `I-008` 与护栏 L3。Mamba/iTransformer 用「历史窗口预测下一位」是**监督式**（下一位即标签），其在长期边际下最优输出同为均匀 1/10，与 Top-8 ≡ 0.80 伯努利边界一致；**这不构成对短期结构存在性的裁决**。

---

## 4 准入状态与措辞纪律

| 项 | 值 |
|---|---|
| 终态裁定 | `NOT_ADMITTED`（`control_report.json.final_verdict`；`delivery:18`） |
| 放行门 | G0 ✅ / **G1 ❌** / G2 ✅ / **G3 ❌** / **G4 ❌** / G5 ✅（`delivery:39`、`evaluate.py:1199-1209`） |
| G1 结构性 | `review §2.0`：±0.5pp TOST 需 `n>19480`，实有 6770/1000 ⇒ `M5.passed` 恒 False ⇒ G1 恒 FAIL ⇒ verdict 恒 `NOT_ADMITTED`。**G1 的 FAIL 不可解释，禁引作「升级未达准入门」**；G3/G4 由 M2 实质决定 |
| 归因链 | 交付 §4：M3/M4 与 on/off 臂解耦；M1 是失效仪器（零掩码行伪影占 β 96.97%）；唯一有效证据 M2 为负向 |
| 可合入性 | `review:9`「可直接合入 —— **不成立**」（2 个 P1 未修 + 上一轮 `stats.py:143` 声明实测假绿） |
| 收口决议 | 维持 `PL5_SSL_PRETRAIN=0`，不接线、不进生产路由、不改 G0–G5 判据、不设攒样本等待计划（客户拍板，按 PRD §8 默认建议值） |

| ⛔ 禁说 | ✅ 可说 |
|---|---|
| 已在生产运行 / 为主模型训练提供预训练 | 代码可运行、离线多轮跑过；生产零引用零执行 |
| 适应能力提升 / 预测增益 / Top-8 提升 | 预注册终态 `NOT_ADMITTED`，唯一有效证据 M2 负向 |
| `NOT_ADMITTED` 证明升级未达准入门 | G1 门含不可达项、其 FAIL 不可解释；G3/G4 的 M2 成分具真实数据含义 |
| 锁住 = 系统正确稳态 | G1 是样本量决定的算术不可达；G3/G4 由 M2 实质决定 |
| 只跑过一次 / 之后一直没动作 | 生产 0 次；离线 ≥8 组 CLI + ≥7 轮 pytest（11-06 16:11–17:47）；17:47 后无新对照阶段，但代码/文档/测试仍有动作 |
| 攒样本将来能过门 | 不设等待 / 攒样本复核计划 |
| `PL5_SSL_OFFLINE_ONLY` 控制落盘 | 它是语义标记（M6 门 `evaluate.py:947` 读）；落盘由 `PL5_SSL_REPORT_DIR` + 三层 `.tmp/` 白名单保证 |
| `.tmp` 报告 `pretrain_enabled=True` = 生产跑过 | 来源是 `run_ssl_pretrain_offline.py:89-93` 离线 CLI 进程内 env 副本注入 |
| 全期 i.i.d. ⇒ 短期无可压缩冗余结构 / 数据无结构 | 全期未拒绝只描述**长期边际**（工作假设、MDE≈0.95pp、CI 半宽 ±0.70pp）；短期须专门检验，按 L1 只记「未达准入门（不提权）」 |
| i.i.d. ⇒ 现生产架构正确 / 可以此否决特征或架构 | ⛔ 护栏 L3 明令禁止；客户 `I-008` 把短期偏离定位为可学习策略（方向 / 幅度 / 衰减期） |
| 全历史闸门未过 = 证伪 / 噪声 / 不可预测 | 记「未达准入门（不提权）」；按 L2 全历史统计必然稀释局部模式，不得回溯否决 |

---

## 4.5 客户 09:09 纠偏与修正（**本节优先级高于 §0 / §3 的早期解释**）

### 4.5.1 两条纠偏均成立；v1.0 有错

| # | 客户原话 | 判定 | 我 v1.0 的错误 |
|---|---|---|---|
| 1 | 「这个设计本身就存在问题，因为开奖数据并不是固定模式，它是变化的」 | ✅ **成立** | 把「无预训练」辩护成「正确架构选择」，只看了有没有预训练，没看**训练层能否适配变化** |
| 2 | 「这个是数字型彩票的**长期结构**，并不是短期结构」 | ✅ **成立** | 把全期 i.i.d. 未拒绝外推成「数据里没有可被压缩的冗余结构」⇒ 用长期结论回溯否决短期，违反护栏 L2/L3 |

### 4.5.2 训练层确实不适配「变化」（但系统把适配放在旁路）

| 事实 | 证据 |
|---|---|
| `rolling_train_window: 0`（**0 = 全量历史**；>0 = 仅最近 N 期，默认关，配置注释明写「启用须经 A/B 验证」） | `config/model_config.yaml:7-14` |
| 已有温和近期加权 `time_weight_enabled: true` / `time_weight_alpha: 0.2`（最新样本权重 1+α），但仍是**全量历史 + 单调斜坡**，非状态条件化 | 同文件 `:12-13` |
| 171 列固定契约：特征组不随状态切换（`_get_best_feature_config(force_validate=True)` 动态验证 + 评估反馈 RFE 单向安全，属**策略层**非表征层） | `auto_scheduler_v8.py:3185-3205`；`feature_cols` 171 |
| 每期从零全量重训；`task_incremental_train` 名为增量实为「校验 + 全量兜底」 | `auto_scheduler_v8.py:3455,2893` |
| 配置里**已有**变化感知语义：`swb_alpha_max: 0.20` 注释「短窗结构突变推理混合上限（变化感知：平静期 α=0 诚实长基线；变化期有界混入）」；`drift_detection` PSI mild 0.1 / severe 0.25、KS 0.05；`strategy_adaptation.enabled: true` | `model_config.yaml:8,15,201-210` |
| 变化检测部件齐备但多为**影子 / 默认关 / 未准入 / 只读**：`window_drift.py`、`drift_detector.py`、`structural_break_monitor.py`、`changepoint_ledger.py`、`regime_router.py`、`information_sentinel.py`、`deviation_kinetics.py`、`local_state_kinetics.py`、`pl5_state_conditional.py`、`pl5_local_window_predictive.py` | `horizon_drift.enabled=false / auto_apply=false`（`:249-252`）；`regime_router` 默认 OFF；`orientation_head` 影子 `applied=false` |

⇒ **问题的准确定位**：不是「缺自监督预训练」，而是「**训练层用全量长历史 + 固定特征，短期状态会被稀释；变化适配被放在旁路守护层且多数默认关**」。这是架构分工问题，不是「系统完全没有变化感知」。

### 4.5.3 长期 ≠ 短期：系统内已有原始依据

| 依据 | 原文 / 实测 |
|---|---|
| **客户指令 `I-008`（2026-10-30，`status: ACTIVE`，`binding: deviation_kinetics`）** | `config/client_instruction_ledger.json:238-256`：`title`「短期偏离是可学习策略，不是噪声」；`verbatim`「这就是可以学习的策略，也就是短期的偏离再也不能当成噪声了，而是后期的开奖号码如何调整」；`decoded`「研究问题从『偏离是否显著异于噪声』改为『偏离出现后，后续号码如何调整』（方向、幅度、衰减期）。允许把短期偏离作为状态变量进入建模，但必须先给出可证伪的调整量估计与其不确定性」；checklist「调整量必须同时给 SE，且与噪声带宽比较」「调整量小于噪声带宽时只能标『概率校准候选』，不得进入选号」；evidence `deliverables/engineering-assurance/ball-memory-control-loop-2026-10-30.md` |
| 护栏 `pl5-state-conditional-streak` **L2 / L3** | 「全历史统计必然稀释『仅对当前开奖趋势有效』的局部模式；稀释结果**不得**读作『证伪』，不得用于回溯否决局部信号」；「⛔ 禁止以『i.i.d. 数学上限 / Top-8≈0.80』为由否决任何判据、架构或特征」 |
| 护栏 `iid-gain-test-trap` | 「判定尺度铁律：长窗收敛 / 短窗合法波动」；「过门（跨期复现）→ 正确动作是检验 i.i.d. 前提本身是否被破坏（生成过程漂移 / 数据分布变化）」；立项决策树的合法替代分支 = **i.i.d. 前提守护监控** |
| **短期突破真实发生并会关闭** | `logs/structural_break_ledger.jsonl`：11-05 23:11 `breakout_detected: true`（wan 位 `C_change_aware` 层、`structure_level: high`、`gain_p_high_vs_low≈0.966`）；11-07 00:12 `breakout_detected: false, n_primary_significant: 0` |
| 变点有生命周期 | `logs/changepoint_events_history.jsonl`：`cp-20261105T231147+0800-ge` close、`cp-20261104T231152+0800-ge` verify→`revert` |
| 短期窗口监控在跑 | `entropy_drift_state.json` / `calibration_drift_state.json` 60 期窗（11-07 02:19，`empirical_coverage 0.76` vs 期望 0.8、ECE 0.0358）；`information_sentinel.json` 73 期 SPRT（2026222–2026296，`NO_INFORMATION`）；`regime_state.json` 时点态 `IID / breakout_alert false` |
| 生成过程会变（外部事实） | `config/mechanism_events.json:10`：ball_change / machine_maintenance 等 `confirmed` 事件会截断 `stable_window()`；换球 = 反馈控制环，全期 0 拒绝无反驳力 |

⇒ **正确口径**：全期 i.i.d. 未拒绝 = **长期边际**与均匀不可区分（工作假设、非已证事实）；它**不排除**短期局部失衡、状态切换、变点、生成过程漂移。短期结构须用**滚动窗口 / 条件概率 C(k) / 非重叠块级序列依赖 / 变点检测**专门检验；按 L1，未过门只记「**未达准入门（不提权）**」，⛔ 不得写「证伪 / 噪声 / 不存在」。历史全窗报告（`pl5_local_window_predictive_20260814.md` 等 FDR 后 0 通过）只说明**全历史口径不提权**，不构成对短期结构的回溯否决。

### 4.5.4 对「自监督预训练」定位的修正

| v1.0（错） | v1.1（修正） |
|---|---|
| 「i.i.d. ⇒ 数据无冗余结构 ⇒ 自监督前提不满足 ⇒ 现设计正确」 | 撤销。全期结论不能定短期；若短期存在可利用结构，自监督的合法定位是 **i.i.d. 前提守护 / 状态表征**（护栏立项决策树的合法替代分支），而非预测增益 |
| 「A 维持现状（推荐）」 | 降为「维持现状但标注风险」；**推荐 B′ 先做短期结构预注册检验** |
| 「先找非 i.i.d. 结构或外部数据源」 | 补：优先在**短期窗口内**按 `I-008` 找「偏离 → 调整量」的方向 / 幅度 / 衰减期，须给调整量 + SE + 噪声带宽比较；外部事实（换球 / 换机）作为生成过程漂移的候选解释 |

---

## 5 决策菜单（等客户拍板，本简报不执行）

| 选项 | 内容 | 代价 / 风险 | 建议 |
|---|---|---|---|
| **A** | 维持现状：不接线、不预训练，模块归档为离线科研/证伪工具 | 零，但须**明确标注风险**：`rolling_train_window=0` 长历史稀释 + 固定 171 列特征，不承诺适配分布变化 | 可作基线；⛔ **不再因 i.i.d. 被判为「正确架构」** |
| **B′（新）** | **短期结构预注册检验**：按 `I-008` 测「偏离出现后，后续号码如何调整」的**方向 / 幅度 / 衰减期**；滚动窗口 + C(k) + 非重叠块级序列依赖 + 变点；调整量必须给 **SE** 并与**噪声带宽**比较；FDR-BH + 置换 + 样本外 | 低（只读分析、零生产写入）；结论按 L1 只记「未达准入门（不提权）」 | **推荐**：这是回答客户两条质疑的第一步，也是后续任何立项的证据前置 |
| **B** | 补一次**血缘对齐**复跑（最后报告 `ssl_pretrain_fix/` 16:42 vs 实现文件改到 17:35） | 低（离线 ~8s × 若干组），只解决文档血缘 | 可与 B′ 并行，不改变结论 |
| **C** | 若 B′ 出现**跨期方向复现** → 检验 i.i.d. 前提本身是否被破坏（生成过程漂移 / 换球换机 / 状态切换），再谈状态表征、条件化适配、自监督 | 高：须新建表征承载层 + 落盘契约 + 预注册变更 + 过 G0–G5 + 跑赢同期基线 | 须单独立项；⛔ **不得跳过 B′ 直接接线** |
| **D′（新）** | 把已有变化检测部件从影子 / 默认关提到**守护监控**（不改预测主路径）：`horizon_drift`、`regime_router`、`structural_break_monitor`、`information_sentinel` | 中：涉及配置与影子层，须逐项评估 | 可与 B′ 同期评估；⛔ 不得写成「提升命中率」——守护监控的价值是「锁住被打破时第一时间发现」 |
| **E** | 模块整体归档 / 移除 | 中（不可逆，须明确批准） | 我不擅自动 `src/` |

### 若选 C 的前置条件（**B′ 为其前置**；当前全部未满足）

1. **先完成 B′**：在短期窗口内按 `I-008` 给出「偏离 → 调整量」的方向 / 幅度 / 衰减期 + **SE** + **噪声带宽比较**，并取得**跨期方向复现**；外部事实（换球 / 换机日期、机器物理偏差）作为生成过程漂移的候选解释。⛔ 不得以全期 i.i.d. 未拒绝跳过此步，不得据单次过门直接立项（过门处置预案按序：Bonferroni 复核 → 数据完整性断言 → 过拟合检查 → i.i.d. 前提漂移检验，任何一步命中即止）。
2. **预注册证伪**：先证明结构存在，走 FDR-BH + 置换检验 + 样本外，⛔ 禁事后挑档 / 换零分布（D8 统计工具不可删）。
3. 定义**可迁移表征 + 落盘契约 + 版本**——当前生产链连承载位置都没有，须先建。
4. linear probe / fine-tune **跑赢同期基线**（D4 验收必须有对照），且效应量可归因于预训练臂（修复归因链断裂）。
5. 过 **G0–G5 全部**；G1 的 ±0.5pp 不可达门须按 `review §2.0` 走一次**显式预注册变更**（重定 δ，登记原值/新值/理由/生效期号 + 血缘）。
6. D5 可回退开关 + D6 仅 `verified` 可路由生产；改生产 `.py` 前跑 `pre_deploy_smoke` + 全量 pytest + 总闸 + 漂移复检。

---

## 6 证据文件清单

| 文件 | 用途 |
|---|---|
| `deliverables/engineering-assurance/pl5-ssl-pretrain-runtime-status-2026-11-07.md`（v1.3） | SSL 模块运行状态权威收口（五层状态、AST 接线、运行次数、措辞纪律） |
| `deliverables/software-company/pl5-ssl-pretrain-{prd,architecture,delivery,review,context,guardrail-consistency}-2026-11-06.md` | 昨夜 PRD / 设计 / 交付 / 复核 / 护栏一致性 |
| `.tmp/ssl_pretrain_20261106/{control_report.json,.txt,equivalence_proof.json}` | 主对照报告与 AST 等价凭证（`IDENTICAL`） |
| `.tmp/ssl_pretrain_{exit2_probe,qa,fix}/` | 另 3 套独立离线对照报告 |
| `models/enhanced_predictor_v10.pkl` / `models/feature_config_v9.json` | 171 列契约真源 / 20 个手工特征族 |
| `logs/audit_recheck_pytest_20261106_233030.log` | 昨夜审计门执行 SSL 92 项测试的证据 |
| `logs/recheck_2026297_20261107.md` | 本轮主链 26/26 收官核验 |

---

### 附：证据采信记录（trust-but-verify）

独立复核后续建议把 `self_supervision_hint` 的表述从「只做路由，不启用」改为「仅作提示性透传、不触发任何组件加载或激活」，以消除「存在半接线」的误读 ⇒ **措辞建议已采纳**，已同步本简报 §2.5、收口报告 §2.0 与当日记忆。

但该补充附带的**证据有 2 处与实测不符，未采纳**（避免把错误行号写进客户决策稿）：

| # | 补充声称 | 实测（主理人 08:5x 复核） | 处置 |
|---|---|---|---|
| 1 | 「`_hint_for_knob()` / `is_enabled()` / `run_shadow()` 等函数不在 `auto_scheduler_v8.py` 定义，也无对应 import」 | `:6555-6560`、`:7608-7610` **确有** `from src.core.adaptive.orientation_head import is_enabled, run_shadow, apply_correction, get_apply_weight` 的函数内 import + 条件调用 —— 属**另一模块（Δ-head 影子）**的旁路接线，注释明写 `enabled=false` 零开销 / `applied=false` 仅影子 / 输出只落 `logs/shadow/orientation_head/` / 绝不改 `fused_probs` | 否决「无 import」表述；如实写入 §2.5，并注明**不改变 `ssl_pretrain` 零接线结论** |
| 2 | 「`:5078 out_path = REPORTS_DIR / "observability_center_decisions.json"`；`:5082 json.dump(obj, f, ...)`」 | `:5077-5078` 实为读 `models/learning_history.json`；真实链路是 `:5069` 组装 `oc_evidence` → `:5094` 作为参数传入 `SuperLearningCoordinator.evaluate(...)` | 否决该伪代码；采用实测链路 |

⇒ 结论方向不变、且更干净：`self_supervision_hint` 是**数据字段透传**，`ssl_pretrain` 在生产主链**零接线**；主链确有 `orientation_head` 影子接线但默认关、与自监督预训练无关。

### v1.1 更正记录（2026-11-07 09:09 客户纠偏）

客户指出：①「171 列手工特征 → 从零监督拟合」这个设计本身有问题，因为开奖数据不是固定模式、是变化的；②全期 i.i.d. 是数字型彩票的**长期结构，不是短期结构**。**两条均成立，v1.0 的解释有错**：

| v1.0 | v1.1 |
|---|---|
| 「数据里没有可被压缩的冗余结构」 | ⛔ 撤销。全期未拒绝只描述**长期边际**；护栏 L2 明令「全历史统计必然稀释局部模式，不得回溯否决」，L3 明令「禁止以 i.i.d. 为由否决任何判据/架构/特征」 |
| 「现生产不用预训练是正确架构选择」 | ⛔ 撤销。客户 `I-008`（ACTIVE）把短期偏离定位为可学习策略；`model_config.yaml:14 rolling_train_window: 0` 是真实存在的长历史稀释风险 |
| 「A 维持现状（推荐）」 | 改为「**B′ 短期结构预注册检验（推荐）**」，A 降级为带风险标注的基线 |
| 「先找非 i.i.d. 结构 / 外部数据源」 | 改为「先在**短期窗口**按 `I-008` 找偏离→调整量（含 SE 与噪声带宽），取得跨期方向复现」 |

**不变的部分**：三源收敛的接线/训练链取证事实、6 模型训练方式、171 列手工特征、`NOT_ADMITTED` 终态、SSL 模块零接线零回灌、G1 结构性恒 FAIL、措辞纪律其余各条。变的是**解释边界与决策优先级**。

**收口状态**：✅ 分析完成、三源结论已固化、客户纠偏已并入 v1.1。**生产默认、门控、准入、代码行为全部未变**；监护仍归三层自愈，下一自然复核节点 11-07 22:45 审计门。等客户给出 A / B′ / B / C / D′ / E 方向后再执行。
