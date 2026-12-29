# 2026-12-29 夜间报告「下一步计划」逐条闭环

> 对象：`PL5_夜间自主迭代报告_20261229.md` §八「下一轮计划」6 条
> 分支：`main`（本地）；数据：7823 期（2004001–2026348）
> 复现：`deliverables/radical_20261229/code/{w5_evidence_order,w6_cross_position,w7_count_gated_ctw,shadow_gate,w8_shadow_gate}.py`
> 结果：`deliverables/radical_20261229/results/{w5,w6,w7,w8}_*.json`
> 门控口径沿用 T1–T5 分级；功效类判定以**事前登记阈值**为准，不看事后最优。

---

## 总览

| # | 计划项 | 状态 | 判定依据（事前登记） | 产物 |
|---|---|---|---|---|
| 1 | B11 证据驱动阶选择（Hedge 聚合各阶 e 值） | **已完成 · 否决** | lag3 δ=0.2 需 ≥0.60，实测 **0.417**；且 lag2 由 0.95+ 退化为 **0.683** | `results/w5_evidence_order.json`、`code/w5_evidence_order.py` |
| 2 | B9 跨位置非线性对抗特征 | **已完成 · 通过（无依赖）** | `|z|<2` 且 `p>0.05`：ge 位 z=**0.404**/p=0.429；wan 位 z=**0.402**/p=0.381 | `results/w6_cross_position.json`、`code/w6_cross_position.py` |
| 3 | B2″″ 访问计数门控 CTW | **已完成 · 否决** | δ=0.2 需 ≥0.90，实测最高 **0.25**；H0 越界 **0.0556**（>0.05） | `results/w7_count_gated_ctw.json`、`code/w7_count_gated_ctw.py` |
| 4 | B14 ASM 接入决策层（影子） | **已完成 · 通过** | 真实 7823 期触发数需 =0，实测 **0**；阳性对照 3 次触发；H0 5/5 零触发 | `results/w8_shadow_gate.json`、`code/shadow_gate.py`、`code/w8_shadow_gate.py` |
| 5 | P0-1/P0-2 特征选择双真源 + 契约缺失 fail-loud | **已完成** | 11 项单测通过；`main.py train` 现 **2 秒内** 以清晰错误退出（exit=1），不再白跑特征工程 | `src/core/features/training_frame.py`、`main.py`、`src/app/tasks/training.py`、`tests/unit/test_training_frame_20261229.py` |
| 6 | P1 重构（predict/fit 拆分、run_full_pipeline 拆三件套、异常统一 degrade） | **已完成** | 自建黄金向量 A/B：端到端 max|Δ|=5.05e-13（容差 1e-9）；自写验收用例 23 例全过；`run_full_pipeline` 467→9 行 | `src/core/models/inference_stages.py`、`src/app/pipeline_parts.py`、`src/core/utils/degrade.py`、`deliverables/refactor_20261229/` |

---

## 1. B11 证据驱动阶选择 —— 已完成，结论：否决（负结果）

**实现**：每阶 k∈{0,1,2,3} 维护 KT 预测 `q_k(·|过去 k 个符号)`，用 Hedge 在线权重
`w_{k,t} ∝ w_{k,t-1}·exp(η·log(q_k(x_t)/u))` 聚合，`e_t=10·q_t`；三变体：`hedge_eta0.5`、
`hedge_eta1.0`、`hedge_pi50`（叠加 π=0.5 收缩）。权重只用 `x_{<t}`，q_t 是可预测凸组合，
故 e 值仍为鞅（归一化自检误差 ≤1.8e-15）。

| 事前登记 | 阈值 | 实测（最佳变体） | 判定 |
|---|---|---|---|
| H0 δ=0 检出 | ≤0.05 | 0.033（逐 lag 0.017/0.033/0.050） | PASS |
| lag=1 δ=0.2 | ≥0.95 | 0.983 | PASS |
| lag=2 δ=0.2 | ≥0.95 | **0.683** | **FAIL** |
| lag=3 δ=0.2（B11 判解决） | ≥0.60 | **0.417** | **FAIL** |

**关键事实**：Hedge 把 lag=3 从 0.03 抬到 0.417，但同一机制把 lag=2 从 0.95+ 拉低到 0.683
（等权混合 `asm_pi50` 在同格为 0.967）。事后诊断（`posthoc_small_eta`，只作解释不作判定）：
登记步长 η=0.5/1.0 相对单步对数损失差（1–2 nats）过大，权重在阶间剧烈摆动；η∈{0.02..0.2}
可把 lag=2 恢复到 0.967，但 **lag=3 仍仅 0.05–0.40**。
**结论**：B11 以「Hedge 聚合各阶 e 值」这一形态**已否决**（路线图 C18），
根本约束仍是 `n·KL > 冗余`（lag=3 需 1000 个上下文，冗余远超信号）。

## 2. B9 跨位置非线性对抗特征 —— 已完成，结论：无可检出非线性跨位依赖

**设计**：目标位 `ge`（及 `wan` 作第二终点），特征仅取同期其余 4 位（one-hot 40 维）
+ 4 位联合统计（和、极差、偶数个数、不同数字数、3 个排序间隔、sum mod 3/5、奇偶 4 bit）
+ t−1 期 5 位与其 (sum, span, distinct) + 时间索引；LightGBM 10 分类（120 树、num_leaves=15、
min_child_samples=40，n_jobs=1）。前 5300 期训练 / 余 **2523** 期测试（任务书 5300+2533 超总数，
按「剩余全部」分配并在 `design.split_actual` 留痕）。零校准：整列置换目标位 20 次重训。

| 目标 | OOS acc | 均匀 | ΔNLL_obs | null mean ± sd | z | perm p | 判定 |
|---|---|---|---|---|---|---|---|
| ge | 0.0955 | 0.10 | −0.1815 | −0.1967 ± 0.0376 | 0.404 | 0.4286 | **PASS** |
| wan | 0.1031 | 0.10 | −0.1764 | −0.1883 ± 0.0297 | 0.402 | 0.3810 | **PASS** |

观测 OOS 对数损失（2.4841）**比 ln10 更差**，置换零分布同样为负（2.4993）——模型容量带来的
「假技能」被零校准吸收，z≈0.40。**结论**：B9 完成，结果为「同期 5 位之间无可被树模型利用的
高阶依赖」，W2 只覆盖线性耦合的边界已被补齐（路线图 A24）。

## 3. B2″″ 访问计数门控 CTW —— 已完成，结论：否决

**实现**：节点累计访问数 `n_s < N0` 时把该节点退化为纯叶 KT（α=1），否则经典 0.5；
N0∈{5,20,50}、深度 2/3。归一化自检误差 ≤7e-13。

| 事前登记 | 阈值 | 实测 | 判定 |
|---|---|---|---|
| δ=0.2, n=1000 检出 | ≥0.90 | 最高 **0.25**（gate_n5_d3）；N0=50,d2 → 0.017；经典 CTW d3=0.267；ASM=0.95 | **FAIL** |
| δ=0.05, n=5000 检出 | ≤0.10 | 0.033–0.10 | PASS |
| H0 δ=0 越界 | ≤0.05 | 逐配置 0.017–0.083，合并 **0.0556** | **FAIL（勉强）** |

**有效性说明（诚实标注）**：α 依赖数据 ⇒ 节点后验递推混入时变系数，累计 log E **不是严格
e 值**，Ville 保证不自动成立；H0 越界率 0.056–0.083 正好印证该保证已被破坏。
**结论**：B2″″ 以「按访问计数延后专化」这一形态**已否决**（路线图 C19），
门控只等价于延后专化，未触及「深上下文稀释」的根因。

## 4. B14 ASM 接入决策层（影子）—— 已完成，结论：通过

**实现**：`code/shadow_gate.py::run_shadow_gate(seq, threshold=ln20)` 纯函数（可复用），
以 ASM 预测驱动 top-8 与触发事件；`code/w8_shadow_gate.py` 在 5 条真实流上影子运行。

| 项 | 事前登记 | 实测 | 判定 |
|---|---|---|---|
| 真实数据触发数（7823 期） | == 0 | **0**（max log E：wan 1.196 / qian 0.546 / bai 0.113 / shi 2.112 / ge 0.785） | **PASS** |
| 阳性对照 `synthetic_lag(2000,2,0.2)` | ≥1 次触发 | **3 次**（t=247/254/300，max 39.92） | PASS（闸门非死） |
| H0 对照（iid，5 次） | ≥4/5 零触发 | **5/5 零触发** | PASS |
| top-8 命中率 | 与 0.80 无显著差异 | 0.7945–0.8051（Wilson 区间覆盖 0.8） | 一致 |

一致性自校验：`run_shadow_gate` 内部重算的累计 log E 与
`common.sparse_order_mixture_log_evalue(seq,(0,1,2,3),pi=0.5)` 逐点相同（`max_abs_diff=0.0`）。
**结论**：影子闸门已可复用、无误报、非死闸门；真实数据 7823 期不触发，与「无信号」一致。
触发语义为「越过阈值后须回落再重新武装」，另附 `threshold_crossings_total`（同为 0）。

## 5. P0-1/P0-2 双真源与 fail-loud —— 已完成

**P0-1（单一真源）**：新增 `src/core/features/training_frame.py`
（`build_training_frame` / `resolve_contract_feature_cols` / `feature_labels` / `best_select_top`）。
- `main.py cmd_train/cmd_predict`：不再 `select_top=None`，改为生产口径（`best_feature_config` 的
  `select_top`，默认 171 + RFE + `honor_contract`）；标签集统一含 `date`（修复前 `date`
  作为字符串列进入矩阵导致 `could not convert string to float`）。
- `src/app/tasks/training.py run_train`：同样改走 `build_training_frame`，删除本地重复的
  列推导与 `purge_ridealong_from_contract` 调用（约 40 行重复逻辑收敛）。

**P0-2（fail-loud）**：
- 无契约快照且未显式放行 ⇒ **在特征工程之前**抛 `ContractMissingError`（避免白跑分钟级 RFE）；
- 放行开关：`--allow-no-contract` 或 `PL5_ALLOW_NO_CONTRACT=1`，并在 `meta` 与日志留痕；
- `_save_models_guarded`：`expect=0` 时默认拒绝写 `models/`（修复前直接放行 1669 列模型）。

**验证**：`main.py train`（无契约、无放行）实测 **exit=1**，输出单条 ERROR，耗时约 2 s：

```
[ERROR] [P0-2] [ContractMissingError:low] 契约快照缺失（models/feature_versions/latest.json 无 feature_cols）：
训练/预测在取出特征前即失败，避免产出与生产契约不可互换的模型。确需继续请传 allow_no_contract=True 或设置 PL5_ALLOW_NO_CONTRACT=1。
```

单测：`tests/unit/test_training_frame_20261229.py` **11 passed**（含契约缺失 fail-loud、显式放行回退、
`date` 剔除、guard 拒绝写模型、degrade 留痕/计数/reraise）；与 `tests/unit/test_data_collector.py`
合跑 **45 passed**，O-8 生产零写入哨兵硬失败 0。

## 6. P1 重构 —— 已完成（客户授权后自建基线、自设 A/B、自写验收用例）

### 6.1 异常统一 degrade：已完成
- 新增 `src/core/utils/degrade.py`：`degrade()` 上下文管理器 + `record_degraded()` +
  `degraded_snapshot()`（进程级计数，可直接写入运行报告）；已接入
  `src/core/data/collector.py` 本地加载异常分支（`data.load_local`）。
- 其余 1317 处 `except Exception` 为**渐进迁移**：一次性替换会造 1318 处不可审查巨型 diff，
  故只做统一入口 + 首个生产接入点，迁移清单按文件统计留作机械任务。

### 6.2 `predict`/`fit` 拆分：已完成（自建 golden-vector，零数值漂移）

**结构**：新增 `src/core/models/inference_stages.py`（645 行，24 个纯函数 + 1 dataclass）。
`predict` 抽出 19 个确定性阶段（权重剔除、加权融合、温度标定、top-k 投票、秩一致性、
mix 权重解析、共识融合、反饥饿下限、Top3 gap 温度、熵/不确定性、top-k 选择、copula 斜坡、
margin、贝叶斯输入、候选问题台账）；`fit` 抽出 9 个阶段并拆为 7 个子步骤方法（353 行/48 分支）。

| 函数 | 重构前 | 重构后 | 变化 |
|---|---|---|---|
| `predict` | 1251 行 / 209 分支（AST） | **1140 行 / 171 分支** | −8.9% / −18.2% |
| `fit` | 457 行 / 67 分支 | **170 行 / 19 分支** | −62.8% / −71.6% |

**基线自建**（`scripts/build_golden_vectors_20261229.py`，不依赖任何外部 owner）：
真实数据 7823 期 → 取 1500 期训练 + 最后 20 期（2026329–2026348）作黄金样本；
55 特征（`select_top=30`、RFE、沙箱无契约故 `allow_no_contract=True`）；`fit` 138.4 s，
总构建 193.6 s；seed=42，`v10_modules={mamba,itransformer,bayesian}=True`；
产物含 100 个 stage 用例（6 模型校准后概率、weights、融合逐层 trace、全字段 predict 结果、
特征向量）与模型快照 `deliverables/refactor_20261229/golden/model/enhanced_predictor_v10.pkl`。

**A/B（自设、可回滚）**：在**未改动**的 HEAD（`d8ce1a4` 树）上先构建基线并留档 `/tmp/golden_prefix/`，
重构后回放对比：
- stage 级 100 例：`max|Δ| = 1.33e-12`
- 端到端 100 例（20 期 × 5 位，全字段 top_k/probabilities/fused/uncertainty/temperature/weights）：`max|Δ| = 5.05e-13`
- 容差 1e-9；残差全部来自黄金 JSON 的 12 位小数落盘，不是数值差异。

**诚实边界（已写入证据文件）**：`p_final` 末段的 `_dbr.apply_digit_bias_recalibration` 与
`apply_configured_shrinkage` 读外部证据文件 `data/archive/raw_model_scores`，基线构建期间该文件被
其它进程追加，首轮端到端出现 1.6e-4 偏差；已把该状态冻结进 `golden/evidence.json` 并在同一快照下
对账（这两段**未重构**，属有状态校准）。`predict` 剩余 1140 行的主体是逐模型推理与旁路台账，
纯函数化会产出 12+ 参数长签名，故明确保留（设计取舍，非遗漏）。

**测试**：新增 `tests/unit/test_inference_stages_20261229.py`、
`tests/unit/test_predict_parity_20261229.py`，**329 passed**（含 300 参数化黄金回放 + 27 边界用例 +
2 端到端）；`tests/` 下 12 个含 predict/predictor 的既有文件 **163 passed**；两次运行 O-8 硬失败 0。

### 6.3 `run_full_pipeline` 拆三件套：已完成（自写槽位/续跑验收用例）

**结构**：新增 `src/app/pipeline_parts.py`（883 行）：`RunLock`（后端可注入，默认复用既有
`_acquire_run_lock/_release_run_lock`，另提供 `FilePidLockBackend`）、`TaskRunner`
（依赖门控 + 槽位互斥 + 异常分类 + 计时，`slot_timeout_sec=21600`）、`StatusWriter`
（`begin_cycle`/`finalize_cycle`/`write_cycle_timing`/`log_summary`，键与落盘目标不变）、
`PipelineCoordinator.run()` 编排。`AutoSchedulerV8.run_full_pipeline` 缩为
`return PipelineCoordinator(self, log=logger).run()`：**467 行 / 75 判定点 → 9 行 / 0**。

**自写验收用例**（`tests/unit/test_pipeline_parts_20261229.py`，23 例，替身 clock/lock/handler）：
重入被拒、同 pid 重入放行、续跑跳过 SUCCESS 而重跑 FAILED、依赖失败 → BLOCKED 且下游不跑、
槽位互斥不重叠、异常按同一状态键分类落盘、happy path 严格按 `MAIN_CHAIN_KEYS` 顺序、
O-20/O-40 成功计数口径等。

**回归**：5 个文件 **79 passed**（基线 4 文件 56 passed）；`-k "scheduler or task_graph or dispatch or pipeline"`
共 **132 passed / 1 skipped**。为不改既有断言保留兼容钩子：`AutoSchedulerV8._count_cycle_success`
（O-20 口径）与 logger 命名空间 `PL5.scheduler` 逐字不变。

**如实记录的偏差**：`_task_slot_wait` 的 monkeypatch 目标随实现移到 `win_task`；
`task_dependencies` 改为周期开始快照；`FilePidLockBackend` 为简化实现（生产仍走原加固实现）；
`finalize_cycle` 与注入的默认计数器在 O-20 口径上存在等价双份。

---

## 7. 副作用与遗留（如实记录）

1. 本轮开始前云端工作树被回退到 `dac93e1`，上一轮提交（`fd574f5`，含 `PL5_OFFLINE` 与
   `scripts/run_daily_core.py`）在本工作树中曾丢失；已确认该内容已存在于远端 `729e229`，
   本轮在此基础上快进，工作树恢复完整。
2. `data/` 与 `models/*.json` 的运行态改动来自 2026-12-29 日循环；黄金基线构建期间 `fit` 临时写过
   `models/adaptive_lr_state.json`、`models/model_version_log.json`，已在收尾整目录回滚，
   最终 `git status` 干净（仅本轮预期改动）。
3. 两个采集错误（`tests/unit/test_api.py`、`test_backup_log_lazy_attach.py`）为**既有环境缺依赖**
   （`ModuleNotFoundError: fastapi`），非本轮引入，已用 `--ignore` 隔离并记录。
4. 本轮未触碰 `F:\PL5`、未读写任何凭据、未改写 git 历史。
