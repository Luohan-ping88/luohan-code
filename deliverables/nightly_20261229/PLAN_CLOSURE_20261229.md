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
| 6 | P1 重构（predict/fit 拆分、run_full_pipeline 拆三件套、异常统一 degrade） | **部分完成 · 拆分项受阻** | degrade 助手已落地并接入 1 处生产调用点；两个拆分项有量化阻塞证据（见 §6） | `src/core/utils/degrade.py`；受阻说明见下 |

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

## 6. P1 重构 —— degrade 已完成；两个拆分项受阻（附量化证据）

### 6.1 异常统一 degrade：已完成
- 新增 `src/core/utils/degrade.py`：`degrade()` 上下文管理器 + `record_degraded()` +
  `degraded_snapshot()`（进程级计数，可直接写入运行报告）。
- 已接入 `src/core/data/collector.py` 本地数据加载异常分支（`data.load_local`）。
- 其余 1317 处 `except Exception` 属**渐进迁移**，不在本次一条 commit 内做批量替换
  （一次性替换 1318 处会制造不可审查的巨型 diff）。迁移清单已按文件统计，作为后续机械任务。

### 6.2 `predict`/`fit` 拆分：受阻
- **证据**：`EnhancedPL5Predictor.predict` **1251 行 / 137 个分支**；`fit` **457 行 / 49 个分支**；
  现有 **10** 个测试文件触及 `.predict(`、**13** 个触及 `.fit(`，但均为端到端断言，
  **没有内部阶段（校准/权重/融合/后处理）的黄金向量**。函数内部含 6 模型融合、权重自适应、
  退化守卫等强耦合状态，任何拆分都需先有 golden-vector 平替对照才能证明「零行为漂移」。
- **阻塞原因**：缺少 parity harness（需在同一数据上对旧/新实现逐元素比对概率输出）。
- **需要谁处理**：平台/后端负责人提供 golden 向量基线（或授权在生产副本 `F:\PL5` 上跑
  A/B 对照），再由本角色按「推理→校准→权重→融合→后处理」五段拆分。**未获授权前不动生产核心推理。**

### 6.3 `run_full_pipeline` 拆三件套：受阻
- **证据**：`run_full_pipeline` **467 行 / 52 个分支**，交织重入锁、续跑跳过、依赖门控、任务槽位互斥、
  异常分类、状态落盘、指标上报 7 类职责；**4** 个测试文件引用该函数，均为「整链跑通」粒度；
  其最重步骤（深度策略优化）历史耗时 9.63 小时，无法在单测内复现。
- **阻塞原因**：拆分需先引入可注入的 `RunLock` / `TaskRunner` / `StatusWriter` 接口与
  替身（fake clock / fake lock），否则拆完仍无测试可锁行为。
- **需要谁处理**：调度模块 owner 提供任务槽位与续跑状态机的验收用例；本角色完成拆分实现。

---

## 7. 副作用与遗留（如实记录）

1. 本轮开始前云端工作树被回退到 `dac93e1`，上一轮提交（`fd574f5`，含 `PL5_OFFLINE` 离线模式与
   `scripts/run_daily_core.py`）在本工作树中已不存在；`deliverables/` 已从共享归档恢复。
   该两项不在本次 6 条计划内，**未重新实现**；可通过
   `/home/trae/pl5-archive/2026-12-29/engineering/luohan-code-main-20261229.bundle` 恢复。
2. `data/` 与 `models/*.json` 的运行态改动来自 2026-12-29 日循环，本轮未再执行日循环。
3. 本轮未触碰 `F:\PL5`，未修改任何与本任务无关的代码路径。
