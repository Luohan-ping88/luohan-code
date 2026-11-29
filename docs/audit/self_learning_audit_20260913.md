# 智能自学习子系统 — 产出-消费可达性深查与优化方案报告

> **版本**: v1.0 ｜ **日期**: 2026-09-13 ｜ **性质**: 审查证据报告（不产物，供 SDD Spec v5 评审轮次 3 使用）
> **方法**: 对 `src/core/self_learning.py`、`src/core/self_learn_guidance/`、`src/core/learning/experience_replay.py`、`src/core/fusion/window_winners_fusion.py`、`src/core/models/enhanced_predictor.py`、`src/app/auto_scheduler_v8.py` 全链路只读核查 + `logs/` 运行时台账实证（direction_cards、soft_bias_ledger、counterfactual_ledger、self_learning_param_changes、window_winners_fusion、experience_replay_policy、applied_strategy_weights、phase2_ab_experiment）。

---

## 1. 结论摘要

自学习系统的"决策大脑"由 **14 类建议产出 + 5 类落地介质** 组成，但**真正闭合并影响生产预测的只有 1 条链路**（经验再平衡 ensemble_weights）；另有 1 条半闭环存疑（parameter_* 超参，写入在案但目标值每周期不累积）、1 条半闭环但只降不升（experience_replay）、1 条接线但恒短路（K5 训练指导）、2 条断头路/影子（fusion_action、short_window_break 建议）与 1 条空转（方向卡软偏置 110/110 全拒），以及 5 个"产出后无任何消费分支"的观察型类别（changepoint_insight / polarization_state / direction_arbiter / regime_exploiter / local_state_kinetics）。

**一句话**：决策大脑"思考产出的多，落地生效的少"——1/14 类别真正闭环，且其余通道多数是**结构性**空转（门控数学不可能通过/值不累积/无 apply 分支），而非偶发。

---

## 2. 全链路产出-消费可达矩阵

| 产出类别 | 生成器 | 门控 / 过滤 | 落地介质 | 生产消费方 | 可达判定 |
|---|---|---|---|---|---|
| parameter_*（max_depth/n_estimators/lr 等） | `self_learning.py:1410-1515` 规则表（0.74/0.77 并趋势） | conf≥阈值(0.55±自适) + prio≤2 + pending + 7 天新鲜度（L3905-3965） | `config/model_config.yaml`（S8: L3727-3806, config.set/save） | training 装配读取 model_config.yaml（`config.py:107`；tuner 驻 trap 由 research_to_training_bridge 修复 L2562-2585/L3719-3725） | **半闭环·存疑**：09-06~09-12 真实落地（SUG-E391B1DD 等 7 条），但台账中 **old 恒=100、requested 恒=130、final 恒=120**（09-06/07/08 三日相同）→ 值不累积，疑似配置被每轮重置/覆盖 |
| ensemble_weights | `self_learning.py:2228-2312` 弱模型(rate<0.30, n≥5) | 同上（pro bridge: A/B gate） | `logs/applied_strategy_weights.json`（L3516-3540） | `enhanced_predictor.py:1923-1949` predict 前读取，**受 phase2 A/B `running` 门控**（L1858-1876） | **闭环 ✅**（唯一真实落地）：SUG-3A7DFBA7 09-08 将 stacking 0.25→0.2236；已生效 5 天未复核 |
| experience_replay | `self_learning.py`（apply_suggestion→sync_experience_replay_policy，`experience_replay.py:504-559`） | by_model 饱和判据（**boost 需 n≥12002 数学不可达**；降权任一次 miss 即触发） | `logs/experience_replay_policy.json` | `enhanced_predictor.py:1951-1997`（**无 A/B 门控**，有界调整 [0.03,0.60]） | **半闭环·单边死门**：decisions 恒空；通道只降不升，且从未产出 |
| fusion_action | `self_learning.py`（fusion 建议，L3097+） | prio 豁免已修（L4031-4035）；但需 `action=set_fusion_choice` 合法 choice | `logs/fusion_policy.json`（L3613-3640） | `window_winners_fusion.load_fusion_policy`（L43-70）→ `fuse_current_period`；**但调度侧纯影子**：`auto_scheduler_v8.py:5009` "不覆盖生产 prediction"，生产 predict 不消费 | **断头路（影子）**：policy_source=SUG-473B01F9 已写出 choice=blend（09-13 04:17），但仅进报告/复盘 |
| short_window_break（建议） | `self_learning.py:2314-2398` | — | 无 apply 分支（PRD 自证） | 无 | **断头路（建议面）** |
| 短窗实时混合（非建议） | `StructuralBreakMonitor` 状态 | breakout_detected + level∈{high,mid} + S 归一化 α≤0.20 | 直接进入 predict 概率分布 | `enhanced_predictor.py:2000-2050` + **调用点 L2458** ∈ predict 主路径 | **闭环·低频 ✅**（诚实：稳态 breakout_detected=false → α=0） |
| 方向卡 L1 软偏置（K1~K3 卡） | 卡生成（每日 110 卡 = K1×44/K2×22/K3×22/K5×22） | `guidance_bridge.py:94-127` 仅收 EDGE_DETECTED；FDR-BH+置换双门 | `logs/direction_cards/*` | `soft_bias_for_inference`（L269-307）→ predict(model_weights)（`auto_scheduler_v8.py:5019-5034`） | **空转 🔇**：近三日 110/110 `BELOW_GATE` → 恒返回 (None,None)；台账 64 行 soft_bias 全部来自测试伪造卡 DC-K1-1/2/3 |
| K5 训练侧指导 | `guidance_bridge.py:341-` | `k5_training_enabled=false`（恒） | mc 字段白名单 | training 装配接线 `auto_scheduler_v8.py:2755-2759` | **接线但恒短路**（铁律默认 OFF，逐样本不变） |
| changepoint_insight / polarization_state / direction_arbiter / regime_exploiter / local_state_kinetics | 各生成器 | — | 无 apply 分支 | 无 | **断头路（纯观察）**：09-12 counterfactual 记录均"仅记录"（SUG-186CE9F1 / SUG-7D91B02D 等） |
| feature_action / feature_enhancement / strategy_incremental | 生成器 | 同上 | config/台账 | 见 apply_suggestion 分支（feature_action 落盘 L3609+） | **半闭环**（09-12 adopted: SUG-AA850BD9/SUG-E644BBD0/SUG-6E136C2B）— 消费端值域影响待 Task-15 复核 |

---

## 3. 关键断链 / 死门证据（带位置）

- **L-1 方向卡空转**：`direction_cards_latest.json`（09-13）110/110 `BELOW_GATE`；09-11/09-12 同（jsonl 结构核验）；卡内 `state_signature.short_window_break.breakout_detected=false, n_primary_significant=0`。
- **L-2 参数值不累积**：`self_learning_param_changes.jsonl` 72 行中 7 行真实建议（SUG-E391B1DD 等）全部为 `old=100 / requested=130 / final=120`（09-06~09-08 三日逐日相同）；65 行 SUG-TEST（测试注入，09-13 11:13~15:46）。已知陷阱：`research_to_training_bridge.py:11` 声明"self-learning 写 model_config.yaml 被 tuner 每轮覆盖成影子配置"已由 bridge 修复——**需确认 bridge 链路在日循环实际生效**。
- **L-3 ensemble 唯一闭环但停止更新**：`applied_strategy_weights.json` 09-08 22:17 后无新建议（弱模型证据未再出现 或 状态锁）；A/B `running` 自 08-24（`phase2_ab_experiment.json` updated_at 未变，20 天无 evaluate/promote/pause）。
- **L-4 experience_replay 提权死门**：`experience_replay_policy.json` 自证 boost 需 lower(n,n) 闭合数 n≥12002；degrade 任一次 miss 触发（11/12→upper 0.9851<0.99968→−0.02）。
- **L-5 fusion_action 影子**：`window_winners_fusion.py:12` "默认影子运行：不覆盖 final_prediction.json"；调度 L5009 "纯影子：不覆盖生产 prediction"；但 policy 09-13 04:17 已写 choice=blend（SUG-473B01F9）→ 始终停 blend 态，仅为报告。
- **L-6 短窗双轨**：建议类无 apply（PRD `docs/PRD_selflearn_guided_training_20260911.md:40-56` 自证"产出后无消费通道"）；实时直连通道 `enhanced_predictor.py:2458` 在主预测内，稳态 α=0。
- **L-7 门控漏斗实测**：`counterfactual_ledger.jsonl` 178 行（09-12）显示真实过滤行为——short_window_break(conf0.7,prio1) 因"优先级不足 1<2"拒；local_state_kinetics(conf0.5) 因"置信度不足 0.5<0.55"拒；parameter_n_estimators/feature_enhancement/strategy_incremental(conf 0.55-0.65, prio2) 采纳。

---

## 4. 门控死板 / 硬编复核（在 v5 §5 G/H 基础上新增）

| 编号 | 新增判定 | 证据 |
|---|---|---|
| G-7 | **优先级阶梯把观察类建议全挡在"仅记录"**：prio=1（REGULAR/观察类）在 `priority_threshold=2` 下永不 auto-apply，且这些类别**本身也无 apply 分支** → "决策大脑"产出 5 类建议只入报告 | `counterfactual_ledger` SUG-186CE9F1/SUG-7D91B02D/SUG-80479843；`apply_suggestion` 分支清单 |
| G-8 | **参数通道值不累积**：generator 读到的"current"恒为默认 100，应用 130→120 后下周期仍 100 → 不存在长期累计优化轨迹 | `self_learning_param_changes.jsonl` 三日同值 |
| G-9 | 短窗建议与实时直连双轨语义分叉：同一边缘结论（breakout）既走建议（无消费）又走 blend（直连），易误导观测 | L-6 |
| H-8 | `fusion_action` 消费端默认影子、`_consume_policy` 存在但生产预测不经由它 | `window_winners_fusion.py:281-295` |

---

## 5. 影响评估："决策大脑"实效画像

| 维度 | 现状 |
|---|---|
| 建议类别数 | 14 |
| 有 apply 分支 | 6（parameter_* / ensemble / experience_replay / fusion_action / feature_action / 部分 model-*） |
| 真实进入生产预测 | **1（ensemble_weights）** + 短窗直连（低频） |
| 对融合权重实际影响 | 2026-08-24~09-08 期间有效（SUG-3A7DFBA7 曾改权重）；09-08 后冻结 |
| 影响是否被验证 | 否：A/B 实验 running 20 天无 evaluate；SUG-3A7DFBA7 无战绩复核 |

**风险定性**：决策大脑"能想、会写"，但"说了没人听（观察类断头路）""说了不可达（方向卡双门 100% 拒）""说了不生效（参数值不累积存疑）""说了失效（A/B 冻结 20 天）"——这正是用户所述"没有灵魂的机械执行工具"风险的实证版。

---

## 6. 优化方案（按杠杆排序，决策点 D-16~D-20）

| # | 方案 | 内容 | 关联决策 |
|---|---|---|---|
| P-1 | **参数通道值固化复核（最高优先，先查后修）** | ①确认 `research_to_training_bridge` 在日循环是否真实生效（L2562-2585/L3719-3725 的调用与 `research_lock_enabled=true`）；②定位 generator 读取的 ModelConfig 与训练读取配置是否同源（"old 恒 100"根因）；③新增单测断言"应用后下一周期 current 值同步"，杜绝值不累积 | D-16 |
| P-2 | **方向卡降载 + 双门状态化**（承接 D-12） | 连续全拒窗口降频采样；记录双门通过率统计，替代"110 卡全拒零信息" | D-12 |
| P-3 | **经验回放判据改写**（承接 D-11） | 饱和型 by_model → 非饱和口径，提权可达；单测"构造提权可行用例" | D-11 |
| P-4 | **断头路类别治理** | changepoint/polarization/direction_arbiter/regime/local_state_kinetics：①移出"待应用建议"面归入"观测报告"分类（推荐）或②为每类新增 apply 分支；同时将 short_window_break 建议转为观测报告（实时直连保留） | D-17 / D-19 |
| P-5 | **fusion_action 显式影子化** | 保持不覆盖生产（客户 2026-08-24 语义），但：①文档显式标注"影子决策仅进报告"；②新增"影子→生产"的显式晋级开关（A/B promote），杜绝"形同虚设"误判 | D-18 |
| P-6 | **A/B 生命周期与 SUG 复核**（承接 D-14/D-15） | TTL/自动 evaluate；SUG-3A7DFBA7 战绩复核 → 无改善 rollback | D-14/D-15 |
| P-7 | **记账强化** | counterfactual_ledger 已为 RDD 机理（保留）；补充"参数值未固化"断言监控；方向卡通过率日报 | D-20 |
| P-8 | **K5/硬编豁免维持** | 不解除（客户铁律），仅文档化 | X-11 |

---

## 7. 待确认决策（并入 Spec v5 Q-14~Q-16）

- **Q-14**：P-1 参数通道复核——允许动代码定位根因（只读排查+单测）？（推荐，先查后修，不出业务行为变更）
- **Q-15**：P-4 断头路类别治理方式——统一归"观测报告"（推荐，低风险）还是为 5 类观察建议逐一新增 apply 分支（高风险）？
- **Q-16**：P-5 fusion_action——维持"影子+显式晋级开关"（推荐）还是本期接入生产预测（需独立评审）？

---

## 8. 证据索引

本报告引用的运行时文件均在 `logs/` 与 `models/`：direction_cards_latest.json / soft_bias_ledger.jsonl / counterfactual_ledger.jsonl / self_learning_param_changes.jsonl / window_winners_fusion.json / experience_replay_policy.json / applied_strategy_weights.json / phase2_ab_experiment.json / learning_history.json（models/）。代码证据如文中 文件:行号 所示。

## 9. 硬限/硬顶固化审计（评审轮次 4，2026-09-13）

**客户问题**：前期为控制自学习"激进行为"设置的硬顶/上限，是否在进化中固化成硬编、完全锁死模型能力？

**四分类清单**（G=护栏 / C=天花板 / D=死门 / E=已去硬化）：

| 类 | 限制 | 位置 | 现状 | 处置 |
|---|---|---|---|---|
| G | S8 单步限幅 0.20 / 累计漂移熔断 0.60 | `self_learning.py:191-193, 3408-3447` | 字面量，无配置通道 | 参数化（D-21） |
| G | 软偏置预算 EPS_CARD=0.05 / EPS_CYCLE=0.10 | `constants.py:13-14` | 字面量，无配置通道 | 参数化（D-21） |
| G | 重训阈值动态限 ×5 / ×0.3 | `self_learning.py:859-860` | 字面量 | 参数化（D-21） |
| G | 融合权重调整界 [0.02,0.08]（merit）/[0.03,0.60]（经验）；min_weight=0.05 | `self_learning.py:2089,2130`；`enhanced_predictor.py:1985,3638-3664` | 有界护栏（max_weight 已可动态放宽） | 参数化可配置上限（D-21） |
| G | K5 样本权乘子 [0.80,1.25]、窗口 ±15% | `constants.py:64-67` | 字面量；K5 通道本身恒 OFF | 随 K5 通道一起待启用时再参数化 |
| C | 短窗建议置信度封顶 0.75 | `self_learning.py:2373` | "样本小不夸大" | 校准评审（D-21） |
| C | 告警线 0.77 / 0.74、std 0.25 | `self_learning.py:48-61` | 贴近稳态 0.75 → 慢性假警示 | 收并校准（D-13） |
| D | by_model 提权门 n≥12002 | `experience_replay.py:504-559` | 数学不可达 | 判据改写（D-11） |
| D | L2 硬覆盖 `hard_set_enabled` 恒 false | `constants.py:70-74` | 客户铁律 | 维持（X-11）仅文档化 |
| D | A/B running 20 天无 TTL | `phase2_ab_experiment.json` | 人工依赖 | TTL（D-14） |
| E | 09-06 去硬顶改造：未检出边缘不再压 conf≤0.3 | `self_learning.py:1802-1806` | 已改"基线比对标注"，证据裁定 | 固化为规范（D-21-E） |
| E | max_weight 0.50 由置信度动态放宽 | `enhanced_predictor.py:3664-3667` | 已非写死 | 保持 |
| E | 6 处 env 覆盖（SWB 36h / SUGGESTION 7d / POLARIZATION / ARBITER / REGIME / ADAPTIVE_THRESHOLD） | 各模块 | 已可运维调整 | 保持 |

**多源阈值并存（S6-2）**：`admission_gate.py:32-34`（N_PERM_MIN=200 / FDR_ALPHA=0.05）与 `scheduler_config_v8.json`（n_perm=300 / alpha=0.05）双真源并存 → D-22 收并。

**总评**：直接锁死能力的硬顶为 D 类（经验回放提权、L2/K5 恒禁、A/B 无 TTL），其中 L2/K5 属客户政策；G 类护栏必要但应参数化；C 类贴稳态需校准；系统已存在 E 类去硬化惯例应固化为规范。不存在"全部限制都已硬编"的结论，但"护栏无配置通道"与"多源阈值硬化"是确凿的进化性硬化痕迹。

> **规格关联**：本报告结论已并入 SDD Spec v5（评审轮次 4）：新增 IN-16、D-21~D-22、Task-16、V-27~V-28、Q-17~Q-18。

## 10. 进化性硬化排查与优化方案（评审轮次 5，2026-09-14）

**定论**：进化性硬化**确实存在**，且呈六种机制；更关键的是——**复检摘要中部分"已修复"结论未获证据支持**，需如实纠偏：

| 摘要宣称 | 09-14 实测 | 判定 |
|---|---|---|
| 多源阈值已完成收并 | `admission_gate` 仍读 constants `N_PERM_MIN=200/FDR_ALPHA=0.05`；scheduler_config 仍散点 `n_perm=300/500`；无合一证据 | ❌ 未收并 |
| 参数累计已修复 | `research_lock.json` **不存在**（logs/models/config 全无）→ P-1 合并空锁=未启用；`model_config.yaml` 仍为默认 `n_estimators:100 / max_depth:4`；09-13 22:50 真实周期写仍 `old=100`；09-14 触发 `ALERT_PARAM_NOT_PERSISTED`（expected=10 vs disk=4） | ❌ 未闭环 |
| 方向卡触发 fallback | 全拒窗口台账仅 1 条（09-11/0）→ streak=0<3，fallback **未触发**；今日 30 张系生成侧减量；soft_bias 台账 09-14 仍为测试假卡 DC-K1-1/2/3 | ❌ 未触发 |
| 经验回放全降=正常 | 门数学已修复，但 **detate 全降无"全降保护"，归一化后反抬大权重（0.25→0.2614）**，与"降权弱模型"语义相悖 | ⚠️ 部分 |

### 10.1 六种硬化机制（根因诊断）

1. **常量沉没**：每次"修复/止血"都以模块级字面量落地（S8 单步 0.20/累计 0.60、EPS 0.05/0.10、调整界、`_TOP8_*` 0.74/0.77/0.25、重训 ×5/×0.3、penalty clip 等），从未晋升配置 → 越修越多"看不见的阈值"。
2. **多源漂移**：同一语义量在 ≥2 处定义未知数据。典型案例——**融合权重存在 4 个真源**：`config.py:626 {0.40/0.15/0.25/0.20(4模型)}`、guidance `DEFAULT_MODEL_WEIGHTS {0.28/0.08/0.08/0.14/0.16/0.26}`、auto_scheduler `base_weights {0.25/0.15/0.15/0.10/0.15/0.20}`、`applied_strategy_weights {0.2236/...}`——谁是真基线与修后逐位等价谁比对，无法回答。
3. **一次设置永不回访**：`research_lock_enabled`、`min_deployments=3`、`VALIDITY_HOURS=26`、fallback 阈值 3、A/B `running` 均"设了就忘"（A/B 已 running 21 天无 evaluate/promote/pause）。
4. **铁律与实现张力**：铁律"无双门不落地、绝不注入伪信号" vs fallback 兜底放行 BELOW_GATE 卡（当跟踪恢复 + 3 期全拒即生效，潜在违约）；"bit-level 零变化" vs research_lock 合并改写 config。
5. **观测断链**：`ALERT_PARAM_NOT_PERSISTED` 已触发但无消费者（不阻断/不通知）；`direction_card_gate_stats` 写了无人读；TTL 代码就绪但 evaluate 无自动调度 → 监控成"报警没人管"。
6. **注释哲学与代码不一致**：注释宣称"已摘帽/不先验定义上限"（scheduler_config note 08-24、self_learning L1802/L1829），但 `INFO_CAP` 残留（`enhanced_predictor.py:3087`）、`_TOP8_*` 仍硬编、权重四真源仍在。

### 10.2 硬化清单总表（09-14 复核）

| 类别 | 项 | 出处 | 09-14 状态 |
|---|---|---|---|
| G·护栏（必要，无配置通道） | S8 0.20/0.60、EPS 0.05/0.10、重训 ×5/×0.3、调整界 [0.02,0.08]/[0.03,0.60]、min_weight 0.05 | self_learning/constants/enhanced_predictor | 未参数化 |
| C·天花板（贴稳态） | `_TOP8_*` 0.74/0.77/0.25；短窗 conf 0.75；exp-replay 基线 0.80>实测 | self_learning L48-55/L2373 | 未收敛配置、未校准 |
| D·死门/半死门 | by_model 提权（09-14 已改单位置 0.80 双可达✅，但全降无保护）；L2/K5 恒 false（政策）；A/B running 21 天 | experience_replay/constants/phase2_ab | 部分修复 |
| S·结构性未接线 | P-1 合并读空锁（research_lock.json 缺失）、ALERT 无消费者、TTL 无调度、fallback 跟踪断裂 | auto_scheduler/self_learning/phase2_ab/guidance_bridge | 未闭环 |
| M·多源漂移 | 权重 4 真源、N_PERM 200 vs 300/500、0.74/0.77 双处 | config/constants/scheduler_config/guidance | 未收并 |
| E·已去硬化（正例） | max_weight 动态放宽、OBSERVATION_CATEGORIES 6 类转观察（✅落地）、09-06 去硬顶 | enhanced_predictor/self_learning L199-208 | ✅ 保持 |

### 10.3 优化方案（O-1~O-8，按杠杆排序）

| # | 方案 | 内容 | 关联决策 |
|---|---|---|---|
| O-1 | **常量制度化**（最高优先） | 全部阈值/护栏收进 `direction_guidance` 或新 `self_learning_limits` 配置块，模块只读配置；加静态检查（ruff 自定义或脚本）禁止自学习族模块裸字面量阈值 | Q-19 |
| O-2 | **权重真源合一** | 4 个默认权重收敛为单一真源（`config/model_config.yaml` 或 constants），`base_weights/DEFAULT_MODEL_WEIGHTS/config.py:626` 全部改读；补"逐位等价"回归断言 | Q-23 |
| O-3 | **三态语义标注** | 每个限制必须标注 G/C/D 语义（护栏/天花板/死门）+ 出处 + 最近校准日期，防止"限制变硬编"不可追踪 | Q-19 |
| O-4 | **运行时接线补齐** | P-1 锁缺失排障（research_lock.json 由谁在何处写入→补写盘）；ALERT_PARAM_NOT_PERSISTED 升级为"阻断+告警"；TTL 接入日循环（自 evaluate）；all_reject 统计进 daily_check 报告 | Q-22 |
| O-5 | **S8 直写持久化回归** | 修 S8 写后不一致（当前 disk=4 vs expected=10）；与 research_lock 双写定 last-writer 语义；补"真实周期"断言（非 SUG-TEST） | Q-22 |
| O-6 | **校准循环** | 以实测稳态（top8≈0.75、per-pos coverage、命中率）月度复核 0.74/0.77/0.80/短窗 0.75；建立"阈值漂移台账" | Q-21 |
| O-7 | **铁律边界显式化** | fallback 语义待客户明示（有界兜底放行 vs 铁律禁止），默认 OFF；`hard_set_enabled`/K5 由配置表述取代"代码恒 false"；违约路径加 fail-closed | Q-20 |
| O-8 | **台账清源** | 测试写 ledger 隔离（tmp 路径/独立开关），杜绝 soft_bias_ledger/param_changes 污染生产观测 | — |

### 10.4 新增待决策（Q-19~Q-23）

- **Q-19**：O-1/O-3 常量制度化与三态标注的范围与执行轮次？
- **Q-20**：O-7 fallback 语义（放行 vs 禁止）——建议默认 OFF + 铁律优先？
- **Q-21**：O-6 经验回放基线 0.80 是否按实测 coverage 校准（如 0.75 口径）？
- **Q-22**：O-4/O-5 参数通道修复授权——P-1 锁缺失排障 + S8 写后一致（当前证明未闭环）？
- **Q-23**：O-2 权重真源归属（4 源合一，以哪份为准）？

> **规格关联**：本巡结论待并入 SDD Spec v5（评审轮次 5）→ IN-17（常量制度/校准循环）、D-23~D-25、Task-17、V-29~V-31、Q-19~Q-23（待主理人确认）。

## 11. 方向卡"永远过不了四重门"专项审查与解决方案（评审轮次 6，2026-09-16）

**客户观察**：无论生成多少张方向卡、多少个假设，结论永远达不到准入门（永远 `BELOW_GATE`）。

**平行证据**：检测层与准入层结论分裂——当日卡内 `state_signature.short_window_break.breakout_detected=true / structure_level=high`（监测器报"有结构"），但同一张卡 `gate_verdict=BELOW_GATE`（准入门拒）。

### 11.1 根因（两层结构性死锁，均可用闭式数学证明，不依赖运行数据）

**死锁①：BH-FDR 乘 m 后 q 不可达（主因，直接解释"假设越多越过不了"）**
- 准入代码：`adjudicate` 置换 p 分辨率下限 = `1/(n_perm+1)`；`run_admission_for_cards` 固定 `n_perm = N_PERM_MIN = 200` → **p_min = 1/201 ≈ 0.00498**（[guidance_bridge.py](file:///f:/PL5/src/core/self_learn_guidance/guidance_bridge.py#L672-L679)）。
- 全量 L1 候选（K1+K2+K3 ≈ 104 张/日）走同一 `apply_fdr` 做 BH → 最强候选（rank=1）`q₁ = p₁·m`，需 `p₁ < α/m`。今日 m=104 → 需 `p₁ < 0.00048`，但 p₁ ≥ 0.00498 → **q₁ ≥ 0.52 ≫ 0.05，结构性不可达**。
- 通用判据：**当日 L1 候选 m ≥ ⌈0.05·(n_perm+1)⌉ = 11 时，EDGE 数学上不可能**（`m/(n_perm+1) ≥ 0.05 ⟺ m ≥ 10.05`）。任一周期 L1 卡 ≥11 张即注定全拒——与客户"无论假设有多少"的观察精确吻合。

**死锁②：`n = len(paired)` 可能恒 < N_MIN=50（第一重门即强制拒，待运行时确认）**
- `backtest_paired_diffs` 以 `test_window=20` 产出 pairing 差值 → `n≈20 < 50` → `adjudicate` 置 `insufficient_sample` 强制 `BELOW_GATE`。运行时 evidence 未落盘（`accepted` 摘要与日 jsonl 均无 evidence 字段），此点需在 Task-18 增加 evidence 落盘后复核（死锁①已足以解释现象）。

### 11.2 修复-可达性数学

| 方案 | 条件 | 今日 m=104 是否可达 |
|---|---|---|
| A. 按同族分组 BH（按 knob × 位置分组，组内 m'） | `m' < 11` | 分组到"位置×方向"层后 m'≈8~10 → 临界可达 |
| B. 提高 n_perm 至 ≥2000（p_min=1/2001） | `m < 100` 或 `m/2001<0.05` | m=104 仍不可达 → 需同时分组 |
| C. B+A 组合 | `n_perm=2000` + 组内 m'<100 | 可达，且置换 2000 轮成本可忽略（numpy 向量化） |
| D. 语义分层（推荐组合）：检测层=观察上报（不设门槛），准入层=仅对"已检出"小额候选（≤8/组）做 BH；"检出但未确认"显式标注 `OBSERVED_NOT_CONFIRMED` 进观测报告 | 无 m 放大 | 可达且语义正确 |

**推荐**：C+D 组合——① `n_perm` 从 200 提升（如 2000，成本忽略）；② FDR 族改按「knob × 位置」分组，杜绝把所有 104 张卡当同一族校正；③ 检测/准入分层语义显式化，"检测到但未过准入"不再是静默 `BELOW_GATE` 而是可观测状态；④ 配置期**可达性校验**（`m/(n_perm+1) ≥ α` 即 fail-closed 告警，拦断一切结构性死门——与 09-13 n≥12002 死门同源的教训）。

### 11.3 待决策（并入 Spec 轮次 6：Q-24/Q-25）

- **Q-24**：四重门修复口径——(a) C+D 组合（推荐）(b) 仅提 n_perm(c) 仅分组 BH(d) 仅分层语义？
- **Q-25**：检测/准入分层后，"检出未确认"状态 `OBSERVED_NOT_CONFIRMED` 是否按观测报告归口（与 OBSERVATION_CATEGORIES 同规）？

> **规格关联**：待并入 SDD Spec v5（评审轮次 6）→ IN-18（四重门可达性修复）、D-26~D-27、Task-18、V-32~V-34、Q-24~Q-25。

## 12. 历史 vs 近期数据权重审查（评审轮次 7，2026-09-16）

**客户命题**：历史数据的变化模式只具备参考价值，不应作为决定性因素；最近的数据变化模式才是真正有价值的。

### 12.1 现状量化：系统当前是"历史主导 + 有界近期补偿"

**训练层（决定性层）——近期影响 ≈ 0.28%**：
- `enhanced_predictor.py:1397-1416`：`time_weight_alpha=0.2` 线性斜坡（最新 1.2x / 最早 1.0x），N≈7700 全量历史 → **最近 20 期累计权重占比 ≈ 20×1.2 / 7700×1.1 ≈ 0.28%**。
- 注释自证设计意图：*"严格指数半衰期(100-150期)在 N≈7700 下会丢弃前~6900期、破坏长基线，故用温和斜坡"*——近期敏感是象征性的。
- `model_config.yaml` 无 `time_weight` 键 → 一直用默认 0.2，从未评审调校（"一次设置永不回访"又一例）。

**特征层——长期窗口主导**：rolling 窗口分布 w=100×4 / w=50×1 / w=20×1（[engineer.py](file:///f:/PL5/src/core/features/engineer.py)）；近期敏感特征存在但占比小：`freq_trend`（10 vs 30 差，[elimination_engineer.py](file:///f:/PL5/src/core/features/elimination_engineer.py#L89-L116)）、EMA 族、omission 短窗。

**近期敏感的六层既有机制（清单与实际状态）**：

| 层 | 机制 | 近期决定权 | 当前状态 |
|---|---|---|---|
| 训练 | time_sw 温和斜坡 | ≈0.28%（极弱） | 默认 0.2，未调校 |
| 特征 | 短窗特征/EMA/freq_trend | 在 50 契约特征中占比小 | 生效 |
| 序列模型 | HMM/Mamba/iTransformer `seq_length=20` | **真实近期敏感 ✓**（融合权重占 0.35：mamba 0.15+itransformer 0.20） | 生效 |
| 检测 | StructuralBreakMonitor 短窗 10 | 近期优先 ✓ | 生效但稳态 `breakout_detected=false` |
| 推理 | 短窗 blend `alpha≤0.20` 封顶 + regime 路由 + 佐证锐化 | **有界 ≤20%** | regime 当前 IID 态未激活 |
| RL | time_decay_perf 指数半衰期（L3008） | — | 实验模块默认关 |

**结论**：**历史模式仍是决定性因素，近期模式是"多点有界修饰"**——总影响上限被多处硬性封顶（训练 0.28% + blend 0.20 + K5 ±15%），且关键补偿通道当前未激活。这与 ARCH 铁律（"0.80 是长期基线非短期硬顶""系统=变化感知器""绝不注入伪信号"）一致，但与客户命题存在**结构性差距**。

### 12.2 风险前提（不可回避）

i.i.d. 假设下近期模式多数是噪声（实测 Top-8 稳态 0.75 ≈ 理论 0.80 的 5 位至少 1 位命中口径），**无条件调大近期权重 = 放大噪声过拟合**。因此优化方向不是"提升近期权重"，而是——**提升"当且仅当检测到真实结构突变时，近期数据的决定权"**（变化感知器语义），且一切调整走 phase2 A/B 门验证。

### 12.3 优化方案（T-1~T-5）

| # | 方案 | 内容 | 关联 |
|---|---|---|---|
| T-1 | **训练层近期通道评审** | `time_weight_alpha`（已有 model_config 通道）从 0.2 评审调校（候选 0.5~1.0）或改指数衰减（half-life 500~1000 期，不丢长基线）；**必须先 A/B**（treatment vs control 的 Top-8 对照） | Q-26 |
| T-2 | **滚动训练窗口选项** | 在 `incremental_window` 旁新增可选 `rolling_train_window`（如仅最近 2000 期全量重训），默认关 | Q-26 |
| T-3 | **merit 战绩加时间窗** | `by_model` 统计新增"近期窗口版"（如近 100 期 Wilson）与全历史并列，经验回放决策消费近窗口版——近期战绩决定提权/降权 | Q-26 |
| T-4 | **短窗 blend 上限配置化** | `alpha_max=0.20` 参数化（承接 IN-16 G 类参数化）；结构突变高置信（S 远超分位）时可放宽至 0.30，仍走 A/B | Q-27 |
| T-5 | **变化感知语义固化** | "平静期长基线 + 变化期近期决定权"写入架构文档；近期加权只允许经结构突变/双门信号触发，禁止无条件近因偏置 | Q-27 |

### 12.4 待决策

- **Q-26**：T-1/T-2/T-3 训练与战绩层近期通道——是否授权实施（先 A/B 后生产）？
- **Q-27**：T-4/T-5 语义固化——alpha 上限配置化 + 变化感知铁律文档化是否并入本期？

> **规格关联**：待并入 SDD Spec v5（评审轮次 7）→ IN-19、D-28~D-29、Task-19、V-35~V-36、Q-26~Q-27。