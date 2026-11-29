# PL5 架构与代码质量评估报告 · 复检勘误与只读验证报告

- **生成时间**：2026-11-06 10:2x 起 / **11:5x 最终收口**（B-2 全量覆盖率于 11:07–11:47 跑完）
- **复检对象**：`docs/ARCHITECTURE_CODE_QUALITY_AUDIT_20261106.md`（421 行）
- **授权链（三轮）**：①「请 AI 自主按照最优方案执行」（仅零风险部分）→ ②「按最优方案收尾完善」（B-1 硬门 + README 三处）→ ③「客户已拍板 1–3 项，第 4 项请 AI 自行决定」（B-2 全量覆盖率 / P3 瘦身 / 运行态配置实施；Docker 另立项由 AI 裁决为**不做**）
- **执行方式**：只读验证 + 交付物落盘 + README 三处文档修订 + 层 B-1 隔离回归 + **层 B-2 全量 `pytest tests` + `--cov-fail-under=80`（严格隔离、门限原样）**；⛔ 未构建/启动 Docker、未改任何 `.py` / 生产配置 / 权重 / 锁、未 commit/push、未清理 `backups/`
- **验证产物目录**：`.tmp/audit_recheck_20261106/`（在 `SENTINEL_WALK_EXCLUDES` 内，⛔ 未落 `logs/`）
- **前置复检**：2026-11-06 09:35–10:1x 已由主线程 + software-company 团队（架构师 / QA）完成逐条复检与两轮勘误，结论见 `.workbuddy/memory/2026-11-06.md`

---

## 0. 执行范围声明（自主判定的「最优方案」）

| 批次 | 动作 | 状态 |
|---|---|---|
| 1 | 层 A 只读验证集 V0-1~V0-4 / V1-1~V1-6 | ✅ 已执行 |
| 2 | P0-1 运行态只读盘点（回退锚点留痕） | ✅ 已执行 |
| 3 | 产出本复检勘误与验证报告（md + 暗色 html） | ✅ 本文件 |
| 4 | README 三处文档-实现修订（唯一已确认零回归面） | ✅ **已执行**（见 §5，含完整 diff 与只读核对） |
| 5 | 层 B-1：19 个 `PYTEST_CRITICAL_FILES` 硬门 + 总闸（严格隔离） | ✅ **已执行**（**344 passed / 31.19s / rc=0**；生产根零新增零删除，见 §3.3） |
| 6 | 层 B-2：全量 `pytest tests` + `--cov-fail-under=80`（客户拍板 ①；严格隔离、门限原样） | ✅ **已执行**（**2868 passed / 4 skipped / 1519.36s**；覆盖率 **42.60% < 80% = 有效证伪**；wrapper 2400s 超时，见 §3.4 / §9.1） |
| 7 | P3 瘦身专项阶段 0（锚点基线 + 五批设计）、运行态配置实施 S0（备份 + 三阶段设计） | ✅ **阶段 0 / S0 已交付**（设计文档各 1 份，见 §9）；实际 `.py` 切换需独立窗口 |
| 8 | 第 4 项「可运行 Docker 另立项」 | ✅ **AI 裁决：不做**（见 §9） |

**明确未执行**（按复检结论均不具备启动正当性）：任何 `.py` 改动、`ruff --fix` / `big_file_gate --snapshot`、运行态配置物理迁移（S1–S3）、P3 生产 `.py` 切换（Batch 1+）、Docker 构建/启动、契约/权重/锁改动、自动 commit / push、`backups/` 清理。覆盖率门限 **80 原样保留，未因未达标而下调**。

---

## 1. 结论摘要

| 维度 | 定论 |
|---|---|
| 报告数值层 | **可信** —— 门禁、规模、超长函数、测试文件数、`.coverage` 2 文件、密钥未入库等均逐字复现 |
| 报告定性层 | **系统性放大** —— 「P0 阻断 / 决定能否上线 / FE 是最大头 / 2623 测试=保护网」四条前提均被反证 |
| 门禁真实拓扑 | `ruff check src/` = **0 条**（本轮新实测）；341 条全在 `scripts/`；真门禁 P0 仅 E9*/F821 且本次均 0；`git remote -v` 空 + 非 main ⇒ CI 永不执行 ⇒ **条件性 CI 债务，非生产阻断** |
| FE 成本 | 本轮真值 **51 次 / 1460.278s / 18.645%**（`cycles_detected=1`、`last_cycle` 口径）；74% 的 OP 标签是训练整段 ⇒ 「最大头」措辞错误 |
| 缓存方案 | **否决** —— 收益是 U5 已兑现的重复计账；`engineer.py:2396-2398` 明确契约锁必须入缓存键否则破坏确定性 |
| 本轮最大新增 | **2623/2624 差异精确定位 = 1 个 `async def`**；**O-126/O-127 决策污染当前已修**；`users.db` 哈希强度合格；`src/ai` 生产零引用成立 |
| 全量覆盖率（B-2 实测） | **42.6023%（25048/58795）未达 80% = 有效证伪**；2868 passed / 4 skipped / 1519.36s；53 个 0% 文件（`src/core` 41）。门限 80 原样未调 ⇒ 仍是**条件性 CI 债务**（CI 永不执行、P3 体检不带 `--cov`），非生产阻断 |
| 回归网实证 | B-1 硬门 **344 passed / rc=0 / 生产零写入**；B-2 全量 **2868 passed** 但 `models/cache/` +12（设计内 `warn` 豁免）⇒ 零写入承诺**只成立于 B-1 范围** |

---

## 2. 报告勘误表（可直接引用）

| # | 报告原表述 | 复检真值 | 应改为 | 证据 |
|---|---|---|---|---|
| 1 | 「质量门禁**当前不通过**」「B1/B2 **阻断(P0)**」「CI 要求 0」 | `big_file_gate.py --check` exit=1 / 5 GREW 与 `ruff check src scripts` 341 条**数值全对**；但 `ruff check src/` = **0**，`scripts/` 341；`daily_check.py:582` 只扫 `src/`；P0 仅 E9*/F821（本次 0）；`git remote -v` 空、`.git/config` 无 remote 段、分支 `fix/dtz-stage1-nonhotpath`、`ci-cd.yml:3-7` 仅 main | 「**条件性 CI 债务**：未来接入远端并合并 main 时 `:29/:34` 才 exit≠0；当前 CI 永不执行，真门禁 2026-11-05 实测 GATE_PASS」。P0 → 条件性 P2 | `.tmp/.../v0_ruff_src.json`、`v0_ruff_all.json`、`v0_git.txt`；`scripts/daily_check.py:582/:194-216/:2218` |
| 2 | 「Docker 部署跑不起来……决定能不能上线」 | `Dockerfile:45` CMD 归档层、`:41-42` curl 未安装、`.dockerignore:38` 排除 `config/model_config.yaml` 属实；但 `api.py:649` 有 `/health`、`:2332` 有 `uvicorn.run`；`data/*.txt` 的 `*` 不跨 `/` ⇒ `data/raw/pl5_history.txt`、`data/processed/pl5_processed.csv` **未被排除**；`docker-compose.yml:13 volumes: .:/app` 全量挂载 ⇒ 排除整体失效并把 `.env`/`email_config.json` 带进容器 | 「实验路径损坏；**不决定上线**（生产为 Windows 计划任务 + 本地 venv，2026-11-05 23:10:50 GATE_PASS 正常启动）」。同时标注 compose volume 的敏感文件暴露面 | `.tmp/.../v1_docker_static.txt`；`.dockerignore` 全文 |
| 3 | 「特征工程单周期 1,444.3s / 18.6% / 51 次 = 最大头；单例可压近 20%」 | `cycle_cost_audit.py --log logs/daily_cycle_run_PROD_20261105.log` ⇒ `cycles_detected=1`、`last_cycle.wall_seconds=7832`、FE **51 次（49 全量/2 缓存）/ 1460.278s / 18.645% / p50 29.27s / cols_seen [194,1694,1709]**；日志 51 条打点、单 banner；OP 标签 `FEATURE_ENGINEERING` 7 次/5795.5s/**74.0%** 被脚本标 `label_suspect`（训练 6 模型×5 位置整段） | 「真 FE 是**已量化的最大可复用候选**，非最大头；报告数字同口径成立（1444.3→1460.3s 属跨周期波动）」。**缓存共享方案否决** | `logs/cycle_cost_audit.json`；`engineer.py:2367/:2396-2398/:2417-2428`；`system-audit-2026-10-27.md:288-298` |
| 4 | 「2,623 个 `test_*`」 | AST `ast.walk` = **2624**；文本 `^\s*def test_` = **2623**；`ast.walk` 仅 `FunctionDef` = **2623** ⇒ 差值 = **唯一 1 个 `async def test_workflow_execution(self)`（`tests/test_ai_system.py:210`）** | 「约 2,624 个定义（AST 口径）；报告 2,623 为 `async def` 未计入的口径差，非漏测」 | `.tmp/.../v0_ast_diff.json`、`v0_ast_text_compare.txt` |
| 5 | 附录 A 用 `select distinct file_id from line_bits` + `fetchone()` 推出「`.coverage` 只 2 文件」 | `file` 表 2 行 ✅，但 `line_bits` distinct = `[1,2]`，`fetchone()` **只返回 `(1,)`** ⇒ 结论对、**复现命令作废** | 换成 `select count(*) from file; select id,path from file`（`mode=ro`） | `.tmp/.../v0_coverage.txt` |
| 6 | 「未执行 pytest ⇒ 用例通过率未验证」 | ① 台账 `recheck-pl5-daily-cycle-2026-11-06.md:202` 已有 `pytest tests/unit` **2506 passed / 3 skipped / EXIT=0**；② 本轮 B-2 全量实测 **2868 passed / 4 skipped / 3617 warnings / 1519.36s**；③ 覆盖率 **42.60% < 80%** | 「**全量通过率已验证（全绿）；覆盖率已验证为未达标（有效证伪）**」；报告 §5.5「80% 无法证实」应升级为「实测 42.60%，差 37.40pp」。⚠️ 但覆盖率是**条件性 CI 债务**（CI 永不执行、真门禁 P3 不带 `--cov`），非生产阻断 | `.tmp/.../b2_result.json`、`coverage.json`、`pytest_coverage.log` |
| 7 | §5.1 超长函数清单 | 逐字复现，但**漏了 `src/core/models/enhanced_predictor.py::predict` 1159 行@L2688**（全仓第 2 大）、`predict_position` 743@L2861、`fit` 430@L1284 | 补入；该文件正是钉行号型测试 `test_o37_logger_namespace.py` 的 `_EXEMPT` 锚点所在 | AST 全量扫描 |
| 8 | 「CI lint 作用域排除 `src/ai`」（M7） | `ruff.toml:21-30` exclude **不含 `src/ai`**，CI 命令 `ruff check src scripts` 会递归扫（只是命中 0 条） | 「`ci-cd.yml:25-27` **注释与实现漂移**（CI 侧），非生产门禁」 | `ruff.toml`、`ci-cd.yml` |
| 9 | ci-cd.yml lint job 仅 2 门（B1/B2） | 实为 **3 门**：`:29` ruff、`:34` big_file_gate、`:38` `am_gate.py --check`（报告漏提） | 补入第 3 门 | `ci-cd.yml:28-38` |
| 10 | 「运行产物与模板配置分开」= 低风险改进 | 甲（仅 `.gitignore`）使 `check_config_progress_consistency`（`daily_check.py:476-491`）退化为恒 pass；乙（物理迁移）有 4 处假绿/fail-open；27 个 ` M` 消失 = 「运行态回写」可见信号消失 | **不可引用为低风险**；只读盘点提前，实施无限期挂起待拍板 | QA 第 4 部分 + `.tmp/.../p0_runtime_inventory.txt` |

---

## 3. 层 A 只读验证结果（本轮新实测）

| 步骤 | 结果 | 收敛的「待验证」项 |
|---|---|---|
| **V0-1** Git 拓扑 | `remote -v` 空；分支 `fix/dtz-stage1-nonhotpath`；**27 ` M` + 3 `??`**；被跟踪 `models/*.json` **45 个**；4 个密钥文件（`.env` / `email_config.json` / `.jwt_secret` / `.secrets_salt`）均被 `.gitignore` 覆盖且未入库 | 密钥管理 ✅ |
| **V0-2** `.coverage` | `file` 表 **2 行** = `enhanced_predictor.py` + `self_learning.py`；附录 A SQL `fetchone()` = `(1,)` ⇒ **自证命令作废** | 覆盖率产物范围 ✅ |
| **V0-3** AST 双口径 | 231 文件 / `ast.walk` 2624 / 顶层 1499 / 类方法 1121 / 嵌套函数内 4 / **async 1** / parse 错误 0；文本 `def test_` = 2623 ⇒ **差异 100% 定位于 1 个 async** | 2623/2624 口径 ✅ |
| **V0-4** ruff 作用域 | **`ruff check src/` = 0 条**（exit 0）；`ruff check src scripts` = 341 条全在 `scripts/`；两组 E9*/F821 均 **0** | 「341 条 ⇒ 门禁红」证伪 ✅ |
| **V1-1** `data/users.db` | 3 表：`users`(3 行)、`user_sessions`(0 行)、`sqlite_sequence`；`password_hash` 3 个账号**全部 bcrypt**（len=60，未导明文哈希）；角色 admin/user/guest | 账号哈希强度 ✅ 无高危发现 |
| **V1-2** 日志错误抽样 | 昨夜主链 `daily_cycle_run_PROD_20261105.log` = **0 命中**；`pl5_guard.log` 累计 4897 / `cycle_sentinel.log` 1087 为**跨月累计**；两文件 **tail 300 行抽样 0 命中** ⇒ 近期段干净，累计命中须按 O-54 日界切片，不可当「未处理高频错误」 | 抽样结论（标注抽样，非全量 1.2GB） |
| **V1-3** `src/ai` 引用 | **生产 `src/`（排除 `src/ai/` 自身）零引用** ⇒ README「禁止生产导入」声明成立；非生产引用：tests 20、scripts 24、monitor 4、`.workbuddy` 18、results 7（历史导出快照）、`.tmp` 2 | `src/ai` 零生产引用 ✅（静态口径，动态导入未测） |
| **V1-4** scripts 使用率 | `git log --name-only -- scripts/` 去重 **281 个 .py**（当前 291 个）⇒ ≈96.6% 曾在提交历史出现；**非 301 份逐审**，结论标注「被提交口径」 | 使用率（部分收敛） |
| **V1-5** Docker 静态 | 见勘误 #2；`docker-compose.yml` **无 `command`/`healthcheck` 覆写** ⇒ 沿用 Dockerfile CMD/HEALTHCHECK | 静态口径冲突 ✅（构建/运行仍待验证） |
| **V1-6** KB 闭环（**本轮最高价值**） | 见 §3.1 | O-126 决策污染状态 ✅ 已改写 |
| **层 B-1**（收尾追加） | 19 个硬门 + 总闸：**344 passed / 31.19s / rc=0**；O-8 哨兵硬失败 **0**；5 个生产根文件数跑前跑后完全一致 | 回归网有效性 + 生产零写入 ✅ 见 §3.3 |
| **层 B-2**（拍板轮追加） | 全量 **2868 passed / 4 skipped / 1519.36s**；覆盖率 **42.60% < 80%（有效证伪）**；wrapper 2400s 超时 `rc=124`；`models/cache/` +12 属设计内 `warn` 豁免 | 覆盖率 ≥80% ✅ 已实测未达标，见 §3.4 / §9.1 |

### 3.1 V1-6：O-126/O-127「复盘→科研闭环未跑通」当前状态

| 检查点 | 历史事故记载（`test_o126_review_kb_reconciled.py:1-23`） | 本轮只读实测 | 判定 |
|---|---|---|---|
| 信封结构 | `publish()` 写 `{data:{...}}`，`research_sweep` 读顶层 `.get("hypotheses")` ⇒ 永远读 `[]` | `review_hypotheses.json` 顶层 `['schema_version','published_at','producer','data']`，`data.hypotheses` = **2 条**（categories: strategy 0 / hyperparam 1 / kg 1）；`artifact_bus.py:180-186 consume()` 返回 `d.get("data", d)` **自动解包**；`auto_scheduler_v8.py:4239` 已改走 `_bus.consume(...)`，且 `:4227-4236` 源码注释明确记录 **O-127 于 2026-11-01 修复** | ❌ 缺陷**已修**，当前闭环读取路径成立 |
| `kg_attribution.json` | `KeyError(0)` 被静默吞 ⇒ 停更 2.5 个月 | `logs/review_kb/kg_attribution.json` mtime = **2026-11-06 01:21:06**（昨夜刚更新，7479B） | ❌ 「停更」当前不成立 |
| 超参提案污染 | CausalTracker 伪崩塌 → 41 条 q<0.05 → **2 条 `lockable:True`** 提案 | `review_hyperparam_proposals.json`：`proposals` **n=0 / lockable=0**；`signal_summary.n_significant_links=0`；`note` 明示「无显著信号时仅保留 baseline_anchor，不伪造参数」 | ❌ 当前无污染提案 |
| 对账进度 | 22/217 期 hits 全 0（连续 8 期） | `knowledge_base.json`：`n_inferences=221`、`n_reconciled=221`、`built_at=2026-11-05 23:11:56` | ✅ 对账已覆盖全部 221 期 |
| 策略命中率 | 0.5189（真值 0.7825） | `rolling_window.json`: `ok=true`、`n_total=7770`、`summary.alert_windows=21/50`；**3 个策略的 `hits` 字段仍全 0**；0.5189/0.7825 本轮**未复现也未证伪** | ⚠️ 保留观察，不标已验证 |

**结论**：架构师 R2 的「数值/决策污染比 Docker 高一个量级」是**基于回归锁 docstring 的历史事故**；本轮运行态证据显示主要缺陷已修、产物新鲜、无污染提案。应把 R2 从「当前高风险」降级为「**历史事故已修，回归锁持续守护**」，并把「策略 `hits` 全 0 与命中率口径」列为后续只读专项复核点。**不得**把历史事故记录当作当前生产缺陷引用。

### 3.2 回归网双向失效（团队合成，最高优先级元结论）

| 方向 | 机制 | 后果 |
|---|---|---|
| **假红** | 钉行号锁 `test_o37_logger_namespace.py:62-114`（`:68-71`/`:76-79` 两次真实行号漂移实证）、逐字锁 `test_o126_review_kb_reconciled.py`、`PYTEST_CRITICAL_FILES` 加载期存在性断言、U5 回归锁 | 22:45 硬门 GATE_BLOCK ≈ 跳过一整轮（≈23h） |
| **假绿** | `ISOLATION_TARGET_MODULES` 反射断言因 `production_roots()` 不含新目录而静默恒真、O-8 哨兵盲区、`test_data_version_manager_never_touches_production:217-218` 的 `before==after` 恒真、`check_config_progress_consistency` 物理迁移后 fail-open 永久 skip | 带病放行 |

⇒ 报告 §7「阶段一先 `ruff --fix` 103 条 + 更新基线 + 拆文件」属**高风险写入式改动**；而 341 条本就不构成生产阻断，**不存在紧急修绿的正当性**。统一口径：**评估报告 §7.1(:342)/B2(:299) 的全量 `--fix` 建议 vs 项目既有硬约束（`skill-draft-pl5-daily-recheck.md` §6.1/:117、§8/:175「ruff 只 check，绝不 --fix」）冲突**；`pre_cycle_deep_audit.py:444-466` 的 `_repair_ruf100()` 是仅 RUF100、纯注释删除、timeout=120 的窄口径修复，与全量 `--fix` 不是一回事（本轮 RVR 修复 0 未触发）。

### 3.3 层 B-1：硬门 + 总闸实证（收尾追加）

按 QA 第 3 部分层 B-1 执行，**不跑全量 pytest、不带 `--cov`**。脚本 `.tmp/audit_recheck_20261106/run_hard_gate.py` 用 AST 从 `scripts/daily_check.py` 提取 19 个 `PYTEST_CRITICAL_FILES`（不 import `daily_check`，避免加载期副作用），并：

- 首选防线 `build_clean_env()`（`scripts/run_audit_clean.py:180-191`）剥离 `PYTHONPATH` 与全部 `CODEBUDDY_SAFE_DELETE_*`；
- 第二防线 `CODEBUDDY_SAFE_DELETE_BULK_THRESHOLD=100000`（守卫仍在时抬阈值，**两条防线不可混为一条**）；
- `PYTHONDONTWRITEBYTECODE=1` / `PYTHONUTF8=1` / `-p no:cacheprovider` / `--basetemp=<.tmp>` / `-o log_file=<.tmp>` / `COVERAGE_FILE=<.tmp>`；
- ⛔ 不带 `--cov`（硬门子集测覆盖率会假红，是分两步各测各的，非放宽门限）。

| 判据 | 结果 |
|---|---|
| 退出码 / 用例 | **rc=0 / 344 passed in 31.19s**（19 个文件；总闸 `tests/unit/test_production_write_isolation.py` 已执行） |
| O-8 生产零写入哨兵 | **硬失败项 0 / 共享写槽追加 4 / 观察 0**（4 个是 guard/keepalive/alert_state 的 live 槽，属常驻进程正常追加） |
| 5 个生产根文件数 | logs 1297 / models 2431 / data 339 / health 16 / config 27 —— **跑前跑后完全一致** |
| 新增 / 删除文件 | **0 / 0**（`b1_result.json` 的 `new_files_in_prod_roots` / `gone_files_in_prod_roots` 均为空） |
| `git status --porcelain` | B-1 跑前跑后**零差异**；之后唯一差异是 `README.md` 的有意修订（`diff` 输出 `0a1 > M README.md`） |
| 关键回归锁 | `test_ruff_f821_gate.py::test_src_tree_has_zero_f821` **PASSED** ⇒ 再次印证 `src/` 无 F821 |

⇒ **回归网有效且 B-1 执行生产零写入**，满足「先跑只读验证集确认回归网有效 → 再评估写入式修复」的前置条件。B-2 全量覆盖率随后由客户拍板执行（见 §3.4）。

### 3.4 层 B-2：全量覆盖率实测（客户拍板 ①，11:07–11:47）

脚本 `.tmp/audit_recheck_20261106/run_coverage_gate.py`：环境纪律与 B-1 完全一致（`build_clean_env()` 首选 + `CODEBUDDY_SAFE_DELETE_BULK_THRESHOLD=100000` 第二防线 + `PYTHONDONTWRITEBYTECODE=1` + `-p no:cacheprovider` + `--basetemp`/`-o log_file`/`COVERAGE_FILE` 全重定向），命令 `pytest tests -q --cov=src --cov-fail-under=80 --cov-report=term-missing --cov-report=json:<.tmp>`。**门限 80 一字未改**。

| 层 | 真值 | 判读 |
|---|---|---|
| **测试套件** | `2868 passed, 4 skipped, 3617 warnings in 1519.36s (0:25:19)` | ✅ **全绿**；`pytest` 本体完整跑完并打印 summary + `Coverage JSON written to file`，耗时 1519.36s **未超 `PYTEST_FULL_TIMEOUT_S=1900` 内部预算** |
| **覆盖率（有效证伪）** | `covered 25048 / statements 58795 / missing 33747 / excluded 108` = **42.6023%（显示 43%）**；`coverage.json` 完整 2,835,035 B / **308 文件**；`FAIL Required test coverage of 80% not reached. Total coverage: 42.60%` | ✅ **80% 门限不达标，是 QA 定义的有效证伪**，不是测试失败。报告 §5.5「无法证实」升级为「**已实测：未达标，差 37.40pp**」。⛔ 绝不调低门限、不缩小 `--cov` 作用域、不跳过总闸 |
| **wrapper（诚实边界）** | `rc=124 / duration 2400.39s / timeout_s=2400 / TIMEOUT_2400s` | ⚠️ `pytest` 打印完 summary 后进程**未在 2400s 内退出**（推测并行 worker / 非守护线程收尾挂起，**未确证**），`subprocess.run(timeout=2400)` 触发 `TimeoutExpired` ⇒ rc=124 是 **wrapper 收尾超时，不是 pytest 退出码、不是用例失败**。按 QA 纪律「>1900s 或 degraded ⇒ INCONCLUSIVE、不可外推生产门禁」，故本结论**只作 CI 纸面门限的事实核验，不外推 22:45 P3 裁决**；`pre_cycle_deep_audit.py` 的 P3 体检本身不带 `--cov`，本就不受此项影响 |
| **覆盖率分布** | **53 个文件 0%**（`src/core` 41 / `src/agents` 6 / `src/ai` 2 / `src/research` 2 / `src/utils` 2）；37 个文件 100%、106 个 ≥80% | 零覆盖集中在 `src/core` 的自适应/课程学习/协调层与 `src/ai` 归档层 ⇒ 若未来治理，优先「剔除未加载模块」而非「为凑 80% 补无效测试」 |
| **生产根快照** | logs 1297→**1297**、models **2431→2443**、data 339、health 16、config 27；新增 **12** / 删除 **0** | ⚠️ 见下「`models/cache/` 写入定性」 |
| **超时后残留** | PowerShell `Get-CimInstance Win32_Process`：仅 10/31 起常驻 `pl5_keepalive.py`(3552) / `pl5_guard.py`(3824)，**无任何 pytest 子进程残留** | ✅ kill 已收干净，不污染生产 |

**12 个 `models/cache/` 新增的准确定性（不得虚报为「零写入」）**：文件为 `models/cache/{1a,25,3a,40,89,9e,a2,a4,a7,dd,e4,f6}/*.cache`，各 1628 B，mtime **11:12:09 / 11:19:28–31**（落在 B-2 运行窗口内）；`pytest_coverage.log` 同刻有 `[FE-FP] ... V10.0 特征工程开始`、`PL5PredictorV9 所有子模型训练完成` ⇒ 由**全量套件中的训练用例**触发 U5 内容寻址前缀缓存写入。三点定性：

1. `.gitignore:46 /models/*` 忽略 ⇒ 不进 `git status`；快照的 +12 是**文件集合**口径，不是 tracked 改动。
2. `tests/conftest.py:993` `sentinel_classify()` 把 `models/cache/` **硬编码归为 `warn`（观察）而非 `hard`** ⇒ O-8 报「硬失败项 0 / 共享写槽追加 4 / **观察 13**」属**设计内豁免**，不是隔离网失效、不是假绿。
3. 但它确实意味着：**B-1 的「零新增零删除」只成立于 19 个硬门文件，不能外推到全量套件**。⛔ 本轮未清理这 12 个缓存（内容寻址、可复用、非状态文件；`backups/` 亦未动），列为 L1 观察项：若后续要把「全量 pytest 生产零写入」作为硬承诺，需先把 `models/cache/` 纳入 basetemp 重定向或显式豁免台账。

⇒ **报告 §8 的第 9 项「真实覆盖率 ≥80%」收敛为「已实测未达标」**；待验证项由 6/9 → **7/9**，仅剩「非根 cwd 日志落点」（`schtasks` 被会话安全策略拒绝）与「Docker 构建/启动」（已裁决不做，静态冲突已核、运行态仍未验证）。

---

## 4. P0-1 运行态只读盘点（回退锚点）

| 项 | 值 |
|---|---|
| `git status --porcelain` | **27 ` M` + 3 `??`** |
| modified JSON 可解析性 | **27/27 全部 `json.load` 成功，0 错误** |
| `config/scheduler_config_v8.json` | `last_completed_period = "2026295"`、`skip_recovery = True`（回退锚点） |
| `logs/restart_cap.json` | `{"restart_day":"2026-11-05","restart_count":1,"corrupt_events":0,"last_restart_at":"2026-11-05T23:10:50"}` |
| 密钥 | 4 个敏感文件被 `.gitignore` 覆盖且 `git ls-files` 未入库 |
| 回退边界 | 无远端、禁 push、无 CI/PR 基线；`git checkout` **回不了** `last_completed_period` 与 26 个 `models/*.json`；`models/feature_versions/latest.json` 是符号链接、`enhanced_predictor_v10.pkl` 逐夜回写 ⇒ 镜像构建即过期 |

⇒ 任何写入式改动前，此表即为必须重新采集的锚点；**「git revert 可回退」在本仓库不普遍成立**。

---

## 5. README 三处文档-实现修订（已执行 · 唯一已确认零回归面）

**执行依据**：架构师末轮自查 + QA 关闭前补报两轮独立确认 —— 纯文档标注不引入写路径常量、不新增目录、不读 `.md`、不进 `production_roots()` 判定、不触发 `check_config_progress_consistency` 的 skip、不撞 o37（只 `rglob("*.py")`）、`ci-cd.yml` 无文档一致性校验、`.dockerignore:49-50` 已排除 `*.md`/`docs/`。客户随后授权「自主按最优方案收尾完善」⇒ 批次 4 由「只出清单」升级为**落笔执行**。

| # | 修订前 | 修订后 | 真源 |
|---|---|---|---|
| 1 | `README.md:13` 称 `PL5_DailyCycle`「每日 23:16」拉起 | 周期锚点 **23:01** + 22:45 `PL5_PreCycleAuditGate` 判 `GATE_PASS` 后 guard/keepalive 自愈拉起；注明 `PL5_DailyCycle` 常驻 `Disabled`、`267011` 属预期 | `logs/pl5_guard.log` 22:45:58 首 defer → 11-05 **23:10:50** `launched pl5_daily.py pid=2784`（restart #1/6）；日界按 O-54 用 `tail -n 3000` 切片 |
| 2 | `README.md:14` 称「按 **26 任务依赖图**顺序执行」 | 「主链 **26 步**（`workflow_state.tasks`）、任务映射 **30 项**（`task_map`，含非逐期挂载处理器，两者口径不同）」 | `results/pre_cycle_audit_20261105.md:88` `task_map=30 custom_tasks=19` / `ALL_SELFCHECK_PASS`；`logs/workflow_state.json` tasks=26 |
| 3 | 无 Docker 段落 | 新增「## 部署形态说明」：生产 = Windows 计划任务 + 本地 venv；Docker/compose 为**实验路径非生产部署物**；点名 `CMD` 归档层、`HEALTHCHECK` 缺 curl、`.dockerignore` 与 `volumes: .:/app` 口径不一致 | `Dockerfile:41-42/:45`、`docker-compose.yml:13`、`.dockerignore:24-38` |

**完整 diff**（`git diff -- README.md`，+15/−2，未提交）：

```diff
@@ -10,8 +10,11 @@
-- **日循环**：Windows 计划任务 `PL5_DailyCycle`（每日 23:16）拉起 `pl5_daily.py schedule --once`；
-  由 `src/app/auto_scheduler_v8.py` 作为**唯一执行器**按 26 任务依赖图顺序执行，上游失败自动阻断下游（`BLOCKED`）
+- **日循环**：周期锚点 **23:01**；启动前审计门 `PL5_PreCycleAuditGate`（22:45）判定 `GATE_PASS` 后，
+  由 guard/keepalive 自愈拉起 `pl5_daily.py schedule --once`（`PL5_DailyCycle` 计划任务常驻 `Disabled`，
+  `267011` 属预期）。`src/app/auto_scheduler_v8.py` 为**唯一执行器**：主链 **26 步**
+  （`workflow_state.tasks`）、任务映射 **30 项**（`task_map`，含非逐期挂载处理器，两者口径不同）；
+  上游失败自动阻断下游（`BLOCKED`）
@@ -42,6 +45,16 @@
+## 部署形态说明
+
+生产部署是 **Windows 计划任务 + 本地 venv** 的单机单实例形态，靠 `.scheduler_run_lock` 与
+guard/keepalive 保证不并发；日循环由上述 23:01 锚点链路触发。
+
+`Dockerfile` / `docker-compose.yml` 是**实验路径，不作为生产部署物**：镜像 `CMD` 指向已归档的
+`src/ai/api.py`（见「历史遗留说明」），`HEALTHCHECK` 依赖 `python:3.12-slim` 未安装的 `curl`，
+且 `.dockerignore` 与 compose 的 `volumes: .:/app` 口径不一致（全量挂载会覆盖忽略规则）。
+在明确「保留并修复」或「移除」之前，不要把 Docker 写入生产部署链路。
```

**配套只读静态核对**（`.tmp/audit_recheck_20261106/doc_consistency.txt`）：README 声明数字 ↔ `workflow_state.tasks=26` ↔ P1.4 `task_map=30` ↔ `Dockerfile:45` ↔ `docker-compose.yml:13` 全部一致。`grep -c '"task_'` 得 44 是**字面量计数（含注释/文档），非注册数**，已在核对文件中注明；guard 取证按 O-54 用 `tail -n 3000` 切日界，避免全文件首匹配串到 8–9 月。

**副作用**：`git status` 仅新增 ` M README.md` 一项（`diff b1_git_before.txt b1_git_after_readme.txt` = `0a1 > M README.md`）；`_recheck_worktree_drift.py --launch "2026-11-06 10:55"` ⇒ ✅ 无漂移（生产路径 `.py` 0、已进入生产：否）。⛔ 未 commit / push。

---

## 6. 「待验证」项收敛状态

| 报告 §8 项 | 状态 | 依据 |
|---|---|---|
| 真实测试覆盖率是否 ≥80% | ✅ **已实测：未达标（有效证伪）** | B-2 全量 `pytest tests --cov=src --cov-fail-under=80`：**42.6023%**（25048/58795）、`FAIL Required test coverage of 80% not reached`、2868 passed / 4 skipped / 1519.36s；`coverage.json` 完整 308 文件。门限 80 原样未调。⚠️ wrapper 2400s 超时 ⇒ 不外推 22:45 P3（见 §3.4 / §9.1） |
| 单周期 FE 耗时 / 占比 | ✅ **已验证** | `cycle_cost_audit.py --log` 取 `last_cycle`（见勘误 #3）—— 纠正 QA「只读不可收敛」的零实测判断 |
| FeatureCacheManager 命中率 | ✅ **已验证（打点口径）** | `real_feature_engineering`: 51 次 / 49 全量 / **2 缓存命中 = 3.9%**；正确后续动作是核对 `system-audit-2026-10-27.md:351` 已设计的 `[前缀特征缓存] 命中 N / 真实抽取 M` 打点是否落地，而非另加埋点 |
| 从非根 cwd 启动的日志落点 | ⛔ **仍待验证** | `schtasks` 被本会话安全策略（程序黑名单）拒绝；建议改纯单测 `monkeypatch.chdir(tmp_path)` 不落盘 |
| Docker 构建/启动 | ⛔ **仍待验证** | 本轮只收敛到「静态口径冲突」 |
| `logs/` 高频错误 | ✅ **抽样收敛** | 昨夜主链 0 命中；guard/sentinel 累计命中属历史段，tail 300 行 0 命中；**非 1.2GB 全量** |
| `data/users.db` 账号安全 | ✅ **已验证** | 3 表 / 3 用户全 bcrypt / sessions 0 行（未导明文哈希） |
| `scripts/` 301 个实际使用率 | ✅ **部分收敛** | 281/291 个 .py 曾在提交历史出现（≈96.6%，被提交口径），非逐份审查 |
| `src/ai` 是否零生产引用 | ✅ **静态口径已验证** | 生产 `src/` 0 处；tests 20 / scripts 24 / monitor 4；动态导入未测 |

---

## 7. 未执行项与理由（诚实边界）

| 未执行 | 理由 |
|---|---|
| 任何 `.py` 改动 / `ruff --fix` / `--snapshot` / 拆文件 | 撞钉行号锁、逐字锁、`PYTEST_CRITICAL_FILES` 加载期断言、U5 回归锁 ⇒ 假红 → GATE_BLOCK ≈23h；而门禁本就不阻断生产，无正当性 |
| P3 生产 `.py` 切换（Batch 1+）与运行态配置切换（S1–S3） | 客户已拍板，但 43 条 `state_registry.yaml path:` + 3 个硬编码读取点 + conftest 豁免表 + 哨兵根 + 46 个隔离模块须**同批**修改，且直接关联 22:45 GATE_BLOCK ⇒ 需独立窗口、每批三件套；本轮只完成阶段 0 / S0 的设计、基线与备份 |
| `models/cache/` 的 12 个新增缓存文件清理 | 内容寻址、可复用、非状态文件，且 `conftest.py:993` 已硬编码归 `warn`；⛔ 未经确认不清理（`backups/` 同） |
| 运行态配置分离（甲/乙） | 甲有静默语义退化、乙有 4 处假绿/fail-open；27 个 ` M` 消失 = 可见信号消失，属风险转移 |
| Docker 修入口 / 探活 / `.dockerignore` | 生产不走 Docker；且 compose `volumes: .:/app` 使 `.dockerignore` 修改在 compose 路径下近乎无效 ⇒ 需先决定 Docker 存废，另立项 |
| 缓存共享 / 单例化 | ⛔ 矩阵级缓存永久否决、171 列契约、`engineer.py:2396` 确定性注释三重红线；收益为 U5 已兑现账目 |
| commit / push / `backups/` 清理 | 红线：仅本地维护、无远端；`backups/` 未经确认不动 |

---

## 8. 建议的后续决策（按性价比）

| 序 | 动作 | 改 `.py` | 状态 |
|---|---|---|---|
| P0-0 | 本报告作为「报告勘误表」交付并引用 | ❌ | ✅ 已完成 |
| P0-1 | 运行态只读盘点锚点（§4） | ❌ | ✅ 已完成 |
| P1 | 层 A 只读验证集 V0/V1 | ❌ | ✅ 已完成 |
| P1 | **层 B-1 硬门 + 总闸（隔离执行）** | ❌ | ✅ **已完成：344 passed / rc=0 / 生产零写入**（§3.3） |
| P1 | **README 三处文档-实现修订** | ❌ | ✅ **已完成**（§5，含完整 diff 与只读核对；未提交） |
| P2 | 缓存方案**否决 / 降 L0 观察**（只记录零改动） | — | ✅ 结论已定 |
| P4 | 层 B-2 覆盖率实测（真实 `coverage.json`，门限 80 原样） | ❌ | ✅ **已完成**：2868 passed / **42.60% 未达标（有效证伪）** / 308 文件 / 53 个 0% 文件（§3.4） |
| P4' | 覆盖率**治理**（53 个 0% 模块：剔除未加载模块 or 补有效测试） | 少量 | ⏸ 新立项；⛔ 不得为凑 80% 放宽门限或缩小 `--cov` 作用域 |
| P3 | 原 3+4 **合并**为跨周期受控专项：先拆 `email_sender.generate_html_report`（非 `analyze_and_send`），只搬不改，⛔ 不 `--fix`、⛔ 不 `--snapshot` | ✅ | ✅ 阶段 0 完成（锚点基线 + 五批设计）；Batch 1+ 需独立窗口 |
| 挂起 | 运行态配置实施（直接关联 GATE_BLOCK） | ✅ | ✅ S0 完成（34 份备份 + 三阶段设计）；S1–S3 需独立窗口 |
| 另立项 | 可运行 Docker 镜像 | ✅ | ❌ **AI 裁决：不做**（本地单机 Windows 生产，见 §9） |

---

## 9. 客户拍板 1–3 项与第 4 项裁决（收尾）

| 项 | 裁决 / 执行 | 状态 |
|---|---|---|
| **④ 可运行 Docker 另立项** | **不做（AI 决定）** —— 本地单机 Windows 生产，Docker 从未参与且 README 已标注为实验路径；修它需重定义入口语义 / 探活模型 / 运行态目录 / Windows 依赖四者，且 compose `volumes: .:/app` 使 `.dockerignore` 修改近乎无效 ⇒ 收益为零、风险为正 | ✅ 已裁决 |
| **① B-2 全量覆盖率** | 客户拍板 ⇒ 已执行 `.tmp/audit_recheck_20261106/run_coverage_gate.py`：`build_clean_env()` + 两条防线 + 全重定向，`--cov=src --cov-fail-under=80`（**门限原样**）。**结果：2868 passed / 4 skipped / 1519.36s；覆盖率 42.60% < 80%（有效证伪）；wrapper 2400s 超时 rc=124 属收尾挂起、不外推 P3** | ✅ **已完成**（结论见 §9.1 / §3.4） |
| **② P3 瘦身专项** | 客户拍板 ⇒ **阶段 0 已完成**：锚点快照工具 + 首次基线（o37 豁免 14 / 硬门 19 / 隔离模块 46 / 大文件基线 6 项 / `state_registry` 43 条 path / 契约锁 md5 / 12 个巨型函数行数）+ 五批「只搬不改」实施设计与每批三件套验收。生产 `.py` 改动留 Batch 1（需先建字节级 HTML oracle + 独立窗口） | ✅ 阶段 0 |
| **③ 运行态配置实施** | 客户拍板 ⇒ **S0 已完成**：27 个运行态文件只读盘点、**34 份带 md5 备份**、甲/乙风险矩阵、S1 影子目录 → S2 双写+替代监控 → S3 才切真源的三阶段设计与回滚预案。实际切换不在本轮（43 条 `path:` + 3 个硬编码读取点 + conftest 豁免表 + 哨兵根 + 隔离模块须同批，且直接关联 22:45 GATE_BLOCK） | ✅ S0 |

**设计文档**：`deliverables/engineering-assurance/pl5-p3-refactor-plan-2026-11-06.md`、`pl5-runtime-state-governance-plan-2026-11-06.md`。

### 9.1 B-2 结论回填（真源 `.tmp/audit_recheck_20261106/b2_result.json` + `coverage.json`）

| 字段 | 值 |
|---|---|
| `rc` / `verdict` | **124** / `BELOW_80_VALID_CONCLUSION` |
| `duration_s` / `timeout_s` / `internal_budget_s` | **2400.39** / 2400 / 1900 |
| `cov_totals.percent_covered` | **42.6023%**（`percent_covered_display` = 43） |
| `covered_lines` / `num_statements` / `missing_lines` / `excluded_lines` | 25048 / 58795 / 33747 / 108 |
| `cov_fail_under` | **80（原样，未下调）** |
| `prod_root_counts_before → after` | logs 1297→1297、models **2431→2443**、data 339→339、health 16→16、config 27→27 |
| `new_files_in_prod_roots` / `gone` | **12**（全部 `models/cache/*.cache`）/ **0** |
| 用例 | `2868 passed, 4 skipped, 3617 warnings in 1519.36s (0:25:19)` |
| 判定行 | `FAIL Required test coverage of 80% not reached. Total coverage: 42.60%` |

**三层判读（避免把 rc=124 误读成用例失败）**：

1. **覆盖率数值层 = 有效证伪，可引用**。stdout 有完整 summary 与 `Coverage JSON written to file`，`coverage.json` 完整落盘（2.83 MB / 308 文件 / 11:32 写完），覆盖率插件明确判 FAIL ⇒ 「CI 的 `--cov-fail-under=80` 会红」是**已验证事实**；报告 §5.5 的「80% 无法证实」升级为「**实测 42.60%，差 37.40pp**」。⛔ 未调低门限、未缩小 `--cov=src`、未跳过总闸。
2. **wrapper 层 = INCONCLUSIVE，不外推生产门禁**。`rc=124` 来自 `subprocess.run(timeout=2400)` 的 `TimeoutExpired`（stderr = `TIMEOUT_2400s`），pytest 本体 1519.36s 已跑完且 < 1900s 预算；推测为并行 worker / 非守护线程收尾未退出（**未确证**）。按 QA 纪律「>1900s 或 degraded ⇒ INCONCLUSIVE」，本结论**不外推** 22:45 P3 裁决；且 `pre_cycle_deep_audit.py` 的 P3 体检本身不带 `--cov`，真门禁不受影响 ⇒ **仍不构成生产阻断**。
3. **生产根层 = 非零写入，但属设计内豁免**。12 个 `models/cache/*.cache`（各 1628 B，mtime 11:12/11:19）由训练用例触发 U5 内容寻址缓存；`.gitignore:46` 忽略 ⇒ 不进 `git status`；`conftest.py:993` 硬编码归 `warn` ⇒ O-8「硬失败 0 / 观察 13」成立。**⛔ 不得把 B-1 的零写入外推到全量套件**。超时后 PowerShell 复核：仅 10/31 常驻 guard/keepalive，**无 pytest 子进程残留**。

**后续建议**：① 若要把「全量 pytest 生产零写入」写成硬承诺，先把 `models/cache/` 纳入 basetemp 重定向或显式豁免台账（L1 观察项）；② 覆盖率治理单独立项，优先处理 `src/core` 41 个 0% 模块中「确认未被加载」的部分，⛔ 不为凑数补无效测试；③ 复跑时可把 wrapper `timeout` 提到 3000s 并加 `start_new_session` + 进程组 kill，以消除收尾挂起带来的 rc=124。

---

## 附录 A：验证产物清单

`.tmp/audit_recheck_20261106/`：`v0_git.txt`、`v0_coverage.txt`、`v0_ast_diff.json`、`v0_ast_text_compare.txt`、`v0_ruff_src.json/.err`、`v0_ruff_all.json/.err`、`v1_usersdb.txt`、`v1_usersdb_hash_prefix.txt`、`v1_logs_sampling.txt`、`v1_logs_error_types.txt`、`v1_src_ai_refs.txt`、`v1_scripts_usage.txt/.txt_count`、`v1_docker_static.txt`、`v1_kb_closure.txt`、`v1_kb_closure_final.txt`、`v1_kb_consume_callsite.txt`、`p0_runtime_inventory.txt`；收尾追加 `run_hard_gate.py`、`b1_result.json`、`b1_pytest_out.txt`、`b1_git_before.txt`、`b1_git_after_readme.txt`、`b1_roots_before.json`、`pytest_hardgate.log`、`doc_consistency.txt`；拍板轮追加 `run_coverage_gate.py`、`b2_result.json`、`b2_pytest_out.txt`、`coverage.json`(2.83 MB / 308 文件)、`pytest_coverage.log`(1.62 MB)、`p3_anchor_snapshot.py`、`p3_anchor_baseline.json`；备份 `.tmp/backup_runtime_state_20261106/`（34 份带 md5 + `_manifest.json`）。设计文档 2 份见 §9。

## 附录 B：本轮副作用

- 写入清单 = 本报告（md + html）+ 2 份设计文档、`.tmp/audit_recheck_20261106/` 验证产物、`.tmp/backup_runtime_state_20261106/` 34 份备份、**`README.md` 三处文档修订（+15/−2，未提交）**；`logs/cycle_cost_audit.json` 由前置复检（09:38）覆盖，属审计产物非生产状态。
- **B-1**：`build_clean_env()` + 全重定向 ⇒ 5 个生产根文件数完全一致、**零新增零删除**、O-8 硬失败 0；`git status` 跑前跑后零差异，唯一 ` M README.md` 发生于 B-1 之后。
- **B-2**：`models` 根 **2431→2443（+12 个 `models/cache/*.cache`，各 1628 B）**，logs/data/health/config 四根不变、删除 0；O-8 硬失败 0 / 观察 13（`conftest.py:993` 设计内豁免）。⛔ 未清理这 12 个缓存，未触碰 `backups/`。`git status` 仍为 28 ` M` + 7 `??`（`??` 全为交付物 md / 原始评估报告，新增 2 份设计文档）。
- 未新增任何 `.py` / 生产配置 / 权重 / 锁改动；`_recheck_worktree_drift.py --launch "2026-11-06 11:49"` ⇒ ✅ 无漂移（生产路径 `.py` **0**、已进入生产：**否**）；guard 正常（`today's cycle already succeeded` + keep-alive alive）；PowerShell 复核无 pytest 子进程残留。
- 未触碰 `backups/`（mtime 仍 11-02 06:40）、`users.db` 数据（仅 `mode=ro` schema 与算法前缀）、未导出任何凭据或明文哈希；⛔ 未 commit / push。

---

**总判定**：报告**静态事实层可引用、定性层须按 §2 勘误改写**；§8 的 9 项「待验证」收敛 **7 项**，仅剩 2 项（非根 cwd 日志落点 / Docker 构建启动，后者已裁决不做）。三轮执行额外完成：README 三处修订（+15/−2）、层 B-1 硬门实证（344 passed / 零写入）、**层 B-2 全量覆盖率实测（2868 passed / 42.60% 未达标 = 有效证伪 / 门限 80 原样）**、P3 阶段 0 与运行态 S0 的设计 + 备份；第 4 项 Docker 由 AI 裁决不做。**当前不存在任何生产阻断**：`ruff check src/` 0 条、22:45 真门禁 GATE_PASS、覆盖率 80% 门只在永不执行的 CI 上、P3 体检本身不带 `--cov`。⛔ 不为凑指标下调任何门限；后续任何写入式 `.py` 改动须先证明回归网有效且生产零写入（B-1 已实测满足，B-2 的 `models/cache/` 属设计内豁免、非失效）。**覆盖率治理若立项，优先剔除 `src/core` 41 个 0% 中确认未加载的模块，不得为凑 80% 补无效测试。**
