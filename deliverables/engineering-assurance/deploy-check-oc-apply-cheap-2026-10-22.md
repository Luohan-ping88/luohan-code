# OC 真实 apply 闭环巡检 — 廉价门二档（只读）2026-10-22 07:12

> 自动化 `7c053462`（第九轮）。命令：
> `venv/Scripts/python.exe scripts/run_oc_apply.py --provider file --out logs/oc_apply_cheap`
> **硬约束**：未加 `--apply`/`--force`；`OC_APPLY_ENABLED=False`(oc_control.py:140)；真实写回 No-Go by design。

## 0. 巡检结论（Go/No-Go）

| 维度 | 结果 |
|---|---|
| 安全面（零变更纪律） | ✅ Go — 零写回，生产预测/台账均未改动 |
| 可审计面（重活替代·廉价门二） | ✅ Go — rc=0，2.184s，报告完整落盘 |
| 真实 apply | ⛔ No-Go（by design，双门 0 通过） |
| 严重级 | SEV-4（预期，连续七轮静默稳定） |

启动 banner 自证：`OC_APPLY_ENABLED = False` / `apply_enabled(实际) = False（--apply 只能叠加，不能绕过全局开关）`。
脚本自检：`✅ 零变更纪律校验通过：dry-run ⇒ 无任何写回`。

## 1. 逐执行器汇报

| 执行器 | double_gate_passed | classification(overall) | 门一 verdict | 门一 coverage / perm_p / n_periods | 门二 verdict | 门二 p_perm / n / n_nonzero | gate2_status |
|---|---|---|---|---|---|---|---|
| experience_replay | false | INCONCLUSIVE_LOW_POWER | BELOW_GATE | 0.3010 / 0.99502 / 206 | NO_DATA | — / — / — | not_wired |
| regret | false | INCONCLUSIVE_LOW_POWER | BELOW_GATE | 0.3010 / 0.99502 / 206 | BELOW_GATE | 0.66567 / 330 / 21 | wired |
| ensemble_weights | false | INCONCLUSIVE_LOW_POWER | BELOW_GATE | 0.3010 / 0.99502 / 206 | BELOW_GATE | 0.66567 / 330 / 21 | wired |
| regime | false | INCONCLUSIVE_LOW_POWER | BELOW_GATE | 0.3010 / 0.99502 / 206 | NO_DATA | — / — / — | not_applicable_no_weight_candidate |
| orientation_head | false | INCONCLUSIVE_LOW_POWER | BELOW_GATE | 0.3010 / 0.99502 / 206 | NO_DATA | — / — / — | not_applicable_no_weight_candidate |

门一公共静态量（5 执行器同享 `build_historical_pairs`）：
- `flagged_hit_rate`=0.6935、`baseline`=0.80 ⇒ `excess`=−0.1065（方向为负，低于基线）
- `best_cell`=qian / threshold 0.156 / n 62 / adj_p 0.5464
- `gate1_mde`=0.14224、`gate1_power_sufficient`=false

门二 `regret`/`ensemble_weights`（仅此两项 `_WEIGHT_FILES` 登记 6 模型权重向量）：
- `paired_diff`=0.00909、`gate2_mde`=0.61974（max(闭式0.60474, 离线锚0.61974)）、`gate2_power_sufficient`=false

> 门一/门二所有 `perm_p`/`p_perm` ≫ 0.05 ⇒ verdict 恒 `BELOW_GATE`/`NO_DATA`，无一 `EDGE`。

## 2. 写回纪律核验（步骤 3）

- **applied 恒为 0**：报告内 5/5 执行器 `"applied": false`；banner `实际写回(台账) : 0`。
- **台账未创建**：`ls logs/oc_promotion_ledger.jsonl` → `No such file or directory` ✅。
- **生产 pkl 零触碰**：`models/enhanced_predictor_v10.pkl` mtime `2026-10-22 01:41:35`，早于本轮 07:12 约 5.5h（为昨夜 22:00 日循环产物，非本巡检改写）。
- **git 零新增漂移**：`git status --porcelain` 行数跑前=跑后=30（本巡检只读）。
- **脚本守卫**：md5 `c35f96e27143b7c08dfda38f0d85c06a`（=O-78 后门修复工作树版，未提交，与 10-16 起持平）；`OC_APPLY_ENABLED=False` 硬编码未变。

## 3. 与上一轮（10-21）差异

| 指标 | 10-21 | 10-22 | Δ | 判定 |
|---|---|---|---|---|
| 门一 perm_p | 0.99502 | 0.99502 | ~0 | 噪声带内 |
| 门一 coverage | 0.3024 | 0.3010 | −0.0014 | 贴近 ~0.30 基线 |
| 门一 n_periods | 205 | 206 | +1 | 昨夜日循环新开一期 |
| 门一 flagged_hit | 0.6935 | 0.6935 | 0 | 不变 |
| 门一 excess | −0.1065 | −0.1065 | 0 | 不变（仍负向） |
| 门二 regret/ew p_perm | 0.6432 | 0.6657 | +0.0225 | <1×MC-sd，噪声带 |
| 门二 n | 325 | 330 | +5 | 新一期×5 位 |
| 门二 paired_diff | 0.00923 | 0.00909 | −0.00014 | 不变 |
| 门二 n_nonzero | 21 | 21 | 0 | 不变 |
| **classification** | 全 INCONCLUSIVE_LOW_POWER | 全 INCONCLUSIVE_LOW_POWER | **无变化** | 连续七轮静默稳定 |
| 双门通过数 | 0 | 0 | 0 | 恒 0 |

**根因（数据驱动，非代码）**：底层 `data/archive/raw_model_scores.jsonl` 被昨夜日循环重写（mtime `2026-10-22 06:31:33`，360→365 行，+5 行），`build_historical_pairs()` n_periods 205→206、gate2 n 325→330 同步上移。所有统计量均在零假设噪声带内小幅摆动，无任一门越过阈值 ⇒ **classification 连续七轮维持 INCONCLUSIVE_LOW_POWER，无 EDGE**。

## 4. 遗留 / 下一轮关注

1. **classification 是否脱离 INCONCLUSIVE_LOW_POWER**：连续七轮静默稳定，仍须盯门一/门二任一 `EDGE`（出现即上报）。
2. **门一 coverage 是否稳定在 ~0.30**：本轮 0.3010 贴近基线（10-19 曾回落 0.30 后稳定）。
3. **O-78 漂移**：脚本 md5 `c35f96e2`（后门修复已落地未提交）与 observability 工作树 8 文件漂移仍存（git porcelain=30，非本轮引入），待人工 commit。
4. **复用手法**：`oc_apply_report.json` 会被下轮覆盖 ⇒ 已快照 `logs/oc_apply_cheap/oc_apply_report_prev_1022.json` 备跨轮比对。

## 5. 交付物

- 本轮报告：`logs/oc_apply_cheap/oc_apply_report.json`（已落盘）
- 上一轮快照：`logs/oc_apply_cheap/oc_apply_report_prev_1021.json`
- 本轮快照（供下轮比对）：`logs/oc_apply_cheap/oc_apply_report_prev_1022.json`
- 本巡检纪要：`deliverables/engineering-assurance/deploy-check-oc-apply-cheap-2026-10-22.md`
