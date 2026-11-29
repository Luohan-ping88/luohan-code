# OC 真实 apply 闭环巡检 · 廉价门二档（2026-10-25 07:10）

> 第 12 轮廉价门二只读巡检。命令：`venv/Scripts/python.exe scripts/run_oc_apply.py --provider file --out logs/oc_apply_cheap`（无 `--apply` / `--force`，`OC_APPLY_ENABLED=False@oc_control.py:140`）。

## 执行摘要

| 项 | 结果 |
|---|---|
| 退出码 / 耗时 | rc=0 / **4.853s** |
| 启动 banner `apply_enabled(实际)` | **False**（--apply 仅叠加，无法绕过全局开关） |
| 学习执行器总数 | 5 |
| 双门通过数 | **0** |
| 实际写回（台账） | **0** |
| `logs/oc_promotion_ledger.jsonl` | **未创建**（GOOD） |
| 生产 pkl `enhanced_predictor_v10.pkl` md5 | `f729170ca52b0f9622bb66fda6659625`（跑前=跑后，mtime 10-25 02:01 早于本轮，未触碰） |
| git porcelain | 49（跑前=跑后，零新增漂移） |
| 零变更纪律校验 | ✅ 通过：dry-run ⇒ 无任何写回（生产预测/台账均未改动） |
| 安全面 / 可审计面 | 双 Go |
| 真实 apply | No-Go（by design） |
| 严重度 | SEV-4 |

## 逐执行器明细

门一（signal_gate）对全部 5 执行器**完全一致**：verdict=`BELOW_GATE`、coverage=**0.31100**、n_periods=**209**、flagged_hit_rate=**0.83077**、baseline=0.80、best_cell=`bai`/0.1559/n65/adj_p 0.7838、gate1_excess=**+0.03077**。

| 执行器 | double_gate_passed | classification(overall) | 门一 verdict | 门一 coverage | 门二 verdict | 门二 p_perm | 门二 n | 门二 n_nonzero |
|---|---|---|---|---|---|---|---|---|
| experience_replay | False | INCONCLUSIVE_LOW_POWER | BELOW_GATE | 0.31100 | NO_DATA | — | — | — |
| regret | False | INCONCLUSIVE_LOW_POWER | BELOW_GATE | 0.31100 | BELOW_GATE | 0.52474 | 345 | 22 |
| ensemble_weights | False | INCONCLUSIVE_LOW_POWER | BELOW_GATE | 0.31100 | BELOW_GATE | 0.66867 | 345 | 23 |
| regime | False | INCONCLUSIVE_LOW_POWER | BELOW_GATE | 0.31100 | NO_DATA | — | — | — |
| orientation_head | False | INCONCLUSIVE_LOW_POWER | BELOW_GATE | 0.31100 | NO_DATA | — | — | — |

> 门二 status 说明：experience_replay=`not_wired`（只读巡检路径未接物化器，覆盖缺口记 ADR-06 §2/§8）；regime / orientation_head=`not_applicable_no_weight_candidate`（候选非 6 模型权重向量，且当前休眠/影子关闭）。仅 regret / ensemble_weights 真正走门二权重重组（_WEIGHT_FILES 登记）。

## 与上一轮（10-24）的差异

| 指标 | 10-24 | 10-25 | 变化 | 判读 |
|---|---|---|---|---|
| n_periods（门一） | 208 | **209** | +1 | 昨夜日循环新开一期进 pl5_history（数据驱动，非代码） |
| coverage（门一） | 0.3125 | 0.31100 | −0.0015 | 噪声带内 |
| flagged_hit_rate（门一） | 0.83077 | 0.83077 | 0.0 | 持平；仍越过基线 0.80，但 excess +0.0308 ≪ gate1_mde 0.1389 ⇒ 仍 BELOW_GATE |
| regret p_perm（门二） | 0.51074 | 0.52474 | +0.0140 | ≫0.05，噪声摆动 |
| ensemble_weights p_perm（门二） | 0.66417 | 0.66867 | +0.0045 | ≫0.05，噪声摆动 |
| 门二 n | 340 | **345** | +5 | +1 新期 × 5 位（与 n_periods+1 一致） |
| regret n_nonzero | 22 | 22 | 0 | 结构稳定 |
| ensemble_weights n_nonzero | 23 | 23 | 0 | 结构稳定 |
| classification | INCONCLUSIVE_LOW_POWER | INCONCLUSIVE_LOW_POWER | **无变化** | 门一/门二任一 EDGE 均无 |

**结论**：classification**全 INCONCLUSIVE_LOW_POWER，连续第十轮无变化**。所有 p_perm / p ≫ 0.05，verdict 恒 BELOW_GATE / NO_DATA。差异纯数据驱动（昨夜日循环重写 `raw_model_scores.jsonl` 至 380 行 / mtime 10-25 06:27，新增一期），Δ 均 <1×MC-sd，噪声带内。脚本 md5 `c35f96e2`（自 10-16 起不变，O-78 后门修复已固化），无代码变更。

## 下一轮关注
1. classification 是否脱离 INCONCLUSIVE_LOW_POWER（连续十轮静默稳定，仍要盯 EDGE；任一 EDGE 立即上报）。
2. 门一 flagged_hit_rate 持续高位 0.83（越过基线 0.80），excess 远未达 MDE（0.1389）；若长期 >0.80 查 raw 重复行 last-wins 口径。
3. 门二 regret/ew p_perm 是否向 0.05 收敛（当前远高，无信号）。
4. 跨轮比对快照：`logs/oc_apply_cheap/oc_apply_report_prev_1025.json`（=10-24 结果），`oc_apply_report_prev_1024.json`（=10-23 结果）。
