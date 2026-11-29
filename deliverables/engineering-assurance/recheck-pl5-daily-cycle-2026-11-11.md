# PL5 日循环复检报告 — 2026-11-11 06:20（目标期号 2026301）

> 全自动化无人值守 · 客户全权授权「发现问题即修复」 · 唯一红线见指令第 7 条
> 本轮日志：`logs/daily_cycle_run_PROD_20261110.log`（215853 行，23:15:13 → 01:28:35）
> 分支 `fix/dtz-stage1-nonhotpath`（实测），`git remote -v` 恒空，全程未 push

---

## 0 结论

🟢 **通过（有条件）** —— 主链 26/26 全终态、产出齐全、审计**一次 GATE_PASS**、0 崩溃；
**1 起确定性误报真缺陷已根治并入库 `fbdb5c3`**；A 类入库 `1afc134`；4 项观察项只登记。

| 项 | 结果 |
|---|---|
| 主链 | 26/26 completed、`workflow_status=completed`、finalize `pending_or_failed=[]`、Z/W=0/0、INNER 0/0、wall **8000.0s**（7500–9000s 带内） |
| 修复入库 | **`fbdb5c3`**（4 文件：基线 + 新锁 + fixture 修复 + 本报告；`commit -F`、禁 `add -A`、未 push） |
| 修复 | 全量 `pytest tests/unit` 由 **22 failed → 2799 passed / 3 skipped / EXIT=0**（较上轮 2795 恰 +4 = 新锁 4 项，零回归） |
| 红线 | 未 push、未动生产 .py 主路径、未改任何门限/锚点数值、未重启 guard/keepalive、未删 backups |
| 交付 | 本报告 + `logs/recheck_2026301_20261111.md`（同源副本） |

---

## 1 前置自检与主链终态（§0–§1）

| 检查 | 实测值 | 判定 |
|---|---|---|
| 分支 / remote / log -3 | `fix/dtz-stage1-nonhotpath`；remote 空；`cdaabee` / `6200668` / `05c8d29`（复检起点） | 通过 |
| 漂移 `_recheck_worktree_drift.py --launch "2026-11-10 23:15"` | **REAL_EXIT=0**，起点/收尾各一次；生产路径 .py 与 HEAD 一致；`已进入生产: 否` | 通过 |
| 单日志切轮 | banner 计数 **1**（`L2 23:15:13`）；`workflow_state.start_time=2026-11-10T23:15:14.858783+08:00`，差 **1.86s**（<120s） | 通过 |
| 并行会话 | `git status` 仅 31 个 `models/*.json` + `config/scheduler_config_v8.json`（23:15:16 主链自写）；无未跟踪/已改 .py；mtime 与 diff 一致 | 无冲突 |
| 终态三真源 | `workflow_state.tasks`(dict,26) 全 completed；`scheduler_v8_status.last_run_success=true` 26/26、`failed/blocked/timeout=[]`；`finalize_cycle: status=completed completed=26/26 pending_or_failed=[]`（L215852） | 权威通过 |
| 四段式 SUCCESS 块 | `26/26 完成（主链执行 26 / 复用回调链结果 0 / 未执行(槽位超时) 0 / 失败 0 / 依赖阻断 0）`，**Z=W=0**；`[INNER-FAILED]` 0 / `[INNER-DEGRADED]` 0 | 通过 |
| 日志头部昨日残留 | 头部 50 行无 finalize/failed 行，无跨轮误判 | 通过 |
| `cycle_invariants.json` 影子证明 | `generated_at=2026-11-11T01:28:34.175472+08:00`、`passed=true`、`failed_checks=[]`、6 项全 True；`workflow_terminal` 的 detail 含 `excluded_self=observability_center_sweep` | 通过 |

---

## 2 产出齐全性（§2）

| 检查 | 实测值 | 判定 |
|---|---|---|
| 预测目标期号 | 数据末尾 `2026300`（`data/raw/pl5_history.txt` 末行）+ 1 = **2026301** | 通过 |
| `prediction_archive.json` | 含 `2026301`，`predictions` 五位置 wan/qian/bai/shi/ge 齐全；归档 227 条 | 通过 |
| `email_2026301.html` | `data/archive/reports/`，43708B，01:27:51 | 通过 |
| 邮件双证据 | `system.log`「邮件发送成功」**2** 次；`email_send_lock.json` `{"period":"2026301","status":"sent"}` | 通过 |
| `top_k ≡ argsort(-fused_probs)[:8]` | 五位置 **5/5 精确一致**，无并列位互换（`max_swap_Δp=0`） | 通过 |
| 归档比对 | `probabilities[i]` vs `round(fused_probs[top_k[i]],4)` → **maxdiff=0.00e+00**（硬门 1.5e-4） | 通过 |
| ΣP（8 个 probabilities 之和） | wan **0.8913**、qian 0.8700、bai 0.8660、shi 0.8515、ge **0.8730** | 越界只记录，见 §8.1 |
| 恒等式（精确值） | `ΣP ≡ 1−p_min1−p_min2` 五位 \|Δ\| ≤ 1e-5；`fusion_trace.p_after_swb` 逐位吻合 \|Δ\| ≤ 1.24e-4 | 通过 |
| 契约真源 | `models/enhanced_predictor_v10.pkl` 顶层 `feature_cols` **171** 列 | 通过 |
| `_recheck_model_layer_state.py` | exit 0、verdict=**WARN**；方向词已动态给出「越上界」（11-10 `428cfc1` 修复生效）；判据 `:134` 与 `SP_BAND :37` 逐字未动 | 通过 |
| `fusion_trace.jsonl` | 目标期号 **+5 行**，期号字段 `period` 为 **int**（禁字符串 grep）；总 110 行 | 通过 |
| 邮件 HTML 结构 | 「覆盖保证说明」1；`<section>` 5 / `</section>` 5；`<div>` **232** / `</div>` **232**；footer 无 `datetime`/`None`/`{{` 残留；五位数表头齐 | 通过 |

---

## 3 数据新鲜度（§3）

| 检查 | 实测值 | 判定 |
|---|---|---|
| 配对串 | 「截止期号: 2026300，预测目标期: 2026301」多处一致（L160216/L185974/L215282 等），差恰 **1** | 通过 |
| `check_prediction_archive_continuity.py` | **REAL_EXIT=1 属常态**；断号恒 **5 期** `[2026190, 2026202, 2026203, 2026224, 2026233]` 未增加；`[落后] 无` | 通过 |
| §3.5 `information_sentinel.py`（只读） | `n_period=77`、σ̂=0.008358、主臂 **LLR(H1=.105) = −13.823 NO_INFORMATION**、BF10=0.0461（**BF01≈21.7**）、exit 0；σ 漂移疑似 ratio **0.66** 属 `information_sentinel.py` 内置诊断 | 只报主臂，未做多重比较，不宣称发现信号 |
| §3.6 A 类入库 | 闸门全绿（26/26 + finalize `[]` + `ACTIVE_PIPELINE=0` + 缓冲 ≥15h + 漂移 0）；`--apply` → **`1afc134`**（`best_feature_config` / `best_hyperparams` / `data_version` / `strategy_combo_weights` 共 4 JSON，`commit -F`，**未 push**） | 通过 |
| §3.7 任务22 四项 | 日志含「【任务22】学习产物观测·OC」；`[LAO] 采集 A=5(有效 5) B=27 M=2 period=2026300` 无乱码；history 每轮 +1（ts 序列 11-03→11-11 逐日一条）；本轮 `ts=2026-11-11T01:28:20` 在窗口内 | 通过 |
| §3.8 `_recheck_pvoted_single_hypothesis.py` | `n_periods=83`、`best=fused_only`、`p_single=0.05855`、**p_fwer=0.083**、MDE80 0.015142、`periods_needed=262`、verdict「未达门」 | n<100 维持不立项 |
| §3.9 `data_quality_gate.py` | **恒 exit 0**；`logs/data_quality.json` `severity=ok`、`reasons=[]` | 通过 |

---

## 4 错误扫描（§4，两种口径不混）

| 口径 | 范围 | 结果 |
|---|---|---|
| ① 主链文件按本轮时间戳切轮 | 单 banner，全文件即本轮 23:15:13–01:28:35 | `Traceback` **0** / `[ERROR]` **0** / 裸 except **0** / Unicode 编码异常 **0**；8 条 "error" 关键词全为 `error_count=0` / `errors_count=0` 字段名（非缺陷） |
| ② 完整探针窗 | `--since "2026-11-10 22:20" --until "2026-11-11 07:05"`（34035 行） | **ERROR 0 / CRITICAL 0 / INNER-FAILED 0 / INNER-DEGRADED 0**；WARNING 26 全设计态 |

设计态留痕（非缺陷，最多 3 条样本）：`COPULA-RAMP` 5、`TOPK-MARGIN` 5、`O35-MARGIN` 75 / `SSWITCH` 74、`PATTERN-SCAN` 1、PyTorch 导入失败 1、retired 1、`degenerate_shadow` 0。

**新增归因（禁当新缺陷）**：`[FUSION-ARB] 硬契约校验失败(['VIOLATES_MIN_WEIGHT_FLOOR']) ⇒ fail-closed 回退锚 explicit_model_weights` 本轮 5 次（00:51:06，二次佐证 Stacking 初始化）。翻归档取证：`src/core/fusion/weight_arbiter.py:1198` / `:1224` 为设计态 fail-closed 保护；`system.log` 5、`.1` 5、`.2` 10、`.3` 5 ⇒ **每轮常态**，非本轮新缺陷。

`[oc_decision_sweep] 学习写回双门巡检完成 rc=0（3.3s）`（L215747）+ `✓ oc_decision_sweep: SUCCESS`（L215846）持续验真，Unicode/Traceback 均为 0。

---

## 5 自愈层（§5）

| 检查 | 实测值 | 判定 |
|---|---|---|
| guard / keepalive | 精确进程探针（排除 bash -c 字符串自匹配）：`pl5_guard.py` **3824**、`pl5_keepalive.py` **3552**，各 **REAL_COUNT=1** | 通过 |
| `_recheck_selfheal_freshness.py` | **exit 2**：guard/keepalive 仍 10-31 10:24 启动，晚于 `src/core/utils/logger.py`；O-62 联合指纹僵局 | **红线不重启，只登记**（见 §8.10） |
| `restart_cap.json` | `restart_day=2026-11-10`、`restart_count=1`、`corrupt_events=0`、`last_restart_at=23:15:13`；23:01 翻转、跨零点未翻 | 通过 |
| defer 五字段 | 本轮窗口 18 行，`blocked` / `reason` / `lock_pid` / `lock_age` / `defer_held` **五字段不全的行数 = 0** | 通过 |
| PowerShell 7 计划任务 | COUNT=7；`PL5_DailyCycle` Disabled / 267011（预期）、`PL5_PreCycleAuditGate` **Result=0**、其余 Ready/0；`Get-ScheduledTaskInfo` 逐项 `-TaskName/-TaskPath` 取数 | 通过 |
| 真实启动链 | 审计 GATE_PASS 后由 guard 拉起（23:15:13），23:01 是 Disabled 旧锚点 | 通过 |

---

## 6 审计门（§6）

| 检查 | 实测值 | 判定 |
|---|---|---|
| `pre_cycle_audit_exit.json` | `status=finished`、`exit_code=0`（GATE_PASS）、`updated_at=23:14:34` | 通过 |
| `results/pre_cycle_audit_20261110.md` | 第 5 行 `**放行判定**: GATE_PASS`；生成 23:14:31、耗时 28.5min；`FAIL=0 WARN=1`、`41 PASS / 0 FAIL`；mtime **早于主链启动 23:15:13** | 通过 |
| `reports/daily/daily_check_2026-11-10.md` | 「过程监控」✅ **pass**（`process_status=normal`、数据审计违规=0、扫描告警=[]）；PSI 五位置全 ok（wan .0153 / qian .0151 / bai .0101 / shi .0273 / ge .0129）；「数据面体检:」行在；Git 节在（⚠️ warn 27 修改，良性） | 通过 |
| BUG 模式检测 fail | 「扫描 329 文件，发现 16 个 BUG 模式 (4 个文件有语法错误)」，4 项 U+FEFF BOM 误报；**11-05~11-10 连续 5 轮同类 fail**；审计 md 判 P3 ⚠️ WARN、RVR 登记 DEBT 白名单 1 项、不阻塞 | 历史常态，非本轮新缺陷 |
| `_recheck_edge_promote_gate.py`（只读） | `edge_promote=False`、有效裁决 1/30、verdict **INSUFFICIENT_DATA**（影子语料积累期） | 通过 |
| `config/mechanism_events.json` | 2 条事件本身 `confidence` 全 **suspected**，无 confirmed 状态事件（schema 文档串中的 confirmed 字样不计） | 通过 |

---

## 7 真缺陷根治：冻结锚点喂活生产滚动数据（§7 授权 SOP）

### 7.1 现象与危害

全量 `pytest tests/unit` 首次出现 **22 failed / 2773 passed / 3 skipped**，全部集中在
`tests/unit/test_strict_scoring.py` 的冻结锚点数值（如 `assert 2.317307121438107 == 2.318924 ± 1e-6`）。

**实质危害**：`scripts/pre_cycle_deep_audit.py:354` 明确 `pytest fail → PROBLEM`（`:370` 落 `pytest_fail`），
今晚 22:45 审计门会重跑全量 pytest ⇒ **GATE_BLOCK，爆炸半径约 23h（跳过一整轮日循环）**。
按客户 §7「确定性误报属真缺陷」且闸门全绿（26/26 + finalize `[]` + `ACTIVE_PIPELINE=0` + 距 21:55 缓冲 ≥15h + 漂移 exit 0），执行根治。

### 7.2 根因取证（禁把「配置看起来关了」当结论）

| 证据 | 实测 |
|---|---|
| 数据源 | `tests/unit/test_strict_scoring.py:30` `HISTORY_PATH = models/prediction_history.json`；`:183` 的 module autouse fixture `_frozen_anchor_window` 用 `_anchor_window_records(records, 62)` 取「前 62 个不同期号」 |
| 写者/mtime | `models/prediction_history.json` 01:28 前为 23:16:12 主链自写；`git diff --numstat` 4844/977；测试文件 mtime 10-29 07:20 **未被并行会话改动** |
| 滚动窗口 | 当前 **100 条 / 75 期 / min 2026223 / max 2026300**；HEAD 版 **93 条 / 68 期 / min 2026222 / max 2026292** |
| 窗口集合差异 | HEAD-only（被挤出）= `['2026222']`；CUR-only（新进入）= `['2026287']`；锚点窗口从 `2026222–2026286` 整体平移为 `2026223–2026287` |
| trust-but-verify 决定性验证 | 用 **HEAD 版冻结窗口**重建 62 期/86 条/310 观测 → `mean_log_score=2.318924` **PASS**、`mean_brier=0.903034` **PASS**、`rank_histogram=[31,34,35,24,42,25,21,24,40,34]` **逐位一致**、逐位置 log_score 全吻合；用当前活数据 → `2.317307 / 0.902668 / [32,33,37,23,41,25,21,24,41,33]` 全失配 |
| 确定性复现 | 单跑 `test_strict_scoring.py` 同样 **22 failed / 86 passed**，排除并行 pytest 文件争用（Errno 53）与外部污染 |

⇒ 根因 = **客户铁律明令禁止的「冻结锚点类测试喂活生产数据」**：锚点窗口绑定 100 条滚动窗口，
主链每追加一期就挤出最早一期。前 4 轮全绿是因为当时窗口尚未滚到临界点，本轮首次触发。

### 7.3 分级与红线核对

| 类别 | 判定 |
|---|---|
| 红线内（重启 guard / push / 删 backups / 篡改数据 / 弱化 contract-lock / 未拿影子证明改预测主链） | **均未触碰**；仅改 tests/unit 测试文件 + 新增只读基线 |
| 判据/门限类（DEBT 白名单 / ΣP 0.81–0.87 / bandit LOW / pvoted 门） | **未改**；全部 `ANCHOR_*` 常量、容差、去重口径逐字不动 |
| 真缺陷（确定性误报 / 触发器错配） | ✔ **属此类**，按 §7 修 |

### 7.4 修复内容（完整 diff + 实测行号）

**① 新增静态基线** `deliverables/engineering-assurance/baselines/strict_scoring_anchor62.json`（630990B）
真源 = `git HEAD:models/prediction_history.json`（`cdaabee` 快照，含 2026222）+ `pl5_processed.csv` 按
`period<=2026286` 截断的 7761 行开奖只读快照。字段：`schema` / `n_periods=62` / `n_records=86` /
`first_period=2026222` / `last_period=2026286` / `draw_header` / `n_draw_rows=7761` / `records` / `draw_rows`。
⛔ 未篡改任何开奖数据或已落盘预测，仅为只读快照。

**② `tests/unit/test_strict_scoring.py`（改前 1921 行 → 改后）**

编辑前备份：`backups/20261111_065000_test_strict_scoring.py`（`cp -p`）。

```diff
--- a/tests/unit/test_strict_scoring.py
+++ b/tests/unit/test_strict_scoring.py
@@ -29,6 +29,17 @@
 REPO_ROOT = Path(__file__).resolve().parents[2]
 HISTORY_PATH = REPO_ROOT / "models" / "prediction_history.json"
 DRAWS_PATH = REPO_ROOT / "data" / "processed" / "pl5_processed.csv"
+
+# [2026-11-11 冻结锚点根治] 62 期锚定窗口固化为静态基线，禁喂活生产滚动数据。
+# 根因：models/prediction_history.json 是 100 条滚动窗口，主链每轮追加一期即挤出
+#   最早一期；旧 fixture 取「前 62 个不同期号」⇒ 窗口整体平移一期（2026222 被
+#   2026287 取代）⇒ 22 项冻结锚点确定性误报（全量 pytest 22 failed）。
+# 基线含 86 条预测记录 + <=2026286 的 7761 行开奖行，测试不再读取任何活生产文件。
+# ⛔ 锚点常量 / 判据 / 去重口径一字未改；反向用例见 test_strict_scoring_anchor_freeze.py。
+ANCHOR_BASELINE_PATH = (
+    REPO_ROOT / "deliverables" / "engineering-assurance"
+    / "baselines" / "strict_scoring_anchor62.json"
+)
```

```diff
@@ -141,9 +152,11 @@
-requires_real_data = pytest.mark.skipif(
-    not (HISTORY_PATH.is_file() and DRAWS_PATH.is_file()),
-    reason="生产数据文件缺失，跳过冻结锚点回归",
-)
+requires_real_data = pytest.mark.skipif(
+    not ANCHOR_BASELINE_PATH.is_file() and not (
+        HISTORY_PATH.is_file() and DRAWS_PATH.is_file()
+    ),
+    reason="冻结锚点静态基线与生产数据文件均缺失，跳过冻结锚点回归",
+)
```

```diff
@@ -169,38 +182,44 @@
 @pytest.fixture(scope="module", autouse=True)
 def _frozen_anchor_window(tmp_path_factory):
-    """把模块级 HISTORY_PATH / DRAWS_PATH 指向 62 期锚定窗口的只读副本。
-
-    只在本模块内生效（module 作用域）；不写任何生产文件。
-    """
+    """把模块级 HISTORY_PATH / DRAWS_PATH 指向 62 期冻结基线的只读副本。
+
+    ⛔ 冻结锚点禁喂活生产数据（客户铁律）。2026-11-11 根治：旧实现从
+    ``models/prediction_history.json`` 取「前 62 个不同期号」，而该文件是
+    100 条滚动窗口，主链每轮追加一期即挤出最早一期 ⇒ 锚点窗口整体平移
+    ⇒ 22 项冻结锚点确定性误报。改为读取静态基线快照（62 期 / 86 条 /
+    <=2026286 开奖行），测试运行期间不读取任何活生产数据文件。
+
+    只在本模块内生效（module 作用域）；不写任何生产文件。
+    基线缺失时 fail loudly，绝不静默回退到活生产数据（回退即重引入误报）。
+    """
     global HISTORY_PATH, DRAWS_PATH
-    if not (HISTORY_PATH.is_file() and DRAWS_PATH.is_file()):
-        yield
-        return
-    try:
-        payload = json.loads(HISTORY_PATH.read_text(encoding="utf-8"))
-        records = payload["predictions"] if isinstance(payload, dict) else payload
-        win = _anchor_window_records(records, ANCHOR_N_PERIODS)
-        if not win:
-            yield
-            return
-        max_period = max(str(r.get("period")) for r in win)
-        out = tmp_path_factory.mktemp("strict_scoring_anchor")
-        hist = out / "prediction_history_anchor.json"
-        hist.write_text(json.dumps(win, ensure_ascii=False), encoding="utf-8")
-        with DRAWS_PATH.open("r", encoding="utf-8", newline="") as fp:
-            rows = list(csv.DictReader(fp))
-        draws = out / "pl5_processed_anchor.csv"
-        if rows:
-            with draws.open("w", encoding="utf-8", newline="") as fp:
-                writer = csv.DictWriter(fp, fieldnames=list(rows[0].keys()))
-                writer.writeheader()
-                writer.writerows(
-                    [r for r in rows if str(r.get("period", "")) <= max_period]
-                )
-        else:
-            draws.write_text("", encoding="utf-8")
-    except Exception:  # 取证不足时保持原口径，由 require_real_data / 用例自行裁决
-        yield
-        return
+    if not ANCHOR_BASELINE_PATH.is_file():
+        pytest.fail(
+            "冻结锚点静态基线缺失，禁止回退活生产滚动数据: "
+            f"{ANCHOR_BASELINE_PATH}"
+        )
+    payload = json.loads(ANCHOR_BASELINE_PATH.read_text(encoding="utf-8"))
+    records = payload["records"]
+    # 基线自洽校验：62 期 / 86 条 / 窗口上界固定，锚点数值与判据一字未改
+    assert len(records) == ANCHOR_N_RECORDS_RAW, "基线原始记录数不等于 86"
+    seen: list[str] = []
+    for rec in records:
+        p = str(rec.get("period"))
+        if p not in seen:
+            seen.append(p)
+    assert len(seen) == ANCHOR_N_PERIODS, "基期号数不等于 62"
+    assert payload["last_period"] == max(seen) == "2026286", "基线窗口上界漂移"
+    out = tmp_path_factory.mktemp("strict_scoring_anchor")
+    hist = out / "prediction_history_anchor.json"
+    hist.write_text(json.dumps(records, ensure_ascii=False), encoding="utf-8")
+    draws = out / "pl5_processed_anchor.csv"
+    with draws.open("w", encoding="utf-8", newline="") as fp:
+        writer = csv.writer(fp)
+        writer.writerow(payload["draw_header"])
+        writer.writerows(payload["draw_rows"])
     HISTORY_PATH, DRAWS_PATH = hist, draws
     yield
```

**③ 新增 4 项守护测试** `tests/unit/test_strict_scoring_anchor_freeze.py`

| 用例 | 作用 | 结果 |
|---|---|---|
| `test_forward_frozen_baseline_reproduces_all_anchors`（:88） | **正向防误杀**：基线精确复现 2.318924 / 0.903034 / χ²=15.161 / histogram / 5 位置 log_score | passed |
| `test_reverse_shifted_window_breaks_anchors`（:116） | **反向证明未削判据**：模拟窗口平移（去 2026222、加 2026287），断言偏移 > 锚点容差 `1e-6` ⇒ 锚点断言仍会变红 | passed |
| `test_anchor_constants_fingerprint_unchanged`（:174） | 锚点常量段 SHA256 `48d2533…d1`（:66）与冻结时一致，禁止改数值迁就实现 | passed |
| `test_fixture_never_reads_live_production_data`（:225） | **静态锁**：tokenize 剥注释 + AST 剥 docstring，断言 fixture 不含 `HISTORY_PATH.read_text` / `DRAWS_PATH.open` / `_anchor_window_records`；并补正向断言（引用 `ANCHOR_BASELINE_PATH.read_text`、`records`、`draw_rows`、autouse/module 装饰） | passed |

### 7.5 护栏与验收（§7 ④）

| 护栏 | 实测 |
|---|---|
| 编辑前 `cp -p` 备份 | `backups/20261111_065000_test_strict_scoring.py`（86334B） |
| `py_compile` | exit 0（两个 .py） |
| ruff 对比 HEAD 零新增 | 现版 `All checks passed`；`git show HEAD:` 同跑亦 `All checks passed`，**零新增** |
| 定向测试 | `test_strict_scoring.py` **108 passed**；新锁 **4 passed** |
| `pre_deploy_smoke.py` | **exit 0**「今晚 23:01 可安全加载新代码」 |
| 总闸 `tests/unit/test_production_write_isolation.py` | **60 passed / exit 0**；输出「【O-8 生产零写入哨兵】硬失败项 0」 |
| 定向三锁 / 六锁 | `test_o59`+`test_o81*`+`production_write_isolation` **72 passed**；`test_o59` 六锁 **6 passed**；I-001/方向锁/delta0/编码锁 **20 passed** |
| 全量 `pytest tests/unit` | **2799 passed / 3 skipped / EXIT=0**（383.23s，`--basetemp` 真实绝对路径 + `CODEBUDDY_SAFE_DELETE_BULK_THRESHOLD=100000`）；较上轮 2795 **恰 +4**，零回归 |
| 漂移起点/收尾 | 均 **exit 0** |
| 零写入哨兵 | `logs/` 内无本次探针临时文件（全部输出走 `%TEMP%`）；新增均为系统自身产物 |
| 入库 | 显式 `git add` 4 文件（禁 `add -A`）+ `commit -F` → **`fbdb5c3`**，**不 push** |
| 生效 | 仅 tests/unit 测试文件，非生产主链；不影响 22:00 新进程加载的生产 .py |

---

## 8 观察项（先根因后分级；判据/门限/展示语义类只登记）

| # | 项 | 本轮实测 | 分级 |
|---|---|---|---|
| ① | **O-132** ΣP 越上界 | 11-09 三位越（wan .8768/bai .8785/ge .8830）→ 11-10 两位越（wan .8901/bai .8879）→ **本轮 wan .8913 / ge .8730 两位越**（qian .8700 / bai .8660 / shi .8515 IN）；恒等式 `ΣP≡1−p_min1−p_min2` 逐位吻合、越界位随 SWB 窗口轮换；根因行号本轮**未漂移** 实测 `enhanced_predictor.py:2594` / `:3358` / `:3367` / `:3621`；基线真路径 `deliverables/engineering-assurance/baselines/predict-delta0.json` | **只登记，不改门限、不实施**；3 条候选 patch 沿用 |
| ② | pvoted | `n=83 / p_fwer=0.083`（上轮 82/0.06495），n<100 维持不立项 | 只登记 |
| ③ | O-129 | 已关闭，未再查 | 关闭 |
| ④ | test_o59 六锁 | 定向三锁 **72 passed** / 全量 **2799 passed** 覆盖 / 新静态锁 **4 passed** / 方向锁 7 / I-001 6 / delta0 4 | 通过 |
| ⑤ | O-35 | C5 影子自检期号 **2026301**、`n_matched=5/5`、整体 **max\|Δp\|=0.0**、最薄 **shi 1.910e-03**（2026300 非 C5 期最薄 qian 4.700e-04；2026299 为 2.380e-03）；本轮无 margin=0 并列位 | 只登记 |
| ⑥ | restart_day / 计划任务 | 23:01 翻转 cap **1/6**、跨零点未翻；7 任务齐（PreCycleAuditGate **Result=0**，连续 3 轮一次 GATE_PASS 无 pass1） | 通过 |
| ⑦ | A 类 commit | 只认 `models/` 显式 JSON（本轮 **`1afc134`**，4 JSON，未 push） | 通过 |
| ⑧ | Top-8 fused | **77 期 / 385 观测 / 293 命中 / p̂ 0.761039 / z=−1.9112 / 平均名次 5.5299 / MDE80 0.057113**；反算 76/75/74/73 期命中数、p̂、z、MDE80 **逐位精确复现** | 只登记，禁「命中 X/5」 |
| ⑨ | 哨兵 | `n=77`、主臂 LLR **−13.823**（上轮 −13.061）无跳变；σ 漂移疑似 ratio **0.66** 属内置诊断 | 只观察，不宣称信号 |
| ⑩ | **O-62** | selfheal **exit 2** 再现（guard 3824 / keepalive 3552 仍 10-31 启动、未获人工授权） | 红线不重启 |

### 8.1 O-132 本轮详细取证

`ΣP` 越上界**不是计算缺陷**：归档 `fused_probs` 精确值算得
`wan 0.89143 = 1−0.04298−0.06559`、`ge 0.87291 = 1−0.04665−0.08044`，
`fusion_trace.p_after_swb` 五位逐位吻合（\|Δ\| ≤ 1.24e-4，在归档硬门 1.5e-4 内）。
越界位随 `_apply_short_window_break_blend`（`:2594`）/ `swb_alpha_max`（`:3358`）/ `p_after_swb`（`:3367`、`:3621`）
窗口轮换。按客户「判据/门限类改动不在复检轮仓促定稿」，**不改 0.81–0.87 门限、不实施候选 patch**。

### 8.2 Top-8 平均名次反算的 0.0027 差异（已坐实，非缺陷）

ordinal rank 口径逐位复现 73/74/75 期（5.5342 / 5.5351 / 5.5333），76 期为 5.5184 vs 历史 5.5211。
取证：`2026299` 的 **wan 与 shi 各有 2 个精确并列值 Δp=0**（wan 0.08700×2、shi 0.12294×2），
属 O-130 已知「并列位互换非缺陷」；命中数、p̂、z、MDE80 四项均逐位精确复现 ⇒ 统计结论无变化。

### 8.3 已登记未做（禁当新缺陷）

O-128c、O-126d、`ai_instruction_ledger` 三件套、guard 烧满配额、提交前 ruff 守门缺口、
O-132 判据重定稿、O-62 授权重启、FreeMemory 触发时间迁移（21:55→**23:05**，
`schtasks /change` 被安全黑名单拦截、未绕过；XML `backups/20261110_081200_PreLaunch_FreeMemory_task.xml`，待客户放行）。

---

## 9 收尾

| 项 | 结果 |
|---|---|
| 报告 | `deliverables/engineering-assurance/recheck-pl5-daily-cycle-2026-11-11.md` |
| 同源副本 | `logs/recheck_2026301_20261111.md`（md5 与本报告一致） |
| file:line 第二命令实测 | `test_strict_scoring.py:39/:47/:50/:154/:171/:183/:196/:201`；新锁 `:66/:88/:116/:174/:225`；`strict_scoring.py:2087`；`weight_arbiter.py:1198/:1224`；`_recheck_model_layer_state.py:37/:134`；`enhanced_predictor.py:2594/:3358/:3367/:3621`；`pre_cycle_deep_audit.py:354/:370`；`daily_check.py:232` —— 均由 grep/sed 独立实测，未用 diff hunk 起点推算 |
| 提示词滚动 | `automation_update` 只重写 prompt，回读校验 1–9 条结构与第 7 条授权/红线仍在，清单 10 条、净增 ≤500 字 |
| remote | 恒空，**未 push** |

---

*本报告所有数值均为本轮只读实测或 trust-but-verify 重算，未引用记忆中的历史值作为现状。*
