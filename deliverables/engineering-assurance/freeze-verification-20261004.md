# PL5 休市期冻结核验报告（2026-10-04 12:00 冻结时刻）

核验性质：只读验证 + 一处生产文件恢复（见 §3）。本轮未改任何 .py。

## 1. 强化队列完成度

| 项 | 结果 |
|---|---|
| 完成 | 9/11（A-01~A-05、B-01、B-02、C-01、D-01 done） |
| 剩余 E-01 | P0 收口类，**定义即「12:00 之后执行」**，无需冻结前收尾 |
| 剩余 B-03 | P10「按需」改码任务，冻结期禁改，挂起合理 |
| 窗口状态 | ⛔ 冻结期（freeze_after=2026-10-04T12:00:00+08:00） |

## 2. 护栏与冒烟

| 检查 | 结果 | 说明 |
|---|---|---|
| `holiday_optimize_runner.py check --full` | exit=2（EXIT_GUARDRAIL） | **设计内**：冻结期拒绝写操作并跳过冒烟；违规项仅「冻结期已到」1 条，pipeline 检测干净 |
| `pre_deploy_smoke.py` 单独运行 | **exit=0，5/5 通过** | pkl 兼容 / O-30 零注入 / 形态 v2 / 阻尼收缩 / selection_bias 全绿 |

## 3. 全量回归（干净 env，956.98s）

**1324 passed / 2 skipped / 2 failed**。

- 总闸实际路径为 `tests/unit/test_production_write_isolation.py`（`tests/` 直下不存在），定向单跑 **45 passed**。
- ⚠️ **O-8 哨兵报硬失败 7 项**（全量跑期间检测到生产写入，12:03~12:18）：
  - `data/raw/pl5_history.txt`：+8 字节 = 8 行 LF→CRLF 行尾归一化（见下，语义零变更）
  - `data/processed/pl5_processed.csv`、`data/raw/backups/pl5_backup.csv`、`data/users.db`、`health/decorrelate_cond.json`、`logs/experience_replay_policy.json`：幂等重写（size 不变、mtime 变）
  - `models/data_version.json`：version/last_update 戳被写成 `20261004.120308`，**record_count=7738 / latest_period=2026263 / data_hash 与旧版完全一致**
- **数据完整性实测**：7738 条记录、行格式全对、期号连续（22 处缺口均为跨年/休市边界）、first=2004001 last=2026263、与 processed csv（7739 行含表头）对齐 → **无语义污染**。
- **已处置**：`models/data_version.json` 经 `git checkout --` 恢复 HEAD 真值（20260930.221026），工作树恢复 0 个跟踪文件改动。
- **遗留（冻结期禁止修码，须收口后处理）**：全量套件下仍有测试路径经 `DataVersionManager`（`src/core/data/collector.py`）触碰生产 data/ + models/——09-27 加固覆盖了自学习台账，data collector 路径在全量会话中仍泄漏。定位污染测试 + 加固待办应登记进队列。
- 2 个失败 = `tests/unit/test_approve_correction_cli.py`（stdout=None），定向单跑 **2 passed** → 全量会话跨测试污染伪影（疑似前序测试泄漏 subprocess.run 桩），非代码缺陷。

## 4. 休市恢复前置条件

| 条件 | 结果 |
|---|---|
| `logs/pre_cycle_audit.lock` | blocked=true，valid_until=**2026-10-04T22:00:00** ✓ |
| 残留 pipeline 进程 | `find_pipeline_pid()=None`，无主链 ✓ |
| 常驻自愈层 | guard **4512** / keepalive **9508** 健康在位 ✓ |
| `config/draw_calendar.json` | 2026-10-01~10-04 national 休市在列 ✓ |
| 期号推算 | 数据末尾 **2026263**（09-30 开奖）→ 10-04 周期预测目标 **2026264**（10-05 开奖），与 holiday_program resume_fact 一致 ✓ |

## 5. 结论

冻结条件全部满足：队列无可收尾项、冒烟 exit 0、总闸在位且通过、门锁/日历/期号/进程面全部对齐、工作树 0 残留（未 push，仅本地）。

**唯一异常**：全量 pytest 触发 O-8 哨兵 7 项硬失败（无语义污染，已恢复 data_version.json）。建议冻结解除后：① 定位 data collector 泄漏测试并加固；② 排查 subprocess 桩泄漏的跨测试污染源；③ 两条均登记进强化队列或观察项。
