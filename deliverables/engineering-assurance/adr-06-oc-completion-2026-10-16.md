# ADR-06：OC apply 闭环「做完善」— 审计留存 / 门二覆盖面与 NO_DATA 语义 / 门二 MDE 设计锚接线（+ 门一乐观下界评估）

**状态：** Proposed
**日期：** 2026-10-16
**作者：** Archi（系统架构师）
**协作约束并入：** Tessa（测试专家）4 条硬约束 · Rex（SRE）成本硬约束
**范围：** 只读分析 + 设计（**不改生产行为**）。落地由主理人执行。
**依据：** `d89b9a3`（ADR-05）· 上一份报告 §9 W1/W2/W3(+W4) · 设计真源 `design-oc-dual-gate-full-interception-2026-10-14.md §5.4` · 测试锁 `tests/unit/{test_observability_center,test_oc_guard_hardening,test_oc_power_calibration}.py`

---

## 0. 事实基线（本轮实测复核，file:line）

| # | 事实 | 证据 |
|---|------|------|
| 1 | 产物每轮**覆盖写**：bus `mode="w"` 截断 + report 覆盖 | `scripts/run_oc_apply.py:124`、`:188-191`；`oc_bus.py:30-38` |
| 2 | 零写回纪律**只盯台账** | `run_oc_apply.py:61` `LEDGER_REL`；`:64-89` |
| 3 | 门二廉价候选权重仅登记 2/5 | `oc_effect_data.py:81-84` `_WEIGHT_FILES={ensemble_weights,regret}` |
| 4 | 门二 MDE 闭式、自标「待接线」 | `oc_control.py:183-198`、`:165-169` |
| 5 | 门一 MDE 闭式、自标「乐观下界」 | `oc_control.py:172-180`、`:161-164` |
| 6 | `calibrate_gate_null`：**高斯**合成 + 内部调 `adjudicate`；默认 `n=200`、`n_perm=200` | `noninferiority_gate.py:233-385`（`:278` 高斯）、`:90,:238` |
| 7 | `adjudicate`：`n<50 或 n_perm<200 ⇒ insufficient_sample 强制 BELOW_GATE` | `admission_gate.py:136`、`:164`；默认 `n_perm=N_PERM_RUN=2000` `:132` |
| 8 | 门一 `pairs` **5 执行器共享** | `oc_effect_data.py:102-108` |
| 9 | 现网门一 `mde=0.1252 > SEA=0.02` ⇒ c1 恒 `INCONCLUSIVE`；overall 需 c1∧c2 同判 NO_ACTIONABLE | 实测 `_classify("BELOW_GATE",0.1252,0.02)`；`oc_control.py:285-288` |
| 10 | SEA 单一真源（5 执行器=0.02，客户预注册）| `constants.py:140-151` |
| 11 | **experience_replay 候选 = 权重增量形态** | `logs/experience_replay_policy.json` `decisions[].weight_adjust`；生产物化 `enhanced_predictor.py:870` `_apply_replay_weight_decisions` |
| 12 | **regime 候选 = top-8 集合覆盖**，当前休眠无候选 | `regime_exploiter.py:85-112`；state `{active:false,candidates:[]}` |
| 13 | **orientation_head 候选 = 逐位 Δ 修正**，影子/关闭 | `orientation_head.py:623-743`、`:113` `enabled:false` |
| 14 | `n_nonzero` 由非零差值计数（闭式函数产出）| `oc_control.py:189-191` |

**口径勘误（影响 W4 方向）**：报告称门一闭式「乐观下界 ⇒ 只会更保守」。**须纠正**：闭式**偏小**（未计 FDR/置换代价 ⇒ 真实 MDE 更大）⇒ `power_sufficient := MDE ≤ SEA` **更易为真** ⇒ 分类**更易**落 `NO_ACTIONABLE_EDGE`，是**反保守方向**。现网因 MDE≫SEA 安全；`MDE≈SEA` 邻域有误判风险（见 §4）。

---

## 1. W1 — 可审计留存（仅 `scripts/run_oc_apply.py`；**不动 `OcBus(mode="w")`**）

### 上下文与决策
`run_oc_apply.py:124`（`OcBus(..., mode="w")` 截断）+ `:188-191`（report 覆盖）⇒ 跨轮比对须手工 `cp`。
**采纳 Rex 方案**：**Opt3 追加 `oc_apply_history.jsonl`（紧凑行）为主 + Opt1 `.prev.json` 全量快照（纳入）**；
**否决 Opt2**（时间戳分文件：破坏固定路径、无回收、踩 `--out` 派生约定）。
**轮转/history 一律在脚本层** ⇒ `OcBus` 类本体零改动（`test_bus_mode_w_truncates` `test_observability_center.py:50-54` 与 `test_oc_guard_hardening.py:257` `probe.OcBus` 依赖保持）。

### 常量（`scripts/run_oc_apply.py` 模块级，全部派生自 `--out`）
```python
HISTORY_REL       = Path("oc_apply_history.jsonl")        # 追加式紧凑行
PREV_REPORT_REL   = Path("oc_apply_report.prev.json")     # 上一轮 report 全量快照
PREV_BUS_REL      = Path("oc_apply_bus.prev.jsonl")       # 上一轮 bus 全量快照
_HISTORY_SCHEMA_VERSION = 1
_HISTORY_MAX_BYTES      = 1_000_000                        # 超限 gzip 轮转
_HISTORY_KEEP_ARCHIVES  = 6
```
> `.prev` 取舍：**纳入**——成本极低（一次 `shutil.copy2`，report ≤ 几 KB），提供"上一轮全量深 diff"能力，弥补 history 紧凑行信息损失；bus `.prev` 同为 best-effort（`is_file()` 守卫）。全部路径 = `out / REL`（`out` 见 `:121`），**不内联任何绝对/生产路径**。

### 函数签名
```python
def _archive_previous(out: Path) -> list[str]:        # best-effort；逐项 is_file() 守卫；返回留痕信息
def _roll_history_if_needed(out: Path) -> None:       # size > _HISTORY_MAX_BYTES ⇒ gzip 归档到 out/oc_apply_history.<run_id>.jsonl.gz，保留最近 _HISTORY_KEEP_ARCHIVES 份
def _append_history(out: Path, rec: dict) -> None:    # append 一行 JSON
def _history_record(run_id: str, rc: int, apply_decisions: dict, *,
                    provider: str, apply_enabled: bool) -> dict   # 从 builder.gates["apply_decisions"] 投影紧凑行
```
`_history_record` 每执行器字段：`double_gate_passed / applied / blocked_by / overall / gate1_mde / gate2_mde / gate2_applicability(W2 新增) / n_nonzero / admission_verdict`；顶层 `schema_version / run_id / ts_iso / rc / provider / apply_enabled / n_actuators / n_passed / applied_count`。

### 插入位置与顺序（**归档必须先于覆盖写**）
- `:121` `out` 建好、`:124` `bus = OcBus(...)` **之前** → `_archive_previous(out)`（先抓上一轮 bus/report 快照，再让 `OcBus` 截断）。
- `:188-191` report 写完之后 → `_roll_history_if_needed(out)` + `_append_history(out, _history_record(...))`。
- report 体同时注入 `run_id`/`generated_at`（并入 `:188` 的 json），便于单快照自解释。

### rc 归属
`_archive_previous` / `_roll_history_if_needed` / `_append_history` 任一异常 ⇒ **stderr 留痕 + `rc = 3`**（对齐 F3「巡检产物落盘失败」语义，`run_oc_apply.py:180-194`）。**不改 0/2/3 契约本身**。
**硬约束**：归档/history **不得触及** `logs/oc_promotion_ledger.jsonl`（`:61` 零写回观测对象）——全部落在 `out/` 内，与 `LEDGER_REL` 不同路径。

### 兼容性 & 测试影响
- `test_bus_mode_w_truncates`（`:50-54`）：`OcBus` 未改 ⇒ 绿。
- `test_f3_report_write_failure_not_silent`（guard `:275-288`，report 占位成**目录**）：`_archive_previous` 对 report 做 `is_file()` 守卫 ⇒ 跳过复制；report `write_text` 仍败 ⇒ stderr 含 `oc_apply_report` + rc=3 ⇒ 绿。
- `test_f3_flush_failure_not_silent`（guard `:257` monkeypatch `probe.OcBus.flush`）：脚本仍 `bus = OcBus(...)` 真类 ⇒ 绿。
- report schema **只增键** ⇒ 旧消费者零破坏。

---

## 2. W2 — 门二覆盖面 / NO_DATA 语义（**仅 `oc_control._annotate_power` 层**）

### 约束（Tessa/Rex 硬约束，本设计直接满足）
- ❌ **不改 `_classify` 的 NO_DATA 语义**（锁 `test_observability_center.py:640` `_classify("NO_DATA",0.001,0.02)==INCONCLUSIVE_LOW_POWER`）⇒ `_classify` 与 `_CLASS_*` **零改动**。
- ❌ **不扩 `_WEIGHT_FILES`**、**不新增 provider 接口方法** ⇒ 避免与 `--provider prod` 重活耦合（Rex §5.4「须另立项」）。

### 决策：独立 **applicability 轴**（只读标注，不参与放行）
新增常量（`oc_control.py`，`_annotate_power` 上方）：
```python
_GATE2_AP_WIRED          = "wired"
_GATE2_AP_NOT_WIRED      = "not_wired"
_GATE2_AP_NOT_APPLICABLE = "not_applicable_no_weight_candidate"
# 结构性「无 6 模型权重候选」执行器（候选为 top8-set / Δ 修正）
_GATE2_NO_WEIGHT_CANDIDATE: dict[str, str] = {
    "regime": "candidate_top8 (trailing-R hot-digit set override); not a 6-model weight vector",
    "orientation_head": "shadow Δ-head p∝p_base·exp(w·Δ); shadow/disabled (apply_weight=0)",
}
```
判定函数（**不新增 provider 接口**，只读 `_WEIGHT_FILES` 的**键**）：
```python
def _gate2_applicability(actuator: str) -> str:
    from src.core.observability.oc_effect_data import FileBackedEffectDataProvider as _P
    if actuator in _P._WEIGHT_FILES:                 # 只读键，不扩展
        return _GATE2_AP_WIRED                        # regret / ensemble_weights
    if actuator in _GATE2_NO_WEIGHT_CANDIDATE:        # 结构性不适用
        return _GATE2_AP_NOT_APPLICABLE               # regime / orientation_head
    return _GATE2_AP_NOT_WIRED                        # experience_replay（有权重增量候选，但廉价门二未接线）
```
插入位置：`_annotate_power` 的 `detail["power"] = {...}`（`oc_control.py:316-329`）内加一行
`"gate2_applicability": _gate2_applicability(actuator),`。`_classify`/`passed`/`applied` 不动。

### 语义映射（诚实报告）
| actuator | applicability | 含义（evidence 呈现）|
|---|---|---|
| `regret` / `ensemble_weights` | `wired` | 已接线（file 缺 ⇒ verdict=NO_DATA = "已接线但无数据"）|
| `experience_replay` | `not_wired` | 候选源存在（`experience_replay_policy.decisions`），但廉价门二**未接线** |
| `regime` / `orientation_head` | `not_applicable_no_weight_candidate` | **结构性不适用**，非"已测低功率" |

⇒ 显式区分了「**不适用**」与「**已接线但无数据**」，**不造代理**（`gate2_power_sufficient` 仍由既有 `_sufficient` 得出，NO_DATA ⇒ 恒 INCONCLUSIVE）。

### 取舍得论证（为何不接线 `experience_replay`）
1. 直接扩 `_WEIGHT_FILES`/接 `experience_replay` 会牵入 `enhanced_predictor` 重导入（实测 **2.0s**）与 `--provider prod` 语义边界，**与"07:10 秒级巡检"预算冲突**（Rex §5.4 明确"须另立项"）。
2. 本项目标 = **诚实报告**（区分"测不出/没法测"），**非扩覆盖**。`not_wired` 标签已如实记录"存在候选但未接线"，留作独立专项评审（届时按 `_apply_replay_weight_decisions(DEFAULT_MODEL_WEIGHTS, decisions)` 物化）。
3. 保持 `_classify` NO_DATA 锁不变 ⇒ 零回归面。

---

## 3. W3 — 门二 MDE 设计锚（**成本重灾区，重点论证**）

### 3.0 关键查证（两条硬事实，决定方案形态）
1. **`calibrate_gate_null` 不能直接替换**：其合成为 `rng.normal(true_effect, sigma, size=n)`（`noninferiority_gate.py:278`）——**高斯、无零占比/离散支撑**；且 `adjudicate` 对 `len(paired_diffs)<50` 强制 `insufficient_sample`（`admission_gate.py:136`）⇒ 若按"非零单位"传 `n=n_nonzero(=20)`，**每 trial 恒 BELOW_GATE ⇒ edge_rate≡0 ⇒ MDE=∞**（本轮实测：δ=0.55…0.75 全部 power=0.000）。⇒ 必须合成**全向量**（长度=`n_total`，非零数=`n_nonzero`，其余 0）。§5.4 自警「合成须对齐真实门二离散支撑 {−1,0,+1} 与零占比」——**离线搜索须自建离散合成**（内部仍调 `adjudicate`，故仍与门二**同源**）；`calibrate_gate_null` 保留为高斯**解析对照**。
2. **成本否决「运行时搜索」**：Rex 实测 `calibrate_gate_null(200,200)=5.593s`、`(20,2000)=6.117s`、`(20,200)=0.497s`；成本 ≈ `n_trials·(0.003+1.54e-4·n_perm)`；07:10 廉价门二基线仅 **4.446s**。⇒ 单点默认档即翻倍；多点功率搜索 56–93s（n_perm=200）/分钟级（n_perm=2000）——**不可能进 07:10 秒级巡检**。

### 3.1 决策：**选 (A) 离线预表 + 运行时插值**；（B）运行时单点降档**否决**
| | (A) 离线预表 + 运行时插值 | (B) 运行时单点降档 |
|---|---|---|
| 运行时成本 | **ms 级**（查表+插值）✅ ≤1.5s | `n_trials≈100@n_perm=200`≈2.5–3.4s ❌ 超/顶上限 |
| 是否支持"搜索"求 MDE | ✅（离线可充分搜索）| ❌ 单点无搜索 ⇒ 无法定位 power=0.80 的 δ |
| CI 宽度 | 离线可调（n_trials=300 ⇒ se≈0.023）| 被迫收窄 |
| 结论 | **选中** | **否决**（不满足 ≤1.5s 且无法求 MDE）|

**（A）机制**：
- **离线生成器**（新 `scripts/build_gate2_mde_calibration.py`，仅安全窗内跑，避开 `oc_window_guard.py:15-17` `[22:30,07:00)`）：对 `grid=[5,8,10,12,15,20,25,30,40,50,75,100,150,200,300,500,1000]` 逐个 `n_nonzero` 做**离散全向量功率搜索**（合成 `n_total`，`n_nonzero` 个 ±1（`P(+1)=(1+δ)/2`）、其余 0；对 δ 二分 12 次使 `adjudicate==EDGE` 频率→0.80；`n_perm=200, n_trials=300, seed=20261016`），落 `k(n)=MDE(n,σ=1)·√n`。单点 ≈5.6s ⇒ 全表 ≈ **95s（离线一次性）**。
- **表 schema**（`logs/oc_apply_cheap/gate2_mde_calibration.json`）：
```json
{"approach_version":"gate2_discrete_pm1_v1","support":"discrete_pm1","sigma_ref":1.0,
 "n_perm":200,"n_trials":300,"seed":20261016,"target_power":0.80,"computed_at":"<iso>",
 "grid":[...],"k":{"20":2.82,...},"mde_sigma1":{"20":0.631,...},
 "health":{"20":{"mc_se":0.023,"power_at_mde":0.80}}}
```
- **运行时** `MDE_2raw(n_nonzero, σ) = interp_k(n_nonzero) · σ / √n_nonzero`（σ 取 `_gate2_mde_closed_form` 的经验 σ）；`interp_k` = 表内精确 / 相邻网格线性插值 / 越界取端点（flat）。⇒ 运行时 **ms 级**。

### 3.2 常量 / 函数签名（`oc_control.py`）
```python
# 常量
_Z_POWER_080 = 2.80                       # 【保留原名，test_oc_power_calibration.py:35,104 直接 import】
_GATE2_MDE_TABLE_PATH = <repo>/logs/oc_apply_cheap/gate2_mde_calibration.json   # 大写+_PATH ⇒ conftest O-8 反射隔离
_GATE2_MDE_TABLE_APPROACH = "gate2_discrete_pm1_v1"
_GATE2_MDE_TABLE_SEED = 20261016

# 函数
def _gate2_mde_closed_form(paired_diffs):  # = 现 _gate2_mde_raw 函数体（原样搬）
    ...
_gate2_mde_raw = _gate2_mde_closed_form    # 【别名】保 test_gate_mde_helpers:499 的 import `_gate2_mde_raw` 不红

def _load_gate2_mde_table(table_path=None) -> dict | None:
    """读表 + approach_version 校验；缺/损坏/版本失配 → None（fail-closed）。"""

def _gate2_mde_anchor(paired_diffs, *, table=None) -> tuple[float | None, dict]:
    """运行时 O(1)：支撑须为 {±1} 且 n_total≥N_MIN；否则 (None, {reason})。
    表可用 ⇒ MDE = interp_k(n_nonzero)·σ/√n_nonzero；表缺/失配 ⇒ (None, {reason:'table_unavailable'})。"""

def _gate2_applicability(actuator) -> str:  # §2
```
`_annotate_power`（`oc_control.py:261-262` 邻域）改写为：
```python
mde1 = _gate1_mde(n_flagged)
mde2_closed, n_nonzero, sigma2 = _gate2_mde_closed_form(paired_diffs)   # 保 n_nonzero 键/口径
mde2_anchor, meta2 = (None, {"reason": "no_candidate"})
if paired_diffs and n_nonzero and sigma2:
    mde2_anchor, meta2 = _gate2_mde_anchor(paired_diffs)
# —— 方向锁：锚可用 ⇒ max(闭式, 锚)（构造上 ≥ 闭式）；锚不可用 ⇒ None（fail-closed，绝不沿用闭式冒充真 MDE）
if mde2_anchor is not None and mde2_closed is not None:
    mde2, basis = max(float(mde2_anchor), float(mde2_closed)), "max(closed_form, offline_table)"
else:
    mde2, basis = None, ("fail_closed_table_unavailable" if meta2 else None)
```
`detail["power"]` **增只读键**：`gate2_mde_closed_form`、`gate2_mde_anchored`、`gate2_mde_basis`、`gate2_mde_meta`、`gate2_applicability`；**既有键 `gate2_mde`（= effective）、`n_nonzero`、`gate2_sigma` 语义/口径不变**。

### 3.3 必须保留的既有符号/键（Tessa 硬约束 —— 全绿）
| 符号/键 | 位置 | 处理 |
|---|---|---|
| `_Z_POWER_080` | `:145` | **原名保留**（`test_oc_power_calibration.py:35,104`）|
| `_gate2_mde_raw` | `:183` | **别名保留** = `_gate2_mde_closed_form`（**注**：`test_gate_mde_helpers:499` 直接 import 它；**纯改名会红，必须留别名**）|
| `detail["power"]["n_nonzero"]` | `:318` | **键+计数口径不变**（`test_observability_center.py:531 ==100`）|
| `_MDE_SOURCE_GATE2` 文本 | `:165-169` | 改写后**不得含「待接线」**、**必须含字面量 `"n_nonzero"`**（`test_observability_center.py:677` 断言 `"n_nonzero" in mde_source["gate2"]`）|

新 `_MDE_SOURCE_GATE2`（示意）：
```
"offline_discrete_power_search: k(n_nonzero)·σ/√n_nonzero（{−1,0,+1} 离散族 + 零占比 + 同源 adjudicate；
离线预表 gate2_discrete_pm1_v1）；gate2_mde = max(closed_form, anchored)；表缺 ⇒ fail-closed None（只收紧）"
```

### 3.4 降级策略（Rex 硬结论，已并入）
锚不可用（表缺失 / `approach_version` 失配 / 支撑非 ±1 / n_total<N_MIN）⇒ **fail-closed**：`gate2_mde=None` ⇒ `gate2_power_sufficient=False` ⇒ `INCONCLUSIVE_LOW_POWER` ⇒ **绝不 EDGE/apply**。**rc 保持 0**（分类质量降级，非安全违规）；stderr WARN + report 记 `mde_source`/`gate2_mde_basis="fail_closed_*"` 降级标记。**绝不 fail-open（不沿用闭式代理冒充真 MDE）**；**不新增退出码**。

### 3.5 成本锁满足
运行时 = 读表 + 插值（**ms**）⇒ 满足「单次中位 ≤1.5s / 硬上限 ≤3.0s」（×5 执行器亦 ≪1s）。离线 ~95s 一次性、安全窗外。**（B）否决**。

### 3.6 替代方案与不选理由
| 方案 | 不选 |
|---|---|
| 运行时全量功率搜索 | 56–93s+，超预算（Rex 实测）|
| (B) 运行时单点降档 | 2.5–3.4s 且**无法搜索求 MDE** |
| 直接 `calibrate_gate_null(n=n_nonzero)` | 实测 n<50 ⇒ 恒 0 功效（§3.0-1）|
| 直接 `calibrate_gate_null(n=n_total)` | 高斯+无零占比 ⇒ 口径错配、低估 MDE ⇒ **放松**方向 |
| 锚不可用时回退闭式当 effective | 违反 fail-closed；闭式乐观 ⇒ 反保守 ⇒ 否决 |
| 不加 max 包络（名义单调）| 实测锚可略 < 闭式（n_perm=2000 时 power(0.626)=0.81）⇒ 非保证 |

---

## 4. W4 — 门一乐观下界（一句话结论 + 理由）

**结论：不纳入本次，另立专项。** 理由：门一闭式（`_gate1_mde`，`oc_control.py:161-180`）**本就是设计锚**（§5.4，标注乐观下界），且端到端门一功率搜索（对 `run_signal_gate_evaluation` 全流程 + 合成 `(period,s,hits)` 管道）为**分钟级 + 需预注册（ADR-04）**，范围蔓延。
**本次仅加只读护栏（零行为变化）**：`detail["power"]["gate1_mde_basis"]="optimistic_lower_bound"` + 守恒规则「`NO_ACTIONABLE_EDGE` 不得**仅由**门一乐观闭式支撑」（现网门二 MDE 0.63≫SEA ⇒ 门二恒 INCONCLUSIVE ⇒ overall 已天然 INCONCLUSIVE，规则**不触发**，仅在未来防误判）。**门一 MDE 数值不变**。

---

## 5. 风险与权衡表（含**只收紧**可证伪判据）

### 5.1 风险矩阵
| 变更 | 误读为"放松门"风险 | α/Type-I | 生产隔离 | 判定 |
|---|---|---|---|---|
| W1 脚本层 history+.prev | 低（纯产物）| 不变 | 只在 `out/`，不碰台账，**OcBus 未改** | ✅ |
| W2 applicability 轴 | 中 | 不变 | 只读标注，**`_classify` 未改** | ✅ |
| W3 离线预表 + max 包络 | **高** | 不变（α 双源冻结）| 只读标注；表缺 fail-closed | ✅ |

### 5.2 **只收紧**可证伪判据（每条可单独打红）
- **I1**（构造包络）：锚可用 ⇒ `gate2_mde == max(closed_form, anchored) ≥ closed_form`；锚不可用 ⇒ `gate2_mde is None` ⇒ `gate2_power_sufficient is False`（任一路径**不放松**）。
- **I2**（分类单调）：序 `EDGE(2)>NO_ACTIONABLE(1)>INCONCLUSIVE(0)`；断言 `rank(new_overall) ≤ rank(old_overall)`（golden 快照）。
- **I3**（α 双源）：`FDR_ALPHA==0.05` ∧ `run_signal_gate_evaluation` 默认 `alpha/n_perm/min_n` ∧ `N_PERM_MIN/N_MIN` 不变。
- **I4**（NO_DATA/不适用不得升格）：`gate2_applicability ∈ {not_wired, not_applicable_no_weight_candidate}` ⇒ `c2==INCONCLUSIVE` 且 `overall ∈ {INCONCLUSIVE}`（现网）。
- **I5**（放行面不变）：全 fixture `double_gate_passed`/`applied`/台账存在性与改动前逐值相等。
- **I6**（W1 不改零写回）：`main(["--repo",tmp])` ⇒ `applied_count==0` 且台账不存在。
- **I7**（W3 确定性）：同表 ⇒ `gate2_mde_anchored` 跨进程逐值可复现。
- **I8**（W4 数值不动）：`gate1_mde` 逐值不变 + `gate1_mde_basis=="optimistic_lower_bound"`。
- **I9**（表-闭式对照）：离散族下 `interp ≥ 0.7×closed_form`（解析对照带）；且高斯基线族下功率曲线单调、MDE∈[0.7,1.4]× 解析值（沿用 `test_oc_power_calibration.py:104` 范式）。
- **I10**（锁回归）：`_classify("NO_DATA",0.001,0.02)==INCONCLUSIVE`（tOC:640）、`_Z_POWER_080` import（powercal:35）、`n_nonzero==100`（tOC:531）、`"n_nonzero" in mde_source["gate2"]`（tOC:677）、`OcBus` 截断（tOC:50-54）、`probe.OcBus.flush`（guard:257）全绿。

---

## 6. 不改动清单
- ❌ `_classify` / `_CLASS_*` **零改动**（NO_DATA 语义锁）。
- ❌ `_WEIGHT_FILES` **不扩**；**不新增 provider 接口方法**。
- ❌ `OcBus` 类本体（`mode="w"` 截断语义）**不改**；轮转只在脚本层。
- ❌ `_Z_POWER_080` 名字、`detail["power"]["n_nonzero"]` 键/口径、`gate2_mde` 键语义（保留为 effective）**不改**。
- ❌ α 双源（`constants.py:19-21,33` / `signal_gate.py:47-48,207-209`）**不改**。
- ❌ `OC_APPLY_ENABLED=False` 与 `_write_back_actuator` 硬闸/唯一写回点**不改**。
- ❌ 退出码契约 0/2/3 本体**不改**（W1 归档失败复用 3；W3 降级不新增码）。
- ❌ `SEA_REGISTRY` 值、门一/门二判据、`resolve_apply_enabled` **不改**。
- ❌ 不动生产主链 `auto_scheduler_v8.py` / `run_oc_apply_windowed.py` / `run_signal_gate_sweep`；不 import `monitor.*`。
- ❌ **不接线 `experience_replay`**、**不给 regime/orientation_head 造代理**、**不放开 apply**、**不新增门一功率搜索**。

---

## 7. 落地清单（文件级 / 函数名 / 常量名 / 行号）

### 7.1 `scripts/run_oc_apply.py`
- **常量**：`HISTORY_REL` / `PREV_REPORT_REL` / `PREV_BUS_REL` / `_HISTORY_SCHEMA_VERSION=1` / `_HISTORY_MAX_BYTES=1_000_000` / `_HISTORY_KEEP_ARCHIVES=6`（模块级，全派生自 `out`）。
- **函数**：`_archive_previous(out)` / `_roll_history_if_needed(out)` / `_append_history(out, rec)` / `_history_record(run_id, rc, apply_decisions, *, provider, apply_enabled)`。
- **插入**：`:124` `OcBus(...)` **之前**调 `_archive_previous(out)`；`:188-191` 之后调 `_roll_history_if_needed(out)` + `_append_history(out, _history_record(...))`。report 体注入 `run_id`/`generated_at`。
- **rc**：三函数异常 ⇒ stderr + `rc=3`。

### 7.2 `src/core/observability/oc_control.py`
- **常量**：`_GATE2_AP_WIRED` / `_GATE2_AP_NOT_WIRED` / `_GATE2_AP_NOT_APPLICABLE` / `_GATE2_NO_WEIGHT_CANDIDATE`（§2）；`_GATE2_MDE_TABLE_PATH` / `_GATE2_MDE_TABLE_APPROACH` / `_GATE2_MDE_TABLE_SEED`（§3）。
- **函数**：`_gate2_applicability(actuator)`（§2）；`_gate2_mde_closed_form(paired_diffs)` + 别名 `_gate2_mde_raw`、`_load_gate2_mde_table()`、`_gate2_mde_anchor(paired_diffs, *, table=None)`（§3）。
- **`_annotate_power`**（`:233-331`）：在 `:316-329` `detail["power"]` 增 `gate2_mde_closed_form`/`gate2_mde_anchored`/`gate2_mde_basis`/`gate2_mde_meta`/`gate2_applicability`/`gate1_mde_basis`；`:261-262` 改 MDE 计算（§3.2 骨架）。**`_classify` 不动**。
- **`_MDE_SOURCE_GATE2`**（`:165-169`）：去「待接线」，含 `"n_nonzero"`。

### 7.3 `scripts/build_gate2_mde_calibration.py`（**新增，离线安全窗**）
- 生成 `logs/oc_apply_cheap/gate2_mde_calibration.json`（§3.1 schema）；核心复用离散全向量功率搜索（内部 `adjudicate`）。

### 7.4 `tests/unit/`
- `test_oc_gate_regression_locks.py`：I3 / I4 / I5 / I10。
- `test_oc_guard_hardening.py`：I2（分类单调 golden）/ I6（W1 不改零写回）/ W1 新用例（history+.prev 生成、归档失败 rc=3、路径派生自 `--out`）。
- 新或既有 `test_oc_power_calibration.py`：I9（表-闭式带）；新 `test_oc_gate2_anchor.py`：I1 / I7 / W3 降级 fail-closed。
- `test_observability_center.py`：W2 applicability 四态（wired/not_wired/not_applicable）；`_gate2_mde_raw` 别名绿。

### 7.5 提交边界
原子 OC 变更集：`scripts/run_oc_apply.py`、`scripts/build_gate2_mde_calibration.py`(新)、`src/core/observability/oc_control.py`、对应 tests。**不动** `oc_effect_data.py`（W2 不扩 `_WEIGHT_FILES`）、**不动** `enhanced_predictor.py`。

---

## 8. 与 Tessa 4 条硬约束 / Rex 成本约束的一致性

| 约束 | 满足情况 |
|---|---|
| W2 不改 `_classify`（tOC:640）| ✅ 独立 `gate2_applicability` 轴；`_classify`/`_CLASS_*` 零改动 |
| W1 不改 `OcBus(mode="w")`（tOC:50-54 / guard:257）| ✅ 轮转/history 仅在脚本层；仍 `bus = OcBus(...)` 真类 |
| W3 保留 `_Z_POWER_080`（powercal:35,104）| ✅ 原名保留 |
| W3 保留 `n_nonzero` 键/口径（tOC:531）/ `mde_source` 含 `"n_nonzero"`（tOC:677）/ 去「待接线」| ✅ 全满足 |
| W3 运行时 ≤1.5s 中位 | ✅ 选 (A) 离线预表 + 运行时插值（ms）；**(B) 否决** |
| W3 保留旧闭式供"新 ≥ 旧"锁 | ✅ `_gate2_mde_closed_form` + **别名 `_gate2_mde_raw`**（`test_gate_mde_helpers:499` 直接 import，纯改名会红）|
| 降级 fail-closed、rc=0、不新增退出码 | ✅ §3.4 |

**两处对约束的补充提示**：
1. **`_gate2_mde_raw` 不能纯改名**：`test_gate_mde_helpers`（tOC:498-506）直接 `from ... import _gate2_mde_raw` ⇒ 必须**留别名**（否则红）。
2. **`calibrate_gate_null` 不可直接用**：高斯合成 + `adjudicate` 的 n≥50 门控 ⇒ 离线搜索须**自建离散全向量合成**（仍内部调 `adjudicate` ⇒ 与门二同源）；`calibrate_gate_null` 留作高斯解析对照。

---

> 本 ADR 由 Archi（系统架构师）产出，已并入 Tessa 测试硬约束与 Rex 成本硬约束；关键决策请人类工程负责人复核。
