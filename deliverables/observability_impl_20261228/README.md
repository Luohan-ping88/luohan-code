# 观测审计落地报告（2026-12-28）

> 依据：`research/observability-audit-20261228`（`a01844c`）审计与设计；基线 `main d7f7d2b`。
> 交付：A 四项闭合取证、B 三个 F: 运行态失败根因修复、C 观测中心闭环、D 深度学习 P1/P2/P3。
> 复现与验收命令见文末；明细数据在同目录 `data/`。

## 0. 一句话

**契约与字段一致性已从「测试事后发现」改为「写时拦截 + 自动修复」**；**校准层已上线并诚实登记 `NO_SKILL`**（NLL 2.3224 → 2.3015，Top-8 0.7667 → 0.8146）；P2 候选在云端数据上 walk-forward 全部 `NO_SKILL`，因此**没有晋升任何新模型**，生产输出改为校准后的收缩分布。

## 1. A：4 项闭合核对

| 项 | 结论 | 证据 |
|---|---|---|
| data_quality | 代码与主链接线闭合，云端实跑已产出 `logs/data_quality.json`（severity=warn=数据陈旧 29 天）；12-28 夜间运行态需在 F: 复核 | `data/data_quality_runtime.json` |
| SMTP | **「生产 email_sent=True」不成立**：12-26/12-27 报告均为 `send_email=False` 熔断；引用的 `email_2026347.html` 在仓库/归档不存在 | `data/smtp_evidence.json` |
| 12-28 归档/连续性 | 云端无 12-28 archive、监督报告 `running` 属实；尾部 28 期与 5 期历史缺口登记为 manifest（云端无预测源，禁止伪造）；新增连续性工具以 processed 上界检测 | `data/archive_gap_manifest.json` |
| refspec | 云端为 `+refs/heads/main:refs/remotes/origin/main`，与「收敛 main」一致；F: 侧不可验证，已给复核命令 | `data/refspec_record.json` |

### 1.1 data_quality
- 钩子：`src/app/auto_scheduler_v8.py:117-192`，`task_fetch_data` 成功后调用（子进程 + 120s 超时，永不抛出）。
- 健康聚合：`src/core/monitoring/health_aggregator.py:335-380`，缺失→`not_run`（healthy），损坏→`invalid`。
- 本轮实跑 `scripts/data_quality_gate.py` 产出 `logs/data_quality.json`：
  `severity=warn`，原因 `数据已 29 天未更新（阈值 3 天）` —— 云端数据停在 2026319，属真实陈旧，不是代码缺陷。
- 待办（F:）：12-28 01:00 后确认文件产出；若缺失查 hook 日志与 health 两处（命令见 JSON）。

### 1.2 SMTP 证据冲突（可复核）
- 12-27 报告 §4：`[F-06] 邮件凭据无效，已阻断发送；[熔断] send_email=False`。
- 12-26 报告 §4.4：`email_2026347.html` 明确标注为「邮件熔断后的本地兜底」。
- `data/archive/reports/` 仅到 `email_2026319.html`，**不存在** `email_2026347.html`。
- 结论：无外发证据，且同报告内自相矛盾；按边界不复制凭据，生产侧只能以脱敏日志复核。

### 1.3 12-28 归档与连续性
- 云端 `deliverables/archive/` 只到 2026-12-27；`supervisor_20261228.md` 的 `workflow_status=running` 属实。
- 归档 245 条（2026070–2026319）；5 个历史空洞（2026190/2026202/2026203/2026224/2026233）**无预测源可回补**（`prediction_history` 最早期 2026226），已登记为不可恢复并保留已知基线。
- 尾部 28 期（2026320–2026347）只存在于生产 F:；云端 processed 末期为 2026319，不能补造。
- 新增 `scripts/audit_archive_consistency.py`：字段一致性 + 以 processed 上界做**冷启动断号检测**；F: 修复 2026347 后应无尾部缺口。

### 1.4 refspec
- 云端 `git config --get-all remote.origin.fetch` = `+refs/heads/main:refs/remotes/origin/main`。
- F: 复核：`git config --get-all remote.origin.fetch` / `git rev-parse HEAD` / `git status --short`。

## 2. B：3 个 F: 运行态失败

### 2.1 171 契约锁定（`test_feature_config_validation` / `test_omission_pool_features`）
- 新增 `src/core/features/contract_guard.py`：
  - 契约列数权威 = 特征版本 > 默认 171，**永不采信** `best_feature_config.select_top`（防 50 自证）；
  - 白名单来源（`feature_version_promotion` / `contract_lock` / `contract_repair`）才可写契约，写入带 `contract_feature_count/source/promoted_by` 与 `.ocbak`；
  - `write_exploration_result`：探索候选只写 `models/feature_exploration.json`；
  - `repair_contract_state`：运行态被写成 50 时一键修复并把原值留档为探索记录。
- `AutoSchedulerV8._get_best_feature_config`：`force_validate=True` 走**探索隔离**，返回契约配置；缓存/版本读取前先校验，违约自动修复。
- `DynamicFeatureValidator.validate_and_update_features(exploration_only=True)`：探索模式不写契约文件。
- `_save_feature_config`：非契约配置拒绝写契约文件（只写探索文件）。
- `_get_prediction_feature_setup` 兜底 50 → 契约列数（不再有 50 默认）。
- OC：`best_feature_config` 移出自动落盘清单，双门 EDGE 也只排队到 `models/pending_promotions/`，台账写 `requires_human_confirmation=true`。

### 2.2 `top_k` 由 `fused_probs` 派生（`test_o59_archive_field_consistency`）
- `scripts/prediction_archive.save_prediction`：写时派生 `top_k = argsort(-fused_probs)[:8]`、`probabilities` 同步重算；非并列失配写 `top_k_delivered` + `field_consistency="repaired"` 并 `ERROR` 留痕；并列选择按 O-59 容差保留交付值。
- `src/app/analyze_and_send.load_fresh_precomputed_prediction`：复用前校验字段自洽，2026347/ge 类错配 **拒绝复用**、回退即时推理；旧产物无 fused 时向后兼容。
- `scripts/audit_archive_consistency.py`：全量扫描（含豁免/范围与 O-59 单测对齐），非零退出码。
- `scripts/repair_archive_field_consistency.py`：默认 dry-run，`--apply` 才写；整字节 `.ocbak`、保留 `top_k_delivered`、已对账期重算 hits 并写 `field_repair` 事件。云端归档无 2026347（只在 F:），已在 F: 复核命令中给出。

### 2.3 data/archive_fix_2026347.json 规格
- 修复后 `ge.top_k=[3,7,2,4,6,1,9,5]`、`top_k_delivered=[3,7,2,4,6,1,9,8]`，实际 5 由 miss 变 hit；`field_repair` 记录旧/新命中。

## 3. C：观测中心闭环

| 需求 | 实现 |
|---|---|
| 单一预测事实源 | 校准层、OC 证据、连续性审计全部读归档；`prediction_history` 仅保留为历史兼容输入 |
| 对账后移 / 冷启动 gap | `check_archive_gap(..., processed_max_period=)` 冷启动兜底；`audit_archive_continuity` 在预测落盘后立即体检并写 `logs/archive_continuity.json` |
| OC 决策消费概率 | `oc_decision.collect_prediction_evidence()`（校准 active / 归档覆盖），以独立 `prediction_evidence` 命名空间进入决策，**不污染** 4 条元层 channels / genome 评分 |
| OC 自动写契约加门 | 见 2.1；其余 3 个产物仍按原双门自动落盘 |
| 评估误差→训练反馈 | 对账任务结束后用归档拟合校准 λ/T，落 `models/calibration/active.json`；预测任务读取并应用（`online=True` 慢更新） |

## 4. D：深度学习能力

### 4.1 P1 校准层（已生效）
- `src/core/models/calibration_layer.py`：逐位置均匀收缩 λ + 温度 T（复用 `probability_calibration`）、门控、`NO_SKILL` 强制 λ 下限 0.5、在线指数遗忘慢更新（半衰期 150、单期步长 ≤0.1）、active 参数 `.ocbak` 回滚。
- 云端拟合（96 期完整分布，2026222–2026319）：

| 指标 | 模型 | 校准后 | 均匀 |
|---|---|---|---|
| NLL | 2.322409 | **2.301517** | 2.302585 |
| Top-8 | 0.766667 | **0.814583** | 0.80 基线 |

  `skill=NO_SKILL`，λ=`[1.0,1.0,1.0,0.75,0.5]`，T=`[5.0,5.0,5.0,3.6365,1.9077]`；已写 `models/calibration/active.json` 与 `no_skill_registry.json`。
- 矢量化缩放（vector scaling）已实现但**按设计仅 ≥1000 观测启用**；当前 96 期不启用（`vector_scaling=null`）。
- 保形覆盖报告（in-sample adaptive set）：目标 85% → 实测 0.9021（平均集合 9.0）；目标 90% → 0.9604（9.6）。参数化保形集合仍复用 `conformal_set_builder` 的既有接线。
- 生产输出：预测任务在落盘前应用校准（`src/app/tasks/prediction.py`），`fused_probs` 仍是唯一事实源；无 active/异常时 fail-open 零改动。

### 4.2 P2 候选对照（walk-forward，未晋升）
- `src/core/models/deep_candidates.py`：sklearn MLP(64,32)、HistGB、ExtraTrees、LogReg；时间顺序扩窗、purge 1、逐折 NLL/Top-8/Brier 与均匀基线并列。
- `scripts/deep_walkforward_eval.py` 实跑（900 期、紧凑因果特征、2 位置 × 2 候选）：

```json
{"wan/logreg":"NO_SKILL","wan/extra_trees":"NO_SKILL","ge/logreg":"NO_SKILL","ge/extra_trees":"NO_SKILL"}
```

- 结论：云端数据上无候选过门 ⇒ 按设计**登记无技能、不晋升**；完整 5 位置 × 4 候选 × 10 折属离线实验（`experiments/deep_walkforward/`）。

### 4.3 P3 在线学习
- `src/core/models/online_learner.py`：SGD logistic `partial_fit`、标签延迟、指数遗忘（半衰期 300）、冷启动 <500 仅观测、状态可序列化。

### 4.4 影子 / 门控 / 回滚
- `src/core/models/shadow_registry.py`：≥60 期影子 + 门控 EDGE + `approved_by` 才晋升；晋升前产物 `.ocbak`；`rollback` 原样恢复；状态写 `models/model_registry.json`。

## 5. 测试与验收

- 新增单测：`test_feature_contract_guard_20261228.py`、`test_archive_field_derivation_20261228.py`、`test_calibration_layer_20261228.py`、`test_deep_candidates_shadow_20261228.py`、`test_oc_prediction_evidence_20261228.py`，共 **68 项全部通过**。
- 3.12 全量：
  - `tests/unit`：4081 passed / 20 skipped / **1 failed**（`test_sentinel_terminal_state` 的 sys.path 断言依赖目录名，基线 worktree 同样失败）；
  - `tests/integration tests/e2e`：29 passed / 1 skipped / **0 failed**；
  - `tests/performance`：20 passed / **6 failed**，6 项均在基线 `d7f7d2b` 上原样复现（5 项 pandas dtype + 1 项硬件阈值）。
  - 结论：相对 clean worktree **新增失败 = 0**。明细见 `data/test_summary.txt` 与 `data/test_environment_exceptions.json`。
- ruff：改动文件全部通过。
- 归档审计：`python scripts/audit_archive_consistency.py` → `field_mismatches=0`，`internal_missing=5`（已知历史空洞），`tail_missing=0`。

## 6. 生产侧待执行（F:，不能由云端替代）

```bat
cd /d F:\PL5
git rev-parse HEAD
git config --get-all remote.origin.fetch
dir logs\data_quality.json

REM 1) 修复 2026347/ge（先备份，默认 dry-run；确认后加 --apply）
python scripts\repair_archive_field_consistency.py --period 2026347 --position ge
python scripts\repair_archive_field_consistency.py --period 2026347 --position ge --apply

REM 2) 全量一致性 + 连续性
python scripts\audit_archive_consistency.py --json-out logs\archive_audit.json

REM 3) 校准层（对账任务已自动执行；也可手动）
python scripts\fit_calibration_layer.py --online

REM 4) 契约状态自检（应输出 select_top=171）
python -c "import json;d=json.load(open('models/best_feature_config.json'));print(d)"
```

## 7. 二次修复（F: 已部署 ddae61b 后仍为 50）

**现象**：`models/feature_versions/latest.json` 与全部 28 个 `v*.json` 的
`feature_count/feature_cols` 均为 50（历史污染）。旧版 `contract_guard` 把特征版本
当无条件权威 ⇒ 契约=50、50 自判合规、`repair_contract_state()` 返回 `repaired=false`。

**修复**：
- 契约目标由 `config/ssl_bridge.json::require_contract_cols`（171）确定，只增不减；
- 特征版本**只有列数等于 171** 才是权威；`<171`、`≠171`、`feature_count` 与
  `feature_cols` 长度不一致，一律判污染并回退 171（`version_ignored=true`）；
- `repair_contract_state()` 先隔离污染版本到
  `models/feature_versions/quarantine/` 并写 `pollution_registry.json`，再修
  `best_feature_config`；只要隔离过污染版本即返回 `repaired=true`；
- 新增 CLI `scripts/repair_contract_state.py`（默认 dry-run，`--apply` 落盘），
  供 F: 直接执行；
- 归档判据统一：`scripts/prediction_archive.top8_matches_fused` 成为唯一判据
  （**成员集合必须等于 argsort(-fused)[:8]** + 非增 + 边界并列），审计、修复脚本、
  写时校验全部复用它。此前修复脚本用「边界并列」放行了成员不同的集合，
  与 O-59 的 `set` 相等判据不一致，导致 dry-run 漏检；现已统一并加回归锁。

**F: 复核命令**：

```bat
cd /d F:\PL5
python scripts\repair_contract_state.py
python scripts\repair_contract_state.py --apply --json-out logs\contract_repair.json
python -m pytest tests/unit/test_feature_config_validation.py tests/unit/test_omission_pool_features.py tests/unit/test_feature_contract_guard_20261228.py -q
python scripts\audit_archive_consistency.py --json-out logs\archive_audit.json
```

预期：`contract_target=171 / current_select_top=171 / version_ignored=true /
pollution_count=29 → repaired=true, quarantined=29`；5 个契约用例全绿；归档审计
`field_mismatches=0`（历史空洞仍在，`tail_missing` 修复 2026347 后为 0）。

## 8. 风险与边界

- 2026347 修复会改变历史命中统计：`top_k_delivered` 与 `field_repair` 双留痕，报告需并列「交付口径/概率口径」。
- 污染版本被移动而非删除：`quarantine/` + `pollution_registry.json` 完整留档；下一次训练会用 171 生成合规版本（自愈）。
- 校准层默认启用；若 60 期滚动后判定 EDGE，λ 可自动降至 0（恢复原分布），但需人工复核 `active.json`。
- 云端归档无 2026320–2026347，故无法在云端复现 F: 的 3 failed；本仓库用模拟运行态单测覆盖同一根因。
- 未引入新依赖（sklearn/numpy 已在生产 venv）；未访问/修改 `F:\PL5`。
