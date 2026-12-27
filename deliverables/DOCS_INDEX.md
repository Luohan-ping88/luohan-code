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
| 质量闭合分支 | `quality/closure-20261227`（自 `main=13123b5` 拉出）/ `quality/closure-20261227-2`（自 `main=3cb8d96` 拉出，二次闭合），均未合并 main |
| 最近同步 | `docs/archive-20261226`（自 `259c69a` 拉出，补入 `archive/2026-12-26`） |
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
| 7 | `deliverables/supervisory/` | 监督哨兵记录 `supervisor_2026112x.md` | 基线 8 份 + 本地分支补入 26 份（20261201–20261226） | 34 | 178,508 | 已补 |
| 8 | `deliverables/pl5_snapshot_20261226/` | 20261226 生产快照清单（manifest + README；compact zip 在 `snapshots/20261226` 分支） | 本地分支补入；源 `F:\cloud\pl5-snapshots\snapshot_20261226_1732` | 2 | 11,873 | 已补 |
| 9 | `deliverables/` 其他 | toolkit-2026-10-25（23）、software-company（10）、pl5-quality-report-20261108（7）、skill_identifiability_20261224（2）、根文件（17） | 仓库基线 `bb6cb69` | 59 | 4,813,169 | 已在基线（本次未改动） |
| 10 | `deliverables/archive/2026-12-26/` | 2026-12-26 夜间轮归档原件（`daily_loop/` 11、`engineering/` 20、`research/` 20，含 `ARCHIVE_META.txt`） | `/home/trae/pl5-archive/2026-12-26`，原样复制、内容零改动 | 52 | 12,065,744 | 本次新增 |
| 11 | `deliverables/quality_closure_20261227/` | 2026-12-27 质量闭合执行包（执行报告 v1/v2 + 冻结基线 + CI 工作流修复补丁） | 本分支 `quality/closure-20261227`、`quality/closure-20261227-2` 产出 | 5 | 38,380 | **本分支新增** |

全量合计：**634 个文件**，**24,934,008** 字节（docs 142 + deliverables 492）。
其中本次新增：**173 个文件**（`gate_v2_redesign_20261225` 43 + `archive/2026-12-25` 45 + 本索引 1 + `supervisory` 26 + `pl5_snapshot_20261226` 2 + `archive/2026-12-26` 52 + `quality_closure_20261227` 5）。
另有 `quality/closure-20261227` / `-2` 两个闭合分支新增的 **5 个文件 / 38,380 字节**（执行报告 v1 + v2、2 份冻结基线、CI 工作流 YAML 修复补丁），见第 11 项。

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

### 7. `deliverables/supervisory/`（34 份，178,508 字节，已补）

监督哨兵按日生成的 `supervisor_20261122.md` ~ `supervisor_20261226.md`（34 份）已全部入库：基线 8 份 + 本地分支补入 26 份（20261201–20261226）。
补入的 26 份与生产侧同名文件逐字节一致，已通过 SHA256 核对。

### 8. `deliverables/pl5_snapshot_20261226/`（2 份，11,873 字节，已补）

`deliverables/pl5_snapshot_20261226/` 包含 `manifest.json` 与 `README.md`：记录 20261226 生产快照的 period 2026345、pkl SHA256、full 归档路径与 compact zip 哈希；compact zip 本体在独立分支 `snapshots/20261226`（不进入 main，避免 3 MB 二进制反复膨胀）。
该目录为本次本地分支补入后新增，索引已同步更新。

### 9. `deliverables/archive/2026-12-26/`（52 份，12,065,744 字节，本次新增）

2026-12-26 夜间轮的归档原件，按 `daily_loop/`（11 份）、`engineering/`（20 份）、`research/`（20 份）
三段原样保存，保留 `ARCHIVE_META.txt`：

- 夜间轮报告：`engineering/PL5_夜间自主迭代报告_20261226.md`、`engineering/PL5_质量梳理与改进建议_20261226.md`；
- 研究侧命题 / 实验日志 / 路线图：`research/PROPOSITION_20261226.md`、`research/EXPERIMENT_LOG_20261226.md`、`research/ROADMAP.md`，以及 W1–W5 实验代码与 `research/results/*.json` 读数；
- 门控校准：`engineering/gate_v2_calibration_20261226/`（summary + `results/` 三份原始读数）、`engineering/gate_decision_20261226.json`、`engineering/gate_evidence_20261226.json`；
- 补丁与状态：`engineering/patches-nightly/`、`engineering/patches-research/`、`engineering/nightly-20261226.patch`、`engineering/research-20261226.patch`、`engineering/git_state_20261226.txt`、推送结果与单测摘要；
- 日循环报告：`daily_loop/daily_loop_report_2026-12-26.md` 及 00–09 编号的循环日志 / 健康 / 预测证据 / 环境基线 / 栈采样等留证。

完整原件保存在共享归档路径 `/home/trae/pl5-archive/2026-12-26/`，本目录为逐字节复制（`diff -r` 一致）。

### 10. `deliverables/quality_closure_20261227/`（3 份，20,486 字节，本分支新增）

2026-12-27 质量闭合执行包，对应 `quality/closure-20261227` 分支（自 `main=13123b5` 拉出）：

- `PL5_质量闭合执行报告_20261227.md`：逐项关闭矩阵（问题→改动→测试/命令→结果）、指标前后、剩余风险、回滚点；
- `baselines/o18_fused_probs.json`：`test_o18` 冻结期号 `2026260/2026261` 的五位置 `fused_probs`，替代生产快照依赖；
- `baselines/restart_cap_escalation.json`：`test_restart_cap` 的 ESCALATED 冻结期望，替代仓库 `logs/cycle_recovery.jsonl` 运行态依赖。

本包只新增文件，不改动既有归档正文；执行报告中的测试计数与覆盖率在同分支本地实测。

### 11. `deliverables/quality_closure_20261227/` 二次闭合（5 份，38,380 字节，本分支新增）

2026-12-27 二次闭包，对应 `quality/closure-20261227-2` 分支（自 `main=3cb8d96` 拉出，未合并 main）：

- `PL5_质量闭合执行报告_20261227_v2.md`：9 项（5 风险 + 4 决策）逐项关闭矩阵、命令与返回码、真实 CI run URL、
  覆盖率（48.72%）与 Python 3.12 全量测试统计、剩余风险（内部 0 + 1 项外部阻塞）、回滚点；
- `patches/ci-cd-yaml-fix.patch`：`ci-cd.yml` YAML 语法错误修复（第 28 行未加引号的 `": "` 使 152 次 run 全为
  startup_failure/0 job）+ `quality/**` 触发 + coverage 产物上传；因 token 无 `workflow` scope 无法推送，以补丁交付；
- `PL5_质量闭合执行报告_20261227.md`、`baselines/o18_fused_probs.json`、`baselines/restart_cap_escalation.json`：
  首轮闭合产物（本包保留，未改写）。

**注册项（本次新增）**：真实 CI run URL `https://github.com/Luohan-ping88/luohan-code/actions/runs/52087099403`；
覆盖率基线 `45.15% → 48.72%`（48 文件 per-file 同步刷新）；`--verify-provenance` 返回 0（非浅克隆复核通过）。

## 四、校验与边界

- 归档复制与源目录 `diff -r` 结果为完全一致；gate_v2 重设计包在排除 `__pycache__` / `*.pyc` 后同样完全一致。
- 本次仅新增文件与 `.gitattributes` 两行；未删除任何既有文件，未改动既有文档正文，未触碰 `main`。
- `quality/closure-20261227` / `quality/closure-20261227-2` 两个闭合包均未合并 `main`。
- 覆盖率 provenance 已在**非浅克隆**下通过 `coverage_gate.py --verify-provenance`（返回 0，commit/tree 可复现）；
  基线记录的 CI run URL 真实存在，但该 run 为 `startup_failure`（`ci-cd.yml` YAML 语法错误，jobs=0），
  故覆盖率为同 commit、同命令、Python 3.12 的本地全量实测，修复补丁见第 11 项。
- CI 工作流修复需具备 `workflow` scope 的凭据才能推送（当前一次性 token 被 GitHub 拒绝），属外部阻塞。
- 日期戳文档遵循"不回写"约定：后续如有结论变化，新增文档说明，不回改归档原件。
