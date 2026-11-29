# 落地报告：信息哨兵 + 交付口径（建议 ②③④）

> 执行：2026-10-20 09:29–09:45 · 授权：客户「按照建议做」
> 前置闸门：workflow_state **23/23 completed** ✅ / 无 pipeline 进程（argv 精确匹配 `pl5_daily.py`）✅ / 距 21:55·23:01 缓冲充足 ✅
> 分支 `fix/dtz-stage1-nonhotpath`（实测）/ remote 恒空 / **未 push**

---

## 1. 本轮做了什么

| 建议 | 内容 | 状态 | 生效 |
|---|---|---|---|
| **② 盯防 ge** | 并入哨兵：分位置 SPRT，输出 `watching_positions`，本轮为 `["ge"]` | ✅ | 立即（只读） |
| **③ 交付口径** | 邮件 HTML 尾部注入「覆盖保证说明」（80%/位、32.77% 全中、与模型无关） | ✅ | **今晚 23:01**（改 .py） |
| **④ 信息哨兵** | 新增 `scripts/information_sentinel.py`（只读，SPRT + BF，exit 0/2/3） | ✅ | 立即可用，**未接任务链** |
| ⑤ O-99 归一化 | —— | ⏸ 未做（改排序，需影子） | — |
| ⑥ 算力成本审计 | —— | ⏸ 未做（需决策） | — |
| ⑦ 双层定位 | —— | ⏸ 未做（需拍板） | — |

---

## 2. ③ 邮件覆盖说明（`src/app/analyze_and_send.py`）

注入位置：`generate_html_report()` 之后，走**已修复的** `_inject_section_before_close()`（该函数在 N-4 修复中解决过"追加到 `</html>` 之后"的无效 HTML 问题）。

内容（`#57606a` 12px 灰字，页脚区）：

> **覆盖保证说明（非中奖率提升承诺）**
> 本报告每位置给出 8 个不同号码 ⇒ 单位置命中概率 **80%**（=8/10），五位同时命中概率 **32.77%**（=0.8⁵）。
> 上述两值由组合数学决定，**与模型/算法无关**；任何 8 码方案的期望覆盖完全相同。
> 报告中的概率分布用于研究与审计，不构成投注建议。

- **可关闭**：环境变量 `PL5_COVERAGE_NOTE=0`（也认 false/off/no）。
- **只陈述事实**，不含任何"中奖率提升"暗示；不做免责逃责式措辞。

### 用真实模板验证过（不是只看代码）

```
注入前长度 37897 → 注入后 38072
frag 在 </body> 前 : True
末尾仍是 </html>   : True
预览：%TEMP%/email_preview_note.html
```

---

## 3. ④ 信息哨兵（`scripts/information_sentinel.py`，只读）

### 它解决什么

`prediction_quality_audit.py` 是**事后复盘**；哨兵是**在线侦测**：每期把新到的 `p_actual` 喂进 SPRT，触上界即 `exit 2`，上层据此告警。

### 首跑实测（55 期真实数据）

```
[SENTINEL] n_period=55 σ̂=0.009027 期均 p_actual=0.100144
           H1=0.105: LLR=   -7.951  NO_INFORMATION   触界期=6
           H1=0.110: LLR=  -32.775  NO_INFORMATION   触界期=3
           H1=0.120: LLR= -133.037  NO_INFORMATION   触界期=1
           BF10=0.0542（BF01≈18.4）
           一等监视线（仍未判出）: ge
exit=0
```

### 接口

| 项 | 说明 |
|---|---|
| 输出 | `logs/information_sentinel.json`（整体/分位置/轨迹/BF/σ 漂移标记） |
| 历史 | `logs/information_sentinel_history.jsonl`（每次 append 一行，供看 LLR 走势；`--no-history` 可关） |
| 退出码 | `0` 无信号（`NO_INFORMATION` / `KEEP_OBSERVING` 均算）· `2` **触上界需告警** · `3` 数据不足 |
| 参数 | `--h1 0.105 0.110`（自定义"有意义的信息量"档位）· `--archive`（测试替身）· `--quiet` |
| σ 漂移防护 | 首末 1/3 段 σ 比值 >1.5 ⇒ 输出 `sigma_drift_suspected=true`，提示**不可跨段累加 LLR** |

### ⛔ 未接任务链（明确的选择）

接 `workflow_state.tasks` 属任务链结构性变更（会拉长 22:00 主链、需要新 task 登记与四段式适配），**不在无人值守轮次里擅自做**。两种接法供选择：

| 接法 | 成本 | 风险 | 说明 |
|---|---|---|---|
| **A. 挂到 06:20 复检自动化**（推荐） | 零改动 | 零 | 在复检 prompt 里加一步「跑哨兵，exit 2 则告警」。不碰生产主链 |
| B. 挂到主链尾部 | 改 `auto_scheduler_v8` 任务表 | 中 | 会让主链变长，需四段式/任务计数同步 |

---

## 4. 三件套验证

| 项 | 结果 |
|---|---|
| `py_compile` | `analyze_and_send.py` / `information_sentinel.py` OK |
| `ruff` 与备份基线**逐码对比** | `analyze_and_send.py` 改前 **2 errors** → 改后 **2 errors**（零新增，均为历史项）；两个新脚本 **All passed** |
| 定向测试 | `tests/unit/test_prediction_quality_trace.py` **26 passed**（新增 c15–c17b 六条） |
| 关联回归 | `-k "email or analyze or prediction_quality or predictor"` **118 passed** |
| 生产健康 | `pre_deploy_smoke.py` **SMOKE_EXIT=0** |
| 真实模板注入 | 见 §2（`</body>` 前 + `</html>` 闭合正确） |
| 环境收尾 | `logs/pre_cycle_audit.lock` 不存在 ✅ / 无 pipeline 进程 ✅ / 未覆盖 `exit.json` ✅ |

### 新增回归锁（c15–c17b）

| 编号 | 冻结内容 |
|---|---|
| c15 | 无信息归档 ⇒ 哨兵 exit **0** 且 JSON 含 `NO_INFORMATION` |
| c16 | 有信息归档（p_actual≈0.14）⇒ 哨兵 exit **2** + `alert_reason` |
| c16b | 数据不足（3 期）⇒ exit **3** |
| c17 | 覆盖说明已接线、有开关、数值正确（`8/10`、`32.77`）、走修复过的注入函数 |
| c17b | 注入后片段在 `</body>` 之前、`</html>` 仍闭合 |

> ⛔ 实现期被 lint 抓到两处：`# noqa: E402` 未真正需要（RUF100）、未使用变量 `g`（F841）。已即时修掉 —— 这是"改一个文件立刻跑 ruff"纪律的又一次兑现。

---

## 5. 交付物

```
scripts/information_sentinel.py                          （新，只读哨兵）
src/app/analyze_and_send.py                              （+覆盖说明注入，+import os）
tests/unit/test_prediction_quality_trace.py              （+c15–c17b，26 passed）
deliverables/engineering-assurance/impl-sentinel-and-delivery-notice-2026-10-20.md（本报告）
logs/information_sentinel.json                           （首份哨兵输出，运行时产物）
logs/information_sentinel_history.jsonl                  （首条轨迹，运行时产物）
```

备份（编辑前 `cp -p`）：`backups/20261020_093009_analyze_and_send.py`。
改动规模：`src/app/analyze_and_send.py` 纯新增（未改任何既有行）；`git diff --numstat HEAD` 提交前核过无他人改动卷入。

---

## 6. 下轮必查

1. 今晚 23:01 后首封邮件是否含「覆盖保证说明」段落，且 HTML 无渲染异常（重点看移动端窄屏换行）。
2. `PL5_COVERAGE_NOTE=0` 是否能干净关掉（若客户不喜欢该措辞）。
3. 哨兵是否被接进 06:20 复检（若选 A）；未接则每轮人工/自动化调一次。
4. `logs/information_sentinel_history.jsonl` 的 LLR 是否逐期下降（说明持续无信息），或出现拐点。
5. `watching_positions` 是否仍为 `["ge"]`；若 ge 触上界 ⇒ **立即深查 ge 的特征/模型差异**。
6. σ 是否出现漂移（`sigma_drift_suspected=true` 时须分段重算，不得跨段累加）。

---

## 7. 接法 A 已执行：哨兵挂进 06:20 复检自动化（2026-10-20 09:42）

按客户「按照建议做」，选择**接法 A**（挂 06:20 复检自动化），**不动 workflow 任务链**。

### 7.1 自动化 prompt 变更（id `63f247f2…`，回读校验通过）

| 位置 | 变更 |
|---|---|
| 新增 **3.5 节「信息哨兵（每轮必跑，只读）」** | 必跑 `scripts/information_sentinel.py`；exit 0 无信号 / **2 触上界须告警** / 3 数据不足；禁 `| tail` 取码；报告须写「n_period / σ̂ / LLR(μ1=.110) / verdict / BF01 / watching_positions」 |
| 3.5 节 · 告警纪律 | exit 2 ⇒ **报告首屏标红** + `alert_reason` 原文抄录 + 定位位置/档位；⛔ 单侧检验且未做多重比较时**不得宣称"发现信号"**，只写「触上界，须深查」 |
| 3.5 节 · 一等监视线 | 当前 **ge**（p_actual 0.104242、LLR −0.52）；ge 触上界 ⇒ 立即深查其模型/特征差异 |
| 3.5 节 · 两个 ⛔ | `sigma_drift_suspected=true` ⇒ 分段重算、不可跨段累加；哨兵**不接主链任务链** |
| 3.5 节 · 方法学备注 | 判有无信息优先序贯检验（10-20 实测 55 期：t 检验 p=0.906 vs SPRT LLR=−32.8 触下界、BF01≈18.4） |
| §2 新增核对项 | 23:01 生效后须核对邮件含「覆盖保证说明」且 HTML 未破版；`PL5_COVERAGE_NOTE=0` 可关 |
| §7 统计纪律扩充 | Top-8 恒等 0.80 禁作结论依据；须给平均名次 + Brier/LogLoss + 期数 + MDE + 两项分解；期数 <100 不得判校准方向；「均匀最优」须带「零假设下」限定词 |
| §9 提交链 | 更新至 `dadafc9`，补记本轮四个 commit 的落地内容 |
| §9 下轮必查 | 新增 ⑫（哨兵 LLR 趋势 / watching 是否仍 ge / `fusion_trace` 是否首产且复现率 ≥95%）与 ⑬（邮件覆盖说明是否正常渲染） |

回读校验：**1–9 条结构完整 ✅**、**第 7 条全权授权原文仍在 ✅**、观察项清单 **10 条**（未超限）。

### 7.2 为什么选 A 而不是 B

| 维度 | A：挂 06:20 复检（已选） | B：挂主链尾部 |
|---|---|---|
| 生产主链 | **零改动** | 需改 `auto_scheduler_v8` 任务表 |
| 任务数/四段式 | 不变 | 23→24，四段式与耗时基线都要重算 |
| 主链时长 | 不变 | +数秒~数十秒（每日累积） |
| 可回退 | 改 prompt 即可 | 需回滚代码 + 可能残留 task 登记 |
| 告警通道 | 复检报告首屏（客户每天会看） | 需另建告警链路 |

### 7.3 生效时间

**次日 06:20 首次自动执行**。在此之前若想提前看结果，可手动跑：
```
F:/PL5/venv/Scripts/python.exe scripts/information_sentinel.py
```
