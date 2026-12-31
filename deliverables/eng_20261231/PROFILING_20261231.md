# 单次调用的热点定位（py-spy，2026-12-31 夜轮）

## 采样对象

- 进程：`scripts/run_daily_core.py --holdout 320`（云端副本 `/home/trae/pl5-run-20261231/repo`，Python 3.12.14）
- 阶段：`main → predictor.fit(feats, cols, parallel=False)`（`run_daily_core.py:201`）——**全量训练段**
- 工具：`py-spy 0.4.2`（`record -d 40 -r 50`，**1999 个样本，0 错误**；`dump` 两次交叉确认）

## 结论（栈顶聚合）

| 观察 | 证据 |
|---|---|
| **100%** 的样本落在 `enhanced_predictor._fit_deep_models` → `inference_stages.fit_optional_model` → `mamba_predictor.fit(605) → fit(371) → forward` | 1999/1999 |
| 最深热点是 **`mamba_predictor._layer_norm` 内的 `numpy.var/mean`**（`_layer_norm` 两个调用点 193/194 与 309） | 样本栈顶集中在 `numpy/_core/_methods.py:_var/_mean` |
| 全量训练段实测 **≥ 10 min**（23:36 进入，23:46 仍在），**≥ 60% 的总运行时间** | 进程 CPU 90%，`dump` 两次间隔 10 s 栈不变 |

## 与 OOS 段的关系（**推翻 12-30 的归因**）

同一轮日循环的分段实测（`daily_run_20261231_232113.json`）：

| 段 | 耗时(s) |
|---|---|
| oos_validation（拟合 7 503 期 + 逐期预测 320 次） | **731.1** |
| train（全量 7 823 期拟合） | 722.9 |
| **predict（单次，生产口径）** | **0.4** |

⇒ 320 次逐期预测只值 ≈128 s；731 s 里 **≈600 s 是 OOS 段自己的模型拟合**。
**12-30 报告把 727 s 归因为「2.27 s/期的逐期推理」是错的**，由此推出的 `predict_batch` 方案
最多省 128 s（18%），而输入指纹复用（本轮落地）直接省掉整段 722 s 的重复拟合。

## 建议（下一轮 P1，按收益/风险排序）

1. **向量化 `_layer_norm`**：把逐时间步的 `var/mean` 调用合并为一次 `axis=-1` 归约，
   预计 mamba 训练段降 **3–10×**（无语义变更，易做等价性测试：同 seed 同权重）。
2. **`parallel=True` 复用**：本轮为省 CPU 显式 `parallel=False`；生产建议在 5 核以上机器开启并按位置并行。
3. `predict` 单次 0.4 s 已不是瓶颈；`predict_batch` **降级为不做**（收益 <20%，风险 1140 行函数）。

> 依据：`pyspy_stack_1.txt` / `pyspy_stack_2.txt` / `pyspy_record_raw.txt`（40 s，1999 样本，0 错误）。
