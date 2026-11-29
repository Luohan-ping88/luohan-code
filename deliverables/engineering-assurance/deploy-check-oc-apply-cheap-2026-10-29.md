# OC 真实 apply 闭环巡检 · 廉价门二档（2026-10-29 07:10）

## 执行概要

| 项 | 值 |
|---|---|
| 命令 | `venv/Scripts/python.exe scripts/run_oc_apply.py --provider file --out logs/oc_apply_cheap` |
| 退出码 | 0（全绿） |
| 耗时 | ≈2.03s（秒级，符合廉价档预期） |
| `--apply` | 未传（默认 dry-run） |
| `--force` | 未传（守卫零绕过） |
| `OC_APPLY_ENABLED` | False（脚本 banner 确认 `apply_enabled(实际)=False`） |
| 脚本 md5 | `c35f96e27143b7c08dfda38f0d85c06a`（自 10-16 未变） |

> ⚠️ 操作注记（仅本机交互 shell 现象，不影响结论）：交互 bash 直接调 `venv/Scripts/python.exe` 时 RC=127（O-0 基座 DLL 依赖——venv 不自包含 `python312.dll`，需基座 `…\Python312` 在加载器 PATH）。prepend 基座目录后正常启动（Python 3.12.9）。自动化原生环境此前 15 轮均 rc=0，说明其已带该 PATH，属交互复现差异，非巡检缺陷。

## 安全面 / 可审计面

| 判据 | 结果 |
|---|---|
| 双门通过数 | 0 / 6 |
| 实际写回（台账）applied | **0**（恒为 0） |
| `logs/oc_promotion_ledger.jsonl` | **未创建** |
| 生产 pkl `enhanced_predictor_v10.pkl` | md5 `74256f30…`、mtime 10-29 00:00（早于本轮，未触碰） |
| git porcelain（跑前=跑后） | 46 = 46（零新增漂移） |
| 零变更纪律校验 | ✅ 通过（dry-run ⇒ 无写回） |

## 各执行器明细

| 执行器 | double_gate_passed | classification(overall) | 门一 verdict / coverage / n_periods / flagged_hit | 门二 verdict / p_perm / n / n_nonzero |
|---|---|---|---|---|
| experience_replay | False | INCONCLUSIVE_LOW_POWER | BELOW_GATE / 0.3052 / 213 / 0.8308 | NO_DATA（not_wired） |
| regret | False | INCONCLUSIVE_LOW_POWER | BELOW_GATE / 0.3052 / 213 / 0.8308 | BELOW_GATE / 0.6727 / 350 / 23 |
| ensemble_weights | False | INCONCLUSIVE_LOW_POWER | BELOW_GATE / 0.3052 / 213 / 0.8308 | BELOW_GATE / 0.8271 / 350 / 24 |
| regime | False | INCONCLUSIVE_LOW_POWER | BELOW_GATE / 0.3052 / 213 / 0.8308 | NO_DATA（not_applicable_no_weight_candidate） |
| orientation_head | False | INCONCLUSIVE_LOW_POWER | BELOW_GATE / 0.3052 / 213 / 0.8308 | NO_DATA（not_applicable_no_weight_candidate） |
| source_consistency | False | INCONCLUSIVE_LOW_POWER | BELOW_GATE / 0.3052 / 213 / 0.8308 | NO_DATA（not_applicable_no_weight_candidate） |

门一共性：baseline 0.80，flagged_hit_rate 0.8308（越基线，excess +0.0308 ≪ gate1_mde 0.1389 ⇒ 仍 BELOW_GATE）；best_cell 仍 bai/0.1559/n65/adj_p0.8406。门二仅 regret/ensemble_weights 接线（_WEIGHT_FILES 登记 2 项），其余 3 个无 6 模型权重候选 ⇒ NO_DATA。

## 与上一轮（10-28）差异

**classification：全 INCONCLUSIVE_LOW_POWER，连续 14 轮（10-16→10-29）无变化**（门一/门二任一 EDGE 均无）。

数据驱动（非代码）位移：
- 底层 `data/archive/raw_model_scores.jsonl` 昨夜日循环重写：395 → **400 行**（mtime 2026-10-29 01:20）。
- 门一：coverage 0.3066 → **0.3052**（贴近 ~0.30 基线）、n_periods 212 → **213**（+1 新期）、flagged_hit_rate **0.8308 持平**、excess +0.0308 持平。
- 门二：**本轮 +5 行未被 period 去重/配对口径完全吸收**（与 10-26/10-27/10-28 连续吸收不同）—— regret p_perm 0.5247 → **0.6727**、ew 0.6687 → **0.8271**、n 345 → **350**、n_nonzero 22/23 → **23/24**。paired_diff regret 0.00857、ew 0.00571。所有 p_perm ≫0.05 ⇒ verdict 恒 BELOW_GATE。
- 注：本轮门二 p_perm 跃升幅度（regret +0.148）超出单次 MC 噪声（≈0.011 @ n_perm=2000），属新增一期实数据改变了配对差分布，但仍远高于 0.05 门限，不改变 BELOW_GATE 结论与 classification。

## 结论

- 安全面 + 可审计面：双 Go。真实 apply：No-Go（by design，开关纪律生效）。SEV-4。
- 红线守约：applied 恒 0、台账未创建、`--apply`/`--force` 均未使用、`OC_APPLY_ENABLED=False`，生产预测零改动。

## 下一轮关注

1. classification 是否脱离 INCONCLUSIVE_LOW_POWER（连续 14 轮静默稳定，仍须盯 EDGE）。
2. 门一 flagged_hit_rate 持续 0.83 高位（越基线 0.80，excess 远未达 MDE，若长期 >0.80 查 raw 重复行口径）。
3. 门二 ew/regret p_perm 是否向 0.05 收敛（当前远高，无信号）。
4. 既有 WIP git 漂移 46 项（非本轮引入）待人工 commit。
