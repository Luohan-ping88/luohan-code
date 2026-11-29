# OC 真实 apply 闭环巡检 · 廉价门二档（只读）

**日期**：2026-10-18
**工作流**：部署前检查（Go/No-Go，只读巡检）
**参与成员**：Rex（SRE，Go/No-Go + 写回纪律校验）+ Cody（代码审查，守卫不可绕验证）

---

## 📌 TL;DR（执行摘要）

- **整体结论**：安全面 ✅ Go · 可审计面 ✅ Go · 真实 apply ⛔ No-Go（by design，全局开关 False）。
- **严重度分布**：🔴严重 0 / 🟠高 0 / 🟡中 0 / 🟢低 0（纯数据驱动噪声摆动，无新缺陷）。
- **5 执行器双门通过 0 / applied 0 / 台账未创建**；`OC_APPLY_ENABLED=False` 全程生效，`--apply`/`--force` 均未使用。
- **classification 本轮无变化**：5 个执行器 overall 全部 `INCONCLUSIVE_LOW_POWER`（与 10-16、10-17 连续三轮一致）。
- **唯一数据驱动变化**：门一 `n_periods` 201→202（昨夜新开一期已进入 `pl5_history`），门二 `n` 305→310；所有 `perm_p` 仍 ≫0.05，verdict 恒 `BELOW_GATE`。

---

## 🎯 核心结论卡片

| 项目 | 内容 |
|------|------|
| 整体评级 | 🟢 通过（只读巡检，零变更） |
| 阻塞项数量 | 0 |
| 关键行动项 | 1 条（O-78 工作树漂移仍未 commit，属历史遗留，非本轮引入） |
| 建议下一步 | 维持每日廉价门二巡检；若任一门出现 `EDGE_DETECTED` 立即上报人工处置 |

---

## 🔍 逐执行器汇报（廉价门二档）

| 执行器 | double_gate_passed | classification(overall) | 门一 verdict/coverage | 门一 perm_p | 门二 verdict | 门二 p_perm | 门二 n | 门二 n_nonzero | 写回 applied |
|--------|:--:|:--:|:--:|:--:|:--:|:--:|:--:|:--:|:--:|
| experience_replay | False | INCONCLUSIVE_LOW_POWER | BELOW_GATE / 0.4010 | 0.9801 | NO_DATA（not_wired） | — | — | 0 | False |
| regret | False | INCONCLUSIVE_LOW_POWER | BELOW_GATE / 0.4010 | 0.9801 | BELOW_GATE | 0.6517 | 310 | 21 | False |
| ensemble_weights | False | INCONCLUSIVE_LOW_POWER | BELOW_GATE / 0.4010 | 0.9801 | BELOW_GATE | 0.6517 | 310 | 21 | False |
| regime | False | INCONCLUSIVE_LOW_POWER | BELOW_GATE / 0.4010 | 0.9801 | NO_DATA（无权重候选） | — | — | 0 | False |
| orientation_head | False | INCONCLUSIVE_LOW_POWER | BELOW_GATE / 0.4010 | 0.9801 | NO_DATA（无权重候选） | — | — | 0 | False |

**门一方向**：`gate1_excess = -0.0593`（flagged_hit 0.7407 < baseline 0.80，方向为负、量级 ~−0.06），远低于可判定阈值 ⇒ 永不触发 `EDGE_DETECTED`。
**门二方向**（regret/ew）：`paired_diff = +0.0097`，且 `p_perm=0.6517` ≫0.05 ⇒ `BELOW_GATE`，绝不通过。

---

## 🔁 与上一轮（10-17）差异

| 指标 | 10-17（prev） | 10-18（cur） | 判读 |
|------|:--:|:--:|:--|
| 门一 perm_p（5 执行器同值） | 0.9701 | 0.9801 | 噪声带内大幅摆动，仍 ≫0.05 |
| 门一 coverage | 0.4030 | 0.4010 | 基本持平 ~0.40 |
| 门一 n_periods | 201 | 202 | +1 期，昨夜新开一期进入 `pl5_history`（数据驱动） |
| 门一 flagged_hit_rate | 0.7407 | 0.7407 | 完全不变 |
| 门一 verdict | BELOW_GATE | BELOW_GATE | 不变 |
| 门二 verdict（regret/ew） | BELOW_GATE | BELOW_GATE | 不变 |
| 门二 p_perm（regret/ew） | 0.6647 | 0.6517 | 略降，仍 ≫0.05 |
| 门二 n（regret/ew） | 305 | 310 | +5（底层 `raw_model_scores.jsonl` 数据集稳定，330 行/mtime 10-17 05:18；跨轮计数口径一致） |
| 门二 n_nonzero | 21 | 21 | 不变 |
| classification（5 执行器） | INCONCLUSIVE_LOW_POWER | INCONCLUSIVE_LOW_POWER | **无变化** |
| applied / 台账 | 0 / 未创建 | 0 / 未创建 | 无变化 |

**结论**：本轮与 10-17 的差异纯属零假设噪声摆动 + 夜间盘面新增一期，无任何门判定、classification 或写回行为变化。系统处于稳态保守区。

---

## ✅ 写回纪律校验（硬约束验收）

| 校验项 | 结果 |
|--------|------|
| 命令含 `--apply` | ❌ 未使用 |
| 命令含 `--force` 绕守卫 | ❌ 未使用 |
| `OC_APPLY_ENABLED` 运行时值 | `False`（oc_control.py:140 直查） |
| `applied` 字段（5 执行器） | 全部 `False` |
| `logs/oc_promotion_ledger.jsonl` | 未创建（确认不存在） |
| 生产 models/config/weights | 零改动（dry-run 声明通过，控制台「零变更纪律校验通过」） |
| rc / 耗时 | 0 / 6.79s |

---

## ✅ 行动清单（按优先级排序）

| # | 行动 | 负责角色 | 紧急度 | 预期完成 |
|---|------|---------|--------|---------|
| 1 | 维持每日 07:10 廉价门二只读巡检；任一门出现 `EDGE_DETECTED` 立即上报 | Rex | P3（常态） | 持续 |
| 2 | **O-78 工作树漂移待人工 commit**：`scripts/run_oc_apply.py` 仍为 `M`（md5 c35f96e2，O-78 后门修复已落地未提交），`src/core/observability/` 另有 3 文件 `M`。漂移非本轮引入，但建议择机提交以消红 | Cody | P2 | 客户确认后 |
| 3 | 若门一 coverage 持续 ~0.40（非 ~0.30 基线），排查 `raw_model_scores.jsonl` 重复行 last-wins 口径 | Rex | P3 | 观察 |

---

## ⚠️ 待完善 / 已知局限

- `experience_replay` / `regime` / `orientation_head` 门二为 `NO_DATA`：前两者非 6 模型权重向量（重组路径不适用），experience_replay 物化器按 ADR-06 刻意未接线以避免拉起重模型栈（实测导入 1.85s）。此为设计性盲区，非缺陷。
- `raw_model_scores.jsonl` 含重复行（last-wins 口径），门二 n 由 305→310 的跨轮计数波动源于此，对结论无影响（p_perm 恒 ≫0.05）。
- 巡检报告 `oc_apply_report.json` 每轮被覆盖；本轮已先 `cp` 快照为 `oc_apply_report_prev_round.json` 供跨轮比对。

---

## 📚 数据来源 & 成员产出索引

- Rex（SRE）产出：Go/No-Go 判定、写回纪律校验、跨轮 diff、SEV-4 定级。
- Cody（代码审查）产出：守卫不可绕验证（`OC_APPLY_ENABLED=False` + `resolve_apply_enabled()` 取与语义，O-78 修复已在工作树落地但未提交）。
- 原始产物：`logs/oc_apply_cheap/oc_apply_report.json`、`logs/oc_apply_cheap/oc_apply_report_prev_round.json`（跨轮快照）、`logs/oc_apply_cheap/gate2_mde_calibration.json`。

---

> 本报告由工程保障团队 AI 协作生成，关键决策请由人类工程负责人复核。
