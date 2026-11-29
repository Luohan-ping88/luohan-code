# PL5 自监督预训练能力可验证升级 · 系统架构设计与任务分解

| 项 | 内容 |
|---|---|
| 文档名 | `pl5-ssl-pretrain-architecture-2026-11-06` |
| 版本 / 日期 | v1.0 / 2026-11-06 |
| 撰写角色 | 架构师 高见远（Gao） |
| 语言 | 中文（表格为主） |
| 上游输入 | ① `pl5-ssl-pretrain-prd-2026-11-06.md`（R01–R14、M1–M6、8 个 `PL5_*` 开关、G0–G5、T1–T8、Q-A/Q-B/Q-C/D/E/F）② `pl5-ssl-pretrain-context-2026-11-06.md`（10 节真源基线）③ `pl5-ssl-pretrain-guardrail-consistency-2026-11-06.md`（解读 A 裁定） |
| 交付物范围 | **仅本文件一份**。⛔ 本次不写 `src/`、`scripts/`、`config/`、`models/`、`logs/`、`tests/`；⛔ 不写代码实现、不写测试用例代码 |
| 产出边界 | 本文件给出**函数签名、dataclass 字段、Mermaid 图、自然语言伪流程**，⛔ 不给出可直接粘贴的完整实现 |
| 读者 | 主理人 → 工程师（按 T01–T05 批量实现）／ QA（按 G0–G5 验证）／ 审核确认员（客户） |
| 真源分支 | `fix/dtz-stage1-nonhotpath`，HEAD `2000cc5`；`git remote -v` 空（⛔ 禁 push、禁自动 commit） |

## 0. 交付边界与输入采信声明

| 声明 | 内容 |
|---|---|
| 采信原则 | 3 份输入为主理人固化事实，本设计**不重复勘察、不自行取数**；所有行号 / 路径 / 数值均直引输入，未核实项一律列入 §9.5 假设清单而非编造 |
| 价值定位 | **i.i.d. 前提守护 + 表征鲁棒性**。⛔ 本设计不设立、不暗含任何以开奖命中 / Top-8 / 准确率为分子或判据的验收指标；「适应能力提升」严格限定为 PRD §5.5.2 给定的样本外工程性质 |
| 统计口径 | PL5 序列经 7762+ 期检验「频率 / 卡方 / 序列 / 跨位相关性」全部**未拒绝** i.i.d.（±0.70pp CI 半宽）；i.i.d. 是**工作假设**，非已证事实。既有 `0.80` 只作「零假设参照 / 无信息参照」引用。门锁住是系统正确稳态 |
| 护栏定位 | `iid-gain-test-trap` 是**会话级方法论上下文 / 度量工具**，约束「怎么断言结论」，⛔ 不入 git、不改配置、不进 22:45 门禁链；按一致性核对文档 **解读 A** 继续：⛔ 不删护栏、不改 D1–D8、不改 PRD 验收方向。护栏不是本次升级的立项禁令 |
| 项目性质 | 生产栈「自监督」精确扫描 = 0 ⇒ **新建能力并嵌入既有训练链**，不假设任何既有自监督接口 |

---

## 1. 实现方案与框架选型

### 1.1 核心技术难点（5 项）

| # | 难点 | 本设计的消解方式 |
|---|---|---|
| D-1 | 无 `torch` / `tensorflow` / `imblearn`，却要落地「预训练目标」 | 目标族选**表格型掩码位重建 + 去噪一致性**：输入是 5 位离散值 + 只读特征投影，损失是逐位类别交叉熵与余弦一致性，全部可用 `numpy` 闭式解 / `sklearn` 轻量凸优化求解，**无需自动微分与深度网络**（§1.6） |
| D-2 | off 臂必须**逐字节等价**、零新 import、零新增耗时 | **默认路径对既有文件零改动**：阶段做成独立离线脚本，由 22:00 日循环在 `task_train` 之外调度；等价性凭证由 AST 等价性证明 + 自检变异注入出具（§1.5、§4.2） |
| D-3 | 钉行号锁 `_EXEMPT` (文件, 行号, 字面量) 三键，顶部增删行会让 `test_exemptions_are_live` 假红 | 新代码全部落新包 `src/core/ssl_pretrain/`；**首选方案完全不碰** `auto_scheduler_v8.py` / `enhanced_predictor.py`；仅当 Q-A 拍板要求在线衔接时，才在 `task_train()` **函数体内**插入单个 guard，⛔ 不动文件头 / import 区，采用函数内惰性 import，且插入点须位于该文件所有 `_EXEMPT` 登记行号之后并复验（§1.5、§9.2 T4） |
| D-4 | 量化「适应能力」极易滑向预测增益叙事 | 评估层经 `StatAdapter` 单一出口**强制复用**既有统计设施，M1–M6 全部建立在「注入已知合成扰动后的相对量」与「真实数据上的等价性 / 空报率」之上（§8） |
| D-5 | 可回滚、可对比、不进生产路由 | 8 个 `PL5_*` 开关默认全关；产物仅落 `.tmp/`；预训练产出严格限定为**表征初始化 / 正则项 / 辅助统计量**三类，默认 `PL5_SSL_OFFLINE_ONLY=1` 不回灌 `fit()`（§7） |

### 1.2 框架与库选型（⛔ 新增依赖 = 0）

| 层 | 选型 | 理由 | 是否新增 |
|---|---|---|---|
| 数值 / 数组 | `numpy 2.4.4` | 位掩码、加性噪声、闭式最小二乘、余弦相似度、归一化漂移范数；纯数组运算，无框架依赖 | 否 |
| 数据表 / 只读快照 | `pandas 2.3.3` | `data/processed/pl5_processed.csv` 7770 行只读加载、`period.diff()!=1` 22 处跳空定位、`sha256` 校验和 | 否 |
| 统计 / 距离 | `scipy 1.17.1` | 距离与分布校验、TOST 辅助 | 否 |
| 轻量表征与求解 | `scikit-learn 1.8.0` | `StandardScaler` / `PCA`(截断 SVD) / 逐位多项 `LogisticRegression` 构成 `RepresentationProjector` 与 F1 重建头；全部为凸优化或闭式解，7770 量级秒级收敛 | 否 |
| 梯度提升（可选对照） | `lightgbm 4.6.0` / `xgboost` | 仅作为 F1 重建头的可选基线对照（P2 预注册），**非必需** | 否 |
| 多重比较 | `statsmodels.multipletests(method="fdr_bh")` | 已由 `scripts/_perm_grid_parity.py` 在 venv 内实际使用，视为既有可用，⛔ 不新增 | 否 |
| 配置解析 | 标准库 `os.environ.get` + `json` + `dataclasses` + `hashlib` + `pathlib` | 沿用真源 §8 开关范式；零依赖 | 否 |
| ⛔ 禁用 | `torch` / `tensorflow` / `imblearn` / 任何深度网络框架 | 实测 `False`；`requirements.txt:9-10` 明令禁装 | ⛔ |

**结论**：预训练目标族全部落在「经典 / 轻量 ML」射程内；本设计**不修改 `requirements.txt`**（含 `:9-10`），不改任何依赖声明。

### 1.3 架构模式与分层

采用**分层 + 端口适配器（Hexagonal 轻量化）+ 预注册清单**组合，避免为一个离线能力引入过度抽象：

```
编排层  SSLPretrainStage / scripts/run_ssl_pretrain_offline.py
   ↓ 依赖倒置（只依赖接口，不依赖既有 scripts 路径）
领域层  PerturbationBuilder · SSLObjective(F1) · RepresentationProjector · SSLEvaluator · ControlReport
   ↓ 唯一出口
端口层  StatAdapter  ──→  既有统计设施（零改动复用）
   ↓
配置层  SSLConfig / ConfigResolver / _contracts（契约断言、异常、常量）
```

| 模式 | 落点 | 作用 |
|---|---|---|
| 分层 | 新包 5 层目录语义（配置 / 数据 / 目标 / 评估 / 编排） | 每层可独立单测，符合可测试性 |
| 端口适配器 | `StatAdapter` 是评估层访问既有统计设施的**唯一出口** | 以结构手段保证「⛔ 不得另起 / 事后换零分布」可执行、可审查 |
| 依赖倒置 | `SSLObjective` 为接口、`F1MaskedDenoiseObjective` 为实现；F2/F3 走 `registry.py` 预注册 | P2 多目标族对比可插拔，且⛔ 预注册后不得换目标族 |
| 策略 | 四类扰动为 `PerturbationSpec.kind` 策略枚举 + 强度档 | 强度分档全表报告，⛔ 不事后挑档 |
| 契约式设计 | `_contracts.py` 提供 `assert_feature_cols_untouched` / `assert_report_dir_safe` / `assert_no_new_labels` | 把硬约束变成运行时断言，而非文档承诺 |

### 1.4 接线策略：默认「零改动」+ 受控「在线衔接」备选

| 路径 | 触发条件 | 对既有文件的影响 | 在线计时 | 钉行号锁风险 |
|---|---|---|---|---|
| **A（默认，首选）** | `PL5_SSL_OFFLINE_ONLY=1`（Q-A 未拍板默认） | `auto_scheduler_v8.py`、`enhanced_predictor.py` **零改动**；阶段作为独立离线脚本在 `task_train` 之外调度，重放同一只读数据快照 + `FeatureEngineer`（只读），产出仅落 `.tmp/`，**不回灌 `fit()`** | 增量 = **0 秒**，且不调用 `log_status("深度学习", …)`、不计入 `training_duration` | **零** |
| **B（受控备选）** | 客户 Q-A 明确要求在线衔接，且给出 Q-B 秒数上限 | 仅在 `task_train()`（`:3163`）**函数体内**、`FeatureEngineer` 与 `fit()` 之间插入 1 个 guard（6–10 行，函数内惰性 import）；⛔ 不动文件头 / import 区；⛔ **绝不在 `EnhancedPL5Predictor.fit()` 内部插入** | ≤ Q-B 拍板秒数，超时即回退 A | 高，须按 §9.2 T4 五项约束复验 |

> 说明：PRD R04 要求「可选分支位于 `FeatureEngineer` 与 `fit` 之间」，在路径 A 下指**数据流语义**（同一份只读快照、同一特征工程产物、同一 period 区间），物理调度在 `task_train` 之外；A/B 可比性由「同窗 + 同数据 + 同种子 + 快照 `sha256`」四元契约保证（§7）。这既满足 R04 语义，又使 off 臂逐字节等价天然成立。

### 1.5 预训练目标技术形态：无 torch/TF 如何成立（⛔ 不含实现）

**F1 掩码位重建 / 去噪一致性（P0 唯一落地目标族）**

| 组成 | 数学形态（自然语言描述） | 纯栈实现依据 |
|---|---|---|
| 掩码位重建 | 对**已有真实记录**的 5 位整数向量施加位掩码，被遮蔽位以哨兵值占位；由可见位预测被遮蔽位的类别分布，损失取逐位类别交叉熵，与逐位均匀 `p=0.1` 的零假设参照对齐 | 5×10 维表格多分类，`sklearn` 多项 LogisticRegression 或 `numpy` 闭式最小二乘可解，无需反向传播 |
| 去噪一致性 | 清洁 `x` 与退化 `δ_s(x)` 经 `RepresentationProjector`（标准化 + 截断 SVD）映射到 `z`；一致性损失 = `1 − cos(z(x), z(δ_s(x)))`，等价于归一化漂移范数 | `numpy` 点积 / 范数 + `sklearn` 线性投影，闭式 |
| 分布矩 / 熵正则 | 逐位类别矩与香农熵贴近数据分布基线（每位均值 4.4959–4.5414、每位熵 3.3207–3.3215 bits、均匀理论 3.3219 bits） | `numpy` 直方图 + 闭式标量，无需求导框架 |

**关键口径**：绝对重建水平**只对标零假设参照，不作能力量**；合法量是退化幅度 `ΔL(s)` / `ΔC(s)` 关于强度 `s` 的斜率、`S_rep` 稳定性、以及 on/off 相对差（M1/M2）。样本量 7770 量级、特征维度低 ⇒ 闭式 / 凸优化秒级完成，天然满足 M6 性能护栏与「独立离线阶段」。

**F2（时段 / 子窗对比，P1）与 F3（分布矩 / 熵一致性，P2）**：仅通过 `registry.py` **预注册**枚举占位，不在 P0 实现；⛔ 预注册后不得换目标族或换零分布（防 forking paths）。F2 的辅助标签来源只允许复用 `uniformity_scan.drift_any` 与 `IIDBreakoutMonitor.breakout_alert` 统计量，⛔ 非开奖标签。

---

## 2. 文件清单

> 相对根目录 `F:\PL5`。「行数估算」为设计期估算，供工程师排期，非硬指标。「触碰钉行号锚点」列指是否会触及 `tests/unit/test_o37_logger_namespace.py::_EXEMPT` 三键 / `PYTEST_CRITICAL_FILES` / 隔离断言。

### 2.1 新建文件（全部新文件，⛔ 不动任何既有文件头）

| # | 相对路径 | 新建/修改 | 行数估算 | 职责 | 触碰钉行号锚点 |
|---|---|---|---|---|---|
| 1 | `src/core/ssl_pretrain/__init__.py` | 新建 | ~20 | 包导出、版本常量、⛔ 惰性导入约定（顶层不 import 重模块） | 否 |
| 2 | `src/core/ssl_pretrain/_contracts.py` | 新建 | ~90 | `SSLStageError` / `SSLContractViolation` 异常族；`assert_feature_cols_untouched` / `assert_report_dir_safe` / `assert_no_new_labels` / `assert_no_smote` / `assert_repeat_rows_not_pattern` 契约断言；共享常量 | 否 |
| 3 | `src/core/ssl_pretrain/config.py` | 新建 | ~130 | `SSLConfig` dataclass、`ConfigResolver`（8 个 `PL5_*` 开关解析、别名收敛、`report_dir` 白名单校验、启用语义判定） | 否 |
| 4 | `src/core/ssl_pretrain/snapshot.py` | 新建 | ~90 | 只读 CSV 快照加载、`sha256` 校验和、同窗 / 同数据 / 同种子四元契约、22 处跳空定位与标注、280 重复行「非模式」标注 | 否 |
| 5 | `src/core/ssl_pretrain/perturbation.py` | 新建 | ~210 | `PerturbationSpec` / `PerturbedBatch` dataclass、`PerturbationBuilder` 四类扰动（分布变化 λ / 模式差异 w / 噪声 ε / 不完整记录 ρ）与强度分档 | 否 |
| 6 | `src/core/ssl_pretrain/_validators.py` | 新建 | ~100 | 扰动合法性校验：⛔ 不生成新标签、⛔ 不引入 `imblearn`/SMOTE、⛔ 280 重复行不作模式、22 跳空仅作强度锚并放大标注、退化幅度有界 | 否 |
| 7 | `src/core/ssl_pretrain/representation.py` | 新建 | ~110 | `RepresentationProjector`：纯 `numpy`/`sklearn` 的标准化 + 截断 SVD，输出 `z(x)` 供 M2 使用 | 否 |
| 8 | `src/core/ssl_pretrain/objectives.py` | 新建 | ~220 | `SSLObjective` 接口、`F1MaskedDenoiseObjective` 实现、`SSLObjectiveResult`（表征初始化 / 正则项 / 辅助统计量三类产出） | 否 |
| 9 | `src/core/ssl_pretrain/regularizers.py` | 新建 | ~90 | 一致性正则与分布矩 / 熵正则的纯 `numpy` 标量实现；F2/F3 预留挂点 | 否 |
| 10 | `src/core/ssl_pretrain/registry.py` | 新建 | ~80 | 目标族 `F1/F2/F3` 与指标族 `M1–M6` **预注册冻结清单**；⛔ 预注册后不得增删 / 换零分布 | 否 |
| 11 | `src/core/ssl_pretrain/stat_adapter.py` | 新建 | ~170 | 既有统计设施**唯一防腐层出口**：`bh_reject` / `wilson` / `tost_equivalence`+`cells_equivalent` / `fdr_bh` / `drift_any` / `breakout_alert` / `null_mc_harness` / `ast_equivalence`；⛔ 不另起零分布 | 否 |
| 12 | `src/core/ssl_pretrain/evaluator.py` | 新建 | ~270 | `MetricRecord` dataclass、`SSLEvaluator`（M1–M6、阳性对照先行、阴性对照、TOST、双数字与 `Gap_M`、BH-FDR、准入门断言点） | 否 |
| 13 | `src/core/ssl_pretrain/report.py` | 新建 | ~170 | `ControlReport` 对照报告 schema（PRD §6.3 全字段）、`ReportWriter`（只写 `.tmp/`，⛔ 不写 `logs/`） | 否 |
| 14 | `src/core/ssl_pretrain/stage.py` | 新建 | ~200 | `SSLPretrainStage` 编排器、`run_ssl_pretrain_stage()` 模块级入口、`StageResult`（`elapsed_offline_s` / `online_delta_s=0.0` / `active`） | 否 |
| 15 | `scripts/run_ssl_pretrain_offline.py` | 新建 | ~130 | **默认路径 A** 的独立离线入口：只读快照 → 重放 `FeatureEngineer`（只读）→ `run_ssl_pretrain_stage` → 退出码；⛔ 不进 `task_train` 主链计时 | 否 |
| 16 | `scripts/verify_ssl_equivalence.py` | 新建 | ~120 | off 臂 AST 等价性凭证：复用 `scripts/verify_o9_equivalence.py` 范式 + 自检变异注入，输出 `equivalence_proof.json` 到 `.tmp/` | 否 |
| 17 | `tests/unit/test_ssl_pretrain_config.py` | 新建（QA 产出） | ~90 | 配置解析 / 默认 off / 别名收敛 / `report_dir` 白名单 / `is_active()` 单测 | 条件（见 T2） |
| 18 | `tests/unit/test_ssl_pretrain_perturbation.py` | 新建（QA 产出） | ~110 | 四类扰动合法性 / 22 跳空锚 / 280 非模式 / 快照校验和单测 | 条件（见 T2） |
| 19 | `tests/unit/test_ssl_pretrain_evaluator.py` | 新建（QA 产出） | ~120 | M1–M6 复用清单 / 表观+样本外双列 / FDR / 退出码 2 单测 | 条件（见 T2） |
| 20 | `tests/unit/test_ssl_pretrain_stage.py` | 新建（QA 产出） | ~100 | 编排顺序 / off 臂零成本 / 产物路径 / 异常「静默成功零容忍」单测 | 条件（见 T2） |

> ⛔ 上表 17–20 仅为**登记规划**：本设计不含任何测试用例代码，测试由 QA 按 G0–G5 独立产出。

> ⚠️ **设计与实现的差异（2026-11-06 独立复核，务必先读）**
>
> 上表是**设计设想清单**，⛔ 不得当作已交付文件清单引用。实测差异：
> 1. 下列 **7 类组件在实现里全部不存在，且全仓零引用**——属**设计设想，未实现**：
>    `_contracts.py`、`_validators.py`、`registry.py`、`regularizers.py`、
>    `report.py`、`pretrain_result.py`、`metric_registry.py`。
>    其设计职责已内聚到别处：`SSLStageError` / `SSLContractViolation` → `config.py`；
>    `ControlReport` / TOST / 放行门 → `evaluate.py`；`SSLObjectiveResult` /
>    `RepresentationProjector` → `objective.py`。
> 2. 另有 **5 项未按设计单独成文件，而是合并 / 改名**：`snapshot.py` + `perturbation.py`
>    → `data.py`；`representation.py` + `objectives.py` → `objective.py`；
>    `stat_adapter.py` → `stats.py`；`evaluator.py` → `evaluate.py`。
> 3. 实际交付为 **9 个文件**，权威清单见
>    `pl5-ssl-pretrain-delivery-2026-11-06.md` §5.1。

### 2.2 修改 / 明确零改动文件

| # | 相对路径 | 新建/修改 | 行数估算 | 职责 | 触碰钉行号锚点 |
|---|---|---|---|---|---|
| 21 | `src/app/auto_scheduler_v8.py` | **条件修改**（仅路径 B） | 6–10 | `task_train()`（`:3163`）**函数体内**、`FeatureEngineer` 与 `fit()` 之间插入单个 `if` guard，函数内惰性 import；默认 off 不 import、不执行。`PL5_SSL_PRETRAIN` 判定沿用 `os.environ.get` 范式（参照 `:3563 PL5_FEATURE_GROUP_GATE`、`:4416 PL5_DETECTION != "0"`） | **是（高危）**：⛔ 不动文件头 / import 区；插入点须位于该文件所有 `_EXEMPT` 登记行号之后；插入后跑 `test_exemptions_are_live` 复验；⛔ 不在 `fit()` 内部插入 |
| 22 | `src/core/models/enhanced_predictor.py`（`:1284 fit`） | **零改动**（登记为锚点） | 0 | ⛔ 一律不动；`predict` / `predict_position` 签名与返回结构不动；`feature_cols` 171 列不动 | 是（登记为零改动锚点，⛔ 顶部不得增删行） |
| 23 | `tests/conftest.py`（`ISOLATION_TARGET_MODULES` 46） | **条件修改** | 1–2 | 仅当新模块写生产状态时才登记；本设计默认**不写生产状态**，默认不登记 | 是（T1 放行前复验，防静默假绿） |
| 24 | `scripts/daily_check.py:232-263`（`PYTEST_CRITICAL_FILES` 19） | **条件修改** | 1–2 | 仅当新增测试纳入关键集时同步维护；⛔ 不删 / 不移既有测试 | 是（T2 放行前复验） |
| 25 | `config/state_registry.yaml` | **条件修改** | 1–3 | 仅当引入新生产状态键时登记；默认路径 A 不引入 | 否 |
| 26 | `models/feature_versions/CONTRACT_LOCK.json` | **零改动** | 0 | `{locked:true, select_top:171, rfe, decorrelate:true, forbid_full_features:true}` 只读，⛔ 禁弱化、仅可叠加 | 否 |
| 27 | `models/enhanced_predictor_v10.pkl`（顶层 `feature_cols`） | **零改动 / 只读** | 0 | 171 列真源，只读校验 | 否 |
| 28 | `requirements.txt`（尤其 `:9-10`） | **零改动** | 0 | 新增依赖 = 0；⛔ 严禁改 TF/torch 禁装条款 | 否 |
| 29 | `scripts/check_evolution_discipline.py`、`docs/MODEL_EVOLUTION_DISCIPLINE.md`、D1–D8 相关 | **零改动** | 0 | 按解读 A：⛔ 不删护栏、不改纪律、不改验收方向 | 否 |
| 30 | `_archive/auto_20261025/src/core/data/augmentation.py` | **零改动 / 零引用** | 0 | ⛔ 不复活、不复用、不 import `imblearn`/SMOTE | 否 |

### 2.3 文件清单自检

| 项 | 结论 |
|---|---|
| 新代码是否全部放新文件 | ✅ 20 个新建文件全部在 `src/core/ssl_pretrain/`、`scripts/`、`tests/unit/` |
| 既有文件是否只在函数体内插入 | ✅ 唯一可能插入点是 21 号 `task_train()` 函数体；⛔ 不动 import 区 / 文件头 |
| 是否在 `fit()` 内部插入 | ⛔ 否（22 号明确零改动） |
| 是否触碰推理接口 / 契约锁 / 依赖声明 | ⛔ 否（22、26、27、28 全为零改动） |
| 产物是否落 `.tmp/` | ✅ 13、15、16 号写入路径统一 `.tmp/ssl_pretrain/...`，⛔ 不落 `logs/` |

---

## 3. 数据结构与接口

### 3.1 类图（Mermaid classDiagram）

```mermaid
classDiagram
    class SSLConfig {
        <<dataclass frozen>>
        +enabled: bool
        +objective: str
        +drift_lambda: float
        +perturb_profile: dict
        +seed: int
        +ab_arm: str
        +report_dir: str
        +offline_only: bool
        +inject_to_fit: bool
        +is_active() bool
    }
    class ConfigResolver {
        +SWITCH_KEYS: tuple
        +resolve(env) SSLConfig
        +is_enabled(raw) bool
        +validate_report_dir(p) Path
        +resolve_offline_alias(env) bool
    }
    class PerturbationSpec {
        <<dataclass frozen>>
        +kind: str
        +level: int
        +intensity: float
        +anchor: str
        +description: str
    }
    class PerturbedBatch {
        <<dataclass>>
        +clean: ndarray
        +degraded: ndarray
        +mask: ndarray
        +spec: PerturbationSpec
        +period_index: ndarray
        +snapshot_sha256: str
    }
    class Snapshot {
        +load(csv_path) DataFrame
        +sha256() str
        +period_window() tuple
        +gap_anchor_count() int
        +distribution_baseline() dict
    }
    class PerturbationBuilder {
        -seed: int
        -validator: Validators
        +build(df, profile) Iterator~PerturbedBatch~
        +apply_mask(x, rho) ndarray
        +apply_noise(x, eps) ndarray
        +apply_window(x, w) ndarray
        +apply_drift(x, lam) ndarray
        +levels() list~PerturbationSpec~
    }
    class Validators {
        +assert_no_new_labels(a, b) void
        +assert_no_smote(ctx) void
        +assert_repeat_rows_not_pattern(df) void
        +assert_gap_anchor_only_strength(spec) void
        +assert_bounded_degradation(a, b) void
    }
    class RepresentationProjector {
        -scaler: object
        -proj: object
        +fit(x) void
        +transform(x) ndarray
        +fit_transform(x) ndarray
        +export_init_state() dict
    }
    class SSLObjective {
        <<interface>>
        +objective_id() str
        +fit(batches) SSLObjectiveResult
        +encode(x) ndarray
        +recon_loss(clean, degraded) float
        +consistency(clean, degraded) float
    }
    class F1MaskedDenoiseObjective {
        -projector: RepresentationProjector
        -seed: int
        +fit(batches) SSLObjectiveResult
        +encode(x) ndarray
        +recon_loss(clean, degraded) float
        +consistency(clean, degraded) float
    }
    class SSLObjectiveResult {
        <<dataclass>>
        +objective_id: str
        +init_state: dict
        +regularizer: float
        +aux_stats: dict
        +levels: list
    }
    class MetricRecord {
        <<dataclass>>
        +metric_id: str
        +apparent: float
        +oos: float
        +gap_m: float
        +wilson_ci: tuple
        +q_value: float
        +passed: bool
        +assertion_site: str
        +reused_facility: str
    }
    class ControlReport {
        <<dataclass>>
        +report_version: str
        +generated_at: str
        +data_window: tuple
        +snapshot_sha256: str
        +distribution_baseline: dict
        +arm: str
        +seed: int
        +perturb_levels: list
        +metrics: list~MetricRecord~
        +negative_control: dict
        +positive_control: dict
        +equivalence: dict
        +reuse_checklist: dict
        +verification: dict
        +registration: dict
        +final_verdict: str
    }
    class SSLEvaluator {
        -config: SSLConfig
        -stats: StatAdapter
        +evaluate(objective, batches, oos_batches) ControlReport
        +compute_m1(...) MetricRecord
        +compute_m2(...) MetricRecord
        +compute_m3(...) MetricRecord
        +compute_m4(...) MetricRecord
        +compute_m5(...) MetricRecord
        +compute_m6(...) MetricRecord
        +run_positive_control(...) dict
        +run_negative_control(...) dict
        +run_tost(...) dict
        +assert_gate(metric, gate) void
    }
    class StatAdapter {
        +bh_reject(pvals, q) list
        +wilson(k, n) tuple
        +tost_equivalence(a, b, bound) dict
        +cells_equivalent(a, b) list
        +fdr_bh(pvals, alpha) list
        +drift_any(series) bool
        +breakout_alert(series) bool
        +null_mc_harness(cfg) dict
        +ast_equivalence(paths) dict
    }
    class LegacyStatistics {
        <<existing, zero-change>>
        +_iid_equivalence_audit.py
        +_perm_grid_parity.py
        +selflearn_null_mc_harness.py
        +metrics.uniformity_scan
        +IIDBreakoutMonitor
        +verify_o9_equivalence.py
        +p1_v2_null_mechanism_probe.py
    }
    class ReportWriter {
        -root: Path
        +write(report) Path
        +to_dict(report) dict
        +assert_safe_root() void
    }
    class StageResult {
        <<dataclass>>
        +active: bool
        +report_path: Path
        +objective_result: SSLObjectiveResult
        +elapsed_offline_s: float
        +online_delta_s: float
        +exit_code: int
    }
    class SSLPretrainStage {
        -config: SSLConfig
        +run(df, feature_cols) StageResult
        +run_ssl_pretrain_stage(df, feature_cols, config)$ StageResult
    }
    class OfflineRunner {
        <<scripts/run_ssl_pretrain_offline.py>>
        +main() int
    }

    ConfigResolver ..> SSLConfig : 创建
    SSLPretrainStage --> SSLConfig : 使用
    SSLPretrainStage --> PerturbationBuilder : 编排
    SSLPretrainStage --> SSLObjective : 编排
    SSLPretrainStage --> SSLEvaluator : 编排
    SSLPretrainStage --> ReportWriter : 编排
    SSLPretrainStage ..> StageResult : 产出
    Snapshot ..> PerturbedBatch : 提供快照 sha256
    PerturbationBuilder --> PerturbedBatch : 产出
    PerturbationBuilder --> PerturbationSpec : 产出
    PerturbationBuilder --> Validators : 强制校验
    PerturbedBatch --> PerturbationSpec : 组合
    SSLObjective <|.. F1MaskedDenoiseObjective : 实现
    F1MaskedDenoiseObjective --> RepresentationProjector : 组合
    F1MaskedDenoiseObjective ..> SSLObjectiveResult : 产出
    SSLEvaluator --> MetricRecord : 产出
    SSLEvaluator --> ControlReport : 产出
    ControlReport --> MetricRecord : 聚合 M1–M6
    SSLEvaluator --> StatAdapter : 唯一出口
    StatAdapter ..> LegacyStatistics : 零改动复用, 不另起零分布
    ReportWriter ..> ControlReport : 序列化落 .tmp/
    OfflineRunner ..> SSLPretrainStage : 默认路径 A 调用
```

### 3.2 dataclass 字段口径（补充约束）

| 类型 | 关键字段约束 |
|---|---|
| `SSLConfig` | `enabled` 由 `PL5_SSL_PRETRAIN` 判定；`offline_only` 由 `PL5_SSL_OFFLINE_ONLY` **或别名** `PL5_SSL_PRETRAIN_OFFLINE_ONLY` 判定（§7 命名收敛）；`report_dir` 必须经 `validate_report_dir` 白名单（只允许 `.tmp/` 前缀），⛔ 防止指向哨兵盲区造成假绿；`inject_to_fit` 默认 `False`（路径 A 下恒为 `False`） |
| `PerturbationSpec` | `kind ∈ {drift, noise, mask, window}`；`level ∈ {0,1,2,3}`（λ0=0 为阴性档）；`anchor ∈ {synthetic, real-gap, real-window}`；强度必须显式标注，⛔ 不事后挑档 |
| `PerturbedBatch` | `clean` 与 `degraded` **同行同源**，⛔ 不生成新标签、⛔ 不新增行；`clean` 恒为真实记录或其只读投影；`snapshot_sha256` 用于 A/B 同数据校验 |
| `SSLObjectiveResult` | 产出**仅**三类：`init_state`（表征初始化参数）、`regularizer`（标量正则项）、`aux_stats`（各档 L/C 曲线、逐位熵 / 矩）；⛔ 不含任何可直接写入生产模型的权重文件；默认不加载进 `fit()` |
| `MetricRecord` | `apparent` / `oos` **双列必填**；`gap_m = abs(apparent − oos)` 显式记录（M=6 时 Type M 参照虚高约 4pp）；`passed` 以 `oos` 为准；`reused_facility` 记录所用既有统计函数，供 D8 签核 |
| `ControlReport` | 字段严格对齐 PRD §6.3；`final_verdict` 只能是「达标」或「未达准入门」两类，**未过门须含「锁住 = 系统正确稳态」表述**，⛔ 不写任何等待 / 攒样本计划；`reuse_checklist` 为 §4.6 七项设施逐项「已复用 / 未替换」 |

### 3.3 关键函数签名（⛔ 仅签名，不含实现）

| 模块 | 签名 | 契约 |
|---|---|---|
| `config.py` | `resolve_ssl_config(env: Mapping[str, str] | None = None) -> SSLConfig` | 默认全关；不 import 任何新模块即返回 `enabled=False` |
| `config.py` | `ConfigResolver.is_enabled(raw: str | None) -> bool` | 值**不在** `("0","false","off","no","")` 时才启用 |
| `config.py` | `ConfigResolver.validate_report_dir(p: str | Path) -> Path` | 非 `.tmp/` 前缀抛 `SSLContractViolation` |
| `snapshot.py` | `Snapshot.load(csv_path: Path) -> pd.DataFrame` | 纯只读；7770 行、`2004001→2026295`、5 位 int64 0–9 无 NaN |
| `perturbation.py` | `PerturbationBuilder.build(df: pd.DataFrame, profile: dict) -> Iterator[PerturbedBatch]` | 四类 × 4 档 × 5 固定种子；同窗同种子 |
| `objectives.py` | `SSLObjective.fit(batches: Iterable[PerturbedBatch]) -> SSLObjectiveResult` | 纯 `numpy`/`sklearn`；阶段可跳过 |
| `objectives.py` | `SSLObjective.recon_loss(clean: ndarray, degraded: ndarray) -> float` | 绝对水平只对标零假设参照 |
| `evaluator.py` | `SSLEvaluator.evaluate(objective: SSLObjective, batches, oos_batches) -> ControlReport` | 阳性对照先行；阴性对照同时报；M1–M6 全算 |
| `evaluator.py` | `SSLEvaluator.assert_gate(metric: MetricRecord, gate: str) -> None` | 断言点即 G0–G5 判定落点；失败抛 `SSLStageError`，⛔ 不静默 |
| `report.py` | `ReportWriter.write(report: ControlReport) -> Path` | 只写 `.tmp/`；⛔ 不写 `logs/`、`models/`、`data/`、`health/`、`config/` |
| `stage.py` | `run_ssl_pretrain_stage(df: pd.DataFrame, feature_cols: Sequence[str], config: SSLConfig) -> StageResult` | `feature_cols` 只读传入；断言 171 列未被修改；`online_delta_s` 默认 `0.0` |
| `scripts/verify_ssl_equivalence.py` | `main() -> int` | 复用 `verify_o9_equivalence.py` AST 等价性证明 + 自检变异注入；非零退出码 = 凭证失败。⚠️ **该脚本只做 AST 比对（`git show HEAD:<file>` vs 工作树），不生成任何基线**；凭证字段 `production_files_unchanged` 的**实际覆盖范围是 3 文件 5 函数**（`src/app/auto_scheduler_v8.py::task_train`、`src/core/models/enhanced_predictor.py::fit` / `predict` / `predict_position`、`src/core/data/collector.py::update_data`），**不是整文件比对** |
| `scripts/run_ssl_pretrain_offline.py` | `main() -> int` | 独立离线入口；不调用 `log_status("深度学习", …)`；不计入 `training_duration` |

### 3.4 接口关系要点

| 关系 | 约束 |
|---|---|
| `SSLEvaluator → StatAdapter` | **唯一出口**。评估层⛔ 不得直接 import `scripts/*` 或自造零分布；`reuse_checklist` 由 `StatAdapter` 调用记录自动生成 |
| `StatAdapter → LegacyStatistics` | 零改动复用 7 项设施；⛔ 不替换、不 bypass、不事后换零分布（D8） |
| `SSLObjective ⇢ F2/F3` | 仅经 `registry.py` 预注册；⛔ 预注册后不得换目标族 |
| `SSLPretrainStage ⇢ fit()` | 路径 A **无调用关系**；路径 B 亦仅在 `fit()` 之前以「可选表征初始化 / 正则项」形式提供输入，⛔ 不进入 `fit()` 函数体 |
| `ConfigResolver → _contracts` | 任何契约违反抛异常并写 `.tmp/` 的 `FAILED` 记录，⛔ 静默成功零容忍 |

---

## 4. 程序调用流程

### 4.1 时序图（Mermaid sequenceDiagram）

```mermaid
sequenceDiagram
    autonumber
    participant LOOP as 22:00 日循环调度器
    participant TT as task_train<br/>auto_scheduler_v8.py:3163
    participant CFG as ConfigResolver<br/>config.py
    participant OFF as OfflineRunner<br/>run_ssl_pretrain_offline.py
    participant SNAP as Snapshot<br/>snapshot.py
    participant FE as PL5DataCollector / FeatureEngineer<br/>（既有，只读重放）
    participant STG as SSLPretrainStage<br/>stage.py
    participant PB as PerturbationBuilder<br/>perturbation.py
    participant OBJ as F1MaskedDenoiseObjective<br/>objectives.py
    participant EV as SSLEvaluator<br/>evaluator.py
    participant SA as StatAdapter<br/>（既有统计设施唯一出口）
    participant RW as ReportWriter<br/>report.py
    participant FIT as EnhancedPL5Predictor.fit<br/>enhanced_predictor.py:1284

    LOOP->>TT: 触发主链任务 4「深度学习训练」
    TT->>CFG: os.environ.get("PL5_SSL_PRETRAIN")
    CFG-->>TT: enabled=False（默认）

    alt 【off 臂：默认生产路径，零成本】
        Note over TT,FIT: 不 import 任何新模块、不执行任何新分支<br/>既有语句序列与升级前逐字节等价<br/>在线增量 = 0 秒；AST 等价性凭证由 verify_ssl_equivalence.py 出具
        TT->>FE: PL5DataCollector().update_data() → FeatureEngineer（原样）
        FE-->>TT: df, feature_cols(171)
        TT->>FIT: fit(df, feature_cols, parallel=True, incremental=False)（原样）
        FIT-->>TT: validate_candidate_model() → save_models()（原样）
    else 【on 臂 · 路径 A：独立离线阶段（PL5_SSL_PRETRAIN 启用 且 offline_only=1，默认）】
        LOOP->>OFF: 在 task_train 之外单独调度（⛔ 不进主链计时）
        OFF->>CFG: resolve_ssl_config(env)
        CFG-->>OFF: SSLConfig(enabled=True, offline_only=True, inject_to_fit=False)
        OFF->>SNAP: 只读加载 pl5_processed.csv + sha256 + 同窗/同种子校验
        SNAP-->>OFF: DataFrame(7770), snapshot_sha256, 22 跳空锚
        OFF->>FE: 只读重放 FeatureEngineer（同窗同数据同种子）
        FE-->>OFF: df, feature_cols(171) 只读
        OFF->>STG: run_ssl_pretrain_stage(df, feature_cols, config)
        STG->>PB: build(df, profile) 四类扰动 × 4 档 × 5 种子
        PB-->>STG: Iterator[PerturbedBatch]（同源退化，⛔ 无新标签）
        STG->>OBJ: fit(batches) 掩码位重建 + 去噪一致性
        OBJ-->>STG: SSLObjectiveResult(init_state / regularizer / aux_stats)
        STG->>EV: evaluate(objective, batches, oos_batches)
        EV->>SA: 阳性对照先行 drift_any / breakout_alert / wilson / fdr_bh
        EV->>SA: 阴性对照 null_mc_harness（α=0.05, N=2000, 退出码 2）
        EV->>SA: M1/M2 bh_reject + wilson；M5 tost_equivalence + cells_equivalent(50 格)
        SA-->>EV: 既有设施返回值（⛔ 零改动复用，不另起零分布）
        EV-->>STG: ControlReport（表观+样本外双列、Gap_M、q 值、G0–G5 裁定）
        STG->>RW: write(report)
        RW-->>STG: .tmp/ssl_pretrain/<date>/<seed>/control_report.json
        STG-->>OFF: StageResult(online_delta_s=0.0, elapsed_offline_s, exit_code)
        OFF-->>LOOP: 结束（⛔ 不调用 log_status("深度学习", …)）
        Note over TT,FIT: 主链 task_train 与 fit() 全程不受影响，产物默认不进生产路由（D6）
        TT->>FIT: fit(df, feature_cols, ...) 原样
    else 【on 臂 · 路径 B：受控在线衔接（须 Q-A 明确允许 + Q-B 秒数上限）】
        Note over TT: 仅函数体内插入单个 guard；⛔ 不动文件头/import 区；函数内惰性 import
        TT->>FE: PL5DataCollector().update_data() → FeatureEngineer（原样）
        FE-->>TT: df, feature_cols(171)
        TT->>STG: if enabled: run_ssl_pretrain_stage(df, feature_cols, config)
        STG-->>TT: StageResult（可选 init_state / regularizer，inject_to_fit 由 Q-A 决定）
        TT->>FIT: fit(df, feature_cols, parallel=True, incremental=False)（签名不变）
        FIT-->>TT: validate_candidate_model() → save_models()（原样）
        Note over TT: 在线增量 > Q-B 上限 ⇒ 依 D5 回退路径 A（PL5_SSL_OFFLINE_ONLY=1）
    end
```

### 4.2 off 臂零成本路径（逐字节等价）

1. `task_train()` 内 `os.environ.get("PL5_SSL_PRETRAIN")` 返回关闭值 ⇒ **不进入任何新分支**。
2. ⛔ 不 import `src.core.ssl_pretrain`（路径 A 下该文件根本不含新 import 语句；路径 B 下为函数内惰性 import，off 时不触发）。
3. 既有语句序列 `update_data() → FeatureEngineer → fit(df, feature_cols, parallel, incremental) → validate_candidate_model() → save_models()` 保持原样，`:3392` 增量失败回退全量分支不受影响。
4. 在线增量 = **0 秒**；`log_status("深度学习", <阶段>, <pct>)` 分阶段打点序列不变，`training_duration` 定义不变。
5. 等价性凭证：`scripts/verify_ssl_equivalence.py` 复用 `verify_o9_equivalence.py` 的 AST 等价性证明（归一化哨兵后比较）+ 自检变异注入，产物落 `.tmp/`。

### 4.3 on 臂默认离线路径（数据流语义位于 FeatureEngineer 与 fit 之间）

自然语言伪流程（**非可粘贴实现**）：

1. 解析 8 个 `PL5_*` 开关 → 得到 `SSLConfig`；校验 `report_dir` 白名单；`inject_to_fit=False`。
2. 只读加载 `data/processed/pl5_processed.csv`，记录 `sha256`、period 窗 `2004001→2026295`、7770 行、分布基线、22 处跳空锚、280 重复行「非模式」标注。
3. 只读重放 `FeatureEngineer`（同窗、同数据、同 `PL5_SSL_SEED`），`feature_cols` 只读传入并断言 171 列未被修改。
4. `PerturbationBuilder.build()` 生成四类扰动 × 4 强度档 × 5 固定种子的 `PerturbedBatch`；每批经 `Validators` 强制校验。
5. `F1MaskedDenoiseObjective.fit()` 产出三类结果（表征初始化 / 正则项 / 辅助统计量）。
6. `SSLEvaluator.evaluate()`：**阳性对照先行** → 阴性对照同时报 → M1–M6 全算 → 表观 / 样本外双列 + `Gap_M` + BH-FDR → G0–G5 断言。
7. `ReportWriter.write()` 落 `.tmp/ssl_pretrain/<date>/<seed>/`，⛔ 不落 `logs/`。
8. 返回 `StageResult(online_delta_s=0.0)`；⛔ 不调用 `log_status("深度学习", …)`、不计入 `training_duration`、不写生产状态。

### 4.4 on 臂在线衔接备选（路径 B）

仅当 Q-A 明确允许且 Q-B 给出秒数上限时启用；`task_train()` 函数体内 guard 触发 `run_ssl_pretrain_stage()`，其输出至多作为 `fit()` 之前的**可选表征初始化 / 正则项**输入；⛔ `fit()` 函数体、`predict` / `predict_position`、171 列契约锁一律不动。耗时超界即依 D5 回退路径 A。

---

## 5. 有序任务列表（T01–T05，按依赖顺序）

> 硬上限 5 个任务；每任务 ≥3 个相关文件；T01 为项目基础设施（配置 + 入口 + 依赖声明确认 + 包骨架，全部归入一个任务）。工程师据此批量实现。

### 5.1 任务总表

| 任务 ID | 任务名称 | 优先级 | 依赖 | 改动文件数 | 主要交付 |
|---|---|---|---|---|---|
| T01 | 项目基础设施与契约层 | P0 | 无 | 5（+1 零改动确认） | 包骨架、8 开关解析、契约断言/异常、等价性凭证入口、首个单测 |
| T02 | 数据层：只读快照与扰动样本构造 | P0 | T01 | 4 | 快照 + 四类扰动 + 合法性校验 + 表征投影 |
| T03 | 预训练目标层（F1） | P0 | T01（经接口，可与 T02 并行） | 4 | 目标接口、F1 实现、正则挂点、预注册冻结清单 |
| T04 | 评估层与对照报告 | P0 | T01（经 `StatAdapter` 契约，可与 T02/T03 并行） | 4 | 统计设施防腐层、M1–M6 评估器、报告 schema/writer、指标预注册 |
| T05 | 编排集成、离线入口、回归网登记与验证 | P0 | T01, T02, T03, T04 | 6（含条件修改） | 编排器、离线入口、可选 guard、T1–T8 登记、三件套与双防线 |

### 5.2 逐任务卡片

#### T01 · 项目基础设施与契约层（P0）

| 项 | 内容 |
|---|---|
| **前置** | 无。需先确认 Q-A/Q-B/Q-C 默认值（§9.1）与命名收敛（§7）；确认不改 `requirements.txt:9-10` |
| **改动文件** | 新建 `src/core/ssl_pretrain/__init__.py`、`_contracts.py`、`config.py`、`scripts/verify_ssl_equivalence.py`、`tests/unit/test_ssl_pretrain_config.py`；**零改动确认** `requirements.txt`（新增依赖 0） |
| **验收点** | ① 8 个 `PL5_*` 开关解析正确、默认全部关闭、`is_active()=False`；② `PL5_SSL_OFFLINE_ONLY` 与 `PL5_SSL_PRETRAIN_OFFLINE_ONLY` 别名收敛生效；③ `report_dir` 非 `.tmp/` 前缀抛 `SSLContractViolation`（防哨兵盲区假绿）；④ off 臂 AST 等价性证明通过 + 自检变异注入通过，凭证落 `.tmp/`；⑤ `test_exemptions_are_live` 不假红（本任务零改动既有文件）；⑥ `check_evolution_discipline.py --quiet` EXIT=0、FORBIDDEN 命中 0 |
| **可回退方式** | 删除新包（零扇入）即完全回退；`PL5_SSL_PRETRAIN=off` 一键回退；无需数据迁移 |

#### T02 · 数据层：只读快照与扰动样本构造（P0）

| 项 | 内容 |
|---|---|
| **前置** | T01（`SSLConfig`、`_contracts` 断言） |
| **改动文件** | 新建 `src/core/ssl_pretrain/snapshot.py`、`perturbation.py`、`_validators.py`、`representation.py` |
| **验收点** | ① 四类扰动（λ / w / ε / ρ）各 4 档、每档标注「合成 / 真实锚」；② 22 处 `period.diff()!=1` 跳空仅作「不完整记录」强度锚并放大标注；③ 280 完全重复行明确标注「i.i.d. 正常现象，非模式」，⛔ 不喂给目标；④ ⛔ 不生成新标签、⛔ 不引入 `imblearn`/SMOTE、⛔ 不复活 `src.core.data.augmentation`；⑤ A/B 两臂 `snapshot_sha256` 一致、同窗同种子；⑥ 分布基线未被扰动构造破坏（50 格 `cells_equivalent` 由 T04 复核）；⑦ `RepresentationProjector` 纯 `numpy`/`sklearn`，静态检查无 torch/TF/imblearn import |
| **可回退方式** | off 臂不 import 本层；总开关 `PL5_SSL_PRETRAIN=0` 即停用本层（⚠️ `PL5_SSL_PERTURB_PROFILE=""` **不是**合法关闭值，实测抛 `SSLContractViolation`；关闭后该键不再被解释）；删除 4 个新文件零影响 |

#### T03 · 预训练目标层（P0）

| 项 | 内容 |
|---|---|
| **前置** | T01；与 T02 仅通过 `PerturbedBatch` 数据契约耦合，可并行 |
| **改动文件** | 新建 `src/core/ssl_pretrain/objectives.py`、`regularizers.py`、`registry.py`、`pretrain_result.py`（`SSLObjectiveResult` 序列化到 `.tmp/`） |
| **验收点** | ① F1 掩码位重建 + 去噪一致性在 `torch=False / tensorflow=False / imblearn=False` 环境可运行；② 产出**仅**三类（表征初始化 / 正则项 / 辅助统计量），默认 `inject_to_fit=False` 不进生产路由；③ 绝对重建水平只与零假设参照（逐位均匀 p=0.1、熵 3.3219 bits）对齐，⛔ 不作能力量；④ F2/F3 仅预注册占位不实现，⛔ 预注册后目标族冻结；⑤ 阶段可跳过（⚠️ 关闭手段是总开关 `PL5_SSL_PRETRAIN=0`；`PL5_SSL_OBJECTIVE=""` **不是**合法关闭值，实测抛 `SSLContractViolation`，实现只接受 `f1` / `f1_masked_denoise`） |
| **可回退方式** | 总开关置 off（⚠️ 不可用 `PL5_SSL_OBJECTIVE=""`）；目标产物仅落 `.tmp/` 可删 |

#### T04 · 评估层与对照报告（P0）

| 项 | 内容 |
|---|---|
| **前置** | T01（经 `StatAdapter` 契约）；与 T02/T03 通过接口解耦，可并行 |
| **改动文件** | 新建 `src/core/ssl_pretrain/stat_adapter.py`、`evaluator.py`、`report.py`、`metric_registry.py` |
| **验收点** | ① M1–M6 全部映射到既有统计函数（§8），`reuse_checklist` 七项逐项「已复用 / 未替换」；② 每指标 `apparent` / `oos` / `gap_m` / Wilson 区间 / BH-FDR q 值齐备，**判据以 `oos` 为准**；③ M3 阳性对照先行、`power(λ)` 全曲线 + 单调性；④ M4 阴性对照 `FPR ∈ [α−3SE, α+3SE]`、α=0.05、N=2000、退出码 ≠ 2（=2 即禁准入，其余结论作废）；⑤ M5 TOST ±0.5pp / ±1.0pp、50 格 `cells_equivalent`；⑥ ⛔ 不另起 / 不事后换零分布；⑦ 报告字段对齐 PRD §6.3，只写 `.tmp/`，⛔ 不写 `logs/`；⑧ `assert_gate` 失败抛异常，⛔ 静默成功零容忍 |
| **可回退方式** | `PL5_SSL_REPORT_DIR=.tmp/` 产物可删；评估失败不写任何生产状态；总开关 off 时本层不被加载 |

#### T05 · 编排集成、离线入口、回归网登记与验证（P0）

| 项 | 内容 |
|---|---|
| **前置** | T01–T04 全部完成；Q-A/Q-B/Q-C 已按 §9.1 默认值固化（或客户拍板值已写入预注册清单） |
| **改动文件** | 新建 `src/core/ssl_pretrain/stage.py`、`scripts/run_ssl_pretrain_offline.py`、`tests/unit/test_ssl_pretrain_stage.py`；**条件修改** `src/app/auto_scheduler_v8.py`（仅路径 B，函数体内 guard）、`tests/conftest.py`（T1）、`scripts/daily_check.py:232-263`（T2）；`config/state_registry.yaml`（仅当引入新生产状态键） |
| **验收点** | ① 编排顺序与 §4.3 一致；② off 臂 `online_delta_s=0.0`、AST 等价性凭证通过、主链打点序列不变；③ on 臂默认 `PL5_SSL_OFFLINE_ONLY=1` 独立离线，⛔ 不调用 `log_status("深度学习", …)`、不计入 `training_duration`；④ 验证三件套 `scripts/pre_deploy_smoke.py` + 定向 pytest + `tests/unit/test_production_write_isolation.py` 全绿；⑤ 全量 pytest **两条独立防线分别记录、不可混同**：`build_clean_env()`（剥离守卫注入，首选）与 `CODEBUDDY_SAFE_DELETE_BULK_THRESHOLD=100000`（守卫仍在时抬阈值）；另附 `PYTHONDONTWRITEBYTECODE=1`、`-p no:cacheprovider`、`--basetemp`、`-o log_file`、`COVERAGE_FILE` 重定向；⑥ §9.2 T1–T8 全部签核、产物统一 `.tmp/`、⛔ 避开 22:56–23:25、改动默认下一周期 22:00 生效；⑦ G0–G5 全门裁定写入报告；⑧ ⛔ 禁自动 commit / push |
| **可回退方式** | 总开关 `PL5_SSL_PRETRAIN=off`；或 `PL5_SSL_OFFLINE_ONLY=1` 切回纯离线；或删除新包 + revert 两处函数体内插入（⛔ 不动文件头）；无需数据迁移 |

---

## 6. 依赖包清单

| 包 | 版本 | 用途 | 状态 |
|---|---|---|---|
| `numpy` | 2.4.4 | 位掩码 / 加性噪声 / 闭式解 / 余弦一致性 | 既有 |
| `pandas` | 2.3.3 | 7770 行只读快照、跳空定位、校验和 | 既有 |
| `scipy` | 1.17.1 | 距离与分布校验、TOST 辅助 | 既有 |
| `scikit-learn` | 1.8.0 | `StandardScaler` / `PCA` / 逐位多项 LogisticRegression | 既有 |
| `lightgbm` | 4.6.0 | 可选重建头对照（P2 预注册，非必需） | 既有 |
| `xgboost` | 既有 | 同上 | 既有 |
| `statsmodels` | 既有（由 `scripts/_perm_grid_parity.py` 实际使用佐证） | `multipletests(method="fdr_bh")` | 既有 |
| 标准库 `os` / `json` / `dataclasses` / `hashlib` / `pathlib` / `typing` | Python 3.12.9 | 开关解析、dataclass、校验和、路径白名单 | 既有 |
| `torch` / `tensorflow` / `imblearn` | — | ⛔ 实测 `False`，⛔ 严禁安装 | **禁用** |

**新增第三方包：0 个。⛔ 不修改 `requirements.txt`（尤其 `:9-10` 的 TF/torch 禁装条款）。**

---

## 7. 共享知识 / 跨文件约定

### 7.1 配置键名（8 个 + 1 别名收敛）

| 键名 | 默认 | 语义 | 关闭时保证 |
|---|---|---|---|
| `PL5_SSL_PRETRAIN` | `0` | 总开关；值不在 `("0","false","off","no","")` 才启用 | 不 import 新模块、不执行新分支、逐字节等价 |
| `PL5_SSL_OBJECTIVE` | `f1_masked_denoise` | 目标族；**实现只接受 `f1` / `f1_masked_denoise`**（`config.py::_ALLOWED_OBJECTIVES`），设计稿的 `F1`/`F2`/`F3` 未被实现接受 | 总开关关闭时不解释该值（回滚契约） |
| `PL5_SSL_DRIFT_LAMBDA` | `0.0,0.05,0.10,0.20` | 合成漂移强度档 λ0–λ3（恰四档、非负、单调不减） | 总开关关闭时不解释该值（回滚契约） |
| `PL5_SSL_PERTURB_PROFILE` | `all` | 四类扰动强度档（ρ/ε/w/λ）；允许 `all` / `distribution` / `pattern` / `noise` / `incomplete` | 总开关关闭时不解释该值（回滚契约） |
| `PL5_SSL_SEED` | `20261106` | A/B 同种子；派生 `seed + level*1000 + rep` | ⛔ 不按结果挑种子；**始终校验** |
| `PL5_SSL_AB_ARM` | `both` | `off` / `on` / `both`。⚠️ **off 臂不是「无预训练」**：它是 `RandomProjectionBaseline` 随机投影基线；该参数目前**仅作报告标签，不影响计算** | 总开关关闭时不解释该值（回滚契约） |
| `PL5_SSL_REPORT_DIR` | `.tmp/` | 产物落盘；**白名单校验，只允许 `.tmp/` 前缀** | ⛔ 不落 `logs/` |
| `PL5_SSL_OFFLINE_ONLY` | `1` | 独立离线阶段、不进在线训练窗 | `1` ⇒ 在线增量 = 0 秒 |
| `PL5_SSL_PRETRAIN_OFFLINE_ONLY`（别名） | 同上 | **命名收敛**：PRD §6.1 用 `PL5_SSL_OFFLINE_ONLY`，任务书硬约束 7 用 `PL5_SSL_PRETRAIN_OFFLINE_ONLY`。`ConfigResolver` 同时读取两键，任一为启用值即生效，并在预注册清单中记录实际生效键名，⛔ 不因命名分歧产生两套实现 | 同上 |

启用语义统一沿用真源 §8 `os.environ.get` 范式（参照 `auto_scheduler_v8.py:3563 PL5_FEATURE_GROUP_GATE`、`:4416 PL5_DETECTION != "0"`）。既有开关 `PL5_FUSION_MODE`、`PL5_USE_FUSED_STRATEGY` 等一律不动。

### 7.2 产物路径

| 产物 | 路径 | 说明 |
|---|---|---|
| 对照报告 | `.tmp/ssl_pretrain/<YYYYMMDD>/<seed>/control_report.json` | `ControlReport` 全字段 |
| 等价性凭证 | `.tmp/ssl_pretrain/<YYYYMMDD>/<seed>/equivalence_proof.json` | AST 等价性 + 自检变异注入 |
| 目标结果（可选） | `.tmp/ssl_pretrain/<YYYYMMDD>/<seed>/objective_state.json` | 仅三类产出，默认不加载 |
| 预注册清单 | `.tmp/ssl_pretrain/<YYYYMMDD>/<seed>/preregistration.json` | M=6 指标族、目标族、强度档、留出窗、种子、Q-A~Q-F 取值 |
| 失败记录 | `.tmp/ssl_pretrain/<YYYYMMDD>/<seed>/FAILED.json` | 异常时必写，⛔ 静默成功零容忍 |

⛔ 统一不落 `logs/`、`models/`、`data/`、`health/`、`config/`。`SENTINEL_WATCH_ROOTS=("logs","models","data","health","config")`，`SENTINEL_WALK_EXCLUDES` 已含 `.tmp`；落 `logs/` 会被判 hard 造成假 GATE_BLOCK。`data/processed/pl5_processed.csv` **纯只读**，⛔ 不写回。

### 7.3 随机种子与预注册

固定 `PL5_SSL_SEED`，4 强度档 × 5 种子重复；A/B 两臂同窗（同一 period 区间）、同数据（同一只读快照 + `sha256`）、同种子、同一退化序列。指标族固定 M=6、目标族 F1（F2/F3 仅预注册）、判据 / 等价界 / 留出窗 / 种子在实验**之前**写入 `preregistration.json`；⛔ 预注册后不得增删指标、换目标族、换零分布、挑强度档、挑种子。

### 7.4 报告字段与统计口径

| 项 | 口径 |
|---|---|
| 双数字 | 每指标必报 `apparent` / `oos` / `gap_m`；**放行以 `oos` 为准**；表观达标而样本外不达标 ⇒ 判为 Type M 虚高（M=6 参照约 4pp），未过准入门 |
| 显著性 | α=0.05；`bh_reject(pvals, q=0.05)` / `multipletests(method="fdr_bh", alpha=0.05)`；`wilson(k,n)` 区间 |
| 等价性 | TOST ±0.5pp（严格）/ ±1.0pp（宽松）、50 格 `cells_equivalent`；**TOST 通过 = 无差异 / 不劣化**，⛔ 非「on 更优」 |
| 阴性对照 | `[α−3SE, α+3SE]`、α=0.05、N=2000、`selflearn_null_mc_harness.py` 退出码 2 = 越界禁准入 |
| 分布基线 | 5 位均值 4.4959–4.5414、每位熵 3.3207–3.3215 bits、均匀理论 3.3219 bits、i.i.d. 偏差 ±0.70pp（CI 半宽）、22 跳空、280 重复行标注「非模式」 |
| 最终裁定 | 「达标」或「未达准入门」两类；未过门含「锁住 = 系统正确稳态」；⛔ 不写「继续攒样本将来可达」类等待计划；⛔ 不外推为预测增益 |

### 7.5 异常策略：静默成功零容忍

| 情形 | 处理 |
|---|---|
| 契约违反（新标签 / SMOTE / 路径越界 / 171 列被改） | 抛 `SSLContractViolation`，写 `FAILED.json`，非零退出码 |
| 评估设施异常 / 阴性对照退出码 2 | 该指标 `passed=False`、禁准入；⛔ 不得吞异常返回 `True`、⛔ 不得 `except: pass` |
| 阳性对照未证明能检出 | ⛔ 不得声称「对分布变化更敏感」；按 M3 证伪模板撤回表述 |
| TOST 未通过 / 在线耗时超界 | 依 D5 回滚到 off 臂（或强制 `PL5_SSL_OFFLINE_ONLY=1`），记录回滚 |
| off 臂 | 新模块不被 import ⇒ 新模块异常在结构上不可能影响生产路径 |

### 7.6 全量 pytest 双防线（⛔ 不可混为一条）

| 防线 | 内容 | 记录 |
|---|---|---|
| ① 首选 | `build_clean_env()` 剥离守卫注入 | 单独记录执行结果 |
| ② 守卫仍在时 | `CODEBUDDY_SAFE_DELETE_BULK_THRESHOLD=100000` 抬阈值 | 单独记录执行结果 |
| 公共附加 | `PYTHONDONTWRITEBYTECODE=1`、`-p no:cacheprovider`、`--basetemp`、`-o log_file`、`COVERAGE_FILE` 重定向 | 单独记录 |

两条防线**分别执行、分别记录、不可互相顶替**。⛔ 避开 22:56–23:25（22:45 审计门 + 23:01 日循环）；改动默认下一周期 22:00 生效；⛔ 禁自动 commit / push（无远端）。

---

## 8. M1–M6 指标到代码模块映射表

| 指标 | 计算模块（新建文件 : 方法） | 复用的既有统计函数 / 设施 | 判据断言点 | 报告字段 | 放行门 |
|---|---|---|---|---|---|
| **M1** 扰动下样本外重建 / 一致性退化幅度 `ΔL`/`ΔC` | `src/core/ssl_pretrain/evaluator.py : SSLEvaluator.compute_m1`；输入来自 `objectives.py : recon_loss/consistency` | `scripts/_iid_equivalence_audit.py :: wilson(k,n)`、`bh_reject(pvals, q=0.05)` | `SSLEvaluator.assert_gate(m1, "G3"/"G4")`：样本外 `abs(β_on) < abs(β_off)`、各档 `ΔL_on ≤ ΔL_off`、BH-FDR `q<0.05`、Wilson 区间不跨 0、表观与样本外同时达标 | `metrics[M1]`（含 `gap_m`、`wilson_ci`、`q_value`、`reused_facility`） | G3 / G4 |
| **M2** 表征扰动稳定性 `S_rep`/`D_rep` | `evaluator.py : compute_m2`；表征来自 `representation.py : RepresentationProjector.transform` | 同上 `wilson()` / `bh_reject()`；⛔ 不另起相似度零分布 | `assert_gate(m2, "G3"/"G4")`：样本外 `S_rep_on ≥ S_rep_off`、`D_rep_on ≤ D_rep_off`、`q<0.05`、`D_rep` 随 `s` 单调不减且有界 | `metrics[M2]` | G3 / G4 |
| **M3** 合成漂移守护检出率 `power(λ)` | `evaluator.py : compute_m3` + `run_positive_control`；扰动来自 `perturbation.py : apply_drift` | `src/core/self_learn_health/metrics.py::uniformity_scan`(`drift_any`)、`src/core/analysis/iid_breakout_monitor.py::IIDBreakoutMonitor`(`breakout_alert`)、`wilson()`、`scripts/_perm_grid_parity.py :: multipletests(method="fdr_bh", alpha=0.05)` | `assert_gate(m3, "G3")`：阳性对照先行；λ1…λ3 至少一档检出、λ3 档 Wilson 下限 > α=0.05、曲线随 λ 单调不减、FDR 校正后仍成立 | `positive_control.power_curve`、`metrics[M3]` | G3 |
| **M4** 真实未扰动数据空报率 `FPR` | `evaluator.py : compute_m4` + `run_negative_control`；数据来自 `snapshot.py : load` | `scripts/selflearn_null_mc_harness.py`（`[α−3SE, α+3SE]`、α=0.05、N=2000、退出码 2 = 越界禁准入） | `assert_gate(m4, "G2")`：FPR 落在区间内且退出码 ≠ 2；=2 即禁准入、其余指标结论作废 | `negative_control.fpr` / `mc_exit_code` | G2 |
| **M5** 真实数据推理输出等价性 / 不劣化 | `evaluator.py : compute_m5` + `run_tost`；两臂的「推理输出」是各自重建边际在真实 CSV 行上采样的**离线代理**（⚠️ `scripts/verify_ssl_equivalence.py` 只做 AST 比对与凭证，**不生成 off 臂基线**） | `scripts/_iid_equivalence_audit.py` TOST（±0.5pp / ±1.0pp、50 格 `cells_equivalent`）、`bh_reject()` / `wilson()`；`scripts/verify_o9_equivalence.py` AST 等价性证明 | `assert_gate(m5, "G1")`：TOST 通过选定等价界；未通过 ⇒ 按 D5 维持 off 臂（max\|diff\|≈0 时如实记为「未确立等价（检验功效）」，⛔ 不写成「破坏推理基线」） | `equivalence.tost` / `cells_equivalent` | G1 |
| **M6** 性能基线不劣化 | `stage.py : StageResult.online_delta_s` / `elapsed_offline_s`；`evaluator.py : compute_m6` | `task_train` 既有 `log_status("深度学习", <阶段>, <pct>)` 分阶段打点（`:2968-2979` 口径）、`training_duration`（小时）；`verify_o9_equivalence.py` | `assert_gate(m6, "G1")`：off 臂字节等价且增量 0 秒；on 臂默认离线增量 0 秒；若在线则 ≤ Q-B 上限，超时回退 | `metrics[M6]`（`online_delta_s` / `elapsed_offline_s` 双列） | G1 |
| 复用清单核对 | `stat_adapter.py : StatAdapter`（唯一出口）+ `report.py : ControlReport.reuse_checklist` | 7 项设施逐项「已复用 / 未替换」；D8 签核 | `assert_gate(reuse, "G0")` | `reuse_checklist` | G0 / G4 |
| 措辞 / 纪律 | 交付文档 + 代码注释 + 报告 `final_verdict` | `scripts/check_evolution_discipline.py`（FORBIDDEN 表述层 + STRUCTURE_RULES 结构层） | G0 门：FORBIDDEN 命中数 = 0 | `verification.discipline` | G0 |

**映射自检**：M1–M6 共 6 个指标，⛔ 无一以开奖命中 / 命中率 / Top-8 / 准确率为分子或判据；四类扰动 100% 覆盖（PRD §4.4）；每指标均绑定唯一 `assertion_site`，便于 QA 定位断言点。

---

## 9. 风险与待明确事项

### 9.1 Q-A / Q-B / Q-C 未拍板时的默认值（阻塞项，默认按此实现）

| 编号 | 待拍板 | **本设计采用的默认值** | 影响模块 | 变更条件 |
|---|---|---|---|---|
| **Q-A** | 是否允许独立离线阶段 | **允许**：`PL5_SSL_OFFLINE_ONLY=1`，走 §1.4 路径 A；既有文件零改动、在线增量 0 秒、只产出对照报告、⛔ 不进生产路由（D6） | T05、M6、stage.py、offline runner | 客户明确要求在线衔接才启用路径 B，并同步 T4 钉行号复验 |
| **Q-B** | 在线 `training_duration` 增量上限 | **0 秒**（离线默认）；路径 B 未给出具体秒数前⛔ 不启用 | M6、G1、T05 | 客户给出具体秒数上限并写入预注册清单 |
| **Q-C** | TOST 等价界取档 | **±0.5pp（严格档）**，50 格 `cells_equivalent`；同时在报告中并列给出 ±1.0pp（宽松档）结果，**取保守者为准** | M5、R09、G1、`stat_adapter.tost_equivalence` | 客户指定宽松档则改默认，⛔ 不得看到结果后改档 |
| Q-D | 最小改进界 τ / 功效界 1−β | τ=0（以「显著 + 样本外复现 + 不劣化」为准入门）；功效以「λ3 档 Wilson 下限 > α 且曲线单调」为准入门，不预设固定功效数值 | M1/M2/M3 | 补充项，不影响 G0–G2 成立 |
| Q-E | 留出窗划分 / 样本量 N | 最近 **1000 期**为样本外窗；MC harness N=2000 对齐；全窗 7770 期只读快照作分母校验 | M1/M2/M4 | 补充项 |
| Q-F | P2 多目标族对比 | 允许 F2/F3，但须**先预注册**，⛔ 预注册后不得换目标族或换零分布 | `registry.py` | 补充项 |

**一致性核对文档 §7 四项确认**：默认按**解读 A** 继续 —— ⛔ 不删护栏、不改 D1–D8、不改 PRD 验收方向；`iid-gain-test-trap` 为会话级方法论上下文 / 度量工具，⛔ 不入 git、不改配置、不进 22:45 门禁链。⛔ 不得把护栏读成「禁止后续优化」的立项禁令，亦⛔ 不得把客户决定读成「可删零假设 / 置换 / FDR 工具」。换判据复审 ≠ 攒样本等待计划。

### 9.2 T1–T8 回归网登记决策（G1 前逐项签核）

| # | 待办 | **本设计决策** | 签核要求 |
|---|---|---|---|
| T1 | `tests/conftest.py::ISOLATION_TARGET_MODULES`(46) | 新模块**默认不写生产状态**（只写 `.tmp/`）⇒ **默认不登记**；若路径 B 向 `workflow_state` 写任何字段，则**必须登记** | G1 前跑 `tests/unit/test_production_write_isolation.py` 复验，防静默假绿 |
| T2 | `scripts/daily_check.py:232-263::PYTEST_CRITICAL_FILES`(19) | 新增 4 个测试**默认不纳入 19 项关键集**（避免加载期存在性断言耦合）；若 QA 要求纳入则同步维护清单；⛔ 不删 / 不移既有测试 | G1 前确认清单与文件一致 |
| T3 | `SENTINEL_WATCH_ROOTS` / `SENTINEL_WALK_EXCLUDES` | 产物统一 `.tmp/`（已在 `SENTINEL_WALK_EXCLUDES` 内）⇒ **不新增哨兵根、不改配置**；⛔ 不落 `logs/` | `ReportWriter.assert_safe_root()` 运行时白名单 + G1 复核 |
| T4 | `_EXEMPT` (文件,行号,字面量) 钉行号锁 | **路径 A 对 `auto_scheduler_v8.py` / `enhanced_predictor.py` 零改动 ⇒ 零风险**；路径 B 才在 `task_train()` 函数体内插入，须同时满足：① ⛔ 不动文件头 / import 区 ② 函数内惰性 import ③ 插入点位于该文件所有 `_EXEMPT` 登记行号**之后**（否则行号平移致假红）④ ⛔ 不在 `fit()` 内部插入 ⑤ 插入后立即跑 `test_exemptions_are_live` 复验 | G1 前 `test_exemptions_are_live` 必须绿 |
| T5 | U5 回归锁 / 逐字锁 | ⛔ 不改动任何既有字符串字面量 | G1 前定向 pytest 复验 |
| T6 | 「改路径绕隔离断言」/ 哨兵盲区 | ⛔ **禁止**。`ConfigResolver.validate_report_dir` 强制 `.tmp/` 前缀白名单，从结构上封堵「指向哨兵盲区造成假绿」 | G1 前 `test_ssl_pretrain_config.py` 覆盖越界路径断言 |
| T7 | 验证产物统一 `.tmp/` | ✅ 全部产物（报告 / 凭证 / 目标结果 / 预注册 / FAILED）落 `.tmp/ssl_pretrain/...`，⛔ 不落 `logs/` | G1 前路径扫描 |
| T8 | `check_evolution_discipline.py` 措辞守门 | 设计文档、代码注释、报告 `final_verdict` 均⛔ 不收录 FORBIDDEN 词表；`--quiet` EXIT=0、FORBIDDEN 命中 0 | G0 门 |

**退役同步**：本设计⛔ 不复活 `src.core.data.augmentation`（2026-10-25 退役至 `_archive/auto_20261025/`）；⛔ 不删 / 不移任何既有测试或统计脚本，故不存在「退役须同步全部消费者」的触发。

### 9.3 22:45 门与漂移复检

| 项 | 约定 |
|---|---|
| 时间窗 | ⛔ 避开 22:56–23:25（22:45 审计门 + 23:01 日循环）；改 `.py` 默认下一周期 22:00 生效 |
| 落盘纪律 | 产物统一 `.tmp/`；⛔ 不落 `logs/`（哨兵判 hard ⇒ 假 GATE_BLOCK）；`models/cache/` 归 `warn` 非 `hard`，但本设计不写该目录 |
| 漂移复检 | `uniformity_scan.drift_any` / `IIDBreakoutMonitor.breakout_alert` 作为 M3 阳性对照守护统计量。若真实未扰动数据触发 `breakout_alert`，**仅记为守护事件并在报告标注**，⛔ 不构成「i.i.d. 被拒绝」的证据（工作假设口径），⛔ 不改零分布、不事后换判据、不据此调整生产 |
| 验证三件套 | 改 `.py` 必跑 `scripts/pre_deploy_smoke.py` + 定向 pytest + 总闸 `tests/unit/test_production_write_isolation.py` |
| 全量 pytest | 双防线分别记录（§7.6），⛔ 不可混为一条 |
| 版本控制 | `git remote -v` 空 ⇒ ⛔ 禁自动 commit、禁 push |

### 9.4 其他风险与边界

| 风险 | 缓解 |
|---|---|
| 命名分歧 `PL5_SSL_OFFLINE_ONLY` vs `PL5_SSL_PRETRAIN_OFFLINE_ONLY` | §7.1 别名收敛，`ConfigResolver` 双键读取并在预注册记录实际生效键 |
| 路径 B 行号平移致 `test_exemptions_are_live` 假红（GATE_BLOCK ≈23h） | 默认路径 A 完全不改既有文件；路径 B 五项约束（T4） |
| 契约锁被弱化 | `assert_feature_cols_untouched` 运行时断言 171 列只读；`CONTRACT_LOCK.json` 零改动，⛔ 禁弱化仅可叠加 |
| 预训练产物误入生产路由 | `inject_to_fit` 默认 `False`；路径 A 无 `fit()` 调用关系；D6 未验证不进生产 |
| 280 重复行被当模式 / 22 跳空被判可利用结构 | `_validators.py` 强制断言 + `snapshot.py` 标注，D7 落地 |
| SMOTE 式过采样统计不成立 | ⛔ 不复活归档模块；合法扰动 = 对已有真实记录施加可控退化，⛔ 不生成新标签 / 不伪造样本分布 |
| 「适应能力提升」被外推 | G5 措辞门 + `final_verdict` 模板限定为「在给定扰动阶梯上，样本外 [退化幅度 / 稳定性 / 检出功效 / 等价性] 相对 off 臂达到预注册判据」 |
| 护栏被误读为立项禁令 | §0 / §9.1 显式标注「护栏 = 度量工具、禁令已废止」边界（一致性核对文档 §8 步骤 3 要求） |

### 9.5 Anything UNCLEAR（假设清单，需主理人 / 客户确认，⛔ 不虚构）

| # | 未明确项 | 本设计采用的假设 | 若假设不成立的调整 |
|---|---|---|---|
| U1 | Q-A/Q-B/Q-C 的拍板值 | 按 §9.1 默认值 | 写入 `preregistration.json` 后重新生成报告；⛔ 不事后改档 |
| U2 | 解读 A / B / C 三选一 | **默认 A**（一致性核对文档裁定） | 选 B 需走 D8 修订流程 + 客户明确同意；选 C 会使 M1–M6 失效，主理人不建议 |
| U3 | `statsmodels` 是否在 venv 显式列出 | 由 `scripts/_perm_grid_parity.py` 已实际调用佐证视为既有可用，仍**不计入新增依赖** | 若不可用，则 `StatAdapter.fdr_bh` 退化为调用既有脚本的 `multipletests` 封装，⛔ 不自造 FDR |
| U4 | `_EXEMPT` 登记行号相对 `task_train` 插入点的位置 | 路径 A 不涉及；路径 B 假设插入点可安排在所有登记行号之后 | 若不可安排，则⛔ 放弃路径 B，强制回退路径 A（Q-A 默认值天然满足） |
| U5 | on 臂是否需要把表征初始化注入 `fit()` | 假设**默认不注入**（`PL5_SSL_OFFLINE_ONLY=1`、D6） | 需 Q-A 明确允许 + G0–G5 全过 + M5 TOST 通过后方可，且只在 `fit()` 之前以可选输入形式提供 |
| U6 | 离线阶段在 22:00 日循环中的具体调度位置 | 假设由主理人在 `task_train` 之外单独编排（不进主链计时） | 需与 `auto_scheduler_v8.py` 的 `task_map` / `workflow_state.tasks` 现有口径对齐，⛔ 不改既有任务编号 |
| U7 | `run_ssl_pretrain_offline.py` 重放 `FeatureEngineer` 的等价性 | 假设只读重放在同窗同种子下与 `task_train` 内产物一致，由 `snapshot_sha256` 校验 | 若不一致，则改为读取 `task_train` 已落盘的同窗只读中间快照（新增读取而非写入） |

---

## 10. 任务依赖图（Mermaid graph）

```mermaid
graph TD
    subgraph P0-INFRA["T01 项目基础设施与契约层 · P0"]
        A1["__init__.py / _contracts.py / config.py"]
        A2["scripts/verify_ssl_equivalence.py"]
        A3["tests/unit/test_ssl_pretrain_config.py"]
        A4["requirements.txt 零改动确认"]
    end

    subgraph P0-DATA["T02 数据层 · P0"]
        B1["snapshot.py"]
        B2["perturbation.py"]
        B3["_validators.py"]
        B4["representation.py"]
    end

    subgraph P0-OBJ["T03 预训练目标层 · P0"]
        C1["objectives.py F1"]
        C2["regularizers.py"]
        C3["registry.py 预注册冻结"]
        C4["pretrain_result.py"]
    end

    subgraph P0-EVAL["T04 评估层与对照报告 · P0"]
        D1["stat_adapter.py 唯一出口"]
        D2["evaluator.py M1-M6"]
        D3["report.py ControlReport"]
        D4["metric_registry.py"]
    end

    subgraph P0-INT["T05 编排集成/离线入口/登记/验证 · P0"]
        E1["stage.py 编排器"]
        E2["scripts/run_ssl_pretrain_offline.py 路径 A"]
        E3["auto_scheduler_v8.py 条件 guard 路径 B"]
        E4["T1-T8 登记 + 三件套 + 双防线"]
    end

    G0["G0 措辞/纪律门"] --> T01
    T01["T01"] --> T02["T02"]
    T01 --> T03["T03"]
    T01 --> T04["T04"]
    T02 --> T05["T05"]
    T03 --> T05
    T04 --> T05
    T05 --> G["G1-G5 放行门 + IS_PASS 全局一致性审查"]

    A1 -.-> B1
    A1 -.-> C1
    A1 -.-> D1
    B1 -.-> E1
    C1 -.-> E1
    D1 -.-> E1

    style T01 fill:#e8f0fe,stroke:#4285f4
    style T05 fill:#fce8e6,stroke:#ea4335
    style G fill:#e6f4ea,stroke:#34a853
```

**依赖特征**：T02 / T03 / T04 均只依赖 T01（经 dataclass 与接口契约解耦，可并行）；唯一汇合点是 T05。⛔ 无过长线性链；⛔ 无单文件单任务；⛔ 配置文件未分散到多任务（T01 集中处理）。

---

## 11. 全局一致性审查（11 条硬约束逐条核对）

| # | 硬约束 | 本设计落点 | 结论 |
|---|---|---|---|
| 1 | **统计第一原则**：价值只能是「i.i.d. 前提守护 + 表征鲁棒性」；⛔ 禁写 FORBIDDEN 表述；0.80 只作零假设参照 | §0 价值定位、§1.2、§1.5「绝对重建水平只对标零假设参照」、§8 映射自检「无一以开奖命中/Top-8/准确率为分子或判据」、§7.4 裁定模板、§9.4 G5。全文 i.i.d. 均为「未拒绝 / 工作假设」，⛔ 未出现 FORBIDDEN 词组、⛔ 未收录词表、⛔ 无「超强适应」作结论 | ✅ |
| 2 | **依赖零新增**：纯 numpy/sklearn，无 torch/TF/imblearn，⛔ 不改 `requirements.txt:9-10` | §1.2 选型表、§1.5 闭式/凸优化论证、§6「新增第三方包 0 个」、§2.2 #28 零改动、T01 验收点 | ✅ |
| 3 | **推理接口零改动**：171 列契约锁、`predict`/`predict_position` 不动；产出仅表征初始化/正则项/辅助统计量，默认不进生产路由 | §1.4 路径 A/B、§2.2 #22/#26/#27 零改动、§3.2 `SSLObjectiveResult` 三类产出、§3.4「⛔ 不进入 `fit()` 函数体」、§7.5、T03 验收点 | ✅ |
| 4 | **接线点真源**：`task_train:3163` → `update_data()` → `FeatureEngineer` → `fit():1284` → `validate_candidate_model()` → `save_models()`；⛔ 不在 `fit()` 内插入；以训练前置可选阶段接入 | §1.4（数据流语义位于 FeatureEngineer 与 fit 之间）、§4.1 时序图完整复现该链与 `:3392` 回退分支不变、§2.2 #21/#22 | ✅ |
| 5 | **钉行号锁**：新代码放新文件；既有文件只在函数体内插入且不动 import 区/文件头 | §1.1 D-3、§1.4 路径 A 对两文件**零改动**、§2.1 全 20 个新文件、§2.3 自检、§9.2 T4 五项约束（含插入点位于所有 `_EXEMPT` 登记行号之后 + `test_exemptions_are_live` 复验） | ✅ |
| 6 | **默认关闭 + 逐字节等价**：`os.environ.get` 范式、`PL5_SSL_PRETRAIN` 默认 off、AST 等价性 + 自检变异注入、产物 `.tmp/` ⛔ 不落 `logs/` | §7.1 开关表、§4.2 off 臂零成本路径、§2.2 #16 `verify_ssl_equivalence.py`、§7.2 产物路径与 `validate_report_dir` 白名单、§9.2 T3/T7 | ✅ |
| 7 | **性能基线**：off 臂 0 秒；on 臂默认离线不进主链计时；`log_status("深度学习", …)` / `training_duration` 不变 | §1.4 路径 A「⛔ 不调用 `log_status`、不计入 `training_duration`」、§4.1 Note、§4.3 步骤 8、§3.3 `StageResult.online_delta_s=0.0`、§8 M6、§7.1 别名收敛覆盖 `PL5_SSL_PRETRAIN_OFFLINE_ONLY=1` | ✅ |
| 8 | **回归网登记待办 T1–T8**：`ISOLATION_TARGET_MODULES`(46)、`PYTEST_CRITICAL_FILES`(19)、哨兵根、`state_registry.yaml`；新增测试落 `tests/unit/`；退役同步消费者 | §2.1 #17–20 测试落 `tests/unit/`、§2.2 #23/#24/#25 条件修改、§9.2 完整 T1–T8 决策表、§9.2 退役同步说明 | ✅ |
| 9 | **验证三件套 + 双防线** + 时间窗 + 下一周期 22:00 + ⛔ 禁自动 commit/push | §5.2 T05 验收点 ④⑤⑥⑧、§7.6 双防线分别记录、§9.3 时间窗与版本控制 | ✅ |
| 10 | **⛔ 不复活 `src.core.data.augmentation`**；合法扰动 = 对已有真实记录可控退化；22 处跳空作强度锚；280 重复行不作模式；⛔ 不生成新标签 | §1.5、§2.1 #5/#6/#4、§3.2 `PerturbedBatch`「同行同源、⛔ 不新增行」、§2.2 #30 零引用、T02 验收点 ②③④、§9.2 退役同步 | ✅ |
| 11 | **统计设施必须复用**：`_iid_equivalence_audit.py`(bh_reject/wilson/TOST 50 格)、`_perm_grid_parity.py`(fdr_bh)、`selflearn_null_mc_harness.py`(退出码 2)、`uniformity_scan`(drift_any)、`IIDBreakoutMonitor`(breakout_alert)；⛔ 不另起/事后换零分布 | §1.3 `StatAdapter` 唯一出口（结构保证）、§3.1 类图 `LegacyStatistics` 零改动复用、§3.3 签名、§7.4、§8 全表复用清单、§9.3 漂移复检「⛔ 不改零分布」、T04 验收点 ①⑥ | ✅ |

**审查统计**：11 / 11 条满足，0 缺口；第 1 轮审查通过，无需「NO → 列缺口 → 自行修正 → 重审」流程。

**补充交叉核对**

| 交叉项 | 结论 |
|---|---|
| 是否把「适应能力提升」设计成预测增益检验 | ⛔ 否。M1–M6 全部落在「注入已知合成扰动后的相对量」与「真实数据等价性 / 空报率」（PRD §4.1 合法分支） |
| 护栏是否被当成立项禁令 | ⛔ 否。§0 / §9.1 明确「护栏 = 度量工具、禁令已废止」，按解读 A 继续 |
| 是否删 / 改 D1–D8 或验收方向 | ⛔ 否。§2.2 #29 零改动 |
| 任务数 / 粒度 / 首任务 | 5 个任务（≤5）、每任务 ≥3 文件、T01 为项目基础设施 ✅ |
| 本次是否只写一份交付文档 | ✅ 仅本文件；⛔ 未写任何 `src/`/`scripts/`/`config/`/`models/`/`logs/`/`tests/` 内容；⛔ 未写代码实现与测试用例代码 |
| 是否有「继续攒样本将来可达」类等待计划 | ⛔ 否。§7.4 裁定模板、§9.1 与 §9.4 明确未过门 = 终态结论；换判据复审 ≠ 等待计划 |
| 是否把护栏读成「禁止后续优化」 | ⛔ 否。§0 / §9.1 显式标注边界（一致性核对文档 §8 步骤 3 要求） |
| 是否把客户决定读成「可删统计工具」 | ⛔ 否。D8 零改动，§2.2 #29 |

### 11.1 审查裁定

| 项 | 结果 |
|---|---|
| 硬约束核对 | 11 / 11 条满足，0 缺口 |
| 实现一致性 | ⚠️ **设计满足硬约束；实现与设计存在差异**：7 类组件（`_contracts.py` / `_validators.py` / `registry.py` / `regularizers.py` / `report.py` / `pretrain_result.py` / `metric_registry.py`）未实现且零引用，5 项文件合并/改名 —— 清单见 §2.1 注 |
| 审查轮次 | 第 1 轮通过，无需修正后重审 |
| 交叉核对 | 8 项全部通过 |
| 文档完整性 | §0–§12 齐备；Mermaid 类图 / 时序图 / 任务依赖图各 1 张；表格为主 |

> **全局一致性审查结论：设计满足硬约束；`IS_PASS` 仅对「设计层」成立 —— 实现与设计存在差异（见 §2.1 注），⛔ 不得把本文当已交付实现清单引用。**

---

## 12. 交付自检

| # | 自检项 | 结果 |
|---|---|---|
| 1 | 第一个动作一次性读完 3 份固化输入、未重复勘察 | ✅ |
| 2 | 仅写 `deliverables/software-company/pl5-ssl-pretrain-architecture-2026-11-06.md` 一份文档 | ✅ |
| 3 | ⛔ 未写 `src/`/`scripts/`/`config/`/`models/`/`logs/`/`tests/` 任何内容 | ✅ |
| 4 | ⛔ 未写代码实现、未写测试用例代码（仅签名 / dataclass / 图 / 自然语言伪流程） | ✅ |
| 5 | 输出 1–10 项结构化中文交付齐备（实现方案、文件清单、数据结构与接口、调用流程、有序任务、依赖包、共享知识、M1–M6 映射、风险待明确、全局审查） | ✅ |
| 6 | 有序任务 ≤5 个、每任务 ≥3 文件、T01 为项目基础设施、依赖关系明确 | ✅ |
| 7 | 明确「新增依赖 0 个」、`requirements.txt` 零改动 | ✅ |
| 8 | 逐条核对 11 条硬约束，11/11 满足 | ✅ |
| 9 | 未把「适应能力提升」设计成预测增益检验；护栏按解读 A 定位为度量工具 | ✅ |
| 10 | 结尾给出 `IS_PASS: YES/NO` 全局一致性审查结论 | ⚠️ 设计满足硬约束；**实现与设计存在差异**（7 类组件未实现 / 5 项文件合并改名列于 §2.1 注），结论见 §11.1 |

**交付路径**：`F:\PL5\deliverables\software-company\pl5-ssl-pretrain-architecture-2026-11-06.md`

**下一棒**：主理人 → 工程师按 T01–T05 批量实现（⛔ 本设计不含代码）→ QA 按 G0–G5 验证（⛔ 本设计不含测试用例代码）。Q-A / Q-B / Q-C 拍板前一律按 §9.1 默认值执行；⛔ 不删护栏、不改 D1–D8、不改验收方向。
