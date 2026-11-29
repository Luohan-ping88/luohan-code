# PL5 自监督预训练 · 运行时状态收口报告（2026-11-07）

**触发**：客户 08:13 拍板「完整收口完善」，并要求核查「自监督学习和预训练只是一个模块还是实际在运行，到底有没有对主模型训练提供可行的技术支持」。
**取证时间**：2026-11-07 08:14–08:2x（本机本地时间，主链 02:20:26 已收官、空载窗口）。
**真源**：`F:\PL5` / 分支 `fix/dtz-stage1-nonhotpath` / HEAD `31779f6` / `git remote -v` 空。
**版本**：**v1.4** —— v1.1 经独立只读复核（AST + tokenize 双判定）定稿；v1.2 更正「只跑过一次」（§1.1）；v1.3 补动作分层表与血缘提示（§1.2）；**v1.4 应客户 09:09 纠偏，在 §8 措辞纪律补入「长期结构 ≠ 短期结构」两条禁令，并声明本报告只裁定事实层、不为架构正确性辩护**。五层事实结论始终不变；解释边界以决策简报 v1.1 §4.5 为准。

---

## 0 一句话结论

> **它不是死代码，但也没有对主模型训练提供任何实际技术支持。**
> 代码可运行、离线 11-06 白天**多轮**跑过（此后未再执行阶段）；但**默认关闭、未接线生产主链、未准入、不产出任何可供主模型加载的权重或特征**，`online_delta_s` 恒为 `0.0`。
> 「零训练支持」是 D6「未验证不进生产」的**设计边界**，不是缺陷，也不是「接线没做完」。

| 层次 | 状态 | 判定依据 |
|---|---|---|
| ① 模块存在 | ✅ 是 | `src/core/ssl_pretrain/` 7 个 `.py`（+ 2 个离线 CLI = 9 实现文件，交付文档记 3852 行） |
| ② 代码可运行 | ✅ 是 | 昨夜定向回归 **177 passed**；本轮复验 **152 passed in 7.52s**；离线 CLI 实跑 `elapsed_offline_s=8.291` |
| ③ 已接线生产主链 | ❌ **否** | 全仓 `*.py` 引用方仅「自身 + 2 个离线 scripts + 4 个测试」；26 个 `workflow_state.tasks`、调度器任务映射、`enhanced_predictor.py` 均无引用 |
| ④ 已准入 | ❌ **否** | `final_verdict = NOT_ADMITTED`（G0/G2/G5 PASS，G1/G3/G4 FAIL） |
| ⑤ 产生生产收益 | ❌ **否** | 在线增量 **0.0000 s**；`models/` 无产物；近 3 日主链日志 `ssl/pretrain/自监督/预训练` **0 命中** |

---

## 1 直接回答客户的两个问题

### Q1「只是一个模块，还是实际在运行？」

**两者都不完全准确**：

- **生产日循环里从未运行**。当前会话无 `PL5_SSL_*` 环境变量；总开关默认 `"0"`；`workflow_state.tasks` 26 个任务无 SSL 阶段；近 3 日主链运行日志零命中；`models/` 无该模块产物。
- **但离线跑过很多轮**（不是「只跑过一次」，更不是摆着没执行的代码）。⛔ v1.0/v1.1 写的「手工跑过一次」是**错误表述**，08:33 重测后更正如下。

⇒ 准确表述：**「可运行的独立离线工具，11-06 白天多轮跑过，生产主链一次都没跑」**。

### 1.1 「跑过几次」的精确答案（08:33 重测更正）

**报告文件只有一份 ≠ 只跑过一次**：`stage.py:205` 用 `report.write(report_root / "control_report.json")` **同名覆盖写**，同一目录多轮运行只留最后一份。实际留痕分布在 `.tmp/` **多个独立目录**：

| 独立报告目录 | mtime | 内容 | 性质 |
|---|---|---|---|
| `.tmp/ssl_pretrain_exit2_probe/` | 11-06 **16:11** | `control_report.json` 71,616B + `.txt` 6,435B + `equivalence_proof.json` 3,118B | 阴性对照越界 `exit=2` 注入探针 |
| `.tmp/ssl_pretrain_20261106/` | **16:13**（等价凭证 17:00） | 主报告 71,677B + `.txt` 6,425B + 凭证 3,115B | 主对照（seed 20261106 / repeats 200） |
| `.tmp/ssl_pretrain_qa/` | **16:19**（QA 报告 16:34） | 报告 71,861B + `QA_VERIFICATION_REPORT.md` 23,493B | **QA 独立复现**：`ssl_qa_cli_stdout.txt`(16:19:41) 显示 `seed=20261107 / repeats=300`，与主报告参数不同 |
| `.tmp/ssl_pretrain_fix/` | **16:42** | 报告 71,666B + `.txt` 6,425B + 凭证 3,110B | 修复后复跑 |

另 `review:20` 明载 **8 组**独立 CLI 运行（seed `20261106/2027/2028/2029/2030/2031` + `--arm off` + `repeats=400`），全部 `NOT_ADMITTED`、零翻转；`review:215` §3.1「W2 独立 8 组 + 主理人复算」；`delivery:28` 两轮独立实测（工程师 N=200 / QA N=300）。`.tmp/` 下还有 `ssl_qa_basetemp`(16:30) / `ssl_fix_basetemp`(16:41) / `review_basetemp`(16:59) / `w3_run`(17:02) / `w3_clean`(17:07) / `fix_basetemp`(17:45) / `qa_basetemp`(17:47) 等 **≥7 个 pytest 会话 basetemp 目录**。

⇒ **保守计数：至少 8 次离线 CLI 对照运行 + ≥7 轮 pytest 回归会话，全部集中在 11-06 16:00–17:47**。

**「11-06 17:47 之后」有没有再跑？** —— **没有新的阶段执行**：
- `find -newermt '2026-11-06 17:00'` 全仓（排除归档/备份/venv/缓存）只命中 **文档与代码编辑**：`review` 17:19、`test_ssl_pretrain_config.py` 17:35、`architecture` 17:39、`run_ssl_pretrain_offline.py` 17:43、`delivery`/`prd` 17:54、本报告 11-07 08:28；**无任何新 `control_report.json`**。
- ⚠️ `scripts/__pycache__/run_ssl_pretrain_offline.cpython-312.pyc` 与 `verify_ssl_equivalence.cpython-312.pyc` mtime **11-06 23:46:12/13** —— 这是**昨夜 Run2 审计 P1.1 全量语法编译**生成的字节码（编译 629 文件），**不是 CLI 运行**。
- ⚠️ `src/core/ssl_pretrain/__pycache__/*.pyc` mtime **11-07 08:18:25** —— 是今晨我做 9 文件 `py_compile` 验证产生的，同样**不是阶段执行**。
- 今晨 08:14 我确实调用过一次 `run_ssl_pretrain_stage(resolve_config(env={}))`，但走的是 `stage.py:255-269` **关闭分支**：`active=false`、未读数据、未 import 重模块、未产报告、`ARTIFACT_UNCHANGED=True` ⇒ **入口被调用一次，阶段从未执行**。

⇒ 客户问句应改为：**「生产侧一次都没跑；离线侧在 11-06 白天集中跑了多轮，此后（17:47 至今）再无新的阶段执行」**。

### 1.2 「之后一直没有动作」的分层答案（08:39 客户追问）

⚠️ 关键区分：**「对照阶段没运行」≠「代码完全静止」**。17:47 之后仍有 4 类动作，只是没有一类是「作为生产/对照阶段运行」：

| 动作类型 | 17:47 后 | 证据 |
|---|---|---|
| ① **离线对照阶段**（真正的「运行」） | **0 次** | `find -newermt '2026-11-06 17:00'` 全仓无任何新 `control_report.json`；最后一份 `ssl_pretrain_fix/` 16:42 |
| ② 代码编辑 | **有** | 11-06 **17:33–17:43** 又改了 `config.py`/`stage.py`/`stats.py`/`evaluate.py`/`objective.py`/`run_ssl_pretrain_offline.py`/`test_ssl_pretrain_config.py`；11-07 **08:18** 改 `__init__.py` docstring |
| ③ 文档编辑 | **有** | review 17:19、architecture 17:39、delivery/prd 17:54、本报告 08:28–08:37 |
| ④ **单元测试被审计门执行** | **每天** | 11-06 **23:11–23:30** Run1 RVR 复检全量 pytest 日志 `audit_recheck_pytest_20261106_233030.log` 中 `test_ssl_pretrain` **命中 92 行**（4 个测试文件 92 项被收集执行）；**23:46–00:10** Run2 审计 P3 全量 `rc=0`；11-07 **08:19** 本会话 `152 passed`（含 SSL 92 项）+ 9 文件 `py_compile` + `pre_deploy_smoke` |
| ⑤ 生产主链阶段 | **0 次，且今后不会自动跑** | 22:45 审计门不挂载该阶段；收口决议「不接线、不进生产路由、不设等待 / 攒样本计划」 |

⇒ 准确说法：**「它从未上线；开发验证期（11-06 16:11–17:47）跑过多轮对照，此后没有再执行过对照阶段；但代码被修改与回归测试过，测试代码每天随审计门全量 pytest 执行，今晨又被核查、编辑与归档。」**

**时间线校正（「设计时跑过」措辞不准）**：设计/护栏文档 14:52–14:53 → 实现文件 15:49–16:01 → **首份对照报告 16:11** ⇒ 那批运行发生在**实现完成后的交付验证 / QA 复核 / 修复复跑阶段**，不是设计阶段。

⚠️ **血缘提示（本轮新发现，如实登记，非缺陷）**：最后一份量化对照报告 `ssl_pretrain_fix/control_report.json` mtime **16:42**，而 5 个实现文件在 **17:33–17:35** 又被修改（昨夜交付 §1 记的「静默无痕」三类修复 + 回滚契约 / O-37 锁 +9 项）。⇒ **最终代码版本与最后一份对照报告之间未再跑对照实验**；交付文档称这批修复「零数值变化」，但按复核 §3 纪律，改实验定义类变更须登记血缘。本轮**未重跑**（收口决议：不设等待计划、不擅自改实验定义），仅登记。

### Q2「到底有没有对主模型训练提供可行的技术支持？」

**当前：零。且按当前设计，即使把开关打开也不会变成训练支持。**

| 判据 | 实测 | 结论 |
|---|---|---|
| 是否训练 / 保存生产权重 | **有内存内离线数值拟合**用于 A/B 对照量化：SVD 截断投影 `objective.py:196`、5 个 sklearn `LogisticRegression.fit` `objective.py:262`、闭式边际头 `objective.py:74-93`；但全部**不持久化、不回灌**。全目录 Grep `torch\|tensorflow\|pickle\|joblib\|np.save\|.pkl\|save_model` 仅命中 `evaluate.py:1018` 禁用框架正则与注释；`objective.py:4,169-172,239,327,577-580` 五处原文「⛔ 不产生任何可回灌生产 `fit()` / `predict` 的权重」 | **无可加载权重** |
| 是否产出可供加载的表征 / 特征列 | `_run_active` 仅写 `control_report.json/.txt` 与等价性凭证到 `.tmp/`；`stage.py:203` `report.online_delta_s = 0.0` 恒定 | 无 |
| 是否被主模型加载 | `models/` 无 SSL 产物；`enhanced_predictor_v10.pkl` 的 171 列契约未受影响（`pre_deploy_smoke` ① pkl 兼容 ✅） | 无 |
| 是否占用训练链时间 | `stage.py:203` / `config.py:44` `PL5_SSL_OFFLINE_ONLY=1` ⇒ **在线增量恒 0 秒**，离线耗时单列 | 无 |
| 是否进了准入路由 | PRD `:125`「默认只产出对照报告、不进生产路由（D6）」；终态 `NOT_ADMITTED` | 无 |

**「可行」分两层，须分开回答**：

- **工程层**：当前不具备——模块连「可供主模型消费的产出物」都没有，接线的前提不成立（§6 列前置条件）。
- **统计层**：本项目 7762+ 期与 i.i.d. 不可区分（工作假设，非已证事实），对**真实未扰动数据**的预测增益真效应恒等于 0，拒绝率恒为 α 且与 N 无关 ⇒ 任何以「命中率 / Top-8 提升」为目标的技术支持都不可达。PRD §4.1 已据此把价值定位改写成「i.i.d. 前提守护 + 表征鲁棒性」，**不含任何预测增益分子**。

---

## 2 接线审计（引用方全清单）

全仓 `*.py` 精确检索 `ssl_pretrain|SSL_PRETRAIN|SSLContractViolation|PL5_SSL`，逐类归属：

| 引用方 | file path | 类型 | 生产路径 |
|---|---|---|---|
| 模块自身 | `src/core/ssl_pretrain/{__init__,config,data,stage,stats,evaluate,objective}.py` | 实现 | 否 |
| 离线 CLI | `scripts/run_ssl_pretrain_offline.py:26-31,90-99` | 独立进程，跑完即退 | **否** |
| 等价性验证 | `scripts/verify_ssl_equivalence.py:16,32` | 离线工具 | **否** |
| 单元测试 | `tests/unit/test_ssl_pretrain_{config,evaluator,perturbation,stage}.py` | 测试 | **否** |
| **生产主链** | — | — | **零引用** |

**逐项排除（防误判）**：

| 检查点 | 结果 |
|---|---|
| `src/app/` 内所有 `ssl` 命中 | 全是 **Python 标准库 `ssl`（邮件 TLS）**：`email_sender.py:6,53-54`、`analyze_and_send.py:8,1601-1647,1702` ⇒ 与自监督预训练**无关，纯撞名** |
| `config/` 全目录 | Grep `ssl_pretrain\|PL5_SSL` **零命中**，无对应配置项 |
| `logs/workflow_state.json` `tasks` | 26 键：`data_fetch, evaluation, optimization, training, incremental_training, self_evolve, send_report, ...` ⇒ **无 ssl / pretrain** |
| `auto_scheduler_v8.py` 任务映射（task_map=30） | `ssl` **零命中** |
| `scripts/pre_cycle_deep_audit.py`（P-SL 自学习专项）、`scripts/daily_check.py` | 无 SSL 引用 ⇒ 22:45 审计门不执行该阶段 |
| `enhanced_predictor.py` / `engineer.py` / `pl5_daily.py` | 无引用；交付文档 §1「6 个受保护生产文件 `git status --porcelain` 全为空、171 列契约 / 推理接口 / 依赖零改动」 |
| 动态接线（`importlib.import_module` / `__import__` / 配置驱动模块名 / entry_points） | 仅 `src/core/ssl_pretrain/__init__.py` 内部 PEP 562 惰性导出使用 `import_module`，作用域限于本包子模块 ⇒ **无外部动态接线** |

### 2.0 独立复核补入：8 个生产入口逐个 AST + tokenize 判定

复核员对下列真实入口逐文件 `ast.parse` 抽 `Import` / `ImportFrom` / 动态导入调用，并用 `tokenize` 把含 `ssl|pretrain|self.superv|自监督|预训练` 的 token 按 NAME / STRING / COMMENT 分类，排除注释与字符串假阳性：

| 生产入口 | 行数 | SSL import | 动态导入 | 关键词 token | 结论 |
|---|---:|---|---|---|---|
| `pl5_daily.py` | 42 | 0 | 0 | 0 | 未引用 |
| `main.py`（`pl5_daily.py` runpy 的真实入口） | 419 | 0 | 0 | 0 | 未引用 |
| `src/app/auto_scheduler_v8.py` | 9924 | 0 | 0 | STRING×2 @5069 | 未引用（字符串巧合） |
| `src/core/models/enhanced_predictor.py` | 6202 | 0 | `__import__('datetime')` @5569/5761 | 0 | 未引用 |
| `src/core/features/engineer.py` | 3150 | 0 | 0 | 0 | 未引用 |
| `src/ai/api.py` | 2333 | 0 | 0 | 0 | 未引用 |
| `scripts/pre_cycle_deep_audit.py`（P-SL 专项） | 2026 | 0 | `__import__('pickle')` @1336 | NAME×1 `compresslevel` | 未引用 |
| `scripts/daily_check.py` | 2222 | 0 | `find_spec('pytest_timeout')` @676 | 0 | 未引用 |

⇒ **8/8 生产入口零 SSL import**；动态导入只涉及 `datetime` / `pickle` / `pytest_timeout`，无一指向 `ssl_pretrain`。
`auto_scheduler_v8.py:526-543` 主链 16 步 `custom_tasks` 无 ssl；`:550-624` `_registry` 约 30 个处理器全为 `("任务名","显示名","task_*")` 三元组、`:637` `getattr` 解析的是 `task_*` **方法名而非模块名**；`:3163 def task_train` 内无 ssl 字样。

**已甄别的假阳性（4 类）**：
| 命中 | 真实身份 |
|---|---|
| `auto_scheduler_v8.py:5069` / `observability_center_decisions.json:81` / `super_learning_state.json:144` 的 `self_supervision_hint` | 观测中心决策的**提示性元数据字段**（字符串字面量 / JSON 值）：`:5069` 读 `d.get(...)` 组装 `oc_evidence`、`:5094` 作为 `oc_evidence=` 传入 `SuperLearningCoordinator.evaluate(...)`，**不触发模块加载或组件激活**；与 `ssl_pretrain` 零代码路径关联。⛔ 禁写「只做路由」（易误读为半接线）。⚠️ 但 `auto_scheduler_v8.py:6555-6560,7608-7610` 确有 `orientation_head` 影子模块的函数内 import + 条件调用（默认关、`applied=false`），属**另一模块**，不得写成「主链无任何影子 import」 |
| `pre_cycle_deep_audit.py:264-283,1164-1181` 的 **P-SL** | 「智能自学习模型专项」(`phase_selflearn`)，覆盖 `self_learning/experience_replay/signal_gate`，是既有另一套系统 |
| `pre_cycle_deep_audit.py:1431` `compresslevel=9` | gzip 参数子串含 "ssl" |
| `deliverables/toolkit-2026-10-25/rename_tool.py:459` `resolve_config` | 同名无关函数 |

**动态接线排查补强**：`pyproject.toml` 无 `entry_points` / `console_scripts`、无 ssl 字样，`setup.py` / `setup.cfg` 不存在；全库 `*.json` / `*.yaml` / `*.yml` 无 `PL5_SSL` 键、无 `ssl_pretrain` 任务名（YAML 0 命中）；`workflow_state.json` 全文无 `ssl_pretrain` / `PL5_SSL` / `NOT_ADMITTED` 字面量。⇒ `delivery:165` 自认的「**动态导入侧未审计**」本轮已由 §2.0 + §2.1 关闭。

### 2.1 AST 级机器复核（08:2x，排除 `_archive/` `backups/` `__pycache__` `venv/` `.tmp/`）

对本仓 **7406 个 `.py`** 逐个 `ast.parse`，遍历 `Import` / `ImportFrom` / `import_module` / `__import__` 调用，检索模块名含 `ssl_pretrain` 的节点：

```
SCANNED_PY_FILES=7406   SSL_IMPORT_HITS=15   PRODUCTION_PATH_HITS=0   DYNAMIC_HITS=0
```

| 归属 | 命中数 | 明细 |
|---|---:|---|
| `scripts/`（离线 CLI） | 2 | `run_ssl_pretrain_offline.py:26,31` |
| `tests/unit/`（4 个 SSL 测试） | 13 | `test_ssl_pretrain_config.py:20`；`test_ssl_pretrain_evaluator.py:27,32,37,42,46,317`；`test_ssl_pretrain_perturbation.py:25,26`；`test_ssl_pretrain_stage.py:25,31,37,134` |
| **生产路径** | **0** | `src/app/` `src/core/`（除本包）`monitor/` `pl5_daily.py` `pl5_launcher.py` 等均无 |
| 动态接线 | **0** | 无 `import_module('...ssl_pretrain...')` / `__import__` 常量字符串命中 |

⇒ 这不是「Grep 字样没搜到」，而是**语法树层面不存在生产侧导入**。§2 结论由文本检索 + AST 扫描 + 运行态三源共同支撑。

---

## 3 开关与运行态实测（trust-but-verify，08:14–08:20 重测，不引昨夜记忆）

| 项 | 命令 / 位置 | 实测 |
|---|---|---|
| 默认配置 | `resolve_config(env={})` | `pretrain_enabled=false`、`is_active=false`、`offline_only=true`、`report_dir=.tmp/ssl_pretrain_20261106`、`repeats=2000` |
| 开关真源 | `src/core/ssl_pretrain/config.py:37` | `"PL5_SSL_PRETRAIN": "0"` |
| 离线限定（**语义标记**） | `config.py:44` | `"PL5_SSL_OFFLINE_ONLY": "1"`。⚠️ **该开关不控制落盘位置**：它是「仅独立离线阶段 / 在线增量恒 0 秒」的语义标记，被 M6 门读取（`evaluate.py:947`）与 G1 引用；双键别名 `OFFLINE_ONLY_KEYS` 按「全部启用才算离线」保守收敛（`config.py:47-50,272-279`） |
| **产物落盘真源** | `config.py:43,52-67,86-121`；`stage.py:112-119`；`evaluate.py:177-191` | 由**独立的** `PL5_SSL_REPORT_DIR`（默认 `.tmp/ssl_pretrain_20261106/`）+ 12 个 `_FORBIDDEN_ROOTS`（`logs/models/data/config/results/src/scripts/tests/monitor/backups/_archive`）+ `_validate_report_dir` 强制 `.tmp/` 开头、拒绝对路径/`..` 逃逸、resolve 后须在 `<ROOT>/.tmp` 内 + `stage.py` 写盘前二次校验 + `ControlReport.write` 写盘时再校验，共**三层**保证；关闭态也做目录校验（`config.py:270`） |
| **关闭路径实跑** | `run_ssl_pretrain_stage(resolve_config(env={}), '__missing__.csv')` | `active=false`、`elapsed_offline_s=0.0`、`online_delta_s=0.0`、`report_path=""`、`verdict=NOT_ADMITTED`、`exit_code=0`；原文「未读数据、未 import 重模块、未执行任何新分支；在线增量 0 秒」 |
| 零副作用验证 | 调用前后 `.tmp/ssl_pretrain_20261106/` 文件列表 | `ARTIFACT_UNCHANGED=True`（3 份既有报告不变、无新增） |
| 关闭分支代码 | `src/core/ssl_pretrain/stage.py:255-269` | `if not config.is_active(): return StageResult(...)` |
| 当前会话 env | `env \| grep -i ssl` | **无 `PL5_SSL_*`** |
| 主链日志 | 主链自查 `daily_cycle_run_PROD_20261107.log` | `ssl/pretrain/自监督/预训练` 计数 **0** |
| 主链日志（独立复核扩展） | 6 个 `daily_cycle_run_PROD_2026110*.log[.gz]`，Python + `gzip.open` 流式逐行 | **共 ~128 万行，`SSL / 自监督 / 预训练 / NOT_ADMITTED` 命中全为 0**；各文件均有 `data_fetch / send_report / 深度训练` 标记（58 / 58 / 226 行）与末行「单次流程执行成功」，证明是真实主链运行而非空文件 |
| 模型产物 | `models/` | 权重类仅 3 个既有文件：`enhanced_predictor_v10.pkl`（4,838,177B，11-07 00:59 **主链训练产物**）、`pl5_predictor_v8.joblib`（2026-05-09）、`pl5_predictor_v8_backup_*.joblib`（2026-04-13）；**无任何 ssl/pretrain/自监督命名或新增** |
| **「离线跑过」vs「生产跑过」证据闭合** | 产物 mtime + env 注入点 | ① 产物 mtime **16:13/17:00（白天）**，主链窗口 23:10 启动→次日 02:20 收口，产物不在窗口内；② 报告 `config_snapshot.pretrain_enabled=True` 来源已定位为 `scripts/run_ssl_pretrain_offline.py:89-93` 在**进程内 env 副本手工注入** `PL5_SSL_PRETRAIN=1`，非生产环境；③ 生产 `PL5_SSL_*` 全 unset；④ 6 个主链日志零痕迹 ⇒ **仅离线 CLI 手工跑过一次，生产主链从未跑过** |
| 离线裁定 | `.tmp/.../control_report.json` | `final_verdict=NOT_ADMITTED`；`exit_code=0`；`elapsed_offline_s=8.291`；`online_delta_s=0.0`；`generated_at=2026-11-06T16:13:36` |
| 放行门 | 同上 `gates` | G0 ✅ / **G1 ❌** / G2 ✅ / **G3 ❌** / **G4 ❌** / G5 ✅ |
| AST 等价凭证 | `.tmp/.../equivalence_proof.json` | `verdict=IDENTICAL`、`selftest_pass=true`、`production_files_unchanged=true` |

---

## 4 为什么「不提供训练支持」是设计边界而非缺陷

| 依据 | 原文 / 代码 |
|---|---|
| D6 未验证不进生产 | `docs/MODEL_EVOLUTION_DISCIPLINE.md`；PRD `:125`「默认只产出对照报告、不进生产路由（D6）」 |
| 总开关关闭即零成本 | `stage.py:255-269`、`config.py:152-154 is_active()` |
| 在线增量恒 0 | `stage.py:203 report.online_delta_s = 0.0`；`config.py:136-148 offline_only=True`（语义标记，被 `evaluate.py:947` M6 门读取；⛔ **不承担落盘约束**，落盘由 `PL5_SSL_REPORT_DIR` 三层白名单负责，见 §3） |
| 从不写生产根 | `config.py:8-9` docstring；`stage.py:112-120 _assert_tmp_root()` |
| 终态不设等待计划 | `control_report.json.verdict_reason`：「维持 off 臂为生产默认……⛔ 不设任何等待 / 攒样本复核计划」；PRD `:201` |

⇒ 这套代码从需求阶段就被定义为**独立离线对照阶段**，目的恰恰是**证明「不能声称适应能力提升」并守住生产零影响**。把它评价为「没给主模型训练提供支持」等于要求它违反自己的验收契约。

---

## 5 它实际提供的是什么（不抹杀价值，但也不越界声称）

| 提供 | 内容 | 边界 |
|---|---|---|
| **方法论 / 决策支持** | 把客户原话「超强适应」翻译成 M1–M6 六个可证伪量（表观 + 样本外双列、BH-FDR、Wilson CI、阳性/阴性对照、TOST），使「适应能力」可被审核 | 是**度量工具**，不是训练组件 |
| **诚实负结果** | `NOT_ADMITTED`（G1/G3/G4 FAIL）；M2 是唯一真实承载 on/off 相对差的指标（6/6 种子为负，`seed 2031` q=0.025） | ⛔ 不得写成「适应能力提升」 |
| **生产零影响的证据** | AST 等价凭证 `IDENTICAL`；生产 `predict` / `predict_position` 未改；171 列契约、推理接口、依赖零改动；`pre_deploy_smoke` 6 项全过 | 证明「没劣化」，不证明「有增益」 |
| **检测器 α 校准结论** | M3 单调（λ3 Wilson 下限 0.9812 > α）、M4 FPR 0.040 在带内 → G2/G3 部分 PASS | ⚠️ **归因链断裂**：交付 §4 确认 M3/M4 与 on/off 臂解耦，删掉 on 臂数值不变 ⇒ 不能归因于本次预训练升级 |
| **判据体检结论** | 复核 §2.0：G1 的 FAIL 是**门构造算术预定**（±0.5pp 需 `n>19480`，实有 6770/1000），任何 seed/样本量都不可能过 | ⛔ `NOT_ADMITTED` 的 **G1 部分不可解释**，不得引作「升级未达准入门」的证据；只有 G3/G4 的 M2 成分具真实数据含义 |

⇒ 一句话：**它是「对决策的支持」，不是「对训练的支持」**。

⚠️ **独立复核补入的两条遗留风险（昨夜交付文档自认，本轮不修）**：

| 项 | 原文 | 处置 |
|---|---|---|
| 「可直接合入」**不成立** | `review:9`「2 个 P1 未修；且上一轮『`stats.py:143` 已修复』的声明经实测为**假绿**」 | 本轮未修（须单独立项、改实验定义并登记血缘）；⛔ 不得据「177 passed」反推「可合入」 |
| 三项未验证 | `delivery:165`「on 臂接入生产路由未验证（按设计默认不接）、**动态导入侧未审计**、全量 pytest 未跑」 | 本轮 §2.0 + §2.1 AST 扫描（`DYNAMIC_HITS=0`）**已关闭「动态导入侧未审计」**；另两项按收口决议维持不接 / 不跑 |

---

## 6 客户拍板收口决议（本次登记）

客户指令为「已拍板，请 AI 完整收口完善」，未逐项给出 Q 取值。本报告按 **PRD §8 默认建议值** + 交付/复核文档共同推荐的「维持 off 臂、不接线、不设等待计划」方向收口（最保守、完全可回退，且不改动任何门限）。

| 编号 | 待拍板问题（PRD §8） | 本次收口登记值 | 与当前实现 |
|---|---|---|---|
| **Q-A** | 预训练是否允许为独立离线阶段？ | **允许**：`PL5_SSL_OFFLINE_ONLY=1`、在线增量 0 秒、只产出对照报告、不进生产路由 | 已一致 |
| **Q-B** | 覆盖基线允许增加多少在线秒数？ | **0 秒**（离线耗时单列，不计入 `training_duration`） | 已一致 |
| **Q-C** | 等价界取档？ | 沿用 `_iid_equivalence_audit.py`：±0.5pp（严格）/ ±1.0pp（宽松），50 格，**取保守者** | 已一致 |
| Q-D / Q-E / Q-F | 补充项 | 沿用 PRD 默认（τ=0；留出窗最近 1000 期或 N=2000；多目标族须先预注册） | 已一致 |

**收口决议**：

1. 维持 `PL5_SSL_PRETRAIN=0` 为生产默认；**不接线**到 `training` / `incremental_training` / `self_evolve` 或任何 `workflow_state` 任务。
2. 维持 `NOT_ADMITTED` 终态；**不设**「继续攒样本将来可达」的等待 / 复核计划。
3. **不改** G0–G5 任一门的判据、不改 ±0.5pp 等价界、不修 P2-H / M1 仪器（改实验定义，须单独立项并登记血缘）。
4. 把运行状态**固化到代码自描述与本报告**，消除「目录在 `src/core/` 下 ⇒ 像生产组件」的误读。
5. **未 commit / 未 push**：`src/core/ssl_pretrain/` 仍为 `??` 未跟踪；本轮唯一代码改动是 `__init__.py` 的 docstring（零行为变化）。入库需另行明确批准。

> 若客户拍板内容实际是「接线 / 准入 / 重定 δ」等其它方案（复核 §5 的方案 B / C），请给方案号，我单独立项，**不在本次收口里擅自推进**。

### 本次落地动作

| # | 动作 | file path | 性质 |
|---|---|---|---|
| 1 | 模块 docstring 补「运行时状态」段：默认关闭、未接线、只产 `.tmp/` 报告、无权重产出、`NOT_ADMITTED`、明确「不是主模型训练组件」 | `src/core/ssl_pretrain/__init__.py` | **零行为变化**，未改 `__all__` / `__getattr__` / 惰性导出 / 任何常量 |
| 2 | 本报告（权威状态真源） | `deliverables/engineering-assurance/pl5-ssl-pretrain-runtime-status-2026-11-07.md` | 新增文档 |
| 3 | 验证三件套（§9） | — | 只读 + 临时测试进程 |
| 4 | 工作区记忆追加 | `.workbuddy/memory/2026-11-07.md` | 记忆 |

⛔ **未改**：生产主路径任一 `.py`、`config/` 任一配置、门控判据、开关默认值、`workflow_state`、模型权重、`backups/`。

---

## 7 若将来真要提供训练支持：前置条件清单（回答「可行吗」）

当前**全部未满足**，且本次一律不做（D4/D5/D6 + 门控纪律）：

| # | 前置条件 | 当前状态 |
|---|---|---|
| 1 | 模块须产出**可供主模型加载的表征 / 权重 / 特征列**，并定义落盘契约与版本 | ❌ 当前只产 `.tmp/` 报告 |
| 2 | 显式接线到训练链并纳入 `workflow_state.tasks`，且带 A/B 门控与可回退开关 | ❌ 零引用 |
| 3 | 显式**预注册**变更：重定 δ / 修 P2-H `_row_recon_loss` / 修 M1 仪器，登记原值-新值-理由-生效期号，声明血缘 | ❌ 复核 §2.0/§3 明令须单独立项 |
| 4 | 过 **G0–G5 全部**放行门（含 M2 样本外、M5 可达等价界、M6 在线增量上限） | ❌ G1/G3/G4 FAIL |
| 5 | 按 D4「验收必须有对照」跑赢同期基线，且效应量可归因于预训练臂（修复归因链断裂） | ❌ M3/M4 与臂解耦 |
| 6 | D5 可回退（`PL5_FUSION_MODE` 同类开关）+ D6 仅 `verified` 可路由生产 | ❌ 未准入 |
| 7 | 全部验证通过后才允许改生产 `.py`；改前跑 `pre_deploy_smoke` + 全量 pytest + 总闸 + 漂移复检 | 本次仅到文档/自描述层 |

---

## 8 措辞纪律（写入后续报告 / 日志 / 对话）

| ⛔ 禁说 | ✅ 可说 |
|---|---|
| 「自监督预训练已在生产运行 / 已接入训练」 | 「代码可运行，离线实跑过；生产日循环未运行、未接线」 |
| 「为主模型训练提供预训练 / 表征支持」 | 「独立离线对照与证伪度量工具，对主模型训练零运行时支持（设计边界）」 |
| 「适应能力提升 / 预测增益 / Top-8 提升」 | 「预注册终态 `NOT_ADMITTED`；唯一有效证据 M2 为负向」 |
| 「`NOT_ADMITTED` 证明升级未达准入门」 | 「G1 门含不可达项，其 FAIL 不可解释；G3/G4 的 M2 成分具真实数据含义」 |
| 「锁住 = 系统正确稳态」 | 「G1 是样本量决定的算术不可达；G3/G4 由 M2 实质决定」 |
| 「攒更多样本将来能过门」 | 「不设等待 / 攒样本复核计划（同一检验下数学不可达）」 |
| 「只跑过一次 / 跑过一次后再没运行」 | 「生产主链 0 次；离线 11-06 白天多轮（≥8 组 CLI + ≥7 轮 pytest），17:47 后无新阶段执行」（§1.1） |
| 全期 i.i.d. ⇒ 短期无冗余结构 / 数据无结构（v1.4 补） | 全期未拒绝只描述**长期边际**；短期须专门预注册检验，按护栏 L1 只记「未达准入门（不提权）」 |
| i.i.d. ⇒ 现生产架构正确 / 可据此否决特征或架构（v1.4 补） | ⛔ 护栏 L3 明令禁止；客户指令 `I-008`（ACTIVE）把短期偏离定位为可学习策略（方向 / 幅度 / 衰减期） |

> ⚠️ **2026-11-07 09:09 客户纠偏**：本报告只裁定「SSL 模块未接线 / 未准入 / 零训练支持」这一**事实层**，⛔ **不得**据全期 i.i.d. 为「171 列手工特征 + 全量重训」的架构正确性辩护，也不得把长期结构外推为短期无结构。解释边界与决策菜单以 `pl5-ssl-pretrain-decision-brief-2026-11-07.md` **v1.1 §4.5** 为准。

---

## 9 验证三件套（08:19 实测，改动后）

| 项 | 命令 | 结果 |
|---|---|---|
| 全量语法编译 | `venv/Scripts/python.exe -m py_compile src/core/ssl_pretrain/*.py` | **9 文件 PY_COMPILE_ALL_OK** |
| 措辞 / 纪律门 | `scripts/check_evolution_discipline.py --quiet` | **RC=0**（改了 `src/` docstring 必跑） |
| 定向回归 + 总闸 | `pytest tests/unit/test_ssl_pretrain_{config,evaluator,perturbation,stage}.py tests/unit/test_production_write_isolation.py -q` | **152 passed in 7.52s**，O-8 生产零写入哨兵 **硬失败 0 / 共享写槽 0 / 观察 0** |
| 回归数交叉校验 | 152 + O-37 锁 9 + 纪律门 5 + F821 门 11 = **177** | 与昨夜交付文档「177 passed」**逐项吻合** |
| 预部署冒烟 | `scripts/pre_deploy_smoke.py` | **RC=0**，6 项全过（含 `enhanced_predictor_v10.pkl` 兼容、171 列契约、OC 双门不变量），结论「今晚 23:01 可安全加载新代码」 |
| AST 接线扫描 | 全仓 7406 个 `.py` 语法树遍历（§2.1） | **生产路径命中 0 / 动态接线 0**；15 处命中全在 `scripts/` 与 `tests/` |
| O-78 漂移 | `_recheck_worktree_drift.py --launch "2026-11-07 08:20"` | ✅ **无漂移**：已跟踪 29（.py 1 / **生产路径 .py 0**）、未跟踪 21、`已进入生产=否` |
| 关闭路径零副作用 | 见 §3 | `ARTIFACT_UNCHANGED=True` |

> 改动范围确认：`git status --porcelain -- src/core/ssl_pretrain/` 仍为 `?? src/core/ssl_pretrain/`（整目录未入库）；`git diff --name-only -- '*.py' | grep -v '^tests/'` = **0** ⇒ 无任何已跟踪生产 `.py` 被改动。

---

## 10 证据文件清单

| 文件 | 用途 |
|---|---|
| `src/core/ssl_pretrain/config.py:36-45, 86-121, 141-154` | 开关默认值、`.tmp/` 白名单、`is_active()` |
| `src/core/ssl_pretrain/stage.py:122-223, 237-269` | `_run_active` 只写报告；关闭路径零成本返回 |
| `src/core/ssl_pretrain/__init__.py` | 本轮补「运行时状态」自描述 |
| `.tmp/ssl_pretrain_20261106/control_report.json` | `NOT_ADMITTED` 终态、G0–G5、8.291s 离线 / 0.0s 在线 |
| `.tmp/ssl_pretrain_20261106/equivalence_proof.json` | `IDENTICAL` AST 等价凭证 |
| `deliverables/software-company/pl5-ssl-pretrain-prd-2026-11-06.md:125,201,268-277,§8` | 价值定位、终态模板、G0–G5、Q-A/Q-B/Q-C |
| `deliverables/software-company/pl5-ssl-pretrain-delivery-2026-11-06.md:5,16-18,43-60,160` | 177 passed、生产零影响、归因链断裂、待拍板项 |
| `deliverables/software-company/pl5-ssl-pretrain-review-2026-11-06.md:11,29-53,285,326-342` | G1 门数学不可达、裁定双重决定、方案 A/B/C |
| `logs/recheck_2026297_20261107.md` | 本轮主链 26/26 收官（佐证「无 SSL 阶段」） |

---

## 11 独立双源复核（08:2x 返回，结论一致）

`ssl-wiring-auditor`（Explore 只读，AST + tokenize 双判定、大日志 `gzip` 流式读、未改任何文件 / 未跑 pytest / 未 commit）独立给出五层状态：

| 层次 | 主链自有取证 | 独立复核 | 一致 |
|---|---|---|---|
| ① 模块存在 | ✅ | ✅ | ✅ |
| ② 代码可运行 | ✅ | ✅ | ✅ |
| ③ 已接线生产主链 | ❌ | ❌（8/8 生产入口零 import） | ✅ |
| ④ 已准入 | ❌ `NOT_ADMITTED` | ❌（G1/G3/G4 FAIL、`review:9` 可合入不成立） | ✅ |
| ⑤ 已产生生产收益 | ❌ | ❌（零回灌 / 零推理改动 / 在线 0 秒） | ✅ |

**独立复核总判定原文**：「该模块对生产主模型训练未提供任何实际技术支持……它与主模型的关系是『零改动 + 零回灌 + 零在线增量』，而非『提供技术支持』」。与本报告 §0 完全一致。

**本次定稿据此做的 3 处口径收窄（不改动结论，只提高精度）**：

| # | v1.0 表述 | v1.1 修正 |
|---|---|---|
| 1 | 易被读成 `PL5_SSL_OFFLINE_ONLY` 约束产物落盘 | 明确它是**语义标记**（M6 门 `evaluate.py:947` 读取）；落盘由独立的 `PL5_SSL_REPORT_DIR` + 三层 `.tmp/` 白名单保证（§3 / §4） |
| 2 | 「不训练权重」 | 精确为「**有内存内离线数值拟合**（SVD / `LogisticRegression.fit` / 闭式边际头）用于 A/B 量化，但全部不持久化、不回灌、无可加载权重」（§1） |
| 3 | 未列「可直接合入不成立」 | 补入 `review:9` 的 2 个 P1 未修 + 假绿，并声明「177 passed」不可反推可合入（§5） |

**4 项新增硬证据**：① 8 个生产入口（含真实入口 `main.py`）逐个 AST/tokenize 零引用；② 6 个主链日志 ~128 万行零命中 + 均含真实主链标记；③ `models/` 三个既有权重文件清单（证明 SSL 无新增）；④ 离线产物 mtime 白天 + `run_ssl_pretrain_offline.py:89-93` 进程内 env 注入 ⇒ 彻底闭合「离线跑过 vs 生产跑过」。另关闭了 `delivery:165` 自认的「动态导入侧未审计」未验证项。

**可引用一句（双源共同确认，v1.2 更正）**：截至 2026-11-07，自监督预训练模块在 `F:\PL5` 生产主链中**零引用、零执行、零权重回灌、零推理改动**；11-06 白天由独立离线 CLI **多轮**跑过对照实验（≥8 组，留 ≥4 套 `.tmp/` 报告），17:47 后再无阶段执行；终态裁定 `NOT_ADMITTED`，未准入、未接线、未产生生产收益。

---

**v1.2 更正记录（08:33 客户追问触发）**：v1.0/v1.1 的「手工跑过一次」**不成立**。重测发现 ≥4 套独立 `.tmp/` 对照报告目录（16:11 / 16:13 / 16:19 / 16:42）+ `review:20` 8 组 CLI 复现 + ≥7 个 pytest basetemp ⇒ 离线侧为**多轮**；生产侧仍为 **0 次**。已同步更正 §0、§1.1、§8 措辞纪律、§11 可引用一句。结论方向（零接线 / 零准入 / 零训练支持）**不变**。

**v1.3 补记（08:39 客户追问「只是设计时跑过、之后一直没动作？」）**：新增 §1.2 分层答案 —— 对照阶段 17:47 后 **0 次**成立，但「完全没动作」不成立：17:33–17:43 改过 7 个代码文件、17:19–17:54 改过文档、**审计门每天执行 SSL 的 92 项单元测试**（Run1 复检日志命中 92 行 / Run2 P3 rc=0 / 今晨 152 passed）、今晨又做核查与归档。另登记「最后对照报告 16:42 vs 实现文件改到 17:35」的**血缘未对齐**（本轮不重跑）。「设计时跑过」措辞校正为「实现完成后的交付验证 / QA 复核阶段」。结论方向不变。

**收口状态**：✅ **v1.3 终稿，已完整收口**（主链自有取证 + 独立只读复核双源一致 + 两轮运行次数追问的重测更正）。生产默认不变、门控不变、准入不变；状态已固化到代码自描述 + 本报告 + 记忆。监护仍归三层自愈，下一次自然复核节点为 11-07 22:45 审计门。
