# PL5 可观测中心 OC「双门全拦截稳态」优化设计

**日期**：2026-10-14
**工作流**：工作流 2 — 系统设计
**参与成员**：Archi（系统架构师）· Rex（SRE 工程师）· Tessa（测试专家）· Docu（技术文档师）
**主理人**：甄宇航 · 工程督导（Engineering Director）
**议题**：任何执行器（experience_replay / regret / ensemble_weights / regime / orientation_head）的真实数据都过不了 OC 的「双门」，针对此情况如何优化？

---

## 📌 TL;DR（执行摘要）

- **核心判断**：当前"所有执行器真实数据过不了双门"**不是故障，而是正确的准入拦截**。因此优化目标**不应**设为"让信号通过"，而应设为 **「让分类可信 + 让功效可度量」**（G1–G5）。任何以放松判定换取通过的改动 = 制造伪信号，**一律否决**。
- **根因二分（核心）**：现状把两种性质截然不同的情形混同——**(A) 真·无 actionable edge**（MDE ≤ SEA，应保持拦截）与 **(B) 检出力不足**（MDE > SEA，须在 **α 严格不变**下提升功效）。当前 5 执行器**均无任何标注可判别**归属，这是最需优先修复的缺口。
- **两个真缺口**：① **effect_data 组装管线缺失**——`scripts/run_oc_apply.py:90` 恒传空 effect_data ⇒ 双门恒 `NO_DATA`(oc_control.py:186/203) ⇒ apply 闭环形同虚设；② **主链运行时埋点尚未激活**——`logs/oc_bus_runtime.jsonl` 不存在，但经核实这是**预期**（v2 埋点今日 11:59 提交，最近一次日循环 10-13 23:20→10-14 05:15 早于该提交），属"未跑过"而非"写入失败"。
- **最高 ROI 杠杆**：**门二扩 walk-forward 配对窗口**（n 100→10³，数据源 = history 7746 期，**不受 archive 约束**）；**门一瓶颈在统计量本身**（即便吃满全库 MDE 仍≈+2.3pp），真正解药是**轴1c 连续统计量**，非扩容数据。
- **严重度分布**：🔴 严重 **1** 项 / 🟠 高 **2** 项 / 🟡 中 **3** 项 / 🟢 低 **2** 项。**无阻塞生产的缺陷**；全部优化**只增观测/解释能力**，**不改 α、不改判据、不放行、不动生产主路径**。

---

## 🎯 核心结论卡片

| 项目 | 内容 |
|------|------|
| 整体评级 | 🟡 有条件通过（判定机制正确；诊断能力与输入管线待补齐） |
| 阻塞项数量 | **0**（无阻塞生产的缺陷） |
| 关键行动项 | **8** 条（P0×3 / P1×3 / P2×2） |
| 最高优先级 | **P0**：轴2 effect_data 只读组装器 + ADR-01 三态功效标注 + 静默 except 留痕 |
| 建议下一步 | 先落 P0（补输入管线 + 功效标注），再评估轴1c 连续统计量；闭环期间保持 `OC_APPLY_ENABLED=False` |

---

## 1. 需求与目标

### 1.1 错误目标（会被否决）

| 错误目标 | 为何否决 |
|---|---|
| 降低 α / 去 FDR 校正 | 膨胀假阳，制造伪信号（红线） |
| 抬高 n_perm 直到 EDGE 出现 | 择显著（p-hack） |
| 事后改 baseline / 复用 held-out | 破坏无前视与可复现性（红线） |
| 把 `OC_APPLY_ENABLED` 置 True 以"跑通" | 静默改生产预测（红线） |
| 把 `BELOW_GATE` 报成 positive | 违反诚实报告纪律（红线） |

### 1.2 正确目标（可度量，且不触碰判定结果）

| 编号 | 目标 | 度量口径 | 验收 |
|---|---|---|---|
| **G1** | 根因可判别 | 对每个 (执行器×门) 输出 `MDE`、`power`、`classification ∈ {EDGE, NO_ACTIONABLE_EDGE, INCONCLUSIVE_LOW_POWER}` | 100% 有标注，零缺失 |
| **G2** | α 与判据冻结 | FDR_ALPHA / permutation p 口径 / baseline 在改动前后**逐值不变**（双源，见 §3 修订1） | diff 为空 |
| **G3** | 功效可提升 | 在同一 α 下把各门 `MDE` 单调压低（记录 MDE 前后值） | MDE 下降且有闭式/实测支撑 |
| **G4** | effect_data 可组装 | 5 执行器均可生成 `pairs` + `paired_diffs`（同索引/同 top-8/同 baseline） | dry-run 下两门产出**非 NO_DATA** 的真实 verdict |
| **G5** | 生产隔离不变 | `OC_APPLY_ENABLED=False`；dry-run 断言写回=0 | `run_oc_apply.py:115` 断言恒过 |

> 目标函数是 **「让分类可信 + 让功效可度量」**，**不是**「让信号通过」。G1 是本次核心。

### 1.3 事实基线（Read + 实测核实）

| 事实 | 证据 |
|---|---|
| 门一 = `run_signal_gate_evaluation(pairs)`，`VERDICT_EDGE="EDGE_DETECTED"` | `src/core/adaptive/signal_gate.py:57`, `:203` |
| 门一判据 = 条件化 FDR-BH **且** 置换门：`edge_detected = fdr_edge and perm_passed` | `signal_gate.py:282`, `:291`, `:293` |
| 门一默认参数：baseline=0.80、α=0.05、n_perm=200、min_n=50 | `signal_gate.py:47-48`, `:207-209` |
| 门二 = `adjudicate({"paired_diffs":...})`；`p_perm<FDR_ALPHA` 才过；n<N_MIN 或 n_perm<N_PERM_MIN→强制 BELOW_GATE | `src/core/self_learn_guidance/admission_gate.py:109`, `:164`, `:136`, `:162` |
| 常量：N_PERM_MIN=200、N_MIN=50、FDR_ALPHA=0.05、N_PERM_RUN=2000 | `src/core/self_learn_guidance/constants.py:19-21`, `:33` |
| 「两门皆 EDGE 才 passed」；apply 需 `passed and apply_enabled` | `src/core/observability/oc_control.py:206`, `:269` |
| 写回仅落 `logs/oc_promotion_ledger.jsonl`（append-only、可回滚、绝不改生产预测） | `oc_control.py:229-247` |
| `OC_APPLY_ENABLED = False`（代码级硬编码） | `oc_control.py:138` |
| **`admission_gate.walk_forward_paired_difference` 源码未定义**（实测 import 失败）→ 门二改用 `adjudicate` | `oc_control.py:9-10`, `:189` |

### 1.4 现状实测（本次实跑核实）

| 指标 | 实测值 | 证据 |
|---|---|---|
| 全量历史 | **7746 期**（2004-11-14 … 2026-10-13） | `data/raw/pl5_history.txt` |
| `prediction_archive.json` 期数 | **199 期**（2026070…2026273） | 实测 parse |
| `raw_model_scores.jsonl` 真实 6 模型分布期数 | **59~63 期**（2026212…2026273） | 实测 parse |
| 门一最近一次 sweep | `verdict=BELOW_GATE, fdr_edge=False, n_periods=198, n_cells=10, coverage≈0.298, perm.p_perm=0.995` | `logs/signal_gate_ledger.jsonl`（末行，实测） |
| `logs/oc_promotion_ledger.jsonl` | **不存在** ⇒ 历史写回恒 0 | 实测 |
| `logs/oc_bus_runtime.jsonl` | **不存在**（v2 埋点未跑过，见 §7 局限） | 实测 + `4430b01` 提交时间 11:59:53 |
| effect_data 组装 | `--effect-data` 缺省 → `{}` → 两门 NO_DATA → passed=False | `scripts/run_oc_apply.py:90`, `:93` |
| 全拦截"健康"证据 | `direction_card_gate_stats.all_reject_count` 连续 25 夜单调 +1 | `logs/direction_card_gate_stats.json` |

**关键观察**：门一实际可评估 n≈**198**（受 archive 199 期**硬顶**，而非 history 7746）；且最近 best_cell 的 flagged 子集命中率 **0.695 < baseline 0.80**（方向为负/无正 edge）；双门台账从未落盘。

---

## 2. 高层设计

### 2.1 问题分类学（核心）

- **(A) 真·无 actionable edge**：检验功效已足够排除「值得关心」的效应（`MDE ≤ SEA`），观测仍不显著 ⇒ **应保持拦截**；优化点在**别处**（换假设族/换表征/换赛道），不在本门。
- **(B) 检出力不足（power 不足）**：`MDE > SEA`，即存在真 edge 但当前样本量/统计量测不出 ⇒ 应在 **Type-I 严格不变**前提下提升**功效**。

> **SEA（smallest effect of interest）** = 业务上「值得提权」的最小提升，须客户预注册。
> **红线**：无论 (A)/(B)，都不得称「无 edge/噪声/伪信号」——沿用 `signal_gate.py:316-324` 的**准入闸门**语义；禁用词见 `constants.py:109-119`。

### 2.2 MDE / power 计算口径（α 固定）

**门一**（二项检验，检验 flagged 子集命中率 vs baseline=0.80）：

```
MDE_δ = (z_{α/2} + z_{1−β}) · sqrt( p0·(1−p0) / n_flagged ),  p0=0.80
      ≈ 2.80 · sqrt(0.16 / n_flagged)          (α=0.05, power=0.80)
n_flagged = coverage × n_periods
```

**门二**（配对符号翻转置换，检验 mean(candidate−baseline)）：

```
可检出标准化效应 d = (z_{α/2}+z_{1−β}) / sqrt(n_nonzero) ≈ 2.80 / sqrt(n_nonzero)
  # 有效样本 n_nonzero = #{i: diff_i ≠ 0} ≤ n_pairs（符号翻转置换中 diff=0 恒贡献 0 ⇒ 零膨胀会高估功效）
置换分辨率下限 p_min = 1/(n_perm+1)
FDR 可达性(闭式)：m/(n_perm+1) < α 才可达（admission_gate.check_reachability:227）
```

> 复用已有 MDE 基建：`src/core/monitoring/process_monitor.py:64`（MDE_TARGET_POWER=0.8）、`:916`（min_detectable_effect）；语义口径 `:778/:796`「不可检出区 ≠ 已排除」。

### 2.3 判别规则

```
若 双门 passed                      → EDGE_DETECTED（可提权，仍受开关+台账约束）
否则 若 MDE ≤ SEA                   → (A) NO_ACTIONABLE_EDGE     → 保持拦截
否则 (MDE > SEA)                    → (B) INCONCLUSIVE_LOW_POWER → 提升功效(轴1)+补数据(轴2)
```

### 2.4 实测代入（现状诊断）

| 门 | 实际 n | MDE（α=0.05, power=0.8） | 观测量 | 分类 |
|---|---|---|---|---|
| 门一 | n_flagged ≈ 0.298×198 ≈ **59** | **+14.6pp**（0.80→0.946） | best rate 0.695（<0.80） | (B) 功效严重不足；且方向为负 |
| 门二 | 依赖 effect_data；`src/core/strategy_evaluator.py:548 test_window=20`→n_pairs≈**100**（**有效 n=n_nonzero ≤ n_pairs**，零占比可能很高） | **d≈0.28（乐观上界）**（应代 `n_nonzero`，实际随零占比更大） | 未组装 | (B) 且管线缺失 |

- **门一功效关键结论（可复算）**：即便改用**全量 7746 期**、按 coverage 0.30 外推 n_flagged≈2324，`MDE ≈ 2.80·sqrt(0.16/2324) ≈ +2.3pp`。⇒ **门一现有「阈值化二项检验」即便吃满全库，也测不出 <+2.3pp 的效应**；瓶颈**不在数据量，而在统计量本身**（轴1c）。
- **门二功效关键结论**：n 由配对窗口决定（现 n≈100，MDE d≈0.28），**远未用尽数据集**（history 可支撑 n≈10³–10⁴）。⇒ **门二是当前 ROI 最高**的功效杠杆（扩 walk-forward 配对窗口即可把 d 压到 0.1 量级）。

### 2.5 两条正交轴

**轴 1 — 功效提升（α 与判据冻结不变）**

| 子项 | 做法 | 对 Type-I | 对 MDE | 生产隔离 | 触碰红线? |
|---|---|---|---|---|---|
| 1a 提升 n_eff（门二） | 把 `backtest_paired_diffs`(`src/core/strategy_evaluator.py:542` def；`:548` `test_window=20`) 扩为真 walk-forward，n_pairs 100→10³（**有效 n=n_nonzero**） | 不变 | d 0.28→~0.09（乐观上界） | 只读回测 | 否 |
| 1b 提升 n_eff（门一） | ①每日累积 signal-score 使 archive 199 期前向 +1；②补 6 模型分布回填 | 不变 | 有限（饱和于 +2.3pp） | 只读 | 否 |
| 1c **更优统计量**（门一） | 用**连续** signal_score 替代「阈值化子集率」：对 hit~f(s) 做秩检验/逻辑回归斜率；**保持双侧**、保持 FDR+置换同构零分布 | 不变（仍 FDR+置换） | 根治瓶颈 | 只读 | 否* |
| 1d 置换分辨率 | 门一 n_perm 200→2000（对齐 `N_PERM_RUN`，`constants.py:33`）；p_min 1/201→1/2001 | 不变 | 提升最小可达 p | 只读 | 否 |
| 1e 分层/分组 FDR | OC 层调用 `apply_fdr_grouped`(`admission_gate.py:240`)，族键=(执行器, knob/category)，取代当前逐执行器孤立 `fdr_q=p_perm`(`:145`) | 更**保守**（同族互校） | 恢复可达性（m'↓） | 只读 | 否 |
| 1f 方差缩减 | 配对化 + 按位置/regime **分层配对**，降低 paired_diff 方差 σ | 不变 | d 提升（同 n） | 只读 | 否 |
| 1g 单侧化 | 若备择是方向性的，用单侧检验换功效（z 2.80→2.20） | 单侧 Type-I 分配更严 | MDE 下降 ~20% | 只读 | **是**（须预注册，见 ADR-04） |

`*` 1c 需新假设预注册，禁止「事后择优统计量」。

**轴 2 — effect_data 组装管线（最直接的工程缺口）**

- **缺口定位**：`run_oc_apply.py:90/93` 无内建 provider ⇒ 恒 `{}` ⇒ 两门 NO_DATA（`oc_control.py:186/:203`）；且 `walk_forward_paired_difference` 源码不存在（`oc_control.py:9`）。
- **关键发现**：生成器**已存在**，只是没接到 5 执行器上——
  - `strategy_evaluator.backtest_paired_diffs()`（`src/core/strategy_evaluator.py:542` def；`:548` `test_window=20`）：candidate vs baseline，逐 (期×位) ∈{−1,0,+1}，无前视；
  - 端到端范式 `guidance_bridge.run_admission_for_cards()`（`guidance_bridge.py:697`）：backtest→adjudicate→apply_fdr_grouped。
- **组装契约（每执行器一份）**：

```
effect_data[actuator] = {
  "pairs":        [(period, s_actuator, {pos: hit_candidate}) ...],   # 门一：s_actuator=该执行器逐期提议强度
  "paired_diffs": [cand_hit − base_hit ...],                          # 门二：逐 (期×位) 配对差
  "meta": {"baseline":"DEFAULT_MODEL_WEIGHTS", "top_k":8}
}
```

- **对齐铁律**：`pairs` 与 `paired_diffs` 必须**同 period 索引集、同 top-8 定义、同 baseline**（`signal_gate.py:492` 的 top-8 语义），否则门一/门二在检验不同对象。

**架构（数据流）**

```
 5 执行器状态 ──┐
 (oc_control:46)│
                ▼
       ┌───────────────────┐     轴2（新增只读管线）
       │ effect_data 组装器 │◄── backtest_paired_diffs(strategy_evaluator:542)
       │ (period,s,hit) +   │◄── 全量 history(7746) + archive(199)
       │ (cand−base diffs)  │
       └─────────┬─────────┘
                 ▼  effect_data[actuator]
       ┌─────────────────────────────────────────┐
       │ _run_double_gate (oc_control:151)         │
       │  门一 signal_gate(FDR+置换)  ─┐            │
       │  门二 admission_gate(配对置换)─┴─ 皆 EDGE? │
       └─────────┬───────────────────────┬─────────┘
                 │ pass                  │ fail
                 ▼                       ▼
       OC_APPLY_ENABLED? ──否──► 保持拦截
                 │ 是                  └─► 轴1：power gate 标注 (A)/(B)  [只读]
                 ▼
       logs/oc_promotion_ledger.jsonl（审计台账，可回滚）
```

> **轴1 只写 `evidence` 标注（MDE/power/classification），不改 verdict、不改 α、不放行**；轴2 只读组装、dry-run 零写回。

---

## 3. 关键决策记录（ADR）

### ADR-01：引入独立「功效闸」以区分 (A)无 edge vs (B)无功效 —— **Accepted**
- **背景**：现状二态 verdict 把「测不出」与「无 edge」混同，违反诚实报告纪律（也不得反向包装）。
- **选项**：A 维持二态（零成本，但根因不可判别）；B 三态标注（新增只读解释层）。
- **决策**：选 **B**。verdict 语义扩展为 `EDGE_DETECTED / BELOW_GATE(足够功效) / INCONCLUSIVE_LOW_POWER`，作为 **evidence 追加字段**，**不参与放行**。复用 `process_monitor.py:916` + `walkforward_evaluator.py:334` MDE。
- **影响**：多一层复杂度；但根因可判别、诚实报告合规。**绝不因功效不足而放行**。

### ADR-02：多执行器检验分层策略 —— **Accepted（分层 + 分组 FDR）**
- **背景**：5 执行器逐个孤立判定（`adjudicate` 后 `fdr_q=p_perm`，`admission_gate.py:145`）无跨卡校正；全局 BH 又会 m 放大。
- **选项**：A 逐执行器孤立（现状）；B 全局 BH；C **分层**：先 across-actuator omnibus 定「是否至少一个有效应」，再逐执行器 + `apply_fdr_grouped`（族键=(执行器, knob/category)）。
- **决策**：选 **C**。omnibus 是否决门（不过则全族 BELOW_GATE，不逐一提权）；族内 BH 恢复可达性（`check_reachability:227`）。
- **影响**：omnibus 引入「多样性惩罚」对称问题，须预注册；语义正确（同族才互校）。

### ADR-03：长期全拦截下 apply 闭环的定位 —— **Accepted（降格为验证 harness / 负对照）**
- **背景**：5 执行器真实数据全不通过 + effect_data 缺失 ⇒ 闭环形同虚设。
- **决策**：选 **B**——明确定位为**验证 harness / 负对照**（证明拦截器持续工作 + fail-closed 纪律），并**补齐 effect_data 只读管线**使 harness「有数据可跑」（否则恒 PENDING_DATA 无法验证）。`OC_APPLY_ENABLED` 保持 False。
- **影响**：承认「可能永不通过」；但契合「证伪就收手、不留伪信号」。**红线**：不得为让闭环「有用」而降门槛。

### ADR-04：门一统计量是否单侧化 / 换连续统计量 —— **Accepted（默认冻结双侧 + 预注册才可换）**
- **选项**：A 保持双侧阈值化（现状）；B 换连续统计量(1c)；C 单侧化(1g)。
- **决策**：**默认保持现状口径**；1c/1g 仅可在**预注册文档 + 客户签字**后作为**并列结果同时报告**（双侧+单侧、原+新都报），**禁止事后择优切换**（= p-hack，否决）。

### 修订 1（重要，防后门）：冻结清单必须「双源」
`signal_gate.py` 有**独立第二组默认，绕过 constants**：`signal_gate.py:47-48` `BASELINE_DEFAULT=0.80`、`:207 alpha=0.05`、`:208 n_perm=200`、`:209 min_n=50`；且 `oc_control.py:175 run_sg(pairs)` **不传参** ⇒ OC apply 路径实跑这组硬编码。更关键：`run_signal_gate_sweep`（`signal_gate.py:499-521`）**走 config 传参**，OC 双门**走函数默认** ⇒ **两条入口 α 真源不同**。

| 组 | 文件:行 | 值 |
|---|---|---|
| 组1 constants | `constants.py:19-21,33` | N_PERM_MIN=200, N_MIN=50, FDR_ALPHA=0.05, N_PERM_RUN=2000 |
| 组2 signal_gate 硬编码 | `signal_gate.py:47-48,207,208,209` | BASELINE=0.80, alpha=0.05, n_perm=200, min_n=50 |

否则只改 `signal_gate.py:207` 即可**静默放松门一 α**。

### 修订 2：effect_data 组装器须留可注入 provider
```
EffectDataProvider(Protocol):
    pairs(actuator) -> list[(period, s, {pos:hit})]
    paired_diffs(actuator) -> list[float]
# 生产实现复用 strategy_evaluator.backtest_paired_diffs(src/core/strategy_evaluator.py:542 def; :548 test_window=20)
# 测试实现注入合成 provider（对标 guidance_bridge.py:703 paired_diffs_provider）
```
`run_oc_apply.py:90` 改为「先查 provider，缺省回退 `{}`」，dry-run 零写回不变。

### 修订 3：验收硬条件
- MDE 复算用**容差带 [0.7,1.4]×**（非等号，规避 MC/置换离散化伪精确）。
- 新增 **golden 快照锁**：同一合成 effect_data 改动前后 verdict **逐值相等**，并与 α̂ Type-I 校准锁**捆绑**——这是 ADR-04「禁止事后择优切换统计量」的测试落地。

---

## 4. 可运维性

> ⚠️ **时间真源核实**：日循环锚点为 **23:01**（`pl5_proc_utils.py:207-208` `CYCLE_BOUNDARY_HOUR=23/MINUTE=1`），`data_fetch/evaluation=23:16`（`config/scheduler_config_v8.json:2-3`），审计触发 **22:56**，`PRE_AUDIT_LOCK_FRESH_SEC=45*60`（`pl5_proc_utils.py:403`），实测 defer 释放 ~23:13–23:21。**"22:00 vs 23:01"并存 = 时间单一真源缺失，本身是可运维性风险（见 §7）。**

### 4.1 指标表（M1–M9）

| ID | 指标 | 数据源（file） | 健康区间（对齐零分布/既有先例） | 采集频率 | 备注 |
|----|------|---------------|------------------------------|---------|------|
| M1 | per-actuator `p_perm` 分布 | `admission_gate` evidence `p_perm`（`admission_gate.py:149`） | H0 下 **p_perm ~ U(0,1)**；窗口均值应≈0.5 | 每夜 | ⚠ 当前 effect_data 缺失→从不产出，**该指标现为空**（需先补组装管线） |
| M2 | n / n_perm 达标率 | `admission_gate.py:136`（n≥50, n_perm≥200）；`signal_gate` `n_cells>0` | 达标率=100%；`insufficient_sample` 计数=0 | 每夜 | 直接映射 `constants.py:19-21` |
| M3 | gate 输入源新鲜度 | `signal_gate_state.updated_at`；`raw_model_scores.jsonl`/`prediction_archive.json` mtime | age ≤ **26h**（`constants.py:42 VALIDITY_HOURS`） | 每夜 | 用 26h 非拍脑袋 24h |
| M4 | apply 巡检写回数 | `run_oc_apply.py:101` `applied_count` | **稳态恒=0**；≠0 才异常 | 每夜 | 见告警 A6 |
| M5 | OC bus span 覆盖率 | `logs/oc_bus_runtime.jsonl` span 数 / 期望 `4×主链任务数`（`auto_scheduler_v8.py:1310/1332/1350/1383`） | ≥95%；**当前文件缺失（未激活）** | 每夜 | 主链"看得透"红线指标 |
| M6 | 连续全拦截夜数 | `direction_card_gate_stats.json` / `signal_gate_ledger` | **单调递增即健康**，非告警量 | 每夜 | 严禁把"在涨"当故障 |
| M7 | 可达性标志 | `check_reachability`（`admission_gate.py:205`）/ `structurally_unreachable`（`:290`） | reachable=True 且该标志缺失 | 每夜 | **能力门，最重要** |
| M8 | ledger 完整性 | `logs/oc_promotion_ledger.jsonl` 解析成功、末行合法 JSON | 可解析；稳态行数=0 | 每夜 | 见 §4.3 |
| M9 | 巡检脚本退出码 | `run_oc_apply.py` 退出码（`:120`） | =0；dry-run 断言不触发（`:113-116`） | 每夜 | 见告警 A6 |

### 4.2 gate-level 三层控制图：区分「健康全拦截」vs「退化」

> **设计原则：控制图的被观测量是"门的统计量"，绝不是 `verdict`。** 全拦截（`BELOW_GATE`）是正确行为、是稳态；把它本身画进图并设阈 = 制造永久误报。

**Layer A — 能力层（确定性·非统计，最高优先级）**
- 观测量：`check_reachability(m, n_perm)`（`admission_gate.py:205-237`）+ `n≥N_MIN & n_perm≥N_PERM_MIN`（`:136`）。
- 红色条件：reachable=False 或 `structurally_unreachable=True`（`:290`）或 `insufficient_sample` 连续 ≥1 夜。
- 意义：**唯一能"不漏报真退化"的确定性线**——只要门在数学上仍可被检出 EDGE 就是健康；一旦死门，无论数据多强都永远拦截 → 必须告警。

**Layer B — 输入层（趋势）**
- 观测量：`n_periods` 每夜增量（实测 196→197→198）、源文件 age、`pairs/paired_diffs` 是否为空。
- 黄色：连续 2 夜 `n_periods` 不增 或 age > 26h；灰色(SEV2)：`pairs` 空 / 全 `PENDING_DATA` → **输入断流**。

**Layer C — 统计层（零分布一致性控制图）**
- 观测量：窗口 W 内 per-actuator `p_perm` 均值。H0 下 `p_perm ~ U(0,1)` ⇒ 均值 0.5、方差 1/12。
- `z = (mean_W(p_perm) − 0.5) / sqrt(1/(12W))`（W=14 时 sd=0.0772）。
- 阈值（**对齐零分布分位 + 复用既有先例"z<−0.5 预警 / −2.0 判定"**）：`|z|≥0.5` 预警；`|z|≥2.0` 判定；`z≫0`（p_perm 膨胀）→ 退化信号（典型成因：`paired_diffs` 退化/全常量）；`z≪0`（临近 EDGE）→ **利好观察项，非故障**。
- 并行 KS 均匀性检验（W=30，Bonferroni 5 执行器 → α=0.01）作分布形态复检。

**三类形态识别表**

| 形态 | Layer A | Layer B | Layer C | 判定 |
|------|---------|---------|---------|------|
| **健康·稳定全拦截** | reachable=True | n_periods 逐夜 +1、age<26h | p_perm 均值≈0.5、KS 不拒 | ✅ 正常，不动 |
| **INCONCLUSIVE_LOW_POWER** | reachable=True 但 MDE 高/power<0.8 | 正常 | 无异常 | 🟡 观测能力告警（非故障/非健康） |
| **退化·门槛漂移/死门** | reachable=False / structurally_unreachable | 正常 | z 右偏（膨胀） | 🔴 SEV2 告警 |
| **退化·输入断流** | NO_DATA（无法判能力） | n_periods 停滞 / pairs 空 / age>26h | 无数据 | 🟠 SEV2 告警 |

### 4.3 告警设计

| ID | 告警名 | 判据 | 级别 | 处置 |
|----|--------|------|------|------|
| A1 | effect_data 源断流 | 连续≥2 夜 effect_data 空 / `pairs==0` 或 `n_periods` 不增 | **SEV2** | 查组装管线与 data_fetch；**禁用零填充绕过门** |
| A1b | 分类标注缺失 | sweep 未落 `classification+MDE+power` | SEV3 | 复用现成 MDE 基建 `process_monitor.py:64,67` |
| A2 | n 长期不足 | `insufficient_sample` 连续≥2 夜 | SEV3 | 补样本/补置换轮数 |
| A3 | p_perm 分布异常 | Layer C `|z|≥2.0` 或 KS 拒(α=0.01) | 预警/SEV3 | 右偏先查 `paired_diffs` 是否退化 |
| A4 | 结构性不可达（死门） | `check_reachability` False / `structurally_unreachable` | **SEV2** | 提升 n_perm 或细分 FDR 族（`apply_fdr_grouped`） |
| A5 | ledger 写入异常 | 台账存在但末行非法 / `written=False`(`oc_control.py:244`) / 磁盘异常 | **SEV2** | 见 Runbook R5；稳态"不增"**不算**异常 |
| A6 | 巡检脚本异常退出 | exit≠0；**dry-run 断言触发（写回≠0）** | **SEV1** | 立即停 `--apply`；核对生产 pkl 未变 |
| A7 | OC bus span 缺失 | `logs/oc_bus_runtime.jsonl` 不存在 / 连续 1 夜 0 span / 覆盖率<95% | SEV3 | 查 `execute_with_retry` 是否被绕过 |
| A8 | 源新鲜度老化 | `signal_gate_state.updated_at` age > 26h | SEV3 | 查 sweep 任务是否被 defer/内存门拦截 |

**明令不得告警的项（防止误报腐蚀信任）**
- ❌ `verdict == BELOW_GATE` / `all_reject_count` 递增 / "全拦截"本身 → **这是正确行为**。
- ❌ 单夜 `p_perm < 0.05`（H0 下每 20 夜约 1 次本来就会发生）→ 只有"分布整体偏离均匀"才告警。
- ❌ `OC_APPLY_ENABLED=False` / `applied_count=0` → 稳态本态。

### 4.4 Exploration Budget

| 场景 | 频率 | 依据 |
|------|------|------|
| 默认（每晚） | 1 次巡检 + 1 次 canonical sweep（**post-cycle 晨间窗**） | 成本 <5s，可忽略（sweep 实测 0.55–0.66s） |
| 全拦截 ≥14 夜 且 Layer A/B/C 全绿 | 降频至**每周 1 次**；每日仅保留廉价新鲜度检查(O(1)) | 无新信息；但**canonical sweep 频率不动**（门一前向累积 n 唯一来源） |
| 内存 used_pct > 85% | **暂停重巡检** | `memory_gate_check.py:24 THRESHOLD=85.0` |
| 空闲内存 < 400MB | 暂停拉起/重巡检 | `cycle_sentinel.py:68 MIN_FREE_MEM_MB=400` |
| 22:56–23:25（审计门 + 主链启动，红线窗） | **跳过/顺延** | 重活挪到晨间 |

> **门二扩窗 = 只读回测、不写 archive、不占存储 ⇒ 零容量影响。** 日志膨胀：`oc_bus.jsonl` 每次离线构建 `mode="w"` 原地清空；建议 OC 台账按大小滚动（>20MB gzip 归档）。

### 4.5 可靠性 / 时序

- ⚠ **两处"静默吞"须加固**（违背"fail-open 但必须留痕可查"铁律）：
  - `oc_runtime.emit_span`：`except Exception: pass`（`oc_runtime.py:58`）——**完全静默**，若 `logs/` 不可写则主链观测面永久失明而无告警。
  - `oc_control.apply_promotion`：`bus.emit(...)` 包 `try/except: pass`（`oc_control.py:280-284`）——bus 是"看得透"底座，静默失败会掩盖 apply 事件。
  - **正面对照**：`_write_back_actuator` 异常时 `rec["written"]=False; rec["error"]=...`（`:244-246`）**有留痕**，应作为其余埋点模板。
- **台账完整性/可回滚**：append-only、单行 `{ts, actuator, detail, ledger, written}`（`oc_control.py:237-243`），**从不触碰生产预测** ⇒ 回滚=删除/过滤对应行，零生产影响。风险：① 文件尚不存在无"可写"证据；② `open("a")` 无 `fsync`（`:242`）→ 崩溃可能留半截行。建议写入后 `flush()+os.fsync()`，加 `schema_version` 与行尾校验，读取侧遇非法行**跳过并计数告警**（对齐 `signal_gate.py:445` 容错范式）。
- **时序协调（红线：红线动作避 22:56–23:25）**：审计触发 22:56（`pl5_guard.py:314`），defer 释放 ~23:13–23:21；主链锚点 23:01（`pl5_proc_utils.py:207-208`）。巡检入口前置 `if now ∈ [22:56,23:25] or pre_audit_lock_active(): defer`（读 `pl5_proc_utils.py:466` **单源判定，禁内联副本**）。

### 4.6 Runbook

- **R1 — gate 长期全拦截（≥14 夜），疑似退化**：看 Layer A（reachable/`structurally_unreachable`）→ Layer B（n_periods/age）→ Layer C（p_perm z/KS）。三者全绿 ⇒ 判「健康·稳定全拦截」，降频、**不做任何"修复"**；任一红 ⇒ 转 R3/R4。
- **R2 — 巡检异常退出 / dry-run 断言失败（写回≠0）⇒ SEV1**：立即停 `--apply`；保全 `logs/oc_apply/`；核对 ledger 是否被误写、`git status` 确认生产 pkl 未变；复现 `python scripts/run_oc_apply.py`（须 exit 0 且打印"零变更纪律校验通过"，`run_oc_apply.py:116`）。
- **R3 — effect_data 断流**：查 `pairs` 来源 `raw_model_scores.jsonl`/`prediction_archive.json`（`signal_gate.py:432-496`）是否新鲜；查 data_fetch 是否成功。**禁止零/常量填充绕过门**。
- **R4 — 结构性不可达/死门**：读 `reachability_note`（`admission_gate.py:228-233`）；提升 n_perm（`N_PERM_RUN=2000`）或按 `(knob,category)` 细分 FDR 族（`apply_fdr_grouped:240`）；复核后重跑。
- **R5 — ledger 写入异常/损坏**：查磁盘与 `logs/` 写权限；逐行 `json.loads` 校验，损坏则**截断到最后一条合法行**（只丢尾部、历史可回滚、无生产影响）；若 `written=False` 持续则按 §4.5 加固为带 fsync 的原子追加。

**给 SRE 的 remediation 指针（写死）**：门一 → 轴1c 统计量升级 / SEA 预注册；门二 → walk-forward 扩窗；**禁指向"扩容"**。

---

## 5. 测试策略

> **总纲**：功效提升的验收指标是 **MDE 下降 / power 上升，且 α 不变**——**绝不是"通过率上升"**。每条功效用例**必须同时**含 H0 校准断言与 H1 功效断言；靠放松 α 换来的"通过率上升"会在 H0 半边直接红。

### 5.1 功效提升的验证方法（合成受控实验，离线 numpy，零生产写入）

放 `tests/unit/test_oc_power_calibration.py`（新，标 `slow`+`performance`），复用 `noninferiority_gate.calibrate_gate_null`（`noninferiority_gate.py:233-385`）的 MC 结构。

- **前置断言**：`check_reachability(1, n_perm)[0] is True`（`admission_gate.py:205-237`），否则分辨率地板使 EDGE 结构不可达，测 power 无意义。
- **(a) Type-I（H0 下 ≈ 名义 α）**：δ=0 合成差，实测 α̂ 的 **95% Wilson CI** 必须**覆盖**名义 α=0.05（`constants.py:21`），且 **≤3σ 带上限**（`noninferiority_gate.py:300 band_high`）防"反保守"；重档跑 `calibrate_gate_null(true_effect=0)` 断言 `gate_health=="calibrated"`。
- **(b) Power 曲线**：随 δ、n 单调增长；MDE_measured 须落在解析值 `(z_{1-α/2}+z_{1-β})·σ/√n` 的 **[0.7,1.4] 倍**内；提升有效 = `MDE_new ≤ MDE_old − 一个解析网格步` **且**同轮 H0 的 α̂ 仍在 CI 内。
- **(c) 方差缩减/有效样本量/分层 FDR 的"无 α 漂移"验证**：AR(1) 合成序列断言声明的 n_eff ≈ `n·(1−φ)/(1+φ)`；**关键牙齿**：若把相关当独立，H0 下 α̂ 会冲上 `band_high` → 必须红；分组档 `apply_fdr_grouped` 须在更小 δ 达 EDGE 而全空族 α̂ ≤ α。

| 指标 | 通过线 | 越线含义 |
|------|--------|----------|
| α̂（H0, i.i.d. / AR(1)） | 名义 α ∈ 95% Wilson CI 且 ≤3σ 带上限 | 高于上限 = 反保守（放松 α）/ 把相关当独立 |
| power 单调性 | ρ==1（确定性）/ 非降（噪声档） | 非单调 = 统计量缺陷 |
| MDE vs 闭式 | 落在 [0.7,1.4]× | 偏离 = 实现与理论不符 |
| 提升幅度 | MDE_new ≤ MDE_old − 网格步 | 否则"提升"无效 |
| **α 不变** | 提升前后 α̂ 都过 H0 CI | **任一半边红即整体红** |

### 5.2 回归锁清单（新 `tests/unit/test_oc_gate_regression_locks.py`）

| 锁 | 断言 | 有牙齿？ |
|----|------|----------|
| α 名义（**双源**） | `FDR_ALPHA==0.05`(`constants.py:21`) **且** `run_signal_gate_evaluation` 默认 α==0.05(`signal_gate.py:207`)、n_perm==200、min_n==50；`N_PERM_MIN==200`/`N_MIN==50` | ✅ 防静默放松 α |
| FDR 语义 | raw p<α 但 BH q≥α 的批量 → 必 BELOW_GATE（`admission_gate.py:194-198`） | ✅ |
| VERDICT 归一 | `normalize_verdict("NO_EDGE")==BELOW_GATE`；`"NO_EDGE (consistent with i.i.d.)"→BELOW_GATE`；`"EDGE_DETECTED"→EDGE`；None→None（`signal_gate.py:61-87`） | ✅ |
| 空/缺 effect_data → BELOW_GATE | `{}`/`{"pairs":[]}`/`{"paired_diffs":[]}`/`{"pairs":None}` **走真门**（不 monkeypatch）→ `double_gate_passed==False` 且 `applied==False` 且台账不存在（`oc_control.py:186,203,269`） | ✅ 真路径 |
| n<N_MIN 或 n_perm<N_PERM_MIN 强制 BELOW_GATE | 完美信号 `[1.0]*10`(n=10<50) → 强制 BELOW_GATE+`insufficient_sample`（`admission_gate.py:136,156-162`）；且在 `apply_promotion` 层复验 | ✅ 最强信号也拦 |
| 开关 OFF 不回写 | 默认 `OC_APPLY_ENABLED is False`(`oc_control.py:138`) → 不传 apply_enabled 时 `applied==False` 且无台账 | ✅ |
| dry-run 写回计数==0 | 跑 `run_oc_apply.main(["--repo",tmp])` → `applied_count==0` 且无 `oc_promotion_ledger.jsonl`（`run_oc_apply.py:115`） | ✅ |
| 生产零写入 | 沿用 `test_production_write_isolation.py`；把 `oc_control` 的 ledger 写路径纳入断言 | ✅ |

### 5.3 测试分层与 CI 接入

| 层 | 内容 | 放置路径 | 判据 |
|----|------|----------|------|
| L0 单测（合成+monkeypatch） | 纯逻辑、边界、归一 | `tests/unit/test_signal_gate.py`、`tests/test_admission_gate.py`、`tests/unit/test_admission_reachability.py`、`tests/unit/test_observability_center.py` | 决策路径分支覆盖 ≥95%；`run_signal_gate_evaluation` ≥90% |
| L1 合成功效实验 | Type-I / Power / MDE / 方差缩减 / 分层 FDR | 新 `tests/unit/test_oc_power_calibration.py`（`slow`+`performance`） | 以 α̂ CI 覆盖 + 单调性 + MDE 对齐闭式衡量 |
| L2 回归锁 | 见 §5.2 | 新 `tests/unit/test_oc_gate_regression_locks.py` | 每条独立可红 |
| L3 集成巡检 | 驱动 `run_oc_apply.py::main` | 新 `tests/integration/test_oc_apply_patrol.py` | `applied_count==0`、exit 0、无台账 |
| L4 生产零写入门 | 复用 `test_production_write_isolation.py` | 既有 | 清单完整 + 运行时覆盖 + 行为字节不变 |

- `pytest.ini` 无需改 `testpaths=tests`（`:7`）；功效用例标 `slow`/`performance`（已注册 `:44-45`），`--strict-markers` 已开。
- `scripts/pre_deploy_smoke.py` 加 1 个 `chk("OC 双门离线不变量", ...)`：闭式可达性 + 小档(n_trials≈200) Type-I + 空 effect_data→BELOW_GATE。**须 <2s、只读、用 `_ROOT` 相对路径**（勿学 `:16` 写死 `F:/PL5`）。
- **部署前必跑（阻塞）**：① 生产零写入门 ② 闭式可达性 ③ 空/缺 effect_data→BELOW_GATE ④ 开关 OFF 不回写 ⑤ dry-run 写回==0 ⑥ α̂ 冒烟校准。**非阻塞（夜间）**：完整 Power 曲线 / MDE / AR(1) 反保守。

### 5.4 §F：`gate_health` ↔ `classification` 映射（两层语义）

- `gate_health`（`noninferiority_gate.py:97-103`：`calibrated/structurally_unreachable/anti_conservative/conservative/not_applicable_effect_nonzero`）= **门的校准诊断属性**。
- `classification`（ADR-01：`EDGE/NO_ACTIONABLE_EDGE/INCONCLUSIVE_LOW_POWER`）= **单次评估结论**。
- **桥接判据（修订：锚点改绑 power-MDE，非 α 临界值）**：
  - `NO_ACTIONABLE_EDGE ⟺ BELOW_GATE AND power_sufficient AND NOT anti_conservative`
  - `INCONCLUSIVE_LOW_POWER ⟺ BELOW_GATE AND NOT power_sufficient`
  - `EDGE ⟺ EDGE_DETECTED`（且非 `anti_conservative`）
  - 其中 `power_sufficient := MDE_{target_power=0.8}(n) ≤ SEA`（**n/统计量的性质，与观测无关**）；SEA 须客户预注册。
- **口径来源（禁另造，按门分锚）**：

| 门 | 同源 MDE 载体 | 备注 |
|---|---|---|
| 门二 | `noninferiority_gate.calibrate_gate_null(true_effect=δ)` 功率搜索（`src/core/self_learn_guidance/noninferiority_gate.py:278-294`，内部调 `adjudicate` 配对符号翻转，与门二统计量同源） | 直接 = 门二功效；**合成输入须对齐真实门二离散支撑集 {−1,0,+1} 与零占比**（`src/core/strategy_evaluator.py:619 cand_hit−base_hit`；有效 **n=n_nonzero**）；正态档仅作解析对照 |
| 门一 | 闭式 `MDE=2.80·sqrt(p0·(1-p0)/n_flagged)`（门一核心二项统计量解析式） | FDR/置换未计入 ⇒ **乐观下界**，须显式标注 |

  ⚠️ `process_monitor.min_detectable_effect`（`src/core/monitoring/process_monitor.py:916-941`，`target_power=0.8` `:64`）是 **χ² 漂移专用统计量**，**不作任一门 MDE 的被调函数**，仅作命名/范式先例。闭式作 **[0.7,1.4]× 解析对照**。
- **evidence schema 标注**：每条 `classification` 记录须标注 MDE 的**按门分锚来源**（门一=闭式乐观下界 / 门二=`calibrate_gate_null`），避免门一重犯"拿 α 临界值当 power-MDE"的错配。
- **SEA 注册真源**：`SEA` 须在 `constants.py`（新增 `SEA_*`）或预注册配置中有单一真源，**禁在判定处硬编码**。
- **direction 保留**：`classification` 记录须带 `direction`；同一 |effect| 符号相反 → 分类/提示必须不同。
- ⚠️ **勘误（重要）**：`walkforward_evaluator.py:335-343` 的 `in_mde_zone`（`|obs| < quantile(|null|, 1-α)`）实为 **α 临界值（拒绝阈）非 power-MDE**。以门一 best cell（n_flagged=59, k=41）为例：观测 |excess|=**0.1051** vs α临界=**0.1021**（仅差 0.3pp，微扰即翻类），而 power-MDE(0.8)=**0.1459**（与 α临界差 43%）。若以 `in_mde_zone` 作 (A)/(B) 仲裁，则 (A) 退化为近空集、i.i.d. 下恒判 (B)，**抹掉"健康全拦截"**。故 `in_mde_zone` **降为症状、不作仲裁**；`conservative / structurally_unreachable / insufficient_sample` 作 `power_sufficient=False` 的输入。
- **sign 保留**：门一实测 excess=**−0.105（负向）**，分类须连带符号，禁只取绝对值掩盖方向。
- **anti_conservative 是硬门**（`noninferiority_gate.py:331-335`）：该态下 EDGE 恒不可信、不得出 `EDGE`。
- **诚实纪律**：`INCONCLUSIVE_LOW_POWER` 不得渲染为「无信号/伪信号」，绑定 `constants.py:109-129`；`not_applicable_effect_nonzero` 是门自身 power 校准标签（`:302-306`），**不得**塞进 classification 枚举。
- **§F 回归锁（修订版）**：① 全交叉参数化 `{EDGE_DETECTED,BELOW_GATE}×{calibrated,conservative,structurally_unreachable,anti_conservative}×{power_sufficient,¬power_sufficient}`，逐格唯一映射、无兜底；② anti_conservative 下恒非 EDGE（**有牙齿**）；③ `INCONCLUSIVE_LOW_POWER` 措辞串过 `FORBIDDEN_WORDS` 扫描，命中即红；④ **power-MDE 同源锁（一锁两锚）**——门二 MDE 与 `calibrate_gate_null` 功率搜索一致（离散族 {−1,0,+1} + `n_nonzero` 口径，且**合成零占比 ≈ 经验零占比（容差带内）**）；门一 MDE 与闭式在 [0.7,1.4]×（并标注为乐观下界）；⑤ **(A) 非空锁**——`n≥4·N_MIN` 合成 H1 场景须能产出 `NO_ACTIONABLE_EDGE`（防死枚举）；⑥ **direction 锁**——同 |effect|、符号相反 ⇒ classification 的 `direction`/提示不同；⑦ **SEA 真源锁**——SEA 从 `constants.py` 新增 `SEA_*`（或预注册 config）读取，判定函数签名不得含 SEA 字面量默认值；⑧ **【有牙齿】`n_pairs` vs `n_nonzero` 背离锁**——构造 `n_pairs≥N_MIN` 但 `n_nonzero≈0` 场景 ⇒ **不得**判 `NO_ACTIONABLE_EDGE`，必须 `INCONCLUSIVE_LOW_POWER`（防"凑够 n_pairs 的空差值"冒充"检验过且无效应"）。

### 5.5 已知局限（须在报告/断言中显式声明）

1. **合成实验只能证"功效机制正确"，不能证"真实数据有 edge"。** 绿灯 = "若存在规模 δ 的 edge，本门能检出"，**绝不等于** "已检出 edge"。
2. **分辨率地板**：δ < `1/(n_perm+1)` 对应量级时，无论功效怎么提升都结构性不可达（`admission_gate.py:227`）。
3. **MC 噪声**：冒烟档 n_trials=200 时 se≈0.03，判据须放宽；重档需 ≥2000。全部固定 seed。
4. **分布近似**：合成用高斯/N(δ,σ)，真实回测差可能重尾/自相关；已加 AR(1)/t 变体，但仍近似。
5. **σ 来源**：σ 由 baseline 二项标准误或 `DEFAULT_CALIB_SIGMA` 推导；报告须标注 σ 取值口径。

---

## 6. 文档结构

本报告采用**三段式**组织：**结论前置层 → 工作流2正文层 → 后置收口层**。

### 6.1 组织逻辑

- **结论前置**：TL;DR 与核心结论卡片先给"能不能拍板"的答案；行动清单只列优先级与指针、不展开（展开在 §7 与各正文）。
- **依据中置**：§1 需求与目标（把"优化"重新定义为可度量目标）→ §2 高层设计（分类学 + 两轴 + 数据流）→ §3 ADR（可追溯的决策）→ §4 可运维性 → §5 测试策略 → §7 风险与权衡。
- **收口后置**：局限、数据来源、免责声明。

### 6.2 三条阅读路径

| 读者 | 路径 | 时长 |
|------|------|------|
| **决策者** | TL;DR → 核心结论卡片 → §7.4 红线清单 → ✅ 行动清单 | ~5 min（L1） |
| **实施者** | §2 高层设计 → §3 ADR → §4 可运维性 → §5 测试策略 | ~25 min（L2） |
| **评审者** | §1.3/1.4 事实基线 → §3 修订1（双源冻结）→ §4.2 控制图 → §5.2 回归锁 | ~40 min（L3） |

### 6.3 章节-决策映射

| 章节 | 服务于哪个决策 |
|------|--------------|
| §1 需求与目标 | 是否接受"优化=让分类可信+功效可度量"这一重新定义 |
| §2 高层设计 | 选哪条轴先行、门一/门二的杠杆判断 |
| §3 ADR | ADR-01~04 是否批准（尤其 ADR-04 预注册纪律） |
| §4 可运维性 | 稳态如何监控/告警/降频，接入哪些单源 |
| §5 测试策略 | 验收口径（MDE↓/power↑且α不变）与回归锁范围 |
| §7 风险与权衡 | 红线否决项确认 |

---

## 7. 风险与权衡

### 7.1 优化项风险矩阵

| 优化项 | Type-I 风险 | 可复现性 | 生产隔离 | 判定 |
|---|---|---|---|---|
| 1a 扩 walk-forward 配对 | 不变 | seed 固定（`admission_gate.py:133`） | 只读回测 | ✅ |
| 1d n_perm 200→2000 | 不变（+1 校正保留，`signal_gate.py:191`） | 确定性 RNG | 只读 | ✅ |
| 1e 分组 FDR | 更保守 | 族键确定 | 只读 | ✅ |
| 1c 连续统计量 | 不变（零分布同构） | 需固定模型/seed | 只读 | ✅（须预注册） |
| 1g 单侧化 | ⚠ 改变 α 分配 | — | — | ⚠ **红线**：须预注册 |
| 降 α / 去 FDR / 事后调 baseline | ⚠⚠ 膨胀假阳 | — | — | ⛔ **红线·否决** |
| 复用 held-out / p-hack | ⚠⚠ | 破坏无前视 | — | ⛔ **红线·否决** |
| 让 `OC_APPLY_ENABLED=True` 以"跑通" | ⚠⚠ 静默改预测 | — | 破坏隔离 | ⛔ **红线·否决** |
| 把 `BELOW_GATE` 报成 positive | ⚠⚠ 违反诚实报告 | — | — | ⛔ **红线·否决** |
| 历史回填/伪造样本扩门一 n | ⚠⚠ 无前视 | 破坏可复现 | — | ⛔ **红线·否决** |

**统一权衡**：本次全部优化**只增加观测/解释能力**（轴1 只写 evidence 标注、轴2 只读组装），**不改判定结果、不改 α、不放开 apply**。稳定性优先于提速，不动生产主路径。

### 7.2 结构性约束（不可绕过）

- **门一 n 结构性封顶于 archive**：`build_historical_pairs` 取 `set(history)∩set(archive)`（`signal_gate.py:475`），天花板 = archive 199 期。
- **历史不可回填**：signal_score 需开奖前 6 模型分布，仅存于 `raw_model_scores.jsonl`（59~63 期）或 archive 重建（199 期）；**2026070 期前无存档预测 ⇒ 无法重建 s** ⇒ 门一 n **只能前向累积**。
- **收益饱和**：全量 7746 期时 MDE≈+2.3pp ⇒ 「扩数据」不是门一的解药，真正杠杆是**轴1c（连续统计量）**。
- **门二不受 archive 约束**：数据源是 history（7746），扩窗 n 100→10³ 为只读、零存储影响。

### 7.3 待决/已知缺口

| # | 缺口 | 级别 | 说明 |
|---|------|------|------|
| 1 | **effect_data 组装管线缺失**（ADR-03 缺口②） | 🔴 严重 | 闭环形同虚设；须补只读管线使 harness"有数据可跑" |
| 2 | **两处 `except: pass` 静默吞** | 🟠 高 | `oc_runtime.py:58` / `oc_control.py:283`；违反"fail-open 必留痕"铁律 |
| 3 | **α 双源后门** | 🟠 高 | `signal_gate.py:207` 可绕过 constants 静默放松门一 α；须双源冻结锁 |
| 4 | **时间单一真源缺失**（22:00 vs 23:01） | 🟡 中 | 建议 OC 调度只读 `pl5_proc_utils` 锚点常量 + config，禁第三处硬编码 |
| 5 | **ledger 无 fsync / 无 schema_version** | 🟡 中 | 崩溃可能留半截行；建议原子追加 + 读取侧容错计数 |
| 6 | **OC bus span 尚未激活**（未跑过） | 🟡 中 | 今晚 23:01 周期首次生效；下周期须验证 M5 覆盖率 ≥95% |

---

## ✅ 行动清单（按优先级排序）

| # | 行动 | 负责角色 | 紧急度 | 预期完成 |
|---|------|---------|--------|---------|
| 1 | 落 **轴2 effect_data 只读组装器**：定义 `EffectDataProvider`(Protocol)，生产复用 `strategy_evaluator.backtest_paired_diffs:542`，测试注入合成 provider；`run_oc_apply.py:90` 改为「先查 provider，缺省回退 `{}`」 | Archi→Cody | **P0** | 本周期内 |
| 2 | 落 **ADR-01 三态功效标注**：`classification/MDE/power` 入 evidence（不改放行）；MDE 复用 `process_monitor.py:916`，桥接复用 `noninferiority_gate`/`walkforward_evaluator.py:335` | Archi→Cody | **P0** | 本周期内 |
| 3 | **两处静默 except 加降级留痕**（`oc_runtime.py:58` / `oc_control.py:280-284`），以 `_write_back_actuator` 的 `written/error` 为模板 | Tessa→Cody | **P0** | 本周期内 |
| 4 | **双源冻结 + 回归锁**：锁 `constants.py:19-21,33` **与** `signal_gate.py:47-48,207-209` 两组；空 effect_data→BELOW_GATE / n<N_MIN 强制拦 / 开关 OFF 不回写 / dry-run==0 | Tessa | **P1** | 下一批 |
| 5 | **门二扩 walk-forward 配对窗**（`test_window 20→` 更大，n 100→10³） | Archi→Cody | **P1** | 下一批 |
| 6 | **预注册 SEA + 评估轴1c 连续统计量**（双侧；须客户签字后并列报告，禁事后择优） | Archi | **P1** | 待预注册 |
| 7 | **可观测埋点接入**：每次 sweep 落 `classification/MDE/power`；巡检入口接 `pre_audit_lock_active()` 单源 + 避 22:56–23:25 + 内存门 85% | Rex→Cody | **P2** | 加固批 |
| 8 | **台账加固**：初始化 `oc_promotion_ledger.jsonl` + `fsync` 原子追加 + `schema_version`；OC 台账滚动归档 | Rex→Cody | **P2** | 加固批 |

---

## ⚠️ 待完善 / 已知局限

- 本设计**只增加观测/解释能力**，**未、也不应**改变任何判定结果、α、或放开 apply。全部结论的前提是 `OC_APPLY_ENABLED=False` 与生产隔离不变。
- **ADR-01 的 SEA（最小可关心效应）尚未预注册**；在 SEA 缺位时，`NO_ACTIONABLE_EDGE` vs `INCONCLUSIVE_LOW_POWER` 的边界无法最终判定，只能给出 `MDE` 供客户裁定。
- **门一功效瓶颈是结构性的**（统计量 + archive 199 硬顶），本设计**不承诺**通过扩容解决；轴1c 是否获批取决于预注册流程。
- **OC bus span 覆盖率（M5）当前无法验证**（文件未激活）：v2 埋点于 2026-10-14 11:59:53 提交（`4430b01`），最近一次日循环（10-13 23:20→10-14 05:15:50）**早于该提交**，故"文件不存在"是**未跑过**而非写入失败；须在今晚 23:01 周期后复验。
- SRE 复述的 **"22:00 起"与源码 "23:01" 不一致**，已按源码为准并列为风险；如存在 22:00 的其它语义（如字节码重载约定），需澄清后修订。
- 本文档的 MDE/power 数值为**闭式估算**（α=0.05, power=0.8, baseline=0.80），非本轮实测校准结果。

---

## 📚 数据来源 & 成员产出索引

| 成员 | 职责 | 原始产出要点 |
|------|------|------------|
| **Archi（系统架构师）** | 需求与目标、问题分类学、高层设计（两轴）、ADR-01~04、风险与权衡、修订1-3 | 双门实测基线（history 7746 / archive 199 / 门一 n≈198 / MDE≈+2.3pp 饱和）；两轴 7 子项；4 ADR；双源冻结清单；provider 契约 |
| **Rex（SRE 工程师）** | 可运维性与可靠性 | 指标表 M1–M9；三层 gate-level 控制图；告警 A1–A8 + 不得告警清单；exploration budget；时序协调（23:01/22:56/45min）；Runbook R1–R5；时间真源核实 |
| **Tessa（测试专家）** | 测试策略 | 功效验收口径（MDE↓/power↑且α不变）；合成受控实验（Wilson CI / 单调性 / MDE 闭式）；回归锁清单；分层 L0–L4；CI 接入；§F gate_health↔classification 桥接 |
| **Docu（技术文档师）** | 文档结构与编辑规范 | 三段式蓝图；三条阅读路径；章节-决策映射；术语/证据/符号约定；交付前复核清单 |

**关键证据文件**：`src/core/adaptive/signal_gate.py`、`src/core/self_learn_guidance/admission_gate.py`、`src/core/self_learn_guidance/constants.py`、`src/core/observability/oc_control.py`、`src/core/observability/oc_runtime.py`、`src/app/auto_scheduler_v8.py`、`scripts/run_oc_apply.py`、`logs/signal_gate_ledger.jsonl`、`logs/direction_card_gate_stats.json`、`monitor/pl5_proc_utils.py`、`config/scheduler_config_v8.json`。

---

> 本报告由工程保障团队 AI 协作生成，关键决策（尤其 ADR-04 统计量变更与 SEA 预注册）请由人类工程负责人复核。
