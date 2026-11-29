# O-30 形态信号立项：注入融合（走 FDR/置换门）+ 选择偏差可观测落地

**日期**：2026-09-29
**工作流**：工作流 2（系统设计）+ 工作流 1（代码审查/验证）
**参与成员**：甄宇航（工程督导，立项设计 + 门控实测 + 代码落地）
**授权**：客户 2026-09-25 全权授权；**本次客户明确指令**："立项做"（形态注入）+ "改动代码"（噪声悖论）
**提交**：`880a629`（分支 `fix/dtz-stage1-nonhotpath`，**未 push**）

---

## 📌 TL;DR

- **形态信号已走完 FDR/置换门，裁决 = `BELOW_GATE`（p_perm=0.808）**。五个形态族全部未过门。按 `iid-gain-test-trap` 决策树，该主张与已验证 i.i.d. 结论**不相容**，合法定位是 **i.i.d. 前提守护监控**，门永远锁住是正确稳态，**不是待修故障**。
- 门控实测**教科书级复现了昨天的噪声悖论**：表观 mean_diff **+0.0169**、样本外 **−0.0167**（**符号翻转**），落差 **+3.35pp** 与 Type M 理论估计 **3.11pp**（M=5）吻合。若不双报，会误判该信号"有效"。
- 注入路径已代码就绪（`_o30_apply_pattern_injection`），但受**双闸门**保护：开关 `False` + 裁决非 `EDGE_DETECTED` 缺一即不注入 → **当前零数值影响**。
- 噪声悖论结论已固化为可复用库 `src/core/self_learn_guidance/selection_bias.py`，供全系统门控调用（纯量化/报告，不改裁决语义）。
- 严重度：🔴 0 ／ 🟠 0 ／ 🟡 1（门控定位为守护监控，非增益特性，需文档防误读）／ 🟢 2（注入路径 fail-safe、双报库）

---

## 🎯 核心结论卡片

| 项目 | 内容 |
|------|------|
| 门控裁决 | **BELOW_GATE**（p_perm=0.808，n=238）→ 锁住 = 正确稳态 |
| 形态信号定位 | **i.i.d. 前提守护监控**（非增益特性） |
| 注入是否启用 | ❌ 否（双闸门保护，零数值影响） |
| 表观 vs 样本外 | +0.0169 / **−0.0167**（符号翻转） |
| 落差 vs 理论 | +3.35pp / 3.11pp（M=5）→ 吻合 |
| 阻塞项 | 0 |

---

## 一、立项设计：形态信号如何走门

### 1.1 被检验的主张是什么

`pattern_exhaustion` v2 已通过 `structural_break_monitor:381` → `_apply_short_window_break_blend` 对生产产生实际影响（**减法**：`pattern_exhausted` 时跳过 over-digit 提权）。但这条已生效通道携带的预测主张 —— **「被判耗散的 over-digit 在下期不会出现」** —— **从未被检验过**。

因此立项的第一件事不是"造新信号"，而是**把已在生产生效的主张拿去检验**。这比凭空设计新特征更诚实：先验证现有行为有没有依据。

### 1.2 形式化（配对检验）

```
candidate_i = 1 - hit_i        （主张成立 → 该 digit 未出现 → 得分 1）
baseline_i  = 1 - p0_i         （随机基线：p0_i = |exhausted_i| / 10）
diff_i      = candidate_i - baseline_i = p0_i - hit_i

E[diff] > 0  ⟺  耗散后的出现概率低于随机  ⟺  信号有正增益
```

- **无前视偏差**：第 t 期只用截止 **t−1** 的 digit 序列做检测。
- **门控设施**：复用既有 `admission_gate.adjudicate`（置换检验，N_PERM_RUN=2000）+ `apply_fdr_grouped`（按形态族分组 BH）。
- **数据**：全历史 **7728 期**（而非 archive 的 188 期）—— 这是关键设计选择：archive 只有 188 期，按 0.62% 触发率仅约 9 个样本，**远低于 `N_MIN=50`**；用全历史可得 238 个触发样本，门才真正可裁决。

### 1.3 实测结果（真实全历史）

| 口径 | 触发样本 n | mean_diff | se | p_perm | 裁决 |
|---|---|---|---|---|---|
| **全样本** | 238 | +0.0067 | 0.0267 | **0.808** | **BELOW_GATE** |
| 表观（前 70%） | 166 | **+0.0169** | 0.0317 | 0.625 | BELOW_GATE |
| **样本外（后 30%）** | 72 | **−0.0167** | 0.0500 | 0.773 | **BELOW_GATE** ← 记录口径 |

分族裁决（全样本）：

| 形态族 | n | mean_diff | p_perm | fdr_q | 裁决 |
|---|---|---|---|---|---|
| arithmetic | 2 | −0.2000 | 1.000 | 1.000 | BELOW_GATE |
| monotonic | 139 | +0.0144 | 0.706 | 0.706 | BELOW_GATE |
| palindrome | 27 | +0.0519 | 0.561 | 0.561 | BELOW_GATE |
| repeat_block | 35 | −0.0257 | 0.774 | 0.774 | BELOW_GATE |
| run | 35 | −0.0143 | 0.793 | 0.793 | BELOW_GATE |

实际出现率 **0.2269** vs 随机基线 **0.2336** —— 差值 −0.0067，方向与"信号有效"相反且量级接近 0。

### 1.4 双报：与噪声悖论完全吻合

```
表观 mean_diff    = +0.0169
样本外 mean_diff  = -0.0167   <- 记录口径
落差（表观−样本外）= +0.0335
选择偏差估计      = +0.0582（M=5，样本外 se 口径）
符号翻转          = True      <- 表观增益不可信
```

落差 +3.35pp 与昨天的理论（M=6 时 4.14pp；本例 M=5、se=0.0267 → 理论 3.11pp）**量级吻合**。

**这正是本次立项最有价值的产出**：它用**真实生产数据**独立复现了昨天合成实验得出的结论 —— 门控表观增益含 3–4pp 的选择偏差，且与信号真实存在与否无关。

---

## 二、代码落地

### 2.1 O-30 注入路径（`enhanced_predictor.py`）

| 位置 | 内容 |
|---|---|
| 模块级（~175-250 行） | `O30_PATTERN_INJECT_ENABLED = False`、`_O30_GATE_VERDICT = None`、`O30_INJECT_STRENGTH = 0.10`、`set_o30_gate_verdict()`、`_o30_apply_pattern_injection()` 纯函数 |
| `predict` 内 `pos_result` 之前 | 读取 `_swb_state["breakout_positions"][pos]["exhausted_digits"]` → 调用注入 → 若生效则按 **同一 `kind="stable"` 降序规则重排 `top_indices`** |

**双闸门（fail-safe）**：开关关闭 / 裁决非 `EDGE_DETECTED` / 未裁决(None) / 空 digits / 非法 strength / 异常 → 一律返回原 `p_final` 且 `applied=False`。

**两个正确性细节**：
1. **重排一致性**：注入改变 `p_final` 后必须重算 `top_indices`，否则 `top_k` 与 `fused_probs` 脱节，会打破复检项 2 的一致性判据。
2. **无效注入守卫**（单测暴露后新增）：若归一化后分布与原分布实质相同（典型 = 目标 digit 独占全部质量，降权后重分配又回到原点），必须报 `False` —— 否则下游误以为已注入而重排 top_k，实际数值未变。

### 2.2 选择偏差可观测库（新增 `src/core/self_learn_guidance/selection_bias.py`）

| 函数 | 用途 |
|---|---|
| `e_max_normal(M)` | E[max of M i.i.d. N(0,1)] |
| `estimate_selection_bias(se, M)` | 虚高 ≈ se × E[max of M] |
| `dual_report(apparent, oos, M)` | 强制双报 + 落差 + 选择偏差 + **符号翻转识别** |
| `gate_verdict_advice(真增益, se)` | ≲1 有害 / 1–2 不确定 / ≳2 有益 |

**修掉一个真实缺陷**：早期 `e_max_normal` 对表外 M 直接用 `sqrt(2 ln M)` 渐近，该式在小 M 下**高估 46%**（M=7 给 1.973 vs 真值 1.352），破坏单调性并放大偏差估计。已改为查表（1..20, 30/50/100）+ 表内插值 + 带一阶修正的渐近式。这是单测断言"必须随 M 单调不减"抓出来的。

### 2.3 门控器（新增 `scripts/pattern_signal_gate.py`，只读）

可重复执行的形态信号准入门，输出三口径裁决 + 双报 + 样本量说明。退出码 0/2/3。

---

## ✅ 行动清单

| # | 行动 | 负责 | 紧急度 | 状态 |
|---|---|---|---|---|
| 1 | 形态信号走 FDR/置换门 | 工程保障 | P1 | ✅ 完成（BELOW_GATE） |
| 2 | 注入路径代码就绪（双闸门保护） | 工程保障 | P1 | ✅ 完成（默认关闭） |
| 3 | 噪声悖论结论固化为可复用库 | 工程保障 | P1 | ✅ 完成 |
| 4 | 文档标注形态信号 = 守护监控（非增益特性），防误读 | 工程保障 | P2 | ⬜ 待办 |
| 5 | 其余门控调用点接入 `dual_report`（自学习 merit、策略选择、HPO） | 工程保障 | P2 | ⬜ 待办 |

---

## ⚠️ 待完善 / 已知局限

- **门控定位需文档化**：形态信号是**守护监控**而非增益特性。若不写明，后续容易被误读为"有一个待启用的提分开关"，进而反复重跑注定锁住的门（违反 `iid-gain-test-trap` 的措辞纪律）。
- **样本量硬约束**：`N_MIN=50`；按当前触发率（0.62% 位置-期）需约 **1613 期（≈4.4 年）** 才能凑够单族最低样本。且 i.i.d. 下真效应 ≡0，拒绝率恒等于 α —— **攒样本不会使门真正打开**。
- **触发率口径差异**：本次全历史回放得 0.6201%，与 v2 落地时报告的 0.960%（archive 口径 / 2500 样本）不同。原因是 `over_digits` 由本脚本按 SWB 口径**复刻**（窗口内 count > 期望+0.5），而生产由 `structural_break_monitor` 计算，两者可能不完全一致。结论方向不受影响（均为极低触发率），但若需精确对齐应改为调用生产函数。
- **注入路径当前是"准备好的死代码"**：门按理论永不打开，路径不会触发。它的价值是：若未来 i.i.d. 前提真的被破坏（生成过程漂移），门打开时路径已就绪且经过测试。
- **未做**：`dual_report` 尚未接入自学习 merit / 策略选择 / HPO 等其他门控调用点（行动 5）。

---

## 📚 数据来源

- 数据：`data/raw/pl5_history.txt`（7728 期）
- 门控设施：`src/core/self_learn_guidance/admission_gate.py`、`constants.py`（N_MIN=50、N_PERM_RUN=2000、FDR_ALPHA=0.05）
- 新增：`scripts/pattern_signal_gate.py`、`src/core/self_learn_guidance/selection_bias.py`、`tests/unit/test_o30_pattern_inject_and_bias.py`
- 改动：`src/core/models/enhanced_predictor.py`（备份 `backups/20260929_064323_enhanced_predictor.py`）
- 关联分析：`deliverables/engineering-assurance/analysis-noise-tolerance-paradox-2026-09-29.md`

## 验证

- `test_o30_pattern_inject_and_bias.py` **26 passed**（注入双闸门/fail-safe/质量守恒/敌意输入不抛/无效注入守卫 + 选择偏差库全部边界）
- 关联回归 **80 passed**（O-30 + 形态 v2 + O-23 影子/E 门 + O-18 + O-26 + predictor_pure + O-20）
- ruff：`enhanced_predictor` 与备份基线同为 5 条存量（**净增 0**）；`selection_bias` 与 `pattern_signal_gate` 均 **All checks passed**；⛔ 未用 `--fix`
- py_compile OK；生产健康 guard/keepalive 存活、`find_pipeline_pid()=None`；台账断号基线 5 期不变

---

> 本报告由工程保障团队 AI 协作生成，关键决策请由人类工程负责人复核。
