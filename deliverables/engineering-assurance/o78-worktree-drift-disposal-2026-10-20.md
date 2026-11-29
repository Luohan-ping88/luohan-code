# O-78 工作树漂移处置报告

> 执行：2026-10-20 10:00–10:25 · 授权：客户「进行处置」
> 前提：O-78 属红线项（「自动 commit 工作树」被禁止），本次为**客户明确指令下的人工处置**
> 分支 `fix/dtz-stage1-nonhotpath` / remote 恒空 / **未 push**

---

## 1. 处置前状态（诊断）

```
[O-78] 分支 fix/dtz-stage1-nonhotpath
       已跟踪改动 : 58（其中 .py 27，生产路径 .py 16）
       未跟踪     : 49
       未提交规模 : +18887 / -5086
       生产 .py 最新改动 : 2026-10-19 23:33:17 oc_exploration.py
       ⚠ 启动前已改动 : 16 个生产 .py（已被本轮 00:19 主链加载）
       判定 : ❌ 漂移
```

**核心风险**：主链实际加载的代码在 git 里查不到 ⇒ 无法 bisect、无法回滚、无法证明"生产跑的就是这版"。

---

## 2. 先备份（零风险，处置前必做）

```
backups/wt_snapshot_20261020_*.patch   （968 KB，全部未提交改动的完整补丁）
backups/wt_status_20261020_*.txt       （107 行，逐文件状态）
```

万一需要回滚到处置前，`git apply` 该 patch 即可复原。

---

## 3. 处置动作

### 3.1 提交前验证（不是"看着没问题就提"）

| 验证 | 结果 |
|---|---|
| 全量单元测试 | **1850 passed / 3 skipped**（478s） |
| 生产健康 | `pre_deploy_smoke.py` **exit 0** |
| 生产状态未被测试污染 | `pre_cycle_audit_exit.json` / `email_send_lock.json` / `workflow_state.json` **md5 全部 OK**；未产生 `pre_cycle_audit.lock` |
| 功能证据 | 这批代码 2026-10-20 00:19 被主链加载后 **23/23 completed、INNER-FAILED/DEGRADED 0/0** |

### 3.2 第一批：代码 + 测试（`8f90c0f`）

**59 文件 = 11 scripts + 16 src + 32 tests（30 改 + 29 新）**

| 链路 | 涉及文件 |
|---|---|
| 审计链 | `run_audit_clean.py`（`_KEEP_ENV_KEYS`/`_gate_degraded`/`delete_audit_task`/`_run_inline`）、`pre_cycle_deep_audit.py`（`rvr_loop`/`_classify_daily_check`）、`daily_check.py`（`compute_health_score` 签名 / ruff 严重度） |
| OC 链 | `oc_exploration._stable_id`、`run_oc_apply.py`、`optimization_gate.py`、`weight_set_evaluator.py`、`build_gate2_mde_calibration.py` |
| 学习/供给 | `constants.SEA_REGISTRY`、`process_governance`（`_build_rules`/`evaluate`）、`compute_quota` / `supply_contract` / `supply_controller`（LBSC M1 影子） |
| 模型层 | `base_model.py` / `model_adapters.py` / `uniform_reference.py`（新模块） |
| 观测 | `rolling_window_monitor`（`_KB_DIR`）、`decorrelate._write_cond_health` |
| 编排/API | `orchestrator.py`、`api.py`（`training_status` / `daily_cycle_timeline`） |
| 测试 | 32 个（新增 21：`test_base_model` / `test_model_adapters` / `test_uniform_reference` / `test_compute_quota` / `test_supply_*` / `test_oc_gate2_*` / `test_oc_power_calibration` / `test_o95_*` / `test_optimization_gate` / `test_weight_set_evaluator` / `test_daily_check_split` / `test_calibration_loop` / `test_conformal` / `test_oc_apply_history` / `test_schedule_consistency_locks` / `test_v8_lateral_tasks_guard`） |

⛔ commit message 里**明确标注「非本轮编写、仅固化已上生产的现状」**，避免未来误认为是一次功能开发。

### 3.3 第二批：文档归档（`49ac502`）

18 文件：14 份历史 EA 文档（ADR-06 / deploy-check 系列 / design-oc-dual-gate / failopen-hardening / lbsc-m1 / 10-13·10-14·10-16 复检）+ 根目录 2 份（LBSC SDD、代码审查 docx）+ 3 份既有文档的增量修订。

---

## 4. 处置后状态 ✅

```
[O-78] 分支 fix/dtz-stage1-nonhotpath
       已跟踪改动 : 25（其中 .py 0，生产路径 .py 0）
       未跟踪     : 5
       启动前已改动 : 0 个生产 .py
       ⚠ 已进入生产 : 否
       判定 : ✅ 无漂移（生产路径 .py 与 HEAD 一致）
exit 0
```

**从「16 个生产 .py 未提交已上生产」→「0 个」。O-78 的代码可追溯性问题闭环。**

---

## 5. 剩余 30 个未提交项：全部是**运行时状态**，不是代码

| 类别 | 文件 | 是否建议入库 |
|---|---|---|
| **会话状态**（每期变动、可由运行再生） | `prediction_history`(+8496) / `strategy_evaluation_history` / `super_learning_state` / `model_version_log` / `learning_history` / `self_evolution_log` / `learning_decision_history` / `adaptive_lr_state` / `feedback_learning_history` / `suggestion_history` / `structural_break_state` / `polarization_state` / `direction_arbiter_state` / `drift_history` / `horizon_drift_state` / `strategy_adaptor_state` / `evaluation_feedback` / `data_version` / `signal_gate_state` / `iid_breakout_state` / `regime_exploiter_state` / `feature_gate_state` / `observability_center_decisions` / `observability_center_state` / `shadow_tracks` / `weight_set_recommendation` | ❌ 不建议 —— 提交会变成"每天一个大 commit"，且历史价值低（`backups/` 已兜底） |
| **策略组合权重** | `strategy_combo_weights.json`（3 键 → 6 键，权重重分配，`updated_at` 每期变） | ❌ 运行时产物 |
| **特征契约配置** | `best_feature_config.json`（⚠ 实测**只改了 `last_updated`**，`select_top=171`/`method=rfe` **未变** ⇒ 契约稳定） | 🟡 提交价值低（仅时间戳） |
| **超参** | `best_hyperparams.json`（8/8 数值微调） | 🟡 同属会话产物 |
| **配置进度字段** | `config/scheduler_config_v8.json` 的 `last_completed_period` 2026277→2026278 | 🟡 运行时写入 |

### 为什么不擅自处理这 30 个

现在 `.gitignore` 是 `/models/*` + `!/models/*.json` —— **刻意**把 `models/*.json` 纳入版本控制（设计意图可能是想留"状态变更史"）。要改这个口径，等于改变"什么算可追溯资产"，属**设计决策**，且 `git rm --cached` 会让这些文件失去 git 里的历史版本（磁盘文件保留，`backups/` 可兜底），影响未来回滚能力。

**两个选项，请拍板**：

| 选项 | 动作 | 收益 | 代价 |
|---|---|---|---|
| **A（推荐）** | 改 `.gitignore`：排除高频会话状态，仅保留 `best_feature_config` / `best_hyperparams` / `strategy_combo_weights` 三个"影响预测"的产物 | 漂移计数归零，diff 干净 | 失去会话状态的 git 历史（有 `backups/` 兜底） |
| **B** | 保持现状（不提交、不 ignore） | 零风险 | 漂移计数恒 25+5，但不影响代码可追溯（drift 已 exit 0） |

---

## 6. 提交链（均未 push）

```
… → dadafc9（哨兵+覆盖说明）→ b086250（接法A）→ 51a3f40（5/6/7 落地）
  → 6bf401f（指纹插桩）→ 8f90c0f（遗留代码固化 59 文件）→ 49ac502（文档 18 文件）
```

---

## 7. 回滚方法（若发现任何异常）

```bash
# 回到处置前（保留处置前的所有未提交改动）
cd F:/PL5
git reset --soft 6bf401f
git apply backups/wt_snapshot_20261020_*.patch
```

`reset --soft` 只移动 HEAD，不动工作树与索引；patch 可把当时的未提交改动原样复原。

---

## 8. 下轮必查

1. `_recheck_worktree_drift.py` 是否保持 **exit 0**（若再出现生产 .py 漂移，说明又有并行会话在编辑生产代码）。
2. 今晚 23:01 主链是否正常运行（本次提交不改代码内容，理论上零影响，但仍需确认四段式与耗时）。
3. 30 个运行时状态是否继续积累 —— 若客户选 **A**，则一次性处理；选 **B** 则接受恒定 25+5。
