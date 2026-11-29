# 《超智能自学习系统 SDD Spec 核对意见》逐条复验报告

> 日期：2026-09-17 ｜ 性质：对 `docs/audit/超智自学习Spec_核对意见_20260917.md` 的逐条证据复验 + 现行状态核对
> 方法：每条论断回溯 `docs/audit/` 证据链与 `src/` 现行代码（trust-but-verify）；标注 ✅ 证实 / ⚠️ 有出入 / ❌ 不成立，并给出**现行状态**（历史/已修复/仍开放）。

## 1. 复验总表

| # | 评审论断 | 判定 | 证据 | 现行状态（09-17） |
|---|---|---|---|---|
| B.1-1 | 14 类建议仅 1 类闭环 | ✅ | `self_learning_audit_20260913.md` §2 可达矩阵：14 类产出、6 有 apply 分支、真实进生产 **1**（ensemble_weights）+ 短窗直连低频 | 部分修复：观测类 6 类已归口 observations.jsonl（P-4）；OBSERVED_NOT_CONFIRMED 归口（V-34） |
| B.1-2 | 方向卡四重门数学死锁 | ✅ | 同上 §11 闭式：`m/(n_perm+1)≥α ⟺ m≥11`（n_perm=200）；当日 m=104 → q₁≥0.52≫0.05 | **已修复**（09-16）：`N_PERM_RUN=2000`（self_learn_guidance/constants.py:33）+ 族分组 BH + `check_reachability` fail-closed（admission_gate.py:204-293）；单测 13/13 EDGE（V-32） |
| B.1-3 | 近期权重仅 0.28% | ✅ | §12.1：`time_weight_alpha=0.2` 线性斜坡，最近 20 期 ≈0.28% | 通道就绪：`_recency_ab_active` A/B 门 + `rolling_train_window` 选项（默认 OFF，行为逐位不变）；实验未注册（`ab_time_weight_experiment.json` 不存在，`recency_ab_gate.py` 写入方就绪） |
| B.1-4 | A/B running 21 天无 TTL | ✅ | §9 D 类 / §10 机制 3：`phase2_ab_experiment.json` 自 08-24 running 无 evaluate | **代码已补**（09-14 P-6：TTL_DAYS=21 + 日循环 autoeval）；**但复验发现复活洞，今日已修**（见 §2 P-6b） |
| B.1-5 | ALERT_PARAM_NOT_PERSISTED 无消费者 | ✅ | §10 机制 5（观测断链） | **仍开放**：`self_learning.py:3558` 仅写台账，无阻断/通知下游 → 纳入修订版 Spec R4 强制"消费者定义" |
| B.2 | "每天 130 张卡全拒" | ⚠️ | 主口径 **m≈104**（§11：K1+K2+K3≈104/日；L-1：110/110 BELOW_GATE）；`review_recency_gates_logic_20260916.md` C-4 已记录"104 与 130 并列存疑须统一" | 判据 m≥11 不受影响；修订版统一用 104 并注明口径 |
| B.5-D3 | "PL5 50 特征契约对齐" | ⚠️ | 生产特征契约 = **171 列**（pkl `state["feature_cols"]`，contract-lock 真源）；"50 契约特征"仅见 audit §12 L231 一处，疑为笔误/子集口径 | 修订版改为"特征契约（versioned schema）对齐"，不绑具体数字 |
| B.5-D5 | check_reachability 已落地可迁移 | ✅ | `src/core/self_learn_guidance/admission_gate.py:204`（def check_reachability）+ `structurally_unreachable` evidence 落盘（V-33 fail-closed） | 已落地，范式可迁移 |
| B.6 | "ask 7" 错别字 | ⚠️ | 草稿未落盘，无法独立复核原文；以评审所见为准 | 修订版已修复（Task 编号连续） |
| C-R3 | treatment 静默进生产风险 | ✅（方向正确） | phase2 treatment 经 `_phase2_ab_active` 门控放行；SUG-3A7DFBA7 曾改 stacking 权重 5 天未复核（audit L-3） | TTL+autoeval 已补；复活洞已修（P-6b）；promote 仍人工确认 |
| D-4项 | P0/P1 决策盲区 | ✅ 成立 | 草稿疑问清单未定 | **已按授权拍板**（见修订版 Spec §9：种子场景=PL5、回放+EWC、单租户一期、自主训练+外接默认关） |

## 2. 复验中的新发现（评审未覆盖）→ 已修复

**P-6b：TTL 防死措施被"每日复活"架空（真实现行缺陷）**

- 链路：`auto_scheduler_v8.py:4083` 每日无条件 `register()` → 旧 `register()` 对 paused/completed 状态也会走注册分支 `fw.start_experiment` + `_write_exp_status("running")` 复活实验并重写 `updated_at` → `evaluate()` 的 TTL 判据 `now - updated_at > 21` 被重置 → **TTL 到期的自动暂停只维持一晚**，防死措施形同虚设。
- 这正是评审 C-R3"防死措施必须可注入故障测试"要抓的缺陷类型：TTL 逻辑本身正确（单测 5/5 过），但**与调度方的组合行为**抵消了它——单测只能发现组合级缺陷，验收必须覆盖"跨日组合行为"。
- 修复（2026-09-17，已验证）：
  - `scripts/phase2_ab_gate.py`：`register()` 仅覆盖 `not_registered`；`running` 幂等；`paused/completed` 拒绝自动复活（返回 False + warning）；新增人工恢复入口 `resume()`（重启即重新起算 TTL）+ CLI `resume` 命令。
  - `tests/test_phase2_ab_ttl.py`：新增 4 测（paused 不复活 / completed 不复活 / not_registered 保持注册 / resume 委托）。
  - 验证：py_compile 0 错误；`ruff check` All passed；干净 env pytest **9 passed / 0 failed**（5 旧 + 4 新）；生产 `logs/phase2_ab_experiment.json` 未触碰（现行 running，锚 09-15T23:17，按新语义至 10-06 超龄自动 paused，次日不再复活 → treatment 回 control 默认融合，保守方向）。
  - 未动 `auto_scheduler_v8.py`（X-04 运行锁区段安全；调用点语义兼容——返回值 False 仅代表"无需注册"）。

## 3. 对评审报告本身的结论

- 评审的 5 个结构性缺口、4 条防死措施（R1-R4）、E/D 职责解耦建议**全部成立**，证据链回溯无一条虚构。
- 2 处数字口径需修正（104 vs 130；171 vs 50），不影响结论方向。
- 评审称"PL5 已落地 check_reachability / by_model_recent / TTL"三项中，前两项属实；TTL 一项"代码落地但存在复活洞"——评审将 PL5 现状当作已完备来引用，恰好低估了"防死措施自身的组合缺陷"风险，修订版 Spec 已把"生命周期组合行为验收"列为强制验收项（V-R3-3）。
