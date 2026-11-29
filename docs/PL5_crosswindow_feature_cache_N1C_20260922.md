# PL5 跨窗口特征缓存方案（Task · N-1-C · 2026-09-22）

> 状态：**仅方案 + 前视偏差复检清单，不实施**。
> 背景：N-1 周期 25061.6s（≈6h57m，有记录最长），长极 `deep_strategy_optimization`
> 占 2h37m；实测每窗口 `[特征版本] 已加载` **38 次/窗口**（≈29s × 38 ≈ 18min/窗口 × 5 窗口）。
> 目标：把「同前缀特征的重复抽取」从 38×/窗口 降到 ≤2×，**零数值变更**、**零前视偏差**。

---

## 1. 根因（已重测，非猜测）
- `deep_strategy` 对 15/20/25/30/35 期等多窗口规格 × 多候选配置分别重抽特征；
  每次重抽都触发 `extract_all_features` / `_get_prefix_feature_row`，导致同前缀特征被重复计算 38 次/窗口。
- 注意：**已有安全记忆化**（`src/core/strategy_evaluator.py:824-826`）：
  > 「抽取结果只依赖 target_idx，与 position 无关 → 5 个位置共用同一批前缀，抽取次数 5×W → W。
  > 缓存内容是『对前缀单独抽取』的逐位等价结果，无前视偏差。」
  即**位置维已去重**，但**窗口规格/候选配置维仍各自重抽** → 38× 的来源。

---

## 2. 设计（扩展既有安全记忆化，绝不复活全量矩阵复用）
> ⛔ 铁律（`strategy_evaluator.py:805,1115,305`）：**禁止复用全量特征矩阵的行**
> （`extract_all_features` 无前缀不变性，行 i 依赖 i 之后数据 → 前视偏差）。本方案只记忆化
> 「对前缀单独抽取」的结果，与既有安全模式同构。

### 2.1 缓存键（因果安全核心）
```
cache_key = (feature_version, prefix_hash)
prefix_hash = sha256( pl5_history.txt 行 1..(target_idx-1) 的规范化字节 )
```
- `feature_version` 变 → 键变 → 旧条目失效（契约锁纪律：新特征组默认关，过门才启）。
- `prefix_hash` 随每期开奖数据追加而漂移：旧期前缀不变 → 旧键仍命中（纯记忆化，不引入新信息）；
  新期前缀 → 新键重抽。→ **天然满足前缀不变性**。

### 2.2 存储
- **进程内**：`dict[cache_key] -> feature_row`（最快，覆盖单周期内 38× 复用）。
- **跨周期（可选，下一轮 22:00 复用）**：`analysis/feature_cache/<feature_version>/<prefix_hash>.pkl`，
  键同构；读前校验 `prefix_hash` 匹配才命中。落盘用 `atomic_write_pickle`（已存在）。
- 统一入口：`_get_prefix_feature_row(df_raw, target_idx)` 内查缓存 → 未命中才抽 → 写回缓存。
  调用方（`deep_strategy` 各窗口/配置）**零改动**，只换底层实现。

### 2.3 预期收益
- 窗口内抽取 38× → ≤2×（首抽 + 极少失效）；`deep_strategy` 2h37m → 目标降 30–50%。
- 跨周期 pkl 命中：次日 22:00 冷启可复用历史前缀，进一步降首轮耗时。

---

## 3. 前视偏差复检清单（**启用前必过**，参考 `scripts/research/test_prefix_invariance.py`）
> 该测试存在（`strategy_evaluator.py:131/305/1117` 三处引用）。本方案新增 N-1-C 专属用例。

- [ ] **G0 既有门不退化**：`python scripts/research/test_prefix_invariance.py` 必须仍 **GREEN**
      （证明全量矩阵复用仍被否决、前缀不变性仍成立）。
- [ ] **G1 缓存命中 == 重抽（逐位等价）**：新增 `tests/.../test_feature_cache_prefix_safety.py`：
      对随机历史前缀 H 与 H'=H+一行，断言 `get_features(H)[i] == get_features(H')[i]`（∀ i ≤ |H|）。
      → 缓存返回与重抽**逐位一致**，无泄漏未来信息。
- [ ] **G2 键完整性断言**：单测断言 cache hit 仅当 `(feature_version, prefix_hash)` **全匹配**；
      `feature_version` 变或 `prefix_hash` 变 → 必 miss（不命中过期/错位条目）。
- [ ] **G3 无越界读**：静态 + 运行时断言 `feature[i]` 仅读 `df_raw.iloc[:i]`（行 ≤ i-1），
      禁止引用 `target_idx` 之后行（直接封死前视偏差）。
- [ ] **G4 数值零变更**：cache-on vs cache-off 两轮 `fused_probs` / `top_k` 输出 **diff == 0**
      （用 `test_report_html_injection` 同款字节级回放思路：断言逐位等价）。
- [ ] **G5 提速达标**：断言单窗口抽取 ≤2× 且 `deep_strategy` 墙钟下降；
      若未降或数值漂移 → **回滚**（关 `feature_cache.enabled`）。

---

## 4. 落地与回滚（待拍板）
- 开关：`config/scheduler_config_v8.json["feature_cache"]["enabled"] = false`（**默认关**，新特征/cache 默认关）。
- 分批：先进程内 dict（G0-G5 全绿）→ 再跨周期 pkl（同清单复测）。每批带显式验证点。
- 回滚：开关置 `false` + 删 `analysis/feature_cache/`（pkl 非生产主路径，删除无碍）→ 下一周期 22:00 恢复原行为。
- 部署：改 `.py` 下周期 22:00 生效；不影响运行进程。

---

## 5. 与既有纪律对齐
- 契约锁（`state["feature_cols"]` 171 列）**只叠加不弱化**：缓存不改特征列，仅记忆化抽取结果。
- 自学习族（`conftest._isolate_selflearn_ledgers`）不涉本改动；如波及须同步登记。
- 内存约束（8GB）：进程内 dict 仅存「前缀→feature_row」，量级 = 窗口数×期数，远小于 65 子模型，
  不触内存门；跨周期 pkl 落地，进程内只留热前缀。
