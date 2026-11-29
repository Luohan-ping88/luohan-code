# 落地报告：特征工程「输入指纹」统计（降本前置）

> 执行：2026-10-20 09:50–10:05 · 授权：客户「做」（承接建议 ⑥ 的下一步）
> 前置闸门：workflow 23/23 completed ✅ / 无 pipeline 进程 ✅ / 距 21:55·23:01 缓冲充足 ✅
> 分支 `fix/dtz-stage1-nonhotpath`（实测）/ remote 恒空 / **未 push**

---

## 1. 为什么需要它

`cycle_cost_audit.py` 已测出：顶层特征工程 **20 次/期、单次 ~827s、合计 16550s = 70.6% wall**，推理只占 0.6%。
但「可以省多少」取决于一个未知量：**同一份输入被算了几遍**。日志原先只有 duration，没有输入标识 ⇒ 无法回答。

本轮补两件事：① 插桩（打印输入指纹）② 离线统计脚本。**今晚之后就有第一份真实数据。**

---

## 2. 已有证据：任务级归因（不依赖指纹，立即可用）

从 2026-10-20 那轮日志提取「任务 → 特征工程耗时」：

| 任务 | 次数 | 合计 | 占比 wall |
|---|---|---|---|
| **deep_strategy_optimization** | **6** | **4938.5s** | **21.1%** |
| evaluation | 2 | 1711.1s | 7.3% |
| prediction_preview | 2 | 1656.2s | 7.1% |
| third_prediction_verification | 2 | 1652.4s | 7.0% |
| first_prediction_verification | 2 | 1649.9s | 7.0% |
| training | 2 | 1646.7s | 7.0% |
| second_prediction_verification | 2 | 1639.9s | 7.0% |
| direction_admission_shadow | 1 | 826.6s | 3.5% |
| optimization | 1 | 824.5s | 3.5% |

**单次耗时高度一致（819–886s）** ⇒ 每次都是从零算全量特征矩阵，没有跨调用复用。

### 可主张的收益区间（尚待指纹验证输入是否相同）

| 复用范围 | 前提 | 可省 | 占 wall |
|---|---|---|---|
| **任务内去重**（deep_strategy_optimization 6→1，其余 2→1） | 同一任务内 6 次/2 次调用的输入相同 | ≈ **9065s** | **≈38.7%** |
| 全量去重（20→1） | 跨任务输入也相同（风险高：不同任务数据切片可能不同） | ≈ 15722s | ≈67% |

> 保守起见：**先只推「任务内去重」**（38.7%），因为同一任务内的调用通常共用同一份数据切片；跨任务合并需逐任务核对切片语义。

---

## 3. 插桩（`src/core/features/engineer.py`，+31/−0）

在 `extract_all_features` 入口打印一行：

```
[FE-FP] f5b59ed6ecad rows=220 last=2026219 draw=7-7-3-6-8 top=None method=rfe contract=0
```

指纹 = `行数 | 末行期号 | 末行开奖 | select_top | 选列方法 | 契约开关` 的 md5 前 12 位。

设计要点：
- **数据是追加式时间序列** ⇒ 末行相同即前缀相同，足以判定「是否同一份输入」
- 参数（`select_top` / `method` / `honor_contract`）一并入键，避免把「同数据不同参数」误判为可复用
- 纯只读日志，失败只 `logger.debug`，**绝不影响特征计算**
- 量级：229 行/期 × ~110B ≈ 25KB，相对 18MB 主链日志可忽略

### 等价性证明（改了特征工程主文件，必须做）

用备份（`backups/20261020_095019_engineer.py`，同目录同深度）与生产文件，喂同一份 260 行合成数据：

```
shape (260, 1688) (260, 1688)
cols_equal True  n_cols=1688  maxdiff=0.000e+00
EQUIV_RESULT = PASS 逐列逐值一致（零行为变更）
```

**1688 列逐列逐值完全一致。** 另用 220 行小样本实跑，确认插桩行真的打印（见 §3 示例输出）。

---

## 4. 统计脚本（`scripts/feature_input_fingerprint.py`，只读）

把 `[FE-FP]` 与随后的 `[OPERATION_SUCCESS] FEATURE_ENGINEERING | duration=` **顺序配对**，输出：

- 每次调用的（任务, 指纹, 输入元数据, 耗时）
- 按指纹分组：次数 / 总秒 / 单次 / **可省 = (次数−1)×单次**
- 按任务分组：调用次数 / 唯一指纹数 / **任务内重复 = 调用次数 − 唯一指纹数**
- 校验：`orphans`（指纹没等到 duration）、`dangling`（末尾未配对）

### ⛔ 关键防错：旧日志必须拒绝给结论

第一版脚本对没有 `[FE-FP]` 行的旧日志用 `"unknown"` 占位，结果 **20 次被误并成 1 个"指纹"，算出「可省 15722s / 95%」** —— 纯属假结论。

已修：无真实指纹的打点**不参与去重**，若全部无指纹则直接 `exit 3` 并明确提示：

```
[FEFP] 该日志无有效 [FE-FP] 指纹 —— 插桩于 2026-10-20 加入，需等下一轮主链（23:01 起）产出后再跑。
（本日志有 20 条特征工程打点，但均无指纹行，**不得**用占位指纹推算可省时长）
exit=3
```

这条已写进回归锁 `c1b` / `c1c`（含「拒绝时不得产出 JSON」）。

---

## 5. 三件套验证

| 项 | 结果 |
|---|---|
| `py_compile` | `engineer.py` / `feature_input_fingerprint.py` OK |
| `ruff` 与备份基线**逐码对比** | `engineer.py` 改前 **9 errors** → 改后 **9 errors**（零新增，均历史项）；新脚本 All passed |
| **特征输出等价性** | **PASS 1688 列 maxdiff=0** |
| 插桩生效验证 | 实跑 220 行 ⇒ 日志出现 `[FE-FP] f5b59ed6ecad rows=220 …` |
| 定向测试 | `test_feature_fingerprint.py` **7 passed** |
| 关联回归 | `-k "feature or fingerprint or cost or predictor"` **199 passed / 1 skipped** |
| 生产健康 | `pre_deploy_smoke.py` **SMOKE_EXIT=0** |
| 环境收尾 | 无审计锁、无 pipeline、临时等价副本已删 ✅ |

### 新增回归锁（`tests/unit/test_feature_fingerprint.py`）

| 编号 | 冻结内容 |
|---|---|
| c1 | 只有真实指纹参与去重；计数/汇总正确 |
| c1b | 无指纹的旧日志 ⇒ `summarize` 返回 `None`（**防止误并成 1 个指纹**） |
| c1c | 无指纹时 `main` 返回 **3**，且**不产出 JSON**（防下游误用） |
| c2 | `[FE-FP]` 与 duration 顺序配对正确 |
| c3 | 可省 = Σ(重复次数−1)×单次 |
| c4 | 任务归因（任务内重复 = 次数 − 唯一指纹） |
| c5 | JSON 结构完整 + `unfingerprinted_calls` 字段存在 |

---

## 6. 交付物

```
src/core/features/engineer.py                      （+[FE-FP] 插桩，+31/−0）
scripts/feature_input_fingerprint.py               （新，只读统计）
tests/unit/test_feature_fingerprint.py             （新，7 passed）
deliverables/engineering-assurance/impl-feature-fingerprint-2026-10-20.md（本报告）
```

备份：`backups/20261020_095019_engineer.py`
改 `.py` 默认 **今晚 23:01 生效**。

---

## 7. 下轮必查（拿到首份真实指纹后）

1. 跑 `feature_input_fingerprint.py`，看 `unique_fingerprints` 与 `saveable_ratio`：
   - 预期：`deep_strategy_optimization` 的 6 次指纹**相同** ⇒ 任务内去重成立
   - 若指纹不同（如不同窗口切片），则收益只在任务内部分成立，需按指纹逐组核对
2. 核对 `orphans / dangling` 是否为 0（配对完整性）。
3. **不要直接改缓存**：先出「可省比例」报告，再由客户拍板是否做任务内特征复用。
   复用实现须满足：同一任务内以指纹为键复用、跨任务默认**不**复用（切片语义未核对）。
4. 若确认任务内去重可行，再评估「跨任务复用」——那一层要逐任务核对数据切片，风险更高。
