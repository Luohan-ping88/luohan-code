# PL5 配置源清单（config/ 盘点）— 2026-09-15 附录

> 范围：SDD Spec v6.0 **IN-07 / Q-07**（配置与文档增量）
> 关联：Task-07。盘点 `config/` 下配置集，标注主消费者与双真源风险。
> 审计窗口：2026-09-15 14:0x GMT+8（日循环空窗期）。

## 0. 清单总览（11 套运营配置 + 2 敏感文件）

| # | 文件 | 大小 | 主消费者 | 说明 |
|---|------|------|----------|------|
| 1 | `scheduler_config_v8.json` | 10771 B | `src/app/auto_scheduler_v8.py`（`self.config`，生产门控真源） | 日循环 16 步主链配置；**生产唯一真源** |
| 2 | `model_config.yaml` | 4672 B | `src/core/config` + 各模型；`platform_bus` 段仅供契约测试 | 模型/科研锁配置；含 `research_lock_enabled`（默认 False） |
| 3 | `workflow_config.json` | 1662 B | `src/core/workflow`（`IntelligentWorkflowOrchestrator`） | 智能依赖编排配置 |
| 4 | `system_config.json` | 1610 B | 系统级参数 | 全局系统参数 |
| 5 | `guardian_config.json` | 924 B | `monitor/pl5_guard.py` | 自愈 guard 配置 |
| 6 | `watchdog_config.json` | 149 B | `scripts/deploy/process_watchdog.py` | 进程看门狗配置 |
| 7 | `alert_rules.json` | 6208 B | `auto_scheduler_v8.send_alert` | 报警规则（邮件/阈值） |
| 8 | `draw_calendar.json` | 4294 B | `src/core/adaptive/period_calendar` | 开奖日历 / 期号推算 |
| 9 | `config.json` | 881 B | 通用配置 | 杂项通用配置 |
| 10 | `training_status.json` | 253 B | 训练状态读写 | 训练进度状态 |
| 11 | `email_config.example.json` | 546 B | `analyze_and_send.py`（模板） | 邮件发送示例模板 |

### 敏感文件（gitignore 排除，不入库、不入 CI）

| 文件 | 大小 | 处置 |
|------|------|------|
| `.secrets_salt` | 32 B | `.gitignore` 已排除（`config/.secrets_salt`） |
| `.jwt_secret` | 43 B | 敏感凭据，绝不入库 |
| `email_config.json` | 157 B | 含真实邮件凭据，须确认已 gitignore（否则补 `.gitignore`） |

## 1. 双真源风险（关键）

- **`scheduler_config_v8.json` vs `model_config.yaml` 的 `platform_bus` 段**：生产门控读 `self.config`（= `scheduler_config_v8.json`）；`model_config.yaml` 的 `platform_bus` 段仅供 `test_param_accumulation` 契约测试（记忆台账 D-22 式收并项）。两处须同步改，分叉则「测试绿 / 生产关」。
- **`research_lock_enabled`**：默认 `False`（dry-run 体检，不写锁）。启用需拍板（见 `open_items_20260915.md` P-1）。

## 2. 验证要点

- `auto_scheduler_v8` 启动即加载 `scheduler_config_v8.json`；缺失/损坏由 `load_config` → `_use_default_config` 兜底。
- `period_calendar` 依赖 `draw_calendar.json` 做期号安全推算；新鲜度闸门（`FRESH/HOLD`）依赖之。
- 所有配置读取须走 `src/core/utils/ConfigSafeLoader`（C-05 RCE 防护），禁止裸 `yaml.load`/`pickle.load`。

## 3. 本期动作

- 盘点并文档化上表（证据：文件实际存在 + grep 消费者映射）。
- 未改动任何配置文件内容（配置稳定优先）。
- 已确认：`email_config.json` 已被 `.gitignore` 排除（`config/email_config.json` + `**/email_config*.json`），`git ls-files` 证实未入库（敏感凭据不泄漏）。`.secrets_salt` / `.jwt_secret` 同理。
