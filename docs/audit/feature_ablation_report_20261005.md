# 逐特征消融正式门报告（R3）

- 生成时间：2026-10-05 10:02
- 覆盖进度：已测 **12/12** 列（轮转每周期 ≤8 列，多周期累积全覆盖）
- 最近一轮：cycle=2026-10-05 基线Top8=0.7933333333333333 n_periods=60 耗时=10.3s

> 方法学局限（不得包装成因果结论）：消融=将该列置为训练期均值(分布外输入)，不等价于去掉该列重训；仅度量消费特征矩阵的分支(stacking)，序列类模型(hmm/copula/bsts/mamba/itransformer)不受影响；强相关列之间贡献互相分摊，单列 Δ≈0 不必然无价值。处置铁律：本报告只列候选，置 invalid_feature_mask 须人工拍板。

## 贡献分排序（delta_mean = baseline_top8 − masked_top8，>0 有正向贡献）

| # | 特征列 | 组 | delta_mean | 最近 delta | CI(最近) | n_runs |
|---|--------|----|-----------:|-----------:|----------|-------:|
| 1 | `wan_gv_swing_high_5` | volatility_range | +0.0033 | +0.0033 | [-0.0032, +0.0099] | 1 |
| 2 | `wan_gv_pos_in_range_5` | volatility_range | +0.0033 | +0.0033 | [-0.0032, +0.0099] | 1 |
| 3 | `wan_gv_swing_low_8` | volatility_range | +0.0033 | +0.0033 | [-0.0080, +0.0147] | 1 |
| 4 | `wan_gv_swing_low_5` | volatility_range | +0.0000 | +0.0000 | [+0.0000, +0.0000] | 1 |
| 5 | `wan_gv_nearest_level_5` | volatility_range | +0.0000 | +0.0000 | [+0.0000, +0.0000] | 1 |
| 6 | `wan_gv_band_overflow_5` | volatility_range | +0.0000 | +0.0000 | [-0.0093, +0.0093] | 1 |
| 7 | `wan_gv_nearest_level_8` | volatility_range | +0.0000 | +0.0000 | [+0.0000, +0.0000] | 1 |
| 8 | `wan_gv_near_level_8` | volatility_range | +0.0000 | +0.0000 | [+0.0000, +0.0000] | 1 |
| 9 | `wan_gv_norm_pos_in_band_5` | volatility_range | -0.0033 | -0.0033 | [-0.0147, +0.0080] | 1 |
| 10 | `wan_gv_swing_high_8` | volatility_range | -0.0033 | -0.0033 | [-0.0099, +0.0032] | 1 |
| 11 | `wan_gv_norm_pos_in_band_8` | volatility_range | -0.0033 | -0.0033 | [-0.0099, +0.0032] | 1 |
| 12 | `wan_gv_pos_in_range_8` | volatility_range | -0.0100 | -0.0100 | [-0.0213, +0.0013] | 1 |

## invalid_feature_mask 候选（delta_mean ≤ 0，共 9 列，**仅候选不自动处置**）

| 特征列 | 组 | delta_mean | n_runs |
|--------|----|-----------:|-------:|
| `wan_gv_swing_low_5` | volatility_range | +0.0000 | 1 |
| `wan_gv_nearest_level_5` | volatility_range | +0.0000 | 1 |
| `wan_gv_band_overflow_5` | volatility_range | +0.0000 | 1 |
| `wan_gv_nearest_level_8` | volatility_range | +0.0000 | 1 |
| `wan_gv_near_level_8` | volatility_range | +0.0000 | 1 |
| `wan_gv_norm_pos_in_band_5` | volatility_range | -0.0033 | 1 |
| `wan_gv_swing_high_8` | volatility_range | -0.0033 | 1 |
| `wan_gv_norm_pos_in_band_8` | volatility_range | -0.0033 | 1 |
| `wan_gv_pos_in_range_8` | volatility_range | -0.0100 | 1 |
