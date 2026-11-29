# PL5 智能学习模型升级实施路线图与验收标准

> 文档日期：2026-11-13  
> 依据：[09 深度分析报告](09-detailed-analysis-report.md)、[08 升级建议](08-upgrade-plan.md)  
> 定位：把「建议」转成可执行的任务、里程碑、门禁与回滚方案  
> 约束：不预设时间表；以「里程碑 + 进入/退出条件 + 验收证据」推进  
> 纪律：所有影响预测数值的改动必须可回退；未过门禁不得进入生产

---

## 0. 使用说明

### 0.1 本路线图解决什么问题

报告指出的核心矛盾是：

1. 工程底座成熟，但模型边际未被统计证实；
2. 六模型中真正有效的信息主要来自 Stacking；
3. 学习契约从未自动落地（67 条契约，0 条 `auto_apply`，0 次 signal 通过）；
4. Top-8 指标方差大（当前 MDE≈10.37pp），不足以支撑“小改进”的判定。

因此路线图不以“上线更多模型”为目标，而以：

> **先建立可信测量 → 再校准概率 → 再用低方差 challenger 竞争 → 最后才做在线适应与深度模型。**

### 0.2 推进方式

- 每个里程碑（M0–M5）有明确的**进入条件、交付物、退出条件、验收门禁**；
- 每个任务有 ID、涉及文件、变更类型、验证方式、回滚方式；
- 任何实验先**预注册**，再运行，再看结果；
- 任何生产改动先 **shadow**，再 **canary**，最后才全量；
- 里程碑不通过，不进入下一阶段；允许回退到上一个稳定点。

### 0.3 规模标记

用 S/M/L 表示相对工作量，不代表时间：

| 标记 | 含义 |
|---|---|
| S | 单文件/小范围，低风险 |
| M | 跨 2–5 个模块，需要测试与影子验证 |
| L | 跨层改造，需要分阶段落地与回滚演练 |

---

## 1. 目标与成功定义

### 1.1 北极星指标

| 层级 | 指标 | 说明 |
|---|---|---|
| 概率质量（主） | OOS log loss | 对弱信号最敏感，作为升级主指标 |
| 概率质量（辅） | Brier | 与 log loss 互补 |
| 校准 | ECE | 概率是否诚实 |
| 产品 | Top-8 | 最终交付指标，但方差大，只作非劣/显著性判断 |
| 决策 | 排除集质量 | 被排除 2 数字的真实概率和、exclusion precision/recall |
| 稳定性 | 多窗口/多位置一致性 | 防止单窗口偶然 |
| 工程 | 延迟/内存/契约/回滚 | 不得因升级破坏运行 |

### 1.2 成功定义

升级成功的必要条件是**同时满足**：

1. OOS log loss 相对当前 champion 有统计显著的改善；
2. ECE ≤ 0.05；
3. Top-8 不劣于当前 champion（非劣界 1pp）；
4. 至少 3 个时间窗口/2 个位置方向一致；
5. 所有改动可回退，且经过 shadow/canary；
6. 运行健康、周期不变量、契约测试不退化。

> 不以“Top-8 提升多少 pp”作为唯一成功标准：当前 MDE 10.37pp，
> 小样本下 Top-8 的“提升”很容易是噪声。

---

## 2. 工作流与里程碑总览

### 2.1 七条工作流

| 工作流 | 代号 | 目标 |
|---|---|---|
| 测量与评估 | W1-MEAS | 统一指标、lockbox、实验注册、黄金回放 |
| 校准与收缩 | W2-CAL | 温度/向量校准、无信号收缩、BSTS/Copula 正名 |
| 模型竞争 | W3-CHAL | TabPFN v2/TabM/CatBoost challenger、特征组消融 |
| 在线与选择性 | W4-ONLINE | Hedge/EXP3、BOCPD/PELT、ACI、risk-coverage |
| 深度模型决策 | W5-DEEP | 真训练 Mamba-2/iTransformer/TCN，或降级/移除 |
| 工程治理 | W6-ENG | 配置单源、状态登记、异常分类、巨型文件拆分 |
| MLOps | W7-OPS | 实验跟踪、数据/模型版本、ONNX、可观测 |

### 2.2 里程碑依赖

```
M0 基线与测量
  ├─→ M1 校准与风险削减
  │      ├─→ M2 Challenger 竞争
  │      │      ├─→ M3 在线聚合与选择性预测
  │      │      └─→ M4 深度模型决策
  │      └─→ M5 工程与 MLOps（可与 M2/M3 并行，但不得改变预测口径）
  └─→ M5 工程与 MLOps
```

### 2.3 里程碑总表

| 里程碑 | 主题 | 规模 | 进入条件 | 退出条件（摘要） |
|---|---|---|---|---|
| M0 | 基线与测量 | M | 报告确认 | 指标/ lockbox/注册表/黄金回放就绪 |
| M1 | 校准与风险削减 | M | M0 通过 | log loss/Brier 改善、ECE≤0.05、Top-8 非劣 |
| M2 | Challenger 竞争 | L | M1 通过 | 至少 1 个 challenger 过门禁并完成 shadow |
| M3 | 在线与选择性 | L | M2 通过 | risk-coverage/漂移恢复优于固定权重 |
| M4 | 深度模型决策 | L | M2 通过 | 真训练胜出或永久降级/移除 |
| M5 | 工程与 MLOps | L | M0 通过 | 配置单源、状态登记、CI/注册表/文档就绪 |

---

## 3. 里程碑详细计划

## M0 — 基线与测量（必须先做）

### 目标

让“有没有变好”可判定；建立不参与调参的 lockbox 与可复现的基线。

### 任务

| ID | 任务 | 涉及文件/模块 | 类型 | 规模 | 交付物 | 验证 |
|---|---|---|---|---|---|---|
| M0-01 | 排除集指标模块 | 新增 `src/core/evaluation/exclusion_metrics.py` | 新增 | S | `exclusion_metrics(probs, y, k=8)`：排除概率和、precision/recall、Top-8 margin | 单测 + 手工样例 |
| M0-02 | 校准指标模块 | 新增 `src/core/evaluation/calibration_metrics.py` 或扩展 `strict_scoring.py` | 新增/扩展 | S | ECE、可靠性图、校准斜率/截距 | 单测 + 对照 sklearn |
| M0-03 | 统一评估报告 | `scripts/` 新增 `run_baseline_report.py` | 新增 | M | JSON+Markdown：log loss/Brier/ECE/Top-8/排除指标，按位置/窗口 | 可重复运行，哈希一致 |
| M0-04 | Lockbox 冻结 | 新增 `scripts/experiments/freeze_lockbox.py`、`config/experiment_registry.json` | 新增 | S | 最近 500 期冻结清单与哈希 | 任何训练/调参不得读取 lockbox |
| M0-05 | 实验注册表 | `config/experiment_registry.json` + `logs/experiments/` | 新增 | S | 预注册模板：假设/指标/样本/停止规则/负责人 | 每条实验有 ID 与状态 |
| M0-06 | 黄金回放 | `tests/golden/test_prediction_bitwise.py` | 新增 | M | 固定数据/种子，逐位对比预测 | CI 必须通过 |
| M0-07 | 基线看板 | `scripts/` 生成 `results/baseline_report_<date>.md` | 新增 | S | 当前生产 vs 均匀 vs 频率基线 | 三套读数齐全 |
| M0-08 | 现有台账接入 | `logs/accuracy_control_latest.md`、`models/system_health.json`、`models/super_learning_state.json` | 扩展 | S | 统一摘要 | 报告可追溯 |

### 退出条件

- 指标定义、公式、样本口径写入文档；
- lockbox 冻结且有哈希，训练/调参流程无法读取；
- 基线报告可重复生成（同输入同输出）；
- 黄金回放通过；
- 实验注册表至少登记 1 条待执行实验。

### 验收门禁

| 项 | 标准 |
|---|---|
| 指标覆盖 | 5 类指标全部有读数（log loss/Brier/ECE/Top-8/排除） |
| 可重复性 | 同数据/同种子两次报告数值一致 |
| Lockbox | 500 期，未参与任何选择；有哈希与访问审计 |
| 回放 | 固定样本预测逐位一致 |
| 文档 | 公式、口径、证据路径齐全 |

### M0 执行状态（2026-11-13）

已完成：

- M0-01：新增 `src/core/evaluation/exclusion_metrics.py`（Top-8 命中、排除概率和、margin、分位置汇总）。
- M0-02：复用 `strict_scoring` 的 log score/Brier/ECE；新增 `probability_calibration.py` 供 M1 校准使用。
- M0-03：新增 `scripts/experiments/run_baseline_report.py`，已生成生产/均匀/扩展频率三套基线。
- M0-04：新增 `scripts/experiments/freeze_lockbox.py` 与 `src/core/evaluation/lockbox.py`；已冻结 500 期
  （`experiments/lockbox/latest.json`，2025154..2026302）。
- M0-05：新增 `config/experiment_registry.json`、`register_experiment.py`；已登记 `EXP-20261113-01`。
- M0-06：新增 `tests/golden/test_fusion_determinism.py`（权重契约/投票/温度/未训练回退）。
- M0-07/08：基线报告含分位置与最近 60 期读数，并引用生产台账。

首轮基线发现（79 期可用样本，2026222..2026302）：

| 方案 | log loss | Top-8 | 排除概率和 | margin |
|---|---:|---:|---:|---:|
| production | 2.3238 | 0.7671 | 0.1555 | 0.0045 |
| uniform | 2.3026 | 0.8203 | 0.2000 | 0.0000 |
| frequency_expanding | 2.3028 | 0.7747 | 0.1927 | 0.0009 |

配对 log loss 差值（production - baseline）：uniform `+0.0212`（95% CI `[0.0008, 0.0406]`）、
frequency `+0.0210`（95% CI `[0.0017, 0.0397]`），CI 均不含 0。
该结果说明**在这段可用样本上生产融合显著差于均匀/频率基线**，需在 M1 复核并优先做校准/收缩。
样本仅 79 期且归档覆盖不完整（229 条归档中 150 条缺 10 维 fused_probs/未对账），
不得据此外推全历史；但足以支持“先校准、先收缩”的优先级。

**Lockbox 约束（重要）**：当前仅有 79 期可用预测归档，且全部落在刚冻结的 500 期 lockbox
（2025154..2026302）内。上述基线只作**描述性基线**，不得用于校准参数选择/模型选择。
M1 必须在 lockbox 之前的验证段重新生成预测（backtest）后再拟合校准，否则会把最终验收集
用于调参，破坏 lockbox 纪律。

尚未完成：

- M1-06（Mamba/iTransformer 零权重 shadow）尚未运行，需要真实预测路径。
- M1-07（万位专项诊断）仅完成分位置读数，尚未做特征组消融。

### M1 校准 CV 执行结果（2026-11-13）

新增 `scripts/experiments/run_calibration_cv.py`，在 79 期可用归档上做
walk-forward：min_train=30，OOS 测试 49 期；所有参数只用 `period < t` 的历史拟合。

| 方法 | log loss | ECE | Top-8 | Top-3 | Top-1 | Δ log loss vs raw [95% CI] |
|---|---:|---:|---:|---:|---:|---|
| raw | 2.3324 | 0.0506 | 0.7633 | 0.2857 | 0.0816 | - |
| temp_global | 2.3056 | 0.0225 | 0.7633 | 0.2857 | 0.0816 | -0.0269 [-0.0495, -0.0061] |
| shrink_global | 2.3060 | 0.0233 | 0.7633 | 0.2816 | 0.0816 | -0.0264 [-0.0488, -0.0057] |
| shrink_position | 2.3102 | 0.0215 | 0.7673 | 0.3020 | 0.0857 | -0.0223 [-0.0443, -0.0012] |
| freq_blend_global | 2.3047 | 0.0117 | 0.8122 | 0.3102 | 0.0980 | -0.0277 [-0.0484, -0.0082] |
| freq_blend_position | 2.3081 | 0.0065 | 0.8163 | 0.2939 | 0.1184 | -0.0243 [-0.0451, -0.0048] |
| uniform | 2.3026 | 0.0061 | 0.8245 | 0.3347 | 0.1061 | -0.0299 [-0.0556, -0.0062] |
| frequency_expanding | 2.3007 | 0.0237 | 0.8041 | 0.3184 | 0.1306 | -0.0318 [-0.0553, -0.0100] |

要点：

- 校准/收缩确实显著改善 log loss 与 ECE（CI 上界均 <0），但**没有创造新信号**；
- 生产概率向频率先验收缩的 λ 均值约 **0.855**（freq_blend_global），说明最优组合
  高度偏向频率先验；
- 纯频率在 log loss/Top-1 上仍略优，均匀在 Top-8/Top-3 上最高；
- 结论：当前生产融合的信息增量很弱，M1 的下一步应评估「频率 champion vs 生产+频率 blend」，
  而不是继续微调生产权重；
- 以上仍是开发期验证，最终结论需在独立 lockbox 上复核。

### 独立 lockbox 复核（2026-11-13）

独立集：500 期 lockbox 中 `period < 2026222` 的 **419 期**（2025154..2026221），
未被校准 CV 使用。比较 frequency / uniform / recency-weighted frequency：

| 方案 | log loss | ECE | Top-8 | Top-3 | Top-1 | 排除概率和 |
|---|---:|---:|---:|---:|---:|---:|
| frequency_expanding | 2.303766 | 0.000459 | 0.7890 | 0.2940 | 0.1064 | 0.191894 |
| uniform | 2.302585 | 0.000239 | 0.8062 | 0.3098 | 0.1002 | 0.200000 |
| recency_weighted_frequency | 2.316374 | 0.029357 | 0.7986 | 0.2969 | 0.0955 | 0.162513 |

配对 log loss 差值（N=2095 期位）：

- frequency − uniform：`+0.001181`，95% CI `[-0.000284, 0.002579]`
  → **不显著**，频率没有跑赢均匀；
- recency − frequency：`+0.012608`，95% CI `[0.006802, 0.018617]`
  → 近因频率显著更差；
- production 覆盖：**0 期**（该独立集早于生产预测归档），无法在此比较 production。

决策：`HOLD`，不晋升 frequency 为 champion。原因是：

1. 频率相对均匀的 log loss 差异不显著；
2. Top-8 0.7890 vs 0.8062，低于非劣界（-1pp）；
3. 近因频率显著更差；
4. 开发期 79 期上 frequency 的优势没有在独立集复现，说明该优势是样本特异性的。

结论：**当前没有可稳健晋升的 champion challenger**。下一步必须使用
prospective lockbox（未来期号）复核 production-vs-frequency；在此之前，
不应把 frequency 或任何 blend 写入生产。

### Prospective lockbox 与逐模型概率台账（2026-11-13）

已建立：

- `experiments/lockbox/prospective_20261113.json`：`start_period=2026303`，
  `min_periods_for_eval=30`，当前 `status=open`、`n_periods=0`。
- `scripts/experiments/build_prospective_lockbox.py`：建库/`--sync` 同步未来开奖期号。
- `scripts/experiments/run_prospective_lockbox_eval.py`：到期待开奖后比较
  production vs frequency vs uniform；当前输出 `NOT_READY`（尚未积累期号）。
- `src/core/models/model_probs_ledger.py`：逐模型概率台账，**default-off**；
  记录 6 模型 10 维概率、`weights_used/effective`、`fused_probs`、`final_probs`、
  `top_k`、temperature/fusion_mode，写 `logs/model_probs_ledger/model_probs_<date>.jsonl`。
  开启方式：`prediction_enhancements.model_probs_ledger_enabled=true` 或
  `PL5_MODEL_PROBS_LEDGER=1`；默认只记录 `period is not None` 的调用。
- `EnhancedPL5Predictor.predict` 已接入台账（只写不读、异常 fail-open），
  默认关闭时预测数值逐位不变。
- `scripts/experiments/run_model_probs_shadow.py`：M1-06 离线 shadow 评估。
  读取台账、每个 `(period, position)` 取最后一条，重算
  `zero_mamba / zero_itransformer / zero_both / no_copula / stacking_only /
  uniform_models`，与 `ledger_final` 比较 log loss/Top-8。
  当前台账为空，输出 `NOT_READY`；满 30 期后可直接运行。
  注意：除 `ledger_final` 外均为纯加权融合，不含 consensus/反饥饿/SWB。
- `config/state_registry.yaml` 已登记 prospective lockbox；巡检 `45/45 ok`。

后续操作：

```powershell
# 每个新开奖周期后同步
python scripts/experiments/build_prospective_lockbox.py --sync
# 达到 30 期且 production 归档覆盖后评估
python scripts/experiments/run_prospective_lockbox_eval.py --min-periods 30
```

---

## M1 — 校准与风险削减

### 目标

先让概率“诚实”，不追求命中率；在无信号时主动回到均匀，减少噪声放大。

### 任务

| ID | 任务 | 涉及文件/模块 | 类型 | 规模 | 交付物 | 验证 |
|---|---|---|---|---|---|---|
| M1-01 | 按位置温度校准 | `src/core/models/calibration_matrix.py` 或新增 `probability_calibration.py` | 扩展 | M | 每位置温度参数 + OOS 拟合 | ECE 改善；Top-8 非劣 |
| M1-02 | 向量/Dirichlet 校准 | 同上 | 扩展 | M | 向量缩放/Dirichlet 校准器 | 与温度对比 |
| M1-03 | 无信号收缩 | `enhanced_predictor.predict` 融合后 | 扩展 | S | `p'=(1-λ)p+λ/10`，λ 由 OOS 选择 | 平静期 log loss 改善 |
| M1-04 | BSTS 正名 | `advanced_sequence.py`、报告 | 扩展 | S | 报告标注 `frequency` 或实现真 BSTS | 行为/命名一致 |
| M1-05 | Copula 显式弃权 | `enhanced_predictor.py` 融合段 | 扩展 | S | τ 不显著 → 均匀 + 权重 0 + 审计字段 | 不再出现单调斜坡伪信号 |
| M1-06 | Mamba/iTransformer 零权重 shadow | `config/scheduler_config_v8.json` 或环境开关 | 实验 | S | `w=0` shadow 对照 | 只写台账，不改生产 |
| M1-07 | 万位专项诊断 | `scripts/analysis/` + 特征组消融 | 新增 | M | 万位偏差报告（特征/校准/数据） | ACTION 消失或原因明确 |
| M1-08 | 校准状态登记 | `config/state_registry.yaml` | 扩展 | S | `models/calibration_state.json` 登记 | 巡检通过 |

### 退出条件

- OOS log loss 相对 M0 基线改善，配对 bootstrap 95% CI 上界 < 0；
- ECE ≤ 0.05；
- Top-8 非劣（95% CI 下界 > -1pp）；
- 万位 ACTION 有明确结论（修复或确认数据事实）；
- 所有改动有开关，关闭后逐位回到 M0 基线。

### 验收门禁

| 项 | 标准 |
|---|---|
| 主指标 | log loss 点估计改善 ≥ 0.003，且 CI 上界 < 0 |
| 校准 | ECE ≤ 0.05；可靠性图无系统偏差 |
| 产品 | Top-8 非劣（Δ ≥ -1pp） |
| 稳健性 | 至少 3 个窗口/2 个位置方向一致 |
| 回滚 | 开关关闭后黄金回放逐位一致 |
| 运行 | 周期时间/内存不超过 M0 基线的 +10% |

---

## M2 — Challenger 竞争

### 目标

用低方差表格模型挑战 Stacking；以 log loss 选型，不以 Top-8 单选。

### 任务

| ID | 任务 | 涉及文件/模块 | 类型 | 规模 | 交付物 | 验证 |
|---|---|---|---|---|---|---|
| M2-01 | 统一模型接口 | 新增 `src/core/models/challengers/base.py` | 新增 | S | `ModelProtocol`（fit/predict_proba/save/load） | 适配器单测 |
| M2-02 | TabPFN v2 适配器 | `challengers/tabpfn_adapter.py` | 新增 | M | CPU/GPU 可选，版本固定 | 与 Stacking 同切分对比 |
| M2-03 | TabM 适配器 | `challengers/tabm_adapter.py` | 新增 | M | 参数高效 MLP 集成 | 同上 |
| M2-04 | CatBoost 适配器 | `challengers/catboost_adapter.py` | 新增 | S | 有序提升 | 同上 |
| M2-05 | Challenger 运行器 | `scripts/experiments/run_challenger.py` | 新增 | M | 统一日志/指标/台账 | 结果可复现 |
| M2-06 | 特征组消融 | 复用 `group_ablation.py` | 扩展 | M | 20 组特征 OOS 消融报告 | 组级增量明确 |
| M2-07 | 嵌套 CV/lockbox | `scripts/experiments/` | 新增 | M | 外层 lockbox、内层调参 | 无泄漏审计 |
| M2-08 | 影子对比 | `scripts/experiments/run_challenger_shadow.py` | 新增 | M | 30–60 期 shadow 台账 | champion 不变 |

### 退出条件

- 至少一个 challenger 在 lockbox 上 log loss 优于 champion；
- BH-FDR 校正后显著；
- Top-8 非劣；
- shadow 期无生产写入、无契约/延迟回归；
- 败者保留为对照，不删除。

### 验收门禁

| 项 | 标准 |
|---|---|
| 主指标 | challenger log loss 点估计改善 ≥ 0.005，BH-FDR q<0.05 |
| 产品 | Top-8 Δ ≥ -1pp |
| 稳健性 | 至少 3 窗口/2 位置一致 |
| 泄漏 | 特征/标签/时间切分审计通过 |
| 运行 | 推理延迟/内存 ≤ 预算（M0 基线 +20%） |
| 治理 | 预注册、lockbox、shadow 记录齐全 |

---

## M3 — 在线聚合与选择性预测

### 目标

在非平稳中自适应，并学会“何时相信模型”。

### 任务

| ID | 任务 | 涉及文件/模块 | 类型 | 规模 | 交付物 | 验证 |
|---|---|---|---|---|---|---|
| M3-01 | Hedge/EXP3 专家聚合 | 新增 `src/core/adaptive/online_experts.py` | 新增 | M | 按 log loss 更新权重 | 与固定权重对比 |
| M3-02 | BOCPD/PELT 变化点 | 新增 `src/core/analysis/bocpd.py` 或扩展 `changepoint_ledger.py` | 新增/扩展 | M | 变化点触发权重重置/降温 | 回放验证 |
| M3-03 | ACI 共形 | 扩展 `src/core/evaluation/conformal.py` | 扩展 | M | Top-8 集合覆盖保证 | 覆盖率校准 |
| M3-04 | Risk-coverage 门控 | 新增 `src/core/models/selective.py` | 新增 | M | 高置信期提权/低置信期收缩 | 曲线对比 |
| M3-05 | Canary/回滚 | `config/scheduler_config_v8.json` + 状态 | 新增 | S | canary 开关与自动回滚 | 演练通过 |
| M3-06 | 在线状态登记 | `config/state_registry.yaml` | 扩展 | S | `online_experts_state.json` 等 | 巡检通过 |

### 退出条件

- risk-coverage 曲线在 20%–60% 覆盖区间优于固定权重；
- 漂移期权重恢复速度可量化；
- ACI 覆盖率在目标 ±3pp；
- 仍受学习契约门控，不自动绕过 `auto_apply`；
- 回滚演练通过。

### 验收门禁

| 项 | 标准 |
|---|---|
| 选择性 | 高置信子集 log loss/命中率优于整体，覆盖率≥20% |
| 漂移 | 变化点后 N 期内权重恢复优于固定权重（N 预注册） |
| 共形 | 目标覆盖率 ±3pp |
| 安全 | 不影响 `send_report` 交付；不新增 critical 告警 |
| 回滚 | canary 失败自动回退，黄金回放通过 |

---

## M4 — 深度模型决策

### 目标

决定 Mamba/iTransformer 是“真训练”还是“永久降级/移除”。

### 任务

| ID | 任务 | 涉及文件/模块 | 类型 | 规模 | 交付物 | 验证 |
|---|---|---|---|---|---|---|
| M4-01 | 隔离环境 | `venv_torch` / 文档 | 新增 | S | 独立依赖，不污染生产 | 生产 venv 不变 |
| M4-02 | 真训练 Mamba-2 | `src/core/models/deep/`（新） | 新增 | L | 端到端训练脚本 | 与 champion 对比 |
| M4-03 | 真训练 iTransformer | 同上 | 新增 | L | 官方实现/自实现 | 同上 |
| M4-04 | TCN/GRU 基线 | 同上 | 新增 | M | 小模型基线 | 同上 |
| M4-05 | 决策规则 | 实验注册表 | 新增 | S | 胜出晋升/否则降级 | 预注册 |
| M4-06 | 降级/移除 | 融合权重/契约 | 变更 | M | 权重 0 或移出 6 模型 | 黄金回放 + 审计 |

### 退出条件

- 真训练模型在 lockbox 上 log loss 优于 champion（BH-FDR 显著）→ 晋升；
- 否则永久 shadow 或移出融合权重；
- 决策写入文档与注册表，不再反复“挂名”。

### 验收门禁

| 项 | 标准 |
|---|---|
| 胜出 | log loss 改善 ≥0.005，BH-FDR q<0.05，Top-8 非劣 |
| 可复现 | 固定种子/确定性算子，两次训练结果一致 |
| 资源 | 显存/时延在预算内 |
| 隔离 | 生产 venv 无 torch/TF 污染 |
| 决策 | 有明确“晋升/降级/移除”记录与回滚 |

---

## M5 — 工程与 MLOps

### 目标

让升级可持续、可复现、可审计。

### 任务

| ID | 任务 | 涉及文件/模块 | 类型 | 规模 | 交付物 | 验证 |
|---|---|---|---|---|---|---|
| M5-01 | 配置单源 | `config/model_config.yaml`、`feature_config_v9.json` | 重构 | M | 特征组/信号门唯一真源 | 启动冲突校验=0 |
| M5-02 | 状态登记 | `config/state_registry.yaml` | 扩展 | S | 新状态全部登记 | `check_registry` 通过 |
| M5-03 | 异常分类 | 关键路径 | 重构 | M | 明确异常类型/status | 关键路径无宽泛 catch |
| M5-04 | 巨型文件拆分 | 4 个大文件 | 重构 | L | 接口 + 分步拆分 | 黄金回放逐位一致 |
| M5-05 | 测试 marker | `tests/` | 扩展 | S | 分层运行 | unit/integration/e2e 可筛 |
| M5-06 | 零扇入治理 | `deliverables/module_inventory*` | 治理 | M | 消费者/保留依据清单 | 21 个 production 零扇入有结论 |
| M5-07 | MLflow/DVC/Optuna | 新增工具链 | 新增 | L | 实验/数据/模型版本 | 可复现实验 |
| M5-08 | ONNX/模型注册表 | 导出/注册 | 新增 | M | 推理加速/统一加载 | 与 pkl 数值一致 |
| M5-09 | 可观测 | OpenTelemetry/指标 | 新增 | M | traces/metrics/logs | 看板可用 |

### 退出条件

- 配置冲突为 0；
- 新状态全部登记；
- 关键路径异常类型明确；
- 巨型文件拆分后黄金回放通过；
- 至少 1 个实验可在 MLflow/DVC 中复现；
- 文档与代码同步。

### 验收门禁

| 项 | 标准 |
|---|---|
| 配置 | 启动冲突校验 0；effective_config hash 稳定 |
| 状态 | `state_registry --check` 通过 |
| 回归 | `pytest` 关键子集通过；黄金回放逐位一致 |
| 工程 | 关键路径无“失败即静默”的宽泛 catch |
| 复现 | 同代码/数据/配置可复现实验 |
| 文档 | Wiki/索引/报告同步更新 |

---

## 4. 验收标准总表

### 4.1 统计验收

| 指标 | 建议门槛 | 方法 | 备注 |
|---|---|---|---|
| OOS log loss | 点估计改善 ≥0.003（M1）/≥0.005（M2+），配对 bootstrap 95% CI 上界 <0 | 按时间配对，固定种子 | 主指标 |
| Brier | 不劣于 champion，优先改善 | 配对 bootstrap | 辅助 |
| ECE | ≤0.05；可靠性图无系统偏差 | 分箱 + bootstrap | 校准 |
| Top-8 | 非劣界 1pp（95% CI 下界 > -1pp） | 配对 McNemar/ bootstrap | 产品指标 |
| Top-8 优效 | 若宣称更优，McNemar p<0.05 | 配对 | 低功效，谨慎 |
| 排除集概率和 | 下降（OOS） | 配对 | 更直接的决策指标 |
| 风险-覆盖 | 高置信子集优于整体 | 曲线/AUC | M3 |
| 共形覆盖 | 目标 ±3pp | ACI | M3 |
| 多重比较 | BH-FDR q<0.05 | 全实验族 | 所有 challenger |

> 以上为建议值，必须在 M0 预注册时锁定；不得看到结果后再改门槛。

### 4.2 工程验收

| 项 | 标准 |
|---|---|
| 单测 | 新增模块有单测；关键路径覆盖 |
| 回归 | `pytest` 关键子集通过；无新增失败 |
| 黄金回放 | 关闭开关后逐位回到基线 |
| 契约 | 171 列、顺序、缺失补 0 不变 |
| 生产零写入 | 测试/影子不写生产台账（O-8 哨兵） |
| 延迟/内存 | 不超过 M0 基线 +10%~20%（按任务预注册） |
| 异常 | 关键路径不吞错；旁路 fail-open 有原因 |
| 状态 | 新状态登记；原子写；新鲜度阈值 |
| 配置 | 单一真源；冲突校验 0 |
| 文档 | Wiki/索引/实验注册表同步 |

### 4.3 运行验收

| 项 | 标准 |
|---|---|
| 日循环 | 26/26 成功；无 FAILED/BLOCKED |
| 周期不变量 | 6/6 通过 |
| 健康 | 不出现 critical；治理维不下降 |
| 告警 | 不新增 critical；warning 可解释 |
| 交付 | `send_report` 不延迟；邮件成功 |
| 回滚 | 演练通过；开关生效 |

### 4.4 治理验收

| 项 | 标准 |
|---|---|
| 预注册 | 每条实验有假设/指标/样本/停止规则 |
| Lockbox | 未参与调参；有访问审计 |
| 多重比较 | BH-FDR/族wise 控制 |
| 泄漏 | 特征/标签/时间切分审计 |
| 变更记录 | 变更说明、影响、回滚、证据 |
| 签署 | 算法/评估/平台/运维/Risk 至少相关方确认 |

---

## 5. 实验协议

### 5.1 预注册模板

每条实验必须包含：

```
experiment_id: EXP-YYYYMMDD-NN
hypothesis: 一句话可证伪假设
primary_metric: log_loss
secondary_metrics: [brier, ece, top8, exclusion_mass]
data_window: 起止期号 + lockbox 标记
train_valid_split: 时间切分方式
sample_size / power: 预期效应 + 最小样本
multiple_testing: BH-FDR 族
stopping_rule: 固定期数/序贯边界
decision_rule: 通过/不通过/继续
rollback: 开关/模型版本
owner: 负责人
status: draft/running/passed/failed/archived
```

### 5.2 三道验证

| 阶段 | 目的 | 规则 |
|---|---|---|
| Shadow | 不改生产，只记录 | ≥30–60 期（预注册），零生产写入 |
| Canary | 小流量/小比例 | 预注册比例/周期，自动回滚 |
| Full | 全量 | 通过 canary 且健康稳定 |

### 5.3 决策规则

- 主指标不显著 → 不通过（不得用 Top-8 单指标“翻案”）；
- 主指标显著但校准变差 → 不通过；
- 主指标显著、校准达标、Top-8 非劣 → 通过；
- 任何泄漏/契约/健康问题 → 立即停止并回滚；
- 败者归档，不删除证据。

---

## 6. 回滚与风险

### 6.1 回滚触发条件

| 条件 | 动作 |
|---|---|
| log loss 连续 3 周期恶化 >0.01 | 回滚到上一稳定模型 |
| ECE >0.08 | 关闭校准/回滚 |
| Top-8 30 期下降 >2pp | 回滚 |
| 契约失败/预测失败 | 回滚 + 告警 |
| critical 告警/周期不变量失败 | 回滚 + 停用实验 |
| 延迟/内存超预算 20% | 回滚 |

### 6.2 回滚手段

- 环境变量（`PL5_FUSION_MODE`、`PL5_FUSION_ARB`）；
- 配置开关（`fusion_arbitration.enabled`、`learning_contract.enabled`）；
- 模型版本回滚（`rollback_to_version`/`rollback_to_backup`）；
- 状态文件备份/恢复；
- 任务级关闭（`scheduler_config_v8` 的 `enabled`）。

### 6.3 风险登记

| 风险 | 影响 | 对策 |
|---|---|---|
| 过拟合 | lockbox 好、上线差 | 预注册、lockbox、嵌套 CV、强正则 |
| 多重比较 | 假阳性 | BH-FDR、族wise、e-values |
| 数据泄漏 | 虚高 | 时间切分、因果特征审计、泄漏测试 |
| 非平稳 | 权重大幅波动 | BOCPD/PELT、在线聚合、ACI |
| 依赖冲突 | torch 破坏生产 | 隔离 venv、ONNX、版本锁 |
| 运维复杂 | 新组件故障 | shadow/canary、fail-closed、回滚演练 |
| 口径漂移 | 报告误读 | 统一指标、报告标注“观测/显著/可落地” |
| 治理退化 | 自动动作放大错误 | 保留 `auto_apply=false`，逐步 canary |

---

## 7. 角色与治理

| 角色 | 职责 |
|---|---|
| 算法负责人 | 模型/校准/实验设计；预注册；结果解释 |
| 评估负责人 | 指标/统计/ lockbox/多重比较；验收签署 |
| 平台负责人 | 工程改造、状态登记、配置单源、MLOps |
| 运维负责人 | 日循环、告警、回滚演练、健康 |
| 风险/评审 | 治理纪律、泄漏/偏差审计、上线批准 |

### 变更控制

- 任何影响预测数值的改动必须附：
  1. 实验 ID；
  2. 影响范围；
  3. 回滚开关；
  4. 验收证据；
  5. 文档更新。
- 未附证据的改动不得进入生产。

---

## 8. 立即可执行的第一批任务

按顺序执行，均为低风险、可回滚：

1. **M0-01** 新增排除集指标模块；
2. **M0-02** 新增校准指标（ECE/可靠性图）；
3. **M0-03** 生成第一份统一基线报告；
4. **M0-04** 冻结 lockbox（500 期）与哈希；
5. **M0-05** 建立实验注册表与预注册模板；
6. **M0-06** 黄金回放测试；
7. **M1-01** 按位置温度校准（先 shadow）；
8. **M1-03** 无信号收缩（先 shadow）；
9. **M1-06** Mamba/iTransformer 零权重 shadow 对比；
10. **M1-07** 万位专项诊断。

> 这 10 项不改变生产预测，只增加测量、校准与对照；
> 完成后再决定是否进入 M2 的 challenger 竞争。

---

## 9. 验收证据包（每个里程碑必须提交）

| 证据 | 内容 |
|---|---|
| 实验注册 | `config/experiment_registry.json` 条目 |
| 指标报告 | log loss/Brier/ECE/Top-8/排除集，按位置/窗口 |
| 数据切分 | lockbox 哈希、训练/验证期号 |
| 影子台账 | shadow 期逐期预测/命中/权重 |
| 回滚演练 | 开关切换记录、黄金回放结果 |
| 测试 | 新增单测/回归/契约测试结果 |
| 运行 | 26/26、周期不变量、健康、告警 |
| 文档 | Wiki/报告/变更说明 |

---

## 10. 附录：指标公式

### 10.1 log loss

```
LL = -1/N Σ_i log p_i(y_i)
```

### 10.2 Brier（多分类）

```
Brier = 1/N Σ_i Σ_{c=1..10} (p_i(c) - 1[y_i=c])^2
```

### 10.3 ECE

```
ECE = Σ_b (n_b/N) * |acc_b - conf_b|
```

### 10.4 排除集概率和

```
excluded_mass = 1 - Σ_{d in top8} p(d)
```

### 10.5 排除精度/召回

```
exclusion_precision = |预测排除 ∩ 真实非命中| / |预测排除|
exclusion_recall    = |预测排除 ∩ 真实非命中| / |真实非命中|
```

> 对 Top-8 而言，“真实非命中”就是实际号码；该指标用于直接衡量“排除得对不对”。

### 10.6 Top-8 margin

```
margin = p_(8) - p_(9)   (降序第 8 与第 9 的概率差)
```

margin 越小，Top-8 边界越接近噪声；可作为稳定性监控。
