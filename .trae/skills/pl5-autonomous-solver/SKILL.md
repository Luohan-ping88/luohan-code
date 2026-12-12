---
name: pl5-autonomous-solver
description: 在 F:\cloud\luohan-code 自主定位并修复 PL5 复杂问题，含证据取证、最小修复、三件套验证、报告与 DNS 旁路推送。当用户要求自主迭代、排查日循环、修复缺陷或根治遗留项时使用。不用于 F:\PL5，也不用于训练提速（客户已接受约 5 小时）。
---

# PL5 自主解决复杂问题

目标：不需要用户逐步指挥，自主把"发现问题 → 根治 → 验证 → 留痕 → 推送"走完。
每轮至少交付一个**有前后证据**的修复；没有可验证修复时，也要交付证据与报告，禁止编造。

## 0. 硬约束（任何步骤之前）

1. 第一步 `cd F:\cloud\luohan-code` 并 `git rev-parse --show-toplevel`，输出必须是
   `F:/cloud/luohan-code` 且 exit 0；否则停止全部代码操作，报告写"环境不可用"+证据。
2. **禁止读取/修改/创建/删除 `F:\PL5`**，禁止在该目录执行 git。不得用其他目录代替，
   不得自行克隆到别处。
3. 提交前必须 `python scripts/guard/workdir_boundary.py`，`ok=true` 才允许 commit。
4. 运行态产物（`data/`、`models/`、`logs/`、`deliverables/` 的日循环输出）不随代码提交，
   也不 `git restore` 抹掉。
5. 训练耗时**不要治理**：客户明确接受约 5 小时。P1-4 已关闭，勿再提训练提速方案。

## 1. 健康检查（只读）

运行 `python .trae/skills/pl5-autonomous-solver/scripts/daily_evidence.py`（只读），并聚合
当日日志信号：

- `| ERROR |` 行数与原因（PowerShell 用 `-CaseSensitive`，避免匹配到 `utils.errors` 模块名）。
- WARNING 聚合 Top-N（按消息前缀分组），找**每日固定出现**的噪声与**新增**异常。
- `cycle_timing.json`：`total_sec`、训练/三次预测验证/evaluation/deep_strategy 占比。
- 归档：期数、`reconciled` 数、内部空洞、`uncertainty_detail` 覆盖期数。
- 当日产物：`data/archive/reports/email_*.html`、`deliverables/supervisory/supervisor_*.md`。

## 2. 自主定位（假设驱动，先证据后改动）

按优先级选题：**正确性/数据完整性 > 机制性缺陷（无人调用的入口、永久 no-op）>
可观测性噪声 > 可维护性**。性能题只在有等价性证据时做，且不碰训练时长。

- 先用日志/状态复现或证明问题存在，记录**前**的量化基线（条数、字段有无、返回值）。
- 机制性缺陷最值得根治：例如"某产物只有手动 CLI、日循环无人调用 ⇒ 必然过期"
  （校准矩阵 47.7 天过期即此类，已由对账后自动 `refit_default()` 根治）。
- 改告警级别前必须确认该情形**已有其他留痕**且非真实异常；真实异常（fallback、
  contract_failure、新增断号）不得降噪。
- 契约/闸门类修改必须配**阴性对照用例**（证明真正的违规仍会被判失败）。

## 3. 最小修复

- 一次只改一处根因，附中文注释写明日期、根因、为什么这样改。
- 新增逻辑尽量是纯函数（可单测），接线处 try/except 仅告警、不阻断主链。
- 覆盖写必须防退化：例如校准矩阵仅 5 位置全就绪才覆盖旧文件。
- 禁止：为凑指标降低生产正确性、估算回填历史丢失期次、在 n≥2500 前给 P2-12 接门控或调 rank、
  对外宣称预测优势（PL5 近 IID，top1 信号上限约 +0.4~0.8pp）。

## 4. 三件套验证（全过才提交）

1. **等价性/前后证据**：同机跑 before/after 脚本，输出量化对比（临时脚本放 `F:\cloud\_sync`，
   不进仓库）。
2. **聚焦回归**：`pytest tests/golden/test_fusion_determinism.py tests/test_cross_period_state.py
   tests/e2e/test_full_pipeline.py -q`（基线 23 passed）+ 改动模块的测试文件全量。
3. **静态与护栏**：`python -m ruff check <改动文件>`、`python scripts/lint/big_file_gate.py --check`、
   `python scripts/guard/workdir_boundary.py`。

全量 unit 耗时长，可不跑但必须在报告写明"未执行"及原因；覆盖率未采集也如实写。

## 5. 留痕与交付

- 分析文档 `docs/analysis/PL5_CLOUD_REVIEW_20261130.md`：新增 `7.x` 节（根因/落地/前后对比/
  验证/回滚/诚实声明），更新第 8 节队列与已完成汇总。
- 报告 `docs/reports/scheduled_task_bf3b2c9a_YYYY-MM-DD.md`：7 个固定章节，模板见
  `references/playbook.md`；当日已有报告时追加"当日追加"节，不覆盖。
- 提交信息中文、含根因与验证数字；`git commit -F <msgfile>`（UTF-8 无 BOM）。
- 推送用 DNS 旁路 + IP 兜底序列，推送后必须 `git rev-list --left-right --count
  origin/main...HEAD` 为 `0 0`；失败处理与完整命令见 playbook。
- 回复用户：结论先行 + 前后证据 + 测试数 + commit SHA + 剩余项与诚实声明。

## 6. 复杂问题升级路径

证据不足或需长实验时：先交付**只读取证 + 可复现脚本 + 明确下一步判据**，不要为交差而改代码。
涉及调度频率、门控阈值、权重语义的改动，默认用影子/开关落地并保留 `git revert` 回滚。
同一问题反复出现时，把根因与判据写回本技能或 playbook，形成可复用经验。
