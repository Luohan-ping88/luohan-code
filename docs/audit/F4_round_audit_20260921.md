# F4-1 概率口径 round() 全量审计（2026-09-21）

> 范围：`src/**/*.py` 全量 `round(` 用法；重点判定「round 是否施加于参与统计 / 门控 / 决策 / 回测的分数」。
> 原则（Spec P1 / F4-5）：`fused_probs` 是唯一真源，**永不 round**；`sum_top8` 是统一分数源；
> 显示层（报告 / 日志）可自由格式化，但不得回流进统计口径。

## 0. 结论速览

| 项 | 结果 |
|---|---|
| `src/` 内 `round(` 总数 | 488 |
| **活生产路径真源污染（P0）** | **0** |
| 定义性错误（非活路径，已修） | 1（`predictor_v9.py:526`） |
| 建议提精度（低风险，待批） | 3 |
| 判定无害（保留） | 2 类 |
| 生产活预测器 | `EnhancedPL5Predictor`（`enhanced_predictor.py`）✅ 未 round `fused_probs` |

**关键事实**：`src/app/auto_scheduler_v8.py` 全程实例化 `EnhancedPL5Predictor`（L2257 / L2774 / L2858 /
L4091 / L5802），`enhanced_predictor.py:2601` 对 `fused_probs` 为**原样透传无 round**。
故 F4 真源在活路径上未被量化。`PL5PredictorV9` 仅为 `src/core/models/__init__.py` 的导出别名，
无生产调用点（全库 grep 仅 `__init__` 出现）。

---

## 1. 真源污染风险清单（逐条判定）

### 1.1 已修：`src/core/models/predictor_v9.py:526`

```diff
-                "fused_probs": [round(float(p_fused[i]), 6) for i in range(10)],
+                # 【F4-1 口径修复 2026-09-21】fused_probs 是唯一真源，round 即量化真源
+                "fused_probs": [float(p_fused[i]) for i in range(10)],
```

- **判定**：定义性错误。`fused_probs` 是 `probability_export.CANONICAL_PROB_FIELD`，任何 round 即违反 F4-5 声明。
- **活路径影响**：**无**（生产用 `EnhancedPL5Predictor`）。
- **为何仍修**：① `PL5Predictor = PL5PredictorV9` 别名仍在 `src/core/models/__init__.py` 导出，
  误用即带出量化污染；② 6dp 量化把 ~1e-7 的差异抹平，会让「降序前 8」在**极接近值**处出现平秩抖动；
  ③ 与 F4-5 静态规则 R2（活预测器不得 round fused_probs）保持同构，避免「两份预测器两套口径」。

### 1.2 建议提精度（低风险，**未改**，待批）

| 文件:行 | 现状 | 下游 | 风险 | 建议 |
|---|---|---|---|---|
| `src/core/adaptive/pl5_basic_features.py:361-362` | `excess_vs_baseline/prod = round(x, 4)` | 自学习特征组价值评估 | 1e-4 量化；效应量 ~1e-2 → 相对误差 ~1% | 提至 6dp（**属行为变更，须单独批次+回归**） |
| `src/core/learning/counterfactual_ledger.py:418` | `delta_rate = round(a-b, 4)` | 反事实账本决策 | 微小差异可能被归零 | 提至 6dp（同上） |
| `src/core/models/calibration_matrix.py:178` | `pos_sums[pos] = round(sum(cal), 4)` | 诊断字段 `cal_pos_sums`（健康度≈1.0） | 仅诊断用，不参与 `cal_top8_all5` 计算链 | 提至 6dp（可选，无害） |

> 说明：这 3 处均为**自学习/诊断链**的分数，改动会轻微移动决策边界（P1「收口径不改行为」不覆盖它们，
> 但用户铁律「不动生产主路径」+ 保守优先 → 不擅自改）。已列入待批清单。

### 1.3 判定无害（保留）

| 文件:行 | 用法 | 为何无害 |
|---|---|---|
| `src/app/auto_scheduler_v8.py:5223` | `"mean8": round(sum(_vals)/5, 6)` | 期置信度分数，6dp=1e-6 ≪ 典型效应 ~0.01~0.02；保留可复现性收益 |
| `src/app/auto_scheduler_v8.py:5281` | `"mc_mean8": round(_mc["mc_mean8"], 6)` | A2 影子字段，同上 |
| `src/app/auto_scheduler_v8.py:3840` | `"mean8": round(..., 6)` | 同上（另一处期置信度） |
| `src/core/adaptive/signal_gate.py:199` | `sorted(set(round(float(x), 4) for x in qs))` | 语义是「分位阈值网格去重」，round 是**去重手段**而非分数量化；且属观测/影子路径 |
| `src/core/models/calibration_matrix.py:110-111` | `round(..., 6)` 落盘 isotonic 阈值 | 6dp 序列化，A1 已实证（2.0pp→0.02pp） |

### 1.4 无关（非概率量）

`round(` 绝大多数用于：耗时（`elapsed_sec/ms`）、内存/磁盘（`size_mb/gb`）、CPU 百分比、
文件大小、网络字节、报告表格。统计计数已确认不含概率量，不再逐一列举。

---

## 2. F4-5 静态规则（已落地 `scripts/daily_check.py`）

新增每日检查项 #10 `check_probability_export()`：

| 规则 | 级别 | 判定 |
|---|---|---|
| R1 口径常量声明 | P1（fail） | `probability_export.py` 须含 `CANONICAL_PROB_FIELD="fused_probs"` / `CANONICAL_SCORE_FIELD="sum_top8"` / `LEGACY_PROB_FIELD="probabilities"` |
| R2 活预测器不得 round 真源 | P1（fail） | `enhanced_predictor.py` 任一行同时含 `fused_probs` 与 `round(` → fail |
| R3 最近快照须携带 fused_probs | P2（warn） | 最新 `kind="prediction"` 记录须有 `_fused_by_pos`（顶层或 `extra`）；历史期不追溯 |
| R3b 双写一致性 | P2（warn） | 最新快照 `_dual_write_ok` 为 false → warn |

首次单跑结果：`status=warn`，1 项 P2（`期=2026254 未携带 fused_probs`）——**符合预期**，
F4-3 接线自下一周期（22:00 新进程）生效后该项自动转 pass。

---

## 3. 复查命令

```bash
# 单跑 F4-5 规则
python -c "import sys;sys.path.insert(0,'.');sys.path.insert(0,'scripts');from daily_check import check_probability_export as c;r=c();print(r.status,r.summary)"

# 活路径无 round 真源（应为空）
grep -n "fused_probs" src/core/models/enhanced_predictor.py | grep "round("
```

| 版本 | 日期 | 变更 |
|---|---|---|
| v1.0 | 2026-09-21 | 首版：全量 488 处 round 分级；修 `predictor_v9.py:526`；落地 F4-5 静态规则 #10 |
