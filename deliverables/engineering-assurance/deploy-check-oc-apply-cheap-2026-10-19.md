# OC 真实 apply 闭环巡检 · 廉价门二档（只读）— 2026-10-19 07:10

## 执行
- 命令：`venv/Scripts/python.exe scripts/run_oc_apply.py --provider file --out logs/oc_apply_cheap`
- 禁用项：**无 `--apply`、无 `--force`**；`OC_APPLY_ENABLED = False`（oc_control.py:140）。
- 结果：rc=0，**1.789s**；零变更纪律校验通过（dry-run ⇒ 生产预测/台账均未改动）。
- 脚本 md5：`c35f96e27143b7c08dfda38f0d85c06a`（与 10-17/10-18 一致，O-78 后门修复已落地未提交）；git porcelain 108（首末一致，未引入漂移）。
- 底层 `data/archive/raw_model_scores.jsonl`：mtime 10-19 06:14，340 行（+10 vs 10-17 的 330，新增一期）；门一 `n_periods` 202→**203**。

## 逐执行器汇报

| 执行器 | double_gate_passed | classification | 门一 verdict / coverage / perm_p | 门二 verdict / p_perm / n / n_nonzero |
|---|---|---|---|---|
| experience_replay | False | INCONCLUSIVE_LOW_POWER | BELOW_GATE / 0.3005 / 0.9900 | NO_DATA（not_wired） |
| regret | False | INCONCLUSIVE_LOW_POWER | BELOW_GATE / 0.3005 / 0.9900 | BELOW_GATE / 0.6782 / 315 / 21 |
| ensemble_weights | False | INCONCLUSIVE_LOW_POWER | BELOW_GATE / 0.3005 / 0.9900 | BELOW_GATE / 0.6782 / 315 / 21 |
| regime | False | INCONCLUSIVE_LOW_POWER | BELOW_GATE / 0.3005 / 0.9900 | NO_DATA（无权重候选/休眠） |
| orientation_head | False | INCONCLUSIVE_LOW_POWER | BELOW_GATE / 0.3005 / 0.9900 | NO_DATA（非权重向量/影子态） |

- 门一（signal_gate）5 个执行器完全同值：flagged_hit=0.6885（baseline 0.80，excess −0.1115，方向负）；best_cell=**qian**（threshold 0.1563）。
- 门二仅 regret / ensemble_weights 接线（_WEIGHT_FILES 登记），paired_diff=0.00952（≪门二 MDE 0.6197）；其余 3 个 NO_DATA。
- 所有 perm_p ≫ 0.05 ⇒ 双门 verdict 恒 BELOW_GATE / NO_DATA。

## 写回纪律确认
- 5 执行器 `applied` 恒为 **False**；`apply_enabled` 恒 False。
- `logs/oc_promotion_ledger.jsonl` **未被创建**（ls 不存在）。
- 生产 models/config/weights 零改动（脚本自校验 + git porcelain 108 双证据）。

## 与上一轮（10-18）差异
- **classification：全 INCONCLUSIVE_LOW_POWER，与 10-18 无变化**（连续四轮 10-16→10-19 静默稳定）。
- 门一数据驱动位移（非代码）：coverage **0.4010→0.3005**（回落到 10-15/16 的 ~0.30 典型基线）、perm_p 0.9801→0.9900、n_periods 202→203、flagged_hit 0.7407→0.6885、excess −0.0593→−0.1115。根因 = `raw_model_scores.jsonl` 被日循环重写（330→340 行，新增一期）。
- 门二 regret/ew：p_perm 0.6517→0.6782、n 310→315、paired_diff 0.00968→0.00952、nz 21 不变（噪声带内）。
- 全部 verdict 仍 BELOW_GATE，无任一执行器出现 EDGE ⇒ 无上报事项。

## 结论
- 安全面 + 可审计面双 Go；真实 apply No-Go（by design，开关 False）。
- SEV-4。无需人工干预。
- 遗留（历史，非本轮引入）：O-78 漂移 — `scripts/run_oc_apply.py` 及 `src/core/observability/` 仍 `M` 未提交；守卫不可绕，但建议客户择期 commit。

## 产出文件
- `logs/oc_apply_cheap/oc_apply_report.json`（本轮覆盖）
- `logs/oc_apply_cheap/oc_apply_report_baseline_1018.json`（跨轮比对基线快照）
