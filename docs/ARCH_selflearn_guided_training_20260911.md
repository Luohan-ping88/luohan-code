# 架构设计文档 · 智能自学习为日循环主链提供训练/推理方向指导（增量）

- **文档 ID**：ARCH_selflearn_guided_training_20260911
- **对应 PRD**：PRD_selflearn_guided_training_20260911（需求唯一真源）
- **Language**：中文
- **Programming Language**：Python 3.12（沿用 F:\PL5 现有技术栈，**不引入新框架**）
- **作者 / 角色**：高见远（Gao）· 架构师（software-architect-2）
- **日期**：2026-09-11
- **状态**：待工程实现（客户已完全授权，过程不再征询）

> **实测复核声明**：本文档全部行号/路径均以 2026-09-11 实际 `Read` 磁盘内容为准。与上游简报不符处已在正文标注「（实测复核）」。所有被引用的 `file:line` 均已逐条核验通过。

---

## 0. 四段铁律声明（硬立场，贯穿全文）

1. **🔴 P0 禁止解除段 3 短路**：`src/core/models/enhanced_predictor.py:2319` 的 `elif self._strategy_weights is not None:` 短路**不得解除**。段 4（经验回放，`:1951-1996` 写 `self.weights`）的结果本就因该短路读不到——这是「倒计时炸弹」（SG-17）。若解除段 3 短路，等于在 **未修基线口径** 的前提下把段 4 结果接进生产推理，将直接把 SG-17 的伪结论（i.i.d. 纯随机下 n=16 全胜即「提权」）喂给预测。必须先修 SG-17 基线口径，再谈任何打通段 4 的事。文档将「解除段 3 短路」列为**永久禁止项**。
2. **默认 OFF 落点**：`soft_bias_enabled` 默认 `false`；`hard_set_enabled` 代码级恒 `false`（配置写 true 即启动告警并强制回退）；K5 训练侧通道默认 `false`。P0 全部产出的强度档恒为 `L0_OBSERVE`（零生产影响）。
3. **可观测 / 可回滚**：L0 全量落盘台账（`logs/direction_cards/<date>.jsonl` + `logs/direction_cards_latest.json`，被拒卡亦留 `rejected` 行）；L1 凭 `rollback_token` 一步撤回；L1 偏置单周期（下一 22:00）自动失效，不沉淀永久偏置。
4. **不做主链重构**：6 个挂链点全部在现有 16 步内以非阻断旁路实现，不重排步骤、不改步骤依赖图。若实现中发现必须重构，以证据形式回报，不默认重构。

---

## 1. 实现方案概述 + 框架选型

### 1.1 技术难点与选型

| 难点 | 选型 / 决策 | 理由 |
|---|---|---|
| 把悬挂的「变化感知读数」转成结构化、可回滚、可被配对回测裁决的卡 | 新增独立模块 `src/core/self_learn_guidance/`，承载 StateSignature/DirectionCard/AdmissionGate/GuidanceBridge/WordingValidator/CardLedger | 与现有 `self_learning.py` 解耦；新增代码不污染既有决策路径；全链非阻断 |
| 准入闸门（walk-forward 配对 + FDR-BH + 置换） | **复用既有** `scipy` / `statsmodels`（科研侧 `research_sweep`/`continuous_review` 已用），新增 `admission_gate.py` | 不引入新框架；FDR-BH、置换零分布已有成熟实现可对齐 |
| 无前视自证（StateSignature 只依赖 `df.iloc[:t]`） | StateSignature 全部数值字段走前缀式计算，复用 `strategy_evaluator._get_prefix_feature_row()` 记忆化路径；契约测试 `t∈{260,600,1200}` | 命中历史前视坑（k=260 时 108/1695 列不一致），代码审查禁止复用全量矩阵行 |
| 落盘原子性 + 并发安全 | 复用 `src/core/utils/atomic_io.atomic_write_json`（`:83`，已被 `experience_replay.py:525` 使用） | 不新增 IO 设施；多 logger 交错写共享 JSON 由 atomic 重写保证 |
| 推理侧方向指导落地 | **仅**走 `predict()` 显式参数 `model_weights` / `ensemble_method_override`（`:2074-2075`；`model_weights is not None` 时自动跳过动态权重叠加 `:2081-2082`） | 融合权重出口（`_strategy_weights`/`self.weights`/`applied_strategy_weights.json`）已被占满，**严禁复用**（见 §0-1） |
| 训练侧方向指导落地 | 主落点 `auto_scheduler_v8.py:2749-2752`（mc 已定、训练未开始窗口）；K4 复用 `research_lock` 通道（`:2570-2583`），K5 新建有界通道 | 训练侧是本期主落点（见 §6.0 / PRD §6.0），但 K5 因 16 步顺序天然 1 周期延迟（见 §4 设计决策 D-1） |

### 1.2 架构模式

**旁路观察者 + 有界旋钮总线（Bypass Observer + Bounded Knob Bus）**：
- 主链 16 步结构**不动**；新能力以「旁路」挂入现有步骤的干净窗口。
- StateSignature 是**只读观察者**（只描述状态，不预测）；DirectionCard 是**有界旋钮建议**（只作用于白名单 K1~K5）；AdmissionGate 是**准入闸门**（只裁「能否提权」，不做真伪裁决）。
- 数值决策路径（predict / train）只在 `soft_bias_enabled=true` 且 `gate_verdict==EDGE_DETECTED` 时被有界偏置；否则零影响。

---

## 2. 新增 / 修改文件清单（相对路径）

### 2.1 新增文件

| 文件 | 归属需求 | 职责 |
|---|---|---|
| `src/core/self_learn_guidance/__init__.py` | SG-04 | 包初始化 + `load_guidance_config()` 配置读取与守卫（hard_set_enabled 恒 false 代码级拒绝） |
| `src/core/self_learn_guidance/constants.py` | 共享 | 默认阈值常量集中定义：`EPS_CARD=0.05`、`EPS_CYCLE=0.10`、`N_PERM_MIN=200`、`N_MIN=50`、`FDR_ALPHA=0.05`、`VALIDITY_HOURS=26`、`BY_MODEL_P=0.80`、`BY_MODEL_BASELINE`（`1-(1-p)^5`）、受控 `THOUGHT_TAGS` 词表、禁用词表 |
| `src/core/self_learn_guidance/state_signature.py` | SG-01 / SG-14 | `build_signature(df, t)`：只读汇聚 8 类感知源（前缀式、无前视、可序列化）；KG 上下文（SG-14） |
| `src/core/self_learn_guidance/direction_card.py` | SG-02 | `DirectionCard` dataclass + `validate()`（13 必填字段、knob 白名单、counter_evidence 必填、thought_tags 受控词表） |
| `src/core/self_learn_guidance/card_ledger.py` | SG-02 | 并发安全原子台账写入：`logs/direction_cards/<date>.jsonl` + `logs/direction_cards_latest.json`，含 `rejected` 行 |
| `src/core/self_learn_guidance/wording_validator.py` | SG-07 | `validate_wording(text)` 禁用词扫描 + 白名单句式放行 |
| `src/core/self_learn_guidance/admission_gate.py` | SG-11 | `adjudicate()`：walk-forward 配对差值 + FDR-BH + 置换零分布双门 → `gate_verdict` + `evidence` |
| `src/core/self_learn_guidance/guidance_bridge.py` | SG-05/10/12/13/15/16 | 编排器：`produce_direction_cards()`、`card_to_strategy()`、`apply_soft_bias()`（推理 K1~K3）、`apply_training_guidance()`（训练 K5）、成本预算守卫 |
| `tests/test_state_signature_no_lookahead.py` | SG-06 | 无前视自证契约测试（`t∈{260,600,1200}`） |
| `tests/test_p0_zero_change.py` | SG-09 | P0 行为零变化回归（逐位 top-8 一致性） |
| `tests/test_experience_replay_baseline.py` | SG-17 | 基线量纲修复验收（7 条细则） |
| `tests/test_preview_contract_failure.py` | SG-18 | preview 拦截验收（含负向用例） |
| `src/tools/direction_card_rdd_join.py` | SG-15 | 反事实台账与真实开奖战绩 JOIN 查询脚本（采纳组 vs 未采纳组配对战绩） |

### 2.2 修改文件

| 文件 | 行号（实测复核） | 归属需求 | 改动 |
|---|---|---|---|
| `config/scheduler_config_v8.json` | 新增节（当前无） | SG-04 | 新增 `direction_guidance` 节：`observe_enabled=true` / `soft_bias_enabled=false` / `hard_set_enabled=false` |
| `src/core/self_learning.py` | 在 `decide_learning_action()` 的 `_persist_suggestions` 之后（约 `:1900` 后）插入调用；新增方法 `produce_direction_cards()`（参考 `:2641` 第 13 类钉死 L0） | SG-05 | 5+1 类悬挂感知（7/9/10/11/12/13）→ DirectionCard；第 13 类 strength 恒 `L0_OBSERVE`（代码拒绝升档） |
| `src/core/strategy_evaluator.py` | 在 `evaluate_strategy` / `define_strategies`（`:391-486`、`_apply_strategy_config` `:624-644`）周边 | SG-10 | 新增 `card_to_strategy(card)` 把 L1 候选卡映射为具名策略，复用 `_apply_strategy_config()` 在 held-out 窗口配对回测 |
| `src/app/auto_scheduler_v8.py` | `:2752` 后挂产卡；`:2749-2752` 读上一周期 K5 卡改 `mc`（SG-13）；`:6439`/`:4965`/`:5421` 之后 predict 显式传参（SG-12）；`:6454` 后补 `contract_failure` 拦截（SG-18） | SG-12/13/18 | 推理侧显式传参（不复用融合权重出口）；preview 拦截；K5 训练注入 |
| `src/app/email_sender.py` | `generate_html_report`（`:123`，**实测复核**：入口非 `analyze_and_send.py`） | SG-03 | 新增方向卡章节渲染 `_build_direction_guidance_section()`，读 `logs/direction_cards_latest.json` |
| `src/core/learning/experience_replay.py` | `sync_experience_replay_policy`（`:490-523`）；`_wilson`（`:83-91` 不改） | SG-17 | `by_model` 基线改同量纲 `1-(1-p)^5`（`baseline_scope`/`baseline_value` 参数）；**不改** `:505-523` 的 `if/elif` 判定结构 |
| `src/core/knowledge_graph.py` | `retrieve_for_self_learning()`（`:702`） | SG-14 | 仅被消费，无改动（保持只读 O(1) 主键直查） |

### 2.3 不动的文件（明示）

- `src/core/models/enhanced_predictor.py:2319` 段 3 短路 —— **禁止解除**（§0-1）。
- `src/core/models/enhanced_predictor.py:2757-2768` 缓存回退逻辑 —— SG-18 只在消费侧加拦截，**不改回退本身**。
- `config/scheduler_config_v8.json` 中既有 `research_lock_enabled/kg_loop_enabled/signal_gate.enabled/horizon_drift.enabled` —— 不改。
- 171 列特征契约（`state["feature_cols"]`）—— 禁止弱化，StateSignature 不进 171 列。

---

## 3. DirectionCard 最终 Schema（Mermaid classDiagram）

```mermaid
classDiagram
    class StateSignature {
        +str generated_at
        +str data_fingerprint
        +dict short_window_break
        +dict changepoint_insight
        +dict polarization_state
        +dict direction_arbiter
        +dict regime_exploiter
        +dict local_state_kinetics
        +dict horizon_drift
        +dict knowledge_consensus
        +dict missing_reasons
        +to_dict() dict
        +validate() bool
    }
    class Evidence {
        +float paired_diff
        +float p_perm
        +float fdr_q
        +int n
        +int n_perm
        +int seed
        +str insufficient_sample
    }
    class Rationale {
        +list~str~ thought_tags
        +list~str~ evidence_refs
        +str counter_evidence
    }
    class DirectionCard {
        +str card_id
        +str generated_at
        +str data_fingerprint
        +Knob knob
        +dict direction
        +Strength strength
        +float bound
        +Verdict gate_verdict
        +bool applied
        +str rollback_token
        +str valid_until
        +validate() tuple
    }
    class Knob {
        <<enumeration>>
        K1
        K2
        K3
        K4
        K5
    }
    class Strength {
        <<enumeration>>
        L0_OBSERVE
        L1_SOFT_BIAS
        L2_HARD_SET
    }
    class Verdict {
        <<enumeration>>
        EDGE_DETECTED
        BELOW_GATE
    }
    DirectionCard *-- StateSignature : state_signature
    DirectionCard *-- Evidence : evidence
    DirectionCard *-- Rationale : rationale
    DirectionCard --> Knob : knob
    DirectionCard --> Strength : strength
    DirectionCard --> Verdict : gate_verdict
    note for Strength "L2_HARD_SET 本期禁用(hard_set_enabled恒false)\n第13类 local_state_kinetics 强制钉死 L0"
    note for Verdict "一切 verdict 经 normalize_verdict()\n新代码禁写裸 'NO_EDGE'(SG-08)"
    note for DirectionCard "knob 越权(非K1~K5)→拒收留rejected\ncounter_evidence 必填(可为'无')"
```

**字段约束速查（与 PRD §2.2.2 对齐，字段名定稿）**：

| 字段 | 类型 | 必填 | 约束 |
|---|---|---|---|
| `card_id` | str | ✅ | `DC-<date>-<knob>-<sha8(sig+source)>`；内容级去重 |
| `generated_at` | ISO8601 | ✅ | UTC |
| `data_fingerprint` | str | ✅ | `df.iloc[:t]` 序列化 sha256（无前视审计） |
| `state_signature` | StateSignature | ✅ | 8 源；缺源 `null`+`missing_reason` |
| `knob` | enum | ✅ | `K1`~`K5`；越权拒收 |
| `direction` | dict | ✅ | 偏置方向+幅度，如 `{"stacking":+0.03,"hmm":-0.03}` |
| `strength` | enum | ✅ | `L0_OBSERVE`(P0 恒此) / `L1_SOFT_BIAS`(默认 OFF) / `L2_HARD_SET`(禁用) |
| `bound` | float | ✅ | 该卡占用偏置预算 ‖Δ‖₁ |
| `gate_verdict` | enum | ✅ | `EDGE_DETECTED` / `BELOW_GATE`（经 `normalize_verdict`） |
| `evidence` | Evidence | ✅ | 6 字段全；缺→强制 `BELOW_GATE`（禁放行） |
| `rationale` | Rationale | ✅ | `thought_tags` 受控词表；`counter_evidence` 必填 |
| `valid_until` | ISO8601 | ✅ | `generated_at + VALIDITY_HOURS`（默认 26h，跨下一 22:00） |
| `applied` | bool | ✅ | 是否真落地（未落地也留卡） |
| `rollback_token` | str | ✅ | `RB-<card_id>-<sha8(baseline_weights)>`；一步撤回 |

---

## 4. 调用时序图（Mermaid sequenceDiagram）

覆盖：self_evolve 产卡 → deep_strategy_optimization 闸门裁决 → training/incremental_training 注入 K4/K5 → prediction 步走 predict() 显式传参 → send_report 呈现；并画出 SG-17 / SG-18 修复点。

```mermaid
sequenceDiagram
    autonumber
    participant SE as self_evolve(step6)
    participant SL as SelfLearningSystem
    participant SS as StateSignature
    participant DC as DirectionCard/Ledger
    participant DSO as deep_strategy_optimization(step11)
    participant SEV as strategy_evaluator
    participant AG as admission_gate
    participant PV as prediction_preview/final/pre_sale
    participant PRED as EnhancedPL5Predictor
    participant RPT as send_report
    participant TR as training(next cycle, step5)
    participant ER as experience_replay(SG-17)

    SE->>SL: decide_learning_action() (auto_scheduler_v8.py:2752)
    SL->>SS: produce_direction_cards(): build_signature(df[:t]) (SG-01)
    SS-->>SL: StateSignature(8源, 前缀式, 无前视)
    SL->>DC: 7类悬挂感知→DirectionCard(SG-05)+wording校验(SG-07)
    DC-->>SL: cards(L0全量 + L1候选 gate_verdict=BELOW_GATE pending)
    SL->>DC: atomic_write_json logs/direction_cards/<date>.jsonl (SG-02)

    DSO->>DC: 读取 L1 候选卡
    loop 每张 L1 候选卡
        DSO->>SEV: card_to_strategy(card)+evaluate_strategy(held-out) (SG-10)
        SEV->>SEV: _apply_strategy_config():624 + 前缀路径回测
        SEV-->>DSO: overall.top8_accuracy / paired_diff
        DSO->>AG: adjudicate(paired_diff,n,n_perm) (SG-11)
        AG-->>DSO: gate_verdict + evidence(FDR-BH+置换)
        DSO->>DC: 回写 gate_verdict/evidence (normalize_verdict, SG-08)
    end

    PV->>DC: 读取 gate_verdict==EDGE_DETECTED 的 K1~K3 卡
    PV->>PRED: predict(model_weights_override, ensemble_method_override) (SG-12)
    Note over PRED: 显式传参, 不改 _strategy_weights/self.weights<br/>(model_weights!=None 跳过动态叠加 :2081)
    PRED-->>PV: 预测(软偏置有界 ‖Δ‖₁≤ε_card/ε_cycle)
    PV->>PV: [SG-18] if getattr(contract_failure): 标记降级, 不写preview, 不记成功

    RPT->>DC: 读取 logs/direction_cards_latest.json (SG-03)
    RPT-->>RPT: 渲染方向卡章节(证据+反证+BELOW_GATE固定句式)

    TR->>DC: 读取上一周期已裁决 K5 卡 (SG-13, 1周期延迟)
    TR->>TR: apply_training_guidance(mc): K5样本权重/窗口有界(默认OFF)
    Note over TR: K4 复用 research_lock(:2570) 已接线

    ER->>ER: sync_experience_replay_policy(baseline_scope) (SG-17)
    Note over ER: by_model 基线改 1-(1-p)^5, 不动 :505-523 if/elif 结构
```

### 4.1 设计决策（D 系列，解决 16 步顺序约束）

- **D-1（K5 训练侧 1 周期延迟，非重构）**：16 步中 `training`(步5) 在 `self_evolve`(步6) **之前**，故当前周期训练无法消费本周期 self_evolve 产出的卡。设计上 K5 训练注入（`:2749-2752`）读取**上一周期** `logs/direction_cards_latest.json` 中已裁决的 K5 卡，天然 1 周期延迟，且因默认 OFF 零影响。这是顺序约束下的正确解，**不重排 16 步**。
- **D-2（推理侧 K1~K3 同周期可达）**：`deep_strategy_optimization`(步11) 在 `prediction_preview`(步12)/`final_prediction`(步13)/`pre_sale_prediction`(步14) **之前**，故同周期 L1 卡经闸门裁决后，推理侧可即时消费（predict 显式传参）。
- **D-3（全链非阻断）**：任何异常仅 `WARNING` + 降级 L0，绝不影响 16 步成功率统计（参考 `self_evolve` 步已 `always True` 故障隔离）。

---

## 5. 🔴 完整有序任务列表（核心交付）

> 按实现顺序排列；粒度到文件/函数级；标注 P0/P1 与依赖。P0 = 最小闭环（L0 只读/落盘/报告，bit-level 零变化）；P1 = 准入闸门 + 有界软偏置（代码就绪、默认 OFF）。

### 5.1 P0 任务（最小闭环，必须先行）

**T01 — SG-04 配置节 + 开关守卫（基础）**
- 目标文件：`config/scheduler_config_v8.json`（新增 `direction_guidance` 节）；`src/core/self_learn_guidance/__init__.py`（新增 `load_guidance_config()`）
- 目标函数/行：`direction_guidance` = `{observe_enabled:true, soft_bias_enabled:false, hard_set_enabled:false}`；`load_guidance_config()` 读节并在 `hard_set_enabled==true` 时 `logger.warning` + 强制回退 `false`
- 依赖：无
- 验收点：① 全新 checkout 不改配置 → `soft_bias_enabled==false`；② 手工改 `hard_set_enabled=true` → 启动告警并强制回退 `false`（不生效）；③ `observe_enabled=false` 时 SG-01~03 完全不执行且不报错
- 优先级：P0

**T02 — SG-01 StateSignature 聚合器**
- 目标文件：`src/core/self_learn_guidance/state_signature.py`（新增）
- 目标函数：`build_signature(df, t) -> StateSignature`；8 源读取（StructuralBreakMonitor/changepoint_ledger/polarization_state.json/direction_arbiter.json/regime_exploiter.json/local_state_kinetics.compute_lsk/horizon_drift/knowledge_graph.retrieve_for_self_learning）；`data_fingerprint = sha256(serialize(df.iloc[:t]))`
- 依赖：T01
- 验收点：① 给定某周期台账，输出含全部 8 个 source 键；缺失源值为 `null` 且 `missing_reason` 非空；② 不写任何 `.pkl`、不改 `model_config.yaml`（mtime 断言）；③ 单次调用 < 5s
- 优先级：P0

**T03 — SG-02 DirectionCard 产出器 + 台账**
- 目标文件：`src/core/self_learn_guidance/direction_card.py`（新增 `DirectionCard` + `validate()`）；`src/core/self_learn_guidance/card_ledger.py`（新增 `write_card()`）
- 目标函数：`DirectionCard.validate()`（13 必填字段、knob∈K1~K5、counter_evidence 必填、thought_tags∈受控词表）；`card_ledger.write_card(date, card)` 原子写 `logs/direction_cards/<date>.jsonl` + 汇总 `logs/direction_cards_latest.json`，被拒留 `rejected` 行
- 依赖：T01、T02
- 验收点：① schema 缺字段拒收并记 `rejected`；② knob 越权拒收留 `rejected`（不静默丢弃）；③ 同 `card_id` 内容级去重只留一条；④ 原子写（复用 `atomic_write_json`），中途 kill 不产生半截 JSON
- 优先级：P0

**T04 — SG-07 术语/措辞校验器**
- 目标文件：`src/core/self_learn_guidance/wording_validator.py`（新增）
- 目标函数：`validate_wording(text) -> (ok, violations)`；禁用词表（≥9 项：证伪/判为噪声/伪信号/收手/已证/已证否/已证实/符合 i.i.d. 预期/不可预测）；白名单句式放行
- 依赖：T03（产卡时调用）
- 验收点：① 命中禁用词 → 卡拒收 + 台账 `rejected(wording)`；报告构建阶段命中 → 构建失败并告警；② 白名单句式「与 i.i.d. 检验基线一致：未显出可拒绝 i.i.d. 的证据」通过
- 优先级：P0

**T05 — SG-05 self_learning.py 接入 7 类悬挂感知 → DirectionCard**
- 目标文件：`src/core/self_learning.py`（修改：新增 `produce_direction_cards()`，在 `decide_learning_action()` 的 `_persist_suggestions`（约 `:1900`）后调用）
- 目标函数：`produce_direction_cards(self)` 读 7 类建议（short_window_break(7)/changepoint_insight(9)/polarization_state(10)/direction_arbiter(11)/regime_exploiter(12)/local_state_kinetics(13)）→ 各产一张 DirectionCard；第 13 类 `strength` 恒 `L0_OBSERVE`，代码拒绝升档（参考 `:2641` 注释）
- 依赖：T02、T03、T04
- 验收点：① 5+1 类各有 ≥1 条 pending → 台账出现对应 `state_signature.source` 卡；② 第 13 类卡 `strength` 恒 `L0_OBSERVE`（负向用例须失败于校验，非静默升档）；③ 改造后 `apply_suggestion()` 对这 6 类行为不变（仍无参数写入）
- 优先级：P0

**T06 — SG-03 方向卡进 send_report**
- 目标文件：`src/app/email_sender.py`（修改 `generate_html_report`（`:123`，**实测复核**：入口非 `analyze_and_send.py`）；新增 `_build_direction_guidance_section(cards)`）
- 目标函数：读 `logs/direction_cards_latest.json` → 渲染章节（状态签名/建议方向/强度档/闸门结论/证据/反证/有效期）
- 依赖：T03
- 验收点：① 报告章节卡数 == 当日台账 `accepted` 卡数；② 每张卡同时呈现 `evidence` 与 `counter_evidence`；③ `gate_verdict=BELOW_GATE` 呈现文案固定为「未达准入门（不提权/不纳入可信集/不锐化）」
- 优先级：P0

**T07 — SG-08 BELOW_GATE 归一化强制**
- 目标文件：`src/core/self_learn_guidance/*`（全部新增模块）；影响既有判定点复用 `src/core/adaptive/signal_gate.py:52-85`
- 目标函数：新增代码一律 `from src.core.adaptive.signal_gate import VERDICT_BELOW_GATE, normalize_verdict`；verdict 判定/落盘均经 `normalize_verdict()`；**禁写裸 `"NO_EDGE"`**
- 依赖：T03（gate_verdict 经 `normalize_verdict` 存储）
- 验收点：① 静态扫描新增文件不含字面量 `"NO_EDGE"`；② 历史裸值 `"NO_EDGE"` / `"NO_EDGE (consistent with i.i.d.)"` 归一结果均 == `VERDICT_BELOW_GATE`；③ 已落盘 state 文件与历史存档键改造前后逐字节一致
- 优先级：P0

**T08 — SG-06 无前视自证契约测试**
- 目标文件：`tests/test_state_signature_no_lookahead.py`（新增）
- 目标函数：`test_prefix_closure`（同 t 下 `build_signature(df[:t])` 与 `build_signature(df[:t+50])` 截到 t 逐字段相等，`atol=1e-9`）；`test_lookahead_sensitive`（全量矩阵取第 i 行实现须使该测试失败）；覆盖 `t∈{260,600,1200}`
- 依赖：T02
- 验收点：① 三点逐字段相等；② 前视实现负向用例失败（测试对前视敏感）；③ 至少 3 点
- 优先级：P0

**T09 — SG-17 修复经验回放 by_model 基线量纲错配（缺陷修复）**
- 目标文件：`src/core/learning/experience_replay.py`（修改 `sync_experience_replay_policy` `:490-523`）
- 目标函数：新增 `baseline_scope`/`baseline_value` 参数；`by_model` 维度基线按同量纲 i.i.d. 期望 `1-(1-p)^5`（p=`BY_MODEL_P=0.80` 可配）；`boost`（`:513`）/`degrade`（`:518`）**同步**用同口径基线；`by_model` 维度显式声明 `degrade_not_applicable_reason`（单向偏置处置）；`merit_ledger` 记录 `baseline_scope`/`baseline_value`
- 依赖：无（独立缺陷修复，可与 P0 并行）
- 验收点（7 条细则全过）：① 口径对齐（不再硬编码 0.80）；② 负向用例 n=16 全胜 → `decisions` 无 `action="boost"`；③ `wilson_lower` 单调性断言 n=11→0.7412 / n=15→0.7961 / n=16→0.8064 写入测试；④ `degrade` 显式处置（可达触发条件证明 或 显式声明不适用+留痕）；⑤ 六模型战绩相同 → 修复后 `self.weights` 逐项相等（不依赖巧合抵消）；⑥ **不改** `:505-523` 的 `if/elif` 判定结构（git diff + 审查断言）；⑦ 可解释留痕（历史存档键不改写）
- 优先级：P0

**T10 — SG-18 prediction_preview 补 contract_failure 拦截**
- 目标文件：`src/app/auto_scheduler_v8.py`（修改 `:6454` 后，prediction_preview 调 `predict()` 之后）
- 目标函数：新增 `if getattr(predictor, "contract_failure", False):` 与 `:4997`/`:5421` **同构**；命中→不写 preview 产物、不记成功、告警并标记该步降级（非阻断主链）
- 依赖：无
- 验收点（4 条细则全过）：① 与 final/pre_sale 同构，命中不写 preview、不记成功；② 负向用例 mock `predict()` 抛异常 → preview 不返回 `prediction_cache.get_latest()` 旧预测（断言为空或 `contract_failure` 标记）；③ 三处拦截逻辑与告警文本一致（参数化 fixture 跑三处）；④ **不改** `enhanced_predictor.py:2757-2768` 缓存回退本身（只在消费侧加拦截）
- 优先级：P0

**T11 — SG-09 P0 行为零变化回归**
- 目标文件：`tests/test_p0_zero_change.py`（新增）
- 目标函数：`test_bit_level_identical`（固定随机种子 dry-run，`soft_bias_enabled=false` 下 `final_prediction` 逐位 top-8 与改造前完全一致）；`test_feature_contract`（`set(feature_names)==set(self.feature_cols)`）；`test_16_steps_success`（16 步全 SUCCESS 无新增异常）
- 依赖：T01~T10（全部 P0）
- 验收点：① 逐位 top-8 完全一致；② 特征契约校验通过；③ 16 步全 SUCCESS
- 优先级：P0

### 5.2 P1 任务（准入闸门 + 有界软偏置，默认 OFF）

**T12 — SG-11 准入闸门裁决**
- 目标文件：`src/core/self_learn_guidance/admission_gate.py`（新增）
- 目标函数：`adjudicate(backtest) -> (gate_verdict, evidence)`；walk-forward 配对差值 + FDR-BH（`statsmodels`）+ 置换零分布（≥200 轮，`statsmodels`/`scipy`）；`evidence`={paired_diff, p_perm, fdr_q, n, n_perm, seed}；n<50 或 n_perm<200 → 强制 `BELOW_GATE` + `insufficient_sample`；schema 禁止 `is_noise`/`falsified` 键
- 依赖：T03
- 验收点：① `evidence` 六字段齐全，缺→强制 `BELOW_GATE`（不放行）；② 置换 ≥200、n≥50，不足→`BELOW_GATE`+`insufficient_sample`；③ 台账无真伪定性键
- 优先级：P1

**T13 — SG-10 DirectionCard → 策略对象注册 + 配对回测接线**
- 目标文件：`src/core/strategy_evaluator.py`（修改：新增 `card_to_strategy(card)`）；`src/core/self_learn_guidance/guidance_bridge.py`（新增 `card_to_strategy` 编排）
- 目标函数：`card_to_strategy(card)` 把 L1 候选卡 `direction` 映射为 `define_strategies`（`:391-486`）体系内具名策略；`evaluate_strategy()` 在 held-out 窗口跑出 `overall.top8_accuracy`，经 `_apply_strategy_config()`（`:624`）真实按策略权重区分；回测走 `_get_prefix_feature_row()` 前缀记忆化路径（禁复用全量矩阵行）
- 依赖：T12
- 验收点：① 任一 L1 候选卡能产出 `strategy_name` + `overall.top8_accuracy`；② 与 baseline 同窗口配对，输出配对差值（非绝对命中率）；③ 前缀路径（代码审查 + T08）
- 优先级：P1

**T14 — SG-12 L1 SOFT_BIAS 有界落地（推理侧 K1~K3）**
- 目标文件：`src/core/self_learn_guidance/guidance_bridge.py`（新增 `apply_soft_bias()`）；`src/app/auto_scheduler_v8.py`（修改 `:6439`/`:4965`/`:5421` 之后 predict 显式传参）
- 目标函数：`compute_biased_weights(baseline, cards, eps_card=0.05, eps_cycle=0.10)` 裁剪 L1 范数；仅 `gate_verdict==EDGE_DETECTED` 且 `soft_bias_enabled=true` 时生效；predict 传 `model_weights`/`ensemble_method_override`（`:2074-2075`），**不复用** `_strategy_weights`/`self.weights`；K2/K3 离散旋钮仅「同分倾向」不翻转；单周期失效；`rollback_token` 一步撤回
- 依赖：T12、T13
- 验收点：① 3 卡合计请求 ‖Δ‖₁=0.25 → 实际落地裁剪到 0.10 + 记账；② 落地后权重归一（`sum==1±1e-9`）且非负；③ 下一周期卡未重新过闸门 → `applied_strategy_weights.json` 自动回基线；④ `rollback_token` 一步撤回后下次 `predict` 读基线
- 优先级：P1

**T15 — SG-13 K5 训练侧旋钮通道（默认 OFF）**
- 目标文件：`src/core/self_learn_guidance/guidance_bridge.py`（新增 `apply_training_guidance()`）；`src/app/auto_scheduler_v8.py`（修改 `:2749-2752` 窗口，读上一周期 K5 卡改 `mc`）
- 目标函数：`apply_training_guidance(mc, cards)`：K5 样本权重乘子 ∈[0.8,1.25]、训练窗口调整 ≤±15%；越界裁剪 + 记账；K4 复用 `research_lock`（`:2570-2583`，白名单 `_ALLOWED_HP_KEYS`）；默认 OFF 时 `mc` 逐样本不变
- 依赖：T03（D-1：读上一周期 ledger）
- 验收点：① 默认 OFF 时训练输入与改造前逐样本一致；② 开启后越界请求裁剪并记账；③ 不绕过 `_ALLOWED_HP_KEYS` 去改超参
- 优先级：P1

**T16 — SG-14 接入 knowledge_graph.retrieve_for_self_learning()**
- 目标文件：`src/core/self_learn_guidance/state_signature.py`（修改 `build_signature` 增加 KG 源调用）
- 目标函数：`build_signature` 调 `knowledge_graph.retrieve_for_self_learning()`（`:702`）作为 `evidence_refs` 上下文（只读 O(1) 主键直查）；缺键留白不报错
- 依赖：T02
- 验收点：① 生产代码出现真实调用（不再仅 `scripts/test_tech_collection_retrieval.py`）；② 调用前后知识图谱文件字节一致；③ 快照缺键留白不报错
- 优先级：P1

**T17 — SG-15 反事实台账扩展 + RDD JOIN 脚本**
- 目标文件：`src/core/learning/counterfactual_ledger.py`（修改：扩展记录字段）；`src/tools/direction_card_rdd_join.py`（新增）
- 目标函数：`log_decision(card, accepted, threshold_snapshot)` 含当时 `ε_card`/`ε_cycle`/闸门阈值快照；JOIN 脚本输出「采纳组 vs 未采纳组」配对战绩
- 依赖：T03、T12
- 验收点：① 一轮 N 张卡 → 台账新增 N 条（含 `skipped`）；② 记录含 `ε_card`/`ε_cycle`/阈值快照；③ JOIN 脚本可输出采纳组 vs 未采纳组配对战绩对比
- 优先级：P1

**T18 — SG-16 成本预算守卫**
- 目标文件：`src/core/self_learn_guidance/guidance_bridge.py`（新增 `budget_guard()`）；`src/app/auto_scheduler_v8.py`（挂链 self_evolve/training）
- 目标函数：`budget_guard()`：常驻内存增量 ≤80MB、日循环时长增量 ≤8min；超预算→自动降级 L0 + 告警（非阻断）
- 依赖：T12~T15
- 验收点：① 开启 L1 全量，RSS 峰值增量 ≤80MB（本机 7907MB 上限）；② 单轮耗时增量 ≤8min；③ 人为注入超时→自动降级 L0，主链仍 SUCCESS
- 优先级：P1

---

## 6. 依赖包列表

**无新依赖。** 全部沿用 F:\PL5 现有技术栈（Python 3.12）。准入闸门所需统计库**已存在**：

| 包 | 用途 | 现状 |
|---|---|---|
| `numpy` / `pandas` | 数值/数据 | 已存在（主链基础） |
| `scipy` | 置换零分布 / Wilson（`experience_replay._wilson` 已用） | 已存在 |
| `statsmodels` | FDR-BH（`research_sweep`/`continuous_review` 已用） | 已存在 |
| （可选）`psutil` | 成本预算守卫 RSS 采样（SG-16） | 若未安装则改用 `resource` 标准库，不新增硬依赖 |
| `src/core/utils/atomic_io.atomic_write_json`（`:83`） | 原子写 | 已存在（复用，不新增） |

> 若 `psutil` 不可用，SG-16 改用标准库 `resource.getrusage(RUSAGE_SELF).ru_maxrss`（本机 Windows 下退化为进程工作集近似），**不引入新包**。

---

## 7. 共享约定

| 约定 | 定义位置 / 规则 |
|---|---|
| **序列化格式** | JSON（UTF-8）。StateSignature/DirectionCard 均实现 `to_dict()`；落盘经 `atomic_write_json`。 |
| **原子写** | 统一调用 `src/core/utils/atomic_io.atomic_write_json`（`:83`）。台账为「整文件重写」语义，天然容忍 scheduler 多 logger 交错写共享 JSON（参考 `auto_scheduler_v8.py:895` 注释的并发写约定）。 |
| **card_id 去重** | `card_id = f"DC-{date}-{knob}-{sha8(state_signature + source_cat)}"`；同 `card_id` 内容级去重只保留一条（`card_ledger` 维护当日集合）。 |
| **rollback_token 生成** | `RB-{card_id}-{sha8(baseline_weights_at_issue)}`；每张可落地卡唯一；一步撤回即恢复 `baseline_weights`。 |
| **valid_until 计算** | `valid_until = generated_at + timedelta(hours=VALIDITY_HOURS)`，`VALIDITY_HOURS=26`（覆盖下一 22:00 周期，跨午夜边界安全）；过期卡不参与任何落地（SG-20 后续增强）。 |
| **默认阈值常量集中定义** | 全部集中于 `src/core/self_learn_guidance/constants.py`：`EPS_CARD=0.05`、`EPS_CYCLE=0.10`、`N_PERM_MIN=200`、`N_MIN=50`、`FDR_ALPHA=0.05`、`VALIDITY_HOURS=26`、`BY_MODEL_P=0.80`、`BY_MODEL_BASELINE=1-(1-BY_MODEL_P)**5`、`THOUGHT_TAGS`（受控词表）、`FORBIDDEN_WORDS`（禁用词表）。**禁止在散点文件硬编码这些常量**。 |
| **verdict 归一** | 一切 verdict 读取/落盘经 `normalize_verdict()`（`signal_gate.py:60`）；新代码只用 `VERDICT_BELOW_GATE` / `VERDICT_EDGE`，禁写裸 `"NO_EDGE"`（SG-08）。 |
| **knob 白名单** | `K1~K5` 枚举；越权卡 schema 校验拒收并记 `rejected`（不得静默丢弃）。 |
| **故障隔离** | 本能力全链非阻断：异常仅 `WARNING` + 降级 L0，不影响 16 步成功率统计。 |
| **并发安全** | 台账写入走 `atomic_write_json`（整文件重写），参考 `auto_scheduler_v8.py:895` 既有多 logger 交错写约定。 |

---

## 8. 待明确事项（Open Items，≤5 条，工程级未知）

| # | 待明确项 | 影响 | 默认建议（无回应即执行） |
|---|---|---|---|
| O1 | **K5 训练侧施加方式**：是改 `ModelConfig`(mc) 的 `sample_weight`/训练 `window` 字段，还是新建训练钩子？需确认 `ModelConfig` 是否已含 `sample_weight` 字段（避免新建字段破坏训练契约） | SG-13 落地接口形态 | 经 `mc.set()` 复用既有训练字段（如有）；无则仅改训练窗口（±15%）与既有的 `research_lock` 白名单键，不新增 mc 字段 |
| O2 | **DirectionCard→策略映射**：L1 候选卡的 `direction`（偏置方向+幅度）如何映射为 `define_strategies`（`:391-486`）内具名策略的 `model_weights`？是增量于 `default` 策略还是独立命名？需确认 `evaluate_strategy` 是否接受「偏置后权重」作为新策略 | SG-10 回测可行性 | 以 `default` 策略为基底，叠加卡 `direction` 偏置生成 `<knob>_biased_vN` 新策略名，走 `_apply_strategy_config()` 回测 |
| O3 | **valid_until 跨午夜边界**：`VALIDITY_HOURS=26` 是否足以覆盖「下一 22:00」周期（日循环跨午夜）？是否存在周期落在临界点的边界 case | SG-02/20 有效期语义 | 采用 `generated_at + 26h`（覆盖最坏跨午夜），后续 SG-20 改为「对齐下一 22:00 精确计算」 |
| O4 | **反事实台账 JOIN 主键**：方向卡与真实开奖战绩 JOIN 的主键用 `period` + `card_id` 还是 `data_fingerprint`？需确认开奖战绩表的可用主键 | SG-15 RDD 脚本 | 以 `period`（卡生成所在期）+ `card_id` 为主键，因卡在 self_evolve 步即绑定当期 |
| O5 | **RSS 采样设施**：成本预算守卫（SG-16）低开销采样本机 RSS 的方式——`psutil` 是否已安装？否则退化为标准库 `resource` | SG-16 采样精度 | 优先 `psutil`；不可用则 `resource.getrusage`（Windows 下近似），不新增硬依赖 |

> 注：PRD §9 的 Q1/Q2/Q3 已由产品默认决策覆盖（ε=0.05/0.10、P1 代码就绪但 `soft_bias_enabled=false`、第 13 类永久钉死 L0），**非本架构待明确项**。

---

## 9. 附录：实测复核对照（简报 vs 磁盘）

| 项 | 简报/上游说法 | 磁盘实测（2026-09-11） | 结论 |
|---|---|---|---|
| 报告入口 | `src/app/analyze_and_send.py` | `src/app/email_sender.py:123 generate_html_report`（`:30 send_report` 仅 SMTP 发送） | **实测复核**：锚定 `email_sender.py::generate_html_report` |
| `direction_guidance` 节 | 新增 | `config/scheduler_config_v8.json` 当前无此节（已核实全文件） | 一致（需新增） |
| 既有通道 enabled | research_lock/kg_loop/signal_gate/horizon_drift 均 true | `:115`/`:116`/`:131`/`:149` 均 `true` | 一致 |
| 融合权重出口占用 | 段3 抢占 `_strategy_weights`，段4 写 `self.weights`，predict `:2319` 短路 | `enhanced_predictor.py:1929-1947`（段3→`_strategy_weights`）、`:1951-1996`（段4→`self.weights`）、`:2319`（短路） | 一致 |
| 推理侧显式传参通道 | predict `:2074-2075`，`model_weights!=None` 跳过动态叠加 `:2081-2082` | `:2065-2082` 实测一致 | 一致 |
| SG-17 基线口径 | `by_model` 5 位至少 1 位命中，基线 0.80 量纲错配 | `experience_replay.py:373-399`（5 位至少 1 位）、`:490-492`（baseline=0.80）、`:505-523`（if/elif 判定） | 一致 |
| self_learning 13 类聚合 | `:1792-1898` | `self_learning.py:1792-1901` 实测一致 | 一致 |
| research_to_training_bridge 路径 | `src/research/` | `src/research/research_to_training_bridge.py` 实测（非 `src/core/`） | 一致 |

---

*架构设计文档结束。所有 file:line 均以 2026-09-11 磁盘实测为准；本能力全链非阻断、默认 OFF、可观测、可回滚、不做主链重构。*
