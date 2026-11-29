# 学习产物接入可观测中心（Q1/Q2/Q3/Q4 全做）

> 执行：2026-10-20 17:38–18:50 · 客户答复：**Q1 全做 / Q2 全做 / Q3 给可度量指标 / Q4 允许改主链**
> 分支 `fix/dtz-stage1-nonhotpath` / remote 恒空 / **未 push**

---

## 1. Q1 采集范围：三类全收（实测）

| 类 | 范围 | 处理方式 | 实测 |
|---|---|---|---|
| **A 学习产物** | `strategy_combo_weights` / `best_hyperparams` / `best_feature_config` / `weight_set_recommendation` / `data_version` | 展开**关键字段**（键集合/求和/top3/版本锚点）+ sha + size + mtime | **5 个，有效 5** |
| **B 会话状态** | `models/*_state.json` + `*_history.json`（**动态发现**，新增自动纳入） | 只记 sha + size + mtime（不展开字段，避免 trajectory 被噪声淹没） | **26 个全部读到** |
| **M 模型层** | `enhanced_predictor_v10.pkl` / `model_version_log.json` | 体积 + mtime + sha（pkl 不解析内容） | **2 个** |

> B 类排除 `observability_center_state.json`（OC 自身产出，避免自指循环）。

---

## 2. Q2 用途：A + B 已落地，C 结构性零落地

### 2.1 A 审计追溯（可判定）
`artifacts[*].fields` 记录每个 A 类产物的关键字段现值；配合 `git diff --numstat` 与上一快照的 sha 对比，可回答「哪一期、把哪个字段、从什么改成什么」。

### 2.2 B 变化→效果配对（可记录，**不可判定**）
`convergence.effect_pairs` 把每次快照与当时的质量快照绑定：

| 字段 | 含义 |
|---|---|
| `ts` / `period` | 快照时刻与期号 |
| `brier` / `sum_p2` | 当时的校准与锐化水平 |
| `n_period` | 当时的样本期数（**决定了能不能判**） |
| `weights_n_keys` | 当时权重键数（结构性变化信号） |

⛔ 明确写入 `effect_pairs_note`：`n_period < 100 时**不得**据此判定优劣`。

### 2.3 C 驱动写回：**结构性零落地双保险**

`src/core/observability/oc_learning_writeback.py`（新增）+ 四重门：

| 门 | 当前状态 | 说明 |
|---|---|---|
| ① `LEARNING_WRITEBACK_ACTUATORS` 白名单 | **空集** | 任何请求在入口即拒 `BLOCKED_NOT_REGISTERED` |
| ② `constants.SEA_REGISTRY` 预注册 | **未注册** | 4 个候选全部未在 SEA 注册 |
| ③ `OC_LEARNING_WRITEBACK=1` | **未设** | 环境开关关闭 |
| ④ `OC_APPLY_ENABLED` | **false** | 全局 apply 关闭 |

实测：

```
landable_any: false
strategy_combo_weights  → (False, 'BLOCKED_NOT_REGISTERED(...)')
best_hyperparams        → (False, 'BLOCKED_NOT_REGISTERED(...)')
best_feature_config     → (False, 'BLOCKED_NOT_REGISTERED(...)')
weight_set_recommendation → (False, 'BLOCKED_NOT_REGISTERED(...)')
```

写回点仍**唯一**：`oc_control._write_back_actuator`（本模块不自行落盘）。
每次 `propose()` 无论是否可落地都记台账 `logs/oc_decisions/learning_writeback_ledger.jsonl`（只追加）。

> **要真正启用**：需客户把产物预注册进 `SEA_REGISTRY` + 填白名单 + 开环境变量 + 开 `OC_APPLY_ENABLED`，且每次仍走 `propose_promotion` 双门（FDR+置换）。四者缺一不可，**当前不可能改生产预测**。

---

## 3. Q3 可度量收敛指标（四项，全部有理论上界）

| # | 指标 | 定义 | 阈值 | 阈值来源（**不由实测反推**） |
|---|---|---|---|---|
| 1 | 单期权重变动幅度 | `\|\|w_t − w_{t−1}\|\|₁` | **≤ 0.25**（满量程 12.5%） | 权重是 simplex，两分布 L1 **满量程=2** |
| 2 | 权重漂移速率 | L1 位移 ÷ 间隔快照数 | **≤ 0.10 /期** | 同上，按"每期允许的位移占比"取 |
| 3 | 跨期校准稳定性 | Brier 滚动 sd（窗口 20） | **≤ 0.008** | `sd(Brier)=√((Σp²−0.1)/10)/5`，Σp²≈0.1042 ⇒ ≈0.0041，取 **2×** |
| 4 | Σp² 不得单调上升 | 连续上升期数 | **连续 5 期上升 ⇒ `SHARPEN_DRIFT`** | 无信息下锐化即负资产（见分析报告 §3） |

另外两个**结构性**信号（无需阈值）：
- `STRUCTURAL_CHANGE`：权重键集合增删（如 3 键→6 键）⇒ 必须人工确认
- 连续 3 期位移 >0.15 ⇒ `W_L1_VOLATILE`

### 判定语义（严格区分）
| verdict | 含义 | 是否可下 |
|---|---|---|
| `INSUFFICIENT_SERIES` | 快照 <3 | **不得**判稳定/漂移 |
| `STABLE` | 末次位移 ≤0.15 且无信号 | 可下（仅"过程稳定"） |
| `OBSERVING` | 有数据但无结论 | 可下 |
| `DRIFTING` | 命中任一信号 | 可下（仅"过程漂移"） |

⛔ 四项指标**只回答稳定/漂移**，绝不回答"变好/变坏"——命中率恒等 0.80，校准方向 <100 期不可判。

---

## 4. Q4 主链：新增任务 22（+92/−0）

| 项 | 内容 |
|---|---|
| 任务键 | `learning_artifact_sweep` |
| 显示名 | 任务22: 学习产物观测(OC) |
| 方法 | `task_learning_artifact_sweep`（新增，+92 行） |
| 锚位 | **`custom_tasks` 末尾**（send_report 之后，纯观测不需要前置数据） |
| 开关 | `config.learning_artifact_sweep.enabled`，**默认 true** |
| 执行方式 | `subprocess` 调 `scripts/learning_artifact_observatory.py`（隔离：脚本挂不影响主链） |
| 阻断性 | **非阻断**：exit≠0 只 WARNING + 写 workflow_state，不中断交付 |
| 硬边界 | 只读产物、只写 `logs/`；不碰 `models/*.json`、pkl、strategy_config |

AST 校验：注册任务 **25** 个、无缺失方法、新任务正确挂载。

> ⚠️ **主链步数 23 → 24**：四段式「执行 X」会 +1，`workflow_state.tasks` len 变 24，周期耗时会 +3~5s（观测脚本自身开销）。耗时基线判读时须扣除该增量。

---

## 5. OC 接入（collector + state）

| 侧 | 改动 | 实测 |
|---|---|---|
| collector | `oc_collectors.collect_learning_artifacts`（+55） | 缺失时 emit `source_missing` **且登记进 `sources_missing`**（否则等于静默漏采）；存在时把收敛判定/信号/校准判定/写回状态一并入 state |
| state | `OcStateBuilder.set_learning_artifacts`（+8） | `build()` 新增 `learning_artifacts` 字段（additive，不升 schema 版本） |
| 装配 | `build_observability_center.py` 第 8 步（+5） | 端到端 `sources_missing: 0` |

实跑结果（`models/observability_center_state.json`）：

```
learning_artifacts.present = true
  period               = 2026278
  n_valid / n_artifacts = 5 / 5
  convergence_verdict  = STABLE
  calibration_verdict  = INSUFFICIENT_PERIODS
  writeback.landable_any = False
```

---

## 6. 验证

| 项 | 结果 |
|---|---|
| `py_compile` | 5 个改动文件 + 2 个新文件全 OK |
| `ruff` 与备份基线**逐码对比** | 全部零新增（`oc_collectors` 仅剩历史项 F401；`auto_scheduler_v8` 4 errors = 基线 4） |
| 定向测试 | `test_learning_artifact_observatory.py` **10 passed** + `test_learning_writeback_zero_landing.py` **6 passed** + `test_learning_artifact_commit.py` **7 passed** + OC 原测试 **40 passed** = **63 passed** |
| 生产健康 | `pre_deploy_smoke.py` **exit 0** |
| 端到端 | 观测脚本 → OC 构建 → state 含 `learning_artifacts`，`sources_missing=0` |
| 零落地验证 | 4 个候选 `landable` 全 False，台账 `applied=False` |

---

## 7. 交付物

```
scripts/learning_artifact_observatory.py                  （新，三类采集 + 四项指标 + 效果配对）
src/core/observability/oc_learning_writeback.py           （新，写回通道·结构性零落地）
src/core/observability/oc_collectors.py                   （+55，collect_learning_artifacts）
src/core/observability/oc_state.py                        （+8，set_learning_artifacts + build 字段）
src/core/observability/__init__.py                        （+2，导出）
src/app/auto_scheduler_v8.py                              （+92，任务22 注册 + 方法 + 挂载）
scripts/build_observability_center.py                     （+5，第 8 步装配）
tests/unit/test_learning_artifact_observatory.py          （新，10 passed）
tests/unit/test_learning_writeback_zero_landing.py        （新，6 passed）
deliverables/engineering-assurance/impl-learning-artifact-oc-2026-10-20.md（本报告）
```

备份：`backups/20261020_173918_{oc_collectors,oc_state,build_observability_center}.*`
改 `.py` 默认 **今晚 23:01 生效**。

---

## 8. 下轮必查

1. 主链是否出现 **任务22 `learning_artifact_sweep`**，且四段式「执行」计数 +1、`workflow_state.tasks` len=**24**。
2. 该任务是否 **exit 0**、`logs/oc_learning_artifacts.json` 与 `_history.jsonl` 是否各新增一条（一期一条）。
3. OC state 的 `learning_artifacts.convergence_verdict` 是否脱离 `INSUFFICIENT_SERIES`（需 ≥3 期快照）。
4. `writeback.landable_any` 必须**恒 False**；若变 True 说明有人改了白名单/SEA/env，属未授权，须立即回退。
5. 若 `STRUCTURAL_CHANGE` 触发（权重键增删）⇒ 人工确认是否预期。
6. 耗时判基线时**扣除任务22 的 +3~5s** 再与 21974.5s 比。
