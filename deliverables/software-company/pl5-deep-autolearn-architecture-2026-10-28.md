# PL5 排列五科研平台 · 深度自主学习闭环 系统架构设计与任务分解

| 项 | 内容 |
|---|---|
| 文档编号 | ARCH-PL5-DEEP-AUTOLEARN-2026-10-28 |
| 版本 / 日期 | v1.0 / 2026-10-28 |
| 作者 | 高见远（架构师） |
| 上游输入 | `deliverables/software-company/pl5-deep-autolearn-PRD-2026-10-28.md`（v1.0） |
| Language | 中文 |
| Programming Language | Python 3.12（`F:\PL5\venv\Scripts\python.exe`），numpy 2.4.4 |
| 本迭代范围 | **S1 阶段 = P0 全套**（P0-1 / P0-2 / P0-3 / P0-4） |
| 本阶段性质 | **纯设计文档**。未修改 `src/`、`scripts/`、`config/` 任何生产文件；未执行 pytest / 主链 / 训练 / git / pip |
| 引用规范 | 全部结论带 `file path:line`。与上游表述不一致处已在第 8 节列明勘误并给出正确行号 |

---

## 0. 一句话设计

> 把 `src/core/models/enhanced_predictor.py:3006-3033` 的**四选一 `if/elif` 抢占**，替换为**「候选全收 + 单点仲裁 + 强制留痕」的收敛口（`_resolve_fusion_weights`）**，使「学习产物」第一次拥有**可被审计的真实决定权或被显式拒绝的权利**；P0 阶段默认模式 `strategy_override` 与 10-27 基线**浮点逐位一致**（A3），一切"在动"必须显式配置 + 双门 + 台账。

---

## 1. 实现方案与选型

### 1.1 核心技术难点（按风险降序）

| # | 难点 | 实证位置 | 为什么难 | 本设计的解法 |
|---|---|---|---|---|
| **D1** | **三分支归一化口径不一致 → 位等价易被"顺手统一"破坏** | `:3006-3009` 做 `w/(w.sum()+1e-12)`；`:3010-3012` **不做**二次归一化（已在 `apply_strategy_weights:4027` 归一）；`:3028-3034` 做 `w/w.sum()`（**无 eps**） | 若仲裁层"顺手"给输出统一加一次 `/(sum+1e-12)`，会引入 ~1e-16 级偏差。虽不改变 `round(5)` 落盘值，但**破坏 A3「逐位一致」承诺的字面含义**，且使 A9 回滚验证失去确定性判据 | **R-N1 硬契约**：`strategy_override` 模式走 **identity passthrough**（返回锚权重本身，**禁止任何再归一化**） |
| **D2** | **`_get_dynamic_weights` 有跨位置/跨调用副作用** | `:4159-4164` 读 `self._prev_weights`（`adjustment_factor=0.3`）；`:4170` **写** `self._prev_weights` | 若在默认模式下"为了收集候选"而调用它，会真实改写进程内状态，使 `arbitrated` 模式的结果依赖"本周期是否被收集过调用"，破坏可复算性（A6 门控结论可复算） | **默认模式不计算 dynamic 候选**（`collect_dynamic_shadow=false`）。只有 `learned_delta`/`arbitrated` 才计算。默认位等价是**结构性**的，而非"碰巧不影响输出" |
| **D3** | **A2「静默旁路」判定需要"声称已应用"的独立证据** | `:2406` `[dynamic_weights] 应用 regret 权重`、`:2482` `应用经验回放权重调整` 各 2466 次，真实改写 `self.weights`（`:2405`/`:2481`），但融合零贡献 | 若台账只记"候选被拒"，仍无法把 `:2406` 这 2466 条"已应用"日志与仲裁结论**一一勾稽**，A2 会退化成"自说自话" | 在 `:2405`/`:2422`/`:2452`/`:2481` 四处各加 1 行 `_note_weight_mutation(source, before, after)`（**零数值改动**），台账内嵌 `weight_mutations` 段 ⇒ A2 判定变为可计算的**勾稽等式**（见 §1.5） |
| **D4** | **`weight_set_recommendation.json` 的 candidates **不含 `weights` 字段**** | 实测 `candidates[].keys()` = `['scheme','brier','nll','ece','hit1','hit8','mean_max_p','delta_nll_vs_current','beats_uniform','perm_p','bh_q','bh_reject']`，**无 `weights`** | "影子接入"无法直接取权重向量，只能按 `scheme` 名**重建** | 复用产出方既有纯函数 `src/core/evaluation/weight_set_evaluator.py:128 default_schemes()`（`name → Callable[w→w]`），由仲裁层以**锚权重**为入参重建。方案变换是纯函数，无需重写，零双源 |
| **D5** | **`drop_*` 方案会把某模型权重置 0** | `weight_set_evaluator.py:122` `out[model] = 0.0` | 一旦 applied，直接击穿 6 模型融合契约与反饥饿设计（`src/core/constants.py:19-20`） | **R-N4 硬契约** `min(final_weights) >= W_MIN_FLOOR`（默认 `0.02`，对齐 `:4166 np.maximum(adjusted_weights, 0.02)`），违反即拒并记 `reject_reason=VIOLATES_MIN_WEIGHT_FLOOR` |
| **D6** | **P0-4 双门门限与产物实测值冲突** | `drop_itransformer`: `bh_q=0.041979`（<0.05 ✅）、`perm_p=0.013993`（>0.01 ❌）、`beats_uniform=false` | 若把"置换 p<0.01"设为硬门，该方案**数学上永远过不了**；若只留 q<0.05，则与 `src/core/self_learn_guidance/constants.py` 的置换门存在口径张力 | 按 PRD P0-4 原文：**双门 = ① FDR-BH `q<0.05` ② ≥2 个滚动窗口同向 ΔNLL 增益**；置换 `perm_p` **只作 evidence 如实记录、不设硬门**，并在台账 `notes` 显式写出 `perm_p=0.0140>0.01`。**不放宽也不隐藏**（R2/R3） |
| **D7** | 契约锁是硬边界，学习信号不得绕行 | `src/app/auto_scheduler_v8.py:1962-1966` `lock = load_contract_lock()` 存在即 `return`；实证 `models/feature_versions/CONTRACT_LOCK.json` **存在**（`locked: true`，mtime 2026-09-01） | 任何"动态覆写特征配置"路径都会被静默吞掉 | P0 全部需求**零触碰 `feature_cols`**；契约锁被明确登记为 **A9 天然回滚边界**与**R1 物理保障**，**不设计任何绕过通道**（§7.5） |
| **D8（新增）** | **存在两份互相竞争的「最佳策略权重」，只有一份进融合，且无仲裁** | ① `logs/deep_strategy_optimization.json → fused_strategy.model_weights` = `{stacking .2933, hmm .08, copula .08, bsts .1533, mamba .1867, itransformer .2067}`，读于 `auto_scheduler_v8.py:2559` → `apply_strategy_weights:3995` → `_strategy_weights` → **进融合 `:3010`**；② `models/evaluation_feedback.json → model_weights` = `{stacking .24, hmm .08, copula .08, bsts .18, mamba .22, itransformer .20}`，读于 `auto_scheduler_v8.py:4934-4936`，**只进 `strategy_report` → SuperLearningCoordinator 契约观测**。两者**数值不同且无任何仲裁逻辑**，只是后者恰好挂在能进融合的通道 | 若仲裁层候选源只枚举 5 路而漏掉 `evaluation_feedback`，架构落地后仍会出现「评估选出的最佳策略权重永远进不了融合」的**同类静默旁路** | 候选源扩展为 **7 路**（§3.2），`evaluation_feedback_weights` 作为**独立候选源**入册并显式裁定优先级（默认 `strategy_weights` 胜、`evaluation_feedback` 记 `reject_reason`） |
| **D9（新增）** | **「有 reader」≠「已生效」**，需按 `reader_path` 维度判定 | `strategy_combo_weights.json` 有 reader（`knowledge_graph.py:253`）但不进融合；`best_feature_config.json` 兜底 reader 在 `analyze_and_send.py:461-477`（`if not use_feature_version:` 分支）属 `report_fallback` | 只看"是否存在读取代码"会把这两类**误判为已解决** | 台账 schema 增加 **`reader_path` 五值枚举**（§3.4），只有 `main_chain_predict` 才判定为能影响 `p_fused` |
| **D10（新增）** | **`best_feature_config.json` 属「读它的代码被契约锁短路」，与「写了没人读」成因不同** | 主链读点 `auto_scheduler_v8.py:1994` 在 `:1963-1966` 短路后**永不可达** ⇒ `_get_best_feature_config` 的 **`:1968-2102` 为死代码**（函数止于 `:2102`，`:2104` 起是 `_save_feature_config`）；写入方 `_save_feature_config:2109-2112` **活跃**；另有条件兜底 reader `analyze_and_send.py:463` | 修复策略完全不同：前者要补消费方，后者**不可解锁**（R1） | P0-3 台账 `cause` 字段**支持多值**：`["unreachable_code", "conditional_blocked"]`；修复方向为**产出侧留痕而非解锁**（§7.5） |

### 1.2 为什么选「仲裁层收敛」而不是「给每个产物加分支」

| 维度 | 方案 A：仲裁层单点收敛（**本设计采用**） | 方案 B：给每个学习产物各加一个 `elif` 分支 |
|---|---|---|
| 病灶契合度 | 病灶不是"缺一个分支"，而是"**N 个分支里只有一个能到达 `p_fused`**"。仲裁层把"能不能到"改成"到了但被显式裁决" | 每加一个产物就多一条 `elif`，**新增产物的默认命运仍是"排在后面 ⇒ 永不到达"**。静默旁路数量随产物数线性增长 |
| 新增产物成本 | 只加一个 `CandidateSource` 实现（纯函数），注册进 `collect_candidates()` | 需理解并修改 `if/elif` 全链优先级；每次改动都要重算对既有分支的影响 |
| 可审计性（A1/A2） | 单点出口 ⇒ **每周期台账条目数 = 位置数 × 融合次数**，天然全覆盖、零缺条 | 台账分散在各分支内，无法保证"未命中分支也留痕" |
| 可回滚性（A9） | 单点开关 `fusion_arbitration.enabled=false` ⇒ 走 `_legacy_resolve`（原 `if/elif` 逐字保留），**位等价有代码级保证** | 回滚需逐分支删除，易残留 |
| 数值风险面 | `:3036-3043`（`p_fused`）**零改动**；只替换 `weights` 的**来源**，不替换其**用法** | 同样零改动，但分支增加 ⇒ 归一化口径组合爆炸（见 D1） |
| 与 R3 的一致性 | 默认模式 = 位等价现状，学习产物默认 `shadow` 且**被拒必留原因** | 默认仍是"静默丢弃"，与 R3「敌不动我不动」的**可审计**要求冲突 |
| 单点故障风险 | 仲裁层异常 ⇒ **fail-closed 回退 legacy**（绝不向 `predict()` 抛） | 同 |

> **结论**：仲裁层不是"多一层抽象"，而是把「**隐式优先级抢占**」这种不可审计的控制流，替换为「**显式候选集 + 显式裁决 + 显式留痕**」这种可审计的数据流。这是把 PRD §1 三判定线（可审计 / 可仲裁 / 可回滚）落到代码结构的**唯一低成本路径**。

### 1.3 架构模式：候选—裁决—留痕（Collect → Arbitrate → Ledger）

```
                ┌─────────────── _resolve_fusion_weights(pos, ctx) ───────────────┐
                │                                                                 │
  ① 候选收集      │  1 explicit_model_weights   (:3006 原分支, arg 非 None 才 available)│
  （无条件全收，   │  2 strategy_weights         (self._strategy_weights, :3010 原分支) │
   fail-open）   │  3 rl_weights               (:3019 原分支, rl_optimizer.is_trained)│
                │  4 dynamic_weights          (_get_dynamic_weights, :3028 原分支)  │
                │  5 weight_set_recommendation(P0-4 新增, 由 scheme 名重建)          │
                │  6 applied_strategy_weights (P1-1 预留, P0 恒 DEADLOCK_AB_PAUSED)  │
                │  7 evaluation_feedback_weights (D8 新增, :4934-4936, 默认不进融合)  │
                └───────────────────────────┬─────────────────────────────────────┘
                                            ▼
                        ② 仲裁（mode 决定语义，§1.4 表）
                                            ▼
                        ③ 硬契约校验（R-N1..R-N5，失败 fail-closed 回退锚）
                                            ▼
                        ④ 留痕（logs/fusion_weight_arbitration_<cycle>.jsonl）
                                            ▼
                              return weights  ──►  :3036-3043（零改动）
```

**架构模式选择说明**：不引入 MVC/MVVM（本系统是科研批处理管线，无 UI）；采用 **Pure-function Core + Thin Adapter**：
- **Pure Core**（`src/core/fusion/weight_arbiter.py`）：无 IO、无全局状态、输入→输出确定，**可离线单测与门控复算（A6）**；
- **Thin Adapter**（`enhanced_predictor.py:_resolve_fusion_weights`）：只负责采集上下文、调用 Core、写台账、异常兜底。

这样 P0-1 的**统计与裁决逻辑全部可脱离主链验证**，符合"禁止为验证而启动主链"的约束。

### 1.4 三种仲裁模式的语义（P0 默认 = `strategy_override`）

| 模式 | 锚（anchor） | delta 来源 | 输出语义 | 归一化 | 默认 |
|---|---|---|---|---|---|
| `strategy_override` | 优先级 `explicit > strategy > rl > dynamic`，**与原 `:3006-3033` 逐位等价** | 无 | 返回锚**本身**（identity passthrough） | **禁止再归一化**（R-N1） | ✅ **默认** |
| `learned_delta` | `strategy_weights`（无则回退 `dynamic_weights`） | `regret` / `erp` / `weight_set` 的 clip 后 delta 之**代数和** | `clip(anchor + Σdelta)` | **必须且仅一次** `w/w.sum()`（无 eps，对齐 `:3034`）（R-N2） | off |
| `arbitrated` | 无预设锚，全部候选按证据打分择优 | — | 选中候选**原样输出**（其自身已归一） | 同 R-N2 校验 | off |

**模式切换开关**：`config/fusion_arbitration.json → mode`（默认 `strategy_override`）；环境变量 `PL5_FUSION_ARB_MODE` 可临时覆盖（见 §7 优先级规则）。

**`arbitrated` 打分（仅模式 3 使用，输入全部来自台账可复算字段）**：
```
score(c) = w_q    * max(0, 1 - q_c / Q_THRESHOLD)          # FDR-BH 证据，Q_THRESHOLD=0.05
         + w_stab * min(1, stable_windows_c / STABLE_REQ)   # 稳定性，STABLE_REQ=2
         + w_fresh* freshness_score_c                        # 新鲜度，<30d 线性衰减为 0
切换条件：score(best) - score(anchor_candidate) >= min_score_margin（默认 0.15），否则维持锚（R3）
```
权重 `w_q/w_stab/w_fresh` 与 `min_score_margin` 全部在 config 中，**不在代码中散落**（D1 教训）。

### 1.5 A2「静默旁路清零」的可计算判据（本设计的关键创新点）

A2 定义为：`applied_in_log == true AND 贡献 Δw == 0 AND reject_reason == null` 的条目数 **= 0**。
本设计将其落成**可计算的勾稽等式**：

```
对台账中每个位置条目 e：
  M(e) = e.weight_mutations                       # 周期级：本周期内 self.weights 被真实改写的来源集合
                                                  # 采集点 :2405 / :2422 / :2452 / :2481
  对任意 m ∈ M(e)：
      必须在 e.candidates 中存在 source == map(m) 的候选 c
      且满足：(c.adopted == true 且 c.权重 == e.final_weights)
           XOR (c.adopted == false 且 c.reject_reason != null)
  违反 ⇒ e.silent_bypass = true，计数 +1

A2 目标值：silent_bypass_count == 0
```

映射表 `map`：`regret→dynamic_weights`、`regime→dynamic_weights`、`applied_strategy_weights→applied_strategy_weights`、`experience_replay→dynamic_weights`。
> 说明：`regret/regime/erp` 三者的效果最终都汇入 `self.weights`，而 `self.weights` 在融合数值上的**唯一读点**是 `_get_dynamic_weights:4145-4147`（`base_weights`）⇒ 统一映射到 `dynamic_weights` 候选，语义准确。

---

## 2. 文件列表（P0 阶段最小化，不新增抽象层）

### 2.1 新增文件（5 个）

| # | 相对路径 | 职责 | 是否纯函数/可离线验证 |
|---|---|---|---|
| N1 | `src/core/fusion/__init__.py` | 包声明；导出 `FusionWeightArbiter` / `resolve_fusion_weights` / `ArbitrationConfig`；**导入零副作用**（对齐 `src/core/constants.py:14` 的纪律） | ✅ |
| N2 | `src/core/fusion/weight_arbiter.py` | **P0-1 核心**。候选收集（`collect_candidates`）、三模式裁决（`arbitrate`）、R-N1..R-N5 硬契约校验、weight_set 候选重建与双门、台账记录序列化。**无 IO 副作用**（IO 仅在 `ArbitrationLedger`） | ✅ 核心全纯 |
| N3 | `src/core/fusion/ledger.py` | 台账落盘：`logs/fusion_weight_arbitration_<cycle>.jsonl` 追加写 + `flush` + `os.fsync`（对齐 `oc_control.py:661-667` 的持久化纪律）；进程内 `weight_mutations` 快照缓冲区 | 部分（IO） |
| N4 | `src/core/fusion/artifact_registry.py` | **P0-3 核心**。artifact→(producer, consumer, truth_status) 登记表 + 判定规则 + `logs/artifact_consumption_registry.json` 产出 | ✅（仅登记表 + 判定，IO 复用 `atomic_io`） |
| N5 | `config/fusion_arbitration.json` | 仲裁层专属配置（mode / 门限 / 开关 / 台账路径 / 候选源白名单）。**独立文件**理由见 §2.3 | — |

### 2.2 修改文件（5 个，均为最小侵入）

| # | 相对路径 | 改动位置 | 改动内容 | 数值风险 |
|---|---|---|---|---|
| M1 | `src/core/models/enhanced_predictor.py` | `:3006-3033` | 四选一 `if/elif` 体**原样保留**为 `_legacy_resolve_fusion_weights()`；原位改为调用 `_resolve_fusion_weights()`（受 `enabled` 开关控制，关闭即走 legacy） | **零**（`:3036-3043` 不动） |
| M2 | `src/core/models/enhanced_predictor.py` | 新增方法 `_resolve_fusion_weights()`（建议置于 `:4081 _get_dynamic_weights` 之前，保持方法区相邻） | Thin Adapter：采集上下文 → 调 Core → 写台账 → 异常 fail-closed | 零 |
| M3 | `src/core/models/enhanced_predictor.py` | `:2405`、`:2422`、`:2452`、`:2481` | 各加 1 行 `_note_weight_mutation(source, before, after)`（**只记录，不改任何赋值语义**） | 零 |
| M4 | `src/core/observability/oc_control.py` | `:70`、`:83`、`:88`；新增 `_source_consistency()` | verdict 改读 `config/scheduler_config_v8.json:53/54` 真源；regime 路径改 `logs/regime_state.json`；新增 `source_consistency` 自检段 | **零**（OC 只读） |
| M5 | `src/core/self_learning.py` | `:4875-4879` docstring | 更正谎报：删除"engineer.extract_all_features 读取应用"表述，改为记录真实状态（见 §8 E-4） | 零 |

> **P0-4 产出方刷新**：`src/core/evaluation/weight_set_evaluator.py:41`（`RECOMMENDATION_PATH`）+ `:313-317` 落盘段保持不变；刷新通过在 `auto_scheduler_v8.py` 主链末端调用其既有 CLI 入口（`weight_set_evaluator.py:321 main()`）实现，**不新增产出逻辑**，仅新增一个调度钩子（落在 M6）。

| # | 相对路径 | 改动位置 | 改动内容 |
|---|---|---|---|
| M6 | `src/app/auto_scheduler_v8.py` | `:4798 task_learning_contract` 末尾 | 追加两步：① 调用 `weight_set_evaluator` 刷新（P0-4 产出侧）；② 调用 `artifact_registry.emit()` 产出消费台账（P0-3）。复用「统一学习契约唯一评估点」（`config/scheduler_config_v8.json:287-289`） |

### 2.3 为什么 `config/fusion_arbitration.json` 独立成文件（而非并入 `scheduler_config_v8.json`）

| 理由 | 说明 |
|---|---|
| 回滚粒度（A9） | 独立文件 ⇒ 「删除/置默认」即整体回滚，无需在 300+ 行大配置中做精细 diff |
| 大配置 diff 风险 | `config/scheduler_config_v8.json` 是生产热读配置（`:740`、`:1962` 等均从它读），P0 阶段**不做无必要 diff** |
| 配置解析隔离 | `src/core/config_effective.py:127-163` 的 merge 只处理明确列举的 section；新增独立文件**不参与 merge**，因此**不可能**污染 `resolved` 里的 `signal_gate` / `prediction_enhancements` 等既有段 |
| 备选（若客户要求集中） | 可整体迁移为 `scheduler_config_v8.json` 顶层 `"fusion_arbitration"` 段（与 `:281-290` 的 `oc_decision` / `learning_contract` 同级）。**Core 代码零改动**，只需替换 `_load_config()` 一行 |

---

## 3. 数据结构与接口

### 3.1 类图（Mermaid）

```mermaid
classDiagram
    class ArbitrationConfig {
        +bool enabled
        +str mode
        +bool collect_dynamic_shadow
        +bool weight_set_apply
        +float q_threshold
        +int stable_windows_required
        +int freshness_limit_hours
        +float w_min_floor
        +float max_abs_delta
        +float max_linf_delta
        +float min_score_margin
        +bool ledger_enabled
        +str ledger_dir
        +from_dict(d: dict) ArbitrationConfig
        +default() ArbitrationConfig
    }

    class FusionCandidate {
        +str source
        +bool available
        +str unavailable_reason
        +np_ndarray weights
        +dict evidence
        +bool adopted
        +str reject_reason
        +to_ledger() dict
    }

    class RejectedCandidate {
        +str source
        +str reason_code
        +str detail
    }

    class ArbitrationDecision {
        +np_ndarray final_weights
        +str mode
        +str anchor_source
        +bool bit_identical_to_anchor
        +list adopted
        +list rejected
        +list delta_attribution
        +np_ndarray anchor_weights
        +to_ledger_record(cycle, period, pos, mutations) dict
    }

    class FusionWeightArbiter {
        -ArbitrationConfig _cfg
        +collect_candidates(ctx: FusionContext) list~FusionCandidate~
        +arbitrate(cands: list~FusionCandidate~) ArbitrationDecision
        +_validate(dec: ArbitrationDecision) tuple~bool,str~
        +_rebuild_weight_set(anchor: np_ndarray) FusionCandidate
        +_gate_weight_set(cand: FusionCandidate) dict
    }

    class FusionContext {
        +str position
        +np_ndarray explicit_weights
        +np_ndarray strategy_weights
        +bool rl_available
        +callable rl_getter
        +dict probes
        +EnhancedPredictor predictor
    }

    class ArbitrationLedger {
        +str cycle
        +Path path
        +append(record: dict) None
        +note_weight_mutation(source, before, after) None
        +drain_mutations() list
    }

    class ArtifactConsumptionRegistry {
        +list~ArtifactEntry~ entries
        +register(entry: ArtifactEntry) None
        +evaluate() dict
        +emit(out_path: Path) dict
    }

    class ArtifactEntry {
        +str artifact
        +str producer_file
        +int producer_line
        +str producer_symbol
        +str consumer_file
        +int consumer_line
        +bool consumed_at_fusion_point
        +str reported_status
        +str truth_status
    }

    class EnhancedPredictor {
        +np_ndarray _strategy_weights
        +dict weights
        +_resolve_fusion_weights(ctx) tuple~np_ndarray,ArbitrationDecision~
        +_legacy_resolve_fusion_weights(ctx) np_ndarray
        +_note_weight_mutation(source, before, after) None
        +_get_dynamic_weights(...) np_ndarray
    }

    FusionWeightArbiter --> ArbitrationConfig : uses
    FusionWeightArbiter ..> FusionCandidate : produces
    FusionWeightArbiter ..> ArbitrationDecision : produces
    FusionWeightArbiter --> FusionContext : consumes
    ArbitrationDecision o-- FusionCandidate : adopted/rejected
    ArbitrationDecision o-- RejectedCandidate
    ArbitrationLedger ..> ArbitrationDecision : serializes to_ledger_record()
    EnhancedPredictor --> FusionWeightArbiter : 单一调用点 (:3006 原位)
    EnhancedPredictor --> ArbitrationLedger : note_weight_mutation (:2405/:2422/:2452/:2481)
    ArtifactConsumptionRegistry o-- ArtifactEntry
    ArtifactConsumptionRegistry ..> FusionWeightArbiter : 读取 truth_status 来源
```

### 3.2 核心函数签名

```python
# ── src/core/fusion/weight_arbiter.py ─────────────────────────────────────
ORDER: tuple[str, ...] = ("stacking", "hmm", "copula", "bsts", "mamba", "itransformer")
#   ↑ 顺序对齐 enhanced_predictor.py:3325-3332 与 weight_set_evaluator.py:43 MODELS

# 候选源枚举（恒 7 条，缺失也占位 ⇒ 台账零缺条）。D8：evaluation_feedback 必须单列。
CANDIDATE_SOURCES: tuple[str, ...] = (
    "explicit_model_weights",        # :3006 原分支，predict(model_weights=...) 非 None 才 available
    "strategy_weights",              # self._strategy_weights，:3010 原分支（10-27 恒胜者）
    "rl_weights",                    # :3019 原分支
    "dynamic_weights",               # _get_dynamic_weights :4081，含 pkl基线+regret+ERP+弱模型惩罚
    "weight_set_recommendation",     # P0-4 新增，按 scheme 名重建（D4）
    "applied_strategy_weights",      # :2434-2457，P0 恒 DEADLOCK_AB_PAUSED
    "evaluation_feedback_weights",   # D8 新增：models/evaluation_feedback.json → model_weights
)                                    #           读点 auto_scheduler_v8.py:4934-4936，当前只进契约观测

class ArbitrationError(Exception):
    """仲裁层内部异常。Adapter 必须捕获并 fail-closed，绝不上抛到 predict()（R3）。"""

def log_discarded(source: str, bypassed_by: str, weights: dict) -> None:
    """【R3 硬条款·禁止无声丢弃】任何学习产物写入 self.weights 后若被下游旁路，
    必须打**与"已应用"同级别（INFO）**的 DISCARDED 留痕，含「被谁旁路」。
    日志格式：[FUSION-ARB] DISCARDED source={source} bypassed_by={bypassed_by} w={...}
    使 applied 与 discarded 计数可对账（A2 的形式化基础）。
    实证痛点：10-28 周期 2466 条「应用 regret 权重」INFO 无一条标记 discarded ⇒
    两版审计报告同时误判为「已打通」。
    调用点：enhanced_predictor.py:2405/2422/2452/2481（与 _note_weight_mutation 同址）。"""

def load_config(path: Path | None = None) -> ArbitrationConfig:
    """读 config/fusion_arbitration.json。
    优先级：PL5_FUSION_ARB_* 环境变量 > 配置文件 > ArbitrationConfig.default()（fail-closed）。
    配置缺失/损坏 ⇒ 返回 default()（enabled=False, mode=strategy_override），不抛异常。"""

class FusionWeightArbiter:
    def __init__(self, cfg: ArbitrationConfig) -> None: ...

    def collect_candidates(self, ctx: "FusionContext") -> list[FusionCandidate]:
        """无条件收集全部候选（fail-open：单个源异常 ⇒ 该源 available=False +
        unavailable_reason="SOURCE_EXCEPTION:..."，不影响其余源）。
        输入 ctx：explicit_weights / strategy_weights / rl_available+rl_getter /
                  probes（6 个 p_* 向量）/ position / evaluation_feedback_weights
        输出：长度恒 == 7 的候选列表（源固定，缺失也占位）——保证台账零缺条（A1）。
        ⚠ D2：mode==strategy_override 且 collect_dynamic_shadow=False 时，
              **绝不调用** ctx.predictor._get_dynamic_weights（会写 _prev_weights :4170）。
        ⚠ D8：evaluation_feedback_weights 必须作为独立候选入册，不得与 strategy_weights 合并。"""

    def arbitrate(self, cands: list[FusionCandidate]) -> ArbitrationDecision:
        """按 cfg.mode 裁决，随后执行 R-N1..R-N5 硬契约校验；
        任一校验失败 ⇒ fail-closed 回退锚 + reject_reason 非空。绝不抛异常。"""

    @staticmethod
    def rebuild_weight_set(anchor: np.ndarray, scheme: str) -> dict[str, float] | None:
        """按 scheme 名重建权重（D4）。
        复用 src/core/evaluation/weight_set_evaluator.py:128 default_schemes()。
        返回 None 表示 scheme 名无法识别 ⇒ 候选 available=False。"""

    @staticmethod
    def gate_weight_set(rec: dict, candidate: dict, cfg: ArbitrationConfig) -> dict:
        """P0-4 双门。返回 {q_passed, stability_passed, freshness_passed, apply_switch,
        verdict, failed_gates[], evidence{}}。verdict ∈ {SHADOW, APPLIED}。"""

# ── R-N 硬契约（写入代码注释与验收脚本）───────────────────────────────────
# R-N1: strategy_override ⇒ identity passthrough，禁止再归一化
# R-N2: learned_delta/arbitrated ⇒ 输出前必须且仅一次 w/w.sum()（无 eps），sum<=0 回退锚
# R-N3: |sum(final)-1| <= 1e-9，否则 reject_reason=NORMALIZATION_DRIFT 并回退
# R-N4: min(final) >= cfg.w_min_floor（默认 0.02），否则 reject_reason=VIOLATES_MIN_WEIGHT_FLOOR
# R-N5: |Δ|_inf(final, anchor) <= cfg.max_linf_delta（默认 0.10），否则 clip 到边界并记 CLIPPED

# ── src/core/fusion/ledger.py ────────────────────────────────────────────
class ArbitrationLedger:
    def __init__(self, cycle: str, enabled: bool = True) -> None: ...
    def note_weight_mutation(self, source: str, before: dict, after: dict) -> None:
        """在 enhanced_predictor.py:2405/2422/2452/2481 各调用 1 次。
        只记录 (source, delta_linf)，不参与数值计算。"""
    def append(self, record: dict) -> None:
        """追加写 + flush + os.fsync（对齐 oc_control.py:661-667）。
        写入失败 ⇒ logger.warning + 记录 rec['ledger_error']，绝不阻断预测。"""

# ── src/core/fusion/artifact_registry.py ─────────────────────────────────
def emit(cycle: str, repo_root: Path, out_path: Path | None = None) -> dict:
    """产出 logs/artifact_consumption_registry.json。
    truth_status 判定（严格顺序）：
      consumer 为 null                      ⇒ UNCONSUMED
      consumed_at_fusion_point == False     ⇒ UNCONSUMED
      已接入仲裁层但 adopted == False       ⇒ SHADOW
      已接入仲裁层且 adopted == True        ⇒ REAL_APPLIED
      reported_status 与 truth 不一致       ⇒ 额外置 MISREPORTED（计入 A5）"""
```

### 3.3 `logs/fusion_weight_arbitration_<cycle>.jsonl` Schema（每行一条）

| 字段 | 类型 | 说明 |
|---|---|---|
| `schema` | const | `"fusion_weight_arbitration.v1"` |
| `ts` | str | ISO8601 +08:00 |
| `cycle` | str | `YYYY-MM-DD`，口径与 `logs/final_prediction.json` 的 cycle_date 一致 |
| `target_period` | int | 预测目标期号 |
| `position` | str | `wan/qian/bai/shi/ge` 之一 |
| `call_site` | const | `"src/core/models/enhanced_predictor.py:3006"` |
| `mode` | str | `strategy_override` / `learned_delta` / `arbitrated` |
| `anchor_source` | str | 锚候选的 `source` |
| `final_weights` | object | 6 键，浮点 `round(x, 6)` |
| `bit_identical_to_anchor` | bool | A3 直接判据 |
| `normalization` | object | `{applied: bool, formula: str, sum_before: float, sum_after: float}` |
| `weight_mutations` | array | 周期级：`[{source, delta_linf, from_line, applied_log, discarded_log}]`，来自 `:2405/2422/2452/2481` |
| `candidates` | array | **恒 7 条**（源固定，见 `CANDIDATE_SOURCES`），见下表 |
| `discarded` | array | **【R3 硬条款】** `[{source, bypassed_by, from_line, at}]`：本轮"写入了 `self.weights` 却被旁路"的来源，每条必须与 `weight_mutations` 一一对应 |
| `delta_attribution` | array | `[{source, statistic, value, delta_w}]`，A1 归因链 |
| `a2_invariant` | object | `{silent_bypass: bool, mutate_sources: [], unmapped_sources: [], applied_count, discarded_count}` |
| `ledger_error` | str\|null | 写盘异常（不影响预测） |

> **A2 硬条款（禁止无声丢弃）**：`a2_invariant.applied_count` 必须等于 `a2_invariant.discarded_count` —— 即**每一条"已应用"的 mutation 都必须有一条同级别 DISCARDED 留痕或一次真实采纳**，二者差额恒为 0。这是把「静默成功」从日志形态上根除的**可执行判据**。

**`candidates[]` 单条字段**

| 字段 | 类型 | 说明 |
|---|---|---|
| `source` | const | `explicit_model_weights` / `strategy_weights` / `rl_weights` / `dynamic_weights` / `weight_set_recommendation` / `applied_strategy_weights` / `evaluation_feedback_weights`（恒 7 值，见 `CANDIDATE_SOURCES`） |
| `available` | bool | 该源本周期是否可用 |
| `unavailable_reason` | str\|null | `ARG_IS_NONE` / `RL_NOT_TRAINED` / `NOT_COLLECTED_IN_STRATEGY_OVERRIDE` / `FILE_MISSING` / `DEADLOCK_AB_PAUSED` / `SOURCE_EXCEPTION:...` |
| `weights` | object\|null | 6 键（不可用为 null） |
| `adopted` | bool | 是否被采纳进 `final_weights` |
| `adopted_as` | str\|null | `final` / `anchor` / `delta_component` |
| `reject_reason` | str\|null | **非 null 是 A2 成立的必要条件** |
| `evidence` | object | 来源 file:line + 关键统计量 |

**示例（默认 `strategy_override`，与 10-27 基线位等价）**

```json
{
  "schema": "fusion_weight_arbitration.v1",
  "ts": "2026-10-28T23:41:02+08:00",
  "cycle": "2026-10-28",
  "target_period": 2026288,
  "position": "wan",
  "call_site": "src/core/models/enhanced_predictor.py:3006",
  "mode": "strategy_override",
  "anchor_source": "strategy_weights",
  "final_weights": {"stacking": 0.2933, "hmm": 0.08, "copula": 0.08,
                    "bsts": 0.1533, "mamba": 0.1867, "itransformer": 0.2067},
  "bit_identical_to_anchor": true,
  "normalization": {"applied": false, "formula": "identity_passthrough",
                    "sum_before": 1.0, "sum_after": 1.0},
  "weight_mutations": [
    {"source": "regret", "delta_linf": 0.0702,
     "from_line": "src/core/models/enhanced_predictor.py:2405",
     "applied_log": "[dynamic_weights] 应用 regret 权重"},
    {"source": "experience_replay", "delta_linf": 0.0247,
     "from_line": "src/core/models/enhanced_predictor.py:2481",
     "applied_log": "[dynamic_weights] 应用经验回放权重调整"}
  ],
  "discarded": [
    {"source": "regret", "bypassed_by": "strategy_weights@3010",
     "from_line": "src/core/models/enhanced_predictor.py:2405",
     "at": "2026-10-28T23:41:02+08:00"},
    {"source": "experience_replay", "bypassed_by": "strategy_weights@3010",
     "from_line": "src/core/models/enhanced_predictor.py:2481",
     "at": "2026-10-28T23:41:02+08:00"}
  ],
  "candidates": [
    {"source": "explicit_model_weights", "available": false,
     "unavailable_reason": "ARG_IS_NONE", "weights": null, "adopted": false,
     "reject_reason": "NOT_PROVIDED_BY_CALLER", "evidence": {}},

    {"source": "strategy_weights", "available": true,
     "weights": {"stacking": 0.2933, "hmm": 0.08, "copula": 0.08,
                 "bsts": 0.1533, "mamba": 0.1867, "itransformer": 0.2067},
     "adopted": true, "adopted_as": "final", "reject_reason": null,
     "evidence": {"set_at": "src/core/models/enhanced_predictor.py:4027",
                  "guard": "src/app/auto_scheduler_v8.py:2512",
                  "switch_count_cumulative": 69}},

    {"source": "rl_weights", "available": false,
     "unavailable_reason": "RL_NOT_TRAINED", "weights": null, "adopted": false,
     "reject_reason": "RL_NOT_AVAILABLE", "evidence": {}},

    {"source": "dynamic_weights", "available": false,
     "unavailable_reason": "NOT_COLLECTED_IN_STRATEGY_OVERRIDE",
     "weights": null, "adopted": false,
     "reject_reason": "MODE_STRATEGY_OVERRIDE_SHADOWS_DYNAMIC",
     "evidence": {"read_point": "src/core/models/enhanced_predictor.py:4145-4147",
                  "note": "self.weights 已被 :2405/:2481 改写 2466 次，但 :4146 是其在融合数值上的唯一读点，本模式未调用"}},

    {"source": "weight_set_recommendation", "available": true,
     "scheme": "drop_itransformer",
     "weights": {"stacking": 0.3526, "hmm": 0.0962, "copula": 0.0962,
                 "bsts": 0.1843, "mamba": 0.2245, "itransformer": 0.0},
     "adopted": false, "reject_reason": "SHADOW_MODE_DEFAULT",
     "evidence": {"producer": "src/core/evaluation/weight_set_evaluator.py:41",
                  "mtime": "2026-10-19T06:25:06+08:00"},
     "gate": {"q": 0.041979, "q_threshold": 0.05, "q_passed": true,
              "perm_p": 0.013993, "perm_threshold": 0.01, "perm_passed": false,
              "perm_is_hard_gate": false,
              "delta_nll": -0.035107, "stable_windows": 0,
              "stable_windows_required": 2, "stability_passed": false,
              "freshness_hours": 216.0, "freshness_limit_hours": 720,
              "freshness_passed": true,
              "apply_switch": false, "verdict": "SHADOW",
              "failed_gates": ["apply_switch", "stability"]},
     "notes": "perm_p=0.0140>0.01 如实记录，未设硬门（对齐 PRD P0-4 双门定义）；beats_uniform=false，符合 i.i.d. 稳态预期（R2）"},

    {"source": "applied_strategy_weights", "available": false,
     "unavailable_reason": "DEADLOCK_AB_PAUSED", "weights": null, "adopted": false,
     "reject_reason": "AB_NOT_RUNNING_AND_EVIDENCE_STALE",
     "evidence": {"guard_line": "src/core/models/enhanced_predictor.py:2443",
                  "freshness_line": "src/core/models/enhanced_predictor.py:2448",
                  "ab_status": "paused", "ab_file_mtime": "2026-10-06",
                  "artifact_mtime": "2026-09-08", "age_days": 50}},

    {"source": "evaluation_feedback_weights", "available": true,
     "weights": {"stacking": 0.24, "hmm": 0.08, "copula": 0.08,
                 "bsts": 0.18, "mamba": 0.22, "itransformer": 0.2},
     "adopted": false, "reject_reason": "COMPETING_SOURCE_LOSE_TO_STRATEGY",
     "evidence": {"producer": "models/evaluation_feedback.json",
                  "reader_line": "src/app/auto_scheduler_v8.py:4934-4936",
                  "reader_path": "main_chain_contract",
                  "note": "D8：与 strategy_weights 数值不同（.24/.18/.22 vs .2933/.1533/.1867）且无仲裁；当前仅进 strategy_report→SuperLearningCoordinator 契约观测，不进 p_fused"}}
  ],
  "delta_attribution": [],
  "a2_invariant": {"silent_bypass": false,
                   "mutate_sources": ["regret", "experience_replay"],
                   "unmapped_sources": [],
                   "applied_count": 2, "discarded_count": 2},
  "ledger_error": null
}
```

### 3.4 `logs/artifact_consumption_registry.json` Schema

| 字段 | 类型 | 说明 |
|---|---|---|
| `schema` | const | `"artifact_consumption_registry.v1"` |
| `generated_at` | str | ISO8601 +08:00 |
| `cycle` | str | `YYYY-MM-DD` |
| `generator` | const | `"src/core/fusion/artifact_registry.py::emit"` |
| `hook` | const | `"src/app/auto_scheduler_v8.py:4798 task_learning_contract"` |
| `summary` | object | `{total, REAL_APPLIED, SHADOW, UNCONSUMED, MISREPORTED, silent_bypass}` |
| `artifacts[]` | array | 见下 |

**`artifacts[]` 单条字段（PRD P0-3 要求的 6 字段全部包含）**

| 字段 | 类型 | 说明 |
|---|---|---|
| `artifact` | str | 相对路径 |
| `producer_file` | str | 产出方文件 |
| `producer_line` | int | 产出方行号 |
| `producer_symbol` | str | 产出方符号 |
| `consumer_file` | str\|null | 消费方文件（**无则显式 null**） |
| `consumer_line` | int\|null | 消费方行号 |
| `consumed_at_fusion_point` | bool | 是否到达**融合决策点**（`p_fused :3036`），而非"是否被某处读过" |
| `consumed_as` | str\|null | `candidate_shadow` / `candidate_applied` / null |
| `reported_status` | str | 既有报告/OC 中的声明 |
| `truth_status` | enum | `REAL_APPLIED` / `SHADOW` / `UNCONSUMED` / `SOURCE_MISMATCH` |
| **`cause`** | **array[enum]** | **断点成因四值，支持多值**（见下表）。已打通则为 `[]` |
| **`reader_path`** | **enum\|null** | **读取点所属链路五值**（见下表）。决定"能否影响 `p_fused`" |
| **`blocked_at`** | str\|null | 运行时拦截点 `file:line`（`conditional_blocked` 必填） |
| **`neutralized_by`** | str\|null | 被哪把锁中和（如 `CONTRACT_LOCK@auto_scheduler_v8.py:1963-1966`） |
| `misreported` | bool | `reported_status` 与 `truth_status` 不一致 |
| `mtime` / `exists` | str / bool | 产物新鲜度证据 |

**`cause` 四值枚举（断点成因分类法，全仓统一术语）**

| 值 | 定义 | 修复方向 | 本系统实例 |
|---|---|---|---|
| `no_reader` | 全仓零读取点 | 需**新增消费者** | `weight_set_recommendation.json`、`logs/oc_learning_artifacts_history.jsonl`、`logs/learning_artifact_commit.json` |
| `unreachable_code` | 有读取代码，但被前置 `return` / 短路**永久跳过** | 改短路逻辑；**契约锁本身正确，不可删**（R1） | `best_feature_config.json` 的 `auto_scheduler_v8.py:1994`（死区 `:1968-2102`） |
| `conditional_blocked` | 有读取代码，被**运行时条件**拦截 | 满足条件或改默认值（须过门，不得为"在动"而动） | `applied_strategy_weights`（`:2443` A/B paused + `:2448` 720h）、`regime_state`（`:2419`，IID + `apply_custom_weights=false`）、OC 写回（`oc_control.py:140/:640`） |
| **`silent_discard`** | **计算真实发生、日志打印「已应用」，但结果无人消费** | **需改变装配顺序或删除该通道**；本设计的**首要根除目标** | **regret `:2405` / ERP `:2481` → 唯一读点 `:4146` 永不执行** |

**`reader_path` 五值枚举（「有 reader ≠ 已生效」的判定维度）**

| 值 | 定义 | 能否影响 `p_fused` |
|---|---|---|
| `main_chain_predict` | 读取点在 `predict()` / 融合装配链内 | ✅ 能 |
| `main_chain_contract` | 在主链但只喂学习契约（SuperLearningCoordinator）→ 训练决策 | ❌ 不能（不影响当轮权重） |
| `report_fallback` | 在 `analyze_and_send()` 报告/邮件 + 即时推理兜底 | ❌ 不能 |
| `shadow` | 影子路径，明确不进生产 | ❌ 不能 |
| `offline_tool` | `src/tools/`、`scripts/` 离线工具 | ❌ 不能 |

> `truth_status` 判定**升级**：仅当 `reader_path == "main_chain_predict"` 且 `consumed_at_fusion_point == true` 且 `adopted == true` 时才可判 `REAL_APPLIED`；`reader_path ∈ {main_chain_contract, report_fallback, shadow, offline_tool}` 一律不得判为已生效。

**A 类 5 产物终态（定义见 `scripts/learning_artifact_observatory.py:57-63`，三方已一致）**

| 产物 | 写入方 | 读取方 | `reader_path` | `cause` | 状态 |
|---|---|---|---|---|---|
| `models/best_hyperparams.json` | `hyperparam_tuner.py:41` | `auto_scheduler_v8.py:2999` | `main_chain_predict` | `[]` | ✅ 真消费 |
| `models/data_version.json` | `collector.py:157` | `auto_scheduler_v8.py:4824`、`cycle_invariants.py:54` | `main_chain_predict` | `[]` | ✅ 真消费 |
| `models/strategy_combo_weights.json` | `strategy_adaptor.py:34` | `knowledge_graph.py:253` | `offline_tool` | `[]`（有 reader） | ⚠️ 读但**不进融合** |
| `models/weight_set_recommendation.json` | `weight_set_evaluator.py:41/300` | **无** | null | `["no_reader"]` | ❌ 零消费 |
| `models/best_feature_config.json` | `_save_feature_config:2109-2112`（活跃） | 主链 `:1994` **死**；兜底 `analyze_and_send.py:463` | `report_fallback`（兜底） | `["unreachable_code", "conditional_blocked"]` | ❌ **双成因** |

⇒ A 类 **零消费 2/5**。P0-3 预检校验应断言「A 类产物 `reader_path == main_chain_predict` 且真生效率 100%」，当前为 **2/5，未达标，如实记录不放宽**。

**示例（P0 收口后，首批 6 个产物）**

```json
{
  "schema": "artifact_consumption_registry.v1",
  "generated_at": "2026-10-28T01:50:00+08:00",
  "cycle": "2026-10-28",
  "generator": "src/core/fusion/artifact_registry.py::emit",
  "hook": "src/app/auto_scheduler_v8.py:4798 task_learning_contract",
  "summary": {"total": 7, "REAL_APPLIED": 0, "SHADOW": 1,
              "UNCONSUMED": 6, "MISREPORTED": 2, "silent_bypass": 0,
              "a_class_total": 5, "a_class_effective": 2},
  "artifacts": [
    {"artifact": "models/weight_set_recommendation.json",
     "producer_file": "src/core/evaluation/weight_set_evaluator.py",
     "producer_line": 41, "producer_symbol": "RECOMMENDATION_PATH",
     "consumer_file": "src/core/fusion/weight_arbiter.py",
     "consumer_line": null, "consumer_symbol": "rebuild_weight_set",
     "consumed_at_fusion_point": true, "consumed_as": "candidate_shadow",
     "reported_status": "UNCONSUMED(PRD §2.3 全仓零消费方)",
     "truth_status": "SHADOW", "misreported": false,
     "cause": [], "reader_path": "main_chain_predict",
     "blocked_at": null, "neutralized_by": null,
     "exists": true, "mtime": "2026-10-19T06:25:06+08:00"},

    {"artifact": "logs/feature_policy.json",
     "producer_file": "src/core/self_learning.py",
     "producer_line": 4875, "producer_symbol": "apply_suggestion.feature_action",
     "consumer_file": null, "consumer_line": null, "consumer_symbol": null,
     "consumed_at_fusion_point": false, "consumed_as": null,
     "reported_status": "REAL(原 docstring 称 engineer.extract_all_features 读取应用)",
     "truth_status": "UNCONSUMED", "misreported": true,
     "cause": ["no_reader"], "reader_path": null,
     "blocked_at": null, "neutralized_by": null,
     "exists": false, "mtime": null,
     "note": "文件根本不存在 —— 该通道从未触发过，谎报程度高于 PRD §2.3 描述（见 §8 E-4）"},

    {"artifact": "logs/applied_strategy_weights.json",
     "producer_file": "src/core/self_learning.py", "producer_line": 4862,
     "producer_symbol": "apply_suggestion.ensemble_weights",
     "consumer_file": "src/core/models/enhanced_predictor.py",
     "consumer_line": 2443, "consumer_symbol": "_apply_dynamic_weights_if_enabled",
     "consumed_at_fusion_point": false, "consumed_as": null,
     "reported_status": "REAL(default OFF: phase2 A/B not RUNNING)",
     "truth_status": "UNCONSUMED", "misreported": false,
     "cause": ["conditional_blocked"], "reader_path": "main_chain_predict",
     "blocked_at": "src/core/models/enhanced_predictor.py:2443,2448",
     "neutralized_by": null,
     "exists": true, "mtime": "2026-09-08",
     "note": "双死锁：:2443 A/B paused + :2448 30 天新鲜度（age=50d）。P0 起由仲裁层统一管理（Q5 建议 c）"},

    {"artifact": "logs/oc_promotion_ledger.jsonl",
     "producer_file": "src/core/observability/oc_control.py",
     "producer_line": 637, "producer_symbol": "_write_back_actuator",
     "consumer_file": null, "consumer_line": null, "consumer_symbol": null,
     "consumed_at_fusion_point": false, "consumed_as": null,
     "reported_status": "REAL(写回台账)",
     "truth_status": "UNCONSUMED", "misreported": false,
     "cause": ["conditional_blocked"], "reader_path": "shadow",
     "blocked_at": "src/core/observability/oc_control.py:640",
     "neutralized_by": "OC_APPLY_ENABLED=False@oc_control.py:140",
     "exists": false, "mtime": null,
     "note": "执行层硬闸 :640 if not OC_APPLY_ENABLED，:140 恒 False ⇒ 结构性零落地"},

    {"artifact": "logs/oc_decisions/learning_writeback_ledger.jsonl",
     "producer_file": "src/core/observability/oc_learning_writeback.py",
     "producer_line": 51, "producer_symbol": "LEDGER_REL",
     "consumer_file": null, "consumer_line": null, "consumer_symbol": null,
     "consumed_at_fusion_point": false, "consumed_as": null,
     "reported_status": "REAL(写回台账)",
     "truth_status": "UNCONSUMED", "misreported": false,
     "cause": ["conditional_blocked"], "reader_path": "shadow",
     "blocked_at": "src/core/observability/oc_learning_writeback.py:78",
     "neutralized_by": "LEARNING_WRITEBACK_ACTUATORS=∅@oc_learning_writeback.py:41",
     "exists": false, "mtime": null,
     "note": ":41 白名单空集 + :74-86 landable() 四重锁"},

    {"artifact": "models/strategy_combo_weights.json",
     "producer_file": "src/core/adaptive/strategy_adaptor.py",
     "producer_line": 34, "producer_symbol": "STRATEGY_COMBO_PATH",
     "consumer_file": "src/core/knowledge_graph.py", "consumer_line": 253,
     "consumer_symbol": null,
     "consumed_at_fusion_point": false, "consumed_as": null,
     "reported_status": "REAL", "truth_status": "UNCONSUMED",
     "misreported": false, "exists": true, "mtime": null,
     "cause": [], "reader_path": "offline_tool",
     "blocked_at": null, "neutralized_by": null,
     "note": "有 reader 但 reader_path=offline_tool ⇒ 不进融合（D9）"},

    {"artifact": "models/best_feature_config.json",
     "producer_file": "src/app/auto_scheduler_v8.py",
     "producer_line": 2111, "producer_symbol": "_save_feature_config",
     "consumer_file": "src/app/auto_scheduler_v8.py",
     "consumer_line": 1994, "consumer_symbol": "_get_best_feature_config",
     "consumed_at_fusion_point": false, "consumed_as": null,
     "reported_status": "REAL(主链读取)",
     "truth_status": "UNCONSUMED", "misreported": true,
     "cause": ["unreachable_code", "conditional_blocked"],
     "reader_path": "report_fallback",
     "blocked_at": "src/app/auto_scheduler_v8.py:1963-1966",
     "neutralized_by": "CONTRACT_LOCK@src/app/auto_scheduler_v8.py:1963-1966",
     "exists": true, "mtime": "2026-10-28T00:40:48+08:00",
     "note": "B17：写入方 _save_feature_config:2109-2112 活跃（每轮刷新），但主链读点 :1994 因契约锁短路永不可达 ⇒ 死区 :1968-2102。另有兜底 reader analyze_and_send.py:463（if not use_feature_version: 分支，本轮 0 次触发）。契约锁不可删（R1），修复方向为产出侧留痕（§7.5）"}
  ]
}
```

### 3.5 `config/fusion_arbitration.json`（默认即 fail-closed / 位等价）

```json
{
  "schema": "fusion_arbitration.v1",
  "enabled": true,
  "mode": "strategy_override",
  "note": "enabled=false ⇒ 走 _legacy_resolve_fusion_weights（原 :3006-3033 if/elif 逐字保留），构成 A9 代码级回滚。mode 三值：strategy_override(默认,位等价) / learned_delta / arbitrated。",
  "collect_dynamic_shadow": false,
  "candidate_sources": {
    "explicit_model_weights": true,
    "strategy_weights": true,
    "rl_weights": true,
    "dynamic_weights": true,
    "weight_set_recommendation": true,
    "applied_strategy_weights": true
  },
  "weight_set": {
    "apply": false,
    "path": "models/weight_set_recommendation.json",
    "q_threshold": 0.05,
    "perm_threshold": 0.01,
    "perm_is_hard_gate": false,
    "stable_windows_required": 2,
    "freshness_limit_hours": 720,
    "refresh_each_cycle": true,
    "preferred_scheme": "best_by_nll"
  },
  "bounds": {
    "w_min_floor": 0.02,
    "max_abs_delta": 0.05,
    "max_linf_delta": 0.10
  },
  "arbitrated_scoring": {
    "w_q": 0.5, "w_stab": 0.3, "w_fresh": 0.2, "min_score_margin": 0.15
  },
  "ledger": {
    "enabled": true,
    "dir": "logs",
    "filename_template": "fusion_weight_arbitration_{cycle}.jsonl",
    "fsync": true
  },
  "artifact_registry": {
    "enabled": true,
    "out": "logs/artifact_consumption_registry.json"
  }
}
```

> **A7 保障**：本配置**不含**任何统计门限的放宽项；`q_threshold=0.05` 与 `config/scheduler_config_v8.json:65`、`src/core/self_learn_guidance/constants.py` 的 `FDR_ALPHA=0.05` 同值；`perm_threshold=0.01` 与 `config/scheduler_config_v8.json:66` 同值。门限 diff = 0。

---

## 4. 程序调用流程

### 4.1 主时序：`predict()` 内 候选收集 → 仲裁 → 融合 → 留痕

```mermaid
sequenceDiagram
    autonumber
    participant Sched as auto_scheduler_v8.py<br/>主链
    participant Pred as EnhancedPredictor<br/>enhanced_predictor.py
    participant DW as _apply_dynamic_weights_if_enabled<br/>:2375
    participant Ledger as ArbitrationLedger<br/>src/core/fusion/ledger.py
    participant Arb as FusionWeightArbiter<br/>src/core/fusion/weight_arbiter.py
    participant WSE as weight_set_evaluator<br/>:128 default_schemes
    participant FS as logs/fusion_weight_arbitration_<cycle>.jsonl

    Sched->>Pred: predict() :2611
    Pred->>DW: _apply_dynamic_weights_if_enabled() :2628
    Note over DW: 1) regret :2398-2405<br/>2) regime :2412-2422<br/>3) applied_strategy_weights :2434-2452<br/>4) experience_replay :2465-2481
    DW->>Ledger: _note_weight_mutation("regret", before, after) 【新增·M3 @ :2405】
    DW->>Ledger: _note_weight_mutation("experience_replay", before, after) 【新增·M3 @ :2481】
    Note over DW,Ledger: 仅记录 delta_linf，零数值改动。<br/>regime 分支 10-27 未生效：<br/>regime_state.json apply_custom_weights=false

    loop 每个位置 pos ∈ {wan,qian,bai,shi,ge}
        Pred->>Pred: predict_position(pos) :2784 → 调用点 :3477
        Note over Pred: 逐模型推理 + 校准 :2980-3004

        rect rgb(240,248,255)
        Note over Pred,Arb: ▼ 原位替换 :3006-3033（四选一 if/elif → 单点仲裁）
        Pred->>Pred: _resolve_fusion_weights(ctx) 【新增·M2】
        alt enabled == false （A9 回滚位）
            Pred->>Pred: _legacy_resolve_fusion_weights(ctx)<br/>原 :3006-3033 逐字保留
        else enabled == true
            Pred->>Arb: collect_candidates(ctx)
            Arb->>Arb: ① explicit_model_weights（arg 非 None?）
            Arb->>Arb: ② strategy_weights（self._strategy_weights @ :3010）
            Arb->>Arb: ③ rl_weights（is_rl_experimental_enabled @ :3019）
            Arb-->>Arb: ④ dynamic_weights：mode==strategy_override 且<br/>collect_dynamic_shadow=false ⇒ 不调用 :4081<br/>（避免写 self._prev_weights @ :4170 · D2）
            Arb->>WSE: ⑤ rebuild_weight_set(anchor, scheme) 复用 :128
            WSE-->>Arb: weights dict（drop_* 会置 0 · D5）
            Arb->>Arb: gate_weight_set() 双门<br/>q<0.05 ∧ stable_windows>=2 ∧ freshness<720h ∧ apply=true
            Arb->>Arb: ⑥ applied_strategy_weights ⇒ DEADLOCK_AB_PAUSED
            Arb->>Arb: ⑦ evaluation_feedback_weights（D8 · :4934-4936，默认判负）
            Arb-->>Pred: candidates[7]（恒 7 条，零缺条 · A1）

            Pred->>Arb: arbitrate(candidates)
            Arb->>Arb: mode=strategy_override ⇒ identity passthrough（R-N1，禁止再归一化 · D1）
            Arb->>Arb: R-N2..R-N5 硬契约校验<br/>sum≈1 / min>=0.02 / |Δ|inf<=0.10
            alt 校验失败
                Arb-->>Pred: fail-closed 回退锚 + reject_reason 非空（绝不抛异常）
            end
            Arb-->>Pred: ArbitrationDecision(final_weights, adopted[], rejected[])

            Pred->>Ledger: append(decision.to_ledger_record(cycle, period, pos, mutations))
            Ledger->>FS: 追加写 + flush + os.fsync（对齐 oc_control.py:661-667）
        end
        end

        Pred->>Pred: p_fused = Σ w_i · p_i  【:3036-3043 · 零改动】
        Pred->>Pred: _compute_temperature :3046→:4208
        Pred->>Pred: _top_k_voting :3059→:4213
        Pred->>Pred: 混合系数 :3096-3099（voting .35/.65）
        Pred->>Pred: 反饥饿校正 :3145-3149（constants.py:19-20）
        Pred->>Pred: pos_result["weights_used"] :3325-3332
    end

    Pred-->>Sched: predictions{pos: {top_k, weights_used, ...}}
    Sched->>Sched: 写 logs/final_prediction.json / pre_sale_prediction.json

    Note over Sched,FS: ▼ 主链末端统一评估点（config:287-289 learning_contract）
    Sched->>Sched: task_learning_contract :4798 【M6 追加两步】
    Sched->>WSE: ① 刷新 weight_set_recommendation（P0-4 产出侧）
    Sched->>Sched: ② artifact_registry.emit() → logs/artifact_consumption_registry.json
```

### 4.2 验收对拍时序（A3 位等价 + A2 静默旁路，离线脚本，非 pytest）

```mermaid
sequenceDiagram
    autonumber
    participant V as scripts/verify_fusion_arbitration_parity.py
    participant Base as 基线 logs/final_prediction.json<br/>（10-27, 5 位置）
    participant Led as logs/fusion_weight_arbitration_<cycle>.jsonl
    participant Reg as logs/artifact_consumption_registry.json

    V->>Base: 读 weights_used（strategy 权重向量）
    V->>Led: 读本周期全部条目
    V->>V: A1：条目数 == 5 位置 × 融合次数？每条目 candidates 长度 == 6？
    V->>V: A3：对每位置 |final_weights - 基线| == 0（逐位，非 np.isclose）
    V->>V: A3：bit_identical_to_anchor 全 true？mode 全 strategy_override？
    V->>V: A2：对每条目每 mutation，核对 adopted XOR reject_reason≠null
    V->>V: A2：silent_bypass_count == 0
    V->>Reg: 读 truth_status
    V->>V: A5：misreported 条目数 == 0
    V->>V: A6：weight_set_recommendation 候选存在且 gate.verdict 非空
    V->>V: A7：门限与 config:65/66 + self_learn_guidance.constants 比对，diff == 0
    V-->>V: 打印 PASS/FAIL 明细 + 退出码（0=通过）
```

---

## 5. 任务列表（按依赖顺序，5 个任务）

> **通用约束（每任务适用）**
> - 所有改动**下一周期 22:00 生效**，禁止当日热改生产主路径不变量；
> - 不得破坏 L1 guard 60s / L2 sentinel 5min / L3 22:00 三层自愈；
> - 禁止引入 TensorFlow / torch；git 仅本地提交、不推远端；
> - 每个任务收口前自跑其「自验」小节，**不启动主链、不跑训练**。

### T01 · 基础设施与仲裁层内核（P0-1 Core）

| 项 | 内容 |
|---|---|
| **优先级** | P0 |
| **依赖** | 无 |
| **新增文件** | `src/core/fusion/__init__.py`（N1）、`src/core/fusion/weight_arbiter.py`（N2）、`src/core/fusion/ledger.py`（N3）、`config/fusion_arbitration.json`（N5） |
| **做什么** | ① 定义 `ArbitrationConfig` / `FusionCandidate` / `RejectedCandidate` / `ArbitrationDecision` / `FusionContext`（§3.1）；② 实现 `collect_candidates()`（恒返回 6 条候选，fail-open）；③ 实现 `arbitrate()` 三模式 + R-N1..R-N5；④ 实现 `ArbitrationLedger`（追加写 + fsync + `note_weight_mutation`）；⑤ 写 config 默认文件（**默认值即 fail-closed**） |
| **关键纪律** | `strategy_override` 必须 identity passthrough（R-N1）；`collect_dynamic_shadow=false` 时**绝不调用** `_get_dynamic_weights`（D2）；Core 内**零 IO**（除 Ledger），便于离线复算 |
| **不做** | 不碰 `enhanced_predictor.py`；不碰 OC；不读 `weight_set_recommendation.json` 真实文件（T05 接线，本任务只留纯函数 `rebuild_weight_set(anchor, scheme)` 与 `gate_weight_set(rec, candidate, cfg)` 的**签名与纯逻辑**，入参靠 dict 注入） |
| **自验** | ① `python -c "import src.core.fusion.weight_arbiter"` 导入零副作用；② 构造 dict 直接调 `gate_weight_set()`，喂入实测值（`q=0.041979, perm_p=0.013993, stable_windows=0, apply=false`）断言 `verdict=="SHADOW"` 且 `failed_gates` 含 `apply_switch`；③ `rebuild_weight_set` 对 `drop_itransformer` 断言 `weights["itransformer"]==0.0` 且其余和 ==1；④ 断言 `ArbitrationConfig.default().mode == "strategy_override" and .enabled is False` |

### T02 · 融合点接入 + 位等价 + A2 勾稽（P0-1 Adapter）

| 项 | 内容 |
|---|---|
| **优先级** | P0 |
| **依赖** | T01 |
| **修改文件** | `src/core/models/enhanced_predictor.py` |
| **做什么** | ① 把 `:3006-3033` 的 `if/elif` 体**原样剪切**为 `_legacy_resolve_fusion_weights()`（一字不改，含 `:3008-3009` 的 `/(sum+1e-12)`、`:3031-3034` 的 `/sum()`）；② 原位改为 `weights, _dec = self._resolve_fusion_weights(ctx)`；③ 新增 `_resolve_fusion_weights()`：读 config → `enabled=false` 走 legacy → 否则调 T01 Core → 写台账 → 异常 `except Exception` fail-closed 走 legacy 并记 `ledger_error`；④ **【R3 硬条款】** 在 `:2405`、`:2422`、`:2452`、`:2481` 各插 **2 行**：`_note_weight_mutation(...)` + `log_discarded(source, bypassed_by, w)`（**在赋值之后，不改赋值语句**）；⑤ 被契约锁中和的结论打 `NEUTRALIZED_BY_CONTRACT_LOCK`（铁律 1） |
| **硬约束** | `:3036-3043`（`p_fused`）**一个字符不动**；`:3325-3332`（`weights_used` 落盘）不动；`:3096-3099` / `:4208` / `:4243-4257` 不动（属 P1-2） |
| **自验** | ① `grep -n "p_fused = ("` 确认行号仍为 `:3036`，上下文逐字未变；② 离线构造 FakePredictor，注入 `final_prediction.json` 的 10-27 策略权重 `{stacking .2933, hmm .08, copula .08, bsts .1533, mamba .1867, itransformer .2067}` 作为 `_strategy_weights`，断言 `_resolve_fusion_weights` 返回对象满足 `np.array_equal(out, strategy_weights)`（**逐位**，不用 `allclose`）且 `bit_identical_to_anchor=true`；③ 断言关闭 `enabled` 后走 legacy 且结果与开启时**同一对象**（`np.array_equal`）；④ 断言台账 5 位置 × 1 次 = 5 条，`candidates` 长度恒 **7**；⑤ **【R3】** 断言 `a2_invariant.applied_count == discarded_count`（差=0），且日志中 `[FUSION-ARB] DISCARDED` 条数 == 「应用…权重」INFO 条数 |

### T03 · OC 观测去失真 + 源一致性自检（P0-2）

| 项 | 内容 |
|---|---|
| **优先级** | P0 |
| **依赖** | 无（可与 T01/T02 并行） |
| **修改文件** | `src/core/observability/oc_control.py` |
| **做什么** | ① `:70` regret verdict 改由 `_read_json_config(cfg, "prediction_enhancements")` 读 `config/scheduler_config_v8.json:53 regret_apply` 真值生成（**不得再出现硬编码 `false`**）；② `:88` regime verdict 同法读 `:54 regime_apply`；③ `:83` 观测路径改 `logs / "regime_state.json"`（对齐 `src/core/adaptive/regime_router.py:30 STATE_PATH` 与 `enhanced_predictor.py:2418`）；④ 新增 `_source_consistency(findings, cfg)`：对每个 finding 产出 `{observed_path, production_path, consistent, source_of_truth}`，不一致 ⇒ `verdict="SOURCE_MISMATCH"` 并计入 `builder.gates["source_consistency"]`；⑤ 三个门控重检脚本 `exit=None (skipped)` 显式标注 skip 理由 |
| **硬约束** | **OC 保持只读**，零生产数值影响；不修改 `OC_APPLY_ENABLED`（`:140`）与 `_write_back_actuator` 硬闸（`:640`） |
| **自验** | ① 断言 `findings["regret"]["verdict"]` 中**不含** `"false"` 字面（配置 `regret_apply=true`）；② 断言 `findings["regime"]["path"]` endswith `logs/regime_state.json`；③ 断言 `source_consistency` 覆盖 `experience_replay/regret/ensemble_weights/regime/orientation_head` 全部 5 键，覆盖率 100%；④ 修复后 `SOURCE_MISMATCH` 计数 == 0 |

### T04 · 学习产物消费台账 + 谎报清零（P0-3）

| 项 | 内容 |
|---|---|
| **优先级** | P0 |
| **依赖** | T01（复用 `ORDER` 常量、日志前缀、fail-closed 约定） |
| **新增/修改** | 新增 `src/core/fusion/artifact_registry.py`（N4）；修改 `src/app/auto_scheduler_v8.py:4798 task_learning_contract` 末尾追加 `artifact_registry.emit()`；修改 `src/core/self_learning.py:4875-4879` docstring |
| **做什么** | ① 登记首批 **7 个**产物（§3.4 示例，含 B17 `best_feature_config.json`）；② 实现 `cause` 四值（**多值**）+ `reader_path` 五值 + `neutralized_by` 字段与 `truth_status` 判定；③ 用 `src/core/utils/atomic_io.py::atomic_write_json` 原子写 `logs/artifact_consumption_registry.json`；④ 更正 `self_learning.py:4875-4879` 的表述：删除"engineer.extract_all_features 读取应用"，改为「**当前无任何读方；本通道自建成以来从未产出文件；落地需先接入 P1-5**」；⑤ **B17 双成因标注**：`cause=["unreachable_code","conditional_blocked"]`、`neutralized_by="CONTRACT_LOCK@auto_scheduler_v8.py:1963-1966"`，**不得试图解锁** |
| **硬约束** | 台账是**观测产物**，不改任何生产读方；`consumer_file` 判定必须可用 `grep` 交叉验证，**不得凭印象填写**；`truth_status` 只有在 `reader_path=="main_chain_predict"` 且真生效时才可判 `REAL_APPLIED`（D9） |
| **自验** | ① 断言 `summary.total == 7`、`a_class_total == 5`；② 对每条 `consumer_file != null` 的条目，用 grep 在对应 `consumer_file` 中确认 artifact 名出现（交叉验证）；③ 断言 `misreported` 修正后 == 0（修正 docstring 并把 `reported_status` 对齐 truth）；④ 断言 `logs/feature_policy.json` 条目 `exists=false` 且 `truth_status="UNCONSUMED"`；⑤ 断言 `best_feature_config.json` 的 `cause` 含 `unreachable_code` 且 `neutralized_by` 非空；⑥ **如实记录**：`a_class_effective == 2`（目标 5，当前未达标，**不放宽判定口径**） |

### T05 · weight_set_recommendation 影子接入 + 产出刷新（P0-4）

| 项 | 内容 |
|---|---|
| **优先级** | P0 |
| **依赖** | T01、T02 |
| **修改文件** | `src/core/fusion/weight_arbiter.py`（接线 `rebuild_weight_set` + `gate_weight_set` 到真实文件读取）；`src/app/auto_scheduler_v8.py:4798`（追加 `weight_set_evaluator` 刷新钩子） |
| **做什么** | ① 候选源接线：读 `models/weight_set_recommendation.json`（`src/core/evaluation/weight_set_evaluator.py:41`），按 `recommendation.best_by_nll`（实测评为 `drop_itransformer`）选 scheme，用 `weight_set_evaluator.py:128 default_schemes()` 以**锚权重**重建（D4）；② 双门判定（D6：q<0.05 硬门 ∧ stable_windows≥2 硬门；perm_p 仅记 evidence）；③ 护栏 R-N4：`drop_*` 重建后 `itransformer=0.0 < w_min_floor=0.02` ⇒ 即使 `apply=true` 也拒，记 `VIOLATES_MIN_WEIGHT_FLOOR`；④ 产出方刷新：在 `task_learning_contract` 末尾调用 `weight_set_evaluator` 既有 CLI 入口（`:321 main()`），保证 mtime <24h；⑤ 全部结论写入 T02 台账的 `candidates[source=weight_set_recommendation].gate` |
| **硬约束** | 默认 `weight_set.apply=false` ⇒ 恒 `SHADOW`，`weights_used` 与策略权重逐位相等（A3）；**不得**为让它 applied 而调低 `q_threshold` / `stable_windows_required` / `w_min_floor` |
| **自验** | ① 断言每周期台账含该候选且 `gate.verdict` 非空（A6 ≥1/周期）；② 默认下断言 `final_weights` 与策略权重 `np.array_equal`；③ 门控可复算：同一份 `weight_set_recommendation.json` 连调 `gate_weight_set` 两次，输出**完全相同**；④ 断言 `freshness_hours` 由文件 mtime 计算（当前 216h < 720h ⇒ `freshness_passed=true`），刷新后 mtime <24h |

### 5.1 任务—验收矩阵

| 验收项（PRD §6） | T01 | T02 | T03 | T04 | T05 |
|---|---|---|---|---|---|
| A1 融合权重可归因 | ● | ◎ | | | ○ |
| **A2 静默旁路清零** | ○ | ◎ | | ○ | |
| **A3 默认位等价** | ○ | ◎ | | | ○ |
| A4 OC 无失真 | | | ◎ | | |
| A5 谎报清零 | | | | ◎ | |
| A6 ≥1 条零消费产物被消费 | | ○ | | ○ | ◎ |
| A7 门控未放松 | ◎ | | | | ○ |
| A8 26/26 不劣化 | | ○ | ○ | ○ | ○ |
| A9 回滚可用 | ◎ | ◎ | ○ | ○ | ○ |
| A10 反向验收（诚实性） | | ○ | ○ | ◎ | ○ |

> ◎ 主责 ● 参与 ○ 需回归确认

---

## 6. 依赖包

| 类别 | 包 | 版本 | 用途 | 备注 |
|---|---|---|---|---|
| 既有 | `numpy` | 2.4.4（已装） | 权重向量运算 | **禁止升级/降级** |
| 既有 | `pandas` | 已装（`weight_set_evaluator.py:32`） | 仅 P0-4 产出方复用，本迭代不新增用途 | — |
| 标准库 | `json` / `os` / `time` / `pathlib` / `dataclasses` / `typing` | Python 3.12 内置 | 配置、台账、类型 | — |
| 内部 | `src/core/utils/atomic_io.py` | 既有 | 台账/注册表原子写 | 无新增 |
| 内部 | `src/core/evaluation/optimization_gate.py` | 既有（`bh_fdr` / `paired_permutation_test`） | **如需**复算 q 值 | **P0 阶段不调用**，T05 只读取产物中已算好的 `bh_q`，避免双源 |

**明确不引入**：TensorFlow / torch / scipy（numpy 2.4.4 兼容性与 7907MB 内存约束）、任何新第三方统计库、任何新 Web 框架。
> **A7 保障**：P0 阶段**不新增任何统计计算**，只读产物既有统计量 ⇒ 不存在"实现差异导致门限变化"的风险。

---

## 7. 共享知识 / 跨文件约定

### 7.1 命名与日志前缀

| 对象 | 约定 | 示例 |
|---|---|---|
| 日志前缀 | 一律方括号大写短标签 | `[FUSION-ARB]`、`[ARTIFACT-REG]`、`[OC-SRCCONS]` |
| 台账文件 | `logs/fusion_weight_arbitration_{cycle}.jsonl` | `logs/fusion_weight_arbitration_2026-10-28.jsonl` |
| 注册表文件 | `logs/artifact_consumption_registry.json` | — |
| 台账 `cycle` | `YYYY-MM-DD`，与 `logs/final_prediction.json` 的 cycle_date **同口径** | `2026-10-28` |
| 权重向量顺序 | 恒 `("stacking","hmm","copula","bsts","mamba","itransformer")` | 对齐 `:3325-3332` 与 `weight_set_evaluator.py:43` |
| 浮点落盘精度 | 统一 `round(x, 6)` | 与 `:882` `round(float(v), 5)` 不冲突（台账是审计口径，更精细） |
| 拒绝原因码 | 全大写下划线，`SCREAMING_SNAKE_CASE` | `MODE_STRATEGY_OVERRIDE_SHADOWS_DYNAMIC` |

### 7.2 开关命名规范：`PL5_*` 环境变量 vs config 键

| 层级 | 载体 | 用途 | 优先级 |
|---|---|---|---|
| L1（临时覆盖） | 环境变量 `PL5_FUSION_ARB_*` | 单周期实验、故障演练、回滚演练 | **最高** |
| L2（持久化默认） | `config/fusion_arbitration.json` 键 | 生产默认；改动需 22:00 下一周期生效 | 中 |
| L3（代码内建） | `ArbitrationConfig.default()` | **fail-closed 兜底**：`enabled=False, mode="strategy_override"` | 最低（仅在 L1/L2 均缺失时） |

**规则**：
1. **禁止**在 `src/` 中散落新的硬编码开关（既有 `OC_APPLY_ENABLED`（`oc_control.py:140`）、`LEARNING_WRITEBACK_ACTUATORS`（`oc_learning_writeback.py:41`）属既有设计，本迭代不动）。
2. 每个开关必须有**单一读点**，禁止同义双开关（本系统 `signal_gate.auto_apply` 缺键导致 `enhanced_predictor.py:3542` 恒 False 的教训）。
3. 环境变量解析统一用 `str(os.environ.get(k, "")).strip().lower() in ("1","true","on","yes")`（对齐 `oc_learning_writeback.py:82` 与 `analyze_and_send.py:1156` 的既有写法）。
4. 主环境变量：`PL5_FUSION_ARB_MODE` / `PL5_FUSION_ARB_ENABLED` / `PL5_FUSION_ARB_LEDGER`。

### 7.3 台账字段口径（跨 T02/T04/T05 统一）

| 口径 | 定义 |
|---|---|
| `available` vs `adopted` | `available` = 源能给出权重向量；`adopted` = 该向量进 `final_weights`。**二者可同时为 false，但 `reject_reason` 必须非 null** |
| `reject_reason` 非空的充要条件 | 该候选未进 `final_weights`。**这是 A2 的形式化基础** |
| `unavailable_reason` vs `reject_reason` | 前者=源本身不可用（客观）；后者=被仲裁器裁决掉（主观，含模式原因）。**两者至少有一个非 null** |
| `truth_status` 四级 | `REAL_APPLIED` > `SHADOW` > `SOURCE_MISMATCH` / `UNCONSUMED`。**禁止把 `SHADOW` 报成 `REAL`** |
| `silent_bypass` | 见 §1.5 勾稽等式。目标恒 0 |

### 7.4 失败与回滚纪律（R3）

1. **fail-closed 优先**：仲裁层任何异常 ⇒ 回退 `_legacy_resolve_fusion_weights` + 记 `ledger_error`，**绝不向 `predict()` 抛**（避免破坏 26/26 与三层自愈）。
2. **回滚三档**（A9，均不重训）：
   - 档 1（配置级）：`config/fusion_arbitration.json → enabled: false` ⇒ 下一周期走 legacy 分支；
   - 档 2（模式级）：`mode: "strategy_override"` ⇒ 仍走仲裁但位等价；
   - 档 3（文件级）：回滚 `enhanced_predictor.py` 改动文件 —— legacy 分支逐字保留，回滚后**位等价有代码级保证**。
3. **契约锁是天然回滚边界**：`src/app/auto_scheduler_v8.py:1962-1966` 禁止动态覆写特征配置。P0 任何任务**不得设计绕过通道**。
4. **诚实性优先（A10/R2）**：若某周期所有学习产物均未过门，台账与日报必须输出「本周期无学习落地，维持不变」，**禁止**输出"已应用/已优化"表述。i.i.d. 下长期 0 落地是**正确稳态**。

### 7.5 铁律三条（跨 P0-1 / P0-3 / P0-4 一律适用，写死不可协商）

#### 铁律 1 · R1 契约 171 列只叠加不弱化，**契约锁不可删**

`models/feature_versions/CONTRACT_LOCK.json` 存在（`locked: true`），其 `reason` 原文：

> 「P0修复: 禁止动态验证器改写生产特征契约, 防止 75<->785 列翻转导致预测回退均匀分布(预测变废)。锁定确定性特征配置(top_171_rfe + decorrelate), 训练/预测共用同一 feature_cols(171列)。」

**契约锁是唯一「正确地」拦住三类学习结论的闸门**，任何"打通学习闭环"的方案都**不得以移除或弱化它为代价**：

| # | 被拦对象 | 短路/中和位置 | 若删除的后果 |
|---|---|---|---|
| 1 | 特征选择 `feature_selection_method` | `src/core/features/engineer.py:2713` `if effective_select_top is not None and not _honor_locked:` → `:2719` 跳过 `_select_features`（10-28 留痕 **49 次**，`_select_features` 调用 **0 次**） | 特征列数 75↔785 翻转 ⇒ **「预测变废」事故** |
| 2 | `models/best_feature_config.json` 缓存读取 | 短路 `auto_scheduler_v8.py:1963-1966` ⇒ `:1968-2102` 死区 | 动态验证器覆写生产特征契约 |
| 3 | 动态特征验证（`:2040+`，在死区内） | 同上 | 同上 |

**修复方向是「产出侧留痕」而非「解锁」**：被契约锁中和的结论，仲裁层/台账必须打印 `NEUTRALIZED_BY_CONTRACT_LOCK`（**同级别日志**，含被哪把锁中和、`file:line`），使中和**可审计、可计数**，而不是让锁静默吞掉。
⇒ P0-1 仲裁层**不得**借机改特征选择；P0-3 台账对 `best_feature_config.json` 记 `neutralized_by` 而非试图打通。

#### 铁律 2 · 单写回点纪律

`src/core/observability/oc_control.py:625 _write_back_actuator`（docstring `:631` 自述「全仓**唯一写回点**」）+ 执行层硬闸 `:640 if not OC_APPLY_ENABLED`（`OC_APPLY_ENABLED=False` @ `:140`）。

- P0-3 / P0-4 若需新增写回，**必须走此点**，禁止另起通道（`oc_learning_writeback.py:118-120` 已示范正确姿势）。
- **本设计 P0 阶段不新增任何写回**：仲裁台账与消费台账是**审计产物**，不写任何生产状态；OC 保持只读（Q3 建议 a）。

#### 铁律 3 · 影子一律不碰 `p_final`

现有 4 类影子均遵守此纪律，P0-4 必须延续：

| 影子 | 位置 | 遵守方式 |
|---|---|---|
| O-99 归一化对照 | `enhanced_predictor.py:3120-3135` | 算 `_p_mix_norm` → 落 trace → `consistency_weight` 恒 0 → 注释明写「绝不写回 p_final / 不改 top_k / 不影响反饥饿与任何下游」 |
| window_winners_fusion | `config/scheduler_config_v8.json:70-72` `fusion_meta.enabled=false` | 纯影子，不覆盖 `final_prediction.json` |
| orientation_head | `oc_control.py:98` `SHADOW(double fail-closed: apply_weight=0)` | `apply_weight=0` |
| mc_uncertainty | — | 仅落元数据 |

⇒ P0-4 的 `weight_set_recommendation` 影子接入**只落 `fusion_trace` 与独立影子台账**，默认 `apply=false` 时 `final_weights` 与锚**逐位相等**。

### 7.6 「禁止无声丢弃」验收硬条款（R3，P0-1 首要目标）

> **条款**：任何学习产物写入 `self.weights` 后若被下游旁路，必须打印**与"已应用"同级别（INFO）的 `DISCARDED` 留痕**，含 `source` / `bypassed_by` / `file:line` / `ts`，使 `applied` 与 `discarded` 计数**可对账**。

**实证痛点**：10-28 周期日志中 **2466 条** `[dynamic_weights] 应用 regret 权重` 与 2466 条 `应用经验回放权重调整` INFO，**无一条标记 discarded/bypassed**。这正是两版审计报告同时误判为「已打通」的**直接原因** —— 日志主动显示"已应用"，实际零消费。

**落成三条可执行判据**：

| 判据 | 表达式 | 目标 |
|---|---|---|
| P-1（日志级） | `count("[dynamic_weights] 应用 .* 权重") == count("[FUSION-ARB] DISCARDED ...")` | 差 = 0 |
| P-2（台账级） | `a2_invariant.applied_count == a2_invariant.discarded_count` | 差 = 0 |
| P-3（勾稽级） | §1.5 等式：`∀ m ∈ mutations(e)`，`(adopted ∧ w==final) XOR (¬adopted ∧ reject_reason≠null)` | `silent_bypass_count = 0` |

⇒ 落地位置：`enhanced_predictor.py:2405` / `:2422` / `:2452` / `:2481`，每处**新增 2 行**（`_note_weight_mutation` + `log_discarded`），**零数值改动**。

---

## 8. 待明确事项（含对上游表述的勘误）

### 8.1 勘误（与 PRD / 主理人简报不一致处，已重新实证）

| # | 上游表述 | 实测（本轮核对） | 影响 |
|---|---|---|---|
| **E-1** | 「无有效选中策略，使用默认动态权重」在 `src/core/models/enhanced_predictor.py:2608` | 实际在 **`src/app/auto_scheduler_v8.py:2608`**。`enhanced_predictor.py:2608` 是另一函数的 `except Exception: return None`。**行号巧合相同，文件不同** | 结论不变（计数 0 ⇒ 策略分支从未回退），但引用必须改文件 |
| **E-2** | `_get_dynamic_weights` 位于 `:4146` | 定义于 **`src/core/models/enhanced_predictor.py:4081`**；`:4145-4147` 是其内部 `base_weights = self.weights...` 读点。上游"唯一读点 `:4146`"表述**正确**，但需补注定义行 | 设计引用改为 `定义 :4081 / 读点 :4145-4147` |
| **E-3** | 契约锁在 `auto_scheduler_v8.py:1962-1966` | 正确。**补注**：`load_contract_lock` 定义于 **`src/core/features/feature_version_manager.py:23`**，`auto_scheduler_v8.py:1962` 是调用点（`:61` import） | 无影响，引用更精确 |
| **E-4** | `logs/feature_policy.json` 「零读方」 | **文件根本不存在**（`ls` 确认）。即 `self_learning.py:4880-4919` 的 `feature_action` 分支**从未被触发过** | **谎报程度高于 PRD §2.3 描述**：不只是"写了没人读"，而是"连写都没写过，却对外宣称读取应用"。已纳入 T04 强制标注 `exists=false` |
| **E-5** | OC `:83` regime 路径错指 | 确认。补新证据：**10-27 周期 `logs/regime_state.json` 为 `regime=IID / apply_custom_weights=false`** ⇒ 即使路径修正，`:2419` 门槛也不通过，**regime 分支 10-27 同样零落地** | 支持 Q3(a)「先只读」建议：regime 通道当前连"可落地内容"都没有 |
| **E-6** | `weight_set_recommendation.json` 「含 8 个权重方案」 | 实测 **`candidates` 长度 = 9**：`drop_itransformer / cap_itransformer_0.1 / equal / shrink_uniform_0.5 / drop_copula / drop_bsts / drop_hmm / drop_mamba / drop_stacking` | 台账示例按 9 个写；差异可能是 10-19 刷新后新增 |
| **E-7** | `applied_strategy_weights` 双死锁 | 确认并补精确值：`logs/phase2_ab_experiment.json` `status=paused`，mtime **2026-10-06**；`logs/applied_strategy_weights.json` mtime **2026-09-08**，age=**50 天** > `:2448` 的 30 天 | 无影响，证据更精确 |

### 8.2 架构师新发现的问题（需 PM / 客户拍板）

| # | 问题 | 证据 | 建议 |
|---|---|---|---|
| **Q-A（阻塞 P0-4）** | **`weight_set_recommendation.json` 的 `candidates[]` 不含 `weights` 字段**，只有 scheme 名 + 统计量 | 实测 `candidates[0].keys()` 无 `weights` | 本设计已用「复用 `weight_set_evaluator.py:128 default_schemes()` 按 scheme 名重建」解决（D4），**无需改产出方 schema**。但需确认：**重建的 anchor 用策略权重还是 pkl 基线？** 建议用**策略权重**（与最终融合锚一致，delta 语义清晰），且**必须在台账记录 anchor_source** |
| **Q-B（数学性质）** | `drop_itransformer` 是 `best_by_nll`，但它把 `itransformer` 权重置 **0**（`weight_set_evaluator.py:122`），与 6 模型融合契约 + 反饥饿设计（常数 `:19-20`）直接冲突 | 同 D5 | 建议 R-N4 `w_min_floor=0.02` 为硬护栏（对齐 `:4166`），**任何 applied 权重不得把任一模型压到 0**。⇒ 在 i.i.d. 稳态下 `drop_*` 系列**结构上永不可 applied**，这是正确结果而非缺陷（R2） |
| **Q-C（门限口径，需客户确认）** | P0-4 双门若含置换硬门（`perm_p<0.01`），则 `drop_itransformer`（`perm_p=0.013993`）**数学上永远过不了**；PRD P0-4 原文只写「FDR-BH q<0.05 ∧ ≥2 滚动窗口同向增益」 | `models/weight_set_recommendation.json` 实测值 | 建议按 PRD 原文：**双门 = q<0.05 ∧ 稳定性≥2 窗口**；`perm_p` 只作 evidence 如实记录（D6）。**请客户确认此口径**，或明确"加置换硬门 ⇒ 该产物永久 SHADOW" |
| **Q-D（口径一致性）** | 9 个候选里 `bh_significant` 只有 3 个（`drop_itransformer` q=.0420、`cap_itransformer_0.1` q=.0360、`shrink_uniform_0.5` q=.0360），且**全部 `beats_uniform=false`**，产物自身结论即「没有任何权重方案越过均匀红线」 | `weight_set_recommendation.json:recommendation.conclusion` | 强烈支持 R2：这是 i.i.d. 稳态的**直接实证**。建议日报固定呈现该句，作为 A10「诚实报告」的样板 |
| **Q-E（稳定性门的数据来源未定）** | P0-4 要求「≥2 个滚动窗口同向增益」，但 `weight_set_recommendation.json` **只含全样本聚合统计量**（`n_records=335, periods=63`），**无任何按滚动窗口拆分的时间序列** | 实测 top keys 无 `windows` / `rolling` 字段 | 两条路：① P0 阶段 `stable_windows` 恒记 `0`（⇒ 恒 `stability_passed=false`，双门天然不过，符合 R3）；② P1 阶段扩展产出方，增加 `per_period_nll`（`SchemeResult.per_period_nll` 字段**已存在**，见 `weight_set_evaluator.py:64`，只是未落盘）。**建议 P0 走 ①（零风险），P1 走 ②** |
| **Q-F（范围）** | `config/scheduler_config_v8.json:70-72` `fusion_meta.enabled=false` 是另一条"多窗口融合"影子通道，与本次仲裁层**命名相近但语义不同** | config:70-73 | 明确：**P0 不触碰 `fusion_meta`**，避免与仲裁层混淆；建议在日报中把两者分开列示 |
| **Q-G（验收可操作性）** | A8 要求总耗时 ≤ 7878.9s×1.15，但 P0-4 要求「产出方每周期刷新」—— `weight_set_evaluator` 需重算 9 方案 × 335 记录的 NLL/Brier/置换检验（`:324 --n-perm 2000`） | `weight_set_evaluator.py:321-324` | 建议 P0 阶段刷新**挂主链末端且设时间盒**（如 ≤120s，超时非阻断并记 `ledger_error`），**不得**让刷新阻塞 22:00 交付。若实测超时，回退为「每 7 天刷新一次」并放宽 freshness 到 30 天（**这属于放宽新鲜度门，需客户批准**） |
| **Q-H（S1 完成判据）** | 按 Q4 建议的三阶段，S1 结束时应观察到什么？ | — | 建议：S1 以「**连续 ≥5 个周期** A2=0 / A3=0diff / A4 MISMATCH=0 / A5 谎报=0 / A6 ≥1 条」为放行 S2 的门槛；**不以任何命中率或"落地数"为门槛**（R2） |
| **Q-I（B17 修复策略）** | `best_feature_config.json` 主链读点 `:1994` 被契约锁短路（死区 `:1968-2102`），写入方 `:2109-2112` 却每轮活跃刷新。**是补旁路读取，还是显式降级留痕？** | `auto_scheduler_v8.py:1963-1966`；`CONTRACT_LOCK.json` reason 原文（§7.5 铁律 1）；10-28 日志「契约锁已锁定，返回锁定配置」3 次、「从缓存加载最佳特征配置」**0 次** | **强烈建议显式降级 + 留痕（`UNCONSUMED` + `neutralized_by`）**，**不补旁路**。理由：契约锁是 R1 的物理保障，为读一个缓存而开旁路 = 用「列翻转→预测变废」的尾部风险换一个非关键产物。若客户坚持补旁路，必须在 `:1962` **之前**插入**只读**、且**不得**写入 `feature_config` 的取值路径 |
| **Q-J（双权重仲裁优先级）** | D8：`evaluation_feedback.model_weights`（`.24/.18/.22`）与 `deep_strategy_optimization.fused_strategy.model_weights`（`.2933/.1533/.1867`）**数值不同且无仲裁**。P0-1 默认谁胜？ | `auto_scheduler_v8.py:4934-4936` vs `:2559`；两份文件实测值 | 建议**默认 `strategy_weights` 胜**（= 10-27 基线，A3 位等价），`evaluation_feedback` 记为独立候选 + `reject_reason=COMPETING_SOURCE_LOSE_TO_STRATEGY`。**P0 不改变胜者**，只把"竞争"变成可审计事实。是否反过来由客户在 `arbitrated` 模式下按证据决定 |
| **Q-K（`silent_discard` 通道是否退役）** | regret / ERP 两路在 `strategy_override` 下恒被旁路。长此以往，每周期 2466×2 条"已应用"日志 + 等量 DISCARDED 留痕，是否构成新的日志噪声？ | `:2405`/`:2481`；10-28 周期 2466 次 | 建议 **S1 保留通道 + 强制 DISCARDED 留痕**（可审计优先）；若连续 ≥5 周期确认零贡献且客户不再要求该通道，S2 再评估「退役并注销」（避免第四类静默）。**不得**在 S1 直接删除通道（会丢失可审计性） |
| **Q-L（A 类真生效率口径）** | P0-3 预检断言「A 类产物 reader 非空率 100%」—— 当前 A 类 5 个产物里 `main_chain_predict` 且真生效的只有 2 个（best_hyperparams / data_version） | `scripts/learning_artifact_observatory.py:57-63`；§3.4 A 类终态表 | 建议把口径**收紧为「`reader_path == main_chain_predict` 且真生效」**（D9），当前 **2/5**，如实记录为未达标。**不得**把 `strategy_combo_weights`（`offline_tool`）或 `best_feature_config`（`report_fallback`）算作已生效来凑数 |

---

## 9. Q1–Q5 已按 PM 建议方案设计的假设，与改选其他方案的差异

> 主理人指示：**不阻塞交付，按 PM 建议方案设计**。本节说明本设计对 Q1–Q5 的**已采用假设**及**若客户改选的差异**，便于客户拍板后低成本切换。

| # | 问题 | **本设计采用的假设（PM 建议）** | 若客户改选 **(a)/(b)** 的差异 | 切换成本 |
|---|---|---|---|---|
| **Q1** | 学习权重 vs 策略权重谁优先 | **(c) 新增仲裁层**：策略权重为锚，学习产物以有界 delta 叠加，冲突由仲裁器裁决并留痕 | (a) 策略优先=现状 ⇒ 无需仲裁层，但**静默旁路原样保留**，P0-1 整个失去意义；(b) 学习优先 ⇒ 风险对称（策略被旁路），且**违反 A3 默认位等价**，需重设基线 | 低：仅改 `config/fusion_arbitration.json → mode`。三模式**已全部实现**，切换=改一个键。**注意 (a) 不可取**：二选一只是把静默旁路换到另一侧 |
| **Q2** | 是否允许学习产物改 top_k / 温度 / 混合系数 / 投票秩权 / 反饥饿下限 | **先开放「连续、有界、可 clip」的参数**（温度 `:4208`、混合系数 `:3096-3099`、投票秩权 `:4243-4257`、反饥饿下限 `constants.py:19-20`），**`top_k` 单列单独批准** | (a) 只允许改 6 模型权重 ⇒ **P1-2 取消**，S2 范围缩小；(c) 含 top_k ⇒ 需额外批准，**且 top_k 改变输出集合规模**，会影响反饥饿与覆盖率口径，须独立回归 | 中：P0 **不触碰**这四类（属 P1-2）。本设计已预留 `bounds` 段与逐参数开关结构 |
| **Q3** | OC 是否升级为可写回治理层 | **(a) 维持只读 + 台账真实产出**，观察 ≥5 周期后按产物逐个放行 | (b)/(c) 需改 `oc_learning_writeback.py:41` 白名单 + `:74-86` 四重锁 ⇒ **触碰铁律 2 单写回点**，且需 SEA 预注册完成；(d) 全开 **不建议** | 高：P0 完全不动 OC 写回链。改选需新增 P1-4 任务并走独立批准 |
| **Q4** | 三阶段 vs 一次性 | **(b) 三阶段**：S1=P0（默认位等价、零行为变化）→ S2=P1 → S3=P2（触碰 R1，**须单独批准**） | (a) 一次性全量 ⇒ P2-1 触碰契约列，**违反 R1**，本设计**明确拒绝**在 S1 实现 | 低：本设计**仅覆盖 S1**。S2/S3 另立文档 |
| **Q5** | `applied_strategy_weights` 双死锁 | **(c) 换门**：并**入 Q1 仲裁层**统一管理，作为 7 路候选之一，状态恒 `DEADLOCK_AB_PAUSED`，不另设分支 | (a) 重启 A/B ⇒ 需 30 天样本外对照，**且违反 R3「不得为在动而动」**；(b) 退役注销 ⇒ 从台账移除，但丢失"存在但不生效"的可审计性 | 低：已作为候选源 6 入册。改 (a)/(b) 只改该候选的 `unavailable_reason` 与 `reject_reason` 文案 |

> **红线一致性**：无论客户如何改选，**R1（契约锁不可删）/ R2（不以命中率验收、不放宽门限）/ R3（默认不变 + 禁止无声丢弃）三条不参与选择**，均已在 §7.5–§7.6 写死。

---

## 10. 附：设计对三条红线的落实自检

| 红线 | P0 设计中的落实 |
|---|---|
| **R1 契约 171 列禁弱化** | P0 五个任务**零触碰** `feature_cols` / `engineer.py` / `auto_scheduler_v8.py:1962-1966`。仲裁层只影响 6 个融合权重标量。契约锁被登记为 A9 天然回滚边界 |
| **R2 i.i.d. 上限不可承诺** | 全部验收项为「可审计 / 可归因 / 可回滚 / 位等价」，**无任何命中率指标**；门限全部沿用既有值（A7 diff=0）；i.i.d. 稳态下"0 落地"被写为**预期**（Q-D / §7.4.4） |
| **R3 敌不动我不动** | 默认 `mode=strategy_override`（位等价）+ `weight_set.apply=false`（影子）+ OC 只读；`collect_dynamic_shadow=false` 避免副作用；任何"在动"需 显式配置 + 双门 + 台账；失败一律 fail-closed 回退 |

---

*文档结束 · 全部引用均为 file path + line number 实证；本设计阶段未修改任何生产代码、未执行 pytest / 主链 / 训练 / git / pip。*

---

## 11. 实施回执（S1 = T01–T05 已落地，2026-10-28 06:20–06:50）

> 本节为**实施后**追加，记录设计与实现之间的差异（E-8 / E-9）与实测数据。**未 commit、未 push**（红线）。

### 11.1 设计 → 实现对照

| 任务 | 交付物 | 自检 |
|---|---|---|
| T01 | `src/core/fusion/{__init__,weight_arbiter,ledger}.py` + `config/fusion_arbitration.json` | 5/5 |
| T02 | `enhanced_predictor.py:3006-3034` 逐字抽为 `_legacy_resolve_fusion_weights`；新增 `_resolve_fusion_weights`（Thin Adapter）、`_fusion_arb_config`、`_note_weight_mutation`（4 处采集钩子） | 12/12 |
| T03 | `oc_control.py`：`verdict` 改由配置真源派生（`_verdict_from_truth`）+ `_source_consistency`（`SOURCE_MISMATCH==0`）+ regime 路径修正 | 11/11 |
| T04 | `src/core/fusion/artifact_registry.py`（新）+ 挂钩 `task_learning_artifact_sweep` + `self_learning.py` 去假声明 | ✅ |
| T05 | `weight_set_recommendation` 影子接线（实例级缓存） | 8/8 |

常驻回归：`tests/test_fusion_arbitration.py`（**22 例**）。`scripts/pre_deploy_smoke.py` **6/6 通过**。

### 11.2 新增勘误 E-8：四分支归一化口径**各不相同**，位等价必须在「候选构造端」复现

设计中把「候选采集」当成纯粹的取值动作，实现时才发现原 `:3006-3034` 四个分支对权重做的归一化**互不相同**：

| 分支 | 原始归一化 | 若采集端透传原值 |
|---|---|---|
| explicit | `w / (w.sum() + 1e-12)` | 差 **~1e-13**（实测 `0.3 → 0.2999999999997`） |
| strategy | **不归一化** | 无差异 |
| rl | **不归一化** | 无差异 |
| dynamic | `w / w.sum()`（**无 eps**） | 差 ~1e-16～1e-13 |

**结论**：R-N1「身份透传、禁止再归一化」约束的是**仲裁阶段**，不豁免**候选构造阶段**。修正落在 `_c_explicit` / `_c_dynamic`。
**方法学教训**：位等价验收必须用 `np.array_equal`；`np.allclose` 会把这一类 1e-13 缺陷**全部漏掉**。另：dynamic 分支的测试向量**必须让 sum≠1**，否则 `/sum` 恰好是恒等变换，缺陷不可见。

### 11.3 新增勘误 E-9：`auto_feature_discoveries.json` 是第二个 `no_reader`

`self_learning.py:3760` 注释声称 `add_features` 的候选「来自 auto_feature_discoveries.json 中过三门的候选」。实测 `src/` 内**零读取点**——候选实际由调用方经 `source_metrics` 注入，文件本身无人读（且当前 `auto_feature_discovery=false`，文件也不存在）。
与 E-4（`feature_policy.json`）同型：**注释宣称的消费方不存在**。两者均已登记进 `artifact_registry`，长期显示 `no_reader`。

### 11.4 产物消费台账首次量化（`logs/learning_artifact_registry.json`）

```
n=11   consumed=2   blocked=5   shadow=1
```

| 产物 | effective | 断点 |
|---|---|---|
| `regret_weights` / `regime_state` / `experience_replay_policy` | BLOCKED | `conditional_blocked`（被 `strategy_override` 遮蔽） |
| `applied_strategy_weights` | BLOCKED | `conditional_blocked`（A/B `paused`） |
| `weight_set_recommendation` | SHADOW | —（T05 接线，刻意不应用） |
| `feature_policy` / `auto_feature_discoveries` | ABSENT | `no_reader` |
| `phase2_ab_experiment` / `fusion_policy` | CONSUMED | — |
| `evaluation_feedback` | REPORT_ONLY | —（与 strategy 竞争且落败） |
| `invalid_feature_mask` | ABSENT | —（有读者，`invalid_feature_detection=false` 空转） |

台账自带不变式 `declared_mismatch == []`（声明 `none` ⟺ 实测 0 读取点），**声明与实测不同向即自曝**——T05 接线时该不变式真实触发过一次，证明自检有效。

### 11.5 A2 勾稽链端到端取证（真实产物，台账重定向）

```
self.weights 被改写 2 次：regret Δ∞=0.0815、experience_replay Δ∞=0.0246
最终融合权重 = [0.2933, 0.08, 0.08, 0.1533, 0.1867, 0.2067]（仍是 strategy 锚）
dynamic_weights 候选 → reject = MODE_STRATEGY_OVERRIDE_SHADOWS_DYNAMIC
a2_invariant.silent_bypass = false      # 每次改写都有交代
```

这是**「算了却没用」第一次成为可审计事实**：不是靠人肉 grep 日志推断，而是台账里一行带原因的拒绝记录。

### 11.6 实施中修掉的三处自引入问题

1. **竞品权重源被误记成「不存在」**：`evaluation_feedback_weights` 因适配器未注入显示 `available=False`，把"存在但落败"读成"候选源没有"。已注入 ⇒ `available=True / reject=COMPETING_SOURCE_LOSE_TO_STRATEGY`。
2. **台账 fsync 会把影子做成负担**：`append(fsync=True)` 实测 **p50=16.7ms**，而 `predict()` 单周期被调用上百次 ⇒ 白烧 ~12s。改为**决策指纹去重**（同 `cycle/period/position/权重` 只落一行），顺带让「5 位置 × 1 条」严格成立。`weight_set` 读取改实例级缓存（原每 predict 一次 `json.loads`，1423 次 ≈157ms）。
3. **会让 22:45 审计门 GATE_BLOCK 的地雷**：20+ 处用例真实调用 `predict()`，台账默认写 `logs/` ⇒ 新增生产文件 ⇒ O-8 哨兵 `session.testsfailed += len(hard)` ⇒ pytest 非 0 ⇒ GATE_BLOCK（爆炸半径 ≈23h）。已加 `PL5_FUSION_LEDGER_DIR` 环境变量重定向 + `tests/conftest.py` 会话级默认指向临时目录，并固化为测试。

> 第 3 条值得单列：**任何新增生产写盘点的改动都必须先问「pytest 会不会碰它」**。O-8 哨兵的 hard 项是退出码级的，一次疏忽等于烧掉一个周期。

### 11.7 性能实测（避免「影子」变成负担）

| 项 | 实测 |
|---|---|
| `rebuild_weight_set`（纯函数，含 scheme 重建） | **p50 = 0.010 ms** |
| `ledger.append(fsync=True)` | **p50 = 16.7 ms** |
| `ledger.append(fsync=False)` | p50 = 0.27 ms |
| 读 `models/weight_set_recommendation.json` | 0.11 ms |

> 早前测到 `rebuild_weight_set` 24ms 是**假象**：把首次 pandas `import` 摊到了 50 次迭代里。教训：这类微基准必须**先预热、再看中位数**，看均值会被首次 import 带偏一个数量级。

### 11.8 部署决定（待客户确认）

`config/fusion_arbitration.json` 出厂 `enabled: true / mode: strategy_override`。相对 `ArbitrationConfig.default()`（fail-closed）**唯一偏离就是 `enabled`**，其余 12 项参数全同（有测试锁死）。
- 保持 `true`（建议）：位等价已用 `np.array_equal` 在四类锚上证明，异常一律 fail-closed，且这是唯一产出台账的开关。
- 改 `false`：一行即 A9 档1 代码级回滚，但本轮**不会有任何台账**。

