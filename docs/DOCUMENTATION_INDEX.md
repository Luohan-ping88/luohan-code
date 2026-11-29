# PL5 文档索引（DOCUMENTATION INDEX）

> 维护规则：本文件是文档导航单源。新增文档必须在此登记并标注类别。
> 「活性文档」描述系统当前形态，代码演进时必须同步更新；「历史记录」带日期戳，
> 记录当时的决策与状态，**不做回写修改**（追溯价值），过时结论以活性文档为准。

## 一、活性文档（Living — 描述当前系统，随代码同步）

| 文档 | 内容 | 备注 |
|---|---|---|
| [README.md](../README.md)（根） | 系统概述、快速开始、入口命令 | |
| [architecture/ARCHITECTURE.md](architecture/ARCHITECTURE.md) | 分层架构、目录结构、变化感知语义（2026-09-16 固化） | V8.0 章节为历史设计稿，已标注 |
| [CODE_WIKI.md](CODE_WIKI.md) | 模块职责、关键类/函数、依赖链、运行方式、特征矩阵 | 2026-10-30 已按 10-25 重构同步；顶部已指向新版 |
| [code_wiki/README.md](code_wiki/README.md) | **2026-11-13 代码级 Wiki**：总览/架构/模块/关键类/依赖/运行/智能学习深潜/升级方案 | 当前版本；含实证读数与代码行号 |
| [code_wiki/09-detailed-analysis-report.md](code_wiki/09-detailed-analysis-report.md) | **2026-11-13 深度分析报告**：执行摘要、工程质量、模型诊断、问题分级、根因、升级结论 | 报告型交付物 |
| [code_wiki/10-implementation-roadmap.md](code_wiki/10-implementation-roadmap.md) | **2026-11-13 实施路线图与验收标准**：M0–M5 里程碑、任务清单、门禁、回滚 | 执行型交付物 |
| [AI_COLLABORATION_PROTOCOL.md](AI_COLLABORATION_PROTOCOL.md) | 客户-AI 协作协议（指示台账/查重/自检门） | 依据 I-012 |
| [CLIENT_INSTRUCTIONS.md](CLIENT_INSTRUCTIONS.md) | 客户指示台账人读版 | **机器生成，勿手改**（真源 `config/client_instruction_ledger.json`） |
| [error_codes.md](error_codes.md) | reason_codes 受控枚举单源 | 与 `error_codes.py` 双向同步，契约测试锁死 |
| [security-governance.md](security-governance.md) | 安全治理约定 | |
| [performance_metrics.md](performance_metrics.md) | 性能指标口径 | |
| [fix_plan/system_design_integration_fix.md](fix_plan/system_design_integration_fix.md) | 2026-10-25 系统整合修复方案（单执行器/依赖门控/学习契约） | 落地后作为设计记录保留 |
| [fix_plan/B3_registry.md](fix_plan/B3_registry.md) | 状态注册表设计 | |
| [PL5_selfheal_deepdive_20260922.md](PL5_selfheal_deepdive_20260922.md) | 自愈体系深潜 | |
| [tech_collection_recording_retrieval_spec.md](tech_collection_recording_retrieval_spec.md) | 技术收集/记录/检索规范 | |

## 二、设计/规格记录（Design — 方案与规格，含已落地与未落地）

| 文档 | 内容 |
|---|---|
| [超智能自学习系统_SDD_Spec_v2.1_工程落地版_20260919.md](../超智能自学习系统_SDD_Spec_v2.1_工程落地版_20260919.md)（根） | 自学习系统当前版规格；M1/M4 协议骨架中仅测试引用的模块已于 2026-10-25 归档（见 `config/module_policy.yaml`） |
| PL5_侧边界供给控制器_LBSC_落地设计_SDD_v1.0_20261017.md（根） | LBSC 设计 |
| [DESIGN_漂移检测闭环_20260927.md](DESIGN_漂移检测闭环_20260927.md) / [DESIGN_前视特征修复_markov_fft_20260927.md](DESIGN_前视特征修复_markov_fft_20260927.md) / [DESIGN_智能自学习子模型升级_20260926.md](DESIGN_智能自学习子模型升级_20260926.md) | 设计文档 |
| [PRD_*](.) / [ARCH_*](.) / [TEST_*](.) / [PARADIGM_训推去iid先验_20261001.md](PARADIGM_训推去iid先验_20261001.md) | 各专项 PRD/架构/测试记录 |
| 根目录 SDD_Spec v1.1/v2.0/v3/v3.1/v4/v5/v6、全面重构优化、全面代码审查、优化整合方案、编码规范报告 | 版本迭代历史规格（按日期递进，以 v2.1 与 10-25 fix_plan 为最新口径） |

## 三、历史审计记录（Audit — 带日期戳，不回写）

`docs/audit/` 下全部文件（约 60 份）：审计结论、事故复盘、验证报告、对账记录。
其中与当前形态直接相关的锚点：

- [audit/self_learning_audit_20260913.md](audit/self_learning_audit_20260913.md)：变化感知语义依据（§11/§12）
- [audit/config_single_source_20260912.md](audit/config_single_source_20260912.md)：配置单源（2026-10-25 已升级为 `src/core/config_effective.py` + `logs/effective_config.json`）
- [INCIDENT_测试污染生产台账_20260927](INCIDENT_测试污染生产台账_20260927.md)（`docs/INCIDENT_测试污染生产台账_20260927.md`）：测试污染生产事故
- [analysis/PL5_CLOUD_REVIEW_20261130.md](analysis/PL5_CLOUD_REVIEW_20261130.md)：云端副本运行态/架构/性能评估与本轮特征工程优化记录（2026-11-30）
- 2026-10-25 系统协同性审计与修复：结论见 `fix_plan/system_design_integration_fix.md`；归档台账 `deliverables/module_archive_manifest.json`（28 模块 + 8 测试，可回滚）

## 四、运维/部署/测试（Operations）

| 文档 | 内容 |
|---|---|
| [deployment/DEPLOYMENT_GUIDE.md](deployment/DEPLOYMENT_GUIDE.md) / [deployment/AUTOMATED_DEPLOYMENT.md](deployment/AUTOMATED_DEPLOYMENT.md) | 部署指南（2026-04 老版，细节以 `scripts/deploy/` 为准） |
| [testing/AUTOMATED_TESTING.md](testing/AUTOMATED_TESTING.md) | 自动化测试（同上，以 `pytest.ini` / `tests/` 为准） |
| [performance/PERFORMANCE_MONITORING.md](performance/PERFORMANCE_MONITORING.md) | 性能监控（同上，以 `src/core/monitoring/` 为准） |
| [baseline_report.md](baseline_report.md) | 决策链延迟基线（`scripts/benchmark/decision_latency.py` 产物） |

## 五、治理清单（与文档同步的机器真源）

| 真源 | 人读入口 |
|---|---|
| `config/client_instruction_ledger.json` | `docs/CLIENT_INSTRUCTIONS.md`（`export-md` 生成） |
| `config/state_registry.yaml` | 状态文件契约（writer/reader/cadence/原子性） |
| `config/module_policy.yaml` + `deliverables/module_archive_manifest.json` | 模块归档台账 |
| `config/stats_policy.yaml` | 统计原语 canonical 实现 vs allowlist |
| `logs/effective_config.json` | 每周期实际生效配置快照 |
| `logs/cycle_invariants.json` | 日循环终态不变量验真 |
| `models/system_health.json` | 统一健康快照（四维 SLO） |
