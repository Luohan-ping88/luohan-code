# 回归测试覆盖补齐报告 — 2026-12-15（Asia/Shanghai）

> 交付物随当次改动一起提交推送。报告自 SHA：**远端 HEAD 以 `git rev-parse origin/main` 实测为准**（本轮实测受限，见 §5 网络说明）。
> 管辖技能：`.trae/skills/pl5-cloud-coverage/SKILL.md`。

## 0. 工作目录校验（最高优先级，先于一切代码操作）

| 项 | 结果 | 证据 |
|---|---|---|
| 仓库根 | `F:/cloud/luohan-code` | `git rev-parse --show-toplevel` → `F:/cloud/luohan-code` |
| 起始 HEAD | `fe79f61` | `git rev-parse HEAD` |
| 起始 origin/main | `fe79f61` | `git rev-parse origin/main` |
| 工作区脏文件 | 仅运行态产物，不入库 | `data/`、`models/`、`deliverables/` 下日循环产物；本轮只显式提交测试与报告文件 |
| `F:\PL5` 触碰 | 无 | 全程未读/改/建/删 `F:\PL5`，未在其内执行 git |

结论：**环境可用**，所有代码操作均在 `F:\cloud\luohan-code` 内完成。

## 1. 审查的提交（近 10 天并入 main 的非文档提交）

`git log --since=2026-12-06`，过滤 `docs/`、`chore/`、纯 `test/` 后逐项确认：

| SHA | 日期 | 提交 | 是否有对应测试 | 本轮处理 |
|---|---|---|---|---|
| `f8e0c96` | 2026-12-15 | fix(observability): O-35 策略权重清空告警补 caller | ⚠️ 仅覆盖 happy path（caller 正常取到）；`currentframe()==None` 与 `f_back is None` 两条兜底分支**未覆盖** | **补 2 例** |
| `1d2dc92` | 2026-12-14 | fix(observability): 6 处静默吞异常改 `[silent-except]` debug 留痕 | ❌ 只加了**静态文本守卫** `test_no_silent_except`；6 处运行时降级分支一条都没被执行 | **补 8 例** |
| `6a5e42e` | 2026-12-14 | feat(guard): 日循环触发器看门狗 | ✅ 8 例，`cycle_trigger_watchdog.py` 语句覆盖 **98%**（仅剩 `__main__` guard） | 无需补测 |
| `fe79f61` | 2026-12-15 | test(scheduler): P1-3 任务图契约 | ✅ 测试提交自身 | 无需补测 |
| `09c028f` | 2026-12-14 | fix(observability): 熔断 reason 区分动作无效/验证未通过 | ✅ 2026-12-14 已覆盖（`cbd23a1`） | 跳过 |
| `1b0643c` / `73677d3` | 2026-12-13 | calibration 健康自检 / `_collect_samples` 修复 | ✅ 2026-12-13 已覆盖（`8927739`） | 跳过 |
| `10dc0a3` / `8715f91` / `ecdbdeb` / `b97ee21` | 2026-12-10~12 | calibration 重拟合 / fusion min-floor / M2 日志降级 / 断号 FAIL | ✅ 各自已带测试（`7c51006`、`test_shadow_invalid_log_severity`、`2f753c0`） | 跳过 |

结论：本轮唯一实质缺口 = **`1d2dc92` 的 6 处 `[silent-except]` 降级行**（改完只做了文本互锁，运行时从未执行）与 **`f8e0c96` 的 caller 取栈两条兜底分支**。

## 2. 覆盖率前后对比

**测量口径**（与历史报告一致）：

```
$env:PYTHONPATH="F:\cloud\luohan-code"
python -m pytest tests/unit/test_silent_except_degrade_paths.py \
  tests/unit/test_o42_predictor_snapshot_restore.py tests/unit/test_no_silent_except.py \
  tests/unit/test_fusion_ledger_aggregation.py tests/unit/test_experience_replay.py \
  tests/unit/test_supervisor_sweep_wiring.py tests/unit/test_auto_action_sweep_wiring.py \
  --cov=src --cov-report=term-missing:skip-covered -q
# 输出中筛 5 个目标模块行
```

> 项目已知坑：`--cov=src.<module>` 会报 “No data collected”，必须目录级 `--cov=src` 再筛行；`scripts/guard/` 需单独 `--cov=scripts/guard`。

| 测量点 | commit | `_scheduler_task_handlers` | `fusion/ledger` | `experience_replay` | `_predictor_weight_mixin` | `replay_gate` |
|---|---|---|---|---|---|---|
| 基线 | `fe79f61` | 3%（miss 886/910） | 31%（134/193） | 20%（317/395） | 8%（661/717） | 未被导入（未采集） |
| 补测后 | `1528bb2`（= 远端 `ae8361e`） | **12%**（804/910） | **42%**（111/193） | **25%**（297/395） | **10%**（642/717） | **22%**（88/113） |

**目标行级闭合：6/6**（`1d2dc92` 新增的每一处 debug 留痕都被真实执行），另闭合 `f8e0c96` 的 `_predictor_weight_mixin.py:386-387`（取栈 except）。

## 3. 新增测试与结果

新增文件 [test_silent_except_degrade_paths.py](../../tests/unit/test_silent_except_degrade_paths.py)：**10 例**。未修改任何生产逻辑；`tests/unit/test_o42_predictor_snapshot_restore.py` 保持原样（最终未改动），断言均为具体契约值。

| # | 用例 | 覆盖行 | 断言的真实契约 |
|---|---|---|---|
| 1 | `test_ledger_append_non_mapping_record_never_raises` | `fusion/ledger.py:333-337` | `dict(record)` 都失败时：不抛、缓冲区不变、不落盘；debug「回填失败」+ WARNING「台账序列化失败」双留痕 |
| 2 | `test_retry_sleep_failure_is_swallowed_and_retry_continues` | `experience_replay.py:380-385` | sleep 抛错仍完成重试：`meta == {"attempts": 2, "snapshot_ok": False, "snapshot_retried": True}`，run_logger 收到「重试 2 次仍失败」，debug「sleep 失败」 |
| 3 | `test_log_swallows_broken_run_logger` | `replay_gate.py:200-204` | run_logger 写入抛错：不抛、消息确已尝试、debug「run_logger 写入失败」 |
| 4 | `test_log_unknown_level_falls_back_to_info` | `replay_gate.py:199` | 未知 level → 回落 `info`，消息送达 |
| 5 | `test_fusion_cfg_ledger_dir_injection_failure_returns_cfg` | `_predictor_weight_mixin.py:509-512` | 注入失败仍**返回同一 cfg 且入缓存**（fail-open），debug「ledger_dir 注入失败」 |
| 6 | `test_supervisor_sweep_bad_snapshot_degrades_to_unknown` | `_scheduler_task_handlers.py:801-810` | 快照损坏 → `payload == {"rc":0,"overall":"UNKNOWN","verdicts":{},"next_action":None}`，且 `return True`（非阻断） |
| 7 | `test_auto_action_sweep_bad_state_degrades_to_empty_payload` | `_scheduler_task_handlers.py:898-905` | 状态损坏 → payload 9 个字段全为空/False（不伪造数值），`return True` |
| 8 | `test_supervisor_sweep_happy_path_still_reports_verdicts`（反向） | 同上正常路径 | 快照合法时输出 `overall=WARN`、`verdicts={"signal":"EDGE","drift":"UNKNOWN"}`——证明留痕分支未吞掉正常摘要 |
| 9 | `test_o35_caller_unknown_when_currentframe_none` | `_predictor_weight_mixin.py:379-387` | `currentframe()` 返回 None → 告警 `caller=unknown`，`_strategy_weights` 仍被清空 |
| 10 | `test_o35_caller_unknown_when_frame_lacks_back` | `_predictor_weight_mixin.py:381` | `f_back is None` → `caller=unknown`，不抛 |

O-8 隔离：所有写操作走 `tmp_path` / 内存；两个 handler 用假 `subprocess.run` + **绝对临时路径**覆盖 `snapshot_path` / `state_path`，不读取也不写入生产 `models/`、`deliverables/`。

## 4. 验证结果

| 检查 | 命令 | 结果 |
|---|---|---|
| 聚焦回归（9 个相关文件） | `pytest test_silent_except_degrade_paths + o42 + no_silent_except + cycle_trigger_watchdog + fusion_ledger_aggregation + experience_replay + supervisor_sweep_wiring + auto_action_sweep_wiring + action_verifier` | **115 passed**，7.03s |
| O-8 生产零写入哨兵 | 会话结束自动打印 | **硬失败项 0 / 共享写槽追加 0 / 观察 0** |
| 静态检查 | `python -m ruff check tests/unit/test_silent_except_degrade_paths.py tests/unit/test_o42_predictor_snapshot_restore.py` | `All checks passed!` |
| 工作目录边界 | `python scripts/guard/workdir_boundary.py` | `ok=true`，`errors=[]` |

## 5. 提交 SHA 与推送记录（含网络受限说明）

| 项 | 值 |
|---|---|
| 本地测试提交 | `1528bb2`（+324 行，新增 1 文件） |
| 远端测试提交 | **`ae8361e`**（GitHub API `push_files` 写入） |
| 字节一致性校验 | 本地 `git hash-object` = 远端 blob `066636a46ccef1dc65ed62241bdb702a3a68c17f` → **完全一致** |
| 远端该提交统计 | `additions: 324`，仅 `tests/unit/test_silent_except_degrade_paths.py`（`status: added`） |
| 报告提交 | **远端 HEAD 以 `git rev-parse origin/main` 实测为准**（本轮 fetch 被网络阻断，见下） |

**推送链路**：`git push origin main` 挂起（凭据 helper `manager`，历史已知坑）→ 停掉 → GitHub API `push_files`（owner `Luohan-ping88` / repo `luohan-code` / branch `main`）→ 成功，远端 main = `ae8361e`。

**本轮新增网络故障（诚实记录）**：
- `git fetch origin main` / `git push` 均 `fatal: unable to access 'https://github.com/...': Failed to connect to github.com:443 after 21108 ms`；
- TCP 443 对 `140.82.112.4` / `.113.4` / `.114.4` / `20.205.243.166` **可连**（.NET `TcpClient` 探测 OK），但 `curl --resolve` 走完整 TLS 后 **20s 超时**（`HTTP=000`）——判断为 TLS/代理层阻断；
- 因此 **`git fetch` 无法更新本地 `origin/main` ref**（仍停在 `fe79f61`），`git reset --soft origin/main` 不能把 HEAD 对齐到 `ae8361e`。
- 替代验证：用 GitHub API 读取远端提交与文件 blob SHA，与本地 `git hash-object` 逐字节比对（结果一致，见上表）。**本地工作树内容 = 远端 main 内容**；仅 commit 对象 SHA 因父提交/时间戳不同而不等。

## 6. 未覆盖遗留项（诚实声明）

1. **`_scheduler_task_handlers.py` 其余分支**：`task_supervisor_sweep` 的 `complete_task` 异常兜底（819-820、823-831）、`task_auto_action_sweep` 正常路径（900-903、907、912-916）与 `run_auto_action.py` 缺失分支（915-916）仍未覆盖——本轮只针对 `1d2dc92` 新增的留痕行，未扩面。
2. **`_predictor_weight_mixin.py:500-507`**：融合配置加载异常 → fail-closed 兜底（`ArbitrationConfig.default()` 也失败 → `cfg=None`）未覆盖。需要 monkeypatch 两个 import 同时失败，收益低于成本，暂缓。
3. **`fusion/ledger.py:348-371`（flush/轮转）与 `405-435`**：大块未覆盖，属历史遗留（非近 10 天新增），不在本轮范围。
4. **`cycle_trigger_watchdog.py:94`**：`sys.exit(main())` 的 `__main__` 行，需子进程执行，价值低，保留。
5. **跨轮遗留（未触碰）**：`calibration_matrix.__main__` CLI（408-417，触发即写生产，需先重构入口）、`refit_default` 的 `records` 包装分支（生产不可达）、`action_verifier.py:76-77`（防御性 except）。

## 7. 下一轮建议

- 优先补 `task_auto_action_sweep` 正常路径（900-916），可与本轮共用 `_SchedulerStub` + 假 subprocess 夹具，成本低。
- 若网络恢复，先执行一次 `git fetch origin main` 让本地 ref 追上 `ae8361e`（本轮遗留），再做当日对齐校验。
- 每轮开始先 `Get-Process python` 确认无 `run_cloud_daily_cycle.py` 在跑，避免 O-8 假阳性。
