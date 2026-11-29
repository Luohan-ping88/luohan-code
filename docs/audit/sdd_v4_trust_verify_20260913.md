# SDD Spec v4.0 独立核验（trust-but-verify）报告

> **日期**: 2026-09-13（用户「今日全面重新解析」基线）
> **核验方**: 审核确认员 / 主理人独立复测（非 Spec 作者自证）
> **核验口径**: venv `ruff 0.16.0` / `bandit 1.9.4 -c .bandit.yaml` / `pytest 9.1.1`；全部命令在工作区 `F:\PL5` 实测
> **结论**: Spec 基线数字 **主体准确**，但发现 **3 处需修正的偏差**（D1 巨型文件行数过期 / D2 脚本侧安全风险被低估 / D3 pytest 全量未独立复跑）。代码实现前必须先 triage D2。

---

## 1. 基线核验表（Spec 声明 vs 独立复测）

| 指标 | Spec v4.0 声明 | 本会话独立复测 | 判定 |
|------|---------------|---------------|------|
| ruff `src/` 错误数 | 762 | **762**（I001=145/F401=132/RUF012=97/RUF013=72/B008=40…；315 fixable + 190 unsafe） | ✅ 完全吻合 |
| ruff `scripts/` 错误数 | 656 | **656**（BLE001=213/UP031=120/DTZ005=70…；92 fixable + 159 unsafe） | ✅ 完全吻合 |
| bandit `src/` | HIGH=0 / MED=0 / LOW=68~93 | HIGH=0 / MED=0 / **LOW=68**（src 复扫） | ✅ 吻合 |
| pytest 收集 | 613 | **613**（`pytest --co`，336s，exit 0） | ✅ 吻合 |
| pytest 全量 | `611 passed / 2 skipped / 0 failed / 0 errors`（14'01"） | ⚠️ **本会话仅做 `--co`，未独立跑全量** | ⚠️ 未复证（见 D3） |
| 配置 URL 不一致 | `config.json:33` 明文 HTTP vs `src/core/config.py:63-66` HTTPS | ✅ 复测一致（`config.json:33` `http://data.17500.cn/pl5_asc.txt`；`config.py:64` `https://…`） | ✅ 吻合（C-03 事实真实） |
| daily_check 评分 0/100 根因 | F401/I001 被计 P0 致扣负 | ✅ 逻辑成立（需看 `score=100-P0*10-…` 分类表，Phase 3 验证） | ✅ 合理 |

---

## 2. 三处需修正的 Spec 偏差

### D1 — 巨型文件行数 / 路径已过期（影响 C-02 / V-20 / 职责图）

Spec §2.1 / §4 / Q-06 列出的行数与本会话实测不符（文件已增长或被迁移）：

| 文件 | Spec 声明 | 实测 | 偏差 |
|------|-----------|------|------|
| `auto_scheduler_v8.py` | 6169 行 | **6896 行** | +727 |
| `enhanced_predictor.py` | 4230 行 | **4764 行** | +534 |
| `self_learning.py` | 3765 行 | **4157 行** | +392 |
| `api.py` | 1951 行 | **2334 行** | +383 |
| `engineer.py` | 2462 行（路径未注） | **2813 行**，实际在 `src/core/features/engineer.py` | 路径错+行数错 |
| `application_tools.py` | 2471 行（路径未注） | **2838 行**，实际在 `src/tools/application_tools.py` | 路径错+行数错 |
| `advanced_sequence.py` | 1898 行（路径未注） | **2276 行**，实际在 `src/core/models/advanced_sequence.py` | 路径错+行数错 |

→ **建议**：Task-11 职责图与 C-02 行数一律以实测为准；Spec 表需更正。

### D2 — 脚本侧安全风险被严重低估（影响 Q-01 / Q-02 / Phase 1 前置条件，最高优先）

Spec 把 `scripts/` 全部 656 项错误归为「技术债看板，不阻塞日循环」，并只突出 `src/` 的 F821 不存在。**但 scripts 侧有 8 处 `F821`（undefined-name）+ 4 处 `E722`（bare-except）+ 2 处 `S110`（try-except-pass 静默吞）**，这些是**潜在运行时崩溃 / 静默失败类**，不是风格债。

独立复测精确位置（venv ruff 0.16.0，--select F821,F841,E722,S110）：

```
F821  undefined-name（8 处，集中在 2 文件）:
  scripts/optimize_yield.py:78            → Undefined name `ModelConfig`   （疑似漏 import）
  scripts/render_machine_bias_report.py:57 → Undefined name `s`  ×3
  scripts/render_machine_bias_report.py:58 → Undefined name `s`  ×3
  scripts/render_machine_bias_report.py:59 → Undefined name `s`  ×1
E722  bare-except（4 处）:
  scripts/_a2_higher_order.py:24
  scripts/_edge_reexam.py:31
  scripts/deploy/check_environment.py:191
  scripts/utility/auto_backup.py:410
S110  try-except-pass（2 处，test 文件）:
  scripts/test_tech_collection_kg.py:160
  scripts/test_tech_collection_retrieval.py:110
```

**为什么这是 P0 级前置条件**：
- 09-11 生产事故根因正是「被 `except Exception: pass` 吞掉的未定义名」导致知识图谱 graph.db 连续 3 周期归零。ruff `F821` 是该事故的**唯一有效探测器**。
- `render_machine_bias_report.py:57-59` 的 7 处 `s` 未定义，若该行路径被执行将直接 `NameError`；`optimize_yield.py:78` 的 `ModelConfig` 同样。
- Phase 1 机械批（M-01/M-02 F401 import 清理）会**移位行号并可能改动 import 拓扑**，若不在清前先 triage 这些 F821/E722，后续定位会被掩盖。

→ **建议（强制前置）**：进入 Phase 1 之前，先专项 triage 这 8 F821 + 4 E722 + 2 S110：
  1. 确认每个 F821 是否真未定义（vs 动态 `getattr`/globals 注入）——若是真 bug，先修或加 `# noqa: F821` 附理由，绝不让其静默留存；
  2. 4 处 `E722` 改为 `except Exception` + 日志（对齐 X-03 警示牌例外仅限 `log_manager.py`）；
  3. 2 处 `S110` 加 logging。
  此项**不阻塞日循环**（脚本非生产链），但**阻塞 Spec Phase 1 的机械清理批开工**。

### D3 — pytest 全量 611 passed 本会话未独立复跑

Spec Q-04 声明「2026-09-13 全量实测 611 passed / 2 skipped / 0 failed / 0 errors（14'01"）」，并称 09-12 日报「4 failed」为 `daily_check` 正则截断误报。
本会话只独立跑了 `pytest --co`（收集 613，exit 0），**未跑全量**。
→ **建议**：正式验收前，在**低风险窗口**（生产主链空闲或内存 <80%）现场复跑一次全量，确证 611/2/0/0 且 daily_check 报告与之一致。当前时刻（21:55 锚点）生产主链即将/正在拉起（PID 11800，target 2026246，ETA ~04:00-05:15），**不建议此刻跑 14 分钟全量**（内存/CPU 竞争 + 探针占 144MB）。延后至主链完成或白日空闲窗口。

---

## 3. 决策菜单（Q-01 ~ Q-12，含默认建议，待您拍板）

> 标注 ★ 为主理人默认推荐。每项下行为「风险」。

| # | 决策点 | 默认建议（★） | 风险 / 说明 |
|---|--------|--------------|------------|
| **Q-01** | ruff 验收口径 | ★ 锁定 venv 0.16.0 + 在 `ruff.toml` 补 `[lint] select` 精选子集（保留 E/F/DTZ/BLE001/UP/RUF/B/PERF/SIM/ASYNC/TRY/G/LOG/PLW 等目标族，排除纯噪声）。替代：坚持全默认规则，阈值需另拍板 | 子集选错会漏真实问题 → 子集须评审；全默认下 762+656 含大量已 noqa 的 BLE001/DTZ，目标失真 |
| **Q-02** | 机械批执行方式 | ★ 接受 `ruff --fix` 自动批（按模块分区 + 每区独立 commit）+ `unsafe-fixes` 人工逐项审核后合入 | `--fix` 可能扰动 import 顺序 → 每批 pytest 回归；unsafe（UP006/UP045 注解）有语义风险须人工 |
| **Q-03** | 评分口径修正 | ★ 认可（F401/I001/RUF*/UP*/SIM*→P2；真实 P0=语法错/测试失败/凭据泄露/高危），验收线 ≥ 85 | 口径收紧后若真暴露 P0 须清零（V-14）；以「分类正确」优先于「分高」 |
| **Q-04** | pytest 复跑结论 | ★ 接受 Spec 全量基线 611/2/0/0；不装 pytest-timeout；A-02 降级为「防误报加固」；但**另排低风险窗口现场复跑一次**（见 D3） | 若复跑再现 failure 需溯源；当前时刻不宜跑（生产竞争） |
| **Q-05** | `src/ai` 处置 | ★ 归档 `docs/archive/`（保留测试 + deprecated 标注），不删 | 生产零引用但测试有基线；删测试有回归风险；归档须同步改 tests 引用 |
| **Q-06** | 巨型文件深度 | ★ 本期仅轻重构 + 职责图，不做文件级拆分 | 拆分影响主链崩溃恢复语义，需独立评审（v3.1 Q-03 延续） |
| **Q-07** | 配置多源策略 | ★ 仅统一 HTTPS 声明 + 输出配置清单，不合并 Schema | 改 URL 须保持「HTTPS 主源 + HTTP 内容校验回退」语义不变 |
| **Q-08** | 工作区基线提交 | ★ 前置：先归档/删杂项（旧 Spec、`54d93d5`、scratch `_dtz_*`/`__probe__*`）再 `git add -A && commit` 建快照 | 140 untracked 含他人在途工作 → 须先确认不误卷（hunk 级红线）；先快照可回滚 |
| **Q-09** | models/ 堆积 | ★ 本期仅记录现状，不碰（数据治理后置） | 低 |
| **Q-10** | graph.db 二进制 | ★ 加入 `.gitignore`（仅保留初始化种子），不再入库 | 须确保 init 种子可重建 |
| **Q-11** | 验收数值 | ★ 若 Q-01 补 select 子集，目标收紧到 ≤ 300；否则以 650 为保守基线 | 子集后 450 轻易达成，300 更诚实 |
| **Q-12** | 实施节奏 | ★ 逐 Gate 汇报推进（每 Phase 完成即汇报 + 高风险点人工确认） | 节奏慢但符合「审核确认员」偏好；安全优先 |

---

## 4. Phase 1 进入的硬性前置条件（本会话建议）

1. **D2 脚本侧安全 triage 必须先做**：8 F821 + 4 E722 + 2 S110（见 §2）。否则机械 import 清理批会移位行号、掩盖潜在运行时崩溃类缺陷。此项独立于日循环，可立即开工。
2. **D3 全量 pytest 延后**：待生产主链（PID 11800 / target 2026246）完成或白日空闲窗口现场复跑，确认 611/2/0/0。
3. **D1 行数/路径更正**：Task-11 与 C-02 一律以实测为准。
4. **Q-01/Q-04/Q-08 先拍板**：Spec 自述这三项决定 Phase 1 动作与全部验收数字。

---

## 5. 临时核验产物（可复跑，非交付物）

- `F:/PL5/logs/_ruff_src.txt` — ruff src 统计（762）
- `F:/PL5/logs/_ruff_scripts.txt` — ruff scripts 统计（656）
- `F:/PL5/logs/_scripts_safety.txt` — scripts F821/F841/E722/S110 精确位置（本报告 §2 来源）
- `F:/PL5/logs/_pytest_co.txt` — pytest 收集 613

> 注：以上为核验 scratch，可按「清理自己的临时探针」规则在确认后删除；数字已固化于本报告。
