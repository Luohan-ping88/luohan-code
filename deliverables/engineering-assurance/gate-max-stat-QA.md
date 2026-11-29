# max-statistic 门控改造 · 独立 QA 验收报告

- **被验对象**：`src/core/adaptive/signal_gate.py`（`547+/86-`，默认门由「FDR ∧ 置换双门」改为「单一 max-statistic 门」）+ `config/model_config.yaml`（6 行）+ `scripts/validate_max_gate.py`
- **验证者**：QA（Edward）｜**权限**：只验不改（未修改 `signal_gate.py` / `validate_max_gate.py` / 配置，未 commit）
- **数据**：`build_historical_pairs()` 真实 207 期（2026070–2026281），真实逐位置命中率 **0.7343 / 0.7971 / 0.7971 / 0.8213 / 0.7729**
- **运行环境**：`F:/PL5/venv/Scripts/python.exe`（CPython 3.13.14），8 核，全部脚本只读调用生产函数

## 0. 结论总表

| 项 | 内容 | 结论 |
|---|---|---|
| **V1** | legacy 与 HEAD 旧模块逐字段等价（真实数据 + 10 组合成，含 NO_DATA） | **PASS**（11/11 场景 0 差异） |
| **V2** | H0 FPR 独立复测（换种子，2200 集合并）+ p_max 均匀性 + legacy 口径 FPR | **FAIL**（FPR=0.0317，CI 不含 0.05；方向为**保守**） |
| **V3** | 设计假设爆破：真实覆盖 0.85、score 无信息 | **FAIL**（+5pp ⇒ FPR 12.2%；+8pp ⇒ 29.5%） |
| **V4** | 功效 / MDE 复核（600 期 5pp；207 期 Δ 扫描；解析式对账） | **PASS**（12.86pp vs 解析 10.97pp，+17.3%） |
| **V5** | 生产零副作用 + legacy 回滚口径 + 配置改动行数 | **PASS**（12/12 子项） |
| **V6** | 确定性与性能 | **PASS**（同输入逐字段相同；单次 22ms） |
| **V7** | 代码质量（裸 except / 日志 / 依赖 / 冻结函数 / 校验脚本） | **PASS**（11/11） |

**总体判定：5 PASS / 2 FAIL。两项 FAIL 都不是"实现写错"，而是"口径与设计假设"层面的偏差**；V1/V5/V6/V7 证明确实没有引入回归、没有生产副作用，可回滚。建议：可上线（新门在真实数据上判定为 `BELOW_GATE`，与旧口径结论一致），但**必须把 V2 的 α 校准与 V3 的基线假设写进已知限制**，并在下一次迭代处理。

## 复现方式

```bash
cd F:/PL5
# V1 legacy 等价（Head 模块用 git show 落盘后 importlib 加载，注入 sys.modules）
PYTHONUTF8=1 venv/Scripts/python.exe deliverables/engineering-assurance/qa_gate_max/v1_legacy_equiv.py
# V2 FPR（1200 集，变化 bootstrap 种子 + 300 集固定生产种子对照）
PYTHONUTF8=1 venv/Scripts/python.exe deliverables/engineering-assurance/qa_gate_max/v2_fpr.py --n 1200 --n-fixed 300 --workers 7
# V2b 保守性根因（生产内部函数复算三种 p 定义）
PYTHONUTF8=1 venv/Scripts/python.exe deliverables/engineering-assurance/qa_gate_max/v2b_pvalue_diag.py --n 400 --workers 7
# V3 / V3b 基线偏移爆破
PYTHONUTF8=1 venv/Scripts/python.exe deliverables/engineering-assurance/qa_gate_max/v3_baseline_offset.py --n 200 --workers 7
PYTHONUTF8=1 venv/Scripts/python.exe deliverables/engineering-assurance/qa_gate_max/v3b_baseline_big.py --n 600 --workers 7
# V4 功效 / MDE
PYTHONUTF8=1 venv/Scripts/python.exe deliverables/engineering-assurance/qa_gate_max/v4_power_mde.py --n 300 --workers 7
# V5 生产副作用（自带 state 备份/还原）
PYTHONUTF8=1 venv/Scripts/python.exe deliverables/engineering-assurance/qa_gate_max/v5_prod_side_effects.py
# V6 + V7
PYTHONUTF8=1 venv/Scripts/python.exe deliverables/engineering-assurance/qa_gate_max/v6_v7_static.py
```

**种子纪律（未复用工程师的 `20260814` 派生序列）**

| 用途 | 我用的种子 |
|---|---|
| V2 数据集 / bootstrap | `771013+i` / `550117+i`（另 300 集固定生产种子 `20260814` 作敏感性对照） |
| V2b | 数据集 `480731+i`，bootstrap `580731+i` |
| V3a / V3b | `991127+…` / `313007+…` |
| V4 | `640219+…` |

---

## V1 legacy 等价性 —— PASS

**做法**：`git show HEAD:src/core/adaptive/signal_gate.py` 落盘为 `_old_signal_gate_head.py`（620 行），`importlib.util.spec_from_file_location` + `sys.modules["old_signal_gate_head"]` 加载（旧模块 import 全为绝对导入，无需相对导入注入）。逐字段比对 `verdict / fdr_edge / perm.p_perm / perm.perm_passed / best_cell.{position,threshold,n,k,rate,baseline,p,adj_p} / coverage / flagged_hit_rate / n_cells / n_periods`，并额外校验 `edge_detected == fdr_edge ∧ perm_passed` 与「包装层 `run_signal_gate_evaluation` ≡ 内核 `evaluate_signal_gate`」。

| # | 场景 | verdict | fdr_edge | p_perm | perm_passed | n_cells | coverage | best_cell | 差异 |
|---|---|---|---|---|---|---|---|---|---|
| 1 | **真实数据** n=207 | BELOW_GATE | False | 1.0 | False | 10 | 0.3140 | qian@0.1559 | 0 |
| 2 | 合成 n=207 H0 | BELOW_GATE | False | 0.75124 | False | 10 | 0.2995 | wan@0.1889 | 0 |
| 3 | 合成 n=400 植入 wan +10pp | BELOW_GATE | False | 0.94030 | False | 15 | 0.4000 | wan@0.1595 | 0 |
| 4 | 合成 n=400 `min_n=20` | BELOW_GATE | True | 1.0 | False | 25 | 0.1000 | ge@0.2614 | 0 |
| 5 | 合成 n=300 网格 0.60–0.95（触发分位回退） | BELOW_GATE | False | 1.0 | False | 15 | 0.3000 | wan@0.1636 | 0 |
| 6 | **NO_DATA** n=30（全被 min_n=50 过滤） | NO_DATA | False | 1.0 | False | 0 | 0 | None | 0 |
| 7 | **NO_DATA** pairs=[] | NO_DATA | False | 1.0 | False | 0 | 0 | None | 0 |
| 8 | 合成 n=207 alpha=0.01 | BELOW_GATE | False | 0.81592 | False | 10 | 0.4010 | qian@0.1381 | 0 |
| 9 | 合成 n=800 整位置 wan +15pp | BELOW_GATE | **True** | 0.37811 | False | 20 | 0.4000 | wan@0.1482 | 0 |
| 10 | 合成 n=500 score 依赖效应 | **EDGE_DETECTED** | True | 0.00498 | True | 15 | 0.3000 | qian@0.1668 | 0 |
| 11 | 合成 n=200 score 依赖效应（弱） | **EDGE_DETECTED** | True | 0.00498 | True | 10 | 0.3000 | shi@0.1767 | 0 |

- 覆盖了 legacy 的三条分支：`BELOW_GATE`、`EDGE_DETECTED`、`NO_DATA`，以及分位回退与 α 变更。
- `p_perm` 固定种子可复现（V6 复跑两次逐字段相同）；场景 1 的 `p_perm` 与 HEAD 版同为 `1.0`，场景 2/3 的分数值也逐位相同 ⇒ **argmin(adjusted) 平局依赖的格顺序未被抽取函数打乱**（`_eval_grid` 的 `POSITIONS × grid` 顺序保留）。

**结论：PASS。** 回滚通道真实可用，不是"看起来能用"。

---

## V2 H0 FPR 独立复测 —— **FAIL**（方向：保守，非假阳失控）

**DGP**：score = 真实信号分有放回重采样；`hit ~ Bernoulli(0.8)`，与 score 完全独立；207 期；`alpha=0.05`，`n_sim=2000`。

| 批次 | 集数 | 新门检出 | 新门 FPR | Wilson 95% CI | 是否覆盖 0.05 |
|---|---|---|---|---|---|
| A 变化 bootstrap 种子 | 1200 | 38 | **0.0317** | **[0.0232, 0.0432]** | **否** |
| A（同批前 600 集，独立进程重跑） | 600 | 18 | 0.0300 | [0.0191, 0.0469] | 否 |
| B 固定生产种子 20260814 | 300 | 10 | 0.0333 | [0.0182, 0.0603] | 是（区间宽） |
| V3b 严格 0.80 参考档（独立种子） | 600 | 22 | 0.0367 | [0.0243, 0.0549] | 是（勉强） |
| V2b 独立种子 | 400 | 14 | 0.0350 | [0.0210, 0.0579] | 是 |
| **合并（三套独立种子）** | **2200** | **74** | **0.0336** | **[0.0269, 0.0420]** | **否** |

- **p_max 均匀性**：KS D = **0.0635**，p = **1.2e-4**（n=1200）⇒ 拒绝 U(0,1)；`p_max` 均值 0.5286、中位数 0.5260（H0 应 ≈0.5）⇒ 系统性**偏大**，与 FPR 偏低同向。
- **legacy 口径 FPR**：11/1200 = **0.0092**，CI [0.0051, 0.0163] ⇒ **≈0.01 成立**，`α_eff` 塌陷的事实被独立复现。
- 工程师自报 `12/300=0.040`（其 CI 约 [0.023, 0.068]，覆盖 0.05）**不是假数字，是样本量不足以分辨 0.033 与 0.05**（真值 0.033 时 n=300 的点估计落在 0.040 完全正常）。

### 根因定位（V2b，用生产内部函数只读复算，不改源码）

| p 值定义 | 检出/400 | FPR | Wilson 95% CI |
|---|---|---|---|
| `p_prod = (1+#{null≥obs})/(1+n_sim)`（**生产**，`signal_gate.py:536-538`） | 14 | **0.0350** | [0.0210, 0.0579] |
| `p_excl = (1+#{null>obs})/(1+n_sim)`（并列不计入） | 25 | 0.0625 | [0.0427, 0.0906] |
| **`p_mid`（并列折半，标准 mid-p）** | 22 | **0.0550** | [0.0366, 0.0819] |

- **并列质量** `mean(#{null==obs}/n_sim) = 0.0713`（中位 0.0765，最大 0.1295）。
- ⇒ 保守性来源：**max-z 是离散统计量（k 为整数、n 固定故 z 落在格点上），`>=` 把约 7% 的并列质量算进拒绝侧，叠加 +1 校正**，使名义 5% 实际落在 **3.2–3.5%**。这**不是** `_max_stat_null` 的构造错误（V4-D 与 V2b 的 `p_excl` 都表明零分布本身是对的），而是**p 值定义**的性质。

**影响与定性**
- 该 FAIL 的方向是**少报警**（更保守），不构成生产安全风险；但它使「α_eff 回到 5%」这一写在 `signal_gate.py:19-27` 与 `config/model_config.yaml:239-240` 的**目标值未达成**（实为 ~3.3%），并直接压低 V4 的功效。
- 若要真正校准到 5%：改 **mid-p**（实测 0.0550，CI 覆盖 0.05）或对并列做随机化 tie-break。二者都是**口径变更**，需客户拍板，QA 不建议工程师单方面改。

---

## V3 baseline 假设爆破 —— **FAIL**（设计假设层）

**DGP（严格"边际偏高但无 edge"）**：位置 `wan` 真实命中率 = r，其余 4 位 0.80；`hit ⊥ score`；207 期；`n_sim=2000`。

| 真实 wan 覆盖率 | 偏离 0.8 | 集数 | 新门 FPR | Wilson 95% CI | legacy FPR |
|---|---|---|---|---|---|
| 0.80 | +0.0 pp | 200 | 0.0400 | [0.0204, 0.0769] | 0.0150 |
| 0.80 | +0.0 pp | 600 | 0.0367 | [0.0243, 0.0549] | 0.0133 |
| 0.82 | +2.0 pp | 200 | 0.0700 | [0.0422, 0.1141] | 0.0150 |
| 0.82 | +2.0 pp | 600 | 0.0550 | [0.0394, 0.0762] | 0.0167 |
| 0.83 | +3.0 pp | 200 | 0.0450 | [0.0239, 0.0833] | 0.0150 |
| **0.85** | **+5.0 pp** | 200 | **0.1150** | [0.0779, 0.1666] | 0.0250 |
| **0.85** | **+5.0 pp** | **600** | **0.1217** | **[0.0979, 0.1503]** | 0.0233 |
| 0.88 | +8.0 pp | 200 | **0.2950** | **[0.2361, 0.3616]** | 0.0400 |

- +5pp 档（600 集）对 nominal 5% 的双侧二项检验 **p = 5.95e-12** ⇒ FPR 是名义值的 **2.4 倍**，`max_stat` 均值从 1.27 抬到 1.67。**CI 下界 0.0979 恰未越过 0.10**，所以"显著 >0.10"这条字面判据在 +5pp 档是**擦边未达成**；+8pp 档（0.2950，CI 下界 0.2361，200 集）**明确达成**。
- **真实数据离 0.8 有多远**：`wan 0.7343 (−6.57pp, 单侧 p=0.991)`、`qian/bai 0.7971 (−0.29pp, p=0.582)`、`shi 0.8213 (+2.13pp, p=0.252)`、`ge 0.7729 (−2.71pp, p=0.855)` ⇒ **5 个位置中 4 个低于 0.8，最大正偏离仅 +2.13pp（且在 0.8 的 1 个标准误内，SE=2.78pp）**。
- **最贴近现实的档**：把上述真实逐位置命中率原样灌入"无 score 依赖"的 H0 数据，600 集 FPR = **0.0333**，CI [0.0217, 0.0509] ⇒ **当前生产数据下该假设没有被触发**。

### 为什么仍判 FAIL（且这比字面判据更严重）

1. 零分布把 `p0` 硬钉在调用方传入的 `baseline`（`_cell_z` `signal_gate.py:273`；`_max_stat_null` 抽样 `signal_gate.py:425`），**没有对逐位置经验命中率做任何估计或偏差校正**。任何"位置级边际偏高"都被无条件读成 edge。
2. 真正的缺陷是一个**不对称**（本报告最重要的一条结论）：

   | | 阈值 | 出处 |
   |---|---|---|
   | 假阳开始被显著抬高的基线偏差 | **+3 ~ +5 pp**（+5pp ⇒ FPR 12.2%） | 本项 |
   | 真效应 80% 功效所需 Δ（207 期） | **+12.86 pp** | V4-B |

   ⇒ 在 207 期的样本量下，**这个门对"基线偏差"的灵敏度是对"真 effect"的 2.5–4 倍**。它事实上更像"逐位置命中率偏离 0.8 的探测器"，而不是"edge 探测器"。这是设计级判断，不是实现缺陷，但会直接决定 `EDGE_DETECTED` 这个字的可信度。

**触发条件（明确写出供决策）**：任一位真实 top-8 覆盖率 ≥ 0.85 且期数 ~207 时，新门 FPR 从 5% 升到 ~12%；≥0.88 时升到 ~30%。当前 207 期数据下**未触发**（4/5 位置低于 0.8，最大正偏离 +2.13pp）。**风险是潜伏的**：某位连续 200 期偏高 5pp 是完全可能在真实开奖序列里出现的量级（`shi` 已经到 +2.13pp、`wan` 到 −6.57pp）。

---

## V4 功效与 MDE —— PASS

| | 我的复测 | 工程师自报 | 判定 |
|---|---|---|---|
| 600 期、单位置 +5pp、300 集 | power **0.327**，CI [0.276, 0.382] | 0.28 | 一致（0.28 落在我的 CI 内） |
| 207 期 80% 功效点 | **12.86 pp** | 12.80 pp | 一致（差 0.06pp） |
| legacy 600 期 +5pp | power 0.073 | 0.09 | 一致（同量级） |
| 解析式 @ `mde_basis_n`=82 | 10.97 pp | — | 实测/解析 = **+17.3%**（判据 ≤30%） |

**207 期 Δ 扫描（300 集/Δ）**

| Δ (pp) | 5 | 8 | 10 | 12 | 13 |
|---|---|---|---|---|---|
| 新门 power | 0.120 [0.088,0.162] | 0.290 [0.242,0.344] | 0.523 [0.467,0.579] | 0.737 [0.684,0.783] | **0.810** [0.762,0.850] |
| legacy power | 0.033 | 0.053 | 0.017 | 0.037 | 0.030 |
| 平均 n_ref | 82.3 | 82.2 | 82.1 | 82.2 | 82.3 |

**单格满样本对照（隔离差异来源，150 集/Δ，`grid=[-1e9]`、仅 1 位置 ⇒ 1 格、n=207）**

- 实测 80% 功效 = **6.95 pp** vs 解析式 @n=207 = **6.91 pp**（**+0.5%**）。
- ⇒ 解析式公式与实现**互相验证通过**；V4-C 的 +17.3% 全部来自 **max 多重性 + 阈值子集化**（n_ref 从 207 降到 82），不是实现错误。超过 30% 的判据未触发。

**副作用提示（非 FAIL，但需向下游写清）**：207 期下 MDE 12.86pp 意味着"未检出"几乎不含信息量（真实逐位置命中率本身就有 −6.6pp 的偏离）。`BELOW_GATE` 的语义限定（「准入闸门，非真伪判定」）写得很对，这个数字应同步进 PRD/汇报口径。

---

## V5 生产零副作用 + 回滚口径 + 配置行数 —— PASS（12/12）

受控调用方式与生产一致：`cfg = model_config.yaml` 的 `signal_gate` 块（`gate_mode=max`、`max_stat_gate.n_sim=2000`、`permutation={n_perm:200, seed:20260814, alpha:0.05}`、`enabled=false`）。

| 检查项 | 结论 | 证据 |
|---|---|---|
| sweep 后仅 ledger 追加 + state 更新 | PASS | 变更 `['models\\signal_gate_state.json']`；无新增/删除文件；ledger 97→98 行 |
| 不触碰 `models/*.pkl` | PASS | `enhanced_predictor_v10.pkl` md5/mtime 不变 |
| 不触碰 `data/archive/prediction_archive.json` | PASS | md5 不变 |
| 不触碰 `config/**` | PASS | 全部 yaml/json md5 不变 |
| ledger 恰好追加 1 行 | PASS | 97 → 98 |
| state 为新 schema | PASS | 14 键，含 `gate_mode/p_max/max_stat/mde_pp/mde_basis_n/edge_detected` |
| `state.gate_mode == "max"` | PASS | `'max'` |
| ledger 末行结构 | PASS | `type=signal_gate_sweep`、`gate_mode=max`、`p_max=0.90805`、`verdict=BELOW_GATE` |
| **`gate_mode=legacy` 后回到旧口径** | PASS | state `{verdict:BELOW_GATE, fdr_edge:False, perm_passed:False, edge_detected:False, best_threshold:0.1559}` ≡ HEAD 模块同数据结果 |
| legacy 下 `p_max/max_stat` 为 `None`（不写假值） | PASS | `None / None` |
| **state 已从备份还原** | PASS | md5 `756f3d16e08708cdbc30f18d1b509fd6`（与改动前逐字节一致） |
| 配置改动行数 | PASS | `+6 / −0`；其中 3 行注释，**生效 3 行**：`gate_mode: max`、`max_stat_gate:`、`n_sim: 2000` |

- 我做的两次受控调用共追加 **2 行** ledger（生产口径 1 + legacy 回滚 1），属被允许的追加；state 已还原，`config/` 未被我改动。
- 影子赛道未触发（`is_shadow_enabled("signal_gate")=False`），`models/shadow_tracks.json` md5/mtime 不变。

---

## V6 确定性与性能 —— PASS

| 检查项 | 结论 | 证据 |
|---|---|---|
| max 模式同输入两次逐字段相同 | PASS | 差异=无（含 `p_max/max_stat/null_q95/mde_*`） |
| legacy 模式同输入两次逐字段相同 | PASS | `p_perm=1.0` 可复现 |
| 跨进程重算一致 | PASS | 两个独立子进程输出逐字符相同（`max_stat=0.6201736729460423, p_max=0.9080459770114943, null_q95=2.319062047571775`） |
| 207 期 `n_sim=2000` 单次 < 5s | PASS | **median 22ms / max 23ms**（5 次，远优于 5s） |

---

## V7 代码质量 —— PASS（11/11）

| 检查项 | 结论 | 证据 |
|---|---|---|
| 无裸 `except:` | PASS | AST 扫描 0 处 |
| 本次新增代码的 except 均留日志 | PASS | 新增区间内无"无日志"handler；`_normalize_gate_mode` 走 `get_logger().warning` |
| 既存无日志 except（行 1051）未被本次触碰 | PASS | `load_runtime_conclusions._rd` 容错读盘返回 None，HEAD 已有（旧文件行 590），非回归 |
| 不 import `monitor.*` / `auto_scheduler_v8` | PASS | AST import 表 12 项，0 命中 |
| 无 TF/torch/keras/jax | PASS | 静态 0 命中；运行进程 `sys.modules` 0 命中 |
| `_permutation_gate` 零改动 | PASS | `co_code + co_names + co_varnames + co_consts(递归归一含嵌套 code)` 逐字节一致 |
| `_derive_grid` 零改动 | PASS | 同上（首次比对因嵌套 genexp code 对象误报，已修正比较器后 PASS） |
| `selective_sharpen` 零改动 | PASS | 同上 |
| `validate_max_gate.py` 调用生产函数 | PASS | 生产调用点 = `['build_historical_pairs', 'evaluate_signal_gate']` |
| `validate_max_gate.py` 未复刻统计量 | PASS | 无自建 `_cell_z` / `max_stat_null`；`analytic_mde_pp` 仅复用 `sg.Z_*` 常量 |
| 工程师单测 | PASS | `tests/unit/test_signal_gate_max_stat.py` **31 passed in 3.18s** |

---

## 额外发现（不计入 7 项，但影响"为什么改"的叙事）

**legacy 的 gate2 结构性看不见"整位置均匀偏移"，所以 `legacy power≈0.09` 不能单独用来证明"α 偏低导致功效损失"。**

实测（n=800、wan 真实命中率 0.95、score 无关）：最优格 `wan@0.1518, n=316, rate=0.9462`，而 **置换零分布均值 = 0.9461 ≈ 该位置边际命中率 0.9463，不是 baseline 0.8**，`p_perm=0.5647` ⇒ 明明子集命中率 94.6%，legacy 仍判 `BELOW_GATE`（V1 场景 9 同现象，`fdr_edge=True` 但 `perm_passed=False`）。
更直接：把 legacy 的 α 放宽到 **0.50**（名义的 10 倍），600 期 +5pp 的功效仍只有 **0.15**（α=0.05 时 0.075）。

⇒ `signal_gate.py:21-22 / :217` 那句「α 偏低与功效损失同源」**只对了一半**：α_eff≈0.9% 的事实成立（V2 复现 0.0092），但即使 α 校准到 5%，legacy 对"整位置均匀偏移"这一 DGP 仍然近乎无功效——因为 gate2 检验的是"子集 vs 整体"（score 关联性），不是"vs 绝对基线 0.8"。**新门的语义（对比绝对基线 0.8）才是客户要的那个问题**，所以改造方向正确；但代码里那句因果判断建议改成"α 塌陷 + gate2 检验的零假设与产品问题不一致"两点并列，否则下一个接手的人会误以为"只要把 α 修好，legacy 就够用"。

**其它小项**：`run_signal_gate_sweep` 里 `os.makedirs("logs"/"models", ...)` 用了相对路径（`signal_gate.py:987, 993`），HEAD 已有，非本次引入；`LOGS_DIR/MODELS_DIR` 已是绝对路径，建议后续顺手改成常量，避免 cwd 依赖。

---

## 给工程师的建议（我未改任何源码）

1. **V2（口径）**：把 `p_max` 从 `(1+#{≥})/(1+n_sim)` 改为 **mid-p**（`(0.5+#{>}+0.5*#{=})/(1+n_sim)`），实测 FPR 0.0550、CI 覆盖 0.05，且不改零分布构造。**属口径变更，须客户拍板**，不要单方面改。
2. **V3（设计）**：给"基线偏差"与"edge"一个可分离的处置，三选一——
   (a) 在门内加一道**基线等效性预检**（逐位置二项 vs 0.8，等价界 ±3pp），偏差超界时输出 `BASELINE_UNVERIFIED` 而不是 `EDGE_DETECTED`；
   (b) 零分布用**逐位置经验命中率**替代常数 0.8 做参数化 bootstrap（语义从"是否高于 0.8"变为"是否高于该位置自身基线"，需要客户确认这是否仍是 PRD 要的问题）；
   (c) 保持现状，但把「MDE 12.86pp ≫ 基线偏差触发阈 3–5pp」写进 PRD 的已知限制。
3. **文档**：`signal_gate.py:19-27`、`:217`、`config/model_config.yaml:239-240` 三处"α_eff 回到 5%/同源"的表述与实际（3.3%）不一致，建议改为"α_eff ≈ 3.3%（保守，并列计入所致；mid-p 可到 5.5%）"并补齐 legacy gate2 的零假设说明。
4. **可保留**：V1/V5/V6/V7 全部通过，回归面干净、回滚可用、性能充裕（22ms vs 5s 预算）、无生产副作用——这部分不需要返工。

---

## 最脆弱项（150 字结论）

**最脆弱是 V3 的设计假设，且它比 V2 更危险。** V2 的 α 偏差（实测 3.3% vs 名义 5%）方向保守、可量化、可用 mid-p 收口；V3 则是**潜伏型**：零分布把 0.8 钉死，逐位置边际偏高（+5pp）就让 FPR 从 5% 跳到 12.2%、+8pp 到 29.5%，而真实 `wan −6.6pp / shi +2.1pp` 说明这种量级在真实序列里本就存在。更关键的是不对称——假阳阈值仅需 +3~5pp，真检出却要 +12.86pp（207 期）⇒ 这个门目前更像"基线偏差探测器"。当前数据侥幸未触发（4/5 位置低于 0.8），属**未被证伪、也未被验证**。次脆弱是 V2 的 +17.3% MDE 差与 legacy 功效归因（gate2 零假设不一致，非纯 α 问题）。
