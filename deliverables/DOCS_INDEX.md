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
| 质量闭合分支 | `quality/closure-20261227`（自 `main=13123b5` 拉出，未合并 main） |
| 最近同步 | `main` 直接合并 `feat/observability-audit-20261228`（`ddae61b`）与 `research/observability-audit-20261228`（`a01844c`），补入观测落地包、审计包与闭合报告 |
| 合并 commit（2026-12-28 Flow 闭合） | `362ccdddf8542f5b81ad465f4cb3b8918f41f4e2`（`fix/data-quality-contract-20261228`：P1-1 数据质量契约）、`1b5464a13022b73401ac72c47f4690a10dc4183a`（`docs/supervisory-20261228`：监督哨兵 12-27/28） |
| 合并 commit（2026-12-28 观测） | `ddae61bf8a9bf02dcf2089f68d20a7c18a66681e`（`feat/observability-audit-20261228`：契约/归档/校准/影子落地）、`a01844c555567514d0ee9abd51fc19b87deabfb5`（`research/observability-audit-20261228`：观测中心审计与 F 运行态 3 失败判定）；两次 `--no-ff` 合并提交为 `1598702`、`3024121`，未改写历史 |
| Flow 清单状态（2026-12-27 清单） | **4 项未全部闭合（2026-12-28 复核）**：① data_quality 代码+14 单测闭合，但无修复后日循环产物；② refspec 仅云端沙箱配置一致，F: 未验证；③ SMTP 云端按 F-06 阻断，生产 `email_sent=True` 与 12-26 报告 §4.4“熔断未发送”矛盾；④ 12-27 29/29 成立，12-28 无归档且 05:15 监督为 `running`；归档缺 2026320–2026347 共 28 期。F: 快进 d7f7d2b 后 3 failed 由运行态产物触发，见 `deliverables/observability_audit_20261228/`。**遗留**：`results/prediction_2026347_report.*` 无源不伪造；CI 工作流补丁受 `workflow` scope 限制（`quality/closure-20261227-2` 独立遗留，不计入 4 项） |
| 生成时间 | 2026-12-26 17:52 (Asia/Shanghai) |
| 最近更新 | 2027-01-01 夜轮：`--no-ff` 合并 `eng/quality-20270101`（`84cfdf5` → 合并提交 `3846eac`）与 `research/radical-eve-20270101`（`47296f1` → 合并提交 `75eedce`），登记 `archive/2027-01-01`（42 份）与 `radical_eve_20270101`（29 份）；基线 `main = b4ceb3f`；2027-01-02 另补入监督哨兵 4 份（见「合并 commit（2027-01-02）」） |
| 合并 commit（2027-01-01） | `3846eac`（落地轨：Mamba SSM 前向两处逐时间步循环向量化 + 15 条等价性回归锁）、`75eedce`（探索轨：P33–P39 命题集与 W1–W6 实验包）；两次合并**冲突 0**、未 rebase、未 force，合并提交本身不含代码改动 |
| 合并 commit（2027-01-02） | `e915aee`（`docs/supervisory-20270102` = `d53d556`：新增 `deliverables/supervisory/supervisor_20261229.md`、`supervisor_20261230.md`、`supervisor_20261231.md`、`supervisor_20270101.md` 共 4 份 / 21,259 字节、+480 行，内容零改动，仅按 `.gitattributes` 的 `deliverables/** text=auto eol=lf` 由 CRLF 规范化为 LF；`--no-ff` 合并，冲突 0，未 rebase、未 force，父提交 `c006689`） |
| 上轮更新（保留） | 2026-12-30 夜轮：`--no-ff` 合并 `eng/quality-20261230`（`2d4895f`）与 `research/radical-eve-20261230`（`521ba2c`），登记 `nightly_20261230`（2 份）与 `radical_eve_20261230`（26 份）；基线 `main = 0bf0793` |
| 行尾策略 | `.gitattributes`：`docs/** text eol=lf`、`deliverables/** text eol=lf`（其余属性保持不变） |
| 变更范围 | 仅新增文档与归档文件；不修改 `main`，不改动既有文件内容 |

## 二、索引总表

| # | 路径 | 类别 | 来源 | 文件数 | 字节 | 状态 |
|---|---|---|---|---|---|---|
| 1 | `docs/` | 架构 / 设计规格 / 审计 / code_wiki / 部署等正式文档（2027-01-02 新增和尾形态学链立项书、设计说明、验证结论、排除口径诊断、位置级共振报告、同峰佐证报告各 1 份） | 仓库基线 `bb6cb69` | 147 | 2,104,297 | 已在基线 + 本轮新增 6 份 |
| 2 | `deliverables/engineering-assurance/` | 工程保障记录（日循环取证、门禁校准、质量报告、夜间自迭代报告等） | 仓库基线 `bb6cb69` | 234 | 4,111,824 | 已在基线（本次未改动） |
| 3 | `deliverables/gate_v2_calibration_20261225/` | 分级验收门控 v2 校准包（summary / tables / figures） | 仓库基线 `bb6cb69`（同源于 `/home/trae/pl5-archive/2026-12-25/engineering/gate_v2_calibration_20261225`） | 7 | 16,146 | 已在基线（本次未改动） |
| 4 | `deliverables/gate_v2_redesign_20261225/` | gate_v2 重设计包（`docs/` + `calibration/` + `patches/` + `prototype/` + `README.md`） | `/home/trae/pl5-gate-redesign-20261225`，排除 `__pycache__/`、`*.pyc` | 43 | 402,981 | **本分支新增** |
| 5 | `deliverables/pl5_closeout_20261226/` | 2026-12-26 夜间轮次闭环材料（闭环报告、已知问题、复算说明、gate_v2 影子证据、分支盘点、复算脚本） | 仓库基线 `bb6cb69`（归档子集，源 `/home/trae/pl5-closeout-20261226`） | 11 | 209,511 | 已在基线（本次未改动） |
| 6 | `deliverables/archive/2026-12-25/` | 2026-12-25 归档原件（`daily_loop/` 2、`engineering/` 22、`research/` 21） | `/home/trae/pl5-archive/2026-12-25`，原样复制、内容零改动 | 45 | 1,054,536 | **本分支新增** |
| 7 | `deliverables/supervisory/` | 监督哨兵记录 `supervisor_2026112x.md` | 基线 8 份 + 补入 32 份（20261201–20270101，其中 20261229–20270101 于 2027-01-02 并入） | 40 | 210,357 | 已补 |
| 8 | `deliverables/pl5_snapshot_20261226/` | 20261226 生产快照清单（manifest + README；compact zip 在 `snapshots/20261226` 分支） | 本地分支补入；源 `F:\cloud\pl5-snapshots\snapshot_20261226_1732` | 2 | 11,873 | 已补 |
| 9 | `deliverables/` 其他 | toolkit-2026-10-25（23）、software-company（10）、pl5-quality-report-20261108（7）、skill_identifiability_20261224（2）、根文件（17，含本索引） | 仓库基线 `bb6cb69` | 59 | 4,823,863 | 已在基线（本次未改动） |
| 10 | `deliverables/archive/2026-12-26/` | 2026-12-26 夜间轮归档原件（`daily_loop/` 11、`engineering/` 20、`research/` 20，含 `ARCHIVE_META.txt`） | `/home/trae/pl5-archive/2026-12-26`，原样复制、内容零改动 | 52 | 12,065,744 | 本次新增 |
| 11 | `deliverables/quality_closure_20261227/` | 2026-12-27 质量闭合执行包（执行报告 + 冻结基线） | 本分支 `quality/closure-20261227` 产出 | 3 | 20,486 | **本分支新增** |
| 12 | `deliverables/radical_20261227/` | 2026-12-27 夜间激进探索（W1–W5 代码/数据/结果/命题/实验日志/路线图） | `research/pl5-radical-20261227` 产出 | 21 | 767,507 | **本轮新增** |
| 13 | `deliverables/nightly_20261227/` | 2026-12-27 夜间自主迭代（主报告、质量梳理、门控决策/证据/台账、校准摘要与原始读数、脚本） | `nightly/20261227` 产出 | 10 | 313,400 | **本轮新增** |
| 14 | `deliverables/archive/2026-12-27/` | 2026-12-27 归档副本（`research/` 21、`engineering/` 20，含日循环报告；原始 30 MB 日志仅存共享归档） | `/home/trae/pl5-archive/2026-12-27` 子集复制 | 41 | 3,407,047 | **本轮新增** |
| 15 | `deliverables/quality_flow_closure_20261228/` | 2026-12-27 Flow 清单闭合报告（4 项逐项状态/命令/证据/剩余项 + 遗留项） | 本分支 `docs/flow-close-20261228`（并入 `362ccdd`、`1b5464a`） | 1 | 10,358 | 本次新增 |
| 16 | `deliverables/observability_audit_20261228/` | 2026-12-28 观测中心审计包（闭环核对、预测 vs 实际复算、偏差 CSV/JSON、模块/数据流、F: 3 失败判定、深度学习设计、复现命令） | 本分支 `research/observability-audit-20261228` 产出 | 18 | 242,909 | **本轮新增** |
| 17 | `deliverables/observability_impl_20261228/` | 2026-12-28 观测审计落地包 + 二次修复（4 项闭合取证、3 个 F: 运行态失败根因修复、契约污染回退 171 与 Top-8 判据统一、观测中心闭环、P1/P2/P3 深度学习；含 closure_checks、`contract_pollution_fix.json`、测试与校准读数） | 本分支 `feat/observability-audit-20261228` 产出（`ddae61b` + `4c43e90`） | 11 | 37,275 | **本轮新增** |
| 18 | `deliverables/observability_closure_20261228/` | 2026-12-28 观测中心审计与落地闭合报告（合并基线、审计结论、落地改动、验证读数、逐项状态、遗留与回滚） | 本分支直接产出（合并 `ddae61b`、`a01844c`） | 1 | 8,391 | 本次新增 |
| 19 | `deliverables/archive/2027-01-01/` | 2027-01-01 夜轮收口归档（`daily_loop/` 20：运行报告/六段清单/样本外/当期预测/逐期对账 JSON+CSV/关键日志摘录；`engineering/` 9 + `engineering/gates/` 11：门禁实测与合并后重跑原始日志；`ARCHIVE_META.txt` + `PUSH_RECORD_20270101.md`） | `/home/trae/pl5-archive/2027-01-01/`，原样复制、内容零改动（排除 4.0 MB 全量日志与 367 KB 上游快照，仅留摘录；13 个 `.log` 证据按 `git add -f` 强制入库） | 42 | 539,968 | **本轮新增** |
| 20 | `deliverables/radical_eve_20270101/` | 2027-01-01 夜轮激进探索包（命题 P33–P39、W1–W6 实验代码与结果 JSON、事前登记/实验日志/路线图、7826 期数据快照） | `research/radical-eve-20270101` 分支自带（`47296f1`） | 29 | 546,663 | **本轮新增** |
| 21 | `docs/` 和尾形态学链（`PROJECT_和尾形态学链_立项书_20270102.md` + `DESIGN_和尾形态学链_引擎与接入_20270102.md`） | 客户规格 `SPEC_v1.0` 的立项书与设计说明（范围边界、模块依赖、主链接入点、里程碑、验收对齐 §9.2 三条件、风险回滚、参数清单与开启步骤） | 本分支 `feat/hewei-chain-20270102` 产出 | 2 | 31,330 | **本轮新增** |
| 22 | `deliverables/hewei_chain_20270102/` + `docs/REPORT_和尾形态学链_验证结论_20270102.md` | 真实数据（7826 期）冻结验证段结论与证据包：裁决「未检出显著规律」、极值表、逐期剔除明细、对照显著性、所需样本量、附录C 六类产物清单与校验和 | 本分支 `feat/hewei-chain-20270102` 产出 | 8 | 87,622 | **本轮新增** |
| 24 | `deliverables/hewei_chain_20270102/v3_position_resonance/` + `docs/REPORT_和尾形态学链_位置级共振_20270102.md` | 客户口径变更后的 v3 位置级共振（方法定义重写）：位置级唯一解 `d=(t−S) mod 10`、全枚举 1200 组合/3600 分层、共振≥3、双对照（独立 + 时间平移）、逐位置 CI/z/BH、共振强度分布、门槛敏感性、所需样本量；裁决「未检出显著规律」 | 本分支 `feat/hewei-chain-20270102` 产出 | 3 | 1,709,346 | **本轮新增** |
| 23 | `deliverables/hewei_chain_20270102/v2_position_derived/` + `docs/REPORT_和尾形态学链_排除口径诊断_20270102.md` | 排除口径诊断（同值横扫多位置）：来源追溯与规格对照、期内相关性/聚类稳健/结构保持对照、巧合检验（二项精确 p）、按位置派生修正映射并列重跑（同冻结指纹、新 run_id、不覆盖 latest） | 本分支 `feat/hewei-chain-20270102` 产出 | 3 | 67,048 | **本轮新增** |
| 25 | `deliverables/hewei_chain_20270102/v4_same_peak/` + `docs/REPORT_和尾形态学链_同峰佐证_20270102.md` | 客户追加口径 v4 同峰佐证（≥3 条不同组合必须**同 C**）：覆盖率 91.5%→70.1%、按 C 的共振分布、逐位置 CI/z/BH、同 C ≥3/4/5 敏感性、所需样本量；裁决「未检出显著规律」 | 本分支 `feat/hewei-chain-20270102` 产出 | 5 | 599,873 | **本轮新增** |

全量合计：**808 个文件**，**35,533,276** 字节（docs 145 + deliverables 671）；含本轮验证结论与证据包后
**808 + 7（证据包）+ 1（验证结论）= 816 个文件 / 35,653,198 字节**。
本轮（2027-01-02 和尾链立项 + 验证）新增：**文档 3 份 / 43,398 字节**（立项书 16,467 + 设计说明 14,863 + 验证结论 12,068）
+ **证据包 10 份 / 142,602 字节**（v1 七份 75,554 + v2 三份 67,048）；
配套代码与测试不在 `deliverables/` 统计口径内：`src/core/hewei/` 11 个模块 2,651 行、
`config/hewei_chain.yaml` 4,396 字节、`tests/unit/test_hewei_*.py` 8 份 + `tests/hewei_support.py` 共 1,290 行。
本轮追加（v3 位置级共振 + v4 同峰佐证）：文档 2 份 / 30,051 字节
（位置级共振 13,619 + 同峰佐证 16,432）+ 证据包 8 份 / 2,308,971 字节
（v3 三份 1,709,346 + v4 五份 599,625），均并列留档、互不覆盖。
本轮（2026-12-29 夜轮 eve）新增：**27 个文件 / 709,304 字节**（`eve_20261229` 10 + `radical_eve_20261229` 17，另含本索引刷新）。
其中本次（2026-12-28 观测合并）新增：**30 个文件**（`observability_audit_20261228` 18 + `observability_impl_20261228` 11 + 本闭合报告 1，本索引刷新不计入新增）。
其中本次（2026-12-28 Flow 闭合）新增：**3 个文件**（`supervisory` 2 + `quality_flow_closure_20261228` 1，本索引刷新不计入新增）。
本轮（2026-12-27 夜间轮）新增：**72 个文件 / 4,487,954 字节**（`radical_20261227` 21 + `nightly_20261227` 10 + `archive/2026-12-27` 41，另含本索引刷新）。
历史累计新增（至 2026-12-26 轮）：172 个文件（`gate_v2_redesign_20261225` 43 + `archive/2026-12-25` 45 + 本索引 1 + `supervisory` 26 + `pl5_snapshot_20261226` 2 + `archive/2026-12-26` 52 + `quality_closure_20261227` 3）。
本轮（2027-01-01 夜轮合并收口）新增：**71 个文件 / 1,086,631 字节**（`archive/2027-01-01` 42 + `radical_eve_20270101` 29，另含本索引刷新不计入）；其中代码轨 2 个文件（`src/core/models/mamba_predictor.py` 修改 40 行、`tests/unit/test_mamba_forward_equivalence.py` 新增 184 行）。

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

### 7. `deliverables/supervisory/`（36 份，189,098 字节，已补）

监督哨兵按日生成的 `supervisor_20261122.md` ~ `supervisor_20261228.md`（36 份）已全部入库：基线 8 份 + 本地分支补入 28 份（20261201–20261228，其中 20261227/20261228 随 `1b5464a` 并入）。
补入的各份与生产侧同名文件逐字节一致，已通过 SHA256 核对。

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

## 四、校验与边界

- 归档复制与源目录 `diff -r` 结果为完全一致；gate_v2 重设计包在排除 `__pycache__` / `*.pyc` 后同样完全一致。
- 本次仅新增文件与 `.gitattributes` 两行；未删除任何既有文件，未改动既有文档正文，未触碰 `main`。
- `quality/closure-20261227` 分支的闭合包为本地实测生成，未合并 `main`；覆盖率 provenance 的浅克隆限制见执行报告第 4 节。
- 日期戳文档遵循"不回写"约定：后续如有结论变化，新增文档说明，不回改归档原件。

### 12. `deliverables/radical_20261227/`（21 份，本轮新增）

2026-12-27 夜间激进探索交付包（探索轨，分支 `research/pl5-radical-20261227`，基线 `3cb8d96`）：

- `docs/`：`PROPOSITION_20261227.md`（命题 13–17 形式化定义、证明、可检验预言、失效边界）、`EXPERIMENT_LOG_20261227.md`（W1–W5 实测、失败与负结果、事前登记判定）、`ROADMAP.md`（跨轮次路线图：A1–A18 / B2″·B4·B9·B10 / C1–C13）；
- `code/`：`common.py`、`prep_data.py`、`w1_ctw.py`、`w2_padic_hensel.py`、`w3_weak_signal.py`、`w4_mdl_adversarial.py`、`w5_coverage_oos.py`、`verify_propositions.py`、`run_all.sh`；
- `data/`：`pl5_asc_20261227.txt`（原始抓取 7822 期至 2026347）、`pl5_draws.csv`、`data_manifest.json`（与仓库 processed 重叠 7794 期逐位一致）；
- `results/`：`w1_ctw.json`、`w2_padic_hensel.json`、`w3_weak_signal.json`、`w4_mdl_adversarial.json`、`w5_coverage_oos.json`、`theory_checks.json`（`results/` 命中仓库 `.gitignore`，按归档证据强制入库）。

### 13. `deliverables/nightly_20261227/`（10 份，本轮新增）

2026-12-27 夜间自主迭代（落地轨，分支 `nightly/20261227`）：

- `PL5_夜间自主迭代报告_20261227.md`（本轮主报告）、`PL5_质量梳理与改进建议_20261227.md`（问题→影响→建议→优先级，附文件路径）；
- `gate_decision_20261227.json`、`gate_evidence_20261227.json`、`gate_ledger_20261227.jsonl`（7 条主张：6 PASS / 1 INCONCLUSIVE / 0 FAIL；通过率 85.7%）；
- `gate_v2_calibration_20261227/summary.md` + `results/{01_audit,02_power,03_candidates}.json`（校准复核：σ=0.217978，MDE@625=0.021682/0.024430，真效应误杀 ≤1.5%，逐期偷看 0.48 vs e 过程 0.00）；
- `scripts/run_gate_v2_round.py`（可复现门控裁决与校准汇总）。

### 14. `deliverables/archive/2026-12-27/`（41 份，3,407,047 字节，本轮新增）

`/home/trae/pl5-archive/2026-12-27/` 的仓库副本子集：`research/`（15 份）、`engineering/`（16 份：主报告、质量梳理、门控决策/证据/台账、校准包、补丁 `research-20261227.patch`/`nightly-20261227.patch` 与 `patches-*`、`git_state`、`unit_test_summary`）、`daily_loop/`（10 份：运行报告、结构化留证与 `key_log_extract.txt`）。

说明：完整脱敏运行日志 `01_cycle_log_desensitized.txt`（261,195 行，22.1 MB）与系统日志快照 `09_system_log_snapshot.txt`（42,329 行，7.7 MB）仅保存在共享归档 `/home/trae/pl5-archive/2026-12-27/daily_loop/`；`PUSH_RESULT_20261227.md`（含推送后远端 main SHA）与 `ARCHIVE_META.txt`（逐文件 SHA256）同样在共享归档中。日循环实跑摘要：29/29 completed、退出码 0、耗时 14,915 s、预测 2026348 已归档、邮件 F-06 熔断未外发、健康 degraded（无 critical，SLO 67.5）、`gate_v2_shadow.jsonl` 24 条、`data_quality.json` 缺失。

### 15. 本轮代码改动（`main`）

`src/core/evaluation/coverage_optimizer.py` 新增非均匀边际覆盖 API（`hit_distribution_nonuniform`、`expected_hits_nonuniform`、`lower_cvar_nonuniform`、`top_pi_design`、`dominates_nonuniform`，+114 行，纯增量）；新增 `tests/unit/test_coverage_nonuniform.py`（9 项测试）。gate_v2 `C1-ENG-COV-NU`（ENGINEERING / LAND）PASS 后合入 `main`；回滚 `git revert` 即可。定向测试 165 passed，`big_file_gate` PASS，`broad_except` 1843==基线，`ruff` 通过。

### 16. `deliverables/quality_flow_closure_20261228/`（1 份，10,358 字节，本次新增）

2026-12-27 Flow 清单（4 项）的闭合报告，随 `docs/flow-close-20261228` 并入 `362ccdd`（P1-1 数据质量契约）与 `1b5464a`（监督哨兵 12-27/28）：

- 4 项状态（**2026-12-28 观测审计复核后有修正**，见第 17、18 节）：① 数据质量契约代码与单测闭合，运行态产物待 F: 复核；② refspec 仅云端一致，F: 未验证；③ SMTP 云端按 F-06 阻断，"生产 `email_sent=True`"一说已被审计判为**无证据且与归档冲突**；④ 12-27 29/29 成立，12-28 无归档且监督报告为 `running`，归档另有 28 期尾部缺口。
- 遗留：`results/prediction_2026347_report.*` 无源、12-27 未生成，不伪造，仅登记已有归档 email/prediction；CI 工作流补丁受 `workflow` scope 限制（`quality/closure-20261227-2` 独立遗留，不计入 4 项）。

### 17. `deliverables/observability_audit_20261228/`（18 份，242,909 字节，本轮新增）

`research/observability-audit-20261228`（`a01844c`）的只读审计包：主报告 `审计报告_20261228.md`（6 条结论、4 项 Flow 核对、观测中心数据流、预测 vs 实际复算、论断偏差表、P0–P2 缺口）、`docs/` 3 份专项（F 运行态 3 失败判定与修复、模块与数据流、深度学习能力加强设计）、`data/` 11 份明细（`per_period_metrics.csv`、`rolling_windows.csv`、`metrics_summary.json`、`archive_gap.json`、`claim_checks.csv`、`position_bias.csv`、`calibration_bins.csv`、`f_runtime_state_repro.json`、`archive_fix_2026347.json`、`artifact_consistency.json`、`flow4_checks.csv`）、`scripts/audit_predictions.py`（仅标准库复算）、`README.md` 与 `commands.md`。

关键读数：245 期 top-8 `0.7829`（基线 0.80，p=0.0716）、top-5 `0.5004`、top-1 `0.0979`、96 期 NLL `2.322409` 差于均匀 `2.302585`；归档缺 `2026320–2026347` 28 期 + 5 期历史空洞；云端 89 列 vs 生产 171 列。

### 18. `deliverables/observability_impl_20261228/`（11 份，37,275 字节，本轮新增）

`feat/observability-audit-20261228` 的落地包（`ddae61b` 首版 + `4c43e90` 二次修复）：`README.md` + `data/`（`closure_checks.json` 状态矩阵、`data_quality_runtime.json`、`smtp_evidence.json`、`archive_gap_manifest.json`、`refspec_record.json`、`calibration_fit.json`、`deep_walkforward.json`、`test_summary.txt`、`test_environment_exceptions.json`、**`contract_pollution_fix.json`**）。

关键结果：契约锁 171（探索值只进 `feature_exploration.json`）、`top_k` 由 `fused_probs` 写时派生、OC 自动写契约加门、校准层上线并登记 `NO_SKILL`（NLL `2.322409→2.301517`、top-8 `0.766667→0.814583`）、P2 深度候选 walk-forward 4/4 `NO_SKILL` 不晋升；新增单测 68 项通过，3.12 全量 unit 4081/20/1（`sys.path` 目录名，基线同失败）。

二次修复（`4c43e90`，见 README **第 7 节「二次修复」**）：F: 部署 `ddae61b` 后契约自检仍为 50 —— `models/feature_versions/latest.json` 与 28 个 `v*.json` 的 `feature_count/feature_cols` 全为 50（历史污染），旧 `contract_guard` 无条件采信特征版本 ⇒ 契约=50 自判合规、`repair_contract_state()` 返回 `repaired=false`。修复要点：契约目标由 `config/ssl_bridge.json::require_contract_cols`（171，只增不减）确定；**特征版本仅当列数=171 才权威**，`<171`/`≠171`/`feature_count` 与 `feature_cols` 长度不一致一律判污染回退 171（`version_ignored=true`）；`repair_contract_state()` 先把污染版本隔离到 `models/feature_versions/quarantine/` 并写 `pollution_registry.json`，只要隔离过即 `repaired=true`；新增 CLI `scripts/repair_contract_state.py`（默认 dry-run，`--apply` 落盘）。归档判据统一为 `scripts/prediction_archive.top8_matches_fused`（成员集合 == `argsort(-fused)[:8]`、非增、边界并列），审计/修复/写时校验共用，修掉此前"边界并列放行成员不同集合"导致的 dry-run 漏检。云端 dry-run：`contract_target=171 / current_select_top=171 / pollution_count=0`（云端无 `feature_versions`）；F: 预期 `pollution_count=29 → repaired=true, quarantined=29`。

### 19. `deliverables/observability_closure_20261228/`（1 份，8,391 字节，本次新增）

2026-12-28 观测中心审计与落地的**闭合报告**：登记两次 `--no-ff` 合并（`1598702`、`3024121`）与两支 commit，汇总审计结论、落地改动、验证读数、`closure_checks` 逐项状态、7 条遗留（F: 待执行、28 期缺口不伪造、SMTP 无证据、refspec 未验证、命中口径变更、CI `workflow` scope、89 vs 171 列）与回滚点。

### 22. `deliverables/nightly_20261229/PLAN_CLOSURE_20261229.md` + 闭环产物（本轮新增）

2026-12-29 报告「下一步计划」6 条逐条闭环：B11 证据驱动阶选择（**否决**：lag3 0.417<0.60、
lag2 退化 0.683）、B9 跨位置非线性对抗（**通过**：z=0.404/0.402，p>0.38）、B2″″ 计数门控 CTW
（**否决**：0.25<0.90、H0 0.0556）、B14 ASM 影子闸门（**通过**：真实 0 触发、阳性对照 3 次）、
P0-1/P0-2 训练帧单一真源与契约 fail-loud（**完成**：11 单测 + `main.py train` 2 秒 fail-fast）、
P1（degrade 完成；predict/fit 与 run_full_pipeline 拆分**受阻**，附 1251 行/467 行与测试覆盖证据）。
代码：`deliverables/radical_20261229/code/{w5_evidence_order,w6_cross_position,w7_count_gated_ctw,
shadow_gate,w8_shadow_gate}.py`；结果：`results/{w5,w6,w7,w8}_*.json`；
工程：`src/core/features/training_frame.py`、`src/core/utils/degrade.py`、
`tests/unit/test_training_frame_20261229.py`。

### 23. P1 重构闭环（2026-12-29 追加）：推理阶段化 + 主链三件套

客户授权后不依赖平台/调度 owner：自建 golden-vector 基线（1500 期训练 + 20 期黄金，55 特征，
`scripts/build_golden_vectors_20261229.py`）、自设 A/B（重构前后 stage 级 1.33e-12 / 端到端 5.05e-13）、
自写槽位与续跑验收用例 23 例。代码：`src/core/models/inference_stages.py`（24 纯函数）、
`src/app/pipeline_parts.py`（`RunLock`/`TaskRunner`/`StatusWriter`/`PipelineCoordinator`）、
`src/core/utils/degrade.py`；测试：`tests/unit/{test_inference_stages,test_predict_parity,test_pipeline_parts}_20261229.py`；
证据：`deliverables/refactor_20261229/{predict_split_evidence,pipeline_split_evidence}.json` 与 `golden/`。
度量：`fit` 457→170 行、`predict` 1251→1140 行、`run_full_pipeline` 467→9 行；
测试 408 passed（新+关联 7 文件）、scheduler 子集 132 passed/1 skipped。

### 24. `deliverables/eve_20261229/`（10 份，96,335 字节，本轮新增）

2026-12-29 夜轮**工程落地轨**交付包（分支 `eng/quality-eve-20261229`，基线 `ea79b63`，4 个提交，已 `--no-ff` 合入 `main`）：

- `PL5_质量梳理与改进建议_eve_20261229.md`：1057 文件 / 300,514 行 / 11,701 函数的 AST 量化基线（8 个 ≥400 行函数、2 个 ≥800 行）、异常面（2,516 handler / 宽泛 1,866 / 纯吞噬 219）、分层违规 1 处与模块级 2-环 2 组、P0–P3 问题清单（问题→影响→建议→优先级）、L1–L4 实施记录与遗留项状态；
- `COMMIT_RECORD.md`：4 个提交 SHA、净变更、逐项门禁结果、bundle 与回滚点；
- `gate_calibration_eve_20261229.json`：13 条候选门控校准（PASS 9 / FAIL 2 / INCONCLUSIVE 2，通过率 0.6923；与上轮登记的 11 条比对一致 10 条、翻面 1 条 `R7_ASMPP` FAIL→INCONCLUSIVE；误杀 0/4、误放行 0/3；KT 一阶混合 e 值功效曲线 δ∈[0,0.3] × n∈{500,1000,2000}×200 reps）；
- `metrics/`（7 份）：`rfe_cache_ab.json`（RFE 持久化缓存同机 A/B：145.45 s → 2.136 s，68.1×、−98.53%，输出 159 列逐列相同，跨进程 2.15 s）、`offline_realrun.json`（`PL5_OFFLINE=1` 离线采集 7823 期 / 0.435 s / 无网络尝试）、`asm_crosscheck.json`（ASM 与 KT 保守标尺功效交叉核对）、`layers.json`（分层违规与 2-环）、`audit_summary.json`（规模/分支/异常分布汇总）、`w2_trivial_solution_audit.json`（W2 平凡解核查：不存在「目标=预测子」缺陷，命题 19 无需降级）、`audit_w2.py`（该核查脚本）。

### 25. `deliverables/radical_eve_20261229/`（17 份，612,969 字节，本轮新增）

2026-12-29 夜轮**激进探索轨**交付包（分支 `research/radical-eve-20261229`，基线 `ea79b63`，已 `--no-ff` 合入 `main`）：

- `docs/PROPOSITION_eve_20261229.md`：命题 22（kneading 序与确定性系数 `A`，22.2 itinerary 保序、22.4 朴素禁止词判据功效恒为 0）、命题 23（`Z_10` 二次族可识别性：CRT 计数公式、零多项式阶 2 ⇒ 函数纤维 = 参数纤维/2、`n*` 是覆盖阈值而非样本量）、命题 24（压缩器开销—功效前沿，24.3 冗余—KL 判据 `R > n·KL`）；
- `docs/PREREGISTRATION_eve_20261229.md`（运行前写定的事前登记阈值）、`docs/EXPERIMENT_LOG_eve_20261229.md`（W1–W3 实测与判定、4 项登记被自证伪、2 处实现 bug 与 2 处口径缺陷的定位过程）、`docs/ROADMAP.md`（B15/B18 下一轮优先级、C20/C21/C22 判死）；
- `code/`：`eve_common.py`、`w1_kneading.py`、`w2_context_mixing.py`、`w2_permutation_deep.py`、`w3_identifiability.py`、`verify_propositions.py`、`run_all.sh`；
- `data/pl5_draws.csv`（7823 期，2004001–2026348，sha256 `d8c383b7…a57c25f`）；
- `results/`：`w1_kneading.json`、`w2_context_mixing.json`、`w2_permutation_deep.json`、`w3_identifiability.json`、`theory_checks_eve.json`（`results/` 命中 `.gitignore`，按归档证据强制入库）。

关键读数：`A = 0.0032`（五位置 `|z| ≤ 1.13`），`INV_min = 3.4M–3.6M > 0` ⇒ 精确否证 `H_det`，污染曲线给出 `ε* = 1.00`；`PPM_L2/L3 π1.0` 功效 0.00（阶 2 冗余 `R ≈ 1962 nat` 是 `n·KL = 766 nat` 的 2.6 倍）；`Φ_par = Φ_fun = ∅`、`T_refute = 2–3` 期；`ge` 位 `p = 0.0050`（0/200）方向与"可压缩"相反 ⇒ INCONCLUSIVE，登记 B15 独立分段复现。

### 26. `deliverables/nightly_20261230/`（2 份，2026-12-30 夜轮新增）

2026-12-30 夜轮**落地轨**（分支 `eng/quality-20261230`，基线 `0bf0793`，`--no-ff` 合入 `main`）：

- `PL5_质量梳理与改进建议_20261230.md`：394 文件 / 154 740 行 / 4 773 函数的 AST 量化基线、8 个 ≥400 行函数清单、异常面（1 308 宽泛 `except`，全树 1 841 ≤ 1 843）、常量重复（`POSITIONS` 37 处）、运行态入库 570 文件、性能基线（样本外验证 2.27 s/期，占日循环 44.6%），8 条问题按「问题→影响→建议→优先级」排列，含 L1 实施记录与「有意不做」的理由；
- `PL5_夜间自主迭代报告_20261230.md`：本轮主报告（结论表、A/B/C/D 四节、双轨对照、门禁与测试读数、推送结果（`0bf0793`→`28fe559`，fast-forward）与交接物、归档清单与缺失项、下轮入口）。

本轮唯一代码改动：`scripts/run_daily_core.py`（6 行）——把 `finished_at` / `total_elapsed_sec` 定格移到 `_write_report()` 之前，修复交付报告「运行时间：… → 」右端恒空；回归锁在 `tests/unit/test_run_daily_core_20261229.py`（+9 行，3 条断言）。门禁 6/6 绿；定向测试 10 passed；`scheduler/pipeline/daily` 子集 160 passed / 1 skipped / 0 failed。

### 27. `deliverables/radical_eve_20261230/`（26 份，2026-12-30 夜轮新增）

2026-12-30 夜轮**探索轨**（分支 `research/radical-eve-20261230`，基线 `0bf0793`，`--no-ff` 合入 `main`）：

- `docs/PREREGISTRATION_eve_20261230.md`（运行前写定的 18 条判据与阈值）、`docs/PROPOSITION_eve_20261230.md`（命题 25 / 25.2 / 25.3 / 25.4 / 26.1–26.5 / 27 的定义、证明与未证边界）、`docs/EXPERIMENT_LOG_eve_20261230.md`（五方向实测、4 条事前判据自证伪、2 个实现 bug、1 条推论撤回）、`docs/ROADMAP.md`（跨轮次路线图：A30–A36 / B16′–B21 / C24–C27）；
- `code/`：`eve_common.py`（扭序编码/块配置/分块反演）、`w1_ge_segment.py`、`w2_multibranch.py`、`w3_adversarial.py`、`w4_causal_states.py`、`w5_forward_test.py`、`verify_propositions.py`、`audit_structure.py`、`run_all.sh`；
- `data/pl5_draws.csv`（7825 期，2004001–2026350）与 `data/pl5_asc_raw.txt`（上游原样抓取）；
- `results/`：`w1_ge_segment.json`、`w2_multibranch.json`、`w3_adversarial.json`、`w4_causal_states.json`、`w5_forward_test.json`、`theory_checks_eve_20261230.json`、`forward_registry.json`、`audit_structure.json` 与 5 份运行日志（`results/` 命中 `.gitignore`，按归档证据强制入库）。

关键读数：命题 25 四类机检全过（直接 itinerary 检查 400×3 次零违反）；`H_2/H_3/H_4^align` 三类同时精确否证（真实数据 15/15 格 `INV>0`，最少 585 万次）；保序随机游走 `A=1.000`、周期 2 时变映射 `A=1.000` ⇒ 逆命题为假（命题 27）；真实数据因果态 **状态数=1、`E=0.0000`、p=1.000**；`C_μ` 饱和（iid 零分布 q95=2.3010 vs `log 10`=2.3026）⇒ 换 `E`（q95=0.0067）；B15 结案（`R=0.0588` 逐位复现，分段 z=1.25/1.23、1.69/0.11 未过门槛，iid z 正偏 +0.5）；前向 2026350 期 Top-8 5/5，累计 `Σlog(10q)=+0.048 nat`。

### 28. `deliverables/archive/2027-01-01/`（42 份，539,968 字节，本轮新增）

2027-01-01 夜轮**合并与收口归档**（基线 `main = b4ceb3f`，两次 `--no-ff` 合并 `3846eac`、`75eedce`，冲突 0）：

- `daily_loop/`（20 份）：`PL5_日循环运行报告_20270101.md`、`daily_run_20270101_232141.json`（六段状态/耗时/指纹）、`oos_validation_46a4a8758c2ec71d.json`、`daily_report_2027001.md`、`prediction_2027001.json`、`training_info.json`、`sum_tail_model.json`、`data_version.json`、`reconciliation_summary.json`、`reconciliation_periods.csv`、`reconciliation_positions.csv`、`previous_prediction_reconciliation.json`、`current_prediction_scoring.json`、`reconcile.py`、`key_log_extract.txt`、`run_meta.txt`、`upstream_check.txt`、`upstream_headers.txt`、`pip_freeze.txt`、`pip_install.log`；
- `engineering/`（9 份）：`GATES_20270101.md`（落地轨门禁表）、`GATE_GRADING_20270101.md` + `gate_grading_20270101.json`（门控分级复核）、`QUALITY_REVIEW_20270101.md`（前 5 条风险 + 主链路段 + 推理热点实测）、`CHANGE_DIFF_20270101.patch`、`bench_20270101.log`、`broad_except_per_file_{current,prev_round}.json`（逐文件对账）、`PUSH_RECORD_20270101.md`（落地轨分支侧原始记录）；
- `engineering/gates/`（11 份）：本轮**合并后重跑**的原始日志（`ruff.log`、`ruff_changed.log`、`big_file.log`、`broad_except.log`、`runtime_vcs.log`、`pytest_related.log`、`pytest_equiv.log`、`e2e_full_pipeline.log`、`pytest_smoke.log`、`pytest_smoke_baseline.log`、`smoke_main.log`）；bundle 克隆校验日志刻意不入库（避免自引用），见共享归档 `BUNDLE_VERIFY_MAIN_20270101.log`；
- 根：`ARCHIVE_META.txt`（41 条 sha256/size 清单 + 排除项说明）、`PUSH_RECORD_20270101.md`（合并提交、门禁数字、推送由协调端执行）。

日循环读数（`PL5_OFFLINE=1 --holdout 320`，独立克隆，Python 3.12.14，23:21:19→23:44:59，**rc=0，六段全 SUCCESS**，manifest `total_elapsed_sec=1397.2 s`）：fetch 0.5 / features 134.3 / **OOS 645.8** / **train 615.7** / predict 0.7 / report 0.0 s；151 契约列、7826 期（2004001–2026351）；样本外 Top-8 **0.8050**（均匀 0.80，**z=+0.50**）⇒ `NO_EDGE`，5 位置中 4 个 ΔNLL 略差于均匀（仅 `shi` −0.0037）；和尾约束层 OOS `NO_SKILL`（ΔNLL +0.004907，n=1565）⇒ `applied=false`（fail-open，不改预测值）；当期预测 2027001 对上游实际 `0 4 2 9 0` **Top-8 3/5**，`Σln(10q)=−0.008474`、`e=0.991562`，并入台账后 20 观测累计 `Σln(10q)=+0.125403`（e=1.1336 ≪ ln 20=2.996）⇒ 无优势证据；上游 **HTTP 200**（0.100 s / 367,328 B，本期未出现 429），SMTP `skipped:no_credentials_in_env`。

逐期对账读数：训练数据 7826 期 0 重复、0 连续性缺口；归档 245 期（2026070–2026319，backfill 120 / email 71 / precomputed_reuse 54），4 处缺期（2026190、2026202–2026203、2026224、2026233）；全量 Top-8 **0.782857**（Top-5 0.500408、Top-3 0.315918、Top-1 0.092245），盘前合规 125 期 **0.7664**（近 30 期 0.7867，z=0.237）；`actual_vs_training_mismatches=0`、`stored_hits_vs_recomputed_mismatches=0` ⇒ `alignment_drift_detected=false`、`temporal_drift_detected=false`；归档尾部缺口 **31 期**（2026319 之后，其中 2026349 已由上一期交付预测 5/5 覆盖）；上一期 2026349 对账 **5/5**（Top-5 4/5、ge 名次 1），`Σln(10q)=+0.086057`。

门禁（合并后实测，日志在 `engineering/gates/`）：ruff PASS（`src scripts` 与改动文件双口径 rc=0）、big_file PASS（6 文件 0 增长）、runtime_vcs PASS（**379 == 379**）、宽泛 except **1848 > 1843（+5，基线既有红，src 1283 与基线相等）**、相关 pytest **394 passed**（68.42 s）、等价性回归 **15 passed**（13.15 s）、`tests/e2e/test_full_pipeline.py` **7 passed**（147.06 s）、`main.py --help`/import/`status` 三条 rc=0；`pytest -m smoke` 无用例（5065 deselected / 0 selected，rc=5，基线同样 5050/0）。

### 29. `deliverables/radical_eve_20270101/`（29 份，546,663 字节，本轮新增）

2027-01-01 夜轮**探索轨**（分支 `research/radical-eve-20270101`，基线 `b4ceb3f`，`47296f1`，已 `--no-ff` 合入 `main`）：

- `docs/PREREGISTRATION_eve_20270101.md`（运行前写定的判据与阈值）、`docs/PROPOSITION_eve_20270101.md`（**P33** 位置序覆盖唯一性 / **P34** 可比对下限、分辨率律与选择膨胀 / **P34.1** 选择-验证分离无偏性 / **P35** 并测 e 过程联合有效性 / **P35.1** λ-混合代价 / **P35.2** 可料 plug-in 与任意时点置信序列 / **P37** 不可压缩性功效边界（含被实验推翻的初版断言）/ **P38** 低次多项式微状态精确可判定性 / **P39** 可识别性碰撞阈值）、`docs/EXPERIMENT_LOG_eve_20270101.md`（A–F 六方向实测、8 条事前判据 FAIL、1 条命题自证伪、1 个继承缺陷）、`docs/ROADMAP.md`（A44–A51 完成 / B36·B40–B42 进行中 / C32–C36 否决）；
- `code/`：`eve_common.py`（`inv_stats_fast` 向量化序反演 + `config_grid` 可比对下限）、`w1_order_search.py`、`w2_comparable_floor.py`、`w3_eproc_multiplicity.py`、`w4_incompressibility.py`、`w5_algebraic_refutation.py`、`w6_forward_registry.py`、`verify_propositions.py`、`run_all.sh`；
- `data/pl5_draws.csv`（7826 期，2004001–2026351，sha256 `edd406b3…b432`）；
- `results/`：6 份实验 JSON + `theory_checks_eve_20270101.json`（**8/8 机检通过**）+ 6 份运行日志 + `tent_bug_audit.json`（`results/` 命中 `.gitignore`，按归档证据强制入库）。

关键读数：**B33** 120 序 × 76 配置全网格 `min INV > 0`（最小 **1 113 599**；M=3 网格最小 **3 426 485**）⇒「任意位置序 + 单标量微状态 + 字典序读出」整类被**精确否证**；真实最优 `A=0.0479` 落在 iid 零带中心（均值 0.0513）。**B34** `sd(A) ≈ c·n^{-1/2}`（指数 −0.50…−0.55，R² ≥ 0.96），`m_eff ≈ n`（与可比对 `m` 可达 10⁶ 无关）⇒ 分辨率由期数决定，全搜索零膨胀 ≤0.05 需 **n ≈ 5.2 万期**；选择-验证分离把 iid 偏置 **0.131** 消除（就地 0.1239 → 跨半 −0.0074），真实数据两向跨半 `A=0.056 / 0.045` ⇒ 无可复现覆盖结构。**B35** 真实 15 规则最大 log e **2.6757 < ln 300=5.7038**（零拒绝），iid 300 流零拒绝、未校正 ln 20 下 4.7%（名义 5%），任意时有效准确率上界 **0.120–0.135**。**B37** 真实数据三压缩器 |z|<2 与置换不可区分，但混沌微状态 z 低至 **−66**（初版"无功效"断言**自证伪**），机制量化为像区间覆盖率 **0.7274 vs 真实 0.0000**。**B38** AFF / QUAD 两族在真实数据上**解集为空**（附 p-进证书），正对照完整复原 `a=37` / `(137,911,7)` ⇒ 多项式微状态族可精确否证。**B39** 一阶非参数确定性类已被否证（**286** 冲突，阈值 √(2m)=447 ≪ 7826），二阶冲突 **0** ⇒ 盲区精确定位在"上下文维度 ≥ 2"。**B36** 前向台账 n=10 累计 `Σln(10q)=−0.6799`（≪ ln 20），2026352 承诺已写（sha256 `2506812a…`），上游 429 使其成为真盲测。

遗留（如实登记，未修）：`uvicorn==0.45.0` 不在索引（`requirements.txt:28` / `requirements-lock.txt:139`，干净环境 `pip install -r` 整单失败）；`predict` 单函数 1,140 行 + 27 个宽泛 `except`（P0，需架构师方案单轮做）；`[silent-except] file:Lnn` 标记 41/42 漂移；`trend`/运行态写入点仍直写 Git 跟踪的 `config/`；归档尾部 31 期无预测（不伪造）；SMTP 无凭据。


### 30. `docs/PROJECT_和尾形态学链_立项书_20270102.md` + `docs/DESIGN_和尾形态学链_引擎与接入_20270102.md`（2 份，31,330 字节，本轮新增）

2027-01-02 **客户规格 `SPEC_v1.0` 立项落地**（分支 `feat/hewei-chain-20270102`，自 `main = 53e29ca` 拉出，**未合并 main**，等客户确认冻结参数）：

- `PROJECT_…立项书`（16,467 字节）：范围与边界（In/Out Scope 表）、模块目录与单向依赖、与现有 pipeline 的五个接入点（任务注册 / 主链开关 / 任务体 / 邮件段落 / 配置与模块治理）、**SPEC §7 步骤0 复述确认全文与待客户确认的 12 项冻结参数清单**、里程碑 M0–M5 与机检判据、验收标准（对齐 §9.2 三条件 + 工程门禁）、风险与应对、三级回滚（关 `enabled` → 停 `params_frozen` → `git revert`）；
- `DESIGN_…引擎与接入`（14,863 字节）：设计不变量 6 条、8 模块职责表、**规格条款 → 实现 → 单测映射表（覆盖 §2.1–§12）**、数据流图、参数清单（25 项，含默认值与依据条款）、如何开启的 5 步、6 类产物说明、三处易误读实现（固定间隔 d>1 语义 / 排除如何落到分位置 / 剔错率与对照显著性算法）、默认关闭与 fail-open 的机检用例清单、已知局限 4 条。

配套代码与测试（不在 `deliverables/` 统计口径内）：

- `src/core/hewei/`（10 个模块，2,031 行）：`params` 冻结参数与指纹、`tails` 和尾与形态判据、`chains` 状态机与共振、`extremes` 极值实证与 4.4 三项校验、`backtest` 向前滚动与随机对照与三条件裁决、`mapping` 排除映射（旧同值口径 / 按位置派生修正版）、`datasource` 数据校验、`report` 产物与邮件段落、`engine` 编排与日循环入口；
- `config/hewei_chain.yaml`（4,396 字节）：`enabled: false`、`params_frozen: false`，含 `pending_customer_confirmation` 9 条；
- `tests/unit/test_hewei_{chain_lifecycle,extremes_robustness,forward_roll,resonance_control,synthetic_controls,daily_wiring}.py` 共 6 份 + `tests/hewei_support.py`（合成数据夹具），合计 1,118 行，**74 条用例全绿**。

关键读数（全部为**合成数据**，未使用真实开奖数据）：正对照（人工植入每 5 期一条 4 长同值链 + 1 期打断，三组合分别指向和尾 5/7/8）→ 裁决「有效规律」，三条件全过（排除力度 2.0/位置、剔错率 0.0、极值 3/3 reliable、`z=−6.57`）；负对照（纯随机，seed 7/11/23/42）→ 一律「未检出显著规律」；无前视证据：改写第 370 期之后全部数字，第 370 期及之前的回测记录与训练段极值表逐字节不变。

遗留（如实登记）：真实数据冻结验证段**未跑**（规格 §7 步骤0 要求先复述确认）；排除力度口径（`active_periods` / `all_periods`）规格存在歧义，两种读数均入产物、裁决口径可配，等客户裁定；`enabled` 置 true 后主链会从 29 步变 30 步，`tests/unit/test_task_graph_contract.py` 的 29 步契约届时需同步更新。

### 31. `docs/REPORT_和尾形态学链_验证结论_20270102.md`（12,068 字节）+ `deliverables/hewei_chain_20270102/`（7 份 / 75,554 字节，本轮新增）

2027-01-02 **真实历史数据冻结验证段结论**（分支 `feat/hewei-chain-20270102`，客户已逐条确认默认参数 → `params_frozen: true`）：

- **裁决：未检出显著规律**（SPEC §9.2 三条件须同时成立）：条件①排除力度 **0.672** < 2（结构性不达标，与样本量无关）；条件②剔错率 **5.785%** vs 随机对照 **9.711%±2.841%**，`z=−1.382`、正态 `p=0.0835`、经验 p=0.12（未达 α=0.05）；条件③极值稳健性 **通过**（8/9 分层 reliable，`P2+P4/up` 因窗口 1→2→3 跳动判「极值不稳定，暂不可用」并禁止参与判定）。
- **落地**：按客户规则 `enabled` 保持 **false**，主链仍 **29 步**，邮件不新增段落，无生产写入；参数保持冻结以便复算（`frozen_signature = 9d64a11376a93e59…`）。
- **数据**：7826 期（2004001–2026351，异常 0）→ 训练 6260 期（≤2022190）/ 验证 **1566 期**（2022191–2026351）；验证段仅 36 期触发、121 次排除、7 次命中；信号仅来自 9 分层中的 4 个。
- **所需样本量**：在「观察效应量真实」前提下，α=0.05、功效 0.8 需 **≈352 次排除**（双臂约 570 次），当前 121 次（34%），折合约 **4552 期验证段（≈12.5 年）**；且条件①随样本增长不会改善，单靠等待无法通过。
- **六类产物**（附录C）：全量在 `results/hewei_chain/20270102_144107_*.{json,jsonl}`（含 20MB/63,641 条逐链日志，不入库）；入库紧凑包 `deliverables/hewei_chain_20270102/{verdict,extremes,control,triggered_periods,chains_summary,latest,MANIFEST}.json`（含每个产物的字节数与 sha256）。
- **代码修正（同轮）**：`backtest.verdict` 的单侧 p 值由 `1−Φ(z)` 改为 `Φ(z)`（下尾方向），新增回归用例 `test_p_value_is_lower_tail_on_z`；裁决逻辑（用 z 与 z_crit 比较）不受影响，修正前后结论一致。

遗留（如实登记）：`enabled` 若未来被打开，主链会变 30 步，届时需同步 `tests/unit/test_task_graph_contract.py` 的 29 步契约；若要提高信号密度（换组合/放宽 `threshold_mode`/`due_horizon`）属改变方法定义，必须重走 SPEC §7 步骤0 并重新冻结验证，**不得在本次验证段上挑最优参数**（§12 禁区）。

### 32. `docs/REPORT_和尾形态学链_排除口径诊断_20270102.md`（14,525 字节）+ `deliverables/hewei_chain_20270102/v2_position_derived/`（3 份 / 67,048 字节，本轮新增）

2027-01-02 **排除口径诊断**（客户质疑「2022311 期 P1–P5 均排除 8，同一数字横扫全部位置」；只读既有产物 + 并列重跑，**不改冻结参数、不覆盖既有产物与 `latest.json`**）：

- **来源**：`decide_exclusions`（`src/core/hewei/backtest.py:29-57` 第 52 行）把 `signals_for`（`chains.py:316-346`）给出的**单一标量** `target_tail` 复制到组合每个覆盖位；触发 5 位同值的唯一条件是第 3 条组合「P1+P2+P3+P4+P5同期」（`config/hewei_chain.yaml:30`）。规格 §8.4 仅调用 `decide_exclude` 而**全文未定义实现**，§8.4 对照为「每期 k 个数字」的数字级口径，§9.1 要求分位置指标，§11 实例 4 只讲多链同指一个和尾（三条链覆盖位置各异）→ 判定 **实现自选映射，偏离规格**；同时如实说明 §2.1 加法结构下「和尾级预测」无法推出唯一位置级排除数字，修正只能是**附加经验假设**。
- **相关性**：36 个触发期**全部只有 1 个不同数字**，覆盖 2/3/5 位分别 11/13/12 期（11×2+13×3+12×5=121）；期级「≥1 命中」观测 7/36、测试期望 10.53（sd 2.68）、z=−1.318、p=0.094；期内命中数恒为 0/1 → 期内负相关、`DEFF=0.737`、等效样本 164≥121 → 原 z **未被高估**（聚类稳健 −1.163、结构保持对照 −1.473、原口径 −1.382，p 均 0.07–0.12），但**排除力度被高估**（0.672 = 1 个数字 × 平均 3.36 位摊出）。
- **巧合**：期望 11.75 次、实际 7 次，精确二项单侧 p=**0.0896**（Poisson 0.101）→ 不构成显著巧合；7 次命中里 5 次来自同一条覆盖 5 位的组合。
- **修正映射并列重跑**（`src/core/hewei/mapping.py`，训练段条件频率每位置取最低频 2 个数字，事件<20 不排除；**默认未启用**）：同冻结指纹 `9d64a113…`、新 run_id `20270102_144107_v2pos`、mapping 签名 `e24bbffe…`，`write_latest=False` 不覆盖入口文件。结果 33 期触发 / 212 次排除 / 剔错率 **10.38%** vs 对照 9.88%（z=+0.24）/ 力度 1.285 → 条件①②不通过、条件③通过 → **裁决仍「未检出显著规律」，原结论不变**；原先的边际优势（5.79% vs 9.71%）在修正后消失，说明其来自口径构造而非位置级信息。
- **完整性**：旧 run `20270102_144107` 重放后 metrics / verdict / frozen_signature 与入库证据包**逐项相等**（未被改写）；新增单测 `tests/unit/test_hewei_exclusion_mapping.py`（10 条，含"旧口径行为固化"与"派生映射无前视"）。

遗留（如实登记）：默认映射仍为旧口径以保证既有 run 可逐位复现；是否切换为 `position_derived` 需客户签字；「排除力度是否只对位置级派生映射生效」列入待确认项；本轮未改任何冻结参数，也未在验证段上挑选参数（SPEC §12）。

### 33. `docs/REPORT_和尾形态学链_位置级共振_20270102.md`（13,619 字节）+ `deliverables/hewei_chain_20270102/v3_position_resonance/`（3 份 / 1,709,346 字节，本轮新增）

2027-01-02 **客户口径变更（方法定义重写）后的 v3 位置级共振**，按 SPEC §7 步骤 0 重走并重新冻结；旧产物 `20270102_144107`（v1 同值复制）与 `20270102_144107_v2pos`（v2 按位置派生）**原样留档、未覆盖**：

- **位置级约束可解**：组合只允许「恰好一个本期未知位置 p + 历史固定期/位（offset≥1）」，链判中断即 `tail(N) ≠ t`，由 `d = (t − S) mod 10` **唯一解出该位置数字**；一个组合只影响一个位置，彻底移除"同值复制"。
- **全枚举不挑选**：目标位 5 × 历史项 k=1/2 × (offset∈{1,2,3} × 位置 5) = **1200 条组合 × 3 形态 = 3600 个形态分层**，枚举域跑数前固定（`combos_signature = b29f5cbceeb8edd2…`），全体结果入证据包。
- **共振 ≥3**：同「位置+数字」须由 ≥3 条**不同组合**同时指向（形态可同可异）；死链不计；同位置多数字过线时取共振条数最多者（等强度取小数字）。
- **极值稳健性**：3352/3600 分层 reliable；248 个不可用**全部**是多窗口跳动（`P2+P4` 类稀疏层 E=1→2→3），按 §4.4 禁止参与判定；E 分布 4:2936、5:559、3:81、6:20、7:2、2:2。
- **验证段（1566 期）**：触发 **1433 期（91.5%，触发过度而非过少）**、排除 3016、命中 314、剔错率 **10.41%**；独立对照 9.923%±0.556%（z=+0.877，p=0.810）、结构保持（时间平移）对照 9.983%±0.542%（z=+0.790）→ **方向为"比随机更差"**；逐位置剔错率 9.21%–11.44%，z∈[−0.56, +1.35]，**BH 校正后 p 全为 0.912**。
- **共振强度分布**：度均值 3.60、最高 8；525/1433 触发期存在「同位置 ≥2 个数字同时过线」；被选中数字近似均匀（各数字 240–365 次）→ 多数票与均匀随机不可区分，说明在 240 条组合/位 的密度下 R≥3 **几乎不构成约束**。
- **裁决**：条件① 按客户口径**不适用**（客户每位置 1 个数字 vs §9.2 每位置 ≥2，冲突已写入报告与证据包，两种读数 1.00 / 0.385 均记录）；条件② **未通过**；条件③ 通过 → **未检出显著规律**；`enabled` 保持 false。
- **敏感性（探索性，不参与裁决）**：R≥3/4/5/6/8 三档剔错率 10.41%/10.63%/11.14%/12.28%/14.29%，z 全为正 → 不存在"换门槛就见效"。
- **所需样本量**：观察效应方向为负，任何样本量都无法使其显著；若假设效应为 7.92% / 6.00%，分别需 2504 / 588 次排除（折合 1301 / 306 期），而当前已有 3016 次 → 不是样本量不足。
- 新增单测 `tests/unit/test_hewei_positional.py`（14 条：枚举完备性、位置级唯一解、run/segment 正确性、R 门槛过滤、无前视、BH/Wilson）。

遗留（如实登记）：v3 为独立诊断实现，**未接入日循环**（避免与主链耦合，如需接入需单独立项）；「全枚举」边界为 k≤2、offset≤3，更大域需重新冻结重跑；共振门槛与组合密度强耦合，需客户同时冻结"组合池规模 + 门槛"；§9.2 条件① 冲突需客户书面裁定。

### 34. `docs/REPORT_和尾形态学链_同峰佐证_20270102.md`（16,432 字节）+ `deliverables/hewei_chain_20270102/v4_same_peak/`（5 份 / 599,625 字节，本轮新增）

2027-01-02 **客户追加口径：同峰佐证（方法定义变更）**，按 SPEC §7 步骤 0 重走并重新冻结，新 run_id `20270102_v4_same_peak`；v1/v2/v3 产物**原样留档、未覆盖**：

- **口径**：同一「位置+数字」被 ≥3 条**不同组合**指向时，这 ≥3 条链的**峰值必须完全一致**（5/3/4 混合不算）。实现为 `roll_forward_positional(..., group_by_peak=True)`，分组键 `(位置, 数字, C)`；**活跃链 peak ≡ 当前连续次数 C**（自诞生只增不减、中断即销毁不复活），故按 C 分组与按历史 peak 分组对活跃链完全等价，产物显式输出 `C` 字段。
- **覆盖率变化（如实）**：触发 **1433（91.5%）→ 1098（70.1%，−21.4pp）**、排除 **3016 → 1695（−43.8%）**、命中 314 → 175、剔错率 **10.41% → 10.32%（−0.09pp）** → 加严只减样本、未换到任何区分度。
- **按 C 的共振分布**：候选 cell C=1..7 为 2591/6764/16839/1922/193/14/1；过线期 C=2 141、C=3 1053、C=4 24（按 C 求和 1218 > 触发期 1098，同期可多 C 过线，跨位置混合 C 期数 83）；实际排除归因 C=2 109 次（9 命中，8.26%）、**C=3 1564 次（164 命中，10.49%）**、C=4 22 次（2 命中）→ **92.3% 排除量集中在 C=3**，其剔错率与对照（9.956%）无异；C=1 无过线（阈值 C≥E−1，E≥3 时门槛≥2），C≥5 无过线，如实列出未做合并修饰。
- **逐位置**：剔错率 9.76%–10.83%，z∈[−0.084, +0.682]，**BH 校正后 p 全为 0.752**；独立对照 9.956%±0.692%（z=+0.533，p=0.703）、结构保持（时间平移）对照 9.902%±0.728%（z=+0.580）→ 方向为"比随机更差"。
- **敏感性（≥3/4/5 条同 C，仅探索）**：触发 1098/721/97，剔错率 10.32%/11.16%/12.04%，z 全为正 → **越严越差**，不存在"加严就见效"。
- **所需样本量**：观察方向与假设相反，任何样本量都无法显著；参考点（若真实效应为正）8.96%→10,673 次排除（≈9,861 期）、7.96%→2,531（≈2,339 期）、6.00%→579（≈535 期），当前 1695 次已超后者 2.9 倍 → 不是样本不足。
- **裁决**：条件① **不适用**（客户每位置 1 个数字 vs §9.2 每位置 ≥2；两种读数 1.00 / 0.216 均记录）、② **未通过**、③ 通过（2552 个在用形态全 reliable）→ **未检出显著规律**；`enabled` 保持 false。
- **代码路径兼容**：`group_by_peak` 默认 `False`，已回归校验 v3 结果逐项不变（1433/3016/314/10.41%）；新增单测 `TestSamePeakEvidence` 5 条（同 C 自洽、比 v3 更严、无前视、默认路径不变、按 C 汇总自洽）。

