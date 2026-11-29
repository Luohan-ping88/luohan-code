# PL5 预测链全灭事故复盘 + 自学习近期形态学习落地（2026-10-06）

## 一、事故：昨晚日循环预测链 7 步全灭（2026-10-05 夜）

### 现象
- 04:45–04:48 `prediction_preview` / `final_prediction` / `final_prediction_verification` / `pre_sale_prediction` / 三次佐证 全 FAILED →「单次流程执行失败」
- **2026265 预测未产出**（今晚 10-06 开奖期）
- 增量训练报错：`特征契约严重不一致: 期望 186 列, 缺失 89 列 (48% > 20%)`
- 预测报错：`The truth value of a Series is ambiguous`（pandas 布尔歧义）

### 根因链（file:line 实证）
1. R8 遗漏池（15 列 `{pos}_omission_{cur,mean100,max100}`，契约外 ride-along）于 10-05 落地
2. **根因 A（版本登记污染）**：`auto_scheduler_v8.py:3200` 保存特征版本时，`feature_cols` 变量已含 R8 列 → 新版本 `v20261006_002113_f671e9b0`（00:21:13 生成）登记 **186 列**（旧版本 171 正确）
3. **根因 B（追加时序）**：契约锁检查点 `engineer.py:2580` 在 R8 追加点（:2745）**之前**执行 → 锁定期内 R8 列必然不存在
4. 增量训练（00:22）加载 186 版本 → 「契约列缺失 15 列(wan_omission_*)」→ **fallback RFE 现场选择**（`engineer.py:2628-2631`，2567 行注释自证这是已知故障模式复发）→ 1671→152 选出新列名 → 列名大换血 → `_ensure_feature_consistency` 缺失 89 列 → 拒绝
5. 后续佐证/预测链在分叉的模型/特征状态上连环崩溃

### 修复（双修 + 单一真源）
| 文件 | 改动 |
|---|---|
| `src/core/features/engineer.py` | 新增单一真源 `is_omission_ridealong_col()` + `purge_ridealong_from_contract()`（:906-935 区）；契约锁分支加载 `_cc` 后**防御性净化**（旧 186 污染版本就地自愈，无需重训） |
| `src/app/auto_scheduler_v8.py` | 版本登记前净化（:3200 区）——`feature_cols` 剔除 R8 列后只登记契约 171（断根） |
| `tests/unit/test_feature_contract_ridealong_purge.py` | 回归锁 4 条：识别完整性（5×3 结构推导）/ 误判防护 / teeth+幂等 / **事故版本净化恰回 171** |

### 验证（端到端复现 `scripts/repro_incremental_fix.py`）
模拟增量训练场景（最近 400 期短窗 + 被污染 186 版本 + `honor_contract=True`）：
- ✅ 防御净化 WARNING 出现（15 列剔除）
- ✅ 「重建特征集锁定为契约 171 列」确定性锁定，**跳过 RFE**（不再 fallback）
- ✅ 输出 186 列（171 契约 + 15 R8 追加），与版本对比**缺失 0**
- ✅ 35 项相关回归 passed · ruff 新代码 0 错误（存量 14 条为既有债）· `pre_deploy_smoke.py` exit 0

**今晚 22:00 生效后增量训练/预测链应恢复；pandas ambiguous 判定为分叉状态衍生（时序在增量失败之后），若复跑仍现再独立立案。**

## 二、客户拍板落地：自学习学「近期变化形态」

客户方向：**学近期数据的变化形态/模式、变化值的位数范围特征，应用面向近期；长期频率均匀性已证明准 i.i.d.，不在那里消耗学习容量。**

### 落地 1：Δ-head 影子正式启用（此前从没运行过一次）
- `config/scheduler_config_v8.json` `orientation_head.enabled: false→true`
- ⚠️ **接线熔断**：启用时发现 `apply_weight=0.1 > 0` 会令今晚起 `apply_correction` 真实修改生产 fused_probs（`auto_scheduler_v8.py:5640` 门）——**已置 0 熔断**，纯影子学习（`is_enabled()=True, get_apply_weight()=0.0` 双重验证）
- Δ-head 的 120 维特征（5 位置 × 8 窗口 [10..500] × share/z/top2_hot）正是"近期结构"学习器；60 期影子数据积累后，以同窗对称对照评估，是否接线由客户拍板

### 落地 2：变化形态观察族 `delta_pattern_short`（第 14 类，客户点名"变化值位域特征"）
新模块 `src/core/analysis/delta_pattern.py`：
- 变化幅度（|d| 均值）、微变率(|d|≤1)、跳变率(|d|≥4)、同数字复读率(d=0)、**位域粘滞率**（变化前后同属 [0-4]/[5-9] 域的转移占比）
- **零假设基准解析冻结**（i.i.d. 均匀两位独立）：E|d|=3.30、P(micro)=0.28、P(jump)=0.42、P(same digit)=0.10、P(same band)=0.50——全部读数与期望+z 同报，防"拍脑袋阈值"复发（对照变点 continue 0.12 阈值 34.8% 误报事故）
- 接线：真源 `self_learning.py:211` 注册 + 生成方法（REGULAR 纯描述、永不 auto_apply）+ 观察台账
- 回归锁 `tests/unit/test_delta_pattern_observer.py` 6 条：结构完整 / **蒙特卡洛实证零假设基准**（200×220 纯随机序列）/ fail-open / 真实历史可读 / 真源注册 / 建议纯描述断言

### 首期真实读数（2026264，wan@30期窗）
| 读数 | 实测 | i.i.d. 期望 | z |
|---|---|---|---|
| 变化幅度均值 | 3.600 | 3.30 | +0.95 |
| 微变率 | 0.333 | 0.28 | +0.65 |
| 跳变率 | 0.433 | 0.42 | +0.15 |
| 同数字复读率 | 0.000 | 0.10 | −1.83 |
| 位域粘滞率 | 0.433 | 0.50 | −0.73 |

全部在零假设噪声带内（|z|<2）——诚实读数：近期变化形态当前与随机不可区分，观察台账将持续积累。

## 三、验证总表
| 项 | 结果 |
|---|---|
| 编译 | engineer.py / auto_scheduler_v8.py / delta_pattern.py / self_learning.py COMPILE_OK |
| ruff | 新代码 0 错误（存量 14 条既有债，DEBT 白名单） |
| 相关回归 | 35 + 6 passed |
| pre_deploy_smoke | exit 0 |
| 端到端复现 | 5/5 PASS（修复前该场景必然缺 89 列崩溃） |
| Δ-head | is_enabled=True + apply_weight=0（纯影子熔断） |
