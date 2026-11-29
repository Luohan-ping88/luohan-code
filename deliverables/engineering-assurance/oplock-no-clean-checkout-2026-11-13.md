# PL5 操作禁令台账 · 2026-11-13（D 分支②：维持未提交 + 禁止干净检出）

> 触发：审核确认员 2026-11-13 09:51「先 D，然后接着做 B、C 和 E」
> 选定分支：**D-② 维持未提交 + 明令禁止 `git clean` / rollback / HEAD 干净检出，直到今晚 23:01 主链启动后**
> 未选 D-①（本地 commit）：⛔ 红线要求「不自动 commit」，当时未获批准，故未提交、未 push
> 生效：2026-11-13 09:51（GMT+8）｜**已于 14:08 解除**（解除条件 2 满足：客户 14:05「批准本地commit」）｜性质：操作禁令，不是代码改动

## 1. 为什么需要这条禁令（真源）

| 项 | 实测 |
|---|---|
| `src/core/models/enhanced_predictor.py:54` | 新增 `from src.core.models import model_probs_ledger as _mpl`，位于**模块顶层、try 之外**；前一个 `try/except ImportError` 在 L47–49 已闭合 |
| `git ls-tree -r --name-only HEAD \| grep model_probs_ledger` | **0** —— 被 import 的模块**未被 HEAD 跟踪** |
| `git status --porcelain -- src/core/models/model_probs_ledger.py` | `??`（23 个未跟踪 `.py` 之一） |
| `__pycache__/model_probs_ledger.cpython-312.pyc` | 09:01 已生成 ⇒ 当前工作树可导入，未触发 import 期崩溃 |
| `model_probs_ledger.py` AST 顶层 | 仅 docstring + 7 import + 6 赋值（唯一调用 `threading.Lock()`，纯内存）+ 7 函数定义；**无 import 期 IO**；写盘集中在 `record_model_probs()` L146–148，前置三重门 + `try/except` fail-open |
| `config/scheduler_config_v8.json:43` | `model_probs_ledger_enabled: true`（生产实际开启，会写 `logs/model_probs_ledger/*.jsonl`） |
| O-78 漂移探针 | `REAL_EXIT=2`，7 个生产路径 `.py` 未提交；当前 `PIPELINE_PID=None`、无主链在跑 |

**风险等级：中（条件性）**。正常从当前工作树由 L1 guard / L2 sentinel 拉起 → 模块存在 → 不触发；若以 HEAD/干净检出/`git clean`/rollback 启动 → `ImportError` → `enhanced_predictor` 导入失败 → **主链启动崩**。

| 条件 | 风险 |
|---|---|
| 23:01 前完成本地 commit（需明确批准） | **低** |
| 维持未提交 + 禁止一切干净检出/清理（本禁令） | **中**（可控，「高」分支被排除） |
| 维持未提交 + 发生 HEAD 回滚 / `git clean` / 干净检出 | **高**（启动崩） |

## 1.1 解除记录（2026-11-13 14:08，解除条件 2 满足）

> 审核确认员 14:05「批准本地commit」。已完成**本地** commit —— **未 push**（`git remote -v` 为空，仓库无远端）。

| 项 | 实测 |
|---|---|
| `1602a8b` | `fix(fusion/tests): 行号契约校准 + 测试隔离加固 + 实验框架代码入库` —— **40 文件**（23 A / 17 M），+4045 / −34 |
| `70cd6cb` | `docs: 代码级 Wiki（01-10）、深度分析报告与审计台账入库` —— **16 文件**（14 A / 2 M） |
| 关键模块入 HEAD | `git cat-file -e HEAD:<path>` 逐条 **IN_HEAD**：`model_probs_ledger`、`probability_calibration`、`evaluation/{lockbox,experiment_registry,exclusion_metrics,archive_dataset}`、`scripts/experiments/*.py` ×8、`tests/golden/test_fusion_determinism.py` |
| **干净检出实测（决定性）** | `git archive HEAD \| tar -x -C /tmp/pl5_clean_verify` → **1583 文件 / 34MB**；在该树内实测 5 组导入（含 `import src.core.models.enhanced_predictor`，即 L54 顶层硬 import 那条链）⇒ **ALL_IMPORT_OK=True，REAL_EXIT=0** |
| 提交后冒烟 | 6 文件定向集 **54 passed / exit 0** |
| 未提交残留 | 仅 `?? config/experiment_registry.json`（运行期实验注册表；缺失时 `load_registry()` 返回空，不触发 ImportError） |
| HEAD 内 10 个 `.pyc` | 全部位于 `results/architecture_audit_20260905/`，**提交前既有**，非本轮引入 |
| `.gitignore` 补强 | 新增 `scripts/experiments/__pycache__/`（`!scripts/experiments/**` 会覆盖全局 `__pycache__/` 规则，否则 6 个 pyc 会被误入库）与 `.pytest_tmp_*/`（一次 `--basetemp` 在仓库根留下 **4076 文件 / 24MB**）；未跟踪文件数 **4111 → 1** |

**风险等级：中（条件性） → 低**。「干净检出 / `git clean` / rollback 导致 `ImportError`」的触发条件**已从代码层消除**（有干净检出实测为证，不是推断）。剩余未提交项仅运行期状态（`models/*.json` 由日循环 `chore(models)` 自动入库、`config/experiment_registry.json`），均不影响导入。

## 2. 禁令清单（⛔ 生效期内绝对禁止｜**14:08 随解除条件 2 失效，保留作审计记录**）

> ⚠️ **补充（10:04 主理人抽核实测）**：`docs/code_wiki/09-detailed-analysis-report.md`（深度分析报告，08:25 成稿）同样是 `??` **未跟踪**文件，与 23 个 `.py` 一样无版本库副本，误删不可恢复 ⇒ **同受本禁令保护**。B 修订后为 29,301 B（修订前 27,452 B）。该文件在 git 中无索引条目，故 `git diff --numstat` 恒为空，比对须用 `git diff --no-index` 或文本快照。

| # | 禁止动作 | 后果 |
|---|---|---|
| 1 | `git clean`（含 `-fd` / `-fdx` / `-n` 之外的任何实执行） | 删除 23 个未跟踪 `.py`，含 `model_probs_ledger.py` ⇒ 顶层硬 import 失败 |
| 2 | `git reset --hard` / `git checkout -- .` / `git restore .` / `git stash` | 丢弃 2 个已跟踪改动 + 工作树新文件 ⇒ 同上 |
| 3 | 干净检出 / `git worktree add` 到新目录后从该目录启动主链 | 新目录无未跟踪模块 ⇒ 同上 |
| 4 | `git archive` / 从 HEAD 打包部署 / 任何「以 HEAD 为准还原工作树」的动作 | 同上 |
| 5 | 删除、移动、重命名 `src/core/models/model_probs_ledger.py` 或 `src/core/models/__pycache__/model_probs_ledger*.pyc` 之外的新增模块 | 同上 |
| 6 | 任何 `rollback_to_backup` / 归档回滚脚本作用于 `src/` 或 `config/` | 同上 |
| 7 | `git switch` / `git checkout <branch>` 切走再切回（可能清理未跟踪文件） | 同上 |

## 3. 生效期内**允许**的动作

- 只读：`git status` / `git diff` / `git log` / `git ls-tree` / `cat` / `grep` / `ast.parse`
- 编辑：修改或新增 `.py` / `.md` / 配置（B 的文档修订、C 的静态审计均在此列）
- 运行：定向 pytest、`py_compile`（`PYTHONPYCACHEPREFIX` 指向 `.tmp/`）、只读探针
- 自动化：22:45 常驻 `PL5_PreCycleAuditGate`、L1 guard 60s、L2 sentinel 5min、今晚 23:01 主链自愈拉起 —— **均不干预、不改门限**
- ⛔ 仍禁止：`push`（仓库无远端，且未获批准）；`backups/` 清理（未经确认）。~~commit~~ 已于 14:08 获批准并执行（见 §1.1）

## 4. 解除条件（满足其一）

1. 今晚 23:01 新周期主链**成功拉起**且日志确认 `model_probs_ledger` 导入成功（`PIPELINE_UP` + 无 `ImportError`）⇒ 本禁令自动失效，写入当日 memory。
2. 23:01 前审核确认员**明确批准本地 commit** ⇒ 完成 commit 后风险降为低，本禁令失效（须记录 commit hash）。**✅ 已于 14:08 满足（`1602a8b` + `70cd6cb`）**
3. 审核确认员明确下令撤销禁令。

## 5. 误执行恢复路径

⛔ 这 23 个文件**没有版本库副本**，误删后无法用 `git` 恢复：
1. 立即停止任何启动动作，不要再拉起主链；
2. 从 `backups/` / 会话产物 / 编辑器本地历史找回 `model_probs_ledger.py`（最小必需）；
3. 或立即补 `commit` 将实施批次入库（需批准）；
4. 恢复后复核 `ast.parse` + 顶层 import 成功，再允许 23:01 启动。

## 6. 证据索引

| 证据 | 路径 |
|---|---|
| 生产改动 diff | `git diff -- src/core/models/enhanced_predictor.py tests/conftest.py`（+39 / +6） |
| 新增模块 | `src/core/models/model_probs_ledger.py`、`src/core/models/probability_calibration.py`、`src/core/evaluation/{lockbox,experiment_registry,exclusion_metrics,archive_dataset}.py`、`scripts/experiments/*.py`、`tests/unit/*`、`tests/golden/*` |
| 配置开关 | `config/scheduler_config_v8.json:43-44`；单源消费 `src/core/config_effective.py:165-166` → `enhanced_predictor.py:2293`/`:3495` |
| 风险复核 | QA 补充附页（09:39–09:46）+ 主理人重测（09:45:56） |
| 被审阅报告 | `docs/code_wiki/09-detailed-analysis-report.md`（08:25:03 静态快照；`??` 未跟踪；B 修订后 29,301 B / 8 处口径修订） |
| 未跟踪总量 | `git status --porcelain -- '*.py'` = 25（2 已跟踪改动 + 23 未跟踪）；另有 `?? docs/code_wiki/09-detailed-analysis-report.md` |

> 本台账只登记操作约束，**未改任何生产代码、配置、门限，未 commit/push**。监护仍交回三层自愈。

## 7. 22:45 门前必办（C 审计新发现 → 客户批准「选项 3」→ **已修复并复检通过**）

### 7.1 O-37 钉行号未同步（已闭环）

| 阶段 | 证据 |
|---|---|
| 发现（10:09，主理人实跑） | `tests/unit/test_o37_logger_namespace.py:81-82` 仍钉 `146/149`，而当前工作树 `src/core/models/enhanced_predictor.py` 的模块级 logger 在 **147/150**（HEAD 为 146/149）。同文件 L74 注释已写 147/150、L75-80 记录了 143/146→149/152→147/150→146/149 的历次同步史 ⇒ L54 净增 1 行 import 后属**漏同步的半成品**。实跑 ⇒ **2 failed / 7 passed / REAL_EXIT=1**，失败项 `test_no_drift` + `test_exemptions_are_live`，stale=`[(...,146,...),(...,149,...)]`。`scripts/daily_check.py:790` 与 `scripts/pre_cycle_deep_audit.py:681` 跑全量 pytest、`pre_cycle_deep_audit.py:354,370` 把 `pytest_fail` 判 **PROBLEM** ⇒ **今晚 22:45 GATE_BLOCK（爆炸半径≈23h）** |
| 修复（F1，10:25 落盘） | 只改两个整数 `146→147`、`149→150`；`git diff --numstat` = **`2 2`**（无增删行） |
| 复检（工程师 + 主理人独立复跑） | **9 passed / 0 failed / REAL_EXIT=0**；`test_no_drift` 与 `test_exemptions_are_live` 均 PASSED；L81-82 原文经 `sed` 逐字确认 = `147` / `150` |

### 7.2 「选项 3」全部五处修复（客户已批准，10:25–10:28 落盘）

| 项 | 文件:行 | 变更 | 主理人独立复核（非采信自检） |
|---|---|---|---|
| F1 | `tests/unit/test_o37_logger_namespace.py:81-82` | `146/149` → `147/150` | 实跑 **9 passed / REAL_EXIT=0**；`numstat` = `2 2` |
| F2 | `docs/code_wiki/09-detailed-analysis-report.md:612` | 锁述改为「**已释放，文件不存在；以 `audit_gate_lock.py status` 的 `lock_exists=False` 为证**」 | 体积 29,301→**29,385 B**（+84）；同行 3 路径与数值原样，L612 逐字确认 |
| F3 | `src/core/models/model_probs_ledger.py:1-14` | docstring「旁路，只写不读；生产开关已开启」+ `=true（2026-11-13 起）`；`is_enabled()` 逻辑零改动 | docstring 原文确认；`ast.parse` OK |
| F4 | `tests/conftest.py:50-55` | `os.environ.setdefault` → 强设 `os.environ[...]`（`PL5_MODEL_PROBS_LEDGER=0` + `_DIR` 指向 `tempfile.mkdtemp()`） | 强设 3 行在位；`MODEL_PROBS_LEDGER.*setdefault` 残留 **0** |
| F5 | `tests/conftest.py` `ISOLATION_TARGET_MODULES`（AnnAssign L349–L470） | 追加 6 模块：`lockbox`/`experiment_registry`/`exclusion_metrics`/`archive_dataset`/`model_probs_ledger`/`probability_calibration` | ⚠ **带保留通过**：登记**已落位**（AST 52 元素 / 51 唯一，新增 6 条全唯一），但**有效度仅 1/6** —— 只有 `model_probs_ledger.DEFAULT_DIR` 真被重定向（`logs/` 命中生产根 + `_DIR` 后缀）。根因与遗留见 7.3 P1/P2。注释已改为逐模块事实描述（L461–472） |

**整体回归（主理人实跑，退出码直取）**

| 命令 | 结果 |
|---|---|
| `pytest tests/unit/test_o37_logger_namespace.py -q -p no:cacheprovider` | **9 passed / REAL_EXIT=0** |
| `pytest tests/unit/test_production_write_isolation.py -q -p no:cacheprovider`（带 `CODEBUDDY_SAFE_DELETE_BULK_THRESHOLD=100000`） | **66 passed / REAL_EXIT=0**，`collected 66 items`，O-8 哨兵「硬失败项 0 / 共享写槽追加 0 / 观察 0」 |
| 10 文件定向集（上两文件 + `test_{calibration_cv,exclusion_metrics,experiment_registry,lockbox,model_probs_ledger,probability_calibration,model_probs_shadow,prospective_lockbox}.py`） | **116 passed / REAL_EXIT=0** |
| `ast.parse` × 4（o37 / conftest / model_probs_ledger / enhanced_predictor） | **4/4 OK** |
| `git diff --numstat` 四文件 | `test_o37` **5 2**（含 P3 记账注释）｜ `conftest` **24 0**（含 7.3 P2 注释真实化）｜ `enhanced_predictor` **39 0**（与基线同） ｜ `scheduler_config_v8.json` **3 1**（与基线同，零新增） |
| 注释收口后复跑（10:56） | O-37 **9 passed / REAL_EXIT=0**；总闸 **66 passed / REAL_EXIT=0** / O-8 硬失败 0；`ast.parse` conftest + o37 均 OK |
| `logs/model_probs_ledger/` | **目录不存在**（比「0 文件」更干净） |
| 未跟踪 `.py` | **14 个**，与修复前逐条一致（F1 文件由 `??` 转 `M`，无计划外新增/删除） |

### 7.3 终验发现（QA 换角度复检 + 主理人独立坐实；除 P3 外**只登记不改**）

| 编号 | severity | 项 | 证据（主理人已独立复核，非采信 QA） | 处置 |
|---|---|---|---|---|
| **P1** | **中** | **F5 对 `config/experiment_registry.json` 无牙——而这正是 F5 注释自己点名的目标** | **三层失配（第三层为主理人 11:0x 新证，决定修法）**：①`tests/conftest.py:543-546 _is_write_path_attr()` 只认 `ISOLATION_PATH_SUFFIXES`（L496 = `("_PATH","_DIR","_FILE")`），而 `DEFAULT_REGISTRY` 不命中；②`production_roots()`（L532-540）= `(LOGS_DIR, MODELS_DIR, DATA_DIR, ROOT/"health")`，**不含 `config/`**；③**即便前两道门都放开也无效**——`load_registry` / `append_experiment` 的 `path` 默认值在 **def 期绑定**，实测 `load_registry.__defaults__[0] is DEFAULT_REGISTRY` → `True`；把模块属性改成沙箱路径后，`__defaults__[0]` **仍为 `F:\PL5\config\experiment_registry.json`** ⇒ 反射 patch 天然打不进去（同 MEMORY §L「定义期绑死」缺陷族）。而 `SENTINEL_WATCH_ROOTS`（L949）= `("logs","models","data","health","config")` **含 config** ⇒ 一旦有用例不带 `path=` 调 `append_experiment()`，即写 `config/experiment_registry.json` → O-8 硬失败 → pytest 非 0 → **22:45 GATE_BLOCK**。**当前零暴露（已逐点核实）**：`DEFAULT_REGISTRY` 全仓消费者只有 `experiment_registry.py:34/69` 的两个默认形参与 `scripts/experiments/register_experiment.py:25/45`（CLI 默认），**测试零引用**；`append_experiment` 的 4 个调用点全部显式传 path（`tests/unit/test_experiment_registry.py:28/37/39`、`register_experiment.py:59`） | ⛔ **未修**。⛔ **原「窄表」方案已证伪**：只加一张 conftest 定点重定向表**不会生效**（第三层挡死），做了就是第二个假修复。见下方 **P1-R** |
| **P1-R** | — | **可执行修法（须单独立专项，2 文件 3 点同改）** | ①`src/core/evaluation/experiment_registry.py:34/69`：形参改 `path: str \| Path \| None = None`，函数体首行 `path = Path(path) if path is not None else DEFAULT_REGISTRY` ⇒ 转为**调用期解析**；②`tests/conftest.py`：`production_roots()` 增 `config/` **或**（更窄）加一张定点放行表；③补一条**有牙断言**（patch 后 `DEFAULT_REGISTRY` 解析值必须在沙箱内、且不带 path 调用后生产文件 mtime/md5 不变）——现有 `test_module_isolation_redirects_write_constants` 只遍历 `applied.items()`，抓不到「登记了但没生效」（P5） | ①改的是**未跟踪的 M1-06 在飞模块**，须与其批次一起评审；②`production_roots()` 增 `config/` 会连带重定向一批 `*_CONFIG_PATH`（`self_learn_health._CONFIG_PATH` 已在豁免表，说明这不是空改动）⇒ **爆炸半径须先量化**；③建议**不在 22:45 门前改**，列为下一批次首项 |
| **P2** | 低 | 6 条新增中 **5 条是装饰性登记**（有效度 1/6） | 逐模块实测常量：`lockbox` 仅 `DEFAULT_LOCKBOX_DIR`（`experiments/` 不在生产根）+ **全模块零写函数**（`_read_json`/`load_lockbox`/`load_latest_lockbox`/`lockbox_periods`/`is_locked`/`assert_unlocked` 全只读）；`exclusion_metrics`/`archive_dataset`/`probability_calibration` **无任何路径常量**；真正有写默认值的只有 `experiment_registry`（无牙，见 P1）与 `model_probs_ledger`（有牙） | ✅ **已修（仅注释）**：`tests/conftest.py:461-478` 改为逐模块事实描述 + 「登记以备将来」+ ⛔⛔ 第三层「conftest 内无解」，不再声称防住两个实际防不住的文件 |
| **P3** | 低 | F1 记账链未跟上（该文件「每次位移都留痕」惯例断链） | `test_o37_logger_namespace.py:79-80` 原末条为「147/150 → 146/149：2026-11-08」，本次回到 147/150 **未留痕**；读者按注释会以为现值是 146/149——**这正是这个锁反复假红的成因** | ✅ **已修**：L81-83 追加「146/149 → 147/150：2026-11-13 M1-06 在 L54 净增 1 行」+ ⛔ 标注本次即 22:45 门假红那一例 |
| **P4** | 极低 | `src/core/models/enhanced_predictor.py:3490` 调用点注释仍写「（default-off，只写不读）」 | 严格讲「代码层默认 False」没错、与 F3 修好的 docstring 不矛盾，但与「生产配置已开启」并列时易误读 | ⛔ 未修（**生产主路径**，超出授权，须单独批准） |
| **P5** | 信息 | 盲区成因：测试结构无法发现「清单加了但无效」 | 既有 `test_module_isolation_redirects_write_constants` 只遍历 `applied.items()` 断言（`tests/unit/test_production_write_isolation.py:151`），**`applied` 不含的模块根本不进断言**；参数化用例 `test_isolation_target_module_importable` 又因 `DEFAULT_REGISTRY` 不命中后缀而跳过 | 只记录。⇒ 这类「加了但没生效」的登记，现有测试**原理上抓不到**，须靠人工 AST 复核 |
| 既存 | 低 | `ISOLATION_TARGET_MODULES` 重复条目 | `src.core.adaptive.super_learning` 在 `tests/conftest.py:379` 与 `:438`；HEAD 即 `46 元素 / 45 唯一`，工作区 `52 / 51`，两行均在 F5 新增块外 | 未改。重定向幂等 ⇒ 功能无害，仅该模块被参数化跑两次 |

> ⚠ **hunk 头口径说明**（非冲突）：`git diff -U0` 显示 `@@ -454,0 +461,18 @@`（零上下文）；QA 用默认 3 行上下文得 `@@ -452,6 +458,15 @@`。**同一块**，仅 git 取上下文行不同。

**终态判定（主理人 + QA 双轨独立复检）**：**4 项明确通过（F1/F2/F3/F4，均有「牙齿」证据）＋ 1 项带保留通过（F5：落位真实但有效度 1/6，遗留 P1）** ⇒ 整批记为「**已修复并复检通过（F5 带保留）**」。⛔ 不建议为此再开一轮：P1 当前零暴露、不构成 22:45 门禁风险；P2/P3 已就地在注释层收口。

**仍未修（结构性问题，需独立设计决策，不在「选项 3」范围）**：①`src/core/config_effective.py:165-166` 把 `prediction_enhancements` 在 `_merge_section` 循环**之外**单独赋值 ⇒ 单源强制取 scheduler 且**绕过双源冲突检测**；②7.3 P1（`config/` 受哨兵监视却不可重定向）；③7.3 P4（生产主路径注释口径）。

**今晚启动前仍须**（未变）：23:01 启动风险维持**中（条件性）**——`src/core/models/model_probs_ledger.py` 等 14 个 `.py` 仍未纳入版本控制，而 `enhanced_predictor.py:54` 是**顶层 try 之外的硬 import**，干净检出/回滚会 `ImportError` 拖垮整链。`__pycache__` 已生成证明当前工作树可导入，但**结构性风险未消除**。D 禁令继续 ACTIVE。

> ⛔ 本节 7.1–7.2 的修复，以及 7.3 中 **P2（注释真实化）/ P3（记账留痕）** 两处就地收口，均落在客户「批准 3」授权内——P2/P3 属被批修复项**自身的口径与记账**，不是新增范围。7.3 的 **P1 / P4 / P5** 与「仍未修」项**只登记未执行**。全程未 commit / 未 push、未改生产 `.py`、未改门限、未执行任何 rollback。

## 7.4 收尾（客户拍板 → 按 A「只登记不动」关闭，2026-11-13 11:0x）

| 项 | 结论 |
|---|---|
| 决策 | 按 A 执行：**不在 22:45 门前改动隔离判定基准**（`production_roots()` / `ISOLATION_PATH_SUFFIXES` / 生产模块一律不动） |
| 收尾时取得的新决定性证据 | P1 **第三层根因 = def 期绑死**：实测 `load_registry.__defaults__[0] is DEFAULT_REGISTRY` → `True`；把模块属性改为沙箱路径后，`__defaults__[0]` **仍为 `F:\PL5\config\experiment_registry.json`** ⇒ 反射 patch 天然打不进去。**据此否定**先前提出的「conftest 定点窄表」方案（原 B）：那只会在原假修复上叠第二个假修复 |
| 修法收敛 | 唯一可行 = **P1-R**（2 文件 3 点：模块改调用期解析 + 门禁侧定点放行 + 补有牙断言）。列为**下一批次首项**，须与 M1-06 批次一起评审 |
| 就地收口 | `tests/conftest.py:461-478` 注释补入第三层与「⛔ 勿在此加一条 ISOLATION_TARGET_MODULES 就以为修好了」；`tests/unit/test_o37_logger_namespace.py:81-83` 补位移记账 |
| 收口后复检 | 总闸 **66 passed / REAL_EXIT=0** / `collected 66 items` / O-8「硬失败 0·追加 0·观察 0」；`ast.parse` conftest + o37 均 OK |
| 最终 diff（对 HEAD） | `conftest.py` **30 0**（全为注释 + F4 强设 + F5 六条登记）｜`test_o37…py` **5 2**（F1 两整数 + P3 三行记账）｜`enhanced_predictor.py` **39 0**（与基线同，未动）｜`scheduler_config_v8.json` **3 1**（与基线同，未动） |
| 未跟踪 `.py` | **14 个**，与基线逐条一致；`src/core/evaluation/{experiment_registry,lockbox}.py` 仍为 `??` **未被修改** |
| 风险等级 | 23:01 启动风险 **中（条件性）**，未变：14 个未跟踪 `.py` + `enhanced_predictor.py:54` 顶层 try 外硬 import；降「低」仍须批准本地 commit。D 禁令 **ACTIVE** |

> 本节无新增代码改动（仅注释），无 commit / push / rollback，未触碰生产模块。

## 7.5 今晚启动前的**真实阻断项**（11:43 全量 pytest 捕获 → 已修复 → 全量复验通过）

> 背景：客户问「没动，今晚启动是否能如期安全」。回答必须先跑审计门同款**全量** pytest，不能凭「没动」推断。

| 项 | 内容 |
|---|---|
| 首次全量（11:19–11:43） | `pytest tests --tb=no -q` ⇒ **1 failed, 3216 passed, 4 skipped, 1431.15s / REAL_EXIT=1** |
| 失败用例 | `tests/test_fusion_arbitration.py::test_ledger_mutation_source_lines_point_at_real_code`：四类采集锚点全部报「行号已漂移」，例 `[regret] enhanced_predictor.py:2504 不含 needle='[dynamic_weights] 应用 regret 权重'`，该行实际为 `self._note_weight_mutation("regret", _w_before_regret, rw)` |
| 根因 | M1-06 在 `enhanced_predictor.py:54` 净增 1 行 import（`git diff -U0` hunk `@@ -53,0 +54 @@`）⇒ L54 之后**所有行 +1**。`src/core/fusion/ledger.py: MUTATION_SOURCE_LINES` 仍钉旧值 `2504/2523/2555/2585`，而该组旧值现在恰好落在**调用行**上（调用行 ↔ 日志行本就差 1：新 2504↔2505 / 2523↔2524 / 2555↔2556 / 2585↔2586） |
| 为何会 GATE_BLOCK | `pytest_fail → PROBLEM`（`pre_cycle_deep_audit.py:354`）→ RVR 复检=**重跑全量**（1431s < 1900s 预算 ⇒ 必完成且必再失败）→ 无自动修复器 ⇒ **BLOCK** ⇒ guard/sentinel 整日不放行（≈23h） |
| 为何此前没人发现 | `tests/test_fusion_arbitration.py` **不在** `PYTEST_CRITICAL_FILES`（`daily_check.py:233-251`）关键子集内 ⇒ **子集硬门绿 ≠ 全量绿**；只有全量门能抓 |
| 修复（零逻辑） | ①`src/core/fusion/ledger.py:63-67` 四个值 → **2505 / 2524 / 2556 / 2586**；②同步两类行号注释（L10-11/15/18/61/78/186-188），并在 L61 追加「2026-11-13 再校准」；③`tests/test_fusion_arbitration.py:559` 由写死 `endswith(":2504")` 改为 `== MUTATION_SOURCE_LINES["regret"]`（**消除第二份硬编码真源**，行号数值仍由自校验用例守）；④L574 docstring 追加本次漂移记录 |
| 复检（逐级） | 独立复算 4/4 锚点命中真实日志行 ⇒ `ALL_OK True`；`test_fusion_arbitration.py` **24 passed**；O-37 **9 passed**；总闸 **66 passed / O-8 硬失败 0**；`ast.parse` 4/4 OK |
| **全量复验（11:57–12:09）** | `pytest tests --tb=no -q` ⇒ **3217 passed, 4 skipped, 0 failed, 1427.89s / REAL_EXIT=0** ✅ |
| 最终 diff | `src/core/fusion/ledger.py` **13 12**（4 值 + 注释）｜`tests/test_fusion_arbitration.py` **6 1**｜`conftest.py` **30 0**｜`test_o37…py` **5 2**｜`enhanced_predictor.py` **39 0**（未动） |
| 归属 | **与 F1–F5 无关**（那 39 行在 3486+，不移动 2504）。属 M1-06 批次遗留的**同类钉行号漂移** = O-37 同族第二例 |

### 7.6 P6（客户批准「修复」→ 已修 15 处）：⛔ 不是「+1 位移」，而是**长期累积漂移**

⛔ **先纠正 12:0x 的初判（错判留痕）**：上一版 §7.6 写「L54 的 +1 使这 30 处引用**整体偏 1 行**」——**该判断错误**。逐条做语义定位后实测：漂移量 **4～834 行不等**，绝大多数在 M1-06 之前就已失维（如 `3955-3961` 实为 `4789-4792`，偏 834；`2406` 实为 `2503`，偏 97）。**若按「>54 统一 +1」机械平移，会把「已知错误」批量改成「未知错误」**——这是本批最重要的方法论教训：*行号引用的修复必须做语义定位，不能做位移推算*。

**先决排查（决定改动面）**：`grep -rn "CALL_SITE\|guard_line\|freshness_line\|read_point\|define_at\|set_at" tests/` ⇒ **0 命中**，即这些 evidence 字符串**无任何测试断言**；`call_site` 仅在 `weight_arbiter.py:532/670/683` 被写入台账，**无代码回读解析** ⇒ 改动为零逻辑、零判定影响。

**本次修复（15 处 / 8 文件 / `git diff --numstat` 全部 N:N，零增删行）**

| # | 位置 | 旧 → 新（工作树坐标） | 依据（新行号实际内容，已独立校验） |
|---|---|---|---|
| 1 | `fusion/artifact_registry.py:108` | `:2406` → `:2503` | `self.weights = rw`（regret `load_weights(apply=True)` 写回） |
| 2 | 同上（同句裸引用） | `_get_dynamic_weights(:4146)` → `(:4664)` | `def _get_dynamic_weights(` |
| 3 | `fusion/weight_arbiter.py:50` | `3325-3332` → `3537-3544` | `"weights_used": {` … `},`（3545 起已是 `temperature`） |
| 4 | `fusion/weight_arbiter.py:92` | `:3006` → `:4569` | `dec = _core_resolve(ctx, cfg)`（真正的融合点调用行，非 import 行） |
| 5 | `fusion/weight_arbiter.py:697,704` | `:4027` → `:4257` | `self._strategy_weights = np.array(resolved, dtype=float) / s` |
| 6 | `fusion/weight_arbiter.py:742` | `4145-4147` → `4729` | `[self.weights.get(m, 0.25) for m in model_names]`（`_get_dynamic_weights` 内唯一读点） |
| 7 | `fusion/weight_arbiter.py:743` | `:4081` → `:1161` | `self.weights = self._coerce_contract_weights(self._mc.model_weights())` |
| 8 | `fusion/weight_arbiter.py:860` | `:2448` → `:2450` | `def _is_evidence_fresh(rel_path, max_age_hours=48.0)` |
| 9 | `fusion/window_winners_fusion.py:377` | `1017/1021` → `1168/1186` | `self._strategy_weights = None` / `self.feature_selection_method = None` |
| 10 | `fusion/window_winners_fusion.py:379` | `:3766` → `:4291` | else 分支 `self._strategy_weights = None`（不打「已应用」日志） |
| 11 | `fusion/window_winners_fusion.py:382` | `:3761` → `:4249` | `order = ["stacking", "hmm", "copula", "bsts", "mamba", "itransformer"]` |
| 12 | `models/base_model.py:8` | `:955` → `:1106` | `_CONTRACT_6 = ("stacking", …)` |
| 13 | `models/base_model.py:39` | `:955` → `:1106` | 同上 |
| 14 | `scripts/omission_pool_gate_eval.py:86` | `:706` → `:710` | `def predict_proba_position(self, pos, x)` |
| 15 | `scripts/prediction_quality_audit.py:134` | `3955-3961` → `4789-4792` | `temperature = 0.5 + 1.5 * entropy` + `np.clip(..., 0.5, 2.0)` |
| 16 | `strategy_evaluator.py:852` | `:2835` → `:4336` | `weights = np.asarray(model_weights, dtype=float)`（传 dict 才抛 TypeError） |
| 17 | `tests/unit/test_o98_shadow_backtest_contract.py:5` | `:2835` → `:4336` | 同上 |

**⛔ 未改（6 处，语义无法从代码反推，改=制造新错误）**

| 位置 | 现值 | 为何不改 |
|---|---|---|
| `weight_arbiter.py:717,726` | `guard: :3019-3025` | 3019-3025 是 O-23 COPULA-RAMP 的 `logger.debug` 块，与「RL 不可用 guard」无关；全仓无 `RL_NOT_AVAILABLE` 的 guard 实现，真目标不可确定 |
| `weight_arbiter.py:732` | `reader: :3027` | 3027-3028 是 O-23 `probe skipped` 留痕，非 RL 权重读点 |
| `weight_arbiter.py:859` | `guard_line: :2443` | 2444 是 `return _p`（human_correction），与 applied_strategy 的 A/B guard 无对应 |
| `observability/oc_decision.py:113` | `:2330+ 第 4 步` | HEAD 2330 是 `_phase2_ab_active` 的 `json.loads`；全仓无「第 4 步」标记，真目标不可确定 |

**⛔ 未改（8 处，历史锚点/快照——改了就是篡改历史）**：`weight_arbiter.py:3`「**原**四选一 `if/elif` `:3006`」（`enhanced_predictor.py:4285` 同款「原 `:3006-3034`」亦属此类）｜`scripts/validate_wan_entropy_fix_20260819.py:15/71`（2026-08-19 一次性验证脚本）｜`config/holiday_program_20261001.json:145/148`（2026-10-01 假日程序快照）。

**验证**

| 项 | 结果 |
|---|---|
| 语义校验（不信位移推算，逐行断言） | 16/16 命中；其中 #3 首版误写 `3537-3549`，实测 `3549` 已是 `temperature` 注释 ⇒ 修正为 `3537-3544` 后 `RANGE_OK True` |
| 语法 | 8 文件 `ast.parse` 全 OK |
| 定向回归 | `test_o98` + `test_fusion_arbitration` + O-37 + 总闸 ⇒ **108 passed / REAL_EXIT=0**（13.54s） |
| diff 面 | 8 文件 numstat 全为 N:N（1:1 / 2:2 / 3:3 / 7:7）；`enhanced_predictor.py` 仍 **39 0**（未动） |
| 全量复验 | 见 §7.7 |

**⛔ 本轮主动划界未改：P7（低）——裸 `:NNNN` 同文件引用**

「带文件名」的 34 处已全部处置完毕。但 `weight_arbiter.py` 模块 docstring 与常量注释里还有一批**裸行号**（如 `:3008`/`:3034`/`:4166`/`:4170`/`4159-4164`/`2405:2422:2452:2481`/`2434-2457`），上下文可推断指 `enhanced_predictor.py`。它们同样失维，已定位真目标（`np.maximum(...,0.02)` = **4749**、`_prev_weights` 写 **4753** / 读 **4742-4743**、采集点 = **2504/2523/2555/2584**、applied 区间 ≈ **2538-2560**）。

**不并入本轮的三条理由**：①原 P6 定义就是「`enhanced_predictor.py:NNNN` 带文件名形式」，裸引用是另一类问题；②裸 `:NNNN` **无法用 grep 全仓安全枚举**（`:3008` 在任何文件都可能是别的含义），机械替换必然误伤；③距 22:45 门不足 10 小时，不再扩大改动面。⇒ 登记为 P7，须单独立批 + 逐条人工确认。

> ⛔ 本节改动仅为证据串/注释文本，**零逻辑、零门限、零配置**；未 commit / 未 push。已登记「未改 6 处」为遗留项，须原作者语义确认后再动。

### 7.7 P6 全量复验（12:16–12:39）

| 项 | 实测 |
|---|---|
| 命令（与审计门同款） | `venv/Scripts/python.exe -m pytest tests --tb=short -q` |
| 结果 | **3217 passed, 4 skipped, 0 failed, 3617 warnings, 1409.67s (23m29s) / REAL_EXIT=0** ✅ |
| 与 §7.5 对比 | 上一轮 3217 passed / 4 skipped / 0 failed / 1427.89s ⇒ **逐项相同，零回归** |
| 最慢项 | `test_power_curve_monotone_and_mde_within_analytic_band` 36.76s、`test_memory_usage_stability` 35.82s、`test_complete_prediction_pipeline` 32.94s（均性能/集成类，与本次改动无关） |
| 门预算 | pytest 单项 1409.67s ≪ `pre_cycle_deep_audit.py:681` 的 1900s 预算 ⇒ **今晚 P3 阶段不会被判 DEGRADED/超时** |

**结论**：P6 的 17 处行号校准为**纯文本改动、零逻辑影响**，全量门禁与改动前完全等价。今晚 22:45 的 `pytest_fail → PROBLEM → GATE_BLOCK` 通道**已无已知触发点**（§7.5 的融合仲裁失败已修，本轮未引入新失败）。

### 7.8 客户侧复检结果采纳（2026-11-13 13:12–13:40，主理人独立复核）

外部复检报告给出「未发现代码回归」的结论。逐条复核后：**结论成立，但其中两处口径需纠正、一处严重性被低估**。

#### 7.8.1 采纳（我独立实跑确认）

| 项 | 我的实测 | 判定 |
|---|---|---|
| 状态注册表 | `python -m src.core.state_registry --check --strict` → `total=45 ok=45 missing=0 stale=0 writer_only=0 multi_writer=0 layer_missing=0`，**exit 0** | ✅ |
| 新增 2 条注册项 | YAML 解析 45 条、**无重名**；`lockbox` / `lockbox_prospective` 均 `mode=observation`、`atomic=true`、`max_age_days=3650`；`check_registry` 只把 `owner` 当**字符串**（`state_registry.py:78`）、**不做动态导入**，`mode` 不参与判定 ⇒ **无运行期依赖** | ✅ 安全 |
| 有效配置 | `resolved.prediction_enhancements.model_probs_ledger_enabled=True`；`config_hash=f58c816913a60341`；conflicts **3**（`signal_gate.enabled`、`signal_gate.threshold_grid`、`horizon_drift.enabled`）/ warnings **4**（均为 `auto_apply=false` 观测态）——全为既有 | ✅ |
| 最近日循环 | `logs/workflow_state.json`：`cycle_date=2026-11-12`、`tasks=26`、`Counter({'completed':26})`、非成功项 `[]` | ✅ 26/26 |
| 系统健康 | `models/system_health.json`：`overall=degraded`、`components.alerts.active=3`、`by_severity={warning:3}`、`pipeline.last_run_success=true` ⇒ degraded 仅由 3 条 warning 引起 | ✅ |
| ruff 2 项 | `venv/Scripts/ruff.exe check scripts/omission_pool_gate_eval.py` = **2 errors**（`VERDICT_BELOW` 未使用、`baseline` 未使用），HEAD 既有 | ✅ 归因正确 |

#### 7.8.2 口径纠正（两处，影响风险判断）

| # | 报告口径 | 实测 | 影响 |
|---|---|---|---|
| ① | 「全量单测，收集 **2849**」 | `pytest tests/unit --collect-only` = **2849**；而审计门跑的是 `pytest tests` = **3221**（多 **372** 项：`tests/` 根目录 **349** + `e2e`/`integration`/`performance` 等 **23**）。⇒ 报告的「全量」实为 **`tests/unit`**，**未覆盖根目录 349 项** | 报告的 4 failed 结论只在 `tests/unit` 内成立；我已按门禁口径重跑全量，见 7.8.4 |
| ② | 「未跟踪 `.py` 14 个」 | `git status --porcelain` 会**把目录折叠成一行**；`git status --porcelain -uall` 展开 = **35 个**：`scripts/experiments/` **8** + `src`/`tests` 生产/测试代码 **15** + `.pytest_tmp_recheck_20261113/` **12**（测试残留） | 「14」是折叠计数，**低估 21 个**；且其中 **8 个 `scripts/experiments/*.py` 被 4 个测试文件直接 import**（`test_calibration_cv.py:8-9`、`test_model_probs_shadow.py:10`、`test_prospective_lockbox.py:10-11`）⇒ 干净检出**连测试都收集不了** |

⚠️ ②**不是新风险**：这些文件**从未进过 HEAD**，风险一直存在；`.gitignore` 的 `!scripts/experiments/` 反忽略只是把它**揭露为可见**（`git check-ignore` 现由 `!` 规则命中，`git status` 显示 `?? scripts/experiments/`）。结论方向不变：**要真正降风险仍须 commit**（未获批准，D 禁令继续 ACTIVE）。

#### 7.8.3 `u6` 内存门控：严重性**上调**（报告低估）

报告称 4 failed 是「低内存环境门控导致的测试脆弱性」。实测：

- 本机 `psutil.virtual_memory().available` = **407 MB**，阈值 `_RETRAIN_CACHE_MIN_AVAIL_MB` = **400 MB** ⇒ **余量仅 1.7%**，靠 7MB 决胜负。
- 22:45 审计本身吃内存（系统为此专设 21:55 `PL5_PreLaunch_FreeMemory`）⇒ 这**不是偶发脆弱，是会随机触发的门禁地雷**。
- 三变体对照（`.tmp/` 内，均已 gitignore）：

| 变体 | 内存门控 | 测试侧修复 | 结果 |
|---|---|---|---|
| A | 开（407 > 400） | 无 | **7 passed** |
| B | **强制关死**（插件置 1e9） | **有** | **7 passed** ✅ |
| C | **强制关死** | **无** | **4 failed, 3 passed** ❌ |

C **精确复现**报告的 4 failed ⇒ 归因正确、修复**承重**（不是装饰）。修复本身合规：`_retrain_cache_enabled()` 在**调用期**按名读模块全局（`strategy_evaluator.py:114`），`monkeypatch.setattr` 有效且 **teardown 自动回滚**；仅在测试进程内生效，**未改生产常量**；`test_kill_switch_disables_cache` 走 `PL5_RETRAIN_CACHE=0` 短路，不受影响；全仓仅此一处引用该常量。

#### 7.8.4 门禁口径全量复验（决定性）

| 项 | 实测 |
|---|---|
| 命令（与 `pre_cycle_deep_audit.py:681` 同款） | `venv/Scripts/python.exe -m pytest tests --tb=short -q` |
| 结果 | **3217 passed, 4 skipped, 0 failed, 3617 warnings, 1238.88s (20m38s) / REAL_EXIT=0** ✅ |
| 与 §7.7 对比 | 3217/4/0 **逐项相同** ⇒ `u6` 测试侧修复**零回归**，且更快（1238.88s vs 1409.67s） |
| 门预算 | 1238.88s ≪ 1900s ⇒ 今晚 P3 不会被判超时/DEGRADED |

#### 7.8.5 新增登记（只登记不改）

| 项 | 证据 | 判定 |
|---|---|---|
| `.pytest_tmp_recheck_20261113/` 仓库根残留 | **24 MB / 12 个 `.py`**、`mtime=2026-11-13 13:06:20`、**未被 `.gitignore` 覆盖**（`git check-ignore` 无输出）；由 `pytest --basetemp` 显式指定后遗留。`pytest.ini:7 testpaths=tests` ⇒ **不进收集、不影响门禁** | **低（洁净度）**。建议 `.gitignore` 增 `.pytest_tmp_*` 一行；⛔ 22:45 前不动，未执行 |
| `omission_pool_gate_eval.py` ruff 2 项 | `ruff 0.16.0` 实测 2 errors，HEAD 既有 | **低**。ruff **不在门禁链路**（`git remote -v` 为空 ⇒ `.github/workflows/ci-cd.yml` 永不执行），22:45 前不动，登记待后续批次 |
| `tests/test.log` 被截断 | `pytest.ini:65 log_file`，每次 pytest 重写；被 `.gitignore:52 *.log` 忽略 | 无害，每次复跑必然现象 |

> ⛔ 本节 7.8.1 全为**只读复核**；7.8.3 的测试侧修复由外部复检方落盘，我只验证未改动；7.8.5 仅登记。全程未 commit / 未 push / 未改门限 / 未改生产逻辑。
