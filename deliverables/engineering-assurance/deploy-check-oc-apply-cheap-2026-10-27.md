# OC 真实 apply 闭环巡检 — 廉价门二档（2026-10-27 07:15）

> 自动化 `7c053462-13e8-4c2b-bfb7-19fa57b86528` 第 14 轮。只读、无拟合、秒级、零泄漏。
> 命令：`venv/Scripts/python.exe scripts/run_oc_apply.py --provider file --out logs/oc_apply_cheap`
> 硬约束：`OC_APPLY_ENABLED=False`，未加 `--apply` / `--force`，守卫零绕过。

## 一、执行摘要

| 项 | 结果 |
|---|---|
| 返回码 rc | 0（≈2.0s，07:15:19→07:15:21） |
| 学习执行器总数 | 5 |
| 双门通过数 | **0** |
| 实际写回（台账） | **0** |
| 全局开关 OC_APPLY_ENABLED | **False** |
| `apply_enabled(实际)` | **False**（banner 确认，`--apply` 仅叠加不能绕过全局开关） |
| 零变更纪律校验 | ✅ 通过：dry-run ⇒ 生产预测/台账均未改动 |
| 生产 pkl md5 | `7839c7e188d6c090ef116a74172ed961`（跑前=跑后，未触碰） |
| git porcelain | 41（跑前=跑后，零新增漂移） |
| 脚本 md5 | `c35f96e27143b7c08dfda38f0d85c06a`（自 10-16 未变） |
| 台账 `logs/oc_promotion_ledger.jsonl` | **未创建** ✅ |
| 安全面 / 可审计面 | **双 Go** |
| 真实 apply | **No-Go（by design）** |
| SEV | **SEV-4**（无信号、无写回、无漂移） |

## 二、逐执行器汇报（门一=signal_gate，门二=admission_gate）

| 执行器 | double_gate_passed | classification(overall) | 门一 verdict | coverage | n_periods | flagged_hit_rate | excess | baseline | gate2_status | 门二 verdict | p_perm | n | n_nonzero | paired_diff |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| experience_replay | False | INCONCLUSIVE_LOW_POWER | BELOW_GATE | 0.3081 | 211 | 0.8308 | +0.0308 | 0.80 | not_wired | NO_DATA | – | – | – | – |
| regret | False | INCONCLUSIVE_LOW_POWER | BELOW_GATE | 0.3081 | 211 | 0.8308 | +0.0308 | 0.80 | wired | BELOW_GATE | 0.5247 | 345 | 22 | 0.01159 |
| ensemble_weights | False | INCONCLUSIVE_LOW_POWER | BELOW_GATE | 0.3081 | 211 | 0.8308 | +0.0308 | 0.80 | wired | BELOW_GATE | 0.6687 | 345 | 23 | 0.00870 |
| regime | False | INCONCLUSIVE_LOW_POWER | BELOW_GATE | 0.3081 | 211 | 0.8308 | +0.0308 | 0.80 | not_applicable_no_weight_candidate | NO_DATA | – | – | – | – |
| orientation_head | False | INCONCLUSIVE_LOW_POWER | BELOW_GATE | 0.3081 | 211 | 0.8308 | +0.0308 | 0.80 | not_applicable_no_weight_candidate | NO_DATA | – | – | – | – |

- **门一 excess** = flagged_hit_rate − baseline = 0.8308 − 0.80 = **+0.0308**；gate1_mde = **0.1389**。excess ≪ MDE ⇒ 仍 BELOW_GATE（方向翻正但未达可行动阈值）。
- **门二**：regret / ensemble_weights `p_perm` 0.5247 / 0.6687，均 ≫ 0.05 ⇒ BELOW_GATE；其余 3 个 `NO_DATA`（`_WEIGHT_FILES` 仅登记 regret/ensemble_weights 两项权重向量，或等于非权重候选不适用）。

## 三、写回纪律确认（步骤 3）

- `applied`：5 执行器**全部 False**（恒为 0）→ 无任何生产预测/权重写回。
- `logs/oc_promotion_ledger.jsonl`：**未被创建**（跑后 `ls` 确认缺失）。
- 生产 `models/enhanced_predictor_v10.pkl` md5 跑前=跑后一致；models/config/weights 窗口零改动。

## 四、与上一轮（10-26 第十三轮）差异

| 指标 | 10-26 | 10-27 | Δ | 判定 |
|---|---|---|---|---|
| classification（5 执行器） | INCONCLUSIVE_LOW_POWER | INCONCLUSIVE_LOW_POWER | **无变化** | ✓ |
| 门一 coverage | 0.3095 | 0.3081 | −0.0014 | 噪声带（<1×MC-sd） |
| 门一 n_periods | 210 | 211 | +1 | 昨夜日循环新开一期进 pl5_history |
| 门一 flagged_hit_rate | 0.8308 | 0.8308 | 0 | 持平，仍越基线 0.80，excess +0.0308 ≪ MDE |
| 门二 regret p_perm | 0.5247 | 0.5247 | 0（4dp） | 持平 |
| 门二 regret n / n_nonzero | 345 / 22 | 345 / 22 | 0 / 0 | 持平 |
| 门二 ew p_perm | 0.6687 | 0.6687 | 0（4dp） | 持平 |
| 门二 ew n / n_nonzero | 345 / 23 | 345 / 23 | 0 / 0 | 持平 |
| `raw_model_scores.jsonl` | 385 行 / mtime 10-26 06:12 | 390 行 / mtime 10-27 05:11 | +5 行（+1 期） | 日循环重写，被配对口径吸收 |

**结论**：差异完全由底层 `data/archive/raw_model_scores.jsonl` 被昨夜日循环重写（+5 行 = 新一期）驱动，属数据驱动而非代码变更。所有 p_perm / p ≫ 0.05 ⇒ verdict 恒 BELOW_GATE / NO_DATA。**classification 自 10-16 起连续 12 轮（10-16→10-27）恒为 INCONCLUSIVE_LOW_POWER，无任何门一/门二 EDGE。**

## 五、下一步关注

1. **classification 是否脱离 INCONCLUSIVE_LOW_POWER**（连续 12 轮静默稳定，仍须盯任一 EDGE——出现即立即上报）。
2. **门一 flagged_hit_rate 持续 0.83 高位**（越基线 0.80，excess 远未达 MDE；若长期 >0.80 查 raw 重复行 last-wins 口径）。
3. **门二 ew/regret p_perm 是否向 0.05 收敛**（当前远高，无信号）。
4. 跨轮比对快照已落 `logs/oc_apply_cheap/oc_apply_report_prev_1027.json`（=本轮结果，供 10-28 对照）。
