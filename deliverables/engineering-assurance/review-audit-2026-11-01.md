# 智能自主主动学习系统「复盘」能力审计

> 审计时间：2026-11-01 23:20–23:40｜**修复完成：2026-11-02 00:00–00:10（commit `f71f3fe`）**
> 触发问题：拿到开奖数据后，到底有没有复盘（预测号码对账 + 训推逻辑与实际开奖的差异根源分析）
> 审计方式：只读代码 + 只读产物交叉验证
> 结论：**对账=True，事实复盘=True，差异根源分析=False，且当时在跑的"因果"部分是错的**
> **修复后**：伪信号源头已断（`BH q<0.05` 41→**0**、伪提案 2→**0**、KB 命中率 0.5189→**0.7825** 且与归档 217 期逐期一致），KG 归因设施已恢复产出。§6.1 为真实主链验证表。

---

## 1. 结论（一句话）

系统**每期确实对账、确实生成逐期复盘报告**；但用户所期望的「训推逻辑 vs 实际开奖的差异根源」分析**基本没有**——唯一在跑的因果分析口径是坏的（把未对账期当全错），唯一真能归因的那套设施（模型×位置矩阵 + 预测链路解释）已静默停更 2.5 个月。

---

## 2. 五层能力实测

| 层 | 状态 | 载体 | 实测证据 |
|---|---|---|---|
| ① 逐期对账（预测 vs 实际命中） | ✅ **真做** | `data/archive/prediction_archive.json` 的 `reconciled/hits/actual` | 累计 **217/217** 已对账；本轮 `reconciled=1, pending=0, total=217`（日志 23:12:12） |
| ② 逐期事实复盘（人可读） | ✅ **真做** | `logs/review_<期号>.md` | **72 份**；2026291：逐位 ✅/❌、概率排位表（实际号在 Top-8 中第几名）、主模型超参、RFE=171、月度成绩单 |
| ③ 位置级"根因" | ⚠️ **模板壳** | `data/archive/audit_report.json` → `root_causes` | `analyze_root_cause()` 仅把 Top8/Top5/Top3 与 i.i.d. 基线比较，输出**固定文案**（"疑似该位置特征工程或集成权重系统性失效"）+ 建议清单，无任何实际归因计算 |
| ④ 模型×位置归因 + 预测链路解释 | ❌→✅ **已恢复** | `logs/review_kb/kg_attribution.json` | 审计时 `generated_at=2026-08-19T19:32`（停更 2.5 月），真因 `KeyError(0)`；修复后干跑 `cap2 OK`、`real_coverage=1302`、`matrix_n=6`、`cap4 trace_n=43` |
| ⑤ 数据漂移→性能"因果" | 🔴→⚠️ **已消毒** | `logs/review_kb/causal_links.json`(71 条) → `results/continuous_review_<date>.md` §③ | 审计时报 `0.7733 → 0.2, Δ=-0.5733, p=0.0`、**44 条"显著"**（未对账假 0 造出）；修复后 `裸 p<0.05 = 0`、`BH q<0.05 = 0`、最负 delta 收敛为 `-0.1067 (p=0.0579, q=0.4702)` |

---

## 3. 三个真缺陷

### O-126【高】复盘知识库假 0 污染 → 伪造"命中率崩塌"

**根因链（三处叠加）**

1. **时序倒置**：2026-08-29"复盘前置"改动把 `continuous_review` 前移到 `data_fetch` 之后
   （`src/app/auto_scheduler_v8.py:775-795`，开关 `PL5_REVIEW_AFTER_DATA`）。
   该处注释断言「复盘的**唯一硬依赖**是 `pl5_processed.csv`」——
   **漏了它真正依赖 `prediction_archive.json` 的 `reconciled/hits/actual`**，而后者由 `reconcile_archive` 产出、且排在其**之后**。
   实测本轮：`continuous_review` **23:11:56** → `reconcile_archive` **23:12:11**（日志 437 行 / 465 行）。

2. **单向增量、永不回补**：`src/research/continuous_review.py:304-305`
   ```python
   if int(period) <= last_p:
       continue          # 一旦写入，对账后也不再更新
   ```
   ⇒ 每期都以"尚未对账"的状态入 KB，`hits` 被 `_build_inference_record` 兜底填 `0.0`，**永久冻结**。

3. **消费方不做 reconciled 过滤**：`CausalTracker.track()`（`continuous_review.py:485-490`）
   直接对 KB 的 `hits` 求均值，未排除未对账期、也未跳过 `hits` 全 0 的窗口。

**实测污染规模**

| 项 | 数值 |
|---|---|
| KB 中 `hits` 全 0 的期数 | **22 / 217**（10.1%） |
| 其中 archive 真实命中 1–5 的 | 22 期全部 |
| 样本 | `2026219` archive 命中 **4** / KB 记 **0**；`2026220` archive **5** / KB **0** |
| 最近连续污染 | `2026284–2026291` 连续 8 期全 0 |

**下游后果**

| 产物 | 实测 |
|---|---|
| `causal_links.json` | 71 条，`q<0.05` **41 条**；首条 `0.7733→0.2, Δ=-0.5733, p=0.0` |
| `review_hyperparam_proposals.json` | `n_significant_links=44, n_degradation=24` → **2 条 `lockable:True`** 提案：`learning_rate 0.08→0.056`、`reg_lambda 1.0→1.5`、`subsample 0.8→0.7`、`min_child_weight 5→7` |
| `results/continuous_review_20261101.md` §② | 策略 `{"stable:all":"rfe"}` 命中率报 **0.5189**（真实应 ~0.78） |
| `strategy_library.json` | **4865 条全部 `PARKED_FOR_REPLAY`**，无一 VALIDATED（本轮 validated=0） |

> 注意：报告里每条 link 的 `interpretation` 都自带免责「数据变化事件为训练数据窗口扩展，不构成 regime 漂移断言」——
> 说明**生成端知道不该当信号，但统计端仍计入 44 条显著并驱动提案**。免责写在文案里、不写在判据里 = 无效防线。

### O-127【中】复盘→科研闭环信封不匹配 → 从未打通

| 环节 | 实现 | 问题 |
|---|---|---|
| 写 | `artifact_bus.publish()` 落 `{schema_version, published_at, producer, **data**:{hypotheses:...}}` | 正确 |
| 读 | `src/app/auto_scheduler_v8.py:4209`<br>`_json.loads(...).get("hypotheses", [])` | **未解信封**，恒 `None` |

**实测**

```
logs/research_inputs/review_hypotheses.json
  顶层 .get("hypotheses")      = None      ← research_sweep 读这个
  data.hypotheses              = 4 条      ← 实际导出（3 超参 + 1 KG，其中 2 条 lockable）
research_ledger.jsonl 381 条记录中 review_hyperparam 复核记录 = 0 条
```

⇒ 报告 §⑤ 与邮件里「由科研四重门独立复核」这句**从未实际发生过**。
正确写法：`artifact_bus.consume("review_hypotheses")` 或 `.get("data", {}).get("hypotheses", [])`。

### O-128【中】KG 归因设施静默停更 → 且冒充"上一日"

> **⚠ 本节初判已在修复阶段被证伪，以 §6 表内「O-128（真因）」为准。** 保留原文以便追溯误判链。
> 真因不是配置 null，而是 `knowledge_graph.py:815` 的 `edge[0]["props"]` → `KeyError(0)` 被 `except` 吞成 `反推跳过(非致命): 0`。
> 教训：**"配置看起来关了"与"代码抛异常被吞"在日志上长得一模一样**，必须看归档日志里的异常串才能区分。

| 项 | 实测 |
|---|---|
| 写者 | `src/app/auto_scheduler_v8.py:4073-4090`（`task_send_report` 内），条件 `if bool(_kg_cfg.get("kg_loop_enabled", False))` |
| 配置（**误判**） | `config/scheduler_config_v8.json` 的 `knowledge_graph` 段为 `null`，但 `platform_bus.kg_loop_enabled = true`（实测），故该分支**是进的** |
| 文件状态 | `generated_at = 2026-08-19T19:32`（停更 **2.5 个月**） |
| 真因 | `capability2_attribution()` 内 `edge[0]["props"]` 越级索引 → `KeyError(0)`，被宽 `except` 吞 |
| 对外表述 | `results/continuous_review_20261101.md` §⑥：「消费**上一日** kg_attribution: **True**」——读的是 2.5 月前旧文件，却报为"上一日"（与 O-106②「派生状态文件先确认写者真在跑」同类） |

**这套文件才是用户要的"差异根源"**：

```
attribution.model_position_hit_matrix  → 30 格（6 模型 × 5 位置）命中率+有效覆盖
attribution.drift_strategy_switch      → 漂移时策略切换记录
attribution.patterns                   → 模式归因
explain.trace                          → 单期预测全链路：预测生成 → 策略选定 → 权重融合 → ...
```

即：**"为什么这一期这个位置错了"的设施已经建好，但它没在跑。**

---

## 4. 能力缺口（非缺陷，是未建）

| 缺口 | 现状 |
|---|---|
| 逐期"为什么这个号没进 Top-8"的归因 | 无。`review_<期号>.md` 只陈列"实际号排第 4/8、概率 0.0986"，不解释成因 |
| 归因到具体模型/特征/权重 | 无在线实现。`scripts/diag_position_attribution.py` **全仓零引用**（未接线）；`counterfactual_ledger` 只记"采纳/跳过决策"，不记归因 |
| 归因到训练窗口/超参变更 | 部分：`review_<期号>.md` 附"本期实际应用超参 + RFE=171"，但**只做快照，不做对比**（不给"上期 lr 是多少、改了之后命中率怎么变"） |

---

## 5. 当时为何未立即改（已过时，见 §6）

审计当时 23:35，主链 `running`、`evaluation` in_progress，按复检护栏前置闸门不满足，故先登记。
三个缺陷均为**旁路**（`continuous_review` / `research_sweep` 消费链），不影响当晚的开奖预测、归档与邮件。

**后续处置（2026-11-02 00:00–00:10）**：客户指示"先停主链，全部修改完善并收尾再重新启动"。
用项目自带排查锁 `scripts/audit_gate_lock.py create` 持锁 → `terminate` pipeline PID 12560（无子进程，20s 干净退出，guard/keepalive 未受影响，guard 日志实证 `pre-cycle audit lock held -> defer pipeline launch`）→ 完成三项修复并全量验证 → `audit_gate_lock.py release` → guard 于 `00:10:16` 拉起 `pl5_daily.py pid=4836`（`restart #2`）。

---

## 6. 修复清单（**已全部执行**，2026-11-02 00:00–00:10，commit `f71f3fe`）

| 编号 | 动作 | 位置（实际行号） | 状态 |
|---|---|---|---|
| **O-126a** | 复盘锚点由硬编码 `data_fetch` 改为**退化链** `("reconcile_archive","data_fetch") if _after_data else ("send_report",)`，取首个存在的任务 | `auto_scheduler_v8.py:786-795` | ✅ 已修 |
| **O-126b** | `record_cycle` 由单向 append-only 改为 **upsert + 回补**：仅统计 `_is_reconciled(rec)` 的期；`reconciled` False→True 或 `hits` 变化即重写；原子写 `tmp`+`os.replace`；返回新增 `backfilled` | `continuous_review.py:289-340` | ✅ 已修 |
| **O-126c** | 新增模块常量 `_KG_FRESH_HOURS = 36.0` 与 `_is_reconciled(rec)`；`KnowledgeBase.load()` 末尾派生 `self.reconciled_inferences`；`build()` / `CausalTracker.track()` / `StrategyMiner.mine()` 三处统计口径全部切到 `reconciled_inferences` | `continuous_review.py`（4 处） | ✅ 已修 |
| **O-126c′** | `HyperparamProposer.propose` 与 orchestrate 的 `sig_links` 由**裸 `p_value`<0.05** 改为 **BH `fdr_q`<0.05**（与 fs 层同口径） | `continuous_review.py` | ✅ 已修（审计额外发现） |
| **O-126d** | 兜底 `hits[p]=0.0` 未改 `None` —— 因 `_is_reconciled` 已在**记录级**拦住"未对账"整条，逐位 `None` 属冗余；改记录级可少改 6 处统计点，风险更低 | — | ⏸ 有意不做（口径已等效） |
| **O-127** | 改用总线 `artifact_bus.consume("review_hypotheses")`，`PLATFORM_ARTIFACTS` 路径与 `consume()` 同源 | `auto_scheduler_v8.py:4209-4230` | ✅ 已修 |
| **O-128（真因）** | **审计原判断（`kg_loop_enabled` 配置缺失）已证伪** —— 实测 `config/scheduler_config_v8.json` 中 `platform_bus.kg_loop_enabled=true`，`knowledge_graph=null` 无关键。真因是 `capability2_attribution()` 里 `edge[0]["props"]` 越级索引：`neighbors()` 返回 `[(edge_dict, node_dict)]`，`for edge, target in feedback` 已把 edge_dict 解到 `edge`，再取 `[0]` 变成 `dict[0]` → `KeyError(0)`，被 `except` 吞成 `反推跳过(非致命): 0`（`str(KeyError(0))`）。已在归档日志 `system.log.20260923_100844.bak` 找到 **26 条**该记录，08-18/08-19 曾成功 2 次 | `knowledge_graph.py:815` → `edge["props"]` | ✅ 已修（真因） |
| **O-128b** | `consume_kg_attribution()` 加新鲜度门 `_KG_FRESH_HOURS=36.0`，超期返回 `{"consumed": False, "stale": True}` 且不折回 KB；`review_to_research_bridge._kg_hypotheses()` 同样加 `_KG_MAX_AGE_HOURS=36.0` 出口门；markdown §⑥ 文案由"消费上一日 kg_attribution"改为带 `generated_at`/`age`/`stale` 标注 | `continuous_review.py:982-1030`、`review_to_research_bridge.py` | ✅ 已修 |
| **O-128c** | `PARKED_FOR_REPLAY` 收敛策略 | `strategy_library.json` | ⏸ 未做（需独立定专项，非本轮范围） |

### 6.1 修复后生产验证（真实主链，非干跑）

| 验证点 | 修复前 | 修复后 |
|---|---|---|
| 生产 KB `reconciled=False` 条数 | 22 | **0** |
| 生产 KB `hits` 全 0 条数 | 22 | **0** |
| KB vs archive 217 期逐期命中 | 22 期不一致 | **0 期不一致** |
| 整体 top-8 命中率（n=1085） | 0.5189（假崩塌） | **0.7825**（与归档独立复算逐位一致） |
| 策略命中率（3 条） | 全 0.5189 | **0.7866 / 0.8000 / 0.7568** |
| 因果层 `links` / 裸 p<0.05 / BH q<0.05 | 71 / 44 / 41 | 71 / **0** / **0** |
| 可落地超参提案 `proposals` | 2（伪信号） | **0** |
| `review_hypotheses.json` 信封 | 顶层 `hypotheses` 恒 `None` | `keys=['schema_version','published_at','producer','data']`，`data.count=4`，`categories={'strategy':0,'hyperparam':3,'kg':1}` |
| 链序 | `continuous_review` 排在 `data_fetch` 之后、`reconcile_archive` 之前 | `data_fetch(0) → process_monitor(1) → reconcile_archive(2) → continuous_review(3) → evaluation(4)`，日志 `[自动化复盘] continuous_review.enabled=true, 已插入主链(reconcile_archive 之后)` |
| KG 归因新鲜度门 | 无（把 74 天前的 `2026-08-19T19:32:29` 当"上一日"消费） | 日志 `[复盘→KG致用] kg_attribution 已过期(age=1780.64h > 36.0h) -> 不折回 KB` |

二次运行幂等：`{'new_inferences': 0, 'backfilled': 0, 'new_data_events': 0}`（回补已生效后不再重写）。生产 KB md5 `8e446797...` → `3d089a36...`，备份 `backups/20261101_235754_review_kb/`。

---

## 7. 复现命令（全部只读）

```bash
cd /f/PL5
# ① KB vs archive 命中一致性（应输出 22 期不一致）
python -c "
import json
kb={json.loads(l)['period']:json.loads(l) for l in open('logs/review_kb/inference_log.jsonl',encoding='utf-8') if l.strip()}
arc=json.load(open('data/archive/prediction_archive.json',encoding='utf-8'))
P=('wan','qian','bai','shi','ge')
bad=[(p,sum(float((e['hits'].get(x) or {}).get('top8',0) or 0) for x in P),sum((kb[p].get('hits') or {}).values()))
     for p,e in arc.items() if e.get('reconciled') and e.get('hits') and p in kb
     and [float((e['hits'].get(x) or {}).get('top8',0) or 0) for x in P]!=[float((kb[p].get('hits') or {}).get(x,0) or 0) for x in P]]
print(len(bad)); print(bad[:5])"

# ② 信封不匹配
python -c "
import json;d=json.load(open('logs/research_inputs/review_hypotheses.json',encoding='utf-8'))
print('顶层=',d.get('hypotheses'),' data内=',len((d.get('data') or {}).get('hypotheses') or []))"

# ③ KG 归因停更
python -c "
import json;print(json.load(open('logs/review_kb/kg_attribution.json',encoding='utf-8'))['generated_at'])"
```

---

## 8. 审计结论

- **用户问的「有没有复盘」**：对账有、逐期事实复盘有；**「差异根源」这个核心诉求没有**。
- **更要紧的是**：系统当时把「未对账」当「全错」，正在产出方向明确、统计"显著"（p=0）、且**已生成可落地超参提案**的伪信号。这不是"没做"，是"做错了"。
- **幸运的是**：两条消费链都被下游门挡着（科研复核因 O-127 从未执行；`lockable` 提案只进科研台账、不写生产模型），所以**尚未污染生产参数**。
- **优先级判断**：O-126 属"产生伪信号"，虽未穿透，但只要 O-127 被修好就会立刻穿透——**两处必须同批修，不能只修 O-127**。

### 8.1 修复后状态（2026-11-02）

- **三项已全部根治并在真实主链验证通过**（见 §6.1）。伪信号源头已断：`proposals` 由 2 条伪提案 → **0**，`BH q<0.05` 由 41 → **0**。
- **仍未建（§4 能力缺口）**：逐期"为什么这个号没进 Top-8"的物理归因。已确认设施存在（`kg_attribution.json` 的 `model_position_hit_matrix` / `explain.trace`），修复后已恢复产出（`real_coverage=1302`、`matrix_n=6`、`trace_n=43`），但**"归因到哪个模型/特征导致错"仍只是矩阵陈列，不是因果推断**。这一层要真正回答，需要独立专项（含反事实重跑），不在本轮范围。
- **遗留观察**：`PARKED_FOR_REPLAY` 4865 条只进不出（O-128c），需独立收敛策略。
