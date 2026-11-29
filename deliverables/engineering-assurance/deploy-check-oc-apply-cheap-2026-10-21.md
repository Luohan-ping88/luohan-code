# OC 真实 apply 闭环巡检 · 廉价门二档（只读）— 2026-10-21 07:10

> 档位：廉价门二（`--provider file`，门一复用 `build_historical_pairs`，门二用 `data/archive/raw_model_scores.jsonl` 逐期 6 模型分布按 base/cand 权重重组，零拟合、秒级、无泄漏）。
> 硬约束：**未加 `--apply`、未加 `--force`**；`OC_APPLY_ENABLED` 保持 `False`（脚本启动 banner 已确认 `apply_enabled(实际) = False`）。

## 0. 执行与守卫

| 项 | 值 |
|---|---|
| 命令 | `venv/Scripts/python.exe scripts/run_oc_apply.py --provider file --out logs/oc_apply_cheap` |
| 退出码 / 耗时 | `rc=0` / **1.783s**（对比首轮重活 44.7min） |
| 全局开关 `OC_APPLY_ENABLED` | `False`（`oc_control.py:140`） |
| 实际 apply_enabled | `False`（--apply 只叠加，不能绕过全局开关） |
| 双门通过数 | **0 / 5** |
| 实际写回（台账） | **0** |
| 纪律校验 | ✅ 零变更：生产预测 / 台账均未改动 |
| `logs/oc_promotion_ledger.jsonl` | **未创建** |
| 生产 pkl md5 | `60278ad0187bbbd598d122712e815ed7`（与跑前一致，无改动） |
| git porcelain | **27**（与跑前一致，本轮零新增漂移；O-78 工作树漂移为历史遗留，非本轮引入） |
| 脚本 md5 | `c35f96e27143b7c08dfda38f0d85c06a`（O-78 后门修复版，未提交） |

## 1. 逐执行器汇报

`double_gate_passed`、`classification`、门一 `verdict/coverage`、门二 `verdict/p_perm/n/n_nonzero`。
n_nonzero：experience_replay=未接线、regime/orientation_head=不适配（权重候选非 6 模型权重向量）→ 门二 NO_DATA。

| 执行器 | double_gate_passed | classification(overall) | 门一 verdict | 门一 coverage | 门二 verdict | 门二 p_perm | 门二 n | 门二 n_nonzero |
|---|---|---|---|---|---|---|---|---|
| experience_replay | **false** | INCONCLUSIVE_LOW_POWER | BELOW_GATE | 0.3024 | NO_DATA | — | — | 0 (not_wired) |
| regret | **false** | INCONCLUSIVE_LOW_POWER | BELOW_GATE | 0.3024 | BELOW_GATE | 0.6432 | 325 | 21 |
| ensemble_weights | **false** | INCONCLUSIVE_LOW_POWER | BELOW_GATE | 0.3024 | BELOW_GATE | 0.6432 | 325 | 21 |
| regime | **false** | INCONCLUSIVE_LOW_POWER | BELOW_GATE | 0.3024 | NO_DATA | — | — | 0 (not_applicable) |
| orientation_head | **false** | INCONCLUSIVE_LOW_POWER | BELOW_GATE | 0.3024 | NO_DATA | — | — | 0 (not_applicable) |

### 门一（`build_historical_pairs` 全执行器共享）
- verdict `BELOW_GATE`；perm_p = **0.99502**（≫0.05）；coverage = 0.3024；n_periods = 205；n_cells = 10
- flagged_hit_rate = 0.6935；baseline = 0.80 ⇒ excess = **−0.1065**（方向为负，未达基线）
- best_cell = qian / threshold 0.156 / n 62 / adj_p 0.5464
- gate1_mde = 0.1422（乐观闭式下界，FDR/置换未计入，**反保守**，不得单独支撑 EDGE）

### 门二（仅 regret / ensemble_weights 接线，6 模型权重向量）
- verdict `BELOW_GATE`；p_perm = **0.6432**（≫0.05）；n = 325；n_perm = 2000；n_nonzero = 21
- paired_diff = 0.00923；fdr_q = 0.6432；gate2_mde = 0.6197（max(闭式, 离线锚)，构造性只收紧）
- gate2_power_sufficient = false

## 2. 写回确认
- **applied 恒为 0**：5 执行器 `applied=false`，`blocked_by=double_gate`；`OC_APPLY_ENABLED=False` 为最终闸门（`oc_control.py:640`）。
- **台账未创建**：`logs/oc_promotion_ledger.jsonl` 不存在（独立直查 `OC_APPLY_ENABLED` 拦截，写回点永不触发）。
- 生产 pkl / config / weights 窗口零改动，md5 无变化。

## 3. 与上一轮（2026-10-20 07:10）的差异

差异**全部数据驱动（底层 `raw_model_scores.jsonl` 被日循环重写：360 行 / mtime 2026-10-21 05:39），非代码改动**。

| 指标 | 10-20 | 10-21 | Δ | 判读 |
|---|---|---|---|---|
| 门一 perm_p | 0.99005 | 0.99502 | +0.005 | 噪声带内，仍 ≫0.05 |
| 门一 coverage | 0.3039 | 0.3024 | −0.0015 | 贴近 ~0.30 基线，平稳 |
| 门一 n_periods | 204 | 205 | +1 | 昨夜新开一期 |
| 门一 flagged_hit | 0.6935 | 0.6935 | ≈0 | 不变 |
| 门一 excess | −0.1065 | −0.1065 | ≈0 | 不变 |
| 门二 p_perm（regret/ew） | 0.6782 | 0.6432 | −0.035 | <1×MC-sd，噪声带内 |
| 门二 n | 320 | 325 | +5 | 一期 ×5 位 |
| 门二 paired_diff | 0.00938 | 0.00923 | −0.00015 | 略降 |
| 门二 n_nonzero | 21 | 21 | 0 | 不变 |
| 门二 gate2_mde | 0.6197 | 0.6197 | 0 | 不变 |

### ★ classification 是否变化
**无任何变化** —— 5 执行器 `overall` 全为 `INCONCLUSIVE_LOW_POWER`，与 10-20 完全一致；自 10-16 起已连续 **6 轮** 静默稳定（门一/门二任一 `VERDICT_EDGE` 均无）。

## 4. 结论
- **安全面 + 可审计面双 Go**；真实 apply **No-Go(by design)**，SEV-4。
- 无 EDGE、无写回、无台账、无生产漂移；廉价门二档端到端通过。
- **待人工处置（历史遗留，非本轮）**：O-78 工作树漂移（`scripts/run_oc_apply.py` 与 `src/core/observability/` 若干文件为 `M`，未提交）——守卫已落地，仅待 commit。

## 5. 下一轮关注
1. classification 是否脱离 `INCONCLUSIVE_LOW_POWER`（若门一/门二任一出现 `EDGE` 立即上报）。
2. 门一 coverage 是否稳定 ~0.30（本轮 0.3024 贴近基线）。
3. O-78 漂移是否人工 commit。
