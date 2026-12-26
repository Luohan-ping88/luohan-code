# PL5 文档并集索引（DOCS_INDEX）

> 本文件是 `deliverables/` 文档并集的入口索引，用于在云端仓库侧一次性说明
> PL5 的创新 / 升级 / 优化文档集合：位置、来源、规模与可追溯性。
> 与 `docs/DOCUMENTATION_INDEX.md`（文档单源导航）并存：后者面向"哪份文档是当前口径"，
> 本文件面向"这批交付物从哪来、有多少、是否原样"。

## 一、基线信息

| 项 | 值 |
|---|---|
| 仓库 | `Luohan-ping88/luohan-code` |
| 基线分支 / commit | `main` = `bb6cb690744ab8525120bb3513f2b58e57d646d6`（`fix(daily-check): 解析 Git for Windows 注册表安装路径（支持非 C 盘安装）`） |
| 同步分支 | `docs/align-cloud-20261226`（自基线 commit 拉出） |
| 生成时间 | 2026-12-26 17:52 (Asia/Shanghai) |
| 行尾策略 | `.gitattributes`：`docs/** text eol=lf`、`deliverables/** text eol=lf`（其余属性保持不变） |
| 变更范围 | 仅新增文档与归档文件；不修改 `main`，不改动既有文件内容 |

## 二、索引总表

| # | 路径 | 类别 | 来源 | 文件数 | 字节 | 状态 |
|---|---|---|---|---|---|---|
| 1 | `docs/` | 架构 / 设计规格 / 审计 / code_wiki / 部署等正式文档 | 仓库基线 `bb6cb69` | 142 | 2,031,216 | 已在基线（本次未改动） |
| 2 | `deliverables/engineering-assurance/` | 工程保障记录（日循环取证、门禁校准、质量报告、夜间自迭代报告等） | 仓库基线 `bb6cb69` | 234 | 4,111,824 | 已在基线（本次未改动） |
| 3 | `deliverables/gate_v2_calibration_20261225/` | 分级验收门控 v2 校准包（summary / tables / figures） | 仓库基线 `bb6cb69`（同源于 `/home/trae/pl5-archive/2026-12-25/engineering/gate_v2_calibration_20261225`） | 7 | 16,146 | 已在基线（本次未改动） |
| 4 | `deliverables/gate_v2_redesign_20261225/` | gate_v2 重设计包（`docs/` + `calibration/` + `patches/` + `prototype/` + `README.md`） | `/home/trae/pl5-gate-redesign-20261225`，排除 `__pycache__/`、`*.pyc` | 43 | 402,981 | **本分支新增** |
| 5 | `deliverables/pl5_closeout_20261226/` | 2026-12-26 夜间轮次闭环材料（闭环报告、已知问题、复算说明、gate_v2 影子证据、分支盘点、复算脚本） | 仓库基线 `bb6cb69`（归档子集，源 `/home/trae/pl5-closeout-20261226`） | 11 | 209,511 | 已在基线（本次未改动） |
| 6 | `deliverables/archive/2026-12-25/` | 2026-12-25 归档原件（`daily_loop/` 2、`engineering/` 22、`research/` 21） | `/home/trae/pl5-archive/2026-12-25`，原样复制、内容零改动 | 45 | 1,054,536 | **本分支新增** |
| 7 | `deliverables/supervisory/` | 监督哨兵记录 `supervisor_2026112x.md` | 基线已有 8 份；**另有 26 份将由本地分支补入** | 8（+26 待补） | 40,845 | 部分待补 |
| 8 | `deliverables/snapshot/` | 系统快照（结构化运行状态） | **由本地分支补入**，云端基线暂无该目录 | 0（待补） | 0 | 待补 |

合计可见文件数（不含待补项）：**490 个**，**7,867,059 字节**。
其中本次新增：**89 个文件**（`gate_v2_redesign_20261225` 43 + `archive/2026-12-25` 45 + 本索引 1）。

## 三、分项说明

### 1. `docs/`（142 份）

系统的正式文档集合，按 `docs/DOCUMENTATION_INDEX.md` 的分类组织：活性文档（随代码同步）、
设计/规格记录、历史审计记录（带日期戳、不回写）、分析与部署文档。本次同步未改动其中任何文件，
此处登记仅用于说明"文档全集"的边界。

### 2. `deliverables/engineering-assurance/`（234 份）

工程保障侧的过程证据与报告，是"创新/升级/优化"落地过程的旁证材料，包含日循环取证日志、
验收门禁相关记录、质量与月度报告、夜间自主迭代报告等。本次同步未改动。

### 3. `deliverables/gate_v2_calibration_20261225/`（7 份）

2026-12-25 分级验收门控 v2 的校准摘要：`summary.md`、`tables/`（claim_types、mde、power、
candidates 四张表）与 `figures/`（power_effect 曲线 SVG ×2）。
与第 6 项归档包中的 `engineering/gate_v2_calibration_20261225/`（含 `results/*.json` 原始读数）
互为"摘要 ↔ 原始"关系。

### 4. `deliverables/gate_v2_redesign_20261225/`（43 份，本次新增）

分级验收门控 v2 的完整重设计交付包，保留源目录结构与内容：

| 子目录/文件 | 份数 | 内容 |
|---|---|---|
| `docs/` | 3 | 01 现有门控审计报告、02 分级验收门控 v2 设计文档、03 校准报告 |
| `calibration/` | 16 | `run_all.sh`、`scripts/`（审计/合成功效/候选复算/资产/公共库/出补丁）、`results/`、`tables/`、`figures/` |
| `patches/` | 1 | `0001-feat-gate-v2-tiered-acceptance.patch` |
| `prototype/` | 22 | `src/core/evaluation/gate_v2/`（taxonomy、evidence、evalue、power、router、legacy 与 6 类 claims）+ `tests/unit/` 9 份单测 |
| `README.md` | 1 | 包说明与阅读顺序 |

排除项：`calibration/scripts/__pycache__/`、`*.pyc`（构建副产物，不入库）。

### 5. `deliverables/pl5_closeout_20261226/`（11 份）

2026-12-26 夜间轮次闭环材料：闭环报告 `PL5_夜晚轮次闭环报告_20261226.md`、`known-issues.md`、
`replay.md`、`test_evidence.md`、`branch_inventory.{md,csv}`、`evidence/gate_v2_shadow_realdata.{json,jsonl,md}`、
`scripts/{branch_inventory.py,gate_v2_shadow_realdata.py}`。本次同步未改动。

### 6. `deliverables/archive/2026-12-25/`（45 份，本次新增）

2026-12-25 的归档原件，按 `daily_loop/`、`engineering/`、`research/` 三段原样保存：

| 子目录 | 份数 | 内容要点 |
|---|---|---|
| `daily_loop/` | 2 | 当日日循环运行报告与关键日志 |
| `engineering/` | 22 | 工程补丁（4 份 `patches/`）、增量 bundle、`git_state`、replay/smoke/单测摘要、校准包（摘要 + `results/` 原始读数）、夜间自迭代报告、推送结果 |
| `research/` | 21 | 研究提案（`PROPOSITION.md` / `ROADMAP.md` / `EXPERIMENT_LOG.md`）、W1–W4 实验代码与 `results/`、研究补丁、bundle、归档元信息、推送状态 |

说明：其中 11 个文件（`*/results/*` 与 `engineering/smoke_20261225.log`）原本命中仓库 `.gitignore`
的 `results/`、`*.log` 规则。为满足"45 份原样保留、不修改内容"的要求，本次按归档用途强制入库，
文件内容与源目录逐字节一致。

### 7. `deliverables/supervisory/`（现有 8 份，另 26 份待补）

监督哨兵按日生成的 `supervisor_20261122.md` ~ `supervisor_20261129.md`（8 份）已在基线中。
另有 **26 份监督记录将由本地分支补入**，本次云端同步不含其内容，补入后应在此更新计数。

### 8. `deliverables/snapshot/`（待补）

系统快照（结构化运行状态）在云端基线中不存在，**将由本地分支补入**。本节先占位登记，
便于本地补入后无需改动索引结构。

## 四、校验与边界

- 归档复制与源目录 `diff -r` 结果为完全一致；gate_v2 重设计包在排除 `__pycache__` / `*.pyc` 后同样完全一致。
- 本次仅新增文件与 `.gitattributes` 两行；未删除任何既有文件，未改动既有文档正文，未触碰 `main`。
- 日期戳文档遵循"不回写"约定：后续如有结论变化，新增文档说明，不回改归档原件。
