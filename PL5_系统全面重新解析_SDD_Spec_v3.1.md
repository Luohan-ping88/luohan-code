# PL5 排列五机器学习预测系统 — 系统全面重新解析与优化 SDD Spec v3.1（基于最新代码实时核验修订）

> **文档版本**: v3.1
> **修订时间**: 2026-09-12 09:45（对工作区最新代码 09:17 实时核验后修订）
> **状态**: 待评审
> **核验口径**: 全部结论来自 **2026-09-12 09:17 对 F:\PL5 工作区当前文件（含未提交修改）的实测**——git HEAD `ed9f7b7` + **48 个文件未提交改动（+523/-102）** + 新增未跟踪文件。**不采信历史记忆、.pytest_cache、旧 daily_check 报告、v1/v2 旧 Spec 中的过期结论**；与 v3.0 有出入处以本轮实测为准。
> **前置文档**: v3.0（`PL5_系统全面重新解析_SDD_Spec_v3.md`，2026-09-12，多处结论已被本轮实测证伪或修正，见 §1.5）、v2.0、v1.0、`docs/PRD_selflearn_guided_training_20260911.md`、`docs/ARCH_selflearn_guided_training_20260911.md`
>
> **核心修订声明**：v3.0 基于历史记忆/旧报告列出的多项问题，经本轮对工作区最新代码逐点实测后确认**多数已修复或本不存在**：静默异常 11 处→**仅剩 2 处**；print 异常 6 处→**0 处待修**（log_manager 为刻意设计）；F401「37+」→**13 处**；`direction` 字段→**已改 `trend`**；daily_check「无发现问题」→**正常分支，非占位 bug**。同时确认若干真实未决项（见 §2）。

---

## 1. 项目/功能概述

### 1.1 功能名称

PL5 系统全面重新解析与优化 v3.1（基于最新代码的实时核验修订）

### 1.2 一句话目标

基于 2026-09-12 工作区最新代码实测，把系统从「健康评分 0/100、ruff 1861 项、bandit HIGH1+MEDIUM3」的真实工程债状态，拉升到「健康评分 ≥ 85、ruff 全量 ≤ 300、安全 HIGH/MEDIUM 清零、测试 603 全绿维持」的可信交付水平，并纠正 v3.0 中已被修复项造成的错误任务分配。

### 1.3 业务背景

PL5 是排列五彩票号码预测系统：**6 模型融合**（Stacking + HMM + Copula + BSTS + Mamba + iTransformer，`base_weights=[0.25, 0.15, 0.15, 0.10, 0.15, 0.20]`）经 **16 步日循环流水线**完成「数据采集→特征工程→模型训练→融合预测→邮件推送→闭环反馈」；signal_gate（BH-FDR + 置换检验）、walk-forward 策略评估、六透镜 iid_breakout_monitor、知识图谱与自学习子系统构成自适应闭环。

git 基线 `baseline-2026-08-25` 后共 **30 个提交**（至 HEAD `ed9f7b7`），另有 **48 个文件未提交改动**（含 `log_manager.py` 警示牌、`regime_exploiter.py` C1 修复、`enhanced_predictor.py` 语义限定注释、`pl5_process_identity.py` 留痕等）——**这些未提交改动即用户所称"已完成修复和优化"的一部分**，核验时已计入最新状态。

### 1.4 v2.0 遗留项核验结论（2026-09-12 实测）

| v2 编号 | 内容 | 实测结论 |
|---------|------|----------|
| C-01~C-05 | pickle RCE 消除（RestrictedUnpickler 等） | ✅ 已落地（迁移垫片仍保留 `"bayesian"` 于注释） |
| C-10 | 安全扫描目录限制 | ✅ 已落地 |
| C-11 | **VulnerabilityScanner 重复定义删除** | ❌ **仍未修复**：`src/ai/security.py` L1647 与 L1944 两处 `class VulnerabilityScanner` 并存，docstring 完全相同 |
| C-12~C-16 | SecretsManager 盐/PBKDF2/bsts 键/hit 判断 | ✅ 已落地 |
| C-17~C-20 | STRATEGYY/basicConfig/print/direction | ✅ 已落地：STRATEGYY 0 匹配；basicConfig 注释化；**`info.get("direction")` 已全部改为 `trend` 字段**（self_learning.py L880-917 Mann-Kendall 输出、L1008 消费），v3.0 Q-08 疑问**已消解** |
| C-21~C-25 | 分母/目录副作用/HTTPS/HTML XSS/eval | ✅ 已落地（test 用 AST 求值器） |
| M-01~M-88 | Major 修复 | ⚠️ 大部随 09-07~09-12 提交与工作区改动落地；遗留集中在 M-48 错误类统一、M-51 文件拆分等**待决策项** |
| 测试套件 | 601+ 用例 | ✅ 09-12 实测 **603 passed / 2 skipped / 0 failed**（见 §7） |

### 1.5 v3.0 → v3.1 核验差异总表（本轮实测修正 v3.0 的结论）

| v3.0 声称 | v3.1 实测结论 | 性质 |
|-----------|---------------|------|
| P-05 静默异常 11 处待修 | **仅剩 2 处**（shadow_track_registry.py:147、guidance_bridge.py:573，均为 `# pragma: no cover` 的低风险 `except: pass`）；其余 9 处均已带留痕修复 | ✅ 已修复 |
| P-05 文件路径 | 多处路径错误：`src/core/scheduler/auto_scheduler_v8.py`→实际 `src/app/auto_scheduler_v8.py`；`signal_gate`→`src/core/adaptive/`；`super_learning`→`src/core/adaptive/`；`knowledge_graph_tech_collection`→`src/core/` 根；`experiment_runner`→`src/research/`；`experience_replay`→`src/core/learning/` 且 L695 为**测试桩**区域 | 修正 |
| P-06 print 异常 6 处 | **0 处待修**：log_manager 的 5 处为**刻意设计**（2026-09-09 技术债评审警示牌：防日志无限递归事故，明确"禁止改为 logger"）；pl5_process_identity L204 已留痕 | ✅ 非缺陷 |
| P-07 assert 1 处 | `experience_replay.py:695` 为**测试数据构造**（`record_prediction_outcome(...)` 调用），非运行时 assert 校验 | ✅ 非缺陷 |
| P-09 F401「37+」 | **13 处**（pickle 未用 4 处：model_registry:8、enhanced_elimination_predictor:259、model_version_manager:13、orchestrator:3；shadow_track 系列 4 处；self_learn_guidance 3 处；direction_card_rdd_join:33） | 修正计数 |
| P-10 F841「3+」 | **3 处**：api.py L1943/2128/2292（`except Exception as e` 中 `e` 未使用） | 确认 |
| Q-08 direction 字段 | **已改为 `trend`**，疑问消解 | ✅ 已修复 |
| T-04 daily_check「占位 bug」 | **误判**：`daily_check.py:924 "无发现问题。"` 是 `findings` 为空时的**正常输出分支**，非占位符；真正待办是把 09-11 报告的 4 失败与评分计算口径复核（09-12 已全绿） | 修正 |
| 新功能线"lint 0" | **现状非 0**：self_learn_guidance **47 errors**（13 可修）、shadow_track 系列 **28 errors**（22 可修） | 修正 |
| V-15 时间戳带时区 | 未列入 v3.0 In-Scope 的 `datetime.now()` 无时区（alerting.py:39 等）本轮确认存在（DTZ005 456 项） | 确认 |
| pytest 4 失败 | 09-11 报告误报；09-12 实测**全绿**（603/2/0） | ✅ 已修复 |

---

## 2. 功能范围 In-Scope / Out-of-Scope

### 2.1 In-Scope — 本次需要实现的功能清单

#### Phase 1: 安全与真实 P0 清零

**1A. Bandit HIGH/MEDIUM 清零（4 项，与 v3.0 一致，确认仍存在）**

| 编号 | 修复项 | 实测位置 | 验证基准 |
|------|--------|----------|----------|
| P-01 | `alerting.py:36` `hashlib.md5` 弱哈希（B324 HIGH）：加 `usedforsecurity=False` 显式声明（一致性 ID 用途，非安全用途） | src/core/monitoring/alerting.py:36 | bandit HIGH=0 |
| P-02 | `hf.py:29,30` `from_pretrained` 未锁 revision（B615 MEDIUM ×2）：加 `revision` 参数 + 本地缓存校验 | src/ai/models/hf.py:29,30 | bandit MEDIUM B615=0 |
| P-03 | `knowledge_graph.py:166` 字符串拼接 SQL（B608 MEDIUM）：**代码已参数化并已加 `# nosec B608`，但 bandit 仍报**——需将 nosec 移至**被报错行**或配置 `.bandit.yaml` skip B608 并记录理由 | src/core/knowledge_graph.py:166 | bandit MEDIUM B608=0 |
| P-04 | Bandit LOW **69 项**降噪（`.bandit.yaml` 已 skip B101/B301/B403/B404）：`B311`(49, 随机) / `B603`+`B607`(13) / `B105`(5) / `B110`(2)——逐项确认语境，误报加 noqa 附理由，真实项修复 | 全库 | bandit LOW ≤ 30（含理由注释） |

**1B. 静默异常真残留清零（2 处，v3.0 的 11 处中 9 处已修复）**

| 编号 | 修复项 | 实测位置 | 说明 |
|------|--------|----------|------|
| P-05a | `shadow_track_registry.py:147` `except Exception: pass`（token 备注追加失败静默）加 logger.warning | src/core/analysis/shadow_track_registry.py:147 | S110 残留 |
| P-05b | `guidance_bridge.py:573` `except Exception: pass`（预算采样打点）——可接受但建议补注释说明"观测性打点，失败忽略"或加留痕 | src/core/self_learn_guidance/guidance_bridge.py:573 | S110 残留 |

**1C. 死代码/未用符号清零（16 处 = F401 13 + F841 3）**

| 编号 | 修复项 | 实测位置 | 说明 |
|------|--------|----------|------|
| P-09 | F401 未用导入 13 处：pickle ×4（model_registry:8 / enhanced_elimination_predictor:259 / model_version_manager:13 / orchestrator:3）、shadow_track 系列 4（shadow_track:22 / shadow_track_adapters:24 / shadow_track_adjudicator:20,24,28—每文件多处）、self_learn_guidance 3（card_ledger:17 / direction_card:21,22）、direction_card_rdd_join:33 | 见左 | 全部 `ruff --fix` 可自动修复 |
| P-10 | F841 未用变量 3 处：`api.py` L1943/2128/2292 `except Exception as e:` 中 `e` 未使用 → 改 `except Exception:` | src/ai/api.py | `ruff --fix` 可修 |

#### Phase 2: BLE001 宽泛异常治理（834 处，最大技术债——与 v3.0 一致的真正大头）

| 编号 | 修复项 | 说明 |
|------|--------|------|
| B-01 | 834 处三档分类台账（精化/留痕/保留+noqa 理由），输出 `docs/audit/ble001_classification_20260912.md` | 热路径优先：auto_scheduler_v8(133) / self_learning(40) / enhanced_predictor(37) / continuous_review(21) / advanced_sequence(20) / analyze_and_send(20) / engineer(18) / api(17) / backup_manager(16) |
| B-02 | 可精化档（估 ≥60%）：替换为具体异常或 `except (TypeError, ValueError, KeyError)` | 逐文件独立 commit |
| B-03 | 需留痕档：`except Exception as e: logger.warning/exception(...)` | 禁止裸 pass |
| B-04 | 合理保留档：`# noqa: BLE001` + 理由注释（禁止空 noqa） | 与 v3.0 一致 |
| B-05 | 优先治理后验收余量 ≤ 90（降幅 ≥ 89%） | 可量化 |

#### Phase 3: 时区与时序正确性统一（DTZ 族 464 项 = DTZ005 456 + DTZ006 6 + DTZ003 2 + DTZ007 2）

| 编号 | 修复项 | 说明 |
|------|--------|------|
| TZ-01 | 全库 `datetime.now()/utcnow()/strptime/fromtimestamp` 无时区调用统一为 `datetime.now(ZoneInfo("Asia/Shanghai"))` | DTZ005 456 + DTZ003 2 + DTZ006 6 + DTZ007 2 |
| TZ-02 | 新增 `src/core/utils/time_utils.py`：`now_utc8()` / `parse_iso_aware()` / `to_utc8()` 幂等工具 | 单一时区入口 |
| TZ-03 | 落盘时间戳（suggestion_history / direction_cards / merit_ledger / jsonl）补时区后缀 | 跨周期可比 |
| TZ-04 | `performance_monitor.py` 基线更新与 `analyze_and_send.py` 期号跨年推算复核 | 22:00 结算边界 |

#### Phase 4: 新功能线质量收口（v3.0 声称"0"不实，实测 47+28）

| 编号 | 修复项 | 实测说明 |
|------|--------|----------|
| N-01 | `src/core/self_learn_guidance/` **47 errors 清零**（13 可自动修，34 手动） | 含 F401 3、S110 1、BLE001 12（guidance_bridge 为主）等 |
| N-02 | shadow_track 系列 **28 errors 清零**（22 可自动修） | 含 F401 4 等；shadow_track_registry S110 1 归 P-05a |
| N-03 | L1 软偏置可观测性维持：direction_cards 台账、rollback_token、单周期失效自动机 | 配置 `soft_bias_enabled=true` ✅；K5 `k5_training_enabled=false` ✅（默认 OFF） |
| N-04 | 设计守卫纳入回归：**实测 28/28 PASS** ✅ | `scripts/validate_shadow_track_design.py` |
| N-05 | `feature_strategy_manifest.json` 消费方补齐或显式标记悬挂 | 见疑问 Q-10 |

#### Phase 5: 测试与工程验证

| 编号 | 修复项 | 说明 |
|------|--------|------|
| T-01 | 新增 `tests/unit/test_time_utils.py`（时区工具幂等/边界） | v3.0 一致 |
| T-02 | BLE001 治理回归抽查：热路径 5 模块异常路径单测 | 防 noqa 回潮 |
| T-03 | `tests/test_p0_zero_change.py` 扩展（已在回收 P0 断言） | v3.0 一致 |
| T-04 | `scripts/daily_check.py` 修正：**撤销 v3.0 对"无发现问题"的占位误判**；仅复核 (a) 评分计算是否计入 ruff 0.16.0 口径 (b) 历史 4 失败溯源留档 | 924 行是正常分支，不动 |
| T-05 | 健康评分 ≥ 85/100（9 项检查 ≥ 8 项 pass） | 白盒验收 |

### 2.2 Out-of-Scope — 明确列出本次不实现的内容

| 编号 | 排除项 | 排除理由 |
|------|--------|----------|
| X-01 | 新增预测模型、调整 6 模型融合权重或融合策略 | 核心业务不变，权重调整需独立科研流程 |
| X-02 | 解除 `enhanced_predictor.py:2319` 段 3 短路 | ARCH §0 铁律：永久禁止 |
| X-03 | 更换数据源 / 改采集逻辑 | 数据链路正常 |
| X-04 | 前端仪表盘重构 / API 功能扩展 | 非核心路径 |
| X-05 | 数据库迁移 SQLite→PostgreSQL | SQLite 满足需求 |
| X-06 | 知识图谱 Schema 变更 | 属性图稳定 |
| X-07 | 16 步日循环重排 / 步骤依赖图修改 | ARCH 铁律：只做旁路挂点 |
| X-08 | `auto_scheduler_v8.py`（`src/app/`，6731 行）**文件级拆分** | 待 Q-03 决策；本期仅常量提取/去重 |
| X-09 | 错误类三套体系强制合并 | 待 Q-04 决策 |
| X-10 | RL 功能扩展 / 随机种子全局策略化 | 独立改进项，本期不做 |
| X-11 | 新增 Feature Flag 系统 / Docker / CI-CD | 现基础设施够用 |
| X-12 | 性能基准测试自动化 / 大规模重构 | 后置迭代 |
| X-13 | `log_manager.py` print 改 logger（P-06 v3.0 提议） | **2026-09-09 警示牌明确禁止**：会触发日志轮转无限递归 |
| X-14 | `experience_replay.py:695` 等测试桩区域改造 | 非运行时代码，属测试数据构造 |

---

## 3. 需求与行为规约

### 3.1 主流程

```
Phase 1: 安全/P0 清零（P-01~P-04 安全组 ‖ P-05a/b 异常组 ‖ P-09/P-10 死代码组，三组并行）
   +-- Gate 1: bandit HIGH/MEDIUM=0 + S110<=2 + F401/F841=0 + pytest 全绿
Phase 2: BLE001 治理（B-01 台账 -> B-02~B-05 按模块并行）
   +-- Gate 2: BLE001 <= 90 + noqa 附理由 100% + pytest 全绿
Phase 3: 时区统一（TZ-02 工具先行 -> TZ-01 全库替换 -> TZ-03/04 收尾）
   +-- Gate 3: DTZ* = 0 + 时间戳抽样 100% 带时区 + pytest 全绿
Phase 4: 新功能线收口（N-01/N-02 lint 清零 + N-03/N-04 观测维持）
   +-- Gate 4: self_learn_guidance=0 + shadow_track=0 + 守卫 28/28 + K5 OFF
Phase 5: 测试与评分（T-01~T-05）
   +-- Gate 5: daily_check 评分 >= 85 + 全量核对
```

### 3.2 分支场景 / 异常边界场景

| 场景 | 触发条件 | 预期行为 |
|------|----------|----------|
| 自动/人工修复冲突 | `ruff --fix` 批量改到有人肉修改的文件 | 修复前 `git stash` 或独立分支，每文件独立 commit |
| BLE001 分类争议 | catch 既像可精化又像合理保留 | 台账标「待评审」+ `# noqa: BLE001 # REVIEW`，不强行改 |
| 时区替换破坏比较 | aware/naive datetime 比较抛 TypeError | `to_utc8()` 归一，单测覆盖混用 |
| L1 软偏置周期全拒 | 全部卡 `gate_verdict != EDGE_DETECTED` | 台账留 rejected 行，主链零变化不告警 |
| 模型预测异常 | `predict()` 抛异常且无缓存 | `contract_failure` 标注 + 告警，不返回空预测（**已在 L758 落地**，维持即可） |
| ruff 版本漂移 | PATH 0.15.7（82） vs venv 0.16.0（1861） | 验收锁定 venv 0.16.0；ruff.toml 补 `select` 明确规则集（待确认 Q-01） |
| 重复巡检 | 同一文件两个 Task 并行处理 | 文件互斥声明（§6 任务表） |
| bandit nosec 不生效 | nosec 已加但行号不符仍报 B608 | nosec 移到被报错行或配置 skip + 理由（P-03） |

### 3.3 输入定义

| 输入项 | 类型 | 必填 | 说明 | 示例 |
|--------|------|------|------|------|
| 审查基线 | git | 是 | 工作区当前内容（HEAD ed9f7b7 + 48 未提交改动） | `git status` 快照 |
| 项目根路径 | str | 是 | `F:\PL5` | `F:\PL5` |
| ruff 口径 | file+binary | 是 | venv/Scripts/ruff 0.16.0；ruff.toml 补 select（待确认） | `--statistics` |
| daily_check 报告 | file | 是 | 最近一次（09-12 复核） | `reports/daily/daily_check_2026-09-11.md`（作为历史佐证，非结论依据） |
| bandit 基线 | file | 是 | .bandit.yaml（若 P-03 走 skip 需补理由） | venv bandit 1.9.4 |
| BLE001 台账 | file | 产出 | Phase 2 前置 | `docs/audit/ble001_classification_20260912.md` |
| 设计守卫 | script | 是 | 28/28 基线 | `scripts/validate_shadow_track_design.py` |

### 3.4 输出定义

| 输出项 | 类型 | 说明 | 示例 |
|--------|------|------|------|
| 本 Spec v3.1 | .md | 修订版 8 部分 + 疑问清单 | `PL5_系统全面重新解析_SDD_Spec_v3.1.md` |
| 修复后代码 | .py | 就地增量修改（不新建业务模块，除 time_utils） | 各类目标文件 |
| BLE001 台账 | .md | 834 项三档分类 | `docs/audit/ble001_classification_20260912.md` |
| Gate 验证报告 | .md | 每 Gate 通过与否 | `docs/audit/gate_verification_v3_<n>.md` |
| daily_check 评分 | .md | ≥ 85 证明 | `reports/daily/daily_check_<date>.md` |

---

## 4. 架构 & 技术约束

### 4.1 技术栈

| 层 | 技术 | 版本 | 状态 |
|----|------|------|------|
| 语言 | Python | 3.12.9（venv 实测） | 已确认 |
| Lint | ruff | **0.16.0 venv（验收口径）**；PATH 0.15.7 计数差异 1861 vs 82 由**默认规则集差异**造成（ruff.toml 无 `select`） | **待确认**（Q-01） |
| lint 配置 | ruff.toml | line-length=100 / py312 / exclude / per-file-ignores 仅 rl/__init__.py F401；**无 [tool.ruff] select** | 待确认 Q-01 |
| 安全扫描 | bandit 1.9.4（venv） | **`.bandit.yaml` 存在（skip B101/B301/B403/B404 + exclude tests/venv 等）**，实测必须带 `-c .bandit.yaml`；不带配置 LOW 98 vs 带配置 **LOW 69** | 已确认 |
| 测试 | pytest 9.1.1（venv） | 无 pytest-timeout 插件（--timeout 不可用，已实测报错） | 已确认 |
| ML 框架 | scikit-learn/PyTorch/Keras | requirements-lock.txt | 已确认 |
| Web | FastAPI/Uvicorn | requirements.txt | 已确认 |
| 数据库 | SQLite3（知识图谱） | Python 内置 | 已确认 |
| 日志 | logging（log_manager.py **除外**，警示牌保留 print） | 统一规范 | 已确认 |

### 4.2 数据库 / 存储

| 存储 | 用途 | 访问方式 | 约束 |
|------|------|----------|------|
| SQLite | 知识图谱 nodes/edges/properties | sqlite3 | B608 参数化已做+noose 位置待修（P-03）；`check_same_thread=False` 已有 |
| JSONL | merit_ledger / direction_cards / 经验回放 | 惰性迭代 | 时间戳带时区；分页防 OOM |
| .pkl | 模型序列化 | RestrictedUnpickler/SafeUnpickler | 禁止裸 pickle（已达标防回潮） |
| .json | 配置/状态/台账 | atomic_write_json | 统一原子写 + 时间戳规范 |
| .txt | pl5_history.txt 原始数据 | 文件 I/O | 不变 |

### 4.3 外部依赖

| 依赖 | 用途 | 约束 |
|------|------|------|
| 17500.cn | 数据源 | HTTPS/内容校验已落地（保持） |
| smtp.qq.com | 邮件推送 | 凭证仅 .env |
| HuggingFace | 模型下载 | **B615 revision 锁定 + 缓存校验（P-02）** |
| Google DNS | 本机 IP | 已移除 |

### 4.4 编码约束

| 约束 | 规则 | 理由 |
|------|------|------|
| 目录 | 现有 src/ 内增量；新增仅 `src/core/utils/time_utils.py` | 增量原则 |
| 命名 | snake_case 函数/PascalCase 类/UPPER_SNAKE 常量 | PEP 8 |
| 禁止项 | 裸 pickle.load/dump、eval/exec、`except Exception: pass`（无留痕）、print 代替 logger（**log_manager.py 除外**，警示牌约束优先）、模块级 basicConfig、裸 datetime.now() | 安全/可观测/可复现 |
| noqa 规范 | 必须附理由；禁止空 noqa / 全局禁用 | 防屏蔽滥用 |
| bandit nosec | **必须置于被报错行本身**（P-03 教训） | 有效性 |
| 性能 | 单函数 ≤ 200 行、圈复杂度 ≤ 15 | 可维护性 |
| 安全 | 敏感文件 0o600；API 错误不泄露 str(e)；凭据仅 .env | 防护 |
| 文件互斥 | 同一文件同一时刻仅一个 Task 修改（§6 声明） | 并行安全 |
| commit 规范 | 每修复独立 commit，message 标 Spec 编号（`fix(P-01): ...`） | 可追溯 |
| **工作区基线** | 本次修订以「工作区当前状态」为基线，修复前先 `git add -A && git commit -m "chore: 基线快照 2026-09-12"`（**待用户确认 Q-16**） | 防 48 文件未提交改动丢失或混入 |

---

## 5. 已做出的关键技术决策

| 编号 | 决策项 | 决策 | 理由 | 状态 |
|------|--------|------|------|------|
| D-01 | lint 验收口径 | 锁定 venv/Scripts/ruff 0.16.0；**ruff.toml 补充 `[lint] select` 规则子集**（如 `E,F,DTZ,BLE001,UP,RUF,B,PERF`），消除版本漂移 | 1861 vs 82 不可验收 | 待确认（Q-01） |
| D-02 | BLE001 治理策略 | 三档分类台账（精化/留痕/保留+noqa 理由） | 834 处粗暴替换有回归风险 | 已确认 |
| D-03 | 时区口径 | 全系统 `Asia/Shanghai`，naive 视为东八区，落盘带 `+08:00` | 22:00 结算与跨年推算依赖 | 已确认 |
| D-04 | C-11 VulnerabilityScanner | 删除 L1647 第一个定义，保留 L1944 完整版 | 两处 docstring 相同，功能以完整版为准 | 已确认 |
| D-05 | alerting MD5 | `hashlib.md5(usedforsecurity=False)` 显式声明（一致性指纹用途） | 保留性能消除 B324 | 已确认 |
| D-06 | 新功能线态度 | 不关闭 shadow-track / self-learn-guidance，只补质量缺口（47+28 lint + 2 静默） | 功能已按 PRD/ARCH 验收 | 已确认 |
| D-07 | 测试基线 | 09-12 实测 603/2/0 定为回归基线；历史 4 失败单独核销 | 防回归 + 澄清误报 | 已确认 |
| D-08 | K5 训练通道 | 保持默认 OFF（`k5_training_enabled=false` 实测确认） | ARCH 成本守卫 | 已确认 |
| D-09 | auto_scheduler_v8 拆分 | 本期拆内部重构（常量提取/去重），不做文件级拆分 | 待 Q-03 | 待确认 |
| D-10 | 错误类统一 | 本期仅清致命问题，不强合并 | 影响全库导入路径 | 待确认 |
| D-11 | 随机种子策略 | 本期不引入，保持现状 | 与预测不变性验收冲突需先澄清 | 待确认 |
| **D-12** | **log_manager print（新增）** | **不修改，保留 print + 警示牌注释**：v3.0 的 P-06 撤销，改列为 X-13 | 2026-09-09 技术债评审：改 logger 会在日志轮转中无限递归（已发生 2026-09-04 事故） | 已确认 |
| **D-13** | **daily_check 占位误判撤销（新增）** | "无发现问题。"为 findings 空时的正常分支，不做占位符清除；仅复核评分口径 | v3.0 T-04 误判修正 | 已确认 |
| **D-14** | **direction 字段（新增）** | 维持 `trend`（已改），不再回退 `direction` | v3.0 Q-08 疑问消解 | 已确认 |

---

## 6. 任务拆解

| Task | 职责 | 目标文件 | 前置 | 文件互斥 |
|------|------|----------|------|----------|
| **Task-01** | 安全清零 P-01~P-04 | alerting.py / hf.py / knowledge_graph.py（nosec 移位或 .bandit.yaml）/ 全库 LOW noqa | 无 | 不与任何任务共用文件 |
| **Task-02** | 静默异常残留 P-05a/b | shadow_track_registry.py / guidance_bridge.py | 无 | 与 Task-04（N-02/N-01）重叠 → 合并由 Task-04 执行，本 Task 只做非新功能线部分 |
| **Task-03** | 死代码 P-09/P-10 | F401 13 处（model_registry / enhanced_elimination_predictor / model_version_manager / orchestrator / shadow_track 系列 / self_learn_guidance 系列 / direction_card_rdd_join）+ F841 3 处（api.py） | 无 | shadow_track/self_learn_guidance 文件与 Task-04 重叠 → 移交 Task-04，其余本 Task |
| **Task-04** | 新功能线收口 N-01~N-05 | self_learn_guidance/ 47 errors；shadow_track 系列 28 errors；静态配置复核 | 无 | **独占新功能线文件**，吸收 P-05a/P-09 中重叠部分 |
| **Task-05** | BLE001 台账 B-01 | 全库扫描 → docs/audit/ble001_classification_20260912.md | Task-01/03/04 任一完成 | 只读 |
| **Task-06** | BLE001 治理 B-02~B-05 | 全库按台账模块分组（auto_scheduler_v8 等 25+ 文件） | Task-05 | 按模块 6~8 子任务，文件不重叠 |
| **Task-07** | 时区 TZ-01~TZ-04 | 新建 src/core/utils/time_utils.py；全库 DTZ 调用点 | 无 | 独立全库，与 Task-06 无重叠（except 公共热路径文件需协调） |
| **Task-08** | C-11 去重 D-04 + auto_scheduler 内部重构 | security.py：删 L1647 定义、保 L1944；src/app/auto_scheduler_v8.py 常量提取 | 无 | security.py 唯一持有；auto_scheduler_v8 与 Task-06 的 BLE001 子任务互斥（串行：先重构后 lint） |
| **Task-09** | 测试 T-01~T-04 | tests/unit/test_time_utils.py；p0_zero_change 扩展；daily_check.py 口径复核 | Task-02/05/07 | daily_check.py 唯一持有 |
| **Task-10** | 全量验证 T-05 + Gate 报告 | reports/daily/*、docs/audit/gate_verification_v3_*.md | 全部 | 收尾 |

**依赖关系图**

```
Task-01 安全 ------╮
Task-02 残留 ------┤
Task-03 死代码 ----┼─> Gate 1 ──> Task-05 台账 ──> Task-06 BLE001 ──> Gate 2
Task-04 新功能线 --┤                            (仅 Task-02/03 已完成的
Task-07 时区 ------┼─────────────────────────────────────────────┘  重叠部分交 Task-04)
Task-08 遗留 ------╯                └─> Task-09 测试 ──> Task-10 评分 ──> Gate 5
```

---

## 7. 验收标准（可量化，通过/不通过）

### Phase 1（Gate 1）

| 编号 | 验收条件 | 验证方法 | 通过标准 |
|------|----------|----------|----------|
| V-01 | Bandit HIGH 清零 | `venv/Scripts/bandit -r src/ -c .bandit.yaml -q -f json` | HIGH = 0 |
| V-02 | Bandit MEDIUM 清零或有理由 noqa/skip | `venv/Scripts/bandit -r src/ -c .bandit.yaml -q -f json` + noqa 抽查 | MEDIUM = 0（含理由） |
| V-03 | S110 静默异常 ≤ 2 且均带解释注释 | `venv/Scripts/ruff check src/ --select S110` | ≤ 2 且无裸 pass |
| V-04 | 无 `except Exception: pass` 无留痕（新功能线） | ruff S110 + 人工抽查 | 0 裸 pass |
| V-05 | F401 清零 | `venv/Scripts/ruff check src/ --select F401` | 0（rl/__init__.py 白名单除外） |
| V-06 | F841 清零 | `venv/Scripts/ruff check src/ --select F841` | 0 |
| V-07 | pytest 全绿 | `venv/Scripts/python -m pytest tests/ -q`（分批跑，见 Q-05） | 0 failed / 0 errors |

### Phase 2（Gate 2）

| 编号 | 验收条件 | 验证方法 | 通过标准 |
|------|----------|----------|----------|
| V-08 | BLE001 台账完整 | 台账覆盖 834 项 | 100% |
| V-09 | BLE001 余量 ≤ 90 | `ruff check src/ --select BLE001` | ≤ 90（降幅 ≥ 89%） |
| V-10 | noqa 附理由 100% | 抽查 20 处 | 0 空 noqa |
| V-11 | 热路径 5 模块优先 | 台账 P0 档 | 100% 处理 |

### Phase 3（Gate 3）

| 编号 | 验收条件 | 验证方法 | 通过标准 |
|------|----------|----------|----------|
| V-12 | DTZ 族清零 | `ruff check src/ --select DTZ` | 0 |
| V-13 | time_utils 单测通过 | `pytest tests/unit/test_time_utils.py` | 100% |
| V-14 | 落盘时间戳带时区 | 抽样 10 个 json/jsonl | 100% 含 +08:00 |
| V-15 | 无裸 datetime.now()/utcnow() | grep | 0（time_utils 除外） |

### Phase 4（Gate 4）

| 编号 | 验收条件 | 验证方法 | 通过标准 |
|------|----------|----------|----------|
| V-16 | self_learn_guidance lint 清零 | `ruff check src/core/self_learn_guidance/` | 0（47→0） |
| V-17 | shadow_track 系列 lint 清零 | `ruff check src/core/analysis/shadow_track*.py` | 0（28→0） |
| V-18 | 设计守卫全绿 | `python scripts/validate_shadow_track_design.py` | 28/28（基线实测 PASS） |
| V-19 | K5 保持 OFF | `config/scheduler_config_v8.json` | `k5_training_enabled=false` |
| V-20 | L1 软偏置台账可观测 | `logs/direction_cards/` 最新文件 | 含合规模板/rejected 行 |

### Phase 5 / 全量（Gate 5 + 通用）

| 编号 | 验收条件 | 验证方法 | 通过标准 |
|------|----------|----------|----------|
| V-21 | daily_check 评分 ≥ 85 | `python scripts/daily_check.py` | ≥ 85/100 |
| V-22 | 全量 ruff ≤ 300 | `venv/Scripts/ruff check src/` | ≤ 300（降幅 ≥ 84%） |
| V-23 | 无新增 Critical/Major | bandit + BUG 重扫 | 0 新增 |
| V-24 | 预测结果不变性 | `pl5_daily.py --dry-run` 修复前后对比 | top_k 集合差异 0（仅时区/日志类改动） |
| V-25 | 日循环完整执行 | `pl5_daily.py --dry-run` | 16 步全完成 |
| V-26 | commit 可审查 | `git log` | 每 Task 独立 commit 带 Spec 编号 |
| V-27 | 无调试残留 | grep breakpoint/pdb | 0 |
| V-28 | 历史 4 失败核销留档 | pytest 全绿 + 复盘记录 | 已归类（09-12 全绿） |
| V-29 | 基线快照完成 | git log 含 baseline 2026-09-12 commit | 48 文件改动已入库（Q-16 确认后） |
| V-30 | 新功能线无回潮 | 重扫 N-01/N-02 目录 | 0/0 |

---

## 8. 文档产出要求

### 8.1 接口文档

| 文档 | 范围 | 格式 | 时机 |
|------|------|------|------|
| time_utils 说明 | now_utc8/parse_iso_aware/to_utc8 | docstring + README 段 | Phase 3 |
| BLE001 分类台账 | 834 项三档+理由 | docs/audit/ | Phase 2 前 |
| Gate 验证报告 ×5 | 各 Gate 命令输出 | docs/audit/ | 各 Gate |
| 最终评审报告 | 全部修复与遗留 | 交付总结 | Phase 5 |
| **修订记录（新增）** | v3.0→v3.1 差异表（§1.5） | 本文档内嵌 | 随文 |

### 8.2 代码注释

| 约束 | 规则 |
|------|------|
| 模块 docstring | 新建/大改文件必须有 |
| 公共方法 | Args/Returns/Raises |
| 安全修复 | 注明风险与缓解 |
| noqa/nosec | **置于报错行** + 一行理由 |
| 为什么注释 | 写「为何改」 |

### 8.3 调用示例

```python
# time_utils 唯一时区入口
from src.core.utils.time_utils import now_utc8, parse_iso_aware, to_utc8
ts = now_utc8()                       # 2026-09-12T09:45:00+08:00
dt = parse_iso_aware("2026-09-12 22:00:00")  # naive 视为东八区
assert to_utc8(dt).tzinfo is not None

# BLE001 合理保留范式（禁止裸 pass）
try:
    model = load_model(path)
except Exception as e:  # noqa: BLE001 -- 模型格式多样，加载失败统一走重建路径
    logger.warning("model load failed, will rebuild: %s", e)
    model = build_default()

# MD5 一致性指纹（非安全用途，P-01）
import hashlib
fp = hashlib.md5(data, usedforsecurity=False).hexdigest()

# nosec 必须置于被报错行（P-03）
self.db.execute(
    f"SELECT ... FROM edges{where}", params
):  # nosec B608 -- where 由硬编码片段拼成，值已参数化

# 决策验证
venv/Scripts/ruff check src/ --select DTZ,BLE001,F401,F841,S110 --statistics
venv/Scripts/python -m pytest tests/ -q   # 注意：无 --timeout 插件，需分批
venv/Scripts/python scripts/daily_check.py
```

---

## Spec 疑问清单（v3.1，含对 v3.0 疑问的消解与更新）

### Q-01: ruff 版本口径与会规则集（保留，仍为最高优先）
**现状**：venv 0.16.0 对 src = 1861（BLE001 834 / DTZ005 456 / RUF012 97 ...）；PATH 0.15.7 = 82。差异源于**默认规则集版本漂移**，ruff.toml 无 `select` 子集。
**需确认**：(1) 验收锁定 venv 0.16.0？(2) 是否接受在 `ruff.toml` 增加显式 `[lint] select = [E,F,DTZ,BLE001,UP,RUF,B,PERF,...]` 将未选规则排除验收？(3) 若要求"全部默认规则 0"，1861→0 工作量与回归风险是否接受？

### Q-02: pl5_intelligent_system.py 处置（保留 v3.0）
**需确认**：替换为 3 行转发脚本 / 删除 / 保留现状？

### Q-03: auto_scheduler_v8.py 拆分（保留 v3.0；注意正确路径 src/app/）
**需确认**：本期仅内部重构（常量/去重）vs 直接拆分（scheduler_core/task_handlers/strategy_fusion/verification） vs 完全不动？

### Q-04: 错误类体系统一（保留 v3.0）
**需确认**：本期统一（error_handler 为基类 + re-export）/ 跳过？

### Q-05: pytest 慢测试处理（保留 v3.0，补充实测事实）
**现状**：全量单轮 > 15 分钟（unit 148s + 顶层 162s + integration/perf 578s + e2e 197s ≈ 14.7 min，且**无 pytest-timeout 插件**，无法用 `--timeout` 兜底）。
**需确认**：接受分批运行？是否安装 pytest-timeout？还是维持单轮长耗时？

### Q-06: daily_check 健康评分目标（保留 v3.0）
**需确认**：评分 ≥ 85/100 vs 9 项检查 ≥ 8 项 pass？二者不对等。

### Q-07: 预测不变性 vs 随机种子（保留 v3.0）
**需确认**：保守策略（种子不动、top_k 差异 0）是否认可？

### Q-08: direction 字段（v3.0 疑问，**本轮已消解**）
**结论**：`info.get("direction")` 已全部改为 `trend`（self_learning.py L880-917/L1008 实测）。**无需再确认**，从疑问清单移除。

### Q-09: shadow-track 演进（保留 v3.0）
**需确认**：保持 OFF + 守卫回归（28/28 实测 PASS）是否认可？

### Q-10: feature_strategy_manifest.json 悬挂（保留 v3.0）
**需确认**：补消费方（2~3 天）/ 标记悬挂不处理 / 移出本期？

### Q-11: 历史 4 个 pytest 失败（保留 v3.0，状态更新）
**现状**：09-12 实测全绿（603/2/0），4 失败已被 09-11~09-12 提交修复或属环境差异。**需确认**：按已修复核销，是否需要逐一定位 commit？

### Q-12: 旧 Spec 文件处置（保留 v3.0）
**需确认**：v1/v2/v3.0 保留 / 归档 docs/archive / 删除？

### Q-13: noqa/nosec 政策（保留 v3.0）
**需确认**：接受"noqa/nosec + 理由"保留误报项，还是强制代码级规避？（本轮发现 B608 的 nosec 因位置不当未生效——需保证安装在报错行）

### Q-14: 时区口径（保留 v3.0）
**需确认**：写死 `Asia/Shanghai` vs 环境变量 `PL5_TZ`（默认 Asia/Shanghai）？

### Q-15: 实施节奏（保留 v3.0）
**需确认**：逐 Gate 汇报推进 vs 整段实施后一次性汇报？

### Q-16: 工作区 48 个未提交文件的基线处置（**新增**）
**现状**：48 文件未提交改动（+523/-102，含 log_manager 警示牌、regime_exploiter C1 修复等）+ 若干新增文件；本次核验已把它们当作"最新状态"。
**需确认**：(a) 修复实施前先 `git add -A && git commit` 建立基线快照？(b) 还是保持现状、直接在未提交改动上叠加修复（会混入 48 文件改动，commit 难分离）？(c) 这 48 文件是否需要先人工评审归属？

### Q-17: log_manager print 处理原则（**新增**）
**现状**：v3.0 把 5 处 print 列为待修（P-06），但文件头警示牌（2026-09-09 评审）明确"刻意保留 print，禁止改 logger"，且该模块当前零引用。已在 D-12/X-13 撤销该 P-06。
**需确认**：同意撤销 P-06、维持警示牌决策？还是仍要求改造（需一并评估无限递归风险缓解方案）？

---

> **文档结束**
>
> 本 Spec v3.1 为评审就绪状态。**相对 v3.0 的核心变化**：撤销/修正已被最新代码修复的条目（P-05 的 9 处、P-06、P-07、Q-08、T-04 占位误判），修正文件路径与计数（F401 37+→13），新增 Q-16/Q-17。请优先确认 Q-01（ruff 口径）与 Q-16（基线处置）——它们影响全部验收数字与实施第一步。确认后按 Task-01 → Gate 1 顺序进入代码实现阶段。