# PL5 P0–P2 执行报告（2026-11-07 12:30–12:5x）

**依据**：`pl5-short-term-tv-layer-report-2026-11-07.md` §6 处置建议，客户 12:30 指示「按建议执行」；13:0x 客户裁决「commit + 提升到 `src/core/adaptive/`」。
**范围**：P0 改造等价闸门口径（选 B）｜P1 复原短期检验层（**已提升**）｜P2 登记观察点。
**红线**：⛔ 未 push（仓库无远端）、未接生产主链、未改 171 列契约与权重、未写 `logs/models/data/health/config`、未改任何模型数值。
**补充（13:1x）**：三项本地 commit 已执行（见 §7），O-78 漂移归零。

---

## 0 结论（先看）

| 项 | 结果 |
|---|---|
| **P0-B 落地** | ✅ 三值口径已实现并接线：`src/core/ssl_pretrain/feasibility.py`（新）+ `evaluate.py::run_tost` + `scripts/_iid_equivalence_audit.py` |
| **最大收益** | 「`±0.5pp` 未确立等价」这类**零信息结论**被替换为**可量化的等价区间**：见下表 |
| **P1 落地** | ✅ 复原后**已提升**到 `src/core/adaptive/state_conditional.py` / `time_varying_equivalence.py` + CLI `scripts/short_term_tv_audit.py`（客户 13:0x 裁决） |
| **P2 落地** | ✅ 登记 2 个观察点与复测门；⛔ 未动 `config/mechanism_events.json`（原因见 §4） |
| **收口（13:1x）** | ✅ 4 项本地 commit（`62538c8` / `c60c5f9` / `fa890fb` / `b2b6f59`）；新增 21 项纯度锁；修掉共享 RNG 流缺陷（同种子不同 `--mode` 结果不一致）；**O-78 漂移归零 `REAL_EXIT=0`** |
| 验证 | 新增 22+21=**43 测试全过**；SSL 四件套 + O-37 + 总闸 + 纯度锁共 **243 passed**；`src/` **321 文件编译 0 失败**；ruff 全绿；纪律门 RC=0；`pre_deploy_smoke` 输出「今晚 23:01 可安全加载新代码」 |
| 漂移 | **已归零**：`REAL_EXIT=0`，`生产路径 .py` **0**，判定「✅ 无漂移」（提升后曾短暂 2，commit 后归零） |

### P0 的直接产出：等价区间被括出来了

同一份数据（7771 期），同一批 50 格，换个口径结论完全不同：

| 档位 | 改造前表述 | 改造后（三值口径） | 50 格等价 | 需 n/格 | 实际 | 判定 |
|---|---|---|---|---|---|---|
| ±0.5pp | 「未确立等价」← **零信息** | `UNDECIDABLE_AT_THIS_N` | 0/50 | **22,258** | 7,771（缺 2.86×） | 不可判定 |
| ±1.0pp | 「未达」 | `NOT_EQUIVALENT` | 43/50 | 5,565 | 7,771 | **可及，真拒绝** |
| ±1.5pp | 未报 | `NOT_EQUIVALENT` | 48/50 | 2,474 | 7,771 | 可及，真拒绝 |
| ±2.0pp | 未报 | `EQUIVALENT` | 50/50 | 1,392 | 7,771 | **可确立等价** |

⇒ **该数据可确立等价的最小界落在 (1.5pp, 2.0pp]**。精确核算：最大单格偏离 `bai/数字4 = +1.015pp`，CI 半宽 `0.696pp` ⇒ 界需 ≥ **1.71pp** 才能 50/50 通过。

**这才是对「长期有没有系统性偏置」的正确答案**：不是「未确立」这种既不能肯定也不能否定的空话，而是「**±1.71pp 以内可确立等价；±1.0pp 已被拒绝；±0.5pp 样本量不足，不可判定**」。

---

## 1 P0-B 变更清单

### 1.1 新增 `src/core/ssl_pretrain/feasibility.py`（约 200 行）

纯 stdlib（仅 `math`），无 logger、无 numpy/scipy、无 I/O。导出：

| 函数 | 作用 |
|---|---|
| `ci_halfwidth_pp(p, n, alpha)` | 单格 95% CI 半宽（pp） |
| `n_required(margin_pp, p, alpha, power)` | TOST 所需样本量（期/格） |
| `feasibility(margin_pp, n, ...)` | 该 margin 在 n 下是否**可及** + 缺口倍数 |
| `classify(margin_pp, n, tost_passed, ...)` | **三值**：`EQUIVALENT` / `NOT_EQUIVALENT` / `UNDECIDABLE_AT_THIS_N` |
| `explain(res)` | 统一中文表述，避免各调用点自行发挥 |

**核心语义**：样本量不足以支撑 margin 时，**无论 TOST 是「通过」还是「未通过」，一律判 `UNDECIDABLE_AT_THIS_N`** —— 因为该档位的两种取值都不携带关于数据的信息。

### 1.2 `src/core/ssl_pretrain/evaluate.py::run_tost`（M5）

```diff
         shift_classification = (
             "SHIFT_DETECTED__D5_ROLLBACK"
             if shift_detected
             else "NO_OBSERVED_SHIFT__EQUIVALENCE_NOT_ESTABLISHED"
         )
+        # 【2026-11-07 三值口径】±0.5pp 档在现有样本量下**数学上不可及**：
+        # 单格需 22,258 期（p=0.10/α=0.05/power=0.80），实际仅数千期。
+        from src.core.ssl_pretrain.feasibility import classify as _feas_classify
+
+        _n_eff = int(min(a_train.shape[0], a_oos.shape[0]))
+        feasibility_block = _feas_classify(0.5, _n_eff, conservative)
+        feasibility_block["n_reference"] = "min(train_rows, oos_rows)"
+        feasibility_block["applies_to"] = (
+            "仅 ±0.5pp 严格档等价性；不适用于 shift_detected 的偏移检出结论"
+        )
+        _feas_note = (...)
         if shift_detected:
```

- 返回字典新增 `"feasibility": feasibility_block`。
- `NO_OBSERVED_SHIFT` 分支的 `power_note` 改口径：从「属检验功效问题 / 无法确立等价」改为「**在当前样本量下不可判定**（附 CI 半宽、所需 n、缺口倍数）」，并明确 ⛔ 不得写成「未确立等价」。
- **未改** `conservative_passed`（仍 False）⇒ 放行行为逐位不变（D5/D6 语义不受影响）。

### 1.3 `scripts/_iid_equivalence_audit.py`

- 每个 margin 附 `feasibility` 块；结论行改三值标签；不可及档额外打印「需 n / 实际 / 缺口倍数 / CI 半宽」。
- 修一个自举缺陷：脚本原未把 `ROOT` 加入 `sys.path`，改后引入项目内模块时 `ModuleNotFoundError` ⇒ 在原处补 `sys.path.insert`。

**实跑输出（未改任何数值口径）**：

```
[TOST 等价性] Δ±0.5pp: 最差格 bai数字4 ⇒ 该样本量下不可判定
              Δ±1.0pp: 最差格 bai数字4 p=0.5179 ⇒ 拒绝等价
       ⚠ Δ±0.5pp 不可及：需 22258 期/格，实际 7771（缺 2.8642 倍），CI 半宽 0.667pp
[结论]
  · TOST ±1.0pp：拒绝等价；±0.5pp：该样本量下不可判定（不构成对数据的判断）
```

### 1.4 新增 `tests/unit/test_equivalence_feasibility.py`（22 项）

| 组 | 锁什么 |
|---|---|
| `TestNumericAnchors` | 数值锚点：`n_required(0.5)==22258`、`n_required(1.0)==5565`、`CI(7771)=0.667pp`、`CI(500)=2.630pp`；退化输入（n=0 → inf、margin≤0 → 天文数字） |
| `TestFeasibility` | 可及性判定与缺口倍数 |
| **`TestThreeValuedSemantics`** | **核心**：不可及档下「通过」与「未通过」**都判 UNDECIDABLE**；同一 TOST 结果随 n 变化而改变判定（反向注入） |
| `TestWordingDiscipline` | `explain()` 在 UNDECIDABLE 分支**禁止**出现「未确立等价 / 未达等价 / 等价未通过 / 不能证明等价」 |
| `TestPurity` | AST 检查：不得引入 scipy / numpy |
| **`TestWiringLock`** | AST 锁：`evaluate.py::run_tost` 必须真的输出 `feasibility` 键，防止未来重构静默丢弃；附反向验证 |

---

## 2 P1 复原短期检验层

| 文件（**提升后现行路径**） | 行数级 | 内容 |
|---|---|---|
| `src/core/adaptive/state_conditional.py` | ~270 | C(k) 条件连长（二项 + 置换门 + 加权趋势 + `min_events` 过滤）、块级序列依赖（`corr(f_b,f_{b+1})` + 2×2 卡方）、滞后互信息。**复原 2026-08-14 原口径** |
| `src/core/adaptive/time_varying_equivalence.py` | ~250 | TOST 可行性与滚动版、二值分割变点（Bernoulli LR + BIC）、段内偏离、H0 参数自助、段内/段外 MI 差 |
| `scripts/short_term_tv_audit.py` | ~210 | CLI：`--mode {s1,s2,all}`、`--min-seg`、`--max-cp`、`--min-events`、`--n-perm`、`--n-boot`、`--seed`、`--out` |
| `tests/unit/test_adaptive_tv_purity.py` | ~180 | 21 项纯度结构锁：导入白名单、零 I/O、零 logger、与 `feasibility.py` 口径一致、`min_events` 有效性、`test_lock_has_teeth` 反向自检 |

> **路径演变**：初始复原落在 `scripts/_tv_core.py` / `scripts/_tv_timevarying.py`（零漂移），
> 客户 13:0x 裁决「commit + 提升」后迁入 `src/core/adaptive/`，原两个 `scripts/_tv_*.py` 已删除、
> 仓库内零残留引用（`grep -rn "_tv_core\|_tv_timevarying" --include=*.py` 为空）。

**提升为何安全（裁决前实测，非推断）**：

| 检查项 | 实测值 | 判定 |
|---|---|---|
| `import src.core.adaptive` 代价 | **0.402s**，627 模块 | 可接受（CLI 本就 import pandas） |
| 是否连带重依赖 | matplotlib / scipy / sklearn / lightgbm / torch **均未加载** | 安全 |
| 包内 `__init__.py` 是急切导入 | 是（连带 `engine`/`interpreter`/`super_learning`） | 已量化，非阻塞 |
| 命名冲突 | 不复用旧名 `pl5_state_conditional`，避免「已退役模块复活」歧义 | 合规 |
| 退役台账 | `config/module_archive_overrides.yaml` 中无 `adaptive` 相关条目 | 无碰撞 |

**为什么当时一度放 `scripts/`**：
`_recheck_worktree_drift.py:157-161` 的 `prod_py` 前缀是 `("src/", "monitor/", "pl5_", "main.py")`，`scripts/` 不在内；放 `src/` 会让 O-78 漂移 1→3。**先 commit 再提升**即消除该约束 —— 已按此顺序执行。

**复原保真度（逐位对照 2026-08-14 原报告）**：

| 指标 | 本次 | 原报告 |
|---|---|---|
| `bai/odd/W=150` r | −0.3571 | −0.3571 |
| `wan/odd` max\|C−0.5\| | 0.1415（k=7） | 0.1415（k=7） |
| `wan/big` max\|C−0.5\| | 0.1286（k=8） | 0.1286（k=8） |

**实跑复核（`--mode all`）**：C(k) 10 项**无一 p<0.05**（最近门 `wan/odd` p=0.0723）；块级 40 检验 FDR+置换+效应量 **准入 0/40**；时变主终点 **FAIL**；候选同格同向复现 **0/3**。与原 `.tmp` 预注册运行结论一致。

---

## 3 P2 登记观察点

| 观察点 | 数值 | 复测门 |
|---|---|---|
| `bai/数字4` | 频率 **11.015%**，偏离 **+1.015pp**，CI 半宽 0.696pp；是 ±1.0pp 档 7 个未过门格中最差者 | 滚动 500 期偏离持续 > +1.0pp 且 CI 下界 > 10% ⇒ 立专项 |
| `wan/奇偶` C(k) | max\|C−0.5\|=0.1415（k=7），p=0.0529–0.0723（随置换次数浮动） | 连续 ≥3 轮 p<0.05 且 BH(10) 过门 ⇒ 立专项 |

⛔ **未写入 `config/mechanism_events.json`**，理由：①`config/` 是 O-8 哨兵 watch root，pytest 期间写入会被判 HARD；②该文件口径要求 `suspected`，且历史遗留约束是「confirmed 会把窗口截断到 2020-03-12、作废 22 年基座」——在没有正式立项前不宜动它。观察点改由本报告 + memory 承载。

---

## 4 验证结论

| 项 | 结果 |
|---|---|
| 新增单测 | `test_equivalence_feasibility.py` **22 passed** + `test_adaptive_tv_purity.py` **21 passed**，O-8 硬失败 **0** |
| 回归批次 | 43 新单测 + SSL 四件套 + O-37 + 总闸 → **243 passed in 14.16s** |
| 编译 | `src/` **321 个 .py，0 失败**（提升前 319，+2 符合预期） |
| ruff | 改动/新增文件 `All checks passed`（含顺手清掉 `evaluate.py:31` 一处 F401 未用导入） |
| 纪律门 | `check_evolution_discipline.py --quiet` RC=0 |
| 预部署冒烟 | 六项全过，输出「✅ 全部通过：今晚 23:01 可安全加载新代码」 |
| 审计脚本实跑 | 三值口径生效，结论行与 JSON 一致 |
| CLI 实跑 | `--mode all` 与 `.tmp` 预注册运行结论一致；`--n-boot 500` 精确复现 `p95=6.7702pp / p=0.9281` |
| **O-78 漂移** | **`REAL_EXIT=0`，`生产路径 .py` = 0**，判定「✅ 无漂移」（提升瞬间曾为 2，commit 后归零） |

**当前已跟踪 .py 改动（3 项均已有归属）**：

| 文件 | 归属 |
|---|---|
| `scripts/_iid_equivalence_audit.py` | **已提交**（`c60c5f9`） |
| `src/core/models/enhanced_predictor.py` | **已提交**（`62538c8`，SSL 桥接） |
| `tests/unit/test_o37_logger_namespace.py` | **非本次**，2026-11-06 已存在的未提交加固（文件头自述「2026-11-06 加固」），按裁决未纳入本轮提交 |

---

## 5 裁决结果（2 条均已关闭）

| # | 事项 | 客户裁决 | 执行结果 |
|---|---|---|---|
| 1 | **O-78 漂移 `exit 2`** | 「commit 执行后自动归零；不执行则保持红标（不阻塞 22:45 门，已二次核实）／**做**」 | ✅ 已执行；`REAL_EXIT=0`，生产路径 `.py` = 0 |
| 2 | **短期检验层是否提升到 `src/`** | 「现留 `scripts/`（零漂移、CLI 可用）；提升会让漂移 1→3，**只有先 commit 才安全**／**做**」 | ✅ 按「先 commit 再提升」顺序执行；已迁入 `src/core/adaptive/`，`scripts/_tv_*.py` 删除 |

### 5.1 本轮三处口径偏差 / 缺陷（如实登记，均不影响判决）

| # | 偏差/缺陷 | 事实 | 处置与影响评估 |
|---|---|---|---|
| 1 | **CLI `--n-boot` 默认 300，预注册为 500** | 默认运行给 `p=0.9136`、`p95=6.7165`；报告记录值来自 `N_BOOT=500` | 已把默认改为 **500**，使「默认参数 = 预注册协议」；改正后精确复现 `p=0.9281` / `p95=6.7702pp`。属**可复现性陷阱**，非结论变更 |
| 2 | **探索/验证切分点 1 期偏差** | 代码 `int(round(n*0.70))` ⇒ 5440/2331；预注册表列 5439/2332（我当时按 floor 算） | 实测两种切分**判决相同**：cut=5440 ⇒ `M_val=3.0672pp, p95=6.7702, p=0.9281`；cut=5439 ⇒ `M_val=3.0818pp, p95=6.6678, p=0.9281`，**均 FAIL** |
| 3 | **阶段间共享 RNG 流（真缺陷，已修）** | `main()` 只建一个 `rng` 传给 S1/S2，**S1 先跑会消耗随机数**，使 S2 的参数自助零分布整体移位。同样 `--seed 20261107 --n-boot 500`：`--mode s2` ⇒ `p95=6.7702/p=0.9281`，`--mode all` ⇒ `p95=6.7763/p=0.9182` | **协议本身不确定**（预注册只锁 SEED 与 N_BOOT，没锁"此前跑过哪些分析"）。已改为每阶段独立同种子生成器（`62538c8` 之后 `b2b6f59`）。修复后三种 mode **逐位一致**，主终点回到权威值 `6.7702pp/0.9281`，`M_val` 仅为零分布 p95 的 **45%** ⇒ FAIL 结论稳固 |

> **第 3 条的方法学意义**：随机种子只保证「同一串调用」可复现。当多个分析共享一个流时，
> 种子的可复现性会被"执行顺序/执行范围"破坏 —— 这正是「预注册」最容易漏掉的一环：
> 人们记得锁种子，忘了锁**流的分派方式**。

---

## 6 复现方式

```bash
# P0：三值口径单测
F:/PL5/venv/Scripts/python.exe -m pytest tests/unit/test_equivalence_feasibility.py -q

# P0：独立审计（三值结论）
F:/PL5/venv/Scripts/python.exe scripts/_iid_equivalence_audit.py

# P1：短期结构审计（S1+S2，默认参数 = 预注册协议）
F:/PL5/venv/Scripts/python.exe scripts/short_term_tv_audit.py --mode all
F:/PL5/venv/Scripts/python.exe scripts/short_term_tv_audit.py --mode s2   # 已默认 n_boot=500

# 纯度 / 口径一致性锁
F:/PL5/venv/Scripts/python.exe -m pytest tests/unit/test_adaptive_tv_purity.py -q

# O-78 漂移（必须直接取退出码，经管道会被 tail 的退出码掩盖）
F:/PL5/venv/Scripts/python.exe scripts/_recheck_worktree_drift.py --launch "2026-11-07 23:01"
```

---

## 7 提交记录（本地，未 push —— 仓库无远端）

| commit | 内容 | 规模 |
|---|---|---|
| `62538c8` | `feat(ssl)`：自监督预训练离线评估包 + 产物桥接层（默认关闭、`NOT_ADMITTED`、零主链写入），含 `feasibility.py` | 19 文件 / +5854 |
| `c60c5f9` | `feat(audit)`：三值口径接线 + 短期时变审计层提升至 `src/core/adaptive/` | 5 文件 / +971 −3 |
| `fa890fb` | `test(audit)`：提升后模块的纯度与口径一致性结构锁（21 项） | 1 文件 / +178 |
| `b2b6f59` | `fix(audit)`：阶段间共享 RNG 流导致同种子不同 `--mode` 结果不一致（附清理提升遗留 `sys.path`） | 1 文件 / +15 −4 |

基线 `31779f6` → 当前 **`b2b6f59`**。⛔ 未 `git add -A`（避免扫入 29 个 `models/*.json` 运行态）；⛔ 未 `--no-verify`；⛔ 未 push。

