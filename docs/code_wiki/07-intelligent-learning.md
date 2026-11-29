# 07 智能学习模型深潜

> 本文只描述**当前代码实际做了什么**，不把设计意图当成已实现能力。
> 关键结论均有代码行号或运行台账支撑。

---

## 7.1 问题定义与评价口径

### 任务

对下一期 5 个位置分别输出 0–9 的概率分布，并交付每位 Top-8：

```
输入: 历史开奖序列 + 特征矩阵 X_t
输出: P(y_{t+1}=d | X_t), d∈{0..9}, 位置 ∈ {wan,qian,bai,shi,ge}
交付: 每位 top-8 号码池
```

### 评价指标

| 指标 | 定义 | 随机基线 |
|---|---|---|
| Top-1 | 实际号码在首位 | 0.10 |
| Top-3 | 实际号码在前 3 | 0.30 |
| Top-8 | 实际号码在前 8 | **0.80** |
| log score | `-log p(actual)` | `ln 10 ≈ 2.3026` |
| Brier | 多分类 Brier | 0.9（均匀） |

`0.80` 是「10 选 8」的零假设参照，不是能力上限。真正要学的是**哪 2 个数字该被排除**：
若模型给出的 8 码集合真实覆盖概率为 `1 - q`，则 Top-8 命中率 = `1 - q`。
当前系统的大部分工作，本质上是在估计「排除哪两个」。

### 最新实证读数（2026-11-13）

来源：[logs/accuracy_control_latest.md](../../logs/accuracy_control_latest.md)

| 口径 | N | Top-8 | z | 判定 |
|---|---:|---:|---:|---|
| 万位（全窗） | 190 | 0.7316 | -2.36 | ACTION |
| 千位 | 190 | 0.7895 | -0.36 | HEALTHY |
| 百位 | 190 | 0.8053 | +0.18 | HEALTHY |
| 十位 | 190 | 0.8263 | +0.91 | HEALTHY |
| 个位 | 190 | 0.7684 | -1.09 | WARNING |
| 全体 | 950 期位 | 0.7842 | -1.22 | WARNING |
| 近 60 期 | 300 期位 | 0.7600 | -1.73 | WARNING |
| 契约锁后 | 175 期位 | 0.7600 | -1.32 | WARNING |

解读：

- 全体 0.7842 低于 0.80，但 z=-1.22 未达显著；不能据此断言「模型有害」，
  但也不能说「已跑赢基线」。
- **万位 z=-2.36 是当前最明确的告警**：该位置的排除集合可能系统性偏错。
- 近 60 期与契约锁后均为 0.76，提示近期/新契约下表现弱于全窗。

### 最新学习契约

来源：`models/super_learning_state.json`

```
cycle=2026302
action=full_retrain
confidence=0.7725
context_fresh=true
gates: evidence=true, signal=false, risk=false, cooldown=true, context=true
evidence: sample_size=20, mean_top8_accuracy=0.764667,
          volatility=0.007333, drift_level=severe, signal_verdict=BELOW_GATE
```

含义：

- 结构突变监测判定 `severe`，因此动作走 `full_retrain` 分支；
- 但 `signal=false`、`risk=false`，`auto_apply_allowed=false`，
  所以该重训建议**只记录、不自动落地**；
- 这是当前设计的常态：学习契约更多是「审计与建议」，不是「自动改模型」。

---

## 7.2 特征系统

### 7.2.1 流水线

[FeatureEngineerV9.extract_all_features](../../src/core/features/engineer.py#L2344)：

```
输入 df (period, wan..ge, date)
  → 缓存键（输入指纹 + select_top + 方法 + 开关 + 契约哈希）
  → 21 组特征并行/串行计算
  → 契约锁（若 honor_contract）
       - 注入 swb_*（25 列）
       - 若 cyclic 开启则注入 cyc_*
       - 读取 latest.json 的 171 列
       - 缺失列补 0，多余列丢弃；保留 period/date/full_number/wan..ge
  → 否则 RFE/模型选择（select_top）
  → NaN 护栏（部分 NaN 填 0；全列 NaN 保留暴露）
  → scaler（可选）
  → drift detector（可选）
  → cyclic 注入（若开启）
  → swb 注入（若未在契约锁阶段注入）
  → R8 遗漏池 ride-along 列（契约外，仅观测）
  → 输出
```

### 7.2.2 21 组特征

生产配置 [models/feature_config_v9.json](../../models/feature_config_v9.json) 中，除 `deep_learning` 外全部启用：

| 组 | 内容（概述） |
|---|---|
| `volatility_range` | 波动率移动范围、黄金分割、极值/动量整合 |
| `entropy` | 滚动熵 |
| `markov` | 马尔可夫转移/条件概率（含因果版） |
| `chaos` | Hurst/Lyapunov |
| `fourier` | 傅里叶周期分量（含因果版） |
| `cross_correlation` | 跨位置互相关（含因果版） |
| `extreme` | 极值/分位 |
| `pattern` | 连号/重复等形态 |
| `momentum` | 动量 |
| `garch` | GARCH 波动率 |
| `granger` | 格兰杰因果 |
| `time_series` | 滚动统计/趋势/自相关 |
| `statistical` | 偏度/峰度/分位等 |
| `nonlinear` | 非线性变换/交互 |
| `pattern_recognition` | 形态识别 |
| `pl5_specific` | 排列五专用（和值/跨度/奇偶/大小等） |
| `deep_learning` | LSTM 类特征（**关闭**） |
| `cross_period_state` | 跨期位置状态（配置启用） |
| `cross_period_dynamic` | 跨期动态交互增强 |
| `centroid` | 质心/速度/加速度/方向一致性 |
| `pl5_basic_patterns` | 奇偶/大小/质合/重复/相邻五指示 |

### 7.2.3 契约锁

- 真源：`models/feature_versions/latest.json`，当前 `feature_count=171`，
  `version_id=v20261113_001810_3b467893`。
- 锁定发生在 **RFE 之前**（2026-10-06 事故修复）：先注入 `swb_*`，再按契约列裁剪；
  否则 RFE 会先裁掉 swb 列，导致契约永远缺失、回退 RFE、特征集漂移。
- `purge_ridealong_from_contract()` 剔除 15 个 R8 遗漏池列（`*_omission_cur/mean100/max100`），
  防止 186 维模型覆盖 171 维契约。
- 预测期 `_align_features_to_model()`：
  - 缺失 >20% → `refused` → 抛 `FeatureContractError`，任务失败；
  - 输入为空/0 维 → `invalid` → 标记 `contract_failure` 并回退均匀分布。

### 7.2.4 特征工程的风险

| 风险 | 说明 |
|---|---|
| 维度/样本比 | 171 特征 × 5 位置，样本约数千期；树模型容易记住噪声 |
| 多组高度相关 | 滚动统计/动量/极值之间强相关；`decorrelate` 只剪枝部分 |
| 选择偏差 | RFE 在全量数据上做选择，再用于 OOS 评估，存在信息泄漏风险；代码用独立验证模型缓解，但特征选择本身仍是全量 |
| 组开关双源 | `model_config.yaml` 的 `feature_engineering.feature_groups` 与 `models/feature_config_v9.json` 可能不一致，生产实际读后者 |
| 未来函数 | 已用因果版 markov/fourier/cross_correlation 修复；仍需每次新增特征时审计 |
| 遗漏池污染 | 已有单一真源剔除；新增类似列必须遵守 |

---

## 7.3 六模型组合

### 7.3.1 总表

| 模型 | 实现 | 训练内容 | 推理输出 | 实际作用 | 主要限制 |
|---|---|---|---|---|---|
| `stacking` | RF + LightGBM，Logistic 元学习 | 端到端 | 10 维概率 | **唯一真正利用 171 维特征的模型** | 树模型对高维弱信号易过拟合；时序 CV 仍可能泄漏 |
| `hmm` | 自实现 GMM-HMM | EM（BIC/AIC 选状态） | 10 维概率 | 捕捉离散序列的 regime | 序列短（近 10 期）、状态数少、假设强 |
| `copula` | Gaussian/t/Clayton/Gumbel | Kendall τ + 参数拟合 | 联合概率→条件调整 | 跨位置联合依赖 | τ≈0 时退化为单调斜坡（结构性伪信号）；常被弃权 |
| `bsts` | 自实现贝叶斯结构时序 | 后验采样/趋势/季节 | 10 维概率 | 2026-09-06 起实际是 **Dirichlet-多项式后验**（历史频率平滑） | 已不再是趋势/季节预测；命名与实现不符 |
| `mamba` | 纯 numpy Selective SSM | **只训练分类头** | 10 维概率 | 随机特征变换 + 线性头 | block 参数冻结；表征能力有限 |
| `itransformer` | 纯 numpy 倒置注意力 | **只训练分类头** | 10 维概率 | 随机特征变换 + 线性头 | block 参数冻结；输入投影需持久化 |

### 7.3.2 Stacking

[StackingEnsemble](../../src/core/models/enhanced_predictor.py#L310)：

- 基学习器：`RandomForestClassifier` + `LGBMClassifier`（可选 XGBoost）；
- 元学习器：LogisticRegression / SGD ElasticNet；
- `TimeSeriesSplit(n_splits=5)` 生成 OOF 概率；
- 元特征：各基模型的 10 维 OOF 概率（可选增强元特征）；
- 类别权重：`balanced`；
- 时间权重：线性斜坡 `1 + α * (i/(N-1))`，α 默认 0.2；A/B treatment 时 0.6；
- 滚动训练窗口：默认 0（全量），可配 `rolling_train_window`。

> 关键点：Stacking 是当前组合中唯一「输入 171 维特征、端到端训练」的模型，
> 因此融合的实际信息量主要来自它。

### 7.3.3 HMM

[HiddenMarkovModel](../../src/core/models/advanced_sequence.py#L21)：

- GMM 发射（`sklearn.mixture.GaussianMixture`）；
- 状态数默认 4（训练时尝试 3/4/5，按 BIC 选）；
- 混合数默认 2（尝试 2/3）；
- 前向滤波最后 3 步，输出各状态发射概率加权；
- 输入是单位置数字序列（`seq = y_all`）。

限制：

- 只建模「数字序列的 regime」，不利用 171 维特征；
- 序列长度有限，GMM 在 0–9 离散值上表达能力弱；
- 状态数选择在训练集内完成，存在选择偏差。

### 7.3.4 Copula

[MultivariateCopula](../../src/core/models/advanced_sequence.py#L485)：

- 拟合 5 位置联合分布；
- 支持 Gaussian/t/Clayton/Gumbel；
- 推理时对每个候选 digit 计算 `get_joint_probability`，再归一化成 10 维条件分布；
- 训练期计算 Kendall τ 显著性，写入 `copula_tau_sig`。

限制（代码注释已明确记录）：

- 生产 `max|rho_offdiag|≈0.025`，Gaussian copula 在 ρ≈0 时 `log c(u)` 对目标坐标严格单调，
  Top-8 必然退化为 `[0..7]` 或 `[9..2]` 的单调斜坡；
- 这是**结构性伪信号**，不是编码 bug；
- 预测期若输出常数分布（`ptp<1e-9`），融合代码会把该模型权重置 0（弃权）。

### 7.3.5 BSTS

[BayesianStructuralTimeSeries](../../src/core/models/advanced_sequence.py#L1231)：

- 类内仍有趋势/季节/异常/后验采样/谱分解等能力；
- 但 2026-09-06 B 方案重构后，`predict()` 的实际返回是
  **Dirichlet-多项式后验**：`P(d) = (n_d + 1) / (N + 10)`；
- 也就是说，融合中的 `bsts` 分量本质上是「历史频率的平滑版本」，不是趋势预测。

> 这解释了为什么它的输出通常接近均匀：历史频率在长期确实接近 0.1。

### 7.3.6 Mamba / iTransformer

| 项 | Mamba | iTransformer |
|---|---|---|
| 结构 | 2 层 Selective SSM，d_model=32，d_state=8，seq=20 | 2 层倒置注意力，d_model=32，2 heads，d_ff=64，seq=20 |
| 训练 | 20 epochs，Adam，交叉熵 | 20 epochs，Adam，交叉熵 |
| 实际更新参数 | `head_W/head_b` | `heads_W/heads_b` |
| 冻结参数 | embedding、position embedding、Mamba blocks | var embedding、attention blocks、FFN |
| 推理确定性 | dropout 显式关闭；代码指纹校验存量模型 | dropout 显式关闭；输入投影持久化 |

结论：这两个模型不是「训练好的深度时序模型」，而是「随机特征 + 线性分类头」。
它们能提供一定的集成多样性，但不能被当作强表征模型。升级方案会把这一点作为
「要么真训练、要么降级为 challenger」的决策点。

### 7.3.7 不确定性与校准

| 模块 | 作用 | 生产状态 |
|---|---|---|
| `EnhancedBayesianQuantifier` | 不确定性量化 | 初始化，参与预测元数据 |
| 逐模型推理校准 | itransformer 过度自信修复等 | 可配置，失败回退 as_is |
| `mc_uncertainty` | MC-Dropout 期级 EPU | **影子**，默认 `enabled=false` |
| `conformal_set_builder` | 共形集合 | 可配置 |
| `calibration_matrix` | 校准矩阵 | 可配置 |
| `strict_scoring` | log score/Brier/收缩诊断 | 评估工具 |

---

## 7.4 训练与推理

### 7.4.1 训练主流程

[run_train](../../src/app/tasks/training.py#L23)：

```
update_data
→ _get_best_feature_config(force_validate=True)
→ extract_all_features(honor_contract=True)
→ purge_ridealong_from_contract
→ _load_or_run_hyperparams  (默认每周期重跑，约 15min)
→ apply_training_guidance  (K5 通道，默认 OFF)
→ SelfLearningSystem.decide_learning_action
→ 读取上一周期 SuperLearning 契约
→ 决定 training_action:
     incremental_retrain / full_retrain / monitor_and_validate
→ EnhancedPL5Predictor.fit
→ validate_candidate_model
→ save_models
→ 独立验证模型做样本外 Top-1 回测
→ （可选）有界强化训练，最多 1 轮
```

关键细节：

- 时序对齐：`X = X_all[:-1]`，`y = y_all[1:]`，即用第 i 期特征预测第 i+1 期；
- 验证集：留出最近 `verification_window=min(20, N-1)` 期，训练独立 `val_predictor`，
  避免在训练集内回测；
- 增量训练：仅对支持增量的模型；Mamba/iTransformer 若代码指纹过期会强制重建；
- 候选校验：`validate_candidate_model()` 不通过则抛 `ModelError`，不保存。

### 7.4.2 超参优化

- `_load_or_run_hyperparams()` 读取 `models/best_hyperparams.json`；
- `hyperparam_tuner` 缓存天数 0，因此每个日循环都会重跑；
- 搜索结果注入 `ModelConfig` 后用于训练。

### 7.4.3 推理主流程

[EnhancedPL5Predictor.predict](../../src/core/models/enhanced_predictor.py#L2714)：

```
SSL 上下文一致性校验（默认关闭）
→ 可选叠加动态权重
→ 特征对齐
→ 逐位置:
    p_stacking = StackingEnsemble.predict_proba_position
    p_hmm      = HMM.predict_proba(seq[-10:])
    p_bsts     = BSTS.predict(1)[0]        # Dirichlet 后验
    p_copula   = copula 条件概率（ρ≈0 时常为均匀）
    p_mamba    = Mamba.predict_proba(seq)
    p_itransformer = iTransformer.predict_proba(data)
    → 逐模型校准
    → 权重解析（模型权重/策略/RL/动态）
    → 弃权模型权重置 0
    → p_fused = Σ w_i p_i
    → p_scaled = p_fused^(1/T), T=0.5+1.5*H_norm
    → p_voted = _top_k_voting(all_probs, weights, top_k=10)
    → p_final:
         consensus: cnt*10 + (9-avg_rank), 归一化
         weighted:  0.65*p_scaled + 0.25*p_voted, 归一化
    → 反饥饿（仅退化位）
    → top3_gap（当前 temperature=1.0，无操作）
    → SWB 混合（α≤0.20）
    → 人工校正（有界）
    → top_k=8
```

### 7.4.4 融合权重来源与优先级

`_legacy_resolve_fusion_weights()`（[L4273](../../src/core/models/enhanced_predictor.py#L4273)）优先级：

1. `model_weights`（调用方显式传入，最高）；
2. `self._strategy_weights`（深度策略优化选中策略）；
3. RL 优化器权重（仅 `PL5_RL_EXPERIMENTAL=true` 且已训练）；
4. `self._get_dynamic_weights(...)`（默认路径）。

`self.weights` 在预测前还会被 `_apply_dynamic_weights_if_enabled()` 依次覆盖：

1. `regret_weights.json`（若 `regret_apply=true` 且新鲜）；
2. `regime_state.json`（若 `regime_apply=true` 且 WEAK_SIGNAL/BREAKOUT）；
3. `applied_strategy_weights.json`（仅 A/B RUNNING）；
4. `experience_replay_policy.json`（经验回放提权/降权）。

融合仲裁（[fusion_arbitration.json](../../config/fusion_arbitration.json)）：

- 当前 `enabled=true, mode=strategy_override`；
- `strategy_override` 是 identity passthrough，数值与 legacy 基线逐位一致；
- 其余候选（RL、dynamic、weight_set、applied_strategy、evaluation_feedback）只入台账，
  不改变最终权重；
- 台账：`logs/fusion_weight_arbitration_<cycle>.jsonl`。

### 7.4.5 关键融合公式

**加权融合**（`PL5_FUSION_MODE=weighted`）：

```
p_fused = Σ_i w_i * p_i / Σ w_i          (弃权模型 w_i=0)
p_scaled = softmax(log(p_fused) / T)      (T = 0.5 + 1.5 * H_norm)
p_voted  = top-k voting distribution      (k=10, rank weights 0.5/0.3/0.2)
p_final  = normalize(0.65 * p_scaled + 0.25 * p_voted)
```

注意：0.65 + 0.25 = 0.90，归一化后真实权重约为 0.722 / 0.278；
`consistency` 分量已在 2026-10-24 剔除（名义 0.10，实际占比 ~39%，会破坏概率语义）。

**共识融合**（默认 `consensus`）：

```
cnt[d]     = 被多少个模型选入 top8
rank_sum[d]= 各模型中的名次之和
avg[d]     = rank_sum[d] / cnt[d]
score[d]   = cnt[d] * 10 + (9 - avg[d])   (cnt=0 → 0.001)
p_final    = score / Σ score
```

实测（345 位次 / 69 期，6 模型齐全）：

| 方案 | Top-8 |
|---|---:|
| weighted | 0.7594 |
| 纯 top-k voting | 0.7594 |
| consensus | **0.8029** |

McNemar p=0.1006，未达显著；属于方向性证据，已上线并保留 `PL5_FUSION_MODE=weighted` 回退。

**反饥饿**：

- 触发：`min(p_final) < STACKING_MIN_PROB` 或 `min/max < STACKING_MIN_RATIO`；
- 只把饥饿 digit 抬到下限，再从健康位按比例扣减，保持 sum=1；
- 健康位相对结构零失真。

**SWB 混合**：

```
p_short = uniform; over_digits += 0.25; under_digits -= 0.20; clip 0.03; normalize
α = min(α_max, α_max * s_norm), α_max=0.20
p_final = normalize((1-α) * p_final + α * p_short)
```

- 平静期 α=0；
- `pattern_exhausted`（回文/长连号走完）时跳过提权；
- 监测器的 `gain_p/adj_p` 多为不显著，SWB 是「变化感知」而非「确认信号」。

---

## 7.5 学习闭环

系统里有 6 条相互衔接的闭环，强度从「硬」到「软」排列：

### 7.5.1 反馈闭环（数据层）

```
data_fetch
→ 上一期开奖入库
→ task_feedback_learning
→ FeedbackAnalyzer.analyze_strategy_performance
→ 逐位置/逐模型命中、问题识别、walk-forward edge
→ models/evaluation_feedback.json + feedback_learning_history.json
```

### 7.5.2 评估闭环（周期层）

```
task_evaluate
→ 读取 prediction_archive
→ Top-1/3/5/8、逐位、逐策略
→ 三次佐证/一致性
→ evaluation_feedback.json
→ 下一周期训练读取（如 RFE 更优则沿用）
```

### 7.5.3 自学习建议闭环（SelfLearningSystem）

输入：`learning_history`、`model_position_hits`、告警、趋势、弱点。
输出：结构化 `OptimizationSuggestion`（参数/数据/模型/策略/经验回放/方向卡等）。

关键判据：

- `should_trigger_retrain()`：
  1. Top-8 < 0.74 → `_retrain_gate`（N≥200、z≤-1.96 才放行）；
  2. Mann-Kendall 显著下降；
  3. 下降且综合分 <0.40；
  4. 历史均值跌幅 > 动态阈值；
  5. URGENT 告警 → 同样过 `_retrain_gate`。
- `decide_learning_action()`：规则化动作，输出 `confidence`/`rationale`/`evidence`；
- `apply_suggestion()`：
  - 参数类建议可改配置；
  - `advisory_only` 类别默认拒绝，需 `human_approved=True`；
  - 人工校正写入 `logs/applied_corrections.json`，幅度封顶 0.05，30 期过期；
  - 回滚：删除对应条目。
- `auto_apply_suggestions()`：受 confidence/priority/白名单/A-B 门控。

> 注意：`decide_learning_action()` 的 `confidence` 很多时候是构造处先验常量
> （0.50/0.55），不是由证据计算；代码已在 2026-11-03 加 `confidence_kind=prior_fixed`
> 标注。看到 confidence 时不要误读为实测置信。

### 7.5.4 统一学习契约（SuperLearningCoordinator）

见 [04 关键类](04-key-classes.md#superlearningcoordinator)。

流程：

```
主链末尾 task_learning_contract
→ EvidenceGuard 校验 8 源新鲜度/周期
→ 读取 signal/horizon/structural_break/feedback/self_evolution/OC
→ SuperLearningCoordinator.evaluate(idempotent_same_cycle=True)
→ 每周期仅 1 条记录
→ 下一周期 run_train 读取 load_previous_decision
```

动作空间：

| action | 触发 | 生产效果 |
|---|---|---|
| `observe` | 关闭/漂移 severe 且冷却中 | 无 |
| `collect_more_data` | 证据不足/上下文不新鲜 | 无 |
| `validate_signal` | 信号未过 | 无 |
| `monitor_and_validate` | 全门通过但置信不足 | 无 |
| `incremental_retrain` | 全门通过且 confidence≥0.65 | 仅当 `auto_apply && canary_passed` |
| `full_retrain` | 漂移 severe/critical 且冷却通过 | 仅当 `auto_apply && canary_passed` |

当前配置 `auto_apply=false`，因此重训建议不会自动落地。

### 7.5.5 自进化闭环（SelfEvolutionEngine）

[engine.py](../../src/core/adaptive/engine.py#L37)：

```
漂移检测 → 学习模式（normal/conservative/aggressive）
→ 自适应学习率（余弦/重启/warmup）
→ 策略动态切换/组合
→ 模型解释器（permutation importance）
→ self_evolution_log.json
```

每段独立 try/except，单段失败不影响整体。

### 7.5.6 经验回放与反事实闭环

[experience_replay.py](../../src/core/learning/experience_replay.py)：

- `training_records.jsonl`：每次训练的特征组/策略/契约；
- `prediction_records.jsonl`：每期预测的 Top-k/真实开奖/命中；
- `merit_ledger.json`：按特征组/策略/模型聚合，Wilson 95% 下界；
- `sync_experience_replay_policy()`：生成提权/降权决策；
- 预测器读取 `logs/experience_replay_policy.json` 调整融合权重（有界 + 全降保护）。

[counterfactual_ledger.py](../../src/core/learning/counterfactual_ledger.py)：

- 记录每次「采纳/跳过」建议及当时阈值；
- 与真实战绩 JOIN，比较采纳组 vs 跳过组；
- 用 RDD 思路检验阈值是否在误杀好建议；
- 只读分析，不直接改生产开关。

### 7.5.7 信号/结构门控

| 模块 | 作用 | 当前状态 |
|---|---|---|
| `signal_gate` | 逐期判断「本期是否有信号」，高信号期才提权/锐化 | 启用，`gate_mode=max` |
| `horizon_drift` | 多视界分布漂移 | 启用 |
| `structural_break_monitor` | 短窗卡方/FDR + 条件可预测性 | 启用 |
| `iid_breakout_monitor` | iid 破缺 | 启用 |
| `changepoint_ledger` | 变化点台账 | 启用 |
| `direction_arbiter` | 方向仲裁（revert/momentum/regime） | 旁路 |
| `orientation_head` | 取向特征影子 | 影子 |
| `local_state_kinetics` | 局部状态动力学 | 旁路 |
| `regime_exploiter` | 制度利用 | 旁路 |

---

## 7.6 门控与统计纪律

### 7.6.1 信号门

`gate_mode=max`（默认）：

- 统计量：网格标准化超额的 max；
- 零分布：参数化 bootstrap（`hit ~ Bernoulli(baseline)`，与 score 独立）；
- `p_max` 用 mid-p：`(0.5 + #{null>obs} + 0.5*#{null==obs}) / (1+n_sim)`；
- `edge_detected = p_max < alpha`；
- 实测 FPR≈5.5%（Wilson CI 覆盖名义 5%）。

`gate_mode=legacy`：

- FDR-BH ∧ 标签置换双门；
- α_eff 实测≈0.67%，保守。

语义：verdict 是**准入闸门**，不是真伪判官；`BELOW_GATE` 不等于「判死」。

### 7.6.2 结构突变

[StructuralBreakMonitor](../../src/core/analysis/structural_break_monitor.py#L190)：

- Layer B：窗口边际卡方 + FDR，记录「最近 N 期频率是否偏离均匀」；
- Layer C：条件可预测性，walk-forward OOS；
- Layer D2：方向判别（revert/momentum/regime）；
- Layer D4：回复力总闸（VR/Hurst）；
- 输出 `over_digits/under_digits/current_S/structure_level`。

代码注释明确记录：

- 偏振真实可测，但**无记忆、无回复力**（ACF |≤0.033|，Hurst 0.505–0.522）；
- 押热/押冷命中率在 0.790–0.810，最低 p 值方向相反 = 噪声特征；
- 因此 SWB 只做「变化感知 + 有界混合」，不宣称预测增益。

### 7.6.3 证据与风险门

- `EvidenceGuard`：8 源，26h 新鲜度；必需源不新鲜 → `context_fresh=False` →
  `collect_more_data`；
- `SuperLearningCoordinator` 风险门：
  - 漂移 severe/critical → 直接走 full_retrain/observe；
  - 波动率上限（Top-8 0.25 / 旧 0.08）；
  - 策略集中度 ≤0.8；
  - LR 变化 ≤0.2；
- 冷却门：同周期不重复评估。

### 7.6.4 科研四重门

`src/research/experiment_runner.py`：

1. OOS 命中；
2. 二项检验；
3. FDR-BH；
4. 标签置换零分布。

新逻辑/特征必须四门全过才可能进入生产；生产日循环 `research_sweep.enabled=true` 时每晚扫描。

---

## 7.7 当前模型的实际有效组成

把代码事实合并后，融合中真正提供信息的成分大致是：

| 成分 | 信息量 | 说明 |
|---|---|---|
| Stacking（RF+LGBM） | 高 | 唯一端到端使用 171 维特征 |
| HMM | 中低 | 仅序列 regime，短窗口 |
| BSTS（Dirichlet 后验） | 低 | 历史频率平滑，接近均匀 |
| Copula | 极低/弃权 | ρ≈0，常输出常数分布被置 0 |
| Mamba | 低 | 随机 SSM 特征 + 线性头 |
| iTransformer | 低 | 随机注意力特征 + 线性头 |

因此，当前系统的「智能」主要来自：

1. **特征工程 + LightGBM/RF Stacking**；
2. **共识/加权融合的集成稳定性**；
3. **反饥饿/校准/温度等数值护栏**；
4. **信号/结构/学习契约的治理框架**（更多是「不犯大错」而不是「发现强信号」）。

---

## 7.8 根因诊断

### 7.8.1 为什么 Top-8 跑不赢 0.80？

- 在无信息零假设下，任何 8 码集合的期望命中率都是 0.80；
  只有「排除的 2 个数字真实概率和 <0.2」时才会跑赢。
- 当前模型分布熵≈0.995（接近均匀），Top-8 边界 margin 常为 1e-3 量级
  （O-15 告警），说明模型对「哪两个该排除」几乎没有稳定判断。
- Stacking 在高维弱信号上容易学到噪声；HMM/BSTS/Mamba/iTransformer 的有效信息更少；
  Copula 常弃权。融合后的排序接近随机扰动。
- 万位 z=-2.36 提示该位置可能存在系统性排除偏差（需要按位置单独诊断）。

### 7.8.2 为什么学习闭环没有明显提升？

- `auto_apply=false`：重训/调参建议大多不落地；
- 信号门 `BELOW_GATE`：没有可拒绝零假设的证据，动作停在 `validate_signal`/`collect_more_data`；
- 学习契约的 `confidence` 常是先验常量，不是证据强度；
- 经验回放的提权/降权作用在融合权重上，但当各模型都接近均匀时，改权重对 Top-8 影响有限；
- 多轮评估/选择/调参共享同一段历史，存在选择偏差；系统用 OOS/置换/FDR 缓解，
  但仍难以在小样本上稳定发现弱信号。

### 7.8.3 工程性根因

- 4 个超大文件导致修改风险高，实验迭代慢；
- 手写深度模型没有真正训练表征；
- 单机串行预测限制吞吐；
- 双配置源/文档口径不一致增加误操作；
- 大量旁路模块只写不读（虽有 state_registry 标记，仍增加维护成本）。

---

## 7.9 对升级的启示

1. **先把「排除 2 个数字」作为独立任务评估**：exclusion precision/recall、
   被排除数字的真实概率和、Top-8 边界 margin。
2. **优先做校准与收缩**：在无信号时主动回到均匀，避免把噪声当信号；
   用 log loss/Brier/ECE 作为主指标，Top-8 作为产品指标。
3. **深度模型要么真训练、要么降级**：当前 Mamba/iTransformer 的头-only 训练
   不应占用 6 模型契约的固定权重。
4. **特征做减法**：按组做 OOS 消融，保留有增量信息的组；用层次先验收缩
   代替 171 维硬选择。
5. **把「信号检测」与「预测」分开**：没有信号时输出均匀/低置信，
   有信号时再提权；这比强迫每期都给尖峰更诚实。
6. **治理框架是资产**：四重门、证据守卫、学习契约、经验回放、反事实台账
   应保留并强化，而不是推翻重来。

具体升级路线见 [08-upgrade-plan.md](08-upgrade-plan.md)。
