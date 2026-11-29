# 设计：前视特征修复（markov_entropy / fft 系列）

- **日期**: 2026-09-27
- **性质**: 特征数值语义变更（触碰 171 列契约）——**实施需客户拍板**，本窗口只交付诊断与设计
- **背景**: `scripts/research/test_prefix_invariance.py` 长期 FAIL（早于 09-26/27 全部改动，`git stash` 基线验证过）。客户 09-27 拍板"全部修复"，本文件为修 3 的诊断结论与实施设计。

## 一、诊断结论（机制确凿）

### 1.1 `*_markov_entropy`（5 列：wan/qian/bai/shi/ge）

- 实现：`src/core/features/engineer.py:1094-1127` `_add_markov_features`
- 机制：`trans_counts` 用**全量序列**（`values[:-1]` vs `values[1:]`，当前 7734 期全部转移对）构建 10×10 转移矩阵（+0.1 平滑），每行取"该行前一值"对应行的熵。
- 前视：第 i 行的转移矩阵包含 i 之后的所有转移对 → 第 i 行特征依赖未来。
- 实测：k=260/290 前缀重算 rel 偏差 0.058%~3.2%（5 列全部命中）；k=320 PASS 属切片巧合（该窗口内前后熵恰好一致），不改变定性。

### 1.2 `*_fft_real_{0,1,2}` / `*_fft_imag_{0,1,2}`（6 列）

- 实现：`engineer.py:1141-1156` `_add_fourier_features`
- 机制：`fft(df[pos].values[-20:])` 只取**末尾 20 期**做 FFT，取前 3 分量实/虚部，**标量广播到全部行**。
- 双重问题：
  1. 所有历史行共享"最新一期"的 FFT 值——对任何历史行而言都是纯未来信息；
  2. 行间零区分度（整列同值），该特征对训练样本没有任何"逐行解释力"，却在预测期携带未来信息——教科书级的泄漏形态。

### 1.3 危害评估

- 训练集中每一行这 10 列都编码了"截至最后一期"的信息 → 6 模型在样本内可能从这些列学到"看似有效"的关系（RFE 选中它们恰恰可能是泄漏带来的假信号）→ 实盘预测时只能拿到截至当前的数据，关系不可复现 → 样本外性能虚高。
- 本平台已确认 Top-8≈0.79 为 i.i.d. 数学上限，这 10 列的泄漏**不会**创造真实增益，但会污染特征重要性解读与自学习的 by_feature_group 判据（与本轮 R3 断污染动机同源）。

## 二、修复设计

### 2.1 因果化方案（推荐）

| 特征 | 现状 | 因果版设计 |
|---|---|---|
| `markov_entropy` | 全量静态转移矩阵 | 行 i 的转移矩阵只用 ≤i 的转移对——**增量更新**实现（每行 O(10) 更新计数矩阵，熵 O(10) 重算），总 O(n)，无计算量问题。前 9 期无有效转移 → 填 `log(10)`（与现状首行填充一致） |
| `fft_*` | 末尾 20 期 + 标量广播 | 行 i 用 `[i-19, i]` 滚动 20 期窗做 FFT 取前 3 分量——**逐行滚动**实现（stride trick 或 O(n·20·log20)），前 19 期填 0（与现状 `len<20` 分支一致） |

- 数值兼容性：因果版在"最后一行"与现状一致（都用到全量/末尾窗）——**预测期行为不变**，变的是历史训练行的取值。这意味着：重训后模型在预测期的输入口径与历史一致，迁移风险集中在"训练分布变化"而非"预测口径断裂"。
- 新实现必须通过 `scripts/research/test_prefix_invariance.py` 全绿（这就是该测试存在的意义）。

### 2.2 实施批次（建议）

1. **批次 A（设计已备，可随时实施）**：engineer.py 两函数因果化 + `test_prefix_invariance.py` 全绿 + 受影响列快照对比报告（旧行为 vs 新行为逐列 diff 统计）。
2. **批次 B（依赖 A）**：特征契约版本 v10——`feature_version_manager` 出新版本号（**数值语义变更**，列名集合不变），`CONTRACT_LOCK` 迁移；存量 pkl（6 模型 + feature_importance 缓存）**全部重训**；`validate_contract_lock.py` 全绿。
3. **批次 C（依赖 B）**：重训后走既有效能对比流程——B+H 闸门（数据末尾期号=昨日开奖期 且 预测目标期号=末尾+1 的口径不变）、Top-8 稳定性对比（预期：样本内指标回落至 i.i.d. 噪声带内 = 泄漏消除的诚实信号；**不承诺任何命中率提升**）。
4. **回滚**：批次 A 单 commit 可 revert；批次 B 前全量备份 pkl 与契约文件（backups/ 惯例）；重训失败可回 v9 契约 + v9 pkl。

### 2.3 风险与代价（需拍板项）

| 项 | 说明 |
|---|---|
| **数值变更** | 171 列契约中 10 列（5 markov + 6 fft，1 列重叠口径以实测为准）历史行数值改变——直接推翻「bit-level 零变更铁律」的适用范围，需客户显式批准该铁律的本批次豁免 |
| **全模型重训** | 6 模型重训时间成本（V14.0 全量训练受 7.9GB 内存门约束，需按既有降级/跳过策略排程）；重训期间主链照常跑旧模型，新模型过验收后切换 |
| **样本内指标回落** | 泄漏消除后，历史回测的样本内"漂亮指标"会回落——这是诚实化，不是退化；需客户预先知情，避免误读为"修复让模型变差" |
| **时间窗口** | 建议独立特征版本窗口实施（非本自学习升级窗口）；与 T03/T04/T05 解耦 |

## 三、本窗口已完成的关联事项（同批"全部修复"指令）

- **修 1**：`card_ledger._append_jsonl` 解析缺陷根治（`card_ledger.py:64-103` 新增 `_read_ledger_entries`：整体 `json.load` 优先 + 兼容历史行式 + 坏行跳过）——每日方向卡台账"只剩 1 条"根治，`tests/unit/test_card_ledger_append.py` 6 项回归锁定。
- **修 2**：`.gitignore` `/models/` → `/models/*` + `!/models/*.json`（目录级排除使 `!` 无法恢复子项，必须通配+白名单）；11 个模型侧 state json 首次入库作为版本兜底基线（cache/pkl/feature_versions 仍排除，另行评估）。
- 以上连同升级 T01+T02、事故处置已本地提交 `079176f`（分支 `fix/dtz-stage1-nonhotpath`，不 push）。

## 四、待客户拍板

1. 是否批准批次 A（engineer.py 因果化——特征数值变更）进入实施排程？
2. 批次 B/C 的重训窗口如何安排（建议与 V14.0 内存门治理合并评估）？
3. 旧列在批次 B 前的过渡期继续按现状喂模型（泄漏仍在但行为不变），还是立即在预测侧屏蔽这 10 列（=契约弱化，违反叠加铁律，**不推荐**）？

---

## 五、批次 A 实施结果（2026-09-27 05:44–06:20，客户拍板"按建议做"后实施）

### 5.1 已交付（开关默认 OFF，主链行为 bit-level 不变）

| 项 | 内容 |
|---|---|
| 开关 | `engineer.py` 模块级 `CAUSAL_MARKOV_FFT`（env `PL5_CAUSAL_MARKOV_FFT`，默认 False）——批次 B 重训验收后改 `CAUSAL_MARKOV_FFT_DEFAULT=True` 一次切换 |
| **已修 4 族 / 95 列** | ① `_add_markov_features_causal`：增量转移矩阵（行 i 只用 ≤i 转移对）5 列；② `_add_fourier_features_causal`：滚动 20 期窗逐行 FFT 30 列；③ `_add_cross_correlation_features_causal`：滚动 20 期窗逐行相关 10 列（**批次 A 追加发现**，与 fft 同构缺陷）；④ `_add_pl5_specific_features` freq 路径：expanding 累计频率 50 列（**追加发现**，全量 value_counts 广播） |
| 共同性质 | 每族**末行数值与旧版一致**（因果矩阵/末尾窗在末行重合）→「预测期口径不变」；前 19 行填充语义保持；n<20/n<10 分支行为保持 |
| 测试 | `tests/unit/test_causal_markov_fft.py` **8 项全绿**（OFF=旧行为特征 / ON 末行==OFF / ON 前缀不变 / fft 逐行区分度 / 边界分支 / corr 前缀+末行） |
| 工装 | `scripts/research/list_leak_columns.py`（泄漏列完整清点，批次 B 验收复用）+ `results/leak_columns_20260927.json` |

### 5.2 prefix 不变性现状（causal ON 实测）

- 初版设计低估前视面：prefix 全列比对暴露 **~147 列前视**（远超 markov/fft 两族）。批次 A 修掉 95 列后，`test_prefix_invariance.py` 不一致 **108 → 53 列**（k=260/290；k=320 恒 PASS 属切片巧合）。

### 5.3 剩余前视面（06:26 修正版：53 → 20 列）

- **r500 族 33 列为 NaN 误报，撤销**：`pl5_basic_features.py build_basic_feature_matrix` 用 `rolling(500, min_periods=500)`——**本就是因果实现**（docstring 明示"行 i = ≤ period_i 信息"）；prefix 测试数据仅 320 行 < 500 窗 → 该 33 列全 NaN → 旧比对逻辑 NaN==NaN 误判不一致。清点工装已修（`equal_nan=True`），重跑后清单恰好 = granger 20 列。批次 A' 的 r500 修取消。
- **真前视仅剩 granger 20 列**（`granger_POS_*`，5 位置×4 滞后，`_add_granger_features` 全样本拟合）：因果化数学上不平凡（滚动窗 Granger 计算量爆炸）→ **批次 B 禁用该组**（`feature_group_overrides` 组级开关已有基础设施；granger 列在 171 契约内，批次 B 契约 v10 允许列变更时一并掉列）。prefix"全绿"目标随批次 B 达成。

### 5.4 批次 B/C 触发条件（更新）

批次 A'（已无代码工作）→ 批次 B：契约 v10（数值变更 + granger 掉列）→ 全模型重训 → B+H 闸门对比 → 切 `CAUSAL_MARKOV_FFT_DEFAULT=True` → prefix 真全绿。重训窗口与 V14.0 内存门治理合并评估。
