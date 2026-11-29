# 08 智能学习模型升级建议方案

> 目标：在不破坏现有治理纪律（D1–D8）的前提下，把系统从「高维弱信号 + 手写深度模型 +
> 固定权重融合」升级为「校准优先 + 挑战者竞争 + 在线专家聚合 + 风险可控的选择性预测」。
>
> 先说明边界：0.80 是「10 选 8」的零假设参照，不是能力上限；本方案不预设「一定存在边缘」，
> 也不把「当前未检出」当成「不存在」。所有升级都必须过预注册的样本外门控。

---

## 8.1 现状判断（升级的起点）

### 8.1.1 有效模型组成

| 成分 | 代码事实 | 有效信息 |
|---|---|---|
| Stacking | RF + LightGBM + Logistic 元学习，端到端使用 171 维特征 | 高 |
| HMM | GMM-HMM，仅数字序列，近 10 期 | 中低 |
| BSTS | 2026-09-06 起实际为 Dirichlet-多项式后验（历史频率平滑） | 低 |
| Copula | ρ≈0 时输出常数分布，融合时权重被置 0 | 极低/弃权 |
| Mamba | 纯 numpy，只训练分类头，block 冻结 | 低 |
| iTransformer | 纯 numpy，只训练分类头，block 冻结 | 低 |

### 8.1.2 实证读数

- 全体 Top-8 = 0.7842（950 期位，z=-1.22）；
- 万位 0.7316（z=-2.36，ACTION）；个位 0.7684（WARNING）；
- 近 60 期 0.7600；契约锁后 0.7600；
- 最新学习契约：`full_retrain`，但 `signal=false/risk=false`，`auto_apply_allowed=false`；
- 系统健康 `degraded`，SLO 95.5（治理维 70）。

### 8.1.3 核心矛盾

1. **信息量不足**：融合分布熵≈0.995，Top-8 边界 margin 常为 1e-3 量级；
2. **模型容量错配**：高维树模型 + 随机深度特征，容易拟合噪声；
3. **学习动作不落地**：`auto_apply=false`、信号门 `BELOW_GATE`，闭环停在建议层；
4. **评估口径单一**：Top-8 命中方差大，缺少 log loss/Brier/校准/排除精度；
5. **工程可维护性**：4 个超大文件，实验迭代与回归成本高。

---

## 8.2 目标架构

### 8.2.1 三层预测架构

```
┌─────────────────────────────────────────────────────────────┐
│ 决策层  Selective Prediction / Risk Control                 │
│  - 置信度、弃权、Top-8 排除集、风险-覆盖曲线                 │
│  - 共形预测(ACI) + 校准(温度/Dirichlet)                      │
├─────────────────────────────────────────────────────────────┤
│ 聚合层  Online Expert Aggregation                            │
│  - Hedge/EXP3 专家权重，按 log loss 更新                     │
│  - 变化点触发重置/降温(BOCPD/PELT)                           │
│  - 分层贝叶斯收缩(位置/特征组)                                │
├─────────────────────────────────────────────────────────────┤
│ 基模型层  Champion + Challengers                             │
│  Champion: 校准后的 Stacking / 分层 Dirichlet                │
│  Challengers: TabPFN v2 / TabM / CatBoost / 真训练 Mamba-2   │
│  Baseline: 均匀 + 历史频率(用于对照与校准锚点)               │
└─────────────────────────────────────────────────────────────┘
```

### 8.2.2 关键转变

| 从 | 到 |
|---|---|
| 固定 6 模型加权 | 专家池 + 在线权重（按 log loss） |
| 每期强制输出尖峰 | 无信号时输出校准后的近均匀/低置信 |
| Top-8 单一指标 | log loss + Brier + ECE + 排除精度 + Top-8 |
| 手写深度模型 | 真训练（隔离环境）或降级为 challenger |
| 全量 171 特征 | 特征组层次收缩 + OOS 消融 |
| 固定重训判据 | 序贯检验/always-valid 决策 |
| 人工看报告 | 实验注册表 + 模型注册表 + 自动挑战者评估 |

---

## 8.3 前沿技术选型（按适配度排序）

### 8.3.1 小样本表格模型（优先级最高）

| 技术 | 适配理由 | 使用方式 |
|---|---|---|
| **TabPFN v2**（2025） | 预训练 transformer，在 ≤10k 样本、数百特征的表格分类上强；无需大量调参 | Challenger，CPU 推理；与 Stacking 对比 log loss/Brier |
| **TabM**（2024） | 参数高效 MLP 集成，训练快、方差低 | Challenger；适合作为稳定基线 |
| **CatBoost** | 有序提升，对小数据/类别特征稳健 | Challenger；替代/补充 LightGBM |
| **FT-Transformer** | 特征交互建模 | 仅在样本量/算力允许时实验 |
| **层次 Dirichlet-多项式** | 天然适配 10 类计数，可做位置/时间分层收缩 | Champion 的贝叶斯基线；无信号时自动近均匀 |

> 说明：TabPFN/TabM 不是「彩票预测神器」，它们的价值是**更低的方差和更好的校准**，
> 不是承诺更高命中率。必须用同一 OOS/lockbox 与现有 Stacking 对比。

### 8.3.2 时序/序列模型

| 技术 | 适配理由 | 风险 |
|---|---|---|
| **Mamba-2 / SSD** | 线性复杂度、长程建模；若真训练，可替代当前头-only 实现 | 需要 PyTorch；数据量小，易过拟合 |
| **iTransformer 官方实现** | 变量维注意力适合 5 位置联合建模 | 当前 Copula 显示跨位置依赖≈0；收益存疑 |
| **PatchTST / TimesNet** | 成熟的时序表征 | 主要面向连续值；离散 10 类需改造 |
| **Chronos-Bolt / TimesFM 2.0 / Moirai** | 零样本时序基础模型 | 输出连续值；用于基准/对照，不建议直接生产 |

**建议**：先把当前 Mamba/iTransformer 从「固定权重成员」降级为 **shadow challenger**，
在隔离 venv 中用 PyTorch 真训练一个小模型（≤1M 参数），只有在 log loss/Brier 稳定优于
Stacking 时才回到融合池。

### 8.3.3 概率校准与不确定性

| 技术 | 作用 |
|---|---|
| **温度缩放 / Vector Scaling / Dirichlet Calibration** | 修正过度自信；按位置分别校准 |
| **Split Conformal / Adaptive Conformal Inference (ACI)** | 给 Top-8 集合提供覆盖保证；漂移下自适应 |
| **Conformal PID** | 反馈控制覆盖率，适合非平稳 |
| **Deep Ensembles / SWAG / Laplace** | 认知不确定性；用于弃权/低置信标记 |
| **Proper Scoring Rules**（log loss、Brier、CRPS） | 训练/选择/门控的统一指标 |

### 8.3.4 在线学习与非平稳

| 技术 | 作用 |
|---|---|
| **Hedge / EXP3 / Sleeping Experts** | 按 log loss 在线聚合专家，带 regret 界 |
| **Contextual Bandits（LinUCB/NeuralUCB）** | 在「是否提权/是否弃权」上做决策 |
| **BOCPD / PELT / RUPTURES** | 贝叶斯在线变化点检测；触发权重重置 |
| **Always-valid inference / e-values** | 允许持续监控而不膨胀假阳性 |
| **Sequential testing（alpha spending）** | 替代固定 N 的重训判据 |

### 8.3.5 决策与选择性预测

| 技术 | 作用 |
|---|---|
| **Risk-coverage curves** | 明确「高置信子集」的覆盖率与命中率 |
| **Selective classification / Learning to defer** | 无信号时弃权或降级 |
| **Decision-focused learning** | 直接优化「排除 2 个数字」的决策损失 |
| **Conformal prediction sets** | 控制 Top-8 覆盖率的分布无关保证 |

### 8.3.6 MLOps 与研究基础设施

| 技术 | 作用 |
|---|---|
| **MLflow / Weights & Biases** | 实验跟踪、模型注册、指标对比 |
| **DVC / lakeFS** | 数据版本、特征快照、可复现 |
| **Optuna / Ray Tune** | 带 pruning 的超参搜索 |
| **Evidently / WhyLabs** | 数据/模型漂移监控 |
| **ONNX Runtime** | 推理加速/跨平台；减少 pkl 依赖 |
| **Prefect / Dagster** | 更可靠的编排（可选，替代部分自研调度） |
| **OpenTelemetry** | 统一 traces/metrics/logs |

### 8.3.7 LLM / Agent 的合理定位

- **研究副驾**：读文档、生成假设、审查代码、汇总报告、维护知识图谱；
- **不参与数值预测**：LLM 不适合直接输出彩票概率；
- **严格边界**：只读/建议，不写生产权重、不改 gate_verdict、不碰 pkl；
- 可复用现有 `src/agents`/`src/ai` 的接口设计，但保持归档层的隔离。

---

## 8.4 分阶段路线

### 阶段 0：测量与护栏（必须先做）

**目标**：让「有没有变好」可判定。

1. **统一指标集**：
   - 主指标：OOS log loss、Brier；
   - 产品指标：Top-8、Top-3、Top-1；
   - 校准：ECE、可靠性图；
   - 排除：被排除 2 数字的真实概率和、exclusion precision/recall；
   - 稳定性：逐期/逐位置方差、置信区间。
2. **建立 lockbox**：冻结最近 N 期（如 500 期）不参与任何调参/选择，只用于最终验收。
3. **预注册实验**：每个 challenger 先写假设、指标、样本量、停止规则；
   避免「先看结果再定标准」。
4. **统一评估脚本**：复用 [strict_scoring.py](../../src/core/evaluation/strict_scoring.py)
   与 [walkforward_evaluator.py](../../src/core/evaluation/walkforward_evaluator.py)，
   输出 JSON + HTML 报告。
5. **黄金回放**：固定一批历史期，任何改动必须逐位复现基线（bit-level），
   确保可回退。

**验收**：指标报告可重复；lockbox 未泄漏；基线（当前生产）与均匀基线均有完整读数。

### 阶段 1：校准与收缩（最低风险、最高确定性收益）

**目标**：先让概率「诚实」，不追求命中率。

1. **按位置温度/向量校准**：用 OOS 拟合温度，修正过度自信；
2. **无信号收缩**：当 signal gate `BELOW_GATE` 或熵高时，把分布向均匀收缩
   （`p' = (1-λ)p + λ/10`，λ 由 OOS 选择）；
3. **BSTS 正名**：把当前 Dirichlet 后验明确标注为 `frequency`，
   或实现真正的趋势/季节 BSTS；
4. **Copula 弃权策略**：τ 不显著时直接输出均匀并权重 0（当前已有部分逻辑，
   建议显式化、可审计）；
5. **万位专项**：按位置做校准/特征消融，定位 z=-2.36 的偏差来源。

**验收**：
- OOS log loss 显著优于当前生产（配对 bootstrap 95% CI 不含 0）；
- ECE ≤ 0.05；
- Top-8 非劣（不要求立即更优）；
- 所有改动有开关、可回滚。

### 阶段 2：Challenger 竞争（表格模型）

**目标**：用更强的低方差模型替代/补充 Stacking。

1. 引入 TabPFN v2 / TabM / CatBoost 作为 challengers；
2. 统一特征契约（171 列）与 OOS 切分；
3. 用 log loss/Brier 选择，不以 Top-8 单指标选；
4. 通过 shadow 模式并行运行 30–60 期；
5. 胜者进入融合池，败者保留为对照。

**验收**：
- 至少一个 challenger 在 lockbox 上 log loss 优于 Stacking，且配对检验显著；
- 推理时延/内存满足预算；
- 无特征泄漏、无契约破坏。

### 阶段 3：真训练深度模型（可选，隔离环境）

**目标**：决定 Mamba/iTransformer 是「真训练」还是「降级」。

1. 新建 `venv_torch`（独立于生产 venv，避免 numpy/TF 冲突）；
2. 用 PyTorch 实现小规模 Mamba-2 / iTransformer / TCN；
3. 端到端训练（不是只训练头），强正则 + 早停 + 时序 CV；
4. 与阶段 2 的表格 challenger 对比；
5. 只有稳定胜出才进入融合，否则永久 shadow 或移除。

**验收**：
- lockbox log loss 优于表格 champion；
- 训练/推理可复现（固定种子、确定性算子）；
- 显存/时延在预算内；
- 无生产依赖污染。

### 阶段 4：在线聚合与选择性预测

**目标**：让系统在非平稳中自适应，并学会「不预测」。

1. **Hedge/EXP3 专家聚合**：按 log loss 在线更新权重；
2. **BOCPD/PELT 变化点**：检测到结构变化时重置/降温专家权重；
3. **ACI 共形**：给 Top-8 集合提供覆盖保证；
4. **Risk-coverage 门控**：高置信期提权，低置信期输出近均匀/标注低置信；
5. **Always-valid 监控**：替代固定窗口的重训判据。

**验收**：
- 在模拟/历史回放中，风险-覆盖曲线优于固定权重；
- 漂移期权重恢复速度可量化；
- 不增加不可解释的自动动作（仍受学习契约门控）。

### 阶段 5：MLOps 与研究副驾

**目标**：让升级可持续。

1. MLflow/DVC/Optuna 接入；
2. 模型注册表与 ONNX 导出；
3. 实验看板（lockbox、shadow、champion-challenger）；
4. LLM 研究副驾（只读/建议）；
5. 文档与代码同步机制（本 Wiki 作为基线）。

---

## 8.5 验收门槛（建议写入治理）

### 主门槛

| 门槛 | 标准 |
|---|---|
| 概率质量 | OOS log loss 相对当前 champion 的配对 bootstrap 95% CI 上界 < 0 |
| 校准 | ECE ≤ 0.05；可靠性图无明显系统偏差 |
| 产品非劣 | Top-8 不低于当前 champion（非劣界 1pp） |
| 排除质量 | 被排除 2 数字的真实概率和下降（OOS） |
| 统计显著 | 若宣称 Top-8 更优，McNemar p<0.05；否则只报告非劣 |
| 稳健性 | 至少 3 个时间窗口/2 个位置方向一致 |
| 可回退 | 开关 + 旧模型保留 + 一键回滚 |

### 过程门槛

- 预注册假设与停止规则；
- lockbox 不参与调参；
- 多重比较用 BH-FDR 或族wise 控制；
- shadow ≥30 期（或预先定义的最小期数）才允许 canary；
- canary 期间不改变 `auto_apply` 语义；
- 任何异常 fail-closed 到旧路径。

---

## 8.6 具体改造清单（按优先级）

### P0（先做，低风险）

1. 新增 `exclusion_metrics.py`：排除精度/召回、被排除概率和、Top-8 margin；
2. 评估报告加入 log loss/Brier/ECE/可靠性图；
3. 为每个位置单独输出校准前后对比；
4. 将 `bsts` 在报告中标注为 `frequency`（或实现真 BSTS）；
5. Copula τ 不显著时显式弃权（权重 0 + 审计字段）；
6. 冻结 Mamba/iTransformer 权重做 A/B：`w=0` vs 当前，观察 log loss；
7. 为万位建立专项诊断（特征组消融 + 校准）。

### P1（中期，需实验）

1. TabPFN v2 / TabM / CatBoost challenger；
2. 分层 Dirichlet-多项式 champion 基线；
3. 按位置温度/向量校准；
4. Hedge/EXP3 在线专家聚合（先 shadow）；
5. BOCPD/PELT 变化点触发权重重置；
6. ACI 共形 Top-8 集合。

### P2（长期，需隔离环境）

1. PyTorch 真训练 Mamba-2/iTransformer/TCN；
2. ONNX Runtime 推理；
3. MLflow/DVC/Optuna；
4. LLM 研究副驾；
5. 拆分巨型模块与接口化。

---

## 8.7 工程改造建议

### 8.7.1 拆分巨型文件

| 文件 | 现状 | 拆分方向 |
|---|---|---|
| `auto_scheduler_v8.py` (456KB) | 调度 + 30 任务 + 锁/重试/告警 | `scheduler/core.py`、`scheduler/locks.py`、`scheduler/registry.py`、`tasks/*` |
| `enhanced_predictor.py` (318KB) | 6 模型 + 融合 + 权重 + 保存 | `models/ensemble.py`、`models/fusion.py`、`models/weights.py`、`models/persistence.py` |
| `self_learning.py` (298KB) | 诊断 + 建议 + 应用/回滚 | `learning/diagnosis.py`、`learning/suggestions.py`、`learning/apply.py` |
| `engineer.py` (156KB) | 21 组特征 + 契约 + 缓存 | `features/groups/*.py`、`features/contract.py`、`features/pipeline.py` |

拆分原则：先加接口/黄金测试，再搬代码；每一步保持 bit-level 等价。

### 8.7.2 接口化

建议引入：

```python
class PredictorProtocol(Protocol):
    def fit(self, df, feature_cols, **kwargs) -> "PredictorProtocol": ...
    def predict(self, features, **kwargs) -> dict[str, dict]: ...

class ModelProtocol(Protocol):
    def fit(self, y: np.ndarray, **kwargs) -> "ModelProtocol": ...
    def predict_proba(self, x: np.ndarray) -> np.ndarray: ...

class GateProtocol(Protocol):
    def evaluate(self, evidence: dict) -> dict: ...
```

这样 challenger 可以插拔，不必改 `EnhancedPL5Predictor` 的 300KB 主体。

### 8.7.3 配置与状态

- 用 `pydantic`/dataclass 定义配置 schema，启动时校验；
- 单一配置源：合并 `model_config.yaml` 与 `feature_config_v9.json` 的特征组开关；
- 所有新状态登记 `state_registry.yaml`；
- 新实验产物写独立目录，带 schema_version。

### 8.7.4 可观测性

- 每次预测记录：模型概率、融合权重、校准参数、gate verdict、最终 Top-8；
- 指标：log loss/Brier/ECE/覆盖率/延迟/内存；
- 追踪：OpenTelemetry span（现有 `_oc_emit_span` 可演进）；
- 报告：HTML + JSON，支持按位置/时间窗对比。

### 8.7.5 测试

- 黄金回放：固定数据/种子，逐位对比；
- 契约测试：171 列、顺序、缺失补 0；
- 属性测试：概率和=1、非负、Top-8 唯一；
- 泄漏测试：未来数据不可用；
- 影子/回滚测试：开关切换后行为符合预期。

---

## 8.8 风险与对策

| 风险 | 表现 | 对策 |
|---|---|---|
| 过拟合 | lockbox 好、上线差 | 预注册、lockbox、嵌套 CV、强正则 |
| 多重比较 | 反复试验后「显著」 | BH-FDR、族wise、预注册、e-values |
| 数据泄漏 | 特征含未来信息 | 因果特征审计、时间切分、泄漏测试 |
| 非平稳 | 权重失效 | BOCPD/PELT、在线聚合、ACI |
| 依赖冲突 | torch 破坏 numpy/lightgbm | 隔离 venv、ONNX 导出、版本锁 |
| 运维复杂 | 新组件故障 | shadow/canary、fail-closed、回滚 |
| 虚假边缘 | 短期噪声被当信号 | 信号门、置换、OOS、风险-覆盖 |
| 模型风险 | 自动动作放大错误 | 保留 `auto_apply=false`、学习契约门控 |
| 供应商/基础模型 | TabPFN/Chronos 不可复现 | 固定版本、离线权重、可替换接口 |

---

## 8.9 建议立即执行的动作

1. 把 `logs/accuracy_control_latest.md` 的读数接入统一评估报告；
2. 新增排除指标与 log loss/Brier/ECE；
3. 做一次「冻结 Mamba/iTransformer 权重」的 shadow 对比；
4. 做一次万位特征组消融；
5. 把 BSTS/Copula 的真实行为写入报告，避免误读；
6. 建立 lockbox 与预注册模板；
7. 评审是否将 `auto_apply` 保持关闭（建议保持，直到阶段 1 验收通过）。

---

## 8.10 一句话总结

当前系统的**治理框架**（契约、门控、经验回放、反事实、健康/不变量）是资产；
**预测模型**的有效信息主要来自 Stacking，其余模型贡献有限。
升级的最优路径不是「再加一个更大的模型」，而是：

> **先把概率校准诚实，再用低方差 challenger 竞争，最后用在线聚合和选择性预测
> 在非平稳中决定「何时相信模型」。**

这样既能提升 log loss/校准/稳定性，也不会把噪声包装成「新突破」。
