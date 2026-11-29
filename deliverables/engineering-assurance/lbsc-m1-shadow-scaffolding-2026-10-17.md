# LBSC M1 影子供给层落地报告 · 2026-10-17

> 依据：客户《PL5 侧边界供给控制器（LBSC）落地设计 · SDD v1.0》（本仓库根 `PL5_侧边界供给控制器_LBSC_落地设计_SDD_v1.0_20261017.md`）
> 范围：**M1 = SupplyContract + 影子供给控制器 + 三桶配额**（SDD §7），全 OFF/shadow，主链零变更
> 状态：**未 commit**；分支 `fix/dtz-stage1-nonhotpath`（无远端，未 push）

---

## 📌 TL;DR

按 SDD 交付 M1 脚手架：**3 个新模块 + 配置节 + 哨兵注册 + 4 个测试文件（109 用例）**。
`lateral_supply.enabled=false`（默认）下 `evaluate_cycle` **零副作用**（不写任何文件）；
开启后也**只算不落地** —— 生效模式被守卫**恒定钳在 shadow**，且 5 个供给执行器均未注册
SEA，`landable` 结构性恒 False。主链数值逐位一致的证明 = ①零接线守卫测试（全 src/ 无任何
模块 import 新模块）②`pre_deploy_smoke` exit 0 ③生产 `logs/` 零写入。

**实施前对 SDD 做了全量事实核验，4 处出入已修正**（见 §一），其中两处直接收窄了「第一刀」
的落地范围 —— 这正是 SDD 自己要求的「先确认再落地」纪律的兑现。

---

## 一、SDD 事实核验结论（实施前 trust-but-verify）

| # | SDD 主张 | 核验结论 | 证据 |
|---|---|---|---|
| 1 | 断点 B：`recommend_learning_mode()` 三项建议**全仓无消费方** | ✅ **属实**（独立复测一致） | 仅 `drift_detector.py:280-308`（定义）、`engine.py:130`（存 report）、`auto_scheduler_v8.py:3549-3553`（日志）、`integration.py:126`、`interpreter.py:371`（渲染）；`tests/test_adaptive_self_evolution.py:114` 仅断言键存在 |
| 2 | §2.6 口径盲区：`DriftLevel={stable,mild,severe}` 但 `super_learning` 判 `{"severe","critical"}` | ✅ **属实** | `drift_detector.py:38-41`；`super_learning.py:124`（level 读入）、`:175`（risk 门 `not in`）、`:200`（动作分派 `in`）→ `critical` 永不出现、`mild` 既不被 risk 门拦也不被动作消费 |
| 3 | §2.5 `K5_FIELD_WHITELIST` 在 `constants.py:79-83` | ❌ **位置错误** | 实际在 `guidance_bridge.py:79-82`；constants 那三行是 `K5_SAMPLE_WEIGHT_MIN/MAX` 与 `K5_TRAIN_WINDOW_MAX_PCT` |
| 4 | §4.2 第一刀可把三项建议接进训练侧 | ⚠️ **范围须收窄** | 白名单实为 **2 键** `(sample_weight_multiplier, train_window_adjust_pct)` → `regularization_multiplier` / `enable_incremental` **不在白名单**，按 SDD 自己的规则本期不得落地（避免扩白名单不可控面） |
| 5 | §4.1 `sea_ref = get_sea(actuator)` | ⚠️ **命名空间不相交** | SDD 的 5 个供给执行器（soft_bias/training_guidance/replay_weight/lr_schedule/freeze_auto_apply）**无一**在 `SEA_REGISTRY`（那里是 experience_replay/regret/ensemble_weights/regime/orientation_head）→ M1 全部 `landable=False`（结构性零落地）；**M2 前置 = 客户预注册 SEA** |
| 6 | §2.5 复用 `error_codes.py` 受控词表 | ⚠️ **严格同步锁** | `test_error_codes_sync.py` + `docs/error_codes.md` 等值锁；M1 零侵入，改用**供给域封闭词表** `LBS_REASON_CODES`（21 码，同样禁自由文本，守卫测试锁格式） |
| 7 | §4.3 BudgetGuard 总量式、只降不换 | ✅ **属实** | `guidance_bridge.py:793-859` 硬编码 80MB/8min，`check()` 超限置 `_degraded=True`，消费方整体短路 |
| 8 | §4.4 治理门读过期证据 | ✅ **属实** | `load_latest_process_monitor` 按文件名排序**无新鲜度校验**；`results/process_monitor_*.json` 最新 2026-09-22；`mode=shadow` 时 `blocked` 恒 False；异常 fail-open（`blocked=False, degraded=True`） |
| 9 | §2.5 PR-R2 已有规格 | ✅ **属实且被采纳** | `process_governance.py:176` `PR-R2-downweight-replay-on-drift`（默认 0.5，`applied=False` 影子纪律）→ 源 B 动作①**引用**该卡，不另造降权 |
| 10 | config 可新增顶层节 | ✅ **属实** | `auto_scheduler_v8.load_config()`（:138-192）只查 4 个 required 键，未知键静默保留，无 schema 校验 |

---

## 二、交付清单

| 文件 | 性质 | 行数 | 说明 |
|---|---|---|---|
| `src/core/self_learn_guidance/supply_contract.py` | 新增 | ~340 | 供给契约：`SupplyContract` 数据类（SDD §4.1 全字段 + `requested_raw`/`bound_ref`/`dedupe_key` 扩展）、`validate_contract`（有界硬校验）、`is_expired`、`landing_allowed`、`clamp_knob`、`train_window_scale_to_adjust_pct`、封闭词表 `LBS_REASON_CODES` |
| `src/core/self_learn_guidance/compute_quota.py` | 新增 | ~250 | 三桶配额：`allocate_quota`（漂移再分配，**verify 恒不缩**）、`check_quota`（verify/supply 超限 → 降 L0）、`merge_quota_limits`（非法键丢弃留痕）、配额账本 |
| `src/core/self_learn_guidance/supply_controller.py` | 新增 | ~430 | 影子裁决点：`load_supply_config`（mode 守卫）、`SupplyController.evaluate_cycle`（双触发源、幂等、双账本、无静默失败） |
| `config/scheduler_config_v8.json` | 修改 | +12 | 新增 `lateral_supply` 节（`enabled=false`、`mode=shadow`、双源 OFF、三桶配额） |
| `tests/conftest.py` | 修改 | +7 | `ISOLATION_TARGET_MODULES` 登记 3 个新模块（O-8 哨兵反射要求；路径常量均按 `_PATH` 后缀命名） |
| `tests/unit/test_supply_contract.py` | 新增 | 30 用例 | 校验器 / TTL / 裁剪 / **同步守卫**（白名单≡guidance_bridge、漂移档≡DriftLevel）/ SEA 结构闸 |
| `tests/unit/test_compute_quota.py` | 新增 | 27 用例 | 三桶再分配 / verify 硬配额守卫 / 越限裁决 / 账本注入 |
| `tests/unit/test_supply_controller.py` | 新增 | 32 用例 | 默认 OFF 零副作用 / 双源 / 收缩方向纪律 / 白名单收窄 / **零盲区** / 幂等 / 配额降级 / **账本写失败必须留痕** |
| `tests/unit/test_supply_config_guard.py` | 新增 | 20 用例 | mode 守卫（gray/enforce/非法 → shadow）/ quota 合并 / **零接线证明** |

---

## 三、关键设计裁决（含与 SDD 的偏差及理由）

1. **「第一刀」收窄为「降权 + 缩窗」两旋钮**（核验 #4）。`train_window_scale` 映射为白名单内
   `train_window_adjust_pct`（0.85→-0.15、0.60→-0.40→**裁到** -0.15）；PR-R2 的 0.5 降权经
   `K5_SAMPLE_WEIGHT_*` **裁到 0.80**。裁剪前原值进 `magnitude.requested_raw` —— 「requested vs
   applied」之外留第三值，BOUND_CLAMPED 可审计。
2. **SEA 门保持为真实结构闸**（核验 #5）：M1 每张契约 `sea_ref=None` → `landable=False` +
   `reason_codes` 记 `SEA_UNREGISTERED`。这不是缺陷而是**纪律生效**：M2 前客户必须把供给执行器
   预注册进 `SEA_REGISTRY`（ADR-01：预注册、禁判定处硬编码）。
3. **生效模式恒 shadow**（SDD §3 硬约束 2 的代码级兑现）：`load_supply_config` 对
   `gray`/`enforce`/非法值一律告警回退 shadow，并在模块内留**结构性断言**
   （`effective_mode != "shadow"` 直接 `AssertionError`）—— 任何配置都绕不过 M1 的零落地。
4. **白名单镜像 + 同步守卫**：`LBS_KNOB_WHITELIST` 刻意不 import `guidance_bridge`（保持新模块
   「标准库 + constants、无副作用」），由 `test_supply_contract.py` 断言两者逐值相等防漂移；
   M2 接线时再收编单源。
5. **口径盲区在供给侧收口，不动主链**：`super_learning` 的 `critical` 盲区**未修**（动它 = 改
   学习契约行为，属 M0/M2 决策）；供给层改为 **拒收未知等级**（`critical` → `DRIFT_LEVEL_UNKNOWN`
   零契约 + 留痕）+ 三档显式映射（stable=显式无动作）+ 同步守卫锁死活枚举。
6. **不建写回通道**（核验：`oc_control._write_back_actuator` 是全仓唯一写回点）：M1 零执行器
   依赖、零落地；M2 落地必须走同一 propose/apply 范式并在 `collect_learning_actuators` 登记。
7. **账本写失败必须留痕**（对齐 2026-10-17 fail-open 加固纪律）：`LEDGER_WRITE_FAILED` 进摘要 +
   `logger.error`，绝不静默；配额账本与供给账本独立留痕（一个失败不影响另一个）。
8. **零契约也写周期摘要**：「感知被消费且可观测」—— 零动作不是静默跳过，是带 reason 的显式记录。

---

## 四、验收结果（全绿）

| 闸门 | 结果 |
|---|---|
| `py_compile`（3 新模块） | ✅ OK |
| LBSC 新测试（4 文件） | ✅ **109 passed** |
| 合并回归（LBSC + 指导链 + 零变更 + 哨兵注册表） | ✅ **179 passed**（`test_training_guidance` / `test_soft_bias_bounded` / `test_p0_zero_change` / `test_production_write_isolation`） |
| 受影响面回归 | ✅ **92 passed**（`test_error_codes_sync` / `test_drift_detection_p0p1p2` / `test_adaptive_self_evolution`） |
| ruff（3 模块 + 4 测试 + conftest） | ✅ **All checks passed**（0 code） |
| `big_file_gate --check` | 新文件**均未命中**（最大 ~430 行 << 4000 阈值）；脚本报的 5 个 BLOCK 全为**既有欠账**（auto_scheduler_v8 +1105 等，O-78 范畴） |
| `pre_deploy_smoke` | ✅ **exit 0** |
| 生产零写入 | ✅ `logs/lbsc_*.jsonl` 不存在；测试全程 tmp 注入；O-8 哨兵硬失败 0 |
| 零接线证明 | ✅ 守卫测试：全 src/ 无任何既有模块 import 新模块；`__init__.py` 未被触碰 |

---

## 五、未做（决策点，等拍板）

| 里程碑 | 内容 | 为什么本轮不做 | 需要什么 |
|---|---|---|---|
| **M0-A** | `process_monitor` 每周期产出（修治理门过期证据） | 需在主链任务链或计划任务**接线**（动 `auto_scheduler_v8.py`），属生产主路径；改动 22:00 生效，须先评审接线 diff | 拍板接线位置（建议 `horizon_drift_sweep` 与 `signal_gate_sweep` 之间，既有 "insert at index" config-gated 范式）；我可先出 diff |
| **M0-B** | 验证拆关键子集门 + 跑不完标 `DEGRADED` 不再记 0/100（治 O-82） | 动 `daily_check.py` 健康评分 = **门限类**变更；SDD 已给设计但影响 guard/告警链，须单独立项评审 | 拍板后即可实施（关键子集清单 + 硬上限数值须定） |
| **M2** | gray 落地（漂移收缩进训练侧） | 四个前置：①SEA 预注册 ②主链接线 ③走 oc_control propose/apply 范式 ④回滚锚点接 `guidance_bridge.rollback` —— 全是生产主路径改动 | ①客户确认 `SEA_REGISTRY` 增补 5 个供给执行器 ②拍板接线点 ③M0-A 先行（治理门证据新鲜度） |
| **M3** | 治理门 `enforce`（有界 fail-closed） | 依赖 M0-A（证据）+ M2（反事实累积 ≥30 期）+ 非劣效门 | P1/P2/P3 三出口全满足 |
| **口径统一** | 修 `super_learning` 的 `critical` 盲区 | 动主链学习契约行为；M1 已在供给侧拒收未知等级 + 锁死枚举 | 与 M2 一起设计（mild 档的动作映射要落到 super_learning 分派） |

---

## 六、残留与边界（诚实边界）

1. **mild 与 severe 的落地值经裁剪后相同**（0.80 / -0.15）—— 差异化目前只体现在配额再分配
   （severe：supply×0.6 + perception×0.5 + `INCONCLUSIVE_LOW_POWER`）。这是 ±15% / [0.80,1.25]
   有界区间的**必然结果**；若业务上需要区分两档力度，M2 须重新设计边界或引入第二维（如作用期数）。
2. **源 A（EDGE 正向偏置）在 M1 只能记延迟项**：量级须由既有 `compute_biased_weights` 通道提供，
   影子期刻意不虚构；M2 接线后自然补齐。
3. **权重回拉 / 学习率衰减同上**（依赖主链当前 `applied_strategy_weights` / 当前 LR）。
4. 配额 `used` 由调用方显式传入（M1 无主链采样）；M2 接线时由主链计时器喂入。
5. `config/scheduler_config_v8.json` 与 `tests/conftest.py` **在本轮之前已带未提交改动**（O-78），
   本轮在其上追加；提交时须与既有改动一并人工处置。

---

## 七、给客户的三个决策点（按优先级）

1. **M0-A 接线 diff**（治理门证据新鲜度）—— 最高性价比，且是 M2/M3 的共同前置；
2. **M0-B 立项**（O-82 健康评分改造）—— SDD 设计已就绪，缺拍板；
3. **M2 前置确认**（SEA_REGISTRY 增补 5 个供给执行器 + 接线点）—— 决定漂移收缩通道何时真正生效。
