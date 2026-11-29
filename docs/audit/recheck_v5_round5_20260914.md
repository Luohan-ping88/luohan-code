# §10 逐项复检与修复报告（评审轮次 5 执行回执）

> **日期**: 2026-09-14 ｜ **性质**: 对《可达性深查报告》§10 四项"未闭环"判定的逐项复检 + 授权修复
> **授权**: 客户已完全授权，修复过程不再逐项拍板；全程守 hunk 级提交 / 不动 pkl / 不动运行进程。

---

## 1. 四判定复检结论（含纠偏）

| # | 报告判定 | 复检实测 | 结论 |
|---|---------|---------|------|
| J1 | 多源阈值未收并 | 属实（N_PERM 200 vs 300/500、权重 4 源）。但**生产权重唯一生效真源=`enhanced_predictor.py:814`**（`model_config.yaml stacking.model_weights` + 补键归一化）；`DEFAULT_MODEL_WEIGHTS`（软偏置基线）在 `soft_bias_enabled=false` 下不生效；`applied_strategy_weights` 受 A/B 门控未激活 | **属实但影响有限**：收并降级为"启用软偏置的前置任务"，不在本轮改（合并必改行为） |
| J2 | 参数累计未闭环（锁缺失+old 恒 100+ALERT） | **三处误判**：①`research_lock.json` 缺失=科研端无提案过四重门（i.i.d. 下诚实状态，非接线 bug；emit/consume 同经 artifact_bus，链路通）；②`ALERT_PARAM_NOT_PERSISTED(expected=10, disk=4)`=**测试污染**（`test_applied_suggestion_can_be_rolled_back` 的 FakeConfig 内存值 10 vs P-7 fresh 读生产 yaml 的 4），真实周期 [72] 行无 ALERT → 写盘成功；③"old 恒 100"=**存在某运行中进程以旧快照回写 yaml**（持久化机制经进程隔离实验证明 100% 正常：写 120→新进程读回 120） | **部分纠偏**：P-7 校验/锁合并/mc.save 均正常；真问题=①测试污染台账（本轮已根修）②写回者待今晚周期观测定位 |
| J3 | fallback 未触发 | 属实且**正确**：`direction_card_gate_stats.json` 仅 1 期记录、streak=0<3，不满足阈值；"未触发"非 bug | **判定正确，无需修** |
| J4 | 全降反抬（0.25→0.2614） | **属实，真 bug**：`enhanced_predictor` 消费端加法降权后 L1 归一化，把降权量被动转移给未调整（不 credible）模型 | **已修**（全降保护，见 §2 R3） |

**补充纠偏**：报告 §10.1 机制 5 称"TTL 无调度"——`_phase2_ab_autoeval` 已于 09-13 晚挂接日循环（auto_scheduler_v8.py:2793-2795，22:00 新进程生效），该条已过时；"ALERT 无消费者"部分过时（P-7 已有 `logger.warning`:3566）。

## 2. 本轮修复清单（全部落地 + 测试通过）

### R1【O-8 台账清源·根修】测试写路径全局隔离
- **文件**: `tests/conftest.py`（新增 autouse fixture `_isolate_selflearn_ledgers`）
- **机制**: 把 self_learning 7 个路径常量（`_HISTORY_PATH/_SUGGESTION_HISTORY_PATH/_DECISION_HISTORY_PATH/_PARAM_BASELINE_PATH/_PARAM_CHANGE_LOG_PATH/_OBSERVATION_LOG_PATH/_AB_EXPERIMENT_STATE_PATH`）+ guidance_bridge 4 个（`_GUIDANCE_LOG_DIR/_LEDGER_DIR/_LATEST_PATH/_GATE_STATS_PATH`）+ experience_replay 2 个（`_REPLAY_DIR/EXPERIENCE_REPLAY_POLICY_PATH`）重定向到 `tmp_path/selflearn_ledger_sandbox/`。常量均为函数体运行时引用（已逐个核实，无默认参数绑定），monkeypatch 即生效。
- **验证**: 跑 30 用例前后，`self_learning_param_changes.jsonl`(77→77)/`learning_history.json`(3504→3504) **零变化 CLEAN**。

### R3【J4 全降保护】经验回放纯降权不再反抬
- **文件**: `src/core/models/enhanced_predictor.py`（新增模块级纯函数 `_apply_replay_weight_decisions` ~:717；消费端第 4 步改为调用纯函数）+ `tests/unit/test_replay_weight_alldegrade_guard.py`（6 用例）
- **语义**: 生效调整中 **boost=0 且 degrade≥2 → 跳过本次应用**（维持原权重）。理由：多模型同时降权后归一化把质量整体转移给未调整模型，语义反转；且典型战绩 lo≈0.79<0.80 属噪声级常态差异，不应驱动调整。**单模型降权保留原行为**（该模型占比确实下降、意图达成，保住 P-3 的 degrade 通道可达性）。
- **验证**: py_compile OK；6 新增 + 27 回归 = 33 passed。

### R4【O-7/Q-20】fallback 兜底卡默认 OFF（铁律优先）
- **文件**: `src/core/self_learn_guidance/__init__.py`（`GuidanceConfig.fallback_cards_enabled=False` + 读取）+ `guidance_bridge.py`（`_load_cards_by_knob` 加 `fallback_enabled: bool = False` 参数；推理调用点显式传 `cfg.fallback_cards_enabled`；K5 路径不受影响）
- **理由**: 兜底卡保留 BELOW_GATE 裁决却被软偏置消费（K1 有界偏置），属"未过双门即作用生产"的潜在违约路径——默认关闭，启用须在 `scheduler_config_v8.json → direction_guidance.fallback_cards_enabled: true` 显式配置。全拒 streak 观测台账照常持久化（观测不断，只不放行）。
- **验证**: 原 2 个 fallback 测试改为显式 `fallback_enabled=True`（测功能本体）+ 新增默认 OFF 守卫用例；22 passed。

## 3. O-1（常量制度化）评估结论：降级专项

关键障碍：`compute_biased_weights(eps_card=EPS_CARD, eps_cycle=EPS_CYCLE)`（guidance_bridge.py:289-290）为**定义时默认参数绑定**——配置化必须连带改函数签名与全部调用链，且 S8/重训限幅同处 S8 护栏热路径。在"零行为变更"约束下收益/风险比不佳。**建议**：随 D-21 参数化专项统一实施（先做签名改造+配置读取+缺省=原值，再配 ruff 自定义规则禁裸字面量）。本轮不动。

## 4. O-2（权重真源）结论与启用前置条件

- 生效真源唯一：`enhanced_predictor.py:814`（yaml `stacking.model_weights` → 补 mamba/itransformer 0.20 → `_default_6` setdefault → 归一化）。
- **隐患**：`DEFAULT_MODEL_WEIGHTS`（guidance）{0.28/0.08/0.08/0.14/0.16/0.26} 与生产基线不同源——若未来启用软偏置（`soft_bias_enabled: true`），ε 偏置将叠加在**错误基线**上。
- **处置**：不改值（零行为变更）；把"软偏置基线统一为生产真源"列为 `soft_bias_enabled` 启用的**硬前置条件**（写入本报告，供专项）。

## 5. 遗留与验证计划

1. **写回者定位**：今晚 22:00 周期后核对 `config/model_config.yaml` mtime 与台账 [72] 类行——若再次 120→100，用 mtime 对照 `workflow_state.json` 步骤时间线锁定环节（R1 修复后台账不再被测试污染，观测可信）。
2. A/B 实验 TTL auto-pause：今晚 `_phase2_ab_autoeval` 首跑，预期 status running→paused；**解冻参数/特征/融合建议仍需 promote 或人工清理**（客户决策项，未动）。
3. 全量套件回归：本轮改动后待跑（自学习族 33+22+30 已绿）。
