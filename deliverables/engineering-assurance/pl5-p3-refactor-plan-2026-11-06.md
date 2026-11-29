# PL5 P3 跨周期巨型结构瘦身专项 · 实施设计与前置清单

- **生成时间**：2026-11-06 11:1x
- **授权**：客户拍板「剩余待拍板」①②③ 项（本文件对应 ② P3）
- **状态**：**阶段 0 已完成**（锚点基线 + 本设计 + 保护网判据）；**生产 `.py` 改动留待 Batch 1，需独立窗口**
- **依据**：`deliverables/engineering-assurance/pl5-architecture-audit-recheck-2026-11-06.md` §3.2/§7/§8 + software-company 团队两轮评审

---

## 0. 为什么阶段 0 不搬代码（明确边界）

| 约束 | 说明 |
|---|---|
| **B-2 全量覆盖率已跑完**（11:07–11:47） | 客户拍板项 ① 结论：2868 passed / 覆盖率 **42.60% < 80%（有效证伪）** / wrapper 2400s 超时不外推 P3。设计阶段与之同期，不能让 `src/` 改动污染收集；**结论落地后仍需独立窗口**（跨周期纪律 + 字节级 oracle 两条约束独立成立） |
| **字节级 oracle 尚未建立** | `generate_html_report`（375 行 f-string 模板）外置必须逐字节证明等价；现有 `tests/unit/test_report_html_injection_n4.py` 只锁「HTML 已闭合」，不锁渲染内容 |
| **跨周期纪律** | 改 `.py` 默认下一周期 22:00 生效，需留一整轮观察；团队明确「先做前置清单，再在空窗期分 N 批推进」 |
| **回归网双向失效** | 假红（钉行号/逐字锁/加载期断言）→ GATE_BLOCK ≈23h；假绿（隔离模块/哨兵盲区）→ 带病放行 |

⇒ 阶段 0 交付**可执行工具 + 基线 + 分批计划**，把「改动面前置清单」从文档升级为机器可比对。Batch 1 起每批只搬不改、每批三件套验收。

---

## 1. 锚点基线（机器可读，已固化）

工具：`.tmp/audit_recheck_20261106/p3_anchor_snapshot.py`（纯只读）
基线：`.tmp/audit_recheck_20261106/p3_anchor_baseline.json`

| 锚点 | 实测 | 为何必须在每批改动前后比对 |
|---|---|---|
| `tests/unit/test_o37_logger_namespace.py::_EXEMPT` | **14 条** `(文件, 行号, 字面量)` | 增删行即 `test_exemptions_are_live` 假红；历史两次真实事故：2026-10-24 下移 6 行、2026-11-05「全仓 ruff 归零」上移 2 行 |
| `scripts/daily_check.py::PYTEST_CRITICAL_FILES` | **19 项** | 加载期存在性断言，删/移任一测试文件 ⇒ `FileNotFoundError` ⇒ daily_check 不可用 ⇒ P3 失败 ⇒ GATE_BLOCK |
| `tests/conftest.py::ISOLATION_TARGET_MODULES` | **46 项** | 参数化 `test_isolation_target_module_importable` 属硬门；模块路径改名须同批同步 |
| `scripts/lint/big_file_baseline.json` | **6 项**（6927 / 4797 / 4319 / 2837 / 2813 / 2276） | 拆出行数变化会改变 GREW / NEW-GIANT 判定；`big_file_whitelist.txt` **当前不存在** |
| `config/module_archive_overrides.yaml` | 已记 md5 | 退役/搬迁模块须同步台账，否则复现「退役未同步消费者」 |
| `config/state_registry.yaml` | **43 条 `path:`** | 运行态状态文件路径契约（见另一份治理设计） |
| 契约锁死区 | `auto_scheduler_v8.py:1962-1966` 附近 `load_contract_lock()` 存在即 return | 动特征配置 / 拆 `task_train` 可能复活死区；`models/feature_versions/CONTRACT_LOCK.json` 已记 md5 |
| `src/app` 顶层目录 | `['__pycache__', 'scheduler']` | `test_no_unscanned_top_level_py_dir` 只扫**顶层**目录 ⇒ 新增 `src/app/report/` 属二级目录，**不触发**；但仍须记录 |
| N-4 HTML 回归锁 | `tests/unit/test_report_html_injection_n4.py` 已记 md5 | `generate_html_report` 返回**已闭合完整 HTML**，模板外置后必须保持 |
| 巨型函数清单 | 12 个，最长 `analyze_and_send` 1260@L545、`enhanced_predictor.predict` 1159@L2688、`predict_position` 743@L2861、`task_final_prediction` 642@L7370 | 报告 §5.1 漏了 `predict` 系列；每批搬迁前后比对行数与起始行 |

---

## 2. 分批计划（只搬不改，每批独立可回退）

| Batch | 目标 | 改动文件 | 风险 | 前置 |
|---|---|---|---|---|
| **0（✅ 已完成）** | 锚点基线 + 本设计 + 保护网判据 | 仅 `.tmp/` 与本 `.md` | 零 | — |
| **1** | `email_sender.generate_html_report` HTML 模板外置为 `.html` + `string.Template` | `src/app/email_sender.py`、新增 `src/app/report/*.html` | 中（渲染等价） | 先建**字节级 oracle**：固定输入下旧函数输出 hash，落 `.tmp/`；`test_report_html_injection_n4.py` 全绿 |
| **2** | `analyze_and_send`（1260 行）按「取数 / 推理 / 渲染 / 发送」拆 4 个内部函数（**同文件内**，不换模块路径） | `src/app/analyze_and_send.py` | 中高（主链 step16） | Batch 1 稳定一轮；不改签名、不改 `workflow_state` 任务名 |
| **3** | `task_final_prediction`（642）/ `task_train`（537）搬到 `src/app/scheduler/tasks/`（**复用既有 `scheduler/` 包**，不新增顶层目录） | `src/app/auto_scheduler_v8.py` | **高**（契约锁死区 + o37 L80 锚点 + 字符串 `getattr` 任务注册） | 需「输入契约 + 依赖门控」单测；⛔ 不动 `auto_scheduler_v8.py` 顶部导入（会漂移 o37 L80） |
| **4** | `enhanced_predictor.predict`(1159) / `predict_position`(743) | `src/core/models/enhanced_predictor.py` | **最高**（o37 147/150 锚点 + 171 列契约） | 独立立项 + 影子 A/B；本专项默认**不做**，降 L0 观察 |
| **5** | ruff E402 与 5 个超基线文件治理 | `scripts/` 为主 | 中 | ⛔ 只 `check` 绝不 `--fix`；⛔ 不 `--snapshot` 抬基线；whitelist 需新建并逐条写理由 |

**顺序理由**：Batch 1→2 是应用层、不碰契约/不碰 o37 锚点；Batch 3 才碰调度器；Batch 4 风险最高故排在最后且默认不做。Batch 3 与 5 改的是同一批文件头/行数/锁，**必须同批规划**（团队结论）。

---

## 3. 每批验收三件套（不可省略）

| # | 动作 | 判据 |
|---|---|---|
| 1 | `venv/Scripts/python.exe -m py_compile <全部改动 .py>` | 全部 OK |
| 2 | `scripts/pre_deploy_smoke.py` | exit 0 |
| 3 | 定向 pytest（含 `test_report_html_injection_n4.py` / `test_o37_logger_namespace.py` / `test_o126_review_kb_reconciled.py` / `test_p0_zero_change.py` / U5 回归锁） | 全 PASS；`test_exemptions_are_live` 若假红 ⇒ **同步行号 + 注记**（参照 `_EXEMPT` 注释的两次历史格式），⛔ 禁删豁免 |
| 4 | 总闸 `tests/unit/test_production_write_isolation.py` | 已验证可复用隔离脚本 `.tmp/audit_recheck_20261106/run_hard_gate.py`（B-1 实测 344 passed / 生产零写入） |
| 5 | 全量回归（干净 env + `CODEBUDDY_SAFE_DELETE_BULK_THRESHOLD=100000`） | 见 ① B-2 的 `run_coverage_gate.py` 模板 |
| 6 | `p3_anchor_snapshot.py` 前后 diff | 除预期搬迁项外，`_EXEMPT` 行号 / 19 项硬门 / 46 项隔离模块 / 契约锁 md5 **不得变化** |
| 7 | `scripts/_recheck_worktree_drift.py --launch "<下一周期时刻>"` | ✅ 无漂移；记录生产 `.py` 改动数 |
| 8 | 生产健康 | `logs/pl5_guard.log` 持续 `pipeline alive`/`keep-alive alive`；22:45 审计 `pre_cycle_audit_exit.json` exit=0 |

⛔ 时间窗：避开 **22:56–23:25**；改动默认下一周期 22:00 生效；⛔ 禁自动 commit（无远端、禁 push）。

---

## 4. 回滚

- 单批 `git checkout -- <本批文件>`（代码可回）；但**新增目录/模块路径**须同步回滚 `ISOLATION_TARGET_MODULES`、`PYTEST_CRITICAL_FILES`、`module_archive_overrides.yaml`，否则回退后 22:45 审计仍红 ⇒ 回退不是单文件操作。
- 运行态不可回：`config/scheduler_config_v8.json` 的 `last_completed_period` 与 26 个 `models/*.json` 不受 git 控制；回滚配置可能连带回滚进度 ⇒ 重跑或跳过一整轮。
- 每批前必须重新采集 `.tmp/audit_recheck_20261106/p3_anchor_baseline.json` 与 27 个运行态文件备份（`.tmp/backup_runtime_state_20261106/`，已生成 34 份带 md5 清单）。

---

## 5. 本轮交付清单

| 产物 | 路径 |
|---|---|
| 锚点快照工具 | `.tmp/audit_recheck_20261106/p3_anchor_snapshot.py` |
| 首次基线 | `.tmp/audit_recheck_20261106/p3_anchor_baseline.json` |
| 本设计 | `deliverables/engineering-assurance/pl5-p3-refactor-plan-2026-11-06.md` |
| 隔离回归模板（Batch 验收用） | `.tmp/audit_recheck_20261106/run_hard_gate.py`（B-1 已实证全绿） |
| 覆盖率模板（Batch 全量验收用） | `.tmp/audit_recheck_20261106/run_coverage_gate.py`（① B-2 本轮执行） |

**下一步建议**：B-2 覆盖率结论已落地（42.60% 未达标、门限 80 原样），可另开独立窗口执行 Batch 1；Batch 1 前先补字节级 HTML oracle。本轮**未改任何生产 `.py`**；覆盖率治理（53 个 0% 模块）应与本瘦身专项分开立项，⛔ 不为凑 80% 补无效测试。
