# 死模块处置清单（含执行结果）

> ⚠️ **本文件已被 2026-10-25 09:20 勘误覆盖**：下方 G1/G2/G3 分组基于**未解析相对导入**的扫描器，
> 孤立模块数被高估 2.3 倍（94 → 实际 41）。**以本节"执行结果"与 `system-audit-2026-10-25.md` 文末勘误为准**，
> 下方原分组仅保留作为分析过程记录。

## 执行结果（2026-10-25 09:15）

| 项 | 结果 |
|---|---|
| 批次 A | ✅ **已归档 6 个 `pl5_*` 模块**（2,631 行）→ `_archive/dead_modules_20261025/src/core/adaptive/` |
| 验收 | `pytest --collect-only` 归档前后同为 **2380**；`import src.core.adaptive` 正常；`pre_deploy_smoke` exit 0 |
| 回滚 | `git revert --no-edit <sha>` |

### 原批次 A 为什么被砍掉一半

原计划 12 个 = 6 个 `pl5_*` + 6 个 `self_learn_loop.*`。后 6 个**全部被测试引用**：

| 模块 | 引用它的测试 |
|---|---|
| `consumer_matrix` | `tests/unit/test_consumer_matrix.py` |
| `ewc` | `tests/unit/test_ewc.py` |
| `idempotency` | `tests/unit/test_idempotency.py`（**硬门关键子集**） |
| `metric_consumer` | `tests/unit/test_metric_consumer.py`（**硬门关键子集**）+ 另一处 |
| `representation` | 1 处 |
| `request_validator` | 1 处 |

移走 ⇒ 收集数 2380 下降 ⇒ 审计 P3 失败 ⇒ **GATE_BLOCK（爆炸半径 23h）**。故改判为 G4「不动」。

### 原 G1（24 个）为什么不可执行

| 计划移动 | 实际后果 |
|---|---|
| `src/core/training/`（3 个文件） | `auto_scheduler_v8.py:2763` 导入 `src.core.training.hyperparam_tuner` 会先执行包 `__init__`，而它 re-export 了那 3 个 ⇒ **主链起不来** |
| `src/agents/`（13 个文件） | `orchestrator.py` 被 `pl5_intelligent_system.py:18` 与 `monitor/agent_monitor.py:50` 引用，而它又 import 了其中 7 个 ⇒ 只能动 2 个 |
| `src/core/rl/`、`curriculum/` | 两个包的 `__init__.py` 分别 262 / 55 行且 re-export 子模块 ⇒ 移动即断包 |

**结论：G1 的 24 个里真正可动的只有 2 个**（`experiment_agent`、`model_registry`），已降级为"后续批次"。

## 后续批次（按当前 41 个孤立重排，待批）

| 批次 | 内容 | 数量/行数 | 前置条件 |
|---|---|---:|---|
| B | `src/core/models.*`（elimination/adapters/evaluator/hybrid）+ `src/core/monitoring.*`（health_check/health_monitor/bottleneck） | 8 / 3,016 | 同目录有活模块，移前确认无 `__init__` re-export（已查：无） |
| C | `src/core/utils.*`（error_handler / unified_error_handler / log_manager / sklearn_compat） | 4 / 2,153 | **建议先不删**——像"备用实现"，恢复成本高 |
| D | 其余零散（analysis/data/features/calibration/evaluation/tools/app/agents 2 个） | 13 / ~3,900 | 逐个看调用语义 |

---

## 以下为首版分析（分组依据已被勘误，仅存档）

---

# 死模块处置清单（待圈定）

> 依据：`module-registry-2026-10-25.csv`（324 行 ast 导入图实测）
> 状态：**仅清单，未执行任何移动/删除**
> 明细表：`disposal-candidates.csv`（G1–G4 共 93 行，可直接在 Excel 里筛）

---

## 0. 先纠一个前提（避免重复劳动）

复核时发现 **`src/ai/` 已经处置过了**：`docs/audit/src_ai_parasitic_layer_20260912.md`（2026-09-12）
已确认它是"寄生框架层、0 生产引用"，并**已执行**——41 个文件全部打了 `ARCHIVE-TAG` 头注释，
README 顶部也加了归档声明。

所以 `src/ai` 的 41 个模块（14,068 行）属于 **G0 已处置**，本轮**不再动**。
真正待决策的是下面 67 个"孤立但未标记"的模块。

## 1. 分组（按风险从低到高）

| 组 | 模块数 | 行数 | 处置建议 | 判定依据 |
|---|---:|---:|---|---|
| **G0** | 41 | 14,068 | ✅ 已处置，不动 | 09-12 审计已打 `ARCHIVE-TAG` + README 声明 |
| **G1** | **24** | **8,668** | 🔴 **建议删除** | `src.agents.*`(13) + `src.core.rl.*`(4) + `curriculum.*`(4) + `training.*`(3)：零引用、无 state、无配置、无按路径调用 |
| **G2** | **13** | **4,885** | 🟠 **建议删除（连带清 state）** | `adaptive.pl5_*`(6) + `policies.*`(5) + `cache.*`(2)：`pl5_*_state.json` 已冻结 71 天，删代码须同时清状态文件 |
| **G3** | **30** | **12,467** | 🟡 **建议归档不删** | `features/exploration`(4)、`models`(4)、`modules`(3)、`monitoring/health_*`(3)、`tools`(3)… 像"备选实现"，留着当参考 |
| **G4** | **26** | 11,091 | ⬜ 不动 | 30 个"仅测试引用"（删了测试红）+ 2 个疑似动态引用（需读代码确认） |
| **G5** | 190 | 82,983 | ⬜ 不动 | 活模块 + 包入口 |

> 合计"可回收"：**G1+G2 = 37 个模块 / 13,553 行**；若含 G3 归档 = 67 个 / 26,020 行。

## 2. G1 明细（最低风险，建议优先）

| 子包 | 数量 | 行数 | 备注 |
|---|---:|---:|---|
| `src.agents.*` | 13 | 5,537 | 早期多智能体框架，被 `src/ai` 取代后遗留 |
| `src.core.rl.*` | 4 | 651 | bandit/dqn/ppo/replay_buffer，从未接入 |
| `src.core.curriculum.*` | 4 | 1,578 | 课程学习，从未接入 |
| `src.core.training.*` | 3 | 1,000 | early_stopping/lr_scheduler/optimizer，训练链实际用的是 sklearn 内置 |

## 3. G2 明细（删除需连带清状态）

| 子包 | 数量 | 冻结状态文件 | 备注 |
|---|---:|---|---|
| `src.core.adaptive.pl5_*` | 6 | `pl5_*_state.json` ×6，mtime 约 71 天 | 六个"研究性"检测器的实现，主链用的是 `signal_gate`/`horizon_drift` |
| `src.core.policies.*` | 5 | 无 | 策略库/进化/融合，未接入 |
| `src.core.cache.*` | 2 | 无 | 特征缓存，与既有结论「内存缓存不可行」一致 |

## 4. 删除前必做的 4 项检查（已完成 2 项）

| # | 检查 | 状态 | 结果 |
|---|---|---|---|
| 1 | 动态 import（字符串/importlib 引用） | ✅ 已做 | 67 个中 **0 命中**（`maybe_dynamic` 全为 N；2 个疑似的已划入 G4） |
| 2 | 按路径调用（`.bat`/`.ps1`/`docker`/`config/*.json`） | ✅ 已做 | 无命中（仅文档提及，见下） |
| 3 | **pytest 收集影响** | ✅ 基线已取 | **2380 tests collected**（2026-10-25 09:12）⇒ 归档后收集数必须仍为 2380，少一个都说明有测试 import 了被移走的模块 |
| 4 | 文档/README 引用 | ⚠️ 有 | `docs/CODE_WIKI.md`、`docs/architecture/*.md` 仍列这些模块 ⇒ 删除后**必须同步更新文档**，否则下一轮审计又会被"文档说有、代码没有"误导 |

## 5. 若批准，我会怎么做（不删文件，只移入归档）

```bash
# 1) 建归档目录，保持原路径结构（便于将来 git mv 回来）
mkdir -p _archive/dead_modules_20261025/src/{agents,core}

# 2) 逐组移动（先 G1，验证一轮再 G2）
git mv src/agents              _archive/dead_modules_20261025/src/agents
git mv src/core/rl             _archive/dead_modules_20261025/src/core/rl
git mv src/core/curriculum     _archive/dead_modules_20261025/src/core/curriculum
git mv src/core/training       _archive/dead_modules_20261025/src/core/training

# 3) 三件套验证（缺一不可）
venv/Scripts/python.exe -m pytest --collect-only -q | tail -3     # 收集数不得减少
venv/Scripts/python.exe -m pytest tests/unit -q | tail -3          # 不得新增失败
venv/Scripts/python.exe scripts/pre_deploy_smoke.py | tail -3      # exit 0

# 4) 单次提交（可整批 revert）
git commit -m "chore(cleanup): 归档 24 个零引用死模块（审计 A4/G1）"
```

**回滚**：`git revert --no-edit <sha>`，模块原样回到 `src/`，无需手工搬。

**不做的部分**：G3 只移动不删除；G4 一个不动；`src/ai` 已在 G0 处置过，本轮零动作。

## 6. 需要你圈定的三件事

1. **G1（24 个 / 8,668 行）**：是否批准直接 `git mv` 归档？
2. **G2（13 个 / 4,885 行）**：是否批准"代码 + 6 个 `pl5_*_state.json`"一起归档（状态文件先备份到 `backups/`）？
3. **G3（30 个）**：归档还是原地保留？（我倾向**原地保留**——它们和 `src/core/features`、`src/core/models` 混在一起，移动后目录语义会变模糊）

> 我的建议：**先做 G1**。理由：零状态、零配置、零按路径调用，且 24 个里 13 个是同一套废弃的 agent 框架，
> 移走之后 `src/agents` 整目录消失，认知负担下降最明显，验证成本最低。
