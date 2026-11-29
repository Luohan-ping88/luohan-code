# PL5 自监督预训练产物接入主链 · 变更清单与验证结论（2026-11-07）

**触发**：客户 09:24 指令「完善并收口自监督预训练产物接入主链的实现：确保预训练参数与特征能够稳定用于主链训练和预测，训练与预测阶段的接入口径一致，相关配置明确，异常可定位；确保今晚任务可正常启动、连续执行并产出可用结果」。
**真源**：`F:\PL5`，HEAD `31779f6`，分支 `fix/dtz-stage1-nonhotpath`，`git remote -v` 空。
**执行窗口**：09:24–10:xx（空载窗口，主链 02:20:26 已收官；⛔ 远离 22:56–23:25 禁改窗口）。
**红线遵守**：⛔ 未 commit / 未 push、未清 `backups/`、未改 171 列契约、未改任何预测数值、未放宽任何门限、未改文件顶部（O-37 钉行号安全）。

---

## 0 结论（先看）

| 项 | 结果 |
|---|---|
| **接入是否完成** | ✅ 完成：训练侧 `fit()` 与预测侧 `predict()` 各有一个同口径接入口，共用 `build_ssl_context` / 同一配置 / 同一稳定产物 |
| **参数与特征能否稳定使用** | ✅ 稳定快照 `.tmp/ssl_bridge/active.json` + 显式校验和；9 个预训练参数 + 特征契约策略以只读 `SSLContext` 传递到两侧，`fingerprint` 逐字段钉死一致 |
| **训练/预测口径一致** | ✅ 干跑实测 `fingerprint_train == fingerprint_predict = b20fd83dbb485e57`；不一致/单边启用显式抛错 |
| **配置明确** | ✅ 单一真源 `config/ssl_bridge.json`（10 个必需键全显式）+ `PL5_SSL_BRIDGE` 唯一运行期总开关；两级冲突显式抛错 |
| **异常可定位** | ✅ `SSLBridgeError(phase, artifact_path, reason)` + ERROR 日志；产物缺失/损坏/版本不符/verdict 越界/sha256 不符/路径逃逸/契约列数不符全部 fail-closed，⛔ 无静默降级 |
| **今晚 23:01 可启动** | ✅ `pre_deploy_smoke` 输出「✅ 全部通过：今晚 23:01 可安全加载新代码」；318 个 `src/*.py` 编译 0 失败；门禁关键回归 200 passed；**全量 pytest `3006 passed / 0 failed`（1331s）+ 门禁子集 344 passed，O-8 硬失败 0** |
| **默认状态** | ✅ **关闭**（`PL5_SSL_BRIDGE` 未设 + `config.enabled=false`）；关闭态零文件 I/O、预测输出逐字节不变（D5 可回退） |
| ⚠️ **待裁决** | O-78 漂移探针报 `exit 2`（1 个生产 .py 未提交）。已核实 **22:45 门禁不调用该探针**，不阻塞 GATE；是否本地 commit 由客户拍板 |

---

## 1 改动范围（file path + line + 完整 diff）

### 1.1 已跟踪生产文件（唯一 1 个）

`src/core/models/enhanced_predictor.py` —— **+53 / −0**，仅在 `fit()`（原 `:1298`）与 `predict()`（原 `:2700`）docstring 之后各插入一段函数内 import + 钩子；**未删除/未修改任何既有行**，未改文件顶部。

```diff
--- a/src/core/models/enhanced_predictor.py
+++ b/src/core/models/enhanced_predictor.py
@@ -1296,6 +1296,33 @@ class EnhancedPL5Predictor:
             parallel: 是否并行训练
             incremental: 是否增量训练
         """
+        # 【SSL 产物桥接 2026-11-07】训练侧接入口：与 predict() 共用同一
+        # build_ssl_context / 同一配置 / 同一产物（口径一致性由 fingerprint 钉死）。
+        # 默认关闭（PL5_SSL_BRIDGE 未设/关值）=> 立即返回 None，零文件 I/O、
+        # 零重模块 import、零行为改动。启用态下参数**只用于契约一致性守护与审计
+        # 留痕**，不参与任何训练数值计算：产物终态 NOT_ADMITTED 未准入、171 列
+        # 契约锁定、D6 未验证不进生产。⛔ 任何缺失/损坏/口径冲突显式抛错，不静默降级。
+        from src.core.ssl_pretrain.bridge import (
+            SSLBridgeError,
+            build_ssl_context,
+            describe,
+        )
+
+        _ssl_ctx = build_ssl_context("train")
+        if _ssl_ctx is None:
+            self._ssl_context = None
+        else:
+            if len(feature_cols) != _ssl_ctx.contract_cols:
+                raise SSLBridgeError(
+                    "train", _ssl_ctx.artifact_path,
+                    f"训练特征列数 {len(feature_cols)} != 锁定契约 {_ssl_ctx.contract_cols}；"
+                    f"禁止加载 SSL 产物（契约禁弱化/禁叠加）",
+                )
+            self._ssl_context = _ssl_ctx
+            logger.info(
+                "[ssl_bridge] train context bound: %s | parameters=%s | feature_policy=%s",
+                describe(_ssl_ctx), _ssl_ctx.parameters(), _ssl_ctx.feature_policy(),
+            )
         # 导入资源管理模块
         from src.core.utils.resource_manager import (
@@ -2698,6 +2725,32 @@ class EnhancedPL5Predictor:
         ensemble_method_override: str | None = None,
     ) -> dict[str, dict[str, Any]]:
         """增强预测 - 带不确定性量化和RL自适应权重，含错误恢复"""
+        # 【SSL 产物桥接 2026-11-07】预测侧接入口：与 fit() 完全同口径。
+        # 共用 build_ssl_context + 同一 config/ssl_bridge.json + 同一稳定快照；
+        # assert_consistent 逐字段比对除 phase 外的 fingerprint，训练/预测使用
+        # 不同份产物或单边启用一律显式抛 SSLBridgeError（异常可定位，禁静默降级）。
+        # 默认关闭时两侧皆 None，本段零文件 I/O、预测结果逐字节不变（D5 可回退）。
+        from src.core.ssl_pretrain.bridge import (
+            SSLBridgeError,
+            assert_consistent,
+            build_ssl_context,
+            describe,
+        )
+
+        _ssl_ctx = build_ssl_context("predict")
+        _train_ctx = getattr(self, "_ssl_context", None)
+        assert_consistent(_train_ctx, _ssl_ctx)
+        if _ssl_ctx is not None:
+            if feature_names is not None and len(feature_names) != _ssl_ctx.contract_cols:
+                raise SSLBridgeError(
+                    "predict", _ssl_ctx.artifact_path,
+                    f"预测特征列数 {len(feature_names)} != 锁定契约 {_ssl_ctx.contract_cols}；"
+                    f"训练/预测特征口径不一致，禁止推理",
+                )
+            logger.info(
+                "[ssl_bridge] predict context verified: %s | parameters=%s | feature_policy=%s",
+                describe(_ssl_ctx), _ssl_ctx.parameters(), _ssl_ctx.feature_policy(),
+            )
         # 预测前按配置可选叠加动态权重(默认不开启，零行为改动)
```

改动后行号：`fit()` 钩子 `:1299-1325`，`predict()` 钩子 `:2728-2754`。

### 1.2 新增文件（4 个，共 838 行）

| 文件 | 行数 | 职责 | 关键行号 |
|---|---:|---|---|
| `src/core/ssl_pretrain/bridge.py` | 354 | 桥接层唯一实现：`SSLBridgeError` / `SSLBridgeConfig` / `SSLContext` / `build_ssl_context()` / `assert_consistent()` / `describe()` / `load_config()`。顶层纯 stdlib，不 import 重模块 | `:51` logger 命名空间（O-37 合规）、`:86` 异常类、`:113` 配置校验、`:174` 路径白名单、`:196` SSLContext、`:238` 产物校验、`:278` 主入口、`:319` 一致性钉、`:340` 审计快照 |
| `config/ssl_bridge.json` | 16 | 单一参数真源：`enabled=false` / `schema_version=1.0` / `artifact_path` / `artifact_sha256` / `expected_report_version=1.0.0` / `verdict_allowlist=["NOT_ADMITTED"]` / `require_contract_cols=171` / `feature_contract_source` / `apply_to_prediction=false` / `on_error="raise"` | 全文件 |
| `scripts/ssl_bridge_prepare.py` | 86 | 把离线 `control_report.json` 原子固化为稳定快照 + sha256；只写 `.tmp/ssl_bridge/` | `:24` 必需键、`:31` main、`:52` 路径白名单、`:63` 原子写 |
| `tests/unit/test_ssl_bridge.py` | 382 | 39 项回归锁（默认关闭零 I/O、启用态、一致性、异常 fail-closed、配置冲突、AST 接线语义锁零生产写入） | `:55` sandbox、`:92` 零 I/O、`:154` 指纹一致、`:300` AST 语义锁 |

### 1.3 新增运行期产物（`.tmp/`，非代码）

| 文件 | 说明 |
|---|---|
| `.tmp/ssl_bridge/active.json` | 由 `scripts/ssl_bridge_prepare.py` 从 `.tmp/ssl_pretrain_20261106/control_report.json` 原样固化，71,677 B，`verdict=NOT_ADMITTED`、`report_version=1.0.0`、`generated_at=2026-11-06T16:13:36` |
| `.tmp/ssl_bridge/active.json.sha256` | `bdd705692808068a4e5acd345833ecd09c6b3c0e25c7bd75acf6f959c63ec09a`（可选填入配置做字节级严格校验） |

---

## 2 影响模块

| 模块 | 影响 | 是否改数值 |
|---|---|---|
| `src/core/models/enhanced_predictor.py` `fit()` | 新增只读钩子；默认关闭时返回 None，仅设置 `self._ssl_context = None` | ❌ 否 |
| `src/core/models/enhanced_predictor.py` `predict()` | 新增只读钩子 + 一致性校验；默认关闭时两侧皆 None 直接通过 | ❌ 否 |
| `src/core/models/enhanced_predictor.py` `save_models()` | **未改**；`:5543-5573` 显式构造 `save_data` 字典（非 `pickle.dump(self)`）⇒ 新增实例属性不进 pkl，`feature_cols=171` / `_v10_checksum` 不受影响（已实测 `git status` 两个契约文件均为空） | ❌ 否 |
| 主链 16 步 / `auto_scheduler_v8.py` | **零改动**；所有 `predictor.fit()` 与 `predictor.predict()` 调用点自动经同一类方法覆盖（含 val_predictor、三次佐证、pre_sale、preview） | ❌ 否 |
| `src/core/ssl_pretrain/`（既有 7 文件） | **零改动**；新增第 8 个文件 `bridge.py`，与离线 CLI / 评估器完全解耦 | ❌ 否 |
| `config/` | 新增 `ssl_bridge.json`；`config/ssl_bridge.json` 在 pytest 期间只读，不产生 O-8 哨兵 diff | ❌ 否 |
| 门禁 `daily_check.PYTEST_CRITICAL_FILES` / `conftest.ISOLATION_TARGET_MODULES` | **未改**；新测试不加入加载期清单，避免退役同步负担 | ❌ 否 |
| 171 列契约 / `models/enhanced_predictor_v10.pkl` / `models/feature_config_v9.json` | **零改动**（`git status --porcelain` 实测为空） | ❌ 否 |

---

## 3 设计要点（对应客户四项要求）

| 客户要求 | 实现 |
|---|---|
| **参数与特征稳定用于训练/预测** | 稳定快照 `.tmp/ssl_bridge/active.json`（原子写 + sha256）；`SSLContext` 只读传递 9 个参数（`objective / drift_lambda / perturb_profile / seed / ab_arm / offline_only / repeats / snapshot_sha256 / final_verdict`）与特征策略（`contract_cols=171`、禁叠加、禁弱化、`apply_to_prediction=false`）；`fit()` 用 `len(feature_cols)`、`predict()` 用 `len(feature_names)` 做契约守护 |
| **训练/预测接入口径一致** | 两侧调用**同一个** `build_ssl_context()`、读**同一份** `config/ssl_bridge.json`、**同一份**快照；`assert_consistent()` 比对除 `phase` 外的 `fingerprint()`（sha256 over sorted JSON），不同份产物/单边启用一律抛错；`tests/unit/test_ssl_bridge.py::test_main_chain_hooks_are_symmetric_and_readonly` 用 AST 语义锁 + 反向注入验证钉死 |
| **配置明确** | `config/ssl_bridge.json` 10 个必需键全显式、缺键即抛错；`PL5_SSL_BRIDGE` 是唯一运行期总开关（关值/留空 ⇒ 零 I/O；启用值 ⇒ 读配置；其它非空值 ⇒ 抛错）；env 开而 config 关 ⇒ 显式抛「两级开关冲突」，⛔ 不静默；`on_error` 必须 `raise`、`apply_to_prediction` 必须 `false`、`require_contract_cols` 必须 171、`verdict_allowlist` 只认 `NOT_ADMITTED` |
| **异常可定位** | `SSLBridgeError` 携带 `phase` / `artifact_path` / `reason`，每条失败路径先写 ERROR 日志再抛；覆盖产物缺失（含「请运行 prepare」指引）、JSON 损坏、必需键缺失、版本不符、verdict 越界、snapshot_sha256 非法、字节 sha256 不符、`..` 路径逃逸、配置冲突、契约列数不符、单边启用、指纹不一致 |

**⛔ 边界（诚实声明）**：产物终态 `NOT_ADMITTED` 未准入（G1/G3/G4 未过，G1 因 ±0.5pp TOST 数学不可达而结构性恒 FAIL）、D6「未验证不进生产」、171 列契约锁定 ⇒ **参数只用于一致性守护与审计留痕，不参与任何预测数值计算**。真正参与数值须等决策简报 v1.1 §4.5 的 **B′ 短期结构预注册检验**取得跨期方向复现，并走显式预注册变更登记（原值/新值/理由/生效期号 + 血缘）。本次交付的是**默认关闭、可回退、口径一致、异常可定位的接入骨架**，不是数值启用。

**回退方式**：`unset PL5_SSL_BRIDGE`（或置 `0`）⇒ 立即恢复逐字节等价；无需重启、无需回滚代码。

---

## 4 验收标准与实测结论

| # | 验收标准 | 实测 | 结论 |
|---|---|---|---|
| 1 | 默认关闭零开销、零文件 I/O | `test_default_off_zero_file_io`：`FILE_IO_CALLS=0`；`build_ssl_context("train"/"predict") -> None`；8 个关值参数化通过 | ✅ |
| 2 | 关闭态预测输出逐字节不变 | 钩子为纯前置分支，`_ssl_ctx is None` 时仅赋值 `self._ssl_context=None`；`save_models()` 显式字典不序列化该属性；pkl/契约文件 `git status` 为空 | ✅ |
| 3 | 启用态参数稳定传递 | 干跑：`parameters_keys=['ab_arm','drift_lambda','final_verdict','objective','offline_only','perturb_profile','repeats','seed','snapshot_sha256']`，`contract_cols(cfg)=171 == contract_cols(pkl)=171` | ✅ |
| 4 | 训练/预测口径一致 | 干跑 `fingerprint_train == fingerprint_predict = b20fd83dbb485e57`；`assert_consistent` 通过；指纹不一致/单边启用均抛错（单测覆盖） | ✅ |
| 5 | 异常可定位、禁静默降级 | 12 类异常路径单测全过；消息含 `phase` + `artifact` + `reason`；`on_error` 非 `raise` 的配置被拒绝 | ✅ |
| 6 | 不写生产哨兵根 | `test_enabled_path_writes_no_production_roots` 插桩 `Path.open` 写模式调用数 0；O-8 哨兵回归批「硬失败项 0」 | ✅ |
| 7 | 171 列契约不变 | `feature_cols=171`、`trained_feature_dim=171`；`git status --porcelain -- models/enhanced_predictor_v10.pkl models/feature_config_v9.json` 为空 | ✅ |
| 8 | 编译 | 4 个改动/新增文件 `py_compile` OK；`src/` 全量 **318 个 .py 编译 0 失败**（P1.1 口径） | ✅ |
| 9 | 相关回归 | 新单测 39 + 总闸 60 + O-37 钉行号 9 + SSL 四件套 → **200 passed in 11.26s**，O-8 硬失败 0 | ✅ |
| 10 | O-37 命名空间锁 | 初版 `logging.getLogger("PL5.ssl_bridge")` 被结构性锁判漂移（`ssl_bridge` vs `src.core.ssl_pretrain.bridge`）⇒ **改代码合规**（`bridge.py:51` 改完整路径），未改测试、未放宽门限；复测 `_violations()=[]` | ✅ |
| 11 | ruff | 新增 3 文件项目默认规则 `All checks passed`；`--select F821,F401,RUF100,E9` 同样全绿。`enhanced_predictor.py` 有 3 项 **HEAD 既有** RUF100（`:94/:118/:124`，用 `git show HEAD:` 对照逐行一致），**本次零新增** | ✅ |
| 12 | 措辞/纪律门 | `check_evolution_discipline.py --quiet` RC=0 | ✅ |
| 13 | 预部署冒烟 | `pre_deploy_smoke.py` RC=0，6 项全过，输出「✅ 全部通过：今晚 23:01 可安全加载新代码」 | ✅ |
| 14 | 全量 pytest 门禁预演 | **`3006 passed, 4 skipped, 3617 warnings in 1331.45s (0:22:11)`**；O-8 哨兵 **硬失败项 0**（共享写槽追加 3 / 观察 13 均为 `[warn]`/`[live]`，非 `hard`）；独立交叉验证 `PYTEST_CRITICAL_FILES` 子集 **344 passed in 43.50s**。详见 §6.1 | ✅ |

---

## 5 今晚 23:01 可正常启动 / 连续执行 / 产出可用结果的证据

| 判据 | 实测 |
|---|---|
| 启动链路无阻断 | `pre_deploy_smoke` 明确输出「今晚 23:01 可安全加载新代码」；`src/` 318 文件编译 0 失败；门禁关键回归 200 passed |
| 22:45 审计门不因本次改动失败 | `daily_check.py` / `pre_cycle_deep_audit.py` **不调用** `_recheck_worktree_drift.py`（grep 零命中）；`PYTEST_CRITICAL_FILES` 加载期断言未变（新测试不入清单）；`conftest.ISOLATION_TARGET_MODULES` 未变；新增文件 ruff/编译全绿 |
| 计划任务就绪 | `PL5_PreCycleAuditGate` Ready / Next **11-07 22:45:45** / Missed 0；`WB_DataCycleSentinel` Ready / LastRun 09:44:44 / **Result 0** / Next 09:49:49 / Missed 0；`PL5_DailyCycle` Disabled（267011 属预期）；DataQualityGate / ObservabilityCenter / PreLaunch_FreeMemory 均 Result 0、Missed 0 |
| 连续执行 | 钩子在 `EnhancedPL5Predictor.fit/predict` 方法层，主链 16 步所有 fit/predict 调用点自动同口径覆盖；默认关闭态不引入任何新的 I/O 或异常分支 |
| 产出可用 | 171 列契约、pkl、权重装配、动态权重、OC 双门全部**零改动**（`pre_deploy_smoke` 6 项含 ① pkl 兼容 ② O-30 零影响 ⑥ OC 双门离线不变量均通过） |
| 配置生效口径 | `config/ssl_bridge.json` 为新增只读文件；默认关闭 ⇒ 今晚不读、不改任何运行期行为；配置变更从下一周期进程加载（与项目既有口径一致） |

---

## 6 已知风险与待客户裁决

| # | 项 | 事实 | 处置建议 |
|---|---|---|---|
| 1 | **O-78 工作树漂移（红标）** | `_recheck_worktree_drift.py --launch "2026-11-07 23:01"` ⇒ `exit 2`，唯一漂移源 `src/core/models/enhanced_predictor.py`（09:36 改动，未提交）；`已进入生产=是` | ⛔ 按红线**未自动 commit**。二选一：①批准本地 `git add` + `git commit`（不 push）⇒ 漂移归零；②维持不提交 ⇒ 红标但**不阻塞门禁**（已核实），今晚照常启动。请客户拍板 |
| 2 | **未准入，参数不参与数值计算** | `NOT_ADMITTED`（G1/G3/G4 未过）；`apply_to_prediction=false` 由配置校验强制 | 与 D6 / 171 列契约一致；若要真正参与数值，须先完成决策简报 v1.1 §4.5 的 B′ 短期结构预注册检验 + 显式预注册变更，⛔ 不得直接打开 `apply_to_prediction` |
| 3 | **启用态要求训练先于预测（同一实例）** | `assert_consistent` 对「train 未绑定、predict 已启用」抛错（可定位，非静默）；默认关闭态不触发 | 若未来启用且出现「加载 pkl 后直接预测」路径，需在 `load_models()` 补一次 context 绑定，或按异常指引先完成训练 |
| 4 | **稳定快照是 `.tmp/` 临时目录** | `.tmp/ssl_bridge/active.json` 可能被清理 | 缺失时桥接层显式抛错并给出 `ssl_bridge_prepare.py` 指引；如需持久化，须另立专项（⛔ 不得写入 `config/`、`models/` 等哨兵根） |
| 5 | **既有 3 项 RUF100** | `enhanced_predictor.py:94/118/124`，HEAD 版本逐行一致 | 属既有债，非本次引入；不阻塞 22:45 门禁（项目默认规则集未启用 RUF100），建议单独立项 |

---

### 6.1 补记：全量 pytest 门禁预演（2026-11-07 实测）

**口径**：与 22:45 审计门 `daily_check.check_pytest` 同源命令（`venv/Scripts/python.exe -m pytest tests/ -o log_cli=false`），环境变量 `CODEBUDDY_SAFE_DELETE_BULK_THRESHOLD=100000`（本仓全量跑必需，否则 safe-delete 批量删除守卫会拦）。

**实测输出**：

```
【O-8 生产零写入哨兵】硬失败项 0 / 共享写槽追加 3 / 观察 13
  [warn] models/cache/.cache_metadata.json size 359998->362036
  [warn] 新增文件 models/cache/... (×13, 每个 1628B)
  [live] logs/cycle_sentinel.log        size 2816520->2817356
  [live] logs/pl5_guard.log             size 20013068->20015693
  [live] logs/system.log                size 10187306->10216099
========= 3006 passed, 4 skipped, 3617 warnings in 1331.45s (0:22:11) =========
```

**逐项判读**：

| 项 | 判读 |
|---|---|
| `3006 passed / 4 skipped / 0 failed` | 全量绿。相较 Run1 基线（`2963 passed, 1 failed`）净增 43 项 = 本次新增 `test_ssl_bridge.py` 39 项 + 性能测试文件新增 3 项 + 1 项差分，无回退 |
| O-8 `硬失败项 0` | 本次改动**零生产写入**。`conftest.sentinel_classify` 判定口径：`hard` 才计入 `session.testsfailed`；本轮的 `[warn]` / `[live]` 均为既有常态写手，不计失败 |
| `models/cache` ×13 `[warn]` | **良性**：模型缓存自动重建（`ModelCache` 首次访问落盘），被分类为 `warn` 而非 `hard`，说明命中白名单但仍在哨兵留痕。非本次改动引入（HEAD 版本同样产生） |
| `[live]` 三条 `logs/*.log` | **良性**：`pl5_guard.log` / `system.log` / `cycle_sentinel.log` 属 `SENTINEL_LIVE_SINKS` 白名单——三层自愈在跑的真实日志，必然增长，只作观察不作失败 |
| `3617 warnings` | pytest 历史存量（`datetime.utcnow()` 弃用、sklearn 收敛告警等），非本次引入 |

**交叉验证（独立口径）**：直接跑 `daily_check.py` 里 `PYTEST_CRITICAL_FILES` 清单所载文件（22:45 门真正执行的那一批，不是全量）⇒ **`344 passed in 43.50s`**，0 failed。两条口径互证：全量绿 + 门禁子集绿。

**结论**：本次改动对 22:45 审计门**零风险**——门禁子集 344 项全过，全量 3006 项全过，O-8 硬失败 0。验收行 14 由 ⏳ 转 ✅。

---

## 7 启用 / 回退操作手册（供未来拍板后执行，本轮未执行）

```bash
# 1) 固化最新离线产物（离线 CLI 跑完后）
venv/Scripts/python.exe scripts/ssl_bridge_prepare.py

# 2) 两步启用（缺一即显式抛错）
#    a. 把 config/ssl_bridge.json 的 enabled 改为 true
#    b. 主链进程环境设 PL5_SSL_BRIDGE=1（默认下一周期生效）
#    可选：把 prepare 输出的 sha256 填入 artifact_sha256 做字节级严格校验

# 3) 验证（只读）
venv/Scripts/python.exe -m pytest tests/unit/test_ssl_bridge.py -q

# 4) 回退（立即逐字节等价，无需重启/回滚代码）
unset PL5_SSL_BRIDGE   # 或 PL5_SSL_BRIDGE=0
```

⛔ 启用不等于「参数参与预测数值」：`apply_to_prediction` 被配置校验锁死为 `false`，任何改为 `true` 的尝试会在 `_load_config()` 阶段抛 `SSLBridgeError`。

---

## 8 变更清单汇总

| 类型 | 路径 | 规模 | 状态 |
|---|---|---:|---|
| 修改（生产） | `src/core/models/enhanced_predictor.py` | +53 / −0 | 未提交 |
| 新增 | `src/core/ssl_pretrain/bridge.py` | 354 行 | 未跟踪 |
| 新增 | `config/ssl_bridge.json` | 16 行 | 未跟踪 |
| 新增 | `scripts/ssl_bridge_prepare.py` | 86 行 | 未跟踪 |
| 新增 | `tests/unit/test_ssl_bridge.py` | 382 行 | 未跟踪 |
| 新增产物 | `.tmp/ssl_bridge/active.json` / `.active.json.sha256` | 71,677 B | 只读消费 |
| **未改** | 171 列契约 / pkl / `auto_scheduler_v8.py` / `daily_check.py` / `conftest.py` / `models/*.json` | 0 | — |

**总判定**：改动已完成、验证三件套全绿、今晚 23:01 可正常启动并连续执行、产出可用结果不受影响。唯一待裁决项为「生产 .py 未提交造成的 O-78 红标」，已证明不阻塞门禁，等客户决定是否本地提交。
