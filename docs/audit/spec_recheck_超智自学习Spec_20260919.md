# 超智能自学习 SDD Spec 全面核对报告（基于 2026-09-19 最新代码复验）

> 日期：2026-09-19 ｜ 性质：对《超智能自学习系统 SDD Spec》（草稿 v1.0 → 仓库 v1.1 版本 A）的全面核对
> 方法：基于当前 git HEAD（`91fd635`，2026-09-19 10:03）+ 工作树在途改动的 trust-but-verify 复验
> 前置文档：`docs/audit/超智自学习Spec_核对意见_20260917.md`（评审）、`docs/audit/spec_recheck_超智自学习Spec_20260917.md`（09-17 逐条复验）

---

## 0. 关键事实框

1. **用户提交的草稿 = v1.0 草稿**（文末含 10 条 Spec 疑问清单，未落盘）；仓库中已有 `超智能自学习系统_SDD_Spec_v1.1_需求评审版_20260917.md`（版本 A），草稿疑问清单已在 v1.1 §9 拍板。
2. **HEAD = 91fd635（2026-09-19 10:03）**：`chore(features): T-2 方案A 治理收尾`。
3. **工作树有在途未提交改动 9 文件 +746 行**：`scripts/phase2_ab_gate.py`、`scripts/pre_cycle_deep_audit.py`、`scripts/run_audit_clean.py`、`src/core/workflow/intelligent_time_scheduler.py`、`tests/test_phase2_ab_ttl.py`、`tests/unit/test_pre_cycle_rvr.py`（新建）、`docs/audit/self_learning_audit_20260913.md`、`PL5_系统全面重新解析_SDD_Spec_v5.md`、`config/scheduler_config_v8.json`。
4. **production A/B 实验**：`logs/phase2_ab_experiment.json` status=running、锚 2026-09-15T23:17 —— 按 TTL_DAYS=21 新语义，10-06 超龄自动 paused，次日不复活（P-6b 已防住）。

---

## 1. 草稿 10 条疑问 → 现行结论（v1.1 已拍板）

| 草稿疑问 | 现行决策（v1.1 §9 + §5） | 09-19 代码印证 |
|---|---|---|
| 业务场景 | P0-1 **收敛为种子场景 PL5 排列五** `domain_id="pl5_prediction"` | ✅ 本仓库即落地场 |
| 技术栈 | Python 3.12 + PyTorch + FastAPI + PG + Kafka + Prometheus + OTel（§5.1） | ⚠️ 实际单机 Python + 核心调度，无 FastAPI/Kafka/PG 落地 |
| 部署/多租户 | 单租户单域字段预留（P1-1）；进程边界=独立 learner worker（§5.2） | ❌ 无独立 worker，单进程 `auto_scheduler_v8` 主链 |
| 训练模式 | 自主训练：在线增量 + 基线预训练（P1-2）；外部大模型默认关（X3） | ✅ `src/core/models/incremental_learning.py` |
| 学习引擎 | **回放 + EWC 混合**（P0-2） | ⚠️ 回放已实体化；**EWC 无代码实现** |
| 数据资产 | **171 列特征契约**（09-17 修正"50 列"笔误） | ✅ `src/core/features/feature_version_manager.py` contract-lock |
| 验收量化 | P95<300ms、超时 3s、回滚≤5min、闭环归口 100%（§5.3/§8） | ⚠️ 无基准测量落地，仅文档值 |
| Out-of-Scope | v1.1 新增 6 项（X1~X6） | ✅ 防范围蔓延 |

---

## 2. 问题清单 P1~P5 与防死措施 R1~R4 复验

| 项 | 09-17 状态 | 09-19 复验 | 证据 |
|---|---|---|---|
| P1 静态闭环 | 部分修复（obs 归口） | ⚠️ 仍部分成立；无"产出-消费矩阵"自动核验器 | observations 归口 + `experience_replay.merit_ledger` |
| P2 门控不可达 | 已修复 | ✅ 仍在：`check_reachability` fail-closed + `N_PERM_RUN=2000` | `src/core/self_learn_guidance/admission_gate.py:204-293`、`constants.py:33` |
| P3 近期权重≈0 | 通道就绪未注册 | ✅ A/B 写入方已补（commit `ccbe076` recency_ab_gate.py）；rolling 窗口默认 OFF 行为不变 | commit ccbe076 |
| P4 无 TTL 回退 | P-6b 已修 | ✅ 今日在途再强化：`register()` 拆 `_register_and_start()` + 新增 `resume()` CLI | `scripts/phase2_ab_gate.py`（工作树） |
| P5 治理断链 | 仍开放 | ❌ 仍开放：`ALERT_PARAM_NOT_PERSISTED` 仅写台账无消费者 | `src/core/self_learning.py:3558` |
| R2 近期战绩 | 已落地 | ✅ `RECENT_WINDOW_PERIODS=100` + `by_model_recent` 优先消费 | `src/core/learning/experience_replay.py:73,448,568-576` |

---

## 3. 功能范围 13 项 In-Scope 落地度

### ✅ 已实质落地
- 输入治理：`src/core/data/validator.py`
- 特征契约（versioned schema）：`src/core/features/feature_version_manager.py`
- 回放缓冲：`src/core/learning/experience_replay.py`（record 全套 + merit 账本 + 策略消费闭环）
- 增量学习骨架：`src/core/models/incremental_learning.py`、`online_regret_weights.py`
- 不确定性估计：`src/core/models/bayesian_uncertainty.py`
- OOD/概念漂移：`drift_detector / horizon_drift / iid_breakout_monitor / structural_break_monitor`（全链 state 落盘）
- 版本治理：`src/core/models/model_version_manager.py` + `src/agents/model_registry.py`
- 门控可达性自检（R1）：`admission_gate.py::check_reachability` fail-closed

### ⚠️ 部分成立
- **统一表征 API**：有列契约但无 Representation 对象，numpy 直通
- **5-way 决策**：实际是 regime 3 态（IID/WEAK_SIGNAL/BREAKOUT）+ 准入门 PASS/REVIEW/FALLBACK + super_learning `observe`；**无 v1.1 §3.1 的单一 D 裁决点与统一响应结构**
- **灰度发布**：有 A/B 实验（phase2 gate），无灰度流量分配
- **trace_id 贯通**：request_id 片段存在，无全链路统一

### ❌ 未实现
- **EWC 抗灾难性遗忘**（仅 `forgetting=0.95` 指数因子）
- **幂等键**：全 src 无 request_id 去重缓存（草稿 3.3 / 验收 8.1 依赖）
- **独立 learner worker / Kafka**（对齐 X2 单机决策，属"未做"而非缺口）
- **指标消费者声明机制（R4）**

---

## 4. Task 1~11 目标文件 vs 实际代码（目录映射缺口）

Spec 目标目录 `src/app|domain|service|adapter|infra` 中 **domain/service/adapter/infra 均不存在**。实际映射：

| Spec 目标文件 | 实际实现 | 状态 |
|---|---|---|
| `src/app/request_validator.py` | `src/core/data/validator.py` | ✅ 对应 |
| `src/app/exception_handler.py` | `src/core/utils/unified_error_handler.py` | ✅ 对应 |
| `src/domain/error_code.py` | `src/core/utils/errors.py`（有 ErrorCategory/PL5BaseError，**无统一 code 表**） | ⚠️ |
| `src/service/continual_learning.py` | 零散于 `src/core/models/` | ⚠️ |
| `src/service/representation.py` | 无（仅特征列契约） | ❌ |
| `src/service/ood_detector.py` / `uncertainty.py` | `src/core/adaptive/` + `src/core/models/` | ✅ 对应 |
| `src/service/applicability_scorer.py` | `src/core/self_learn_guidance/admission_gate.py` | ✅ 对应 |
| `src/service/decision_router.py` | `src/core/adaptive/regime_router.py`（3 态，非 5-way） | ⚠️ |
| `src/service/model_registry.py` | `src/agents/model_registry.py` | ✅ 对应 |
| `src/infra/metrics/tracing/alert_rules.py` | `src/core/monitoring/` + `monitor/` | ✅ 对应 |
| `src/infra/audit_log.py` | 散落（无统一 audit schema） | ⚠️ |
| `tests/unit|integration|failure_injection/` | 仅 `tests/` 平铺 + `tests/unit/`（31 文件）；**无 integration/failure_injection 分层** | ⚠️ |

---

## 5. 验收标准核对

| 验收项 | 代码/测试证据 | 状态 |
|---|---|---|
| V-R1-1 门控可达性 | `tests/unit/test_admission_reachability.py` + gate fail-closed | ✅ |
| V-R2-2 近期战绩主导 | `test_replay_weight_alldegrade_guard.py` + `test_recency_governance.py` | ✅ |
| V-R3-1~3 TTL/不复活/跨日组合 | `tests/test_phase2_ab_ttl.py`（P-6b 4 测 + 工作树 +69 行） | ✅ |
| V-R1-2 幂等 | 代码无幂等实现 | ❌ 不可验收 |
| V-R3-4 坏模型回滚 | 有 backup/failure_recovery，无 trace 贯通影响分析链路 | ⚠️ |
| V-R4-1 指标消费者 | 无机制（P5 同源） | ❌ |
| 代码质量：ruff | CI `ruff check src scripts`（`ci-cd.yml`） | ✅ |
| 覆盖率 ≥80%/90% | `pytest.ini` 中 `--cov-fail-under=80` 为注释态；**CI 无 pytest job** | ❌ |

---

## 6. 文档产出缺口（Spec §11 vs 实际）

| Spec 引用 | 现状 |
|---|---|
| `docs/error_codes.md`（v1.1 §3.4 引用） | ❌ 缺失 |
| `docs/release-process.md` / `docs/security-governance.md` / `docs/test-plan.md` | ❌ 缺失（仅有 `docs/audit/test_plan.md`、`docs/testing/AUTOMATED_TESTING.md`） |
| `schemas/*.json`、`config/quality-rules.yaml` | ❌ 缺失 |
| 现有审计资产 | ✅ `docs/audit/` 13+ 份、`docs/architecture/`、`delivery_v6` 系列 |

---

## 7. 09-19 在途改动提示

- 工作树 9 文件 +746 行未提交（详见 §0.3），全部属于 **audit_clean 在途修复批次**。
- `tests/.pytest_cache` `lastfailed` 残留 5 条新失败：
  - `scripts/test_audit_clean_schtask.py` 4 条（调度任务创建/超时相关）
  - `tests/test_experience_replay_baseline.py::test_sg17_degrade_not_applicable` 1 条
- 另有已删除测试的 stale 条目（test_mcp_protocol/test_training/test_immune 等 .py 已不存在）。
- **结论**：在途批次未收口前不宜叠加新改动；应先提交批次 → 全量 pytest 回归 → 再启动版本 B。

---

## 8. 结论

1. **主干一致**：v1.1 的 R1~R4 防死措施（可达性自检 / 近期战绩 / TTL 不复活 / 闭环归口）与 09-19 代码高度吻合，且今日仍在强化（P-6b 二轮重构 + audit_clean 批次）。
2. **版本 A（需求评审版）实质已完成**；下一步直接做版本 B（工程落地版）。
3. 版本 B 必须优先解决的 6 个落地缺口：
   1. 目录映射（service/domain/adapter/infra → 现有 `src/core/` 对应关系）
   2. 统一请求/响应结构（LearningRequest/LearningResponse）+ **幂等实现**
   3. EWC（P0-2 拍板项）
   4. 5-way 决策单一裁决点（D/E 解耦落地）
   5. 5 份治理文档 + `docs/error_codes.md` + `schemas/` + `quality-rules.yaml`
   6. CI 增加 pytest / 覆盖率门禁（`--cov-fail-under` 启用）

---

> **文档结束**
> 关联证据链：`docs/audit/超智自学习Spec_核对意见_20260917.md`、`docs/audit/spec_recheck_超智自学习Spec_20260917.md`、`docs/audit/delivery_recency_gates_20260916.md`、`超智能自学习系统_SDD_Spec_v1.1_需求评审版_20260917.md`