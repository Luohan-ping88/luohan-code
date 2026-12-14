# 回归测试覆盖补齐报告 — 2026-12-14（Asia/Shanghai）

> 交付物随当次改动一起提交推送。报告自 SHA：**远端 HEAD 以 `git rev-parse origin/main` 实测为准**。
> 管辖技能：`.trae/skills/pl5-cloud-coverage/SKILL.md`（云端副本回归覆盖补齐例行流程）。

## 0. 工作目录校验（最高优先级，先于一切代码操作）

| 项 | 结果 | 证据 |
|---|---|---|
| 仓库根 | `F:/cloud/luohan-code` | `git rev-parse --show-toplevel` → `F:/cloud/luohan-code` |
| 起始 HEAD | `1668a05` | `git rev-parse HEAD` |
| 起始 origin/main | `1668a05` | `git rev-parse origin/main`（`git fetch origin main` 后） |
| 工作区运行态脏文件 | 存在但不入库 | `data/`、`models/`、`deliverables/` 下日循环产物，按规范只显式列出测试/报告文件提交 |
| `F:\PL5` 触碰 | 无 | 全程未读/改/建/删 `F:\PL5`，未在 `F:\PL5` 执行 git |

结论：**环境可用**，所有操作均在 `F:\cloud\luohan-code` 内完成。

## 1. 审查的提交（近 10 天并入 main 的非文档提交）

`git log --since=2026-12-04`，过滤 `docs/`、`test/`、`chore/` 后，逐项确认是否有对应测试：

| SHA | 日期 | 提交 | 是否已有测试 | 本次处理 |
|---|---|---|---|---|
| `09c028f` | 2026-12-14 | fix(observability): 熔断 reason 区分「动作无效」与「验证未通过」 | ✅ 同提交已加 `test_breaker_reason_separates_failed_from_ineffective` | 模块级 coverage 发现 `action_verifier.py` 另有 19 行降级/异常分支未覆盖 → **本次补测目标** |
| `1b0643c` | 2026-12-13 | feat(calibration): 重拟合写入健康自检 `_diagnostics` | ✅ 2026-12-13 已覆盖（`8927739`） | 跳过 |
| `73677d3` | 2026-12-13 | fix(calibration): `_collect_samples` 坏期不再半写入 | ✅ 2026-12-13 已覆盖 | 跳过 |
| `10dc0a3` | 2026-12-12 | fix(calibration): 对账后自动重拟合校准矩阵 | ✅ 2026-12-12 已覆盖（`7c51006`） | 跳过 |
| `8715f91` | 2026-12-12 | fix(fusion): R-N4 min-floor 对 identity 透传豁免 | ✅ 已有测试 | 跳过 |
| `ecdbdeb` | 2026-12-11 | fix(observability): M2 影子退化裁决无效日志降 WARNING | ✅ 同提交新增 `tests/unit/test_shadow_invalid_log_severity.py`（5 例） | 复核通过，无需补测 |
| `b97ee21` | 2026-12-10 | fix(archive): 新增内部断号升级为对账 FAIL | ✅ 2026-12-10 已覆盖（`2f753c0`） | 跳过 |
| 更早（`a03a6d5` 系列 / `4b9c6a6` / `271d817` / `87a5919` 等） | 2026-12-04 ~ 12-09 | archive 稳定性审计 / 断号降噪 / 断号闸门 / uncertainty 兜底 | ✅ 已在 12-06 ~ 12-09 各轮覆盖 | 跳过 |

结论：自上一轮覆盖补齐（覆盖到 `1b0643c`）以来，唯一新增生产提交 `09c028f` 的**新增分支本身已带测试**；但其所在模块 `src/core/supervisor/action_verifier.py` 仍有 19 行降级/异常分支未覆盖，是本轮最有价值的补测目标。

## 2. 覆盖率前后对比

**测量口径**（与历史报告一致，便于横向比较）：

```
$env:PYTHONPATH="F:\cloud\luohan-code"
python -m pytest tests/unit/test_action_verifier.py tests/unit/test_auto_action_phase_wiring.py \
  --cov=src --cov-report=term-missing:skip-covered -q
# 在输出中筛 src/core/supervisor/action_verifier.py 行
```

> 说明：`--cov=src.core.models.<module>` 会报 "No data collected"，故用 `--cov=src` 目录级再 grep 目标模块（项目已知坑，见技能 references）。

| 测量点 | commit | 语句 | 覆盖 | 缺失行（term-missing） |
|---|---|---|---|---|
| 基线（补测前） | `1668a05`（起始 origin/main） | 206 | **91%** | `46-48, 70, 76-77, 98-99, 113-114, 123, 140, 150, 159, 170, 195, 198-199, 347`（共 19 行） |
| 补测后 | `cbd23a1`（测试提交） | 206 | **99%** | `76-77`（仅剩 2 行，防御性 `except`，见 §5） |

净闭合：**17 行**（91% → 99%）。

## 3. 新增测试与结果

新增 **13 个测试**，全部落在 `tests/unit/test_action_verifier.py`（文件测试数 24 → 37）。**未修改任何生产逻辑**；所有断言均为具体行为契约值，非「不抛错」。

| 测试类/用例 | 覆盖的生产行 | 断言的真实契约 |
|---|---|---|
| `TestReadJsonDegrade::test_missing_file_returns_empty` | 48 | 缺失文件 → `{}`（fail-open） |
| `TestReadJsonDegrade::test_corrupt_file_returns_empty` | 46-47 | 损坏 JSON → `{}`，不向上抛 |
| `TestCycleGapEdgeCases::test_iso_fallback_mixed_tzinfo` | 98-99 | 一端 tz-aware 一端 naive：`cycle_gap("2026-11-22T01:00:00+08:00", "2026-11-21T01:00:00") == 1` |
| `TestCycleGapEdgeCases::test_multi_year_jump` | 113 | 跨年跳 >1 年：`cycle_gap(2028001, 2026365) == 368`（`(cy-by)*366 - b_issue + c_issue`） |
| `TestCycleGapEdgeCases::test_non_seven_digit_ints` | 114 | 非 7 位整数直接差：`cycle_gap(105, 100) == 5` |
| `TestTsGeDegrade::test_either_none_returns_none` | 70 | `_ts_ge(None, None) / (now, None) / (None, now)` 均 → `None` |
| `TestVerifyActionDegrade::test_validate_signal_missing_state` | 123 | 无 `signal_gate_state.json` → `("failed", "信号门状态缺失…", {})` |
| `TestVerifyActionDegrade::test_validate_signal_missing_verdict` | 140 | 状态存在但无 `verdict` → `("failed", "…缺少 verdict…", evidence)`，且 `evidence["edge_detected"] is False` |
| `TestVerifyActionDegrade::test_collect_more_data_missing_state` | 150 | 无 `data_version.json` → `("pending", "数据版本状态缺失…")` |
| `TestVerifyActionDegrade::test_collect_more_data_unparseable_period` | 159 | `latest_period="not-an-int"` → `("pending", "期号不可比较…")`，`evidence["latest_period"] == "not-an-int"` |
| `TestVerifyActionDegrade::test_incremental_retrain_missing_log` | 170 | 无 `model_version_log.json` → `("pending", "模型版本日志缺失…")` |
| `TestVerifyActionDegrade::test_unknown_action_not_applicable` | 195 | 未知动作 → `("not_applicable", "…no_such_action…无验证口径", {})` |
| `TestVerifyActionDegrade::test_verifier_exception_degrades_to_pending` | 198-199 | verifier 抛 `RuntimeError("disk full")` → `("pending", "验证异常(降级 pending): disk full", {})`（monkeypatch `av._VERIFIERS`） |
| `TestCycleDedup::test_pending_already_checked_this_cycle_is_skipped` | 347 | `last_check_cycle == current_cycle` 的 pending 项不重验：状态保持 `pending`、计数不增、`last_verify is None` |

## 4. 验证结果（补测后 / 推送对齐后各跑一次）

| 检查 | 命令 | 结果 |
|---|---|---|
| 相关测试全量 | `pytest tests/unit/test_action_verifier.py tests/unit/test_auto_action_phase_wiring.py` | **42 passed**（37 + 5），16.12s |
| 覆盖率（目标模块） | 同上 `--cov=src --cov-report=term-missing:skip-covered` | `action_verifier.py` **99%**，miss 仅 `76-77` |
| O-8 生产零写入哨兵 | pytest 会话结束自动打印 | **硬失败项 0 / 共享写槽追加 0 / 观察 0** ✅ |
| 静态检查 | `python -m ruff check tests/unit/test_action_verifier.py src/core/supervisor/action_verifier.py` | `All checks passed!` |
| 工作目录边界 | `python scripts/guard/workdir_boundary.py` | `ok=true`，`staged_count` 干净 |

> **O-8 并发写入说明（重要）**：本轮执行期间，生产日循环 `scripts/run_cloud_daily_cycle.py`（PID 12360，07:56 启动，仍在运行）并发写入生产台账。会话期间若恰好撞上其写盘，哨兵会把这些**非测试来源**的变更记为 hard。实测：一次 26s 跑抓到 13 项 hard、一次 4s 跑抓到 1 项（`models/adaptive_lr_state.json`），均为日循环写入而非测试污染（测试全部走 `tmp_path`，不写 `data/`/`models/`/`logs/`）。通过在日循环计算静默期重跑，两次均获得 **硬失败 0** 的干净读数。**未 kill 任何生产进程**。后续覆盖任务建议避开日循环运行窗口或先确认该进程已结束，以获得稳定的 O-8 读数。

## 5. 提交 SHA 与推送记录

| 提交 | 类型 | SHA（远端） | 说明 |
|---|---|---|---|
| 测试 | `test(action_verifier)` | `cbd23a1` | 13 例降级/异常/去重测试，+130 行 |
| 报告 | `docs(report)` | **远端 HEAD 以 `git rev-parse origin/main` 实测为准** | 本报告 |

推送协议：本地先 commit（`0120a16`），`git push origin main` 挂起（凭据 helper `manager`，项目已知坑）→ 改用 GitHub API `push_files`（owner `Luohan-ping88` / repo `luohan-code` / branch `main`）→ `git fetch origin main` + `git reset --soft origin/main` 对齐 → `git diff origin/main -- tests/unit/test_action_verifier.py` **为空**（字节无损）→ 对齐后重跑 42 测试 + O-8 + ruff + guard 全过。

## 6. 未覆盖遗留项（诚实声明）

1. **`action_verifier.py` 第 76-77 行**：`_ts_ge` 的 `except Exception: return None`。在正常输入下不可达——`_parse_ts` 只返回 `datetime | None`，`None` 已被第 69 行提前拦截；混合时区由第 72-74 行剥离后再比较，不会触发 `TypeError`。该分支是防御性兜底，可通过 monkeypatch 强制比较抛错来覆盖，但价值低，**本轮保留为已知不可达防御代码**。
2. **跨会话遗留（来自 2026-12-13 报告，本轮未触碰）**：
   - `calibration_matrix.py` 的 `__main__` CLI（408-417）——触发即写生产 `models/calibration_matrix.json`，违反 O-8，需先做 CLI 入口重构（`main(archive_path, save_path) -> int`）才能用 tmp_path 端到端测试，属生产重构，单列。
   - `refit_default` 的 `records` 包装分支——生产归档实际为扁平结构，该分支不可达，不制造测试。
   - `src/app/_scheduler_task_handlers.py` 第 1389-1396 行（`task_direction_admission_shadow` 日志接线）——需构造 M2 shadow 卡 + backtester 全套夹具，工作量较大，留待后续专项。
3. **O-8 读数稳定性**：日循环运行期间并发写入会造成哨兵假阳性。本轮通过重跑抓到静默期解决，未做代码改动；长期建议在技能里记录「覆盖任务宜在日循环空闲窗口执行」。

## 7. 下一轮建议

- 优先处理 `_scheduler_task_handlers.py` 1389-1396（若能搭建 M2 shadow 夹具），或先做 `calibration_matrix` CLI 入口重构以解锁 408-417。
- 每轮开始先 `Get-Process python` 确认无 `run_cloud_daily_cycle.py` 在跑，避免 O-8 假阳性浪费重跑。
