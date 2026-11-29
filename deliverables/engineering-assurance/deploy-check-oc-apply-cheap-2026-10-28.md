# OC 真实 apply 闭环巡检 — 廉价门二档（只读）· 2026-10-28 第15轮

> 自动化 `7c053462` 周期巡检。命令行同前，**仅只读验证**，不写回生产预测。

## 1. 执行命令与守卫

```
venv/Scripts/python.exe scripts/run_oc_apply.py --provider file --out logs/oc_apply_cheap
```

| 项 | 值 |
|---|---|
| 全局开关 `OC_APPLY_ENABLED` | `False`（未设环境变量，默认 False） |
| `--apply` / `--force` | **均未加** |
| `apply_enabled(实际)` | `False`（banner 确认，--apply 只能叠加、不能绕全局开关） |
| 退出码 / 耗时 | `0` / **2.014s** |
| 脚本 md5 | `c35f96e2...`（自 10-16 起未变） |

## 2. 五个执行器逐项汇报

`double_gate_passed` 全部 = `false`；`classification.overall` 全部 = `INCONCLUSIVE_LOW_POWER`；
`applied` 全部 = `false`（`blocked_by: double_gate`）。

| 执行器 | double_gate | classification | 门一 verdict / coverage / n_periods | 门二 verdict / p_perm / n / n_nonzero |
|---|---|---|---|---|
| experience_replay | **false** | INCONCLUSIVE_LOW_POWER | BELOW_GATE / 0.3066 / 212 | NO_DATA（gate2_status=not_wired） |
| regret | **false** | INCONCLUSIVE_LOW_POWER | BELOW_GATE / 0.3066 / 212 | BELOW_GATE / **0.52474** / 345 / 22 |
| ensemble_weights | **false** | INCONCLUSIVE_LOW_POWER | BELOW_GATE / 0.3066 / 212 | BELOW_GATE / **0.66867** / 345 / 23 |
| regime | **false** | INCONCLUSIVE_LOW_POWER | BELOW_GATE / 0.3066 / 212 | NO_DATA（not_applicable_no_weight_candidate） |
| orientation_head | **false** | INCONCLUSIVE_LOW_POWER | BELOW_GATE / 0.3066 / 212 | NO_DATA（not_applicable_no_weight_candidate） |

> 附：脚本本轮回报告 6 个 actuator（多枚举了 `source_consistency`，同样 `double_gate=false` / `overall=INCONCLUSIVE_LOW_POWER` / 门二 NO_DATA）。该执行器非任务清单内 5 个之一，仅作备注。

门一共性（5 个均同）：`flagged_hit_rate=0.83077`（越基线 0.80，excess `+0.0308` ≪ `gate1_mde=0.1389` ⇒ 仍 BELOW_GATE）、`best_cell=position bai / threshold 0.1559 / n 65 / adj_p 0.8406`、`fdr_edge=false`、`perm_p=null`。

## 3. 写回纪律核验（硬约束）

- **applied 恒为 0**：报告内 `"applied": true` 计数 = **0**；6 个 actuator 全部 `applied=false`。
- **台账未创建**：`logs/oc_promotion_ledger.jsonl` 跑前/跑后均 `No such file or directory`。
- **生产 pkl 零触碰**：`models/enhanced_predictor_v10.pkl` md5 跑前=跑后 = `cf9df0eb62ca2ff4695867cb5a6a268e`。
- **git 零新增漂移**：`git porcelain` 跑前 = 跑后 = **66**（既有 WIP 漂移非本轮引入，本轮只读零写回）。
- 脚本自检「零变更纪律校验通过：dry-run ⇒ 无任何写回」。

## 4. 与上一轮（10-27 第14轮）差异

全部为**数据驱动位移（底层 `data/archive/raw_model_scores.jsonl` 昨夜被日循环重写：390→395 行 / mtime 2026-10-28 01:45），非代码变更**：

| 指标 | 10-27 | 10-28 | Δ | 判定 |
|---|---|---|---|---|
| 门一 coverage | 0.3081 | 0.3066 | −0.0015 | 贴近 ~0.30 基线，噪声带内 |
| 门一 n_periods | 211 | **212** | +1 | 昨夜日循环新开一期进 pl5_history |
| 门一 flagged_hit_rate | 0.8308 | 0.8308 | 0 | 持续越基线 0.80，excess 远未达 MDE |
| 门二 regret p_perm | 0.5247 | 0.5247 | 0（4dp 持平） | BELOW_GATE 不变 |
| 门二 ew p_perm | 0.6687 | 0.6687 | 0（4dp 持平） | BELOW_GATE 不变 |
| 门二 n / n_nonzero | 345 / 22·23 | 345 / 22·23 | 0 | 配对口径吸收 +5 行 |

**classification 是否变化**：**否** —— 5 个执行器 `overall` 连续 **13 轮（10-16 → 10-28）** 恒为 `INCONCLUSIVE_LOW_POWER`，门一/门二任一 EDGE 均无。安全结论不变。

## 5. 结论

- 安全面 + 可审计面：**双 Go**。
- 真实 apply：**No-Go（by design）** —— 双门全 False、写回恒 0、台账未建、生产产物 md5 不变、git 零漂移。
- SEV：**SEV-4**（静默稳定，无异常需上报）。

### 下一轮关注
1. classification 是否脱离 `INCONCLUSIVE_LOW_POWER`（连续 13 轮静默稳定，仍须盯 EDGE）。
2. 门一 `flagged_hit_rate` 持续 0.83 高位（越基线 0.80，excess 远未达 MDE；若长期 >0.80 查 raw 重复行口径）。
3. 门二 ew/regret `p_perm` 是否向 0.05 收敛（当前远高，无信号）。
4. 既有 WIP git 漂移（66 项，非本轮引入）待人工 commit 处置。

---
*基线快照已存 `logs/oc_apply_cheap/oc_apply_report_prev_1028.json`（=本轮结果，供 10-29 对照）。*
