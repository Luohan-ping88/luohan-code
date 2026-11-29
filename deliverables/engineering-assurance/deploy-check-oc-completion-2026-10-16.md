# OC apply 闭环「做完善」交付报告（W1/W2/W3/W4）

**日期**：2026-10-16 ｜ **基线**：`d89b9a3`（ADR-05 守卫纵深加固，未 push）
**范围**：执行上一份交付报告 §9「待完善/已知局限」所列 W1（可审计留存）/ W2（门二覆盖面·NO_DATA 语义）/ W3（门二 MDE 设计锚接线）/ W4（门一乐观下界评估）
**上游设计**：`deliverables/engineering-assurance/adr-06-oc-completion-2026-10-16.md`（Archi，Proposed）
**状态**：**已落地并验证通过；未提交**（见 §10）。**生产零影响、零行为变更、零写回。**

---

## 0. 一句话结论

四项完善全部落地，**分类逐值不变**（5 执行器仍全 `INCONCLUSIVE_LOW_POWER`）、**放行面不变**（`double_gate_passed`/`applied`/台账存在性逐值相等）、巡检 `rc=0` 且端到端 **2.63–2.73 s**（快于改动前基线）。
W3 的关键发现是**诚实的负面结论**：离散支撑功率搜索得到的锚与闭式**几乎同源**（比值 1.023，逐点 k 均值 2.788 vs 解析常数 2.80），即**闭式并未如设计叙事暗示的那样显著偏乐观**；「只收紧」在量级上近乎 no-op（实测收紧 ≤2.3%）。

---

## 1. 变更集（9 个路径 + 1 个离线构建物）

| # | 路径 | 类型 | 内容 |
|---|---|---|---|
| 1 | `src/core/observability/oc_control.py` | M | W2 状态透传 + W3 锚（`_load_gate2_mde_table`/`_interp_mde_sigma1`/`_gate2_mde_anchor`，`gate2_mde=max(闭式,锚)`）+ W4 标注 |
| 2 | `src/core/observability/oc_effect_data.py` | M | W2 `Gate2Status` 四态 + `_NO_WEIGHT_CANDIDATE`/`_NOT_WIRED_CANDIDATE` + `_cand_weights_with_status()` |
| 3 | `src/core/observability/__init__.py` | M | 导出 `Gate2Status` |
| 4 | `scripts/run_oc_apply.py` | M | W1 `HISTORY_REL`/`_history_record()`/`_utc_iso()` + 追加式历史 + 透传 `gate2_status` |
| 5 | `scripts/build_gate2_mde_calibration.py` | **新** | W3 离线校准表生成器（同源 `adjudicate` 离散功率搜索） |
| 6 | `tests/unit/test_oc_gate2_mde_anchor.py` | **新** | W3 锁 10 条 |
| 7 | `tests/unit/test_oc_gate2_applicability.py` | **新** | W2 锁 12 条 |
| 8 | `tests/unit/test_oc_apply_history.py` | **新** | W1 锁 5 条 |
| 9 | `tests/unit/test_oc_gate_regression_locks.py` | M | W4 锁 2 条 |
| — | `logs/oc_apply_cheap/gate2_mde_calibration.json` | 构建物 | 离线表（`logs/` 在 `.gitignore` 内，**不入 git**） |

---

## 2. W1 — 可审计留存

**问题（实证）**：`oc_apply_bus.jsonl`（`OcBus(mode="w")`）+ `oc_apply_report.json`（`write_text`）每轮**覆盖写**，跨轮比对只能靠人工 `cp` 快照（自动化记忆在册的绕过手法；上一份报告 §103 亲证「上一轮原始 JSON 已被覆盖」）。

**方案**：**追加式紧凑历史**（否决时间戳分文件 —— 破坏固定路径且无回收）
- 新增 `--out/oc_apply_report_history.jsonl`，每轮**恰好一行**：`schema_version` / `run_id` / `ts_iso` / `rc` / `provider` / `apply_enabled` / `n_actuators` / `n_passed` / `applied_count` / `per_actuator{overall, gate2_status, gate1_mde, gate2_mde, gate2_mde_basis, n_nonzero, admission_verdict, blocked_by}`。
- 跨轮 diff 退化为 `tail -2`，**彻底消灭「先 cp 快照再跑」人工补丁**。
- 与台账**解耦**：写历史不触及 `logs/oc_promotion_ledger.jsonl`，不影响 `applied_count` 判据。
- 全部路径派生自 `--out`（不内联绝对/生产路径 ⇒ 测试不踩 O-8 哨兵）。
- 写失败 ⇒ stderr 留痕 + **rc=3**（与既有「巡检产物落盘失败」同码，**未新增退出码**）。

**验证**：连跑 3 次 ⇒ 3 行，`run_id` 互异，末两行逐值一致（无变化轮）；写失败注入 ⇒ `rc=3` + stderr 含 `历史留存`。

---

## 3. W2 — 门二覆盖面 / NO_DATA 语义

**关键更正（推翻原假设）**：不成立「3 个执行器都不存在权重候选」。实测**三分**：

| 执行器 | 候选形态 | 判定 |
|---|---|---|
| `regret` / `ensemble_weights` | 6 模型权重向量（绝对档） | `wired` |
| `experience_replay` | `decisions[]` 权重**增量**（可物化） | `not_wired`（本路径未接线） |
| `regime` | `candidate_top8` **集合覆盖**（非权重向量） | `not_applicable_no_weight_candidate` |
| `orientation_head` | 逐位 Δ 修正 `p∝p_base·exp(w·Δ)`（非权重向量） | 同上 |

**方案**：引入只读**覆盖度四态**标注，**不造代理**（把 top-8 集合塞进权重融合＝捏造被检验对象，违反 `pairs`/`paired_diffs` 同 top-8 对齐铁律 ⇒ 明令禁止）；**未扩 `_WEIGHT_FILES`**（扩面须另立项 + 预注册）；**未改 `_classify` 的 NO_DATA 语义**。
`gate2_status` **从不参与任何布尔判断**（独立验证逐行确证：仅出现于形参透传 + detail 记录）⇒ 结构上不可能升格放行。

**接线 `experience_replay` 的决定**：**本批不接**。理由：① 独立可证 —— 门一 `pairs` 5 执行器共享且 `gate1_mde(0.125)≫SEA(0.02)` ⇒ `c1` 恒 `INCONCLUSIVE` ⇒ 接线**不改变任何分类/放行**，价值纯为标签；② 代价真实 —— 物化器在 `enhanced_predictor`（实测导入 **1.85 s**），把重模型栈拉进只读巡检；③ 零成本替代 —— `not_wired` 状态比 `ok` **更**informative。缺口已在 ADR-06 §2/§8 记录，接线属后续可选立项。

---

## 4. W3 — 门二 MDE 设计锚（本项为成本重灾区）

**双重否决（实测）**：
1. `calibrate_gate_null`（`noninferiority_gate.py:233`）**不可直接用**：高斯合成（无离散支撑/零占比）；且其内部 `adjudicate` 对 `n<N_MIN(50)` 强制 `insufficient_sample` ⇒ 若按 `n_nonzero`（20）传则**每 trial 恒 BELOW_GATE、power≡0**。
2. 运行时功率搜索**超预算**：实测 `adjudicate` 单次 2.58 ms（n_total=300, n_perm=200）⇒ `power(δ)` 单点 **0.528 s**（n_trials=200）⇒ 完整 12 迭代二分 **6.09 s**；07:10 巡检基线仅 4.4 s ⇒ **不可现场搜索**。

**方案（ADR-06 选项 A）**：**离线预表 + 运行时 O(1) 插值**
- 生成器 `scripts/build_gate2_mde_calibration.py`：**离散支撑 {−1,0,+1} + 零占比**合成全向量（长度 `n_total`，其中 `m` 个 ±1）⇒ 复用**门二同一统计量** `adjudicate` ⇒ 二分至 `power=0.80`。参数 `n_trials=300 / iters=8 / n_perm=200 / seed=20261016`，离线耗时 **80.6 s**，二次运行**逐值一致**。
- 表 `logs/oc_apply_cheap/gate2_mde_calibration.json`（1351 B，14 点）。
- 运行时 `_gate2_mde_anchor`：按 `n_nonzero` 插值 `k=δ*·√m` 并乘经验 σ ⇒ **ms 级、零拟合、无泄漏**。
- 包络：`gate2_mde = max(闭式, 锚)`（**构造性只收紧**）；**锚不可用 ⇒ `gate2_mde=None`（fail-closed）**，**绝不退回乐观闭式**。

**三条关键实证**：
1. **同源自洽**：逐点 `k = δ*·√m` ∈ **[2.57, 2.91]，均值 2.788**，与解析常数 `z_{α/2}+z_{1-β}=2.80` 几乎重合 ⇒ 离线表口径与 α=0.05/power=0.80 自洽。
2. **n_total 不变性**：`m=20` 下 δ*(n_total=300)=0.6406 vs δ*(60)=0.6211，**相对差 3.05 %** ⇒ 稀释因子与 √n_total 相消 ⇒ **1-D 表（仅按 m 索引）成立**。
3. **锚 ≈ 闭式**：实测 `锚/闭式 = 1.0233`（`0.63741` vs `0.62296`）⇒ **「只收紧」量级上 ≤2.3%，近乎 no-op**。这是诚实的负面结论：**闭式并未显著偏乐观**。

**两处自主加固（不在 ADR 中）**：
- **k 空间插值 + 渐近外推**：初版对超出表上界的 `m` 做端点硬 clamp（`m=20000` 会得到 δ*=0.16 而非 ≈0.02）⇒ 会让大样本被**虚假判为功效不足**。改为 `δ*=k_last/√m`；独立验证：`δ*(100000)=0.008772`，衰减比 `18.257 == √(100000/300)` ✓。
- **`_GATE2_MDE_MIN_NONZERO = 8`**：`m=5` 时双侧符号翻转置换分辨率下限 `2/2^m=0.0625 > α=0.05` ⇒ 门二**结构性不可达**（实测 δ=1.0、n_trials=1000 时 power 仅 0.189）⇒ 表内该点 δ*=1.0 系二分**退化值，不得采信**，一律 fail-closed。

---

## 5. W4 — 门一乐观下界（**方向纠正** + 守恒锁）

**方向勘误（重要）**：此前报告称门一闭式为「乐观下界 ⇒ 只会更保守」——**方向说反了**。闭式 `2.80·√(p0(1-p0)/n_flagged)` 未计 FDR/置换代价 ⇒ **偏小** ⇒ `power_sufficient:=MDE≤SEA` **更易为真** ⇒ 分类更易落到 `NO_ACTIONABLE_EDGE` ⇒ 这是**反保守**方向。现网因 `MDE(0.125)≫SEA(0.02)` 安全，但 `MDE≈SEA` 邻域存在把 INCONCLUSIVE 错判成 NO_ACTIONABLE 的风险。

**决策**：**本次仅标注 + 守恒锁，数值不改**（端到端门一功率搜索成本分钟级 + 需新写合成管道 + 受 ADR-04 预注册约束 ⇒ **另立专项**）
- 新增只读标注 `power.gate1_mde_basis="optimistic_lower_bound"`（数值逐值不变）。
- 守恒锁：`overall==NO_ACTIONABLE_EDGE` **必须**门一与门二同判 ⇒ 门一乐观闭式**不得单独**支撑。**现网零行为变化**（门二 MDE 0.637≫SEA ⇒ 门二恒 INCONCLUSIVE）。
- `_MDE_SOURCE_GATE1` 文本补入方向纠正，防报告再次把风险方向说反。

---

## 6. 验证证据

| 腿 | 命令 | 结果 |
|---|---|---|
| 编译 | `py_compile`（9 文件） | **OK** |
| 定向测试 | 6 个 OC 测试文件 | **93 passed**（基线 61 → +32 新锁） |
| 更广回归 | `tests/unit -k "oc or observability or signal_gate or admission or noninferior or gate or replay or regime"` | **320 passed**，0 failed（含 `test_oc_power_calibration.py` 直接 import `_Z_POWER_080`） |
| 部署前冒烟 | `scripts/pre_deploy_smoke.py` | **exit 0**（⑥ OC 双门离线不变量 ✓） |
| 端到端巡检 | `run_oc_apply.py --provider file --out logs/oc_apply_cheap` | **rc=0**、`双门通过数 0`、`实际写回(台账) 0`、台账**未创建** |
| 端到端耗时 | `date +%s%N` 前后差 | **2632 / 2596 / 2733 ms**（快于改动前 4.446 s 基线） |
| O-8 哨兵 | pytest 会话级 | **硬失败项 0** |
| 独立证伪 | 第三方 fresh-eyes 复核 P1–P5 | **全部支持，零反例**（含渐近外推、fail-closed 六路径、四态不升格、W1 解耦、零 `monitor.*`） |

---

## 7. 与 ADR-06 的偏差（3 处，均为**收紧/降险**方向）

| # | ADR-06 要求 | 实际 | 理由 |
|---|---|---|---|
| 1 | §7.1 把 `run_id`/`generated_at` **注入 report 体** | **未注入**，仅落在历史行 | report 是 `{actuator: decision}` 字典，注入键会产生**伪执行器条目**并破坏既有消费者（cron/自动化按固定形状读） |
| 2 | §7.1 另加 `.prev.json`/`.prev.jsonl` 全量快照 | **未加** | 历史行已含 `per_actuator` 全字段（可 `tail -2` 直比），额外快照只增产物；**产物数最小化**优先 |
| 3 | §7.1 历史按大小滚动（`_HISTORY_MAX_BYTES`） | **未加** | 实测历史行 ≈1.84 KB/轮 ⇒ **≈0.67 MB/年**，滚动属过度设计；已记为已知局限 |

**另**：ADR 未覆盖的 `m≥8` 下限与 k 空间渐近外推，由本批自主加固（见 §4）。

---

## 8. 已知局限 / 未覆盖（如实）

1. **W3 收紧量级 ≤2.3%**：命题「恒 ≥ 闭式」成立，但"收紧"数值上近乎 no-op —— 闭式并未显著偏乐观。是否仍值得保留锚，建议按「口径可审计」而非「数值收益」判断。
2. **`table=` 直注入绕过版本校验**：`_gate2_mde_anchor(table=...)` 不校验 `approach_version`（校验仅在 `_load_gate2_mde_table` 内）。生产路径走 loader 故无实害，属纵深防御缺环（单测正是用注入）。
3. **离线表未独立复验逐值可复现**：独立验证者按只读约束未重跑生成器（~80 s）；生成器自检两次逐值一致，但非第三方独立复现。
4. **`--provider prod`（重活门二）未测**：源码标注 >15 min，超本次预算 ⇒ `paired_diffs_full` 路径下 W2 状态写入未端到端复核。
5. **表为 gitignore 构建物**：`logs/` 不在版本控制 ⇒ 表缺失时 W3 走 fail-closed（安全，但门二 MDE 会变 `None`）。重建命令：`venv/Scripts/python.exe scripts/build_gate2_mde_calibration.py`。
6. **`experience_replay` 门二覆盖缺口保留**（`not_wired`），见 §3。

---

## 9. ⚠ O-78 工作树漂移（**预先存在，非本批造成**）

`scripts/_recheck_worktree_drift.py --launch "2026-10-15 22:00"`：

```
已跟踪改动文件 : 144（其中 .py 114，生产路径 .py 60）
未跟踪文件     : 17
未提交 diff 规模: +15324 / -5007 行
启动前已改动   : 57 个生产 .py（这批改动已被本轮加载）
⚠ 已进入生产   : 是（未提交代码已被本轮加载）
判定           : ❌ 漂移
```

**性质**：抽样 diff 显示是**全仓范围剥离 `# noqa: F401 / E402` 注释标记**（如 `signal_gate.py:27`、`enhanced_predictor.py:104`、`maintain_compress_logs.py:7`），每个文件仅 1 行。这会**重新启用**原本被压制的 lint 告警 —— 属语义变更，应由人工审阅。
**与本批无关**：本批 5 个改动文件的 diff 中 `noqa` 出现次数 = **0**；本批最新改动时刻 2026-10-16 11:04（主链 10-15 22:00 之后，**未进生产**）。
**处置**：按红线 **只检测、不自动提交**。建议人工确认后**恢复这批 noqa 标记**或明确接受。
**另**：`pl5_guard.py`(PID 9988, 起于 10-14 12:34) 与 `pl5_keepalive.py`(PID 4848, 起于 10-08 14:18) 常驻；当前**无主链进程**（日循环 22:00 起、已结束）。

---

## 10. 提议的原子提交（**待授权 —— 本批未提交**）

```bash
git add src/core/observability/oc_control.py \
        src/core/observability/oc_effect_data.py \
        src/core/observability/__init__.py \
        scripts/run_oc_apply.py \
        scripts/build_gate2_mde_calibration.py \
        tests/unit/test_oc_gate2_mde_anchor.py \
        tests/unit/test_oc_gate2_applicability.py \
        tests/unit/test_oc_apply_history.py \
        tests/unit/test_oc_gate_regression_locks.py \
        deliverables/engineering-assurance/adr-06-oc-completion-2026-10-16.md
# 建议 message：feat(oc): W1 历史留存 + W2 覆盖度四态 + W3 门二 MDE 设计锚 + W4 门一方向纠正
```

**红线遵守**：**不自动提交工作树**（§9 漂移留给人工）；**不 push**；`git add` 仅限上述 10 个显式路径（不含漂移文件）。

---

## 11. 上线与观察点

- 改动仅 `.py` + 构建物 ⇒ **默认下一周期 22:00 新进程加载**；`pre_deploy_smoke` 已 exit 0。
- 次轮 07:10 巡检预期：`rc=0`、`双门通过数 0`、`实际写回 0`、台账未创建（**不变**）；
  **新增正向证据**：`oc_apply_report_history.jsonl` 行数 +1，末两行可直比；report/bus 出现 `gate2_status` 与 `gate2_mde_basis`。
- 告警口径不变：仍只判 `rc != 0`；`rc=2` 立即 SEV1（零写回违约）；`rc=3` 查产物落盘；`rc=0` 但 `gate2_mde_basis=="fail_closed_no_anchor"` ⇒ **P2 观察项**（校准表缺失，重建见 §8.5）。
- **建议后续**（不在本批）：① 人工处置 §9 漂移；② `--provider prod` 复核；③ `experience_replay` 接线立项；④ 门一端到端功率搜索专项；⑤ 07:10 自动化改为读 `history.jsonl`（`tail -2`）以删除 `cp` 快照补丁。
