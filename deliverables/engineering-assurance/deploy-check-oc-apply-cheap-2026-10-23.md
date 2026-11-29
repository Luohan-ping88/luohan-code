# OC 真实 apply 闭环巡检 · 廉价门二档（只读）— 2026-10-23

> 自动化 7c053462 · 第十轮 · 命令：`venv/Scripts/python.exe scripts/run_oc_apply.py --provider file --out logs/oc_apply_cheap`
> 硬约束：未加 `--apply` / `--force`；`OC_APPLY_ENABLED=False`@oc_control.py:140；banner 确认 `apply_enabled(实际)=False`。

## 执行概要

| 项 | 值 |
|---|---|
| 时刻 | 2026-10-23 07:13:34 → 07:13:36（**1.828s**，rc=0） |
| 执行器总数 | 5 |
| 双门通过 | **0** |
| 实际写回(台账) | **0** |
| 零变更纪律 | ✅ 通过（生产预测/台账均未改动） |
| SEV | SEV-4（真实 apply No-Go by design） |
| 安全面 / 可审计面 | 双 **Go** |

## 逐执行器汇报

| 执行器 | double_gate_passed | classification(g1/g2/overall) | 门一 verdict/coverage | 门二 verdict / p_perm / n / n_nonzero |
|---|---|---|---|---|
| experience_replay | False | INCONCLUSIVE_LOW_POWER / INCONCLUSIVE_LOW_POWER / INCONCLUSIVE_LOW_POWER | BELOW_GATE / 0.3140 | NO_DATA（not_wired）/ — / — / 0 |
| regret | False | INCONCLUSIVE_LOW_POWER / INCONCLUSIVE_LOW_POWER / INCONCLUSIVE_LOW_POWER | BELOW_GATE / 0.3140 | BELOW_GATE / **0.5237** / **335** / **22** |
| ensemble_weights | False | INCONCLUSIVE_LOW_POWER / INCONCLUSIVE_LOW_POWER / INCONCLUSIVE_LOW_POWER | BELOW_GATE / 0.3140 | BELOW_GATE / **0.5237** / **335** / **22** |
| regime | False | INCONCLUSIVE_LOW_POWER / INCONCLUSIVE_LOW_POWER / INCONCLUSIVE_LOW_POWER | BELOW_GATE / 0.3140 | NO_DATA（not_applicable_no_weight_candidate）/ — / — / 0 |
| orientation_head | False | INCONCLUSIVE_LOW_POWER / INCONCLUSIVE_LOW_POWER / INCONCLUSIVE_LOW_POWER | BELOW_GATE / 0.3140 | NO_DATA（not_applicable_no_weight_candidate）/ — / — / 0 |

- 门一为 5 执行器共享：`perm_p=1.0`、`n_periods=207`、`flagged_hit=0.6769`、`baseline=0.80`、`excess=−0.1231`、`best_cell=qian/0.1559/n65/adj_p0.1899`。
- 门二仅 regret / ensemble_weights 接线（_WEIGHT_FILES 登记 2 项），其余 3 个 NO_DATA。
- 所有 p_perm / perm_p ≫ 0.05 ⇒ verdict 恒 BELOW_GATE / NO_DATA，无一 EDGE。

## 写回 / 守卫校验

- ✅ `applied=False` × 5；`double_gate_passed=False` × 5。
- ✅ `logs/oc_promotion_ledger.jsonl` **未被创建**。
- ✅ 生产 pkl `models/enhanced_predictor_v10.pkl` md5 `24af94376d2c5e18269bbfabf62a2838` 与跑前一致（未触碰）。
- ✅ `git status --porcelain` = 32（跑前=跑后，零新增漂移）。
- ✅ 脚本 md5 `c35f96e2`（O-78 后门修复已落地未提交，与历史轮一致）；无 `--apply`/`--force`，守卫零绕过。

## 与上一轮（10-22 第九轮）差异

差异均**数据驱动，非代码**（脚本 md5 不变；底层 `data/archive/raw_model_scores.jsonl` 被昨夜日循环重写：365→**370 行**，mtime 2026-10-23 05:33）。

| 指标 | 10-22 | 10-23 | Δ | 判定 |
|---|---|---|---|---|
| 门一 perm_p | 0.99502 | **1.0** | +0.005 | 噪声带内，仍≫0.05 |
| 门一 coverage | 0.3010 | 0.3140 | +0.013 | 贴近 ~0.30 基线 |
| 门一 n_periods | 206 | 207 | +1 | 昨夜新开一期 |
| 门一 flagged_hit | 0.6935 | 0.6769 | −0.017 | — |
| 门一 excess | −0.1065 | −0.1231 | −0.017 | 方向仍为负（低于基线） |
| 门一 best_cell n | (62) | 65 | +3 | 数据更新 |
| 门二 p_perm(regret/ew) | 0.6657 | 0.5237 | −0.142 | 噪声摆动，仍≫0.05 |
| 门二 n(regret/ew) | 330 | 335 | +5 | 新增 1 期 ×5 位 |
| 门二 paired_diff | 0.00909 | 0.01194 | +0.003 | — |
| 门二 n_nonzero | 21 | 22 | +1 | — |

- **classification：全 INCONCLUSIVE_LOW_POWER，与 10-22 连续八轮无变化**（门一/门二任一 EDGE 均无）。
- 无 EDGE、无写回、无生产改动 ⇒ 真实 apply 维持 No-Go（by design），系统静默稳定。

## 下一轮关注

1. classification 是否脱离 INCONCLUSIVE_LOW_POWER（连续八轮静默稳定，仍须盯 EDGE）。
2. 门一 coverage 是否稳定在 ~0.30（本轮 0.3140 贴近基线）。
3. O-78 漂移（脚本 md5 `c35f96e2` 未提交，git porcelain 32）是否人工 commit。
