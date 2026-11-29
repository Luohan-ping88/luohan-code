# PL5 自监督预训练升级 · 主理人真源勘察基线（编排上下文，非成员专业产出）

- **采集时间**：2026-11-06 14:29–14:36（本机本地时间）
- **用途**：供产品经理 / 架构师 / 工程师 / QA 共享，避免重复勘察、避免各自取数口径不一
- **性质**：本文件只记录**实测事实与既有铁律**，不含 PRD、不含架构设计、不含代码实现、不含测试用例

---

## 1. 环境与第一动作

| 项 | 实测 |
|---|---|
| 工作树漂移 | `_recheck_worktree_drift.py --launch "2026-11-06 14:28"` ⇒ ✅ **无漂移**（生产路径 `.py` 0、已进入生产：否、已跟踪改动 28、未跟踪 7） |
| 分支 / 远端 | `fix/dtz-stage1-nonhotpath`；`git remote -v` **空**（无远端、禁 push） |
| HEAD | `2000cc5 2026-11-06 06:31:22 chore(models): 学习产物自动入库 2026295` |
| Python | venv 3.12.9 / numpy 2.4.4 / pandas 2.3.3 / scipy 1.17.1 / scikit-learn 1.8.0 / lightgbm 4.6.0 / xgboost |
| ⛔ 不可用 | `torch=False`、`tensorflow=False`、`imblearn=False`；`requirements.txt:9-10` 明写「严禁 pip install tensorflow / torch」 |

⇒ **技术边界**：预训练目标只能用经典 / 轻量 ML 实现，⛔ 不得引入任何新依赖、不得引入深度网络框架、不得复活依赖 `imblearn` 的归档模块。

## 2. 生产栈「自监督」现状 = 0

精确扫描 `src/ scripts/ monitor/ tests/ config/ cpp_core/ knowledge_graph/` 下所有 `.py`，关键词 `self.?supervised|pretrain|pre_train|contrastive|ssl_|denois|autoencoder|masked.?recon|representation.?learn|masking`：

- 仅 2 个文件命中，且均无关：`tests/unit/test_o74_email_retry.py`（3 次，邮件重试）、`src/ai/models/hf.py`（2 次，归档层）。
- `src/core/self_learning.py` 中零命中（其 `mask` 命中均为 `invalid_feature_mask` 特征剔除，不是掩码重建）。

⇒ 本需求是**新建能力并嵌入既有训练链**，不是改造已有自监督模块。

## 3. 训练链真源

| 锚点 | 内容 |
|---|---|
| 训练任务 | `src/app/auto_scheduler_v8.py:3163 def task_train(self)`（约 537 行），主链任务 4「深度学习训练」 |
| 数据加载 | `PL5DataCollector().update_data()`（`src/core/data/collector.py:640`），有缓存、网络优先、失败回退本地 |
| 特征工程 | `FeatureEngineer`，`V10.0 特征工程完成` 打点 |
| 模型训练 | `EnhancedPL5Predictor.fit(df, feature_cols, parallel=True, incremental=False)`（`src/core/models/enhanced_predictor.py:1284`） |
| fit 之后 | `validate_candidate_model()` → `save_models()`（`:3392` 附近）；增量失败有全量回退分支 |
| 主链口径 | 16 步主链 / `workflow_state.tasks` 26 / `task_map` 30（口径不同，非缺陷） |
| 性能基线 | `log_status("深度学习", <阶段>, <百分比>)` 分阶段打点；`training_duration` 以小时记（`:2968-2979`） |

**契约锁**：`models/feature_versions/CONTRACT_LOCK.json` = `{locked:true, select_top:171, feature_selection_method:"rfe", decorrelate:true, forbid_full_features:true, min_select_top:50, max_select_top:200}`。171 列真源 `models/enhanced_predictor_v10.pkl` 顶层 `feature_cols`；特征策略真源 `models/feature_config_v9.json`。⛔ 禁弱化契约仅可叠加；⛔ 推理接口 `predict` / `predict_position` 一律不动。

## 4. 数据真源与分布基线（纯只读实测）

| 项 | 值 |
|---|---|
| `data/raw/pl5_history.txt` | 7769 行，末行期号 2026295 |
| `data/processed/pl5_processed.csv` | 7770 行，表头 `period,date,wan,qian,bai,shi,ge,parse_line`，首行 `2004001,2004-11-14,...` |
| 5 位 | 全 int64、0–9、**无 NaN** |
| 每位均值 | wan 4.529 / qian 4.5414 / bai 4.5356 / shi 4.4959 / ge 4.4995 |
| **每位香农熵** | 3.3207–3.3215 bits；均匀理论 `log2(10)` = **3.3219 bits** |
| 期号跳空 | `period.diff()!=1` **22 处**（真实的不完整记录线索） |
| 完全重复行 | 280 行（5 位组合相同） |

⛔ 280 个重复行是 7770/100000 组合下的**生日问题预期量级，属 i.i.d. 正常现象**，不得当作「模式」或可利用结构喂给预训练目标。

## 5. 已退役模块（避免重复造轮子 / 踩坑）

`config/module_policy.yaml:58-60`：`src.core.data.augmentation` 于 2026-10-25 退役到 `_archive/auto_20261025/src/core/data/augmentation.py`（理由「零扇入 + 无测试/运行时字符串引用」），生产目录仅残留 `.pyc`。其 `DataAugmenter` 方法：`smote_augmentation` / `random_oversampling` / `feature_perturbation` / `time_series_augmentation` / `augment_data`，依赖 `imblearn.over_sampling.SMOTE`（**当前不可用**）。

⛔ **不得复活或复用该模块**；⛔ SMOTE 式「合成少数类过采样」在每位 0–9 近似均匀的类别上统计上不成立（无少数类可过采样，且会人为破坏 i.i.d. 前提、制造伪分布差异）。合法扰动 = 对**已有真实记录**施加可控退化（位掩码/缺失、加性噪声、时段截取、已知强度的合成漂移注入），用于测鲁棒性与守护检出率，而不是生成新训练标签或伪造样本分布。

## 6. 可复用统计设施（评估指标应复用，不得另起零分布）

| 脚本 | 已有能力 |
|---|---|
| `scripts/_iid_equivalence_audit.py` | `bh_reject(pvals, q=0.05)`、`wilson(k,n)`、**TOST 等价性检验**（±0.5pp / ±1.0pp，50 格，`cells_equivalent`）、序列/跨位相关检验 |
| `scripts/_perm_grid_parity.py` | `statsmodels.multipletests(method="fdr_bh", alpha=0.05)` |
| `scripts/selflearn_null_mc_harness.py` | 零假设蒙特卡洛 |
| `scripts/p1_v2_null_mechanism_probe.py` | 零机制探针 |
| `scripts/run_iid_breakout_monitor.py` / `scripts/position_weights_monitor.py` | 既有守护监控范式 |
| `scripts/verify_o9_equivalence.py` | AST 等价性证明（归一化哨兵后比较）、自检变异注入 |

⛔ 引入/改动任何零分布，须先跑「矩对比 + H0 拒绝率是否落在 α 的二项 CI 内」双验；⛔ 禁止看到结果后换零分布翻转结论（forking paths）；⛔ 基线为累计前缀估计量时注意 FPC 偏倚，双零分布并列、以保守者为准。

## 7. 回归网与门禁（新增模块必须逐条自查）

| 项 | 约束 |
|---|---|
| 钉行号锁 | `tests/unit/test_o37_logger_namespace.py` 的 `_EXEMPT` 用 (文件, 行号, 字面量) 三键；改 `enhanced_predictor.py` / `auto_scheduler_v8.py` **顶部增删行**会让 `test_exemptions_are_live` 假红 |
| 加载期断言 | `scripts/daily_check.py:232-263` `PYTEST_CRITICAL_FILES` 19 项是加载期存在性断言；删/移测试须同步删清单 |
| 隔离模块 | `tests/conftest.py` `ISOLATION_TARGET_MODULES` 46 个；新增写生产状态的模块须登记，否则**静默假绿** |
| O-8 哨兵 | `tests/conftest.py:888` `SENTINEL_WATCH_ROOTS=("logs","models","data","health","config")`；`:893` `SENTINEL_WALK_EXCLUDES` 含 `.tmp`；`:993` `sentinel_classify()` 把 `models/cache/` 归 `warn`（观察）而非 `hard` |
| 产物落盘 | 统一 `.tmp/`；⛔ **不落 `logs/`**（哨兵判 hard 会造假 GATE_BLOCK） |
| 措辞守门 | `scripts/check_evolution_discipline.py` 表述层 FORBIDDEN 10 条 + 结构层 STRUCTURE_RULES 6 条，违反即 pytest 红 |
| 验证三件套 | `scripts/pre_deploy_smoke.py` + 定向 pytest + 总闸 `tests/unit/test_production_write_isolation.py`；全量 pytest 需 `build_clean_env()`（剥离守卫注入，首选）+ `CODEBUDDY_SAFE_DELETE_BULK_THRESHOLD=100000`（守卫仍在时抬阈值，**两条防线不可混**）+ `PYTHONDONTWRITEBYTECODE=1` + `-p no:cacheprovider` + `--basetemp` + `-o log_file` + `COVERAGE_FILE` 重定向 |
| 时间窗 | ⛔ 避开 22:56–23:25（22:45 审计门 + 23:01 日循环）；改 `.py` 默认下一周期 22:00 生效；⛔ 禁自动 commit、禁 push |

## 8. 配置开关既有范式（默认关闭可参照）

`src/app/auto_scheduler_v8.py` 内 `os.environ.get`：`:3563` `PL5_FEATURE_GROUP_GATE`（不在 `("0","false","off","no")` 才启用）、`:4416` `PL5_DETECTION != "0"`、`:2493` `PL5_USE_FUSED_STRATEGY`、`:7174` `PL5_TASK_TIMEOUT_BLOCKS_SUCCESS`。另有 `PL5_FUSION_MODE`（`enhanced_predictor.py`，结构层规则要求其可开关回退）。

## 9. 统计第一原则（本项目成败点，不可协商）

PL5 开奖序列经 7762+ 期检验，频率 / 卡方 / 序列 / 跨位相关性全部**未拒绝** i.i.d.，偏差约束在 ±0.70pp（CI 半宽）。i.i.d. 是**工作假设**不是已证事实；⛔ 禁写「完美 i.i.d.」。

在此前提下**任何「预测增益 / 命中率提升 / Top-8 提升」真效应恒等于 0**：H0 下拒绝率恒等于 α 且与样本量 N 无关，「攒样本等过门」数学上永不可达，**门锁住是系统正确稳态**。

⇒ 「适应能力提升」**只能**定义为可证伪的工程性质：
1. 自监督预训练任务在四类扰动（分布变化 / 模式差异 / 噪声 / 不完整记录）下的**样本外重建 / 一致性退化幅度**；
2. 表征对扰动的**稳定性**；
3. 对**注入已知合成漂移**的守护检出率（功效）与真实数据上的**空报率**（α 校准）；
4. 真实数据上推理输出相对基线的**等价性 / 不劣化**界（TOST）。

⇒ **「无信号 / power=0」结论必须先有阳性对照**；阴性对照必须同时报空报率；A/B 两臂同窗同数据同种子；必须同时报「表观（训练窗）」与「样本外」两个数字，防 Type M / winner's curse（M=6 时约 4pp 虚高）。

⇒ 措辞：0.80 只能称「零假设参照 / 无信息参照」，不是能力上限；锁住 = 正确稳态，不是失败、不是样本不足、不列入「等数据」计划；⛔ 禁写「继续攒样本将来可达」。

---

**主理人裁定**：本项目合法且有价值，但价值定位是「**i.i.d. 前提守护 + 表征鲁棒性**」，不是「预测更准」。任何把结果包装成命中率提升的表述都属伪造信号，必须驳回。

## 10. 护栏适用性边界（2026-11-06 14:5x 追加）

**完整核对见 `deliverables/software-company/pl5-ssl-pretrain-guardrail-consistency-2026-11-06.md`**（含真源原文与行号、A/B/C 三种解读的一致性判定、可实现步骤）。要点：

- 本会话加载 `iid-gain-test-trap` 是**方法论上下文**（约束断言口径），⛔ 不入 git / 不改配置 / 不进 22:45 门禁链；因本次要设计 M1–M6 新指标 + 阳性对照而命中其触发条件。
- 客户历史决定（2026-08-21 / 08-27 / 09-12）废止的是「i.i.d. 作为上限、停止优化理由、先验判噪声、禁止新增特征模型的**禁令**」，**已落地当前配置**，非仅面向未来；⛔ **未废止统计工具** —— `docs/MODEL_EVOLUTION_DISCIPLINE.md:62-67` D8 明写「禁止以『不要 i.i.d. 约束』为由删除零假设、置换检验、FDR-BH」，08-27 拍板原文亦写「FDR/置换门**保留**」。
- ⇒ **不冲突**：护栏管「怎么断言」，客户决定管「能不能升级」。D1–D8 守门实测 `--quiet` EXIT=0 全绿。
- **语义张力已调和**：护栏「锁住 = 正确稳态 / 不列入等数据计划」针对**同一检验反复重跑攒 N**；客户 `PARKED_FOR_REPLAY` + `merit_ledger()` 是**换判据**（单次 FDR → 跨部署 Wilson 下界），换判据 ≠ 等待计划。后续成员不得把护栏读成立项禁令，也不得把客户决定读成「可删统计工具」。
- ⚠️ 「后续升级演进须明确排除相关约束」这一**精确表述在真源中不存在**（全仓检索唯一命中是 2026-08-30 的「杀软排除」，无关）。射程需客户在 A（排除禁令，已落地）/ B（排除统计工具，与 D8 冲突）/ C（把命中率作验收指标，与未拒绝 i.i.d. 相悖）三选一确认；**默认按 A 继续，未确认前不删护栏、不改 D1–D8、不改 PRD 验收方向**。
