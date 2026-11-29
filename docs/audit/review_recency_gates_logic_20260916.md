# PL5 自学习「整合方案 + 批次1/2 交付报告」逻辑与声明 独立复检

- **复检对象**：`PL5_智能自学习系统优化整合方案_20260916.md`（下称 **方案**）、`docs/audit/delivery_recency_gates_20260916.md`（下称 **交付**）
- **复检方式**：trust-but-verify —— 全部声明以 2026-09-16 10:08~10:40 对**现行工作树**的实测为准；只读，未修改任何生产文件
- **基线**：`HEAD=d4fd051`；工作区 **17 项未提交**（Task-18/19 全部改动**均未入 HEAD**）；复检时**无主链进程运行**（改动 mtime 09:49~09:57 落于 05:10~22:00 空窗期）
- **复检人**：Autonomous Optimization Architect（第二模型独立复核，不复用交付方结论）

---

## 一、总体结论

**代码声明 100% 可复现，数学骨架成立；但两份文档在「交付状态口径」「范围清单」「统计代价」三处存在必须修正的偏差。**

| 档位 | 数量 | 摘要 |
|---|---|---|
| 🔴 硬错误（与实测不符，须改文档） | 3 | ① 方案称「事实源 HEAD=d4fd051」——Task-18/19 改动**不在 HEAD 内**；② 方案称「工作区 6 行（近干净）」——实测 **17 项 / 641 行**；③ 门禁口径「pytest 691 passed」与交付「466 passed」为不同时点快照，未说明 |
| 🟠 逻辑/统计缺口（结论方向不错但论证不完整） | 5 | ① 单靠 n_perm→2000 **不解除** m=130 死门，决定性修复是族内分组（文档把二者并列表述）；② 死门阈值只是从 `m≥11` **抬到 `m≥100`**，非消除；③ 分组 BH 引入的**假阳性预算从未量化**（本次实测补：0.65 族/周期）；④ `0.80` 基线是**刀锋判定**，实测 n=16、余量 0.64pp，文档"n≈200"失真；⑤ `time_weight_recency` A/B **只有读方没有写方** |
| 🟢 已证实（可复现） | 20 | 见 表 A；含闭式判据、0.28% 权重占比、gate_stats、台账、四键默认等值、ruff/bandit/单测全部实测通过 |

---

## 二、表 A：逐项声明核验（声明 → 实测证据 → 判定）

| # | 声明（出处） | 实测证据 | 判定 |
|---|---|---|---|
| 1 | `N_PERM_RUN=2000` + 闭式依据注释（交付 Task-18a，`constants.py:23-36`） | `constants.py:33 N_PERM_RUN: int = 2000`，L26-32 闭式注释齐 | 🟢 |
| 2 | `check_reachability` + `apply_fdr_grouped`（交付 Task-18b，`admission_gate.py:204-293`） | 实际 L204-236 / L239-293，逐字相符 | 🟢 |
| 3 | 闭式判据数学正确性（方案 §三 问题1） | `admission_gate.py:104 p=(count+1)/(eff+1)` → p_min=1/(n_perm+1)；判据 `m/(n_perm+1)>=α ⟺ 不可达` 与之严格等价 | 🟢 |
| 4 | n_perm→2000 + 族键 (knob,category) + OBSERVED_NOT_CONFIRMED（交付 Task-18c，`guidance_bridge.py:637-768`） | L637-690 归口函数、L742 `n_perm=N_PERM_RUN`、L748-751 族键、L764-766 归口调用 | 🟢 |
| 5 | 单测「可达性 12 项」（交付 Task-18d） | `tests/unit/test_admission_reachability.py` 计 12 个 `test_*`；实跑 **12 passed** | 🟢 |
| 6 | V-32「13 族 ×(1完美+7弱) → 13/13 EDGE」（交付） | 实跑通过；`_perfect_signal=[1.0]*50` 在符号置换下仅"全同号"可达 mean，p 恰为 p_min=1/2001 → 结论成立 | 🟢（但见 表B-⑤ 口径注） |
| 7 | `_recency_ab_active` + `rolling_train_window`（交付 Task-19a，`enhanced_predictor.py:1397-1426/1930-1950`） | L1400-1426 训练层、L1949-1969 门函数 | 🟢 |
| 8 | merit `by_model_recent`（近100期）+ 消费优先 + `recency_source`（交付 Task-19b，`experience_replay.py:68-73/305-309/318/410-420/445-448/565-580`） | `RECENT_WINDOW_PERIODS=100`(L73)；聚合 L305-448；消费 L565-580；留痕 L622-624 | 🟢 |
| 9 | `swb_alpha_max` 参数化（交付 Task-19c，`enhanced_predictor.py:2530-2546`） | L2530-2546 逐行相符，默认 0.20 | 🟢 |
| 10 | 单测「近期治理 8 项」（交付 Task-19d） | `tests/unit/test_recency_governance.py` 计 8 个；实跑通过（两文件合计 **20 passed / 6.36s**） | 🟢 |
| 11 | 架构文档新节（交付 Task-19c） | `docs/architecture/ARCHITECTURE.md` +38 行「变化感知语义」节，五层表 + 闭环图齐 | 🟢（表内 `n_perm≥200` 与同文档 `n_perm=2000` 自相矛盾，见 表C-4） |
| 12 | 四键默认等值、逐位不变（交付 §4） | `config/model_config.yaml:12-15` = true/0.2/0/0.20，与代码缺省值逐一相符 | 🟢 |
| 13 | 「近期 20 期权重占比 ≈0.28%」（方案 §三 问题2） | 独立算式：N=7700, α=0.2 线性斜坡 → 最近 20 期占比 **0.2833%**，最新/最早=1.200x | 🟢 数值精确 |
| 14 | 「当日 L1 候选 ≥11 张即死门」（n_perm=200，方案 §三 问题1） | α(n_perm+1)=0.05×201=10.05 → ⌈10.05⌉=11 | 🟢 |
| 15 | 「09-15 实测 m=104 全拒」（方案 §三） | 与 `constants.py:29-30` 注释一致；同日另一处写「130 卡」，口径并列存在（表C-3） | 🟢（数字并列存疑） |
| 16 | `gate_stats all_reject_count=2` 达阈值边缘不放行（方案 §二#4） | `direction_card_gate_stats.json` period=20260915 → 2；阈值 `guidance_bridge.py:70 _ALL_REJECT_FALLBACK_THRESHOLD=3`；`fallback_cards_enabled` 默认 False(`__init__.py:31,55,68`) | 🟢 |
| 17 | 观测台账 32 条真实写入（方案 §二#3） | `logs/self_learning_observations.jsonl` = **32 行**，5 类目（changepoint_insight 16 / short_window_break 4 / polarization_state 4 / direction_arbiter 4 / local_state_kinetics 4） | 🟢 |
| 18 | research_lock 锁文件尚未出现（方案 §三 问题3） | `logs/research_lock.json`、`models/research_lock.json` 均 **不存在**；`model_config.yaml` 无 `platform_bus`；单真源测试存在（`tests/test_param_accumulation.py:130`） | 🟢 |
| 19 | 全降保护 commit f503b4c（方案 §二#2） | `git cat-file -t f503b4c`=commit，message 逐字相符；实现落点 `enhanced_predictor.py:747 (_n_boost==0 and _n_degrade>=2)` | 🟢 |
| 20 | 门禁全绿（交付 §3） | 实测：`ruff check src/ scripts/` → **All checks passed**；`bandit -r src -c .bandit.yaml -q` → **HIGH=0/MEDIUM=0/LOW=70**；`pytest tests/unit` 收集 **467 = 466 passed + 1 skipped**（与交付完全吻合） | 🟢 |
| 21 | 改动落点未越界（X 铁律不触碰） | `git diff -U0` hunk 全部落于声明区域（enhanced_predictor 1401/1404/1406/1413/1949/2532/2535/2545；bridge 637/702-764；replay 68/305/317/410/416/445/506/565/622）；无 hunk 触及段3短路/K5/L2 | 🟢 |

---

## 三、表 B：数学与统计逻辑审查（本复检新增证据）

| # | 逻辑点 | 分析 | 判定 |
|---|---|---|---|
| B-1 | **死门只被抬高 9 倍，未消除** | 修复后单族可达上限 = ⌊α(n_perm+1)⌋ = ⌊0.05×2001⌋ = **100 张/族**（原 n_perm=200 时 = 10 张/族）。09-15 实测分布 K1×52/K2×26/K3×26/K5×26 —— 若 K1 单族（knob+category 同族）候选继续增长越过 100，死门**复发**，与客户原始命题"假设越多越过不了"同构，只是阈值从 11 抬到 100。建议：把 fail-closed 告警升级为**族内预算拦截**（每族 ≤100 张，超出按强度截断），并在 §五 路线图标注该上限 | 🟠 补丁 |
| B-2 | **单靠 n_perm→2000 不解死门** | m=104 时 104/2001=**0.052 ≥ 0.05**，仍结构性不可达。文档（方案 §四 Q-24、constants 注释末句"二者叠加"）已提及"叠加"，但 V-32 表述「n_perm=2000 + 分族 → 13/13」易被读成提升 n_perm 即生效。**决定性修复是族内分组**，n_perm 提升只是把可达余量从 10 张抬到 100 张 | 🟠 口径 |
| B-3 | **分组 BH 的统计代价未量化（关键缺口）** | 分组 = 族内 FDR 控制；跨族全局 FDR **不再受 α 控制**。本次用**真实生产函数**（`adjudicate`+`apply_fdr_grouped`）喂 **纯 i.i.d. 噪声**做零假设蒙特卡洛：<br>20 次 × 13 族 × 8 卡（n=50, n_perm=2000, seed 固定）<br>· 族级 EDGE 率 = **13/260 = 5.00%**（恰等于名义 α → 族内 FDR 控制**正确、无失控**）<br>· 卡级 EDGE 率 = 15/2080 = 0.72%<br>· **折算每周期期望"噪声 EDGE 族" = 0.65 个（约每 1.5 天 1 次）**<br>→ 结论：修复在统计上**站得住**，但引入了一条此前不存在（因永久死门而被屏蔽）的假阳性通道，且下游（短窗 blend α≤0.20 / K1 软偏置 EPS_CARD=0.05）会直接消费它。方案 §六 只做了定性风险声明，缺这个数字 | 🟠 必须补 |
| B-4 | **`0.80` 基线是刀锋判定（方案 §二#1 的"n≈200"失真）** | 实测 `merit_ledger()`：6 臂全部 `deployments=16, hits=16, wilson_lower=0.8064, credible=True`；判定余量仅 **0.64pp**。临界扫描：n=15 → 0.7961（**降权**）；n=16 且 1 miss → 0.7167（降权）；n≥16 且零 miss 才 boost。即 **boost/degrade 实际由"部署样本量"而非"战绩"决定**，而 0.80 恰是 Top-8 的数学期望上限。方案 §二#1 称"现实样本量（n≈200）下双向可达"与实测 n=16 相差一个量级——该错误文案已**写入生产** `logs/experience_replay_policy.json` 的 `baseline_scope` / `by_model_boost_not_applicable_reason` 字段 | 🟠 须改文案+复核 |
| B-5 | **V-32「13/13 EDGE」的验收含义** | 该证据证明的是"数学天花板不再被封死"（可达性），**不证明**真实信号可被检出——因为 `_perfect_signal` 是零方差退化信号（p 恰好触底 1/2001）。真实待检信号在 i.i.d. 下仍是噪声，故生产仍可能长期 0 EDGE。文档若据此推"变化感知闭环已具备生效通道"会高估结论；建议在 V-32 旁显式标注"可达性（上界）实证 ≠ 统计可检出性实证" | 🟠 口径 |
| B-6 | **Q-26「近期口径优先」今日为 no-op，且回退路径近乎不可达** | 实测 `by_model` 与 `by_model_recent` **完全相同**（16/16/0.8064）——因已对账历史仅 16 期 < 窗口 100。另：`MIN_DEPLOYMENTS=3`(src/core/constants.py:25) 使 credible 门槛极低，`experience_replay.py:573` 回退条件为 `len(近期可信臂) < 1`，即**只要有 1 个臂近期部署≥3 次就切近期口径** → 文档所述"近期可信臂不足回退全历史并留痕"在生产几乎不可触发。窗口真正生效需 >100 期（≈3 个月）后；届时 n_recent 缩水，若 <16 且零 miss 亦会**整体转向降权** | 🟠 须说明 |
| B-7 | **A/B 护栏「通道就绪」名不副实** | 全仓检索：`ab_time_weight_experiment.json` 仅被 `enhanced_predictor.py:1962`（读）与 `tests/unit/test_recency_governance.py:121` 引用，**无任何写入方**；既有基础设施 `scripts/phase2_ab_gate.py:59,86` 只写 `logs/phase2_ab_experiment.json`（`EXP_ID` 固定 `phase2_self_learning_weights`）。故 time_weight treatment **只有只读开关，注册/分流/评估/TTL 链路全未接**；方案 §二#8 的"TTL=21天 auto-pause"（`phase2_ab_gate.py:51 TTL_DAYS=21`）也只覆盖 phase2_ab_experiment.json。V-35 应降级表述为"开关就绪，激活链路未接" | 🟠 降级 |
| B-8 | **测试脆弱性：断言依赖生产文件系统状态** | `tests/unit/test_recency_governance.py:120-123` 直接调用 `_recency_ab_active()`（路径由 `__file__` 解析 → **生产** `F:/PL5/logs/ab_time_weight_experiment.json`），未 monkeypatch。一旦按交付 §6 建议注册该实验（status=running），**此测试必然失败**；违反本方案 §七.7 自订的"外部依赖必须 mock" | 🟠 须修 |
| B-9 | **Q-24 与 P-2 兜底存在未声明的耦合** | `guidance_bridge.py:65-67`：任一卡 EDGE 即**清零**全拒 streak（阈值 3）。修复后噪声 EDGE 概率上升到 5%/族 → 会**抑制** P-2 兜底放行。两文档均未提这一联动（属良性但需知情） | 🟠 知情项 |
| B-10 | **Q-26 的降权压力已被既有护栏兜住（缓解项）** | 若近期口径把 6 臂同时翻成降权，`enhanced_predictor.py:747` 的**全降保护**（`_n_boost==0 and _n_degrade>=2` → 跳过应用）会拦下，不会产生实际降权。B-6 的尾部风险因此**有界** | 🟢 缓解 |

---

## 四、表 C：两份文档的一致性/口径问题

| # | 问题 | 实测 |
|---|---|---|
| C-1 | **交付状态口径冲突** | 方案头部称"批次 0/1/2 已全部实施并通过终验"、`事实源: HEAD=d4fd051`；交付 §6 称"待确认后按 Task 独立 commit"。实测：HEAD 无任何 Task-18/19 提交，全部改动在工作区。→ 方案应改为"**已实施、未提交**（工作区状态）"，`事实源`行须标注"HEAD 不含本次改动" |
| C-2 | **「工作区 6 行（近干净）」与实测不符** | 实测 `git status --porcelain` = **17 项**；`git diff --stat` 声明内 7 文件 **+362/-16**，声明外 6 文件 **+279/-9** |
| C-3 | **交付范围清单不完整** | 6 个文件（279 行）不在任何 Task 清单内：`scripts/daily_check.py`(+32)、`scripts/pre_cycle_deep_audit.py`(+29，含 2026-09-15 RVR 假阳性修复)、`tests/unit/test_pre_cycle_rvr.py`(+105/8 测试)、`config/scheduler_config_v8.json`(last_completed_period 2026247→2026248，运行期正常写入)、`docs/audit/self_learning_audit_20260913.md`(+83)、`PL5_..._SDD_Spec_v5.md`(+37)。前 3 项属**上会话未提交改造**，交付报告须显式声明"工作区含非本次任务改动"以免归因错误 |
| C-4 | **m=104 与 m=130 并列** | 同一问题在方案内分别写作"m≈104+"（§三）与"130 卡 = K1×52/K2×26/K3×26/K5×26"（§三段首）；单测固定用 104。须统一 |
| C-5 | **架构文档自相矛盾** | `ARCHITECTURE.md` 新节准入层：表内写"置换(n_perm=2000)"，同节又写"n_perm≥200"（MIN 语义）；实码语义为"运行档 2000 / 低于 200 强制 BELOW_GATE"，须改写为两档显式表述 |
| C-6 | **门禁数字跨文档不可比** | 方案 = "691 passed / 2 skipped / 1 xpassed / 812.92s"；交付 = "tests/unit 466 passed / 1 skipped" + "既有回归 41 passed"。实测今日 `pytest tests --collect-only` = **723**，`tests/unit` = **467**。差值 28 ≈ 本次新增 20 + `test_pre_cycle_rvr` 新增 8 → 方案的 691 系**加入新测试之前**的快照，却与其"批次1/2 已实施"并列，须统一为同一时点可复现的一套数字 |

---

## 五、待办与建议（按优先级）

| 优先级 | 事项 | 类型 |
|---|---|---|
| P0 | 方案/交付的 `事实源`、`工作区状态`、`门禁数字` 三处口径改为**可复现的一套数字**（本报告 §四 表 C 已给出实测值） | 文档 |
| P0 | 补 **分组 BH 假阳性预算**入 §六 风险声明：实测族级 5.00%（=α，控制正确）、**0.65 噪声 EDGE 族/周期**；并论证下游有界影响（α≤0.20 + EPS_CARD=0.05 + 全降保护）能否吸收 | 文档+论证 |
| P1 | 修 B-4 文案：`experience_replay_policy.json` 内"n≈200"与方案 §二#1 同处一律改为实测口径（当前 deployments=16、余量 0.64pp），并考虑**基线迟滞带**（0.80±δ）以避免样本量主导判定 | 代码/配置 |
| P1 | 修 B-8：`test_recency_governance.py:120` 改为 monkeypatch 路径（断言"文件缺失→control"而非依赖生产盘面） | 测试 |
| P1 | V-35 表述降级为"开关就绪，注册链路未接"，或补 `ab_time_weight_experiment.json` 的注册/评估/TTL 写入方（否则该实验永不可合法激活） | 文档/代码 |
| P2 | B-1：把"族内候选 ≤100 张"作为**显式预算**（超限截断 + 告警），防死门随产卡量回升而复发 | 代码 |
| P2 | 补 **B-3 的常规化验收**：将"零假设蒙特卡洛 → 族级 EDGE 率应 ≈α"纳入 CI/终验（可复用 `pl5-signal-null-verification` 手法），使"可达性修复"始终伴随假阳性实测 | 验收 |
| P2 | B-6/B-9 写入架构文档为**已知行为边界**（近期窗口生效时点、回退阈值近不可达、EDGE 清零 streak 的耦合） | 文档 |
| P3 | 统一 C-4/C-5 数字与两档语义 | 文档 |
| — | 本次复检**未修改任何文件**，未触碰生产进程 | 纪律 |

---

## 六、附：本次复检新增的实测证据（可直接引用）

```
[A] 近期权重占比：N=7700, alpha=0.2 线性斜坡 → 最近 20 期占比 = 0.2833%（方案称 ≈0.28% ✅）
[B] 零假设假阳性率（真实生产函数 adjudicate + apply_fdr_grouped，纯 i.i.d. 噪声）
    20 次 × 13 族 × 8 卡, n=50, n_perm=2000
    族级 EDGE 率 = 13/260 = 5.00%   ← 恰等于名义 α，族内 FDR 控制正确
    卡级 EDGE 率 = 15/2080 = 0.72%
    structurally_unreachable 标记率 = 0.0%（可达性确已解除）
    折算每周期期望假 EDGE 族数(13 族) = 0.65
[C] merit 实测：6 臂 deployments=16 / hits=16 / wilson_lower=0.8064 / credible=True
    Wilson(hits==n) 临界：n=15→0.7961(DEGRADE) | n=16→0.8064(BOOST) | n=16&1miss→0.7167(DEGRADE)
[D] by_model 与 by_model_recent 今日完全相同（历史 16 期 < 窗口 100）→ Q-26 消费切换为 no-op
[E] 门禁：ruff=0 / bandit HIGH=0 MEDIUM=0 LOW=70 / tests-unit 467(=466+1skip) / tests 收集 723
[F] A/B：ab_time_weight_experiment.json 无写入方（全仓仅 1 读 1 测试引用）
```

> **一句话结论**：两条报告的**技术骨架经得起复核**（闭式判据、参数化落点、门禁数字、单测 20/20 全部实测通过），但作为"面向客户的终版交付"，它把"已实施"写成了"已入 HEAD"、把"可达性解除"写成了接近"通道生效"、并且**没有量化自己新开的假阳性口子（0.65 族/周期）**。先修 P0 两处文档口径 + 补假阳性实测，再谈批次 3 收口。
