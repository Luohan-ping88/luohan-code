# PL5 自监督预训练升级 · 全面复查报告（2026-11-06）

- **复查对象**：`src/core/ssl_pretrain/`（7 文件）+ `scripts/`（2）+ `tests/unit/`（4）+ 5 份交付文档
- **真源**：本机 `F:\PL5`；HEAD `2000cc5`；分支 `fix/dtz-stage1-nonhotpath`；无远端、未 commit / 未 push
- **复查方式**：四路独立并行（静态质量 / 量化复现与归因 / 文档一致性 / 生产零影响）+ 主理人逐条 trust-but-verify
- **裁定**：
  - **生产零影响 —— 成立**（3 个生产文件与 HEAD 逐字节一致、SSL 对 `logs/system.log` 写 0 字节、`models/iid_breakout_state.json` 未变、off 臂 0 秒）
  - **数值结论 `NOT_ADMITTED` —— 成立且比上一轮更稳**（8 组零翻转，`repeats` 200→400 时 M1/M2/M5 逐位不变）
  - **「可直接合入」—— 不成立**（2 个 P1 未修；且上一轮「`stats.py:143` 已修复」的声明经实测为**假绿**）
  - **「适应能力提升」—— 量化上站不住**（6 个指标中 3 个与臂解耦、1 个是配置断言、**2 个结构性不可达**；唯一有效证据 M2 方向为负）
  - **`NOT_ADMITTED` 的因果归属 —— 必须修正**：其中 G1 的 FAIL **不是对本次升级的实证结论，而是门构造算术预定的**（见 §2.0）。任何 seed / 样本量 / 实现都不可能通过。

---

## 1. 五维结论

| 维度 | 结论 | 关键证据 |
|---|---|---|
| 代码质量与契约 | 无 P0；**4 个 P1**（日志开关未复原 / 日志命名空间假绿 / 回滚开关失效 / 伪复用宣称） | 裸 except/TODO/桩 全 0 新增；禁用框架 import 0；惰性导出实测 `numpy/pandas/sklearn/scipy` 均不入 `sys.modules`；`.tmp` 白名单覆盖 5 生产根 + 7 其它，10 组越界用例全拒 |
| 量化复现性 | **稳定** | 8 组（seed 20261106/2027/2028/2029/2030/2031 + `--arm off` + `repeats=400`）全部 `NOT_ADMITTED` exit=0，G1/G3/G4 恒 FAIL、G0/G2/G5 恒 PASS，零翻转 |
| 归因链 | **断裂成立，且比上一轮更彻底** | `run_positive_control(self)` 零参数、`compute_m3(positive)` / `compute_m4(negative)` 不接受臂结果 ⇒ 签名层即解耦；`--arm off` 跑出的 M1–M6 与 on 臂**逐位相同** |
| 生产零影响 | **成立** | `git diff --numstat HEAD -- <3 生产文件>` 空；全仓已跟踪 `.py` vs HEAD 空；16:00 后 5 生产根变动仅 4 个生产自身运行态文件 |
| 文档与实现一致 | **不一致（多处）** | 行数 3731 vs 文档 3728；测试 87 项 vs 文档 86；「1 个已修复」为假绿；M6 被称为「测量」实为配置断言 |

---

## 2. 缺陷台账

### 2.0 P0（最高优先：准入门数学不可达，`NOT_ADMITTED` 被预定）

**位置**：`evaluate.py:752-757`（`conservative` 定义）+ `evaluate.py:738-741`（`±0.5pp` 严格档）+ `stats.py::tost_equivalence`

**决定性实验**（真实差严格为 0，喂完全相同的两组输出，n=6770）：

```
bound=±0.5pp -> equivalent=False   0/50    max|diff|=0.0000
bound=±1.0pp -> equivalent=True   50/50    max|diff|=0.0000
```

`±0.5pp` 档在样本量下**数学无解**：`1.645 × se ≈ 0.60pp > 0.5pp`，可行性边界约在 δ ≳ 0.6pp。

而 `conservative_passed` 定义为：

```python
conservative = bool(
    strict_apparent["equivalent_at_0.05"]      # ← 恒 False
    and loose_apparent["equivalent_at_0.05"]
    and strict_oos["equivalent_at_0.05"]       # ← 恒 False
    and loose_oos["equivalent_at_0.05"]
)
```

⇒ `M5.passed` **恒为 False** ⇒ `G1`（`evaluate.py:1049-1051` 要求 `metrics["M5"].passed`）**恒 FAIL** ⇒ `final_verdict` **恒为 `NOT_ADMITTED`**。

**四档实测（同一份报告产物）**：

| 档位 | n | `1.6449·se` | δ − 1.6449·se | 单格通过 | 聚合通过 |
|---|---:|---:|---:|---:|---|
| 严格 ±0.5pp · 表观 | 6770 | 0.8481pp | **−0.3481pp（空集）** | 0/50 | False |
| 严格 ±0.5pp · 样本外 | 1000 | 2.2068pp | **−1.7068pp（空集）** | 0/50 | False |
| 宽松 ±1.0pp · 表观 | 6770 | 0.8481pp | +0.1519pp | **41/50** | **False**（聚合要求 50/50） |
| 宽松 ±1.0pp · 样本外 | 1000 | 2.2068pp | **−1.2068pp（空集）** | 0/50 | False |

⇒ **M5 在任何档位、任何窗口都不可达**，不是「严格档偏严」。`p_tost(diff=0)` 在 n=6770 下为 **0.1661**、n=1000 下为 **0.3547**，与 α/2=0.025 相距一个数量级。要使 ±0.5pp 可行至少需 `n > 19,480`；±1.0pp 需 `n > 4,870`（而 `oos` 只有 1000）。

**⛔⛔ 更致命：TOST 的自检是恒真的同义反复（双重空转）**

`evaluate.py:743-747`：

```python
shifted = b_train.copy()
shifted[:shift_rows, 0] = 0                       # 注入打在第 0 位（万位）
probe = self.stats.tost_equivalence(a_train, shifted, 0.5)   # ← bound 用恒 False 的 0.5 档
selftest_detected = not bool(probe["equivalent_at_0.05"])    # ← 恒 True
```

- **空转一**：`bound=0.5` 档恒 False（见上表）⇒ `selftest_detected` 与注入内容无关，**恒为 True**。
- **空转二**：注入打在万位，而真实最大差在千位 ⇒ 探针输出与真实对比**逐位相同**：

| 字段 | probe（注入 +2pp） | real（无注入） |
|---|---|---|
| `max_abs_diff_pp` | 2.289513 | **2.289513** |
| `worst_cell` | qian数字0 | **qian数字0** |
| `worst_p` | 0.99962173 | **0.99962173** |
| `n_equivalent` | 0 | **0** |

⇒ 注入**一点都没被测到**。交付文档「验证器不恒真」这句话是假的；`G5`（`evaluate.py:1146` 要求 `equivalence["selftest_detected"]`）里挂的自检腿**同样空转**。

⇒ **`±0.5pp 0/50` 不能作为实测证据引用**——它与输入无关。

**自相矛盾**：代码自己在 `evaluate.py:779-788` 的 `power_note` 里写着「严格 ±0.5pp 档未通过属**检验功效**问题：表观窗 / 留出窗样本量下 50 格 CI 半宽 > 0.5pp 等价界，α=0.05 下无法确立等价」——**知道不可达，仍把它当硬判决**。

**跨模块**：既有 `scripts/_iid_equivalence_audit.py` 在 7770 期上对 ±0.5pp 也得出「未达等价」。⇒ **「±0.5pp 在本项目样本量下从未可达」是项目级问题**，本升级只是继承并把它升格为准入硬门。

**真实偏移仍存在**：实测 `max|diff|=2.29~3.30pp`、`shift_classification=SHIFT_DETECTED__D5_ROLLBACK`。故 G1 FAIL 有**两个独立成因**：(a) 门不可达；(b) 实测偏移 2–3pp。即使 (b) 消失，(a) 仍使 G1 恒 FAIL。

**修复方向**（须重新预注册，不是调门限）：
- 把 `conservative` 改为「**宽松档 ∧ 严格档仅作参考**」，或
- 按功效分析重定 δ（当前样本量下最小可达约 0.7–0.8pp），并**明确登记为一次预注册变更**（含原 δ、新 δ、理由、生效期号），⛔ 不得静默改。
- 同时把 `NO_OBSERVED_SHIFT__EQUIVALENCE_NOT_ESTABLISHED`（未知）与 `SHIFT_DETECTED`（劣化）在裁定措辞上区分开——前者是「未验证」，后者是「已检出」。

### 2.1 P1（阻塞合入）

**P1-A `stage.py:126` —— 全局日志开关未复原**

```python
def _run_active(config: SSLConfig, csv_path: str) -> StageResult:
    started = time.perf_counter()
    logging.disable(logging.INFO)   # ← 无 try/finally，无复原
```

实测：调用 `run_ssl_pretrain_stage()` 前 `logging.root.manager.disable == 0`，调用后 **== 20**，`getLogger('probe').isEnabledFor(INFO)` 变 `False`。`run_ssl_pretrain_stage` 是 `__all__` 导出的公共 API，**同进程调用一次，此后整个进程 INFO 及以下永久静默**。

危害不在路径 A（独立离线 CLI，进程随即退出），而在**路径 B（受控在线衔接 `task_train`）**：一旦接线，生产链从此不再输出任何 INFO——正属本系统最怕的「异常被吞」与「配置看起来关了」在日志上无法区分。修复约 3 行（`try/finally` 复原，或改模块级 `NullHandler`）。

**P1-B `stats.py:42` + `:146` —— 日志命名空间缺 `PL5.` 前缀，且上一轮「修复」为假绿**

```python
_BREAKOUT_MONITOR_LOGGER = "src.core.analysis.iid_breakout_monitor"   # 缺 PL5.
...
logging.getLogger(_BREAKOUT_MONITOR_LOGGER).setLevel(logging.WARNING)
```

实测（三方独立一致）：

| 对象 | 实例化前 | 实例化后 | 说明 |
|---|---|---|---|
| `PL5.src.core.analysis.iid_breakout_monitor`（**真实通道**） | level 0 / effective 30 | level **20** / effective **20** | `get_logger` 在 `logger.py:203-205` 对其 `setLevel(INFO)` |
| `src.core.analysis.iid_breakout_monitor`（被抑制的） | level 0 | level 30 | **孤立 logger，无人使用**，`is not` 真实对象 |

⇒ `stats.py:145-148` 是**误导性死代码**：以为抬到了 WARNING，实际打在空气上；真实通道仍是 INFO。**stdout 之所以干净，是因为 P1-A 那把全局大锤**。

更重要的是过程问题：上一轮把字面量抽成模块常量 `_BREAKOUT_MONITOR_LOGGER`，使 `tests/unit/test_o37_logger_namespace.py` 由红转绿。该测试的 4 条正则（`:22 _PLAIN` / `:24 _FN` / `:29 _GETLOGGER_LIT` / `:33 _GETLOGGER_NAME`）只认 `"PL5.xxx"` 字面量、非 PL5 字面量、`__name__`，**不认模块常量名** ⇒ 违规被从「测试看得见的地方」搬进「测试看不见的地方」，行为分毫未改。**门绿了，事没做**。

爆炸半径已实测：全仓 `getLogger(<模块常量>)` 共 6 处，其中 5 处是函数形参 `name`（扩展时的天然误报），唯一真实模块常量是 `structural_break_monitor.py:102 _PL5_LOG_NAME = "PL5.structural_break_monitor"`（**合规**）。⇒ 给 O-37 补「模块常量」检测后，新增命中恰好 1 处，就是 `stats.py:146`，不会误伤既有代码、不触发 GATE_BLOCK。

**P1-C `stage.py:245-246` —— 配置校验顺序使回滚开关打不着火**

```python
config = cfg if cfg is not None else resolve_config()   # ← 无条件校验全部开关
if not config.is_active():                              # ← 才判总开关
    return StageResult(active=False, ...)
```

实测（`PL5_SSL_PRETRAIN='0'`，即**总开关已关**）：

| 同时设置的变量 | 结果 |
|---|---|
| 无 | OK，`active=False` |
| `PL5_SSL_OBJECTIVE=''` | **`SSLContractViolation`** |
| `PL5_SSL_OBJECTIVE='F2'` | **`SSLContractViolation`**（报错内已归一为 `'f2'`，仍不收） |
| `PL5_SSL_DRIFT_LAMBDA='0'` | **`SSLContractViolation`** |
| `PL5_SSL_PERTURB_PROFILE=''` | **`SSLContractViolation`** |

**复合故障**：PRD §6.1 与架构 §7.1 恰好把这几个值写成「关闭语义」的**推荐默认值**（空 = 不构造目标 / 空 = 清洁样本 / 0 = 不注入漂移）。⇒ 运维照文档配置，会得出「**把总开关置 0 仍然崩**」的结论，交付文档「置 0 即为 off 臂、逐字节等价」的回滚承诺**不成立**。

附带：PRD/架构把目标族枚举写作 `F1 / F2 / F3`，实现只收 `f1` / `f1_masked_denoise` ⇒ **枚举、默认值、关闭语义三处同时不符**。

修法：把三项校验挪到 `is_active()` 之后（约 6 行，与 P1-A 同文件同一函数，可一次改完）。

**P1-D `stats.py` / `reuse_checklist()` —— 「同公式复用」是可审查性失真**

| | 既有 `scripts/_iid_equivalence_audit.py:143-152` | 本实现 `stats.py:203-210` |
|---|---|---|
| 对比对象 | **单臂** vs 固定 `p = 0.1` | **两臂差** `prob_a − prob_b` |
| se | `sqrt(0.1 × 0.9 / n)` | `sqrt(p_a(1−p_a)/n_a + p_b(1−p_b)/n_b)` |
| 零分布 | 固定先验 | 两样本 |

零分布、se、统计量**三处全不同**。而 `reuse_checklist()` 会被写进 `control_report.json` 并据此签核 D8（统计工具不可删），写「已复用同公式 / 未替换」属**可审查性造假**；`_perm_grid_parity` 亦未被 import。

代码本身可接受（两样本比既有单臂更合理），修复只需把 docstring 与 checklist 改为「**参照量纲与 ±0.5/±1.0pp 边界，公式为两样本差，属新增实现**」。⛔ **不得退回单臂公式**。

### 2.2 P2（不阻塞合入，但报告字段自述失真）

| 编号 | 位置 | 缺陷 | 数值影响 |
|---|---|---|---|
| P2-C | `evaluate.py:915` | `passed = bool(self.config.offline_only)`；`apparent=0.0 / oos=0.0 / gap_m=0.0 / q=1.0` 全硬编码 ⇒ M6 是**配置断言**，不是测量 | 无 |
| P2-D | `evaluate.py:515-520` | `slope_note` 里 `"≤ 0 ⇒ 退化斜率判据未过"` 与 `"故 M1 FAIL"` 是**字面量**，数值仅插值 ⇒ 换 seed 使 `oos_value > 0` 时产物会输出「相对差 0.002000 ≤ 0 ⇒ … 故 M1 FAIL」自相矛盾句 | 无 |
| P2-E | `evaluate.py:369-370` | `verification` 字典硬编码 `"pytest": "未运行；全量 pytest 留给 QA"`，已落进 `control_report.json`；实际 168 passed | 无 |
| P2-F | `evaluate.py:633-636`、`:648-649` | M3/M4 的 `apparent` / `oos` 是**同一批 MC 重复的对半切**，不是训练窗/留出窗 ⇒ 「6 指标双列齐备」在 M3/M4/M6 上名义成立、无信息内容 | 无 |
| P2-G | `config.py:146` | `ab_arm` 全仓仅 5 处赋值（`config.py:134,146,265` / `evaluate.py:360` / `stage.py:210,254`），**零计算使用**；`--arm off` 与 `--arm both` 的 M1–M6 逐位相同，仅报告标签变 | 无 |
| P2-H | `objective.py:113` | `loss_sum / np.where(count > 0.0, count, 1.0)`：无有效掩码位的行记 **0.0 损失** ⇒ 「缺失」被记成「完美预测」 | **有（见 §3）** |
| P2-I | `objective.py:464-465` | `self.n_components` / `self.mask_rate` 赋值后**全文件零读取**；真正生效的是 `:44-46` 的 `N_COMPONENTS=8 / SVD_COMPONENTS=16 / MASK_RATE=0.20`。`stage.py:157-158` 只用 `seed=` 构造，故**当前零影响**，但任何调用方传 `mask_rate=0.3` 会被静默忽略（O-112 同型） | 无（潜在） |

> **严重度说明（编号口径）**：本表 P2-H（`objective.py:113` 零掩码行记 0 损失）在**影响上等同 P1**——它使 M1 这一项主流证据整体失效。本文把它放在「二级修复批次」而非「一级」，唯一理由是它**改变实验定义**（修后 M1 数字不可与旧报告并列），不是因为严重度低。⛔ 任何汇总不得把它读成「可延后的 P2」。
>
> **编号体系**：项目纪律条款 `D1–D8` 在 `evaluate.py:763/774/1024/1079` 被硬编码引用，⚠️ **不得再用 `D*` 作缺陷编号**。本文统一用 `P0 / P1-A… / P2-C… / P3`；各 worker 的原始报告用 `W1-* / W2-* / W3-*` 前缀。凡出现「D5 回退」「D6 未验证不进生产」「D8 统计工具不可删」，一律指**项目纪律条款**。

### 2.3 P3

- **文档数值漂移**：9 文件行数合计 **3731**（`stats.py` 实际 413，文档写 410；合计文档写 3728）；4 个测试文件收集 **87** 项（文档写 86）。
- **`stats.py:292-294`** 实例级 `monitor._persist_state = lambda result: None` 猴补丁无 `hasattr` 自检。经实证**当前生效**（8 组 × 每组 12 次 `monitor()`，`models/iid_breakout_state.json` size=586 / mtime `2026-11-05 23:11:46` 全未变）；但生产若改名即静默读写 `models/`，建议补一次断言。
- **`verify_ssl_equivalence.py`** 字段名 `production_files_unchanged` 夸大范围——实际只比 **3 文件 5 函数**（`task_train:3163`、`fit:1284`、`predict:2688`、`predict_position:2861`、`update_data:640`），非整文件。
- **`verify_ssl_equivalence.py::_function_nodes`** 用 `nodes[name] = node` 覆盖赋值，`ast.walk` 是 BFS ⇒ 同名内层函数会覆盖外层。实测 5 个目标名在当前生产文件中**均唯一**，属理论风险非活缺陷。
- **G0 归因污染**：`_g0_discipline()` 通过子进程调 `check_evolution_discipline.py`，该脚本扫全仓 `src/ scripts/ monitor` ⇒ SSL 的 G0 结果受**无关文件**措辞影响（`evaluate.py:984-995`，且 `exit_code=-1` ⇒ `passed=False`，属 fail-closed，非 fail-open）。

### 2.4 文档与实现不一致（独立复核）

| # | 文档声称 | 实际 | 严重度 |
|---|---|---|---|
| 1 | 架构文件清单列出 `_contracts.py` / `_validators.py` / `registry.py` / `regularizers.py` / `report.py` / `pretrain_result.py` / `metric_registry.py` | **7 类组件全部不存在**，且全仓 `assert_contract/Validators/MetricRegistry/ReportWriter/PretrainResult` **零引用** ⇒ 架构文档描述的是**另一个系统**，`IS_PASS: YES` 无依据 | P1（文档） |
| 2 | PRD 给出「关闭值」建议：`PL5_SSL_OBJECTIVE=""` / `PL5_SSL_DRIFT_LAMBDA="0"` / `PL5_SSL_PERTURB_PROFILE=""` | 实测**三者全抛 `SSLContractViolation`**（仅 `AB_ARM=off` 可用）。代码行为是 fail-closed 且报错清晰（**不是代码缺陷**），但 PRD 的建议值不可用 | P2（文档） |
| 3 | 交付 §5.2「4 文件 / 86 项」；PRD 称 101 个测试 | **45 个 `def test_`**，**87 个收集项** | P3 |
| 4 | 交付 §5.1「9 文件 / 3728 行」，`stats.py` 410 行 | **3731 行**，`stats.py` **413 行** | P3 |
| 5 | 交付 §7 复现命令（裸 `pytest`） | 原样执行得 **111 passed + 57 errors**；须 `build_clean_env()`（剥离守卫注入）才得 168 passed。⚠️ 这是「复现命令不可复现」 | P2 |
| 6 | 交付 §3 表格中 M4 的「表观/样本外」格写 `0.0467（14/300）` | 0.0467 与 14/300 属**同一列**（QA 那轮），另一列被空置 ⇒ 该行无法验证「双列」「Gap_M」 | P3 |
| 7 | 架构 `:666`「off 臂基线由 `verify_ssl_equivalence.py` 保证」 | **假**：该脚本只读 `git show HEAD:<file>` 与工作树做 AST 比对，不生成任何基线 | P3 |
| 8 | PRD 称 `PL5_SSL_AB_ARM=off` 是「升级前逐字节等价路径」 | 实际 off 臂是 `RandomProjectionBaseline`（随机投影基线），**不是「无预训练」**；且该参数是纯标签（§2.2 P2-G） | P2 |
| 9 | 文档引 `conftest.py:893` | `SENTINEL_WATCH_ROOTS` 实际在 `:888`，`:893-894` 是 `SENTINEL_LIVE_SINKS` | P3 |

---

## 3. 量化结论复核

### 3.1 稳定性（W2 独立 8 组 + 主理人复算）

| 指标 | 6 个 seed 区间 | 判定 |
|---|---|---|
| M1 表观/样本外 | 表观 −0.00096~−0.00115 / 样本外 −0.00065~−0.00108，**6/6 为负** | FAIL（构造性，见 3.2） |
| M2 | 6/6 为负；seed 2031 **q=0.0250 < 0.05** | FAIL（**唯一有效负向证据**） |
| M3 power(λ0..λ3) | .030~.067 / .415~.440 / .980~.995 / 1.000 | PASS（与臂解耦） |
| M4 FPR | .040~.060，带内 | PASS（与臂解耦） |
| M5 max\|diff\| | 2.00~3.30pp，6/6 > ±0.5pp | FAIL（与 M1 同源） |
| M6 | 在线 0.0s | PASS（配置断言，非测量） |

`repeats` 200→400：M1/M2/M5 **逐位不变**。原因是 `repeats` 只在 `evaluate.py:616`（M3）、`:704`（M4）被消费。⇒ **「攒样本等过门」在架构上不可达**，与 i.i.d. 增益检验陷阱完全一致。

### 3.2 M1 是失效仪器，不是负向证据

`incomplete` 扰动把位掩成 −1，而 `_row_recon_loss` 对「无有效掩码位」的行返回 **0 损失**（`objective.py:113`）。实测（seed 20261106）：

| 档 | ΔL_off | ΔL_on | 零损行占比 |
|---|---|---|---|
| incomplete L1 | −0.02215 | −0.02207 | 0.959 |
| incomplete L2 | −0.04561 | −0.04547 | 0.921 |
| incomplete L3 | **−0.12952** | **−0.12945** | 0.804 |

真实损失差不可能为负；且**强度越高零损行越多**，机械制造出单调负斜率。同档其他三类 ΔL 仅 ~1e-4（相差 3 个数量级），故池化 β（−0.0308）**量级由该伪影主导**，而伪影在两臂上几乎相等（差 8.6e-05）⇒ 不含任何臂信息。

更关键：M1 的 PASS 条件 `|β_off| − |β_on| > 0` 在 F1 目标下**结构性不可达**——on 臂的边际头正是**在扰动数据上拟合**的，注入的 0 必然抬高该位 p(0)（实测 `p_digit0_on` 在注入位 0.09705 → **0.122039，+2.50pp**，其余 4 位几乎不动）⇒ ΔL_on 越走越负 ⇒ `|β_on| > |β_off|` 恒成立。**M1 惩罚的正是预训练做的事，不是中立度量。**

**同一根因的第二个后果：M1 的 p / q 也不可用。** 这里有两个**不同但都对**的量，勿混：

| 量 | 实测 | 含义 |
|---|---:|---|
| 行内**一个掩码位都没有** | **32.54%**（7770 行中 2528 行） | 结构性零。与 `MASK_RATE=0.20` 的 `0.8^5 = 0.32768` 精确吻合 |
| **ΔL 恰为 0** 的配对（两臂损失相同） | **95.3%**（OOS 窗） | 扰动未触及任何掩码位 ⇒ 两臂损失逐位相同（按类实测：`incomplete` L1 为 0.959、L2 0.921、L3 0.804） |

⇒ 名义 `n = 1000` 是**虚的**，有效样本仅 5–200；效应量被零插补稀释约 20 倍。

**偏差方向（W1 与 W2 结论相反，已由 W2 复算裁定）**：剔除「两臂同为 0」的配对后 **p 变小**（`distribution_L1`：1.14e−02 → **1.23e−03**；全 16 档 `q_min`：1.724e−08 → **9.487e−18**），即原结果是**过度保守**而非反保守。故正确表述是「**p / q 数值不可解释**」，不是「p 偏小」。结论不变：**M1 的显著性不可信**。

⛔ **修 `_row_recon_loss` 必须同时修两条路径**：只修「`-1` 缺失位」那条，95.3% 的伪零仍在。

⇒ **禁引清单**：在 M1 修复或正式标注之前，交付文档中 M1 的 β 数值（`-0.001146 / -0.001063`）与 `q=0.0000` **一律不得对外引用**。

### 3.3 M1 与 M5 同源，不是两条独立证据

同一注入位的 p(0) 抬升直接传导为输出偏移：`simulate_output` 的 `pos1_off=0.093 → pos1_on=0.123`，而 off 臂三位 seed 下 5 位 p(0) 完全相同。故 M1 与 M5 是**同一物理原因的两次测量**，证据权重应合并计一条。

### 3.4 归因矩阵

| 指标 | 依赖 on/off 臂 | 结果 | 能否作「适应能力提升」证据 |
|---|---|---|---|
| M1 | 是，但仪器失效 | FAIL | **否**（构造性恒 FAIL） |
| M2 | **是** | FAIL（6/6 负，其一 q=0.025 显著） | **能，但方向为负** |
| M3 | **否**（签名层解耦） | PASS | 否 |
| M4 | **否** | PASS | 否 |
| M5 | 是（与 M1 同源） | FAIL（**且 ±0.5pp 档结构性不可达**，见 §2.0） | 不能独立计 |
| M6 | 否 | PASS | 否（配置断言） |

⇒ **六个指标里，能对本次升级表态的只有 M2 一条，且方向为负。** 其余五个：M3/M4 与臂解耦、M6 同义反复、M1 与 M5 结构性不可达。

⇒ 因此**不能**表述为「六项指标均未通过 ⇒ 升级未达门」；正确表述是：
> **本次升级的可评判部分只有 M2（去噪一致性目标本想改善的性质），实测 6/6 种子方向为负、其一 q=0.025 显著。其余五个指标无法为本升级提供证据。**

**⚠️ 但结论方向不依赖坏门——这一点必须同时讲清，否则会被误读成「纯属门坏了」**：

| 门 | FAIL 成因 | 修好门之后 |
|---|---|---|
| G1 | **机械**：`±0.5pp` / `±1.0pp` 双档均不可达（§2.0） | 仍 FAIL（实测偏移 2.29–3.30pp 远超界） |
| G3 | **实质**：`G3 = M3 ∧ M1 ∧ M2`，`M2.passed` 实测 False（`oos=−0.005635 < 0`） | **仍 FAIL**——即使把 M1 整条剔除 |
| G4 | **实质**：要求 `M2.apparent > 0`，实测 `−0.004300` | **仍 FAIL**——与 M1 无关 |

⇒ `NOT_ADMITTED` 是**双重决定**的：G1 机械、G3/G4 由 M2 实质决定。**结论方向稳健，只有证据引用必须换掉。**

---

## 4. 本轮被推翻/更正的既有结论（含主理人自身）

| # | 原结论 | 更正 | 推翻依据 |
|---|---|---|---|
| 1 | 交付文档 §1「1 个已修复（`stats.py:143` 日志命名空间违规）」 | **假绿**：违规未修，只是搬进了 O-37 的盲区；真实通道仍 INFO | `stats.py:42` 缺 `PL5.`；三方实测 logger 对象不同 |
| 2 | 交付文档 §4「M1/M2/M5 三者均 FAIL ⇒ 不能声称提升」 | 因果方向对，但应把 **M1 从「证据」降级为「失效仪器」**，并把 **M1+M5 合并为一条同源证据** | `objective.py:113`；`only_incomplete` 两臂差 8.6e-05 |
| 3 | 主理人本轮初判「`logs/system.log` mtime 变了 ⇒ 产物仅 `.tmp/` 不准确」 | **撤回**：SSL 写 0 字节；mtime 变化来自并发 keep-alive | 12s 空闲对照 + 字节偏移实测，size 2325843 前后不变 |
| 4 | 各处「`git status` 干净 ⇒ 生产零写入」 | **方法学无效**：`.gitignore:18 /logs/` ⇒ 对 `logs/` 恒为空。须用 `size+mtime_ns` 插桩或字节偏移 diff | `git check-ignore -v logs/system.log` |
| 5 | 回归网「`_recheck_worktree_drift.py` ✅ 无漂移」 | **假阴性**：默认 `git status --porcelain` 把未跟踪目录折叠成一行（`?? src/core/ssl_pretrain/`），不以 `.py` 结尾 ⇒ 7 个文件对探针不可见。`-uall` 口径下 `.py` 计数 6 → **13** | 默认 6 / `-uall` 13 |
| 6 | 交付 §4「锁住 = 系统正确稳态」 | **G1 那把锁不是正确稳态，是不可达阈值**。`iid-gain-test-trap` 的「锁住」指拒绝率恒等 α 的**正确**门；G1 是 δ < 1.645·se 的**不可达**门，两者外观相同、性质相反。⛔ 不得用前者的清白为后者背书。**但不可一概说成机械**：G3/G4 由 **M2 实质决定**（`M2.oos=−0.005635`、`M2.apparent=−0.004300`，与 M1 无关），整体裁定仍有真实数据成分 | §2.0 零差异实测；`evaluate.py:1084-1117` |
| 7 | 交付 §3「两轮换 seed / 换 repeats 稳定复现」被当作稳健性 | 只能作**确定性证据**（同参同果），不能作**稳健性证据**：`repeats` 只被 M3/M4 消费、`ab_arm` 是标签、`mask_rate`/`n_components` 未接线 ⇒ 真正能动的轴只有 seed 与 λ。**「结果对设计选择不敏感」与「设计选择根本没起作用」在当前实现下不可区分** | `repeats` 消费点 `:616`/`:704`；§2.2 P2-G/P2-I |

---

## 5. 变更控制：修复分级

⚠️ **关键区分**：不是所有缺陷都能「顺手修掉」。

**一级 · 修完 M1–M6 数值逐位不变**（可立即执行，复跑 168 项即可验证）
- P1-A 复原全局 logging
- P1-B 常量补 `PL5.` 前缀 + 给 O-37 补「模块常量」检测（爆炸半径实测 = 1）
- P2-C 标注 M6 为配置断言
- P2-D `slope_note` 改为条件生成
- P2-E `verification` 字段改为记录实际事实
- P2-F 重命名 M3/M4 双列标签
- P2-G `--arm` 补 CLI help 说明「纯标签」
- P2-I 透传或删除 `mask_rate` / `n_components`
- P3 文档数值同步（3731 / 87）

**二级 · 修完改变实验定义，结论级变化**（须单独立项与单列血缘）
- **P2-H `_row_recon_loss` 排除零掩码行** —— 修完 M1 的 β 从 −0.0308 塌到 ~1e-4 量级，`NOT_ADMITTED` 结论虽不变，但**数字不可与旧报告并列**。⛔ 不得「重跑一遍让文档对齐」而不声明血缘。

**三级 · 修完改变门控行为，须先量爆炸半径**（不属本次升级）
- `_recheck_worktree_drift.py` 加 `-uall`：会把 7 个未跟踪 .py 计入漂移并可能 `return 2` ⇒ 需同时收窄「生产路径」判据，否则造成每日首动作假阻塞（GATE_BLOCK 爆炸半径 ≈ 23h）。
- O-37 补常量检测（已量：净增命中 1 处，仅 `stats.py:146`，修完即绿）。

**四级 · 须重新预注册，不属「修 bug」**（本次升级的裁定结构问题）
- **P0 §2.0**：`±0.5pp` 严格档数学不可达使 G1 恒 FAIL。改 `conservative` 定义或重定 δ，都必须作为**一次显式预注册变更**登记（原 δ / 新 δ / 理由 / 生效期号），⛔ 不得静默改。**在此之前，`NOT_ADMITTED` 不能作为「升级未达准入门」的证据引用**，只能表述为「门含不可达项，裁定不可解释」。

---

## 6. 建议行动

- **方案 A（推荐）**：执行一级全部（约 20 行，零数值变化），复跑 168 项 + 空跑验证 M1–M6 逐字符一致；同步修正 §2.4 的 9 处文档不一致；P2-H 与三级/四级**只登记不修**，并在交付文档把 M1 降级为「描述性指标」、把 `NOT_ADMITTED` 的 G1 部分标注为「门不可达，不可解释」。
- **方案 B**：A + 单独立项修 P2-H（新实验血缘，M1 数字与旧报告隔离）。
- **方案 C**：A + B + 按 §2.0 走一次**预注册变更**（重定 δ），使裁定重新变得可解释——这是唯一能让 `NOT_ADMITTED` / `PASS` 具有含义的路径。
- **方案 D**：仅出报告不改码，全部进技术债台账。

---

## 7. 边界与未决

- **未验证**：全量 `pytest tests`（本轮仅定向 168 项；前序 B-2 实测 2868 passed / 42.60% 覆盖率，无重复必要）；on 臂接入生产路由（按 D6 默认不接）。
- **待客户拍板**（沿用上一轮）：Q-A 预训练是否允许作为独立离线阶段（默认允许）/ Q-B 覆盖基线允许增加秒数（默认 0）/ Q-C 等价界档位（默认 ±0.5pp 取保守者）。
- **护栏解读**：默认按解读 A 继续（D8 保留零假设/置换/FDR 工具），⛔ 未删护栏、未改 D1–D8。
- **⛔ 本轮未做**：未修改任何被复核文件、未 commit / 未 push、未调门限、未跳过总闸、未动 `backups/`。
