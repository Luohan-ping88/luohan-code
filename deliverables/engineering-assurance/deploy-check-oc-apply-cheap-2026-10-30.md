# OC 真实 apply 闭环巡检 · 廉价门二档（只读）— 2026-10-30 07:10

> 第 17 轮 · 命令：`venv/Scripts/python.exe scripts/run_oc_apply.py --provider file --out logs/oc_apply_cheap`
> 硬约束全程满足：**未加 `--apply`**、**未加 `--force`**、`OC_APPLY_ENABLED=False`（banner 确认 `apply_enabled(实际)=False`）。

## 总览

| 项 | 值 | 判读 |
|---|---|---|
| 退出码 rc | **0** | 全绿（非 2 零写回违约 / 非 3 巡检落盘失败） |
| 耗时 | **2.182s** | 秒级（廉价门二） |
| 执行器数 | **6** | experience_replay / regret / ensemble_weights / regime / orientation_head / source_consistency（第 6 个 `source_consistency` 为新增未登记执行器，NO_DATA） |
| 双门通过数 | **0** | 全部 `double_gate_passed=False` |
| 实际写回(台账) | **0** | 全部 `applied=False` |
| 台账 `logs/oc_promotion_ledger.jsonl` | **未创建** | 零写回纪律校验通过（dry-run） |
| 生产 pkl | `models/enhanced_predictor_v10.pkl` mtime **Oct 30 00:05**（早于本轮 07:10，未触碰） | 安全面 Go |
| git porcelain | **40**（跑前=跑后，与本轮只读无关；属既有 WIP 漂移，非本轮引入） | 可审计面 Go |
| 真实 apply | **No-Go（by design）** | 双门全 False + 开关关闭 ⇒ 无晋升 |

## 逐执行器明细

**门一（信号门 signal_gate）通用口径**：所有执行器 `verdict=BELOW_GATE`、`fdr_edge=False`、`coverage=0.3037`、`n_periods=214`、`flagged_hit_rate=0.8308`、`baseline=0.80`、`gate1_excess=+0.0308`、`gate1_mde=0.1389`。best_cell=`bai`/0.1559/n65/adj_p0.8406。
> 注：`flagged_hit_rate=0.8308` 越过基线 0.80，但 excess(+0.031) ≪ gate1_mde(0.139) ⇒ 仍 BELOW_GATE（与近 14 轮一致，长期 >0.80 的口径观察项）。

| 执行器 | double_gate_passed | classification(overall) | 门一 verdict | 门一 coverage/n_periods | 门二 verdict | 门二 p_perm | 门二 n | 门二 n_nonzero | gate2_status |
|---|---|---|---|---|---|---|---|---|---|
| experience_replay | False | INCONCLUSIVE_LOW_POWER | BELOW_GATE | 0.3037 / 214 | **NO_DATA** | — | — | — | not_wired |
| regret | False | INCONCLUSIVE_LOW_POWER | BELOW_GATE | 0.3037 / 214 | BELOW_GATE | **0.6702** | 355 | 23 | wired |
| ensemble_weights | False | INCONCLUSIVE_LOW_POWER | BELOW_GATE | 0.3037 / 214 | BELOW_GATE | **0.8446** | 355 | 24 | wired |
| regime | False | INCONCLUSIVE_LOW_POWER | BELOW_GATE | 0.3037 / 214 | **NO_DATA** | — | — | — | not_applicable_no_weight_candidate |
| orientation_head | False | INCONCLUSIVE_LOW_POWER | BELOW_GATE | 0.3037 / 214 | **NO_DATA** | — | — | — | not_applicable_no_weight_candidate |
| source_consistency | False | INCONCLUSIVE_LOW_POWER | BELOW_GATE | 0.3037 / 214 | **NO_DATA** | — | — | — | not_applicable_no_weight_candidate |

门二 p_perm 含义：置换检验 p 值；≫0.05 ⇒ 候选权重重组与基线无可区分增益 ⇒ `BELOW_GATE`。regret/ensemble_weights 两路 `wired`（_WEIGHT_FILES 登记 6 模型权重），其余 4 路 `NO_DATA`/not_applicable（无 6 模型权重候选）。

## 写回纪律校验（红线）

- `applied_count = 0`（6 执行器全 `applied=False`）→ 判据① 通过。
- `logs/oc_promotion_ledger.jsonl` **运行前后均不存在** → 判据② 通过（未被新建/追加/删除）。
- 退出码 0（非 2）→ 零写回违约红线未触。

## 与上一轮（10-29，第 16 轮）差异

差异**全部由底层数据驱动（昨夜日循环重写 `raw_model_scores.jsonl` → 405 行 / mtime 2026-10-30 01:24，n_periods 213→214 +1 新期），非代码变更**。脚本 md5 自 10-16 起恒为 `c35f96e2`。

| 指标 | 10-29 (R16) | 10-30 (R17) | Δ |
|---|---|---|---|
| 门一 coverage | 0.3052 | 0.3037 | −0.0015（贴近 ~0.30 基线） |
| n_periods | 213 | **214** | +1（新增一期） |
| flagged_hit_rate | 0.8308 | 0.8308 | 持平 |
| gate1_excess | +0.0308 | +0.0308 | 持平 |
| regret p_perm | 0.6727 | 0.6702 | −0.0025（噪声带内） |
| ew p_perm | 0.8271 | 0.8446 | +0.0175（噪声带内） |
| regret/ew n | 350 | 355 | +5（=+1 期 ×5 位） |
| regret n_nonzero | 23 | 23 | 持平 |
| ew n_nonzero | 24 | 24 | 持平 |
| regret paired_diff | 0.00857 | 0.00845 | −0.0001 |
| ew paired_diff | 0.00571 | 0.00563 | −0.0001 |

- **classification 变化？无。** 全部 6 执行器 `overall` 仍为 `INCONCLUSIVE_LOW_POWER`，自 10-16 起**连续 15 轮（10-16→10-30）无变化**；门一/门二任一 `EDGE` 均未出现。
- **两路门二 p_perm** 仍 ≫0.05（0.6702 / 0.8446）→  verdict 恒 BELOW_GATE，与 R16 同结论。
- 所有 Δ 均 <1×MC 噪声带（单步 p_perm 噪声 ≈0.011）→ 纯日增数据自然摆动，无信号。

## 结论

- **安全面 Go** + **可审计面 Go** + **真实 apply No-Go(by design)**，SEV-4。
- 守卫零绕过：无 `--apply`/`--force`，`OC_APPLY_ENABLED=False`，写回恒 0、台账未建。
- 关注项（持续）：① classification 是否脱离 INCONCLUSIVE_LOW_POWER（连续 15 轮静默稳定，仍须盯 EDGE）；② 门一 flagged_hit_rate 长期 0.83 高位（越基线 0.80，excess 远未达 MDE，若长期 >0.80 查 raw 重复行口径）；③ 门二 ew/regret p_perm 是否向 0.05 收敛（当前远高，无信号）；④ 既有 WIP git 漂移 40 项（非本轮引入）待人工 commit。
