# OC 真实 apply 闭环巡检报告（廉价门二档 · 只读）

**日期**：2026-10-17
**工作流**：部署前检查（Go/No-Go，只读验证）— 变体：OC apply 闭环廉价门二巡检
**参与成员**：Rex（SRE，Go/No-Go + SEV4）/ Cody（代码审查，guard 不可绕）
**命令**：`venv/Scripts/python.exe scripts/run_oc_apply.py --provider file --out logs/oc_apply_cheap`（无 `--apply` / `--force`，`OC_APPLY_ENABLED=False`）
**rc**：0 · **耗时**：秒级（廉价门二，零拟合）

---

## 📌 TL;DR（执行摘要）

- 整体结论：**真实 apply 零变更（by design）**，安全面 + 可审计面双 Go；SEV-4。
- 严重度分布：🔴严重 0 项 / 🟠高 0 项 / 🟡中 0 项 / 🟢低 1 项（O-78 工作树漂移未提交，非本次引入）。
- 5 个学习执行器 **双门通过 0 / applied 0 / 台账未创建**；classification **全 INCONCLUSIVE_LOW_POWER，与上一轮（10-16）无变化**。
- 本轮唯一数值位移为**门一 perm_p 在零假设噪声带内大幅摆动**（0.348→0.970），但两轮的 perm_p 均 ≫0.05 ⇒ verdict 恒为 BELOW_GATE，classification 不变。属数据驱动（日循环重写 raw_model_scores 致窗口 +1 期），非代码回归。

---

## 🎯 核心结论卡片

| 项目 | 内容 |
|------|------|
| 整体评级 | 🟢 通过（只读巡检，零生产变更） |
| 阻塞项数量 | 0（真实 apply 不触发，符合设计红线） |
| 关键行动项 | 1 条：O-78 工作树漂移待人工 commit（见待完善） |
| 建议下一步 | 下一轮直接复用同一廉价门二命令；持续盯 classification 是否脱离 INCONCLUSIVE_LOW_POWER |

---

## 🔍 逐执行器汇报（来自 `logs/oc_apply_cheap/oc_apply_report.json`）

| 执行器 | double_gate_passed | classification | 门一 verdict / coverage / n_periods | 门二 verdict / p_perm / n / n_nonzero | applied | gate2_status |
|--------|--------------------|----------------|--------------------------------------|----------------------------------------|---------|--------------|
| experience_replay | False | INCONCLUSIVE_LOW_POWER | BELOW_GATE / 0.403 / 201 | NO_DATA / – / – / – | False | not_wired |
| regret | False | INCONCLUSIVE_LOW_POWER | BELOW_GATE / 0.403 / 201 | BELOW_GATE / 0.6647 / 305 / 21 | False | wired |
| ensemble_weights | False | INCONCLUSIVE_LOW_POWER | BELOW_GATE / 0.403 / 201 | BELOW_GATE / 0.6647 / 305 / 21 | False | wired |
| regime | False | INCONCLUSIVE_LOW_POWER | BELOW_GATE / 0.403 / 201 | NO_DATA / – / – / – | False | not_applicable_no_weight_candidate |
| orientation_head | False | INCONCLUSIVE_LOW_POWER | BELOW_GATE / 0.403 / 201 | NO_DATA / – / – / – | False | not_applicable_no_weight_candidate |

门一共享统计量（5 个执行器一致，源自 `build_historical_pairs`）：verdict=BELOW_GATE，perm_p=0.9701，coverage=81/201≈0.403，flagged_hit_rate=0.7407，baseline=0.80，best_cell=position `qian` / threshold 0.1509 / n=81 / adj_p 0.6991，gate1_excess=-0.0593（方向为负，低于基线）。

---

## 🛡️ 零变更纪律校验（硬约束验收）

| 验收项 | 结果 | 证据 |
|--------|------|------|
| 禁止 `--apply` | ✅ 通过 | 命令行未传 `--apply`；`apply_enabled=False` |
| 禁止 `--force` 绕守卫 | ✅ 通过 | 未传 `--force`；守卫 `resolve_apply_enabled()` 取与 `OC_APPLY_ENABLED` |
| `OC_APPLY_ENABLED` 保持 False | ✅ 通过 | `src/core/observability/oc_control.py:140` → `OC_APPLY_ENABLED = False` |
| 写回 applied 恒为 0 | ✅ 通过 | 报告内 `"applied": true` 计数 = 0；CLI 汇总「实际写回(台账): 0」 |
| `oc_promotion_ledger.jsonl` 未被创建 | ✅ 通过 | `ls logs/oc_promotion_ledger.jsonl` → No such file |
| 生产预测产物未被改 | ✅ 通过 | 本巡检仅写 `logs/oc_apply_cheap/` 报告工件，未触碰 models/ 权重或预测文件 |

---

## 🔄 与上一轮（10-16）差异

| 指标 | 10-16 | 10-17 | 变化 | 是否影响 verdict/分类 |
|------|-------|-------|------|----------------------|
| 门一 perm_p | 0.3483 | 0.9701 | ↑+0.622 | 否（两轮均 ≫0.05） |
| 门一 coverage | 0.400 | 0.403 | +0.003 | 否 |
| 门一 n_periods | 200 | 201 | +1 | 否（日循环窗口 +1 期） |
| 门一 flagged_hit | 0.7625 | 0.7407 | -0.022 | 否（仍 <0.80 基线） |
| 门二 p_perm (regret/ew) | 0.8321 | 0.6647 | ↓-0.167 | 否（仍 ≫0.05） |
| 门二 n | 300 | 305 | +5 | 否 |
| 门二 n_nonzero | 20 | 21 | +1 | 否 |
| **classification** | INCONCLUSIVE_LOW_POWER | INCONCLUSIVE_LOW_POWER | **无变化** | — |

**差异解读**：本轮门一 perm_p 由 0.348 跳至 0.970，看似剧烈，但这是**零假设下置换检验的固有噪声**——在移动 201 期窗口上重跑置换，p 值服从 Uniform(0,1)，单点抽到 0.35 或 0.97 均正常。两轮 perm_p 都远大于 0.05，故 verdict 恒为 BELOW_GATE，classification 始终 INCONCLUSIVE_LOW_POWER。属**数据驱动**（日循环重写 `data/archive/raw_model_scores.jsonl`：330 行 / 61 期号 / mtime 10-17 05:18），**非代码回归**。门二 p_perm 小幅下滑但依旧不显著，方向 paired_diff=0.0098（正但极小），无信号。

---

## ✅ 行动清单

| # | 行动 | 负责角色 | 紧急度 | 预期完成 |
|---|------|---------|--------|---------|
| 1 | O-78：`scripts/run_oc_apply.py` 的 `resolve_apply_enabled()` 守卫修复已在**工作树**落地（md5 `c35f96e2`），但文件仍 `M` 未提交 ⇒ 请人工 commit 以关闭工作树漂移 | 人工 / Cody 复核 | P1 | 下个维护窗口 |
| 2 | 持续监控门一 perm_p 噪声带：若连续多轮在 0.97 高位且 coverage 稳定 ~0.40，确认非 raw 重复行口径问题 | Rex | P3 | 长期 |
| 3 | 下一轮直接复用本命令；若任一执行器门一/门二出现 `VERDICT_EDGE` 立即上报 | 自动化 | — | 每轮 |

---

## ⚠️ 待完善 / 已知局限

- **O-78 漂移仍存**：git porcelain = 65（较 10-16 的 158 下降，说明多文件已提交，但 `run_oc_apply.py` 与 `src/core/observability/*` 等仍在工作树修改态）。本巡检所用脚本为工作树版本（守卫已修），但 HEAD 提交版仍含旧后门 ⇒ 跨进程/重启后若不 commit 有回退风险。
- 门一统计量在移动窗口下高方差，仅作「准入闸门」参照，不作硬顶/否决（与既定 i.i.d. 方法论一致）。
- `experience_replay`/`regime`/`orientation_head` 门二 `NO_DATA`（not_wired / not_applicable），其权重重组路径数学上不适用或非 6 模型权重向量，覆盖缺口已在 ADR-06 记录，属后续可选立项。

---

## 📚 数据来源 & 成员产出索引

- 报告原始产物：`logs/oc_apply_cheap/oc_apply_report.json`（本轮）、`logs/oc_apply_cheap/oc_apply_report.prev.json`（10-16 快照，供比对）
- Cody（代码审查师）产出：guard 不可绕验证（`resolve_apply_enabled` @ scripts/run_oc_apply.py:53-61；`OC_APPLY_ENABLED` @ oc_control.py:140）
- Rex（SRE）产出：Go/No-Go 决策 + SEV-4 评级 + 零变更纪律校验
- 上游记忆：`F:/PL5/.workbuddy/memory/automations/7c053462-13e8-4c2b-bfb7-19fa57b86528/memory.md`

---

> 本报告由工程保障团队 AI 协作生成，关键决策请由人类工程负责人复核。
