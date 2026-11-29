# 综合修复报告：OC 可决策子模型（A1–A4）+ 越狱层 + 探索引擎

> 范围：整合 2026-10-19 客户四项策略指令与团队（Cody/Rex）复核结论的一次性落地。
> 性质：**纯新增为主 + 两处最小追加 + 一处隔离缺陷修复**；未动任何生产主路径逻辑，未自动 commit。
> 时点：2026-10-19 08:45–09:05。验证：编译 ✅ / pre_deploy_smoke exit 0 ✅ / 123 用例 passed ✅ / 生产零写入 ✅。

---

## 📌 实施状态增补（2026-10-19 10:50，深审后下一批：缺口②③落地）

深审报告（§3）确认的三条未闭环缺口中，**纯 OC 侧的两条已于本批次补齐**：

| 缺口 | 落地物 | 关键设计 |
|---|---|---|
| ② shadow_track→hypothesis 自动生成器 | `src/core/observability/oc_shadow_to_hypothesis.py` + `tests/unit/test_oc_shadow_to_hypothesis.py`（10 用例） | 只读影子登记表；终态转化规则（PROMOTED→superiority/testing、DEMOTED→rejected 反例知识、RESET→parked）；`sh2h-<track_id>` 幂等锚点；fail-closed 显式 reason；影子源零改写（md5 锁测试） |
| ③ genome 元层回放器（score 的 metrics 生产者） | `src/core/observability/oc_genome_replay.py` + `tests/unit/test_oc_genome_replay.py`（11 用例） | 数据源=主链 chokepoint 真实 span 流（`logs/oc_bus_runtime.jsonl`，排除构建期 `t` 残留）；**指标分两类**：stall_rate/gate_health/coord_latency_ms=真实观测；degrade_rate=逐关拦截期望模型 `1-1/(1+gate_depth)`（simulated 全标注）；rejected_proposal_score 诚实置 0+pending |

**首版语义事故（已修，trust-but-verify 实证）**：首版回放把 `router_priority[0]` 直接当路由结果——四种预置拓扑首位恒 `"fallback"` ⇒ 40 genome score 全同（stall=100% 假象）。经 span 流 ok 值分布反查（102/102 全 True）证实为**回放器 bug 而非系统空转**。修正后：事件级路由在 decision_router 接线（M2）前**不可真实模拟**，只保留可真实判定的 fallback（ok=False/门缺失），拓扑维改用显式公式的期望画像。教训：**「不可模拟的部分硬模拟」= 编造**。

**真实数据端到端（2026-10-19 10:47）**：40 genome 全回放，guard_first（depth=3）score 0.6181 > 其余（depth=4）0.6149；区分度弱（distinct=2/40）但诚实——真实区分度待 M2 接线 + genome 影子执行（M3）。

**入口**：`scripts/run_oc_decision.py --s2h`（幂等）与 `--replay`（可与 `--explore N --write` 组合）。验证：编译 ✅ / OC 家族 67 passed ✅ / pre_deploy_smoke exit 0 ✅ / 生产零写入（shadow_tracks 未创建、system.log md5 未变）✅。conftest 再登记 2 模块。

**仍开放**：缺口①（R1/R3 主链贯通接线，等并行会话）；方案 B M2（direction_router 真接线，需拍板）；M3 genome 影子执行（真实拓扑行为数据源）；rejected_proposal_score 数据源（被否决提案后续跟踪）。

---

## 📌 实施状态增补二（2026-10-19 11:35，客户完全授权·全部开放项落地）

**客户授权「全部做」后三批次实施完成**：

| 批次 | 落地物 | 状态 |
|---|---|---|
| 缺口① oc_decision 主链接线 | `auto_scheduler_v8.py` 任务20 `oc_decision_sweep`（config-gated `oc_decision.enabled`，默认 false；锚 send_report，吃到同周期最新 signal_gate/horizon_drift state；产出全落 OC 自留地） | ✅ 接线完成，默认 OFF |
| M2 direction_router 影子接线 | `auto_scheduler_v8.py` 任务21 `direction_admission_shadow`（config-gated 默认 false）：对当日 L0 卡在**内存副本**上跑「假如是 L1」的影子裁决（`card_to_strategy` → `backtest_paired_diffs` 真回测 → `admission_gate.adjudicate` 置换/FDR 真门），结果只写 `logs/oc_decisions/admission_shadow/<date>.jsonl`；`baseline` 参数预留 applied 口径修复通道；**绝不**改卡/台账/gate_verdict | ✅ 接线完成，默认 OFF |
| rejected_proposal_score 数据源 | `oc_shadow_to_hypothesis.rejected_proposal_score_from_tracks()`：影子 DEMOTED 终态 aggregate 命中率（真实零编造），接入 `replay_pool` | ✅ |
| genome 长期实战积累 | `replay_pool` 按 genome_id merge 旧池 `shadow_history`（append 本次指标+score，`shadow_runs` 计数）——固定 seed 重采样得同 id ⇒ 跨周期纵向演化 | ✅ |

**trust-but-verify 实测成本（决定 M2 挂链形态）**：单卡影子回测（`_fit_heldout_predictor` 全量重训练，R2 防泄漏设计不可缓存绕过）**实测 1658.4s ≈ 27.6 分钟**（n=100，test_window=20，当日 K1 卡，df 7753 行）——5 卡全跑 ≈2.3h 必挤压 send_report 临近开奖窗口 ⇒ 任务21 加护栏：`max_cards=1`/周期（每周期 +27.6min ≈ 主链 9.5h 的 4.8%，可接受）+ `time_budget_s=2100`（容 1 卡完成 + 拦第 2 卡；卡内不可中断，第一卡必跑完），影子对照逐周期累积；降级选项 `test_window=10` 省 ~50% 但 n=50 贴 N_MIN 下限；首轮生产基线确认后再评估放开。

**接线回归锁**：`tests/unit/test_oc_mainchain_wiring.py`（8 用例：注册/处理器存在、缺省不挂链、非布尔真值视为关闭、启用后位于 send_report 之前、双开顺序耦合 oc_decision_sweep→M2、启用后关闭幂等移除）。

**终验**：编译 ✅ / 全家族 **103 passed**（OC 6 套 + wiring + scheduler 2 套）✅ / pre_deploy_smoke exit 0 ✅ / 生产零写入（system.log、signal_gate_state.json md5 未变）✅。

**生效路径**：~~两任务默认 OFF~~ **2026-10-19 14:55 已通电**：`oc_decision.enabled=true` + `direction_admission_shadow.enabled=true`（客户「全部做」授权覆盖 D4 默认 OFF），**今晚 22:00 主链新进程生效**：任务20 秒级影子扫描挂链 + 任务21 每周期 1 卡影子裁决（+27.6min）。

**D1–D14 决策点核销（14:55，客户追问驱动逐条对照）**：D1/D3/D7–D14 全部落地吻合；**D6 遗漏已补做**（regret docstring 失实修正，纯注释零行为）；D4 被授权覆盖为显式开启；D5 维持保守（baseline 通道预留默认 default）。

---

## 📌 实施状态增补三（2026-10-19 15:15，客户拍板「做」——三项设计决策项全部落地）

| 项 | 落地物 | 关键语义 |
|---|---|---|
| ①侧供消费端 | `super_learning.py` evaluate 加 `oc_evidence` 参数 + 主链统一学习契约读 `models/observability_center_decisions.json` 注入第五源 | **纯透传**：只挂 result["oc_evidence"] 供审计/下游，绝不参与 action/gates/confidence 计算（回归锁 `test_oc_evidence_never_changes_action` 锁死）；fail-open 回退空 |
| ②M2 完整版管道 | **重大发现**：软偏置生产执行体早已接线（`:3115` apply_training_guidance 训练侧 / `:6384`+`:7154` soft_bias_for_inference 推理侧，自带门+护栏+白名单）——补最后数据源：任务21 影子 EDGE + `edge_promote=true`（默认 false）→ `card_ledger.write_card` 追加晋升新行（-sp 后缀、原卡零改写）→ 既有执行体自动消费 | i.i.d. 下 EDGE≈0 ⇒ 纯管道就绪，零行为直至真 EDGE |
| ③M3 拓扑影子路由 | 任务20 ⑦ 段：真实门状态（GateInputs：通道 present≥3 + signal verdict + artifact confidence）对池中每条 genome 跑 `DecisionRouter.route()`，结果写 shadow_history[-1]["route"] | 拓扑维从期望模型升级为**真实执行数据源**；零生产行为（路由只记录，执行权守 L3） |

**⚠ 事故抓捕与修复（第 3 次 O-8 型「启用才暴露」）**：侧供测试调 `evaluate()` ⇒ `_save_state` 真实写生产 `models/super_learning_state.json`（history 被追加 2 条 cycle=unknown 测试条目）。修复三连：①清理（备份 `.bak_20261019_1505`，恢复 36 条主链真实历史 + last=cycle2026277@01:53）②conftest 登记 `src.core.adaptive.super_learning` ③测试 fixture monkeypatch + stub state 读写（连续实例共享 tmp 会翻转 cooldown 门——纯计算对比必须 stub 状态语义）。

**验证**：111 passed（side_channel 8 + 全家族 9 套）+ 生产 state md5 零变化 + pre_deploy_smoke exit 0 ✅。

**今晚 22:00 生效全景**：任务20（OC 扫描 + M3 路由）+ 任务21（M2 影子裁决 + 护栏 max_cards=1/900→2100s 预算）挂链执行；影子赛道语料开始积累；`edge_promote=false` 下影子 EDGE 只留台账，晋升需客户显式开闸。

---

---

## 0. 客户四项指令 → 落地映射（2026-10-19 14:45 核验版）

| # | 客户指令 | 落地物 | 状态 |
|---|---|---|---|
| 1 | OC 加入「可决策」子模型，为自学习侧供 | `src/core/observability/oc_decision.py`（OcDecision artifact + 证据聚合 + admission 对照 + 假设池）+ `scripts/run_oc_decision.py` + 主链任务20 | ✅ A1/A2；**侧供=供给侧闭环**（artifact/hint 产出+主链 sweep），自学习**消费端**未读 OC 产物（诚实边界，需 D 决策点拍板是否扩统一学习契约读源） |
| 2 | OC 不受 i.i.d. 约束，完全具备「越狱」学习 | `config/shadow_gate_config.json`（3/4 站点 observe=true / **apply 无键恒 false**）+ `HypothesisPool`（claim_type 自标注 + adjudicate 路由）+ `oc_shadow_to_hypothesis.py`（影子→假设池自动桥） | ✅ A3；4 挂点实核：signal_gate:299 / direction_arbiter:386 / experiment_runner:323（src/research/） / outcome 回填 auto_scheduler_v8:4999；**生效需今晚 22:00 主链新进程** |
| 3 | 审查 OC 与主链贯通（各自为战疑点） | 贯通性审计报告（独立交付）+ **主链接线已完成**（任务20 `oc_decision_sweep` + 任务21 `direction_admission_shadow`，config-gated 默认 OFF，接线回归锁 8 用例） | ✅ 审计+接线完成；默认 OFF（开 config 后下周期挂链） |
| 4 | 大范围探索→长期实战→收敛 | `src/core/observability/oc_exploration.py`（三维搜索 + 策略基因组 + 元层评分黑名单闸门）+ `oc_genome_replay.py`（真实 span 流回放 + shadow_history 长期实战积累 + rejected_proposal_score 真实数据源） | ✅ A4+缺口③；40/40 genome scored 且 shadow_runs≥1；拓扑维仍 4 硬编码变体（真搜索空间待 M2 接线后开放） |

---

## 1. 交付物清单（6 个新文件 + 3 处最小改动）

### 新增文件

| 文件 | 职责 | 行数 |
|---|---|---|
| `src/core/observability/oc_decision.py` | OC Decision Core：证据聚合（4 在跑通道）/ 方向卡只读 / OcDecision artifact / admission 离线对照 / 假设池 / 落盘 + 总线广播 | ~430 |
| `src/core/observability/oc_exploration.py` | 大范围探索引擎：三维搜索空间（训练参数 × 学习率 × 逻辑拓扑）/ 策略基因组 / 元层评分（黑名单闸门）/ 候选池 | ~250 |
| `scripts/run_oc_decision.py` | 离线入口（dry-run 默认 / `--write` / `--date` 回溯 / `--explore N` / `--hypotheses`） | ~170 |
| `tests/unit/test_oc_decision.py` | A1/A2 测试（17 用例） | ~230 |
| `tests/unit/test_oc_exploration.py` | A4 测试（含黑名单参数化，10 用例） | ~120 |
| `tests/unit/test_oc_jailbreak_boundary.py` | **硬边界回归锁**（8 用例）：observe 开/apply 关、OC_APPLY_ENABLED=False、direction_cards 台账零写回、禁预测指标 | ~130 |
| `config/shadow_gate_config.json` | A3 影子 observe 开关（3/4 站点开，apply 恒 false） | 9 |

### 最小改动（3 处）

| 文件 | 改动 | 风险 |
|---|---|---|
| `tests/conftest.py` | `ISOLATION_TARGET_MODULES` 追加 3 项（oc_decision / oc_exploration / shadow_track_registry） | 零（测试基建） |
| `config/scheduler_config_v8.json` | 追加 `oc_decision` 节（**enabled=false**） | 零（默认 OFF） |
| `src/core/analysis/shadow_track_registry.py` | `_DEFAULT_PATH` → `SHADOW_TRACK_REGISTRY_PATH`（全大写 + 默认参数改调用时读取）—— **隔离缺陷修复**，见 §3 | 低（改名 + 语义等价） |

---

## 2. 硬边界落地（客户拍板项 → 代码级保证）

| 硬边界 | 代码位置 | 验证方式 |
|---|---|---|
| 绝不写 direction_cards 台账 | `oc_decision.py` 无任何写该目录的代码路径 | `test_b5`：跑完整流程后台账逐字节不变 |
| 绝不伪造 EDGE_DETECTED | artifact 只有 `suggested_verdict`（建议）字段，无 `gate_verdict` | `test_c9` |
| OC_APPLY_ENABLED 恒 False | 本批代码零引用该常量 | `test_b3` + pre_deploy_smoke ⑥ |
| 影子 observe 开 / **apply 绝不开** | `config/shadow_gate_config.json` 无 apply 开启 | `test_b2` + `test_b4` |
| genome 评分**禁预测指标** | `oc_exploration.py:_check_metrics` 黑名单闸门（raise ValueError） | `test_g6`（9 参数化）+ `test_b7`（中文键） |
| 生产 HPO 逐位不变 | 本批零改动 `hyperparam_tuner.py` 与 `best_hyperparams.json` | `test_g9`（不产生配置文件） |
| dry-run 默认零变更 | `run_oc_decision.py` 无 `--write` 不落盘 | 脚本实跑验证 |

---

## 3. 顺带修复的隔离缺陷（O-8 型，A3 启用才暴露）

**现象**：启用影子 observe 后，`pytest -k signal_gate` 触发 `shadow_propose` ⇒ **真实写生产** `models/shadow_tracks.json`。

**根因（两层）**：
1. `shadow_track_registry.py` 的 `_DEFAULT_PATH` 是**混合大小写**，而 conftest `_is_write_path_attr` 要求 `name == name.upper()` 才反射 ⇒ 漏网；
2. 该常量被用作 `__init__(self, path=_DEFAULT_PATH)` **默认参数**——导入时求值，monkeypatch 改模块属性也来不及。

**修复**：改名 `SHADOW_TRACK_REGISTRY_PATH`（全大写 + `_PATH` 后缀）+ 默认参数改 `None` 调用时读取 + conftest 登记。三层齐备后实测：`pytest -k "signal_gate or shadow"` 50 passed 且**生产零写入**。

> 教训（已记忆）：**「启用才暴露」型隔离漏网**——某模块长期处于关闭态（config 缺失 ⇒ 恒 False），其写路径从未被触发，隔离清单的缺口被掩盖；一旦启用即现形。判定隔离完备性不能只靠「当前不写」。

---

## 4. 实跑验证记录

### 4.0 全量单测发现：**他人（并行会话）引入的生产写入**（须人工处置）

全量 `pytest tests/unit/` 跑完，O-8 哨兵抓到 1 项 `[HARD]` 生产写入：

```
[HARD] logs/audit_recheck_pytest_stdout.log size 88->88
```

**定位结论（与本批改动无关）**：
- 写入源：`scripts/pre_cycle_deep_audit.py:533-540`（`_recheck_pytest_full` 内的 DIAG 落盘）；
- **HEAD 版本该文件 0 处 `audit_recheck_pytest_stdout`**，工作树 1 处 ⇒ 是**并行会话未提交改动新引入**；
- 触发路径：`tests/unit/test_pre_cycle_rvr.py:360/374/386/397` 调用 `audit._recheck_pytest_full()`——测试 mock 了 `subprocess.run` 但**未 mock DIAG 文件写** ⇒ 测试真实写生产。

**处置建议（未代改，属并行会话文件）**：该测试应把 `_diag_path` 也重定向到 tmp（或 mock `write_text`）。本批代码经 md5 前后快照验证**零生产写入**（见 4.2）。

### 4.1 离线脚本 dry-run（生产实数）

```
① 通道证据聚合：regret/experience_replay/orientation_head/signal_gate 全部 present=True
② 方向卡候选（只读）：5 张（全 L0_OBSERVE / BELOW_GATE / applied=False）
③ admission 离线对照：0 条被裁决（5 张卡中 L1 候选 0 张，L0 不进准入门，fail-closed）
④ OcDecision artifact：5 条（admission 已挂入）
⑥ 大范围探索：5 条基因组；✅ 黑名单闸门生效（拒 top8_accuracy）
⑦ dry-run：未落盘、未广播
```

### 4.2 三件套

| 项 | 结果 |
|---|---|
| `compileall`（6 新文件） | ✅ OK |
| `pre_deploy_smoke.py` | ✅ **exit 0**（⑥ OC 双门离线不变量：开关 OFF 零回写 / MDE(59)=0.1458 / 空数据拦截 / 保守分类 OK） |
| 新增用例（43） | ✅ 43 passed |
| 回归：OC + 影子 + 准入 + O-96 锁（80） | ✅ 123 passed（合计） |
| 生产零写入（前后 md5 快照） | ✅ 一致 |

---

## 5. 未做项与理由（须客户知晓）

| 未做 | 理由 | 前置 |
|---|---|---|
| **R1/R3 主链贯通接线**（OC state 进统一学习契约） | O-78 预检发现**并行会话正在活跃编辑** `auto_scheduler_v8.py` 等 20 个生产 .py（`conformal.py` 06:25 仍在改），此时改主链冲突风险高 | 并行会话提交后，以 config-gated sweep 接线（`oc_decision.enabled` 已预留，默认 false） |
| **方案 B**（进入准闸门让 L0 卡升 L1） | 触及生产预测路径；`soft_bias_enabled=true` 一旦产 EDGE 卡立即生效并旁路 regret 学习成果（§3.5/C8） | 客户显式授权 + baseline 口径修复 + 影子对照（M2） |
| **direction_card 恒 L0 硬编码** | Q3 铁律所在，非本轮范围 | M2 客户授权 |
| **自动 commit** | O-78 红线：不得自动 commit 工作树 | 人工确认后提交 |

---

## 6. 生效方式与后续

- **本轮改动全部为 .py/配置/测试**，默认下一周期 **22:00** 新进程加载生效；
- `oc_decision.enabled=false` ⇒ 主链行为逐位不变；离线入口 `scripts/run_oc_decision.py` **随时可用**（dry-run 默认，零风险）；
- 影子 observe 已开 ⇒ 下一周期起，4 站点中被否决的提案开始积累语料（`models/shadow_tracks.json`），组序贯裁决有了样本来源；
- 建议客户拍板 D8–D14（见决策菜单）后，再议 R1/R3 接线与方案 B 立项。

---

## 7. 附：改动文件索引

```
新增：
  src/core/observability/oc_decision.py
  src/core/observability/oc_exploration.py
  scripts/run_oc_decision.py
  tests/unit/test_oc_decision.py
  tests/unit/test_oc_exploration.py
  tests/unit/test_oc_jailbreak_boundary.py
  config/shadow_gate_config.json
改动（最小）：
  tests/conftest.py                        (+3 登记项)
  config/scheduler_config_v8.json          (+oc_decision 节, enabled=false)
  src/core/analysis/shadow_track_registry.py  (隔离缺陷修复: 改名 + 默认参数)
```

*本报告所有结论经实测；未修改任何生产主路径逻辑；未自动 commit。*

---

## 8. 增补四：edge_promote 开闸判定写入每日 06:20 复检（15:40–16:10）

客户指令：「唯一待您未来拍板的是 edge_promote 开闸时机（等影子 EDGE 数据）。这一条需写进 PL5 日循环每日 06:20 复检，让人工智能自行判定开闸时机。」

**设计原则**：判定规则全部预注册固化在检测器代码里，复检 AI 只执行不裁量 —— 防逐日主观漂移与 p-hacking（与 i.i.d. 科研纪律同构：先注册假设，后看数据）。

### 8.1 交付物

| 文件 | 内容 |
|---|---|
| `scripts/_recheck_edge_promote_gate.py`（新增 ~430 行） | 只读检测器（默认）+ `--apply` 动作模式；纯标准库零依赖 |
| `tests/unit/test_edge_promote_gate.py`（新增 21 用例） | 规则行为锁 + O-8 生产零写入锁 + --apply 动作锁 |
| `C:/Users/Administrator/.workbuddy/skills/pl5-daily-recheck/SKILL.md`（3 处） | §2 判据新增 #8、§3 白名单唯一例外（授权来源+单键边界）、新增 §10 专节（verdict→动作映射） |

### 8.2 预注册判定规则（R1-R6 全过 → OPEN_NOW）

| # | 规则 | 阈值 | 依据 |
|---|---|---|---|
| R1 | 数据充分性 | 影子有效裁决 ≥30 条 | max_cards=1/周期 ⇒ 最早约 30 天后才可能满足；冷启动 INSUFFICIENT_DATA 是正常态 |
| R2 | EDGE 存在 | gate_verdict_shadow=="EDGE_DETECTED" | 任务21 影子台账 |
| R3 | 显著性复核 | n_paired≥50 且 fdr_q<0.05 且 p_perm<0.05 | **显式数值复核不信任 verdict 单字段**（防上游语义漂移）；对齐 constants.py N_MIN=50/FDR_ALPHA=0.05 |
| R4 | 复现性 | 同 knob 合格 EDGE 跨 ≥2 个周期（台账文件日期去重） | 单日 EDGE 可能是当日数据偶然 |
| R5 | 口径一致 | 合格 EDGE 行 baseline=="applied" | 生产消费口径=applied 权重；已知盲点：applied 文件缺失回退 default 时台账仍记 applied（auto_scheduler_v8:4896-4908），检测器无法区分 |
| R6 | 卫生间隔 | 距门台账最近 OPEN/CLOSE ≥7 天 | 防开-关振荡；**R6 只 gate 开闸不 gate 撤销**（撤销=fail-closed 方向随时可做） |

**C1 对称撤销**：config edge_promote=true 且自最近 OPEN 后新增裁决 ≥10 条且 EDGE=0 → CLOSE_NEEDED（信号消失）；C2 人工指令在检测器外。

### 8.3 动作语义与安全护栏

- **verdict 四态**：OPEN_NOW / HOLD（显式原因码）/ INSUFFICIENT_DATA / CLOSE_NEEDED。
- **退出码**：0=状态一致（含 --apply 成功）；2=需要动作（未 --apply 或失败）；3=无法判定（config 缺失/窗口拒绝）。
- **--apply 护栏**：①仅 05:30–20:00 窗口（K-11 黑窗 22:00→次日 20:15）；②写前自动备份 `config/*.bak_<ts>`；③临时文件+回读校验（单键翻转、顶层键数不变）后 `os.replace` 原子替换；④台账 `logs/oc_decisions/edge_promote_gate.jsonl` 记 OPEN/CLOSE（EVAL 仅 verdict 变化时追加，防膨胀）。
- **台账 schema**：`oc.edge_promote_gate/1.0`；影子台账 `oc.m2_admission_shadow/1.0`（任务21 产物）。
- **生效路径**：--apply 落地后下一周期 22:00 主链新进程加载 config → 任务21 晋升通道激活（EDGE → write_card -sp 追加行 → 既有 apply_training_guidance/soft_bias_for_inference 自动消费）。

### 8.4 验证

- 编译 ✓；ruff 两文件 0 告警 ✓；定向回归 **21 passed** ✓；
- 生产只读冒烟：冷启动 INSUFFICIENT_DATA + exit 0 + 生产零写入 ✓；
- 测试全程 tmp 注入（CONFIG_PATH/SHADOW_DIR_PATH/GATE_LEDGER_PATH 三常量 monkeypatch），生产 config md5 零变化、logs/oc_decisions/ 无残留 ✓。

### 8.5 实施中修正的缺陷（自查 + trust-but-verify）

1. **R6 判定缺口（自查抓获）**：首版 R6 只记录规则位未参与 verdict 判定（R6=False 仍 OPEN_NOW）→ 修为冷却期内 HOLD。
2. **测试数据时序倒置（pytest 抓获）**：C1 用例的 OPEN 时刻早于 EDGE 行 → EDGE 被算进「OPEN 后新裁决」→ C1 永不触发。语义修正：OPEN 必然发生在触发它的 EDGE 之后（时序三段：EDGE(NOW-5d/4d) < OPEN(NOW-3d) < late 观察行(NOW-1d)）。
3. **跨盘符 relpath 崩溃（pytest 抓获）**：`os.path.relpath(bak, ROOT)` 在 tmp(C:) 与 ROOT(F:) 间抛 ValueError → 加 `_display_path` 兜底退回绝对路径。
4. **C1 撤销不受 R6 约束的测试语义确认**：R6 冷却期内 C1 依然强制 CLOSE（撤销是安全方向）—— test_c1_signal_gone_close_needed 固化该语义。

### 8.6 已知边界（诚实声明）

- **R5 盲点**：baseline=applied 回退 default 时台账失真（上游缺陷，检测器侧无法修复，已在 docstring 声明；治本属任务21 改进项，需客户拍板——建议任务21 回退时在台账行补 `baseline_effective` 字段）。
  - **【16:20 已治本】**（客户「继续执行任务」核销驱动）：任务21 台账行补 `baseline_effective` 双记（applied 缺失/解析失败回退时 =default，含原缺失分支静默无 warning 的补告警）；检测器 R5 升级为 `_row_baseline()` 优先消费 effective、旧行回退 baseline；新增测试 2 例（effective=default 拒放行 / effective=applied 放行）⇒ 31 passed。
- **R1 时间量级**：max_cards=1/周期 + 每日 1 轮主链 ⇒ R1≥30 条 ≈ 30 天起（若影子台账逐日 1 行）。加上 R4-R6，**最早 2026-11 中下旬才可能 OPEN_NOW**；且 i.i.d. 实证下 R2（EDGE 存在）大概率长期不满足 ⇒ 该检测器绝大多数日子输出 INSUFFICIENT_DATA/HOLD（预期常态，非故障）。
- 规则阈值（30/50/0.05/2周期/7天/10条）改动属门限设计，须客户拍板另立项；复检轮内禁改。

---

## 9. 增补五：全面解除 i.i.d. 约束限制（15:55–16:15，客户指令）

客户指令：「必须全面解除i.i.d.约束限制」。

### 9.1 全仓侦查结论（trust-but-verify，~80 命中逐分类）

**行为层 i.i.d. 硬约束 = 0 处。** V10.8 摘帽改造已完成架构开放：

| 证据 | 结论 |
|---|---|
| `iid_holds`/`iid_breakout_alert` 全仓仅 3 处消费：monitor 落盘 + signal_gate.load_runtime_conclusions 纯透传（docstring 明示「不做行为改变，消费方自行决定」） | **无任何 `if iid_holds` 行为分支**——i.i.d. 状态是可观测信息，不是开关 |
| `iid_breakout_monitor.py`（「摘帽后的真正闭环」） | i.i.d. 被实现为**可证伪零假设**：6 透镜持续 FDR 检验，breakout_alert → 建议接入生产候选（auto_scheduler_v8:5650-5692 + regime 三态闭环） |
| `feedback_learning.py:214-222` TARGET_TOP8=0.80 | **下界防退化检查**（`< TARGET-TOL` 才告警），高于基线零压制 |
| `o46_rank_signal_monitor.py` T3 假设 | 检验的正是「Top-8 命中率 > 0.8」——**检测超越本身** |

### 9.2 解除项一：预设性决定论表述中性化（5 处）

这些表述会让复检 AI 与后续会话**先验地**认定「信号不可能存在」，是残余约束的实质：

| 文件:行 | 原表述（决定论预设） | 改后（中性） |
|---|---|---|
| `auto_scheduler_v8.py:4844` | 「i.i.d. 实证下 EDGE 概率≈0 ⇒ 本通道大概率永不触发」 | 「EDGE 是否存在由影子数据+双门检验说话，本通道只保证管道就绪，不设先验」 |
| `conformal.py:4` | 「彩票开奖序列已被验证为**完美** i.i.d.」（purge 工具漏网） | 「可证伪的零假设，由 6 透镜持续检验，截至当前未显出可拒绝证据」 |
| `calibration_loop.py:9` | 「i.i.d. 下不存在可纠的漂移」 | 「不由本模块预设其不存在；漂移由监测链持续检验，检出则另行立项」 |
| `o46_rank_signal_monitor.py:7` | 「预期态 = 永远锁住 = 正确稳态」 | 「零假设成立时预期不达门；达门 = 值得认真对待的发现（走预注册处置链）」 |
| `_recheck_edge_promote_gate.py:263` | 「（i.i.d. 实证下属预期常态）」 | 「（无信号期的检验常态，非预设结论）」 |

### 9.3 解除项二：IID_CEILING 天花板语义清零

`IID_CEILING` → `HIT_BASELINE`（4 文件 16 处变量 + json 落盘键 `iid_ceiling` → `hit_baseline` 5 处）：`cps_ab_experiment.py` / `prediction_archive.py`（双定义）+ `cps_window_sweep.py` / `optimize_yield.py`（import 链）全同步。其实际用法一直是下界参照（`< 基线-0.05` 才告警），清的是「天花板」措辞残留。

### 9.4 保留并申明边界：统计纪律 ≠ i.i.d. 约束（不可解除项）

| 保留项 | 为什么不是 i.i.d. 约束 |
|---|---|
| FDR-BH / 置换检验 / N_MIN / check_reachability | 置换检验**对分布自由**（零分布由打乱数据构造，不预设 i.i.d.）——它是多重比较假阳性纪律。数据若真有信号，这些门照样放行；解除它们 = 允许任意噪声进生产，反科学 |
| 零假设=i.i.d. 的检验范式（window_drift / delta_pattern / hot_reversion / clustering_test 等 ~15 处） | 统计学正确姿势：证明「有信号」必须拒绝零假设。这些是**检测器本身**，正是寻找非平稳性的工具 |

### 9.5 ⭐ 顺手抓捕真 bug（ruff 净增审计驱动）

- **任务21 `n_promoted` 未初始化**（`auto_scheduler_v8.py:4993 +=1` / `:5017` result 引用，`:4916-4918` 初始化块缺失）→ F821。**后果：今晚 22:00 任务21 首跑必 NameError**（被外层 except 吞成任务失败标记）。已修（`:4919` 补 `n_promoted = 0`）。
- `:4073` `from src.research import production_logics` 为刻意副作用 import（`@register_logic` 注册）→ 加 `# noqa: F401` 显式化意图。
- `:6712` F401 属 HEAD 存量，不动。

### 9.6 验证

py_compile 9 文件 ✓；ruff 净增审计（HEAD 基线 24 错 → 改后 26，净增 F821/F401 均已处置，存量不动）✓；**53 passed**（edge_promote 21 + wiring 8 + 归档链 24）✓；pre_deploy_smoke exit 0「今晚 23:01 可安全加载新代码」✓。

**生效**：今晚 22:00 主链新进程加载（任务20/21 挂链 + 全部中性化表述随 bytecode 生效）。
