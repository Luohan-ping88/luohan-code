# SDD 整合方案 2026-09-16 — 批次 1+2 实施交付报告

- **日期**: 2026-09-16
- **授权**: 客户批准整合方案（Q-24~Q-27 全按推荐项实施）
- **范围**: 批次 1（Task-18 四重门可达性修复）+ 批次 2（Task-19 近期权重治理）；批次 3（P-1 锁观察）为运行期观察项，无代码改动
- **结论**: 全部落地；ruff=0 / bandit HIGH=0 MEDIUM=0 / pytest 466+41 passed 0 failed；生产进程未触碰

---

## 1. 执行摘要

| Task | 内容 | 状态 | 关键产物 |
|------|------|------|----------|
| Task-18a | constants.py：`N_PERM_RUN=2000` + 闭式依据注释 | ✅ | `constants.py:23-36` |
| Task-18b | admission_gate.py：`check_reachability` + `apply_fdr_grouped`（族内 BH + fail-closed 告警） | ✅ | `admission_gate.py:204-293` |
| Task-18c | guidance_bridge.py：n_perm→2000、族键 (knob,category) 分组、`OBSERVED_NOT_CONFIRMED` 观测归口 | ✅ | `guidance_bridge.py:637-768` |
| Task-18d | 单测（可达性数学对照 12 项） | ✅ | `tests/unit/test_admission_reachability.py` |
| Task-19a | `_recency_ab_active` A/B 门（treatment=0.6）+ `rolling_train_window` 选项 | ✅ | `enhanced_predictor.py:1397-1426`（训练段）、`:1949-1970`（`_recency_ab_active`） |
| Task-19b | merit `by_model_recent`（近 100 期 Wilson）+ sync 近期口径优先消费 + `recency_source` 留痕 | ✅ | `experience_replay.py:68-73, 305-309, 318, 410-420, 445-448, 565-580` |
| Task-19c | `swb_alpha_max` 参数化 + 变化感知语义入架构文档 | ✅ | `enhanced_predictor.py:2530-2546`、`ARCHITECTURE.md` 新节 |
| Task-19d | 单测（近期治理 8 项） | ✅ | `tests/unit/test_recency_governance.py` |
| 终验 | ruff / bandit / pytest 全绿 | ✅ | 见 §3 |

## 2. 验收对照（V-32~V-36）

| 验收项 | 结果 | 证据 |
|--------|------|------|
| V-32 四重门可达性实证 | ✅ | 单测：13 族×(1 完美+7 弱) + n_perm=2000 → **13/13 EDGE**；全局 m=104+200 → 0 EDGE（机器验证闭式死锁与解除） |
| V-33 可达性校验 fail-closed | ✅ | `check_reachability`：m/(n_perm+1)≥α → evidence `structurally_unreachable=True` + `[gate]` 告警 |
| V-34 OBSERVED_NOT_CONFIRMED 归口 | ✅ | 检出未确认卡写入 `logs/self_learning_observations.jsonl`（category=direction_card_unconfirmed）+ 卡标记；未检出卡不写（防观测噪声） |
| V-35 近期加权 A/B 验证 | ✅ 通道就绪 | `_recency_ab_active`（实验 `time_weight_recency` RUNNING → treatment α=0.6；默认 OFF 行为逐位不变）；实验注册留待 30 天样本外对照启动 |
| V-36 merit 近期窗口 | ✅ | `by_model_recent`（100 期）优先消费；近期可信臂不足回退全历史并留痕 `recency_source` |

## 3. 质量门禁（2026-09-16 实测）

| 门禁 | 命令 | 结果 |
|------|------|------|
| Lint | `ruff check src/ scripts/` | **All checks passed**（0 error） |
| 安全 | `bandit -r src -c .bandit.yaml -q` | **HIGH=0 / MEDIUM=0**（LOW=70，非门禁；+2 为 try_except_pass 类兜底，非 open-append——核验修正 2026-09-16） |
| 单元 | `pytest tests/unit -q` | **0 failed 零回退**（本批次时点 466 passed；复验时点 479 passed / 1 skipped——+13 来自在途 `test_pre_cycle_rvr.py` 修改，非本批次；本批次净增 +20） |
| 既有回归 | experience_replay/param_accumulation/reachability/ab_ttl 等 | **41 passed / 0 failed** |
| 编译 | py_compile 全部改动文件 | 0 错误 |

## 4. 行为不变性声明（bit-level 安全）

- **默认路径全部逐位等价**：`n_perm` 仅在准入门内提升（不触碰主链）；`time_weight_alpha=0.2`、`rolling_train_window=0`、`swb_alpha_max=0.20` 均显式写入 model_config.yaml 且等于原默认；A/B treatment 须实验 RUNNING 才生效（未注册=control）。
- **X 铁律遵守**：段3短路/运行锁区段/log_manager print/K5/L2 恒禁/fallback 默认 OFF —— 均未触碰。
- **检测/准入分层语义**（Q-25）：监测器检出不再被静默 BELOW_GATE 吞没，如实归观测台账（描述性读数，非否决型裁定）。

## 5. 运行期观察项（批次 3，无需代码）

1. **P-1 research_lock**：真源已开（scheduler_config），观察 1~2 个日周期"科研验证→发锁→合并持久化"链路（`research_lock.json` 写盘）与参数累积一致性。
2. **四重门生产实证**：下一日循环后统计 `direction_cards` EDGE>0（结构突变真实存在时）与 `structurally_unreachable` 告警频率（应趋零）。
3. **观测台账增长**：`self_learning_observations.jsonl` 新增 direction_card_unconfirmed 类目，验证与每日检出卡数一致。

## 6. 遗留与建议

- **A/B 实验启动**：`time_weight_recency`（treatment α=0.6）实验注册命令与 30 天样本外对照流程建议单独评审后启动（沿用 `scripts/phase2_ab_gate.py` 模式）。
- **提交**：全部改动已按风格基线编码并验证，待确认后按 Task 独立 commit（`fix(self-learn): Q-24/Q-25 ...`、`feat(self-learn): Q-26/Q-27 ...`）。
