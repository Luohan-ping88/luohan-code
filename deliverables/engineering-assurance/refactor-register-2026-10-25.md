# 重构立项登记表 · A5 / A6 / A9 / A10

> 立项时间：2026-10-25
> 上游：`system-audit-2026-10-25.md`（§2 清单）、`system-audit-fixes-2026-10-25.md`（修复记录）、`disposal-plan-2026-10-25.md`（处置计划）
> 本文件性质：**只读分析 + 登记表**。零代码改动、零文件删除、零 git 操作。
> 复核原则：审计首版在 A4 上出过「相对导入未解析」的勘误（140 孤儿 → 实际 41），**故本表不采信任何审计数字，全部重新实测**，并标注「实测 / 声称 / 是否一致」。

> ### 🟢 状态更新 · 2026-10-25 11:00
> **A10-A 已落地**（客户授权，第 0 批）：venv 内 39 文件 / 40 处 `E:\PL5` → `F:\PL5`（3 文本 + 36 console launcher，等长字节替换），`pip.exe`/`f2py.exe` 由 rc=1 静默失败恢复为 rc=0；`start.bat` 改为强制 `%~dp0venv\Scripts\python.exe` + 缺失即 `[FATAL]` 退出（原 5 处裸 python + 1 处裸 pip 已清零）。
> 证据与回滚见 `a10-venv-path-fix-2026-10-25.md`。**A5 / A6 / A9 / A10-B 仍为待拍板状态，未动。**
> **A10-A2 完善批次（11:35）**：再钉定 4 个入口 bat（含首轮漏掉的 `start_pl5_reliable.bat`）+ 2 个 ps1（`create_scheduled_tasks.ps1` 的 `Get-Command python` 是计划任务错路径的**根因**）；`watchdog.ps1` 补 UTF-8 BOM，修掉**既有 9 处语法错误**（PS 5.1 无 BOM 按 ANSI 读中文，该看门狗原本无法运行）；新增回归锁 `tests/unit/test_a10_interpreter_path_lock.py`（15 例）。`cpp_core/build_cpp.bat` 与 `scripts/deploy/*.bat`（共 24 处裸 python）明确留债并进豁免清单。
> 另：`PL5_ObservabilityCenter` 任务 `LastTaskResult=267011`（从未运行），故 09:00:47 的 OC 状态刷新是**人工**执行，A2 生效仍需等 10-26 07:05 首次验证。

---

## 1. 总览表

| ID | 审计声称 | 实测 | 一致? | 风险等级 | 建议 | 前置条件 | 预计影响面 |
|---|---|---|---|---|---|---|---|
| **A5** `signal_gate` 兼库 | 扇入 36（生产 27）；7 个 `pl5_*` 研究模块 + 研究桥 + 指南桥 + `oc_control` | **30 个真实 import 文件**（src 14 / scripts 7 / tests 9 / monitor 0）；**生产 21**；现存 `pl5_*` 模块**仅 1 个** | ❌ 不一致 | 🔴 高 | **只建 facade（薄转发层），不拆实现**（方案 B） | ①先固化 23 个导出符号清单②补一条"扇入守卫"测试③等价性用现有 2380 测试基线 | 21 个生产文件可 0 改动迁移；facade 需暴露 23 符号（含 8 个私有名） |
| **A6** 统计原语重复 | CUSUM 6 文件 / chi2 8 / SPRT 3 / α=0.05 散落 12+ | CUSUM **真实 def 仅 2 个且算法不同**（SPC 控制图 vs MC 游走包络）+1 内联+1 仅注释+2 纯消费；chi2 **40 文件含字样、独立实现 14 处、其中真正的同函数（χ² df=9 生存函数）只有 5 处**；SPRT **只有 1 个实现**（其余是包装/纯读 JSON）；α=0.05 **21 个模块级定义** | ❌ **严重不一致** | 🟠 中（按实测口径）/ 🔴 高（若按审计口径"合并同义"） | **只合并数学上真等价的那 1 簇**（χ²(df=9) sf 5 处）；**额外发现**并优先合并 `bh_qvalues`（4 处，2 处字节相同）——这是审计漏报的最大簇 | 逐位等价性测试（同输入同输出，含 p 值边界 α=0.05 邻域） | 5 文件（χ² sf）+ 4 文件（bh_qvalues）；CUSUM/SPRT **不动** |
| **A9** 任务状态只记"跑没跑" | `workflow_state` 只有 `status`；邮件真伪靠 grep + lock 反推 | 顶层 **9 key**、每任务 **9 字段**（含 `result`/`error`/`retry_count`/`is_missed`/`start_time_synthesized`）、**24 任务**；邮件真伪**已在** `tasks.send_report.result.send_result.email_sent=true` | ❌ 不一致（问题真实存在，但**成因与证据全错**） | 🟡 低 | **不加重构、也不加新顶层字段**：给 `result` 定**最小产出契约**（每任务必填 key + 落地校验规则）+ **非阻断校验器**，`result` 原样保留；HTML 摘要化作为独立子项 | ①确认 pkl 权威 / json 导出关系②6 个消费方逐一回归（含前端）③契约表须覆盖 24 个任务 | 24 任务对象；6 个消费方（5 个 py + `auto_scheduler_v8` 内嵌）；`frontend/dashboard.html` **不直接读**（走 `/api/pl5/*`） |
| **A10** sys.path × 180 / 双环境 | 180 文件注入；`venv_tf` 6200 文件 | **413 个文件 / 567 次**注入（scripts 185 / tests 78 / `.workbuddy` 72 / src 22 / experiments 12 / tmp 11 / monitor 10 / 其余 22）；生产相关 **222**。`venv_tf` 真实存在（numpy 1.26.4，TF 沙箱），**仓库内 0 处调用**。**额外发现**：`venv/Scripts/activate.bat:11` 仍硬编码 `E:\PL5\venv`（仓库已迁到 F:）；`start.bat` 用裸 `python` | ❌ 不一致（低估 2.3 倍，同时漏报真正的已在发生的缺陷） | 🟠 中 | **先修"已在流血"的 4 处 venv 残留路径 + `start.bat` 硬校验**（方案 A），`sys.path` 消除另立 P2 | ①确认无脚本依赖 `activate.bat`②`start.bat` 改动需人工回归一次 | 4 个 venv 脚本 + 1 个 bat；`sys.path` 222 文件属 P2 长期项 |

### 一句话结论

> 审计四项里，**只有 A5 的定性是对的**（枢纽兼库、爆炸半径大），但数字偏大 1.2–1.7 倍；
> **A6 的定性基本错**——它点名的 CUSUM/SPRT 大多是"同名不同义"甚至"只有一个实现"，而真正该合并的 BH/FDR（31 处）和置换检验（15 处）**完全没提**；
> **A9 的定性对但证据错**——邮件真伪早就写在状态文件里了；准确表述是「`result` 是自由格式字典、无统一 schema、无落地校验」；真问题是缺契约 + `result` 无界膨胀（871 KB）；
> **A10 低估 2.3 倍，且漏掉了唯一正在真实发生的缺陷**（venv 里残留 `E:\PL5` 旧盘路径）。

---

## 2. A5 · `signal_gate` 检测器兼公共库

### 2.1 实测证据

**测量命令**

```bash
cd F:/PL5
python - <<'EOF'
import re, pathlib
pat = re.compile(r'(from\s+src\.core\.adaptive\.signal_gate\s+import|from\s+src\.core\.adaptive\s+import\s+signal_gate|from\s+\.signal_gate\s+import)')
groups = {}
for d in ('src','scripts','monitor','tests'):
    for p in pathlib.Path(d).rglob('*.py'):
        s = str(p).replace('\\','/')
        if '__pycache__' in s: continue
        lines = p.read_text(encoding='utf-8', errors='ignore').splitlines()
        hits=[i for i,l in enumerate(lines,1) if pat.search(l) and not l.strip().startswith('#')]
        if hits: groups.setdefault(d,[]).append((s,hits))
EOF
```

**输出（实测 / 2026-10-25）**

| 目录 | 文件数 | 性质 |
|---|---:|---|
| `src/` | **14** | 生产 |
| `scripts/` | **7** | 生产/工具（4 个真工具 + 3 个一次性验证） |
| `tests/` | **9** | 测试（硬门基线 2380 的一部分） |
| `monitor/` | **0** | — |
| **合计** | **30** | **生产 21** |

**生产引用者清单（`src/` + `scripts/`，共 21）**

| # | 文件:行 | 导入符号 |
|---|---|---|
| 1 | `src/app/auto_scheduler_v8.py:4286` | `run_signal_gate_sweep` |
| 2 | `src/core/adaptive/horizon_drift.py:52` | `POSITIONS` |
| 3 | `src/core/adaptive/pl5_basic_features.py:59` | `_load_history` |
| 4 | `src/core/adaptive/super_learning.py:26` | `normalize_verdict` |
| 5 | `src/core/analysis/local_state_kinetics.py:50` | `_load_history` |
| 6 | `src/core/models/enhanced_predictor.py:3311` | `conviction_from_signal`, `position_signal` |
| 7 | `src/core/models/enhanced_predictor.py:3477` | `load_runtime_conclusions`, `selective_sharpen` |
| 8 | `src/core/models/enhanced_predictor.py:3530` | `load_runtime_conclusions` |
| 9 | `src/core/observability/oc_control.py:482` | `run_signal_gate_evaluation`, `VERDICT_EDGE` |
| 10 | `src/core/observability/oc_effect_data.py:156` | `build_historical_pairs` |
| 11 | `src/core/observability/oc_effect_data.py:218` | `_load_history`, `_load_raw_model_dists` |
| 12 | `src/core/self_learn_guidance/admission_gate.py:27` | `VERDICT_BELOW_GATE`, `VERDICT_EDGE`, `normalize_verdict` |
| 13 | `src/core/self_learn_guidance/direction_card.py:20` | `VERDICT_BELOW_GATE`, `normalize_verdict` |
| 14 | `src/core/self_learn_guidance/guidance_bridge.py:33` | `VERDICT_EDGE`, `normalize_verdict` |
| 15 | `src/core/self_learn_guidance/noninferiority_gate.py:59` | `VERDICT_BELOW_GATE`, `VERDICT_EDGE` |
| 16 | `src/core/self_learn_loop/decision_router.py:30` | `VERDICT_BELOW_GATE`, `VERDICT_EDGE`, `normalize_verdict` |
| 17 | `src/research/research_to_training_bridge.py:29` | `VERDICT_EDGE`, `normalize_verdict` |
| 18 | `scripts/_smoke_recheck_optimizations.py:33` | `VERDICT_BELOW_GATE`, `normalize_verdict` |
| 19 | `scripts/run_signal_gate_sweep.py:24` | `run_signal_gate_sweep` |
| 20 | `scripts/test_shadow_track_writeback.py:26` | `VERDICT_BELOW_GATE`, `VERDICT_EDGE`, `normalize_verdict` |
| 21 | `scripts/test_verdict_compat.py:20` | `VERDICT_BELOW_GATE`, `VERDICT_EDGE`, `normalize_verdict` |
| — | `scripts/validate_group1_fixes.py:68`（一次性） | `_permutation_gate` |
| — | `scripts/validate_max_gate.py:47`（一次性） | 模块别名 `sg` |
| — | `scripts/validate_midp_recheck.py:53`（一次性） | 模块别名 `sg` |

**`DEFAULT_GATE_MODE` 核验**

```
src/core/adaptive/signal_gate.py:225  GATE_MODE_MAX = "max"        # 默认：单一 max-statistic 门（FWER 控制）
src/core/adaptive/signal_gate.py:226  GATE_MODE_LEGACY = "legacy"  # 回滚：原「FDR-BH ∧ 标签置换」双门
src/core/adaptive/signal_gate.py:228  DEFAULT_GATE_MODE = GATE_MODE_MAX   ← 当前值 = "max"
```
- 外部**无**任何代码覆盖该常量；唯一相关回归锁 = `tests/unit/test_o104_signal_gate_none_fmt_lock.py`（4,127 B，2026-10-24）+ `tests/unit/test_signal_gate_max_stat.py:89` 断言 `== "max"`。
- 即：O-104 事故的口径开关现在**已被两条测试锁住**，这是本轮最重要的既有防线。

**导出面（决定 facade 大小）**

- 模块顶层符号 39 个（`grep -n "^\(def \|class \|[A-Z_][A-Z0-9_]* *=\|__all__\)"`）。
- 被外部实际使用 **23 个**，其中 **8 个是私有名**（`_cell_z` `_max_stat_null` `_mde_pp` `_build_pos_data` `_resolve_cells` `_normalize_gate_mode` `_derive_grid` `_permutation_gate`）。
- 私有名主要被 `tests/`（`sg._cell_z` 11 次、`sg._max_stat_null` 10 次…）与 `scripts/validate_group1_fixes.py` 使用。

### 2.2 为什么不能热修

1. **爆炸半径 = 21 个生产文件 + 9 个测试文件 + 2380 测试基线。** `signal_gate` 同时承载四种互不相关的职责：
   - ① 判定器（`evaluate_signal_gate` / `_evaluate_max_stat` / `_evaluate_legacy`）
   - ② 判定词表（`VERDICT_EDGE` / `VERDICT_BELOW_GATE` / `normalize_verdict`）—— 被 7 个文件当"枚举"用
   - ③ 数据加载器（`_load_history` / `_load_raw_model_dists` / `_load_archive_topk` / `build_historical_pairs`）—— 被 OC 与 `local_state_kinetics` 当 IO 层用
   - ④ 后处理（`selective_sharpen` / `conviction_from_signal` / `position_signal`）—— 被预测器当特征变换用
   任何"直接拆文件"的动作，都会同时触碰 ①②③④ 四类调用方。
2. **O-104 已实证**：一次判定口径变更（`"max"` 使 `p_perm=None`）→ 下游 `:.4f` 格式化 TypeError → 打满当日重启配额 6/6。**同一个人改同一个文件的同一个位置，代价是一整天的产线。**
3. **测试深入私有名**：8 个私有名被外部引用。若拆分时"顺手把私有方法设为内部"，会直接红 3 个方向的安全网（`_max_stat_null` 的正态性、`_mde_pp` 的功率声明、`_permutation_gate` 的置换正确性）。
4. **`pl5_basic_features.py` 现在是主链上的**（`src/core/features/engineer.py:2268` 导入，而 `features.engineer` 扇入 66）——它不是死模块，不能靠"归档研究模块"来减小扇入。

### 2.3 方案选项

#### 方案 A · 拆成 `stats/ + verdicts/ + detector/` 三包（审计 P1-5/P1-6 的原意）

| 项 | 内容 |
|---|---|
| 做法 | 新建 `src/core/stats/`、`src/core/adaptive/verdicts.py`、`src/core/adaptive/detector.py`；`signal_gate.py` 保留为空壳 re-export；21 个调用方逐个改 import 目标 |
| 改动文件数 | **≈ 30**（新 4 + 改 21 + 改 9 测试） |
| 验收标准 | 2380 测试收集数不变、全绿；`evaluate_signal_gate` 在 `"max"` 与 `"legacy"` 两口径下对 177 期真实数据逐字段一致（含 `p_max`/`max_stat`/`null_q95`/`mde_pp`）；`pl5_daily.py` 跑通一轮且 `signal_gate_sweep` verdict 与改前一致 |
| 回滚方式 | 单 commit `git revert`；因 `signal_gate.py` 保留空壳，revert 无需回改 21 个调用方 |
| 风险 | **高**。①30 文件一次性改动，与"只动能被验证的部分"冲突；②私有名要迁移 → 8 处外部引用同时断；③一旦某处 import 路径错，只在运行期（非收集期）报错，正是 O-104 的复发形态 |

#### 方案 B · 只建 facade 薄转发层，实现原地不动 ⭐推荐

| 项 | 内容 |
|---|---|
| 做法 | 新建 `src/core/adaptive/gate_api.py`，**只是把 23 个符号 re-export**（`from .signal_gate import ...`）；**不改** `signal_gate.py`、**不改** 21 个调用方。用途是"冻结契约"：从今天起新增调用方只准 import `gate_api`，同时加一条测试断言 `gate_api` 的导出名集合 == 白名单 |
| 改动文件数 | **2**（新增 `gate_api.py` + 新增 `tests/unit/test_gate_api_surface.py`） |
| 验收标准 | ①`gate_api` 与 `signal_gate` 对 23 个符号 `is` 同一对象（`assert gate_api.POSITIONS is signal_gate.POSITIONS`）；②2380 收集数不变；③白名单测试在"有人往 `gate_api` 加新符号"时失败 |
| 回滚方式 | 删除 2 个新文件即可（零影响面） |
| 风险 | **极低**。不动任何既有文件，不动任何调用方。**代价**：它不减少当前扇入，只阻止扇入继续增长；真正的拆解要等后续窗口 |

#### 方案 C · 先做"扇入守卫 + 变更前置检查"，暂不建层

| 项 | 内容 |
|---|---|
| 做法 | 只加测试：①断言 `signal_gate` 的扇入文件数 ≤ 30（超过即失败，逼新增调用方走 facade 或先讨论）；②断言 `DEFAULT_GATE_MODE == "max"`；③断言 `evaluate_signal_gate` 返回 dict 的所有字段在 `legacy`/`max` 下都非 `None`（防 O-104 类 TypeError 复发） |
| 改动文件数 | **1**（新增 1 个测试文件） |
| 验收标准 | 三条断言在现状下全绿；人为把 `DEFAULT_GATE_MODE` 改回 `"legacy"` 时第 2 条失败（阳性对照） |
| 回滚方式 | 删测试文件 |
| 风险 | **最低**，但收益也最低——不产生任何解耦，只是让"扇入增长"变成显式决策 |

### 2.4 推荐方案

**先 B（facade + 白名单守卫），把 C 的三条断言并入 B 的测试文件，A 留待专门窗口。**

理由：
1. B 的改动面是 **2 个新文件、0 个既有文件**，完全符合"只动能被验证的部分"。
2. B 直接解决了 O-104 的复发机制——**问题不是 `signal_gate` 太大，而是"没有契约边界，谁都能直接从内部拿私有函数"**。facade 一立，"新增依赖必须先决定它属于哪一类（判定器 / 词表 / IO / 后处理）"就从口头约定变成编译期约束。
3. A 的先决条件是"23 个符号的语义分类已定 + 私有名外部引用已清理"，这两件事**在 B 落地后才有地方写**（白名单文件就是分类表）。
4. C 单独做没意义（守卫断言本来就要写进 B 的测试）。

### 2.5 需要客户拍板的决策点

1. `gate_api` 是否**连 8 个私有名一起 re-export**？（倾向"是"——否则 8 处外部引用立刻断。但这等于承认私有 API 是公共契约，与"以后清理私有"矛盾。）
2. 21 个存量调用方**是否在下一轮统一改指向 `gate_api`**，还是"新增走 facade、存量永不动"？
3. `pl5_basic_features.py` 既然已被 `features.engineer` 依赖，是否把它从"研究模块"重新归类为"生产模块"并纳入 facade 白名单？
4. facade 建好后，是否接受"`signal_gate` 扇入不再下降"这一结果（即本项目标的重新定义为"止损"而非"降耦"）？

---

## 3. A6 · 统计原语重复实现

### 3.1 实测证据（**本项与审计分歧最大**）

#### 3.1.1 CUSUM：审计 6 个文件 → 实测 **2 个真实实现，且不是同一算法**

```bash
grep -rni "cusum" --include=*.py src/ scripts/ monitor/ | grep -v __pycache__ | awk -F: '{print $1}' | sort | uniq -c
```

| 文件 | cusum 命中行 | 性质 | 位置 |
|---|---:|---|---|
| `src/core/monitoring/process_monitor.py` | 15 | ✅ **实现 #1** | `def cusum_alarms(series, baseline_n, k=CUSUM_K, h=CUSUM_H) -> List[int]` @ :218 |
| `scripts/machine_bias_detection.py` | 23 | ✅ **实现 #2** | `def cusum_metrics(y)` @ :52 |
| `scripts/uniform_baseline_verification.py` | 6 | ⚠️ **内联代码**（无 def） | `stability_tests()` 内 :256–263 |
| `scripts/render_machine_bias_report.py` | 11 | ❌ **纯消费者** | 读 `R["cusum"]`（实现 #2 的 JSON 产出） |
| `scripts/process_monitor_report.py` | 2 | ❌ **纯消费者** | 读 `result["spc_charts"]`（实现 #1 的产出） |
| `src/core/analysis/direction_arbiter.py` | 2 | ❌ **仅注释** | :183 注释写"CUSUM 式阈值门"，实际代码是 `thr = 0.1 + 2.0*se` 的 **trailing 窗口频率阈值**，无累积 |

**关键：实现 #1 与 #2 语义完全不同**

| | `process_monitor.cusum_alarms` | `machine_bias_detection.cusum_metrics` |
|---|---|---|
| 类型 | **SPC 控制图**（tabular CUSUM） | **累积偏差随机游走** |
| 公式 | `z=(x−μ)/σ; d=z−k; C_i=max(0, C_{i−1}+d)` | `cum = cumsum(y − P); norm = max(|cum / sd_rw|)` |
| 参数 | `k`（容许偏移，惯例 0.5）、`h`（决策限，惯例 5σ） | 无 k/h；`sd_rw = sqrt(t·P·(1−P))` |
| 输入 | 连续统计量序列 | **二元 0/1 指示序列**（某位置某数字是否命中） |
| 显著性 | 从 `h` 判定 | **3000 次 i.i.d. 蒙特卡洛包络**（P99/P99.9） |
| 输出 | 告警回合索引 `List[int]` | `(max_norm_excursion, net_end_deviation)` |

→ **二者不能互相替换**。把 #2 换成 #1，`machine_bias_detection` 的 FDR 判定语义会整体改变（它比的是随机游走包络，不是 5σ 固定限）。

**实现 #2 与内联代码 #3 才是等价的**（同一估计量：二项 z 的最大绝对累积偏移）——`uniform_baseline_verification.py:546` 自己的注释也承认："在恒定小偏移情形下 CUSUM 末端值 ≡ 该 cell 的二项 z"。这一簇（2 处，跨 `src`↔`scripts`）才有合并价值。

#### 3.1.2 chi2：审计 8 个文件 → 实测 **40 文件含字样，独立实现 14 处，真正的同函数只有 5 处**

```bash
grep -rlni "chi2\|chi_square\|chisquare" --include=*.py src/ scripts/ monitor/ | grep -v __pycache__ | wc -l   # → 40
```

**独立实现 14 处**（`def` 形式），按语义分四类：

| 类 | 处数 | 位置 | 是否可合并 |
|---|---:|---|---|
| **(a) χ²(df=9) 生存函数**（同一个数学函数） | **5** | `detection/framework.py:151 _chi2_p`、`adaptive/marginal_shadow.py:94 _chi2_pvalue`、`self_learn_health/metrics.py:69 _chi2_sf`、`research/rolling_window_monitor.py:79 _safe_chi2_sf`、`scripts/benchmark/g1_uniformity_gate.py:71 chi2_sf_df9` | ✅ **可合并**（见下） |
| (b) χ² 统计量构造（不同窗口/聚合） | 7 | `monitoring/process_monitor.py:849 chi2_scan_max`、`analysis/structural_break_monitor.py:148 _short_window_chi_square`、`adaptive/marginal_shadow.py:83 chi2_uniform`、`features/feature_group_gate.py:109 _chi2_with_reachability`、`scripts/_edge_reexam.py:41/52`、`scripts/cross_period_state_diagnostic.py:112 chi2_summary`、`scripts/prediction_quality_audit.py:152 _chi2_uniform`、`scripts/window_scan.py:55 short_chi`、`scripts/windowed_structure_analysis.py:42 block_chi2`、`scripts/research/iid_suspend_test/statistical_battery.py:34 chi2_stat` | ❌ **不可合并**（输入形状/窗口长度/判定方式各异，合并即改结果） |
| (c) 直接调 `scipy.stats.chisquare/chi2_contingency` | ~20 处 | 遍布 `scripts/` | ⚠️ 本来就没重复（都是调库） |
| (d) 无关（`np.random.chisquare` 抽样） | 2 | `models/advanced_sequence.py:1038/2287` | ❌ 完全无关 |

**(a) 的 5 处细节——这里有一个真实的隐藏缺陷**

| 文件 | 实现方式 | 数学 |
|---|---|---|
| `detection/framework.py:151` | `scipy.stats.chi2.sf(max(stat,0), df)` | **精确** |
| `adaptive/marginal_shadow.py:94` | `scipy.stats.chi2.sf(max(stat,0), 9)` | **精确**（df 硬编码） |
| `self_learn_health/metrics.py:69` | Wilson–Hilferty 变换 + `erfc` | **近似**（无 scipy 依赖，有意为之） |
| `scripts/benchmark/g1_uniformity_gate.py:71` | Wilson–Hilferty，公式与上一处**逐字相同** | **近似** |
| `research/rolling_window_monitor.py:79` | `scipy` 主路 + **`z=(chi2−df)/sqrt(2df)` 的朴素正态回退** | **两套数学不一致**⚠️ |

⚠️ `rolling_window_monitor._safe_chi2_sf` 的**回退分支用了错误的近似**：`z=(chi2−df)/√(2df)` 是 χ² 的均值/方差正态近似（对右偏的 χ²(9) 尾部误差大），而另外两处用的是 Wilson–Hilferty（立方根变换，尾部精度高得多）。**同一个 χ²(9) 上尾，在 `scipy` 存在/缺失两种环境下会给出不同的 p 值。** 这是审计没发现、但比"重复"更值得修的实质问题。

#### 3.1.3 SPRT：审计 3 个实现 → 实测 **只有 1 个实现**

| 文件 | 性质 | 证据 |
|---|---|---|
| `scripts/prediction_quality_audit.py` | ✅ **唯一实现** | `def _sprt_llr(xi, mu0, mu1, sigma)` @ :691；`def _sprt(xs_local, mu1, s)` @ :750（闭包）；常量 `SPRT_ALPHA/BETA/H0_MU/H1_GRID` @ :61–64 |
| `scripts/information_sentinel.py` | ⚠️ **包装** | `def sprt(seq, mu1, s)` @ :117 —— 函数体是 `np.cumsum([PQ._sprt_llr(...)])`，**直接调 `prediction_quality_audit` 的私有函数**，常量也全取 `PQ.SPRT_*` |
| `scripts/learning_artifact_observatory.py` | ❌ **纯消费者** | :258–259 只读 `g.get("llr_final")` / `g.get("verdict")` 两个 JSON 字段，**完全不含 SPRT 代码** |

→ 审计的"SPRT 3 个实现"**不成立**。真实问题是 `information_sentinel` 跨脚本 `import` 另一个脚本的**私有函数**（`PQ._sprt_llr`）——这属于 A10 的 `sys.path`/模块身份问题，不属于 A6 的重复实现问题。

#### 3.1.4 α=0.05 字面量

```bash
grep -rln "0\.05" --include=*.py src/ scripts/ monitor/ | wc -l    # → 141（含 0.050/0.059 等误命中）
grep -rn "^\( *\)\([A-Z_]*ALPHA[A-Z_]*\|alpha\) *[:=] *0\.0*5\b"  # → 21 个模块级定义
```

**21 个模块级 ALPHA 常量定义**（+4 个派生：`ALPHA_BONFERRONI` `ALPHA_MAIN` `ALPHA_COCH` `BONF_ALPHA` = 25 处）：
`src/` 7 个（`marginal_shadow:43` `iid_breakout_monitor:60` `structural_break_monitor:135` `detection/framework:56` `walkforward_evaluator:30` `self_learn_health/metrics:19` `self_learning:81`）；
`scripts/` 14 个（`_recheck_edge_promote_gate:78` `_recheck_pvoted_single_hypothesis:43` `_verify_structbreak:18` `benchmark/g1_uniformity_gate:30` `hot_digit_persistence:25` `prediction_quality_audit:61` `research/design_gate_severe_mp_failure:32` `research/polarization_reversion_probe:70` `selflearn_null_mc_harness:33` `signal_layer_scan:62` `uniform_baseline_verification:57` `validate_feature_experiments:67` `validate_max_gate:51` `windowed_structure_analysis:20`）。

→ 审计"12+"口径**成立但严重低估**（实际 21 个模块 / 25 处）。

#### 3.1.5 审计**完全漏报**的两个大簇

| 簇 | 实测规模 | 为何重要 |
|---|---:|---|
| **BH / FDR 多重校正** | **31 个 `def`** | 比 CUSUM+chi2+SPRT 三者"重复"加起来还大。其中 `bh_qvalues` 同名 4 处（`marginal_shadow:124` / `detection/framework:137` / `o46_rank_signal_monitor:63` / `signal_layer_scan:216`），前两处**语义完全相同**（纯 Python，仅循环变量名不同），后两处**逐字节完全相同**（numpy 向量化），且四者数值等价 |
| **置换检验 gate** | **15 处 `def`** | `signal_gate._permutation_gate:184`、`admission_gate._permutation_p:77`、`walkforward_evaluator.permutation_gate:302`、`experiment_runner._permutation_gate:151`、`optimization_gate.paired_permutation_test:43`、`continuous_review._perm_delta_p:185`… 各自定义置换次数/统计量/零分布构造 |

### 3.2 为什么不能热修

1. **"同名不同义"是主因，不是"同义多份"。** 若按审计口径把 CUSUM 6 个文件"统一"，实际会做三件错事：把 SPC 控制图换成 MC 包络（改判定）、把注释当代码改（`direction_arbiter`）、把消费者当实现改（两个 report）。**替换后的"等价性"根本无从证明，因为语义已经变了。**
2. **`_safe_chi2_sf` 的回退分支与主路数学不一致** —— 合并它必须先决定"到底哪个是对的"，这是一个**统计学决策**，不是重构决策，需要客户/业务方拍板。
3. **SPRT 没有重复，只有跨脚本私有依赖** —— 把它当"重复实现"去合并，会误改 `information_sentinel` 的正确行为。
4. **α 常量 21 处** —— 其中至少 `SPRT_ALPHA=0.05`（误判"有信息"）、`_SEVERE_ALPHA=0.05`（严重性分级）、`FAMILY_ALPHA_WATCH=0.05`（族级观察）**语义不同**，统一成一个常量会把"族内校正后 α"和"单检验 α"混为一谈。

### 3.3 方案选项

#### 方案 A · 按审计原意"统计原语下沉 `src/core/stats/`"，CUSUM/chi2/SPRT/α 全统一

| 项 | 内容 |
|---|---|
| 做法 | 建 `src/core/stats/{cusum,chi2,sprt,alpha}.py`；6+8+3 个文件全部改为调用 |
| 改动文件数 | **≥ 20** |
| 验收标准 | "替换前后同一输入逐位一致"——**但此标准对 CUSUM/SPRT 不可能达成**（实现 #1 vs #2 语义不同、SPRT 只 1 份） |
| 回滚方式 | 分批 revert，但批次间有依赖 |
| 风险 | **高**。核心问题是验收标准无法成立：对"同名不同义"的重复做不到"逐位一致"，只能"接受行为变化"。**不建议** |

#### 方案 B · 只合并"数学上可证明等价"的最小簇（χ²(9) sf + bh_qvalues）⭐推荐

| 项 | 内容 |
|---|---|
| 做法 | 建 `src/core/stats/chi2.py`（`chi2_sf(x, df=9)`，主路 scipy、回退统一 Wilson–Hilferty）与 `src/core/stats/multiple_testing.py`（`bh_qvalues(pvals)`）；把 **(a) 类 5 处 χ² sf** 与 **4 处 `bh_qvalues`** 改为调用。`scripts/` 侧因非包，用 `sys.path` 已有注入或保留本地副本（见决策点 3） |
| 改动文件数 | src 侧 **5**（3 个 χ² sf：`framework` / `marginal_shadow` / `rolling_window_monitor`；2 个 bh：`framework` / `marginal_shadow`）+ 新 2 = **7**；scripts 侧 4（2 个 χ² sf + 2 个 bh）可分轮 |
| 验收标准 | ①对 `np.linspace(0, 30, 3001)` 逐点断言 `abs(new − old) < 1e-12`；②**专门覆盖 α=0.05 边界邻域**（χ²(9) 的 0.05 分位 ≈ 16.919，取 16.0–18.0 步长 0.001）；③`tests/unit/test_prediction_quality_audit*`、`test_marginal_shadow*`、`test_detection_framework*` 全绿；④2380 收集数不变 |
| 回滚方式 | 单 commit revert；因新模块是"新增 + 调用方改一行 import"，revert 无需回改数据 |
| 风险 | **低**。纯函数、无副作用、无 IO、易逐点比对。**唯一风险点**：`_safe_chi2_sf` 的 scipy 缺失回退从"朴素正态"变成"Wilson–Hilferty"——这是**行为修复**，须在验收里显式记录（"本次合并同时修正了回退分支的近似误差，χ² 尾部的 p 值会变小"） |

#### 方案 C · 只做"统计原语登记 + 守卫断言"，暂不合并

| 项 | 内容 |
|---|---|
| 做法 | 产出 `docs/stat-primitives-registry.md`：把 31 处 BH、15 处置换、14 处 chi2、2 处 CUSUM 逐一登记（文件:行 / 语义 / 输入形状 / 判定方式 / 是否等价类）；再加测试断言"CUSUM 实现数 ≤ 2"、"χ² sf 实现数 ≤ 1（合并后）" |
| 改动文件数 | **1**（+1 测试） |
| 验收标准 | 登记表覆盖全部 `def`（可用 grep 计数反向校验）；守卫断言在现状下绿、在被复制新实现时红 |
| 回滚方式 | 删文件 |
| 风险 | 最低。但收益仅是"止血"，不解耦 |

### 3.4 推荐方案

**分两步：先 C（登记，1 天）再 B（合并最小等价簇，2–3 天）。A 不立项。**

理由：
1. **C 是 B 的必要输入**："哪些真等价"这件事目前没有任何文档记录，直接做 B 会在第 3 个文件上发现"这个 χ² 其实带了 reachability 判定"而返工。
2. **B 是本项唯一能给出"可验证验收标准"的部分**：纯函数 + 逐位比对 + α 边界邻域。CUSUM / SPRT / α 常量都做不到这一点。
3. **A 不立项的硬理由**：它的验收标准（"替换前后逐位一致"）在 CUSUM 上不成立（2 个实现是不同算法）、在 SPRT 上无对象（只有 1 份）。**一个无法验收的方案不应开工。**
4. **额外收益**：B 会顺手修掉 `rolling_window_monitor` 回退分支的近似误差——一个审计完全没发现的真实缺陷。

### 3.5 需要客户拍板的决策点

1. **CUSUM 两个实现是否接受"它们本来就该不同"**（SPC 控制图 vs MC 包络），从此**不合并**、只在登记表里注明？
2. `rolling_window_monitor._safe_chi2_sf` 的 scipy 缺失回退分支用的是朴素正态近似，与另两处 Wilson–Hilferty 不一致。**统一到哪一个？**（倾向 WH；但这会让该模块在无 scipy 环境下的 p 值变小、更容易报警）
3. `scripts/` 下 4 处（2 χ² sf + 2 bh）是否也改为 import `src/core/stats/`？（`scripts/` 非包，改了要依赖 `sys.path` 注入 = **加重 A10 的问题**。取舍：重复 2 份 vs 依赖路径注入）
4. 21 个 `ALPHA = 0.05` 常量是否**全部保留**（各自语义不同）、只加注释标注"本处 α 的作用域是 X"？
5. 审计漏报的 BH（31 处）/ 置换（15 处）是否纳入本轮范围？（建议：BH 纳入（方案 B 已含 4 处），置换**只登记不动**——它涉及零分布构造，风险高于 BH）

---

## 4. A9 · `result` 字段已存在，但无统一契约、无落地校验

> ⚠️ **本节 H2 原用审计口径「任务状态只记跑没跑，不记产出是否可用」——该口径已被实测推翻。准确表述见 4.0。**

### 4.0 本表口径（先更正审计的表述）

> **审计原文**：「`workflow_state` 只有 `status`；邮件真伪要靠 `grep + email_send_lock.json` 双证据反推。」
>
> **准确表述（实测）**：`tasks.<name>` **不是只有 status**。每任务固定 9 个字段，其中 `result` 里已有实质产出元数据。**真正的问题是：`result` 是自由格式字典，各任务自己决定写什么，既无统一 schema，也无「产出文件是否真的落地/可用」的校验。**
>
> **这个区别直接决定方案选型**：若前提是「完全没有 result」，方案会倾向「加新字段」；实际前提是「字段有了但没契约」，那么更贴合的是 **定义最小产出契约（哪些 key 必填 + 落地校验规则）+ 一个校验器** —— 改动面小得多，且完全不碰既有消费方。

### 4.1 实测证据

**`logs/workflow_state.json` 真实结构（871,864 B，mtime 2026-10-25 06:53）**

```python
python -c "import json;d=json.load(open('logs/workflow_state.json',encoding='utf-8'));print(list(d.keys()));print(len(d['tasks']))"
```

**顶层 9 个 key（实测）**

| key | 说明 |
|---|---|
| `workflow_status` | `completed` / `running` / `failed` / `idle` |
| `tasks` | 24 个任务对象 |
| `current_task` | 当前任务名 |
| `start_time` / `end_time` | 整轮起止 |
| `updated_at` | 最后写入时间 |
| `cycle_date` | 周期日（翻页时重置） |
| `last_scheduled_time` | 调度器视角 |
| `missed_tasks` | 漏跑清单 |

**每个任务对象 9 个字段（24/24 任务全有，无一例外）**

```
status, start_time, end_time, result, error, retry_count,
last_executed_time, is_missed, start_time_synthesized
```

**24 个任务名**：`data_fetch` `evaluation` `optimization` `training` `incremental_training` `first_prediction_verification` `second_prediction_verification` `third_prediction_verification` `deep_strategy_optimization` `prediction_preview` `final_prediction` `final_prediction_verification` `pre_sale_prediction` `send_report` `reconcile_archive` `self_evolve` `process_monitor` `continuous_review` `research_sweep` `signal_gate_sweep` `horizon_drift_sweep` `oc_decision_sweep` `direction_admission_shadow` `learning_artifact_sweep`

#### 4.1.1 `result` 里确实有产出元数据——审计的举证是错的

审计原文：「邮件真伪要靠 `grep + email_send_lock.json` 双证据反推」。

**实测：邮件真伪早就写在状态文件里了，只是埋在深三层：**

```python
tasks['send_report']['result']                                   # 9 个顶层 key
tasks['send_report']['result']['send_result']['email_sent']      → True
tasks['send_report']['result']['send_result']['email_attempted'] → True
```

`send_report.result` 顶层 key：`report_time, prediction_period, model_version, training_status, training_time, latest_data_period, feature_count, data_count, send_result`

`send_result` 的完整 key：`['period','predictions','analysis_data','text_report','html_report','training_info','execution_time','email_sent','email_attempted']`

→ **「不记产出是否可用」这个描述对 `send_report` 不成立**：`email_sent` 是显式布尔字段。

#### 4.1.2 `result` 的实际形状——4 个任务 4 种写法（这才是问题）

| 任务 | `result` 实测内容 | 缺什么 |
|---|---|---|
| `send_report` | 9 个顶层 key + 嵌套 `send_result`（内含整份 `text_report` / `html_report`） | 无 `artifact_path`；可用性标志埋在**深三层** |
| `process_monitor` | `{'keys':[...], 'process_status':'normal', 'n_records':7758, 'output':'process_monitor_20261024.json'}` | 有 `output` 文件名，但**无目录、无期号比对、无存在性校验** |
| `signal_gate_sweep` | `{verdict, gate_mode, p_max, max_stat, null_q95, n_sim, mde_pp, ...}` | 有 `verdict`，但**没有产出文件的概念** |
| `reconcile_archive` | **`null`** | `status=completed` 但零记录——**这才是「跑没跑 ≠ 产出可用」的真实样本** |

→ 结论：**不是「不记产出」，是「记了但没有一把统一的尺子」。** 同一条判断（这一轮到底做成了吗）在 4 个任务上要用 4 种读法，其中 1 种（`reconcile_archive`）根本读不出来。

#### 4.1.3 三个真实病灶

| # | 病灶 | 实测证据 | 缺的契约条款 |
|---|---|---|---|
| **1** | **无 required-key 契约** | 4 个任务 4 种形状（4.1.2）；`reconcile_archive.result=null` 长期无人察觉 | 「哪些 key 必填」 |
| **2** | **无落地校验** | `process_monitor.result.output` 只是个字符串，**全仓没有任何代码验证该文件是否真的存在于 `results/`** | 「产出文件是否存在 / 期号是否匹配」 |
| **3** | **`result` 无界膨胀** | `send_report.result` 内嵌整份 `text_report` + `html_report` → 状态文件 **871 KB**；`snapshot_workflow_state.py` 每次翻页再复制一份 | 「巨型字段只留摘要 + sha256」 |

#### 4.1.4 消费方实测（决定「加必填 key」是否打破渲染）

```bash
grep -rn "workflow_state" --include=*.py src/ scripts/ monitor/ tests/ | grep -v __pycache__
grep -rn "workflow_state" --include=*.html --include=*.js --include=*.ts --include=*.vue frontend/    # → 0 命中
```

**6 个真实代码消费方**

| 消费方 | 读什么 | 加 key 安全? | 若改为「阻断」会怎样 |
|---|---|---|---|
| `scripts/_recheck_audit_gate_order.py:119,183`（`_workflow_state_start`） | `start_time` 交叉校验 banner | ✅ 安全 | ⚠️ 该脚本本就因「banner 与 start_time 偏差」exit 3，与 A9 无关 |
| `scripts/run_history_persistence_check.py:169,214` | `workflow_status` + 遍历 `tasks[*].status` 数 FAIL | ✅ 安全 | 🔴 **阻断会让 FAIL 计数上升 → 该检查直接红** |
| `scripts/snapshot_workflow_state.py:100-137` | 状态计数 + 复制 `.json`/`.pkl` | ✅ 安全 | — |
| `scripts/_recheck_whitelist_health.py:34` | 白名单路径（不解析内容） | ✅ 安全 | — |
| `src/app/auto_scheduler_v8.py:8925` | `get_current_workflow_state()` → 内嵌 monitoring_data（纯透传） | ✅ 安全 | — |
| `tests/unit/test_o96_cycle_log_anchor.py:150` | **monkeypatch** `_workflow_state_start`，只断言返回码与输出 | ✅ 安全（**不断言 key 集合**） | — |

**报告模板 / 前端：零直接消费**

- `frontend/dashboard.html` 走 `fetch('/health')` + `/api/pl5/{stats,training-status,models,prediction}`，**不读 `workflow_state.json`**。
- 全仓 `.html/.js/.ts/.vue/.jinja/.tpl` 模板中 **0 命中** `workflow_state`。
- `src/core/utils/log_manager.py:277,343` 只把 `workflow_state.pkl` 列进日志轮转白名单，不解析内容。

**⚠️ 但有一处「文档即消费者」的隐性契约**（与审计 §1.1 提的 `_recheck_*.py` 同类问题）

`deliverables/engineering-assurance/skill-draft-pl5-daily-recheck.md` 是日复检 SOP，其中硬写：

- `:46`「主链结束状态 = `workflow_state.json` 全部 `tasks[].status=completed`（典型 20/20）」
- `:142`「判『全步完成』只读 `workflow_state.json` 的 `tasks[].status=completed`」
- `:190`「⛔ 不得声称『整轮已完成』除非 `workflow_state` 全 completed」

→ **只读 `status`，加 key 完全不影响；但「阻断式校验」会把任务标 FAIL，直接破坏 20/20 这条人工判据。**

**结构事实：双状态文件**

- `logs/workflow_state.pkl` 是**权威**（`orchestrator.py:95`、`auto_scheduler_v8.py:270,345`、`config/system_config.json:5`、`config/workflow_config.json:21`）
- `logs/workflow_state.json` 是**导出快照**
- `orchestrator.state` 是普通 `dict`：`get_current_workflow_state() → self.state.copy()`（`:370`）、`complete_task()` 里 `self.state["tasks"][name]["result"] = result`（`:467`）→ **无 dataclass / 无 schema / 无迁移机制**。这是「可以只加校验而不动结构」的技术前提。

### 4.2 为什么不能热修

1. **不是「结构错」，是「没有尺子」。** `result` 的形状由 24 个 handler 各自决定，`complete_task(result=...)` 是无约束的 `Any`。任何「统一 result 形状」的动作都要改 24 个 handler，而 `send_report` 的 `send_result` 是**发信正文来源**（`predictions` / `html_report` 被邮件链路消费）。
2. **「产出可用」没有统一定义。** `process_monitor` 的可用 = JSON 存在 + 期号匹配；`send_report` 的可用 = `email_sent == True`；`signal_gate_sweep` 的可用 = `verdict` 非空；`reconcile_archive` 的可用 = ？（业务未定义）。**必须先逐任务定义，才能写成契约——这是设计决策，不是代码改造。**
3. **pkl 里冻结着旧形状。** 旧 pkl 的 24 条 `result` 都是当前形状；契约一旦「必填」，历史记录必然全部违规 → 校验器必须能区分「历史/本轮」，否则首跑就 24 条红。
4. **阻断是危险选项（有实测依据）。** `run_history_persistence_check.py` 按 `tasks[*].status` 数 FAIL，日复检 SOP 按 `20/20 completed` 判整轮成功。**校验一旦阻断，A9 自己的校验器就会把主链判成失败 → 触发审计 A7 的健康评分扣分链** —— 典型的「修一个问题、制造两个问题」。

### 4.3 方案选项

#### 方案 A · 全量 schema 迁移：定义 `TaskOutcome` 并改写 24 个 handler

| 项 | 内容 |
|---|---|
| 做法 | 定义 `TaskOutcome = {status, verdict, artifacts:[{path, exists, mtime, bytes, sha256}], summary, error}`；24 个 handler 的 `complete_task(result=...)` 全部返回 `TaskOutcome`；旧 `result` 压缩进 `summary` |
| 改动文件数 | **≥ 26**（24 handler + orchestrator + 消费方） |
| 验收标准 | 24 个任务连续两轮 run 后每任务都有 `artifacts` 且 `exists=true`；`run_history_persistence_check` / `_recheck_audit_gate_order` 全绿；状态文件 < 100 KB |
| 回滚方式 | **无法干净回滚**（新 pkl 混合旧结构），须保留改前 pkl 备份 |
| 风险 | **高**。①24 handler 一次性改；②`send_result` 是发信正文来源，改形状直接影响邮件；③`snapshot_workflow_state` 兼容性只在**次日凌晨翻页**时才暴露 |

#### 方案 B · 最小产出契约 + 非阻断校验器（不新增顶层字段、不改 `result` 形状）⭐推荐

| 项 | 内容 |
|---|---|
| 做法 | ①新增 `config/task_outcome_contract.json`（**数据表**，不是代码）：每任务一条 `{ "required": [...必填 key...], "artifact_key": "output", "artifact_dir": "results/", "artifact_must_match_period": true, "summary_keys": ["html_report","text_report"] }`。②新增 `src/core/workflow/outcome_contract.py`：纯函数 `check(task_name, result, cycle_date) -> {ok, violations:[], artifact:{path, exists, bytes}}`，**只读、不写、不抛**。③接线三档由 config 开关决定：`report_only`（**默认**，只写 `logs/task_outcome_<date>.json`）/ `write_back`（往 task 加 **1 个** `outcome_check` key）/ `block`（**默认禁止开启**）。④`daily_check` 增加 1 个 check 消费 `logs/task_outcome_<date>.json` |
| 改动文件数 | **4 + 1 测试 = 5**（`config/task_outcome_contract.json` 新增、`src/core/workflow/outcome_contract.py` 新增、`orchestrator` 1 处 config-gated 调用、`daily_check` 1 个 check、1 个单测） |
| 验收标准 | ①**`report_only` 模式下 `workflow_state.json` 字节不变**（改前后 sha256 相同——这是「零侵入」的硬证明）②契约表覆盖 **24/24** 任务 ③`send_report` 判定：`required` 全在 + `artifact`（`logs/email_send_lock.json`）`exists=true` → `ok` ④**`reconcile_archive` 判定：`result=null` → `violations=["result is null"]`**（天然阳性对照，证明校验器抓得到审计说的那个病）⑤`process_monitor`：`output` 指向的文件**在 `results/` 真实存在** → `ok`（⚠️ 见下方「期号陷阱」）⑥2380 收集数不变 |
| 回滚方式 | 删 2 个新文件 + 撤 2 处接线；因 `report_only` 不改任何状态文件，**revert 零残留** |
| 风险 | **低**。①纯读 + 纯新增；②`report_only` 默认档对生产零影响；③校验器是纯函数，可用**当天真实的 `workflow_state.json` 离线跑**，不需要跑主链；④最大未知 = 契约表 24 条由谁定（见决策点 1） |

> **⚠️ 期号陷阱（本轮实测发现，会直接导致契约写错）**
>
> `process_monitor.result.output` = `"process_monitor_20261024.json"`，而当前 `cycle_date` = **2026-10-25**。看起来「文件名日期 ≠ cycle_date」像是产出过期。
> 实测：`results/process_monitor_20261024.json` **确实存在**（18,176 B，mtime `Oct 24 23:22`），且其 `history_last_period` 才是判据的锚。
> **原因**：文件名用的是**数据期号对应日期**，不是**周期日**（新一期 23:21 才入库，见 `A1` 修复记录里"为什么用期号而不是文件时间"的同一条逻辑）。
> → **契约里若写「artifact 文件名日期必须 == cycle_date」，首跑就会对 `process_monitor` 误报违规。** 正确写法是：`artifact_must_match_period` 比对的是 **`result` 里的 `history_last_period`（或 `latest_period`）**，不是 `cycle_date`。
> 另一处同源证据：`results/` 下还并存 `process_monitor_report_20261025.json`（`process_monitor_report.py` 写的，`writer=None`）——**同一目录两个写者、两种命名**，正是审计 A1 的残留，契约必须能区分（应按 `writer` 字段或前缀，不能只按文件名通配）。

#### 变体 B+ · 在 B 之上加「巨型字段摘要化」

| 项 | 内容 |
|---|---|
| 做法 | B 全部 + 在 `send_report` 写 result 前，把 `send_result.text_report` / `html_report` 换成 `{"len": N, "sha256": "...", "saved_to": "<已有落盘路径>"}` |
| 改动文件数 | B + **1**（`send_report` handler 一处） |
| 验收标准 | 状态文件 871 KB → < 300 KB；**发信正文仍从内存对象取（不走 state 文件）**，改动前后实际发出的邮件正文 sha256 一致 |
| 风险 | **中**（唯一动 handler 的一步）。必须先回答决策点 4：**有没有任何流程依赖从 `workflow_state.json` 里捞 HTML？** |

#### 方案 C · 只外挂「产出可用性」报告，不定义契约

| 项 | 内容 |
|---|---|
| 做法 | 新建 `scripts/task_outcome_audit.py`：读 `workflow_state.json` + 各 lock/台账，**事后推导**每任务「产出是否可用」，输出 `logs/task_outcome_<date>.json`，接进 `daily_check` |
| 改动文件数 | **2** |
| 验收标准 | 24 任务各给出 `verified/unknown/missing`；`reconcile_archive` 判 `unknown`；`send_report` 能读出 `email_sent` 而不必 grep |
| 回滚方式 | 删脚本 + 删 1 个 check |
| 风险 | 最低。**但不产出「契约」这个缺失物** —— 推导规则散落在脚本里，等于把「grep 反推」从命令行搬进脚本；下一个新增任务仍然不知道「我该写哪些 key」，下一轮审计还会问同一个问题 |

### 4.4 推荐方案

**先做 B（`report_only` 档），`B+` 作为独立第二步、单独拍板。**

理由：
1. **B 直接产出「契约」这个缺失物**，而不只是「再加一份报告」—— 这正是 B 与 C 的分水岭：B 之后新增任务有明确写法（照 `config/task_outcome_contract.json` 里同类任务填 required key），C 之后没有。
2. **B 比原方案（加 `artifacts`/`verdict` 顶层字段）更小**：不加新顶层字段 ⇒ 不引入 `verdict` 与 `signal_gate.verdict`（`EDGE_DETECTED`/`BELOW_GATE`）的术语冲突；不改 `complete_task` 签名 ⇒ 24 个调用点零改动。
3. **`report_only` 的「零侵入」是**可证明**的**：改前后 `workflow_state.json` 的 sha256 相同。这是本项最强的验收标准，也是能立刻汇报给客户的硬证据。
4. **`reconcile_archive`（`completed` + `result=null`）是天然阳性对照**：校验器必须在首跑就把它标为违规。**如果它没被标出，说明契约写错或校验器没生效** —— 这让「校验器本身是否有效」可被验证，而不是又一个「看起来对」的东西。
5. **`B+` 单独拍板的理由**：它是唯一「动 handler、动发信数据」的一步，而前提（有没有流程依赖从状态文件捞 HTML）**我未实测**（见 §7）。前提未澄清前不动它。

### 4.5 需要客户拍板的决策点

1. **契约的必填 key 由谁定、谁签字？** 架构只能给骨架（如「所有任务必须有 `period` 或 `cycle_date`；有产出文件的任务必须有 `artifact_key`」），但「`process_monitor` 的可用 = JSON 存在 + 期号匹配」「`send_report` 的可用 = `email_sent == true`」这类判定**需要各任务 owner 确认**。
2. **校验器允许开哪一档？** `report_only`（默认、零侵入）/ `write_back`（往 task 加 1 个 key）—— 是否**永久禁止** `block`？（实测：阻断会经 `run_history_persistence_check` 与日复检 SOP 的 `20/20 completed` 判据，把主链判成失败）
3. **`reconcile_archive` 的 `completed` + `result=null` 算正常还是缺陷？** 若正常 → 契约给它 `required: []`；若缺陷 → 需要它开始记对账统计（如 `{matched, missing, extra}`）。
4. **`send_report.result` 的整份 `html_report`/`text_report` 是否同意摘要化（B+）？** 关键前置未知：**有没有任何人工流程或脚本依赖从 `workflow_state.json` 里直接取报告正文？**（6 个代码消费方实测均不读这两个 key，但 SOP 文档可能隐含用法——**未实测**）
5. **历史 pkl 怎么处理？** 契约落地后，昨天及以前 24 条记录必然全部违规。选①校验器只校验 `cycle_date == today` 的轮次，②还是首跑允许 24 条红并附解释？（倾向 ①）
6. **`process_monitor` 的产出文件名用「数据期号日期」而非「周期日」（实测：`process_monitor_20261024.json` 对应 `cycle_date=2026-10-25`）。契约里的「期号匹配」是比对 `result.history_last_period` 还是 `cycle_date`？**（必须前者；后者会误报）另：`results/` 下并存 `process_monitor_report_*.json`（`writer=None`）与 `process_monitor_*.json`（主链写），**契约要不要对它们分别立条**？

---

## 5. A10 · `sys.path` 注入 + 双 Python 环境

### 5.1 实测证据

**`sys.path` 注入规模（审计声称 180，实测 413）**

```bash
grep -rl "sys\.path\.insert\|sys\.path\.append" --include=*.py . \
  | grep -v "/venv/\|/venv_tf/\|/backups/\|/_archive/\|/__pycache__/\|/results/architecture_audit\|/.tmp/"
# → 413 个文件
grep -rh "sys\.path\.insert\|sys\.path\.append" ... | wc -l
# → 567 次
```

| 目录 | 文件数 | 是否生产相关 |
|---|---:|---|
| `scripts/` | **185** | ✅ 生产/工具 |
| `tests/` | **78** | ⚠️ 测试夹具 |
| `.workbuddy/` | 72 | ❌ 工具产物 |
| `src/` | **22** | ✅ 生产 |
| `experiments/` | 12 | ❌ 实验 |
| `tmp/` | 11 | ❌ 临时 |
| `monitor/` | **10** | ✅ 生产 |
| `deliverables/` `results/` `logs/` | 17 | ❌ 交付物/快照 |
| 根目录入口（`main.py` `pl5_launcher.py` `pl5_daily.py` `launch_simple.py` `start_sentinel.py`） | 5 | ✅ 生产 |
| `cpp_core/` | 1 | — |

**生产相关合计 ≈ 222**（`scripts` 185 + `src` 22 + `monitor` 10 + 根入口 5）。

**注入形态（三类，风险递增）**

| 形态 | 例 | 风险 |
|---|---|---|
| 脚本自定位（安全） | `monitor/cycle_sentinel.py:43,45` `sys.path.insert(0, str(HERE))` + `str(ROOT)` | 低 |
| 相对回溯（脆弱） | `src/core/models/hybrid_strategy_predictor.py:147` `sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))` | 中（目录深浅一变就错） |
| **重复前置（会遮蔽）** | `src/app/auto_scheduler_v8.py:34,35` 连续两次 `insert(0, ...)` → **后插入者反而在最前**，实际生效顺序与阅读顺序相反 | **高**（模块身份依赖插入顺序） |

**双环境实测**

| 项 | `venv` | `venv_tf` |
|---|---|---|
| Python | 3.12.9 | 3.12.9 |
| **numpy** | **2.4.4** | **1.26.4** |
| scipy | 1.17.1 | — |
| TF 工具链 | 无 | 有（`saved_model_cli.exe` `tf_upgrade_v2.exe` `tflite_convert.exe` `toco.exe`） |
| 仓库内被调用 | **6 个计划任务全部使用绝对路径 `F:\PL5\venv\Scripts\python.exe`** ✅ | **0 处代码调用** |
| 被提及 | — | `src/core/models/advanced_temporal.py:5,160` docstring（"需要 TF 环境（venv_tf 沙箱，numpy<2）"）+ 4 处扫描器排除表 |

→ `venv_tf` 是**有意设计的 TF 沙箱**（numpy<2 是 TF 的硬约束），不是遗留垃圾。审计"双环境是问题"的判断**不准确**：**双环境是特性，问题是没有守护**。

#### ⚠️ 审计完全漏报、且正在真实发生的缺陷

```bash
grep -rn "E:\\\\PL5" venv/Scripts/
```

| 文件:行 | 内容 |
|---|---|
| `venv/Scripts/activate.bat:11` | `set "VIRTUAL_ENV=E:\PL5\venv"` |
| `venv/Scripts/activate:43` | `export VIRTUAL_ENV=$(cygpath 'E:\PL5\venv')` |
| `venv/Scripts/activate:46` | `export VIRTUAL_ENV='E:\PL5\venv'` |
| `venv/Scripts/jsonpatch:1` | `#!E:\PL5\venv\Scripts\python.exe` |
| `venv/Scripts/jsondiff:1` | `#!E:\PL5\venv\Scripts\python.exe` |
| `venv/Scripts/jsonpointer:1` | `#!E:\PL5\venv\Scripts\python.exe` |
| `venv/Scripts/numba:1` | `#!E:\PL5\venv\Scripts\python.exe` |

而 `venv/pyvenv.cfg` 自己写着 `command = ... -m venv E:\PL5\venv` —— **仓库已从 `E:` 迁到 `F:`，venv 的激活脚本仍是旧盘路径。**

后果链：`activate.bat` → `VIRTUAL_ENV=E:\PL5\venv`（不存在）→ `PATH` 前置一个不存在的目录 → `python` 回落到**系统解释器**（无 numpy 2.4.4 / 无 scipy）→ `import` 静默失败或被降级版本逻辑改写。这正是审计那句"误用解释器会静默改变行为"的**具体机制**，只是审计没有定位到它。

#### 第二个漏报：`start.bat` 用裸 `python`

```
start.bat:10  python --version > nul 2>&1
start.bat:21  python -c "import fastapi, uvicorn, numpy, pandas" > nul 2>&1
start.bat:31  python -c "from src.core.models.enhanced_predictor import EnhancedPL5Predictor; ..."
start.bat:48  python src/ai/api.py
start.bat:52  python pl5_daily.py schedule --once
```
**没有一行用 `venv\Scripts\python.exe`** → 人工启动完全依赖 PATH 里恰好是哪个 python。
（对照：`pl5_launcher.py:45` `VENV_PY = sys.executable  # 【M-83】改用当前解释器路径` —— M-83 已经修过同一类问题，但没有覆盖 `start.bat`。）

#### 第三个结构性事实：`src` 不是可安装包

`pyproject.toml` 只有 `[tool.black]` / `[tool.isort]` / …，**没有 `[build-system]` 也没有 `[project]`**。`pytest.ini` 也没有 `pythonpath` 配置。→ `import src.*` 成立的唯一条件是 **cwd == 仓库根**。这就是"模块身份依赖 cwd"的根。

### 5.2 为什么不能热修

1. **413 文件 / 567 处无法一次性消除**。其中 185 处是 `scripts/` 的一次性脚本，逐个改的成本远超收益；且 `scripts/` 不是包，改掉 `sys.path` 后 `import src.*` 立刻失败。
2. **改成可安装包（`pip install -e .`）会改变整个运行模型**：`venv` 里会多一个 `src` 的 `.pth`/`egg-link`，而 `src/` 下有 `agents/` `ai/` 等已归档层 —— 一旦被 `pip` 索引，`import agents` 这类弱名字可能与第三方包冲突。
3. **`venv_tf` 是刚性需求**（TF 要求 numpy<2，生产是 2.4.4），不能合并环境。
4. **但 `activate.bat` 的 `E:\PL5` 是"已经在流血"的缺陷**：它不重构、只修 4 行就能止血，且**不改任何业务代码**。

### 5.3 方案选项

#### 方案 A · 只修已在发生的缺陷（venv 残留路径 + `start.bat` 硬校验 + `venv_tf` 标注）⭐推荐

| 项 | 内容 |
|---|---|
| 做法 | ①把 `venv/Scripts/activate.bat:11`、`activate:43,46` 的 `E:\PL5\venv` 改为 `F:\PL5\venv`；②4 个 console script 的 shebang 同改（或直接 `python -m pip` 走模块入口，绕开 shebang）；③`start.bat` 改为 `set PY=%~dp0venv\Scripts\python.exe` 并在第 10 行加 `"%PY%" -c "import sys;assert 'venv' in sys.prefix, sys.prefix"` 硬校验；④`venv_tf/README.md` 写"仅离线实验，生产禁用"；⑤`pl5_launcher.py`/`monitor/*` 已有的解释器自检保持不变 |
| 改动文件数 | **6**（`activate.bat`、`activate`、`start.bat`、`venv_tf/README.md` 新增，+ 4 个 shebang 若改则 +4） |
| 验收标准 | ①`cmd /c "venv\Scripts\activate.bat && echo %VIRTUAL_ENV%"` 输出 `F:\PL5\venv`（阳性对照：改前输出 `E:\PL5\venv`）；②`start.bat` 在系统 `python` 为 3.8 的模拟下仍能给出明确错误而非静默降级；③`venv/Scripts/python.exe -c "import numpy,scipy;print(numpy.__version__, scipy.__version__)"` → `2.4.4 1.17.1`；④6 个计划任务 `-WhatIf` 无变化（不动调度） |
| 回滚方式 | 单 commit revert；`activate.bat` 是生成物，也可 `venv\Scripts\python.exe -m venv --upgrade venv` 重建（但这会动整个 venv，**不建议**） |
| 风险 | **低**。①只改 4 处路径字符串 + 1 个 bat；②生产调度全走绝对路径，**不受 `activate.bat` 影响**（所以改它零生产风险，纯是修人工路径）；③`start.bat` 改动需人工跑一次确认 |

#### 方案 B · 方案 A + 把 `src` 变成可安装包，逐步消除 `sys.path`

| 项 | 内容 |
|---|---|
| 做法 | A 全部 + ①`pyproject.toml` 加 `[build-system]` + `[project]`（`packages = ["src"]`）；②`venv` 里 `pip install -e .`；③`pytest.ini` 加 `pythonpath = .`；④按目录分批删 `sys.path` 注入（先 `src/` 22 处 → 再 `monitor/` 10 处 → `scripts/` 185 处最后） |
| 改动文件数 | **≥ 40**（首批）→ 最终 222 |
| 验收标准 | 每个批次：删完后 `python -m pytest --collect-only` 收集数不减、`pre_deploy_smoke` exit 0、从**任意 cwd** 执行 `venv\Scripts\python.exe -m pl5_daily schedule --once --dry-run` 成功 |
| 回滚方式 | 分批 commit，逐批 revert；`pip install -e .` 用 `pip uninstall src` 撤销 |
| 风险 | **中高**。①`pip install -e .` 会引入 `src` 命名空间到 site-packages，`src/ai`、`src/agents` 等归档层的弱名字可能与第三方包冲突（需先验证 `import agents` 之类不产生歧义）；②`scripts/` 185 处的删除是长尾工程，任一漏删就在运行期炸；③**本机 7907MB 内存**，`pip install -e .` + 全量 pytest 需评估 |

#### 方案 C · 只加"解释器守卫"，不动路径

| 项 | 内容 |
|---|---|
| 做法 | 在 `src/__init__.py` 或 `monitor/_guard.py` 加一个轻量断言：`sys.prefix` 必须含 `venv` 且 `numpy.__version__ == "2.4.4"`，否则 raise；在 `scripts/` 加一个统一 `_bootstrap.py`（幂等）替代散落的 `sys.path.insert` |
| 改动文件数 | **2** |
| 验收标准 | 用系统 python 跑任一入口 → 明确报错而非静默降级；用 venv python 跑 → 正常 |
| 回滚方式 | 删断言 |
| 风险 | 最低。但**不修 `activate.bat` 的 E: 路径**——那个人工路径仍然坏着 |

### 5.4 推荐方案

**A 立即做（止血，半天）；C 的"解释器守卫"并入 A（成本近零，收益明确）；B 只登记为 P2 长期项，本轮不立项。**

理由：
1. **A 的 4 处 `E:\PL5` 是唯一"已经发生、可当场验证"的缺陷** —— 改 4 行字符串，风险接近零，却能消除审计所说"误用解释器静默改变行为"的**具体触发路径**。
2. **`start.bat` 用裸 `python` 是第二条真实触发路径**，且 M-83 已经证明"改用绝对路径"这个做法在本仓库被接受过。
3. **C 的守卫是 A 的补充而非替代**：A 修了"路径指向哪"，C 修了"指错了会怎样"——两者叠加才闭环。
4. **B 不立项的硬理由**：①`pip install -e .` 会改变运行模型并可能激活 `src/ai`/`src/agents` 归档层，风险不可控；②审计给出的"180 处"实测是 413 处，**规模比审计以为的大 2.3 倍**，在没做 A/C 之前就动手等于在最脆弱的地方做最大的改动；③审计自己把这项工作排在 P2（半年），本轮没有理由提前。
5. **`venv_tf` 不需要治理**（0 处调用 + 生产 numpy 版本刚性），只需要一行 README 标注——审计建议的"加 README 标注"是对的，成本为 1 个文件。

### 5.5 需要客户拍板的决策点

1. `venv/Scripts/activate.bat` 等 4 处 `E:\PL5` 是否**直接手改**？（备选：`python -m venv --upgrade venv` 重建 —— 更彻底但会动整个 venv，有装回依赖的风险）
2. `start.bat` 是否允许改成"强制用 `venv\Scripts\python.exe`、找不到就报错退出"？（这会**打破**"系统装了依赖就能直接跑"的旧用法——有人可能依赖它）
3. `venv_tf` 的定位确认：**仅离线 TF 实验沙箱、生产永不用** —— 这个判断对吗？（`advanced_temporal.py` 的 docstring 依赖它，但没有任何启动路径进入它）
4. `src` 是否**永久不做成可安装包**（接受"必须从仓库根运行"这一约束，靠 `cwd` 保证）？（若接受，A10 的目标就变成"守卫 + 止血"而非"消除 sys.path"）
5. 413 处 `sys.path` 中 `tests/` 占 78 处 —— 是否允许先把 `tests/` 的注入统一收进 `tests/conftest.py` 一处（低风险、可量化收益）？

---

## 6. 实施顺序建议

### 推荐顺序（按"依赖 + 风险递增 + 收益/成本比"）

```
第 0 批（半天，零风险，立即可做）
  A10-A   修 venv 4 处 E: 路径 + start.bat 硬校验 + venv_tf README + 解释器守卫
  A5-B    建 gate_api facade + 白名单守卫测试（含 C 的三条断言）

第 1 批（2–3 天，低风险）
  A9-B    契约表 config/task_outcome_contract.json + outcome_contract.py 校验器（report_only）+ daily_check 1 个 check
          （B+ 巨型字段摘要化单独立项，需先回答「有无流程依赖从 state 捞 HTML」）
  A6-C    统计原语登记表（纯文档，B 的必要输入）

第 2 批（2–3 天，低-中风险）
  A6-B    合并 χ²(9) sf（5 处）+ bh_qvalues（4 处），带 α=0.05 边界邻域逐点断言

第 3 批（待批，中-高风险）
  A5-A    facade 落地后，若拍板"存量也迁移"，再拆 stats/verdicts/detector
  A10-B   src 可安装包化 + 分批删 sys.path（P2，需单独窗口）
```

### 为什么是这个顺序

| 依赖关系 | 说明 |
|---|---|
| **A10-A 必须最先** | 它是唯一"缺陷已发生、修复零耦合"的项。而且**它先修好，后面所有批次的人工验证才可信**——否则用 `activate.bat` 起的环境可能是系统 python，验证结果全是假绿 |
| **A5-B 与 A10-A 同批** | A5-B 只是新增 2 个文件（facade + 测试），与 A10-A 无交集，可并行；且**facade 白名单测试要先于 A6-B 存在**——因为 A6-B 要动 `detection/framework.py`（它既是 χ² sf / bh_qvalues 的实现者，又属于 facade 白名单里的 23 个符号之一），先有守卫才能确认改动没破坏契约 |
| **A6-C 必须先于 A6-B** | 实测证明"哪些真等价"目前**没有任何文档**。不先登记就合并，会在 `_chi2_with_reachability`（名字像 χ² sf、实际带可达性判定）这类地方返工 |
| **A9-B 可以早做** | 它与 A5/A6 完全无交集（不同文件、不同数据），且能立刻治好 871 KB → <300 KB 的体积问题。放在第 1 批是为了**在 A6 的等价性测试跑满 2380 测试之前，先把状态文件的解析开销降下来** |
| **A6-B 在第 2 批** | 它需要：①A6-C 的登记表（知道改哪 9 个点）②A5-B 的白名单守卫（确认 `framework.py` 的 23 个符号未变）③A9-B 已让 `workflow_state` 变轻（回归更快） |
| **A5-A 在第 3 批** | 它的前置是"facade 白名单已存在 + 23 个符号语义已分类 + 8 个私有名的去留已拍板"。这三件事全部由 A5-B 产出 |
| **A10-B 最后** | 规模最大（222 处生产相关）、风险最不可控（改运行模型）、审计自己排在 P2。**且它必须在 A5-A 之后**——否则 `sys.path` 消除会与 `signal_gate` 拆分同时动 import 路径，一旦出错无法归因 |

### 一条反直觉但重要的顺序约束

> **A6-B（合并 BH/χ²）不能与 A5-A（拆 signal_gate）同批。**
> 理由：`src/core/detection/framework.py` 同时是 A6 的实现者（`_chi2_p` @ :151、`bh_qvalues` @ :137）和 A5 facade 白名单的成员。两者交叉改同一文件，"改坏了是 A6 的原因还是 A5 的原因"无法区分——而本仓库已有 O-104 的教训（**一次改动、原因不明、打满配额**）。

---

## 7. 本表不做什么（明确声明）

1. **零代码改动。** 本文件之外，本次复核**没有修改、创建、删除、移动任何 `.py` / `.json` / `.bat` / 数据文件**。所有"做法"栏描述的都是**待批准后**的动作。
2. **零文件删除。** 未归档任何模块，未清理任何脚本，未删除任何状态文件（包括 `logs/workflow_state.json`、`venv_tf`）。
3. **零 git 操作。** 未 commit / branch / merge / stash / checkout。所有"回滚方式"栏都是**方案说明**，不是已执行记录。
4. **零长跑任务。** 未启动 `pytest` 全量、未跑 `pl5_daily`、未做 `pip install`（本机 7907MB 内存，且当前无 pipeline 在跑，避免抢占）。因此：
   - **未实测**：2380 测试基线在本轮是否仍为 2380（引用 `disposal-plan-2026-10-25.md:107` 的 2026-10-25 09:12 记录）；
   - **未实测**：`pip install -e .` 是否会让 `src/ai`、`src/agents` 的弱名字与第三方包冲突（A10-B 的关键未知项，**建议先做隔离实验再立项**）；
   - **未实测**：是否有任何**人工流程或 SOP 之外的用法**依赖「从 `workflow_state.json` 直接取 HTML 正文」（A9 决策点 4 的未知项）。
     *已实测并排除的部分*：6 个代码消费方（`_recheck_audit_gate_order` / `run_history_persistence_check` / `snapshot_workflow_state` / `_recheck_whitelist_health` / `auto_scheduler_v8:8925` / `test_o96`）**均不读** `html_report`/`text_report`；`frontend/dashboard.html` 不读 `workflow_state`（走 `/api/pl5/*`）；全仓 `.html/.js/.ts/.vue/.jinja/.tpl` 模板 **0 命中**。**唯一残留未知 = 人的操作习惯，需要用 grep 全仓 `.md` 复核 SOP 里是否教过这种读法（本轮只查了 `skill-draft-pl5-daily-recheck.md`，它只读 `tasks[].status`）。**
5. **不替代审计。** 本表只覆盖 A5/A6/A9/A10 四项的**立项与方案**。A1/A2/A3/A4/A7/A8 的状态以 `system-audit-fixes-2026-10-25.md` 与 `disposal-plan-2026-10-25.md` 为准。

---

## 附录 · 复现命令清单

```bash
cd F:/PL5

# ---- A5 ----
grep -rn "from src\.core\.adaptive\.signal_gate import\|from src\.core\.adaptive import signal_gate" \
     --include=*.py src/ scripts/ monitor/ tests/ | grep -v __pycache__
grep -n "DEFAULT_GATE_MODE\|GATE_MODE_MAX" src/core/adaptive/signal_gate.py
grep -rhno "\b\(sg\|SG\|new_sg\)\.[a-zA-Z_][a-zA-Z0-9_]*" --include=*.py tests/ | sed 's/.*\.//' | sort | uniq -c | sort -rn

# ---- A6 ----
grep -rni "cusum" --include=*.py src/ scripts/ monitor/ | grep -v __pycache__ | awk -F: '{print $1}' | sort | uniq -c
grep -rn "def .*chi\|chi2_contingency\|chisquare" --include=*.py src/ scripts/ monitor/ | grep -v __pycache__
grep -rn "def .*\(fdr\|bh\|benjamini\)" --include=*.py src/ scripts/ monitor/ | grep -v __pycache__ | wc -l   # 31
grep -rn "def .*permutation\|def .*perm_" --include=*.py src/ scripts/ monitor/ | grep -v __pycache__ | wc -l
grep -rn "^\( *\)\([A-Z_]*ALPHA[A-Z_]*\|alpha\) *[:=] *0\.0*5\b" --include=*.py src/ scripts/ monitor/ | grep -v __pycache__

# ---- A9 ----
python -c "import json;d=json.load(open('logs/workflow_state.json',encoding='utf-8'));print(list(d.keys()));t=d['tasks'];print(len(t));import collections;c=collections.Counter();[c.update(v.keys()) for v in t.values()];print(c.most_common())"
python -c "import json;d=json.load(open('logs/workflow_state.json',encoding='utf-8'));print(d['tasks']['send_report']['result']['send_result']['email_sent'])"
python -c "import json;d=json.load(open('logs/workflow_state.json',encoding='utf-8'));print(json.dumps(d['tasks']['reconcile_archive'],ensure_ascii=False))"   # result=None 阳性对照
grep -rn "workflow_state" --include=*.py src/ scripts/ monitor/ tests/ | grep -v __pycache__
grep -rn "workflow_state" --include=*.html --include=*.js --include=*.ts --include=*.vue frontend/    # 0 命中

# ---- A10 ----
grep -rl "sys\.path\.insert\|sys\.path\.append" --include=*.py . \
  | grep -v "/venv/\|/venv_tf/\|/backups/\|/_archive/\|/__pycache__/\|/results/architecture_audit\|/.tmp/" | wc -l   # 413
grep -rn "E:\\\\PL5" venv/Scripts/          # activate.bat:11 / activate:43,46 / 4 个 shebang
grep -n "python" start.bat                  # 无 venv 绝对路径
cat venv/pyvenv.cfg venv_tf/pyvenv.cfg      # command 行仍写 E:\PL5\venv
venv_tf/Scripts/python.exe -c "import numpy;print(numpy.__version__)"      # 1.26.4
venv/Scripts/python.exe -c "import numpy,scipy;print(numpy.__version__,scipy.__version__)"  # 2.4.4 1.17.1
powershell -c "Get-ScheduledTask | ? { \$_.TaskName -like 'PL5_*' -or \$_.TaskName -like 'WB_*' } | % { \$_.TaskName + ' -> ' + (\$_.Actions.Execute) }"
```
