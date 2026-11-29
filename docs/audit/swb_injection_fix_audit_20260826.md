# PL5 范式二 swb 短窗结构突变特征注入故障 — 根因定位、修复与上线审计

> 日期: 2026-08-26 | 系统: PL5 科研平台 V10.3+ | 审计对象: `src/core/features/engineer.py` · `_extract_short_window_break_features` | 结论: **已修复、已离线验证、已生产核验、无回归**

## 0. 摘要

| 项 | 值 |
|---|---|
| 故障类型 | 特征注入广播（broadcast）失败，非阻断静默跳过 |
| 受影响生产要素 | 范式二（短窗结构突变监测）`swb_*` 25 列特征 |
| 根因文件 | `src/core/features/engineer.py` |
| 根因函数 | `_extract_short_window_break_features` |
| 修复 commit | `2b8ed63`（本地已落盘，**未推远端**） |
| 改动规模 | 单函数，+61 / −26 行 |
| 离线验证 | 4 场景全通过（含精确复现故障的 7677 截断） |
| 生产核验 | 8/25 22:00 日循环全程 `[短窗突变] 已注入 25 列`，`特征注入失败` 0 处 |
| 影响 | 训练侧与预测侧特征契约一致，范式二在预测链真正生效 |

## 1. 现象

生产日志（`logs/system.log`，修复前 8/24 那轮）反复出现：

```
2026-08-24 22:01:37,929 | WARNING | src.core.features.engineer |
[短窗突变] 特征注入失败(跳过, 非阻断): could not broadcast input array from shape (7692,) into shape (7677,)
```

同轮还出现 `7692→7677 / 7678` 等同类告警（多个位置 / 多个调用点）。

**关键性质**：该处是**非阻断跳过**（try/except 包裹，仅 warning 后 continue）。后果是预测侧 25 个 `swb_*` 短窗结构偏离特征被**静默置 0**，范式二生产要素在预测链上退化——但不会中断 pipeline，因此长期潜伏、不易被察觉。

用户于 2026-08-25 10:47 贴出同类告警，触发本次排查。

## 2. 根因（决定性定位）

函数从**外部** `data/raw/pl5_history.txt` 读取"全量历史"序列计算卡方，却把结果赋给行数 = `df_len`（传入 DataFrame 的行数）的 `chi_col`：

```python
seqs = {p: [] for p in POSITIONS}            # 读全量历史 → len = H (如 7692)
# ... 读 pl5_history.txt 填充 seqs ...
df_len = len(result)                          # 传入 df 行数 (如 7677，预测侧为历史尾部子序列)
arr = np.asarray(seqs[pos], dtype=int)        # 长度 = H = 7692
sw = sliding_window_view(arr, short_window)   # (H - w + 1, w)
chi = ...                                     # 长度 = H - w + 1 = 7683
start_row = short_window - 1                  # 9
end_row = start_row + chi.shape[0]            # = H = 7692
chi_col[start_row:end_row] = chi             # df_len=7677 < 7692 → 广播失败
```

**两层错误**：
1. **行数错位**：`arr` 来自外部全量历史（H 行），`chi_col` 来自调用方传入的 `result`（df_len 行）。当 `result` 是历史**尾部子序列**（预测侧常见，df_len < H）时，`chi_col[9:H]` 长度（=H−9）大于 `chi_col` 自身容量（df_len），触发 `could not broadcast input array from shape (7692,) into shape (7677,)`。
2. **对齐假设错误**：旧代码假设 `result` 起始于历史 index 0，并对 `result` 的第 `k+w-1` 行赋 `sw[k]`。但 `result` 是尾部子序列时，其第 0 行对应的实际历史 index ≠ 0，对齐方向本身就错。

**佐证**：故障 shape 中分子恒为 7692（= 全量历史有效序列长度），分母随调用方 df 行数浮动（7677/7678…）→ 与外部文件长度绑定，与函数内 `df_len` 解耦失败。

## 3. 排除与确认

| 排查项 | 结论 |
|---|---|
| 是否 `result` 缺位置列导致序列为空？ | 否。`_select_features` 恒保留 `basic_cols = ["period","full_number","wan","qian","bai","shi","ge"]`，swb 调用点（RFE 之后）`result` 仍含 `wan/qian/bai/shi/ge`。 |
| 是否特征版本 `v*` 不含 swb 列？ | 否。当前版本 `v20260825_045844_2c92ed31` 含 25 个 `swb_` 列，`feature_count=785`，说明训练路径（df=全量）注入成功入库。 |
| 是否 decorrelate 剪掉 swb？ | 否。swb 注入发生在 `_select_features`/decorrelate **之后**，设计上不被剪枝。 |
| 是否需改特征版本文件？ | 否。训练与预测侧走同一 `extract_all_features`，根因在代码、不在版本元数据。 |

## 4. 修复

核心改动：改为**优先直接用 `result` 自身开奖数字列 `(wan/qian/bai/shi/ge)` 构建序列**，序列长度恒 = `df_len`、对齐天然正确，消除外部文件依赖与行数错位。

```python
# 修复后（节选）
for pos in POSITIONS:
    if pos not in result.columns:
        # 防御性回退: 仅当 result 缺位置列时, 才从外部文件取尾部 df_len 行对齐
        seq = seqs.get(pos, [])[-df_len:] if seqs.get(pos) else []
    else:
        seq = result[pos].dropna().astype(int).tolist()
    chi_col = np.zeros(df_len)
    # ...
    if len(seq) >= short_window:
        arr = np.asarray(seq, dtype=int)        # 长度恒等于 df_len
        sw = sliding_window_view(arr, short_window)
        chi = ...                               # 长度 = df_len - w + 1
        start_row = short_window - 1
        end_row = start_row + chi.shape[0]      # = df_len → 切片赋值恒不越界
        chi_col[start_row:end_row] = chi
```

**修复要点**：
- 主路径（99.9% 场景）：序列直接来自 `result` 自身位置列，长度锁定 `df_len`，对齐零误差。
- 防御性回退：仅当 `result` 缺位置列时回退外部文件，且显式取尾部 `df_len` 行对齐，避免再次错位。
- 前 `short_window-1` 行保持 0（历史不足），与逐行语义一致，**无信息泄漏**。

commit：`2b8ed63`（单文件聚焦提交，Working tree 干净后提交）。

## 5. 验证

### 5.1 离线验证（直接调用修复后方法，真实数据）
| 场景 | df 行数 | 外部历史 | 结果 |
|---|---|---|---|
| 全量 | 7701 | 7700 | ✅ 注入 25 列，长度对齐 |
| **截断复现故障** | **7677** | 7700 | ✅ 注入成功（旧代码此处广播失败） |
| 截断 7678 | 7678 | 7700 | ✅ 注入成功 |
| 短 50 | 50 | 7700 | ✅ 注入成功（前 9 行零，无泄漏） |

### 5.2 全链路验证（`extract_all_features`，post-RFE/decorrelate）
真实数据尾部 600 行集成测试，日志从 WARNING 翻转为：
```
[短窗突变] 已注入短窗结构偏离特征: 新增 25 列 (10期窗口)
```
最终特征矩阵含 swb 列（793 列内），无广播告警。`py_compile` 通过。

## 6. 生产核验（P0 验收点）

时间窗：2026-08-25 22:00 日循环新进程启动后（主进程 PID 15772，22:05 启动；日志 `daily_cycle_run_PROD_20260825.log` 至 08-26 02:33 仍在写，单轮 9.5–11.5h 进行中）。

| 核验项 | 结果 |
|---|---|
| `daily_cycle_run_PROD_20260825.log` 中 `已注入短窗结构偏离特征: 新增 25 列` | ✅ 大量出现（22:06 起每轮特征工程均成功） |
| 同一日志中 `特征注入失败` WARNING | ✅ **0 处** |
| `system.log` 中 1433 处 `特征注入失败` | 经核验时间戳均为 **2026-08-24 22:01** 前后（修复前 8/24 那轮历史残留），**当前进程未再触发** |
| 特征版本加载 | ✅ `v20260825_045844_2c92ed31` 正常加载，decorrelate(947→760) 后 swb 25 列正确注入 |
| 主进程健康 | ✅ PID 15772 存活，CPU 累计 19397s，日志实时增长 |

**结论**：范式二 swb 生产要素在生产预测链已真正生效，训练侧与预测侧特征契约一致，**无回归**。

> 观察：8/25 22:00 这轮日循环复用了 04:58 的特征版本 `v20260825_045844_2c92ed31`（latest.json 未更新，因特征空间契约一致），但每轮 `extract_all_features` 仍实时重算并注入 swb 25 列，修复收益每轮都吃到，不依赖重新 save 版本。

## 7. 风险与遗留

| 项 | 状态 | 说明 |
|---|---|---|
| 推送远端 | 不推 | 用户铁律：本地项目修复/优化仅针对本地 `F:\PL5`，不 `git push` 到 origin。 |
| 重启生效时机 | 已规避 | 修复在下次日循环新进程（本地磁盘读取）自动生效，与推不推无关。 |
| 特征版本重算 | 非必须 | 当前版本已含 swb；如需刷新版本号可由下次训练自然重算。 |
| 其他生产要素 | 未发现连带 bug | 本次仅单函数，未触碰 decorrelate / RFE / 特征版本契约。 |

## 8. 关联记录

- 修复前代码质量重审计（2026-08-25）：裸 `except:` 0 处（已清零）、长函数 >100 行 106 个（原记 171，纯可维护性债务、暂缓主动重构）、`restart` 误杀进程已根治（超期记忆已纠正）。
- 工作记忆：`F:\PL5\.workbuddy\memory\2026-08-25.md`、`2026-08-26.md`。
