# PL5 运行态配置与模板分离 · 实施设计与回滚预案

- **生成时间**：2026-11-06 11:1x
- **授权**：客户拍板「剩余待拍板」③ 项
- **状态**：**零风险前置已完成**（全量只读盘点 + 34 份带 md5 备份 + 本设计）；**实际切换不在本轮执行**（理由见 §5）
- **依据**：`pl5-architecture-audit-recheck-2026-11-06.md` §2 勘误 #10 / §4 / §7 + QA 第 4 部分 + 架构师 R5

---

## 1. 现状（本轮实测）

| 项 | 值 |
|---|---|
| `git status --porcelain` | **28 ` M` + 5 `??`**（27 个运行态 / 配置 + `README.md` 文档修订） |
| 运行态 modified | 26 个 `models/*.json` + `config/scheduler_config_v8.json`；**27/27 `json.load` 成功、0 错误** |
| 回退锚点 | `last_completed_period="2026295"`、`skip_recovery=True`、`logs/restart_cap.json = {restart_day:2026-11-05, count:1, last_restart_at:23:10:50}` |
| `config/state_registry.yaml` | **43 条 `path:`** 硬编码 `models/...` / `config/...`（writer/reader/cadence/原子性契约） |
| 硬编码读取点 | `tests/test_param_accumulation.py:119`、`tests/test_fusion_arbitration.py:449`、`tests/conftest.py:483-487`（`ISOLATION_EXEMPT_CONSTANTS` 豁免理由） |
| 密钥 | `.env` / `config/email_config.json` / `.jwt_secret` / `.secrets_salt` 均被 `.gitignore` 覆盖且未入库 |
| 备份 | `.tmp/backup_runtime_state_20261106/` **34 份**（28 modified + 6 个相关消费者/台账），`_manifest.json` 含逐文件 bytes + md5 |

---

## 2. 两种改法的风险矩阵（QA 第 4 部分，本轮复核成立）

| 对象 | 甲：仅 `.gitignore` / `git rm --cached` | 乙：物理迁移到新目录 |
|---|---|---|
| `PYTEST_CRITICAL_FILES`（19 项，全是 `tests/**/*.py`） | 不受影响 | 不受影响；但顺手删/改任一成员 ⇒ `FileNotFoundError` ⇒ P3 失败 ⇒ **GATE_BLOCK** |
| `ISOLATION_TARGET_MODULES`（46 项） | 不受影响 | **高·静默假绿**：`test_production_write_isolation.py:99-122` 断言写路径常量不落生产根，而 `production_roots()`（`conftest.py:501-506`）只有 LOGS/MODELS/DATA/health，**不含 config 与新目录** ⇒ L1 恒真、L2 不再重定向 |
| O-8 哨兵 `SENTINEL_WATCH_ROOTS`（`conftest.py:888`） | 不受影响 | **高·盲区**：新目录不在监视根；`test_data_version_manager_never_touches_production:217-218` 的 `before==after` 恒真失去牙齿 |
| `check_config_progress_consistency`（`daily_check.py:476-491`） | **不红但语义退化**：硬编码读 `config/scheduler_config_v8.json`（`:59`），专治「被跟踪配置被 checkout/stash 回退进度」；移出跟踪后事故前提消失 ⇒ **恒 pass 冗余** | **高·fail-open**：`read_text()` 异常 → 返回 `skip`（`:513-516`「绝不 fail」）⇒ **永久 skip、不报错、不阻塞**（O-131 同族） |
| `state_registry.yaml` | 不受影响（无 git/tracked 字段） | **高·契约漂移**：43 条 `path:` 需全量替换，否则 writer 写旧路径、reader 读旧路径 |
| 3 个测试硬编码读取点 + conftest 豁免表 | 不受影响 | **高**：`FileNotFoundError` / 豁免理由失真；`ISOLATION_EXEMPT_CONSTANTS` 只断言属性存在、不校验路径 ⇒ 又一处静默 |
| `_recheck_worktree_drift.py` | 判定不变（`prod_py` 只认 `.py`，`:157-161`），仅打印值变 | 同左 |
| **信号丢失（两者共有）** | 28 个 ` M` 消失 ⇒「运行态正在回写」可见信号消失；R-4 检查、漂移计数、报告 H6 论证都依赖它 ⇒ **风险转移非消解** | 同左 |

**等级**：甲 **低–中**（唯一实质退化是 progress 检查静默恒 pass）；乙 **高**（4 处假绿/fail-open + 43 条契约漂移 + 3 个硬编码点）。

---

## 3. 推荐方案：三阶段渐进切换（每阶段独立可回退）

| 阶段 | 动作 | 改文件 | 验收 |
|---|---|---|---|
| **S0（✅ 本轮已完成）** | 只读盘点 + 34 份备份 + 本设计 + 锚点基线 | 仅 `.tmp/` / `.md` | 零风险 |
| **S1 影子目录（不切写者）** | 新增 `runtime/state/` 作为**影子只读镜像**：每周期末把 26 个 `models/*.json` + `scheduler_config_v8.json` 快照写入影子目录；生产写者**不变**；把影子目录加入 `SENTINEL_WATCH_ROOTS` 与 `_NONSOURCE_DIRS` | `conftest.py`（+1 根）、`test_o37_logger_namespace.py` 的 `_NONSOURCE_DIRS`、新增一个快照脚本 | 连续 ≥3 轮影子与原文件 md5 一致；总闸 + 硬门 19 项全绿；22:45 审计 exit=0 |
| **S2 双写 + 替代监控** | writer 同时写原路径与影子目录；新增 cadence 核对 + 启动哈希校验，替代「` M` 可见信号」 | `state_registry.yaml` 43 条（**分批、每批 5–8 条**）、`atomic_io` 调用方、`check_config_progress_consistency` 补新监控 | 每批前后 `p3_anchor_snapshot.py` diff；`check_config_progress_consistency` 不得退化为恒 pass；总闸 `hard=0` |
| **S3 才切换真源** | 把 3 个硬编码读取点 + conftest 豁免表指向影子目录；最后才 `.gitignore` / `git rm --cached` 原路径 | `tests/test_param_accumulation.py:119`、`tests/test_fusion_arbitration.py:449`、`tests/conftest.py:483-487`、`.gitignore` | 三件套 + 全量回归 + **连续 1 个完整日循环 26/26** + 22:45 GATE_PASS |

⛔ **禁止**：只改 `.gitignore` 就宣布完成（QA 硬约束）；物理一次性迁移（乙）；在 22:56–23:25 窗口内切换。

---

## 4. 回滚与 GATE_BLOCK 关联

- 代码/配置可回：`git checkout -- <本批>`；但 **`git checkout -- config/scheduler_config_v8.json` 会连带回滚 `last_completed_period`** ⇒ 可能导致下一轮**重跑或整轮跳过**。回滚前必须先恢复 `.tmp/backup_runtime_state_20261106/` 的对应文件并校验 md5。
- 运行态不可回：26 个 `models/*.json`、`restart_cap.json`、`models/feature_versions/latest.json`（符号链接）、`enhanced_predictor_v10.pkl`（逐夜回写）。
- 无远端、禁 push、无 CI/PR 基线 ⇒ 无外部固化点；只能靠本地快照 + 人工比对。
- **误触发代价**：GATE_BLOCK = 跳过一整轮日循环（≈23h）；任何阶段出现 `pre_cycle_audit_exit.json exit≠0` 立即回滚该批。

---

## 5. 为什么本轮不执行实际切换（诚实边界）

| 理由 | 证据 |
|---|---|
| ① B-2 全量覆盖率已跑完（11:47），结论 42.60% 未达标；**结论落地后 S1–S3 仍需独立窗口**（下三条约束独立成立） | `b2_result.json` / `coverage.json` |
| 43 条 `path:` + 3 个硬编码读取点 + conftest 豁免表 + 哨兵根 + 隔离模块，需**同批**修改，单批爆炸半径过大 | §1 / §2 实测 |
| 甲会让 progress 检查静默退化、乙有 4 处假绿/fail-open；QA 明确「不得只改 `.gitignore` 就宣布完成」 | QA 第 4 部分 |
| 直接关联 22:45 审计门，且变更须**跨至少一个完整日循环**才能确认（26/26 + 邮件双证据） | 工程纪律 |
| 客户偏好「高风险先设计、先零风险备份、每批三件套」 | 项目约定 |

⇒ 本轮把 ③ 推进到**可执行状态**：盘点、备份、锚点、三阶段设计、回滚预案齐备；S1 起需独立窗口 + 每批验收。这不是「未执行」，是 24/7 生产系统里避免 GATE_BLOCK 的必要分批。

---

## 6. S1 准入清单（下批开工前逐条打勾）

- [ ] B-2 覆盖率结论已落地并写入复检报告
- [ ] 重新采集 `p3_anchor_baseline.json` 与 34 份备份 md5，与 §1 比对无意外漂移
- [ ] `SENTINEL_WATCH_ROOTS` / `_NONSOURCE_DIRS` 改动经 `test_production_write_isolation.py` + `test_o37_logger_namespace.py` 双锁验证
- [ ] 影子快照脚本输出落 `.tmp/`，⛔ 不新增 `logs/` 文件（会被哨兵判「新增 hard」制造假 GATE_BLOCK）
- [ ] 避开 22:56–23:25；`pre_deploy_smoke` exit 0；总闸 `hard=0`
- [ ] 连续 ≥3 轮影子/原文件 md5 一致后再进 S2

---

## 附：本轮产物

| 产物 | 路径 |
|---|---|
| 运行态备份（34 份 + md5 清单） | `.tmp/backup_runtime_state_20261106/` |
| 只读盘点 | `.tmp/audit_recheck_20261106/p0_runtime_inventory.txt`、`b1_git_before.txt`、`b1_roots_before.json` |
| 锚点基线 | `.tmp/audit_recheck_20261106/p3_anchor_baseline.json` |
| 本设计 | `deliverables/engineering-assurance/pl5-runtime-state-governance-plan-2026-11-06.md` |
